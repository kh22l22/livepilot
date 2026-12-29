"""사용자가 직접 하도록 한 단계씩 가르치기.

누를 곳을 화면에 표시하고 사용자가 할 때까지 기다린다. 했는지는 이 PC가 바로 알아채므로, 미리 받아 둔 다음 단계는 모델을
거치지 않고 곧바로 보여 준다. 표시한 자리의 그림이 달라졌으면 엉뚱한 곳을 가리키지 않게 멈추고 모델이 다시 보게 한다.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING

import cv2
import numpy as np

from . import win

if TYPE_CHECKING:
    from .agent import Agent

KINDS = ("click", "right_click", "double_click", "type", "change")
MOST = 12
MARGIN = 10  # 표시한 자리에서 이만큼(실제 픽셀) 벗어나도 맞게 누른 것으로 본다
TWICE = 0.7  # 더블클릭으로 치는 사이(초)
TYPED = 1.8  # 글자를 치다가 이만큼(초) 쉬면 다 쓴 것으로 본다
OTHER = 0.6  # 표시한 자리의 그림이 이만큼(초) 동안 다르면 화면이 바뀐 것으로 본다
SAME = 0.7  # 글자와 테두리 무늬가 이만큼은 닮아야 같은 단추다. 색만 바뀐 단추는 0.8 이상, 다른 글자는 0.7 아래로 나왔다


class Lesson:
    def __init__(self, agent: Agent, steps: list[dict], timeout_s: float = 180):
        if not 1 <= len(steps) <= MOST or not 5 <= timeout_s <= 900:
            raise ValueError(f"Give 1 to {MOST} steps and a timeout_s of 5 to 900")
        for step in steps:
            if step.get("do", "click") not in KINDS:
                raise ValueError(f"do must be one of {', '.join(KINDS)}")
        self.agent, self.screen, self.watch = agent, agent.screen, agent.watcher
        self.steps, self.timeout_s = steps, timeout_s
        self._looks = [self._look(step) for step in steps]  # 모델이 본 때의 그림. 잘못된 영역이면 여기서 알린다
        self._places = [(*self.screen.to_desktop(step["region"][:2]),
                         *self.screen.to_desktop([step["region"][2] - 1, step["region"][3] - 1])) for step in steps]
        self._since = 0.0  # 이때까지의 클릭은 이미 셈에 넣었다

    async def run(self) -> str:
        began = self._since = time.perf_counter()
        took: list[str] = []
        try:
            for n in range(len(self.steps)):
                if n and await self._gone(n):
                    return self._report(took, f"The place of step {n + 1} looks different since step {n} was done, so it was not "
                                              "shown.")
                shown = time.perf_counter()
                await self._show(n)
                problem = await self._wait(n, began + self.timeout_s)
                while self.watch.pressing:  # 버튼을 뗄 때 비로소 눌리는 것이 많다
                    await self._pause()
                self.agent.body.acted_at = time.perf_counter()
                if problem:
                    return self._report(took, problem)
                took.append(f"{time.perf_counter() - shown:.1f} s")
            return self._report(took, "")
        finally:
            self.agent.emit("annotate", marks=[], seconds=0, layer="guide")

    def _report(self, took: list[str], problem: str) -> str:
        done = f"The user did {len(took)} of {len(self.steps)} steps" + (f" (after {', '.join(took)})." if took else ".")
        return f"{done} {problem} Look at the screenshot before you go on.".replace("  ", " ")

    async def _pause(self) -> None:
        self.agent.hands.check()  # 사용자가 멈추거나 다른 말을 했다
        await asyncio.sleep(0.015)

    async def _show(self, n: int) -> None:
        x0, y0, x1, y1 = self._places[n]
        await asyncio.to_thread(self.agent.body.dodge, (x0 + x1) // 2, (y0 + y1) // 2)
        self.agent.taught += 1
        words = f"{self.agent.taught}. {self.steps[n]['say']}"
        self.agent.emit("annotate", marks=[{"shape": "box", "at": (x0 - 6, y0 - 6), "to": (x1 + 6, y1 + 6), "text": words}],
                        seconds=0, layer="guide")
        self._point(n)
        self.agent.emit("say", text=words)

    def _point(self, n: int) -> None:
        x0, y0, x1, y1 = self._places[n]
        self.agent.emit("point", at=((x0 + x1) // 2, (y0 + y1) // 2))

    # ------------------------------------------------------------ 했는지 알아채기

    async def _wait(self, n: int, deadline: float) -> str:
        """이 단계를 할 때까지 기다린다. 다 했으면 빈 글, 못 했으면 그 까닭."""
        kind, start = self.steps[n].get("do", "click"), self._since
        before, missed, odd, moved, last = 0.0, 0.0, 0.0, 0.0, self._looks[n]
        while time.perf_counter() < deadline:
            await self._pause()
            for at, spot, button in self._presses():
                if kind == "type":
                    if n + 1 < len(self.steps) and self.watch.keyed_at > start and self._inside(n + 1, spot):
                        return ""  # 다 쓰고 바로 다음 것을 눌렀다. 그 클릭은 다음 단계가 센다
                    self._since = at
                    continue
                self._since = at
                if kind == "change":
                    continue
                if not self._inside(n, spot) or button != ("right" if kind == "right_click" else "left"):
                    missed = at
                elif kind != "double_click" or at - before < TWICE:
                    return ""
                else:
                    before = at
            now = time.perf_counter()
            if missed and now - missed > 0.7 and not self.watch.pressing:  # 다른 곳을 눌렀다
                if self.screen.changes(missed, now):
                    return "Then they clicked somewhere other than the marked place, and the screen changed."
                self._point(n)
                missed = 0.0
            if kind == "type":
                if self.watch.keyed_at > start and now - self.watch.keyed_at > TYPED:
                    self._since = now
                    return ""
                continue
            if now - odd < 0.15:
                continue
            odd, look = now, self._look(self.steps[n])
            if kind == "change":
                if _differs(look, last):
                    moved, last = now, look
                if moved and now - moved > 0.6:
                    return ""
            elif self._inside(n, win.cursor(), 60) or _alike(self._looks[n], look):  # 지금 하고 있는 중일 수 있다
                moved = 0.0
            else:
                moved = moved or now
                if now - moved > OTHER:
                    return f"Step {n + 1} is not done, and its place looks different now."
        return f"Step {n + 1} was not done within {self.timeout_s:.0f} s in all. Ask whether they need help."

    def _presses(self) -> list[tuple[float, tuple[int, int], str]]:
        """새로 누른 것들. 우리 패널을 누른 것은 뺀다."""
        fresh = [press for press in list(self.watch.presses) if press[0] > self._since]
        return [press for press in fresh if win.window_pid(win.window_at(*press[1])) != win.OWN_PID]

    def _inside(self, n: int, spot: tuple[int, int], margin: int = MARGIN) -> bool:
        x0, y0, x1, y1 = self._places[n]
        return x0 - margin <= spot[0] <= x1 + margin and y0 - margin <= spot[1] <= y1 + margin

    # ------------------------------------------------------------ 표시한 자리의 그림

    def _look(self, step: dict) -> np.ndarray:
        part = self.screen.crop(step["region"])
        down, across = (min(12, side // 6) for side in part.shape[:2])  # 고른 칸의 테두리는 색이 자주 바뀌므로 뺀다
        return cv2.cvtColor(part[down:part.shape[0] - down, across:part.shape[1] - across], cv2.COLOR_BGR2GRAY)

    async def _gone(self, n: int) -> bool:
        """앞 단계를 하는 동안 이 단계의 자리가 달라졌는가. 화면이 가라앉을 틈을 준다."""
        end = time.perf_counter() + 0.5
        if self.steps[n].get("do") == "type" and self.watch.keyed_at > self._since:
            return False  # 벌써 쓰기 시작해서 달라진 것이다
        while not _alike(self._looks[n], self._look(self.steps[n])):
            if time.perf_counter() > end:
                return True
            await self._pause()
        return False


def _alike(before: np.ndarray, now: np.ndarray) -> bool:
    """같은 것이 그 자리에 있는가. 눌리거나 커서가 올라와 색만 바뀐 단추는 같은 것으로 본다."""
    first, second = (cv2.absdiff(image, cv2.medianBlur(image, 15)) for image in (before, now))
    blank = [np.count_nonzero(lines > 25) < 60 for lines in (first, second)]  # 빈 칸. 깜박이는 커서쯤은 없는 셈 친다
    if any(blank):
        return all(blank)
    return bool(np.corrcoef(first.ravel(), second.ravel())[0, 1] > SAME)


def _differs(before: np.ndarray, now: np.ndarray) -> bool:
    return np.count_nonzero(cv2.absdiff(before, now) > 25) > before.size * 0.02
