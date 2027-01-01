"""마이크로 한 말을 다른 회사나 내 서버의 음성 인식기로 받아쓰기.

이 PC의 Whisper가 아닌 것을 고르면, 말한 소리가 그곳으로 나간다. 말 한 토막이 끝날 때마다 WAV 하나를 보내고 글을 받는다.
말하는 도중에 되풀이해 받아쓰는 일은 하지 않는다. 그때마다 요금이 들기 때문이다. 이 PC에서 도는 TinyASR만 그렇게 한다(tiny.py).
"""

from __future__ import annotations

import base64
import importlib.util
import io
import json
import logging
import time
import wave
from collections.abc import Callable
from types import SimpleNamespace

import httpx2
import numpy as np

from . import config, nano, tiny, vault, voice
from .words import t

log = logging.getLogger(__name__)

HERE = {"nano": nano, "tiny": tiny}  # 이 PC에서 도는, Whisper가 아닌 것
PLACES = {"ko": "ko-KR", "en": "en-US", "ja": "ja-JP", "zh": "zh-CN"}  # 나라까지 적어야 하는 곳에 보낼 언어 이름
CLOVA = {"ko": "Kor", "en": "Eng", "ja": "Jpn", "zh": "Chn"}
WAITS = 1.0, 2.0, 5.0, 5.0, 5.0  # 리턴제로에 다 됐는지 묻는 간격(초). 너무 자주 물으면 거절한다
AGAIN = 10.0  # 같은 문제는 이만큼(초) 지나야 다시 알린다


class ScribeError(Exception):
    """받아쓰지 못한 까닭. 사용자에게 그대로 보여 준다."""


def local(settings: config.Settings) -> bool:
    return config.find_scribe(settings.scribe)[0].here


def lacking(settings: config.Settings, name: str) -> str:
    """이 음성 인식기를 쓰려면 더 적어야 하는 것. 다 갖췄으면 빈 글."""
    scribe, model = config.find_scribe(name)
    if scribe.placed and not settings.scribe_sites.get(scribe.name):
        return t("주소")
    if scribe.name == "server":  # 이 PC에서 돌리는 서버는 대개 키가 없다
        return "" if model or settings.scribe_model else t("모델 이름")
    if scribe.id and not vault.key(scribe.owner, "id"):
        return t("아이디")
    return "" if scribe.here or vault.key(scribe.owner) else t("키")


def missing(settings: config.Settings) -> str:
    """음성 입력을 켜는 데 빠진 것이 있으면 안내 문구를 돌려준다."""
    own = config.find_scribe(settings.scribe)[0].name
    if problem := voice.missing(model=own == "whisper") or (HERE[own].missing() if own in HERE else ""):
        return problem
    if need := lacking(settings, settings.scribe):
        return t("{}: {}가 없습니다. 메뉴의 '음성 인식'에서 '음성 인식 설정'을 열어 넣어 주세요.", config.scribe_label(settings.scribe), need)
    return ""


def prepare(settings: config.Settings) -> None:
    """마이크를 켜면 바로 들을 수 있게 오래 걸리는 것을 미리 해 둔다. 마이크를 열거나 소리를 보내지는 않는다."""
    if missing(settings):
        return
    own = config.find_scribe(settings.scribe)[0].name
    if own == "whisper":
        voice.prepare()
    else:
        import sounddevice  # noqa: F401

        _speech_finder()(np.zeros(voice.RATE, np.float32))
        if own in HERE:
            HERE[own].load(fetch=False)


def pick(settings: config.Settings, tell: Callable[[str], None]) -> Callable[[np.ndarray], str] | None:
    """고른 음성 인식기. 이 PC의 Whisper면 None."""
    scribe, model = config.find_scribe(settings.scribe)
    for name, other in HERE.items():
        if name != scribe.name:
            other.drop()
    if scribe.name == "nano":
        return nano.writer(_speech_finder())
    if scribe.name == "tiny":
        return tiny.load()
    if scribe.name == "whisper":
        return None
    return Remote(scribe, model or settings.scribe_model, settings.scribe_sites.get(scribe.name, ""), tell)


def wav(sound: np.ndarray) -> bytes:
    packed = io.BytesIO()
    with wave.open(packed, "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(voice.RATE)
        file.writeframes(pcm(sound))
    return packed.getvalue()


def pcm(sound: np.ndarray) -> bytes:
    return (np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes()


def _speech_finder() -> Callable[[np.ndarray], bool]:
    """말소리가 들어 있는지 이 PC에서 먼저 살핀다. 키보드 소리까지 보내면 요금이 들고, 없는 말을 지어내기도 한다."""
    if not importlib.util.find_spec("faster_whisper"):
        return lambda sound: True
    from faster_whisper.vad import get_speech_timestamps

    return lambda sound: bool(get_speech_timestamps(sound))


class Remote:
    """소리를 넣으면 글을 돌려준다. 받아쓰지 못하면 까닭을 `tell`로 알리고 빈 글을 돌려준다."""

    def __init__(self, scribe: config.Scribe, model: str, site: str, tell: Callable[[str], None]):
        self.scribe, self.model, self.url = scribe, model, (scribe.url or site).rstrip("/")
        self._ask = getattr(self, f"_{scribe.name}")
        self._tell, self._told = tell, ("", float("-inf"))
        self._token, self._until = "", 0.0  # 리턴제로가 준 출입증과, 그것을 새로 받을 때
        self._http = httpx2.Client(timeout=httpx2.Timeout(15, connect=5))
        self._spoken = _speech_finder()

    def __call__(self, sound: np.ndarray) -> str:
        if not self._spoken(sound):
            return ""
        try:
            return voice.sensible(self._ask(sound))
        except ScribeError as error:
            trouble = str(error)
        except httpx2.TimeoutException:
            trouble = t("답이 너무 늦어 그만 기다렸습니다. 다시 말해 주세요.")
        except (httpx2.RequestError, httpx2.InvalidURL):
            trouble = t("연결하지 못했습니다. 인터넷이나 서버 주소를 확인해 주세요.")
        except UnicodeEncodeError:
            trouble = t("키에 쓸 수 없는 글자가 있습니다. 메뉴의 '음성 인식 설정'에서 키를 다시 넣어 주세요.")
        except (KeyError, IndexError, TypeError, ValueError, AttributeError) as error:  # 약속과 다른 모양의 답
            log.warning("%s의 답을 읽지 못했습니다: %r", self.scribe.name, error)
            trouble = t("알아볼 수 없는 답이 왔습니다.")
        if trouble != self._told[0] or time.monotonic() - self._told[1] > AGAIN:
            self._told = trouble, time.monotonic()
            self._tell(t("방금 한 말을 받아쓰지 못했습니다. {}: {}", self.scribe.label, trouble))
        return ""

    # ------------------------------------------------------------ 주고받기

    def _key(self, part: str = "key") -> str:
        return vault.key(self.scribe.owner, part)

    def _send(self, path: str, method: str = "POST", **what):
        """요청 하나를 보내고 답(JSON)을 받는다."""
        for last in (False, True):
            try:
                answer = self._http.request(method, self.url + path, **what)
                break
            except httpx2.TimeoutException:
                raise
            except httpx2.TransportError:  # 한동안 말이 없는 사이 서버가 연결을 끊어 두었을 수 있다
                if last:
                    raise
        if answer.status_code >= 400:
            raise ScribeError(_why(answer))
        return answer.json()

    def _bearer(self) -> dict:
        key = self._key()
        return {"Authorization": f"Bearer {key}"} if key else {}

    def _form(self, sound: np.ndarray, **fields) -> dict:
        """OpenAI가 정한 받아쓰기 요청. 여러 회사가 같은 모양을 쓴다."""
        return self._send("/audio/transcriptions", headers=self._bearer(), data={"model": self.model, **fields},
                          files={"file": ("speech.wav", wav(sound), "audio/wav")})

    def _openai(self, sound: np.ndarray) -> str:
        return self._form(sound, **{"languages[]": voice.LANGUAGE})["text"]

    def _mistral(self, sound: np.ndarray) -> str:
        return self._form(sound, language=voice.LANGUAGE)["text"]

    def _server(self, sound: np.ndarray) -> str:
        return self._form(sound, language=voice.LANGUAGE, response_format="json")["text"]

    def _groq(self, sound: np.ndarray) -> str:
        said = self._form(sound, language=voice.LANGUAGE, response_format="verbose_json", temperature="0")
        # 토막마다 확신을 함께 주므로, 이 PC의 Whisper와 같은 기준으로 지어낸 말을 거른다.
        return " ".join(filter(None, (voice.trusted(SimpleNamespace(**part)) for part in said["segments"])))

    def _gemini(self, sound: np.ndarray) -> str:
        spoken = {"type": "audio", "mime_type": "audio/wav", "data": base64.b64encode(wav(sound)).decode()}
        place = PLACES.get(voice.LANGUAGE)
        how = {"mode": {"type": "verbatim"}, "language_codes": [place] if place else []}
        said = self._send("/interactions", headers={"x-goog-api-key": self._key(), "Api-Revision": "2026-05-20"},
                          json={"model": self.model, "input": [spoken], "store": False,
                                "generation_config": {"transcription_config": how}})
        return " ".join(part["text"] for step in said.get("steps", []) if step["type"] == "model_output"
                        for part in step["content"] if part["type"] == "text")

    def _elevenlabs(self, sound: np.ndarray) -> str:
        return self._send("/speech-to-text", headers={"xi-api-key": self._key()},
                          data={"model_id": self.model, "language_code": voice.LANGUAGE, "tag_audio_events": "false",
                                "file_format": "pcm_s16le_16"},
                          files={"file": ("speech.pcm", pcm(sound), "application/octet-stream")})["text"]

    def _deepgram(self, sound: np.ndarray) -> str:
        said = self._send("/listen", headers={"Authorization": f"Token {self._key()}", "Content-Type": "audio/wav"},
                          params={"model": self.model, "language": voice.LANGUAGE, "smart_format": "true"},
                          content=wav(sound))
        return said["results"]["channels"][0]["alternatives"][0]["transcript"]

    def _assemblyai(self, sound: np.ndarray) -> str:
        return self._send("/transcribe", headers={"Authorization": self._key(), "X-AAI-Model": self.model},
                          files=[("config", (None, json.dumps({"language_codes": [voice.LANGUAGE]}), "application/json")),
                                 ("audio", ("speech.wav", wav(sound), "audio/wav"))])["text"]

    def _azure(self, sound: np.ndarray) -> str:
        place = PLACES.get(voice.LANGUAGE)
        said = self._send("/speechtotext/transcriptions:transcribe", params={"api-version": "2025-10-15"},
                          headers={"Ocp-Apim-Subscription-Key": self._key()},
                          data={"definition": json.dumps({"locales": [place] if place else []})},
                          files={"audio": ("speech.wav", wav(sound), "audio/wav")})
        return " ".join(part["text"] for part in said["combinedPhrases"])

    def _clova(self, sound: np.ndarray) -> str:
        if voice.LANGUAGE not in CLOVA:
            raise ScribeError(t("한국어, 영어, 일본어, 중국어만 알아듣습니다."))
        return self._send("/stt", params={"lang": CLOVA[voice.LANGUAGE]}, content=wav(sound),
                          headers={"x-ncp-apigw-api-key-id": self._key("id"), "x-ncp-apigw-api-key": self._key(),
                                   "Content-Type": "application/octet-stream"})["text"]

    def _rtzr(self, sound: np.ndarray) -> str:
        """맡겨 두고 다 됐는지 물어보는 방식이라 다른 곳보다 몇 초 늦다."""
        if time.time() > self._until:
            entry = self._send("/authenticate", data={"client_id": self._key("id"), "client_secret": self._key()})
            self._token, self._until = entry["access_token"], entry["expire_at"] - 1800
        pass_ = {"Authorization": f"Bearer {self._token}"}
        job = self._send("/transcribe", headers=pass_, files={"file": ("speech.wav", wav(sound), "audio/wav")},
                         data={"config": json.dumps({"model_name": self.model, "language": voice.LANGUAGE})})["id"]
        for wait in WAITS:
            time.sleep(wait)
            said = self._send(f"/transcribe/{job}", "GET", headers=pass_)
            if said["status"] == "completed":
                return " ".join(part["msg"] for part in said["results"]["utterances"])
            if said["status"] == "failed":
                raise ScribeError(t("받아쓰기에 실패했다는 답이 왔습니다."))
        raise ScribeError(t("답이 너무 늦어 그만 기다렸습니다. 다시 말해 주세요."))


def _why(answer) -> str:
    """거절한 까닭을 사용자가 할 일로 바꾼다."""
    if "missing_permissions" in answer.text:  # ElevenLabs는 키마다 쓸 수 있는 기능을 따로 켠다
        return t("키는 맞지만 음성 인식 권한이 꺼져 있습니다. 그 회사의 API 키 설정에서 음성 인식(Speech to Text) 권한을 켜 주세요.")
    if answer.status_code in (401, 403) or "API_KEY_INVALID" in answer.text:  # Gemini는 틀린 키에도 400을 돌려준다
        return t("키가 맞지 않거나 이 기능을 쓸 권한이 없습니다. 메뉴의 '음성 인식 설정'에서 키를 확인해 주세요.")
    if answer.status_code in (402, 429):
        return t("사용 한도나 잔액이 다 됐습니다. 그 회사의 계정 화면에서 확인해 주세요.")
    return t("요청이 거절됐습니다({}). {}", answer.status_code, " ".join(answer.text.split())[:200])
