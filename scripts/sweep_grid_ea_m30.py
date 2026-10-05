"""Staged coordinate-descent parameter search for PB_EMA_MT4_EA_Grid.mq4 on
XAUUSD M30, using scripts/backtest_grid_ea_xauusd.py's simulator. Mirrors the
manual "vary one lever at a time" methodology from the earlier M5 Strategy
Tester sessions (see repo memory), since MT4's own Optimizer is unreliable.
"""
from __future__ import annotations

import csv
from dataclasses import replace

from backtest_grid_ea_xauusd import Params, load_mt4_csv, run_backtest, summarize

CSV_PATH = "tests/history/XAUUSD30.csv"
MIN_TRADES = 30  # ignore combos with too few trades to be a meaningful comparison over 21 years of data

df = load_mt4_csv(CSV_PATH)
log_rows = []


def score(r: dict) -> float:
    if r["num_trades"] < MIN_TRADES:
        return -1.0
    return r["profit_factor"]


def evaluate(p: Params, label: str) -> dict:
    trades, final_balance = run_backtest(df, p)
    r = summarize(trades, p.initial_balance, final_balance)
    r["label"] = label
    print(f"  {label}: trades={r['num_trades']:5d} net={r['net_profit']:9.2f} "
          f"pf={r['profit_factor']:.3f} win%={r['win_rate']*100:5.1f}")
    log_rows.append(r)
    return r


def sweep_stage(base: Params, stage_name: str, apply_fn) -> Params:
    print(f"\n=== {stage_name} ===")
    best_p, best_r, best_score = base, None, -1.0
    for value in apply_fn.values:
        p = apply_fn.build(base, value)
        r = evaluate(p, f"{stage_name}={value}")
        s = score(r)
        if s > best_score:
            best_p, best_r, best_score = p, r, s
    print(f"  -> best: {apply_fn.values} picked value giving pf={best_score:.3f}")
    return best_p


class Stage:
    def __init__(self, values, build):
        self.values = values
        self.build = build


stages = [
    ("SpecMinConfirmPips(long=short)", Stage(
        [30, 50, 70, 90, 110, 130, 150],
        lambda b, v: replace(b, spec_min_confirm_pips_long=v, spec_min_confirm_pips_short=v),
    )),
    ("BiasChangeMinPips(long=short)", Stage(
        [10, 20, 30, 40, 50, 70, 90],
        lambda b, v: replace(b, bias_change_min_pips_long=v, bias_change_min_pips_short=v),
    )),
    ("StopLossPips", Stage(
        [40, 60, 80, 100, 120, 150],
        lambda b, v: replace(b, stop_loss_pips=v),
    )),
    ("TakeProfitPips", Stage(
        [60, 80, 100, 110, 130, 150, 180, 220],
        lambda b, v: replace(b, take_profit_pips=v),
    )),
    ("BreakEvenTriggerPips", Stage(
        [20, 30, 40, 50, 70, 90],
        lambda b, v: replace(b, break_even_trigger_pips=v),
    )),
    ("TrailingStopPips(0=off)", Stage(
        [0, 5, 10, 15, 20, 30, 50],
        lambda b, v: replace(b, use_trailing_stop=(v > 0), trailing_stop_pips=(v if v > 0 else b.trailing_stop_pips)),
    )),
    ("SecondEntryTriggerPips(0=off)", Stage(
        [0, 20, 30, 50, 70, 100, 150],
        lambda b, v: replace(b, second_entry_trigger_pips=v),
    )),
    ("SecondEntryTrailTriggerPips", Stage(
        [30, 50, 70, 90, 120, 150],
        lambda b, v: replace(b, second_entry_trail_trigger_pips=v),
    )),
]

base = Params()
print("Baseline (EA defaults):")
evaluate(base, "baseline")

for name, stage in stages:
    base = sweep_stage(base, name, stage)

print("\n=== FINAL BEST PARAMS ===")
print(base)
final = evaluate(base, "final")

with open("backtest_grid_ea_m30_sweep_log.csv", "w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["label", "num_trades", "net_profit", "win_rate", "profit_factor", "final_balance"])
    for r in log_rows:
        writer.writerow([r["label"], r["num_trades"], round(r["net_profit"], 2),
                          round(r["win_rate"], 4), round(r["profit_factor"], 4), round(r["final_balance"], 2)])
print("\nFull log written to backtest_grid_ea_m30_sweep_log.csv")
