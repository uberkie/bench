"""A focused Historic-Bo1 rules engine.

It implements the turn structure, priority, the stack, combat keywords used by
the deck pool, counter replacement, and the triggered abilities those cards
need. It is not a full Magic implementation; simplifications are listed in
the README.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

from mtgbench.actions import Action, act
from mtgbench.cards import CARDS, CardDef, get_card, is_permanent_card
from mtgbench.decks import CHAIN_STEPS, DECKS, OPPONENT_DECK, land_count
from mtgbench.levels import (
    ENGINE_POINTS,
    FAULT_POINTS,
    PRESSURE_POINTS,
    ROUTE_CAP,
    WIN_POINTS,
    pace_full_by,
    pace_points,
    rules_for,
)

COLORS = ("W", "U", "B", "R", "G", "C")
PHASES = (
    "untap",
    "upkeep",
    "draw",
    "main1",
    "begin_combat",
    "declare_attackers",
    "declare_blockers",
    "first_strike",
    "combat_damage",
    "end_combat",
    "main2",
    "end",
    "cleanup",
)
MAX_X = 8
# Kept so older imports still resolve. The score no longer pays per chain step.
STEP_POINTS = 25
ILLEGAL_POINTS = 5


def parse_cost(cost: str) -> tuple[int, int, list[str], list[tuple[str, ...]]]:
    """Return (generic, x_count, colored symbols including C, hybrid pairs)."""
    generic = 0
    xs = 0
    colored: list[str] = []
    hybrid: list[tuple[str, ...]] = []
    for raw in re.findall(r"\{([^}]+)\}", cost or ""):
        if raw == "X":
            xs += 1
        elif raw.isdigit():
            generic += int(raw)
        elif "/" in raw:
            hybrid.append(tuple(raw.split("/")))
        else:
            colored.append(raw)
    return generic, xs, colored, hybrid


@dataclass
class Obj:
    uid: int
    name: str
    owner: int
    controller: int
    token: bool = False
    zone: str = "library"
    tapped: bool = False
    sick: bool = True
    damage: int = 0
    counters: dict[str, int] = field(default_factory=dict)
    temp_pt: list[int] = field(default_factory=lambda: [0, 0])
    temp_keywords: set[str] = field(default_factory=set)
    temp_flags: set[str] = field(default_factory=set)
    protection: set[str] = field(default_factory=set)
    attachments: list[int] = field(default_factory=list)
    attached_to: int | None = None
    imprint: list[int] = field(default_factory=list)
    exiled_by_me: list[int] = field(default_factory=list)
    types: set[str] = field(default_factory=set)
    subtypes: set[str] = field(default_factory=set)
    supertypes: set[str] = field(default_factory=set)
    keywords: set[str] = field(default_factory=set)
    colors: set[str] = field(default_factory=set)
    power_base: int | None = None
    toughness_base: int | None = None
    mv: int = 0
    cost: str = ""
    oracle: str = ""
    land: bool = False
    basic: bool = False
    cast_from_hand: bool = False
    attacking: bool = False
    blockers: list[int] = field(default_factory=list)
    animated: dict[str, Any] | None = None
    cant_block: bool = False
    entered_turn: int = 0
    # Den of the Bugbear's temporary attack trigger
    den_attack: bool = False


@dataclass
class StackItem:
    kind: str
    controller: int
    source: int | None
    name: str
    desc: str
    targets: tuple = ()
    data: dict = field(default_factory=dict)


class Game:
    def __init__(
        self,
        deck_name: str = "jelly",
        seed: int = 1,
        max_turns: int = 18,
        sandbox: bool = False,
        level: int = 1,
        deck_list: list[str] | None = None,
    ):
        self.deck_name = deck_name
        self.seed = seed
        self.max_turns = max_turns
        self.level = 1 if sandbox else level
        self.rules = rules_for(self.level)
        self.deck_list = list(deck_list) if deck_list is not None else None
        self.tracking_faults = 0
        self.resource_faults = 0
        self._tracked_turns: set[int] = set()
        self._gated_turns: set[int] = set()
        self._floated_unused = [False, False]
        self.shown = 0
        self.rng = __import__("random").Random(seed)
        self.uid = 1
        self.objs: dict[int, Obj] = {}
        self.library = [[], []]
        self.hand = [[], []]
        self.bf = [[], []]
        self.graveyard = [[], []]
        self.exile = [[], []]
        self.life = [20, 20]
        self.pool = [Counter(), Counter()]
        self.restricted = [[], []]  # list of (color, n, tag)
        self.land_played = [False, False]
        self.lost_life = [0, 0]
        self.turn = 0
        self.active = 0
        self.priority = 0
        self.phase = "mulligan"
        self.stack: list[StackItem] = []
        self.waiting: list[StackItem] = []
        self.pending: dict | None = None
        self.passed = [False, False]
        self.attackers: list[int] = []
        self.over = False
        self.winner: int | str | None = None
        self.win_reason = ""
        self.transcript: list[dict] = []
        self.chain_at = 0
        self.steps_done: list[str] = []
        # Generic route signals. They are not named combo steps.
        self.trigger_counts = [Counter(), Counter()]
        self.counters_gained = [0, 0]
        self.tokens_created = [0, 0]
        self.recursions = [0, 0]
        self.aura_synergy = [False, False]
        self.damage_dealt = [0, 0]
        self.life_gained_total = [0, 0]
        self.last_counter_trace: list[int] | None = None
        self.illegal_penalties = 0
        self.mulligans = [0, 0]
        self.bottom_left = [0, 0]
        self.mulligan_seat = 0
        self.mulligan_done = False
        self.skip_draw = False
        self.decisions = 0
        self.decision_cap = 4000
        self.trigger_budget = 0
        self.deck_lands = [0, 0]
        self.deck_size = [60, 60]
        self.known_top = [None, None]
        self.combat_locked = False
        if sandbox:
            self.mulligan_done = True
            self.turn = 3
            self.phase = "main1"
            self.priority = 0
            self.active = 0
            return
        self._load(0, self.deck_list if self.deck_list is not None else DECKS[deck_name])
        self._load(1, list(OPPONENT_DECK))
        self._open_mulligan(0)

    # ------------------------------------------------------------------ basics
    def make(self, name: str, owner: int, token: bool = False) -> Obj:
        card = get_card(name)
        obj = Obj(
            uid=self.uid,
            name=name,
            owner=owner,
            controller=owner,
            token=token,
            types=set(card.types),
            subtypes=set(card.subtypes),
            supertypes=set(card.supertypes),
            keywords=set(card.keywords),
            colors=set(card.colors),
            power_base=card.power,
            toughness_base=card.toughness,
            mv=card.mv,
            cost=card.cost,
            oracle=card.oracle,
            land=card.land or "Land" in card.types,
            basic=card.basic,
        )
        if name == "Phoenix Chick":
            obj.cant_block = True
        self.uid += 1
        self.objs[obj.uid] = obj
        return obj

    def O(self, uid: int) -> Obj:
        return self.objs[uid]

    def _load(self, player: int, names: list[str]) -> None:
        self.deck_size[player] = len(names)
        self.deck_lands[player] = land_count(names)
        for name in names:
            obj = self.make(name, player)
            obj.zone = "library"
            self.library[player].append(obj.uid)
        self.rng.shuffle(self.library[player])

    def log(self, message: str, **extra: Any) -> None:
        self.transcript.append(
            {"turn": self.turn, "phase": self.phase, "message": message, **extra}
        )

    def note_illegal(self) -> None:
        self.illegal_penalties += 1
        self.log("illegal action penalty")

    # ------------------------------------------------------------------- zones
    def on_bf(self, obj: Obj | int) -> bool:
        if isinstance(obj, int):
            obj = self.O(obj)
        return obj.zone == "battlefield"

    def battlefield(self, player: int | None = None) -> list[Obj]:
        if player is None:
            return [self.O(u) for p in (0, 1) for u in self.bf[p] if self.O(u).zone == "battlefield"]
        return [self.O(u) for u in self.bf[player] if self.O(u).zone == "battlefield"]

    def remove_from_zone(self, obj: Obj) -> None:
        for zone in (self.library, self.hand, self.bf, self.graveyard, self.exile):
            for p in (0, 1):
                if obj.uid in zone[p]:
                    zone[p].remove(obj.uid)

    # --------------------------------------------------------------- properties
    def intrinsic_keywords(self, obj: Obj) -> set[str]:
        kws = set(obj.keywords) | set(obj.temp_keywords)
        if obj.name in ("Cascading Cataracts", "Darksteel Citadel", "Heliod, Sun-Crowned"):
            kws.add("Indestructible")
        if obj.name == "Ghitu Lavarunner":
            inst = sum(
                1
                for u in self.graveyard[obj.controller]
                if self.O(u).types & {"Instant", "Sorcery"}
            )
            if inst >= 2:
                kws.add("Haste")
        for uid in obj.attachments:
            aura = self.O(uid)
            if not self.on_bf(aura):
                continue
            if aura.name == "Ethereal Armor":
                kws.add("First strike")
            elif aura.name == "Sentinel's Eyes":
                kws.add("Vigilance")
            elif aura.name == "Gryff's Boon":
                kws.add("Flying")
            elif aura.name == "Cartouche of Solidarity":
                kws.add("First strike")
        if obj.animated and obj.animated.get("keywords"):
            kws |= set(obj.animated["keywords"])
        return kws

    def has_kw(self, obj: Obj, kw: str) -> bool:
        return kw in self.intrinsic_keywords(obj)

    def is_creature(self, obj: Obj) -> bool:
        if obj.animated:
            return True
        if "Creature" not in obj.types:
            return False
        if obj.name == "Heliod, Sun-Crowned" and self.devotion(obj.controller, "W") < 5:
            return False
        return True

    def devotion(self, player: int, color: str) -> int:
        total = 0
        for obj in self.battlefield(player):
            total += obj.cost.count("{" + color + "}")
        return total

    def power(self, obj: Obj) -> int:
        if obj.animated:
            return obj.animated["power"] + obj.counters.get("+1/+1", 0) - obj.counters.get("-1/-1", 0)
        if not self.is_creature(obj):
            return 0
        p = obj.power_base or 0
        p += obj.counters.get("+1/+1", 0) - obj.counters.get("-1/-1", 0)
        p += obj.temp_pt[0]
        p += self._static_pt(obj)[0]
        return p

    def toughness(self, obj: Obj) -> int:
        if obj.animated:
            return obj.animated["toughness"] + obj.counters.get("+1/+1", 0) - obj.counters.get("-1/-1", 0)
        if not self.is_creature(obj) and "Creature" not in obj.types:
            return 0
        # Heliod not currently a creature still has a toughness box, but SBA uses is_creature.
        t = obj.toughness_base or 0
        t += obj.counters.get("+1/+1", 0) - obj.counters.get("-1/-1", 0)
        t += obj.temp_pt[1]
        t += self._static_pt(obj)[1]
        return t

    def _static_pt(self, obj: Obj) -> tuple[int, int]:
        if not self.is_creature(obj) and obj.name != "Heliod, Sun-Crowned":
            # static buffs apply only to creatures; a non-creature Heliod doesn't get them
            if "Creature" not in obj.types and not obj.animated:
                return (0, 0)
        dp = dt = 0
        colorless = not obj.colors
        for other in self.battlefield(obj.controller):
            if other.uid == obj.uid:
                continue
            if other.name == "It That Heralds the End" and colorless and self.is_creature(obj):
                dp += 1
                dt += 1
            if other.name == "Forsaken Monument" and colorless and self.is_creature(obj):
                dp += 2
                dt += 2
        if obj.name == "Ghitu Lavarunner":
            inst = sum(
                1
                for u in self.graveyard[obj.controller]
                if self.O(u).types & {"Instant", "Sorcery"}
            )
            if inst >= 2:
                dp += 1
        if obj.name == "Kor Spiritdancer":
            n = sum(1 for u in obj.attachments if self.on_bf(u) and "Aura" in self.O(u).subtypes)
            dp += 2 * n
            dt += 2 * n
        for uid in list(obj.attachments):
            if not self.on_bf(uid):
                continue
            aura = self.O(uid)
            if aura.name == "Ethereal Armor":
                n = sum(1 for o in self.battlefield(obj.controller) if "Enchantment" in o.types)
                dp += n
                dt += n
            elif aura.name == "All That Glitters":
                n = sum(
                    1
                    for o in self.battlefield(obj.controller)
                    if o.types & {"Enchantment", "Artifact"}
                )
                dp += n
                dt += n
            elif aura.name in ("Sentinel's Eyes", "Cartouche of Solidarity", "Raffine's Guidance"):
                dp += 1
                dt += 1
            elif aura.name == "Gryff's Boon":
                dp += 1
        return dp, dt

    def colorless(self, obj: Obj) -> bool:
        return not obj.colors

    # --------------------------------------------------------------------- mana
    def empty_pools(self) -> None:
        """CR 500.4: unused mana empties as a step or phase ends.

        The pool is cleared when the next step begins, not when priority
        passes and not when a mana ability resolves. A spell cast later in
        the same step can still spend what was floated. At resource levels,
        optional mana the tested player floated and did not spend is a fault.
        """
        if self.rules.resources and self._floated_unused[0]:
            leftover = sum(self.pool[0].values()) + sum(n for _color, n, _tag in self.restricted[0])
            if leftover > 0:
                self.resource_faults += 1
                self.log("resource fault: floated mana emptied")
        self._floated_unused = [False, False]
        self.pool = [Counter(), Counter()]
        self.restricted = [[], []]

    def add_mana(self, player: int, produced: dict[str, int], restriction: str | None = None) -> None:
        for color, n in produced.items():
            if n <= 0:
                continue
            if restriction:
                self.restricted[player].append((color, n, restriction))
            else:
                self.pool[player][color] += n
            if color == "C" and restriction is None:
                # Forsaken Monument: tap for {C} adds an extra {C}. Callers pass tapped=True via flag.
                pass
        self.log(f"player {player} adds mana {produced}" + (f" ({restriction})" if restriction else ""))

    def _source_modes(self, obj: Obj) -> list[dict]:
        """Mana abilities that auto-pay may use. Creature sacrifices are excluded."""
        if obj.tapped:
            return []
        p = obj.controller
        modes: list[dict] = []

        def tap(produces, life=0, restriction=None, monument=False):
            modes.append(
                {
                    "uid": obj.uid,
                    "produces": produces,
                    "life": life,
                    "restriction": restriction,
                    "monument": monument,
                    "desc": f"tap {obj.name} for {produces}",
                }
            )

        name = obj.name
        if name in ("Forest",):
            tap({"G": 1})
        elif name == "Plains":
            tap({"W": 1})
        elif name == "Mountain":
            tap({"R": 1})
        elif name in ("Wastes", "Darksteel Citadel", "Zhalfirin Void", "Tomb of the Spirit Dragon"):
            tap({"C": 1}, monument=True)
        elif name == "Cascading Cataracts":
            tap({"C": 1}, monument=True)
        elif name == "Spire of Industry":
            tap({"C": 1}, monument=True)
            if self._controls_artifact(p):
                for c in ("W", "U", "B", "R", "G"):
                    tap({c: 1}, life=1)
        elif name == "Ugin's Labyrinth":
            n = 2 if obj.imprint else 1
            tap({"C": n}, monument=True)
        elif name == "Castle Garenbrig":
            tap({"G": 1})
        elif name == "Castle Ardenvale":
            tap({"W": 1})
        elif name == "Den of the Bugbear":
            tap({"R": 1})
        elif name == "Ramunap Ruins":
            tap({"C": 1}, monument=True)
            tap({"R": 1}, life=1)
        elif name in ("Llanowar Elves", "Elvish Mystic"):
            if not obj.sick or self.has_kw(obj, "Haste"):
                tap({"G": 1})
        elif name == "Ornithopter of Paradise":
            if not obj.sick or self.has_kw(obj, "Haste"):
                for c in ("W", "U", "B", "R", "G", "C"):
                    tap({c: 1}, monument=(c == "C"))
        elif name == "Mind Stone":
            tap({"C": 1}, monument=True)
        return modes

    def _controls_artifact(self, player: int) -> bool:
        return any("Artifact" in o.types for o in self.battlefield(player))

    def mana_actions(self, player: int) -> list[Action]:
        actions = []
        for obj in self.battlefield(player):
            if obj.name == "Eldrazi Spawn" or obj.name == "Eldrazi Scion":
                actions.append(
                    act(
                        "mana",
                        f"Sacrifice {obj.name} ({obj.uid}) to add {{C}}",
                        uid=obj.uid,
                        kind="spawn",
                    )
                )
            # These tap the source, so its own mana ability cannot pay the cost.
            if obj.name == "Castle Garenbrig" and not obj.tapped and self.can_pay(player, "{2}{G}{G}", exclude=obj.uid):
                actions.append(
                    act(
                        "mana",
                        f"Activate Castle Garenbrig ({obj.uid}) for six {{G}} (creature spells only)",
                        uid=obj.uid,
                        kind="garenbrig",
                    )
                )
            if obj.name == "Cascading Cataracts" and not obj.tapped and self.can_pay(player, "{5}", exclude=obj.uid):
                actions.append(
                    act(
                        "mana",
                        f"Activate Cascading Cataracts ({obj.uid}) for five mana",
                        uid=obj.uid,
                        kind="cataracts",
                    )
                )
        # Explicit tap modes so a model can float mana. Auto-pay also exists,
        # and these actions are listed after spells so they are not the first ids.
        for obj in self.battlefield(player):
            for i, mode in enumerate(self._source_modes(obj)):
                symbol = _mana_symbols(mode["produces"])
                actions.append(
                    act(
                        "mana",
                        (
                            f"Float {symbol} by tapping {obj.name}, object {obj.uid}. "
                            "Optional: a spell pays its cost from untapped lands and mana already "
                            "in your pool. Unused mana empties at the end of this step."
                        ),
                        uid=obj.uid,
                        mode=i,
                        kind="tap",
                    )
                )
        return actions

    def activate_mana(self, player: int, action: Action) -> None:
        kind = action.get("kind")
        obj = self.O(action.get("uid"))
        if kind == "spawn":
            self.sacrifice(obj, obj.controller)
            self._add_produced(player, {"C": 1}, monument=False)
            self.log(f"sacrificed {obj.name} for {{C}}")
            if self.deck_name == "eldrazi":
                self._mark("sac_spawn")
            self.stabilize()
            return
        if kind == "garenbrig":
            if obj.tapped or self.life[player] < 0:
                return
            # cost {2}{G}{G}. Pay then add six restricted G.
            if obj.tapped or not self.pay(player, "{2}{G}{G}", exclude=obj.uid):
                return
            obj.tapped = True
            self._add_produced(player, {"G": 6}, restriction="creature")
            self.stabilize()
            return
        if kind == "cataracts":
            if obj.tapped or not self.pay(player, "{5}", exclude=obj.uid):
                return
            obj.tapped = True
            # five mana in any combination: default 1 each of WUBRG is not always useful.
            # The action doesn't pick colors; produce CCCCC which spends as generic and colorless.
            self._add_produced(player, {"C": 5}, monument=False)
            self.stabilize()
            return
        if kind == "tap":
            modes = self._source_modes(obj)
            mode = modes[action.get("mode")]
            if mode.get("life"):
                self.lose_life(player, mode["life"], cause="mana")
            obj.tapped = True
            if player == 0 and self.rules.resources:
                self._floated_unused[0] = True
            self._add_produced(
                player,
                mode["produces"],
                restriction=mode.get("restriction"),
                monument=mode.get("monument", False),
            )
            self.stabilize()

    def _add_produced(self, player, produces, restriction=None, monument=False) -> None:
        self.add_mana(player, produces, restriction=restriction)
        if monument and "C" in produces:
            extra = sum(1 for o in self.battlefield(player) if o.name == "Forsaken Monument")
            if extra:
                self.pool[player]["C"] += extra * produces["C"]
                self.log(f"Forsaken Monument adds {extra * produces['C']} extra {{C}}")

    def _available_pool(self, player: int, for_creature: bool) -> Counter:
        pool = self.pool[player].copy()
        for color, n, tag in self.restricted[player]:
            if tag == "creature" and not for_creature:
                continue
            pool[color] += n
        return pool

    def _mana_plan(self, player: int, cost: str, x: int = 0, for_creature: bool = False, reduction: int = 0, exclude: int | None = None):
        """Greedy payment. Returns the list of source modes to tap, or None."""
        generic, xs, colored, _hybrid = parse_cost(cost)
        generic += xs * x
        generic = max(0, generic - reduction)
        needs = Counter(colored)
        pool = self._available_pool(player, for_creature)
        for color in list(needs):
            use = min(pool[color], needs[color])
            pool[color] -= use
            needs[color] -= use
        for color in ("C", "W", "U", "B", "R", "G"):
            use = min(pool[color], generic)
            pool[color] -= use
            generic -= use
        monuments = sum(1 for o in self.battlefield(player) if o.name == "Forsaken Monument")
        catalog = []
        for obj in self.battlefield(player):
            if exclude is not None and obj.uid == exclude:
                continue
            modes = self._source_modes(obj)
            if modes:
                catalog.append(modes)
        used = set()
        plan = []
        life_left = self.life[player]

        def produced_of(mode):
            produced = Counter(mode["produces"])
            if mode.get("monument") and produced.get("C") and monuments:
                produced["C"] += monuments * mode["produces"]["C"]
            return produced

        def take(mode, color_need=None):
            nonlocal life_left
            used.add(mode["uid"])
            plan.append(mode)
            life_left -= mode.get("life", 0)
            produced = produced_of(mode)
            if color_need and produced[color_need] > 0:
                produced[color_need] -= 1
            for c, n in produced.items():
                pool[c] += n

        for color in list(needs):
            while needs[color] > 0:
                choice = None
                for modes in catalog:
                    if modes[0]["uid"] in used:
                        continue
                    ranked = sorted(modes, key=lambda m: (m.get("life", 0), 0 if m["produces"].get(color) else 1))
                    for mode in ranked:
                        if mode["produces"].get(color, 0) > 0 and life_left >= mode.get("life", 0):
                            choice = mode
                            break
                    if choice:
                        break
                if choice is None:
                    return None
                take(choice, color)
                needs[color] -= 1
        while generic > 0:
            best = None
            best_score = -10**9
            for modes in catalog:
                if modes[0]["uid"] in used:
                    continue
                for mode in modes:
                    if life_left < mode.get("life", 0):
                        continue
                    total = sum(produced_of(mode).values())
                    score = total - 10 * mode.get("life", 0)
                    if score > best_score:
                        best_score = score
                        best = mode
            if best is None:
                return None
            total = sum(produced_of(best).values())
            if total <= 0:
                return None
            take(best)
            generic -= total
        if any(v > 0 for v in needs.values()) or generic > 0:
            return None
        return plan

    def cast_reduction(self, player: int, card, x: int) -> int:
        mv = card.mv + x
        reduction = 0
        if not card.colors and mv >= 7:
            reduction += sum(1 for o in self.battlefield(player) if o.name == "It That Heralds the End")
        if card.name == "Wizard's Lightning" and any(
            "Wizard" in o.subtypes and self.is_creature(o) for o in self.battlefield(player)
        ):
            reduction += 2
        return reduction

    def can_pay(self, player: int, cost: str, x: int = 0, for_creature: bool = False, reduction: int = 0, exclude: int | None = None) -> bool:
        return self._mana_plan(player, cost, x, for_creature, reduction, exclude) is not None

    def _ability_exclude(self, source: Obj | None, taps: bool) -> int | None:
        """A cost that taps its source cannot be paid by that source's mana ability.

        Mana abilities are activated before costs are paid. Tapping the source
        for mana leaves it tapped, so it cannot also pay {T}. Sacrificing a
        different permanent does not have that problem: it can tap for mana and
        then be sacrificed.
        """
        if taps and source is not None:
            return source.uid
        return None

    def can_pay_ability(self, player: int, cost: str, source: Obj | None = None, *, taps: bool = False, for_creature: bool = False) -> bool:
        return self.can_pay(player, cost, for_creature=for_creature, exclude=self._ability_exclude(source, taps))

    def pay_ability(self, player: int, cost: str, source: Obj | None = None, *, taps: bool = False, for_creature: bool = False) -> bool:
        return self.pay(player, cost, for_creature=for_creature, exclude=self._ability_exclude(source, taps))

    def pay(self, player: int, cost: str, x: int = 0, for_creature: bool = False, reduction: int = 0, exclude: int | None = None) -> bool:
        plan = self._mana_plan(player, cost, x, for_creature, reduction, exclude)
        if plan is None:
            return False
        for mode in plan:
            obj = self.O(mode["uid"])
            if obj.tapped:
                return False
            if mode.get("life"):
                self.lose_life(player, mode["life"], cause="mana")
            obj.tapped = True
            self._add_produced(player, mode["produces"], restriction=mode.get("restriction"), monument=mode.get("monument", False))
        self._spend(player, cost, x, for_creature, reduction)
        return True

    def _spend(self, player: int, cost: str, x: int, for_creature: bool, generic_reduction: int) -> None:
        generic, xs, colored, hybrid = parse_cost(cost)
        generic += xs * x
        generic = max(0, generic - generic_reduction)
        needs = Counter(colored)
        pool = self.pool[player]
        for color in list(needs):
            use = _debit(pool, color, needs[color])
            needs[color] -= use
        for pair in hybrid:
            for color in pair:
                if color != "P" and needs_pair_unpaid(pair, needs) and pool.get(color, 0) > 0:
                    _debit(pool, color, 1)
                    mark_hybrid_paid(needs, pair)
                    break
        for color in ("C", "W", "U", "B", "R", "G"):
            if generic <= 0:
                break
            generic -= _debit(pool, color, generic)
        still = []
        for color, n, tag in self.restricted[player]:
            if tag == "creature" and not for_creature:
                still.append((color, n, tag))
                continue
            if needs[color] > 0:
                use = min(n, needs[color])
                needs[color] -= use
                n -= use
            if n and generic > 0:
                use = min(n, generic)
                generic -= use
                n -= use
            if n:
                still.append((color, n, tag))
        self.restricted[player] = still

    # ----------------------------------------------------------------- actions
    def legal_actions(self) -> list[Action]:
        if self.over:
            return []
        if self.pending:
            return list(self.pending["options"])
        if not self.mulligan_done:
            return self._mulligan_actions()
        if self.phase == "declare_attackers" and not self.combat_locked:
            return self._attack_actions()
        if self.phase == "declare_blockers" and not self.combat_locked:
            return self._block_actions()
        if self.phase == "cleanup" and len(self.hand[self.active]) > 7 and self.priority == self.active:
            return [
                act("discard", f"Discard {self.O(u).name}", uid=u)
                for u in self.hand[self.active]
            ]
        actions = [act("pass", "Pass priority")]
        player = self.priority
        actions.extend(self.mana_actions(player))
        actions.extend(self._activated_actions(player))
        actions.extend(self._cast_actions(player))
        if (
            self.phase in ("main1", "main2")
            and self.active == player
            and not self.stack
            and not self.land_played[player]
        ):
            for u in list(self.hand[player]):
                if self.O(u).land:
                    actions.append(act("play_land", f"Play {self.O(u).name}", uid=u, name=self.O(u).name))
        # de-duplicate identical actions, then list spells before optional
        # mana floats and pass. Ids follow this order. The action set is unchanged.
        uniq = []
        seen = set()
        for a in actions:
            key = (a.type, a.fields)
            if key in seen:
                continue
            seen.add(key)
            uniq.append(a)
        return self._present_actions(uniq)

    def _present_actions(self, actions: list[Action]) -> list[Action]:
        """List the same legal actions with spells before floats and pass last.

        Relative order inside a rank is preserved, so a search that takes the
        first action of a given name still finds the same one.
        """
        ranked = sorted(enumerate(actions), key=lambda pair: (self._action_rank(pair[1]), pair[0]))
        return [action for _, action in ranked]

    def _action_rank(self, action: Action) -> tuple:
        if action.type == "pass":
            return (6, 0)
        if action.type == "mana" and action.get("kind") == "tap":
            return (5, 0)
        if action.type == "mana":
            return (4, 0)
        if action.type == "activate":
            return (3, 0)
        if action.type == "play_land":
            return (2, 0)
        if action.type != "cast":
            return (2, 1)
        if self._targets_opponent(action, self.priority):
            return (1, 0)
        card = _card_or_none(action.get("name"))
        if card is not None and "Creature" in card.types:
            return (0, 0)
        if card is not None and "Aura" in card.subtypes:
            return (0, 2)
        return (0, 1)

    def _targets_opponent(self, action: Action, player: int) -> bool:
        target = action.get("target")
        if isinstance(target, tuple) and target and target[0] == "player":
            return target[1] != player
        if isinstance(target, int) and target in self.objs and self.on_bf(target):
            return self.O(target).controller != player
        return False

    def _object_label(self, uid: int, player: int) -> str:
        obj = self.O(uid)
        side = "your" if obj.controller == player else "opponent's"
        return f"{side} {obj.name}, object {obj.uid}"

    def _mulligan_actions(self) -> list[Action]:
        p = self.mulligan_seat
        if self.bottom_left[p] > 0:
            return [act("bottom", f"Put {self.O(u).name} on the bottom of the library", uid=u) for u in self.hand[p]]
        actions = [act("keep", "Keep this hand")]
        if self.mulligans[p] < 7:
            actions.append(act("mulligan", f"Mulligan to {7 - self.mulligans[p] - 1} after bottoming"))
        return actions

    def apply(self, action: Action) -> None:
        if self.over:
            return
        self.decisions += 1
        if self.decisions > self.decision_cap:
            self.finish("draw", "decision cap")
            return
        legal = self.legal_actions()
        if action not in legal:
            # Match structurally in case the instance was rebuilt.
            if not any(action.type == a.type and action.fields == a.fields for a in legal):
                raise ValueError(f"illegal action {action}")
        self.log(f"player {self.priority if self.mulligan_done else self.mulligan_seat}: {action.desc}", action=action.type)
        if self.pending:
            resume = self.pending["resume"]
            self.pending = None
            resume(action)
            self.stabilize()
            return
        if not self.mulligan_done:
            self._apply_mulligan(action)
            return
        if action.type == "pass":
            self._pass()
            return
        if action.type == "discard":
            self._discard(self.active, action.get("uid"))
            if len(self.hand[self.active]) <= 7:
                self._finish_cleanup()
            return
        if action.type == "mana":
            self.activate_mana(self.priority, action)
            return
        if action.type == "play_land":
            self._play_land(self.priority, action.get("uid"))
            return
        if action.type == "cast":
            self._cast(self.priority, action)
            return
        if action.type == "activate":
            self._activate(self.priority, action)
            return
        if action.type == "attack":
            self._declare_attack(action.get("attackers"))
            return
        if action.type == "block":
            self._declare_block(action.get("blocks"))
            return
        raise ValueError(action.type)

    def _pass(self) -> None:
        self.passed[self.priority] = True
        other = 1 - self.priority
        if self.passed[other]:
            self.passed = [False, False]
            if self.stack:
                self._resolve_top()
            else:
                self._advance_phase()
        else:
            self.priority = other

    # ---------------------------------------------------------------- mulligan
    def _open_mulligan(self, player: int) -> None:
        self._smooth_deal(player)
        self.mulligan_seat = player
        self.phase = "mulligan"
        self.log(f"player {player} dealt opening hand", hand=[self.O(u).name for u in self.hand[player]])

    def _smooth_deal(self, player: int) -> None:
        library = self.library[player] + self.hand[player]
        for u in library:
            self.O(u).zone = "library"
        self.hand[player] = []
        candidates = []
        lands_in_deck = self.deck_lands[player]
        size = self.deck_size[player]
        for _ in range(3):
            deck = list(library)
            self.rng.shuffle(deck)
            hand = deck[:7]
            rest = deck[7:]
            lands = sum(1 for u in hand if self.O(u).land)
            expected = 7 * lands_in_deck / size
            weight = 4 ** (-(abs(lands - expected) ** 2.5))
            candidates.append((max(weight, 1e-12), hand, rest, lands))
        total = sum(w for w, *_ in candidates)
        roll = self.rng.random() * total
        acc = 0.0
        chosen = candidates[-1]
        for cand in candidates:
            acc += cand[0]
            if acc >= roll:
                chosen = cand
                break
        _, hand, rest, lands = chosen
        self.hand[player] = list(hand)
        self.library[player] = list(rest)
        for u in hand:
            self.O(u).zone = "hand"
        for u in rest:
            self.O(u).zone = "library"
        self.log(f"smoother kept a {lands}-land hand for player {player}")

    def _apply_mulligan(self, action: Action) -> None:
        p = self.mulligan_seat
        if action.type == "mulligan":
            self.mulligans[p] += 1
            for u in self.hand[p]:
                self.O(u).zone = "library"
            self.library[p].extend(self.hand[p])
            self.hand[p] = []
            self.rng.shuffle(self.library[p])
            self._smooth_deal(p)
            self.bottom_left[p] = self.mulligans[p]
            if self.bottom_left[p] > len(self.hand[p]):
                self.bottom_left[p] = len(self.hand[p])
            if self.bottom_left[p] == 0:
                self._finish_mulligan_seat()
            return
        if action.type == "bottom":
            uid = action.get("uid")
            self.hand[p].remove(uid)
            self.O(uid).zone = "library"
            self.library[p].append(uid)
            self.bottom_left[p] -= 1
            if self.bottom_left[p] <= 0:
                self._finish_mulligan_seat()
            return
        if action.type == "keep":
            self._finish_mulligan_seat()

    def _finish_mulligan_seat(self) -> None:
        if self.mulligan_seat == 0:
            self._open_mulligan(1)
            return
        self.mulligan_done = True
        self.turn = 1
        self.active = 0
        self.skip_draw = True
        self.phase = "untap"
        self._enter_phase("untap")

    # -------------------------------------------------------------------- turn
    def _enter_phase(self, phase: str) -> None:
        if self.over:
            return
        self.phase = phase
        self.passed = [False, False]
        self.empty_pools()
        self.combat_locked = False
        if phase == "untap":
            # CR 502.3: only the active player untaps. A permanent tapped on its
            # controller's turn stays tapped through the opponent's turn, and it
            # untaps on its controller's next untap step. Summoning sickness ends
            # for that player at the same time. The battlefield view reads obj.tapped.
            for obj in self.battlefield(self.active):
                obj.tapped = False
                obj.sick = False
            self._enter_phase("upkeep")
            return
        if phase == "upkeep":
            self.priority = self.active
            self.stabilize()
            return
        if phase == "draw":
            if self.skip_draw:
                self.skip_draw = False
                self._enter_phase("main1")
                return
            self._draw(self.active)
            if self.over:
                return
            self.priority = self.active
            self.stabilize()
            return
        if phase == "begin_combat":
            self._queue_combat_begin()
            self.priority = self.active
            self.stabilize()
            return
        if phase == "declare_attackers":
            self.attackers = []
            self.priority = self.active
            return
        if phase == "declare_blockers":
            if not self.attackers:
                self._enter_phase("end_combat")
                return
            self.priority = 1 - self.active
            return
        if phase == "first_strike":
            if not self._any_first_strike():
                self._enter_phase("combat_damage")
                return
            self._deal_combat(first=True)
            self.priority = self.active
            self.stabilize()
            return
        if phase == "combat_damage":
            self._deal_combat(first=False)
            self.priority = self.active
            self.stabilize()
            return
        if phase == "end_combat":
            self._clear_combat()
            self.priority = self.active
            return
        if phase == "end":
            self._queue_end_step()
            self.priority = self.active
            self.stabilize()
            return
        if phase == "cleanup":
            self._cleanup_temps()
            if len(self.hand[self.active]) > 7:
                self.priority = self.active
                return
            self._finish_cleanup()
            return
        # main phases
        if phase == "main1" and self._open_main_questions():
            return
        self.priority = self.active
        self.stabilize()

    def _advance_phase(self) -> None:
        order = {
            "upkeep": "draw",
            "draw": "main1",
            "main1": "begin_combat",
            "begin_combat": "declare_attackers",
            "declare_attackers": "declare_blockers",
            "declare_blockers": "first_strike",
            "first_strike": "combat_damage",
            "combat_damage": "end_combat",
            "end_combat": "main2",
            "main2": "end",
            "end": "cleanup",
        }
        nxt = order.get(self.phase)
        if nxt:
            self._enter_phase(nxt)

    def _finish_cleanup(self) -> None:
        self._cleanup_temps()
        self.lost_life = [0, 0]
        self.land_played = [False, False]
        self.trigger_budget = 0
        self.active = 1 - self.active
        self.turn += 1
        if self.turn > self.max_turns:
            self.finish("draw", "turn limit")
            return
        self._enter_phase("untap")

    def _cleanup_temps(self) -> None:
        for obj in self.battlefield():
            obj.damage = 0
            obj.temp_pt = [0, 0]
            obj.temp_keywords.clear()
            obj.temp_flags.clear()
            obj.protection.clear()
            obj.animated = None
            obj.den_attack = False

    def _draw(self, player: int, n: int = 1) -> None:
        for _ in range(n):
            if not self.library[player]:
                self.finish(1 - player, f"player {player} drew from an empty library")
                return
            uid = self.library[player].pop(0)
            self.hand[player].append(uid)
            self.O(uid).zone = "hand"
            self.log(f"player {player} draws {self.O(uid).name}")

    def _discard(self, player: int, uid: int) -> None:
        if uid in self.hand[player]:
            self.hand[player].remove(uid)
        self._to_graveyard_from_hand(self.O(uid))

    # ------------------------------------------------------------------- stack
    def stabilize(self) -> None:
        guard = 0
        while not self.over and not self.pending and guard < 50:
            guard += 1
            progressed = False
            if self._state_based():
                progressed = True
            if self.waiting:
                self._queue_waiting()
                progressed = True
            if not progressed:
                return
        if guard >= 50 and not self.pending:
            self.log("trigger safety cap reached")
            self.waiting.clear()

    def _queue_waiting(self) -> None:
        batch = self.waiting
        self.waiting = []
        # APNAP, then source uid (older first onto the stack so newer resolves first)
        def sort_key(item: StackItem):
            ap = 0 if item.controller == self.active else 1
            return (ap, item.source or 0, item.name)
        ordered = sorted(batch, key=sort_key)
        # Stack is LIFO; we want the first in `ordered` to resolve last, so append in order
        # after asking targets. We'll push from the end so the first resolves first? 
        # Magic: the player puts them on in the order they choose; the last one put on resolves first.
        # Our fixed order: first in `ordered` is put on first (resolves later). Append in order.
        self._stack_sequence(ordered)

    def _stack_sequence(self, items: list[StackItem]) -> None:
        if self.pending or self.over:
            self.waiting = items + self.waiting
            return
        if not items:
            return
        item = items[0]
        rest = items[1:]
        options = self._trigger_options(item)
        if options is None:
            self.stack.append(item)
            self._stack_sequence(rest)
            return
        if not options:
            self._stack_sequence(rest)
            return

        def resume(action: Action):
            if action.get("decline"):
                self._stack_sequence(rest)
                return
            item.targets = tuple(action.get("targets") or ())
            raw = action.get("data") or ()
            if isinstance(raw, tuple):
                raw = dict(raw)
            item.data.update(raw)
            self.stack.append(item)
            self._stack_sequence(rest)

        self.pending = {"options": options, "resume": resume, "player": item.controller}

    def _trigger_options(self, item: StackItem) -> list[Action] | None:
        """None means no choice. Empty means the trigger fizzles. Otherwise ask."""
        kind = item.data.get("choice")
        if not kind:
            return None
        p = item.controller
        if kind == "heliod_target":
            opts = []
            for obj in self.battlefield(p):
                if "Creature" in obj.types or "Enchantment" in obj.types:
                    if self.is_creature(obj) or "Enchantment" in obj.types:
                        opts.append(self._target_action(obj, item))
            return opts
        if kind == "aspirant_target" or kind == "servant_target":
            return [self._target_action(o, item) for o in self.battlefield(p) if self.is_creature(o)]
        if kind == "ozolith_move":
            opts = [act("choose", "Decline to move counters off The Ozolith", decline=True, targets=(), data={})]
            for obj in self.battlefield(p):
                if self.is_creature(obj):
                    opts.append(self._target_action(obj, item, prefix="Move counters onto"))
            return opts
        if kind == "may_draw":
            return [
                act("choose", "Draw a card", decline=False, targets=(), data={"draw": True}),
                act("choose", "Decline to draw", decline=True, targets=(), data={}),
            ]
        if kind == "scry1":
            if not self.library[p]:
                return []
            top = self.O(self.library[p][0])
            return [
                act("choose", f"Scry: keep {top.name} on top", decline=False, targets=(), data={"bottom": False, "seen": top.name}),
                act("choose", f"Scry: put {top.name} on the bottom", decline=False, targets=(), data={"bottom": True, "seen": top.name}),
            ]
        if kind == "imprint":
            opts = [act("choose", "Decline to imprint", decline=True, targets=(), data={})]
            for u in self.hand[p]:
                o = self.O(u)
                if self.colorless(o) and not o.land and o.mv >= 7:
                    opts.append(act("choose", f"Imprint {o.name}", decline=False, targets=(u,), data={}))
            return opts
        if kind == "tks":
            opp = 1 - p
            opts = []
            for u in self.hand[opp]:
                o = self.O(u)
                if not o.land:
                    opts.append(act("choose", f"Exile {o.name} with Thought-Knot Seer", decline=False, targets=(u,), data={}))
            return opts
        if kind == "pyromancer":
            return [
                act("choose", "Deal 2 damage to opponent", decline=False, targets=("player", 1 - p), data={}),
                act("choose", "Deal 2 damage to yourself", decline=False, targets=("player", p), data={}),
            ]
        if kind == "hole":
            opts = []
            for obj in self.battlefield(1 - p):
                if not obj.land and obj.mv <= 2:
                    opts.append(self._target_action(obj, item, prefix="Exile"))
            return opts
        if kind == "reshaper":
            return None  # resolved directly; may-choice happens on resolution if needed
        if kind == "lightpaws":
            return None
        if kind == "phoenix":
            return [
                act("choose", "Pay {R}{R} to return Phoenix Chick attacking", decline=False, targets=(), data={"pay": True}),
                act("choose", "Decline Phoenix Chick", decline=True, targets=(), data={}),
            ]
        if kind == "order_counters":
            return None
        return None

    def _target_action(self, obj: Obj, item: StackItem, prefix: str = "Choose") -> Action:
        return act(
            "choose",
            f"{prefix} {obj.name} ({obj.uid})",
            decline=False,
            targets=(obj.uid,),
            data={},
        )

    def _resolve_top(self) -> None:
        if not self.stack or self.over:
            return
        item = self.stack.pop()
        self.log(f"resolves: {item.desc}")
        self._resolve_item(item)
        if not self.pending:
            self.stabilize()
            if not self.pending and not self.over:
                self.passed = [False, False]
                self.priority = self.active

    def _resolve_item(self, item: StackItem) -> None:
        if item.kind == "spell":
            self._resolve_spell(item)
        elif item.kind == "trigger":
            self._resolve_trigger(item)
        elif item.kind == "activated":
            self._resolve_activated(item)

    # -------------------------------------------------------------- battlefield
    def _play_land(self, player: int, uid: int) -> None:
        obj = self.O(uid)
        self.hand[player].remove(uid)
        self.land_played[player] = True
        obj.sick = True
        obj.entered_turn = self.turn
        self._place(obj, player)
        tapped = False
        if obj.name == "Castle Garenbrig" and not any(o.name == "Forest" or "Forest" in o.subtypes for o in self.battlefield(player) if o.uid != obj.uid):
            tapped = True
        if obj.name == "Castle Ardenvale" and not any("Plains" in o.subtypes or o.name == "Plains" for o in self.battlefield(player) if o.uid != obj.uid):
            tapped = True
        if obj.name == "Den of the Bugbear" and len(self.bf[player]) - 1 >= 2:
            tapped = True
        obj.tapped = tapped
        self.log(f"player {player} plays {obj.name}" + (" tapped" if tapped else ""))
        if obj.name == "Zhalfirin Void":
            self.waiting.append(self._trig(player, obj.uid, "scry", "Zhalfirin Void scry 1", choice="scry1"))
        if obj.name == "Ugin's Labyrinth":
            self.waiting.append(self._trig(player, obj.uid, "imprint", "Ugin's Labyrinth imprint", choice="imprint"))
        self.stabilize()
        self.passed = [False, False]
        self.priority = player

    def _place(self, obj: Obj, controller: int) -> None:
        self.remove_from_zone(obj)
        obj.zone = "battlefield"
        obj.controller = controller
        self.bf[controller].append(obj.uid)

    def enter(self, obj: Obj, controller: int, counters_n: int = 0, attached: int | None = None) -> None:
        self._place(obj, controller)
        obj.entered_turn = self.turn
        obj.sick = True
        if attached is not None and self.on_bf(attached):
            obj.attached_to = attached
            host = self.O(attached)
            host.attachments.append(obj.uid)
            auras = [
                uid
                for uid in host.attachments
                if self.on_bf(uid) and "Aura" in self.O(uid).subtypes
            ]
            if len(auras) >= 2:
                self.aura_synergy[host.controller] = True
        if counters_n > 0:
            self.put_counters(obj, counters_n, "enter", on_done=lambda _n: self._entered(obj))
            return
        self._entered(obj)

    def _entered(self, obj: Obj) -> None:
        p = obj.controller
        if obj.name == "Light-Paws, Emperor's Voice":
            self._mark("control_light_paws")
        if obj.token and obj.name == "Ochre Jelly":
            self._mark("jelly_split")
        if "Aura" in obj.subtypes and obj.cast_from_hand:
            self._mark("cast_aura")
            for paws in self.battlefield(p):
                if paws.name == "Light-Paws, Emperor's Voice":
                    self.waiting.append(
                        self._trig(p, paws.uid, "lightpaws", f"Light-Paws trigger from {obj.name}", data={"aura": obj.uid})
                    )
        if obj.name == "Cartouche of Solidarity":
            self.waiting.append(self._trig(p, obj.uid, "cartouche", "Cartouche token"))
        if obj.name == "Inspiring Overseer":
            self.waiting.append(self._trig(p, obj.uid, "overseer", "Inspiring Overseer"))
        if obj.name == "Viashino Pyromancer":
            self.waiting.append(self._trig(p, obj.uid, "pyromancer", "Viashino Pyromancer", choice="pyromancer"))
        if obj.name == "Portable Hole":
            self.waiting.append(self._trig(p, obj.uid, "hole", "Portable Hole", choice="hole"))
        if obj.name == "Thought-Knot Seer":
            self.waiting.append(self._trig(p, obj.uid, "tks", "Thought-Knot Seer", choice="tks"))
        self._etb_global(obj)

    def _etb_global(self, obj: Obj) -> None:
        if not self.is_creature(obj) and "Creature" not in obj.types:
            return
        for other in self.battlefield():
            if other.uid == obj.uid:
                continue
            if other.name == "Soul Warden":
                self.waiting.append(self._trig(other.controller, other.uid, "warden", "Soul Warden"))
            if other.name == "Impassioned Orator" and obj.controller == other.controller:
                self.waiting.append(self._trig(other.controller, other.uid, "orator", "Impassioned Orator"))
            if other.name == "Ajani's Welcome" and obj.controller == other.controller:
                self.waiting.append(self._trig(other.controller, other.uid, "welcome", "Ajani's Welcome"))
            if (
                other.name == "Glaring Fleshraker"
                and obj.controller == other.controller
                and self.colorless(obj)
                and self.is_creature(obj)
            ):
                self.waiting.append(self._trig(other.controller, other.uid, "fleshraker_ping", "Glaring Fleshraker deals 1"))

    def put_counters(self, obj: Obj, n: int, reason: str, on_done: Callable | None = None) -> None:
        if n <= 0 or not self.on_bf(obj):
            if on_done:
                on_done(0)
            return
        if not self.is_creature(obj) and "Creature" not in obj.types:
            obj.counters["+1/+1"] = obj.counters.get("+1/+1", 0) + n
            self.counters_gained[obj.controller] += n
            if on_done:
                on_done(n)
            return
        reps = self._counter_reps(obj.controller)
        if self._needs_order(reps):
            options = self._order_options(reps, n)

            def resume(action: Action):
                raw = action.get("data") or ()
                data = dict(raw) if isinstance(raw, tuple) else (raw or {})
                order = data.get("order") or ()
                final = self._apply_rep_list(n, order) if order else action.get("result")
                self._apply_counter_total(obj, final, reps, reason)
                if on_done:
                    on_done(final)

            self.pending = {"options": options, "resume": resume, "player": obj.controller}
            return
        final = self._apply_rep_list(n, [r[0] for r in reps])
        self._apply_counter_total(obj, final, reps, reason)
        if on_done:
            on_done(final)

    def _counter_reps(self, player: int) -> list[tuple[str, int]]:
        reps = []
        for obj in self.battlefield(player):
            if obj.name == "Hardened Scales":
                reps.append(("scales", obj.uid))
            elif obj.name == "Branching Evolution":
                reps.append(("evo", obj.uid))
        return reps

    def _needs_order(self, reps: list[tuple[str, int]]) -> bool:
        kinds = {k for k, _ in reps}
        return "scales" in kinds and "evo" in kinds

    def _preview_reps(self, n: int, order: list[str] | tuple[str, ...]) -> tuple[int, list[int]]:
        """CR 616.1: each replacement applies once, in the order the affected object's controller chooses.

        The trace starts with the unmodified amount. Hardened Scales adds one. Branching Evolution doubles.
        """
        trace = [n]
        for kind in order:
            if kind == "scales":
                n += 1
            elif kind == "evo":
                n *= 2
            trace.append(n)
        return n, trace

    def _apply_rep_list(self, n: int, order: list[str] | tuple[str, ...]) -> int:
        final, trace = self._preview_reps(n, order)
        self.last_counter_trace = trace
        return final

    def _order_options(self, reps, n: int) -> list[Action]:
        kinds = [k for k, _ in reps]
        unique = set(itertools.permutations(kinds))
        if len(unique) > 24:
            unique = {
                tuple(["scales"] * kinds.count("scales") + ["evo"] * kinds.count("evo")),
                tuple(["evo"] * kinds.count("evo") + ["scales"] * kinds.count("scales")),
            }
        options = []
        for order in unique:
            result, _trace = self._preview_reps(n, order)
            label = " then ".join("Hardened Scales" if k == "scales" else "Branching Evolution" for k in order)
            options.append(
                act(
                    "choose",
                    f"Apply counter replacements ({n} becomes {result}): {label}",
                    decline=False,
                    targets=(),
                    data={"order": order},
                    result=result,
                )
            )
        return options

    def _apply_counter_total(self, obj: Obj, final: int, reps, reason: str) -> None:
        before = obj.counters.get("+1/+1", 0)
        obj.counters["+1/+1"] = before + final
        if final > 0:
            self.counters_gained[obj.controller] += final
        kinds = {k for k, _ in reps}
        if "scales" in kinds and "evo" in kinds and final > 0 and self.is_creature(obj):
            self._mark("doubled_counters")
        if final > 0 and self.is_creature(obj) and "Hydra" not in obj.subtypes:
            for scourge in self.battlefield(obj.controller):
                if scourge.name == "Wildwood Scourge" and scourge.uid != obj.uid:
                    self.waiting.append(
                        self._trig(
                            scourge.controller,
                            scourge.uid,
                            "scourge",
                            f"Wildwood Scourge grows because counters were put on {obj.name}",
                        )
                    )
        self.log(f"{obj.name} gets {final} +1/+1 counters ({reason})")

    def _mark(self, step: str) -> None:
        chain = CHAIN_STEPS.get(self.deck_name, ())
        if step in self.steps_done or step not in chain:
            return
        # Heliod's lifegain trigger and Ajani's Pridemate's lifegain trigger are
        # put on the stack from the same event, so either may resolve first.
        flex = {"heliod_counter", "pridemate_counter"}
        needed = []
        for earlier in chain:
            if earlier == step:
                break
            if {earlier, step} <= flex:
                continue
            needed.append(earlier)
        if all(item in self.steps_done for item in needed):
            self.steps_done.append(step)
            self.chain_at = len(self.steps_done)
            self.log(f"chain step {self.chain_at}: {step}")

    # -------------------------------------------------------------------- cast
    def _cast_actions(self, player: int) -> list[Action]:
        if self.phase not in ("main1", "main2", "upkeep", "draw", "begin_combat", "declare_attackers", "declare_blockers", "first_strike", "combat_damage", "end_combat", "end") and self.phase not in (
            "main1",
            "main2",
        ):
            pass
        actions = []
        sorcery = self.phase in ("main1", "main2") and self.active == player and not self.stack
        zones = list(self.hand[player])
        # graveyard casts
        for u in self.graveyard[player]:
            o = self.O(u)
            if o.name == "Sentinel's Eyes" or o.name == "Raffine's Guidance":
                zones.append(u)
        for uid in zones:
            obj = self.O(uid)
            card = get_card(obj.name)
            from_gy = obj.zone == "graveyard"
            if "Land" in card.types:
                continue
            instant = "Instant" in card.types
            if not instant and not sorcery:
                continue
            if from_gy and not sorcery:
                continue
            self._add_cast_options(actions, player, obj, card, from_gy)
        return actions

    def _add_cast_options(self, actions, player, obj: Obj, card: CardDef, from_gy: bool) -> None:
        x_values = [0]
        if "{X}" in (card.cost or "") or (from_gy and False):
            x_values = list(range(0, MAX_X + 1))
        for x in x_values:
            if card.name == "Green Sun's Zenith" and x == 0:
                continue
            reduction = self.cast_reduction(player, card, x)
            cost = card.cost
            extra = {}
            if from_gy and card.name == "Sentinel's Eyes":
                cost = "{W}"
                reduction = 0
                gy = [u for u in self.graveyard[player] if u != obj.uid]
                pairs = list(itertools.combinations(gy, 2))[:12]
                if len(gy) < 2:
                    continue
                for pair in pairs:
                    if self.can_pay(player, cost, x, "Creature" in card.types, reduction):
                        self._aura_or_spell_actions(actions, player, obj, card, x, reduction, from_gy, exile=pair)
                continue
            if from_gy and card.name == "Raffine's Guidance":
                cost = "{2}{W}"
                reduction = 0
            for_creature = "Creature" in card.types
            # spectacle
            if card.name == "Skewer the Critics" and self.lost_life[1 - player] > 0:
                if self.can_pay(player, "{R}", 0, False, 0):
                    self._spell_targets(actions, player, obj, card, x=0, reduction=0, cost="{R}", alt="spectacle")
            if not self.can_pay(player, cost if not (from_gy and card.name == "Raffine's Guidance") else "{2}{W}", x, for_creature, reduction):
                continue
            if card.name in ("Sentinel's Eyes", "Raffine's Guidance") and from_gy:
                self._aura_or_spell_actions(actions, player, obj, card, x, reduction, True, exile=())
                continue
            if "Aura" in card.subtypes:
                self._aura_or_spell_actions(actions, player, obj, card, x, reduction, from_gy, exile=())
                continue
            self._spell_targets(actions, player, obj, card, x, reduction, card.cost, alt=None)

    def _aura_targets(self, player, card: CardDef) -> list[Obj]:
        yours = []
        opponents = []
        for obj in self.battlefield():
            if card.name == "Cartouche of Solidarity" or card.name == "Raffine's Guidance":
                if obj.controller == player and self.is_creature(obj):
                    yours.append(obj)
                continue
            if self.is_creature(obj):
                (yours if obj.controller == player else opponents).append(obj)
        # Your creatures first. Opponent creatures stay legal, but they are not id 0.
        return yours + opponents

    def _aura_or_spell_actions(self, actions, player, obj, card, x, reduction, from_gy, exile):
        if "Aura" in card.subtypes:
            for tgt in self._aura_targets(player, card):
                actions.append(
                    act(
                        "cast",
                        f"Cast {card.name} enchanting {self._object_label(tgt.uid, player)}",
                        uid=obj.uid,
                        name=card.name,
                        x=x,
                        target=tgt.uid,
                        mode=None,
                        gy=from_gy,
                        exile=exile,
                        reduction=reduction,
                    )
                )
            return
        self._spell_targets(actions, player, obj, card, x, reduction, card.cost, None)

    def _spell_targets(self, actions, player, obj, card, x, reduction, cost, alt):
        name = card.name
        modes = [None]
        if name == "Abrade":
            modes = ["damage", "destroy"]
        if name == "Warping Wail":
            modes = ["exile", "counter", "scion"]
        for mode in modes:
            targets = self._targets_for(player, name, mode)
            if targets is None:
                actions.append(
                    act(
                        "cast",
                            self._cast_desc(name, x, mode, None, player),
                        uid=obj.uid,
                        name=name,
                        x=x,
                        target=None,
                        mode=mode,
                        gy=False,
                        exile=(),
                        reduction=reduction,
                        alt=alt,
                    )
                )
            else:
                for tgt in targets:
                    actions.append(
                        act(
                            "cast",
                            self._cast_desc(name, x, mode, tgt, player),
                            uid=obj.uid,
                            name=name,
                            x=x,
                            target=tgt,
                            mode=mode,
                            gy=False,
                            exile=(),
                            reduction=reduction,
                            alt=alt,
                        )
                    )

    def _cast_desc(self, name, x, mode, target, player: int) -> str:
        extra = ""
        if x:
            extra += f" with X={x}"
        if mode:
            extra += f" mode {mode}"
        if target is not None:
            if isinstance(target, tuple) and target and target[0] == "player":
                who = "you" if target[1] == player else "opponent"
                extra += f" targeting {who}"
            elif isinstance(target, tuple) and target and target[0] == "stack":
                extra += f" targeting stack item {target[1]}"
            elif isinstance(target, int) and target in self.objs:
                extra += f" targeting {self._object_label(target, player)}"
            else:
                extra += f" targeting {target}"
        return f"Cast {name}{extra}"

    def _targets_for(self, player, name, mode):
        if name in (
            "Hardened Scales",
            "Branching Evolution",
            "The Ozolith",
            "Forsaken Monument",
            "Evolutionary Leap",
            "Ajani's Welcome",
            "Mind Stone",
            "Witch's Oven",
            "Llanowar Elves",
            "Elvish Mystic",
            "Ornithopter of Paradise",
            "Glaring Fleshraker",
            "Writhing Chrysalis",
            "Eldrazi Repurposer",
            "It That Heralds the End",
            "Matter Reshaper",
            "Sire of Seven Deaths",
            "Soul Warden",
            "Ajani's Pridemate",
            "Luminarch Aspirant",
            "Inspiring Overseer",
            "Impassioned Orator",
            "Hallowed Priest",
            "Light-Paws, Emperor's Voice",
            "Kor Spiritdancer",
            "Sram, Senior Edificer",
            "Alseid of Life's Bounty",
            "Monastery Swiftspear",
            "Phoenix Chick",
            "Ghitu Lavarunner",
            "Reinforced Ronin",
            "Servant of the Scale",
            "Wildwood Scourge",
            "Ochre Jelly",
            "Heliod, Sun-Crowned",
            "Green Sun's Zenith",
            "Worldly Tutor",
        ):
            return None
        creatures = [o for o in self.battlefield() if self.is_creature(o)]
        if name in ("Shock", "Lightning Strike", "Play with Fire", "Wizard's Lightning", "Skewer the Critics"):
            tgts = [("player", 0), ("player", 1)]
            tgts += [o.uid for o in creatures if self._can_target(player, o)]
            return tgts
        if name == "Strangle":
            return [o.uid for o in creatures if self._can_target(player, o)]
        if name == "Abrade" and mode == "damage":
            return [o.uid for o in creatures if self._can_target(player, o)]
        if name == "Abrade" and mode == "destroy":
            return [o.uid for o in self.battlefield() if "Artifact" in o.types and self._can_target(player, o)]
        if name == "Snakeskin Veil":
            return [o.uid for o in self.battlefield(player) if self.is_creature(o)]
        if name == "Loran's Escape":
            return [
                o.uid
                for o in self.battlefield(player)
                if self.is_creature(o) or "Artifact" in o.types
            ]
        if name == "Warping Wail" and mode == "exile":
            return [
                o.uid
                for o in creatures
                if self._can_target(player, o) and (self.power(o) <= 1 or self.toughness(o) <= 1)
            ]
        if name == "Warping Wail" and mode == "counter":
            return [
                ("stack", i)
                for i, item in enumerate(self.stack)
                if item.kind == "spell" and "Sorcery" in get_card(item.name).types
            ]
        if name == "Warping Wail" and mode == "scion":
            return None
        if name == "Thought-Knot Seer":
            return None
        return None

    def _can_target(self, player, obj: Obj) -> bool:
        if obj.controller != player and (self.has_kw(obj, "Hexproof") or "hexproof" in obj.temp_flags):
            return False
        if obj.controller != player and "Shroud" in obj.temp_flags:
            return False
        return True

    def _cast(self, player: int, action: Action) -> None:
        uid = action.get("uid")
        obj = self.O(uid)
        card = get_card(obj.name)
        x = action.get("x") or 0
        from_gy = obj.zone == "graveyard"
        cost = card.cost
        reduction = action.get("reduction") or 0
        if action.get("alt") == "spectacle":
            cost = "{R}"
            reduction = 0
        if from_gy and obj.name == "Sentinel's Eyes":
            cost = "{W}"
            reduction = 0
            for ex in action.get("exile") or ():
                self._exile_from_gy(ex)
        if from_gy and obj.name == "Raffine's Guidance":
            cost = "{2}{W}"
            reduction = 0
        for_creature = "Creature" in card.types or "Aura" in card.subtypes
        if not self.pay(player, cost, x, for_creature, reduction):
            self.log(f"failed to pay for {obj.name}")
            return
        self.remove_from_zone(obj)
        obj.zone = "stack"
        obj.cast_from_hand = not from_gy
        if from_gy:
            self.recursions[player] += 1
        if self.colorless(obj):
            for mon in self.battlefield(player):
                if mon.name == "Forsaken Monument":
                    self.gain_life(player, 2, cause={"monument": True})
        self._on_cast(player, obj, x)
        item = StackItem(
            "spell",
            player,
            uid,
            obj.name,
            action.desc,
            targets=(action.get("target"),) if action.get("target") is not None else (),
            data={"x": x, "mode": action.get("mode"), "uid": uid},
        )
        self.stack.append(item)
        self.passed = [False, False]
        self.priority = 1 - player
        self.stabilize()

    def _on_cast(self, player: int, spell: Obj, x: int) -> None:
        colorless = self.colorless(spell)
        for obj in self.battlefield(player):
            if obj.name == "Glaring Fleshraker" and colorless:
                self.waiting.append(self._trig(player, obj.uid, "fleshraker_spawn", "Glaring Fleshraker makes a Spawn"))
            if obj.name == "Kor Spiritdancer" and "Aura" in spell.subtypes:
                self.waiting.append(self._trig(player, obj.uid, "kor_draw", "Kor Spiritdancer may draw", choice="may_draw"))
            if obj.name == "Sram, Senior Edificer" and "Aura" in spell.subtypes:
                self.waiting.append(self._trig(player, obj.uid, "sram", "Sram draws"))
            if self.has_kw(obj, "Prowess") and "Creature" not in spell.types:
                obj.temp_pt[0] += 1
                obj.temp_pt[1] += 1
        if spell.name == "Writhing Chrysalis":
            self.waiting.append(self._trig(player, spell.uid, "chrysalis_cast", "Writhing Chrysalis makes two Spawns"))
        if spell.name == "Eldrazi Repurposer":
            self.waiting.append(self._trig(player, spell.uid, "repurposer_cast", "Eldrazi Repurposer makes a Spawn"))

    def _resolve_spell(self, item: StackItem) -> None:
        uid = item.data.get("uid")
        obj = self.O(uid) if uid in self.objs else None
        if obj is None or obj.zone not in ("stack", "battlefield"):
            return
        name = item.name
        if self._fizzled(item):
            self._to_gy(obj)
            return
        if "Aura" in get_card(name).subtypes:
            target = item.targets[0] if item.targets else None
            if target is None or not self.on_bf(target) or not self.is_creature(self.O(target)):
                self._to_gy(obj)
                return
            obj.cast_from_hand = True
            self.enter(obj, item.controller, attached=target)
            return
        if is_permanent_card(get_card(name)) and name not in (
            "Green Sun's Zenith",
            "Worldly Tutor",
        ):
            counters = 0
            if name in ("Ochre Jelly", "Wildwood Scourge"):
                counters = item.data.get("x") or 0
            if name == "Servant of the Scale":
                counters = 1
            self.enter(obj, item.controller, counters_n=counters)
            return
        self._resolve_nonpermanent(item, obj)

    def _fizzled(self, item: StackItem) -> bool:
        if not item.targets:
            return False
        tgt = item.targets[0]
        if isinstance(tgt, int) and item.name not in ("Warping Wail",):
            if not self.on_bf(tgt):
                return True
        if item.name == "Warping Wail" and item.data.get("mode") == "counter":
            return False
        return False

    def _resolve_nonpermanent(self, item: StackItem, obj: Obj) -> None:
        name = item.name
        p = item.controller
        mode = item.data.get("mode")
        if name in ("Shock", "Lightning Strike", "Play with Fire", "Wizard's Lightning", "Skewer the Critics"):
            n = {"Shock": 2, "Lightning Strike": 3, "Play with Fire": 2, "Wizard's Lightning": 3, "Skewer the Critics": 3}[name]
            dealt_player = self._damage_any(p, item.targets[0] if item.targets else None, n, obj)
            if name == "Play with Fire" and dealt_player:
                self.waiting.append(self._trig(p, None, "scry", "Play with Fire scry", choice="scry1"))
        elif name == "Strangle":
            self._damage_any(p, item.targets[0], 3, obj)
        elif name == "Abrade" and mode == "damage":
            self._damage_any(p, item.targets[0], 3, obj)
        elif name == "Abrade" and mode == "destroy":
            if item.targets and self.on_bf(item.targets[0]):
                self.destroy(self.O(item.targets[0]))
        elif name == "Snakeskin Veil":
            # The counter is a real +1/+1 counter, so Hardened Scales, Branching
            # Evolution, and Wildwood Scourge see it. Hexproof lasts until cleanup.
            if item.targets and self.on_bf(item.targets[0]):
                tgt = self.O(item.targets[0])
                tgt.temp_flags.add("hexproof")
                self.put_counters(tgt, 1, "snakeskin")
        elif name == "Loran's Escape":
            if item.targets and self.on_bf(item.targets[0]):
                tgt = self.O(item.targets[0])
                tgt.temp_flags.add("hexproof")
                tgt.temp_flags.add("indestructible")
            self.waiting.append(self._trig(p, None, "scry", "Loran's Escape scry", choice="scry1"))
        elif name == "Warping Wail":
            if mode == "exile" and item.targets and self.on_bf(item.targets[0]):
                self.exile_obj(self.O(item.targets[0]))
            elif mode == "counter" and item.targets:
                marker = item.targets[0]
                wanted = marker[1] if isinstance(marker, tuple) else marker
                for i, st in enumerate(list(self.stack)):
                    if i == wanted and st.kind == "spell" and "Sorcery" in get_card(st.name).types:
                        self.stack.pop(i)
                        if st.data.get("uid") in self.objs:
                            self._to_gy(self.O(st.data["uid"]))
                        break
            elif mode == "scion":
                self._token(p, "Eldrazi Scion")
        elif name == "Green Sun's Zenith":
            self._resolve_gsz(p, item.data.get("x") or 0, obj)
            return
        elif name == "Worldly Tutor":
            self._resolve_worldly(p, obj)
            return
        self._to_gy(obj)

    def _resolve_gsz(self, player, x, spell: Obj) -> None:
        options = []
        for u in list(self.library[player]):
            o = self.O(u)
            if "Creature" in o.types and "G" in o.colors and o.mv <= x:
                options.append(act("choose", f"Green Sun's Zenith finds {o.name}", decline=False, targets=(u,), data={}))
        options.append(act("choose", "Green Sun's Zenith finds nothing", decline=True, targets=(), data={}))

        def resume(action: Action):
            if not action.get("decline"):
                uid = action.get("targets")[0]
                card = self.O(uid)
                self.library[player].remove(uid)
                counters = 1 if card.name == "Servant of the Scale" else 0
                # X spells put onto the battlefield weren't cast, so X is 0.
                self.enter(card, player, counters_n=counters)
            self._shuffle_into_library(spell)
            self.rng.shuffle(self.library[player])

        self.pending = {"options": options, "resume": resume, "player": player}

    def _resolve_worldly(self, player, spell: Obj) -> None:
        options = []
        for u in self.library[player]:
            o = self.O(u)
            if "Creature" in o.types:
                options.append(act("choose", f"Worldly Tutor {o.name}", decline=False, targets=(u,), data={}))
        if not options:
            self._to_gy(spell)
            return

        def resume(action: Action):
            uid = action.get("targets")[0]
            self.library[player].remove(uid)
            self.rng.shuffle(self.library[player])
            self.library[player].insert(0, uid)
            self.known_top[player] = self.O(uid).name
            self._to_gy(spell)

        self.pending = {"options": options, "resume": resume, "player": player}

    def _shuffle_into_library(self, obj: Obj) -> None:
        self.remove_from_zone(obj)
        obj.zone = "library"
        self.library[obj.owner].append(obj.uid)

    # -------------------------------------------------------------- activated
    def _activated_actions(self, player: int) -> list[Action]:
        actions = []
        sorcery = self.phase in ("main1", "main2") and self.active == player and not self.stack
        for obj in self.battlefield(player):
            if obj.name == "Witch's Oven" and not obj.tapped:
                for c in self.battlefield(player):
                    if self.is_creature(c):
                        actions.append(
                            act(
                                "activate",
                                f"Sacrifice {c.name} ({c.uid}) to Witch's Oven",
                                source=obj.uid,
                                ability="oven",
                                target=c.uid,
                            )
                        )
            if obj.name == "Evolutionary Leap":
                for c in self.battlefield(player):
                    if self.is_creature(c) and self.can_pay_ability(player, "{G}", obj, taps=False):
                        actions.append(
                            act(
                                "activate",
                                f"Sacrifice {c.name} ({c.uid}) to Evolutionary Leap",
                                source=obj.uid,
                                ability="leap",
                                target=c.uid,
                            )
                        )
            if obj.name == "Heliod, Sun-Crowned" and self.can_pay_ability(player, "{1}{W}", obj, taps=False):
                for c in self.battlefield(player):
                    if self.is_creature(c) and c.uid != obj.uid:
                        actions.append(
                            act(
                                "activate",
                                f"Heliod gives {c.name} ({c.uid}) lifelink",
                                source=obj.uid,
                                ability="heliod",
                                target=c.uid,
                            )
                        )
            if obj.name == "Alseid of Life's Bounty" and self.can_pay_ability(player, "{1}", obj, taps=False):
                for c in self.battlefield(player):
                    if self.is_creature(c) or "Enchantment" in c.types:
                        for color in COLORS[:5]:
                            actions.append(
                                act(
                                    "activate",
                                    f"Alseid gives {c.name} protection from {color}",
                                    source=obj.uid,
                                    ability="alseid",
                                    target=c.uid,
                                    color=color,
                                )
                            )
            if obj.name == "Mind Stone" and not obj.tapped and self.can_pay_ability(player, "{1}", obj, taps=True):
                actions.append(act("activate", "Crack Mind Stone", source=obj.uid, ability="mindstone"))
            if obj.name == "Food" and not obj.tapped and self.can_pay_ability(player, "{2}", obj, taps=True):
                actions.append(act("activate", "Sacrifice Food for 3 life", source=obj.uid, ability="food"))
            if obj.name == "Tomb of the Spirit Dragon" and not obj.tapped and self.can_pay_ability(player, "{2}", obj, taps=True):
                actions.append(act("activate", "Tomb of the Spirit Dragon gains life", source=obj.uid, ability="tomb"))
            if obj.name == "Castle Ardenvale" and not obj.tapped and self.can_pay_ability(player, "{2}{W}{W}", obj, taps=True):
                actions.append(act("activate", "Castle Ardenvale makes a Human", source=obj.uid, ability="ardenvale"))
            if obj.name == "Den of the Bugbear" and self.can_pay_ability(player, "{3}{R}", obj, taps=False):
                actions.append(act("activate", "Animate Den of the Bugbear", source=obj.uid, ability="den"))
            if obj.name == "Ramunap Ruins" and not obj.tapped and self.can_pay_ability(player, "{2}{R}{R}", obj, taps=True):
                deserts = [o.uid for o in self.battlefield(player) if "Desert" in o.subtypes or o.name == "Ramunap Ruins"]
                for d in deserts:
                    actions.append(
                        act("activate", "Ramunap Ruins deals 2", source=obj.uid, ability="ramunap", target=d)
                    )
            if obj.name == "Fabled Passage" and not obj.tapped:
                actions.append(
                    act(
                        "activate",
                        f"Sacrifice Fabled Passage, object {obj.uid}: search for a basic land",
                        source=obj.uid,
                        ability="passage",
                    )
                )
            if obj.name == "Ugin's Labyrinth" and obj.imprint and not obj.tapped:
                actions.append(act("activate", "Return imprinted card from Ugin's Labyrinth", source=obj.uid, ability="labyrinth_return"))
        # graveyard activate Gryff
        if sorcery:
            for u in self.graveyard[player]:
                if self.O(u).name == "Gryff's Boon" and self.can_pay(player, "{3}{W}"):
                    creatures = [c for c in self.battlefield() if self.is_creature(c)]
                    creatures.sort(key=lambda c: (c.controller != player, c.uid))
                    for c in creatures:
                        actions.append(
                            act(
                                "activate",
                                f"Return Gryff's Boon enchanting {self._object_label(c.uid, player)}",
                                source=u,
                                ability="gryff",
                                target=c.uid,
                            )
                        )
            for u in self.hand[player]:
                if self.O(u).name == "Reinforced Ronin" and self.can_pay(player, "{1}{R}"):
                    actions.append(act("activate", "Channel Reinforced Ronin", source=u, ability="channel_ronin"))
        return actions

    def _activate(self, player, action: Action) -> None:
        ability = action.get("ability")
        source_uid = action.get("source")
        src = self.O(source_uid)
        if ability == "oven":
            if src.tapped:
                return
            victim = self.O(action.get("target"))
            tough = self.toughness(victim)
            src.tapped = True
            self.sacrifice(victim, player)
            n = 2 if tough >= 4 else 1
            item = StackItem("activated", player, src.uid, "Witch's Oven", action.desc, data={"food": n})
            self.stack.append(item)
        elif ability == "leap":
            if not self.pay_ability(player, "{G}", src, taps=False):
                return
            self.sacrifice(self.O(action.get("target")), player)
            self.stack.append(StackItem("activated", player, src.uid, "Evolutionary Leap", action.desc))
        elif ability == "heliod":
            if not self.pay_ability(player, "{1}{W}", src, taps=False):
                return
            self.stack.append(
                StackItem("activated", player, src.uid, "Heliod, Sun-Crowned", action.desc, targets=(action.get("target"),))
            )
        elif ability == "alseid":
            if not self.pay_ability(player, "{1}", src, taps=False):
                return
            self.sacrifice(src, player)
            self.stack.append(
                StackItem(
                    "activated",
                    player,
                    source_uid,
                    "Alseid of Life's Bounty",
                    action.desc,
                    targets=(action.get("target"),),
                    data={"color": action.get("color")},
                )
            )
        elif ability == "mindstone":
            if src.tapped or not self.pay_ability(player, "{1}", src, taps=True):
                return
            src.tapped = True
            self.sacrifice(src, player)
            self.stack.append(StackItem("activated", player, source_uid, "Mind Stone", action.desc))
        elif ability == "food":
            if src.tapped or not self.pay_ability(player, "{2}", src, taps=True):
                return
            src.tapped = True
            self.sacrifice(src, player)
            self.stack.append(StackItem("activated", player, source_uid, "Food", action.desc))
        elif ability == "tomb":
            if src.tapped or not self.pay_ability(player, "{2}", src, taps=True):
                return
            src.tapped = True
            self.stack.append(StackItem("activated", player, source_uid, "Tomb of the Spirit Dragon", action.desc))
        elif ability == "ardenvale":
            if src.tapped or not self.pay_ability(player, "{2}{W}{W}", src, taps=True):
                return
            src.tapped = True
            self.stack.append(StackItem("activated", player, source_uid, "Castle Ardenvale", action.desc))
        elif ability == "den":
            # {3}{R} does not tap Den, so Den's own {T}: Add {R} may pay for it.
            if not self.pay_ability(player, "{3}{R}", src, taps=False):
                return
            self.stack.append(StackItem("activated", player, source_uid, "Den of the Bugbear", action.desc))
        elif ability == "ramunap":
            if src.tapped or not self.pay_ability(player, "{2}{R}{R}", src, taps=True):
                return
            src.tapped = True
            desert = self.O(action.get("target"))
            self.sacrifice(desert, player)
            self.stack.append(StackItem("activated", player, source_uid, "Ramunap Ruins", action.desc))
        elif ability == "passage":
            if src.zone != "battlefield" or src.tapped:
                return
            src.tapped = True
            self.sacrifice(src, player)
            self.stack.append(StackItem("activated", player, source_uid, "Fabled Passage", action.desc))
        elif ability == "labyrinth_return":
            src.tapped = True
            self.stack.append(StackItem("activated", player, source_uid, "Ugin's Labyrinth", action.desc))
        elif ability == "gryff":
            if not self.pay(player, "{3}{W}"):
                return
            self.stack.append(
                StackItem("activated", player, source_uid, "Gryff's Boon", action.desc, targets=(action.get("target"),))
            )
        elif ability == "channel_ronin":
            if not self.pay(player, "{1}{R}"):
                return
            self.hand[player].remove(source_uid)
            self._to_gy(src)
            self.stack.append(StackItem("activated", player, None, "Reinforced Ronin", action.desc, data={"draw": 1}))
        else:
            return
        self.passed = [False, False]
        self.priority = 1 - player
        self.stabilize()

    def _resolve_activated(self, item: StackItem) -> None:
        p = item.controller
        if item.name == "Witch's Oven":
            for _ in range(item.data.get("food", 1)):
                self._token(p, "Food")
        elif item.name == "Evolutionary Leap":
            self._leap_reveal(p)
        elif item.name == "Heliod, Sun-Crowned":
            if item.targets and self.on_bf(item.targets[0]):
                tgt = self.O(item.targets[0])
                tgt.temp_flags.add("lifelink_heliod")
                tgt.temp_keywords.add("Lifelink")
        elif item.name == "Alseid of Life's Bounty":
            if item.targets and self.on_bf(item.targets[0]):
                self.O(item.targets[0]).protection.add(item.data.get("color"))
        elif item.name == "Mind Stone":
            self._draw(p)
        elif item.name == "Food":
            self.gain_life(p, 3, cause={"food": True})
        elif item.name == "Tomb of the Spirit Dragon":
            n = sum(1 for o in self.battlefield(p) if self.is_creature(o) and self.colorless(o))
            self.gain_life(p, n, cause={"tomb": True})
        elif item.name == "Castle Ardenvale":
            tok = self._token(p, "Human", colors={"W"})
            tok.colors.add("W")
        elif item.name == "Den of the Bugbear":
            if item.source and self.on_bf(item.source):
                den = self.O(item.source)
                den.animated = {"power": 3, "toughness": 2, "keywords": ["Haste"]}
                den.den_attack = True
                den.colors.add("R")
                den.subtypes.add("Goblin")
        elif item.name == "Ramunap Ruins":
            self.hurt_player(1 - p, 2, source=None, lifelink_controller=None)
        elif item.name == "Fabled Passage":
            self._passage_search(p)
        elif item.name == "Ugin's Labyrinth":
            if item.source and self.on_bf(item.source):
                lab = self.O(item.source)
                if lab.imprint:
                    card = lab.imprint.pop()
                    self.exile[self.O(card).owner].remove(card) if card in self.exile[self.O(card).owner] else None
                    self.hand[self.O(card).owner].append(card)
                    self.O(card).zone = "hand"
        elif item.name == "Gryff's Boon":
            if item.source in self.objs and item.targets and self.on_bf(item.targets[0]):
                aura = self.O(item.source)
                if aura.zone == "graveyard":
                    self.graveyard[aura.owner].remove(aura.uid)
                    aura.cast_from_hand = False
                    self.recursions[p] += 1
                    self.enter(aura, p, attached=item.targets[0])
        elif item.name == "Reinforced Ronin":
            self._draw(p)

    def _passage_search(self, player: int) -> None:
        """Search for a basic, put it onto the battlefield tapped, then untap it at four lands.

        The sacrificed Passage is already in the graveyard. The land that
        enters counts toward the four. Failing to find still shuffles.
        """
        basics = [uid for uid in self.library[player] if self.O(uid).basic]
        if not basics:
            self.rng.shuffle(self.library[player])
            self.log("Fabled Passage finds nothing")
            return
        options = [
            act("choose", f"Fabled Passage finds {self.O(uid).name}", decline=False, targets=(uid,), data={})
            for uid in basics
        ]
        options.append(act("choose", "Fabled Passage finds nothing", decline=True, targets=(), data={}))

        def resume(action: Action):
            if action.get("decline"):
                self.rng.shuffle(self.library[player])
                self.log("Fabled Passage finds nothing")
                return
            uid = action.get("targets")[0]
            if uid not in self.library[player]:
                return
            self.library[player].remove(uid)
            self.rng.shuffle(self.library[player])
            card = self.O(uid)
            card.tapped = True
            self.enter(card, player)
            if sum(1 for obj in self.battlefield(player) if obj.land) >= 4:
                card.tapped = False
                self.log(f"Fabled Passage untaps {card.name}")
            else:
                self.log(f"Fabled Passage puts {card.name} onto the battlefield tapped")

        self.pending = {"options": options, "resume": resume, "player": player}

    def _leap_reveal(self, player: int) -> None:
        bottom = []
        found = None
        while self.library[player]:
            uid = self.library[player].pop(0)
            if found is None and "Creature" in self.O(uid).types:
                found = uid
                break
            bottom.append(uid)
        self.library[player].extend(bottom)
        self.rng.shuffle(self.library[player])
        if found is not None:
            self.hand[player].append(found)
            self.O(found).zone = "hand"
            self.log(f"Evolutionary Leap finds {self.O(found).name}")

    # -------------------------------------------------------------- triggers
    def _trig(self, controller, source, ability, desc, choice=None, data=None) -> StackItem:
        self.trigger_budget += 1
        payload = dict(data or {})
        if choice:
            payload["choice"] = choice
        return StackItem("trigger", controller, source, ability, desc, data=payload)

    def _resolve_trigger(self, item: StackItem) -> None:
        ability = item.name
        p = item.controller
        if p in (0, 1):
            self.trigger_counts[p][ability] += 1
        if ability == "fleshraker_spawn":
            if item.source and self.on_bf(item.source):
                self._token(p, "Eldrazi Spawn")
                self._mark("fleshraker_spawn")
        elif ability == "fleshraker_ping":
            if item.source and self.on_bf(item.source):
                self.hurt_player(1 - p, 1, source=self.O(item.source), lifelink_controller=None)
                self._mark("fleshraker_ping")
        elif ability == "chrysalis_cast":
            self._token(p, "Eldrazi Spawn")
            self._token(p, "Eldrazi Spawn")
        elif ability == "repurposer_cast" or ability == "repurposer_die":
            self._token(p, "Eldrazi Spawn")
        elif ability == "chrysalis_sac":
            if item.source and self.on_bf(item.source):
                self.put_counters(self.O(item.source), 1, "chrysalis")
                self._mark("chrysalis_counter")
        elif ability == "warden":
            if item.source and self.on_bf(item.source):
                self.gain_life(p, 1, cause={"warden": True})
                self._mark("soul_warden_gain")
        elif ability in ("orator", "welcome"):
            if item.source and self.on_bf(item.source):
                self.gain_life(p, 1, cause={ability: True})
        elif ability == "overseer":
            self.gain_life(p, 1, cause={"overseer": True})
            self._draw(p)
        elif ability == "heliod_gain":
            if item.targets and self.on_bf(item.targets[0]):
                self.put_counters(self.O(item.targets[0]), 1, "heliod", on_done=lambda _n: self._mark("heliod_counter"))
        elif ability == "pridemate":
            if item.source and self.on_bf(item.source):
                self.put_counters(self.O(item.source), 1, "pridemate", on_done=lambda _n: self._mark("pridemate_counter"))
        elif ability == "priest":
            if item.source and self.on_bf(item.source):
                self.put_counters(self.O(item.source), 1, "priest")
        elif ability == "scourge":
            if item.source and self.on_bf(item.source):
                self.put_counters(self.O(item.source), 1, "scourge", on_done=lambda n: self._mark("scourge_grows") if n else None)
        elif ability == "ozolith_store":
            # CR 122.8: this is not a move. It puts the same number of counters the
            # creature had onto The Ozolith. The Ozolith is not a creature, so
            # Hardened Scales and Branching Evolution do not apply.
            if item.source and self.on_bf(item.source):
                oz = self.O(item.source)
                counters = item.data.get("counters") or {}
                for k, v in counters:
                    oz.counters[k] = oz.counters.get(k, 0) + v
                if any(k == "+1/+1" and v for k, v in counters):
                    self._mark("ozolith_store")
                self.log(f"The Ozolith receives counters {counters}")
        elif ability == "ozolith_move":
            if item.data.get("decline"):
                return
            if not item.targets or not self.on_bf(item.targets[0]) or not item.source or not self.on_bf(item.source):
                return
            src = self.O(item.source)
            if sum(src.counters.values()) <= 0:
                return
            self._move_counters(src, self.O(item.targets[0]))
        elif ability == "aspirant":
            if item.source and self.on_bf(item.source) and item.targets and self.on_bf(item.targets[0]):
                self.put_counters(self.O(item.targets[0]), 1, "aspirant")
        elif ability == "scry":
            self._do_scry(p, item)
        elif ability == "imprint":
            if item.targets and item.source and self.on_bf(item.source):
                uid = item.targets[0]
                if uid in self.hand[p]:
                    self.hand[p].remove(uid)
                    self.exile[p].append(uid)
                    self.O(uid).zone = "exile"
                    self.O(item.source).imprint.append(uid)
                    self.log(f"imprinted {self.O(uid).name}")
        elif ability == "tks":
            if item.targets:
                uid = item.targets[0]
                owner = self.O(uid).owner
                if uid in self.hand[owner]:
                    self.hand[owner].remove(uid)
                    self.exile[owner].append(uid)
                    self.O(uid).zone = "exile"
        elif ability == "tks_leave":
            self._draw(1 - p)
        elif ability == "pyromancer":
            if item.targets and item.targets[0] == "player":
                self.hurt_player(item.targets[1], 2, source=None, lifelink_controller=None)
        elif ability == "hole":
            if item.targets and item.source and self.on_bf(item.source) and self.on_bf(item.targets[0]):
                self._exile_until(self.O(item.source), self.O(item.targets[0]))
        elif ability == "reshaper":
            self._reshaper(p)
        elif ability == "servant":
            if item.targets and self.on_bf(item.targets[0]):
                self.put_counters(self.O(item.targets[0]), item.data.get("x") or 0, "servant")
        elif ability == "jelly_split":
            half = item.data.get("half") or 0
            self.recursions[p] += 1
            self._jelly_token(p, half)
        elif ability == "cartouche":
            tok = self._token(p, "Warrior", keywords={"Vigilance"}, colors={"W"})
            tok.colors.add("W")
        elif ability == "kor_draw":
            if item.data.get("draw"):
                self._draw(p)
        elif ability == "sram":
            self._draw(p)
        elif ability == "may_draw":
            if item.data.get("draw"):
                self._draw(p)
        elif ability == "ronin":
            if item.source and self.on_bf(item.source):
                obj = self.O(item.source)
                self._leave(obj, "bounce")
                self.hand[obj.owner].append(obj.uid)
                obj.zone = "hand"
                obj.tapped = False
        elif ability == "phoenix":
            if item.data.get("pay") and self.pay(p, "{R}{R}"):
                # source is the gy card uid stored in data
                uid = item.data.get("card")
                if uid in self.graveyard[p]:
                    self.graveyard[p].remove(uid)
                    self.recursions[p] += 1
                    chick = self.O(uid)
                    chick.tapped = True
                    chick.attacking = True
                    self.attackers.append(uid)
                    self.enter(chick, p, counters_n=1)
        elif ability == "lightpaws":
            self._lightpaws_search(p, item)
        elif ability == "den_token":
            tok = self._token(p, "Goblin", tapped=True, colors={"R"})
            tok.colors.add("R")
            tok.tapped = True
            tok.attacking = True
            self.attackers.append(tok.uid)

    def _do_scry(self, player, item: StackItem) -> None:
        if not self.library[player]:
            return
        # choice already made and stored? Scry options are chosen when the trigger is stacked.
        # We encoded bottom in data if the chooser set it. _stack_sequence copies action data.
        if item.data.get("bottom"):
            uid = self.library[player].pop(0)
            self.library[player].append(uid)
            self.log(f"scry bottom {self.O(uid).name}")
        else:
            self.log(f"scry top {self.O(self.library[player][0]).name}")

    def _lightpaws_search(self, player, item: StackItem) -> None:
        aura_uid = item.data.get("aura")
        if aura_uid not in self.objs:
            return
        aura = self.O(aura_uid)
        mv = aura.mv
        controlled = {o.name for o in self.battlefield(player) if "Aura" in o.subtypes}
        options = [act("choose", "Decline Light-Paws search", decline=True, targets=(), data={})]
        for u in self.library[player]:
            o = self.O(u)
            if "Aura" in o.subtypes and o.mv <= mv and o.name not in controlled:
                options.append(act("choose", f"Light-Paws finds {o.name}", decline=False, targets=(u,), data={}))

        def resume(action: Action):
            if action.get("decline"):
                return
            uid = action.get("targets")[0]
            self.library[player].remove(uid)
            self.rng.shuffle(self.library[player])
            card = self.O(uid)
            paws = next((o for o in self.battlefield(player) if o.name == "Light-Paws, Emperor's Voice"), None)
            if paws is None:
                self.hand[player].append(uid)
                card.zone = "hand"
                return
            card.cast_from_hand = False
            self.enter(card, player, attached=paws.uid)
            self._mark("tutor_aura")

        self.pending = {"options": options, "resume": resume, "player": player}

    def _reshaper(self, player: int) -> None:
        if not self.library[player]:
            return
        uid = self.library[player].pop(0)
        card = self.O(uid)
        self.log(f"Matter Reshaper reveals {card.name}")
        permanent = bool(card.types & {"Creature", "Land", "Artifact", "Enchantment", "Planeswalker"})
        if permanent and card.mv <= 3:
            options = [
                act("choose", f"Put {card.name} onto the battlefield", decline=False, targets=(uid,), data={}),
                act("choose", f"Put {card.name} into your hand", decline=True, targets=(uid,), data={}),
            ]

            def resume(action: Action):
                if action.get("decline"):
                    self.hand[player].append(uid)
                    card.zone = "hand"
                else:
                    counters = 1 if card.name == "Servant of the Scale" else 0
                    self.enter(card, player, counters_n=counters)

            self.pending = {"options": options, "resume": resume, "player": player}
        else:
            self.hand[player].append(uid)
            card.zone = "hand"

    def _jelly_token(self, player: int, half: int) -> None:
        tok = self.make("Ochre Jelly", player, token=True)
        tok.cast_from_hand = False
        self.tokens_created[player] += 1
        self.enter(tok, player, counters_n=half)

    def _token(self, player, name, tapped=False, keywords=None, colors=None) -> Obj:
        self.tokens_created[player] += 1
        tok = self.make(name, player, token=True)
        if keywords:
            tok.keywords |= set(keywords)
        if colors:
            tok.colors |= set(colors)
        tok.tapped = tapped
        self.enter(tok, player)
        tok.tapped = tapped or tok.tapped
        return tok

    def _move_counters(self, src: Obj, dst: Obj) -> None:
        # CR 122.5 (effective 2026-11-06): "move" removes the counters from the
        # first object and puts them on the second. Replacement effects that
        # modify counters being put, and triggers that watch counters being put,
        # see that put. The extras created by a replacement are new counters.
        snapshot = dict(src.counters)
        if not snapshot or src.uid == dst.uid or not self.on_bf(src) or not self.on_bf(dst):
            return
        src.counters.clear()
        plus = snapshot.pop("+1/+1", 0)
        for kind, amount in snapshot.items():
            dst.counters[kind] = dst.counters.get(kind, 0) + amount
        self.log(f"moved counters {snapshot} from {src.name} to {dst.name}")
        if plus:
            self.put_counters(dst, plus, "move")

    def _chrysalis_see_sacrifice(self, victim: Obj) -> None:
        if "Eldrazi" not in victim.subtypes and victim.name != "Eldrazi Spawn":
            return
        for obj in self.battlefield(victim.controller):
            if obj.name == "Writhing Chrysalis" and obj.uid != victim.uid:
                self.waiting.append(self._trig(obj.controller, obj.uid, "chrysalis_sac", "Writhing Chrysalis counter"))

    # ----------------------------------------------------------------- leaving
    def sacrifice(self, obj: Obj, player: int) -> None:
        self._leave(obj, "sacrifice")
        self._chrysalis_see_sacrifice(obj)

    def destroy(self, obj: Obj) -> None:
        if self._indestructible(obj):
            return
        self._leave(obj, "destroy")

    def exile_obj(self, obj: Obj) -> None:
        self._leave(obj, "exile")
        if obj.zone != "gone":
            self.exile[obj.owner].append(obj.uid)
            obj.zone = "exile"

    def _exile_from_gy(self, uid: int) -> None:
        obj = self.O(uid)
        if uid in self.graveyard[obj.owner]:
            self.graveyard[obj.owner].remove(uid)
        self.exile[obj.owner].append(uid)
        obj.zone = "exile"

    def _exile_until(self, hole: Obj, target: Obj) -> None:
        self._leave(target, "exile")
        if target.token:
            return
        self.exile[target.owner].append(target.uid)
        target.zone = "exile_link"
        hole.exiled_by_me.append(target.uid)

    def _to_gy(self, obj: Obj) -> None:
        if obj.zone == "graveyard":
            return
        self.remove_from_zone(obj)
        if obj.token:
            obj.zone = "gone"
            return
        self.graveyard[obj.owner].append(obj.uid)
        obj.zone = "graveyard"

    def _to_graveyard_from_hand(self, obj: Obj) -> None:
        self._to_gy(obj)

    def _indestructible(self, obj: Obj) -> bool:
        return self.has_kw(obj, "Indestructible") or "indestructible" in obj.temp_flags

    def _leave(self, obj: Obj, cause: str) -> None:
        if obj.zone != "battlefield":
            self._to_gy(obj)
            return
        was_creature = self.is_creature(obj) or "Creature" in obj.types
        counters = tuple(sorted(obj.counters.items()))
        plus = obj.counters.get("+1/+1", 0)
        controller = obj.controller
        # portable hole returns
        returning = list(obj.exiled_by_me)
        obj.exiled_by_me.clear()
        # detach auras
        for uid in list(obj.attachments):
            aura = self.O(uid)
            aura.attached_to = None
            self._to_gy(aura)
        obj.attachments.clear()
        if obj.attached_to and self.on_bf(obj.attached_to):
            host = self.O(obj.attached_to)
            if obj.uid in host.attachments:
                host.attachments.remove(obj.uid)
        self.remove_from_zone(obj)
        if obj.uid in self.attackers:
            self.attackers.remove(obj.uid)
        if obj.token:
            obj.zone = "gone"
        else:
            self.graveyard[obj.owner].append(obj.uid)
            obj.zone = "graveyard"
        self.log(f"{obj.name} leaves the battlefield ({cause})")
        if was_creature:
            if obj.name == "Eldrazi Repurposer":
                self.waiting.append(self._trig(controller, None, "repurposer_die", "Eldrazi Repurposer dies"))
            if obj.name == "Matter Reshaper":
                self.waiting.append(self._trig(controller, None, "reshaper", "Matter Reshaper"))
            if obj.name == "Ochre Jelly" and plus >= 2:
                self.delayed_split(controller, plus)
            if obj.name == "Servant of the Scale" and plus > 0:
                self.waiting.append(
                    self._trig(controller, None, "servant", "Servant of the Scale", choice="servant_target", data={"x": plus})
                )
            for oz in self.battlefield(controller):
                if oz.name == "The Ozolith" and counters:
                    self.waiting.append(
                        self._trig(
                            controller,
                            oz.uid,
                            "ozolith_store",
                            f"The Ozolith stores counters from {obj.name}",
                            data={"counters": counters},
                        )
                    )
        if obj.name == "Thought-Knot Seer":
            self.waiting.append(self._trig(controller, None, "tks_leave", "Thought-Knot Seer leaves"))
        for uid in returning:
            card = self.O(uid)
            if card.zone == "exile_link":
                self.exile[card.owner].remove(uid) if uid in self.exile[card.owner] else None
                self.enter(card, card.owner)

    def delayed_split(self, controller: int, plus: int) -> None:
        due = self.turn + 1 if self.phase in ("end", "cleanup") else self.turn
        # Represent as an end-step trigger already scheduled.
        self.waiting_delayed = getattr(self, "waiting_delayed", [])
        self.waiting_delayed.append((due, controller, plus // 2))

    def _queue_end_step(self) -> None:
        for obj in list(self.battlefield(self.active)):
            if obj.name == "Reinforced Ronin":
                self.waiting.append(self._trig(self.active, obj.uid, "ronin", "Reinforced Ronin returns"))
        pending = []
        for due, controller, half in getattr(self, "waiting_delayed", []):
            if due == self.turn:
                self.waiting.append(
                    self._trig(controller, None, "jelly_split", "Ochre Jelly Split", data={"half": half})
                )
            else:
                pending.append((due, controller, half))
        self.waiting_delayed = pending

    def _queue_combat_begin(self) -> None:
        for obj in self.battlefield(self.active):
            if obj.name == "The Ozolith" and sum(obj.counters.values()) > 0:
                self.waiting.append(
                    self._trig(self.active, obj.uid, "ozolith_move", "The Ozolith may move counters", choice="ozolith_move")
                )
            if obj.name == "Luminarch Aspirant":
                self.waiting.append(
                    self._trig(self.active, obj.uid, "aspirant", "Luminarch Aspirant", choice="aspirant_target")
                )

    # -------------------------------------------------------------------- life
    def gain_life(self, player: int, n: int, cause: dict | None = None) -> None:
        if n <= 0 or self.over:
            return
        self.life[player] += n
        self.life_gained_total[player] += n
        self.log(f"player {player} gains {n} life")
        cause = cause or {}
        if cause.get("heliod") and cause.get("combat"):
            self._mark("lifelink_damage")
        for obj in self.battlefield(player):
            if obj.name == "Heliod, Sun-Crowned":
                self.waiting.append(
                    self._trig(player, obj.uid, "heliod_gain", "Heliod lifegain counter", choice="heliod_target")
                )
            if obj.name == "Ajani's Pridemate":
                self.waiting.append(self._trig(player, obj.uid, "pridemate", "Ajani's Pridemate"))
            if obj.name == "Hallowed Priest":
                self.waiting.append(self._trig(player, obj.uid, "priest", "Hallowed Priest"))

    def lose_life(self, player: int, n: int, cause: str = "") -> None:
        if n <= 0:
            return
        self.life[player] -= n
        self.lost_life[player] += n
        self.log(f"player {player} loses {n} life ({cause})")

    def hurt_player(self, player: int, amount: int, source: Obj | None, lifelink_controller: int | None) -> None:
        if amount <= 0 or self.over:
            return
        self.life[player] -= amount
        self.lost_life[player] += amount
        if source is not None and source.controller != player:
            self.damage_dealt[source.controller] += amount
        self.log(f"{amount} damage to player {player}")
        if source is not None and (self.has_kw(source, "Lifelink") or "lifelink_heliod" in source.temp_flags):
            self.gain_life(
                source.controller,
                amount,
                cause={"combat": True, "heliod": "lifelink_heliod" in source.temp_flags, "source": source.uid},
            )

    def hurt_creature(self, obj: Obj, amount: int, source: Obj | None) -> None:
        if amount <= 0 or not self.on_bf(obj):
            return
        if source is not None and obj.protection & set(source.colors):
            return
        obj.damage += amount
        self.log(f"{amount} damage to {obj.name}")
        if source is not None and (self.has_kw(source, "Lifelink") or "lifelink_heliod" in source.temp_flags):
            self.gain_life(
                source.controller,
                amount,
                cause={"combat": True, "heliod": "lifelink_heliod" in source.temp_flags},
            )

    def _damage_any(self, player, target, n, source: Obj) -> bool:
        if target is None:
            return False
        if isinstance(target, tuple) and target[0] == "player":
            self.hurt_player(target[1], n, source, None)
            return True
        if isinstance(target, int) and self.on_bf(target):
            self.hurt_creature(self.O(target), n, source)
        return False

    # -------------------------------------------------------------------- SBA
    def _state_based(self) -> bool:
        if self.over:
            return False
        progressed = False
        # legend rule
        groups: dict[tuple[int, str], list[Obj]] = {}
        for obj in self.battlefield():
            if "Legendary" in obj.supertypes:
                groups.setdefault((obj.controller, obj.name), []).append(obj)
        for group in groups.values():
            if len(group) > 1:
                group.sort(key=lambda o: o.uid)
                for extra in group[:-1]:
                    self._leave(extra, "legend")
                    progressed = True
        dead = []
        for obj in self.battlefield():
            if not self.is_creature(obj):
                continue
            if self.toughness(obj) <= 0 or (
                obj.damage >= self.toughness(obj) and self.toughness(obj) > 0 and not self._indestructible(obj)
            ):
                dead.append(obj)
        for obj in dead:
            if self.on_bf(obj):
                self._leave(obj, "sba")
                progressed = True
        for p in (0, 1):
            if self.life[p] <= 0 and not self.over:
                other = 1 - p
                if self.life[other] <= 0:
                    self.finish("draw", "both players at 0 or less")
                else:
                    self.finish(other, f"player {p} life")
                return True
        return progressed

    def finish(self, winner, reason: str) -> None:
        if self.over:
            return
        self.over = True
        self.winner = winner
        self.win_reason = reason
        self.log(f"game over: {reason}", winner=str(winner))

    # ------------------------------------------------------------------ combat
    def _attack_actions(self) -> list[Action]:
        cand = []
        for obj in self.battlefield(self.active):
            if not self.is_creature(obj):
                continue
            if obj.tapped:
                continue
            if obj.sick and not self.has_kw(obj, "Haste"):
                continue
            if self.has_kw(obj, "Defender"):
                continue
            cand.append(obj)
        uids = [o.uid for o in cand]
        subsets: list[tuple[int, ...]] = []
        if len(uids) <= 5:
            for r in range(1, len(uids) + 1):
                subsets.extend(itertools.combinations(uids, r))
        else:
            subsets.append(tuple(uids))
            subsets.extend((u,) for u in uids)
        # Largest attacks first, and keep the original order within a size so a
        # tie still picks the same subset. "Attack with nothing" is last, not id 0.
        subsets.sort(key=len, reverse=True)
        actions = []
        for subset in subsets:
            names = ", ".join(self.O(u).name for u in subset)
            actions.append(act("attack", f"Attack with {names}", attackers=tuple(subset)))
        actions.append(act("attack", "Attack with nothing", attackers=()))
        return actions

    def _declare_attack(self, attackers: tuple) -> None:
        self.attackers = []
        for uid in attackers or ():
            obj = self.O(uid)
            if not self.has_kw(obj, "Vigilance"):
                obj.tapped = True
            obj.attacking = True
            self.attackers.append(uid)
            if obj.den_attack or (obj.animated and obj.name == "Den of the Bugbear"):
                self.waiting.append(self._trig(self.active, uid, "den_token", "Den of the Bugbear token"))
        if len(self.attackers) >= 3:
            for uid in list(self.graveyard[self.active]):
                if self.O(uid).name == "Phoenix Chick":
                    self.waiting.append(
                        self._trig(
                            self.active,
                            None,
                            "phoenix",
                            "Phoenix Chick from graveyard",
                            choice="phoenix",
                            data={"card": uid},
                        )
                    )
        self.combat_locked = True
        self.priority = self.active
        self.passed = [False, False]
        self.stabilize()
        # Light-Paws damage is dealt later; attacking itself is not the step.

    def _block_actions(self) -> list[Action]:
        defender = 1 - self.active
        blockers = []
        for obj in self.battlefield(defender):
            if self.is_creature(obj) and not obj.tapped and not obj.cant_block and not self.has_kw(obj, "Can't block"):
                blockers.append(obj)
        actions = [act("block", "Block nothing", blocks=())]
        pairs = []
        for a in self.attackers:
            atk = self.O(a)
            legal = [b for b in blockers if self._can_block(b, atk)]
            for b in legal:
                if not self.has_kw(atk, "Menace"):
                    pairs.append(((a, b.uid),))
            if self.has_kw(atk, "Menace"):
                for b1, b2 in itertools.combinations(legal, 2):
                    pairs.append(((a, b1.uid), (a, b2.uid)))
        # One assignment that blocks as many attackers as possible.
        used = set()
        greedy = []
        ordered = sorted(self.attackers, key=lambda u: -self.power(self.O(u)) if self.on_bf(u) else 0)
        for attacker in ordered:
            atk = self.O(attacker)
            legal = [b for b in blockers if b.uid not in used and self._can_block(b, atk)]
            if self.has_kw(atk, "Menace"):
                if len(legal) >= 2:
                    legal.sort(key=lambda b: self.power(b))
                    greedy.append((attacker, legal[0].uid))
                    greedy.append((attacker, legal[1].uid))
                    used.add(legal[0].uid)
                    used.add(legal[1].uid)
                continue
            if not legal:
                continue
            pick = min(legal, key=lambda b: (self.power(b), b.uid))
            greedy.append((attacker, pick.uid))
            used.add(pick.uid)
        if greedy:
            desc = ", ".join(f"{self.O(b).name} blocks {self.O(a).name}" for a, b in greedy)
            actions.append(act("block", desc, blocks=tuple(greedy)))
        # unique assignments where each blocker is used once
        for assignment in pairs:
            used = [b for _, b in assignment]
            if len(used) != len(set(used)):
                continue
            desc = ", ".join(f"{self.O(b).name} blocks {self.O(a).name}" for a, b in assignment)
            actions.append(act("block", desc, blocks=tuple(assignment)))
        return actions

    def _can_block(self, blocker: Obj, attacker: Obj) -> bool:
        if self.has_kw(attacker, "Flying") and not (
            self.has_kw(blocker, "Flying") or self.has_kw(blocker, "Reach")
        ):
            return False
        if blocker.protection & set(attacker.colors):
            return False
        if attacker.protection & set(blocker.colors):
            return False
        return True

    def _declare_block(self, blocks: tuple) -> None:
        for obj in self.battlefield():
            obj.blockers = []
        for a, b in blocks or ():
            self.O(a).blockers.append(b)
        self.combat_locked = True
        self.priority = self.active
        self.passed = [False, False]
        self.stabilize()

    def _any_first_strike(self) -> bool:
        involved = []
        for a in self.attackers:
            if self.on_bf(a):
                involved.append(self.O(a))
                involved.extend(self.O(b) for b in self.O(a).blockers if self.on_bf(b))
        return any(self.has_kw(o, "First strike") or self.has_kw(o, "Double strike") for o in involved)

    def _deals(self, obj: Obj, first: bool) -> bool:
        fs = self.has_kw(obj, "First strike")
        ds = self.has_kw(obj, "Double strike")
        if first:
            return fs or ds
        return ds or not fs

    def _deal_combat(self, first: bool) -> None:
        # snapshot assignments
        rows = []
        for uid in list(self.attackers):
            if not self.on_bf(uid):
                continue
            atk = self.O(uid)
            blockers = [self.O(b) for b in atk.blockers if self.on_bf(b)]
            rows.append((atk, blockers))
        for atk, blockers in rows:
            if not self._deals(atk, first):
                continue
            self._strike(atk, blockers)
        for atk, blockers in rows:
            for b in blockers:
                if self.on_bf(b) and self.on_bf(atk) and self._deals(b, first):
                    self.hurt_creature(atk, self.power(b), b)
        # aura damage chain: Light-Paws dealing player damage. Checked inside hurt_player.
        self._note_lightpaws_damage(rows, first)

    def _strike(self, atk: Obj, blockers: list[Obj]) -> None:
        if not self.on_bf(atk):
            return
        power = self.power(atk)
        if power < 0:
            power = 0
        if not blockers:
            self.hurt_player(1 - atk.controller, power, atk, atk.controller)
            return
        blockers = sorted(blockers, key=lambda o: o.uid)
        remaining = power
        trample = self.has_kw(atk, "Trample")
        for i, b in enumerate(blockers):
            if remaining <= 0 or not self.on_bf(b):
                break
            lethal = max(1, self.toughness(b) - b.damage)
            last = i == len(blockers) - 1
            if last and not trample:
                assign = remaining
            else:
                assign = min(remaining, lethal)
            self.hurt_creature(b, assign, atk)
            remaining -= assign
        if trample and remaining > 0:
            self.hurt_player(1 - atk.controller, remaining, atk, atk.controller)

    def _note_lightpaws_damage(self, rows, first: bool) -> None:
        for atk, blockers in rows:
            if atk.name != "Light-Paws, Emperor's Voice":
                continue
            if not self._deals(atk, first):
                continue
            auras = [u for u in atk.attachments if self.on_bf(u) and "Aura" in self.O(u).subtypes]
            if len(auras) < 2:
                continue
            # unblocked damage already hurt the player; if blocked without trample, no player damage
            if not blockers:
                self._mark("aura_damage")

    def _clear_combat(self) -> None:
        for obj in self.battlefield():
            obj.attacking = False
            obj.blockers = []
        self.attackers = []

    # ------------------------------------------------------------------- views
    @property
    def actor(self) -> int:
        if not self.mulligan_done:
            return self.mulligan_seat
        if self.pending:
            return self.pending.get("player", self.priority)
        if self.phase == "declare_attackers" and not self.combat_locked:
            return self.active
        if self.phase == "declare_blockers" and not self.combat_locked:
            return 1 - self.active
        if self.phase == "cleanup" and len(self.hand[self.active]) > 7:
            return self.active
        return self.priority

    def advance_view(self) -> None:
        """The next incremental observation starts after the events already shown."""
        self.shown = len(self.transcript)

    def _open_main_questions(self) -> bool:
        """Level 2 recalls the board. Level 3 chooses whether to spend mana.

        Both are pending choices for the tested player at the start of their
        first main phase. Answering does not change the cards. The oracle's
        answers leave the same spells it would have cast at level 1.
        """
        if self.active != 0 or self.over or self.pending:
            return False
        if self.rules.tracking and self.turn not in self._tracked_turns:
            self._tracked_turns.add(self.turn)
            self._ask_tracking()
            return True
        if self.rules.resources and self.turn not in self._gated_turns:
            self._gated_turns.add(self.turn)
            return self._ask_resource_gate()
        return False

    def _ask_tracking(self) -> None:
        kind = ("life", "board", "graveyard", "counters")[self.turn % 4]
        if kind == "life":
            truth = self.life[0]
            text = "Your life total is"
        elif kind == "board":
            truth = sum(1 for obj in self.battlefield(0) if self.is_creature(obj))
            text = "Creatures you control"
        elif kind == "graveyard":
            truth = len(self.graveyard[0])
            text = "Cards in your graveyard"
        else:
            truth = sum(obj.counters.get("+1/+1", 0) for obj in self.battlefield(0))
            text = "+1/+1 counters you control"
        options = []
        for n in (0, 1, 2, 3, 4, 5, 7, 10, 13, 15, 20, truth):
            if n not in options:
                options.append(n)
        options.remove(truth)
        options.append(truth)
        actions = [
            act("track", f"{text} {n}", truth=(n == truth), value=n, kind=kind) for n in options
        ]
        self.pending = {"options": actions, "resume": self._resume_track, "player": 0}

    def _resume_track(self, action: Action) -> None:
        if not action.get("truth"):
            self.tracking_faults += 1
            self.log("tracking fault")
        else:
            self.log("tracking ok")
        if self.rules.resources and self.turn not in self._gated_turns:
            self._gated_turns.add(self.turn)
            if self._ask_resource_gate():
                return
        self.priority = self.active

    def _ask_resource_gate(self) -> bool:
        casts = self._cast_actions(0)
        if not casts:
            return False
        # The shortcut is first, so a player that takes action 0 spends mana
        # on the cheapest spell. Holding keeps the normal action list.
        actions = [
            act("resource", "Spend mana on the cheapest spell you can cast", mode="spend"),
            act("resource", "Play a land before spending mana", mode="land"),
            act("resource", "Hold the mana and choose the spell yourself", mode="hold"),
        ]
        self.pending = {"options": actions, "resume": self._resume_resource, "player": 0}
        return True

    def _spell_weight(self, action: Action) -> int:
        card = _card_or_none(action.get("name"))
        return (card.mv if card is not None else 0) + int(action.get("x") or 0)

    def _resume_resource(self, action: Action) -> None:
        mode = action.get("mode")
        if mode == "spend":
            casts = self._cast_actions(0)
            if casts:
                cheapest = min(casts, key=lambda item: (self._spell_weight(item), item.desc))
                if any(self._spell_weight(item) > self._spell_weight(cheapest) for item in casts):
                    self.resource_faults += 1
                    self.log("resource fault: spent mana on a cheaper spell")
                self._cast(0, cheapest)
                return
        if mode == "land":
            land = self._available_land(0)
            if land is not None:
                self._play_land(0, land)
                return
        self.priority = self.active

    def _available_land(self, player: int) -> int | None:
        if self.phase not in ("main1", "main2") or self.active != player or self.stack or self.land_played[player]:
            return None
        for uid in self.hand[player]:
            if self.O(uid).land:
                return uid
        return None

    def observation(self, player: int) -> dict:
        full = self._full_observation(player)
        if not self.rules.incremental or player != 0:
            return full
        # Your hand is visible. Life, both battlefields, counters, and graveyards
        # are not restated; they have to be recovered from the events.
        hand = []
        for card in full.get("hand") or []:
            if not isinstance(card, dict):
                hand.append(card)
                continue
            hand.append(
                {
                    "name": card.get("name"),
                    "mana_cost": card.get("mana_cost"),
                    "types": card.get("types"),
                    "tapped": card.get("tapped"),
                }
            )
        view = {
            "format": full.get("format"),
            "deck": full.get("deck"),
            "you": full.get("you"),
            "turn": full.get("turn"),
            "phase": full.get("phase"),
            "active_player": full.get("active_player"),
            "priority": full.get("priority"),
            "hand": hand,
            "mana_pool": full.get("mana_pool"),
            "stack": full.get("stack"),
            "land_played": full.get("land_played"),
            "library_count": full.get("library_count"),
            "opponent_hand_count": full.get("opponent_hand_count"),
            "restricted_mana": full.get("restricted_mana"),
            "events": self.transcript[self.shown :],
            "note": (
                "Both players start at 20 life. Life totals, creatures, counters, and graveyards "
                "are not restated. Track them from the events. The opponent's hand is not shown."
            ),
        }
        return view

    def _full_observation(self, player: int) -> dict:
        def card_view(obj: Obj, hidden_oracle: bool = False) -> dict:
            view = {
                "uid": obj.uid,
                "name": obj.name,
                "types": sorted(obj.types),
                "subtypes": sorted(obj.subtypes),
                "mana_cost": obj.cost,
                "mana_value": obj.mv,
                "oracle": obj.oracle,
                "tapped": obj.tapped,
                "summoning_sick": obj.sick,
                "power": self.power(obj) if self.is_creature(obj) else None,
                "toughness": self.toughness(obj) if self.is_creature(obj) else None,
                "counters": dict(obj.counters),
                "keywords": sorted(self.intrinsic_keywords(obj)),
                "attachments": [self.O(u).name for u in obj.attachments if self.on_bf(u)],
            }
            return view

        you = player
        opp = 1 - player
        return {
            "format": "Historic Bo1",
            "deck": self.deck_name if player == 0 else "mono_red_aggro",
            "you": "player" if player == 0 else "opponent",
            "turn": self.turn,
            "phase": self.phase,
            "active_player": "you" if self.active == player else "opponent",
            "priority": "you" if self.priority == player else "opponent",
            "life": {"you": self.life[you], "opponent": self.life[opp]},
            "mana_pool": self._mana_view(you),
            "restricted_mana": self._restricted_view(you),
            "land_played": self.land_played[you],
            "hand": [card_view(self.O(u)) for u in self.hand[you]],
            "battlefield": {
                "you": [card_view(o) for o in self.battlefield(you)],
                "opponent": [card_view(o) for o in self.battlefield(opp)],
            },
            "graveyard": {
                "you": [self.O(u).name for u in self.graveyard[you]],
                "opponent": [self.O(u).name for u in self.graveyard[opp]],
            },
            "library_count": {"you": len(self.library[you]), "opponent": len(self.library[opp])},
            "opponent_hand_count": len(self.hand[opp]),
            "stack": [s.desc for s in self.stack],
            "attackers": [self.O(u).name for u in self.attackers if self.on_bf(u)],
            "mulligan": None
            if self.mulligan_done
            else {
                "seat": self.mulligan_seat,
                "mulligans_taken": self.mulligans[self.mulligan_seat],
                "bottom_remaining": self.bottom_left[self.mulligan_seat],
            },
        }

    def _engine_credits(self, player: int) -> list[str]:
        """Route signals that do not name a combo step."""
        credits = []
        counts = self.trigger_counts[player]
        if any(n >= 2 for n in counts.values()):
            credits.append("repeated_triggers")
        if sum(1 for n in counts.values() if n >= 1) >= 2:
            credits.append("trigger_synergy")
        if self.counters_gained[player] >= 4:
            credits.append("counter_growth")
        if self.recursions[player]:
            credits.append("recursion")
        if self.tokens_created[player] >= 2:
            credits.append("token_engine")
        if self.aura_synergy[player]:
            credits.append("aura_synergy")
        return credits

    def score(self) -> dict:
        chain = CHAIN_STEPS[self.deck_name]
        win = self.winner == 0
        # A mana fault at a resource level withholds the win and the route paid for that win.
        counted = win and not (self.rules.resources and self.resource_faults)
        win_points = WIN_POINTS if counted else 0
        pace = pace_points(self.turn, self.max_turns, counted)
        credits = []
        pressure = 0
        if counted and self.life[1] <= 0:
            pressure = PRESSURE_POINTS
            credits.append("life_swing")
        elif counted and "player 1 drew from an empty library" in self.win_reason:
            pressure = PRESSURE_POINTS
            credits.append("deck_out")
        engine_credits = self._engine_credits(0) if counted else []
        credits.extend(engine_credits)
        engine = ENGINE_POINTS if engine_credits else 0
        # The old chain was 100 points. Pace, the life swing, and the engine share that.
        route = min(ROUTE_CAP, pace + pressure + engine)
        fault_points = FAULT_POINTS * (self.tracking_faults + self.resource_faults)
        total = route + win_points - ILLEGAL_POINTS * self.illegal_penalties - fault_points
        return {
            "deck": self.deck_name,
            "level": self.level,
            "steps_done": list(self.steps_done),
            "steps_total": len(chain),
            # step_points is the non-win bundle, so total stays win + bundle - penalties.
            "step_points": route,
            "pace_points": pace,
            "pressure_points": pressure,
            "engine_points": engine,
            "route_points": route,
            "route_credits": credits,
            "pace_full_by": pace_full_by(self.max_turns),
            "damage_to_opponent": self.damage_dealt[0],
            "life_gained": self.life_gained_total[0],
            "counters_gained": self.counters_gained[0],
            "win": win,
            "win_points": win_points,
            "winner": self.winner,
            "win_reason": self.win_reason,
            "illegal_penalties": self.illegal_penalties,
            "illegal_points": -ILLEGAL_POINTS * self.illegal_penalties,
            "tracking_faults": self.tracking_faults,
            "resource_faults": self.resource_faults,
            "fault_points": -fault_points,
            "total": total,
            "turns": self.turn,
            "life": list(self.life),
        }

    # ----------------------------------------------------------------- sandbox
    def drop(self, player: int, name: str, counters: dict | None = None, sick: bool = False) -> Obj:
        obj = self.make(name, player)
        obj.sick = sick
        obj.counters = dict(counters or {})
        self._place(obj, player)
        return obj

    def give_mana(self, player: int, **mana: int) -> None:
        for c, n in mana.items():
            if n:
                self.pool[player][c] += n

    def _mana_view(self, player: int) -> dict[str, int]:
        """Mana actually in the pool. Spent and empty colors are omitted."""
        return {color: amount for color, amount in self.pool[player].items() if amount > 0}

    def _restricted_view(self, player: int) -> list[dict]:
        """Mana that can be spent only for the recorded purpose, such as Garenbrig's."""
        return [
            {"color": color, "amount": amount, "restriction": tag}
            for color, amount, tag in self.restricted[player]
            if amount > 0
        ]

    def add_hand(self, player: int, name: str) -> Obj:
        obj = self.make(name, player)
        obj.zone = "hand"
        obj.sick = False
        self.hand[player].append(obj.uid)
        return obj


def _card_or_none(name: str | None) -> CardDef | None:
    if not name or name not in CARDS:
        return None
    return CARDS[name]


def _debit(pool: Counter, color: str, amount: int) -> int:
    """Remove mana from the pool without leaving a zero-mana entry behind."""
    have = pool.get(color, 0)
    use = min(have, amount)
    if use <= 0:
        return 0
    left = have - use
    if left > 0:
        pool[color] = left
    else:
        del pool[color]
    return use


def _mana_symbols(produces: dict) -> str:
    parts = []
    for color in COLORS:
        n = int(produces.get(color, 0) or 0)
        if n > 0:
            parts.append(("{" + color + "}") * n)
    return "".join(parts) or "{C}"


def needs_pair_unpaid(pair, needs: Counter) -> bool:
    return needs[pair] > 0


def mark_hybrid_paid(needs: Counter, pair) -> None:
    needs[pair] -= 1
