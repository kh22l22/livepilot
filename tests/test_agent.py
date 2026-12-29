"""에이전트 루프 시험. SDK와 스트림은 진짜, 모델과 마우스는 가짜다."""

from __future__ import annotations

import json
import threading
import time

from conftest import until
from fake_claude import FakeClaude, say, script, think, use
from livepilot import config, win
from livepilot.agent import CONFIRM, CUT_OFF, SKIPPED
from livepilot.guard import Target

SEND = Target(name="보내기", kind=50000, app="mail.exe", title="새 메일")


def results(messages: list[dict]) -> list[dict]:
    return [block for block in messages[-1]["content"] if block["type"] == "tool_result"]


def texts(messages: list[dict]) -> str:
    return "\n".join(block["text"] for block in messages[-1]["content"] if block["type"] == "text")


def test_runs_actions_in_order_and_attaches_the_screen(start, desk):
    server = FakeClaude(script(
        [say("클릭합니다."), use("left_click", coordinate=[100, 50]), use("type", text="안녕")], [say("끝났습니다.")]))
    agent, events = start(server)
    agent.submit("인사해줘")
    assert events.wait("done")["text"] == "끝났습니다."

    assert desk.clicks() == [(200, 100)]
    assert [e[1] for e in desk.log if e[0] == "char"] == ["안", "녕"]
    first, second = server.conversations
    assert [b["type"] for b in first[0]["content"]] == ["text", "image"]  # 지시가 화면보다 먼저
    answers = results(second)
    assert [r["is_error"] for r in answers] == [False, False]
    assert [p["type"] for p in answers[-1]["content"]] == ["text", "image"]  # 화면을 따로 청할 필요가 없다
    assert not server.rejected


def test_sends_only_new_messages(start):
    server = FakeClaude(script([use("key", text="a")], [use("key", text="b")], [say("끝")]))
    agent, events = start(server)
    agent.submit("눌러")
    events.wait("done")
    assert [r["thread"]["type"] for r in server.requests] == ["create", "continue", "continue"]
    assert [len(r["messages"]) for r in server.requests] == [1, 1, 1]
    assert "system" in server.requests[0] and "system" not in server.requests[1]


def test_acts_before_the_reply_is_complete(start, desk):
    clicks = [use("left_click", coordinate=[n, n]) for n in (10, 20, 30)]
    server = FakeClaude(script(clicks, [say("끝")]), per_block=0.4)
    agent, events = start(server)
    agent.submit("세 번 눌러")
    events.wait("action")
    assert len(desk.clicks()) == 1  # 나머지 두 동작은 아직 오지도 않았다
    events.wait("done")
    assert len(desk.clicks()) == 3


def test_skips_the_rest_after_a_failure(start, desk):
    server = FakeClaude(script(
        [use("left_click", coordinate=[9999, 5]), use("left_click", coordinate=[10, 10])], [say("다시 볼게요.")]))
    agent, events = start(server)
    agent.submit("눌러")
    events.wait("done")
    assert desk.clicks() == []
    bad, skipped = results(server.conversations[1])
    assert "outside" in bad["content"][0]["text"] and bad["is_error"]
    assert skipped["content"] == [{"type": "text", "text": SKIPPED}] and skipped["is_error"]
    assert server.conversations[1][-1]["content"][-1]["type"] == "image"
    assert not server.rejected


def test_failure_cuts_a_long_reply_short(start, desk):
    late = [use("left_click", coordinate=[10, 10]) for _ in range(6)]
    server = FakeClaude(script([use("left_click", coordinate=[9999, 5]), *late],
                               [use("left_click", coordinate=[20, 20])], [say("끝")]), per_block=0.7)
    agent, events = start(server)
    agent.submit("눌러")
    events.wait("action", failed=True)
    started = time.perf_counter()
    events.wait("action", failed=False)
    assert time.perf_counter() - started < 2.5  # 끊지 않으면 4초가 넘는다
    events.wait("done")
    assert desk.clicks() == [(40, 40)] and not server.rejected


def test_new_instruction_cuts_in(start, desk):
    server = FakeClaude(script(
        [use("wait", duration=30), use("left_click", coordinate=[10, 10])], [say("새 지시대로 했습니다.")]))
    agent, events = start(server)
    agent.submit("기다렸다가 눌러")
    events.wait("latency")  # 두 동작이 모두 도착했다. PC가 바쁘면 0.2초로는 모자란다
    assert agent.hands.stop.is_set() is False and len(server.requests) == 1
    started = time.perf_counter()
    agent.submit("아니, 누르지 마")
    events.wait("done")
    assert time.perf_counter() - started < 1.5
    assert desk.clicks() == []
    waited, clicked = results(server.conversations[1])
    assert "Interrupted" in waited["content"][0]["text"] and clicked["content"][0]["text"] == CUT_OFF
    assert "아니, 누르지 마" in texts(server.conversations[1])
    assert not server.rejected


def test_cutting_the_stream_keeps_the_conversation_valid(start):
    """스트림 도중에 끊겨도, 끝난 동작만 기록에 남고 모두 결과와 짝지어진다."""
    server = FakeClaude(script([use("key", text="a"), think(), use("key", text="b")], [say("끝")]), per_block=0.5)
    agent, events = start(server)
    agent.submit("눌러")
    events.wait("action")
    time.sleep(0.6)  # 생각 블록까지 받고 두 번째 동작은 받기 전
    agent.submit("바꿔줘")
    events.wait("done")
    assert not server.rejected
    history = server.conversations[-1]
    assert [b["type"] for b in history[1]["content"]] == ["tool_use"]
    assert len(results(history)) == 1


def test_interrupt_before_any_reply_sends_the_request_again(start):
    server = FakeClaude(script([say("늦은 답")], [say("끝")]), first_token=0.6)
    agent, events = start(server)
    agent.submit("첫 지시")
    time.sleep(0.2)
    agent.submit("두 번째 지시")
    events.wait("done")
    assert "첫 지시" in texts(server.conversations[-1]) and "두 번째 지시" in texts(server.conversations[-1])
    assert not server.rejected


def test_stop_then_new_task(start, desk):
    server = FakeClaude(script([use("wait", duration=30)], [say("두 번째 작업 끝")]))
    agent, events = start(server)
    agent.submit("기다려")
    until(lambda: len(server.requests) == 1)
    time.sleep(0.2)
    started = time.perf_counter()
    agent.stop()
    events.wait("state", state="idle")
    assert time.perf_counter() - started < 0.5
    agent.submit("다른 일")
    assert events.wait("done")["text"] == "두 번째 작업 끝"
    assert not server.rejected


def test_takeover_pauses_until_resumed(start, desk, monkeypatch):
    server = FakeClaude(script([use("left_click", coordinate=[10, 10]), use("wait", duration=30)],
                               [say("이어서 끝냈습니다.")]))
    agent, events = start(server)
    agent.submit("누르고 기다려")
    events.wait("action", name="left_click")
    time.sleep(0.2)
    desk.at = (500, 500)  # 사용자가 마우스를 움직였다
    events.wait("state", state="paused", why="mouse")
    time.sleep(0.3)
    assert len(server.requests) == 1  # 사용자가 쓰는 동안에는 아무것도 하지 않는다
    agent.resume()
    events.wait("done")
    assert "handed control back" in texts(server.conversations[1])


def busy_agent(start):
    """한 번 누른 뒤 오래 기다리는 일을 하는 중인 에이전트."""
    server = FakeClaude(script([use("left_click", coordinate=[10, 10]), use("wait", duration=30)], [say("이어서 끝냈습니다.")]))
    agent, events = start(server)
    agent.submit("누르고 기다려")
    events.wait("action", name="left_click")
    time.sleep(0.2)
    return agent, events, server


def test_typing_pauses_until_resumed(start, desk):
    agent, events, server = busy_agent(start)
    desk.typed, started = True, time.perf_counter()
    events.wait("state", state="paused", why="keyboard")
    assert time.perf_counter() - started < 0.2
    time.sleep(0.2)
    assert len(server.requests) == 1
    agent.resume()
    events.wait("done")
    assert "keystrokes may have landed" in texts(server.conversations[1])


def test_the_agents_own_typing_does_not_pause(start, desk):
    """우리가 넣은 키를 남의 것과 가리는 일은 `test_parts.py`에서 따로 시험한다."""
    server = FakeClaude(script([use("type", text="가나다라마바사"), use("key", text="ctrl+s")], [say("끝")]))
    agent, events = start(server)
    agent.submit("써 줘")
    events.wait("done")
    assert not [s for s in events.of("state") if s["state"] == "paused"]


def test_typing_in_our_own_panel_does_not_pause(start, desk):
    agent, events, server = busy_agent(start)
    desk.front, desk.typed = win.OWN_PID, True
    time.sleep(0.3)
    assert agent.state == "running"
    agent.stop()


def test_typing_before_the_first_action_only_makes_it_wait(start, desk):
    server = FakeClaude(script([use("left_click", coordinate=[10, 10])], [say("끝")]), first_token=0.4)
    agent, events = start(server)
    agent.submit("눌러")
    for _ in range(40):  # 0.8초 동안, 모델이 답을 시작한 뒤까지 친다
        desk.typed = True
        time.sleep(0.02)
    assert desk.clicks() == []
    events.wait("done")
    assert desk.clicks() == [(20, 20)] and not [s for s in events.of("state") if s["state"] == "paused"]


def test_the_pause_shortcut_does_not_start_it_again(start, desk, monkeypatch):
    """단축키의 첫 키를 누를 때 이미 멈춘다. 마저 눌렀을 때 거꾸로 이어 가면 안 된다."""
    pressed = []
    monkeypatch.setattr(win, "hotkey_pressed", lambda: bool(pressed and pressed.pop()))
    agent, events, server = busy_agent(start)
    desk.typed = True
    events.wait("state", state="paused", why="keyboard")
    pressed.append(True)
    time.sleep(0.4)
    assert agent.state == "paused"
    time.sleep(1.3)
    pressed.append(True)  # 나중에 다시 누르면 이어 간다
    events.wait("done")


def test_moving_the_mouse_before_the_first_action_does_not_pause(start, desk):
    """보내기를 누른 손이 계속 움직이는 것은 넘겨받으려는 뜻이 아니다."""
    server = FakeClaude(script([use("left_click", coordinate=[10, 10])], [say("끝")]), first_token=1.2)
    agent, events = start(server)
    agent.submit("눌러")
    for step in range(75):  # 1.5초 동안, 모델이 답을 시작한 뒤까지 움직인다
        desk.at = (300 + step * 8, 300)
        time.sleep(0.02)
    assert desk.clicks() == []  # 손이 멎기를 기다린다
    events.wait("done")
    assert desk.clicks() == [(20, 20)]
    assert not [s for s in events.of("state") if s["state"] == "paused"]


def test_a_small_bump_does_not_pause(start, desk):
    server = FakeClaude(script([use("left_click", coordinate=[10, 10]), use("wait", duration=0.8)], [say("끝")]))
    agent, events = start(server)
    agent.submit("눌러")
    events.wait("action", name="left_click")
    desk.at = (desk.at[0] + 30, desk.at[1])
    events.wait("done")
    assert not [s for s in events.of("state") if s["state"] == "paused"]


def test_a_click_before_the_first_action_makes_it_look_again(start, desk, monkeypatch):
    down = set()
    monkeypatch.setattr(win, "is_down", lambda vk: vk in down)
    server = FakeClaude(script([use("left_click", coordinate=[10, 10])], [say("다시 보고 끝냈습니다.")]), first_token=0.7)
    agent, events = start(server)
    agent.submit("눌러")
    until(lambda: len(server.requests) == 1)
    down.add(win.VK_LBUTTON)
    time.sleep(0.08)
    down.clear()
    assert events.wait("done")["text"] == "다시 보고 끝냈습니다."
    assert desk.clicks() == []  # 낡은 화면을 보고 정한 클릭은 하지 않는다
    assert "clicked something" in texts(server.conversations[-1]) and "눌러" in texts(server.conversations[-1])
    assert not [s for s in events.of("state") if s["state"] == "paused"]


def test_two_escapes_stop_everything(start, desk, monkeypatch):
    down = set()
    monkeypatch.setattr(win, "is_down", lambda vk: vk in down)
    server = FakeClaude(script([use("wait", duration=30)], [say("끝")]))
    agent, events = start(server)
    agent.submit("기다려")
    until(lambda: len(server.requests) == 1)
    time.sleep(0.2)
    for press in range(2):
        assert agent.state == "running"  # 한 번으로는 멈추지 않는다
        down.add(win.VK_ESCAPE)
        desk.typed = True  # Esc도 키보드 신호로 온다
        time.sleep(0.05)
        down.clear()
        desk.typed = True
        time.sleep(0.1)
    events.wait("notice", text="멈췄습니다.", timeout=1)
    events.wait("state", state="idle")


def test_risky_button_needs_permission(start, desk):
    server = FakeClaude(script([use("left_click", coordinate=[10, 10])], [say("끝")]))
    agent, events = start(server, target=SEND)
    agent.submit("눌러")
    assert "보내기" in events.wait("ask")["question"]
    assert desk.clicks() == []
    agent.answer(CONFIRM[0])
    events.wait("done")
    assert desk.clicks() == [(20, 20)]


def test_declined_action_is_not_done(start, desk):
    server = FakeClaude(script([use("left_click", coordinate=[10, 10]), use("key", text="a")], [say("그만둘게요.")]))
    agent, events = start(server, target=SEND)
    agent.submit("눌러")
    events.wait("ask")
    agent.answer(CONFIRM[2])
    events.wait("done")
    assert desk.log == []
    declined, skipped = results(server.conversations[1])
    assert "declined" in declined["content"][0]["text"] and skipped["is_error"]


def test_allowing_for_the_task_asks_once(start, desk):
    server = FakeClaude(script([use("left_click", coordinate=[10, 10])], [use("left_click", coordinate=[10, 10])],
                               [say("끝")]))
    agent, events = start(server, target=SEND)
    agent.submit("두 번 눌러")
    events.wait("ask")
    agent.answer(CONFIRM[1])
    events.wait("done")
    assert len(desk.clicks()) == 2 and len(events.of("ask")) == 1


def slow_check(agent, target: Target, seconds: float = 0.3) -> threading.Event:
    """누를 것을 확인하는 데 `seconds`초 걸리는 앱. 확인을 시작하면 켜지는 신호를 돌려준다."""
    entered = threading.Event()

    def look(self, *_at):
        entered.set()
        time.sleep(seconds)
        return target

    agent.body.inspector = type("Slow", (), {"at": look, "focused": lambda self: target, "slider": lambda self, x, y: None})()
    return entered


def test_a_correction_instead_of_an_answer_keeps_the_guard_up(start, desk):
    """허락을 묻는데 답 대신 새 지시를 해도, 그 뒤로 사용자가 마우스를 잡으면 멈춘다."""
    server = FakeClaude(script([use("left_click", coordinate=[10, 10])], [use("wait", duration=1.5)], [say("끝")]))
    agent, events = start(server, target=SEND)
    agent.submit("메일 보내")
    events.wait("ask")
    agent.submit("아니, 제목부터 고쳐")
    until(lambda: len(server.requests) == 2 and agent.state == "running" and agent.watcher.armed.is_set())
    agent.stop()


def test_stop_while_the_target_is_being_checked(start, desk):
    server = FakeClaude(script([use("left_click", coordinate=[10, 10])], [say("끝")]))
    agent, events = start(server, target=SEND)
    entered = slow_check(agent, SEND)
    agent.submit("메일 보내")
    assert entered.wait(5)
    agent.stop()
    events.wait("state", state="idle")
    assert not events.of("ask") and not desk.clicks()


def test_stop_also_cancels_the_correction_before_it(start, desk):
    server = FakeClaude(script([use("left_click", coordinate=[10, 10])], [use("key", text="x")], [say("끝")]))
    agent, events = start(server)
    entered = slow_check(agent, Target(app="app.exe"), 0.5)
    agent.submit("눌러")
    assert entered.wait(5)
    agent.submit("아니 x를 눌러")
    time.sleep(0.1)
    agent.stop()
    events.wait("state", state="idle")
    time.sleep(0.5)
    assert agent.state == "idle" and len(server.requests) == 1 and not [e for e in desk.log if e[0] == "key"]


def test_a_broken_connection_is_told_once(start, monkeypatch):
    """연결하지 못하면 한 번만 알리고 멈춘다. 그 지시는 다음에 시킬 때 함께 전한다."""
    server = FakeClaude(script([say("끝")]))
    agent, events = start(server)
    connect = agent._connect

    async def broken():
        raise OSError("연결할 수 없습니다")

    agent._connect = broken
    agent.submit("메모장 열어")
    events.wait("error")
    time.sleep(0.5)
    assert len(events.of("error")) == 1 and agent.state == "idle"
    agent._connect = connect
    agent.submit("메모장 열어")
    events.wait("done")
    assert texts(server.conversations[0]).count("메모장 열어") == 1


def test_a_model_chosen_meanwhile_waits_for_the_next_order(start, desk):
    server = FakeClaude(script([use("left_click", coordinate=[10, 10])], [say("끝")], [say("끝")]), first_token=0.3)
    agent, events = start(server)
    agent.submit("한 번만 눌러")
    until(lambda: server.requests)
    agent.set_model("haiku", "api")
    events.wait("done")
    assert [each["model"] for each in server.requests] == ["claude-opus-5-6"] * 2 and len(desk.clicks()) == 1
    events.wait("state", state="idle")
    agent.submit("또")
    events.wait("done", count=2)
    assert server.requests[-1]["model"] == "claude-haiku-5-5"


def test_orders_are_heard_while_the_connection_is_being_loaded(start, monkeypatch):
    """처음 켰을 때 모듈을 불러오는 동안에도 지시를 바로 받아 준다."""
    from livepilot import agent as agent_module

    real, server = agent_module.importlib.import_module, FakeClaude(script([say("끝")]))

    def slow(name, package=None):
        time.sleep(1)
        return real(name, package)

    monkeypatch.setattr(agent_module, "importlib", type("Slow", (), {"import_module": staticmethod(slow)}))
    agent, events = start(server)
    time.sleep(0.1)
    agent.submit("해줘")
    events.wait("user", timeout=0.5)
    events.wait("done", timeout=8)


def test_password_field_is_blocked(start, desk):
    server = FakeClaude(script([use("type", text="hunter2")], [say("직접 입력해 주세요.")]))
    agent, events = start(server, target=Target(password=True, app="app.exe"))
    agent.submit("로그인해")
    events.wait("done")
    assert desk.log == []
    assert "Blocked" in results(server.conversations[1])[0]["content"][0]["text"]


def test_model_can_ask_the_user(start):
    server = FakeClaude(script([use("ask_user", question="어느 파일인가요?", options=["가", "나"])], [say("끝")]))
    agent, events = start(server)
    agent.submit("열어줘")
    assert events.wait("ask")["options"] == ["가", "나"]
    agent.answer("나")
    events.wait("done")
    assert "나" in results(server.conversations[1])[0]["content"][0]["text"]


def test_budget_question(start):
    server = FakeClaude(script([use("key", text="a")]))
    agent, events = start(server, budget=0.001)
    agent.submit("계속 눌러")
    assert "계속할까요" in events.wait("ask")["question"]
    agent.answer("그만")
    events.wait("state", state="idle")
    assert len(server.requests) == 1


def test_long_conversation_moves_to_a_new_thread(start, monkeypatch):
    monkeypatch.setitem(config.TIERS, "opus", config.Tier("opus", "Opus 5.6", "claude-opus-5-6", (4, 5, .2, 20),
                                                             rollover=1000))
    server = FakeClaude(script([use("key", text="a")], [say("메모: a를 눌렀다")], [say("끝")]))
    agent, events = start(server)
    agent.submit("a를 누르고 확인해")
    events.wait("done")
    fresh = server.conversations[-1]
    assert len(fresh) == 1 and "메모: a를 눌렀다" in texts(fresh) and "a를 누르고 확인해" in texts(fresh)
    assert not server.rejected


def test_follow_up_continues_the_conversation(start):
    server = FakeClaude(script([say("첫 답")], [say("둘째 답")]))
    agent, events = start(server)
    agent.submit("하나")
    events.wait("done")
    events.wait("state", state="idle")
    agent.submit("둘")
    events.wait("done", count=2)
    assert len(server.conversations[1]) == 3


def test_changing_tier_carries_the_gist(start):
    server = FakeClaude(script([say("보고서를 열었습니다.")], [say("끝")]))
    agent, events = start(server)
    agent.submit("보고서 열어")
    events.wait("done")
    events.wait("state", state="idle")
    agent.set_tier("haiku")
    agent.submit("닫아")
    events.wait("done", count=2)
    assert server.requests[1]["model"] == "claude-haiku-5-5" and "fallbacks" not in server.requests[1]
    assert "보고서 열어" in texts(server.conversations[1]) and "보고서를 열었습니다." in texts(server.conversations[1])


def test_fast_tier_falls_back_to_standard_speed(start):
    server = FakeClaude(script([say("끝")]))
    server.fail_with = [(429, "fast mode limit")]
    agent, events = start(server, tier="opus-fast")
    agent.submit("해줘")
    events.wait("done")
    assert [r["speed"] for r in server.requests] == ["fast", "standard"]


def test_api_error_is_explained_and_recoverable(start):
    server = FakeClaude(script([say("끝")]))
    server.fail_with = [(401, "invalid x-api-key")]
    agent, events = start(server)
    agent.submit("해줘")
    assert "로그인" in events.wait("error")["text"]
    events.wait("state", state="idle")
    agent.submit("다시")
    events.wait("done")
    assert "해줘" in texts(server.conversations[-1])


def test_typed_text_is_not_logged(start, tmp_path):
    server = FakeClaude(script([use("type", text="비밀 이야기")], [say("끝")]))
    agent, events = start(server)
    agent.submit("적어줘")
    events.wait("done")
    until(lambda: any(tmp_path.glob("*.jsonl")))
    log = next(tmp_path.glob("*.jsonl")).read_text(encoding="utf-8")
    assert "비밀" not in log
    assert {"characters": 6} in [json.loads(line).get("input") for line in log.splitlines()]


def test_submitting_from_many_threads(start):
    server = FakeClaude(script([say("끝")]))
    agent, events = start(server)
    threads = [threading.Thread(target=agent.submit, args=(f"지시{n}",)) for n in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    until(lambda: agent.state == "idle" and agent._task is None and events.of("done"))
    seen = json.dumps(server.conversations, ensure_ascii=False)
    assert all(f"지시{n}" in seen for n in range(8))
    assert not server.rejected
