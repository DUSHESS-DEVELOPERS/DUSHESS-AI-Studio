"""Настройки локальной установки и контекст отдельного запроса."""

import os
import tomllib
from contextvars import ContextVar
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))[
    "project"
]["version"]
DATA = Path(os.environ.get("DUSHESS_DATA", ROOT / "data")).resolve()
for name in ["attachments", "datasets", "models", "backups", "knowledge"]:
    (DATA / name).mkdir(parents=True, exist_ok=True)
MODEL = DATA / "models" / "dushess.pth"
MINI_NAME = "DUSHESS-AI"
LANG = ContextVar("language", default="ru")


def tr(ru: str, en: str) -> str:
    return en if LANG.get() == "en" else ru


class Schema(BaseModel):
    model_config = ConfigDict(
        extra="forbid", allow_inf_nan=False, str_max_length=100000
    )


ProviderKind = Literal[
    "mini",
    "local",
    "ollama",
    "lmstudio",
    "localai",
    "llama",
    "openai",
    "anthropic",
    "gemini",
    "router",
    "lite",
    "together",
    "custom",
]


class Provider(Schema):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,60}$")
    name: str
    kind: ProviderKind
    url: str = ""
    model: str = ""
    system: str = ""
    temp: float = Field(default=0.65, ge=0, le=2)
    top_p: float = Field(default=0.95, gt=0, le=1)
    top_k: int = Field(default=30, ge=1, le=1000)
    penalty: float = Field(default=0.6, ge=0, le=3)
    limit: int = Field(default=1024, ge=1, le=131072)
    reasoning: str = ""


class Server(Schema):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    kind: Literal["stdio", "sse", "http"]
    address: str
    args: list[str] = []
    enabled: bool = False
    allowed: list[str] = []


class Agent(Schema):
    id: str = Field(pattern=r"^[\w-]{1,48}$")
    provider: str = ""
    persona: str = ""
    tools: list[str] = []
    enabled: bool = True


class Settings(Schema):
    providers: list[Provider]
    servers: list[Server] = []
    agents: list[Agent] = []
    memory: bool = True
    smart: bool = True
    rag: bool = False
    auto: bool = False
    learn: bool = False
    approve_train: bool = False
    rules: bool = True
    parallel: bool = True
    enabled: list[str] = []
    plugins: list[str] = []


class RequestChat(Schema):
    chat: int = 0
    parent: int | None = None
    question: str = Field(min_length=1, max_length=60000)
    provider: str = "mini"
    lang: Literal["ru", "en"] = "ru"
    files: list[str] = Field(default=[], max_length=8)
    mentions: list[str] = []
    excluded: list[str] = Field(default_factory=list, max_length=4096)
    request_id: str = Field(pattern=r"^[a-zA-Z0-9-]{8,80}$")


def defaults() -> Settings:
    records: list[tuple[ProviderKind, str, str, str]] = [
        ("mini", MINI_NAME, "", MINI_NAME),
        ("ollama", "Ollama", "http://127.0.0.1:11434", ""),
        ("lmstudio", "LM Studio", "http://127.0.0.1:1234/v1", ""),
        ("localai", "LocalAI", "http://127.0.0.1:8080/v1", ""),
        ("llama", "llama.cpp", "http://127.0.0.1:8080/v1", ""),
        ("openai", "OpenAI", "https://api.openai.com/v1", ""),
        ("anthropic", "Anthropic", "https://api.anthropic.com/v1", ""),
        (
            "gemini",
            "Google Gemini",
            "https://generativelanguage.googleapis.com/v1beta",
            "",
        ),
        ("router", "OpenRouter", "https://openrouter.ai/api/v1", ""),
        ("lite", "LiteLLM", "http://127.0.0.1:4000/v1", ""),
        ("together", "Together AI", "https://api.together.xyz/v1", ""),
        ("custom", "Совместимый API", "", ""),
    ]
    records.insert(0, ("local", "DUSHESS · Qwen", "", "Qwen2.5 0.5B"))
    return Settings(
        providers=[
            Provider(
                id=k,
                kind=k,
                name=n,
                url=u,
                model=m,
                limit=96 if k == "mini" else 384 if k == "local" else 1024,
            )
            for k, n, u, m in records
        ],
        agents=[
            Agent(id=k, persona=v)
            for k, v in {
                "Researcher": "Проверяй источники и отделяй предположения от фактов.",
                "Coder": "Разработай решение и предложи проверки.",
                "Reviewer": "Ищи ошибки, риски и пропущенные сценарии.",
                "Analyst": "Проверь данные и расчёты.",
                "Writer": "Пиши ясно, учитывай аудиторию.",
                "Teacher": "Подготовь точные обучающие примеры.",
            }.items()
        ],
    )
