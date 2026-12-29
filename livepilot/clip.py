"""클립보드를 잠깐 빌려 쓰기. 쓰고 나면 사용자가 복사해 둔 것을 되돌려 놓는다."""

from __future__ import annotations

import ctypes
import html
import logging
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import wintypes as w

from . import shapes
from .win import kernel32, user32

log = logging.getLogger(__name__)

TEXT, DIB, FILES = 13, 8, 15
LARGEST = 64_000_000  # 이보다 큰 것은 되돌리지 못한다

user32.OpenClipboard.argtypes = [w.HWND]
user32.GetClipboardData.argtypes = [w.UINT]
user32.GetClipboardData.restype = w.HANDLE
user32.SetClipboardData.argtypes = [w.UINT, w.HANDLE]
user32.SetClipboardData.restype = w.HANDLE
user32.RegisterClipboardFormatW.argtypes = [w.LPCWSTR]
user32.IsClipboardFormatAvailable.argtypes = [w.UINT]
user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU,
                                   w.HINSTANCE, w.LPVOID]
user32.CreateWindowExW.restype = w.HWND
user32.DestroyWindow.argtypes = [w.HWND]
kernel32.GlobalAlloc.argtypes = [w.UINT, ctypes.c_size_t]
kernel32.GlobalAlloc.restype = w.HGLOBAL
kernel32.GlobalSize.argtypes = [w.HGLOBAL]
kernel32.GlobalSize.restype = ctypes.c_size_t
kernel32.GlobalLock.argtypes = [w.HGLOBAL]
kernel32.GlobalLock.restype = w.LPVOID
kernel32.GlobalUnlock.argtypes = [w.HGLOBAL]


def sequence() -> int:
    """클립보드가 바뀔 때마다 늘어나는 번호."""
    return user32.GetClipboardSequenceNumber()


@contextmanager
def _opened() -> Iterator[None]:
    owner = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, -3, None, None, None)  # 보이지 않는 창
    try:
        for _ in range(50):
            if user32.OpenClipboard(owner):
                break
            time.sleep(0.01)  # 다른 앱이 쓰는 중이다
        else:
            raise OSError("The clipboard is in use by another app. Type the text instead.")
        try:
            yield
        finally:
            user32.CloseClipboard()
    finally:
        user32.DestroyWindow(owner)


def _read(kind: int) -> bytes | None:
    if not user32.IsClipboardFormatAvailable(kind) or not (handle := user32.GetClipboardData(kind)):
        return None
    size = kernel32.GlobalSize(handle)
    if not 0 < size <= LARGEST or not (pointer := kernel32.GlobalLock(handle)):
        return None
    try:
        return ctypes.string_at(pointer, size)
    finally:
        kernel32.GlobalUnlock(handle)


def _write(kind: int, data: bytes) -> None:
    handle = kernel32.GlobalAlloc(0x0002, len(data))  # GMEM_MOVEABLE
    ctypes.memmove(kernel32.GlobalLock(handle), data, len(data))
    kernel32.GlobalUnlock(handle)
    if not user32.SetClipboardData(kind, handle):
        raise OSError("Windows refused the clipboard data. Type the text instead.")


def _named(name: str) -> int:
    return user32.RegisterClipboardFormatW(name)


def save() -> list[tuple[int, bytes]]:
    """지금 들어 있는 글, 그림, 파일 목록, 서식 있는 글."""
    with _opened():
        kinds = (TEXT, DIB, FILES, _named("HTML Format"), _named("Rich Text Format"), _named("PNG"))
        return [(kind, data) for kind in kinds if (data := _read(kind)) is not None]


def restore(items: list[tuple[int, bytes]]) -> None:
    with _opened():
        user32.EmptyClipboard()
        for kind, data in items:
            _write(kind, data)
        _keep_private()


class Loan:
    """빌려 쓰는 동안 사용자의 것을 맡아 둔다. 붙여넣기를 늦게 처리하는 앱이 있어, 다 읽어 갔을 때쯤 되돌린다."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._kept: list[tuple[int, bytes]] | None = None
        self._timer: threading.Timer | None = None
        self._mark = 0

    def take(self) -> None:
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self._timer = None
            if self._kept is None or sequence() != self._mark:  # 아직 되돌리지 않았으면 맡아 둔 것을 그대로 둔다
                self._kept = save()

    def mark(self) -> None:
        """여기까지는 이쪽이 바꾼 것이다. 이 뒤에 번호가 바뀌면 사용자가 새로 복사한 것이므로 되돌리지 않는다."""
        self._mark = sequence()

    def give_back(self, after: float = 0.0) -> None:
        put_back = restore  # 부를 때가 아니라 지금 정한다

        def work(tries: int = 20) -> None:
            with self._lock:
                if self._timer is not timer or self._kept is None:
                    return
                try:
                    if sequence() == self._mark:
                        put_back(self._kept)
                except OSError as error:  # 다른 앱이 쥐고 있다. 동작은 이미 성공했으므로 실패로 알리지 않는다
                    if tries:
                        again(0.3, work, tries - 1)
                        return
                    log.warning("클립보드를 되돌리지 못했습니다: %s", error)
                self._kept = self._timer = None

        def again(seconds: float, *job) -> None:
            nonlocal timer
            timer = self._timer = threading.Timer(seconds, job[0], job[1:])
            timer.daemon = True
            timer.start()

        timer = None
        with self._lock:
            if self._kept is None:
                return
            if after:
                again(after, work)
            else:
                self._timer = None
                work()

    def settle(self) -> None:
        """프로그램을 끄기 전에, 아직 되돌리지 않은 것이 있으면 지금 되돌린다."""
        with self._lock:
            if self._timer:
                self._timer.cancel()
                self.give_back()


def put(text: str, table: str | None = None) -> None:
    """`table`은 `as_table`이 만든 것. 같은 내용을 글과 표 두 가지로 넣어 두면 앱이 고른다."""
    with _opened():
        user32.EmptyClipboard()
        _write(TEXT, text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0")
        if table:
            _write(_named("HTML Format"), _web(table))
        _keep_private()


def put_shapes(data: bytes) -> None:
    """`shapes.package`가 만든 도형 묶음."""
    with _opened():
        user32.EmptyClipboard()
        _write(_named(shapes.FORMAT), data)
        _keep_private()


def as_table(text: str) -> str | None:
    """탭으로 칸을 나눈 글이면 워드와 파워포인트가 진짜 표로 받는 모양으로 바꾼다. 줄마다 칸 수가 다르면 표가 아니다."""
    rows = [line.split("\t") for line in text.replace("\r\n", "\n").strip("\n").split("\n")]
    if len(rows) < 2 or len(rows[0]) < 2 or len({len(row) for row in rows}) > 1:
        return None
    right = [n > 0 and all(shapes.NUMBER.fullmatch(row[n].strip()) for row in rows[1:]) for n in range(len(rows[0]))]
    lines = []
    for at, row in enumerate(rows):
        cells = []
        for n, cell in enumerate(row):
            words = html.escape(cell.strip())
            shade = ";background:#E7E6E6" if at == 0 else ""
            cells.append(f"<td style='border:solid #7F7F7F 1.0pt;padding:2pt 6pt;vertical-align:middle{shade}'>"
                         f"<p class=MsoNormal style='margin:0;text-align:{'right' if right[n] else 'left'}'>"
                         f"{f'<b>{words}</b>' if at == 0 else words}</p></td>")
        lines.append(f"<tr>{''.join(cells)}</tr>")
    return f"<table style='border-collapse:collapse;width:100%'>{''.join(lines)}</table>"


def _web(fragment: str) -> bytes:
    """Windows의 "HTML Format". 앞머리에 각 부분이 몇 번째 바이트에서 시작하고 끝나는지 적는다."""
    head = "Version:0.9\r\nStartHTML:{:010d}\r\nEndHTML:{:010d}\r\nStartFragment:{:010d}\r\nEndFragment:{:010d}\r\n"
    before = b"<html><head><meta charset='utf-8'></head><body><!--StartFragment-->"
    middle, after = fragment.encode("utf-8"), b"<!--EndFragment--></body></html>"
    start = len(head.format(0, 0, 0, 0))
    first = start + len(before)
    last = first + len(middle)
    return head.format(start, last + len(after), first, last).encode() + before + middle + after + b"\0"


def text() -> str:
    with _opened():
        data = _read(TEXT)
    return (data or b"").decode("utf-16-le", "replace").split("\0", 1)[0].replace("\r\n", "\n")


def _keep_private() -> None:
    """잠깐 지나가는 내용이 Windows 클립보드 기록과 다른 기기에 남지 않게 한다."""
    for name in ("CanIncludeInClipboardHistory", "CanUploadToCloudClipboard"):
        _write(_named(name), b"\0\0\0\0")
