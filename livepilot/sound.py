"""영상 파일의 소리를 Windows에 든 기능(Media Foundation)으로 읽는다. 따로 설치할 것이 없다.

Windows가 모르는 형식은 음성 인식과 함께 설치되는 PyAV로 읽는다.
"""

from __future__ import annotations

import ctypes
from collections.abc import Callable
from ctypes import POINTER, byref, c_longlong, c_ubyte, c_uint32, c_void_p, c_wchar_p
from pathlib import Path

import numpy as np
from comtypes import GUID

RATE = 16_000
VERSION, LITE = 0x00020070, 1
AUDIO, EVERY = 0xFFFFFFFD, 0xFFFFFFFE  # 첫 번째 소리, 모든 갈래
ENDED, BROKEN, CHANGED = 0x2, 0x1, 0x20

MAJOR, SUBTYPE = GUID("{48EBA18E-F8C9-4687-BF11-0A74C9F96A8F}"), GUID("{F7E34C9A-42E8-4714-B74B-CB29D72C35E5}")
IS_AUDIO, IS_PCM = GUID("{73647561-0000-0010-8000-00AA00389B71}"), GUID("{00000001-0000-0010-8000-00AA00389B71}")
CHANNELS, SPEED = GUID("{37E48BF5-645E-4C5B-89DE-ADA9E29B696A}"), GUID("{5FAEEAE7-0290-4C31-9E8A-C534F68D9DBA}")
BITS = GUID("{F2DEB57F-40FA-4764-AA33-ED4F2D1FF669}")


class _Time(ctypes.Structure):
    """PROPVARIANT에 든 64비트 정수. 단위는 0.1마이크로초."""
    _fields_ = [("kind", ctypes.c_ushort), ("spare", ctypes.c_ushort * 3), ("value", c_longlong), ("rest", c_longlong)]


class _Thing:
    """COM 개체 하나. 함수를 표에 놓인 번호로 부르고, 다 쓰면 놓는다."""

    def __init__(self) -> None:
        self.at = c_void_p()

    def __enter__(self) -> _Thing:
        return self

    def __exit__(self, *_) -> None:
        if self.at:
            table = ctypes.cast(self.at, POINTER(POINTER(c_void_p))).contents
            ctypes.WINFUNCTYPE(c_uint32, c_void_p)(table[2])(self.at)
            self.at = c_void_p()

    def call(self, number: int, *args) -> None:
        table = ctypes.cast(self.at, POINTER(POINTER(c_void_p))).contents
        kinds = [c_void_p if isinstance(arg, c_void_p) else c_uint32 if isinstance(arg, int) else type(arg) for arg in args]
        ctypes.WINFUNCTYPE(ctypes.HRESULT, c_void_p, *kinds)(table[number])(self.at, *args)  # 실패하면 OSError


def _to(value) -> c_void_p:
    return ctypes.cast(ctypes.pointer(value), c_void_p)


def _number(kind: _Thing, name: GUID) -> int:
    value = c_uint32()
    kind.call(7, _to(name), _to(value))
    return value.value


def read(file: Path, start: float, end: float, check: Callable[[], None]) -> np.ndarray | None:
    """`start`초부터 `end`초까지의 소리. 16 kHz 한 갈래, -1에서 1 사이. 소리가 없거나 읽을 수 없으면 None."""
    heard = by_windows(file, start, end, check)
    return by_av(file, start, end, check) if heard is None else heard


def by_av(file: Path, start: float, end: float, check: Callable[[], None]) -> np.ndarray | None:
    try:
        import av
    except ImportError:
        return None
    whole, heard = np.zeros(int((end - start) * RATE) + 1, np.float32), False
    try:
        with av.open(str(file)) as box:
            if not box.streams.audio:
                return None
            zero = (box.start_time or 0) / av.time_base  # 시각이 0에서 시작하지 않는 파일이 있다
            if start > 0:
                box.seek(int((zero + start) * av.time_base))
            to = av.AudioResampler("flt", "mono", RATE)
            for frame in box.decode(box.streams.audio[0]):
                check()
                for part in to.resample(frame):
                    if part.time is not None:
                        heard = _place(whole, part.to_ndarray().reshape(-1), RATE, part.time - zero - start) or heard
                if frame.time is not None and frame.time - zero > end:
                    break
    except av.FFmpegError:
        pass  # 끝이 잘린 파일이라도 그때까지 읽은 소리는 쓴다
    return whole if heard else None


def by_windows(file: Path, start: float, end: float, check: Callable[[], None]) -> np.ndarray | None:
    ole, plat, maker = ctypes.windll.ole32, ctypes.WinDLL("mfplat"), ctypes.WinDLL("mfreadwrite")
    entered = ole.CoInitializeEx(None, 0) in (0, 1)
    try:
        if plat.MFStartup(VERSION, LITE) < 0:
            return None
        try:
            return _read(plat, maker, file, start, end, check)
        except OSError:  # 소리가 없는 영상이거나 Windows가 모르는 형식이다
            return None
        finally:
            plat.MFShutdown()
    finally:
        if entered:
            ole.CoUninitialize()


def _read(plat, maker, file: Path, start: float, end: float, check: Callable[[], None]) -> np.ndarray | None:
    plat.MFCreateMediaType.argtypes, plat.MFCreateMediaType.restype = [c_void_p], ctypes.HRESULT
    maker.MFCreateSourceReaderFromURL.argtypes = [c_wchar_p, c_void_p, c_void_p]
    maker.MFCreateSourceReaderFromURL.restype = ctypes.HRESULT
    with _Thing() as reader, _Thing() as wanted, _Thing() as given:
        maker.MFCreateSourceReaderFromURL(str(file), None, byref(reader.at))
        reader.call(4, EVERY, 0)
        reader.call(4, AUDIO, 1)
        plat.MFCreateMediaType(byref(wanted.at))
        wanted.call(24, _to(MAJOR), _to(IS_AUDIO))
        wanted.call(24, _to(SUBTYPE), _to(IS_PCM))
        wanted.call(21, _to(BITS), 16)
        reader.call(7, AUDIO, c_void_p(), wanted.at)
        reader.call(6, AUDIO, _to(given.at))
        channels, speed = _number(given, CHANNELS), _number(given, SPEED)
        if start > 0:
            reader.call(8, _to(GUID()), _to(_Time(kind=20, value=int(start * 1e7))))

        whole = np.zeros(int((end - start) * RATE) + 1, np.float32)
        heard, pending, came = False, [], None  # 1초쯤 모아서 한꺼번에 16 kHz로 바꾼다
        while True:
            check()
            flags, at, ended = c_uint32(), c_longlong(), False
            with _Thing() as sample:
                reader.call(9, AUDIO, 0, c_void_p(), _to(flags), _to(at), _to(sample.at))
                if flags.value & BROKEN:
                    break
                if sample.at:
                    came = at.value / 1e7 if came is None else came
                    pending.append(_samples(sample, channels))
            ended = bool(flags.value & ENDED) or came is not None and came > end
            if pending and (ended or sum(map(len, pending)) >= speed):
                heard = _place(whole, np.concatenate(pending), speed, came - start) or heard
                pending, came = [], None
            if ended:
                break
        return whole if heard else None


def _samples(sample: _Thing, channels: int) -> np.ndarray:
    with _Thing() as buffer:
        sample.call(41, _to(buffer.at))
        data, length = POINTER(c_ubyte)(), c_uint32()
        buffer.call(3, _to(data), c_void_p(), _to(length))
        try:
            raw = np.ctypeslib.as_array(data, (length.value,)).tobytes() if length.value else b""
        finally:
            buffer.call(4)
    return np.frombuffer(raw, "<i2").reshape(-1, channels).mean(axis=1, dtype=np.float32) / 32768


def _place(whole: np.ndarray, part: np.ndarray, speed: int, at: float) -> bool:
    """영상의 시각에 맞춰 제자리에 놓는다. 소리가 그림보다 늦게 시작하는 영상도 있다."""
    if speed > RATE:  # 높은 소리가 접혀 잡음이 되지 않게 먼저 부드럽게 한다
        width = max(1, round(speed / RATE))
        part = np.convolve(part, np.ones(width, np.float32) / width, "same")
    count = round(len(part) * RATE / speed)
    if speed != RATE:
        part = np.interp(np.arange(count) * speed / RATE, np.arange(len(part)), part).astype(np.float32)
    first = round(at * RATE)
    a, b = max(first, 0), min(first + count, len(whole))
    if a >= b:
        return False
    whole[a:b] = part[a - first:b - first]
    return True
