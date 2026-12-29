"""명령줄 진입점.

    python -m livepilot                 조작 패널을 연다
    python -m livepilot run "할 일"     패널 없이 작업 하나를 처리한다
    python -m livepilot bench           이 PC의 로컬 지연 시간을 잰다 (입력은 건드리지 않는다)
    python -m livepilot bench --live    모델 응답 시간까지 잰다 (요금이 든다)
    python -m livepilot login           ChatGPT 구독에 로그인한다 (브라우저가 열린다)
    python -m livepilot models          고를 수 있는 모델을 보여 준다
    python -m livepilot scribes         고를 수 있는 음성 인식기를 보여 준다
    python -m livepilot connect claude  Claude Code에서 LivePilot을 부를 수 있게 등록한다 (Codex는 connect codex)
    python -m livepilot doctor          실행에 필요한 것을 점검한다
"""

from __future__ import annotations

import argparse
import statistics
import sys
import threading
import time
from pathlib import Path

from . import config, voice, win, words
from .body import describe
from .words import t


def main() -> None:
    early = argparse.ArgumentParser(add_help=False, exit_on_error=False)  # 도움말도 고른 언어로 보이게 먼저 읽는다
    early.add_argument("--language", nargs="?")
    words.use(early.parse_known_args()[0].language or config.load().get("language", ""))
    parser = argparse.ArgumentParser(prog="livepilot", description=t("실시간으로 PC를 조작하는 에이전트"))
    parser.add_argument("--account", choices=("plan", "api"),
                        help=t("plan: ChatGPT 구독이나 Ollama로 쓴다, api: 쓴 만큼 낸다 (기본: 지난번에 고른 것, 처음에는 api)"))
    parser.add_argument("--model", metavar=t("이름"), help=t("사용할 모델. models 명령으로 이름을 볼 수 있다 (기본: 지난번에 고른 것, 처음에는 opus)"))
    parser.add_argument("--scribe", metavar=t("이름"), help=t("말을 글로 바꿀 음성 인식기. scribes 명령으로 이름을 볼 수 있다 (기본: 지난번에 고른 "
                                                            "것, 처음에는 이 PC의 whisper)"))
    parser.add_argument("--monitor", type=int, help=t("조작할 모니터 번호 (기본: 주 모니터)"))
    parser.add_argument("--speed", type=float, metavar=t("초"), help=t("커서 이동 시간, 0이면 순간 이동"))
    parser.add_argument("--budget", type=float, default=2.0, metavar=t("달러"), help=t("이 비용마다 계속할지 묻는다 (API)"))
    parser.add_argument("--language", choices=("ko", "en"), help=t("메뉴와 안내의 언어 (기본: 지난번에 고른 것, 처음에는 Windows의 언어)"))
    parser.add_argument("--base-url", help=argparse.SUPPRESS)
    commands = parser.add_subparsers(dest="command")
    run = commands.add_parser("run", help=t("패널 없이 작업 하나 처리"))
    run.add_argument("task")
    bench = commands.add_parser("bench", help=t("지연 시간 측정"))
    bench.add_argument("--live", action="store_true", help=t("모델 응답 시간도 측정 (API로만, 요금 발생)"))
    login = commands.add_parser("login", help=t("ChatGPT 구독에 로그인"))
    login.add_argument("provider", nargs="?", choices=("chatgpt",), default="chatgpt")
    connect = commands.add_parser("connect", help=t("Claude Code나 Codex에서 LivePilot을 부를 수 있게 등록 (MCP)"))
    connect.add_argument("program", choices=("claude", "codex"))
    commands.add_parser("models", help=t("고를 수 있는 모델 보기"))
    commands.add_parser("scribes", help=t("고를 수 있는 음성 인식기 보기"))
    commands.add_parser("doctor", help=t("실행 환경 점검"))
    args = parser.parse_args()

    try:
        settings = settle(args)
    except ValueError as error:
        parser.error(str(error))
    win.set_dpi_aware()
    if args.command == "run":
        sys.exit(run_task(settings, args.task))
    elif args.command == "bench":
        measure(settings, args.live)
    elif args.command == "login":
        sys.exit(sign_in())
    elif args.command == "connect":
        sys.exit(connect_to(args.program))
    elif args.command == "models":
        show_models(settings)
    elif args.command == "scribes":
        show_scribes(settings)
    elif args.command == "doctor":
        sys.exit(check(settings))
    else:
        from .ui import Panel

        Panel(settings).run()


def settle(args: argparse.Namespace) -> config.Settings:
    """지난번에 고른 설정에 명령줄에서 준 것을 얹는다."""
    chosen = {"account": args.account, "tier": args.model, "glide": args.speed, "scribe": args.scribe,
              "language": args.language}
    chosen = config.load() | {name: value for name, value in chosen.items() if value is not None}
    settings = config.Settings(**chosen, monitor=args.monitor, budget=args.budget, base_url=args.base_url)
    words.use(settings.language)
    voice.use(config.own_whisper(settings))
    provider = config.PROVIDERS[config.find(settings.tier).provider]
    if settings.account not in provider.accounts:
        if args.account:
            raise ValueError(t("{}는 구독으로 쓸 수 없습니다. --account api로 쓰세요.", provider.label))
        settings.account = "api"
    return settings


def sign_in() -> int:
    from . import chatgpt

    print(t("브라우저에서 로그인을 마쳐 주세요."))
    try:
        done, trouble = chatgpt.sign_in(chatgpt.last_account()), t("로그인이 끝나지 않았습니다.")
    except chatgpt.SignInError as error:
        done, trouble = "", str(error)
    print(t("{} 구독({})에 로그인했습니다.", "ChatGPT", done) if done else trouble)
    return 0 if done else 1


def connect_to(program: str) -> int:
    """Claude Code나 Codex의 설정에 LivePilot MCP 서버를 등록한다. 앞서 등록한 것은 새 위치로 바꾼다."""
    import shutil
    import subprocess

    label = {"claude": "Claude Code", "codex": "Codex"}[program]
    scope = ["--scope", "user"] if program == "claude" else []
    server = [sys.executable, "-X", "utf8", str(Path(__file__).resolve().parent.parent / "mcp_server.py")]
    add = ["mcp", "add", *scope, "livepilot", "--", *server]
    found = shutil.which(program)
    if not found:
        print(t("{}를 찾지 못했습니다. 설치한 뒤 다시 하거나, 이 명령을 직접 실행하세요:", label))
        print(subprocess.list2cmdline([program, *add]))
        return 1
    subprocess.run([found, "mcp", "remove", *scope, "livepilot"], capture_output=True)
    if code := subprocess.call([found, *add]):
        return code
    print(t("{}에 등록했습니다. 새 대화를 열고 \"livepilot으로 메모장 열어 줘\"처럼 시켜 보세요.", label))
    return 0


def show_models(settings: config.Settings) -> None:
    from . import wires

    for provider in config.PROVIDERS.values():
        for account, label in provider.accounts.items():
            names = [tier.name for tier in config.offered(settings, provider.name, account)]
            if provider.name == "open" and account == "plan":
                try:
                    names = [f"open:{name}" for name in wires.installed()]
                except Exception:
                    names = [t("(이 PC에서 Ollama를 찾지 못했습니다)")]
            names = names or [t("(연결 설정에서 주소와 모델을 넣으세요)")]
            print(f"{provider.label} {label} (--account {account}): {', '.join(names)}")


def show_scribes(settings: config.Settings) -> None:
    from . import scribes

    for name in config.scribe_names():
        need = scribes.lacking(settings, name)
        using = config.find_scribe(name) == config.find_scribe(settings.scribe)
        needs = t("  ({} 필요)", need) if need else ""
        print(f"{'*' if using else ' '} {name:<34}{config.scribe_label(name)}{needs}")


def run_task(settings: config.Settings, task: str) -> int:
    """명령줄에서 작업 하나를 처리한다. 끝까지 해냈으면 0."""
    from .agent import Agent
    from .screen import Screen

    finished, result, agent = threading.Event(), {"code": 1}, None

    def ask(question: str, options: list[str]) -> None:
        for number, option in enumerate(options, 1):
            print(f"  {number}. {t(option)}")
        try:
            reply = input("> ").strip()
        except EOFError:
            agent.stop()  # 답할 사람이 없으면 진행하지 않는다
            return
        chosen = reply.isdigit() and 1 <= int(reply) <= len(options)
        said = next((each for each in options if reply.lower() == t(each).lower()), reply)
        agent.answer(options[int(reply) - 1] if chosen else said)

    def show(kind: str, **data) -> None:
        if kind == "text":
            print(data["text"], end="", flush=True)
        elif kind == "action":
            print(f"\n  · {describe(data['name'], data['input'])}" + (t("  실패: {}", data["result"]) if data["failed"] else ""))
        elif kind == "ask":
            print(f"\n? {data['question']}")
            threading.Thread(target=ask, args=(data["question"], data["options"]), daemon=True).start()
        elif kind == "reaction":
            print(t("\n  (첫 동작까지 {:.2f}초)", data["ms"] / 1000))
        elif kind in ("notice", "error", "say"):
            print(f"\n! {data['text']}")
        elif kind == "done":
            result["code"] = 0
        elif kind == "state":
            if data["state"] == "paused":
                print(t("\n! 마우스와 키보드를 넘겨드렸습니다. 이어서 하려면 {}, 끝내려면 Esc 두 번을 누르세요.", agent.watcher.hotkey))
            elif data["state"] == "idle":
                print()
                finished.set()

    screen = Screen(settings.monitor)
    screen.hide(config.load_hidden())
    agent = Agent(settings, screen.start(), show).start()
    print(t("정지: Esc 두 번 · 일시정지/이어서: {}", agent.watcher.hotkey))
    agent.submit(task)
    try:
        while not finished.wait(0.2):
            pass
    except KeyboardInterrupt:
        agent.stop()
        finished.wait(3)
    agent.close()
    screen.close()
    return result["code"]


def measure(settings: config.Settings, live: bool) -> None:
    from .guard import Inspector
    from .screen import Screen

    def report(label: str, samples: list[float]) -> None:
        samples = sorted(samples)
        print(t("{:<34}중앙값 {:7.1f} ms   95% {:7.1f} ms", label, statistics.median(samples),
                samples[int(len(samples) * 0.95) - 1]))

    def timed(function, count: int = 50) -> list[float]:
        samples = []
        for _ in range(count):
            started = time.perf_counter()
            function()
            samples.append((time.perf_counter() - started) * 1000)
        return samples

    screen = Screen(settings.monitor).start()
    print(t("화면 {}x{} → 모델 {}x{}, 캡처 {}", screen.width, screen.height, screen.size[0], screen.size[1],
            "DXGI" if screen._camera else "mss"))
    report(t("화면 → 전송용 JPEG"), timed(screen.block))
    inspector = Inspector()
    x, y = win.cursor()
    inspector.at(x, y, timeout=2)
    report(t("누를 대상 안전 확인"), timed(lambda: inspector.at(x, y)))
    report(t("변화 감지 → 반응 준비"), reflex(screen))
    if live:
        import anthropic

        from . import prompt

        tier = config.find(settings.tier)
        if tier.provider != "claude":
            sys.exit(t("모델 응답 시간은 Claude로만 잽니다. 다른 모델은 작업할 때 패널의 기록에 나옵니다."))
        client = anthropic.Anthropic(base_url=settings.base_url)
        options = {"fallbacks": "default", "betas": ["server-side-fallback-2026-07-01"]} if tier.fallbacks else {}
        thread = client.beta.messages.thread(
            model=tier.model, max_tokens=2000, system=prompt.SYSTEM, tools=prompt.TOOLS,
            cache_control={"type": "ephemeral"}, output_config={"effort": "low"},
            unsupported_request_behavior="continue_unthreaded", **options)
        first, whole, spent = [], [], 0.0
        for number in range(1, 7):
            text = f"Latency test {number}. Do not use tools. Reply with the single word OK."
            content = [{"type": "text", "text": text}, screen.block()]
            started, at = time.perf_counter(), None
            with thread.stream({"role": "user", "content": content},
                               **({"speed": "fast"} if tier.fast else {})) as stream:
                for event in stream:
                    if event.type == "text" and at is None:
                        at = time.perf_counter()
                usage = stream.get_final_message().usage
            if number > 1:  # 첫 요청은 연결과 캐시 준비가 섞인다
                first.append(((at or time.perf_counter()) - started) * 1000)
                whole.append((time.perf_counter() - started) * 1000)
            spent += tier.cost(usage)
        report(t("{} 첫 글자", tier.model), first)
        report(t("{} 답변 끝", tier.model), whole)
        print(t("비용 약 ${:.4f}", spent))
    screen.close()


def reflex(screen, count: int = 20) -> list[float]:
    """작은 창의 색을 바꾸고, 감시자가 알아챌 때까지의 시간을 잰다."""
    import tkinter as tk

    root = tk.Tk()
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.geometry(f"120x120+{screen.left + 40}+{screen.top + 40}")
    samples = []
    for number in range(count):
        color, expected = (("#ff0000", (0, 0, 255)), ("#00ff00", (0, 255, 0)))[number % 2]
        seq = screen.frame.seq
        started = time.perf_counter()
        root.configure(bg=color)
        root.update()
        while time.perf_counter() - started < 1:
            frame = screen.next_frame(seq, 0.5)
            if frame is None:
                break
            seq = frame.seq
            if abs(frame.image[100, 100].astype(int) - expected).max() < 40:
                samples.append((time.perf_counter() - started) * 1000)
                break
        time.sleep(0.05)
    root.destroy()
    return samples or [float("nan")]


def check(settings: config.Settings) -> int:
    """실행에 필요한 것을 점검한다. 모델은 부르지 않으므로 요금이 들지 않는다."""
    from . import kinds, scribes
    from .screen import Screen

    good = True
    print(t("[확인] 소리 종류 구별: 사용 가능") if kinds.find() else
          t("[선택] 소리 종류 구별: python -m livepilot.kinds 를 실행하면 모델(약 22MB)을 내려받습니다."))
    try:
        screen = Screen(settings.monitor).start()
        print(t("[확인] 화면 캡처: {}x{}, {}", screen.width, screen.height, "DXGI" if screen._camera else t("mss(느림)")))
        screen.close()
    except Exception as error:
        good = False
        print(t("[문제] 화면 캡처: {}", error))
    connected, said = connection(settings)
    print(t("[확인] {}", said) if connected else t("[문제] {}", said))
    problem = scribes.missing(settings)
    print(t("[선택] {}", problem) if problem else t("[확인] 음성 입력: {}", config.scribe_label(settings.scribe)))
    return 0 if good and connected else 1


def connection(settings: config.Settings) -> tuple[bool, str]:
    """고른 모델을 쓸 수 있는 상태인가. 요금이 드는 요청은 보내지 않는다."""
    from . import chatgpt, vault, wires

    tier = config.find(settings.tier)
    match tier.provider, settings.account:
        case "claude", _:
            import anthropic

            from .api import explain

            try:
                with anthropic.Anthropic(api_key=vault.get("key:claude"), base_url=settings.base_url) as http:
                    return True, t("Claude 로그인: {} 사용 가능", http.models.retrieve(tier.model).display_name)
            except Exception as error:
                return False, t("Claude 로그인: {}", explain(error))
        case "chatgpt", "plan":
            who = chatgpt.signed_in()
            return bool(who), t("ChatGPT 구독 로그인: {}", who) if who else t(chatgpt.AGAIN)
        case "open", "plan":
            try:
                names = wires.installed()
            except Exception:
                return False, t("이 PC에서 Ollama를 찾지 못했습니다.")
            return tier.model in names, t("Ollama에서 쓸 수 있는 모델: {}", ", ".join(names) or t("없음"))
        case "open", _:
            try:
                names = wires.served(settings.address)
            except Exception as error:
                return False, t("공개 모델 서버에 연결하지 못했습니다: {}", error)
            return tier.model in names, t("공개 모델 서버의 모델: {}", ", ".join(names[:8]) or t("없음"))
    ready = bool(vault.key(tier.provider))
    return ready, t("{} API 키: {}", config.PROVIDERS[tier.provider].label, t("있음") if ready else t("없음"))


if __name__ == "__main__":
    main()
