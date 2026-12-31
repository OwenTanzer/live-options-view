# Trying the fixes, and backtesting them — down-fade + narrowing

2026-11-28, Cian's order: try the fixes, and backtest them; and for
all future fixes, audit the logs and skills first to purge superfluous
rules and rules that cancel each other out (recorded as a standing
rule in AGENTS.md).

## Fix candidate 5 — the down-fade rule (from the derived-bars patterns)

The derived-bars pattern work found a real descriptive pattern: after
a >2σ DOWN bar, the next bar reverses 55–59% (mean next return
+0.017pp at 5m rising to +0.186pp at 60m); the UP side does not fade.
This tested it as a predictor under the strict harness.

**Design (past-only throughout).** Signal: the last completed H-bar's
return r[k] < −2σ, where σ is the trailing-30-day std of that coin's
own H-bar returns over bars strictly before bar k (bar-count window,
NaN-aware). Prediction: +m, m the mean next-bar return after
down-fires fitted on train. Target: the next bar's return. Train =
October 2026 first, then May–October 2026 (long train). Test = FINAL
(Nov 1–11) and FINAL2 (Nov 11–28), both legs, on the fired rows only.
Negative control: the UP side (predict down after a >2σ up bar).

**Why the long train matters.** With m fitted on October only, its
sign FLIPS at 15m (−0.0624pp) and 30m (−0.0922pp) — October was a
falling market, so the mean after down bars was negative there, and
the November test then scores 44–50% (the prediction has the wrong
sign). Fitting m on May–October stabilises the sign (all m_down
positive: 5m +0.0229, 15m +0.0332, 30m +0.0591, 45m +0.0873,
60m +0.2247pp). A single-month fit of a near-zero mean is not a
stable rule; the long train is the fix for that instability.

**Results (long-train m, FINAL / FINAL2 direction, MAE vs zero):**

| H | FINAL down (all) | FINAL2 down (all) | Verdict |
|---|---|---|---|
| 5m | 55.42%, MAE +0.56% | 51.58%, MAE +0.06% | PASSES both legs, thin MAE |
| 15m | 54.93%, MAE +0.45% | 53.78%, MAE +0.29% | PASSES both legs |
| 30m | 48.93%, MAE −0.34% | 50.07%, MAE −0.18% | FAILS |
| 45m | **63.67%, MAE +2.4%** | **62.98%, MAE +2.26%** | **PASSES both legs, strongly** |
| 60m | 49.65%, MAE −2.25% | 46.0%, MAE −3.83% | FAILS |

Liquid-only (the 20 C1+C4-kept coins) agrees at every horizon.
Coverage ~2–3% of bars. The UP side fails everywhere in the
long-train run (direction 40–55%, MAE negative) — the asymmetry is
real, and the negative control confirms it.

**Third-window check (September, m fitted on August):** the 45m
down-fade holds — 58.96% direction (n=597), MAE +1.6%; liquid
58.91% (n=494). The 15m holds too (57.38%, MAE +0.3%, n=1,795)
and the 5m holds (52.92%, MAE +0.2%, n=5,435). So the 45m
down-fade passes on THREE windows (FINAL, FINAL2, September), and
the 5m/15m pass on three windows as well. Pooled across the three
windows the 45m direction is ~61.5% on n≈1,339 — about 8 standard
errors above 50%.

**Verdict: the down-fade is a genuine new selective rule at 5m,
15m and 45m — NOT a fix to the chain sums.** It does not repair the
chain-sum predictions (they still fail); it is a separate rule that
works where the chain sums do not. It is recorded as a rule and
wired into the pipeline (see below). Its predictions are small
(+0.02 to +0.09pp) and it fires on ~2–3% of bars — a real edge,
not a tradeable one (the 1.8% round-trip fee is ~20–90× larger).

## The fix that was applied — scope narrowing (live)

The chain-sum horizon predictions are no longer presented as
forecasts. Applied 2026-11-28 to `predict.py` and `run_pipeline.py`:

- `predict.py` (single-chain and batch) now carries
  `horizon_chain_sums_validated: false` plus a note in every output;
  the batch print labels the top chain sum "[NOT a validated
  prediction]". The chain-sum VALUES are unchanged (they are the
  backtest inputs and the research record) — only their presentation
  changed, so `verify.py`'s value checks are unaffected.
- `run_pipeline.py` now prints the step-1 C1+C4 calls as the
  validated predictions, states the chain-sum tops are not forecasts,
  and prints the down-fade calls from the latest derived bars
  (5/15/45m, past-only σ, long-train m).
- Pipeline re-run after the change: **22.90s total, 30s budget PASS**
  (under by 7.10s). The narrowing did not slow it.

## The standing audit rule (applied to this fix)

Before this fix was applied, the record was audited first: the
Methods/Log Book audit and the lessons/Patterns audit (both
2026-11-28) found the duplicates, contradictions and stale rules,
and the condensation was applied (new Methods entry "Crypto
Prediction Method", weights.json 53-feature label corrected,
MEMORY.md May-8 premise and 45m wording corrected, C6 resolved:
OLS_pat FINAL2 52.38% is authoritative — three harness runs agree —
and the 52.16% figure is a round-3 refit artefact; pooled 52.48%,
not 52.33%). Still pending from those audits: the duplicate
chain-backtest Log Book entry (needs Cian's confirmation to delete),
the lessons file bump to v12, the Crypto Patterns page amendments,
and the Polymarket / Computational Linguistics / Market Research
Report method-page corrections. Those land next; the audit-purge
now runs before every future fix, per Cian's standing order.

## Files

- `predictor/test_fade_fix.py`, `predictor/test_fade_fix_20261128.json`
  (October-fit m — sign flips at 15m/30m)
- `predictor/test_fade_fix_longtrain.py`,
  `predictor/test_fade_fix_longtrain_20261128.json` (May–October m)
- `predictor/verify_fade_sept.py`,
  `predictor/verify_fade_sept_20261128.json` (September third window)
- `predictor/predict.py` (narrowing flag), `predictor/run_pipeline.py`
  (narrowing + down-fade calls)
- `~/workspace/research/derived-patterns-2026-11-28.md` (the pattern
  this fix came from)
