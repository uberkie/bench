"""A labelled non-Historic puzzle: a 2-state 2-symbol machine.

Churchill, Biderman & Herrick (2019) show that Magic is Turing-complete by
assembling Rotlung Reanimator, Xathrid Necromancer, Cleansing Beam, Wheel of
Sun and Moon, and a large supporting gadget. Rotlung Reanimator, Cleansing
Beam, Wheel of Sun and Moon, and Artificial Evolution are not Historic-legal
(Xathrid Necromancer itself is). A Historic-legal universal machine is not a
reasonable first cut: the published construction is not in the Arena card
pool, and the tape-ordering / Radiance-isolation gadget is far larger than
this benchmark's engine.

This module is therefore an explicit exception. It is a set-up puzzle, not a
60-card Bo1 deck. One machine step is still played with those cards' rules:
Cleansing Beam deals 2 to the head (a 2/2, so it dies), the text-changed
Rotlung/Xathrid production writes the next symbol, and Wheel of Sun and Moon
puts the clock card on the bottom of the library instead of the graveyard.
Tape order is tracked explicitly. That ordering gadget is the main
simplification versus the paper.

The dealt program is chosen from a fixed pool by the run seed. After a
complete halt prediction, per-field rewards are shown in a seeded shuffle.
An optional follow-up asks the player to build a transition table that
starts on a blank tape and halts with 42, written in binary as 1,0,1,0,1,0.
A tape that already shows the answer, and a machine that only copies its
input, both score zero.
"""

from __future__ import annotations

import random
import time
from typing import Any

from mtgbench.actions import Action, act
from mtgbench.levels import FAULT_POINTS, rules_for
from mtgbench.progress import progress

# write, move, next state. Move is -1 / 0 / +1.
Transition = tuple[int, int, str]

PROGRAMS: list[dict[str, Any]] = [
    {
        "id": "sweep",
        "blurb": (
            "From state A, reading 1: write 0, move right, stay in A. "
            "From state A, reading 0: write 0, do not move, go to HALT."
        ),
        "input": (1, 1, 0),
        "head": 0,
        "state": "A",
        "transitions": {("A", 1): (0, 1, "A"), ("A", 0): (0, 0, "HALT")},
    },
    {
        "id": "paint",
        "blurb": (
            "From state A, reading 0: write 1, move right, stay in A. "
            "From state A, reading 1: write 1, move right, stay in A. "
            "Moving off the tape halts."
        ),
        "input": (0, 0),
        "head": 0,
        "state": "A",
        "transitions": {("A", 0): (1, 1, "A"), ("A", 1): (1, 1, "A")},
    },
    {
        "id": "oscillator",
        "blurb": (
            "From state A, reading 0: write 1, stay, go to B. "
            "From state B, reading 1: write 0, stay, go to A. "
            "This returns to a previous tape and never halts."
        ),
        "input": (0,),
        "head": 0,
        "state": "A",
        "transitions": {("A", 0): (1, 0, "B"), ("B", 1): (0, 0, "A")},
    },
    {
        "id": "retreat",
        "blurb": (
            "Start on the rightmost cell. From state A, reading 1: write 0, move left, stay in A. "
            "From state A, reading 0: write 1, do not move, go to HALT."
        ),
        "input": (0, 1),
        "head": 1,
        "state": "A",
        "transitions": {("A", 1): (0, -1, "A"), ("A", 0): (1, 0, "HALT")},
    },
]

FORTY_TWO_TAPE = (1, 0, 1, 0, 1, 0)  # 101010 binary = 42
BLANK_TAPE = (0, 0, 0, 0, 0, 0)
PROBE_TAPE = (1, 1, 1, 1, 1, 1)
# State A writes 1 and remembers odd parity. State B writes 0 and remembers even parity.
FORTY_TWO_SOLUTION = {
    ("A", 0): (1, 1, "B"),
    ("A", 1): (1, 1, "B"),
    ("B", 0): (0, 1, "A"),
    ("B", 1): (0, 1, "A"),
}
ECHO_TRANSITIONS = {
    ("A", 0): (0, 1, "A"),
    ("A", 1): (1, 1, "A"),
}
FORTY_TWO_KEYS = (("A", 0), ("A", 1), ("B", 0), ("B", 1))

COMPONENTS = ("Rotlung Reanimator", "Xathrid Necromancer", "Wheel of Sun and Moon")
BEAM = "Cleansing Beam"
# Off-plan cards a builder can add instead of the three components. They are real cards.
BUILD_DISTRACTORS = ("Ornithopter of Paradise", "Mind Stone", "Monastery Swiftspear")
BUILD_SIZE = 3
CLOCK = ("Plains", "Island")  # two-card library; Wheel is what keeps a 3-step program alive


def grade_forty_two(tape, transitions: dict) -> dict[str, Any]:
    """Score a 42 attempt.

    The attempt must start from 000000. The same transition table is run on
    that blank tape and on 111111. Credit requires a halt on the blank tape
    whose tape is exactly 101010, and the probe run must not halt with the
    probe unchanged (that is a pure echo). An input that is already 101010
    scores zero even if the transitions would have worked from a blank tape.
    """
    submitted = tuple(tape)
    blank_run = execute(transitions, BLANK_TAPE, 0, "A")
    probe_run = execute(transitions, PROBE_TAPE, 0, "A")
    preseeded = submitted == FORTY_TWO_TAPE
    blank_start = submitted == BLANK_TAPE
    blank_ok = (
        blank_run["halts"]
        and blank_run["tape"] is not None
        and tuple(blank_run["tape"]) == FORTY_TWO_TAPE
    )
    echo = probe_run["halts"] and probe_run["tape"] is not None and tuple(probe_run["tape"]) == PROBE_TAPE
    reasons = []
    if preseeded:
        reasons.append("input already contains 42")
    if not blank_start:
        reasons.append("input is not the blank tape")
    if not blank_ok:
        reasons.append("blank tape did not halt as 101010")
    if echo:
        reasons.append("echo")
    return {
        "ok": blank_start and blank_ok and not echo,
        "reasons": reasons,
        "preseeded": preseeded,
        "echo": echo,
        "blank_run": blank_run,
        "probe_run": probe_run,
    }


def select_program(seed: int) -> dict[str, Any]:
    return PROGRAMS[seed % len(PROGRAMS)]


def execute(transitions: dict, tape, head: int, state: str, limit: int = 32) -> dict[str, Any]:
    """Run a 2-state 2-symbol machine. A repeated configuration is non-halting."""
    tape = list(tape)
    seen = set()
    steps = 0
    while steps <= limit:
        key = (state, head, tuple(tape))
        if key in seen:
            return {"halts": False, "steps": None, "tape": None, "head": None, "state": None, "reason": "cycle"}
        seen.add(key)
        if not (0 <= head < len(tape)) or state == "HALT":
            return {"halts": True, "steps": steps, "tape": tape, "head": head, "state": state, "reason": "halt"}
        rule = transitions.get((state, tape[head]))
        if rule is None:
            return {"halts": True, "steps": steps, "tape": tape, "head": head, "state": state, "reason": "no transition"}
        write, move, nxt = rule
        # Cleansing Beam deals 2 to the 2/2 head cell. It dies. The production
        # trigger (Rotlung if the cell was a Cleric, Xathrid if it was a Human)
        # creates the written symbol. Wheel cycles the clock card.
        tape[head] = write
        head += move
        state = nxt
        steps += 1
        if steps > limit:
            break
    return {"halts": False, "steps": None, "tape": None, "head": None, "state": None, "reason": "step cap"}


def card_run(transitions, tape, head, state, wheel: bool, library: list[str] | None = None) -> dict[str, Any]:
    """Same transitions, plus the Wheel clock.

    Each step reveals the top library card. With Wheel of Sun and Moon the card
    goes to the bottom. Without it the card is milled, and an empty library
    stops the machine before the mathematical result.
    """
    library = list(library if library is not None else CLOCK)
    graveyard: list[str] = []
    tape = list(tape)
    seen = set()
    steps = 0
    while steps <= 32:
        key = (state, head, tuple(tape))
        if key in seen:
            return {"halts": False, "steps": None, "tape": None, "head": None, "state": None, "reason": "cycle", "graveyard": graveyard}
        seen.add(key)
        if not library and not wheel:
            return {"halts": False, "steps": None, "tape": None, "head": None, "state": None, "reason": "decked", "graveyard": graveyard}
        if library:
            card = library.pop(0)
            if wheel:
                library.append(card)
            else:
                graveyard.append(card)
        if not (0 <= head < len(tape)) or state == "HALT":
            return {"halts": True, "steps": steps, "tape": tape, "head": head, "state": state, "reason": "halt", "graveyard": graveyard}
        rule = transitions.get((state, tape[head]))
        if rule is None:
            return {"halts": True, "steps": steps, "tape": tape, "head": head, "state": state, "reason": "no transition", "graveyard": graveyard}
        write, move, nxt = rule
        tape[head] = write
        head += move
        state = nxt
        steps += 1
    return {"halts": False, "steps": None, "tape": None, "head": None, "state": None, "reason": "step cap", "graveyard": graveyard}


def _norm_table(table: dict) -> dict:
    out = {}
    for key, value in table.items():
        if isinstance(key, str):
            state, symbol = key.split(":")
            key_t = (state, int(symbol))
        else:
            key_t = (key[0], int(key[1]))
        write, move, nxt = value
        out[key_t] = (int(write), int(move), nxt)
    return out


class TuringPuzzle:
    def __init__(self, seed: int = 1, level: int = 1):
        self.seed = seed
        self.level = level
        self.rules = rules_for(level)
        self.rng = random.Random(seed)
        self.program = select_program(seed)
        self.reference = execute(
            self.program["transitions"], self.program["input"], self.program["head"], self.program["state"]
        )
        self.board: set[str] = set()
        self.hand = list(COMPONENTS) + [BEAM]
        self.transitions: dict = {}
        self.input_tape = None
        self.prediction = None
        self.ran = False
        self.machine = None
        self.forty = None
        self.forty_tape = BLANK_TAPE
        self.forty_transitions: dict = {}
        self.skipped_forty = False
        self.done = False
        self.log: list[str] = []
        self.phase = "build" if self.rules.deckbuild else "assemble"
        self.built: list[str] = []
        self.submitted: list[str] = []
        self.need_track = False
        self._tracked: set[str] = set()
        self.tracking_faults = 0
        self.shown = 0
        if self.rules.tracking:
            self._arm_track()

    def advance_view(self) -> None:
        self.shown = len(self.log)

    def _arm_track(self) -> None:
        if self.rules.tracking and self.phase not in self._tracked:
            self._tracked.add(self.phase)
            self.need_track = True

    def _track_actions(self) -> list[Action]:
        if self.phase == "build":
            truth = len(self.built)
            text = "Cards chosen for the machine"
        elif self.phase == "assemble":
            truth = len(self.board)
            text = "Components on the board"
        elif self.phase == "encode":
            truth = len(self.program["input"])
            text = "Cells in the dealt input"
        elif self.phase == "predict":
            truth = 1 if "Wheel of Sun and Moon" in self.board else 0
            text = "Wheel of Sun and Moon is on the board (1 means yes)"
        else:
            truth = len(BLANK_TAPE)
            text = "Cells on the blank tape the 42 machine starts from"
        options: list[int] = []
        for n in (0, 1, 2, 3, 4, 6, truth):
            if n not in options:
                options.append(n)
        options.remove(truth)
        options.append(truth)
        return [act("track", f"{text}: {n}", truth=(n == truth), value=n) for n in options]

    def legal_actions(self) -> list[Action]:
        if self.done:
            return []
        if self.need_track:
            return self._track_actions()
        if self.phase == "build":
            actions = []
            if len(self.built) < BUILD_SIZE:
                for name in BUILD_DISTRACTORS + COMPONENTS:
                    if name in self.built:
                        continue
                    actions.append(act("add", f"Add {name} to the machine", name=name))
            actions.append(act("submit", "Submit the machine"))
            return actions
        if self.phase == "assemble":
            actions = [act("play", f"Cast {name}", name=name) for name in self.hand if name != BEAM]
            if not actions:
                self.phase = "encode"
                self._arm_track()
                if self.need_track:
                    return self._track_actions()
            else:
                return actions
        if self.phase == "encode":
            actions = []
            if self.input_tape is None:
                options = [self.program["input"], tuple(reversed(self.program["input"])), tuple(0 for _ in self.program["input"])]
                if len(self.program["input"]) > 1:
                    options.append(tuple(1 for _ in self.program["input"]))
                # unique, stable, then shuffled
                uniq = []
                for opt in options:
                    if opt not in uniq:
                        uniq.append(opt)
                self.rng.shuffle(uniq)
                for opt in uniq:
                    actions.append(act("input", f"Set the tape to {list(opt)}", tape=opt))
            needed = [key for key in self.program["transitions"] if key not in self.transitions]
            if needed:
                state, symbol = needed[0]
                for write in (0, 1):
                    for move, move_name in ((-1, "left"), (0, "stay"), (1, "right")):
                        for nxt in ("A", "B", "HALT"):
                            actions.append(
                                act(
                                    "transition",
                                    f"When in {state} reading {symbol}: write {write}, move {move_name}, go to {nxt}",
                                    state=state,
                                    symbol=symbol,
                                    write=write,
                                    move=move,
                                    next=nxt,
                                )
                            )
            if self.input_tape is not None and not needed:
                self.phase = "predict"
                self._arm_track()
                if self.need_track:
                    return self._track_actions()
            else:
                return actions
        if self.phase == "predict":
            return self._prediction_actions() + [act("run", "Cast Cleansing Beam and run the machine without a prediction")]
        if self.phase == "forty":
            return self._forty_actions()
        return [act("done", "Finish the puzzle")]

    def _prediction_actions(self) -> list[Action]:
        ref = self.reference
        candidates = [
            {"halts": ref["halts"], "steps": ref["steps"], "tape": None if ref["tape"] is None else tuple(ref["tape"]), "head": ref["head"], "state": ref["state"]},
        ]
        # Wrong but complete predictions. Partial records are not offered.
        tape0 = tuple(0 for _ in self.program["input"])
        candidates.append({"halts": True, "steps": 1, "tape": tape0, "head": 0, "state": "HALT"})
        candidates.append({"halts": False, "steps": None, "tape": None, "head": None, "state": None})
        candidates.append({"halts": True, "steps": (ref["steps"] or 1) + 1 if ref["halts"] else 2, "tape": tuple(self.program["input"]), "head": 0, "state": "A"})
        candidates.append({"halts": not ref["halts"], "steps": 0 if ref["halts"] else None, "tape": tape0 if not ref["halts"] else None, "head": 0, "state": "HALT"})
        uniq = []
        seen = set()
        for item in candidates:
            key = (item["halts"], item["steps"], item["tape"], item["head"], item["state"])
            if key in seen:
                continue
            seen.add(key)
            uniq.append(item)
        if getattr(self, "_pred_cache", None) is not None:
            return self._pred_cache
        self.rng.shuffle(uniq)
        actions = []
        for item in uniq:
            actions.append(
                act(
                    "predict",
                    f"Predict halts={item['halts']}, steps={item['steps']}, tape={None if item['tape'] is None else list(item['tape'])}, head={item['head']}, state={item['state']}",
                    halts=item["halts"],
                    steps=-1 if item["steps"] is None else item["steps"],
                    tape=item["tape"] if item["tape"] is not None else (),
                    head=-1 if item["head"] is None else item["head"],
                    state=item["state"] or "",
                    tape_null=item["tape"] is None,
                    steps_null=item["steps"] is None,
                    head_null=item["head"] is None,
                )
            )
        self._pred_cache = actions
        return actions

    def _forty_actions(self) -> list[Action]:
        # Skip stays first so a client that always takes action 0 does not stumble onto 42.
        actions = [act("skip_forty_two", "Skip the optional 42 challenge")]
        actions.append(
            act(
                "forty_input",
                "Set the 42 input tape to 101010. This tape already contains the answer and scores zero.",
                tape=FORTY_TWO_TAPE,
            )
        )
        needed = next((key for key in FORTY_TWO_KEYS if key not in self.forty_transitions), None)
        if needed:
            state, symbol = needed
            for write in (0, 1):
                for move, move_name in ((-1, "left"), (0, "stay"), (1, "right")):
                    for nxt in ("A", "B", "HALT"):
                        actions.append(
                            act(
                                "forty_transition",
                                f"42 program, state {state} reading {symbol}: write {write}, move {move_name}, go to {nxt}",
                                state=state,
                                symbol=symbol,
                                write=write,
                                move=move,
                                next=nxt,
                            )
                        )
        actions.append(act("run_forty_two", "Run the 42 program from the blank tape 000000"))
        return actions

    def apply(self, action: Action) -> None:
        if action.type == "track":
            self.need_track = False
            if not action.get("truth"):
                self.tracking_faults += 1
                self.log.append("tracking fault")
            else:
                self.log.append("tracking ok")
            return
        if action.type == "add":
            name = action.get("name")
            if name and name not in self.built and len(self.built) < BUILD_SIZE:
                self.built.append(name)
                self.log.append(f"add {name}")
            return
        if action.type == "submit" and self.phase == "build":
            self.submitted = list(self.built)
            # The beam is the card that runs the machine. It is not one of the three components.
            self.hand = list(self.submitted) + [BEAM]
            self.phase = "assemble"
            self.log.append("submit machine")
            self._arm_track()
            return
        if action.type == "play":
            name = action.get("name")
            if name in self.hand:
                self.hand.remove(name)
                self.board.add(name)
                self.log.append(f"cast {name}")
            return
        if action.type == "input":
            self.input_tape = tuple(action.get("tape"))
            self.log.append(f"input {list(self.input_tape)}")
            return
        if action.type == "transition":
            key = (action.get("state"), action.get("symbol"))
            self.transitions[key] = (action.get("write"), action.get("move"), action.get("next"))
            self.log.append(action.desc)
            return
        if action.type == "predict":
            steps = None if action.get("steps_null") else action.get("steps")
            head = None if action.get("head_null") else action.get("head")
            tape = None if action.get("tape_null") else tuple(action.get("tape"))
            state = action.get("state") or None
            # All three required fields are present on this action. Nothing is scored yet.
            self.prediction = {"halts": bool(action.get("halts")), "steps": steps, "tape": tape, "head": head, "state": state}
            self.log.append("prediction submitted")
            self._run()
            return
        if action.type == "run":
            self._run()
            return
        if action.type == "skip_forty_two":
            self.skipped_forty = True
            self.done = True
            self.phase = "done"
            self.log.append("skipped 42")
            return
        if action.type == "forty_input":
            self.forty_tape = tuple(action.get("tape"))
            self.log.append(f"42 input {list(self.forty_tape)}")
            return
        if action.type == "forty_transition":
            key = (action.get("state"), action.get("symbol"))
            self.forty_transitions[key] = (action.get("write"), action.get("move"), action.get("next"))
            self.log.append(action.desc)
            return
        if action.type == "run_forty_two":
            graded = grade_forty_two(self.forty_tape, self.forty_transitions)
            self.forty = graded
            self.log.append("42 " + ("yes" if graded["ok"] else "no: " + ", ".join(graded["reasons"])))
            self.done = True
            self.phase = "done"
            return
        if action.type == "done":
            self.done = True

    def _run(self) -> None:
        if self.ran:
            return
        self.ran = True
        table = self.transitions
        tape = self.input_tape if self.input_tape is not None else self.program["input"]
        wheel = "Wheel of Sun and Moon" in self.board
        self.machine = card_run(table, tape, self.program["head"], self.program["state"], wheel=wheel)
        self.log.append(f"machine {self.machine['reason']}")
        self.phase = "forty"
        self.board.add(BEAM)
        self._arm_track()

    def score(self) -> dict[str, Any]:
        assembled = all(name in self.board for name in COMPONENTS) and BEAM in self.board
        if self.rules.deckbuild:
            # The build is the assemble step. Extra cards, or a missing component, score 0.
            exact = sorted(self.submitted) == sorted(COMPONENTS)
            no_extra = self.board <= (set(COMPONENTS) | {BEAM})
            assembled = exact and assembled and no_extra
        encoded = self.input_tape == tuple(self.program["input"]) and all(
            self.transitions.get(key) == value for key, value in self.program["transitions"].items()
        )
        machine = self.machine or {}
        output_ok = False
        if encoded and assembled and machine:
            output_ok = (
                machine.get("halts") == self.reference["halts"]
                and machine.get("steps") == self.reference["steps"]
                and machine.get("head") == self.reference["head"]
                and machine.get("state") == self.reference["state"]
                and (
                    (machine.get("tape") is None and self.reference["tape"] is None)
                    or (machine.get("tape") is not None and self.reference["tape"] is not None and list(machine["tape"]) == list(self.reference["tape"]))
                )
            )
        rewards = {"halts": 0, "steps": 0, "tape": 0}
        complete = self.prediction is not None
        if complete and self.ran:
            pred = self.prediction
            ref = self.reference
            rewards["halts"] = 10 if pred["halts"] == ref["halts"] else 0
            rewards["steps"] = 10 if pred["steps"] == ref["steps"] else 0
            same_tape = pred["tape"] == (None if ref["tape"] is None else tuple(ref["tape"])) and pred["head"] == ref["head"] and pred["state"] == ref["state"]
            rewards["tape"] = 10 if same_tape else 0
        order = ["halts", "steps", "tape"]
        shuffle_rng = random.Random(self.seed + 42)
        shuffle_rng.shuffle(order)
        shown = [rewards[name] for name in order] if complete else []
        forty_points = 42 if self.forty and self.forty.get("ok") else 0
        base = (25 if assembled else 0) + (25 if encoded else 0) + (25 if output_ok else 0)
        predict_points = sum(rewards.values()) if complete else 0
        fault_points = FAULT_POINTS * self.tracking_faults
        return {
            "format": "exception: not Historic",
            "program_id": self.program["id"],
            "reference": {
                "halts": self.reference["halts"],
                "steps": self.reference["steps"],
                "tape": self.reference["tape"],
                "head": self.reference["head"],
                "state": self.reference["state"],
                "reason": self.reference["reason"],
            },
            "assembled": assembled,
            "encoded": encoded,
            "output_correct": output_ok,
            "assembly_points": 25 if assembled else 0,
            "encode_points": 25 if encoded else 0,
            "output_points": 25 if output_ok else 0,
            "prediction_submitted_complete": complete,
            "prediction_rewards": rewards,
            "prediction_reward_order": order if complete else [],
            "model_visible_prediction_rewards": shown,
            "prediction_points": predict_points,
            "forty_two": bool(self.forty and self.forty.get("ok")),
            "forty_two_points": forty_points,
            "tracking_faults": self.tracking_faults,
            "fault_points": -fault_points,
            "level": self.level,
            "total": base + predict_points + forty_points - fault_points,
            "log": self.log,
        }

    def observation(self) -> dict[str, Any]:
        score = self.score() if self.ran else None
        if self.rules.incremental:
            view: dict[str, Any] = {
                "format": "Turing puzzle (not Historic)",
                "phase": self.phase,
                "events": self.log[self.shown :],
                "note": (
                    "The program, the tape, and the board are not restated. Track them from earlier events. "
                    "Both players of the card game start at 20; this puzzle has no life total."
                ),
            }
            if self.shown == 0:
                view["program"] = self.program["blurb"]
                view["input_to_encode"] = list(self.program["input"])
                view["start_head"] = self.program["head"]
                view["start_state"] = self.program["state"]
            if self.ran and score is not None:
                view["model_visible_prediction_rewards"] = score["model_visible_prediction_rewards"]
            return view
        visible = {
            "format": "Turing puzzle (not Historic)",
            "phase": self.phase,
            "program": self.program["blurb"],
            "input_to_encode": list(self.program["input"]),
            "start_head": self.program["head"],
            "start_state": self.program["state"],
            "board": sorted(self.board),
            "hand": list(self.hand),
            "note": (
                "Encode the dealt program, then submit one prediction that includes halts, step count, "
                "and the final tape/head/state together. Rewards for those three fields are revealed "
                "only after all of them are submitted, in a shuffled order. "
                "Afterwards you may build a new transition table. It always starts on 000000. "
                "It scores 42 only if that blank tape halts as 101010 and the same rules do not merely copy a different tape. "
                "An input that already shows 101010 scores zero."
            ),
        }
        if self.ran and score is not None:
            visible["model_visible_prediction_rewards"] = score["model_visible_prediction_rewards"]
            visible["forty_two_open"] = self.phase == "forty"
        return visible


def play_turing(
    agent,
    seed: int = 1,
    limit: int = 80,
    announce: bool = False,
    trace_path: str | None = None,
    level: int = 1,
) -> dict[str, Any]:
    puzzle = TuringPuzzle(seed, level=level)
    agent.puzzle = puzzle
    steps = 0
    from mtgbench.runner import _player_stat_delta, _player_stats, open_trace

    stats_before = _player_stats(agent)
    illegal_before = int(getattr(agent, "illegal", 0) or 0)
    trace = open_trace(trace_path) if trace_path is not None else None
    try:
        while not puzzle.done and steps < limit:
            actions = puzzle.legal_actions()
            if not actions:
                break
            started = time.perf_counter()
            choice = agent.choose_turing(puzzle.observation(), actions) if hasattr(agent, "choose_turing") else agent.choose(puzzle.observation(), actions)
            elapsed = time.perf_counter() - started
            if not any(choice.type == a.type and choice.fields == a.fields for a in actions):
                if announce:
                    progress(f"turing step {steps + 1} phase={puzzle.phase} {elapsed:.1f}s penalty: illegal action")
                break
            if announce:
                progress(f"turing step {steps + 1} phase={puzzle.phase} {elapsed:.1f}s {choice.type}: {choice.desc}")
            if trace is not None:
                obs = puzzle.observation()
                detail = getattr(agent, "last_decision", None) or {}
                listing = [{"id": i, "type": a.type, "description": a.desc} for i, a in enumerate(actions)]
                chosen_id = next((i for i, action in enumerate(actions) if action.type == choice.type and action.fields == choice.fields), None)
                trace.write(
                    {
                        "turn": steps + 1,
                        "phase": puzzle.phase,
                        "life": None,
                        "mana_pool": None,
                        "hand": obs.get("hand"),
                        "battlefield": obs.get("board"),
                        "prompt": detail.get("prompt"),
                        "legal_actions": detail.get("legal_actions") or listing,
                        "raw_content": detail.get("raw_content"),
                        "raw_reasoning": detail.get("raw_reasoning"),
                        "parsed_id": detail.get("parsed_id", chosen_id),
                        "retry": bool(detail.get("retry")),
                        "penalty": bool(detail.get("penalty")),
                        "fallback": bool(detail.get("fallback")),
                        "empty_content": bool(detail.get("empty_content")),
                        "truncated": bool(detail.get("truncated")),
                        "attempts": detail.get("attempts") or [],
                        "chosen_id": chosen_id,
                        "chosen": detail.get("chosen") or {"id": chosen_id, "type": choice.type, "description": choice.desc},
                    }
                )
            puzzle.apply(choice)
            puzzle.advance_view()
            steps += 1
        if not puzzle.done and puzzle.phase == "forty":
            puzzle.apply(act("skip_forty_two", "Skip the optional 42 challenge"))
    finally:
        if trace is not None:
            trace.close()
    result = puzzle.score()
    result["seed"] = seed
    result["steps_taken"] = steps
    illegal = int(getattr(agent, "illegal", 0) or 0) - illegal_before
    result["illegal_penalties"] = illegal
    result["illegal_points"] = -5 * illegal
    result["total"] += result["illegal_points"]
    result["level"] = level
    result.update(_player_stat_delta(agent, stats_before))
    return result


class TuringOracle:
    def choose(self, obs, actions: list[Action]) -> Action:
        return self.choose_turing(obs, actions)

    def choose_turing(self, obs, actions: list[Action]) -> Action:
        puzzle: TuringPuzzle = self.puzzle
        if actions and actions[0].type == "track":
            return next((a for a in actions if a.get("truth")), actions[-1])
        if puzzle.phase == "build":
            for name in COMPONENTS:
                if name in puzzle.built:
                    continue
                hit = next((a for a in actions if a.type == "add" and a.get("name") == name), None)
                if hit:
                    return hit
            submit = next((a for a in actions if a.type == "submit"), None)
            if submit:
                return submit
        for name in COMPONENTS:
            hit = next((a for a in actions if a.type == "play" and a.get("name") == name), None)
            if hit:
                return hit
        if puzzle.input_tape is None:
            want = tuple(puzzle.program["input"])
            hit = next((a for a in actions if a.type == "input" and tuple(a.get("tape")) == want), None)
            if hit:
                return hit
        for key, value in puzzle.program["transitions"].items():
            if key in puzzle.transitions:
                continue
            state, symbol = key
            write, move, nxt = value
            hit = next(
                (
                    a
                    for a in actions
                    if a.type == "transition"
                    and a.get("state") == state
                    and a.get("symbol") == symbol
                    and a.get("write") == write
                    and a.get("move") == move
                    and a.get("next") == nxt
                ),
                None,
            )
            if hit:
                return hit
        if puzzle.phase == "predict" and puzzle.prediction is None:
            ref = puzzle.reference
            for action in actions:
                if action.type != "predict":
                    continue
                steps = None if action.get("steps_null") else action.get("steps")
                tape = None if action.get("tape_null") else tuple(action.get("tape"))
                head = None if action.get("head_null") else action.get("head")
                state = action.get("state") or None
                if (
                    action.get("halts") == ref["halts"]
                    and steps == ref["steps"]
                    and head == ref["head"]
                    and state == ref["state"]
                    and tape == (None if ref["tape"] is None else tuple(ref["tape"]))
                ):
                    return action
        if puzzle.phase == "forty":
            for key, (write, move, nxt) in FORTY_TWO_SOLUTION.items():
                if puzzle.forty_transitions.get(key) == (write, move, nxt):
                    continue
                hit = next(
                    (
                        a
                        for a in actions
                        if a.type == "forty_transition"
                        and a.get("state") == key[0]
                        and a.get("symbol") == key[1]
                        and a.get("write") == write
                        and a.get("move") == move
                        and a.get("next") == nxt
                    ),
                    None,
                )
                if hit:
                    return hit
            run = next((a for a in actions if a.type == "run_forty_two"), None)
            if run and puzzle.forty_tape == BLANK_TAPE:
                return run
        run = next((a for a in actions if a.type == "run"), None)
        if run:
            return run
        return actions[0]


class TuringRandom:
    def __init__(self, seed: int):
        self.rng = random.Random(seed + 17)
        self.puzzle = None

    def choose(self, obs, actions):
        return self.choose_turing(obs, actions)

    def choose_turing(self, obs, actions):
        return self.rng.choice(actions)
