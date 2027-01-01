"""Telegram의 TinyASR로 이 PC에서 받아쓰기. 그래픽카드 없이도 말하는 도중에 받아쓴다.

엔진(engine/tinyasr.dll)은 공개된 소스를 그대로 빌드한 것이고(engine/README.md), 언어마다 따로 있는 모델은 Hugging Face에서
내려받는다. 둘 다 Apache 2.0이다. 소리는 밖으로 나가지 않는다.
"""

from __future__ import annotations

import ctypes
import gzip
import importlib.util
import json
import platform
import threading
from ctypes import POINTER, c_char_p, c_float, c_size_t, c_uint32, c_void_p
from pathlib import Path

import numpy as np

from . import voice
from .words import t

ENGINE = Path(__file__).with_name("engine") / "tinyasr.dll"
STORE, VERSION = "TelegramMessenger/TinyASR", "5a28c46e018f4bf51b8d77e3f8d0a632bfd948be"  # 시험한 판에 묶어 둔다
EARS = "silero_vad.onnx"  # 말소리가 있는 곳을 찾는 모델
PACKS = ("am ar be bg-sr-hr-bs-sl-mk bn el en-ru-uk es-it-pt fa fr-de gu-pa-si-as he hi-mr-ur hu-fi-et id-ms ja ka-hy kk km ko "
         "lt-lv mn my nl-sv-no-da-is-af pl-cs-sk ro-sq ta-te-kn-ml tg th-lo tk tr-az tt-ba uz vi yue zh").split()
NAMED = {"es-it-pt": "en-es-it-pt", "gu-pa-si-as": "gu-bn-pa-si-or-as", "kk": "kk-ky", "km": "en-km"}  # 파일 이름이 다른 것
HEARS = {language: NAMED.get(pack, pack) for pack in PACKS for language in pack.split("-")}  # 알아듣는 언어와 그 모델
THREADS = 4
QUICK, SURE = 1, 4  # 말하는 도중과 말이 끝난 뒤에 견주어 볼 후보의 수. 많을수록 정확하고 느리다

_model, _loading = None, threading.Lock()


def missing() -> str:
    """쓰는 데 빠진 것이 있으면 안내 문구를 돌려준다."""
    if voice.LANGUAGE not in HEARS:
        return t("TinyASR은 이 언어({})를 알아듣지 못합니다. 메뉴의 '음성 인식'에서 Whisper를 골라 주세요.", voice.LANGUAGE)
    if platform.machine() != "AMD64" or not ENGINE.is_file():
        return t("이 PC에서는 TinyASR을 쓸 수 없습니다. 메뉴의 '음성 인식'에서 Whisper를 골라 주세요.")
    if importlib.util.find_spec("huggingface_hub"):
        return ""
    return t("TinyASR을 쓰려면 추가 설치가 필요합니다. livepilot 폴더에서 실행하세요:\n"
             ".venv\\Scripts\\python -m pip install -r requirements-voice.txt\n"
             "처음 켤 때 모델(약 40MB)을 Hugging Face에서 내려받습니다.")


def _files(fetch: bool) -> list[bytes]:
    """말을 알아듣는 모델과 말소리를 찾는 모델. `fetch`를 끄면 내려받아야 할 때 빈 목록을 돌려준다."""
    from huggingface_hub import hf_hub_download

    def get(name: str, **how) -> bytes:
        return gzip.decompress(Path(hf_hub_download(STORE, f"models/{name}.gz", revision=VERSION, **how)).read_bytes())

    found = []
    for name in (f"{HEARS[voice.LANGUAGE]}.tzf", EARS):
        try:  # 이미 받아 두었으면 인터넷에 접속하지 않는다
            found.append(get(name, local_files_only=True))
        except (OSError, ValueError, EOFError):
            if not fetch:
                return []
            found.append(get(name))
    return found


def _engine() -> ctypes.CDLL:
    lib = ctypes.CDLL(str(ENGINE))
    for name, gives, *takes in (
            ("tinyasr_load", c_void_p, c_char_p, c_size_t, c_char_p, c_size_t, c_char_p, c_size_t),
            ("tinyasr_free", None, c_void_p),
            ("tinyasr_set_threads", None, c_void_p, c_uint32),
            ("tinyasr_file_new", c_void_p, c_void_p, c_char_p, c_uint32, c_char_p, c_size_t),
            ("tinyasr_file_push", None, c_void_p, POINTER(c_float), c_size_t),
            ("tinyasr_file_finish", None, c_void_p),
            ("tinyasr_file_next", c_char_p, c_void_p),
            ("tinyasr_file_free", None, c_void_p)):
        call = getattr(lib, name)
        call.restype, call.argtypes = gives, takes
    return lib


class Tiny:
    """올려 둔 모델. 쓰는 곳이 모두 없어지면 메모리를 돌려준다."""

    _at = None

    def __init__(self, model: bytes, ears: bytes):
        self._lib, self._why = _engine(), ctypes.create_string_buffer(512)
        self._language = voice.LANGUAGE.encode()
        self._at = self._lib.tinyasr_load(model, len(model), ears, len(ears), self._why, len(self._why))
        if not self._at:
            raise RuntimeError(self._why.value.decode(errors="replace"))
        self._lib.tinyasr_set_threads(self._at, THREADS)

    def __del__(self):
        if self._at:
            self._lib.tinyasr_free(self._at)

    def __call__(self, sound: np.ndarray) -> str:
        """말이 끝난 한 토막을 받아쓴다."""
        return voice.sensible(" ".join(word for word, *_ in self._words(sound, SURE)))

    def ahead(self, sound: np.ndarray) -> list[voice.Word]:
        """아직 이어지는 말을 낱말마다 시각을 붙여 받아쓴다."""
        return self._words(sound, QUICK)

    def _words(self, sound: np.ndarray, beam: int) -> list[voice.Word]:
        sound = np.ascontiguousarray(sound, np.float32)
        job = self._lib.tinyasr_file_new(self._at, self._language, beam, self._why, len(self._why))
        if not job:
            raise RuntimeError(self._why.value.decode(errors="replace"))
        words: list[voice.Word] = []
        try:
            self._lib.tinyasr_file_push(job, sound.ctypes.data_as(POINTER(c_float)), len(sound))
            self._lib.tinyasr_file_finish(job)
            while part := self._lib.tinyasr_file_next(job):
                for word in json.loads(part):
                    text, start = word["text"], word["start"]
                    if word.get("join") and words:  # 앞말에 붙여 쓰는 글자
                        before = words.pop()
                        text, start = before[0] + text, before[1]
                    words.append((text, start, word["end"]))
        finally:
            self._lib.tinyasr_file_free(job)
        return words


def load(fetch: bool = True) -> Tiny | None:
    """모델을 올려 둔다. 두 번째부터는 올려 둔 것을 돌려준다."""
    global _model
    with _loading:
        if _model is None and (files := _files(fetch)):
            _model = Tiny(*files)
        return _model


def drop() -> None:
    """다른 음성 인식기로 바꿨을 때 메모리를 돌려준다."""
    global _model
    with _loading:
        _model = None
