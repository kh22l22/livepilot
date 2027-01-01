"""알약 모양 패널. 화면 밖에 띄워 시험하므로 쓰는 사람을 방해하지 않는다."""

from __future__ import annotations

import ctypes
import gc
import threading
import time
import tkinter as tk
from ctypes import wintypes as w

import numpy as np
import pytest

from conftest import StillScreen
from fake_claude import FakeClaude, say, script
from livepilot import api, chatgpt, config, dialogs, glass, scribes, ui, vault, voice, wires

LEFT = -9000


class FarScreen(StillScreen):
    left = LEFT

    def __init__(self, monitor=None):
        super().__init__()

    def start(self):
        return self

    def hide(self, apps):
        self.hidden = frozenset(apps)

    def close(self):
        pass


@pytest.fixture
def panel(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(config, "SAVED", tmp_path / "settings.json")
    monkeypatch.setattr(config, "HIDDEN", tmp_path / "hidden.json")
    monkeypatch.setattr(ui, "Screen", FarScreen)
    monkeypatch.setattr(tk.Misc, "focus_force", lambda self: None)  # 사용자의 초점을 빼앗지 않는다
    monkeypatch.setattr(ui.win, "focus", lambda hwnd: False)
    monkeypatch.setattr(ui.win, "cursor", lambda: (0, 0))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.setattr(wires, "installed", lambda: ["gemma4:12b"])
    server = FakeClaude(script([say("끝")]))
    settings = config.Settings(account="api", base_url=server.url)
    try:
        panel = ui.Panel(settings)
    except tk.TclError:  # Windows에서 tkinter를 거푸 켜면 가끔 자기 파일을 읽지 못한다
        time.sleep(0.5)
        panel = ui.Panel(settings)
    yield panel
    panel.close()
    server.close()
    del panel
    gc.collect()  # 남은 tkinter 물건이 다음 시험의 다른 스레드에서 치워지지 않게 한다


def run(panel, seconds=0.25):
    end = time.perf_counter() + seconds
    while time.perf_counter() < end:
        panel.root.update()
        time.sleep(0.005)


def until(panel, check, limit=5):
    end = time.perf_counter() + limit
    while not check():
        assert time.perf_counter() < end, "기다리던 일이 일어나지 않았습니다"
        run(panel, 0.02)


def shown(panel) -> str:
    return panel.log.get("1.0", "end-1c")


def buttons(panel) -> dict:
    return {child["text"]: child for child in panel.ask_box.winfo_children()} if panel.ask_box.winfo_manager() else {}


def press(panel, text) -> None:
    buttons(panel)[text].event_generate("<ButtonRelease-1>")


def test_waits_as_a_small_pill_and_grows_for_work(panel):
    run(panel)
    assert panel.bar.width == panel._px(ui.IDLE) and not panel.card.shown
    middle = LEFT + 1280
    assert abs((panel.bar.rect[0] + panel.bar.rect[2]) / 2 - middle) <= 1 and panel.bar.y == panel._px(ui.EDGE)
    panel._post("state", state="running")
    until(panel, lambda: panel.bar.width == panel._px(ui.WIDE) and panel.bar.glow and panel.stop_button.winfo_ismapped())
    panel._post("action", name="left_click", input={"coordinate": [5, 6]}, failed=False, result="", ms=1.0)
    run(panel)
    assert panel.ghost["text"] == "클릭 (5, 6)"
    panel._post("state", state="idle")
    until(panel, lambda: panel.bar.width == panel._px(ui.IDLE) and not panel.bar.glow and panel.voice_button.winfo_ismapped())


def test_card_shows_the_reply_alone_and_leaves(panel, monkeypatch):
    monkeypatch.setattr(ui, "STAY", 0.3)
    panel._post("user", text="인사해 줘")
    panel._post("state", state="running")
    panel._post("text", text="인사")
    panel._post("text", text="했습니다.")
    panel._post("action", name="type", input={"text": "안녕"}, failed=False, result="", ms=1.0)
    panel._post("done", text="인사했습니다.")
    panel._post("state", state="idle")
    until(panel, lambda: panel.card.shown)
    assert shown(panel) == "인사했습니다."
    panel._hide_card()
    panel._post("notice", text="다른 이야기")
    until(panel, lambda: panel.card.shown)
    assert shown(panel) == "다른 이야기"
    panel._show_card(0.0)
    panel.until = 0
    until(panel, lambda: not panel.card.shown)
    panel.unfold_log(True)
    run(panel)
    assert "인사해 줘" in shown(panel) and "완료" in shown(panel) and "인사했습니다." in shown(panel) and panel.card.shown


def test_card_grows_with_the_words_but_not_forever(panel):
    panel._post("notice", text="한 줄")
    until(panel, lambda: panel.card.shown)
    run(panel)
    short = panel.card.height
    panel._post("notice", text="두 줄")
    run(panel)
    line = panel.card.height - short
    assert 10 < line < 40 * panel.scale
    panel._post("notice", text="긴 글\n" * 60)
    run(panel)
    assert panel.card.height <= panel._px(ui.BRIEF) + panel._px(20) + 10


def test_question_stays_until_it_is_answered(panel, monkeypatch):
    monkeypatch.setattr(panel.root, "bell", lambda: None)
    answers = []
    monkeypatch.setattr(panel.agent, "answer", answers.append)
    panel.fold()
    panel._post("state", state="asking")
    panel._post("ask", ask="confirm", question="지워도 될까요?", options=list(ui.CONFIRM))
    until(panel, lambda: panel.card.shown)
    panel.until = 0
    run(panel, 0.4)
    assert panel.card.shown and not panel.small and "지워도 될까요?" in shown(panel)
    press(panel, ui.CONFIRM[2])
    assert answers == [ui.CONFIRM[2]]
    panel._post("asked")
    run(panel)
    assert not buttons(panel)


def test_murmurs_leave_the_reply_on_the_card(panel):
    panel._post("user", text="그려 줘")
    panel._post("state", state="running")
    panel._post("text", text="다 그렸습니다.")
    panel._post("user", text="어제 그 식당 맛있었어", gentle=True)
    panel._post("text", text="맛있었겠네요.")
    until(panel, lambda: "맛있었겠네요" in shown(panel))
    assert "다 그렸습니다." in shown(panel) and "식당" not in shown(panel) and panel.ordered == "그려 줘"
    panel.unfold_log(True)
    assert "식당" in shown(panel)


def test_a_question_can_be_answered_in_words(panel, monkeypatch):
    monkeypatch.setattr(panel.root, "bell", lambda: None)
    answers, orders = [], []
    monkeypatch.setattr(panel.agent, "answer", answers.append)
    monkeypatch.setattr(panel.agent, "submit", lambda text, more=False, gentle=False: orders.append((text, gentle)))
    panel._post("state", state="asking")
    panel._post("ask", ask="confirm", question="지워도 될까요?", options=list(ui.CONFIRM))
    panel._post("heard", text="어우용", stop=False)  # 알아듣지 못한 말이 허락이 되면 안 된다
    panel._post("heard", text="허용.", stop=False)  # 영상에서 난 소리일 수도 있다
    until(panel, lambda: "말로는" in shown(panel))
    assert not answers and orders == [("어우용", True)] and "지워도 될까요?" in shown(panel) and buttons(panel)
    panel.send("허용")
    panel._post("heard", text="거부해 줘.", stop=False)
    until(panel, lambda: len(answers) == 2)
    assert answers == ["허용", "거부"]


@pytest.mark.parametrize("text, option", [
    ("허용", "허용"), ("허용해 줘.", "허용"), ("이번 작업 동안 계속 허용", "이번 작업 동안 계속 허용"), ("거부", "거부"), ("안 돼", "거부"),
    ("허용하지 마", ""), ("허용 안 해", ""), ("응", ""), ("왜 허용해야 해?", ""),
])
def test_only_plain_words_count_as_an_answer(text, option):
    assert ui.meant(text, list(ui.CONFIRM)) == option


def test_typing_goes_on_when_a_window_opens(panel, monkeypatch):
    """글을 치는 중에 에이전트가 연 창이 앞으로 나와도, 치던 글이 그 창으로 들어가지 않는다."""
    ours, front, focused, held = panel.bar.hwnd, [0], [], []
    front[0] = ours

    def focus(hwnd):
        focused.append(hwnd)
        front[0] = hwnd
        return True

    monkeypatch.setattr(ui.win, "foreground", lambda: front[0])
    monkeypatch.setattr(ui.win, "window_pid", lambda hwnd: ui.win.OWN_PID if hwnd == ours else 77)
    monkeypatch.setattr(ui.win, "focus", focus)
    monkeypatch.setattr(ui.win, "is_down", lambda vk: vk in held)
    press_key = lambda name="a": panel._note_key(type("Key", (), {"keysym": name}))  # noqa: E731
    panel._post("state", state="running")
    run(panel, 0.1)
    press_key()
    front[0] = 500
    until(panel, lambda: focused)
    assert focused == [ours] and panel.agent.body.window == panel.last_window == 500

    for leave in (lambda: press_key("Alt_L"), lambda: held.append(ui.win.VK_LBUTTON)):  # 사용자가 스스로 옮겨 갔다
        press_key()
        leave()
        run(panel, 0.05)
        front[0] = 600
        run(panel, 0.1)
        assert focused == [ours] and front[0] == 600
        front[0] = ours
        held.clear()
        run(panel, 0.05)


def test_an_order_that_could_not_start_comes_back_to_the_entry(panel):
    panel._post("user", text="메모장 열어 줘")
    panel._post("state", state="running")
    panel._post("signin", provider="claude")
    until(panel, lambda: panel.entry.get())
    assert panel.entry.get() == "메모장 열어 줘"
    panel.entry.delete(0, "end")
    panel._post("action", name="left_click", input={"coordinate": [5, 6]}, failed=False, result="", ms=1.0)
    panel._post("signin", provider="claude")
    run(panel)
    assert not panel.entry.get()  # 이미 시작한 일은 되돌려 놓지 않는다


def test_an_odd_value_from_the_model_does_not_freeze_the_panel(panel, monkeypatch):
    monkeypatch.setattr(panel.root, "bell", lambda: None)
    for name, args in (("key", {"text": "a", "repeat": None}), ("key", {"text": "a", "repeat": "2"}), ("narrate", {"seconds": "3"})):
        panel._post("action", name=name, input=args, failed=True, result="", ms=1.0)
    panel._post("annotate", marks=[{"shape": "box", "at": (LEFT + 5, 5), "to": (LEFT + 50, 50), "text": "여기", "color": color}
                                   for color in ("red", "없는 색")], seconds=1)
    panel._post("annotate", marks=[{"shape": "box"}], seconds=1)
    panel._post("ask", ask="confirm", question="계속할까요?", options=["계속", "그만"])
    until(panel, lambda: list(buttons(panel)) == ["계속", "그만"])


def test_two_clicks_open_only_one_microphone(panel, monkeypatch):
    opened, ready = [], threading.Event()

    class Mic:
        share = None

        def __init__(self, *_args, **_how):
            opened.append(self)
            self.closed = False

        def start(self):
            ready.wait()
            return self

        def close(self):
            self.closed = True

    monkeypatch.setattr(scribes, "missing", lambda settings: "")
    monkeypatch.setattr(scribes, "pick", lambda settings, tell: None)
    monkeypatch.setattr(voice, "Voice", Mic)
    panel._toggle_voice()
    panel._toggle_voice()
    assert panel.ghost["text"] == ui.GETTING_READY
    ready.set()
    until(panel, lambda: panel.voice)
    run(panel, 0.1)
    assert len(opened) == 1
    panel._post("silent", voice=opened[0], text="마이크가 빠졌습니다")
    until(panel, lambda: panel.voice is None)
    assert opened[0].closed and panel.voice_button.hint == "말로 시키기" and "마이크가 빠졌습니다" in shown(panel)


def test_voice_gets_ready_as_the_panel_opens_without_the_microphone(panel, monkeypatch):
    ready = []
    monkeypatch.setattr(voice, "_picked", "")
    monkeypatch.setattr(scribes, "prepare", lambda settings: ready.append(settings.scribe))
    monkeypatch.setattr(panel.root, "mainloop", lambda: None)
    panel.run()
    until(panel, lambda: ready == ["whisper"])
    assert not panel.voice and not panel.opening
    panel.choose_scribe("whisper:medium")
    until(panel, lambda: ready == ["whisper", "whisper:medium"])


def test_settings_do_not_take_a_question_away(panel, monkeypatch):
    monkeypatch.setattr(panel.root, "bell", lambda: None)
    panel._post("ask", ask="confirm", question="지워도 될까요?", options=list(ui.CONFIRM))
    until(panel, lambda: buttons(panel))
    panel._open_hearing()
    assert list(buttons(panel)) == list(ui.CONFIRM)
    first = panel.dialog
    first.fields["server", "key"][0].insert(0, "적던 것")
    panel._open_hearing()
    assert panel.dialog is first and first.fields["server", "key"][0].get() == "적던 것"


def test_a_tall_window_fits_on_a_small_screen(panel):
    panel.screen.height = panel._px(600)
    panel._open_hearing()
    run(panel, 0.1)
    dialog = panel.dialog
    assert dialog.window.winfo_height() < panel._px(600 - 40) and dialog.slide.winfo_ismapped()
    entry = dialog.fields["server", "key"][0]
    bottom = dialog.window.winfo_rooty() + dialog.window.winfo_height()
    assert entry.winfo_rooty() > bottom
    dialog._reveal(entry)
    run(panel, 0.1)
    assert dialog.window.winfo_rooty() < entry.winfo_rooty() < bottom
    panel.screen.height = 9000
    panel._open_connections()
    run(panel, 0.1)
    assert not panel.dialog.slide.winfo_ismapped()


def test_steps_aside_and_comes_back(panel):
    run(panel)
    x0, y0, x1, y1 = panel.bar.rect
    panel._post("state", state="running")
    run(panel)
    mover = threading.Thread(target=panel.dodge, args=((x0 + x1) // 2 + 5, (y0 + y1) // 2))
    mover.start()
    until(panel, lambda: not mover.is_alive())
    assert panel.slot == "left" and panel.bar.x == LEFT + panel._px(ui.EDGE)
    began = time.perf_counter()
    panel.dodge(LEFT + 1280, 700)  # 가리지 않는 곳이면 기다리지 않는다
    assert time.perf_counter() - began < 0.01
    panel._post("state", state="idle")
    run(panel)
    assert panel.slot == "center"
    panel.move("right")
    run(panel)
    assert panel.bar.rect[2] == LEFT + 2560 - panel._px(ui.EDGE) and panel.home == "right"


def test_folds_into_a_button_and_still_tells_the_result(panel):
    panel._post("state", state="running")
    run(panel)
    panel.fold()
    until(panel, lambda: panel.bar.width == panel.bar.height and panel.face.winfo_ismapped())
    assert not panel.entry.winfo_ismapped()
    panel._post("text", text="하는 중")
    run(panel)
    assert not panel.card.shown
    panel._post("done", text="다 했습니다.")
    until(panel, lambda: panel.card.shown)
    panel._post("summon")
    run(panel)
    assert not panel.small and panel.entry.winfo_ismapped()


def test_the_folded_button_is_the_logo_without_a_seam(panel):
    """둘레는 유리판에, 가운데는 앞 창에 그린다. 두 그림이 한 픽셀도 어긋나지 않아야 로고 하나로 보인다."""
    panel.fold()
    until(panel, lambda: panel.face.winfo_ismapped())
    bar, rim = panel.bar, glass.RIM
    assert (panel.face.winfo_x(), panel.face.winfo_y()) == (0, 0)
    assert panel.face.winfo_width() == panel.root.winfo_width() == bar.width - 2 * rim
    pad, middle = bar.px(glass.PAD), bar.height // 2
    sheet = bar._picture()[pad:-pad, pad:-pad, :3].astype(int)
    for x in (rim, bar.width - rim - 1):
        assert abs(np.array(panel._picture.get(x - rim, middle - rim))[::-1] - sheet[middle, x]).max() <= 2
    assert sheet[middle // 2, middle // 4][0] > 200 > 120 > sheet[-middle // 4, middle][0]  # 위는 밝은 파랑, 아래는 남색
    panel._post("state", state="running")
    run(panel)
    assert panel.face.winfo_ismapped() and bar.glow
    panel.unfold()
    until(panel, lambda: bar.width == panel._px(ui.WIDE))
    assert not panel.face.winfo_ismapped() and bar._look(bar.width)[1] is None


def test_choosing_a_model_is_remembered(panel):
    panel.choose("open:gemma4:12b", "plan")
    until(panel, lambda: panel.agent.tier.name == "open:gemma4:12b" and panel.agent.account == "plan")
    assert config.load()["tier"] == "open:gemma4:12b"
    run(panel)
    assert "요금" not in shown(panel)
    panel.choose("helium", "api")
    until(panel, lambda: buttons(panel))  # 키가 없으면 바로 알린다
    assert "Gemini" in panel.ask_box.winfo_children()[0]["text"] and "연결 설정" in buttons(panel)


def test_a_first_start_without_a_key_asks_for_one(panel, monkeypatch):
    monkeypatch.setattr(api, "known", lambda base_url=None: False)
    panel.check_account()
    until(panel, lambda: buttons(panel))
    assert "Claude" in panel.ask_box.winfo_children()[0]["text"] and "연결 설정" in buttons(panel) and "로그인" not in buttons(panel)


def test_every_choice_is_on_the_menu(panel):
    panel.settings.models, panel.local = ["qwen4"], ["gemma4:12b"]
    menu = panel._models_menu()
    told = {item.label: [each.label for each in item.menu] for item in menu}
    assert [each.label for each in menu[0].menu if each.on] == ["Opus 5.6"] and menu[0].note == "Opus 5.6"
    assert told["Claude"] == ["API", "Haiku 5.5", "Sonnet 5.6", "Opus 5.6", "Opus 5.5 빠름"]
    assert told["ChatGPT"][0] == "구독" and "GPT-6.1 Terra" in told["ChatGPT"] and "구독" not in told["Gemini"]
    assert told["공개 모델"] == ["Ollama", "gemma4:12b", "주소와 키", "qwen4"]


def move(panel, level: int, label: str, kind: str = "<Motion>") -> None:
    """메뉴에서 이 글이 적힌 줄에 마우스를 올리거나 누른다."""
    at = panel.menu.levels[level]
    number = next(n for n, item in enumerate(at.menu) if item.label == label)
    at.canvas.event_generate(kind, x=30, y=(at.tops[number] + at.tops[number + 1]) // 2 - round(at.canvas.canvasy(0)))


def test_the_menu_spreads_under_the_mouse_and_runs_what_is_picked(panel):
    panel._show_more()
    run(panel, 0.1)
    first = panel.menu.levels[0].glass
    assert first.shown and first.rect[1] >= panel.bar.rect[3] and first.rect in panel.rects
    move(panel, 0, "모델")
    until(panel, lambda: len(panel.menu.levels) == 2)
    assert panel.menu.levels[1].glass.rect[0] >= first.rect[2]  # 옆에 나란히 편다
    move(panel, 0, "음성 인식")  # 옆 메뉴로 비스듬히 가는 길에 스친 줄
    move(panel, 1, "Claude")
    run(panel, 0.1)
    assert panel.menu.levels[0].lit == 0 and panel.menu.levels[1].menu[0].label == "Claude"
    until(panel, lambda: len(panel.menu.levels) == 3)
    move(panel, 0, "내 지침…")
    until(panel, lambda: len(panel.menu.levels) == 1)
    move(panel, 0, "움직이는 속도", "<ButtonRelease-1>")
    run(panel, 0.05)
    move(panel, 1, "느긋하게", "<ButtonRelease-1>")
    assert not panel.menu.levels and panel.settings.glide == config.SPEEDS["느긋하게"]


def test_the_menu_can_be_used_with_the_keyboard(panel):
    panel._show_more()
    popup = panel.menu
    popup.levels[0].step(-1)
    assert popup.levels[0].menu[popup.levels[0].lit].label == "LivePilot 끄기"  # 위로 가면 맨 아래부터
    popup.levels[0].step(1)
    popup._enter(False)
    popup._enter(False)
    assert len(popup.levels) == 3 and popup.levels[2].menu[popup.levels[2].lit].label == "Haiku 5.5"  # 묶음 이름은 건너뛴다
    popup._enter(True)
    assert not popup.levels and (panel.settings.account, panel.agent.tier.label) == ("api", "Haiku 5.5")


def test_a_press_outside_closes_the_menu(panel, monkeypatch):
    held, spot = {ui.win.VK_LBUTTON}, [LEFT, 1000]
    monkeypatch.setattr(ui.win, "is_down", lambda vk: vk in held)
    monkeypatch.setattr(ui.win, "cursor", lambda: tuple(spot))
    panel._show_more()
    run(panel, 0.1)
    assert panel.menu.levels  # 메뉴를 연 단추를 아직 누르고 있다
    held.clear()
    run(panel, 0.1)
    x0, y0, *_ = panel.menu.rects[0]
    held.add(ui.win.VK_LBUTTON)
    spot[:] = x0 + 5, y0 + 5
    run(panel, 0.1)
    assert panel.menu.levels
    spot[:] = LEFT, 1000
    until(panel, lambda: not panel.menu.levels)
    panel._show_more()  # 메뉴 단추를 다시 눌러 닫은 것이면 도로 열지 않는다
    assert not panel.menu.levels


def test_a_long_menu_rolls_on_a_small_screen(panel):
    panel.menu.area = LEFT, 0, 1366, 600
    panel.menu.open(panel._scribes_menu(), LEFT + 1300, 500)
    level = panel.menu.levels[0]
    x0, y0, x1, y1 = level.glass.rect
    assert LEFT <= x0 and x1 <= LEFT + 1366 and 0 <= y0 and y1 <= 600 and level.tops[-1] > level.height
    run(panel, 0.05)
    level.step(-1)
    assert level.menu[level.lit].label == "음성 인식 설정…" and level.canvas.canvasy(0) > 0
    level.step(1)
    assert level.canvas.canvasy(0) < level.tops[2]


def test_chatgpt_sign_in_from_the_panel(panel, monkeypatch):
    signed = []
    monkeypatch.setattr(chatgpt, "signed_in", lambda: "a@example.com" if signed else "")
    monkeypatch.setattr(chatgpt, "sign_in", lambda client, given_up: signed.append(client) or "a@example.com")
    panel.choose("terra", "plan")
    until(panel, lambda: "Continue with ChatGPT" in buttons(panel))
    press(panel, "Continue with ChatGPT")
    until(panel, lambda: signed and "확인" in buttons(panel))
    assert "ChatGPT 구독으로 사용합니다" in panel.ask_box.winfo_children()[0]["text"] and vault.get("told")
    press(panel, "확인")
    run(panel)
    assert "ChatGPT 구독 사용 중" in panel.footer["text"] and panel.usage.winfo_manager()
    panel._post("signed", name="a@example.com")
    run(panel)
    assert not buttons(panel)  # 두 번째부터는 다시 알리지 않는다
    panel._post("limit", url="https://chatgpt.com/settings/usage")
    run(panel)
    assert "사용량 관리" in buttons(panel)


def test_a_failed_sign_in_says_why(panel, monkeypatch):
    def refuse(client, given_up):
        raise chatgpt.SignInError("허락하지 않으셨습니다.")

    monkeypatch.setattr(chatgpt, "sign_in", refuse)
    panel.sign_in()
    until(panel, lambda: "허락하지 않으셨습니다." in shown(panel))


def test_keys_are_kept_locked_and_put_to_use(panel, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setattr(chatgpt, "signed_in", lambda: "")
    panel._open_connections()
    dialog = panel.dialog
    until(panel, lambda: "gemma4:12b" in dialog.ollama["text"] and "로그인 안 됨" in dialog.plans["chatgpt"][0]["text"])
    assert "claude" not in dialog.plans
    entry, state = dialog.keys["gemini"]
    assert entry["show"] == "•" and not state["text"]
    entry.insert(0, "secret-key")
    dialog._keep_key("gemini")
    assert vault.key("gemini") == "secret-key" and "저장됨" in state["text"] and entry.get() == ""
    assert "secret-key" not in config.SAVED.read_text(encoding="utf-8")
    until(panel, lambda: panel.agent.tier.name == "helium" and panel.agent.account == "api")
    dialog._keep_key("gemini")  # 빈칸으로 저장하면 지운다
    assert vault.key("gemini") == ""


def test_an_open_model_server_is_set_up(panel, monkeypatch):
    monkeypatch.setattr(wires, "served", lambda address: ["qwen4", "llama"])
    monkeypatch.setattr(chatgpt, "signed_in", lambda: "")
    panel._open_connections()
    dialog = panel.dialog
    dialog.address.insert(0, "http://127.0.0.1:1234/v1")
    dialog._fetch()
    until(panel, lambda: dialog.models.get() == "qwen4, llama")
    dialog.keys["open"][0].insert(0, "test-server-key")
    dialog._keep_server()
    until(panel, lambda: panel.agent.tier.name == "open:qwen4")
    assert vault.key("open") == "test-server-key"  # 함께 적은 키도 저장한다
    kept = config.load()
    assert kept["address"] == "http://127.0.0.1:1234/v1" and kept["models"] == ["qwen4", "llama"] and kept["account"] == "api"


def test_wishes_reach_the_model(panel):
    panel._open_wishes()
    assert isinstance(panel.dialog, dialogs.Wishes)
    panel.dialog.text.insert("1.0", "늘 존댓말로 답해 줘")
    panel.dialog._keep()
    assert "늘 존댓말로 답해 줘" in panel.agent.system() and config.load()["instructions"] == "늘 존댓말로 답해 줘"


@pytest.fixture
def no_scribe_keys(monkeypatch):
    for each in (*config.PROVIDERS.values(), *config.SCRIBES.values()):
        for name in filter(None, (each.key, getattr(each, "id", ""))):
            monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(voice, "_picked", "")
    monkeypatch.setattr(voice, "missing", lambda microphone=True, model=True: "")


class Mic:
    """진짜 마이크 대신, 무엇으로 받아쓰게 했는지만 적어 둔다."""

    opened: list = []

    def __init__(self, post, write=None, echo=None):
        self.write, self.closed = write, False
        self.share = None

    def start(self):
        Mic.opened.append(self)
        return self

    def close(self):
        self.closed = True


def test_the_language_changes_at_once_and_is_kept(panel):
    move_to = next(item for item in more(panel) if "Language" in item.label)
    assert [item.label for item in move_to.menu if item.on] == ["Windows와 같게"]
    next(item for item in move_to.menu if item.label == "English").command()
    run(panel)
    assert panel.ghost["text"] == "Control the computer" and panel.stop_button.hint == "Stop (Esc twice)"
    assert "Quit LivePilot" in [item.label for item in more(panel)] and config.load()["language"] == "en"
    panel._post("ask", ask="confirm", question="?", options=list(ui.CONFIRM))
    run(panel)
    assert list(buttons(panel)) == ["Allow", "Allow for the rest of this task", "Deny"]
    answers = []
    panel.agent.answer = answers.append
    press(panel, "Allow")
    assert answers == ["허용"]  # 안에서 주고받는 답은 언어가 달라도 같다


def more(panel) -> list:
    """메뉴 단추를 눌렀을 때 나올 것."""
    shown = []
    panel.menu.open = lambda menu, *_at, **_how: shown.extend(menu)
    panel._shut = float("-inf")
    panel._show_more()
    return shown


def scribe_menu(panel) -> dict:
    return {item.label: item for item in panel._scribes_menu() if item.label}


def using(panel) -> list[str]:
    return [label for label, item in scribe_menu(panel).items() if item.on]


def test_every_scribe_is_on_the_menu(panel, no_scribe_keys):
    vault.set_key("groq", "a-key")
    told = scribe_menu(panel)
    names = list(told)
    assert names[0].startswith("이 PC에서") and names[1] == "Whisper (알아서 고르기)" and names[-1] == "음성 인식 설정…"
    assert "Groq Whisper large-v3" in names and told["Deepgram Nova-3"].note == "키 넣기…" and told["내 서버"].note == "주소 넣기…"
    assert names.index("Whisper medium") < names.index("다른 곳에서 (소리가 그곳으로 나감)") < names.index("Groq Whisper large-v3")
    assert using(panel) == ["Whisper (알아서 고르기)"] and not told["Groq Whisper large-v3"].note
    told["Groq Whisper large-v3"].command()
    assert config.load()["scribe"] == "groq:whisper-large-v3" and "Groq로 나갑니다" in shown(panel)
    told["Deepgram Nova-3"].command()  # 키가 없으면 고르지 않고 넣는 곳을 연다
    assert isinstance(panel.dialog, dialogs.Hearing) and panel.settings.scribe == "groq:whisper-large-v3"
    assert using(panel) == ["Groq Whisper large-v3"]
    assert names.index("Cohere Transcribe 2 Nano") < names.index("다른 곳에서 (소리가 그곳으로 나감)")
    told["Cohere Transcribe 2 Nano"].command()
    assert config.load()["scribe"] == "nano" and using(panel) == ["Cohere Transcribe 2 Nano"]
    assert "이 PC Cohere Transcribe 2 Nano. 소리는 이 PC에서만" in shown(panel)
    told["TinyASR"].command()
    assert config.load()["scribe"] == "tiny" and using(panel) == ["TinyASR"]


def test_a_scribe_is_used_once_all_it_needs_is_written(panel, no_scribe_keys):
    panel._open_hearing()
    fields = panel.dialog.fields

    def write(scribe, part, text):
        entry, state = fields[scribe, part]
        entry.delete(0, "end")
        entry.insert(0, text)
        panel.dialog._keep(config.SCRIBES[scribe], part)
        return entry, state

    entry, state = write("clova", "id", "my-id")
    assert panel.settings.scribe == "whisper" and "저장됨" in state["text"] and entry.get() == "" and entry["show"] == "•"
    write("clova", "key", "my-secret")
    assert panel.settings.scribe == "clova" and vault.key("clova", "id") == "my-id"
    write("server", "site", " http://127.0.0.1:8000/v1 ")
    entry, state = write("server", "model", "large-v3")
    assert panel.settings.scribe == "server" and entry.get() == "large-v3" and "저장됨" in state["text"]
    kept = config.load()
    assert kept["scribe_sites"] == {"server": "http://127.0.0.1:8000/v1"} and kept["scribe_model"] == "large-v3"
    assert "내 서버 large-v3" in scribe_menu(panel) and "secret" not in config.SAVED.read_text(encoding="utf-8")
    write("openai", "key", "shared")
    assert vault.key("chatgpt") == "shared" and panel.agent.tier.provider == "claude"  # 모델은 바꾸지 않는다
    write("clova", "id", "")  # 빈칸으로 저장하면 지운다
    assert vault.key("clova", "id") == "" and panel.settings.scribe == "openai"


def test_changing_the_scribe_while_listening_opens_the_ear_again(panel, no_scribe_keys, monkeypatch):
    monkeypatch.setattr(voice, "Voice", Mic)
    monkeypatch.setattr(scribes, "_speech_finder", lambda: lambda sound: True)
    Mic.opened = []
    vault.set_key("groq", "a-key")
    panel._toggle_voice()
    until(panel, lambda: panel.voice)
    assert panel.voice.write is None and "듣고 있습니다(이 PC Whisper" in shown(panel)
    panel.choose_scribe("groq")
    until(panel, lambda: panel.voice and panel.voice.write)
    assert Mic.opened[0].closed and panel.voice.write.scribe.name == "groq"
    panel._toggle_voice()
    assert panel.voice is None
    panel._toggle_voice()  # 준비하는 사이에 다시 고르면 나중에 고른 것으로 듣는다
    panel.choose_scribe("whisper:medium")
    until(panel, lambda: panel.voice and panel.voice.write is None)
    assert voice._picked == "medium" and Mic.opened[-1] is panel.voice and all(mic.closed for mic in Mic.opened[:-1])


def test_a_lost_key_is_told_before_listening(panel, no_scribe_keys, monkeypatch):
    monkeypatch.setattr(voice, "Voice", Mic)
    Mic.opened = []
    panel.settings.scribe = "deepgram"
    panel._toggle_voice()
    run(panel)
    assert not Mic.opened and "키가 없습니다" in shown(panel)


# ---------------------------------------------------------------- 떨리지 않는 크기 바꾸기

def test_keeps_its_width_while_listening(panel):
    """말할 때마다 커졌다 작아지면 어지럽다."""
    class Mic:
        share = staticmethod(lambda *_: None)

        def close(self):
            pass

    panel._on_voice(Mic(), panel.settings.scribe)
    until(panel, lambda: panel.bar.width == panel._px(ui.WIDE))
    for state in ("running", "idle") * 2:
        panel._post("state", state=state)
        run(panel, 0.15)
        assert panel.bar.width == panel._px(ui.WIDE)
    panel._toggle_voice()
    until(panel, lambda: panel.bar.width == panel._px(ui.IDLE))


def test_both_windows_move_together(panel, monkeypatch):
    """그림을 다 그린 뒤에 두 창을 옮긴다. 옮기고 나서 그리면 그동안 어긋나 떨려 보인다."""
    order, slab, put, paint = [], glass.slab, glass.win.put, glass.win.paint
    monkeypatch.setattr(glass, "slab", lambda *args: (order.append("그리기"), slab(*args))[1])
    monkeypatch.setattr(glass.win, "put", lambda *args: (order.append("앞 창"), put(*args))[1])
    monkeypatch.setattr(glass.win, "paint", lambda hwnd, picture, x, y: (order.append(picture.shape), paint(hwnd, picture, x, y))[1])
    bar, pad = panel.bar, panel.bar.px(glass.PAD)
    x, y, start, height = bar.x, bar.y, bar.width, bar.height
    steps = [start + 40, start + 81, start + 120]
    for width in steps:
        bar.place(x, y, width, height, broad=steps[-1] if width != steps[-1] else 0)
    size = lambda width: (height + 2 * pad, width + 2 * pad, 4)  # noqa: E731
    assert order == ["그리기", *(each for width in steps for each in ("앞 창", size(width)))]


def test_a_sliding_picture_keeps_its_round_ends(panel):
    bar = panel.bar
    bar.place(bar.x, bar.y, bar.width + 60, bar.height, broad=bar.width + 200)
    made, pad = bar._picture(), bar.px(glass.PAD)
    exact = glass.slab(bar.width, bar.height, min(bar.px(bar.radius), bar.height / 2), pad, glass.FILL, bar.glow, bar.strength)
    assert made.shape == exact.shape
    assert abs(made[..., 3].astype(int) - exact[..., 3]).max() <= 1  # 모서리와 그림자의 모양은 똑같다


def test_the_x_folds_and_a_drag_from_it_only_moves(panel, monkeypatch):
    x0, y0, x1, y1 = panel.bar.rect
    monkeypatch.setattr(ui.win, "cursor", lambda: ((x0 + x1) // 2, (y0 + y1) // 2))  # 마우스를 올려야 X가 나온다
    until(panel, lambda: panel.hide_button.winfo_ismapped())
    x = panel.hide_button
    x.event_generate("<ButtonPress-1>", x=5, y=5)
    x.event_generate("<B1-Motion>", x=5 + panel._px(30), y=5, state=0x100)
    assert panel._dragged
    x.event_generate("<ButtonRelease-1>", x=5 + panel._px(30), y=5)
    assert not panel._dragged and not panel.small
    x.event_generate("<ButtonPress-1>", x=5, y=5)
    x.event_generate("<ButtonRelease-1>", x=5, y=5)
    assert panel.small
    until(panel, lambda: panel.bar.width == panel._px(ui.SMALL) and panel.face.winfo_ismapped())
    panel.face.event_generate("<ButtonPress-1>", x=5, y=5)
    panel.face.event_generate("<ButtonRelease-1>", x=5, y=5)
    assert not panel.small


def test_every_window_carries_the_program_icon(panel):
    import win32gui

    panel._open_connections()
    for window in panel.root, panel._connections().window:
        assert win32gui.SendMessage(int(window.wm_frame(), 16), 0x7F, 1, 0)  # WM_GETICON. 0이면 깃털 모양 기본 아이콘이 나온다


def test_background_is_really_drawn_and_stays_out_of_the_captured_screen(panel):
    """Windows가 그림을 거절하면 입력줄의 테두리와 그림자, 커서가 소리 없이 사라진다. 그래서 창이 실제로 놓인 자리를 본다."""
    def place(sheet):
        rect, affinity = w.RECT(), w.DWORD()
        ui.win.user32.GetWindowRect(sheet.hwnd, ctypes.byref(rect))
        ui.win.user32.GetWindowDisplayAffinity(w.HWND(sheet.hwnd), ctypes.byref(affinity))
        assert ui.win.user32.IsWindowVisible(sheet.hwnd) and affinity.value == 0x11
        return rect.left, rect.top, rect.right, rect.bottom

    run(panel)
    pad, bar = panel.bar.px(glass.PAD), panel.bar
    assert place(bar.sheet) == (bar.x - pad, bar.y - pad, bar.x + bar.width + pad, bar.y + bar.height + pad)
    panel.pointer.follow((LEFT + 300, 400))
    left, top, right, bottom = place(panel.pointer._sheet)
    assert left <= LEFT + 300 < right and top <= 400 < bottom


def test_background_comes_back_after_windows_refused_it_once(panel, monkeypatch):
    sheet, picture = panel.bar.sheet, panel.bar._picture()
    sheet.hide()
    with monkeypatch.context() as patch:
        patch.setattr(glass.win, "paint", lambda *args: False)
        sheet.paint(picture, LEFT, 100)
        assert not sheet.shown
    sheet.paint(picture, LEFT, 100)
    assert sheet.shown


def test_a_new_window_stays_out_of_sight_until_it_is_in_place(monkeypatch):
    """제자리로 가기 전의 빈 창이 화면 왼쪽 위에 스치면 안 된다."""
    import tkinter as tk

    from livepilot import glass

    root, states, real = tk.Tk(), [], glass.Sheet
    root.withdraw()
    front = tk.Toplevel(root)
    monkeypatch.setattr(glass, "Sheet", lambda *args: states.append(front.state()) or real(*args))
    try:
        made = glass.Glass(root, front, 10, 1.0)
        assert states == ["withdrawn"] and front.state() == "normal" and front.winfo_x() < -9000
        made.release()
    finally:
        root.destroy()


def test_menu_windows_are_used_again(panel):
    """메뉴를 열 때마다 창을 새로 만들면 느리다. 닫은 창은 화면 밖에 두었다가 다시 쓴다."""
    popup = panel.menu
    panel._prepare_menu()
    until(panel, lambda: len(popup._spare) == 2 and len(popup.pictures) >= 5)
    ready = set(popup._spare)
    for _ in range(2):
        panel._show_more()
        popup._spread(popup.levels[0], 0)
        used = popup.levels[:]
        assert set(used) == ready and all(level.glass.shown for level in used)
        assert used[0].menu[-1].label == "LivePilot 끄기" and used[1].menu[0].label == "Claude"
        popup.close()
        assert not popup.levels and not any(level.glass.shown for level in used)
        popup.hover(used[0], 0)  # 닫힌 뒤에 늦게 온 소식
        popup.pick(used[0], 0)
        assert not popup.levels
