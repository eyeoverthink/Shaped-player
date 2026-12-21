"""Make shaped avatars and keep them in the library.

- make_cutout: a webcam recording or any video -> the person, cut out, as a stacked Shaped Player MP4.
- make_talking: one photo + a line of text -> the person speaking it with a local Windows voice. The jaw
  and head move with the loudness of the speech. This is audio-driven motion, not true lip-sync.
"""

from __future__ import annotations

import json
import math
import re
import time
import uuid
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from . import config
from .matte import TemporalMatte, keep_main_figure, raw_mask
from .media import MediaError, StackedWriter, even, fit_size, probe, read_frames
from .voice import loudness_per_frame, speak_to_wav

AVATAR_ID = re.compile(r"av_[0-9a-f]{10}")


# ── library ───────────────────────────────────────────────────────────────────

def check_avatar_id(avatar_id: Any) -> str:
    aid = str(avatar_id or "")
    if not AVATAR_ID.fullmatch(aid):
        raise ValueError("Unknown avatar id.")
    return aid


def _new_dir() -> tuple[str, Path]:
    aid = "av_" + uuid.uuid4().hex[:10]
    d = config.avatars_dir() / aid
    d.mkdir(parents=True, exist_ok=False)
    return aid, d


def _save_meta(d: Path, meta: dict) -> dict:
    (d / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return meta


def _public(meta: dict) -> dict:
    aid = meta["id"]
    return {**meta, "video_url": f"/avatars/{aid}/avatar.mp4", "poster_url": f"/avatars/{aid}/poster.png",
            "file": str(config.avatars_dir() / aid / "avatar.mp4")}


def list_avatars() -> list[dict]:
    out = []
    for m in sorted(config.avatars_dir().glob("av_*/meta.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            out.append(_public(json.loads(m.read_text(encoding="utf-8"))))
        except (OSError, ValueError):
            continue
    return out


def get_avatar(avatar_id: str) -> dict:
    aid = check_avatar_id(avatar_id)
    p = config.avatars_dir() / aid / "meta.json"
    if not p.is_file():
        raise ValueError("Unknown avatar id.")
    return _public(json.loads(p.read_text(encoding="utf-8")))


def delete_avatar(avatar_id: str) -> None:
    d = config.avatars_dir() / check_avatar_id(avatar_id)
    if not d.is_dir():
        raise ValueError("Unknown avatar id.")
    for f in d.iterdir():
        f.unlink()
    d.rmdir()


def embed_snippet(avatar_id: str, corner: str = "bottom-right", width: int = 320) -> str:
    check_avatar_id(avatar_id)
    if corner not in {"bottom-right", "bottom-left", "top-right", "top-left", "inline"}:
        raise ValueError("corner must be bottom-right, bottom-left, top-right, top-left or inline.")
    width = int(width)
    if not 80 <= width <= 1200:
        raise ValueError("width must be between 80 and 1200 pixels.")
    return ('<script src="shaped-player.js"></script>\n'
            f'<shaped-player src="{avatar_id}.mp4" corner="{corner}" width="{width}" movable controls></shaped-player>')


def _poster(colour: np.ndarray, mask: np.ndarray, out: Path) -> None:
    rgba = np.dstack([colour, mask])
    cv2.imwrite(str(out), rgba)


def _check_size(width: int) -> int:
    width = int(width)
    if not config.MIN_WIDTH <= width <= config.MAX_WIDTH:
        raise ValueError(f"width must be between {config.MIN_WIDTH} and {config.MAX_WIDTH} pixels.")
    return width


def _check_seconds(seconds: float) -> float:
    seconds = float(seconds)
    if not 0.5 <= seconds <= config.MAX_SECONDS:
        raise ValueError(f"An avatar can be 0.5 to {config.MAX_SECONDS:g} seconds long.")
    return seconds


# ── cut-out from a video or a webcam recording ────────────────────────────────

def make_cutout(video: Path, name: str = "", width: int = 540, fps: int = 25, max_seconds: float = 20.0, source: str = "video") -> dict:
    width, max_seconds = _check_size(width), _check_seconds(max_seconds)
    if not 1 <= int(fps) <= config.MAX_FPS:
        raise ValueError(f"fps must be between 1 and {config.MAX_FPS}.")
    info = probe(Path(video))
    if not info["width"] or not info["height"]:
        raise MediaError("The video has no picture size.")
    w, h = fit_size(info["width"], info["height"], width)
    aid, d = _new_dir()
    writer = None
    try:
        matte = TemporalMatte()
        writer = StackedWriter(d / "avatar.mp4", w, h, int(fps), audio=Path(video) if info["has_audio"] else None, audio_from_video=True)
        poster_done = False
        t0 = time.time()
        for i, frame in enumerate(read_frames(Path(video), w, h, int(fps), max_seconds)):
            mask = matte(frame)
            writer.write(frame, mask)
            if not poster_done and (i >= fps // 2 or i == 0):
                _poster(frame, mask, d / "poster.png")
                poster_done = i >= fps // 2
        writer.close()
        out = probe(d / "avatar.mp4")
        meta = {
            "id": aid, "name": name.strip()[:80] or Path(video).stem[:80] or "Avatar", "kind": "cutout", "source": source,
            "width": w, "height": h, "fps": int(fps), "seconds": round(out["duration"] or writer.frames / fps, 2),
            "frames": writer.frames, "has_audio": out["has_audio"], "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "build_seconds": round(time.time() - t0, 1),
        }
        return _public(_save_meta(d, meta))
    except Exception:
        if writer is not None and writer.proc.poll() is None:
            writer.abort()
        _remove_partial(d)
        raise


# ── talking avatar from one photo ─────────────────────────────────────────────

def _head_geometry(mask: np.ndarray) -> dict:
    """Where the head and mouth are, from the outline alone (no face model): the head is the narrow
    top of the figure, the shoulders start where it widens; the mouth sits ~78% down the head."""
    m, box = keep_main_figure(mask)
    if box is None:
        raise ValueError("No person was found in the photo.")
    x, y, bw, bh = box
    rows = (m > 127)
    widths = rows.sum(axis=1)
    top = y
    ref = np.median(widths[top: top + max(3, bh // 5)]) or 1
    chin = y + int(bh * 0.6)
    for r in range(top + bh // 6, y + bh):
        if widths[r] > 1.55 * ref:
            chin = r
            break
    head_h = max(10, chin - top)
    mouth_y = top + int(head_h * 0.80)
    cols = np.where(rows[mouth_y])[0]
    cx = int((cols.min() + cols.max()) / 2) if len(cols) else x + bw // 2
    head_w = int(ref)
    return {"top": top, "chin": chin, "head_h": head_h, "mouth_y": mouth_y, "cx": cx, "mouth_w": max(6, int(head_w * 0.22)), "box": box}


def _jaw(colour: np.ndarray, mask: np.ndarray, g: dict, opening: float) -> tuple[np.ndarray, np.ndarray]:
    """Open the jaw by `opening` pixels: pull the chin area down, leave a dark mouth gap."""
    if opening < 0.5:
        return colour, mask
    h, w = mask.shape
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    rx = g["mouth_w"] * 1.9
    ry = (g["chin"] - g["mouth_y"]) * 1.4 + opening
    nx = (xs - g["cx"]) / rx
    ny = (ys - g["mouth_y"]) / max(ry, 1)
    inside = (nx ** 2 + ny ** 2 < 1) & (ys >= g["mouth_y"])
    fall = np.clip(1 - (nx ** 2 + ny ** 2), 0, 1)
    shift = np.where(inside, opening * fall, 0).astype(np.float32)
    map_y = ys - shift
    colour2 = cv2.remap(colour, xs, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    mask2 = cv2.remap(mask, xs, map_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
    gap = np.zeros_like(mask)
    cv2.ellipse(gap, (g["cx"], int(g["mouth_y"] + opening * 0.45)), (g["mouth_w"], max(1, int(opening * 0.55))), 0, 0, 360, 255, -1)
    gap = cv2.GaussianBlur(gap, (5, 5), 0).astype(np.float32)[:, :, None] / 255.0
    mouth = np.array([30, 22, 48], np.float32)  # BGR: dark, slightly red
    colour2 = (colour2 * (1 - gap * 0.9) + mouth * gap * 0.9).astype(np.uint8)
    return colour2, mask2


def make_talking(photo: Path, text: str, voice: str = "", name: str = "", width: int = 540, fps: int = 25) -> dict:
    width = _check_size(width)
    if not 1 <= int(fps) <= config.MAX_FPS:
        raise ValueError(f"fps must be between 1 and {config.MAX_FPS}.")
    text = " ".join(str(text or "").split())
    if not text or len(text) > config.MAX_TEXT_CHARS:
        raise ValueError(f"Give the avatar 1 to {config.MAX_TEXT_CHARS} characters to say.")
    img = cv2.imread(str(photo), cv2.IMREAD_COLOR)
    if img is None:
        raise MediaError(f"Not a readable picture: {Path(photo).name}")
    w, h = fit_size(img.shape[1], img.shape[0], width)
    img = cv2.resize(img, (w, h), interpolation=cv2.INTER_AREA)
    base_mask, _ = keep_main_figure(raw_mask(img))
    geo = _head_geometry(base_mask)

    aid, d = _new_dir()
    writer = None
    try:
        wav = speak_to_wav(text, config.work_dir() / f"{aid}.wav", voice)
        level, seconds = loudness_per_frame(wav, int(fps))
        _check_seconds(seconds + 0.6)
        lead = int(0.3 * fps)
        levels = np.concatenate([np.zeros(lead), level, np.zeros(lead)])
        # Pad the speech with the same lead-in/out silence so sound and picture stay in sync.
        padded = config.work_dir() / f"{aid}_padded.wav"
        _pad_wav(wav, padded, 0.3)
        writer = StackedWriter(d / "avatar.mp4", w, h, int(fps), audio=padded)
        t0 = time.time()
        max_open = geo["head_h"] * 0.075
        pivot = (float(geo["cx"]), float(h))
        for i, a in enumerate(levels):
            t = i / fps
            colour, mask = _jaw(img, base_mask, geo, a * max_open)
            angle = 0.9 * math.sin(2 * math.pi * 0.17 * t) + 0.6 * a * math.sin(2 * math.pi * 1.3 * t)
            lift = -1.8 * a + 1.2 * math.sin(2 * math.pi * 0.25 * t)
            scale = 1.0 + 0.006 * math.sin(2 * math.pi * 0.25 * t)
            mat = cv2.getRotationMatrix2D(pivot, angle, scale)
            mat[1, 2] += lift
            colour = cv2.warpAffine(colour, mat, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
            mask = cv2.warpAffine(mask, mat, (w, h), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=0)
            writer.write(colour, mask)
            if i == lead:
                _poster(colour, mask, d / "poster.png")
        writer.close()
        if not (d / "poster.png").exists():
            _poster(img, base_mask, d / "poster.png")
        out = probe(d / "avatar.mp4")
        meta = {
            "id": aid, "name": name.strip()[:80] or Path(photo).stem[:80] or "Talking avatar", "kind": "talking", "source": "photo",
            "text": text, "voice": voice or "default", "width": w, "height": h, "fps": int(fps),
            "seconds": round(out["duration"] or len(levels) / fps, 2), "frames": writer.frames, "has_audio": out["has_audio"],
            "motion": "audio-driven jaw and head motion (not true lip-sync)",
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "build_seconds": round(time.time() - t0, 1),
        }
        return _public(_save_meta(d, meta))
    except Exception:
        if writer is not None and writer.proc.poll() is None:
            writer.abort()
        _remove_partial(d)
        raise
    finally:
        for f in config.work_dir().glob(f"{aid}*.wav"):
            f.unlink(missing_ok=True)


def _pad_wav(src: Path, dst: Path, pad_s: float) -> None:
    import wave

    with wave.open(str(src), "rb") as r:
        params, frames = r.getparams(), r.readframes(r.getnframes())
    silence = b"\x00" * int(params.framerate * pad_s) * params.sampwidth * params.nchannels
    with wave.open(str(dst), "wb") as wv:
        wv.setparams(params)
        wv.writeframes(silence + frames + silence)


def _remove_partial(d: Path) -> None:
    if d.is_dir():
        for f in d.iterdir():
            f.unlink(missing_ok=True)
        d.rmdir()


__all__ = ["make_cutout", "make_talking", "list_avatars", "get_avatar", "delete_avatar", "embed_snippet", "check_avatar_id", "even"]
