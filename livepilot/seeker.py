"""영상을 건너뛰며 장면 찾기.

처음부터 지켜보면 영상 길이만큼 걸린다. 사람은 재생 막대의 여기저기를 눌러 보며 찾는다. 여기서도 막대를 전체에 걸쳐 성기게
누르고 나서 그 사이를 메워 가며, 누를 때마다 나온 그림을 남긴다. 무엇이 보이는지는 `eyes.py`가 그림을 모아 모델에게 묻는다.

누를 때마다 몇 초씩 불러오는 영상에서는, 그보다 짧은 장면은 눌러 보는 것보다 그냥 틀어 두는 편이 빨리 찾고 놓치지도 않는다.
그래서 그런 영상은 얼마쯤만 눌러 보고 처음부터 틀어 지켜본다.
"""

from __future__ import annotations

import re
import statistics
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np

from .hands import Hands
from .screen import jpeg_block

SHEET, ACROSS = 6, 3  # 한 번에 묻는 그림의 수와 한 줄에 놓는 수
TILE, LARGE = 320, 800  # 모아서 물을 때와 하나만 물을 때의 긴 변(픽셀)
QUIET = 0.07  # 그림이 바뀐 뒤 이만큼(초) 그대로면 다 나온 것이다
STEADY = 0.6  # 한가운데만 바뀌었을 때는 이만큼(초) 그대로여야 다 나온 것으로 본다
UNKNOWN = 4.0  # 얼마나 빨리 나오는 영상인지 아직 모를 때 기다리는 시간(초)
SURE = 3.0  # 빨리 나오던 영상이면, 이만큼(초) 기다려도 그대로일 때 정말 같은 그림으로 본다
PATIENCE = 10.0  # 눌러도 그림이 그대로일 때 기다리는 가장 긴 시간(초). 아직 불러오는 중일 수 있다
LIMIT = 3.0  # 새 그림이 나오고도 계속 바뀌기만 하면 이만큼(초) 뒤에 그대로 쓴다
SLOW = 1.0  # 한 곳에 이보다(초) 오래 걸리면 느리게 불러오는 영상이다
WATCH = 300.0  # 느린 영상이 이 길이(초)까지면, 눌러 봐서 없을 때 묻지 않고 처음부터 틀어 본다
JUMPS = 12, 0.2  # 그러기 전에 눌러 볼 곳의 수와, 누르는 데 쓸 시간(영상 길이의 몇 배)
EACH, CUT = 1.0, 0.3  # 틀어 놓은 영상은 이만큼(초)마다, 또 그림의 이만큼이 한꺼번에 바뀌면 곧바로 본다
STUCK = 30.0  # 틀어 놓은 영상이 이만큼(초) 그대로면 더 나오지 않는 것으로 본다
AROUND = 0.3, -0.4, 1.0, -1.2, 1.8, -2.5, 3.0  # 지켜보다 찾은 장면으로 돌아갈 때 눌러 볼 자리(초). 흐른 시간으로 잰 자리라 조금 어긋난다
SMALL = 160, 90  # 바뀌었는지 견주는 그림의 크기
PAUSE = "Pause it first, for example with a click into the picture or the space key, and call again."
NARROW = 16  # 막대의 찾을 구간이 화면에서 이보다(픽셀) 좁으면 서로 다른 곳을 누를 수 없다
NEAR = 0.06  # 영상의 진짜 끝이 받은 자리에서 막대 길이의 이만큼 안에 있으면, 끝을 가리키려다 어긋난 것이다
APART = 0.5  # 거의 같은 자리를 이보다(초) 빨리 다시 누르면 더블클릭이 된다


@dataclass(frozen=True)
class Shot:
    at: float  # 막대에서의 자리. 0이 처음, 1이 끝
    image: np.ndarray
    fresh: bool = True  # 그 자리의 그림이 맞는가. 아니면 다 불러오기 전에 그만 기다린 것이다


def spread(length_s: float = 0) -> list[list[float]]:
    """눌러 볼 자리들을 여섯씩. 앞의 두 묶음만으로도 영상 전체를 한 번 훑고, 뒤로 갈수록 그 사이를 메운다."""
    rounds = 4 if not length_s else 2 if length_s <= 96 else 4 if length_s <= 240 else 8 if length_s <= 960 else 16
    count = rounds * SHEET * 2
    order = [0]
    while len(order) < rounds:  # 0 2 1 3처럼, 이미 본 자리들의 한가운데부터
        order = [2 * n for n in order] + [2 * n + 1 for n in order]
    points = [[(first + rounds * n + 0.5) / count for n in range(SHEET * 2)] for first in order]
    halves = [half for each in points for half in (each[:SHEET], each[SHEET:])]
    return [halves[1], halves[0], *halves[2:]]  # 영상은 흔히 맨 앞에 서 있다. 먼 곳부터 눌러야 그림이 바뀌어, 얼마나 빨리 나오는지 안다


class Reel:
    """재생 막대를 눌러 그 자리의 그림을 얻는다."""

    def __init__(self, screen, hands: Hands, allow_click: Callable[[int, int], None], region: list[int],
                 start: list[int], end: list[int], play: list[int] | None = None, slider=None):
        if end[0] <= start[0] or abs(end[1] - start[1]) > 10:
            raise ValueError("start and end must be the left and the right end of the timeline, or of a part of it, at the same height.")
        self.screen, self.hands, self.allow_click, self.region = screen, hands, allow_click, region
        self.start, self.end = screen.to_desktop(start), screen.to_desktop(end)
        if self.end[0] - self.start[0] < NARROW:
            raise ValueError("That part of the timeline is too narrow on the screen to click into different places. Make the player larger, "
                             "for example full screen, and call again with the part as it is there.")
        left, right = screen.to_desktop(region[:2])[0], screen.to_desktop([region[2] - 1, region[1]])[0]
        self._across = lambda x: (x - left) / max(right - left, 1) * SMALL[0]
        inside = (start[1] - region[1]) / (region[3] - region[1])  # 막대가 그림의 어느 높이에 있는가. 1이 맨 아래
        self._below = round(SMALL[1] * (inside - 0.12)) if 0.5 < inside <= 1.02 else SMALL[1]  # 겹쳐 있는 막대는 견주지 않는다
        self._popup = 0.5 < inside <= 1.2  # 막대에 커서를 대면 그 위에 작은 미리 보기가 뜨는 재생기가 많다
        self._button = screen.to_desktop(play or [(region[0] + region[2]) // 2, (region[1] + region[3]) // 2])  # 누르면 재생하거나 멈춘다
        self.first, self.last = 0.0, 1.0  # 영상의 진짜 처음과 끝이 막대의 어디인가. 받은 자리가 조금 안쪽이면 0보다 작거나 1보다 크다
        self._slider, self._value = None, None  # 앱이 알려 주는 재생 막대와 마지막으로 들은 시각
        self._known: list[tuple[int, float]] = []  # 누른 자리(픽셀)와 그때 앱이 알려 준 시각
        self.trust(slider)
        self._ruler: tuple[float, float] | None = None  # 시각 = 앞의 것 + 뒤의 것 × 자리(픽셀)
        self._began = self._moved = self._idle = 0.0  # 틀어 놓은 영상이 움직이기 시작한 때, 마지막으로 바뀐 때, 불러오느라 멎어 있던 시간
        self._lag: dict[float, float] = {}  # 틀어 놓고 본 자리마다, 까닭을 모르고 멎어 있던 시간(초)
        self._waits: deque[float] = deque(maxlen=9)
        self._last = -9.0, self.start[0]
        self._endless = 0  # 눌러도 그림이 멎지 않은 것이 잇달아 몇 번인가
        self._missed = 0  # 새 그림을 못 본 것이 잇달아 몇 번인가
        self._same = 0  # 끝까지 기다려도 그림이 그대로인 것이 잇달아 몇 번인가

    def places(self, length_s: float = 0) -> list[float]:
        """눌러 볼 자리들을 누를 차례대로. 좁은 막대에서 같은 픽셀이 되는 자리는 한 번만 누른다."""
        spots: dict[int, float] = {}
        for points in spread(length_s):
            for at in points:
                spots.setdefault(self._spot(at)[0], at)
        order = list(spots.values())
        if self.measuring:  # 멀리 떨어진 세 곳부터 눌러야 자리와 시각을 정확히 견준다
            for wide in (0.5, 0.1, 0.9):
                order.insert(0, order.pop(min(range(len(order)), key=lambda n: abs(order[n] - wide))))
        return order

    # ------------------------------------------------------------ 막대의 진짜 양 끝과 시각

    def trust(self, slider) -> None:
        """앱이 알려 준 것이 받은 자리에 있는 막대면 그것으로 잰다."""
        if slider and slider.high > slider.low and slider.left - 12 <= self.start[0] and self.end[0] <= slider.right + 12:
            self._slider, self._value = slider, slider.value()

    @property
    def measuring(self) -> bool:
        """막대의 자리와 시각을 아직 견주는 중인가. 세 곳을 누르면 끝난다."""
        return self._slider is not None and self._ruler is None

    def _measure(self, x: int) -> None:
        """방금 누른 자리의 시각을 앱에게 물어, 막대의 어디가 몇 초인지 잰다. 모델이 그림을 보고 짚은 양 끝은 조금씩 어긋난다."""
        if not self.measuring:
            return
        until, slider = time.perf_counter() + 0.4, self._slider
        while (value := slider.value()) in (None, self._value) and time.perf_counter() < until:
            self.hands.pause(0.02)  # 그림보다 늦게 바뀌기도 한다
        if value in (None, self._value):
            return
        self._value = value
        if slider.low < value < slider.high:
            self._known.append((x, value))
        (x0, v0), *between, (x1, v1) = sorted(self._known) if len(self._known) > 1 else [(0, 0.0)] * 2
        if not between or x1 - x0 < (self.end[0] - self.start[0]) / 2:
            return
        slope = (v1 - v0) / (x1 - x0)
        if slope <= 0 or any(abs(v0 + slope * (x - x0) - v) > 0.03 * (slider.high - slider.low) for x, v in between):
            self._slider = None  # 한 줄로 이어지지 않으면 재생 막대가 아니다
            return
        self._ruler = v0 - slope * x0, slope
        left, wide = self.start[0], self.end[0] - self.start[0]
        first, last = ((edge - self._ruler[0]) / slope for edge in (slider.low, slider.high))
        if slider.left - 4 <= first < last <= slider.right + 4:
            first, last = (first - left) / wide, (last - left) / wide
            self.first = first if abs(first) < NEAR else 0.0  # 멀리 떨어져 있으면 영상의 일부만 찾으라는 것이다
            self.last = last if abs(last - 1) < NEAR else 1.0

    def margins(self, count: int) -> list[float]:
        """받은 양 끝의 바깥에 남은 자리들. 모두 `count`곳을 누를 때의 간격으로. 맨 처음은 들어가고, 화면이 비기 쉬운 맨 끝은 뺀다."""
        before, after = (max(away, 0.0) for away in (-self.first, self.last - 1))
        many = [max(1, round(away * count)) for away in (before, after)]
        return ([-before * (n + 1) / many[0] for n in range(many[0])] if before else []) + (
            [1 + after * (n + 0.5) / many[1] for n in range(many[1])] if after else [])

    def tell(self, at: float, length_s: float) -> tuple[float, float]:
        """막대의 그 자리가 몇 초이고 전체의 얼마인가. 앱이 알려 준 시각이 있으면 그것으로 잰다."""
        if self._ruler:
            low, high = self._slider.low, self._slider.high
            value = lambda spot: min(max(self._ruler[0] + self._ruler[1] * (self.start[0] + spot * (self.end[0] - self.start[0])), low), high)
            if not length_s or abs(value(1) - value(0) - length_s) < max(2.0, 0.07 * length_s):  # 값이 정말 초인가
                return (value(at) if length_s else 0.0), (value(at) - low) / (high - low)
        at = min(max(at, 0.0), 1.0)
        return at * length_s, at

    def _spot(self, at: float) -> tuple[int, int]:
        x, y = (round(a + at * (b - a)) for a, b in zip(self.start, self.end))
        return x, y

    def playing(self) -> bool:
        """재생 중인가. 그러면 누른 자리에 머물지 않으므로 먼저 멈춰야 한다."""
        self.hands.jump(*self.start)  # 커서를 대야 나타나는 단추들은 지금 나타나게 해 둔다
        self.hands.pause(0.25)
        until = time.perf_counter() + LIMIT
        while True:
            before, moved, wide = self._small(self.start[0]), 0, 0
            for _ in range(4):
                self.hands.pause(0.08)
                now = self._small(self.start[0])
                moved, wide, before = moved + _differ(before, now), wide + _differ(before, now, wide=True), now
            if wide >= 2 or moved < 2 or time.perf_counter() > until:  # 한가운데만 움직이면 불러오는 표시일 수 있으니 더 지켜본다
                return moved >= 2

    @property
    def pace(self) -> float:
        """누르고 새 그림이 다 나오기까지 보통 걸린 시간(초). 아직 모르면 0."""
        return statistics.median(self._waits) if self._waits else 0.0

    @property
    def slow(self) -> bool:
        """누를 때마다 오래 불러오는 영상인가. 몇 번 눌러 봐야 안다."""
        return len(self._waits) > 2 and self.pace > SLOW

    # ------------------------------------------------------------ 틀어 놓고 지켜보기

    def toggle(self) -> None:
        self.hands.pause(max(0.0, APART - (time.perf_counter() - self._last[0])))
        self.allow_click(*self._button)
        self.hands.check()
        self.hands.jump(*self._button)
        self.hands.pause(0.15)  # 커서를 대야 나타나는 단추일 수 있다
        self.hands.tap()
        self._last = time.perf_counter(), self._button[0]

    def halt(self, rolling: bool = False) -> None:
        """재생을 멈춘다. `rolling`은 틀림없이 재생 중이라는 뜻이다. 아니면 먼저 본다. 다 끝난 영상은 누르면 처음부터 다시 나온다."""
        for _ in range(3):
            if not rolling and not self._alive():
                return
            self.toggle()
            rolling = False

    def _alive(self) -> bool:
        """영상이 흐르고 있는가. 단추들이 사라지며 잠깐 바뀌는 것에 속지 않도록, 바뀐 때들이 벌어져 있는지 본다."""
        self.hands.pause(0.3)
        seq, seen, began, times = self.screen.frame.seq, self._small(self._button[0]), time.perf_counter(), []
        while (now := time.perf_counter()) - began < 1.2:
            self.hands.check()
            if (frame := self.screen.next_frame(seq, 0.03)) is not None:
                seq, small = frame.seq, self._small(self._button[0], frame=frame)
                if _differ(seen, small, wide=True):
                    seen = small
                    times.append(now)
        return len(times) > 2 and times[-1] - times[0] > 0.6

    def roll(self, length_s: float) -> bool:
        """찾을 구간의 맨 앞부터 튼다. 틀어졌는가. 틀기 전의 첫 그림은 `opening`에 남긴다."""
        self._from, self._length = self.first + 1 / max(self.end[0] - self.start[0], 1), length_s
        self.opening = self.shoot(self._from)
        self.toggle()
        self._seq, self._seen = self.screen.frame.seq, self._small()
        self._kept, self._spun, self._idle, self._unsure = (self._seen, 0.0), False, 0.0, 0.0
        self._moved = pressed = time.perf_counter()
        first = 0.0
        while time.perf_counter() - pressed < PATIENCE:
            self.hands.check()
            if self._next(0.03) is None:
                continue
            if not first or self._moved - first > 1:  # 늦게 나온 그림 한 장은 재생이 아니다. 잇달아 바뀌어야 한다
                first = self._moved
            elif self._moved - first > 0.3:
                self._began, self._idle, self._unsure = first, 0.0, 0.0
                return True
        return False

    def watch(self, seconds: float) -> Shot | None:
        """틀어 놓은 영상에서 다음에 볼 그림. 장면이 바뀌면 곧바로, 이어지면 `EACH`초마다 하나. `seconds` 동안 없으면 None."""
        until = time.perf_counter() + seconds
        while time.perf_counter() < until:
            self.hands.check()
            before, frame = self._seen, self._next(0.03)
            if frame is None:
                continue
            passed = time.perf_counter() - self._kept[1]
            if passed > EACH or passed > 0.2 and max(_part(before, self._seen), _part(self._kept[0], self._seen)) > CUT:
                self._kept, at = (self._seen, time.perf_counter()), self.place
                self._lag[at] = self._unsure
                return Shot(at, _fit(self.screen.crop(self.region, frame), LARGE))
        return None

    def _next(self, timeout: float):
        """영상이 바뀐 다음 화면. 한가운데만 바뀌고 있으면 불러오느라 멎은 것이라, 그동안은 영상이 흐르지 않은 것으로 센다."""
        frame = self.screen.next_frame(self._seq, timeout)
        if frame is None:
            return None
        self._seq, small, now = frame.seq, self._small(frame=frame), time.perf_counter()
        if not _differ(self._seen, small):
            return None
        if not _differ(self._seen, small, wide=True):
            self._spun = self._spun or now - self._moved > STEADY
            return None
        still = now - self._moved
        if self._spun:
            self._idle += still
        elif still > STEADY:  # 원래 멈춘 그림이었는지 불러오느라 멎었는지 모른다
            self._unsure += still
        self._seen, self._moved, self._spun = small, now, False
        return frame

    @property
    def place(self) -> float:
        """틀어 놓은 영상이 지금 막대의 어디쯤을 지나는가. 흐른 시간으로 잰 것이라 조금 어긋날 수 있다."""
        still = time.perf_counter() - self._moved
        passed = self._moved - self._began - self._idle + (0 if self._spun or still > STUCK else still)
        return min(self._from + passed / self._length, self.last)

    @property
    def over(self) -> bool:
        """찾을 구간의 끝까지 틀었거나 영상이 더 나오지 않는가. 멎었던 까닭을 모르는 동안은 덜 간 것으로 보고, 정말 멎을 때까지 둔다."""
        still = time.perf_counter() - self._moved
        surely = self._from + (self._moved - self._began - self._idle - self._unsure) / self._length
        return surely >= self.last or self.place >= self.last and still > 2 or still > STUCK

    def around(self, at: float) -> list[float]:
        """찾은 장면으로 돌아가려고 눌러 볼 자리들. 지켜보다 찾은 것이면 그 둘레의 여러 곳."""
        if at not in self._lag:
            return [at]
        spots: dict[int, float] = {}
        for off in AROUND:
            for late in (0.0, self._lag[at])[:1 + (self._lag[at] > 0.5)]:
                near = min(max(at + (off - late) / self._length, self.first), self.last)
                spots.setdefault(self._spot(near)[0], near)
        return list(spots.values())

    # ------------------------------------------------------------ 눌러 보기

    def _patience(self) -> tuple[float, bool]:
        """새 그림을 얼마나 기다릴까. 뒤의 것은, 그만큼 기다려도 그대로면 정말 같은 그림이라고 봐도 되는가.

        기다리다 말고 다른 곳을 누르면 불러오던 것이 끊긴다. 느린 곳에서 늘 같은 만큼만 기다리면 한 장도 못 본다. 그래서
        안 나올 때마다 두 배로 늘린다. 끝까지 기다려도 그대로이기를 두 번 하면, 원래 잘 바뀌지 않는 영상이다.
        """
        known = len(self._waits) > 2
        usual = max(4 * self.pace, 0.4 if known else UNKNOWN)
        most = min(max(SURE, 8 * self.pace), PATIENCE) if known else PATIENCE
        if self._same >= 2:
            return min(usual, most), True
        patience = min(usual * 2 ** self._missed, most)
        return patience, patience >= most

    def shoot(self, at: float) -> Shot:
        x, y = self._spot(at)
        if abs(x - self._last[1]) < 12:
            self.hands.pause(max(0.0, APART - (time.perf_counter() - self._last[0])))
        self.allow_click(x, y)
        self.hands.check()
        near = self._last[1], x
        seen, seq = self._small(*near), self.screen.frame.seq
        self.hands.jump(x, y)
        self.hands.tap()
        pressed, moved, arrived = time.perf_counter(), 0.0, 0.0  # 누른 때, 무엇이든 마지막으로 바뀐 때, 새 그림이 나오기 시작한 때
        self._last = pressed, x
        patience, sure = self._patience()
        while True:
            self.hands.check()
            frame, now = self.screen.next_frame(seq, 0.01), time.perf_counter()
            if frame is not None:
                seq, small = frame.seq, self._small(*near, frame=frame)
                if _differ(seen, small):
                    moved, arrived = now, arrived or (now if _differ(seen, small, wide=True) else 0.0)
                    seen = small
            rest, waited = now - moved > QUIET, now - pressed
            if arrived and (rest or now - arrived > LIMIT):
                break
            if not arrived and (moved and now - moved > STEADY or waited > (PATIENCE if moved else patience)):
                break  # 한가운데만 바뀌고 멎었으면 거기만 다른 그림이다. 멎지 않으면 불러오는 표시가 도는 것이니 더 기다린다
        self._endless = self._endless + 1 if arrived and not rest else 0
        if self._endless > 1:
            raise ValueError("The picture never comes to rest after a click on the timeline, so the video is playing. " + PAUSE)
        if fresh := bool(moved and rest):
            self._waits.append(moved - pressed)
            self._missed = self._same = 0
        elif sure and not moved:
            fresh, self._missed, self._same = True, 0, self._same + 1
            if self._same > 1 and not self._waits:
                raise ValueError("Clicking the timeline does not change the picture. Either start and end are not on the timeline, or the "
                                 "video does not load. Take a screenshot and look at the player.")
        else:
            fresh = bool(arrived)
            self._missed += not fresh
        if fresh:
            self._measure(x)
        return Shot(at, _fit(self.screen.crop(self.region), LARGE), fresh)

    def _small(self, *near: int, frame=None) -> np.ndarray:
        """견주어 볼 작은 그림. 막대와, 커서 `near` 위에 뜨는 미리 보기는 지운다. 영상보다 먼저 바뀌어 속기 때문이다."""
        image = cv2.cvtColor(cv2.resize(self.screen.crop(self.region, frame), SMALL, interpolation=cv2.INTER_AREA),
                             cv2.COLOR_BGR2GRAY)
        image[self._below:] = 0
        for x in near if self._popup else ():
            middle = self._across(x)
            image[round(SMALL[1] * 0.5):, max(0, round(middle - SMALL[0] * 0.14)):max(0, round(middle + SMALL[0] * 0.14))] = 0
        return image


def _differ(one: np.ndarray, other: np.ndarray, wide: bool = False) -> bool:
    """다른 그림인가. `wide`면 한가운데는 빼고 본다. 거기에는 불러오는 동안 도는 표시와 재생 단추가 뜬다."""
    change = cv2.absdiff(one, other) > 10
    if wide:
        change[round(SMALL[1] * 0.3):round(SMALL[1] * 0.7), round(SMALL[0] * 0.4):round(SMALL[0] * 0.6)] = False
    return np.count_nonzero(change) >= 3


def _part(one: np.ndarray, other: np.ndarray) -> float:
    """그림의 얼마만큼이 크게 달라졌는가. 0에서 1."""
    return float((cv2.absdiff(one, other) > 25).mean())


def _fit(image: np.ndarray, long: int) -> np.ndarray:
    scale = min(1.0, long / max(image.shape[:2]))
    return cv2.resize(image, (max(1, round(image.shape[1] * scale)), max(1, round(image.shape[0] * scale))),
                      interpolation=cv2.INTER_AREA)


def sheet(shots: list[Shot]) -> dict:
    """그림 여러 장을 번호를 붙여 한 장으로. 번호는 그림을 가리지 않게 위에 따로 적는다."""
    if len(shots) == 1:
        return jpeg_block(shots[0].image, quality=82)
    cells = []
    for n, shot in enumerate(shots, 1):
        cell = cv2.copyMakeBorder(_fit(shot.image, TILE), 22, 2, 1, 1, cv2.BORDER_CONSTANT)
        cells.append(cv2.putText(cell, str(n), (4, 17), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (255, 255, 255), 1, cv2.LINE_AA))
    cells += [np.zeros_like(cells[0])] * (-len(cells) % ACROSS)
    return jpeg_block(np.vstack([np.hstack(cells[row:row + ACROSS]) for row in range(0, len(cells), ACROSS)]), quality=80)


def chosen(answer: str, count: int) -> list[int]:
    """답에 적힌 번호들을 0부터 센 것으로. 없다는 답이면 빈 목록."""
    return sorted({int(n) - 1 for n in re.findall(r"\d+", answer) if 1 <= int(n) <= count})


def report(shots: list[Shot], seen: list[float], at: float | None, passed: float, length_s: float, pace: float = 0,
           cut: bool = False, rolled: float | None = None, sure: bool = True, reel: Reel | None = None) -> str:
    """어디를 보았고 어디에서 보였는지. `at`은 지금 영상이 멈춰 있는 자리, `cut`은 시간이 다 되어 그만두었는가.

    `rolled`는 틀어서 어디까지 보았는가. 틀려고 했지만 틀어지지 않았으면 0이다. `sure`는 멈춘 자리의 그림을 확인했는가."""
    first, last = (reel.first, reel.last) if reel else (0.0, 1.0)

    def where(spot: float) -> str:
        seconds, share = reel.tell(spot, length_s) if reel else (spot * length_s, spot)
        return f"{clock(seconds)} ({share:.1%})" if length_s else f"{share:.1%}"

    looked = sorted(shot.at for shot in shots if shot.fresh)
    missed = len({shot.at for shot in shots} - set(looked))
    apart = max(b - a for a, b in zip([first, *looked], [*looked, last]))
    lines = [f"Looked at {len(looked)} places along the timeline in {passed:.1f} s, at most "
             f"{f'{apart * length_s:.0f} s' if length_s else f'{apart:.1%}'} apart."]
    if missed:
        lines.append(f"At {missed} more places the picture did not load in time: those were not looked at.")
    if cut:
        lines.append("Stopped there because the time was up, so not every planned place was looked at.")
    if rolled:
        lines.append(f"That includes playing it from the start to about {where(rolled)} and looking at every change of the picture.")
    elif rolled is not None:
        lines.append("Playing it through did not work: the click to play it changed nothing. Give the play button as `play`.")
    if pace > SLOW:
        lines.append(f"This video loads slowly, about {pace:.1f} s for each place. If the player has a quality setting, a lower one makes "
                     "another search faster.")
    if not seen and rolled and rolled > last - 0.03:
        return " ".join([*lines, "None of them showed it. Hardly anything was missed, so it is probably not in there, or it looks different "
                                 "from the description."])
    if not seen:
        if pace > SLOW and length_s and not rolled:
            lines.append(f"With `watch` it is played through instead, which misses hardly anything but takes about {clock(length_s)}.")
        return " ".join([*lines, "None of them showed it. It may be shorter than that, or look different: search the likeliest part again "
                                 "with start and end closer together, or describe it differently."])
    spots, group = sorted(seen), []
    for spot in spots:  # 사이에 없는 것으로 본 자리가 없으면 한 장면이다
        if group and not any(group[-1][-1] < other < spot for other in set(looked) - set(spots)):
            group[-1].append(spot)
        else:
            group.append([spot])
    for each in group:
        before = max((other for other in looked if other < each[0]), default=None)
        after = min((other for other in looked if other > each[-1]), default=None)
        lines.append(f"Seen at {', '.join(map(where, each))}; not at {where(before) if before is not None else 'any place before'} nor at "
                     f"{where(after) if after is not None else 'any place after'}.")
    if at is not None and not sure:
        lines.append(f"The video now stands at about {where(at)}, but the picture there does not show it: it passed by while the video was "
                     "playing. Take a screenshot and click a little before or after that place.")
    elif at is not None:
        lines.append(f"The video now stands at {where(at)}. The time shown in the player is the exact one. Look at the picture "
                     "yourself: if it only resembles what the user asked for, search the parts before and after it as well.")
    return " ".join(lines)


def clock(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds + 0.5), 60)
    return f"{minutes // 60}:{minutes % 60:02}:{seconds:02}" if minutes >= 60 else f"{minutes}:{seconds:02}"
