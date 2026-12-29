"""웃음, 음악, 사이렌처럼 들리는 소리의 종류를 알아듣는다. 소리는 이 PC에서만 살피고 저장하지 않는다.

모델은 샤오미가 공개한 CED-Small이다(Apache 2.0, 약 22 MB). 소리 527가지에 0에서 1까지 점수를 매기는데, 이름이 너무 잘게
나뉘어 있어 쓸모 있는 갈래로 묶어 쓴다. 저절로 내려받지 않는다. 받아 두지 않았으면 이 기능만 빠진다.
"""

from __future__ import annotations

import importlib.util
import json
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

RATE = 16000
WINDOW, HOP = 2 * RATE, RATE // 4  # 지난 2초를 0.25초마다 다시 듣는다. 1초씩 들으면 더 자주 틀린다
LIKELY, SURE = 0.25, 0.6  # 점수가 이만큼이면 두 번 이어질 때, 확실하면 한 번에 그 소리로 친다
COMMON = ("music", "vehicle")  # 엉뚱한 소리에도 점수를 잘 받는 갈래. 기준을 `STRICT`배로 높인다
STRICT = 1.6
GONE = 6  # 이만큼 이어서 들리지 않으면 끝난 것으로 본다. 그 뒤에 또 들리면 새로 시작된 것이다
DROP, RISE, REST = 0.3, 3.0, 8  # 끝나지 않았어도 점수가 가장 높던 때의 DROP배 아래로 떨어졌다가 RISE배 넘게 오르면 새로 난 것이다
SILENT = 0.002
REPO, REVISION = "mispeech/ced-small", "06bb40c5ec089e96867ebc5246be02441f4a71e4"
MISSING = ("Kinds of sound cannot be told apart yet: the sound model is not on this PC. The guide of LivePilot (docs/guide.md) "
           "has the one command that downloads it (22 MB).")  # python -m livepilot.kinds
KINDS = {  # 모델에게 보이는 이름과, 거기에 묶은 소리들
    "applause": "Clapping, Applause",
    "cheering": "Cheering, Whoop",
    "laughter": "Laughter, Baby laughter, Giggle, Snicker, Belly laugh, Chuckle",
    "crying": "Crying, Baby cry, Whimper, Wail",
    "shouting": "Screaming, Shout, Yell, Bellow, Children shouting",
    "cough": "Cough, Throat clearing",
    "sneeze": "Sneeze",
    "snoring": "Snoring",
    "music": "Music, Singing, Musical instrument",
    "whistling": "Whistling, Whistle",
    "siren": "Siren, Police car (siren), Ambulance (siren), Fire engine, Civil defense siren, Emergency vehicle",
    "alarm": "Alarm, Alarm clock, Smoke detector, Fire alarm, Buzzer, Beep, Reversing beeps, Car alarm",
    "phone": "Telephone, Telephone bell ringing, Ringtone",
    "doorbell": "Doorbell, Ding-dong",
    "horn": "Vehicle horn, Toot, Air horn, Train horn, Foghorn",
    "bell": "Bell, Church bell, Change ringing (campanology), Bicycle bell, Jingle bell, Chime",
    "knock": "Knock",
    "glass": "Breaking, Shatter, Glass, Chink, Smash",
    "explosion": "Explosion, Gunshot, Machine gun, Fusillade, Artillery fire, Cap gun, Fireworks, Firecracker, Burst, Boom",
    "thunder": "Thunderstorm, Thunder",
    "rain": "Rain, Raindrop, Rain on surface",
    "wind": "Wind, Wind noise (microphone)",
    "water": "Water, Water tap, Pour, Stream, Splash, Waterfall, Ocean, Waves",
    "dog": "Dog, Bark, Yip, Howl, Bow-wow, Growling",
    "cat": "Cat, Purr, Meow, Caterwaul",
    "bird": "Bird, Bird vocalization, Chirp, Crowing, Crow, Squawk",
    "vehicle": "Vehicle, Motor vehicle (road), Car, Truck, Bus, Motorcycle, Engine, Idling, Accelerating",
    "train": "Train, Rail transport, Subway",
    "aircraft": "Aircraft, Jet engine, Propeller, Helicopter, Fixed-wing aircraft",
    "machine": "Vacuum cleaner, Power tool, Drill, Chainsaw, Jackhammer, Blender, Hair dryer, Sewing machine, Lawn mower",
    "typing": "Typing, Computer keyboard, Typewriter",
    "footsteps": "Walk, Run",
}


def find() -> tuple[Path, Path] | None:
    """받아 둔 모델과 이름표의 자리. 인터넷에는 묻지 않는다."""
    if not all(importlib.util.find_spec(name) for name in ("onnxruntime", "huggingface_hub")):
        return None
    from huggingface_hub import try_to_load_from_cache

    found = [try_to_load_from_cache(REPO, name, revision=REVISION) for name in ("model.onnx", "config.json")]
    return (Path(found[0]), Path(found[1])) if all(isinstance(each, str) for each in found) else None


class Judge:
    """소리 한 토막에 갈래마다 0에서 1까지 점수를 매긴다. 여러 스레드에서 함께 써도 된다."""

    names = tuple(KINDS)

    def __init__(self, model: Path, labels: Path):
        import onnxruntime

        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 2
        self._session = onnxruntime.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])
        known = json.loads(labels.read_text(encoding="utf-8"))["id2label"]
        number = {name: int(n) for n, name in known.items()}
        self._groups = [[number[name] for name in names.split(", ")] for names in KINDS.values()]

    def __call__(self, sound: np.ndarray) -> np.ndarray:
        sound = sound * min(30.0, 0.5 / max(float(np.abs(sound).max()), 1e-6))  # 작게 틀어 둔 소리도 알아듣게 키운다
        scores = self._session.run(None, {"waveform": sound.astype(np.float32)[None]})[0][0]
        return np.array([scores[group].max() for group in self._groups])


class Kinds:
    """이어지는 소리를 넣으면 새로 시작된 소리의 갈래를 알려 준다. `wanted`를 주면 그것만 알린다."""

    def __init__(self, judge: Callable[[np.ndarray], np.ndarray], wanted: str = ""):
        if wanted and wanted not in KINDS:
            raise ValueError(f"Unknown kind of sound: {wanted}. It knows {', '.join(KINDS)}.")
        self._judge, self._wanted = judge, wanted
        strict = np.array([STRICT if name in COMMON else 1.0 for name in KINDS])
        self._likely, self._sure = LIKELY * strict, np.minimum(SURE * strict, 0.9)
        self._heard, self._fresh = np.zeros(WINDOW, np.float32), 0
        self._run, self._low = np.zeros(len(KINDS), int), np.zeros(len(KINDS), int)
        self._inside = self._begun = np.zeros(len(KINDS), bool)
        self._top, self._floor, self._since = np.zeros(len(KINDS)), np.ones(len(KINDS)), np.zeros(len(KINDS), int)

    def feed(self, block: np.ndarray) -> list[str]:
        self._heard = np.concatenate([self._heard, block])[-WINDOW:]
        self._fresh += len(block)
        if self._fresh < HOP:
            return []
        self._fresh = 0
        scores = self._judge(self._heard) if np.abs(self._heard).max() > SILENT else np.zeros(len(KINDS))
        return self.step(scores)[0] + self.again(scores)

    def step(self, scores: np.ndarray, gone: int = GONE) -> tuple[list[str], list[str]]:
        """점수 한 번을 더한다. 막 시작된 갈래와 막 끝난 갈래."""
        self._run = np.where(scores >= self._likely, self._run + 1, 0)
        self._low = np.where(scores < 0.6 * self._likely, self._low + 1, 0)
        begun = ~self._inside & ((self._run >= 2) | (scores >= self._sure))
        ended = self._inside & (self._low >= gone)
        self._inside, self._begun = (self._inside | begun) & ~ended, begun
        return self._names(begun), self._names(ended)

    def again(self, scores: np.ndarray) -> list[str]:
        """이어지던 소리가 잦아들었다가 다시 커진 갈래. 청중의 웃음처럼 완전히 그치기 전에 또 터지는 소리다. `step` 뒤에 부른다."""
        self._since += 1
        new = (self._inside & ~self._begun & ((self._run >= 2) | (scores >= self._sure)) & (self._since >= REST)
               & (self._floor < DROP * self._top) & (scores > RISE * self._floor))
        first = self._begun | new
        higher = first | (scores > self._top)
        self._top = np.where(higher, scores, self._top)
        self._floor = np.where(higher, 1.0, np.minimum(self._floor, scores))
        self._since[first] = 0
        return self._names(new)

    def _names(self, which: np.ndarray) -> list[str]:
        return [name for name, true in zip(KINDS, which) if true and self._wanted in ("", name)]


def spans(judge: Callable[[np.ndarray], np.ndarray], sound: np.ndarray, check: Callable[[], None]) -> list[tuple[float, float, str]]:
    """소리 전체에서 갈래마다 언제부터 언제까지 들리는지. 1초마다 2초씩 듣는다."""
    def score(at: int) -> np.ndarray:
        check()
        part = sound[at:at + WINDOW]
        return judge(part) if len(part) and np.abs(part).max() > SILENT else np.zeros(len(KINDS))

    whole, ears, began = len(sound) / RATE, Kinds(judge), {}
    with ThreadPoolExecutor(4) as pool:
        scores = list(pool.map(score, range(0, max(len(sound) - RATE, 1), RATE)))
    found = []
    for at, each in enumerate(scores):
        begun, ended = ears.step(each, gone=2)
        began |= dict.fromkeys(begun, float(at))
        found += [(began.pop(name), at - 1.0, name) for name in ended]
    return sorted(found + [(at, whole, name) for name, at in began.items()])


_judge: Judge | None = None
_loading = threading.Lock()


def judge() -> Judge | None:
    """모델을 한 번만 읽어 함께 쓴다. 받아 두지 않았으면 None."""
    global _judge
    with _loading:
        if _judge is None and (found := find()):
            _judge = Judge(*found)
        return _judge

def download() -> None:
    from huggingface_hub import hf_hub_download

    for name in ("model.onnx", "config.json"):
        print(hf_hub_download(REPO, name, revision=REVISION))


if __name__ == "__main__":
    download()
