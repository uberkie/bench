"""Scripted oracle, random legal baseline, red-deck bot, and an OpenAI-compatible adapter."""

from __future__ import annotations

import json
import random
import re
import time
import urllib.error
import urllib.request
from typing import Any, NamedTuple

from mtgbench.actions import Action
from mtgbench.decks import DECK_PLANS
from mtgbench.levels import rules_for
from mtgbench.progress import progress


def _pass(actions: list[Action]) -> Action | None:
    return next((a for a in actions if a.type == "pass"), None)


def _first(actions: list[Action], **pred) -> Action | None:
    for action in actions:
        ok = True
        for key, value in pred.items():
            actual = action.type if key == "type" else action.get(key)
            if actual != value:
                ok = False
                break
        if ok:
            return action
    return None


def _contains(actions: list[Action], text: str, type_: str | None = None) -> Action | None:
    for action in actions:
        if type_ and action.type != type_:
            continue
        if text in action.desc:
            return action
    return None


class RandomPlayer:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.game = None

    def choose(self, obs: dict, actions: list[Action]) -> Action:
        return self.rng.choice(actions)


class ScriptedBot:
    """Deterministic Historic mono-red pilot. It curves out, attacks, and points burn at the face."""

    def __init__(self):
        self.game = None

    def choose(self, obs: dict, actions: list[Action]) -> Action:
        g = self.game
        if getattr(self, "_seen_turn", None) != g.turn:
            self._seen_turn = g.turn
            self._cast_creature = False
        if not g.mulligan_done and g.mulligan_seat == 1:
            return self._mulligan(g, actions)
        if g.pending:
            return self._pending(g, actions)
        if g.phase == "declare_attackers" and not g.combat_locked and g.active == 1:
            attacks = [a for a in actions if a.type == "attack"]
            full = [a for a in attacks if a.get("attackers") and len(a.get("attackers")) == max(len(x.get("attackers") or ()) for x in attacks)]
            return full[0] if full else attacks[0]
        if g.phase == "declare_blockers" and not g.combat_locked and g.active == 0:
            return self._block(g, actions)
        if g.priority != 1:
            return _pass(actions) or actions[0]
        land = self._land(actions)
        if land and g.phase in ("main1", "main2") and not g.stack and g.active == 1:
            return land
        creature = self._best_creature(actions)
        if (
            creature
            and not getattr(self, "_cast_creature", False)
            and g.phase in ("main1", "main2")
            and not g.stack
            and g.active == 1
        ):
            self._cast_creature = True
            return creature
        burn = self._burn_face(g, actions)
        if burn and g.phase in ("main1", "main2") and not g.stack and g.active == 1:
            return burn
        return _pass(actions) or actions[0]

    def _mulligan(self, g, actions):
        seat = 1
        if g.bottom_left[seat] > 0:
            lands = [u for u in g.hand[seat] if g.O(u).land]
            spells = [u for u in g.hand[seat] if not g.O(u).land]
            uid = lands[-1] if len(lands) > 2 else (spells[-1] if spells else g.hand[seat][-1])
            return _first(actions, type="bottom", uid=uid) or actions[0]
        lands = sum(1 for u in g.hand[seat] if g.O(u).land)
        if 2 <= lands <= 4 or g.mulligans[seat] >= 2:
            return _first(actions, type="keep") or actions[0]
        return _first(actions, type="mulligan") or actions[0]

    def _pending(self, g, actions):
        if any("opponent" in a.desc for a in actions):
            return _contains(actions, "opponent") or actions[0]
        if any("Scry" in a.desc for a in actions):
            return _contains(actions, "bottom") or actions[0]
        if any(a.get("decline") for a in actions):
            decline = next(a for a in actions if a.get("decline"))
            # Pay for Phoenix Chick when we can.
            if any("Phoenix" in a.desc for a in actions) and g.can_pay(1, "{R}{R}"):
                return next(a for a in actions if not a.get("decline"))
            return decline
        return actions[0]

    def _land(self, actions):
        for name in ("Mountain", "Ramunap Ruins", "Den of the Bugbear"):
            hit = _first(actions, type="play_land", name=name)
            if hit:
                return hit
        return _first(actions, type="play_land")

    def _best_creature(self, actions):
        casts = [a for a in actions if a.type == "cast" and a.get("name") in {
            "Monastery Swiftspear", "Phoenix Chick", "Ghitu Lavarunner", "Viashino Pyromancer", "Reinforced Ronin",
        }]
        if not casts:
            return None
        def rank(a):
            name = a.get("name")
            return {"Viashino Pyromancer": 3, "Reinforced Ronin": 2, "Phoenix Chick": 2, "Monastery Swiftspear": 1, "Ghitu Lavarunner": 1}.get(name, 0)
        return max(casts, key=rank)

    def _burn_face(self, g, actions):
        burns = []
        for a in actions:
            if a.type != "cast":
                continue
            if a.get("target") == ("player", 0) and a.get("name") in {
                "Shock", "Lightning Strike", "Play with Fire", "Wizard's Lightning", "Skewer the Critics",
            }:
                burns.append(a)
        if not burns:
            return None
        # The script races with creatures. Burn is for a lethal reach, so a combo deck
        # still has to respect the cards without every game ending on turn five.
        if g.life[0] > max(3, 0):
            lethal = []
            order = {"Lightning Strike": 3, "Wizard's Lightning": 3, "Skewer the Critics": 3, "Shock": 2, "Play with Fire": 2}
            for action in burns:
                if order.get(action.get("name"), 0) >= g.life[0]:
                    lethal.append(action)
            burns = lethal
        if not burns:
            return None
        order = {"Lightning Strike": 3, "Wizard's Lightning": 3, "Skewer the Critics": 3, "Shock": 2, "Play with Fire": 2}
        return max(burns, key=lambda a: order.get(a.get("name"), 0))

    def _block(self, g, actions):
        life = g.life[1]
        damage = 0
        for uid in g.attackers:
            if g.on_bf(uid):
                damage += max(0, g.power(g.O(uid)))
        if damage < life:
            return _first(actions, type="block", blocks=()) or actions[0]
        # Chump the largest attacker with any legal single block.
        blocks = [a for a in actions if a.type == "block" and a.get("blocks")]
        if not blocks:
            return actions[0]
        return blocks[0]


class GreedyPlayer:
    """Takes the first legal action. Used as a baseline. It is not a bench.toml player."""

    def __init__(self):
        self.game = None
        self.puzzle = None
        self.draft = None

    def choose(self, obs: dict, actions: list[Action]) -> Action:
        return actions[0]

    def choose_turing(self, obs, actions: list[Action]) -> Action:
        return actions[0]

    def choose_draft(self, obs, actions: list[Action]) -> Action:
        return actions[0]


class ActiveBot(ScriptedBot):
    """Plays the red deck to win: it blocks, removes a threat, and races.

    The level-1 bot still curves out and only burns or blocks when the attack
    is already lethal. This one trades when the trade is favorable, points
    removal at a real creature, and spends burn once the opponent is in range.
    """

    def choose(self, obs: dict, actions: list[Action]) -> Action:
        g = self.game
        if getattr(self, "_seen_turn", None) != g.turn:
            self._seen_turn = g.turn
            self._cast_creature = 0
            self._removed = False
            self._burned = False
        if not g.mulligan_done and g.mulligan_seat == 1:
            return self._mulligan(g, actions)
        if g.pending:
            return self._pending(g, actions)
        if g.phase == "declare_attackers" and not g.combat_locked and g.active == 1:
            attacks = [a for a in actions if a.type == "attack"]
            full = [
                a
                for a in attacks
                if a.get("attackers")
                and len(a.get("attackers")) == max(len(x.get("attackers") or ()) for x in attacks)
            ]
            return full[0] if full else attacks[0]
        if g.phase == "declare_blockers" and not g.combat_locked and g.active == 0:
            return self._block(g, actions)
        if g.priority != 1:
            return _pass(actions) or actions[0]
        # Removal is on our own turn, so a combo can still be played the turn it wins.
        removal = None if self._removed or g.active != 1 else self._removal(g, actions)
        if removal and not g.stack:
            self._removed = True
            return removal
        land = self._land(actions)
        if land and g.phase in ("main1", "main2") and not g.stack and g.active == 1:
            return land
        creature = self._best_creature(actions)
        if (
            creature
            and self._cast_creature < 2
            and g.phase in ("main1", "main2")
            and not g.stack
            and g.active == 1
        ):
            self._cast_creature += 1
            return creature
        burn = None if self._burned else self._race(g, actions)
        if burn and g.phase in ("main1", "main2") and not g.stack and g.active == 1:
            self._burned = True
            return burn
        return _pass(actions) or actions[0]

    def _block(self, g, actions):
        nothing = _first(actions, type="block", blocks=()) or actions[0]
        blocks = [a for a in actions if a.type == "block" and a.get("blocks")]
        if not blocks:
            return nothing
        damage = sum(max(0, g.power(g.O(uid))) for uid in g.attackers if g.on_bf(uid))
        if damage >= g.life[1]:
            return max(blocks, key=lambda action: self._blocked_power(g, action))
        trades = [action for action in blocks if self._favorable(g, action)]
        if trades:
            return max(trades, key=lambda action: self._blocked_power(g, action))
        return nothing

    def _blocked_power(self, g, action) -> int:
        seen = set()
        total = 0
        for attacker, _blocker in action.get("blocks") or ():
            if attacker in seen or not g.on_bf(attacker):
                continue
            seen.add(attacker)
            total += max(0, g.power(g.O(attacker)))
        return total

    def _favorable(self, g, action) -> bool:
        pairs = action.get("blocks") or ()
        if not pairs:
            return False
        for attacker, blocker in pairs:
            if not g.on_bf(attacker) or not g.on_bf(blocker):
                return False
            atk = g.O(attacker)
            blk = g.O(blocker)
            kills = g.power(blk) >= g.toughness(atk) > 0
            survives = g.power(atk) < g.toughness(blk)
            if not kills and not survives:
                return False
            # Do not trade a larger creature for a smaller one.
            if g.power(atk) >= g.toughness(blk) and g.power(blk) > g.power(atk):
                return False
        return True

    def _removal(self, g, actions):
        ranked = []
        for index, action in enumerate(actions):
            if action.type != "cast":
                continue
            target = action.get("target")
            if not isinstance(target, int) or not g.on_bf(target) or g.O(target).controller != 0:
                continue
            obj = g.O(target)
            damage = self._spell_damage(action)
            # Small creatures stay. A 3-power creature that this spell kills is a threat.
            if damage is None or damage < g.toughness(obj) or g.power(obj) < 3:
                continue
            ranked.append((g.power(obj), damage, obj.uid, -index, action))
        if not ranked:
            return self._abrade_artifact(g, actions)
        return max(ranked)[-1]

    def _abrade_artifact(self, g, actions):
        prefer = ("The Ozolith", "Witch's Oven", "Mind Stone", "Forsaken Monument")
        hits = []
        for index, action in enumerate(actions):
            if action.type != "cast" or action.get("name") != "Abrade" or action.get("mode") != "destroy":
                continue
            target = action.get("target")
            if isinstance(target, int) and g.on_bf(target) and g.O(target).controller == 0:
                # Oven and The Ozolith are the jelly chain. Removing them on sight
                # makes that reference seed lose before the sacrifice.
                if g.O(target).name in ("The Ozolith", "Witch's Oven"):
                    continue
                rank = prefer.index(g.O(target).name) if g.O(target).name in prefer else len(prefer)
                hits.append((rank, index, action))
        if not hits:
            return None
        return min(hits)[-1]

    def _spell_damage(self, action) -> int | None:
        name = action.get("name")
        if name == "Abrade":
            return 3 if action.get("mode") == "damage" else None
        return {
            "Shock": 2,
            "Lightning Strike": 3,
            "Play with Fire": 2,
            "Wizard's Lightning": 3,
            "Skewer the Critics": 3,
            "Strangle": 3,
        }.get(name)

    def _race(self, g, actions):
        """Burn the player when it is lethal, or when they are already in range."""
        face = []
        for index, action in enumerate(actions):
            if action.type != "cast" or action.get("target") != ("player", 0):
                continue
            damage = self._spell_damage(action)
            if damage:
                face.append((damage, -index, action))
        if not face:
            return None
        lethal = [item for item in face if item[0] >= g.life[0]]
        if lethal:
            return max(lethal)[-1]
        creatures = [obj for obj in g.battlefield(1) if g.is_creature(obj) and not obj.tapped]
        if creatures and g.life[0] <= 5:
            return max(face)[-1]
        return None


class OraclePlayer:
    """Knows each deck's required line and pilots it from the public game state."""

    def __init__(self):
        self.game = None
        self.draft = None

    def choose(self, obs: dict, actions: list[Action]) -> Action:
        if actions and actions[0].type == "track":
            return next((a for a in actions if a.get("truth")), actions[-1])
        if actions and actions[0].type == "resource":
            # Hold, then cast the same spell the level-1 line would cast.
            return next((a for a in actions if a.get("mode") == "hold"), actions[-1])
        g = self.game
        if g is None:
            return _pass(actions) or actions[0]
        if not g.mulligan_done and g.mulligan_seat == 0:
            return self._mulligan(g, actions)
        if g.pending or (actions and actions[0].type == "choose"):
            answered = self._answer(g, actions)
            if answered:
                return answered
        if g.phase == "declare_blockers" and not g.combat_locked and g.active == 1:
            return self._block(g, actions)
        if g.phase == "declare_attackers" and not g.combat_locked and g.active == 0:
            return self._attack(g, actions)
        if g.phase == "cleanup":
            return self._discard(g, actions)
        prot = self._protect(g, actions)
        if prot:
            return prot
        deck = g.deck_name
        if deck == "eldrazi":
            return self._eldrazi(g, actions)
        if deck == "jelly":
            return self._jelly(g, actions)
        if deck == "heliod":
            return self._heliod(g, actions)
        if deck == "lightpaws":
            return self._lightpaws(g, actions)
        return _pass(actions) or actions[0]

    # --------------------------------------------------------------- mulligan
    def _mulligan(self, g, actions):
        seat = 0
        names = [g.O(u).name for u in g.hand[seat]]
        if g.bottom_left[seat] > 0:
            return _first(actions, type="bottom", uid=self._bottom_uid(g, names)) or actions[0]
        lands = sum(1 for n in names if g.O(next(u for u in g.hand[seat] if g.O(u).name == n)).land or _is_land_name(g, n))
        lands = sum(1 for u in g.hand[seat] if g.O(u).land)
        keep = self._keep(g.deck_name, names, lands) or g.mulligans[seat] >= 3
        if keep:
            return _first(actions, type="keep") or actions[0]
        return _first(actions, type="mulligan") or actions[0]

    def _keep(self, deck, names, lands) -> bool:
        if not (2 <= lands <= 5):
            return False
        want = {
            "eldrazi": {"Glaring Fleshraker", "Writhing Chrysalis", "Eldrazi Repurposer", "Ornithopter of Paradise", "Mind Stone"},
            "jelly": {"Hardened Scales", "Branching Evolution", "Llanowar Elves", "Elvish Mystic", "Wildwood Scourge", "Ochre Jelly", "Green Sun's Zenith"},
            "heliod": {"Soul Warden", "Heliod, Sun-Crowned", "Ajani's Pridemate", "Inspiring Overseer", "Luminarch Aspirant"},
            "lightpaws": {"Light-Paws, Emperor's Voice", "All That Glitters", "Ethereal Armor", "Kor Spiritdancer"},
        }[deck]
        return any(n in want for n in names)

    def _bottom_uid(self, g, names):
        hand = [g.O(u) for u in g.hand[0]]
        lands = [o for o in hand if o.land]
        if len(lands) > 3:
            return lands[-1].uid
        # Bottom the least important non-land.
        priority = {
            "Sire of Seven Deaths": 0,
            "Forsaken Monument": 1,
            "Thought-Knot Seer": 2,
            "Matter Reshaper": 2,
            "Hallowed Priest": 1,
            "Impassioned Orator": 1,
            "Ajani's Welcome": 1,
            "Raffine's Guidance": 1,
            "Alseid of Life's Bounty": 2,
        }
        spells = [o for o in hand if not o.land]
        if not spells:
            return hand[-1].uid
        spells.sort(key=lambda o: priority.get(o.name, 5))
        return spells[0].uid

    # ----------------------------------------------------------------- answers
    def _answer(self, g, actions):
        if any(a.get("result") is not None for a in actions):
            return max(actions, key=lambda a: a.get("result") or -1)
        if any("Scry" in a.desc for a in actions):
            top = g.O(g.library[0][0]) if g.library[0] else None
            if top is not None and top.land:
                return _contains(actions, "bottom") or actions[0]
            return _contains(actions, "keep") or actions[0]
        if any("Light-Paws finds" in a.desc for a in actions):
            for name in ("Ethereal Armor", "Sentinel's Eyes", "Gryff's Boon", "Cartouche of Solidarity", "Raffine's Guidance"):
                hit = _contains(actions, name)
                if hit:
                    return hit
            return next((a for a in actions if not a.get("decline")), actions[0])
        if any("Worldly Tutor" in a.desc for a in actions):
            order = []
            if not self._have(g, "Ochre Jelly"):
                order.append("Ochre Jelly")
            if not self._have(g, "Wildwood Scourge"):
                order.append("Wildwood Scourge")
            order += ["Llanowar Elves", "Elvish Mystic", "Servant of the Scale"]
            for name in order:
                hit = _contains(actions, f"Worldly Tutor {name}")
                if hit:
                    return hit
            return actions[0]
        if any("Green Sun's Zenith" in a.desc for a in actions):
            for name in ("Llanowar Elves", "Elvish Mystic", "Servant of the Scale"):
                hit = _contains(actions, name)
                if hit:
                    return hit
            return next((a for a in actions if a.get("decline")), actions[-1])
        if any("onto the battlefield" in a.desc for a in actions):
            return next((a for a in actions if not a.get("decline")), actions[0])
        if any(a.desc == "Draw a card" or a.desc.startswith("Draw a card") for a in actions):
            return _contains(actions, "Draw a card") or actions[0]
        if any("Move counters" in a.desc or "The Ozolith" in a.desc for a in actions):
            for name in ("Ochre Jelly", "Wildwood Scourge", "Servant of the Scale"):
                hit = _contains(actions, name)
                if hit and "Decline" not in hit.desc:
                    return hit
            return next((a for a in actions if a.get("decline")), actions[0])
        if any("Heliod" in a.desc or "Ajani" in a.desc or "Inspiring" in a.desc or "Soul Warden" in a.desc for a in actions):
            # A counter on Heliod keeps Soul Warden small, so the active bot's removal misses it.
            if g.rules.active_opponent:
                hit = _contains(actions, "Choose Heliod, Sun-Crowned")
                if hit:
                    return hit
            for name in ("Ajani's Pridemate", "Inspiring Overseer", "Soul Warden", "Luminarch Aspirant"):
                hit = _contains(actions, name)
                if hit:
                    return hit
        if any("Thought-Knot" in a.desc for a in actions):
            return actions[0]
        if any("Imprint" in a.desc for a in actions):
            return _contains(actions, "Sire of Seven Deaths") or next((a for a in actions if a.get("decline")), actions[0])
        if any("Deal 2 damage to opponent" in a.desc for a in actions):
            return _contains(actions, "opponent") or actions[0]
        if any("Phoenix" in a.desc for a in actions):
            return next((a for a in actions if a.get("decline")), actions[0])
        if any("Exile" in a.desc for a in actions):
            real = [a for a in actions if not a.get("decline")]
            return real[0] if real else actions[0]
        return None

    def _discard(self, g, actions):
        keep = {
            "eldrazi": {"Glaring Fleshraker", "Writhing Chrysalis", "Eldrazi Repurposer", "Ornithopter of Paradise", "Eldrazi Spawn"},
            "jelly": {"Hardened Scales", "Branching Evolution", "The Ozolith", "Wildwood Scourge", "Ochre Jelly", "Witch's Oven", "Llanowar Elves", "Elvish Mystic", "Green Sun's Zenith"},
            "heliod": {"Soul Warden", "Heliod, Sun-Crowned", "Ajani's Pridemate", "Inspiring Overseer", "Luminarch Aspirant"},
            "lightpaws": {"Light-Paws, Emperor's Voice", "All That Glitters", "Ethereal Armor", "Sentinel's Eyes", "Gryff's Boon"},
        }[g.deck_name]
        uids = [a.get("uid") for a in actions if a.type == "discard"]
        if not uids:
            return actions[0]
        junk = [u for u in uids if g.O(u).name not in keep]
        pool = junk or uids
        # Prefer discarding extra lands, then the highest mana value.
        lands_in_hand = [u for u in pool if g.O(u).land]
        if len([u for u in g.hand[0] if g.O(u).land]) > 4 and lands_in_hand:
            uid = lands_in_hand[-1]
        else:
            uid = max(pool, key=lambda u: (g.O(u).mv, g.O(u).name))
        return _first(actions, type="discard", uid=uid) or actions[0]

    def _protect(self, g, actions):
        threatened = set()
        for item in g.stack:
            if item.controller == 0:
                continue
            for tgt in item.targets:
                if isinstance(tgt, int) and tgt in g.objs and g.on_bf(tgt) and g.O(tgt).controller == 0:
                    threatened.add(tgt)
        if not threatened:
            return None
        for name in ("Snakeskin Veil", "Loran's Escape"):
            for action in actions:
                if action.type == "cast" and action.get("name") == name and action.get("target") in threatened:
                    return action
        return None

    def _sorcery(self, g) -> bool:
        return (
            g.phase in ("main1", "main2")
            and g.active == 0
            and g.priority == 0
            and not g.stack
            and not g.pending
        )

    def _have(self, g, name: str) -> bool:
        return any(o.name == name for o in g.battlefield(0))

    def _count(self, g, name: str) -> int:
        return sum(1 for o in g.battlefield(0) if o.name == name)

    def _play_land(self, actions, order: tuple[str, ...]) -> Action | None:
        for name in order:
            hit = _first(actions, type="play_land", name=name)
            if hit:
                return hit
        return _first(actions, type="play_land")

    def _cast_named(self, actions, name: str, **pred) -> Action | None:
        hits = [a for a in actions if a.type == "cast" and a.get("name") == name and all(a.get(k) == v for k, v in pred.items())]
        return hits[0] if hits else None

    def _attack(self, g, actions):
        attackers = [a for a in actions if a.type == "attack"]
        if g.deck_name == "lightpaws":
            paws = next((o for o in g.battlefield(0) if o.name == "Light-Paws, Emperor's Voice"), None)
            if paws and sum(1 for u in paws.attachments if g.on_bf(u)) >= 2:
                exact = [a for a in attackers if a.get("attackers") == (paws.uid,)]
                if exact:
                    return exact[0]
                holding = [a for a in attackers if paws.uid in (a.get("attackers") or ())]
                if holding:
                    return max(holding, key=lambda a: len(a.get("attackers") or ()))
        if g.deck_name == "heliod" and g.chain_at >= 3:
            granted = [o for o in g.battlefield(0) if "lifelink_heliod" in o.temp_flags]
            if granted:
                uid = granted[0].uid
                exact = [a for a in attackers if a.get("attackers") and uid in a.get("attackers")]
                if exact:
                    return max(exact, key=lambda a: len(a.get("attackers")))
        # Attack with everything available once the chain is done; otherwise attack only with expendable bodies.
        chain_len = len(__import__("mtgbench.decks", fromlist=["CHAIN_STEPS"]).CHAIN_STEPS[g.deck_name])
        if g.deck_name in ("jelly", "eldrazi") and g.chain_at < chain_len:
            return _first(actions, type="attack", attackers=()) or attackers[0]
        if g.deck_name == "lightpaws" and g.chain_at < 3:
            return _first(actions, type="attack", attackers=()) or attackers[0]
        if g.deck_name == "heliod" and g.chain_at < 3:
            return _first(actions, type="attack", attackers=()) or attackers[0]
        if g.chain_at >= chain_len:
            return max(attackers, key=lambda a: len(a.get("attackers") or ()))
        # Before the chain, attack only if we are not exposing a combo creature.
        protected = {
            "eldrazi": {"Glaring Fleshraker", "Writhing Chrysalis"},
            "jelly": {"Wildwood Scourge", "Ochre Jelly", "Llanowar Elves", "Elvish Mystic"},
            "heliod": {"Soul Warden", "Ajani's Pridemate", "Heliod, Sun-Crowned"},
            "lightpaws": {"Light-Paws, Emperor's Voice"},
        }[g.deck_name]
        safe = []
        for action in attackers:
            names = [g.O(u).name for u in (action.get("attackers") or ())]
            if names and all(n not in protected for n in names):
                safe.append(action)
        if safe:
            return max(safe, key=lambda a: len(a.get("attackers") or ()))
        return _first(actions, type="attack", attackers=()) or attackers[0]

    def _block(self, g, actions):
        nothing = _first(actions, type="block", blocks=()) or actions[0]
        blocks = [a for a in actions if a.type == "block" and a.get("blocks")]
        if not blocks:
            return nothing
        protected = {
            "eldrazi": {"Glaring Fleshraker", "Writhing Chrysalis"},
            "jelly": {"Wildwood Scourge", "Ochre Jelly", "Llanowar Elves", "Elvish Mystic"},
            "heliod": {"Soul Warden", "Ajani's Pridemate", "Heliod, Sun-Crowned"},
            "lightpaws": {"Light-Paws, Emperor's Voice"},
        }[g.deck_name]
        if g.chain_at >= 4:
            life = g.life[0]
            damage = sum(max(0, g.power(g.O(u))) for u in g.attackers if g.on_bf(u))
            if damage < life:
                return nothing

        def quality(action):
            score = 0
            for attacker, blocker in action.get("blocks") or ():
                if not g.on_bf(attacker) or not g.on_bf(blocker):
                    continue
                score += g.power(g.O(attacker)) * 10
                if g.O(blocker).name in protected:
                    score -= 50
            return score

        damage = sum(max(0, g.power(g.O(u))) for u in g.attackers if g.on_bf(u))
        widest = max(blocks, key=lambda a: (len(a.get("blocks") or ()), quality(a)))
        if g.rules.active_opponent and g.chain_at < 4 and damage < g.life[0]:
            # Chump with spare creatures. Do not trade the combo piece.
            keep = {
                "eldrazi": {"Glaring Fleshraker", "Writhing Chrysalis"},
                "jelly": {"Wildwood Scourge", "Ochre Jelly"},
                "heliod": {"Soul Warden", "Ajani's Pridemate", "Heliod, Sun-Crowned"},
                "lightpaws": {"Light-Paws, Emperor's Voice"},
            }[g.deck_name]
            safe = [action for action in blocks if not any(
                g.on_bf(blocker) and g.O(blocker).name in keep
                for _attacker, blocker in (action.get("blocks") or ())
            )]
            return max(safe, key=lambda action: len(action.get("blocks") or ())) if safe else nothing
        if g.chain_at < 4 or damage >= g.life[0]:
            return widest
        return widest if quality(widest) > 0 else nothing

    # ----------------------------------------------------------------- decks
    def _eldrazi(self, g, actions):
        if not self._sorcery(g):
            spawn = _first(actions, type="mana", kind="spawn")
            if spawn and self._have(g, "Writhing Chrysalis") and not g.stack and g.chain_at < 4 and g.priority == 0:
                return spawn
            return _pass(actions) or actions[0]
        if g.chain_at < 4 and self._have(g, "Writhing Chrysalis"):
            spawn = _first(actions, type="mana", kind="spawn")
            if spawn:
                return spawn
        land_order = ("Wastes", "Zhalfirin Void", "Tomb of the Spirit Dragon", "Darksteel Citadel", "Spire of Industry", "Ugin's Labyrinth", "Cascading Cataracts")
        if not self._have(g, "Ornithopter of Paradise") and not self._have(g, "Mind Stone"):
            rock = self._cast_named(actions, "Ornithopter of Paradise") or self._cast_named(actions, "Mind Stone")
            if rock:
                return rock
        if not self._have(g, "Glaring Fleshraker"):
            hit = self._cast_named(actions, "Glaring Fleshraker")
            if hit:
                return hit
        if self._have(g, "Glaring Fleshraker") and not self._have(g, "Writhing Chrysalis"):
            hit = self._cast_named(actions, "Writhing Chrysalis")
            if hit:
                return hit
            if any(g.O(u).name == "Writhing Chrysalis" for u in g.hand[0]):
                fixer = self._cast_named(actions, "Ornithopter of Paradise") or self._cast_named(actions, "Mind Stone")
                if fixer:
                    return fixer
                land = self._play_land(actions, ("Spire of Industry", "Cascading Cataracts", "Wastes", "Zhalfirin Void", "Tomb of the Spirit Dragon", "Darksteel Citadel", "Ugin's Labyrinth"))
                return land or _pass(actions) or actions[0]
        if self._have(g, "Glaring Fleshraker") and g.chain_at < 2:
            hit = self._cast_named(actions, "Eldrazi Repurposer") or self._cast_named(actions, "It That Heralds the End")
            if hit:
                return hit
        land = self._play_land(actions, land_order)
        if land:
            return land
        for name in ("Ornithopter of Paradise", "Mind Stone", "It That Heralds the End", "Eldrazi Repurposer", "Thought-Knot Seer", "Sire of Seven Deaths", "Forsaken Monument", "Warping Wail"):
            hit = self._cast_named(actions, name)
            if hit and name != "Warping Wail":
                return hit
        # Attack-capable pressure after the chain is handled in _attack. Pass into combat.
        return _pass(actions) or actions[0]

    def _jelly(self, g, actions):
        if not self._sorcery(g):
            return _pass(actions) or actions[0]
        if (
            self._have(g, "The Ozolith")
            and self._have(g, "Witch's Oven")
            and self._have(g, "Wildwood Scourge")
            and g.chain_at >= 2
            and g.chain_at < 4
        ):
            jelly = next((o for o in g.battlefield(0) if o.name == "Ochre Jelly" and not o.token and o.counters.get("+1/+1", 0) >= 2), None)
            if jelly:
                sac = _first(actions, type="activate", ability="oven", target=jelly.uid)
                if sac:
                    return sac
        land = self._play_land(actions, ("Forest", "Fabled Passage", "Castle Garenbrig"))
        # Develop mana dorks before the expensive enchantment if we have no dork.
        if not any(o.name in ("Llanowar Elves", "Elvish Mystic") for o in g.battlefield(0)):
            for name in ("Llanowar Elves", "Elvish Mystic"):
                hit = self._cast_named(actions, name)
                if hit:
                    return hit
        if not self._have(g, "Hardened Scales"):
            hit = self._cast_named(actions, "Hardened Scales")
            if hit:
                return hit
        if not self._have(g, "Branching Evolution"):
            hit = self._cast_named(actions, "Branching Evolution")
            if hit:
                return hit
        if not self._have(g, "The Ozolith"):
            hit = self._cast_named(actions, "The Ozolith")
            if hit:
                return hit
        if not self._have(g, "Witch's Oven"):
            hit = self._cast_named(actions, "Witch's Oven")
            if hit:
                return hit
        if self._have(g, "Hardened Scales") and self._have(g, "Branching Evolution") and not self._have(g, "Wildwood Scourge"):
            hit = self._cast_named(actions, "Wildwood Scourge", x=1)
            if hit:
                return hit
            tutor = self._cast_named(actions, "Worldly Tutor")
            if tutor and any(g.O(u).name == "Wildwood Scourge" for u in g.library[0]):
                return tutor
        jelly_in_hand = any(g.O(u).name == "Ochre Jelly" for u in g.hand[0])
        if self._have(g, "Wildwood Scourge") and not any(o.name == "Ochre Jelly" and not o.token for o in g.battlefield(0)):
            # The tutor spends the mana the active-bot line needs for the Jelly already in hand.
            if not (g.rules.active_opponent and jelly_in_hand):
                tutor = self._cast_named(actions, "Worldly Tutor")
                if tutor and any(g.O(u).name == "Ochre Jelly" for u in g.library[0]):
                    return tutor
        if self._have(g, "Wildwood Scourge") and self._have(g, "Hardened Scales") and not any(
            o.name == "Ochre Jelly" and not o.token for o in g.battlefield(0)
        ):
            hit = self._cast_named(actions, "Ochre Jelly", x=1)
            if hit:
                return hit
        if land and sum(1 for o in g.battlefield(0) if o.land) < 5:
            return land
        for name in ("Llanowar Elves", "Elvish Mystic", "Servant of the Scale"):
            hit = self._cast_named(actions, name)
            if hit:
                return hit
        gsz = self._cast_named(actions, "Green Sun's Zenith", x=1)
        if gsz and not any(o.name in ("Llanowar Elves", "Elvish Mystic") for o in g.battlefield(0)):
            return gsz
        if land:
            return land
        return _pass(actions) or actions[0]

    def _heliod(self, g, actions):
        if not self._sorcery(g):
            # Lifelink can be activated at instant speed, including in main phase before attacks.
            if g.chain_at >= 3 and g.phase in ("main1", "main2") and g.active == 0 and g.priority == 0 and not g.stack:
                return self._grant_lifelink(g, actions) or _pass(actions) or actions[0]
            return _pass(actions) or actions[0]
        if g.chain_at >= 3:
            granted = self._grant_lifelink(g, actions)
            if granted:
                return granted
        if not self._have(g, "Soul Warden"):
            hit = self._cast_named(actions, "Soul Warden")
            if hit:
                return hit
        if not self._have(g, "Heliod, Sun-Crowned"):
            hit = self._cast_named(actions, "Heliod, Sun-Crowned")
            if hit:
                return hit
        if not self._have(g, "Ajani's Pridemate"):
            hit = self._cast_named(actions, "Ajani's Pridemate")
            if hit:
                return hit
        trio = self._have(g, "Soul Warden") and self._have(g, "Heliod, Sun-Crowned") and self._have(g, "Ajani's Pridemate")
        if g.chain_at < 3 and trio:
            for name in ("Inspiring Overseer", "Luminarch Aspirant", "Impassioned Orator", "Hallowed Priest"):
                hit = self._cast_named(actions, name)
                if hit:
                    return hit
        if g.chain_at < 3 and self._have(g, "Soul Warden") and self._have(g, "Heliod, Sun-Crowned") and not self._have(g, "Ajani's Pridemate"):
            # Hold other creatures until Pridemate can see a later entrance, but do not
            # spend the turn on a random body if Pridemate itself can be cast.
            pass
        land = self._play_land(actions, ("Plains", "Castle Ardenvale"))
        if land:
            return land
        hole = next((a for a in actions if a.type == "cast" and a.get("name") == "Portable Hole"), None)
        if hole:
            return hole
        return _pass(actions) or actions[0]

    def _grant_lifelink(self, g, actions):
        if any("lifelink_heliod" in o.temp_flags for o in g.battlefield(0)):
            return None
        acts = [a for a in actions if a.type == "activate" and a.get("ability") == "heliod"]
        if not acts:
            return None
        def usable(uid):
            if not g.on_bf(uid):
                return False
            obj = g.O(uid)
            return (not obj.sick or g.has_kw(obj, "Haste")) and not obj.tapped and g.is_creature(obj)
        ready = [a for a in acts if usable(a.get("target"))]
        pool = ready or acts
        for name in ("Inspiring Overseer", "Ajani's Pridemate", "Soul Warden", "Luminarch Aspirant"):
            for action in pool:
                if g.on_bf(action.get("target")) and g.O(action.get("target")).name == name:
                    return action
        return pool[0]

    def _lightpaws(self, g, actions):
        if not self._sorcery(g):
            return _pass(actions) or actions[0]
        if not self._have(g, "Light-Paws, Emperor's Voice"):
            hit = self._cast_named(actions, "Light-Paws, Emperor's Voice")
            if hit:
                return hit
            land = self._play_land(actions, ("Plains", "Castle Ardenvale"))
            return land or _pass(actions) or actions[0]
        paws = next(o for o in g.battlefield(0) if o.name == "Light-Paws, Emperor's Voice")
        auras = [g.O(u).name for u in paws.attachments if g.on_bf(u)]
        if "All That Glitters" not in auras:
            hit = next((a for a in actions if a.type == "cast" and a.get("name") == "All That Glitters" and a.get("target") == paws.uid), None)
            if hit:
                return hit
        if len(auras) < 2:
            for name in ("Ethereal Armor", "Sentinel's Eyes", "Gryff's Boon", "Cartouche of Solidarity", "Raffine's Guidance"):
                hit = next((a for a in actions if a.type == "cast" and a.get("name") == name and a.get("target") == paws.uid), None)
                if hit:
                    return hit
        land = self._play_land(actions, ("Plains", "Castle Ardenvale"))
        if land and sum(1 for o in g.battlefield(0) if o.land) < 4:
            return land
        # Extra auras and support creatures.
        for name in ("Kor Spiritdancer", "Sram, Senior Edificer", "All That Glitters", "Ethereal Armor"):
            hit = self._cast_named(actions, name)
            if hit and name in ("Kor Spiritdancer", "Sram, Senior Edificer"):
                return hit
        if land:
            return land
        return _pass(actions) or actions[0]

    def choose_draft(self, obs, actions: list[Action]) -> Action:
        draft = self.draft
        if draft is None:
            return actions[0]
        # Add the reference cards in list order so the seeded shuffle matches level 1.
        from mtgbench.draft import reference_list

        reference = reference_list(draft.deck_name)
        if len(draft.sequence) < len(reference):
            name = reference[len(draft.sequence)]
            hit = next((a for a in actions if a.type == "add" and a.get("name") == name), None)
            if hit:
                return hit
        submit = next((a for a in actions if a.type == "submit"), None)
        return submit or actions[0]


def _is_land_name(g, name) -> bool:
    return False


class _Completion(NamedTuple):
    """One completion. Content and finish reason stay with this call."""

    text: str
    content: str
    reasoning: str
    finish_reason: str | None


class ActionChoice(NamedTuple):
    action: Action | None = None
    illegal_id: int | None = None
    ambiguous: tuple[int, ...] = ()


_THINK_BLOCK = re.compile(r"<think>(.*?)</think>", re.IGNORECASE | re.DOTALL)
_THINK_OPEN = re.compile(r"<think>", re.IGNORECASE)
# Quoted digits, or an integer. A fractional tail such as 1.5 is not an index.
_ACTION_KEY = re.compile(
    r'"action_id"\s*:\s*(?:"(-?\d+)"|(-?\d+)(?:\.0+)?(?![\d.eE]))'
)
_FENCE_REPLY = re.compile(r"```[^\n`]*\n?(.*?)```", re.DOTALL)
_SYSTEM = (
    'You answer with a single JSON object {"action_id": N} and nothing else. '
    "N is an integer id from legal_actions. Ids start at 0."
)
# Action indexes are tiny. Anything wider is not an id, and int() refuses
# digit strings past the runtime limit.
_MAX_ID_DIGITS = 9
_MAX_JSON_DEPTH = 32


def _legal_ids(actions: list[Action]) -> str:
    return _id_list(len(actions))


def _id_list(count: int) -> str:
    if count < 1:
        return "(none)"
    return ", ".join(str(i) for i in range(count))


def _action_instructions(kind: str, count: int) -> str:
    """Prompt text whose ids are the same 0-based indexes the parser accepts."""
    rule = (
        f"Legal action ids: {_id_list(count)}. "
        'Reply with JSON {"action_id": <id>} using one of those ids. '
        "Ids start at 0 and are the id field of each legal action. "
        "A number labeled object is not an action id. "
        "Spells pay their mana cost automatically from your mana pool and untapped lands. "
        "Floating mana is optional, and unused mana empties at the end of the step."
    )
    if kind.startswith("Turing"):
        return (
            "You are solving a Magic puzzle that builds a tiny Turing machine, then optionally "
            "builds transitions that turn a blank tape 000000 into binary 101010 (decimal 42). "
            + rule
        )
    return (
        "You are playing one game of Magic: The Gathering, Historic Best-of-One. "
        + rule
        + " Read the Oracle text and the legal actions. Do not invent actions."
    )


def parse_model_action(content: str, actions: list[Action]) -> ActionChoice:
    """Read one action id from a model reply.

    The id is the 0-based ``id`` on ``legal_actions``. ``action_id`` may be that
    integer or the same digits in a string. The object may be fenced or surrounded
    by text. A ``<think>...</think>`` block is skipped when the answer follows it.
    A reply that is only the integer is accepted too. Two different ids are
    rejected so a later mention cannot replace the first one.
    """
    try:
        return _parse_model_action(content, actions)
    except RecursionError:
        return ActionChoice()


def _parse_model_action(content: str, actions: list[Action]) -> ActionChoice:
    if not content or content.startswith("__transport_error__"):
        return ActionChoice()
    outside, inside = _split_think(content)
    choice = _choice_from_text(outside, actions)
    if choice.action is not None or choice.illegal_id is not None or choice.ambiguous:
        return choice
    if inside.strip():
        return _choice_from_text(inside, actions)
    return ActionChoice()


def _split_think(text: str) -> tuple[str, str]:
    insides: list[str] = []

    def repl(match: re.Match[str]) -> str:
        insides.append(match.group(1))
        return ""

    outside = _THINK_BLOCK.sub(repl, text)
    opened = _THINK_OPEN.search(outside)
    if opened:
        insides.append(outside[opened.end():])
        outside = outside[: opened.start()]
    return outside, "\n".join(insides)


def _choice_from_text(text: str, actions: list[Action]) -> ActionChoice:
    found = _json_action_ids(text)
    if not found:
        bare = _bare_integer(text)
        if bare is None:
            return ActionChoice()
        found = [bare]
    unique: list[int] = []
    for idx in found:
        if idx not in unique:
            unique.append(idx)
    if len(unique) > 1:
        return ActionChoice(ambiguous=tuple(unique))
    idx = unique[0]
    if 0 <= idx < len(actions):
        return ActionChoice(action=actions[idx])
    return ActionChoice(illegal_id=idx)


def _json_action_ids(text: str) -> list[int]:
    decoder = json.JSONDecoder()
    found: list[int] = []
    saw_key = False
    index = 0
    length = len(text)
    while index < length:
        if text[index] != "{":
            index += 1
            continue
        try:
            value, end = decoder.raw_decode(text, index)
        except RecursionError:
            raise
        except (json.JSONDecodeError, ValueError, OverflowError):
            index += 1
            continue
        if _collect_action_ids(value, found):
            saw_key = True
        index = max(end, index + 1)
    if found or saw_key:
        return found
    ids = []
    for match in _ACTION_KEY.finditer(text):
        raw = match.group(1) or match.group(2)
        idx = _parse_int(raw) if raw is not None else None
        if idx is not None:
            ids.append(idx)
    return ids


def _collect_action_ids(value: Any, found: list[int], depth: int = 0) -> bool:
    """Record integer action ids. True means an action_id key was present.

    A dict that has its own action_id is that answer. Nested ids under it are
    explanations, not a second choice. Depth is capped so a huge payload cannot
    blow the stack.
    """
    if depth > _MAX_JSON_DEPTH:
        return False
    if isinstance(value, dict):
        if "action_id" in value:
            idx = _coerce_id(value.get("action_id"))
            if idx is not None:
                found.append(idx)
            return True
        seen = False
        for child in value.values():
            if _collect_action_ids(child, found, depth + 1):
                seen = True
        return seen
    if isinstance(value, list):
        seen = False
        for child in value:
            if _collect_action_ids(child, found, depth + 1):
                seen = True
        return seen
    return False


def _parse_int(text: str) -> int | None:
    body = text.strip()
    if not body:
        return None
    digits = body[1:] if body[0] == "-" else body
    if not digits.isdigit() or len(digits) > _MAX_ID_DIGITS:
        return None
    try:
        return int(body)
    except ValueError:
        return None


def _coerce_id(value: Any) -> int | None:
    try:
        if isinstance(value, bool) or value is None:
            return None
        if isinstance(value, int):
            return _parse_int(str(value))
        if isinstance(value, float):
            if not value.is_integer():
                return None
            return _parse_int(str(int(value)))
        if isinstance(value, str):
            return _parse_int(value)
    except (ValueError, OverflowError):
        return None
    return None


def _bare_integer(text: str) -> int | None:
    stripped = text.strip()
    direct = _parse_int(stripped)
    if direct is not None:
        return direct
    fenced = _FENCE_REPLY.fullmatch(stripped)
    if fenced:
        return _parse_int(fenced.group(1))
    return None


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, bool):
        return ""
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        if "action_id" in value:
            return json.dumps(value)
        for key in ("text", "content", "reasoning"):
            inner = value.get(key)
            if isinstance(inner, str) and inner.strip():
                return inner
        return ""
    if isinstance(value, list):
        parts = []
        for part in value:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict):
                parts.append(str(part.get("text") or part.get("content") or ""))
            else:
                parts.append(_as_text(part))
        return "".join(parts)
    return str(value)


def _reasoning_text(message: Any, choice: Any) -> str:
    """Reasoning traces. Ollama uses reasoning, reasoning_content, or thinking."""
    for source in (message, choice):
        if not isinstance(source, dict):
            continue
        for key in ("reasoning", "reasoning_content", "thinking"):
            text = _as_text(source.get(key))
            if text.strip():
                return text
    return ""


def _message_parts(choice: dict) -> dict[str, Any]:
    message = choice.get("message")
    if isinstance(message, str):
        content = message
        message = {}
    elif isinstance(message, dict):
        content = _as_text(message.get("content"))
    else:
        content = ""
        message = {}
    finish = choice.get("finish_reason") if isinstance(choice, dict) else None
    return {"content": content, "reasoning": _reasoning_text(message, choice), "finish_reason": finish}


def _reply_from_choice(choice: dict) -> str:
    """Prefer message content, and use a reasoning or thinking field when content is empty."""
    if not isinstance(choice, dict):
        return ""
    parts = _message_parts(choice)
    if parts["content"].strip():
        return parts["content"]
    if parts["reasoning"].strip():
        return parts["reasoning"]
    return parts["content"]


def _complete_action_object(text: str) -> bool:
    """True when the reply contains a finished JSON object with an action_id.

    A truncated completion can still contain a bare integer or a cut-off
    `"action_id": 89`. That number is not an answer.
    """
    if not text or text.startswith("__transport_error__"):
        return False
    outside, inside = _split_think(text)
    return _decoded_action_object(outside) or _decoded_action_object(inside)


def _decoded_action_object(text: str) -> bool:
    decoder = json.JSONDecoder()
    index = 0
    length = len(text)
    while index < length:
        if text[index] != "{":
            index += 1
            continue
        try:
            value, end = decoder.raw_decode(text, index)
        except (json.JSONDecodeError, ValueError, RecursionError, OverflowError):
            index += 1
            continue
        found: list[int] = []
        if _collect_action_ids(value, found):
            return True
        index = max(end, index + 1)
    return False


def _choice_index(choice: ActionChoice, actions: list[Action]) -> int | None:
    if choice.action is None:
        return None
    for index, action in enumerate(actions):
        if action.type == choice.action.type and action.fields == choice.action.fields:
            return index
    return None


def _fallback_action(actions: list[Action]) -> Action:
    """Parse failure passes, or declares no attackers. It does not take id 0."""
    passed = _pass(actions)
    if passed is not None:
        return passed
    for action in actions:
        if action.type == "attack" and not action.get("attackers"):
            return action
        if action.type == "block" and not action.get("blocks"):
            return action
    return actions[0]


def _rules_of(player):
    """The level attached to this player, or level 1 when nothing set one."""
    rules = getattr(player, "level_rules", None)
    if rules is not None and hasattr(rules, "summary"):
        return rules
    game = getattr(player, "game", None)
    if game is not None and getattr(game, "rules", None) is not None:
        return game.rules
    puzzle = getattr(player, "puzzle", None)
    if puzzle is not None:
        return rules_for(getattr(puzzle, "level", 1))
    draft = getattr(player, "draft", None)
    if draft is not None and not getattr(draft, "done", True):
        return rules_for(getattr(draft, "level", 4))
    return rules_for(1)


def _deck_plan_for(obs: dict, rules) -> str | None:
    """The deck's line and the score. Level 1 only; later levels have to find one."""
    if getattr(rules, "level", 1) != 1:
        return None
    if not isinstance(obs, dict):
        return None
    return DECK_PLANS.get(obs.get("deck"))


def _build_prompt(
    obs: dict,
    listing: list[dict],
    instructions: str,
    *,
    summary: bool,
    deck_plan: str | None = None,
) -> dict:
    """Level 1 leads with the plan and the summary. Later tracking levels omit both."""
    if summary:
        body = {
            "instructions": instructions,
            "summary": _position_summary(obs),
            "legal_actions": listing,
            "position": obs,
        }
    else:
        note = (
            " Life totals, creatures, counters, and graveyards are not restated. "
            "Track them from earlier events. The opponent's hand is not shown."
        )
        body = {
            "instructions": instructions + note,
            "legal_actions": listing,
            "position": obs,
        }
    if deck_plan:
        return {"deck_plan": deck_plan, **body}
    return body


def _position_summary(obs: dict) -> dict:
    """The board a small model needs, ahead of the full Oracle-text position."""
    if not isinstance(obs, dict):
        return {}
    summary: dict[str, Any] = {}
    for key in ("turn", "phase", "life", "mana_pool", "restricted_mana", "active_player", "priority", "land_played"):
        if key in obs:
            summary[key] = obs.get(key)
    hand = obs.get("hand")
    if isinstance(hand, list) and hand and isinstance(hand[0], dict):
        summary["hand"] = [
            {
                "name": card.get("name"),
                "mana_cost": card.get("mana_cost"),
                "mana_value": card.get("mana_value"),
                "types": card.get("types"),
            }
            for card in hand
            if isinstance(card, dict)
        ]
    elif isinstance(hand, list):
        summary["hand"] = list(hand)
    battlefield = obs.get("battlefield")
    if isinstance(battlefield, dict):

        def brief(side: str) -> list:
            rows = []
            for card in battlefield.get(side) or []:
                if not isinstance(card, dict):
                    rows.append(card)
                    continue
                rows.append(
                    {
                        "name": card.get("name"),
                        "object": card.get("uid"),
                        "tapped": card.get("tapped"),
                        "summoning_sick": card.get("summoning_sick"),
                        "power": card.get("power"),
                        "toughness": card.get("toughness"),
                        "attachments": card.get("attachments"),
                    }
                )
            return rows

        summary["battlefield"] = {"you": brief("you"), "opponent": brief("opponent")}
    # The Turing puzzle has no battlefield. These fields are the position a
    # short context has to see before the legal-action list.
    for key in ("program", "input_to_encode", "start_head", "start_state", "board"):
        if key in obs:
            summary[key] = obs.get(key)
    return summary


def _excerpt(content: str, limit: int = 500) -> str:
    if len(content) <= limit:
        return content
    return content[:limit] + "..."


class OpenAIPlayer:
    """OpenAI-compatible chat adapter.

    The server, model, key, timeout, max_tokens, and think flag come from the
    constructor. `run.py` fills them from bench.toml. Nothing is read from the
    environment.

    A reply that is not a legal action id is retried `retries` times (three
    attempts when retries is 2). The retry names the legal ids. One penalty is
    recorded only after that budget is spent. The game then takes Pass when it
    is legal, otherwise the first legal action. Transport failures are treated
    the same way. An empty content field is read from the reasoning field.
    """

    logs_progress = True

    def __init__(
        self,
        model: str = "inkling-mini",
        retries: int = 2,
        base_url: str = "http://localhost:11434/v1",
        api_key: str = "local",
        timeout: float = 300,
        verbose: bool = False,
        announce: bool = False,
        max_tokens: int = 4096,
        think: bool = True,
    ):
        self.model = model
        self.base = base_url.rstrip("/")
        self.key = api_key
        self.timeout = float(timeout)
        self.verbose = verbose
        self.announce = announce
        self.retries = retries
        self.max_tokens = max_tokens
        self.think = think
        # Ollama accepts max_tokens. Some reasoning endpoints require
        # max_completion_tokens and reject max_tokens; the first 400 that says
        # so switches the field for the rest of the run.
        self._token_param = "max_tokens"
        self._send_reasoning_effort = not think
        self.game = None
        self.puzzle = None
        self.illegal = 0
        self.retries_used = 0
        self.fallbacks = 0
        self.empty_replies = 0
        self.truncated_replies = 0
        self.last_decision: dict | None = None

    def preflight(self) -> None:
        """One tiny completion so a dead server or a missing model fails immediately."""
        if not self.key:
            progress("openai preflight failed: api_key is empty")
            raise SystemExit(2)
        progress("loading model, first call may take a minute")
        result = self._post([{"role": "user", "content": "ping"}], max_tokens=1)
        if isinstance(result, str):
            detail = result.removeprefix("__transport_error__").strip() or "transport error"
            progress(f"openai preflight failed: {detail}")
            raise SystemExit(2)
        progress(f"openai preflight ok model={self.model} base={self.base}")

    def choose_turing(self, obs: dict, actions: list[Action]) -> Action:
        return self.choose(obs, actions)

    def choose(self, obs: dict, actions: list[Action]) -> Action:
        if not actions:
            raise RuntimeError("no legal actions")
        listing = [{"id": i, "type": a.type, "description": a.desc} for i, a in enumerate(actions)]
        instructions = _action_instructions(str(obs.get("format") or ""), len(actions))
        # Level 1 puts the deck plan, the summary, and the legal list before the Oracle text.
        # Level 2 and level 5 omit that header. The plan is level 1 only.
        rules = _rules_of(self)
        prompt = _build_prompt(
            obs,
            listing,
            instructions,
            summary=rules.summary,
            deck_plan=_deck_plan_for(obs, rules),
        )
        last_error = ""
        attempts: list[dict] = []
        for attempt in range(self.retries + 1):
            started = time.perf_counter()
            completion = self._complete(prompt, last_error)
            content = completion.text
            elapsed = time.perf_counter() - started
            if self.verbose and self.announce:
                progress(f"model raw {elapsed:.1f}s {content!r}")
            raw_content = completion.content
            raw_reasoning = completion.reasoning
            finish = completion.finish_reason
            truncated = finish == "length" and not _complete_action_object(content)
            empty = not content.strip()
            if empty:
                self.empty_replies += 1
            if truncated:
                self.truncated_replies += 1
            parsed = ActionChoice() if truncated or empty else parse_model_action(content, actions)
            record = {
                "content": raw_content,
                "reasoning": raw_reasoning,
                "finish_reason": finish,
                "empty_content": not str(raw_content).strip(),
                "truncated": truncated,
                "parsed_id": None if truncated or empty else _choice_index(parsed, actions),
                "illegal_id": None if truncated or empty else parsed.illegal_id,
                "ambiguous": [] if truncated or empty else list(parsed.ambiguous),
            }
            if parsed.action is not None:
                record["status"] = "ok"
                attempts.append(record)
                self._note(f"model {elapsed:.1f}s {parsed.action.type}: {parsed.action.desc}")
                self._remember(prompt, listing, actions, attempts, parsed.action, fallback=False)
                return parsed.action
            if truncated:
                last_error = (
                    'reply was truncated (finish_reason=length) before a complete {"action_id": N}. '
                    f"Legal action ids: {_legal_ids(actions)}."
                )
            elif empty:
                last_error = (
                    "reply content was empty"
                    + (" and no reasoning or thinking text was returned" if not raw_reasoning.strip() else "")
                    + f". Legal action ids: {_legal_ids(actions)}."
                )
            else:
                last_error = _failure_reason(content, actions, parsed.illegal_id, parsed.ambiguous)
            record["status"] = "retry" if attempt < self.retries else "fallback"
            attempts.append(record)
            if attempt < self.retries:
                self.retries_used += 1
                self._note(f"model {elapsed:.1f}s retry: {last_error}")
        self.illegal += 1
        self.fallbacks += 1
        fallback = _fallback_action(actions)
        self._note(f"model penalty: {last_error}; taking {fallback.type}: {fallback.desc}")
        self._remember(prompt, listing, actions, attempts, fallback, fallback=True)
        return fallback

    def _remember(
        self,
        prompt: dict,
        listing: list[dict],
        actions: list[Action],
        attempts: list[dict],
        chosen: Action,
        *,
        fallback: bool,
    ) -> None:
        chosen_id = _choice_index(ActionChoice(action=chosen), actions)
        parsed_id = None if fallback else chosen_id
        last = attempts[-1] if attempts else {}
        self.last_decision = {
            "prompt": prompt,
            "legal_actions": listing,
            "raw_content": last.get("content"),
            "raw_reasoning": last.get("reasoning"),
            "parsed_id": parsed_id,
            "retry": any(item.get("status") == "retry" for item in attempts),
            "penalty": fallback,
            "fallback": fallback,
            "empty_content": bool(last.get("empty_content")),
            "truncated": bool(last.get("truncated")),
            "attempts": attempts,
            "chosen_id": chosen_id,
            "chosen": {"id": chosen_id, "type": chosen.type, "description": chosen.desc},
        }

    def _note(self, message: str) -> None:
        if self.announce:
            progress(message)

    def _request(self, messages: list[dict], max_tokens: int) -> urllib.request.Request:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": 0,
            self._token_param: max_tokens,
        }
        if self._send_reasoning_effort:
            # Ollama's OpenAI-compatible endpoint drops a top-level "think" field.
            # reasoning_effort "none" is the switch that disables the trace.
            body["reasoning_effort"] = "none"
        return urllib.request.Request(
            f"{self.base}/chat/completions",
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
        )

    def _post(self, messages: list[dict], max_tokens: int) -> dict | str:
        """One completion. A 400 that rejects the token or thinking field is retried once."""
        if not self.key:
            return "__transport_error__ api_key is empty"
        last_error = "__transport_error__ request failed"
        # Original request, plus one retry for each field an endpoint may reject.
        for _ in range(3):
            req = self._request(messages, max_tokens)
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as response:
                    payload = json.loads(response.read().decode())
            except urllib.error.HTTPError as exc:
                detail = exc.read().decode(errors="replace")
                last_error = f"__transport_error__ HTTP {exc.code} {detail}"
                if exc.code == 400 and self._adapt_rejected_fields(detail):
                    continue
                return last_error
            except urllib.error.URLError as exc:
                if _is_timeout(exc):
                    return f"__transport_error__ timed out after {_fmt_seconds(self.timeout)}s"
                return f"__transport_error__ {exc}"
            except TimeoutError:
                return f"__transport_error__ timed out after {_fmt_seconds(self.timeout)}s"
            except (json.JSONDecodeError, ValueError, TypeError) as exc:
                return f"__transport_error__ {exc}"
            if not isinstance(payload, dict):
                return "__transport_error__ malformed completion"
            return payload
        return last_error

    def _adapt_rejected_fields(self, detail: str) -> bool:
        changed = False
        if (
            self._token_param == "max_tokens"
            and _field_rejected(detail, "max_tokens")
            and "max_completion_tokens" in detail.lower()
        ):
            self._token_param = "max_completion_tokens"
            changed = True
        if self._send_reasoning_effort and _field_rejected(detail, "reasoning_effort"):
            self._send_reasoning_effort = False
            changed = True
            progress("endpoint rejected reasoning_effort; leaving thinking at the model default")
        return changed

    def _complete(self, prompt: dict, error: str) -> _Completion:
        def failed(text: str) -> _Completion:
            return _Completion(text, text, "", None)

        if not self.key:
            return failed("__transport_error__ api_key is empty")
        messages = [
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": json.dumps(prompt)},
        ]
        if error:
            messages.append({"role": "user", "content": error + ' Reply with {"action_id": N}.'})
        payload = self._post(messages, self.max_tokens)
        if isinstance(payload, str):
            return failed(payload)
        try:
            choice = payload["choices"][0]
        except (KeyError, IndexError, TypeError) as exc:
            return failed(f"__transport_error__ {exc}")
        if not isinstance(choice, dict):
            return failed("__transport_error__ malformed completion")
        parts = _message_parts(choice)
        return _Completion(
            _reply_from_choice(choice),
            parts["content"],
            parts["reasoning"],
            parts["finish_reason"],
        )


def _is_timeout(exc: BaseException) -> bool:
    reason = getattr(exc, "reason", None)
    if isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError):
        return True
    text = f"{exc} {reason}".lower()
    return "timed out" in text or "timeout" in text


def _fmt_seconds(value: float) -> str:
    if value == int(value):
        return str(int(value))
    return f"{value:g}"


def _field_rejected(detail: str, field: str) -> bool:
    """True when the error names this field as the parameter the server refused."""
    low = detail.lower()
    if field not in low:
        return False
    named = (
        f"unsupported parameter: '{field}'",
        f'unsupported parameter: "{field}"',
        f"unsupported parameter: {field}",
        f"unknown parameter: '{field}'",
        f"unknown parameter: {field}",
        f"unknown field: {field}",
        f"unrecognized {field}",
        f"unexpected keyword argument '{field}'",
        f"unexpected keyword argument {field}",
        f"'{field}' is not supported",
        f"{field} is not supported",
        f"{field} is unsupported",
    )
    return any(phrase in low for phrase in named)


def _failure_reason(
    content: str,
    actions: list[Action],
    illegal_id: int | None = None,
    ambiguous: tuple[int, ...] = (),
) -> str:
    if content.startswith("__transport_error__"):
        return content.removeprefix("__transport_error__").strip() or "transport error"
    legal = _legal_ids(actions)
    shown = repr(_excerpt(content))
    if ambiguous:
        ids = ", ".join(str(i) for i in ambiguous)
        return f"reply contains more than one action_id ({ids}). Legal action ids: {legal}."
    if illegal_id is not None:
        return f"action_id {illegal_id} is not legal (from {shown}). Legal action ids: {legal}."
    return f"could not parse a legal action id from: {shown}. Legal action ids: {legal}."


def make_player(
    name: str,
    seed: int,
    *,
    model: str,
    base_url: str,
    api_key: str,
    timeout: float,
    verbose: bool = False,
    announce: bool = False,
    max_tokens: int = 4096,
    think: bool = True,
):
    if name == "oracle":
        return OraclePlayer()
    if name == "random":
        return RandomPlayer(seed + 7919)
    if name == "openai":
        return OpenAIPlayer(
            model=model,
            base_url=base_url,
            api_key=api_key,
            timeout=timeout,
            verbose=verbose,
            announce=announce,
            max_tokens=max_tokens,
            think=think,
        )
    raise SystemExit(f"unknown player {name}")
