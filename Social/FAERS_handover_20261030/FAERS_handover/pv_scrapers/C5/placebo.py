"""placebo.py - matched placebo (drug, HLT) pairs for confirmed actions.

Inputs (CSV, UTF-8)
    confirmed.csv : action_id, drug, hlt, action_date, <volume-col>
    universe.csv  : drug, hlt, <volume-col>     (candidate non-signal pairs)
    exclude.csv   : drug, hlt                   (never usable as placebo)
``--volume-col`` (default ``volume``) names the volume column in BOTH
confirmed.csv and universe.csv.

Outputs (always written, in --out-dir)
    placebo_pairs.csv    : action_id, drug, hlt, action_date, matched_to,
                           volume, matched_volume
    unmatched.csv        : confirmed pairs that had no unused candidate
    rejected_universe.csv: universe rows dropped (volume <= 0, non-numeric,
                           non-finite, or empty drug/hlt), with a reason
Rows of placebo_pairs.csv and unmatched.csv are sorted by action_id whatever
the processing order, so files from different --order/--seed runs diff cleanly.
The OUTPUT column names `volume` and `matched_volume` (and `volume` in
unmatched.csv / rejected_universe.csv) are fixed and never take the name given
to --volume-col.
Column meaning in placebo_pairs.csv:
    action_id      = "PLC-" + confirmed action_id
    matched_to     = confirmed action_id
    volume         = the PLACEBO pair's volume
    matched_volume = the CONFIRMED pair's volume
    action_date    = inherited from the confirmed pair

Matching rule (greedy, deterministic)
    1. Processing order. Confirmed pairs are first sorted by action_id (plain
       string order), which fixes the starting list whatever the row order.
       With --order shuffle (the DEFAULT) that list is then permuted by a
       Fisher-Yates shuffle written out in this file and driven by rng.random()
       of the ONE random.Random(seed) stream (not random.shuffle, whose
       algorithm Python does not promise to keep stable). The permutation is
       drawn FIRST, before any tie-break draw. With --order id the id-sorted
       list is used as it is (the earlier behaviour), so the sensitivity of the
       placebo set to ordering can be tested.
       Greedy matching without replacement is order dependent: whichever pair
       is processed first gets first pick of the candidates. Match quality
       therefore STILL DEPENDS ON THE PROCESSING ORDER; with the seeded
       permutation it no longer depends on the action_id, only on the seed.
    2. Candidates = universe rows with valid volume, not in the exclusion set,
       not already used, and whose drug differs from the confirmed drug.
    3. Nearest = smallest |log10(candidate volume) - log10(confirmed volume)|.
       Distances within TIE_TOL (1e-12) count as tied, so floating-point noise
       cannot decide a mathematical tie.
    4. Ties are broken with the SAME random.Random(seed) stream, after the
       permutation draws. Candidates are
       first sorted by (volume, drug, hlt) so dict/set order can never matter;
       the pick is ``tied[int(rng.random() * len(tied))]`` (only random() is
       used because Python guarantees that stream across versions; choice()
       and randrange() carry no such guarantee). A draw happens only when
       there is more than one tied candidate.
    5. No candidate left -> the confirmed pair goes to unmatched.csv.
       A placebo pair is never reused.

Comparison of names uses c5_common.norm (strip, casefold, collapse inner
whitespace); outputs keep the original spelling. Confirmed pairs are always
added to the exclusion set even if exclude.csv forgot them (a warning is
printed). A confirmed pair with a missing/non-positive/non-numeric volume is
an ERROR that lists its ids. Duplicate action_ids in confirmed, or duplicate
(drug, hlt) pairs among valid universe rows, are errors (row order would
otherwise decide which copy wins).

Cost: O(confirmed x universe) distance evaluations - fine for tens of
thousands of universe rows and hundreds of confirmed pairs.
"""
from __future__ import annotations

import argparse
import math
import os
import random
import sys
from typing import NamedTuple

from c5_common import norm, read_csv, write_csv

DEFAULT_SEED = 5
ORDERS = ("shuffle", "id")
DEFAULT_ORDER = "shuffle"
TIE_TOL = 1e-12
PLACEBO_FIELDS = ["action_id", "drug", "hlt", "action_date",
                  "matched_to", "volume", "matched_volume"]
UNMATCHED_FIELDS = ["action_id", "drug", "hlt", "action_date", "volume"]
REJECTED_FIELDS = ["drug", "hlt", "volume", "reason"]


class Candidate(NamedTuple):
    volume: float
    drug_key: str
    hlt_key: str
    drug: str
    hlt: str
    raw_volume: str
    log_volume: float


class PlaceboResult(NamedTuple):
    placebo: list      # rows for placebo_pairs.csv
    unmatched: list    # rows for unmatched.csv
    rejected: list     # rows for rejected_universe.csv
    warnings: list     # human-readable warnings
    log_gaps: list     # |delta log10 volume| of each matched pair (diagnostic)
    processing_order: list  # confirmed action_ids in the order they were matched


def seeded_permutation(items, rng):
    """Return a new list: a Fisher-Yates permutation of ``items`` driven only by
    ``rng.random()`` (the one generator method whose stream Python guarantees
    across versions). Draws n-1 numbers for n items."""
    out = list(items)
    for i in range(len(out) - 1, 0, -1):
        j = int(rng.random() * (i + 1))   # uniform in 0..i
        out[i], out[j] = out[j], out[i]
    return out


def parse_volume(text):
    """Return a positive finite float, or None if missing/invalid/<= 0."""
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(value) or value <= 0:
        return None
    return value


def _check_confirmed(confirmed, volume_col):
    counts = {}
    for row in confirmed:
        counts[row["action_id"]] = counts.get(row["action_id"], 0) + 1
    if "" in counts:
        raise ValueError("confirmed pairs: blank action_id found")
    dups = sorted(i for i, n in counts.items() if n > 1)
    if dups:
        raise ValueError("confirmed pairs: duplicate action_id: " + ", ".join(dups))
    bad = sorted(r["action_id"] for r in confirmed if parse_volume(r[volume_col]) is None)
    if bad:
        raise ValueError(
            f"confirmed pairs with missing, non-numeric or <= 0 '{volume_col}': "
            + ", ".join(bad)
        )
    empty = sorted(r["action_id"] for r in confirmed
                   if not norm(r["drug"]) or not norm(r["hlt"]))
    if empty:
        raise ValueError("confirmed pairs with empty drug or hlt: " + ", ".join(empty))


def build_placebos(confirmed, universe, exclude, seed=DEFAULT_SEED,
                   volume_col="volume", order=DEFAULT_ORDER) -> PlaceboResult:
    """Pure function: lists of dict rows in, PlaceboResult out. See module doc."""
    if order not in ORDERS:
        raise ValueError(f"order must be one of {ORDERS}, got {order!r}")
    _check_confirmed(confirmed, volume_col)

    excluded = {(norm(r["drug"]), norm(r["hlt"])) for r in exclude}
    confirmed_keys = {(norm(r["drug"]), norm(r["hlt"])) for r in confirmed}
    warnings = []
    forgotten = confirmed_keys - excluded
    if forgotten:
        warnings.append(f"{len(forgotten)} confirmed pair(s) were not listed in "
                        "exclude.csv; they were excluded anyway")
    excluded |= confirmed_keys

    rejected, candidates, seen, duplicates = [], [], set(), set()
    for row in universe:
        drug, hlt, raw = row["drug"], row["hlt"], row[volume_col]
        key = (norm(drug), norm(hlt))
        volume = parse_volume(raw)
        if not key[0] or not key[1]:
            rejected.append({"drug": drug, "hlt": hlt, "volume": raw,
                             "reason": "empty drug or hlt"})
            continue
        if volume is None:
            rejected.append({"drug": drug, "hlt": hlt, "volume": raw,
                             "reason": "volume missing, non-numeric or <= 0"})
            continue
        if key in seen:
            duplicates.add(key)
        seen.add(key)
        if key in excluded:
            continue
        candidates.append(Candidate(volume, key[0], key[1], drug, hlt, raw,
                                    math.log10(volume)))
    if duplicates:
        shown = ", ".join(f"({d} | {h})" for d, h in sorted(duplicates))
        raise ValueError("universe has duplicate (drug, hlt) pairs: " + shown)
    rejected.sort(key=lambda r: (r["drug"], r["hlt"], r["volume"], r["reason"]))

    # (a) fixed candidate order BEFORE any random tie-break
    available = sorted(candidates,
                       key=lambda c: (c.volume, c.drug_key, c.hlt_key, c.drug, c.hlt))
    rng = random.Random(seed)  # ONE stream for the whole run
    placebo, unmatched, log_gaps = [], [], []

    by_id_order = sorted(confirmed, key=lambda r: r["action_id"])
    # the permutation is drawn FIRST, before any tie-break draw
    processing = seeded_permutation(by_id_order, rng) if order == "shuffle" else by_id_order

    for conf in processing:
        target = math.log10(parse_volume(conf[volume_col]))
        conf_drug = norm(conf["drug"])
        eligible = [(abs(c.log_volume - target), i)
                    for i, c in enumerate(available) if c.drug_key != conf_drug]
        if not eligible:
            unmatched.append({"action_id": conf["action_id"], "drug": conf["drug"],
                              "hlt": conf["hlt"], "action_date": conf["action_date"],
                              "volume": conf[volume_col]})
            continue
        best = min(d for d, _ in eligible)
        tied = [i for d, i in eligible if d <= best + TIE_TOL]  # already in sorted order
        pick = tied[0] if len(tied) == 1 else tied[int(rng.random() * len(tied))]
        chosen = available.pop(pick)
        log_gaps.append(abs(chosen.log_volume - target))
        placebo.append({
            "action_id": "PLC-" + conf["action_id"],
            "drug": chosen.drug,
            "hlt": chosen.hlt,
            "action_date": conf["action_date"],
            "matched_to": conf["action_id"],
            "volume": chosen.raw_volume,
            "matched_volume": conf[volume_col],
        })
    placebo.sort(key=lambda r: r["matched_to"])
    unmatched.sort(key=lambda r: r["action_id"])
    return PlaceboResult(placebo, unmatched, rejected, warnings, log_gaps,
                         [r["action_id"] for r in processing])


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Build matched placebo pairs.")
    parser.add_argument("--confirmed", required=True)
    parser.add_argument("--universe", required=True)
    parser.add_argument("--exclude", required=True)
    parser.add_argument("--out-dir", default=".")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--volume-col", default="volume")
    parser.add_argument("--order", choices=ORDERS, default=DEFAULT_ORDER,
                        help="processing order of confirmed pairs: seeded permutation "
                             "(default) or id-sorted (the earlier behaviour)")
    args = parser.parse_args(argv)
    vol = args.volume_col
    try:
        _, confirmed = read_csv(args.confirmed,
                                ["action_id", "drug", "hlt", "action_date", vol])
        _, universe = read_csv(args.universe, ["drug", "hlt", vol])
        _, exclude = read_csv(args.exclude, ["drug", "hlt"])
        result = build_placebos(confirmed, universe, exclude, args.seed, vol, args.order)
    except (ValueError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    write_csv(os.path.join(args.out_dir, "placebo_pairs.csv"), PLACEBO_FIELDS, result.placebo)
    write_csv(os.path.join(args.out_dir, "unmatched.csv"), UNMATCHED_FIELDS, result.unmatched)
    write_csv(os.path.join(args.out_dir, "rejected_universe.csv"), REJECTED_FIELDS, result.rejected)

    for warning in result.warnings:
        print(f"WARNING: {warning}", file=sys.stderr)
    print(f"processing order: {args.order} (seed {args.seed})")
    print(f"placebo pairs written: {len(result.placebo)}")
    print(f"unmatched confirmed pairs: {len(result.unmatched)}")
    print(f"rejected universe rows: {len(result.rejected)}")
    if result.log_gaps:
        mean_gap = sum(result.log_gaps) / len(result.log_gaps)
        print(f"|delta log10 volume| mean={mean_gap:.4f} max={max(result.log_gaps):.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
