"""하던 일을 끊지 않고, 도중에 한 말을 받아들이기.

지켜보기, 보고 누르기, 바로바로 설명하기는 몇 분씩 이어진다. 그동안 한 말마다 일을 끊고 큰 모델에게 처음부터 다시 맡기면
몇 초를 놓친다. 그래서 가장 빠른 모델이 그 말이 무엇인지만 먼저 가른다. 하던 일을 조금 바꾸는 말이면 사용자의 말을 그대로
눈에게 전하고, 보이는 것을 묻는 말이면 그 자리에서 답한다. 그 밖의 말이면 전처럼 일을 끊고 큰 모델에게 넘긴다.
"""

from __future__ import annotations

import asyncio
import logging
from collections import deque
from collections.abc import Callable, Coroutine
from typing import TYPE_CHECKING

from . import prompt
from .words import t

if TYPE_CHECKING:
    from .agent import Agent

log = logging.getLogger(__name__)

SAID = "The user has just said: "
CHANGE, QUESTION, REMARK, OTHER = "AQNB"
PATIENCE = 4.0  # 가르는 답이 이만큼(초) 넘게 걸리면 큰 모델에게 넘긴다
CHOICES = """\
A: it changes or adds to what this task looks for, picks, avoids or tells, and the task as described above can do that
Q: it asks something about what the picture shows, what is said there, or how this task has gone so far
N: it asks for nothing, such as praise, thanks or a passing remark
B: anything else"""


def describe(name: str, args: dict) -> str:
    """하던 일을, 무엇까지 할 수 있는지 알 수 있게 적는다."""
    if name == "narrate" and not args.get("tell", True):
        return ("It hears what is said in a playing video or stream and shows it as captions translated into "
                f"{args['translate']} while it is being said. It can change how it translates, but not the language, and it can do "
                "nothing else.")
    if name == "narrate":
        return ("It watches a moving picture, hears its sound and tells the user live, sentence by sentence, what happens. "
                f"It can tell anything about that picture and sound, in any language and manner. The user's wish: {args['wish']}")
    if name == "play":
        return "\n".join([f"It looks at a picture again and again and picks by judgement what to do. Goal: {args['goal']}",
                          "It can click anything in the picture." if args.get("click", True) else "It cannot click.",
                          *(f"It can press {each['key']}: {each['when']}" for each in args.get("keys") or []),
                          "It cannot press any other key."])
    if name == "label":
        return ("It looks at a picture again and again and pins short texts to things in it, which follow them as they move. It can "
                f"label anything in that picture with any words, and it can do nothing else. What to label: {args['what']}")
    lines = ["It looks at a picture again and again. Each time one of these begins, it does what was prepared for it, and it can "
             "do nothing else:"]
    for each in args["situations"]:
        then = each.get("then") or {}
        does = [f"press {then.get('text')}" if then.get("action") == "key" else "click a prepared place"] if then else []
        does += [f"tell the user '{each['say']}'"] if each.get("say") else []
        lines.append(f"- {each['name']}: {each['when']} -> {' and '.join(does) or 'note the time'}")
    return "\n".join(lines)


class Aside:
    """일 하나가 도는 동안 사용자가 한 말. `with`로 감싼 동안 에이전트가 새 말을 여기로 보낸다.

    말뜻을 가리는 데도 0.6초쯤 걸린다. 그동안 바꾸는 말이라면 필요할 판단과, 묻는 말이라면 필요할 답을 미리 받아 둔다.
    다만 뜻을 알기 전에는 아무것도 누르거나 말하지 않는다."""

    def __init__(self, agent: Agent, task: str = ""):
        self.agent, self.task = agent, task
        self.version = 0  # 눈에게 주는 말이 바뀔 때마다 는다
        self.look: Callable[[], dict | None] = lambda: None  # 지금 그림
        self.so_far: Callable[[], str] = lambda: "nothing"  # 그동안의 경과
        self._changes: list[str] = []
        self._heard: list[tuple[str, str]] = []  # 받아들인 말과, 그 말이 어떻게 되었는가
        self._waiting: deque[tuple[str, bool]] = deque()  # 아직 뜻을 가리지 않은 말
        self._owed: list[tuple[str, bool]] = []  # 묻는 말인 줄은 알지만 아직 답하지 못한 말
        self._new, self._settled, self._turn = asyncio.Event(), asyncio.Event(), asyncio.Lock()
        self._settled.set()
        self._jobs: set[asyncio.Task] = set()
        self._open: list = []  # 답을 듣고 있거나, 듣다 만 연결

    async def __aenter__(self) -> Aside:
        self.agent.aside = self
        self._start(self._listen())
        return self

    async def __aexit__(self, *_) -> None:
        self.agent.aside = None
        jobs = list(self._jobs)
        for job in jobs:
            job.cancel()
        await asyncio.gather(*jobs, return_exceptions=True)
        await asyncio.gather(*(lane.close() for lane in self._open), return_exceptions=True)
        if not self.agent.stopping:
            for text, more in [*self._owed, *self._waiting]:  # 받아들이기 전에 일이 끝났다
                self.agent.steer(text, more)

    def hear(self, text: str, more: bool = False) -> None:
        self._waiting.append((text, more))
        self.version += 1
        self._settled.clear()
        self._new.set()

    def added(self) -> list[str]:
        """하던 일에 덧붙일, 지금까지 바뀐 것. 사용자의 말을 그대로 옮긴다."""
        return self._rules(self._changes)

    def expected(self) -> list[str]:
        """아직 뜻을 가리지 않은 말도 바꾸는 말로 치고 미리 덧붙인 것. 그 답은 `holds`로 확인하고 쓴다."""
        return self._rules([*self._changes, *(text for text, _ in self._waiting)])

    async def holds(self, version: int) -> bool:
        """방금 한 말의 뜻을 가릴 때까지 기다린다. `version`일 때 물은 답을 그대로 써도 되면 참."""
        await self._settled.wait()
        return version == self.version

    def report(self) -> str:
        """큰 모델에게 알릴, 그동안 사용자가 한 말."""
        return "\n".join(["\nWhile this ran, the user also said to you:",
                          *(f"- {text} ({outcome})" for text, outcome in self._heard)]) if self._heard else ""

    @staticmethod
    def _rules(changes: list[str]) -> list[str]:
        return ["The user has changed this since. Where it differs from the above, only what they said last counts:",
                *(f"- {text}" for text in changes)] if changes else []

    def _start(self, work: Coroutine) -> asyncio.Task:
        job = asyncio.create_task(work)
        self._jobs.add(job)
        job.add_done_callback(self._jobs.discard)
        return job

    # ------------------------------------------------------------ 말 하나를 받아들이기

    async def _listen(self) -> None:
        if self.agent.eyes.one(prompt.ASIDE).slow_start:  # 첫 질문은 2초 넘게 걸려 미리 치러 둔다
            warm = self._start(self._answer("(nothing yet, just say OK)"))
            try:
                await self._sort("(nothing yet)")
            except Exception as error:
                log.info("말뜻을 가리는 연결을 미리 열지 못했습니다: %r", error)
            await warm
        while True:
            while not self._waiting:
                self._settled.set()
                self._new.clear()
                await self._new.wait()
            text, more = self._waiting[0]
            answer = self._start(self._answer(text))
            try:
                kind = await asyncio.wait_for(self._sort(text), PATIENCE)
            except Exception as error:
                log.warning("말뜻을 가리지 못했습니다: %r", error)
                kind = OTHER
            self._waiting.popleft()
            if kind == CHANGE:
                self._changes.append(text)
                self._keep(text, "the running task was changed accordingly at once")
                self.agent.emit("notice", text=t("멈추지 않고 바로 반영했습니다."))
            elif kind == OTHER:
                self.agent.steer(text, more)
            else:
                self.version += 1  # 바꾸는 말이 아니었으니, 그렇게 치고 미리 본 것은 버린다
                if kind == QUESTION:
                    self._owed.append((text, more))
                    self._start(self._deliver(text, more, answer))
                else:
                    self._keep(text, "taken as a remark that asks for nothing")

    async def _deliver(self, text: str, more: bool, answer: asyncio.Task) -> None:
        said = await answer
        self._owed.remove((text, more))
        if not said:
            self.agent.steer(text, more)
            return
        self._keep(text, f"you answered at once: {said}")
        self.agent.emit("say", text=said, live=True, urgent=True)

    def _keep(self, text: str, outcome: str) -> None:
        self._heard.append((text, outcome))
        self.agent.remember(text)

    # ------------------------------------------------------------ 묻기

    async def _sort(self, text: str) -> str:
        """말뜻을 가린다."""
        letter = (await self._ask(self.agent.eyes.one(prompt.ASIDE), [SAID + text, "", CHOICES]))[:1].upper()
        return letter if letter in (CHANGE, QUESTION, REMARK) else OTHER

    async def _answer(self, text: str) -> str:
        """지금 그림과 그동안의 경과를 보고 답을 만든다. 만들지 못하면 빈 글."""
        async with self._turn:
            try:
                return await self._ask(self.agent.eyes.one(prompt.ANSWERER, careful=True),
                                       [f"So far: {self.so_far()}", "", f"The user asks: {text}"], self.look())
            except Exception as error:
                log.warning("물음에 답하지 못했습니다: %r", error)
                return ""

    async def _ask(self, lane, words: list[str], picture: dict | None = None) -> str:
        if lane in self._open:  # 지난번에 답을 듣다 말았다. 그대로 물으면 그 답이 섞인다
            self._open.remove(lane)
            await lane.close()
        self._open.append(lane)
        answer = await lane.ask("\n".join(["The running task:", self.task, *self.added(), "", *words]), picture)
        self._open.remove(lane)
        self.agent.spend(lane.cost)
        lane.cost = 0.0
        return answer.strip()
