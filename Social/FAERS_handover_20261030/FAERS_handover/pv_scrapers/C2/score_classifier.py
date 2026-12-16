"""Score a binary classifier from a CSV.

Usage:
    python score_classifier.py scores.csv [--threshold 0.5] [--k 10]

CSV columns: doc_id,gold,score   (gold is 0 or 1, score is a float).

Outputs
-------
* precision, recall, F1 at --threshold (a doc is predicted positive when
  score >= threshold). A ratio is 0.0 when its denominator is 0.
* average precision (AP): mean of the precision at each true positive when
  docs are sorted by score descending. Ties are broken PESSIMISTICALLY:
  inside a group of equal scores, gold-0 docs are ranked before gold-1 docs.
  AP is NaN when there are no positives.
* precision@k (--k, default 10) on the same pessimistic ranking. If k is
  larger than the number of docs, k is reduced to the number of docs and the
  effective k is printed.
"""
from __future__ import annotations

import argparse
import csv
import math
import sys


def load_rows(path):
    """Return (doc_ids, gold, scores) lists from the CSV."""
    ids, gold, scores = [], [], []
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        missing = {"doc_id", "gold", "score"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path}: missing columns {sorted(missing)}")
        for lineno, row in enumerate(reader, 2):
            g = row["gold"].strip()
            if g not in ("0", "1"):
                raise ValueError(f"{path}:{lineno}: gold must be 0 or 1, got {g!r}")
            ids.append(row["doc_id"])
            gold.append(int(g))
            scores.append(float(row["score"]))
    return ids, gold, scores


def prf(tp, fp, fn):
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


def at_threshold(gold, scores, threshold=0.5):
    """Return dict with tp, fp, fn, precision, recall, f1 (score >= threshold is positive)."""
    tp = sum(1 for g, s in zip(gold, scores) if g == 1 and s >= threshold)
    fp = sum(1 for g, s in zip(gold, scores) if g == 0 and s >= threshold)
    fn = sum(1 for g, s in zip(gold, scores) if g == 1 and s < threshold)
    p, r, f = prf(tp, fp, fn)
    return {"tp": tp, "fp": fp, "fn": fn, "precision": p, "recall": r, "f1": f}


def ranked_gold(gold, scores):
    """Gold labels sorted by score descending; ties put gold 0 before gold 1."""
    order = sorted(zip(scores, gold), key=lambda t: (-t[0], t[1]))
    return [g for _, g in order]


def average_precision(gold, scores):
    ranking = ranked_gold(gold, scores)
    tp = 0
    precisions = []
    for i, g in enumerate(ranking, 1):
        if g == 1:
            tp += 1
            precisions.append(tp / i)
    return sum(precisions) / len(precisions) if precisions else math.nan


def precision_at_k(gold, scores, k):
    """Return (precision@k, effective_k)."""
    if k <= 0:
        raise ValueError("k must be positive")
    ranking = ranked_gold(gold, scores)
    k_eff = min(k, len(ranking))
    if k_eff == 0:
        return math.nan, 0
    return sum(ranking[:k_eff]) / k_eff, k_eff


def main(argv=None):
    ap = argparse.ArgumentParser(description="Classifier scores: P/R/F1, AP, P@k.")
    ap.add_argument("csv")
    ap.add_argument("--threshold", type=float, default=0.5)
    ap.add_argument("--k", type=int, default=10)
    args = ap.parse_args(argv)

    _, gold, scores = load_rows(args.csv)
    t = at_threshold(gold, scores, args.threshold)
    ap_value = average_precision(gold, scores)
    pk, k_eff = precision_at_k(gold, scores, args.k)

    print(f"docs: {len(gold)}  positives: {sum(gold)}")
    print(f"threshold {args.threshold}: TP={t['tp']} FP={t['fp']} FN={t['fn']}")
    print(f"precision {t['precision']:.4f}  recall {t['recall']:.4f}  F1 {t['f1']:.4f}")
    print(f"average precision (pessimistic ties): {ap_value:.4f}")
    note = "" if k_eff == args.k else f" (k reduced from {args.k} to {k_eff})"
    print(f"precision@{k_eff}: {pk:.4f}{note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
