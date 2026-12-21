"""Where Shaped Studio keeps its files, and the limits on work it accepts."""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
WEB_DIR = PACKAGE_DIR / "web"
MODEL_PATH = PACKAGE_DIR / "models" / "u2netp.onnx"
MODEL_MD5 = "8e83ca70e441ab06c318d82300c84806"


def home() -> Path:
    """SHAPED_STUDIO_HOME, else ~/ShapedStudio. Read on every call so tests can point it elsewhere."""
    return Path(os.environ.get("SHAPED_STUDIO_HOME") or (Path.home() / "ShapedStudio")).resolve()


def avatars_dir() -> Path:
    return home() / "avatars"


def inbox_dir() -> Path:
    """Drop videos and photos here for agents (MCP) to turn into avatars."""
    return home() / "inbox"


def work_dir() -> Path:
    return home() / "work"


def ensure_dirs() -> None:
    for d in (home(), avatars_dir(), inbox_dir(), work_dir()):
        d.mkdir(parents=True, exist_ok=True)


# Limits: refused when exceeded, never silently clamped.
MAX_SECONDS = 60.0
MAX_WIDTH = 1080          # width of the avatar picture; the stacked frame is twice as tall
MIN_WIDTH = 64
MAX_FPS = 30
MAX_VIDEO_BYTES = 300 * 1024 * 1024
MAX_PHOTO_BYTES = 25 * 1024 * 1024
MAX_TEXT_CHARS = 1000

VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".m4v", ".avi"}
PHOTO_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
