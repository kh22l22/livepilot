"""메뉴와 안내의 언어. 코드에는 한국어로 적고, 화면에 낼 때 `t`를 거쳐 고른 언어로 바꾼다."""

from __future__ import annotations

import ctypes
import locale

LANGUAGES = {"": "", "ko": "한국어", "en": "English"}  # 빈 것은 Windows의 언어를 따른다
KOREAN = 0x12  # Windows가 한국어를 나타내는 번호
HEARD = frozenset("""af am ar as az ba be bg bn bo br bs ca cs cy da de el en es et eu fa fi fo fr gl gu ha haw he hi hr ht hu hy
id is it ja jw ka kk km kn ko la lb ln lo lt lv mg mi mk ml mn mr ms mt my ne nl nn no oc pa pl ps pt ro ru sa sd si sk sl sn so sq
sr su sv sw ta te tg th tk tl tr tt uk ur uz vi yi yo yue zh""".split())  # Whisper가 알아듣는 말
ALSO = {"nb": "no", "fil": "tl"}  # Windows와 Whisper가 달리 부르는 말

_now = "ko"


def use(language: str = "") -> None:
    global _now
    _now = language if language in ("ko", "en") else _of_windows()


def now() -> str:
    return _now


def _of_windows() -> str:
    return "ko" if ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == KOREAN else "en"


def spoken() -> str:
    """음성 인식이 들을 말. Windows의 언어를 따르고, 알아듣지 못하는 말이면 영어로 듣는다."""
    name = locale.windows_locale.get(ctypes.windll.kernel32.GetUserDefaultUILanguage(), "").split("_")[0]
    name = ALSO.get(name, name)
    return name if name in HEARD else "en"


def t(text: str, *values) -> str:
    """`text`의 {} 자리에 `values`를 넣는다. 번역이 없으면 적힌 그대로 보인다."""
    if _now == "en":
        from .english import ENGLISH

        text = ENGLISH.get(text, text)
    return text.format(*values) if values else text
