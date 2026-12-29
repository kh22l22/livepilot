"""되튀는 횟수 세기.

공이 바닥에 닿는 순간은 백 분의 몇 초뿐이라, 0.1초마다 한 장씩 보는 눈은 거의 다 놓친다. 그래서 무엇을 셀지만 모델이
색으로 정해 주고, PC가 화면이 바뀔 때마다 그것을 쫓아가며 방향을 바꾼 때를 센다. 닿는 순간의 그림이 없어도 내려오다가
올라간 것은 알 수 있으므로 빠뜨리지 않는다.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable

import cv2
import numpy as np

from .hands import Hands
from .reflex import bgr
from .screen import Screen, jpeg_block

STILL = 2.0  # 움직이던 것이 모두 이만큼(초) 멎어 있으면 끝난 것으로 본다
LOST = 0.5  # 이만큼(초) 보이지 않으면 어디로 갔을지 어림하지 않고 새로 찾는다
FROZEN = 0.2  # 화면이 이만큼(초) 멈춘 사이에 자리가 바뀌었으면 그동안의 것은 못 셌을 수 있다
SHOWN = 25  # 이만큼까지는 센 순간을 그림으로도 보여 준다
SIDES = {"bottom": (1, 1), "top": (1, -1), "right": (0, 1), "left": (0, -1)}  # 보는 축과 방향


class Thing:
    """색으로 알아보는 것 하나. `side` 쪽으로 가다가 돌아설 때마다 센다."""

    def __init__(self, name: str, color: str, side: str = "bottom", tolerance: int = 40, min_travel: float = 0):
        wanted = np.array(bgr(color), int)
        self.name, self.side, self.least = name, side, min_travel
        self.low, self.high = np.clip(wanted - tolerance, 0, 255), np.clip(wanted + tolerance, 0, 255)
        self.axis, self.way = SIDES[side]
        self.turns: list[tuple[float, tuple[float, float], np.ndarray]] = []  # 돌아선 때, 자리, 그때의 그림
        self.at: tuple[float, float] | None = None
        self.size = 0.0
        self.seen_at = self.moved_at = -1.0
        self.frozen: list[tuple[float, float]] = []  # 화면이 멈춘 때와 길이
        self._speed = 0.0, 0.0
        self._coming = False  # `side` 쪽으로 가고 있는가
        self._far: tuple[float, float, tuple[float, float], np.ndarray] | None = None  # 이제까지 가장 멀리 간 것
        self._rest = 0.0, 0.0

    @property
    def rested(self) -> bool:
        """돌아서지 않고 그쪽 끝에 멎었는가."""
        return self._coming and self._far is not None

    def look(self, now: float, part: np.ndarray, step: int) -> None:
        """새 화면에서 찾아 자리를 옮기고, 돌아섰으면 센다. 자리는 `part`의 픽셀이다."""
        found = self._find(now, part, step)
        if found is None:
            return
        spot, size = found
        gap = now - self.seen_at
        if self.at is not None and gap > 0:
            if FROZEN < gap < 5 and math.dist(spot, self.at) > self.size / 2:
                self.frozen.append((self.seen_at, gap))
            self._speed = (spot[0] - self.at[0]) / gap, (spot[1] - self.at[1]) / gap
        if self.at is None or math.dist(spot, self._rest) > 2:
            self._rest = spot
            self.moved_at = now if self.at is not None else self.moved_at
        self.at, self.size, self.seen_at = spot, size, now
        self._turn(now, spot, part)

    def _find(self, now: float, part: np.ndarray, step: int) -> tuple[tuple[float, float], float] | None:
        lit = cv2.inRange(part[::step, ::step], self.low, self.high)
        count, _, stats, centers = cv2.connectedComponentsWithStats(lit)
        sizes = stats[:, [cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT]].max(axis=1) * step
        known = self.at is not None and now - self.seen_at < LOST
        spots = [n for n in range(1, count) if stats[n, cv2.CC_STAT_AREA] >= 6 and (sizes[n] > self.size / 3 if known else True)]
        if not spots:
            return None
        if known:  # 같은 색이 여럿이면 가던 쪽에서 가장 가까운 것
            ahead = [a + v * (now - self.seen_at) for a, v in zip(self.at, self._speed)]
            best = min(spots, key=lambda n: min(math.dist(centers[n] * step, ahead), math.dist(centers[n] * step, self.at)))
        else:
            best = max(spots, key=lambda n: stats[n, cv2.CC_STAT_AREA])
        return (float(centers[best][0] * step), float(centers[best][1] * step)), float(sizes[best])

    def _turn(self, now: float, spot: tuple[float, float], part: np.ndarray) -> None:
        value, travel = spot[self.axis] * self.way, self.least or max(3.0, self.size * 0.15)
        if self._far is None:
            self._far = value, now, spot, part
        far = self._far[0]
        if self._coming:
            if value > far:
                self._far = value, now, spot, part
            elif value < far - travel:
                self.turns.append((self._far[1], self._far[2], _thumb(self._far[3], self._far[2], self.size)))
                self._coming, self._far = False, (value, now, spot, part)
        elif value < far:
            self._far = value, now, spot, part
        elif value > far + travel:
            self._coming, self._far = True, (value, now, spot, part)


def _thumb(part: np.ndarray, spot: tuple[float, float], size: float, long: int = 250) -> np.ndarray:
    scale = min(1.0, long / max(part.shape[:2]))
    image = cv2.resize(part, (max(1, round(part.shape[1] * scale)), max(1, round(part.shape[0] * scale))),
                       interpolation=cv2.INTER_AREA)
    center = tuple(round(v * scale) for v in spot)
    return cv2.circle(image, center, max(5, round(size * scale * 0.75)), (255, 0, 255), 1, cv2.LINE_AA)


def count(screen: Screen, hands: Hands, things: list[Thing], region: list[int], seconds: float,
          show: Callable[[list[tuple[str, int]]], None], begin: Callable[[], None] | None = None) -> list[dict]:
    """`seconds`초 동안, 또는 모두 멎을 때까지 센다. 수가 바뀔 때마다 `show`를 부른다. `begin`은 세기 시작할 때 한 번 할 일."""
    part = screen.crop(region)  # 잘못된 영역이면 시작하기 전에 알린다
    step = 2 if part.shape[0] * part.shape[1] > 700_000 else 1
    began, frames, seq, shown, why = time.perf_counter(), 0, 0, None, "the time was up"
    if begin:
        begin()
    while (now := time.perf_counter()) - began < seconds:
        hands.check()
        if (lines := [(each.name, len(each.turns)) for each in things]) != shown:
            shown = lines
            show(lines)
        moved = max(each.moved_at for each in things)
        if moved > 0 and now - moved > STILL:
            why = f"everything had stood still for {STILL:g} s"
            break
        frame = screen.next_frame(seq, 0.03)
        if frame is not None:
            seq, frames = frame.seq, frames + 1
            for each in things:
                each.look(max(frame.at, began), screen.crop(region, frame), step)
    return _report(things, began, frames, why)


def _report(things: list[Thing], began: float, frames: int, why: str) -> list[dict]:
    passed = time.perf_counter() - began
    lines = [f"Watched every frame for {passed:.1f} s ({frames} pictures). Ended because {why}."]
    for each in things:
        if each.at is None:
            lines.append(f"{each.name}: never seen. No spot of this color was in the region.")
            continue
        times = ", ".join(f"{at - began:.1f}" for at, _, _ in each.turns)
        line = f"{each.name}: turned back at the {each.side} {len(each.turns)} times" + (f", at {times} s." if times else ".")
        if each.rested:
            line += (f" At {each._far[1] - began:.1f} s it came to the {each.side} once more and stayed there without turning "
                     "back: not counted.")
        if each.frozen:
            line += " The screen itself stood still while it moved, so a turn may be missing: " + ", ".join(
                f"{gap:.1f} s from {at - began:.1f} s" for at, gap in each.frozen[:8]) + "."
        lines.append(line)
    blocks = [{"type": "text", "text": "\n".join(lines)}]
    turns = sorted(((at, each.name, image) for each in things for at, _, image in each.turns), key=lambda turn: turn[0])
    if 0 < len(turns) <= SHOWN:
        blocks[0]["text"] += "\nThe picture shows each counted moment, the counted thing circled."
        blocks.append(jpeg_block(_sheet([(f"{at - began:.1f}s", image) for at, _, image in turns])))
    return blocks


def _sheet(cells: list[tuple[str, np.ndarray]]) -> np.ndarray:
    across = math.ceil(math.sqrt(len(cells)))
    made = [cv2.putText(cv2.copyMakeBorder(image, 18, 2, 1, 1, cv2.BORDER_CONSTANT), f"{n}: {when}", (4, 13),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1, cv2.LINE_AA)
            for n, (when, image) in enumerate(cells, 1)]
    made += [np.zeros_like(made[0])] * (-len(made) % across)
    return np.vstack([np.hstack(made[row:row + across]) for row in range(0, len(made), across)])
