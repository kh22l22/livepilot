"""메뉴와 안내를 다른 언어로 보이기."""

import ast
import os
import re
import string
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from livepilot import __main__ as cli
from livepilot import agent, body, chatgpt, config, dialogs, guard, ui, words
from livepilot.english import ENGLISH

HOME = Path(__file__).parent.parent
KOREAN = re.compile("[가-힣]")
# 화면에 내지 않는 글이 든 파일: 모델 지침, 말소리에서 찾는 말, 보이지 않는 창의 이름
UNSEEN = {"english.py", "words.py", "prompt.py", "ears.py", "interpret.py", "glass.py", "menu.py", "overlay.py"}


def seen() -> set[str]:
    """코드에서 화면에 내려고 `t`(실행 파일에서는 `said`)에 넘긴 글."""
    found = set()
    for file in [*(HOME / "livepilot").glob("*.py"), HOME / "LivePilot.pyw"]:
        for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("t", "said") and node.args:
                first = node.args[0]
                if isinstance(first, ast.Constant) and isinstance(first.value, str) and KOREAN.search(first.value):
                    found.add(first.value)
    return found


def named() -> set[str]:
    """값으로도 쓰여서, 화면에 낼 때 이름으로 넘기는 글."""
    found = {*agent.CONFIRM, *agent.LANGUAGES.values(), *config.SPEEDS, *ui.ANSWERS, *guard._ACTIONABLE.values(),
             chatgpt.AGAIN, ui.ASK, ui.GETTING_READY, "새 시트", "칸", "서식", "차트", "다른 언어",
             *(kind.title for kind in (dialogs.Connections, dialogs.Hearing, dialogs.Wishes))}
    for each in config.PROVIDERS.values():
        found |= {each.title, *each.ways.values()}
    for each in config.SCRIBES.values():
        found |= {each.title, *each.kinds.values()}
    return {text for text in found | {tier.title for tier in config.TIERS.values()} if KOREAN.search(text)}


def test_every_text_on_screen_has_an_english_version():
    assert seen() | named() == set(ENGLISH)


def test_translations_keep_the_places_for_values():
    def places(text):
        return sorted(spec for _, name, spec, _ in string.Formatter().parse(text) if name is not None)

    for korean, english in ENGLISH.items():
        assert places(korean) == places(english), korean
        assert not KOREAN.search(english) or korean == "언어 (Language)", english


def test_no_korean_is_shown_without_passing_through_the_translation():
    """화면에 나갈 만한 한국어를 `t` 없이 쓴 곳을 찾는다. 맨 바깥에 둔 값과 기록(log)은 뺀다."""
    left = []

    def walk(node, file):
        if isinstance(node, ast.Call):
            by = node.func
            if isinstance(by, ast.Name) and by.id == "t":
                return
            if isinstance(by, ast.Attribute) and (by.attr == "title" or isinstance(by.value, ast.Name) and by.value.id in ("log", "re")):
                return
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            return  # 설명
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and KOREAN.search(node.value):
            left.append(f"{file.name}:{node.lineno} {node.value}")
        for child in ast.iter_child_nodes(node):
            walk(child, file)

    for file in (HOME / "livepilot").glob("*.py"):
        if file.name not in UNSEEN:
            for node in ast.walk(ast.parse(file.read_text(encoding="utf-8"))):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    for child in node.body:
                        walk(child, file)
    assert {line.split(" ", 1)[1] for line in left} <= {"계속", "그만", "새 시트", "칸", "서식", "차트"}, left


def test_language_follows_windows_until_one_is_chosen(monkeypatch):
    monkeypatch.setattr(words, "_of_windows", lambda: "en")
    words.use("")
    assert words.t("허용") == "Allow"
    words.use("ko")
    assert words.t("허용") == "허용"
    words.use("클링온")  # 손으로 고친 설정이 엉뚱해도 켜져야 한다
    assert words.now() == "en"


@pytest.mark.parametrize("number, language", [
    (0x412, "ko"), (0x409, "en"), (0x809, "en"), (0x411, "ja"), (0x804, "zh"), (0x404, "zh"), (0x40C, "fr"), (0x416, "pt"),
    (0x414, "no"), (0x464, "tl"), (0x483, "en"), (0xFFFF, "en")])  # 끝의 둘은 Whisper가 모르는 말(코르시카어)과 없는 번호
def test_voice_listens_in_the_language_of_windows(monkeypatch, number, language):
    kernel = SimpleNamespace(GetUserDefaultUILanguage=lambda: number)
    monkeypatch.setattr(words, "ctypes", SimpleNamespace(windll=SimpleNamespace(kernel32=kernel)))
    assert words.spoken() == language


@pytest.mark.parametrize("chosen, heard", [("ja", "ja"), ("", None), (None, None)])
def test_a_chosen_voice_language_comes_first(chosen, heard):
    env = {name: value for name, value in os.environ.items() if name != "LIVEPILOT_VOICE_LANGUAGE"}
    env |= {} if chosen is None else {"LIVEPILOT_VOICE_LANGUAGE": chosen}
    said = subprocess.run([sys.executable, "-c", "from livepilot import voice; print(voice.LANGUAGE)"], cwd=HOME, env=env,
                          capture_output=True, text=True, check=True).stdout.strip()
    assert said == (heard or words.spoken())


def test_values_go_in_as_they_are():
    words.use("en")
    assert words.t("작업을 멈췄습니다: {}", "{x}") == "The task was stopped: {x}"
    assert words.t("'{}' {}을(를) 누르려고 합니다. ({})", "보내기", "button", "앱") == "About to press the button '보내기'. (앱)"
    assert words.t("번역이 없는 글 {}") == "번역이 없는 글 {}"


def test_names_and_actions_change_with_the_language():
    words.use("en")
    assert config.PROVIDERS["open"].label == "Open models" and config.PROVIDERS["chatgpt"].accounts["plan"] == "Subscription"
    assert config.scribe_label("whisper") == "This PC's Whisper (automatic)"
    assert config.find("opus-fast").label == "Opus 5.5 Fast"
    assert body.describe("left_click", {"coordinate": [3, 4]}) == "Click (3, 4)"
    assert body.describe("edit_sheet", {"cells": [1], "charts": [1]}) == "Edit Excel (cells, charts)"
    words.use("ko")
    assert config.scribe_label("whisper") == "이 PC Whisper (알아서 고르기)"


@pytest.mark.parametrize("text, option", [
    ("Allow", "허용"), ("allow.", "허용"), ("Allow for the rest of this task", "이번 작업 동안 계속 허용"), ("deny", "거부"),
    ("No", "거부"), ("don't", "거부"), ("허용", "허용"), ("allow it only if it is small", ""), ("yes", "")])
def test_english_answers_press_the_right_button(text, option):
    words.use("en")
    assert ui.meant(text, list(agent.CONFIRM)) == option
    assert ui.meant("Continue", ["계속", "그만"]) == "계속" and ui.meant("stop", ["계속", "그만"]) == "그만"


def test_help_is_in_the_chosen_language(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(config, "SAVED", tmp_path / "settings.json")
    config.save(config.Settings(language="en"))
    monkeypatch.setattr(sys, "argv", ["livepilot", "--help"])
    with pytest.raises(SystemExit):
        cli.main()
    shown = capsys.readouterr().out
    assert "Real-time agent" in shown and "--language" in shown and not KOREAN.search(shown)
    monkeypatch.setattr(sys, "argv", ["livepilot", "--language", "ko", "--help"])
    with pytest.raises(SystemExit):
        cli.main()
    assert "실시간으로 PC를 조작하는" in capsys.readouterr().out
