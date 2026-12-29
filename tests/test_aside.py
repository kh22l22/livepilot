"""하던 일을 끊지 않고 도중에 한 말을 받아들이기. 말뜻을 가리는 답도 가짜라서, 제대로 가르는지는 여기서 알 수 없다."""

from __future__ import annotations

import time

import pytest

from conftest import until
from fake_claude import FakeClaude, say, use
from livepilot.aside import describe
from test_eyes import BLUE as LAMP_BLUE
from test_eyes import RED as LAMP_RED
from test_eyes import Lamp, look
from test_player import BLUE, HEIGHT, RED, WIDTH, Field, play, spots  # noqa: F401
from test_teller import asked, lines, tell  # noqa: F401

CHANGED = "The user has changed this since"


def picky(messages) -> str:
    """사용자가 파란 것을 말했으면 파란 것을, 아니면 빨간 것을 누른다."""
    text = messages[-1]["content"][-1]["text"]
    return "; ".join(f"{x} {y}" for x, y in spots(messages, BLUE if "파란" in text else RED)) or "N"


def still(*colors) -> Field:
    return Field(*(((90 + 110 * n, 180), (0, 0), color) for n, color in enumerate(colors)))


def told_model(server) -> str:
    return str(server.conversations[-1])


def test_the_goal_changes_without_stopping(play):  # noqa: F811
    agent, events, server, hits = play(still(RED, BLUE, RED, BLUE), picky, wait=0.1, seconds=10, max_count=4)
    server.sort = lambda words: "A"
    until(lambda: len(hits) == 2, 15)
    agent.submit("이제 파란 것만 눌러")
    until(lambda: len(hits) == 4, 8)
    assert [each["color"] for each in hits] == [RED, RED, BLUE, BLUE]
    assert events.wait("action", name="play", timeout=10) and len(events.of("action")) == 1  # 끊겼다면 하나 더 있다
    events.wait("done", timeout=10)
    assert "이제 파란 것만 눌러 (the running task was changed" in told_model(server)
    assert any("바로 반영" in each["text"] for each in events.of("notice"))
    assert "이제 파란 것만 눌러" in agent._said


def test_the_hands_rest_until_the_words_are_understood(play, desk):  # noqa: F811
    field = still(BLUE, BLUE)
    agent, events, server, hits = play(field, picky, wait=0.1, seconds=6)
    server.sort = lambda words: (time.sleep(0.8), "N")[1]
    until(lambda: len(server.requests) > 2)
    agent.submit("잘하네")
    until(lambda: any("잘하네" in each for each in server.asides))
    field.targets.append({"at": (500, 180), "speed": (0, 0), "color": RED, "gone": None})
    time.sleep(0.6)
    assert not hits  # 아직 무슨 말인지 모른다
    until(lambda: len(hits) == 1, 4)
    result = events.wait("action", name="play", timeout=8)["result"]
    assert "잘하네 (taken as a remark" in result and not any("반영" in each["text"] for each in events.of("notice"))


@pytest.mark.parametrize("words, sorts", [("메모장 열어 줘", "B"), ("음", "잘 모르겠음"), ("그만", "A")])
def test_other_words_go_to_the_model_as_before(play, words, sorts):  # noqa: F811
    agent, events, server, hits = play(still(BLUE), picky, wait=0.1, seconds=60)
    server.sort = lambda _: sorts
    until(lambda: len(server.requests) > 2)
    agent.submit(words)
    events.wait("done", timeout=8)
    assert words in told_model(server) and "Interrupted by the user" in told_model(server)
    assert any(words in each for each in server.asides) == (words != "그만")  # 멈추라는 말은 가리지 않고 바로 넘긴다


def test_words_are_not_lost_when_sorting_fails(play):  # noqa: F811
    agent, events, server, hits = play(still(BLUE), picky, wait=0.1, seconds=60)

    def broken(_):
        raise ConnectionError

    server.sort = broken
    until(lambda: len(server.requests) > 2)
    agent.submit("이제 노란 것만")
    events.wait("done", timeout=12)
    assert "이제 노란 것만" in told_model(server)


@pytest.mark.parametrize("stopped", [False, True])
def test_words_said_at_the_very_end(tell, stopped):  # noqa: F811
    """뜻을 가리기 전에 일이 끝나면 큰 모델에게 넘긴다. 멈추라고 했으면 새로 시작하지 않는다."""
    agent, events, server, screen, ears = tell(seconds=60 if stopped else 2)
    server.sort = lambda _: (time.sleep(3), "A")[1]
    screen.show(LAMP_RED)
    until(lambda: lines(events))
    agent.submit("이제 영어로 해 줘")
    until(lambda: server.asides)
    if stopped:
        agent.stop()
    events.wait("state", state="idle", timeout=8)
    time.sleep(0.3)
    assert agent.state == "idle"
    large = [str(body["messages"]) for body in server.requests if "opus" in body["model"]]  # 눈이 아니라 큰 모델이 받은 것
    assert large and any("이제 영어로 해 줘" in each for each in large) != stopped


def test_a_question_is_answered_while_it_goes_on(play, monkeypatch):  # noqa: F811
    agent, events, server, hits = play(still(RED, BLUE), picky, wait=0.1, seconds=4)
    before = server.brain

    def brain(messages):
        text = str(messages[-1]["content"][-1].get("text", ""))
        if "The user asks: 몇" in text:
            assert "clicks and" in text and messages[-1]["content"][0]["type"] == "image"
            return [say("한 개 눌렀어요.")]
        return before(messages)

    server.brain, server.sort = brain, lambda words: "Q"
    until(lambda: hits)
    agent.submit("몇 개 눌렀어?")
    assert events.wait("say", timeout=4)["text"] == "한 개 눌렀어요."
    assert not events.of("action")  # 아직 하던 일을 하고 있다
    assert "몇 개 눌렀어? (you answered at once: 한 개 눌렀어요.)" in events.wait("action", name="play", timeout=8)["result"]


# ---------------------------------------------------------------- 지켜보기


@pytest.fixture
def watch(start, desk):
    def make(**args):
        def brain(messages):
            text = str(messages[-1]["content"])
            if "Choices:" in text:
                letter = look(messages)[0]["text"]
                return [say({"A": "B", "B": "A"}.get(letter, letter) if "반대로" in text else letter)]
            if len(messages) == 1:
                situations = [{"name": "red", "when": "red light", "say": "빨강"}, {"name": "blue", "when": "blue light", "say": "파랑"}]
                return [use("follow", **({"situations": situations, "seconds": 6} | args))]
            return [say("끝")]

        server = FakeClaude(brain, first_token=0.02)
        agent, events = start(server)
        agent.screen = agent.body.screen = lamp = Lamp()
        agent.submit("지켜봐 줘")
        return agent, events, server, lamp

    return make


def test_a_still_picture_is_judged_again_after_a_change(watch):
    agent, events, server, lamp = watch()
    lamp.show(LAMP_RED)
    events.wait("say", text="빨강")
    time.sleep(0.8)  # 그대로인 그림은 더 보내지 않는다
    server.sort = lambda words: "A"
    agent.submit("이제 반대로 말해 줘")
    events.wait("say", text="파랑", timeout=3)
    agent.stop()


def test_the_mouse_is_free_while_it_only_watches(watch):
    agent, events, server, lamp = watch(seconds=1.5)
    until(lambda: len(server.requests) > 2)
    assert not agent.watcher.armed.is_set()
    events.wait("action", name="follow")
    until(agent.watcher.armed.is_set, 1)
    events.wait("done")


def test_the_mouse_is_not_free_when_it_may_click(watch):
    then = {"action": "key", "text": "space"}
    agent, events, server, lamp = watch(situations=[{"name": "red", "when": "red light", "then": then}], seconds=1.5)
    until(lambda: len(server.requests) > 2)
    assert agent.watcher.armed.is_set()
    events.wait("done")


# ---------------------------------------------------------------- 설명하기


def test_the_narrator_answers_and_goes_on(tell):  # noqa: F811
    agent, events, server, screen, ears = tell(seconds=6)
    before = server.brain

    def brain(messages):
        text = str(messages[-1]["content"][-1].get("text", ""))
        if "The user asks: 지금" in text:
            assert "told: 빨간 불이 켜졌어요." in text and "heard: 조심하세요" in text
            return [say("빨간 불이에요.")]
        return before(messages)

    server.brain, server.sort = brain, lambda words: "Q"
    ears.lines.append((time.perf_counter(), "조심하세요"))
    screen.show(LAMP_RED)
    until(lambda: "빨간 불이 켜졌어요." in lines(events))
    agent.submit("지금 무슨 색이야?")
    answer = events.wait("say", text="빨간 불이에요.", timeout=4)
    assert answer["urgent"]
    screen.show(LAMP_BLUE)
    until(lambda: "파란 불로 바뀌었어요." in " ".join(lines(events)), 4)  # 이어서 설명한다
    events.wait("done", timeout=10)
    got = told_model(server)
    assert "The user cut in" not in got and "지금 무슨 색이야? (you answered at once: 빨간 불이에요.)" in got
    assert lines(events).count("빨간 불이에요.") == 1


def test_the_wish_of_the_listener_changes(tell):  # noqa: F811
    agent, events, server, screen, ears = tell(seconds=30)
    server.sort = lambda words: "A"
    screen.show(LAMP_RED)
    until(lambda: lines(events))
    assert CHANGED not in asked(server)[-1]
    agent.submit("이제 영어로 말해 줘")
    until(lambda: any("바로 반영" in each["text"] for each in events.of("notice")))
    screen.show(LAMP_BLUE)
    until(lambda: CHANGED in asked(server)[-1] and "- 이제 영어로 말해 줘" in asked(server)[-1])
    assert not events.of("action")
    agent.stop()


def test_the_sorter_knows_what_the_task_can_do():
    text = describe("play", {"goal": "짝수만", "click": False, "keys": [{"key": "space", "when": "an even number"}]})
    assert "짝수만" in text and "cannot click" in text and "press space: an even number" in text
    text = describe("follow", {"situations": [{"name": "left", "when": "faces left", "then": {"action": "key", "text": "a"}},
                                              {"name": "right", "when": "faces right", "say": "오른쪽"}]})
    assert "left: faces left -> press a" in text and "tell the user '오른쪽'" in text
