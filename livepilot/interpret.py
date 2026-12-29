"""말하는 도중에 다른 나라 말로 옮겨 화면에 띄우기.

문장이 끝나기를 기다리지 않는다. 그때까지 받아쓴 말을 가장 빠른 모델에게 연결 세 개로 겹쳐 보내고, 말이 이어지면 다시
옮겨 고쳐 띄운다. 그래서 문장이 끝나기 전에는 뒤쪽 번역이 바뀔 수 있다.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING

from . import prompt
from .ears import SENTENCE, Ears
from .eyes import lane

if TYPE_CHECKING:
    from .agent import Agent

LANES = 3
EVERY = 0.3  # 이어지는 말을 이 간격(초)보다 자주 묻지 않는다
FEW = 2  # 이어지는 말이 이만큼(낱말)은 되어야 옮긴다
LONGEST = 140  # 문장이 끝난 표시가 없어도 이만큼(글자) 길어지면 다음 문장으로 친다
BEFORE = 2  # 뜻을 알 수 있게 함께 보내는 앞 문장 수
RENEW = 60  # 이만큼 물었으면 새 대화로 바꾼다
ROOM = 400  # 답의 가장 긴 길이(토큰)
STYLE = {"korean": "\n\nWrite 해요체."}  # 없으면 반말과 존댓말이 섞인다. 영어로 옮길 때도 붙였더니 답이 0.5초 늦어졌다
TRAILED = re.compile(r"(\.{2,}|…)+$")  # 받아쓰기가 말끝을 흐린 표시
CLOSED = re.compile(r"[.?!。？！…]$")  # 번역이 문장으로 끝났다
# 뒷말이 와야 뜻이 생기는 영어 끝말. 그대로 물으면 "from their"를 "차량과 주택에서"처럼 지어낸다.
LOOSE = re.compile(r"([\s,.…]+(a|an|the|this|that|these|those|my|your|his|her|its|our|their|of|to|from|in|on|at|by|for|with|about|"
                   r"into|over|under|between|before|after|until|since|and|or|but|because|if|when|while|than|as|so|is|are|was|"
                   r"were|be|been|has|have|had|will|would|can|could|should|very|more))*[\s,.。…]*$", re.IGNORECASE)


class Interpreter:
    def __init__(self, agent: Agent, language: str, wishes: Callable[[], list[str]] = list):
        """`wishes`는 어떻게 옮길지 사용자가 도중에 한 말."""
        system = prompt.INTERPRETER.format(language=language) + STYLE.get(language.lower(), "")
        self.language, self.delays, self._wishes = language, [], wishes
        self._lanes = [lane(agent, 0, system, RENEW, most=ROOM) for _ in range(LANES)]
        self._idle = deque(range(LANES))
        self._asked: dict[int, tuple[str, bool]] = {}  # 문장마다 마지막으로 물은 말과, 그때 끝난 문장이었는가
        self._coming: set[int] = set()  # 마지막으로 물은 답이 아직 오지 않은 문장
        self._shown: dict[int, tuple[float, str]] = {}  # 문장마다 물은 때와 번역
        self._sent = 0.0

    @property
    def cost(self) -> float:
        return sum(lane.cost for lane in self._lanes)

    async def close(self) -> None:
        await asyncio.gather(*(lane.close() for lane in self._lanes), return_exceptions=True)

    def latest(self) -> str:
        """마지막 두 문장의 번역. 한 문장에 한 줄이라, 새 말이 와도 앞줄은 흔들리지 않는다."""
        return "\n".join(text for _, (_, text) in sorted(self._shown.items())[-2:])

    async def run(self, ears: Ears) -> None:
        await asyncio.gather(*(self._turns(index, ears) for index in range(LANES)))

    async def _turns(self, index: int, ears: Ears) -> None:
        self._idle.remove(index)
        await self._lanes[index].ask("This sentence, complete: OK.", None)  # 첫 질문은 2초 넘게 걸려 말이 나오기 전에 치른다
        self._idle.append(index)
        while True:
            said = sentences(ears)
            for number in [n for n in self._shown if n >= len(said)]:
                del self._shown[number]  # 두 문장으로 들렸던 말이 한 문장으로 합쳐졌다
            job = self._next(said) if self._idle[0] == index else None
            if job is None:
                await asyncio.sleep(0.02)
                continue
            self._idle.popleft()
            await self._translate(index, *job)
            self._idle.append(index)

    def _next(self, said: list[tuple[str, bool]]) -> tuple[int, str, bool, str] | None:
        """다음에 옮길 문장의 번호와 말, 끝났는지, 그 앞의 말. 앞 문장부터 옮긴다."""
        now = time.perf_counter()
        for number, (text, whole) in list(enumerate(said))[-4:]:
            text = text if whole else LOOSE.sub("", text)
            last, was_whole = self._asked.get(number, ("", False))
            if text.rstrip(" .。…") == last.rstrip(" .。…") and (
                    was_whole or not whole or number in self._coming
                    or CLOSED.search(self._shown.get(number, (0.0, ""))[1])):
                continue  # 이미 옮겼다. 중간에서 멈춘 번역만 한 번 더 옮긴다. 다 된 것을 또 물으면 맞던 말이 틀려지기도 한다
            if not whole and (now - self._sent < EVERY or len(text.split()) < FEW):
                continue
            self._asked[number], self._sent = (text, whole), now
            self._coming.add(number)
            return number, text, whole, " ".join(before for before, _ in said[max(0, number - BEFORE):number])
        return None

    async def _translate(self, index: int, number: int, text: str, whole: bool, before: str) -> None:
        asked, shown = time.perf_counter(), self._shown.get(number, (0.0, ""))[1]
        question = self._wishes() + ([f"Earlier, already translated, leave it out: {before}"] if before else [])
        if shown:
            question.append(f"On the screen for this sentence so far: {shown}")
        question.append(f"This sentence, {'complete' if whole else 'still going on'}: {text}")
        answer = (await self._lanes[index].ask("\n".join(question), None)).strip()
        if self._asked.get(number, ("",))[0] == text:
            self._coming.discard(number)
        if answer and asked > self._shown.get(number, (0.0, ""))[0]:  # 더 새로 물은 답이 먼저 왔으면 버린다
            self._shown[number] = asked, answer
            self.delays.append(time.perf_counter() - asked)


def sentences(ears: Ears) -> list[tuple[str, bool]]:
    """들은 말을 문장으로 묶는다. 둘째 값은 그 문장이 끝났는가."""
    said, open_text = [], ""
    for _, text in list(ears.lines):
        if text.startswith("("):
            continue
        if LOOSE.search(bare := TRAILED.sub("", text))[1]:
            text = bare  # "... is that..."은 잠깐 쉰 것이지 끝난 문장이 아니다
        if _apart(open_text, text):
            said.append((open_text, True))
            open_text = ""
        open_text = f"{open_text} {text}".strip()
        if SENTENCE.search(open_text) or len(open_text) > LONGEST:
            said.append((open_text, True))
            open_text = ""
    if _apart(open_text, ears.running):
        said.append((open_text, True))
        open_text = ""
    if open_text := f"{open_text} {ears.running}".strip():
        said.append((open_text, False))
    return said


def _apart(before: str, after: str) -> bool:
    """마침표가 빠졌어도 새 문장인가. 영어처럼 대문자가 있는 말은 잠깐 쉰 뒤 대문자로 시작하면 새 문장으로 본다."""
    return (len(before.split()) >= FEW and after[:1].isupper() and not after.startswith(("I ", "I'"))
            and not before.endswith(",") and not LOOSE.search(before)[1])  # "... is that" 뒤에는 말이 더 온다
