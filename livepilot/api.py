"""Claude API로 직접 주고받기. API 키나 `ant auth login`을 쓰고, 쓴 만큼 요금이 나간다.

응답이 다 오기를 기다리지 않는다. 동작 하나가 완성될 때마다 스트림을 읽으면서 바로 실행한다.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

import anthropic

from . import prompt, vault
from .agent import CUT_OFF, SKIPPED
from .link import Streamed
from .words import t

if TYPE_CHECKING:
    from .agent import Agent


def client(base_url: str | None) -> anthropic.AsyncAnthropic:
    """패널에 넣은 키가 있으면 그것을, 없으면 환경 변수나 `ant auth login`을 쓴다."""
    return anthropic.AsyncAnthropic(base_url=base_url, api_key=vault.get("key:claude"))


def known(base_url: str | None = None) -> bool:
    """쓸 키나 로그인이 있는가. 맞는 것인지는 물어보지 않는다."""
    found = client(base_url)
    return bool(found.api_key or found.auth_token or found.credentials)


class ApiLink(Streamed):
    def __init__(self, agent: Agent):
        super().__init__(agent)
        self._client: anthropic.AsyncAnthropic | None = None
        self._thread: Any = None  # 서버 쪽 대화
        self._tier = agent.tier
        self._results: list[dict] = []  # 다음 요청에 실어 보낼 동작 결과
        self._carry: list[dict] = []  # 서버에 닿지 못해 다시 보내야 하는 내용
        self._begun: Any = None  # 끊긴 응답의 사용량
        self._standard_until = 0.0

    async def warm(self) -> None:
        pass

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()

    def reset(self) -> None:
        self._thread, self._results, self._carry = None, [], []

    def failed(self, error: Exception) -> str | None:
        """오류를 사용자에게 할 말로 바꾼다. 이쪽 오류가 아니면 None."""
        if not isinstance(error, (anthropic.AnthropicError, TypeError)):
            return None
        if isinstance(error, anthropic.BadRequestError):
            self.agent.forget()  # 잘못된 기록을 안고 있으면 다음 요청도 계속 실패한다
        return explain(error)

    async def advance(self, notes: list[str]) -> bool:
        """판단 한 번을 진행한다. 작업이 끝났으면 참."""
        agent = self.agent
        if self._thread is None or self._tier != agent.tier:
            notes = notes + self._open_thread()
        elif self._size > self._tier.rollover:
            summary = await self._hand_over()
            if summary is None:
                return False  # 요약하는 동안 사용자가 끼어들었다
            notes = notes + summary
        notes = notes + self._extra + agent.take_inbox()
        self._extra = []

        message = await self._turn(await self._compose(notes))
        usage = message.usage if message else self._begun
        agent.count(self._tier.cost(usage) if usage else 0.0)
        if message is None:
            return False
        if message.stop_reason == "refusal":
            agent.forget()
            agent.emit("error", text=t("모델이 안전 정책에 따라 이 요청을 거절했습니다."))
            return True
        if message.stop_reason == "max_tokens" and not self._results:
            self._extra = ["Your reply was cut off. Continue from there."]
            return False
        report = "".join(b.text for b in message.content if b.type == "text")
        if self._results or agent.waiting(report):
            return False
        agent.finish(report)
        return True

    async def _compose(self, notes: list[str]) -> list[dict]:
        """다음 사용자 메시지: 동작 결과, 할 말, 지금 화면 순서."""
        frame = await asyncio.to_thread(self.body.settle_after)
        if self._results and (news := await asyncio.to_thread(self.body.news)):
            notes = [*notes, news]
        content = self._carry + self._results
        if notes or not self._results:
            content += [{"type": "text", "text": note} for note in notes] + [frame]
        elif content[-1]["is_error"]:
            content.append(frame)  # 오류 결과 안에는 글만 넣을 수 있다
        elif content[-1]["content"][-1]["type"] != "image":
            content[-1] = {**content[-1], "content": [*content[-1]["content"], frame]}
        self._carry, self._results = [], []
        return content

    async def _turn(self, content: list[dict]):
        """요청을 보내고 받는 대로 실행한다. 끼어들기로 끊겼으면 None."""
        before, outcomes, message = len(self._thread.messages), {}, None
        try:
            message = await self._while_acting(lambda blocks: self._read(content, blocks), outcomes)
            return message
        finally:
            self._collect(before, content, outcomes, partial=message is None)

    async def _read(self, content: list[dict], blocks: asyncio.Queue):
        started = time.perf_counter()
        first = self._begun = None
        while True:
            options = {}
            if self._tier.fast:
                options["speed"] = "standard" if started < self._standard_until else "fast"
            try:
                async with self._thread.stream({"role": "user", "content": content}, **options) as stream:
                    async for event in stream:
                        if event.type == "message_start":
                            self._begun = event.message.usage
                        elif event.type == "text":
                            self.agent.emit("text", text=event.text)
                        elif event.type == "content_block_stop" and event.content_block.type == "tool_use":
                            first = first or time.perf_counter()
                            blocks.put_nowait(event.content_block)
                    message = await stream.get_final_message()
            except anthropic.RateLimitError:
                if options.get("speed") != "fast":
                    raise
                self._standard_until = started + 60
                self.agent.emit("notice", text=t("빠른 모드 한도에 걸려 1분 동안 보통 속도로 처리합니다."))
                continue
            usage = message.usage
            self._size = sum(n or 0 for n in (usage.input_tokens, usage.cache_read_input_tokens,
                                              usage.cache_creation_input_tokens, usage.output_tokens))
            self.agent.emit("latency", first_action_ms=first and (first - started) * 1000,
                            reply_ms=(time.perf_counter() - started) * 1000, tokens=self._size)
            return message

    def _collect(self, before: int, content: list[dict], outcomes: dict, partial: bool) -> None:
        """기록된 답변에 들어 있는 모든 동작 요청에 결과를 짝지어 다음 요청에 싣는다."""
        messages = self._thread.messages
        if len(messages) <= before:  # 서버가 답을 시작하기 전에 끊겼다
            if content[-1]["type"] == "image":
                content = content[:-1]  # 지난 화면은 다시 보내지 않는다
            self._carry = content
            return
        if messages[-1]["role"] != "assistant":
            return
        reply = list(messages[-1]["content"])
        kept = _sendable(reply, partial)
        if len(kept) != len(reply):
            params = self._thread.params
            params["messages"] = [*messages[:-1], *([{"role": "assistant", "content": kept}] if kept else [])]
            self._thread = self._client.beta.messages.thread(**params)
        unmet = CUT_OFF if partial and self.agent.wake.is_set() else SKIPPED
        missing = [{"type": "text", "text": unmet}], True
        for block in kept:
            if block.type == "tool_use":
                output, failed = outcomes.get(block.id, missing)
                result = {"type": "tool_result", "tool_use_id": block.id, "content": output, "is_error": failed}
                if block.toolset_name:
                    result["toolset_name"] = block.toolset_name
                self._results.append(result)

    def _open_thread(self) -> list[str]:
        """새 대화를 연다. 앞선 대화가 있었다면 요점을 돌려준다."""
        self._tier = self.agent.tier
        options: dict[str, Any] = {}
        if self._tier.fallbacks:
            options = {"fallbacks": "default", "betas": ["server-side-fallback-2026-07-01"]}
        if self._client is None:
            self._client = client(self.agent.settings.base_url)
        self._thread = self._client.beta.messages.thread(
            model=self._tier.model, max_tokens=16_000, system=self.agent.system(), tools=prompt.TOOLS,
            cache_control={"type": "ephemeral"}, output_config={"effort": "low"},
            unsupported_request_behavior="continue_unthreaded", **options)
        self._results, self._carry, self._size = [], [], 0
        return self.agent.recap()

    async def _hand_over(self) -> list[str] | None:
        """길어진 대화를 요약해 새 대화로 옮긴다. 길수록 느리고 비싸기 때문이다."""
        self.agent.emit("notice", text=t("대화가 길어져 요점을 정리하고 이어갑니다."))
        content = [*self._carry, *self._results, {"type": "text", "text": prompt.HANDOFF}]
        message = await self._unless_interrupted(self._thread.send({"role": "user", "content": content}))
        if message is None:
            return None
        summary = "".join(block.text for block in message.content if block.type == "text")
        return [*self._open_thread(), f"Your own notes from before:\n{summary}"]


def _sendable(reply: list, partial: bool) -> list:
    """다시 보낼 수 있는 블록만 남긴다."""
    marks = [i for i, block in enumerate(reply) if block.type == "fallback"]
    if marks:  # 다른 모델이 이어받았다면 앞 모델의 동작 요청과 생각은 빼야 한다
        reply = [block for i, block in enumerate(reply) if i >= marks[-1] or block.type in ("text", "fallback")]
    while partial and reply and (reply[-1].type in ("thinking", "redacted_thinking")
                                 or reply[-1].type == "text" and not reply[-1].text.strip()):
        reply = reply[:-1]  # 끊긴 답변은 생각으로 끝날 수 없다
    return reply


def explain(error: Exception) -> str:
    match error:
        case anthropic.AuthenticationError():
            return t("로그인 정보가 올바르지 않습니다. 메뉴의 '연결 설정'에서 API 키를 다시 넣거나 `ant auth login`으로 로그인하세요.")
        case anthropic.PermissionDeniedError():
            return t("이 계정으로는 이 모델을 쓸 수 없습니다. Claude Console에서 권한과 데이터 보존 설정을 확인하세요.")
        case anthropic.RateLimitError():
            return t("요청 한도에 걸렸습니다. 잠시 뒤에 다시 시도하세요.")
        case anthropic.BadRequestError() if "credit balance" in str(error):
            return t("API 크레딧이 부족합니다. Claude Console의 Billing에서 확인하세요.")
        case anthropic.APITimeoutError() | anthropic.APIConnectionError():
            return t("Claude API에 연결하지 못했습니다. 네트워크를 확인하세요.")
        case anthropic.APIStatusError():
            return t("Claude API 오류({}): {}", error.status_code, error.message)
        case _ if "authentication" in str(error).lower() or "api_key" in str(error):
            return (t("Claude API에 로그인되어 있지 않습니다. 메뉴의 '연결 설정'에서 API 키를 넣거나 `ant auth login`으로 로그인하세요."))
        case _:
            return t("요청에 실패했습니다: {}", error)
