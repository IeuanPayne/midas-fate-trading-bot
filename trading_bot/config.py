import json
import os
import sqlite3
import base64
import hashlib
from pathlib import Path
from typing import Any

try:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
except Exception:  # pragma: no cover - runtime guard for missing dependency
    AESGCM = None

from dotenv import load_dotenv

load_dotenv()

_ENCRYPTION_PREFIX = "enc:v1:"
HAS_DB_UI_CONFIG = False
HAS_DB_MT5_ACCOUNT_PROFILES = False


def _decode_base64_url(text: str) -> bytes:
    padded = text + ("=" * ((4 - (len(text) % 4)) % 4))
    return base64.urlsafe_b64decode(padded.encode("utf-8"))


def _resolve_encryption_key() -> bytes | None:
    secret = str(os.getenv("CONFIG_DB_ENCRYPTION_KEY", "") or "").strip()
    if not secret:
        return None

    try:
        decoded = _decode_base64_url(secret)
        if len(decoded) == 32:
            return decoded
    except Exception:
        pass

    return hashlib.sha256(secret.encode("utf-8")).digest()


def _decrypt_config_value(value: Any) -> str | None:
    text = "" if value is None else str(value)
    if not text.startswith(_ENCRYPTION_PREFIX):
        return text

    key = _resolve_encryption_key()
    if key is None or AESGCM is None:
        return None

    encoded = text[len(_ENCRYPTION_PREFIX) :]
    try:
        payload = _decode_base64_url(encoded)
        if len(payload) < 29:
            return None
        nonce = payload[:12]
        tag = payload[12:28]
        ciphertext = payload[28:]
        plaintext = AESGCM(key).decrypt(nonce, ciphertext + tag, None)
        return plaintext.decode("utf-8")
    except Exception:
        return None


def _resolve_state_db_path() -> Path:
    raw = os.getenv("MT5_STATE_FILE", "mt5_trading_state.db")
    path = Path(raw)
    if path.is_absolute():
        return path
    return Path(__file__).resolve().parents[1] / path


def _read_runtime_state_payload(state_key: str) -> dict[str, Any] | None:
    path = _resolve_state_db_path()
    if not path.exists():
        return None

    try:
        with sqlite3.connect(path) as conn:
            row = conn.execute(
                "SELECT payload FROM runtime_state WHERE state_key = ?",
                (state_key,),
            ).fetchone()
    except sqlite3.Error:
        return None

    if not row:
        return None

    try:
        payload = json.loads(row[0])
    except json.JSONDecodeError:
        return None

    return payload if isinstance(payload, dict) else None


def _load_mt5_account_profile_overrides() -> None:
    global HAS_DB_MT5_ACCOUNT_PROFILES

    payload = _read_runtime_state_payload("mt5_account_profiles")
    if not payload:
        return

    profiles_payload = payload.get("profiles")
    if not isinstance(profiles_payload, dict):
        return

    normalized_profiles: dict[str, dict[str, str]] = {}
    for name, profile in profiles_payload.items():
        if not isinstance(name, str) or not isinstance(profile, dict):
            continue
        profile_name = name.strip()
        if not profile_name:
            continue

        encrypted_password = profile.get("password")
        decrypted_password = _decrypt_config_value(encrypted_password)
        if decrypted_password is None:
            # Skip unreadable encrypted entries instead of overriding with bad values.
            continue

        normalized_profiles[profile_name] = {
            "login": "" if profile.get("login") is None else str(profile.get("login")),
            "password": decrypted_password,
            "server": "" if profile.get("server") is None else str(profile.get("server")),
            "terminal_path": "" if profile.get("terminal_path") is None else str(profile.get("terminal_path")),
        }

    if normalized_profiles:
        os.environ["MT5_ACCOUNT_PROFILES"] = json.dumps(normalized_profiles, sort_keys=True)
        HAS_DB_MT5_ACCOUNT_PROFILES = True

    accounts = payload.get("accounts")
    if isinstance(accounts, list):
        cleaned_accounts = [str(item).strip() for item in accounts if str(item).strip()]
        if cleaned_accounts:
            os.environ["MT5_ACCOUNTS"] = ",".join(cleaned_accounts)

    default_account = payload.get("defaultAccount")
    if isinstance(default_account, str) and default_account.strip():
        os.environ["MT5_DEFAULT_ACCOUNT"] = default_account.strip()

    selected_account = payload.get("selectedAccount")
    if isinstance(selected_account, str) and selected_account.strip():
        os.environ["MT5_ACCOUNT"] = selected_account.strip()


def _load_runtime_state_overrides() -> None:
    global HAS_DB_UI_CONFIG

    payload = _read_runtime_state_payload("ui_config")
    if not payload:
        return

    HAS_DB_UI_CONFIG = True

    for key, value in payload.items():
        if not isinstance(key, str):
            continue
        decrypted = _decrypt_config_value(value)
        if decrypted is None:
            continue
        os.environ[key] = decrypted


_load_mt5_account_profile_overrides()
_load_runtime_state_overrides()


def _as_bool(value: str, default: bool = False) -> bool:
    if value is None:
        return default
    return value.lower() in ("1", "true", "yes")


def _as_float(value: str | None, default: float = 0.0) -> float:
    if value is None:
        return default
    try:
        return float(value)
    except ValueError:
        return default


def _as_int(value: str | None, default: int = 0) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except ValueError:
        return default


def _as_csv_list(value: str | None) -> list[str]:
    if not value:
        return []
    return [item.strip() for item in value.split(",") if item.strip()]


def _as_json_dict(value: str | None) -> dict:
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, (list, tuple, set)):
        return ",".join(str(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, sort_keys=True)
    return str(value)

# Binance/testnet settings
BINANCE_API_KEY = os.getenv("BINANCE_API_KEY")
BINANCE_API_SECRET = os.getenv("BINANCE_API_SECRET")
BINANCE_TESTNET = _as_bool(os.getenv("BINANCE_TESTNET", "True"), default=True)
ALLOW_LIVE_TRADING = _as_bool(os.getenv("ALLOW_LIVE_TRADING", "False"), default=False)

# Backtest / risk defaults
INITIAL_CAPITAL = 10000.0
MAX_PCT_PER_TRADE = 0.01  # 1% default
MAX_CONCURRENT_TRADES = 3
MAX_DAILY_LOSS_USDT = _as_float(os.getenv("MAX_DAILY_LOSS_USDT"), default=0.0)
MAX_DRAWDOWN_PCT = _as_float(os.getenv("MAX_DRAWDOWN_PCT"), default=0.0)
MAX_CONSECUTIVE_LOSSES = _as_int(os.getenv("MAX_CONSECUTIVE_LOSSES"), default=0)
MAX_TRADES_PER_DAY = _as_int(os.getenv("MAX_TRADES_PER_DAY"), default=0)

# Strategy defaults
EMA1_LEN = _as_int(os.getenv("EMA1_LEN"), default=8)
EMA2_LEN = _as_int(os.getenv("EMA2_LEN"), default=13)
EMA3_LEN = _as_int(os.getenv("EMA3_LEN"), default=21)
EMA4_LEN = _as_int(os.getenv("EMA4_LEN"), default=34)
EMA5_LEN = _as_int(os.getenv("EMA5_LEN"), default=55)
SESSION = os.getenv("SESSION", "Both")
LONDON_START = _as_int(os.getenv("LONDON_START"), default=11)
LONDON_END = _as_int(os.getenv("LONDON_END"), default=20)
NEWYORK_START = _as_int(os.getenv("NEWYORK_START"), default=16)
NEWYORK_END = _as_int(os.getenv("NEWYORK_END"), default=25)
SESSION_TZ_OFFSET = _as_int(os.getenv("SESSION_TZ_OFFSET"), default=3)
MAX_SPREAD_PIPS = _as_float(os.getenv("MAX_SPREAD_PIPS"), default=3.0)
MODELED_SPREAD_PIPS = _as_float(os.getenv("MODELED_SPREAD_PIPS"), default=0.0)
PIP_SIZE = _as_float(os.getenv("PIP_SIZE"), default=0.10)
MT5_USE_RISK_PCT = _as_bool(os.getenv("MT5_USE_RISK_PCT", "True"), default=True)
MT5_RISK_PCT = _as_float(os.getenv("MT5_RISK_PCT"), default=1.0)
MT5_SL_PIPS = _as_float(os.getenv("MT5_SL_PIPS"), default=70.0)
MT5_TP_PIPS = _as_float(os.getenv("MT5_TP_PIPS"), default=70.0)
MT5_DYNAMIC_SLTP = _as_bool(os.getenv("MT5_DYNAMIC_SLTP", "False"), default=False)
MT5_ATR_PERIOD = _as_int(os.getenv("MT5_ATR_PERIOD"), default=14)
MT5_SL_ATR_MULT = _as_float(os.getenv("MT5_SL_ATR_MULT"), default=1.5)
MT5_TP_ATR_MULT = _as_float(os.getenv("MT5_TP_ATR_MULT"), default=2.0)
MT5_TRAILING_STOP_ENABLED = _as_bool(os.getenv("MT5_TRAILING_STOP_ENABLED", "False"), default=False)
MT5_TRAIL_ACTIVATE_R = _as_float(os.getenv("MT5_TRAIL_ACTIVATE_R"), default=1.0)
MT5_TRAIL_ATR_PERIOD = _as_int(os.getenv("MT5_TRAIL_ATR_PERIOD"), default=14)
MT5_TRAIL_ATR_MULT = _as_float(os.getenv("MT5_TRAIL_ATR_MULT"), default=1.0)
MT5_TRAIL_MIN_STEP_ATR = _as_float(os.getenv("MT5_TRAIL_MIN_STEP_ATR"), default=0.2)
MT5_BREAK_EVEN_ENABLED = _as_bool(os.getenv("MT5_BREAK_EVEN_ENABLED", "False"), default=False)
MT5_BREAK_EVEN_TRIGGER_PIPS = _as_float(os.getenv("MT5_BREAK_EVEN_TRIGGER_PIPS"), default=30.0)
MT5_BREAK_EVEN_OFFSET_PIPS = _as_float(os.getenv("MT5_BREAK_EVEN_OFFSET_PIPS"), default=0.0)
MT5_STAGED_EXIT_ENABLED = _as_bool(os.getenv("MT5_STAGED_EXIT_ENABLED", "False"), default=False)
MT5_STAGED_BE_TRIGGER_PIPS = _as_float(os.getenv("MT5_STAGED_BE_TRIGGER_PIPS"), default=30.0)
MT5_STAGED_BE_OFFSET_PIPS = _as_float(os.getenv("MT5_STAGED_BE_OFFSET_PIPS"), default=5.0)
MT5_STAGED_TRAIL_PIPS = _as_float(os.getenv("MT5_STAGED_TRAIL_PIPS"), default=50.0)
MT5_STAGED_TP4_OPEN = _as_bool(os.getenv("MT5_STAGED_TP4_OPEN", "False"), default=False)
MT5_SLIPPAGE = _as_int(os.getenv("MT5_SLIPPAGE"), default=30)
MT5_AUTO_MAGIC = _as_bool(os.getenv("MT5_AUTO_MAGIC", "True"), default=True)
MT5_BASE_MAGIC = _as_int(os.getenv("MT5_BASE_MAGIC"), default=20260629)
MT5_ALLOW_MULTIPLE_POSITIONS = _as_bool(os.getenv("MT5_ALLOW_MULTIPLE_POSITIONS", "False"), default=False)
MT5_LOT_PER_500_BALANCE = _as_float(os.getenv("MT5_LOT_PER_500_BALANCE"), default=0.0)
MT5_SIGNAL_DEBUG = _as_bool(os.getenv("MT5_SIGNAL_DEBUG", "False"), default=False)
MT5_SIGNAL_MODEL = os.getenv("MT5_SIGNAL_MODEL", "ema200_retest").strip().lower()
MT5_RETEST_EXPIRY_BARS = _as_int(os.getenv("MT5_RETEST_EXPIRY_BARS"), default=0)
MT5_ENTRY_ON_TOUCH = _as_bool(os.getenv("MT5_ENTRY_ON_TOUCH", "True"), default=True)
TV_WEBHOOK_HOST = os.getenv("TV_WEBHOOK_HOST", "0.0.0.0")
TV_WEBHOOK_PORT = _as_int(os.getenv("TV_WEBHOOK_PORT"), default=8080)
TV_WEBHOOK_PATH = os.getenv("TV_WEBHOOK_PATH", "/tradingview/webhook")
TV_WEBHOOK_SECRET = os.getenv("TV_WEBHOOK_SECRET")
TV_ALLOWED_SYMBOLS = _as_csv_list(os.getenv("TV_ALLOWED_SYMBOLS"))
TV_ALLOWED_TIMEFRAMES = _as_csv_list(os.getenv("TV_ALLOWED_TIMEFRAMES"))
TV_ALLOWED_SOURCE_IPS = _as_csv_list(os.getenv("TV_ALLOWED_SOURCE_IPS"))
TV_POSITION_POLICY = os.getenv("TV_POSITION_POLICY", "single_global").strip().lower()
TV_SYMBOL_OVERRIDES = _as_json_dict(os.getenv("TV_SYMBOL_OVERRIDES"))

# Alerting settings
ALERTS_ENABLED = _as_bool(os.getenv("ALERTS_ENABLED", "False"), default=False)
ALERT_SMS_PROVIDER = os.getenv("ALERT_SMS_PROVIDER", "twilio")
ALERT_PHONE_TO = os.getenv("ALERT_PHONE_TO")
ALERT_PHONE_FROM = os.getenv("ALERT_PHONE_FROM")
TWILIO_ACCOUNT_SID = os.getenv("TWILIO_ACCOUNT_SID")
TWILIO_AUTH_TOKEN = os.getenv("TWILIO_AUTH_TOKEN")

# MT5 settings
MT5_ENABLED = _as_bool(os.getenv("MT5_ENABLED", "False"), default=False)
MT5_LOGIN = os.getenv("MT5_LOGIN")
MT5_PASSWORD = os.getenv("MT5_PASSWORD")
MT5_SERVER = os.getenv("MT5_SERVER")
MT5_TERMINAL_PATH = os.getenv("MT5_TERMINAL_PATH")
MT5_ACCOUNT = os.getenv("MT5_ACCOUNT", "").strip()
MT5_DEFAULT_ACCOUNT = os.getenv("MT5_DEFAULT_ACCOUNT", MT5_ACCOUNT).strip()
MT5_ACCOUNT_PROFILES = _as_json_dict(os.getenv("MT5_ACCOUNT_PROFILES"))
MT5_ACCOUNTS = _as_csv_list(os.getenv("MT5_ACCOUNTS") or os.getenv("MT5_ACCOUNT") or os.getenv("MT5_DEFAULT_ACCOUNT"))
MT5_SYMBOL = os.getenv("MT5_SYMBOL", "BTCUSD")
MT5_STATE_FILE = os.getenv("MT5_STATE_FILE", "mt5_trading_state.db")


def resolve_mt5_account(
    account_name: str | None = None,
    *,
    login: str | int | None = None,
    password: str | None = None,
    server: str | None = None,
    terminal_path: str | None = None,
) -> dict[str, Any]:
    """Resolve MT5 login credentials from either named profiles or legacy single-account env vars."""
    selected_account = (account_name or MT5_ACCOUNT or MT5_DEFAULT_ACCOUNT or "").strip()

    if selected_account:
        profile = MT5_ACCOUNT_PROFILES.get(selected_account)
        if isinstance(profile, dict):
            return {
                "account": selected_account,
                "login": profile.get("login", login),
                "password": profile.get("password", password),
                "server": profile.get("server", server),
                "terminal_path": profile.get("terminal_path", terminal_path),
            }

    return {
        "account": selected_account or None,
        "login": login if login is not None else MT5_LOGIN,
        "password": password if password is not None else MT5_PASSWORD,
        "server": server if server is not None else MT5_SERVER,
        "terminal_path": terminal_path if terminal_path is not None else MT5_TERMINAL_PATH,
    }


def resolve_mt5_accounts(account_names: str | list[str] | None = None) -> list[dict[str, Any]]:
    """Resolve one or more MT5 accounts from explicit names, a CSV list, or profile defaults."""
    if isinstance(account_names, str):
        requested = [item.strip() for item in account_names.split(",") if item.strip()]
    elif isinstance(account_names, (list, tuple, set)):
        requested = [str(item).strip() for item in account_names if str(item).strip()]
    else:
        requested = []

    if not requested:
        requested = list(MT5_ACCOUNTS or [])

    if not requested:
        if MT5_ACCOUNT or MT5_DEFAULT_ACCOUNT:
            requested = [str(MT5_ACCOUNT or MT5_DEFAULT_ACCOUNT).strip()]
        elif MT5_ACCOUNT_PROFILES:
            requested = list(MT5_ACCOUNT_PROFILES.keys())

    if not requested:
        return [resolve_mt5_account(None)]

    return [resolve_mt5_account(name) for name in requested]


def validate_runtime_args(mode: str, order_pct: float, stop_pips: float) -> None:
    """Validate runtime args and fail fast for unsafe/invalid settings."""
    if INITIAL_CAPITAL <= 0:
        raise ValueError("INITIAL_CAPITAL must be greater than zero")

    if mode in ("paper", "backtest"):
        if order_pct <= 0 or order_pct > 1:
            raise ValueError("order-pct must be in (0, 1], where 0.01 means 1%")
        if stop_pips <= 0:
            raise ValueError("stop-pips must be greater than zero (absolute price distance)")

    if mode in ("mt5", "tv-webhook"):
        if not HAS_DB_UI_CONFIG:
            raise ValueError(
                "MT5 mode requires runtime_state.ui_config in MT5_STATE_FILE. Env fallback is disabled."
            )
        if not HAS_DB_MT5_ACCOUNT_PROFILES:
            raise ValueError(
                "MT5 mode requires runtime_state.mt5_account_profiles in MT5_STATE_FILE. Env fallback is disabled."
            )
        if not MT5_ENABLED:
            raise ValueError("MT5 mode requires MT5_ENABLED=True")
        resolved_accounts = resolve_mt5_accounts()
        if not any(
            account.get("login") and account.get("password") and account.get("server")
            for account in resolved_accounts
        ):
            raise ValueError(
                "MT5 mode requires MT5_LOGIN/MT5_PASSWORD/MT5_SERVER or a named profile via MT5_ACCOUNT_PROFILES and MT5_ACCOUNT"
            )
        if order_pct <= 0 or order_pct > 1:
            raise ValueError("order-pct must be in (0, 1], where 0.01 means 1%")
        if stop_pips <= 0:
            raise ValueError("stop-pips must be greater than zero (absolute price distance)")

    if MAX_DAILY_LOSS_USDT < 0:
        raise ValueError("MAX_DAILY_LOSS_USDT must be >= 0")
    if MAX_DRAWDOWN_PCT < 0:
        raise ValueError("MAX_DRAWDOWN_PCT must be >= 0")
    if MAX_CONSECUTIVE_LOSSES < 0:
        raise ValueError("MAX_CONSECUTIVE_LOSSES must be >= 0")
    if MAX_TRADES_PER_DAY < 0:
        raise ValueError("MAX_TRADES_PER_DAY must be >= 0")
    if SESSION not in ("London", "NewYork", "Both", "Off"):
        raise ValueError("SESSION must be one of: London, NewYork, Both, Off")
    if MAX_SPREAD_PIPS < 0:
        raise ValueError("MAX_SPREAD_PIPS must be >= 0")
    if MODELED_SPREAD_PIPS < 0:
        raise ValueError("MODELED_SPREAD_PIPS must be >= 0")
    if PIP_SIZE <= 0:
        raise ValueError("PIP_SIZE must be > 0")
    if MT5_RISK_PCT < 0:
        raise ValueError("MT5_RISK_PCT must be >= 0")
    if MT5_SL_PIPS <= 0:
        raise ValueError("MT5_SL_PIPS must be > 0")
    if MT5_TP_PIPS <= 0:
        raise ValueError("MT5_TP_PIPS must be > 0")
    if MT5_ATR_PERIOD <= 0:
        raise ValueError("MT5_ATR_PERIOD must be > 0")
    if MT5_SL_ATR_MULT <= 0:
        raise ValueError("MT5_SL_ATR_MULT must be > 0")
    if MT5_TP_ATR_MULT <= 0:
        raise ValueError("MT5_TP_ATR_MULT must be > 0")
    if MT5_TRAIL_ACTIVATE_R <= 0:
        raise ValueError("MT5_TRAIL_ACTIVATE_R must be > 0")
    if MT5_TRAIL_ATR_PERIOD <= 0:
        raise ValueError("MT5_TRAIL_ATR_PERIOD must be > 0")
    if MT5_TRAIL_ATR_MULT <= 0:
        raise ValueError("MT5_TRAIL_ATR_MULT must be > 0")
    if MT5_TRAIL_MIN_STEP_ATR < 0:
        raise ValueError("MT5_TRAIL_MIN_STEP_ATR must be >= 0")
    if MT5_BREAK_EVEN_TRIGGER_PIPS <= 0:
        raise ValueError("MT5_BREAK_EVEN_TRIGGER_PIPS must be > 0")
    if MT5_SLIPPAGE < 0:
        raise ValueError("MT5_SLIPPAGE must be >= 0")
    if MT5_SIGNAL_MODEL not in ("legacy", "ema200_retest"):
        raise ValueError("MT5_SIGNAL_MODEL must be one of: legacy, ema200_retest")
    if MT5_RETEST_EXPIRY_BARS < 0:
        raise ValueError("MT5_RETEST_EXPIRY_BARS must be >= 0")
    if TV_POSITION_POLICY not in ("single_global", "single_timeframe", "allow_multiple"):
        raise ValueError("TV_POSITION_POLICY must be one of: single_global, single_timeframe, allow_multiple")
    if TV_WEBHOOK_PORT <= 0 or TV_WEBHOOK_PORT > 65535:
        raise ValueError("TV_WEBHOOK_PORT must be in 1..65535")

    if mode == "paper" and not BINANCE_TESTNET and not ALLOW_LIVE_TRADING:
        raise ValueError(
            "BINANCE_TESTNET is False but ALLOW_LIVE_TRADING is not enabled; refusing startup for safety"
        )


def build_runtime_config_snapshot(args: Any) -> dict[str, str]:
    """Return the effective runtime configuration as a flat string map for the UI."""
    tv_allowed_timeframes = _as_csv_list(getattr(args, "tv_allowed_timeframes", None))
    tv_allowed_source_ips = _as_csv_list(getattr(args, "tv_allowed_source_ips", None))
    tv_symbol_overrides = getattr(args, "tv_symbol_overrides", None)

    snapshot: dict[str, str] = {
        "BINANCE_API_KEY": _as_text(BINANCE_API_KEY),
        "BINANCE_API_SECRET": _as_text(BINANCE_API_SECRET),
        "BINANCE_TESTNET": _as_text(BINANCE_TESTNET),
        "ALLOW_LIVE_TRADING": _as_text(ALLOW_LIVE_TRADING),
        "INITIAL_CAPITAL": _as_text(INITIAL_CAPITAL),
        "MAX_PCT_PER_TRADE": _as_text(MAX_PCT_PER_TRADE),
        "MAX_CONCURRENT_TRADES": _as_text(MAX_CONCURRENT_TRADES),
        "MAX_DAILY_LOSS_USDT": _as_text(MAX_DAILY_LOSS_USDT),
        "MAX_DRAWDOWN_PCT": _as_text(MAX_DRAWDOWN_PCT),
        "MAX_CONSECUTIVE_LOSSES": _as_text(MAX_CONSECUTIVE_LOSSES),
        "MAX_TRADES_PER_DAY": _as_text(MAX_TRADES_PER_DAY),
        "EMA1_LEN": _as_text(getattr(args, "ema1_len", EMA1_LEN)),
        "EMA2_LEN": _as_text(getattr(args, "ema2_len", EMA2_LEN)),
        "EMA3_LEN": _as_text(getattr(args, "ema3_len", EMA3_LEN)),
        "EMA4_LEN": _as_text(getattr(args, "ema4_len", EMA4_LEN)),
        "EMA5_LEN": _as_text(getattr(args, "ema5_len", EMA5_LEN)),
        "SESSION": _as_text(getattr(args, "session", SESSION)),
        "LONDON_START": _as_text(getattr(args, "london_start", LONDON_START)),
        "LONDON_END": _as_text(getattr(args, "london_end", LONDON_END)),
        "NEWYORK_START": _as_text(getattr(args, "newyork_start", NEWYORK_START)),
        "NEWYORK_END": _as_text(getattr(args, "newyork_end", NEWYORK_END)),
        "SESSION_TZ_OFFSET": _as_text(getattr(args, "session_tz_offset", SESSION_TZ_OFFSET)),
        "MAX_SPREAD_PIPS": _as_text(getattr(args, "max_spread_pips", MAX_SPREAD_PIPS)),
        "MODELED_SPREAD_PIPS": _as_text(getattr(args, "modeled_spread_pips", MODELED_SPREAD_PIPS)),
        "PIP_SIZE": _as_text(getattr(args, "pip_size", PIP_SIZE)),
        "MT5_USE_RISK_PCT": _as_text(getattr(args, "use_risk_pct", MT5_USE_RISK_PCT)),
        "MT5_RISK_PCT": _as_text(getattr(args, "risk_pct", MT5_RISK_PCT)),
        "MT5_SL_PIPS": _as_text(getattr(args, "sl_pips", MT5_SL_PIPS)),
        "MT5_TP_PIPS": _as_text(getattr(args, "tp_pips", MT5_TP_PIPS)),
        "MT5_DYNAMIC_SLTP": _as_text(getattr(args, "dynamic_sltp", MT5_DYNAMIC_SLTP)),
        "MT5_ATR_PERIOD": _as_text(getattr(args, "atr_period", MT5_ATR_PERIOD)),
        "MT5_SL_ATR_MULT": _as_text(getattr(args, "sl_atr_mult", MT5_SL_ATR_MULT)),
        "MT5_TP_ATR_MULT": _as_text(getattr(args, "tp_atr_mult", MT5_TP_ATR_MULT)),
        "MT5_TRAILING_STOP_ENABLED": _as_text(getattr(args, "trailing_stop", MT5_TRAILING_STOP_ENABLED)),
        "MT5_TRAIL_ACTIVATE_R": _as_text(getattr(args, "trail_activate_r", MT5_TRAIL_ACTIVATE_R)),
        "MT5_TRAIL_ATR_PERIOD": _as_text(getattr(args, "trail_atr_period", MT5_TRAIL_ATR_PERIOD)),
        "MT5_TRAIL_ATR_MULT": _as_text(getattr(args, "trail_atr_mult", MT5_TRAIL_ATR_MULT)),
        "MT5_TRAIL_MIN_STEP_ATR": _as_text(getattr(args, "trail_min_step_atr", MT5_TRAIL_MIN_STEP_ATR)),
        "MT5_BREAK_EVEN_ENABLED": _as_text(getattr(args, "break_even", MT5_BREAK_EVEN_ENABLED)),
        "MT5_BREAK_EVEN_TRIGGER_PIPS": _as_text(getattr(args, "break_even_trigger_pips", MT5_BREAK_EVEN_TRIGGER_PIPS)),
        "MT5_BREAK_EVEN_OFFSET_PIPS": _as_text(getattr(args, "break_even_offset_pips", MT5_BREAK_EVEN_OFFSET_PIPS)),
        "MT5_STAGED_EXIT_ENABLED": _as_text(getattr(args, "staged_exit", MT5_STAGED_EXIT_ENABLED)),
        "MT5_STAGED_BE_TRIGGER_PIPS": _as_text(getattr(args, "staged_be_trigger_pips", MT5_STAGED_BE_TRIGGER_PIPS)),
        "MT5_STAGED_BE_OFFSET_PIPS": _as_text(getattr(args, "staged_be_offset_pips", MT5_STAGED_BE_OFFSET_PIPS)),
        "MT5_STAGED_TRAIL_PIPS": _as_text(getattr(args, "staged_trail_pips", MT5_STAGED_TRAIL_PIPS)),
        "MT5_STAGED_TP4_OPEN": _as_text(getattr(args, "staged_tp4_open", MT5_STAGED_TP4_OPEN)),
        "MT5_SLIPPAGE": _as_text(getattr(args, "slippage", MT5_SLIPPAGE)),
        "MT5_AUTO_MAGIC": _as_text(getattr(args, "auto_magic", MT5_AUTO_MAGIC)),
        "MT5_BASE_MAGIC": _as_text(getattr(args, "base_magic", MT5_BASE_MAGIC)),
        "MT5_ALLOW_MULTIPLE_POSITIONS": _as_text(getattr(args, "allow_multiple_positions", MT5_ALLOW_MULTIPLE_POSITIONS)),
        "MT5_LOT_PER_500_BALANCE": _as_text(getattr(args, "lot_per_500_balance", MT5_LOT_PER_500_BALANCE)),
        "MT5_SIGNAL_DEBUG": _as_text(getattr(args, "signal_debug", MT5_SIGNAL_DEBUG)),
        "MT5_SIGNAL_MODEL": _as_text(getattr(args, "signal_model", MT5_SIGNAL_MODEL)),
        "MT5_RETEST_EXPIRY_BARS": _as_text(getattr(args, "retest_expiry_bars", MT5_RETEST_EXPIRY_BARS)),
        "MT5_ENTRY_ON_TOUCH": _as_text(getattr(args, "entry_on_touch", MT5_ENTRY_ON_TOUCH)),
        "TV_WEBHOOK_HOST": _as_text(getattr(args, "tv_host", TV_WEBHOOK_HOST)),
        "TV_WEBHOOK_PORT": _as_text(getattr(args, "tv_port", TV_WEBHOOK_PORT)),
        "TV_WEBHOOK_PATH": _as_text(getattr(args, "tv_path", TV_WEBHOOK_PATH)),
        "TV_WEBHOOK_SECRET": _as_text(getattr(args, "tv_secret", TV_WEBHOOK_SECRET)),
        "TV_ALLOWED_SYMBOLS": _as_text(TV_ALLOWED_SYMBOLS),
        "TV_ALLOWED_TIMEFRAMES": _as_text(tv_allowed_timeframes),
        "TV_ALLOWED_SOURCE_IPS": _as_text(tv_allowed_source_ips),
        "TV_POSITION_POLICY": _as_text(getattr(args, "tv_position_policy", TV_POSITION_POLICY)),
        "TV_SYMBOL_OVERRIDES": _as_text(tv_symbol_overrides),
        "ALERTS_ENABLED": _as_text(ALERTS_ENABLED),
        "ALERT_SMS_PROVIDER": _as_text(ALERT_SMS_PROVIDER),
        "ALERT_PHONE_TO": _as_text(ALERT_PHONE_TO),
        "ALERT_PHONE_FROM": _as_text(ALERT_PHONE_FROM),
        "TWILIO_ACCOUNT_SID": _as_text(TWILIO_ACCOUNT_SID),
        "TWILIO_AUTH_TOKEN": _as_text(TWILIO_AUTH_TOKEN),
        "MT5_ENABLED": _as_text(MT5_ENABLED),
        "MT5_LOGIN": _as_text(MT5_LOGIN),
        "MT5_PASSWORD": _as_text(MT5_PASSWORD),
        "MT5_SERVER": _as_text(MT5_SERVER),
        "MT5_TERMINAL_PATH": _as_text(MT5_TERMINAL_PATH),
        "MT5_ACCOUNT": _as_text(MT5_ACCOUNT),
        "MT5_DEFAULT_ACCOUNT": _as_text(MT5_DEFAULT_ACCOUNT),
        "MT5_ACCOUNT_PROFILES": _as_text(MT5_ACCOUNT_PROFILES),
        "MT5_ACCOUNTS": _as_text(MT5_ACCOUNTS),
        "MT5_SYMBOL": _as_text(getattr(args, "symbol", MT5_SYMBOL)),
        "MT5_STATE_FILE": _as_text(getattr(args, "state_file", MT5_STATE_FILE)),
    }
    return snapshot


def get_runtime_config_snapshot_path() -> Path:
    """Path used by the UI to read the live config from the running bot."""
    return Path(__file__).resolve().parents[1] / "deployment" / "env" / "ui-runtime-config.json"


def write_runtime_config_snapshot(snapshot: dict[str, str]) -> None:
    path = get_runtime_config_snapshot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(snapshot, indent=2, sort_keys=True) + "\n", encoding="utf-8")
