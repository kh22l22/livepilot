"""손뼉이나 손가락 튕기는 소리를 알아듣는다. 모델도 받아쓰기도 거치지 않는다.

이런 소리는 조용하다가 0.01초 안에 커지고 곧바로 잦아들며, 높은 소리가 많이 섞여 있다. 말소리는 더 천천히 커지고
낮은 소리가 대부분이라, 커진 때부터 `WAIT`만큼만 더 들어 보면 가릴 수 있다. 책상을 두드리거나 물건이 부딪치는
소리처럼 똑같이 짧고 날카로운 소리는 구별하지 못한다.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable

import numpy as np

from .voice import RATE

STEP = RATE // 200  # 5 ms
BEFORE = 30  # 앞의 0.15초가 조용했는지 본다
WAIT = 16  # 커진 때부터 0.08초 동안 잦아드는지 본다
LOUD = 0.02  # 이보다 작은 소리는 무시한다
RISE = 6.0  # 앞보다 이만큼(배) 커져야 한다
FADED = 0.3  # 끝에 가서 가장 클 때의 이만큼 아래로 줄어야 한다
SUDDEN = 0.55  # 가장 커지기 0.01초 전에는 이만큼 아래여야 한다. 말소리는 그때 이미 이보다 크다
SHARP = 0.35  # 이웃한 두 값의 차이가 소리 크기의 이만큼은 되어야 한다. 1 kHz보다 낮은 소리는 이에 못 미친다


class Snaps:
    def __init__(self) -> None:
        self._before: deque[float] = deque(maxlen=BEFORE)
        self._since: list[float] | None = None  # 갑자기 커진 때부터의 크기
        self._size = 0.0  # 그동안 가장 컸던 소리 그대로의 크기
        self._last = 0.0

    def feed(self, block: np.ndarray) -> bool:
        """소리 한 토막을 넣는다. 짧고 날카로운 소리가 막 지나갔으면 참."""
        sharp = np.abs(np.diff(block, prepend=self._last))  # 낮은 소리를 덜어 내면 말의 모음이 작아진다
        self._last = float(block[-1])
        whole = len(sharp) // STEP * STEP
        steps, sizes = (each[:whole].reshape(-1, STEP).max(axis=1) for each in (sharp, np.abs(block)))
        return any([self._step(float(level), float(size)) for level, size in zip(steps, sizes)])

    def _step(self, level: float, size: float) -> bool:
        if self._since is None:
            if len(self._before) == BEFORE and level > LOUD and level > RISE * np.percentile(self._before, 90):
                self._since, self._size = [level], size
            else:
                self._before.append(level)
            return False
        self._since.append(level)
        self._size = max(self._size, size)
        if len(self._since) < WAIT:
            return False
        since, self._since = self._since, None
        near = [*list(self._before)[-2:], *since]
        self._before.extend(since)
        peak = max(since[:3])
        return (max(since[3:]) < peak and near[since.index(peak)] < SUDDEN * peak and peak > SHARP * self._size
                and float(np.median(since[-6:])) < FADED * peak)


class Listener:
    """소리를 계속 듣다가 기다리던 소리가 날 때마다 그 시각을 `heard`에 넣는다. 따로 정하지 않으면 박수를 기다린다."""

    def __init__(self, source: Callable[..., None], ear: Callable[[np.ndarray], object] | None = None):
        """`source(give, stop)`은 `stop`까지 소리를 토막내어 `give`에 넘긴다. `ear`는 기다리던 소리면 참을 돌려준다."""
        self.heard: deque[float] = deque()
        self.problem = ""
        self._source, self._stop, self._ear = source, threading.Event(), ear or Snaps().feed
        self._thread = threading.Thread(target=self._run, name="snap", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        try:
            self._source(self._give, self._stop)
        except Exception as error:
            self.problem = f"Cannot listen: {error}"

    def _give(self, block: np.ndarray) -> None:
        if self._ear(block):
            self.heard.append(time.perf_counter())

    def close(self) -> None:
        self._stop.set()
        self._thread.join(2)
