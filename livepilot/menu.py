"""패널에서 여는 메뉴. Windows의 메뉴는 모서리와 간격을 바꿀 수 없고 화면 캡처에도 비치므로 유리판 위에 직접 그린다."""

from __future__ import annotations

import tkinter as tk
from collections.abc import Callable
from dataclasses import dataclass
from tkinter import font as tkfont

import numpy as np

from . import glass, win
from .overlay import FONT

BACK, LIT, LINE, TEXT, MUTED, ACCENT = glass.FILL, "#33363d", "#33353b", "#f1f2f4", "#9a9fa8", "#5b9dff"
CHECK, MORE = "\ue73e", "\ue76c"
ROW, TITLE, RULE = 34, 28, 13  # 고를 것, 묶음 이름, 가르는 줄의 높이
EDGE, GAP, ROUND = 6, 6, 14  # 메뉴 안쪽의 여백, 옆 메뉴와의 틈, 모서리의 둥글기
LEAST, MOST = 210, 470  # 메뉴의 너비
WAIT = 140  # 마우스가 이만큼(ms) 머물러야 옆 메뉴를 바꾼다. 비스듬히 옆 메뉴로 가는 길에 바뀌지 않게 한다


@dataclass
class Item:
    label: str = ""
    command: Callable[[], object] | None = None
    menu: Menu | None = None
    note: str = ""  # 오른쪽에 흐리게 적는 지금 값
    icon: str = ""
    on: bool = False  # 지금 고른 것인가
    color: str = TEXT

    @property
    def alive(self) -> bool:
        return bool(self.command or self.menu)

    @property
    def height(self) -> int:
        return ROW if self.alive else TITLE if self.label else RULE


class Menu(list[Item]):
    def add(self, label: str, command: Callable[[], object], icon: str = "", on: bool = False, note: str = "",
            color: str = TEXT) -> None:
        self.append(Item(label, command, None, note, icon, on, color))

    def sub(self, label: str, menu: Menu, icon: str = "", note: str = "") -> None:
        self.append(Item(label, None, menu, note, icon))

    def title(self, text: str) -> None:
        self.append(Item(text))

    def line(self) -> None:
        self.append(Item())


class Level:
    """메뉴 창 하나. 창을 만드는 데 시간이 걸리므로 닫아도 버리지 않고 화면 밖에 두었다가 다른 메뉴로 다시 채운다."""

    def __init__(self, popup: Popup):
        self.popup, self.menu, self.lit, self.tops = popup, Menu(), -1, [0]
        self.front = tk.Toplevel(popup.root)
        self.front.title("LivePilot 메뉴")
        self.glass = glass.Glass(popup.root, self.front, ROUND, popup.scale, popup.hidden)
        self.glass.pictures = popup.pictures
        self.canvas = tk.Canvas(self.front, bg=BACK, highlightthickness=0, bd=0, cursor="hand2", yscrollincrement=1)
        self.canvas.pack(fill="x", pady=popup.px(EDGE) - glass.RIM)
        for event, act in (("<Motion>", self._moved), ("<Leave>", self._left), ("<ButtonRelease-1>", self._clicked)):
            self.canvas.bind(event, act)
        self.front.bind("<MouseWheel>", lambda event: self.roll(-event.delta * popup.px(ROW) // 120 * 2))
        for key, press in popup.keys.items():
            self.front.bind(f"<{key}>", lambda _event, press=press: press())

    def fill(self, menu: Menu) -> None:
        """이 메뉴의 글과 그림을 채우고 크기를 정한다."""
        popup, self.menu, self.lit = self.popup, menu, -1
        px, words, small, icons = popup.px, popup.font(FONT, 10), popup.font(FONT, 9), (popup.icons, 11)
        left = px(38 if any(item.icon or item.on for item in menu) else 14)
        right = px(34 if any(item.menu for item in menu) else 16)

        def need(item: Item) -> int:
            return (words if item.alive else small).measure(item.label) + (small.measure(item.note) + px(24) if item.note else 0)

        self.width = min(max(px(LEAST), left + right + max(map(need, menu), default=0)), px(MOST), popup.area[2] - 2 * px(EDGE))
        self.tops = [0]
        for item in menu:
            self.tops.append(self.tops[-1] + px(item.height))
        rim = px(EDGE)
        self.height = min(self.tops[-1] + 2 * rim, popup.area[3] - 2 * px(EDGE))  # 화면보다 길면 굴려서 본다

        inner, canvas = self.width - 2 * glass.RIM, self.canvas
        canvas.delete("all")
        canvas.configure(width=inner, height=self.height - 2 * rim, scrollregion=(0, 0, inner, self.tops[-1]))
        canvas.yview_moveto(0)
        self.glow = canvas.create_image(rim - glass.RIM, 0, anchor="nw", state="hidden",
                                        image=popup.patch(self.width - 2 * rim, px(ROW)))
        shift = glass.RIM  # 앞 창은 테두리만큼 안쪽에 있다
        for item, top in zip(menu, self.tops):
            middle = top + px(item.height) // 2
            if not item.label:
                canvas.create_line(px(14) - shift, middle, self.width - px(14) - shift, middle, fill=LINE)
                continue
            if not item.alive:
                canvas.create_text(px(16) - shift, middle + px(2), text=item.label, font=small, fill=MUTED, anchor="w")
                continue
            if item.icon or item.on:
                canvas.create_text(px(23) - shift, middle, text=item.icon or CHECK, font=icons, anchor="center",
                                   fill=ACCENT if item.on else item.color if item.color != TEXT else MUTED)
            room = self.width - left - right
            if item.note:
                canvas.create_text(self.width - right - shift, middle, text=item.note, font=small, fill=MUTED, anchor="e")
                room -= small.measure(item.note) + px(24)
            canvas.create_text(left - shift, middle, text=popup.fit(item.label, words, room), font=words, fill=item.color, anchor="w")
            if item.menu:
                canvas.create_text(self.width - px(19) - shift, middle, text=MORE, font=(popup.icons, 8), fill=MUTED)
        self.thumb = canvas.create_rectangle(0, 0, 0, 0, fill="#565a63", width=0)
        self._show_thumb()

    def _at(self, y: int) -> int:
        """이 높이에 있는, 고를 수 있는 것의 차례. 없으면 -1."""
        y = self.canvas.canvasy(y)
        return next((n for n, item in enumerate(self.menu) if item.alive and self.tops[n] <= y < self.tops[n + 1]), -1)

    def _moved(self, event) -> None:
        self.popup.hover(self, self._at(event.y))

    def _left(self, _event) -> None:
        self.popup.hover(self, -1)

    def _clicked(self, event) -> None:
        if 0 <= event.x < self.width and (number := self._at(event.y)) >= 0:
            self.popup.pick(self, number)

    def light(self, number: int) -> None:
        if number != self.lit:
            self.lit = number
            if number >= 0:
                self.canvas.coords(self.glow, self.popup.px(EDGE) - glass.RIM, self.tops[number])
            self.canvas.itemconfigure(self.glow, state="normal" if number >= 0 else "hidden")

    def step(self, way: int) -> None:
        """위아래 화살표: 다음으로 고를 수 있는 것을 밝힌다. 끝에서는 반대쪽 끝으로 간다."""
        count = len(self.menu)
        start = self.lit if self.lit >= 0 else -1 if way > 0 else count
        for n in range(1, count + 1):
            number = (start + way * n) % count
            if self.menu[number].alive:
                self.light(number)
                top, bottom = self.canvas.canvasy(0), self.canvas.canvasy(self.height - 2 * self.popup.px(EDGE))
                self.roll(int(min(self.tops[number] - top, 0) or max(self.tops[number + 1] - bottom, 0)))
                return

    def roll(self, much: int) -> None:
        self.canvas.yview_scroll(much, "units")
        self._show_thumb()

    def _show_thumb(self) -> None:
        """다 보이지 않을 때 어디쯤을 보고 있는지 알리는 막대."""
        view, whole = self.height - 2 * self.popup.px(EDGE), self.tops[-1]
        if whole > view:
            top = self.canvas.canvasy(0)
            start, right = top + view * top / whole, self.width - 2 * glass.RIM
            self.canvas.coords(self.thumb, right - self.popup.px(4), start, right - self.popup.px(1), start + view * view / whole)

    def close(self) -> None:
        self.glass.hide()
        if win.foreground() == self.glass.hwnd:  # 화면 밖의 창이 글쇠를 받고 있으면 안 된다. 감추면 Windows가 다른 창에 넘긴다
            win.set_shown(self.glass.hwnd, False)
            win.set_shown(self.glass.hwnd, True)

    def destroy(self) -> None:
        self.glass.release()
        self.front.destroy()
        self.glass.sheet.window.destroy()


class Popup:
    """열려 있는 메뉴와 거기서 옆으로 펼친 메뉴들."""

    def __init__(self, root: tk.Tk, scale: float, area: tuple[int, int, int, int], icons: str, hidden: bool = True):
        self.root, self.scale, self.area, self.icons, self.hidden = root, scale, area, icons, hidden
        self.levels: list[Level] = []
        self._spare: list[Level] = []  # 닫아 둔 메뉴 창들
        self.keys = {"Down": lambda: self.levels and self.levels[-1].step(1), "Up": lambda: self.levels and self.levels[-1].step(-1),
                     "Right": lambda: self._enter(False), "Return": lambda: self._enter(True),
                     "Left": lambda: len(self.levels) > 1 and self._trim(len(self.levels) - 1), "Escape": self.close}
        self._made: dict = {}  # 그림과 글꼴. 다른 스레드에서 치워지면 tkinter가 멈출 수 있어 끝까지 둔다
        self.pictures: dict = {}  # 같은 크기의 메뉴를 다시 열 때 그림자까지 새로 그리지 않는다
        self._later, self._before, self._armed = "", 0, False

    def px(self, n: float) -> int:
        return round(n * self.scale)

    def font(self, *look) -> tkfont.Font:
        if look not in self._made:
            self._made[look] = tkfont.Font(self.root, font=look)
        return self._made[look]

    def patch(self, width: int, height: int) -> tk.PhotoImage:
        """마우스가 올라온 줄에 까는 둥근 바탕."""
        if (width, height) not in self._made:
            radius = self.px(8)
            y, x = np.mgrid[0:height, 0:width] + 0.5
            across, down = np.abs(x - width / 2) - (width / 2 - radius), np.abs(y - height / 2) - (height / 2 - radius)
            body = np.clip(radius + 0.5 - np.hypot(np.maximum(across, 0), np.maximum(down, 0)), 0, 1)[..., None]
            self._made[width, height] = glass.photo(glass.bgr(BACK) * (1 - body) + glass.bgr(LIT) * body)
        return self._made[width, height]

    @staticmethod
    def fit(text: str, words: tkfont.Font, room: int) -> str:
        if words.measure(text) <= room:
            return text
        while text and words.measure(text + "…") > room:
            text = text[:-1]
        return text.rstrip() + "…"

    @property
    def rects(self) -> list[tuple[int, int, int, int]]:
        return [level.glass.rect for level in self.levels]

    def open(self, menu: Menu, x: int, y: int, right: bool = False) -> None:
        """왼쪽 위(`right`면 오른쪽 위) 모서리가 여기 오게 연다."""
        self.close()
        self._before, self._armed = win.foreground(), False
        level = self._add(menu, lambda width: x - width if right else x, y)
        level.front.focus_force()

    def prepare(self, menus: list[Menu]) -> None:
        """한가할 때 창과 그림자를 미리 만들어 둔다. 입력줄이 멈칫하지 않게 한 번에 하나씩 한다."""
        if len(self.levels) + len(self._spare) < 2:
            self._spare.append(Level(self))
        elif menus:
            level = self._take(menus[0])
            level.glass.place(0, 0, level.width, level.height)  # 아직 감춰져 있어 화면 밖에 놓인다
            level.glass._picture()
            self._spare.append(level)
            menus = menus[1:]
        else:
            return
        self.root.after(50, self.prepare, menus)

    def release(self) -> None:
        """끝낼 때 창을 모두 없앤다."""
        self.close()
        while self._spare:
            self._spare.pop().destroy()

    def _take(self, menu: Menu) -> Level:
        level = self._spare.pop() if self._spare else Level(self)
        level.fill(menu)
        return level

    def _add(self, menu: Menu, x: Callable[[int], int], y: int) -> Level:
        level = self._take(menu)
        left, top, width, height = self.area
        edge = self.px(EDGE)
        level.glass.place(min(max(x(level.width), left + edge), left + width - level.width - edge),
                          min(max(y, top + edge), top + height - level.height - edge), level.width, level.height)
        level.glass.show()
        self.levels.append(level)
        return level

    def _spread(self, level: Level, number: int) -> None:
        """이 줄의 옆 메뉴를 편다. 오른쪽에 자리가 없으면 왼쪽에 편다."""
        self._trim(self.levels.index(level) + 1)
        x0, y0, x1, _ = level.glass.rect
        end, gap = self.area[0] + self.area[2] - self.px(EDGE), self.px(GAP)
        y = y0 + level.tops[number] - round(level.canvas.canvasy(0))
        self._add(level.menu[number].menu, lambda width: x1 + gap if x1 + gap + width <= end else x0 - gap - width, y)

    def _trim(self, count: int) -> None:
        """앞의 `count`개만 남기고 닫는다."""
        self._wait()
        while len(self.levels) > count:
            self._spare.append(self.levels.pop())
            self._spare[-1].close()

    def _wait(self, act: Callable[[], None] | None = None) -> None:
        if self._later:
            self.root.after_cancel(self._later)
        self._later = self.root.after(WAIT, act) if act else ""

    def hover(self, level: Level, number: int) -> None:
        if level not in self.levels:
            return  # 방금 닫은 메뉴에 늦게 온 소식이다
        depth = self.levels.index(level)
        opened = next((n for n, item in enumerate(level.menu) if item.menu is self.levels[depth + 1].menu), -1) \
            if depth + 1 < len(self.levels) else -1
        if depth:  # 지나온 길을 밝혀 둔다
            above = self.levels[depth - 1]
            above.light(next(n for n, item in enumerate(above.menu) if item.menu is level.menu))
        if number < 0:  # 옆 메뉴로 가는 길일 수 있다
            level.light(opened)
            self._wait()
        elif number != level.lit or number != opened:
            changed = number != level.lit
            level.light(number)
            if number == opened:
                self._wait()
            elif changed:
                self._wait(lambda: self._settle(level, number))

    def _settle(self, level: Level, number: int) -> None:
        self._later = ""
        if level.menu[number].menu:
            self._spread(level, number)
        else:
            self._trim(self.levels.index(level) + 1)

    def pick(self, level: Level, number: int) -> None:
        if level not in self.levels:
            return
        item = level.menu[number]
        if item.menu:
            level.light(number)
            depth = self.levels.index(level) + 1
            if len(self.levels) <= depth or self.levels[depth].menu is not item.menu:
                self._spread(level, number)
            return
        self.close()
        item.command()

    def _enter(self, choose: bool) -> None:
        if not self.levels:
            return
        level = self.levels[-1]
        if level.lit >= 0 and (choose or level.menu[level.lit].menu):
            self.pick(level, level.lit)
            if self.levels and self.levels[-1] is not level:
                self.levels[-1].step(1)

    def watch(self) -> bool:
        """메뉴 밖을 누르면 닫는다. 닫았으면 참. 패널이 되풀이해 부른다."""
        if not self.levels:
            return False
        if not any(map(win.is_down, (win.VK_LBUTTON, win.VK_RBUTTON))):
            self._armed = True  # 메뉴를 연 단추를 이제 뗐다
        elif self._armed:
            x, y = win.cursor()
            if not any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in self.rects):
                self.close(back=False)  # 누른 창이 앞으로 나온다
                return True
        return False

    def close(self, back: bool = True) -> None:
        """`back`이면 메뉴를 열기 전에 쓰던 창으로 돌아간다. 돌아가지 않으면 친 글이 갈 곳을 잃는다."""
        if back and self.levels and win.foreground() in [level.glass.hwnd for level in self.levels]:
            win.focus(self._before)
        self._trim(0)
