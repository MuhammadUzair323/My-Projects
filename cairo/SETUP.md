# Cairo Setup Guide

## Prerequisites

### 1. Install Ollama (Local AI)
1. Download and install Ollama from https://ollama.ai
2. Run the installer
3. Open a terminal and verify installation:
   ```bash
   ollama --version
   ```

### 2. Download Your Preferred Model
```bash
# For qwen 2.5 coder 3b (faster):
ollama pull qwen2.5-coder:3b

# Or for gemma3:4b:
ollama pull gemma3:4b
```

### 3. Start Ollama Service
Ollama should start automatically when you install it, but if not:
- On Windows: Launch Ollama from Start Menu
- On macOS/Linux: Run `ollama serve` in a terminal

### 4. Verify Ollama is Running
Check if Ollama is accessible:
```bash
curl http://localhost:11434/api/tags
```

You should see a response listing available models.

### 5. Set Up Groq (Public AI Pipeline)

#### Option 1: Using config.py
1. Copy `config.example.py` to `config.py`:
   ```bash
   copy config.example.py config.py
   ```
   
2. Get your free Groq API key from https://console.groq.com/
   
3. Edit `config.py` and replace `your_groq_api_key_here` with your actual key:
   ```python
   GROQ_API_KEY = "gsk_your_actual_key_here"
   ```

#### Option 2: Using Environment Variable
Set the environment variable:
```powershell
# Windows PowerShell
$env:GROQ_API_KEY="gsk_your_actual_key_here"
```

## Running Cairo

1. Install Python dependencies:
   ```bash
   pip install -r requirements.txt
   ```

2. Run Cairo:
   ```bash
   python main.py
   ```

## How It Works
- **Personal/Private Queries** (mentioning "my", "me", "Taun", feelings, etc.) → Local Ollama model (qwen)
- **General/Public Queries** (news, facts, coding help, etc.) → Groq API
- **Date/Time Queries** → Instant built-in response (no AI needed)

## Troubleshooting

### "No connection could be made because the target machine actively refused it"
- Make sure Ollama is running
- Check if port 11434 is accessible

### Model not found
- Run `ollama pull qwen2.5-coder:3b` to download the model
- Run `ollama list` to see available models
- Update `MODEL_NAME` in main.py if you're using a different model

### "Boss, I need a Groq API key for that"
- Follow step 5 above to set up your Groq API key

## Customization
- Change `MODEL_NAME` in main.py to use a different Ollama model
- Modify `PRIVATE_KEYWORDS` to adjust what gets routed locally vs to Groq
