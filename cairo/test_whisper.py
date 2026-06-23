"""
Simple Voice Test - Whisper Only
"""
import sys

# Test 1: Try importing Whisper
print("Testing Whisper import...")
try:
    import whisper
    print("OK: Whisper imported successfully!")
except ImportError as e:
    print(f"ERROR: Whisper import failed: {e}")
    sys.exit(1)

# Test 2: Load tiny model
print("\nLoading Whisper tiny model (will download automatically if needed)...")
try:
    model = whisper.load_model("tiny")
    print("OK: Model loaded!")
except Exception as e:
    print(f"ERROR: Model load failed: {e}")
    sys.exit(1)

# Test 3: Test with a sample audio file (or just skip and tell user)
print("\nWhisper is working!")
print("To test speech-to-text, run:")
print("  python main.py --voice --whisper-model tiny")
print("\nNote: For full voice mode (TTS), you need a Piper model!")
