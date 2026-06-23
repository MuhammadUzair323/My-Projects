# Local Model Speed Optimization Guide

## Current Setup
You're now using: `qwen2.5:0.5b` - Tiny and fast!

## Even More Optimization Tips for Ollama

### 1. Keep Ollama Running in Background
Ollama should already be running, but if not, launch it from Start Menu.

### 2. Try Other Small Models (if qwen2.5:0.5b is too basic)
- **phi3:3.8b** - Microsoft's smart small model (~2 GB)
  ```bash
  ollama pull phi3:3.8b
  ```
- **llama3.2:1b** - Meta's tiny, fast model (~1.3 GB)
  ```bash
  ollama pull llama3.2:1b
  ```
- **qwen2.5:1.5b** - Slightly bigger, smarter than 0.5b (~1 GB)
  ```bash
  ollama pull qwen2.5:1.5b
  ```

### 3. Switching Models
To switch models, just change the `MODEL_NAME` in `main.py`:
```python
MODEL_NAME = "qwen2.5:0.5b"  # Tiny and fast
# MODEL_NAME = "qwen2.5:1.5b"  # Balanced
# MODEL_NAME = "phi3:3.8b"  # Smarter, still fast
# MODEL_NAME = "qwen2.5-coder:3b"  # Original
```

### 4. Ollama Performance Tweaks (optional)
If you're comfortable editing config files, you can tweak Ollama's settings for more speed:
- Ollama automatically uses your GPU if available (NVIDIA with CUDA or AMD with ROCm)
- If you have NVIDIA GPU, make sure you have CUDA drivers installed

## What We Already Did
- Switched to tiny `qwen2.5:0.5b` model
- Optimized generation parameters (lower temp, shorter responses, smaller context)
- Reduced timeout
