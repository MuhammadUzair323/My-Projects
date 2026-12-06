"""Text-to-speech via a Piper shell-out.

Piper writes raw 22050 Hz 16-bit PCM to stdout; we wrap it, resample
to WAV, and hand the bytes to an injected ``audio_sink`` callable. If
the binary or model is absent, ``speak`` becomes a silent no-op so the
assistant still functions with eyes-only (HUD) output.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
from pathlib import Path
from typing import Callable, Optional

from ..core.config import Config, get_config

log = logging.getLogger("cairo.voice.tts")


class TextToSpeech:
    """Optional Piper-backed voice. Graceful no-op when unavailable."""

    def __init__(self, config: Optional[Config] = None,
                 audio_sink: Optional[Callable[[bytes], None]] = None,
                 piper_binary: Optional[str] = None):
        cfg = config or get_config()
        self._config = cfg
        self.audio_sink = audio_sink
        self.enabled = bool(cfg.voice_enabled)
        self._binary = self._resolve_binary(piper_binary)
        self._model = Path(cfg.piper_model_path) if cfg.piper_model_path else None
        self.available = self.enabled and self._binary is not None and \
            bool(self._model and self._model.is_file())

    @staticmethod
    def _resolve_binary(pref: Optional[str]) -> Optional[str]:
        if pref and shutil.which(pref):
            return pref
        return shutil.which("piper")

    def _synthesize(self, text: str) -> Optional[bytes]:
        if not self.available:
            return None
        try:
            proc = subprocess.run(
                [self._binary, "--model", str(self._model)],
                input=text.encode("utf-8"),
                capture_output=True, timeout=30.0)
            if proc.returncode != 0:
                log.warning("piper rc=%s: %s", proc.returncode,
                            proc.stderr[:200].decode(errors="ignore"))
                return None
            return _wrap_wav_16k_22050(proc.stdout)
        except (subprocess.SubprocessError, OSError) as exc:
            log.warning("piper failed: %s", exc)
            return None

    def speak(self, text: str) -> bool:
        """Speak *text*. Returns True when audio actually produced."""
        if not text.strip() or not self.enabled:
            return False
        data = self._synthesize(text)
        if data and self.audio_sink:
            self.audio_sink(data)
        return bool(data)


def _wrap_wav_16k_22050(pcm: bytes) -> bytes:
    """Piper emits raw 16-bit mono 22050 Hz; wrap into a WAV header."""
    import wave
    import io
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(22050)
        w.writeframes(pcm)
    return buf.getvalue()
