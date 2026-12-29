"""진짜 화면, 마우스, 키보드로 하는 시험. 모델만 각본으로 대신한다.

    python -m pytest tests/test_control.py --control -s

약 30초 동안 마우스가 저절로 움직인다. 시험 창이 아닌 곳은 누르거나 입력하지 않도록 막아 두었다.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest

from conftest import Events, until
from fake_claude import FakeClaude, say, script, use
from livepilot import config, win
from livepilot.agent import CONFIRM, Agent
from livepilot.hands import parse_keys
from livepilot.screen import Screen

pytestmark = pytest.mark.control
HERE = Path(__file__).parent
KEYS = ("type", "key", "hold_key")


def read(path: Path) -> dict:
    for _ in range(50):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            time.sleep(0.02)
    raise AssertionError(f"{path}을(를) 읽지 못했습니다")


def fence(agent: Agent, title: str) -> None:
    """시험 창 밖은 건드리지 않는다."""
    judge = agent.body.judge

    def guarded(name, args):
        verdict = judge(name, args)
        if name in KEYS:
            assert win.window_title(win.foreground()).startswith(title), "시험 창이 앞에 있지 않습니다"
        elif args.get("coordinate"):
            at = agent.screen.to_desktop(args["coordinate"])
            assert win.window_title(win.window_at(*at)).startswith(title), "시험 창이 가려져 있습니다"
        return verdict

    agent.body.judge = guarded


@pytest.fixture
def real(monkeypatch, tmp_path):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    win.set_dpi_aware()


@pytest.fixture
def form(tmp_path):
    state = tmp_path / "form.json"
    process = subprocess.Popen(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                                str(HERE / "native_form.ps1"), "-State", str(state)])
    until(state.exists, 15)
    time.sleep(0.3)
    yield state
    process.kill()


def test_native_window(real, form):
    """한글 입력, 비밀번호 칸 차단, 위험한 버튼 확인, 사용자가 끼어들기, Esc 두 번."""
    screen = Screen().start()
    spot = {name: list(screen.from_desktop(*at)) for name, at in read(form)["at"].items()}
    server = FakeClaude(script(
        [use("left_click", coordinate=spot["message"]), use("type", text="안녕하세요, LivePilot입니다 😀")],
        [use("left_click", coordinate=spot["password"]), use("type", text="hunter2")],
        [use("left_click", coordinate=spot["plain"]), use("left_click", coordinate=spot["send"])],
        [use("left_click", coordinate=spot["send"])],
        [use("wait", duration=20)],
        [use("wait", duration=20)],
    ))
    events = Events()
    agent = Agent(config.Settings(account="api", base_url=server.url), screen, events)
    fence(agent, "LivePilot 시험 창")
    agent.start()
    try:
        agent.submit("시험")
        events.wait("ask", timeout=20)
        seen = read(form)
        assert seen["message"] == "안녕하세요, LivePilot입니다 😀"
        assert seen["password"] == ""
        assert (seen["previews"], seen["sent"]) == (1, 0)  # 평범한 버튼은 묻지 않고, 보내기는 묻는다
        agent.answer(CONFIRM[2])
        events.wait("ask", count=2, timeout=10)
        assert read(form)["sent"] == 0
        agent.answer(CONFIRM[0])
        until(lambda: read(form)["sent"] == 1, 5)

        until(lambda: len(server.requests) == 5, 5)
        time.sleep(0.8)
        x, y = win.cursor()
        started = time.perf_counter()
        win.user32.SetCursorPos(x + 60, y + 40)  # 사용자가 마우스를 움직인 셈
        events.wait("state", state="paused", timeout=2)
        print(f"\n마우스를 넘겨주기까지 {(time.perf_counter() - started) * 1000:.0f} ms")

        agent.resume()
        until(lambda: len(server.requests) == 6, 5)
        time.sleep(0.3)
        started = time.perf_counter()
        for _ in range(2):  # 에이전트를 거치지 않은 Esc라서 사용자가 누른 것으로 보인다
            win.key_event(win.VK_ESCAPE, up=False)
            time.sleep(0.05)
            win.key_event(win.VK_ESCAPE, up=True)
            time.sleep(0.08)
        events.wait("notice", text="멈췄습니다.", timeout=2)
        print(f"Esc 두 번으로 멈추기까지 {(time.perf_counter() - started) * 1000:.0f} ms (누르는 시간 포함)")
        assert not server.rejected
    finally:
        agent.close()
        screen.close()
        server.close()


@pytest.fixture
def recorder(tmp_path):
    state = tmp_path / "seen.json"
    process = subprocess.Popen([sys.executable, str(HERE / "recorder.py"), str(state)])
    until(state.exists, 15)
    time.sleep(0.3)
    yield state
    process.kill()


def test_every_kind_of_input(real, recorder):
    """드래그, 스크롤, 여러 번 누르기, 조합 키가 앱에 그대로 도착하는지 본다."""
    screen = Screen().start()
    ox, oy = read(recorder)["origin"]

    def at(x, y):
        return list(screen.from_desktop(ox + x, oy + y))

    server = FakeClaude(script(
        [use("left_click", coordinate=at(100, 100)), use("double_click", coordinate=at(200, 100)),
         use("right_click", coordinate=at(300, 100)), use("left_click", coordinate=at(400, 100), text="shift"),
         use("left_click_drag", start_coordinate=at(100, 300), coordinate=at(500, 400)),
         use("scroll", coordinate=at(300, 200), scroll_direction="down", scroll_amount=3),
         use("key", text="ctrl+k"), use("key", text="Left", repeat=3), use("hold_key", text="a", duration=0.4),
         use("mouse_move", coordinate=at(50, 50)), use("left_mouse_down"), use("mouse_move", coordinate=at(90, 90)),
         use("left_mouse_up"), use("cursor_position"), use("zoom", region=[0, 0, 200, 100])],
        [say("끝")]))
    events = Events()
    agent = Agent(config.Settings(account="api", base_url=server.url), screen, events)
    fence(agent, "LivePilot 입력 기록 창")
    agent.start()
    try:
        agent.submit("시험")
        events.wait("done", timeout=30)
        failed = [a for a in events.of("action") if a["failed"]]
        assert not failed, failed
        time.sleep(0.2)
        seen = read(recorder)["seen"]

        def near(kind: str, x: int, y: int, state: int = 0) -> bool:
            return any(k == kind and abs(p[0] - x) <= 2 and abs(p[1] - y) <= 2 and s == state
                       for k, p, s in seen if isinstance(p, list))

        assert near("down", 100, 100) and near("up", 100, 100)
        assert near("double", 200, 100) and near("right", 300, 100)
        assert near("down", 400, 100, state=1)  # Shift를 누른 채
        assert near("down", 100, 300) and near("up", 500, 400)
        assert near("down", 50, 50) and near("up", 90, 90)
        assert sum(p for k, p, _ in seen if k == "wheel") == -360
        keys = [(p, s) for k, p, s in seen if k == "key"]
        assert ("k", 4) in keys and keys.count(("Left", 0)) == 3 and ("a", 0) in keys
        pressed = {p for k, p, _ in seen if k == "key"}
        released = {p for k, p, _ in seen if k == "key up"}
        assert pressed <= released  # 눌린 채 남은 키가 없다
        last = server.conversations[1][-1]["content"]
        assert json.loads(last[-2]["content"][0]["text"]) == at(90, 90)
        assert last[-1]["content"][0]["type"] == "image"
    finally:
        agent.close()
        screen.close()
        server.close()


def test_hotkey_brings_the_panel(real, recorder):
    """쉬는 중에 단축키를 누르면 다른 앱 위로 패널이 나오고 바로 입력할 수 있다."""
    from livepilot.ui import Panel

    panel = Panel(config.Settings(account="api"))
    seen = {}

    def press(up: bool) -> None:
        for vk in parse_keys(panel.agent.watcher.hotkey):
            win.key_event(vk, up)

    def leave() -> None:  # 다른 앱을 앞으로 보낸다
        win.focus(win.user32.FindWindowW(None, "LivePilot 입력 기록 창"))
        seen["before"] = win.window_pid(win.foreground()) == win.OWN_PID

    def look() -> None:
        seen["after"] = win.window_pid(win.foreground()) == win.OWN_PID
        seen["entry"] = panel.root.focus_get() is panel.entry
        panel.root.quit()

    try:
        for delay, step in ((300, leave), (700, lambda: press(False)), (800, lambda: press(True)), (1300, look)):
            panel.root.after(delay, step)
        panel.run()
        assert seen == {"before": False, "after": True, "entry": True}
    finally:
        panel.close()
