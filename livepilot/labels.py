"""움직이는 것에 이름표 붙이기.

무엇이 어디 있고 무어라 적을지는 모델이 그림을 보고 정한다. 답이 오는 1초쯤 사이와 다음 답이 올 때까지는 PC가 화면에서
따라가므로, 이름표는 모델이 답하는 빠르기와 상관없이 부드럽게 움직인다.
"""

from __future__ import annotations

import itertools
import math
import re
from collections import deque
from dataclasses import dataclass, field

import cv2
import numpy as np

from .player import KEEP, Track

MOST = 8  # 한꺼번에 붙이는 이름표 수
LONGEST = 24  # 이름표의 글자 수
STEADY = 12  # 이만큼(보내는 그림의 픽셀)만 어긋났으면 떠 있던 자리를 믿는다. 모델이 그리는 상자는 물을 때마다 조금씩 다르다
MISSES = 2  # 이만큼 잇달아 답에 없으면 사라진 것으로 본다
BLIND = 0.2  # 따라가다 놓친 이름표를 그 자리에 남겨 두는 시간(초)
INNER = 0.8  # 상자의 가운데 이만큼만 견준다. 가장자리에는 배경이 섞인다
DETAIL = 24  # 견주는 조각의 긴 변(픽셀). 큰 것은 이만큼으로 줄여서 본다
ALIKE = 0.55  # 이만큼은 닮아야 같은 것이다
SAME = 10  # 밝기가 평균 이만큼까지만 다르면 같은 그림이다
AWAY = 0.4  # 제 크기의 이만큼 옮겨 갔으면 전에 있던 자리가 아니다
GONE = 6  # 그림 이만큼에서 잇달아 못 찾으면 사라진 것으로 본다

_ids = itertools.count()


class Trail:
    """상자 하나를 따라간다. 다가오면 커지고 걸으면 모양이 바뀌므로, 크기를 조금씩 바꿔 가며 처음과 요즘 모습에 함께 견준다."""

    def __init__(self, track: Track, at: float, box: tuple[float, float, float, float]):
        (x0, x1), (y0, y1) = sorted((box[0], box[2])), sorted((box[1], box[3]))
        self.track, self.when, self.seen, self.lost = track, at, at, False
        self.middle, self.size = ((x0 + x1) / 2, (y0 + y1) / 2), (max(5.0, x1 - x0), max(5.0, y1 - y0))
        shrink = min(1.0, DETAIL / INNER / max(self.size))
        self._cells = tuple(max(5, round(INNER * side * shrink)) for side in self.size)
        self._first = self._lately = None
        self._speed, self._missed = (0.0, 0.0), 0
        self._been: deque[tuple[np.ndarray, tuple[float, float]]] = deque(maxlen=KEEP)  # 지난 그림과 그때 있던 자리

    def _cut(self, image: np.ndarray, middle: tuple[float, float], size, cells: tuple[int, int]) -> np.ndarray:
        part = cv2.getRectSubPix(image, tuple(max(1, round(side)) for side in size), middle)
        return cv2.resize(part, cells, interpolation=cv2.INTER_AREA)

    def _look(self, image: np.ndarray) -> np.ndarray:
        return self._cut(image, self.middle, [INNER * side for side in self.size], self._cells)

    def go(self, now: float) -> None:
        """남아 있는 그림을 차례로 보며 `now`의 자리까지 옮긴다."""
        past = self.track.past()
        if self._first is None:
            first = self.track.picture(self.when)
            if first is None:  # 답이 너무 늦게 와서 그때 그림이 이미 없으면, 지금 어디 있는지 알 수 없다
                self.lost, self.when, self.seen = bool(past), now, now
                return
            self._first = self._lately = self._look(first)
        for at, image in past:
            if self.when < at <= now and not self.lost:
                self._step(at, image)
        if not self._missed and not self.lost:
            self.seen = now  # 화면이 그대로면 새 그림이 없다
        self.when = now

    def _step(self, at: float, image: np.ndarray) -> None:
        if self._first.std() < 4:  # 무늬가 없어 따라갈 수 없다
            return
        guess = self.middle[0] + self._speed[0], self.middle[1] + self._speed[1]
        reach = 8 + 0.12 * max(self.size) + 0.7 * math.hypot(*self._speed)
        best = -1.0, guess, 1.0
        for grown in (1.0, 0.96, 1.04):
            cell = [INNER * side * grown / count for side, count in zip(self.size, self._cells)]  # 조각의 한 칸이 그림에서 차지하는 크기
            spare = [int(reach / side) + 1 for side in cell]
            cells = tuple(count + 2 * more for count, more in zip(self._cells, spare))
            area = self._cut(image, guess, [side * count for side, count in zip(cell, cells)], cells)
            fits = (cv2.matchTemplate(area, self._first, cv2.TM_CCOEFF_NORMED)
                    + cv2.matchTemplate(area, self._lately, cv2.TM_CCOEFF_NORMED)) / 2
            rows, columns = np.ogrid[:fits.shape[0], :fits.shape[1]]
            away = np.hypot((columns - spare[0]) * cell[0], (rows - spare[1]) * cell[1])
            _, fit, _, (column, row) = cv2.minMaxLoc((fits - 0.004 * away - 0.01 * (grown != 1)).astype(np.float32))  # 비슷하면 가까운 것
            if fit > best[0]:
                best = fit, (guess[0] + (column - spare[0]) * cell[0], guess[1] + (row - spare[1]) * cell[1]), grown
        fit, spot, grown = best
        if fit < ALIKE or self._bare(image, spot):
            self._missed += 1
            self.lost = self._missed > GONE or self._leaving()
            self.middle, self._speed = guess, (0.9 * self._speed[0], 0.9 * self._speed[1])
            return
        moved = spot[0] - self.middle[0], spot[1] - self.middle[1]
        self._speed = tuple(0.6 * old + 0.4 * new for old, new in zip(self._speed, moved)) if any(self._speed) else moved
        self.middle, self.size = spot, (self.size[0] * grown, self.size[1] * grown)
        self._missed, self.seen = 0, at
        self._been.append((image, spot))
        self._lately = cv2.addWeighted(self._lately, 0.7, self._look(image), 0.3, 0)
        self.lost = not self.inside(spot)

    def _bare(self, image: np.ndarray, spot: tuple[float, float]) -> bool:
        """그것이 오기 전에도 똑같던 자리인가. 그러면 그것은 지나갔고, 닮은 배경에 붙잡힌 것이다."""
        before = [old for old, middle in self._been if any(abs(a - b) > AWAY * side for a, b, side in zip(middle, spot, self.size))]
        size = [INNER * side for side in self.size]
        here = self._cut(image, spot, size, self._cells) if before else None  # 그사이 다른 것이 지나갔을 수 있어 여러 장과 견준다
        return any(cv2.absdiff(here, self._cut(old, spot, size, self._cells)).mean() < SAME for old in before[::-max(1, len(before) // 5)])

    def _leaving(self) -> bool:
        """그림의 가장자리에 걸친 채 밖으로 가고 있는가."""
        return any(speed < -0.5 and middle < side / 2 or speed > 0.5 and middle > end - side / 2
                   for speed, middle, side, end in zip(self._speed, self.middle, self.size, self.track.size))

    def inside(self, spot: tuple[float, float]) -> bool:
        return 0 <= spot[0] < self.track.size[0] and 0 <= spot[1] < self.track.size[1]


@dataclass
class Tag:
    text: str
    trail: Trail
    slip: tuple[float, float] = (0.0, 0.0)  # 따라가는 자리와 떠 있는 자리의 차이
    settling: bool = False  # 차이가 커서 제자리로 가는 중인가
    misses: int = 0
    maybe: str = ""  # 바꿔 적자는 답이 한 번 나온 글
    key: int = field(default_factory=lambda: next(_ids))

    @property
    def at(self) -> tuple[float, float]:
        return self.trail.middle[0] + self.slip[0], self.trail.middle[1] + self.slip[1]

    def take(self, trail: Trail) -> None:
        """새로 그린 상자를 따라간다. 이름표가 튀지 않게, 조금 어긋난 것은 그대로 두고 많이 어긋난 것은 미끄러뜨린다."""
        x, y = self.at
        self.trail, self.slip = trail, (x - trail.middle[0], y - trail.middle[1])
        self.settling = math.hypot(*self.slip) > min(STEADY, max(3.0, 0.15 * math.hypot(*trail.size)))

    def settle(self) -> None:
        if self.settling:
            self.slip = 0.75 * self.slip[0], 0.75 * self.slip[1]
            self.settling = math.hypot(*self.slip) > 1


class Tags:
    def __init__(self, track: Track):
        self.track, self.tags = track, []
        self.judged, self.over = 0, False
        self.shown: dict[str, float] = {}  # 이름표마다 떠 있던 시간
        self._newest, self._ends, self._stepped = -1.0, 0, 0.0

    @staticmethod
    def question(what: str, size: tuple[int, int], until: str) -> str:
        return "\n".join([f"Label: {what}", f"The picture is {size[0]} x {size[1]} pixels. Possible answers:",
                          "x0 y0 x1 y1 words: pin these words to the thing that fills this box, in pixels of this picture. "
                          f"Up to {MOST}, separated by ; as in: 40 60 90 120 cat; 300 80 360 170 dog",
                          *([f"E: this has happened: {until}"] if until else []), "N: there is nothing to label right now"])

    def known(self) -> list[str]:
        """같은 것을 물을 때마다 다르게 부르지 않게, 지금 붙어 있는 이름을 알려 준다."""
        texts = sorted({tag.text for tag in self.tags})
        return [f"Texts in use, keep each exactly as it is as long as it is right: {'; '.join(texts)}"] if texts else []

    def find(self, at: float, answer: str, now: float) -> list[tuple[Trail, str]] | None:
        """`at`에 찍힌 그림의 답에 있는 것들을 지금 자리까지 따라간다. 알아들을 수 없는 답이면 None. 0.1초쯤 걸릴 수 있다."""
        found = [(Trail(self.track, at, tuple(map(float, corners))), text.strip(" :|,.'\"()[]<>")[:LONGEST]) for *corners, text in
                 re.findall(r"(\d+)[ ,]+(\d+)[ ,]+(\d+)[ ,]+(\d+)[ ,:|]+(?:(?:text|words): *)?([^;\n]*)", answer)]
        found = [(trail, text) for trail, text in found if text and trail.inside(trail.middle)][:MOST]
        if not found and answer.strip()[:1].upper() not in ("N", "E"):
            return None
        if at > self._newest:
            for trail, _ in found:
                trail.go(now)
        return found

    def read(self, at: float, answer: str, now: float, found: list[tuple[Trail, str]] | None = None) -> None:
        """`at`에 찍힌 그림을 보고 한 답대로 이름표를 고친다. `found`는 미리 불러 둔 `find`의 결과."""
        found = self.find(at, answer, now) if found is None else found
        if at <= self._newest or found is None:
            return  # 더 새 그림의 답을 이미 들었거나, 알아들을 수 없는 답이다
        self._newest, self.judged = at, self.judged + 1
        self._ends = self._ends + 1 if answer.strip()[:1].upper() == "E" else 0
        self.over = self._ends >= 2  # 한 번 잘못 본 것으로 끝내지 않는다
        if self.over:
            return
        self.follow(now)
        for trail, _ in found:
            trail.go(now)
        found = [(trail, text) for trail, text in found if not trail.lost]
        pairs = self._pairs(found)
        for tag, trail, text in pairs:
            tag.take(trail)
            tag.misses = 0
            if text == tag.text:
                tag.maybe = ""
            elif text == tag.maybe:
                tag.text, tag.maybe = text, ""
            else:
                tag.maybe = text
        paired, taken = [tag for tag, *_ in pairs], [trail for _, trail, _ in pairs]
        left = [tag for tag in self.tags if not any(tag is other for other in paired)]
        for tag in left:
            tag.misses += 1
        new = [Tag(text, trail) for trail, text in found if not any(trail is other for other in taken)]
        self.tags = (paired + new + [tag for tag in left if tag.misses < MISSES])[:MOST]  # 자리가 모자라면 방금 못 본 것부터 뺀다

    def _pairs(self, found: list[tuple[Trail, str]]) -> list[tuple[Tag, Trail, str]]:
        """새 답을 붙어 있던 이름표와 짝짓는다. 크기에 견주어 가까운 것끼리, 비슷하면 같은 이름끼리."""
        ranked = []
        for n, tag in enumerate(self.tags):
            for m, (trail, text) in enumerate(found):
                far = math.dist(tag.trail.middle, trail.middle) / max(30.0, math.hypot(*trail.size))
                if far < (0.6 if text == tag.text else 0.35):
                    ranked.append((far + 0.2 * (text != tag.text), n, m))
        pairs, tags, trails = [], set(), set()
        for _, n, m in sorted(ranked):
            if n not in tags and m not in trails:
                tags.add(n)
                trails.add(m)
                pairs.append((self.tags[n], *found[m]))
        return pairs

    def follow(self, now: float) -> list[tuple[int, int, int, str]]:
        """이름표를 지금 자리로 옮기고, 화면에 그릴 것을 (번호, x, y, 글)로 돌려준다. 자리는 실제 픽셀이다."""
        shown = []
        for tag in self.tags:
            tag.trail.go(now)
            tag.settle()
            if now - tag.trail.seen < BLIND and tag.trail.inside(tag.at):
                shown.append((tag.key, *self.track.on_screen(tag.at), tag.text))
                self.shown[tag.text] = self.shown.get(tag.text, 0.0) + (now - self._stepped if self._stepped else 0.0)
        self.tags = [tag for tag in self.tags if not tag.trail.lost]
        self._stepped = now
        return shown