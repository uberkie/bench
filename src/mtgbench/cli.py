"""Command line for one game, the deck pool, and the Turing puzzle."""

from __future__ import annotations

import argparse
import json

from mtgbench.decks import POOL
from mtgbench.players import make_player
from mtgbench.runner import play_game, write_result
from mtgbench.turing import TuringOracle, TuringRandom, play_turing

# Seeds on which the oracle completes that deck's chain against the scripted bot.
REFERENCE_SEEDS = {"jelly": 7, "heliod": 10, "lightpaws": 1, "eldrazi": 1}


def _turing_agent(name: str, seed: int, model: str | None):
    if name == "oracle":
        return TuringOracle()
    if name == "random":
        return TuringRandom(seed)
    return make_player("openai", seed, model)


def _print_game(result: dict) -> None:
    print(
        f"{result['deck']}: score {result['total']}  "
        f"steps {result['steps_done']}  win={result['win']}  "
        f"({result['win_reason']})  life={result['life']}"
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="mtgbench", description="Historic Bo1 functional-intelligence benchmark")
    sub = parser.add_subparsers(dest="command", required=True)

    play = sub.add_parser("play", help="Play one deck against the scripted bot")
    play.add_argument("--deck", required=True, choices=POOL)
    play.add_argument("--player", default="oracle", choices=("oracle", "random", "openai"))
    play.add_argument("--seed", type=int, default=1)
    play.add_argument("--model", default=None)
    play.add_argument("--out", default=None)
    play.add_argument("--max-turns", type=int, default=22)

    run = sub.add_parser("run", help="Run every deck and the Turing puzzle")
    run.add_argument("--player", default="oracle", choices=("oracle", "random", "openai"))
    run.add_argument("--seed", type=int, default=1)
    run.add_argument("--reference-seeds", action="store_true", help="Use the per-deck seeds the oracle is known to solve")
    run.add_argument("--model", default=None)
    run.add_argument("--out", default=None)
    run.add_argument("--max-turns", type=int, default=22)

    turing = sub.add_parser("turing", help="Run the non-Historic Turing-machine puzzle")
    turing.add_argument("--player", default="oracle", choices=("oracle", "random", "openai"))
    turing.add_argument("--seed", type=int, default=1)
    turing.add_argument("--model", default=None)
    turing.add_argument("--out", default=None)

    args = parser.parse_args(argv)
    if args.command == "play":
        result = play_game(args.deck, make_player(args.player, args.seed, args.model), args.seed, args.max_turns)
        _print_game(result)
        if args.out:
            write_result(args.out, result)
        return
    if args.command == "turing":
        agent = _turing_agent(args.player, args.seed, args.model)
        result = play_turing(agent, args.seed)
        print(
            f"turing {result['program_id']}: score {result['total']}  "
            f"assemble={result['assembled']} encode={result['encoded']} output={result['output_correct']}  "
            f"prediction={result['model_visible_prediction_rewards']} forty_two={result['forty_two']}"
        )
        if args.out:
            write_result(args.out, result)
        return
    games = []
    for deck in POOL:
        seed = REFERENCE_SEEDS[deck] if args.reference_seeds else args.seed
        result = play_game(deck, make_player(args.player, seed, args.model), seed, args.max_turns)
        result["reference_seed"] = REFERENCE_SEEDS[deck]
        games.append(result)
        _print_game(result)
    agent = _turing_agent(args.player, args.seed, args.model)
    turing_result = play_turing(agent, args.seed)
    print(
        f"turing {turing_result['program_id']}: score {turing_result['total']}  "
        f"forty_two={turing_result['forty_two']}  "
        f"visible_prediction_rewards={turing_result['model_visible_prediction_rewards']}"
    )
    summary = {
        "player": args.player,
        "seed": args.seed,
        "reference_seeds": REFERENCE_SEEDS,
        "games": games,
        "turing": turing_result,
        "historic_total": sum(g["total"] for g in games),
        "total_with_turing": sum(g["total"] for g in games) + turing_result["total"],
    }
    print(f"historic total {summary['historic_total']}  with turing {summary['total_with_turing']}")
    if args.out:
        write_result(args.out, summary)
    print(json.dumps({"historic_total": summary["historic_total"], "with_turing": summary["total_with_turing"]}))


if __name__ == "__main__":
    main()
