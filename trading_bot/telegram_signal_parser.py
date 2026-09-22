"""Parsing rules for the Telegram -> MT4 zone-entry signal bridge.

Recognizes messages shaped like (markdown emphasis markers and emoji are
ignored - only the structural keywords matter)::

    SET UP 12 SEPTEMBER 22 - XAUUSD
    BUY ZONE 4316 - 4318
    SL: 4310
    TP 1: 4323
    TP 2: 4330
    TP 3: 4342

Returns a plain ``dict`` of primitive values (no datetimes/enums) so it can be
serialized straight into the flat key=value signal files consumed by
`scripts/PB_Telegram_Signal_EA.mq4`, or ``None`` if the message doesn't look
like a recognizable zone setup.
"""
from __future__ import annotations

import re

_ZONE_RE = re.compile(
    r"(BUY|SELL)\s*ZONE\s*:?\s*([\d]+(?:\.\d+)?)\s*[-\u2013\u2014]\s*([\d]+(?:\.\d+)?)",
    re.IGNORECASE,
)
_SL_RE = re.compile(r"\bSL\s*:?\s*([\d]+(?:\.\d+)?)", re.IGNORECASE)
_TP_RE = re.compile(r"\bTP\s*(\d+)\s*:?\s*([\d]+(?:\.\d+)?)", re.IGNORECASE)
_SETUP_RE = re.compile(r"SET\s*UP\s+(\d+)", re.IGNORECASE)

DEFAULT_ALLOWED_SYMBOLS = ["XAUUSD"]


def _strip_markdown(text: str) -> str:
    # Only strips emphasis markers; emoji/other punctuation are left alone since
    # the regexes above already tolerate them between keywords and numbers.
    return text.replace("*", "").replace("_", "")


def _find_symbol(text: str, allowed_symbols: list[str]) -> str | None:
    for symbol in allowed_symbols:
        if re.search(rf"\b{re.escape(symbol)}\b", text, re.IGNORECASE):
            return symbol.upper()
    return None


def parse_zone_signal(raw_text: str, allowed_symbols: list[str] | None = None) -> dict | None:
    """Parse one Telegram message into a zone-entry signal dict, or None."""
    text = _strip_markdown(raw_text or "")

    zone_match = _ZONE_RE.search(text)
    sl_match = _SL_RE.search(text)
    if not zone_match or not sl_match:
        return None

    symbol = _find_symbol(text, allowed_symbols or DEFAULT_ALLOWED_SYMBOLS)
    if symbol is None:
        return None

    tp_levels = {int(num): float(value) for num, value in _TP_RE.findall(text)}
    if not tp_levels:
        return None

    zone_a = float(zone_match.group(2))
    zone_b = float(zone_match.group(3))

    signal: dict = {
        "symbol": symbol,
        "direction": zone_match.group(1).upper(),
        "zone_low": min(zone_a, zone_b),
        "zone_high": max(zone_a, zone_b),
        "sl": float(sl_match.group(1)),
    }
    for num in sorted(tp_levels):
        signal[f"tp{num}"] = tp_levels[num]

    setup_match = _SETUP_RE.search(text)
    if setup_match:
        signal["setup"] = setup_match.group(1)

    return signal
