"""
Inspect Piper AudioChunk
"""
from piper import PiperVoice
import os

# Load the voice
voice_path = os.path.join(os.path.dirname(__file__), "voices", "en_US-lessac-medium.onnx")
voice = PiperVoice.load(voice_path)

# Test synthesize
print("Testing synthesis...")
chunks = list(voice.synthesize("Hello boss"))
print(f"Got {len(chunks)} chunks")
if chunks:
    first_chunk = chunks[0]
    print(f"Type: {type(first_chunk)}")
    print(f"Attributes: {dir(first_chunk)}")
