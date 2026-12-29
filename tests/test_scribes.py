"""음성 인식기 골라 쓰기. 받아쓰는 회사들은 가짜이고, 진짜가 거절할 요청이면 똑같이 거절한다."""

from __future__ import annotations

import base64
import io
import json
import time
import wave
from email.parser import BytesParser

import httpx2
import numpy as np
import pytest

from conftest import until
from livepilot import config, scribes, vault, voice

SAID = "메모장 열어 줘"
SOUND = np.random.default_rng(5).normal(0, .1, voice.RATE).astype(np.float32)
PREPARE = scribes.prepare  # 시험 중에는 꺼 두므로(conftest) 진짜를 따로 잡아 둔다
AWAY = [name for name in config.scribe_names() if not name.startswith("whisper")]


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "HOME", tmp_path)
    monkeypatch.setattr(config, "SAVED", tmp_path / "settings.json")
    for each in (*config.PROVIDERS.values(), *config.SCRIBES.values()):  # 이 PC에 진짜 키가 있어도 쓰지 않는다
        for part in filter(None, (each.key, getattr(each, "id", ""))):
            monkeypatch.delenv(part, raising=False)
    monkeypatch.setattr(scribes, "WAITS", (0.0, 0.0, 0.0))
    monkeypatch.setattr(scribes, "_speech_finder", lambda: lambda sound: True)
    monkeypatch.setattr(voice, "LANGUAGE", "ko")


def form(request) -> dict:
    """나눠 보낸 요청의 칸과 그 내용."""
    head = b"Content-Type: " + request.headers["content-type"].encode() + b"\r\n\r\n"
    parts = BytesParser().parsebytes(head + request.read()).get_payload()
    return {part.get_param("name", header="content-disposition"): part.get_payload(decode=True) for part in parts}


def heard(raw: bytes) -> bool:
    """16 kHz, 한 갈래, 16비트 WAV로 1초가 왔는가."""
    with wave.open(io.BytesIO(raw)) as file:
        return (file.getframerate(), file.getnchannels(), file.getsampwidth(), file.getnframes()) == (16000, 1, 2, 16000)


def words(raw: bytes) -> str:
    return raw.decode()


def answer(request):
    """회사마다 공식 문서에 적힌 주소, 열쇠, 칸 이름을 확인하고 문서에 적힌 모양으로 답한다."""
    host, path, head = request.url.host, request.url.path, request.headers
    bearer = head.get("authorization") == "Bearer the-key"
    if path.endswith("/audio/transcriptions"):
        got = form(request)
        model, language = words(got["model"]), words(got.get("language", b""))
        good = bearer and heard(got["file"]) and (host, model, language) in {
            ("api.openai.com", "gpt-transcribe", ""), ("api.groq.com", "whisper-large-v3-turbo", "ko"),
            ("api.groq.com", "whisper-large-v3", "ko"), ("api.mistral.ai", "voxtral-mini-latest", "ko"),
            ("127.0.0.1", "my-whisper", "ko")} and (host != "api.openai.com" or got["languages[]"] == b"ko")
        body = {"text": SAID}
        if host == "api.groq.com":
            good = good and got["response_format"] == b"verbose_json"
            body["segments"] = [{"text": f" {SAID}", "no_speech_prob": .01, "avg_logprob": -.1, "compression_ratio": 1.0}]
    elif (host, path) == ("generativelanguage.googleapis.com", "/v1beta/interactions"):
        got = json.loads(request.read())
        spoken, how = got["input"][0], got["generation_config"]["transcription_config"]
        good = (head["x-goog-api-key"] == "the-key" and got["model"] == "gemini-transcribe-1" and got["store"] is False
                and how == {"mode": {"type": "verbatim"}, "language_codes": ["ko-KR"]}
                and spoken["mime_type"] == "audio/wav" and heard(base64.b64decode(spoken["data"])))
        body = {"status": "completed", "steps": [{"type": "model_output", "content": [{"type": "text", "text": SAID}]}]}
    elif (host, path) == ("api.elevenlabs.io", "/v1/speech-to-text"):
        got = form(request)
        good = (head["xi-api-key"] == "the-key" and words(got["model_id"]) in ("scribe_v3", "scribe_v2")
                and got["language_code"] == b"ko" and got["file_format"] == b"pcm_s16le_16" and len(got["file"]) == 32000)
        body = {"language_code": "kor", "language_probability": .99, "text": SAID, "words": []}
    elif (host, path) == ("api.deepgram.com", "/v1/listen"):
        good = (head["authorization"] == "Token the-key" and head["content-type"] == "audio/wav" and heard(request.read())
                and dict(request.url.params) == {"model": "nova-3", "language": "ko", "smart_format": "true"})
        body = {"results": {"channels": [{"alternatives": [{"transcript": SAID, "confidence": .99}]}]}}
    elif (host, path) == ("sync.assemblyai.com", "/v1/transcribe"):
        got = form(request)
        good = (head["authorization"] == "the-key" and head["x-aai-model"] == "universal-3-6-pro" and heard(got["audio"])
                and list(got) == ["config", "audio"] and json.loads(got["config"]) == {"language_codes": ["ko"]})
        body = {"text": SAID, "words": []}
    elif (host, path) == ("mine.cognitiveservices.azure.com", "/speechtotext/transcriptions:transcribe"):
        got = form(request)
        good = (head["ocp-apim-subscription-key"] == "the-key" and request.url.params["api-version"] == "2025-10-15"
                and json.loads(got["definition"]) == {"locales": ["ko-KR"]} and heard(got["audio"]))
        body = {"combinedPhrases": [{"text": SAID}]}
    elif (host, path) == ("naveropenapi.apigw.ntruss.com", "/recog/v1/stt"):
        good = (head["x-ncp-apigw-api-key-id"] == "the-id" and head["x-ncp-apigw-api-key"] == "the-key"
                and head["content-type"] == "application/octet-stream" and request.url.params["lang"] == "Kor"
                and heard(request.read()))
        body = {"text": SAID}
    elif (host, path) == ("openapi.vito.ai", "/v1/authenticate"):
        good = request.read() == b"client_id=the-id&client_secret=the-key"
        body = {"access_token": "pass", "expire_at": int(time.time()) + 21600}
    elif (host, path) == ("openapi.vito.ai", "/v1/transcribe"):
        got = form(request)
        good = (head["authorization"] == "Bearer pass" and heard(got["file"])
                and json.loads(got["config"]) in ({"model_name": name, "language": "ko"} for name in ("sommers", "whisper")))
        body = {"id": "job"}
    elif (host, path) == ("openapi.vito.ai", "/v1/transcribe/job"):
        good = request.method == "GET" and head["authorization"] == "Bearer pass"
        done = {"status": "completed", "results": {"utterances": [{"msg": part} for part in SAID.split(" ", 1)]}}
        asked = answer.asked = getattr(answer, "asked", 0) + 1
        body = done if asked % 2 == 0 else {"id": "job", "status": "transcribing"}
    else:
        return httpx2.Response(404, text=f"없는 주소: {request.url}")
    return httpx2.Response(200, json=body) if good else httpx2.Response(400, text="잘못된 요청")


def ready(name: str, server=answer) -> tuple[scribes.Remote, list[str], list]:
    """키와 주소를 다 갖춘 음성 인식기와, 사용자에게 알린 말, 받은 요청."""
    settings = config.Settings(scribe=name, scribe_model="my-whisper", scribe_sites={
        "azure": "https://mine.cognitiveservices.azure.com/", "server": "http://127.0.0.1:9/v1"})
    owner = config.find_scribe(name)[0].owner
    vault.set_key(owner, "the-key")
    vault.set_key(owner, "the-id", "id")
    assert not scribes.lacking(settings, name)
    told, requests = [], []
    remote = scribes.pick(settings, told.append)
    remote._http = httpx2.Client(transport=httpx2.MockTransport(lambda request: requests.append(request) or server(request)))
    return remote, told, requests


@pytest.mark.parametrize("name", AWAY)
def test_every_scribe_writes_down_what_was_said(name):
    remote, told, _ = ready(name)
    assert (remote(SOUND), told) == (SAID, [])


def test_a_pass_is_used_until_it_runs_out():
    remote, _, requests = ready("rtzr")
    for _ in range(2):
        assert remote(SOUND) == SAID
    assert [request.url.path for request in requests].count("/v1/authenticate") == 1


@pytest.mark.parametrize("status, hint", [(401, "키가 맞지 않거나"), (429, "사용 한도나 잔액"), (500, "거절됐습니다(500)")])
def test_a_refusal_is_told_once_in_plain_words(status, hint):
    remote, told, _ = ready("groq", lambda request: httpx2.Response(status, text="no"))
    assert remote(SOUND) == remote(SOUND) == ""
    assert len(told) == 1 and hint in told[0] and "Groq" in told[0] and "the-key" not in told[0]


def test_gemini_says_a_wrong_key_in_its_own_way():
    wrong = [{"error": {"code": 400, "message": "API key not valid.", "details": [{"reason": "API_KEY_INVALID"}]}}]
    remote, told, _ = ready("gemini", lambda request: httpx2.Response(400, json=wrong))
    assert remote(SOUND) == "" and "키가 맞지 않거나" in told[0]


def test_a_key_without_the_permission_is_not_called_wrong():
    detail = {"code": "unauthorized", "message": "The API key you used is missing the permission speech_to_text",
              "status": "missing_permissions"}
    remote, told, _ = ready("elevenlabs", lambda request: httpx2.Response(401, json={"detail": detail}))
    assert remote(SOUND) == "" and "권한이 꺼져" in told[0] and "맞지 않거나" not in told[0]


def test_an_answer_of_another_shape_is_not_a_crash():
    for body in ({}, [], {"results": {"channels": []}}):
        remote, told, _ = ready("deepgram", lambda request: httpx2.Response(200, json=body))
        assert remote(SOUND) == "" and "알아볼 수 없는" in told[0]
    remote, told, _ = ready("mistral", lambda request: httpx2.Response(200, text="<html>"))
    assert remote(SOUND) == "" and "알아볼 수 없는" in told[0]


def test_a_dropped_connection_is_tried_again_but_a_slow_one_is_not():
    def flaky(request, trouble=[httpx2.RemoteProtocolError]):
        if trouble:
            raise trouble.pop()("gone")
        return answer(request)

    remote, told, requests = ready("mistral", flaky)
    assert remote(SOUND) == SAID and len(requests) == 2 and not told

    def slow(request):
        raise httpx2.ReadTimeout("slow")

    remote, told, requests = ready("mistral", slow)
    assert remote(SOUND) == "" and len(requests) == 1 and "너무 늦어" in told[0]

    def away(request):
        raise httpx2.ConnectError("no network")

    remote, told, _ = ready("mistral", away)
    assert remote(SOUND) == "" and "연결하지 못했습니다" in told[0]


def test_a_mistyped_address_or_key_does_not_end_the_listening():
    for address, key, hint in (("http://[::1", "", "서버 주소"), ("그냥 글", "", "서버 주소"),
                               ("http://127.0.0.1:9/v1", "한글키", "키에 쓸 수 없는")):
        told = []
        settings = config.Settings(scribe="server", scribe_model="m", scribe_sites={"server": address})
        vault.set_key("server", key)
        assert scribes.pick(settings, told.append)(SOUND) == "" and hint in told[0]


def test_sounds_that_are_not_speech_stay_here(monkeypatch):
    monkeypatch.setattr(scribes, "_speech_finder", lambda: lambda sound: False)
    remote, told, requests = ready("groq")
    assert remote(SOUND) == "" and not requests and not told


def test_words_made_up_from_noise_are_dropped():
    part = {"text": " 시청해 주셔서 감사합니다.", "no_speech_prob": .1, "avg_logprob": -.7, "compression_ratio": 1.0}
    remote, told, _ = ready("groq", lambda request: httpx2.Response(200, json={"text": part["text"], "segments": [part]}))
    assert remote(SOUND) == "" and not told
    remote, *_ = ready("server", lambda request: httpx2.Response(200, json={"text": "한글자막 by 아무개"}))
    assert remote(SOUND) == ""


def test_listening_goes_on_after_a_failure():
    replies = [httpx2.Response(500, text="잠깐 문제"), httpx2.Response(200, json={"text": "메모장 열어 줘"}),
               httpx2.Response(200, json={"text": "멈춰."})]
    remote, told, _ = ready("mistral", lambda request: replies.pop(0))
    got = []
    mic = voice.Voice(lambda kind, **data: got.append((data["text"], data["stop"])), remote)
    for _ in range(3):
        for start in range(0, voice.RATE, voice.BLOCK):
            mic.hear(SOUND[start:start + voice.BLOCK] if start + voice.BLOCK <= voice.RATE else np.zeros(voice.BLOCK, np.float32))
        for _ in range(25):
            mic.hear(np.zeros(voice.BLOCK, np.float32))
    mic._blocks.put(None)
    mic.listen()
    assert got == [("메모장 열어 줘", False), ("멈춰.", True)] and len(told) == 1


def test_what_is_still_lacking_is_named():
    settings = config.Settings()
    assert not scribes.lacking(settings, "whisper") and scribes.pick(settings, print) is None
    assert [scribes.lacking(settings, name) for name in ("groq", "clova", "azure", "server")] == ["키", "아이디", "주소", "주소"]
    vault.set_key("clova", "me", "id")
    settings.scribe_sites = {"azure": "https://a", "server": "http://b/v1"}
    assert [scribes.lacking(settings, name) for name in ("clova", "azure", "server")] == ["키", "키", "모델 이름"]
    vault.set_key("chatgpt", "shared")  # 모델을 쓰려고 넣은 키를 음성에도 쓴다
    assert not scribes.lacking(settings, "openai") and vault.key("chatgpt") == "shared"


def test_the_choice_is_remembered_and_a_strange_one_is_not():
    settings = config.Settings(scribe="groq:whisper-large-v3", scribe_sites={"azure": "https://a"}, scribe_model="mine")
    config.save(settings)
    assert config.Settings(**config.load()) == settings
    for strange in ("nobody", "groq:gone", 3):
        settings.scribe = strange
        config.save(settings)
        kept = config.load()
        assert "scribe" not in kept and kept["scribe_model"] == "mine" and kept["tier"] == "opus"
    with pytest.raises(ValueError):
        config.find_scribe("nobody")


def test_getting_ready_early_never_downloads(monkeypatch):
    loaded = []
    for name, value in (("_model", None), ("_held", ""), ("_picked", ""), ("_on_card", lambda: None),
                        ("_on_cpu", lambda: loaded.append("cpu") or "모델")):
        monkeypatch.setattr(voice, name, value)
    monkeypatch.setattr(voice, "_kept", lambda name: False)
    assert voice.whisper(fetch=False) is None
    monkeypatch.setattr(voice, "_kept", lambda name: name == voice.BIG)  # 큰 모델만 있고 그래픽카드는 쓸 수 없다
    assert voice.whisper(fetch=False) is None and not loaded
    monkeypatch.setattr(voice, "_kept", lambda name: True)
    assert voice.whisper(fetch=False) == "모델" == voice.whisper() and loaded == ["cpu"]


def test_only_the_chosen_scribe_gets_ready(monkeypatch):
    done = []
    monkeypatch.setattr(voice, "prepare", lambda: done.append("whisper"))
    monkeypatch.setattr(scribes, "_speech_finder", lambda: lambda sound: done.append("vad"))
    monkeypatch.setattr(scribes, "missing", lambda settings: "")
    PREPARE(config.Settings(scribe="whisper"))
    PREPARE(config.Settings(scribe="groq"))
    assert done == ["whisper", "vad"]
    monkeypatch.setattr(scribes, "missing", lambda settings: "설치가 필요합니다")
    PREPARE(config.Settings(scribe="whisper"))
    assert len(done) == 2


def test_a_picked_whisper_replaces_the_one_in_memory(monkeypatch):
    loaded = []
    monkeypatch.setattr(voice, "_model", None)
    monkeypatch.setattr(voice, "_held", "")
    monkeypatch.setattr(voice, "_picked", "")
    monkeypatch.setattr(voice, "_on_card", lambda: None)
    monkeypatch.setattr(voice, "_on_cpu", lambda: loaded.append(voice._picked) or object())
    first = voice.whisper()
    voice.use("medium")
    second = voice.whisper()
    assert voice.whisper() is second is not first and loaded == ["", "medium"]
    assert config.own_whisper(config.Settings(scribe="whisper:medium")) == "medium"
    assert config.own_whisper(config.Settings(scribe="groq")) == ""
