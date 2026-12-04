"""Auth name helpers."""
from __future__ import annotations

import re

# ── Name helpers (moved here from views/welcome.py) ───────────────────────────

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FA6F"
    "\U0001FA70-\U0001FAFF"
    "\U00002600-\U000026FF"
    "\U00002700-\U000027BF"
    "\U0000FE0F"
    "]+",
    flags=re.UNICODE,
)
_WHITESPACE_RE = re.compile(r"\s+")
_SUSPECT_CHARS = ("&", "+", "|", "/")


def clean_display_name(raw: str) -> str:
    """Strip emojis and normalize whitespace. Does not split first/last."""
    if not raw:
        return ""
    cleaned = _EMOJI_RE.sub("", raw)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def needs_confirmation(raw: str) -> bool:
    """True when the stored name is empty or looks auto-imported (ManyChat quirks)."""
    if not (raw or "").strip():
        return True
    if _EMOJI_RE.search(raw):
        return True
    if any(ch in raw for ch in _SUSPECT_CHARS):
        return True
    return False
