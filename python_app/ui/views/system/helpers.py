"""Shared metadata constants and key/profile inspection helpers for System pages."""

from __future__ import annotations

from ai_bridge.models import (
    ApiKeyEntry,
    ModelProfile,
    backend_requires_api_key,
    backend_uses_api_key,
)

from ....studio import StudioController, SystemSubtab
from ...theme import BACKEND_COLORS, BACKEND_LABELS, PALETTE, RGBA

NODE_COLUMNS: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
    (
        "AI Preparation & Tests",
        (
            ("enable_pdf_extract", "Extract PDF Statement (AI)"),
            ("enable_ai_detect_type", "Detect Problem Type (AI)"),
            ("enable_ai_generate_tests", "Generate Standard Tests (AI)"),
            ("enable_dump_solutions", "Dump CF Solutions (AC/WA/TLE/RE)"),
            ("enable_dump_standings", "Dump CF Standings (Virtual Teams)"),
        ),
    ),
    (
        "PC^2 Execution & Verification",
        (
            ("enable_run_ac_pc2", "Run AC Solutions in PC^2"),
            ("enable_verify_outputs", "Verify & Average Outputs"),
            ("enable_check_wa", "Check WA Solutions in PC^2"),
            ("enable_check_tle", "Check TLE Solutions in PC^2"),
            ("enable_check_re", "Check RE Solutions in PC^2"),
        ),
    ),
    (
        "Specialized Problem Branches",
        (
            ("enable_custom_checker_pipeline", "Custom Checker Pipeline"),
            ("enable_interactive_pipeline", "Interactive Pipeline"),
            ("enable_communication_pipeline", "Communication Pipeline"),
            ("enable_output_only_pipeline", "Output-Only Pipeline"),
            ("enable_polygon_testlib", "Polygon Testlib C++ (AI)"),
        ),
    ),
)

PROTOCOL_FILTERS: tuple[tuple[str, str], ...] = (
    ("all", "All"),
    ("gemini_web", "Web Tab"),
    ("antigravity_cli", "Agy CLI"),
    ("codex_cli", "Codex"),
    ("qoder_cli", "Qoder"),
    ("opencode_cli", "OpenCode"),
    ("antigravity", "Agent SDK"),
    ("genai_live", "Live WS"),
    ("genai_standard", "Interactions"),
    ("openai_compatible", "OpenAI"),
)

SYSTEM_SUBTABS: tuple[tuple[SystemSubtab, str], ...] = (
    ("models", "Models"),
    ("credentials", "API Keys"),
    ("settings", "Preferences"),
)


def mask_api_key(secret: str) -> str:
    clean = secret.strip()
    if not clean:
        return "(empty)"
    if len(clean) >= 10:
        return f"{clean[:4]}...{clean[-4:]}"
    return "•" * len(clean)


def resolve_first_vault_key(ctrl: StudioController, backend: str) -> ApiKeyEntry | None:
    want = (
        {"openai", "all"}
        if backend == "openai_compatible"
        else {"gemini", "all", ""}
    )
    for entry in ctrl.config.api_keys:
        if entry.key.strip() and entry.provider.strip().lower() in want:
            return entry
    for entry in ctrl.config.api_keys:
        if entry.key.strip():
            return entry
    return None


def has_usable_key_for_profile(ctrl: StudioController, prof: ModelProfile) -> bool:
    if not backend_uses_api_key(prof.backend):
        return True
    if prof.api_key.strip():
        return True
    if prof.api_key_id.strip():
        for entry in ctrl.config.api_keys:
            if (
                entry.id == prof.api_key_id or entry.name == prof.api_key_id
            ) and entry.key.strip():
                return True
    return bool(
        resolve_first_vault_key(ctrl, prof.backend)
        or ctrl.config.gemini_api_key.strip()
    )


def resolve_key_source_label(ctrl: StudioController, prof: ModelProfile) -> str:
    if not backend_uses_api_key(prof.backend):
        return "No key"
    if prof.api_key.strip():
        return "Inline key"
    if prof.api_key_id.strip():
        for idx, entry in enumerate(ctrl.config.api_keys, start=1):
            if entry.id == prof.api_key_id or entry.name == prof.api_key_id:
                return f"#{idx} {entry.name}"
    first = resolve_first_vault_key(ctrl, prof.backend)
    if first is not None:
        idx = ctrl.config.api_keys.index(first) + 1
        return f"Auto (#{idx} {first.name})"
    if ctrl.config.gemini_api_key.strip():
        return "Global key"
    return "KEY NEEDED" if backend_requires_api_key(prof.backend) else "Optional"


def profile_summary(
    ctrl: StudioController, prof: ModelProfile
) -> tuple[str, RGBA, str, RGBA, str]:
    """Compute display protocol, color, readiness status, and route hint for a profile."""
    proto_col = BACKEND_COLORS.get(prof.backend, PALETTE["muted"])
    proto_lbl = BACKEND_LABELS.get(prof.backend, prof.backend)
    needs_key = backend_requires_api_key(prof.backend) and not (
        has_usable_key_for_profile(ctrl, prof)
    )
    status_lbl = "KEY NEEDED" if needs_key else "READY"
    status_col = PALETTE["warn"] if needs_key else PALETTE["success"]

    route_parts: list[str] = []
    if prof.thinking_level:
        route_parts.append(f"Thinking {prof.thinking_level}")
    if prof.api_version:
        route_parts.append(prof.api_version)
    if prof.backend == "gemini_web":
        route_parts.append("Zero-key Chrome session")
    elif prof.backend == "antigravity_cli":
        route_parts.append("Local agy CLI (zero-key)")
    elif prof.backend == "codex_cli":
        route_parts.append("Local codex CLI (zero-key)")
    elif prof.backend == "qoder_cli":
        route_parts.append("Local qodercli CLI (zero-key)")
    elif prof.backend == "opencode_cli":
        route_parts.append("Local opencode CLI (zero-key)")
    elif prof.backend in {"antigravity", "genai_live", "genai_standard"}:
        route_parts.append(resolve_key_source_label(ctrl, prof))
    else:
        endpoint = prof.base_url or "OpenAI-compatible endpoint"
        key_lbl = resolve_key_source_label(ctrl, prof)
        route_parts.append(f"{endpoint} ({key_lbl})")
    return proto_lbl, proto_col, status_lbl, status_col, " · ".join(route_parts)
