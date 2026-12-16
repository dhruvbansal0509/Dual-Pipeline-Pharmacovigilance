"""Cohen's kappa for two raters over any categories.

Usage:
    python kappa.py ratings.csv
    python kappa.py --sheets sheet_rater1.csv sheet_rater2.csv --column q1_personal_report

ratings.csv columns: doc_id,rater1,rater2 (any category strings; surrounding
whitespace is stripped, otherwise values are compared exactly).

--sheets mode joins two completed label sheets on doc_id (inner join) and
uses the chosen column from each (rater1 = first file). Docs present in
only one sheet are counted and left out. Use it for Q1 and Q2; Q3/Q4 are
handled by kappa_events.py.

Kappa is reported twice:
  1. all docs, with `unclear` treated as an ordinary category;
  2. excluding every doc where EITHER rater wrote `unclear`
     (case-insensitive); the number of excluded docs is printed.
The list of disagreeing doc_ids (ids only, never text) is printed for (1).

Degenerate case: if expected agreement is exactly 1 (both raters used one
single, identical category for every doc) then kappa = 0/0 is undefined and
NaN is returned together with the reason. NaN is also returned for zero
docs. A blank rating is an error (it would silently become a category).
"""
from __future__ import annotations

import argparse
import csv
import math
import sys
from collections import Counter

UNCLEAR = "unclear"


def compute_kappa(pairs):
    """pairs: list of (rating1, rating2). Returns a dict.

    Keys: n, observed, expected, kappa, reason (None unless kappa is NaN).
    """
    n = len(pairs)
    if n == 0:
        return {"n": 0, "observed": math.nan, "expected": math.nan,
                "kappa": math.nan, "reason": "no rated documents"}
    agree = sum(1 for a, b in pairs if a == b)
    c1 = Counter(a for a, _ in pairs)
    c2 = Counter(b for _, b in pairs)
    num = sum(c1[c] * c2[c] for c in set(c1) | set(c2))   # exact integer arithmetic
    observed = agree / n
    expected = num / (n * n)
    if num == n * n:
        return {"n": n, "observed": observed, "expected": 1.0, "kappa": math.nan,
                "reason": "expected agreement is 1 (both raters used one single "
                          "identical category for every doc), so kappa is 0/0 and undefined"}
    return {"n": n, "observed": observed, "expected": expected,
            "kappa": (observed - expected) / (1 - expected), "reason": None}


def disagreeing_ids(rows):
    """rows: list of (doc_id, r1, r2) -> doc_ids where r1 != r2, in file order."""
    return [d for d, a, b in rows if a != b]


def exclude_unclear(rows, unclear=UNCLEAR):
    """Drop rows where either rating equals `unclear` (case-insensitive).

    Returns (kept_rows, number_excluded).
    """
    u = unclear.lower()
    kept = [r for r in rows if r[1].lower() != u and r[2].lower() != u]
    return kept, len(rows) - len(kept)


def read_ratings(path):
    """Read doc_id,rater1,rater2 -> list of (doc_id, r1, r2)."""
    rows, seen = [], set()
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        missing = {"doc_id", "rater1", "rater2"} - set(reader.fieldnames or [])
        if missing:
            raise ValueError(f"{path}: missing columns {sorted(missing)}")
        for lineno, row in enumerate(reader, 2):
            doc = row["doc_id"]
            a, b = row["rater1"].strip(), row["rater2"].strip()
            if doc in seen:
                raise ValueError(f"{path}:{lineno}: duplicate doc_id {doc!r}")
            if not a or not b:
                raise ValueError(f"{path}:{lineno}: blank rating for doc_id {doc!r}")
            seen.add(doc)
            rows.append((doc, a, b))
    return rows


def _read_column(path, column):
    out = {}
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if column not in (reader.fieldnames or []) or "doc_id" not in reader.fieldnames:
            raise ValueError(f"{path}: needs columns doc_id and {column}")
        for lineno, row in enumerate(reader, 2):
            doc = row["doc_id"]
            value = row[column].strip()
            if doc in out:
                raise ValueError(f"{path}:{lineno}: duplicate doc_id {doc!r}")
            if not value:
                raise ValueError(f"{path}:{lineno}: blank {column} for doc_id {doc!r}")
            out[doc] = value
    return out


def read_sheets(path1, path2, column):
    """Join two sheets on doc_id. Returns (rows, only_in_1, only_in_2)."""
    a, b = _read_column(path1, column), _read_column(path2, column)
    rows = [(d, a[d], b[d]) for d in a if d in b]
    return rows, len(set(a) - set(b)), len(set(b) - set(a))


def fmt(x):
    return "nan" if isinstance(x, float) and math.isnan(x) else f"{x:.4f}"


def report(rows):
    """Build the two kappa results plus the disagreement ids."""
    full = compute_kappa([(a, b) for _, a, b in rows])
    kept, excluded = exclude_unclear(rows)
    reduced = compute_kappa([(a, b) for _, a, b in kept])
    return {"all": full, "excluding_unclear": reduced, "excluded": excluded,
            "disagreements": disagreeing_ids(rows)}


def print_report(rep, out=None):
    out = out or sys.stdout
    full, red = rep["all"], rep["excluding_unclear"]

    def block(title, r):
        print(title, file=out)
        print(f"  n docs: {r['n']}", file=out)
        print(f"  observed agreement: {fmt(r['observed'])}", file=out)
        print(f"  expected agreement: {fmt(r['expected'])}", file=out)
        suffix = f"  ({r['reason']})" if r["reason"] else ""
        print(f"  kappa: {fmt(r['kappa'])}{suffix}", file=out)

    block("(1) all docs, 'unclear' as its own category", full)
    print(f"disagreeing doc_ids ({len(rep['disagreements'])}): "
          f"{', '.join(rep['disagreements']) if rep['disagreements'] else '-'}", file=out)
    block(f"(2) excluding docs where either rater wrote 'unclear' "
          f"(excluded: {rep['excluded']})", red)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Cohen's kappa for two raters.")
    ap.add_argument("csv", nargs="?", help="CSV with doc_id,rater1,rater2")
    ap.add_argument("--sheets", nargs=2, metavar=("SHEET1", "SHEET2"))
    ap.add_argument("--column", help="sheet column to compare (with --sheets)")
    args = ap.parse_args(argv)

    if args.sheets:
        if not args.column:
            ap.error("--sheets needs --column")
        rows, only1, only2 = read_sheets(args.sheets[0], args.sheets[1], args.column)
        print(f"docs in only sheet 1: {only1}; only sheet 2: {only2}")
    elif args.csv:
        rows = read_ratings(args.csv)
    else:
        ap.error("give a ratings CSV or --sheets")
    print_report(report(rows))
    return 0


if __name__ == "__main__":
    sys.exit(main())
