"""API 키와 로그인 정보를 이 Windows 계정만 풀 수 있게 잠가 둔다.

Windows의 데이터 보호 기능(DPAPI)으로 잠그므로, 파일을 다른 PC나 다른 계정으로 옮기면 열리지 않는다.
"""

from __future__ import annotations

import json
import os
import threading

import pywintypes
import win32crypt

from . import config

_lock = threading.RLock()


def _path():
    return config.HOME / "keys.bin"


def _all() -> dict:
    try:
        return json.loads(win32crypt.CryptUnprotectData(_path().read_bytes(), None, None, None, 0)[1])
    except (OSError, ValueError, pywintypes.error):  # 없거나, 다른 계정에서 옮겨 온 파일이다
        return {}


def get(name: str):
    with _lock:
        return _all().get(name)


def put(name: str, value) -> None:
    """`value`가 None이면 지운다."""
    with _lock:
        kept = _all()
        if value is None:
            kept.pop(name, None)
        else:
            kept[name] = value
        locked = win32crypt.CryptProtectData(json.dumps(kept).encode(), "LivePilot", None, None, None, 0)
        fresh = _path().with_suffix(".new")
        fresh.write_bytes(locked)
        os.replace(fresh, _path())  # 쓰다가 꺼져도 앞의 것이 남는다


def key(owner: str, part: str = "key") -> str:
    """이 회사의 API 키. 패널에 넣은 것이 먼저고, 없으면 환경 변수를 본다. `part`가 id면 키와 짝을 이루는 아이디다."""
    known = config.PROVIDERS.get(owner) or config.SCRIBES[owner]
    return get(f"{part}:{owner}") or os.environ.get(getattr(known, part), "")


def set_key(owner: str, value: str, part: str = "key") -> None:
    put(f"{part}:{owner}", value.strip() or None)
