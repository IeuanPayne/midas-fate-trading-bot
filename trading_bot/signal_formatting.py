"""Text rewording rules shared by the Telegram signal forwarders."""
from __future__ import annotations

import re

# Matches an optional leading emoji/bullet before the label, e.g. "\U0001F536 Stoploss:"
_STOPLOSS_RE = re.compile(r"^[^\w\n]*\s*Stoploss\s*:\s*(-?\d+(?:\.\d+)?)", re.MULTILINE | re.IGNORECASE)
_TAKEPROFIT_RE = re.compile(r"^[^\w\n]*\s*Takeprofit\s*(\d+)\s*:", re.MULTILINE | re.IGNORECASE)


def _stoploss_replacement(match: re.Match[str]) -> str:
    original_value = match.group(1)
    decimals = len(original_value.split(".", 1)[1]) if "." in original_value else 0
    new_value = float(original_value) - 1
    formatted = f"{new_value:.{decimals}f}" if decimals else str(int(new_value))
    return f"\u274c SL: {formatted}"


def apply_signal_formatting(text: str) -> str:
    text = _STOPLOSS_RE.sub(_stoploss_replacement, text)
    text = _TAKEPROFIT_RE.sub(lambda m: f"\U0001F3AF TP {m.group(1)}:", text)
    return text
