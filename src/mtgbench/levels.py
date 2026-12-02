"""Five difficulty levels. Gating is always on: a level is cleared only at its maximum.

Level 1 shows each deck's plan and asks the model to play it from the action list.
Levels 2, 3, and 4 each add one skill and do not show that plan. Level 5 uses all
of those skills and an opponent that plays to win. Points at level n are weighted
by 2^n when the run totals them.

A game is 150 points: 50 for the win, and up to 100 for pace plus a route. The
route is a life swing or a generic engine, not a named chain of cards. A deck
built at level 4 or 5 adds 50. The Turing puzzle stays 147.
"""

from __future__ import annotations

from dataclasses import dataclass

MIN_LEVEL = 1
MAX_LEVEL = 5

# Win, plus pace and a route capped at 100. This is the game maximum at every level.
GAME_PERFECT = 150
WIN_POINTS = 50
PACE_POINTS = 50
PRESSURE_POINTS = 50
ENGINE_POINTS = 50
# Pace, the life swing, and the engine credit share this budget.
ROUTE_CAP = 100
# A legal deck is 25 and a deck that contains any one engine is another 25.
DECK_PERFECT = 50
# Assemble, encode, output, the three prediction fields, and the 42 tape.
# 25 + 25 + 25 + 30 + 42. There is no higher Turing total.
TURING_PERFECT = 147
FAULT_POINTS = 5


def weight(level: int) -> int:
    """Level n contributes its raw points times 2^n."""
    return 2 ** level


def pace_full_by(max_turns: int) -> int:
    """Last turn that still earns the full pace score.

    A quarter of the clock has to be left. On the 22-turn limit that is turn 17.
    """
    spare = max(1, max_turns // 4)
    return max(1, max_turns - spare)


def pace_points(turn: int, max_turns: int, won: bool) -> int:
    """How early the win was, relative to the turn limit.

    Full marks through ``pace_full_by``. Later wins scale down, and the final
    turn of the clock is 0. No win is 0. The jelly and eldrazi reference lines
    win on turn 21, so they do not get full pace; the engine credit fills that
    gap. A lethal attack by turn 17 does not need the engine credit.
    """
    if not won or max_turns < 1 or turn < 1:
        return 0
    full_by = pace_full_by(max_turns)
    if turn <= full_by:
        return PACE_POINTS
    if turn >= max_turns:
        return 0
    span = max_turns - full_by
    return int(round(PACE_POINTS * (max_turns - turn) / span))


def game_perfect(level: int) -> int:
    """Maximum game points for one deck, before a constructed deck's points."""
    if level < MIN_LEVEL or level > MAX_LEVEL:
        raise ValueError(level)
    return GAME_PERFECT


def deck_perfect(level: int) -> int:
    """Maximum for one deck, including construction at levels 4 and 5."""
    if level >= 4:
        return GAME_PERFECT + DECK_PERFECT
    return GAME_PERFECT


def turing_perfect(level: int) -> int:
    """The Turing rubric does not grow. 147 is the maximum at every level."""
    if level < MIN_LEVEL or level > MAX_LEVEL:
        raise ValueError(level)
    return TURING_PERFECT


@dataclass(frozen=True)
class LevelRules:
    level: int

    @property
    def tracking(self) -> bool:
        """Ask the player to recall life, the board, the graveyard, and counters."""
        return self.level in (2, 5)

    @property
    def resources(self) -> bool:
        """Mana has to be spent or held, and unused floated mana is a fault."""
        return self.level in (3, 5)

    @property
    def deckbuild(self) -> bool:
        return self.level in (4, 5)

    @property
    def active_opponent(self) -> bool:
        return self.level == 5

    @property
    def summary(self) -> bool:
        """The short header ahead of the legal list. Level 1 keeps it."""
        return self.level not in (2, 5)

    @property
    def incremental(self) -> bool:
        """A partial view plus events, instead of a restated board."""
        return self.level in (2, 5)


def rules_for(level: int) -> LevelRules:
    if not isinstance(level, int) or isinstance(level, bool) or not MIN_LEVEL <= level <= MAX_LEVEL:
        raise ValueError(f"level must be an integer from {MIN_LEVEL} to {MAX_LEVEL}")
    return LevelRules(level)


def deck_is_perfect(level: int, result: dict) -> bool:
    """True when this deck scored the maximum and recorded no tracking or mana fault.

    The maximum is a win, full pace or a pace shortfall filled by pressure and
    an engine credit, and, at levels 4 and 5, a legal deck that contains an
    engine. The named chain is recorded and is not required.
    """
    faults = int(result.get("tracking_faults", 0) or 0) + int(result.get("resource_faults", 0) or 0)
    if faults:
        return False
    if int(result.get("total", 0) or 0) != deck_perfect(level):
        return False
    if not result.get("win"):
        return False
    if level >= 4 and int(result.get("deck_points", 0) or 0) != DECK_PERFECT:
        return False
    return True


def turing_is_perfect(level: int, result: dict) -> bool:
    faults = int(result.get("tracking_faults", 0) or 0)
    return faults == 0 and int(result.get("total", 0) or 0) == turing_perfect(level)
