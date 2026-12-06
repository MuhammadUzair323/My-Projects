"""Voice event-bus glue and a lightweight hotkey-arming thread.

``VoiceEvents`` publishes the assistant's voice lifecycle onto the
core event bus so the HUD and other subsystems can react (mouth moving,
listening badge, TTS start/stop). ``HotkeyArmer`` is a cooperative
thread that the host can use to arm/disarm the push-to-talk state
without needing a global keyboard hook (which is host-specific).
"""
from __future__ import annotations

import threading
import time
from typing import Callable, Dict, Optional

from ..core.event_bus import EventBus
from .stt import AudioCapture, SpeechToText, VAD
from .tts import TextToSpeech


class VoiceEvents:
    """Publishes voice lifecycle events to the event bus under
    channel ``"voice"``."""

    CHANNEL = "voice"
    K_LISTENING = "listening"
    K_TRANSCRIPT = "transcript"
    K_SPEAKING = "speaking"
    K_SILENT = "silent"

    def __init__(self, bus: Optional[EventBus] = None):
        from ..core.event_bus import get_bus
        self.bus = bus or get_bus()

    def listening(self, device: str = "mic") -> None:
        self.bus.publish(self.CHANNEL, self.K_LISTENING,
                         {"device": device}, source="voice")

    def transcript(self, text: str, confidence: float = 1.0) -> None:
        self.bus.publish(self.CHANNEL, self.K_TRANSCRIPT,
                        {"text": text, "confidence": confidence},
                        source="voice")

    def speaking(self, chars: int) -> None:
        self.bus.publish(self.CHANNEL, self.K_SPEAKING,
                         {"chars": chars}, source="voice")

    def silent(self) -> None:
        self.bus.publish(self.CHANNEL, self.K_SILENT, {}, source="voice")


class HotkeyArmer:
    """Cooperative push-to-talk arming loop (no global keyboard hook).

    The host registers ``on_arm``/``on_disarm``; ``poll`` is called from
    the host's input loop (e.g. a key release on the bound key) to flip
    the armed state. The optional background thread simply idles so the
    class has a clean start/stop lifecycle and can later host a native
    hook without an API change.
    """

    def __init__(self, events: Optional[VoiceEvents] = None):
        self.events = events or VoiceEvents()
        self.armed = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._idle, name="hotkey",
                                         daemon=True)
        self._thread.start()

    def _idle(self) -> None:
        # Hosts call arm()/disarm() from their own input loop; this thread
        # exists only to keep a stable lifecycle and can host a native
        # hotkey hook on platforms that expose one.
        self._stop.wait()

    def arm(self) -> None:
        with self._lock:
            if self.armed:
                return
            self.armed = True
        self.events.listening()

    def disarm(self) -> None:
        with self._lock:
            self.armed = False
        self.events.silent()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=1.0)
            self._thread = None
