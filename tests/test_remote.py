"""다른 에이전트가 MCP로 빌려 쓰기. 진짜 마우스와 키보드는 건드리지 않는다."""

import asyncio
import os
import sys
import threading
import time
from pathlib import Path

import pytest
from conftest import Events, StillScreen, until

from livepilot import config, guard, prompt, remote, win
from livepilot import __main__ as cli

HOME = Path(__file__).parent.parent


@pytest.fixture
def lend(desk, monkeypatch, tmp_path):
    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    running = []

    def make(target=guard.Target(app="app.exe", title="앱")):
        events = Events()
        agent = remote.Remote(config.Settings(glide=0), StillScreen(), events, client="Codex")
        agent.body.inspector = type("Fixed", (), {"at": lambda self, x, y: target, "focused": lambda self: target,
                                                  "slider": lambda self, x, y: None})()
        running.append(agent)
        return agent.start(), events

    yield make
    for agent in running:
        agent.close()


def call(agent, *steps, ticket=None):
    return agent.submit_call(list(steps), ticket or threading.Event())


def words(content) -> str:
    return "\n".join(part["text"] for part in content if part["type"] == "text")


SEND = guard.Target(name="보내기", kind=50000, app="app.exe", title="앱")


def test_a_click_comes_back_with_the_new_screen(lend, desk):
    agent, events = lend()
    content = call(agent, ("left_click", {"coordinate": [10, 20]})).result(5)
    assert desk.clicks() == [(20, 40)]
    assert content[-1]["type"] == "image" and "1280 x 720 pixels" in words(content)
    assert agent.state == "idle" and not agent.watcher.armed.is_set()


def test_looking_brings_one_picture_only(lend):
    agent, _ = lend()
    content = call(agent, ("screenshot", {})).result(5)
    assert [part["type"] for part in content].count("image") == 1 and "1280 x 720" in words(content)


def test_steps_stop_at_the_first_failure(lend, desk):
    agent, _ = lend()
    content = call(agent, ("left_click", {"coordinate": [1, 1]}), ("left_click", {"coordinate": [9999, 1]}),
                   ("left_click", {"coordinate": [2, 2]})).result(5)
    assert desk.clicks() == [(2, 2)]
    assert "Steps 3 to 3 were not executed" in words(content) and "outside" in words(content)


def test_calls_sent_together_share_one_picture_and_one_fate(lend, desk):
    agent, _ = lend()
    calls = [call(agent, ("left_click", {"coordinate": [n, 1]})) for n in (1, 2, 3)]
    results = [each.result(5) for each in calls]
    assert [content[-1]["type"] for content in results] == ["text", "text", "image"]
    calls = [call(agent, ("left_click", {"coordinate": [n, 1]})) for n in (9999, 2)]
    assert "outside" in words(calls[0].result(5)) and remote.SKIPPED in words(calls[1].result(5))
    assert len(desk.clicks()) == 3
    assert call(agent, ("left_click", {"coordinate": [4, 1]})).result(5)[-1]["type"] == "image"


def test_the_user_decides_about_a_send_button(lend, desk):
    agent, events = lend(SEND)
    waiting = call(agent, ("left_click", {"coordinate": [5, 5]}))
    events.wait("ask")
    assert not desk.clicks()
    agent.answer("거부")
    assert "declined" in words(waiting.result(5)) and not desk.clicks()
    waiting = call(agent, ("left_click", {"coordinate": [5, 5]}))
    events.wait("ask", 2)
    agent.answer("허용")
    waiting.result(5)
    assert desk.clicks() == [(10, 10)]


def test_an_unanswered_question_does_nothing_and_can_be_asked_again(lend, desk, monkeypatch):
    monkeypatch.setattr(remote, "PATIENCE", 0.2)
    agent, events = lend(SEND)
    assert remote.UNANSWERED in words(call(agent, ("left_click", {"coordinate": [5, 5]})).result(5))
    assert not desk.clicks() and events.of("asked") and not agent.halted


def test_after_a_stop_nothing_moves_until_the_user_agrees(lend, desk):
    agent, events = lend()
    waiting = call(agent, ("wait", {"duration": 20}))
    events.wait("state", state="running")
    time.sleep(0.1)
    agent.stop()
    assert remote.HALTED["stop"] in words(waiting.result(3))
    for answer, clicks in (("그만", 0), ("계속", 1)):
        count = len(events.of("ask"))
        waiting = call(agent, ("left_click", {"coordinate": [5, 5]}))
        assert "Codex" in events.wait("ask", count + 1)["question"]
        agent.answer(answer)
        content = words(waiting.result(5))
        assert (remote.REFUSED in content) == (answer == "그만") and len(desk.clicks()) == clicks
    assert not agent.halted


def test_moving_the_mouse_takes_over(lend, desk):
    agent, events = lend()
    waiting = call(agent, ("left_click", {"coordinate": [5, 5]}), ("wait", {"duration": 20}))
    until(desk.clicks)
    time.sleep(0.3)
    for step in range(40):
        desk.at = (300 + step * 20, 300)
        time.sleep(0.01)
    assert remote.HALTED["mouse"] in words(waiting.result(5))


def test_a_stop_between_two_calls_counts(lend):
    agent, events = lend()
    call(agent, ("screenshot", {})).result(5)
    agent.stop()
    until(lambda: agent.halted == "stop")
    waiting = call(agent, ("screenshot", {}))
    events.wait("ask")
    agent.stop()
    assert "image" not in [part["type"] for part in waiting.result(5)]


def test_a_cancelled_call_stops_the_hands_and_the_next_one_works(lend, desk):
    agent, events = lend()
    ticket, later = threading.Event(), threading.Event()
    first = call(agent, ("wait", {"duration": 20}), ticket=ticket)
    second = call(agent, ("left_click", {"coordinate": [5, 5]}), ticket=later)
    events.wait("state", state="running")
    agent.drop(later)
    agent.drop(ticket)
    first.result(3), second.result(3)
    assert not desk.clicks() and not agent.halted
    call(agent, ("left_click", {"coordinate": [5, 5]})).result(5)
    assert len(desk.clicks()) == 1


def test_a_held_button_lasts_to_the_next_call_but_not_for_ever(lend, desk, monkeypatch):
    monkeypatch.setattr(remote, "HOLD", 0.3)
    agent, _ = lend()
    call(agent, ("left_mouse_down", {})).result(5)
    assert agent.hands.holding
    call(agent, ("mouse_move", {"coordinate": [50, 50]})).result(5)
    assert agent.hands.holding
    until(lambda: not agent.hands.holding)


def test_only_known_tools_are_called():
    assert remote.called("steps", {"steps": [{"tool": "key", "input": {"text": "win"}}]}) == [("key", {"text": "win"})]
    for name, args in (("follow", {}), ("ask_user", {}), ("steps", {"steps": [{"tool": "steps"}]}), ("steps", {}),
                       ("steps", {"steps": [{"tool": "key", "input": "win"}]})):
        with pytest.raises(ValueError):
            remote.called(name, args)


def test_the_guide_fits_what_the_clients_read():
    assert len(prompt.REMOTE) <= 4096
    assert "steps" in prompt.REMOTE[:512] and "stopped you" in prompt.REMOTE[:512]
    names = {tool["name"] for tool in prompt.REMOTE_TOOLS}
    assert prompt.NEED_A_MODEL <= {tool["name"] for tool in prompt.PLAN_TOOLS} and not names & prompt.NEED_A_MODEL


def test_only_one_program_at_a_time():
    first = win.claim("LivePilot test")
    assert first and not win.claim("LivePilot test")
    win.unclaim(first)
    again = win.claim("LivePilot test")
    assert again
    win.unclaim(again)


def test_a_client_can_connect_and_list_the_tools(tmp_path):
    """진짜 프로세스로 띄워 본다. 도구를 부르지 않으면 창도 화면 캡처도 켜지 않는다."""
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    async def talk():
        started = StdioServerParameters(command=sys.executable, args=["-X", "utf8", str(HOME / "mcp_server.py")],
                                        cwd=tmp_path, env={**os.environ, "LIVEPILOT_HOME": str(tmp_path)})
        async with stdio_client(started) as streams, ClientSession(*streams) as session:
            hello = await session.initialize()
            tools = (await session.list_tools()).tools
            wrong = await session.call_tool("follow", {})
            return hello, tools, wrong

    hello, tools, wrong = asyncio.run(asyncio.wait_for(talk(), 40))
    assert hello.instructions == prompt.REMOTE and hello.server_info.version == config.version() != "0"
    assert len(tools) == len(prompt.REMOTE_TOOLS)
    assert {tool.name for tool in tools if tool.annotations.read_only_hint} >= {"screenshot", "zoom", "observe"}
    assert not any(tool.annotations.read_only_hint for tool in tools if tool.name in ("steps", "left_click", "type"))
    assert wrong.is_error and "no tool named" in wrong.content[0].text


def test_the_small_window_shows_asks_and_goes_away(desk, monkeypatch, tmp_path):
    from livepilot import strip

    monkeypatch.setattr(config, "LOG_DIR", tmp_path)
    monkeypatch.setattr(config, "HIDDEN", tmp_path / "hidden.json")
    monkeypatch.setattr(strip, "LINGER", 0.1)
    screen = StillScreen()
    screen.hide = lambda apps: None
    screen.close = lambda: None
    screen.start = lambda: screen
    monkeypatch.setattr(strip, "Screen", lambda monitor: screen)
    hub, seen = remote.Hub(config.Settings(glide=0)), {}

    def client():
        try:
            agent = hub.borrow("Codex").result(10)
            agent.body.inspector = type("Fixed", (), {"at": lambda self, x, y: SEND, "focused": lambda self: SEND,
                                                      "slider": lambda self, x, y: None})()
            waiting = call(agent, ("left_click", {"coordinate": [5, 500]}))
            until(lambda: agent.state == "asking")
            bar = agent.body.dodge.__self__
            until(lambda: bar.rect[3] > bar.rect[1])
            seen["bar"] = bar.rect
            agent.answer("허용")
            seen["first"] = waiting.result(5)
            agent.stop()
            until(lambda: agent.halted)
            hub.give_back()
            monkeypatch.setattr(remote, "IDLE", 0.0)  # 이제 스스로 꺼진다
            until(lambda: hub._opened is None)
            again = hub.borrow("Codex").result(10)
            seen["again"], seen["halted"] = again is not agent, again.halted
            hub.give_back()
        finally:
            hub.end()

    helper = threading.Thread(target=client)
    helper.start()
    hub.run()
    helper.join(10)
    assert seen["bar"][3] > seen["bar"][1] and seen["first"][-1]["type"] == "image" and len(desk.clicks()) == 1
    assert seen["again"] and seen["halted"] == "stop"


@pytest.mark.parametrize("program, scope", [("claude", True), ("codex", False)])
def test_connect_registers_this_folder(monkeypatch, capsys, program, scope):
    import shutil
    import subprocess

    ran = []
    monkeypatch.setattr(shutil, "which", lambda name: f"C:/bin/{name}.cmd")
    monkeypatch.setattr(subprocess, "run", lambda command, **_: ran.append(command))
    monkeypatch.setattr(subprocess, "call", lambda command: ran.append(command) or 0)
    assert cli.connect_to(program) == 0
    remove, add = ran
    assert remove[1:3] == ["mcp", "remove"] and add[1:3] == ["mcp", "add"] and ("--scope" in add) == scope
    assert add[-1] == str(HOME / "mcp_server.py") and add[add.index("--") - 1] == "livepilot"
    monkeypatch.setattr(shutil, "which", lambda name: None)
    assert cli.connect_to(program) == 1 and "mcp_server.py" in capsys.readouterr().out
