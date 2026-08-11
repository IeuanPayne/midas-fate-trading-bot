from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any, Callable

from loguru import logger

from . import config
from .config import MT5_COPY_MASTER_ACCOUNT, MT5_COPY_POLL_SECONDS, MT5_COPY_SYNC_CLOSE, MT5_COPY_SYNC_SLTP, PIP_SIZE
from .mt5_connector import MT5Connector, MT5Position
from .state_store import TradingStateStore


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _profile_key(profile: dict[str, Any]) -> str:
    return str(profile.get("account") or "").strip()


def _safe_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().lower() in {"1", "true", "yes", "on"}
    if isinstance(value, (int, float)):
        return bool(value)
    return default


def _safe_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _as_symbol_set(value: Any) -> set[str]:
    if isinstance(value, str):
        items = [item.strip().upper() for item in value.split(",") if item.strip()]
        return set(items)
    if isinstance(value, (list, tuple, set)):
        return {str(item).strip().upper() for item in value if str(item).strip()}
    return set()


def _as_magic_set(value: Any) -> set[int]:
    if isinstance(value, str):
        parts = [item.strip() for item in value.split(",") if item.strip()]
    elif isinstance(value, (list, tuple, set)):
        parts = [str(item).strip() for item in value if str(item).strip()]
    else:
        parts = []

    parsed: set[int] = set()
    for part in parts:
        try:
            parsed.add(int(part))
        except ValueError:
            continue
    return parsed


def _matches_comment_filter(position: MT5Position, comment_filter: Any) -> bool:
    if comment_filter is None or comment_filter == "":
        return True
    comment = str(position.comment or "")
    if isinstance(comment_filter, str):
        return comment_filter in comment
    if isinstance(comment_filter, (list, tuple, set)):
        return any(str(item) in comment for item in comment_filter)
    return True


def _relation_state_key(master_account_key: str) -> str:
    return f"mt5_copy_relations:{master_account_key}"


def _sync_state_key(master_account_key: str) -> str:
    return f"mt5_copy_sync_state:{master_account_key}"


def _relation_id(master_account_key: str, follower_account_key: str, master_ticket: int) -> str:
    return f"{master_account_key}:{master_ticket}:{follower_account_key}"


def _load_relations(state_store: TradingStateStore, master_account_key: str) -> dict[str, dict[str, Any]]:
    return state_store.get_runtime_state(_relation_state_key(master_account_key), default={}) or {}


def _save_relations(state_store: TradingStateStore, master_account_key: str, relations: dict[str, dict[str, Any]]) -> None:
    state_store.set_runtime_state(_relation_state_key(master_account_key), relations)


def _build_relation(
    *,
    master_account_key: str,
    follower_account_key: str,
    master_position: MT5Position,
    follower_symbol: str,
    follower_ticket: int,
    follower_volume: float,
) -> dict[str, Any]:
    now = _now_iso()
    return {
        "relation_id": _relation_id(master_account_key, follower_account_key, master_position.ticket),
        "source_account": master_account_key,
        "follower_account": follower_account_key,
        "master_ticket": int(master_position.ticket),
        "follower_ticket": int(follower_ticket),
        "symbol": master_position.symbol,
        "follower_symbol": follower_symbol,
        "side": master_position.side,
        "master_magic": int(master_position.magic),
        "follower_magic": int(master_position.magic),
        "master_volume_open": float(master_position.volume),
        "follower_volume_open": float(follower_volume),
        "master_sl": float(master_position.sl),
        "master_tp": float(master_position.tp),
        "status": "open",
        "created_at": now,
        "updated_at": now,
    }


def _mapped_symbol(master_symbol: str, follower_profile: dict[str, Any]) -> str:
    symbol_map = follower_profile.get("symbol_map")
    if isinstance(symbol_map, dict):
        mapped = symbol_map.get(master_symbol)
        if mapped:
            return str(mapped)
    return master_symbol


def _filter_master_positions(master_positions: list[MT5Position], master_profile: dict[str, Any]) -> list[MT5Position]:
    allowed_symbols = _as_symbol_set(master_profile.get("allowed_symbols"))
    magic_filter = _as_magic_set(master_profile.get("magic_filter"))
    copy_manual_trades = _safe_bool(master_profile.get("copy_manual_trades"), True)
    comment_filter = master_profile.get("comment_filter")

    filtered: list[MT5Position] = []
    for position in master_positions:
        if allowed_symbols and position.symbol.upper() not in allowed_symbols:
            continue
        if magic_filter and int(position.magic) not in magic_filter:
            continue
        if not copy_manual_trades and int(position.magic) == 0:
            continue
        if not _matches_comment_filter(position, comment_filter):
            continue
        filtered.append(position)
    return filtered


def _master_sl_pips(position: MT5Position, pip_size: float) -> float:
    if pip_size <= 0 or position.sl <= 0:
        return 0.0
    return abs(position.price_open - position.sl) / pip_size


def _resolve_follower_volume(
    *,
    master_connector: MT5Connector,
    follower_connector: MT5Connector,
    master_position: MT5Position,
    follower_profile: dict[str, Any],
    follower_symbol: str,
    pip_size: float,
) -> float:
    risk_mode = str(follower_profile.get("risk_mode") or "").strip().lower()
    fixed_lot = _safe_float(follower_profile.get("fixed_lot"), 0.0)
    multiplier = _safe_float(follower_profile.get("multiplier"), 1.0)

    if risk_mode == "fixed_lot" or fixed_lot > 0:
        return float(follower_connector.normalize_volume(follower_symbol, fixed_lot))

    if risk_mode == "multiplier":
        return float(follower_connector.normalize_volume(follower_symbol, master_position.volume * max(multiplier, 0.0)))

    if risk_mode == "ratio_balance":
        master_balance = master_connector.get_account_balance()
        follower_balance = follower_connector.get_account_balance()
        if master_balance <= 0 or follower_balance <= 0:
            return 0.0
        scaled_volume = master_position.volume * (follower_balance / master_balance) * max(multiplier, 0.0)
        return float(follower_connector.normalize_volume(follower_symbol, scaled_volume))

    follower_balance = follower_connector.get_account_balance()
    if follower_balance <= 0:
        return 0.0
    risk_pct = _safe_float(follower_profile.get("risk_pct"), config.MT5_RISK_PCT)
    sl_pips = _master_sl_pips(master_position, pip_size)
    if sl_pips <= 0 or risk_pct <= 0:
        return 0.0
    risk_amount = follower_balance * (risk_pct / 100.0)
    return float(
        follower_connector.volume_from_risk_pips(
            symbol=follower_symbol,
            risk_amount=risk_amount,
            sl_pips=sl_pips,
            pip_size=pip_size,
        )
    )


def _infer_new_follower_position(
    *,
    before_tickets: set[int],
    after_positions: list[MT5Position],
    follower_symbol: str,
    side: str,
    magic: int,
) -> MT5Position | None:
    new_positions = [position for position in after_positions if position.ticket not in before_tickets]
    if new_positions:
        return max(new_positions, key=lambda position: position.ticket)

    matching = [
        position
        for position in after_positions
        if position.symbol == follower_symbol and position.side == side and int(position.magic) == int(magic)
    ]
    if matching:
        return max(matching, key=lambda position: position.ticket)
    return None


def sync_copy_cycle(
    *,
    master_connector: MT5Connector,
    follower_connectors: dict[str, MT5Connector],
    state_store: TradingStateStore,
    master_profile: dict[str, Any],
    follower_profiles: list[dict[str, Any]],
    pip_size: float = PIP_SIZE,
    sync_sltp: bool = MT5_COPY_SYNC_SLTP,
    sync_close: bool = MT5_COPY_SYNC_CLOSE,
) -> dict[str, int]:
    master_account_key = _profile_key(master_profile)
    relations = _load_relations(state_store, master_account_key)
    follower_by_key = {_profile_key(profile): profile for profile in follower_profiles}
    master_positions = _filter_master_positions(master_connector.get_open_positions(), master_profile)
    active_master_tickets = {int(position.ticket) for position in master_positions}
    stats = {"opened": 0, "modified": 0, "closed": 0, "skipped": 0}
    now = _now_iso()

    for master_position in master_positions:
        for follower_profile in follower_profiles:
            follower_account_key = _profile_key(follower_profile)
            if not follower_account_key:
                continue
            if not _safe_bool(follower_profile.get("enabled"), True):
                continue
            follower_connector = follower_connectors.get(follower_account_key)
            if follower_connector is None:
                continue

            relation_key = _relation_id(master_account_key, follower_account_key, master_position.ticket)
            relation = relations.get(relation_key)
            follower_symbol = _mapped_symbol(master_position.symbol, follower_profile)
            follower_sync_sl = _safe_bool(follower_profile.get("sync_sl"), True)
            follower_sync_tp = _safe_bool(follower_profile.get("sync_tp"), True)

            if relation and str(relation.get("status") or "") == "open":
                if sync_sltp and (follower_sync_sl or follower_sync_tp):
                    follower_position = follower_connector.get_position_by_ticket(int(relation.get("follower_ticket", 0) or 0))
                    if follower_position is None:
                        relation["status"] = "desynced"
                        relation["updated_at"] = now
                        relations[relation_key] = relation
                        logger.warning(
                            "MT5 copy relation desynced: master_account={} follower_account={} master_ticket={} follower_ticket={}",
                            master_account_key,
                            follower_account_key,
                            master_position.ticket,
                            relation.get("follower_ticket", 0),
                        )
                        continue

                    desired_sl = float(master_position.sl) if follower_sync_sl else float(follower_position.sl)
                    desired_tp = float(master_position.tp) if follower_sync_tp else float(follower_position.tp)
                    if abs(desired_sl - float(follower_position.sl)) > 1e-9 or abs(desired_tp - float(follower_position.tp)) > 1e-9:
                        follower_connector.modify_position_sltp(
                            follower_symbol,
                            follower_position,
                            sl=desired_sl,
                            tp=desired_tp,
                        )
                        relation["master_sl"] = float(master_position.sl)
                        relation["master_tp"] = float(master_position.tp)
                        relation["updated_at"] = now
                        relations[relation_key] = relation
                        stats["modified"] += 1
                        logger.info(
                            "MT5 copy SL/TP sync: master_account={} follower_account={} master_ticket={} follower_ticket={} sl={} tp={}",
                            master_account_key,
                            follower_account_key,
                            master_position.ticket,
                            follower_position.ticket,
                            desired_sl,
                            desired_tp,
                        )
                continue

            follower_position_size = _resolve_follower_volume(
                master_connector=master_connector,
                follower_connector=follower_connector,
                master_position=master_position,
                follower_profile=follower_profile,
                follower_symbol=follower_symbol,
                pip_size=_safe_float(follower_profile.get("pip_size"), pip_size),
            )
            if follower_position_size <= 0:
                stats["skipped"] += 1
                logger.warning(
                    "MT5 copy skipped follower open due to zero volume: master_account={} follower_account={} master_ticket={} symbol={} risk_mode={}",
                    master_account_key,
                    follower_account_key,
                    master_position.ticket,
                    follower_symbol,
                    str(follower_profile.get("risk_mode") or "risk_pct"),
                )
                continue

            before_positions = follower_connector.get_open_positions(symbol=follower_symbol)
            before_tickets = {position.ticket for position in before_positions}
            response = follower_connector.place_market_order(
                symbol=follower_symbol,
                side=master_position.side,
                volume=follower_position_size,
                sl=float(master_position.sl),
                tp=float(master_position.tp),
                comment=f"copy:{master_account_key}:{master_position.ticket}",
                magic=int(master_position.magic),
            )
            after_positions = follower_connector.get_open_positions(symbol=follower_symbol)
            follower_position = _infer_new_follower_position(
                before_tickets=before_tickets,
                after_positions=after_positions,
                follower_symbol=follower_symbol,
                side=master_position.side,
                magic=int(master_position.magic),
            )
            follower_ticket = int(
                follower_position.ticket
                if follower_position is not None
                else response.get("order") or response.get("deal") or 0
            )

            relation = _build_relation(
                master_account_key=master_account_key,
                follower_account_key=follower_account_key,
                master_position=master_position,
                follower_symbol=follower_symbol,
                follower_ticket=follower_ticket,
                follower_volume=float(follower_position_size),
            )
            relations[relation_key] = relation
            stats["opened"] += 1
            logger.info(
                "MT5 copy opened follower trade: master_account={} follower_account={} master_ticket={} follower_ticket={} symbol={} side={} master_volume={} follower_volume={} risk_mode={}",
                master_account_key,
                follower_account_key,
                master_position.ticket,
                follower_ticket,
                follower_symbol,
                master_position.side,
                master_position.volume,
                follower_position_size,
                str(follower_profile.get("risk_mode") or "risk_pct"),
            )

    if sync_close:
        for relation_key, relation in list(relations.items()):
            if str(relation.get("status") or "") != "open":
                continue
            master_ticket = int(relation.get("master_ticket", 0) or 0)
            if master_ticket in active_master_tickets:
                continue

            follower_account_key = str(relation.get("follower_account") or "")
            follower_profile = follower_by_key.get(follower_account_key)
            if follower_profile is None:
                relation["status"] = "orphaned"
                relation["updated_at"] = now
                relations[relation_key] = relation
                continue

            if not _safe_bool(follower_profile.get("sync_close"), True):
                relation["status"] = "master_closed"
                relation["updated_at"] = now
                relations[relation_key] = relation
                continue

            follower_connector = follower_connectors.get(follower_account_key)
            if follower_connector is None:
                continue

            follower_symbol = str(relation.get("follower_symbol") or relation.get("symbol") or "")
            follower_ticket = int(relation.get("follower_ticket", 0) or 0)
            follower_position = follower_connector.get_position_by_ticket(follower_ticket)
            if follower_position is not None:
                follower_connector.close_position(
                    follower_symbol or follower_position.symbol,
                    follower_position,
                    comment=f"copy-close:{master_account_key}:{master_ticket}",
                )
                stats["closed"] += 1
                logger.info(
                    "MT5 copy closed follower trade: master_account={} follower_account={} master_ticket={} follower_ticket={}",
                    master_account_key,
                    follower_account_key,
                    master_ticket,
                    follower_ticket,
                )
            relation["status"] = "closed"
            relation["closed_at"] = now
            relation["updated_at"] = now
            relations[relation_key] = relation

    _save_relations(state_store, master_account_key, relations)
    state_store.set_runtime_state(
        _sync_state_key(master_account_key),
        {
            "last_reconcile_at": now,
            "open_master_tickets": sorted(active_master_tickets),
        },
    )
    return stats


def run_mt5_copy_service(
    *,
    connector_factory: Callable[[dict[str, Any], int], MT5Connector],
    state_file: str,
    master_account_name: str = MT5_COPY_MASTER_ACCOUNT,
    poll_seconds: float = MT5_COPY_POLL_SECONDS,
    pip_size: float = PIP_SIZE,
    sync_sltp: bool = MT5_COPY_SYNC_SLTP,
    sync_close: bool = MT5_COPY_SYNC_CLOSE,
) -> None:
    state_store = TradingStateStore(state_file)
    master_profile, follower_profiles = config.resolve_mt5_copy_profiles(master_account_name)
    master_account_key = _profile_key(master_profile)
    follower_keys = [_profile_key(profile) for profile in follower_profiles]

    logger.info(
        "MT5 copy startup config: master_account={} follower_accounts={} poll_seconds={} sync_sltp={} sync_close={}",
        master_account_key,
        follower_keys,
        poll_seconds,
        sync_sltp,
        sync_close,
    )

    while True:
        master_connector = connector_factory(master_profile, int(master_profile.get("magic") or 0))
        follower_connectors: dict[str, MT5Connector] = {}
        try:
            master_connector.connect()
            for follower_profile in follower_profiles:
                follower_key = _profile_key(follower_profile)
                follower_connector = connector_factory(follower_profile, int(follower_profile.get("magic") or 0))
                follower_connector.connect()
                follower_connectors[follower_key] = follower_connector

            stats = sync_copy_cycle(
                master_connector=master_connector,
                follower_connectors=follower_connectors,
                state_store=state_store,
                master_profile=master_profile,
                follower_profiles=follower_profiles,
                pip_size=pip_size,
                sync_sltp=sync_sltp,
                sync_close=sync_close,
            )
            logger.info(
                "MT5 copy cycle complete: master_account={} followers={} opened={} modified={} closed={} skipped={}",
                master_account_key,
                len(follower_profiles),
                stats["opened"],
                stats["modified"],
                stats["closed"],
                stats["skipped"],
            )
        except Exception as exc:
            logger.exception("MT5 copy cycle failed: {}", exc)
            state_store.log_error(
                source="mt5-copy",
                category="copy_cycle",
                message=str(exc),
                details={"master_account": master_account_key},
            )
        finally:
            master_connector.shutdown()
            for connector in follower_connectors.values():
                connector.shutdown()
        time.sleep(max(1.0, float(poll_seconds)))