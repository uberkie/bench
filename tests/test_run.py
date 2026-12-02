"""bench.toml loading and an oracle run through run.py."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import run
from run import ConfigError, _tiny_loads, load_config, loads


ROOT = Path(__file__).resolve().parents[1]


def test_committed_bench_toml_has_the_documented_defaults():
    cfg = load_config(ROOT / "bench.toml")
    assert cfg.player == "openai"
    assert cfg.base_url == "http://localhost:11434/v1"
    assert cfg.api_key == "local"
    assert cfg.model == "inkling-mini"
    assert cfg.timeout == 300
    assert cfg.max_tokens == 4096
    assert cfg.think is False
    assert cfg.seed == 1
    assert cfg.max_turns == 22
    assert cfg.decks == ["lightpaws"]
    assert cfg.run_turing is True
    assert cfg.out_dir == "results"
    assert cfg.verbose is False
    assert cfg.trace is True
    assert cfg.start_level == 1
    assert cfg.max_level == 5


def test_tiny_parser_matches_the_stdlib_on_the_committed_file():
    text = (ROOT / "bench.toml").read_text(encoding="utf-8")
    assert _tiny_loads(text) == loads(text)


def test_validation_rejects_whitespace_and_unknown_decks(tmp_path: Path):
    space = tmp_path / "space.toml"
    space.write_text('model = "inkling mini"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="model must not contain whitespace"):
        load_config(space)

    broken = tmp_path / "newline.toml"
    broken.write_text('model = "inkling\\nmini"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="model must not contain whitespace"):
        load_config(broken)

    url = tmp_path / "url.toml"
    url.write_text('base_url = "http://localhost:11434/v1 "\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="base_url must not contain whitespace"):
        load_config(url)

    deck = tmp_path / "deck.toml"
    deck.write_text('decks = ["burn"]\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="unknown deck 'burn'"):
        load_config(deck)


def test_max_tokens_and_think_are_validated(tmp_path: Path):
    zero = tmp_path / "zero.toml"
    zero.write_text("max_tokens = 0\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="max_tokens must be at least 1"):
        load_config(zero)

    negative = tmp_path / "negative.toml"
    negative.write_text("max_tokens = -5\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="max_tokens must be at least 1"):
        load_config(negative)

    flag = tmp_path / "flag.toml"
    flag.write_text("max_tokens = true\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="max_tokens must be an integer"):
        load_config(flag)

    word = tmp_path / "word.toml"
    word.write_text('think = "false"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="think must be true or false"):
        load_config(word)

    omitted = tmp_path / "omit.toml"
    omitted.write_text('player = "oracle"\n', encoding="utf-8")
    cfg = load_config(omitted)
    assert cfg.max_tokens == 4096
    assert cfg.think is True
    assert cfg.trace is True

    word = tmp_path / "trace.toml"
    word.write_text('trace = "true"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="trace must be true or false"):
        load_config(word)


def test_levels_are_validated(tmp_path: Path):
    low = tmp_path / "low.toml"
    low.write_text("start_level = 0\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="start_level must be from 1 to 5"):
        load_config(low)

    high = tmp_path / "high.toml"
    high.write_text("max_level = 6\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="max_level must be from 1 to 5"):
        load_config(high)

    backwards = tmp_path / "backwards.toml"
    backwards.write_text("start_level = 4\nmax_level = 2\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="start_level 4 is above max_level 2"):
        load_config(backwards)

    word = tmp_path / "word.toml"
    word.write_text('max_level = "5"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="max_level must be an integer"):
        load_config(word)

    omitted = tmp_path / "omit.toml"
    omitted.write_text('player = "oracle"\n', encoding="utf-8")
    cfg = load_config(omitted)
    assert cfg.start_level == 1
    assert cfg.max_level == 5


def test_flags_are_rejected(capsys):
    with pytest.raises(SystemExit) as caught:
        run.main(["--player", "oracle"])
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert "no flags" in err
    assert "bench.toml" in err


def test_oracle_run_prints_config_progress_and_a_summary(tmp_path: Path, capsys):
    path = tmp_path / "oracle.toml"
    out = tmp_path / "out"
    path.write_text(
        "\n".join(
            [
                'player = "oracle"',
                "seed = 1",
                "max_turns = 2",
                'decks = ["lightpaws"]',
                "run_turing = true",
                f'out_dir = "{out}"',
                "verbose = false",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    run.main([str(path)])
    captured = capsys.readouterr()
    assert f"config {path}" in captured.out
    assert "player = oracle" in captured.out
    assert "decks = lightpaws" in captured.out
    assert "run_turing = true" in captured.out
    assert "total" in captured.out
    assert "play deck=lightpaws seed=1 player=oracle" in captured.err
    assert "turn 0 life " in captured.err
    assert "call " in captured.err
    assert "turing step 1 phase=" in captured.err
    assert "trace = true" in captured.out
    assert "fallbacks=0" in captured.out
    assert "penalties=0" in captured.out
    game = json.loads((out / "lightpaws.json").read_text(encoding="utf-8"))
    puzzle = json.loads((out / "turing.json").read_text(encoding="utf-8"))
    assert game["deck"] == "lightpaws"
    assert puzzle["forty_two"] is True
    assert puzzle["total"] == 147
    traced = (out / "lightpaws.trace.jsonl").read_text(encoding="utf-8").splitlines()
    assert traced
    first = json.loads(traced[0])
    for key in ("turn", "phase", "hand", "battlefield", "mana_pool", "life", "legal_actions", "chosen", "parsed_id", "fallback", "penalty", "retry"):
        assert key in first
    assert first["fallback"] is False
    assert first["legal_actions"][0]["id"] == 0
    assert json.loads((out / "turing.trace.jsonl").read_text(encoding="utf-8").splitlines()[0])["chosen"]
