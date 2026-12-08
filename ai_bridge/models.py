from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

BACKEND_LABELS: dict[str, str] = {
    "antigravity": "Antigravity Agent (Workspace Tools)",
    "antigravity_cli": "Antigravity CLI (Local agy No-Key)",
    "codex_cli": "OpenAI Codex CLI (Local codex)",
    "genai_live": "Google Gemini Live (v1beta WebSocket)",
    "genai_standard": "Google Gemini Interactions API (Streaming)",
    "gemini_web": "Gemini Web (Browser Extension Tab)",
    "openai_compatible": "OpenAI-Compatible HTTP (External / Local)",
    "opencode_cli": "OpenCode CLI (Local opencode No-Key)",
    "qoder_cli": "Qoder CLI (Local qodercli No-Key)",
}

THINKING_LEVELS: tuple[str, ...] = ("", "MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH")

NO_KEY_BACKENDS: frozenset[str] = frozenset(
    {"gemini_web", "antigravity_cli", "codex_cli", "qoder_cli", "opencode_cli"}
)
KEY_REQUIRED_BACKENDS: frozenset[str] = frozenset(
    {"antigravity", "genai_live", "genai_standard"}
)


def backend_uses_api_key(backend: str) -> bool:
    """Return True if this protocol accepts or requires an API key credential."""
    return backend.strip() not in NO_KEY_BACKENDS


def backend_requires_api_key(backend: str) -> bool:
    """Return True when this protocol requires a configured API key to run."""
    return backend.strip() in KEY_REQUIRED_BACKENDS


@dataclass
class ApiKeyEntry:
    """Named reusable API key credential assignable to model profiles."""

    id: str
    name: str
    key: str = ""
    provider: str = "gemini"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ApiKeyEntry:
        kid = str(raw.get("id") or "").strip() or "key-1"
        name = str(raw.get("name") or kid).strip()
        prov = str(raw.get("provider") or "gemini").strip().lower()
        if prov not in {"gemini", "openai", "all"}:
            prov = "gemini"
        return cls(
            id=kid,
            name=name,
            key=str(raw.get("key") or "").strip(),
            provider=prov,
        )


def _parse_model_enabled(value: object, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"1", "true", "yes", "on"}:
            return True
        if low in {"0", "false", "no", "off"}:
            return False
    return default


@dataclass
class ModelProfile:
    """Configured AI model entry specifying which separated backend protocol handles it."""

    id: str
    name: str
    backend: str = "antigravity"
    model_id: str = "gemini-4-hydrogen"
    api_version: str = ""
    thinking_level: str = ""
    base_url: str = ""
    api_key: str = ""
    api_key_id: str = ""
    enabled: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ModelProfile:
        model_id = str(raw.get("model_id") or raw.get("id") or "gemini-4-hydrogen").strip()
        pid = str(raw.get("id") or model_id).strip()
        name = str(raw.get("name") or pid).strip()
        backend = str(raw.get("backend") or "antigravity").strip()
        return cls(
            id=pid,
            name=name,
            backend=backend,
            model_id=model_id,
            api_version=str(raw.get("api_version") or "").strip(),
            thinking_level=str(raw.get("thinking_level") or "").strip().upper(),
            base_url=str(raw.get("base_url") or "").strip(),
            api_key=str(raw.get("api_key") or "").strip(),
            api_key_id=str(raw.get("api_key_id") or "").strip(),
            enabled=_parse_model_enabled(raw.get("enabled"), True),
        )


def infer_backend_for_model(model_id: str) -> tuple[str, str, str]:
    """Return `(backend, api_version, thinking_level)` default for an uncatalogued model ID."""
    clean = model_id.strip().lower()
    if clean in {"gemini-web", "gemini_web"}:
        return ("gemini_web", "", "")
    if clean.startswith("opencode/") or "opencode" in clean or clean in {
        "big-pickle",
        "deepseek-v4.1-flash-free",
        "flint-40b-free",
        "hy4-flash-free",
        "iceman-free",
        "mimo-v2.6-flash-free",
        "muse-ember-1.1-free",
        "nemotron-3.5-lightning-free",
        "nemotron-3.5-super-vl-free",
        "seaglass-alpha-free",
        "subq-savant-1.4-free",
        "tidepool-alpha-free",
        "tinsel-alpha-free",
    }:
        return ("opencode_cli", "", "")
    if "codex" in clean or clean in {"gpt-6-luna", "gpt-5.6-luna"}:
        return ("codex_cli", "", "")
    if "qoder" in clean or clean in {
        "qwen4-max",
        "qwen3.8-max",
        "qwen3.8-flash",
        "deepseek-v4-pro",
        "deepseek-flash",
        "minimax-m4",
        "glm-5.4",
        "kimi-k3.1-pro",
        "cantus",
        "sonus",
    }:
        return ("qoder_cli", "", "")
    if "live" in clean:
        default_think = (
            "MINIMAL"
            if "gemini-4-live" in clean
            else ("LOW" if "extended-thinking" in clean else "")
        )
        return ("genai_live", "v1beta", default_think)
    return ("antigravity", "", "")
