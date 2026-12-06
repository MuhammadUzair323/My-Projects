"""Explicitly download the optional Piper voice model."""
from __future__ import annotations

import urllib.request
from pathlib import Path

VOICE_NAME = "en_US-joe-medium"
VOICE_BASE_URL = (
    "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/"
    "en/en_US/joe/medium"
)


def download_voice(voice_dir: Path | None = None) -> bool:
    directory = voice_dir or Path(__file__).resolve().parent / "voices"
    directory.mkdir(parents=True, exist_ok=True)
    paths = [
        (directory / f"{VOICE_NAME}.onnx",
         f"{VOICE_BASE_URL}/{VOICE_NAME}.onnx?download=true"),
        (directory / f"{VOICE_NAME}.onnx.json",
         f"{VOICE_BASE_URL}/{VOICE_NAME}.onnx.json?download=true"),
    ]
    try:
        for path, url in paths:
            urllib.request.urlretrieve(url, path)
    except OSError as exc:
        print(f"Voice download failed: {exc}")
        return False
    print(f"Voice ready: {paths[0][0]}")
    return True


if __name__ == "__main__":
    raise SystemExit(0 if download_voice() else 1)
