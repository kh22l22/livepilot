"""Claude가 아닌 모델과 주고받기. 서버와 마우스만 가짜다."""

from __future__ import annotations

import json
import time

import numpy as np
import pytest

from conftest import until
from fake_claude import say, script, use
from fake_model import FakeModel
from livepilot import config, prompt, vault, wires
from livepilot.agent import CUT_OFF, SKIPPED

WAYS = {"chatgpt": ("terra", "api"), "gemini": ("helium", "api"), "ollama": ("open:gemma4:12b", "plan"),
        "server": ("open:qwen4", "api")}


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(config, "SAVED", tmp_path / "settings.json")
    for provider in ("chatgpt", "gemini"):
        monkeypatch.setenv(config.PROVIDERS[provider].key, "test-key")
    monkeypatch.setattr(wires, "RETRY", (0.01, 0.01))


@pytest.fixture(params=WAYS)
def way(request, start):
    """네 가지 연결을 차례로 시험한다. 위치를 비율로 말하는 모델이면 `at`이 바꿔 준다."""
    tier, account = WAYS[request.param]
    grid = config.find(tier).grid

    def begin(*replies, first_token=0.05, per_block=0.01, **settings):
        server = FakeModel(script(*replies), first_token=first_token, per_block=per_block)
        return server, *start(server, tier=tier, account=account, **settings)

    begin.name = request.param
    begin.at = lambda x, y: [round(x * grid / 1280), round(y * grid / 720)] if grid else [x, y]
    return begin


def history(body: dict) -> list[dict]:
    return body.get("input") or body["messages"][1:]


def told(body: dict) -> list[str]:
    """동작 결과로 보낸 글."""
    lines = []
    for item in history(body):
        if item.get("type") == "function_call_output":
            lines.append("\n".join(part["text"] for part in item["output"] if part["type"] == "input_text"))
        elif item.get("role") == "tool":
            lines.append(item["content"])
    return lines


def pictures(body: dict) -> int:
    return json.dumps(history(body)).count("/9j/")  # JPEG은 모두 이렇게 시작한다


def test_runs_actions_and_sees_the_screen(way, desk):
    server, agent, events = way([say("클릭합니다."), use("left_click", coordinate=way.at(640, 360)), use("type", text="안녕")],
                                [say("끝났습니다.")])
    agent.submit("인사해줘")
    assert events.wait("done")["text"] == "끝났습니다."
    (x, y), = desk.clicks()
    assert abs(x - 1280) <= 2 and abs(y - 720) <= 2
    assert [e[1] for e in desk.log if e[0] == "char"] == ["안", "녕"]
    first, second = server.requests
    assert "인사해줘" in json.dumps(history(first), ensure_ascii=False) and pictures(first) == 1
    assert len(told(second)) == 2 and pictures(second) == 2
    assert history(second)[:len(history(first))] == history(first)  # 앞의 기록이 그대로여야 서버의 캐시를 쓴다
    assert not server.rejected


def test_acts_before_the_reply_is_complete(way, desk):
    server, agent, events = way([use("left_click", coordinate=way.at(n, n)) for n in (100, 200, 300)], [say("끝")], per_block=0.4)
    agent.submit("세 번 눌러")
    events.wait("action")
    assert len(desk.clicks()) == 1
    events.wait("done")
    assert len(desk.clicks()) == 3 and not server.rejected


def test_skips_the_rest_after_a_failure(way, desk):
    server, agent, events = way([use("left_click", coordinate=[9999, 5]), use("left_click", coordinate=[10, 10])], [say("다시 볼게요.")])
    agent.submit("눌러")
    events.wait("done")
    assert desk.clicks() == []
    bad, skipped = told(server.requests[1])
    assert "Error" in bad and skipped == SKIPPED and pictures(server.requests[1]) == 2 and not server.rejected


def test_new_words_cut_in(way, desk):
    server, agent, events = way([use("left_click", coordinate=way.at(100, 100)), *[use("wait", duration=5)] * 2], [say("네, 멈췄어요.")],
                                per_block=0.1)
    agent.submit("기다려")
    events.wait("action")
    time.sleep(0.4)
    agent.submit("그만하고 대답해")
    events.wait("done")
    last = server.requests[-1]
    assert "그만하고 대답해" in json.dumps(history(last), ensure_ascii=False)
    assert any(CUT_OFF in line or "Interrupted" in line for line in told(last)) and not server.rejected


def test_goes_on_after_the_task(way):
    server, agent, events = way([say("하나")], [say("둘")])
    agent.submit("첫째")
    events.wait("done")
    until(lambda: agent.state == "idle")
    agent.submit("둘째")
    events.wait("done", 2)
    text = json.dumps(history(server.requests[1]), ensure_ascii=False)
    assert "첫째" in text and "하나" in text and "둘째" in text and not server.rejected


def test_long_talk_is_summed_up(way, monkeypatch):
    monkeypatch.setattr(wires, "FULL", 500)
    server, agent, events = way([use("key", text="a")], [say("요점: a를 눌렀다")], [say("끝")])
    monkeypatch.setattr(wires.Wire, "rollover", property(lambda self: 500, lambda self, value: None), raising=False)
    agent.submit("눌러")
    events.wait("done")
    ask, fresh = (json.dumps(history(body), ensure_ascii=False) for body in server.requests[1:])
    assert prompt.HANDOFF[:40] in ask and "요점: a를 눌렀다" in fresh and "눌러" in fresh
    assert not told(server.requests[2]) and not server.rejected


def test_trouble_is_told_and_the_talk_survives(way):
    server, agent, events = way([use("key", text="a")], [say("끝")])
    server.fail_with = [(503, {"error": {"message": "busy"}})]  # 한 번은 조용히 다시 한다
    agent.submit("눌러")
    events.wait("done")
    assert not events.of("error")
    until(lambda: agent.state == "idle")
    server.fail_with = [(404, {"error": {"message": "model not found"}})]
    server.brain = script([say("다시 됩니다.")])
    agent.submit("또 해")
    assert "모델이 없습니다" in events.wait("error")["text"]
    until(lambda: agent.state == "idle")
    agent.submit("이제 해")
    events.wait("done", 2)
    text = json.dumps(history(server.requests[-1]), ensure_ascii=False)
    assert "또 해" in text and "이제 해" in text and not server.rejected


def test_small_questions_go_to_the_same_company(way, desk):
    situations = [{"name": "red", "when": "a red box", "say": "빨강"}]
    server, agent, events = way([use("follow", situations=situations, seconds=1.5)], [say("끝")])
    agent.screen.crop = lambda region, frame=None: np.zeros((144, 256, 3), np.uint8)
    plan = server.brain
    server.brain = lambda body: plan(body) if body.get("tools") else [say("A")]
    agent.submit("빨간 상자가 나오면 알려 줘")
    assert events.wait("say")["text"] == "빨강"
    events.wait("done", timeout=10)
    asked = [body for body in server.requests if not body.get("tools")]
    small = {"chatgpt": "gpt-6-luna", "gemini": "gemini-helium", "ollama": "gemma4:12b", "server": "qwen4"}[way.name]
    assert asked and {body["model"] for body in asked} == {small} and not server.rejected


# ---------------------------------------------------------------- 방식마다 다른 것


def test_cost_follows_the_price_list(start):
    server = FakeModel(script([say("끝")]))
    agent, events = start(server, tier="terra")
    agent.submit("해")
    events.wait("done")
    assert events.of("cost")[0]["spent"] == pytest.approx((100 * 1 + 300 * 1.25 + 600 * 0.05 + 50 * 5) / 1e6)
    body = server.requests[0]
    assert server.headers[0]["Authorization"] == "Bearer test-key" and body["reasoning"] == {"effort": "low"}
    assert '"detail": "original"' in json.dumps(body["input"])


def test_ollama_gets_room_and_few_pictures(start):
    server = FakeModel(script(*[[use("key", text="a")]] * 4, [say("끝")]))
    agent, events = start(server, tier="open:gemma4:12b", account="plan")
    agent.submit("네 번 눌러")
    events.wait("done")
    body = server.requests[-1]
    assert body["options"]["num_ctx"] == wires.ROOM and body["think"] is False
    assert pictures(body) == wires.PICTURES and events.of("cost")[0]["spent"] is None
    assert "options" not in wires.Ollama(config.find("open:kimi-k3.1-pro:cloud"), "http://x", None).body("", [], [], "")


def test_broken_arguments_are_told_to_the_model(start, desk):
    server = FakeModel(script([{"type": "tool_use", "name": "key", "input": {}, "raw": '{"text": "a'}], [say("다시 할게요.")]))
    agent, events = start(server, tier="terra")
    agent.submit("눌러")
    events.wait("done")
    assert "not a valid JSON" in told(server.requests[1])[0] and desk.log == []


def test_without_a_key_the_user_is_asked_for_one(start, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY")
    server = FakeModel(script([say("끝")]))
    agent, events = start(server, tier="terra")
    agent.submit("해")
    assert "API 키가 없습니다" in events.wait("error")["text"] and events.wait("signin")["provider"] == "chatgpt"
    vault.set_key("chatgpt", " my-key ")
    until(lambda: agent.state == "idle")
    agent.submit("이제 해")
    events.wait("done")
    assert server.headers[0]["Authorization"] == "Bearer my-key"
    assert b"my-key" not in (config.HOME / "keys.bin").read_bytes()  # 파일에는 잠긴 채로만 있다


def test_changing_the_company_carries_the_gist_over(start, monkeypatch):
    server = FakeModel(script([say("첫 일을 마쳤습니다.")], [say("이어서 했습니다.")]))
    agent, events = start(server, tier="terra")
    agent.submit("첫 일")
    events.wait("done")
    until(lambda: agent.state == "idle")
    agent.set_model("helium", "api")
    agent.submit("그다음 일")
    events.wait("done", 2)
    assert server.requests[1]["model"] == "gemini-helium" and server.requests[1]["reasoning_effort"] == "low"
    text = json.dumps(server.requests[1], ensure_ascii=False)
    assert "첫 일을 마쳤습니다." in text and "scale from 0 to 1000" in text and "in screenshot pixels" not in text


def test_places_are_turned_into_pixels_everywhere():
    grid = wires.Grid(1000, (1280, 720))
    assert grid.pixels("left_click", {"coordinate": [500, 1000], "text": "ctrl"}) == {"coordinate": [640, 719], "text": "ctrl"}
    drawn = grid.pixels("draw", {"strokes": [[0, 0, 1000, 500], [500, 500, 250, 250, 0, 0]], "color": "red"})
    assert drawn["strokes"] == [[0, 0, 1279, 360], [640, 360, 320, 180, 0, 0]]
    deep = grid.pixels("watch", {"region": [0, 0, 500, 500], "then": {"action": "left_click", "coordinate": [100, 100]}})
    assert deep["region"] == [0, 0, 640, 360] and deep["then"]["coordinate"] == [128, 72]
    slide = {"page": [33.867, 19.05], "items": [{"kind": "text", "box": [1, 2, 3, 4]}]}
    assert grid.pixels("place", slide) == slide  # 슬라이드의 센티미터는 건드리지 않는다
    with pytest.raises(ValueError, match="between 0 and 1000"):
        grid.pixels("left_click", {"coordinate": [1200, 5]})
    assert grid.words("The slider is at [640, 360] now") == "The slider is at [500, 500] now"


def test_small_pictures_are_answered_on_the_scale_too():
    question = "Goal: x\nThe picture is 512 x 288 pixels. Possible answers:\nx y: click there, in pixels of this picture. Up to 5"
    asked = wires._on_scale(question, 1000)
    assert "scale from 0 to 1000" in asked and "pixels" not in asked
    assert wires._in_pixels(question, "500 500; 1000 0", 1000) == "256 144; 511 0"
    assert wires._in_pixels(question, "100 100 200 200 고양이 3", 1000) == "51 29 102 57 고양이 3"
    assert wires._in_pixels(question, "N", 1000) == "N" and wires._in_pixels("Which one?", "3 4", 1000) == "3 4"


def test_model_names():
    assert config.find("terra").model == "gpt-6.1-terra" and config.find("chatgpt:gpt-6.1-terra").name == "terra"
    local = config.find("open:gemma4:12b")
    assert (local.provider, local.model, local.grid) == ("open", "gemma4:12b", 1000) and config.helper(local, 0) is local
    assert config.helper(config.find("astra"), 0).name == "luna" and config.helper(config.find("opus"), 1).name == "sonnet"
    with pytest.raises(ValueError):
        config.find("없는-모델")


def test_choices_are_remembered_but_not_a_broken_file():
    config.save(config.Settings(tier="helium", account="api", instructions="존댓말로"))
    assert config.load()["tier"] == "helium" and config.load()["instructions"] == "존댓말로"
    config.SAVED.write_text('{"tier": "helium", "account": "plan"}', encoding="utf-8")  # Gemini에는 구독이 없다
    assert "tier" not in config.load()
    config.SAVED.write_text("{", encoding="utf-8")
    assert config.load() == {}
