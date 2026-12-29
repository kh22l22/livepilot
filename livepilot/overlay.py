"""화면 위에 그리는 것들: 표시, 이름표, 자막, 점수판, 그리고 에이전트의 커서. 화면 캡처에서 빠지므로 모델은 보지 못한다."""

from __future__ import annotations

import tkinter as tk

from . import glass, win
from .screen import Screen

ACCENT, BAD = "#5b9dff", "#ff6b6b"
CLEAR = "#010203"  # 이 색은 투명하게 보인다
FONT = "Malgun Gothic"


class Overlay:
    """모니터 전체를 덮는 투명 창. 마우스는 그대로 통과한다."""

    def __init__(self, root: tk.Tk, screen: Screen):
        self.screen = screen
        self.window = tk.Toplevel(root, bg=CLEAR)
        self.window.withdraw()  # 투명해지기 전의 창이 화면에 스치지 않게 한다
        self.window.title("LivePilot 화면 표시")
        self.window.protocol("WM_DELETE_WINDOW", lambda: None)  # 패널과 함께만 닫힌다
        self.window.overrideredirect(True)
        self.window.geometry(f"{screen.width}x{screen.height}+{screen.left}+{screen.top}")
        self.window.attributes("-topmost", True, "-transparentcolor", CLEAR)
        self.canvas = tk.Canvas(self.window, bg=CLEAR, highlightthickness=0)
        self.canvas.pack(fill="both", expand=True)
        self.window.update_idletasks()
        self.window.deiconify()
        self.window.update_idletasks()
        win.make_click_through(self.window.winfo_id())
        self._timers: dict[str, str] = {}  # 저절로 지울 때를 맞춰 둔 것
        self._tags: dict[int, tuple[int, int, str]] = {}  # 떠 있는 이름표의 자리와 글
        self.hidden = win.hide_from_capture(self.window.winfo_id())
        if not self.hidden:
            self.window.withdraw()  # 모델 화면에 비치면 판단을 흐리므로 아예 쓰지 않는다

    def _at(self, point) -> tuple[int, int]:
        return point[0] - self.screen.left, point[1] - self.screen.top

    def ripple(self, point: tuple[int, int], step: int = 0) -> None:
        x, y = self._at(point)
        tag = f"ripple{x},{y}"
        self.canvas.delete(tag)
        if step < 8:
            r = 8 + step * 4
            self.canvas.create_oval(x - r, y - r, x + r, y + r, outline=ACCENT, width=3, tags=tag)
            self.window.after(25, self.ripple, point, step + 1)

    def _color(self, given: str | None, instead: str) -> str:
        """모델이 고른 색. 알 수 없는 색이면 `instead`."""
        try:
            self.window.winfo_rgb(given or instead)
        except tk.TclError:
            return instead
        return given or instead

    def _label(self, x: int, y: int, text: str, tag: str, size: int, back: str, **how) -> None:
        light = sum(part / 257 * share for part, share in zip(self.window.winfo_rgb(back), (0.3, 0.59, 0.11))) > 150
        item = self.canvas.create_text(x, y, text=text, fill="#101114" if light else "white", tags=tag, font=(FONT, size, "bold"),
                                       **how)
        x0, y0, x1, y1 = self.canvas.bbox(item)
        dx = max(12 - x0, 0) or min(self.screen.width - 12 - x1, 0)  # 화면 밖으로 잘리지 않게 밀어 넣는다
        dy = max(8 - y0, 0) or min(self.screen.height - 8 - y1, 0)
        self.canvas.move(item, dx, dy)
        box = self.canvas.create_rectangle(x0 + dx - 10, y0 + dy - 6, x1 + dx + 10, y1 + dy + 6, fill=back, width=0, tags=tag)
        self.canvas.tag_raise(item, box)

    def _clear(self, tag: str, seconds: float = 0) -> None:
        """지금 지운다. `seconds`를 주면 새로 그린 것을 그만큼 뒤에 지운다."""
        if tag in self._timers:
            self.window.after_cancel(self._timers.pop(tag))
        if seconds:
            self._timers[tag] = self.window.after(int(seconds * 1000), self._clear, tag)
        else:
            self.canvas.delete(tag)

    def caption(self, text: str) -> None:
        self.canvas.delete("caption")
        if text:
            self._label(self.screen.width // 2, self.screen.height - 130, text, "caption", 22, "#101114", anchor="s",
                        justify="center", width=self.screen.width * 7 // 10)

    def board(self, lines: list[tuple[str, int]], seconds: float = 0) -> None:
        """화면 위쪽 가운데의 점수판."""
        self._clear("board")
        if lines:
            self._label(self.screen.width // 2, 28, "     ".join(f"{name} {count}" for name, count in lines), "board", 26,
                        "#101114", anchor="n")
        if seconds:
            self._clear("board", seconds)

    def labels(self, items: list[tuple[int, int, int, str]]) -> None:
        """움직이는 것을 따라다니는 이름표. 글이 그대로면 새로 그리지 않고 옮기기만 한다."""
        for key in set(self._tags) - {item[0] for item in items}:
            self.canvas.delete(f"tag{key}")
            del self._tags[key]
        for key, *spot, text in items:
            x, y = self._at(spot)
            tag = f"tag{key}"
            if key not in self._tags or self._tags[key][2] != text:
                self.canvas.delete(tag)
                self._label(x, y - 30, text, tag, 15, "#1f4fbf", anchor="s")
            x0, y0, x1, y1 = self.canvas.bbox(tag)
            left = min(max(x - (x1 - x0) // 2, 2), self.screen.width - 2 - (x1 - x0))  # 화면 끝에서도 잘리지 않는다
            top = min(max(y - 24 - (y1 - y0), 2), self.screen.height - 2 - (y1 - y0))
            self.canvas.move(tag, left - x0, top - y0)
            self._tags[key] = left, top, text

    def clear(self) -> None:
        for tag in ("mark", "board"):
            self._clear(tag)

    def annotate(self, marks: list[dict], seconds: float, layer: str = "mark") -> None:
        """`seconds`가 0이면 지우라고 할 때까지 남겨 둔다. 가르치는 표시는 다른 층(`layer`)이라 서로 지우지 않는다."""
        self._clear(layer)
        for mark in marks:
            x, y = self._at(mark["at"])
            x1, y1 = self._at(mark["to"]) if mark.get("to") else (x + 80, y + 40)
            color = self._color(mark.get("color"), BAD)
            style = {"width": 5, "tags": layer}
            label = x, y
            if mark["shape"] == "circle":
                self.canvas.create_oval(x - 42, y - 42, x + 42, y + 42, outline=color, **style)
                label = x, y + 66 if y + 90 < self.screen.height else y - 66
            elif mark["shape"] == "box":
                self.canvas.create_rectangle(x, y, x1, y1, outline=color, **style)
                low = max(y, y1) + 24  # 작업 표시줄처럼 맨 아래에 있는 것은 위쪽에 적어 가리지 않는다
                label = (x + x1) // 2, low if low + 24 < self.screen.height else min(y, y1) - 24
            elif mark["shape"] == "arrow":
                self.canvas.create_line(x, y, x1, y1, fill=color, arrow="last", arrowshape=(24, 30, 10), **style)
            elif mark["shape"] == "line":
                self.canvas.create_line(x, y, x1, y1, fill=color, **style)
            if mark.get("text"):
                self._label(*label, mark["text"], layer, mark.get("size") or 15, self._color(mark.get("color"), "#b3261e"),
                            width=self.screen.width // 2)
        if seconds:
            self._clear(layer, seconds)


class Pointer:
    """일하는 동안 마우스를 따라다니는 검은 커서. 에이전트가 마우스를 쥐고 있다는 표시다."""

    SIZE = 44

    def __init__(self, root: tk.Tk, scale: float, hidden: bool = True):
        size = round(self.SIZE * scale)
        self._picture, self._tip = glass.pointer(size), round(size * 0.14)
        self._sheet = glass.Sheet(root, "LivePilot 커서", hidden)
        self._at: tuple[int, int] | None = None

    def follow(self, at: tuple[int, int] | None) -> None:
        """커서를 이 자리로. None이면 감춘다."""
        if at == self._at:
            return
        self._at = at
        if at is None:
            self._sheet.hide()
        else:
            self._sheet.paint(self._picture, at[0] - self._tip, at[1] - self._tip)
