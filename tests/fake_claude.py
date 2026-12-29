"""시험용 가짜 Claude 서버. 진짜 SDK가 127.0.0.1로 붙어 스트림을 받는다.

정해진 각본대로 답할 뿐 판단은 하지 않는다. 대신 진짜 API처럼 요청 형식을 검사해서, 동작 결과를 빠뜨리거나
짝이 맞지 않으면 400으로 거절한다.
"""

from __future__ import annotations

import itertools
import json
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

Brain = Callable[[list[dict]], list[dict]]
ASIDE = "The user has just said: "


def say(text: str) -> dict:
    return {"type": "text", "text": text}


def think() -> dict:
    return {"type": "thinking", "thinking": "", "signature": "sig"}


def use(tool: str, **args) -> dict:
    block = {"type": "tool_use", "name": tool, "input": args}
    if tool not in ("watch", "annotate", "ask_user", "wait_ready", "handwrite", "draw", "fill",
                    "react", "follow", "play", "observe", "study_video", "narrate", "paste", "copy_text", "bring_window", "place",
                    "guide", "label", "seek", "tally", "read_sheet", "edit_sheet", "list_files", "arrange_files"):
        block["toolset_name"] = "computer"
    return block


def plain(message: dict) -> dict:
    """글로만 된 내용도 블록 목록으로 맞춘다."""
    content = message["content"]
    return message if isinstance(content, list) else {**message, "content": [{"type": "text", "text": content}]}


def problem(messages: list[dict]) -> str:
    """진짜 API가 거절할 대화면 이유를 돌려준다."""
    if messages[-1]["role"] != "user":
        return "conversation must end with a user message"
    for index, message in enumerate(messages):
        content = message["content"]
        if any(b["type"] == "text" and not b["text"].strip() for b in content):
            return f"messages.{index}: text content blocks must be non-empty"
        if message["role"] != "assistant":
            continue
        if content[-1]["type"] == "thinking":
            return f"messages.{index}: the final block in an assistant message cannot be thinking"
        calls = {b["id"]: b for b in content if b["type"] == "tool_use"}
        answers = messages[index + 1]["content"] if index + 1 < len(messages) else []
        results = list(itertools.takewhile(lambda b: b["type"] == "tool_result", answers))
        if {r["tool_use_id"] for r in results} != set(calls):
            return f"messages.{index}: tool_use ids were found without tool_result blocks immediately after"
        for result in results:
            if result.get("toolset_name") != calls[result["tool_use_id"]].get("toolset_name"):
                return f"messages.{index + 1}: toolset_name does not match the tool_use block"
            if result.get("is_error") and not isinstance(result["content"], str) and any(
                    part["type"] != "text" for part in result["content"]):
                return f'messages.{index + 1}: all content must be type "text" if "is_error" is true'
    return ""


class FakeClaude:
    def __init__(self, brain: Brain, first_token: float = 0.05, per_block: float = 0.01, prefix: str = ""):
        self.prefix = prefix  # Claude Code를 거치면 도구 이름 앞에 붙는 것
        self.headers: list[dict] = []
        self.brain, self.first_token, self.per_block = brain, first_token, per_block
        self.requests: list[dict] = []  # 받은 요청 본문
        self.history: dict[str, list[dict]] = {}  # 답변 id -> 그때까지의 대화
        self.conversations: list[list[dict]] = []  # 요청마다 서버가 이해한 전체 대화
        self.rejected: list[str] = []
        self.fail_with: list[tuple[int, str]] = []  # 다음 요청에 돌려줄 오류
        self.asides: list[str] = []  # 도중에 한 말의 뜻을 묻는 질문. 위의 기록에는 넣지 않는다
        self.sort = lambda words: "B"  # 그 물음에 답하는 글자
        self._ids = itertools.count(1)
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                fake.headers.append({name.lower(): value for name, value in self.headers.items()})
                try:
                    fake._answer(self, body)
                except (ConnectionError, OSError):
                    pass  # 클라이언트가 스트림을 끊었다

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _answer(self, http, body: dict) -> None:
        last = next((str(plain(each)["content"][-1].get("text", "")) for each in reversed(body["messages"])
                     if each["role"] != "system"), "")
        if ASIDE in last:
            words = last.split(ASIDE)[1].split("\n")[0]
            self.asides.append(last)
            reply = [say("N" if words == "(nothing yet)" else self.sort(words))]
            return self._send(http, body, f"msg_{next(self._ids)}", reply)
        self.requests.append(body)
        thread = body.get("thread") or {"type": "create"}
        messages = [*self.history.get(thread.get("previous_message_id"), []), *map(plain, body["messages"])]
        messages = [message for message in messages if message["role"] != "system"]
        self.conversations.append(messages)
        if self.fail_with:
            return self._error(http, *self.fail_with.pop(0))
        if reason := problem(messages):
            self.rejected.append(reason)
            return self._error(http, 400, reason)

        blocks = self.brain(messages)
        reply_id = f"msg_{next(self._ids)}"
        for block in blocks:
            if block["type"] == "tool_use":
                block["id"] = f"toolu_{next(self._ids)}"
                if self.prefix:
                    block["name"] = self.prefix + block["name"]
                    block.pop("toolset_name", None)
        self._send(http, body, reply_id, blocks)
        self.history[reply_id] = [*messages, {"role": "assistant", "content": blocks}]

    def _send(self, http, body: dict, reply_id: str, blocks: list[dict]) -> None:
        if body.get("stream"):
            self._stream(http, body, reply_id, blocks)
        else:
            text = json.dumps(self._message(body, reply_id, blocks)).encode()
            http.send_response(200)
            http.send_header("Content-Type", "application/json")
            http.send_header("Content-Length", str(len(text)))
            http.end_headers()
            http.wfile.write(text)

    def _message(self, body: dict, reply_id: str, blocks: list[dict]) -> dict:
        stop = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
        return {"id": reply_id, "type": "message", "role": "assistant", "model": body["model"], "content": blocks,
                "stop_reason": stop if blocks else None, "stop_sequence": None,
                "usage": {"input_tokens": 100, "output_tokens": 20, "cache_creation_input_tokens": 1500,
                          "cache_read_input_tokens": 5000}}

    def _error(self, http, status: int, reason: str) -> None:
        kind = {400: "invalid_request_error", 401: "authentication_error", 429: "rate_limit_error"}[status]
        text = json.dumps({"type": "error", "error": {"type": kind, "message": reason}}).encode()
        http.send_response(status)
        http.send_header("Content-Type", "application/json")
        http.send_header("Content-Length", str(len(text)))
        http.send_header("x-should-retry", "false")
        http.end_headers()
        http.wfile.write(text)

    def _stream(self, http, body: dict, reply_id: str, blocks: list[dict]) -> None:
        http.send_response(200)
        http.send_header("Content-Type", "text/event-stream")
        http.send_header("Connection", "close")
        http.end_headers()

        def send(kind: str, **data) -> None:
            http.wfile.write(f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode())
            http.wfile.flush()

        time.sleep(self.first_token)
        send("message_start", message=self._message(body, reply_id, []))
        for index, block in enumerate(blocks):
            time.sleep(self.per_block)
            if block["type"] == "text":
                send("content_block_start", index=index, content_block={"type": "text", "text": ""})
                send("content_block_delta", index=index, delta={"type": "text_delta", "text": block["text"]})
            elif block["type"] == "thinking":
                send("content_block_start", index=index,
                     content_block={"type": "thinking", "thinking": "", "signature": ""})
                send("content_block_delta", index=index, delta={"type": "signature_delta", "signature": "sig"})
            else:
                send("content_block_start", index=index, content_block={**block, "input": {}})
                send("content_block_delta", index=index,
                     delta={"type": "input_json_delta", "partial_json": json.dumps(block["input"])})
            send("content_block_stop", index=index)
        whole = self._message(body, reply_id, blocks)
        send("message_delta", delta={"stop_reason": whole["stop_reason"], "stop_sequence": None}, usage=whole["usage"])
        send("message_stop")
        http.close_connection = True


def script(*turns: list[dict] | Callable[[list[dict]], list[dict]]) -> Brain:
    """차례대로 답하는 각본. 다 쓰면 마지막 답을 되풀이한다."""
    remaining = list(turns)

    def brain(messages: list[dict]) -> list[dict]:
        turn = remaining.pop(0) if len(remaining) > 1 else remaining[0]
        return turn(messages) if callable(turn) else [dict(block) for block in turn]

    return brain
