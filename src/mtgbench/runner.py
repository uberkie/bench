"""Play one game and serialize the transcript."""

from __future__ import annotations

import fcntl
import json
import time
from pathlib import Path
from typing import Any

from mtgbench.decks import CHAIN_STEPS
from mtgbench.draft import PLAYABLE, play_draft
from mtgbench.engine import ILLEGAL_POINTS, Game
from mtgbench.levels import rules_for
from mtgbench.players import ActiveBot, ScriptedBot
from mtgbench.progress import progress

# A hostile completion can return megabytes of reasoning on every priority pass.
TRACE_TEXT_LIMIT = 100_000
TRACE_FILE_LIMIT = 64 * 1024 * 1024


def _shown_score(game: Game, player, illegal_before: int = 0) -> int:
    extra = int(getattr(player, "illegal", 0) or 0) - illegal_before
    return game.score()["total"] - ILLEGAL_POINTS * max(extra, 0)


def _same(choice, action) -> bool:
    return choice.type == action.type and choice.fields == action.fields


def play_game(
    deck: str,
    player,
    seed: int = 1,
    max_turns: int = 18,
    announce: bool = False,
    trace_path: str | Path | None = None,
    level: int = 1,
    deck_list: list[str] | None = None,
) -> dict[str, Any]:
    rules = rules_for(level)
    if deck_list is not None and len(deck_list) < PLAYABLE:
        return _forfeit(deck, seed, level, player, "deck has fewer than 20 cards")
    game = Game(deck, seed=seed, max_turns=max_turns, level=level, deck_list=deck_list)
    bot = ActiveBot() if rules.active_opponent else ScriptedBot()
    player.game = game
    bot.game = game
    decisions = []
    steps = 0
    announced_turn = None
    stats_before = _player_stats(player)
    illegal_before = int(getattr(player, "illegal", 0) or 0)
    trace = open_trace(trace_path) if trace_path is not None else None
    try:
        while not game.over and steps < game.decision_cap:
            if announce and game.turn != announced_turn:
                announced_turn = game.turn
                progress(
                    f"turn {game.turn} life {game.life[0]}-{game.life[1]} "
                    f"score {_shown_score(game, player, illegal_before)}"
                )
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
                game.advance_view()
                decisions.append(
                    {
                        "turn": game.turn,
                        "phase": game.phase,
                        "observation": obs,
                        "legal_actions": [a.as_dict() for a in actions],
                        "chosen": choice.as_dict(),
                    }
                )
                if trace is not None:
                    trace.write(_trace_record(game, obs, actions, choice, agent))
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
    finally:
        if trace is not None:
            trace.close()
    illegal = game.illegal_penalties
    if hasattr(player, "illegal"):
        illegal += int(getattr(player, "illegal", 0) or 0) - illegal_before
        game.illegal_penalties = illegal
    result = game.score()
    result["seed"] = seed
    result["level"] = level
    result["player"] = type(player).__name__
    result["transcript"] = game.transcript
    result["decisions"] = decisions
    result.update(_player_stat_delta(player, stats_before))
    return result


def play_match(
    deck: str,
    player,
    seed: int = 1,
    max_turns: int = 18,
    announce: bool = False,
    trace_path: str | Path | None = None,
    level: int = 1,
) -> dict[str, Any]:
    """One deck at one level. Levels 4 and 5 build the deck before the game."""
    rules = rules_for(level)
    player.level_rules = rules
    draft = None
    deck_list = None
    if rules.deckbuild:
        draft = play_draft(player, deck, seed=seed, level=level)
        if not draft["playable"]:
            result = _forfeit(deck, seed, level, player, "deck was not long enough to play")
            _attach_draft(result, draft)
            return result
        deck_list = draft["list"]
    result = play_game(
        deck,
        player,
        seed=seed,
        max_turns=max_turns,
        announce=announce,
        trace_path=trace_path,
        level=level,
        deck_list=deck_list,
    )
    if draft is not None:
        _attach_draft(result, draft)
    else:
        result["deck_points"] = 0
    return result


def _attach_draft(result: dict[str, Any], draft: dict[str, Any]) -> None:
    result["deck_legal"] = draft["legal"]
    result["deck_quality"] = draft["quality"]
    result["deck_points"] = draft["points"]
    result["deck_list"] = draft["list"]
    result["deck_reasons"] = draft["reasons"]
    result["total"] = int(result.get("total", 0) or 0) + int(draft["points"])


def _forfeit(deck: str, seed: int, level: int, player, reason: str) -> dict[str, Any]:
    return {
        "deck": deck,
        "level": level,
        "seed": seed,
        "player": type(player).__name__,
        "steps_done": [],
        "steps_total": len(CHAIN_STEPS[deck]),
        "step_points": 0,
        "pace_points": 0,
        "pressure_points": 0,
        "engine_points": 0,
        "route_points": 0,
        "route_credits": [],
        "win": False,
        "win_points": 0,
        "winner": 1,
        "win_reason": reason,
        "illegal_penalties": 0,
        "illegal_points": 0,
        "tracking_faults": 0,
        "resource_faults": 0,
        "fault_points": 0,
        "total": 0,
        "turns": 0,
        "life": [20, 20],
        "transcript": [],
        "decisions": [],
        "retries": 0,
        "fallbacks": 0,
        "empty_replies": 0,
        "truncated_replies": 0,
        "deck_points": 0,
    }


def _player_stats(player) -> dict[str, int]:
    return {
        "retries": int(getattr(player, "retries_used", 0) or 0),
        "fallbacks": int(getattr(player, "fallbacks", 0) or 0),
        "empty_replies": int(getattr(player, "empty_replies", 0) or 0),
        "truncated_replies": int(getattr(player, "truncated_replies", 0) or 0),
    }


def _player_stat_delta(player, before: dict[str, int]) -> dict[str, int]:
    after = _player_stats(player)
    return {key: after[key] - before.get(key, 0) for key in after}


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


def _clip_text(value: Any, limit: int) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "...[truncated]"
    return value


def _cap_record(record: dict, text_limit: int) -> dict:
    capped = dict(record)
    for key in ("raw_content", "raw_reasoning"):
        if key in capped:
            capped[key] = _clip_text(capped[key], text_limit)
    attempts = capped.get("attempts")
    if isinstance(attempts, list):
        clipped = []
        for item in attempts:
            if not isinstance(item, dict):
                clipped.append(item)
                continue
            copy = dict(item)
            copy["content"] = _clip_text(copy.get("content"), text_limit)
            copy["reasoning"] = _clip_text(copy.get("reasoning"), text_limit)
            clipped.append(copy)
        capped["attempts"] = clipped
    return capped


class TraceLog:
    """One exclusive trace file for a single game.

    The lock is held until the game finishes, so a second run of the same path
    waits and then replaces the file instead of mixing lines into it. A write
    error is reported and then ignored so the match can still save its result.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        file_limit: int = TRACE_FILE_LIMIT,
        text_limit: int = TRACE_TEXT_LIMIT,
    ):
        self.path = Path(path)
        self._file_limit = file_limit
        self._text_limit = text_limit
        self._bytes = 0
        self._stopped = False
        self._closed = False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("a+", encoding="utf-8")
        try:
            fcntl.flock(self._handle.fileno(), fcntl.LOCK_EX)
            self._handle.seek(0)
            self._handle.truncate(0)
        except OSError:
            self._handle.close()
            raise

    def write(self, record: dict) -> None:
        if self._closed or self._stopped:
            return
        try:
            line = json.dumps(_cap_record(record, self._text_limit), default=str) + "\n"
            encoded = len(line.encode("utf-8"))
            if self._bytes + encoded > self._file_limit:
                self._stopped = True
                progress(f"trace capped at {self.path}; further decisions are not logged")
                return
            self._handle.write(line)
            self._handle.flush()
            self._bytes += encoded
        except OSError as exc:
            self._stopped = True
            progress(f"trace write failed ({exc}); continuing without the trace")

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            self._handle.close()
        except OSError as exc:
            progress(f"trace close failed ({exc})")


def open_trace(path: str | Path) -> TraceLog | None:
    try:
        return TraceLog(path)
    except OSError as exc:
        progress(f"trace {path} could not be opened ({exc}); continuing without it")
        return None


def write_result(path: str | Path, payload: dict) -> None:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(payload, indent=2, default=str))
