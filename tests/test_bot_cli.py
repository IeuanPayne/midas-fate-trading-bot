import pandas as pd
import pytest

from trading_bot.bot import main


def test_bot_main_calls_backtest_by_default(monkeypatch):
    args = ["trading_bot.bot", "--symbol", "BTCUSDT", "--interval", "15m", "--limit", "10"]
    monkeypatch.setattr("sys.argv", args)
    called = {"backtest": False}

    def fake_run_backtest(**kwargs):
        called["backtest"] = True
        assert kwargs["symbol"] == "BTCUSDT"
        assert kwargs["interval"] == "15m"
        assert kwargs["limit"] == 10

    monkeypatch.setattr("trading_bot.bot.run_backtest", fake_run_backtest)
    main()
    assert called["backtest"]


def test_bot_main_calls_paper_mode(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "paper",
        "--symbol",
        "BTCUSDT",
        "--interval",
        "15m",
        "--limit",
        "10",
    ]
    monkeypatch.setattr("sys.argv", args)
    called = {"paper": False}

    def fake_run_paper_trade(**kwargs):
        called["paper"] = True
        assert kwargs["symbol"] == "BTCUSDT"
        assert kwargs["interval"] == "15m"
        assert kwargs["limit"] == 10

    monkeypatch.setattr("trading_bot.bot.run_paper_trade", fake_run_paper_trade)
    main()
    assert called["paper"]


def test_bot_main_rejects_invalid_order_pct(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "paper",
        "--order-pct",
        "2",
    ]
    monkeypatch.setattr("sys.argv", args)

    with pytest.raises(SystemExit):
        main()


def test_bot_main_calls_mt5_mode(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "mt5",
        "--interval",
        "15m",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_LOGIN", "123456")
    monkeypatch.setattr("trading_bot.bot.MT5_PASSWORD", "pass")
    monkeypatch.setattr("trading_bot.bot.MT5_SERVER", "server")
    monkeypatch.setattr("trading_bot.bot.MT5_SYMBOL", "BTCUSD")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    called = {"connect": 0, "shutdown": 0, "run": 0}

    class FakeConnector:
        def connect(self):
            called["connect"] += 1

        def shutdown(self):
            called["shutdown"] += 1

    monkeypatch.setattr("trading_bot.bot.MT5Connector", lambda **kwargs: FakeConnector())

    def fake_run_mt5_trade(**kwargs):
        called["run"] += 1
        assert kwargs["symbol"] == "BTCUSD"

    monkeypatch.setattr("trading_bot.bot.run_mt5_trade", fake_run_mt5_trade)
    main()

    assert called["connect"] == 1
    assert called["run"] == 1
    assert called["shutdown"] == 1


def test_bot_main_calls_mt5_mode_for_each_account(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "mt5",
        "--interval",
        "15m",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_SYMBOL", "BTCUSD")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)
    monkeypatch.setattr(
        "trading_bot.bot.config.resolve_mt5_accounts",
        lambda account_names=None: [
            {"account": "acc-a", "login": "111", "password": "a", "server": "demo", "terminal_path": None},
            {"account": "acc-b", "login": "222", "password": "b", "server": "demo", "terminal_path": None},
        ],
    )

    called = {"connect": 0, "shutdown": 0, "run": 0, "state_files": []}

    class FakeConnector:
        def __init__(self, login: int):
            self.login = login

        def connect(self):
            called["connect"] += 1

        def shutdown(self):
            called["shutdown"] += 1

    monkeypatch.setattr("trading_bot.bot.MT5Connector", lambda **kwargs: FakeConnector(kwargs["login"]))

    def fake_run_mt5_trade(**kwargs):
        called["run"] += 1
        called["state_files"].append(kwargs["state_file"])

    monkeypatch.setattr("trading_bot.bot.run_mt5_trade", fake_run_mt5_trade)
    main()

    assert called["connect"] == 2
    assert called["run"] == 2
    assert called["shutdown"] == 2
    assert any(state_file.endswith(".acc-a") for state_file in called["state_files"])
    assert any(state_file.endswith(".acc-b") for state_file in called["state_files"])


def test_bot_main_backtest_smoke_runs_real_backtest(monkeypatch):
    args = ["trading_bot.bot", "--mode", "backtest", "--symbol", "BTCUSDT", "--interval", "15m", "--limit", "10"]
    monkeypatch.setattr("sys.argv", args)

    class FakeConnector:
        def fetch_klines(self, symbol: str, interval: str, limit: int):
            data = {
                "open": [1.0, 1.1, 1.2, 1.15, 1.16, 1.18, 1.2, 1.22, 1.25, 1.24],
                "high": [1.01, 1.12, 1.22, 1.16, 1.18, 1.2, 1.21, 1.24, 1.26, 1.25],
                "low": [0.99, 1.05, 1.15, 1.1, 1.14, 1.16, 1.18, 1.2, 1.23, 1.22],
                "close": [1.0, 1.1, 1.18, 1.15, 1.17, 1.19, 1.2, 1.21, 1.25, 1.23],
                "volume": [1.0] * 10,
                "open_time": pd.date_range("2024-01-01", periods=10, freq="1min"),
                "close_time": pd.date_range("2024-01-01", periods=10, freq="1min"),
            }
            return pd.DataFrame(data)

    monkeypatch.setattr("trading_bot.bot.BinanceConnector", lambda *args, **kwargs: FakeConnector())
    main()


def test_bot_main_passes_full_ema_set(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "paper",
        "--ema1-len",
        "9",
        "--ema2-len",
        "14",
        "--ema3-len",
        "22",
        "--ema4-len",
        "35",
        "--ema5-len",
        "56",
    ]
    monkeypatch.setattr("sys.argv", args)

    received = {}

    def fake_run_paper_trade(**kwargs):
        received.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.run_paper_trade", fake_run_paper_trade)
    main()

    assert received["fast"] == 9
    assert received["ema2"] == 14
    assert received["slow"] == 22
    assert received["ema4"] == 35
    assert received["ema5"] == 56


def test_bot_main_passes_modeled_spread_to_paper(monkeypatch):
    args = ["trading_bot.bot", "--mode", "paper", "--modeled-spread-pips", "2.5"]
    monkeypatch.setattr("sys.argv", args)

    received = {}

    def fake_run_paper_trade(**kwargs):
        received.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.run_paper_trade", fake_run_paper_trade)
    main()

    assert received["modeled_spread_pips"] == 2.5


def test_bot_main_tv_webhook_passes_allowed_timeframes(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "tv-webhook",
        "--tv-secret",
        "test-secret",
        "--tv-allowed-timeframes",
        "5m,15m",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_LOGIN", "123456")
    monkeypatch.setattr("trading_bot.bot.MT5_PASSWORD", "pass")
    monkeypatch.setattr("trading_bot.bot.MT5_SERVER", "server")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    captured: dict[str, object] = {}

    def fake_start_server(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.start_tradingview_webhook_server", fake_start_server)
    main()

    assert captured["allowed_timeframes"] == ["5m", "15m"]
    settings = captured["settings"]
    assert getattr(settings, "auto_magic") is True
    assert getattr(settings, "base_magic") == 20260629


def test_bot_main_tv_webhook_passes_allow_multiple_positions(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "tv-webhook",
        "--tv-secret",
        "test-secret",
        "--allow-multiple-positions",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_LOGIN", "123456")
    monkeypatch.setattr("trading_bot.bot.MT5_PASSWORD", "pass")
    monkeypatch.setattr("trading_bot.bot.MT5_SERVER", "server")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    captured: dict[str, object] = {}

    def fake_start_server(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.start_tradingview_webhook_server", fake_start_server)
    main()

    settings = captured["settings"]
    assert getattr(settings, "allow_multiple_positions") is True


def test_bot_main_tv_webhook_passes_lot_per_500_balance(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "tv-webhook",
        "--tv-secret",
        "test-secret",
        "--lot-per-500-balance",
        "0.01",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_LOGIN", "123456")
    monkeypatch.setattr("trading_bot.bot.MT5_PASSWORD", "pass")
    monkeypatch.setattr("trading_bot.bot.MT5_SERVER", "server")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    captured: dict[str, object] = {}

    def fake_start_server(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.start_tradingview_webhook_server", fake_start_server)
    main()

    settings = captured["settings"]
    assert getattr(settings, "lot_per_500_balance") == 0.01


def test_bot_main_tv_webhook_passes_fixed_lot(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "tv-webhook",
        "--tv-secret",
        "test-secret",
        "--fixed-lot",
        "0.02",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_LOGIN", "123456")
    monkeypatch.setattr("trading_bot.bot.MT5_PASSWORD", "pass")
    monkeypatch.setattr("trading_bot.bot.MT5_SERVER", "server")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    captured: dict[str, object] = {}

    def fake_start_server(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.start_tradingview_webhook_server", fake_start_server)
    main()

    settings = captured["settings"]
    assert getattr(settings, "fixed_lot") == 0.02


def test_bot_main_tv_webhook_passes_async_options(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "tv-webhook",
        "--tv-secret",
        "test-secret",
        "--tv-async-ack",
        "--tv-async-workers",
        "3",
        "--tv-async-queue-size",
        "250",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_LOGIN", "123456")
    monkeypatch.setattr("trading_bot.bot.MT5_PASSWORD", "pass")
    monkeypatch.setattr("trading_bot.bot.MT5_SERVER", "server")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    captured: dict[str, object] = {}

    def fake_start_server(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.start_tradingview_webhook_server", fake_start_server)
    main()

    settings = captured["settings"]
    assert getattr(settings, "async_ack") is True
    assert getattr(settings, "async_workers") == 3
    assert getattr(settings, "async_queue_size") == 250


def test_bot_main_mt5_passes_signal_model_flags(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "mt5",
        "--signal-model",
        "ema200_retest",
        "--retest-expiry-bars",
        "3",
        "--entry-on-touch",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_LOGIN", "123456")
    monkeypatch.setattr("trading_bot.bot.MT5_PASSWORD", "pass")
    monkeypatch.setattr("trading_bot.bot.MT5_SERVER", "server")
    monkeypatch.setattr("trading_bot.bot.MT5_SYMBOL", "BTCUSD")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    called = {}

    class FakeConnector:
        def connect(self):
            return None

        def shutdown(self):
            return None

    monkeypatch.setattr("trading_bot.bot.MT5Connector", lambda **kwargs: FakeConnector())

    def fake_run_mt5_trade(**kwargs):
        called.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.run_mt5_trade", fake_run_mt5_trade)
    main()

    assert called["signal_model"] == "ema200_retest"
    assert called["retest_expiry_bars"] == 3
    assert called["entry_on_touch"] is True


def test_bot_main_mt5_passes_fixed_lot(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "mt5",
        "--fixed-lot",
        "0.02",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_LOGIN", "123456")
    monkeypatch.setattr("trading_bot.bot.MT5_PASSWORD", "pass")
    monkeypatch.setattr("trading_bot.bot.MT5_SERVER", "server")
    monkeypatch.setattr("trading_bot.bot.MT5_SYMBOL", "BTCUSD")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    called = {}

    class FakeConnector:
        def connect(self):
            return None

        def shutdown(self):
            return None

    monkeypatch.setattr("trading_bot.bot.MT5Connector", lambda **kwargs: FakeConnector())

    def fake_run_mt5_trade(**kwargs):
        called.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.run_mt5_trade", fake_run_mt5_trade)
    main()

    assert called["fixed_lot"] == 0.02


def test_bot_main_tv_webhook_passes_position_policy(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "tv-webhook",
        "--tv-secret",
        "test-secret",
        "--tv-position-policy",
        "single_timeframe",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_LOGIN", "123456")
    monkeypatch.setattr("trading_bot.bot.MT5_PASSWORD", "pass")
    monkeypatch.setattr("trading_bot.bot.MT5_SERVER", "server")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    captured: dict[str, object] = {}

    def fake_start_server(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.start_tradingview_webhook_server", fake_start_server)
    main()

    settings = captured["settings"]
    assert getattr(settings, "position_policy") == "single_timeframe"


def test_bot_main_tv_webhook_passes_symbol_overrides(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "tv-webhook",
        "--tv-secret",
        "test-secret",
        "--tv-symbol-overrides",
        '{"XAUUSD":{"pip_size":0.1},"EURAUD":{"pip_size":0.0001,"sl_pips":25}}',
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.MT5_LOGIN", "123456")
    monkeypatch.setattr("trading_bot.bot.MT5_PASSWORD", "pass")
    monkeypatch.setattr("trading_bot.bot.MT5_SERVER", "server")
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    captured: dict[str, object] = {}

    def fake_start_server(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.start_tradingview_webhook_server", fake_start_server)
    main()

    settings = captured["settings"]
    overrides = getattr(settings, "symbol_overrides")
    assert "XAUUSD" in overrides
    assert "EURAUD" in overrides
    assert overrides["EURAUD"]["sl_pips"] == 25


def test_bot_main_tv_webhook_passes_multi_account_connector_specs(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "tv-webhook",
        "--tv-secret",
        "test-secret",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)
    monkeypatch.setattr(
        "trading_bot.bot.config.resolve_mt5_accounts",
        lambda account_names=None: [
            {"account": "demo-1", "login": "111", "password": "a", "server": "demo", "terminal_path": None},
            {"account": "demo-2", "login": "222", "password": "b", "server": "demo", "terminal_path": None},
        ],
    )

    captured: dict[str, object] = {}

    def fake_start_server(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.start_tradingview_webhook_server", fake_start_server)
    main()

    specs = captured.get("connector_specs")
    assert isinstance(specs, list)
    assert len(specs) == 2
    assert {spec["account_key"] for spec in specs} == {"demo-1", "demo-2"}


def test_bot_main_tv_webhook_routes_only_to_master_when_copy_enabled(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "tv-webhook",
        "--tv-secret",
        "test-secret",
        "--mt5-copy-enabled",
        "--mt5-copy-master-account",
        "master",
    ]
    monkeypatch.setattr("sys.argv", args)

    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)
    monkeypatch.setattr(
        "trading_bot.bot.config.resolve_mt5_copy_profiles",
        lambda master_account_name=None: (
            {"account": "master", "login": "111", "password": "m", "server": "demo", "terminal_path": None, "role": "master"},
            [
                {"account": "follower-a", "login": "222", "password": "a", "server": "demo", "terminal_path": None, "role": "follower", "source_account": "master"},
                {"account": "follower-b", "login": "333", "password": "b", "server": "demo", "terminal_path": None, "role": "follower", "source_account": "master"},
            ],
        ),
    )

    captured: dict[str, object] = {}

    def fake_start_server(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.start_tradingview_webhook_server", fake_start_server)
    main()

    specs = captured.get("connector_specs")
    assert isinstance(specs, list)
    assert len(specs) == 1
    assert specs[0]["account_key"] == "master"


def test_bot_main_calls_mt5_copy_mode(monkeypatch):
    args = [
        "trading_bot.bot",
        "--mode",
        "mt5-copy",
        "--mt5-copy-enabled",
        "--mt5-copy-master-account",
        "master",
        "--mt5-copy-poll-seconds",
        "2.5",
    ]
    monkeypatch.setattr("sys.argv", args)
    monkeypatch.setattr("trading_bot.bot.validate_runtime_args", lambda mode, order_pct, stop_pips: None)

    captured: dict[str, object] = {}

    def fake_run_mt5_copy_service(**kwargs):
        captured.update(kwargs)

    monkeypatch.setattr("trading_bot.bot.run_mt5_copy_service", fake_run_mt5_copy_service)
    main()

    assert captured["master_account_name"] == "master"
    assert captured["poll_seconds"] == 2.5
    assert captured["sync_sltp"] is True
    assert captured["sync_close"] is True
