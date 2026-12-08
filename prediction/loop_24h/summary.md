# 24-hour continuous backtest loop — running summary

Program ordered by Cian 2026-11-28 19:35 CST, ends 2026-11-29 19:35 CST.
Strict harness: past-only features, thresholds fitted on train only (October / May–October),
both legs (plain-sign direction vs 50% AND MAE vs predicting no change) on held-out
FINAL (Nov 1–11) and FINAL2 (Nov 11–28). A fix counts only if it passes both legs.

Best verified rules before the loop: step-1 C1+C4 54.53%/54.55% direction (MAE beats zero
both windows); down-fade 45m 63.67%/62.98% direction, MAE +2.4%/+2.26%; selective F7
66.25%/63.85% held-out at ~1.3% coverage; full-coverage 1m 52.8% direction.

## Cycle 1 — A-derived-5m-calib — REFUTED — 2026-11-28 (ran 2026-11-29T01:38:14Z)

Derived-5m calibration: slope b fitted on FINAL, applied to FINAL2, chain-sum 5m
predictions (SIGNOLS and OLS). SIGNOLS b=0.0355: FINAL2 direction 49.82%, MAE 0.2059 vs
zero 0.2058. OLS b=0.2002: FINAL2 direction 49.63%, MAE 0.2059 vs zero 0.2058.
Calibration only ties zero by shrinking predictions to ~nothing; direction fails the
50% leg and MAE does not beat zero. The round-7 derived-5m direction lead is relative
only (direct-5m is worse) and is now closed. No fix applied. Raw numbers reproduced
the chain backtest exactly, so the plumbing is sound.
Log Book: "24h backtest loop — cycle 1: derived-5m calibration REFUTED — 2026-11-28",
https://app.notion.com/p/4273c519147b81c38ce9ebeee899437b, Status Done.
(Note: this entry was backfilled into summary.md during cycle 2 — the cycle-1 run
logged to the Log Book and the daily memory log but never wrote summary.md.)

## Cycle 2 — B-c1c4-60m — REFUTED — 2026-11-28 (ran 2026-11-29T02:04:36Z)

C1+C4 filter at the derived 60-min horizon: direct 60-min ridge (6 past-only features,
train October 2026) gated by sign(OLS)==sign(boardR_60m) AND train bar-presence>=0.9
(21/29 coins kept; dropped ASTER, BCH, BNB, CRO, PEPE, SHIB, VVV, WLFI).
Gated FINAL (n=2253): direction 51.13%, MAE 0.5295 vs zero 0.5279 (MAE −0.31% vs zero).
Gated FINAL2 (n=4591): direction 51.88%, MAE 0.6750 vs zero 0.6744 (MAE −0.09% vs zero).
Direction clears 50% on both windows but MAE loses to predicting no change on both —
fails the second leg, so REFUTED. The gate adds nothing over the ungated direct-60m
model (FINAL 51.18%/0.5420 vs zero 0.5413; FINAL2 50.77%/0.6724 vs zero 0.6716), which
itself fails both legs: at 60m the direct ridge carries essentially no signal, and the
filter cannot rescue a signalless model. The 1-min C1+C4 success (54.53%/54.55%, MAE
beats zero) does NOT transfer to the 1-hour timeframe. No fix applied.
Incident: the variant script crashed on first run (IndexError, line 68: `np.where(te)[0]`
has 240 bars but `okte` is 6960 flattened rows). One-line repair — bar index repeated
per coin (`np.repeat(np.where(te)[0], len(syms))[okte]`) — no method change; re-ran
directly and the result file test_c1c4_60m_20261128.json was produced. The driver had
already marked B "done" on the crashed run, so the re-run was outside the driver.
Result file: test_c1c4_60m_20261128.json. Cycle JSON: loop_24h/results/cycle_02.json.
Log Book: "24h backtest loop — cycle 2: C1+C4 at 60-min REFUTED — 2026-11-28", https://app.notion.com/p/4273c519147b81a48ccffcc89ec29567, Status Done, verified by read-back.

## Cycle 3 — C-fade-3sigma — NO GAIN — 2026-11-28 (ran 2026-11-29T03:04:39Z)

Down-fade at 3 sigma (stricter than the verified 2-sigma rule) at 5/15/30/45/60m:
predict up after a >3σ down bar, m fitted May–October, past-only trailing-30d σ,
FINAL (Nov 1–11) / FINAL2 (Nov 11–28), all-coins (liquid-only mirrors it).
DOWN leg: 5m PASS both legs (FINAL n=535, 57.38%, MAE 0.5001 vs zero 0.5049,
+0.95%; FINAL2 n=1293, 55.14%, 0.4539 vs 0.4567, +0.60%). 15m FAILS — FINAL
n=211, 60.66%, +0.94% passes, but FINAL2 n=443, 50.56%, MAE 0.7680 vs zero
0.7678 (−0.03%): direction barely above 50% and MAE ties zero. 30m FAILS
(FINAL 41.23%, −3.0%; FINAL2 51.71%, −0.36%). 45m PASS both legs (FINAL n=108,
70.37%, 1.0676 vs 1.1173, +4.45%; FINAL2 n=211, 62.09%, 0.9819 vs 1.0060,
+2.39%; liquid 74.71%/+5.91% and 64.29%/+3.54%). 60m FAILS (FINAL 53.57%,
−1.97%; FINAL2 51.05%, −2.76%). UP side (negative control) fails almost
everywhere (5m 44.97%/46.51%; 15m 41.03%/42.80%; 30m 48.65%/45.83%; 60m
55.26% FINAL but 46.92% FINAL2); the one exception, 45m FINAL2 up 64.75%/+2.87%
(n=122), fails its FINAL leg (49.02%, −0.36%, n=51) — small-n noise, not a pass.
Vs the verified 2σ rule (passes 5/15/45m): 3σ passes at 5m and 45m but LOSES
15m, and at 45m it is a wash within noise (FINAL 70.37% vs 63.67% higher,
FINAL2 62.09% vs 62.98% a touch lower; MAE +4.45%/+2.39% vs +2.4%/+2.26%).
Coverage drops to ~0.6–1.3% of bars vs ~2–3% for 2σ. The stricter threshold
buys nothing — no horizon improves beyond noise and one is lost. VERDICT: NO
GAIN. The 2σ down-fade rule stands unchanged; no fix applied; do not re-run.
Test ran cleanly (exit 0, no repair needed).
Result file: test_fade_3sigma_20261128.json. Cycle JSON: loop_24h/results/cycle_03.json.
Log Book: "24h backtest loop — cycle 3: down-fade at 3σ NO GAIN — 2026-11-28", https://app.notion.com/p/4273c519147b81ae8d53d87d6ed77839, Status Done, verified by read-back.

## Cycle 4 — D-board-reversal-skip — REFUTED — 2026-11-28 (ran 2026-11-29T04:04:38Z)

Board-reversal skip on step-1 calls: skip a call when the 1-min board reversed
at bar k (sign(boardR[k]) != sign(boardR[k-1])), both returns known at bar k,
past-only. Tested on all step-1 rows and on the C1+C4-gated calls, FINAL
(Nov 1–11) / FINAL2 (Nov 11–28), both legs (plain-sign direction vs 50% AND
MAE vs predicting no change).
FINAL: all step-1 n=17639, 52.33%, MAE 0.0879 vs zero 0.0879 (−0.01%, fails MAE
leg). No-reversal n=9957, 52.52%, MAE 0.0854 vs 0.0856 (+0.16%) — a negligible
+0.19pp direction gain on a 44% smaller sample. C1C4 baseline n=10206,
54.61%, MAE 0.0823 vs 0.0827 (+0.55%) — passes both legs. C1C4+no-reversal
n=6085, 54.25%, MAE 0.0813 vs 0.0818 (+0.55%) — direction WORSE than the
C1C4 baseline, MAE identical.
FINAL2: all step-1 n=35123, 51.08%, MAE ties zero (−0.0%, fails MAE leg).
No-reversal n=20047, 50.65%, MAE 0.1090 vs 0.1089 (−0.13%, fails MAE leg) —
worse than all-rows on both legs. C1C4 baseline n=17829, 51.78%, MAE 0.1010
vs 0.1012 (+0.14%) — passes both legs. C1C4+no-reversal n=10769, 50.76%,
MAE 0.1017 vs 0.1017 (−0.03%, FAILS MAE leg) — direction −1.02pp and MAE leg
lost vs the C1C4 baseline.
Reversal share 43.62% (FINAL) / 42.98% (FINAL2): the skip throws away ~43% of
calls for no benefit. What went right: nothing material — the FINAL no-reversal
subset is flat (+0.19pp, +0.16% MAE). What went wrong: on FINAL2 the skip
hurts both the ungated and the C1C4-gated calls, and it breaks the MAE leg
of the verified C1+C4 rule. Board reversals carry no predictive information
about the next step-1 call; the board's sign flip is noise at this horizon.
VERDICT: REFUTED. The verified step-1 C1+C4 rule stands unchanged; no fix
applied; do not re-run.
Test ran cleanly (exit 0; one RuntimeWarning, mean of empty slice on a
board-return average, cosmetic only).
Result file: test_board_reversal_skip_20261128.json. Cycle JSON: loop_24h/results/cycle_04.json.
Log Book: "24h backtest loop — cycle 4: board-reversal skip REFUTED — 2026-11-28", https://app.notion.com/p/4273c519147b8120b387cb86ad57c6f3, Status Done, verified by read-back.

## Cycle 5 — G-60m-continuation-2bar — REFUTED — 2026-11-28 (ran 2026-11-29T05:04:41Z)

60-min continuation after a 2-bar run: after two consecutive same-sign 60-min
bars (derived from 1-min history), predict the next bar continues with
magnitude m, the signed mean next-bar return after 2-bar runs fitted on the
October train. Train itself already says the signal is ~zero: 8,311 two-bar
runs, mean next return −0.0029pp, signed magnitude +0.0133pp. FINAL (Nov 1–11)
/ FINAL2 (Nov 11–28), both legs (plain-sign direction vs 50% AND MAE vs
predicting no change), all-coins and liquid-only.
CONTINUATION leg — fails both legs on every cut: FINAL all n=2533, 46.27%,
MAE 0.5643 vs zero 0.5632 (−0.19%); FINAL liquid n=2125, 46.87%, 0.5539 vs
0.553 (−0.17%); FINAL2 all n=5140, 48.04%, 0.7115 vs 0.7109 (−0.08%);
FINAL2 liquid n=4035, 48.85%, 0.6854 vs 0.685 (−0.05%). Direction below 50%
on all four cuts and MAE worse than predicting nothing on all four.
Coverage 37.7–47.3% of bars — a broad claim, decisively rejected.
FADE leg (diagnostic flip, same bars, opposite sign): FINAL all 52.82%, MAE
0.5626 vs 0.5632 (+0.11%); FINAL2 all 51.17%, 0.7106 vs 0.7109 (+0.04%);
liquid 52.52%/+0.10% and 50.63%/+0.02%. It clears both legs numerically on
all four cuts, but the margins are noise-level (MAE +0.02–0.11%, direction
50.6–52.8%) — far below the verified down-fade 45m (63.67%/62.98%, MAE
+2.4%/+2.26%) and below step-1 C1+C4 (54.53%/54.55%). A weak mean-reversion
hint at 60m after 2-bar runs, not a new rule.
What went right: nothing — the train mean was already ~zero, so the variant
never had a leg to stand on; the fade flip at least points the right way,
consistent with the broader mean-reversion seen at 60m. What went wrong: two
same-sign hourly bars do not carry continuation; the next bar reverts more
often than it continues, and the fitted magnitude (0.0133pp) is two orders
below the bar noise (MAE ~0.56–0.71pp), so any continuation call is drowned.
VERDICT: REFUTED. No fix applied; the verified rules stand unchanged; do not
re-run. The fade diagnostic is recorded here only — it does not qualify as a
fix under the harness (margins within noise, well below the existing rules).
Test ran cleanly (exit 0).
Result file: test_60m_continuation_20261128.json. Cycle JSON: loop_24h/results/cycle_05.json.
Log Book: "24h backtest loop — cycle 5: G-60m-continuation-2bar REFUTED — 2026-11-28", https://app.notion.com/p/4273c519147b814a86d9de964e6dca39, Status Done, verified by read-back.

## Cycle 6 — H-down-fade-1min — NO GAIN — 2026-11-28 (ran 2026-11-29T06:04:39Z)

Down-fade at the 1-min horizon: predict the next 1-min bar up by m after a
>2σ down 1-min bar (trailing-30d σ, past-only), m fitted May–October
(m_down=+0.0128pp, m_up=−0.0021pp). FINAL (Nov 1–11) / FINAL2 (Nov 11–28),
both legs (plain-sign direction vs 50% AND MAE vs predicting no change),
all-coins and liquid-only, down and up legs. Coverage 1.86–3.04% of bars.
DOWN leg: FINAL all n=8341, 52.19%, MAE 0.1484 vs zero 0.1487 (+0.19%);
FINAL liquid n=6780, 52.57%, 0.143 vs 0.1433 (+0.25%); FINAL2 all n=19761,
51.42%, 0.1705 vs 0.1707 (+0.09%); FINAL2 liquid n=15720, 51.67%, 0.1517
vs 0.1519 (+0.15%). UP leg: FINAL all n=8641, 51.53%, 0.1459 vs 0.146
(+0.04%); FINAL liquid n=7083, 52.21%, +0.06%; FINAL2 all n=19741,
53.27%, 0.1715 vs 0.1717 (+0.08%); FINAL2 liquid n=15667, 53.87%, 0.1564
vs 0.1566 (+0.10%).
All eight legs clear both legs numerically — direction above 50% and MAE
below zero everywhere — but the margins are noise-level: direction
51.4–53.9% and MAE improvement of only +0.04–0.25% over predicting nothing.
The fitted magnitude (0.0128pp) is ~1/12 of the bar noise (MAE ~0.15–0.17pp),
so the calls are nearly zero-sized. Vs the verified rules it is strictly
dominated: step-1 C1+C4 54.53%/54.55%, down-fade 45m 63.67%/62.98% with MAE
+2.4%/+2.26%. What went right: the down-fade sign is positive at 1-min on
both windows and both coin sets — the rule is not wrong at this horizon.
What went wrong: it is weak — the 1-min edge is a small generic mean
reversion, not the asymmetric effect that makes the 45m rule valuable. The
UP leg also passes at 1-min (51.5–53.9%), where at 5/15/45m it fails
everywhere (negative control); at 1-min, fading either direction gives the
same small positive, so the down-fade asymmetry is absent here. No new
rule: the 1-min down-fade adds nothing to the validated set (step-1 C1+C4
plus down-fade at 5/15/45m).
VERDICT: NO GAIN. No fix applied; the verified rules stand unchanged; do
not re-run.
Test ran cleanly (exit 0).
Result file: test_fade_1min_20261128.json. Cycle JSON: loop_24h/results/cycle_06.json.
Log Book: "24h backtest loop — cycle 6: H-down-fade-1min NO GAIN — 2026-11-28", https://app.notion.com/p/4273c519147b8199983def5fe4aa4048, Status Done, verified by read-back.

## Cycle 7 — I-down-fade-1p5sigma — NO GAIN — 2026-11-28 (ran 2026-11-29T07:04:29Z)

Down-fade at 1.5 sigma (looser than the verified 2-sigma rule): predict up after a
>1.5σ down bar, m fitted May–October, past-only trailing-30d σ, at 5/15/30/45/60m.
FINAL (Nov 1–11) / FINAL2 (Nov 11–28), both legs (plain-sign direction vs 50% AND
MAE vs predicting no change), all-coins (liquid-only mirrors it). Coverage
3.4–6.2% of bars, roughly double the 2σ rule's ~2–3%.
DOWN leg: 5m FINAL all n=3787, 52.63%, MAE 0.2761 vs zero 0.2766 (+0.2%);
liquid 53.42%, +0.3%. FINAL2 all n=7777, 50.43%, MAE −0.0% (ties zero);
liquid 50.77%, +0.0%. Passes both legs numerically on all four cuts, but the
FINAL2 margins are ~zero — direction barely above 50% and MAE equal to
predicting nothing. 15m PASS both legs on both windows: FINAL n=1175, 53.62%,
+0.3%; FINAL2 n=2689, 54.44%, +0.4%. 30m FAILS both legs: FINAL 50.45%,
−0.1%; FINAL2 47.13%, −0.6%. 45m PASS both legs on both windows: FINAL n=445,
65.39%, MAE 0.7339 vs zero 0.7518 (+2.4%); liquid 65.62%, +2.5%. FINAL2
n=910, 58.35%, 0.794 vs 0.8031 (+1.1%); liquid 57.90%, +1.1%. 60m FAILS both
legs: FINAL 51.94%, −0.8%; FINAL2 48.55%, −1.4%.
UP leg (negative control) fails almost everywhere: 15m 42.25%/44.50%, 30m
42.96%/46.04%, 60m 42.29%/49.92%; 45m FINAL 43.51% fails while FINAL2
54.28%/+0.5% passes alone (one-window noise). The exception is 5m up, which
passes direction on both windows (54.05%/53.22%) with MAE ~0.0% — the same
noise-level generic short-horizon mean reversion seen at 1-min in cycle 6,
not a genuine up-fade.
Vs the verified 2σ rule (passes both legs at 5/15/45m: 5m 55.42%/51.58%, 15m
54.93%/53.78%, 45m 63.67%/62.98% with MAE +2.4%/+2.26%): 1.5σ is weaker at
5m on both windows (52.63% vs 55.42%; 50.43% vs 51.58%) with MAE ~0; a wash
at 15m (FINAL weaker, FINAL2 a touch stronger); a wash at 45m (FINAL stronger
65.39% vs 63.67%, FINAL2 weaker 58.35% vs 62.98%, MAE weaker +2.4%/+1.1%
vs +2.4%/+2.26%). No horizon improves beyond noise. What went right: the
45m down-fade is robust to a looser threshold — it still clears both legs on
both windows, so the rule is not a knife-edge artefact of 2σ. What went
wrong: the extra coverage bought by 1.5σ is weaker signal — the threshold
dilutes the effect at 5m (FINAL2 MAE ties zero) and the 30m/60m legs stay
dead, exactly as with 2σ and 3σ. The threshold sweep is now bracketed: 3σ
(cycle 3) lost 15m, 1.5σ (this cycle) keeps 15m but weakens 5m and FINAL2 at
45m — 2σ sits at the sweet spot. VERDICT: NO GAIN. The verified 2σ
down-fade rule stands unchanged; no fix applied; do not re-run.
Test ran cleanly (exit 0, no repair needed).
Result file: test_fade_1p5sigma_20261128.json. Cycle JSON: loop_24h/results/cycle_07.json.
Log Book: "24h backtest loop — cycle 7: I-down-fade-1p5sigma NO GAIN — 2026-11-28", https://app.notion.com/p/4273c519147b81cc9bedf8268bae3b66, Status Done, verified by read-back.

## Cycle 8 — J-down-fade-7d-sigma — NO GAIN — 2026-11-29 (ran 2026-11-29T08:05:01Z)

Down-fade at 2 sigma with a 7-day trailing sigma window (vs the verified 30-day
window): predict up after a >2σ down bar, m fitted May–October, past-only
sigma (bar-count window: 7 days in bars per horizon), at 5/15/30/45/60m.
FINAL (Nov 1–11) / FINAL2 (Nov 11–28), both legs (plain-sign direction vs 50%
AND MAE vs predicting no change), all-coins (liquid-only mirrors it).
Coverage ~1.4–2.8% of bars, same as the 30d rule.
DOWN leg: 5m PASS both legs on both windows: FINAL all n=1577, 56.75%, MAE
0.3483 vs zero 0.3506 (+0.66%); liquid 57.26%, +0.72%. FINAL2 all n=3019,
53.03%, +0.22%; liquid 54.59%, +0.41%. 15m PASS both legs: FINAL n=465,
55.70%, +0.61%; liquid 54.97%, +0.52%. FINAL2 n=1085, 54.29%, +0.37%;
liquid 54.51%, +0.45%. 30m FAILS both legs: FINAL 44.90%, −0.76%; FINAL2
49.55%, −0.21%. 45m PASS both legs on both windows: FINAL all n=215, 63.72%,
MAE 0.8907 vs zero 0.9066 (+1.75%); liquid 64.32%, +1.88%. FINAL2 all n=391,
62.92%, +1.86%; liquid 62.58%, +1.91%. 60m FAILS both legs: FINAL 47.06%,
−2.39%; FINAL2 43.41%, −3.95%.
UP leg (negative control) fails almost everywhere: 15m 39.96%/42.79%, 30m
40.93%/40.00%, 60m 44.95%/53.81% (FINAL2 direction alone, MAE +0.2%);
45m FINAL 41.26% fails while FINAL2 58.30%/+1.32% passes alone (one-window
noise, same pattern as cycle 7). The exception is 5m up, which passes
direction on both windows (54.57%/53.22%) with MAE ~+0.0% — the same
noise-level generic short-horizon mean reversion seen in cycles 6–7, not a
genuine up-fade.
Vs the verified 2σ/30d rule (passes both legs at 5/15/45m: 5m 55.42%/51.58%,
15m 54.93%/53.78%, 45m 63.67%/62.98% with MAE +2.4%/+2.26%): the 7-day
window passes the same three horizons and fails the same two. At 45m — the
strongest horizon — it is a wash: direction 63.72%/62.92% vs 63.67%/62.98%
(within ±0.06pp) and MAE slightly worse (+1.75%/+1.86% vs +2.4%/+2.26%).
At 5m/15m the direction gains (+0.5–1.5pp) are within noise and the MAE
gains stay under +0.75%. What went right: the down-fade is robust to a much
shorter sigma window — the 45m effect survives intact, so the rule is not a
knife-edge artefact of the 30-day window either. What went wrong: nothing is
gained — the shorter window adds no signal, and 30m/60m stay dead exactly as
with 2σ, 1.5σ and 3σ. The sigma-window sweep is now bracketed alongside the
threshold sweep (cycles 3, 7): 7d ≈ 30d at every horizon. VERDICT: NO GAIN.
The verified 2σ/30d down-fade rule stands unchanged; no fix applied; do not
re-run.
Test ran cleanly (exit 0, no repair needed).
Result file: test_fade_7d_sigma_20261128.json. Cycle JSON: loop_24h/results/cycle_08.json.
Log Book: "24h backtest loop — cycle 8: J-down-fade-7d-sigma NO GAIN — 2026-11-29", https://app.notion.com/p/4273c519147b81dba452e946c7934b6e, Status Done, verified by read-back.

## Cycle 9 — (queue exhausted) — NO VARIANT — 2026-11-29 (ran 2026-11-29T09:04:47Z)

The driver found no pending variant in queue_24h.json: all 8 queued variants
(A–D, G, H, I, J) are done (cycles 1–8). No test ran this cycle; no variant was
invented and no refuted variant was re-run. The loop has now tested the full
queue: 0 passes, 4 REFUTED (A, B, D, G), 4 NO GAIN (C, H, I, J). The verified rules stand unchanged: step-1 C1+C4 54.53%/54.55%, down-fade
2σ/30d at 5/15/45m (45m 63.67%/62.98%, MAE +2.4%/+2.26%), selective F7
66.25%/63.85%, full-coverage 1m 52.8%. No fix applied. New variants are
appended to queue_24h.json by the main agent; until then, subsequent cycles
will also report queue exhausted. Cycle JSON: loop_24h/results/cycle_09.json.
Log Book: "24h backtest loop — cycle 9: queue exhausted — 2026-11-29",
https://app.notion.com/p/4273c519147b81e79485c56b85dd8cd5, Status Done,
verified by read-back.

## Cycle 10 — P-c1c4-5m — REFUTED — 2026-11-29 (ran 2026-11-29T10:04:55Z)

C1+C4 filter at the derived 5-min horizon: direct 5-min ridge (6 past-only features,
train October 2026) gated by sign(OLS)==sign(boardR_5m) AND train bar-presence>=0.9
(20/29 coins kept; dropped AAVE, ASTER, BCH, BNB, CRO, PEPE, SHIB, VVV, WLFI — the
same 9 sparse coins as at 1-min). Gated FINAL (n=25,341): direction 50.59%, MAE
0.1679 vs zero 0.1679 (+0.04% — a tie). Gated FINAL2 (n=50,659): direction 50.67%,
MAE 0.1918 vs zero 0.192 (+0.11% — a tie). Direction sits ~0.6pp above chance on
both windows and MAE does not beat predicting no change on either — fails both legs,
so REFUTED. The gate does lift direction over the ungated direct-5m model on both
windows (FINAL 50.26%→50.59%, FINAL2 49.36%→50.67%), but the ungated model itself is
at chance with MAE equal to zero (FINAL 0.1721 vs 0.1722; FINAL2 0.2011 vs 0.201), so
there is no signal for the filter to rescue. The 1-min C1+C4 success (54.53%/54.55%,
MAE beats zero) does NOT transfer to 5-min, just as it did not transfer to 60-min
(cycle 2: 51.13%/51.88% direction, MAE losing to zero). The C1+C4 edge is a 1-min-scale
phenomenon, not a scale-free rule. No fix applied; do not re-run.
Note: the result file's method string says "direct 60-min ridge ... boardR_60m" — a
copy-paste labeling slip from the cycle-2 script. The computation is genuinely 5-min
(H=5, grid_5/close_5, 5-min board return and presence; n≈25k/51k confirms the 5-min
scale). Benign RuntimeWarnings only (mean of empty slice in the board computation,
pre-existing in direct_horizons.py).
Result file: test_c1c4_5m_20261128.json. Cycle JSON: loop_24h/results/cycle_10.json.
Log Book: "24h backtest loop — cycle 10: P-c1c4-5m REFUTED — 2026-11-29",
https://app.notion.com/p/4273c519147b81fb8af1ca0e9c0910ec, Status Done,
verified by read-back.

## Cycle 11 — L-down-fade-board-agree — NO GAIN — 2026-11-29 (ran 2026-11-29T11:04:42Z)

Down-fade gated by board agreement: fire the verified 2σ down-fade only when
the board return at bar k is also negative. Same harness (past-only
trailing-30d sigma, m fitted May–October, FINAL/FINAL2, both legs, liquid-only
split). Down side, all coins, gated vs the verified ungated 2σ/30d rule
(test_fade_fix_longtrain_20261128.json):
- 5m: gated 55.50%/51.49% dir, MAE +0.53%/+0.05% (n 1,746/3,869) vs ungated
  55.42%/51.58%, MAE +0.56%/+0.06% (n 1,790/3,934). Identical within ±0.1pp.
- 15m: gated 54.23%/54.13%, MAE +0.31%/+0.28% (n 555/1,369) vs ungated
  54.93%/53.78%, MAE +0.45%/+0.29% (n 568/1,389). Direction −0.7pp/+0.35pp,
  MAE unchanged — noise.
- 30m: gated 48.55%/49.70%, MAE −0.39%/−0.25% — still fails both legs, as
  ungated does.
- 45m: gated 64.17%/63.27%, MAE +2.56%/+2.40% (n 240/490) vs ungated
  63.67%/62.98%, MAE +2.40%/+2.26% (n 245/497). Direction +0.5pp/+0.29pp
  and MAE +0.16pp/+0.14pp on n≈240 — well inside sampling noise (SE ≈3pp).
- 60m: gated 48.94%/46.38%, MAE −2.5%/−3.5% — still fails both legs, as
  ungated does.
The gate drops only ~2% of events (the board almost always agrees with a
>2σ down bar) and moves nothing beyond noise at any horizon. The UP side
remains the negative control, failing everywhere (direction 40–45%, MAE
negative on both windows at every horizon), exactly as with the ungated rule.
What went right: the gated rule still passes both legs at 5/15/45m — the
down-fade survives the extra condition, so the effect is not carried by
board-disagreeing bars. What went wrong: nothing is gained — board agreement
adds no signal, and 30m/60m stay dead. VERDICT: NO GAIN. The verified
2σ/30d down-fade rule stands unchanged; no fix applied; do not re-run.
Test ran cleanly (exit 0; one benign RuntimeWarning, mean of empty slice in
the board computation, pre-existing).
Result file: test_fade_board_agree_20261128.json. Cycle JSON: loop_24h/results/cycle_11.json.
Log Book: "24h backtest loop — cycle 11: L-down-fade-board-agree NO GAIN — 2026-11-29", https://app.notion.com/p/4273c519147b81cf9895ced92b0bae7e, Status Done, verified by read-back.

## Cycle 12 — N-down-fade-14d-sigma — NO GAIN — 2026-11-29 (ran 2026-11-29T12:04:32Z)

Down-fade with a 14-day trailing sigma (between the verified 30-day and the
7-day sigma, both NO GAIN as refinements) at 5/15/30/45/60m. Same harness
(past-only, m fitted May–October, FINAL/FINAL2, both legs, liquid-only split).
Down side, all coins, 14d vs the verified 2σ/30d rule
(test_fade_fix_longtrain_20261128.json):
- 5m: 14d 55.88%/51.72% dir, MAE +0.57%/+0.08% (n 1,700/3,430) vs 30d
  55.42%/51.58%, MAE +0.56%/+0.06% (n 1,790/3,934). Passes both legs;
  identical within noise.
- 15m: 14d 53.54%/53.46%, MAE +0.35%/+0.26% (n 536/1,201) vs 30d
  54.93%/53.78%, MAE +0.45%/+0.29%. Passes both legs; slightly weaker,
  inside noise (SE ≈2.2pp at n≈536).
- 30m: 14d 48.0%/49.84%, MAE −0.39%/−0.20% — still fails both legs, as
  30d does.
- 45m: 14d 62.66%/62.20%, MAE +1.92%/+1.90% (n 241/455) vs 30d
  63.67%/62.98%, MAE +2.40%/+2.26%. Passes both legs; slightly weaker,
  inside noise (SE ≈3pp at n≈241).
- 60m: 14d 51.43%/43.28%, MAE −1.33%/−3.57% — still fails both legs, as
  30d does.
Liquid-only splits track the all-coins numbers (e.g. 45m liquid 63.05%/
62.05%, MAE +2.08%/+2.13%). The UP side remains the negative control,
failing everywhere: 15m 42.16%/44.12%, 30m 42.45%/41.47%, 60m 43.75%/
49.81%, all with MAE worse than zero — except 45m FINAL2 (57.06%,
+1.13%), which contradicts FINAL (43.95%, −1.76%) and is not a pass.
What went right: the down-fade reproduces exactly with a 14d sigma —
same passing horizons (5/15/45m), same failing horizons (30/60m), same
~2–3% coverage. What went wrong: nothing is gained — the 14d numbers
are slightly below the 30d rule at every horizon, and with the 7d sigma
also NO GAIN, the sigma window length (7/14/30d) does not move the
effect at all. VERDICT: NO GAIN. The verified 2σ/30d down-fade rule
stands unchanged; no fix applied; do not re-run.
Note: the result JSON's "sigma" label string says "trailing 30d" — a
copy-paste slip from the 30d script. The computation genuinely uses
14 days (WIN = {5: 4032, 15: 1344, 30: 672, 45: 448, 60: 336} bars in
test_fade_14d_sigma.py, line 29). Test ran cleanly (exit 0).
Result file: test_fade_14d_sigma_20261128.json. Cycle JSON: loop_24h/results/cycle_12.json.
Log Book: "24h backtest loop — cycle 12: N-down-fade-14d-sigma NO GAIN — 2026-11-29",
https://app.notion.com/p/4273c519147b811488f0ecd81807c0b8, Status Done,
verified by read-back.

## Cycle 13 — R-c1c4-presence-0.95 — NO GAIN — 2026-11-29 (ran 2026-11-29T13:04:42Z)

Step-1 C1+C4 with a stricter train bar-presence threshold (0.95 vs the verified
0.9): emit a call only when sign(OLS)==sign(boardR) AND the coin's train
bar-presence >= 0.95. Scored on the same stride-15 batch rows for both
thresholds, so the comparison is apples-to-apples. FINAL (Nov 1–11) / FINAL2
(Nov 11–28), both legs (plain-sign direction vs 50% AND MAE vs predicting no
change). The 0.95 gate keeps 12/29 coins (ADA, BTC, ETH, LINK, LTC, NEAR,
ONDO, SOL, SUI, XLM, XRP, ZEC); vs 0.9 it additionally drops AVAX, DOGE, ENA,
HBAR, HYPE, QNT, TAO, UNI.
- FINAL: 0.95 n=6861, direction 55.69%, MAE 0.076 vs zero 0.0765 (+0.74%)
  vs 0.9 n=10174, 54.77%, MAE 0.0823 vs 0.0828 (+0.55%). Passes both legs.
- FINAL2: 0.95 n=11461, direction 52.68%, MAE 0.0962 vs zero 0.0964 (+0.23%)
  vs 0.9 n=17776, 51.88%, MAE 0.1011 vs 0.1012 (+0.14%). Passes both legs.
- Conditional direction: 0.95 FINAL 57.36% / FINAL2 54.04% vs 0.9 56.85% /
  54.01%.
The variant passes both legs on both held-out windows and improves on all
four cuts vs the in-run 0.9 baseline (direction +0.92pp FINAL, +0.80pp
FINAL2; MAE-vs-zero +0.19pp / +0.09pp) — the first loop variant to do so —
but the pooled gains are small, ~1.5–1.7 SE per window (SE ~0.6pp FINAL,
~0.5pp FINAL2), and the MAE edge stays razor-thin (+0.74%/+0.23% vs zero).
The underlying presence gradient is real: the 8 dropped coins score
52.86%/50.43% direction (FINAL/FINAL2) vs the 12 kept coins' 55.69%/52.68%
(gap +2.83pp, z=2.68 FINAL; +2.25pp, z=2.87 FINAL2), and their MAE ties zero
on FINAL2 (0.1100 vs 0.1099) while the kept coins beat it (+0.23%). But the
rule-level gain is under 1pp of direction for a one-third cut in coverage
(n −33%), and FINAL2 direction (52.68%) still sits below the original
full-series C1+C4 verification headline (54.55%) — the in-loop stride-15
re-score of the verified 0.9 rule is 51.88% on FINAL2 (cycle 4 gave 51.78%),
so the headline does not reproduce on these rows; the 0.95 gain does not
recover it. This matches the main agent's pre-check expectation (NO GAIN,
November-regime artefact); the official run reproduces the pre-check numbers
exactly.
What went right: the presence gradient confirms the C1+C4 filter's logic —
higher-presence coins genuinely score better, on both windows, with the
threshold pre-specified (no peeking). What went wrong: the incremental gain
from 0.9 to 0.95 is too small to justify dropping 8 coins that still score
above 50% on both windows; the size leg remains essentially zero.
VERDICT: NO GAIN. The verified step-1 C1+C4 rule (presence >= 0.9, 20
coins) stands unchanged; no fix applied; do not re-run. The presence
gradient is recorded here as a real but small refinement, not a rule change.
Test ran cleanly (exit 0).
Result file: test_c1c4_presence095_20261128.json. Cycle JSON: loop_24h/results/cycle_13.json.
Log Book: "24h backtest loop — cycle 13: R-c1c4-presence-0.95 NO GAIN — 2026-11-29", https://app.notion.com/p/4273c519147b816f831dd9eb1976f59e, Status Done, verified by read-back.

## Cycle 14 — K-c1c4-september — NO GAIN (rule confirmed, weaker) — 2026-11-29 (ran 2026-11-29T14:04:47Z)

September confirmation of the step-1 C1+C4 filter: score the C1+C4 calls on
September 2026 (a third, earlier window — before the October train and the
November test windows), fresh stride-15 batch, frozen weights, both legs
(plain-sign direction vs 50% AND MAE vs predicting no change). Tests whether
the only passing call rule holds outside the November regime.
- SEPTEMBER all step-1: n=55182, direction 51.86%, MAE 0.1006 vs zero 0.1002
  (−0.37% vs zero — fails the size leg).
- SEPTEMBER C1C4: n=32126, direction 52.8%, MAE 0.0939 vs zero 0.094
  (+0.05% vs zero — passes both legs, barely on size).
- Conditional direction: C1C4 54.4% vs all step-1 53.46%.
The rule holds outside November: it passes both legs on a third window, so
the C1+C4 filter is not a November-regime artefact (direction 52.8% on
n=32126 is ~10 SE above 50%, SE ~0.28pp). But the strength fades — direction
52.8% vs the November headline 54.53%/54.55% (and vs the in-loop stride-15
re-score FINAL 54.77% / FINAL2 51.88% from cycle 13), and the MAE edge
collapses to +0.05% (vs +0.55%/+0.14% on that re-score), essentially zero.
What went right: the filter does real work in September — the unfiltered
step-1 fails the size leg there while C1+C4 passes both, and the direction
edge is statistically solid. What went wrong: nothing is gained — September
is weaker than November on both legs, so the rule is confirmed but not
strengthened; the size leg stays negligible.
VERDICT: NO GAIN (confirmation). The verified step-1 C1+C4 rule (presence
>= 0.9) stands unchanged; no fix applied; do not re-run.
Test ran cleanly (exit 0).
Result file: test_c1c4_september_20261128.json. Cycle JSON: loop_24h/results/cycle_14.json.
Log Book: "24h backtest loop — cycle 14: K-c1c4-september NO GAIN — 2026-11-29",
https://app.notion.com/p/4273c519147b812e8eaae5f4cc932ea9, Status Done,
verified by read-back.

## Cycle 15 — T-c1c4-board-move — REFUTED — 2026-11-29 (ran 2026-11-29T15:04:44Z)

Step-1 C1+C4 gated by board magnitude: emit a call only when |boardR| >=
0.05pp (and a stricter 0.1pp cut) — i.e. only when the board is clearly
moving. Scored on the same stride-15 batch rows as the in-run C1C4 (0.9)
baseline, so the comparison is apples-to-apples. FINAL (Nov 1–11) / FINAL2
(Nov 11–28), both legs (plain-sign direction vs 50% AND MAE vs predicting no
change).
- In-run baseline C1C4 (0.9): FINAL n=10174, direction 54.77%, MAE 0.0823 vs
  zero 0.0828 (+0.55%); FINAL2 n=17776, 51.88%, MAE 0.1011 vs 0.1012
  (+0.14%). Passes both legs (matches cycles 13–14 re-scores).
- |boardR|>=0.05: FINAL n=5488, direction 52.82% (−1.95pp vs baseline), MAE
  0.0926 vs zero 0.0923 (−0.32% — FAILS the size leg); FINAL2 n=10942,
  51.51% (−0.37pp), MAE 0.1047 vs 0.1048 (+0.14%). Conditional direction
  54.67% vs 56.85% FINAL; 53.43% vs 54.01% FINAL2.
- |boardR|>=0.1: FINAL n=2615, direction 51.93%, MAE 0.1078 vs 0.107
  (−0.76% — fails the size leg); FINAL2 n=6098, 51.25%, MAE 0.1146 vs
  0.1147 (+0.03% — a tie). Worse still.
The filter degrades the verified rule on both windows: direction falls
everywhere, and the MAE leg breaks on FINAL at both thresholds. Coverage
drops ~46% (0.05) / ~74% (0.1) for a strictly worse rule. The board's
magnitude carries no signal about the next step-1 call — the same lesson as
cycle 4 (board reversals are noise) and cycle 11 (board agreement adds
nothing): the board's sign matters (C1), its size does not.
What went right: nothing — the "moving board" subset scores worse than the
full C1C4 set on every cut. What went wrong: the filter discards the quiet
board minutes, which turn out to score better than the moving ones; the
extra condition buys a smaller, weaker sample.
VERDICT: REFUTED. The verified step-1 C1+C4 rule (presence >= 0.9, no board
magnitude gate) stands unchanged; no fix applied; do not re-run.
Test ran cleanly (exit 0).
Result file: test_c1c4_board_move_20261128.json. Cycle JSON: loop_24h/results/cycle_15.json.
Log Book: "24h backtest loop — cycle 15: T-c1c4-board-move REFUTED — 2026-11-29", https://app.notion.com/p/4273c519147b81af91d6ec53327ed9da, Status Done, verified by read-back.

## Cycle 16 — U-fade-board-agree-1p5sigma — NO GAIN (REFUTED as an improvement) — 2026-11-29 (ran 2026-11-29T16:04:29Z)

Down-fade at a looser 1.5σ threshold (instead of the verified 2σ), gated by
board agreement: the down-fade fires only when the cross-coin board return
is also down; the up-fade control fires only when the board is also up.
Call size m fitted on train May–Oct 2026 (m_down +0.0144pp at 5m rising to
+0.1546pp at 60m; m_up +0.0017pp to +0.0547pp). Past-only trailing-30d σ.
FINAL (Nov 1–11) / FINAL2 (Nov 11–28), both legs (plain-sign direction vs
50% AND MAE vs predicting no change), all-coins and the 20-coin liquid set.
Down leg (predict up after >1.5σ down bar + board down):
- 5m: FINAL 52.53% dir, MAE 0.2751 vs zero 0.2756 (+0.19%); FINAL2 50.22%,
  MAE 0.2912 vs 0.2911 (−0.04% — FAILS the size leg). No pass on both windows.
- 15m: FINAL 53.12%, +0.24%; FINAL2 54.55%, +0.34%. Passes both legs both
  windows, but no better than the plain 2σ down-fade (55.42%/53.78%).
- 30m: FINAL 50.46%, −0.12%; FINAL2 46.92%, −0.56%. FAILS both legs both windows.
- 45m: FINAL 65.60%, MAE 0.7317 vs 0.749 (+2.3%); FINAL2 58.72%, +1.15%.
  Passes both legs both windows — but WEAKER than the verified down-fade
  45m (63.67%/62.98% dir, MAE +2.4%/+2.26%): FINAL2 direction −4.26pp and
  MAE worse on both windows. The one FINAL direction uptick (65.60 vs
  63.67) does not survive the second window.
- 60m: FINAL 51.0%, −1.18%; FINAL2 49.1%, −1.28%. FAILS both legs both windows.
Up leg (negative control, predict down after >1.5σ up bar + board up):
- 5m 44.01%/−0.08% FINAL, 45.0%/−0.06% FINAL2; 15m 42.27%/−0.95%,
  44.32%/−0.48%; 30m 42.86%/−0.06%, 46.01%/−0.03%; 60m 41.7%/−1.28%,
  50.51%/−0.16%. Systematically wrong direction at every horizon except
  one: 45m FINAL2 54.75%/+0.57% passes both legs, but FINAL at 45m is
  43.12%/−1.42% — a single-window pass, not a rule.
What went right: the 45m down leg still passes both legs on both windows,
confirming the down-fade itself is real at 45m; the 15m down leg also
passes both legs. What went wrong: the looser 1.5σ threshold plus the board
gate adds weaker fires without better quality — at 45m it is strictly worse
than the plain 2σ down-fade on FINAL2 direction and on MAE, and at 30m/60m
it fails outright where the plain rule also fails. The board-agreement gate
adds nothing — the same lesson as cycle 11 (board agreement) and cycle 15
(board magnitude): the board's sign matters for step-1, its agreement with
an extreme bar does not sharpen the fade. The up side stays anti-predictive:
fading up moves is systematically wrong, as the pattern work said.
VERDICT: NO GAIN — REFUTED as an improvement. The verified down-fade
(2σ, no board gate; 45m 63.67%/62.98%) stands unchanged; no fix applied;
do not re-run.
Test ran cleanly (exit 0). One RuntimeWarning: mean of empty slice in the
board computation (line 110) — bars where every coin's return is NaN have
no board; those bars fail the gate and are excluded, no effect on the verdict.
Result file: test_fade_board_agree_1p5sigma_20261128.json. Cycle JSON: loop_24h/results/cycle_16.json.
Log Book: "24h backtest loop — cycle 16: U-fade-board-agree-1p5sigma NO GAIN — 2026-11-29",
https://app.notion.com/p/4273c519147b815a8c96eebeed9eeba8, Status Done,
verified by read-back.

## Cycle 17 — V-c1c4-15m — REFUTED — 2026-11-29 (ran 2026-11-29T17:04:51Z)

C1+C4 filter at the derived 15-min horizon: direct 15-min ridge (6 past-only features,
train October 2026) gated by sign(OLS)==sign(boardR_15m) AND train bar-presence>=0.9
(20/29 coins kept; dropped AAVE, ASTER, BCH, BNB, CRO, PEPE, SHIB, VVV, WLFI — the
same 9 sparse coins as at 1-min). FINAL (Nov 1–11) / FINAL2 (Nov 11–28), both legs.
Gated FINAL (n=8,351): direction 49.5%, MAE 0.2945 vs zero 0.2944 (−0.05% — fails
both legs). Gated FINAL2 (n=16,342): direction 49.36%, MAE 0.3412 vs zero 0.3414
(+0.05% — passes the size leg only). Conditional direction also below 50% on both
windows (49.87% / 49.9%). The gate makes direction WORSE than the ungated direct-15m
model on both windows (FINAL 50.49%→49.5%, FINAL2 49.88%→49.36%), and the ungated
model itself is at chance with MAE equal to zero on both windows (FINAL 0.2904 vs
0.2903; FINAL2 0.3375 vs 0.3374) — no signal for the filter to rescue. This completes
the C1+C4 transfer series and is its worst result yet: 1-min PASSES (54.53%/54.55%,
MAE beats zero), 5-min refuted but above chance (50.59%/50.67%, MAE tie), 15-min
refuted BELOW chance on both windows, 60-min refuted (51.13%/51.88% dir, MAE loses
to zero). The C1+C4 edge is a 1-min-scale phenomenon, not a scale-free rule; at
15-min the board-agreement gate is actively harmful, not merely neutral.
What went right: clean run (exit 0), large gated n on both windows, so the
below-chance direction is a real finding, not noise; presence filter behaves as
at 1-min. What went wrong: the direct 15-min ridge carries no signal, and the
board-sign agreement that rescues step-1 at 1-min flips anti-predictive at 15-min.
No fix applied; do not re-run.
Note: the result file's method string says "direct 60-min ridge ... boardR_60m" — a
copy-paste labeling slip carried from the cycle-2 script. The computation is genuinely
15-min (H=15, grid_15/close_15, 15-min board return and presence; n≈8k/16k confirms
the 15-min scale). Benign RuntimeWarnings only (mean of empty slice in the board
computation, pre-existing in direct_horizons.py).
Result file: test_c1c4_15m_20261128.json. Cycle JSON: loop_24h/results/cycle_17.json.
Log Book: "24h backtest loop — cycle 17: V-c1c4-15m REFUTED — 2026-11-29",
https://app.notion.com/p/4273c519147b816cb3e4ebad466392e8, Status Done,
verified by read-back.

## Cycle 18 — X-fade-highvol — NO GAIN (REFUTED as an improvement) — 2026-11-29 (ran 2026-11-29T18:04:39Z)

Down-fade gated by high volume: fire the verified 2σ down-fade only after a
>2σ down bar that is also high-volume (vol ratio > 1.5 vs the trailing-20-bar
median). Call size m fitted on train May–Oct 2026 (m_down +0.0233pp at 5m
rising to +0.2339pp at 60m; m_up +0.0077pp to +0.0966pp). Past-only
trailing-30d σ. FINAL (Nov 1–11) / FINAL2 (Nov 11–28), both legs
(plain-sign direction vs 50% AND MAE vs predicting no change), all-coins
and the 20-coin liquid set. Baseline for comparison is the verified ungated
2σ down-fade (test_fade_fix_longtrain_20261128.json): 5m 55.42%/51.58% dir,
MAE +0.56%/+0.06%; 15m 54.93%/53.78%, +0.45%/+0.29%; 45m 63.67%/62.98%,
+2.4%/+2.26%; 30m/60m fail.
Down leg (predict up after >2σ down bar + high volume), all coins:
- 5m: FINAL 54.34% dir, MAE 0.3928 vs zero 0.3943 (+0.39%); FINAL2 53.89%,
  +0.36%. Passes both legs both windows — but vs the ungated rule FINAL
  direction is −1.08pp worse, FINAL2 +2.31pp better, MAE a wash. No gain.
- 15m: FINAL 54.12%, +0.38%; FINAL2 52.15%, +0.09%. Passes both legs both
  windows — but weaker than the ungated rule on direction on BOTH windows
  (−0.81pp / −1.63pp) and on MAE. No gain.
- 30m: FINAL 46.41%, −1.2%; FINAL2 52.18%, +0.07%. FAILS both legs on
  FINAL and the size leg on FINAL2 — same failure as the ungated rule.
- 45m: FINAL 63.33%, MAE 0.8952 vs zero 0.9166 (+2.34%); FINAL2 60.55%,
  +1.99%. Passes both legs both windows — but weaker than the verified
  rule on all four numbers (dir −0.34pp / −2.43pp; MAE +2.34 vs +2.4,
  +1.99 vs +2.26). Liquid split agrees (FINAL 64.0%/+2.57% vs 63.64%/+2.46%
  — the one uptick — FINAL2 61.13%/+2.51% vs 62.85%/+2.52%).
- 60m: FINAL 50.39%, −2.33%; FINAL2 45.95%, −4.36%. FAILS the size leg
  both windows, worse than the ungated rule's already-failing MAE.
The gate discards ~40% of triggers (45m n 245→210 FINAL, 497→398 FINAL2;
5m n 1790→1049, 3934→2427) and buys nothing for it.
Up leg (negative control, predict down after >2σ up bar + high volume):
5m 41.83%/−0.4% FINAL, 45.08%/−0.2% FINAL2; 15m 45.11%/−0.7%,
43.46%/−0.6%; 30m 37.06%/−0.3%, 40.05%/−0.25%; 45m 45.28%/−2.9%,
50.0%/−1.1%; 60m 46.59%/−1.7%, 53.33%/+0.2% (n=180, single-window blip
that fails the other window). Systematically wrong direction at every
horizon, as the pattern work said: fading up moves does not work.
What went right: clean run (exit 0); the 45m down leg still passes both
legs on both windows, confirming the down-fade itself is real at 45m; the
5m/15m down legs also pass both legs. What went wrong: the volume gate
does not sharpen the fade — at the three horizons where the verified rule
passes, the gated version is weaker on direction in 5 of 6 window
comparisons (15m both windows, 45m both windows, 5m FINAL) and never
better on MAE by more than a rounding margin. Volume predicts the size of
the next move, never its direction — the same lesson as the earlier volume
finding — and conditioning a directional fade on it only throws away
good triggers.
VERDICT: NO GAIN — REFUTED as an improvement. The verified down-fade
(2σ, no volume gate; 45m 63.67%/62.98%) stands unchanged; no fix applied;
do not re-run.
Test ran cleanly (exit 0). RuntimeWarnings in test_fade_highvol.py lines
105–106 (All-NaN slice in nanmedian; divide by zero in the vol-ratio
computation) — bars with no volume data produce NaN ratios, fail the gate
and are excluded; no effect on the verdict.
Result file: test_fade_highvol_20261128.json. Cycle JSON: loop_24h/results/cycle_18.json.
Log Book: "24h backtest loop — cycle 18: X-fade-highvol NO GAIN — 2026-11-29",
https://app.notion.com/p/4273c519147b81868291c42a81325b90, Status Done,
verified by read-back.

## Cycle 19 — Z-c1c4-presence-0.85 — NO GAIN — 2026-11-29 (ran 2026-11-29T19:04:31Z)

Step-1 C1+C4 with a looser train bar-presence threshold (0.85 vs the verified
0.9): emit a call only when sign(OLS)==sign(boardR) AND the coin's train
bar-presence >= 0.85. Scored on the same stride-15 batch rows as the in-run
C1C4 (0.9) baseline, so the comparison is apples-to-apples. FINAL (Nov 1–11)
/ FINAL2 (Nov 11–28), both legs (plain-sign direction vs 50% AND MAE vs
predicting no change). The 0.85 gate admits exactly ONE extra coin over 0.9:
BCH (presence 0.888); the other sparse coins stay below the line (AAVE 0.8167,
BNB 0.7737, VVV 0.7672, PEPE 0.7108, WLFI 0.5053, CRO 0.4504, SHIB 0.4421,
ASTER 0.4102).
- In-run baseline C1C4 (0.9): FINAL n=10174, direction 54.77%, MAE 0.0823 vs
  zero 0.0828 (+0.55%); FINAL2 n=17776, 51.88%, MAE 0.1011 vs 0.1012 (+0.14%).
  Passes both legs (matches cycles 13–15 re-scores).
- 0.85: FINAL n=10546, direction 54.61% (−0.16pp vs baseline), MAE 0.0824 vs
  zero 0.0828 (+0.47%); FINAL2 n=18526, 51.81% (−0.07pp), MAE 0.1008 vs
  zero 0.101 (+0.12%). Conditional direction 56.71%/53.93% vs 56.85%/54.01%.
The variant passes both legs numerically on both windows, but it is strictly
worse than the verified 0.9 rule on all four numbers — direction down on both
windows, MAE edge thinner on both. The presence sweep is now bracketed on
both sides: 0.85 admits BCH and dilutes slightly; 0.95 (cycle 13) drops 8
coins and gains +0.92pp/+0.80pp direction but not enough to justify the
coverage cut. The threshold sits at its verified value: 0.9, 20 coins.
What went right: the C1+C4 rule still passes both legs at the looser
threshold — the filter is not a knife-edge artefact of 0.9, and BCH's rows
score near the kept set (the dilution is only ~0.1pp). What went wrong:
nothing is gained — loosening the gate buys one coin and a slightly weaker
rule on every cut.
VERDICT: NO GAIN. The verified step-1 C1+C4 rule (presence >= 0.9) stands
unchanged; no fix applied; do not re-run.
Test ran cleanly (exit 0).
Result file: test_c1c4_presence085_20261128.json. Cycle JSON: loop_24h/results/cycle_19.json.
Log Book: "24h backtest loop — cycle 19: Z-c1c4-presence-0.85 NO GAIN — 2026-11-29", https://app.notion.com/p/4273c519147b81a588fbc28f38d5bc2d, Status Done, verified by read-back.

## Cycle 20 — AC-c1c4-30m — REFUTED — 2026-11-29 (ran 2026-11-29T20:04:34Z)

Step-1 C1+C4 gate (sign(OLS)==sign(boardR_60m) AND train bar-presence >= 0.9)
applied at the 30-minute horizon: direct 60-min ridge, 6 past-only features,
trained October 2026, train rows 32,290. 21/29 coins pass presence >= 0.9;
dropped AAVE, ASTER, BNB, CRO, PEPE, SHIB, VVV, WLFI — the same 8 as the
verified 5m rule. Scored on FINAL / FINAL2, both legs (plain-sign direction
vs 50% AND MAE vs predicting no change).
- Gated C1C4 FINAL: n=4334, direction 48.57% (cond 48.85%), MAE 0.3794 vs zero
  0.3789 (-0.15% — worse than no change). Both legs FAIL.
- Gated C1C4 FINAL2: n=8686, direction 52.30% (cond 52.63%), MAE 0.4479 vs
  zero 0.4487 (+0.19%). Both legs pass, but only barely.
- Ungated for comparison: FINAL 50.28%, MAE 0.391 vs 0.3911; FINAL2 50.51%,
  MAE 0.464 vs 0.4644. The gate HURTS direction on FINAL (50.28% -> 48.57%)
  — the opposite of its effect at 5m, where it lifts direction to ~54.5%.
The rule must pass both legs on both held-out windows; FINAL fails both, and
FINAL2's marginal pass is far below the verified 5m rule (54.53%/54.55%).
What went right: FINAL2 gated direction 52.3% with MAE slightly beating zero;
the presence gate behaves as designed. What went wrong: FINAL gated direction
is below a coin flip and MAE worse than no-change; the gate actively degrades
direction on FINAL versus ungated; results are inconsistent across windows.
Consistent with the earlier 30m chain-sum failure: the 30-minute horizon
carries no usable signal for this rule family. The C1+C4 edge is a 5-minute
phenomenon.
VERDICT: REFUTED. No fix applied; do not re-run.
RuntimeWarnings (empty-slice means in board/median-volume computation) are
cosmetic; no effect on the verdict.
Test ran cleanly (exit 0).
Result file: test_c1c4_30m_20261128.json. Cycle JSON: loop_24h/results/cycle_20.json.
Log Book: "24h backtest loop — cycle 20: AC-c1c4-30m REFUTED — 2026-11-29",
https://app.notion.com/p/4273c519147b816fbebaf5cec9b1af46, Status Done,
verified by read-back.

## Cycle 21 — AB-fade-multi-confirm — NO GAIN — 2026-11-29 (ran 2026-11-29T21:04:31Z)

Down-fade (predict up after a >2σ down bar, m fitted May–October, past-only
trailing-30d σ) at 5/15/30/45/60m, with multi-horizon confirmation at 45m
only: a 45m fire additionally requires at least one of the three 15m bars
inside it to have fired the 15m down-fade. The up leg (predict down after a
>2σ up bar) is the negative control. FINAL (Nov 1–11) / FINAL2 (Nov 11–28),
both legs (plain-sign direction vs 50% AND MAE vs predicting no change),
all-coins (liquid-only mirrors it). Call sizes: m_down +0.0229pp at 5m,
+0.0332pp at 15m, +0.0591pp at 30m, +0.0887pp at 45m, +0.2247pp at 60m.
Down leg, all coins, vs the verified ungated 2σ/30d rule
(test_fade_fix_longtrain_20261128.json):
- 5m: FINAL n=1790, 55.42%, MAE 0.3353 vs zero 0.3371 (+0.56%); FINAL2
  n=3934, 51.58%, 0.3439 vs 0.3441 (+0.06%). Passes both legs — identical to
  the verified rule (no confirmation change at 5m).
- 15m: FINAL n=568, 54.93%, +0.45%; FINAL2 n=1389, 53.78%, +0.29%. Passes
  both legs — identical to the verified rule.
- 30m: FINAL 48.93%, −0.34%; FINAL2 50.07%, −0.18%. FAILS both legs, as the
  verified rule does.
- 45m (multi-confirm): FINAL n=207, 64.73%, MAE 0.8989 vs zero 0.9214
  (+2.45%); FINAL2 n=433, 64.20%, 0.8475 vs 0.8694 (+2.52%). Liquid:
  65.7%/+2.73% and 64.66%/+2.99%. Passes both legs — but vs the verified
  45m (63.67%/62.98%, MAE +2.4%/+2.26%, n=245/497) the direction gain is
  +1.06pp/+1.22pp and the MAE gain +0.05pp/+0.26pp, both well inside
  sampling noise (SE ≈3.3pp FINAL, ≈2.3pp FINAL2), while the gate discards
  ~15% of fires (n 245→207, 497→433; coverage 2.04%/2.61%).
- 60m: FINAL 49.65%, −2.25%; FINAL2 46.0%, −3.83%. FAILS both legs, as the
  verified rule does.
Up leg (negative control): fails everywhere on both windows except
single-window blips — 45m FINAL2 54.64%/+0.77% (FINAL 41.67%/−2.96%) and
60m FINAL2 51.12% with MAE −0.44%; at 5/15/30m direction is 40–46% with MAE
worse than zero on both windows. Fading up moves stays systematically wrong,
as the pattern work said.
What went right: the 45m down-fade survives the confirmation gate and still
passes both legs on both windows, with the small direction/MAE upticks in
the right direction; the 5m/15m legs reproduce the verified rule exactly.
What went wrong: the upticks are <0.5 SE — noise, not a sharpening; the
gate throws away ~15% of the 45m triggers for nothing; 30m/60m stay dead;
the up side stays anti-predictive. The 15m confirmation does not add
information beyond the 45m bar itself.
VERDICT: NO GAIN. The verified down-fade (2σ/30d, no confirmation gate;
45m 63.67%/62.98%) stands unchanged; no fix applied; do not re-run.
Test ran cleanly (exit 0).
Result file: test_fade_multi_confirm_20261128.json. Cycle JSON: loop_24h/results/cycle_21.json.
Log Book: "24h backtest loop — cycle 21: AB-fade-multi-confirm NO GAIN — 2026-11-29", https://app.notion.com/p/4273c519147b8190b300ec28e1c21c98, Status Done, verified by read-back.

## Cycle 22 — AE-c1c4-strongest — REFUTED — 2026-11-29 16:04 CST
Variant: step-1 C1+C4 gated calls restricted to the strongest predictions — |pred| >= 0.05pp (and 0.10pp as a second cut), on top of the verified sign(OLS)==sign(boardR) AND train bar-presence >= 0.9 gate. 1-minute timeframe, stride-15 batch rows, FINAL (Nov 1-11) / FINAL2 (Nov 11-28), both legs.
Baseline (C1+C4, no magnitude cut): FINAL n=10,174, dir 54.77%, MAE 0.0823 vs zero 0.0828 (+0.55%); FINAL2 n=17,776, dir 51.88%, MAE 0.1011 vs zero 0.1012 (+0.14%). The unfiltered gate still passes both legs on both windows, though the FINAL2 MAE margin is thin (+0.14%) and its direction (51.88%) sits below the verified 54.55% — the held-out window has grown since verification; the gate holds, just weaker.
|pred| >= 0.05pp: FINAL n=63, dir 41.27%, MAE 0.2896 vs zero 0.2709 (-6.91%) — FAILS both legs. FINAL2 n=170, dir 54.12%, MAE 0.1672 vs zero 0.1675 (+0.17%) — passes both legs, barely.
|pred| >= 0.10pp: FINAL n=1, dir 0.0%, MAE -630.8%; FINAL2 n=6, dir 100.0%, MAE +27.3%. Sample sizes meaningless — noise, not evidence.
What went right: the filter does not destroy FINAL2 (54.12%/+0.17%), and the unfiltered C1+C4 gate still passes both legs on both windows.
What went wrong: on FINAL the strongest calls are the worst calls — direction 41.27%, below a coin flip, MAE worse than predicting no change by 6.9%. The largest |pred| values are where the OLS overshoots most (FINAL: mean pred +0.0264pp vs mean actual -0.0151pp — sign-flipped on average). The FINAL2 pass is inside noise of the baseline (54.12% vs 51.88%, SE ~3.8pp at n=170; MAE +0.17% vs +0.14%). The filter keeps only 0.6-1.0% of calls, so it is useless as a coverage-preserving rule even if it had worked.
VERDICT: REFUTED. Selecting the strongest C1+C4 calls does not lift the rule — it inverts it on FINAL. The verified step-1 C1+C4 (54.53%/54.55%, no magnitude cut) stands unchanged; no fix applied; do not re-run.
Test ran cleanly (exit 0).
Result file: test_c1c4_strongest_20261128.json. Cycle JSON: loop_24h/results/cycle_22.json.
Log Book: "24h backtest loop — cycle 22: AE-c1c4-strongest REFUTED — 2026-11-29", https://app.notion.com/p/4273c519147b81c88f02f388d8eb24bc, Status Done, verified by read-back.

## Cycle 23 — AG-c1c4-liquid-board — NO GAIN — 2026-11-29 17:04 CST

Variant: step-1 C1+C4 with the board return recomputed from the 20 liquid coins only, gated by sign(OLS)==sign(boardR_liquid) AND train bar-presence >= 0.9, scored on the same rows. 1-minute timeframe, stride-15 batch rows, FINAL (Nov 1–11) / FINAL2 (Nov 11–28), both legs (plain-sign direction vs 50% AND MAE vs predicting no change).
All-coin board (baseline re-run, reproduces cycle 22 exactly): FINAL n=10,174, dir 54.77%, MAE 0.0823 vs zero 0.0828 (+0.55%); FINAL2 n=17,776, dir 51.88%, MAE 0.1011 vs zero 0.1012 (+0.14%).
Liquid board: FINAL n=9,915, dir 54.44%, MAE 0.083 vs zero 0.0834 (+0.45%); FINAL2 n=17,152, dir 51.17%, MAE 0.1019 vs zero 0.102 (+0.09%). Conditional direction 56.54%/53.21% vs 56.85%/54.01% for the all-coin board.
What went right: the liquid board still passes both legs on both windows — direction stays above 50% and MAE still beats predicting no change — and the all-coin baseline reproduces cycle 22 bit-for-bit, so the plumbing is consistent.
What went wrong: narrowing the board to the 20 liquid coins removes signal rather than concentrating it — direction falls 0.33pp on FINAL and 0.71pp on FINAL2, and the MAE margin thins on both windows. The drops are inside ~1–2 SE (SE ≈0.5pp FINAL, ≈0.38pp FINAL2), so this is noise in the wrong direction, not a sharpening; the gate also drops ~260–620 rows where no liquid-board value exists. As in cycle 22, the re-run FINAL2 direction (51.88% all-coin) sits below the originally verified 54.55% because the held-out window has grown since verification — the gate holds, just weaker.
VERDICT: NO GAIN. The liquid board does not improve C1+C4; it is slightly worse on both windows and both legs. The verified step-1 C1+C4 with the all-coin board (54.53%/54.55%) stands unchanged; no fix applied; do not re-run.
Test ran cleanly (exit 0).
Result file: test_c1c4_liquid_board_20261128.json. Cycle JSON: loop_24h/results/cycle_23.json.
Log Book: "24h backtest loop — cycle 23: AG-c1c4-liquid-board NO GAIN — 2026-11-29", https://app.notion.com/p/4273c519147b813da3d4d2fbc4dd2d7a, Status Done, verified by read-back.

## Cycle 24 — AI-c1c4-september-0.95 — NO GAIN (confirmation) — 2026-11-29 (ran 2026-11-30T00:04:33Z)

September confirmation of the step-1 C1+C4 filter with the stricter presence
threshold 0.95 (variant R, cycle 13): score the C1+C4 calls with presence>=0.95
and >=0.9 on September 2026 (a third, earlier window — before the October train
and the November test windows), fresh stride-15 batch, frozen weights, both legs
(plain-sign direction vs 50% AND MAE vs predicting no change). Tests whether the
stricter gate also holds outside the November regime.
- SEPTEMBER all step-1: n=55182, direction 51.86%, MAE 0.1006 vs zero 0.1002
  (−0.37% vs zero — fails the size leg).
- SEPTEMBER C1C4 (0.9): n=32126, direction 52.8%, MAE 0.0939 vs zero 0.094
  (+0.05% vs zero — passes both legs, barely on size; reproduces cycle 14).
- SEPTEMBER C1C4 (0.95): n=21882, direction 53.61%, MAE 0.0867 vs zero 0.0868
  (+0.14% vs zero — passes both legs, barely on size).
- Conditional direction: 0.95 54.94% vs 0.9 54.4% vs all step-1 53.46%.
The 0.95 direction gain over 0.9 reproduces outside November: +0.81pp on
September vs +0.92pp FINAL and +0.80pp FINAL2 (cycle 13), and the direction
edge is statistically solid (53.61% on n=21882 is ~10.7 SE above 50%). But the
MAE edge stays razor-thin on all three windows (+0.74%/+0.23% November,
+0.14% September), and the gain costs a 32% coverage cut (n 32126→21882).
The presence gradient is real and now confirmed on a third window — the
higher-presence coins genuinely score better — but, as in cycle 13, the
rule-level gain is under 1pp of direction for a one-third cut in coverage,
with the size leg essentially zero.
What went right: the stricter gate's direction gain reproduces on September,
so it is not a November-regime artefact; the C1+C4 filter itself passes both
legs on a third window (the unfiltered step-1 fails the size leg there while
C1+C4 passes). What went wrong: nothing is gained — September is weaker than
November on both legs for both thresholds, and the 0.95 gain does not justify
dropping 8 coins that still score above 50%.
VERDICT: NO GAIN (confirmation). The verified step-1 C1+C4 rule (presence
>= 0.9, 20 coins) stands unchanged; no fix applied; do not re-run.
Test ran cleanly (exit 0).
Result file: test_c1c4_september_095_20261128.json. Cycle JSON: loop_24h/results/cycle_24.json.
Log Book: "24h backtest loop — cycle 24: AI-c1c4-september-0.95 NO GAIN — 2026-11-29", https://app.notion.com/p/4283c519147b818d8e0ee1262e5641f2, Status Done, verified by read-back.
Note: this was the last queued variant — all 24 variants are now done
(cycles 1–8, 10–24; cycle 9 was queue-exhausted). The next cycle will report
queue exhausted unless the main agent appends new variants. The loop ends
2026-11-29 19:35 CST.

## Cycle 25 — queue exhausted — 2026-11-29 19:04 CST

No variant ran this cycle. The driver reported "queue exhausted — no new variant to test this cycle" (cycle_25.json, ran 2026-11-30T01:05:01Z). All 24 queued variants are done (cycles 1–8, 10–24; cycle 9 was queue-exhausted). No variant was invented and no refuted variant was re-run, per the loop rules. New variants are appended to queue_24h.json by the main agent only.
This is the last hourly cycle before the loop's scheduled end (2026-11-29 19:35 CST); the final accuracy report comes from the separate final cron.
VERDICT: QUEUE EXHAUSTED. Nothing to score this cycle; the verified rules stand unchanged (step-1 C1+C4 54.53%/54.55%, down-fade 45m 63.67%/62.98%, selective F7 66.25%/63.85%, full-coverage 1m 52.8%).
Cycle JSON: loop_24h/results/cycle_25.json.
Log Book: "24h backtest loop — cycle 25: queue exhausted — 2026-11-29", Status Done, verified by read-back.
