"""
Download a deep male Piper TTS voice
"""
import urllib.request
import os

# Voice directory
VOICE_DIR = os.path.join(os.path.dirname(__file__), "voices")
os.makedirs(VOICE_DIR, exist_ok=True)

# Use JOE - deep male voice that definitely exists!
VOICE_NAME = "en_US-joe-medium"
VOICE_URL = f"https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/joe/medium/{VOICE_NAME}.onnx?download=true"
VOICE_CONFIG_URL = f"https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/joe/medium/{VOICE_NAME}.onnx.json?download=true"

VOICE_PATH = os.path.join(VOICE_DIR, f"{VOICE_NAME}.onnx")
VOICE_CONFIG_PATH = os.path.join(VOICE_DIR, f"{VOICE_NAME}.onnx.json")

print(f"Downloading {VOICE_NAME} (deep male voice)...")
try:
    # Download voice
    urllib.request.urlretrieve(VOICE_URL, VOICE_PATH)
    # Download config
    urllib.request.urlretrieve(VOICE_CONFIG_URL, VOICE_CONFIG_PATH)
    
    print(f"\nVoice ready!")
    print(f"\nNow run Cairo with:")
    print(f"  python main.py --tts --piper-model voices/{VOICE_NAME}.onnx")
    
except Exception as e:
    print(f"Error: {e}")
    print("\nIf this fails, let's try a different voice!")

