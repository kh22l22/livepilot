"""Cohere Transcribe 2 Nano로 이 PC에서 받아쓰기. 그래픽카드 없이도 빠르지만, 말이 끝난 뒤에만 받아쓴다.

Cohere의 모델(Apache 2.0)을 onnx-asr에 맞게 바꿔 올린 것을 Hugging Face에서 내려받는다. 소리는 밖으로 나가지 않는다.
"""

from __future__ import annotations

import importlib.util
import os
import threading
from collections.abc import Callable

import numpy as np

from . import voice
from .words import t

STORE, VERSION = "istupakov/cohere-transcribe-2.0-nano-onnx", "973ca64d832712b3f731cf6c3aa6e36235400fe4"  # 시험한 판에 묶어 둔다
FILES = ["config.json", "vocab.txt", "alignment.json", "encoder-model.int8.onnx", "decoder-model.int8.onnx"]
HEARS = frozenset("ar de el en es fr it ja ko nl pl pt vi zh".split())  # 알아듣는 언어
THREADS = 4

_model, _loading = None, threading.Lock()


def missing() -> str:
    """쓰는 데 빠진 것이 있으면 안내 문구를 돌려준다."""
    if voice.LANGUAGE not in HEARS:
        return t("Cohere Transcribe 2 Nano는 이 언어({})를 알아듣지 못합니다. 메뉴의 '음성 인식'에서 Whisper를 골라 주세요.", voice.LANGUAGE)
    if all(map(importlib.util.find_spec, ("onnx_asr", "onnxruntime", "huggingface_hub"))):
        return ""
    return t("Cohere Transcribe 2 Nano를 쓰려면 추가 설치가 필요합니다. livepilot 폴더에서 실행하세요:\n"
             ".venv\\Scripts\\python -m pip install -r requirements-voice.txt\n"
             "처음 켤 때 모델(약 0.5GB)을 Hugging Face에서 내려받습니다.")


def _folder(fetch: bool) -> str:
    """모델이 있는 폴더. 이미 받아 두었으면 인터넷에 접속하지 않는다. `fetch`를 끄면 받아야 할 때 빈 글을 돌려준다."""
    from huggingface_hub import snapshot_download

    def get(**how) -> str:
        return snapshot_download(STORE, revision=VERSION, allow_patterns=FILES, **how)

    try:
        folder = get(local_files_only=True)
        if all(os.path.isfile(os.path.join(folder, name)) for name in FILES):  # 받다가 끊겼으면 일부만 있다
            return folder
    except (OSError, ValueError):
        pass
    return get() if fetch else ""


def load(fetch: bool = True):
    """모델을 올려 둔다. 두 번째부터는 올려 둔 것을 돌려준다."""
    global _model
    with _loading:
        if _model is None and (folder := _folder(fetch)):
            import onnx_asr
            import onnxruntime

            how = onnxruntime.SessionOptions()
            how.intra_op_num_threads = THREADS
            model = onnx_asr.load_model(path=folder, quantization="int8", sess_options=how,
                                        providers=["CPUExecutionProvider"])
            model.recognize(np.zeros(voice.RATE, np.float32), sample_rate=voice.RATE, language=voice.LANGUAGE)  # 첫 말이 늦지 않게
            _model = model
        return _model


def drop() -> None:
    """다른 음성 인식기로 바꿨을 때 메모리를 돌려준다."""
    global _model
    with _loading:
        _model = None


def writer(spoken: Callable[[np.ndarray], bool]) -> Callable[[np.ndarray], str]:
    """소리를 넣으면 글을 돌려주는 함수. 말소리가 없으면 모델에 넣지 않는다. 없는 말을 지어내기 때문이다."""
    model = load()

    def write(sound: np.ndarray) -> str:
        if not spoken(sound):
            return ""
        return voice.sensible(model.recognize(sound, sample_rate=voice.RATE, language=voice.LANGUAGE, verbatim=False))

    return write
