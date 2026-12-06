"""Speech-to-text via whisper shell-out, plus a dependency-free VAD.

The VAD (energy gate) decides *when* to start/stop recording without
any audio SDK. The host injects an ``AudioCapture`` that yields raw
16-bit mono PCM; we accumulate until silence, then hand the buffer to
whisper when it is present. Without whisper, ``transcribe`` returns an
empty string so the turn can still proceed silently.
"""
from __future__ import annotations

import logging
import shutil
import struct
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, List, Optional

from ..core.config import Config, get_config

log = logging.getLogger("cairo.voice.stt")

SAMPLE_RATE = 16000
SAMPLE_WIDTH = 2          # bytes (16-bit)
CHANNELS = 1


class AudioCapture:
    """Interface the desktop host implements (MicroPhone, virtual dev)."""

    def open(self) -> None:
        raise NotImplementedError

    def read(self) -> bytes:
        """Return one block of raw 16-bit mono PCM (may be empty)."""
        raise NotImplementedError

    def close(self) -> None:
        raise NotImplementedError


class VAD:
    """Energy-gate voice activity detector over 16-bit PCM frames.

    A frame is 'voice' when its RMS energy clears the noise floor.
    We open on sustained voice, close after ``silence_seconds`` of
    quiet, and stop unconditionally at ``max_seconds``.
    """

    def __init__(self, silence_seconds: float = 1.6,
                 max_seconds: float = 20.0,
                 noise_floor_gain: float = 2.2):
        self.silence_seconds = silence_seconds
        self.max_seconds = max_seconds
        self.noise_floor_gain = noise_floor_gain
        self._noise_floor: Optional[float] = None
        self._voice_active = False
        self._last_voice_at = 0.0

    @staticmethod
    def _frame_rms(pcm: bytes) -> float:
        n = len(pcm) // SAMPLE_WIDTH
        if n == 0:
            return 0.0
        samples = struct.unpack(f"<{n}h", pcm[: n * SAMPLE_WIDTH])
        return (sum(s * s for s in samples) / n) ** 0.5

    def feed(self, pcm: bytes, frame_seconds: float) -> int:
        """Feed one frame; returns the VAD state (0 idle, 1 in-utterance)."""
        rms = self._frame_rms(pcm)
        if self._noise_floor is None:
            self._noise_floor = rms * self.noise_floor_gain or 1.0
        now = frame_seconds
        if rms > self._noise_floor:
            if not self._voice_active:
                self._voice_active = True
            self._last_voice_at = now
        if self._voice_active:
            if now - self._last_voice_at > self.silence_seconds:
                self._voice_active = False
            elif now > self.max_seconds:
                self._voice_active = False
        return 1 if self._voice_active else 0


@dataclass
class _Accumulator:
    frames: List[bytes] = field(default_factory=list)
    in_utterance: bool = False

    def pcm(self) -> bytes:
        return b"".join(self.frames)


class SpeechToText:
    """whisper shell-out fronted by a VAD. Graceful no-op when absent."""

    def __init__(self, config: Optional[Config] = None,
                 whisper_binary: Optional[str] = None,
                 capture: Optional[AudioCapture] = None,
                 on_transcript: Optional[Callable[[str], None]] = None):
        cfg = config or get_config()
        self._config = cfg
        self.capture = capture
        self.on_transcript = on_transcript
        self.vad = VAD(cfg.vad_silence_seconds, cfg.vad_max_seconds,
                       cfg.vad_noise_floor_gain)
        self._binary = self._resolve_binary(whisper_binary)
        self.model = cfg.whisper_model
        self.available = self._binary is not None and capture is not None

    @staticmethod
    def _resolve_binary(pref: Optional[str]) -> Optional[str]:
        if pref and shutil.which(pref):
            return pref
        return (shutil.which("whisper-cli") or shutil.which("whisper-cpp")
                or shutil.which("whisper"))

    # -- transcription ------------------------------------------------------
    def transcribe(self, pcm: bytes) -> str:
        """Run whisper over raw 16-bit mono PCM; empty when unavailable."""
        if not self._binary or len(pcm) < SAMPLE_RATE * SAMPLE_WIDTH:
            return ""
        wav = _wrap_wav_16bit_16k(pcm)
        with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
            f.write(wav)
            tmp = f.name
        try:
            proc = subprocess.run(
                [self._binary, "-m", f"models/{self.model}.bin",
                 "-f", tmp, "-l", "en"],
                capture_output=True, text=True, timeout=60.0)
            return (proc.stdout or "").strip()
        except (subprocess.SubprocessError, OSError) as exc:
            log.warning("whisper failed: %s", exc)
            return ""
        finally:
            try:
                Path(tmp).unlink(missing_ok=True)
            except OSError:
                pass

    # -- VAD loop -------------------------------------------------------------
    def collect_until_silence(self, max_seconds: Optional[float] = None) -> str:
        """Record until the VAD settles; return the transcript.

        No-op (empty string) when the capture device or whisper binary is
        missing, so voice is always an optional overlay.
        """
        if not (self.capture and self._binary):
            return ""
        cap = self.capture
        limit = max_seconds or self.vad.max_seconds
        acc = _Accumulator()
        cap.open()
        try:
            import time as _time
            elapsed = 0.0
            state = 0
            stall = 0.0
            while elapsed < limit:
                pcm = cap.read()
                if not pcm:
                    stall += 0.05
                    if stall > 2.0:      # capture device stalled
                        break
                    _time.sleep(0.05)
                    continue
                stall = 0.0
                state = self.vad.feed(pcm, elapsed)
                if state:
                    acc.frames.append(pcm)
                elapsed += self._frame_seconds(pcm)
                if state == 0 and acc.in_utterance:
                    break
                acc.in_utterance = bool(state)
        finally:
            cap.close()
        text = self.transcribe(acc.pcm())
        if text and self.on_transcript:
            self.on_transcript(text)
        return text

    def _frame_seconds(self, pcm: bytes) -> float:
        return max(1, len(pcm) // SAMPLE_WIDTH) / SAMPLE_RATE


def _wrap_wav_16bit_16k(pcm: bytes) -> bytes:
    import wave
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(CHANNELS)
        w.setsampwidth(SAMPLE_WIDTH)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(pcm)
    return buf.getvalue()
