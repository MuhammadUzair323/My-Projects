# Phase 2 — VOICE Setup Guide

## What We've Done So Far
- Added voice module (cairo_voice.py)
- Integrated voice support into main.py
- Updated requirements.txt

## Now Let's Get Everything Working!

### Step 1: Install Required System Dependencies

#### Windows:
1. **Install FFMPEG**:
   - Download from https://ffmpeg.org/download.html
   - Extract and add to your PATH
   - OR use Chocolatey: `choco install ffmpeg`
   - OR use winget: `winget install ffmpeg`

2. **Install PortAudio** (for sounddevice):
   - Should be installed automatically with sounddevice, but if not:
     - Download from https://www.portaudio.com/download.html

#### macOS:
```bash
brew install ffmpeg portaudio
```

#### Linux:
```bash
sudo apt-get install ffmpeg portaudio19-dev
```

### Step 2: Install Python Packages
```bash
pip install -r requirements.txt
```

### Step 3: Download Whisper Model
Whisper will automatically download the model when you first use it!
Use `--whisper-model tiny` for fastest performance!

### Step 4: Download Piper TTS Model
Piper needs a voice model to work. Let's get one:

#### Option 1: Download from HuggingFace
1. Go to https://huggingface.co/rhasspy/piper-voices
2. Pick a male English voice (for Cairo's identity)
3. Download the `.onnx` file and the `.json` config file
4. Put both in a folder (e.g., `models/piper/`)

#### Recommended Models for Cairo:
- `en_US-ljspeech-high` (good quality, male voice)
- `en_US-amy-medium` (smaller, faster)
- `en_GB-alan-medium` (British male voice)

### Step 5: Run Cairo with Voice!
```bash
# Basic text mode (still works!)
python main.py

# Voice mode with Whisper tiny (fast!)
python main.py --voice --whisper-model tiny

# Voice mode with Piper TTS (replace with your model path)
python main.py --voice --whisper-model tiny --piper-model models/piper/en_US-ljspeech-high.onnx
```

## Tips
- **Whisper Models**:
  - `tiny` (~1 GB, fastest, least accurate)
  - `base` (~1 GB, fast, good balance)
  - `small` (~2 GB, better accuracy)
  - `medium` (~5 GB, even better)
  - `large` (~10 GB, most accurate, slowest)

- **Piper Models**:
  - Pick a `high` quality model for best results
  - `medium` is faster and smaller

## Phase 2 Checklist
- [x] Whisper speech-to-text
- [x] Piper text-to-speech
- [ ] Multilingual (English + Urdu)
- [ ] Sound effects (wake, confirmation, error)

Next up: Multilingual support and sound effects!
