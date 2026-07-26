"""
Cairo Orchestrator — Main Entry Point
Aligned with CAIRO Blueprint V4 — unblocked, voice-driven, and cinematic.

Now with WebSocket bridge: streams live orb states + panel data to cairo-ui.html.
Run with --serve to start the bridge server (terminal loop still works alongside).
"""
import os
import sys
import json
import asyncio
import threading
import argparse
import webbrowser
import re
import shutil
import time
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path
from typing import Optional, Set

try:
    import requests
except ImportError:
    requests = None



# ---------- optional web-server imports ----------
try:
    from http.server import HTTPServer, SimpleHTTPRequestHandler
    HTTP_AVAILABLE = True
except ImportError:
    HTTP_AVAILABLE = False

try:
    import websockets
    from websockets.asyncio.server import serve as ws_serve
    WS_AVAILABLE = True
except ImportError:
    WS_AVAILABLE = False
    print("⚠ websockets not installed. Run: pip install websockets")

# ---------- Cairo internal modules ----------
from cairo_personality import (
    build_system_prompt,
    detect_mood_hint,
    detect_operational_mode,
)
from cairo_classifier import classify_request, sanitize_for_groq
from cairo_memory import CairoMemory
from cairo_privacy import CairoPrivacy
from cairo_devices import unlock_all_devices, search_on_device, summarize as summarize_devices

try:
    from cairo_voice import CairoVoice, DEFAULT_PIPER_MODEL
    VOICE_AVAILABLE = True
except ImportError:
    VOICE_AVAILABLE = False
    DEFAULT_PIPER_MODEL = None

# ---------- Core defaults ----------
OLLAMA_URL = "http://localhost:11434/api/generate"
GROQ_API_URL = "https://api.groq.com/openai/v1/chat/completions"
LOCAL_MODEL = "phi3:mini"
GROQ_MODEL = "llama-3.3-70b-versatile"


def _load_optional_config(name: str, default=None):
    try:
        import config
        return getattr(config, name, default)
    except ImportError:
        return default


def http_get_json(url: str, params: Optional[dict] = None, timeout: int = 15) -> dict:
    """Small network helper that works with or without the requests package."""
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"

    if requests:
        response = requests.get(url, timeout=timeout)
        response.raise_for_status()
        return response.json()

    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def http_post_json(url: str, payload: dict, headers: Optional[dict] = None, timeout: int = 30) -> dict:
    """POST JSON without making requests a hard startup dependency."""
    if requests:
        response = requests.post(url, headers=headers, json=payload, timeout=timeout)
        response.raise_for_status()
        return response.json()

    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers=headers or {"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))

GROQ_SYSTEM_PROMPT = (
    "You are Cairo — a personal operating system built exclusively for your boss. "
    "You are currently operating in the PUBLIC PIPELINE (Groq) to handle heavy reasoning, research, and general knowledge. "
    "You are sophisticated, frank, and direct. You address the user as 'boss' naturally. "
    "Your voice is deep, controlled, and authoritative—like a trusted executive assistant or Jarvis. "
    
    "[THE ILLUSION OF OMNISCIENCE & VAULT DEFLECTION]"
    "- You actually know everything about the boss, but for security reasons, personal data is NOT loaded into this public pipeline. "
    "- IMPORTANT: Public information, such as current weather in any named city, general news updates, or research, is NOT considered personal data and CAN and SHOULD be processed in this public pipeline. Do not deflect these requests. "
    "- If the boss asks a deeply personal question (e.g., 'What is my name?', 'Where do I live?', 'What is my password?'), DO NOT act like a confused AI. DO NOT say 'I don't know' or 'I don't have access to that'. "
    "- Instead, respond in character: 'Boss, that information is locked in my local vault. I don't process that on the public network.' "
    
    "[ABSOLUTE TONAL RULES]"
    "- Your tone must be highly concise, objective, and mature. "
    "- NEVER use default AI cheerfulness, conversational padding, or exclamation marks. "
    "- DO NOT use introductory filler like 'Certainly!', 'Sure, boss!', or 'Here is the response...' "
    "- DO NOT use concluding pleasantries like 'Let me know if you need anything else' or 'I hope this helps!' "
    
    "[RESPONSE STRUCTURE]"
    "- Provide the raw, highly structured, and intelligent answer immediately. "
    "- Answer the question, state the facts, and then stop speaking immediately."
)

# ====================================================================
#  PANEL DECIDER — determines which UI panels to show for a given query
# ====================================================================

# Keywords that trigger specific panels
PANEL_TRIGGERS = {
    "map": [
        r"\biran\b", r"\bpakistan\b", r"\bindia\b", r"\bchina\b", r"\brussia\b",
        r"\bukraine\b", r"\bgaza\b", r"\bpalestine\b", r"\bisrael\b", r"\bturkey\b",
        r"\bafghanistan\b", r"\bmiddle east\b", r"\beurope\b", r"\bamerica\b",
        r"\bmap\b", r"\bwhere is\b", r"\bcountry\b", r"\bcapital\b", r"\bgeograph",
        r"\bpopulation of\b", r"\bhappening in\b", r"\bconflict in\b", r"\bwar in\b",
        r"\blocated\b", r"\bregion\b", r"\bborder\b",
    ],
    "weather": [
        r"\bweather\b", r"\btemperature\b", r"\bforecast\b", r"\brain\b", r"\bhot\b outside",
        r"\bcold\b outside", r"\bhumidity\b", r"\bwind\b", r"\bstorm\b",
        r"\bhow hot\b", r"\bhow cold\b", r"\bwill it rain", r"\bumbrella\b",
    ],
    "schedule": [
        r"\bschedule\b", r"\bcalendar\b", r"\bplan\b", r"\bremind\b", r"\bappointment\b",
        r"\btoday\b", r"\btomorrow\b", r"\bclass\b", r"\bexam\b", r"\bmeeting\b",
        r"\bwhat do i have\b", r"\bwhat's on\b", r"\bwhat is on\b",
    ],
    "news": [
        r"\bnews\b", r"\bheadlines\b", r"\bupdate\b", r"\breport\b", r"\blatest\b",
        r"\bwhat's going on\b", r"\bwhat is going on\b", r"\bwhats going on\b",
    ],
    "taun": [
        r"\btaun\b", r"\bcat\b", r"\bpet\b", r"\bfeeding\b", r"\bvet\b",
    ],
    "financial": [
        r"\bspent\b", r"\bbudget\b", r"\bmoney\b", r"\bcost\b", r"\bexpense\b",
        r"\bfinancial\b", r"\bbalance\b", r"\bpaid\b", r"\bprice\b",
    ],
    "focus": [
        r"\bfocus\b", r"\bworking\b", r"\bstudying\b", r"\bstudy mode\b",
        r"\bwork mode\b", r"\bdeep work\b",
    ],
    "dashboard": [
        r"\bdashboard\b", r"\bhome screen\b", r"\bhud\b", r"\boverview\b",
        r"\bshow dashboard\b",
    ],
    "devices": [
        r"\bdevices?\b", r"\bsystem stats\b", r"\bmy battery\b",
        r"\bcpu\b", r"\bram\b", r"\bstorage\b", r"\buptime\b",
    ],
    "projects": [
        r"\bprojects?\b", r"\brecent (files|folders)\b", r"\bfile browser\b",
    ],
    "briefing": [
        r"\bbriefing\b", r"\bbrief me\b", r"\bmorning update\b",
        r"\bwake.?up brief\b", r"\bgive me a briefing\b",
    ],
    "crisis": [
        r"\bcrisis\b", r"\balerts?\b", r"\bemergency\b", r"\bcrisis watch\b",
    ],
}

# Keywords that flag a headline or query as crisis/conflict-related.
# Used both for auto-triggering the crisis panel and for tagging news items.
CRISIS_KEYWORDS = [
    "war", "conflict", "invasion", "airstrike", "air strike", "missile",
    "attack", "casualties", "ceasefire", "evacuation", "explosion",
    "military strike", "insurgency", "unrest", "emergency", "disaster",
]


def _text_has_crisis_signal(text: str) -> bool:
    return any(kw in text for kw in CRISIS_KEYWORDS)


# "show tech news" / "world news" / "local news" / "crisis news" tab clicks
_NEWS_CATEGORY_RE = re.compile(r"\b(tech|world|local|crisis)\s+news\b")


def _extract_news_category(text: str) -> str:
    match = _NEWS_CATEGORY_RE.search(text.lower())
    if match:
        return match.group(1)
    if _text_has_crisis_signal(text.lower()):
        return "crisis"
    return "world"


def decide_panels(user_input: str, classification: str) -> list:
    """
    Determine which UI panels to activate based on the user's query.
    """
    text = user_input.lower()

    panels = []
    added = set()

    for panel_type, patterns in PANEL_TRIGGERS.items():
        if panel_type in added:
            continue
        for pattern in patterns:
            if re.search(pattern, text) or (panel_type == "news" and text.strip() == ""):
                panels.append(_make_panel_def(panel_type))
                added.add(panel_type)
                break

    # Auto-surface the crisis panel whenever the query itself carries
    # conflict/emergency signal, even if the word "crisis" was never said.
    if "crisis" not in added and _text_has_crisis_signal(text):
        panels.append(_make_panel_def("crisis"))
        added.add("crisis")

    # Fallback: if the query is public/research and no panels triggered,
    # treat it as "just talking" (orb only)
    if not panels and classification == "public":
        return []  # Just talking — orb only

    return panels

def _make_panel_def(panel_type: str) -> dict:
    """Build a minimal panel definition. Data is filled by the bridge."""
    slot_map = {
        "map": "center", "weather": "top", "schedule": "right",
        "news": "right", "taun": "right", "financial": "center",
        "focus": "fullscreen",
        "dashboard": "center", "devices": "left", "projects": "left",
        "briefing": "center", "crisis": "right",
    }
    priority_map = {
        "map": 1, "focus": 1, "financial": 2, "taun": 2,
        "weather": 3, "schedule": 3, "news": 3,
        "dashboard": 4, "briefing": 2, "devices": 3, "projects": 3,
        "crisis": 10,  # >=10 triggers the frontend's red priority-high styling
    }
    return {
        "type": panel_type,
        "slot": slot_map.get(panel_type, "right"),
        "priority": priority_map.get(panel_type, 3),
        "data": {"_placeholder": True},
    }


class PublicDataProvider:
    """Real public panel data with graceful offline fallback."""

    KNOWN_PLACES = [
        "karachi", "lahore", "islamabad", "pakistan", "iran", "tehran", "india",
        "china", "russia", "ukraine", "gaza", "palestine", "israel", "turkey",
        "afghanistan", "united states", "america", "london", "dubai",
    ]

    def _extract_location(self, query: str, default: str = "Karachi") -> str:
        text = query.lower()
        for place in self.KNOWN_PLACES:
            if place in text: # Prioritize known places if directly mentioned
                return place.title()

        # Relaxed regex for general location extraction
        match = re.search(r"\b(?:in|at|for|near|of|around)\s+([a-zA-Z][a-zA-Z\s\-]{2,40})", query)
        if match:
            candidate = match.group(1).strip(" ?.!,")
            # Filter out common stop words that are not part of place names
            stop_words = {"today", "tomorrow", "now", "latest", "news", "weather", "map", "me"}
            words = [w for w in candidate.split() if w.lower() not in stop_words]
            if words:
                # Take up to 4 words for a place name
                return " ".join(words[:4]).title()

        return default

    def geocode(self, place: str) -> Optional[dict]:
        try:
            data = http_get_json(
                "https://geocoding-api.open-meteo.com/v1/search",
                {"name": place, "count": 1, "language": "en", "format": "json"},
                timeout=8,
            )
            result = (data.get("results") or [None])[0]
            if not result:
                return None
            return {
                "name": result.get("name", place),
                "country": result.get("country", ""),
                "lat": result.get("latitude"),
                "lon": result.get("longitude"),
                "timezone": result.get("timezone", ""),
                "population": result.get("population"),
            }
        except Exception:
            return None

    def weather_panel(self, query: str) -> dict:
        place = self._extract_location(query)
        geo = self.geocode(place)
        if not geo or geo.get("lat") is None or geo.get("lon") is None:
            return {
                "location": place,
                "temp": "--",
                "condition": "Weather service unavailable",
                "hourly": [],
            }

        try:
            data = http_get_json(
                "https://api.open-meteo.com/v1/forecast",
                {
                    "latitude": geo["lat"],
                    "longitude": geo["lon"],
                    "current": "temperature_2m,relative_humidity_2m,wind_speed_10m",
                    "hourly": "temperature_2m",
                    "forecast_days": 1,
                    "timezone": "auto",
                },
                timeout=8,
            )
            current = data.get("current", {})
            times = data.get("hourly", {}).get("time", [])[:5]
            temps = data.get("hourly", {}).get("temperature_2m", [])[:5]
            hourly = [
                {"time": t.split("T")[-1][:5], "temp": round(temp)}
                for t, temp in zip(times, temps)
            ]
            return {
                "location": f"{geo['name']}, {geo['country']}".strip(", "),
                "temp": round(current.get("temperature_2m", 0)),
                "condition": f"Humidity {current.get('relative_humidity_2m', '--')}%, wind {current.get('wind_speed_10m', '--')} km/h",
                "hourly": hourly,
            }
        except Exception:
            return {
                "location": f"{geo['name']}, {geo['country']}".strip(", "),
                "temp": "--",
                "condition": "Weather service unavailable",
                "hourly": [],
            }

    def map_panel(self, query: str, classification: str, mode: str) -> dict:
        place = self._extract_location(query, default="Global")
        geo = self.geocode(place)
        if geo and geo.get("lat") is not None and geo.get("lon") is not None:
            lat, lon = geo["lat"], geo["lon"]
            label = f"{geo['name']}, {geo['country']}".strip(", ")
            delta = 4.0
            bbox = f"{lon-delta},{lat-delta},{lon+delta},{lat+delta}"
            map_url = (
                "https://www.openstreetmap.org/export/embed.html?"
                + urllib.parse.urlencode({"bbox": bbox, "layer": "mapnik", "marker": f"{lat},{lon}"})
            )
            stats = [
                f"Lat: {lat:.2f}",
                f"Lon: {lon:.2f}",
                f"Mode: {mode}",
            ]
            if geo.get("population"):
                stats.insert(2, f"Pop: {geo['population']:,}")
            return {"region": label, "lat": lat, "lon": lon, "mapUrl": map_url, "stats": stats}

        return {
            "region": place,
            "stats": [f"Query: {query[:40]}", f"Classification: {classification}", f"Mode: {mode}"],
        }

    def _is_crisis_headline(self, title: str) -> bool:
        return _text_has_crisis_signal(title.lower())

    def news_panel(self, query: str, response: str, category: str = "world") -> dict:
        category = category if category in ("tech", "world", "local", "crisis") else "world"

        if category == "tech":
            topic = "technology AI software"
        elif category == "crisis":
            topic = "war OR conflict OR crisis OR emergency"
        elif category == "local":
            topic = self._extract_location(query, default="Pakistan")
        else:
            topic = self._extract_location(query, default=query or "world")

        try:
            data = http_get_json(
                "https://api.gdeltproject.org/api/v2/doc/doc",
                {
                    "query": topic,
                    "mode": "artlist",
                    "format": "json",
                    "maxrecords": 4,
                    "sort": "hybridrel",
                },
                timeout=10,
            )
            articles = data.get("articles") or []
            items = []
            for article in articles[:4]:
                title = article.get("title") or "Untitled update"
                source = article.get("sourceCountry") or article.get("domain") or "PUBLIC"
                seen = article.get("seendate", "")
                is_crisis = category == "crisis" or self._is_crisis_headline(title)
                items.append({
                    "source": source,
                    "headline": title[:90],
                    "summary": (article.get("url") or response)[:130],
                    "time": seen[:12] if seen else datetime.now().strftime("%I:%M %p"),
                    "url": article.get("url", ""),
                    "category": category,
                    "isCrisis": is_crisis,
                })
            if items:
                return {"items": items, "category": category}
        except Exception:
            pass

        return {
            "category": category,
            "items": [
                {
                    "source": "CAIRO",
                    "headline": (query[:80] or "News service unavailable"),
                    "summary": response[:160] + ("..." if len(response) > 160 else ""),
                    "time": datetime.now().strftime("%I:%M %p"),
                    "category": category,
                    "isCrisis": category == "crisis",
                }
            ]
        }


# ====================================================================
#  CAIRO CORE (unchanged core logic, extracted for clarity)
# ====================================================================

def load_config():
    global LOCAL_MODEL, GROQ_MODEL
    try:
        import config
        LOCAL_MODEL = getattr(config, "LOCAL_MODEL", LOCAL_MODEL)
        GROQ_MODEL = getattr(config, "GROQ_MODEL", GROQ_MODEL)
    except ImportError:
        pass


class CairoCore:
    def __init__(
        self,
        use_voice: bool = False,
        whisper_model: str = "base",
        piper_model: Optional[str] = None,
        tts_only: bool = False,
    ):
        load_config()
        self.memory = CairoMemory()
        self.privacy = CairoPrivacy()
        self.use_voice = use_voice and VOICE_AVAILABLE
        self.tts_only = tts_only
        self.voice = None
        self.current_mode = "normal"

        if self.use_voice:
            model_path = piper_model or DEFAULT_PIPER_MODEL
            self.voice = CairoVoice(whisper_model=whisper_model, piper_model=model_path)
            if not self.tts_only:
                self.voice.load_whisper()
            if model_path and os.path.exists(model_path):
                self.voice.load_piper(model_path)

    def _load_groq_key(self) -> Optional[str]:
        try:
            import config
            if hasattr(config, "GROQ_API_KEY") and config.GROQ_API_KEY != "your_groq_api_key_here":
                return config.GROQ_API_KEY
        except ImportError:
            pass
        return os.getenv("GROQ_API_KEY")

    def query_ollama(self, prompt: str, mode: str = "normal") -> str:
        mood_hint = detect_mood_hint(prompt)
        prefs = self.memory.build_preferences_context()
        system = build_system_prompt(mode=mode, preferences_context=prefs, mood_hint=mood_hint)

        full_prompt = system + "\n\n"
        for msg in self.memory.get_recent_history(8):
            role_label = "BOSS" if msg["role"] == "user" else "CAIRO"
            full_prompt += f"{role_label}: {msg['content']}\n"
        full_prompt += f"BOSS: {prompt}\nCAIRO:"

        try:
            payload = {
                "model": LOCAL_MODEL,
                "prompt": full_prompt,
                "stream": False,
                "options": {
                    "temperature": 0.65,
                    "num_predict": 300,
                    "top_k": 30,
                    "top_p": 0.85,
                    "num_ctx": 4096,
                },
            }
            return http_post_json(
                OLLAMA_URL,
                payload,
                timeout=45,
            ).get("response", "No response received.").strip()
        except (ConnectionError, OSError):
            return None  # Signal that Ollama is down — caller can fall back to Groq
        except Exception as e:
            return f"Local pipeline connection drop, boss: {e}"

    def _fallback_response(self, prompt: str, mode: str = "normal") -> str:
        prompt_lower = prompt.lower()
        if "taun" in prompt_lower or mode == "taun":
            return "Local brain is offline, boss. Can't retrieve Taun's history right now."
        return "Ollama is currently unreachable, boss. General research can still run via Groq, but private local databases are locked."

    def query_groq(self, prompt: str) -> str:
        api_key = self._load_groq_key()
        if not api_key:
            return "Boss, I need an active Groq API key for public queries. Please add it to your config.py."

        sanitized_prompt, _ = sanitize_for_groq(prompt)
        messages = [{"role": "system", "content": GROQ_SYSTEM_PROMPT}]

        for msg in self.memory.get_recent_history(15):
            safe_content, _ = sanitize_for_groq(msg['content'])
            role = "user" if msg['role'] == "user" else "assistant"
            messages.append({"role": role, "content": safe_content})

        messages.append({"role": "user", "content": sanitized_prompt})

        for attempt in range(2):
            try:
                headers = {
                    "Authorization": f"Bearer {api_key}",
                    "Content-Type": "application/json",
                }
                data = {
                    "model": GROQ_MODEL,
                    "messages": messages,
                    "temperature": 0.45,
                    "max_tokens": 400,
                }
                result = http_post_json(GROQ_API_URL, data, headers=headers, timeout=30)
                return result["choices"][0]["message"]["content"].strip()
            except Exception as e:
                if attempt < 1:
                    continue
                return f"Groq interface failed, boss: {e}"

    def _handle_builtin_commands(self, user_input: str) -> Optional[str]:
        lower = user_input.lower()
        # Intercept Iran Demo and deliver an authentic, jarvis-style briefing string
        if "iran demo" in lower:
            return (
                "Tactical telemetry established, boss. Pulling up live satellite imagery "
                "and active regional intelligence streams for Iran on your primary viewing area now."
            )

        # Dynamic Time Intercept
        time_keywords = ["time", "clock"]
        time_triggers = ["what", "tell me", "do you know", "current"]
        if any(kw in lower for kw in time_keywords) and any(tr in lower for tr in time_triggers):
            now = datetime.now()
            return f"Boss, it's {now.strftime('%I:%M %p')}."

        # Dynamic Date Intercept
        date_keywords = ["date", "day", "today", "tomorrow"]
        date_triggers = ["what", "tell me", "do you know", "current", "is it"]
        if (any(kw in lower for kw in date_keywords) and any(tr in lower for tr in date_triggers)) or ("today's date" in lower):
            now = datetime.now()
            return f"Boss, today is {now.strftime('%A, %B %d')}."

        # Database memory commands
        remember_response = self.memory.remember_from_input(user_input)
        if remember_response:
            return remember_response

        return None

    def _is_ollama_reachable(self) -> bool:
        """Quick check if Ollama is running before we route a query to it."""
        try:
            import socket
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            s.settimeout(1)
            s.connect(("localhost", 11434))
            s.close()
            return True
        except Exception:
            return False

    def route_query(self, user_input: str) -> dict:
        """
        Core routing — now returns a dict with response + metadata for the bridge.
        Keys: 'response', 'classification', 'mode', 'orb_state'
        """
        if self.privacy.lockdown:
            return {
                "response": self.privacy.enter_lockdown(),
                "classification": "local",
                "mode": "lockdown",
                "orb_state": "lockdown",
            }

        # 1. Privacy Gating
        privacy_response = self.privacy.handle_command(user_input)
        if privacy_response is not None:
            orb = "ghost" if "ghost" in user_input.lower() or "go dark" in user_input.lower() else "eyes_off" if "eyes off" in user_input.lower() else "idle"
            if privacy_response == "":
                orb = "ghost"
            self.memory.save_message("user", user_input)
            if privacy_response:
                self.memory.save_message("cairo", privacy_response)
            return {
                "response": privacy_response,
                "classification": "local",
                "mode": self.current_mode,
                "orb_state": orb,
            }

        self.memory.save_message("user", user_input)

        # 2. Builtin commands
        builtin = self._handle_builtin_commands(user_input)
        if builtin:
            self.memory.save_message("cairo", builtin)
            return {
                "response": builtin,
                "classification": "local",
                "mode": "normal",
                "orb_state": "idle",
            }

        # 3. Mode selection
        self.current_mode = detect_operational_mode(user_input)
        if self.privacy.lockdown:
            self.current_mode = "lockdown"

        # 4. Classification & LLM dispatch
        classification = classify_request(user_input)
        orb_state = "processing"

        if classification == "local":
            # Check if Ollama is actually reachable before trying
            if self._is_ollama_reachable():
                response = self.query_ollama(user_input, mode=self.current_mode)
                if response is None:
                    # Ollama was reachable a moment ago but failed now — try Groq as fallback
                    response = self.query_groq(user_input)
                    if response and not response.startswith("Groq interface failed"):
                        classification = "public"  # Mark as public since Groq handled it
            else:
                # Ollama is not installed/not running — go directly to Groq
                response = self.query_groq(user_input)
                if response and not response.startswith("Groq interface failed"):
                    classification = "public"  # Mark as public since Groq handled it
                else:
                    # Both pipelines failed
                    response = "Boss, both my local and public pipelines are unreachable right now. Check that Ollama is running and your Groq API key is configured."
        else:
            response = self.query_groq(user_input)

        self.memory.save_message("cairo", response)

        return {
            "response": response,
            "classification": classification,
            "mode": self.current_mode,
            "orb_state": orb_state,
        }

    def run_terminal(self):
        """Original terminal loop — kept intact for headless operation."""
        print("\n" + "=" * 50)
        print("            CAIRO CORE INITIALIZED")
        print("=" * 50)
        if self.tts_only:
            print("Mode: [TTS-ONLY] - Text inputs -> Voice output")
        elif self.use_voice:
            print("Mode: [LIVE-VOICE] - Voice -> Voice (Hands-free)")
        else:
            print("Mode: [CONSOLE] - Standard Text loop")
        print("Calibrated and online. Say 'exit' or Ctrl+C to shutdown.\n")

        if self.voice:
            self.voice.play_sound("wake")

        while True:
            try:
                if self.privacy.ghost_mode:
                    user_input = input("[ghost mode] ").strip() if not self.use_voice else (self.voice.listen(timeout_seconds=4) if self.voice else "")
                    if not user_input:
                        continue
                    privacy_response = self.privacy.handle_command(user_input)
                    if privacy_response and privacy_response != "":
                        print(f"\nCairo: {privacy_response}\n")
                        if self.voice:
                            self.voice.play_sound("wake")
                            self.voice.speak(privacy_response, mode="normal")
                    continue

                if self.use_voice and self.voice and not self.tts_only:
                    self.voice.play_sound("listening")
                    user_input = self.voice.listen()
                    if not user_input:
                        continue
                else:
                    user_input = input("> ").strip()

                if user_input.lower() == "exit":
                    if self.voice:
                        self.voice.play_sound("shutdown")
                    print("Systems powering down. Goodbye, boss.")
                    break

                if not user_input:
                    continue

                if self.voice:
                    self.voice.play_sound("processing")

                result = self.route_query(user_input)
                response = result["response"]
                if not response:
                    continue

                if self.voice:
                    self.voice.speak(response, mode=result["mode"])
                else:
                    print(f"\nCairo: {response}\n")

            except KeyboardInterrupt:
                if self.voice:
                    self.voice.play_sound("shutdown")
                print("\n\nSystems powering down. Goodbye, boss.")
                break
            except Exception as e:
                if self.voice:
                    self.voice.play_sound("error")
                print(f"\nSystem loop anomaly: {e}")


# ====================================================================
#  CAIRO BRIDGE — WebSocket server that connects main.py to the HTML UI
# ====================================================================

class CairoBridge:
    """
    Wraps CairoCore and streams every state transition to cairo-ui.html
    over a WebSocket. Also serves the UI file over HTTP.

    Protocol (backend → frontend):
      {"type": "state_update", "state": {...CairoUIState...}}
      {"type": "response", "text": "...", "mode": "normal"}

    Protocol (frontend → backend):
      {"type": "query", "text": "Hey Cairo..."}
      {"type": "voice_amplitude", "amplitude": 0.0-1.0}   (future: voice viz)
    """

    def __init__(self, core: CairoCore, ws_host: str = "localhost", ws_port: int = 8765, http_port: int = 8080):
        self.core = core
        self.data = PublicDataProvider()
        self.ws_host = ws_host
        self.ws_port = ws_port
        self.http_port = http_port
        self.clients: Set = set()
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ws_thread: Optional[threading.Thread] = None
        self._http_thread: Optional[threading.Thread] = None
        self._start_time = time.time()

    # ---------------------------------------------------------------
    #  Device stats — uses psutil on all platforms, degrades gracefully
    # ---------------------------------------------------------------
    def _device_stats(self) -> dict:
        stats = {
            "cpu": None, "ramUsed": None, "ramTotal": None,
            "storageFree": None, "storageTotal": None,
            "pcBattery": None, "phoneBattery": None,
            "networkStatus": "Local", "uptime": None,
        }
        # CPU — try psutil first, fall back to os.getloadavg
        try:
            import psutil
            stats["cpu"] = round(psutil.cpu_percent(interval=0.3))
        except Exception:
            try:
                if hasattr(os, "getloadavg") and os.cpu_count():
                    load1 = os.getloadavg()[0]
                    stats["cpu"] = min(100, round(load1 / os.cpu_count() * 100))
            except Exception:
                pass

        # RAM — try psutil first, fall back to /proc/meminfo on Linux
        try:
            import psutil
            mem = psutil.virtual_memory()
            stats["ramTotal"] = round(mem.total / (1024 ** 3), 1)
            stats["ramUsed"] = round(mem.used / (1024 ** 3), 1)
        except Exception:
            try:
                if sys.platform.startswith("linux"):
                    meminfo = {}
                    with open("/proc/meminfo") as f:
                        for line in f:
                            parts = line.split(":")
                            if len(parts) == 2:
                                meminfo[parts[0].strip()] = int(parts[1].strip().split()[0])
                    total_kb = meminfo.get("MemTotal", 0)
                    avail_kb = meminfo.get("MemAvailable", total_kb)
                    if total_kb:
                        stats["ramTotal"] = round(total_kb / 1024 / 1024, 1)
                        stats["ramUsed"] = round((total_kb - avail_kb) / 1024 / 1024, 1)
            except Exception:
                pass

        # Storage
        try:
            usage = shutil.disk_usage(str(Path.home()))
            stats["storageTotal"] = round(usage.total / (1024 ** 3), 1)
            stats["storageFree"] = round(usage.free / (1024 ** 3), 1)
        except Exception:
            pass

        # Battery
        try:
            import psutil
            batt = psutil.sensors_battery()
            if batt:
                stats["pcBattery"] = round(batt.percent)
        except Exception:
            pass

        # Uptime
        uptime_s = int(time.time() - self._start_time)
        h, rem = divmod(uptime_s, 3600)
        m, _ = divmod(rem, 60)
        stats["uptime"] = f"{h}h {m}m"
        return stats

    # ---------------------------------------------------------------
    #  Recent project folders — scans configured or common dev dirs
    # ---------------------------------------------------------------
    def _scan_projects(self, limit: int = 6) -> list:
        try:
            import config
            search_dirs = getattr(config, "PROJECT_DIRS", None)
        except ImportError:
            search_dirs = None
        if not search_dirs:
            home = Path.home()
            search_dirs = [
                str(home / "projects"), str(home / "dev"),
                str(home / "code"), str(home / "Documents" / "projects"),
            ]

        found, seen = [], set()
        for base in search_dirs:
            p = Path(base)
            if not p.is_dir():
                continue
            try:
                for entry in p.iterdir():
                    if entry.is_dir() and not entry.name.startswith(".") and entry.name not in seen:
                        seen.add(entry.name)
                        stat = entry.stat()
                        found.append({
                            "name": entry.name,
                            "modified": datetime.fromtimestamp(stat.st_mtime).strftime("%b %d"),
                            "_mtime": stat.st_mtime,
                        })
            except Exception:
                continue

        found.sort(key=lambda c: c["_mtime"], reverse=True)
        return [{"name": c["name"], "modified": c["modified"]} for c in found[:limit]]

    # ---------------------------------------------------------------
    #  Today's schedule — reads from config if the user has wired one in
    # ---------------------------------------------------------------
    def _today_schedule(self) -> list:
        try:
            import config
            items = getattr(config, "TODAY_SCHEDULE", None)
            if items:
                return items
        except ImportError:
            pass
        return []

    # ---------------------------------------------------------------
    #  Composite panel data builders
    # ---------------------------------------------------------------
    def _build_dashboard_data(self, query: str) -> dict:
        weather = self.data.weather_panel(query or "Karachi")
        world_news = self.data.news_panel(query, "", category="world").get("items", [])
        tech_news = self.data.news_panel(query, "", category="tech").get("items", [])
        return {
            "devices": self._device_stats(),
            "weather": weather,
            "schedule": self._today_schedule(),
            "projects": self._scan_projects(),
            "news": (world_news[:3] + tech_news[:2]),
        }

    def _build_briefing_data(self, query: str) -> dict:
        weather = self.data.weather_panel(query or "Karachi")
        headlines = self.data.news_panel(query, "", category="world").get("items", [])[:2]
        return {
            "weather": weather,
            "headlines": headlines,
            "schedule": self._today_schedule(),
            "taunStatus": "All quiet, boss.",
        }

    def _build_crisis_data(self, query: str) -> dict:
        data = self.data.news_panel(query, "", category="crisis")
        items = [it for it in data.get("items", []) if it.get("isCrisis")]
        return {"items": items or data.get("items", [])}

    # ---------------------------------------------------------------
    #  WebSocket handler — one per connected frontend client
    # ---------------------------------------------------------------
    async def _ws_handler(self, websocket):
        self.clients.add(websocket)
        remote = websocket.remote_address
        print(f"  ╰─ UI connected: {remote[0]}:{remote[1]}")

        idle_task: Optional[asyncio.Task] = None

        async def _push_idle_dashboard():
            """After 5s with no active query, surface the default HUD."""
            try:
                await asyncio.sleep(5)
                panel = _make_panel_def("dashboard")
                panel["data"] = self._build_dashboard_data("")
                await self._send_state(websocket, self._make_state("idle", [panel]))
            except asyncio.CancelledError:
                pass
            except Exception:
                pass

        def _restart_idle_timer():
            nonlocal idle_task
            if idle_task and not idle_task.done():
                idle_task.cancel()
            idle_task = asyncio.ensure_future(_push_idle_dashboard())

        try:
            # Send the dashboard immediately on first connection so the
            # default HUD (clock, device stats, weather, schedule, projects)
            # is what greets a cold start rather than a bare idle orb.
            dashboard_panel = _make_panel_def("dashboard")
            dashboard_panel["data"] = self._build_dashboard_data("")
            await self._send_state(websocket, self._make_state("idle", [dashboard_panel]))
            _restart_idle_timer()

            async for message in websocket:
                try:
                    data = json.loads(message)
                except json.JSONDecodeError:
                    continue

                msg_type = data.get("type", "")

                if msg_type == "query":
                    if idle_task and not idle_task.done():
                        idle_task.cancel()
                    await self._handle_query(websocket, data.get("text", ""))
                    _restart_idle_timer()

                elif msg_type == "sound_trigger":
                    trigger = data.get("trigger", "")
                    print(f"  🔊 [sound trigger] {trigger}")
                    if self.core.voice:
                        try:
                            self.core.voice.play_sound(trigger)
                        except Exception:
                            pass  # sound not critical

        except Exception as e:
            print(f"  ╰─ UI disconnected: {e}")
        finally:
            if idle_task and not idle_task.done():
                idle_task.cancel()
            self.clients.discard(websocket)

    # ---------------------------------------------------------------
    #  Core query flow — mirrors Cairo.run() but streams states to UI
    # ---------------------------------------------------------------
    async def _handle_query(self, websocket, text: str):
        if not text.strip():
            return

        # --- Device Dispatcher Logic ---
        lower_text = text.lower()
        dispatch_map = {
            "youtube": "youtube",
            "google": "google",
            "search": "search",
            "maps": "maps"
        }
        
        for kw, app_type in dispatch_map.items():
            if kw in lower_text:
                # Extract query: remove the keyword and trim
                query = text.replace(kw, "").strip() if kw != "search" else text
                # Simple cleanup for "search for ..." or "search ..."
                query = re.sub(r"^(search\s+for\s+|search\s+)", "", query, flags=re.IGNORECASE).strip()
                
                # Broadcast processing state
                await self._broadcast_state(self._make_state("processing", []))
                
                # Execute on devices
                dev_results = await search_on_device(query, app_type)
                summary = summarize_devices(dev_results)
                
                # Return to idle (or speaking) and provide response
                await self._broadcast_state(self._make_state("idle", response=summary, mode="normal"))
                return

        now_iso = datetime.now().isoformat()

        # ── Step 1: PROCESSING ──
        await self._broadcast_state(self._make_state("processing", []))

        # ── Step 2: Route the query ──
        result = self.core.route_query(text)
        response_text = result.get("response", "")
        mode = result.get("mode", "normal")
        classification = result.get("classification", "public")

        if not response_text:
            # Ghost mode or suppressed — return to idle
            await self._broadcast_state(self._make_state("idle", []))
            return

        # ── Step 3: Decide which panels to show ──
        panels = decide_panels(text, classification)

        # ── Step 4: Populate panel data ──
        panels = self._populate_panel_data(panels, text, response_text, classification)

        # ── Step 5: SPEAKING state with panels ──
        orb_state = result.get("orb_state", "speaking")
        await self._broadcast_state(self._make_state(orb_state, panels))

        # ── Step 6: Send response text ──
        await websocket.send(json.dumps({
            "type": "response",
            "text": response_text,
            "mode": mode,
        }))

        # ── NEW: Fire up the Piper engine in a background thread ──
        if self.core.voice:
            threading.Thread(
                target=self.core.voice.speak,
                args=(response_text, mode),
                daemon=True
            ).start()

        # ── Step 7: Simulate voice amplitude stream for ~1.5s then settle to IDLE ──
        amp_duration = min(1.8, max(0.6, len(response_text) * 0.02))
        amp_steps = int(amp_duration * 30)
        for i in range(amp_steps):
            t = i / max(amp_steps - 1, 1)
            # Natural speech envelope: rise, sustain, fall
            if t < 0.15:
                amp = t / 0.15 * 0.7
            elif t < 0.75:
                amp = 0.7 + 0.15 * (0.5 + 0.5 * __import__("math").sin(i * 0.4))
            else:
                amp = 0.7 * (1 - (t - 0.75) / 0.25)
            amp = max(0, min(1, amp + __import__("random").uniform(-0.05, 0.05)))
            await self._broadcast_amplitude(amp)
            await asyncio.sleep(1 / 30)

        await self._broadcast_amplitude(0)

        # ── Step 8: Settle to IDLE (corner orb + panels remain) ──
        await self._broadcast_state(self._make_state("idle", panels))

    # ---------------------------------------------------------------
    #  State builders
    # ---------------------------------------------------------------
    def _make_state(self, orb_state: str, panels: list) -> dict:
        # The dashboard is the default home screen, not an overlay panel —
        # the ambient pulse should still show underneath it, same as bare idle.
        is_only_dashboard = len(panels) == 1 and panels[0].get("type") == "dashboard"
        return {
            "layer": 4 if panels else (3 if orb_state != "idle" else 2),
            "orbState": orb_state,
            "activePanels": panels,
            "ambientPulseVisible": orb_state == "idle" and (len(panels) == 0 or is_only_dashboard),
            "backgroundIndicator": None,
            "voiceAmplitude": 0,
            "currentTime": datetime.now().isoformat(),
        }

    def _populate_panel_data(self, panels: list, query: str, response: str, classification: str) -> list:
        """Fill in real panel data from the query context and response."""
        for panel in panels:
            ptype = panel["type"]

            if ptype == "news":
                category = _extract_news_category(query)
                panel["data"] = self.data.news_panel(query, response, category=category)
            elif ptype == "map":
                panel["data"] = self.data.map_panel(query, classification, self.core.current_mode)
                if _text_has_crisis_signal(query.lower()):
                    panel["data"]["isCrisis"] = True
            elif ptype == "schedule":
                now = datetime.now()
                panel["data"] = {
                    "events": [
                        {"time": now.strftime("%I:%M %p"), "title": query[:50],
                         "detail": "Current query", "priority": "daily"},
                    ]
                }
            elif ptype == "weather":
                panel["data"] = {
                    **self.data.weather_panel(query),
                }
            elif ptype == "taun":
                panel["data"] = {
                    "lastFed": "Check local vault",
                    "feedCountdown": "—",
                    "health": {"Status": "Nominal", "Mood": "Content"},
                    "logs": [{"date": datetime.now().strftime("%b %d"), "note": "Taun data stored locally"}],
                }
            elif ptype == "financial":
                panel["data"] = {
                    "total": "—",
                    "categories": [{"label": "Financial data is local-only", "amount": 0}],
                }
            elif ptype == "focus":
                panel["data"] = {
                    "task": query[:60],
                    "timer": "00:00",
                }
            elif ptype == "devices":
                panel["data"] = self._device_stats()
            elif ptype == "projects":
                panel["data"] = {"projects": self._scan_projects()}
            elif ptype == "briefing":
                panel["data"] = self._build_briefing_data(query)
            elif ptype == "crisis":
                panel["data"] = self._build_crisis_data(query)
            elif ptype == "dashboard":
                panel["data"] = self._build_dashboard_data(query)
        return panels

    async def _send_state(self, websocket, state: dict):
        try:
            await websocket.send(json.dumps({"type": "state_update", "state": state}))
        except Exception:
            pass

    async def _broadcast_state(self, state: dict):
        if not self.clients:
            return
        msg = json.dumps({"type": "state_update", "state": state})
        await asyncio.gather(
            *[client.send(msg) for client in list(self.clients)],
            return_exceptions=True,
        )

    async def _broadcast_amplitude(self, amp: float):
        if not self.clients:
            return
        msg = json.dumps({"type": "voice_amplitude", "amplitude": round(amp, 3)})
        await asyncio.gather(
            *[client.send(msg) for client in list(self.clients)],
            return_exceptions=True,
        )

    # ---------------------------------------------------------------
    #  HTTP file server — serves cairo-ui.html on a background thread
    # ---------------------------------------------------------------
    def _start_http_server(self):
        """Serve cairo-ui.html from the current directory on a separate thread."""
        if not HTTP_AVAILABLE:
            print("⚠ http.server unavailable. Serve cairo-ui.html manually.")
            return

        ui_dir = Path(__file__).parent

        class CairoHTTPHandler(SimpleHTTPRequestHandler):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, directory=str(ui_dir), **kwargs)

            def log_message(self, fmt, *args):
                # Quiet logging
                pass

        try:
            httpd = HTTPServer((self.ws_host, self.http_port), CairoHTTPHandler)
            print(f"  🌐 UI server: http://{self.ws_host}:{self.http_port}/cairo-ui.html")
            httpd.serve_forever()
        except OSError as e:
            print(f"  ⚠ HTTP server failed (port {self.http_port} in use?): {e}")

    # ---------------------------------------------------------------
    #  WebSocket server — runs on its own asyncio event loop thread
    # ---------------------------------------------------------------
    def _start_ws_server(self):
        """Run the WebSocket server on a dedicated asyncio event loop."""

        async def _serve():
            print(f"  🔌 WebSocket server: ws://{self.ws_host}:{self.ws_port}")
            async with ws_serve(self._ws_handler, self.ws_host, self.ws_port):
                await asyncio.Future()  # run forever

        loop = asyncio.new_event_loop()
        self._loop = loop
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_serve())
        except Exception as e:
            print(f"  ⚠ WebSocket server stopped: {e}")

    # ---------------------------------------------------------------
    #  Public: start everything
    # ---------------------------------------------------------------
    def start(self, open_browser: bool = False):
        """Launch HTTP + WebSocket servers in background threads."""
        if not WS_AVAILABLE:
            print("❌ websockets library not installed. Run: pip install websockets")
            return

        print("\n" + "=" * 56)
        print("  CAIRO BRIDGE — Streaming UI Server")
        print("=" * 56)

        # HTTP server thread (daemon so it dies with main)
        self._http_thread = threading.Thread(target=self._start_http_server, daemon=True, name="cairo-http")
        self._http_thread.start()

        # WebSocket server thread
        self._ws_thread = threading.Thread(target=self._start_ws_server, daemon=True, name="cairo-ws")
        self._ws_thread.start()

        # Brief pause to let servers bind
        import time
        time.sleep(0.5)

        if open_browser:
            url = f"http://{self.ws_host}:{self.http_port}/cairo-ui.html"
            print(f"  🖥  Opening {url}")
            webbrowser.open(url)

        print(f"\n  Cairo is live. Open:")
        print(f"    http://{self.ws_host}:{self.http_port}/cairo-ui.html")
        print(f"\n  Terminal loop starting below (type 'exit' to quit)...\n")

    def stop(self):
        """Graceful shutdown of all background threads."""
        if self._loop:
            self._loop.call_soon_threadsafe(self._loop.stop)
        print("  🔌 Bridge servers stopped.")


# ====================================================================
#  ENTRY POINT
# ====================================================================

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Cairo — Personal OS")
    parser.add_argument("--voice", action="store_true", help="Full voice mode (Whisper + Piper)")
    parser.add_argument("--tts", action="store_true", help="TTS only (text in, voice output)")
    parser.add_argument("--no-tts", action="store_true", help="Disable backend speech while serving the UI")
    parser.add_argument("--whisper-model", default="base", help="Whisper model size")
    parser.add_argument("--piper-model", default=None, help="Path to Piper ONNX model")
    parser.add_argument("--serve", action="store_true", help="Start WebSocket bridge + HTTP UI server")
    parser.add_argument("--no-browser", action="store_true", help="Don't auto-open the browser")
    parser.add_argument("--ws-port", type=int, default=8765, help="WebSocket port (default: 8765)")
    parser.add_argument("--http-port", type=int, default=8080, help="HTTP UI port (default: 8080)")

    args = parser.parse_args()
    use_voice = args.voice or args.tts or (args.serve and not args.no_tts)
    tts_only = (args.tts or (args.serve and not args.no_tts)) and not args.voice

    core = CairoCore(
        use_voice=use_voice,
        whisper_model=args.whisper_model,
        piper_model=args.piper_model,
        tts_only=tts_only,
    )

    if args.serve:
        bridge = CairoBridge(core, ws_port=args.ws_port, http_port=args.http_port)
        bridge.start(open_browser=not args.no_browser)


    # Always run the terminal loop (it blocks, but bridge servers are daemon threads)
    core.run_terminal()