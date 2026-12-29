"""계속 지켜보는 눈.

Claude는 영상을 받지 못하고 그림만 받는다. 그래서 가장 빠른 모델에게 작은 그림을 여러 연결로 겹쳐 보내고, 그때마다
정해 준 상황 가운데 하나만 고르게 한다. 답 하나에 0.6초쯤 걸리지만 겹쳐 보내므로 1초에 네 번쯤 판단하고, 상황이
바뀐 지 0.7초쯤이면 안다. 무엇을 할지는 미리 정해 두었으므로 이 모델의 답이 새로운 동작을 만들어 내지는 못한다.
"""

from __future__ import annotations

import asyncio
import statistics
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

import cv2
import numpy as np

from . import config, prompt
from .aside import Aside
from .film import Film
from .labels import Tags
from .player import Game, Track
from .screen import jpeg_block
from .seeker import JUMPS, PAUSE, SHEET, WATCH, Reel, Shot, chosen, report, sheet

if TYPE_CHECKING:
    from .agent import Agent

LANES = 3  # 겹쳐 묻는 연결 수. 더 늘려도 답 하나에 걸리는 시간은 줄지 않는다
GAP = 0.15  # 그림을 보내는 간격(초)
ENOUGH = 120.0  # 장면을 찾느라 막대를 누르는 가장 긴 시간(초)
LONG = 512  # 보내는 그림의 긴 변(픽셀)
RENEW = 150  # 연결 하나로 이만큼 물었으면 새 대화로 바꾼다. 그림이 쌓일수록 느려진다
NONE = "N"

Heard = Callable[[str], Awaitable[None]]


class ApiLane:
    """Claude API로 묻는 연결 하나. 앞의 질문은 기억하지 않는다."""

    fresh, slow_start = True, False

    def __init__(self, agent: Agent, tier: config.Tier, system: str = prompt.EYES, renew: int = RENEW, most: int = 20):
        """`most`는 생각하지 않고 답할 때 가장 긴 길이(토큰)."""
        self.agent, self.tier, self.system, self.most, self.cost = agent, tier, system, most, 0.0
        self._client: Any = None

    async def open(self) -> None:
        """물을 때 연결해도 늦지 않다."""

    async def ask(self, question: str, picture: dict | None, heard: Heard | None = None) -> str:
        from . import api

        if self._client is None:
            self._client = api.client(self.agent.settings.base_url)
        # 생각하지 않고 바로 답하게 한다. 생각을 끌 수 없는 모델은 답이 잘리지 않게 넉넉히 준다.
        quick = self.tier.name == "haiku"
        options = {"thinking": {"type": "disabled"}} if quick else {}
        reply = await self._client.messages.create(
            model=self.tier.model, max_tokens=self.most if quick else 2000, system=self.system,
            output_config={"effort": "low"}, **options,
            messages=[{"role": "user", "content": _content(question, picture)}])
        self.cost += self.tier.cost(reply.usage)
        answer = "".join(block.text for block in reply.content if block.type == "text")
        if heard:
            await heard(answer)
        return answer

    async def close(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.close()


def _content(question: str, picture: dict | None) -> list[dict]:
    return [*([picture] if picture else []), {"type": "text", "text": question}]


def lane(agent: Agent, rank: int, system: str, renew: int = RENEW, most: int = 20):
    """작은 질문을 묻는 연결 하나. `rank`는 config.helper의 것과 같다."""
    tier = config.helper(agent.tier, rank)
    if tier.provider != "claude":
        from .wires import WireLane as Lane
    else:
        Lane = ApiLane
    return Lane(agent, tier, system, renew, most)


class Story:
    """답이 뒤섞여 와도 찍은 순서대로 읽어, 상황이 바뀐 순간만 골라낸다.

    한 연결은 앞서 한 틀린 답을 되풀이하곤 한다. 그래서 보던 연결이 답을 바꾸었거나 다른 연결도 같은 답을 했을 때만
    상황이 바뀐 것으로 친다. 진짜로 바뀐 순간에는 먼저 본 연결이 답을 바꾸므로 늦어지지 않는다."""

    def __init__(self, count: int, confirm: int):
        self.count, self.confirm = count, confirm
        self.now: int | None = None  # 지금 상황의 번호. -1이면 해당 없음
        self.events: list[tuple[float, int]] = []
        self.judged = 0
        self._newest, self._maybe, self._times = -1.0, None, 0
        self._last: dict[int, tuple[float, int]] = {}  # 연결마다 마지막 답
        self._doubt = False

    def read(self, at: float, answer: str, lane: int = 0) -> int | None:
        """새로 시작된 상황의 번호를 돌려준다. 바뀐 것이 없으면 None."""
        letter = answer.strip()[:1].upper()
        number = -1 if letter == NONE else ord(letter) - 65 if letter else 99
        if at <= self._newest or not -1 <= number < self.count:
            return None  # 더 새 그림의 답을 이미 들었거나, 알아들을 수 없는 답이다
        self._newest, self.judged = at, self.judged + 1
        before, self._last[lane] = self._last.get(lane), (at, number)
        if number == self.now:
            self._doubt = self._doubt and not all(said == number for _, said in self._last.values())
            self._maybe, self._times = None, 0
            return None
        since = self.events[-1][0] if self.events else -1.0
        agreed = any(other != lane and when > since and said == number for other, (when, said) in self._last.items())
        if not agreed and (before is None or before[1] == number):
            self._doubt = True
            return None  # 이 연결 혼자만의 생각이다
        self._times = self._times + 1 if number == self._maybe else 1
        self._maybe = number
        if self._times < self.confirm:
            return None
        self.now, self._maybe, self._times = number, None, 0
        self._doubt = False
        self.events.append((at, number))
        return number

    def begun(self, number: int, seen: bool = False) -> int:
        """이 상황이 시작된 횟수. `seen`이면 지켜보기 시작할 때 이미 그랬던 것은 빼고, 시작되는 것을 본 것만 센다."""
        return sum(each == number for _, each in self.events[int(seen):])

    @property
    def unsure(self) -> bool:
        """더 물어봐야 하는가. 그림이 그대로여도 답이 갈려 있으면 다시 묻는다."""
        return self.now is None or self._maybe is not None or self._doubt


class Eyes:
    def __init__(self, agent: Agent):
        self.agent = agent
        self._lanes: dict[tuple[bool, str], list] = {}  # 신중한지와 지침마다 연결 몇 개

    async def close(self) -> None:
        lanes, self._lanes = [each for group in self._lanes.values() for each in group], {}
        await asyncio.gather(*(each.close() for each in lanes), return_exceptions=True)

    def one(self, system: str, careful: bool = False):
        """가끔 하나씩 묻는 연결."""
        return self._ready(careful, system, 300, 1)[0]

    def _ready(self, careful: bool, system: str, most: int = 20, count: int = LANES, renew: int = RENEW) -> list:
        lanes = self._lanes.setdefault((careful, system), [])
        while len(lanes) < count:
            lanes.append(lane(self.agent, int(careful), system, renew, most))
        return lanes

    async def _open(self, lanes: list, question: str, look: Callable[[], dict]) -> list:
        """연결을 모두 열고, 유난히 늦은 첫 질문도 미리 치러 둔다. 그 답은 버린다.

        그 시간을 지켜보는 시간에서 빼면, 짧게 지켜볼 때 아무것도 못 보고 끝난다."""
        async def ready(lane) -> None:
            fresh = lane.fresh
            await lane.open()
            if fresh and lane.slow_start:
                await lane.ask(question, look())

        opening = [asyncio.create_task(ready(each)) for each in lanes]
        try:
            while not all(task.done() for task in opening):
                self.agent.hands.check()  # 그동안에도 사용자가 멈출 수 있다
                await asyncio.wait(opening, timeout=0.03)
            for task in opening:
                task.result()
        except BaseException:
            for task in opening:
                task.cancel()
            await asyncio.gather(*opening, return_exceptions=True)
            await self.close()
            raise
        return lanes

    async def play(self, goal: str, region: list[int], allow_click: Callable[[int, int], None],
                   allow_key: Callable[[str], None], seconds: float, click: bool = True, keys: list[dict] | None = None,
                   until: str = "", max_count: int = 0, careful: bool = False, aside: Aside | None = None) -> str:
        """`seconds`초 동안 `goal`에 맞는 것을 그때그때 찾아 누른다."""
        agent, aside = self.agent, aside or Aside(self.agent)
        if not 1 <= seconds <= 300:
            raise ValueError("seconds must be 1 to 300")
        track = Track(agent.screen, region)
        game = Game(track, agent.hands, allow_click, allow_key, click, keys or [], max_count)
        question = Game.question(goal, track.size, click, keys or [], until)
        began, delays, done, acting = time.perf_counter(), [], asyncio.Event(), asyncio.Lock()
        aside.look = track.now
        aside.so_far = lambda: (f"{game.clicks} clicks and {game.presses} key presses in "
                                f"{time.perf_counter() - began:.0f} of {seconds:.0f} s.")

        lanes = await self._open(self._ready(careful, prompt.PLAYER, 60), question, track.now)
        began = time.perf_counter()

        async def ask(index: int, lane, at: float, picture: dict) -> None:
            version = aside.version
            answer = await lane.ask("\n".join([question, *aside.expected()]), picture)
            delays.append(time.perf_counter() - at)
            async with acting:
                if await aside.holds(version) and not done.is_set():
                    agent.hands.check()
                    await asyncio.to_thread(game.do, at, answer)
                    if game.over:
                        done.set()

        await self._keep_asking(lanes, seconds, done,
                                _patient(aside, track, lambda: game.hopeful), ask, track.remember)
        passed = time.perf_counter() - began
        if not game.judged:
            return f"Watched {passed:.1f} s, but got no usable judgement."
        why = ("max_count was reached" if max_count and game.clicks + game.presses >= max_count else
               "what you were waiting for happened" if game.over else "the time was up")
        return (f"Clicked {game.clicks} times and pressed keys {game.presses} times in {passed:.1f} s, by {game.judged} "
                f"judgements, each {statistics.median(delays):.1f} s after its moment. {game.lost} targets were gone before "
                f"the click. Ended because {why}. Look at the screenshot to see how it went.")

    async def label(self, what: str, seconds: float, region: list[int] | None = None, until: str = "",
                    aside: Aside | None = None) -> str:
        """`seconds`초 동안 `what`에 맞는 것마다 이름표를 붙이고 따라다니게 한다."""
        agent, aside = self.agent, aside or Aside(self.agent)
        if not 1 <= seconds <= 600:
            raise ValueError("seconds must be 1 to 600")
        track = Track(agent.screen, region or [0, 0, *agent.screen.size])
        tags, question, shown = Tags(track), Tags.question(what, track.size, until), []
        placing = asyncio.Lock()  # 답이 겹쳐 와도 자리는 하나씩 찾는다. 한꺼번에 하면 서로 느려져 첫 이름표가 늦게 뜬다
        aside.look = track.now
        aside.so_far = lambda: "labels now: " + ("; ".join(tag.text for tag in tags.tags) or "none")
        lanes = await self._open(self._ready(True, prompt.LABELER, 200), question, track.now)  # 상자는 작은 모델이 덜 맞고 더 느리다
        began, delays, done = time.perf_counter(), [], asyncio.Event()

        def step() -> None:
            nonlocal shown
            track.remember()
            now = tags.follow(time.perf_counter())
            if now != shown:
                shown = now
                agent.emit("labels", items=now)

        async def ask(index: int, lane, at: float, picture: dict) -> None:
            version = aside.version
            answer = await lane.ask("\n".join([question, *aside.expected(), *tags.known()]), picture)
            delays.append(time.perf_counter() - at)
            async with placing:
                found = await asyncio.to_thread(tags.find, at, answer, time.perf_counter())  # 그동안에도 떠 있는 이름표는 움직인다
                if await aside.holds(version) and not done.is_set():
                    tags.read(at, answer, time.perf_counter(), found)
                    if tags.over:
                        done.set()

        try:
            await self._keep_asking(lanes, seconds, done, _patient(aside, track, lambda: not tags.tags), ask, step)
        finally:
            agent.emit("labels", items=[])
        passed = time.perf_counter() - began
        if not tags.judged:
            return f"Watched {passed:.1f} s, but got no usable judgement."
        names = ", ".join(f"'{text}' {time_shown:.0f} s" for text, time_shown in sorted(tags.shown.items(), key=lambda x: -x[1]))
        return (f"Showed labels for {passed:.1f} s, by {tags.judged} judgements, each {statistics.median(delays):.1f} s after its "
                f"moment, and moved them along meanwhile. How long each was up: {names or 'none was'}.")

    async def follow(self, situations: list[dict], fires: list[Callable[[], None] | None], seconds: float,
                     region: list[int] | None = None, motion: bool = False, careful: bool = False,
                     confirm: int = 1, board: list[str] | None = None, aside: Aside | None = None) -> str:
        """`seconds`초 동안 지켜보다가 상황이 시작될 때마다 정해 둔 일을 한다."""
        agent, screen, aside = self.agent, self.agent.screen, aside or Aside(self.agent)
        if not 1 <= seconds <= 600 or not 1 <= confirm <= 5:
            raise ValueError("seconds must be 1 to 600 and confirm 1 to 5")
        names = [each["name"] for each in situations]
        if unknown := set(board or ()) - set(names):
            raise ValueError(f"board names no situation: {', '.join(unknown)}")
        region = region or [0, 0, *screen.size]
        screen.crop(region)  # 잘못된 영역이면 시작하기 전에 알린다
        question = "Choices:\n" + "\n".join(f"{chr(65 + n)}: {each['name']}: {each['when']}"
                                            for n, each in enumerate(situations)) + f"\n{NONE}: none of these"
        aside.look = lambda: _View(screen, region, False).shot(True, always=True)[1]
        lanes = await self._open(self._ready(True, prompt.FILM, 40, renew=40) if board else self._ready(careful, prompt.EYES),
                                 question, aside.look)
        film = Film(screen, region, len(situations), seconds) if board else None  # 셀 때는 사이에 지나간 것도 놓치지 않는다
        story, view = film or Story(len(situations), confirm), film or _View(screen, region, motion)
        done, delays, began, acting = asyncio.Event(), [], time.perf_counter(), asyncio.Lock()
        aside.look = film.look if film else lambda: view.shot(True, always=True)[1]
        aside.so_far = lambda: self._report(situations, story, began, delays, board)

        shown: list = []

        def score(seconds: float = 0) -> None:
            lines = [(name, story.begun(names.index(name), seen=True)) for name in board or ()]
            if lines and (lines != shown or seconds):
                shown[:] = lines
                agent.emit("board", lines=lines, seconds=seconds)

        async def answered(lane: int, at: float, version: int, answer: str) -> None:
            delays.append(time.perf_counter() - at)
            async with acting:  # 앞의 동작이 끝난 뒤에 다음 상황을 처리한다
                holds = await aside.holds(version)  # 아니면 사용자가 방금 한 말을 모르고 한 답이다
                if film:
                    numbers = film.read(at, answer)  # 그래도 센다. 지나간 순간은 다시 물을 수 없다
                    score()
                else:
                    numbers = [story.read(at, answer, lane)] if holds else []
                for number in numbers if holds else []:
                    if number is None or number < 0 or done.is_set():
                        continue
                    agent.hands.check()
                    if fires[number]:
                        await asyncio.to_thread(fires[number])
                    if situations[number].get("say"):
                        agent.emit("say", text=situations[number]["say"])
                    if situations[number].get("stop"):
                        done.set()

        async def ask(index: int, lane, at: float, picture: dict) -> None:
            version = aside.version
            words = "\n".join([question, *aside.expected()])
            if film:
                await answered(index, at, version, await lane.ask(words, picture))
            else:  # 첫 글자만 들으면 된다
                await lane.ask(words, picture, lambda answer: answered(index, at, version, answer))

        score()
        try:
            await self._keep_asking(lanes, seconds, done, _patient(aside, view, lambda: not film and story.unsure), ask,
                                    view.remember, lambda: film is not None and film.rest)
        finally:
            if film:
                film.close()
            score(8)  # 마지막 점수는 잠시 남겨 둔다
        return self._report(situations, story, began, delays, board)

    async def seek(self, what: str, region: list[int], start: list[int], end: list[int],
                   allow_click: Callable[[int, int], None], length_s: float = 0, every: bool = False,
                   play: list[int] | None = None, watch: bool = False) -> str:
        """재생 막대를 눌러 가며 `what`이 보이는 곳을 찾아 그 자리에 멈춰 둔다. `every`면 끝까지 보고 모두 찾는다.

        느리게 불러오는 영상은 얼마쯤 눌러 보고, 그래도 없으면 처음부터 틀어 지켜본다. `watch`면 처음부터 그렇게 한다."""
        agent, began = self.agent, time.perf_counter()
        if watch and not length_s:
            raise ValueError("To watch the video, length_s is needed: how many seconds lie between start and end.")
        reel = Reel(agent.screen, agent.hands, allow_click, region, start, end, play)
        ask_app = lambda: agent.body.inspector.slider(*agent.screen.to_desktop([(start[0] + end[0]) // 2, start[1]]))
        await asyncio.to_thread(ask_app)  # 브라우저는 처음 물으면 그때부터 준비하므로 미리 한 번 묻는다
        if await asyncio.to_thread(reel.playing):
            raise ValueError(f"The video is playing. {PAUSE}")
        reel.trust(await asyncio.to_thread(ask_app))
        *lanes, judge = self._ready(True, prompt.SEEKER, 40, LANES + 1, 40)
        free: asyncio.Queue = asyncio.Queue()
        for lane in lanes:
            free.put_nowait(lane)
        shots, seen, found, judging = [], [], asyncio.Event(), asyncio.Lock()
        waiting, since, cut = [], time.perf_counter(), False  # 아직 묻지 않은 그림과, 마지막으로 물은 때
        rolled, sure = None, True  # 틀어서 어디까지 보았는가. 멈춘 자리의 그림을 확인했는가
        question = f"Looking for: {what}\nWhich pictures show it?"

        async def ask(some: list[Shot]) -> None:
            lane = await free.get()
            try:
                hits = chosen(await lane.ask(question, sheet(some)), len(some))
            finally:
                free.put_nowait(lane)
            if every:
                seen.extend(some[n].at for n in hits)
                return
            for n in hits:  # 작은 그림에서 본 것은 크게 다시 보고 정한다
                async with judging:
                    if not found.is_set() and chosen(await judge.ask(question, sheet([some[n]])), 1):
                        seen.append(some[n].at)
                        found.set()

        async def idle(tasks: list[asyncio.Task], seconds: float, until_found: bool) -> None:
            """답이 다 오기를 기다린다. 그동안에도 사용자가 끼어들면 바로 멈춘다."""
            limit = time.perf_counter() + seconds
            while not all(task.done() for task in tasks) and not (until_found and found.is_set()) and time.perf_counter() < limit:
                agent.hands.check()
                await asyncio.wait([task for task in tasks if not task.done()], timeout=0.03,
                                   return_when=asyncio.FIRST_COMPLETED)

        tasks: list[asyncio.Task] = []

        def send(now: bool = False) -> None:
            """모인 그림을 묻는다. 느리게 모이면 다 모이지 않아도 묻는다. 앞의 질문이 실패했으면 여기서 그 오류를 낸다."""
            nonlocal waiting, since
            if len(waiting) == SHEET or waiting and (now or time.perf_counter() - since > 2):
                tasks.append(asyncio.create_task(ask(waiting)))
                waiting, since = [], time.perf_counter()
            for task in tasks:
                if task.done():
                    task.result()

        async def roll() -> float:
            """처음부터 틀어 놓고 지켜본다. 어디까지 보았는지를 돌려준다. 틀어지지 않으면 0."""
            if not await asyncio.to_thread(reel.roll, length_s):
                return 0.0
            if reel.opening.fresh:
                shots.append(reel.opening)
                waiting.append(reel.opening)
            while not found.is_set() and not reel.over:
                if (shot := await asyncio.to_thread(reel.watch, 0.25)) is not None:
                    shots.append(shot)
                    waiting.append(shot)
                send()
            place, over = reel.place, reel.over
            await asyncio.to_thread(reel.halt, not over)
            return place

        try:
            places = deque(reel.places(length_s))
            count, measuring = len(places), reel.measuring
            tried: set[float] = set()
            while places and not found.is_set():
                if rolled is None and (watch and not (measuring and len(shots) < 4) or reel.slow and 0 < length_s <= WATCH and (
                        every or len(shots) >= JUMPS[0] and time.perf_counter() - began > JUMPS[1] * length_s)):
                    rolled = await roll()
                    if rolled:
                        break
                if cut := time.perf_counter() - began > ENOUGH:
                    break
                at = places.popleft()
                shots.append(shot := await asyncio.to_thread(reel.shoot, at))
                if shot.fresh:
                    waiting.append(shot)
                elif at not in tried:  # 다 불러오기 전에 떠났다. 다른 곳을 다 본 뒤에 한 번만 다시 간다
                    tried.add(at)
                    places.append(at)
                if measuring and not (measuring := reel.measuring):
                    for spot in reel.margins(count):  # 받은 양 끝의 바깥에 영상이 조금 더 있다
                        places.insert(min(SHEET, len(places)), spot)
                send()
            if not found.is_set():
                send(now=True)
            await idle(tasks, 60, until_found=True)
            at = seen[0] if found.is_set() else None
            if rolled and at is not None:  # 답을 듣는 동안 지나쳤다. 흐른 시간으로 잰 자리 둘레에서 그 장면을 다시 찾는다
                for spot in reel.around(at):
                    shot = await asyncio.to_thread(reel.shoot, spot)
                    async with judging:
                        sure = shot.fresh and bool(chosen(await judge.ask(question, sheet([shot])), 1))
                    if sure:
                        at = spot
                        break
                await asyncio.to_thread(reel.halt)
            elif at is not None and at != shots[-1].at:
                await asyncio.to_thread(reel.shoot, at)  # 찾은 자리로 돌아간다
            await idle(tasks, 1.5, until_found=False)
            for task in tasks:
                if task.done():
                    task.result()
        finally:
            if not all(task.done() for task in tasks) or any(task.cancelled() or task.exception() for task in tasks):
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                await self.close()  # 답을 듣다 만 연결은 다시 쓸 수 없다
            agent.spend(sum(lane.cost for lane in (*lanes, judge)))
            for lane in (*lanes, judge):
                lane.cost = 0.0
        return report(shots, seen, at, time.perf_counter() - began, length_s, reel.pace, cut, rolled, sure, reel)

    async def _keep_asking(self, lanes: list, seconds: float, done: asyncio.Event, shoot: Callable[[], tuple | None],
                           ask: Callable[..., Awaitable[None]], remember: Callable[[], None],
                           rest: Callable[[], bool] = lambda: False) -> None:
        """`seconds`초가 지나거나 `done`이 될 때까지 연결들이 돌아가며 새 그림을 묻는다. 그 뒤에도 `rest`면 남은 것을 마저 묻는다."""
        agent, began, sent = self.agent, time.perf_counter(), 0.0
        idle = deque(range(len(lanes)))  # 쉬고 있는 연결. 오래 쉰 것부터 묻는다

        async def look(index: int, lane) -> None:
            nonlocal sent
            while not done.is_set() and ((now := time.perf_counter()) - began < seconds or rest()):
                shot = shoot() if now - sent >= GAP and idle[0] == index else None
                if shot is None:
                    await asyncio.sleep(0.015)
                    continue
                idle.popleft()
                sent = now
                await ask(index, lane, *shot)
                idle.append(index)

        async def guard() -> None:
            while not done.is_set() and time.perf_counter() - began < seconds + 3:
                agent.hands.check()  # 사용자가 멈추거나 끼어들었다
                remember()
                await asyncio.sleep(0.03)

        tasks = [asyncio.create_task(look(n, lane)) for n, lane in enumerate(lanes)]
        watching, finished = asyncio.create_task(guard()), asyncio.gather(*tasks)
        try:
            await asyncio.wait({watching, finished}, return_when=asyncio.FIRST_COMPLETED)
            if watching.done():
                watching.result()  # 끼어들었으면 여기서 오류가 난다
                await asyncio.wait({finished}, timeout=2)
            if finished.done():
                finished.result()
        finally:
            watching.cancel()
            if not all(task.done() for task in tasks) or any(task.cancelled() or task.exception() for task in tasks):
                for task in tasks:  # 하나가 오류로 끝나면 `finished`를 취소해도 나머지는 멈추지 않는다
                    task.cancel()
                await asyncio.gather(*tasks, finished, return_exceptions=True)
                await self.close()  # 답을 듣다 만 연결은 다시 쓸 수 없다
            agent.spend(sum(lane.cost for lane in lanes))
            for lane in lanes:
                lane.cost = 0.0

    @staticmethod
    def _report(situations: list[dict], story: Story | Film, began: float, delays: list[float], board: list[str] | None = None) -> str:
        passed = time.perf_counter() - began
        if not story.judged:
            return f"Watched {passed:.1f} s, but got no usable judgement."
        names = [each["name"] for each in situations]
        counts = ", ".join(f"{name} {story.begun(n, seen=name in (board or ()))}" for n, name in enumerate(names))
        first = story.events[0][1] if story.events else -1
        if first >= 0 and names[first] in (board or ()):
            counts += f" (not counting that it seemed to be so already when the watching began: {names[first]})"
        line = "; ".join(f"{at - began:.1f} s {names[n] if n >= 0 else 'none'}" for at, n in story.events[-80:])
        how = "every tenth of a second judged" if isinstance(story, Film) else f"with {story.judged} judgements"
        return (f"Watched {passed:.1f} s, {how}, each {statistics.median(delays):.1f} s after its "
                f"moment. How often each began: {counts}. What the picture showed from when on: {line}.")


def _patient(aside: Aside, view: _View | Track | Film, again: Callable[[], bool]) -> Callable[[], tuple | None]:
    """새 그림을 내준다. 사용자가 무슨 말을 했으면 그대로인 그림도 새로 본다."""
    known = aside.version

    def shoot() -> tuple[float, dict] | None:
        nonlocal known
        if known != aside.version:
            known = aside.version
            view.forget()
        return view.shot(again())

    return shoot


class _View:
    """지켜보는 자리의 그림. 그대로면 다시 보내지 않아 사용량을 아낀다."""

    def __init__(self, screen, region: list[int], motion: bool):
        self.screen, self.region, self.motion = screen, region, motion
        self._last: np.ndarray | None = None
        self._shown = 0  # 지금 그림을 몇 번 보냈나
        self._recent: deque[tuple[float, np.ndarray]] = deque(maxlen=12)  # 0.1초마다 하나

    def _now(self, long: int) -> np.ndarray:
        part = self.screen.crop(self.region)
        scale = min(1.0, long / max(part.shape[:2]))
        return cv2.resize(part, (max(1, round(part.shape[1] * scale)), max(1, round(part.shape[0] * scale))),
                          interpolation=cv2.INTER_AREA)

    def remember(self) -> None:
        now = time.perf_counter()
        if self.motion and (not self._recent or now - self._recent[-1][0] >= 0.1):
            self._recent.append((now, self._now(LONG * 3 // 4)))

    def forget(self) -> None:
        """무엇을 보냈는지 잊는다. 그대로인 그림도 다시 보낸다."""
        self._last = None

    def shot(self, unsure: bool, always: bool = False) -> tuple[float, dict] | None:
        """새 그림은 서로 다른 연결 둘이 보게 두 번 보내고, 답이 갈리면 몇 번 더 보낸다. `always`면 세지 않고 늘 준다."""
        now, image = time.perf_counter(), self._now(LONG * 3 // 4 if self.motion else LONG)
        same = self._last is not None and np.count_nonzero(
            cv2.absdiff(image, self._last).max(axis=2) > 16) < image.shape[0] * image.shape[1] * 0.0005
        if not always:
            if self.motion and not (self._recent and now - self._recent[0][0] >= 0.6):
                return None  # 지나간 모습이 모이기 전에 물으면, 서 있던 것도 방금 움직인 것으로 보곤 한다
            if same and self._shown >= (8 if unsure else 2):
                return None
            self._shown = self._shown + 1 if same else 1
            self._last = image
        if self.motion:  # 0.2초 간격의 네 순간. 오른쪽 아래가 지금이다
            before = [min(self._recent, key=lambda kept: abs(now - back - kept[0]))[1] if self._recent else image
                      for back in (0.6, 0.4, 0.2)]
            image = np.vstack([np.hstack([before[0], before[1]]), np.hstack([before[2], image])])
        return now, jpeg_block(image, quality=75)
