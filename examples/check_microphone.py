"""마이크 시험. 화면에 나오는 대로 박수를 치고 말하면, LivePilot이 얼마나 빨리 맞게 알아듣는지 잰다.

마이크는 '시작'을 누른 뒤 끝날 때까지만 켜진다. 소리는 저장하지 않고, 들은 글과 숫자만 logs 폴더에 남긴다.
말한 지시를 실제로 실행하지는 않는다.

    python examples/check_microphone.py
"""

from __future__ import annotations

import json
import sys
import threading
import time
import tkinter as tk
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).parent.parent))
from livepilot import config, kinds, voice, win  # noqa: E402
from livepilot.snap import Listener  # noqa: E402

BACK, CARD, TEXT, MUTED, GOOD, WARN = "#16181d", "#23262e", "#e8eaed", "#8b919c", "#7bd88f", "#f0b429"
FONT = "Malgun Gothic"
READY = 2.5  # 단계마다 읽고 준비할 시간(초)
STEPS = [  # 이름, 할 일, 시간(초)
    ("quiet", "아무 소리도 내지 말고 잠깐 기다려 주세요", 3),
    ("claps", "박수를 1초에 한 번씩, 모두 5번 쳐 주세요", 8),
    ("snaps", "손가락을 1초에 한 번씩, 모두 5번 튕겨 주세요", 8),
    ("laugh", "하하하 하고 소리 내어 웃어 주세요", 5),
    ("order", "이렇게 말해 주세요\n“메모장 열어 줘 그리고 안녕이라고 써 줘”", 8),
    ("stop", "이렇게 말해 주세요\n“멈춰”", 5),
]


class Session:
    """마이크 하나를 LivePilot과 똑같은 길로 듣고, 언제 무엇을 알아들었는지 적는다."""

    def __init__(self, voice_type=voice.Voice):
        self.heard: list[tuple[float, str, bool]] = []  # 때, 글, 멈춤 지시인가
        self.kinds: list[tuple[float, str]] = []
        self.levels: list[tuple[float, float]] = []  # 0.03초마다의 소리 크기. 저장하지 않는다
        self.spans: dict[str, tuple[float, float]] = {}
        judge = kinds.judge()
        self._ear = kinds.Kinds(judge).feed if judge else None
        self.voice = voice_type(self._post).start()
        self.claps = Listener(self.voice.share)
        self._others = Listener(self.voice.share, self._listen)

    def _post(self, kind: str, text: str, stop: bool, **_) -> None:
        self.heard.append((time.perf_counter(), text, stop))

    def _listen(self, block: np.ndarray) -> bool:
        now = time.perf_counter()
        self.levels.append((now, float(np.sqrt(np.mean(block**2)))))
        self.kinds += [(now, name) for name in (self._ear(block) if self._ear else [])]
        return False

    def close(self) -> None:
        for listener in (self.claps, self._others):
            listener.close()
        self.voice.close()

    def during(self, step: str, items: list, late: float = 0.0) -> list:
        """그 단계 동안 있었던 일. 늦게 도착하는 것은 `late`초까지 그 단계의 것으로 본다."""
        begin, end = self.spans[step]
        return [each for each in items if begin <= (each if isinstance(each, float) else each[0]) < end + late]

    def report(self) -> dict:
        noise = float(np.median([level for _, level in self.during("quiet", self.levels)] or [0]))
        loud = max(4 * noise, 0.01)
        found = {"noise": round(noise, 5), "loudest": {}, "kinds": {}}
        for step in self.spans:
            levels = self.during(step, self.levels)
            found["loudest"][step] = round(max((level for _, level in levels), default=0), 4)
            found["kinds"][step] = [name for _, name in self.during(step, self.kinds, 1)]
        for step in ("claps", "snaps"):
            hits = self.during(step, list(self.claps.heard))
            delays = [at - max((one for one in self.levels if at - 0.3 < one[0] <= at), key=lambda one: one[1])[0] for at in hits]
            found[step] = {"heard": len(hits), "delays": [round(delay, 3) for delay in delays]}
        found["false claps"] = {step: len(self.during(step, list(self.claps.heard))) for step in ("quiet", "laugh", "order", "stop")}
        for step in ("order", "stop"):
            speech = [at for at, level in self.during(step, self.levels) if level > loud]
            found[step] = [{"text": text, "stop": stop, "after the end": round(at - speech[-1], 2) if speech else None}
                           for at, text, stop in self.during(step, self.heard, READY)]
        return found


def summary(found: dict) -> list[tuple[bool, str]]:
    """결과를 사람이 읽을 말로."""
    lines = []
    for step, name in (("claps", "박수"), ("snaps", "손가락 소리")):
        count, delays = found[step]["heard"], found[step]["delays"]
        fast = f", 약 {np.median(delays):.2f}초 뒤" if delays else ""
        lines.append((count == 5, f"{name}: 5번 가운데 {count}번으로 들음{fast}"))
    laughed = "laughter" in found["kinds"]["laugh"]
    lines.append((laughed, "웃음: " + ("알아들음" if laughed else "알아듣지 못함")))
    for step, name in (("order", "지시"), ("stop", "멈춰")):
        said = found[step]
        fine = any(each["stop"] for each in said) if step == "stop" else len(said) >= 2
        def when(each):
            gap = each["after the end"]
            return "" if gap is None else f" (말이 끝나기 {-gap:.1f}초 전)" if gap < 0 else f" (말이 끝나고 {gap:.1f}초 뒤)"
        lines.append((fine, f"{name}: " + (" / ".join(f"“{each['text']}”{when(each)}" for each in said) or "알아듣지 못함")))
    if wrong := sum(found["false claps"].values()):
        lines.append((False, f"박수가 아닌 소리를 박수로 들음: {wrong}번"))
    return lines


class Window:
    def __init__(self, root: tk.Tk, make=Session, find=voice.microphone):
        self.root, self._make, self._find = root, make, find
        self.session = self.found = None
        self._name, self._looking, self._problem = None, False, ""
        scale = root.winfo_fpixels("1i") / 96
        px = self._px = lambda size: round(size * scale)
        root.title("마이크 시험")
        root.configure(bg=BACK, padx=px(24), pady=px(18))
        root.attributes("-topmost", True)
        self.small = tk.Label(root, bg=BACK, fg=MUTED, font=(FONT, 10), anchor="w")
        self.small.pack(fill="x")
        self.big = tk.Label(root, bg=BACK, fg=TEXT, font=(FONT, 16, "bold"), justify="left", anchor="w", wraplength=px(560))
        self.big.pack(fill="x", pady=(px(8), px(12)))
        self.meter = tk.Canvas(root, height=px(14), width=px(560), bg=CARD, highlightthickness=0)
        self.meter.pack(fill="x")
        self.lines = tk.Frame(root, bg=BACK)
        self.lines.pack(fill="both", expand=True, pady=(px(12), 0))
        self.button = tk.Button(root, relief="flat", bd=0, bg=GOOD, fg=BACK, font=(FONT, 11, "bold"), padx=px(18), pady=px(6),
                                disabledforeground=MUTED)
        self.button.pack(anchor="e", pady=(px(14), 0))
        width, height = px(608), px(430)
        root.geometry(f"{width}x{height}+{(root.winfo_screenwidth() - width) // 2}+{(root.winfo_screenheight() - height) // 3}")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self._wait()

    def _show(self, small: str, big: str) -> None:
        self.small.configure(text=small)
        self.big.configure(text=big)

    def _set(self, text: str, command=None) -> None:
        self.button.configure(text=text, command=command or (lambda: None), state="normal" if command else "disabled",
                              bg=GOOD if command else CARD)

    # ------------------------------------------------------------ 마이크 기다리기

    def _wait(self) -> None:
        """마이크가 꽂힐 때까지 2초마다 찾아본다. 아직 듣지는 않는다."""
        if self.session or self.found:
            return

        def look():
            self._name = self._find()
            self._looking = False

        if self._name:
            self._show(f"마이크: {self._name}", "마이크를 찾았습니다. 준비되면 시작을 눌러 주세요.")
            self._set("시작", self.start)
        else:
            self._show("마이크를 찾는 중", "마이크를 꽂아 주세요. 꽂으면 바로 알아챕니다.")
            self._set("시작")
        if not self._looking:
            self._looking = True
            threading.Thread(target=look, daemon=True).start()
        self._timer = self.root.after(2000 if self._name is not None else 300, self._wait)

    # ------------------------------------------------------------ 시험

    def start(self) -> None:
        self.root.after_cancel(self._timer)
        self._show(f"마이크: {self._name}", "말을 알아듣는 모델을 준비하고 있습니다...")
        self._set("준비 중")

        def work():
            while self._looking:  # 찾는 중에 열면 막 연 마이크가 도로 닫힌다
                time.sleep(0.02)
            try:
                self.session = self._make()
            except Exception as error:
                self._problem = str(error)

        threading.Thread(target=work, daemon=True).start()
        self._opening()

    def _opening(self) -> None:
        if self._problem:
            self._show("시작하지 못했습니다", self._problem)
            self._set("닫기", self.close)
        elif self.session:
            self._set("그만하기", self.close)
            self._step(0)
        else:
            self.root.after(100, self._opening)

    def _step(self, number: int) -> None:
        if number == len(STEPS):
            self.root.after(int(READY * 1000), self._finish)
            self._show("끝", "결과를 정리하고 있습니다...")
            return
        name, text, seconds = STEPS[number]
        self._go(number, time.perf_counter() + READY, seconds)

    def _go(self, number: int, begin: float, seconds: float) -> None:
        """준비 시간에는 막대가 차오르고, 시작되면 들리는 소리 크기를 보인다."""
        if not self.session:
            return
        name, text, _ = STEPS[number]
        now, wide = time.perf_counter(), self.meter.winfo_width()
        self.meter.delete("all")
        if now < begin:
            self._show(f"{number + 1}/{len(STEPS)}  준비", text)
            self.meter.create_rectangle(0, 0, wide * (1 - (begin - now) / READY), 99, fill=WARN, width=0)
        elif now < begin + seconds:
            self.session.spans.setdefault(name, (begin, begin + seconds))
            self._show(f"{number + 1}/{len(STEPS)}  지금!  {begin + seconds - now:.0f}초 남음", text)
            level = self.session.levels[-1][1] if self.session.levels else 0
            self.meter.create_rectangle(0, 0, wide * min(1, (level / 0.3) ** 0.5), 99, fill=GOOD, width=0)
        else:
            self._step(number + 1)
            return
        self.root.after(40, self._go, number, begin, seconds)

    def _finish(self) -> None:
        if not self.session:
            return
        self.session.close()  # 여기서 마이크가 꺼진다
        self.found, self.session = self.session.report(), None
        config.LOG_DIR.mkdir(exist_ok=True)
        path = config.LOG_DIR / "microphone-check.json"
        path.write_text(json.dumps(self.found, ensure_ascii=False, indent=1), encoding="utf-8")
        self.meter.delete("all")
        self._show("마이크를 껐습니다. 소리는 저장하지 않았습니다.", "결과")
        for good, line in summary(self.found):
            tk.Label(self.lines, text=("✓  " if good else "·  ") + line, bg=BACK, fg=GOOD if good else TEXT, font=(FONT, 11),
                     justify="left", anchor="w", wraplength=self._px(560)).pack(fill="x", pady=self._px(2))
        self._set("닫기", self.close)

    def close(self) -> None:
        if self.session:
            self.session.close()
            self.session = None
        self.root.destroy()


def main() -> None:
    if problem := voice.missing():
        sys.exit(problem)
    win.set_dpi_aware()
    root = tk.Tk()
    window = Window(root)
    root.mainloop()
    print(json.dumps(window.found, ensure_ascii=False) if window.found else "끝까지 하지 않고 닫았습니다.")


if __name__ == "__main__":
    main()