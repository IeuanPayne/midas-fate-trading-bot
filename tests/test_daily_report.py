from datetime import date

from trading_bot.daily_report import build_daily_report, format_daily_report
from trading_bot.state_store import TradingStateStore


def test_daily_report_groups_fills_skips_and_failures_by_symbol(tmp_path):
    state_file = tmp_path / "state.db"
    store = TradingStateStore(str(state_file))
    store.mark_signal_processed(
        "main|XAUUSD",
        "tv:XAUUSD-5m-2026-08-14T08:25:01Z-short",
        {"action": "sell", "qty": 0.02},
    )
    store.mark_signal_processed(
        "main|EURAUD",
        "tv:EURAUD-5m-2026-08-14T08:25:01Z-long",
        {"action": "skipped", "reason": "spread_too_wide"},
    )
    store.log_error(
        source="tv-webhook-process-signal",
        category="signal_processing",
        message="unable to obtain entry price",
        details={"symbol": "XAUUSD"},
        created_at="2026-08-14T08:15:04+00:00",
    )

    report = build_daily_report(str(state_file), date(2026, 8, 14))

    assert report["symbols"]["XAUUSD"]["filled"] == 1
    assert report["symbols"]["EURAUD"]["skipped"] == {"spread_too_wide": 1}
    assert report["symbols"]["XAUUSD"]["failures"] == {"signal_processing: unable to obtain entry price": 1}
    assert "XAUUSD: filled=1" in format_daily_report(report)