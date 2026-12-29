"""시험용 영상 만들기. 소리까지 든 AVI를 다른 프로그램 없이 쓴다."""

from __future__ import annotations

import struct
from collections.abc import Iterable
from pathlib import Path

import cv2
import numpy as np


def _chunk(name: bytes, data: bytes) -> bytes:
    return name + struct.pack("<I", len(data)) + data + b"\0" * (len(data) % 2)


def _list(kind: bytes, data: bytes) -> bytes:
    return _chunk(b"LIST", kind + data)


def write_avi(path: Path, frames: Iterable[np.ndarray], fps: int, sound: np.ndarray | None = None, rate: int = 16_000) -> None:
    """`sound`는 -1에서 1 사이의 한 갈래 소리."""
    pictures = [cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes() for frame in frames]
    height, width = cv2.imdecode(np.frombuffer(pictures[0], np.uint8), cv2.IMREAD_COLOR).shape[:2]
    pcm = b"" if sound is None else (np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes()
    count, largest, streams = len(pictures), max(map(len, pictures)), 1 if sound is None else 2
    head = _chunk(b"avih", struct.pack("<14I", 1_000_000 // fps, largest * fps, 0, 0x10, count, 0, streams, largest,
                                       width, height, 0, 0, 0, 0))
    head += _list(b"strl", _chunk(b"strh", b"vidsMJPG" + struct.pack("<IHHIIIIIIII4H", 0, 0, 0, 0, 1, fps, 0, count, largest,
                                                                    0xFFFFFFFF, 0, 0, 0, width, height))
                  + _chunk(b"strf", struct.pack("<IiiHH4sIiiII", 40, width, height, 1, 24, b"MJPG", width * height * 3,
                                                0, 0, 0, 0)))
    if sound is not None:
        head += _list(b"strl", _chunk(b"strh", b"auds\0\0\0\0" + struct.pack("<IHHIIIIIIII4H", 0, 0, 0, 0, 2, rate * 2, 0,
                                                                            len(pcm) // 2, rate * 2, 0xFFFFFFFF, 2, 0, 0, 0, 0))
                      + _chunk(b"strf", struct.pack("<HHIIHH", 1, 1, rate, rate * 2, 2, 16)))
    body, index, each = [], [], rate // fps * 2
    at = 4
    for n, picture in enumerate(pictures):
        for name, data in ((b"00dc", picture), (b"01wb", pcm[n * each:(n + 1) * each if n + 1 < count else None])):
            if data:
                index.append(name + struct.pack("<III", 0x10, at, len(data)))
                body.append(_chunk(name, data))
                at += len(body[-1])
    whole = _list(b"hdrl", head) + _list(b"movi", b"".join(body)) + _chunk(b"idx1", b"".join(index))
    path.write_bytes(b"RIFF" + struct.pack("<I", len(whole) + 4) + b"AVI " + whole)