"""시험용 가짜 서버. OpenAI Responses, chat/completions, Ollama 방식으로 답한다.

각본은 fake_claude.py의 것을 그대로 쓴다. 진짜 서버가 거절할 요청이면 똑같이 거절한다.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FORBIDDEN = {"background", "conversation", "max_output_tokens", "max_tool_calls", "metadata", "previous_response_id",
             "prompt_cache_retention", "temperature", "top_p", "truncation", "user"}  # ChatGPT 구독이 받지 않는 것


def problem(kind: str, body: dict) -> str:
    """진짜 서버가 거절할 요청이면 이유를 돌려준다."""
    if kind == "responses":
        if FORBIDDEN & set(body) or body.get("store") is not False or body.get("stream") is not True:
            return "unsupported field"
        if any(tool["type"] != "namespace" for tool in body.get("tools", [])):
            return "functions must be in a namespace"
        items = body["input"]
        if any(item.get("role") == "system" for item in items):
            return "system items are rejected"
        asked = [item["call_id"] for item in items if item.get("type") == "function_call"]
        told = [item["call_id"] for item in items if item.get("type") == "function_call_output"]
        if asked != told:
            return f"No tool output found for function calls {asked} {told}"
        if any(a.get("type") == "reasoning" and b.get("type") not in ("message", "function_call", "reasoning")
               for a, b in zip(items, [*items[1:], {}])):
            return "reasoning was provided without its required following item"
        return ""
    messages = body["messages"]
    if messages and messages[0]["role"] != "system":
        return "no system message"
    waiting: list[str] = []
    for message in messages:
        if message["role"] == "tool":
            if not isinstance(message["content"], str):
                return "tool content must be a string"
            name = message["tool_name"] if kind == "ollama" else message["tool_call_id"]
            if name not in waiting:
                return f"unknown tool call {name}"
            waiting.remove(name)
        elif waiting:
            return f"tool calls without answers: {waiting}"
        for call in message.get("tool_calls") or []:
            waiting.append(call["function"]["name"] if kind == "ollama" else call["id"])
            if kind == "chat" and "gemini" in body["model"] and not call.get("extra_content"):
                return "Function call is missing a thought_signature"
    return f"tool calls without answers: {waiting}" if waiting else ""


class FakeModel:
    def __init__(self, brain, kind: str = "", first_token: float = 0.05, per_block: float = 0.01):
        self.brain, self.first_token, self.per_block = brain, first_token, per_block
        self.kind = kind  # 비워 두면 주소를 보고 안다
        self.requests: list[dict] = []
        self.headers: list[dict] = []
        self.rejected: list[str] = []
        self.fail_with: list[tuple[int, dict]] = []
        self._count = 0
        fake = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args) -> None:
                pass

            def do_POST(self) -> None:
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                try:
                    fake._answer(self, body)
                except (ConnectionError, OSError):
                    pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, args=(0.02,), daemon=True).start()

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _answer(self, http, body: dict) -> None:
        kind = {"/responses": "responses", "/chat/completions": "chat", "/api/chat": "ollama"}[http.path]
        if kind == "ollama" and not body["messages"]:  # 모델만 올려 달라는 요청
            return self._whole(http, 200, {"done": True, "done_reason": "load"})
        self.requests.append(body)
        self.headers.append(dict(http.headers))
        if self.fail_with:
            return self._whole(http, *self.fail_with.pop(0))
        if reason := problem(kind, body):
            self.rejected.append(reason)
            return self._whole(http, 400, {"error": {"message": reason, "code": "invalid_request_error"}})
        blocks = self.brain(body)
        http.send_response(200)
        http.send_header("Content-Type", "text/event-stream")
        http.send_header("Connection", "close")
        http.end_headers()
        time.sleep(self.first_token)
        for piece in getattr(self, f"_{kind}")(blocks):
            line = json.dumps(piece) + "\n" if kind == "ollama" else f"data: {json.dumps(piece)}\n\n"
            http.wfile.write(line.encode())
            http.wfile.flush()
        if kind == "chat":
            http.wfile.write(b"data: [DONE]\n\n")
        http.close_connection = True

    @staticmethod
    def _whole(http, status: int, body: dict) -> None:
        raw = json.dumps(body).encode()
        http.send_response(status)
        http.send_header("Content-Length", str(len(raw)))
        http.end_headers()
        http.wfile.write(raw)

    def _next(self) -> str:
        self._count += 1
        return f"id{self._count}"

    def _responses(self, blocks: list[dict]):
        yield {"type": "response.created", "response": {}}
        yield {"type": "response.output_item.done", "item": {"type": "reasoning", "id": self._next(), "summary": [],
                                                             "encrypted_content": "abc"}}
        for block in blocks:
            time.sleep(self.per_block)
            if block["type"] == "text":
                yield {"type": "response.output_text.delta", "delta": block["text"]}
                item = {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": block["text"]}]}
            else:
                item = {"type": "function_call", "call_id": self._next(), "namespace": "pc", "name": block["name"],
                        "arguments": block.get("raw") or json.dumps(block["input"])}
            yield {"type": "response.output_item.done", "item": item}
        yield {"type": "response.completed", "response": {"usage": {
            "input_tokens": 1000, "input_tokens_details": {"cached_tokens": 600, "cache_write_tokens": 300}, "output_tokens": 50}}}

    def _chat(self, blocks: list[dict]):
        def chunk(delta: dict, finish=None) -> dict:
            return {"choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}

        for block in blocks:
            time.sleep(self.per_block)
            if block["type"] == "text":
                yield chunk({"content": block["text"]})
                continue
            text, name = block.get("raw") or json.dumps(block["input"]), self._next()  # 모두 0번으로 보내는 서버도 있다
            yield chunk({"tool_calls": [{"index": 0, "id": name, "type": "function",
                                         "extra_content": {"google": {"thought_signature": "sig"}},
                                         "function": {"name": block["name"], "arguments": text[:5]}}]})
            yield chunk({"tool_calls": [{"index": 0, "function": {"arguments": text[5:]}}]})
        yield chunk({}, "tool_calls" if blocks[-1]["type"] == "tool_use" else "stop")
        yield {"choices": [], "usage": {"prompt_tokens": 1000, "completion_tokens": 50,
                                        "prompt_tokens_details": {"cached_tokens": 600}}}

    def _ollama(self, blocks: list[dict]):
        for block in blocks:
            time.sleep(self.per_block)
            said = {"content": block["text"]} if block["type"] == "text" else {
                "content": "", "tool_calls": [{"function": {"name": block["name"], "arguments": block["input"]}}]}
            yield {"message": {"role": "assistant", **said}, "done": False}
        yield {"message": {"role": "assistant", "content": ""}, "done": True, "done_reason": "stop",
               "prompt_eval_count": 1000, "eval_count": 50}
