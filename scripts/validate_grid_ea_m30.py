from dataclasses import replace

from backtest_grid_ea_xauusd import Params, load_mt4_csv, run_backtest, summarize

df = load_mt4_csv("tests/history/XAUUSD30.csv")

best = Params(spec_min_confirm_pips_long=150, spec_min_confirm_pips_short=150,
              bias_change_min_pips_long=10, bias_change_min_pips_short=10,
              stop_loss_pips=40, take_profit_pips=220, break_even_trigger_pips=20,
              trailing_stop_pips=5, second_entry_trigger_pips=50, second_entry_trail_trigger_pips=30)


def run(label, p):
    trades, final_balance = run_backtest(df, p)
    r = summarize(trades, p.initial_balance, final_balance)
    print(f"{label}: trades={r['num_trades']} net={r['net_profit']:.2f} pf={r['profit_factor']:.3f} "
          f"win%={r['win_rate']*100:.1f} final_balance={r['final_balance']:.2f}")
    return r


print("--- Compounding (original sweep) vs fixed-lot sanity check ---")
run("best (compounding 0.02/1000)", best)
run("best (fixed 0.10 lot, no compounding)", replace(best, fixed_lot=0.10))
run("baseline defaults (fixed 0.10 lot)", replace(Params(), fixed_lot=0.10))

print("\n--- Joint check: does the grid 2nd-entry actually help once it can fire (SL > trigger)? ---")
for sl in [40, 60, 80]:
    for trig in [20, 30, 50]:
        if trig >= sl:
            continue  # 2nd entry would never fire - skip (not a real grid test)
        p = replace(best, stop_loss_pips=sl, second_entry_trigger_pips=trig, fixed_lot=0.10)
        run(f"SL={sl} 2ndTrig={trig} (grid ACTIVE, fixed lot)", p)
    # also compare same SL with grid fully disabled
    p_off = replace(best, stop_loss_pips=sl, second_entry_trigger_pips=0, fixed_lot=0.10)
    run(f"SL={sl} grid OFF (fixed lot)", p_off)
