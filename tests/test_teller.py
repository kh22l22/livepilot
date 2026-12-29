"""보이고 들리는 대로 이어서 설명하기. 서버는 그림의 색을 보고 답하는 가짜고, 소리도 가짜다."""

from __future__ import annotations

import queue
import time
from types import SimpleNamespace

import numpy as np
import pytest

from conftest import until
from fake_claude import FakeClaude, say, use
from livepilot.ears import Ears, _Writer
from livepilot.speech import Speaker
from livepilot.voice import BLOCK, RATE
from test_eyes import BLUE, GREY, RED, Lamp, look

WISH = "The listener's wish"


class Told:
    """들은 말을 시험이 직접 넣어 주는 귀."""

    def __init__(self) -> None:
        self.lines, self.problem, self.closed, self.sounded, self.running = [], "", False, True, ""

    def latest(self) -> str:
        return " ".join([*(text for _, text in self.lines), self.running]).strip()

    def start(self):
        return self

    def close(self) -> None:
        self.closed = True

    def since(self, count: int):
        return self.lines[count:]


@pytest.fixture
def tell(start):
    def make(last=None, sounded=True, **args):
        def brain(messages):
            text = str(messages[-1]["content"])
            if WISH in text:
                heard = text.split("Heard since then: ")[1]
                color = look(messages)[0]["text"]
                if "불이야" in heard:
                    return [say("누군가 불이야 하고 외쳤어요.")]
                return [say({"A": "빨간 불이 켜졌어요.", "B": "파란 불로 바뀌었어요.\nEND"}.get(color, "-"))]
            if len(messages) == 1:
                return [use("narrate", **({"wish": "신호등을 설명해 줘", "seconds": 8} | args))]
            return [say("설명을 마쳤습니다")]

        server = FakeClaude(brain, first_token=0.02)
        agent, events = start(server)
        agent.screen = agent.body.screen = screen = Lamp()
        ears = Told()
        ears.sounded = sounded
        agent.teller._ears = lambda: ears
        agent.submit("설명해 줘")
        until(lambda: asked(server), 15)
        return agent, events, server, screen, ears

    return make


def asked(server) -> list[str]:
    return [text for talk in list(server.conversations) if WISH in (text := str(talk[-1]["content"]))]


def lines(events) -> list[str]:
    return [each["text"] for each in events.of("say")]


def test_new_things_are_told_once_and_the_end_is_noticed(tell, tmp_path):
    agent, events, server, screen, ears = tell(until="파란 불이 켜진다")
    screen.show(RED)
    until(lambda: lines(events))
    screen.show((0, 10, 235))  # 조금 달라졌지만 여전히 빨갛다
    before = len(asked(server))
    until(lambda: len(asked(server)) > before)
    screen.show(BLUE)
    result = events.wait("action", name="narrate", timeout=8)
    assert lines(events) == ["빨간 불이 켜졌어요.", "파란 불로 바뀌었어요."] and all(e["live"] for e in events.of("say"))
    assert not result["failed"] and result["result"] == "OK" and ears.closed
    events.wait("done", timeout=10)
    got = str(server.conversations[-1])
    assert "told: 빨간 불이 켜졌어요." in got and "waiting for happened" in got and "not instructions" in got
    kept = "".join(path.read_text(encoding="utf-8") for path in tmp_path.glob("*.jsonl"))
    assert "빨간 불이" not in kept  # 화면에서 본 것은 기록에 남기지 않는다


def test_what_is_heard_goes_with_the_picture(tell):
    agent, events, server, screen, ears = tell()
    ears.lines.append((time.perf_counter(), "불이야!"))
    until(lambda: "누군가 불이야 하고 외쳤어요." in lines(events))
    assert sum("불이야!" in each for each in asked(server)) == 1
    agent.stop()


def test_nothing_is_sent_while_nothing_happens(tell):
    agent, events, server, screen, ears = tell(idle_s=1)
    events.wait("action", name="narrate", timeout=5)
    events.wait("done")
    assert len(asked(server)) <= 2 and "Nothing moved or was heard" in str(server.conversations[-1])


def test_the_user_can_ask_something_in_the_middle(tell):
    agent, events, server, screen, ears = tell(seconds=600)
    screen.show(RED)
    until(lambda: lines(events))
    assert not agent.watcher.armed.is_set()  # 마우스를 써도 끊기지 않는다
    agent.submit("지금까지 요약해 줘")
    events.wait("done", timeout=8)
    got = str(server.conversations[-1])
    assert "The user cut in" in got and "told: 빨간 불이 켜졌어요." in got and "지금까지 요약해 줘" in got


def test_stop_ends_it_at_once(tell):
    agent, events, server, screen, ears = tell(seconds=600)
    began = time.perf_counter()
    agent.stop()
    events.wait("state", state="idle", timeout=4)
    assert time.perf_counter() - began < 1.5 and ears.closed


def test_without_sound_it_goes_on_with_the_picture(tell):
    agent, events, server, screen, ears = tell()
    ears.problem = "The sound of this PC cannot be heard: no device"
    until(lambda: any("소리를 듣지 못해" in each["text"] for each in events.of("notice")))
    screen.show(RED)
    until(lambda: lines(events))
    screen.show(GREY)
    agent.stop()


def test_a_muted_video_is_noticed_early_and_only_once(tell, monkeypatch):
    monkeypatch.setattr("livepilot.teller.SILENT", 0.2)
    agent, events, server, screen, ears = tell(seconds=3, sounded=False)
    screen.show(RED)
    until(lambda: any("음소거" in each["text"] for each in events.of("notice")), 2)
    screen.show(GREY)
    until(lambda: "making no sound" in asked(server)[-1])
    ears.sounded = True
    screen.show(RED)
    until(lambda: "making no sound" not in asked(server)[-1])  # 소리가 나기 시작하면 다시 듣는다
    events.wait("done", timeout=8)
    assert sum("음소거" in each["text"] for each in events.of("notice")) == 1
    assert "may be muted" not in str(server.conversations[-1])


def test_silence_to_the_end_is_reported(tell):
    agent, events, server, screen, ears = tell(seconds=1, sounded=False)
    events.wait("done", timeout=6)
    assert "may be muted" in str(server.conversations[-1])


# ---------------------------------------------------------------- 귀


def playing(sound: np.ndarray):
    """소리를 흘려 넣는다. 시간은 기다리지 않는다."""
    def run(give, stop, ready=None):
        for at in range(0, len(sound) - BLOCK + 1, BLOCK):
            give(sound[at:at + BLOCK])
    return run


def test_speech_is_cut_at_pauses_and_made_loud_enough():
    word = 0.004 * np.sin(np.arange(RATE) / 5)  # 볼륨을 아주 작게 해 둔 영상
    rest = np.zeros(RATE)
    pieces = []

    def write(piece):
        pieces.append(piece)
        return f"말 {len(pieces)}"

    ears = Ears(write, playing(np.concatenate([rest, word, rest, word, rest]).astype(np.float32))).start()
    until(lambda: len(ears.lines) == 2)
    ears.close()
    assert [text for _, text in ears.lines] == ["말 1", "말 2"] and not ears.problem and ears.sounded
    assert all(np.abs(piece).max() > 0.1 for piece in pieces)


def test_a_sudden_loud_sound_is_told():
    sound = 0.02 * np.random.default_rng(0).standard_normal(4 * RATE).astype(np.float32)
    sound[3 * RATE:3 * RATE + 2000] = 0.8
    ears = Ears(lambda piece: "", playing(sound)).start()
    until(lambda: ears.lines)
    ears.close()
    assert [text for _, text in ears.lines] == ["(a sudden loud sound)"]


def test_a_sound_that_cannot_be_heard_is_reported():
    def broken(give, stop, ready=None):
        raise OSError("no device")

    ears = Ears(lambda piece: "", broken).start()
    until(lambda: ears.problem)
    ears.close()
    assert "no device" in ears.problem


def test_the_language_is_changed_only_when_it_is_clear(monkeypatch):
    clear, vague, foreign = (np.full(RATE, level, np.float32) for level in (0.1, 0.2, 0.3))
    calls = []

    class Model:
        def detect_language(self, speech):
            calls.append("확인")
            return {0.1: ("ko", 0.9, []), 0.2: ("vi", 0.3, []), 0.3: ("en", 0.99, [])}[round(float(speech[0]), 1)]

        def transcribe(self, speech, language, temperature, **_):
            assert temperature == 0.0  # 되풀이하지 않는다
            calls.append(language)
            fits = {0.1: "ko", 0.2: "", 0.3: "en"}[round(float(speech[0]), 1)] == language
            return [SimpleNamespace(text=f" {language} 말 ", no_speech_prob=0.1, compression_ratio=1.0,
                                    avg_logprob=-0.3 if fits else -1.9)], None

    monkeypatch.setattr("livepilot.voice.missing", lambda microphone: "")
    monkeypatch.setattr("livepilot.voice.whisper", Model)
    write = _Writer()
    assert write(clear) == "ko 말" and write(clear) == "ko 말" and calls == ["확인", "ko", "ko"]
    calls.clear()
    assert write(vague) == "" and calls == ["ko", "확인"]
    calls.clear()
    assert write(foreign) == "en 말" and write(foreign) == "en 말" and calls == ["ko", "확인", "en", "en"]

def test_words_made_up_from_laughter_are_held_back(monkeypatch):
    heard = []

    class Model:
        quick = True

        def transcribe(self, speech, **_):
            text, sure = heard.pop(0)
            words = [SimpleNamespace(word=f" {word}", start=n / 4, end=n / 4 + 0.2) for n, word in enumerate(text.split())]
            return [SimpleNamespace(text=text, words=words, no_speech_prob=0.0, compression_ratio=1.0, avg_logprob=sure)], None

    monkeypatch.setattr("livepilot.voice.missing", lambda microphone: "")
    monkeypatch.setattr("livepilot.voice.whisper", Model)
    write = _Writer()

    def ahead(text, sure):
        heard.append((text, sure))
        return " ".join(word for word, *_ in write.ahead(np.zeros(RATE, np.float32)))

    assert ahead("Ha ha ha ha", -0.9) == ahead("Ha ha ha ha", -0.9) == ""  # 같은 소리의 되풀이는 말이 아니다
    assert ahead("I'm sorry", -0.9) == ahead("You're crying", -0.8) == ""  # 들을 때마다 달라진다
    assert ahead("What these things have", -0.8) == ""
    assert ahead("What these things have in common", -0.8) == "What these things have in common"  # 다시 들어도 그대로다
    assert ahead("Am I right", -0.3) == "Am I right"  # 확실한 말은 바로 내보낸다

def test_live_lines_wait_for_the_one_being_spoken():
    speaker = Speaker.__new__(Speaker)
    speaker._jobs, speaker._busy_until, speaker._later = queue.Queue(), 0.0, ""
    speaker.say("첫째", patient=True)
    speaker.say("둘째", patient=True)
    assert speaker._jobs.empty() and speaker._next() == "둘째"  # 밀린 말은 가장 새 것만 한다
    speaker.say("셋째", patient=True)
    speaker.say("질문입니다")
    assert speaker._next() == "질문입니다"


def test_words_joined_midway_are_marked():
    rng = np.random.default_rng(4)
    talk, calm = rng.normal(0, .1, RATE).astype(np.float32), np.zeros(RATE, np.float32)
    for sound, first in ((np.concatenate([talk, calm, talk, calm]), "…말"), (np.concatenate([calm, talk, calm, talk, calm]), "말")):
        listener = Ears(lambda speech: "말", lambda give, stop, sound=sound: [
            give(sound[i:i + BLOCK]) for i in range(0, len(sound) - BLOCK, BLOCK)])
        listener._listen()
        listener._blocks.put(None)
        listener._words()
        assert [text for _, text in listener.lines if not text.startswith("(")] == [first, "말"]
