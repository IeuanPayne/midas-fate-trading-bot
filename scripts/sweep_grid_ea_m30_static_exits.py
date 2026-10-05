"""Fully reliable sweep: static SL/TP only (no break-even, no trailing, no 2nd
entry) - the only exit mechanism OHLC bars can validate with full confidence,
since a fixed level checked against bar High/Low has no intrabar path
ambiguity. Confirmed against the user's real MT4 result (PF 0.91) lining up
with this tool's own static-exit numbers (PF 0.89-1.00), unlike the earlier
trailing-stop sweep which diverged wildly (see repo memory for the full story).
"""
from __future__ import annotations

import csv
from dataclasses import replace

from backtest_grid_ea_xauusd import Params, load_mt4_csv, run_backtest, summarize

CSV_PATH = "tests/history/XAUUSD30.csv"
MIN_TRADES = 30

df = load_mt4_csv(CSV_PATH)
log_rows = []

# No break-even, no trailing, no 2nd entry - every remaining lever here is a
# static level checkable from OHLC bars with full confidence.
STATIC_EXITS = dict(break_even_trigger_pips=0.0, use_trailing_stop=False, trailing_stop_pips=0.0,
                     second_entry_trigger_pips=0.0)


def score(r: dict) -> float:
    return r["profit_factor"] if r["num_trades"] >= MIN_TRADES else -1.0


def evaluate(p: Params, label: str) -> dict:
    trades, final_balance = run_backtest(df, p)
    r = summarize(trades, p.initial_balance, final_balance)
    r["label"] = label
    print(f"  {label}: trades={r['num_trades']:5d} net={r['net_profit']:9.2f} "
          f"pf={r['profit_factor']:.3f} win%={r['win_rate']*100:5.1f}")
    log_rows.append(r)
    return r


class Stage:
    def __init__(self, values, build):
        self.values = values
        self.build = build


def sweep_stage(base: Params, stage_name: str, stage: Stage) -> Params:
    print(f"\n=== {stage_name} ===")
    best_p, best_score = base, -1.0
    for value in stage.values:
        p = stage.build(base, value)
        r = evaluate(p, f"{stage_name}={value}")
        s = score(r)
        if s > best_score:
            best_p, best_score = p, s
    print(f"  -> best gives pf={best_score:.3f}")
    return best_p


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
        [40, 60, 80, 100, 120, 150, 200],
        lambda b, v: replace(b, stop_loss_pips=v),
    )),
    ("TakeProfitPips", Stage(
        [60, 80, 100, 130, 160, 200, 250, 300],
        lambda b, v: replace(b, take_profit_pips=v),
    )),
]

base = replace(Params(), **STATIC_EXITS)
print("Baseline (EA defaults, trailing/BE/2nd-entry fully disabled):")
evaluate(base, "baseline")

for name, stage in stages:
    base = sweep_stage(base, name, stage)

print("\n=== FINAL (fully static exits - no break-even/trailing/2nd-entry) ===")
print(base)
evaluate(base, "final")

with open("backtest_grid_ea_m30_static_exit_sweep_log.csv", "w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["label", "num_trades", "net_profit", "win_rate", "profit_factor", "final_balance"])
    for r in log_rows:
        writer.writerow([r["label"], r["num_trades"], round(r["net_profit"], 2),
                          round(r["win_rate"], 4), round(r["profit_factor"], 4), round(r["final_balance"], 2)])
print("\nFull log written to backtest_grid_ea_m30_static_exit_sweep_log.csv")
