from __future__ import annotations

import trading_bot.config as config


def _set_valid_runtime_constants(monkeypatch):
    monkeypatch.setattr(config, "INITIAL_CAPITAL", 10000.0)
    monkeypatch.setattr(config, "MT5_ENABLED", True)
    monkeypatch.setattr(config, "MT5_LOGIN", "1")
    monkeypatch.setattr(config, "MT5_PASSWORD", "x")
    monkeypatch.setattr(config, "MT5_SERVER", "demo")
    # Isolate tests from whatever real MT5_ACCOUNT(S)/PROFILES a developer's
    # local .env may define (this repo's own .env has multi-account config).
    monkeypatch.setattr(config, "MT5_ACCOUNT", "")
    monkeypatch.setattr(config, "MT5_DEFAULT_ACCOUNT", "")
    monkeypatch.setattr(config, "MT5_ACCOUNT_PROFILES", {})
    monkeypatch.setattr(config, "MT5_ACCOUNTS", [])
    monkeypatch.setattr(config, "MAX_DAILY_LOSS_USDT", 0.0)
    monkeypatch.setattr(config, "MAX_DRAWDOWN_PCT", 0.0)
    monkeypatch.setattr(config, "MAX_CONSECUTIVE_LOSSES", 0)
    monkeypatch.setattr(config, "MAX_TRADES_PER_DAY", 0)
    monkeypatch.setattr(config, "SESSION", "Both")
    monkeypatch.setattr(config, "MAX_SPREAD_PIPS", 3.0)
    monkeypatch.setattr(config, "MODELED_SPREAD_PIPS", 0.0)
    monkeypatch.setattr(config, "PIP_SIZE", 0.1)
    monkeypatch.setattr(config, "MT5_RISK_PCT", 1.0)
    monkeypatch.setattr(config, "MT5_SL_PIPS", 70.0)
    monkeypatch.setattr(config, "MT5_TP_PIPS", 70.0)
    monkeypatch.setattr(config, "MT5_ATR_PERIOD", 14)
    monkeypatch.setattr(config, "MT5_SL_ATR_MULT", 1.5)
    monkeypatch.setattr(config, "MT5_TP_ATR_MULT", 2.0)
    monkeypatch.setattr(config, "MT5_TRAIL_ACTIVATE_R", 1.0)
    monkeypatch.setattr(config, "MT5_TRAIL_ATR_PERIOD", 14)
    monkeypatch.setattr(config, "MT5_TRAIL_ATR_MULT", 1.0)
    monkeypatch.setattr(config, "MT5_TRAIL_MIN_STEP_ATR", 0.0)
    monkeypatch.setattr(config, "MT5_BREAK_EVEN_TRIGGER_PIPS", 30.0)
    monkeypatch.setattr(config, "MT5_SLIPPAGE", 1)
    monkeypatch.setattr(config, "MT5_SIGNAL_MODEL", "ema200_retest")
    monkeypatch.setattr(config, "MT5_RETEST_EXPIRY_BARS", 0)
    monkeypatch.setattr(config, "TV_POSITION_POLICY", "single_global")
    monkeypatch.setattr(config, "TV_TRADE_COOLDOWN_MINUTES", 0.0)
    monkeypatch.setattr(config, "TV_WEBHOOK_PORT", 8080)
    monkeypatch.setattr(config, "BINANCE_TESTNET", True)
    monkeypatch.setattr(config, "ALLOW_LIVE_TRADING", False)


def test_parser_helpers():
    assert config._as_bool("true") is True
    assert config._as_bool("no", default=True) is False
    assert config._as_float("1.5") == 1.5
    assert config._as_float("x", default=2.0) == 2.0
    assert config._as_int("7") == 7
    assert config._as_int("x", default=3) == 3
    assert config._as_csv_list("A, B ,,C") == ["A", "B", "C"]
    assert config._as_json_dict('{"a": 1}') == {"a": 1}
    assert config._as_json_dict("[]") == {}


def test_validate_runtime_args_happy_paths(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    config.validate_runtime_args(mode="paper", order_pct=0.1, stop_pips=0.7)
    config.validate_runtime_args(mode="backtest", order_pct=0.1, stop_pips=0.7)
    config.validate_runtime_args(mode="tv-webhook", order_pct=0.1, stop_pips=0.7)


def test_validate_runtime_args_rejects_invalid_order_pct(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    try:
        config.validate_runtime_args(mode="paper", order_pct=0.0, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "order-pct" in str(exc)


def test_validate_runtime_args_rejects_missing_mt5_fields(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "MT5_LOGIN", None)
    try:
        config.validate_runtime_args(mode="tv-webhook", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "MT5_LOGIN" in str(exc)


def test_validate_runtime_args_rejects_shared_terminal_path_across_accounts(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "MT5_ACCOUNT_PROFILES", {
        "1k": {"login": "111", "password": "x", "server": "demo", "terminal_path": "C:/MT5/terminal64.exe"},
        "10k": {"login": "222", "password": "y", "server": "demo", "terminal_path": "C:/MT5/terminal64.exe"},
    })
    monkeypatch.setattr(config, "MT5_ACCOUNTS", ["1k", "10k"])
    try:
        config.validate_runtime_args(mode="tv-webhook", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "terminal_path" in str(exc)


def test_validate_runtime_args_allows_distinct_terminal_paths_per_account(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "MT5_ACCOUNT_PROFILES", {
        "1k": {"login": "111", "password": "x", "server": "demo", "terminal_path": "C:/MT5-1k/terminal64.exe"},
        "10k": {"login": "222", "password": "y", "server": "demo", "terminal_path": "C:/MT5-10k/terminal64.exe"},
    })
    monkeypatch.setattr(config, "MT5_ACCOUNTS", ["1k", "10k"])
    config.validate_runtime_args(mode="tv-webhook", order_pct=0.1, stop_pips=0.7)


def test_resolve_mt5_account_uses_named_profile(monkeypatch):
    monkeypatch.setattr(config, "MT5_ACCOUNT_PROFILES", {
        "demo": {"login": "111", "password": "demo-pass", "server": "demo-server", "terminal_path": None},
        "live": {"login": "222", "password": "live-pass", "server": "live-server", "terminal_path": "/tmp/terminal"},
    })
    monkeypatch.setattr(config, "MT5_DEFAULT_ACCOUNT", "demo")

    resolved = config.resolve_mt5_account("live")

    assert resolved["login"] == "222"
    assert resolved["password"] == "live-pass"
    assert resolved["server"] == "live-server"
    assert resolved["terminal_path"] == "/tmp/terminal"


def test_resolve_mt5_accounts_uses_list_in_order(monkeypatch):
    monkeypatch.setattr(config, "MT5_ACCOUNT_PROFILES", {
        "demo-1": {"login": "111", "password": "demo-1", "server": "demo"},
        "demo-2": {"login": "222", "password": "demo-2", "server": "demo"},
    })
    monkeypatch.setattr(config, "MT5_ACCOUNTS", ["demo-2", "demo-1"])

    resolved = config.resolve_mt5_accounts()

    assert [item["account"] for item in resolved] == ["demo-2", "demo-1"]
    assert resolved[0]["login"] == "222"
    assert resolved[1]["login"] == "111"


def test_validate_runtime_args_rejects_disabled_mt5_for_mt5_modes(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "MT5_ENABLED", False)
    try:
        config.validate_runtime_args(mode="mt5", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "MT5_ENABLED" in str(exc)


def test_validate_runtime_args_rejects_live_without_explicit_allow(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "BINANCE_TESTNET", False)
    monkeypatch.setattr(config, "ALLOW_LIVE_TRADING", False)

    try:
        config.validate_runtime_args(mode="paper", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "ALLOW_LIVE_TRADING" in str(exc)


def test_validate_runtime_args_rejects_policy_and_port(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "TV_POSITION_POLICY", "bad")
    try:
        config.validate_runtime_args(mode="paper", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "TV_POSITION_POLICY" in str(exc)

    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "TV_WEBHOOK_PORT", 70000)
    try:
        config.validate_runtime_args(mode="paper", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "TV_WEBHOOK_PORT" in str(exc)


def test_validate_runtime_args_rejects_negative_trade_cooldown(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "TV_TRADE_COOLDOWN_MINUTES", -1.0)
    try:
        config.validate_runtime_args(mode="paper", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "TV_TRADE_COOLDOWN_MINUTES" in str(exc)


def test_validate_runtime_args_rejects_invalid_signal_model_and_session(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "MT5_SIGNAL_MODEL", "bad")
    try:
        config.validate_runtime_args(mode="paper", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "MT5_SIGNAL_MODEL" in str(exc)

    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "SESSION", "Invalid")
    try:
        config.validate_runtime_args(mode="paper", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "SESSION" in str(exc)


def test_validate_runtime_args_rejects_negative_limits(monkeypatch):
    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "MAX_DAILY_LOSS_USDT", -1.0)
    try:
        config.validate_runtime_args(mode="paper", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "MAX_DAILY_LOSS_USDT" in str(exc)

    _set_valid_runtime_constants(monkeypatch)
    monkeypatch.setattr(config, "MAX_DRAWDOWN_PCT", -1.0)
    try:
        config.validate_runtime_args(mode="paper", order_pct=0.1, stop_pips=0.7)
        assert False, "expected ValueError"
    except ValueError as exc:
        assert "MAX_DRAWDOWN_PCT" in str(exc)
