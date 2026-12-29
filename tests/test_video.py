"""영상 파일 분석. 진짜 영상 파일을 만들어 읽는다. 말을 받아쓰는 모델과 Claude는 가짜다."""

from __future__ import annotations

import base64
import os
import threading
import time
import tkinter as tk
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from conftest import until
from fake_claude import FakeClaude, say, script, use
from livepilot import sound, video, voice
from livepilot.ui import Panel
from make_video import write_avi

RATE = 16_000


@pytest.fixture(scope="module")
def clip(tmp_path_factory):
    """12초. 4초와 8초에 장면이 바뀌고, 6초에 큰 소리가 난다."""
    noise = 0.01 * np.sin(np.arange(12 * RATE) / 20)
    noise[6 * RATE:6 * RATE + 3000] = 0.7
    colors = (40, 40, 200), (40, 200, 40), (200, 40, 40)
    frames = [np.full((180, 320, 3), colors[n // 40], np.uint8) for n in range(120)]
    path = tmp_path_factory.mktemp("영상") / "회의 녹화.avi"
    write_avi(path, frames, 10, noise)
    return path


@pytest.fixture
def spoken():
    """받아쓰기를 대신한다. 몇 번 불렸는지 센다."""
    calls = []

    def write(heard, check):
        calls.append(len(heard) / RATE)
        return [(0.5, 2.0, "안녕하세요"), (7.0, 9.0, "예산은 3억입니다")]

    write.calls = calls
    return write


def pictures(blocks: list[dict]) -> list[np.ndarray]:
    return [cv2.imdecode(np.frombuffer(base64.b64decode(each["source"]["data"]), np.uint8), cv2.IMREAD_COLOR)
            for each in blocks if each["type"] == "image"]


def test_a_video_becomes_pictures_and_text(clip, spoken):
    text, *sheets = video.Study(lambda: None, spoken).look((1280, 720), str(clip))
    assert "0:12.0 long, 320x180" in text["text"] and "[0:00.5] 안녕하세요" in text["text"]
    assert "[0:07.0] 예산은 3억입니다" in text["text"] and "loud moments in the sound: 0:06" in text["text"]
    sheet, = pictures(sheets)
    for channel in range(3):  # 세 장면이 모두 들어 있다
        others = [sheet[..., n].astype(int) for n in range(3) if n != channel]
        assert (sheet[..., channel].astype(int) - np.maximum(*others) > 100).mean() > 0.1


def test_a_second_look_at_a_part_reuses_what_was_heard(clip, spoken):
    study = video.Study(lambda: None, spoken)
    study.look((1280, 720), str(clip))
    text, *sheets = study.look((1280, 720), str(clip), start=6.5, end=8, shots=2)
    assert len(spoken.calls) == 1 and spoken.calls[0] == pytest.approx(12, abs=0.1)
    assert "예산은 3억" in text["text"] and "안녕하세요" not in text["text"] and "picked 2 moments" in text["text"]


def test_many_moments_are_split_over_pictures(clip, spoken):
    blocks = video.Study(lambda: None, spoken).look((1280, 720), str(clip), shots=20, listen=False)
    assert len(pictures(blocks)) == 3 and "안녕" not in blocks[0]["text"] and not spoken.calls


def test_a_tall_video_is_shown_as_large_as_it_fits(tmp_path):
    path = tmp_path / "세로.avi"
    write_avi(path, [np.full((640, 360, 3), n, np.uint8) for n in range(0, 200, 5)], 10)
    sheet, = pictures(video.Study(lambda: None).look((1280, 720), str(path), shots=9))
    assert sheet.shape[0] >= 700 and sheet.shape[1] >= 1000


def test_times_are_right_all_along(tmp_path):
    """토막마다 따로 읽어도 시각이 어긋나지 않는다. 밝기에 시각을 심어 둔다."""
    path = tmp_path / "시각.avi"
    write_avi(path, [np.full((90, 160, 3), n // 2, np.uint8) for n in range(400)], 10)
    film = video.Video(path).scan(0, 40, 160, lambda: None)
    assert len(film.times) > 350 and film.times == sorted(set(film.times))
    shown = [cv2.imdecode(each, cv2.IMREAD_COLOR).mean() for each in film._pictures]
    assert max(abs(light * 0.2 - at) for light, at in zip(shown, film.times)) < 0.45


def test_only_video_files_on_this_pc_are_read(tmp_path):
    (tmp_path / "비밀.txt").write_text("x", encoding="utf-8")
    for path in (r"\\server\share\a.mp4", "//server/a.mp4", "https://a.b/c.mp4", "a.mp4", str(tmp_path / "비밀.txt"),
                 str(tmp_path / "없음.mp4")):
        with pytest.raises(ValueError):
            video.locate(path)


def test_a_broken_file_is_reported(tmp_path):
    path = tmp_path / "깨짐.mp4"
    path.write_bytes(b"not a video" * 100)
    with pytest.raises(ValueError, match="cannot be opened"):
        video.Study(lambda: None).look((1280, 720), str(path))


def test_without_speech_recognition_the_rest_still_works(clip, monkeypatch):
    monkeypatch.setattr(voice, "missing", lambda microphone=True: "설치가 필요합니다")
    text, *sheets = video.Study(lambda: None).look((1280, 720), str(clip))
    assert "설치가 필요합니다" in text["text"] and "loud moments" in text["text"] and sheets


def task(path):
    return FakeClaude(script([use("study_video", path=str(path))], [say("정리했습니다")]))


def test_claude_gets_the_pictures(start, clip, spoken):
    server = FakeClaude(script([use("study_video", path=str(clip), shots=12)], [say("정리했습니다")]))
    agent, events = start(server)
    agent.body.study._write = spoken
    agent.submit(f'"{clip}" 이 영상 정리해 줘')
    result = events.wait("action", name="study_video", timeout=20)
    assert not result["failed"] and result["result"] == "OK"  # 기록에는 영상 내용을 남기지 않는다
    events.wait("done", timeout=20)
    got = str(server.conversations[-1])
    assert "예산은 3억입니다" in got and got.count("'image'") >= 2


def test_a_video_the_user_did_not_name_needs_a_yes(start, clip):
    agent, events = start(task(clip))
    agent.submit("화면에 있는 영상 봐 줘")
    assert "회의 녹화.avi" in events.wait("ask")["question"]
    agent.answer("거부")
    assert events.wait("action", name="study_video")["failed"]


def test_the_user_can_use_the_pc_or_stop_meanwhile(start, clip, monkeypatch):
    going = threading.Event()

    def slow(heard, check):
        going.set()
        for _ in range(400):
            check()
            time.sleep(0.01)
        return []

    agent, events = start(task(clip))
    agent.body.study._write = slow
    agent.submit("회의 녹화 정리해 줘")
    assert going.wait(5) and not agent.watcher.armed.is_set()  # 마우스를 써도 멈추지 않는다
    asked = time.perf_counter()
    agent.stop()
    until(lambda: agent.state == "idle", 3)
    assert time.perf_counter() - asked < 1.5

def test_picking_a_video_writes_the_request_for_the_user():
    root = tk.Tk()
    root.withdraw()
    panel = Panel.__new__(Panel)
    panel.entry, panel._mark_typing = tk.Entry(root), lambda: None
    panel.offer_video("C:/영상/회의 녹화.mp4")
    assert panel.entry.get().startswith('"C:\\영상\\회의 녹화.mp4" ')
    assert panel.entry.selection_get() == panel.entry.get().split('" ')[1]  # 부탁만 골라 두어 바로 고쳐 쓸 수 있다
    root.destroy()


# ---------------------------------------------------------------- 말소리


def test_long_sound_is_cut_where_nobody_speaks():
    heard = np.random.default_rng(0).normal(0, 0.1, 180 * RATE).astype(np.float32)
    calm = (57, 58), (121, 122)
    for a, b in calm:
        heard[a * RATE:b * RATE] = 0
    parts = video.pieces(heard, 3)
    assert parts[0][0] == 0 and parts[-1][1] == len(heard) and all(a[1] == b[0] for a, b in zip(parts, parts[1:]))
    assert all(a <= part[1] / RATE <= b for part, (a, b) in zip(parts, calm))
    assert video.pieces(heard[:30 * RATE], 3) == [(0, 30 * RATE)]


def test_words_keep_their_times_when_the_sound_is_cut(monkeypatch):
    class Said:
        start, end, no_speech_prob, avg_logprob, compression_ratio = 1.0, 2.0, 0.1, -0.2, 0.8
        text = " 네 "

    class Model:
        def transcribe(self, piece, **how):
            return iter([Said()]), None

    monkeypatch.setattr(voice, "whisper", Model)
    monkeypatch.setattr(voice, "LANES", 3)
    lines = video.write_down(np.zeros(150 * RATE, np.float32), lambda: None)
    assert len(lines) == 3 and [line[0] for line in lines] == sorted(line[0] for line in lines)
    assert lines[0] == (1.0, 2.0, "네") and lines[2][0] > 90


def test_sound_windows_cannot_read_is_read_another_way(clip, monkeypatch):
    pytest.importorskip("av")
    first = sound.by_windows(clip, 0, 12, lambda: None)
    monkeypatch.setattr(sound, "by_windows", lambda *_: None)
    second = sound.read(clip, 0, 12, lambda: None)
    assert np.corrcoef(first, second)[0, 1] > 0.98
    late = sound.read(clip, 5.5, 7, lambda: None)
    assert np.argmax(np.abs(late) > 0.4) / RATE == pytest.approx(0.5, abs=0.05)


def test_a_model_already_here_is_opened_without_the_internet(monkeypatch):
    faster_whisper = pytest.importorskip("faster_whisper")
    asked = []

    def model(name, local_files_only=False, **_):
        asked.append(local_files_only)
        if local_files_only and len(asked) == 1:
            raise FileNotFoundError  # 아직 받지 않았다
        return object()

    monkeypatch.setattr(faster_whisper, "WhisperModel", model)
    monkeypatch.setattr(voice, "_on_card", lambda: None)
    for _ in range(2):
        monkeypatch.setattr(voice, "_model", None)
        voice.whisper()
    assert asked == [True, False, True]


def test_the_graphics_card_is_used_only_when_it_really_works(monkeypatch):
    faster_whisper = pytest.importorskip("faster_whisper")
    opened = []

    class Model:
        def __init__(self, name, device, local_files_only=False, **_):
            opened.append((name, device, local_files_only))
            self.device = device

        def transcribe(self, *_, **__):
            if broken and self.device == "cuda":
                raise RuntimeError("CUDA failed")
            return iter([]), None

    monkeypatch.delenv("LIVEPILOT_WHISPER", raising=False)
    monkeypatch.setenv("PATH", os.environ["PATH"])
    monkeypatch.setattr(faster_whisper, "WhisperModel", Model)
    monkeypatch.setattr(voice.importlib.util, "find_spec",
                        lambda name: SimpleNamespace(submodule_search_locations=[name]))
    monkeypatch.setattr(voice.os, "add_dll_directory", lambda folder: None)
    for broken, last in ((False, "cuda"), (True, "cpu")):
        monkeypatch.setattr(voice, "_model", None)
        assert getattr(voice.whisper()._model if last == "cuda" else voice.whisper(), "device") == last
    assert opened[0] == (voice.BIG, "cuda", True)  # 큰 모델을 몰래 내려받지 않는다
    monkeypatch.setenv("LIVEPILOT_WHISPER", "small")
    monkeypatch.setattr(voice, "_model", None)
    assert voice.whisper().device == "cpu"


def test_a_card_that_gives_out_is_replaced_without_losing_words(monkeypatch):
    def said(start):
        return SimpleNamespace(start=start, end=start + 1.0)

    class Broken:
        def transcribe(self, sound, **_):
            def parts():
                yield said(0.0)
                raise RuntimeError("CUDA failed with error out of memory")
            return parts(), None

        def detect_language(self, sound):
            raise RuntimeError("CUDA failed")

    class Spare:
        def transcribe(self, sound, **_):
            return iter([said(0.0), said(1.0), said(2.0)]), None

        def detect_language(self, sound):
            return "ko", 1.0, []

    opened = []
    monkeypatch.setattr(voice, "_on_cpu", lambda: opened.append(1) or Spare())
    card = voice._Card(Broken())
    assert [part.start for part in card.transcribe(None)[0]] == [0.0, 1.0, 2.0]
    assert card.detect_language(None)[0] == "ko" and len(list(card.transcribe(None)[0])) == 3
    assert voice._Card(Broken()).detect_language(None)[0] == "ko" and len(opened) == 2


@pytest.mark.parametrize("text, score, kept", [
    ("감사합니다.", -0.2, True), ("감사합니다.", -0.8, False), ("시청해주셔서 감사합니다.", -0.8, False),
    ("한글자막 by 아무개", -0.1, False), ("이 시각 세계였습니다.", -0.6, False), ("Thank you.", -0.7, False), ("원산지 조작을 실토합니다.", -0.9, True),
    ("도와주셔서 감사합니다 사장님", -0.8, True), ("아무 말", -1.2, False)])
def test_made_up_words_are_left_out(text, score, kept):
    part = SimpleNamespace(text=f" {text} ", avg_logprob=score, no_speech_prob=0.0, compression_ratio=0.8)
    assert voice.trusted(part) == (text if kept else "")


def test_a_missing_microphone_is_said_plainly(monkeypatch):
    sounddevice = pytest.importorskip("sounddevice")

    def none(kind):
        raise sounddevice.PortAudioError("Error querying device -1")

    monkeypatch.setattr(sounddevice, "query_devices", none)
    with pytest.raises(RuntimeError, match="마이크가 없습니다"):
        voice.Voice(lambda *_, **__: None).start()


def test_the_sound_of_the_pc_is_never_taken_for_the_microphone(monkeypatch):
    sounddevice = pytest.importorskip("sounddevice")
    monkeypatch.setattr(sounddevice, "query_devices", lambda kind: {"name": "스테레오 믹스 (Realtek USB Audio)"})
    monkeypatch.setattr(sounddevice, "InputStream", lambda **_: pytest.fail("PC 소리를 마이크로 열었다"))
    with pytest.raises(RuntimeError, match="마이크가 없습니다"):
        voice.Voice(lambda *_, **__: None).start()
    monkeypatch.setattr(sounddevice, "query_devices", lambda kind: {"name": "마이크 (USB)"})
    assert voice.microphone() == "마이크 (USB)"
