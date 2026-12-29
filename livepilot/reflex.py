"""모델을 거치지 않는 빠른 눈과 손.

`Reflex`는 정해 준 색이 보이거나 박수 같은 소리가 날 때마다 그 자리를 누르거나 키를 친다. 모델은 답 한 번에 1~2초가 걸리므로, 움직이는
표적처럼 1초에 여러 번 반응해야 하는 일은 여기서 한다. `Film`은 몇 초 동안의 움직임을 그림 한두 장에 모아 모델에게 보인다.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import cv2
import numpy as np

from .hands import Hands, parse_keys
from .screen import Frame, Screen
from .snap import Listener

RETRY = 0.35  # 누른 표적이 이 시간(초)이 지나도 남아 있으면 다시 누른다
TRIES = 3  # 같은 표적을 이만큼 눌러도 그대로면 사라질 때까지 두고 본다


@dataclass
class Rule:
    """색 하나에 대한 반응. `key`가 비어 있으면 그 색이 보이는 자리를 누른다."""

    region: list[int]
    low: np.ndarray
    high: np.ndarray
    key: str = ""
    hold: bool = False
    min_size: int = 8
    count: int = 0
    down: bool = False
    ignored: int = 0  # 색은 맞지만 `min_size`보다 작아서 넘긴 자리 가운데 가장 큰 것
    hit: list[list] = field(default_factory=list)  # 누른 자리 [x, y, 누른 시각, 누른 횟수]


@dataclass
class SoundRule:
    """기다리던 소리가 날 때마다 키를 치거나 `spot`(실제 화면 좌표)을 누른다. 둘 다 없으면 세기만 한다."""

    listener: Listener
    key: str = ""
    spot: tuple[int, int] | None = None
    count: int = 0
    hold = down = False
    ignored = 0


def rule(region: list[int], color: str, tolerance: int = 40, key: str = "", hold: bool = False,
         min_size: int = 8) -> Rule:
    wanted = np.array(bgr(color), int)
    return Rule(region, np.clip(wanted - tolerance, 0, 255), np.clip(wanted + tolerance, 0, 255), key, hold, min_size)


def bgr(color: str) -> tuple[int, int, int]:
    digits = color.lstrip("#")
    if len(digits) != 6:
        raise ValueError(f"color must look like #rrggbb, got {color!r}")
    return int(digits[4:6], 16), int(digits[2:4], 16), int(digits[:2], 16)


class Reflex:
    def __init__(self, screen: Screen, hands: Hands, allow_click: Callable[[int, int], None],
                 allow_key: Callable[[str], None]):
        """`allow_click`과 `allow_key`는 해도 되는지 확인하고, 안 되면 오류를 낸다."""
        self.screen, self.hands = screen, hands
        self.allow_click, self.allow_key = allow_click, allow_key

    def run(self, rules: list[Rule | SoundRule], seconds: float, max_count: int = 0, idle_s: float = 5) -> str:
        for each in rules:
            if isinstance(each, Rule):
                self.screen.crop(each.region)  # 잘못된 영역이면 시작하기 전에 알린다
            elif each.spot:
                self.allow_click(*each.spot)
            if each.key:
                self.allow_key(each.key)
        started = last_hit = time.perf_counter()
        frame, why = self.screen.frame, "time is up"
        try:
            while (now := time.perf_counter()) - started < seconds:
                self.hands.check()
                acted = [self._answer(each) if isinstance(each, SoundRule) else
                         self._press(each, frame) if each.key else self._click(each, frame) for each in rules]
                total = sum(each.count for each in rules)
                if any(acted):
                    last_hit = time.perf_counter()
                if max_count and total >= max_count:
                    why = "max_count reached"
                    break
                if now - last_hit > idle_s and not any(each.down for each in rules):
                    why = f"nothing to react to for {idle_s:g} s"
                    break
                newer = self.screen.next_frame(frame.seq, 0.0 if any(acted) else 0.02)
                frame = newer or self.screen.frame
        finally:
            for each in rules:
                if each.down and each.hold:
                    self.hands._release(parse_keys(each.key))
        counts = ", ".join(str(each.count) for each in rules)
        for number, each in enumerate(rules, 1):
            if not each.count and each.ignored:
                why += (f". Rule {number} saw its color, but only in spots up to {each.ignored} pixels wide, smaller than "
                        f"min_size {each.min_size}")
        return (f"Reacted {sum(each.count for each in rules)} times in {time.perf_counter() - started:.1f} s"
                f"{f' (per rule: {counts})' if len(rules) > 1 else ''}. Stopped because {why}.")

    # ------------------------------------------------------------ 누르기

    def _click(self, each: Rule, frame: Frame) -> bool:
        x0, y0 = self.screen.to_local(each.region[:2])
        part = self.screen.crop(each.region, frame)
        step = 2 if part.shape[0] * part.shape[1] > 400_000 else 1  # 넓은 영역은 성기게 훑어도 표적을 놓치지 않는다
        if step > 1:  # part[::2, ::2]와 같은 그림이지만, 이어진 자리에 모아 두어야 색을 세 배 빨리 가린다
            part = cv2.resize(part, ((part.shape[1] + 1) // 2, (part.shape[0] + 1) // 2), interpolation=cv2.INTER_NEAREST)
        lit = cv2.inRange(part, each.low, each.high)
        self._forget(each, lit, step, frame)
        if not cv2.countNonZero(lit):
            return False
        count, labels, stats, centers = cv2.connectedComponentsWithStats(lit)
        smallest = each.min_size * self.screen.width / self.screen.size[0] / step
        sizes = stats[:, [cv2.CC_STAT_WIDTH, cv2.CC_STAT_HEIGHT]].min(axis=1)
        each.ignored = max(each.ignored, *(int(s * each.min_size / smallest) for s in sizes[1:] if s < smallest), 0)
        fresh = [n for n in range(1, count) if sizes[n] >= smallest and not self._waiting(each, labels, n, step)]
        if not fresh:
            return False
        spot = max(fresh, key=lambda n: stats[n, cv2.CC_STAT_AREA])
        cx, cy = (int(round(c)) for c in centers[spot])
        if labels[cy, cx] != spot:  # 고리처럼 가운데가 빈 모양이면 실제로 칠해진 곳을 누른다
            ys, xs = np.nonzero(labels == spot)
            nearest = np.argmin((xs - cx) ** 2 + (ys - cy) ** 2)
            cx, cy = int(xs[nearest]), int(ys[nearest])
        lx, ly = cx * step, cy * step
        x, y = self.screen.left + x0 + lx, self.screen.top + y0 + ly
        self.allow_click(x, y)
        self.hands.jump(x, y)
        self.hands.tap()
        for mark in each.hit:
            if math.dist(mark[:2], (lx, ly)) < 6:
                mark[2], mark[3] = time.perf_counter(), mark[3] + 1
                break
        else:
            each.hit.append([lx, ly, time.perf_counter(), 1])
        each.count += 1
        return True

    @staticmethod
    def _forget(each: Rule, lit: np.ndarray, step: int, frame: Frame) -> None:
        """누른 뒤에 찍힌 화면에서 색이 사라진 자리는, 다시 켜지면 새 표적이다."""
        each.hit = [mark for mark in each.hit if frame.at <= mark[2] or lit[mark[1] // step, mark[0] // step]]

    @staticmethod
    def _waiting(each: Rule, labels: np.ndarray, spot: int, step: int) -> bool:
        """이미 눌렀고 아직 반응을 기다리는 표적인가."""
        now = time.perf_counter()
        return any(labels[y // step, x // step] == spot and (now - at < RETRY or tries >= TRIES)
                   for x, y, at, tries in each.hit)

    # ------------------------------------------------------------ 소리

    def _answer(self, each: SoundRule) -> bool:
        if each.listener.problem:
            raise ValueError(each.listener.problem)
        if not each.listener.heard:
            return False
        each.listener.heard.popleft()
        if each.key:
            self.allow_key(each.key)
            self.hands.key(each.key)
        elif each.spot:
            self.allow_click(*each.spot)
            self.hands.jump(*each.spot)
            self.hands.tap()
        each.count += 1
        return True

    # ------------------------------------------------------------ 키

    def _press(self, each: Rule, frame: Frame) -> bool:
        part = self.screen.crop(each.region, frame)
        lit = cv2.countNonZero(cv2.inRange(part, each.low, each.high)) >= part.shape[0] * part.shape[1] * 0.1
        if lit == each.down:
            return False
        codes = parse_keys(each.key)
        if lit:
            self.allow_key(each.key)
            self.hands._press(codes)
            each.count += 1
            if not each.hold:
                time.sleep(0.01)
                self.hands._release(codes)
        elif each.hold:
            self.hands._release(codes)
        each.down = lit
        return lit


# ---------------------------------------------------------------- 움직임을 그림에 모으기


class Film:
    """몇 초 동안의 화면. 그림은 압축해서, 움직임을 재는 데 쓰는 것은 아주 작게 줄여서 들고 있는다."""

    def __init__(self) -> None:
        self.times: list[float] = []
        self._pictures: list[np.ndarray] = []
        self._small: list[np.ndarray] = []

    def add(self, at: float, image: np.ndarray) -> None:
        self.times.append(at)
        self._pictures.append(cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 88])[1])
        self._small.append(cv2.cvtColor(cv2.resize(image, (96, 54), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY))

    def extend(self, later: Film) -> None:
        """뒤에 이어지는 토막을 붙인다."""
        self.times += later.times
        self._pictures += later._pictures
        self._small += later._small

    def moments(self, count: int) -> list[int]:
        """보여 줄 장면 번호. 많이 움직인 때를 더 촘촘히 고르고, 남는 자리는 오래 비어 있는 곳에 쓴다."""
        moved = np.array([0.0, *(cv2.countNonZero(cv2.compare(cv2.absdiff(a, b), 12, cv2.CMP_GT))
                                 for a, b in zip(self._small, self._small[1:]))])
        passed = np.diff(self.times, prepend=self.times[0])
        along = np.cumsum(passed / max(passed.sum(), 1e-6) + moved / max(moved.sum(), 1e-6))
        picked = sorted({int(np.argmin(np.abs(along - goal))) for goal in np.linspace(0, along[-1], count)})
        times = np.array(self.times)
        while len(picked) < min(count, len(times)):  # 장면이 확 바뀌는 순간에는 여러 자리가 한 장면에 몰린다
            gap, a, b = max((times[b] - times[a], a, b) for a, b in zip(picked, picked[1:]) if b - a > 1)
            middle = a + int(np.searchsorted(times[a:b], (times[a] + times[b]) / 2))
            picked = sorted({*picked, min(max(middle, a + 1), b - 1)})
        return picked

    def swings(self) -> list[int]:
        """처음 자세에서 벗어났다가 돌아온 때마다, 가장 멀리 간 장면의 번호. 팔 들기 같은 반복의 횟수를 센다.

        가장 크게 움직이는 방향 하나를 찾아, 그쪽으로 충분히 갔다가 충분히 돌아온 것만 한 번으로 친다."""
        if len(self.times) < 8:
            return []
        # 흐리게 해 두면 조금씩 움직인 장면끼리 서로 닮아서 움직임이 한 줄로 이어진다.
        soft = np.array([cv2.resize(cv2.GaussianBlur(small, (0, 0), 4), (48, 27), interpolation=cv2.INTER_AREA)
                         for small in self._small], np.float32).reshape(len(self.times), -1)
        soft -= soft.mean(axis=0)
        if np.abs(soft).max() < 4:
            return []
        way = soft[np.argmax(np.abs(soft).sum(axis=1))]
        for _ in range(40):
            way = soft.T @ (soft @ way)
            way /= np.linalg.norm(way) or 1
        path = soft @ way
        low, high = np.percentile(path, [2, 98])
        if high - low < 1e-3:
            return []
        path = (path - low) / (high - low)
        if np.median(path[:3]) > 0.5:
            path = 1 - path
        peaks, away, best = [], False, 0
        for n, value in enumerate(path):
            if value > 0.6:
                best = n if not away or value > path[best] else best
                away = True
            elif value < 0.35 and away:
                peaks.append(best)
                away = False
        return peaks

    def sheet(self, picked: list[int], size: tuple[int, int], clock: Callable[[float], str] = "{:.2f}s".format,
              before: int = 0) -> np.ndarray:
        """고른 장면을 시각을 적어 바둑판으로 늘어놓는다. 번호는 `before` 다음부터 매긴다."""
        images = [cv2.imdecode(self._pictures[n], cv2.IMREAD_COLOR) for n in picked]
        height, width = images[0].shape[:2]
        # 세로로 긴 영상도 있으므로 장면이 가장 크게 보이는 칸 수를 찾는다.
        scale, columns = max((min(size[0] / n / width, size[1] / math.ceil(len(images) / n) / height), n)
                             for n in range(1, len(images) + 1))
        rows = math.ceil(len(images) / columns)
        tile = max(1, int(width * scale)), max(1, int(height * scale))
        whole = np.zeros((rows * tile[1], columns * tile[0], 3), np.uint8)
        for place, image in enumerate(images):
            image = cv2.resize(image, tile, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
            label = f"{before + place + 1}: {clock(self.times[picked[place]])}"
            cv2.rectangle(image, (0, 0), (12 + 9 * len(label), 20), (0, 0, 0), -1)
            cv2.putText(image, label, (5, 15), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (255, 255, 255), 1, cv2.LINE_AA)
            cv2.rectangle(image, (0, 0), (tile[0] - 1, tile[1] - 1), (90, 90, 90), 1)
            x, y = place % columns * tile[0], place // columns * tile[1]
            whole[y:y + tile[1], x:x + tile[0]] = image
        return whole
