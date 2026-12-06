"""Offline voice I/O — deterministic sinks for headless/dev environments.

This module provides zero-dependency fallbacks when Piper TTS / whisper.cpp
binaries are unavailable. It emits structured events on the EventBus so
the rest of the pipeline (HUD, orchestrator, diagnostics) behaves the
same whether real audio hardware is present or not.

Components:
  * OfflineTTSSink      — speak() emits VoiceEvents with estimated duration
  * OfflineSTTSource    — feed_script() queues canned transcripts with confidence
  * TranscriptPipeline  — VAD-like utterance segmentation + confidence scoring
  * WakeWordAdapter     — scans transcript stream for wake phrase, emits voice.wake

All classes are stdlib-only, thread-safe, and designed for unit tests
and CI environments.
"""
from __future__ import annotations

import logging
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..core.event_bus import EventBus, get_bus
from .voice_events import VoiceEvents

log = logging.getLogger("cairo.voice.offline")


@dataclass
class SpokenSegment:
    text: str
    ts: float = field(default_factory=time.time)
    duration_est_s: float = 0.0
    voice_id: str = "offline"


@dataclass
class TranscriptSegment:
    text: str
    confidence: float
    ts: float = field(default_factory=time.time)
    is_final: bool = True


class OfflineTTSSink:
    def __init__(self, bus: Optional[EventBus] = None,
                 chars_per_second: float = 180.0):
        self._bus = bus or get_bus()
        self._cps = chars_per_second
        self._history: List[SpokenSegment] = []
        self._lock = threading.Lock()

    def speak(self, text: str, voice_id: str = "offline") -> SpokenSegment:
        est = max(0.5, len(text) / self._cps)
        seg = SpokenSegment(text=text, duration_est_s=est, voice_id=voice_id)
        with self._lock:
            self._history.append(seg)
        self._bus.publish("voice", "tts_spoken", {
            "text": text[:120],
            "duration_est_s": round(est, 2),
            "voice_id": voice_id,
        }, source="offline_tts")
        return seg

    def history(self, limit: int = 50) -> List[SpokenSegment]:
        with self._lock:
            return list(self._history[-limit:])


class OfflineSTTSource:
    def __init__(self, bus: Optional[EventBus] = None):
        self._bus = bus or get_bus()
        self._queue: "queue.Queue[TranscriptSegment]" = queue.Queue()
        self._running = False
        self._thread: Optional[threading.Thread] = None

    def feed_script(self, segments: List[Tuple[str, float]]) -> None:
        for text, conf in segments:
            self._queue.put(TranscriptSegment(text=text, confidence=conf))

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, name="offline_stt", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.0)

    def _run(self) -> None:
        while self._running:
            try:
                seg = self._queue.get(timeout=0.2)
            except queue.Empty:
                continue
            self._bus.publish("voice", "stt_result", {
                "text": seg.text,
                "confidence": seg.confidence,
                "is_final": seg.is_final,
            }, source="offline_stt")
            self._queue.task_done()


class TranscriptPipeline:
    def __init__(self, bus: Optional[EventBus] = None,
                 silence_gap_s: float = 1.5,
                 min_confidence: float = 0.5):
        self._bus = bus or get_bus()
        self._silence_gap = silence_gap_s
        self._min_conf = min_confidence
        self._buffer: List[str] = []
        self._last_push = time.time()
        self._lock = threading.Lock()

    def push(self, chunk: str) -> List[TranscriptSegment]:
        now = time.time()
        with self._lock:
            gap = now - self._last_push
            self._last_push = now
            self._buffer.append(chunk)
            if gap > self._silence_gap or chunk.strip().endswith((".", "?", "!")):
                return self._flush_locked()
        return []

    def _flush_locked(self) -> List[TranscriptSegment]:
        if not self._buffer:
            return []
        text = " ".join(self._buffer).strip()
        self._buffer.clear()
        if not text:
            return []
        conf = min(0.95, 0.5 + len(text) / 200.0)
        seg = TranscriptSegment(text=text, confidence=conf)
        self._bus.publish("voice", "stt_result", {
            "text": text,
            "confidence": conf,
            "is_final": True,
        }, source="transcript_pipeline")
        return [seg]

    def flush(self) -> List[TranscriptSegment]:
        with self._lock:
            return self._flush_locked()


class WakeWordAdapter:
    def __init__(self, wake_phrases: Optional[List[str]] = None,
                 bus: Optional[EventBus] = None):
        self._phrases = [p.lower() for p in (wake_phrases or [
            "hey cairo", "cairo wake up", "wake up cairo",
            "cairo come back", "come back", "exit ghost", "deactivate ghost",
        ])]
        self._bus = bus or get_bus()
        self._lock = threading.Lock()
        self._active = True

    def process(self, segment: TranscriptSegment) -> bool:
        if not self._active:
            return False
        text = segment.text.lower()
        for phrase in self._phrases:
            if phrase in text:
                with self._lock:
                    self._active = False
                self._bus.publish("voice", "wake", {
                    "phrase": phrase,
                    "confidence": segment.confidence,
                }, source="wake_adapter")
                log.info("wake word detected: %s", phrase)
                return True
        return False

    def reset(self) -> None:
        with self._lock:
            self._active = True


__all__ = ["SpokenSegment", "TranscriptSegment", "OfflineTTSSink",
           "OfflineSTTSource", "TranscriptPipeline", "WakeWordAdapter"]