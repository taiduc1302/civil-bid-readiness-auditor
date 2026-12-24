"""Reversible spreadsheet guard for text cells in exported review evidence."""
from __future__ import annotations

import re
from typing import Any

_FORMULA_LIKE = re.compile(r"'*\s*[=+\-@]")


def guard_csv_text(value: Any) -> str:
    """Prefix formula-like text with an apostrophe so that a spreadsheet shows it as text.

    Text that already starts with apostrophes before a formula sign gets one more.
    That keeps the original distinguishable and makes ``unguard_csv_text`` exact.
    """
    text = str(value)
    return "'" + text if _FORMULA_LIKE.match(text) else text


def unguard_csv_text(value: Any) -> str:
    """Return the text that ``guard_csv_text`` was given."""
    text = str(value)
    return text[1:] if text.startswith("'") and _FORMULA_LIKE.match(text) else text
