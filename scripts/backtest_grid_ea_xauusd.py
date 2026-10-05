"""Standalone Python replica of scripts/PB_EMA_MT4_EA_Grid.mq4's trading logic,
used to run parameter sweeps against exported MT4 history CSVs since MT4's own
Optimizer is unreliable (see repo memory: silently discards all passes as
"insignificant" on this user's build) and we have no terminal access here.

Bar-based approximation, not tick-accurate: touch/SL/TP fills are checked
against each bar's High/Low range rather than real intrabar tick sequencing,
and trailing-stop updates use the bar's close as the "current price" snapshot.
Good enough for RELATIVE comparison between parameter sets, not a guarantee of
live fill behavior.

Usage:
    .venv/bin/python scripts/backtest_grid_ea_xauusd.py single tests/history/XAUUSD30.csv
    .venv/bin/python scripts/backtest_grid_ea_xauusd.py sweep tests/history/XAUUSD30.csv
"""
from __future__ import annotations

import csv
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import pandas as pd

XAUUSD_CONTRACT_SIZE = 100.0  # oz per 1.0 lot - standard default, verify against your broker's spec


def load_mt4_csv(path: str) -> pd.DataFrame:
    """Parse MT4 History Center export (Date,Time,O,H,L,C,Volume, no header, CRLF)."""
    rows = []
    raw = Path(path).read_bytes()
    for line in raw.split(b"\r\n"):
        line = line.strip()
        if not line:
            continue
        parts = line.decode().split(",")
        if len(parts) != 7:
            continue  # drop malformed/truncated rows (e.g. a cut-off final export line)
        date, time, o, h, l, c, v = parts
        rows.append((date + " " + time, float(o), float(h), float(l), float(c), int(v)))
    df = pd.DataFrame(rows, columns=["timestamp", "open", "high", "low", "close", "volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], format="%Y.%m.%d %H:%M")
    return df


def ema(values: np.ndarray, period: int) -> np.ndarray:
    """Matches MT4's iMA MODE_EMA: SMA-seeded, then standard EMA recursion."""
    out = np.full(len(values), np.nan)
    if len(values) < period:
        return out
    alpha = 2.0 / (period + 1)
    out[period - 1] = values[:period].mean()
    for i in range(period, len(values)):
        out[i] = values[i] * alpha + out[i - 1] * (1 - alpha)
    return out


@dataclass
class Params:
    anchor_ema_len: int = 200
    spec_min_confirm_pips_long: float = 50.0
    spec_min_confirm_pips_short: float = 50.0
    bias_change_min_pips_long: float = 40.0
    bias_change_min_pips_short: float = 40.0
    spec_pip_size: float = 0.1
    spec_entry_on_touch: bool = True
    spec_retest_expiry_bars: int = 0
    alert_cooldown_minutes: int = 15

    lot_per_1000_balance: float = 0.02
    fixed_lot: float = 0.0
    stop_loss_pips: float = 80.0
    take_profit_pips: float = 110.0
    break_even_trigger_pips: float = 50.0
    break_even_offset_pips: float = 4.0
    use_trailing_stop: bool = True
    trailing_stop_pips: float = 15.0

    second_entry_trigger_pips: float = 50.0
    second_entry_trail_trigger_pips: float = 90.0

    spread_pips: float = 3.0  # round-trip cost, deducted per trade - 30 points on a 2-digit XAUUSD quote

    min_lot: float = 0.01
    max_lot: float = 100.0
    lot_step: float = 0.01
    initial_balance: float = 1000.0


def calc_lot_size(p: Params, balance: float) -> float:
    lots = p.fixed_lot if p.fixed_lot > 0 else (balance / 1000.0) * p.lot_per_1000_balance
    if p.lot_step > 0:
        lots = np.floor(lots / p.lot_step) * p.lot_step
    return max(p.min_lot, min(p.max_lot, lots))


def run_backtest(df: pd.DataFrame, p: Params, entry_window: tuple | None = None) -> tuple[list[dict], float]:
    """entry_window: optional (start, end) np.datetime64/str bounds - indicators/state still
    warm up from bar 0, but NEW entries (first or second) only open inside this window, so a
    short recent period can be tested without the cold-start bias of a blank channel/arm state."""
    close = df["close"].to_numpy()
    high = df["high"].to_numpy()
    low = df["low"].to_numpy()
    ts = df["timestamp"].to_numpy()
    n = len(df)

    ema_high = ema(high, p.anchor_ema_len)
    ema_close = ema(close, p.anchor_ema_len)
    spec_top = np.maximum(ema_high, ema_close)
    spec_bot = np.minimum(ema_high, ema_close)

    confirm_long = p.spec_min_confirm_pips_long * p.spec_pip_size
    confirm_short = p.spec_min_confirm_pips_short * p.spec_pip_size
    bias_long = p.bias_change_min_pips_long * p.spec_pip_size
    bias_short = p.bias_change_min_pips_short * p.spec_pip_size
    be_offset = p.break_even_offset_pips * p.spec_pip_size
    trail_dist = p.trailing_stop_pips * p.spec_pip_size

    outer_state = "IN_CHANNEL"
    armed = "NONE"
    bars_since_arm = 0
    arm_generation = 0
    fired_generation = -1
    touch_fired_this_bar = False
    last_alert_time = None

    balance = p.initial_balance
    trades: list[dict] = []
    first_pos = None  # dict: side, entry, sl, tp, lots, idx
    second_pos = None
    second_entry_used = False

    first_valid = p.anchor_ema_len  # need ema_high/close[idx-1] valid, so idx-1 >= period-1

    spread_cost = p.spread_pips * p.spec_pip_size

    def close_position(pos, exit_price, idx, tag):
        nonlocal balance
        pnl = (exit_price - pos["entry"]) if pos["side"] == "buy" else (pos["entry"] - exit_price)
        pnl_dollars = (pnl - spread_cost) * pos["lots"] * XAUUSD_CONTRACT_SIZE
        balance += pnl_dollars
        trades.append({
            "side": pos["side"], "entry": pos["entry"], "exit": exit_price,
            "lots": pos["lots"], "pnl": pnl_dollars, "tag": tag,
            "entry_time": ts[pos["idx"]], "exit_time": ts[idx],
        })

    for idx in range(first_valid, n):
        prev = idx - 1
        # --- confirm the just-closed bar, mirroring ProcessConfirmedBar(shift=1) ---
        if prev >= p.anchor_ema_len - 1 and not np.isnan(spec_top[prev]):
            top, bot = spec_top[prev], spec_bot[prev]
            state = "IN_CHANNEL"
            if close[prev] > top + bias_long:
                state = "ABOVE"
            elif close[prev] < bot - bias_short:
                state = "BELOW"

            if state != "IN_CHANNEL" and state != outer_state:
                if outer_state == "BELOW" and state == "ABOVE":
                    armed, bars_since_arm, arm_generation = "PENDING_BULL", 0, arm_generation + 1
                elif outer_state == "ABOVE" and state == "BELOW":
                    armed, bars_since_arm, arm_generation = "PENDING_BEAR", 0, arm_generation + 1
                outer_state = state

            if armed == "PENDING_BULL":
                if bars_since_arm >= 1 and high[prev] >= top + confirm_long:
                    armed = "BULL"
                bars_since_arm += 1
            elif armed == "PENDING_BEAR":
                if bars_since_arm >= 1 and low[prev] <= bot - confirm_short:
                    armed = "BEAR"
                bars_since_arm += 1
            elif armed != "NONE":
                bars_since_arm += 1

            if p.spec_retest_expiry_bars > 0 and armed != "NONE" and bars_since_arm > p.spec_retest_expiry_bars:
                armed, bars_since_arm = "NONE", 0

            if touch_fired_this_bar:
                armed, bars_since_arm = "NONE", 0
            touch_fired_this_bar = False

        # --- manage + exit-check already-open positions using this bar's range ---
        # Trailing/break-even must ratchet off the bar's OWN favorable extreme (not
        # last bar's close) before the exit check runs, otherwise a position that
        # moves favorably then reverses within the SAME bar never gets caught by its
        # own trailing stop the way a real tick-by-tick tester would.
        for pos_name, trigger_dist in (("first_pos", p.break_even_trigger_pips * p.spec_pip_size),
                                       ("second_pos", p.second_entry_trail_trigger_pips * p.spec_pip_size)):
            pos = locals()[pos_name]
            if pos is None or pos["idx"] == idx:
                continue  # don't let a position exit on the same bar it was opened
            is_buy = pos["side"] == "buy"

            if trigger_dist > 0:
                fav_mark = high[idx] if is_buy else low[idx]
                favorable = (fav_mark - pos["entry"]) if is_buy else (pos["entry"] - fav_mark)
                if favorable >= trigger_dist:
                    if p.use_trailing_stop:
                        trail_sl = (fav_mark - trail_dist) if is_buy else (fav_mark + trail_dist)
                        desired = max(pos["entry"] + be_offset, trail_sl) if is_buy else min(pos["entry"] - be_offset, trail_sl)
                    else:
                        desired = pos["entry"] + be_offset if is_buy else pos["entry"] - be_offset
                    more_protective = desired > pos["sl"] if is_buy else desired < pos["sl"]
                    if more_protective:
                        pos["sl"] = desired

            if is_buy:
                if low[idx] <= pos["sl"]:
                    close_position(pos, pos["sl"], idx, "sl")
                    if pos_name == "first_pos":
                        first_pos = None
                    else:
                        second_pos = None
                    continue
                if high[idx] >= pos["tp"]:
                    close_position(pos, pos["tp"], idx, "tp")
                    if pos_name == "first_pos":
                        first_pos = None
                    else:
                        second_pos = None
            else:
                if high[idx] >= pos["sl"]:
                    close_position(pos, pos["sl"], idx, "sl")
                    if pos_name == "first_pos":
                        first_pos = None
                    else:
                        second_pos = None
                    continue
                if low[idx] <= pos["tp"]:
                    close_position(pos, pos["tp"], idx, "tp")
                    if pos_name == "first_pos":
                        first_pos = None
                    else:
                        second_pos = None

        if first_pos is None:
            second_pos = None  # parent gone - EA's magic-based guard can't have an orphaned 2nd entry
            second_entry_used = False

        # --- touch & fire: open a new first entry ---
        if not np.isnan(spec_top[idx]):
            t_top, t_bot = spec_top[idx], spec_bot[idx]
            in_cooldown = (p.alert_cooldown_minutes > 0 and last_alert_time is not None and
                           (ts[idx] - last_alert_time) < np.timedelta64(p.alert_cooldown_minutes, "m"))
            can_fire = not touch_fired_this_bar and not in_cooldown and fired_generation != arm_generation
            in_entry_window = entry_window is None or (entry_window[0] <= ts[idx] <= entry_window[1])

            if can_fire and first_pos is None and in_entry_window:
                side = None
                if armed == "BULL":
                    touched = low[idx] <= t_top
                    if touched and (p.spec_entry_on_touch or close[idx] >= t_top):
                        side = "buy"
                elif armed == "BEAR":
                    touched = high[idx] >= t_bot
                    if touched and (p.spec_entry_on_touch or close[idx] <= t_bot):
                        side = "sell"

                if side is not None:
                    touch_fired_this_bar = True
                    fired_generation = arm_generation
                    last_alert_time = ts[idx]
                    entry_price = t_top if side == "buy" else t_bot
                    lots = calc_lot_size(p, balance)
                    sl = entry_price - p.stop_loss_pips * p.spec_pip_size if side == "buy" else entry_price + p.stop_loss_pips * p.spec_pip_size
                    tp = entry_price + p.take_profit_pips * p.spec_pip_size if side == "buy" else entry_price - p.take_profit_pips * p.spec_pip_size
                    first_pos = {"side": side, "entry": entry_price, "sl": sl, "tp": tp, "lots": lots, "idx": idx}
                    second_entry_used = False
            elif armed in ("BULL", "BEAR") and not touch_fired_this_bar and not in_cooldown and fired_generation != arm_generation:
                # Still consume the generation/cooldown even while a position is already open,
                # matching PlaceTrade()'s early-return-but-FireSignal-already-marked-fired behavior.
                touched = (low[idx] <= t_top) if armed == "BULL" else (high[idx] >= t_bot)
                if touched:
                    touch_fired_this_bar = True
                    fired_generation = arm_generation
                    last_alert_time = ts[idx]

        # --- second entry trigger ---
        in_entry_window = entry_window is None or (entry_window[0] <= ts[idx] <= entry_window[1])
        if (p.second_entry_trigger_pips > 0 and first_pos is not None and second_pos is None and
                not second_entry_used and in_entry_window):
            trigger_dist = p.second_entry_trigger_pips * p.spec_pip_size
            adverse = (first_pos["entry"] - close[idx]) if first_pos["side"] == "buy" else (close[idx] - first_pos["entry"])
            if adverse >= trigger_dist:
                lots = calc_lot_size(p, balance)
                if lots > 0:
                    price = close[idx]
                    second_pos = {"side": first_pos["side"], "entry": price, "sl": first_pos["sl"],
                                  "tp": first_pos["tp"], "lots": lots, "idx": idx}
                    second_entry_used = True

    return trades, balance


def summarize(trades: list[dict], initial_balance: float, final_balance: float) -> dict:
    if not trades:
        return {"num_trades": 0, "net_profit": 0.0, "win_rate": 0.0, "profit_factor": float("nan"),
                "final_balance": final_balance}
    gross_profit = sum(t["pnl"] for t in trades if t["pnl"] > 0)
    gross_loss = -sum(t["pnl"] for t in trades if t["pnl"] < 0)
    wins = sum(1 for t in trades if t["pnl"] > 0)
    return {
        "num_trades": len(trades),
        "net_profit": final_balance - initial_balance,
        "win_rate": wins / len(trades),
        "profit_factor": (gross_profit / gross_loss) if gross_loss > 0 else float("inf"),
        "final_balance": final_balance,
    }


def run_single(csv_path: str, p: Params) -> dict:
    df = load_mt4_csv(csv_path)
    trades, final_balance = run_backtest(df, p)
    result = summarize(trades, p.initial_balance, final_balance)
    result["params"] = p
    return result


def run_sweep(csv_path: str, base: Params, grid: dict[str, list], output_csv: str) -> list[dict]:
    """Vary one or more fields of `base` at a time (coordinate sweep), keyed by field name -> values list."""
    df = load_mt4_csv(csv_path)
    results = []
    for field, values in grid.items():
        for value in values:
            p = replace(base, **{field: value})
            trades, final_balance = run_backtest(df, p)
            r = summarize(trades, p.initial_balance, final_balance)
            r["swept_field"] = field
            r["swept_value"] = value
            results.append(r)
            print(f"{field}={value}: trades={r['num_trades']} net={r['net_profit']:.2f} "
                  f"pf={r['profit_factor']:.3f} win%={r['win_rate']*100:.1f}")
    results.sort(key=lambda r: (r["profit_factor"] if r["num_trades"] >= 20 else -1), reverse=True)
    with open(output_csv, "w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["swept_field", "swept_value", "num_trades", "net_profit", "win_rate", "profit_factor", "final_balance"])
        for r in results:
            writer.writerow([r["swept_field"], r["swept_value"], r["num_trades"], round(r["net_profit"], 2),
                              round(r["win_rate"], 4), round(r["profit_factor"], 4), round(r["final_balance"], 2)])
    return results


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "single"
    path = sys.argv[2] if len(sys.argv) > 2 else "tests/history/XAUUSD30.csv"
    if mode == "single":
        res = run_single(path, Params())
        print(res)
    else:
        print("use the module's run_sweep() from a driver script")
