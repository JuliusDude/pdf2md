"""Unicode / text normalisation helpers.

Everything that touches raw PDF text goes through :func:`clean` so that the
Markdown output never contains ligature glyphs, exotic spaces, control
characters, mis-decoded Windows-1252 bytes or Wingdings private-use bullets.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter

# Typographic ligatures -> plain letters ("ﬁ" -> "fi").
_LIGATURES = {
    "ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi",
    "ﬄ": "ffl", "ﬅ": "st", "ﬆ": "st",
}

# Private-use code points emitted by Symbol / Wingdings fonts (Word bullets).
_SYMBOL_PUA = {
    "": "•", "": "▪", "": "❖", "": "➢",
    "": "✓", "": "■",
}

# Every Unicode space variant becomes a normal space.
_SPACES = (
    "           "
    "    　  "
)

# Invisible characters that only cause trouble. ZWJ / ZWNJ (U+200C/U+200D)
# are intentionally KEPT: they change rendering in Indic and Arabic scripts.
_ZERO_WIDTH = "​⁠﻿"


def _build_table() -> dict[int, str | None]:
    table: dict[int, str | None] = {}
    for src, dst in {**_LIGATURES, **_SYMBOL_PUA}.items():
        table[ord(src)] = dst
    for ch in _SPACES:
        table[ord(ch)] = " "
    for ch in _ZERO_WIDTH:
        table[ord(ch)] = None
    for i in range(0x20):                       # C0 controls
        table[i] = " " if i in (0x09, 0x0A, 0x0D) else None
    table[0x7F] = None
    for i in range(0x80, 0xA0):                 # C1 range = mis-decoded cp1252
        try:
            table[i] = bytes([i]).decode("cp1252")
        except UnicodeDecodeError:
            table[i] = None
    return table


_TABLE = _build_table()
_MULTISPACE = re.compile(r" {2,}")


def clean(text: str) -> str:
    """Normalise one chunk of extracted PDF text (keeps soft hyphens)."""
    return unicodedata.normalize("NFC", text.translate(_TABLE))


def collapse_spaces(text: str) -> str:
    return _MULTISPACE.sub(" ", text)


def is_bad_char(ch: str) -> bool:
    """Replacement char or private-use glyph = text the PDF could not map."""
    o = ord(ch)
    return ch == "�" or 0xE000 <= o <= 0xF8FF or 0xF0000 <= o <= 0x10FFFD


def garbled_ratio(text: str) -> float:
    visible = bad = 0
    for ch in text:
        if not ch.isspace():
            visible += 1
            if is_bad_char(ch):
                bad += 1
    return bad / visible if visible else 0.0


def is_cjk(ch: str) -> bool:
    """Scripts written without spaces between words."""
    if not ch:
        return False
    o = ord(ch)
    return (
        0x3040 <= o <= 0x30FF      # Hiragana / Katakana
        or 0x3400 <= o <= 0x4DBF   # CJK ext A
        or 0x4E00 <= o <= 0x9FFF   # CJK unified
        or 0xF900 <= o <= 0xFAFF   # CJK compatibility
        or 0x20000 <= o <= 0x2FFFF
    )


def alnum_counter(text: str) -> Counter:
    """Multiset of letters/digits, used for the fidelity self-check."""
    return Counter(c for c in unicodedata.normalize("NFC", text).casefold() if c.isalnum())
