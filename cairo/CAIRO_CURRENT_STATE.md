# Cairo Personal Operating System - Current State Documentation

## Overview
Cairo is a personal operating system designed for a single user (Uzair), prioritizing depth, privacy, and personalization over scale. It operates as a background service with an overlay UI that appears when needed. The system implements a dual-pipeline AI architecture (local Phi-3 Mini for personal data, Groq for general knowledge) with strict privacy boundaries.

## Directory Structure
```
cairo/
├── .gitignore
├── app.js
├── CAIRO_Blueprint_V4_FINAL.txt          # Foundational design document
├── cairo_classifier.py                   # Request classification logic
├── cairo_memory.py                       # Memory and learning systems
├── cairo_personality.py                  # Personality and response generation
├── cairo_privacy.py                      # Privacy and security systems
├── cairo_voice.py                        # Voice synthesis and recognition
├── cairo-ui.html                         # Main UI/overlay interface
├── config.example.py                     # Configuration template
├── download_voice.py                     # Voice model downloader
├── LOCAL_SPEED_GUIDE.md                  # Performance optimization guide
├── main.py                               # Main backend/server logic
├── PHASE2_SETUP_GUIDE.md                 # Setup instructions
├── requirements.txt                      # Python dependencies
├── SETUP.md                              # Installation instructions
├── test_classifier.py                    # Classifier tests
├── test_groq.py                          # Groq API tests
├── test_piper.py                         # Piper TTS tests
├── test_tts.py                           # TTS tests
├── test_whisper.py                       # Whisper STT tests
├── trae.md                               # Trae.ai related notes
├── assets/                               # Static assets
│   └── piper-speech.js                   # Piper TTS integration
├── canvas/                               # Canvas-based UI components
│   ├── map-renderer.js                   # Map visualization
│   └── orb-context.js                    # Orb visualizer/context
├── panels/                               # UI panels
│   ├── map-panel.js                      # Map panel implementation
│   └── weather-panel.js                  # Weather panel implementation
├── sounds/                               # Sound effects
│   ├── confirmation.wav
│   ├── error.wav
│   ├── eyes_off.wav
│   ├── listening.wav
│   ├── processing.wav
│   ├── shutdown.wav
│   └── wake.wav
├── utils/                                # Utility functions
│   ├── socket-manager.js                 # WebSocket management
│   └── theme-toggler.js                  # Theme switching
└── voices/                               # Voice models
    ├── en_en_US_joe_medium_en_US-joe-medium.onnx.json
    ├── en_US-danny-low.onnx
    ├── en_US-joe-medium.onnx
    ├── en_US-joe-medium.onnx.json
    ├── en_US-lessac-medium.onnx
    └── en_US-lessac-medium.onnx.json
```

## Core Architecture

### 1. Backend Services (main.py)
- **WebSocket Server** (`ws://localhost:8765`): Real-time communication with UI
- **HTTP Server**: Serves `cairo-ui.html` on configurable port
- **Core Logic**:
  - Request classification (personal vs. general)
  - Dual AI pipeline routing (Phi-3 Mini local, Groq public)
  - Panel data population based on query context
  - State broadcasting to connected UI clients
  - Voice amplitude streaming for orb visualization

### 2. Frontend Interface (cairo-ui.html)
- **Overlay Architecture**: Service draws UI directly onto screen
- **Orb System**: Central visual element showing system state
- **Panel System**: Contextual panels (map, news, weather, etc.) that appear as needed
- **Sound System**: Procedural audio generation for UI interactions
- **WebSocket Client**: Maintains persistent connection to backend
- **Voice Integration**: Live input via SpeechRecognition API

### 3. AI Architecture (Dual Pipeline)
```
User Query
    ↓
Classifier (cairo_classifier.py)
    ├── Personal/Private → Phi-3 Mini (Ollama, local)
    └── General/Public   → Groq API (Llama 3 70B)
        ↓
Response Generation
    ├── Personal Response → Local voice synthesis
    └── General Response  → Local personalization + Groq base
        ↓
UI Update via WebSocket
    └─> cairo-ui.html renders response
```

### 4. Key Component Files

#### For Visual/UI Changes:
- **cairo-ui.html** - Main interface structure and styling
- **canvas/** - Custom canvas rendering (orb, maps)
- **panels/** - Individual panel implementations
- **utils/theme-toggler.js** - Theme switching logic
- **assets/** - Static assets (sounds, voice models)

#### For Behavioral/Logic Changes:
- **main.py** - Core backend logic, state management
- **cairo_classifier.py** - Request routing decisions
- **cairo_personality.py** - Response styling and tone
- **cairo_memory.py** - Learning and context storage
- **cairo_privacy.py** - Privacy boundaries and security
- **cairo_voice.py** - Voice input/output handling

#### For System Architecture:
- **CAIRO_Blueprint_V4_FINAL.txt** - Foundational design principles
- **SETUP.md** / **PHASE2_SETUP_GUIDE.md** - Deployment instructions
- **requirements.txt** - Dependencies

## Current Capabilities

### UI Features (cairo-ui.html):
- **Orb Visualizer**: Central orb showing system state (idle, listening, speaking, etc.)
- **Panel System**: Contextual overlays for:
  - Map (location-based info)
  - News (personalized news ticker)
  - Weather
  - Schedule
  - Financial
  - Taun (pet care mode)
  - Devices
  - Projects
  - Briefing
  - Crisis
  - Dashboard (home screen)
- **Sound Design**: Procedural audio for all UI interactions
- **Voice Interface**: Speech-to-text via browser API, text-to-speech via Piper
- **Theme System**: Day/night/mode-based visual themes
- **Connection Status**: Visual indicator for backend connectivity

### Backend Features (main.py):
- **Dual AI Pipeline**: Automatic routing based on privacy classification
- **State Management**: Real-time UI state broadcasting
- **Panel Population**: Contextual data generation for each panel type
- **Voice Amplitude Streaming**: Real-time audio visualization
- **HTTP/File Server**: Serves UI assets
- **Reconnection Handling**: Automatic WebSocket reconnect with UI feedback

### Privacy & Security Features:
- **Local-First Processing**: Personal data never leaves device
- **Voice Verification**: Speaker recognition for access control
- **Lockdown Protocol**: Unauthorized access detection and response
- **Incognito/Private Mode Detection**: Automatic vision suspension
- **Emergency Freeze**: Instant lockdown**: Instant system lockdown via command
- **Permissions Dashboard**: Transparent access control

## Files to Modify for Specific Changes

### Visual Changes (UI/UX):
1. **cairo-ui.html** - Structure, layout, basic styling
2. **canvas/** - Custom drawings (orb, maps, visualizations)
3. **panels/** - Individual panel designs and behaviors
4. **utils/theme-toggler.js** - Color schemes and theme switching
5. **assets/** - Replace sounds, update voice models

### Behavioral Changes:
1. **main.py** - Core logic, state transitions, panel logic
2. **cairo_classifier.py** - Modify what gets routed where
3. **cairo_personality.py** - Change response tone/style
4. **cairo_memory.py** - Adjust learning/memory mechanisms
5. **cairo_privacy.py** - Modify privacy boundaries
6. **cairo_voice.py** - Change voice input/output handling

### System Architecture Changes:
1. **main.py** - Server configuration, port changes
2. **CAIRO_Blueprint_V4_FINAL.txt** - Update design documentation
3. **SETUP.md** / **PHASE2_SETUP_GUIDE.md** - Update installation instructions

## Current Limitations & Known Issues
1. **Dependencies**: Requires specific Python packages (see requirements.txt)
2. **Voice Models**: Requires Piper TTS models to be downloaded
3. **Browser Compatibility**: Relies on Web Speech API (Chrome/Edge best)
4. **Hardware Requirements**: Local Phi-3 Mini requires decent CPU/RAM
5. **Network Dependency**: Groq API requires internet for general queries

## Recommended Modification Approach

### For Visual Changes:
1. Modify `cairo-ui.html` for structural changes
2. Update CSS in `<style>` tags or linked stylesheets
3. Adjust canvas rendering in `canvas/` files for custom visuals
4. Modify panel HTML/CSS/JS in `panels/` directory
5. Update sounds in `sounds/` directory
6. Adjust theme colors in `utils/theme-toggler.js`

### For Behavioral Changes:
1. Identify which pipeline handles the behavior (classifier → personality/memory)
2. Modify the relevant Python file in the pipeline
3. Test with both local (Phi-3) and public (Groq) pipelines
4. Ensure privacy boundaries are maintained in `cairo_privacy.py`
5. Update corresponding UI elements in `cairo-ui.html` if needed

### For System-Level Changes:
1. Review `main.py` for server/service architecture changes
2. Update documentation in SETUP.md/PHASE2_SETUP_GUIDE.md
3. Modify requirements.txt if dependencies change
4. Test both HTTP and WebSocket server functionality

## Next Steps for Development
1. **Backup Current State**: Before making changes, backup the current working version
2. **Identify Target System**: Determine if change is visual, behavioral, or architectural
3. **Locate Relevant Files**: Use the file mapping above to find appropriate files
4. **Make Incremental Changes**: Test frequently to avoid breaking core functionality
5. **Document Changes**: Update this document or create changelog entries
6. **Test Thoroughly**: Ensure both local and general pipelines work correctly
7. **Verify Privacy**: Confirm no personal data leaks in modified flows

This document provides a comprehensive overview of the current Cairo system state. For implementation details of specific components, refer to the individual source files mentioned above.