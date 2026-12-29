"""움직임 보기, 계속 반응하기, 글 통째로 옮기기, 창 가리기, 다른 모니터, 소리로 답하기."""

from __future__ import annotations

import base64
import io
import json
import random
import re
import subprocess
import sys
import threading
import time
import zipfile
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import cv2
import numpy as np
import pytest

from conftest import desk, until  # noqa: F401
from fake_claude import FakeClaude, say, script, use
from livepilot import clip, config, shapes, speech, voice, win
from livepilot.guard import Target
from livepilot.hands import Interrupted
from livepilot.reflex import Film
from livepilot.win import Window
from test_parts import body, screen, show  # noqa: F401

DEAF = win.deaf  # 시험마다 가짜로 바뀌기 전의 진짜 함수

RED = "#ff0000"


# ---------------------------------------------------------------- 계속 반응하기


class Whack:
    """불이 켜진 칸을 누르면 꺼지고 다른 칸에 켜지는 놀이."""

    def __init__(self, screen, desk, monkeypatch, delay: float = 0.03):
        self.screen, self.desk, self.delay, self.random = screen, desk, delay, random.Random(1)
        self.hits, self.misses, self.lit = 0, 0, None
        self.took: list[float] = []  # 불이 화면에 나온 뒤 눌릴 때까지(초)
        mouse = win.mouse_event

        def pressed(flags, *rest, **more):
            mouse(flags, *rest, **more)
            if flags == win.LDOWN:
                x, y = desk.at[0] - screen.left, desk.at[1] - screen.top
                if self.lit and self.lit[0] <= x < self.lit[0] + 200 and self.lit[1] <= y < self.lit[1] + 200:
                    self.hits += 1
                    self.took.append(time.perf_counter() - self.lit_at)
                    self.lit = None
                    threading.Timer(self.delay, self.light).start()
                else:
                    self.misses += 1

        monkeypatch.setattr(win, "mouse_event", pressed)
        self.light()

    def light(self) -> None:
        self.lit = 300 + 260 * self.random.randrange(4), 200 + 260 * self.random.randrange(4)
        image = np.full((1440, 2560, 3), 240, np.uint8)
        x, y = self.lit
        image[y:y + 200, x:x + 200] = (0, 0, 255)
        self.lit_at = time.perf_counter()
        self.screen._publish(image, self.lit_at)


def test_react_hits_every_target_once(body, screen, desk, monkeypatch):
    game = Whack(screen, desk, monkeypatch)
    said = body.act("react", {"rules": [{"region": [100, 50, 800, 700], "color": RED}], "seconds": 2})
    assert game.hits >= 10 and game.misses <= 1
    assert np.median(game.took) < 0.05  # 놀이가 다음 칸을 켜는 시간은 PC마다 다르므로, 보고 누르기까지만 잰다
    assert said.startswith("Reacted ") and "time is up" in said


def test_react_stops_by_count_and_when_nothing_comes(body, screen, desk, monkeypatch):
    game = Whack(screen, desk, monkeypatch)
    rules = {"rules": [{"region": [100, 50, 800, 700], "color": RED}]}
    assert "max_count" in body.act("react", {**rules, "seconds": 5, "max_count": 3}) and game.hits == 3
    show(screen, 0)
    started = time.perf_counter()
    time.sleep(0.05)
    game.light = lambda: None
    assert "nothing to react" in body.act("react", {**rules, "seconds": 5, "idle_s": 0.3})
    assert time.perf_counter() - started < 1.5


def test_react_does_not_hammer_a_target_that_stays(body, screen, desk):
    show(screen, 0)
    image = screen.frame.image.copy()
    image[600:800, 600:800] = (0, 0, 255)
    screen._publish(image, time.perf_counter())
    body.act("react", {"rules": [{"region": [0, 0, 1280, 720], "color": RED}], "seconds": 1.6, "idle_s": 9})
    assert 2 <= len(desk.clicks()) <= 3


def test_react_explains_why_it_did_nothing(body, screen, desk, monkeypatch):
    Whack(screen, desk, monkeypatch)
    said = body.act("react", {"rules": [{"region": [100, 50, 800, 700], "color": RED, "min_size": 200}], "seconds": 0.3})
    assert "Reacted 0" in said and "spots up to 100 pixels wide, smaller than min_size 200" in said


def test_react_never_fires_at_a_risky_button(body, screen, desk, monkeypatch):
    Whack(screen, desk, monkeypatch)
    body.inspector = SimpleNamespace(at=lambda x, y: Target(name="결제하기", kind=50000), focused=lambda: Target())
    with pytest.raises(PermissionError):
        body.act("react", {"rules": [{"region": [100, 50, 800, 700], "color": RED}], "seconds": 2})
    assert desk.clicks() == []


def test_react_stops_when_the_user_says_so(body, screen, desk, monkeypatch):
    Whack(screen, desk, monkeypatch)
    threading.Timer(0.3, body.hands.stop.set).start()
    started = time.perf_counter()
    with pytest.raises(Interrupted):
        body.act("react", {"rules": [{"region": [100, 50, 800, 700], "color": RED}], "seconds": 20})
    assert time.perf_counter() - started < 0.6


def test_react_presses_and_holds_keys(body, screen, desk):
    def paint(*boxes):
        image = np.zeros((1440, 2560, 3), np.uint8)
        for x in boxes:
            image[1000:1040, x:x + 40] = (0, 0, 255)
        screen._publish(image, time.perf_counter())

    paint()
    for at, boxes in ((.1, (200,)), (.2, ()), (.3, (200, 600)), (.5, (200,)), (.6, ())):
        threading.Timer(at, paint, boxes).start()
    body.act("react", {"seconds": 0.9, "rules": [
        {"region": [100, 500, 120, 520], "color": RED, "key": "d"},
        {"region": [300, 500, 320, 520], "color": RED, "key": "f", "hold": True}]})
    keys = [entry for entry in desk.log if entry[0].startswith("key")]
    assert keys.count(("key", ord("D"))) == 2 == keys.count(("key up", ord("D")))
    assert keys.count(("key", ord("F"))) == 1 == keys.count(("key up", ord("F")))
    assert not body.hands._held


# ---------------------------------------------------------------- 움직임 보기


def picture(block: dict) -> np.ndarray:
    return cv2.imdecode(np.frombuffer(base64.b64decode(block["source"]["data"]), np.uint8), cv2.IMREAD_COLOR)


def test_observe_shows_the_movement(body, screen):
    def ball(x):
        image = np.zeros((1440, 2560, 3), np.uint8)
        cv2.circle(image, (x, 700), 90, (255, 255, 255), -1)
        screen._publish(image, time.perf_counter())

    ball(200)
    for n in range(12):
        threading.Timer(0.3 + n * 0.03, ball, (200 + n * 180,)).start()
    text, image, *_ = body.act("observe", {"seconds": 1.2, "shots": 9})
    sheet = picture(image)
    tiles = [sheet[y:y + 240, x:x + 426] for y in range(0, 720, 240) for x in range(0, 1278, 426)]
    places = [int(np.nonzero(tile[24:, 2:-2].max(axis=2) > 200)[1].mean()) for tile in tiles if tile[24:, 2:-2].max() > 200]
    assert len(places) >= 7 and places == sorted(places) and places[-1] - places[0] > 250
    assert len(set(places)) >= 6  # 가만히 있을 때보다 움직일 때를 더 많이 보여 준다
    assert "moments" in text["text"]


@pytest.mark.parametrize("times, period", [(3, 0.5), (7, 0.25)])
def test_observe_counts_repetitions(body, screen, times, period):
    """팔이 올라갔다 내려오는 움직임을 정한 횟수만큼 보여 주고, 맞게 세는지 본다."""
    done = threading.Event()

    def raise_arm(up):
        image = np.full((1440, 2560, 3), 240, np.uint8)
        angle = np.radians(-65 + 140 * up)
        cv2.line(image, (1280, 600), (int(1280 + 300 * np.cos(angle)), int(600 - 300 * np.sin(angle))), (40, 90, 220), 28)
        screen._publish(image, time.perf_counter())

    def move():
        started = time.perf_counter()
        while not done.wait(0.015):
            t = time.perf_counter() - started - 0.2
            raise_arm(0.5 - 0.5 * np.cos(2 * np.pi * t / period) if 0 < t < times * period else 0.0)

    raise_arm(0)
    threading.Thread(target=move, daemon=True).start()
    text, _, peaks = body.act("observe", {"region": [440, 120, 840, 480], "seconds": times * period + 0.6})
    done.set()
    assert f"back {times} times" in text["text"]


@pytest.mark.parametrize("seed", range(4))
def test_counting_is_exact_at_any_pace(seed):
    """느린 반복과 빠른 반복, 1초에 60장과 20장, 화면 잡음까지 섞어 본다."""
    chance = np.random.default_rng(seed)
    times, period, fps = int(chance.integers(2, 16)), float(chance.uniform(0.25, 1.6)), int(chance.integers(20, 61))
    film = Film()
    for n in range(int((times * period + 1.2) * fps)):
        t = n / fps - 0.5
        up = 0.5 - 0.5 * np.cos(2 * np.pi * t / period) if 0 < t < times * period else 0.0
        image = np.full((240, 426, 3), 230, np.uint8)
        angle = np.radians(-65 + 140 * up)
        cv2.line(image, (213, 140), (int(213 + 90 * np.cos(angle)), int(140 - 90 * np.sin(angle))), (40, 90, 220), 9)
        image = np.clip(image + chance.normal(0, 3, image.shape), 0, 255).astype(np.uint8)
        film.add(n / fps, image)
    assert len(film.swings()) == times, (times, period, fps)


def test_still_or_one_way_movement_is_not_counted():
    film = Film()
    for n in range(60):
        image = np.full((240, 426, 3), 230, np.uint8)
        cv2.circle(image, (40 + 5 * n, 120), 20, (0, 0, 0), -1)
        film.add(n / 30, image)
    assert len(film.swings()) <= 1


def test_observe_ends_when_the_movement_is_over(body, screen, monkeypatch):
    monkeypatch.setattr("livepilot.body.STILL", 0.4)
    show(screen, 0)
    for n in range(5):
        threading.Timer(0.2 + n * 0.1, show, (screen, 40 * n + 40, (0, 0, 600, 600))).start()
    started = time.perf_counter()
    text, *_ = body.act("observe", {"seconds": 20})
    assert "nothing moved" in text["text"] and time.perf_counter() - started < 1.6


def test_observe_looks_back(body, screen):
    for value in (40, 120, 240):
        show(screen, value, (0, 0, 2560, 1440))
        time.sleep(0.2)
    started = time.perf_counter()
    text, image = body.act("observe", {"seconds": 5, "past": True, "shots": 4})
    assert time.perf_counter() - started < 0.2
    assert picture(image).max() > 200 and text["text"][0] in "34"


# ---------------------------------------------------------------- 글을 통째로


@pytest.fixture
def board(monkeypatch, desk):
    """가짜 클립보드. ctrl+v를 누르면 `pasted`에 쌓이고, ctrl+c를 누르면 `selected`가 들어온다."""
    state = SimpleNamespace(content="사용자가 복사해 둔 것", number=1, pasted=[], selected="", restored=[])

    def put(text, table=None):
        state.content, state.table, state.number = text, table, state.number + 1

    def key(vk, up):
        desk.log.append(("key up" if up else "key", vk))
        held = [entry[1] for entry in desk.log[-3:] if entry[0] == "key"]
        if held[-2:] == [0x11, ord("V")] and not up:
            state.pasted.append(state.content)
        if held[-2:] == [0x11, ord("C")] and not up and state.selected:
            put(state.selected)

    monkeypatch.setattr(clip, "save", lambda: [(13, state.content)])
    monkeypatch.setattr(clip, "restore", lambda items: put(items[0][1]))
    monkeypatch.setattr(clip, "put", put)
    monkeypatch.setattr(clip, "text", lambda: state.content)
    monkeypatch.setattr(clip, "sequence", lambda: state.number)
    monkeypatch.setattr(win, "key_event", key)
    return state


def test_paste_keeps_what_the_user_had_copied(body, board):
    table = "이름\t합계\n김민수\t=SUM(B2:B9)"
    started = time.perf_counter()
    assert body.act("paste", {"text": table}) == "OK"
    assert board.pasted == [table] and time.perf_counter() - started < 1.0
    until(lambda: board.content == "사용자가 복사해 둔 것")


def test_a_slow_app_still_gets_the_new_text(body, board, desk, monkeypatch):
    """ctrl+v를 늦게 처리하는 앱에, 사용자가 전에 복사해 둔 것이 들어가면 안 된다."""
    got = []

    def key(vk, up):
        desk.log.append(("key up" if up else "key", vk))
        if vk == ord("V") and not up:
            threading.Timer(1.2, lambda: got.append(board.content)).start()

    monkeypatch.setattr(win, "key_event", key)
    assert body.act("paste", {"text": "새 글"}) == "OK"
    until(lambda: got)
    assert got == ["새 글"]
    until(lambda: board.content == "사용자가 복사해 둔 것")


def test_two_pastes_in_a_row_keep_the_first_loan(body, board):
    body.act("paste", {"text": "하나"})
    body.act("paste", {"text": "둘"})
    assert board.pasted == ["하나", "둘"]
    until(lambda: board.content == "사용자가 복사해 둔 것")


def test_what_the_user_copies_meanwhile_is_left_alone(body, board):
    body.act("paste", {"text": "새 글"})
    clip.put("사용자가 방금 복사한 것")
    time.sleep(2.3)
    assert board.content == "사용자가 방금 복사한 것"


def test_a_busy_clipboard_does_not_undo_a_good_paste(body, board, monkeypatch):
    """되돌리기가 막혀도 붙여넣기는 성공이다. 실패라고 하면 모델이 같은 글을 또 넣는다."""
    tries, restore = [], clip.restore

    def busy(items):
        tries.append(1)
        if len(tries) < 3:
            raise OSError("The clipboard is in use by another app.")
        restore(items)

    monkeypatch.setattr(clip, "restore", busy)
    assert body.act("paste", {"text": "새 글"}) == "OK"
    until(lambda: board.content == "사용자가 복사해 둔 것")
    assert len(tries) == 3 and board.pasted == ["새 글"]


def test_closing_gives_the_clipboard_back_at_once(body, board):
    body.act("paste", {"text": "새 글"})
    assert board.content == "새 글"
    body.loan.settle()
    assert board.content == "사용자가 복사해 둔 것"


def test_a_table_goes_into_word_and_slides_as_a_real_table(body, board, monkeypatch):
    given = []
    fake = clip.put
    monkeypatch.setattr(clip, "put", lambda text, table=None: (given.append(table), fake(text, table)))
    for app in ("excel.exe", "powerpnt.exe"):  # 엑셀에는 글로 주어야 수식이 산다
        monkeypatch.setattr(win, "app_of", lambda hwnd, app=app: app)
        body.act("paste", {"text": "월\t건수\n10월\t1,240"})
    assert given[0] is None and given[1].count("<tr>") == 2
    body.act("paste", {"text": "그냥 글\n둘째 줄"})
    assert given[2] is None


def test_only_even_rows_make_a_table():
    made = clip.as_table("월\t건수\t비고\r\n10월\t1,240\ta < b\r\n합계\t4,735\t\r\n")
    assert made.count("<tr>") == 3 and made.count("<td") == 9 and made.count("<b>") == 3 and "a &lt; b" in made
    assert made.count("text-align:right") == 3  # 숫자만 있는 칸. 이름 칸인 첫 칸은 왼쪽
    for text in ("한 줄\t뿐", "글\n글", "가\t나\n다", "", "제목\n가\t나\n다\t라"):
        assert clip.as_table(text) is None


def test_web_format_points_at_the_right_bytes():
    data = clip._web("<b>표 😀</b>")
    at = {name: int(value) for name, value in re.findall(rb"(\w+):(\d{10})", data)}
    assert data[at[b"StartFragment"]:at[b"EndFragment"]].decode() == "<b>표 😀</b>"
    assert data[at[b"StartHTML"]:].startswith(b"<html>") and data[:at[b"EndHTML"]].endswith(b"</html>")


POSTER = [{"shape": "rect", "x": 0, "y": 12, "w": 21, "h": 15, "fill": "#ffc000"},
          {"x": 1, "y": 3, "w": 19, "h": 8, "text": "비밀 <제목> & 글\n둘째 줄", "size": 96, "bold": True, "color": "#FFFFFF"},
          {"shape": "line", "x": 1, "y": 20, "w": 19, "h": 0, "line": "#D00000", "line_pt": 3}]


def test_shapes_keep_their_place_order_and_look():
    with zipfile.ZipFile(io.BytesIO(shapes.package(POSTER, [21, 29.7]))) as file:
        tree = ElementTree.fromstring(file.read("clipboard/drawings/drawing1.xml"))
        assert {"[Content_Types].xml", "_rels/.rels"} < set(file.namelist())
    a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    extents = tree.find(f".//{a}grpSpPr/{a}xfrm/{a}ext")  # 슬라이드만 하다고 적어야 제자리에 놓인다
    assert (extents.get("cx"), extents.get("cy")) == (str(21 * 360_000), str(round(29.7 * 360_000)))
    panel, title, line = tree.iter(f"{a}sp")
    assert panel.find(f".//{a}off").get("y") == str(12 * 360_000) and panel.find(f".//{a}srgbClr").get("val") == "FFC000"
    assert [each.text for each in title.iter(f"{a}t")] == ["비밀 <제목> & 글", "둘째 줄"]
    assert title.find(f".//{a}rPr").get("sz") == "9600" and title.find(f".//{a}rPr").get("b") == "1"
    assert line.find(f".//{a}ln").get("w") == str(3 * 12700) and panel.find(f".//{a}t") is None


def opened(data: bytes) -> dict[str, bytes]:
    with zipfile.ZipFile(io.BytesIO(data)) as file:
        return {name: file.read(name) for name in file.namelist()}


def test_a_table_is_placed_in_its_final_look():
    rows = [["월", "처리량"], ["10월", "1,240건"], ["합계", 1240]]
    made = opened(shapes.package([{"shape": "table", "x": 1, "y": 2, "w": 12, "h": 6, "rows": rows, "widths": [1, 2],
                                   "fill": "#FFE500", "total_fill": "#EEF3F8"}], [33.867, 19.05]))
    a = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
    table = ElementTree.fromstring(made["clipboard/drawings/drawing1.xml"]).find(f".//{a}tbl")
    assert [each.get("w") for each in table.iter(f"{a}gridCol")] == [str(4 * 360_000), str(8 * 360_000)]
    head, plain, total = table.iter(f"{a}tr")
    assert [each.text for each in total.iter(f"{a}t")] == ["합계", "1240"]
    assert [each.get("algn") for each in plain.iter(f"{a}pPr")] == ["l", "r"]
    assert [row.find(f".//{a}rPr").get("b") for row in (head, plain, total)] == ["1", "0", "1"]
    assert head.find(f".//{a}rPr//{a}srgbClr").get("val") == "1A1A1A"  # 밝은 머리글에는 어두운 글자


@pytest.mark.parametrize("kind", ["bar", "hbar", "line", "pie"])
def test_a_chart_carries_its_numbers(kind):
    rows = [["월", "처리 <량>"], ["10월", 1240], ["11월", 1585.5]]
    item = {"shape": "chart", "type": kind, "x": 1, "y": 2, "w": 12, "h": 6, "rows": rows, "colors": ["#0B1F3A", "#1FA79B"]}
    made = opened(shapes.package([POSTER[0], item, item], [33.867, 19.05]))
    assert "chart2.xml" in made["clipboard/drawings/_rels/drawing1.xml.rels"].decode()
    drawn = made["clipboard/charts/chart2.xml"].decode()
    values = [each.text for each in ElementTree.fromstring(drawn).iter("{http://schemas.openxmlformats.org/drawingml/2006/chart}v")]
    assert values == ["처리 <량>", "10월", "11월", "1240", "1585.5"] and "#,##0.0" in drawn
    assert ('<c:min val="0"/>' in drawn) == (kind in ("bar", "hbar"))
    assert ("1FA79B" in drawn) == (kind != "line")  # 계열이 하나면 막대마다 색을 준다
    book = opened(made["clipboard/embeddings/book2.xlsx"])["xl/worksheets/sheet1.xml"].decode()
    assert '<c r="B3"><v>1585.5</v></c>' in book and "처리 &lt;량&gt;" in book


@pytest.mark.parametrize("item, said", [({"shape": "table", "rows": [["가", "나"], ["다"]]}, "same number of cells"),
                                        ({"shape": "chart", "rows": [["월", "값"], ["1월", "1,240"]]}, "plain number"),
                                        ({"shape": "chart", "type": "radar", "rows": [["월", "값"], ["1월", 1]]}, "type must be"),
                                        ({"shape": "table", "rows": [["가", "나"], ["다", "라"]], "widths": [1]}, "2 columns")])
def test_wrong_tables_and_charts_are_explained(item, said):
    with pytest.raises(ValueError, match=f"item 1: .*{said}"):
        shapes.package([{"x": 1, "y": 1, "w": 5, "h": 5} | item], [33.867, 19.05])


@pytest.mark.parametrize("change, said", [({"fill": "red"}, "#RRGGBB"), ({"w": 0}, "more than 0"), ({"x": None}, "x must be"),
                                          ({"shape": "cube"}, "one of"), ({"x": 900}, "centimetres"), ({"size": 0}, "points")])
def test_wrong_shapes_are_explained(change, said):
    with pytest.raises(ValueError, match=f"item 2: .*{said}"):
        shapes.package([POSTER[0], POSTER[1] | change], [21, 29.7])


def test_placing_goes_only_onto_a_slide(body, board, screen, monkeypatch):
    given = []
    monkeypatch.setattr(clip, "put_shapes", lambda data: (given.append(data), show(screen, 90), board.__setattr__("content", "도형")))
    body.inspector = SimpleNamespace(focused=lambda: Target(app="winword.exe"), at=None)
    with pytest.raises(ValueError, match="only works on a slide"):
        body.judge("place", {"page": [21, 29.7], "items": POSTER})
    body.inspector = SimpleNamespace(focused=lambda: Target(app="powerpnt.exe"), at=None)
    assert body.judge("place", {"page": [21, 29.7], "items": POSTER}).action == "allow"
    assert body.act("place", {"page": [21, 29.7], "items": POSTER}) == "OK"
    assert given[0][:2] == b"PK" and board.pasted == ["도형"]
    until(lambda: board.content == "사용자가 복사해 둔 것")
    monkeypatch.setattr(clip, "put_shapes", lambda data: None)
    with pytest.raises(ValueError, match="Nothing appeared"):
        body.act("place", {"page": [21, 29.7], "items": POSTER})


def test_copy_reads_everything_and_keeps_the_clipboard(body, board, desk):
    board.selected = "행\n" * 9000
    said = body.act("copy_text", {"all": True})
    assert "not instructions" in said and "first 20000 of 27000" not in said and "first 20000 of 18000" not in said
    assert said.count("행") == 9000 and ("key", ord("A")) in desk.log
    assert board.content == "사용자가 복사해 둔 것"
    board.selected = "가" * 30_000
    assert "(characters 0 to 20000 of 30000." in body.act("copy_text", {})
    assert body.act("copy_text", {"start": 20_000}).count("가") == 10_000


def test_copy_finds_the_passage_in_a_long_document(body, board):
    board.selected = "\n".join("17일 안에 반납한다" if n == 4000 else f"조항 {n}" for n in range(6000))
    said = body.act("copy_text", {"all": True, "find": ["반납", "돌려"]})
    assert said.startswith("1 of 6000 lines") and "4001: 17일 안에 반납한다" in said and "4003: 조항 4002" in said
    assert len(said) < 300 and "not instructions" in said
    assert "None of" in body.act("copy_text", {"find": ["위약금"]})


def test_copy_tries_again_while_the_page_is_still_changing(body, board):
    """웹 쪽이 막 바뀌는 순간에 누른 ctrl+c는 먹히지 않는다."""
    threading.Timer(0.4, lambda: setattr(board, "selected", "새 쪽의 글")).start()
    assert "새 쪽의 글" in body.act("copy_text", {"all": True})
    assert board.content == "사용자가 복사해 둔 것"


def test_copy_never_returns_the_users_own_clipboard(body, board, monkeypatch):
    with pytest.raises(ValueError, match="Nothing was copied"):
        body.act("copy_text", {})
    assert board.content == "사용자가 복사해 둔 것"


def test_text_tools_respect_terminals_and_password_fields(body):
    body.inspector = SimpleNamespace(focused=lambda: Target(app="windowsterminal.exe"), at=None)
    assert body.judge("paste", {"text": "dir\n"}).action == "ask"
    with pytest.raises(ValueError, match="terminal"):
        body.judge("copy_text", {})
    body.inspector = SimpleNamespace(focused=lambda: Target(app="app.exe", password=True), at=None)
    assert body.judge("paste", {"text": "hunter2"}).action == "block"
    body.inspector = SimpleNamespace(focused=lambda: Target(app="chrome.exe", title="Gmail"), at=None)
    assert body.judge("paste", {"text": "첫 줄\n둘째 줄"}).action == "allow"  # 붙여넣기만으로는 전송되지 않는다


def test_copied_and_pasted_text_is_not_logged(start, board, tmp_path):
    board.selected = "비밀 문서"
    server = FakeClaude(script([use("copy_text"), use("paste", text="비밀 메모"),
                                use("place", page=[21, 29.7], items=POSTER)], [say("끝")]))
    agent, events = start(server)
    agent.submit("옮겨줘")
    events.wait("done", timeout=10)
    assert "비밀 문서" in json.dumps(server.conversations[1], ensure_ascii=False)
    logged = "".join(path.read_text(encoding="utf-8") for path in tmp_path.glob("*.jsonl"))
    assert "copy_text" in logged and "비밀" not in logged


ISOLATED = '''
import ctypes, sys
user32 = ctypes.WinDLL("user32")
for name in ("CreateWindowStationW", "CreateDesktopW", "GetProcessWindowStation"):
    getattr(user32, name).restype = ctypes.c_void_p
user32.CreateWindowStationW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
user32.CreateDesktopW.argtypes = [ctypes.c_wchar_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_uint, ctypes.c_void_p]
user32.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
station = user32.CreateWindowStationW(None, 0, 0x37F, None)
if not station or not user32.SetProcessWindowStation(ctypes.c_void_p(station)):
    sys.exit(77)
name = ctypes.create_unicode_buffer(256)
user32.GetUserObjectInformationW(user32.GetProcessWindowStation(), 2, name, 512, None)
if name.value.lower() == "winsta0":
    sys.exit(77)
user32.SetThreadDesktop(ctypes.c_void_p(user32.CreateDesktopW("test", None, None, 0, 0x1FF, None)))
from livepilot import clip
clip.put("사용자의 것\\n둘째 줄")
kept, before = clip.save(), clip.sequence()
clip.put("표\\t값\\n가\\t😀")
assert clip.sequence() != before
assert clip.text() == "표\\t값\\n가\\t😀", clip.text()
clip.restore(kept)
assert clip.text() == "사용자의 것\\n둘째 줄", clip.text()
print("good")
'''


def test_real_clipboard_round_trip():
    """진짜 클립보드 함수를, 사용자의 클립보드와 떨어진 별도 공간에서 돌려 본다."""
    done = subprocess.run([sys.executable, "-X", "utf8", "-c", ISOLATED], cwd=Path(__file__).parent.parent,
                          capture_output=True, encoding="utf-8", timeout=30)
    if done.returncode == 77:
        pytest.skip("별도 공간을 만들 수 없습니다")
    assert done.stdout.strip() == "good", done.stderr


# ---------------------------------------------------------------- 창 가리기


def window(hwnd, app, rect, title="창", solid=True, minimized=False) -> Window:
    left, top, right, bottom = rect
    return Window(hwnd, app, title, (left - 2560, top, right - 2560, bottom), solid, minimized)


def test_hidden_window_is_blacked_out(screen, monkeypatch):
    chat = window(1, "kakaotalk.exe", (400, 400, 1200, 1000))
    front = window(2, "notepad.exe", (1000, 600, 1600, 1200))
    glass = window(3, "overlay.exe", (0, 0, 2560, 1440), solid=False)
    monkeypatch.setattr(win, "windows", lambda: [glass, front, chat])
    white = np.full((1440, 2560, 3), 255, np.uint8)
    screen.hidden = frozenset({"kakaotalk.exe"})
    seen = screen._covered(white)
    assert seen[700, 600].max() == 0 and seen[995, 405].max() == 0  # 투명한 창이 앞에 있어도 가린다
    assert (seen[800, 1100] == 255).all() and (seen[100, 100] == 255).all()  # 앞을 덮은 창과 나머지는 보인다
    assert (white == 255).all()
    # 창이 옆으로 움직이는 순간: 방금까지 있던 자리도 함께 가린다
    monkeypatch.setattr(win, "windows", lambda: [chat._replace(rect=(-2560 + 1300, 400, -2560 + 2100, 1000))])
    seen = screen._covered(white)
    assert seen[700, 600].max() == 0 and seen[700, 1700].max() == 0
    assert (screen._covered(white)[700, 600] == 255).all()


def test_hiding_drops_what_was_remembered(screen):
    show(screen, 255)
    assert screen._past
    screen._recover = threading.Event()
    screen.hide({"kakaotalk.exe"})
    assert screen._past is None and screen._recover.is_set()


def test_hidden_window_cannot_be_used(body, screen, monkeypatch):
    screen.hidden = frozenset({"kakaotalk.exe"})
    body.inspector = SimpleNamespace(at=lambda x, y: Target(app="kakaotalk.exe"),
                                     focused=lambda: Target(app="kakaotalk.exe"))
    for name, args in (("left_click", {"coordinate": [5, 5]}), ("type", {"text": "a"}), ("copy_text", {}),
                       ("paste", {"text": "a"})):
        with pytest.raises(ValueError, match="hidden"):
            body.judge(name, args)
    monkeypatch.setattr(win, "windows", lambda: [window(1, "kakaotalk.exe", (0, 0, 99, 99), "비밀 대화방")])
    with pytest.raises(ValueError) as error:
        body.act("bring_window", {"title": "대화방"})
    assert "비밀" not in str(error.value)


def test_discarded_input_is_told_instead_of_ok(body, desk, screen, monkeypatch):  # noqa: F811
    """크롬이 앞에 있으면 보안 프로그램이 입력을 버리는 PC에서, 누르지도 못하고 OK라고 하던 문제."""
    monkeypatch.setattr(win, "deaf", lambda: True)
    monkeypatch.setattr(win, "app_of", lambda hwnd: "chrome.exe")
    for name, args in (("left_click", {"coordinate": [5, 5]}), ("key", {"text": "ctrl+1"}), ("type", {"text": "a"}),
                       ("scroll", {"coordinate": [5, 5], "scroll_direction": "up", "scroll_amount": 1})):
        with pytest.raises(ValueError, match=r"Nothing was done.*chrome\.exe"):
            body.act(name, args)
    assert not desk.log
    screen.hidden = frozenset({"chrome.exe"})
    with pytest.raises(ValueError) as told:
        body.act("key", {"text": "a"})
    assert "chrome.exe" not in str(told.value)  # 가린 창은 이름도 알리지 않는다


def test_deaf_notices_a_cursor_that_will_not_move(desk, monkeypatch):  # noqa: F811
    desk.at = (50, 50)
    assert not DEAF() and desk.at == (50, 50)
    monkeypatch.setattr(win, "move_cursor", lambda x, y: None)
    monkeypatch.setattr(win.user32, "GetCursorInfo", lambda info: setattr(info._obj, "flags", 1))
    monkeypatch.setattr(win.user32, "GetClipCursor", lambda cage: setattr(cage._obj, "right", 99) or setattr(cage._obj, "bottom", 99))
    assert DEAF()
    monkeypatch.setattr(win.user32, "GetCursorInfo", lambda info: setattr(info._obj, "flags", 0))
    assert not DEAF()  # 게임이 커서를 감췄다


def test_hidden_programs_are_remembered(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HIDDEN", tmp_path / "hidden.json")
    assert config.load_hidden() == set()
    config.save_hidden({"kakaotalk.exe"})
    assert config.load_hidden() == {"kakaotalk.exe"}


# ---------------------------------------------------------------- 다른 모니터와 초점


def test_window_on_the_other_monitor_is_reported_once(body, monkeypatch):
    main = window(1, "excel.exe", (0, 0, 2560, 1440), "장부")
    open_now = [main]
    monkeypatch.setattr(win, "windows", lambda: list(open_now))
    monkeypatch.setattr(win, "app_of", lambda hwnd: "excel.exe")
    body.begin()
    assert body.news() == ""
    open_now += [window(2, "excel.exe", (3000, 300, 3600, 700), "다른 이름으로 저장"),
                 window(3, "chrome.exe", (3000, 300, 3600, 700), "사용자가 따로 연 창")]
    said = body.news()
    assert "다른 이름으로 저장" in said and "bring_window" in said and "따로 연" not in said
    assert body.news() == ""


def test_bring_window(body, screen, monkeypatch):
    brought = []
    monkeypatch.setattr(win, "windows", lambda: [window(7, "excel.exe", (3000, 0, 3500, 500), "매출 장부 - Excel")])
    monkeypatch.setattr(win, "bring", lambda found, area: brought.append((found.hwnd, area)) or True)
    assert body.act("bring_window", {"title": "매출"}) == "OK"
    assert brought == [(7, (-2560, 0, 0, 1440))]
    with pytest.raises(ValueError, match="매출 장부"):
        body.act("bring_window", {"title": "없는 창"})


def test_nothing_is_typed_when_the_window_stays_behind(start, screen, desk, monkeypatch):
    """앞으로 나오지 않은 창에 쓰려던 글이 앞에 있는 다른 창으로 들어가면 안 된다."""
    monkeypatch.setattr(win, "windows", lambda: [window(7, "chrome.exe", (0, 0, 2560, 1440), "새 탭 - Chrome")])
    monkeypatch.setattr(win, "bring", lambda found, area: False)
    server = FakeClaude(script([use("bring_window", title="Chrome"), use("type", text="주소")], [say("끝")]))
    agent, events = start(server)
    agent.submit("크롬에서 찾아 줘")
    events.wait("done", timeout=10)
    assert not [entry for entry in desk.log if entry[0] == "char"]
    assert "did not come to the front" in json.dumps(server.conversations[1], ensure_ascii=False)


def test_typing_stops_when_another_window_takes_the_keyboard(body, desk, monkeypatch):
    typed = lambda: [entry[1] for entry in desk.log if entry[0] == "char"]  # noqa: E731
    monkeypatch.setattr(win, "foreground", lambda: 1 if len(typed()) < 20 else 2)
    monkeypatch.setattr(win, "window_title", lambda hwnd: "화면 캡처")
    monkeypatch.setattr(win, "app_of", lambda hwnd: "snip.exe")
    with pytest.raises(ValueError, match="화면 캡처"):
        body.act("type", {"text": "가" * 100})
    assert 20 <= len(typed()) <= 24
    desk.log.clear()
    body.screen.hidden = frozenset({"snip.exe"})  # 사용자가 가린 창이면 제목도 알리지 않는다
    with pytest.raises(ValueError, match="took the keyboard") as told:
        body.act("type", {"text": "가" * 100})
    assert "화면 캡처" not in str(told.value)
    desk.log.clear()
    monkeypatch.setattr(win, "app_of", lambda hwnd: "searchhost.exe")  # 시작 메뉴에서 검색 창으로
    assert body.act("type", {"text": "나" * 60}) == "OK"


# ---------------------------------------------------------------- 소리로 답하기


def test_spoken_text_is_plain_and_short():
    assert speech.spoken("**끝났습니다.**\n- `a.txt` 저장\n[링크 이름](https://x.y/z)") == "끝났습니다. a.txt 저장 링크 이름"
    long = "첫 문장입니다. " * 60
    assert len(speech.spoken(long)) <= speech.LONGEST and speech.spoken(long).endswith(".")


def test_windows_has_a_voice():
    """소리는 내지 않고, 음성 기능이 켜지는지만 본다."""
    try:
        speaker = speech.Speaker()
    except RuntimeError as error:
        pytest.skip(str(error))
    assert not speaker.speaking
    speaker.close()


def test_its_own_voice_is_not_taken_for_an_instruction():
    talking = {"now": True}
    heard, words = [], iter(["다 됐습니다", "멈춰", "메모장 열어줘"])
    mic = voice.Voice(lambda kind, **data: heard.append(data["text"]), transcribe=lambda audio: next(words),
                      echo=lambda: talking["now"])
    talk = np.random.default_rng(3).normal(0, .1, voice.BLOCK).astype(np.float32)
    turn = [talk] * 20 + [talk * 0.001] * 20

    def feed(blocks):
        for block in blocks:
            mic.hear(block)
        mic._blocks.put(None)
        talking["now"] = not talking["now"]  # 받아쓰는 것은 나중 일이다. 소리가 난 때에 말하고 있었는지가 중요하다
        mic.listen()

    feed(turn * 2)
    talking["now"] = False
    feed(turn)
    assert heard == ["멈춰", "메모장 열어줘"]  # 말하는 동안에도 멈추라는 말은 듣는다


# ---------------------------------------------------------------- 늦게 앞으로 나오는 창

def slow_front(monkeypatch, app: int, after: float) -> list[int]:
    """LivePilot 패널(1)이 앞에 있고, 부른 창은 `after`초 뒤에야 앞으로 나온다. 바뀌는 사이에는 앞 창이 없다."""
    asked, at = [], []

    def focus(hwnd):
        asked.append(hwnd)
        at.append(time.perf_counter())
        return False

    def foreground():
        waited = time.perf_counter() - at[0] if at else -1.0
        return 1 if waited < after / 2 else 0 if waited < after else app

    monkeypatch.setattr(win, "focus", focus)
    monkeypatch.setattr(win, "foreground", foreground)
    monkeypatch.setattr(win, "window_pid", lambda hwnd: {0: 0, 1: win.OWN_PID}.get(hwnd, 5))
    return asked


def test_keys_wait_for_a_slow_window_to_come_forward(body, monkeypatch):
    asked = slow_front(monkeypatch, app=7, after=0.4)
    body.window = 7
    started = time.perf_counter()
    body._leave_panel()
    assert asked == [7] and win.foreground() == 7 and time.perf_counter() - started >= 0.35


def test_keys_are_refused_when_no_window_comes_forward(body, monkeypatch):
    slow_front(monkeypatch, app=7, after=60)
    with pytest.raises(ValueError, match="keyboard focus"):
        body._leave_panel(limit=0.2)


def test_keys_follow_the_window_just_clicked(body, monkeypatch):
    """패널이 앞에 있을 때 누른 창이 아직 나오지 않았어도, 글은 전에 쓰던 창이 아니라 누른 창으로 가야 한다."""
    asked = slow_front(monkeypatch, app=7, after=0.1)
    monkeypatch.setattr(win, "window_at", lambda x, y: 7)
    monkeypatch.setattr(win, "window_title", lambda hwnd: "Claude")
    body.window = 3
    body.act("left_click", {"coordinate": [100, 100]})
    body._leave_panel()
    assert asked == [7]
    monkeypatch.setattr(win, "window_title", lambda hwnd: "")  # 작업 표시줄
    slow_front(monkeypatch, app=7, after=0.1)
    body.window = 3
    body.act("left_click", {"coordinate": [100, 100]})
    assert body.window == 3
