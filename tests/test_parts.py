"""좌표, 키, 안전 규칙, 화면 감시, 음성 구간 나누기."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from livepilot import clip, config, guard, pen, voice, win
from livepilot.body import Body
from livepilot.guard import Target
from livepilot.hands import Hands, Interrupted, UserWatch, parse_keys
from livepilot.win import Others, Own
from livepilot.screen import Frame, Screen, fit


@pytest.fixture
def screen() -> Screen:
    """캡처 장치 없이 프레임을 손으로 넣는 화면. 왼쪽 보조 모니터에 있다고 친다."""
    made = Screen.__new__(Screen)
    made.left, made.top, made.width, made.height = -2560, 0, 2560, 1440
    made.size = fit(2560, 1440)
    made._cond, made._frame, made._thumb = threading.Condition(), None, None
    made.last_change, made._changes = 0.0, []
    show(made, 0)
    return made


def show(screen: Screen, value: int, box=None) -> None:
    image = np.zeros((1440, 2560, 3), np.uint8) if screen._frame is None else screen._frame.image.copy()
    x0, y0, x1, y1 = box or (0, 0, 2560, 1440)
    image[y0:y1, x0:x1] = value
    screen._publish(image, time.perf_counter())


def test_size_fits_every_shape():
    assert fit(2560, 1440) == (1280, 720)
    assert fit(1920, 1200) == (1280, 800)
    assert fit(1440, 2560) == (720, 1280)
    assert fit(1024, 768) == (1024, 768)


def test_coordinates_land_on_the_right_monitor(screen):
    assert screen.to_desktop([0, 0]) == (-2559, 1)
    assert screen.to_desktop([1279, 719]) == (-1, 1439)
    assert screen.from_desktop(*screen.to_desktop([640, 360])) == (640, 360)
    for outside in ([1280, 0], [0, 720], [-1, 5]):
        with pytest.raises(ValueError):
            screen.to_desktop(outside)


@pytest.mark.parametrize("combo, codes", [("ctrl+shift+t", [17, 16, 84]), ("Return", [13]), ("ctrl++", [17, 16, 187]),
                                          ("alt+F4", [18, 115]), ("super+r", [91, 82]), ("Page_Down", [34])])
def test_keys(combo, codes):
    assert parse_keys(combo) == codes


def test_unknown_key():
    with pytest.raises(ValueError):
        parse_keys("ctrl+banana")


@pytest.mark.parametrize("name, action", [
    ("보내기", "ask"), ("Send", "ask"), ("Delete permanently", "ask"), ("결제하기", "ask"), ("휴지통 비우기", "ask"),
    ("다음", "allow"), ("Sender name", "allow"), ("검색", "allow"), ("Reorder columns", "allow")])
def test_risky_names(name, action):
    assert guard.judge_click(Target(name=name, kind=50000, app="app.exe")).action == action


def test_only_things_that_act_are_risky():
    assert guard.judge_click(Target(name="삭제된 항목을 보내기 전에", kind=50020)).action == "allow"  # 그냥 글
    assert guard.judge_click(Target(app="consent.exe")).action == "block"


@pytest.mark.parametrize("app, title, combo, action", [
    ("windowsterminal.exe", "PowerShell", "Return", "ask"),
    ("explorer.exe", "실행", "Return", "ask"),
    ("slack.exe", "Slack", "ctrl+Return", "ask"),
    ("slack.exe", "Slack", "shift+Return", "allow"),
    ("chrome.exe", "받은편지함 - Gmail", "Return", "ask"),
    ("chrome.exe", "검색 - Google", "Return", "allow"),
    ("explorer.exe", "다운로드", "Delete", "ask"),
    ("notepad.exe", "메모장", "Delete", "allow"),
    ("outlook.exe", "새 메일", "alt+s", "ask"),
])
def test_keyboard_rules(app, title, combo, action):
    assert guard.judge_keyboard(Target(app=app, title=title), combo=combo).action == action


def test_unchecked_target_is_never_assumed_safe():
    slow = Target(app="slow.exe", unknown=True)
    assert guard.judge_click(slow).action == guard.judge_keyboard(slow, text="x").action == "ask"


@pytest.fixture
def busy(monkeypatch):
    """앱이 답하는 방식을 바꿔 끼울 수 있는 안전 확인. 진짜 창은 읽지 않는다."""
    monkeypatch.setattr(win, "app_of", lambda hwnd: "busy.exe")
    monkeypatch.setattr(win, "window_title", lambda hwnd: "")
    inspector = guard.Inspector()

    def answers(how) -> guard.Inspector:
        monkeypatch.setattr(guard, "_element", lambda *_: how() or ("삭제", 50000, False))
        return inspector

    return answers


def test_a_busy_app_is_waited_for_before_asking(busy):
    target = busy(lambda: time.sleep(1.0)).at(1, 1)  # 페이지가 막 열려 늦게 답한다
    assert not target.unknown and guard.judge_click(target).key == "click:busy.exe:삭제"  # 기다려서 본 것도 똑같이 가린다
    until = time.perf_counter() + 0.8

    def refuse() -> None:
        if time.perf_counter() < until:
            raise OSError("application is busy")

    assert not busy(refuse).focused().unknown


def test_an_app_that_never_answers_is_asked_about_and_then_waited_for_briefly(busy, monkeypatch):
    monkeypatch.setattr(guard, "PATIENCE", 0.5)
    monkeypatch.setattr(guard, "BRIEF", 0.1)

    def took(inspector) -> tuple[bool, float]:
        started = time.perf_counter()
        return inspector.at(1, 1).unknown, time.perf_counter() - started

    def refuse() -> None:
        raise OSError("application is busy")

    first, later = took(busy(refuse)), took(busy(refuse))
    assert first[0] and first[1] >= 0.45 and later[0] and later[1] < 0.4
    assert not busy(lambda: None).at(1, 1).unknown and not busy(lambda: time.sleep(0.3)).at(1, 1).unknown  # 답하면 다시 넉넉히


def test_inspector_works_when_it_is_the_first_to_use_com():
    """COM을 처음 쓰는 스레드가 안전 확인 스레드여도 살아 있어야 한다."""
    code = ("import sys; sys.path.insert(0, r'%s'); from livepilot import guard; "
            "target = guard.Inspector().at(5, 5, timeout=5); print(target.unknown, bool(target.app))")
    done = subprocess.run([sys.executable, "-c", code % Path(guard.__file__).parent.parent], capture_output=True,
                          text=True, timeout=30)
    assert done.stdout.split() == ["False", "True"], done.stderr


def test_newline_in_typed_text_counts_as_enter():
    chat = Target(app="kakaotalk.exe", title="채팅")
    assert guard.judge_keyboard(chat, text="안녕").action == "allow"
    assert guard.judge_keyboard(chat, text="안녕\n").action == "ask"


def test_password_field():
    box = Target(password=True, app="app.exe")
    assert guard.judge_keyboard(box, text="x").action == guard.judge_keyboard(box, combo="x").action == "block"
    assert guard.judge_keyboard(box, combo="Tab").action == "allow"


def test_cost():
    usage = SimpleNamespace(input_tokens=1000, cache_creation_input_tokens=2000, cache_read_input_tokens=100_000,
                            output_tokens=500)
    assert config.TIERS["opus"].cost(usage) == pytest.approx(0.004 + 0.010 + 0.020 + 0.010)


# ---------------------------------------------------------------- 화면이 멈추기를 기다리기


def test_settle_returns_early_when_nothing_happens(screen):
    started = time.perf_counter()
    screen.settle(started)
    assert 0.14 < time.perf_counter() - started < 0.25


def test_settle_waits_for_the_last_change(screen):
    started = time.perf_counter()
    for number, delay in enumerate((0.05, 0.10, 0.15)):
        threading.Timer(delay, show, (screen, 60 * (number + 1))).start()
    assert screen.settle(started).image[0, 0, 0] == 180


def test_settle_does_not_wait_for_a_moving_picture(screen):
    started = time.perf_counter()
    show(screen, 90)
    screen.settle(started, restless=True)
    assert time.perf_counter() - started < 0.25


# ---------------------------------------------------------------- watch


@pytest.fixture
def body(screen, desk) -> Body:
    calm = SimpleNamespace(at=lambda x, y: Target(), focused=lambda: Target())
    return Body(screen, Hands(glide=0), calm, dodge=lambda x, y: None)


def test_watch_clicks_the_moment_the_color_appears(body, screen, desk):
    threading.Timer(0.2, show, (screen, 255, (200, 200, 300, 300))).start()
    started = time.perf_counter()
    said = body.act("watch", {"region": [100, 100, 150, 150], "until": "color", "color": "#ffffff", "timeout_s": 3,
                              "then": {"action": "left_click", "coordinate": [640, 360]}})
    assert "Condition met" in said and desk.clicks() == [(-1279, 721)]
    assert time.perf_counter() - started < 0.3


def test_watch_ignores_changes_outside_the_region(body, screen):
    threading.Timer(0.05, show, (screen, 255, (1000, 1000, 1200, 1200))).start()
    with pytest.raises(TimeoutError):
        body.act("watch", {"region": [100, 100, 150, 150], "until": "change", "timeout_s": 0.3})


def test_watch_until_stable(body, screen):
    for number in range(5):
        threading.Timer(0.06 * number, show, (screen, 50 * (number + 1))).start()
    started = time.perf_counter()
    body.act("watch", {"region": [0, 0, 100, 100], "until": "stable", "timeout_s": 3, "stable_s": 0.2})
    assert 0.4 < time.perf_counter() - started < 0.7


def test_watch_never_fires_a_risky_click(body, desk):
    body.inspector = SimpleNamespace(at=lambda x, y: Target(name="보내기", kind=50000), focused=lambda: Target())
    with pytest.raises(PermissionError):
        body.act("watch", {"region": [0, 0, 9, 9], "until": "change", "timeout_s": 1,
                           "then": {"action": "left_click", "coordinate": [5, 5]}})
    assert desk.clicks() == []


# ---------------------------------------------------------------- 준비될 때까지만 기다리기


def test_wait_ready_returns_when_the_screen_comes_to_rest(body, screen):
    body.acted_at = time.perf_counter()
    for number, delay in enumerate((0.2, 0.35, 0.5)):
        threading.Timer(delay, show, (screen, 60 * (number + 1))).start()
    started = time.perf_counter()
    assert "Ready" in body.act("wait_ready", {"timeout_s": 5})
    assert 0.85 < time.perf_counter() - started < 1.1


def test_wait_ready_waits_for_the_new_window(body, screen, desk, monkeypatch):
    """시작 메뉴가 닫히는 것에 속지 않고 앱 창이 뜰 때까지 기다린다."""
    front = {"hwnd": 1}
    apps = {1: "old.exe", 2: "searchhost.exe", 3: "mspaint.exe"}
    monkeypatch.setattr(win, "foreground", lambda: front["hwnd"])
    monkeypatch.setattr(win, "window_pid", lambda hwnd: hwnd)
    monkeypatch.setattr(win, "process_name", lambda pid: apps[pid])
    monkeypatch.setattr(win, "window_title", lambda hwnd: "창")
    monkeypatch.setattr(win, "busy", lambda: False)

    def arrive(hwnd, value):
        front["hwnd"] = hwnd
        time.sleep(0.05)  # 창이 먼저 앞으로 나오고 내용은 조금 뒤에 그려진다
        show(screen, value)

    body.begin()
    arrive(2, 50)
    body.acted_at = started = time.perf_counter()
    threading.Timer(0.1, arrive, (1, 100)).start()
    threading.Timer(0.8, arrive, (3, 200)).start()
    assert "Ready" in body.act("wait_ready", {"new_window": True})
    assert 1.05 < time.perf_counter() - started < 1.3


def test_wait_ready_sees_a_document_open_in_the_same_window(body, screen, desk, monkeypatch):
    """엑셀은 시작 화면이던 창에서 그대로 새 문서를 연다. 제목만 바뀐다."""
    title = {"now": "Excel"}
    monkeypatch.setattr(win, "window_pid", lambda hwnd: 5)
    monkeypatch.setattr(win, "process_name", lambda pid: "excel.exe")
    monkeypatch.setattr(win, "window_title", lambda hwnd: title["now"])
    monkeypatch.setattr(win, "busy", lambda: False)
    body.begin()
    body.act("key", {"text": "Return"})

    def opened():
        title["now"] = "통합 문서1 - Excel"
        show(screen, 90)

    threading.Timer(0.5, opened).start()
    started = time.perf_counter()
    assert "Ready" in body.act("wait_ready", {"new_window": True})
    assert 0.7 < time.perf_counter() - started < 1.0


def test_wait_ready_does_not_wait_again_after_a_paste(body, screen, desk, monkeypatch):
    monkeypatch.setattr(win, "busy", lambda: False)
    monkeypatch.setattr(clip, "save", lambda: None)
    monkeypatch.setattr(clip, "put", lambda text, table=None: None)
    monkeypatch.setattr(clip, "restore", lambda kept: None)
    threading.Timer(0.1, show, (screen, 120)).start()
    body.act("paste", {"text": "표"})
    started = time.perf_counter()
    assert "Ready" in body.act("wait_ready", {})
    assert time.perf_counter() - started < 0.6


def test_wait_ready_does_not_wait_forever_for_nothing(body, monkeypatch):
    monkeypatch.setattr(win, "busy", lambda: False)
    body.acted_at = started = time.perf_counter()
    assert "Nothing changed" in body.act("wait_ready", {"timeout_s": 30})
    assert time.perf_counter() - started < 1.6
    started = time.perf_counter()
    assert "No new window" in body.act("wait_ready", {"timeout_s": 30, "new_window": True})  # 앱은 늦게 뜰 수 있다
    assert 1.9 < time.perf_counter() - started < 2.4


def test_a_window_that_opens_behind_the_panel_is_noticed(body, screen, desk, monkeypatch):
    """사용자가 패널에 글을 치는 중이라 패널이 앞에 있어도, 새로 뜬 창을 알아본다."""
    monkeypatch.setattr(win, "busy", lambda: False)
    front, pids = [5], {5: win.OWN_PID, 1: 100, 2: 200}
    monkeypatch.setattr(win, "foreground", lambda: front[0])
    monkeypatch.setattr(win, "window_pid", pids.get)
    monkeypatch.setattr(win, "window_title", lambda hwnd: f"창 {hwnd}")
    body.window = 1
    body.begin()

    def opened():
        body.window = 2
        show(screen, 90)

    threading.Timer(0.3, opened).start()
    body.acted_at = time.perf_counter()
    assert "Ready" in body.act("wait_ready", {"new_window": True})


# ---------------------------------------------------------------- 펜


def later(seconds: float, work) -> None:
    """`seconds`초 뒤에 한다. 화면을 늦게 그리는 앱을 흉내 낸다."""
    threading.Timer(seconds, work).start() if seconds else work()


def trace(body, desk, monkeypatch, ink=True, late=0.0) -> list:
    """펜을 대고 지나간 자리를 획마다 모으고, `ink`가 참을 돌려주는 획은 `late`초 뒤에 화면에 검은 선으로 찍는다."""
    strokes, move, mouse, drying = [], win.move_cursor, win.mouse_event, threading.Lock()
    show(body.screen, 255)

    def moved(x, y):
        move(x, y)
        if strokes and strokes[-1][1]:
            strokes[-1][0].append((x, y))

    def pressed(flags, *rest, **more):
        mouse(flags, *rest, **more)
        if flags == win.LDOWN:
            strokes.append([[desk.at], True])
        elif flags == win.LUP:
            strokes[-1][1] = False
            if ink is True or ink and ink(len(strokes)):
                later(late, lambda line=np.array(strokes[-1][0], np.int32): stain(line - (body.screen.left, body.screen.top)))

    def stain(line):
        with drying:
            image = body.screen.frame.image.copy()
            cv2.polylines(image, [line], False, (0, 0, 0), 4)
            body.screen._publish(image, time.perf_counter())

    monkeypatch.setattr(win, "move_cursor", moved)
    monkeypatch.setattr(win, "mouse_event", pressed)
    return strokes


def test_handwriting_is_quick_and_stays_in_its_region(body, desk, monkeypatch):
    strokes = trace(body, desk, monkeypatch)
    started = time.perf_counter()
    assert body.act("handwrite", {"text": "안읽음 9 / 오늘 4", "region": [100, 100, 600, 200]}) == "OK"
    assert time.perf_counter() - started < 3
    assert len(strokes) > 15 and not any(down for _, down in strokes)
    points = np.array([point for stroke, _ in strokes for point in stroke])
    low, high = body.screen.to_desktop([100, 100]), body.screen.to_desktop([600, 200])
    assert (points >= np.array(low) - 1).all() and (points <= np.array(high) + 1).all()
    assert np.ptp(points[:, 0]) > 0.5 * (high[0] - low[0])
    steps = [np.hypot(*np.diff(np.array(stroke), axis=0).T).max() for stroke, _ in strokes]
    assert max(steps) < 9  # 획 중간에 건너뛰는 곳이 없다


def test_long_text_wraps_and_impossible_text_is_refused():
    region = (0, 0, 600, 300)
    lines = pen.write("회의는 내일 오후 3시에 시작합니다. 늦지 않게 와 주세요!", region)
    assert np.vstack(lines)[:, 1].max() > 150
    with pytest.raises(ValueError, match="too small"):
        pen.write("아주 긴 글" * 50, (0, 0, 50, 10))


def test_short_text_does_not_leave_one_word_on_its_own_line():
    lines = pen.write("안읽음 9 / 오늘 4", (0, 0, 1080, 350), neat=True)
    last = max(lines, key=lambda line: line[:, 0].max())
    assert last[:, 0].max() > 800 and np.vstack(lines)[:, 1].max() < 200


def test_every_letter_has_strokes():
    for char in "가힣뷁꽃왜쌍ABCxyz0123456789.,!?@#%()":
        assert pen.glyph(char)[0], char


def test_closed_shapes_end_where_they_start(body, desk, monkeypatch):
    strokes = trace(body, desk, monkeypatch)
    body.act("draw", {"strokes": [[300, 200, 200, 300, 300, 400, 400, 300, 300, 200], [500, 500]]})
    assert len(strokes) == 2 and strokes[0][0][0] == strokes[0][0][-1]


def test_pen_never_starts_on_a_button(body, desk):
    body.inspector = SimpleNamespace(at=lambda x, y: Target(name="저장", kind=50000), focused=lambda: Target())
    with pytest.raises(ValueError, match="button"):
        body.judge("draw", {"strokes": [[300, 200, 400, 200]]})


def test_drawing_can_be_stopped_midway(body, desk, monkeypatch):
    strokes = trace(body, desk, monkeypatch)
    threading.Timer(0.15, body.hands.stop.set).start()
    with pytest.raises(Interrupted):
        body.act("draw", {"strokes": [[100, y, 1200, y] for y in range(100, 600, 20)]})
    assert len(strokes) < 5 and not strokes[-1][1] and not body.hands.holding


def test_escape_twice_stops_while_the_pen_is_moving(body, desk, monkeypatch):
    """펜이 쉬지 않고 버튼을 누르는 동안에도 사용자의 Esc를 알아챈다."""
    trace(body, desk, monkeypatch)
    keys = {"escape": False}
    monkeypatch.setattr(win, "is_down", lambda vk: vk == win.VK_ESCAPE and keys["escape"])
    monkeypatch.setattr(win, "register_hotkey", lambda *_: False)
    monkeypatch.setattr(win, "hotkey_pressed", lambda: False)
    watch = UserWatch(body.hands, on_takeover=lambda how: None, on_look=lambda: None, on_stop=body.hands.stop.set,
                      on_hotkey=lambda: None)
    watch.start()
    for number, down in enumerate((True, False, True, False)):
        threading.Timer(0.2 + 0.06 * number, keys.__setitem__, ("escape", down)).start()
    try:
        with pytest.raises(Interrupted):
            body.act("draw", {"strokes": [[100, y, 130, y] for y in range(100, 700, 3)]})
    finally:
        watch.close()


def test_pen_stops_as_soon_as_strokes_leave_no_mark(body, desk, monkeypatch):
    """다섯째 획부터 찍히지 않으면 나머지를 다 긋기 전에 멈춘다."""
    strokes = trace(body, desk, monkeypatch, ink=lambda number: number < 5)
    with pytest.raises(ValueError, match="no mark"):
        body.act("draw", {"strokes": [[100, y, 400, y] for y in range(100, 700, 15)]})
    assert 7 <= len(strokes) < 14 and not body.hands.holding


@pytest.mark.parametrize("late", [0.35, 0.8])
def test_an_app_that_draws_late_is_waited_for(body, desk, monkeypatch, late):
    """그림판은 획을 0.3초 넘게 늦게 그리기도 한다. 그래도 끝까지 쓰고, 못 썼다고 하지 않는다."""
    strokes = trace(body, desk, monkeypatch, late=late)
    assert body.act("draw", {"strokes": [[100, y, 300, y] for y in range(100, 580, 40)]}) == "OK"
    assert len(strokes) == 12
    assert body.act("draw", {"strokes": [[400, 100, 600, 100]]}) == "OK"  # 획이 적어도 마찬가지다


def test_grabbing_the_mouse_while_waiting_for_the_ink_stops_the_pen(body, desk, monkeypatch):
    strokes = trace(body, desk, monkeypatch, ink=False)
    threading.Timer(1.0, lambda: setattr(desk, "at", (2500, 1400))).start()
    with pytest.raises(Interrupted):
        body.act("draw", {"strokes": [[100, y, 130, y] for y in range(100, 700, 15)]})
    assert len(strokes) < 14


def test_strokes_that_did_not_show_are_reported(body, desk, monkeypatch):
    trace(body, desk, monkeypatch, ink=lambda number: number != 2)
    said = body.act("draw", {"strokes": [[100, y, 400, y] for y in (100, 200, 300)]})
    assert said.startswith("OK, but 1 of 3") and "number 2" in said


def paint(body, desk, monkeypatch, gap: int, late=0.0) -> None:
    """네모가 그려진 종이. 오른쪽 변에 `gap`픽셀만큼 틈이 있고, 누르면 `late`초 뒤에 빨갛게 채워지고 Ctrl+Z로 되돌아간다."""
    image = np.full((1440, 2560, 3), 255, np.uint8)
    cv2.rectangle(image, (600, 400), (1000, 800), (0, 0, 0), 5)
    if gap:
        image[600:600 + gap, 995:1006] = 255
    body.screen._publish(image, time.perf_counter())
    past, keys, mouse = [image], [], win.mouse_event

    def pressed(flags, *rest, **more):
        mouse(flags, *rest, **more)
        if flags == win.LDOWN:
            wet = past[-1].copy()
            cv2.floodFill(wet, None, (desk.at[0] - body.screen.left, desk.at[1] - body.screen.top), (0, 0, 255))
            past.append(wet)
            later(late, lambda: body.screen._publish(wet, time.perf_counter()))

    def key(vk, up):
        keys.append((vk, up))
        if keys[-2:] == [(0x11, False), (0x5A, False)] and len(past) > 1:
            past.pop()
            later(late, lambda: body.screen._publish(past[-1], time.perf_counter()))

    monkeypatch.setattr(win, "mouse_event", pressed)
    monkeypatch.setattr(win, "key_event", key)


SQUARE = {"at": [400, 300], "within": [300, 200, 500, 400]}


def test_fill_colors_a_closed_area(body, desk, monkeypatch):
    paint(body, desk, monkeypatch, gap=0)
    started = time.perf_counter()
    assert body.act("fill", {"areas": [SQUARE]}) == "OK"
    assert time.perf_counter() - started < 0.4
    assert tuple(body.screen.frame.image[600, 800]) == (0, 0, 255)


def test_color_that_comes_late_is_waited_for(body, desk, monkeypatch):
    """단추에서 마우스가 떠난 자국만 먼저 나타나고 색은 0.4초 뒤에 칠해진다. 첫 칸의 색을 둘째 칸의 실수로 보면 안 된다."""
    paint(body, desk, monkeypatch, gap=0, late=0.4)
    mouse = win.mouse_event

    def pressed(flags, *rest, **more):
        if flags == win.LDOWN:
            image = body.screen.frame.image.copy()
            image[20:60, 20:60] = 255 - image[20:60, 20:60]
            body.screen._publish(image, time.perf_counter())
        mouse(flags, *rest, **more)

    monkeypatch.setattr(win, "mouse_event", pressed)
    outside = {"at": [100, 600], "within": [0, 0, 1279, 719]}
    assert body.act("fill", {"areas": [SQUARE, outside]}) == "OK"


def test_an_outline_that_bulges_past_its_points_is_not_a_leak(body, desk, monkeypatch):
    """부드럽게 이은 네모는 모델이 준 네 점보다 한 변의 12%쯤 바깥까지 나간다. 진짜 그림판에서 제대로 칠한 것을 되돌렸다."""
    paint(body, desk, monkeypatch, gap=0)
    assert body.act("fill", {"areas": [{"at": [400, 300], "within": [320, 220, 480, 380]}]}) == "OK"
    paint(body, desk, monkeypatch, gap=0)
    with pytest.raises(ValueError, match="leaked"):  # 훨씬 넓게 번진 것은 샌 것이다
        body.act("fill", {"areas": [{"at": [400, 300], "within": [350, 250, 450, 350]}]})


def test_a_late_leak_is_taken_back_and_reported_as_undone(body, desk, monkeypatch):
    paint(body, desk, monkeypatch, gap=24, late=0.4)
    with pytest.raises(ValueError, match="leaked.*undone at once"):
        body.act("fill", {"areas": [SQUARE]})


def test_leaking_color_is_taken_back_at_once(body, desk, monkeypatch):
    paint(body, desk, monkeypatch, gap=8)
    started = time.perf_counter()
    with pytest.raises(ValueError, match="undone at once") as error:
        body.act("fill", {"areas": [SQUARE, {"at": [900, 600], "within": [850, 550, 950, 650]}]})
    assert time.perf_counter() - started < 0.6 and len(desk.clicks()) == 1
    x, y = eval(str(error.value).split("near ")[1].split("]")[0] + "]")
    assert abs(x - 500) < 12 and abs(y - 302) < 12  # 틈이 있는 자리를 짚어 준다
    assert (body.screen.frame.image[100, 100] == 255).all()


def test_color_that_lands_elsewhere_is_taken_back(body, desk, monkeypatch):
    """누른 자리는 그대로인데 다른 곳이 칠해졌을 때 '이미 그 색'이라고 넘기면 안 된다."""
    paint(body, desk, monkeypatch, gap=0)
    flood = cv2.floodFill
    monkeypatch.setattr(cv2, "floodFill", lambda image, mask, at, color: flood(image, mask, (5, 5), color))
    with pytest.raises(ValueError, match="somewhere else.*undone at once"):
        body.act("fill", {"areas": [SQUARE]})
    assert (body.screen.frame.image[100, 100] == 255).all()


def test_fill_on_a_line_is_not_taken_for_a_filled_area(body, desk, monkeypatch):
    paint(body, desk, monkeypatch, gap=0)
    with pytest.raises(ValueError, match="on a line"):
        body.act("fill", {"areas": [{**SQUARE, "at": [300, 300]}]})


def test_fill_never_presses_a_button(body):
    body.inspector = SimpleNamespace(at=lambda x, y: Target(name="저장", kind=50000), focused=lambda: Target())
    with pytest.raises(ValueError, match="button"):
        body.judge("fill", {"areas": [SQUARE]})


# ---------------------------------------------------------------- 음성


def test_segments_split_at_pauses():
    rng = np.random.default_rng(1)

    def sound(seconds, level):
        return rng.normal(0, level, int(seconds * voice.RATE)).astype(np.float32)

    audio = np.concatenate([sound(1.0, .002), sound(1.2, .1), sound(0.3, .002), sound(0.6, .1), sound(0.8, .002),
                            sound(1.0, .1), sound(0.8, .002)])
    segmenter, pieces = voice.Segmenter(), []
    for start in range(0, len(audio) - voice.BLOCK, voice.BLOCK):
        if (piece := segmenter.feed(audio[start:start + voice.BLOCK])) is not None:
            pieces.append(len(piece) / voice.RATE)
    assert len(pieces) == 2  # 0.3초 쉼은 한 문장, 0.8초 쉼은 새 문장
    assert 2.1 < pieces[0] < 3.1 and 1.0 < pieces[1] < 2.0


def test_long_speech_is_cut_where_it_is_calmest_and_nothing_is_lost():
    rng = np.random.default_rng(3)
    audio = rng.normal(0, .1, voice.RATE * 14).astype(np.float32)
    for at in (5.0, 9.4):  # 숨을 고르는 짧은 틈
        audio[int(at * voice.RATE):int((at + 0.15) * voice.RATE)] *= 0.02
    segmenter, pieces, ends = voice.Segmenter(0.35, 6.0), [], []
    for start in range(0, len(audio) - voice.BLOCK, voice.BLOCK):
        if (piece := segmenter.feed(audio[start:start + voice.BLOCK])) is not None:
            pieces.append(piece)
            ends.append((start + voice.BLOCK - segmenter.left) / voice.RATE)
    assert 5.0 < ends[0] < 5.16 and 9.4 < ends[1] < 9.56
    whole = np.concatenate([*pieces, *segmenter.speech])
    assert np.array_equal(whole, audio[:len(whole)]) and len(whole) > voice.RATE * 13.9


def test_segments_ignore_steady_noise_and_clicks():
    rng, segmenter = np.random.default_rng(2), voice.Segmenter()
    noise = rng.normal(0, .005, voice.RATE * 3).astype(np.float32)
    noise[voice.RATE:voice.RATE + voice.BLOCK] += 0.5  # 딸깍 소리 한 번
    blocks = [noise[i:i + voice.BLOCK] for i in range(0, len(noise) - voice.BLOCK, voice.BLOCK)]
    assert all(segmenter.feed(block) is None for block in blocks)


def test_voice_delivers_text_and_stop_words():
    heard, words = [], iter(["메모장 열어줘", "멈춰!"])
    mic = voice.Voice(lambda kind, **data: heard.append(data), transcribe=lambda audio: next(words))
    talk = np.random.default_rng(3).normal(0, .1, voice.BLOCK).astype(np.float32)
    for block in ([talk] * 20 + [talk * 0.001] * 20) * 2:
        mic.hear(block)
    mic._blocks.put(None)
    mic.listen()
    assert heard == [{"text": "메모장 열어줘", "stop": False, "more": False},
                     {"text": "멈춰!", "stop": True, "more": False}]


def test_listening_survives_a_recognizer_that_breaks():
    heard, answers = [], iter([RuntimeError("그래픽카드가 멈췄습니다"), "메모장 열어줘"])

    def write(audio):
        if isinstance(answer := next(answers), Exception):
            raise answer
        return answer

    mic = voice.Voice(lambda kind, **data: heard.append((kind, data["text"])), transcribe=write)
    talk = np.random.default_rng(3).normal(0, .1, voice.BLOCK).astype(np.float32)
    for block in ([talk] * 20 + [talk * 0.001] * 20) * 2:
        mic.hear(block)
    mic._blocks.put(None)
    mic.listen()
    assert [kind for kind, _ in heard] == ["error", "heard"] and heard[1][1] == "메모장 열어줘"


def test_a_microphone_that_goes_away_is_reported(monkeypatch):
    monkeypatch.setattr(voice, "GONE", 0.2)
    told = []
    mic = voice.Voice(lambda kind, **data: told.append((kind, data.get("voice"))), transcribe=lambda audio: "")
    mic._stream = object()  # 열려 있지만 소리를 더 주지 않는다
    mic.hear(np.zeros(voice.BLOCK, np.float32))
    mic.listen()
    assert told == [("silent", mic)]


def test_a_model_that_failed_to_load_is_tried_again(monkeypatch):
    loads = iter([OSError("인터넷이 끊겼습니다"), "medium"])

    def load():
        if isinstance(got := next(loads), Exception):
            raise got
        return got

    monkeypatch.setattr(voice, "_on_card", lambda: None)
    monkeypatch.setattr(voice, "_on_cpu", load)
    for name, value in (("_model", "small"), ("_held", ""), ("_picked", "medium")):
        monkeypatch.setattr(voice, name, value)
    with pytest.raises(OSError):
        voice.whisper()
    assert voice.whisper() == "medium"  # 앞의 모델을 새 이름으로 쓰지 않는다


# ---------------------------------------------------------------- 화면이 바뀌거나 캡처가 멈출 때


class Camera:
    """화면을 주는 척하는 캡처. `broken`이면 오류만 낸다."""

    def __init__(self, broken=False, gate=None):
        self.broken, self.gate, self.image = broken, gate, np.zeros((1080, 1920, 3), np.uint8)

    def grab(self):
        if self.gate:
            self.gate.wait()
        if self.broken:
            raise AttributeError("'NoneType' object has no attribute 'AcquireNextFrame'")
        time.sleep(0.005)
        return self.image

    def release(self):
        pass


@pytest.fixture
def watch(monkeypatch):
    """`cameras`를 차례로 여는 진짜 캡처 스레드."""
    made, area = [], {"D": (0, 0, 1920, 1080)}
    monkeypatch.setattr(win, "monitors", lambda: area)

    def make(*cameras):
        waiting = list(cameras)

        def opened(self, monitor):
            self._monitor, self._camera, self._device = monitor, waiting.pop(0), "D"
            self._take(area["D"])

        monkeypatch.setattr(Screen, "_open", opened)
        made.append(Screen())
        return made[-1], area

    yield make
    for screen in made:
        screen._stop.set()


def test_clicks_follow_a_new_resolution(watch):
    camera = Camera()
    screen, area = watch(camera)
    screen.start()
    assert screen.to_desktop([640, 360]) == (960, 540)
    area["D"] = -1280, 0, 0, 720
    camera.image = np.zeros((720, 1280, 3), np.uint8)
    until = time.perf_counter() + 2
    while screen.left != -1280 and time.perf_counter() < until:
        time.sleep(0.01)
    assert screen.to_desktop([640, 360]) == (-640, 360) and screen.size == (1280, 720)


def test_a_capture_that_only_fails_is_opened_again(watch):
    bad, good = Camera(), Camera()
    screen, _ = watch(bad, good)
    screen.start()
    bad.broken = True
    good.image[:] = 9
    until = time.perf_counter() + 5
    while screen.frame.image[0, 0, 0] != 9 and time.perf_counter() < until:
        time.sleep(0.02)
    assert screen.frame.image[0, 0, 0] == 9


def test_an_old_picture_is_never_passed_off_as_the_screen_now(watch, monkeypatch):
    """캡처가 갇히면 다른 방식으로 이어 가고, 그것도 안 되면 옛 그림을 주는 대신 알린다."""
    import mss

    from livepilot import screen as eyes

    monkeypatch.setattr(eyes, "STUCK", 0.1)
    monkeypatch.setattr(eyes, "PATIENCE", 0.2)
    gate = threading.Event()
    gate.set()
    screen, _ = watch(Camera(gate=gate))
    screen.start()

    class Plain:
        works = True

        def grab(self, area):
            if not self.works:
                raise OSError("잠긴 화면")
            time.sleep(0.005)
            return np.full((area["height"], area["width"], 4), 7, np.uint8)

    monkeypatch.setattr(mss, "mss", Plain)
    gate.clear()
    time.sleep(0.2)
    now = time.perf_counter()
    frame = screen.settle(now)
    assert frame.image[0, 0, 0] == 7 and frame.at > now
    Plain.works = False
    while time.perf_counter() - screen._alive < 0.2:
        time.sleep(0.02)
    with pytest.raises(RuntimeError, match="화면을 읽지 못하고"):
        screen.settle(time.perf_counter())
    gate.set()
    until = time.perf_counter() + 5
    while screen.frame.image[0, 0, 0] and time.perf_counter() < until:
        time.sleep(0.02)
    assert screen.settle(time.perf_counter()).image[0, 0, 0] == 0  # 풀려난 빠른 캡처가 다시 맡는다


# ---------------------------------------------------------------- 모니터 사이, 막힌 입력, 엑셀


def test_the_cursor_jumps_between_monitors(desk, monkeypatch):
    """모니터 사이의 빈 곳에서 커서가 막혀도 사용자가 잡은 것으로 보지 않는다."""
    monkeypatch.setattr(win, "monitor_at", lambda x, y: 1 if x >= 0 else 2)
    put, went = win.move_cursor, []
    monkeypatch.setattr(win, "move_cursor", lambda x, y: (went.append((x, y)), put(x, y)))
    desk.at = (-300, 2500)
    Hands(0.05).move(1000, 600)
    assert went == [(1000, 600)]


def test_letting_go_never_fails(desk, monkeypatch):
    """화면이 잠겨 입력이 막혀도, 일이 끝나지 않은 채로 남지 않는다."""
    hands = Hands(0)
    hands._held = [("button", win.LUP), ("key", 0x11)]
    released = []
    monkeypatch.setattr(win, "key_event", lambda vk, up: released.append(vk))
    monkeypatch.setattr(win, "mouse_event", lambda *_: (_ for _ in ()).throw(OSError("Windows가 입력을 막았습니다.")))
    hands.release_all()
    assert released == [0x11] and not hands._held


def test_a_hidden_store_app_is_known_by_its_own_name(monkeypatch):
    monkeypatch.setattr(win, "process_name", lambda pid: "applicationframehost.exe")
    monkeypatch.setattr(win, "app_of", lambda hwnd: "kakaotalk_store.exe")
    monkeypatch.setattr(win, "window_title", lambda hwnd: "비밀 대화")
    inspector = guard.Inspector.__new__(guard.Inspector)
    inspector._mute = set()
    inspector._ask = lambda read, timeout, tries: ("입력", 50004, False)
    assert inspector.focused().app == inspector.at(1, 1).app == "kakaotalk_store.exe"


def test_currency_and_plain_numbers_add_up():
    from decimal import Decimal

    from livepilot import excel

    rows = excel._grid(SimpleNamespace(Value=((Decimal("1200"),), (3.5,))))
    assert "sum 1203.5" in excel._sum_up([row[0] for row in rows], 2)


def test_a_backup_that_is_open_does_not_stop_the_work(tmp_path, monkeypatch):
    from livepilot import excel

    monkeypatch.setattr(config, "HOME", tmp_path)
    (tmp_path / "backup").mkdir()
    for n in range(excel.KEPT):
        (tmp_path / "backup" / f"20260101-0000{n:02} 장부.xlsx").touch()
    with open(tmp_path / "backup" / "20260101-000000 장부.xlsx", "rb"):
        assert excel._keep(SimpleNamespace(Name="장부.xlsx", SaveCopyAs=lambda path: open(path, "w").close()))


# ---------------------------------------------------------------- 패널의 모델 고르기


def test_claude_is_offered_only_with_a_key():
    """Anthropic은 다른 개발자의 프로그램이 Claude 구독 로그인을 제공하지 못하게 한다."""
    names = [tier.name for tier in config.offered(config.Settings(), "claude", "api")]
    assert names == ["haiku", "sonnet", "opus", "opus-fast"]
    assert list(config.PROVIDERS["claude"].accounts) == ["api"]
    assert (config.Settings().tier, config.Settings().account) == ("opus", "api")


class Inputs:
    """8ms마다 한 번씩 물으면서 정해 준 때에 입력을 넣는다."""

    def __init__(self):
        self.own, self.now, self.tick, self.last = Own(), 100.0, 1, 99.0
        self.others = Others(self.own)
        self.spot()

    def spot(self, keys=(), mouse=False, after=0.008):
        self.now += after
        if keys or mouse:
            self.input()
        return self.others.spot(self.now, list(keys), mouse, self.tick, self.last)

    def input(self):
        self.tick, self.last = self.tick + 1, self.now

    def ours(self, keys=0):
        """우리가 입력을 넣는다. 키 신호는 다음에 물을 때 온다."""
        self.own.at = self.now
        if keys:
            self.own.keys, self.own.keys_at = self.own.keys + keys, self.now
        self.input()

    def quiet(self, seconds=0.5):
        return any(self.spot() for _ in range(int(seconds / 0.008)))


def test_a_key_from_a_real_keyboard_is_the_users():
    assert Inputs().spot(keys=[77])


def test_our_own_input_is_not_the_users():
    inputs = Inputs()
    for _ in range(30):
        inputs.ours(keys=2)
        assert not inputs.spot(keys=[0, 0])
        inputs.ours()  # 글자를 그대로 넣거나 마우스를 움직인 것
        assert not inputs.spot()
    assert not inputs.quiet()
    inputs.ours(keys=4)
    assert not inputs.spot(keys=[0] * 4, after=2) and not inputs.quiet()  # 한참 만에 물어도 헷갈리지 않는다


def test_a_key_typed_over_remote_desktop_is_the_users():
    """원격 접속으로 친 키에는 우리가 넣은 키처럼 장치 번호가 없다."""
    inputs = Inputs()
    inputs.ours(keys=2)
    assert not inputs.spot(keys=[0, 0]) and not inputs.quiet()
    assert inputs.spot(keys=[0])
    inputs.ours(keys=3)  # 막혀서 들어가지 못한 키가 있어도 다음 것을 놓치지 않는다
    assert not inputs.quiet() and inputs.spot(keys=[0])


def test_letters_without_key_signals_are_the_users():
    """휴대폰에서 원격으로 친 글자는 키 신호 없이 들어온다."""
    inputs = Inputs()
    assert not inputs.quiet()
    inputs.input()
    assert inputs.quiet(0.1)
    assert not inputs.quiet()  # 한 번만 알린다


def test_the_mouse_is_not_taken_for_the_keyboard():
    inputs = Inputs()
    for _ in range(20):
        assert not inputs.spot(mouse=True)
    inputs.input()  # 신호가 조금 늦게 와도
    assert not inputs.spot() and not inputs.others.spot(inputs.now + 0.02, [], True, inputs.tick, inputs.last)
    assert not inputs.quiet()


def test_keys_another_program_adds_to_ours_are_not_the_users():
    inputs = Inputs()
    inputs.ours(keys=2)
    assert not inputs.spot(keys=[0] * 4) and not inputs.quiet()


# ---------------------------------------------------------------- 살짝 스친 마우스

def test_a_bumped_mouse_does_not_stop_but_a_grabbed_one_does(desk, monkeypatch):
    """배율 200%인 화면에서는 같은 픽셀이 절반 거리다. 손이 스친 정도로 멈추면 일을 맡길 수 없다."""
    monkeypatch.setattr(win, "scale", lambda: 2.0)
    monkeypatch.setattr(win, "register_hotkey", lambda *_: False)
    monkeypatch.setattr(win, "hotkey_pressed", lambda: False)
    hands, taken = Hands(glide=0), []
    watch = UserWatch(hands, on_takeover=taken.append, on_look=lambda: None, on_stop=lambda: None, on_hotkey=lambda: None)
    watch.start()
    try:
        watch.arm()
        watch.take_hold()
        hands.move(1000, 500)
        for x in (1100, 1200, 1150):
            desk.at = (x, 500)
            time.sleep(0.05)
        assert not taken
        desk.at = (1300, 500)
        time.sleep(0.1)
        assert taken == ["mouse"]
    finally:
        watch.close()


def test_a_bumped_click_still_lands_on_its_target(body, desk, monkeypatch):
    monkeypatch.setattr(body.hands, "_shove", 240)
    press = win.mouse_event

    def bumped(flags, *rest, **more):
        press(flags, *rest, **more)
        if flags == win.LUP:
            desk.at = (desk.at[0] + 90, desk.at[1])  # 두 번 누르는 사이에 손이 스쳤다

    monkeypatch.setattr(win, "mouse_event", bumped)
    monkeypatch.setattr(body, "_expect_window", lambda: setattr(desk, "at", (desk.at[0], desk.at[1] + 70)))
    body.act("double_click", {"coordinate": [100, 100]})
    assert desk.clicks() == [tuple(body.screen.to_desktop([100, 100]))] * 2


def test_holding_a_button_leaves_little_slack(desk, monkeypatch):
    """끌거나 그리는 중에 밀리면 자국이 남는다."""
    monkeypatch.setattr(win, "scale", lambda: 2.0)
    hands = Hands(glide=0)
    assert hands.slack == 240
    hands.button("left", up=False)
    assert hands.slack == 50
    hands.button("left", up=True)
    assert hands.slack == 240


def test_the_screen_is_read_less_while_nothing_is_asked(watch, monkeypatch):
    """시킨 일이 없으면 드문드문 찍고, 일을 시작하면 쉬는 동안의 옛 화면을 주지 않는다."""
    from livepilot import screen as eyes

    monkeypatch.setattr(eyes, "LINGER", 0.0)
    camera, taken = Camera(), []
    real = camera.grab
    camera.grab = lambda: (taken.append(time.perf_counter()), real())[1]
    screen, _ = watch(camera)
    screen.start()
    screen.rest(True)
    time.sleep(0.3)
    taken.clear()
    time.sleep(1.2)
    assert 1 <= len(taken) <= 4
    camera.image[:] = 9
    asked = time.perf_counter()
    screen.rest(False)
    assert screen.frame.image[0, 0, 0] == 9 and time.perf_counter() - asked < 0.4
    taken.clear()
    time.sleep(0.5)
    assert len(taken) > 8
