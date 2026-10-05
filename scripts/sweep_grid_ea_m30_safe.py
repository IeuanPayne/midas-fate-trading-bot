"""Re-sweep restricted to parameters this tool can actually validate from OHLC
bars: entry-side filters (SpecMinConfirmPips/BiasChangeMinPips, which only
read already-closed bars) and SL/TP distances kept well above typical M30
XAUUSD bar noise (~$12 median range). Trailing/break-even are frozen at the
EA's own defaults - this tool cannot validate distances smaller than typical
intrabar noise (confirmed 2026-10-05, see repo memory).
"""
from __future__ import annotations

import csv
from dataclasses import replace

from backtest_grid_ea_xauusd import Params, load_mt4_csv, run_backtest, summarize

CSV_PATH = "tests/history/XAUUSD30.csv"
MIN_TRADES = 30

df = load_mt4_csv(CSV_PATH)
log_rows = []

# Frozen at EA defaults - NOT swept, since trailing/break-even distances this
# tight relative to bar noise can't be validated from OHLC bars (see memory).
FROZEN = dict(break_even_trigger_pips=50.0, use_trailing_stop=True, trailing_stop_pips=15.0,
              second_entry_trigger_pips=50.0, second_entry_trail_trigger_pips=90.0)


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
    # Kept well above the $12.30 median M30 bar range (>=80 pips=$8, most >=$12).
    ("StopLossPips(wide-only)", Stage(
        [80, 100, 120, 150, 200],
        lambda b, v: replace(b, stop_loss_pips=v),
    )),
    ("TakeProfitPips(wide-only)", Stage(
        [100, 130, 160, 200, 250, 300],
        lambda b, v: replace(b, take_profit_pips=v),
    )),
]

base = replace(Params(), **FROZEN)
print("Baseline (EA defaults, trailing/BE frozen):")
evaluate(base, "baseline")

for name, stage in stages:
    base = sweep_stage(base, name, stage)

print("\n=== FINAL (entry-side + wide SL/TP tuned, exits frozen at EA defaults) ===")
print(base)
evaluate(base, "final")

with open("backtest_grid_ea_m30_safe_sweep_log.csv", "w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["label", "num_trades", "net_profit", "win_rate", "profit_factor", "final_balance"])
    for r in log_rows:
        writer.writerow([r["label"], r["num_trades"], round(r["net_profit"], 2),
                          round(r["win_rate"], 4), round(r["profit_factor"], 4), round(r["final_balance"], 2)])
print("\nFull log written to backtest_grid_ea_m30_safe_sweep_log.csv")
