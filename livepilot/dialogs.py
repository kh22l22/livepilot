"""패널에서 여는 작은 창: 연결 설정, 음성 인식 설정, 내 지침. 키를 적는 곳이므로 화면 캡처에서 뺀다."""

from __future__ import annotations

import threading
import tkinter as tk
from collections.abc import Callable
from typing import TYPE_CHECKING

from . import config, glass, vault, win, words
from .glass import Pill
from .overlay import FONT
from .words import t

if TYPE_CHECKING:
    from .ui import Panel

BACK, FIELD, TEXT, MUTED, GOOD = "#1b1c1f", "#2b2d32", "#f1f2f4", "#9a9fa8", "#3ecf8e"


class Dialog:
    title = ""

    def __init__(self, panel: Panel):
        self.panel, px = panel, panel._px
        self.window = tk.Toplevel(panel.root, bg=BACK, padx=px(20), pady=px(16))
        self.window.withdraw()
        self.window.title(t(self.title))
        glass.badge(self.window)
        self.window.attributes("-topmost", True)
        self.window.resizable(False, False)
        self.sheet = tk.Canvas(self.window, bg=BACK, highlightthickness=0)  # 화면보다 길면 굴려서 본다
        self.sheet.pack(side="left", fill="both", expand=True)
        self.slide = tk.Scrollbar(self.window, command=self.sheet.yview)
        self.sheet.configure(yscrollcommand=self.slide.set)
        self.body = tk.Frame(self.sheet, bg=BACK)
        self.sheet.create_window(0, 0, window=self.body, anchor="nw")
        self.build()
        self.body.bind("<Configure>", lambda _event: self._fit())
        self.window.bind("<MouseWheel>", self._roll)
        self.window.bind("<FocusIn>", lambda event: self._reveal(event.widget))
        self.window.update_idletasks()
        self._fit()
        self.window.update_idletasks()
        screen, width = panel.screen, self.window.winfo_reqwidth()
        room = screen.height - self.window.winfo_reqheight() - px(90)  # 제목 줄과 작업 표시줄에 가리지 않을 만큼 띄운다
        self.window.geometry(f"+{screen.left + (screen.width - width) // 2}+{screen.top + max(0, min(px(110), room))}")
        win.darken_title(self.window.winfo_id())
        self.window.deiconify()
        self.window.update_idletasks()
        win.hide_from_capture(self.window.winfo_id())
        self.window.focus_force()

    def build(self) -> None:
        raise NotImplementedError

    def _fit(self) -> None:
        """창을 내용에 맞춘다. 화면에 다 들어가지 않으면 들어가는 만큼만 보이고 굴릴 수 있게 한다."""
        width, tall = self.body.winfo_reqwidth(), self.body.winfo_reqheight()
        most = self.panel.screen.height - self.panel._px(90 + 2 * 16)  # 제목 줄, 작업 표시줄, 창의 위아래 여백
        self.sheet.configure(width=width, height=min(tall, most), scrollregion=(0, 0, width, tall))
        self.slide.pack(side="right", fill="y") if tall > most else self.slide.pack_forget()

    def _roll(self, event) -> None:
        if self.slide.winfo_manager():
            self.sheet.yview_scroll(-event.delta // 120 * 2, "units")

    def _reveal(self, widget) -> None:
        """Tab으로 옮겨 간 빈칸이 가려져 있으면 보이게 굴린다."""
        if not self.slide.winfo_manager() or not str(widget).startswith(str(self.body) + "."):
            return
        top, tall = widget.winfo_rooty() - self.body.winfo_rooty(), self.body.winfo_reqheight()
        if not self.sheet.canvasy(0) <= top <= self.sheet.canvasy(self.sheet.winfo_height()) - widget.winfo_height():
            self.sheet.yview_moveto(max(0, top - self.sheet.winfo_height() // 2) / tall)

    def head(self, text: str) -> None:
        px = self.panel._px
        tk.Label(self.body, text=text, bg=BACK, fg=TEXT, font=(FONT, 11, "bold"), anchor="w").pack(
            fill="x", pady=(px(10) if len(self.body.winfo_children()) else 0, px(4)))

    def row(self, name: str, width: int = 0) -> tk.Frame:
        width = width or (8 if words.now() == "ko" else 12)  # 영어 이름이 더 길다
        line = tk.Frame(self.body, bg=BACK)
        line.pack(fill="x", pady=self.panel._px(2))
        tk.Label(line, text=name, bg=BACK, fg=MUTED, font=(FONT, 9), width=width, anchor="w").pack(side="left")
        return line

    def words(self, line: tk.Frame, text: str = "") -> tk.Label:
        label = tk.Label(line, text=text, bg=BACK, fg=TEXT, font=(FONT, 9), anchor="w", justify="left",
                         wraplength=self.panel._px(330))
        label.pack(side="left", fill="x", expand=True)
        return label

    def field(self, line: tk.Frame, secret: bool = False) -> tk.Entry:
        entry = tk.Entry(line, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat", font=(FONT, 10), width=34,
                         show="•" if secret else "")
        entry.pack(side="left", fill="x", expand=True, ipady=self.panel._px(4), padx=(0, self.panel._px(6)))
        return entry

    def kept_field(self, line: tk.Frame, keep: Callable[[], None], secret: bool = True) -> tuple[tk.Entry, tk.Label]:
        """저장 단추가 딸린 빈칸과, 저장돼 있는지 보여 주는 글."""
        entry = self.field(line, secret)
        state = tk.Label(line, bg=BACK, fg=GOOD, font=(FONT, 9))
        self.panel.button(line, t("저장"), keep).pack(side="right")
        state.pack(side="right", padx=(0, self.panel._px(6)))
        entry.bind("<Return>", lambda _event: keep())
        return entry, state


def kept_words(owner: str, part: str = "key") -> str:
    return t("저장됨 ✓") if vault.get(f"{part}:{owner}") else t("환경 변수 ✓") if vault.key(owner, part) else ""


class Connections(Dialog):
    title = "LivePilot 연결 설정"

    def build(self) -> None:
        self.plans: dict[str, tuple[tk.Label, Pill]] = {}
        self.keys: dict[str, tuple[tk.Entry, tk.Label]] = {}
        for name in ("claude", "chatgpt", "gemini"):
            self.head(config.PROVIDERS[name].label)
            line = self.row(t("구독"))
            if name == "claude":
                self.words(line, t("Anthropic은 Claude 구독을 다른 회사 프로그램에서 쓰지 못하게 합니다. API 키로 연결하세요."))
            elif name == "gemini":
                self.words(line, t("Google은 AI Pro·Ultra 구독을 다른 회사 프로그램에서 쓰지 못하게 합니다. API 키로 연결하세요."))
            else:
                button = self.panel.button(line, "Continue with ChatGPT", self._sign, TEXT)
                button.pack(side="right")
                self.plans[name] = self.words(line, t("확인하는 중…")), button
            self._key_row(name)
        self.head(t("공개 모델"))
        line = self.row("Ollama")
        self.panel.button(line, t("다시 찾기"), self._find).pack(side="right")
        self.ollama = self.words(line, t("찾는 중…"))
        self.address = self.field(self.row(t("서버 주소")))
        self.address.insert(0, self.panel.settings.address)
        line = self.row(t("모델 이름"))
        self.models = self.field(line)
        self.models.insert(0, ", ".join(self.panel.settings.models))
        self.panel.button(line, t("불러오기"), self._fetch).pack(side="right")
        self._key_row("open")
        line = self.row("")
        self.said = self.words(line, t("LM Studio, vLLM, OpenRouter처럼 OpenAI와 같은 방식으로 답하는 서버면 됩니다."))
        self.said.configure(fg=MUTED)
        self.panel.button(line, t("서버 저장"), self._keep_server, TEXT).pack(side="right")
        self.show_accounts()
        self._find()

    def _key_row(self, name: str) -> None:
        self.keys[name] = self.kept_field(self.row(t("API 키")), lambda: self._keep_key(name))
        self._show_key(name)

    def _show_key(self, name: str) -> None:
        self.keys[name][1].configure(text=kept_words(name))

    def _keep_key(self, name: str) -> None:
        """빈칸으로 저장하면 지운다."""
        entry, _ = self.keys[name]
        vault.set_key(name, entry.get())
        entry.delete(0, "end")
        self._show_key(name)
        if vault.key(name) and name != "open":
            provider, settings = config.PROVIDERS[name], self.panel.settings
            using = config.find(settings.tier)
            if (using.provider, settings.account) == (name, "api"):
                self.panel.agent.set_account("api")  # 새 키로 다시 연결한다
            else:
                self.panel.choose(using.name if using.provider == name else provider.start, "api")

    # ------------------------------------------------------------ 구독

    def show_accounts(self) -> None:
        """로그인 상태를 확인하는 데 1초쯤 걸리므로 따로 알아본다."""
        def look() -> None:
            from . import chatgpt

            try:
                who = chatgpt.signed_in()
            except Exception:
                who = ""
            self.panel._post("account", provider="chatgpt", who=who)

        threading.Thread(target=look, daemon=True).start()

    def show_account(self, provider: str, who: str) -> None:
        label, button = self.plans[provider]
        label.configure(text=t("로그인됨: {}", who) if who else t("로그인 안 됨"))
        button.say(t("로그아웃") if who else "Continue with ChatGPT")

    def _sign(self) -> None:
        from . import chatgpt

        if not chatgpt.signed_in():
            self.panel.sign_in()
            return

        def leave() -> None:
            told = chatgpt.sign_out()
            self.panel._post("notice", text=t("ChatGPT에서 로그아웃했습니다.") + (
                "" if told else t(" OpenAI에는 알리지 못했으니 ChatGPT 설정의 보안에서 LivePilot 연결을 끊어 주세요.")))
            self.show_accounts()

        threading.Thread(target=leave, daemon=True).start()

    # ------------------------------------------------------------ 공개 모델

    def _find(self) -> None:
        self.ollama.configure(text=t("찾는 중…"))
        self.panel.find_local()

    def show_local(self, names: list[str] | None) -> None:
        if names is None:
            text = t("이 PC에서 Ollama를 찾지 못했습니다. ollama.com에서 설치해 켜면 여기에 나옵니다.")
        elif names:
            text = t("쓸 수 있는 모델 {}개: {}", len(names), ", ".join(names[:4]) + (" …" if len(names) > 4 else ""))
        else:
            text = t("Ollama는 켜져 있지만, 화면을 보고 도구를 쓰는 모델이 없습니다. gemma4나 qwen3.5를 내려받으세요.")
        self.ollama.configure(text=text)

    def _fetch(self) -> None:
        address = self.address.get().strip()

        def ask() -> None:
            from . import wires

            try:
                self.panel._post("served", names=wires.served(address), trouble="")
            except Exception as error:
                self.panel._post("served", names=[], trouble=t("모델 목록을 받지 못했습니다: {}", error))

        if address:
            threading.Thread(target=ask, daemon=True).start()

    def show_served(self, names: list[str], trouble: str) -> None:
        self.said.configure(text=trouble or t("모델 {}개를 찾았습니다. 쓸 것만 남기고 저장하세요.", len(names)))
        if names:
            self.models.delete(0, "end")
            self.models.insert(0, ", ".join(names[:12]))

    def _keep_server(self) -> None:
        settings = self.panel.settings
        settings.address = self.address.get().strip()
        settings.models = [name.strip() for name in self.models.get().split(",") if name.strip()]
        config.save(settings)
        if self.keys["open"][0].get().strip():
            self._keep_key("open")  # 위에 적어 둔 키도 함께 저장한다
        if settings.address and settings.models:
            self.panel.choose(f"open:{settings.models[0]}", "api")
        self.said.configure(text=t("저장했습니다. 모델은 메뉴에서 고를 수 있습니다."))


class Hearing(Dialog):
    title = "LivePilot 음성 인식 설정"

    def build(self) -> None:
        self.fields: dict[tuple[str, str], tuple[tk.Entry, tk.Label]] = {}  # 음성 인식기와 적을 것(key, id, site, model)
        self.head(t("말을 글로 바꿔 줄 곳"))
        tk.Label(self.body, text=t("고르면 마이크에 대고 한 말의 소리가 그 회사로 나가고, 요금은 그 회사의 계정에 붙습니다. 이 PC에서 받아쓰는 것은 키도 요금도 없고 "
                                   "소리가 나가지 않습니다. 빈칸으로 저장하면 지웁니다."), bg=BACK, fg=MUTED, font=(FONT, 9), anchor="w",
                 justify="left", wraplength=self.panel._px(480)).pack(fill="x", pady=(0, self.panel._px(8)))
        for scribe in config.SCRIBES.values():
            if scribe.here or scribe.name == "server":
                continue
            if scribe.placed:
                self._add(scribe, "site", t("{} 주소", scribe.label))
            if scribe.id:
                self._add(scribe, "id", f"{scribe.label} ID")
            self._add(scribe, "key", f"{scribe.label} Secret" if scribe.id else t("{} 키", scribe.label))
        self.head(t("내 서버"))
        tk.Label(self.body, text=t("OpenAI와 같은 방식(/audio/transcriptions)으로 받아쓰는 서버면 됩니다. 주소는 /v1까지 적으세요."),
                 bg=BACK, fg=MUTED, font=(FONT, 9), anchor="w").pack(fill="x")
        for part, title in (("site", t("서버 주소")), ("model", t("모델 이름")), ("key", t("키(있으면)"))):
            self._add(config.SCRIBES["server"], part, title)

    def _add(self, scribe: config.Scribe, part: str, title: str) -> None:
        self.fields[scribe.name, part] = entry, _ = self.kept_field(self.row(title, 18), lambda: self._keep(scribe, part),
                                                                    secret=part in ("key", "id"))
        settings = self.panel.settings
        entry.insert(0, {"site": settings.scribe_sites.get(scribe.name, ""), "model": settings.scribe_model}.get(part, ""))
        self._show(scribe, part)

    def _show(self, scribe: config.Scribe, part: str) -> None:
        entry, state = self.fields[scribe.name, part]
        state.configure(text=kept_words(scribe.owner, part) if part in ("key", "id") else t("저장됨 ✓") if entry.get() else "")

    def _keep(self, scribe: config.Scribe, part: str) -> None:
        """하나를 저장한다. 이제 다 갖춰졌으면 그 음성 인식기로 바꾼다."""
        from . import scribes

        (entry, _), settings = self.fields[scribe.name, part], self.panel.settings
        given = entry.get().strip()
        if part in ("key", "id"):
            vault.set_key(scribe.owner, given, part)
            entry.delete(0, "end")
        elif part == "site":
            settings.scribe_sites = {**settings.scribe_sites, scribe.name: given}
        else:
            settings.scribe_model = given
        config.save(settings)
        self._show(scribe, part)
        if given and not scribes.lacking(settings, scribe.name):
            using = settings.scribe if config.find_scribe(settings.scribe)[0] is scribe else scribe.name
            self.panel.choose_scribe(using)


class Wishes(Dialog):
    title = "LivePilot 내 지침"

    def build(self) -> None:
        self.head(t("늘 지켜 줬으면 하는 것"))
        tk.Label(self.body, text=t("예: 파일은 항상 바탕 화면의 '작업' 폴더에 저장해 줘. 답은 한두 문장으로 해 줘."), bg=BACK,
                 fg=MUTED, font=(FONT, 9), anchor="w").pack(fill="x", pady=(0, self.panel._px(8)))
        self.text = tk.Text(self.body, bg=FIELD, fg=TEXT, insertbackground=TEXT, relief="flat", font=(FONT, 10), width=56,
                            height=8, wrap="word", padx=self.panel._px(8), pady=self.panel._px(6))
        self.text.insert("1.0", self.panel.settings.instructions)
        self.text.pack(fill="x")
        self.panel.button(self.body, t("저장"), self._keep, TEXT).pack(side="right", pady=(self.panel._px(10), 0))

    def _keep(self) -> None:
        self.panel.settings.instructions = self.text.get("1.0", "end").strip()
        config.save(self.panel.settings)
        self.panel.agent.set_account(self.panel.settings.account)  # 새 지침으로 다시 연결한다
        self.panel._write(t("지침을 저장했습니다. 다음 지시부터 따릅니다."), "notice")
        self.window.destroy()
