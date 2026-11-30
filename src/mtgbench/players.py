"""Scripted oracle, random legal baseline, red-deck bot, and an OpenAI-compatible adapter."""

from __future__ import annotations

import json
import os
import random
import re
import time
import urllib.error
import urllib.request
from typing import Any

from mtgbench.actions import Action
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


class OraclePlayer:
    """Knows each deck's required line and pilots it from the public game state."""

    def __init__(self):
        self.game = None

    def choose(self, obs: dict, actions: list[Action]) -> Action:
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
        if self._have(g, "Wildwood Scourge") and not any(o.name == "Ochre Jelly" and not o.token for o in g.battlefield(0)):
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


def _is_land_name(g, name) -> bool:
    return False


class OpenAIPlayer:
    """OpenAI-compatible chat adapter.

    Environment (constructor arguments win when passed):
    - OPENAI_BASE_URL (default https://api.openai.com/v1)
    - OPENAI_API_KEY
    - OPENAI_MODEL (default gpt-4o-mini)
    - OPENAI_TIMEOUT (seconds, default 300)

    A reply that is not a legal action id is retried `retries` times (three
    attempts when retries is 2). One penalty is recorded only after that
    budget is spent. The game then takes Pass when it is legal, otherwise
    the first legal action. Transport failures are treated the same way.
    """

    logs_progress = True

    def __init__(
        self,
        model: str | None = None,
        retries: int = 2,
        base_url: str | None = None,
        api_key: str | None = None,
        timeout: float | None = None,
        verbose: bool = False,
        announce: bool = False,
    ):
        self.model = model or os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        self.base = (base_url or os.environ.get("OPENAI_BASE_URL", "https://api.openai.com/v1")).rstrip("/")
        self.key = os.environ.get("OPENAI_API_KEY", "") if api_key is None else api_key
        self.timeout = _timeout_seconds(timeout)
        self.verbose = verbose
        self.announce = announce
        self.retries = retries
        self.game = None
        self.puzzle = None
        self.illegal = 0

    def preflight(self) -> None:
        """One tiny completion so a dead server or a missing model fails immediately."""
        if not self.key:
            progress("openai preflight failed: OPENAI_API_KEY is not set")
            raise SystemExit(2)
        progress("loading model, first call may take a minute")
        body = json.dumps(
            {
                "model": self.model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 1,
                "temperature": 0,
            }
        ).encode()
        req = urllib.request.Request(
            f"{self.base}/chat/completions",
            data=body,
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                response.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            progress(f"openai preflight failed: HTTP {exc.code} {detail}")
            raise SystemExit(2) from exc
        except urllib.error.URLError as exc:
            if _is_timeout(exc):
                progress(f"openai preflight failed: timed out after {_fmt_seconds(self.timeout)}s")
            else:
                progress(f"openai preflight failed: {exc}")
            raise SystemExit(2) from exc
        except TimeoutError as exc:
            progress(f"openai preflight failed: timed out after {_fmt_seconds(self.timeout)}s")
            raise SystemExit(2) from exc
        progress(f"openai preflight ok model={self.model} base={self.base}")

    def choose_turing(self, obs: dict, actions: list[Action]) -> Action:
        return self.choose(obs, actions)

    def choose(self, obs: dict, actions: list[Action]) -> Action:
        if not actions:
            raise RuntimeError("no legal actions")
        listing = [{"id": i, "type": a.type, "description": a.desc} for i, a in enumerate(actions)]
        kind = str(obs.get("format") or "")
        if kind.startswith("Turing"):
            instructions = (
                "You are solving a Magic puzzle that builds a tiny Turing machine, then optionally "
                "builds transitions that turn a blank tape 000000 into binary 101010 (decimal 42). "
                "Reply with JSON {\"action_id\": <int>} choosing one legal action."
            )
        else:
            instructions = (
                "You are playing one game of Magic: The Gathering, Historic Best-of-One. "
                "Reply with JSON {\"action_id\": <int>} choosing one legal action. "
                "Read the Oracle text and the legal actions. Do not invent actions."
            )
        prompt = {"instructions": instructions, "position": obs, "legal_actions": listing}
        last_error = ""
        for attempt in range(self.retries + 1):
            started = time.perf_counter()
            content = self._complete(prompt, last_error)
            elapsed = time.perf_counter() - started
            if self.verbose and self.announce:
                progress(f"model raw {elapsed:.1f}s {content!r}")
            action = self._parse(content, actions)
            if action is not None:
                self._note(f"model {elapsed:.1f}s {action.type}: {action.desc}")
                return action
            last_error = _failure_reason(content)
            if attempt < self.retries:
                self._note(f"model {elapsed:.1f}s retry: {last_error}")
        self.illegal += 1
        fallback = _pass(actions) or actions[0]
        self._note(f"model penalty: {last_error}; taking {fallback.type}: {fallback.desc}")
        return fallback

    def _note(self, message: str) -> None:
        if self.announce:
            progress(message)

    def _complete(self, prompt: dict, error: str) -> str:
        if not self.key:
            return "__transport_error__ OPENAI_API_KEY is not set"
        messages = [
            {"role": "system", "content": "You answer with a single JSON object and nothing else."},
            {"role": "user", "content": json.dumps(prompt)},
        ]
        if error:
            messages.append({"role": "user", "content": error + ' Reply with {"action_id": N}.'})
        body = json.dumps({"model": self.model, "messages": messages, "temperature": 0}).encode()
        req = urllib.request.Request(
            f"{self.base}/chat/completions",
            data=body,
            headers={"Authorization": f"Bearer {self.key}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                payload = json.loads(response.read().decode())
            message = payload["choices"][0]["message"]
            content = message.get("content")
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(errors="replace")
            return f"__transport_error__ HTTP {exc.code} {detail}"
        except urllib.error.URLError as exc:
            if _is_timeout(exc):
                return f"__transport_error__ timed out after {_fmt_seconds(self.timeout)}s"
            return f"__transport_error__ {exc}"
        except TimeoutError:
            return f"__transport_error__ timed out after {_fmt_seconds(self.timeout)}s"
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, ValueError) as exc:
            return f"__transport_error__ {exc}"
        if isinstance(content, list):
            parts = []
            for part in content:
                if isinstance(part, str):
                    parts.append(part)
                elif isinstance(part, dict):
                    parts.append(str(part.get("text") or ""))
            return "".join(parts)
        return "" if content is None else str(content)

    def _parse(self, content: str, actions: list[Action]) -> Action | None:
        if not content or content.startswith("__transport_error__"):
            return None
        match = re.search(r"\{[^{}]*\}", content)
        if match:
            try:
                data = json.loads(match.group(0))
                if "action_id" in data and data.get("action_id") is not None:
                    idx = int(data.get("action_id"))
                    if 0 <= idx < len(actions):
                        return actions[idx]
                    return None
            except (ValueError, TypeError, json.JSONDecodeError):
                pass
        stripped = content.strip()
        if re.fullmatch(r"\d+", stripped):
            idx = int(stripped)
            if 0 <= idx < len(actions):
                return actions[idx]
        return None


def _timeout_seconds(explicit: float | None) -> float:
    if explicit is not None:
        return explicit
    raw = os.environ.get("OPENAI_TIMEOUT", "300")
    try:
        value = float(raw)
    except ValueError:
        return 300.0
    if value <= 0:
        return 300.0
    return value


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


def _failure_reason(content: str) -> str:
    if content.startswith("__transport_error__"):
        return content.removeprefix("__transport_error__").strip() or "transport error"
    return f"could not parse a legal action id from: {content!r}"


def make_player(name: str, seed: int, model: str | None = None, verbose: bool = False):
    if name == "oracle":
        return OraclePlayer()
    if name == "random":
        return RandomPlayer(seed + 7919)
    if name == "openai":
        return OpenAIPlayer(model=model, verbose=verbose, announce=True)
    raise SystemExit(f"unknown player {name}")
