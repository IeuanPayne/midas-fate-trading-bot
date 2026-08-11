import argparse
import json

from loguru import logger

from . import config
from .backtest import ema_channel_backtest
from .binance_connector import BinanceConnector
from .config import (
    EMA1_LEN,
    EMA2_LEN,
    EMA3_LEN,
    EMA4_LEN,
    EMA5_LEN,
    INITIAL_CAPITAL,
    LONDON_END,
    LONDON_START,
    MAX_PCT_PER_TRADE,
    MAX_SPREAD_PIPS,
    MODELED_SPREAD_PIPS,
    MT5_ACCOUNT,
    MT5_ALLOW_MULTIPLE_POSITIONS,
    MT5_ATR_PERIOD,
    MT5_AUTO_MAGIC,
    MT5_BASE_MAGIC,
    MT5_BREAK_EVEN_ENABLED,
    MT5_BREAK_EVEN_OFFSET_PIPS,
    MT5_BREAK_EVEN_TRIGGER_PIPS,
    MT5_COPY_ENABLED,
    MT5_COPY_MASTER_ACCOUNT,
    MT5_COPY_MAX_SLIPPAGE,
    MT5_COPY_POLL_SECONDS,
    MT5_COPY_SYNC_CLOSE,
    MT5_COPY_SYNC_PARTIAL,
    MT5_COPY_SYNC_SLTP,
    MT5_DEFAULT_ACCOUNT,
    MT5_DYNAMIC_SLTP,
    MT5_ENTRY_ON_TOUCH,
    MT5_FIXED_LOT,
    MT5_LOGIN,
    MT5_LOT_PER_500_BALANCE,
    MT5_PASSWORD,
    MT5_RETEST_EXPIRY_BARS,
    MT5_RISK_PCT,
    MT5_SERVER,
    MT5_SIGNAL_DEBUG,
    MT5_SIGNAL_MODEL,
    MT5_SL_ATR_MULT,
    MT5_SL_PIPS,
    MT5_SLIPPAGE,
    MT5_STAGED_BE_OFFSET_PIPS,
    MT5_STAGED_BE_TRIGGER_PIPS,
    MT5_STAGED_EXIT_ENABLED,
    MT5_STAGED_TP4_OPEN,
    MT5_STAGED_TRAIL_PIPS,
    MT5_STATE_FILE,
    MT5_SYMBOL,
    MT5_TERMINAL_PATH,
    MT5_TP_ATR_MULT,
    MT5_TP_PIPS,
    MT5_TRAIL_ACTIVATE_R,
    MT5_TRAIL_ATR_MULT,
    MT5_TRAIL_ATR_PERIOD,
    MT5_TRAIL_MIN_STEP_ATR,
    MT5_TRAILING_STOP_ENABLED,
    MT5_USE_RISK_PCT,
    NEWYORK_END,
    NEWYORK_START,
    PIP_SIZE,
    SESSION,
    SESSION_TZ_OFFSET,
    TV_ALLOWED_SOURCE_IPS,
    TV_ALLOWED_SYMBOLS,
    TV_ALLOWED_TIMEFRAMES,
    TV_POSITION_POLICY,
    TV_SYMBOL_OVERRIDES,
    TV_WEBHOOK_ASYNC_ACK,
    TV_WEBHOOK_ASYNC_QUEUE_SIZE,
    TV_WEBHOOK_ASYNC_WORKERS,
    TV_WEBHOOK_HOST,
    TV_WEBHOOK_PATH,
    TV_WEBHOOK_PORT,
    TV_WEBHOOK_SECRET,
    build_runtime_config_snapshot,
    validate_runtime_args,
    write_runtime_config_snapshot,
)
from .execution import run_paper_trade
from .grid_backtest import print_grid_summary, run_grid_backtest
from .metrics_persistence import HTMLReportGenerator
from .mt5_connector import MT5Connector
from .mt5_copier import run_mt5_copy_service
from .mt5_execution import run_mt5_trade
from .state_store import TradingStateStore
from .tradingview_webhook import WebhookTradeSettings, start_tradingview_webhook_server

logger.add("trading_bot.log", rotation="10 MB", retention="7 days", level="DEBUG")

_INTERVAL_TO_PERIOD = {
    "1m": 1,
    "5m": 5,
    "15m": 15,
    "30m": 30,
    "1h": 60,
    "4h": 240,
    "1d": 1440,
}


def _effective_magic(interval: str, base_magic: int, auto_magic: bool) -> int:
    if not auto_magic:
        return base_magic
    return base_magic + _INTERVAL_TO_PERIOD.get(interval, 0)


def _mask_secret(value: str) -> str:
    raw = str(value or "")
    if not raw:
        return "<empty>"
    if len(raw) <= 8:
        return "*" * len(raw)
    return f"{raw[:4]}...{raw[-4:]}"


def _build_mt5_connector(args: argparse.Namespace, magic: int, account: dict[str, object] | None = None) -> MT5Connector:
    resolved = account or config.resolve_mt5_account(
        account_name=args.mt5_account or None,
        login=MT5_LOGIN,
        password=MT5_PASSWORD,
        server=MT5_SERVER,
        terminal_path=MT5_TERMINAL_PATH,
    )
    login_value = str(resolved.get("login") or "0")
    return MT5Connector(
        login=int(login_value),
        password=str(resolved["password"] or ""),
        server=str(resolved["server"] or ""),
        terminal_path=str(resolved.get("terminal_path") or "") or None,
        deviation=args.slippage,
        magic=magic,
    )


def _build_mt5_account_plan(args: argparse.Namespace) -> list[dict[str, object]]:
    requested_accounts = [args.mt5_account] if args.mt5_account else None
    if requested_accounts and len(config.MT5_ACCOUNTS or []) > 1:
        logger.warning(
            "MT5 account override active: using only {} while MT5_ACCOUNTS has {} configured accounts.",
            requested_accounts[0],
            len(config.MT5_ACCOUNTS or []),
        )
    return config.resolve_mt5_accounts(requested_accounts)


def _build_tv_webhook_account_plan(args: argparse.Namespace) -> list[dict[str, object]]:
    if getattr(args, "mt5_copy_enabled", False):
        master_account_name = str(getattr(args, "mt5_copy_master_account", "") or "").strip()
        master_profile, _ = config.resolve_mt5_copy_profiles(master_account_name)
        resolved_master_name = _account_key(master_profile)
        if args.mt5_account and str(args.mt5_account).strip() != resolved_master_name:
            logger.warning(
                "TV webhook copy-trading override active: ignoring mt5-account={} and routing to master account={}",
                args.mt5_account,
                resolved_master_name,
            )
        return [master_profile]
    return _build_mt5_account_plan(args)


def _account_key(account: dict[str, object]) -> str:
    explicit = str(account.get("account") or "").strip()
    if explicit:
        return explicit
    login = str(account.get("login") or "").strip()
    server = str(account.get("server") or "").strip()
    if login or server:
        return f"{login}@{server}".strip("@")
    return "default"


def _log_tv_webhook_startup_config(
    args: argparse.Namespace,
    settings: WebhookTradeSettings,
    accounts: list[dict[str, object]] | None = None,
) -> None:
    allowed_timeframes = [item.strip() for item in str(args.tv_allowed_timeframes).split(",") if item.strip()]
    allowed_source_ips = [item.strip() for item in str(args.tv_allowed_source_ips).split(",") if item.strip()]

    logger.info(
        "TVWebhook startup config: host={} port={} path={} async_ack={} async_workers={} async_queue_size={} symbol_allowlist={} timeframe_allowlist={} source_ip_allowlist={}",
        args.tv_host,
        args.tv_port,
        args.tv_path,
        args.tv_async_ack,
        args.tv_async_workers,
        args.tv_async_queue_size,
        list(TV_ALLOWED_SYMBOLS),
        allowed_timeframes,
        allowed_source_ips,
    )
    logger.info(
        "TVWebhook trading config: interval_default={} limit={} max_spread_pips={} pip_size={} use_risk_pct={} risk_pct={} sl_pips={} tp_pips={} lot_per_500_balance={} fixed_lot={} staged_exit={} break_even={} break_even_trigger_pips={} break_even_offset_pips={} trailing_stop={} allow_multiple_positions={} base_magic={} auto_magic={} effective_magic_default={}",
        args.interval,
        args.limit,
        args.max_spread_pips,
        args.pip_size,
        args.use_risk_pct,
        args.risk_pct,
        args.sl_pips,
        args.tp_pips,
        args.lot_per_500_balance,
        args.fixed_lot,
        args.tv_staged_exit,
        args.break_even,
        args.break_even_trigger_pips,
        args.break_even_offset_pips,
        args.trailing_stop,
        args.allow_multiple_positions,
        args.base_magic,
        args.auto_magic,
        settings.magic,
    )
    logger.info(
        "TVWebhook trailing config: activate_r={} atr_period={} atr_mult={} min_step_atr={}",
        args.trail_activate_r,
        args.trail_atr_period,
        args.trail_atr_mult,
        args.trail_min_step_atr,
    )
    logger.info("TVWebhook position policy: {}", settings.position_policy)
    logger.info(
        "TVWebhook position mode: single_position={} allow_multiple_positions={}",
        not args.allow_multiple_positions,
        args.allow_multiple_positions,
    )
    logger.info(
        "TVWebhook state config: state_file={} secret={} mt5_account={} mt5_login={} mt5_server={} mt5_symbol={}",
        args.state_file,
        _mask_secret(str(args.tv_secret)),
        str(args.mt5_account or MT5_ACCOUNT or MT5_DEFAULT_ACCOUNT or "<default>"),
        str(MT5_LOGIN or "<empty>"),
        str(MT5_SERVER or "<empty>"),
        str(MT5_SYMBOL or args.symbol),
    )
    account_list = list(accounts or [])
    account_keys = [_account_key(account) for account in account_list]
    account_summaries = [
        {
            "account_key": _account_key(account),
            "login": str(account.get("login") or "<empty>"),
            "server": str(account.get("server") or "<empty>"),
            "has_password": bool(str(account.get("password") or "")),
        }
        for account in account_list
    ]
    logger.info(
        "TVWebhook account plan: account_count={} account_keys={}",
        len(account_list),
        account_keys,
    )
    logger.info("TVWebhook account details: {}", account_summaries)
    logger.info(
        "TVWebhook symbol overrides: symbols={}",
        sorted(list((settings.symbol_overrides or {}).keys())),
    )


def _parse_tv_symbol_overrides(raw: str) -> dict:
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"tv-symbol-overrides must be valid JSON: {exc}") from exc
    if not isinstance(parsed, dict):
        raise ValueError("tv-symbol-overrides must be a JSON object")

    normalized: dict[str, dict] = {}
    for symbol, overrides in parsed.items():
        key = str(symbol).strip().upper()
        if not key:
            continue
        if not isinstance(overrides, dict):
            raise ValueError(f"tv-symbol-overrides value for {key} must be an object")
        normalized[key] = overrides
    return normalized


def run_backtest(
    symbol: str,
    interval: str = "15m",
    limit: int = 500,
    fast: int = EMA1_LEN,
    slow: int = EMA3_LEN,
    ema2: int = EMA2_LEN,
    ema4: int = EMA4_LEN,
    ema5: int = EMA5_LEN,
    session: str = SESSION,
    london_start: int = LONDON_START,
    london_end: int = LONDON_END,
    newyork_start: int = NEWYORK_START,
    newyork_end: int = NEWYORK_END,
    session_tz_offset: int = SESSION_TZ_OFFSET,
    modeled_spread_pips: float = MODELED_SPREAD_PIPS,
    max_spread_pips: float = MAX_SPREAD_PIPS,
    signal_model: str = MT5_SIGNAL_MODEL,
    retest_expiry_bars: int = MT5_RETEST_EXPIRY_BARS,
    entry_on_touch: bool = MT5_ENTRY_ON_TOUCH,
    export_report: bool = False,
):
    c = BinanceConnector()
    df = c.fetch_klines(symbol, interval, limit)
    if df.empty:
        logger.error("No data fetched for {}", symbol)
        return
    results = ema_channel_backtest(
        df,
        ema_fast=fast,
        ema_mid=ema2,
        ema_slow=slow,
        ema_slower=ema4,
        ema_slowest=ema5,
        session=session,
        london_start=london_start,
        london_end=london_end,
        newyork_start=newyork_start,
        newyork_end=newyork_end,
        session_tz_offset=session_tz_offset,
        modeled_spread_pips=modeled_spread_pips,
        max_spread_pips=max_spread_pips,
        initial_capital=INITIAL_CAPITAL,
        pct_per_trade=MAX_PCT_PER_TRADE,
        signal_model=signal_model,
        retest_expiry_bars=retest_expiry_bars,
        entry_on_touch=entry_on_touch,
    )
    logger.info(
        "Backtest results for {} ({}): PnL={} final equity={} trades={}",
        symbol,
        interval,
        results["pnl"],
        results["final_equity"],
        results["num_trades"],
    )
    logger.debug("Trades: {}", results["trades"])
    logger.info("Metrics: {}", results.get("metrics"))

    if export_report:
        trades = results.get("trades", [])
        metrics = results.get("metrics", {})
        report_file = HTMLReportGenerator.generate_report(
            symbol=symbol,
            ema_fast=fast,
            ema_mid=ema2,
            ema_slow=slow,
            ema_slower=ema4,
            ema_slowest=ema5,
            timeframe=interval,
            metrics=metrics,
            trades=trades,
        )
        logger.info("HTML report generated: {}", report_file)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--symbol", default="BTCUSDT")
    parser.add_argument("--interval", default="15m")
    parser.add_argument("--limit", type=int, default=500)
    parser.add_argument("--ema1-len", "--fast", dest="ema1_len", type=int, default=EMA1_LEN)
    parser.add_argument("--ema2-len", dest="ema2_len", type=int, default=EMA2_LEN)
    parser.add_argument("--ema3-len", "--slow", dest="ema3_len", type=int, default=EMA3_LEN)
    parser.add_argument("--ema4-len", dest="ema4_len", type=int, default=EMA4_LEN)
    parser.add_argument("--ema5-len", dest="ema5_len", type=int, default=EMA5_LEN)
    parser.add_argument("--mode", choices=["backtest", "paper", "grid-backtest", "mt5", "tv-webhook", "mt5-copy"], default="backtest")
    parser.add_argument("--session", choices=["London", "NewYork", "Both", "Off"], default=SESSION)
    parser.add_argument("--london-start", type=int, default=LONDON_START)
    parser.add_argument("--london-end", type=int, default=LONDON_END)
    parser.add_argument("--newyork-start", type=int, default=NEWYORK_START)
    parser.add_argument("--newyork-end", type=int, default=NEWYORK_END)
    parser.add_argument("--session-tz-offset", type=int, default=SESSION_TZ_OFFSET)
    parser.add_argument("--max-spread-pips", type=float, default=MAX_SPREAD_PIPS)
    parser.add_argument("--modeled-spread-pips", type=float, default=MODELED_SPREAD_PIPS)
    parser.add_argument("--pip-size", type=float, default=PIP_SIZE)
    parser.add_argument("--order-pct", type=float, default=MAX_PCT_PER_TRADE)
    parser.add_argument("--use-risk-pct", action=argparse.BooleanOptionalAction, default=MT5_USE_RISK_PCT)
    parser.add_argument("--risk-pct", type=float, default=MT5_RISK_PCT)
    parser.add_argument("--sl-pips", type=float, default=MT5_SL_PIPS)
    parser.add_argument("--tp-pips", type=float, default=MT5_TP_PIPS)
    parser.add_argument("--dynamic-sltp", action=argparse.BooleanOptionalAction, default=MT5_DYNAMIC_SLTP)
    parser.add_argument("--atr-period", type=int, default=MT5_ATR_PERIOD)
    parser.add_argument("--sl-atr-mult", type=float, default=MT5_SL_ATR_MULT)
    parser.add_argument("--tp-atr-mult", type=float, default=MT5_TP_ATR_MULT)
    parser.add_argument("--trailing-stop", action=argparse.BooleanOptionalAction, default=MT5_TRAILING_STOP_ENABLED)
    parser.add_argument("--trail-activate-r", type=float, default=MT5_TRAIL_ACTIVATE_R)
    parser.add_argument("--trail-atr-period", type=int, default=MT5_TRAIL_ATR_PERIOD)
    parser.add_argument("--trail-atr-mult", type=float, default=MT5_TRAIL_ATR_MULT)
    parser.add_argument("--trail-min-step-atr", type=float, default=MT5_TRAIL_MIN_STEP_ATR)
    parser.add_argument("--break-even", action=argparse.BooleanOptionalAction, default=MT5_BREAK_EVEN_ENABLED)
    parser.add_argument("--break-even-trigger-pips", type=float, default=MT5_BREAK_EVEN_TRIGGER_PIPS)
    parser.add_argument("--break-even-offset-pips", type=float, default=MT5_BREAK_EVEN_OFFSET_PIPS)
    parser.add_argument("--staged-exit", action=argparse.BooleanOptionalAction, default=MT5_STAGED_EXIT_ENABLED)
    parser.add_argument("--staged-be-trigger-pips", type=float, default=MT5_STAGED_BE_TRIGGER_PIPS)
    parser.add_argument("--staged-be-offset-pips", type=float, default=MT5_STAGED_BE_OFFSET_PIPS)
    parser.add_argument("--staged-trail-pips", type=float, default=MT5_STAGED_TRAIL_PIPS)
    parser.add_argument("--staged-tp4-open", action=argparse.BooleanOptionalAction, default=MT5_STAGED_TP4_OPEN)
    parser.add_argument("--slippage", type=int, default=MT5_SLIPPAGE)
    parser.add_argument("--auto-magic", action=argparse.BooleanOptionalAction, default=MT5_AUTO_MAGIC)
    parser.add_argument("--base-magic", type=int, default=MT5_BASE_MAGIC)
    parser.add_argument(
        "--allow-multiple-positions",
        action=argparse.BooleanOptionalAction,
        default=MT5_ALLOW_MULTIPLE_POSITIONS,
    )
    parser.add_argument("--signal-debug", action=argparse.BooleanOptionalAction, default=MT5_SIGNAL_DEBUG)
    parser.add_argument("--signal-model", choices=["legacy", "ema200_retest"], default=MT5_SIGNAL_MODEL)
    parser.add_argument("--retest-expiry-bars", type=int, default=MT5_RETEST_EXPIRY_BARS)
    parser.add_argument("--entry-on-touch", action=argparse.BooleanOptionalAction, default=MT5_ENTRY_ON_TOUCH)
    parser.add_argument("--lot-per-500-balance", type=float, default=MT5_LOT_PER_500_BALANCE)
    parser.add_argument("--fixed-lot", type=float, default=MT5_FIXED_LOT)
    parser.add_argument("--stop-pips", type=float, default=0.7)
    parser.add_argument("--disable-oco", action="store_true")
    parser.add_argument("--state-file", default=MT5_STATE_FILE)
    parser.add_argument(
        "--mt5-account",
        default=None,
        help="Run a single named MT5 account profile. If omitted, MT5_ACCOUNTS (or fallback defaults) are used.",
    )
    parser.add_argument("--mt5-copy-enabled", action=argparse.BooleanOptionalAction, default=MT5_COPY_ENABLED)
    parser.add_argument("--mt5-copy-master-account", default=MT5_COPY_MASTER_ACCOUNT)
    parser.add_argument("--mt5-copy-poll-seconds", type=float, default=MT5_COPY_POLL_SECONDS)
    parser.add_argument("--mt5-copy-sync-close", action=argparse.BooleanOptionalAction, default=MT5_COPY_SYNC_CLOSE)
    parser.add_argument("--mt5-copy-sync-sltp", action=argparse.BooleanOptionalAction, default=MT5_COPY_SYNC_SLTP)
    parser.add_argument("--mt5-copy-sync-partial", action=argparse.BooleanOptionalAction, default=MT5_COPY_SYNC_PARTIAL)
    parser.add_argument("--mt5-copy-max-slippage", type=int, default=MT5_COPY_MAX_SLIPPAGE)
    parser.add_argument("--tv-host", default=TV_WEBHOOK_HOST)
    parser.add_argument("--tv-port", type=int, default=TV_WEBHOOK_PORT)
    parser.add_argument("--tv-path", default=TV_WEBHOOK_PATH)
    parser.add_argument("--tv-secret", default=TV_WEBHOOK_SECRET)
    parser.add_argument("--tv-async-ack", action=argparse.BooleanOptionalAction, default=TV_WEBHOOK_ASYNC_ACK)
    parser.add_argument("--tv-async-workers", type=int, default=TV_WEBHOOK_ASYNC_WORKERS)
    parser.add_argument("--tv-async-queue-size", type=int, default=TV_WEBHOOK_ASYNC_QUEUE_SIZE)
    parser.add_argument("--tv-allowed-timeframes", default=",".join(TV_ALLOWED_TIMEFRAMES))
    parser.add_argument("--tv-allowed-source-ips", default=",".join(TV_ALLOWED_SOURCE_IPS))
    parser.add_argument(
        "--tv-position-policy",
        choices=["single_global", "single_timeframe", "allow_multiple"],
        default=TV_POSITION_POLICY,
    )
    parser.add_argument("--tv-staged-exit", action=argparse.BooleanOptionalAction, default=MT5_STAGED_EXIT_ENABLED)
    parser.add_argument("--tv-staged-be-trigger-pips", type=float, default=MT5_STAGED_BE_TRIGGER_PIPS)
    parser.add_argument("--tv-staged-be-offset-pips", type=float, default=MT5_STAGED_BE_OFFSET_PIPS)
    parser.add_argument("--tv-staged-trail-pips", type=float, default=MT5_STAGED_TRAIL_PIPS)
    parser.add_argument("--tv-staged-tp4-open", action=argparse.BooleanOptionalAction, default=MT5_STAGED_TP4_OPEN)
    parser.add_argument("--tv-symbol-overrides", default=json.dumps(TV_SYMBOL_OVERRIDES))
    parser.add_argument("--output", type=str, help="CSV output file for grid backtest results")
    parser.add_argument("--export-report", action="store_true", help="Generate HTML report for backtest")
    args = parser.parse_args()

    try:
        validate_runtime_args(args.mode, args.order_pct, args.stop_pips)
    except ValueError as exc:
        parser.error(str(exc))

    try:
        ui_config_snapshot = build_runtime_config_snapshot(args)
        write_runtime_config_snapshot(ui_config_snapshot)
        TradingStateStore(args.state_file).set_runtime_state("ui_config", ui_config_snapshot)
    except Exception as exc:
        logger.warning("Failed to persist runtime UI config snapshot: {}", exc)

    if args.mode == "paper":
        run_paper_trade(
            symbol=args.symbol,
            interval=args.interval,
            limit=args.limit,
            fast=args.ema1_len,
            slow=args.ema3_len,
            ema2=args.ema2_len,
            ema4=args.ema4_len,
            ema5=args.ema5_len,
            session=args.session,
            london_start=args.london_start,
            london_end=args.london_end,
            newyork_start=args.newyork_start,
            newyork_end=args.newyork_end,
            session_tz_offset=args.session_tz_offset,
            max_spread_pips=args.max_spread_pips,
            modeled_spread_pips=args.modeled_spread_pips,
            order_pct=args.order_pct,
            stop_pips=args.stop_pips,
            disable_oco=args.disable_oco,
            state_file=args.state_file,
        )
    elif args.mode == "mt5":
        magic = _effective_magic(args.interval, args.base_magic, args.auto_magic)
        accounts = _build_mt5_account_plan(args)
        for account in accounts:
            connector = _build_mt5_connector(args, magic, account=account)
            account_state_file = args.state_file
            if len(accounts) > 1:
                account_state_file = f"{args.state_file}.{_account_key(account)}"
            try:
                connector.connect()
                run_mt5_trade(
                    connector=connector,
                    symbol=MT5_SYMBOL or args.symbol,
                    interval=args.interval,
                    limit=args.limit,
                    fast=args.ema1_len,
                    slow=args.ema3_len,
                    ema2=args.ema2_len,
                    ema4=args.ema4_len,
                    ema5=args.ema5_len,
                    session=args.session,
                    london_start=args.london_start,
                    london_end=args.london_end,
                    newyork_start=args.newyork_start,
                    newyork_end=args.newyork_end,
                    session_tz_offset=args.session_tz_offset,
                    max_spread_pips=args.max_spread_pips,
                    pip_size=args.pip_size,
                    order_pct=args.order_pct,
                    use_risk_pct=args.use_risk_pct,
                    risk_pct=args.risk_pct,
                    sl_pips=args.sl_pips,
                    tp_pips=args.tp_pips,
                    dynamic_sltp=args.dynamic_sltp,
                    atr_period=args.atr_period,
                    sl_atr_mult=args.sl_atr_mult,
                    tp_atr_mult=args.tp_atr_mult,
                    trailing_stop=args.trailing_stop,
                    trail_activate_r=args.trail_activate_r,
                    trail_atr_period=args.trail_atr_period,
                    trail_atr_mult=args.trail_atr_mult,
                    trail_min_step_atr=args.trail_min_step_atr,
                    break_even_enabled=args.break_even,
                    break_even_trigger_pips=args.break_even_trigger_pips,
                    break_even_offset_pips=args.break_even_offset_pips,
                    staged_exit_enabled=args.staged_exit,
                    staged_be_trigger_pips=args.staged_be_trigger_pips,
                    staged_be_offset_pips=args.staged_be_offset_pips,
                    staged_trail_pips=args.staged_trail_pips,
                    staged_tp4_open=args.staged_tp4_open,
                    stop_pips=args.stop_pips,
                    magic=magic,
                    allow_multiple_positions=args.allow_multiple_positions,
                    lot_per_500_balance=args.lot_per_500_balance,
                    fixed_lot=args.fixed_lot,
                    signal_debug=args.signal_debug,
                    signal_model=args.signal_model,
                    retest_expiry_bars=args.retest_expiry_bars,
                    entry_on_touch=args.entry_on_touch,
                    state_file=account_state_file,
                )
            finally:
                connector.shutdown()
    elif args.mode == "tv-webhook":
        if not args.tv_secret:
            parser.error("tv-webhook mode requires TV_WEBHOOK_SECRET (or --tv-secret)")

        try:
            tv_symbol_overrides = _parse_tv_symbol_overrides(args.tv_symbol_overrides)
        except ValueError as exc:
            parser.error(str(exc))

        magic = _effective_magic(args.interval, args.base_magic, args.auto_magic)

        accounts = _build_tv_webhook_account_plan(args)
        connector_specs: list[dict[str, object]] = []
        for account in accounts:
            account_name = _account_key(account)

            def _connector_factory_for_account(selected_account: dict[str, object] = account) -> MT5Connector:
                return _build_mt5_connector(args, magic, account=selected_account)

            connector_specs.append({"account_key": account_name, "factory": _connector_factory_for_account})

        settings = WebhookTradeSettings(
            state_file=args.state_file,
            max_spread_pips=args.max_spread_pips,
            pip_size=args.pip_size,
            order_pct=args.order_pct,
            use_risk_pct=args.use_risk_pct,
            risk_pct=args.risk_pct,
            sl_pips=args.sl_pips,
            tp_pips=args.tp_pips,
            stop_pips=args.stop_pips,
            magic=magic,
            base_magic=args.base_magic,
            auto_magic=args.auto_magic,
            staged_exit_enabled=args.tv_staged_exit,
            staged_be_trigger_pips=args.tv_staged_be_trigger_pips,
            staged_be_offset_pips=args.tv_staged_be_offset_pips,
            staged_trail_pips=args.tv_staged_trail_pips,
            staged_tp4_open=args.tv_staged_tp4_open,
            trailing_stop=args.trailing_stop,
            trail_activate_r=args.trail_activate_r,
            trail_atr_period=args.trail_atr_period,
            trail_atr_mult=args.trail_atr_mult,
            trail_min_step_atr=args.trail_min_step_atr,
            break_even_enabled=args.break_even,
            break_even_trigger_pips=args.break_even_trigger_pips,
            break_even_offset_pips=args.break_even_offset_pips,
            management_interval=args.interval,
            management_limit=args.limit,
            async_ack=args.tv_async_ack,
            async_workers=args.tv_async_workers,
            async_queue_size=args.tv_async_queue_size,
            allow_multiple_positions=args.allow_multiple_positions,
            lot_per_500_balance=args.lot_per_500_balance,
            fixed_lot=args.fixed_lot,
            position_policy=args.tv_position_policy,
            symbol_overrides=tv_symbol_overrides,
        )

        _log_tv_webhook_startup_config(args, settings, accounts=accounts)

        start_tradingview_webhook_server(
            host=args.tv_host,
            port=args.tv_port,
            path=args.tv_path,
            secret=args.tv_secret,
            connector_specs=connector_specs,
            settings=settings,
            allowed_symbols=TV_ALLOWED_SYMBOLS,
            allowed_timeframes=[item.strip() for item in str(args.tv_allowed_timeframes).split(",") if item.strip()],
            allowed_source_ips=[item.strip() for item in str(args.tv_allowed_source_ips).split(",") if item.strip()],
        )
    elif args.mode == "mt5-copy":
        if not args.mt5_copy_enabled:
            parser.error("mt5-copy mode requires MT5_COPY_ENABLED=True (or --mt5-copy-enabled)")

        def _copy_connector_factory(account: dict[str, object], magic: int) -> MT5Connector:
            return MT5Connector(
                login=int(str(account.get("login") or "0")),
                password=str(account.get("password") or ""),
                server=str(account.get("server") or ""),
                terminal_path=str(account.get("terminal_path") or "") or None,
                deviation=args.mt5_copy_max_slippage,
                magic=magic,
            )

        run_mt5_copy_service(
            connector_factory=_copy_connector_factory,
            state_file=args.state_file,
            master_account_name=args.mt5_copy_master_account,
            poll_seconds=args.mt5_copy_poll_seconds,
            pip_size=args.pip_size,
            sync_sltp=args.mt5_copy_sync_sltp,
            sync_close=args.mt5_copy_sync_close,
        )
    elif args.mode == "grid-backtest":
        results = run_grid_backtest(
            symbol=args.symbol,
            limit=args.limit,
            ema1_len=args.ema1_len,
            ema2_len=args.ema2_len,
            ema3_len=args.ema3_len,
            ema4_len=args.ema4_len,
            ema5_len=args.ema5_len,
            session=args.session,
            london_start=args.london_start,
            london_end=args.london_end,
            newyork_start=args.newyork_start,
            newyork_end=args.newyork_end,
            session_tz_offset=args.session_tz_offset,
            modeled_spread_pips=args.modeled_spread_pips,
            max_spread_pips=args.max_spread_pips,
            output_file=args.output,
        )
        print_grid_summary(results)
    else:
        run_backtest(
            symbol=args.symbol,
            interval=args.interval,
            limit=args.limit,
            fast=args.ema1_len,
            slow=args.ema3_len,
            ema2=args.ema2_len,
            ema4=args.ema4_len,
            ema5=args.ema5_len,
            session=args.session,
            london_start=args.london_start,
            london_end=args.london_end,
            newyork_start=args.newyork_start,
            newyork_end=args.newyork_end,
            session_tz_offset=args.session_tz_offset,
            modeled_spread_pips=args.modeled_spread_pips,
            max_spread_pips=args.max_spread_pips,
            signal_model=args.signal_model,
            retest_expiry_bars=args.retest_expiry_bars,
            entry_on_touch=args.entry_on_touch,
            export_report=args.export_report,
        )


if __name__ == "__main__":
    main()
