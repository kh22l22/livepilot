"""빠짐없이 세기.

지금 어떤지를 1초에 몇 번 묻는 것으로는 그 사이에 일어났다 끝난 일을 놓친다. 그래서 0.1초마다 한 장씩 남겨 두었다가 열두
순간을 한 그림에 모아 보이고, 순간마다 한 글자로 답하게 한다. 답들을 때에 맞추어 이어 붙이면 무엇이 언제 시작되었는지가
남으므로, 답이 늦거나 뒤섞여 와도 세는 수는 달라지지 않는다. 그림은 반씩 겹쳐 보내어 순간마다 두 번 묻는다.
"""

from __future__ import annotations

import time
from collections import Counter

import cv2
import numpy as np

from .screen import jpeg_block

EACH = 0.1  # 순간과 순간 사이(초)
MOMENTS, ACROSS = 12, 4  # 한 그림에 모으는 순간의 수와 한 줄에 놓는 수
STEP = 6  # 다음 그림은 이만큼 뒤의 순간부터 담는다
SIDE = 256  # 한 순간의 긴 변(픽셀)
TOP = 20  # 번호를 적는 자리의 높이


class Film:
    def __init__(self, screen, region: list[int], count: int, seconds: float):
        self.screen, self.region, self.count = screen, region, count
        self.began, self.length = time.perf_counter(), max(MOMENTS, int(seconds / EACH))
        self.events: list[tuple[float, int]] = []  # 바뀐 때와 그때부터의 상황. -1이면 해당 없음
        self.judged = 0
        self._kept: dict[int, np.ndarray] = {}
        self._newest = self._end = -1  # 마지막으로 남긴 순간과, 어디까지 물었는지
        self._next, self._forced = 0, False
        self._asked: dict[float, int] = {}  # 보낸 그림의 때와 거기 담긴 첫 순간
        self._votes: dict[int, list[int]] = {}
        self._told: Counter[int] = Counter()  # 시작되었다고 이미 알린 횟수

    def remember(self) -> None:
        slot = min(int((time.perf_counter() - self.began) / EACH), self.length - 1)
        if slot > self._newest:
            part = self.screen.crop(self.region)
            scale = SIDE / max(part.shape[:2])
            image = cv2.resize(part, (max(1, round(part.shape[1] * scale)), max(1, round(part.shape[0] * scale))),
                               interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
            self._kept |= {each: image for each in range(self._newest + 1, slot + 1)}
            self._newest = slot

    def look(self) -> dict:
        """지금 모습 하나."""
        part = self.screen.crop(self.region)
        scale = min(1.0, 2 * SIDE / max(part.shape[:2]))
        return jpeg_block(cv2.resize(part, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA), quality=75)

    def forget(self) -> None:
        """그대로인 그림도 다시 보낸다."""
        self._forced = True

    @property
    def rest(self) -> bool:
        """시간은 다 되었지만 아직 묻지 않은 순간이 있는가."""
        return self._end < self.length - 1

    def shot(self, _again: bool = False) -> tuple[float, dict] | None:
        """다음에 물을 열두 순간. 아직 모이지 않았거나 앞서 물은 것에서 달라진 것이 없으면 None."""
        self.remember()
        start = self._next
        if self._newest - (start + MOMENTS - 1) >= STEP:
            start = self._end + 1  # 답이 밀렸으면 겹치지 않게 보내어 따라잡는다
        if self._newest == self.length - 1 and self.rest:
            start = min(start, self.length - MOMENTS)
        if start + MOMENTS - 1 > self._newest or not self.rest:
            return None
        pictures = [self._kept[slot] for slot in range(start, start + MOMENTS)]
        before = self._kept.get(self._end)
        still = before is not None and not self._forced and all(_same(before, each) for each in {id(p): p for p in pictures}.values())
        self._next, self._end, self._forced = start + STEP, start + MOMENTS - 1, False
        for slot in [slot for slot in self._kept if slot <= start]:  # 마지막 그림은 조금 되돌아가 담을 수 있다
            del self._kept[slot]
        if still:
            return None  # 답이 없는 순간은 앞 순간과 같은 것으로 친다
        at = self.began + self._end * EACH
        self._asked[at] = start
        return at, jpeg_block(_sheet(pictures), quality=75)

    def read(self, at: float, answer: str) -> list[int]:
        """답을 이어 붙이고, 그래서 새로 시작된 것으로 드러난 상황의 번호들을 돌려준다."""
        letters = "".join((answer.strip().splitlines() or [""])[-1].upper().split())
        said = [-1 if letter == "N" else ord(letter) - 65 for letter in letters]
        start = self._asked.pop(at, None)
        if start is not None and len(said) == MOMENTS and all(-1 <= each < self.count for each in said):
            self.judged += 1
            for n, each in enumerate(said):
                self._votes.setdefault(start + n, []).append(each)
        self._piece_together()  # 알아들을 수 없는 답이어도, 이 답을 기다리던 순간들은 이제 셀 수 있다
        begun = Counter(number for _, number in self.events if number >= 0)
        new = list((begun - self._told).elements())
        self._told |= begun
        return new

    def close(self) -> None:
        """더 올 답이 없다. 받은 것만으로 마저 센다."""
        self._asked.clear()
        self._piece_together()

    def _piece_together(self) -> None:
        turns: list[tuple[int, int]] = []
        sure = min(self._asked.values(), default=self.length)  # 아직 답이 오지 않은 순간부터는 세었다가 물리게 될 수 있다
        for slot in sorted(slot for slot in self._votes if slot < sure):
            (best, times), said = Counter(self._votes[slot]).most_common(1)[0], self._votes[slot]
            if turns and best == turns[-1][1] or times * 2 <= len(said):
                continue  # 두 답이 갈리면 앞 순간과 같은 것으로 친다
            if len(turns) > 1 and turns[-1] == (slot - 1, -1) and turns[-2][1] == best:
                turns.pop()  # 한 순간만 아니었던 것은 답이 흔들린 것이다. 한 번을 두 번으로 세지 않는다
            else:
                turns.append((slot, best))
        self.events = [(self.began + slot * EACH, number) for slot, number in turns]

    def begun(self, number: int, seen: bool = False) -> int:
        """이 상황이 시작된 횟수. `seen`이면 지켜보기 시작할 때 이미 그랬던 것은 뺀다."""
        return sum(each == number for _, each in self.events[int(seen):])


def _same(one: np.ndarray, other: np.ndarray) -> bool:
    return one is other or np.count_nonzero(cv2.absdiff(one, other).max(axis=2) > 16) < one.shape[0] * one.shape[1] * 0.0005


def _sheet(pictures: list[np.ndarray]) -> np.ndarray:
    """왼쪽에서 오른쪽으로, 그다음 아래로. 번호는 그림을 가리지 않게 위에 따로 적는다."""
    cells = []
    for n, each in enumerate(pictures, 1):
        cell = cv2.copyMakeBorder(each, TOP, 2, 1, 1, cv2.BORDER_CONSTANT)
        cells.append(cv2.putText(cell, str(n), (4, TOP - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 1, cv2.LINE_AA))
    return np.vstack([np.hstack(cells[row:row + ACROSS]) for row in range(0, MOMENTS, ACROSS)])