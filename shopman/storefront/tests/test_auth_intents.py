"""Unit tests for storefront/intents/auth.py."""
from __future__ import annotations

from shopman.storefront.intents.auth import (
    clean_display_name,
    needs_confirmation,
)

# ── clean_display_name ────────────────────────────────────────────────────────


class TestCleanDisplayName:
    def test_empty(self):
        assert clean_display_name("") == ""

    def test_clean_passthrough(self):
        assert clean_display_name("João Silva") == "João Silva"

    def test_emoji_stripped(self):
        assert clean_display_name("Joana 🥐") == "Joana"

    def test_whitespace_collapsed(self):
        assert clean_display_name("Joao   Oliveira") == "Joao Oliveira"


# ── needs_confirmation ────────────────────────────────────────────────────────


class TestNeedsConfirmation:
    def test_empty_needs(self):
        assert needs_confirmation("") is True

    def test_clean_ok(self):
        assert needs_confirmation("Joana") is False

    def test_emoji_needs(self):
        assert needs_confirmation("Joana 🥐") is True

    def test_suspect_char_needs(self):
        assert needs_confirmation("João & Maria") is True
