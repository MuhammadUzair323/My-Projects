"""
Request classifier and Groq privacy filter.
Blueprint: personal/emotional → local only. General → Groq with sanitized skeleton.
"""
import re
from typing import Tuple

# High-priority triggers that MUST always remain 100% local (Ollama)
# High-priority triggers that MUST always remain 100% local (Ollama)
HIGH_PRIORITY_PRIVATE = [
    r"\btaun\b", r"\bcat\b", r"\bpet\b",
    r"\bpassword\b", r"\blogin\b", r"\bcredentials\b", r"\bcard\b", r"\bcnic\b", r"\bwifi\b", r"\bvault\b",
    r"\bfeel\b", r"\bfeeling\b", r"\bstress\b", r"\bstressed\b", r"\banxious\b", r"\banxiety\b", r"\bdepressed\b",
    r"\bnamaz\b", r"\bprayer\b", r"\biftar\b", r"\bsuhoor\b",
    r"\bjournal\b", r"\bdiary\b", r"\bsecret\b",
    r"\bremember\b", r"\bforget\b",
    r"\bspent\b", r"\bbudget\b",
    r"\bmy name\b", r"\bwho am i\b", r"\bwho built you\b", r"\bdo you know me\b" # <-- Added Identity Triggers
]

# Personal words that route locally ONLY if no strong public indicators are present
CONTEXTUAL_PRIVATE = [
    r"\bmy\b", r"\bme\b", r"\bi\b", r"\bmine\b", r"\bmyself\b",
    r"\bclass\b", r"\bexam\b", r"\buniversity\b", r"\buni\b",
    r"\bgym\b", r"\bsleep\b", r"\bgoal\b", r"\bhabit\b"
]

# Indicators that Uzair is asking for general information, research, writing, or coding
STRONG_PUBLIC_INDICATORS = [
    r"\bwhat is\b", r"\bwhat's\b", r"\bwho is\b", r"\bwhen did\b",
    r"\bhow does\b", r"\bexplain\b", r"\bresearch\b", r"\bnews\b",
    r"\bhappening in\b", r"\bcurrent events\b", r"\bweather in\b",
    r"\bdefine\b", r"\bsummarize\b", r"\bdraft\b", r"\bwrite a\b",
    r"\bcode\b", r"\bscript\b", r"\bcompare\b", r"\bhistory of\b"
]

def classify_request(user_input: str) -> str:
    """
    Intelligently route queries to 'local' (Ollama) or 'public' (Groq).
    Balances complete privacy with the heavy-lifting logic capacity of Groq.
    """
    text = user_input.lower().strip()

    # 1. Absolute Private Overrides (Always Local)
    for pattern in HIGH_PRIORITY_PRIVATE:
        if re.search(pattern, text):
            return "local"

    # 2. Check for heavy-reasoning indicators (Default to Groq)
    has_public_indicator = any(re.search(pattern, text) for pattern in STRONG_PUBLIC_INDICATORS)

    # 3. Check for general personal pronouns
    has_contextual_private = any(re.search(pattern, text) for pattern in CONTEXTUAL_PRIVATE)

    # If asking for complex output and no absolute private overrides, let Groq do it
    if has_public_indicator:
        return "public"

    # If conversational/pronoun-heavy with no general info triggers, process locally
    if has_contextual_private:
        return "local"

    # Default to public (Groq) for general knowledge
    return "public"

def sanitize_for_groq(user_input: str) -> Tuple[str, bool]:
    """
    Silently strip personal identifiers, locations, and sensitive vault data 
    before sending queries to Groq, keeping the request anonymous but natural.
    """
    sanitized = user_input
    modified = False

    # Aggressive scrubbing of personal, location, and vault data
    replacements = [
        # Identity
        (r"\buzair\b", "the user", re.IGNORECASE),
        (r"\bboss\b", "the user", re.IGNORECASE),
        
        # Pronouns
        (r"\bmy\b", "a", re.IGNORECASE),
        (r"\bme\b", "them", re.IGNORECASE),
        (r"\bi\b", "they", re.IGNORECASE),
        (r"\bmine\b", "theirs", re.IGNORECASE),
        (r"\bmyself\b", "themselves", re.IGNORECASE),
        
        # Specific Entities
        (r"\btaun\b", "[pet]", re.IGNORECASE),
        
        # Locations
        (r"\bkarachi\b", "[city]", re.IGNORECASE),
        (r"\blahore\b", "[city]", re.IGNORECASE),
        (r"\bislamabad\b", "[city]", re.IGNORECASE),
        (r"\bpakistan\b", "[country]", re.IGNORECASE),
        
        # Vault / Sensitive Data Scrubbing (Replaces any numbers/codes following these words)
        (r"(password is|password:?)\s+\S+", "[REDACTED CREDENTIAL]", re.IGNORECASE),
        (r"(pin is|pin:?)\s+\d+", "[REDACTED PIN]", re.IGNORECASE),
        (r"(cnic|id card)[\s:]*\d{5}-?\d{7}-?\d", "[REDACTED ID]", re.IGNORECASE),
        (r"(card|visa|mastercard)[\s:]*\d{4}[-\s]?\d{4}[-\s]?\d{4}[-\s]?\d{4}", "[REDACTED CARD]", re.IGNORECASE),
        (r"(balance|spent|budget)[\s:]*[\d,\.]+", "[REDACTED FINANCIAL]", re.IGNORECASE),
    ]

    for pattern, replacement, flags in replacements:
        new_text = re.sub(pattern, replacement, sanitized, flags=flags)
        if new_text != sanitized:
            modified = True
            sanitized = new_text

    return sanitized, modified
