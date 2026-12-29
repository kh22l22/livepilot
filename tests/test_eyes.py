"""계속 지켜보는 눈. 가짜 서버가 그림의 색을 보고 답한다. 진짜 모델이 잘 보는지는 여기서 알 수 없다."""

from __future__ import annotations

import asyncio
import base64
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from conftest import StillScreen, until
from fake_claude import FakeClaude, say, use
from livepilot import guard, win
from livepilot.eyes import Eyes, Story, _View
from livepilot.screen import Frame, Screen

RED, BLUE, GREY = (0, 0, 255), (255, 0, 0), (128, 128, 128)


class Lamp(StillScreen):
    """색을 바꿀 수 있는 화면."""

    def __init__(self) -> None:
        super().__init__()
        self.show(GREY)

    def show(self, color) -> None:
        self.frame = Frame(1, time.perf_counter(), np.full((144, 256, 3), color, np.uint8))

    def crop(self, region, frame=None):
        return self.frame.image


def look(messages: list[dict]) -> list[dict]:
    """마지막 그림이 빨가면 A, 파라면 B."""
    data = next(part["source"]["data"] for part in reversed(messages[-1]["content"]) if part["type"] == "image")
    b, g, r = cv2.imdecode(np.frombuffer(base64.b64decode(data), np.uint8), cv2.IMREAD_COLOR)[-4, -4].astype(int)
    return [say("A" if r > b + 60 else "B" if b > r + 60 else "N")]


def brain(**args):
    """첫 요청에는 지켜보라고 시키고, 눈의 질문에는 색을 보고 답한다."""
    situations = [{"name": "red", "when": "the lamp is red", "then": {"action": "left_click", "coordinate": [10, 20]}},
                  {"name": "blue", "when": "the lamp is blue", "then": {"action": "key", "text": "b"}, "say": "파랑!"}]
    asked = []

    def answer(messages):
        first = str(messages[0]["content"])
        if "Choices:" in first:
            return look(messages)
        if len(messages) > 1:
            return [say("끝")]
        asked.append(1)
        return [use("follow", **({"situations": situations, "seconds": 3} | args))]

    return answer


@pytest.fixture
def lamp(start):
    def make(**args):
        server = FakeClaude(brain(**args), first_token=0.02)
        agent, events = start(server)
        screen = Lamp()
        agent.screen = agent.body.screen = screen
        return agent, events, server, screen

    return make


def quiz(server) -> list[dict]:
    return [request for request in server.requests if "Choices:" in str(request["messages"][0]["content"])]


def test_follow_acts_each_time_a_situation_begins(lamp, desk):
    agent, events, server, screen = lamp()
    agent.submit("신호등을 봐 줘")
    # 구독은 연결 셋이 지켜보기 전에 연습 질문을 하나씩 치른다. 그 답으로는 아무것도 하지 않는다
    until(lambda: len(quiz(server)) >= 1, 15)
    for color in (RED, BLUE, RED, GREY, RED):
        before = len(quiz(server))
        screen.show(color)
        until(lambda: len(quiz(server)) > before)
        time.sleep(0.35)
    result = events.wait("action", name="follow", timeout=10)
    assert not result["failed"] and "red 3, blue 1" in result["result"], result
    assert desk.clicks() == [(20, 40)] * 3 and desk.log.count(("key", ord("B"))) == 1
    assert [each["text"] for each in events.of("say")] == ["파랑!"]
    events.wait("done", timeout=10)


def test_opening_the_lanes_does_not_use_up_the_watching_time(lamp, desk, monkeypatch):
    """연결이 지켜볼 시간보다 오래 걸려도, 열고 나서 그만큼을 다 지켜본다."""
    from livepilot import eyes

    async def slow(self):
        await asyncio.sleep(1.5)

    monkeypatch.setattr(eyes.ApiLane, "open", slow)
    agent, events, server, screen = lamp(seconds=1)
    screen.show(RED)
    agent.submit("신호등을 봐 줘")
    result = events.wait("action", name="follow", timeout=15)
    assert not result["failed"] and "red 1" in result["result"], result
    assert "Watched 1." in result["result"]


def test_a_stop_is_heard_while_the_lanes_open(lamp, monkeypatch):
    from livepilot import eyes

    opened, dropped = threading.Event(), threading.Event()

    async def slow(self):
        opened.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            dropped.set()
            raise

    monkeypatch.setattr(eyes.ApiLane, "open", slow)
    agent, events, server, screen = lamp()
    agent.submit("신호등을 봐 줘")
    assert opened.wait(15)
    agent.stop()
    assert dropped.wait(3)
    events.wait("state", state="idle", timeout=5)


def test_follow_sends_nothing_while_the_picture_stays_the_same(lamp):
    agent, events, server, screen = lamp(seconds=1.5)
    agent.submit("봐 줘")
    events.wait("action", name="follow", timeout=10)
    assert 2 <= len(quiz(server)) <= 6


def test_follow_ends_at_the_stop_situation(lamp):
    agent, events, server, screen = lamp(situations=[{"name": "red", "when": "red", "stop": True}], seconds=60)
    agent.submit("빨개지면 알려 줘")
    until(lambda: quiz(server))
    screen.show(RED)
    assert "red 1" in events.wait("action", name="follow", timeout=5)["result"]


def test_user_can_stop_the_watching(lamp, desk):
    agent, events, server, screen = lamp(seconds=600)
    agent.submit("봐 줘")
    until(lambda: quiz(server))
    asked = time.perf_counter()
    agent.stop()
    events.wait("state", state="idle", timeout=3)
    assert time.perf_counter() - asked < 1.5
    screen.show(RED)
    time.sleep(0.3)
    assert not desk.clicks()


def test_follow_never_fires_a_risky_click(start, desk):
    server = FakeClaude(brain(seconds=2), first_token=0.02)
    agent, events = start(server, target=guard.Target(name="보내기", kind=50000, app="app.exe", title="메일"))
    agent.screen = agent.body.screen = Lamp()
    agent.submit("봐 줘")
    result = events.wait("action", name="follow", timeout=5)
    assert result["failed"] and "Not fired" in result["result"] and not desk.clicks()


def test_answers_that_arrive_late_are_ignored():
    story = Story(2, confirm=1)
    assert story.read(0.5, "A", 0) is None and story.read(1.0, "A", 1) == 0
    assert story.read(3.0, "B") == 1
    assert story.read(2.0, "A") is None  # 2초의 그림에 대한 답이 늦게 왔다
    assert story.read(4.0, "음") is None and story.read(5.0, "") is None and story.read(6.0, "Z") is None
    assert story.read(7.0, "N") == -1
    assert [number for _, number in story.events] == [0, 1, -1]


def test_confirm_waits_for_a_second_opinion():
    story = Story(2, confirm=2)
    assert [story.read(t, "A", lane) for t, lane in ((0.5, 0), (1.0, 1), (2.0, 0))] == [None, None, 0]
    assert story.read(3.0, "B", 1) is None and story.unsure  # 한 번뿐인 답에는 움직이지 않는다
    assert story.read(4.0, "A", 0) is None and story.now == 0
    assert story.read(5.0, "B", 0) is None and story.read(6.0, "B", 1) == 1


def test_a_connection_that_keeps_repeating_a_wrong_answer_is_ignored():
    story = Story(2, confirm=1)
    seen = [story.read(t, answer, lane) for t, (lane, answer) in enumerate(
        [(0, "A"), (1, "B"), (2, "B"), (0, "A"), (1, "B"), (2, "B"), (0, "A"), (1, "B"), (2, "A"), (0, "A"), (1, "A")])]
    assert seen == [None, None, 1, None, None, None, None, None, 0, None, None]
    assert [number for _, number in story.events] == [1, 0]


def test_motion_is_not_judged_before_there_is_a_past():
    view = _View(Lamp(), [0, 0, 10, 10], motion=True)
    began = time.perf_counter()
    while view.shot(True) is None:
        view.remember()
        time.sleep(0.02)
    assert 0.55 < time.perf_counter() - began < 1


def test_motion_shows_four_moments():
    screen = Lamp()
    view = _View(screen, [0, 0, 10, 10], motion=True)
    for color in (RED, RED, BLUE, BLUE, BLUE, GREY, GREY):
        screen.show(color)
        view.remember()
        time.sleep(0.1)
    screen.show(RED)
    _, picture = view.shot(unsure=False)
    sheet = cv2.imdecode(np.frombuffer(base64.b64decode(picture["source"]["data"]), np.uint8), cv2.IMREAD_COLOR)
    assert sheet.shape == (288, 512, 3)
    assert sheet[-20, -20][2] > 200 and sheet[-20, -20][0] < 60  # 오른쪽 아래가 지금


def test_win_key_works_even_when_the_panel_is_in_front(desk, monkeypatch, start):
    monkeypatch.setattr(win, "window_pid", lambda hwnd: win.OWN_PID)
    monkeypatch.setattr(win, "focus", lambda hwnd: False)
    server = FakeClaude(lambda messages: [use("key", text="win")] if len(messages) == 1 else [say("끝")])
    agent, events = start(server)
    agent.submit("시작 메뉴 열어 줘")
    assert not events.wait("action", name="key")["failed"] and ("key", 0x5B) in desk.log


def test_start_menu_stays_visible_over_a_hidden_window(monkeypatch):
    """가린 창 앞에 뜬 시작 메뉴는 보여야 한다. 시작 메뉴는 창 목록에 나오지 않는다."""
    menu, app = 77, 78
    monkeypatch.setattr(win, "foreground", lambda: menu)
    monkeypatch.setattr(win, "app_of", lambda hwnd: {menu: "searchhost.exe", app: "secret.exe"}.get(hwnd, "other.exe"))
    monkeypatch.setattr(win, "window_title", lambda hwnd: "")
    monkeypatch.setattr(win, "window_pid", lambda hwnd: 1)

    class User:
        def __getattr__(self, name):
            return lambda *args: 0

        def EnumWindows(self, visit, _):
            visit(app, 0)

        def IsWindowVisible(self, hwnd):
            return 1

        def GetWindowRect(self, hwnd, rect):
            r = rect._obj
            r.left, r.top, r.right, r.bottom = (400, 300, 800, 700) if hwnd == menu else (0, 0, 1000, 800)

    monkeypatch.setattr(win, "user32", User())
    monkeypatch.setattr(win, "dwmapi", type("Dwm", (), {"DwmGetWindowAttribute": lambda self, *args: 1})())
    assert [each.app for each in win.windows()] == ["searchhost.exe", "secret.exe"]
    screen = Screen.__new__(Screen)
    screen.left = screen.top = 0
    screen.hidden, screen._cover = frozenset({"secret.exe"}), None
    seen = screen._covered(np.full((800, 1000, 3), 200, np.uint8))
    assert (seen[320:680, 420:780] == 200).all() and (seen[720:790, 420:780] == 0).all()


def test_an_error_on_one_connection_ends_the_watch():
    """하나가 오류로 끝났는데 나머지가 정한 시간까지 계속 돌면 안 된다."""
    agent = SimpleNamespace(hands=SimpleNamespace(check=lambda: None), spend=lambda cost: None)
    lanes = [SimpleNamespace(cost=0.0) for _ in range(3)]

    async def ask(index, lane, *shot):
        await asyncio.sleep(0.05)
        if index == 0:
            raise ConnectionError

    async def run():
        await Eyes(agent)._keep_asking(lanes, 30, asyncio.Event(), lambda: (0.0, {}), ask, lambda: None)

    with pytest.raises(ConnectionError):
        asyncio.run(asyncio.wait_for(run(), 3))
