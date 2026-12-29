"""user32 위의 얇은 ctypes 층: 입력 주입, 커서, 창 정보, 모니터."""

from __future__ import annotations

import ctypes
import os
import threading
import time
from ctypes import wintypes as w
from typing import NamedTuple

from .words import t

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR)]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
                ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", w.DWORD), ("u", _INPUTUNION)]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("rcMonitor", w.RECT), ("rcWork", w.RECT),
                ("dwFlags", w.DWORD), ("szDevice", w.WCHAR * 32)]


class CURSORINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.DWORD), ("flags", w.DWORD), ("hCursor", w.HANDLE), ("ptScreenPos", w.POINT)]


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage", w.USHORT), ("usUsage", w.USHORT), ("dwFlags", w.DWORD), ("hwndTarget", w.HWND)]


class LASTINPUTINFO(ctypes.Structure):
    _fields_ = [("cbSize", w.UINT), ("dwTime", w.DWORD)]


class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType", w.DWORD), ("dwSize", w.DWORD), ("hDevice", w.HANDLE), ("wParam", w.WPARAM)]


user32.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = w.UINT
user32.GetForegroundWindow.restype = w.HWND
user32.SetForegroundWindow.argtypes = [w.HWND]
user32.GetAncestor.argtypes = [w.HWND, w.UINT]
user32.GetAncestor.restype = w.HWND
user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.WindowFromPoint.argtypes = [w.POINT]
user32.WindowFromPoint.restype = w.HWND
user32.IsWindow.argtypes = [w.HWND]
user32.VkKeyScanW.argtypes = [w.WCHAR]
user32.VkKeyScanW.restype = ctypes.c_short
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.CreateWindowExW.argtypes = [w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, w.HWND, w.HMENU,
                                   w.HINSTANCE, w.LPVOID]
user32.CreateWindowExW.restype = w.HWND
user32.DestroyWindow.argtypes = [w.HWND]
user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE), w.UINT, w.UINT]
user32.GetRawInputData.argtypes = [w.HANDLE, w.UINT, ctypes.c_void_p, ctypes.POINTER(w.UINT), w.UINT]
user32.PeekMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT, w.UINT]
user32.GetLastInputInfo.argtypes = [ctypes.POINTER(LASTINPUTINFO)]
kernel32.GetTickCount.restype = w.DWORD
user32.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
user32.LoadCursorW.argtypes = [w.HINSTANCE, ctypes.c_void_p]
user32.LoadCursorW.restype = w.HANDLE
user32.SetWindowDisplayAffinity.argtypes = [w.HWND, w.DWORD]
user32.GetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int]
user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
user32.SetWindowLongPtrW.argtypes = [w.HWND, ctypes.c_int, ctypes.c_ssize_t]
user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
kernel32.OpenProcess.restype = w.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
kernel32.CloseHandle.argtypes = [w.HANDLE]
kernel32.CreateMutexW.argtypes = [w.LPVOID, w.BOOL, w.LPCWSTR]
kernel32.CreateMutexW.restype = w.HANDLE

_MONITORENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HMONITOR, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)
user32.EnumDisplayMonitors.argtypes = [w.HDC, ctypes.POINTER(w.RECT), _MONITORENUMPROC, w.LPARAM]
user32.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.POINTER(MONITORINFOEXW)]

_WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user32.EnumWindows.argtypes = [_WNDENUMPROC, w.LPARAM]
user32.EnumChildWindows.argtypes = [w.HWND, _WNDENUMPROC, w.LPARAM]
user32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.SetWindowPos.argtypes = [w.HWND, w.HWND, *[ctypes.c_int] * 4, w.UINT]
for _name in ("IsWindowVisible", "IsIconic", "IsZoomed"):
    getattr(user32, _name).argtypes = [w.HWND]
user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
dwmapi.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]

VK_LBUTTON, VK_RBUTTON, VK_ESCAPE = 0x01, 0x02, 0x1B
OWN_PID = os.getpid()
OVERLAYS = {"searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe", "shellexperiencehost.exe",
            "textinputhost.exe"}  # 시작 메뉴처럼 잠깐 떴다 사라지는 것


def scale() -> float:
    """주 모니터의 배율. 200%면 2.0."""
    return user32.GetDpiForSystem() / 96


def set_dpi_aware() -> None:
    """좌표를 실제 픽셀로 다루려면 창을 하나라도 만들기 전에 불러야 한다."""
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # PER_MONITOR_AWARE_V2


def claim(name: str) -> int:
    """이 PC에서 하나만 할 수 있는 일을 맡는다. 다른 프로그램이 이미 맡고 있으면 0. 프로그램이 끝나면 저절로 풀린다."""
    handle = kernel32.CreateMutexW(None, False, f"Local\\{name}")
    if handle and ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(handle)
        return 0
    return handle or 0


def unclaim(handle: int) -> None:
    kernel32.CloseHandle(handle)


# ---------------------------------------------------------------- 입력 주입

MOVE, LDOWN, LUP, RDOWN, RUP, MDOWN, MUP = 0x0001, 0x0002, 0x0004, 0x0008, 0x0010, 0x0020, 0x0040
WHEEL, HWHEEL, VIRTUALDESK, ABSOLUTE = 0x0800, 0x1000, 0x4000, 0x8000
KEY_EXTENDED, KEY_UP, KEY_UNICODE = 0x0001, 0x0002, 0x0004


class Own:
    """이 프로그램이 넣은 입력의 기록. 사용자가 넣은 것과 가리는 데 쓴다."""

    def __init__(self) -> None:
        self.keys = 0  # 지금까지 넣은 키 신호의 수. 글자를 그대로 넣는 것은 키 신호로 오지 않아 세지 않는다
        self.keys_at = self.at = 0.0  # 키를, 그리고 무엇이든 마지막으로 넣은 때
        self._lock = threading.Lock()

    def note(self, items: list[INPUT]) -> None:
        """넣기 전에 부른다. 신호가 먼저 도착해 남의 것으로 보이는 일이 없게 한다."""
        keys = sum(item.type == 1 and not item.ki.dwFlags & KEY_UNICODE for item in items)
        with self._lock:
            self.at = time.perf_counter()
            if keys:
                self.keys, self.keys_at = self.keys + keys, self.at


own = Own()


def _send(items: list[INPUT]) -> None:
    array = (INPUT * len(items))(*items)
    own.note(items)
    sent = user32.SendInput(len(items), array, ctypes.sizeof(INPUT))
    own.at = time.perf_counter()
    if sent != len(items):
        # 관리자 권한 창(UIPI)이나 보안 데스크톱이 앞에 있으면 입력이 막힌다.
        raise OSError(t("Windows가 입력을 막았습니다. 관리자 권한 창이나 잠금 화면이 앞에 있을 수 있습니다."))


def mouse_event(flags: int, data: int = 0, dx: int = 0, dy: int = 0) -> None:
    _send([INPUT(type=0, mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0))])


def move_cursor(x: int, y: int) -> None:
    left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
    width, height = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
    nx = ((x - left) * 65536 + width - 1) // width
    ny = ((y - top) * 65536 + height - 1) // height
    mouse_event(MOVE | ABSOLUTE | VIRTUALDESK, dx=nx, dy=ny)


def monitor_at(x: int, y: int) -> int:
    """그 자리가 있는 모니터. 모니터 밖이면 0."""
    return user32.MonitorFromPoint(w.POINT(x, y), 0) or 0


def cursor() -> tuple[int, int]:
    point = w.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return point.x, point.y


def deaf(limit: float = 0.06) -> bool:
    """넣은 입력이 버려지고 있는가. 커서를 살짝 옮겨 보고 되돌린다.

    은행 같은 곳의 보안 프로그램은 브라우저가 앞에 있을 때 다른 프로그램의 입력을 버리는데, SendInput은 그래도 성공했다고 한다."""
    info, cage = CURSORINFO(), w.RECT()
    info.cbSize = ctypes.sizeof(info)
    user32.GetCursorInfo(ctypes.byref(info))
    user32.GetClipCursor(ctypes.byref(cage))
    if not info.flags or min(cage.right - cage.left, cage.bottom - cage.top) < 8:
        return False  # 게임처럼 커서를 감추거나 묶어 둔 곳에서는 움직이지 않는 것이 정상이다
    x, y = cursor()
    aside = x + 2 if monitor_at(x + 2, y) else x - 2
    for _ in range(2):
        move_cursor(aside, y)
        end = time.perf_counter() + limit / 2
        while time.perf_counter() < end:
            if cursor() != (x, y):
                if cursor() == (aside, y):  # 그 사이 사용자가 움직였으면 되돌리지 않는다
                    move_cursor(x, y)
                return False
            time.sleep(0.002)
    return True


def busy() -> bool:
    """커서가 모래시계나 '앱을 여는 중' 모양인가."""
    info = CURSORINFO()
    info.cbSize = ctypes.sizeof(info)
    user32.GetCursorInfo(ctypes.byref(info))
    return info.hCursor in {user32.LoadCursorW(None, name) for name in (32514, 32650)}  # IDC_WAIT, IDC_APPSTARTING


# 화살표, Home, Delete 등은 확장 키로 표시해야 숫자 패드 키와 구분된다.
_EXTENDED = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D}


def key_event(vk: int, up: bool) -> None:
    flags = (KEY_UP if up else 0) | (KEY_EXTENDED if vk in _EXTENDED else 0)
    _send([INPUT(type=1, ki=KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, 0))])


def unicode_char(char: str) -> None:
    """한글 IME 상태와 상관없이 글자를 그대로 넣는다."""
    items = []
    raw = char.encode("utf-16-le")
    for i in range(0, len(raw), 2):
        unit = int.from_bytes(raw[i:i + 2], "little")
        for flags in (KEY_UNICODE, KEY_UNICODE | KEY_UP):
            items.append(INPUT(type=1, ki=KEYBDINPUT(0, unit, flags, 0, 0)))
    _send(items)


def is_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def tapped(vk: int) -> bool:
    """지난번에 물은 뒤로 눌린 적이 있는가. 살피는 사이에 눌렀다 뗀 것도 안다. 같은 키를 `is_down`으로 묻기 전에 불러야 한다."""
    return bool(user32.GetAsyncKeyState(vk) & 0x8001)


# ---------------------------------------------------------------- 창과 모니터

def foreground() -> int:
    return user32.GetForegroundWindow() or 0


def window_at(x: int, y: int) -> int:
    hwnd = user32.WindowFromPoint(w.POINT(x, y))
    return (user32.GetAncestor(hwnd, 2) or hwnd) if hwnd else 0  # GA_ROOT


def window_pid(hwnd: int) -> int:
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


def window_title(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(hwnd, buffer, 512)
    return buffer.value


def process_name(pid: int) -> str:
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = w.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(1024)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return ""
        return os.path.basename(buffer.value).lower()
    finally:
        kernel32.CloseHandle(handle)


class Window(NamedTuple):
    hwnd: int
    app: str
    title: str
    rect: tuple[int, int, int, int]  # left, top, right, bottom
    solid: bool  # 뒤에 있는 창을 완전히 가리는가
    minimized: bool


_apps: dict[tuple[int, int], str] = {}


def app_of(hwnd: int) -> str:
    """창을 띄운 프로그램 이름. 스토어 앱은 껍데기가 아니라 안에 든 진짜 앱을 찾는다."""
    pid = window_pid(hwnd)
    if (hwnd, pid) not in _apps:
        name = process_name(pid)
        if name == "applicationframehost.exe":
            inner: list[int] = []

            def visit(child, _param):
                if (owner := window_pid(child)) != pid:
                    inner.append(owner)
                return not inner

            user32.EnumChildWindows(hwnd, _WNDENUMPROC(visit), 0)
            if not inner:
                return name  # 아직 다 뜨지 않았을 수 있으니 기억해 두지 않는다
            name = process_name(inner[0])
        if len(_apps) > 2000:
            _apps.clear()
        _apps[hwnd, pid] = name
    return _apps[hwnd, pid]


def windows() -> list[Window]:
    """화면에 떠 있거나 최소화된 창들. 맨 앞의 창부터. LivePilot의 창은 캡처에 나오지 않으므로 뺀다."""
    found: list[Window] = []

    def visit(hwnd, _param):
        if not user32.IsWindowVisible(hwnd) or window_pid(hwnd) == OWN_PID:
            return True
        cloaked, rect = w.DWORD(), w.RECT()
        dwmapi.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), 4)
        if cloaked.value:  # 다른 가상 데스크톱에 있거나 잠든 앱
            return True
        if dwmapi.DwmGetWindowAttribute(hwnd, 9, ctypes.byref(rect), ctypes.sizeof(rect)):  # 그림자를 뺀 크기
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
        minimized = bool(user32.IsIconic(hwnd))
        if minimized or rect.right > rect.left and rect.bottom > rect.top:
            see_through = user32.GetWindowLongPtrW(hwnd, -20) & (0x80000 | 0x20)  # LAYERED | TRANSPARENT
            found.append(Window(hwnd, app_of(hwnd), window_title(hwnd), (rect.left, rect.top, rect.right, rect.bottom),
                                not see_through and not minimized, minimized))
        return True

    user32.EnumWindows(_WNDENUMPROC(visit), 0)
    front = foreground()  # 시작 메뉴와 검색 창은 목록에 나오지 않으므로 따로 넣는다
    if front and all(each.hwnd != front for each in found) and app_of(front) in OVERLAYS:
        listed, found = found, []
        visit(front, 0)
        found = [each._replace(solid=True) for each in found] + listed
    return found


def bring(window: Window, area: tuple[int, int, int, int]) -> bool:
    """창을 `area` 모니터로 데려와 맨 앞에 둔다. 앞으로 나왔으면 참."""
    hwnd, (left, top, right, bottom) = window.hwnd, area
    if window.minimized:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    rect = w.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    x, y = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
    if not (left <= x < right and top <= y < bottom):
        if big := user32.IsZoomed(hwnd):
            user32.ShowWindow(hwnd, 9)
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
        width, height = min(rect.right - rect.left, right - left), min(rect.bottom - rect.top, bottom - top)
        user32.SetWindowPos(hwnd, None, left + (right - left - width) // 2, top + (bottom - top - height) // 2,
                            width, height, 0x0004 | 0x0010)  # NOZORDER | NOACTIVATE
        if big:
            user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
    return focus(hwnd) or _push(hwnd)


def _push(hwnd: int, limit: float = 0.4) -> bool:
    """Windows는 방금 입력을 받은 앱에게만 창을 앞으로 내놓게 해 준다. 앞에 있는 창의 입력에 잠깐 붙어서 허락을 얻는다."""
    front, here = foreground(), kernel32.GetCurrentThreadId()
    there = user32.GetWindowThreadProcessId(front, None) if front and not user32.IsHungAppWindow(front) else 0
    user32.PeekMessageW(ctypes.byref(w.MSG()), None, 0, 0, 0)  # 메시지 줄이 없는 스레드는 붙을 수 없다. 부르면 생긴다
    joined = bool(there and there != here and user32.AttachThreadInput(here, there, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if joined:
            user32.AttachThreadInput(here, there, False)
    end = time.perf_counter() + limit
    while not (done := foreground() in (hwnd, user32.GetLastActivePopup(hwnd))) and time.perf_counter() < end:
        time.sleep(0.01)  # 창에 딸린 대화 상자가 떠 있으면 그것이 대신 앞에 온다
    return done


def focus(hwnd: int) -> bool:
    if hwnd and user32.IsWindow(hwnd):
        user32.SetForegroundWindow(hwnd)
    return foreground() == hwnd


def register_hotkey(modifiers: int, vk: int) -> bool:
    """전역 단축키를 부른 스레드에 등록한다. 눌리면 `hotkey_pressed()`가 참이 된다.

    키 상태를 살피는 것과 달리, 이렇게 받은 단축키라야 Windows가 우리 창을 앞으로 가져오게 해 준다."""
    return bool(user32.RegisterHotKey(None, 1, modifiers | 0x4000, vk))  # MOD_NOREPEAT


def hotkey_pressed() -> bool:
    message, pressed = w.MSG(), False
    while user32.PeekMessageW(ctypes.byref(message), None, 0x0312, 0x0312, 1):  # WM_HOTKEY, PM_REMOVE
        pressed = True
    return pressed


class Others:
    """들어온 입력 가운데 우리가 넣지 않은 키가 있는지 가린다.

    진짜 키보드의 신호에는 장치 번호가 있다. 원격 접속으로 친 키는 우리가 넣은 키처럼 장치 번호가 없으므로 우리가 넣은
    수보다 많이 왔는지로 안다. 휴대폰에서 원격으로 친 글자처럼 키 신호가 아예 없는 것은, 우리가 넣지도 않았고 마우스도
    움직이지 않았는데 Windows가 입력이 있었다고 하는 것으로 안다."""

    def __init__(self, own: Own) -> None:
        self.own = own
        self._came = own.keys  # 장치 번호 없이 들어온 키 신호의 수
        self._known = 0.0  # 마우스나 키 신호가 마지막으로 온 때
        self._tick: int | None = None  # Windows가 말하는 마지막 입력
        self._odd = self._odd_seen = 0.0  # 까닭을 모르는 입력이 있었던 때와 그것을 알아챈 때

    def spot(self, now: float, keys: list[int], mouse: bool, tick: int, last: float) -> bool:
        """`keys`는 키 신호마다의 장치 번호, `tick`과 `last`는 Windows가 말하는 마지막 입력의 번호와 때."""
        own = self.own
        self._known = now if keys or mouse else self._known
        self._came += sum(not device for device in keys)
        since, more = now - own.keys_at, self._came > own.keys
        if more or since > 0.3:
            self._came = own.keys  # 막혀서 들어가지 못한 키가 있어도 셈이 계속 어긋나지 않게 한다
        if any(keys) or (more and since > 0.15):  # 우리 키를 다른 프로그램이 바꿔 넣는 것은 곧바로 뒤따라온다
            return True

        fresh, self._tick = self._tick is not None and tick != self._tick, tick
        if fresh and not self._odd:
            self._odd, self._odd_seen = last, now
        if self._odd and max(self._known, own.at) > self._odd - 0.06:
            self._odd = 0.0
        elif self._odd and now - self._odd_seen > 0.04:  # 마우스 신호가 조금 늦게 올 수 있어 잠깐 기다린다
            self._odd = 0.0
            return True
        return False


class Keyboard:
    """사용자가 키보드를 만졌는지 알려 준다. 만들고 쓰고 닫는 일을 한 스레드에서 해야 한다.

    신호의 머리 부분만 받아 오고 어떤 키인지가 담긴 뒷부분은 아예 받지 않는다."""

    def __init__(self) -> None:
        self._window = user32.CreateWindowExW(0, "STATIC", None, 0, 0, 0, 0, 0, -3, None, None, None)  # 보이지 않는 창
        self.ready = bool(self._window) and self._register(0x0100, self._window)  # 다른 창이 앞에 있어도 받는다(RIDEV_INPUTSINK)
        self._others = Others(own)

    @staticmethod
    def _register(flags: int, window: int | None) -> bool:
        devices = (RAWINPUTDEVICE * 2)(*(RAWINPUTDEVICE(1, usage, flags, window) for usage in (2, 6)))  # 마우스, 키보드
        return bool(user32.RegisterRawInputDevices(devices, 2, ctypes.sizeof(RAWINPUTDEVICE)))

    def touched(self) -> bool:
        """지난번에 물은 뒤로 사용자가 키를 누르거나 뗐는가."""
        if not self.ready:
            return False
        keys, mouse = self.signals()
        info = LASTINPUTINFO(ctypes.sizeof(LASTINPUTINFO), 0)
        user32.GetLastInputInfo(ctypes.byref(info))
        now = time.perf_counter()
        ago = ((kernel32.GetTickCount() - info.dwTime) & 0xFFFFFFFF) / 1000
        return self._others.spot(now, keys, mouse, info.dwTime, now - ago)

    def signals(self) -> tuple[list[int], bool]:
        """그동안 온 키 신호마다의 장치 번호(프로그램이 만든 것은 0)와, 마우스 신호가 있었는지."""
        message, keys, mouse = w.MSG(), [], False
        while user32.PeekMessageW(ctypes.byref(message), self._window, 0x00FF, 0x00FF, 1):  # WM_INPUT
            header, size = RAWINPUTHEADER(), w.UINT(ctypes.sizeof(RAWINPUTHEADER))
            got = user32.GetRawInputData(message.lParam, 0x10000005, ctypes.byref(header), ctypes.byref(size), size)  # RID_HEADER
            if got == size.value and header.dwType == 1:
                keys.append(header.hDevice or 0)
            else:
                mouse = True
            user32.DispatchMessageW(ctypes.byref(message))  # Windows가 신호를 치우게 한다
        return keys, mouse

    def close(self) -> None:
        if self.ready:
            self._register(0x0001, None)  # RIDEV_REMOVE
        if self._window:
            user32.DestroyWindow(self._window)
        self.ready, self._window = False, None


def monitors() -> dict[str, tuple[int, int, int, int]]:
    """장치 이름 -> (left, top, right, bottom)."""
    found: dict[str, tuple[int, int, int, int]] = {}

    def visit(handle, _dc, _rect, _param):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(info)
        user32.GetMonitorInfoW(handle, ctypes.byref(info))
        r = info.rcMonitor
        found[info.szDevice] = (r.left, r.top, r.right, r.bottom)
        return True

    user32.EnumDisplayMonitors(None, None, _MONITORENUMPROC(visit), 0)
    return found


def hide_from_capture(hwnd: int) -> bool:
    """이 창을 화면 캡처에서 뺀다. 사람 눈에는 그대로 보인다."""
    return bool(user32.SetWindowDisplayAffinity(user32.GetAncestor(hwnd, 2) or hwnd, 0x11))


def make_click_through(hwnd: int) -> None:
    root = user32.GetAncestor(hwnd, 2) or hwnd
    style = user32.GetWindowLongPtrW(root, -20)
    # LAYERED | TRANSPARENT | TOOLWINDOW | NOACTIVATE
    user32.SetWindowLongPtrW(root, -20, style | 0x80000 | 0x20 | 0x80 | 0x08000000)


# ---------------------------------------------------------------- 가장자리가 매끄러운 투명 창


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("width", w.LONG), ("height", w.LONG), ("planes", w.WORD), ("bits", w.WORD),
                ("compression", w.DWORD), ("image", w.DWORD), ("xppm", w.LONG), ("yppm", w.LONG), ("used", w.DWORD),
                ("important", w.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("op", ctypes.c_ubyte), ("flags", ctypes.c_ubyte), ("alpha", ctypes.c_ubyte), ("format", ctypes.c_ubyte)]


gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
gdi32.CreateCompatibleDC.argtypes, gdi32.CreateCompatibleDC.restype = [w.HDC], w.HDC
gdi32.CreateDIBSection.argtypes = [w.HDC, ctypes.POINTER(BITMAPINFOHEADER), w.UINT, ctypes.POINTER(ctypes.c_void_p),
                                   w.HANDLE, w.DWORD]
gdi32.CreateDIBSection.restype = w.HBITMAP
gdi32.SelectObject.argtypes, gdi32.SelectObject.restype = [w.HDC, w.HGDIOBJ], w.HGDIOBJ
gdi32.DeleteObject.argtypes, gdi32.DeleteDC.argtypes = [w.HGDIOBJ], [w.HDC]
user32.UpdateLayeredWindow.argtypes = [w.HWND, w.HDC, ctypes.POINTER(w.POINT), ctypes.POINTER(w.SIZE), w.HDC,
                                       ctypes.POINTER(w.POINT), w.COLORREF, ctypes.POINTER(BLENDFUNCTION), w.DWORD]


def top(hwnd: int) -> int:
    return user32.GetAncestor(hwnd, 2) or hwnd


def add_style(hwnd: int, more: int, less: int = 0) -> None:
    style = user32.GetWindowLongPtrW(hwnd, -20)
    user32.SetWindowLongPtrW(hwnd, -20, style & ~less | more)


def darken_title(hwnd: int) -> None:
    """제목 줄을 어둡게."""
    ctypes.windll.dwmapi.DwmSetWindowAttribute(w.HWND(top(hwnd)), 20, ctypes.byref(ctypes.c_int(1)), 4)


def set_owner(hwnd: int, owner: int) -> None:
    """`hwnd`가 늘 `owner` 바로 위에 떠 있게 한다."""
    user32.SetWindowLongPtrW(hwnd, -8, owner)


gdi32.CreateRoundRectRgn.argtypes, gdi32.CreateRoundRectRgn.restype = [ctypes.c_int] * 6, w.HANDLE
user32.SetWindowRgn.argtypes = [w.HWND, w.HANDLE, w.BOOL]


def shape(hwnd: int, width: int, height: int, radius: int) -> None:
    """창을 모서리가 둥근 모양으로 깎는다. 가장자리는 매끄럽지 않다."""
    user32.SetWindowRgn(hwnd, gdi32.CreateRoundRectRgn(0, 0, width + 1, height + 1, radius * 2, radius * 2), True)


def put(hwnd: int, x: int, y: int, width: int, height: int) -> None:
    """창을 이 자리에 이 크기로. 앞뒤 차례와 초점은 그대로 둔다."""
    user32.SetWindowPos(hwnd, None, x, y, width, height, 0x4 | 0x10)


def set_shown(hwnd: int, shown: bool) -> None:
    user32.ShowWindow(hwnd, 4 if shown else 0)  # 보일 때도 앞에 있는 창은 그대로 둔다


def paint(hwnd: int, picture, x: int, y: int) -> bool:
    """창을 이 그림(높이 x 너비 x BGRA, 투명도를 미리 곱한 것) 그대로 보여 준다. 투명한 정도가 점마다 다를 수 있다.

    Tk가 창의 투명도를 먼저 정해 두면 Windows는 그 창에 그림을 받지 않는다. 투명 성질을 껐다 켜면 다시 받는다."""
    height, width = picture.shape[:2]
    head = BITMAPINFOHEADER(ctypes.sizeof(BITMAPINFOHEADER), width, -height, 1, 32)
    dc, bits = gdi32.CreateCompatibleDC(None), ctypes.c_void_p()
    bitmap = gdi32.CreateDIBSection(dc, ctypes.byref(head), 0, ctypes.byref(bits), None, 0)
    try:
        ctypes.memmove(bits, picture.ctypes.data, width * height * 4)
        before = gdi32.SelectObject(dc, bitmap)
        for again in (True, False):
            done = user32.UpdateLayeredWindow(hwnd, None, ctypes.byref(w.POINT(x, y)), ctypes.byref(w.SIZE(width, height)),
                                              dc, ctypes.byref(w.POINT(0, 0)), 0, ctypes.byref(BLENDFUNCTION(0, 0, 255, 1)), 2)
            if done or not again:
                break
            style = user32.GetWindowLongPtrW(hwnd, -20)
            user32.SetWindowLongPtrW(hwnd, -20, style & ~0x80000)
            user32.SetWindowLongPtrW(hwnd, -20, style | 0x80000)
        gdi32.SelectObject(dc, before)
        return bool(done)
    finally:
        gdi32.DeleteObject(bitmap)
        gdi32.DeleteDC(dc)
