"""말하는 도중에 옮기는 자막. 서버도 귀도 가짜라서, 번역이 맞는지는 여기서 알 수 없다."""

from __future__ import annotations

import re
import time

import pytest

from conftest import until
from fake_claude import FakeClaude, say, use
from livepilot.interpret import Interpreter, sentences
from test_eyes import Lamp
from test_teller import Told


SENTENCE = "This sentence, "


def asked(server) -> list[str]:
    return [text for talk in list(server.conversations) if SENTENCE in (text := str(talk[-1]["content"][-1].get("text")))
            and "OK." not in text]


@pytest.fixture
def show(start):
    def make(delay=lambda text: 0.0, **args):
        def brain(messages):
            text = str(messages[-1]["content"][-1].get("text", ""))
            if SENTENCE in text:
                words = text.split(SENTENCE)[1].split(": ", 1)[1]
                time.sleep(delay(words))
                return [say(f"<{words}>")]
            if len(messages) == 1:
                return [use("narrate", **({"wish": "한국어 자막", "seconds": 60, "tell": False, "translate": "Korean"} | args))]
            return [say("마쳤습니다")]

        server = FakeClaude(brain, first_token=0.02)
        agent, events = start(server)
        agent.screen = agent.body.screen = Lamp()
        ears = Told()
        agent.teller._ears = lambda: ears
        agent.submit("자막 띄워 줘")
        until(lambda: any("자막" in each["text"] for each in events.of("notice")), 15)
        return agent, events, server, ears

    return make


def captions(events) -> list[str]:
    return [each["text"] for each in events.of("caption")]


def test_the_translation_appears_before_the_sentence_ends(show):
    agent, events, server, ears = show()
    ears.running = "the river rises"
    until(lambda: "<the river rises>" in captions(events), 15)
    ears.running = "the river rises very fast"
    until(lambda: "<the river rises very fast>" in captions(events))
    assert "On the screen for this sentence so far: <the river rises>" in asked(server)[-1]
    ears.lines.append((time.perf_counter(), "The river rises very fast."))
    ears.running = ""
    until(lambda: captions(events)[-1] == "<The river rises very fast.>")
    ears.running = "leave now please"
    until(lambda: "<leave now please>" in captions(events)[-1])
    assert "leave it out: The river rises very fast." in asked(server)[-1] and "still going on: leave" in asked(server)[-1]
    agent.stop()
    events.wait("state", state="idle", timeout=6)
    assert ears.closed and captions(events)[-1] == ""
    assert "한국어" not in captions(events) and any("한국어로 옮겨" in each["text"] for each in events.of("notice"))


def test_an_older_answer_never_replaces_a_newer_one(show):
    agent, events, server, ears = show(delay=lambda words: 1.0 if words == "one two" else 0.0)
    ears.running = "one two"
    until(lambda: asked(server))
    ears.running = "one two three"
    until(lambda: "<one two three>" in captions(events))
    time.sleep(1.0)
    assert "<one two>" not in captions(events)
    agent.stop()


def test_nothing_is_asked_twice_or_for_a_single_word(show):
    agent, events, server, ears = show()
    ears.running = "well"
    time.sleep(0.6)
    assert not asked(server)
    ears.lines += [(0.0, "(sound: music)"), (0.0, "Hello there.")]
    ears.running = ""
    until(lambda: "<Hello there.>" in captions(events))
    time.sleep(0.6)
    assert len(asked(server)) == 1
    agent.stop()


def test_a_finished_sentence_is_translated_once_more(show):
    """끝난 줄 모르고 옮긴 번역은 중간에서 멈춰 있을 수 있다."""
    agent, events, server, ears = show()
    ears.running = "Hello there."
    until(lambda: len(asked(server)) == 1)
    ears.lines, ears.running = [(0.0, "Hello there.")], ""
    until(lambda: len(asked(server)) == 2)
    assert "complete: Hello there." in asked(server)[-1]
    agent.stop()


def test_each_sentence_has_its_own_line():
    words = Interpreter.__new__(Interpreter)
    words._shown = {0: (0.0, "Old."), 1: (1.0, "Short one."), 2: (2.0, "The next one is still being")}
    assert words.latest() == "Short one.\nThe next one is still being"


def test_words_that_need_the_next_ones_are_held_back(show):
    """끊긴 "from their"를 그대로 물으면 모델이 뒷말을 지어낸다."""
    agent, events, server, ears = show()
    ears.running = "They rescued 12 people from their"
    until(lambda: asked(server))
    assert asked(server)[-1].endswith("still going on: They rescued 12 people")
    ears.running = "They rescued 12 people."  # 덧붙은 마침표는 새 말이 아니다
    time.sleep(0.6)
    assert len(asked(server)) == 1
    ears.running = "They rescued 12 people from their cars"
    until(lambda: asked(server)[-1].endswith("from their cars"))
    agent.stop()


@pytest.mark.parametrize("arrived", [True, False])
def test_a_good_translation_is_left_alone_at_the_end(show, monkeypatch, arrived):
    """끝난 때에 답이 이미 왔든 아직 오는 중이든 다시 묻지 않는다."""
    agent, events, server, ears = show(delay=lambda words: 0.0 if arrived else 0.4)
    monkeypatch.setattr("livepilot.interpret.CLOSED", re.compile(">$"))  # 가짜 서버의 번역은 늘 >로 끝난다
    ears.running = "Hello there"
    until(lambda: "<Hello there>" in captions(events) if arrived else asked(server))
    ears.lines, ears.running = [(0.0, "Hello there.")], ""
    time.sleep(0.9)
    assert len(asked(server)) == 1 and "<Hello there>" in captions(events)
    agent.stop()


def test_the_report_says_that_it_was_translated(show):
    agent, events, server, ears = show(seconds=1)
    ears.lines.append((time.perf_counter(), "Hello there."))
    events.wait("done", timeout=8)
    got = str(server.conversations[-1])
    assert "captions in Korean, translated while it was said" in got and "heard: Hello there." in got


def test_a_broken_connection_ends_it_with_a_reason(show, monkeypatch):
    async def broken(self, *_):
        raise RuntimeError("한도를 다 썼습니다")

    monkeypatch.setattr(Interpreter, "_translate", broken)
    agent, events, server, ears = show()
    ears.running = "the river rises"
    result = events.wait("action", name="narrate", timeout=5)
    assert result["failed"] and "한도를 다 썼습니다" in result["result"] and ears.closed


def test_a_capital_letter_after_a_pause_begins_a_sentence():
    ears = Told()
    ears.lines, ears.running = [(0, "the bridge has to be inspected first"), (1, "Trains are running")], "I think"
    assert sentences(ears) == [("the bridge has to be inspected first", True), ("Trains are running I think", False)]
    ears.running = "But expect delays"
    assert sentences(ears)[1:] == [("Trains are running", True), ("But expect delays", False)]
    for unfinished in ("What they have in common is that", "If you live here,"):  # 쉬었어도 말이 더 온다
        ears.lines, ears.running = [(0, unfinished)], "The kids"
        assert sentences(ears) == [(f"{unfinished} The kids", False)]
    ears.lines = [(0, "What they have in common is that...")]  # 받아쓰기가 점을 붙여도 마찬가지다
    assert sentences(ears) == [("What they have in common is that The kids", False)]
    for finished in ("I have been waiting for that.", "Well, maybe not..."):
        ears.lines = [(0, finished)]
        assert sentences(ears) == [(finished, True), ("The kids", False)]


def test_pieces_are_joined_into_sentences():
    ears = Told()
    ears.lines = [(0, "When it rains,"), (1, "(sound: rain)"), (2, "stay inside."), (3, "Then")]
    ears.running = "call me"
    assert sentences(ears) == [("When it rains, stay inside.", True), ("Then call me", False)]
    ears.lines = [(0, "word " * 30), (1, "more")]
    assert [whole for _, whole in sentences(ears)] == [True, False]
