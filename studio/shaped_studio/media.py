"""ffmpeg in and out. Every command is an argument list (no shell), so file names can't inject anything."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Iterator

import numpy as np


class MediaError(ValueError):
    """The file isn't media ffmpeg can read, or ffmpeg failed."""


def find_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if not exe:
        raise MediaError("ffmpeg was not found on PATH. Install it (winget install Gyan.FFmpeg) and try again.")
    return exe


def find_ffprobe() -> str:
    exe = shutil.which("ffprobe")
    if not exe:
        raise MediaError("ffprobe was not found on PATH. It comes with ffmpeg.")
    return exe


def probe(path: Path) -> dict:
    """Streams and duration of a file, or MediaError if it isn't readable media."""
    r = subprocess.run(
        [find_ffprobe(), "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate",
         "-of", "json", str(path)],
        capture_output=True, text=True, timeout=60,
    )
    if r.returncode != 0:
        raise MediaError(f"Not a readable video or picture: {Path(path).name}")
    info = json.loads(r.stdout or "{}")
    streams = info.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if not video:
        raise MediaError(f"No picture in {Path(path).name}.")
    dur = info.get("format", {}).get("duration")
    return {
        "width": int(video.get("width") or 0),
        "height": int(video.get("height") or 0),
        "duration": float(dur) if dur not in (None, "N/A") else None,
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
    }


def even(n: float) -> int:
    return max(2, int(round(n / 2)) * 2)


def fit_size(src_w: int, src_h: int, width: int) -> tuple[int, int]:
    w = even(min(width, src_w))
    h = even(src_h * w / src_w)
    return w, h


def read_frames(path: Path, width: int, height: int, fps: int, max_seconds: float) -> Iterator[np.ndarray]:
    """Decoded frames as BGR arrays of exactly width x height, at fps, for at most max_seconds."""
    cmd = [find_ffmpeg(), "-v", "error", "-i", str(path), "-t", f"{max_seconds:.3f}",
           "-vf", f"fps={fps},scale={width}:{height}:flags=area", "-f", "rawvideo", "-pix_fmt", "bgr24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    size = width * height * 3
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield np.frombuffer(buf, np.uint8).reshape(height, width, 3)
    finally:
        proc.stdout.close()
        proc.kill()
        proc.wait()


class StackedWriter:
    """Writes the Shaped Player format: each frame is the colour picture on top and the outline
    (white = figure) underneath, as one plain H.264 MP4 that plays everywhere, iPhone included."""

    def __init__(self, out: Path, width: int, height: int, fps: int, audio: Path | None = None, audio_from_video: bool = False):
        self.width, self.height = width, height
        self.out = Path(out)
        cmd = [find_ffmpeg(), "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
               "-s", f"{width}x{height * 2}", "-r", str(fps), "-i", "-"]
        if audio is not None:
            cmd += ["-i", str(audio)]
        cmd += ["-map", "0:v:0"]
        if audio is not None:
            cmd += ["-map", "1:a:0?" if audio_from_video else "1:a:0", "-c:a", "aac", "-b:a", "128k", "-shortest"]
        cmd += ["-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
                "-movflags", "+faststart", str(self.out)]
        # ffmpeg's messages go to a file: an unread stderr pipe can fill up and stall ffmpeg while we
        # are still writing frames (the deadlock that froze OpenCinema's 1080p trailer).
        self.log_path = self.out.with_suffix(".ffmpeg.log")
        self._log = open(self.log_path, "wb")
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=self._log)
        self.frames = 0

    def write(self, colour_bgr: np.ndarray, mask: np.ndarray) -> None:
        outline = np.repeat(mask[:, :, None], 3, axis=2)
        self.proc.stdin.write(np.vstack([colour_bgr, outline]).tobytes())
        self.frames += 1

    def close(self) -> None:
        try:
            self.proc.stdin.close()
            rc = self.proc.wait()
        finally:
            self._log.close()
        err = self.log_path.read_text(encoding="utf-8", errors="replace").strip()
        self.log_path.unlink(missing_ok=True)
        if rc != 0 or self.frames == 0:
            raise MediaError(f"ffmpeg could not write the avatar: {err[:400] or 'no frames'}")

    def abort(self) -> None:
        """Stop ffmpeg after a failure, so it never waits for frames that won't come."""
        self.proc.kill()
        self.proc.wait()
        self._log.close()
        self.log_path.unlink(missing_ok=True)


def snapshot(path: Path, out_png: Path, at_s: float = 0.5) -> None:
    subprocess.run([find_ffmpeg(), "-v", "error", "-y", "-ss", f"{at_s:.2f}", "-i", str(path), "-frames:v", "1", str(out_png)],
                   check=True, capture_output=True, timeout=60)
