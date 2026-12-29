"""소리의 종류를 알아듣고 반응하기. 점수를 매기는 모델은 대부분 가짜다."""

from __future__ import annotations

import time

import numpy as np
import pytest

from livepilot import ears, kinds
from livepilot.kinds import HOP, KINDS, RATE, Kinds, spans
from livepilot.teller import _Captions
from livepilot.video import Study
from fake_claude import FakeClaude, say, use
from test_early import blocks, hush, talk
from test_eyes import Lamp
from test_parts import body, screen  # noqa: F401
from test_teller import asked

NAMES = list(KINDS)


def scores(**given) -> np.ndarray:
    return np.array([given.get(name, 0.0) for name in NAMES])


def by_pitch(sound: np.ndarray) -> np.ndarray:
    """1 kHz는 웃음, 2 kHz는 사이렌으로 듣는 가짜 모델. 마지막 0.5초만 듣는다."""
    part = sound[-RATE // 2:]
    if np.sqrt(np.mean(part**2)) < 0.02:
        return scores()
    pitch = np.argmax(np.abs(np.fft.rfft(part))) * RATE / len(part)
    return scores(laughter=0.9 * (800 < pitch < 1200), siren=0.9 * (1700 < pitch < 2300))


def tone(pitch: int, seconds: float) -> np.ndarray:
    return (0.3 * np.sin(2 * np.pi * pitch * np.arange(int(seconds * RATE)) / RATE)).astype(np.float32)


def test_a_sound_counts_once_until_it_is_gone():
    ear = Kinds(by_pitch)
    ends = [ear.step(each)[0] for each in [scores(dog=0.3), scores(), scores(dog=0.3), scores(dog=0.3), scores(dog=0.3),
                                           *[scores()] * 3, scores(dog=0.9), *[scores()] * 6, scores(dog=0.7)]]
    assert [n for n, begun in enumerate(ends) if begun] == [3, 15]  # 한 번은 흘려듣고, 잠깐 끊긴 것은 이어진 것으로 본다


def test_a_new_burst_counts_before_the_old_one_is_gone():
    def bursts(*levels):
        ear, count = Kinds(by_pitch), 0
        for level in levels:
            count += len(ear.step(scores(laughter=level))[0] + ear.again(scores(laughter=level)))
        return count

    assert bursts(*[0.6] * 9, 0.05, 0.05, *[0.5] * 3) == 2  # 잦아들었다가 또 터졌다
    assert bursts(*[0.6] * 9, 0.3, 0.3, *[0.6] * 3) == 1  # 조금 작아졌을 뿐이다
    assert bursts(0.6, 0.6, 0.05, 0.6, 0.6, 0.6) == 1  # 막 시작된 소리의 흔들림이다


def test_kinds_that_score_easily_need_more():
    assert Kinds(by_pitch).step(scores(music=0.7, siren=0.7))[0] == ["siren"]
    assert Kinds(by_pitch).step(scores(music=0.95))[0] == ["music"]


def test_only_the_wanted_kind_is_told():
    sound = blocks(hush(1), tone(1000, 1), hush(2), tone(2000, 1), hush(1))
    ear = Kinds(by_pitch)
    assert [name for block in sound for name in ear.feed(block)] == ["laughter", "siren"]
    ear = Kinds(by_pitch, "siren")
    assert [name for block in sound for name in ear.feed(block)] == ["siren"]
    with pytest.raises(ValueError, match="It knows applause"):
        Kinds(by_pitch, "unicorn")


def test_silence_never_reaches_the_model():
    ear = Kinds(lambda sound: pytest.fail("조용한데 물었다"))
    assert not any(map(ear.feed, blocks(np.zeros(3 * RATE, np.float32))))


def slowly(*sounds):
    def source(give, stop, ready=None):
        began = time.perf_counter()
        for n, block in enumerate(blocks(*sounds)):
            if stop.wait(max(0, began + (n + 1) * len(block) / RATE - time.perf_counter())):
                return
            give(block)
        stop.wait(5)
    return source


def test_laughter_presses_a_key_and_a_siren_does_not(body, desk, monkeypatch):
    monkeypatch.setattr(kinds, "judge", lambda: by_pitch)
    body.microphone = slowly(hush(0.3), tone(2000, 0.6), hush(0.3), tone(1000, 0.6), hush(0.5))
    said = body.act("react", {"rules": [{"sound": "microphone", "kind": "laughter", "key": "Right"}], "seconds": 4, "max_count": 1})
    assert "Reacted 1 times" in said and desk.log.count(("key", 0x27)) == 1


def test_waiting_for_a_sound_touches_nothing(body, desk, monkeypatch):
    monkeypatch.setattr(kinds, "judge", lambda: by_pitch)
    monkeypatch.setattr(ears, "capture", slowly(hush(0.3), tone(2000, 1)))
    started = time.perf_counter()
    said = body.act("react", {"rules": [{"sound": "pc", "kind": "siren"}], "seconds": 5, "max_count": 1})
    assert "max_count reached" in said and time.perf_counter() - started < 1.5 and not desk.log


def test_without_the_model_the_user_is_told_how_to_get_it(body, desk):
    body.microphone = slowly(hush(1))
    with pytest.raises(ValueError, match="guide.md"):
        body.act("react", {"rules": [{"sound": "microphone", "kind": "dog", "key": "Right"}], "seconds": 1})


def test_kinds_of_sound_reach_the_narrator_but_not_the_captions(start):
    def brain(messages):
        if len(messages) == 1:
            return [use("narrate", wish="들리는 것", seconds=2.5, captions=True)]
        return [say("끝났습니다")]

    server = FakeClaude(brain, first_token=0.02)
    agent, events = start(server)
    agent.screen = agent.body.screen = Lamp()
    agent.teller._ears = lambda: ears.Ears(lambda speech: "", slowly(hush(0.3), tone(1000, 1)), Kinds(by_pitch).feed)
    agent.submit("들려 줘")
    events.wait("done", timeout=8)
    assert any("(sound: laughter)" in str(each) for each in asked(server))
    assert not any(each["text"] for each in events.of("caption"))


def test_a_long_sound_track_is_told_in_spans():
    sound = np.concatenate([hush(5), tone(1000, 6), hush(10), tone(2000, 4)]).astype(np.float32)
    (a, b, first), (c, d, second) = spans(by_pitch, sound, lambda: None)
    assert (first, second) == ("laughter", "siren")
    assert abs(a - 5) <= 2 and abs(b - 11) <= 2 and abs(c - 21) <= 2 and abs(d - 25) <= 2


def test_the_report_on_a_video_names_the_sounds():
    text = Study._report([], [], [(3.0, 9.0, "music")] * 70, "", 0)
    assert "music 0:03.0-0:09.0" in text and "and 10 more" in text and "sometimes wrong" in text


def test_the_real_model_if_it_is_here():
    if not (found := kinds.find()):
        pytest.skip("소리를 구별하는 모델을 내려받지 않았습니다")
    judge = kinds.Judge(*found)
    ear = Kinds(judge)
    alarm = np.concatenate([np.concatenate([tone(2800, 0.12), np.zeros(int(0.12 * RATE), np.float32)]) for _ in range(12)])
    heard = [name for block in blocks(hush(1), alarm, hush(1)) for name in ear.feed(block)]
    assert "alarm" in heard and not {"laughter", "dog", "rain", "applause"} & set(heard)
    ear = Kinds(judge)
    assert not [name for block in blocks(hush(4)) for name in ear.feed(block)]