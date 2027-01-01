"""고를 수 있는 회사와 모델, 음성 인식기, 가격, 한도, 그리고 다음에 열 때도 기억할 설정."""

from __future__ import annotations

import json
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .words import t

HOME = Path(os.environ.get("LIVEPILOT_HOME", Path(__file__).resolve().parent.parent))
LOG_DIR = HOME / "logs"
HIDDEN = HOME / "hidden.json"  # 사용자가 모델에게 보여 주지 않기로 한 프로그램
SAVED = HOME / "settings.json"  # 패널에서 고른 모델, 계정, 속도, 지침


def version() -> str:
    try:
        return tomllib.loads((Path(__file__).resolve().parent.parent / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    except (OSError, KeyError, ValueError):
        return "0"


def load_hidden() -> set[str]:
    return {str(name).lower() for name in json.loads(HIDDEN.read_text(encoding="utf-8"))} if HIDDEN.exists() else set()


def save_hidden(apps: set[str]) -> None:
    HIDDEN.write_text(json.dumps(sorted(apps), ensure_ascii=False, indent=1), encoding="utf-8")


@dataclass(frozen=True)
class Provider:
    """모델을 내놓는 곳. `accounts`의 plan은 구독, api는 쓴 만큼 내는 방식이다."""

    name: str
    title: str
    ways: dict[str, str]
    helpers: tuple[str, str, str] | None  # 지켜보기, 이어 설명하기, 신중히 설명하기에 쓰는 모델. 없으면 고른 모델 그대로
    start: str = ""  # 이 회사를 처음 골랐을 때의 모델
    url: str = ""
    key: str = ""  # API 키를 읽는 환경 변수

    @property
    def label(self) -> str:
        return t(self.title)

    @property
    def accounts(self) -> dict[str, str]:
        return {account: t(way) for account, way in self.ways.items()}


PROVIDERS = {
    each.name: each
    for each in (
        # Anthropic은 다른 개발자의 프로그램이 Claude 구독 로그인을 제공하지 못하게 하므로 API로만 연결한다.
        Provider("claude", "Claude", {"api": "API"}, ("haiku", "sonnet", "opus"), "opus",
                 key="ANTHROPIC_API_KEY"),
        Provider("chatgpt", "ChatGPT", {"plan": "구독", "api": "API"}, ("luna", "terra", "sol"), "terra",
                 "https://api.openai.com/v1", "OPENAI_API_KEY"),
        # Google은 AI Pro·Ultra 구독을 다른 회사 프로그램에서 쓰지 못하게 하므로 API로만 연결한다.
        Provider("gemini", "Gemini", {"api": "API"}, ("helium", "helium", "neon"), "helium",
                 "https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
        Provider("open", "공개 모델", {"plan": "Ollama", "api": "주소와 키"}, None, key="OPEN_MODEL_API_KEY"),
    )
}


@dataclass(frozen=True)
class Tier:
    name: str
    title: str
    model: str
    prices: tuple[float, float, float, float]  # 백만 토큰당 달러: 입력, 캐시 쓰기, 캐시 읽기, 출력
    fast: bool = False
    fallbacks: bool = True  # 거절된 요청을 다른 모델로 다시 시도하는 서버 기능 (Claude)
    rollover: int = 120_000  # 대화가 이만큼 길어지면 요약하고 새로 시작한다
    provider: str = "claude"
    least: str = "low"  # 작은 질문에 바로 답하게 할 때의 생각하는 정도
    grid: int = 0  # 화면 위치를 0부터 이 수까지의 비율로 말하는 모델. 0이면 픽셀로 말한다

    @property
    def label(self) -> str:
        return t(self.title)

    def cost(self, usage) -> float:
        """응답 하나의 비용(달러). 다른 모델로 넘어간 응답은 어림값이다."""
        counts = (usage.input_tokens, usage.cache_creation_input_tokens, usage.cache_read_input_tokens,
                  usage.output_tokens)
        return sum((count or 0) * price for count, price in zip(counts, self.prices)) / 1_000_000


TIERS = {
    tier.name: tier
    for tier in (
        # 프롬프트가 10만 토큰을 넘으면 단가가 5배가 되므로 그 전에 새 대화로 넘긴다.
        Tier("haiku", "Haiku 5.5", "claude-haiku-5-5", (0.10, 0.125, 0.01, 0.50), fallbacks=False, rollover=80_000),
        Tier("sonnet", "Sonnet 5.6", "claude-sonnet-5-6", (2, 2.5, 0.10, 10)),
        Tier("opus", "Opus 5.6", "claude-opus-5-6", (4, 5, 0.20, 20)),
        Tier("opus-fast", "Opus 5.5 빠름", "claude-opus-5-5", (8, 10, 0.40, 40), fast=True),
        Tier("luna", "GPT-6 Luna", "gpt-6-luna", (0.10, 0.125, 0.01, 0.50), provider="chatgpt", least="none"),
        Tier("terra", "GPT-6.1 Terra", "gpt-6.1-terra", (1, 1.25, 0.05, 5), provider="chatgpt", least="none"),
        Tier("sol", "GPT-6.2 Sol", "gpt-6.2-sol", (2, 2.5, 0.10, 10), provider="chatgpt"),
        Tier("astra", "GPT-6.3 Astra", "gpt-6.3-astra", (8, 10, 0.40, 40), provider="chatgpt"),
        # Gemini의 캐시 읽기 값은 입력의 10분의 1로 어림잡았다.
        Tier("flash", "Gemini 3.8 Flash", "gemini-3.8-flash", (1.5, 1.5, 0.15, 7.5), provider="gemini", grid=1000),
        Tier("helium", "Gemini Helium", "gemini-helium", (1.5, 1.5, 0.15, 7.5), provider="gemini", least="minimal",
             grid=1000),
        Tier("hydrogen", "Gemini Hydrogen", "gemini-4-hydrogen", (1.5, 1.5, 0.15, 7.5), provider="gemini", grid=1000),
        Tier("neon", "Gemini Neon", "gemini-4-neon", (3, 3, 0.30, 15), provider="gemini", grid=1000),
        Tier("carbon", "Gemini Carbon", "gemini-4-carbon", (4, 4, 0.40, 20), provider="gemini", grid=1000),
    )
}
FREE = (0.0, 0.0, 0.0, 0.0)


def find(name: str) -> Tier:
    """이름으로 모델을 찾는다. 목록에 없는 것은 `open:gemma4:12b`나 `chatgpt:새-모델`처럼 회사와 모델 이름으로 적는다."""
    if name in TIERS:
        return TIERS[name]
    provider, _, model = name.partition(":")
    if provider not in PROVIDERS or not model:
        raise ValueError(t("'{}' 모델을 모릅니다. {} 가운데 고르거나, 공개 모델은 open:모델이름으로 쓰세요.", name, ", ".join(TIERS)))
    known = next((tier for tier in TIERS.values() if tier.provider == provider and tier.model == model), None)
    # 공개 모델은 대개 위치를 0~1000 비율로 배웠다. 문맥이 짧은 것이 많아 대화를 일찍 정리한다.
    return known or Tier(name, model, model, FREE, fallbacks=False, provider=provider,
                         rollover=60_000 if provider == "open" else 120_000,
                         grid=1000 if provider in ("open", "gemini") else 0)


def helper(tier: Tier, rank: int) -> Tier:
    """작은 질문을 맡길 모델. `rank`는 0 지켜보기, 1 이어 설명하기, 2 신중히 설명하기."""
    names = PROVIDERS[tier.provider].helpers
    return TIERS[names[rank]] if names else tier


@dataclass(frozen=True)
class Scribe:
    """말소리를 글로 바꿔 주는 곳."""

    name: str
    title: str
    kinds: dict[str, str]  # 모델과 메뉴에 보일 이름. 맨 앞의 것이 처음 고르는 모델이다
    url: str = ""  # 비어 있으면 이 PC에서 돌거나, 사용자가 주소를 적는다
    key: str = ""  # API 키를 읽는 환경 변수
    id: str = ""  # 키가 아이디와 짝을 이루는 곳이면, 아이디를 읽는 환경 변수
    keyring: str = ""  # 모델과 같은 키를 쓰는 회사면 그 이름
    placed: bool = False  # 사용자가 주소를 적어야 하는가

    @property
    def here(self) -> bool:
        """이 PC에서 받아쓰는가. 아니면 말한 소리가 밖으로 나간다."""
        return not self.url and not self.placed

    @property
    def owner(self) -> str:
        return self.keyring or self.name

    @property
    def label(self) -> str:
        return t(self.title)

    @property
    def models(self) -> dict[str, str]:
        return {model: t(kind) for model, kind in self.kinds.items()}


SCRIBES = {
    each.name: each
    for each in (
        Scribe("whisper", "이 PC", {"": "Whisper (알아서 고르기)", "small": "Whisper small", "medium": "Whisper medium",
                                   "large-v3-turbo": "Whisper large-v3-turbo"}),
        Scribe("nano", "이 PC", {"": "Cohere Transcribe 2 Nano"}),
        Scribe("tiny", "이 PC", {"": "TinyASR"}),
        # ChatGPT 구독으로는 음성 인식을 쓸 수 없다. OpenAI가 API 키로만 열어 두었다.
        Scribe("openai", "OpenAI", {"gpt-transcribe": "GPT Transcribe"}, "https://api.openai.com/v1", keyring="chatgpt"),
        Scribe("gemini", "Gemini", {"gemini-transcribe-1": "Transcribe 1"},
               "https://generativelanguage.googleapis.com/v1beta", keyring="gemini"),
        Scribe("groq", "Groq", {"whisper-large-v3-turbo": "Whisper large-v3-turbo", "whisper-large-v3": "Whisper large-v3"},
               "https://api.groq.com/openai/v1", "GROQ_API_KEY"),
        Scribe("elevenlabs", "ElevenLabs", {"scribe_v3": "Scribe v3", "scribe_v2": "Scribe v2"},
               "https://api.elevenlabs.io/v1", "ELEVENLABS_API_KEY"),
        Scribe("mistral", "Mistral", {"voxtral-mini-latest": "Voxtral Mini"}, "https://api.mistral.ai/v1", "MISTRAL_API_KEY"),
        Scribe("deepgram", "Deepgram", {"nova-3": "Nova-3"}, "https://api.deepgram.com/v1", "DEEPGRAM_API_KEY"),
        Scribe("assemblyai", "AssemblyAI", {"universal-3-6-pro": "Universal-3.6 Pro"}, "https://sync.assemblyai.com/v1",
               "ASSEMBLYAI_API_KEY"),
        Scribe("azure", "Azure", {"": "Speech"}, key="AZURE_SPEECH_KEY", placed=True),
        Scribe("clova", "네이버 클로바", {"": "CSR"}, "https://naveropenapi.apigw.ntruss.com/recog/v1", "NCP_CLIENT_SECRET",
               "NCP_CLIENT_ID"),
        Scribe("rtzr", "리턴제로", {"sommers": "소머즈", "whisper": "Whisper"}, "https://openapi.vito.ai/v1", "RTZR_CLIENT_SECRET",
               "RTZR_CLIENT_ID"),
        Scribe("server", "내 서버", {}, key="SCRIBE_SERVER_KEY", placed=True),  # OpenAI와 같은 방식으로 받아쓰는 서버
    )
}


def find_scribe(name: str) -> tuple[Scribe, str]:
    """`groq`나 `groq:whisper-large-v3`처럼 적은 이름으로 음성 인식기와 그 모델을 찾는다."""
    maker, _, model = name.partition(":")
    scribe = SCRIBES.get(maker)
    if not scribe or model and scribe.models and model not in scribe.models:
        raise ValueError(t("'{}' 음성 인식기를 모릅니다. scribes 명령으로 고를 수 있는 이름을 볼 수 있습니다.", name))
    return scribe, model or next(iter(scribe.models), "")


def scribe_label(name: str) -> str:
    scribe, model = find_scribe(name)
    return f"{scribe.label} {scribe.models.get(model, model)}".strip()


def scribe_names() -> list[str]:
    """고를 수 있는 음성 인식기 이름. 내 서버의 모델은 설정에 따로 적으므로 이름에 넣지 않는다."""
    return [f"{each.name}:{model}" if model else each.name for each in SCRIBES.values() for model in each.models or [""]]


def own_whisper(settings: Settings) -> str:
    """이 PC에서 쓸 Whisper 모델. 알아서 고르게 두었거나, 마이크 소리를 다른 곳에 맡겼으면 빈 글."""
    scribe, model = find_scribe(settings.scribe)
    return model if scribe.name == "whisper" else ""


SPEEDS = {"느긋하게": 0.25, "보통": 0.03, "빠르게": 0.0}  # 커서가 목표까지 가는 시간(초)


@dataclass
class Settings:
    account: str = "api"  # plan: 구독 한도로(ChatGPT, Ollama), api: API 요금으로
    tier: str = "opus"
    monitor: int | None = None  # None이면 주 모니터
    glide: float = 0.03  # 커서 이동 시간(초)
    max_turns: int = 150  # 작업 하나에서 모델을 부르는 횟수
    budget: float = 2.0  # 작업 하나의 비용이 이만큼(달러) 늘 때마다 계속할지 묻는다
    base_url: str | None = None  # 시험용 가짜 서버
    address: str = ""  # 공개 모델을 돌리는 서버(OpenAI 호환 주소)
    instructions: str = ""  # 사용자가 늘 지켜 달라고 적어 둔 지침
    models: list[str] = field(default_factory=list)  # 주소와 키로 쓰는 공개 모델 이름
    scribe: str = "whisper"  # 마이크로 한 말을 글로 바꾸는 음성 인식기
    scribe_sites: dict[str, str] = field(default_factory=dict)  # 주소를 적어야 하는 음성 인식기의 주소
    scribe_model: str = ""  # 내 서버에서 쓸 음성 인식 모델
    language: str = ""  # 메뉴와 안내의 언어(ko, en). 비어 있으면 Windows를 따른다


def offered(settings: Settings, provider: str, account: str) -> list[Tier]:
    """이 계정으로 고를 수 있는 모델."""
    if provider == "open":
        return [find(f"open:{name}") for name in settings.models] if account == "api" else []
    return [tier for tier in TIERS.values() if tier.provider == provider]


KEPT = ("account", "tier", "glide", "address", "instructions", "models", "scribe", "scribe_sites", "scribe_model",
        "language")


def load() -> dict:
    """지난번에 패널에서 고른 것. 알아볼 수 없는 값은 버린다."""
    try:
        saved = json.loads(SAVED.read_text(encoding="utf-8"))
        saved = {name: saved[name] for name in KEPT if name in saved}
        if "tier" in saved and saved.get("account", "api") not in PROVIDERS[find(saved["tier"]).provider].accounts:
            del saved["tier"]
        try:
            find_scribe(saved.get("scribe", "whisper"))
        except (ValueError, AttributeError):
            del saved["scribe"]
        return saved
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def save(settings: Settings) -> None:
    kept = {name: getattr(settings, name) for name in KEPT}
    SAVED.write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
