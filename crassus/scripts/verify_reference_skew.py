"""Exercise the reference strategies without a runner or order execution."""
from datetime import datetime, timezone

from verify_oi_skew import FLAT_ROWS, SKEWED_BULLISH_ROWS, fresh_quote, make_ctx
from verify_put_call_ratio import make_ctx as pcr_context
from crassus.replay import reset_strategy_state
from crassus.strategies import max_pain, oi_skew, put_call_ratio
from crassus.strategy import get


def context(root, rows, timestamp, widened=False):
    board = []
    for row in rows:
        strike = row["Strike"]
        if widened:
            strike = 400 + (strike - 400) * 3
        symbol = f"{root}240101{row['OptionSymbol'][9]}{round(strike * 1000):08d}"
        board.append(dict(row, Strike=strike, OptionSymbol=symbol))
    quotes = {r["OptionSymbol"]: fresh_quote(r["OptionSymbol"]) for r in board}
    return make_ctx(rows=board, timestamp=timestamp, quote_map=quotes)


ADAPTIVE = ("IBIT", "SLV", "DRAM")
for root, name in (("SPY", "oi_skew_spy"), ("IBIT", "oi_skew_ibit_adaptive"),
                   ("SLV", "oi_skew_slv_adaptive"), ("DRAM", "oi_skew_dram_adaptive")):
    decide = get(name)
    reset_strategy_state(name)
    anchor = decide(context(root, FLAT_ROWS, "2024-01-01T15:00:00Z", root in ADAPTIVE))
    assert anchor.action == "no_trade" and anchor.metadata["imbalance_ratio"] == 0
    changed = context(root, SKEWED_BULLISH_ROWS, "2024-01-01T15:01:00Z", root in ADAPTIVE)
    partial = [*SKEWED_BULLISH_ROWS]
    partial[5] = dict(partial[5], OpenInterest=None)
    rejected = decide(context(root, partial, "2024-01-01T15:01:00Z", root in ADAPTIVE))
    assert rejected.action == "no_trade" and "Incomplete open interest" in rejected.reason
    # The complete board at that same timestamp must remain eligible.
    entry = decide(changed)
    assert entry.action == "buy" and entry.symbol.startswith(root) and entry.quantity == 1
    assert entry.strategy_id == name and entry.metadata["band_strikes"] == 5
    assert decide(changed).action == "no_trade"
    assert decide(context("QQQ", FLAT_ROWS, "2024-01-01T15:02:00Z")).action == "no_trade"
    thin = decide(context(root, FLAT_ROWS[:2], "2024-01-01T15:03:00Z"))
    assert thin.action == "no_trade"
    print(root, "anchor, drift, exact contract, repeat, mismatched board and thin book passed")


# Reviewer's half-dollar ladder. Only in-window counts can veto skew.
rows = [{"Strike": k, "Type": side, "OpenInterest": 10,
         "OptionSymbol": f"QQQ240101{side[0].upper()}{int(k * 1000):08d}"}
        for k in (25, 25.5, 26, 26.5, 27, 27.5) for side in ("call", "put")]
now = datetime(2024, 1, 1, 15, tzinfo=timezone.utc)
for index in (6, 7):
    for invalid in (None, "", False, -1, 0.5, float("nan"), float("inf"), 2**53):
        partial = list(rows)
        partial[index] = dict(rows[index], OpenInterest=invalid)
        ctx = pcr_context(rows=partial, underlying_price=26.5, now_et=now)
        assert put_call_ratio.compute_pcr(partial) is None
        assert max_pain._compute_max_pain(partial) == (None, 0)
        assert oi_skew._near_money_oi(ctx.snapshot, .02) is None
        assert oi_skew.reference_band(ctx.snapshot, "IBIT", {})[0] is None
        put_call_ratio._reset_state()
        d = put_call_ratio._decide(ctx)
        assert d.action == "no_trade" and "Incomplete open interest" in d.reason
        assert not put_call_ratio._tracker.snapshot() and put_call_ratio._last_recorded_snapshot is None
        tracker = oi_skew.SessionImbalanceTracker()
        d = oi_skew._decide_core(ctx, tracker)
        assert d.action == "no_trade" and tracker.session_start_imbalance is None
    assert put_call_ratio.compute_pcr(rows[:index] + rows[index+1:]) is None

rows[7]["OpenInterest"] = 0
assert put_call_ratio.compute_pcr(rows) == 5 / 6
assert max_pain._compute_max_pain(rows) == (26, 5)
snap = make_ctx(rows=rows, underlying_price=26.5).snapshot
assert oi_skew._near_money_oi(snap, .02) == (30, 20, 3)
assert oi_skew.reference_band(snap, "IBIT", {})[0] == (50, 40, 5)
rows[0]["OpenInterest"] = None
assert oi_skew.reference_band(snap, "IBIT", {})[0] == (50, 40, 5)
rows[2]["OpenInterest"] = None
assert oi_skew._near_money_oi(snap, .02) == (30, 20, 3)
assert oi_skew.reference_band(snap, "IBIT", {})[0] is None
print("Half-dollar coverage, trackers, zeros and independent window boundaries passed")


# A missing count cannot become a directional exit or seed the next session.
held = [{"sym": rows[6]["OptionSymbol"], "side": "buy", "qty": 1, "price": 1.0}]
ctx = pcr_context(rows=rows, underlying_price=26.5, now_et=now, trades=held)
for decide in (put_call_ratio._decide, max_pain._decide_core):
    d = decide(ctx)
    assert d.action == "no_trade" and "Incomplete open interest" in d.reason
rows[7]["OpenInterest"] = None
tracker = oi_skew.SessionImbalanceTracker()
assert tracker.observe("2023-12-31T15:00:00Z", 0.3)
d = oi_skew._decide_core(ctx, tracker)
assert d.action == "no_trade" and "Incomplete open interest" in d.reason
assert tracker.session_start_imbalance == 0.3
