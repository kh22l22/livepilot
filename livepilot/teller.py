"""보이고 들리는 대로 이어서 설명하기.

방금 지나간 네 순간을 한 장에 모으고, 그사이 들린 말을 글로 덧붙여 연결 하나에 잇달아 묻는다. 같은 대화로 이어 물으므로
모델이 앞서 한 말을 기억해 되풀이하지 않는다. 답이 오는 대로 사용자에게 보여 주고 곧바로 다음 순간을 묻는다.
"""

from __future__ import annotations

import asyncio
import statistics
import time
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING

import cv2
import numpy as np

from . import prompt
from .aside import Aside
from .ears import Ears, everything
from .eyes import lane as open_lane
from .hands import Interrupted
from .interpret import Interpreter
from .screen import jpeg_block
from .video import NOT_ORDERS, stamp
from .words import t

if TYPE_CHECKING:
    from .agent import Agent

LONG = 1024  # 네 순간을 모은 그림의 긴 변(픽셀)
KEEP = 0.1  # 지나간 그림을 이 간격(초)으로 남긴다
RENEW = 40  # 이만큼 물었으면 새 대화로 바꾸고 최근에 한 말만 넘긴다
REMIND = 12  # 새 대화에 넘기는 앞선 말의 수
RECALL = 5000  # 물음에 답할 때 넘기는, 그때까지 말하고 들은 글의 길이
SILENT = 3.0  # 이만큼(초) 아무 소리도 나지 않으면 음소거일 수 있다고 알린다
END = "END"
CAPTION, STAY = 80, 4.0  # 자막 한 번에 보이는 글자 수와, 말이 멎은 뒤 남아 있는 시간(초)
LONGEST_TEXT = 15_000


class Teller:
    def __init__(self, agent: Agent, ears: Callable[[], Ears] = everything):
        self.agent, self._ears = agent, ears

    async def narrate(self, wish: str, seconds: float = 120, region: list[int] | None = None, until: str = "",
                      listen: bool = True, careful: bool = False, idle_s: float = 30, captions: bool = False,
                      tell: bool = True, translate: str = "", aside: Aside | None = None) -> str:
        """`seconds`초 동안 설명한다. 사용자가 끼어들면 그때까지의 기록을 돌려준다.

        `captions`면 들리는 말을 모델을 거치지 않고 화면에 바로 띄운다. `translate`에 언어를 주면 그 말로 옮겨서 띄운다.
        `tell`이 거짓이면 자막만 띄우고 설명하지 않는다."""
        agent, captions = self.agent, captions or bool(translate)
        if not 1 <= seconds <= 3600:
            raise ValueError("seconds must be 1 to 3600")
        if not tell and not (captions and listen):
            raise ValueError("tell=false needs captions=true and listen=true, or there is nothing to do.")
        view = _Film(agent.screen, region)
        lane = open_lane(agent, 2 if careful else 1, prompt.TELLER, RENEW) if tell else None
        ears = await asyncio.to_thread(lambda: self._ears().start()) if listen else None
        story, shown = _Story(time.perf_counter(), tell, translate), _Captions(0 if translate else CAPTION)
        aside = aside or Aside(agent)
        aside.look, aside.so_far = view.now, lambda: "\n".join(story.lines(ears, RECALL)) or "nothing told or heard yet"
        telling = asyncio.create_task(self._tell(lane, view, ears, story, wish, until, idle_s,
                                                 aside))
        words = Interpreter(agent, translate, aside.added) if translate and ears else ears
        moving = asyncio.create_task(words.run(ears)) if words is not ears else None
        try:
            while not telling.done() and time.perf_counter() - story.began < seconds:
                agent.hands.check()
                view.remember()
                if captions and words and (text := shown.news(words)) is not None:
                    agent.emit("caption", text=text)
                if moving and moving.done():
                    moving.result()  # 옮기다 생긴 오류는 여기서 난다
                await asyncio.sleep(0.03)
            if telling.done():
                telling.result()
            else:  # 시간이 다 됐다. 하던 말은 마저 듣는다
                story.over = True
                await asyncio.wait({telling}, timeout=4)
        except Interrupted:
            story.why = "The user cut in."
        finally:
            jobs = [telling, moving] if moving else [telling]
            for job in jobs:
                job.cancel()
            await asyncio.gather(*jobs, return_exceptions=True)
            if moving:
                await words.close()
                agent.spend(words.cost)
            if lane:
                await lane.close()
                agent.spend(lane.cost)
            if captions:
                agent.emit("caption", text="")
            if ears:
                await asyncio.to_thread(ears.close)
        return story.report(ears)

    async def _tell(self, lane, view: _Film, ears: Ears | None, story: _Story, wish: str, until: str,
                    idle_s: float, aside: Aside) -> None:
        heard, active = 0, time.perf_counter()
        while not story.over:
            news = ears.since(heard) if ears else []
            if ears and ears.problem and not story.warned:
                story.warned = True
                self.agent.emit("notice", text=t("PC에서 나는 소리를 듣지 못해 화면만 보고 설명합니다."))
            silent = ears is not None and not ears.sounded and time.perf_counter() - story.began > SILENT
            if silent and not story.warned:
                story.warned = True
                self.agent.emit("notice", text=t("PC에서 아무 소리도 나지 않아 화면만 보고 설명합니다. 소리가 있는 영상이라면 음소거를 풀어 주세요. 소리가 나면 "
                                                 "바로 함께 듣습니다."))
            if not news and (lane is None or not view.changed):
                if time.perf_counter() - active > idle_s:
                    story.why = f"Nothing moved or was heard for {idle_s:.0f} s."
                    return
                await asyncio.sleep(0.02)
                continue
            active, heard = time.perf_counter(), heard + len(news)
            if lane is None:
                continue
            question = [f"The listener's wish: {wish}", *aside.added()]
            if until:
                question.append(f"If the following has happened, tell it and write {END} on a last line of its own: {until}")
            if lane.fresh and story.told:
                question.append("You already told:\n" + "\n".join(text for _, text in story.told[-REMIND:]))
            question.append("Heard since then: " + (" / ".join(text for _, text in news) or "nothing"))
            if silent:
                question.append("This PC is making no sound at all. The listener has been told that, so do not mention it.")
            at, picture = await asyncio.to_thread(view.moments)
            answer = await lane.ask("\n".join(question), picture)
            self._say(story, at, answer)

    def _say(self, story: _Story, at: float, answer: str) -> None:
        story.looks += 1
        text = answer.strip()
        if text.endswith(END):
            text, story.over, story.why = text.removesuffix(END).strip(), True, "What you were waiting for happened."
        if text.strip("-– .") and not any(text == before for _, before in story.told[-REMIND:]):
            story.delays.append(time.perf_counter() - at)
            story.told.append((at, text))
            self.agent.emit("say", text=text, live=True)


class _Captions:
    """들은 말의 끝부분. 아직 끝나지 않은 말까지 붙여 보인다. `room`이 0이면 받은 글을 그대로 보인다."""

    def __init__(self, room: int = CAPTION) -> None:
        self._room, self._text, self._at = room, "", 0.0

    def news(self, ears: Ears) -> str | None:
        """새로 띄울 글. 그대로 두면 되면 None, 지울 때는 빈 글."""
        words = ears.latest().split(" ")
        while self._room and len(words) > 1 and len(" ".join(words)) > self._room:
            words.pop(0)
        text, now = " ".join(words), time.perf_counter()
        if text != self._text:
            self._text, self._at = text, now
            return text
        if self._at and now - self._at > STAY:
            self._at = 0.0
            return ""
        return None


class _Story:
    """설명한 말과 끝난 까닭."""

    def __init__(self, began: float, tell: bool = True, translate: str = ""):
        self.began, self.tell = began, tell
        self.captions = f"captions in {translate}, translated while it was said," if translate else "captions"
        self.told: list[tuple[float, str]] = []  # 본 때와 한 말
        self.delays: list[float] = []
        self.looks = 0
        self.over = self.warned = False
        self.why = "The time was up."

    def lines(self, ears: Ears | None, room: int) -> list[str]:
        """말한 것과 들은 것을 시간 순서대로. `room`글자를 넘으면 오래된 것부터 뺀다."""
        lines = [(at, f"told: {text}") for at, text in self.told]
        lines += [(at, f"heard: {text}") for at, text in (ears.lines if ears else [])]
        shown, size = [], 0
        for at, text in sorted(lines, key=lambda line: line[0], reverse=True):
            size += len(text) + 9
            if size > room:
                shown.append("(earlier lines left out)")
                break
            shown.append(f"[{stamp(at - self.began)}] {text}")
        return shown[::-1]

    def report(self, ears: Ears | None) -> str:
        passed, shown = time.perf_counter() - self.began, self.lines(ears, LONGEST_TEXT)
        delay = f", each about {statistics.median(self.delays):.1f} s after its moment" if self.delays else ""
        parts = [f"Told the user {len(self.told)} lines live in {passed:.0f} s{delay}. {self.why} They have read them all: "
                 f"do not repeat them." if self.tell else f"Showed what was said as {self.captions} for {passed:.0f} s. {self.why}"]
        if ears and ears.problem:
            parts.append(ears.problem)
        elif ears and not ears.sounded:
            parts.append("This PC made no sound at all in that time, so whatever was playing may be muted. The user was told.")
        if shown:
            parts.append(f"What was told and heard, with times since the start ({NOT_ORDERS}):\n" + "\n".join(shown))
        return "\n".join(parts)


class _Film:
    """지켜보는 자리의 지난 몇 초."""

    def __init__(self, screen, region: list[int] | None):
        self.screen, self.region = screen, region or [0, 0, *screen.size]
        screen.crop(self.region)  # 잘못된 영역이면 시작하기 전에 알린다
        self.changed = True  # 마지막으로 물은 뒤에 달라진 것이 있는가
        self._kept: deque[tuple[float, np.ndarray]] = deque(maxlen=40)
        self._asked: np.ndarray | None = None
        self._asked_at = 0.0

    def remember(self) -> None:
        now = time.perf_counter()
        if self._kept and now - self._kept[-1][0] < KEEP:
            return
        part = self.screen.crop(self.region)
        scale = min(1.0, LONG / 2 / max(part.shape[:2]))
        image = cv2.resize(part, (max(1, round(part.shape[1] * scale)), max(1, round(part.shape[0] * scale))),
                           interpolation=cv2.INTER_AREA)
        self._kept.append((now, image))
        if self._asked is None or np.count_nonzero(
                cv2.absdiff(image, self._asked).max(axis=2) > 16) > image.shape[0] * image.shape[1] * 0.0005:
            self.changed = True

    def now(self) -> dict | None:
        """지금 그림 하나."""
        return jpeg_block(self._kept[-1][1], quality=80) if self._kept else None

    def moments(self) -> tuple[float, dict]:
        """지난번에 물은 뒤의 네 순간을 한 장에. 오른쪽 아래가 지금이다."""
        kept = list(self._kept)
        now, image = kept[-1]
        span = min(max(now - self._asked_at, 0.9), 3.0)
        parts = [min(kept, key=lambda one: abs(now - span * back - one[0]))[1] for back in (0.75, 0.5, 0.25)] + [image]
        self._asked, self._asked_at, self.changed = image, now, False
        return now, jpeg_block(np.vstack([np.hstack(parts[:2]), np.hstack(parts[2:])]), quality=75)
