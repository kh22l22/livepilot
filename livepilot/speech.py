"""소리로 답하기. Windows에 들어 있는 음성으로 이 PC 안에서 읽으므로 내려받을 것도, 밖으로 나가는 것도 없다."""

from __future__ import annotations

import logging
import queue
import re
import threading
import time

from .words import t

log = logging.getLogger(__name__)

LONGEST = 240  # 이보다 긴 답은 앞부분만 읽는다
ASYNC, PURGE = 1, 2


def spoken(text: str) -> str:
    """화면용 꾸밈을 걷어 내고, 너무 길면 문장이 끝나는 곳에서 자른다."""
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+", "링크", text)
    text = re.sub(r"^\s*(?:[-*•]|#+)\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"\s+", " ", re.sub(r"[*_`#|>]+", " ", text)).strip()
    if len(text) <= LONGEST:
        return text
    ends = [match.end() for match in re.finditer(r"[.!?。](?=\s)", text[:LONGEST])]
    return text[:ends[-1]] if ends else text[:LONGEST]


class Speaker:
    def __init__(self) -> None:
        self._jobs: queue.Queue[str | None] = queue.Queue()
        self._busy_until, self._later = 0.0, ""
        ready: queue.Queue = queue.Queue()
        threading.Thread(target=self._loop, args=(ready,), name="speech", daemon=True).start()
        if error := ready.get(timeout=15):
            raise RuntimeError(t("Windows 음성을 쓸 수 없습니다: {}", error))

    @property
    def speaking(self) -> bool:
        """말하는 중이거나 막 끝났는가. 마이크가 이 소리를 사용자의 말로 듣지 않게 하는 데 쓴다."""
        return time.perf_counter() < self._busy_until

    def say(self, text: str, patient: bool = False) -> None:
        """하던 말을 끊고 말한다. `patient`면 하던 말이 끝난 뒤에, 그사이 온 것 가운데 가장 새 말만 한다."""
        if text := spoken(text):
            self._busy_until = time.perf_counter() + 1
            if patient:
                self._later = text
            else:
                self._jobs.put(text)

    def hush(self) -> None:
        self._later = ""
        self._jobs.put("")

    def close(self) -> None:
        self._jobs.put(None)

    def _next(self) -> str | None:
        while True:
            try:
                return self._jobs.get(timeout=0.05)
            except queue.Empty:
                text, self._later = self._later, ""
                if text:
                    return text

    def _loop(self, ready: queue.Queue) -> None:
        try:
            import comtypes
            import comtypes.client

            comtypes.CoInitializeEx()
            voice = comtypes.client.CreateObject("SAPI.SpVoice")
            voices = {token.GetAttribute("Language").split(";")[0]: token for token in voice.GetVoices()}
            voice.Rate = 2
        except Exception as error:
            ready.put(error)
            return
        ready.put(None)
        while (text := self._next()) is not None:
            while not self._jobs.empty():  # 밀린 말은 건너뛰고 가장 새 것만 한다
                if (text := self._jobs.get()) is None:
                    return
            try:
                token = voices.get("412" if re.search("[가-힣]", text) else "409")
                if token is not None:
                    voice.Voice = token
                voice.Speak(text, ASYNC | PURGE)
                while self._jobs.empty() and not voice.WaitUntilDone(40):
                    self._busy_until = time.perf_counter() + 0.5
            except Exception as error:
                log.warning("말하지 못했습니다: %s", error)
