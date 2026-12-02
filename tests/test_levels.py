"""Difficulty levels: perfect-score gating, and baselines that fall short of it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import run
from mtgbench.decks import POOL, REFERENCE_SEEDS
from mtgbench.draft import play_draft, reference_list
from mtgbench.engine import Game
from mtgbench.levels import deck_is_perfect, deck_perfect, turing_is_perfect, turing_perfect
from mtgbench.players import (
    ActiveBot,
    GreedyPlayer,
    OpenAIPlayer,
    OraclePlayer,
    RandomPlayer,
    ScriptedBot,
    _build_prompt,
    _rules_of,
)
from mtgbench.runner import play_game, play_match
from mtgbench.turing import TuringOracle, TuringRandom, play_turing


def _deck(level: int, kind: str, deck: str, seed: int) -> dict:
    if kind == "oracle":
        player = OraclePlayer()
    elif kind == "random":
        player = RandomPlayer(seed + 7919)
    else:
        player = GreedyPlayer()
    if level >= 4:
        return play_match(deck, player, seed=seed, max_turns=22, level=level)
    return play_game(deck, player, seed=seed, max_turns=22, level=level)


def _turing(level: int, kind: str) -> dict:
    if kind == "oracle":
        agent = TuringOracle()
    elif kind == "random":
        agent = TuringRandom(1)
    else:
        agent = GreedyPlayer()
    return play_turing(agent, seed=1, level=level)


@pytest.fixture(scope="module")
def matrix():
    """Oracle, random, and greedy at every level. One run feeds the score checks."""
    scores = {}
    for level in range(1, 6):
        scores[level] = {}
        for kind in ("oracle", "random", "greedy"):
            scores[level][kind] = {
                deck: _deck(level, kind, deck, seed)["total"] for deck, seed in REFERENCE_SEEDS.items()
            }
            scores[level][kind]["turing"] = _turing(level, kind)["total"]
    return scores


def test_level1_matches_the_current_scores(matrix):
    assert matrix[1]["oracle"] == {
        "jelly": 150,
        "heliod": 150,
        "lightpaws": 150,
        "eldrazi": 150,
        "turing": 147,
    }
    # Seed 1, the chooser offset used by `player = "random"`.
    decks = sum(_deck(1, "random", deck, 1)["total"] for deck in POOL)
    turing = _turing(1, "random")["total"]
    assert decks == 0
    assert turing == 35
    assert decks + turing == 35
    assert matrix[1]["random"]["turing"] == 35


def test_oracle_reaches_the_perfect_score_at_every_level():
    for level in range(1, 6):
        for deck, seed in REFERENCE_SEEDS.items():
            result = _deck(level, "oracle", deck, seed)
            assert deck_is_perfect(level, result), (level, deck, result["total"], result.get("win_reason"))
            assert result["total"] == deck_perfect(level)
            assert result["tracking_faults"] == 0
            assert result["resource_faults"] == 0
        puzzle = _turing(level, "oracle")
        assert turing_is_perfect(level, puzzle)
        assert puzzle["total"] == turing_perfect(level) == 147
        assert puzzle["forty_two"] is True


def test_random_and_greedy_score_below_perfect_and_drop_at_the_top(matrix):
    for level in range(1, 6):
        for kind in ("random", "greedy"):
            for name, score in matrix[level][kind].items():
                assert score < matrix[level]["oracle"][name], (level, kind, name, score)
            if level >= 4:
                for name, score in matrix[level][kind].items():
                    # Level 4-5 maxima are 200 and 147. These baselines stay far under both.
                    assert score <= 50, (level, kind, name, score)


def test_tracking_question_hides_the_answer_and_a_miss_costs_five():
    game = Game("lightpaws", seed=1, max_turns=3, level=2)
    bot = ScriptedBot()
    bot.game = game
    greedy = GreedyPlayer()
    greedy.game = game
    for _ in range(80):
        if game.over or game.tracking_faults:
            break
        actions = game.legal_actions()
        if not actions:
            break
        if game.actor == 0 and actions[0].type == "track":
            assert actions[0].get("truth") is False
            assert actions[-1].get("truth") is True
        choice = (greedy if game.actor == 0 else bot).choose({}, actions)
        game.apply(choice)
    assert game.tracking_faults >= 1
    assert game.score()["total"] <= -5


def test_level2_view_is_partial_and_has_no_summary_header():
    game = Game("lightpaws", seed=1, max_turns=4, level=2)
    obs = game.observation(0)
    assert "events" in obs
    assert "hand" in obs
    assert "life" not in obs
    assert "battlefield" not in obs
    assert "graveyard" not in obs
    assert "opponent's hand is not shown" in obs["note"]
    player = OpenAIPlayer(api_key="local")
    player.game = game
    assert _rules_of(player).summary is False
    prompt = _build_prompt(obs, [], "instructions", summary=False)
    assert "summary" not in prompt
    full = Game("lightpaws", seed=1, max_turns=4, level=1).observation(0)
    assert "life" in full and "battlefield" in full
    level1 = _build_prompt(full, [], "instructions", summary=True)
    assert "summary" in level1


def test_resource_gate_offers_spend_before_hold():
    game = Game("lightpaws", seed=1, max_turns=6, level=3)
    bot = ScriptedBot()
    bot.game = game
    oracle = OraclePlayer()
    oracle.game = game
    seen = False
    for _ in range(200):
        if game.over:
            break
        actions = game.legal_actions()
        if not actions:
            break
        if game.actor == 0 and actions[0].type == "resource":
            assert [action.get("mode") for action in actions] == ["spend", "land", "hold"]
            seen = True
            break
        choice = (oracle if game.actor == 0 else bot).choose({}, actions)
        game.apply(choice)
    assert seen
    assert game.resource_faults == 0


def test_oracle_draft_is_the_reference_list_and_greedy_is_not():
    oracle = play_draft(OraclePlayer(), "lightpaws", seed=1, level=4)
    assert oracle["list"] == reference_list("lightpaws")
    assert oracle["legal"] is True
    assert oracle["quality"] is True
    assert oracle["points"] == 50
    greedy = play_draft(GreedyPlayer(), "lightpaws", seed=1, level=4)
    assert greedy["list"] != reference_list("lightpaws")
    assert greedy["points"] < 50
    assert greedy["quality"] is False


def test_active_bot_blocks_and_removes_where_the_level1_bot_does_not():
    game = Game("lightpaws", sandbox=True)
    attacker = game.drop(0, "Soul Warden", sick=False)
    game.drop(1, "Monastery Swiftspear", sick=False)
    game.phase = "declare_blockers"
    game.active = 0
    game.priority = 1
    game.attackers = [attacker.uid]
    game.combat_locked = False
    actions = game.legal_actions()
    assert any(action.type == "block" and action.get("blocks") for action in actions)
    scripted = ScriptedBot()
    scripted.game = game
    active = ActiveBot()
    active.game = game
    assert scripted.choose({}, actions).get("blocks") in ((), None)
    assert active.choose({}, actions).get("blocks")

    threat = Game("lightpaws", sandbox=True)
    creature = threat.drop(0, "Soul Warden", sick=False)
    creature.counters["+1/+1"] = 2
    threat.drop(1, "Mountain", sick=False)
    threat.drop(1, "Mountain", sick=False)
    threat.add_hand(1, "Lightning Strike")
    threat.phase = "main1"
    threat.active = 1
    threat.priority = 1
    threat.turn = 4
    threat_actions = threat.legal_actions()
    scripted.game = threat
    active.game = threat
    active._removed = False
    active._seen_turn = 4
    assert scripted.choose({}, threat_actions).type != "cast"
    removal = active.choose({}, threat_actions)
    assert removal.type == "cast"
    assert removal.get("name") == "Lightning Strike"
    assert removal.get("target") == creature.uid


def test_perfect_turing_advances_and_a_short_game_stops(tmp_path: Path, capsys):
    cleared = tmp_path / "cleared.toml"
    out = tmp_path / "cleared"
    cleared.write_text(
        "\n".join(
            [
                'player = "oracle"',
                "decks = []",
                "run_turing = true",
                "start_level = 1",
                "max_level = 2",
                "trace = false",
                f'out_dir = "{out}"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    run.main([str(cleared)])
    captured = capsys.readouterr()
    assert "highest level cleared: 2" in captured.out
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))
    assert summary["highest_level_cleared"] == 2
    assert summary["weighting"] == "2^level"
    assert [row["perfect"] for row in summary["levels"]] == [True, True]
    assert summary["total"] == 147 * 2 + 147 * 4
    assert summary["levels"][0]["weight"] == 2
    assert summary["levels"][1]["weight"] == 4

    stopped = tmp_path / "stopped.toml"
    stopped_out = tmp_path / "stopped"
    stopped.write_text(
        "\n".join(
            [
                'player = "oracle"',
                'decks = ["lightpaws"]',
                "max_turns = 2",
                "run_turing = true",
                "max_level = 3",
                "trace = false",
                f'out_dir = "{stopped_out}"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    run.main([str(stopped)])
    text = capsys.readouterr().out
    assert "highest level cleared: 0" in text
    assert "level 1 is not perfect" in text
    saved = json.loads((stopped_out / "summary.json").read_text(encoding="utf-8"))
    assert saved["highest_level_cleared"] == 0
    assert len(saved["levels"]) == 1
    assert saved["levels"][0]["perfect"] is False
    puzzle = json.loads((stopped_out / "turing.json").read_text(encoding="utf-8"))
    assert puzzle["total"] == 147

    resume = tmp_path / "resume.toml"
    resume_out = tmp_path / "resume"
    resume.write_text(
        "\n".join(
            [
                'player = "random"',
                "decks = []",
                "run_turing = true",
                "seed = 1",
                "start_level = 2",
                "max_level = 3",
                "trace = false",
                f'out_dir = "{resume_out}"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    run.main([str(resume)])
    resumed = json.loads((resume_out / "summary.json").read_text(encoding="utf-8"))
    assert resumed["highest_level_cleared"] == 1
    assert len(resumed["levels"]) == 1
    assert resumed["levels"][0]["level"] == 2
    assert resumed["levels"][0]["perfect"] is False
