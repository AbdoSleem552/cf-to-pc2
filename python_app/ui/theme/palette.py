"""Claude-inspired dark color palette and status/protocol color maps."""

from __future__ import annotations

RGBA = tuple[int, int, int, int]

PALETTE: dict[str, RGBA] = {
    "bg": (16, 16, 15, 255),
    "sidebar": (23, 23, 21, 255),
    "header": (22, 22, 20, 255),
    "card": (26, 26, 23, 255),
    "subcard": (33, 33, 29, 255),
    "surface": (41, 41, 36, 255),
    "surface_hover": (54, 54, 48, 255),
    "border": (56, 56, 50, 255),
    "border_soft": (43, 43, 38, 255),
    "text": (242, 240, 234, 255),
    "muted": (154, 150, 140, 255),
    "subtle": (106, 104, 96, 255),
    "accent": (217, 119, 87, 255),
    "accent_hover": (232, 134, 102, 255),
    "accent_active": (196, 98, 66, 255),
    "accent_tint": (58, 39, 31, 255),
    "accent_border": (168, 92, 66, 255),
    "blue": (96, 165, 250, 255),
    "success": (16, 185, 129, 255),
    "warn": (245, 158, 11, 255),
    "error": (248, 113, 113, 255),
    "purple": (167, 139, 250, 255),
    "teal": (45, 212, 191, 255),
}

STATUS_RGBA: dict[str, RGBA] = {
    "pending": PALETTE["muted"],
    "queued": PALETTE["muted"],
    "running": PALETTE["accent"],
    "done": PALETTE["success"],
    "skipped": (108, 106, 96, 255),
    "failed": PALETTE["error"],
    "warning": PALETTE["warn"],
}

NODE_TITLE_COLORS: dict[str, tuple[RGBA, RGBA]] = {
    "pending": ((46, 46, 41, 255), (62, 62, 55, 255)),
    "queued": ((46, 46, 41, 255), (62, 62, 55, 255)),
    "running": ((176, 86, 56, 255), (217, 119, 87, 255)),
    "done": ((24, 96, 68, 255), (16, 150, 104, 255)),
    "skipped": ((40, 40, 37, 255), (56, 56, 52, 255)),
    "failed": ((138, 42, 46, 255), (185, 62, 66, 255)),
}

BACKEND_COLORS: dict[str, RGBA] = {
    "gemini_web": PALETTE["teal"],
    "antigravity_cli": PALETTE["success"],
    "codex_cli": (163, 214, 92, 255),
    "qoder_cli": (56, 189, 248, 255),
    "opencode_cli": (52, 211, 153, 255),
    "antigravity": PALETTE["blue"],
    "genai_live": PALETTE["purple"],
    "genai_standard": PALETTE["accent"],
    "openai_compatible": PALETTE["warn"],
}

BACKEND_LABELS: dict[str, str] = {
    "gemini_web": "Gemini Web",
    "antigravity_cli": "Antigravity CLI",
    "codex_cli": "Codex CLI",
    "qoder_cli": "Qoder CLI",
    "opencode_cli": "OpenCode CLI",
    "antigravity": "Antigravity IDE",
    "genai_live": "Gemini Live WS",
    "genai_standard": "Interactions API",
    "openai_compatible": "OpenAI HTTP",
}

__all__ = [
    "BACKEND_COLORS",
    "BACKEND_LABELS",
    "NODE_TITLE_COLORS",
    "PALETTE",
    "RGBA",
    "STATUS_RGBA",
]
