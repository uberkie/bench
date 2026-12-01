"""Model replies: action ids, think blocks, and an empty content field."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mtgbench.actions import act
from mtgbench.players import (
    OpenAIPlayer,
    _action_instructions,
    _failure_reason,
    _reply_from_choice,
    parse_model_action,
)


def _actions():
    return [act("pass", "Pass priority"), act("play_land", "Play Plains", name="Plains")]


def test_prompt_ids_match_the_parser():
    actions = _actions()
    text = _action_instructions("Historic Bo1", len(actions))
    assert "Ids start at 0" in text
    assert "Legal action ids: 0, 1" in text
    puzzle = _action_instructions("Turing machine", len(actions))
    assert "Ids start at 0" in puzzle
    assert "Legal action ids: 0, 1" in puzzle
    for index, action in enumerate(actions):
        for body in (
            {"action_id": index},
            {"action_id": str(index)},
            {"action_id": f" {index} "},
            {"action_id": float(index)},
        ):
            choice = parse_model_action(json.dumps(body), actions)
            assert choice.action is action
            assert choice.illegal_id is None


def test_logged_json_is_legal_only_for_an_id_that_exists():
    logged = '{"action_id": 1}'
    actions = _actions()
    assert parse_model_action(logged, actions).action is actions[1]

    only_pass = [actions[0]]
    choice = parse_model_action(logged, only_pass)
    assert choice.action is None
    assert choice.illegal_id == 1
    reason = _failure_reason(logged, only_pass, choice.illegal_id)
    assert "action_id 1 is not legal" in reason
    assert "Legal action ids: 0" in reason
    assert "could not parse" not in reason


def test_parser_accepts_fenced_nested_and_surrounding_json():
    actions = _actions()
    samples = [
        '```json\n{"action_id": "1"}\n```',
        '```\n{"action_id": 1}\n```',
        'I choose {"action_id": 1} because it plays the land.',
        '{\n  "action_id": "1"\n}\n',
        '{"action_id": 1, "note": {"x": 2}}',
        '{"wrapper": {"action_id": 1}}',
        '{"action_id": 1,}',
    ]
    for sample in samples:
        choice = parse_model_action(sample, actions)
        assert choice.action is actions[1], sample


def test_think_tags_are_stripped_before_the_answer():
    actions = _actions()
    hidden = '<think>maybe {"action_id": 0} or {not json}</think>\n{"action_id": 1}'
    assert parse_model_action(hidden, actions).action is actions[1]
    assert parse_model_action("<think>hmm</think>\n1", actions).action is actions[1]
    assert parse_model_action('<THINK>{"action_id": 0}</THINK>{"action_id": "1"}', actions).action is actions[1]
    # The answer can live entirely inside the trace.
    assert parse_model_action('<think>{"action_id": 1}</think>', actions).action is actions[1]
    assert parse_model_action('<think>still going {"action_id": 1}', actions).action is actions[1]


def test_bare_integer_and_rejects_a_boolean():
    actions = _actions()
    assert parse_model_action("1", actions).action is actions[1]
    assert parse_model_action("  0\n", actions).action is actions[0]
    assert parse_model_action("```\n1\n```", actions).action is actions[1]
    choice = parse_model_action('{"action_id": true}', actions)
    assert choice.action is None
    assert choice.illegal_id is None
    # 1.5 is not action 1. A whole-number float still is.
    assert parse_model_action('{"action_id": 1.5}', actions).action is None
    assert parse_model_action('{"action_id": 1.0}', actions).action is actions[1]
    reason = _failure_reason("nope", actions, None)
    assert "could not parse a legal action id from: 'nope'" in reason
    assert "Legal action ids: 0, 1" in reason


def test_empty_content_falls_back_to_reasoning_fields():
    assert _reply_from_choice({"message": {"content": "", "reasoning": '{"action_id": 1}'}}) == '{"action_id": 1}'
    assert _reply_from_choice({"message": {"content": "   ", "reasoning_content": "1"}}) == "1"
    assert _reply_from_choice({"message": {"content": None, "reasoning": "<think>x</think>1"}}) == "<think>x</think>1"
    # A real answer in content wins over a different id in the trace.
    kept = _reply_from_choice(
        {"message": {"content": '{"action_id": 0}', "reasoning": '{"action_id": 1}'}}
    )
    assert kept == '{"action_id": 0}'
    assert _reply_from_choice({"message": {"content": ""}, "reasoning_content": '{"action_id": 1}'}) == '{"action_id": 1}'
    assert _reply_from_choice({"message": {"role": "assistant", "content": ""}}) == ""


class _ReplyServer(ThreadingHTTPServer):
    allow_reuse_address = True

    def __init__(self, replies: list[dict]):
        super().__init__(("127.0.0.1", 0), _ReplyHandler)
        self.replies = list(replies)
        self.bodies: list[dict] = []


class _ReplyHandler(BaseHTTPRequestHandler):
    server: _ReplyServer

    def log_message(self, fmt: str, *args) -> None:
        return

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(length).decode() or "{}")
        self.server.bodies.append(body)
        message = self.server.replies.pop(0) if self.server.replies else {"content": '{"action_id": 0}'}
        payload = {
            "choices": [{"index": 0, "message": {"role": "assistant", **message}, "finish_reason": "stop"}]
        }
        data = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _serve(replies: list[dict]) -> tuple[_ReplyServer, threading.Thread]:
    server = _ReplyServer(replies)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _close(server: _ReplyServer, thread: threading.Thread) -> None:
    server.shutdown()
    thread.join(timeout=5)
    server.server_close()


def test_player_reads_reasoning_when_content_is_empty_and_sends_max_tokens():
    server, thread = _serve([{"content": "", "reasoning": "<think>land</think>{\"action_id\": 1}"}])
    host, port = server.server_address
    player = OpenAIPlayer(
        model="fake-model",
        retries=0,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
        timeout=5,
        think=True,
    )
    try:
        action = player.choose({"format": "Historic Bo1"}, _actions())
    finally:
        _close(server, thread)
    assert action.type == "play_land"
    assert player.illegal == 0
    body = server.bodies[0]
    assert body["max_tokens"] == 4096
    assert "reasoning_effort" not in body
    user = body["messages"][1]["content"]
    assert "Ids start at 0" in user
    assert '"id": 0' in user
    assert '"id": 1' in user
    assert "Ids start at 0" in body["messages"][0]["content"]


def test_illegal_id_retry_lists_legal_ids_and_think_false_sets_reasoning_effort(capsys):
    server, thread = _serve(
        [
            {"content": '{"action_id": 1}'},
            {"content": "", "reasoning_content": "0"},
        ]
    )
    host, port = server.server_address
    player = OpenAIPlayer(
        model="fake-model",
        retries=1,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
        timeout=5,
        max_tokens=128,
        think=False,
        announce=True,
    )
    try:
        action = player.choose({"format": "Historic Bo1"}, [act("pass", "Pass priority")])
    finally:
        _close(server, thread)
    assert action.type == "pass"
    assert player.illegal == 0
    assert server.bodies[0]["max_tokens"] == 128
    assert server.bodies[0]["reasoning_effort"] == "none"
    assert server.bodies[1]["reasoning_effort"] == "none"
    retry = server.bodies[1]["messages"][-1]["content"]
    assert "action_id 1 is not legal" in retry
    assert "Legal action ids: 0" in retry
    err = capsys.readouterr().err
    assert "retry:" in err
    assert "Legal action ids: 0" in err


def test_one_top_level_id_wins_and_two_ids_are_rejected():
    actions = _actions()
    assert parse_model_action('{"action_id": 1} {"action_id": 1}', actions).action is actions[1]
    # A nested id is an explanation. The object's own action_id is the answer.
    assert parse_model_action('{"action_id": 1, "alt": {"action_id": 0}}', actions).action is actions[1]
    text = '{"action_id": 0} later {"action_id": 1}'
    choice = parse_model_action(text, actions)
    assert choice.action is None
    assert choice.illegal_id is None
    assert choice.ambiguous == (0, 1)
    reason = _failure_reason(text, actions, None, choice.ambiguous)
    assert "more than one action_id (0, 1)" in reason
    assert "Legal action ids: 0, 1" in reason


def test_huge_or_deep_replies_do_not_escape():
    actions = _actions()
    huge = '{"action_id": "' + ("9" * 5000) + '"}'
    assert parse_model_action(huge, actions).action is None
    huge_number = '{"action_id": ' + ("9" * 5000) + "}"
    assert parse_model_action(huge_number, actions).action is None
    deep = '{"a":' * 2000 + "1" + "}" * 2000
    assert parse_model_action(deep, actions).action is None
    nested = '{"action_id": 1}'
    for _ in range(40):
        nested = '{"wrap": ' + nested + "}"
    # The walk stops before this depth. One flat action_id is still the answer.
    assert parse_model_action(nested, actions).action is actions[1]


def test_recursion_error_is_an_invalid_reply(monkeypatch):
    def boom(_text: str) -> list[int]:
        raise RecursionError

    monkeypatch.setattr("mtgbench.players._json_action_ids", boom)
    choice = parse_model_action('{"action_id": 1}', _actions())
    assert choice.action is None
    assert choice.illegal_id is None


def _decide_server(decide):
    class Server(ThreadingHTTPServer):
        allow_reuse_address = True

        def __init__(self):
            super().__init__(("127.0.0.1", 0), Handler)
            self.bodies: list[dict] = []
            self.decide = decide

    class Handler(BaseHTTPRequestHandler):
        server: Server

        def log_message(self, fmt: str, *args) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(length).decode() or "{}")
            self.server.bodies.append(body)
            code, payload = self.server.decide(body)
            data = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = Server()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def _completion(content: str) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": content}}]}


def test_rejected_max_tokens_switches_to_max_completion_tokens():
    def decide(body: dict):
        if "max_tokens" in body:
            detail = {
                "error": {
                    "message": "Unsupported parameter: 'max_tokens' is not supported with this model. Use 'max_completion_tokens' instead.",
                }
            }
            return 400, detail
        return 200, _completion('{"action_id": 0}')

    server, thread = _decide_server(decide)
    host, port = server.server_address
    player = OpenAIPlayer(
        model="reasoner",
        retries=0,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
        timeout=5,
        think=True,
    )
    try:
        player.preflight()
        action = player.choose({"format": "Historic Bo1"}, [act("pass", "Pass priority")])
    finally:
        _close(server, thread)
    assert action.type == "pass"
    assert server.bodies[0]["max_tokens"] == 1
    assert "max_completion_tokens" not in server.bodies[0]
    assert server.bodies[1]["max_completion_tokens"] == 1
    assert "max_tokens" not in server.bodies[1]
    assert server.bodies[2]["max_completion_tokens"] == 4096
    assert "reasoning_effort" not in server.bodies[2]


def test_rejected_reasoning_effort_is_omitted_on_the_retry(capsys):
    def decide(body: dict):
        if "reasoning_effort" in body:
            return 400, {"error": {"message": "Unsupported parameter: reasoning_effort"}}
        return 200, _completion('{"action_id": 0}')

    server, thread = _decide_server(decide)
    host, port = server.server_address
    player = OpenAIPlayer(
        model="plain",
        retries=0,
        base_url=f"http://{host}:{port}/v1",
        api_key="test-key",
        timeout=5,
        think=False,
        max_tokens=64,
    )
    try:
        first = player.choose({"format": "Historic Bo1"}, [act("pass", "Pass priority")])
        second = player.choose({"format": "Historic Bo1"}, [act("pass", "Pass priority")])
    finally:
        _close(server, thread)
    assert first.type == "pass"
    assert second.type == "pass"
    assert server.bodies[0]["reasoning_effort"] == "none"
    assert server.bodies[0]["max_tokens"] == 64
    assert "reasoning_effort" not in server.bodies[1]
    assert "reasoning_effort" not in server.bodies[2]
    err = capsys.readouterr().err
    assert "endpoint rejected reasoning_effort" in err
