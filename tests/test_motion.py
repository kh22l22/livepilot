"""영상을 건너뛰며 장면 찾기와, 되튀는 횟수 세기. 눈은 가짜 서버가 그림의 색을 보고 대신한다."""

from __future__ import annotations

import base64
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from conftest import until
from fake_claude import FakeClaude, say, use
from livepilot import eyes, guard, seeker as seeking, tally
from livepilot.hands import Interrupted
from livepilot.screen import Frame, Screen, jpeg_block
from livepilot.seeker import Reel, Shot, chosen, clock, report, sheet, spread

RED, GREY = (0, 0, 230), (120, 120, 120)
BAR = {"region": [100, 100, 900, 550], "start": [120, 530], "end": [880, 530]}


class Stage(Screen):
    """그려 주는 대로 보여 주는 화면. 모델 좌표의 두 배가 실제 좌표다."""

    def __init__(self) -> None:
        self.left = self.top = 0
        self.width, self.height, self.size = 2560, 1440, (1280, 720)
        self._cond, self._frame, self.last_change = threading.Condition(), None, 0.0
        self._changes = []
        self.image = np.full((1440, 2560, 3), 250, np.uint8)
        self.show()

    def rest(self, on: bool) -> None:
        """그려 줄 때만 바뀌므로 쉴 것이 없다."""

    def show(self) -> None:
        with self._cond:
            self._frame = Frame(self._frame.seq + 1 if self._frame else 1, time.perf_counter(), self.image.copy())
            self._cond.notify_all()

    def settle(self, since, **_):
        return self.frame

    def block(self, frame=None):
        return jpeg_block(np.zeros((72, 128, 3), np.uint8))


class Player(Stage):
    """그림 위에 재생 막대가 겹친 재생기. `scene` 사이만 빨갛다."""

    def __init__(self, scene=(0.70, 0.74), delay=0.03, popup=False) -> None:
        self.scene, self.delay, self.popup, self.now, self.moving = scene, delay, popup, 0.0, False
        super().__init__()
        self.draw()

    def draw(self) -> None:
        picture = self.image[200:1100, 200:1800]
        picture[:] = RED if self.scene[0] <= self.now <= self.scene[1] else GREY
        cv2.putText(picture, f"{self.now:.4f}", (300, 400), 0, 6, (255, 255, 255), 12)
        self.show()

    def press(self, x: int) -> None:
        def later():
            time.sleep(self.delay)
            self.now = min(max((x - 240) / 1520, 0), 1)
            self.draw()

        if self.popup:  # 미리 보기는 영상보다 먼저 뜬다
            self.image[800:1020, x - 100:x + 100] = (x % 255, 90, 200)
            self.show()
        threading.Thread(target=later, daemon=True).start()


class Slow(Player):
    """불러오는 데 오래 걸리고, 그 사이에 다른 곳을 누르면 불러오던 것이 끊긴다. `spinner`면 그동안 한가운데서 표시가 돈다."""

    def __init__(self, spinner=False, **more) -> None:
        self.presses, self.spinner = 0, spinner
        super().__init__(**more)

    def press(self, x: int) -> None:
        self.presses += 1

        def later(mine: int) -> None:
            began, turn = time.perf_counter(), 0
            while time.perf_counter() - began < self.delay:
                time.sleep(0.016)
                if mine != self.presses:
                    return
                if self.spinner:
                    turn += 1
                    cv2.ellipse(self.image, (1000, 650), (60, 60), 0, 0, 360, GREY, 14)
                    cv2.ellipse(self.image, (1000, 650), (60, 60), 0, turn * 25, turn * 25 + 120, (255, 255, 255), 14)
                    self.show()
            self.now = min(max((x - 240) / 1520, 0), 1)
            self.draw()

        threading.Thread(target=later, args=(self.presses,), daemon=True).start()


class Film(Slow):
    """틀 수도 있는 느린 재생기. 그림을 누르면 재생하거나 멈춘다. `stall`이면 그때(초)부터 1.5초 동안 불러오느라 멎는다."""

    def __init__(self, length=12.0, stall=None, dead=False, fps=30, **more) -> None:
        self.length, self.stall, self.dead, self.playing, self.closed, self.fps = length, stall, dead, False, False, fps
        super().__init__(**more)
        threading.Thread(target=self.run, daemon=True).start()

    def click(self, x: int, y: int) -> None:
        if abs(y - 1060) < 6:
            self.press(x)
        elif not self.dead:
            self.playing = not self.playing

    def run(self) -> None:
        last, held = time.perf_counter(), 0.0
        while not self.closed:
            time.sleep(0.03)
            now = time.perf_counter()
            passed, last = now - last, now
            self.playing = self.playing and self.now < 1  # 끝나면 저절로 멎는다
            if not self.playing:
                continue
            if self.stall is not None and self.now * self.length > self.stall and held < 1.5:
                held += passed
                turn = int(held * 700)
                cv2.ellipse(self.image, (1000, 650), (60, 60), 0, 0, 360, GREY, 14)
                cv2.ellipse(self.image, (1000, 650), (60, 60), 0, turn, turn + 120, (255, 255, 255), 14)
                self.show()
                continue
            before, self.now = self.now, min(self.now + passed / self.length, 1)
            if int(before * self.length * self.fps) != int(self.now * self.length * self.fps):
                self.draw()


def hands_for(player: Player):
    at = [0, 0]
    return SimpleNamespace(check=lambda: None, pause=time.sleep,
                           tap=lambda: player.click(*at) if isinstance(player, Film) else player.press(at[0]),
                           jump=lambda x, y: at.__setitem__(slice(None), (x, y)))


# ---------------------------------------------------------------- 장면 찾기


@pytest.mark.parametrize("length", [0, 60, 180, 700, 7200])
def test_places_cover_the_whole_video_first_and_then_fill_the_gaps(length):
    parts = spread(length)
    points = sorted(at for part in parts for at in part)
    assert len(set(points)) == len(points) and all(len(part) == 6 for part in parts)
    gaps = [b - a for a, b in zip([0, *points], [*points, 1])]
    assert max(gaps) <= 1.01 / len(points)
    first = sorted(parts[0] + parts[1])
    assert first[0] < 0.1 and first[-1] > 0.9 and max(b - a for a, b in zip(first, first[1:])) < 0.09


@pytest.mark.parametrize("popup", [False, True])
def test_the_picture_after_a_click_is_the_new_one(popup):
    player = Player(delay=0.12, popup=popup)
    reel = Reel(player, hands_for(player), lambda x, y: None, **BAR)
    assert not reel.playing()
    for at in (0.1, 0.72, 0.4, 0.9):
        shot = reel.shoot(at)
        assert abs(player.now - at) < 0.002  # 막대를 맞게 눌렀고, 그 자리의 그림이 나온 뒤에 찍었다
        assert (shot.image[5, 5][2] > 200) == (at == 0.72)


@pytest.mark.parametrize("spinner", [False, True])
def test_a_slow_video_gets_the_time_it_needs(spinner, monkeypatch):
    monkeypatch.setattr(seeking, "UNKNOWN", 0.15)
    player = Slow(delay=0.5, spinner=spinner)
    reel = Reel(player, hands_for(player), lambda x, y: None, **BAR)
    shots = [reel.shoot(at) for at in (0.1, 0.3, 0.72, 0.5, 0.9, 0.73, 0.2)]
    assert [shot.fresh for shot in shots[-4:]] == [True] * 4  # 몇 번 놓치면 얼마나 기다려야 하는지 안다
    for shot in shots:
        assert not shot.fresh or (shot.image[5, 5][2] > 200) == (0.70 <= shot.at <= 0.74)  # 앞의 그림을 그 자리의 것으로 여기지 않는다
    assert 0.5 < reel.pace < 0.7


def test_a_narrow_part_can_be_searched_and_no_pixel_is_clicked_twice():
    player = Player()
    reel = lambda left, right: Reel(player, hands_for(player), lambda x, y: None, **dict(BAR, start=[left, 530], end=[right, 530]))
    part = reel(500, 536)  # 화면의 작은 재생기에서 30초쯤 되는 구간
    places = part.places(161)
    assert len(places) == len({part._spot(at) for at in places}) == 48
    tight = reel(500, 512)
    places = tight.places(161)
    assert 20 <= len(places) == len({tight._spot(at) for at in places}) < 48
    with pytest.raises(ValueError, match="too narrow"):
        reel(500, 504)
    with pytest.raises(ValueError, match="same height"):
        reel(500, 480)


@pytest.mark.parametrize("stall", [None, 2.0])
def test_a_played_video_is_watched_and_the_scene_found_again(stall):
    player = Film(scene=(0.5, 0.56), delay=0.3, stall=stall)  # 12초 가운데 0.7초만 나온다
    reel = Reel(player, hands_for(player), lambda x, y: None, **BAR)
    assert reel.roll(player.length)
    red, shots = None, []
    while not reel.over and not red:
        if shot := reel.watch(0.25):
            shots.append(shot)
            red = shot if shot.image[5, 5][2] > 200 else None
    assert red and abs(red.at - 0.5) * player.length < 0.7 and 5 <= len(shots) <= 12
    reel.halt()
    assert not player.playing and player.now > 0.5
    assert any(0.5 <= player.now <= 0.56 for spot in reel.around(red.at)[:4] if reel.shoot(spot))
    player.closed = True


@pytest.mark.parametrize("fps", [30, 5])
def test_a_video_is_stopped_but_a_standing_one_is_left_alone(fps):
    player = Film(delay=0.1, fps=fps)
    reel = Reel(player, hands_for(player), lambda x, y: None, **BAR)
    reel.halt()
    assert not player.playing
    player.playing = True
    reel.halt()
    assert not player.playing

    def fade():  # 멈춘 뒤 단추들이 스르르 사라진다
        for n in range(12):
            player.image[200:320, 200:1800] = 120 + n * 10
            player.show()
            time.sleep(0.03)

    threading.Timer(0.4, fade).start()
    reel.halt()
    assert not player.playing
    player.closed = True


def test_watching_ends_with_the_video_and_does_not_start_it_again():
    player = Film(scene=(2, 3), length=3.0, delay=0.1)
    reel = Reel(player, hands_for(player), lambda x, y: None, **BAR)
    assert reel.roll(player.length)
    began = time.perf_counter()
    while not reel.over:
        reel.watch(0.25)
    assert player.now > 0.9 and time.perf_counter() - began < 6 and reel.place > 0.97
    reel.halt()
    assert player.now > 0.9
    player.closed = True


def test_a_video_that_cannot_be_played_is_noticed(monkeypatch):
    monkeypatch.setattr(seeking, "PATIENCE", 0.6)
    player = Film(delay=0.1, dead=True)
    assert not Reel(player, hands_for(player), lambda x, y: None, **BAR).roll(player.length)
    player.closed = True


def test_a_timeline_that_changes_nothing_is_reported(monkeypatch):
    monkeypatch.setattr(seeking, "UNKNOWN", 0.1)
    monkeypatch.setattr(seeking, "PATIENCE", 0.2)
    player = Player()
    player.press = lambda x: None
    reel = Reel(player, hands_for(player), lambda x, y: None, **BAR)
    with pytest.raises(ValueError, match="does not change the picture"):
        for n in range(8):
            reel.shoot(0.1 + n / 10)


def test_a_video_that_is_still_loading_is_not_taken_for_a_playing_one():
    player = Slow(delay=0.6, spinner=True)
    player.press(600)
    assert not Reel(player, hands_for(player), lambda x, y: None, **BAR).playing()


def test_the_same_slide_for_long_does_not_hold_up_the_search(monkeypatch):
    monkeypatch.setattr(seeking, "SURE", 0.8)
    player = Player()
    reel = Reel(player, hands_for(player), lambda x, y: None, **BAR)
    for at in (0.1, 0.72, 0.4):
        reel.shoot(at)
    player.press = lambda x: None  # 여기부터는 어디를 눌러도 같은 그림이다
    began = time.perf_counter()
    shots = [reel.shoot(0.1 + n / 12) for n in range(10)]
    assert time.perf_counter() - began < 6 and all(shot.fresh for shot in shots[4:])


def test_a_playing_video_is_noticed_before_anything_is_clicked():
    player = Player()
    stop = threading.Event()

    def play():
        while not stop.wait(0.02):
            player.now += 0.0007
            player.draw()

    threading.Thread(target=play, daemon=True).start()
    try:
        assert Reel(player, hands_for(player), lambda x, y: None, **BAR).playing()
    finally:
        stop.set()


def test_every_place_is_checked_before_it_is_clicked():
    def refuse(x, y):
        raise PermissionError("Stopped")

    player = Player()
    with pytest.raises(PermissionError):
        Reel(player, hands_for(player), refuse, **BAR).shoot(0.5)
    assert player.now == 0


@pytest.mark.parametrize("bar", [{"start": [880, 530], "end": [120, 530]}, {"start": [120, 530], "end": [880, 300]}])
def test_a_wrong_timeline_is_refused(bar):
    with pytest.raises(ValueError, match="timeline"):
        Reel(Player(), None, None, **(BAR | bar))


INSIDE = {"start": [134, 530], "end": [866, 530]}  # 진짜 끝(120, 880)보다 안쪽을 짚었다


def timeline(player, length=180.0, **other):
    """앱이 알려 주는 재생 막대. 시각은 0.2초 단위로 바뀐다."""
    return guard.Slider(**({"left": 200, "right": 1800, "low": 0.0, "high": length,
                            "value": lambda: int(player.now * length * 5) / 5} | other))


def test_the_true_ends_of_the_timeline_are_measured():
    player = Player(scene=(2, 3))
    reel = Reel(player, hands_for(player), lambda x, y: None, **BAR | INSIDE, slider=timeline(player))
    assert reel.measuring and reel.margins(48) == []
    for at in (0.7, 0.2, 0.5):
        reel.shoot(at)
    assert not reel.measuring
    assert abs(reel._spot(reel.first)[0] - 240) <= 3 and abs(reel._spot(reel.last)[0] - 1760) <= 3
    before, after = reel.margins(48)
    assert before == reel.first < 0 and 1 < after < reel.last
    reel.shoot(0.25)
    seconds, share = reel.tell(0.25, 175)
    assert abs(seconds - player.now * 180) < 0.5 and abs(share - player.now) < 0.003
    assert reel.tell(reel.first, 175)[0] == pytest.approx(0, abs=0.3) and reel.tell(0.25, 0)[0] == 0


def test_a_part_of_the_timeline_is_not_widened():
    player = Player(scene=(2, 3))
    reel = Reel(player, hands_for(player), lambda x, y: None, **BAR | {"start": [400, 530], "end": [600, 530]}, slider=timeline(player))
    for at in (0.7, 0.2, 0.5):
        reel.shoot(at)
    assert not reel.measuring and (reel.first, reel.last) == (0.0, 1.0) and reel.margins(48) == []
    assert abs(reel.tell(0.0, 47)[0] - (400 - 120) / 760 * 180) < 0.6  # 부분을 찾아도 시각은 플레이어의 것이다


@pytest.mark.parametrize("other", [{"value": lambda: 40.0}, {"value": lambda: None}, {"left": 900}, {"high": 0.0},
                                   {"value": iter([90.0, 20.0, 170.0, 60.0, 10.0, 150.0]).__next__}])
def test_what_is_no_timeline_is_not_trusted(other):
    player = Player(scene=(2, 3))
    reel = Reel(player, hands_for(player), lambda x, y: None, **BAR, slider=timeline(player, **other))
    for at in (0.7, 0.2, 0.5):
        reel.shoot(at)
    assert (reel.first, reel.last) == (0.0, 1.0) and reel.tell(0.5, 180) == (90.0, 0.5)


def test_answers_and_times_are_read():
    assert chosen("2, 5", 6) == [1, 4] and chosen("N", 6) == [] and chosen("7", 6) == [] and chosen("Picture 3.", 6) == [2]
    assert [clock(t) for t in (0, 65.4, 3725)] == ["0:00", "1:05", "1:02:05"]


def test_the_report_joins_neighbours_into_one_scene():
    shots = [Shot(at, None) for at in (0.1, 0.3, 0.5, 0.7, 0.9)]
    said = report(shots, [0.5, 0.3, 0.9], None, 4.0, 100)
    assert "Seen at 0:30 (30.0%), 0:50 (50.0%); not at 0:10 (10.0%) nor at 1:10 (70.0%)." in said
    assert "Seen at 1:30 (90.0%); not at 1:10 (70.0%) nor at any place after." in said
    assert "None of them showed it" in report(shots, [], None, 4.0, 0)


def test_the_report_does_not_count_what_was_not_loaded():
    shots = [Shot(0.1, None), Shot(0.3, None, False), Shot(0.5, None), Shot(0.7, None, False), Shot(0.7, None)]
    said = report(shots, [], None, 9.0, 100, pace=2.5, cut=True)
    assert "Looked at 3 places" in said and "At 1 more places the picture did not load in time" in said
    assert "time was up" in said and "loads slowly, about 2.5 s" in said and "None of them showed it" in said
    assert "With `watch` it is played through" in said


def test_the_report_tells_what_was_watched():
    shots = [Shot(at / 100, None) for at in range(100)]
    said = report(shots, [], None, 9.0, 100, pace=2.5, rolled=1.0)
    assert "playing it from the start to about 1:40" in said and "Hardly anything was missed" in said and "With `watch`" not in said
    assert "Give the play button" in report(shots, [], None, 9.0, 100, pace=2.5, rolled=0.0)
    assert "the picture there does not show it" in report(shots, [0.5], 0.5, 9.0, 100, rolled=0.6, sure=False)


def eye(messages: list[dict]) -> list[dict]:
    """빨간 그림의 번호를 말한다."""
    data = next(part["source"]["data"] for part in reversed(messages[-1]["content"]) if part["type"] == "image")
    image = cv2.imdecode(np.frombuffer(base64.b64decode(data), np.uint8), cv2.IMREAD_COLOR).astype(int)
    if image.shape[0] == image.shape[1] * 450 // 800:  # 한 장만 크게 물었다
        cells = [image]
    else:
        cells = [cell for row in np.array_split(image, 2) for cell in np.array_split(row, 3, axis=1)]
    red = [n for n, cell in enumerate(cells, 1) if (spot := cell[40, 20])[2] > spot[0] + 80]
    return [say(", ".join(map(str, red)) or "N")]


def seeker(**args):
    def answer(messages):
        if "Looking for:" in str(messages[0]["content"]):
            return eye(messages)
        return [use("seek", **({"what": "빨간 화면", "length_s": 180} | BAR | args))] if len(messages) == 1 else [say("끝")]

    return answer


@pytest.fixture
def cinema(start, desk, monkeypatch):
    def make(player=None, target=guard.Target(app="app.exe", title="앱"), **args):
        server = FakeClaude(seeker(**args), first_token=0.02)
        agent, events = start(server, target=target)
        screen = player or Player()
        agent.screen = agent.body.screen = screen
        tap = agent.hands.tap
        monkeypatch.setattr(agent.hands, "tap", lambda: (tap(), screen.click(*desk.at) if isinstance(screen, Film) else screen.press(desk.at[0])))
        return agent, events, screen

    return make


@pytest.mark.parametrize("scene, said", [((0.0, 0.012), "0:0"), ((0.988, 1.0), "2:5")])
def test_seek_looks_at_the_very_start_and_end(cinema, scene, said):
    agent, events, player = cinema(player=Player(scene=scene), length_s=175, **INSIDE)
    agent.body.inspector.slider = lambda x, y: timeline(player)
    agent.submit("빨간 장면을 찾아 줘")
    result = events.wait("action", name="seek", timeout=40)
    assert not result["failed"] and "The video now stands at" in result["result"] and said in result["result"], result
    assert scene[0] <= player.now <= scene[1]


def test_seek_plays_a_slow_video_from_its_true_start(cinema):
    agent, events, player = cinema(player=Film(scene=(0.0, 0.05), delay=0.15, length=12), length_s=11.7, watch=True, **INSIDE)
    agent.body.inspector.slider = lambda x, y: timeline(player, 12.0)
    agent.submit("빨간 장면을 찾아 줘")
    result = events.wait("action", name="seek", timeout=40)
    player.closed = True
    assert not result["failed"] and "The video now stands at 0:00" in result["result"], result
    assert player.now <= 0.05 and not player.playing


def test_seek_leaves_the_video_at_the_scene(cinema, desk):
    agent, events, player = cinema()
    agent.submit("빨간 장면을 찾아 줘")
    result = events.wait("action", name="seek", timeout=30)
    assert not result["failed"] and "The video now stands at 2:0" in result["result"], result
    assert 0.70 <= player.now <= 0.74
    assert all(y == 1061 for _, y in desk.clicks())  # 막대만 눌렀다
    events.wait("done", timeout=10)


def test_seek_lists_every_place(cinema):
    agent, events, player = cinema(every=True, length_s=60)
    agent.submit("빨간 장면을 모두 찾아 줘")
    result = events.wait("action", name="seek", timeout=30)["result"]
    assert result.count("Seen at") == 1 and "Looked at 24 places" in result and "now stands" not in result


def test_seek_says_so_when_nothing_is_found(cinema):
    agent, events, player = cinema(player=Player(scene=(2, 3)), length_s=60)
    agent.submit("빨간 장면을 찾아 줘")
    assert "None of them showed it" in events.wait("action", name="seek", timeout=30)["result"]


def test_seek_goes_back_to_places_that_did_not_load(cinema, monkeypatch):
    monkeypatch.setattr(seeking, "UNKNOWN", 0.05)
    agent, events, player = cinema(player=Slow(scene=(2, 3), delay=0.15), length_s=60)
    agent.submit("빨간 장면을 찾아 줘")
    result = events.wait("action", name="seek", timeout=40)["result"]
    assert "Looked at 24 places" in result and "did not load" not in result


@pytest.fixture
def sluggish(monkeypatch):
    """0.15초만 걸려도 느린 영상으로 보고, 세 곳만 눌러 본 뒤 틀게 한다."""
    monkeypatch.setattr(seeking, "SLOW", 0.15)
    monkeypatch.setattr(eyes, "JUMPS", (3, 0.0))


@pytest.mark.parametrize("args", [{}, {"play": [130, 520]}, {"watch": True}])
def test_seek_plays_a_slow_video_and_returns_to_the_short_scene(cinema, sluggish, args):
    player = Film(scene=(0.30, 0.36), delay=0.3)
    agent, events, player = cinema(player=player, length_s=12, **args)
    agent.submit("빨간 장면을 찾아 줘")
    result = events.wait("action", name="seek", timeout=40)
    assert not result["failed"] and "That includes playing it" in result["result"] and "The video now stands at 0:0" in result["result"], result
    assert 0.30 <= player.now <= 0.36 and not player.playing
    player.closed = True


def test_seek_goes_on_clicking_when_the_video_does_not_play(cinema, sluggish, monkeypatch):
    monkeypatch.setattr(seeking, "PATIENCE", 0.8)
    agent, events, player = cinema(player=Film(scene=(0.70, 0.74), delay=0.2, dead=True), length_s=90)
    agent.submit("빨간 장면을 찾아 줘")
    result = events.wait("action", name="seek", timeout=40)["result"]
    assert "did not work" in result and "The video now stands at 1:0" in result
    player.closed = True


def test_seek_lists_every_place_of_a_slow_video(cinema, sluggish):
    agent, events, player = cinema(player=Film(scene=(0.30, 0.36), delay=0.2, length=6), length_s=6, every=True)
    agent.submit("빨간 장면을 모두 찾아 줘")
    result = events.wait("action", name="seek", timeout=40)["result"]
    assert result.count("Seen at") == 1 and "to about 0:06" in result and not player.playing
    player.closed = True


def test_a_long_slow_video_is_not_played_unasked(cinema, sluggish, monkeypatch):
    monkeypatch.setattr(eyes, "ENOUGH", 3.0)
    agent, events, player = cinema(player=Film(scene=(2, 3), delay=0.2), length_s=400)
    agent.submit("빨간 장면을 찾아 줘")
    result = events.wait("action", name="seek", timeout=40)["result"]
    assert "With `watch` it is played through instead" in result and "about 6:40" in result and not player.playing
    player.closed = True


def test_seek_stops_when_it_has_taken_long_enough(cinema, monkeypatch):
    monkeypatch.setattr(eyes, "ENOUGH", 1.0)
    agent, events, player = cinema(player=Player(scene=(2, 3)), length_s=7200)
    agent.submit("빨간 장면을 찾아 줘")
    assert "time was up" in events.wait("action", name="seek", timeout=20)["result"]


def test_user_can_stop_the_search(cinema, desk):
    agent, events, player = cinema(player=Player(scene=(2, 3)), length_s=7200)
    agent.submit("빨간 장면을 찾아 줘")
    until(lambda: len(desk.clicks()) > 3, 10)
    agent.stop()
    events.wait("state", state="idle", timeout=3)
    before = len(desk.clicks())
    time.sleep(0.3)
    assert len(desk.clicks()) == before


def test_seek_never_clicks_something_risky(cinema, desk):
    agent, events, player = cinema(target=guard.Target(name="보내기", kind=50000, app="app.exe", title="메일"))
    agent.submit("빨간 장면을 찾아 줘")
    result = events.wait("action", name="seek", timeout=10)
    assert result["failed"] and "Stopped" in result["result"] and not desk.clicks()


def test_a_sheet_numbers_its_pictures():
    picture = np.full((450, 800, 3), GREY, np.uint8)
    one, six = (cv2.imdecode(np.frombuffer(base64.b64decode(sheet([Shot(0, picture)] * n)["source"]["data"]), np.uint8), 1)
                for n in (1, 6))
    assert one.shape == (450, 800, 3) and six.shape == (2 * (180 + 24), 3 * 322, 3)


# ---------------------------------------------------------------- 횟수 세기


def path(turns: list[float], end: float):
    """`turns`마다 바닥에 닿는 공의 높이. `end`에 바닥에 멎는다."""
    marks = [-0.3, *turns, end]

    def height(t: float) -> float:
        if t >= end:
            return 0.0
        n = next(n for n, mark in enumerate(marks) if mark > t)
        a, b = marks[n - 1], marks[n]
        return 300 * 4 * (t - a) / (b - a) * (1 - (t - a) / (b - a))

    return height


def feed(thing: tally.Thing, places, step: float = 1 / 60, upright: bool = True) -> tally.Thing:
    """실제로 기다리지 않고 1초에 60장씩 보여 준다. `places`는 순간마다의 (자리, 다른 축) 또는 None."""
    for n, place in enumerate(places):
        part = np.full((400, 500, 3), 255, np.uint8)
        if place is not None:
            x, y = place
            cv2.circle(part, (round(x), round(y)), 20, (0, 180, 244), -1, cv2.LINE_AA)
        thing.look(1 + n * step, part, 1)
    return thing


def test_every_bounce_is_counted_and_the_final_rest_is_not():
    turns = [0.4, 0.75, 1.3, 1.5, 2.2, 2.6, 2.83]
    height = path(turns, 3.2)
    thing = feed(tally.Thing("공", "#f4b400"), [(200, 370 - height(n / 60)) for n in range(240)])
    assert len(thing.turns) == 7 and thing.rested
    assert all(abs(at - 1 - turn) < 0.02 for (at, _, _), turn in zip(thing.turns, turns))


@pytest.mark.parametrize("side, count", [("right", 3), ("left", 2)])
def test_a_pendulum_is_counted_on_the_side_asked_for(side, count):
    swing = [(250 + 150 * np.sin(2 * np.pi * n / 60), 200) for n in range(160)]
    assert len(feed(tally.Thing("추", "#f4b400", side), swing).turns) == count


def test_trembling_is_not_counted():
    wobble = [(200 + (n % 3 - 1), 200 + (n % 2)) for n in range(120)]
    assert not feed(tally.Thing("공", "#f4b400"), wobble).turns


def test_a_moment_out_of_sight_does_not_lose_the_count():
    height = path([0.5, 1.0, 1.5], 2.0)
    places = [None if 35 <= n < 42 else (200, 370 - height(n / 60)) for n in range(140)]
    assert len(feed(tally.Thing("공", "#f4b400"), places).turns) == 3


def test_a_frozen_screen_is_reported():
    thing = tally.Thing("공", "#f4b400")
    feed(thing, [(200, 100 + 5 * n) for n in range(20)])
    part = np.full((400, 500, 3), 255, np.uint8)
    cv2.circle(part, (200, 350), 20, (0, 180, 244), -1)
    thing.look(2.0, part, 1)
    assert len(thing.frozen) == 1
    assert "a turn may be missing" in tally._report([thing], 1.0, 21, "the time was up")[0]["text"]


def test_a_color_that_is_not_there_is_said():
    thing = feed(tally.Thing("공", "#00ff00"), [(200, 200)] * 5)
    assert "never seen" in tally._report([thing], 1.0, 5, "the time was up")[0]["text"]


class Bouncing(Stage):
    """누르면 공이 튀기 시작하는 화면."""

    def __init__(self, turns, end) -> None:
        super().__init__()
        self.lift, self.end = path(turns, end), end
        self.draw(0)

    def draw(self, t: float) -> None:
        self.image[200:1000, 400:1400] = 255
        cv2.circle(self.image, (800, round(900 - 1.5 * self.lift(t))), 40, (0, 180, 244), -1, cv2.LINE_AA)
        self.show()

    def go(self) -> None:
        def run():
            began = time.perf_counter()
            while (t := time.perf_counter() - began) < self.end + 0.05:
                self.draw(t)
                time.sleep(0.01)

        threading.Thread(target=run, daemon=True).start()


def test_tally_starts_the_movement_counts_and_shows_the_number(start, desk, monkeypatch):
    begin = {"action": "left_click", "coordinate": [50, 60]}
    call = use("tally", things=[{"name": "공", "color": "#f4b400"}], region=[200, 100, 700, 500], seconds=20, begin=begin)
    server = FakeClaude(lambda messages: [call] if len(messages) == 1 else [say("끝")], first_token=0.02)
    agent, events = start(server)
    screen = Bouncing([0.3, 0.7, 1.0, 1.35], 1.8)
    agent.screen = agent.body.screen = screen
    click = agent.hands.click
    monkeypatch.setattr(agent.hands, "click", lambda *args, **more: (click(*args, **more), screen.go()))
    agent.submit("공이 튄 횟수를 세어 줘")
    result = events.wait("action", name="tally", timeout=15)
    assert not result["failed"] and "turned back at the bottom 4 times" in result["result"], result
    assert "not counted" in result["result"] and "stood still" in result["result"]
    assert desk.clicks() == [(101, 121)]
    boards = events.of("board")
    assert [each["lines"] for each in boards] == [[("공", n)] for n in (0, 1, 2, 3, 4, 4)] and boards[-1]["seconds"] == 8


def test_the_user_can_use_the_mouse_while_it_counts(start, desk):
    call = use("tally", things=[{"name": "공", "color": "#f4b400"}], region=[200, 100, 700, 500], seconds=1.2)
    server = FakeClaude(lambda messages: [call] if len(messages) == 1 else [say("끝")], first_token=0.02)
    agent, events = start(server)
    agent.screen = agent.body.screen = Bouncing([0.3], 0.6)
    agent.submit("세어 줘")
    until(lambda: events.of("board"))
    desk.press(900, 900)
    assert not events.wait("action", name="tally", timeout=5)["failed"]
    assert not [each for each in events.of("state") if each["state"] == "paused"]


def test_counting_stops_when_the_user_says_so():
    stage = Bouncing([0.3], 0.6)

    def check():
        raise Interrupted

    with pytest.raises(Interrupted):
        tally.count(stage, SimpleNamespace(check=check), [tally.Thing("공", "#f4b400")], [200, 100, 700, 500], 5, lambda lines: None)
