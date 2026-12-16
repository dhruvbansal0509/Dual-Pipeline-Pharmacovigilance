# W6. D3 support: smallest detectable effect (28 Oct 2026)

**Produced by:** the advisor, in the sandbox (Python 3.13), using the project's own `C5/mcnemar_power.py` (`power_unconditional`) and `C5/mcnemar.py`. Not reproduced on the laptop. These are planning numbers under assumed discordance patterns, not predictions. The real n is unknown until the FAERS colleague's `actions.csv` and the eligibility run exist.

## 1. The structural fact that simplifies the question
In `C4/evaluate.py` the Union arm's flag quarter is the earlier of the FAERS and social quarters, so Union flags a pair before action whenever FAERS does. For **Union vs FAERS-alone**, no pair can be flagged by FAERS only: the McNemar count c is 0 by construction. The test can then reject only if enough pairs were flagged early by social text and missed by FAERS.

- Fewest such pairs that can reject (exact two-sided test, alpha 0.05): **6** (p = 0.031 at 6; 0.0625 at 5).
- If alpha is cut to 0.05/3 as a conservative stand-in for a correction over 3 comparisons: **7**. (BH is less strict than this, so treat it as the worst case.)

## 2. Smallest share of eligible pairs that must be "social adds an early flag" for 80% power
Cells show the smallest p_b from which power stays at or above 0.80 for every larger p_b (the "stable" rule, because exact-test power is a saw-tooth). Alpha 0.05, two-sided.

| n eligible | Union vs FAERS (c = 0) | head-to-head, c share 0.05 | c share 0.10 | c share 0.20 |
|---|---|---|---|---|
| 20 | 37% (about 7 pairs) | 51% | 64% | 80% |
| 30 | 26% (about 8) | 39% | 50% | 70% |
| 40 | 20% (about 8) | 33% | 43% | 61% |
| 50 | 16% (about 8) | 28% | 39% | 56% |
| 60 | 13% (about 8) | 26% | 35% | 52% |
| 70 | 12% (about 8) | 24% | 33% | 49% |
| 80 | 10% (about 8) | 22% | 31% | 46% |
| 90 | 9% (about 8) | 21% | 29% | 45% |
| 100 | 8% (about 8) | 20% | 28% | 43% |

Same table at alpha 0.0167 (3-comparison worst case), c = 0 column only: n=30 29%; n=50 18%; n=100 9%. About 9 early-flag pairs are needed whatever n is.

Power at fixed effects (alpha 0.05, c = 0): at 10% of pairs, power is 0.38 at n=50 and 0.94 at n=100. At 15%: 0.78 at n=50. At 20%: 0.84 at n=40. At n=20, even 30% gives only 0.58.

## 3. Wording for the D3 sentence (fill the n and the row after the eligibility run)
"With n = __ eligible pairs, the exact McNemar test of Union against FAERS-alone can reject only if at least 6 pairs were flagged before action by social text but not by FAERS. It reaches 80% power only if such pairs make up about __% of the eligible set. A non-significant result at this n means the study could not detect effects smaller than that, and must not be read as evidence that social text adds nothing."

## 4. Caveats (real, not boilerplate)
1. **Assumed pattern.** Everything above depends on p_b and the c share, which nobody knows yet. Use the table to decide what n would be worth proceeding with, not to promise power.
2. **Independence.** McNemar assumes independent pairs. Eligible pairs often share a drug (several HLTs for one drug) or an event class, which makes them correlated and the real power lower than shown. The test has no correction for this. If many pairs share drugs, say so in the write-up.
3. **Which comparison.** The table covers the Union vs FAERS contrast. A FAERS-vs-social head-to-head has c above 0 and needs the right-hand columns. Which contrasts D3 treats as primary determines which column applies; that has not been ruled.
4. **Saw-tooth.** Exact-test power jumps with the number of discordant pairs. Rounding n up by one or two can change power noticeably; the stable rule above avoids optimistic readings.
5. **Gate G1.** At about 30 eligible pairs, Union vs FAERS needs roughly a quarter of pairs to be early social-only catches. At 20 it needs over a third. That is the honest basis for the G1 judgement threshold.
