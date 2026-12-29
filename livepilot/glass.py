"""어두운 유리 알약 모양의 창.

tkinter 창은 모서리를 매끄럽게 깎을 수 없다. 그래서 그림자와 테두리까지 그린 투명 창을 아래에 깔고, 글자와 단추가 있는
보통 창을 테두리 바로 안쪽에 얹는다. 앞 창의 거친 모서리는 같은 색 위에 놓여 보이지 않는다. 두 창은 늘 함께 움직인다.
"""

from __future__ import annotations

import base64
import logging
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import font as tkfont

import cv2
import numpy as np

from . import win

log = logging.getLogger(__name__)

FILL = "#1b1c1f"
ICON = Path(__file__).resolve().parent.parent / "LivePilot.ico"
PAD = 26  # 그림자와 빛이 번지는 자리(픽셀, 100% 배율에서)
RIM = 3  # 매끄럽게 그린 테두리의 두께(픽셀). 앞 창은 이만큼 안쪽에 놓인다
LAYERED, THROUGH, TOOL, IDLE, LISTED = 0x80000, 0x20, 0x80, 0x08000000, 0x40000  # 창의 성질(WS_EX_)


AWAY = -20000  # 화면 밖


def bgr(color: str) -> np.ndarray:
    return np.array([int(color[n:n + 2], 16) for n in (5, 3, 1)], np.float32)


def slab(width: int, height: int, radius: float, pad: int, fill: str = FILL, glow: str = "", strength: float = 0.0,
         art: np.ndarray | None = None) -> np.ndarray:
    """모서리가 둥근 판. 둘레에 그림자가 지고, `glow` 색 빛이 `strength`만큼 번진다. 투명도를 미리 곱한 BGRA.
    `art`를 주면 한 가지 색 대신 판과 크기가 같은 그 그림(BGR)으로 채운다."""
    y, x = np.mgrid[0:height + 2 * pad, 0:width + 2 * pad].astype(np.float32)
    x, y = x + 0.5 - pad - width / 2, y + 0.5 - pad - height / 2
    across, down = np.abs(x) - (width / 2 - radius), np.abs(y) - (height / 2 - radius)
    far = np.hypot(np.maximum(across, 0), np.maximum(down, 0)) + np.minimum(np.maximum(across, down), 0) - radius  # 가장자리까지의 거리

    body = np.clip(0.5 - far, 0, 1)
    under = 0.42 * np.exp(-np.square(np.maximum(np.roll(far, pad // 5, axis=0), 0) / (pad * 0.42)))  # 그림자는 조금 아래로
    halo = strength * 0.75 * np.exp(-np.maximum(far, 0) / (pad * 0.24)) if glow else np.zeros_like(far)
    fade = np.clip((pad - np.maximum(far, 0)) / (pad * 0.35), 0, 1)
    under, halo = under * fade, halo * fade

    band = np.clip(1.6 - np.abs(far + 0.9), 0, 1)  # 유리 테두리: 왼쪽 위와 오른쪽 아래가 밝다
    slant = np.abs(x / (width / 2) + y / (height / 2)) / 2
    bright = band * (0.16 + 0.5 * np.clip(slant, 0, 1) ** 2)
    base = bgr(fill) if art is None else np.pad(art, ((pad, pad), (pad, pad), (0, 0)), "edge")
    color = base + (255 - base) * bright[..., None]
    if glow:
        color += (bgr(glow) - color) * (band * strength * 0.9)[..., None]

    around = halo + under * (1 - halo)
    alpha = body + around * (1 - body)
    light = body[..., None] * color + ((1 - body) * halo)[..., None] * (bgr(glow) if glow else 0)
    return np.dstack([light, alpha * 255]).round().clip(0, 255).astype(np.uint8)


def pointer(size: int) -> np.ndarray:
    """에이전트가 마우스를 쥐고 있음을 알리는 커서. 끝이 둥근 검은 화살촉에 흰 테두리."""
    big = size * 4
    tip, left, notch, right = np.array([[0.16, 0.14], [0.38, 0.86], [0.52, 0.56], [0.86, 0.44]]) * big
    shape = np.array([tip, left, notch, right], np.int32)

    def drawn(thick: float) -> np.ndarray:
        canvas = np.zeros((big, big), np.uint8)
        cv2.fillPoly(canvas, [shape], 255)
        cv2.polylines(canvas, [shape], True, 255, max(1, round(big * thick)), cv2.LINE_AA)
        return cv2.resize(canvas, (size, size), interpolation=cv2.INTER_AREA).astype(np.float32) / 255

    outer, inner = drawn(0.2), drawn(0.1)
    shade = cv2.GaussianBlur(outer, (0, 0), size * 0.06) * 0.35
    alpha = outer + shade * (1 - outer)
    white = 255 * outer * (1 - inner) + 18 * inner
    return np.dstack([white, white, white, alpha * 255]).round().clip(0, 255).astype(np.uint8)


def logo(size: int) -> np.ndarray:
    """로고 그림(BGR). docs/images/icon.svg와 같은 모양이고, 모서리는 깎지 않았다."""
    big = size * 4
    down = ((np.arange(big, dtype=np.float32) + 0.5) / big)[:, None, None]

    def shade(top: str, bottom: str, start: float, end: float) -> np.ndarray:
        return bgr(top) + (bgr(bottom) - bgr(top)) * np.clip((down - start) / (end - start), 0, 1)

    def drawn(points: list[tuple[int, int]], thick: int = 0) -> np.ndarray:
        shape, canvas = np.round(np.array(points) * big / 512).astype(np.int32), np.zeros((big, big), np.uint8)
        cv2.fillPoly(canvas, [shape], 255)
        if thick:
            cv2.polylines(canvas, [shape], True, 255, round(big * thick / 512), cv2.LINE_AA)
        return canvas[..., None].astype(np.float32) / 255

    picture = np.broadcast_to(shade("#8cc4ff", "#2f74f8", 0, 355 / 512), (big, big, 3))
    fold = drawn([(0, -14), (540, 512), (0, 512)])  # 종이비행기의 접힌 쪽
    for mask, color in ((drawn([(0, 352), (512, 215), (512, 512), (0, 512)]), shade("#1f46ab", "#0f2560", 215 / 512, 1)),
                        (drawn([(130, 116), (410, 220), (284, 270), (234, 396)], 34), bgr("#ffffff")),
                        (drawn([(130, 116), (284, 270), (234, 396)], 34) * fold, bgr("#b9d3ff"))):
        picture = picture + (color - picture) * mask
    return cv2.resize(picture, (size, size), interpolation=cv2.INTER_AREA)


def badge(window: tk.Tk | tk.Toplevel) -> None:
    """창에 LivePilot 아이콘을 단다. `default=`로 한 번에 달면 나중에 여는 창에는 붙지 않아 창마다 부른다."""
    try:
        window.iconbitmap(str(ICON))
    except tk.TclError:
        pass  # 아이콘 파일이 없어도 창은 열려야 한다


def photo(picture: np.ndarray) -> tk.PhotoImage:
    return tk.PhotoImage(data=base64.b64encode(cv2.imencode(".png", picture.round().clip(0, 255).astype(np.uint8))[1].tobytes()))


class Pill(tk.Label):
    """양 끝이 둥근 단추."""

    def __init__(self, parent: tk.Misc, text: str, command: Callable[[], object], color: str, ink: str, words: tuple, scale: float):
        super().__init__(parent, bg=parent["bg"], fg=ink, font=words, compound="center", bd=0, padx=0, pady=0, cursor="hand2")
        root = self._root()
        # 그림과 글꼴은 창이 닫힐 때까지 둔다. 다른 스레드에서 치워지면 tkinter가 멈출 수 있다.
        self._made = root.__dict__.setdefault("pills", {})
        self._font = self._made.setdefault(words, None) or tkfont.Font(root, font=words)
        self._made[words] = self._font
        self._color, self._scale = color, scale
        self.bind("<ButtonRelease-1>", lambda _event: command())
        self.bind("<Enter>", lambda _event: self.configure(image=self._faces[1]))
        self.bind("<Leave>", lambda _event: self.configure(image=self._faces[0]))
        self.say(text)

    def say(self, text: str) -> None:
        width, height = self._font.measure(text) + round(26 * self._scale), round(30 * self._scale)
        look = width, self._color, self["bg"]
        if look not in self._made:
            self._made[look] = self._draw(width, height)
        self._faces = self._made[look]
        self.configure(text=text, image=self._faces[0])

    def _draw(self, width: int, height: int) -> list[tk.PhotoImage]:
        """보통 때와 마우스를 올렸을 때의 모습."""
        y, x = np.mgrid[0:height, 0:width] + 0.5
        far = np.hypot(np.maximum(np.abs(x - width / 2) - (width - height) / 2, 0), y - height / 2) - height / 2
        body = np.clip(0.5 - far, 0, 1)[..., None]
        light = bgr(self._color), bgr(self._color) * 0.86 + 255 * 0.14 if sum(bgr(self._color)) < 380 else bgr(self._color) * 0.88
        return [photo(bgr(self["bg"]) * (1 - body) + color * body) for color in light]


class Sheet:
    """그림만 보여 주는 투명 창. 마우스는 그대로 통과한다."""

    def __init__(self, root: tk.Misc, title: str, hidden: bool = True):
        self.window = tk.Toplevel(root)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.geometry(f"1x1+{AWAY}+{AWAY}")
        self.window.title(title)
        self.window.protocol("WM_DELETE_WINDOW", lambda: None)
        self.window.attributes("-topmost", True)
        self.window.update_idletasks()
        self.window.deiconify()
        self.window.update_idletasks()
        self.hwnd = win.top(self.window.winfo_id())
        win.add_style(self.hwnd, LAYERED | THROUGH | TOOL | IDLE)
        self.unseen = win.hide_from_capture(self.hwnd) or not hidden
        self.shown = self.refused = False
        win.set_shown(self.hwnd, False)

    def paint(self, picture: np.ndarray, x: int, y: int) -> None:
        if not self.unseen:
            return  # 모델 화면에 비칠 창이라면 아예 띄우지 않는다
        if not win.paint(self.hwnd, picture, x, y):
            if not self.refused:  # 화면이 잠긴 동안처럼 잠깐일 수 있으니 다음에 다시 그려 본다
                self.refused = True
                log.warning("Windows가 패널의 배경 그림을 받지 않았습니다")
            return
        self.refused = False
        if not self.shown:
            self.shown = True
            win.set_shown(self.hwnd, True)

    def hide(self) -> None:
        if self.shown:
            self.shown = False
            win.set_shown(self.hwnd, False)


class Glass:
    """유리판과 그 위에 얹은 보통 창 `front`. 글자와 단추는 `front`에 넣는다."""

    def __init__(self, root: tk.Tk, front: tk.Tk | tk.Toplevel, radius: int, scale: float, hidden: bool = True):
        self.front, self.radius, self.scale = front, radius, scale
        front.withdraw()  # 제자리로 가기 전의 빈 창이 화면에 스치지 않게 한다. 유리판을 만드는 동안에도 그려질 수 있어 먼저 한다
        self.sheet = Sheet(root, "LivePilot 배경", hidden)
        front.overrideredirect(True)
        front.configure(bg=FILL)
        front.geometry(f"1x1+{AWAY}+{AWAY}")
        front.attributes("-topmost", True)
        front.update_idletasks()
        front.deiconify()
        front.update_idletasks()
        self.hwnd = win.top(front.winfo_id())
        self.unseen = win.hide_from_capture(self.hwnd) if hidden else True
        win.set_owner(self.hwnd, self.sheet.hwnd)
        self.x = self.y = 0
        self.width = self.height = 0
        self.glow, self.strength = "", 0.0
        self.shown = False
        self.art, self.corner = None, 0.0  # 판이 이 그림만 한 크기가 되면 이것으로 채우고 모서리를 이만큼 둥글린다
        self.pictures: dict[tuple, np.ndarray] = {}  # 크기와 빛마다 그려 둔 그림들
        self._size = 0, 0
        self._broad = 0  # 너비가 미끄러지는 동안 거쳐 가는 가장 넓은 너비
        self._spot: tuple = ()

    def px(self, n: float) -> int:
        return round(n * self.scale)

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.x + self.width, self.y + self.height

    def place(self, x: int, y: int, width: int, height: int, broad: int = 0) -> None:
        """바깥 테두리의 자리와 크기를 정한다. 너비를 조금씩 바꾸는 중이면 `broad`에 그동안의 가장 넓은 너비를 준다."""
        spot = x, y, width, height, self.shown
        if spot == self._spot:
            return
        self._spot = spot
        self.x, self.y, self.width, self.height, self._broad = x, y, width, height, broad
        inner = width - 2 * RIM, height - 2 * RIM
        if self.shown:
            self._picture()  # 그리는 데 시간이 걸린다. 앞 창을 옮긴 뒤에 그리면 두 창이 어긋나 떨려 보인다
        win.put(self.hwnd, *((x + RIM, y + RIM) if self.shown else (AWAY, AWAY)), *inner)
        if (width, height) != self._size:
            self._size = width, height
            win.shape(self.hwnd, *inner, max(round(self._look(width)[0]) - RIM, 1))
        self.draw()

    def _look(self, width: int) -> tuple[float, np.ndarray | None]:
        """이 너비일 때 모서리의 둥글기와 채울 그림."""
        if self.art is not None and self.art.shape[:2] == (self.height, width):
            return self.corner, self.art
        return min(self.px(self.radius), self.height / 2), None

    def draw(self) -> None:
        if self.shown:
            pad = self.px(PAD)
            self.sheet.paint(self._picture(), self.x - pad, self.y - pad)

    def _picture(self) -> np.ndarray:
        """지금 크기와 빛의 그림. 너비가 미끄러지는 동안에는 넓은 그림의 양 끝을 이어 붙여 걸음마다 새로 그리지 않는다."""
        look, pad = (self.glow, round(self.strength, 1)), self.px(PAD)
        if (ready := self.pictures.get((self.width, self.height, look))) is not None:
            return ready
        wide = next((picture for (width, height, lit), picture in self.pictures.items()
                     if self._broad and width > self.width and (height, lit) == (self.height, look)), None)
        if wide is None:
            width = max(self.width, self._broad)
            if len(self.pictures) >= 24:
                self.pictures.clear()
            radius, art = self._look(width)
            wide = slab(width, self.height, radius, pad, FILL, *look, art)
            self.pictures[width, self.height, look] = wide
            if width == self.width:
                return wide
        left = (self.width + 2 * pad) // 2
        return np.concatenate((wide[:, :left], wide[:, left - self.width - 2 * pad:]), axis=1)

    def shine(self, glow: str, strength: float) -> None:
        if (glow, round(strength, 1)) != (self.glow, round(self.strength, 1)):
            self.glow, self.strength = glow, strength
            self.draw()

    def show(self) -> None:
        if not self.shown:
            self.shown = True
            self.place(self.x, self.y, self.width, self.height)

    def hide(self) -> None:
        if self.shown:
            self.shown = False
            self.place(self.x, self.y, self.width, self.height)  # 창을 아예 감추면 그동안 글의 높이를 잴 수 없다
            self.sheet.hide()

    def release(self) -> None:
        """닫기 전에 두 창을 떼어 놓는다. 붙은 채로 유리판이 먼저 닫히면 앞 창까지 끌고 간다."""
        win.set_owner(self.hwnd, 0)
