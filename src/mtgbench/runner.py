"""Play one game and serialize the transcript."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from mtgbench.engine import Game
from mtgbench.players import ScriptedBot


def play_game(deck: str, player, seed: int = 1, max_turns: int = 18) -> dict[str, Any]:
    game = Game(deck, seed=seed, max_turns=max_turns)
    bot = ScriptedBot()
    player.game = game
    bot.game = game
    decisions = []
    steps = 0
    while not game.over and steps < game.decision_cap:
        actions = game.legal_actions()
        if not actions:
            break
        actor = game.actor
        agent = player if actor == 0 else bot
        obs = game.observation(actor)
        choice = agent.choose(obs, actions)
        if not any(choice.type == a.type and choice.fields == a.fields for a in actions):
            game.note_illegal()
            choice = next((a for a in actions if a.type == "pass"), actions[0])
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
    return result


def write_result(path: str | Path, payload: dict) -> None:
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps(payload, indent=2, default=str))
