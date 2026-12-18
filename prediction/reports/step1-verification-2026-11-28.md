# Step-1 verification — 2026-11-28 live predictions, error analysis, fix tests

Paper only. No loop restarted, no loop code changed, no predictor code
edited, no cron created, no mail sent. Scripts and scored data are
preserved under `paper-multi/step1-verification-2026-11-28/` (copied
from /tmp after the run so a VM replacement cannot take them).

## Verdict up front

- **Today's pooled step-1 accuracy (n=1,242, 74 bars, 18:00–20:02 UTC):**
  SIGNOLS 52.58% direction (cond 56.34%), MAE 0.1059pp vs zero 0.0556pp
  (fails); OLS 51.05% direction (cond 54.70%), MAE 0.0556pp vs zero
  0.0556pp (exact tie). Both sit on the backtested ceiling (full-coverage
  1m 52.8%) — today is a normal day, not an outlier.
- **Selective cells held up:** F7 n=36, 69.44% direction both variants;
  F7 OLS MAE 0.0481 vs zero 0.0521 (beats zero); F7 calibrated SIGNOLS
  MAE 0.0472 vs 0.0521 (−9.3%). Base selective n=88, 65.91% direction.
- **Top error finding:** the misses are board reversals, not bad coins.
  On wrong calls the board's sign also flipped 58.7% of the time; three
  whole-board minutes (18:53, 19:08, 19:15 UTC) went 0–14% with the
  model unanimously long. The "systematically wrong coins" (PEPE/SHIB)
  are a scoring artefact: their conditional direction is 59–79% — the
  low plain direction is zero-actual minutes on coins that barely trade.
- **One fix clears the bar: C1+C4 — board-agreement filter plus dropping
  sparse coins, on the OLS variant.** Direction 54.53%/54.55% on FINAL/
  FINAL2 (base OLS 52.77%/52.36%), MAE beats zero on both windows,
  replicated on all four folds. The gain is modest (+1.8/+2.2pp
  direction, MAE beats zero by ~1%) and changes nothing about
  tradeability. Everything else tested failed, including the tempting
  ones: flipping predictions after big board moves makes direction
  WORSE (50.39%/49.54%), and flipping PEPE/SHIB loses.

## 1. What was scored

**Prediction files (2026-11-28, UTC; CST = UTC−6).** 11 single-chain
forecasts: `predict_20261128-1800, -1803, -1814, -1820, -1824, -1827,
-1836, -1853, -1916, -1923, -2002.json`. 3 batch files:
`batch_20261128-1800_20261128-1805_60step.json` (6 bars),
`batch_20261128-1824_20261128-1923_120step.json` (60 bars — the 120-step
file used, not the 240-step file; a 240-step chain's first 120 steps are
the 120-step chain, verified 0.00 diff in the batch work),
`batch_20261128-1957_20261128-2002_60step.json` (6 bars). 74 unique bars,
1,316 pooled rows before scoring.

**Actual convention.** Actual for bar k = (close[k+1] − close[k]) /
close[k] × 100 (pp), exactly the convention in the 12:00 comparison
note. Rows with no k+1 bar are unscorable and are never counted as
misses: 74 of 1,316 rows (5.6%).

**Actuals source.** Fresh fetch of Coinbase 1-min candles for
2026-11-28 18:00–20:10 UTC via `pklib.fetch_window` (the predictor's
own fetch code). All 29/29 coins returned bars — no cache fallback was
needed. Same source for close[k] and close[k+1].

**Dedupe.** (coin, bar k) counted once: single-chain rows win on
overlap with batch rows (the single was the live run at that time; the
batch was computed after the fact on the later cache). 165 overlapping
rows differ by at most 0.1938pp SIGNOLS / 0.0243pp OLS — live-cache
drift from later API rewrites (replica noise), already documented in
the predictor README; it does not change any pooled number by more
than ~0.1pp.

**Past-only confirmation for batch bars.** `predict.py::tail_features`
slices `grid[s0:k+1]` — features at bar k use bars ≤ k only — and
`tail_features_multi` gives every batch bar ≥95 days of warm-up with
the same slice rule. `verify.py` check 1 confirmed tail-slice features
match full-grid features at bar k to max diff 0.0. Batch features are
past-only in time; one honest caveat: closes at bars ≤ k may reflect
later API revisions (the overlap drift above), not later bars. No bar's
features leak bars after k. All 2026-11-28 bars are out-of-sample vs
the frozen weights (fitted on FINAL2 train 2026-10-01..2026-11-11).

## 2. Task 1 — scores

### Pooled (deduped, single wins on overlap), n=1,242

| variant | n | direction | cond. | MAE pp | zero MAE pp | beats zero | corr | pred+ | act+ |
|---|---|---|---|---|---|---|---|---|---|
| SIGNOLS | 1,242 | 52.58% | 56.34% | 0.1059 | 0.0556 | No | 0.0498 | 51.7% | 48.6% |
| OLS | 1,242 | 51.05% | 54.70% | 0.0556 | 0.0556 | No (tie) | −0.0142 | 54.1% | 48.6% |

Standard error on direction ≈ 1.42pp. SIGNOLS direction is within
0.2pp of the backtested 52.8% ceiling; OLS is 1.7pp below its
backtested 52.4–52.8% but inside noise. Zero-actual rows: 83/1,242
(6.7%) — the plain-vs-conditional gap.

### Batch-only pooled, n=1,205

| variant | n | direction | cond. | MAE pp | zero MAE pp | beats zero | corr |
|---|---|---|---|---|---|---|---|
| SIGNOLS | 1,205 | 53.11% | 56.69% | 0.1057 | 0.0550 | No | 0.0631 |
| OLS | 1,205 | 51.37% | 54.83% | 0.0549 | 0.0550 | Yes (+0.0001) | 0.0231 |

Batch-only and pooled agree to within 0.5pp — the batch bars are not
a different population.

### Per-file (SIGNOLS / OLS; per-file n = deduped rows in that file's bar range)

| file (UTC) | n | SIGNOLS dir / cond / MAE vs zero | OLS dir / cond / MAE vs zero |
|---|---|---|---|
| single 18:00 (12:00 CST fcst) | 19 | 31.6% / 35.3% / 0.1550 vs 0.0312 | 31.6% / 35.3% / 0.0402 vs 0.0312 |
| single 18:03 | 16 | 56.2% / 60.0% / 0.0966 vs 0.0614 | 43.8% / 46.7% / 0.0627 vs 0.0614 |
| single 18:14 | 17 | 23.5% / 33.3% / 0.1023 vs 0.0197 | 29.4% / 41.7% / 0.0267 vs 0.0197 |
| single 18:20 | 18 | 61.1% / 68.8% / 0.1673 vs 0.1345 | 61.1% / 68.8% / 0.1312 vs 0.1345 |
| single 18:24 | 16 | 68.8% / 73.3% / 0.0699 vs 0.0349 | 62.5% / 66.7% / 0.0336 vs 0.0349 |
| single 18:27 | 20 | 60.0% / 63.2% / 0.1091 vs 0.0680 | 55.0% / 57.9% / 0.0685 vs 0.0680 |
| single 18:36 | 18 | 50.0% / 52.9% / 0.0675 vs 0.0515 | 38.9% / 41.2% / 0.0531 vs 0.0515 |
| single 18:53 | 14 | 0.0% / 0.0% / 0.2067 vs 0.0415 | 0.0% / 0.0% / 0.0651 vs 0.0415 |
| single 19:16 | 18 | 72.2% / 72.2% / 0.1218 vs 0.0551 | 83.3% / 83.3% / 0.0434 vs 0.0551 |
| single 19:23 | 17 | 41.2% / 46.7% / 0.0816 vs 0.0264 | 35.3% / 40.0% / 0.0297 vs 0.0264 |
| single 20:02 | 19 | 47.4% / 56.2% / 0.0939 vs 0.0279 | 36.8% / 43.8% / 0.0315 vs 0.0279 |
| batch 1800–1805 | 96 | 50.0% / 53.9% / 0.1079 vs 0.0477 | 50.0% / 53.9% / 0.0491 vs 0.0477 |
| batch 1824–1923 | 1,011 | 52.8% / 56.3% / 0.1064 vs 0.0567 | 50.8% / 54.2% / 0.0567 vs 0.0567 |
| batch 1957–2002 | 98 | 55.1% / 59.3% / 0.0866 vs 0.0445 | 55.1% / 59.3% / 0.0431 vs 0.0445 |

The 12:00 forecast step-1 reproduces the earlier comparison exactly
(6/19 = 31.6%). Single-file readings swing 0–83% on n≈14–20 — that
is per-bar noise (se ≈ 11pp), not signal; the pooled n=1,242 is the
reading that matters.

### Selective cells (pooled)

| cell | n | direction | cond. | MAE pp | zero MAE pp | beats zero |
|---|---|---|---|---|---|---|
| F7 SIGNOLS | 36 | 69.44% | 69.44% | 0.1941 | 0.0521 | No |
| F7 OLS | 36 | 69.44% | 69.44% | 0.0481 | 0.0521 | Yes |
| F7 calibrated SIGNOLS | 36 | — | — | 0.0472 | 0.0521 | Yes (−9.3%) |
| AGREE_OPP_TOP10 SIGNOLS | 88 | 65.91% | 66.67% | 0.2074 | 0.0842 | No |
| AGREE_OPP_TOP10 OLS | 88 | 65.91% | 66.67% | 0.0803 | 0.0842 | Yes |
| AGREE_OPP_TOP10 calibrated | 88 | — | — | 0.0786 | 0.0842 | Yes (−6.7%) |

Calibration is the train-fitted a + b·pred (a=0.0016, b=0.1386).
F7 today (69.44%, n=36) is above its backtested 66.25%/63.85% but
inside noise (se 7.7pp).

### Per-coin (pooled SIGNOLS)

| coin | n | direction | cond. | MAE vs zero | corr | note |
|---|---|---|---|---|---|---|
| BTC | 74 | 59.46% | 59.46% | 0.0901 vs 0.0244 | 0.049 | |
| ETH | 74 | 62.16% | 63.89% | 0.0858 vs 0.0256 | 0.259 | |
| LTC | 74 | 50.00% | 50.00% | 0.0820 vs 0.0360 | 0.160 | |
| SOL | 74 | 50.00% | 58.73% | 0.0768 vs 0.0324 | 0.155 | |
| XLM | 74 | 59.46% | 60.27% | 0.0876 vs 0.0330 | 0.342 | |
| XRP | 74 | 51.35% | 54.29% | 0.0782 vs 0.0309 | 0.195 | |
| ZEC | 74 | 40.54% | 40.54% | 0.1408 vs 0.0850 | −0.036 | ~1.7σ below 50% |
| ADA | 68 | 51.47% | 55.56% | 0.0890 vs 0.0358 | 0.092 | |
| HYPE | 65 | 40.00% | 47.27% | 0.1191 vs 0.0646 | 0.012 | ~1.6σ below 50% |
| AVAX | 63 | 52.38% | 67.35% | 0.0801 vs 0.0360 | 0.224 | |
| LINK | 63 | 49.21% | 53.45% | 0.1001 vs 0.0420 | 0.207 | |
| SUI | 57 | 50.88% | 55.77% | 0.0895 vs 0.0457 | 0.075 | |
| BCH | 57 | 43.86% | 45.45% | 0.1853 vs 0.1212 | 0.020 | |
| TAO | 56 | 53.57% | 56.60% | 0.0975 vs 0.0581 | 0.135 | |
| NEAR | 55 | 61.82% | 64.15% | 0.1050 vs 0.0684 | 0.243 | |
| ONDO | 53 | 60.38% | 61.54% | 0.0828 vs 0.0393 | 0.301 | |
| VVV | 52 | 57.69% | 58.82% | 0.1166 vs 0.0655 | 0.123 | |
| DOGE | 46 | 41.30% | 54.29% | 0.0953 vs 0.0301 | −0.106 | plain/cond gap = zero rows |
| HBAR | 45 | 62.22% | 70.00% | 0.0913 vs 0.0601 | 0.291 | |
| QNT | 19 | 57.89% | 57.89% | 0.1243 vs 0.0797 | 0.197 | |
| WLFI | 17 | 58.82% | 58.82% | 0.5694 vs 0.5777 | 0.015 | rallying; mean act +0.318pp |
| UNI | 3 | 100.00% | 100.00% | 0.1429 vs 0.0401 | — | too few |
| AAVE | 3 | 33.33% | 33.33% | 0.0883 vs 0.0362 | — | too few |
| BNB | 1 | 0.00% | 0.00% | 0.1851 vs 0.0399 | — | too few |
| PEPE | 1 | 0.00% | — | 0.1750 vs 0.0000 | — | too few |

No coin with n≥20 is far from 50% beyond ~1.7σ. ZEC (40.5%) and
HYPE (40.0%) are the weakest but not significant — and on the harness
(see §4) ZEC scores 52.8–53.5% and HYPE 49.4–50.6% plain across all
four folds, so today was a wobble, not a coin effect. F7 coins pooled
53.0% vs non-F7 52.0% at full coverage — no difference.

## 3. Task 2 — error analysis (numbers, not impressions)

**1. No sign bias.** SIGNOLS predicted up on 51.7% of rows vs 48.6%
actual up; OLS 54.1% vs 48.6%. Mean pred +0.0067pp (SIGNOLS) /
+0.0010pp (OLS) vs mean actual +0.0070pp. The model is not skewed.

**2. Calibration: SIGNOLS too big, OLS too small — and neither scale
fixes it.** Mean |pred| SIGNOLS 0.0941pp vs mean |actual| 0.0556pp
(1.69× too big; median 0.0814 vs 0.0348). Mean |pred| OLS 0.0107pp
vs 0.0556pp (0.19×, ~5× too small; median 0.0084). Oracle linear
scale fitted on today's rows only (descriptive, not a fix): SIGNOLS
b=0.053 (MAE at b: 0.0553 vs zero 0.0556 — barely beats zero), OLS
b=−0.081 (negative — pure noise, corr −0.014). Today's optimal
SIGNOLS shrink (0.053) is far stronger than the train calibration
(0.1386), which is why the calibrated F7 MAE beats zero by 9.3% while
the uncalibrated SIGNOLS MAE fails by ~2×. No rescale changes
direction, so rescaling alone can never clear the fix bar.

**3. |pred| does not separate right from wrong.** |pred| decile vs
plain direction: 52.4 / 45.6 / 54.0 / 46.8 / 50.8 / 56.9 / 50.4 /
55.6 / 59.7 / 53.6% (deciles 1–10). No monotone pattern; the top
decile is best (59.7%) but decile 2 is worst (45.6%). Mean |pred| on
hits 0.0959 vs misses 0.0935 — identical. Confidence does not help
at full coverage today (the top-decile effect only exists inside the
selective cell, as rounds 4/6 established).

**4. Board reversal is the miss mechanism.** On the 506 wrong
SIGNOLS calls, the board's sign agreed with the actual on only 41.3%
— i.e. the board flipped too on 58.7% of misses. On the 653 right
calls the board agreed with the actual 66.6% of the time. Board alone
as a predictor: 51.85% direction; corr(boardR, actual) = 0.029;
corr(pred, boardR) = 0.425. The model loads on the board, and when
the board reverses, the model reverses with it. Predictions agree
with the board on 63.2% of rows; agreement rows score 55.41%,
disagreement rows 47.70% (below chance). This is the same BOARD
REVERSAL mechanism round 6 found (71–74% flip on wrong selective
calls) — today it is 58.7% at full coverage.

**5. Whole-board reversal minutes dominate the damage.** Per-bar
direction swings 0–84% (n≈14–20/bar). The three worst minutes are
all unanimous-long reversals:
- 18:53 UTC: 0/14, pred+ 100%, act+ 0%, mean pred +0.1652, mean act
  −0.0415, boardR ≈ +0.13 for every coin (the board had just risen
  0.13pp the prior minute; the market fell instead).
- 19:15 UTC: 1/17 (6%), pred+ 94%, act+ 0%, mean pred +0.2109, mean
  act −0.0955.
- 19:08 UTC: 2/14 (14%), pred+ 93%, act+ 7%, mean pred +0.2009, mean
  act −0.0943.
The best minutes are the mirror image (18:37: 84%, act+ 100%;
18:39: 79%; 19:00: 74%; 19:22: 80%). First half of the session 52.8%
(n=623) vs second half 52.3% (n=619) — no time-of-day effect. The
model chases the board's last return; on minutes when the board
itself reverses, everything is wrong together.

**6. Sparsity is a coverage story, not an accuracy story.**
BNB/AAVE/PEPE/UNI/CRO/ASTER/ENA/SHIB almost never produce a step-1
prediction at all (features NaN at k — their last bar is stale):
1–7 scored rows each out of 1,316. Of the rows that were predicted,
unscorable (no k+1 bar) rates run 0–75% (PEPE 3/4, UNI 4/7, QNT
6/25, BCH 11/68, HBAR 7/52, DOGE 7/53). Dropping sparse coins can
only move the pooled numbers by ~1pp at most — but see §4, finding 8.

**7. WLFI rallied through the model.** 17 scored rows, actual up on
82.4%, mean actual +0.3176pp/min (largest: +2.1340pp at 19:14,
+1.2397pp at 19:20). Model mean pred −0.0177pp, pred+ 52.9%. A
sparse coin in a fast rally is invisible to a past-only 1-minute
model — no fix in this set addresses it.

**8. Misses are not bigger moves or bigger predictions.**
Mean |actual| on hits 0.0575pp vs misses 0.0622pp; mean |pred| on
hits 0.0959 vs misses 0.0935. Errors are diffuse, exactly as rounds
3/6 found — there is no pocket (hour, vol regime, sign, size) where
the model is systematically wrong in a separable way.

## 4. Task 3 — fix tests on the held-out harness

**Protocol.** Round 1–8 discipline: past-only features, ridge λ=10
on the 53 PAT4 features, weights refit per fold on the fold's train
window, thresholds fitted on train only, selection on October folds
A/B, confirmation on FINAL (Nov 1–10) and FINAL2 (Nov 11–28).
Folds: A train Sep 21–Oct 11 / test Oct 11–21; B train Oct 1–21 /
test Oct 21–31; FINAL train Oct 1–Nov 1 / test Nov 1–11; FINAL2
train Oct 1–Nov 11 / test Nov 11–28. **Bar: a fix counts only if it
improves BOTH direction and MAE-vs-zero on BOTH FINAL and FINAL2,
against the corresponding base cell.**

**Harness validation.** The refit reproduces round 6 exactly: FINAL
full SIGNOLS 52.79% / OLS 52.77% (ref 52.79/52.76), F7 66.22% (ref
66.25%); FINAL2 full 52.37%/52.36% (ref 52.37/52.36), F7 63.80% (ref
63.85%). The test bed is the same one the ceilings were measured on.

**Candidates** (each motivated by §3):
- C1 agreement-only: score only rows where sign(pred) == sign(boardR).
- C2 agreement + |pred| ≥ train q90 (no opposition requirement).
- C3a flip pred where |boardR| > train q80; C3b exclude those rows;
  C3c damp pred ×0.5 there.
- C4 drop sparse coins (train bar-presence < 0.9; per fold drops
  AAVE, ASTER, BCH, BNB, CRO, PEPE, SHIB, VVV, WLFI).
- C5a drop / C5b flip coins with direction < 45% (n≥100) on the
  prior fold's test window (past-only selection).
- C6 recalibration: b fitted on ALL train rows vs on selective rows
  only (calibrated MAE on the F7 / base-selective cells).
- Combos: C1+C4 (agreement + sparse-drop), C1 calibrated SIGNOLS.

### Results — FINAL / FINAL2 (direction % | MAE vs zero MAE)

| cell | FINAL | FINAL2 | verdict |
|---|---|---|---|
| base full SIGNOLS | 52.79% \| 0.1140 vs 0.0773 | 52.37% \| 0.1296 vs 0.0931 | base |
| base full OLS | 52.77% \| 0.0768 vs 0.0773 ✓ | 52.36% \| 0.0925 vs 0.0931 ✓ | base |
| base sel AGREE_OPP_TOP10 | 62.60% \| 0.1957 vs 0.0882 | 61.57% \| 0.2095 vs 0.1000 | base |
| base sel F7 | 66.22% \| 0.1849 vs 0.0710 | 63.80% \| 0.2000 vs 0.0853 | base |
| C1 agree SIGNOLS | 54.72% \| 0.1162 vs 0.0753 ✗ | 54.17% \| 0.1303 vs 0.0911 ✗ | direction ✓, MAE ✗ |
| **C1 agree OLS** | **54.32% \| 0.0740 vs 0.0748 ✓** | **54.02% \| 0.0907 vs 0.0915 ✓** | **PASSES both legs, both windows** |
| C2 agree+top10 SIGNOLS | 60.88% \| 0.2060 vs 0.0941 ✗ | 58.95% \| 0.2263 vs 0.1103 ✗ | worse than base sel; MAE ✗ |
| C3a flip big-board SIGNOLS | 50.39% \| 0.1189 vs 0.0773 ✗ | 49.54% \| 0.1360 vs 0.0931 ✗ | direction WORSE |
| C3a flip big-board OLS | 50.38% \| 0.0778 vs 0.0773 ✗ | 49.47% \| 0.0938 vs 0.0931 ✗ | direction WORSE |
| C3b excl big-board SIGNOLS | 52.47% \| 0.1035 vs 0.0680 ✗ | 52.14% \| 0.1155 vs 0.0822 ✗ | direction slightly worse |
| C3c damp big-board SIGNOLS | 52.79% \| 0.1069 vs 0.0773 ✗ | 52.37% \| 0.1195 vs 0.0931 ✗ | direction unchanged (scale ≠ sign) |
| C4 drop sparse SIGNOLS | 53.01% \| 0.1116 vs 0.0752 ✗ | 52.75% \| 0.1269 vs 0.0912 ✗ | +0.2/+0.4pp, MAE ✗ |
| C4 drop sparse OLS | 52.97% \| 0.0747 vs 0.0752 ✓ | 52.76% \| 0.0906 vs 0.0912 ✓ | passes, but +0.2/+0.4pp only |
| C5a drop past-wrong SIGNOLS | 53.01% \| 0.1132 vs 0.0765 ✗ | 52.54% \| 0.1291 vs 0.0926 ✗ | +0.2/+0.2pp, MAE ✗ |
| C5b flip past-wrong SIGNOLS | 52.68% \| 0.1143 vs 0.0773 ✗ | 52.29% \| 0.1299 vs 0.0931 ✗ | direction worse |
| **C1+C4 OLS** | **54.53% \| 0.0718 vs 0.0726 ✓** | **54.55% \| 0.0890 vs 0.0899 ✓** | **PASSES; best of the passing cells** |
| C1+C4 SIGNOLS | 55.01% \| 0.1135 vs 0.0730 ✗ | 54.74% \| 0.1271 vs 0.0894 ✗ | direction best, MAE ✗ |
| C1 calibrated SIGNOLS | 54.72% \| 0.0744 vs 0.0753 ✓ | 54.17% \| 0.0902 vs 0.0911 ✓ | PASSES (calibration fixes the MAE leg) |
| C6 recal b_all vs b_sel (F7 MAE) | 0.0659 vs 0.0659 | 0.0804 vs 0.0802 | no difference |

C1+C4 OLS on the selection folds too: A 53.43% (base OLS 53.04%),
MAE 0.0778 vs zero 0.0783; B 54.83% (base 53.27%), MAE 0.0762 vs
0.0769. Same sign on all four folds. Today's live sample
independently confirms C1: agreement rows 53.98% OLS direction
(vs 51.05% full) with MAE 0.0527 vs zero 0.0532; disagreement rows
44.33% (below chance) and MAE fails.

**Per-candidate verdicts.**
- **C1 (board agreement) is the real finding.** Agreement rows beat
  the full-coverage base on direction by +1.6/+1.7pp (OLS) and
  +1.9/+1.8pp (SIGNOLS) on FINAL/FINAL2, and by +0.3/+1.2pp on A/B.
  The OLS variant also passes the MAE leg; SIGNOLS needs the
  train-fitted calibration to pass it (calibrated C1-SIGNOLS MAE
  beats zero on all four folds: 0.0768/0.0801/0.0744/0.0902 vs zero
  0.0774/0.0808/0.0753/0.0911).
- **C4 (drop sparse) helps a little and stacks with C1.** Alone it
  is +0.2/+0.4pp; with C1 it adds +0.2/+0.5pp over C1 alone and
  improves MAE slightly. The coins it drops are the ones that
  contribute zero-row misses and mostly no predictions anyway.
- **C3 (fade the big board) is refuted.** Flipping after a large
  |boardR| drops direction below 50% on both windows and both
  variants. Today's 18:53/19:08/19:15 minutes were vivid but not
  representative: on average the board does NOT reverse after a big
  move — excluding big-board rows (round 6's F6, re-confirmed here
  as C3b) does not help either. Do not fade the board.
- **C5 (drop/flip past-wrong coins) fails — and the reason is worth
  recording.** PEPE's plain direction is 29.34% (A, n=1,060),
  33.67% (B, n=3,819), 32.83% (FINAL, n=2,888) and SHIB's 26.36%
  (A, n=129) — they look systematically wrong. But their
  CONDITIONAL direction is 59–67% (PEPE), 73–79% (SHIB), 53–77%
  (WLFI): when these coins actually move, the model is right more
  often than not. The low plain direction is the zero-actual rows
  (43–57% of PEPE rows, 67–80% of SHIB rows have zero return — the
  coin did not trade that minute, and a zero counts as a miss under
  plain-sign scoring). Flipping them destroys good conditional
  calls, which is why C5b loses. This is the round-1 SHIB finding
  again, now quantified per coin per fold. ZEC/HYPE, the weakest
  coins today, show plain ≈ conditional on the harness (ZEC
  52.8–53.5%, HYPE 49.4–50.6%) — no artefact, no coin effect, just
  a one-day wobble.
- **C6 (recalibration) is a non-event.** b fitted on all train rows
  (0.118–0.135) vs selective rows only (0.133–0.139) gives
  indistinguishable calibrated MAE. The existing calibration already
  captures it.
- **C2 (agreement + top decile, no opposition) is worse than the
  selective rule** (60.88%/58.95% vs base sel 62.60%/61.57%). The
  opposition condition in AGREE_OPP_TOP10 earns its place.

## 5. Recommendation

**Apply one fix to future step-1 calls: C1+C4 on the OLS variant
(or, equivalently, C1 with the train-fitted calibration on SIGNOLS).**

- Rule: emit a step-1 call only when sign(pred) == sign(boardR), and
  only for coins with train bar-presence ≥ 0.9 (drops ASTER, BNB, CRO,
  PEPE, SHIB, VVV, WLFI, plus AAVE/BCH on some folds).
- Held-out evidence: direction 54.53% (FINAL) / 54.55% (FINAL2) vs
  base OLS 52.77% / 52.36%; MAE 0.0718 vs zero 0.0726 / 0.0890 vs
  0.0899 (beats zero both windows); same sign on folds A (53.43%)
  and B (54.83%); today's live sample confirms it independently
  (agreement rows 53.98% vs 51.05% full, MAE beats zero).
- What it does not do: it does not touch the selective F7 cell (it
  already requires agreement) — F7 stays the best direction at
  66.25%/63.85%. It does not fix board-reversal minutes, WLFI-type
  rallies, or the size problem: MAE beats zero by only ~1%, and
  predictions are ~0.01pp against a 1.8% round-trip fee, so nothing
  here is tradeable. Direction is 54.5%, still ~35pp from 90%.
- The stop rule stands: this is a verified filter on the existing
  model, not a reopening of the refinement iteration and not a new
  model. No other candidate cleared the bar, and two tempting ones
  (fade the board, flip the "wrong" coins) were refuted with numbers.

## Appendix — files and reproducibility

- Scored rows: `paper-multi/step1-verification-2026-11-28/
  scored_step1_today.json` (1,316 rows with predictions, boardR, r1,
  selective flags, actuals).
- Fix tests: `paper-multi/step1-verification-2026-11-28/
  fix_tests_step1.json` (all cells, all four folds).
- Scripts (same folder): `score_step1_today.py` (fetch + score),
  `error_analysis_step1.py`, `test_fixes_step1.py` (harness fix
  tests), `percoin_cond_check.py`.
- Harness references: `method-refinement-2026-11-28-round6/
  wf8_fixes_2026-11-28.json` (base numbers reproduced to ≤0.05pp),
  `method-refinement-2026-11-28-round3/wf_harness5.py` (features,
  folds, eval), `predictor/verify.py` (checks 1–3).
- Compiled ceilings: `~/workspace/research/
  prediction-data-compiled-2026-11-28.md`.
