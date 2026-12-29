"""메뉴와 안내의 언어. 코드에는 한국어로 적고, 화면에 낼 때 `t`를 거쳐 고른 언어로 바꾼다."""

from __future__ import annotations

import ctypes

LANGUAGES = {"": "", "ko": "한국어", "en": "English"}  # 빈 것은 Windows의 언어를 따른다
KOREAN = 0x12  # Windows가 한국어를 나타내는 번호

_now = "ko"


def use(language: str = "") -> None:
    global _now
    _now = language if language in ("ko", "en") else _of_windows()


def now() -> str:
    return _now


def _of_windows() -> str:
    return "ko" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == KOREAN else "en"


def t(text: str, *values) -> str:
    """`text`의 {} 자리에 `values`를 넣는다. 번역이 없으면 적힌 그대로 보인다."""
    if _now == "en":
        from .english import ENGLISH

        text = ENGLISH.get(text, text)
    return text.format(*values) if values else text
