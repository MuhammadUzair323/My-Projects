import re

def test_classifier():
    test_cases = [
        ("hey cairo whats the capital of france?", "public"),
        ("what's my schedule for today?", "local"),
        ("how are you feeling?", "local"),
        ("tell me about taun", "local"),
        ("what's the weather like?", "public"),
        ("explain quantum physics", "public"),
        ("i'm feeling stressed", "local"),
    ]
    
    private_words = [
        r"\bmy\b", r"\bme\b", r"\bi\b", r"\bmine\b", r"\bmyself\b",
        r"\bprivate\b", r"\bpersonal\b", r"\bsecret\b", r"\bvault\b",
        r"\btaun\b",
        r"\bfeel\b", r"\bfeeling\b", r"\bemotion\b", r"\bstress\b",
        r"\bsad\b", r"\bangry\b", r"\banxious\b",
        r"\bdoctor\b", r"\bhealth\b", r"\bmedical\b",
        r"\bpassword\b", r"\blogin\b", r"\baccount\b"
    ]
    
    print("Testing classifier:")
    print("-" * 50)
    
    all_passed = True
    for query, expected in test_cases:
        input_lower = query.lower()
        result = "local" if any(re.search(p, input_lower) for p in private_words) else "public"
        status = "PASS" if result == expected else "FAIL"
        print(f"{status} | '{query}' -> {result} (expected: {expected})")
        if status == "FAIL":
            all_passed = False
    
    print("-" * 50)
    if all_passed:
        print("All tests passed!")
    else:
        print("Some tests failed!")

if __name__ == "__main__":
    test_classifier()
