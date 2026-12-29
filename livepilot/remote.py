"""Claude Code, Codex 같은 다른 에이전트가 LivePilot의 눈과 손을 빌려 쓰게 하는 MCP 서버.

판단은 부르는 쪽이 하고, 여기서는 동작만 한다. 위험한 단추 확인, 끼어들기, 가린 프로그램은 패널로 쓸 때와 같다.
물음은 이 PC의 화면에 띄우고 사용자가 직접 답한다. 부른 모델이 대신 답할 길은 없다.
처음 부를 때 화면 캡처와 작은 창(strip.py)을 켜고, 한동안 부르지 않으면 끈다. 여러 대화가 서버를 하나씩 띄워 두기 때문이다.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import sys
import threading
import time
from concurrent.futures import Future
from typing import Any

from . import config, prompt, win, words
from .agent import PASSIVE, SKIPPED, Agent
from .words import t

log = logging.getLogger(__name__)

PATIENCE = 45.0  # 물음의 답을 이만큼(초) 기다린다. Codex는 60초가 지나면 부르기를 그만둔다
IDLE = 90.0  # 이만큼(초) 부르지 않으면 화면 캡처와 창을 끈다
HOLD = 10.0  # 버튼을 누른 채 이만큼(초) 다음 동작이 없으면 놓는다
LATE = "\0late"
BARE = PASSIVE - {"wait", "wait_ready"}  # 화면을 바꾸지 않아서 새 화면을 붙이지 않는 동작
NAMES = {"claude-code": "Claude Code", "codex-mcp-client": "Codex"}
HALTED = {
    "stop": "The user pressed stop. Do nothing more on this PC until they tell you in the chat to go on.",
    "mouse": "The user took over the mouse. Stop here and ask them in the chat whether to go on.",
    "keyboard": "The user took over the keyboard, and a few of their keystrokes may have landed where you were typing. "
                "Stop here and ask them in the chat whether to go on.",
    "pause": "The user paused you. Stop here and ask them in the chat whether to go on.",
}
REFUSED = "The user does not want you to go on. Nothing was done. Do not call these tools again unless they ask for it."
UNANSWERED = ("The user has not answered the question on their screen yet, so this was not done. Call again to go on "
              "waiting, or tell them in the chat that LivePilot is asking something.")
TAKEN = "Another program is operating this PC through LivePilot right now. Try again when it has finished."
TOGETHER = "Done. The screenshot comes with the last of the calls you sent together."


class Unanswered(Exception):
    pass


class Remote(Agent):
    """모델 없이, 밖에서 시키는 동작만 하는 에이전트."""

    def __init__(self, settings: config.Settings, screen, emit, dodge=lambda x, y: None, client: str = "MCP"):
        super().__init__(settings, screen, emit, dodge)
        self.client = client
        self.halted = ""  # 사용자가 멈춘 까닭. 다시 시작해도 좋다고 할 때까지 남는다
        self.used_at = time.monotonic()
        self._turn = asyncio.Lock()
        self._waiting = 0
        self._now: threading.Event | None = None  # 지금 하고 있는 부름
        self._failed_at = 0.0
        self._release: asyncio.TimerHandle | None = None

    def start(self) -> "Remote":
        self._runner.start()
        self.watcher.start()
        return self

    @property
    def sent_to(self) -> str:
        return t("{}로", self.client)

    def toggle(self) -> None:
        self.resume() if self.halted else self.pause()

    def _on_signal(self, name: str) -> None:
        if name == "resume":
            self.halted = ""
            self._set(self.state)
            return
        self.hands.stop.set()
        if name != "look":  # 사용자가 화면을 누르기만 했으면 하던 동작만 끊는다
            self.halted, self._why = "stop" if name == "stop" else self._why or "pause", ""
        self._signals.add(name)
        self.wake.set()
        self._resolve(None)
        if self._now is None:
            self.hands.release_all()
            self._set("idle")

    async def _ask(self, kind: str, question: str, options: list[str]) -> str:
        late = self._loop.call_later(PATIENCE, self._resolve, LATE)
        try:
            answer = await super()._ask(kind, question, options)
        finally:
            late.cancel()
        if answer == LATE:
            raise Unanswered(UNANSWERED)
        return answer

    # ------------------------------------------------------------ 부름 하나

    def submit_call(self, steps: list[tuple[str, dict]], ticket: threading.Event) -> Future:
        """동작들을 차례로 시킨다. 어느 스레드에서 불러도 된다. `ticket`은 나중에 `drop`으로 취소할 때 쓴다."""
        return asyncio.run_coroutine_threadsafe(self._call(steps, ticket), self._loop)

    def drop(self, ticket: threading.Event) -> None:
        """부른 쪽이 기다리기를 그만두었다. 움직이던 손도 멈춘다."""
        ticket.set()

        def stop() -> None:
            if self._now is ticket:
                self.hands.stop.set()
                self.wake.set()
                self._resolve(None)

        self._post(stop)

    async def _call(self, steps: list[tuple[str, dict]], ticket: threading.Event) -> list[dict]:
        came = time.perf_counter()
        self._waiting += 1
        try:
            await self._turn.acquire()
        finally:
            self._waiting -= 1
        self._now = ticket
        try:
            if ticket.is_set():
                return [_text("Not executed: the call was cancelled.")]
            if came < self._failed_at:  # 앞의 것과 한꺼번에 부른 동작이다. 전제가 깨졌다
                return [_text(SKIPPED)]
            return await self._do(steps)
        finally:
            self._now, self.used_at = None, time.monotonic()
            self._turn.release()

    async def _do(self, steps: list[tuple[str, dict]]) -> list[dict]:
        if self._release:
            self._release.cancel()
        self._take_signals()
        self.hands.stop.clear()
        content: list[dict] = []
        try:
            if self.halted:
                try:
                    answer = await self._ask("confirm", t("{}에서 다시 조작하려고 합니다. 계속할까요?", self.client), ["계속", "그만"])
                except Unanswered as error:
                    return [_text(str(error))]
                if answer != "계속":
                    return [_text(REFUSED)]
                self.halted = ""
            self._set("running")
            self.watcher.arm()
            self.body.begin()
            failed = False
            for number, (name, args) in enumerate(steps, 1):
                output, failed, _skip = await self.execute(name, args)
                if len(steps) > 1:
                    content.append(_text(f"Step {number}, {name}:"))
                content += output
                if failed or self.wake.is_set():
                    if number < len(steps):
                        content.append(_text(f"Steps {number + 1} to {len(steps)} were not executed."))
                    break
            if failed:
                self._failed_at = time.perf_counter()
            if self.halted:
                return [*content, _text(HALTED[self.halted])]
            bare = all(name in BARE for name, _ in steps)
            if self._waiting and not failed and not bare:
                return [*content, _text(TOGETHER)]
            width, height = self.screen.size
            size = f"{width} x {height} pixels"
            if bare and not failed:
                return [*content, _text(f"That screenshot is {size}.")] if steps[-1][0] == "screenshot" else content
            frame = await asyncio.to_thread(self.body.settle_after)
            news = await asyncio.to_thread(self.body.news)
            return [*content, *([_text(news)] if news else []), _text(f"The screen now, {size}:"), frame]
        except Exception as error:  # 정지가 묻는 순간에 겹쳤거나 화면을 읽지 못했다
            log.info("부름을 마치지 못했습니다: %r", error)
            self._failed_at = time.perf_counter()
            return [*content, _text(HALTED.get(self.halted) or f"Error: {error or 'interrupted'}")]
        finally:
            self.watcher.armed.clear()
            if self.halted or self.wake.is_set():
                self.hands.release_all()
            elif self.hands.holding:  # 다음 부름에서 이어서 끌 수 있다
                self._release = self._loop.call_later(HOLD, self.hands.release_all)
            self._set("idle")


def _text(text: str) -> dict:
    return {"type": "text", "text": text}


# ---------------------------------------------------------------- 켜고 끄기


class Hub:
    """부름이 오면 창과 에이전트를 켜고, 한동안 없으면 끈다. 창은 주 스레드에서만 만들 수 있다."""

    def __init__(self, settings: config.Settings):
        self.settings = settings
        self._lock = threading.Lock()
        self._wanted: queue.Queue[tuple[str, Future] | None] = queue.Queue()
        self._opened: Future | None = None  # 켜진(또는 켜지는) 에이전트
        self._busy = 0
        self.halted = ""  # 멈춰 둔 채로 창이 꺼졌으면, 다시 켰을 때도 먼저 묻는다
        self.ending = False

    def borrow(self, client: str) -> Future:
        with self._lock:
            self._busy += 1
            if self._opened is None:
                self._opened = Future()
                self._wanted.put((client, self._opened))
            return self._opened

    def give_back(self) -> None:
        with self._lock:
            self._busy -= 1

    def retire(self) -> bool:
        """꺼도 되면 참. 그 뒤에 오는 부름은 새로 켠다."""
        with self._lock:
            if self._busy and not self.ending:
                return False
            self.halted = self._opened.result().halted if self._opened and self._opened.done() else self.halted
            self._opened = None
            return True

    def end(self) -> None:
        self.ending = True
        self._wanted.put(None)

    def run(self) -> None:
        """주 스레드에서 돈다. 부른 쪽이 연결을 끊으면 돌아온다."""
        while (wanted := self._wanted.get()) is not None and not self.ending:
            client, opened = wanted
            from .strip import Strip

            only = win.claim("LivePilot MCP")
            try:
                if not only:
                    raise RuntimeError(TAKEN)
                strip = Strip(self.settings, client, self)
            except Exception as error:
                if only:
                    win.unclaim(only)
                with self._lock:
                    self._opened = None
                opened.set_exception(error)
                continue
            strip.agent.halted = self.halted
            opened.set_result(strip.agent)
            try:
                strip.run()
            finally:
                win.unclaim(only)


# ---------------------------------------------------------------- MCP


def called(name: str, args: dict) -> list[tuple[str, dict]]:
    """부른 도구를 할 동작들로 바꾼다. 모르는 것이 섞였으면 하나도 하지 않는다."""
    known = {tool["name"] for tool in prompt.REMOTE_TOOLS} - {"steps"}
    steps = [(name, args)]
    if name == "steps":
        given = args.get("steps")
        if not isinstance(given, list) or not given or not all(isinstance(each, dict) for each in given):
            raise ValueError("steps must be a list of {tool, input}")
        steps = [(each.get("tool", ""), each.get("input") or {}) for each in given]
    for tool, given in steps:
        if tool not in known:
            raise ValueError(f"There is no tool named '{tool}' here")
        if not isinstance(given, dict):
            raise ValueError(f"The input of '{tool}' must be an object")
    return steps


def server(hub: Hub) -> Any:
    from mcp.server import Server
    from mcp.types import CallToolResult, ListToolsResult, Tool

    tools = [Tool.model_validate({"name": tool["name"], "description": tool["description"], "inputSchema": tool["input_schema"],
                                  "annotations": {"readOnlyHint": tool["name"] in PASSIVE}}) for tool in prompt.REMOTE_TOOLS]

    async def on_list_tools(_context, _params) -> ListToolsResult:
        return ListToolsResult(tools=tools)

    async def on_call_tool(context, params) -> CallToolResult:
        ticket, agent = threading.Event(), None
        try:
            steps = called(params.name, params.arguments or {})
            opening = hub.borrow(_client(context))
            try:
                agent = await asyncio.shield(asyncio.wrap_future(opening))
                content = await asyncio.shield(asyncio.wrap_future(agent.submit_call(steps, ticket)))
            except asyncio.CancelledError:
                if agent:
                    agent.drop(ticket)
                raise
            finally:
                hub.give_back()
        except Exception as error:
            return CallToolResult.model_validate({"content": [_text(f"Error: {error}")], "isError": True})
        return CallToolResult.model_validate({"content": [_for_mcp(part) for part in content], "isError": False})

    return Server("livepilot", version=config.version(), instructions=prompt.REMOTE, on_list_tools=on_list_tools,
                  on_call_tool=on_call_tool)


def _client(context) -> str:
    """부른 프로그램의 이름. 창과 물음에 보인다."""
    who = getattr(context.session.client_params, "client_info", None)
    name = " ".join((getattr(who, "title", None) or getattr(who, "name", None) or "MCP").split())[:40]
    return NAMES.get(name, name)


def _for_mcp(part: dict) -> dict:
    if part["type"] != "image":
        return part
    return {"type": "image", "data": part["source"]["data"], "mimeType": part["source"]["media_type"]}


def main() -> None:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)  # 표준 출력으로는 MCP만 나간다
    settings = config.Settings(**config.load())
    words.use(settings.language)
    win.set_dpi_aware()
    hub = Hub(settings)

    async def serve() -> None:
        from mcp.server.stdio import stdio_server

        made = server(hub)
        async with stdio_server() as (incoming, outgoing):
            await made.run(incoming, outgoing, made.create_initialization_options())

    def work() -> None:
        try:
            asyncio.run(serve())
        except Exception:
            log.exception("MCP 연결이 끊겼습니다")
        finally:
            hub.end()

    threading.Thread(target=work, name="mcp", daemon=True).start()
    hub.run()
