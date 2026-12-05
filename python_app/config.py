from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = REPO_ROOT / "config.json"

_PLACEHOLDER_KEYS = {"", "YOUR_API_KEY", "YOUR_GEMINI_API_KEY", "PASTE_API_KEY_HERE"}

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
class AppConfig:
    """Application settings loaded from config.json."""

    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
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

    return AppConfig(
        gemini_api_key=str(raw.get("gemini_api_key") or "").strip(),
        gemini_model=str(raw.get("gemini_model") or "gemini-4-hydrogen").strip(),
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


def resolve_gemini_model(
    explicit_model: str | None = None,
    config_path: Path | None = None,
) -> str:
    if explicit_model and explicit_model.strip():
        return explicit_model.strip()

    env_model = os.environ.get("GEMINI_MODEL", "").strip()
    if env_model:
        return env_model

    return load_config(config_path).gemini_model or "gemini-4-hydrogen"
