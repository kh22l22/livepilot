"""조작 패널. 화면 위쪽에 떠 있는 알약 모양 입력줄과, 그 아래에 잠깐 나왔다 사라지는 답 카드로 되어 있다.

화면 캡처에서 빠지므로 모델은 보지 못한다. 에이전트가 누르려는 곳을 가리고 있으면 스스로 비켜 준다.
"""

from __future__ import annotations

import logging
import math
import queue
import re
import threading
import time
import tkinter as tk
import webbrowser
from collections.abc import Callable
from tkinter import filedialog, font

from . import config, glass, vault, video, win, words
from .agent import CONFIRM, Agent
from .body import describe
from .dialogs import Connections, Hearing, Wishes
from .menu import Menu, Popup
from .overlay import FONT, Overlay, Pointer
from .screen import Screen
from .voice import cuts_in
from .words import t

log = logging.getLogger(__name__)

BACK, FIELD, TEXT, MUTED = glass.FILL, "#2b2d32", "#f1f2f4", "#9a9fa8"
ACCENT, GOOD, WARN, BAD = "#5b9dff", "#3ecf8e", "#ffb454", "#ff6b6b"
ASK = "컴퓨터 제어"
GLOWS = {"running": "#4aa3ff", "paused": WARN, "asking": "#b58cff"}  # 하는 일에 따라 테두리에서 번지는 빛
MIC, STOP, PAUSE, PLAY, MORE, HIDE, FOLD = "\ue720", "\ue73b", "\ue769", "\ue768", "\ue712", "\ue8bb", "\ue70e"

HEIGHT, SMALL, IDLE, WIDE = 52, 52, 236, 440  # 입력줄의 높이, 접었을 때, 쉴 때, 쓸 때의 너비
CARD = 440  # 답 카드의 너비
BRIEF, FULL = 230, 400  # 답만 보일 때와 전체 기록을 펼쳤을 때 카드 글의 최대 높이
EDGE, GAP = 14, 8  # 화면 끝까지, 입력줄과 카드 사이의 틈
STAY = 20.0  # 답 카드가 떠 있는 시간(초)
GETTING_READY = "음성을 준비하는 중…"
STILL_TYPING = 1.5  # 마지막으로 키를 누른 뒤 이만큼(초)은 아직 글을 치는 중으로 본다
SLOTS = "left", "center", "right"
QUIET = "user", "action", "done"  # 답만 보일 때는 빼는 기록
ANSWERS = {"허용": "허용(해|해줘|해주세요|합니다)?|allow(it)?", "거부": "거부(해|해줘|합니다)?|안돼요?|하지마(세요)?|deny(it)?|no|don['’]?t",
           "계속": "계속(해|해줘|하세요)?|continue|goon", "그만": "그만(해|해줘|하세요)?|stop"}


def meant(text: str, options: list[str]) -> str:
    """물음에 말이나 글로 한 답이 어느 단추인가. 단추에 적힌 말 그대로거나 거의 같을 때만 답으로 본다. 아니면 빈 글."""
    said = re.sub(r"[\s.,!?~]", "", text).lower()
    return next((each for each in options if said in (each.replace(" ", "").lower(), t(each).replace(" ", "").lower())
                 or re.fullmatch(ANSWERS.get(each, "(?!)"), said)), "")


class Panel:
    def __init__(self, settings: config.Settings, hidden: bool = True):
        """`hidden`을 끄면 화면 캡처에 보인다. 모양을 살펴볼 때만 쓴다."""
        win.set_dpi_aware()
        self.settings = settings
        self.root = tk.Tk()
        self.root.withdraw()  # 꾸미는 동안에는 숨겨 둔다. glass.Glass가 자리를 잡은 뒤 보인다
        self.scale = self.root.winfo_fpixels("1i") / 96
        self.events: queue.Queue = queue.Queue()
        self.screen = Screen(settings.monitor)
        self.screen.hide(config.load_hidden())  # 첫 화면을 찍기 전에 정해야 새지 않는다
        self.screen.start()
        self.speaker = None
        self.agent = Agent(settings, self.screen, self._post, self.dodge)
        self.voice = None
        self.opening = False  # 마이크를 켜는 중인가
        self.last_window = 0
        self._in_front = False  # 바로 앞까지 패널이 맨 앞에 있었는가
        self.typed_at = 0.0  # 입력줄에서 마지막으로 키를 누른 때
        self.ordered = ""  # 방금 시켰고 아직 시작하지 않은 일
        self.asking, self.options = "", []
        self.writing = False  # 모델의 글이 이어지고 있는가
        self.state, self.doing = "idle", ""
        self.home = self.slot = "center"  # 사용자가 둔 자리와, 비켜 있느라 잠깐 옮긴 자리
        self.small = self.full = self.inside = False  # 접었는가, 전체 기록을 펼쳤는가, 마우스가 올라와 있는가
        self.until = 0.0  # 답 카드를 이때까지 보인다
        self.rects: list[tuple[int, int, int, int]] = []
        self.story: list[tuple[str, str]] = []  # 전체 기록: 글과 종류
        self.turn = 0  # 답만 보일 때 이 기록부터 보인다
        self.hint = self.cost = self.speed = ""
        self.local: list[str] = []  # 이 PC의 Ollama에 있는 모델
        self.given_up: threading.Event | None = None  # 진행 중인 ChatGPT 로그인을 그만두게 하는 신호
        self.dialog = None
        self._shut = float("-inf")  # 메뉴 밖을 눌러 메뉴를 닫은 때
        self._stale, self._looked, self._dragged = False, 0.0, None
        self._build(hidden)
        self.overlay = Overlay(self.root, self.screen)
        self.pointer = Pointer(self.root, self.scale, hidden)
        self.agent.start()
        self._show_state("idle")
        self._lay_out(at_once=True)
        self.bar.show()
        self._next_pump = self.root.after(10, self._pump)
        if not settings.base_url:
            self.check_account()
            self.find_local()

    def run(self) -> None:
        self.entry.focus_force()
        self._prepare_voice()
        self.root.after(1500, self._prepare_menu)
        self.root.mainloop()

    def close(self) -> None:
        if self.given_up:
            self.given_up.set()
        if self.voice:
            self.voice.close()
        if self.speaker:
            self.speaker.close()
        self.menu.release()
        self.root.after_cancel(self._next_pump)
        self.agent.close()
        self.screen.close()
        self.bar.release()
        self.card.release()
        self.root.destroy()

    # ------------------------------------------------------------ 모양

    def _px(self, n: float) -> int:
        return round(n * self.scale)

    def button(self, parent, text: str, command, color: str = FIELD) -> glass.Pill:
        return glass.Pill(parent, text, command, color, TEXT if color == FIELD else BACK, (FONT, 9), self.scale)

    def _icon(self, glyph: str, command: Callable) -> tk.Label:
        """그림 단추. 마우스를 올리면 입력줄의 안내 글이 단추의 뜻으로 바뀐다."""
        icon = tk.Label(self.root, text=glyph, bg=BACK, fg=TEXT, font=(self.icons, 12), padx=self._px(7), cursor="hand2")
        icon.hint = ""

        def press(_event) -> str | None:
            if self._dragged:
                return None  # 단추를 잡고 창을 끌어 옮긴 것이다
            command()
            return "break"  # 창에도 전해지면 `_release`가 방금 접은 창을 도로 펼친다

        icon.bind("<ButtonRelease-1>", press)
        icon.bind("<Enter>", lambda _event: (icon.configure(bg=FIELD), self._set_hint(icon.hint)))
        icon.bind("<Leave>", lambda _event: (icon.configure(bg=BACK), self._set_hint(t(GETTING_READY) if self.opening else "")))
        return icon

    def _build(self, hidden: bool) -> None:
        root, px = self.root, self._px
        root.title("LivePilot")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.icons = "Segoe Fluent Icons" if "Segoe Fluent Icons" in font.families(root) else "Segoe MDL2 Assets"
        logo = glass.logo(px(SMALL))
        self._picture = glass.photo(logo[glass.RIM:-glass.RIM, glass.RIM:-glass.RIM])  # 둘레는 유리판에 그린 같은 그림이 잇는다
        root.iconphoto(True, self._picture)
        glass.badge(root)
        self.bar = glass.Glass(root, root, HEIGHT // 2, self.scale, hidden)
        self.bar.art, self.bar.corner = logo, px(SMALL) * 116 / 512  # 접으면 로고가 된다
        win.add_style(self.bar.hwnd, glass.LISTED, glass.TOOL)  # 작업 표시줄에서도 부를 수 있게

        self.face = tk.Label(root, image=self._picture, bg=BACK, cursor="hand2", bd=0, padx=0, pady=0)  # 접었을 때의 얼굴
        self.entry = tk.Entry(root, bg=BACK, fg=TEXT, insertbackground=TEXT, relief="flat", bd=0, highlightthickness=0,
                              font=(FONT, 12), selectbackground=ACCENT)
        self.entry.bind("<Return>", self._submit)
        self.entry.bind("<KeyPress>", self._note_key)
        self.entry.bind("<KeyRelease>", self._mark_typing)
        self.ghost = tk.Label(root, text=t(ASK), bg=BACK, fg=MUTED, font=(FONT, 12), anchor="w", cursor="xterm")
        self.voice_button = self._icon(MIC, self._toggle_voice)
        self.stop_button = self._icon(STOP, self.agent.stop)
        self.pause_button = self._icon(PAUSE, self.agent.toggle)
        self.more_button = self._icon(MORE, self._show_more)
        self.hide_button = self._icon(HIDE, self.fold)
        root.bind("<ButtonPress-1>", self._press)  # 안에 있는 것을 눌러도 창으로 전해진다
        root.bind("<B1-Motion>", self._drag)
        root.bind("<ButtonRelease-1>", self._release)
        root.bind("<Button-3>", lambda _event: self._show_more())

        screen = self.screen
        self.menu = Popup(root, self.scale, (screen.left, screen.top, screen.width, screen.height), self.icons, hidden)
        front = tk.Toplevel(root)
        front.title("LivePilot 답")
        front.protocol("WM_DELETE_WINDOW", lambda: None)
        self.card = glass.Glass(root, front, 20, self.scale, hidden)
        inner = tk.Frame(front, bg=BACK, padx=px(14), pady=px(10))
        inner.pack(fill="both", expand=True)
        self.foot = tk.Frame(inner, bg=BACK)
        self.footer = tk.Label(self.foot, bg=BACK, fg=MUTED, font=(FONT, 8), anchor="w", cursor="hand2")
        self.footer.bind("<ButtonRelease-1>", lambda _event: self._show_models())
        self.footer.pack(side="left")
        self.usage = tk.Label(self.foot, bg=BACK, fg=ACCENT, font=(FONT, 8, "underline"), cursor="hand2")
        self.usage.bind("<ButtonRelease-1>", lambda _event: self._manage_usage())
        fold = tk.Label(self.foot, text=FOLD, bg=BACK, fg=MUTED, font=(self.icons, 10), cursor="hand2", padx=px(4))
        fold.bind("<ButtonRelease-1>", lambda _event: self.unfold_log(False))
        fold.pack(side="right")
        self.ask_box = tk.Frame(inner, bg=BACK)
        self.log = tk.Text(inner, bg=BACK, fg=TEXT, relief="flat", wrap="word", font=(FONT, 10), state="disabled", height=1,
                           width=1, spacing1=px(2), spacing3=px(2), highlightthickness=0, cursor="arrow", padx=0, pady=0)
        for tag, color in (("user", ACCENT), ("action", MUTED), ("bad", BAD), ("notice", WARN), ("good", GOOD), ("done", GOOD)):
            self.log.tag_configure(tag, foreground=color)
        self.log.bind("<ButtonRelease-1>", lambda _event: self.log.tag_ranges("sel") or self.unfold_log(True))
        self.log.pack(fill="both", expand=True)
        self._name_parts()
        self._show_account()
        self.card.place(0, 0, px(CARD), px(60))
        root.update()  # 카드의 너비가 정해진 뒤라야 글의 높이를 잴 수 있다
        if hidden and not self.bar.unseen:
            self._write(t("이 Windows에서는 패널을 캡처에서 숨길 수 없어 모델에게도 보입니다."), "notice")

    def _name_parts(self) -> None:
        """늘 떠 있는 단추의 뜻을 지금 언어로 적는다."""
        self.voice_button.hint = t("그만 듣기") if self.voice else t("말로 시키기")
        self.stop_button.hint = t("정지 (Esc 두 번)")
        hotkey = f" ({self.agent.watcher.hotkey})" if self.agent.watcher.hotkey else ""
        self.pause_button.hint = (t("이어서 하기") if self.state == "paused" else t("잠깐 멈추기")) + hotkey
        self.more_button.hint, self.hide_button.hint = t("메뉴").capitalize(), t("접기 (하던 일은 계속합니다)")
        self.usage.configure(text=t("사용량 관리"))

    def _lay_out(self, at_once: bool = False) -> None:
        """입력줄과 카드의 자리와 크기를 맞춘다. 너비는 조금씩 바꿔 미끄러지듯 커지게 한다."""
        # 듣는 동안에는 말할 때마다 커졌다 작아지지 않게 넓은 채로 둔다
        busy = self.state != "idle" or self.voice or self.inside or self.entry.get() or self.root.focus_get() is self.entry
        goal = self._px(SMALL if self.small else WIDE if busy else IDLE)
        width = goal if at_once or not self.bar.width else self.bar.width + round((goal - self.bar.width) * 0.4)
        width = goal if abs(goal - width) < 3 else width
        x, y = self._spot(width, self.slot)
        if self._dragged:
            x, y = self.bar.x, self.bar.y
        if (x, y, width) != (self.bar.x, self.bar.y, self.bar.width):
            self.bar.place(x, y, width, self._px(HEIGHT), broad=0 if width == goal else max(width, goal))
        if self.small and width == goal and not self.face.winfo_manager():
            self.face.pack(expand=True)  # 다 줄어든 뒤에 놓아야 긴 판 위에 네모난 그림이 떠 보이지 않는다
        if self.card.shown:
            self._place_card()
        self.rects = [glass_.rect for glass_ in (self.bar, self.card) if glass_.shown] + self.menu.rects

    def _spot(self, width: int, slot: str) -> tuple[int, int]:
        left, edge = self.screen.left, self._px(EDGE)
        x = {"left": left + edge, "center": left + (self.screen.width - width) // 2,
             "right": left + self.screen.width - width - edge}[slot]
        return x, self.screen.top + edge

    def _place_card(self) -> None:
        width = self._px(CARD)
        x = self._spot(width, self.slot)[0]
        if self._dragged:
            x = min(max(self.bar.x + (self.bar.width - width) // 2, self.screen.left), self.screen.left + self.screen.width - width)
        self.card.place(x, self.bar.y + self.bar.height + self._px(GAP), width, max(self.card.height, 1))

    def _fit_card(self) -> None:
        """글과 물음에 맞게 카드의 높이를 정한다."""
        self.card.front.update_idletasks()
        most = self._px(FULL if self.full else BRIEF)
        tall = self.log.count("1.0", "end", "update", "ypixels") if self.log.get("1.0", "end-1c") else 0
        height = min(tall[0] if isinstance(tall, tuple) else tall, most) + self._px(20) + 2 * glass.RIM
        for part in (self.ask_box, self.foot):
            if part.winfo_manager():
                height += part.winfo_reqheight() + self._px(6)
        self.card.height = height
        self._place_card()
        self.log.see("end")

    def _show_card(self, seconds: float = STAY) -> None:
        self.until = max(self.until, time.monotonic() + seconds)
        self._fit_card()
        self.card.show()

    def _hide_card(self) -> None:
        self.until = 0.0
        self.card.hide()

    def unfold_log(self, full: bool) -> None:
        """전체 기록을 펼치거나, 답만 보이게 접는다."""
        self.full = full
        if full:
            self.foot.pack(side="bottom", fill="x", pady=(self._px(6), 0), before=self.log)
        else:
            self.foot.pack_forget()
        self._rewrite()
        self._show_card() if full else self._hide_card()

    def _set_hint(self, hint: str) -> None:
        self.hint = hint
        self._show_ghost()

    def _show_ghost(self) -> None:
        """입력줄이 비어 있을 때의 안내 글: 단추의 뜻, 하고 있는 일, 아니면 이름."""
        states = {"idle": t(ASK), "running": self.doing or t("작업 중…"), "paused": t("멈춤 · 직접 조작하세요"), "asking": t("답을 기다리는 중")}
        self.ghost.configure(text=self.hint or states[self.state])
        if self.entry.get() or self.small:
            self.ghost.place_forget()
        else:
            self.ghost.place(in_=self.entry, x=0, rely=0.5, anchor="w", relwidth=1)

    def _show_icons(self) -> None:
        """지금 쓸 수 있는 단추만 놓는다. 오른쪽부터 붙인다."""
        for part in (self.entry, self.voice_button, self.stop_button, self.pause_button, self.more_button, self.hide_button):
            part.pack_forget()
        if not self.small:
            self.face.pack_forget()
            row = [self.voice_button] if self.state == "idle" else [self.stop_button]
            row += [self.pause_button] if self.state in ("running", "paused") else []
            row += [self.hide_button, self.more_button] if self.inside else []
            for number, icon in enumerate(row):
                icon.pack(side="right", fill="y", pady=self._px(8), padx=(0, 0 if number else self._px(12)))
            self.entry.pack(side="left", fill="both", expand=True, padx=(self._px(20), self._px(4)))
        self._show_ghost()

    def fold(self) -> None:
        """작은 단추로 접는다. 하던 일은 계속한다."""
        self.menu.close()
        self.small, self.inside = True, False
        self._hide_card()
        self._show_icons()

    def unfold(self) -> None:
        self.small = False
        self._show_icons()
        self.entry.focus_force()
        if self.ask_box.winfo_manager():
            self._show_card()

    # ------------------------------------------------------------ 옮기기

    def _press(self, event) -> None:
        self._start = event.x_root, event.y_root, self.bar.x, self.bar.y

    def _drag(self, event) -> None:
        if event.widget is self.entry:
            return  # 쓴 글을 끌어서 고르는 중이다
        x0, y0, left, top = self._start
        dx, dy = event.x_root - x0, event.y_root - y0
        if self._dragged or math.hypot(dx, dy) > self._px(6):
            self._dragged = True
            self.bar.place(left + dx, top + dy, self.bar.width, self.bar.height)

    def _release(self, _event) -> None:
        if not self._dragged:
            self.unfold() if self.small else self.entry.focus_force()
            return
        self._dragged = None
        middle = self.bar.x + self.bar.width / 2 - self.screen.left
        self.move(SLOTS[min(max(int(middle / self.screen.width * 3), 0), 2)])

    def move(self, slot: str) -> None:
        """위쪽 가운데나 양쪽 끝으로 옮긴다."""
        self.home = self.slot = slot
        self._lay_out(at_once=True)

    def dodge(self, x: int, y: int) -> None:
        """에이전트가 누르려는 곳을 패널이 가리고 있으면 다른 자리로 옮긴다. 에이전트 스레드에서 불린다."""
        margin = self._px(12)
        if any(x0 - margin <= x <= x1 + margin and y0 - margin <= y <= y1 + margin for x0, y0, x1, y1 in self.rects):
            moved = threading.Event()
            self._post("dodge", x=x, done=moved)
            moved.wait(0.5)
            time.sleep(0.03)  # 창 관리자가 옮길 틈

    def _on_dodge(self, x: int, done: threading.Event) -> None:
        self.menu.close(back=False)
        self.slot = "left" if x >= self.screen.left + self.screen.width // 2 else "right"
        self._lay_out(at_once=True)
        self.root.update_idletasks()
        done.set()

    # ------------------------------------------------------------ 사용자 입력

    def _submit(self, _event=None) -> None:
        text = self.entry.get().strip()
        if not text:
            return
        self.entry.delete(0, "end")
        self._mark_typing()
        self.send(text)

    def _note_key(self, event) -> None:
        """글을 치는 중인지 적어 둔다. 한글은 글자가 다 모이기 전에는 입력줄에 들어오지 않으므로 키로 안다."""
        leaving = event.keysym in ("Return", "Escape", "Tab") or event.keysym.startswith(("Alt", "Win", "Control", "App"))
        self.typed_at = 0.0 if leaving else time.monotonic()

    def _mark_typing(self, _event=None) -> None:
        self.agent.body.user_typing = bool(self.entry.get()) and not self.small or time.monotonic() - self.typed_at < STILL_TYPING
        self._show_ghost()

    def _keep_typing(self, hwnd: int) -> None:
        """글을 치는 중에 에이전트가 연 창이 앞으로 나오면 입력줄로 되돌아온다. 치던 글이 그 창으로 들어가면 안 된다."""
        if self.state == "running" and time.monotonic() - self.typed_at < STILL_TYPING:
            self.agent.body.window = hwnd  # 일은 새로 뜬 창에서 이어 간다
            win.focus(self.bar.hwnd)
            self.entry.focus_set()
        self.typed_at = 0.0

    def send(self, text: str, more: bool = False, spoken: bool = False) -> None:
        if self.asking == "question":
            self._write(text, "user")
            self.agent.answer(text)
            return
        if self.asking and (option := meant(text, self.options)):
            if spoken and option not in (CONFIRM[2], "그만"):  # 마이크는 영상 소리나 옆 사람의 말도 듣는다
                self._write(t("진행하려면 단추를 누르거나 입력해 주세요. 말로는 거부와 멈추기만 받습니다."), "notice")
            else:
                self._answer(option)
            return
        if spoken and self.state != "idle" and not cuts_in(text):
            self.agent.submit(text, more, gentle=True)
            return
        self.agent.body.window = self.last_window
        if win.window_pid(win.foreground()) == win.OWN_PID:
            win.focus(self.last_window)  # 입력이 패널이 아니라 원래 쓰던 창으로 가게 한다
        self.agent.submit(text, more)

    # ------------------------------------------------------------ 메뉴

    def _show_more(self) -> None:
        if time.monotonic() - self._shut < 0.4:
            return  # 열려 있던 메뉴를 닫으려고 누른 것이다
        self.menu.open(self._main_menu(), self.bar.x + self.bar.width, self.bar.y + self.bar.height + self._px(GAP), right=True)

    def _prepare_menu(self) -> None:
        menu = self._main_menu()
        self.menu.prepare([menu, *(item.menu for item in menu if item.menu)])

    def _main_menu(self) -> Menu:
        menu = Menu()
        menu.sub(t("모델"), self._models_menu(), "\ue950", self.agent.tier.label)
        menu.sub(t("음성 인식"), self._scribes_menu(), MIC, config.scribe_label(self.settings.scribe))
        speeds, glide = Menu(), self.settings.glide
        for label, each in config.SPEEDS.items():
            speeds.add(t(label), lambda g=each: self._set_speed(g), on=each == glide)
        menu.sub(t("움직이는 속도"), speeds, "\uec4a", next((t(label) for label, each in config.SPEEDS.items() if each == glide), ""))
        menu.sub(t("모델에게 가릴 프로그램"), self._apps_menu(), "\ued1a", t("{}개", len(self.screen.hidden)) if self.screen.hidden else "")
        languages = Menu()
        for code, label in words.LANGUAGES.items():
            languages.add(label or t("Windows와 같게"), lambda c=code: self._set_language(c), on=code == self.settings.language)
        menu.sub(t("언어 (Language)"), languages, "\ue774", words.LANGUAGES[words.now()])
        menu.line()
        menu.add(t("연결 설정…"), self._open_connections, "\ue71b")
        menu.add(t("내 지침…"), self._open_wishes, "\ue70f")
        menu.line()
        menu.add(t("영상 파일 분석하기…"), self._pick_video, "\ue8b2")
        menu.add(t("재생 중인 영상 설명 듣기…"), self._offer_live, "\ue7f6")
        menu.add(t("소리로 답하기 끄기") if self.speaker else t("소리로 답하기 켜기"), self._toggle_speaker, "\ue767")
        menu.add(t("화면에 남은 표시 지우기"), self.overlay.clear, "\ue75c")
        menu.add(t("기록 접기") if self.full else t("기록 펼치기"), lambda: self.unfold_log(not self.full), "\ue81c")
        menu.line()
        menu.add(t("LivePilot 끄기"), self.close, "\ue7e8", color=BAD)
        return menu

    def _show_models(self) -> None:
        self.menu.open(self._models_menu(), *win.cursor())

    def _models_menu(self) -> Menu:
        """회사마다 구독으로 쓸 모델과 API로 쓸 모델을 나누어 보여 준다."""
        menu, now = Menu(), self.agent.tier
        for provider in config.PROVIDERS.values():
            each = Menu()
            for account, label in provider.accounts.items():
                using = provider.name == "chatgpt" and self._on_chatgpt_plan() and account == "plan"
                each.title(t("ChatGPT 구독 사용 중") if using else label)
                tiers = config.offered(self.settings, provider.name, account)
                if provider.name == "open" and account == "plan":
                    tiers = [config.find(f"open:{name}") for name in self.local]
                for tier in tiers:
                    each.add(tier.label, lambda t=tier.name, a=account: self.choose(t, a),
                             on=(account, tier.name) == (self.agent.account, now.name))
                if not tiers:
                    each.add(t("모델 찾기…") if account == "plan" else t("서버 주소 넣기…"), self._open_connections)
                if using:
                    each.add(t("사용량 관리"), self._manage_usage)
            menu.sub(provider.label, each, note=now.label if now.provider == provider.name else "")
        return menu

    def _scribes_menu(self) -> Menu:
        """이 PC에서 받아쓰는 것과 소리를 밖으로 보내는 것을 나누어 보여 준다."""
        from . import scribes

        menu, now, inside = Menu(), config.find_scribe(self.settings.scribe), True
        menu.title(t("이 PC에서 (소리가 나가지 않음)"))
        for name in config.scribe_names():
            scribe, model = config.find_scribe(name)
            if inside and not scribe.here:
                inside = False
                menu.title(t("다른 곳에서 (소리가 그곳으로 나감)"))
            need = scribes.lacking(self.settings, name)
            label = scribe.models[model] if scribe.here else config.scribe_label(name)
            if scribe.name == "server":
                label = f"{label} {self.settings.scribe_model}".strip()
            menu.add(label, self._open_hearing if need else lambda n=name: self.choose_scribe(n), on=(scribe, model) == now,
                     note=t("{} 넣기…", need) if need else "")
        menu.line()
        menu.add(t("음성 인식 설정…"), self._open_hearing)
        return menu

    def _apps_menu(self) -> Menu:
        shown, menu = {}, Menu()
        for window in win.windows():
            if window.title and window.app not in win.OVERLAYS | {"explorer.exe", ""}:
                shown.setdefault(window.app, window.title)
        menu.title(t("고르면 모델의 화면에서 가려집니다"))
        for app in sorted(set(shown) | self.screen.hidden):
            menu.add(shown.get(app, t("지금 닫혀 있음")), lambda a=app: self._toggle_hidden(a), on=app in self.screen.hidden, note=app)
        return menu

    def _on_chatgpt_plan(self) -> bool:
        return self.agent.tier.provider == "chatgpt" and self.agent.account == "plan"

    def _manage_usage(self) -> None:
        from .wires import USAGE_PAGE

        webbrowser.open(USAGE_PAGE)

    def _set_speed(self, glide: float) -> None:
        self.settings.glide = self.agent.hands.glide = glide
        config.save(self.settings)

    def _set_language(self, language: str) -> None:
        """메뉴와 안내의 언어를 바로 바꾼다. 이미 적힌 기록과 열려 있는 설정 창은 그대로 둔다."""
        self.settings.language = language
        config.save(self.settings)
        words.use(language)
        self._name_parts()
        self._show_account()
        self._show_ghost()

    # ------------------------------------------------------------ 모델과 계정

    def choose(self, tier: str, account: str) -> None:
        """다음 작업부터 이 모델을 이 계정으로 쓴다. 다음에 열 때도 기억한다."""
        self.settings.tier, self.settings.account = tier, account
        config.save(self.settings)
        self.agent.set_model(tier, account)
        found = config.find(tier)
        provider = config.PROVIDERS[found.provider]
        paid = t(" 쓴 만큼 요금이 나갑니다.") if account == "api" and provider.name != "open" else ""
        self._write(t("다음 지시부터 {}({})로 처리합니다.{}", found.label, provider.accounts[account], paid), "notice")
        self.root.after(100, self._show_account)
        self.check_account(tier, account)

    def choose_scribe(self, name: str) -> None:
        """마이크로 한 말을 이 음성 인식기로 받아쓴다. 듣는 중이면 바로 바꾼다. 다음에 열 때도 기억한다."""
        from . import scribes, voice

        self.settings.scribe = name
        config.save(self.settings)
        voice.use(config.own_whisper(self.settings))
        scribe, _ = config.find_scribe(name)
        where = t("소리는 이 PC에서만 글로 바뀝니다.") if scribes.local(self.settings) else (
            t("마이크를 켜면 말한 소리가 {}로 나갑니다.", t("적어 둔 서버") if scribe.name == "server" else scribe.label))
        self._write(t("음성 인식: {}. {}", config.scribe_label(name), where), "notice")
        if self.voice:
            self._toggle_voice()
            self._toggle_voice()
        else:
            self._prepare_voice()

    def _show_account(self) -> None:
        tier, provider = self.agent.tier, config.PROVIDERS[self.agent.tier.provider]
        account = t("ChatGPT 구독 사용 중") if self._on_chatgpt_plan() else f"{provider.label} {provider.accounts[self.agent.account]}"
        self.footer.configure(text=" · ".join(filter(None, (tier.label, account, self.speed, self.cost))))
        self.usage.pack(side="left", padx=self._px(6)) if self._on_chatgpt_plan() else self.usage.pack_forget()

    def check_account(self, tier: str = "", account: str = "") -> None:
        """고른 모델을 바로 쓸 수 있는지 살펴, 로그인이나 키가 필요하면 지금 알린다."""
        found, account = config.find(tier or self.settings.tier), account or self.settings.account

        def check() -> None:
            if account == "api":
                if found.provider == "claude":  # 키 말고 다른 로그인 방법도 있다
                    from . import api

                    ready = api.known(self.settings.base_url)
                else:
                    ready = found.provider == "open" or vault.key(found.provider)
            elif found.provider == "chatgpt":
                from . import chatgpt

                ready = chatgpt.signed_in()
            else:
                ready = True  # Ollama는 쓸 때 켜도 된다
            if not ready:
                self._post("signin", provider=found.provider)

        threading.Thread(target=check, daemon=True).start()

    def find_local(self) -> None:
        def look() -> None:
            from . import wires

            try:
                self._post("local", names=wires.installed())
            except Exception:  # Ollama가 없거나 꺼져 있다
                self._post("local", names=None)

        threading.Thread(target=look, daemon=True).start()

    def _on_local(self, names: list[str] | None) -> None:
        self.local = names or []
        if dialog := self._connections():
            dialog.show_local(names)

    def _connections(self) -> Connections | None:
        """떠 있는 연결 설정 창."""
        return self.dialog if isinstance(self.dialog, Connections) and self.dialog.window.winfo_exists() else None

    def _on_account(self, provider: str, who: str) -> None:
        if dialog := self._connections():
            dialog.show_account(provider, who)

    def _on_served(self, names: list[str], trouble: str) -> None:
        if dialog := self._connections():
            dialog.show_served(names, trouble)

    def sign_in(self, fresh: bool = False) -> None:
        """브라우저에서 ChatGPT 로그인을 받는다. `fresh`면 전에 쓴 계정이 아니라 새 계정으로 로그인한다."""
        if self.given_up:
            self.given_up.set()
        given_up = self.given_up = threading.Event()

        def work() -> None:
            from . import chatgpt

            name, trouble = "", ""
            try:
                name = chatgpt.sign_in("" if fresh else chatgpt.last_account(), given_up=given_up)
            except Exception as error:
                trouble = str(error) if isinstance(error, chatgpt.SignInError) else t("로그인하지 못했습니다: {}", error)
            if not given_up.is_set():
                self._post("signed", name=name, trouble=trouble)

        self._on_asked()
        self._write(t("브라우저에서 로그인을 마쳐 주세요."), "notice")
        threading.Thread(target=work, daemon=True).start()

    def _on_signin(self, provider: str) -> None:
        if self.state == "running" and self.ordered and not self.entry.get():
            self.entry.insert(0, self.ordered)  # 연결한 뒤에 다시 쓰지 않고 바로 보낼 수 있게 한다
            self._show_ghost()
        if self.ask_box.winfo_manager():
            return
        label, account = config.PROVIDERS[provider].label, self.settings.account
        if provider == "chatgpt" and account == "plan":
            question = t("ChatGPT 구독으로 쓰려면 로그인하세요.")
            buttons = [("Continue with ChatGPT", self.sign_in, TEXT)]
        else:
            question, buttons = t("{}에 연결할 키나 주소를 넣어 주세요.", label), [(t("연결 설정"), self._open_connections, TEXT)]
        self._show_box(question, [*buttons, (t("나중에"), self._on_asked, FIELD)], "left")

    def _on_signed(self, name: str, trouble: str = "") -> None:
        self.given_up = None
        if dialog := self._connections():
            dialog.show_accounts()
        if not name:
            self._write(trouble or t("로그인이 끝나지 않았습니다."), "bad")
            return
        if self.settings.account == "plan" and config.find(self.settings.tier).provider == "chatgpt":
            self.agent.set_account("plan")
        else:
            self.choose(config.PROVIDERS["chatgpt"].start, "plan")
        self._write(t("{} 구독({})에 로그인했습니다. 할 일을 입력하세요.", "ChatGPT", name), "good")
        if not vault.get("told"):
            vault.put("told", True)
            self._show_box(t("ChatGPT 구독으로 사용합니다\nLivePilot의 요청은 ChatGPT 구독 한도에서 나갑니다. 쓴 양과 한도는 ChatGPT 설정에서 볼 수 있습니다."),
                           [(t("확인"), self._on_asked, TEXT), (t("사용량 관리"), self._manage_usage, FIELD)], "left")

    def _on_limit(self, url: str) -> None:
        self._show_box(t("ChatGPT에서 사용량과 한도를 확인할 수 있습니다."),
                       [(t("사용량 관리"), lambda: webbrowser.open(url), TEXT), (t("닫기"), self._on_asked, FIELD)], "left")

    def _open_connections(self) -> None:
        self.asking or self._on_asked()  # 로그인하라는 안내는 치우지만, 에이전트가 답을 기다리는 물음은 남겨 둔다
        self._open(Connections)

    def _open_hearing(self) -> None:
        self.asking or self._on_asked()
        self._open(Hearing)

    def _open_wishes(self) -> None:
        self._open(Wishes)

    def _open(self, kind) -> None:
        if self.dialog and self.dialog.window.winfo_exists():
            if type(self.dialog) is kind:  # 적던 것을 지우지 않는다
                self.dialog.window.lift()
                self.dialog.window.focus_force()
                return
            self.dialog.window.destroy()
        self.dialog = kind(self)

    # ------------------------------------------------------------ 소리, 영상, 가리기

    def _prepare_voice(self) -> None:
        """음성 인식 모델을 뒤에서 미리 올려 둔다. 마이크는 단추를 눌러야 켜진다."""
        def work() -> None:
            from . import scribes

            try:
                scribes.prepare(self.settings)
            except Exception:  # 마이크 단추를 누르면 다시 해 보고, 그때 까닭을 알린다
                log.exception("음성 인식을 미리 준비하지 못했습니다")

        threading.Thread(target=work, name="prepare voice", daemon=True).start()

    def _toggle_voice(self) -> None:
        if self.opening:
            return  # 두 번 켜면 마이크 하나는 끌 수 없게 된다
        if self.voice:
            self.voice.close()
            self._on_voice(None)
            return
        from . import scribes

        problem = scribes.missing(self.settings)
        if problem:
            self._write(problem, "notice")
            return
        self.opening = True
        self.voice_button.configure(fg=MUTED)
        self._set_hint(t(GETTING_READY))
        threading.Thread(target=self._open_voice, args=(self.settings.scribe,), daemon=True).start()

    def _open_voice(self, scribe: str) -> None:
        from . import scribes, voice

        try:
            write = scribes.pick(self.settings, lambda text: self._post("error", text=text))
            self._post("voice", ready=voice.Voice(self._post, write, echo=self._echo).start(), scribe=scribe)
        except Exception as error:
            self._post("voice", ready=None)
            self._post("error", text=t("음성 입력을 켜지 못했습니다: {}", error))

    def _on_silent(self, voice, text: str) -> None:
        """마이크가 빠지는 등으로 더 들을 수 없게 되었다."""
        if self.voice is voice:
            self._toggle_voice()
            self._on_error(text)

    def _on_voice(self, ready, scribe: str = "") -> None:
        self.opening = False
        if ready and scribe != self.settings.scribe:  # 준비하는 사이에 다른 음성 인식기를 골랐다
            ready.close()
            self._toggle_voice()
            return
        self.voice = ready
        self.agent.body.microphone = ready.share if ready else None
        self._name_parts()
        self.voice_button.configure(fg=ACCENT if ready else TEXT)
        self._set_hint("")
        if ready:
            self._write(t("듣고 있습니다({}). '멈춰'라고 말하면 바로 멈춥니다.", config.scribe_label(self.settings.scribe)), "notice")

    def _on_heard(self, text: str, stop: bool, more: bool = False) -> None:
        if stop:
            self.agent.stop()
        else:
            self.send(text, more, spoken=True)

    def _pick_video(self) -> None:
        kinds = " ".join(f"*{kind}" for kind in sorted(video.KINDS))
        path = filedialog.askopenfilename(parent=self.root, title=t("분석할 영상 고르기"),
                                          filetypes=[(t("영상"), kinds), (t("모든 파일"), "*.*")])
        if path:
            self.offer_video(path)

    def offer_video(self, path: str) -> None:
        """입력줄에 영상과 흔한 부탁을 써 둔다. 부탁은 골라 두어, 그대로 보내거나 바로 고쳐 쓸 수 있다."""
        self._offer(f'"{path.replace("/", chr(92))}" ', t("이 영상 내용을 시간 순서대로 정리해 줘"))

    def _offer_live(self) -> None:
        self._offer("", t("지금 화면에 재생되는 영상을 소리까지 들으면서 바로바로 설명해 줘"))

    def _offer(self, fixed: str, request: str) -> None:
        self.entry.delete(0, "end")
        self.entry.insert(0, fixed + request)
        self.entry.selection_range(len(fixed), "end")
        self.entry.icursor("end")
        self.entry.xview_moveto(1)
        self.entry.focus_force()
        self._mark_typing()

    def _toggle_hidden(self, app: str) -> None:
        hidden = set(self.screen.hidden ^ {app})
        config.save_hidden(hidden)
        self.screen.hide(hidden)
        self._write(f"{app}: " + (t("모델에게 보이지 않게 가렸습니다. 다음에 열어도 유지됩니다.") if app in hidden else
                                  t("이제 모델에게 보입니다.")), "notice")

    def _toggle_speaker(self) -> None:
        if self.speaker:
            self.speaker.close()
            self.speaker = None
            self._write(t("소리로 답하지 않습니다."), "notice")
            return
        from .speech import Speaker

        try:
            self.speaker = Speaker()
        except Exception as error:
            self._write(str(error), "bad")
            return
        self._write(t("이제 결과와 질문을 소리로도 알려 드립니다."), "notice")
        self.speaker.say(t("이제 소리로도 답하겠습니다."))

    def _echo(self) -> bool:
        return bool(self.speaker and self.speaker.speaking)

    def _speak(self, text: str, patient: bool = False) -> None:
        if self.speaker:
            self.speaker.say(text, patient)

    # ------------------------------------------------------------ 에이전트가 보낸 일

    def _post(self, kind: str, **data) -> None:
        self.events.put((kind, data))

    def _pump(self) -> None:
        try:
            self._beat()
        except Exception:  # 한 번 어긋났다고 멈추면 물음도 정지도 보이지 않게 된다
            log.exception("패널 오류")
        self._next_pump = self.root.after(10, self._pump)

    def _beat(self) -> None:
        if any(map(win.is_down, (win.VK_LBUTTON, win.VK_RBUTTON))):
            self.typed_at = 0.0  # 치던 것을 두고 다른 곳을 누르고 있다
        hwnd = win.foreground()
        ours = bool(hwnd) and win.window_pid(hwnd) == win.OWN_PID
        if hwnd and not ours:
            self.last_window = hwnd
            if self._in_front:
                self.menu.close(back=False)
                self._keep_typing(hwnd)
        self._in_front = ours or self._in_front and not hwnd  # 바뀌는 사이에는 앞 창이 없다
        try:
            while True:
                kind, data = self.events.get_nowait()
                try:
                    getattr(self, f"_on_{kind}")(**data)
                except Exception:
                    log.exception("패널에 보이지 못했습니다: %s", kind)
        except queue.Empty:
            pass
        now = time.monotonic()
        if self.menu.watch():
            self._shut = now
        self.pointer.follow(win.cursor() if self.state == "running" else None)
        if now - self._looked > 0.1:
            self._looked = now
            self._look_around(now)
        self._lay_out()

    def _look_around(self, now: float) -> None:
        """0.1초마다: 마우스가 올라왔는지, 카드를 고치거나 감출 때인지 보고, 테두리의 빛을 바꾼다."""
        x, y = win.cursor()
        over = [x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in self.rects] or [False]
        inside = bool(over[0] or self.menu.levels) and not self.small  # 메뉴를 고르는 동안 입력줄이 줄어들지 않게 한다
        if inside != self.inside:
            self.inside = inside
            self._show_icons()
        if self.agent.body.user_typing:
            self._mark_typing()
        if self._stale:
            self._stale = False
            if not self.small:
                self._show_card()
        if any(over[1:]) or self.ask_box.winfo_manager() or self.full:
            self.until = max(self.until, now + 2)
        elif self.card.shown and now > self.until:
            self._hide_card()
        if glow := GLOWS.get(self.state):  # 일하는 동안 숨 쉬듯 밝아졌다 어두워진다
            self.bar.shine(glow, 0.7 + 0.3 * math.sin(now * 2.6) if self.state == "running" else 0.7)
        else:
            self.bar.shine("", 0.0)

    def _on_state(self, state: str, why: str = "") -> None:
        self._show_state(state)
        if state == "idle":
            self._show_account()  # 일하는 동안 고른 모델은 이제부터 쓴다
        if why == "mouse":
            self._write(t("마우스를 움직이셔서 멈췄습니다. 이어서 하려면 ▶를 누르세요."), "notice")
        elif why == "keyboard":
            self._write(t("키보드를 치셔서 멈췄습니다. 방금 누르신 글자가 작업 중인 창에 들어갔을 수 있습니다. 이어서 하려면 ▶를 누르세요."), "notice")

    def _show_state(self, state: str) -> None:
        self.state, self.doing = state, self.doing if state != "idle" else ""
        paused = state == "paused"
        self.pause_button.configure(text=PLAY if paused else PAUSE, fg=GOOD if paused else TEXT)
        self._name_parts()
        if state == "idle":
            self.slot = self.home  # 비켜 있었으면 제자리로
        self._show_icons()

    def _on_user(self, text: str, gentle: bool = False) -> None:
        if gentle:  # 하던 일의 답을 지우지 않고 기록에만 남긴다
            self.writing = False
            self.story.append((text, "user"))
            self.full and self._put(text, "user", False)
            return
        if self.speaker:
            self.speaker.hush()  # 새 지시가 오면 하던 말을 멈춘다
        self.ordered = text
        self._write(text, "user")

    def _on_text(self, text: str) -> None:
        self._write(text, "", continued=self.writing)
        self.writing = True

    def _on_action(self, name: str, input: dict, failed: bool, result: str, ms: float) -> None:
        if name in ("ask_user", "screenshot"):
            return
        self.ordered = ""  # 이미 하기 시작한 일은 처음부터 다시 시키지 않게 한다
        self.doing = describe(name, input)
        self._show_ghost()
        self._write(self.doing + (t("  실패: {}", result) if failed else ""), "action")
        point = input.get("coordinate")
        if "click" in name and point and not failed:
            self.overlay.ripple(self.screen.to_desktop(point))

    def _on_annotate(self, marks: list[dict], seconds: float, layer: str = "mark") -> None:
        self.overlay.annotate(marks, seconds, layer)

    def _on_point(self, at: tuple[int, int]) -> None:
        self.overlay.ripple(at)

    def _on_labels(self, items: list) -> None:
        self.overlay.labels(items)

    def _on_board(self, lines: list, seconds: float = 0) -> None:
        self.overlay.board(lines, seconds)

    def _on_caption(self, text: str) -> None:
        self.overlay.caption(text)

    def _on_ask(self, ask: str, question: str, options: list[str]) -> None:
        self.asking, self.options = ask, options
        self._write(question, "notice")
        colors = {CONFIRM[0]: GOOD, "계속": GOOD, CONFIRM[2]: BAD, "그만": BAD}
        buttons = [(t(option), lambda o=option: self._answer(o), colors.get(option, FIELD)) for option in options]
        self._show_box("", buttons, "top" if ask == "question" else "left")
        self._speak(question) if self.speaker else self.root.bell()

    def _show_box(self, question: str, buttons: list[tuple], side: str) -> None:
        """카드 아래쪽에 물음과 단추를 놓는다. 답할 때까지 사라지지 않는다."""
        for child in self.ask_box.winfo_children():
            child.destroy()
        if question:
            tk.Label(self.ask_box, text=question, bg=BACK, fg=TEXT, font=(FONT, 10), justify="left", anchor="w",
                     wraplength=self._px(CARD - 40)).pack(fill="x", pady=(0, self._px(6)))
        for label, command, color in buttons:
            self.button(self.ask_box, label, command, color).pack(side=side, fill="x", padx=(0, self._px(6)), pady=self._px(2))
        self.ask_box.pack(side="bottom", fill="x", pady=(self._px(6), 0), before=self.log)
        self.small and self.unfold()
        self._show_card()

    def _answer(self, option: str) -> None:
        self._write(t(option), "user")
        self.agent.answer(option)

    def _on_asked(self) -> None:
        self.asking = ""
        if self.ask_box.winfo_manager():
            self.ask_box.pack_forget()
            self._stale = True

    def _on_done(self, text: str) -> None:
        self._write(t("완료"), "done")
        if self.small:
            self._show_card()  # 접어 두었어도 결과는 알린다
        self._speak(text)

    def _on_say(self, text: str, live: bool = False, urgent: bool = False) -> None:
        """`live`면 하던 말을 마친 뒤에 말하고, `urgent`면 물음에 대한 답이라 바로 말한다."""
        self._write(text, "good")
        self._speak(text, patient=live and not urgent)

    def _on_notice(self, text: str) -> None:
        self._write(text, "notice")

    def _on_error(self, text: str) -> None:
        self._write(text, "bad")
        self._show_card()
        self._speak(text)

    def _on_cost(self, spent: float | None, turns: int) -> None:
        self.cost = (t("약 ${:.3f} · ", spent) if spent is not None else "") + t("판단 {}번", turns)

    def _on_reaction(self, ms: float) -> None:
        self._write(t("지시 후 첫 동작까지 {:.2f}초", ms / 1000), "action")

    def _on_latency(self, first_action_ms: float | None, reply_ms: float, tokens: int) -> None:
        self.speed = t("반응 {:.2f}초", (first_action_ms or reply_ms) / 1000)
        self._show_account()

    def _on_summon(self) -> None:
        """단축키: 접혀 있거나 다른 앱을 쓰는 중이면 입력줄을 부르고, 이미 쓰고 있으면 접는다."""
        if not self.small and win.foreground() == self.bar.hwnd:
            self.fold()
            win.focus(self.last_window)
            return
        win.focus(self.bar.hwnd)
        self.unfold()

    def _write(self, text: str, tag: str, continued: bool = False) -> None:
        if continued:
            self.story[-1] = self.story[-1][0] + text, tag
        else:
            self.writing = False
            if tag == "user" or self.state == "idle" and not self.card.shown and not self._stale:
                self.turn = len(self.story) + (tag == "user")  # 새로 뜨는 카드에는 새 글만 보인다
                self.full or self._rewrite()
            self.story.append((text, tag))
        if self.full or tag not in QUIET:
            self._put(text, tag, continued)
            self._stale = True

    def _put(self, text: str, tag: str, continued: bool = False) -> None:
        self.log.configure(state="normal")
        start = "" if continued or self.log.index("end-1c") == "1.0" else "\n"
        self.log.insert("end-1c", start + text, tag)
        self.log.configure(state="disabled")

    def _rewrite(self) -> None:
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        for text, tag in self.story if self.full else self.story[self.turn:]:
            if self.full or tag not in QUIET:
                self._put(text, tag)
        self.log.configure(state="disabled")
