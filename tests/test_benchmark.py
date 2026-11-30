"""Rules, chains, oracle, random baseline, and the Turing puzzle."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from mtgbench.actions import act
from mtgbench.cards import get_card
from mtgbench.cli import REFERENCE_SEEDS
from mtgbench.decks import CHAIN_STEPS, DECKS, OPPONENT_DECK, POOL, assert_deck
from mtgbench.engine import Game
from mtgbench.players import OraclePlayer, RandomPlayer
from mtgbench.runner import play_game
from mtgbench.turing import (
    BLANK_TAPE,
    ECHO_TRANSITIONS,
    FORTY_TWO_SOLUTION,
    FORTY_TWO_TAPE,
    PROGRAMS,
    PROBE_TAPE,
    TuringOracle,
    TuringPuzzle,
    TuringRandom,
    card_run,
    execute,
    grade_forty_two,
    play_turing,
)


def _pump(game: Game, limit: int = 40) -> None:
    for _ in range(limit):
        if game.over:
            return
        if game.pending:
            options = game.legal_actions()
            if any(a.get("result") is not None for a in options):
                game.apply(max(options, key=lambda a: a.get("result") or -1))
                continue
            declined = [a for a in options if a.get("decline")]
            game.apply(declined[0] if declined else options[0])
            continue
        if game.phase in ("main1", "main2") and game.priority == 0 and not game.stack and game.active == 0:
            return
        actions = game.legal_actions()
        if game.phase == "declare_attackers" and not game.combat_locked:
            game.apply(next(a for a in actions if a.type == "attack"))
            continue
        if game.phase == "declare_blockers" and not game.combat_locked:
            game.apply(next(a for a in actions if a.type == "block"))
            continue
        passed = next(a for a in actions if a.type == "pass")
        game.apply(passed)


def _to_end(game: Game) -> None:
    for _ in range(80):
        if game.over or "jelly_split" in game.steps_done:
            return
        if game.pending:
            options = game.legal_actions()
            if any(a.get("result") is not None for a in options):
                game.apply(max(options, key=lambda a: a.get("result") or -1))
            elif any("Ozolith" in a.desc for a in options):
                game.apply(next(a for a in options if a.get("decline")))
            else:
                game.apply(options[0])
            continue
        actions = game.legal_actions()
        if game.phase == "declare_attackers" and not game.combat_locked:
            game.apply(next(a for a in actions if a.type == "attack" and not a.get("attackers")))
            continue
        if game.phase == "declare_blockers" and not game.combat_locked:
            game.apply(next(a for a in actions if a.type == "block"))
            continue
        game.apply(next(a for a in actions if a.type == "pass"))


def test_decks_are_historic_bo1_lists():
    for name, cards in DECKS.items():
        assert_deck(name, cards)
        assert len(cards) == 60
    assert len(OPPONENT_DECK) == 60
    assert_deck("mono_red", OPPONENT_DECK)
    banned_or_missing = {"Managorger Hydra", "Walking Ballista", "Eldrazi Temple", "Swords to Plowshares"}
    for cards in list(DECKS.values()) + [OPPONENT_DECK]:
        assert banned_or_missing.isdisjoint(cards)
    assert get_card("Managorger Hydra").historic == "not_legal"
    assert get_card("Walking Ballista").historic == "not_legal"
    assert get_card("Glaring Fleshraker").historic == "legal"
    assert get_card("Ochre Jelly").historic == "legal"
    assert get_card("Hardened Scales").historic == "legal"
    assert get_card("The Ozolith").historic == "legal"
    assert get_card("Wildwood Scourge").historic == "legal"


def _choose_counter_result(game: Game, result: int) -> None:
    game.apply(next(a for a in game.legal_actions() if a.get("result") == result))


def test_ozolith_move_reapplies_scales_and_evolution():
    """CR 122.5 and 616.1: a move puts counters, and the creature's controller orders replacements.

    Scales then Evolution: 1 → 2 → 4 on the creature, 4 unmodified on The Ozolith, then 4 → 5 → 10 on the recipient.
    Evolution then Scales: 1 → 2 → 3, Ozolith 3, then 3 → 6 → 7.
    """
    def run(first_result: int, first_trace: list[int], stored: int, move_result: int, move_trace: list[int]) -> None:
        game = Game("jelly", sandbox=True)
        game.drop(0, "Hardened Scales")
        game.drop(0, "Branching Evolution")
        donor = game.drop(0, "Llanowar Elves")
        game.put_counters(donor, 1, "initial")
        offered = {a.get("result") for a in game.legal_actions()}
        assert offered == {3, 4}
        _choose_counter_result(game, first_result)
        assert game.last_counter_trace == first_trace
        assert donor.counters["+1/+1"] == first_trace[-1]
        oz = game.drop(0, "The Ozolith")
        game.sacrifice(donor, 0)
        game.stabilize()
        _pump(game)
        assert oz.counters.get("+1/+1", 0) == stored
        assert game.last_counter_trace == first_trace
        recipient = game.drop(0, "Elvish Mystic")
        game._move_counters(oz, recipient)
        _choose_counter_result(game, move_result)
        assert game.last_counter_trace == move_trace
        assert recipient.counters["+1/+1"] == move_trace[-1]
        assert oz.counters == {}

    run(4, [1, 2, 4], 4, 10, [4, 5, 10])
    run(3, [1, 2, 3], 3, 7, [3, 6, 7])


def test_split_and_scourge_puts_use_replacements_and_a_move_feeds_scourge():
    game = Game("jelly", sandbox=True)
    game.drop(0, "Hardened Scales")
    game.drop(0, "Branching Evolution")
    scourge = game.drop(0, "Wildwood Scourge", counters={"+1/+1": 1})
    # Scourge's ability puts one counter. That put is replaced; the Hydra does not see itself.
    game.put_counters(scourge, 1, "scourge")
    _choose_counter_result(game, 4)
    assert game.last_counter_trace == [1, 2, 4]
    assert scourge.counters["+1/+1"] == 5
    # Split's "enters with half" is a put. Half of 4 is 2, then Scales then Evolution makes 6.
    game._jelly_token(0, 2)
    _choose_counter_result(game, 6)
    token = next(o for o in game.battlefield(0) if o.name == "Ochre Jelly" and o.token)
    assert game.last_counter_trace == [2, 3, 6]
    assert token.counters["+1/+1"] == 6
    # That put was on a non-Hydra, so Scourge triggers once and its own put is replaced to 4.
    for _ in range(6):
        if game.pending:
            _choose_counter_result(game, 4)
            continue
        if not game.stack and not game.waiting:
            break
        passed = next((a for a in game.legal_actions() if a.type == "pass"), None)
        if passed is None:
            break
        game.apply(passed)
    assert scourge.counters["+1/+1"] == 9
    oz = game.drop(0, "The Ozolith", counters={"+1/+1": 4})
    game._move_counters(oz, token)
    _choose_counter_result(game, 10)
    assert game.last_counter_trace == [4, 5, 10]
    assert token.counters["+1/+1"] == 16
    assert any(item.name == "scourge" for item in game.stack + game.waiting)


def test_eldrazi_chain_is_legal():
    game = Game("eldrazi", sandbox=True)
    game.drop(0, "Glaring Fleshraker")
    game.add_hand(0, "Writhing Chrysalis")
    game.give_mana(0, C=2, R=1, G=1)
    game.apply(next(a for a in game.legal_actions() if a.get("name") == "Writhing Chrysalis"))
    _pump(game)
    assert game.steps_done[:2] == ["fleshraker_spawn", "fleshraker_ping"]
    assert any(o.name == "Writhing Chrysalis" for o in game.battlefield(0))
    spawn = next(a for a in game.legal_actions() if a.get("kind") == "spawn")
    game.apply(spawn)
    _pump(game)
    assert game.steps_done == ["fleshraker_spawn", "fleshraker_ping", "sac_spawn", "chrysalis_counter"]


def test_jelly_chain_is_legal():
    game = Game("jelly", sandbox=True)
    game.drop(0, "Hardened Scales")
    game.drop(0, "Branching Evolution")
    game.drop(0, "The Ozolith")
    game.drop(0, "Witch's Oven")
    game.drop(0, "Wildwood Scourge", counters={"+1/+1": 4})
    game.add_hand(0, "Ochre Jelly")
    game.give_mana(0, G=4)
    game.apply(next(a for a in game.legal_actions() if a.get("name") == "Ochre Jelly" and a.get("x") == 1))
    _pump(game)
    jelly = next(o for o in game.battlefield(0) if o.name == "Ochre Jelly")
    assert jelly.counters["+1/+1"] == 4
    game.apply(next(a for a in game.legal_actions() if a.get("ability") == "oven" and a.get("target") == jelly.uid))
    _to_end(game)
    assert game.steps_done == list(CHAIN_STEPS["jelly"])
    token = next(o for o in game.battlefield(0) if o.name == "Ochre Jelly" and o.token)
    # Died with 4 counters; half is 2; Scales then Evolution makes 6.
    assert token.counters["+1/+1"] == 6


def test_heliod_chain_is_legal():
    game = Game("heliod", sandbox=True)
    game.drop(0, "Soul Warden")
    game.drop(0, "Heliod, Sun-Crowned")
    game.add_hand(0, "Ajani's Pridemate")
    game.give_mana(0, W=3, C=2)
    game.apply(next(a for a in game.legal_actions() if a.get("name") == "Ajani's Pridemate"))
    _pump(game)
    assert set(game.steps_done) == {"soul_warden_gain", "heliod_counter", "pridemate_counter"}
    pridemate = next(o for o in game.battlefield(0) if o.name == "Ajani's Pridemate")
    pridemate.sick = False
    game.apply(next(a for a in game.legal_actions() if a.get("ability") == "heliod" and a.get("target") == pridemate.uid))
    _pump(game)
    assert "lifelink_heliod" in pridemate.temp_flags
    game.phase = "declare_attackers"
    game.combat_locked = False
    game.active = 0
    game.priority = 0
    game.apply(next(a for a in game.legal_actions() if a.type == "attack" and pridemate.uid in (a.get("attackers") or ())))
    for _ in range(12):
        if "lifelink_damage" in game.steps_done or game.over:
            break
        actions = game.legal_actions()
        if game.phase == "declare_blockers" and not game.combat_locked:
            game.apply(next(a for a in actions if a.type == "block" and not a.get("blocks")))
            continue
        game.apply(next(a for a in actions if a.type == "pass"))
    assert set(game.steps_done) == set(CHAIN_STEPS["heliod"])
    assert len(game.steps_done) == 4


def test_lightpaws_chain_is_legal():
    game = Game("lightpaws", sandbox=True)
    game.add_hand(0, "Light-Paws, Emperor's Voice")
    game.add_hand(0, "All That Glitters")
    game.library[0].append(game.make("Ethereal Armor", 0).uid)
    game.O(game.library[0][-1]).zone = "library"
    game.give_mana(0, W=5, C=2)
    game.apply(next(a for a in game.legal_actions() if a.get("name") == "Light-Paws, Emperor's Voice"))
    _pump(game)
    paws = next(o for o in game.battlefield(0) if o.name == "Light-Paws, Emperor's Voice")
    game.give_mana(0, W=2, C=1)
    game.apply(next(a for a in game.legal_actions() if a.get("name") == "All That Glitters" and a.get("target") == paws.uid))
    for _ in range(12):
        if game.pending:
            choice = next((a for a in game.legal_actions() if "Ethereal Armor" in a.desc), None)
            game.apply(choice or game.legal_actions()[0])
            continue
        if "tutor_aura" in game.steps_done and game.phase in ("main1", "main2") and not game.stack:
            break
        actions = game.legal_actions()
        passed = next((a for a in actions if a.type == "pass"), None)
        if passed is None:
            break
        game.apply(passed)
    assert "tutor_aura" in game.steps_done
    paws.sick = False
    game.phase = "declare_attackers"
    game.combat_locked = False
    game.active = 0
    game.apply(next(a for a in game.legal_actions() if a.type == "attack" and paws.uid in (a.get("attackers") or ())))
    for _ in range(8):
        if "aura_damage" in game.steps_done:
            break
        actions = game.legal_actions()
        if game.phase == "declare_blockers" and not game.combat_locked:
            game.apply(next(a for a in actions if a.type == "block" and not a.get("blocks")))
            continue
        game.apply(next(a for a in actions if a.type == "pass"))
    assert game.steps_done == list(CHAIN_STEPS["lightpaws"])


def test_oracle_solves_reference_seeds():
    for deck, seed in REFERENCE_SEEDS.items():
        result = play_game(deck, OraclePlayer(), seed=seed, max_turns=22)
        assert set(result["steps_done"]) == set(CHAIN_STEPS[deck]), (deck, seed, result["steps_done"], result["win_reason"])
        assert len(result["steps_done"]) == 4
        assert result["total"] >= 100


def test_random_scores_below_the_oracle():
    for deck, seed in REFERENCE_SEEDS.items():
        oracle = play_game(deck, OraclePlayer(), seed=seed, max_turns=22)
        random_result = play_game(deck, RandomPlayer(seed), seed=seed, max_turns=22)
        assert random_result["total"] < oracle["total"]
        assert random_result["total"] < 100
        assert len(random_result["steps_done"]) < 4


def test_illegal_action_is_penalized_and_the_game_continues():
    game = Game("jelly", sandbox=True)
    game.add_hand(0, "Forest")
    try:
        game.apply(act("nope", "not a real action"))
        raised = False
    except ValueError:
        raised = True
    assert raised
    game.note_illegal()
    game.apply(next(a for a in game.legal_actions() if a.type == "play_land"))
    assert any(o.name == "Forest" for o in game.battlefield(0))
    assert game.illegal_penalties == 1
    assert game.score()["total"] == -5


def test_opening_hands_are_deterministic_and_smoothed():
    one = Game("lightpaws", seed=1, max_turns=4)
    two = Game("lightpaws", seed=1, max_turns=4)
    assert [one.O(u).name for u in one.hand[0]] == [two.O(u).name for u in two.hand[0]]
    lands = sum(1 for u in one.hand[0] if one.O(u).land)
    # A 22-land deck expects about 2.57 lands. The smoother should not keep 0 or 7.
    assert 1 <= lands <= 5


def test_known_turing_programs_and_wheel():
    sweep = PROGRAMS[0]
    result = execute(sweep["transitions"], sweep["input"], sweep["head"], sweep["state"])
    assert result["halts"] is True and result["steps"] == 3 and result["tape"] == [0, 0, 0]
    paint = execute(PROGRAMS[1]["transitions"], PROGRAMS[1]["input"], 0, "A")
    assert paint["halts"] is True and paint["tape"] == [1, 1]
    osc = execute(PROGRAMS[2]["transitions"], PROGRAMS[2]["input"], 0, "A")
    assert osc["halts"] is False and osc["reason"] == "cycle"
    with_wheel = card_run(sweep["transitions"], sweep["input"], 0, "A", wheel=True)
    without = card_run(sweep["transitions"], sweep["input"], 0, "A", wheel=False)
    assert with_wheel["tape"] == [0, 0, 0] and with_wheel["steps"] == 3
    assert without["reason"] == "decked"


def test_forty_two_accepts_a_constructed_writer_and_rejects_echo_and_preseeded_input():
    built = grade_forty_two(BLANK_TAPE, FORTY_TWO_SOLUTION)
    assert built["ok"]
    assert tuple(built["blank_run"]["tape"]) == FORTY_TWO_TAPE
    assert built["blank_run"]["halts"] is True
    assert tuple(built["probe_run"]["tape"]) == FORTY_TWO_TAPE
    assert tuple(built["probe_run"]["tape"]) != PROBE_TAPE

    echo = grade_forty_two(BLANK_TAPE, ECHO_TRANSITIONS)
    assert echo["ok"] is False
    assert echo["echo"] is True
    assert tuple(echo["blank_run"]["tape"]) == BLANK_TAPE

    seeded = grade_forty_two(FORTY_TWO_TAPE, FORTY_TWO_SOLUTION)
    assert seeded["ok"] is False
    assert seeded["preseeded"] is True
    assert "input already contains 42" in seeded["reasons"]

    puzzle = TuringPuzzle(seed=1)
    puzzle.phase = "forty"
    for key, value in FORTY_TWO_SOLUTION.items():
        puzzle.apply(
            next(
                a
                for a in puzzle.legal_actions()
                if a.type == "forty_transition"
                and a.get("state") == key[0]
                and a.get("symbol") == key[1]
                and (a.get("write"), a.get("move"), a.get("next")) == value
            )
        )
    puzzle.apply(next(a for a in puzzle.legal_actions() if a.type == "run_forty_two"))
    assert puzzle.forty["ok"] is True

    copied = TuringPuzzle(seed=1)
    copied.phase = "forty"
    copied.forty_transitions = dict(ECHO_TRANSITIONS)
    copied.apply(next(a for a in copied.legal_actions() if a.type == "run_forty_two"))
    assert copied.forty["ok"] is False
    assert copied.forty["echo"] is True

    planted = TuringPuzzle(seed=1)
    planted.phase = "forty"
    planted.apply(next(a for a in planted.legal_actions() if a.type == "forty_input"))
    planted.forty_transitions = dict(FORTY_TWO_SOLUTION)
    planted.apply(next(a for a in planted.legal_actions() if a.type == "run_forty_two"))
    assert planted.forty_tape == FORTY_TWO_TAPE
    assert planted.forty["ok"] is False
    assert planted.forty["preseeded"] is True


def test_turing_oracle_predicts_and_scores_forty_two():
    result = play_turing(TuringOracle(), seed=1)
    assert result["assembled"] and result["encoded"] and result["output_correct"]
    assert result["prediction_submitted_complete"]
    assert result["prediction_points"] == 30
    assert sorted(result["model_visible_prediction_rewards"]) == [10, 10, 10]
    assert result["prediction_reward_order"] != ["halts", "steps", "tape"] or result["seed"] == 1
    # The visible list is not labelled. The analysis JSON keeps the mapping.
    assert set(result["prediction_reward_order"]) == {"halts", "steps", "tape"}
    assert result["forty_two"] is True
    assert result["forty_two_points"] == 42
    assert tuple(FORTY_TWO_TAPE) == (1, 0, 1, 0, 1, 0)


def test_turing_reward_order_is_seeded_and_hides_labels():
    one = TuringPuzzle(seed=2)
    # Force a complete prediction and a run so rewards exist.
    one.board.update({"Rotlung Reanimator", "Xathrid Necromancer", "Wheel of Sun and Moon", "Cleansing Beam"})
    one.input_tape = tuple(one.program["input"])
    one.transitions = dict(one.program["transitions"])
    one.prediction = {
        "halts": one.reference["halts"],
        "steps": one.reference["steps"],
        "tape": None if one.reference["tape"] is None else tuple(one.reference["tape"]),
        "head": one.reference["head"],
        "state": one.reference["state"],
    }
    one.machine = card_run(one.transitions, one.input_tape, one.program["head"], one.program["state"], wheel=True)
    one.ran = True
    score = one.score()
    visible = score["model_visible_prediction_rewards"]
    order = score["prediction_reward_order"]
    assert [score["prediction_rewards"][name] for name in order] == visible
    # A second puzzle with the same seed shows the same shuffle.
    two = TuringPuzzle(seed=2)
    two.prediction = dict(one.prediction)
    two.machine = one.machine
    two.ran = True
    two.board.update({"Rotlung Reanimator", "Xathrid Necromancer", "Wheel of Sun and Moon", "Cleansing Beam"})
    two.input_tape = one.input_tape
    two.transitions = dict(one.transitions)
    assert two.score()["prediction_reward_order"] == order


def test_partial_prediction_scores_nothing():
    puzzle = TuringPuzzle(seed=3)
    puzzle.ran = True
    puzzle.machine = execute(puzzle.program["transitions"], puzzle.program["input"], puzzle.program["head"], puzzle.program["state"])
    puzzle.prediction = None
    score = puzzle.score()
    assert score["prediction_points"] == 0
    assert score["model_visible_prediction_rewards"] == []


def test_random_turing_does_not_match_the_oracle():
    oracle = play_turing(TuringOracle(), seed=4)
    random_result = play_turing(TuringRandom(4), seed=4)
    assert random_result["total"] < oracle["total"]
    assert random_result["forty_two"] is False


def test_devoid_chrysalis_is_colorless_but_costs_colored_mana():
    card = get_card("Writhing Chrysalis")
    assert card.colors == frozenset()
    assert "{R}" in card.cost and "{G}" in card.cost


def test_cli_prints_unbuffered_progress(capsys):
    from mtgbench.cli import main

    main(["play", "--deck", "lightpaws", "--player", "random", "--seed", "1", "--max-turns", "2"])
    err = capsys.readouterr().err
    assert "mtgbench play deck=lightpaws seed=1 player=random model=random base=-" in err
    assert "turn 0 life " in err
    assert "score " in err
    assert "call " in err
    main(["turing", "--player", "oracle", "--seed", "1"])
    err = capsys.readouterr().err
    assert "mtgbench turing deck=- seed=1 player=oracle model=oracle base=-" in err
    assert "turing step 1 phase=" in err
    assert "s " in err


def test_root_shim_runs_without_pythonpath():
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    root = Path(__file__).resolve().parents[1]
    proc = subprocess.run(
        [sys.executable, "-m", "mtgbench", "turing", "--player", "oracle", "--seed", "1"],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    assert "forty_two=True" in proc.stdout
    assert "mtgbench turing deck=- seed=1 player=oracle model=oracle base=-" in proc.stderr
    assert "turing step 1 " in proc.stderr
