"""박수에 반응하기, 말하는 도중에 먼저 보내기, 말이 끝나기 전에 받아쓰기. 소리와 받아쓰기는 가짜다."""

from __future__ import annotations

import asyncio
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from conftest import until
from livepilot import ears, voice
from livepilot.agent import MORE
from livepilot.ears import Ears, clause_end
from livepilot.guard import Target
from livepilot.snap import Snaps
from livepilot.teller import _Captions
from livepilot.voice import BLOCK, RATE, Segmenter, order_end
from fake_claude import FakeClaude, say, script, use
from test_eyes import Lamp
from test_parts import body, screen  # noqa: F401
from test_teller import Told, asked

rng = np.random.default_rng(5)


def hush(seconds: float) -> np.ndarray:
    return rng.normal(0, 0.0005, int(seconds * RATE)).astype(np.float32)


def clap() -> np.ndarray:
    t = np.arange(int(0.2 * RATE)) / RATE
    return (rng.uniform(-0.9, 0.9, len(t)) * np.exp(-t / 0.01)).astype(np.float32)


def talk(seconds: float) -> np.ndarray:
    """낮은 소리가 0.03초에 걸쳐 커져서 이어지는, 말의 모음 같은 소리."""
    t = np.arange(int(seconds * RATE)) / RATE
    return (0.5 * np.sin(2 * np.pi * 220 * t) * np.minimum(1, t / 0.03) * np.minimum(1, (seconds - t) / 0.03)).astype(np.float32)


def blocks(*sounds) -> list[np.ndarray]:
    sound = np.concatenate(sounds)
    return [sound[at:at + BLOCK] for at in range(0, len(sound) - BLOCK + 1, BLOCK)]


# ---------------------------------------------------------------- 박수


def test_claps_are_told_from_speech_and_noise():
    ear = Snaps()
    assert sum(map(ear.feed, blocks(hush(1), clap(), hush(0.5), clap(), hush(0.5)))) == 2
    ear = Snaps()
    assert not any(map(ear.feed, blocks(hush(1), talk(0.08), hush(0.4), talk(1), hush(0.4), talk(0.15), hush(0.4))))
    ear = Snaps()  # 갑자기 켜진 시끄러운 소리는 잦아들지 않는다
    assert not any(map(ear.feed, blocks(hush(1), rng.normal(0, 0.3, RATE).astype(np.float32))))


def played(*moments: float):
    """정한 때(초)마다 박수가 나는 소리를 실제 빠르기로 흘려 넣는다."""
    def source(give, stop, ready=None):
        sound = hush(5)
        for at in moments:
            one = clap()
            sound[int(at * RATE):int(at * RATE) + len(one)] += one
        began = time.perf_counter()
        for n, block in enumerate(blocks(sound)):
            if stop.wait(max(0, began + (n + 1) * BLOCK / RATE - time.perf_counter())):
                return
            give(block)
    return source


def test_every_clap_presses_the_key(body, desk):
    body.microphone = played(0.4, 0.9, 1.4)
    started = time.perf_counter()
    said = body.act("react", {"rules": [{"sound": "microphone", "key": "Right"}], "seconds": 4, "max_count": 3})
    assert "Reacted 3 times" in said and desk.log.count(("key", 0x27)) == 3 == desk.log.count(("key up", 0x27))
    assert 1.4 < time.perf_counter() - started < 1.75


def test_a_clap_played_by_the_pc_clicks(body, desk, monkeypatch):
    monkeypatch.setattr(ears, "capture", played(0.3))
    body.act("react", {"rules": [{"sound": "pc", "click": [640, 360]}], "seconds": 3, "max_count": 1})
    assert desk.clicks() == [(-1279, 721)]


def test_the_microphone_is_never_opened_without_the_user(body, desk):
    with pytest.raises(ValueError, match="Only the user can turn it on"):
        body.act("react", {"rules": [{"sound": "microphone", "key": "Right"}], "seconds": 1})
    body.microphone = played()
    with pytest.raises(ValueError, match="either key or click"):
        body.act("react", {"rules": [{"sound": "microphone", "key": "Right", "click": [1, 1]}], "seconds": 1})


def test_a_clap_never_presses_a_risky_button(body, desk):
    body.inspector = SimpleNamespace(at=lambda x, y: Target(name="결제하기", kind=50000), focused=lambda: Target())
    body.microphone = played(0.3)
    with pytest.raises(PermissionError):
        body.act("react", {"rules": [{"sound": "microphone", "click": [640, 360]}], "seconds": 2})
    assert desk.clicks() == []


def test_turning_the_microphone_off_ends_it(body, desk):
    mic = voice.Voice(lambda *_, **__: None, transcribe=lambda audio: "")
    body.microphone = mic.share
    threading.Timer(0.3, mic.close).start()
    with pytest.raises(ValueError, match="turned the microphone off"):
        body.act("react", {"rules": [{"sound": "microphone", "key": "Right"}], "seconds": 5})
    assert not mic._others


def test_its_own_voice_is_not_a_clap():
    speaking, got = [True], []
    mic = voice.Voice(lambda *_, **__: None, transcribe=lambda audio: "", echo=lambda: speaking[0])
    mic._others.append(got.append)
    mic.hear(hush(0.03))
    speaking[0] = False
    mic.hear(hush(0.03))
    assert len(got) == 1


# ---------------------------------------------------------------- 말하는 도중에


def words(text: str) -> list[voice.Word]:
    return [(word, n * 0.4, n * 0.4 + 0.35) for n, word in enumerate(text.split())]


@pytest.mark.parametrize("now, count", [
    ("메모장 열어 줘 그리고 안녕", 3),
    ("메모장 열어 줘", 0),  # 뒷말이 아직 없다
    ("메모장 열어 줘 그", 0),
    ("메모장 열어 줘 말고 계산기", 0),
    ("메모장 열어 줘 아니 계산기 열어 줘 그리고", 0),
    ("사진 지워 줘 그리고 메모장 열어 줘 그다음", 0),  # 되돌리기 어려운 일
    ("사진 삭제해 줘 그리고 메모장", 0),
    ("창을 닫아 주세요 크롬 열어 줘 그다음에", 6),
])
def test_only_finished_orders_go_ahead(now, count):
    assert order_end(words(now), words(now)) == count
    assert order_end(words(now), []) == 0  # 한 번 들은 것만으로는 보내지 않는다


class Talker:
    """낱말마다 높이가 다른 소리로 말하고, 그 높이를 되짚어 받아쓴다. 낱말 하나가 0.4초다."""

    def __init__(self, text: str):
        self.words = text.split()
        t = np.arange(int(0.4 * RATE)) / RATE
        fade = np.minimum(1, np.minimum(t, 0.4 - t) / 0.01)
        said = [0.4 * fade * np.sin(2 * np.pi * (200 + 40 * n) * t) for n in range(len(self.words))]
        self.sound = np.concatenate([hush(0.5), *said, hush(1)]).astype(np.float32)

    def ahead(self, sound: np.ndarray) -> list[voice.Word]:
        step, places = RATE // 20, {}
        for at in range(0, len(sound) - step + 1, step):
            part = sound[at:at + step]
            if np.sqrt(np.mean(part**2)) > 0.05:
                pitch = np.count_nonzero(np.diff(np.signbit(part))) * 10
                places.setdefault(round((pitch - 200) / 40), []).append(at / RATE)
        return [(self.words[n], heard[0], heard[-1] + 0.05) for n, heard in sorted(places.items())
                if len(heard) >= 4 and 0 <= n < len(self.words)]

    def whole(self, sound: np.ndarray) -> str:
        return " ".join(word for word, *_ in self.ahead(sound))
    def tell(self, **how) -> list[dict]:
        got = []

        def post(kind, **data):
            got.append(data | {"at": mic._clock / RATE - 0.5 - 0.4 * len(self.words)})

        mic = voice.Voice(post, transcribe=self.whole, ahead=self.ahead, **how)
        for block in blocks(self.sound):
            mic.hear(block)
        mic._blocks.put(None)
        mic._blocks.qsize = lambda: 0  # 시험은 소리를 한꺼번에 넣는다
        mic.listen()
        return got


def test_an_order_is_sent_while_the_user_is_still_speaking():
    first, *rest = Talker("메모장 열어 줘 그리고 거기에 안녕이라고 크게 써 줘").tell()
    assert first["text"] == "메모장 열어 줘" and first["at"] < -1 and not first["more"]
    assert [each["text"] for each in rest] == ["그리고 거기에 안녕이라고 크게 써 줘"] and rest[0]["more"]


def test_a_finished_order_does_not_wait_for_the_long_pause():
    (only,) = Talker("볼륨을 조금만 줄여 줘").tell()
    assert only["text"] == "볼륨을 조금만 줄여 줘" and only["at"] < 0.35
    (only,) = Talker("볼륨을 조금만 줄이고 나서").tell()
    assert only["at"] > 0.45  # 끝나지 않은 말은 더 기다린다


def test_stop_is_heard_at_once_and_only_once():
    (only,) = Talker("멈춰").tell(echo=lambda: True)  # 소리로 답하는 중이라도
    assert only["stop"] and only["at"] < 0.35
    first, second = Talker("그만 두고 메모장 열어 줘").tell()[-2:]
    assert first["stop"] and not second["stop"] and second["text"].endswith("메모장 열어 줘")


@pytest.mark.parametrize("text", ["볼륨을 조금만 줄여 줘", "오른쪽 위에다가 조금 크게"])
def test_the_end_of_speech_is_found_in_a_noisy_room(text):
    """소리가 조용해지지 않아도, 받아쓴 말이 더 늘지 않으면 보낸다."""
    talker = Talker(text)
    talker.sound = np.concatenate([talker.sound, hush(2)])
    talker.sound += rng.normal(0, 0.012, len(talker.sound)).astype(np.float32)  # 말소리로 여길 만큼 큰 잡음
    (only,) = talker.tell()
    assert only["text"] == text and only["at"] < 1.6


def test_a_slow_card_still_answers_soon_after_the_last_word():
    """받아쓰기 한 번이 오래 걸려도 소리가 밀리지 않아, 말이 끝나면 바로 보낸다."""
    talker, got = Talker("볼륨을 조금만 줄여 줘"), []
    began, end = time.perf_counter(), 0.5 + 0.4 * 4

    def slow(work):
        return lambda sound: (time.sleep(0.4), work(sound))[1]

    mic = voice.Voice(lambda kind, **data: got.append((data["text"], time.perf_counter() - began - end)),
                      transcribe=slow(talker.whole), ahead=slow(talker.ahead))
    listening = threading.Thread(target=mic.listen)
    listening.start()
    for n, block in enumerate(blocks(talker.sound)):
        time.sleep(max(0, began + (n + 1) * BLOCK / RATE - time.perf_counter()))
        mic.hear(block)
    until(lambda: got)
    mic._blocks.put(None)
    listening.join()
    assert [text for text, _ in got] == ["볼륨을 조금만 줄여 줘"] and got[0][1] < 1.2


@pytest.mark.parametrize("text, cuts", [
    ("메모장 열어 줘", True), ("아니 그거 말고 오른쪽", True), ("다시 그려", True), ("그거 하지 마", True), ("그만", True),
    ("산타 할아버지 오른쪽 위에다가", False), ("그래야죠.", False), ("고맙습니다.", False), ("어 맞는데?", False),
])
def test_only_orders_and_corrections_cut_in(text, cuts):
    assert voice.cuts_in(text) is cuts


def test_murmurs_wait_for_the_next_thought(start):
    """일하는 중에 들린 혼잣말은 하던 판단을 끊지 않고, 다음 판단 때 함께 전한다."""
    server = FakeClaude(script([use("key", text="a")], [say("끝")]), first_token=0.4)
    agent, events = start(server)
    agent.submit("눌러 줘")
    until(lambda: server.conversations, 20)
    agent.submit("어 맞는데", gentle=True)
    events.wait("done", timeout=20)
    assert len(server.conversations) == 2 and "어 맞는데" in str(server.conversations[1])
    assert not any(each["failed"] for each in events.of("action"))


def test_a_murmur_at_the_end_does_not_hide_the_report(start):
    server = FakeClaude(script([say("다 그렸습니다.")], [say("맛있었겠네요.")]), first_token=0.4)
    agent, events = start(server)
    agent.submit("그려 줘")
    until(lambda: server.conversations, 20)
    agent.submit("어제 그 식당 맛있었어", gentle=True)
    assert events.wait("done", timeout=20)["text"] == "다 그렸습니다.\n\n맛있었겠네요."
    agent.submit("또 그려 줘")
    until(lambda: len(events.of("done")) == 2, 20)
    assert "다 그렸습니다" not in events.of("done")[1]["text"]


def test_a_murmur_does_not_start_the_work_again_after_a_stop(start):
    server = FakeClaude(lambda messages: [say("끝")], first_token=1.5)
    agent, events = start(server)
    agent.submit("눌러 줘")
    until(lambda: server.conversations, 20)
    agent.submit("어 맞는데", gentle=True)
    time.sleep(0.1)
    agent.stop()
    events.wait("state", state="idle")
    time.sleep(0.4)
    assert agent.state == "idle" and [each["state"] for each in events.of("state")].count("running") == 1


def test_an_added_order_reaches_the_model_as_an_addition(start):
    server = FakeClaude(lambda messages: [say("네")], first_token=0.4)
    agent, events = start(server)
    agent.submit("메모장 열어 줘")
    time.sleep(0.1)
    agent.submit("그리고 안녕이라고 써 줘", more=True)
    events.wait("done", timeout=8)
    assert MORE + "그리고 안녕이라고 써 줘" in str(server.conversations[-1])
    assert [each["text"] for each in events.of("user")] == ["메모장 열어 줘", "그리고 안녕이라고 써 줘"]


# ---------------------------------------------------------------- 말이 끝나기 전에 받아쓰기


@pytest.mark.parametrize("now, count", [
    ("회의를 지금 시작하겠습니다 지난주", 3),
    ("회의를 시작하겠습니다", 0),
    ("이층 회의실에서 합니다", 0),
    ("노란 선 안쪽으로만 다녀 주세요", 0),
    ("비가 아주 많이 오고 바람도 세게 불었지만 우리는", 7),
])
def test_running_speech_is_cut_only_at_the_end_of_a_clause(now, count):
    assert clause_end(words(now), words(now)) == count and clause_end(words(now), []) == 0


def test_sentences_come_out_before_the_pause_and_nothing_is_lost():
    text = "회의를 지금부터 시작하겠습니다 지난주 창고에서 상자가 떨어졌습니다 그래서 선반을 바꿉니다"
    talker, seen = Talker(text), []

    class Writer:
        quick = True

        def ahead(self, sound):
            return talker.ahead(sound)

        def __call__(self, sound):
            return talker.whole(sound)

    def source(give, stop, ready=None):
        clean = np.where(np.abs(talker.sound) > 0.003, talker.sound, 0).astype(np.float32)  # 작은 소리는 크게 키워서 듣는다
        for block in blocks(np.zeros(RATE // 2, np.float32), clean):
            give(block)
            time.sleep(0.003)
            seen.append((len(listener.lines), listener.running))

    listener = Ears(Writer(), source).start()
    until(lambda: listener.lines and listener.lines[-1][1].endswith("바꿉니다"))
    assert " ".join(line for _, line in listener.lines) == text
    listener.close()
    assert not listener.problem and len(listener.lines) == 3 and listener.running == ""
    speaking = seen[:int((1 + 0.4 * 9) * RATE / BLOCK)]
    assert speaking[-1][0] >= 2 and any("창고에서" in running for _, running in speaking)


def test_words_still_being_said_at_the_end_are_kept():
    listener = Ears(lambda sound: "", lambda give, stop: stop.wait(5)).start()
    listener.running = "이들 중에서 가장"
    listener.close()
    assert [text for _, text in listener.lines] == ["이들 중에서 가장…"] and listener.running == ""


def test_captions_grow_with_the_speech_and_go_away(monkeypatch):
    now = [100.0]
    monkeypatch.setattr("livepilot.teller.time.perf_counter", lambda: now[0])
    listener, shown = Ears(lambda sound: ""), _Captions()
    listener.running = "안녕"
    assert shown.news(listener) == "안녕" and shown.news(listener) is None
    listener.lines, listener.running = [(0, "안녕하세요."), (0, "(a sudden loud sound)")], "오늘은"
    assert shown.news(listener) == "안녕하세요. 오늘은"
    listener.running = "아주 긴 말 " * 30
    assert len(shown.news(listener)) <= 80
    now[0] += 5
    assert shown.news(listener) == "" and shown.news(listener) is None


def test_captions_alone_never_ask_the_model(start):
    def brain(messages):
        if len(messages) == 1:
            return [use("narrate", wish="자막", captions=True, tell=False, seconds=2)]
        return [say("끝났습니다")]

    server, listener = FakeClaude(brain, first_token=0.02), Told()
    agent, events = start(server)
    agent.screen = agent.body.screen = Lamp()
    agent.teller._ears = lambda: listener
    listener.running = "안녕하세요"
    agent.submit("자막 띄워 줘")
    events.wait("caption", text="안녕하세요")
    listener.lines, listener.running = [(time.perf_counter(), "안녕하세요 여러분")], ""
    events.wait("caption", text="안녕하세요 여러분")
    events.wait("done", timeout=6)
    assert events.of("caption")[-1]["text"] == "" and not events.of("say") and not asked(server)
    got = str(server.conversations[-1])
    assert "Showed what was said as captions" in got and "heard: 안녕하세요 여러분" in got

def test_captions_need_something_to_do(start):
    agent, _ = start(FakeClaude(lambda messages: [say("네")]))
    with pytest.raises(ValueError, match="nothing to do"):
        asyncio.run(agent.teller.narrate("자막", tell=False))