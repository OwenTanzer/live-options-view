# All prediction data, compiled — and why the accuracy is at its cap

**Date:** 2026-11-28 · **Compiled by:** Cthulhu (subagent, synthesis only) · **Status:** research only — no loop restarted, no loop code changed, no cron created, no new refinement round (the stop rule has triggered; this is a synthesis, not an iteration)

**Sources:** every report and note listed in §5, read in full for this compilation. Key numbers were re-verified against source JSONs where cheap — the live forecasts against their comparison files, the backtests against `backtest-1min-spot-2026-11-25.json` / `backtest-1min-longshort-2026-11-25.json`, the V3 run against the frozen `state.json` files, the batch benchmark against `benchmark_batch_20261128.json`, `patterns_lessons.json` against its md5. Numbers that could NOT be verified are listed in §5.3, not repeated as fact.

**How to read this report.** "Direction" is plain-sign direction throughout unless marked conditional: the share of rows where sign(prediction) == sign(actual), with zero actuals counted as misses. "MAE vs zero" is the model's mean absolute error in percentage points against the MAE of predicting no change at all. A variant "passes" only when it beats zero-change on MAE **and** clears 50% on direction. All amounts are paper; no real money was ever at stake, and nothing here is a trading recommendation.

---

## 0. Verdict up front

**The ceilings, as of the close of iteration on 2026-11-28:**

| Ceiling | Number | Coverage |
|---|---|---|
| Full-coverage 1-minute direction (best honest model, OLS_pat4) | **52.8%** (FINAL 52.76% / FINAL2 52.36%) | 100% of scored rows |
| Best selective rule (F7: AGREE_OPP_TOP10 on the top-11 coins) | **66.25% / 63.85%** held-out (68.95% / 66.45% conditional) | ~1.3% of minutes |
| 90% target | **~24pp away** on the best selective rule (66.25% → 90%), **~37pp away** full-coverage (52.8% → 90%) | — |

**The one-line reason: an information gap, not a modelling gap.** Eight rounds of strict walk-forward refinement, three live loop generations, and two full days of live forecasts all converge on the same finding: the next 1-minute bar's sign is almost entirely unpredictable from past prices and volumes on these bars. Even a model fitted *on the test window itself* — cheating, with the answers in hand — caps at 49–54% direction (round 1) and 53.2% at 1 minute with all 40–53 pattern features (rounds 2–3). The best single feature ever found correlates with the next return at |r| ≤ 0.083. Reaching 90% direction would need a prediction–actual correlation of ≈0.95 (R² ≈ 0.90); the best honest out-of-sample correlation observed is 0.115–0.122 (R² ≈ 0.01–0.02) — a ~50–180× gap in explained variance. No reweighting, filter, or chain built on these features can close a gap that large, because the information is not in the features. The rest of this report is the evidence for that sentence, and the complete record of everything ever scored on the way to it.

**Two qualifications, stated before the tables so no number is over-read:**

1. **The ceilings are November-regime numbers.** The selective rule replicates in summer (Jul–Oct 2025) but weaker: 56.6–58.3% for the base rule and 57.6–60.5% for F7, against 61.6–62.6% / 63.9–66.3% in November. The all-year selective level is more like 57–58%, not 66%. November is the strongest window observed.
2. **The ceilings are not tradeable even where they are real.** The best passing predictions are ~0.02–0.03pp after calibration, against a 1.8% round-trip fee — roughly 60–90× too small. The two loop horizons that ever beat no-change on both legs (30m/60m in the V2 run) still lost the most money gross (−6.8% / −13.2%) and net (−40.8% / −26.4%).

---

## 1. Every prediction ever scored

### 1.1 Live loops

#### 1.1.1 The original 1-minute loop (2026-11-25, rounds 1–76)

$50 paper, $10 into each of the top 5 coins by 1-minute predicted gain, re-ranked each minute; per-coin USDC rule; zero fees; spot only. Full postmortem: `paper-1min-loop-postmortem-2026-11-25.md`.

| Figure | Value |
|---|---|
| Final total | **$51.2593** (+$1.2593, +2.52%) |
| Scored observations | **1,414** |
| MAE | **0.1014pp** vs zero-change **0.1013pp** — worse than doing nothing |
| Direction, plain-sign | **45.0%** (deadzone variant 18.0% — an artefact, see §4) |
| Falsified at | Round 41, 19:51Z, n=500, direction **49.6%** (MAE had not crossed; direction crossed first) |
| Rounds rotated after falsification | **35** (rounds 42–76) — the falsified flag only relabelled status, never gated rotation; 90 sells / 90 buys after the loop had declared itself falsified |
| Churn | 194 buys, 189 sells, 149 holds |
| USDC rule, net effect | **−$0.56** over 134 matched excursions (55 saved, 73 cost) |
| Where the +2.52% came from | **Drift, not skill.** Holding the initial five coins with no rotation earns +2.08% ($51.04) over the same 76 minutes; the board mean was +1.56%. Rotation added ~$0.22, and +$1.23 of the $1.26 came in rounds 1–21 under a *different* rotation rule (top-5 membership, not prediction sign) |

#### 1.1.2 The new single 1-minute loop (2026-11-25, rounds 1–11)

Started 15:14 CST on Cian's direct order, overriding a failing backtest gate; stopped by Cian 15:36 CST. Spot-only, long-only, 1-minute, top 5 by signed predicted gain, per-coin USDC rule, 0.90% taker fees tallied not deducted. Full report: `new-loop-accuracy-2026-11-25.md`.

| Figure | Value |
|---|---|
| Final gross total | **$50.0814** (+0.16%) |
| Fees tallied | **$2.7923** on 31 trades |
| Final net (gross − fees) | **$47.2891** (−5.42%) |
| Scored, deduped distinct predictions | **277** (loop's own count 322 — contaminated by 73 duplicate rows from crash-retry re-scoring; raw file 513 rows) |
| MAE (deduped, n=277) | **0.0732pp** vs zero-change **0.0728pp** — worse than doing nothing |
| Direction, plain-sign (deduped) | **41.9%** (46.6% conditional on price moving, n=249) |
| Falsified? | **No — n < 500 in every honest count.** Both accuracy legs already failing; had it run ~8 more clean minutes to n=500 it would have falsified on the spot |
| USDC rule | 3 matched excursions, net **−$0.0781** (all three cost money) |
| Scale problem | Median \|prediction\| 0.00129pp vs median \|actual move\| 0.04848pp — realised moves ~38× the predictions; 81.6% of predictions were negative while actuals were net positive |

#### 1.1.3 Five-horizon parallel loops — run 1, old estimator (2026-11-25–26)

Each horizon $50, 5 coins, spot-only long-only, per-coin USDC rule, 0.90% taker fees tallied not deducted. Full compile: `paper-multi-24h-2026-11-26.md`. Each loop stopped itself the moment it falsified, so none ran a full 24 hours.

| Horizon | Rounds | Status | n scored | MAE vs zero | Direction | Gross | Fees | Net |
|---|---|---|---|---|---|---|---|---|
| 1m | 22 | falsified | 513 | 0.0700 vs 0.0697 | 44.6% | $50.01 | $9.18 | $40.83 (−18.3%) |
| 5m | 20 | falsified | 523 | 0.1490 vs 0.1483 | 43.6% | $49.33 | $7.31 | $42.01 (−16.0%) |
| 15m | 19 | falsified | 504 | 0.2569 vs 0.2561 | 47.6% | $49.58 | $2.95 | $46.63 (−6.7%) |
| 30m | 19 | falsified | 504 | 0.3168 vs 0.3111 | 40.9% | $49.31 | $2.93 | $46.39 (−7.2%) |
| 60m | 19 | falsified | 504 | 0.4281 vs 0.4241 | 49.2% | $50.55 | $2.44 | $48.11 (−3.8%) |

**Verdict: all five falsified, on both legs.** Gross hovers at the $50 start at every horizon — the trading itself was roughly flat; the loss is fees. Churn scales with horizon speed (1m: 52 buys / 50 sells, $9.18 in fees; 60m: 14 / 13, $2.44).

#### 1.1.4 Five-horizon parallel loops — run 2, V2 no-prior fix (2026-11-27–28)

Fix: V2 no-prior estimator (drift_H = lag1·momH + btcCorr·drift60_BTC·(H/60)), patterns v4. Full compile: `paper-multi-24h-2026-11-27.md`.

| Horizon | Rounds | Status | n scored | MAE vs zero | Direction | Gross | Fees | Net |
|---|---|---|---|---|---|---|---|---|
| 1m | 21 | falsified | 500 | 0.0600 vs 0.0599 | 44.0% | $50.21 | $10.01 | $40.20 (−19.6%) |
| 5m | 20 | falsified | 525 | 0.2293 vs 0.2284 | 49.3% | $48.48 | $7.47 | $41.01 (−18.0%) |
| 15m | 48 | falsified | 1,321 | 0.3242 vs 0.3246 | 49.5% | $48.96 | $15.63 | $33.33 (−33.3%) |
| 30m | 49 | **not falsified** | 1,371 | 0.4159 vs 0.4187 | **56.0%** | $46.61 | $17.01 | $29.60 (**−40.8%**) |
| 60m | 25 | **not falsified** | 685 | 0.6744 vs 0.6799 | **56.6%** | $43.41 | $6.61 | $36.80 (**−26.4%**) |

V2 improved direction at four of five horizons vs run 1 (1m 44.0% vs 44.6% — worse; 5m +5.7pp; 15m +1.9pp; 30m +15.1pp; 60m +7.4pp) and lifted 30m/60m to beating no-change on both legs. **But the trading outcome is worse than the prediction outcome in every case:** 30m and 60m, the two horizons whose predictions beat no-change, lost the most gross (−6.8% / −13.2%). A 56% directional edge with 0.42–0.67pp MAE does not survive rotation into the wrong coins at the wrong times, and fees run $6.61–$17.01 per $50 loop (13–34% of the stake in a day). The 30m/60m 56% did not replicate in the 7-day backtest either (round 1: V2roll 30m 47.8% / 60m 45.0% on FINAL) — it was a down-window effect (Nov 27–28 was a down day; WLFI −52%).

#### 1.1.5 V3 slow-rotation run (2026-11-28, cancelled)

Started 07:36 CST; **cancelled by Cian 08:03 CST** ("Cancel the current loop, I want you to go back through and refine the method against your backtest until you reach 90% accuracy or higher") before it could run a day. Fix: slow rotation (sell only after drift ≤ 0 for 2 consecutive rounds; refill buys only from drift > +0.02pp), estimator unchanged (V2 no-prior). Frozen states verified from the `state.json` files:

| Horizon | Round at cancel | Status | n scored | MAE vs zero | Direction | Gross | Fees |
|---|---|---|---|---|---|---|---|
| 1m | 21 | **falsified** | 504 | 0.0749 vs 0.0746 | 48.2% | $49.92 | $0.18 |
| 5m | 6 | running | 141 | 0.1684 vs 0.1685 | 54.6% | $49.84 | $0.45 |
| 15m | 3 | running | 58 | 0.3030 vs 0.3065 | 67.2% | $50.04 | $0.27 |
| 30m | 2 | running | 29 | 0.3087 vs 0.3144 | 75.9% | $49.83 | $0.18 |
| 60m | 2 | running | 29 | 0.2942 vs 0.3083 | 79.3% | $50.00 | $0.09 |

The 1m falsification is a real verdict (n=504, both legs failing). The 5m/15m/30m/60m direction numbers are **noise, not findings** — n=29–141, far below the 500-row falsification sample, on a run cancelled after 2–6 rounds. They are recorded here only so nobody later quotes "75.9% at 30m" without the n attached. Net for the 1m V3 loop: $49.75 (−0.5%).

### 1.2 Backtests

#### 1.2.1 One Clock horizons (15/30/45/60m), post-rebuild estimator — 2026-11-25 compilation

Latest re-score (`scoring-2026-11-25T2046Z.json`, 3,986 rows; every scored row recomputed from raw files, 0 price-recompute mismatches). Full report: `all-predictions-compiled-2026-11-25.md`.

| Horizon | n | MAE vs zero | Direction plain | Falsified? |
|---|---|---|---|---|
| 15m | 542 | 0.329 vs 0.328 | 46.7% | **YES** |
| 30m | 542 | 0.454 vs 0.448 | 44.5% | **YES** |
| 45m | 539 | 0.587 vs 0.590 | **56.2%** | No — **the only horizon with an edge**, and it is thin (0.003pp of MAE) |
| 60m | 744 | 0.709 vs 0.706 | 53.2% | No (MAE leg only) |

**Regime fragility, recorded:** the earlier 1520Z snapshot (calm 20-hour window) showed 15m 55.5% / 30m 52.6% / 45m 62.8% / 60m 60.0% direction with MAE beating zero at 15m/30m. Adding ~133 more observations per horizon from later, more volatile hours flipped 15m/30m to falsified. **Caveat on the 60m number:** `score_predictions.py` looked the 60m actual up at `target_end` on hourly bars — the price at target_end+60m — so it scored a 120-minute move. The loops score 60m from 1-minute bars instead.

Old estimator baseline (60m only, 2026-11-24, non-stables): n=480, MAE 0.785 vs 0.773, direction 56.9%. The rebuild improved 60m MAE and in-range (67% → 83–89%) but the old estimator already lost to no-change on MAE, and the new one still does on the fuller sample.

**The 45m edge, honestly:** 45m beats zero-change on MAE and clears 50% direction on both samples (62.8% snapshot, 56.2% fuller). Per-coin (n≥20): 20 of 23 coins beat 50% direction, 17 of 23 beat zero-change MAE; best UNI 69.6%, SUI/ZEC/NEAR 65.2%. But the calls are tiny (median 60m call −0.051pp; 95% of 60m calls and 100% of 15m calls under 0.1pp), the MAE margin is 0.003pp, and — the gap this compilation flags — **45m was never re-tested under the strict walk-forward harness of rounds 1–8**, which covered 1/5/15/30/60m only. Its edge is a One Clock result on a regime-fragile estimator family, not a walk-forward-confirmed one. It remains the one un-closed thin lead from before the refinement rounds, alongside the derived-5m lead (§3.1).

#### 1.2.2 1-minute backtests, 7-day walk-forward (2026-11-25)

Verified against the source JSONs this compilation (`backtest-1min-spot-2026-11-25.json`, `backtest-1min-longshort-2026-11-25.json`).

| Variant | n | MAE vs zero | Direction plain | Direction conditional | Gross | Fees tallied | Net |
|---|---|---|---|---|---|---|---|
| Spot, long-only, base | 226,997 | **0.0906 vs 0.0904** | **45.7%** | 51.1% | $49.87 | **$4,033.01 on 46,687 trades** | **−$3,983.14** |
| Long/short (futures where available), base | 226,141 | **0.0906 vs 0.0904** | **45.7%** | 51.1% | — | — | — |
| Long/short, sign-flip variant | — | — | 43.8% | — | — | — | — |

Notes: the long/short variant was investigated and **dropped by Cian 2026-11-25 15:09 CST**; flipping the sign does not invert the score (base + flip = 89.5% = the share of minutes that move at all), because zero-move minutes count as misses either way. Per-coin in the spot backtest, only ETH 51.1% and LTC 50.2% beat 50% direction; only 7 of 28 beat zero-change MAE. Worst: SHIB 8.8% (n=7,562), PEPE 22.7%, CRO 28.6% — systematically wrong, not noise, and the basis for the SHIB/PEPE/CRO buy exclusions (see §4 on why those numbers are a sparsity artefact, not anti-signal). BTC itself: 48.7% direction, MAE 0.0655 vs zero 0.0653. At ~4.6 trades/minute the fee budget of a $50 account is gone in ~2 hours; a 0.90% taker fee is ~90–900× a typical 1-minute predicted move.

### 1.3 Refinement rounds 1–8 (2026-11-28)

Strict walk-forward harness throughout: past-only features, weights/thresholds fitted on train only, selection on October folds A/B, confirmation on held-out FINAL (Nov 1–11) and FINAL2 (Nov 11–28), plus summer regime folds R1–R4 (Jul–Oct 2025) from round 6 on. Direction is plain-sign unless marked conditional. Full reports: `method-refinement-2026-11-28.md` (round 1) and `method-refinement-round2` … `round8-2026-11-28.md`.

| Round | What was added | Selection (A/B) | Held-out (FINAL / FINAL2) | Ceiling after it |
|---|---|---|---|---|
| 1 — 19 variants, 16 past-only features | Ridge/OLS/SIGNOLS pooled & per-coin, momentum, fade, EWMA, BTC, base-rate, regime, thresholds; ORACLE diagnostic | Best 1m 50.0/50.1%; 60m FLIP 50.9/51.8% | 1m 49.5%, 5m 50.3%, 15m 51.1%, 30m 51.3%, 60m 53.2% (60m is a down-window base-rate artefact: ALWAYS_NEG scores 52.7%) | **~53% full-coverage; ~55% selective** (15m top-decile 55.3% at 9.5% cov). ORACLE (fit on test) 49.2/50.6/52.2/53.6/54.0%. Best single-feature \|corr\| ≤ 0.069. Features explain ~0.5% of next-bar variance. |
| 2 — pattern features (40 total) | Board (boardR, boardR6, BTC lags), 2σ fade asymmetry, range position, sparsity, hour, vol interaction, ranks; 14 variants | 1m OLS_pat 52.99/53.20% | **1m 52.66/52.38%** (55.17/55.26% cond), MAE 0.0768 vs 0.0773 / 0.0925 vs 0.0931 — the only variant passing both legs; top-decile 60.00/58.26% (~6–9% cov); board-agree 54.74/54.26% (~36–39% cov); 15m 2σ-fade 58.09/57.05% (~6% cov). 5m/15m/30m/60m unmoved (~50–52%) | **1m 52.7% full-coverage; ~60% selective.** ORACLE_PAT 53.16% (1m). Best single-feature \|corr\| ≤ 0.083 (rank_r1 −0.082). Two further iterations (board lags, board beta, hour ablation, fade hybrid) added nothing — iteration closed within the round. |
| 3 — error-driven (54 features, later corrected to 53) | Interactions, vol-spike, 30d-level features; cross-horizon stacking; burst/calm split fits; top-coin hybrid; combined selective filters; conditioned 15m fade | 1m pat4/stack = pat ±0.15pp; 5m stack +0.5–1.0pp; TOP10 agree filter 58.69/58.74% | 1m OLS_pat4 **52.76/52.36%**; agree+top-decile **60.91/58.96%** (~6–7% cov); 5m stacking +0.29/+0.46pp (real but tiny, MAE still fails); 15m down-only fade 55.49/58.41% (~3% cov) | **1m 52.8% full-coverage; ~61% selective.** Third consecutive round of new variants adding nothing to full-coverage direction. |
| 4 — selective refinement + calibration | Opposition filter (board vs own last return); threshold tuning q85/q95/q98/q99; per-coin selective; coverage curves; fade \|z\| tuning; train-fitted linear / median-match / per-decile calibration; breakeven-at-scale | **AGREE_OPP_TOP10 61.58/61.64%** vs AGREE_TOP10 58.69/58.74% (+2.9pp) | **AGREE_OPP_TOP10 62.62/61.59%** (63.58–65.17% cond), ~3.3% cov; OPP_MODEL alone 55.6–57.0% on ~16–17% of rows. 5m/15m versions do not replicate (15m FINAL2 47.31%) | **Selective 61.6–62.6%. First selective MAE-leg pass** — after train-fitted linear shrinkage (b ≈ 0.137, ~7×), MAE 0.084–0.096pp vs zero 0.088–0.100pp on all four windows (−3.1 to −4.3%). Full coverage unchanged (52.8%). |
| 5 — two years of history (15 long features) | Daily long features (1y/6m/1m returns, 30d/90d vol, drawdown, range position, BTC 1y corr, day-of-week); hourly 2y walk-forward (7 folds); BTC-only 2025 1m window | 1m SIGN+long 49.73/53.39% vs base 53.14/53.34% — **fold A collapses −3.4pp** | 1m SIGN+long 52.95/52.50% vs base 52.79/52.37%; selective +long 62.56/61.52% vs base 62.62/61.59%; long-only 45.5–47.0% plain / ~50% cond | **Ceiling does not move. First no-gain round.** Hourly 2y WF 47.7–50.9% with short features, 48.1–50.2% with long added. BTC-only 2025: 49.3–49.6% — the no-board baseline. |
| 6 — troubleshoot + regime + within-move | Wrong-call dissection; 4 summer folds; daily WF at own horizons; 570 ≥10% episodes; fixes F1–F12 (cohort, range-bottom, long-only, board cap, top-11 coins, episode features, vol gating, drawdown-bounce) | **F7 top-11 coins 65.29/64.79%** (in-sample for the coin selection); F3 range-bottom 63.05/63.30% | **F7 66.25/63.85%** (68.95/66.45% cond), cov 1.31/1.28%; F7-at-q95 68.49/64.74% at 0.33–0.64% cov; summer F7 57.57–60.54% vs base 56.58–58.28% (+1.0–2.3pp on all four folds) | **Selective 66.25/63.85%. Full coverage unchanged (52.8%).** Stop rule does NOT trigger — round 6 added (selective). |
| 7 — volume + recursive 60×1-min | 14 volume features; 60-step chain (SIGNOLS_pat4 + OLS_pat4, clip ±10pp) | 1m pat4vol +0.05/+0.25pp; chain step 2 at chance | 1m pat4vol 52.80/52.72% (MAE worse); F7 pat4vol 65.61/63.87% | **Ceiling unchanged. First no-gain round after the reset.** Derived 5m beats direct 5m on all six folds (+0.3–3.0pp) but fails MAE — a lead, not a gain (§3.1). |
| 8 — the middle of the move | 10 mid-move features; zigzag valleys/peaks at daily ≥10% (570), hourly ≥5% (4,262), ≥3% (8,967); honest recognition triggers at 1-min/hourly/daily | OLS+MID +0.03/+0.03pp; F7+MID +0.29/+0.13pp | OLS+MID 52.68/52.38%; **F7+MID 65.47/63.60% — both below base** | **Ceiling unchanged. Second consecutive no-gain round — STOP RULE TRIGGERS. Iteration ends.** |

The F7 top-11 coins (selected on October folds A+B pooled only, selective direction ≥62%, n≥400): **ADA, DOGE, ETH, LINK, LTC, ONDO, SOL, SUI, TAO, XLM, XRP**. The set-level gain holds in all eight windows tested (4 Nov + 4 summer); individual coins rotate across windows (BTC is top-3 in R1 at 62.85% and near-bottom in R4 at 55.90%).

### 1.4 Live forecasts, 2026-11-28 (paper only, no trades)

All generated by the fast predictor (§1.5) with frozen weights (FINAL2 train 2026-10-01 → 2026-11-11, never refit). Numbers below were verified against the comparison JSONs this compilation.

#### 1.4.1 12:00 CST hour forecast — 60×1-minute recursive chain (SCORED)

Forecast window 12:01–13:00 CST, bar k 12:00 CST. Top pick **HYPE: predicted +1.0058 SIGNOLS / +1.4471pp OLS; actual +0.6267pp — direction HIT, but ranked 2nd of 21**. Best actual coin: **BCH +1.3230pp** (predicted rank 6). The hour was broadly up: 18 of 21 coins rose; only AAVE (−0.15pp), ADA (−0.03pp) and LINK (−0.45pp) fell.

| Metric | Value |
|---|---|
| Direction, SIGNOLS 60-min | **8/21 = 38.1%** — below chance. SIGNOLS called the bottom 12 coins down; 18 of 21 actually rose |
| Direction, OLS 60-min | **18/21 = 85.7%** — but the OLS chain predicted up for all 21 coins, so this is exactly the base rate (18/21 rose). No skill shown |
| Size, OLS MAE | **1.97pp vs zero-change 0.31pp** — ~6× worse than predicting no change. SIGNOLS MAE 0.71pp, also worse than zero |
| Rank correlation (Spearman) | **+0.334** — weak |
| Step-1 direction | **6/19 = 31.6%** — below the backtested 52.2–52.5%. 18 of 19 step-1 predictions were negative; only 5 of 19 actual first minutes were negative and 3 were exactly flat. HYPE's step-1 was a hit (−0.0823 pred vs −0.0161 actual); SUI's was nearly exact (+0.0769 vs +0.0762) — the only positive step-1 call, and it landed |

Caveat recorded before the fact and confirmed by the outcome: HYPE's own step-1 prediction was negative (−0.0823); its +1.01 came from steps 2–60, which the round-7 backtest says carry no signal. One hour is a single draw, not a refutation or a confirmation on its own — but nothing here contradicts "the chain carries no signal past step 1."

**1-minute vs 1-hour (scored ~13:35 CST, same comparison note).** Step-1 predictions scored for two further runs: 12:36 run SIGNOLS 11/18 = 61.1% (OLS MAE 0.0474 vs zero 0.0475 — beats zero by 0.0001pp); 13:16 run SIGNOLS 13/18 = 72.2% (OLS MAE 0.0486 vs zero 0.0604 — beats zero). **Pooled step-1: SIGNOLS 30/55 = 54.5% direction vs 60-minute 38.1%.** Verdict: the 1-minute predictions were more accurate than the hour predictions, on direction and on size (OLS step-1 MAE beat zero in both fresh samples; at the hour both variants failed badly vs zero). Caveat: n≈18–21 per sample, so the single-sample 72.2%/83.3% readings are noise around the backtested ~52% — not a new finding.

**Chain vs direct 1-hour (same hour, same 21 coins, same actuals).** Direct H=60 computed for this hour (OLS_pat4 + SIGNOLS_pat4, 53 features, same train window, same starting bar). Backtest sanity for direct H=60 on FINAL2 (n=11,832): direction 51.64%, MAE 0.6731pp vs zero 0.6631pp — does not beat no-change.

| | Direction | MAE | Zero-change MAE | Beats zero? | Spearman |
|---|---|---|---|---|---|
| Chain SIGNOLS | 8/21 = 38.1% | 0.7072 | 0.3052 | No | +0.334 |
| Chain OLS | 18/21 = 85.7% | 1.9735 | 0.3052 | No | −0.349 |
| Direct SIGNOLS | 3/21 = 14.3% | 0.3684 | 0.3052 | No | −0.170 |
| Direct OLS | 3/21 = 14.3% | 0.3587 | 0.3052 | No | +0.032 |

Verdict — **a split, and neither is accurate.** Direction: the chain wins (SIGNOLS 38.1% vs direct 14.3%; the chain OLS 85.7% is the base rate). Size: the direct wins decisively (0.36–0.37pp vs chain 0.71–1.97pp) — because its predictions were tiny (≈ −0.05 to −0.17pp), so its errors were small, while the chain's OLS predictions were huge (+1.4 to +2.6pp) and wrong by ~2pp. But **neither beats predicting nothing** (0.31pp). Ranking: the chain's SIGNOLS ranks best (+0.334); the chain's OLS ranks worst (−0.349). The direct model called the whole board down — every one of the 21 coins negative on both variants (its only positive calls were WLFI +1.61pp OLS, a sparse-coin outlier, plus QNT +0.04 and SHIB +0.03, none in the 21); its 3 hits are exactly the 3 coins that fell. This one hour does not overturn the backtest, which says there is no reliable difference at 60m and neither method robustly beats predicting no change.

#### 1.4.2 2-hour forecast, 13:16 CST (UNSCORED — no comparison requested or scheduled)

120-step chain (window 13:17–15:16 CST) + direct H=120 (window 12:00–14:00 CST, clock-aligned bars — a different two hours; compare as different estimates, not two views of the same window). **No coin qualified ≥ +2.5% on either method.** Chain highest: ETH +0.44pp OLS. Direct highest: WLFI +1.8832pp — a lone sparse-coin outlier (next +0.09pp). Peak-in-window replay (same 120-step chain, full per-step OLS path, replay verified against the saved forecast, max |diff| 4.8e-05pp): highest predicted peak **HBAR +0.6671pp at step 12 (13:28 CST)**, falling back to +0.15pp by step 120; next ETH +0.63pp, LTC +0.59pp, BTC +0.59pp, XRP +0.59pp — all peaking at step 12–14, then giving most of it back. **No coin comes within 1.8pp of the +2.5% bar at any step.** 14 of the 19 coins peak at step 12 — the chain rises together for ~12 minutes and then fades (shared board drift in the early steps, then mean-reversion), not 19 independent calls. Direct H=120 backtest sanity (FINAL2, n=5,916): direction 51.10%, MAE 0.9546pp vs zero-change 0.9440pp — does not beat predicting nothing.

Historical base rate (last 30 days, 2,872 windows, verified from `base_rate_2h_2p5_20261128.json`): **at least one coin hits +2.5% inside a 2-hour window in 37.57% of windows (1,079/2,872)** — VVV 19.04%, PEPE 14.27%, ZEC 13.25% per coin; BNB 1.61%, BTC 1.74% lowest. The honest reference for the question is the base rate, not the chain: the chain's predicted peak is a 120-step compounding of noise past step 2, while history says a +2.5% intraday excursion happens in about 38% of 2-hour windows for at least one coin.

#### 1.4.3 14:02 CST hour forecast (UNSCORED — Cian declined the comparison)

60×1-min chain, bar k 14:02 CST, window 14:03–15:02 CST. Top pick **TAO: +1.7868 SIGNOLS / +0.8925pp OLS** (step-1 +0.0513pp, first-5 −0.2248, first-15 +1.721 — the bulk of the +1.79 comes from steps 6–60, which carry no signal). Top 5 (SIGNOLS): TAO +1.7868, UNI +1.6390, AAVE +0.9879, ONDO +0.8704, BCH +0.6473. 1-step top 5: AVAX +0.1418, HBAR +0.0886, TAO +0.0513, ONDO +0.0503, ADA +0.0351. **Selective F7 calls: 0 (none).** Excluded: ASTER, CRO, SUI (not valid at bar k); 20 coins ranked. Batch-mode test on this run: 6 bars × 60 steps in 16.83s, batch vs single chain max diff 0.0, rank order identical. **No comparison was scored: Cian declined it ("No that's ok", 2026-11-28 14:08 CST). Take the decline at face value; do not re-offer.** The forecast's outcome is therefore unknown and must not be quoted as a hit or a miss.

### 1.5 The fast predictor (built 2026-11-28)

`~/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/predictor/` — `predict.py` (+ `pklib.py`, `build_cache.py`, `build_weights.py`, `verify.py`, `README.md`). One entry point: 1-step, 60-step chain, derived 5/15/30/60-min sums. Frozen weights (FINAL2 train 2026-10-01 → 2026-11-11, never refit), incremental cache, tail-slice features (last 95 days). **1-step ~11s, chain ~7s no-fetch vs ~85s old path.**

Verification (`verify.py`, **4/4 pass** 2026-11-28): (1) tail vs full features at bar k, max diff 0.0; (2) 12:00 hour-forecast reproduction on frozen inputs — step-1, 60-min SIGNOLS/OLS sums, rank order all diff 0.0, top pick HYPE 1.0058pp both; (3) FINAL2 held-out selective scoring — full coverage 52.37% (ref 52.37%), base selective 61.57% (ref 61.59%) at 3.32% coverage, **F7 63.80% (ref 63.85%)** at 1.28% coverage, n=7,945 (ref 7,942; denominator differs by 12 rows in 622,593 — backend top-up filled a few late-Nov minutes between cache builds); F7 calibrated MAE −6.0% vs zero (ref −6 to −7.3%); (4) batch equivalence — bar 18:00 in a 6-bar batch reproduces the saved 12:00 forecast exactly (0.0).

**Batch mode (Cian, 2026-11-28 13:33 CST; 30-second budget):** `predict.py batch` — one tail-feature pass + one Chain with B>1 for many starting bars. Benchmark workload 60 bars × 120 steps + 60 bars × 240 steps, 29 coins (verified from `benchmark_batch_20261128.json`): naive **1,225s extrapolated** vs batched **12.0s warm / 11.9s with one shared fetch (~102×)** — **30s budget PASSES both ways**. Profile: tail features dominate (7–20s); chain loop itself 0.06s (60 steps, B=1) / 0.58s (B=60, 120 steps).

**Honest exception, recorded:** the 13:16 forecast does NOT reproduce exactly from the live cache (up to 0.50pp SIGNOLS drift) — later API rewrites changed recent bars; exactness is proven on frozen 12:00 inputs only. The Coinbase candles API is slightly nondeterministic for recent minutes (identical fetches returned different bar counts).

---

## 2. The cap argument — each point with its evidence

### 2(a) The oracle bound: even cheating cannot reach 55% at 1 minute

- **Round 1, ORACLE** (pooled OLS fitted **on the test window itself** — the most generous possible treatment of the feature family): FINAL 49.2% (1m), 50.6% (5m), 52.2% (15m), 53.6% (30m), 54.0% (60m). On the October folds: 49.7–52.5%. Fitting on the test data cannot reach even 55%.
- **Rounds 2–3, ORACLE_PAT** (all 40–53 pattern features, fitted on test): 1m 53.16% (FINAL) / 52.68% (FINAL2); 60m 55.27% / 54.42%. The pattern features do not raise the cheating ceiling either.
- **Univariate ceiling** (optimal majority-sign rule on one feature, bins from train): FINAL 48.0–52.3% across horizons and features. No single feature carries a sign rule above ~52%.
- **Best single-feature correlation with the next return:** |r| ≤ 0.069 on FINAL (round 1: 60m EWMA24 −0.069; 1m r1 −0.042), ≤ 0.083 after the patterns (round 2: 1m rank_r1 −0.082/−0.083; boardR +0.035/+0.043). Pooled lag-1 autocorrelation of H-bar returns: −0.048 to +0.009 — essentially zero.
- **What 90% would require:** for jointly normal pred/actual, direction = 50% + arcsin(ρ)/π. 90% direction needs ρ = sin(0.4π) ≈ **0.95** — R² ≈ 0.90. Observed ρ ≤ 0.15 even in-sample (ORACLE 60m corr 0.150); best honest out-of-sample ρ is 0.115–0.122 at 1m (R² ≈ 0.01–0.02). **A ~50–180× gap in explained variance.** The features explain ~0.5% of next-bar variance; ORACLE's in-sample R² tops out at ≈0.02.
- **Why, mechanically:** at 1m the median |actual| is ~0.045–0.064pp while the best models' predictions are ~0.001–0.01pp and their correlation with the actual is ≤0.04 out-of-sample; at 60m the median |actual| is ~0.34pp against the same near-zero correlation. The realised bar is dominated by its own noise. A 90% sign call would need the next bar's sign to be almost deterministic given the past — on 1-minute crypto bars, with no order-book, flow, or cross-exchange data in the backend, it is not.

### 2(b) Errors are diffuse, not pocketed (round 3 error analysis)

Dissection of round 2's best 1m model on the combined held-out windows (FINAL + FINAL2, n=755,639): 52.33% plain / 55.08% conditional, MAE 0.0871 vs 0.0876 zero, pred–actual corr 0.112.

- Wrong rows are 47.7% of scored rows; only **10.5% of wrong rows are zero-actual rows** — the sparsity artefact is a small share of pooled errors. Zero-actual rows contribute only **0.6% of total |error|** (predictions are tiny); rows with |actual| > 0.5pp are 0.7% of wrong rows but 6.0% of total |error|. **No big-move miss pocket and no zero-row pocket at pooled level: the residual is near-white noise spread over all rows.**
- By predicted sign the model is symmetric: pred>0 rows 51.80%, pred<0 rows 52.86%. **No sign-bias pocket.**
- By hour (UTC) the model is flat: every hour scores **51.55–53.33%** (n≈27–36k each). **No hour pocket** — pattern 4 confirmed a third time.
- By volume regime the model is flat: volratio <0.75: 52.61%, 0.75–1.0: 52.34%, 1.0–1.25: 52.33%, >1.25: 51.98%. **Volume-spike rows are not an error pocket** (burst rows actually score slightly better: 53.23% vs 52.28% calm).
- By range position: rangePos30 <0.2: 52.59%, 0.2–0.8: 51.28%, >0.8: 49.43% — but that is 0.5% of rows.
- The two real gradients are |prediction| and board agreement, and both were already exploited: |pred| decile is a clean monotone ranking (bottom decile 47.75% → top decile 57.62%, corr 0.007 → 0.157); board-agree rows 54.10% vs disagree rows 49.87% (at chance). The model's weakest half of calls is at or below 50% — it is wrong more often than right on its own low-confidence rows. **That is why no variant aimed at a "pocket" moves the full-coverage number: there is no pocket to aim at.** Every variant in round 3 aimed at these cuts and moved full-coverage direction by ≤0.15pp.

### 2(c) The error mechanism is board reversal, not magnitude (round 6)

Dissection of the selective cell AGREE_OPP_TOP10 (wrong share 37.4–38.4%):

| | Wrong selective rows | Right selective rows |
|---|---|---|
| Board's next-bar return flips sign | **71.3–74.4%** | 22.7–26.3% |
| Board keeps its sign next bar | 25.6–28.7% | **73.7–77.3%** |
| Mean \|next-bar board return\| | 0.060–0.072pp | 0.060–0.071pp |
| Mean \|actual\| on the row | 0.072–0.088pp | 0.098–0.111pp |
| Mean \|pred\| on the row | 0.163–0.232pp | 0.163–0.232pp (**identical**) |

A wrong selective call is, three times out of four, a call made in the board's direction on a minute when **the board itself turns around next minute**. The board's next move is the thing being bet on, and it is not predictable from the board's own history at this horizon (the board's lag-1 fade is already in the model; the residual flip is noise). Two corollaries: (a) **|pred| does not separate right from wrong inside the cell** — mean |pred| is identical to three decimals on right vs wrong rows on all four windows (the |pred| gradient ranks *across* deciles but is flat *within* the top decile), so no confidence filter inside the cell can help; (b) wrong calls land on **smaller** moves than right calls — the misses are the quiet minutes, not the big ones. Zero-actual rows are only 3.2–4.8% of selective rows. **There is no pocket to filter — the unpredictability is in the board's own next move.**

### 2(d) Every genuinely new information source tested was found empty

Three sources were tested as genuinely new information, each in its own round, each with a dedicated harness. All three failed the same way: real as description, empty as prediction.

**Long history (round 5).** Two years of daily/hourly history, mined exhaustively: volatility clusters hard (|r| autocorr 0.226 daily / 0.321 hourly / 0.356 1-min); drawdowns bounce one day (+0.09pp after −10%/30d) then drift down (next 30d median −2.78pp); range-top momentum at 7–30d (+6.11pp next 30d at the top of a 1-year range); Thursday worst (−0.44pp/day, t −7.0); BTC contemporaneous not leading (corr 0.62 daily / 0.60 hourly / 0.53 1-min; lag-1 −0.031/−0.013/+0.033). Encoded as 15 past-only daily features: train correlations with the next 1m return are **|r| ≤ 0.007 on every fold** — an order of magnitude below the board/rank features (+0.035 to +0.083). The +long model changes 1m direction by −3.4pp on fold A (49.73% vs 53.14%) and −0.1 to +0.2pp elsewhere; the long-only model scores **45.5–47.0% plain / ~50% conditional** (anti-predictive in plain terms only because of zero rows; on moved rows it is exactly 50/50). The hourly 2-year walk-forward (train 6mo → test 1mo, seven folds Jul 2025–Nov 2026) scores **47.7–50.9%** with short features and **48.1–50.2%** with long features added — no edge at any fold, in any year. The BTC-only 2025 1-minute window scores **49.3–49.6%**. Round 6 completed the answer at the patterns' own horizons: a daily walk-forward (train 1y → test 1mo, 12 folds) gives next-day direction 50.5% (short) / 51.1% (short+long) / 51.8% (long-only OLS) / **50.1% (long-only SIGN)** — the OLS/SIGN gap is base-rate/drift capture, not signal. **The long patterns carry no directional information at any horizon up to 1 day, and the 30-day effects are mean/outlier stories (medians near zero or negative).** The encoding was not the problem — the information is not there to encode. One mechanism note: the fold-A +long failure has a cause — the 365d features are undefined for young coins, so the +long finite-row mask drops ~34k train rows (589,503 → 555,033) and re-weights the sample toward old coins; the fold-A train slope collapses to b=0.50. Missing history is not neutral.

**Volume (round 7).** Volume depth = price depth everywhere (23/34 reach 2y daily; BTC 1-min actually back to 2025-09-25, 617,508 bars — the May-8 floor was a walk-pointer artefact; +7,250 bars merged append-only, 85 Coinbase probe requests). Volume is a **size** signal, not a direction signal: corr(vol ratio, next return) **+0.022 daily / +0.008 hourly / +0.001 1-min**; volume spikes continue only **~47%** (reversal ~53%) at all granularities; log-vol level predicts |next return| best (per-coin mean corr 0.218 daily, 0.292 hourly, 0.201 1-min); top vs bottom vol quintile next |move| 1.48× daily, 1.83× hourly; volume marks turning points after the fact (2.195× at the turn bar). Fourteen volume features tested: **1m +0.05–0.42pp direction, MAE slightly worse on every fold; VOL-only at chance (50.1–50.9%)**; selective/F7 flat-to-worse; summer flat-to-worse. The one directional cell (spike + close-near-low at daily: 58.5% next-day positive, n=376; 62.7% at vr>3, n=134) does not survive as a walk-forward feature (train corr +0.005/−0.006).

**Mid-move state (round 8).** Zigzag valleys/peaks at daily ≥10% (570 episodes), hourly ≥5% (4,262) and ≥3% (8,967). The descriptive finding runs against the momentum intuition: **continuation FALLS as a move is covered** — hourly next-6h 70.9% → 57.2% → 31.6% at 25/50/75% of eventual amplitude; next-24h 70.8% → 52.0% → 25.6%; at 1-min, next-60m 65.4% → 57.0% → 51.8%. The turn lives in the second half of the move. But that fraction is only knowable in hindsight: the honest recognition test (no lookahead — will it reach X% before reversing X%?) is **a coin flip at every scale**: ridge-classifier AUC **0.41–0.65**, signs flip across windows, no feature replicates (best single feature: daily X=10% dist_sigma, AUC 0.563, n=283 — one-window noise). Ten past-only mid-move features added to the model move full-coverage direction by **−0.12 to +0.03pp** across all eight folds, MAE identical; F7 flat-to-worse on both held-out windows (65.47% vs 66.25%; 63.60% vs 63.85%). Base rates flip by regime (hourly moves off a 7d extreme continue 29–40% in Nov vs 55–62% in summer) and no feature predicts the flip within a window.

### 2(e) The chain dies at step 2, and derived horizons do not replicate (round 7)

Recursive 60×1-min chain (one 1m model, fed its own predictions back, board/BTC histories updated jointly, clip ±10pp), six folds (Nov FINAL/FINAL2 + summer R1–R4):

| Step ahead | FINAL | FINAL2 | R1 | R2 | R3 | R4 |
|---|---|---|---|---|---|---|
| 1 | 52.47 / 54.99 | 52.20 / 55.06 | 49.97 / 54.41 | 49.40 / 54.18 | 51.75 / 53.62 | 51.42 / 53.05 |
| 2 | **47.45 / 49.70** | **47.07 / 49.67** | 45.85 / 50.01 | 45.64 / 50.34 | 48.30 / 50.05 | 48.72 / 50.27 |
| 5–60 | 46.9–47.9 / 49.1–50.5 | 47.1–47.8 / 49.7–50.5 | 45.8–46.3 / 49.7–50.2 | 45.2–45.9 / 49.6–50.5 | 47.9–48.8 / 49.6–50.6 | 48.1–48.8 / 49.7–50.3 |

(Plain / conditional direction.) Corr(pred, actual) is **≈ 0.000 (±0.01) from step 2 onward on every fold**. **Direction falls to chance at step 2 — immediately, in every regime. There is no decay curve to trace: the edge is a one-minute phenomenon.** The F7 selective edge likewise dies at step 2 (step 1: 65.70/64.82% Nov; step 2: 44.13/46.85% — *below* chance on every fold, worse than the pooled chain). Size: chained MAE balloons (step 60: 0.274pp vs 0.077 for predicting nothing on FINAL). Recursive feedback is unstable in volatile windows: raw (pre-clip) max |prediction| reaches **80–134pp by steps 15–30** in FINAL/R1/R2 (clip binding on 0.5–1.8% of rows), while staying <4pp in FINAL2/R3/R4. Derived 15/30/60m are worse than the direct models in November and fail size everywhere. The live 12:00 hour forecast behaved exactly as the backtest warned (§1.4.1). The one exception — derived 5m — is a lead, not a gain (§3.1).

### 2(f) Calibration: the predictions are already the right size; the selective ones are too big

**Full coverage (round 4).** The train-fitted linear calibration is the identity (b ≈ 0.999, a ≈ 0.00) on all four windows: the ridge already shrinks to the MAE-optimal scale. **Scaling UP to match median |actual| (×5.8–7.6) makes MAE much worse on all four windows** (e.g. FINAL 0.0946 vs zero 0.0773); per-decile scaling also fails. The oracle best scale on test is **0.83–0.95 — slightly down, not up**. The "median prediction is too low" intuition is wrong for MAE: median |actual| is dominated by unpredictable noise, and matching it inflates error. The predictions are small because the predictable component is small. At 5m/15m the OLS MAE already loses to zero and the oracle best scale is 0.0–0.43 — shrink toward zero. (Cian's calibration question, 2026-11-28 13:18 CST, was answered on these numbers: the direct 1-minute predictions shrink toward zero because their signal is weak and scaling them up makes the error worse; the selective calls are 2.5–3.5× too big and their fix shrinks them about 7×; the 60-minute chain overestimated, predicting +1.4 to +2.6pp for every coin against actuals of −0.45 to +1.32pp.)

**Selective cell (rounds 4, 6).** The raw sign-scale predictions are **2.5–3.5× too BIG** against median |actual| (median |pred| 0.155–0.218pp vs median |actual| 0.060–0.069pp) — the opposite of the full-coverage case. Train-fitted linear shrinkage (slope b ≈ 0.134–0.139, stable across all four windows; oracle best scale 0.13–0.17) takes the selective cell's MAE from 0.15–0.21pp to **0.084–0.096pp vs zero 0.088–0.100pp — below zero on all four windows, by 3.1–4.3%** (F7: −6.0 to −7.3%). The breakeven analysis quantifies the tension: at the raw sign scale no direction can pass MAE (breakeven d* = 108–137% — the scale itself is the problem, not the direction); at the median-matched scale the rule would need 68–71% conditional direction and has 63.6–65.2% (fails); at the regression scale it needs only 56–59% and clears by 4–6pp. **The MAE leg is a calibration problem whose solution is to bet small — and the cost of that solution is that the passing predictions are ~0.02–0.03pp.** Median matching fails everywhere it was tried (full-coverage OLS, selective cell, 15m fade). "Predictions too small" is the wrong diagnosis for MAE at every scale tested.

### 2(g) Fees: the ceiling is not tradeable even where it is real

- Calibrated selective predictions are **~0.02–0.03pp** against a **1.8% round-trip fee — ~60–90× too small**. Full-coverage median |pred| is 0.007–0.009pp vs median |actual| 0.051–0.064pp. The F7 rule fires on ~1.3% of minutes (≈19 minutes a day per coin, pooled ≈550 calls/day across the board) with passing predictions of ~0.02–0.03pp.
- The 7-day spot backtest: gross $49.87, fees tallied **$4,033.01 on 46,687 trades**, net **−$3,983.14**. At ~4.6 trades/minute the fee budget of a $50 account is gone in ~2 hours.
- The two 24h runs: run 1 net −3.8% to −18.3% across horizons; run 2 net **−19.6% to −40.8%**. The two horizons that ever beat no-change on both legs (30m/60m, V2 run) lost the most gross (−6.8%/−13.2%) and net (−40.8%/−26.4%).
- The original loop's +2.52% was drift, not skill (§1.1.1); the new loop's net fell every trading round (−$2.71 total) because each round added ~$0.36–$0.72 in tallied fees against ~$0.01–$0.02 of gross movement.
- The fee-floor diagnostic recorded **0 of 28 candidates passing in every round it ran** (round-trip 1.8% vs max |pred| 0.0146% in the new loop). A hard fee floor would freeze the loop in USDC permanently — which is itself the finding: there is no 1-minute trade in this universe that clears its own fee.

---

## 3. What was tried, what each contributed, and what is left

### 3.1 The one open lead: derived 5m direction beats direct 5m — but fails on size

Round 7 found the only replicating positive outside the selective cell: the **derived 5m** (sum of chain steps 1–5) beats the direct 5m model on direction on **all six folds** — OLS +0.30/+1.64pp in Nov, +2.95/+1.60/+0.05/+1.57pp in summer; SIGNOLS +0.38/+1.62pp Nov, +2.33/+1.64/+1.16/+1.28pp summer (derived 51.30/52.11% Nov, 51.18–51.93% summer vs direct 50.92/50.49% Nov, 48.85–50.77% summer). The reading: the 5m return's predictable component is mostly the next minute's return, and the 1m fit (5× the training rows of the 5m fit) isolates it better than a direct 5m fit. F7-selected rows' derived 5m: 59.31/59.44% (Nov) and 56.11–58.35% (summer) — the step-1 F7 edge carries into the 5m sum.

**It is a lead, not a gain, because the size leg fails on all six folds:** derived 5m OLS MAE vs zero — Nov 0.1787/0.2060 vs 0.1694/0.2041; summer R1 0.1430 vs 0.1377, R2 0.1208 vs 0.1084, R3 0.1807 vs 0.1796, R4 0.2016 vs 0.2010 (by 0.3–11% — hairline in R3/R4/FINAL2, wide in FINAL/R1/R2). F7 derived 5m MAE fails ~3× (0.5693/0.4365 vs zero 0.1474/0.1816 Nov). Derived 15/30/60m do not replicate a direction gain over direct. **What it needs before it counts as a gain: a size fix** — a calibration of the derived 5m sums that passes the MAE leg on held-out windows, the way round 4's shrinkage did for the selective 1m cell. That work was not done in any round (the stop rule ended iteration first), and it is the single most concrete unfinished item in the whole programme. It is also, honestly, a small one: even if the size leg passed, the direction gain is +0.3–3.0pp on a ~51% base, at 5-minute turnover against a 1.8% fee.

### 3.2 The stop rule — how iteration ended

Cian's standing discipline: iteration stops when two consecutive rounds add nothing out-of-sample to full-coverage direction **and** nothing to the selective rule.

| Round | Verdict |
|---|---|
| 5 — long history | **No gain (1st).** |
| 6 — troubleshoot + F7 | **Gain (selective, F7). Resets the count.** |
| 7 — volume + recursive chain | **No gain (1st after reset).** |
| 8 — mid-move | **No gain (2nd consecutive). STOP TRIGGERS.** |

Round 8 adds nothing to full-coverage direction (−0.12 to +0.03pp) **and** nothing to the selective rule (F7 flat-to-worse on both held-out windows). **Iteration ends.** The ceilings stand as round 7 left them, and as §0 states them. Nothing in this compilation re-opens the iteration: it is a synthesis of what was already run, and the stop rule's own terms forbid treating a synthesis as a round.

### 3.3 What would have to change for the cap to move

The cap is an information cap. A new model on the same features cannot move it — eight rounds, 19 variants in round 1 alone, interactions, stacking, split fits, per-coin fits, threshold tuning, and calibration all failed to move full-coverage direction by more than ~0.4pp, and the oracle bound says the features themselves cap at ~53%. **What would have to change is a genuinely new information source** — data the backend does not hold today. Sources that were **NOT tested** in any round, honestly listed:

- **Order-book / microstructure data** — bid-ask spread, depth, order flow, trade aggressor side. The one source the round-1 report named as the only route that could in principle move the ceiling. Not in the backend; no order-book feed was ever connected.
- **Cross-exchange prices** — the same coins on other venues (arbitrage / lead-lag across exchanges). Never tested; per Object A standing policy, merging other-exchange data was not done.
- **Derivatives flow** — funding rates, open interest, options positioning. The options work for Owen's directive is a separate research thread (weekend-bridge backtest, scoped not run); no options/funding feature ever entered the direction harness.
- **On-chain flows** — exchange inflows/outflows, whale movements. Never tested.
- **News / sentiment feeds** — headline flow as a feature. The stocks scan watches headlines for alerts, but no news feature was ever put into the crypto direction model.
- **The 45m horizon under the strict harness** — the one thin pre-refinement edge (§1.2.1) was never re-tested walk-forward. It is the only *tested-family* gap, and it is thin (0.003pp MAE) and regime-fragile.

Per the standing Object A policy, a self-serve instant API key (no discretionary approval) is policy-consistent; paid data needs a documented exception; waiting on a provider's discretionary decision is not. None of the above was pursued, and none is recommended here without Cian's order — this report records what would have to change, not a plan to change it. A new source would also have to survive the same discipline that killed the others: past-only, train-only fitting, selection on October folds, confirmation on FINAL/FINAL2 and summer folds, both legs (direction + MAE), and a replication requirement across windows. The 45m re-test is the cheapest such check, if Cian ever wants one.

### 3.4 What was tried, in one line each (for the record)

- Old estimator (lag-1 momentum + BTC drift, end-of-window features): falsified everywhere live and in backtest; 45m the only thin edge.
- V2 no-prior (drop the stale prior): improved direction at 4/5 horizons live, lifted 30m/60m to not-falsified — but lost the most money; 56% did not replicate in backtest.
- V3 slow rotation: cancelled after 1m falsified at round 21; slower horizons never reached n=500.
- Round 1 (19 variants): established the ~53% ceiling and the oracle bound.
- Round 2 (pattern features): the one full-coverage gain — board lead-lag + fade, 49.5% → 52.7% at 1m, 1m-only.
- Round 3 (interactions, stacking, split fits, hybrid): nothing full-coverage; one replicating selective filter (agree + top-decile, ~61%); 5m stacking +0.45pp hair.
- Round 4 (opposition filter + calibration): selective 61.6–62.6%; first selective MAE pass (shrink ~7×).
- Round 5 (2y history): nothing; fold-A collapse has a mechanism (young coins lose their rows).
- Round 6 (troubleshoot + regime + F7): board reversal as the error mechanism; F7 66.25/63.85%; Nov is the strong regime.
- Round 7 (volume + chain): volume is size, not direction; chain dies at step 2; derived-5m lead.
- Round 8 (mid-move): continuation falls with coverage (hindsight only); recognition is a coin flip; stop triggers.
- Live forecasts (12:00, 13:16 2h, 14:02): behaved exactly as the backtest warned; the 12:00 hour scored 38.1% SIGNOLS direction; the 14:02 hour is unscored by Cian's choice.
- Fast predictor + batch mode: the tooling is ~102× faster and bit-identical; it makes the same predictions faster, it does not make better ones.

---

## 4. Methods note

**Walk-forward discipline.** Every refinement round used the same discipline: all features computed past-only from the 1-min backend bars at each prediction bar (the end-of-window `pattern_features.json` is never read); weights, thresholds, and calibration slopes fitted on train only (ridge, λ=10, features standardised on train); selection on October folds A (train Sep 21–Oct 11 → test Oct 11–21) and B (train Oct 1–21 → test Oct 21–31); confirmation on held-out FINAL (train Oct 1–Nov 1 → test Nov 1–11) and FINAL2 (train Oct 1–Nov 11 → test Nov 11–28); summer regime folds R1–R4 (Jul–Oct 2025) from round 6 on. FINAL3 (Nov 28, single day) was computed in round 3 but never used for selection — one day of bars is regime-dominated (30m SIGNOLS 60.71% while OLS_pat is 50.00% with corr −0.41; ORACLE corr 0.49–0.59 from fitting on one day's common move). No variant was chosen using FINAL/FINAL2 numbers, with one stated exception: the round-4 opposition filter was *suggested* by the round-3 error analysis on FINAL+FINAL2, but its *gain* (+2.89/+2.90pp) replicates on the clean selection folds A/B, which played no role in defining it — the finding rests on the folds.

**Plain-sign vs conditional direction.** Plain-sign counts zero actuals as misses (the loop's falsification definition, and the primary number everywhere in this report). Conditional direction excludes zero-actual rows. The two differ most on sparse coins and least on liquid ones; pooled conditional runs ~2–3pp above plain at 1m (e.g. OLS_pat FINAL 52.66% plain / 55.17% conditional). Neither changes any verdict: the best conditional full-coverage number is ~55%, still ~35pp short of 90%.

**The SHIB sparsity artefact.** SHIB scored 19–26% plain direction at 1m in every analysis, including the live loops (13% in the original loop, n=30; 0% in the new loop, n=6; 8.8% in the 7-day backtest, n=7,562). That is not the estimator being systematically wrong about SHIB. SHIB's 1-min feed is sparse: only ~44% of minutes have a bar, so carried-forward closes make **70.6% of its scored 1m rows have an actual return of exactly zero** — and plain-sign counts a zero actual as a miss whatever the prediction. **Conditional on the price actually moving, SHIB scores 68.0%** (round 1, fold A, n=97 moved rows). PEPE (58.1% zero rows, 58.3% conditional), WLFI (50.4% zero, 62.5% conditional), CRO (37.31% plain / 67.11% conditional in round 3) are the same artefact. At 60m, where zero shares shrink to 16–20%, SHIB/PEPE conditional direction falls to 50.0%/44.1% — no edge. The SHIB/PEPE/CRO buy exclusions in the loops were applied on the plain numbers and are themselves testable (the coins are still computed, ranked and scored); the exclusion was never live-tested in a round where it filtered a buy. Sparsity is wider than three coins: 1-min bar presence in the test windows is CRO 37–57%, ASTER 30–41%, BNB ~75%, VVV ~74%. **ASTER contributes zero rows to the 1m pooled fits** — its 90d range features never become finite (history starts 2026-10-07; the 90d rolling window never reaches its min_periods count of 64,800 non-NaN bars by Nov 28). Any feature with a long lookback silently excludes young/sparse coins from a pooled fit. The 1m direction number is a liquid-minutes number on the ~70–82% of rows that are finite in Nov (gap rows never score at all — 10.4% of held-out 1m rows), not a whole-market number.

**The 53-feature correction.** FEATS_PAT4 is **53 features, not 54** as rounds 3–6 recorded. The count was corrected in round 7/8 and verified by the predictor (verify.py check 1: max diff 0.0 over all 53 PAT4 features + boardR/r1/R). No number changes — the feature set is the same; only the count was wrong.

**API nondeterminism.** The Coinbase candles API is slightly nondeterministic for recent minutes: identical requests minutes apart return slightly different closes and bar counts (three identical [17:00,18:00] fetches returned 57, 61, 57 bars; HYPE's 19:00 close read 62.43, then 62.40, then 62.43 across three fetches 19:09–19:13 UTC, ±0.05%). Conclusions are unaffected — HYPE's actual 60-min return is +0.58 to +0.63pp either way — but a live re-fetch cannot reproduce a past forecast to 1e-6. The frozen inputs (`verify_cache_2026-11-28-1200.npz`) are the only "same inputs" that exist; the 13:16 forecast drifts up to 0.50pp SIGNOLS on live re-fetch for this reason. The backend's 1-min bars are also not the final word for recent minutes: the hourly top-up sometimes writes a bar while its candle is still forming (vol 0, close = last trade), and the API later finalises it slightly differently (72 bars differed over the hour before the 12:00 forecast). The predictor takes the last 60 minutes authoritatively from the live API for this reason.

**The deadzone scorer is an artefact at short horizons.** The ±0.02pp dead zone makes 1-minute direction print 18.0% (plain-sign 45.0%) because **99.5% of predictions fall inside the dead zone** (median |prediction| ~0.005pp). The same class of error affected the 15-minute scorer (deadzone 22.3–24% vs plain 46.7–55.5%). Deadzone numbers must never be quoted as direction; plain-sign is primary, deadzone (tightened to 0.0005pp) secondary only.

**The falsification rule.** n ≥ 500 scored rows, MAE ≥ zero-change MAE **or** plain-sign direction ≤ 50% → stop rotating. It worked as a detector every time it fired (the next 914 observations after the original loop's round-41 trigger confirmed it at 42.5% direction, MAE worse than zero). It failed once as a gate: in the original loop the flag only relabelled status and the live branch never checked it (35 rounds, 90 sells/90 buys after falsification). The gate was fixed and tested afterwards; the new loop and the five-horizon runs honoured it (the V2 run's 1m/5m/15m stopped at falsification; 30m/60m never falsified and were stopped for the compile).

**What this report does not do.** It does not recompute any backtest from scratch (the task's instruction, and the right one — the harness JSONs are the record). It does not re-litigate the futures decision (dropped by Cian 2026-11-25) or the options sleeve (investigated, kept out of all loops, unbuilt and optional). It does not propose a loop: no variant in this compilation meets the 90% target, and the best honest variant's own reports all leave the loop decision to Cian with the plain statement that it is a measurement result, not a tradeable edge.

---

## 5. Sources, verification, and what could not be verified

### 5.1 Sources read in full for this compilation

- `~/workspace/research/paper-1min-loop-postmortem-2026-11-25.md`
- `~/workspace/research/all-predictions-compiled-2026-11-25.md` (+ `compile_all_predictions.py` / `all_predictions_summary.json`)
- `~/workspace/research/new-loop-accuracy-2026-11-25.md`
- `~/workspace/research/paper-multi-24h-2026-11-26.md`, `~/workspace/research/paper-multi-24h-2026-11-27.md`
- `~/workspace/research/method-refinement-2026-11-28.md` (round 1) and `method-refinement-round2` … `round8-2026-11-28.md`
- `~/workspace/research/hour-forecast-2026-11-28-1203.md` + `.../method-refinement-2026-11-28-round7/hour_forecast_2026-11-28-1203_comparison.md` (+ `hour_forecast_2026-11-28-1203_comparison_final.json`)
- `~/workspace/research/hour-forecast-2026-11-28-1320-2h.md` (+ `predictor/replay_120step_peak_20261128-1916.json`, `predictor/base_rate_2h_2p5_20261128.json`)
- `~/workspace/research/hour-forecast-2026-11-28-1402.md`
- `~/workspace/goals/coinbase-price-tracker/hidden_files/paper-multi/predictor/README.md` (+ `benchmark_batch_20261128.json`)
- V3 Log Book entry, https://app.notion.com/p/4263c519147b81588315fe50b01711b1 (for the cancellation order and context; the numbers were verified from the frozen `state.json` files, not from the entry)

### 5.2 Numbers verified against source JSONs in this compilation

- Spot 1-min backtest: n=226,997, MAE 0.0906 vs 0.0904, direction 45.73%, gross $49.871, fees $4,033.01, net −$3,983.14, 46,687 trades (`backtest-1min-spot-2026-11-25.json`).
- Long/short backtest, base variant: n=226,141, MAE 0.0906 vs 0.0904, direction 45.71% (`backtest-1min-longshort-2026-11-25.json`).
- 12:00 hour forecast comparison: HYPE pred SIGNOLS 1.0058 / OLS 1.4471, actual +0.6267pp, rank 2; BCH +1.3230pp rank 1; pooled SIGNOLS 8/21 = 38.1%, OLS 18/21 = 85.7%, OLS MAE 1.9735 vs zero 0.3052, SIGNOLS MAE 0.7072, Spearman +0.334, step-1 6/19 = 31.6%; chain-vs-direct head-to-head (chain SIGNOLS 38.1% / 0.7072; direct 14.3% / 0.3684 SIGNOLS, 0.3587 OLS; direct H=60 backtest 51.64%, MAE 0.6731 vs 0.6631, n=11,832) — all from `hour_forecast_2026-11-28-1203_comparison_final.json`.
- 2-hour peak replay: HBAR peak +0.6671pp at step 12, 13:28 CST; qualifiers ≥ +2.5pp: none; replay vs saved forecast max |diff| 4.8e-05pp (`replay_120step_peak_20261128-1916.json`). Base rate: 37.57%, 1,079/2,872 windows (`base_rate_2h_2p5_20261128.json`).
- Batch benchmark: naive 1,225s extrapolated; batched 12.0s warm / 11.9s (120-step) / 11.9s with one shared fetch (`benchmark_batch_20261128.json`).
- V3 run: 1m round 21, falsified, n=504, MAE 0.0749 vs 0.0746, direction 48.21%, gross $49.9248, fees $0.1793, net $49.7455; 5m round 6 n=141 dir 54.6%; 15m round 3 n=58 dir 67.2%; 30m round 2 n=29 dir 75.9%; 60m round 2 n=29 dir 79.3% (frozen `state.json` files).
- `patterns_lessons.json` v11, 46 lessons, md5 `e829d9cc4406cc3787423367142e3272` — verified unchanged (see §5.4).

### 5.3 Numbers that could NOT be verified against a source (listed, not repeated as fact)

- **The 1-minute dry run quoted in conversation (MAE 0.217pp vs 0.216pp zero-change, direction 27.8%).** It appears in no file on disk (searched in both scoring write-ups, all three scoring JSONs, the daily log, and the paper-1min files — per the postmortem's appendix). The live loop's outcome confirms its substance, not its exact figures. This report cites it only as "reported, not verified."
- **Backtest per-minute rows were not retained**, so the backtest MAE/direction figures are quoted from the backtest JSONs, not re-derived. The backtest code path is the loop's own formula, verified by reading (per the 2026-11-25 compilation's appendix).
- **The 1520Z write-up's plain-sign figures (57/54/63/60%)** differ from the recompute of the same file (55.5/52.6/62.8/60.0%) by ≤1.5pp, a denominator convention on actual==0 rows; the recomputed figures are used here.
- **The $51.82 no-USDC-rule counterfactual** in the original-loop postmortem is an estimate (it prices exited coins at re-entry minutes but cannot replay what the re-entry buys would have been). The −$0.56 excursion total itself is exact for the 134 matched pairs.
- **The new loop's fee extrapolation** (~108 trading rounds to consume $50 at $0.465/round) assumes the round 6–11 churn rate holds; it is an extrapolation, not a measurement.
- **Round-41 scoring snapshot** (n=500, MAE 0.1117 vs 0.1119, direction 49.6%) is recomputed from `scores.jsonl` row order, not from a state snapshot taken at 19:51Z — `state.json` holds only the final frozen state. The oversight's 19:49Z read (469 scored, direction 51.0%) corroborates the approach.
- **The 45m edge's per-coin numbers** (UNI 69.6%, etc.) rest on n=23 per coin and the One Clock scoring files; they were recomputed in the 2026-11-25 compilation, not re-verified in this one.

### 5.4 patterns_lessons.json — no update (deliberate)

`patterns_lessons.json` **stays v11** (46 lessons, md5 `e829d9cc4406cc3787423367142e3272`, verified on the paper-1min copy before and after this compilation). No new lesson is earned by this synthesis: every empirical finding in it is already recorded as L1–L46 and Crypto Patterns 1–29. The synthesis adds a *compilation* of those findings and the ceiling argument that ties them together — that argument is itself the standing verdict from round 1 onward ("an information gap, not a modelling gap"), not a new lesson. Bumping the version for the sake of it would dilute the file's meaning as a record of earned findings. The one candidate considered and rejected: "the ceiling is established by eight independent empty sources" — rejected because it restates L1–L46 in aggregate; a lesson earns its place by being a new falsifiable finding, and this is a summary of findings already recorded.

---

*Paper only. No loop was restarted, no loop code was changed, no cron was created, no new refinement round was run. The iteration ended on its own stop rule at round 8; the ceilings stand at full-coverage 1m 52.8% and selective F7 66.25%/63.85% at ~1.3% coverage; 90% is out of reach by ~24pp selective and ~37pp full-coverage on these bars.*
