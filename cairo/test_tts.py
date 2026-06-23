"""
Test Windows TTS
"""
try:
    import win32com.client
    speaker = win32com.client.Dispatch("SAPI.SpVoice")
    print("Testing Windows TTS...")
    speaker.Speak("Hey boss, this is Cairo speaking!")
    print("TTS worked!")
except Exception as e:
    print(f"Error: {e}")
    import sys
    sys.exit(1)
