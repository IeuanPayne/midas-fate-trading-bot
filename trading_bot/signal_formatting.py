"""Text rewording rules shared by the Telegram signal forwarders."""
from __future__ import annotations

import re

# Matches an optional leading emoji/bullet before the label, e.g. "\U0001F536 Stoploss:"
_STOPLOSS_RE = re.compile(r"^[^\w\n]*\s*Stoploss\s*:", re.MULTILINE | re.IGNORECASE)
_TAKEPROFIT_RE = re.compile(r"^[^\w\n]*\s*Takeprofit\s*(\d+)\s*:", re.MULTILINE | re.IGNORECASE)


def apply_signal_formatting(text: str) -> str:
    text = _STOPLOSS_RE.sub("\u274c SL:", text)
    text = _TAKEPROFIT_RE.sub(lambda m: f"\U0001F3AF TP {m.group(1)}:", text)
    return text
