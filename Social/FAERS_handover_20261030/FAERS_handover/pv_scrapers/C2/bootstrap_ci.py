"""Seeded percentile bootstrap CIs for span F1 and Cohen's kappa.

Usage:
    python bootstrap_ci.py spans gold.jsonl pred.jsonl [--labels ADR,DRUG]
                                [--boot 2000] [--seed 11] [--alpha 0.05]
    python bootstrap_ci.py kappa ratings.csv [--boot 2000] [--seed 11] [--alpha 0.05]

Output is numbers only (no document ids, no text).

Resampling
----------
The unit is the DOCUMENT. With n documents, one bootstrap replicate draws n
indices with replacement, uniformly, and scores the resampled collection (a
document drawn twice counts twice). Draw procedure, which is part of the
reproducibility contract:

    rng = random.Random(seed)
    for each replicate, in order:
        idx = [rng.randrange(n) for _ in range(n)]

Span documents are the sorted union of gold and pred doc_ids (the same
document universe score_spans.score uses). STRICT and RELAXED are scored on
the SAME replicates. Kappa documents are the rows of the ratings file.

Span statistic
--------------
Per document, tp/fp/fn are computed with score_spans._strict_counts and
_relaxed_counts, summed over the labels in scope (default: union of labels in
gold and pred; --labels restricts, as in score_spans). A replicate's micro
precision/recall/F1 come from the summed counts via score_spans.prf, so a
replicate equals what score_spans.score would give on the resampled
collection. The point estimate is score_spans.score(...)["mode"]["micro"].
Edge case: a replicate whose documents contain no gold and no predicted span
at all has tp = fp = fn = 0 and scores 0.0 (score_spans' own convention); it
is kept, not excluded. It needs every drawn document to be empty, so it is
vanishingly rare unless most documents are empty.

Kappa statistic
---------------
kappa.compute_kappa on the resampled (rating1, rating2) pairs. A replicate in
which expected agreement is exactly 1 gives NaN (kappa is 0/0); those are
EXCLUDED from the interval and their number is reported as n_nan_excluded.
If the point estimate itself is NaN (the data are degenerate) every replicate
is NaN too, so the interval is NaN.

Percentile rule
---------------
Let v be the valid (non-NaN) replicate values sorted ascending, m = len(v),
k = floor(alpha / 2 * m) (a tiny epsilon, 1e-9, is added before the floor so
that float noise cannot move 50.0 to 49). Then

    low  = v[k]
    high = v[m - 1 - k]          (the mirror index)

For n_boot = 2000 and alpha = 0.05: k = 50, low = v[50], high = v[1949].
This is a plain percentile interval with no bias correction and no
interpolation.

Does the interval contain the point estimate? Not guaranteed: a percentile
interval only contains the point estimate when it lies between the
alpha/2 and 1 - alpha/2 quantiles of the bootstrap distribution. For a
reasonably sized sample that is the usual case, because the bootstrap
distribution is centred near the point estimate. When it fails (tiny or very
skewed samples) the code does NOT widen or shift the interval; each result
carries contains_point (True/False, None if NaN) and the CLI prints a note.
"""
from __future__ import annotations

import argparse
import math
import random
import sys

from kappa import compute_kappa, fmt, read_ratings
from score_spans import _relaxed_counts, _strict_counts, load_spans, prf, score

MODES = (("strict", _strict_counts), ("relaxed", _relaxed_counts))
METRICS = ("precision", "recall", "f1")
EPS = 1e-9


def percentile_interval(values, alpha=0.05):
    """(low, high) percentile interval of the non-NaN values; see module docstring."""
    if not 0 < alpha < 1:
        raise ValueError("alpha must be between 0 and 1")
    v = sorted(x for x in values if not math.isnan(x))
    m = len(v)
    if m == 0:
        return math.nan, math.nan
    k = int(math.floor(alpha / 2 * m + EPS))
    return v[k], v[m - 1 - k]


def _draws(n, n_boot, seed):
    """Yield n_boot lists of n document indices (the documented procedure)."""
    if n < 1:
        raise ValueError("need at least one document to bootstrap")
    if n_boot < 1:
        raise ValueError("n_boot must be at least 1")
    rng = random.Random(seed)
    for _ in range(n_boot):
        yield [rng.randrange(n) for _ in range(n)]


# ------------------------------------------------------------------ spans

def _scope_labels(gold, pred, labels):
    if labels is not None:
        return list(labels)
    seen = {l for spans in gold.values() for _, _, l in spans}
    seen |= {l for spans in pred.values() for _, _, l in spans}
    return sorted(seen)


def doc_counts(gold, pred, labels=None):
    """Per-document (tp, fp, fn) summed over labels, for each mode.

    Returns {"strict": [(tp, fp, fn), ...], "relaxed": [...]} with documents
    in sorted doc_id order (union of gold and pred).
    """
    labels = _scope_labels(gold, pred, labels)
    out = {}
    for mode, fn_count in MODES:
        rows = []
        for d in sorted(set(gold) | set(pred)):
            tp = fp = fn = 0
            for label in labels:
                g = [(s, e) for s, e, l in gold.get(d, []) if l == label]
                p = [(s, e) for s, e, l in pred.get(d, []) if l == label]
                a, b, c = fn_count(g, p)
                tp, fp, fn = tp + a, fp + b, fn + c
            rows.append((tp, fp, fn))
        out[mode] = rows
    return out


def span_bootstrap_samples(gold, pred, labels=None, n_boot=2000, seed=11):
    """Raw replicate values: {mode: {metric: [n_boot floats]}}."""
    counts = doc_counts(gold, pred, labels)
    n = len(counts["strict"])
    samples = {m: {k: [] for k in METRICS} for m, _ in MODES}
    for idx in _draws(n, n_boot, seed):
        for mode, _ in MODES:
            rows = counts[mode]
            tp = sum(rows[i][0] for i in idx)
            fp = sum(rows[i][1] for i in idx)
            fn = sum(rows[i][2] for i in idx)
            p, r, f = prf(tp, fp, fn)
            samples[mode]["precision"].append(p)
            samples[mode]["recall"].append(r)
            samples[mode]["f1"].append(f)
    return samples


def _entry(point, values, alpha):
    low, high = percentile_interval(values, alpha)
    ok = None if any(math.isnan(x) for x in (point, low, high)) else low <= point <= high
    return {"point": point, "low": low, "high": high, "contains_point": ok}


def bootstrap_span_f1(gold, pred, labels=None, n_boot=2000, seed=11, alpha=0.05):
    """Bootstrap CIs for micro precision, recall and F1, STRICT and RELAXED.

    gold, pred: {doc_id: [(start, end, label), ...]} as score_spans.load_spans
    returns. Returns {"n_docs", "n_boot", "seed", "alpha",
    "strict": {metric: {"point", "low", "high", "contains_point"}},
    "relaxed": {...}}.
    """
    labels = None if labels is None else list(labels)
    point = score(gold, pred, labels)
    samples = span_bootstrap_samples(gold, pred, labels, n_boot, seed)
    result = {"n_docs": len(set(gold) | set(pred)), "n_boot": n_boot,
              "seed": seed, "alpha": alpha}
    for mode, _ in MODES:
        result[mode] = {
            m: _entry(point[mode]["micro"][m], samples[mode][m], alpha) for m in METRICS}
    return result


# ------------------------------------------------------------------ kappa

def _as_pairs(ratings):
    """Accept (rater1, rater2) pairs or (doc_id, rater1, rater2) rows."""
    pairs = []
    for item in ratings:
        if len(item) == 3:
            pairs.append((item[1], item[2]))
        elif len(item) == 2:
            pairs.append((item[0], item[1]))
        else:
            raise ValueError("each rating must be (r1, r2) or (doc_id, r1, r2)")
    return pairs


def kappa_bootstrap_samples(ratings, n_boot=2000, seed=11):
    """Raw replicate kappas (NaN where expected agreement is 1)."""
    pairs = _as_pairs(ratings)
    return [compute_kappa([pairs[i] for i in idx])["kappa"]
            for idx in _draws(len(pairs), n_boot, seed)]


def bootstrap_kappa(ratings, n_boot=2000, seed=11, alpha=0.05):
    """Point kappa and percentile CI, resampling documents.

    ratings: list of (rater1, rater2) or (doc_id, rater1, rater2) as
    kappa.read_ratings returns. Returns {"n", "kappa", "low", "high",
    "contains_point", "n_boot", "n_nan_excluded", "n_used", "seed", "alpha",
    "reason"} where reason explains a NaN point estimate (else None).
    """
    pairs = _as_pairs(ratings)
    base = compute_kappa(pairs)
    values = kappa_bootstrap_samples(pairs, n_boot, seed)
    n_nan = sum(1 for x in values if math.isnan(x))
    low, high = percentile_interval(values, alpha)
    point = base["kappa"]
    ok = None if any(math.isnan(x) for x in (point, low, high)) else low <= point <= high
    return {"n": base["n"], "kappa": point, "low": low, "high": high,
            "contains_point": ok, "n_boot": n_boot, "n_nan_excluded": n_nan,
            "n_used": n_boot - n_nan, "seed": seed, "alpha": alpha,
            "reason": base["reason"]}


# -------------------------------------------------------------------- CLI

def format_spans(res):
    pct = round((1 - res["alpha"]) * 100, 4)
    lines = [f"documents: {res['n_docs']}  replicates: {res['n_boot']}  "
             f"seed: {res['seed']}  interval: {pct:g}% percentile"]
    notes = []
    for mode, _ in MODES:
        lines.append(f"== {mode.upper()} (micro) ==")
        lines.append(f"{'metric':<11}{'point':>9}{'low':>9}{'high':>9}")
        for m in METRICS:
            e = res[mode][m]
            lines.append(f"{m:<11}{e['point']:>9.4f}{e['low']:>9.4f}{e['high']:>9.4f}")
            if e["contains_point"] is False:
                notes.append(f"note: {mode} {m} point estimate lies outside its interval")
    return "\n".join(lines + notes)


def format_kappa(res):
    pct = round((1 - res["alpha"]) * 100, 4)
    lines = [f"documents: {res['n']}  replicates: {res['n_boot']}  "
             f"seed: {res['seed']}  interval: {pct:g}% percentile",
             f"kappa: {fmt(res['kappa'])}  low: {fmt(res['low'])}  high: {fmt(res['high'])}",
             f"replicates excluded as NaN (expected agreement 1): "
             f"{res['n_nan_excluded']} of {res['n_boot']} (used {res['n_used']})"]
    if res["reason"]:
        lines.append(f"point estimate undefined: {res['reason']}")
    if res["contains_point"] is False:
        lines.append("note: point estimate lies outside its interval")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Bootstrap CIs (documents resampled).")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def common(p):
        p.add_argument("--boot", type=int, default=2000, help="replicates (default 2000)")
        p.add_argument("--seed", type=int, default=11, help="RNG seed (default 11)")
        p.add_argument("--alpha", type=float, default=0.05, help="1 - confidence (default 0.05)")

    sp = sub.add_parser("spans", help="micro P/R/F1, strict and relaxed")
    sp.add_argument("gold")
    sp.add_argument("pred")
    sp.add_argument("--labels", default=None, help="comma-separated labels (default: all seen)")
    common(sp)
    kp = sub.add_parser("kappa", help="Cohen's kappa from a doc_id,rater1,rater2 CSV")
    kp.add_argument("ratings")
    common(kp)
    args = ap.parse_args(argv)

    try:
        if args.cmd == "spans":
            labels = ([l.strip() for l in args.labels.split(",") if l.strip()]
                      if args.labels else None)
            res = bootstrap_span_f1(load_spans(args.gold), load_spans(args.pred), labels,
                                    args.boot, args.seed, args.alpha)
            print(format_spans(res))
        else:
            res = bootstrap_kappa(read_ratings(args.ratings), args.boot, args.seed, args.alpha)
            print(format_kappa(res))
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
