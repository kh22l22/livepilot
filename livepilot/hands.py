"""마우스와 키보드를 움직이는 손, 그리고 사용자가 끼어드는지 살피는 감시자."""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable

from . import win

log = logging.getLogger(__name__)


SHOVE = 120  # 커서가 이만큼(배율 100%에서의 픽셀) 밀려나면 사용자가 마우스를 잡은 것으로 본다. 손이 스친 정도는 넘어간다
SLIP = 50  # 버튼을 누른 채로는 조금만 밀려도 엉뚱한 자국이 남으므로 이만큼(픽셀)에서 멈춘다
PEN_SPEED = 3000  # 펜으로 쓰거나 그릴 때 1초에 가는 거리(픽셀). 더 빠르면 앱이 점을 건너뛰어 곡선이 각진다


class Interrupted(Exception):
    """사용자가 마우스를 잡았거나 정지시켰다."""


NAMED_KEYS = {
    "return": 0x0D, "enter": 0x0D, "kp_enter": 0x0D, "tab": 0x09, "escape": 0x1B, "esc": 0x1B, "space": 0x20,
    "backspace": 0x08, "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23,
    "page_up": 0x21, "pageup": 0x21, "prior": 0x21, "page_down": 0x22, "pagedown": 0x22, "next": 0x22,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "ctrl": 0x11, "control": 0x11, "control_l": 0x11, "control_r": 0x11,
    "shift": 0x10, "shift_l": 0x10, "shift_r": 0x10, "alt": 0x12, "alt_l": 0x12, "alt_r": 0x12, "option": 0x12,
    "super": 0x5B, "super_l": 0x5B, "win": 0x5B, "windows": 0x5B, "cmd": 0x5B, "command": 0x5B, "meta": 0x5B,
    "caps_lock": 0x14, "print": 0x2C, "printscreen": 0x2C, "menu": 0x5D, "hangul": 0x15, "hanja": 0x19,
    "minus": 0xBD, "equal": 0xBB, "comma": 0xBC, "period": 0xBE, "slash": 0xBF, "semicolon": 0xBA,
    "apostrophe": 0xDE, "bracketleft": 0xDB, "bracketright": 0xDD, "backslash": 0xDC, "grave": 0xC0,
    **{f"f{n}": 0x6F + n for n in range(1, 25)},
}


def parse_keys(text: str) -> list[int]:
    """`ctrl+shift+t` 같은 조합을 누르는 순서대로 가상 키 코드로 바꾼다."""
    parts = text.split("+") if text != "+" else ["+"]
    if text.endswith("++"):
        parts = [*text[:-2].split("+"), "+"]
    codes: list[int] = []
    for part in (p.strip() for p in parts):
        if part.lower() in NAMED_KEYS:
            codes.append(NAMED_KEYS[part.lower()])
        elif len(part) == 1 and (scan := win.user32.VkKeyScanW(part)) != -1:
            if scan >> 8 & 1 and 0x10 not in codes and not part.isalpha():
                codes.append(0x10)  # '?'처럼 Shift가 필요한 기호
            codes.append(scan & 0xFF)
        else:
            raise ValueError(f"Unknown key: {part!r}")
    return codes


class Hands:
    def __init__(self, glide: float = 0.03):
        self.glide = glide  # 커서가 목표까지 가는 시간(초). 0이면 순간 이동
        self.stop = threading.Event()  # 켜지면 진행 중인 동작을 바로 멈춘다
        self.expected = win.cursor()  # 에이전트가 마지막으로 둔 커서 위치
        self.acting_until = 0.0  # 이 시각까지의 버튼 입력은 에이전트 것으로 본다
        self.keys_until = 0.0  # 이 시각까지의 키 입력은 에이전트 것으로 본다
        self.moving = False
        self._shove = SHOVE * win.scale()
        self._held: list[tuple[str, int]] = []
        self.veiled: Callable[[int], bool] = lambda hwnd: False  # 사용자가 모델에게 가린 창인가

    def check(self) -> None:
        if self.stop.is_set():
            raise Interrupted

    def pause(self, seconds: float) -> None:
        if self.stop.wait(seconds):
            raise Interrupted

    def rest(self, seconds: float) -> None:
        """획과 획 사이에서 쉰다. 그동안 사용자가 마우스를 잡으면 멈춘다."""
        self.pause(seconds)
        self._still_mine()

    def _mark(self, seconds: float = 0.12, keys: bool = False) -> None:
        until = time.perf_counter() + seconds
        self.acting_until = max(self.acting_until, until)
        if keys:  # 글을 치거나 그리는 내내 사용자의 Esc를 무시하지 않도록 따로 센다
            self.keys_until = max(self.keys_until, until)

    # ------------------------------------------------------------ 마우스

    def move(self, x: int, y: int) -> None:
        self.check()
        x0, y0 = win.cursor()
        if win.monitor_at(x0, y0) != win.monitor_at(x, y):
            return self.jump(x, y)  # 모니터 사이에는 커서가 갈 수 없는 틈이 있어, 거기서 막히면 사용자가 잡은 줄 안다
        glide = self.glide if math.hypot(x - x0, y - y0) > 4 else 0
        started, t = time.perf_counter(), 0.0
        self.moving = True
        try:
            while t < 1:
                t = min(1.0, (time.perf_counter() - started) / glide) if glide else 1.0
                eased = t * t * (3 - 2 * t)
                self._put(round(x0 + (x - x0) * eased), round(y0 + (y - y0) * eased))
                if t < 1:
                    time.sleep(0.004)  # Event.wait는 16ms 단위로만 깨어나 두 배로 느려진다
                    self._still_mine()
            self.expected = win.cursor()
        finally:
            self.moving = False

    def _put(self, x: int, y: int) -> None:
        self.check()
        win.move_cursor(x, y)
        self.expected = x, y

    def jump(self, x: int, y: int) -> None:
        """커서를 곧바로 옮긴다. 움직이는 표적을 누를 때 쓴다."""
        self.moving = True
        try:
            self._put(x, y)
            time.sleep(0.003)
        finally:
            self.moving = False

    def tap(self) -> None:
        self.button("left", up=False)
        time.sleep(0.01)
        self.button("left", up=True)

    @property
    def slack(self) -> float:
        """커서가 이보다 멀리 밀려나면 사용자에게 넘긴다."""
        return SLIP if self.holding else self._shove

    def _still_mine(self) -> None:
        x, y = win.cursor()
        if math.hypot(x - self.expected[0], y - self.expected[1]) > self.slack:
            raise Interrupted  # 사용자가 동시에 마우스를 움직이고 있다

    def _back_to(self, spot: tuple[int, int] | None) -> None:
        """살짝 밀린 커서를 되돌린다. 멈추지 않고 넘어간 만큼 엉뚱한 곳을 누르면 안 된다."""
        if spot and win.cursor() != spot:
            self._still_mine()
            self._put(*spot)

    def draw(self, strokes: list, before: Callable[[int, int], None], after: Callable[[], None],
             speed: float = PEN_SPEED) -> None:
        """펜 획들을 잇달아 긋는다. 획은 (x, y)가 촘촘히 늘어선 배열이다.

        `before`는 펜을 댈 자리마다 먼저, `after`는 획을 하나 그을 때마다 부른다. 여기서 오류를 내면 멈춘다."""
        self.moving = True
        try:
            for stroke in strokes:
                points = [(round(x), round(y)) for x, y in stroke]
                before(*points[0])
                self._put(*points[0])
                time.sleep(0.006)
                self.button("left", up=False)
                due = time.perf_counter()
                for last, point in zip(points, points[1:]):
                    due += math.dist(last, point) / speed
                    if (early := due - time.perf_counter()) > 0.001:
                        time.sleep(early)
                        self._still_mine()
                    self._put(*point)
                time.sleep(0.006)
                self.button("left", up=True)
                after()
        finally:
            if self.holding:
                self.button("left", up=True)
            self.expected = win.cursor()
            self.moving = False

    def button(self, which: str, up: bool) -> None:
        down_flag, up_flag = {"left": (win.LDOWN, win.LUP), "right": (win.RDOWN, win.RUP),
                              "middle": (win.MDOWN, win.MUP)}[which]
        self._mark()
        win.mouse_event(up_flag if up else down_flag)
        entry = ("button", up_flag)
        if up:
            if entry in self._held:
                self._held.remove(entry)
        else:
            self._held.append(entry)

    def click(self, which: str = "left", count: int = 1, modifiers: str | None = None,
              at: tuple[int, int] | None = None) -> None:
        """`at`은 눌러야 할 자리. 없으면 커서가 있는 자리를 누른다."""
        self.check()
        with_keys = parse_keys(modifiers) if modifiers else []
        self._press(with_keys)
        try:
            for i in range(count):
                self._back_to(at)
                self.button(which, up=False)
                time.sleep(0.012)
                self.button(which, up=True)
                if i + 1 < count:
                    time.sleep(0.04)
        finally:
            self._release(with_keys)

    def drag(self, start: tuple[int, int], end: tuple[int, int], modifiers: str | None = None) -> None:
        self.move(*start)
        with_keys = parse_keys(modifiers) if modifiers else []
        self._press(with_keys)
        # 너무 빠른 드래그는 앱이 놓친다. 멀리 끌수록 오래 끈다.
        glide, self.glide = self.glide, min(max(math.dist(start, end) / 2500, 0.05), 0.25)
        try:
            self.button("left", up=False)
            self.pause(0.015)
            self.move(*end)
            self.pause(0.015)
            self._back_to(self.expected)
        finally:
            self.glide = glide
            self.button("left", up=True)
            self._release(with_keys)

    def scroll(self, direction: str, amount: int, modifiers: str | None = None) -> None:
        self.check()
        flag = win.WHEEL if direction in ("up", "down") else win.HWHEEL
        step = 120 if direction in ("up", "right") else -120
        with_keys = parse_keys(modifiers) if modifiers else []
        self._press(with_keys)
        try:
            for _ in range(amount):
                self.check()
                win.mouse_event(flag, data=step)
                time.sleep(0.008)
        finally:
            self._release(with_keys)

    # ------------------------------------------------------------ 키보드

    def _press(self, codes: list[int]) -> None:
        for vk in codes:
            self._mark(keys=True)
            win.key_event(vk, up=False)
            self._held.append(("key", vk))

    def _release(self, codes: list[int]) -> None:
        for vk in reversed(codes):
            self._mark(keys=True)
            win.key_event(vk, up=True)
            if ("key", vk) in self._held:
                self._held.remove(("key", vk))

    def key(self, combo: str, repeat: int = 1, hold: float = 0.0) -> None:
        codes = parse_keys(combo)
        for _ in range(repeat):
            self.check()
            self._press(codes)
            try:
                if hold:
                    end = time.perf_counter() + hold
                    while (left := end - time.perf_counter()) > 0:
                        self._mark(0.3, keys=True)
                        self.pause(min(left, 0.1))
                else:
                    time.sleep(0.008)
            finally:
                self._release(codes)

    def type(self, text: str) -> None:
        text, home = text.replace("\r\n", "\n"), win.foreground()
        for done, char in enumerate(text):
            self.check()
            if done % 8 == 0 and (now := win.foreground()) != home:
                if win.app_of(now) not in win.OVERLAYS:  # 시작 메뉴에서 검색 창으로 넘어가는 것은 괜찮다
                    title = "" if self.veiled(now) else f" ('{win.window_title(now)}')"
                    raise ValueError(f"Stopped after {done} of {len(text)} characters: another window{title} took the "
                                     "keyboard. Click the right field again.")
                home = now
            if char == "\n":
                self.key("Return")
            elif char == "\t":
                self.key("Tab")
            else:
                self._mark()
                win.unicode_char(char)
            time.sleep(0.002)

    @property
    def holding(self) -> bool:
        """에이전트가 마우스 버튼을 누르고 있는 중인가."""
        return any(kind == "button" for kind, _ in self._held)

    def release_all(self) -> None:
        """멈출 때 눌린 채로 남은 버튼과 키를 모두 뗀다."""
        held, self._held = self._held[::-1], []
        for kind, code in held:
            try:
                win.mouse_event(code) if kind == "button" else win.key_event(code, up=True)
            except OSError as error:  # 화면이 잠기는 등으로 Windows가 입력을 막았다. 그래도 일은 끝낼 수 있어야 한다
                log.warning("누르고 있던 것을 떼지 못했습니다: %s", error)


HOTKEYS = (("Ctrl+Alt+P", 0x50), ("Ctrl+Alt+J", 0x4A), ("Ctrl+Alt+F9", 0x78))  # 다른 앱이 쓰지 않는 첫 번째를 쓴다


class UserWatch:
    """사용자의 물리적 입력을 살핀다. 키보드는 누군가 만졌다는 것만 알고 어떤 키인지는 읽지 않는다.
    다만 정지에 쓰는 Esc와 등록해 둔 단축키는 따로 살핀다.

    에이전트가 아직 손대지 않은 동안(`gentle`)에는 넘겨받을 것도 없으므로 마우스나 키보드를 써도 멈추지 않는다.
    방금 보내기 버튼을 누른 손이 움직이는 것은 자연스러운 일이다."""

    def __init__(self, hands: Hands, on_takeover: Callable[[str], None], on_look: Callable[[], None],
                 on_stop: Callable[[], None], on_hotkey: Callable[[], None]):
        self.hands = hands
        self.on_takeover, self.on_look, self.on_stop, self.on_hotkey = on_takeover, on_look, on_stop, on_hotkey
        self.armed = threading.Event()  # 에이전트가 움직이는 동안만 켠다
        self.gentle = True
        self._touched_at = 0.0  # 사용자가 마지막으로 마우스나 키보드를 건드린 때
        self._clicked = False
        self.hotkey = ""  # 등록된 단축키 이름
        # 직접 해 보도록 가르치는 동안 쓴다
        self.presses: deque[tuple[float, tuple[int, int], str]] = deque(maxlen=32)  # 사용자가 누른 때, 자리, 버튼
        self.pressing = False
        self.keyed_at = 0.0  # 우리 패널이 아닌 곳에 키를 친 때
        self._ready, self._stop = threading.Event(), threading.Event()
        self._thread = threading.Thread(target=self._loop, name="user-watch", daemon=True)

    def start(self) -> None:
        self._thread.start()
        self._ready.wait(2)

    def close(self) -> None:
        self._stop.set()

    def arm(self) -> None:
        """감시를 시작한다."""
        self.hands.expected = win.cursor()
        self.gentle, self._clicked = True, False
        self.armed.set()

    def take_hold(self, limit: float = 3.0) -> None:
        """에이전트가 처음 손대기 직전에 부른다. 사용자의 손이 아직 움직이고 있으면 멎기를 잠깐 기다린다."""
        if not self.gentle:
            return
        end = time.perf_counter() + limit
        while time.perf_counter() - self._touched_at < 0.25 and time.perf_counter() < end:
            self.hands.pause(0.02)
        self.hands.expected = win.cursor()
        self.gentle = False

    def _loop(self) -> None:
        escape_was, last_escape = False, -1.0
        pressed_was, at_was, nudged_at = False, win.cursor(), 0.0
        typed_at, escape_at, typed_off_at = 0.0, -1.0, -9.0  # 키보드를 만진 때, Esc가 눌려 있던 때, 키보드 때문에 멈춘 때
        self.hotkey = next((name for name, vk in HOTKEYS if win.register_hotkey(0x0001 | 0x0002, vk)), "")
        keyboard = win.Keyboard()
        self._ready.set()
        while not self._stop.wait(0.008):
            now = time.perf_counter()
            ours, our_keys = now < self.hands.acting_until, now < self.hands.keys_until

            escape = win.is_down(win.VK_ESCAPE)
            if escape and not escape_was and not our_keys:
                if now - last_escape < 0.5:
                    self.on_stop()
                    last_escape = -1.0
                else:
                    last_escape = now
            escape_was = escape
            escape_at = now if escape else escape_at

            # 단축키의 첫 키를 누를 때 이미 멈췄으면, 마저 눌렀다고 다시 시작하지 않는다
            if win.hotkey_pressed() and not our_keys and now - typed_off_at > 1.5:
                self.on_hotkey()

            typed = keyboard.touched()
            if typed and win.window_pid(win.foreground()) != win.OWN_PID:
                self.keyed_at = now

            gentle, expected, actual = self.gentle, self.hands.expected, win.cursor()
            taps = [name for name, vk in (("left", win.VK_LBUTTON), ("right", win.VK_RBUTTON)) if win.tapped(vk)]
            pressed = self.pressing = win.is_down(win.VK_LBUTTON) or win.is_down(win.VK_RBUTTON)
            stirred, new_press = actual != at_was, pressed and not pressed_was
            if taps and not (pressed_was or ours or self.hands.holding):
                self.presses.append((now, actual, taps[0]))
            pressed_was, at_was = pressed, actual
            if not self.armed.is_set() or gentle:
                typed_at = 0.0
            elif typed and not typed_at:
                typed_at = now
            elif typed_at and now - typed_at > 0.03:  # Esc인지 알 수 있을 만큼만 기다렸다가 정한다
                user_typed = abs(typed_at - escape_at) > 0.15 and win.window_pid(win.foreground()) != win.OWN_PID
                typed_at = 0.0
                if user_typed:  # Esc와 우리 패널에 쓰는 글은 넘겨받으려는 뜻이 아니다
                    typed_off_at = now
                    self.armed.clear()
                    self.on_takeover("keyboard")
                    continue
            if not self.armed.is_set() or self.hands.moving:
                nudged_at = now
                continue
            if gentle:
                if stirred or pressed or typed:
                    self._touched_at = now
                if new_press:
                    self._clicked = True
                elif self._clicked and not pressed and now - self._touched_at > 0.1:
                    self._clicked = False
                    if win.window_pid(win.foreground()) != win.OWN_PID:
                        self.on_look()  # 모델이 보고 있는 화면이 낡았다
                nudged_at = now
                continue
            off = math.hypot(actual[0] - expected[0], actual[1] - expected[1])
            if stirred:
                nudged_at = now
            clicked = pressed and not (ours or self.hands.holding)
            if (off > self.hands.slack and not self.hands.moving and self.hands.expected == expected) or clicked:
                self.armed.clear()
                self.on_takeover("mouse")
            elif off and now - nudged_at > 1 and not self.hands.moving and self.hands.expected == expected:
                self.hands.expected = actual  # 살짝 밀리고 만 것이 쌓이지 않게 한다
        keyboard.close()
