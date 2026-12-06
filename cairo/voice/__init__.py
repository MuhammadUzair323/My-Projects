"""Voice I/O — TTS (Piper) and STT (whisper.cpp), both optional.

Neither binary is a hard dependency. Each module probes for its
engine on construction and, when missing, degrades to a no-op sink so
the rest of the platform still runs headless. Audio capture is an
injected interface so the desktop host can supply MicroPhone or a
virtual device without the voice layer importing any audio SDK.

Offline fallback:
    offline     deterministic TTS/STT sinks for tests & CI (no audio hw)
"""
from .tts import TextToSpeech
from .stt import SpeechToText, VAD, AudioCapture
from .voice_events import VoiceEvents, HotkeyArmer
from .offline import (OfflineTTSSink, OfflineSTTSource, TranscriptPipeline,
                      WakeWordAdapter, SpokenSegment, TranscriptSegment)

__all__ = ["TextToSpeech", "SpeechToText", "VAD", "AudioCapture",
           "VoiceEvents", "HotkeyArmer",
           "OfflineTTSSink", "OfflineSTTSource", "TranscriptPipeline",
           "WakeWordAdapter", "SpokenSegment", "TranscriptSegment"]
