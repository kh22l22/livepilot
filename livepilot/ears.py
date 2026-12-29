"""PC에서 나는 소리를 듣고 그 자리에서 글로 바꾼다. 마이크는 듣지 않는다.

LivePilot이 직접 말하는 소리는 Windows가 빼 준다. 그러지 않으면 자기 설명을 다시 듣고 설명하게 된다.
소리는 이 PC에서만 글로 바뀌고 저장하지 않는다.
"""

from __future__ import annotations

import ctypes
import os
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from ctypes import POINTER, byref, c_longlong, c_ubyte, c_uint32, c_ulonglong, c_void_p, c_wchar_p

import numpy as np
from comtypes import GUID

from .sound import RATE, _Thing, _to
from . import kinds, voice
from .voice import BLOCK, Segmenter, Word, _text, agreed, calmest

SHARED, LOOPBACK, CONVERT, SMOOTH = 0, 0x00020000, 0x80000000, 0x08000000
PAUSE = 0.35  # 이만큼(초) 말이 끊기면 그때까지의 말을 글로 바꾼다
LONGEST = 6.0  # 쉬지 않고 이어지는 말도 이만큼마다 끊어 바꾼다
EVERY = 0.4  # 그래픽카드로 받아쓸 때, 이어지는 말을 이 간격(초)으로 미리 써 본다
DOUBT, STEADY = -0.7, 3  # 이어지는 말의 확신이 이보다 낮으면, 서로 다른 낱말이 이만큼 두 번 똑같이 들려야 내보낸다
SENTENCE = re.compile(r"([.?!。？！]|니다|[었았했였겠있없는한된이]다|[어아해세네예에지]요|죠|니까)$")  # 문장이 끝난 것으로 보는 낱말
CLAUSE = re.compile(r"(,|지만|[는은한인던]데|[하되이았었했였]고|으며|하며|면서|거든)$")  # 길어진 말이면 여기서도 끊는다
RECHECK = 15.0  # 어느 나라 말인지 이만큼(초)마다, 또는 못 알아들었을 때 다시 확인한다
SURE, LIKELY = 0.8, 0.6  # 다른 언어로 바꾸는 기준. 못 알아들었을 때는 이만큼만 비슷해도 그 언어로 써 본다
CLIENT, CAPTURE = GUID("{1CB9AD4C-DBFA-4C32-B178-C2F568A703B2}"), GUID("{C8ADBD64-E71E-48A0-A4DE-185C395CD317}")


class _Opened:
    """소리를 듣는 자리가 열렸다고 Windows가 알려 줄 개체. 함수 네 개짜리 COM 개체를 직접 만든다."""

    KNOWN = {str(GUID(name)) for name in ("{00000000-0000-0000-C000-000000000046}",  # IUnknown
                                          "{41D949AB-9862-444A-80F6-C261334DA5EB}",  # 다 열렸을 때 부를 개체
                                          "{94EA2B94-E9CC-49E0-C0FF-EE64CA8F5B90}")}  # 어느 스레드에서 불러도 된다

    def __init__(self) -> None:
        self.done = threading.Event()
        ask = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, POINTER(GUID), POINTER(c_void_p))(self._query)
        count = ctypes.WINFUNCTYPE(c_uint32, c_void_p)(lambda _: 1)  # 수명은 파이썬이 맡는다
        call = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, c_void_p)(self._completed)
        self._kept = ask, count, call
        self._table = (c_void_p * 4)(*(ctypes.cast(each, c_void_p) for each in (ask, count, count, call)))
        self._body = c_void_p(ctypes.addressof(self._table))
        self.at = c_void_p(ctypes.addressof(self._body))

    def _query(self, _, name, out) -> int:
        fits = str(name.contents) in self.KNOWN
        out[0] = self.at.value if fits else None
        return 0 if fits else -2147467262  # E_NOINTERFACE

    def _completed(self, _, __) -> int:
        self.done.set()
        return 0


_handlers: deque[_Opened] = deque(maxlen=8)  # Windows가 늦게 놓을 수 있어, 다 쓴 뒤에도 한동안 남겨 둔다


class _Params(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_int), ("process", c_uint32), ("mode", ctypes.c_int)]


class _Blob(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_ushort), ("spare", ctypes.c_ushort * 3), ("size", c_uint32), ("data", c_void_p)]


class _Format(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("tag", ctypes.c_ushort), ("channels", ctypes.c_ushort), ("rate", c_uint32), ("bytes", c_uint32),
                ("align", ctypes.c_ushort), ("bits", ctypes.c_ushort), ("extra", ctypes.c_ushort)]


def capture(give: Callable[[np.ndarray], None], stop: threading.Event, ready: Callable[[], None] = lambda: None) -> None:
    """`stop`까지 PC에서 나는 소리를 30 ms씩 넘긴다. 아무 소리도 없는 동안에는 조용한 소리를 넘긴다."""
    ole = ctypes.windll.ole32
    entered = ole.CoInitializeEx(None, 0) in (0, 1)
    try:
        with _Thing() as operation, _Thing() as client, _Thing() as capturer:
            _open(operation, client)
            form = _Format(3, 1, RATE, RATE * 4, 4, 32, 0)  # 32비트 실수, 한 갈래
            client.call(3, SHARED, LOOPBACK | CONVERT | SMOOTH, c_longlong(2_000_000), c_longlong(0), _to(form), c_void_p())
            client.call(14, _to(CAPTURE), _to(capturer.at))
            client.call(10)
            ready()
            try:
                _pump(capturer, give, stop)
            finally:
                client.call(11)
    finally:
        if entered:
            ole.CoUninitialize()


def _open(operation: _Thing, client: _Thing) -> None:
    """이 프로그램이 내는 소리만 뺀 나머지를 듣는 자리를 연다."""
    params = _Params(1, os.getpid(), 1)
    blob = _Blob(kind=65, size=ctypes.sizeof(params), data=ctypes.addressof(params))
    handler = _Opened()
    _handlers.append(handler)
    activate = ctypes.WinDLL("mmdevapi").ActivateAudioInterfaceAsync
    activate.argtypes, activate.restype = [c_wchar_p, c_void_p, c_void_p, c_void_p, c_void_p], ctypes.HRESULT
    activate("VAD\\Process_Loopback", byref(CLIENT), byref(blob), handler.at, byref(operation.at))
    if not handler.done.wait(5):
        raise OSError("Windows did not open the sound of this PC.")
    result = ctypes.c_long()
    operation.call(3, _to(result), _to(client.at))
    if result.value < 0:
        raise OSError(f"Windows refused to share the sound of this PC (0x{result.value & 0xFFFFFFFF:08X}).")


def _pump(capturer: _Thing, give: Callable[[np.ndarray], None], stop: threading.Event) -> None:
    kept, given, began = np.zeros(0, np.float32), 0, time.perf_counter()
    while not stop.wait(0.01):
        size = c_uint32()
        while capturer.call(5, _to(size)) is None and size.value:
            data, frames, flags, place, clock = POINTER(c_ubyte)(), c_uint32(), c_uint32(), c_ulonglong(), c_ulonglong()
            capturer.call(3, _to(data), _to(frames), _to(flags), _to(place), _to(clock))
            part = np.zeros(frames.value, np.float32)
            if not flags.value & 0x2:  # 조용하다는 표시가 없으면
                ctypes.memmove(part.ctypes.data, data, frames.value * 4)
            capturer.call(4, frames.value)
            kept = np.concatenate([kept, part])
        # 재생되는 것이 없으면 Windows가 아무것도 주지 않는다. 말이 끝난 줄 알 수 있게 흐른 시간만큼 채운다.
        behind = int((time.perf_counter() - began - 0.1) * RATE) - given - len(kept)
        if behind > 0:
            kept = np.concatenate([kept, np.zeros(behind, np.float32)])
        while len(kept) >= BLOCK:
            give(kept[:BLOCK])
            kept, given = kept[BLOCK:], given + BLOCK


class Ears:
    """들은 말과 갑자기 큰 소리를 시각과 함께 모은다. 시각은 `time.perf_counter()` 기준이다."""

    def __init__(self, transcribe: Callable[[np.ndarray], str] | None = None, listen: Callable[..., None] = capture,
                 kind: Callable[[np.ndarray], list[str]] | None = None):
        """`kind`는 소리 토막을 받아 막 시작된 소리의 갈래를 돌려준다."""
        self.problem = ""
        self._kind = kind
        self.sounded = False  # 이 PC에서 무슨 소리든 난 적이 있는가
        self.lines: list[tuple[float, str]] = []  # 소리가 시작된 때와 들은 말
        self.running = ""  # 아직 끝나지 않은 말. 뒤쪽은 바뀔 수 있다
        self._told = 0  # 이어지는 말에서 어디까지 이미 `lines`에 넣었는가(들은 길이)
        self._writing = threading.Lock()
        self._transcribe, self._capture = transcribe, listen
        self._blocks: queue.Queue = queue.Queue()
        self._stop = threading.Event()
        self._threads = [threading.Thread(target=run, name=name, daemon=True)
                         for name, run in (("ears", self._listen), ("ears-words", self._words))]

    def start(self) -> Ears:
        for thread in self._threads:
            thread.start()
        return self

    def close(self) -> None:
        self._stop.set()
        self._blocks.put(None)
        for thread in self._threads:
            thread.join(3)
        if self.running:  # 듣기를 그칠 때 아직 이어지던 말도 기록에는 남긴다
            self._add(time.perf_counter(), self.running + "…", "")

    def since(self, count: int) -> list[tuple[float, str]]:
        return self.lines[count:]

    def latest(self) -> str:
        """막 들은 말. 아직 끝나지 않은 말까지 붙인다."""
        with self._writing:
            return " ".join([*(text for _, text in self.lines[-4:] if not text.startswith("(")), self.running]).strip()

    def _add(self, at: float, text: str, running: str) -> None:
        with self._writing:
            if text:
                self.lines.append((at, text))
            self.running = running

    # ------------------------------------------------------------ 스레드

    def _listen(self) -> None:
        cutter, usual, last_bang, loudest = Segmenter(PAUSE, LONGEST), deque(maxlen=100), 0.0, 0.0
        given = looked = 0

        def give(block: np.ndarray) -> None:
            nonlocal last_bang, loudest, given, looked
            if cutter.speech and (done := self._told - (given - cutter.left)) >= BLOCK:
                cutter.drop(done)
            given += len(block)
            now, level = time.perf_counter(), float(np.sqrt(np.mean(block**2)))
            self.sounded = self.sounded or level > 1e-6
            for name in self._kind(block) if self._kind else ():
                self.lines.append((now, f"(sound: {name})"))
            block = block * min(30.0, 0.2 / max(loudest, level, 1e-6))  # 볼륨을 작게 해 둔 영상도 알아듣게 키운다
            bang = level > max(6 * float(np.median(usual or [0])), 2.5 * loudest, 0.3)
            loudest = max(loudest * 0.999, level)
            if bang and now - last_bang > 1.5:
                last_bang = now
                self.lines.append((now, "(a sudden loud sound)"))
            usual.append(level)
            if (speech := cutter.feed(block)) is not None:
                behind = len(speech) + cutter.left
                self._blocks.put((now - behind / RATE, given - behind, speech, True))
                looked = given
            elif (cutter.speech and given - looked >= EVERY * RATE and self._blocks.empty()
                  and getattr(self._transcribe, "quick", False)):
                looked, behind = given, cutter.left
                self._blocks.put((now - behind / RATE, given - behind, np.concatenate(cutter.speech), False))

        try:
            self._capture(give, self._stop)
        except Exception as error:
            self.problem = f"The sound of this PC cannot be heard: {error}"

    def _words(self) -> None:
        before, seen = [], 0  # 이어지는 말을 지난번에 받아쓴 것과, 그때 들은 데까지의 길이
        try:
            if self._transcribe is None:
                self._transcribe = _Writer()
            while (piece := self._blocks.get()) is not None and not self._stop.is_set():
                at, start, speech, whole = piece
                joined = "…" * (start < RATE // 2 and self._told <= start)  # 듣기 시작했을 때 이미 말하던 중이면 앞이 잘렸다
                skip = max(0, self._told - start)
                at, start, speech = at + skip / RATE, start + skip, speech[skip:]
                if whole:
                    text = self._transcribe(speech).strip() if not skip or len(speech) > RATE // 4 else ""
                    if not text and start + len(speech) >= seen > start:
                        text = self.running  # 짧게 남은 뒷말은 따로 들으면 못 알아듣기도 한다
                    self._add(at, text and joined + text, "")
                    before = []
                    continue
                words, seen = self._transcribe.ahead(speech) if len(speech) > RATE // 2 else [], start + len(speech)
                if count := clause_end(words, before):
                    self._told = start + calmest(speech, words[count - 1][2], words[count][1])
                    self._add(at, joined + _text(words[:count]), _text(words[count:]))
                    before = []
                else:
                    self._add(at, "", _text(words))
                    before = words
        except Exception as error:
            self.problem = f"Speech cannot be written down: {error}"


def everything() -> Ears:
    """말과 큰 소리에 더해, 모델을 받아 두었으면 소리의 갈래도 듣는다."""
    judge = kinds.judge()
    return Ears(kind=kinds.Kinds(judge).feed if judge else None)


def clause_end(words: list[Word], before: list[Word]) -> int:
    """아직 이어지는 말에서 먼저 내보낼 앞의 낱말 수. 두 번 똑같이 들렸고 뒤에 다른 말이 이어질 때만 끊는다."""
    for count in range(min(agreed(words, before), len(words) - 1), 0, -1):
        last, length = words[count - 1][0], words[count - 1][2] - words[0][1]
        if SENTENCE.search(last) and length > 0.8 or CLAUSE.search(last) and length > 2.5:
            return count
    return 0


class _Writer:
    """들은 소리를 그 나라 말로 받아쓴다. 어느 나라 말인지는 스스로 알아낸다."""

    def __init__(self) -> None:
        if problem := voice.missing(microphone=False):
            raise RuntimeError(problem)
        self._model = voice.whisper()
        self._language, self._checked = voice.LANGUAGE, float("-inf")
        self._before: list[Word] = []  # 바로 앞에 미리 써 본 말

    @property
    def quick(self) -> bool:
        return getattr(self._model, "quick", False)

    def _check(self, speech: np.ndarray, enough: float) -> str:
        """어느 나라 말인지 다시 알아본다. 받아쓰기만큼 오래 걸려 가끔만 한다."""
        found, sure, _ = self._model.detect_language(speech)
        self._checked = time.perf_counter()
        return found if sure >= enough else self._language

    def _once(self, speech: np.ndarray, language: str) -> str:
        # 못 알아들은 소리를 설정을 바꿔 가며 되풀이하면 5초 넘게 밀린다. 한 번만 쓰고, 미덥지 않으면 버린다.
        parts, _ = self._model.transcribe(speech, language=language, beam_size=1, vad_filter=True, temperature=0.0,
                                          max_new_tokens=100, condition_on_previous_text=False)
        return " ".join(filter(None, map(voice.trusted, parts)))

    def _due(self, speech: np.ndarray) -> bool:
        due = time.perf_counter() - self._checked > RECHECK
        if due:
            self._language = self._check(speech, SURE)
        return due

    def __call__(self, speech: np.ndarray) -> str:
        due = self._due(speech)
        text = self._once(speech, self._language)
        if not text and not due and (other := self._check(speech, LIKELY)) != self._language and (
                text := self._once(speech, other)):
            self._language = other  # 그 언어로 썼더니 알아들었다
        return text

    def ahead(self, speech: np.ndarray) -> list[Word]:
        """아직 이어지는 말을 낱말마다 시각을 붙여 받아쓴다.

        청중의 웃음에서는 "I'm sorry"처럼 없는 말을 매번 다르게 지어낸다. 못 미더운 말은 다시 똑같이 들릴 때까지 숨긴다."""
        if len(speech) > 2 * RATE:  # 짧은 토막으로 어느 나라 말인지 정하면 틀리기 쉽다
            self._due(speech)
        words, sure = voice.write_words(self._model, speech, self._language)
        same = {word.lower() for word, *_ in words[:agreed(words, self._before)]}
        self._before = words
        return words if sure > DOUBT or len(same) >= STEADY else []
