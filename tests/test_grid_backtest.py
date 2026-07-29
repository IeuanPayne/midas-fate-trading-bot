from __future__ import annotations

import csv

import pandas as pd

from trading_bot.grid_backtest import print_grid_summary, run_grid_backtest


def _sample_klines(rows: int = 3) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "open": [1.0] * rows,
            "high": [1.1] * rows,
            "low": [0.9] * rows,
            "close": [1.0] * rows,
            "volume": [10.0] * rows,
            "open_time": pd.date_range("2026-01-01", periods=rows, freq="1min"),
            "close_time": pd.date_range("2026-01-01", periods=rows, freq="1min"),
        }
    )


class _FakeConnector:
    def __init__(self, df: pd.DataFrame):
        self.df = df

    def fetch_klines(self, symbol: str, timeframe: str, limit: int) -> pd.DataFrame:
        assert symbol == "EURAUD"
        assert timeframe in {"5m", "15m"}
        assert limit == 100
        return self.df.copy()


def test_run_grid_backtest_writes_rows(monkeypatch, tmp_path):
    output_file = tmp_path / "grid.csv"

    monkeypatch.setattr("trading_bot.grid_backtest.BinanceConnector", lambda: _FakeConnector(_sample_klines()))

    def fake_backtest(*args, **kwargs):
        assert kwargs["ema_fast"] in {8, 9}
        assert kwargs["ema_slow"] == 21
        return {
            "num_trades": 7,
            "pnl": 42.5,
            "final_equity": 10_042.5,
            "metrics": {
                "win_rate": 0.57,
                "avg_return": 0.01,
                "max_drawdown": -0.12,
            },
        }

    monkeypatch.setattr("trading_bot.grid_backtest.ema_channel_backtest", fake_backtest)

    results = run_grid_backtest(
        symbol="EURAUD",
        ema_pairs=[(8, 21), (9, 21)],
        timeframes=["5m", "15m"],
        limit=100,
        output_file=str(output_file),
    )

    assert len(results) == 4
    assert output_file.exists()

    with open(output_file, newline="") as f:
        rows = list(csv.DictReader(f))

    assert len(rows) == 4
    assert rows[0]["symbol"] == "EURAUD"
    assert rows[0]["ema_fast"] in {"8", "9"}


def test_run_grid_backtest_handles_empty_and_exception_paths(monkeypatch, tmp_path):
    output_file = tmp_path / "grid-empty.csv"

    class _PathConnector:
        def fetch_klines(self, symbol: str, timeframe: str, limit: int) -> pd.DataFrame:
            if timeframe == "5m":
                return pd.DataFrame()
            return _sample_klines()

    monkeypatch.setattr("trading_bot.grid_backtest.BinanceConnector", lambda: _PathConnector())

    def fake_backtest(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("trading_bot.grid_backtest.ema_channel_backtest", fake_backtest)

    results = run_grid_backtest(
        symbol="EURAUD",
        ema_pairs=[(8, 21)],
        timeframes=["5m", "15m"],
        limit=100,
        output_file=str(output_file),
    )

    assert results == []
    assert output_file.exists() is False


def test_print_grid_summary_handles_empty_and_none_values(monkeypatch):
    calls = {"info": [], "warning": []}

    monkeypatch.setattr("trading_bot.grid_backtest.logger.info", lambda msg, *args: calls["info"].append(msg.format(*args)))
    monkeypatch.setattr("trading_bot.grid_backtest.logger.warning", lambda msg, *args: calls["warning"].append(msg.format(*args)))

    print_grid_summary([])
    assert any("No results to summarize" in msg for msg in calls["warning"])

    print_grid_summary(
        [
            {"win_rate": None, "total_pnl": None, "avg_return": 0, "ema_fast": 8, "ema_slow": 21, "timeframe": "5m", "num_trades": 0}
        ]
    )
    assert any("No valid results" in msg for msg in calls["warning"])


def test_print_grid_summary_logs_best_stats(monkeypatch):
    info_logs = []
    monkeypatch.setattr("trading_bot.grid_backtest.logger.info", lambda msg, *args: info_logs.append(msg.format(*args)))

    results = [
        {"ema_fast": 8, "ema_slow": 21, "timeframe": "5m", "num_trades": 10, "win_rate": 0.5, "total_pnl": 10.0, "avg_return": 0.01},
        {"ema_fast": 9, "ema_slow": 21, "timeframe": "15m", "num_trades": 12, "win_rate": 0.7, "total_pnl": 20.0, "avg_return": 0.02},
    ]

    print_grid_summary(results)

    assert any("GRID BACKTEST SUMMARY" in msg for msg in info_logs)
    assert any("Best Win Rate" in msg for msg in info_logs)
    assert any("Best PnL" in msg for msg in info_logs)
