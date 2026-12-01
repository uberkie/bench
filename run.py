"""Run the benchmark from bench.toml. `python3 run.py` is the whole interface."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from dataclasses import dataclass

from mtgbench.decks import POOL
from mtgbench.players import make_player
from mtgbench.progress import progress
from mtgbench.runner import play_game, write_result
from mtgbench.turing import TuringOracle, TuringRandom, play_turing

DEFAULTS = {
    "player": "openai",
    "base_url": "http://localhost:11434/v1",
    "api_key": "local",
    "model": "inkling-mini",
    "timeout": 300,
    "max_tokens": 4096,
    "think": True,
    "seed": 1,
    "max_turns": 22,
    "decks": ["lightpaws"],
    "run_turing": True,
    "out_dir": "results",
    "verbose": False,
    "trace": True,
}
PLAYERS = ("openai", "oracle", "random")


class ConfigError(Exception):
    """A bench.toml value the runner will not guess past."""


@dataclass
class Config:
    path: str
    player: str
    base_url: str
    api_key: str
    model: str
    timeout: float
    max_tokens: int
    think: bool
    seed: int
    max_turns: int
    decks: list[str]
    run_turing: bool
    out_dir: str
    verbose: bool
    trace: bool


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if any(arg.startswith("-") for arg in args):
        print(
            "config error: run.py takes no flags. Edit bench.toml, then run `python3 run.py`.",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(2)
    if len(args) > 1:
        print(
            "config error: run.py accepts one optional config file, for example `python3 run.py other.toml`.",
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(2)
    path = Path(args[0]) if args else ROOT / "bench.toml"
    try:
        cfg = load_config(path)
    except ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr, flush=True)
        raise SystemExit(2) from exc
    _print_config(cfg)
    run(cfg)


def load_config(path: Path | str) -> Config:
    source = Path(path)
    if not source.is_file():
        raise ConfigError(f"{source} does not exist")
    try:
        raw = loads(source.read_text(encoding="utf-8"))
    except ConfigError as exc:
        raise ConfigError(f"{source}: {exc}") from exc
    except Exception as exc:
        raise ConfigError(f"{source}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{source}: the file must be a table of settings")
    return validate(raw, source)


def loads(text: str) -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:
        tomllib = None
    if tomllib is not None:
        try:
            return tomllib.loads(text)
        except Exception as exc:
            raise ConfigError(str(exc)) from exc
    try:
        import tomli
    except ModuleNotFoundError:
        tomli = None
    if tomli is not None:
        try:
            return tomli.loads(text)
        except Exception as exc:
            raise ConfigError(str(exc)) from exc
    return _tiny_loads(text)


def validate(raw: dict, source: Path | str) -> Config:
    unknown = sorted(set(raw) - set(DEFAULTS))
    if unknown:
        names = ", ".join(DEFAULTS)
        raise ConfigError(f"{source}: unknown setting {unknown[0]!r}. Settings are: {names}")
    data = dict(DEFAULTS)
    data.update(raw)
    player = _as_str(data["player"], "player", source)
    if player not in PLAYERS:
        raise ConfigError(f"{source}: player must be openai, oracle, or random, not {player!r}")
    base_url = _as_str(data["base_url"], "base_url", source)
    api_key = _as_str(data["api_key"], "api_key", source)
    model = _as_str(data["model"], "model", source)
    _reject_whitespace(model, "model", source)
    _reject_whitespace(base_url, "base_url", source)
    if player == "openai" and api_key == "":
        raise ConfigError(f"{source}: api_key is empty")
    timeout = _as_number(data["timeout"], "timeout", source)
    if timeout <= 0:
        raise ConfigError(f"{source}: timeout must be greater than 0")
    max_tokens = _as_int(data["max_tokens"], "max_tokens", source)
    if max_tokens < 1:
        raise ConfigError(f"{source}: max_tokens must be at least 1")
    think = _as_bool(data["think"], "think", source)
    seed = _as_int(data["seed"], "seed", source)
    max_turns = _as_int(data["max_turns"], "max_turns", source)
    if max_turns < 1:
        raise ConfigError(f"{source}: max_turns must be at least 1")
    decks = _as_decks(data["decks"], source)
    run_turing = _as_bool(data["run_turing"], "run_turing", source)
    if not decks and not run_turing:
        raise ConfigError(f"{source}: nothing to run. Set decks or run_turing")
    out_dir = _as_str(data["out_dir"], "out_dir", source)
    if not out_dir:
        raise ConfigError(f"{source}: out_dir is empty")
    verbose = _as_bool(data["verbose"], "verbose", source)
    trace = _as_bool(data["trace"], "trace", source)
    return Config(
        path=str(source),
        player=player,
        base_url=base_url,
        api_key=api_key,
        model=model,
        timeout=timeout,
        max_tokens=max_tokens,
        think=think,
        seed=seed,
        max_turns=max_turns,
        decks=decks,
        run_turing=run_turing,
        out_dir=out_dir,
        verbose=verbose,
        trace=trace,
    )


def run(cfg: Config) -> None:
    out = Path(cfg.out_dir)
    prepared = False
    rows: list[tuple[str, int, str]] = []
    for deck in cfg.decks:
        player = _player(cfg)
        _banner("play", deck, cfg)
        if cfg.player == "openai" and not prepared:
            player.preflight()
            prepared = True
        trace_path = out / f"{deck}.trace.jsonl" if cfg.trace else None
        result = play_game(deck, player, cfg.seed, cfg.max_turns, announce=True, trace_path=trace_path)
        destination = out / f"{deck}.json"
        write_result(destination, result)
        _print_game(result)
        rows.append((deck, result["total"], _game_detail(result)))
        print(f"wrote {destination}", flush=True)
    if cfg.run_turing:
        agent = _turing_agent(cfg)
        _banner("turing", "-", cfg)
        if cfg.player == "openai" and not prepared:
            agent.preflight()
        trace_path = str(out / "turing.trace.jsonl") if cfg.trace else None
        result = play_turing(agent, cfg.seed, announce=True, trace_path=trace_path)
        destination = out / "turing.json"
        write_result(destination, result)
        print(
            f"turing {result['program_id']}: score {result['total']}  "
            f"assemble={result['assembled']} encode={result['encoded']} output={result['output_correct']}  "
            f"prediction={result['model_visible_prediction_rewards']} forty_two={result['forty_two']}  "
            f"{_decision_counts(result)}",
            flush=True,
        )
        detail = f"{result['program_id']} forty_two={result['forty_two']}"
        rows.append(("turing", result["total"], detail))
        print(f"wrote {destination}", flush=True)
    _print_table(rows)


def _player(cfg: Config):
    return make_player(
        cfg.player,
        cfg.seed,
        model=cfg.model,
        base_url=cfg.base_url,
        api_key=cfg.api_key,
        timeout=cfg.timeout,
        verbose=cfg.verbose,
        announce=True,
        max_tokens=cfg.max_tokens,
        think=cfg.think,
    )


def _turing_agent(cfg: Config):
    if cfg.player == "oracle":
        return TuringOracle()
    if cfg.player == "random":
        return TuringRandom(cfg.seed)
    return _player(cfg)


def _banner(kind: str, deck: str, cfg: Config) -> None:
    progress(
        f"{kind} deck={deck} seed={cfg.seed} player={cfg.player} model={cfg.model} base={cfg.base_url}"
    )


def _print_config(cfg: Config) -> None:
    decks = ", ".join(cfg.decks) if cfg.decks else "-"
    print(f"config {cfg.path}", flush=True)
    print(f"player = {cfg.player}", flush=True)
    print(f"base_url = {cfg.base_url}", flush=True)
    print(f"api_key = {cfg.api_key}", flush=True)
    print(f"model = {cfg.model}", flush=True)
    print(f"timeout = {cfg.timeout:g}", flush=True)
    print(f"max_tokens = {cfg.max_tokens}", flush=True)
    print(f"think = {str(cfg.think).lower()}", flush=True)
    print(f"seed = {cfg.seed}", flush=True)
    print(f"max_turns = {cfg.max_turns}", flush=True)
    print(f"decks = {decks}", flush=True)
    print(f"run_turing = {str(cfg.run_turing).lower()}", flush=True)
    print(f"out_dir = {cfg.out_dir}", flush=True)
    print(f"verbose = {str(cfg.verbose).lower()}", flush=True)
    print(f"trace = {str(cfg.trace).lower()}", flush=True)


def _print_game(result: dict) -> None:
    print(
        f"{result['deck']}: score {result['total']}  "
        f"steps {result['steps_done']}  win={result['win']}  "
        f"({result['win_reason']})  life={result['life']}  "
        f"{_decision_counts(result)}",
        flush=True,
    )


def _decision_counts(result: dict) -> str:
    return (
        f"fallbacks={result.get('fallbacks', 0)} "
        f"penalties={result.get('illegal_penalties', 0)} "
        f"retries={result.get('retries', 0)} "
        f"empty={result.get('empty_replies', 0)} "
        f"truncated={result.get('truncated_replies', 0)}"
    )


def _game_detail(result: dict) -> str:
    steps = len(result["steps_done"])
    return f"steps={steps} win={result['win']} {result['win_reason']}"


def _print_table(rows: list[tuple[str, int, str]]) -> None:
    total = sum(score for _, score, _ in rows)
    shown = rows + [("total", total, "")]
    name_w = max(len("run"), *(len(name) for name, _, _ in shown))
    score_w = max(len("score"), *(len(str(score)) for _, score, _ in shown))
    print(flush=True)
    print(f"{'run':<{name_w}}  {'score':>{score_w}}  detail", flush=True)
    for name, score, detail in shown:
        print(f"{name:<{name_w}}  {score:>{score_w}}  {detail}", flush=True)


def _reject_whitespace(value: str, name: str, source: Path | str) -> None:
    if any(ch.isspace() for ch in value):
        raise ConfigError(f"{source}: {name} must not contain whitespace or newlines: {value!r}")


def _as_str(value, name: str, source: Path | str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{source}: {name} must be a string")
    return value


def _as_bool(value, name: str, source: Path | str) -> bool:
    if not isinstance(value, bool):
        raise ConfigError(f"{source}: {name} must be true or false")
    return value


def _as_int(value, name: str, source: Path | str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{source}: {name} must be an integer")
    return value


def _as_number(value, name: str, source: Path | str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{source}: {name} must be a number")
    return float(value)


def _as_decks(value, source: Path | str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ConfigError(f"{source}: decks must be a list of deck names")
    known = ", ".join(POOL)
    for name in value:
        if name not in POOL:
            raise ConfigError(f"{source}: unknown deck {name!r}. Known decks: {known}")
    if len(value) != len(set(value)):
        raise ConfigError(f"{source}: decks lists a name more than once")
    return list(value)


def _tiny_loads(text: str) -> dict:
    """The subset of TOML this file uses, for Python without tomllib or tomli."""
    parser = _TinyToml(text)
    return parser.parse()


class _TinyToml:
    def __init__(self, text: str):
        self.text = text
        self.n = len(text)
        self.i = 0

    def parse(self) -> dict:
        data: dict = {}
        while True:
            self._skip()
            if self.i >= self.n:
                return data
            if self.text[self.i] == "[":
                raise ConfigError("tables are not used; put every setting at the top level")
            key = self._key()
            self._skip()
            if self.i >= self.n or self.text[self.i] != "=":
                raise ConfigError(f"expected '=' after {key}")
            self.i += 1
            self._skip()
            if key in data:
                raise ConfigError(f"duplicate setting {key}")
            data[key] = self._value()

    def _skip(self) -> None:
        while self.i < self.n:
            ch = self.text[self.i]
            if ch in " \t\r\n":
                self.i += 1
                continue
            if ch == "#":
                while self.i < self.n and self.text[self.i] != "\n":
                    self.i += 1
                continue
            return

    def _key(self) -> str:
        start = self.i
        while self.i < self.n and (self.text[self.i].isalnum() or self.text[self.i] in "_-"):
            self.i += 1
        if start == self.i:
            raise ConfigError(f"expected a setting name at {self.text[self.i:self.i + 20]!r}")
        return self.text[start:self.i]

    def _value(self):
        if self.i >= self.n:
            raise ConfigError("missing value")
        ch = self.text[self.i]
        if ch == '"':
            return self._string()
        if ch == "[":
            return self._array()
        if ch == "t" and self.text.startswith("true", self.i):
            self.i += 4
            return True
        if ch == "f" and self.text.startswith("false", self.i):
            self.i += 5
            return False
        return self._number()

    def _string(self) -> str:
        self.i += 1
        out = []
        while self.i < self.n:
            ch = self.text[self.i]
            if ch == '"':
                self.i += 1
                return "".join(out)
            if ch == "\\":
                self.i += 1
                if self.i >= self.n:
                    raise ConfigError("unfinished escape in string")
                esc = self.text[self.i]
                out.append({"n": "\n", "t": "\t", "r": "\r", "\\": "\\", '"': '"'}.get(esc, esc))
                self.i += 1
                continue
            if ch == "\n":
                raise ConfigError("unterminated string")
            out.append(ch)
            self.i += 1
        raise ConfigError("unterminated string")

    def _array(self) -> list:
        self.i += 1
        items = []
        while True:
            self._skip()
            if self.i < self.n and self.text[self.i] == "]":
                self.i += 1
                return items
            items.append(self._value())
            self._skip()
            if self.i < self.n and self.text[self.i] == ",":
                self.i += 1
                continue
            if self.i < self.n and self.text[self.i] == "]":
                self.i += 1
                return items
            raise ConfigError("expected ',' or ']' in a list")

    def _number(self):
        start = self.i
        if self.i < self.n and self.text[self.i] == "-":
            self.i += 1
        digits = start
        while self.i < self.n and self.text[self.i].isdigit():
            self.i += 1
        if self.i == digits or (self.text[digits] == "-" and self.i == digits + 1):
            raise ConfigError(f"expected a value at {self.text[start:start + 20]!r}")
        if self.i < self.n and self.text[self.i] == ".":
            self.i += 1
            while self.i < self.n and self.text[self.i].isdigit():
                self.i += 1
            return float(self.text[start:self.i])
        return int(self.text[start:self.i])


if __name__ == "__main__":
    main()
