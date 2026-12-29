"""다른 에이전트가 이 PC를 조작하는 동안 뜨는 작은 창. 누가 무엇을 하는지 보여 주고, 물음과 정지를 받는다."""

from __future__ import annotations

import logging
import queue
import threading
import time
import tkinter as tk
from typing import TYPE_CHECKING

from . import config, glass, remote, win
from .agent import CONFIRM
from .body import describe
from .overlay import FONT, Overlay
from .screen import Screen
from .words import t

if TYPE_CHECKING:
    from .remote import Hub

log = logging.getLogger(__name__)

TEXT, MUTED, FIELD = "#f1f2f4", "#9a9fa8", "#2b2d32"
GOOD, BAD, BUSY, ASKING = "#3ecf8e", "#ff6b6b", "#4aa3ff", "#b58cff"
WIDE, EDGE, PAD = 420, 14, 12
LINGER = 5.0  # 다 하고 나서 이만큼(초) 더 보인다


class Strip:
    def __init__(self, settings: config.Settings, client: str, hub: Hub, screen: Screen | None = None, hidden: bool = True):
        self.client, self.hub = client, hub
        self.screen = screen or Screen(settings.monitor)
        self.screen.hide(config.load_hidden())  # 첫 화면을 찍기 전에 정해야 새지 않는다
        try:
            screen or self.screen.start()
        except Exception:
            self.screen.close()
            raise
        self.events: queue.Queue = queue.Queue()
        self.root = tk.Tk()
        self.root.withdraw()  # 꾸미는 동안에는 숨겨 둔다. glass.Glass가 자리를 잡은 뒤 보인다
        self.root.title("LivePilot MCP")
        self.scale = self.root.winfo_fpixels("1i") / 96
        self.slot, self.state, self.until, self.rect = "center", "idle", 0.0, (0, 0, 0, 0)
        self._build()
        self.bar = glass.Glass(self.root, self.root, 20, self.scale, hidden)
        win.add_style(self.bar.hwnd, glass.IDLE)  # 단추를 눌러도 일하던 창이 앞에 남는다
        self.overlay = Overlay(self.root, self.screen)
        self.agent = remote.Remote(settings, self.screen, self._post, self.dodge, client).start()
        self._on_state("idle")
        self._next = self.root.after(15, self._beat)

    def run(self) -> None:
        self.root.mainloop()

    def close(self) -> None:
        self.root.after_cancel(self._next)
        self.agent.close()
        self.screen.close()
        self.bar.release()
        self.root.destroy()

    # ------------------------------------------------------------ 모양

    def _px(self, n: float) -> int:
        return round(n * self.scale)

    def _build(self) -> None:
        self.body = tk.Frame(self.root, bg=glass.FILL)
        self.body.pack(fill="x", padx=self._px(PAD), pady=self._px(8))
        top = tk.Frame(self.body, bg=glass.FILL)
        top.pack(fill="x")
        self._pill(top, t("정지"), lambda: self.agent.stop(), FIELD).pack(side="right")
        self.head = tk.Label(top, bg=glass.FILL, fg=TEXT, font=(FONT, 10, "bold"), anchor="w")
        self.head.pack(fill="x")
        self.line = tk.Label(top, bg=glass.FILL, fg=MUTED, font=(FONT, 9), anchor="w")
        self.line.pack(fill="x")
        self.box = tk.Frame(self.body, bg=glass.FILL)

    def _pill(self, parent, text: str, command, color: str) -> glass.Pill:
        return glass.Pill(parent, text, command, color, TEXT if color == FIELD else glass.FILL, (FONT, 9), self.scale)

    def _lay_out(self) -> None:
        self.root.update_idletasks()
        width, height = self._px(WIDE), self.body.winfo_reqheight() + self._px(16) + 2 * glass.RIM
        edge = self._px(EDGE)
        x = {"left": edge, "center": (self.screen.width - width) // 2, "right": self.screen.width - width - edge}[self.slot]
        self.bar.place(self.screen.left + x, self.screen.top + edge, width, height)
        self.rect = self.bar.rect if self.bar.shown else (0, 0, 0, 0)

    def dodge(self, x: int, y: int) -> None:
        """누르려는 곳을 가리고 있으면 비킨다. 에이전트 스레드에서 불린다."""
        margin, (x0, y0, x1, y1) = self._px(12), self.rect
        if x1 > x0 and x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin:
            moved = threading.Event()
            self._post("dodge", x=x, done=moved)
            moved.wait(0.5)
            time.sleep(0.03)  # 창 관리자가 옮길 틈

    # ------------------------------------------------------------ 에이전트가 보낸 일

    def _post(self, kind: str, **data) -> None:
        self.events.put((kind, data))

    def _beat(self) -> None:
        while not self.events.empty():
            kind, data = self.events.get()
            if act := getattr(self, f"_on_{kind}", None):
                try:
                    act(**data)
                except Exception:  # 하나가 어긋났다고 멈추면 물음도 정지도 보이지 않는다
                    log.exception("보이지 못했습니다: %s", kind)
        if self.state == "idle":
            if self.bar.shown and time.monotonic() > self.until:
                self.bar.hide()
                self.rect = 0, 0, 0, 0
            quiet = time.monotonic() - self.agent.used_at > remote.IDLE
            if (quiet or self.hub.ending) and self.hub.retire():
                self.close()
                return
        elif self.hub.ending:
            self.agent.stop()
        self._next = self.root.after(15, self._beat)

    def _on_dodge(self, x: int, done: threading.Event) -> None:
        self.slot = "left" if x >= self.screen.left + self.screen.width // 2 else "right"
        self._lay_out()
        self.root.update_idletasks()
        done.set()

    def _on_state(self, state: str) -> None:
        self.state = state
        halted = self.agent.halted if hasattr(self, "agent") else ""
        self.head.configure(text=t("{} · 멈춤", self.client) if halted else t("{} · 이 PC를 조작 중", self.client))
        hotkey = self.agent.watcher.hotkey
        if state == "idle":
            self.line.configure(text=t("다시 조작하려고 하면 먼저 묻습니다.") if halted else t("다음 동작을 기다리는 중"))
            self.until = time.monotonic() + LINGER
        else:
            self.line.configure(text=t("정지: Esc 두 번 · 일시정지/이어서: {}", hotkey) if hotkey else t("정지: Esc 두 번"))
        self.bar.shine(*({"running": (BUSY, 0.8), "asking": (ASKING, 0.8)}.get(state) or ("", 0.0)))
        if state != "idle" or halted:
            self.bar.show()
        self._lay_out()

    def _on_action(self, name: str, input: dict, failed: bool, result: str, ms: float) -> None:
        self.line.configure(text=describe(name, input) + (t("  실패: {}", " ".join(result.split())) if failed else ""))
        point = input.get("coordinate")
        if "click" in name and point and not failed:
            self.overlay.ripple(self.screen.to_desktop(point))

    def _on_ask(self, ask: str, question: str, options: list[str]) -> None:
        self._on_asked()
        tk.Label(self.box, text=question, bg=glass.FILL, fg=TEXT, font=(FONT, 10), justify="left", anchor="w",
                 wraplength=self._px(WIDE - 2 * PAD - 8)).pack(fill="x", pady=(0, self._px(6)))
        colors = {CONFIRM[0]: GOOD, "계속": GOOD, CONFIRM[2]: BAD, "그만": BAD}
        for option in options:
            self._pill(self.box, t(option), lambda o=option: self.agent.answer(o), colors.get(option, FIELD)).pack(
                side="left", padx=(0, self._px(6)))
        self.box.pack(fill="x", pady=(self._px(8), 0))
        self._lay_out()
        self.root.bell()

    def _on_asked(self) -> None:
        for child in self.box.winfo_children():
            child.destroy()
        self.box.pack_forget()
        self._lay_out()

    def _on_annotate(self, marks: list[dict], seconds: float, layer: str = "mark") -> None:
        self.overlay.annotate(marks, seconds, layer)

    def _on_point(self, at: tuple[int, int]) -> None:
        self.overlay.ripple(at)

    def _on_board(self, lines: list, seconds: float = 0) -> None:
        self.overlay.board(lines, seconds)
