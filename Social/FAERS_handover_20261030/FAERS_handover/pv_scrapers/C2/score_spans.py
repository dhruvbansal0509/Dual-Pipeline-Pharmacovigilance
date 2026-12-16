"""Span-level scorer: STRICT and RELAXED precision / recall / F1.

Usage:
    python score_spans.py gold.jsonl pred.jsonl [--labels ADR,DRUG]

Input format, one JSON object per line (offsets 0-based, end exclusive):
    {"doc_id": "d1", "spans": [{"start": 9, "end": 19, "label": "ADR"}]}

Modes
-----
STRICT   a predicted span is a true positive if the same doc has a gold span
         with the same label and identical start and end. Each gold span can
         be used once.
RELAXED  a predicted span is a true positive if it overlaps (>= 1 character)
         an UNMATCHED gold span of the same label in the same doc. Each gold
         span is matched by at most one prediction. Matching is GREEDY, not
         optimal: predictions are processed sorted by (start, end) and each
         takes the first unmatched same-label gold span (gold sorted by
         start, end) that it overlaps. A different order could in rare
         cases give one more match; this scorer does not search for it.

Unmatched predictions are false positives; unmatched gold spans are false
negatives. Zero-length spans (end <= start) are rejected when loading.

Scope and averaging
-------------------
* Labels in scope: --labels if given, else the union of labels seen in gold
  and pred. Spans with other labels are ignored when --labels is given.
* micro = counts pooled over all labels in scope, then P/R/F1.
* macro = unweighted mean of the per-label P, R and F1 over labels in scope.
* P, R or F1 is 0.0 when its denominator is 0 (for example a label with no
  predictions has P = 0.0). Such labels STILL count in the macro mean.
* support = number of gold spans per label.
* Docs missing from pred count as having no predictions. Docs present only
  in pred count as having no gold spans (all their predictions are FP).
* If a doc_id repeats within one file, its spans are concatenated.
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import Counter


def load_spans(path):
    """Read a JSONL file into {doc_id: [(start, end, label), ...]}."""
    docs = {}
    with open(path, encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            rec = json.loads(line)
            spans = []
            for sp in rec.get("spans", []):
                start, end = int(sp["start"]), int(sp["end"])
                if start < 0 or end <= start:
                    raise ValueError(
                        f"{path}:{lineno}: bad span start={start} end={end} "
                        f"in doc {rec['doc_id']!r}"
                    )
                spans.append((start, end, str(sp["label"])))
            docs.setdefault(rec["doc_id"], []).extend(spans)
    return docs


def prf(tp, fp, fn):
    """Precision, recall, F1; each is 0.0 when its denominator is 0."""
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


def _strict_counts(gold, pred):
    """gold, pred: lists of (start, end) for one doc and one label."""
    remaining = Counter(gold)
    tp = 0
    for span in pred:
        if remaining[span] > 0:
            remaining[span] -= 1
            tp += 1
    return tp, len(pred) - tp, len(gold) - tp


def _relaxed_counts(gold, pred):
    """Greedy overlap matching, see module docstring."""
    gold_sorted = sorted(gold)
    used = [False] * len(gold_sorted)
    tp = 0
    for ps, pe in sorted(pred):
        for i, (gs, ge) in enumerate(gold_sorted):
            if not used[i] and ps < ge and gs < pe:
                used[i] = True
                tp += 1
                break
    return tp, len(pred) - tp, len(gold) - tp


def _counts_entry(tp, fp, fn, support):
    p, r, f = prf(tp, fp, fn)
    return {"support": support, "tp": tp, "fp": fp, "fn": fn,
            "precision": p, "recall": r, "f1": f}


def score(gold, pred, labels=None):
    """Return {"strict": {...}, "relaxed": {...}}.

    Each mode holds {"labels": {label: entry}, "micro": entry, "macro": entry}
    where entry has support, tp, fp, fn, precision, recall, f1. The macro
    entry has the macro-averaged ratios and support = total gold spans; its
    tp/fp/fn are None.
    """
    if labels is None:
        seen = {l for spans in gold.values() for _, _, l in spans}
        seen |= {l for spans in pred.values() for _, _, l in spans}
        labels = sorted(seen)
    else:
        labels = list(labels)
    doc_ids = sorted(set(gold) | set(pred))

    result = {}
    for mode, fn_count in (("strict", _strict_counts), ("relaxed", _relaxed_counts)):
        per_label = {}
        for label in labels:
            tp = fp = fn = support = 0
            for d in doc_ids:
                g = [(s, e) for s, e, l in gold.get(d, []) if l == label]
                p = [(s, e) for s, e, l in pred.get(d, []) if l == label]
                a, b, c = fn_count(g, p)
                tp, fp, fn, support = tp + a, fp + b, fn + c, support + len(g)
            per_label[label] = _counts_entry(tp, fp, fn, support)

        tp = sum(e["tp"] for e in per_label.values())
        fp = sum(e["fp"] for e in per_label.values())
        fn = sum(e["fn"] for e in per_label.values())
        support = sum(e["support"] for e in per_label.values())
        micro = _counts_entry(tp, fp, fn, support)

        k = len(per_label)
        macro = {
            "support": support, "tp": None, "fp": None, "fn": None,
            "precision": sum(e["precision"] for e in per_label.values()) / k if k else 0.0,
            "recall": sum(e["recall"] for e in per_label.values()) / k if k else 0.0,
            "f1": sum(e["f1"] for e in per_label.values()) / k if k else 0.0,
        }
        result[mode] = {"labels": per_label, "micro": micro, "macro": macro}
    return result


def _row(name, e):
    cnt = lambda v: "-" if v is None else str(v)
    return (f"{name:<12}{e['support']:>8}{cnt(e['tp']):>6}{cnt(e['fp']):>6}"
            f"{cnt(e['fn']):>6}{e['precision']:>9.4f}{e['recall']:>9.4f}{e['f1']:>9.4f}")


def format_report(result):
    lines = []
    header = (f"{'label':<12}{'support':>8}{'TP':>6}{'FP':>6}{'FN':>6}"
              f"{'P':>9}{'R':>9}{'F1':>9}")
    for mode in ("strict", "relaxed"):
        lines.append(f"== {mode.upper()} ==")
        lines.append(header)
        for label, entry in result[mode]["labels"].items():
            lines.append(_row(label, entry))
        lines.append(_row("micro", result[mode]["micro"]))
        lines.append(_row("macro", result[mode]["macro"]))
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Strict and relaxed span scoring.")
    ap.add_argument("gold")
    ap.add_argument("pred")
    ap.add_argument("--labels", default=None,
                    help="comma-separated labels to score (default: all seen)")
    args = ap.parse_args(argv)
    labels = [l.strip() for l in args.labels.split(",") if l.strip()] if args.labels else None
    result = score(load_spans(args.gold), load_spans(args.pred), labels)
    print(format_report(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
