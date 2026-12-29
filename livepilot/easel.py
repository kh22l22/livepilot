"""그리면서 지켜보기. 펜과 색칠이 뜻대로 되는지 이 PC가 화면으로 바로 확인한다.

모델은 답변 하나를 다 쓴 뒤에야 화면을 다시 볼 수 있다. 그래서 획이 찍히지 않거나 색이 새는 것 같은 뚜렷한 실수는
모델을 기다리지 않고 여기서 알아채 그 자리에서 멈추고 되돌린다. 무엇이 왜 잘못됐는지는 오류로 모델에게 알린다.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import cv2
import numpy as np

from .hands import Hands
from .screen import Screen

DIFFERENT = 24  # 색 하나가 이만큼 달라지면 바뀐 것으로 본다
REACH = 0.15  # 그은 획은 보통 이만큼(초)이면 화면에 나타난다
PATIENCE = 1.5  # 그림판처럼 늦게 그리는 앱도 있어, 안 그려졌다고 판단하기 전에는 이만큼(초)까지 기다린다
STRAY = 0.0004  # 칠할 칸 밖에서 화면의 이만큼 넘게 색이 바뀌면 샌 것이다
BULGE = 0.15  # 색이 칸 밖으로 한 변의 이만큼까지 나간 것은 샌 것이 아니라 테두리가 부푼 것으로 본다
BLANK = 0.1  # 획의 이만큼도 찍히지 않았으면 안 그려진 것이다


class Easel:
    def __init__(self, screen: Screen, hands: Hands, dodge: Callable[[int, int], None]):
        self.screen, self.hands, self.dodge = screen, hands, dodge

    # ------------------------------------------------------------ 펜

    def draw(self, strokes: list) -> str:
        """획들을 긋는다. 잇달아 세 획이 찍히지 않으면 남은 획은 긋지 않는다."""
        before = self.screen.frame.image.copy()
        paths = [self._path(stroke) for stroke in strokes]
        ended: list[float] = []
        reach = REACH  # 이 앱이 획을 그려 내는 데 걸리는 시간. 늦는 앱이면 한 번 기다려 보고 늘린다

        def glance() -> None:
            nonlocal reach
            now = time.perf_counter()
            ended.append(now)
            due = sum(now - at > reach for at in ended)
            if due < 3:
                return
            while max(self._marked(path, before) for path in paths[due - 3:due]) < BLANK:
                if time.perf_counter() - ended[due - 1] > PATIENCE:
                    raise ValueError(f"Stopped after {len(ended)} of {len(paths)} strokes: they leave no mark. {_WHY}")
                self.hands.rest(0.01)
                reach = max(reach, time.perf_counter() - ended[due - 3] + REACH)

        self.hands.draw(strokes, before=self.dodge, after=glance)
        done = grew = time.perf_counter()
        marks = [self._marked(path, before) for path in paths]
        while min(marks) < 0.5 and (now := time.perf_counter()) - done < PATIENCE:
            if now - done > reach * 2 and max(marks) >= BLANK and now - grew > REACH * 2:
                break  # 그려지던 것이 멎었다. 남은 획은 종이 밖이거나 같은 색 위에 그은 것이다
            self.hands.pause(0.01)
            seen, marks = sum(marks), [self._marked(path, before) for path in paths]
            grew = time.perf_counter() if sum(marks) > seen else grew
        if max(marks) < BLANK:
            raise ValueError(f"The strokes left no mark. {_WHY}")
        faint = [str(number) for number, mark in enumerate(marks, 1) if mark < 0.4]
        if not faint:
            return "OK"
        return (f"OK, but {len(faint)} of {len(marks)} strokes left little or no mark (number {', '.join(faint[:12])}): "
                "outside the canvas, or on top of the same color")

    def _path(self, stroke) -> np.ndarray:
        """획이 지나는 자리 가운데 확인할 점들. 화면 이미지 안의 픽셀이다."""
        points = np.round(np.asarray(stroke, float)).astype(int) - (self.screen.left, self.screen.top)
        points = points[np.linspace(0, len(points) - 1, min(len(points), 64)).astype(int)]
        return np.clip(points, 1, (self.screen.width - 2, self.screen.height - 2))

    def _marked(self, path: np.ndarray, before: np.ndarray) -> float:
        """획이 지난 자리 가운데 색이 달라진 비율."""
        now, hit = self.screen.frame.image, np.zeros(len(path), bool)
        for dx, dy in ((0, 0), (1, 0), (-1, 0), (0, 1), (0, -1)):
            x, y = path[:, 0] + dx, path[:, 1] + dy
            hit |= np.abs(now[y, x].astype(np.int16) - before[y, x]).max(axis=1) > DIFFERENT
        return float(hit.mean())

    # ------------------------------------------------------------ 색칠

    def fill(self, areas: list[dict]) -> str:
        """칠할 곳을 차례로 누른다. 색이 정해 준 칸 밖으로 새면 바로 되돌리고 멈춘다."""
        same = []
        for number, area in enumerate(areas, 1):
            if not self._fill_one(f"Area {number}", area["at"], area["within"]):
                same.append(str(number))
        if len(same) == len(areas):
            raise ValueError("Nothing changed. The fill tool may not be selected, or the areas already have this color.")
        return "OK" if not same else f"OK, but nothing changed in area {', '.join(same)}: it already had this color"

    def _fill_one(self, name: str, at: list[int], within: list[int]) -> bool:
        x, y = self.screen.to_local(at)
        x0, y0 = self.screen.to_local(within[:2])
        x1, y1 = self.screen.to_local(within[2:], edge=True)
        before = self.screen.frame.image.copy()
        point = self.screen.left + x, self.screen.top + y
        self.dodge(*point)
        self.hands.move(*point)
        clicked = time.perf_counter()
        self.hands.click()
        # 단추에서 마우스가 떠난 자국 같은 다른 변화도 있으므로, 누른 자리의 색이 바뀌는 것을 기다린다
        after = self._after(clicked, lambda image: np.abs(image[y, x].astype(int) - before[y, x]).max() > DIFFERENT)

        color = after[y, x].astype(int)
        moved = cv2.inRange(cv2.absdiff(after, before), (0, 0, 0), (DIFFERENT,) * 3) == 0
        alike = cv2.inRange(after, *(tuple(int(c) for c in np.clip(color + d, 0, 255)) for d in (-DIFFERENT, DIFFERENT)))
        new = moved & (alike > 0)
        if not new[y, x]:
            if np.count_nonzero(moved) < new.size * STRAY:
                return False
            raise ValueError(f"{name}: the color went somewhere else on the screen, not to {at}. "
                             f"{self._undo(before, moved)} Look at the screen before you go on.")

        # 부드럽게 이은 획은 모델이 준 점보다 바깥으로 부푼다. 네모의 네 꼭짓점을 이으면 한 변의 12%쯤 나간다
        wide, tall = (max(round(self.screen.width * 0.012), round(BULGE * side)) for side in (x1 - x0, y1 - y0))
        left, top, right, bottom = max(0, x0 - wide), max(0, y0 - tall), x1 + wide, y1 + tall
        inside = np.count_nonzero(new[top:bottom, left:right])
        if np.count_nonzero(new) - inside > new.size * STRAY:
            gap = self._gap(new[top:bottom, left:right], x - left, y - top)
            where = f" near {list(self._model(left + gap[0], top + gap[1]))}" if gap else ""
            raise ValueError(f"{name}: the color leaked out of its area through a gap in the outline{where}. "
                             f"{self._undo(before, moved)} Close the gap with the pen, then fill again.")
        thick = cv2.distanceTransform(new[top:bottom, left:right].astype(np.uint8), cv2.DIST_L2, 3).max() * 2
        if inside < (x1 - x0) * (y1 - y0) * 0.015 or thick < min(x1 - x0, y1 - y0) * 0.03:
            raise ValueError(f"{name}: only a few pixels changed. {at} is on a line instead of inside the area, or the "
                             f"fill tool is not selected. {self._undo(before, moved)}")
        return True

    def _undo(self, before: np.ndarray, moved: np.ndarray) -> str:
        """Ctrl+Z로 되돌리고, 바뀌었던 자리가 정말 돌아왔는지 본다."""
        pressed = time.perf_counter()
        self.hands.key("ctrl+z")
        rows, columns = np.nonzero(moved)
        some = slice(None, None, len(rows) // 5000 + 1)  # 넓게 샌 색은 점이 수백만 개라 고르게 몇천 개만 본다
        rows, columns = rows[some], columns[some]

        def back(image: np.ndarray) -> bool:
            left = np.abs(image[rows, columns].astype(np.int16) - before[rows, columns]).max(axis=1) > DIFFERENT
            return left.mean() < 0.1

        return "It was undone at once." if back(self._after(pressed, back)) else "Undo did not work, so clean it up first."

    def _after(self, since: float, came: Callable[[np.ndarray], bool]) -> np.ndarray:
        """기다리던 변화가 나타나고 잠잠해진 화면. 끝내 나타나지 않으면 `PATIENCE`초 뒤의 화면."""
        while not came(self.screen.frame.image) and time.perf_counter() - since < PATIENCE:
            self.hands.pause(0.01)
        return self.screen.settle(time.perf_counter(), first=0.05, quiet=0.05, limit=0.35).image

    def _model(self, x: int, y: int) -> tuple[int, int]:
        return self.screen.from_desktop(self.screen.left + x, self.screen.top + y)

    @staticmethod
    def _gap(new: np.ndarray, x: int, y: int) -> tuple[int, int] | None:
        """색이 빠져나간 좁은 틈. 칠해진 곳을 조금씩 깎다가, 안쪽과 바깥쪽이 갈라지는 자리를 찾는다."""
        image = new.astype(np.uint8)
        for width in (3, 5, 9, 15, 25, 41):
            count, labels = cv2.connectedComponents(cv2.erode(image, np.ones((width, width), np.uint8)))
            ys, xs = np.nonzero(labels)
            if count < 3 or not len(xs):
                continue
            nearest = np.argmin((xs - x) ** 2 + (ys - y) ** 2)
            inner = labels == labels[ys[nearest], xs[nearest]]
            if inner[0].any() or inner[-1].any() or inner[:, 0].any() or inner[:, -1].any():
                continue
            grow = np.ones((width * 2 + 3,) * 2, np.uint8)
            meet = cv2.dilate(inner.astype(np.uint8), grow) & cv2.dilate(((labels > 0) & ~inner).astype(np.uint8), grow)
            meet &= image
            if meet.any():
                _, _, stats, centers = cv2.connectedComponentsWithStats(meet)
                return tuple(int(c) for c in centers[1 + np.argmax(stats[1:, cv2.CC_STAT_AREA])])
        return None


_WHY = ("Most likely the pen is no longer selected. Click the pen and its color again now, then repeat only these strokes. "
        "If that was not it, the color matches the background or the strokes are outside the canvas.")
