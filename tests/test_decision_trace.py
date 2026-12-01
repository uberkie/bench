"""Action order, mana emptying, traces, and a greedy player on the adapter path.

Seed 1 of lightpaws used to put Pass at id 0, then one "Float mana: tap Plains"
per untapped land, and the first spell was often Gryff's Boon enchanting the
opponent's Phoenix Chick. The parenthetical number in that description was the
creature's object id (89), not the action id. "Attack with nothing" was id 0
in combat. A temperature-0 model walking the top of that list taps lands,
buffs the opponent, never attacks, and dies. Random draws uniformly from the
same list, so it is not stuck on that prefix.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mtgbench.actions import act
from mtgbench.decks import CHAIN_STEPS
from mtgbench.engine import Game
from mtgbench.players import OpenAIPlayer, OraclePlayer, ScriptedBot, _position_summary, _reply_from_choice
from mtgbench.runner import TraceLog, play_game


def test_creature_spells_are_offered_before_floats_and_before_opponent_auras():
    game = Game("lightpaws", sandbox=True)
    game.drop(0, "Plains")
    game.drop(0, "Plains")
    game.drop(1, "Phoenix Chick")
    game.add_hand(0, "Gryff's Boon")
    game.add_hand(0, "Light-Paws, Emperor's Voice")
    game.add_hand(0, "Plains")
    actions = game.legal_actions()
    names = [a.get("name") for a in actions]
    assert names[0] == "Light-Paws, Emperor's Voice"
    gryff = next(i for i, a in enumerate(actions) if a.get("name") == "Gryff's Boon")
    paws = next(i for i, a in enumerate(actions) if a.get("name") == "Light-Paws, Emperor's Voice")
    assert paws < gryff
    assert "opponent's Phoenix Chick" in actions[gryff].desc
    assert "object" in actions[gryff].desc
    floats = [i for i, a in enumerate(actions) if a.type == "mana"]
    assert floats and min(floats) > gryff
    assert actions[-1].type == "pass"
    # Two untapped Plains pay {1}{W} with an empty pool. Floating is not required.
    assert game.pool[0]["W"] == 0


def test_your_creature_is_listed_before_the_opponents_for_an_aura():
    game = Game("lightpaws", sandbox=True)
    paws = game.drop(0, "Light-Paws, Emperor's Voice")
    chick = game.drop(1, "Phoenix Chick")
    game.add_hand(0, "Gryff's Boon")
    game.add_hand(0, "Cartouche of Solidarity")
    game.give_mana(0, W=2)
    gryff = [a for a in game.legal_actions() if a.get("name") == "Gryff's Boon"]
    assert [a.get("target") for a in gryff] == [paws.uid, chick.uid]
    assert gryff[0].desc.startswith("Cast Gryff's Boon enchanting your ")
    assert "opponent's Phoenix Chick" in gryff[1].desc
    cartouche = [a for a in game.legal_actions() if a.get("name") == "Cartouche of Solidarity"]
    assert len(cartouche) == 1
    assert cartouche[0].get("target") == paws.uid


def test_floated_mana_survives_priority_and_empties_when_the_step_ends():
    game = Game("lightpaws", sandbox=True)
    game.drop(0, "Plains")
    game.drop(0, "Plains")
    game.add_hand(0, "Light-Paws, Emperor's Voice")
    game.add_hand(0, "Alseid of Life's Bounty")
    before = game.legal_actions()
    assert any(a.get("name") == "Alseid of Life's Bounty" for a in before)
    assert any(a.get("name") == "Light-Paws, Emperor's Voice" for a in before)
    game.apply(next(a for a in before if a.type == "mana"))
    assert game.pool[0]["W"] == 1
    assert game.phase == "main1"
    # The tapped Plains plus the other Plains and the floated white still cast Light-Paws.
    assert any(a.get("name") == "Light-Paws, Emperor's Voice" for a in game.legal_actions())
    game.apply(next(a for a in game.legal_actions() if a.type == "pass"))
    assert game.priority == 1
    assert game.pool[0]["W"] == 1
    game.apply(next(a for a in game.legal_actions() if a.type == "pass"))
    assert game.phase == "begin_combat"
    assert game.pool[0]["W"] == 0
    assert game.pool[1]["W"] == 0


def test_floated_mana_can_pay_a_spell_in_the_same_step():
    game = Game("lightpaws", sandbox=True)
    plains = game.drop(0, "Plains")
    game.add_hand(0, "Alseid of Life's Bounty")
    assert not any(a.get("name") == "Light-Paws, Emperor's Voice" for a in game.legal_actions())
    game.apply(next(a for a in game.legal_actions() if a.type == "mana"))
    assert plains.tapped
    assert game.pool[0]["W"] == 1
    cast = next(a for a in game.legal_actions() if a.get("name") == "Alseid of Life's Bounty")
    game.apply(cast)
    assert game.pool[0]["W"] == 0
    assert any(item.name == "Alseid of Life's Bounty" for item in game.stack)
    for _ in range(4):
        if any(o.name == "Alseid of Life's Bounty" for o in game.battlefield(0)):
            break
        game.apply(next(a for a in game.legal_actions() if a.type == "pass"))
    assert any(o.name == "Alseid of Life's Bounty" for o in game.battlefield(0))


def test_attack_with_nothing_is_last_when_a_creature_can_attack():
    game = Game("lightpaws", sandbox=True)
    paws = game.drop(0, "Light-Paws, Emperor's Voice")
    dancer = game.drop(0, "Kor Spiritdancer")
    game.phase = "declare_attackers"
    game.combat_locked = False
    game.active = 0
    game.priority = 0
    actions = game.legal_actions()
    assert actions[0].type == "attack"
    assert set(actions[0].get("attackers")) == {paws.uid, dancer.uid}
    assert actions[-1].desc == "Attack with nothing"
    assert actions[-1].get("attackers") == ()
    assert all(a.get("attackers") for a in actions[:-1])


def test_seed1_gryff_text_names_object_89_and_that_is_not_the_action_id():
    """The reported 'action id 89' is Phoenix Chick's object id on seed 1."""
    game = Game("lightpaws", seed=1, max_turns=12)
    bot = ScriptedBot()
    bot.game = game
    found = None
    for _ in range(900):
        if game.over or game.turn > 5:
            break
        actions = game.legal_actions()
        if not actions:
            break
        if game.actor == 1:
            game.apply(bot.choose(game.observation(1), actions))
            continue
        if (
            game.turn == 5
            and game.phase == "main1"
            and game.active == 0
            and not game.stack
            and any(a.get("name") == "Gryff's Boon" for a in actions)
        ):
            found = actions
            break
        if not game.mulligan_done:
            choice = next(a for a in actions if a.type in ("keep", "bottom"))
        elif game.phase == "declare_attackers" and not game.combat_locked:
            choice = next(a for a in actions if a.type == "attack" and not a.get("attackers"))
        elif game.phase == "declare_blockers" and not game.combat_locked:
            choice = next(a for a in actions if a.type == "block" and not a.get("blocks"))
        else:
            land = next((a for a in actions if a.type == "play_land"), None)
            choice = land or next(a for a in actions if a.type == "pass")
        game.apply(choice)
    assert found is not None
    gryff = next(i for i, a in enumerate(found) if "Gryff's Boon" in a.desc and "Phoenix Chick" in a.desc)
    paws = next(i for i, a in enumerate(found) if a.get("name") == "Light-Paws, Emperor's Voice")
    assert "opponent's Phoenix Chick, object 89" in found[gryff].desc
    assert gryff != 89
    assert paws < gryff
    assert found[gryff].get("target") == 89


def test_thinking_field_is_read_when_content_is_empty():
    assert _reply_from_choice({"message": {"content": "", "thinking": '{"action_id": 1}'}}) == '{"action_id": 1}'
    assert (
        _reply_from_choice({"message": {"content": "  "}, "thinking": "1"})
        == "1"
    )


def test_empty_reply_is_a_counted_fallback_and_not_action_zero():
    server, thread = _replies(
        [{"content": "", "finish_reason": "stop"}],
    )
    host, port = server.server_address
    player = OpenAIPlayer(
        model="fake",
        retries=0,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
        timeout=5,
        think=False,
    )
    actions = [act("cast", "Cast Light-Paws, Emperor's Voice", name="Light-Paws, Emperor's Voice"), act("pass", "Pass priority")]
    try:
        chosen = player.choose({"format": "Historic Bo1", "life": {"you": 20, "opponent": 20}, "hand": [], "mana_pool": {}}, actions)
    finally:
        _close(server, thread)
    assert chosen.type == "pass"
    assert player.illegal == 1
    assert player.fallbacks == 1
    assert player.empty_replies == 1
    assert player.last_decision["fallback"] is True
    assert player.last_decision["penalty"] is True
    assert player.last_decision["parsed_id"] is None
    assert player.last_decision["chosen"]["type"] == "pass"
    assert player.last_decision["empty_content"] is True
    body = server.bodies[0]
    assert body["reasoning_effort"] == "none"
    assert "summary" in json.loads(body["messages"][1]["content"])


def test_truncated_bare_integer_does_not_become_an_action_id():
    server, thread = _replies([{"content": "89", "finish_reason": "length"}])
    host, port = server.server_address
    player = OpenAIPlayer(
        model="fake",
        retries=0,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
        timeout=5,
    )
    actions = [
        act("pass", "Pass priority"),
        act("cast", "Cast something", name="Shock"),
    ]
    try:
        chosen = player.choose({"format": "Historic Bo1"}, actions)
    finally:
        _close(server, thread)
    assert chosen.type == "pass"
    assert player.truncated_replies == 1
    assert player.fallbacks == 1
    assert player.last_decision["parsed_id"] is None
    assert player.last_decision["truncated"] is True


def test_a_complete_action_object_is_accepted_when_the_budget_is_exhausted():
    server, thread = _replies([{"content": '{"action_id": 1}', "finish_reason": "length"}])
    host, port = server.server_address
    player = OpenAIPlayer(
        model="fake",
        retries=0,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
        timeout=5,
    )
    actions = [act("pass", "Pass priority"), act("play_land", "Play Plains", name="Plains")]
    try:
        chosen = player.choose({"format": "Historic Bo1"}, actions)
    finally:
        _close(server, thread)
    assert chosen.type == "play_land"
    assert player.fallbacks == 0
    assert player.truncated_replies == 0
    assert player.last_decision["parsed_id"] == 1


def test_attack_fallback_declares_no_attackers_when_the_reply_is_empty():
    server, thread = _replies([{"content": "", "finish_reason": "stop"}])
    host, port = server.server_address
    player = OpenAIPlayer(
        model="fake",
        retries=0,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
        timeout=5,
    )
    actions = [
        act("attack", "Attack with Light-Paws, Emperor's Voice", attackers=(1,)),
        act("attack", "Attack with nothing", attackers=()),
    ]
    try:
        chosen = player.choose({"format": "Historic Bo1"}, actions)
    finally:
        _close(server, thread)
    assert chosen.get("attackers") == ()
    assert player.fallbacks == 1


class _TraceServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, replies: list[dict]):
        super().__init__(("127.0.0.1", 0), _TraceHandler)
        self.replies = list(replies)
        self.bodies: list[dict] = []


class _TraceHandler(BaseHTTPRequestHandler):
    server: _TraceServer

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode() or "{}")
        self.server.bodies.append(body)
        reply = self.server.replies.pop(0) if self.server.replies else {"content": '{"action_id": 0}'}
        message = {"role": "assistant", "content": reply.get("content", "")}
        for key in ("reasoning", "reasoning_content", "thinking"):
            if key in reply:
                message[key] = reply[key]
        payload = {
            "choices": [
                {
                    "index": 0,
                    "message": message,
                    "finish_reason": reply.get("finish_reason", "stop"),
                }
            ]
        }
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _replies(replies: list[dict]) -> tuple[_TraceServer, threading.Thread]:
    server = _TraceServer(replies)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _close(server: ThreadingHTTPServer, thread: threading.Thread) -> None:
    server.shutdown()
    thread.join(timeout=5)
    server.server_close()


def _greedy_id(prompt: dict) -> int:
    actions = prompt.get("legal_actions") or []

    def text(action: dict) -> str:
        return str(action.get("description") or "")

    def first(pred) -> int | None:
        for action in actions:
            if pred(action):
                return int(action["id"])
        return None

    cast_paws = first(lambda a: a.get("type") == "cast" and text(a).startswith("Cast Light-Paws"))
    if cast_paws is not None:
        return cast_paws
    own_spell = first(lambda a: a.get("type") == "cast" and "opponent" not in text(a))
    if own_spell is not None:
        return own_spell
    land = first(lambda a: a.get("type") == "play_land")
    if land is not None:
        return land
    tutor = first(lambda a: a.get("type") == "choose" and not text(a).startswith("Decline"))
    if tutor is not None:
        return tutor
    attacks = [a for a in actions if a.get("type") == "attack" and text(a) != "Attack with nothing"]
    if attacks:
        return int(max(attacks, key=lambda a: text(a).count(","))["id"])
    block = first(lambda a: a.get("type") == "block" and "Block nothing" in text(a))
    if block is not None:
        return block
    keep = first(lambda a: a.get("type") == "keep")
    if keep is not None:
        return keep
    passed = first(lambda a: a.get("type") == "pass")
    if passed is not None:
        return passed
    bottom = first(lambda a: a.get("type") in {"bottom", "discard", "mulligan"})
    if bottom is not None:
        return bottom
    return int(actions[0]["id"])


class _GreedyServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _GreedyHandler)
        self.bodies: list[dict] = []


class _GreedyHandler(BaseHTTPRequestHandler):
    server: _GreedyServer

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode() or "{}")
        self.server.bodies.append(body)
        prompt = {}
        for message in body.get("messages") or []:
            if message.get("role") != "user":
                continue
            try:
                parsed = json.loads(message.get("content") or "")
            except json.JSONDecodeError:
                continue
            if parsed.get("legal_actions"):
                prompt = parsed
                break
        content = json.dumps({"action_id": _greedy_id(prompt)})
        payload = {
            "choices": [
                {"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}
            ]
        }
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def test_greedy_player_wins_lightpaws_through_the_adapter(tmp_path):
    server = _GreedyServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    player = OpenAIPlayer(
        model="greedy",
        retries=0,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
        timeout=10,
        think=False,
    )
    trace = tmp_path / "lightpaws.trace.jsonl"
    try:
        result = play_game("lightpaws", player, seed=1, max_turns=22, trace_path=trace)
    finally:
        _close(server, thread)

    assert result["steps_done"] == list(CHAIN_STEPS["lightpaws"])
    assert result["win"] is True
    assert result["total"] == 150
    assert result["fallbacks"] == 0
    assert result["illegal_penalties"] == 0
    assert player.fallbacks == 0
    saw_order = False
    saw_summary = False
    for body in server.bodies:
        user = next(message["content"] for message in body["messages"] if message["role"] == "user")
        prompt = json.loads(user)
        summary = prompt.get("summary") or {}
        actions = prompt.get("legal_actions") or []
        if summary.get("hand") and isinstance(summary["hand"][0], dict) and "mana_cost" in summary["hand"][0]:
            saw_summary = True
        paws = next((a for a in actions if str(a.get("description", "")).startswith("Cast Light-Paws")), None)
        floated = next((a for a in actions if a.get("type") == "mana" and str(a.get("description", "")).startswith("Float ")), None)
        gryff = next((a for a in actions if "opponent's Phoenix Chick" in str(a.get("description", ""))), None)
        if paws and floated and paws["id"] < floated["id"]:
            saw_order = True
        if paws and gryff:
            assert paws["id"] < gryff["id"]
        if gryff and floated:
            assert gryff["id"] < floated["id"]
    assert saw_summary
    assert saw_order
    lines = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    assert lines
    cast = next(line for line in lines if line["chosen"]["description"].startswith("Cast Light-Paws"))
    assert cast["fallback"] is False
    assert cast["parsed_id"] == cast["chosen_id"]
    assert cast["prompt"]["legal_actions"][cast["parsed_id"]]["description"].startswith("Cast Light-Paws")
    assert "mana_pool" in cast and "hand" in cast and "battlefield" in cast
    assert any("Float " in line["chosen"]["description"] for line in lines) is False


def test_puzzle_summary_includes_the_program_input_and_board():
    summary = _position_summary(
        {
            "format": "Turing puzzle (not Historic)",
            "phase": "encode",
            "program": "paint writes 1 and moves right",
            "input_to_encode": [0, 0],
            "start_head": 0,
            "start_state": "A",
            "board": ["Wheel of Sun and Moon"],
            "hand": ["Cleansing Beam"],
        }
    )
    assert summary["program"] == "paint writes 1 and moves right"
    assert summary["input_to_encode"] == [0, 0]
    assert summary["start_state"] == "A"
    assert summary["board"] == ["Wheel of Sun and Moon"]
    assert summary["hand"] == ["Cleansing Beam"]
    assert summary["phase"] == "encode"


def test_trace_clips_reply_text_and_stops_at_the_file_cap(tmp_path):
    path = tmp_path / "deck.trace.jsonl"
    log = TraceLog(path, text_limit=20, file_limit=10_000)
    try:
        log.write(
            {
                "raw_content": "c" * 80,
                "raw_reasoning": "r" * 80,
                "attempts": [{"content": "a" * 80, "reasoning": "short"}],
            }
        )
    finally:
        log.close()
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["raw_content"].endswith("...[truncated]")
    assert len(saved["raw_content"]) < 80
    assert saved["attempts"][0]["content"].endswith("...[truncated]")
    assert saved["attempts"][0]["reasoning"] == "short"

    capped = tmp_path / "capped.trace.jsonl"
    small = TraceLog(capped, file_limit=40)
    try:
        small.write({"n": 1})
        small.write({"n": 2, "pad": "x" * 80})
    finally:
        small.close()
    lines = [line for line in capped.read_text(encoding="utf-8").splitlines() if line]
    assert len(lines) == 1
    assert json.loads(lines[0])["n"] == 1


def test_trace_open_failure_still_finishes_the_game(tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("x", encoding="utf-8")
    result = play_game(
        "lightpaws",
        OraclePlayer(),
        seed=1,
        max_turns=1,
        trace_path=blocker / "lightpaws.trace.jsonl",
    )
    assert result["deck"] == "lightpaws"
    assert "total" in result


def test_a_second_trace_waits_and_then_replaces_the_file(tmp_path):
    import os
    import subprocess
    import sys
    import time
    from pathlib import Path

    path = tmp_path / "shared.trace.jsonl"
    held = TraceLog(path)
    held.write({"owner": "first"})
    env = dict(os.environ)
    env["BENCH_SRC"] = str(Path(__file__).resolve().parents[1] / "src")
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import os, sys\n"
            "sys.path.insert(0, os.environ['BENCH_SRC'])\n"
            "from mtgbench.runner import TraceLog\n"
            "log = TraceLog(sys.argv[1])\n"
            "log.write({'owner': 'second'})\n"
            "log.close()\n",
            str(path),
        ],
        env=env,
    )
    try:
        time.sleep(0.3)
        assert child.poll() is None
        assert '"first"' in path.read_text(encoding="utf-8")
    finally:
        held.close()
    assert child.wait(timeout=5) == 0
    text = path.read_text(encoding="utf-8")
    assert '"second"' in text
    assert '"first"' not in text


def test_reused_player_counts_only_this_run():
    server = _GreedyServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    player = OpenAIPlayer(
        model="greedy",
        retries=0,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
        timeout=10,
        think=False,
    )
    player.fallbacks = 4
    player.illegal = 4
    player.retries_used = 9
    player.empty_replies = 3
    player.truncated_replies = 2
    try:
        result = play_game("lightpaws", player, seed=1, max_turns=2)
    finally:
        _close(server, thread)
    assert result["fallbacks"] == 0
    assert result["retries"] == 0
    assert result["empty_replies"] == 0
    assert result["truncated_replies"] == 0
    assert result["illegal_penalties"] == 0
    assert player.fallbacks == 4
