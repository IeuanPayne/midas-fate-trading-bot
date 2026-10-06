"""Text rewording rules shared by the Telegram signal forwarders."""
from __future__ import annotations

import re

# Matches an optional leading emoji/bullet before the label, e.g. "\U0001F536 Stoploss:"
_STOPLOSS_RE = re.compile(r"^[^\w\n]*\s*Stoploss\s*:\s*(-?\d+(?:\.\d+)?)", re.MULTILINE | re.IGNORECASE)
_TAKEPROFIT_RE = re.compile(r"^[^\w\n]*\s*Takeprofit\s*(\d+)\s*:", re.MULTILINE | re.IGNORECASE)
# Matches the "BUY ZONE 4122 - 4124" / "SELL ZONE 4147 - 4149" line; only the
# second (far) number gets adjusted, the near number is left untouched.
_ZONE_RE = re.compile(r"((?:BUY|SELL)\s+ZONE)\s+(-?\d+(?:\.\d+)?)\s*-\s*(-?\d+(?:\.\d+)?)", re.IGNORECASE)

_SL_ADJUSTMENT = 1
_ZONE_FAR_ADJUSTMENT = 3


def _adjust_numeric_string(original_value: str, delta: float) -> str:
    decimals = len(original_value.split(".", 1)[1]) if "." in original_value else 0
    new_value = float(original_value) + delta
    return f"{new_value:.{decimals}f}" if decimals else str(int(new_value))


def _stoploss_replacement(match: re.Match[str]) -> str:
    formatted = _adjust_numeric_string(match.group(1), _SL_ADJUSTMENT)
    return f"\u274c SL: {formatted}"


def _zone_replacement(match: re.Match[str]) -> str:
    label, near_value, far_value = match.group(1), match.group(2), match.group(3)
    formatted_far = _adjust_numeric_string(far_value, _ZONE_FAR_ADJUSTMENT)
    return f"{label} {near_value} - {formatted_far}"


def apply_signal_formatting(text: str) -> str:
    text = _STOPLOSS_RE.sub(_stoploss_replacement, text)
    text = _TAKEPROFIT_RE.sub(lambda m: f"\U0001F3AF TP {m.group(1)}:", text)
    text = _ZONE_RE.sub(_zone_replacement, text)
    return text
