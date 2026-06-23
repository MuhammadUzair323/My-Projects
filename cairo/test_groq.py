import requests
import sys

# Test Groq API connection
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"

# Import your API key
try:
    import config
    api_key = config.GROQ_API_KEY
except ImportError:
    print("Error: config.py not found!")
    sys.exit(1)

if api_key == "your_groq_api_key_here":
    print("Error: Please replace the placeholder API key in config.py!")
    print("Get your key from https://console.groq.com/")
    sys.exit(1)

print(f"Testing Groq API with key starting with: {api_key[:10]}...")
print()

headers = {
    "Authorization": f"Bearer {api_key}",
    "Content-Type": "application/json"
}

# Try different models in case one is having issues
models_to_test = [
    "llama-3.1-70b-versatile",
    "llama-3.1-8b-instant",
    "mixtral-8x7b-32768"
]

for model in models_to_test:
    print(f"\n--- Testing model: {model} ---")
    
    data = {
        "model": model,
        "messages": [
            {"role": "user", "content": "Hello, what is 2+2?"}
        ],
        "max_tokens": 50
    }
    
    try:
        print("Sending request to Groq...")
        response = requests.post(GROQ_API_URL, headers=headers, json=data, timeout=30)
        print(f"Response status code: {response.status_code}")
        
        if response.status_code == 200:
            print()
            print("SUCCESS! Groq is working!")
            result = response.json()
            print(f"Groq response: {result['choices'][0]['message']['content']}")
            print(f"Using model: {model}")
            sys.exit(0)
        else:
            print()
            print(f"Error from Groq: {response.status_code}")
            try:
                error_json = response.json()
                print(f"Error details: {error_json}")
            except:
                print(f"Response content: {response.text}")
                
    except requests.exceptions.RequestException as e:
        print()
        print(f"Connection error: {e}")

print("\nAll models failed!")
