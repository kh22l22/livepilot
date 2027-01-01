"""동작을 실행하기 직전의 검문소.

모델의 판단과 별개로 로컬에서 규칙으로 확인한다. 커서 아래 요소의 이름을 Windows UI Automation으로 읽어
전송·삭제·결제처럼 되돌리기 어려운 동작이면 사용자에게 먼저 묻고, 비밀번호 칸과 보안 창은 아예 막는다.
"""

from __future__ import annotations

import logging
import queue
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from . import win
from .words import t

log = logging.getLogger(__name__)

RISKY = re.compile(
    r"\b(send|submit|post|publish|share|delete|remove|erase|discard|empty|pay|purchase|buy|order|checkout|transfer|"
    r"withdraw|approve|accept|agree|sign|uninstall|format|reset|shut ?down|restart|unsubscribe|overwrite|replace)\b"
    r"|보내기|전송|발송|게시|등록|제출|공유|삭제|제거|지우기|비우기|결제|구매|주문|송금|이체|출금|승인|동의|서명|확정"
    r"|탈퇴|해지|포맷|초기화|시스템 종료|다시 시작|덮어쓰기|바꾸기",
    re.IGNORECASE,
)
BLOCKED_APPS = {"consent.exe", "credentialuibroker.exe", "logonui.exe", "1password.exe", "bitwarden.exe",
                "keepass.exe", "keepassxc.exe", "lastpass.exe", "dashlane.exe"}
CHAT_APPS = {"slack.exe", "teams.exe", "ms-teams.exe", "kakaotalk.exe", "discord.exe", "telegram.exe",
             "whatsapp.exe", "line.exe", "outlook.exe", "olk.exe"}
CHAT_TITLES = re.compile(r"gmail|slack|teams|outlook|kakao|discord|telegram|whatsapp|messenger|메일|채팅", re.IGNORECASE)
SHELL_APPS = {"windowsterminal.exe", "openconsole.exe", "conhost.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
              "wsl.exe", "mintty.exe"}
FILE_APPS = {"explorer.exe"}
RUN_TITLES = {"실행", "Run"}  # Win+R 창
TRASH = re.compile(r"휴지통|recycle bin", re.IGNORECASE)

# UI Automation 컨트롤 종류: 누르면 무언가 실행되는 것들
_ACTIONABLE = {50000: "버튼", 50005: "링크", 50011: "메뉴", 50031: "버튼"}
_SLIDER = 50015
PATIENCE, BRIEF = 2.0, 0.6  # 창이나 페이지가 막 바뀐 앱은 늦게 답한다. 그만큼(초) 기다려도 답이 없던 앱은 다시 답할 때까지 잠깐만 기다린다


@dataclass(frozen=True)
class Target:
    name: str = ""
    kind: int = 0
    password: bool = False
    app: str = ""
    title: str = ""
    unknown: bool = False  # 시간 안에 확인하지 못했다


@dataclass(frozen=True)
class Verdict:
    action: str  # allow | ask | block
    reason: str = ""
    key: str = ""  # 같은 대상에 대한 허용을 기억하는 열쇠


ALLOW = Verdict("allow")


@dataclass(frozen=True)
class Slider:
    left: int  # 화면에서의 왼쪽 끝과 오른쪽 끝(픽셀)
    right: int
    low: float
    high: float
    value: Callable[[], float | None]


class Inspector:
    """UI Automation은 느린 앱에서 멈출 수 있어 전용 스레드에서 돌리고 시간 제한을 둔다."""

    def __init__(self) -> None:
        self._jobs: queue.Queue = queue.Queue()
        self._mute: set[str] = set()  # 끝까지 기다려도 답이 없던 앱
        self._range = None  # 마지막으로 찾은 슬라이더. 그 스레드에서만 쓴다
        ready: queue.Queue = queue.Queue()
        threading.Thread(target=self._loop, args=(ready,), name="uia", daemon=True).start()
        if error := ready.get(timeout=20):  # 안전 확인 없이 동작하느니 시작하지 않는다
            raise RuntimeError(t("안전 확인 기능(UI Automation)을 시작하지 못했습니다: {}", error))

    def _loop(self, ready: queue.Queue) -> None:
        try:
            # comtypes는 처음 불러올 때 그 스레드의 COM 방식을 정해 버리므로 먼저 알려 둔다.
            sys.coinit_flags = 0  # COINIT_MULTITHREADED
            import comtypes
            import comtypes.client

            comtypes.CoInitializeEx(comtypes.COINIT_MULTITHREADED)
            comtypes.client.GetModule("UIAutomationCore.dll")
            from comtypes.gen import UIAutomationClient as uia

            automation = comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)
            walker = automation.ControlViewWalker
            automation.GetRootElement()
        except Exception as error:
            ready.put(error)
            return
        ready.put(None)
        while True:
            read, reply, tries, end = self._jobs.get()
            if time.perf_counter() > end:  # 묻던 쪽이 이미 떠났다. 밀린 것을 마저 하면 다음 확인까지 늦어진다
                continue
            try:
                reply.put(read(automation, walker, uia))
            except Exception as error:
                # 앱이 마침 입력을 처리하는 중이면 잠깐 거절될 수 있다. 다시 해도 안 되면 '확인 못 함'으로 남긴다.
                log.info("요소 정보를 읽지 못했습니다: %s", error)
                if tries > 1 and time.perf_counter() + 0.02 < end:
                    time.sleep(0.02)
                    self._jobs.put((read, reply, tries - 1, end))
                else:
                    reply.put(None)

    def _ask(self, read: Callable, timeout: float, tries: float = 3):
        reply: queue.Queue = queue.Queue()
        self._jobs.put((read, reply, tries, time.perf_counter() + timeout))
        try:
            return reply.get(timeout=timeout)
        except queue.Empty:
            return None

    def _look(self, point: tuple[int, int] | None, hwnd: int, timeout: float | None) -> Target:
        app, title = win.app_of(hwnd), win.window_title(hwnd)
        timeout = timeout or (BRIEF if app in self._mute else PATIENCE)
        found = self._ask(lambda automation, walker, uia: _element(automation, walker, uia, point), timeout, float("inf"))
        (self._mute.discard if found else self._mute.add)(app)
        return Target(*found, app, title) if found else Target(app=app, title=title, unknown=True)

    def slider(self, x: int, y: int, timeout: float = 0.6) -> Slider | None:
        """그 자리의 재생 막대 같은 것. 앱이 알려 주면 그 양 끝과 지금 값을 어림하지 않고 알 수 있다."""
        def read(automation, walker, uia) -> tuple | None:
            element, up = automation.ElementFromPoint(uia.tagPOINT(x, y)), 0
            while element and element.CurrentControlType != _SLIDER:
                if up == 3:
                    return None
                element, up = walker.GetParentElement(element), up + 1
            pattern = element and element.GetCurrentPattern(uia.UIA_RangeValuePatternId)
            if not pattern:
                return None
            self._range, box = pattern.QueryInterface(uia.IUIAutomationRangeValuePattern), element.CurrentBoundingRectangle
            return box.left, box.right, self._range.CurrentMinimum, self._range.CurrentMaximum
        found = self._ask(read, timeout)
        return Slider(*found, lambda: self._ask(lambda *_: self._range.CurrentValue, 0.2)) if found else None

    def at(self, x: int, y: int, timeout: float | None = None) -> Target:
        return self._look((x, y), win.window_at(x, y), timeout)

    def focused(self, timeout: float | None = None) -> Target:
        return self._look(None, win.foreground(), timeout)


def _element(automation, walker, uia, point: tuple[int, int] | None) -> tuple[str, int, bool]:
    """그 자리에 있는 것, `point`가 없으면 키 입력을 받는 것의 이름과 종류, 비밀번호 칸인지."""
    element = automation.GetFocusedElement() if point is None else automation.ElementFromPoint(uia.tagPOINT(*point))
    name, kind = element.CurrentName or "", element.CurrentControlType
    password = bool(element.CurrentIsPassword)
    # 버튼 속 글자나 아이콘을 짚었다면 버튼 자체를 찾아 올라간다.
    parent, depth = element, 0
    while kind not in _ACTIONABLE and depth < 3:
        parent, depth = walker.GetParentElement(parent), depth + 1
        if not parent:
            break
        if parent.CurrentControlType in _ACTIONABLE:
            name, kind = parent.CurrentName or name, parent.CurrentControlType
    return name.strip(), kind, password


def is_button(target: Target) -> bool:
    return target.kind in _ACTIONABLE


def judge_click(target: Target) -> Verdict:
    if target.app in BLOCKED_APPS:
        return Verdict("block", t("보안 창({})은 사용자가 직접 조작해야 합니다.", target.app))
    if target.unknown:
        return _unsure(target)
    if target.kind in _ACTIONABLE and len(target.name) <= 60 and RISKY.search(target.name):
        kind = t(_ACTIONABLE[target.kind])
        return Verdict("ask", t("'{}' {}을(를) 누르려고 합니다. ({})", target.name, kind, target.title or target.app),
                       f"click:{target.app}:{target.name}")
    return ALLOW


def _unsure(target: Target) -> Verdict:
    """확인하지 못한 것을 안전하다고 치지 않는다. 느린 앱은 '계속 허용'으로 한 번만 물으면 된다."""
    return Verdict("ask", t("조작할 대상이 무엇인지 확인하지 못했습니다. 진행할까요? ({})", target.title or target.app),
                   f"unknown:{target.app}")


def judge_drop(target: Target) -> Verdict:
    if target.app in BLOCKED_APPS:
        return Verdict("block", t("보안 창({})은 사용자가 직접 조작해야 합니다.", target.app))
    if TRASH.search(target.name) or TRASH.search(target.title):
        return Verdict("ask", t("휴지통으로 끌어다 놓으려고 합니다."))
    return ALLOW


def judge_keyboard(target: Target, text: str = "", combo: str = "") -> Verdict:
    """`text`는 입력할 글, `combo`는 누를 키 조합."""
    if target.app in BLOCKED_APPS:
        return Verdict("block", t("보안 창({})은 사용자가 직접 조작해야 합니다.", target.app))
    if target.unknown:
        return _unsure(target)
    if target.password and (text or len(combo) == 1):
        return Verdict("block", t("비밀번호 칸에는 입력하지 않습니다. 사용자가 직접 입력해야 합니다."))
    keys = {k.strip().lower() for k in combo.split("+")}
    enter = "\n" in text or bool(keys & {"return", "enter", "kp_enter"})
    if enter and (target.app in SHELL_APPS or (target.app in FILE_APPS and target.title in RUN_TITLES)):
        return Verdict("ask", t("명령을 실행하려고 합니다. ({})", target.title or target.app))
    if (enter and "shift" not in keys and (target.app in CHAT_APPS or CHAT_TITLES.search(target.title))
            or keys == {"alt", "s"} and target.app in CHAT_APPS):
        return Verdict("ask", t("메시지가 전송될 수 있습니다. ({})", target.title or target.app))
    if keys & {"delete", "del"} and ("shift" in keys or target.app in FILE_APPS):
        return Verdict("ask", t("선택한 항목을 삭제하려고 합니다. ({})", target.title or target.app))
    return ALLOW
