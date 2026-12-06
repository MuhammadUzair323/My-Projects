"""Tests for privacy guardrails and PII redaction."""

import unittest
from cairo.core.privacy import CairoPrivacy, PIIRedactor, RoutingPolicy, RoutingDecision, Level
from cairo.core.classifier import Classification, classify_request


class PrivacyTests(unittest.TestCase):
    def setUp(self):
        self.privacy = CairoPrivacy()
        self.redactor = PIIRedactor()
        self.policy = RoutingPolicy()

    # -------------------------------------------------------------------
    # CairoPrivacy state machine
    # -------------------------------------------------------------------
    def test_eyes_off_on(self):
        self.assertFalse(self.privacy.eyes_off)
        resp = self.privacy.handle_command("eyes off")
        self.assertTrue(self.privacy.eyes_off)
        self.assertIn("suspended", resp)

    def test_eyes_on(self):
        self.privacy.eyes_off = True
        resp = self.privacy.handle_command("eyes on")
        self.assertFalse(self.privacy.eyes_off)
        self.assertIn("restored", resp)

    def test_ghost_mode(self):
        resp = self.privacy.handle_command("ghost mode")
        self.assertTrue(self.privacy.ghost_mode)
        self.assertIn("Ghost Mode", resp)

        resp = self.privacy.handle_command("hey cairo")
        self.assertFalse(self.privacy.ghost_mode)
        self.assertIn("Back, boss", resp)

    def test_lockdown(self):
        resp = self.privacy.handle_command("lockdown")
        self.assertTrue(self.privacy.lockdown)
        self.assertIn("Lockdown", resp)

    def test_status_report(self):
        resp = self.privacy.handle_command("cairo status")
        self.assertIn("Vision:", resp)
        self.assertIn("Ghost Mode:", resp)
        self.assertIn("Security Boundaries:", resp)

    # -------------------------------------------------------------------
    # PII Redaction
    # -------------------------------------------------------------------
    def test_redact_names(self):
        text, touched = self.redactor.redact("Hey uzair, how are you boss?")
        self.assertIn("[ENTITY]", text)  # custom names get [ENTITY]
        self.assertTrue(len(touched) > 0)

    def test_redact_emails(self):
        text, _ = self.redactor.redact("Email me at test@example.com")
        self.assertIn("[REDACTED EMAIL]", text)

    def test_redact_phones(self):
        text, _ = self.redactor.redact("Call me at 0300-1234567")
        self.assertIn("[REDACTED PHONE]", text)

    def test_redact_cards(self):
        text, _ = self.redactor.redact("Card: 4111 1111 1111 1111")
        self.assertIn("[REDACTED CARD]", text)

    def test_has_redacted(self):
        self.assertTrue(self.redactor.has_redacted("My email is a@b.com"))
        self.assertFalse(self.redactor.has_redacted("Hello world"))

    # -------------------------------------------------------------------
    # Routing Policy (fail-closed)
    # -------------------------------------------------------------------
    def test_private_never_cloud(self):
        cls = Classification(level=Level.PRIVATE)
        # Ollama available
        dec = self.policy.decide(cls, ollama_available=True, cloud_key_present=True)
        self.assertEqual(dec.provider, "local")
        # Ollama NOT available
        dec = self.policy.decide(cls, ollama_available=False, cloud_key_present=True)
        self.assertEqual(dec.provider, "offline")
        self.assertTrue(dec.queue_offline)

    def test_sensitive_never_cloud(self):
        cls = Classification(level=Level.SENSITIVE)
        dec = self.policy.decide(cls, ollama_available=True, cloud_key_present=True)
        self.assertEqual(dec.provider, "local")
        dec = self.policy.decide(cls, ollama_available=False, cloud_key_present=True)
        self.assertEqual(dec.provider, "offline")
        self.assertTrue(dec.queue_offline)

    def test_public_prefers_local(self):
        cls = Classification(level=Level.PUBLIC)
        dec = self.policy.decide(cls, ollama_available=True, cloud_key_present=True, prefer_local=True)
        self.assertEqual(dec.provider, "local")

    def test_public_fallback_cloud(self):
        cls = Classification(level=Level.PUBLIC)
        dec = self.policy.decide(cls, ollama_available=False, cloud_key_present=True, prefer_local=True)
        self.assertEqual(dec.provider, "cloud")

    def test_public_no_local_no_cloud(self):
        cls = Classification(level=Level.PUBLIC)
        dec = self.policy.decide(cls, ollama_available=False, cloud_key_present=False)
        self.assertEqual(dec.provider, "offline")
        self.assertTrue(dec.queue_offline)

    def test_scrub_outbound(self):
        text = "My email is test@example.com and my name is uzair"
        cleaned = self.policy.scrub_outbound(text)
        self.assertIn("[REDACTED EMAIL]", cleaned)
        self.assertIn("[ENTITY]", cleaned)

    def test_offline_message(self):
        msg = self.policy.offline_message("test", "q_123")
        self.assertIn("queued", msg)
        self.assertIn("q_123", msg)


if __name__ == "__main__":
    unittest.main()