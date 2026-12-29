"""직접 해 보도록 가르치기, 따라다니는 이름표, 점수판. 가짜 서버가 답하므로 진짜 모델이 잘 고르는지는 여기서 알 수 없다."""

from __future__ import annotations

import base64
import math
import time

import cv2
import numpy as np
import pytest

from conftest import StillScreen, until
from fake_claude import FakeClaude, say, use
from livepilot import film, win
from livepilot.film import Film
from livepilot.guide import Lesson, _alike
from livepilot.labels import Tags, Trail
from livepilot.player import Track
from livepilot.screen import Frame
from test_eyes import GREY, RED as LAMP_RED, Lamp
from test_player import BLUE, HEIGHT, RADIUS, RED, WIDTH, Field, spots

NEXT, NAME, SAVE = [100, 100, 200, 130], [100, 200, 300, 230], [100, 300, 200, 330]


class Form(StillScreen):
    """단추와 칸이 있는 화면. 실제 좌표는 모델 좌표의 두 배다."""

    def __init__(self) -> None:
        super().__init__()
        self.parts = {tuple(NEXT): "Next", tuple(NAME): "", tuple(SAVE): "Save"}
        self.hover, self.changed = None, 0.0
        self.show()

    def show(self, **parts) -> None:
        self.parts.update({tuple({"next": NEXT, "name": NAME, "save": SAVE}[key]): text for key, text in parts.items()})
        image = np.full((1440, 2560, 3), 250, np.uint8)
        for (x0, y0, x1, y1), text in self.parts.items():
            cv2.rectangle(image, (2 * x0, 2 * y0), (2 * x1, 2 * y1), (200, 120, 40) if self.hover == text else (225, 225, 225), -1)
            cv2.putText(image, text, (2 * x0 + 24, 2 * y1 - 18), cv2.FONT_HERSHEY_SIMPLEX, 1.1, (20, 20, 20), 2, cv2.LINE_AA)
        self.changed = time.perf_counter()
        self.frame = Frame(self.frame.seq + 1, self.changed, image)

    def crop(self, region, frame=None):
        x0, y0, x1, y1 = region
        if not (0 <= x0 < x1 <= 1280 and 0 <= y0 < y1 <= 720):
            raise ValueError("bad region")
        return self.frame.image[2 * y0:2 * y1, 2 * x0:2 * x1]

    def changes(self, start, end):
        return int(start <= self.changed <= end)


def middle(region) -> tuple[int, int]:
    return region[0] + region[2], region[1] + region[3]


@pytest.fixture
def teach(start, monkeypatch):
    def make(*steps, **args):
        steps = [dict(zip(("region", "say", "do"), step)) for step in steps]
        server = FakeClaude(lambda messages: [use("guide", steps=steps, **args)] if len(messages) == 1 else [say("끝")],
                            first_token=0.0)
        agent, events = start(server)
        agent.screen = agent.body.screen = form = Form()
        agent.submit("저장하는 법 알려 줘")
        return agent, events, server, form

    return make


def marks(events) -> list[dict]:
    return [each for each in events.of("annotate") if each["marks"]]


def test_each_step_waits_for_the_user(teach, desk):
    agent, events, server, form = teach((NEXT, "다음을 누르세요"), (SAVE, "저장을 누르세요", "double_click"))
    first = events.wait("annotate", timeout=15)
    assert first["marks"][0]["text"] == "1. 다음을 누르세요" and first["seconds"] == 0
    time.sleep(0.4)
    assert len(marks(events)) == 1  # 할 때까지 넘어가지 않는다
    pressed = time.perf_counter()
    desk.press(*middle(NEXT))
    until(lambda: len(marks(events)) == 2)
    assert time.perf_counter() - pressed < 0.3 and marks(events)[1]["marks"][0]["text"] == "2. 저장을 누르세요"
    desk.press(*middle(SAVE))
    time.sleep(0.2)
    assert not events.of("action")  # 한 번 누른 것은 더블클릭이 아니다
    desk.press(*middle(SAVE))
    result = events.wait("action", name="guide", timeout=5)
    assert "did 2 of 2 steps" in result["result"] and not result["failed"], result
    assert events.of("annotate")[-1]["marks"] == [] and not desk.clicks()
    events.wait("done", timeout=10)


def test_a_click_elsewhere_keeps_the_mark_unless_the_screen_changed(teach, desk):
    agent, events, server, form = teach((NEXT, "다음"))
    events.wait("point")
    desk.press(900, 900)
    events.wait("point", count=2)  # 다시 가리켜 준다
    assert not events.of("action")
    desk.press(900, 900)
    form.show(save="Exit")
    assert "somewhere other" in events.wait("action", name="guide")["result"]


def test_a_step_is_not_shown_where_something_else_is_now(teach, desk):
    agent, events, server, form = teach((NEXT, "다음"), (NEXT, "또 다음"))
    events.wait("annotate")
    form.show(next="Install")  # 커서는 바로 그 위에 있다
    desk.press(*middle(NEXT))
    result = events.wait("action", name="guide")["result"]
    assert "did 1 of 2" in result and "step 2 looks different" in result and len(marks(events)) == 1


def test_typing_is_done_when_it_rests_or_the_next_thing_is_clicked(teach, desk, monkeypatch):
    monkeypatch.setattr("livepilot.guide.TYPED", 0.5)
    agent, events, server, form = teach((NAME, "이름을 쓰세요", "type"), (SAVE, "저장", "click"), (NEXT, "여기도 쓰세요", "type"))
    events.wait("annotate")
    desk.typed = True
    time.sleep(0.1)
    form.show(name="Kim")
    desk.press(*middle(SAVE))  # 쓰자마자 저장을 누르면 두 단계를 다 한 것이다
    until(lambda: len(marks(events)) == 3)
    for _ in range(3):
        desk.typed = True
        time.sleep(0.3)
        assert not events.of("action")  # 아직 쓰는 중이다
    assert "did 3 of 3" in events.wait("action", name="guide", timeout=2)["result"]


def test_typing_right_after_the_click_counts(teach, desk, monkeypatch):
    monkeypatch.setattr("livepilot.guide.TYPED", 0.4)
    agent, events, server, form = teach((NAME, "칸을 누르세요"), (NAME, "이름을 쓰세요", "type"))
    events.wait("annotate")
    desk.held.add(win.VK_LBUTTON)
    desk.at = middle(NAME)
    time.sleep(0.05)
    desk.typed = True  # 다음 표시가 뜨기도 전에 치기 시작했다
    form.show(name="Kim")
    time.sleep(0.05)
    desk.held.clear()
    assert "did 2 of 2" in events.wait("action", name="guide", timeout=3)["result"]


def test_other_ways_to_do_a_step(teach, desk):
    agent, events, server, form = teach((NEXT, "오른쪽 클릭", "right_click"), (SAVE, "바꾸세요", "change"))
    events.wait("annotate")
    desk.press(*middle(NEXT))
    time.sleep(0.2)
    assert len(marks(events)) == 1
    desk.press(*middle(NEXT), button=win.VK_RBUTTON)
    until(lambda: len(marks(events)) == 2)
    form.show(save="Done")
    assert "did 2 of 2" in events.wait("action", name="guide", timeout=3)["result"]


def test_what_ends_the_waiting(teach, desk, monkeypatch):
    monkeypatch.setattr("livepilot.guide.OTHER", 0.3)
    agent, events, server, form = teach((NEXT, "다음"))
    events.wait("annotate")
    form.hover = "Next"  # 커서를 올려 색만 바뀌었다
    form.show()
    time.sleep(0.7)
    assert not events.of("action")
    form.show(next="Install")
    assert "looks different now" in events.wait("action", name="guide", timeout=3)["result"]


def test_time_runs_out_and_words_break_in(teach, desk):
    agent, events, server, form = teach((NEXT, "다음"), timeout_s=5)
    assert "not done within 5 s" in events.wait("action", name="guide", timeout=8)["result"]
    agent, events, server, form = teach((NEXT, "다음"))
    events.wait("annotate")
    agent.submit("못 찾겠어")
    events.wait("done", timeout=6)
    assert "못 찾겠어" in str(server.conversations[-1]) and events.of("annotate")[-1]["marks"] == []


def test_the_mouse_and_keyboard_are_the_users_meanwhile(teach, desk):
    agent, events, server, form = teach((NEXT, "다음"))
    events.wait("annotate")
    desk.at, desk.typed = (1500, 900), True
    time.sleep(0.2)
    assert agent.state == "running" and not events.of("action")
    desk.front = win.OWN_PID  # 우리 패널을 누르는 것은 이 단계와 상관없다
    desk.press(*middle(NEXT))
    time.sleep(0.2)
    assert not events.of("action")
    desk.front = 0
    desk.press(*middle(NEXT))
    assert "did 1 of 1" in events.wait("action", name="guide")["result"]


@pytest.mark.parametrize("steps, problem", [
    ([], "1 to 12"), ([{"region": NEXT, "say": "x", "do": "dance"}], "do must be"), ([{"region": [9, 9, 5, 5], "say": "x"}], "bad region")])
def test_bad_steps_are_refused(start, steps, problem):
    agent, _ = start(FakeClaude(lambda messages: [say("끝")]))
    agent.screen = Form()
    with pytest.raises(ValueError, match=problem):
        Lesson(agent, steps)


def test_the_same_button_is_known_in_other_colors():
    def button(text, back, ink, caret=False):
        image = np.full((40, 200), back, np.uint8)
        cv2.putText(image, text, (30, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.8, ink, 2, cv2.LINE_AA)
        if caret:
            image[8:32, 8:10] = 0
        return image

    assert _alike(button("Next", 240, 20), button("Next", 60, 255)) and _alike(button("", 240, 0), button("", 255, 0, caret=True))
    assert not _alike(button("Next", 240, 20), button("Install", 240, 20)) and not _alike(button("Next", 240, 20), button("", 240, 0))


# ------------------------------------------------------------ 이름표


@pytest.fixture
def label(start):
    def make(field, answer, wait=0.4, **args):
        def brain(messages):
            if "Label: " in str(messages[-1]["content"]):
                time.sleep(wait)
                return [say(answer(messages))]
            return [use("label", **({"what": "공의 색", "seconds": 3} | args))] if len(messages) == 1 else [say("끝")]

        server = FakeClaude(brain, first_token=0.0)
        agent, events = start(server)
        agent.screen = agent.body.screen = field
        agent.submit("이름표 붙여 줘")
        return agent, events, server

    return make


def box(x: int, y: int, half: int = 20) -> str:
    return f"{x - half} {y - half} {x + half} {y + half}"


def named(messages) -> str:
    return "; ".join(f"{box(x, y, RADIUS)} {name}" for name, color in (("red", RED), ("blue", BLUE)) for x, y in spots(messages, color)) or "N"


def test_labels_follow_what_moves(label):
    field = Field(((80, 100), (60, 0), RED), ((560, 250), (-50, 0), BLUE))
    agent, events, server = label(field, named)
    until(lambda: len((events.of("labels") or [{"items": []}])[-1]["items"]) == 2, 15)
    off, keys = [], set()
    for _ in range(40):
        items = events.of("labels")[-1]["items"]
        for key, x, y, text in items:
            keys.add((key, text))
            off.append(math.dist((x, y), field.place(field.targets[0 if text == "red" else 1])))
        time.sleep(0.02)
    assert np.median(off) < 8 and max(off) < 20 and len(keys) == 2, (off, keys)
    result = events.wait("action", name="label", timeout=8)
    assert not result["failed"] and events.of("labels")[-1]["items"] == []


def test_a_label_goes_when_its_thing_goes_and_the_user_may_use_the_mouse(label, desk):
    field = Field(((200, 100), (0, 0), RED), ((400, 250), (0, 0), BLUE))
    agent, events, server = label(field, named, wait=0.1, seconds=4)
    until(lambda: events.of("labels") and len(events.of("labels")[-1]["items"]) == 2)
    desk.at, desk.typed = (300, 300), True
    field.targets[0]["gone"] = time.perf_counter()
    until(lambda: [item[3] for item in events.of("labels")[-1]["items"]] == ["blue"], 3)
    assert agent.state == "running"
    assert "Texts in use" in str(server.requests[-1]["messages"][-1]["content"])


def tags(*targets) -> Tags:
    return Tags(Track(Field(*targets), [0, 0, WIDTH, HEIGHT]))


def test_answers_become_labels():
    pins = tags()
    pins.read(1.0, f"{box(100, 100)} red car; {box(300, 200)} bus", 1.0)
    first = {tag.text: tag.key for tag in pins.tags}
    pins.read(2.0, f"{box(104, 102)} red car; {box(300, 200)} truck; {box(5000, 90)} lost; 10 10", 2.0)
    assert {tag.text: tag.key for tag in pins.tags} == first  # 한 번 다르게 불렀다고 이름을 바꾸지 않는다
    assert pins.tags[0].at == (100, 100)  # 조금 다르게 그렸다고 흔들리지 않는다
    pins.read(1.5, "N", 2.1)
    assert len(pins.tags) == 2  # 늦게 온 옛 답은 버린다
    pins.read(3.0, f"{box(300, 200)} truck", 3.0)
    assert {tag.text for tag in pins.tags} == {"red car", "truck"}
    pins.read(4.0, f"{box(300, 200)} truck", 4.0)
    assert [tag.text for tag in pins.tags] == ["truck"]
    pins.read(5.0, "I am not sure.", 5.0)
    assert pins.judged == 4 and len(pins.tags) == 1
    pins.read(6.0, "E", 6.0)
    assert not pins.over
    pins.read(7.0, "E", 7.0)
    assert pins.over


def test_a_wrong_label_is_replaced_in_place():
    pins = tags()
    pins.read(1.0, f"{box(100, 100)} thing; {box(500, 300)} animal", 1.0)
    for at in (2.0, 3.0):  # 오른쪽 것은 화면에서 나갔고 왼쪽 것은 이름이 틀렸다
        pins.read(at, f"{box(100, 100)} animal", at)
    assert [(tag.text, tag.at) for tag in pins.tags] == [("animal", (100, 100))]


def test_two_things_may_have_the_same_text():
    pins = tags()
    pins.read(1.0, f"{box(100, 100)} car; {box(300, 200)} car", 1.0)
    pins.read(2.0, f"{box(300, 205)} car; {box(100, 104)} car", 2.0)
    assert len(pins.tags) == 2 and {tag.at for tag in pins.tags} == {(100, 100), (300, 200)}
    pins.read(3.0, "\n".join(f"{box(40 * n + 20, 300)} t{n};" for n in range(12)), 3.0)
    assert len(pins.tags) == 8 and all(tag.text.startswith("t") for tag in pins.tags)  # 방금 본 것이 먼저다


def test_only_the_words_are_shown():
    pins = tags()
    pins.read(1.0, f"{box(100, 100)} text: car); {box(300, 200)}: 'bus'\n{box(500, 100)} words: (van)", 1.0)
    assert [tag.text for tag in pins.tags] == ["car", "bus", "van"]


def test_a_label_slides_to_a_box_that_is_far_off():
    pins = tags()
    pins.read(1.0, f"{box(100, 100)} car", 1.0)
    pins.read(2.0, f"{box(122, 100)} car", 2.0)
    places = [pins.follow(2.0 + n / 30)[0][1] for n in range(20)]
    assert len(pins.tags) == 1 and 100 <= places[0] < 112 and places == sorted(places) and places[-1] >= 121


class Reel:
    """`draw(그림, 때)`로 그린 1초에 20장짜리 화면."""

    def __init__(self, draw, seconds: float = 2.0):
        self.size, self._kept = (WIDTH, HEIGHT), []
        ground = cv2.resize(np.random.default_rng(1).integers(60, 110, (HEIGHT // 8, WIDTH // 8, 3), np.uint8), self.size)
        for n in range(int(20 * seconds)):
            image = ground.copy()
            draw(image, n / 20)
            self._kept.append((n / 20, image))

    past, picture = Track.past, Track.picture


def car(image, x: float, y: float, half: float) -> None:
    x, y, h = round(x), round(y), half
    cv2.rectangle(image, (round(x - h), round(y - h)), (round(x + h), round(y + h)), (40, 40, 200), -1)
    cv2.rectangle(image, (round(x - h * 0.6), round(y - h * 0.6)), (round(x + h * 0.6), round(y - h * 0.1)), (230, 220, 210), -1)
    cv2.circle(image, (round(x + h * 0.5), round(y + h * 0.5)), max(2, round(h * 0.2)), (250, 250, 250), -1)


def test_a_thing_that_comes_closer_is_followed():
    trail = Trail(Reel(lambda image, at: car(image, 150 + 80 * at, 60 + 90 * at, 14 * 1.6 ** at)), 0.0, (136, 46, 164, 74))
    trail.go(1.95)
    assert not trail.lost and math.dist(trail.middle, (306, 235)) < 8 and 45 < trail.size[0] < 95


def test_a_label_does_not_stay_on_ground_that_looks_alike():
    def draw(image, at):
        car(image, 420, 200, 20)  # 늘 서 있는 똑같이 생긴 것
        if at < 1:
            car(image, 240 + 160 * at, 200, 20)

    trail = Trail(Reel(draw), 0.0, (220, 180, 260, 220))
    trail.go(0.9)
    assert not trail.lost and math.dist(trail.middle, (384, 200)) < 8
    trail.go(1.95)
    assert trail.lost


def test_an_answer_about_a_picture_long_gone_is_dropped():
    reel = Reel(lambda image, at: car(image, 200 + 100 * at, 200, 20))
    reel._kept = reel._kept[20:]
    pins = Tags(reel)
    pins.read(0.5, f"{box(250, 200)} car", 1.9)
    assert not pins.tags
    pins.read(1.0, f"{box(300, 200)} car", 1.95)
    assert math.dist(pins.tags[0].at, (395, 200)) < 8


def test_a_label_goes_out_with_its_thing():
    trail = Trail(Reel(lambda image, at: car(image, 200, HEIGHT - 120 + 160 * at, 24)), 0.0, (176, HEIGHT - 144, 224, HEIGHT - 96))
    trail.go(0.5)
    assert not trail.lost
    trail.go(1.2)
    assert trail.lost


# ------------------------------------------------------------ 점수판과 표시


def judge(picture: dict) -> str:
    """한 장에 모인 열두 순간이 저마다 빨가면 A."""
    sheet = cv2.imdecode(np.frombuffer(base64.b64decode(picture["source"]["data"]), np.uint8), cv2.IMREAD_COLOR).astype(int)
    high, wide = sheet.shape[0] // 3, sheet.shape[1] // 4
    cells = [sheet[high * (n // 4 + 1) - 12, wide * (n % 4) + 12] for n in range(film.MOMENTS)]
    return "".join("A" if r > b + 60 else "N" for b, _, r in cells)


def strip(messages: list[dict]) -> list[dict]:
    return [say(judge(next(part for part in reversed(messages[-1]["content"]) if part["type"] == "image")))]


class Clock:
    """손으로 돌리는 시계. 등은 `red`가 참인 때에 켜진다."""

    def __init__(self, monkeypatch, red, seconds: float = 6.25):
        self.now, self.red = 100.0, red
        monkeypatch.setattr(film.time, "perf_counter", lambda: self.now)
        self.lamp = Lamp()
        self.film = Film(self.lamp, [0, 0, 10, 10], 1, seconds)

    def run(self, until: float, busy=lambda at: False) -> list[tuple[float, dict]]:
        """0.03초마다 한 번씩, 바쁘지 않으면 물을 것을 받는다."""
        shots = []
        while self.now - 100 < until:
            self.lamp.show(LAMP_RED if self.red(self.now - 100) else GREY)
            self.film.remember()
            if not busy(self.now - 100) and (shot := self.film.shot()):
                shots.append(shot)
            self.now += 0.03
        return shots


def test_quick_repetitions_are_all_counted_whatever_the_answers_do(monkeypatch):
    clock = Clock(monkeypatch, lambda at: at % 0.5 >= 0.25)
    shots = clock.run(6.5)
    told, counts = 0, []
    for at, picture in sorted(shots, key=lambda shot: math.sin(30 * shot[0])):  # 뒤섞여 온 답
        told += len(clock.film.read(at, judge(picture)))
        counts.append(clock.film.begun(0))
    assert counts == sorted(counts) and counts[-1] == told == 12 and not clock.film.rest


def test_counting_catches_up_after_a_slow_answer(monkeypatch):
    clock = Clock(monkeypatch, lambda at: at % 0.5 >= 0.25)
    shots = clock.run(6.5, busy=lambda at: 1.5 < at < 4.5)
    for at, picture in shots:
        clock.film.read(at, judge(picture))
    assert clock.film.begun(0) == 12 and not clock.film.rest


def test_what_never_got_an_answer_does_not_hold_up_the_rest(monkeypatch):
    clock = Clock(monkeypatch, lambda at: 2 <= at < 3 or 4 <= at < 5)
    for at, picture in clock.run(6.5)[1:]:
        clock.film.read(at, judge(picture))
    assert clock.film.begun(0) == 0
    clock.film.close()
    assert clock.film.begun(0) == 2


def test_an_answer_that_makes_no_sense_or_stands_alone_changes_nothing(monkeypatch):
    clock = Clock(monkeypatch, lambda at: 2 <= at < 3)
    shots = clock.run(6.5)
    for n, (at, picture) in enumerate(shots):
        right = judge(picture)
        clock.film.read(at, {1: "I see a lamp.", 3: right[:-1]}.get(n, "NNN" + right[3:6] + "A" + right[7:] if n == 6 else right))
    assert clock.film.begun(0) == 1


def test_a_doubt_of_one_moment_does_not_count_twice(monkeypatch):
    clock = Clock(monkeypatch, lambda at: 1 <= at < 3)
    for at, picture in clock.run(6.5):
        slot = round((at - 100) / film.EACH) - film.MOMENTS + 1
        clock.film.read(at, "".join("N" if slot + n == 20 else each for n, each in enumerate(judge(picture))))
    assert clock.film.begun(0) == 1


def test_nothing_is_asked_while_the_counted_picture_stays_the_same(monkeypatch):
    clock = Clock(monkeypatch, lambda at: False)
    assert len(clock.run(5)) == 1
    clock.film.forget()
    assert len(clock.run(6.5)) == 1


@pytest.mark.parametrize("first", [GREY, LAMP_RED])
def test_a_scoreboard_counts_what_it_saw_begin(start, first):
    situations = [{"name": "골", "when": "the lamp is red"}]

    def brain(messages):
        if "Choices:" in str(messages[0]["content"]):
            return strip(messages)
        return [use("follow", situations=situations, seconds=2.5, board=["골"])] if len(messages) == 1 else [say("끝")]

    server = FakeClaude(brain, first_token=0.02)
    agent, events = start(server)
    agent.screen = agent.body.screen = screen = Lamp()
    screen.show(first)
    agent.submit("골 세어 줘")
    assert events.wait("board")["lines"] == [("골", 0)]
    time.sleep(0.5)
    for color in (GREY, LAMP_RED, GREY, LAMP_RED):
        screen.show(color)
        time.sleep(0.4)
    result = events.wait("action", name="follow", timeout=6)["result"]
    assert "골 2" in result and ("already when the watching began" in result) == (first == LAMP_RED)
    assert events.of("board")[-1] == {"lines": [("골", 2)], "seconds": 8}


def test_marks_can_stay_and_be_cleared(start):
    def brain(messages):
        turn = len(messages) // 2
        return [[use("annotate", marks=[{"shape": "line", "at": [10, 10], "to": [50, 50], "color": "#00ff00"}], seconds=0)],
                [use("annotate", marks=[])], [use("follow", situations=[{"name": "a", "when": "b"}], seconds=2, board=["c"])],
                [say("끝")]][turn]

    agent, events = start(FakeClaude(brain, first_token=0.0))
    agent.submit("선을 그어 줘")
    events.wait("done")
    assert [(len(each["marks"]), each["seconds"]) for each in events.of("annotate")] == [(1, 0), (0, 6)]
    assert events.of("annotate")[0]["marks"][0]["to"] == (100, 100)
    assert "board names no situation" in events.wait("action", name="follow")["result"]
