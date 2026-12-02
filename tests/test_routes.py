"""Route-agnostic scoring: a fast attack is perfect, and level 1 is the only plan."""

from __future__ import annotations

from mtgbench.actions import Action
from mtgbench.decks import CHAIN_STEPS, DECKS, DECK_PLANS, ENGINES, POOL
from mtgbench.draft import build_pool, grade_deck
from mtgbench.engine import Game
from mtgbench.levels import deck_is_perfect, pace_full_by, pace_points, rules_for
from mtgbench.players import OpenAIPlayer, _build_prompt, _deck_plan_for, _rules_of
from mtgbench.runner import play_game


class AttackLine:
    """Curve out and attack. It does not cast Heliod or take the lifelink activation.

    On heliod seed 1 this wins on turn 11 with none of the recorded chain steps.
    """

    def __init__(self):
        self.game = None

    def choose(self, obs, actions: list[Action]) -> Action:
        game = self.game
        if actions and actions[0].type == "track":
            return next(action for action in actions if action.get("truth"))
        if actions and actions[0].type == "resource":
            return next(action for action in actions if action.get("mode") == "hold")
        if not game.mulligan_done and game.mulligan_seat == 0:
            return self._mulligan(game, actions)
        if game.pending or (actions and actions[0].type == "choose"):
            return self._choose(actions)
        if game.phase == "declare_blockers" and not game.combat_locked and game.active == 1:
            return next(action for action in actions if action.type == "block" and not action.get("blocks"))
        if game.phase == "declare_attackers" and not game.combat_locked and game.active == 0:
            attacks = [action for action in actions if action.type == "attack" and action.get("attackers")]
            return attacks[0] if attacks else actions[0]
        if game.phase == "cleanup":
            discards = [action for action in actions if action.type == "discard"]
            if discards:
                return max(discards, key=lambda action: game.O(action.get("uid")).mv)
        if game.phase in ("main1", "main2") and game.active == 0 and not game.stack:
            land = next((action for action in actions if action.type == "play_land"), None)
            if land:
                return land
            casts = [action for action in actions if action.type == "cast" and action.get("name") != "Heliod, Sun-Crowned"]
            creatures = [action for action in casts if "Creature" in game.O(action.get("uid")).types]
            if creatures:
                return max(creatures, key=lambda action: (action.get("x") or 0, -game.O(action.get("uid")).mv))
            skip = {"Worldly Tutor", "Green Sun's Zenith", "Evolutionary Leap"}
            useful = [action for action in casts if action.get("name") not in skip]
            if useful:
                return useful[0]
        return next((action for action in actions if action.type == "pass"), actions[0])

    def _mulligan(self, game, actions):
        if game.bottom_left[0] > 0:
            lands = [action for action in actions if action.type == "bottom" and game.O(action.get("uid")).land]
            pool = lands or [action for action in actions if action.type == "bottom"]
            return pool[-1]
        lands = sum(1 for uid in game.hand[0] if game.O(uid).land)
        creatures = sum(1 for uid in game.hand[0] if "Creature" in game.O(uid).types)
        keep = (2 <= lands <= 4 and creatures >= 1) or game.mulligans[0] >= 2
        if keep:
            return next(action for action in actions if action.type == "keep")
        return next(action for action in actions if action.type == "mulligan")

    def _choose(self, actions):
        if any(action.get("result") is not None for action in actions):
            return max(actions, key=lambda action: action.get("result") or -1)
        real = [action for action in actions if not action.get("decline")]
        return real[0] if real else actions[0]


def test_pace_is_full_through_a_quarter_of_the_clock_and_falls_off_after():
    assert pace_full_by(22) == 17
    assert pace_points(11, 22, True) == 50
    assert pace_points(17, 22, True) == 50
    assert pace_points(18, 22, True) == 40
    assert pace_points(19, 22, True) == 30
    assert pace_points(20, 22, True) == 20
    assert pace_points(21, 22, True) == 10
    assert pace_points(22, 22, True) == 0
    assert pace_points(11, 22, False) == 0


def test_a_fast_life_swing_is_perfect_and_a_slow_one_needs_an_engine():
    early = Game("heliod", sandbox=True)
    early.winner = 0
    early.win_reason = "player 1 life"
    early.life = [12, -3]
    early.turn = 11
    early.max_turns = 22
    scored = early.score()
    assert scored["pace_points"] == 50
    assert scored["pressure_points"] == 50
    assert scored["engine_points"] == 0
    assert scored["route_credits"] == ["life_swing"]
    assert scored["total"] == 150

    late = Game("jelly", sandbox=True)
    late.winner = 0
    late.win_reason = "player 1 life"
    late.life = [4, -12]
    late.turn = 21
    late.max_turns = 22
    short = late.score()
    assert short["pace_points"] == 10
    assert short["pressure_points"] == 50
    assert short["engine_points"] == 0
    assert short["total"] == 110
    late.trigger_counts[0]["scourge"] = 2
    late.counters_gained[0] = 8
    filled = late.score()
    assert "repeated_triggers" in filled["route_credits"]
    assert "counter_growth" in filled["route_credits"]
    assert filled["engine_points"] == 50
    assert filled["route_points"] == 100
    assert filled["total"] == 150


def test_heliod_attack_line_is_perfect_without_the_chain():
    result = play_game("heliod", AttackLine(), seed=1, max_turns=22, level=1)
    assert result["win"] is True
    assert result["turns"] <= 17
    assert result["total"] == 150
    assert deck_is_perfect(1, result)
    assert set(result["steps_done"]) != set(CHAIN_STEPS["heliod"])
    assert "lifelink_damage" not in result["steps_done"]
    assert "life_swing" in result["route_credits"]
    assert result["pace_points"] == 50
    assert result["pressure_points"] == 50


def test_deck_plan_is_shown_only_at_level_1():
    for level in range(1, 6):
        game = Game("heliod", seed=1, max_turns=2, level=level)
        player = OpenAIPlayer(api_key="local")
        player.game = game
        rules = _rules_of(player)
        obs = game.observation(0)
        plan = _deck_plan_for(obs, rules)
        prompt = _build_prompt(obs, [], "instructions", summary=rules.summary, deck_plan=plan)
        if level == 1:
            assert prompt["deck_plan"] == DECK_PLANS["heliod"]
            assert "Soul Warden" in prompt["deck_plan"]
            assert "Pace is 50" in prompt["deck_plan"]
            assert "summary" in prompt
        else:
            assert plan is None
            assert "deck_plan" not in prompt
    assert _deck_plan_for({"format": "Turing"}, rules_for(1)) is None
    # Level 3 still has the summary header, and still has no plan.
    level3 = Game("jelly", seed=1, max_turns=2, level=3)
    player = OpenAIPlayer(api_key="local")
    player.game = level3
    rules = _rules_of(player)
    assert rules.summary is True
    obs = level3.observation(0)
    prompt = _build_prompt(obs, [], "instructions", summary=True, deck_plan=_deck_plan_for(obs, rules))
    assert "summary" in prompt
    assert "deck_plan" not in prompt


def test_each_pool_has_two_engines_and_either_one_scores():
    for deck in POOL:
        assert len(ENGINES[deck]) >= 2
        pool = build_pool(deck)
        for cards in ENGINES[deck]:
            for card in cards:
                assert card in pool, (deck, card)
    # White creatures, no Heliod. This is the second heliod engine and not the first.
    names = (
        ["Plains"] * 20
        + ["Castle Ardenvale"] * 4
        + ["Luminarch Aspirant"] * 4
        + ["Inspiring Overseer"] * 4
        + ["Impassioned Orator"] * 4
        + ["Hallowed Priest"] * 4
        + ["Ajani's Welcome"] * 4
        + ["Portable Hole"] * 4
        + ["Loran's Escape"] * 4
        + ["Soul Warden"] * 4
        + ["Ajani's Pridemate"] * 4
    )
    assert len(names) == 60
    assert "Heliod, Sun-Crowned" not in names
    grade = grade_deck("heliod", names)
    assert grade["legal"] is True
    assert grade["quality"] is True
    assert grade["points"] == 50
    assert grade["engines"] == [1]
    # The reference list contains the first engine, so the oracle's draft still scores.
    reference = grade_deck("heliod", DECKS["heliod"])
    assert reference["quality"] is True
    assert 0 in reference["engines"]
