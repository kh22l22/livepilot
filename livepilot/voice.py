"""음성 입력. 따로 고르지 않으면 마이크 소리는 이 PC 안에서만 글로 바뀌고, 글만 모델로 간다.

다른 회사의 음성 인식기를 고르면(scribes.py) 말한 소리가 그 회사로 나간다.

말이 잠깐 끊길 때마다 그때까지의 말을 바로 보낸다. 그래픽카드나 TinyASR로 빨리 받아쓸 수 있으면 말하는 도중에도 되풀이해
받아써서, "메모장 열어 줘"처럼 끝난 지시는 뒷말을 기다리지 않고 먼저 보낸다.
"""

from __future__ import annotations

import importlib.util
import logging
import os
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable

import numpy as np

from .guard import RISKY
from .words import spoken, t

log = logging.getLogger(__name__)

RATE = 16_000
BLOCK = RATE * 30 // 1000  # 30 ms
MODEL = os.environ.get("LIVEPILOT_WHISPER", "small")
BIG = "large-v3-turbo"  # NVIDIA 그래픽카드가 있고 미리 받아 두었을 때만 쓰는 더 정확한 모델
LANGUAGE = os.environ.get("LIVEPILOT_VOICE_LANGUAGE") or spoken()
LANES = max(1, min(3, (os.cpu_count() or 4) // 8))  # 긴 소리를 나눠 동시에 받아쓰는 수
EVERY = 0.25  # 말하는 동안 이 간격(초)으로 그때까지의 말을 받아써 본다
REST = 0.2  # 지시가 끝난 것으로 보이면 이만큼(초)만 쉬어도 보낸다
HUSH = 0.5, 0.8  # 둘레가 시끄러워 소리 크기로는 말이 끝난 것을 알 수 없어도, 받아쓴 말이 이만큼(초) 그대로면 끝난 것으로 본다.
#                  앞의 것은 지시가 끝난 것으로 보일 때다
GONE = 5.0  # 마이크에서 이만큼(초) 아무것도 오지 않으면 빠졌거나 멈춘 것으로 본다. 조용해도 소리 자료는 계속 온다
SAME_BREATH = 2.0  # 앞말이 끝나고 이 시간(초) 안에 이은 말은 앞말에 덧붙이는 것으로 본다
ORDER = re.compile(r"(줘|줘요|주세요|줄래|줄래요|주라|봐|봐요|보세요|하세요|십시오|해라|하자)[.,!?]*$")  # 지시가 끝나는 말
FINISHED = re.compile(rf"{ORDER.pattern}|죠[.,!]*$|[?]$")  # 잠깐 쉬었을 때, 더 기다리지 않아도 되는 끝말
TURN = re.compile(r"말고|라고|하고|라는|라며|아니|취소|잠깐|했|그랬|하지")  # 앞의 지시가 끝난 것이 아니었음을 알리는 뒷말
GRAVE = re.compile(rf"{RISKY.pattern}|지워|지우|버려|보내|부쳐|올려 ?줘", re.IGNORECASE)  # 되돌리기 어려워 끝까지 듣고 할 일
CUTS_IN = re.compile(rf"{ORDER.pattern}|(^|\s)(말고|아니|취소|잠깐|잠시만|기다려|다시|빨리)|(지|하지) ?마(라|세요)?[.,!?]*$")
Word = tuple[str, float, float]  # 낱말과 그 시작, 끝(초)
STOP_WORDS = re.compile(r"(멈춰|멈춰줘|멈추어|멈추어줘|멈추세요|정지|그만|그만해|중지|스톱|스탑|stop)", re.IGNORECASE)


def missing(microphone: bool = True, model: bool = True) -> str:
    """말을 글로 바꾸는 데 필요한 것이 빠졌으면 안내 문구를 돌려준다. 받아쓰기를 다른 곳에 맡기면 `model`은 필요 없다."""
    if all(importlib.util.find_spec(name) for name in (*["faster_whisper"] * model, *["sounddevice"] * microphone)):
        return ""
    if not model:
        return t("마이크를 쓰려면 추가 설치가 필요합니다. livepilot 폴더에서 실행하세요:\n"
                 ".venv\\Scripts\\python -m pip install sounddevice")
    return t("말소리를 알아들으려면 추가 설치가 필요합니다. livepilot 폴더에서 실행하세요:\n"
             ".venv\\Scripts\\python -m pip install -r requirements-voice.txt\n"
             "처음 켤 때 음성 인식 모델({}, small 기준 약 0.5GB)을 Hugging Face에서 내려받습니다.", MODEL)


MIXED = re.compile(r"스테레오 믹스|stereo mix|what u hear|wave out", re.IGNORECASE)


def microphone() -> str:
    """지금 쓸 마이크의 이름. 없으면 빈 글.

    PC가 내는 소리를 되받는 장치는 마이크로 치지 않는다. 그러면 영상 속 말을 사용자의 지시로 듣게 된다."""
    import sounddevice

    sounddevice._terminate()  # 처음 켠 때의 목록을 계속 쓰므로, 그 뒤에 꽂은 마이크를 찾으려면 다시 열어야 한다
    sounddevice._initialize()
    try:
        name = sounddevice.query_devices(kind="input")["name"]
    except (sounddevice.PortAudioError, ValueError):
        return ""
    return "" if MIXED.search(name) else name


# 말소리가 아닌 것을 들으면 인식 모델이 지어내는 문구. 앞의 것은 말로 할 리가 없고, 뒤의 것은 점수가 낮을 때만 버린다.
NEVER_SAID = re.compile(r"(한글 ?자막|자막 ?(제공|by)|subtitles? by).*", re.IGNORECASE)
MADE_UP = re.compile(r"((끝까지 )?(시청|구독|들어)해? ?주셔서 )?(대단히 )?감사합니다|구독과 좋아요.*|다음 (영상|시간)에.*|이 시각 세계였습니다|아멘|"
                     r"thank(s| you)( (so|very) much)?( for watching)?|bye|ご視聴ありがとうございました", re.IGNORECASE)


def trusted(part) -> str:
    """받아쓴 한 토막. 소음에서 지어낸 것으로 보이면 빈 글."""
    text = part.text.strip()
    bare = text.strip(" .!?")
    if (part.no_speech_prob >= 0.6 or part.avg_logprob <= -1.0 or part.compression_ratio >= 2.4
            or NEVER_SAID.fullmatch(bare) or (part.avg_logprob < -0.45 and MADE_UP.fullmatch(bare))):
        return ""
    return text


def sensible(text: str) -> str:
    """확신을 알려 주지 않는 곳에서 받아쓴 글. 말로 할 리가 없는 문구면 빈 글."""
    text = text.strip()
    return "" if NEVER_SAID.fullmatch(text.strip(" .!?")) else text


def is_stop(text: str) -> bool:
    return bool(STOP_WORDS.fullmatch(re.sub(r"[\s.,!?~]", "", text)))


def cuts_in(text: str) -> bool:
    """일하는 중에 들린 말이 하던 판단을 끊을 만한가. 지시와 바로잡는 말만 그렇다. 혼잣말이나 옆 사람과 하는 말까지 끊으면
    그때마다 처음부터 다시 생각하느라 몇 초씩 늦어진다."""
    return is_stop(text) or bool(CUTS_IN.search(text.strip()))


def agreed(words: list[Word], before: list[Word]) -> int:
    """지난번에 받아쓴 것과 똑같은 앞쪽 낱말의 수. 두 번 똑같이 들린 말은 더 바뀌지 않는 것으로 본다."""
    count = 0
    for (now, *_), (then, *_) in zip(words, before):
        if now.strip(".,!?") != then.strip(".,!?"):
            break
        count += 1
    return count


def order_end(words: list[Word], before: list[Word]) -> int:
    """아직 이어지는 말에서 이미 끝난 지시가 앞의 몇 낱말인가. 없으면 0.

    뒷말이 앞의 지시를 뒤집을 수 있거나, 되돌리기 어려운 일이면 말을 다 들을 때까지 기다린다."""
    ends = [n for n in range(1, len(words)) if ORDER.search(words[n - 1][0])]
    if not ends or GRAVE.search(_text(words)) or any(TURN.match(words[n][0]) for n in ends):
        return 0
    if len("".join(word for word, *_ in words[ends[-1]:])) < 2:  # 뒷말이 무엇인지 아직 모른다
        ends.pop()
    same = agreed(words, before)
    return max((n for n in ends if n <= same), default=0)


def _text(words: list[Word]) -> str:
    return " ".join(word for word, *_ in words)


def calmest(sound: np.ndarray, after: float, until: float) -> int:
    """두 낱말 사이에서 가장 조용한 곳(몇 번째 값인지). 받아쓴 시각은 조금 어긋나므로 앞뒤로 0.08초씩 더 본다."""
    step = RATE // 100
    first, last = max(0, int((after - 0.08) * 100)), min(len(sound) // step, int((until + 0.08) * 100) + 1)
    if last - first < 2:
        return min(len(sound), int((after + until) / 2 * RATE))
    loud = np.square(sound[first * step:last * step]).reshape(-1, step).mean(axis=1)
    return (first + int(np.argmin(loud))) * step + step // 2


class Segmenter:
    """소리 크기로 말이 시작되고 끝나는 곳을 찾는다. 기준은 주변 소음에 맞춰 움직인다."""

    def __init__(self, silence: float = 0.5, longest: float = 15.0):
        self.end_blocks = round(silence * RATE / BLOCK)
        self.max_blocks = round(longest * RATE / BLOCK)
        self.floor = 0.003
        self.before: deque[np.ndarray] = deque(maxlen=10)  # 첫 음절이 잘리지 않게 앞 0.3초를 남겨 둔다
        self.recent: deque[bool] = deque(maxlen=5)
        self.speech: list[np.ndarray] = []
        self.levels: list[float] = []
        self.quiet = 0

    @property
    def left(self) -> int:
        """돌려준 토막 뒤에 이어지는, 아직 돌려주지 않은 소리의 길이."""
        return len(self.speech) * BLOCK

    def take(self) -> None:
        """지금까지의 말을 끝난 것으로 치고 처음부터 다시 듣는다."""
        self.speech, self.levels, self.quiet = [], [], 0
        self.before.clear()
        self.recent.clear()

    def drop(self, length: int) -> None:
        """앞부분을 이미 따로 썼으므로 뗀다. 30 ms가 안 되는 나머지는 남는다."""
        count = min(length // BLOCK, len(self.speech) - 1)
        self.speech, self.levels = self.speech[count:], self.levels[count:]
        self.quiet = min(self.quiet, len(self.speech))

    def feed(self, block: np.ndarray) -> np.ndarray | None:
        """소리 30 ms를 넣는다. 말 한 토막이 끝났으면 그 소리를 돌려준다."""
        level = float(np.sqrt(np.mean(block**2)))
        loud = level > max(self.floor * 3, 0.008)
        if not self.speech:
            if not loud:
                self.floor = 0.95 * self.floor + 0.05 * level
            self.before.append(block)
            self.recent.append(loud)
            if sum(self.recent) >= 3:
                self.speech, self.quiet = list(self.before), 0
                self.levels = [float("inf")] * len(self.speech)
            return None
        self.speech.append(block)
        self.levels.append(level)
        self.quiet = 0 if loud else self.quiet + 1
        if self.quiet < self.end_blocks and len(self.speech) < self.max_blocks:
            return None
        cut = len(self.speech)
        if self.quiet < self.end_blocks:  # 말이 이어지는 중이다. 낱말이 잘리지 않게 뒤쪽에서 가장 조용한 곳을 자른다
            first = cut * 3 // 5
            cut = first + 2 + int(np.argmin(np.convolve(self.levels[first:], np.ones(4), "valid")))
        done = np.concatenate(self.speech[:cut])
        self.speech, self.levels = self.speech[cut:], self.levels[cut:]
        self.quiet = min(self.quiet, len(self.speech))
        self.before.clear()
        self.recent.clear()
        return done


class Voice:
    def __init__(self, post: Callable[..., None], transcribe: Callable[[np.ndarray], str] | None = None,
                 echo: Callable[[], bool] = lambda: False, ahead: Callable[[np.ndarray], list[Word]] | None = None):
        self._post = post
        self._ahead = ahead or getattr(transcribe, "ahead", None)  # 말하는 도중에 받아쓰기. 빠른 모델에만 있다
        self._echo = echo  # LivePilot이 소리로 답하는 중인가. 그 소리를 사용자의 지시로 들으면 안 된다
        self._transcribe = transcribe
        self._blocks: queue.Queue = queue.Queue()
        self._closed = threading.Event()
        self._stream = None
        self._others: list[Callable[[np.ndarray], None]] = []  # 같은 소리를 함께 듣는 곳

    def start(self) -> "Voice":
        import sounddevice

        if not microphone():
            raise RuntimeError(t("쓸 수 있는 마이크가 없습니다. 마이크를 꽂고 패널의 마이크 단추를 다시 눌러 주세요. 이미 꽂혀 있다면 Windows 설정의 시스템 > 소리 > "
                                 "입력에서 그 마이크를 골라 주세요."))
        if self._transcribe is None:
            self._transcribe, self._ahead = _load_whisper(), _word_writer()
        self._stream = sounddevice.InputStream(
            samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK,
            callback=lambda data, frames, at, status: self.hear(data[:, 0].copy()))
        self._stream.start()
        threading.Thread(target=self.listen, name="voice", daemon=True).start()
        return self

    def close(self) -> None:
        self._closed.set()
        self._blocks.put(None)
        if self._stream:
            self._stream.close()

    def hear(self, block: np.ndarray) -> None:
        echo = self._echo()  # 받아쓰느라 한참 뒤에 꺼내 보더라도, 소리가 난 때를 기준으로 가린다
        self._blocks.put((block, echo))
        if self._others and not echo:
            for give in list(self._others):
                give(block)

    def share(self, give: Callable[[np.ndarray], None], stop: threading.Event) -> None:
        """`stop`까지, 또는 음성 입력을 끌 때까지 마이크 소리를 `give`에도 넘긴다."""
        self._others.append(give)
        try:
            while not stop.wait(0.1):
                if self._closed.is_set():
                    raise OSError("the user turned the microphone off")
        finally:
            self._others.remove(give)

    def _next(self) -> tuple[np.ndarray, bool] | None:
        """다음 소리와, 그때 LivePilot이 말하고 있었는지. 더 들을 것이 없으면 None."""
        try:
            return self._blocks.get(timeout=GONE if self._stream else None)
        except queue.Empty:
            if not self._closed.is_set():
                self._post("silent", voice=self, text=t("마이크에서 소리가 더 들어오지 않아 음성 입력을 껐습니다. 마이크를 확인하고 마이크 단추를 다시 눌러 주세요."))
            return None

    def listen(self) -> None:
        segmenter, echoed, failing = Segmenter(), False, False
        self._clock = 0  # 지금까지 들은 길이
        self._ended = -RATE * 60  # 마지막으로 보낸 말이 끝난 때
        self._pace = 0.0  # 말하는 도중에 받아써 보는 간격(초). 느린 그래픽카드에서는 길어진다
        self._fresh()
        while (heard := self._next()) is not None and not self._closed.is_set():
            block, echo = heard
            self._clock += len(block)
            try:
                echoed = self._take_in(segmenter, block, echoed or echo)
                failing = failing and bool(segmenter.speech)
            except Exception as error:  # 한 번 받아쓰지 못했다고 듣기를 그만두면, 켜져 있는 줄 알고 말하게 된다
                log.exception("받아쓰지 못했습니다")
                if not failing and not self._closed.is_set():
                    self._post("error", text=t("말을 글로 바꾸지 못했습니다. 다시 말해 주세요. ({})", str(error)[:200]))
                failing = True
                segmenter.take()
                self._fresh()

    def _take_in(self, segmenter: Segmenter, block: np.ndarray, echoed: bool) -> bool:
        """소리 한 조각을 듣는다. 지금 듣고 있는 토막에 LivePilot의 목소리가 섞였는지를 돌려준다."""
        speech = segmenter.feed(block)
        if speech is None:
            if self._ahead and segmenter.speech:
                self._look_ahead(segmenter, echoed)
            return echoed and bool(segmenter.speech)
        rest = speech[self._sent:]
        text = self._transcribe(rest).strip() if len(rest) else ""
        if text and not self._closed.is_set() and (is_stop(text) or not echoed) and not (is_stop(text) and self._halted):
            self._say(text, len(rest) + segmenter.left, segmenter.left)
        over = max(0, self._sent - len(speech))
        self._fresh()
        self._sent = over
        return echoed and bool(segmenter.speech)

    def _fresh(self) -> None:
        self._sent = self._looked = 0  # 지금 듣는 토막에서 이미 보낸 길이와, 마지막으로 받아써 본 때의 길이
        self._before: list[Word] = []
        self._halted = self._rested = False  # 멈추라는 말을 이미 전했는가, 이번에 쉬는 동안 이미 받아써 봤는가
        self._same_since = self._clock  # 받아쓴 말이 이때부터 그대로다

    def _say(self, text: str, start: int, end: int) -> None:
        """`start`와 `end`는 그 말이 지금부터 얼마나 앞에서 시작하고 끝났는가."""
        more = self._clock - start - self._ended < SAME_BREATH * RATE
        self._ended = self._clock - end
        self._post("heard", text=text, stop=is_stop(text), more=more and not is_stop(text))

    def _look_ahead(self, segmenter: Segmenter, echoed: bool) -> None:
        """아직 끝나지 않은 말을 받아써 보고, 먼저 할 수 있는 것은 바로 보낸다."""
        self._rested = self._rested and segmenter.quiet > 0
        resting = segmenter.quiet >= round(REST * RATE / BLOCK) and not self._rested
        if not resting and segmenter.left - self._looked < max(EVERY, self._pace) * RATE or self._blocks.qsize() > 10:
            return
        self._looked, self._rested = segmenter.left, resting or self._rested
        speech, started = np.concatenate(segmenter.speech)[self._sent:], time.perf_counter()
        words = self._ahead(speech)
        # 받아쓰는 데 걸린 시간보다 자주 하면 소리가 밀려, 정작 말이 끝났을 때 바로 받아쓰지 못한다
        self._pace = min(1.0, 1.5 * (time.perf_counter() - started))
        text, same = _text(words), agreed(words, self._before) == len(words) == len(self._before)
        if not same:
            self._same_since = self._clock
        still = (self._clock - self._same_since) / RATE if same and text else 0.0  # 말이 이만큼(초) 더 나오지 않았다
        over = still >= HUSH[0 if FINISHED.search(text) else 1]  # 옆에서 나는 소리 때문에 조용해지지 않아도 말은 끝났다
        if is_stop(text):
            if (resting or same) and not self._halted:  # "그만큼"의 앞부분일 수도 있어, 멈추기만 하고 뒷말은 계속 듣는다
                self._halted = True
                self._post("heard", text=text, stop=True, more=False)
        elif echoed or self._closed.is_set():
            pass
        elif resting and FINISHED.search(text) or over:
            self._say(text, len(speech), max(segmenter.quiet * BLOCK, round(still * RATE)))
            segmenter.take()
            self._fresh()
            return
        elif count := order_end(words, self._before):
            cut = calmest(speech, words[count - 1][2], words[count][1])
            self._say(_text(words[:count]), len(speech), len(speech) - cut)
            self._sent, words, self._same_since = self._sent + cut, [], self._clock
        self._before = words

_model, _loading = None, threading.Lock()
_picked = _held = ""  # 사용자가 고른 모델과, 지금 올라와 있는 모델을 부를 때 골라 두었던 모델. 비어 있으면 알아서 고른다


def use(model: str) -> None:
    """다음부터 이 Whisper 모델을 쓴다. 빈 글이면 이 PC에 맞는 것을 알아서 고른다."""
    global _picked
    _picked = model


def prepare() -> None:
    """마이크를 켜자마자 들을 수 있게 모델을 미리 올려 둔다. 마이크는 열지 않는다. 내려받아야 하는 모델이면 켤 때까지 둔다."""
    import sounddevice  # noqa: F401  불러오는 데 1초쯤 걸린다

    whisper(fetch=False)


def _kept(name: str) -> bool:
    """이 PC에 이미 받아 둔 모델인가."""
    from faster_whisper import download_model

    try:
        return bool(download_model(name, local_files_only=True))
    except (OSError, ValueError):
        return False


def whisper(fetch: bool = True):
    """음성 인식 모델. 음성 입력과 영상 분석이 하나를 함께 쓴다. `fetch`를 끄면 내려받아야 할 때 None을 돌려준다."""
    global _model, _held
    with _loading:
        picked = _picked
        if _model is None or _held != picked:
            if not fetch and not any(map(_kept, [picked] if picked else [BIG, MODEL])):
                return None
            model = _on_card()
            if not model and not fetch and not _kept(picked or MODEL):
                return None
            _model, _held = model or _on_cpu(), picked  # 내려받다 실패하면 다음에 다시 시도한다
        return _model


class _Card:
    """그래픽카드의 모델. 쓰는 도중 카드가 멈추면(메모리 부족 등) 그 자리부터 CPU의 모델로 이어 간다."""

    def __init__(self, model):
        self._model, self._spare, self._lock = model, None, threading.Lock()

    @property
    def quick(self) -> bool:
        """말하는 도중에 되풀이해 받아쓸 만큼 빠른가."""
        return self._spare is None

    def _on_cpu(self, error: RuntimeError):
        with self._lock:
            if self._spare is None:
                log.warning("그래픽카드로 받아쓰다 멈춰 CPU로 바꿉니다: %s", error)
                self._model = self._spare = _on_cpu()
            return self._spare

    def detect_language(self, sound: np.ndarray):
        try:
            return self._model.detect_language(sound)
        except RuntimeError as error:
            return self._on_cpu(error).detect_language(sound)

    def transcribe(self, sound: np.ndarray, **how):
        try:
            parts, about = self._model.transcribe(sound, **how)
        except RuntimeError as error:
            return self._on_cpu(error).transcribe(sound, **how)

        def each():
            last = 0.0
            try:
                for part in parts:
                    yield part
                    last = part.end
            except RuntimeError as error:
                for part in self._on_cpu(error).transcribe(sound, **how)[0]:
                    if part.start >= last:
                        yield part

        return each(), about


def _on_card():
    """그래픽카드에서 도는 큰 모델. 하나라도 갖춰지지 않았으면 None."""
    if "LIVEPILOT_WHISPER" in os.environ and not _picked:  # 사용자가 CPU에서 쓸 모델을 정해 두었다
        return None
    try:
        for name in ("cublas", "cudnn"):  # pip로 설치한 NVIDIA 계산 파일이 있는 곳을 알려 준다
            folder = os.path.join(next(iter(importlib.util.find_spec(f"nvidia.{name}").submodule_search_locations)), "bin")
            os.add_dll_directory(folder)
            os.environ["PATH"] = folder + os.pathsep + os.environ["PATH"]
        from faster_whisper import WhisperModel

        model = WhisperModel(_picked or BIG, device="cuda", compute_type="float16", local_files_only=True)
        list(model.transcribe(np.zeros(RATE, np.float32), language=LANGUAGE)[0])  # 정말 도는지 보고, 첫 말이 늦지 않게 데워 둔다
        return _Card(model)
    except Exception as error:
        log.info("그래픽카드로 받아쓰지 않습니다: %s", error)
        return None


def _on_cpu():
    from faster_whisper import WhisperModel

    name, how = _picked or MODEL, {"device": "cpu", "compute_type": "int8", "cpu_threads": 4, "num_workers": LANES}
    try:  # 이미 받아 둔 모델이 있으면 인터넷에 접속하지 않는다
        return WhisperModel(name, local_files_only=True, **how)
    except (OSError, ValueError):
        return WhisperModel(name, **how)


def _load_whisper() -> Callable[[np.ndarray], str]:
    model = whisper()

    def transcribe(audio: np.ndarray) -> str:
        parts, _ = model.transcribe(audio, language=LANGUAGE, beam_size=1, vad_filter=True,
                                    condition_on_previous_text=False)
        return " ".join(filter(None, map(trusted, parts)))

    return transcribe


def write_words(model, sound: np.ndarray, language: str) -> tuple[list[Word], float]:
    """낱말마다 시각을 붙여 받아쓰고, 가장 못 미더운 토막의 확신(0에 가까울수록 확실)을 함께 돌려준다. 빠르지 않은 모델이면
    아무것도 하지 않는다."""
    if not getattr(model, "quick", False):
        return [], 0.0
    parts, _ = model.transcribe(sound, language=language, beam_size=1, vad_filter=True, temperature=0.0,
                                max_new_tokens=100, condition_on_previous_text=False, word_timestamps=True)
    kept = [part for part in parts if trusted(part)]
    return ([(word.word.strip(), word.start, word.end) for part in kept for word in part.words or []],
            min((part.avg_logprob for part in kept), default=0.0))


def _word_writer() -> Callable[[np.ndarray], list[Word]] | None:
    model = whisper()
    return (lambda sound: write_words(model, sound, LANGUAGE)[0]) if getattr(model, "quick", False) else None
