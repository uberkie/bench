"""Play one game and serialize the transcript."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from mtgbench.engine import ILLEGAL_POINTS, Game
from mtgbench.players import ScriptedBot
from mtgbench.progress import progress


def _shown_score(game: Game, player) -> int:
    extra = getattr(player, "illegal", 0) or 0
    return game.score()["total"] - ILLEGAL_POINTS * extra


def _same(choice, action) -> bool:
    return choice.type == action.type and choice.fields == action.fields


def play_game(
    deck: str,
    player,
    seed: int = 1,
    max_turns: int = 18,
    announce: bool = False,
    trace_path: str | Path | None = None,
) -> dict[str, Any]:
    game = Game(deck, seed=seed, max_turns=max_turns)
    bot = ScriptedBot()
    player.game = game
    bot.game = game
    decisions = []
    steps = 0
    announced_turn = None
    if trace_path is not None:
        dest = Path(trace_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text("")
    while not game.over and steps < game.decision_cap:
        if announce and game.turn != announced_turn:
            announced_turn = game.turn
            progress(f"turn {game.turn} life {game.life[0]}-{game.life[1]} score {_shown_score(game, player)}")
        actions = game.legal_actions()
        if not actions:
            break
        actor = game.actor
        agent = player if actor == 0 else bot
        obs = game.observation(actor)
        started = time.perf_counter()
        choice = agent.choose(obs, actions)
        elapsed = time.perf_counter() - started
        legal = any(_same(choice, action) for action in actions)
        if not legal:
            game.note_illegal()
            choice = next((a for a in actions if a.type == "pass"), actions[0])
            if announce and actor == 0 and not getattr(agent, "logs_progress", False):
                progress(f"call {elapsed:.1f}s penalty: illegal action; taking {choice.type}: {choice.desc}")
        elif announce and actor == 0 and not getattr(agent, "logs_progress", False):
            progress(f"call {elapsed:.1f}s {choice.type}: {choice.desc}")
        if actor == 0:
            decisions.append(
                {
                    "turn": game.turn,
                    "phase": game.phase,
                    "observation": obs,
                    "legal_actions": [a.as_dict() for a in actions],
                    "chosen": choice.as_dict(),
                }
            )
            if trace_path is not None:
                append_trace(trace_path, _trace_record(game, obs, actions, choice, agent))
        try:
            game.apply(choice)
        except ValueError:
            game.note_illegal()
            fallback = next((a for a in game.legal_actions() if a.type == "pass"), None)
            if fallback:
                game.apply(fallback)
        steps += 1
    if not game.over:
        game.finish("draw", "halted by the runner")
    illegal = game.illegal_penalties
    if hasattr(player, "illegal"):
        illegal += player.illegal
        game.illegal_penalties = illegal
    result = game.score()
    result["seed"] = seed
    result["player"] = type(player).__name__
    result["transcript"] = game.transcript
    result["decisions"] = decisions
    result.update(_player_stats(player))
    return result


def _player_stats(player) -> dict[str, int]:
    return {
        "retries": int(getattr(player, "retries_used", 0) or 0),
        "fallbacks": int(getattr(player, "fallbacks", 0) or 0),
        "empty_replies": int(getattr(player, "empty_replies", 0) or 0),
        "truncated_replies": int(getattr(player, "truncated_replies", 0) or 0),
    }


def _trace_record(game: Game, obs: dict, actions, choice, player) -> dict[str, Any]:
    detail = getattr(player, "last_decision", None) or {}
    listing = [{"id": i, "type": a.type, "description": a.desc} for i, a in enumerate(actions)]
    chosen_id = next((i for i, action in enumerate(actions) if _same(choice, action)), None)
    fallback = bool(detail.get("fallback"))
    parsed_id = detail.get("parsed_id") if "parsed_id" in detail else (None if fallback else chosen_id)
    return {
        "turn": game.turn,
        "phase": game.phase,
        "life": obs.get("life", list(game.life)),
        "mana_pool": obs.get("mana_pool", dict(game.pool[0])),
        "hand": obs.get("hand"),
        "battlefield": obs.get("battlefield"),
        "prompt": detail.get("prompt"),
        "legal_actions": detail.get("legal_actions") or listing,
        "raw_content": detail.get("raw_content"),
        "raw_reasoning": detail.get("raw_reasoning"),
        "parsed_id": parsed_id,
        "retry": bool(detail.get("retry")),
        "penalty": bool(detail.get("penalty")),
        "fallback": fallback,
        "empty_content": bool(detail.get("empty_content")),
        "truncated": bool(detail.get("truncated")),
        "attempts": detail.get("attempts") or [],
        "chosen_id": chosen_id,
        "chosen": detail.get("chosen") or {"id": chosen_id, "type": choice.type, "description": choice.desc},
    }


def append_trace(path: str | Path, record: dict) -> None:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with dest.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, default=str) + "\n")


def write_result(path: str | Path, payload: dict) -> None:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(payload, indent=2, default=str))
