"""The OpenAI-compatible adapter, driven by a local fake chat server."""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from mtgbench.actions import act
from mtgbench.players import OpenAIPlayer
from mtgbench.runner import play_game
from mtgbench.turing import play_turing

BAD_REPLIES = (
    "this is not json",
    '{"action_id": -1}',
    '{"nope": true}',
)


class _ChatServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.calls = 0
        self.bad_left = len(BAD_REPLIES)
        self.models: list[str] = []
        self.paths: list[str] = []
        self.authorizations: list[str] = []
        self.contents: list[str] = []


class _Handler(BaseHTTPRequestHandler):
    server: _ChatServer

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length)
        body = json.loads(raw.decode() or "{}")
        self.server.calls += 1
        self.server.paths.append(self.path)
        self.server.authorizations.append(self.headers.get("Authorization") or "")
        self.server.models.append(body.get("model") or "")
        if self.server.bad_left > 0:
            content = BAD_REPLIES[-self.server.bad_left]
            self.server.bad_left -= 1
        else:
            content = json.dumps({"action_id": _preferred_action(body)})
        self.server.contents.append(content)
        payload = {
            "id": "chatcmpl-test",
            "object": "chat.completion",
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content}, "finish_reason": "stop"}],
        }
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _preferred_action(body: dict) -> int:
    actions = []
    for message in body.get("messages") or []:
        if message.get("role") != "user":
            continue
        try:
            parsed = json.loads(message.get("content") or "")
        except json.JSONDecodeError:
            continue
        if parsed.get("legal_actions"):
            actions = parsed["legal_actions"]
    for action in actions:
        if action.get("type") in {"pass", "keep"} or "Pass priority" in action.get("description", "") or action.get("description") == "Keep this hand":
            return int(action["id"])
    return 0


def _serve() -> tuple[_ChatServer, threading.Thread]:
    server = _ChatServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _player(server: _ChatServer) -> OpenAIPlayer:
    host, port = server.server_address
    return OpenAIPlayer(
        model="fake-model",
        retries=2,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
    )


def test_adapter_plays_a_full_game_and_penalizes_malformed_replies():
    server, thread = _serve()
    try:
        player = _player(server)
        result = play_game("lightpaws", player, seed=1, max_turns=4)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    assert server.calls > 12
    assert all(path.endswith("/chat/completions") for path in server.paths)
    assert set(server.models) == {"fake-model"}
    assert set(server.authorizations) == {"Bearer test-key"}
    assert server.contents[:3] == list(BAD_REPLIES)
    assert result["player"] == "OpenAIPlayer"
    assert result["illegal_penalties"] == 1
    assert result["illegal_points"] == -5
    assert result["over"] if "over" in result else result["win_reason"]
    assert result["turns"] >= 2
    phases = {event["phase"] for event in result["transcript"]}
    assert "mulligan" in phases
    assert "main1" in phases
    assert any("Keep" in event["message"] or "Mulligan" in event["message"] for event in result["transcript"])
    # The exhausted retry is one penalty, not one per malformed body.
    assert player.illegal == 1
    assert result["total"] == result["step_points"] + result["win_points"] - 5


def test_adapter_plays_turing_halt_and_forty_two_stages():
    server, thread = _serve()
    try:
        player = _player(server)
        result = play_turing(player, seed=1)
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()

    assert server.calls >= 3
    assert server.contents[:3] == list(BAD_REPLIES)
    assert player.illegal == 1
    assert result["illegal_penalties"] == 1
    assert result["illegal_points"] == -5
    assert result["program_id"] == "paint"
    assert any(line.startswith("machine") for line in result["log"])
    assert "prediction_rewards" in result
    assert "model_visible_prediction_rewards" in result
    assert "forty_two" in result
    assert result["steps_taken"] >= 3
    # Action 0 on the forty-two menu is skip, so the fake model does not claim 42.
    assert result["forty_two"] is False
    assert result["total"] == (
        result["assembly_points"]
        + result["encode_points"]
        + result["output_points"]
        + result["prediction_points"]
        + result["forty_two_points"]
        - 5
    )


def _status_server(code: int, body: bytes) -> tuple[ThreadingHTTPServer, threading.Thread]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _close(server: ThreadingHTTPServer, thread: threading.Thread) -> None:
    server.shutdown()
    thread.join(timeout=5)
    server.server_close()


def test_timeout_comes_from_the_constructor():
    player = OpenAIPlayer(api_key="local", base_url="http://127.0.0.1:9/v1")
    assert player.timeout == 300
    assert player.model == "inkling-mini"
    assert player.max_tokens == 4096
    assert player.think is True
    player = OpenAIPlayer(api_key="local", base_url="http://127.0.0.1:9/v1", timeout=12.5, model="other")
    assert player.timeout == 12.5
    assert player.model == "other"


def test_preflight_reports_http_status_and_body(capsys):
    body = b'{"error":"model inkling-mini not found"}'
    server, thread = _status_server(404, body)
    host, port = server.server_address
    player = OpenAIPlayer(model="inkling-mini", base_url=f"http://{host}:{port}/v1", api_key="local", timeout=5)
    try:
        with pytest.raises(SystemExit) as caught:
            player.preflight()
    finally:
        _close(server, thread)
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert "loading model, first call may take a minute" in err
    assert "HTTP 404" in err
    assert "model inkling-mini not found" in err

    server, thread = _status_server(405, b"method not allowed")
    host, port = server.server_address
    player = OpenAIPlayer(model="inkling-mini", base_url=f"http://{host}:{port}/v1", api_key="local", timeout=5)
    try:
        with pytest.raises(SystemExit) as caught:
            player.preflight()
    finally:
        _close(server, thread)
    err = capsys.readouterr().err
    assert caught.value.code == 2
    assert "HTTP 405" in err
    assert "method not allowed" in err


def test_preflight_reports_an_unreachable_server(capsys):
    player = OpenAIPlayer(model="inkling-mini", base_url="http://127.0.0.1:9/v1", api_key="local", timeout=2)
    with pytest.raises(SystemExit) as caught:
        player.preflight()
    assert caught.value.code == 2
    err = capsys.readouterr().err
    assert "openai preflight failed:" in err
    assert "loading model, first call may take a minute" in err


def test_request_timeout_is_reported(capsys):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            self.rfile.read(length)
            time.sleep(2)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    player = OpenAIPlayer(
        model="slow",
        base_url=f"http://{host}:{port}/v1",
        api_key="local",
        timeout=0.2,
        retries=0,
        announce=True,
    )
    try:
        with pytest.raises(SystemExit) as caught:
            player.preflight()
        assert caught.value.code == 2
        player.choose({"format": "Historic Bo1"}, [act("pass", "Pass priority")])
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()
    err = capsys.readouterr().err
    assert "timed out after 0.2s" in err
    assert "penalty:" in err


def test_verbose_prints_raw_replies_and_retries(capsys):
    server, thread = _serve()
    try:
        player = _player(server)
        player.announce = True
        player.verbose = True
        player.choose({"format": "Historic Bo1"}, [act("pass", "Pass priority")])
    finally:
        _close(server, thread)
    err = capsys.readouterr().err
    assert err.count("retry:") == 2
    assert "model raw" in err
    assert "this is not json" in err
    assert "penalty:" in err
    assert "Pass priority" in err
