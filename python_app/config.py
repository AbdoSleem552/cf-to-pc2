from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

IS_FROZEN = bool(getattr(sys, "frozen", False))
BUNDLE_ROOT = (
    Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    if IS_FROZEN
    else Path(__file__).resolve().parent.parent
)
REPO_ROOT = (
    Path(sys.executable).resolve().parent
    if IS_FROZEN
    else Path(__file__).resolve().parent.parent
)
CONFIG_PATH = REPO_ROOT / "config.json"


def resolve_python_executable() -> str:
    """Return a runnable Python interpreter even when packaged as a frozen .exe."""
    if not getattr(sys, "frozen", False):
        return sys.executable
    return shutil.which("python") or shutil.which("python3") or sys.executable

_PLACEHOLDER_KEYS = {"", "YOUR_API_KEY", "YOUR_GEMINI_API_KEY", "PASTE_API_KEY_HERE"}

BACKEND_LABELS: dict[str, str] = {
    "antigravity": "Antigravity Agent (Workspace Tools)",
    "genai_live": "Google Gemini Live (v1beta WebSocket)",
    "genai_standard": "Google Gemini Interactions API (Streaming)",
    "gemini_web": "Gemini Web (Browser Extension Tab)",
    "openai_compatible": "OpenAI-Compatible HTTP (External / Local)",
}

THINKING_LEVELS: tuple[str, ...] = ("", "MINIMAL", "LOW", "MEDIUM", "HIGH", "XHIGH")

PIPELINE_NODE_CONFIG_FIELDS: tuple[str, ...] = (
    "enable_ai_detect_type",
    "enable_pdf_extract",
    "enable_ai_generate_tests",
    "enable_dump_solutions",
    "enable_run_ac_pc2",
    "enable_verify_outputs",
    "enable_check_wa",
    "enable_check_tle",
    "enable_check_re",
    "enable_custom_checker_pipeline",
    "enable_interactive_pipeline",
    "enable_communication_pipeline",
    "enable_output_only_pipeline",
)

DUMP_OPTION_CONFIG_FIELDS: tuple[str, ...] = (
    "save_html",
    "save_markdown",
    "save_samples",
    "download_attachments",
    "download_images",
    "use_cache",
)


def _parse_bool(val: Any, default: bool = True) -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    if isinstance(val, str):
        norm = val.strip().lower()
        if norm in {"true", "1", "yes", "on"}:
            return True
        if norm in {"false", "0", "no", "off"}:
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
            enabled=_parse_bool(raw.get("enabled"), True),
        )


def infer_backend_for_model(model_id: str) -> tuple[str, str, str]:
    """Return `(backend, api_version, thinking_level)` default for an uncatalogued model ID."""
    clean = model_id.strip().lower()
    if "live" in clean:
        default_think = "MINIMAL" if "gemini-4-live" in clean else ("LOW" if "extended-thinking" in clean else "")
        return ("genai_live", "v1beta", default_think)
    return ("antigravity", "", "")


def default_model_profiles() -> list[ModelProfile]:
    """Return built-in Google Antigravity, Live WebSocket, and Interactions API profiles."""
    return [
        ModelProfile(
            id="gemini-4-hydrogen",
            name="Gemini 4 Hydrogen (Agent)",
            backend="antigravity",
            model_id="gemini-4-hydrogen",
        ),
        ModelProfile(
            id="gemini-4-neon",
            name="Gemini 4 Neon (Agent)",
            backend="antigravity",
            model_id="gemini-4-neon",
        ),
        ModelProfile(
            id="gemini-4-carbon",
            name="Gemini 4 Carbon (Agent)",
            backend="antigravity",
            model_id="gemini-4-carbon",
        ),
        ModelProfile(
            id="gemini-3.5-flash-lite",
            name="Gemini 3.5 Flash-Lite (Agent)",
            backend="antigravity",
            model_id="gemini-3.5-flash-lite",
        ),
        ModelProfile(
            id="gemini-4-live",
            name="Gemini 4 Live (WebSocket)",
            backend="genai_live",
            model_id="gemini-4-live",
            api_version="v1beta",
            thinking_level="MINIMAL",
        ),
        ModelProfile(
            id="gemini-3.8-live",
            name="Gemini 3.8 Live (WebSocket)",
            backend="genai_live",
            model_id="gemini-3.8-live",
            api_version="v1beta",
            thinking_level="",
        ),
        ModelProfile(
            id="gemini-3.8-live-extended-thinking",
            name="Gemini 3.8 Live Extended Thinking",
            backend="genai_live",
            model_id="gemini-3.8-live-extended-thinking",
            api_version="v1beta",
            thinking_level="LOW",
        ),
        ModelProfile(
            id="gemini-4-hydrogen-api",
            name="Gemini 4 Hydrogen (Interactions API)",
            backend="genai_standard",
            model_id="gemini-4-hydrogen",
        ),
        ModelProfile(
            id="gemini-4-carbon-api",
            name="Gemini 4 Carbon (Interactions API)",
            backend="genai_standard",
            model_id="gemini-4-carbon",
        ),
        ModelProfile(
            id="gemini-3.5-flash-lite-api",
            name="Gemini 3.5 Flash-Lite (Interactions API)",
            backend="genai_standard",
            model_id="gemini-3.5-flash-lite",
        ),
        ModelProfile(
            id="gemini-web",
            name="Gemini Web (Browser Tab)",
            backend="gemini_web",
            model_id="gemini-web",
        ),
    ]


@dataclass
class AppConfig:
    """Application settings loaded from config.json."""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-web"
    active_model_profile: str = "gemini-web"
    models: list[ModelProfile] = field(default_factory=default_model_profiles)
    ai_max_api_retries: int = 20
    ai_busy_retry_attempts: int = 8
    ai_busy_retry_initial_delay_s: float = 4.0
    solutions_ac_count: int = 2
    solutions_wa_count: int = 2
    solutions_tle_count: int = 2
    solutions_re_count: int = 2
    solution_languages: str = ""
    pc2_dir: str = ""
    max_ac_for_verify: int = 4
    max_repair_cycles: int = 2
    bridge_host: str = "127.0.0.1"
    bridge_port: int = 8765
    output_dir: str = "dumps"
    problem_db_dir: str = "problems_db"
    save_html: bool = True
    save_markdown: bool = True
    save_samples: bool = True
    download_attachments: bool = True
    download_images: bool = True
    use_cache: bool = True
    enable_ai_detect_type: bool = True
    enable_pdf_extract: bool = True
    enable_ai_generate_tests: bool = True
    enable_dump_solutions: bool = True
    enable_run_ac_pc2: bool = True
    enable_verify_outputs: bool = True
    enable_check_wa: bool = True
    enable_check_tle: bool = True
    enable_check_re: bool = True
    enable_custom_checker_pipeline: bool = True
    enable_interactive_pipeline: bool = True
    enable_communication_pipeline: bool = True
    enable_output_only_pipeline: bool = True

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def load_config(config_path: Path | None = None) -> AppConfig:
    path = config_path or CONFIG_PATH
    if not path.is_file():
        return AppConfig()

    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise TypeError(f"Expected JSON object in {path}")

    raw_models = raw.get("models")
    parsed_models: list[ModelProfile] = []
    if isinstance(raw_models, list):
        for item in raw_models:
            if isinstance(item, dict):
                parsed_models.append(ModelProfile.from_dict(item))
    if not parsed_models:
        parsed_models = default_model_profiles()

    return AppConfig(
        gemini_api_key=str(raw.get("gemini_api_key") or "").strip(),
        gemini_model=str(raw.get("gemini_model") or "gemini-web").strip(),
        active_model_profile=str(raw.get("active_model_profile") or "").strip(),
        models=parsed_models,
        ai_max_api_retries=max(0, int(raw.get("ai_max_api_retries", 20))),
        ai_busy_retry_attempts=max(1, int(raw.get("ai_busy_retry_attempts", 8))),
        ai_busy_retry_initial_delay_s=max(
            0.5, float(raw.get("ai_busy_retry_initial_delay_s", 4.0))
        ),
        solutions_ac_count=max(0, int(raw.get("solutions_ac_count", 2))),
        solutions_wa_count=max(0, int(raw.get("solutions_wa_count", 2))),
        solutions_tle_count=max(0, int(raw.get("solutions_tle_count", 2))),
        solutions_re_count=max(0, int(raw.get("solutions_re_count", 2))),
        solution_languages=str(raw.get("solution_languages") or "").strip(),
        pc2_dir=str(raw.get("pc2_dir") or "").strip(),
        max_ac_for_verify=min(4, max(1, int(raw.get("max_ac_for_verify", 4)))),
        max_repair_cycles=min(5, max(0, int(raw.get("max_repair_cycles", 2)))),
        bridge_host=str(raw.get("bridge_host") or "127.0.0.1").strip(),
        bridge_port=int(raw.get("bridge_port") or 8765),
        output_dir=str(raw.get("output_dir") or "dumps").strip(),
        problem_db_dir=str(raw.get("problem_db_dir") or "problems_db").strip(),
        save_html=_parse_bool(raw.get("save_html"), True),
        save_markdown=_parse_bool(raw.get("save_markdown"), True),
        save_samples=_parse_bool(raw.get("save_samples"), True),
        download_attachments=_parse_bool(raw.get("download_attachments"), True),
        download_images=_parse_bool(raw.get("download_images"), True),
        use_cache=_parse_bool(raw.get("use_cache"), True),
        enable_ai_detect_type=_parse_bool(raw.get("enable_ai_detect_type"), True),
        enable_pdf_extract=_parse_bool(raw.get("enable_pdf_extract"), True),
        enable_ai_generate_tests=_parse_bool(raw.get("enable_ai_generate_tests"), True),
        enable_dump_solutions=_parse_bool(raw.get("enable_dump_solutions"), True),
        enable_run_ac_pc2=_parse_bool(raw.get("enable_run_ac_pc2"), True),
        enable_verify_outputs=_parse_bool(raw.get("enable_verify_outputs"), True),
        enable_check_wa=_parse_bool(raw.get("enable_check_wa"), True),
        enable_check_tle=_parse_bool(raw.get("enable_check_tle"), True),
        enable_check_re=_parse_bool(raw.get("enable_check_re"), True),
        enable_custom_checker_pipeline=_parse_bool(
            raw.get("enable_custom_checker_pipeline"), True
        ),
        enable_interactive_pipeline=_parse_bool(
            raw.get("enable_interactive_pipeline"), True
        ),
        enable_communication_pipeline=_parse_bool(
            raw.get("enable_communication_pipeline"), True
        ),
        enable_output_only_pipeline=_parse_bool(
            raw.get("enable_output_only_pipeline"), True
        ),
    )


def save_config(cfg: AppConfig, config_path: Path | None = None) -> Path:
    path = config_path or CONFIG_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    merged: dict[str, Any] = {}
    if path.is_file():
        try:
            existing = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(existing, dict):
                merged.update(existing)
        except (OSError, json.JSONDecodeError):
            pass
    merged.update(cfg.to_dict())
    path.write_text(
        json.dumps(merged, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path


def resolve_gemini_api_key(
    explicit_key: str | None = None,
    config_path: Path | None = None,
) -> str:
    """Resolve Gemini API key from explicit arg -> config.json -> GEMINI_API_KEY."""
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()

    cfg = load_config(config_path)
    if cfg.gemini_api_key and cfg.gemini_api_key not in _PLACEHOLDER_KEYS:
        return cfg.gemini_api_key

    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key and env_key not in _PLACEHOLDER_KEYS:
        return env_key

    target = config_path or CONFIG_PATH
    raise RuntimeError(
        f'Gemini API key is not configured. Put your key in "gemini_api_key" inside {target} '
        "or set $env:GEMINI_API_KEY."
    )


def resolve_active_model_profile(
    explicit_model: str | None = None,
    *,
    explicit_backend: str | None = None,
    config_path: Path | None = None,
) -> ModelProfile:
    """Resolve the active `ModelProfile` from explicit model/backend, `$GEMINI_MODEL`, or config."""
    cfg = load_config(config_path)
    env_model = os.environ.get("GEMINI_MODEL", "").strip()
    target = (
        explicit_model.strip()
        if explicit_model and explicit_model.strip()
        else env_model or cfg.active_model_profile or cfg.gemini_model or "gemini-4-live"
    )

    matched: ModelProfile | None = None
    for candidate in cfg.models:
        if candidate.id == target or candidate.model_id == target:
            matched = replace(candidate)
            break

    if matched is None:
        inferred_backend, inferred_ver, inferred_think = infer_backend_for_model(target)
        matched = ModelProfile(
            id=target,
            name=target,
            backend=explicit_backend.strip() if explicit_backend and explicit_backend.strip() else inferred_backend,
            model_id=target,
            api_version=inferred_ver,
            thinking_level=inferred_think,
        )
    elif explicit_backend and explicit_backend.strip():
        matched.backend = explicit_backend.strip()

    return matched


def resolve_model_api_key(
    profile: ModelProfile,
    explicit_key: str | None = None,
    config_path: Path | None = None,
) -> str:
    """Resolve API key for a `ModelProfile` (explicit -> profile override -> config/env)."""
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    if profile.api_key and profile.api_key not in _PLACEHOLDER_KEYS:
        return profile.api_key

    if profile.backend == "gemini_web":
        return ""
    if profile.backend in {"antigravity", "genai_live", "genai_standard"}:
        return resolve_gemini_api_key(config_path=config_path)

    env_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if env_key:
        return env_key
    cfg = load_config(config_path)
    if cfg.gemini_api_key and cfg.gemini_api_key not in _PLACEHOLDER_KEYS:
        return cfg.gemini_api_key
    return ""


def upsert_model_profile(
    cfg: AppConfig,
    profile: ModelProfile,
    *,
    set_active: bool = False,
) -> AppConfig:
    """Insert or update a `ModelProfile` inside `cfg.models`."""
    replaced = False
    for idx, existing in enumerate(cfg.models):
        if existing.id == profile.id:
            cfg.models[idx] = replace(profile)
            replaced = True
            break
    if not replaced:
        cfg.models.append(replace(profile))
    if set_active:
        cfg.active_model_profile = profile.id
        cfg.gemini_model = profile.model_id
    return cfg


def remove_model_profile(cfg: AppConfig, profile_id: str) -> AppConfig:
    """Remove a `ModelProfile` by id while ensuring at least one model stays configured."""
    remaining = [m for m in cfg.models if m.id != profile_id]
    if not remaining:
        return cfg
    cfg.models = remaining
    if cfg.active_model_profile == profile_id or not any(
        m.id == cfg.active_model_profile or m.model_id == cfg.gemini_model
        for m in remaining
    ):
        cfg.active_model_profile = remaining[0].id
        cfg.gemini_model = remaining[0].model_id
    return cfg


def resolve_gemini_model(
    explicit_model: str | None = None,
    config_path: Path | None = None,
) -> str:
    return resolve_active_model_profile(
        explicit_model=explicit_model, config_path=config_path
    ).model_id
