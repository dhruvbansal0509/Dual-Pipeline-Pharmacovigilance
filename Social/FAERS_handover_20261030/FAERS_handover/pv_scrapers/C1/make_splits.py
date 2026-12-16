"""make_splits.py - deterministic, leak-free train/dev/test splits for annotated corpora.

Input  docs.csv : doc_id, corpus (cadec|psytar), group_id, drug (may be empty)
Output splits.csv        : doc_id, corpus, group_id, split   (input row order)
       split_report.json : COUNTS ONLY (no text, no ids of individual docs)

Unit of allocation is the GROUP, keyed by (corpus, group_id). Every row of a group
gets the same split, so no post/review is ever shared across splits.

Algorithm (per corpus, per drug stratum):
  1. group stratum = most frequent non-empty (strip+lower) drug among the group's rows,
     ties -> alphabetically smallest; '' if every row is empty (own "empty" stratum).
  2. quota = n_groups * ratio, allocated by the LARGEST-REMAINDER method. Exact Fraction
     arithmetic (no float noise), remainder ties broken by split order train, dev, test.
  3. Stratification guarantee (drug strata only): with k active splits (ratio > 0),
     a stratum with >= k groups gets >= 1 group in every active split (one group is moved
     from the currently largest split); a stratum with fewer than k groups goes to
     the first split (train) only. The empty-drug stratum gets plain largest-remainder.
  4. DETERMINISM: groups are first put in sorted(group_id) order, then ranked by
     sha256(seed | corpus | stratum | group_id); the first quota[0] ranked groups go to
     train, the next quota[1] to dev, the rest to test. Nothing depends on input row
     order, on the platform RNG, or on the Python version's random.shuffle.

Modes:
  within : each corpus split on its own with --ratios (default 0.8,0.1,0.1).
  cross  : --train A --test B. All groups of B -> test. A is split train/dev with the
           first two ratios renormalised (k = 2 active splits). Nothing of B in train/dev.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import sys
from collections import Counter
from fractions import Fraction
from typing import NamedTuple, Optional, Sequence

SPLITS = ("train", "dev", "test")
CORPORA = ("cadec", "psytar")
REQUIRED_COLUMNS = ("doc_id", "corpus", "group_id", "drug")
DEFAULT_RATIOS = "0.8,0.1,0.1"
DEFAULT_SEED = 13


class SplitError(ValueError):
    """Any user-facing input/usage/leak error (CLI exits non-zero)."""


class Row(NamedTuple):
    doc_id: str
    corpus: str
    group_id: str
    drug: str          # normalised (strip + lower); '' = empty


# ----------------------------------------------------------------- allocation
def parse_ratios(text: str) -> tuple[Fraction, ...]:
    """'0.8,0.1,0.1' -> exact Fractions, normalised to sum exactly 1 (sum must be 1 +- 1e-9)."""
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != 3:
        raise SplitError("--ratios needs exactly three comma-separated numbers (train,dev,test)")
    try:
        ratios = [Fraction(p) for p in parts]
    except (ValueError, ZeroDivisionError):
        raise SplitError("--ratios contains a non-numeric value") from None
    if any(r < 0 for r in ratios):
        raise SplitError("--ratios must be non-negative")
    total = sum(ratios)
    if abs(float(total) - 1.0) > 1e-9:
        raise SplitError("--ratios must sum to 1 (tolerance 1e-9)")
    return tuple(r / total for r in ratios)


def largest_remainder(n: int, ratios: Sequence[Fraction]) -> list[int]:
    """Largest-remainder allocation of n items. Ties on remainder -> lower split index first."""
    quotas = [n * r for r in ratios]
    counts = [math.floor(q) for q in quotas]
    remainders = [q - c for q, c in zip(quotas, counts)]
    left = n - sum(counts)
    for i in sorted(range(len(ratios)), key=lambda i: (-remainders[i], i))[:left]:
        counts[i] += 1
    return counts


def stratum_counts(n: int, ratios: Sequence[Fraction], constrained: bool) -> list[int]:
    """Groups per split for one stratum. constrained=True applies the drug stratification rule."""
    counts = largest_remainder(n, ratios)
    if not constrained:
        return counts
    active = [i for i, r in enumerate(ratios) if r > 0]
    if n < len(active):                       # too small to be in every split -> train only
        out = [0] * len(ratios)
        out[active[0]] = n
        return out
    for i in active:
        if counts[i] == 0:                    # take one from the largest split (earliest on tie)
            donor = max(range(len(counts)), key=lambda j: (counts[j], -j))
            counts[donor] -= 1
            counts[i] += 1
    return counts


def _rank(seed: int, corpus: str, stratum: str, group_id: str) -> str:
    return hashlib.sha256("\x1f".join((str(seed), corpus, stratum, group_id)).encode("utf-8")).hexdigest()


def _assign_corpus(strata: dict[str, str], corpus: str, ratios: Sequence[Fraction],
                   labels: Sequence[str], seed: int) -> dict[str, str]:
    """strata: group_id -> drug stratum ('' = empty). Returns group_id -> split label."""
    by_drug: dict[str, list[str]] = {}
    for gid in sorted(strata):                               # sorted group_id first (see module doc)
        by_drug.setdefault(strata[gid], []).append(gid)
    out: dict[str, str] = {}
    for drug in sorted(by_drug):
        gids = sorted(by_drug[drug], key=lambda g: _rank(seed, corpus, drug, g))
        counts = stratum_counts(len(gids), ratios, constrained=(drug != ""))
        pos = 0
        for label, c in zip(labels, counts):
            for g in gids[pos:pos + c]:
                out[g] = label
            pos += c
    return out


def group_strata(rows: Sequence[Row]) -> dict[tuple[str, str], str]:
    """(corpus, group_id) -> stratum drug. Order-independent."""
    drugs: dict[tuple[str, str], Counter] = {}
    for r in rows:
        c = drugs.setdefault((r.corpus, r.group_id), Counter())
        if r.drug:
            c[r.drug] += 1
    return {k: (min(c, key=lambda d: (-c[d], d)) if c else "") for k, c in drugs.items()}


def compute_splits(rows: Sequence[Row], mode: str, ratios: Sequence[Fraction], seed: int,
                   train: Optional[str] = None, test: Optional[str] = None) -> list[str]:
    """Split label for every row, in row order."""
    strata = group_strata(rows)
    present = {c for c, _ in strata}
    assign: dict[tuple[str, str], str] = {}
    if mode == "within":
        if train or test:
            raise SplitError("--train/--test are only valid with --mode cross")
        for corpus in sorted(present):
            sub = {g: d for (c, g), d in strata.items() if c == corpus}
            for g, s in _assign_corpus(sub, corpus, ratios, SPLITS, seed).items():
                assign[(corpus, g)] = s
    elif mode == "cross":
        if train not in CORPORA or test not in CORPORA or train == test:
            raise SplitError("cross mode needs --train and --test, two different corpora from "
                             + "/".join(CORPORA))
        if train not in present or test not in present:
            raise SplitError("cross mode: both the train and the test corpus must appear in the input")
        head = ratios[0] + ratios[1]
        if head == 0:
            raise SplitError("cross mode: the first two ratios must not both be zero")
        two = (ratios[0] / head, ratios[1] / head)
        sub = {g: d for (c, g), d in strata.items() if c == train}
        for g, s in _assign_corpus(sub, train, two, SPLITS[:2], seed).items():
            assign[(train, g)] = s
        for (c, g) in strata:
            if c == test:
                assign[(c, g)] = "test"
    else:
        raise SplitError("--mode must be 'within' or 'cross'")
    return [assign[(r.corpus, r.group_id)] for r in rows]


# ------------------------------------------------------------------ checks / report
def leak_checks(rows: Sequence[Row], splits: Sequence[str], mode: str,
                test_corpus: Optional[str] = None) -> dict:
    """Recomputed from the final assignment (not from how it was built)."""
    per_group: dict[tuple[str, str], set] = {}
    for r, s in zip(rows, splits):
        per_group.setdefault((r.corpus, r.group_id), set()).add(s)
    multi = sum(1 for v in per_group.values() if len(v) > 1)
    dup = len(rows) - len({r.doc_id for r in rows})
    cross_leak = None
    if mode == "cross":
        cross_leak = sum(1 for (c, _), v in per_group.items() if c == test_corpus and v & {"train", "dev"})
    ok = multi == 0 and dup == 0 and cross_leak in (None, 0)
    return {"groups_in_multiple_splits": multi, "duplicate_doc_ids": dup,
            "test_corpus_groups_in_train_or_dev": cross_leak, "ok": ok}


def build_report(rows: Sequence[Row], splits: Sequence[str], mode: str, ratios: Sequence[Fraction],
                 seed: int, checks: dict) -> dict:
    strata = group_strata(rows)
    group_split = {(r.corpus, r.group_id): s for r, s in zip(rows, splits)}
    corpora = {}
    for corpus in sorted({r.corpus for r in rows}):
        n_docs = Counter(s for r, s in zip(rows, splits) if r.corpus == corpus)
        n_groups = Counter(s for (c, _), s in group_split.items() if c == corpus)
        per_drug: dict[str, Counter] = {}
        empty_groups = set()
        for (c, g), d in strata.items():
            if c != corpus:
                continue
            if d == "":
                empty_groups.add(g)
            else:
                per_drug.setdefault(d, Counter())[group_split[(c, g)]] += 1
        corpora[corpus] = {
            "splits": {s: {"n_docs": n_docs.get(s, 0), "n_groups": n_groups.get(s, 0)} for s in SPLITS},
            "drug_group_counts": {d: {s: per_drug[d].get(s, 0) for s in SPLITS} for d in sorted(per_drug)},
            "n_empty_drug": len(empty_groups),                       # GROUPS with no drug
            "n_empty_drug_docs": sum(1 for r in rows if r.corpus == corpus
                                     and r.group_id in empty_groups),
        }
    return {"mode": mode, "seed": seed, "ratios_used": [float(r) for r in ratios],
            "corpora": corpora, "leak_checks": checks}


# ----------------------------------------------------------------------- IO
def load_rows(path: str) -> list[Row]:
    try:
        f = open(path, newline="", encoding="utf-8-sig")
    except OSError:
        raise SplitError("cannot open the input file") from None
    with f:
        reader = csv.DictReader(f)
        if reader.fieldnames is None:
            raise SplitError("input is empty")
        missing = [c for c in REQUIRED_COLUMNS if c not in reader.fieldnames]
        if missing:
            raise SplitError("input is missing column(s): " + ", ".join(missing))
        raw = list(reader)
    return validate_rows(raw)


def validate_rows(records: Sequence[dict]) -> list[Row]:
    if not records:
        raise SplitError("input has no data rows")
    rows, seen = [], set()
    for n, rec in enumerate(records, start=2):              # line 1 is the header
        doc_id = (rec.get("doc_id") or "").strip()
        corpus = (rec.get("corpus") or "").strip()
        gid = (rec.get("group_id") or "").strip()      # stripped ONCE here; used everywhere downstream
        if not doc_id:
            raise SplitError(f"row {n}: empty doc_id")
        if corpus not in CORPORA:
            raise SplitError(f"row {n}: unknown corpus (allowed: {', '.join(CORPORA)})")
        if not gid:
            raise SplitError(f"row {n}: empty group_id")
        if doc_id in seen:
            raise SplitError(f"row {n}: duplicated doc_id")
        seen.add(doc_id)
        rows.append(Row(doc_id, corpus, gid, (rec.get("drug") or "").strip().lower()))
    return rows


def write_splits(path: str, rows: Sequence[Row], splits: Sequence[str]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(["doc_id", "corpus", "group_id", "split"])
        for r, s in zip(rows, splits):
            w.writerow([r.doc_id, r.corpus, r.group_id, s])


def main(argv: Optional[Sequence[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Group-level train/dev/test splits (see module docstring).")
    ap.add_argument("--input", default="docs.csv")
    ap.add_argument("--out", default="splits.csv")
    ap.add_argument("--report", default="split_report.json")
    ap.add_argument("--mode", choices=("within", "cross"), default="within")
    ap.add_argument("--ratios", default=DEFAULT_RATIOS)
    ap.add_argument("--seed", type=int, default=DEFAULT_SEED)
    ap.add_argument("--train")
    ap.add_argument("--test")
    args = ap.parse_args(argv)
    try:
        ratios = parse_ratios(args.ratios)
        rows = load_rows(args.input)
        splits = compute_splits(rows, args.mode, ratios, args.seed, args.train, args.test)
        checks = leak_checks(rows, splits, args.mode, args.test)
        if not checks["ok"]:
            raise SplitError("leak check FAILED: " + json.dumps(checks, sort_keys=True))
        used = ratios if args.mode == "within" else (ratios[0] / (ratios[0] + ratios[1]),
                                                     ratios[1] / (ratios[0] + ratios[1]))
        report = build_report(rows, splits, args.mode, used, args.seed, checks)
    except SplitError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    write_splits(args.out, rows, splits)
    with open(args.report, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2, sort_keys=True)
        f.write("\n")
    for corpus, info in report["corpora"].items():           # counts only
        for s in SPLITS:
            c = info["splits"][s]
            print(f"{corpus} {s} n_docs={c['n_docs']} n_groups={c['n_groups']}")
    print("leak_checks ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
