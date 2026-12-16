"""Merge two independent label sheets and a third person's adjudication.

Usage:
    python adjudicate.py A.csv B.csv [C.csv] --out-dir DIR [--strict]

A and B are completed independently; C (optional) is filled by a third
person and may contain only the disagreeing rows, matched by doc_id.

Outputs, written to --out-dir:
    gold_labels.csv    doc_id, then for each of q1..q4 a `_final` and a
                       `_status` column (status: agreed, adjudicated, pending)
    disagreements.csv  doc_id, questions   (e.g. "q1;q3"; ids only)

gold_labels.csv necessarily holds the final Q3/Q4 cell values (patient
wording), so store it outside the repository like the label sheets
(guidelines section 7). Standard output carries COUNTS ONLY: n docs and
agreed / adjudicated / pending per question. No sheet text is printed.

Rules per document and per question
-----------------------------------
* Q1 and Q2: values are stripped and compared exactly (as kappa.py does).
  A blank Q1 or Q2 in sheet A or B is an error.
* Q3: compared as the SET of normalised events. Q4: compared as the mapping
  {normalised event: label}. Normalisation and parsing are kappa_events.norm
  and kappa_events.parse_cells (lowercase, collapsed whitespace, duplicate
  events collapse, malformed Q4 entries are skipped).
* A equals B -> status agreed, final = the shared value.
* Otherwise, if C has a "worked" row for the doc (its Q1 is not blank; Q1
  is never blank in a finished row, guidelines section 6) -> status
  adjudicated, final = C's value, with one exception for Q3 and Q4: a blank
  C cell there means "empty set" ONLY when C's Q1 is `no` or `unclear`
  (guidelines v2 section 1: those leave Q3 and Q4 empty). With Q1 `yes` a
  blank Q3/Q4 cell is a validation error (the marker for no events is
  `none`). An empty final Q3/Q4 whose final Q1 is `yes` is written `none`.
* Otherwise -> status pending, final blank.
* A sheet-C row whose doc_id is not a disagreement (on any question), a
  repeated C doc_id, and docs present in only one of A and B are errors.

Validation first
----------------
Before anything is compared, validate_sheet.check_row is run on every row of
sheet A and sheet B and on the WORKED rows of sheet C (unworked C rows are
ignored). Any problem exits 2 with COUNTS ONLY on stderr (rows with problems
per sheet and how often each rule id fired; run validate_sheet.py on the
sheet for row numbers) and no output files are written. Reason:
kappa_events.parse_cells silently skips a malformed Q4 entry, so two
different malformed sheets could otherwise compare as "agreed". This also
means C's Q1 and Q2 values must be in the allowed set (the constants live in
validate_sheet); an invalid C value never becomes a gold value.

Final Q3 is the sorted normalised events joined with " | "; final Q4 is the
sorted "event=label" entries joined with " | ".

--strict: exit 1 if any question of any doc is pending. Errors exit 2.
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import Counter

from kappa_events import parse_cells
from validate_sheet import NO, UNCLEAR, check_row

QUESTIONS = ("q1", "q2", "q3", "q4")
COLUMN = {"q1": "q1_personal_report", "q2": "q2_adverse_event_blamed",
          "q3": "q3_events_in_patient_words", "q4": "q4_relation"}
STATUSES = ("agreed", "adjudicated", "pending")


class AdjudicationError(ValueError):
    """Raised for inconsistent inputs (exit code 2 on the command line)."""


def _cells(row):
    return {q: (row.get(COLUMN[q]) or "").strip() for q in QUESTIONS}


def read_sheet(path):
    """Return {doc_id: {"q1","q2","q3","q4": stripped cell}} in file order."""
    out = {}
    need = ("doc_id",) + tuple(COLUMN.values())
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        missing = [c for c in need if c not in (reader.fieldnames or [])]
        if missing:
            raise AdjudicationError(f"{path}: missing columns {missing}")
        for lineno, r in enumerate(reader, 2):
            doc = (r["doc_id"] or "").strip()
            if not doc:
                raise AdjudicationError(f"{path}:{lineno}: blank doc_id")
            if doc in out:
                raise AdjudicationError(f"{path}:{lineno}: duplicate doc_id {doc!r}")
            out[doc] = _cells(r)
    return out


def q3_value(cells):
    """Normalised event set of a row, as a sorted tuple."""
    events, _, _ = parse_cells(cells["q3"], cells["q4"])
    return tuple(sorted(events))


def q4_value(cells):
    """Normalised {event: label} of a row, as a sorted tuple of pairs."""
    _, labels, _ = parse_cells(cells["q3"], cells["q4"])
    return tuple(sorted(labels.items()))


def value_of(q, cells):
    """Comparable value of one question for one row."""
    if q in ("q1", "q2"):
        return cells[q]
    return q3_value(cells) if q == "q3" else q4_value(cells)


def render(q, value):
    """Cell text for a comparable value."""
    if q in ("q1", "q2"):
        return value
    if q == "q3":
        return " | ".join(value)
    return " | ".join(f"{ev}={lab}" for ev, lab in value)


def is_worked(cells):
    """A sheet-C row is worked when its Q1 is not blank (guidelines section 6)."""
    return bool(cells["q1"])


def check_sheets(sheet_a, sheet_b, sheet_c):
    """Run validate_sheet.check_row on A, B and the worked rows of C.

    Raises AdjudicationError (counts only, no doc_ids, no text) if any row
    has a problem.
    """
    lines = []
    for name, sheet, worked_only in (("A", sheet_a, False), ("B", sheet_b, False),
                                     ("C (worked rows)", sheet_c, True)):
        n_rows = n_bad = 0
        rules = Counter()
        for doc, cells in sheet.items():
            if worked_only and not is_worked(cells):
                continue
            n_rows += 1
            found = check_row({"doc_id": doc, **{COLUMN[q]: cells[q] for q in QUESTIONS}})
            if found:
                n_bad += 1
                rules.update(found)
        if n_bad:
            detail = ", ".join(f"{rule} x{n}" for rule, n in sorted(rules.items()))
            lines.append(f"  sheet {name}: {n_bad} of {n_rows} rows have problems ({detail})")
    if lines:
        raise AdjudicationError(
            "validate_sheet row checks failed (counts only; run validate_sheet.py "
            "on the sheet for row numbers):\n" + "\n".join(lines))


def adjudicate(sheet_a, sheet_b, sheet_c=None):
    """Return (gold_rows, disagreement_rows, counts).

    gold_rows: list of dicts with doc_id and q?_final / q?_status.
    disagreement_rows: list of (doc_id, [question names]).
    counts: {"n_docs": int, q: {status: n}}.
    """
    sheet_c = sheet_c or {}
    only = sorted(set(sheet_a) ^ set(sheet_b))
    if only:
        raise AdjudicationError(
            f"{len(only)} doc_id(s) are in only one of sheet A and sheet B: "
            + ", ".join(only))
    for q in ("q1", "q2"):
        for name, sheet in (("A", sheet_a), ("B", sheet_b)):
            blank = [d for d, c in sheet.items() if not c[q]]
            if blank:
                raise AdjudicationError(
                    f"sheet {name}: blank {COLUMN[q]} for doc_id(s) " + ", ".join(blank))
    check_sheets(sheet_a, sheet_b, sheet_c)

    gold, disagreements = [], []
    counts = {"n_docs": len(sheet_a), **{q: dict.fromkeys(STATUSES, 0) for q in QUESTIONS}}
    for doc, a in sheet_a.items():
        b = sheet_b[doc]
        disagreed = [q for q in QUESTIONS if value_of(q, a) != value_of(q, b)]
        if disagreed:
            disagreements.append((doc, disagreed))
        c = sheet_c.get(doc)
        worked = c is not None and is_worked(c)
        entry = {"doc_id": doc}
        for q in QUESTIONS:
            if q not in disagreed:
                final, status = render(q, value_of(q, a)), "agreed"
            elif worked and (q in ("q1", "q2") or c[q] or c["q1"] in (NO, UNCLEAR)):
                final, status = render(q, value_of(q, c)), "adjudicated"
            else:
                final, status = "", "pending"
            if q in ("q3", "q4") and status != "pending" and not final and entry["q1_final"] == "yes":
                final = "none"          # guidelines v2: a blank never means "no events"
            entry[f"{q}_final"], entry[f"{q}_status"] = final, status
            counts[q][status] += 1
        gold.append(entry)

    disputed = {d for d, _ in disagreements}
    stray = [d for d in sheet_c if d not in disputed]
    if stray:
        raise AdjudicationError(
            f"{len(stray)} sheet-C row(s) are not disagreements: " + ", ".join(stray))
    return gold, disagreements, counts


def write_outputs(out_dir, gold, disagreements):
    os.makedirs(out_dir, exist_ok=True)
    gold_path = os.path.join(out_dir, "gold_labels.csv")
    dis_path = os.path.join(out_dir, "disagreements.csv")
    cols = ["doc_id"] + [f"{q}_{k}" for q in QUESTIONS for k in ("final", "status")]
    with open(gold_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=cols)
        w.writeheader()
        w.writerows(gold)
    with open(dis_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["doc_id", "questions"])
        for doc, qs in disagreements:
            w.writerow([doc, ";".join(qs)])
    return gold_path, dis_path


def print_counts(counts, gold_path, dis_path, out=None):
    out = out or sys.stdout
    print(f"n docs: {counts['n_docs']}", file=out)
    for q in QUESTIONS:
        c = counts[q]
        print(f"{q}: agreed {c['agreed']}, adjudicated {c['adjudicated']}, "
              f"pending {c['pending']}", file=out)
    print(f"wrote {gold_path}", file=out)
    print(f"wrote {dis_path}", file=out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Merge sheets A, B and adjudication sheet C.")
    ap.add_argument("sheet_a")
    ap.add_argument("sheet_b")
    ap.add_argument("sheet_c", nargs="?")
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--strict", action="store_true",
                    help="exit 1 if any question is still pending")
    args = ap.parse_args(argv)
    try:
        sheet_c = read_sheet(args.sheet_c) if args.sheet_c else None
        gold, dis, counts = adjudicate(
            read_sheet(args.sheet_a), read_sheet(args.sheet_b), sheet_c)
    except AdjudicationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    gold_path, dis_path = write_outputs(args.out_dir, gold, dis)
    print_counts(counts, gold_path, dis_path)
    pending = sum(counts[q]["pending"] for q in QUESTIONS)
    return 1 if (args.strict and pending) else 0


if __name__ == "__main__":
    sys.exit(main())
