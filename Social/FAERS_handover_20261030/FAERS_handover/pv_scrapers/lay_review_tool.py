"""Human review round-trip for lay-term candidate files.

    python lay_review_tool.py export lexicons/lay_to_pt_candidates.csv --out lay_review_sheet.csv
    python lay_review_tool.py apply  completed_sheet.csv --out lay_to_pt_reviewed.csv [--allow-pending] [--sheet2 other.csv]

export : candidates -> a sheet (lay_term, pt, category, reviewer_decision, reviewer_pt, reviewer_note), sorted by pt, lay_term.
apply  : reviewer_decision = accept | change | reject (case/space-insensitive).
           accept -> keep the row with its pt;  change -> take reviewer_pt;  reject -> drop the row.
         Output columns: lay_term, pt, category, source, needs_review. Decided rows get source=human_reviewed,
         needs_review=0. Pending rows (see --allow-pending) and conflict rows keep their draft pt with
         source=llm_draft, needs_review=1.
Rules (all problems are collected and reported together, by SPREADSHEET row number: header = row 1, first data row = 2):
  * blank decision is an error, unless --allow-pending (then the row stays a draft);
  * any other decision value is an error; 'change' needs a non-empty reviewer_pt;
  * category=ambiguous rows need a non-empty reviewer_note whenever a decision is given;
  * a lay_term may appear only once per sheet.
--sheet2 FILE : a second reviewer's completed sheet. Rows where the two decisions or reviewer_pt differ (or the term is
         missing from one sheet) are written to review_conflicts.csv next to --out and are NOT decided: they stay drafts.
Only counts are printed (never lay terms). Standard library only.
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

SHEET_COLUMNS = ["lay_term", "pt", "category", "reviewer_decision", "reviewer_pt", "reviewer_note"]
OUT_COLUMNS = ["lay_term", "pt", "category", "source", "needs_review"]
CONFLICT_COLUMNS = ["lay_term", "pt", "decision_1", "reviewer_pt_1", "decision_2", "reviewer_pt_2", "note_1", "note_2"]
DECISIONS = {"accept", "change", "reject"}


class ReviewError(Exception):
    """Raised when a sheet breaks a rule; the message lists spreadsheet row numbers."""


def _read(path, required):
    with open(path, newline="", encoding="utf-8-sig") as f:      # utf-8-sig: tolerate the BOM Excel adds
        rd = csv.DictReader(f)
        missing = [c for c in required if c not in (rd.fieldnames or [])]
        if missing:
            raise ReviewError(f"{path}: missing column(s) {missing}")
        return list(rd)


def _norm(x):
    return (x or "").strip()


def export(candidates, out):
    """Write the review sheet. Returns the number of rows."""
    rows = _read(candidates, ["lay_term", "pt", "category"])
    rows.sort(key=lambda r: (_norm(r["pt"]), _norm(r["lay_term"])))
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(SHEET_COLUMNS)
        for r in rows:
            w.writerow([_norm(r["lay_term"]), _norm(r["pt"]), _norm(r["category"]), "", "", ""])
    return len(rows)


def _parse_sheet(path, allow_pending):
    """-> list of dicts with decision/reviewer_pt/note normalised and 'row' = spreadsheet row. Raises ReviewError."""
    rows = _read(path, SHEET_COLUMNS)
    problems = {"blank decision": [], "invalid decision": [], "change without reviewer_pt": [],
                "ambiguous without reviewer_note": [], "duplicate lay_term": []}
    seen, out = set(), []
    for i, r in enumerate(rows):
        n = i + 2
        term = _norm(r["lay_term"]).lower()
        dec = _norm(r["reviewer_decision"]).lower()
        rpt = _norm(r["reviewer_pt"]).lower()
        note = _norm(r["reviewer_note"])
        cat = _norm(r["category"])
        if term in seen:
            problems["duplicate lay_term"].append(n)
        seen.add(term)
        if not dec:
            if not allow_pending:
                problems["blank decision"].append(n)
        elif dec not in DECISIONS:
            problems["invalid decision"].append(n)
        else:
            if dec == "change" and not rpt:
                problems["change without reviewer_pt"].append(n)
            if cat == "ambiguous" and not note:
                problems["ambiguous without reviewer_note"].append(n)
        out.append({"row": n, "lay_term": term, "pt": _norm(r["pt"]).lower(), "category": cat,
                    "decision": dec, "reviewer_pt": rpt, "note": note})
    msgs = [f"{k}: row(s) {', '.join(map(str, v))}" for k, v in problems.items() if v]
    if msgs:
        raise ReviewError(f"{path}: " + "; ".join(msgs))
    return out


def _conflicts(s1, s2):
    """Rows (by lay_term) where decision or reviewer_pt differ, or the term is missing from one sheet."""
    by2 = {r["lay_term"]: r for r in s2}
    out, seen = [], set()
    for a in s1:
        seen.add(a["lay_term"])
        b = by2.get(a["lay_term"])
        if b is None:
            out.append([a["lay_term"], a["pt"], a["decision"], a["reviewer_pt"], "(missing)", "", a["note"], ""])
        elif (a["decision"], a["reviewer_pt"]) != (b["decision"], b["reviewer_pt"]):
            out.append([a["lay_term"], a["pt"], a["decision"], a["reviewer_pt"], b["decision"], b["reviewer_pt"],
                        a["note"], b["note"]])
    for b in s2:
        if b["lay_term"] not in seen:
            out.append([b["lay_term"], b["pt"], "(missing)", "", b["decision"], b["reviewer_pt"], "", b["note"]])
    return out


def apply_sheet(sheet, out, allow_pending=False, sheet2=None):
    """Apply a completed sheet. Returns a counts dict. Raises ReviewError (nothing is written) on rule breaks."""
    s1 = _parse_sheet(sheet, allow_pending)
    conflicts = []
    if sheet2:
        s2 = _parse_sheet(sheet2, allow_pending)
        conflicts = _conflicts(s1, s2)
    conflict_terms = {c[0] for c in conflicts}
    counts = {"accepted": 0, "changed": 0, "rejected": 0, "pending": 0, "conflicts": len(conflicts)}
    out_rows = []
    for r in s1:
        draft = [r["lay_term"], r["pt"], r["category"], "llm_draft", 1]
        if r["lay_term"] in conflict_terms:
            out_rows.append(draft)
        elif not r["decision"]:
            counts["pending"] += 1
            out_rows.append(draft)
        elif r["decision"] == "reject":
            counts["rejected"] += 1
        elif r["decision"] == "change":
            counts["changed"] += 1
            out_rows.append([r["lay_term"], r["reviewer_pt"], r["category"], "human_reviewed", 0])
        else:
            counts["accepted"] += 1
            out_rows.append([r["lay_term"], r["pt"], r["category"], "human_reviewed", 0])
    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(OUT_COLUMNS)
        w.writerows(out_rows)
    if sheet2:
        cpath = Path(out).parent / "review_conflicts.csv"
        with open(cpath, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f, lineterminator="\n")
            w.writerow(CONFLICT_COLUMNS)
            w.writerows(conflicts)
    counts["written"] = len(out_rows)
    return counts


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("export")
    e.add_argument("candidates")
    e.add_argument("--out", required=True)
    a = sub.add_parser("apply")
    a.add_argument("sheet")
    a.add_argument("--out", required=True)
    a.add_argument("--allow-pending", action="store_true")
    a.add_argument("--sheet2")
    args = ap.parse_args(argv)
    try:
        if args.cmd == "export":
            print(f"exported {export(args.candidates, args.out)} rows")
        else:
            c = apply_sheet(args.sheet, args.out, args.allow_pending, args.sheet2)
            print(" ".join(f"{k}={v}" for k, v in c.items()))
    except ReviewError as err:
        print(f"ERROR {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
