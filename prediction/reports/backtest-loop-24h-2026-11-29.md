# 24-hour backtest loop — final report

**Loop:** 2026-11-28 19:35 CST → 2026-11-29 19:35 CST (25 hourly cycles; last cycle ran 2026-11-30 01:05 UTC)
**Ordered by:** Cian, 2026-11-28 19:35 CST
**Compiled:** 2026-11-29 20:00 CST
**Sources:** `~/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/predictor/loop_24h/results/cycle_*.json` and `loop_24h/summary.md`; per-cycle Log Book entries verified by read-back.
**Harness (unchanged all loop):** past-only features, thresholds fitted on train only (October / May–October), both legs on held-out FINAL (Nov 1–11) and FINAL2 (Nov 11–28): plain-sign direction vs 50% AND MAE vs predicting no change. A variant counts only if it passes both legs on both windows.

## The answer, first

**Best verified accuracy at the end of the loop: unchanged from before the loop.**

| Rule | Direction FINAL / FINAL2 | MAE vs zero | Coverage |
|---|---|---|---|
| Selective F7 (best single rule) | 66.25% / 63.85% | beats zero both windows | ~1.3% of bars |
| Down-fade 2σ/30d, 45m | 63.67% / 62.98% | +2.4% / +2.26% | ~2–3% |
| Down-fade 2σ/30d, 5m | 55.42% / 51.58% | +0.56% / +0.06% | ~2–3% |
| Down-fade 2σ/30d, 15m | 54.93% / 53.78% | +0.45% / +0.29% | ~2–3% |
| Step-1 C1+C4, 1-min (broadest verified) | 54.53% / 54.55% | beats zero both windows | 20 coins, all minutes |
| Full-coverage 1-min (ungated step-1) | 52.8% | — | all coins, all minutes |

**Derived 1-hour timeframe: no verified rule.** Every 60m variant failed both legs.

**Fixes applied during the loop: none.** 23 variants tested, 0 passed, 9 refuted, 14 no gain. The verified set from 2026-11-28 stands exactly as it was.

## Tally

- 25 cycles: 23 variants tested (cycles 1–8, 10–24), 2 queue-exhausted (cycles 9 and 25 — no variant invented, no refuted variant re-run, per loop rules).
- **9 REFUTED** — A, B, D, G, P, T, V, AC, AE.
- **14 NO GAIN** — C, H, I, J, L, N, R, K, U, X, Z, AB, AG, AI.
- **0 PASSED.**

## Refuted variants (what failed and how)

| Cycle | Variant | Result (FINAL / FINAL2) | Why it died |
|---|---|---|---|
| 1 | A — derived-5m calibration | SIGNOLS 49.82%, OLS 49.63%; MAE 0.2059 vs zero 0.2058 | Calibration only ties zero by shrinking predictions to ~nothing; direction below 50%. Chain-sum 5m lead closed. |
| 2 | B — C1+C4 at 60m | 51.13% / 51.88% dir; MAE −0.31% / −0.09% vs zero | Direction clears 50% but MAE loses to no-change on both windows. Direct 60m ridge carries no signal; the gate cannot rescue it. |
| 4 | D — board-reversal skip on step-1 | C1C4+no-reversal 54.25% / 50.76%; FINAL2 MAE leg lost | Throws away ~43% of calls for no benefit; on FINAL2 it hurts both ungated and gated calls. Board reversals are noise. |
| 5 | G — 60m continuation after 2-bar run | 46.27% / 48.04% dir; MAE worse than zero all cuts | Train mean already ~zero (8,311 runs, +0.0133pp). Two same-sign hourly bars do not carry continuation; the next bar reverts more often. |
| 10 | P — C1+C4 at 5m | 50.59% / 50.67% dir; MAE +0.04% / +0.11% (ties) | Gate lifts direction over ungated (49.36%→50.67% FINAL2) but the ungated model is at chance — no signal to rescue. |
| 15 | T — C1+C4 gated by board magnitude (\|boardR\| ≥ 0.05 / 0.10pp) | 52.82% / 51.51% (0.05); 51.93% / 51.25% (0.10); MAE leg breaks on FINAL at both | Direction falls everywhere vs baseline; coverage −46%/−74% for a strictly worse rule. The board's size carries no signal; the quiet minutes score better. |
| 17 | V — C1+C4 at 15m | 49.5% / 49.36% dir; MAE −0.05% / +0.05% | Below chance on both windows; the gate makes direction *worse* than ungated (50.49%→49.5% FINAL). Worst of the transfer series. |
| 20 | AC — C1+C4 at 30m | 48.57% / 52.30% dir; FINAL MAE −0.15% vs zero | FINAL fails both legs (below a coin flip); FINAL2 marginal pass far below the 1-min rule. Gate hurts direction on FINAL vs ungated (50.28%→48.57%). |
| 22 | AE — C1+C4 strongest calls only (\|pred\| ≥ 0.05pp) | FINAL 41.27% dir, MAE −6.91% vs zero; FINAL2 54.12% / +0.17% | The strongest calls are the worst calls on FINAL — largest \|pred\| is where OLS overshoots most (mean pred +0.0264pp vs mean actual −0.0151pp, sign-flipped on average). Keeps 0.6–1.0% of calls. |

## No-gain variants (tested, real, not better)

| Cycle | Variant | Result | Note |
|---|---|---|---|
| 3 | C — down-fade 3σ | Passes 5m (57.38%/55.14%) and 45m (70.37%/62.09%); **loses 15m** (FINAL2 50.56%, MAE ties zero) | Stricter threshold buys nothing; coverage halves to ~0.6–1.3%. |
| 6 | H — down-fade at 1-min | All 8 legs pass numerically (51.4–53.9% dir) but MAE +0.04–0.25% | Noise-level; fitted m (0.0128pp) is ~1/12 of bar noise. UP leg also passes at 1-min — no down asymmetry here. |
| 7 | I — down-fade 1.5σ | Passes 15m/45m; 5m weakens (52.63%/50.43%, FINAL2 MAE ties zero); 30m/60m fail | Threshold sweep bracketed: 1.5σ dilutes 5m; 2σ is the sweet spot. |
| 8 | J — down-fade 7d σ window | Same 3 passing horizons (5/15/45m); 45m 63.72%/62.92%, MAE +1.75%/+1.86% | Wash vs 30d (within ±0.06pp direction). Sigma window does not move the effect. |
| 11 | L — down-fade + board agreement | 45m 64.17%/63.27%, MAE +2.56%/+2.40% vs ungated 63.67%/62.98% | Gate drops only ~2% of events; moves nothing beyond noise (SE ≈3pp). |
| 12 | N — down-fade 14d σ window | Same passing/failing horizons; 45m 62.66%/62.20%, slightly weaker | 7d/14d/30d all equivalent — window length is irrelevant. |
| 13 | R — C1+C4 presence 0.95 | 55.69% / 52.68% dir (vs 0.9: 54.77% / 51.88%); MAE +0.74% / +0.23% | First loop variant to improve all four cuts — but +0.92pp/+0.80pp (~1.5–1.7 SE) for a −33% coverage cut. Not justified. |
| 14 | K — C1+C4 on September | 52.8% dir, MAE +0.05% vs zero — passes both legs | Rule holds on a third window (n=32,126, ~10 SE above 50%) but weaker; MAE edge collapses to ~zero. Confirmation, not strengthening. |
| 16 | U — down-fade 1.5σ + board agree | 45m 65.60% / 58.72%, MAE +2.3% / +1.15% | Weaker than plain 2σ on FINAL2 direction (−4.26pp) and MAE. Refuted as an improvement. |
| 18 | X — down-fade + high volume | 45m 63.33% / 60.55%, MAE +2.34% / +1.99% | Weaker than verified on all four 45m numbers; gate discards ~40% of triggers. Volume predicts size, never direction. |
| 19 | Z — C1+C4 presence 0.85 | 54.61% / 51.81% dir (vs 0.9: 54.77% / 51.88%) | Admits exactly one extra coin (BCH); strictly worse on all four numbers. Presence sweep bracketed both sides: 0.9 stands. |
| 21 | AB — down-fade + 15m multi-confirm at 45m | 45m 64.73% / 64.20%, MAE +2.45% / +2.52% | Upticks <0.5 SE — noise, not sharpening; gate discards ~15% of fires. |
| 23 | AG — C1+C4 with liquid-only board | 54.44% / 51.17% dir (vs all-coin 54.77% / 51.88%) | Narrowing the board removes signal rather than concentrating it. |
| 24 | AI — C1+C4 September at 0.95 | 53.61% dir, MAE +0.14% — passes both legs | The 0.95 direction gain reproduces on September (+0.81pp), but costs −32% coverage with a razor-thin size leg. Confirmation, not a rule change. |

## What the 24 hours actually settled

1. **The C1+C4 edge is a 1-minute-scale phenomenon, not a scale-free rule.** The transfer series is now complete: 1-min PASSES (54.53%/54.55%); 5-min refuted but above chance (50.59%/50.67%, MAE tie); 15-min refuted *below* chance (49.5%/49.36%); 30-min refuted (48.57% FINAL); 60-min refuted (MAE loses to zero). At 15-min the board-agreement gate is actively harmful, not merely neutral.
2. **The down-fade 45m rule is robust, not a knife-edge artefact.** It survives a threshold sweep (1.5σ/2σ/3σ), a sigma-window sweep (7d/14d/30d), a board-agreement gate, a high-volume gate, and a multi-horizon confirmation gate — passing both legs on both windows in every variant that kept it. 2σ/30d sits at the sweet spot; every refinement is a wash or weaker.
3. **The presence gradient is real — and small.** Higher-presence coins genuinely score better on all three windows (November FINAL/FINAL2 + September): the 8 coins dropped by 0.95 score 52.86%/50.43% vs the 12 kept coins' 55.69%/52.68%. But the rule-level gain from 0.90→0.95 is under 1pp of direction for a one-third coverage cut, with the size leg essentially zero. Threshold stays 0.9, 20 coins.
4. **C1+C4 holds outside November, weaker.** September: 52.8% direction, MAE +0.05% — passes both legs on a third window, but the size leg is ~zero and direction sits below the November headline. In-loop stride-15 re-scores put FINAL2 at 51.88% vs the verified 54.55%: the gate holds as the held-out window grows, just weaker.
5. **The board's sign matters; everything else about the board does not.** Sign agreement (C1) is the gate that works. Board magnitude (cycle 15), board reversals (cycle 4), board agreement with an extreme bar (cycles 11, 16), and a liquid-only board (cycle 23) all add nothing or hurt. The quiet board minutes score better than the moving ones.
6. **The up side stays anti-predictive everywhere.** Fading up moves is systematically wrong (direction 40–46%, MAE worse than zero) at every horizon and every variant, except single-window small-n blips that fail the other window. The down-fade asymmetry is real; there is no up-fade.
7. **30m and 60m carry no usable signal for this rule family.** The down-fade fails at 30m/60m at every σ, window, and gate; C1+C4 fails at 30m/60m; the 60m continuation fails outright. The only passing horizons in the whole loop are 1-min (step-1), and 5/15/45m (down-fade).

## Incidents and caveats

- **Cycle 2 crashed on first run** (IndexError: boolean index mismatch in `test_c1c4_60m.py` line 68). One-line repair — bar index repeated per coin — no method change; re-ran directly. The driver had already marked B "done", so the re-run was outside the driver. Verdict unaffected.
- **Copy-paste labeling slips** (benign, computation verified genuine): result files for cycles 10 and 17 say "direct 60-min ridge … boardR_60m" while computing 5-min and 15-min respectively (n≈25k/51k and ≈8k/16k confirm the scale); cycle 12's JSON "sigma" label says "trailing 30d" while the script uses 14 days (WIN dict, line 29).
- **In-loop re-scores differ from the verified headlines.** The stride-15 batch rows used in-loop put C1+C4 FINAL2 at 51.88% (cycles 13–15, 22–23) vs the full-series verified 54.55%. The headline numbers in the table above are the verified full-series figures; the in-loop figures are the apples-to-apples baselines for the variants tested on those rows. Both are reported wherever they differ.
- The loop tested only variants appended to `queue_24h.json` by the main agent. Nothing was invented by the driver; nothing refuted was re-run.

## What did not change

- Verified prediction set in `predict.py` / `run_pipeline.py`: step-1 C1+C4 + down-fade at 5/15/45m. No file was changed by any cycle.
- The 90% ceiling question stands unanswered: best broad-coverage rule 54.53%/54.55%; best selective rule 66.25%/63.85% at ~1.3% coverage; best single-horizon rule 63.67%/62.98% at ~2–3% coverage. Nothing in 24 hours of testing moved any of those numbers.
- The loop cron (`backtest-loop-24h-hourly`) is disabled with this compile, per the order — disabled, not removed, so the record survives.

## Full per-variant table

Direction % (FINAL / FINAL2), MAE-vs-zero % where the variant reports it; "—" = fails a leg.

| Variant | Horizon | Direction | MAE vs zero | Verdict |
|---|---|---|---|---|
| A derived-5m calib (SIGNOLS / OLS) | 5m | 49.82% / 49.63% | +0.0% | REFUTED |
| B C1+C4 | 60m | 51.13% / 51.88% | −0.31% / −0.09% | REFUTED |
| C fade 3σ | 5m / 15m / 45m | 57.38/55.14, 60.66/50.56, 70.37/62.09 | +0.95/+0.60, +0.94/−0.03, +4.45/+2.39 | NO GAIN |
| D board-reversal skip | 1m | 54.25% / 50.76% (gated C1C4) | +0.55% / −0.03% | REFUTED |
| G 60m continuation 2-bar | 60m | 46.27% / 48.04% | −0.19% / −0.08% | REFUTED |
| H fade 1-min | 1m | 52.19% / 51.42% | +0.19% / +0.09% | NO GAIN |
| I fade 1.5σ | 5m / 15m / 45m | 52.63/50.43, 53.62/54.44, 65.39/58.35 | ~0.0, +0.3/+0.4, +2.4/+1.1 | NO GAIN |
| J fade 7d σ | 5m / 15m / 45m | 56.75/53.03, 55.70/54.29, 63.72/62.92 | +0.66/+0.22, +0.61/+0.37, +1.75/+1.86 | NO GAIN |
| L fade + board agree | 5m / 15m / 45m | 55.50/51.49, 54.23/54.13, 64.17/63.27 | +0.53/+0.05, +0.31/+0.28, +2.56/+2.40 | NO GAIN |
| N fade 14d σ | 5m / 15m / 45m | 55.88/51.72, 53.54/53.46, 62.66/62.20 | +0.57/+0.08, +0.35/+0.26, +1.92/+1.90 | NO GAIN |
| P C1+C4 | 5m | 50.59% / 50.67% | +0.04% / +0.11% | REFUTED |
| R C1+C4 presence 0.95 | 1m | 55.69% / 52.68% | +0.74% / +0.23% | NO GAIN |
| K C1+C4 September | 1m | 52.8% (Sept) | +0.05% | NO GAIN |
| T C1+C4 board-move 0.05 / 0.10 | 1m | 52.82/51.51, 51.93/51.25 | −0.32/+0.14, −0.76/+0.03 | REFUTED |
| U fade 1.5σ + board agree | 15m / 45m | 53.12/54.55, 65.60/58.72 | +0.24/+0.34, +2.3/+1.15 | NO GAIN |
| V C1+C4 | 15m | 49.5% / 49.36% | −0.05% / +0.05% | REFUTED |
| X fade + high volume | 5m / 15m / 45m | 54.34/53.89, 54.12/52.15, 63.33/60.55 | +0.39/+0.36, +0.38/+0.09, +2.34/+1.99 | NO GAIN |
| Z C1+C4 presence 0.85 | 1m | 54.61% / 51.81% | +0.47% / +0.12% | NO GAIN |
| AC C1+C4 | 30m | 48.57% / 52.30% | −0.15% / +0.19% | REFUTED |
| AB fade + multi-confirm | 45m | 64.73% / 64.20% | +2.45% / +2.52% | NO GAIN |
| AE C1+C4 strongest | 1m | 41.27% / 54.12% (\|pred\|≥0.05) | −6.91% / +0.17% | REFUTED |
| AG C1+C4 liquid board | 1m | 54.44% / 51.17% | +0.45% / +0.09% | NO GAIN |
| AI C1+C4 September 0.95 | 1m | 53.61% (Sept) | +0.14% | NO GAIN |

## Files

- Running summary: `~/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/predictor/loop_24h/summary.md`
- Cycle results: `~/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/predictor/loop_24h/results/cycle_01.json` … `cycle_25.json`
- Per-variant result files: `~/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/predictor/test_*.json`
- Log Book: Cthulhu's Log Book, entry "24h backtest loop — FINAL: accuracy after 24 hours — 2026-11-29"
- Pre-loop baselines: `~/workspace/research/step1-verification-2026-11-28.md`, `~/workspace/research/prediction-fix-downfade-2026-11-28.md`, `~/workspace/research/multi-horizon-pipeline-2026-11-28.md`
