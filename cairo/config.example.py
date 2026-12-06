# Cairo legacy config template — copy to config.py and edit
# This file is still honored for backward compatibility.
# Prefer .env file for new installations.

# Local model (Ollama)
LOCAL_MODEL = "phi3:mini"

# Groq cloud fallback
GROQ_MODEL = "llama-3.3-70b-versatile"
GROQ_API_KEY = "your_groq_api_key_here"  # replace with real key

# Ollama server
OLLAMA_URL = "http://127.0.0.1:11434"

# Android fleet (comma-separated serials)
ANDROID_DEVICES = ""

# adb binary path
ADB_PATH = "adb"

# Whisper model size
WHISPER_MODEL = "base"
