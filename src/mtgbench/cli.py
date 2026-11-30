"""Command line for one game, the deck pool, and the Turing puzzle."""

from __future__ import annotations

import argparse
import json

from mtgbench.decks import POOL
from mtgbench.players import make_player
from mtgbench.progress import progress
from mtgbench.runner import play_game, write_result
from mtgbench.turing import TuringOracle, TuringRandom, play_turing

# Seeds on which the oracle completes that deck's chain against the scripted bot.
REFERENCE_SEEDS = {"jelly": 7, "heliod": 10, "lightpaws": 1, "eldrazi": 1}


def _turing_agent(name: str, seed: int, model: str | None, verbose: bool = False):
    if name == "oracle":
        return TuringOracle()
    if name == "random":
        return TuringRandom(seed)
    return make_player("openai", seed, model, verbose=verbose)


def _endpoint(player, player_name: str) -> tuple[str, str]:
    model = getattr(player, "model", None) or player_name
    base = getattr(player, "base", None) or "-"
    return str(model), str(base)


def _banner(command: str, deck: str, seed: int, player_name: str, player) -> None:
    model, base = _endpoint(player, player_name)
    progress(f"mtgbench {command} deck={deck} seed={seed} player={player_name} model={model} base={base}")


def _prepare_openai(player) -> None:
    if hasattr(player, "preflight"):
        player.preflight()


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
    play.add_argument("--verbose", action="store_true", help="Print raw model replies on stderr")

    run = sub.add_parser("run", help="Run every deck and the Turing puzzle")
    run.add_argument("--player", default="oracle", choices=("oracle", "random", "openai"))
    run.add_argument("--seed", type=int, default=1)
    run.add_argument("--reference-seeds", action="store_true", help="Use the per-deck seeds the oracle is known to solve")
    run.add_argument("--model", default=None)
    run.add_argument("--out", default=None)
    run.add_argument("--max-turns", type=int, default=22)
    run.add_argument("--verbose", action="store_true", help="Print raw model replies on stderr")

    turing = sub.add_parser("turing", help="Run the non-Historic Turing-machine puzzle")
    turing.add_argument("--player", default="oracle", choices=("oracle", "random", "openai"))
    turing.add_argument("--seed", type=int, default=1)
    turing.add_argument("--model", default=None)
    turing.add_argument("--out", default=None)
    turing.add_argument("--verbose", action="store_true", help="Print raw model replies on stderr")

    args = parser.parse_args(argv)
    verbose = bool(getattr(args, "verbose", False))
    if args.command == "play":
        player = make_player(args.player, args.seed, args.model, verbose=verbose)
        _banner("play", args.deck, args.seed, args.player, player)
        _prepare_openai(player)
        result = play_game(args.deck, player, args.seed, args.max_turns, announce=True)
        _print_game(result)
        if args.out:
            write_result(args.out, result)
        return
    if args.command == "turing":
        agent = _turing_agent(args.player, args.seed, args.model, verbose=verbose)
        _banner("turing", "-", args.seed, args.player, agent)
        _prepare_openai(agent)
        result = play_turing(agent, args.seed, announce=True)
        print(
            f"turing {result['program_id']}: score {result['total']}  "
            f"assemble={result['assembled']} encode={result['encoded']} output={result['output_correct']}  "
            f"prediction={result['model_visible_prediction_rewards']} forty_two={result['forty_two']}"
        )
        if args.out:
            write_result(args.out, result)
        return
    games = []
    prepared = False
    for deck in POOL:
        seed = REFERENCE_SEEDS[deck] if args.reference_seeds else args.seed
        player = make_player(args.player, seed, args.model, verbose=verbose)
        _banner("run", deck, seed, args.player, player)
        if not prepared:
            _prepare_openai(player)
            prepared = True
        result = play_game(deck, player, seed, args.max_turns, announce=True)
        result["reference_seed"] = REFERENCE_SEEDS[deck]
        games.append(result)
        _print_game(result)
    agent = _turing_agent(args.player, args.seed, args.model, verbose=verbose)
    _banner("turing", "-", args.seed, args.player, agent)
    if args.player == "openai" and not prepared:
        _prepare_openai(agent)
    turing_result = play_turing(agent, args.seed, announce=True)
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
