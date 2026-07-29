from __future__ import annotations

import csv
import json

from trading_bot.metrics_persistence import (
    HTMLReportGenerator,
    MetricsSnapshot,
    TradeHistoryExporter,
    _build_html_report,
)


def test_trade_exporters_write_csv_and_json(tmp_path):
    trades = [
        {
            "entry_time": "2026-01-01T00:00:00Z",
            "exit_time": "2026-01-01T01:00:00Z",
            "entry_price": 1.1,
            "exit_price": 1.2,
            "pnl": 10.5,
            "pnl_pct": 0.95,
        }
    ]

    csv_path = tmp_path / "trades.csv"
    json_path = tmp_path / "trades.json"

    TradeHistoryExporter.export_trades_csv(trades, str(csv_path))
    TradeHistoryExporter.export_trades_json(trades, str(json_path))

    assert csv_path.exists()
    assert json_path.exists()

    with open(csv_path, newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 1
    assert rows[0]["entry_time"] == "2026-01-01T00:00:00Z"

    with open(json_path) as f:
        data = json.load(f)
    assert data[0]["pnl"] == 10.5


def test_trade_exporters_handle_empty_input(monkeypatch, tmp_path):
    warnings = []
    monkeypatch.setattr("trading_bot.metrics_persistence.logger.warning", lambda msg, *args: warnings.append(msg.format(*args)))

    TradeHistoryExporter.export_trades_csv([], str(tmp_path / "none.csv"))
    TradeHistoryExporter.export_trades_json([], str(tmp_path / "none.json"))

    assert any("No trades to export to CSV" in msg for msg in warnings)
    assert any("No trades to export to JSON" in msg for msg in warnings)


def test_metrics_snapshot_to_dict_and_csv_row():
    snapshot = MetricsSnapshot("EURAUD", "5m", 8, 13, 21, 34, 55)
    snapshot.record_metrics({"win_rate": 0.6, "total_pnl": 42.0})

    data = snapshot.to_dict()
    row = snapshot.to_csv_row()

    assert data["symbol"] == "EURAUD"
    assert data["timeframe"] == "5m"
    assert data["win_rate"] == 0.6
    assert row["total_pnl"] == 42.0
    assert "timestamp" in data


def test_html_report_generator_writes_file_with_trades(tmp_path):
    output_file = tmp_path / "report.html"
    metrics = {"num_trades": 1, "win_rate": 1.0, "total_pnl": 12.34, "avg_return": 0.01, "max_drawdown": -0.02}
    trades = [
        {
            "entry_time": "2026-01-01T00:00:00Z",
            "exit_time": "2026-01-01T01:00:00Z",
            "entry_price": 1.11,
            "exit_price": 1.22,
            "pnl": 12.34,
            "pnl_pct": 1.1,
        }
    ]

    path = HTMLReportGenerator.generate_report(
        symbol="EURAUD",
        ema_fast=8,
        ema_mid=13,
        ema_slow=21,
        ema_slower=34,
        ema_slowest=55,
        timeframe="5m",
        metrics=metrics,
        trades=trades,
        output_file=str(output_file),
    )

    assert path == str(output_file)
    html = output_file.read_text()
    assert "Backtest Report" in html
    assert "Trade Details" in html
    assert "$12.3400" in html


def test_build_html_report_handles_no_trades_and_negative_pnl():
    html = _build_html_report(
        symbol="EURAUD",
        ema_fast=8,
        ema_mid=13,
        ema_slow=21,
        ema_slower=34,
        ema_slowest=55,
        timeframe="5m",
        metrics={"num_trades": 0, "win_rate": 0.0, "total_pnl": -1.0, "avg_return": 0.0, "max_drawdown": -0.1},
        trades=[],
    )

    assert "No trades executed" in html
    assert "color: red" in html
