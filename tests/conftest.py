from __future__ import annotations

import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parent.parent)]

import livepilot.api  # noqa: F401  처음 불러오는 데 몇 초씩 걸리므로, 시간을 재기 전에 불러 둔다
from livepilot import config, guard, kinds, scribes, voice, win, words  # noqa: E402
from livepilot.agent import Agent  # noqa: E402
from livepilot.screen import Frame, jpeg_block  # noqa: E402


def pytest_addoption(parser) -> None:
    parser.addoption("--control", action="store_true", help="진짜 마우스와 키보드를 움직이는 시험도 돌린다")


def pytest_configure(config) -> None:
    config.addinivalue_line("markers", "control: 진짜 마우스와 키보드를 움직이는 시험")


def pytest_collection_modifyitems(config, items) -> None:
    if not config.getoption("--control"):
        for item in items:
            if "control" in item.keywords:
                item.add_marker(pytest.mark.skip(reason="--control을 붙이면 실행합니다"))


@pytest.fixture(autouse=True)
def no_sound_model(monkeypatch):
    """소리를 구별하는 모델은 내려받은 PC에만 있다. 필요한 시험만 직접 넣어 쓴다."""
    monkeypatch.setattr(kinds, "judge", lambda: None)


@pytest.fixture(autouse=True)
def in_korean(monkeypatch):
    """시험은 Windows의 언어와 상관없이 한국어 화면으로 한다. 시험이 바꾼 언어도 되돌린다."""
    monkeypatch.setattr(words, "_now", "ko")
    monkeypatch.setattr(words, "_of_windows", lambda: "ko")
    monkeypatch.setattr(voice, "LANGUAGE", "ko")


@pytest.fixture(autouse=True)
def no_early_voice(monkeypatch):
    """시험하는 동안 큰 음성 인식 모델을 미리 올리지 않게 한다."""
    monkeypatch.setattr(scribes, "prepare", lambda settings: None)


class Quiet:
    """아무도 만지지 않는 가짜 키보드."""

    def touched(self) -> bool:
        return False

    def close(self) -> None:
        pass


@pytest.fixture(autouse=True)
def no_real_keyboard(monkeypatch, request):
    """시험이 도는 동안 사용자가 치는 진짜 키에 반응하지 않게 한다."""
    if "control" not in request.keywords:
        monkeypatch.setattr(win, "Keyboard", Quiet)
        monkeypatch.setattr(win, "deaf", lambda: False)  # 진짜 커서를 건드려 확인하는 함수다


class Desk:
    """진짜 입력 대신 무엇을 했는지만 적어 두는 가짜 책상."""

    def __init__(self) -> None:
        self.at, self.log = (0, 0), []
        self.typed = False  # 사용자가 방금 키보드를 만졌는가
        self.front = 0  # 앞에 있는 창의 프로세스
        self.held: set[int] = set()  # 사용자가 누르고 있는 버튼

    def press(self, x: int, y: int, button: int = win.VK_LBUTTON, seconds: float = 0.06) -> None:
        """사용자가 실제 좌표를 누른다."""
        self.at = (x, y)
        time.sleep(0.03)
        self.held.add(button)
        time.sleep(seconds)
        self.held.discard(button)
        time.sleep(0.03)

    def clicks(self) -> list[tuple[int, int]]:
        return [entry[1] for entry in self.log if entry[0] == "down"]


@pytest.fixture
def desk(monkeypatch) -> Desk:
    desk = Desk()

    def move(x, y):
        desk.at = (x, y)

    def mouse(flags, data=0, dx=0, dy=0):
        desk.log.append(({win.LDOWN: "down", win.LUP: "up", win.WHEEL: "wheel"}.get(flags, flags), desk.at, data))

    class Keyboard(Quiet):
        def touched(self):
            typed, desk.typed = desk.typed, False
            return typed

    monkeypatch.setattr(win, "Keyboard", Keyboard)
    monkeypatch.setattr(win, "move_cursor", move)
    monkeypatch.setattr(win, "cursor", lambda: desk.at)
    monkeypatch.setattr(win, "mouse_event", mouse)
    monkeypatch.setattr(win, "key_event", lambda vk, up: desk.log.append(("key up" if up else "key", vk)))
    monkeypatch.setattr(win, "unicode_char", lambda char: desk.log.append(("char", char)))
    monkeypatch.setattr(win, "is_down", lambda vk: vk in desk.held)
    monkeypatch.setattr(win, "tapped", lambda vk: vk in desk.held)
    monkeypatch.setattr(win, "monitor_at", lambda x, y: 1)
    monkeypatch.setattr(win, "window_at", lambda x, y: 1)
    monkeypatch.setattr(win, "foreground", lambda: 1)
    monkeypatch.setattr(win, "window_pid", lambda hwnd: desk.front)
    monkeypatch.setattr(win, "focus", lambda hwnd: True)
    monkeypatch.setattr(win, "windows", lambda: [])  # 시험이 사용자의 진짜 창을 들여다보지 않게 한다
    return desk


class StillScreen:
    """늘 같은 그림을 보여 주는 화면. 모델 좌표의 두 배가 실제 좌표다."""

    size, width, height, left, top = (1280, 720), 2560, 1440, 0, 0
    hidden = frozenset()

    def __init__(self) -> None:
        self.frame = Frame(1, 0.0, np.zeros((1440, 2560, 3), np.uint8))

    def rest(self, on):
        self.resting = on

    def changes(self, start, end):
        return 0

    def settle(self, since, **_):
        return self.frame

    def block(self, frame=None):
        return jpeg_block(np.zeros((72, 128, 3), np.uint8))

    def to_desktop(self, point):
        if not (0 <= point[0] < 1280 and 0 <= point[1] < 720):
            raise ValueError(f"{point} is outside the 1280x720 screenshot")
        return point[0] * 2, point[1] * 2


class Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, dict]] = []
        self._changed = threading.Condition()

    def __call__(self, kind: str, **data) -> None:
        with self._changed:
            self.items.append((kind, data))
            self._changed.notify_all()

    def of(self, kind: str) -> list[dict]:
        return [data for k, data in self.items if k == kind]

    def wait(self, kind: str, count: int = 1, timeout: float = 5.0, **match) -> dict:
        def found():
            hits = [d for d in self.of(kind) if all(d.get(k) == v for k, v in match.items())]
            return hits[count - 1] if len(hits) >= count else None

        with self._changed:
            assert self._changed.wait_for(found, timeout), f"{kind} {match}이(가) 오지 않았습니다: {self.items}"
            return found()


@pytest.fixture
def start(desk, monkeypatch, tmp_path):
    """가짜 서버에 붙은 에이전트를 만든다. `target`은 커서 아래 있다고 칠 요소."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    running = []

    def make(server, target: guard.Target = guard.Target(app="app.exe", title="앱"), account="api", **settings):
        events = Events()
        settings = {"tier": "opus", "glide": 0} | settings
        agent = Agent(config.Settings(account=account, base_url=server.url, **settings), StillScreen(), events)
        agent.body.inspector = type("Fixed", (), {"at": lambda self, x, y: target, "focused": lambda self: target,
                                                       "slider": lambda self, x, y: None})()
        running.append((agent, server))
        return agent.start(), events

    yield make
    for agent, server in running:
        agent.close()
        server.close()


def until(condition, timeout: float = 5.0) -> None:
    deadline = time.perf_counter() + timeout
    while not condition():
        assert time.perf_counter() < deadline, "시간 안에 끝나지 않았습니다"
        time.sleep(0.01)
