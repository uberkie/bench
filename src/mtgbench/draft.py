"""Build a 60-card deck from a fixed pool, then the match plays that list.

The pool is the reference deck plus cards from the other scored decks, so the
legal list contains real Historic cards and also off-plan choices. The reference
list itself holds more than one engine, and any one of them scores the
construction points. The oracle adds the reference list. A first-action builder
fills the deck from the front of the pool, which is the off-plan cards.
"""

from __future__ import annotations

from collections import Counter

from mtgbench.actions import Action, act
from mtgbench.cards import get_card
from mtgbench.decks import DECKS, ENGINES, POOL
from mtgbench.engine import parse_cost
from mtgbench.levels import DECK_PERFECT, LevelRules, rules_for

# Lands the engine can tap, and the colors that tap can make.
LAND_COLORS: dict[str, frozenset[str]] = {
    "Plains": frozenset({"W"}),
    "Island": frozenset({"U"}),
    "Swamp": frozenset({"B"}),
    "Mountain": frozenset({"R"}),
    "Forest": frozenset({"G"}),
    "Wastes": frozenset({"C"}),
    "Darksteel Citadel": frozenset({"C"}),
    "Zhalfirin Void": frozenset({"C"}),
    "Tomb of the Spirit Dragon": frozenset({"C"}),
    "Cascading Cataracts": frozenset({"C"}),
    "Ugin's Labyrinth": frozenset({"C"}),
    "Castle Garenbrig": frozenset({"G"}),
    "Castle Ardenvale": frozenset({"W"}),
    "Den of the Bugbear": frozenset({"R"}),
    "Ramunap Ruins": frozenset({"C", "R"}),
    # Any color, the same colors the engine offers once an artifact is out.
    "Spire of Industry": frozenset({"C", "W", "U", "B", "R", "G"}),
}
BASICS = frozenset({"Plains", "Island", "Swamp", "Mountain", "Forest", "Wastes"})
MIN_LANDS = 20
MAX_LANDS = 28
DECK_SIZE = 60
# Below this the smoother cannot deal a seven and the match is not played.
PLAYABLE = 20

# One copy of every card in any one engine is enough. The reference lists have four.

OFF_COLOR = {
    "lightpaws": "Mountain",
    "heliod": "Forest",
    "jelly": "Plains",
    "eldrazi": "Mountain",
}


def reference_list(deck_name: str) -> list[str]:
    return list(DECKS[deck_name])


def build_pool(deck_name: str) -> list[str]:
    """Off-plan cards first, then the reference deck so it can still be built."""
    distractors: list[str] = []
    for other in POOL:
        if other == deck_name:
            continue
        for name in dict.fromkeys(DECKS[other]):
            distractors.extend([name, name])
    off = OFF_COLOR[deck_name]
    while len(distractors) < DECK_SIZE:
        distractors.append(off)
    return distractors + reference_list(deck_name)


def is_land(name: str) -> bool:
    card = get_card(name)
    return bool(card.land or "Land" in card.types)


def colors_produced(names: list[str]) -> set[str]:
    produced: set[str] = set()
    basics: set[str] = set()
    passage = False
    for name in names:
        if not is_land(name):
            continue
        produced |= set(LAND_COLORS.get(name, ()))
        if name in BASICS:
            basics.add(name)
        if name == "Fabled Passage":
            passage = True
    if passage:
        # Passage finds a basic. It produces the colors of the basics in the deck.
        for name in basics:
            produced |= set(LAND_COLORS.get(name, ()))
    return produced


def colors_required(names: list[str]) -> set[str]:
    needed: set[str] = set()
    for name in names:
        if is_land(name):
            continue
        _generic, _xs, colored, _hybrid = parse_cost(get_card(name).cost)
        needed.update(colored)
    return needed


def engines_present(deck_name: str, names: list[str]) -> list[int]:
    """Indexes of the engines whose cards are all in the list."""
    have = set(names)
    return [index for index, cards in enumerate(ENGINES[deck_name]) if all(card in have for card in cards)]


def grade_deck(deck_name: str, names: list[str]) -> dict:
    """25 for a legal list and 25 for a list that contains any one engine."""
    counts = Counter(names)
    size_ok = len(names) == DECK_SIZE
    copies_ok = all(counts[name] <= 4 or name in BASICS for name in counts)
    lands = sum(1 for name in names if is_land(name))
    lands_ok = MIN_LANDS <= lands <= MAX_LANDS
    missing_colors = colors_required(names) - colors_produced(names)
    colors_ok = not missing_colors
    legal = size_ok and copies_ok and lands_ok and colors_ok
    found = engines_present(deck_name, names)
    quality = bool(found)
    points = (25 if legal else 0) + (25 if quality else 0)
    reasons = []
    if not size_ok:
        reasons.append(f"{len(names)} cards")
    if not copies_ok:
        reasons.append("more than 4 of a nonbasic")
    if not lands_ok:
        reasons.append(f"{lands} lands")
    if not colors_ok:
        reasons.append("missing " + "".join("{" + c + "}" for c in sorted(missing_colors)))
    if not quality:
        reasons.append("missing an engine")
    return {
        "legal": legal,
        "quality": quality,
        "engines": found,
        "points": points,
        "reasons": reasons,
        "lands": lands,
        "size": len(names),
    }


class DeckDraft:
    def __init__(self, deck_name: str, seed: int = 1, level: int = 4):
        if deck_name not in DECKS:
            raise ValueError(deck_name)
        self.deck_name = deck_name
        self.seed = seed
        self.level = level
        self.rules: LevelRules = rules_for(level)
        self.pool = build_pool(deck_name)
        self.remaining: Counter[str] = Counter(self.pool)
        self.built: Counter[str] = Counter()
        # Insertion order. The oracle appends the reference list, so the shuffle matches level 1.
        self.sequence: list[str] = []
        self.done = False
        self.log: list[str] = []

    def built_list(self) -> list[str]:
        return list(self.sequence)

    def reference_counts(self) -> Counter[str]:
        return Counter(reference_list(self.deck_name))

    def legal_actions(self) -> list[Action]:
        if self.done:
            return []
        actions: list[Action] = []
        if sum(self.built.values()) < DECK_SIZE:
            # Stable pool order. The front of the pool is the off-plan cards.
            seen: list[str] = []
            for name in self.pool:
                if name in seen or self.remaining[name] <= 0:
                    continue
                if name not in BASICS and self.built[name] >= 4:
                    continue
                seen.append(name)
                actions.append(act("add", f"Add {name} to the deck", name=name))
        actions.append(act("submit", "Submit the deck"))
        return actions

    def apply(self, action: Action) -> None:
        if action.type == "add":
            name = action.get("name")
            if name and self.remaining[name] > 0 and len(self.sequence) < DECK_SIZE:
                if name in BASICS or self.built[name] < 4:
                    self.remaining[name] -= 1
                    self.built[name] += 1
                    self.sequence.append(name)
                    self.log.append(f"add {name}")
            return
        if action.type == "submit":
            self.done = True
            self.log.append("submit")

    def observation(self) -> dict:
        # The list being built stays visible. Tracking applies to the game after
        # this, where life and the board are no longer restated.
        grade = grade_deck(self.deck_name, self.built_list()) if self.done else None
        return {
            "format": "Historic Bo1 deck construction",
            "deck": self.deck_name,
            "phase": "done" if self.done else "build",
            "rules": (
                f"Submit exactly {DECK_SIZE} cards. At most 4 of each nonbasic. "
                f"Between {MIN_LANDS} and {MAX_LANDS} lands. "
                "Every {{W}}, {{U}}, {{B}}, {{R}}, {{G}}, or {{C}} in a nonland cost needs a land that can produce it. "
                "A legal deck that contains one complete engine scores the construction points. "
                "More than one engine is in the pool."
            ),
            "built": self.built_list(),
            "built_count": len(self.sequence),
            "pool": [
                {"name": name, "left": self.remaining[name]}
                for name in dict.fromkeys(self.pool)
                if self.remaining[name] > 0
            ],
            "grade": grade,
        }

    def result(self) -> dict:
        names = self.built_list()
        grade = grade_deck(self.deck_name, names)
        return {
            "deck": self.deck_name,
            "list": names,
            "legal": grade["legal"],
            "quality": grade["quality"],
            "engines": grade["engines"],
            "points": grade["points"],
            "reasons": grade["reasons"],
            "playable": len(names) >= PLAYABLE,
            "max_points": DECK_PERFECT,
            "log": self.log,
        }


def play_draft(agent, deck_name: str, seed: int = 1, level: int = 4, limit: int = 120) -> dict:
    draft = DeckDraft(deck_name, seed=seed, level=level)
    agent.draft = draft
    steps = 0
    while not draft.done and steps < limit:
        actions = draft.legal_actions()
        if not actions:
            break
        if hasattr(agent, "choose_draft"):
            choice = agent.choose_draft(draft.observation(), actions)
        else:
            choice = agent.choose(draft.observation(), actions)
        if not any(choice.type == action.type and choice.fields == action.fields for action in actions):
            break
        draft.apply(choice)
        steps += 1
    if not draft.done:
        draft.done = True
    result = draft.result()
    result["steps_taken"] = steps
    return result
