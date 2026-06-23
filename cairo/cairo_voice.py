"""
Cairo Voice Module — Phase 2 (Blueprint V4 aligned)
Whisper STT with Dynamic VAD, Pre-Speech Ring Buffering, Normalization, and optional Faster-Whisper.
"""
import os
import re
import sys
import time
import tempfile
import wave
import platform
import numpy as np
import sounddevice as sd
import soundfile as sf
from typing import Optional

# Platform-specific non-blocking keyboard checking
WIN_AVAILABLE = platform.system() == "Windows"
if WIN_AVAILABLE:
    import msvcrt

# Try loading Faster-Whisper (Up to 10x faster local transcription engine)
FASTER_WHISPER_AVAILABLE = False
try:
    from faster_whisper import WhisperModel
    FASTER_WHISPER_AVAILABLE = True
    print("Vocal Engine: [FASTER-WHISPER] detected. Hyper-speed active.")
except ImportError:
    try:
        import whisper
        print("Vocal Engine: [STANDARD WHISPER] fallback active.")
    except ImportError:
        print("Warning: Neither standard Whisper nor Faster-Whisper are installed.")

try:
    from piper import PiperVoice
    PIPER_AVAILABLE = True
except ImportError:
    PIPER_AVAILABLE = False
    print("Info: Piper not installed, will use fallback SAPI TTS.")

WIN_TTS_AVAILABLE = False
if WIN_AVAILABLE:
    try:
        import win32com.client
        WIN_TTS_AVAILABLE = True
    except ImportError:
        print("Warning: Windows SAPI TTS not available.")

VOICE_DIR = os.path.join(os.path.dirname(__file__), "voices")
DEFAULT_PIPER_MODEL = os.path.join(VOICE_DIR, "en_US-joe-medium.onnx")

MODE_TTS_SETTINGS = {
    "normal": {"length_scale": 1.05, "volume": 1.0},
    "night": {"length_scale": 1.15, "volume": 0.55},
    "taun": {"length_scale": 1.08, "volume": 0.95},
    "vent": {"length_scale": 1.18, "volume": 0.8},
    "lockdown": {"length_scale": 0.92, "volume": 1.0},
}


def _mix_tones(frequencies, durations, sample_rate=44100, amplitudes=None, fade_ms=15):
    """Synthesize clean, mechanical tones — cinematic sound design language."""
    if amplitudes is None:
        amplitudes = [0.4] * len(frequencies)

    segments = []
    for freq, dur, amp in zip(frequencies, durations, amplitudes):
        n = int(sample_rate * dur)
        t = np.linspace(0, dur, n, False)
        tone = np.sin(freq * 2 * np.pi * t) * amp
        fade = int(sample_rate * fade_ms / 1000)
        if fade > 0 and n > fade * 2:
            ramp = np.linspace(0, 1, fade)
            tone[:fade] *= ramp
            tone[-fade:] *= ramp[::-1]
        segments.append(tone)

    audio = np.concatenate(segments)
    audio = audio / (np.max(np.abs(audio)) + 1e-6) * 0.85
    return (audio * 32767).astype(np.int16)


def generate_cinematic_sound(filename: str, sound_type: str):
    """Generate blueprint-aligned sounds — weight and precision, not dings."""
    os.makedirs(os.path.dirname(filename) or ".", exist_ok=True)

    if sound_type == "wake":
        audio = _mix_tones(
            [180, 280, 420, 360],
            [0.08, 0.06, 0.05, 0.04],
            amplitudes=[0.35, 0.4, 0.45, 0.3],
        )
    elif sound_type == "listening":
        audio = _mix_tones([110], [0.12], amplitudes=[0.05])
    elif sound_type == "processing":
        audio = _mix_tones(
            [300, 450, 380, 520],
            [0.05, 0.04, 0.04, 0.03],
            amplitudes=[0.18, 0.22, 0.2, 0.15],
        )
    elif sound_type == "confirmation":
        audio = _mix_tones([440, 550], [0.05, 0.07], amplitudes=[0.3, 0.35])
    elif sound_type == "error":
        audio = _mix_tones([180], [0.25], amplitudes=[0.35])
    elif sound_type == "shutdown":
        audio = _mix_tones(
            [360, 280, 180],
            [0.05, 0.07, 0.1],
            amplitudes=[0.25, 0.3, 0.2],
        )
    elif sound_type == "eyes_off":
        audio = _mix_tones([600, 200], [0.03, 0.08], amplitudes=[0.12, 0.3])
    else:
        audio = _mix_tones([440], [0.15], amplitudes=[0.25])

    with wave.open(filename, "w") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(44100)
        wav.writeframes(audio.tobytes())


class CairoVoice:
    def __init__(self, whisper_model: str = "base", piper_model: Optional[str] = None):
        self.whisper_model_name = whisper_model
        self.whisper_model = None
        self.piper_model = None
        self.piper_model_path = piper_model or DEFAULT_PIPER_MODEL
        self.sample_rate = 16000

        self.sounds_dir = os.path.join(os.path.dirname(__file__), "sounds")
        os.makedirs(self.sounds_dir, exist_ok=True)

        self.sound_types = [
            "wake", "listening", "processing", "confirmation",
            "error", "shutdown", "eyes_off",
        ]
        self.sounds = {
            name: os.path.join(self.sounds_dir, f"{name}.wav")
            for name in self.sound_types
        }

        for name in self.sound_types:
            if not os.path.exists(self.sounds[name]):
                generate_cinematic_sound(self.sounds[name], name)

    def play_sound(self, sound_name: str):
        path = self.sounds.get(sound_name)
        if path and os.path.exists(path):
            try:
                data, samplerate = sf.read(path)
                sd.play(data, samplerate)
                sd.wait()
            except Exception as e:
                print(f"Could not play sound {sound_name}: {e}")

    def load_whisper(self) -> bool:
        """Loads Faster-Whisper if available, falling back to standard Whisper."""
        try:
            if FASTER_WHISPER_AVAILABLE:
                print(f"Loading Faster-Whisper model ({self.whisper_model_name}) on CPU...")
                # Run CPU inference safely at float32 / int8 depending on hardware
                self.whisper_model = WhisperModel(self.whisper_model_name, device="cpu", compute_type="float32")
                print("Faster-Whisper engine active.")
                return True
            else:
                import whisper
                print(f"Loading standard Whisper model ({self.whisper_model_name})...")
                self.whisper_model = whisper.load_model(self.whisper_model_name)
                print("Standard Whisper engine active.")
                return True
        except Exception as e:
            print(f"Vocal recognition engine failed to load: {e}")
            return False

    def load_piper(self, model_path: str) -> bool:
        if not PIPER_AVAILABLE:
            return False
        if not os.path.exists(model_path):
            print(f"Piper model not found: {model_path}")
            return False
        try:
            print(f"Loading Piper model: {model_path}...")
            self.piper_model = PiperVoice.load(model_path)
            self.piper_model_path = model_path
            print("Piper loaded successfully.")
            return True
        except Exception as e:
            print(f"Failed to load Piper: {e}")
            return False

    def listen(self, timeout_seconds: float = 5.5, silence_seconds: float = 2.0, max_seconds: float = 16.0) -> str:
        """
        Dynamically captures audio with highly patient Noise Floor Calibration,
        and a wide 2.0-second silence gap to prevent mid-sentence cutoffs.
        """
        if not self.whisper_model:
            print("Whisper model is not initialized.")
            return ""

        print("\nCairo is listening... ", end="", flush=True)

        sample_rate = self.sample_rate
        chunk_duration = 0.1  # Slices of 100ms
        chunk_size = int(sample_rate * chunk_duration)

        recorded_chunks = []
        is_speaking = False
        silence_counter = 0
        chunks_processed = 0
        interrupted = False

        silence_limit_chunks = int(silence_seconds / chunk_duration)
        timeout_chunks = int(timeout_seconds / chunk_duration)
        max_chunks = int(max_seconds / chunk_duration)

        # 0.5-Second Pre-Speech Ring Buffer
        pre_speech_buffer = []
        pre_speech_limit = 5

        # Ambient baseline noise floor calibration
        avg_ambient_rms = 0.005
        calibration_chunks = []

        try:
            with sd.InputStream(samplerate=sample_rate, channels=1, dtype="float32") as stream:
                # 1. Calibrate to current ambient environment
                for _ in range(3):
                    chunk, _ = stream.read(chunk_size)
                    calibration_chunks.append(chunk)
                
                if calibration_chunks:
                    avg_ambient_rms = np.mean([np.sqrt(np.mean(c**2)) for c in calibration_chunks if len(c) > 0])
                
                # Calibrated baseline threshold — lowered to 1.8x to make it highly sensitive to soft voices
                threshold = max(0.006, avg_ambient_rms * 1.8)

                pre_speech_buffer.extend(calibration_chunks)

                # 2. Main recording loop
                while chunks_processed < max_chunks:
                    if WIN_AVAILABLE:
                        if msvcrt.kbhit():
                            msvcrt.getch()  # Clear keyboard buffer
                            print("\n[Listening aborted]")
                            interrupted = True
                            break

                    chunk, overflowed = stream.read(chunk_size)
                    chunks_processed += 1

                    rms = np.sqrt(np.mean(chunk**2)) if len(chunk) > 0 else 0

                    if chunks_processed % 3 == 0:
                        print(".", end="", flush=True)

                    if rms > threshold:
                        if not is_speaking:
                            print("\n[User speaking...]")
                            is_speaking = True
                            # Prepend the pre-speech buffer (recovers clipped consonants)
                            recorded_chunks.extend(pre_speech_buffer)
                        
                        recorded_chunks.append(chunk)
                        silence_counter = 0
                    else:
                        if is_speaking:
                            recorded_chunks.append(chunk)
                            silence_counter += 1
                            if silence_counter >= silence_limit_chunks:
                                print("\n[Silence detected. Processing.]")
                                break
                        else:
                            # Keep sliding pre-speech ring buffer active
                            pre_speech_buffer.append(chunk)
                            if len(pre_speech_buffer) > pre_speech_limit:
                                pre_speech_buffer.pop(0)

                            if chunks_processed >= timeout_chunks:
                                print("\n[Listening timed out]")
                                break

        except Exception as e:
            print(f"\nMicrophone pipeline error: {e}")
            return ""

        if interrupted or not is_speaking or not recorded_chunks:
            return ""

        # Flatten audio data
        audio_data = np.concatenate(recorded_chunks).flatten()

        # Dynamic Peak Normalization (amplifies weak voices cleanly)
        peak = np.max(np.abs(audio_data))
        if peak > 0.015:
            audio_data = audio_data / peak

        # 0.5-Second Pop Filter: Discard throat clears, breaths, or desk bumps
        audio_duration = len(audio_data) / sample_rate
        if audio_duration < 0.5:
            print("\n[Audio too short, skipping noise input]")
            return ""

        print("Processing transcription...")
        try:
            # Transcribe with Faster-Whisper (Instantaneous pass)
            if FASTER_WHISPER_AVAILABLE and isinstance(self.whisper_model, WhisperModel):
                # Lock language strictly to 'en' (English) to force correct phonetic processing
                segments, info = self.whisper_model.transcribe(
                    audio_data, 
                    beam_size=5, 
                    language="en"
                )
                text = "".join(segment.text for segment in segments).strip()
            # Transcribe with Standard Whisper
            else:
                # Optimized decoding parameters for accent handling & noise reduction
                result = self.whisper_model.transcribe(
                    audio_data,
                    language="en",        # Lock strictly to English
                    task="transcribe",
                    fp16=False,
                    temperature=0.0,      # Force deterministic decoding (stops wild guesses)
                    beam_size=5,          # Evaluate top 5 linguistic paths (drastically improves accent accuracy)
                    best_of=5,            # Match beam search paths
                    suppress_tokens="-1", # Prevent outputting weird non-speech punctuation/symbols
                )
                text = result["text"].strip()
                
            if text:
                print(f"BOSS: {text}")
            return text
        except Exception as e:
            print(f"Transcription failure: {e}")
            return ""

    def speak(self, text: str, mode: str = "normal") -> bool:
        """
        Synthesizes speech asynchronously. Hitting any keyboard key 
        instantly stops playback and cuts off Cairo's vocal stream.
        Supports multi-version Piper signatures natively.
        """
        settings = MODE_TTS_SETTINGS.get(mode, MODE_TTS_SETTINGS["normal"])

        # Stop any audio playing right now
        sd.stop()

        # Sanitize text (remove formatting markers)
        clean_text = re.sub(r'<[^>]*>', '', text)
        clean_text = clean_text.replace("*", "").replace("_", "").strip()

        if self.piper_model and PIPER_AVAILABLE:
            try:
                length_scale = settings["length_scale"]
                audio_bytes = b""
                
                # Safe multi-version synthesis execution
                try:
                    # Attempt speech rendering with custom speed settings
                    for chunk in self.piper_model.synthesize(clean_text, length_scale=length_scale):
                        audio_bytes += chunk.audio_int16_bytes
                except TypeError:
                    # Fallback for Piper library versions where length_scale is unsupported
                    for chunk in self.piper_model.synthesize(clean_text):
                        audio_bytes += chunk.audio_int16_bytes

                with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
                    wav = wave.open(f, "wb")
                    wav.setnchannels(1)
                    wav.setsampwidth(2)
                    wav.setframerate(self.piper_model.config.sample_rate)
                    wav.writeframes(audio_bytes)
                    wav.close()
                    temp_path = f.name

                data, samplerate = sf.read(temp_path)
                data = data * settings["volume"]

                # Non-blocking audio playback trigger
                sd.play(data, samplerate)

                interrupted = False
                while sd.get_stream().active:
                    if WIN_AVAILABLE:
                        if msvcrt.kbhit():
                            msvcrt.getch()  # Clear keypress
                            sd.stop()       # Terminate audio buffer output
                            print("\n[Cairo voice cut off]")
                            interrupted = True
                            break
                    time.sleep(0.05)

                try:
                    os.unlink(temp_path)
                except:
                    pass

                if interrupted:
                    return False
                return True

            except Exception as e:
                print(f"Local Piper synthesis failed: {e}")

        # Fallback to SAPI (Windows Builtin voice) if Piper is unavailable
        if WIN_TTS_AVAILABLE:
            try:
                speaker = win32com.client.Dispatch("SAPI.SpVoice")
                if mode == "night":
                    speaker.Rate = -3
                elif mode == "lockdown":
                    speaker.Rate = -1
                else:
                    speaker.Rate = -2
                
                # Async execution
                speaker.Speak(clean_text, 1)
                
                interrupted = False
                while speaker.Status.RunningState != 1:
                    if WIN_AVAILABLE:
                        if msvcrt.kbhit():
                            msvcrt.getch()
                            speaker.Speak("", 3)  # Purge vocal buffer
                            print("\n[Cairo voice cut off]")
                            interrupted = True
                            break
                    time.sleep(0.05)
                
                if interrupted:
                    return False
                return True
            except Exception as e:
                print(f"SAPI voice fallback failed: {e}")

        # Terminal Fallback
        print(f"\nCairo: {clean_text}\n")
        return True
