from __future__ import annotations

import json
import os
import shutil
import sys
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any

from ai_bridge.backends import register_key_resolvers
from ai_bridge.models import (
    BACKEND_LABELS,
    THINKING_LEVELS,
    ApiKeyEntry,
    ModelProfile,
    backend_requires_api_key,
    backend_uses_api_key,
    infer_backend_for_model,
)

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

PIPELINE_NODE_CONFIG_FIELDS: tuple[str, ...] = (
    "enable_pdf_extract",
    "enable_ai_detect_type",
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
        ModelProfile(
            id="agy-gemini-4-hydrogen-high",
            name="Gemini 4 Hydrogen High (Agy CLI)",
            backend="antigravity_cli",
            model_id="gemini-4-hydrogen-high",
        ),
        ModelProfile(
            id="agy-gemini-4-hydrogen-medium",
            name="Gemini 4 Hydrogen Medium (Agy CLI)",
            backend="antigravity_cli",
            model_id="gemini-4-hydrogen-medium",
        ),
        ModelProfile(
            id="agy-gemini-4-hydrogen-low",
            name="Gemini 4 Hydrogen Low (Agy CLI)",
            backend="antigravity_cli",
            model_id="gemini-4-hydrogen-low",
        ),
        ModelProfile(
            id="codex-default",
            name="Codex CLI Default (Local codex)",
            backend="codex_cli",
            model_id="default",
        ),
        ModelProfile(
            id="codex-gpt-6-luna",
            name="GPT-6-Luna (Codex CLI)",
            backend="codex_cli",
            model_id="gpt-6-luna",
        ),
        ModelProfile(
            id="codex-gpt-5.6-luna",
            name="GPT-5.6-Luna (Codex CLI)",
            backend="codex_cli",
            model_id="gpt-5.6-luna",
        ),
        ModelProfile(
            id="qoder-auto",
            name="Qoder Auto (Qoder CLI)",
            backend="qoder_cli",
            model_id="Auto",
        ),
        ModelProfile(
            id="qoder-ultimate",
            name="Qoder Ultimate (Qoder CLI)",
            backend="qoder_cli",
            model_id="Ultimate",
        ),
        ModelProfile(
            id="qoder-fast",
            name="Qoder Fast (Qoder CLI)",
            backend="qoder_cli",
            model_id="Fast",
        ),
        ModelProfile(
            id="qoder-qwen4-max",
            name="Qwen4-Max (Qoder CLI)",
            backend="qoder_cli",
            model_id="Qwen4-Max",
        ),
        ModelProfile(
            id="qoder-deepseek-v4-pro",
            name="DeepSeek-V4-Pro (Qoder CLI)",
            backend="qoder_cli",
            model_id="DeepSeek-V4-Pro",
        ),
        ModelProfile(
            id="opencode-deepseek-v4.1-flash-free",
            name="DeepSeek V4.1 Flash Free (OpenCode)",
            backend="opencode_cli",
            model_id="opencode/deepseek-v4.1-flash-free",
        ),
        ModelProfile(
            id="opencode-big-pickle",
            name="Big Pickle (OpenCode)",
            backend="opencode_cli",
            model_id="opencode/big-pickle",
        ),
        ModelProfile(
            id="opencode-hy4-flash-free",
            name="HY4 Flash Free (OpenCode)",
            backend="opencode_cli",
            model_id="opencode/hy4-flash-free",
        ),
        ModelProfile(
            id="opencode-nemotron-3.5-super-vl-free",
            name="Nemotron 3.5 Super VL Free (OpenCode)",
            backend="opencode_cli",
            model_id="opencode/nemotron-3.5-super-vl-free",
        ),
        ModelProfile(
            id="opencode-subq-savant-1.4-free",
            name="SubQ Savant 1.4 Free (OpenCode)",
            backend="opencode_cli",
            model_id="opencode/subq-savant-1.4-free",
        ),
    ]


@dataclass
class AppConfig:
    """Application settings loaded from config.json."""

    gemini_api_key: str = ""
    api_keys: list[ApiKeyEntry] = field(default_factory=list)
    gemini_model: str = "gemini-web"
    active_model_profile: str = ""
    models: list[ModelProfile] = field(default_factory=default_model_profiles)
    ai_max_api_retries: int = 20
    ai_busy_retry_attempts: int = 8
    ai_busy_retry_initial_delay_s: float = 4.0
    solutions_ac_count: int = 2
    solutions_wa_count: int = 2
    solutions_tle_count: int = 2
    solutions_re_count: int = 2
    solutions_request_delay_s: float = 1.2
    solution_languages: str = ""
    pc2_dir: str = ""
    max_ac_for_verify: int = 4
    max_repair_cycles: int = 2
    bridge_host: str = "127.0.0.1"
    bridge_port: int = 8765
    output_dir: str = "dumps"
    problem_db_dir: str = "problems_db"
    app_zoom: float = 1.0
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

    legacy_key = str(raw.get("gemini_api_key") or "").strip()
    parsed_keys: list[ApiKeyEntry] = []
    seen_key_ids: set[str] = set()
    raw_keys = raw.get("api_keys")
    if isinstance(raw_keys, list):
        for idx, item in enumerate(raw_keys, start=1):
            if not isinstance(item, dict):
                continue
            entry = ApiKeyEntry.from_dict(item)
            if not entry.key or entry.key in _PLACEHOLDER_KEYS:
                continue
            if entry.id in seen_key_ids:
                entry.id = f"key-{idx}"
            seen_key_ids.add(entry.id)
            parsed_keys.append(entry)
    if not parsed_keys and legacy_key and legacy_key not in _PLACEHOLDER_KEYS:
        parsed_keys.append(
            ApiKeyEntry(id="key-1", name="Primary Key", key=legacy_key, provider="gemini")
        )
    if parsed_keys and (not legacy_key or legacy_key in _PLACEHOLDER_KEYS):
        legacy_key = parsed_keys[0].key

    return AppConfig(
        gemini_api_key=legacy_key,
        api_keys=parsed_keys,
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
        solutions_request_delay_s=max(
            0.0, float(raw.get("solutions_request_delay_s", 1.2))
        ),
        solution_languages=str(raw.get("solution_languages") or "").strip(),
        pc2_dir=str(raw.get("pc2_dir") or "").strip(),
        max_ac_for_verify=min(4, max(1, int(raw.get("max_ac_for_verify", 4)))),
        max_repair_cycles=min(5, max(0, int(raw.get("max_repair_cycles", 2)))),
        bridge_host=str(raw.get("bridge_host") or "127.0.0.1").strip(),
        bridge_port=int(raw.get("bridge_port") or 8765),
        output_dir=str(raw.get("output_dir") or "dumps").strip(),
        problem_db_dir=str(raw.get("problem_db_dir") or "problems_db").strip(),
        app_zoom=min(1.5, max(0.75, float(raw.get("app_zoom", 1.0)))),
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


def _sync_primary_gemini_key(cfg: AppConfig) -> None:
    """Keep legacy `gemini_api_key` aligned with the highest-priority saved key."""
    gem_first = next(
        (
            k.key
            for k in cfg.api_keys
            if k.key and k.key not in _PLACEHOLDER_KEYS and k.provider in {"gemini", "all", ""}
        ),
        "",
    )
    if gem_first:
        cfg.gemini_api_key = gem_first
    elif cfg.api_keys and cfg.api_keys[0].key not in _PLACEHOLDER_KEYS:
        cfg.gemini_api_key = cfg.api_keys[0].key
    elif not cfg.api_keys:
        # Leave empty when all vault keys were deleted
        cfg.gemini_api_key = ""


def resolve_gemini_api_key(
    explicit_key: str | None = None,
    config_path: Path | None = None,
) -> str:
    """Resolve Gemini API key from explicit arg -> saved vault first key -> config -> env."""
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()

    cfg = load_config(config_path)
    for k in cfg.api_keys:
        if k.key and k.key not in _PLACEHOLDER_KEYS and k.provider in {"gemini", "all", ""}:
            return k.key
    for k in cfg.api_keys:
        if k.key and k.key not in _PLACEHOLDER_KEYS:
            return k.key
    if cfg.gemini_api_key and cfg.gemini_api_key not in _PLACEHOLDER_KEYS:
        return cfg.gemini_api_key

    env_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if env_key and env_key not in _PLACEHOLDER_KEYS:
        return env_key

    target = config_path or CONFIG_PATH
    raise RuntimeError(
        f'Gemini API key is not configured. Add an API key in AI Credentials & Retries ({target}) '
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
        else env_model or cfg.active_model_profile or cfg.gemini_model or "gemini-web"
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
    """Resolve API key: explicit -> key-free -> inline override -> assigned vault key -> first key -> env."""
    if explicit_key and explicit_key.strip():
        return explicit_key.strip()
    if not backend_uses_api_key(profile.backend):
        return ""
    if profile.api_key and profile.api_key not in _PLACEHOLDER_KEYS:
        return profile.api_key

    cfg = load_config(config_path)
    if profile.api_key_id:
        for entry in cfg.api_keys:
            if (
                entry.id == profile.api_key_id or entry.name == profile.api_key_id
            ) and entry.key and entry.key not in _PLACEHOLDER_KEYS:
                return entry.key

    if backend_requires_api_key(profile.backend):
        return resolve_gemini_api_key(config_path=config_path)

    # OpenAI-compatible HTTP: prefer explicit OPENAI_API_KEY env, matching vault key, or first key
    env_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if env_key:
        return env_key
    for entry in cfg.api_keys:
        if entry.key and entry.key not in _PLACEHOLDER_KEYS and entry.provider in {"openai", "all"}:
            return entry.key
    if cfg.api_keys and cfg.api_keys[0].key and cfg.api_keys[0].key not in _PLACEHOLDER_KEYS:
        return cfg.api_keys[0].key
    if cfg.gemini_api_key and cfg.gemini_api_key not in _PLACEHOLDER_KEYS:
        return cfg.gemini_api_key
    return ""


def upsert_api_key(
    cfg: AppConfig,
    entry: ApiKeyEntry,
    *,
    make_first: bool = False,
) -> AppConfig:
    """Insert or update a named `ApiKeyEntry` inside `cfg.api_keys`."""
    clean_id = entry.id.strip() or f"key-{len(cfg.api_keys) + 1}"
    item = replace(entry, id=clean_id, name=entry.name.strip() or clean_id, key=entry.key.strip())
    existing_idx = next(
        (idx for idx, existing in enumerate(cfg.api_keys) if existing.id == item.id),
        None,
    )
    if existing_idx is not None:
        if make_first:
            cfg.api_keys.pop(existing_idx)
            cfg.api_keys.insert(0, item)
        else:
            cfg.api_keys[existing_idx] = item
    elif make_first:
        cfg.api_keys.insert(0, item)
    else:
        cfg.api_keys.append(item)
    _sync_primary_gemini_key(cfg)
    return cfg


def set_first_api_key(cfg: AppConfig, key_id: str) -> AppConfig:
    """Move an existing `ApiKeyEntry` to index 0 (default first key for Auto models)."""
    idx = next((i for i, item in enumerate(cfg.api_keys) if item.id == key_id), None)
    if idx is not None and idx > 0:
        item = cfg.api_keys.pop(idx)
        cfg.api_keys.insert(0, item)
        _sync_primary_gemini_key(cfg)
    return cfg


def remove_api_key(cfg: AppConfig, key_id: str) -> AppConfig:
    """Delete an `ApiKeyEntry` by id and reset any models pinned to it back to First Key."""
    cfg.api_keys = [item for item in cfg.api_keys if item.id != key_id]
    for model in cfg.models:
        if model.api_key_id == key_id:
            model.api_key_id = ""
    _sync_primary_gemini_key(cfg)
    return cfg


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


register_key_resolvers(
    gemini_resolver=resolve_gemini_api_key,
    model_resolver=resolve_model_api_key,
)

__all__ = [
    "BACKEND_LABELS",
    "BUNDLE_ROOT",
    "CONFIG_PATH",
    "DUMP_OPTION_CONFIG_FIELDS",
    "IS_FROZEN",
    "PIPELINE_NODE_CONFIG_FIELDS",
    "REPO_ROOT",
    "THINKING_LEVELS",
    "ApiKeyEntry",
    "AppConfig",
    "ModelProfile",
    "backend_requires_api_key",
    "backend_uses_api_key",
    "default_model_profiles",
    "infer_backend_for_model",
    "load_config",
    "remove_api_key",
    "remove_model_profile",
    "resolve_active_model_profile",
    "resolve_gemini_api_key",
    "resolve_gemini_model",
    "resolve_model_api_key",
    "resolve_python_executable",
    "save_config",
    "set_first_api_key",
    "upsert_api_key",
    "upsert_model_profile",
]
