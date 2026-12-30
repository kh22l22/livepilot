"""에이전트의 몸통: 끼어들기, 일시정지, 안전 확인, 실행.

모델과 주고받는 방법은 회사와 계정에 따라 고른다. `api.py`는 Claude API, `wires.py`는 ChatGPT와
Gemini와 공개 모델을 쓴다.
사용자가 끼어들면 진행 중인 응답과 동작을 그 자리에서 끊고, 어디까지 했는지와 새 지시를 함께 보낸다.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Any

from . import config, prompt, video, win
from .aside import Aside, describe
from .body import Body
from .eyes import Eyes
from .guard import ALLOW, Inspector, Verdict
from .guide import Lesson
from .hands import Hands, Interrupted, UserWatch
from .screen import Screen
from .teller import Teller
from .voice import is_stop
from .words import t

log = logging.getLogger(__name__)

SKIPPED = "Not executed: an earlier computer action in this turn failed."
CUT_OFF = "Not executed: the user interrupted before this action."
WASTE = 0.4  # 동작이 실패한 뒤 답변이 이만큼(초) 더 이어지면 끊고 바로 다시 판단하게 한다
RETURNED = ("The user took over the mouse or keyboard for a while and has now handed control back. The screen may have "
            "changed, and a few of their keystrokes may have landed where you were typing, so look at it before continuing.")
LOOKED = "The user clicked something on the screen in the meantime. This is how it looks now. Carry on with the task."
MORE = "(The user went on speaking. This adds to what they just said, unless it corrects that.) "
PASSIVE = {"screenshot", "zoom", "cursor_position", "wait", "wait_ready", "observe", "study_video",
           "narrate", "read_sheet", "list_files"}  # 마우스와 키보드를 건드리지 않는 동작
LANGUAGES = {"Korean": "한국어", "English": "영어", "Japanese": "일본어", "Chinese": "중국어", "Spanish": "스페인어",
             "French": "프랑스어", "German": "독일어"}
CONFIRM = ("허용", "이번 작업 동안 계속 허용", "거부")


class Declined(Exception):
    """사용자가 동작을 거부했다."""


class Agent:
    """공개 메서드는 어느 스레드에서 불러도 된다. `emit`은 에이전트 스레드에서 불린다."""

    def __init__(self, settings: config.Settings, screen: Screen, emit: Callable[..., None],
                 dodge: Callable[[int, int], None] = lambda x, y: None):
        self.settings, self.screen, self._emit = settings, screen, emit
        self.tier = config.find(settings.tier)
        self.hands = Hands(settings.glide)
        self.body = Body(screen, self.hands, Inspector(), dodge)
        self.watcher = UserWatch(self.hands, on_takeover=self._taken_over, on_look=self._look_again,
                                 on_stop=self.stop, on_hotkey=self.toggle)
        self.state = "idle"  # idle | running | paused | asking

        self.account = settings.account
        self.turns, self.spent = 0, 0.0  # 이번 작업에서 모델을 부른 횟수와 비용(달러)
        self.taught = 0  # 이번 작업에서 가르친 단계 수
        self._link: Any = None  # ApiLink나 WireLink
        self.eyes, self.teller = Eyes(self), Teller(self)
        self.aside: Aside | None = None  # 끊지 않고 말을 받아들일 수 있는 일이 도는 동안만 있다
        self._meanwhile = ""  # 그 일이 도는 동안 사용자가 한 말
        self._stale = True  # 새로 연결해야 하는가
        self._chosen: list[Callable[[], None]] = []  # 일하는 중에 바꾼 모델이나 계정. 그 일이 끝나면 적용한다
        self._linking = asyncio.Lock()
        self._warming: asyncio.Task | None = None
        self._inbox: list[str] = []
        self._murmurs: list[str] = []  # 하던 판단을 끊지 않고 다음 판단 때 전할 말
        self._said: list[str] = []  # 사용자가 이 대화에서 한 말
        self._last_report = ""
        self._unsaid = ""  # 다 했다는 보고를 하는 순간에 다른 말이 들려서, 아직 전하지 못한 그 보고
        self._allowed: set[str] = set()
        self._signals: set[str] = set()  # stop | pause | resume | steer | look
        self._why = ""  # 일시정지한 이유
        self._reply: asyncio.Future | None = None
        self._task: asyncio.Task | None = None
        self._submitted_at = 0.0
        self._log_file = None

        self._loop = asyncio.new_event_loop()
        self.wake = asyncio.Event()
        self._runner = threading.Thread(target=self._loop.run_forever, name="agent", daemon=True)

    # ------------------------------------------------------------ 밖에서 부르는 것

    def start(self) -> "Agent":
        self.screen.rest(True)
        self._runner.start()
        self.watcher.start()
        self._post(self._on_account, self.account)
        return self

    def close(self) -> None:
        if not self._runner.is_alive():
            return
        self.stop()
        self.watcher.close()
        try:
            asyncio.run_coroutine_threadsafe(self._shut_down(), self._loop).result(timeout=8)
        except Exception as error:
            log.warning("깨끗하게 닫지 못했습니다: %s", error)
        self._loop.call_soon_threadsafe(self._loop.stop)
        self._runner.join(timeout=2)

    def submit(self, text: str, more: bool = False, gentle: bool = False) -> None:
        """새 작업을 시키거나, 일하는 중이면 방향을 바꾼다. `more`면 방금 한 말에 이어서 한 말이다.

        `gentle`이면 하던 판단을 끊거나 멈춘 일을 다시 시작시키지 않고, 다음에 판단할 때 함께 전한다."""
        if text := text.strip():
            self._post(self._on_submit, text, more, gentle)

    def stop(self) -> None:
        self.hands.stop.set()  # 루프를 거치지 않고 지금 움직이는 손부터 멈춘다
        self._post(self._on_signal, "stop")

    def pause(self) -> None:
        self.hands.stop.set()
        self._post(self._on_signal, "pause")

    def _taken_over(self, how: str) -> None:
        self._why = how  # mouse | keyboard
        self.pause()

    def _look_again(self) -> None:
        self.hands.stop.set()
        self._post(self._on_signal, "look")

    def resume(self) -> None:
        self._post(self._on_signal, "resume")

    def toggle(self) -> None:
        """단축키: 쉬는 중이면 패널을 부르고, 일하는 중이면 일시정지하거나 이어간다."""
        if self.state == "idle":
            self._emit("summon")
        elif self.state == "paused":
            self.resume()
        else:
            self.pause()

    def answer(self, text: str) -> None:
        self._post(self._resolve, text)

    def set_tier(self, name: str) -> None:
        """다음 작업부터 적용된다. 모델이 바뀌면 대화를 이어 쓸 수 없어 요점만 넘긴다."""
        self._post(self._on_tier, config.find(name))

    def set_model(self, tier: str, account: str) -> None:
        """모델과 계정을 함께 바꾼다. 회사가 바뀌면 계정의 뜻도 달라지므로 따로 바꾸면 안 된다."""
        self._post(self._on_model, config.find(tier), account)

    def set_account(self, name: str) -> None:
        """다음 작업부터 적용된다. 같은 이름을 다시 주면 새로 연결한다(로그인한 직후에 쓴다)."""
        self._post(self._on_account, name)

    @property
    def sent_to(self) -> str:
        """화면과 글이 가는 곳. 허락을 구할 때 사실대로 알린다."""
        if self.tier.provider != "open":
            return t("{}로", config.PROVIDERS[self.tier.provider].label)
        if self.account == "api":
            return t("연결해 두신 서버로")
        return t("Ollama 클라우드로") if self.tier.model.endswith("cloud") else t("이 PC의 모델로만")

    def _post(self, function: Callable, *args) -> None:
        self._loop.call_soon_threadsafe(function, *args)

    # ------------------------------------------------------------ 신호 처리 (에이전트 스레드)

    def _on_submit(self, text: str, more: bool = False, gentle: bool = False) -> None:
        self.emit("user", text=text, gentle=gentle and self._task is not None)
        if self._task is None:
            text = MORE * more + text
            self._inbox = [*(each for each in self._inbox if each != text), text]  # 연결이 안 되어 남아 있던 지시일 수 있다
            self._submitted_at = time.perf_counter()
            self._task = self._loop.create_task(self._run())
        elif self.aside and self.state == "running" and not is_stop(text):
            self.aside.hear(text, more)
        elif gentle:
            self._murmurs.append(MORE * more + text)
        else:
            self.steer(text, more)

    def steer(self, text: str, more: bool = False) -> None:
        """하던 일을 끊고 새 말을 큰 모델에게 넘긴다."""
        self._inbox.append(MORE * more + text)
        self._on_signal("steer")

    def _on_signal(self, name: str) -> None:
        if self._task is None:
            return
        if name == "resume" and self.state != "paused":
            return
        if name == "stop":
            self.take_inbox()  # 멈추라고 하기 전에 한 말은 이제 하지 않는다
        if name != "resume":
            self.hands.stop.set()
        self._signals.add(name)
        self.wake.set()
        self._resolve(None)

    def _on_tier(self, tier: config.Tier) -> None:
        if self._task:  # 지금 바꾸면 새 모델이 앞에서 무엇을 했는지 모른 채 처음부터 다시 한다
            self._chosen.append(lambda: self._on_tier(tier))
            return
        self._stale = self._stale or tier.provider != self.tier.provider
        self.tier = tier

    def _on_model(self, tier: config.Tier, account: str) -> None:
        if self._task:
            self._chosen.append(lambda: self._on_model(tier, account))
            return
        same = (tier.provider, account) == (self.tier.provider, self.account)
        self._on_tier(tier)
        if not same or tier.provider != "claude":  # 같은 계정 안에서 모델만 바꾸면 대화를 이어 갈 수 있다
            self._on_account(account)

    def _on_account(self, name: str) -> None:
        if self._task:
            self._chosen.append(lambda: self._on_account(name))
            return
        self.account, self._stale = name, True
        if self._task is None:  # 첫 지시에 바로 움직이도록 미리 연결해 둔다
            self._warming = self._loop.create_task(self._warm())

    def _resolve(self, answer: str | None) -> None:
        if self._reply and not self._reply.done():
            self._reply.set_result(answer)

    def _take_signals(self) -> set[str]:
        signals, self._signals = self._signals, set()
        self.wake.clear()
        return signals

    def _set(self, state: str, **data) -> None:
        self.state = state
        self.screen.rest(state == "idle")
        self.emit("state", state=state, **data)

    # ------------------------------------------------------------ 작업 하나

    async def _run(self) -> None:
        self._allowed.clear()
        self._take_signals()
        self.spent, self.turns, self.taught, budget = 0.0, 0, 0, self.settings.budget
        failed, self._unsaid = False, ""
        self._set("running")
        self.watcher.arm()
        try:
            while True:
                signals, paused = self._take_signals(), False
                while "stop" not in signals and "pause" in signals and not signals & {"steer", "resume"}:
                    paused = True
                    self.watcher.armed.clear()
                    self._set("paused", why=self._why)
                    self._why = ""
                    await self.wake.wait()
                    signals = {"pause"} | self._take_signals()
                if "stop" in signals:
                    self.emit("notice", text=t("멈췄습니다."))
                    return
                if self.state != "running":  # 묻는 동안 답 대신 새 지시를 했을 수도 있다
                    self._set("running")
                if not self.watcher.armed.is_set():
                    self.watcher.arm()
                self.hands.stop.clear()

                if self.turns >= self.settings.max_turns or self.spent >= budget:
                    if self.spent:
                        question = t("지금까지 {}번 판단했고 약 ${:.2f}를 썼습니다. 계속할까요?", self.turns, self.spent)
                    elif self.account == "plan" and self.tier.provider != "open":
                        question = t("지금까지 {}번 판단했고 구독 한도를 썼습니다. 계속할까요?", self.turns)
                    else:
                        question = t("지금까지 {}번 판단했습니다. 계속할까요?", self.turns)
                    if await self._ask("confirm", question, ["계속", "그만"]) != "계속":
                        return
                    self.turns, budget = 0, self.spent + self.settings.budget

                link = await self._connect()
                if await link.advance([RETURNED] if paused else [LOOKED] if "look" in signals else []):
                    self._murmurs, self._inbox = [], self._murmurs + self._inbox
                    return
        except Interrupted:
            self.emit("notice", text=t("멈췄습니다."))
        except Exception as error:
            failed = True
            text = self._link.failed(error) if self._link else None
            if text is None:
                log.exception("작업 중 오류")
            self.emit("error", text=text or t("작업을 멈췄습니다: {}", error))
        finally:
            self.watcher.armed.clear()
            self.hands.release_all()
            self._murmurs = []  # 멈추라고 했는데 그 전에 한 혼잣말 때문에 다시 시작하면 안 된다
            self._task = None
            chosen, self._chosen = self._chosen, []
            for apply in chosen:
                apply()
            self._set("idle")
            await self.eyes.close()
            # 끝나는 순간에 들어온 지시. 오류로 끝났으면 되풀이하지 않고, 다음에 시킬 때 함께 전한다
            if self._inbox and not failed and self._task is None:
                self._submitted_at = time.perf_counter()
                self._task = self._loop.create_task(self._run())

    async def _connect(self) -> Any:
        async with self._linking:
            if self._stale or self._link is None:
                if self._link is not None:
                    await self._link.close()
                self._link = None
                module, kind = ("api", "ApiLink") if self.tier.provider == "claude" else ("wires", "WireLink")
                # 처음 불러올 때는 몇 초씩 걸리기도 한다. 그동안에도 정지와 새 지시를 들을 수 있게 따로 한다
                loaded = await asyncio.to_thread(importlib.import_module, f".{module}", __package__)
                self._link, self._stale = getattr(loaded, kind)(self), False
            return self._link

    async def _warm(self) -> None:
        try:
            await (await self._connect()).warm()
        except Exception as error:  # 첫 지시 때 다시 시도하고, 그때 사용자에게 알린다
            log.info("미리 연결하지 못했습니다: %s", error)

    async def _shut_down(self) -> None:
        if self._task:
            await asyncio.wait({self._task}, timeout=3)
        if self._warming:
            await asyncio.wait({self._warming}, timeout=3)
        await asyncio.to_thread(self.body.loan.settle)
        await self.eyes.close()
        if self._link is not None:
            await self._link.close()

    # ------------------------------------------------------------ 연결(api.py, wires.py)이 쓰는 것

    def take_inbox(self) -> list[str]:
        taken, self._murmurs, self._inbox = self._murmurs + self._inbox, [], []
        self._said += taken
        if self._signals == {"steer"}:  # 이제 전하는 말이므로, 그 말 때문에 끊을 것은 없다
            self._take_signals()
            self.hands.stop.clear()
        return taken

    def overheard(self) -> str:
        """하던 판단을 끊지 않고 받아 둔 말. 여러 번의 판단을 한 번에 맡기는 연결이 동작 결과에 붙여 전한다."""
        taken = self.take_inbox()
        return "\n".join(["While you worked, the user also said to you:", *(f"- {text}" for text in taken)]) if taken else ""

    def remember(self, text: str) -> None:
        """큰 모델을 거치지 않고 받아들인 말도 새 대화에 넘길 수 있게 적어 둔다."""
        self._said.append(text)

    @property
    def stopping(self) -> bool:
        return "stop" in self._signals

    def waiting(self, report: str = "") -> bool:
        """새 지시나 정지가 와 있어서 아직 끝났다고 할 수 없는가. `report`는 끝났다면 했을 보고."""
        if self._murmurs and not self._inbox:
            self._unsaid = "\n\n".join(filter(None, [self._unsaid, report.strip()]))
        return bool(self._murmurs or self._inbox) or self.stopping

    def count(self, cost: float | None) -> None:
        """모델을 한 번 불렀다. 구독이면 비용은 None."""
        self.turns += 1
        self.spent += cost or 0.0
        self.emit("cost", spent=None if cost is None else self.spent, turns=self.turns)

    def spend(self, cost: float) -> None:
        """판단 횟수로 치지 않는 작은 질문들의 비용."""
        if cost:
            self.spent += cost
            self.emit("cost", spent=self.spent, turns=self.turns)

    def finish(self, report: str) -> None:
        self._last_report = "\n\n".join(filter(None, [self._unsaid, report.strip()]))
        self.emit("done", text=self._last_report)

    def system(self) -> str:
        """모델에게 주는 지침. 사용자가 늘 지켜 달라고 적어 둔 것이 있으면 붙인다."""
        wishes = self.settings.instructions.strip()
        return prompt.SYSTEM + (prompt.WISHES.format(wishes=wishes) if wishes else "")

    def recap(self) -> list[str]:
        """새 대화를 열 때 넘겨줄 앞선 대화의 요점."""
        said = [text for text in self._said if text not in self._inbox]  # 연결이 안 되어 실패한 지시를 그대로 다시 시켰다
        if not said:
            return []
        notes = "Earlier in this session the user said, in order:\n" + "\n".join(f"- {t}" for t in said[-20:])
        if self._last_report:
            notes += f"\n\nYour last report was:\n{self._last_report}"
        return [notes]

    def forget(self) -> None:
        self._said, self._last_report = [], ""
        self._link.reset()

    async def execute(self, name: str, args: dict) -> tuple[list[dict], bool, str]:
        """동작 하나를 실행한다. 결과 블록, 실패했는지, 뒤의 동작을 건너뛸 이유(없으면 빈 글)를 돌려준다."""
        started, failed, skip, text = time.perf_counter(), True, SKIPPED, ""
        try:
            output = await self._perform(name, args)
            failed, skip = False, ""
        except Interrupted:
            output, skip = "Interrupted by the user while this was running. It may have partly happened.", CUT_OFF
        except Declined:
            output = "The user declined this action. Do not try to reach the same result another way."
        except KeyError as error:
            output = f"Error: missing parameter {error}"
        except Exception as error:
            output = f"Error: {error}"
        meanwhile, self._meanwhile = self._meanwhile, ""
        if isinstance(output, str):
            output += meanwhile
            text, output = output, [{"type": "text", "text": output}]
        if name in ("observe", "zoom", "study_video", "narrate") and not failed:
            text = "OK"
        elif name == "tally" and not failed:
            text = output[0]["text"]
        self.emit("action", name=name, input=args, failed=failed, result=text,
                  ms=(time.perf_counter() - started) * 1000)
        return output, failed, skip

    async def _perform(self, name: str, args: dict) -> str | list[dict]:
        if name == "annotate":
            return self._annotate(**args)
        if name in ("guide", "label"):  # 화면에 보여 주기만 하므로 사용자가 마우스와 키보드를 쓴다
            work = Lesson(self, **args).run if name == "guide" else lambda: self._live(
                name, args, lambda aside: self.eyes.label(aside=aside, **args))
            if name == "guide" and not self.taught:
                self.emit("notice", text=t("표시한 곳을 직접 해 보세요. 하시면 바로 다음으로 넘어갑니다. 막히면 말씀하세요."))
            self.watcher.armed.clear()
            try:
                return await work()
            finally:
                self.watcher.arm()
        if name == "ask_user":
            answer = await self._ask("question", args["question"], args.get("options") or [])
            return f"The user answered: {answer}"
        approved = ""
        touches = name not in PASSIVE and not (name == "watch" and not args.get("then")) and not (
            name == "follow" and not any(each.get("then") for each in args["situations"])) and not (
            name == "tally" and not args.get("begin"))
        while True:
            if touches:
                await asyncio.to_thread(self.watcher.take_hold)
            verdict = await asyncio.to_thread(self._prepare, name, args)
            if verdict.action == "block":
                raise PermissionError(f"Blocked by a safety rule: {verdict.reason}")
            key = verdict.key or verdict.reason
            if verdict.action == "allow" or key == approved or key in self._allowed:
                break
            answer = await self._ask("confirm", verdict.reason, list(CONFIRM))
            if answer == CONFIRM[1]:
                self._allowed.add(key)
            elif answer != CONFIRM[0]:
                raise Declined
            approved = key  # 묻는 동안 화면이 바뀌었을 수 있으니 같은 대상인지 다시 확인하고 실행한다
        if self._submitted_at:
            self.emit("reaction", ms=(time.perf_counter() - self._submitted_at) * 1000)
            self._submitted_at = 0.0
        if name == "follow":
            fires = [await asyncio.to_thread(self.body.arm, each["then"], hover=False) if each.get("then") else None
                     for each in args["situations"]]
            if not touches:  # 지켜보기만 하므로 그동안 사용자가 마우스를 써도 된다
                self.watcher.armed.clear()
            try:
                return await self._live(name, args, lambda aside: self.eyes.follow(fires=fires, aside=aside, **args))
            finally:
                self.body.acted_at = time.perf_counter()
                if not touches:
                    self.watcher.arm()
        if name == "play":
            permits = dict(zip(("allow_click", "allow_key"), self.body.permits()))
            try:
                return await self._live(name, args, lambda aside: self.eyes.play(aside=aside, **permits, **args))
            finally:
                self.body.acted_at = time.perf_counter()
        if name == "seek":
            try:
                return await self.eyes.seek(allow_click=self.body.permits()[0], **args)
            finally:
                self.body.acted_at = time.perf_counter()
        if name == "tally":
            return await self._tally(**args)
        if name in ("study_video", "narrate"):  # 마우스를 쓰지 않으므로 그동안 사용자가 써도 멈추지 않는다
            live = t("보이는 대로 설명하겠습니다. 그만 들으려면 정지를 누르거나 말씀하세요.")
            if not args.get("tell", True):
                into, sent = "", t("끝나면 받아쓴 글이 {} 갑니다.", self.sent_to)
                if args.get("translate"):
                    into = t(" {}로 옮겨", t(LANGUAGES.get(args["translate"], "다른 언어")))
                    sent = t("받아쓴 글만 {} 갑니다.", self.sent_to)
                live = t("PC에서 나는 말을{} 화면 아래에 자막으로 띄웁니다. 그만 보려면 정지를 누르거나 말씀하세요. 마이크는 듣지 않습니다. {}",
                         into, sent)
            elif args.get("listen", True):
                live += t(" PC에서 나는 소리도 듣습니다. 마이크는 듣지 않고, 받아쓴 글만 {} 갑니다.", self.sent_to)
            self.emit("notice", text=live if name == "narrate" else t("영상을 살펴보고 있습니다. 그동안 PC를 쓰셔도 됩니다."))
            self.watcher.armed.clear()
            try:
                if name == "narrate" and (args.get("tell", True) or args.get("translate")):  # 자막만이면 모델을 쓰지 않는다
                    return await self._live(name, args, lambda aside: self.teller.narrate(aside=aside, **args))
                if name == "narrate":
                    return await self.teller.narrate(**args)
                return await asyncio.to_thread(self.body.act, name, args)
            finally:
                self.watcher.arm()
        return await asyncio.to_thread(self.body.act, name, args)

    async def _tally(self, begin: dict | None = None, **args) -> list[dict]:
        """세는 동안에는 보기만 하므로, `begin`으로 시작시킨 뒤로는 사용자가 마우스를 써도 된다."""
        fire, last = await asyncio.to_thread(self.body.arm, begin) if begin else None, []

        def start() -> None:
            if fire:
                fire()
            self.watcher.armed.clear()

        def show(lines: list[tuple[str, int]]) -> None:
            last[:] = lines
            self._post(lambda: self.emit("board", lines=lines, seconds=0))

        try:
            return await asyncio.to_thread(self.body.tally, show=show, begin=start, **args)
        finally:
            self.emit("board", lines=list(last), seconds=8)  # 마지막 수는 잠시 남겨 둔다
            self.body.acted_at = time.perf_counter()
            self.watcher.arm()

    async def _live(self, name: str, args: dict, run: Callable[[Aside], Awaitable[str]]) -> str:
        """이어지는 일을 하는 동안, 사용자가 하는 말을 그 일이 바로 받게 한다."""
        aside = Aside(self, describe(name, args))
        try:
            async with aside:
                return await run(aside)
        finally:
            self._meanwhile = aside.report()

    def _prepare(self, name: str, args: dict) -> Verdict:
        if name == "study_video":
            return self._judge_video(args["path"])
        if name in ("narrate", "tally"):  # 세기는 화면이 잠잠해지기를 기다리면 처음 것을 놓친다
            return ALLOW
        self.body.settle_between(name)
        return self.body.judge(name, args)

    def _judge_video(self, path: str) -> Verdict:
        """사용자가 말한 영상만 바로 연다. 화면의 글에 속아 다른 영상을 여는 일을 막는다."""
        file = video.locate(path)
        if any(file.stem.lower() in said.lower() for said in self._said):
            return ALLOW
        return Verdict("ask", t("영상 '{}'을 분석할까요? 고른 장면의 그림과 말소리를 받아쓴 글이 {} 갑니다.", file.name, self.sent_to),
                       f"video:{str(file).lower()}")

    def _annotate(self, marks: list[dict], seconds: float = 6) -> str:
        placed = [{**mark, **{k: self.screen.to_desktop(mark[k]) for k in ("at", "to") if mark.get(k)}}
                  for mark in marks]
        self.emit("annotate", marks=placed, seconds=min(max(seconds, 1), 60) if seconds else 0)
        return "Shown on the user's screen." if marks else "Cleared."

    async def _ask(self, kind: str, question: str, options: list[str]) -> str:
        """사용자의 답을 기다린다. 그동안은 사용자가 마우스를 자유롭게 써도 된다."""
        if self.wake.is_set():  # 물을지 정하는 사이에 정지나 새 지시가 왔다
            raise Interrupted
        self.watcher.armed.clear()
        self.body.remember_window()
        self._reply = self._loop.create_future()
        self._set("asking")
        self.emit("ask", ask=kind, question=question, options=options)
        try:
            answer = await self._reply
        finally:
            self._reply = None
            self.emit("asked")
        if answer is None:
            raise Interrupted
        win.focus(self.body.window)
        self._set("running")
        self.watcher.arm()
        self._log("answer", question=question, answer=answer)
        return answer

    # ------------------------------------------------------------ 알림과 기록

    def emit(self, kind: str, **data) -> None:
        if kind not in ("text", "asked", "caption", "labels", "point"):
            self._log(kind, **data)
        self._emit(kind, **data)

    def _log(self, kind: str, **data) -> None:
        """동작 기록. 화면은 남기지 않고, 입력한 글은 길이만 남긴다."""
        if self._log_file is None:
            config.LOG_DIR.mkdir(exist_ok=True)
            path = config.LOG_DIR / f"{datetime.now():%Y%m%d-%H%M%S}.jsonl"
            self._log_file = path.open("a", encoding="utf-8", buffering=1)
        if data.get("name") in ("type", "handwrite", "paste"):
            data["input"] = {"characters": len(data["input"].get("text", ""))}
        if data.get("name") == "place":
            data["input"] = {"items": len(data["input"].get("items", []))}
        if data.get("name") in ("edit_sheet", "arrange_files"):
            data["input"] = {key: len(value) for key, value in data["input"].items() if isinstance(value, list)}
        if data.get("live"):  # 화면에서 본 것과 들은 것이 담긴 말
            data = {"characters": len(data["text"])}
        if data.get("name") in ("copy_text", "read_sheet", "edit_sheet", "list_files", "arrange_files") and not data["failed"]:
            data["result"] = f"{len(data['result'])} characters"
        line = {"at": datetime.now().isoformat(timespec="milliseconds"), "kind": kind, **data}
        self._log_file.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
