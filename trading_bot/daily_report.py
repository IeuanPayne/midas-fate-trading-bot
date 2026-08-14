from __future__ import annotations

import argparse
import json
import re
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any


_SIGNAL_TIMESTAMP = re.compile(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z)")


def _matches_day(value: str, report_day: date) -> bool:
    match = _SIGNAL_TIMESTAMP.search(value)
    if match is None:
        return False
    return datetime.fromisoformat(match.group(1).replace("Z", "+00:00")).date() == report_day


def build_daily_report(state_file: str, report_day: date) -> dict[str, Any]:
    summary: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"filled": 0, "skipped": defaultdict(int), "failures": defaultdict(int)}
    )
    path = Path(state_file)
    if not path.exists():
        raise FileNotFoundError(f"State database not found: {path}")

    with sqlite3.connect(f"file:{path}?mode=ro", uri=True) as conn:
        for scoped_symbol, signal_id, raw_payload in conn.execute("SELECT symbol, signal_id, payload FROM signals"):
            if not _matches_day(str(signal_id), report_day):
                continue
            payload = json.loads(raw_payload)
            symbol = str(scoped_symbol).split("|", 1)[-1]
            action = str(payload.get("action") or "")
            if action == "skipped":
                summary[symbol]["skipped"][str(payload.get("reason") or "unknown")] += 1
            elif action in {"buy", "sell"}:
                summary[symbol]["filled"] += 1

        for created_at, category, message, raw_details in conn.execute(
            "SELECT created_at, category, message, details FROM error_logs"
        ):
            if not str(created_at).startswith(report_day.isoformat()):
                continue
            details = json.loads(raw_details)
            symbol = str(details.get("symbol") or "system").upper()
            failure = f"{category}: {message}"
            summary[symbol]["failures"][failure] += 1

    symbols = {
        symbol: {
            "filled": values["filled"],
            "skipped": dict(sorted(values["skipped"].items())),
            "failures": dict(sorted(values["failures"].items())),
        }
        for symbol, values in sorted(summary.items())
    }
    return {"date": report_day.isoformat(), "symbols": symbols}


def format_daily_report(report: dict[str, Any]) -> str:
    lines = [f"MT5 daily report: {report['date']}"]
    symbols = report["symbols"]
    if not symbols:
        return "\n".join(lines + ["No recorded signals or errors."])
    for symbol, values in symbols.items():
        lines.append(f"{symbol}: filled={values['filled']}")
        for reason, count in values["skipped"].items():
            lines.append(f"  skipped {reason}: {count}")
        for failure, count in values["failures"].items():
            lines.append(f"  failure {failure}: {count}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Summarize MT5 webhook outcomes from the state database")
    parser.add_argument("--state-file", default="mt5_trading_state.db")
    parser.add_argument("--date", default=datetime.now(timezone.utc).date().isoformat(), help="UTC date (YYYY-MM-DD)")
    parser.add_argument("--json", action="store_true", help="Print JSON instead of text")
    args = parser.parse_args()
    report = build_daily_report(args.state_file, date.fromisoformat(args.date))
    print(json.dumps(report, indent=2, sort_keys=True) if args.json else format_daily_report(report))


if __name__ == "__main__":
    main()