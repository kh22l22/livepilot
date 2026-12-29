"""보고 판단해서 누르기.

무엇을 누를지는 모델이 그림을 보고 정한다. 답이 오는 0.7초쯤 사이에 표적이 움직이므로, 모델이 본 순간의 그 자리가 지금은
어디로 갔는지 PC가 지나간 화면에서 찾아 따라간 뒤에 누른다.
"""

from __future__ import annotations

import math
import re
import time
from collections import deque
from collections.abc import Callable

import cv2
import numpy as np

from .hands import Hands
from .screen import jpeg_block

LONG = 640  # 보내는 그림의 긴 변(픽셀)
KEEP = 90  # 남겨 두는 지나간 그림 수. 0.03초마다 하나씩이면 3초쯤이다
HALF = 14  # 표적을 알아보는 데 쓰는 조각의 절반 크기(보내는 그림의 픽셀)
REACH = 26  # 그림 한 장 사이에 이만큼까지 움직인 것을 찾는다
ALIKE = 0.55  # 이만큼은 닮아야 같은 표적이다
NEAR = 24  # 이만큼 가까우면 이미 누른 표적으로 본다
FADING = 0.35  # 누른 표적이 사라지는 데 걸릴 수 있는 시간(초)
MOST = 3  # 답 하나로 누르는 수
LETTERS = "ABCDFGHIJKLM"  # 키를 고르는 글자. E는 끝, N은 할 일 없음


class Track:
    """지켜보는 자리의 지난 몇 초."""

    def __init__(self, screen, region: list[int]):
        self.screen, self.region = screen, region
        part = screen.crop(region)  # 잘못된 영역이면 시작하기 전에 알린다
        scale = min(1.0, LONG / max(part.shape[:2]))
        self.size = max(1, round(part.shape[1] * scale)), max(1, round(part.shape[0] * scale))  # 보내는 그림의 크기
        self._kept: deque[tuple[float, np.ndarray]] = deque(maxlen=KEEP)
        self._seq = -1
        self._sent: np.ndarray | None = None
        self._times = 0  # 지금 그림을 몇 번 보냈나

    def remember(self) -> None:
        frame = self.screen.frame
        if frame is None or frame.seq == self._seq:
            return
        self._seq = frame.seq
        self._kept.append((time.perf_counter(), cv2.resize(self.screen.crop(self.region, frame), self.size,
                                                           interpolation=cv2.INTER_AREA)))

    def past(self) -> list[tuple[float, np.ndarray]]:
        """남아 있는 지난 그림들을 오래된 것부터."""
        return list(self._kept)

    def picture(self, at: float) -> np.ndarray | None:
        """`at`에 떠 있던 그림. 이미 버렸으면 None."""
        return next((image for when, image in reversed(self.past()) if when <= at), None)

    def shot(self, again: bool) -> tuple[float, dict] | None:
        """새 그림. 그대로면 두 번, 할 일이 남아 있을 수 있으면(`again`) 여덟 번까지만 다시 보낸다."""
        self.remember()
        if not self._kept:
            return None
        image = self._kept[-1][1]
        same = self._sent is not None and np.count_nonzero(
            cv2.absdiff(image, self._sent).max(axis=2) > 16) < image.shape[0] * image.shape[1] * 0.0005
        if same and self._times >= (8 if again else 2):
            return None
        self._times, self._sent = self._times + 1 if same else 1, image
        return time.perf_counter(), jpeg_block(image, quality=80)

    def now(self) -> dict:
        return jpeg_block(cv2.resize(self.screen.crop(self.region), self.size, interpolation=cv2.INTER_AREA), quality=80)

    def forget(self) -> None:
        """무엇을 보냈는지 잊는다. 그대로인 그림도 다시 보낸다."""
        self._sent = None

    def trace(self, start: float, point: tuple[float, float], end: float) -> tuple[float, float] | None:
        """`start`에 `point`에 있던 것이 `end`에는 어디 있는가. 사라졌으면 None."""
        kept = self.past()
        first = self.picture(start)
        if first is None:
            return None if kept else point  # 답이 너무 늦게 와서 그때 그림이 이미 없으면, 지금 어디 있는지 알 수 없다
        x, y = point
        left, top = max(0, round(x) - HALF), max(0, round(y) - HALF)
        patch = first[top:round(y) + HALF, left:round(x) + HALF]
        if not patch.size or patch.std() < 4:  # 무늬가 없어 따라갈 수 없다
            return point
        dx, dy = x - left, y - top  # 조각의 왼쪽 위에서 본 표적의 자리
        speed, missed = (0.0, 0.0), 0
        for image in (image for at, image in kept if start < at <= end):
            guess = x + speed[0], y + speed[1]
            x0, y0 = max(0, int(guess[0] - dx - REACH)), max(0, int(guess[1] - dy - REACH))
            window = image[y0:y0 + patch.shape[0] + 2 * REACH, x0:x0 + patch.shape[1] + 2 * REACH]
            found = None
            if window.shape[0] >= patch.shape[0] and window.shape[1] >= patch.shape[1]:
                fits = cv2.matchTemplate(window, patch, cv2.TM_CCOEFF_NORMED)
                rows, columns = np.ogrid[:fits.shape[0], :fits.shape[1]]
                away = np.hypot(columns + x0 + dx - guess[0], rows + y0 + dy - guess[1])
                _, best, _, (column, row) = cv2.minMaxLoc((fits - 0.003 * away).astype(np.float32))  # 똑같이 생긴 이웃보다 가까운 것
                if best >= ALIKE:
                    found = x0 + column + dx, y0 + row + dy
            if found is None:
                missed += 1
                if missed > 3:
                    return None
                x, y = guess
            else:
                speed, missed = (found[0] - x, found[1] - y), 0
                x, y = found
        return None if missed else (x, y)

    def on_screen(self, point: tuple[float, float]) -> tuple[int, int]:
        x0, y0, x1, y1 = self.region
        return self.screen.to_desktop([round(x0 + point[0] / self.size[0] * (x1 - x0 - 1)),
                                       round(y0 + point[1] / self.size[1] * (y1 - y0 - 1))])


class Game:
    """모델의 답을 실제로 누르는 일로 바꾼다."""

    def __init__(self, track: Track, hands: Hands, allow_click: Callable[[int, int], None],
                 allow_key: Callable[[str], None], click: bool, keys: list[dict], max_count: int = 0):
        if not click and not keys:
            raise ValueError("Nothing to do: allow click or give keys.")
        if len(keys) > len(LETTERS):
            raise ValueError(f"At most {len(LETTERS)} keys.")
        self.track, self.hands, self.allow_click, self.allow_key = track, hands, allow_click, allow_key
        self.click, self.keys, self.max_count = click, dict(zip(LETTERS, (each["key"] for each in keys))), max_count
        self.clicks = self.presses = self.judged = self.lost = 0
        self.over = self.hopeful = False  # hopeful: 마지막 답에 할 일이 있었는가
        self._hits: deque[tuple[float, tuple[float, float]]] = deque(maxlen=24)
        self._pressed_at = -1.0
        self._newest = -1.0
        self._ends = 0

    @staticmethod
    def question(goal: str, size: tuple[int, int], click: bool, keys: list[dict], until: str) -> str:
        lines = [f"Goal: {goal}", f"The picture is {size[0]} x {size[1]} pixels. Possible answers:"]
        if click:
            lines.append(f"x y: click there, in pixels of this picture. Up to {MOST} points, most urgent first, separated by ;")
        lines += [f"{letter}: press {each['key']}: {each['when']}" for letter, each in zip(LETTERS, keys)]
        if until:
            lines.append(f"E: this has happened: {until}")
        return "\n".join([*lines, "N: nothing to do right now"])

    def do(self, at: float, answer: str) -> None:
        """`at`에 찍힌 그림을 보고 한 답대로 한다."""
        answer = answer.strip()
        letter = answer[:1].upper()
        points = [(float(x), float(y)) for x, y in re.findall(r"(\d+)[ ,]+(\d+)", answer)][:MOST] if self.click else []
        points = [(x, y) for x, y in points if x < self.track.size[0] and y < self.track.size[1]]
        if not points and letter not in {*self.keys, "E", "N"}:
            return  # 알아들을 수 없는 답이다
        self.judged += 1
        if at > self._newest:
            self._newest, self.hopeful = at, letter != "N"
        self._ends = self._ends + 1 if letter == "E" else 0
        if letter == "E":
            self.over = self._ends >= 2  # 한 번 잘못 본 것으로 끝내지 않는다
        elif letter in self.keys:
            self._press(at, self.keys[letter])
        for point in points:
            if not self.over:
                self._tap(at, point)

    def _press(self, at: float, key: str) -> None:
        if at <= self._pressed_at:
            return  # 앞서 누르기 전의 그림을 보고 한 답이다
        self.allow_key(key)
        self.hands.key(key)
        self._pressed_at, self.presses = time.perf_counter(), self.presses + 1
        self._count()

    def _tap(self, at: float, point: tuple[float, float]) -> None:
        if self._done(at, point):
            return
        self.track.remember()
        here = self.track.trace(at, point, time.perf_counter())
        if here is None or not (0 <= here[0] < self.track.size[0] and 0 <= here[1] < self.track.size[1]):
            self.lost += 1
            return
        x, y = self.track.on_screen(here)
        self.allow_click(x, y)
        self.hands.jump(x, y)
        self.hands.tap()
        self._hits.append((time.perf_counter(), here))
        self.clicks += 1
        self._count()

    def _done(self, at: float, point: tuple[float, float]) -> bool:
        """이미 누른 표적인가. 답이 겹쳐 오므로 같은 표적을 여러 번 누르라고 하기 쉽다."""
        for when, spot in self._hits:
            if at >= when + FADING:
                continue
            seen, known = (self.track.trace(at, point, when), spot) if at < when else (self.track.trace(when, spot, at), point)
            if seen is not None and math.dist(seen, known) < NEAR:
                return True
        return False

    def _count(self) -> None:
        self.over = self.over or bool(self.max_count) and self.clicks + self.presses >= self.max_count
