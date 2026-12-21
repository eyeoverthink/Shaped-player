"""Local speech with the voices built into Windows (System.Speech / SAPI). Text, voice and output path
go to PowerShell as environment variables, never inside the command, so text can't inject anything.
Adapted from OpenCinema's audio engine (same author, MIT)."""

from __future__ import annotations

import os
import subprocess
import wave
from pathlib import Path

import numpy as np


class VoiceError(RuntimeError):
    pass


def list_voices() -> list[str]:
    if os.name != "nt":
        return []
    r = subprocess.run(
        ["powershell", "-NoProfile", "-Command",
         "Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name }"],
        capture_output=True, text=True, timeout=20,
    )
    return [v.strip() for v in r.stdout.splitlines() if v.strip()]


def speak_to_wav(text: str, out_wav: Path, voice: str = "") -> Path:
    clean = " ".join(str(text or "").split())
    if not clean:
        raise VoiceError("There is no text to say.")
    if os.name != "nt":
        raise VoiceError("Speech uses the voices built into Windows; this computer isn't running Windows.")
    out_wav = Path(out_wav)
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        "if ($env:SHAPED_TTS_VOICE) { $s.SelectVoice($env:SHAPED_TTS_VOICE) }; "
        "$s.SetOutputToWaveFile($env:SHAPED_TTS_OUT); "
        "$s.Speak($env:SHAPED_TTS_TEXT); $s.Dispose()"
    )
    env = {**os.environ, "SHAPED_TTS_TEXT": clean, "SHAPED_TTS_VOICE": voice or "", "SHAPED_TTS_OUT": str(out_wav)}
    r = subprocess.run(["powershell", "-NoProfile", "-Command", script], env=env, capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not out_wav.exists() or out_wav.stat().st_size < 100:
        detail = (r.stderr or "").strip().splitlines()[-1:] or ["no audio"]
        raise VoiceError(f"Windows speech failed{' for voice ' + repr(voice) if voice else ''}: {detail[0][:200]}")
    return out_wav


def loudness_per_frame(wav_path: Path, fps: int) -> tuple[np.ndarray, float]:
    """How loud the speech is in each video frame, 0..1, smoothed; and the length in seconds."""
    with wave.open(str(wav_path), "rb") as wf:
        ch, sw, sr, n = wf.getnchannels(), wf.getsampwidth(), wf.getframerate(), wf.getnframes()
        raw = wf.readframes(n)
    if sw != 2:
        raise VoiceError("Unexpected speech format.")
    data = np.frombuffer(raw, np.int16).astype(np.float32) / 32768.0
    if ch > 1:
        data = data.reshape(-1, ch).mean(axis=1)
    seconds = len(data) / float(sr)
    hop = max(1, int(sr / fps))
    frames = max(1, int(np.ceil(len(data) / hop)))
    rms = np.array([np.sqrt(np.mean(data[i * hop:(i + 1) * hop] ** 2)) if len(data[i * hop:(i + 1) * hop]) else 0.0 for i in range(frames)])
    peak = float(np.percentile(rms, 95)) or 1.0
    level = np.clip(rms / peak, 0, 1)
    smooth = np.copy(level)
    for i in range(1, len(smooth)):  # quick attack, slower release, like a jaw
        smooth[i] = level[i] if level[i] > smooth[i - 1] else 0.6 * smooth[i - 1] + 0.4 * level[i]
    return smooth, seconds
