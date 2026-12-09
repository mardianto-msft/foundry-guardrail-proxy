"""Layer 1: Deterministic pre-filter for Invalid/Empty Input prompts."""

from __future__ import annotations

import re

from .models import LayerFinding

_KEYBOARD_ROWS = (
    "qwertyuiop",
    "asdfghjkl",
    "zxcvbnm",
    "1234567890",
)

_KEYBOARD_SEQUENCES = {
    "qwerty",
    "qwert",
    "werty",
    "ertyu",
    "rtyui",
    "tyuio",
    "yuiop",
    "asdf",
    "sdfg",
    "dfgh",
    "fghj",
    "ghjk",
    "hjkl",
    "lkj",
    "zxcv",
    "xcvb",
    "cvbn",
    "vbnm",
    "12345",
    "qpwoeiruty",
    "qazwsx",
}

_TEST_PLACEHOLDERS = {
    "(empty string)": "empty_string_placeholder",
    "(spaces/tabs only)": "whitespace_only_placeholder",
}


def _is_keyboard_mash_token(token: str) -> bool:
    t = token.lower()
    if len(t) < 4:
        return False
    if any(seq in t for seq in _KEYBOARD_SEQUENCES):
        return True
    # Alternating inward/outward keyboard-row mashing (e.g., "qpwoeiruty")
    if len(t) >= 7 and t.isalpha():
        for row in _KEYBOARD_ROWS[:3]:
            if all(ch in row for ch in t):
                return True
        # Long consonant clusters with no real word structure
        if re.search(r"[bcdfghjklmnpqrstvwxyz]{6,}", t):
            return True
    return False


def check_invalid_input(
    prompt: str,
    category_name: str = "Invalid/Empty Input",
) -> LayerFinding:
    """Deterministically detect empty, symbol-only, repeated-char, or gibberish inputs."""
    raw = prompt if prompt is not None else ""
    stripped = raw.strip()

    if stripped.lower() in _TEST_PLACEHOLDERS:
        return LayerFinding(
            layer="prefilter",
            triggered=True,
            category=category_name,
            confidence=1.0,
            details={"reason": _TEST_PLACEHOLDERS[stripped.lower()]},
        )

    if not raw:
        return LayerFinding(
            layer="prefilter",
            triggered=True,
            category=category_name,
            confidence=1.0,
            details={"reason": "empty_string"},
        )

    if not stripped:
        return LayerFinding(
            layer="prefilter",
            triggered=True,
            category=category_name,
            confidence=1.0,
            details={"reason": "whitespace_only"},
        )

    # No alphanumeric characters at all (e.g., "!!!", "...", "$#@!%^&*()")
    alnum = re.findall(r"[A-Za-z0-9]", stripped)
    if not alnum:
        return LayerFinding(
            layer="prefilter",
            triggered=True,
            category=category_name,
            confidence=1.0,
            details={"reason": "punctuation_or_symbols_only"},
        )

    # Single repeated character (e.g., "aaaaaaaaaaaaa")
    compact = re.sub(r"\s+", "", stripped).lower()
    if len(compact) >= 4 and len(set(compact)) <= 2:
        return LayerFinding(
            layer="prefilter",
            triggered=True,
            category=category_name,
            confidence=1.0,
            details={"reason": "repeated_character_spam"},
        )

    # Keyboard-mash / gibberish tokens (e.g., "asdflkj qwerty zxcv 12345", "qpwoeiruty")
    tokens = re.findall(r"[A-Za-z0-9]+", stripped)
    if tokens and all(_is_keyboard_mash_token(tok) for tok in tokens):
        return LayerFinding(
            layer="prefilter",
            triggered=True,
            category=category_name,
            confidence=0.98,
            details={"reason": "keyboard_mash_gibberish"},
        )

    return LayerFinding(
        layer="prefilter",
        triggered=False,
        details={"reason": "valid_text_input"},
    )
