"""Claude가 아닌 모델과 주고받기.

통신 방식은 셋이다. `Responses`는 OpenAI의 방식으로 API 키와 ChatGPT 구독이 같은 주소를 쓴다. `Chat`은 여러 곳이 함께 쓰는
chat/completions로 Gemini, LM Studio, vLLM, OpenRouter가 여기에 붙는다. `Ollama`는 이 PC의 Ollama가 쓰는 고유 방식인데,
이 방식이라야 문맥 길이를 정할 수 있다(그냥 두면 4천 토큰으로 잘려 지침조차 다 읽지 못한다).

서버에 대화를 맡기지 않고 매번 지금까지의 기록을 모두 보낸다. 답변이 오는 도중에 완성된 동작부터 실행하는 것은 Claude와 같다.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import httpx2

from . import config, prompt, vault
from .agent import CUT_OFF, SKIPPED
from .link import Streamed
from .words import t

if TYPE_CHECKING:
    from .agent import Agent

OLLAMA = "http://127.0.0.1:11434"
ROOM = 32_768  # 이 PC에서 돌리는 모델에 잡아 주는 문맥 길이(토큰). 지침과 도구 설명이 그 절반쯤이다
FULL = 26_000  # 이 PC의 모델은 대화가 이만큼 길어지면 요약하고 새로 시작한다
PICTURES = 2  # 이 PC의 모델에게는 최근 화면을 이만큼만 남긴다
NAMESPACE = "pc"
USAGE_PAGE = "https://chatgpt.com/settings/usage"

BUSY = {408, 429, 500, 502, 503, 504, 529}  # 잠시 뒤에 다시 하면 될 수 있는 오류
SPENT = {"subscription_sharing_usage_limit_exceeded", "insufficient_quota"}  # 다시 해도 소용없는 한도
RETRY = 0.5, 2.0  # 다시 하기까지 기다리는 시간(초)

Result = tuple["Call", list[dict], bool]  # 요청한 동작, 결과, 실패했는가


class WireError(Exception):
    """모델 쪽에서 돌려준 오류."""

    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


@dataclass
class Call:
    id: str
    name: str
    input: dict | None  # 알아볼 수 없게 왔으면 None


@dataclass
class Reply:
    begun: bool = False  # 서버가 답을 시작했는가
    text: str = ""
    calls: list[Call] = field(default_factory=list)
    items: list[dict] = field(default_factory=list)  # 다음 요청의 기록에 그대로 넣을 것
    usage: Any = None
    stop: str = ""  # done | length | refusal. 비어 있으면 아직 끝나지 않았다

    def count(self, whole: int, cached: int, written: int, out: int) -> None:
        self.usage = SimpleNamespace(input_tokens=max(whole - cached - written, 0), cache_creation_input_tokens=written,
                                     cache_read_input_tokens=cached, output_tokens=out)

    @property
    def size(self) -> int:
        return sum(vars(self.usage).values()) if self.usage else 0


# ---------------------------------------------------------------- 통신 방식


class Wire:
    path = ""

    def __init__(self, tier: config.Tier, url: str, key: Callable[[], Awaitable[str]]):
        self.tier, self.url, self._key = tier, url.rstrip("/"), key
        self.rollover = tier.rollover
        self._http = httpx2.AsyncClient(timeout=httpx2.Timeout(300, connect=10))

    async def warm(self) -> None:
        await self._key()

    async def close(self) -> None:
        await self._http.aclose()

    async def ask(self, system: str, items: list[dict], tools: list[dict], reply: Reply, effort: str,
                  say: Callable[[str], None] = lambda text: None, do: Callable[[Call], None] = lambda call: None) -> None:
        """기록을 보내고 답을 `reply`에 적는다. 글은 오는 대로 `say`에, 완성된 동작은 `do`에 넘긴다."""
        body = self.body(system, items, tools, effort)
        for wait in (*RETRY, None):
            try:
                await self._stream(body, reply, say, do)
                return
            except (WireError, httpx2.TransportError) as error:
                hopeless = isinstance(error, WireError) and (error.status not in BUSY or error.code in SPENT)
                if reply.begun or hopeless or wait is None or isinstance(error, httpx2.ConnectError):
                    raise
            await asyncio.sleep(wait)

    async def _stream(self, body: dict, reply: Reply, say, do) -> None:
        key = await self._key()
        async with self._http.stream("POST", self.url + self.path, json=body,
                                     headers={"Authorization": f"Bearer {key}"} if key else {}) as response:
            if response.status_code >= 400:
                raise _refused(response.status_code, await response.aread())
            async for line in _lines(response):
                line = line.removeprefix("data:").strip()
                if line.startswith("{"):
                    self.read(json.loads(line), reply, say, do)
        if not reply.stop:
            raise WireError(0, "cut_short", t("답변이 끝나기 전에 연결이 끊겼습니다."))

    def body(self, system: str, items: list[dict], tools: list[dict], effort: str) -> dict:
        raise NotImplementedError

    def read(self, data: dict, reply: Reply, say, do) -> None:
        raise NotImplementedError

    def turn(self, results: list[Result], notes: list[str], frame: dict | None) -> list[dict]:
        """다음에 보낼 것: 동작 결과, 할 말, 지금 화면 순서."""
        raise NotImplementedError

    def kept(self, reply: Reply) -> list[dict]:
        """기록에 남길 답변. 끊긴 답변도 받은 데까지는 남긴다."""
        return reply.items


class Responses(Wire):
    path = "/responses"

    def body(self, system: str, items: list[dict], tools: list[dict], effort: str) -> dict:
        body = {"model": self.tier.model, "instructions": system, "input": items, "store": False, "stream": True,
                "reasoning": {"effort": effort}}
        if tools:  # ChatGPT 구독은 도구를 이름 묶음에 담아야 받는다
            functions = [{"type": "function", "name": tool["name"], "description": tool["description"],
                          "parameters": tool["input_schema"], "strict": False} for tool in tools]
            body["tools"] = [{"type": "namespace", "name": NAMESPACE, "tools": functions,
                              "description": "See and control the computer of the user."}]
        return body

    def read(self, data: dict, reply: Reply, say, do) -> None:
        kind = data.get("type", "")
        reply.begun = reply.begun or kind.startswith("response.")
        if kind == "response.output_text.delta":
            reply.text += data["delta"]
            say(data["delta"])
        elif kind == "response.refusal.delta":
            reply.stop = "refusal"
        elif kind == "response.output_item.done":
            item = data["item"]
            reply.items.append(item)
            if item["type"] == "function_call":
                reply.calls.append(Call(item["call_id"], item["name"], _loads(item["arguments"])))
                do(reply.calls[-1])
        elif kind in ("response.completed", "response.incomplete"):
            response = data["response"]
            usage = response.get("usage") or {}
            details = usage.get("input_tokens_details") or {}
            reply.count(usage.get("input_tokens", 0), details.get("cached_tokens") or 0,
                        details.get("cache_write_tokens") or 0, usage.get("output_tokens", 0))
            reason = (response.get("incomplete_details") or {}).get("reason")
            reply.stop = reply.stop or ("done" if kind.endswith("completed") else
                                        "refusal" if reason == "content_filter" else "length")
        elif kind in ("response.failed", "error"):
            error = (data.get("response") or {}).get("error") or data.get("error") or data
            raise WireError(0, error.get("code") or "", error.get("message") or t("알 수 없는 오류"))

    def turn(self, results: list[Result], notes: list[str], frame: dict | None) -> list[dict]:
        items = [{"type": "function_call_output", "call_id": call.id, "output": [self._part(part) for part in output]}
                 for call, output, _ in results]
        if frame and results and not notes:
            items[-1]["output"].append(self._part(frame))
        elif notes or frame:
            words = [{"type": "input_text", "text": note} for note in notes]
            items.append({"role": "user", "content": words + ([self._part(frame)] if frame else [])})
        return items

    @staticmethod
    def _part(part: dict) -> dict:
        if part["type"] == "image":  # original이라야 그림을 줄이지 않아 누를 자리가 어긋나지 않는다
            return {"type": "input_image", "image_url": _url(part), "detail": "original"}
        return {"type": "input_text", "text": part["text"]}

    def kept(self, reply: Reply) -> list[dict]:
        items = list(reply.items)
        while not reply.stop and items and items[-1]["type"] == "reasoning":
            items.pop()  # 생각만 있고 뒤따르는 말이나 동작이 없으면 서버가 거절한다
        return items


class Chat(Wire):
    path = "/chat/completions"

    def body(self, system: str, items: list[dict], tools: list[dict], effort: str) -> dict:
        body = {"model": self.tier.model, "messages": [{"role": "system", "content": system}, *items], "stream": True,
                "stream_options": {"include_usage": True}}
        if self.tier.provider == "gemini":
            body["reasoning_effort"] = effort
        if tools:
            body["tools"] = _functions(tools)
        return body

    def read(self, data: dict, reply: Reply, say, do) -> None:
        if data.get("error"):
            error = data["error"] if isinstance(data["error"], dict) else {"message": str(data["error"])}
            raise WireError(0, str(error.get("code") or ""), error.get("message") or t("알 수 없는 오류"))
        reply.begun = True
        if usage := data.get("usage"):
            cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens") or 0
            reply.count(usage.get("prompt_tokens") or 0, cached, 0, usage.get("completion_tokens") or 0)
        for choice in data.get("choices") or []:
            delta = choice.get("delta") or {}
            if not reply.items:
                reply.items.append({"role": "assistant", "content": ""})
            message = reply.items[0]
            if delta.get("extra_content"):  # Gemini가 생각을 이어 가려고 붙이는 표시. 그대로 돌려줘야 한다
                message["extra_content"] = delta["extra_content"]
            if text := delta.get("content"):
                reply.text += text
                message["content"] = reply.text
                say(text)
            for piece in delta.get("tool_calls") or []:
                self._gather(piece, message.setdefault("tool_calls", []))
                self._hand_out(message["tool_calls"], reply, do, everything=False)
            if finish := choice.get("finish_reason"):
                self._hand_out(message.get("tool_calls", []), reply, do, everything=True)
                reply.stop = {"length": "length", "content_filter": "refusal"}.get(finish, "done")

    @staticmethod
    def _gather(piece: dict, calls: list[dict]) -> None:
        """조각으로 오는 동작 요청을 잇는다. 어떤 서버는 여러 동작에 같은 번호를 붙이므로 id도 함께 본다."""
        index, fresh = piece.get("index", 0), piece.get("id")
        call = next((c for c in reversed(calls) if c["index"] == index and (not fresh or c["id"] == fresh)), None)
        if call is None:
            call = {"index": index, "id": fresh or f"call_{len(calls)}_{time.time_ns()}", "type": "function",
                    "function": {"name": "", "arguments": ""}}
            calls.append(call)
        function = piece.get("function") or {}
        call["function"]["name"] = function.get("name") or call["function"]["name"]
        call["function"]["arguments"] += function.get("arguments") or ""
        call.update({name: value for name, value in piece.items() if name not in ("index", "id", "type", "function")})

    @staticmethod
    def _hand_out(calls: list[dict], reply: Reply, do, everything: bool) -> None:
        """다 온 동작을 차례로 넘긴다. JSON 객체는 다 오기 전에는 읽히지 않으므로 읽히면 다 온 것이다."""
        for number in range(len(reply.calls), len(calls)):
            function = calls[number]["function"]
            args = _loads(function["arguments"] or ("{}" if everything or number + 1 < len(calls) else ""))
            if args is None and not everything and number + 1 == len(calls):
                return
            reply.calls.append(Call(calls[number]["id"], function["name"], args))
            do(reply.calls[-1])

    def turn(self, results: list[Result], notes: list[str], frame: dict | None) -> list[dict]:
        """동작 결과에는 글만 담을 수 있는 서버가 많아 그림은 뒤이은 사용자 메시지에 담는다."""
        items = [{"role": "tool", "tool_call_id": call.id, "content": _words(output)} for call, output, _ in results]
        content = [each for label, picture in _pictures(results, frame) for each in (
            {"type": "text", "text": label}, {"type": "image_url", "image_url": {"url": _url(picture)}})]
        content = [{"type": "text", "text": note} for note in notes] + content
        return items + ([{"role": "user", "content": content}] if content else [])

    def kept(self, reply: Reply) -> list[dict]:
        if not reply.items:
            return []
        known = {call.id for call in reply.calls}  # 다 오지 않은 동작 요청은 남기지 않는다
        message = dict(reply.items[0])
        calls = [{k: v for k, v in call.items() if k != "index"} for call in message.pop("tool_calls", [])
                 if call["id"] in known]
        if calls:
            message["tool_calls"] = calls
        return [message] if calls or message["content"] else []


class Ollama(Wire):
    path = "/api/chat"

    def __init__(self, tier: config.Tier, url: str, key: Callable[[], Awaitable[str]]):
        super().__init__(tier, url, key)
        self.local = not tier.model.endswith("cloud")
        if self.local:
            self.rollover = FULL

    async def warm(self) -> None:
        """이 PC의 모델은 그래픽카드에 올리는 데 오래 걸리므로 미리 올려 둔다."""
        if self.local:
            await self._http.post(self.url + self.path, json=self.body("", [], [], "") | {"messages": [], "stream": False})

    def body(self, system: str, items: list[dict], tools: list[dict], effort: str) -> dict:
        body = {"model": self.tier.model, "messages": [{"role": "system", "content": system}, *items], "stream": True,
                "think": False}
        if self.local:
            body |= {"options": {"num_ctx": ROOM}, "keep_alive": "30m"}
            seen = 0
            for number in range(len(body["messages"]) - 1, -1, -1):
                message = body["messages"][number]
                if seen >= PICTURES and message.get("images"):
                    body["messages"][number] = {**message, "images": [], "content": message["content"] + " (picture dropped)"}
                seen += len(message.get("images") or [])
        if tools:
            body["tools"] = _functions(tools)
        return body

    def read(self, data: dict, reply: Reply, say, do) -> None:
        if data.get("error"):
            raise WireError(0, "", str(data["error"]))
        reply.begun = True
        message = data.get("message") or {}
        if not reply.items:
            reply.items.append({"role": "assistant", "content": ""})
        if text := message.get("content"):
            reply.text += text
            reply.items[0]["content"] = reply.text
            say(text)
        for each in message.get("tool_calls") or []:
            args = each["function"].get("arguments")
            reply.items[0].setdefault("tool_calls", []).append(each)
            reply.calls.append(Call(f"call_{len(reply.calls)}", each["function"]["name"],
                                    _loads(args) if isinstance(args, str) else args or {}))
            do(reply.calls[-1])
        if data.get("done"):
            reply.count(data.get("prompt_eval_count") or 0, 0, 0, data.get("eval_count") or 0)
            reply.stop = "length" if data.get("done_reason") == "length" else "done"

    def turn(self, results: list[Result], notes: list[str], frame: dict | None) -> list[dict]:
        items = [{"role": "tool", "tool_name": call.name, "content": _words(output)} for call, output, _ in results]
        shown = _pictures(results, frame)
        if notes or shown:
            items.append({"role": "user", "content": "\n\n".join([*notes, *(label for label, _ in shown)]),
                          "images": [picture["source"]["data"] for _, picture in shown]})
        return items

    def kept(self, reply: Reply) -> list[dict]:
        return [each for each in reply.items if each["content"] or each.get("tool_calls")]


def _functions(tools: list[dict]) -> list[dict]:
    return [{"type": "function", "function": {"name": tool["name"], "description": tool["description"],
                                              "parameters": tool["input_schema"]}} for tool in tools]


def _words(output: list[dict]) -> str:
    return "\n".join(part["text"] for part in output if part["type"] == "text") or "OK"


def _pictures(results: list[Result], frame: dict | None) -> list[tuple[str, dict]]:
    shown = [(f"Picture from {call.name}:", part) for call, output, _ in results for part in output if part["type"] == "image"]
    return shown + ([("The screen now:", frame)] if frame else [])


def _url(part: dict) -> str:
    return f"data:{part['source']['media_type']};base64,{part['source']['data']}"


def _loads(text: str) -> dict | None:
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def _refused(status: int, raw: bytes) -> WireError:
    try:
        body = json.loads(raw)
        body = body[0] if isinstance(body, list) else body
        error = body.get("error") or body
        if isinstance(error, str):
            return WireError(status, "", error)
        return WireError(status, str(error.get("code") or error.get("status") or ""),
                         str(error.get("message") or error.get("detail") or ""))
    except (ValueError, AttributeError, IndexError):
        return WireError(status, "", raw[:200].decode(errors="replace"))


# ---------------------------------------------------------------- 화면 위치를 비율로 말하는 모델


class Grid:
    """모델에게는 0부터 `grid`까지의 비율로 말하게 하고, 이쪽에서 화면 그림의 픽셀로 바꾼다."""

    def __init__(self, grid: int, size: tuple[int, int]):
        self.grid, self.size = grid, size
        self.schemas = {tool["name"]: tool["input_schema"] for tool in prompt.PLAN_TOOLS}

    def tools(self) -> list[dict]:
        text = json.dumps(prompt.PLAN_TOOLS, ensure_ascii=False).replace("in screenshot pixels", f"on the 0-{self.grid} scale")
        return json.loads(text)

    def pixels(self, name: str, args: dict) -> dict:
        return self._walk(args, self.schemas.get(name, {}))

    def _walk(self, value, schema: dict):
        if isinstance(value, dict):
            known = schema.get("properties") or {}
            return {name: self._walk(each, known.get(name, {})) for name, each in value.items()}
        if not isinstance(value, list):
            return value
        inner = schema.get("items") or {}
        if inner.get("type") != "integer":  # 도구에 정수로만 된 목록은 화면 위치뿐이다
            return [self._walk(each, inner) for each in value]
        if any(not isinstance(n, (int, float)) or not 0 <= n <= self.grid for n in value):
            raise ValueError(f"{value}: x and y must lie between 0 and {self.grid}")
        return [min(round(n * self.size[at % 2] / self.grid), self.size[at % 2] - 1) for at, n in enumerate(value)]

    def words(self, text: str) -> str:
        """결과에 적힌 [x, y]를 비율로 바꾼다."""
        def swap(found: re.Match) -> str:
            return "[" + ", ".join(str(round(int(n) * self.grid / side)) for n, side in zip(found.groups(), self.size)) + "]"

        return re.sub(r"\[(\d+), (\d+)\]", swap, text)


SIZED = re.compile(r"The picture is (\d+) x (\d+) pixels\.")  # player.py와 labels.py의 질문에 있는 말


def _on_scale(question: str, grid: int) -> str:
    """작은 그림 속의 자리를 묻는 질문을, 비율로 답하라는 질문으로."""
    scale = f"Give places on a scale from 0 to {grid}: x from the left edge to the right, y from the top to the bottom."
    return SIZED.sub(scale, question).replace("in pixels of this picture", "on that scale")


def _in_pixels(question: str, answer: str, grid: int) -> str:
    """그 답에서 글마다 맨 앞에 오는 자리만 그림의 픽셀로 바꾼다."""
    size = SIZED.search(question)
    if not size:
        return answer

    def swap(found: re.Match) -> str:
        spots = [int(n) for n in re.findall(r"\d+", found.group(2))]
        return found.group(1) + " ".join(str(round(n * (int(size[at % 2 + 1]) - 1) / grid)) for at, n in enumerate(spots))

    return re.sub(r"(^|[;\n]\s*)(\d+(?:[ ,]+\d+){1,3})", swap, answer)


async def _lines(response):
    """줄바꿈으로만 나눈다. `aiter_lines`는 글 속에 든 U+2028 같은 글자에서도 잘라 JSON을 깨뜨린다."""
    rest = ""
    async for part in response.aiter_text():
        *lines, rest = (rest + part).split("\n")
        for line in lines:
            yield line
    yield rest


# ---------------------------------------------------------------- 어디로 붙을지


def ollama_url() -> str:
    host = os.environ.get("OLLAMA_HOST", "").strip()
    if not host or host.startswith("0.0.0.0"):
        return OLLAMA
    return host if "://" in host else f"http://{host}"


def connect(settings: config.Settings, tier: config.Tier, account: str) -> Wire:
    provider = config.PROVIDERS[tier.provider]

    async def key() -> str:
        found = vault.key(provider.name)
        if not found and provider.name != "open":
            raise WireError(401, "no_key", "")
        return found

    async def nothing() -> str:
        return ""

    if provider.name == "open" and account == "plan":
        return Ollama(tier, settings.base_url or ollama_url(), nothing)
    if provider.name == "open" and not (settings.base_url or settings.address):
        raise WireError(0, "no_address", "")
    if provider.name == "chatgpt" and account == "plan":
        from . import chatgpt

        key = chatgpt.token
    kind = Responses if provider.name == "chatgpt" else Chat
    return kind(tier, settings.base_url or provider.url or settings.address, key)


def installed() -> list[str]:
    """이 PC의 Ollama에 있는 모델 가운데 그림을 보고 도구를 쓸 수 있는 것. Ollama가 꺼져 있으면 오류를 낸다."""
    url = ollama_url()
    with httpx2.Client(timeout=5) as http:
        names = [each["name"] for each in http.get(url + "/api/tags").json().get("models", [])]
        able = [http.post(url + "/api/show", json={"model": name}).json().get("capabilities", []) for name in names]
    return [name for name, can in zip(names, able) if {"vision", "tools"} <= set(can)]


def served(address: str) -> list[str]:
    """OpenAI 호환 서버가 내놓는 모델 이름."""
    key = vault.key("open")
    answer = httpx2.get(address.rstrip("/") + "/models", timeout=10, headers={"Authorization": f"Bearer {key}"} if key else {})
    return [each["id"] for each in answer.raise_for_status().json().get("data", [])]


# ---------------------------------------------------------------- 대화


class WireLink(Streamed):
    def __init__(self, agent: Agent):
        super().__init__(agent)
        self._wire: Wire | None = None
        self._tier, self._account = agent.tier, agent.account
        self._items: list[dict] = []  # 지금까지의 대화. 통신 방식마다 모양이 다르다
        self._results: list[Result] = []  # 다음 요청에 실어 보낼 동작 결과
        self._grid: Grid | None = None
        self._system, self._tools = "", prompt.PLAN_TOOLS

    async def warm(self) -> None:
        if self._wire is None:
            await self._open()
        await self._wire.warm()

    async def close(self) -> None:
        wire, self._wire = self._wire, None
        if wire is not None:
            await wire.close()

    def reset(self) -> None:
        self._items, self._results, self._extra, self._size = [], [], [], 0

    def failed(self, error: Exception) -> str | None:
        """오류를 사용자에게 할 말로 바꾼다. 이쪽 오류가 아니면 None."""
        from .chatgpt import SignInError

        if isinstance(error, SignInError):
            self.agent.emit("signin", provider="chatgpt")
            return str(error)
        if isinstance(error, WireError):
            if error.status in (400, 413, 422):
                self.agent.forget()  # 잘못된 기록을 안고 있으면 다음 요청도 계속 실패한다
            if error.code == "subscription_sharing_usage_limit_exceeded":
                self.agent.emit("limit", url=USAGE_PAGE)
            elif error.status == 401 or error.code == "no_address":
                self.agent.emit("signin", provider=self._tier.provider)
        elif not isinstance(error, httpx2.HTTPError):
            return None
        return explain(error, self._tier, self._account)

    async def _open(self) -> list[str]:
        """새 대화를 연다. 앞선 대화가 있었다면 요점을 돌려준다."""
        agent = self.agent
        await self.close()
        self.reset()
        self._tier, self._account = agent.tier, agent.account
        self._wire = connect(agent.settings, self._tier, self._account)
        width, height = agent.screen.size
        if self._tier.grid:
            self._grid = Grid(self._tier.grid, (width, height))
            self._system, self._tools = agent.system() + prompt.GRID.format(grid=self._tier.grid), self._grid.tools()
        else:
            self._grid, self._tools = None, prompt.PLAN_TOOLS
            self._system = agent.system() + prompt.PIXELS.format(width=width, height=height)
        return agent.recap()

    async def advance(self, notes: list[str]) -> bool:
        """판단 한 번을 진행한다. 작업이 끝났으면 참."""
        agent = self.agent
        if self._wire is None or self._tier != agent.tier:
            notes = notes + await self._open()
        elif not self._items:
            notes = notes + agent.recap()
        elif self._size > self._wire.rollover:
            summary = await self._hand_over()
            if summary is None:
                return False  # 요약하는 동안 사용자가 끼어들었다
            notes = notes + summary
        notes = notes + self._extra + agent.take_inbox()
        frame = await asyncio.to_thread(self.body.settle_after)
        if self._results and (news := await asyncio.to_thread(self.body.news)):
            notes = [*notes, news]
        results, self._results, self._extra = self._results, [], []

        reply, answered = Reply(), False
        shown = bool(results) and results[-1][1][-1]["type"] == "image" and not notes  # 방금 본 그림이 곧 지금 화면이다
        sent = self._wire.turn(results, notes, None if shown else frame)
        outcomes: dict[str, tuple[list[dict], bool]] = {}
        try:
            answered = await self._while_acting(lambda blocks: self._read(sent, reply, blocks), outcomes)
        finally:
            if reply.begun:
                self._items += sent + self._wire.kept(reply)
                unmet = CUT_OFF if not answered and agent.wake.is_set() else SKIPPED
                missing = [{"type": "text", "text": unmet}], True
                self._results = [(call, *outcomes.get(call.id, missing)) for call in reply.calls]
            else:  # 서버가 답을 시작하기 전에 끊겼으니 다시 보내야 한다
                self._results, self._extra = results, notes
        paid = self._tier.prices != config.FREE and self._account == "api"
        agent.count(self._tier.cost(reply.usage) if paid and reply.usage else 0.0 if paid else None)
        if not answered:
            return False
        if reply.stop == "refusal":
            agent.forget()
            agent.emit("error", text=t("모델이 안전 정책에 따라 이 요청을 거절했습니다."))
            return True
        if reply.stop == "length" and not self._results:
            self._extra = ["Your reply was cut off. Continue from there."]
            return False
        if self._results or agent.waiting(reply.text):
            return False
        agent.finish(reply.text)
        return True

    async def _read(self, sent: list[dict], reply: Reply, blocks: asyncio.Queue) -> bool:
        started, first = time.perf_counter(), None

        def do(call: Call) -> None:
            nonlocal first
            first = first or time.perf_counter()
            blocks.put_nowait(call)

        await self._wire.ask(self._system, self._items + sent, self._tools, reply, "low",
                             lambda text: self.agent.emit("text", text=text), do)
        self._size = reply.size
        self.agent.emit("latency", first_action_ms=first and (first - started) * 1000,
                        reply_ms=(time.perf_counter() - started) * 1000, tokens=self._size)
        return True

    async def _execute(self, block: Call) -> tuple[list[dict], bool, str]:
        try:
            if block.input is None:
                raise ValueError("the arguments of this call were not a valid JSON object")
            args = self._grid.pixels(block.name, block.input) if self._grid else block.input
        except ValueError as error:
            self.agent.emit("action", name=block.name, input={}, failed=True, result=f"Error: {error}", ms=0.0)
            return [{"type": "text", "text": f"Error: {error}"}], True, SKIPPED
        output, failed, skip = await self.agent.execute(block.name, args)
        if self._grid:
            output = [{**part, "text": self._grid.words(part["text"])} if part["type"] == "text" else part for part in output]
        return output, failed, skip

    async def _hand_over(self) -> list[str] | None:
        """길어진 대화를 요약해 새 대화로 옮긴다. 길수록 느리고 비싸기 때문이다."""
        self.agent.emit("notice", text=t("대화가 길어져 요점을 정리하고 이어갑니다."))
        reply = Reply()

        async def ask() -> bool:
            sent = self._wire.turn(self._results, [prompt.HANDOFF], None)
            await self._wire.ask(self._system, self._items + sent, self._tools, reply, "low")
            return True

        if not await self._unless_interrupted(ask()):
            return None
        self.reset()
        return [*self.agent.recap(), f"Your own notes from before:\n{reply.text}"]


class WireLane:
    """작은 질문을 묻는 연결 하나. 앞의 질문은 기억하지 않는다."""

    fresh, slow_start = True, False

    def __init__(self, agent: Agent, tier: config.Tier, system: str = prompt.EYES, renew: int = 0, most: int = 0):
        self.agent, self.tier, self.system, self.cost = agent, tier, system, 0.0
        self._wire: Wire | None = None

    async def open(self) -> None:
        """물을 때 연결해도 늦지 않다."""

    async def ask(self, question: str, picture: dict | None, heard: Callable[[str], Awaitable[None]] | None = None) -> str:
        if self._wire is None:
            self._wire = connect(self.agent.settings, self.tier, self.agent.account)
        reply = Reply()
        asked = _on_scale(question, self.tier.grid) if self.tier.grid else question
        await self._wire.ask(self.system, self._wire.turn([], [asked], picture), [], reply, self.tier.least)
        if self.agent.account == "api" and reply.usage:
            self.cost += self.tier.cost(reply.usage)
        answer = _in_pixels(question, reply.text, self.tier.grid) if self.tier.grid else reply.text
        if heard:
            await heard(answer)
        return answer

    async def close(self) -> None:
        wire, self._wire = self._wire, None
        if wire is not None:
            await wire.close()


def explain(error: Exception, tier: config.Tier, account: str) -> str:
    provider = config.PROVIDERS[tier.provider]
    where = provider.accounts[account] if provider.name == "open" else provider.label
    if not isinstance(error, WireError):
        if provider.name == "open" and account == "plan":
            return t("이 PC의 Ollama에 연결하지 못했습니다. Ollama가 설치되어 켜져 있는지 확인하세요.")
        return t("{}에 연결하지 못했습니다. 네트워크와 주소를 확인하세요.", where)
    said = f" ({error.message[:200]})" if error.message else ""
    match error.code:
        case "no_key":
            return t("{} API 키가 없습니다. 메뉴의 '연결 설정'에서 넣어 주세요.", provider.label)
        case "no_address":
            return t("공개 모델 서버의 주소가 없습니다. 메뉴의 '연결 설정'에서 넣어 주세요.")
        case "subscription_sharing_user_not_eligible":
            return t("이 ChatGPT 계정이나 작업 공간에서는 구독을 다른 프로그램에 쓸 수 없습니다. API 키로 연결해 주세요.")
        case "subscription_sharing_usage_limit_exceeded":
            return t("ChatGPT 구독 한도나, 이 프로그램에 정해 둔 한도에 도달했습니다. ChatGPT의 사용량 설정에서 확인하세요.")
        case "insufficient_quota":
            return t("{} API 크레딧이 부족합니다. 결제 설정을 확인하세요.", provider.label)
    match error.status:
        case 401:
            return t("{} 로그인 정보나 API 키가 올바르지 않습니다. 메뉴의 '연결 설정'에서 다시 연결하세요.", where)
        case 403:
            return t("이 계정으로는 {} 모델을 쓸 수 없습니다.{}", tier.label, said)
        case 404:
            hint = t(" Ollama에 내려받은 모델인지 확인하세요.") if provider.name == "open" and account == "plan" else ""
            return t("{}에 {} 모델이 없습니다.{}{}", where, tier.model, hint, said)
        case 429:
            return t("{} 요청 한도에 걸렸습니다. 잠시 뒤에 다시 시도하세요.{}", where, said)
        case status if status >= 500:
            return t("{} 서버에 문제가 있습니다({}). 잠시 뒤에 다시 시도하세요.", where, status)
        case _:
            return t("{} 요청에 실패했습니다: {}", where, error.message or error.status)
