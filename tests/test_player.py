"""보고 판단해서 누르기. 가짜 서버는 늦게 답하고 표적은 그사이에도 움직인다. 진짜 모델이 잘 보는지는 여기서 알 수 없다."""

from __future__ import annotations

import base64
import math
import time

import cv2
import numpy as np
import pytest

from conftest import StillScreen, until
from fake_claude import FakeClaude, say, use
from livepilot import guard
from livepilot.player import Game, Track
from livepilot.screen import Frame

WIDTH, HEIGHT, RADIUS = 640, 360, 18
RED, BLUE = (40, 40, 220), (220, 90, 40)


class Field(StillScreen):
    """표적이 움직이는 놀이판. 지금 시각에 맞는 그림을 그때그때 그린다."""

    size, width, height = (WIDTH, HEIGHT), WIDTH, HEIGHT

    def __init__(self, *targets) -> None:
        self.began = time.perf_counter()
        self.targets = [{"at": at, "speed": speed, "color": color, "gone": None} for at, speed, color in targets]

    def place(self, target, now=None) -> tuple[float, float]:
        passed = (now or time.perf_counter()) - self.began
        return target["at"][0] + target["speed"][0] * passed, target["at"][1] + target["speed"][1] * passed

    def alive(self, now=None):
        return [each for each in self.targets if each["gone"] is None or (now or time.perf_counter()) < each["gone"]]

    @property
    def frame(self) -> Frame:
        now = time.perf_counter()
        image = np.full((HEIGHT, WIDTH, 3), 30, np.uint8)
        for each in self.alive(now):
            x, y = self.place(each, now)
            cv2.circle(image, (round(x), round(y)), RADIUS, each["color"], -1, cv2.LINE_AA)
            cv2.putText(image, "7", (round(x) - 7, round(y) + 7), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (255, 255, 255), 2)
        return Frame(int(now * 60), now, image)

    def crop(self, region, frame=None):
        x0, y0, x1, y1 = region
        if not (0 <= x0 < x1 <= WIDTH and 0 <= y0 < y1 <= HEIGHT):
            raise ValueError("bad region")
        return (frame or self.frame).image[y0:y1, x0:x1]

    def to_desktop(self, point):
        return tuple(point)

    def hit(self, at) -> dict | None:
        """이 자리에 있는 표적을 터뜨린다."""
        now = time.perf_counter()
        for each in self.alive(now):
            if each["gone"] is None and math.dist(self.place(each, now), at) <= RADIUS:
                each["gone"] = now + 0.1  # 눌린 뒤에도 잠깐은 보인다
                return each
        return None


def spots(messages, color) -> list[tuple[int, int]]:
    data = next(part["source"]["data"] for part in reversed(messages[-1]["content"]) if part["type"] == "image")
    image = cv2.imdecode(np.frombuffer(base64.b64decode(data), np.uint8), cv2.IMREAD_COLOR)
    near = (np.abs(image.astype(int) - color).max(axis=2) < 60).astype(np.uint8)
    count, _, stats, centers = cv2.connectedComponentsWithStats(near)
    return [tuple(map(round, centers[n])) for n in range(1, count) if stats[n, cv2.CC_STAT_AREA] > 200]


@pytest.fixture
def play(start, desk):
    def make(field, answer, wait=0.4, target=guard.Target(app="game.exe", title="게임"), **args):
        def brain(messages):
            if "Goal: " in str(messages[-1]["content"]):
                return [say(answer(messages))]
            if len(messages) == 1:
                return [use("play", **({"goal": "빨간 것만", "region": [0, 0, WIDTH, HEIGHT], "seconds": 3} | args))]
            return [say("끝")]

        server = FakeClaude(brain, first_token=0.0)
        slow = server.brain
        server.brain = lambda messages: (time.sleep(wait) if "Goal: " in str(messages[-1]["content"]) else None, slow(messages))[1]
        agent, events = start(server, target=target)
        agent.screen = agent.body.screen = field
        hits, tap = [], agent.hands.tap

        def tapped():
            hits.append(field.hit(desk.at))
            tap()

        agent.hands.tap = tapped
        agent.submit("해 줘")
        return agent, events, server, hits

    return make


def red(messages) -> str:
    return "; ".join(f"{x} {y}" for x, y in spots(messages, RED)) or "N"


def test_moving_targets_are_hit_although_the_answer_is_late(play):
    field = Field(((60, 80), (70, 0), RED), ((560, 180), (-70, 15), RED), ((300, 300), (0, -40), BLUE))
    agent, events, server, hits = play(field, red)
    result = events.wait("action", name="play", timeout=25)
    assert not result["failed"], result
    assert [each and each["color"] for each in hits] == [RED, RED], result
    assert "Clicked 2 times" in result["result"]
    events.wait("done", timeout=10)


def test_the_same_target_is_not_clicked_twice(play):
    """세 연결이 겹쳐 답하므로 같은 표적을 여러 번 누르라고 한다."""
    field = Field(((320, 180), (60, 0), RED))
    agent, events, server, hits = play(field, red, seconds=2)
    events.wait("action", name="play", timeout=10)
    assert len(hits) == 1 and hits[0]


def test_nothing_is_clicked_when_nothing_fits(play, desk):
    field = Field(((320, 180), (60, 0), BLUE))
    agent, events, server, hits = play(field, red, seconds=1.5)
    assert "Clicked 0 times" in events.wait("action", name="play", timeout=10)["result"] and not desk.clicks()


def test_keys_are_pressed_and_the_end_needs_two_answers(play, desk):
    field = Field(((40, 180), (150, 0), RED))

    def answer(messages):
        x = max((x for x, _ in spots(messages, RED)), default=999)
        return "A" if x < 250 else "E"

    agent, events, server, hits = play(field, answer, wait=0.1, seconds=10, click=False, until="the disc is on the right",
                                       keys=[{"key": "space", "when": "the disc is on the left"}])
    result = events.wait("action", name="play", timeout=8)["result"]
    assert desk.log.count(("key", 0x20)) >= 2 and not desk.clicks() and "what you were waiting for happened" in result


def test_it_stops_at_max_count(play):
    field = Field(*(((80 + 110 * n, 180), (0, 0), RED) for n in range(5)))
    agent, events, server, hits = play(field, red, max_count=2, seconds=20)
    assert "max_count was reached" in events.wait("action", name="play", timeout=6)["result"] and len(hits) == 2


def test_it_never_clicks_what_needs_consent(play, desk):
    field = Field(((320, 180), (0, 0), RED))
    agent, events, server, hits = play(field, red, target=guard.Target(name="보내기", kind=50000, app="app.exe", title="메일"))
    result = events.wait("action", name="play", timeout=8)
    assert result["failed"] and "user can confirm" in result["result"] and not desk.clicks()


def test_the_user_can_stop_it(play, desk):
    field = Field(((320, 180), (0, 0), BLUE))
    agent, events, server, hits = play(field, red, seconds=300)
    until(lambda: len(server.requests) > 1)
    began = time.perf_counter()
    agent.stop()
    events.wait("state", state="idle", timeout=4)
    assert time.perf_counter() - began < 2


@pytest.mark.parametrize("speed", [(0, 0), (120, 0), (-90, 70), (260, 0)])
def test_a_target_is_followed_among_equal_ones(speed):
    """옆에 똑같이 생긴 것이 나란히 움직여도 처음 것을 따라간다."""
    field = Field(((320 - speed[0] / 2, 180 - speed[1] / 2), speed, RED), ((320 - speed[0] / 2, 240 - speed[1] / 2), speed, RED))
    track = Track(field, [0, 0, WIDTH, HEIGHT])
    until(lambda: track.remember() or len(track._kept) > 2)
    start = track._kept[-1][0]
    first = field.place(field.targets[0], start)
    while time.perf_counter() < start + 0.7:
        track.remember()
        time.sleep(0.01)
    end = track._kept[-1][0]
    assert math.dist(track.trace(start, first, end), field.place(field.targets[0], end)) < 8


def test_a_target_that_vanished_is_not_clicked():
    field = Field(((320, 180), (0, 0), RED))
    track = Track(field, [0, 0, WIDTH, HEIGHT])
    track.remember()
    start = track._kept[-1][0]
    field.targets[0]["gone"] = time.perf_counter() + 0.1
    while time.perf_counter() < start + 0.4:
        track.remember()
        time.sleep(0.01)
    assert track.trace(start, (320, 180), time.perf_counter()) is None


def test_answers_that_make_no_sense_do_nothing():
    field = Field()
    game = Game(Track(field, [0, 0, WIDTH, HEIGHT]), None, None, None, True, [], 0)
    for answer in ("", "I see a red disc.", "900 900", "Z"):
        game.do(time.perf_counter(), answer)
    assert not game.judged and not game.clicks
    with pytest.raises(ValueError):
        Game(game.track, None, None, None, False, [], 0)
