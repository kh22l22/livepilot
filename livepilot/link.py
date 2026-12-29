"""모델과 직접 주고받는 연결들(api.py, wires.py)이 함께 쓰는 부분.

답변이 다 오기를 기다리지 않는다. 동작 하나가 완성될 때마다 바로 실행하고, 사용자가 끼어들거나 동작이 실패하면 끊는다.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING

from .agent import CUT_OFF, WASTE

if TYPE_CHECKING:
    from .agent import Agent


class Streamed:
    def __init__(self, agent: Agent):
        self.agent, self.body = agent, agent.body
        self._extra: list[str] = []  # 다음 요청에 덧붙일 말
        self._size = 0  # 지금 대화의 토큰 수
        self._broken = asyncio.Event()  # 동작이 실패해서, 이어지는 답변을 더 들을 필요가 없다

    async def _while_acting(self, read: Callable[[asyncio.Queue], Coroutine], outcomes: dict[str, tuple[list[dict], bool]]):
        """답변을 읽으면서, 완성된 동작을 줄에 서는 대로 실행해 결과를 `outcomes`에 적는다. 끼어들기로 끊겼으면 None."""
        blocks: asyncio.Queue = asyncio.Queue()
        self._broken.clear()
        worker = asyncio.create_task(self._work(blocks, outcomes))
        try:
            return await self._unless_interrupted(read(blocks))
        finally:
            blocks.put_nowait(None)
            await worker
            if self.agent.wake.is_set():
                self.agent.hands.release_all()

    async def _unless_interrupted(self, work: Coroutine):
        task, wake = asyncio.create_task(work), asyncio.create_task(self.agent.wake.wait())
        broken = asyncio.create_task(self._broken.wait())
        await asyncio.wait({task, wake, broken}, return_when=asyncio.FIRST_COMPLETED)
        if broken.done() and not wake.done():  # 거의 다 온 답변이면 마저 받는다
            await asyncio.wait({task, wake}, timeout=WASTE, return_when=asyncio.FIRST_COMPLETED)
        wake.cancel()
        broken.cancel()
        if not task.done():
            task.cancel()
        try:
            return await task
        except asyncio.CancelledError:
            return None

    async def _work(self, blocks: asyncio.Queue, outcomes: dict) -> None:
        """동작을 순서대로 실행한다. 하나가 실패하면 뒤의 동작은 전제가 깨졌으므로 건너뛴다."""
        skip = ""
        while (block := await blocks.get()) is not None:
            if not skip and self.agent.wake.is_set():
                skip = CUT_OFF
            if skip:
                outcomes[block.id] = [{"type": "text", "text": skip}], True
                continue
            if not outcomes:
                self.body.begin()
            output, failed, skip = await self._execute(block)
            outcomes[block.id] = output, failed
            if skip:
                self._broken.set()

    async def _execute(self, block) -> tuple[list[dict], bool, str]:
        return await self.agent.execute(block.name, block.input)
