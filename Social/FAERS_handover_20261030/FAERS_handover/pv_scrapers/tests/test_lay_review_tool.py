"""Tests for lay_review_tool.py with INVENTED data (one test per rule)."""
import csv
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import lay_review_tool as t  # noqa: E402

CANDS = [
    ["lay_term", "pt", "category", "source", "needs_review"],
    ["zzz alpha", "pt b", "neuro", "llm_draft", "1"],
    ["aaa beta", "pt a", "neuro", "llm_draft", "1"],
    ["mmm gamma", "pt a", "ambiguous", "llm_draft", "1"],
    ["ccc delta", "pt c", "gi", "llm_draft", "1"],
]


def _w(path, rows, bom=False):
    with open(path, "w", encoding="utf-8-sig" if bom else "utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows(rows)


def _r(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.reader(f))


def _sheet(tmp, decisions, name="sheet.csv", bom=False):
    """decisions: {lay_term: (decision, reviewer_pt, note)}; sheet rows come from export() so order is the real one."""
    cand = tmp / "cands.csv"
    _w(cand, CANDS)
    t.export(cand, tmp / "raw_sheet.csv")
    rows = _r(tmp / "raw_sheet.csv")
    for row in rows[1:]:
        d = decisions.get(row[0], ("", "", ""))
        row[3], row[4], row[5] = d
    _w(tmp / name, rows, bom)
    return tmp / name


FULL = {"aaa beta": ("accept", "", ""), "mmm gamma": ("change", "  PT X ", "context needed"),
        "zzz alpha": ("reject", "", ""), "ccc delta": ("accept", "", "")}


def test_export_columns_sort_and_blanks(tmp_path):
    _w(tmp_path / "c.csv", CANDS)
    assert t.export(tmp_path / "c.csv", tmp_path / "s.csv") == 4
    rows = _r(tmp_path / "s.csv")
    assert rows[0] == ["lay_term", "pt", "category", "reviewer_decision", "reviewer_pt", "reviewer_note"]
    assert [(r[1], r[0]) for r in rows[1:]] == [("pt a", "aaa beta"), ("pt a", "mmm gamma"), ("pt b", "zzz alpha"), ("pt c", "ccc delta")]
    assert all(r[3:] == ["", "", ""] for r in rows[1:])


def test_accept_change_reject(tmp_path):
    out = tmp_path / "o.csv"
    counts = t.apply_sheet(_sheet(tmp_path, FULL), out)
    assert _r(out) == [
        ["lay_term", "pt", "category", "source", "needs_review"],
        ["aaa beta", "pt a", "neuro", "human_reviewed", "0"],
        ["mmm gamma", "pt x", "ambiguous", "human_reviewed", "0"],     # change takes reviewer_pt (stripped, lowercased)
        ["ccc delta", "pt c", "gi", "human_reviewed", "0"],             # zzz alpha rejected -> dropped
    ]
    assert counts == {"accepted": 2, "changed": 1, "rejected": 1, "pending": 0, "conflicts": 0, "written": 3}


def test_decision_is_case_and_space_insensitive(tmp_path):
    d = dict(FULL, **{"aaa beta": (" Accept ", "", "")})
    t.apply_sheet(_sheet(tmp_path, d), tmp_path / "o.csv")
    assert ["aaa beta", "pt a", "neuro", "human_reviewed", "0"] in _r(tmp_path / "o.csv")


def test_blank_decision_is_an_error_listing_row_numbers(tmp_path):
    d = dict(FULL); del d["aaa beta"]; del d["ccc delta"]          # sheet rows 2 (aaa beta) and 5 (ccc delta) blank
    with pytest.raises(t.ReviewError) as e:
        t.apply_sheet(_sheet(tmp_path, d), tmp_path / "o.csv")
    assert "blank decision: row(s) 2, 5" in str(e.value)
    assert not (tmp_path / "o.csv").exists()                         # nothing written on error


def test_allow_pending_keeps_draft_flags(tmp_path):
    d = dict(FULL); del d["aaa beta"]
    counts = t.apply_sheet(_sheet(tmp_path, d), tmp_path / "o.csv", allow_pending=True)
    assert ["aaa beta", "pt a", "neuro", "llm_draft", "1"] in _r(tmp_path / "o.csv")
    assert counts["pending"] == 1


def test_ambiguous_requires_note_for_every_decision(tmp_path):
    for dec in (("accept", "", ""), ("reject", "", ""), ("change", "pt q", "")):
        d = dict(FULL, **{"mmm gamma": dec})                         # sheet row 3 is the ambiguous one
        with pytest.raises(t.ReviewError) as e:
            t.apply_sheet(_sheet(tmp_path, d), tmp_path / "o.csv")
        assert "ambiguous without reviewer_note: row(s) 3" in str(e.value), dec
    ok = dict(FULL, **{"mmm gamma": ("accept", "", "fine in context")})
    t.apply_sheet(_sheet(tmp_path, ok), tmp_path / "o.csv")


def test_pending_ambiguous_row_needs_no_note(tmp_path):
    d = dict(FULL); del d["mmm gamma"]
    t.apply_sheet(_sheet(tmp_path, d), tmp_path / "o.csv", allow_pending=True)


def test_change_needs_reviewer_pt(tmp_path):
    d = dict(FULL, **{"aaa beta": ("change", " ", "")})
    with pytest.raises(t.ReviewError, match=r"change without reviewer_pt: row\(s\) 2"):
        t.apply_sheet(_sheet(tmp_path, d), tmp_path / "o.csv")


def test_invalid_decision_and_duplicate_terms(tmp_path):
    d = dict(FULL, **{"aaa beta": ("maybe", "", "")})
    with pytest.raises(t.ReviewError, match=r"invalid decision: row\(s\) 2"):
        t.apply_sheet(_sheet(tmp_path, d), tmp_path / "o.csv")
    rows = _r(_sheet(tmp_path, FULL))
    rows.append(list(rows[1]))                                       # duplicate of row 2 -> row 6
    _w(tmp_path / "dup.csv", rows)
    with pytest.raises(t.ReviewError, match=r"duplicate lay_term: row\(s\) 6"):
        t.apply_sheet(tmp_path / "dup.csv", tmp_path / "o.csv")


def test_missing_column_is_reported(tmp_path):
    _w(tmp_path / "bad.csv", [["lay_term", "pt"], ["a", "b"]])
    with pytest.raises(t.ReviewError, match="missing column"):
        t.apply_sheet(tmp_path / "bad.csv", tmp_path / "o.csv")


def test_excel_bom_is_tolerated(tmp_path):
    t.apply_sheet(_sheet(tmp_path, FULL, bom=True), tmp_path / "o.csv")
    assert _r(tmp_path / "o.csv")[0][0] == "lay_term"


def test_sheet2_conflicts_are_listed_not_guessed(tmp_path):
    s1 = _sheet(tmp_path, FULL, "s1.csv")
    other = dict(FULL, **{"aaa beta": ("reject", "", ""),                       # decision differs
                          "mmm gamma": ("change", "pt y", "context needed"),   # reviewer_pt differs
                          })
    s2 = _sheet(tmp_path, other, "s2.csv")
    out = tmp_path / "o.csv"
    counts = t.apply_sheet(s1, out, sheet2=s2)
    assert counts["conflicts"] == 2
    conf = _r(tmp_path / "review_conflicts.csv")
    assert conf[0] == t.CONFLICT_COLUMNS
    assert sorted(r[0] for r in conf[1:]) == ["aaa beta", "mmm gamma"]
    got = {r[0]: r for r in conf[1:]}
    assert got["aaa beta"][2:6] == ["accept", "", "reject", ""]
    assert got["mmm gamma"][2:6] == ["change", "pt x", "change", "pt y"]
    rows = {r[0]: r for r in _r(out)[1:]}
    # conflicted rows are NOT decided: original draft pt, still flagged for review
    assert rows["aaa beta"][1:] == ["pt a", "neuro", "llm_draft", "1"]
    assert rows["mmm gamma"][1:] == ["pt a", "ambiguous", "llm_draft", "1"]
    assert rows["ccc delta"][3:] == ["human_reviewed", "0"]


def test_sheet2_agreement_gives_empty_conflict_file(tmp_path):
    out = tmp_path / "o.csv"
    t.apply_sheet(_sheet(tmp_path, FULL, "s1.csv"), out, sheet2=_sheet(tmp_path, FULL, "s2.csv"))
    assert _r(tmp_path / "review_conflicts.csv") == [t.CONFLICT_COLUMNS]


def test_sheet2_term_missing_from_one_sheet_is_a_conflict(tmp_path):
    s1 = _sheet(tmp_path, FULL, "s1.csv")
    rows = _r(_sheet(tmp_path, FULL, "s2.csv"))
    _w(tmp_path / "s2.csv", [r for r in rows if r[0] != "ccc delta"])
    t.apply_sheet(s1, tmp_path / "o.csv", sheet2=tmp_path / "s2.csv")
    conf = _r(tmp_path / "review_conflicts.csv")[1:]
    assert [r[0] for r in conf] == ["ccc delta"] and conf[0][4] == "(missing)"


def test_sheet2_is_validated_too(tmp_path):
    s1 = _sheet(tmp_path, FULL, "s1.csv")
    d = dict(FULL); del d["ccc delta"]
    with pytest.raises(t.ReviewError, match=r"s2\.csv.*blank decision: row\(s\) 5"):
        t.apply_sheet(s1, tmp_path / "o.csv", sheet2=_sheet(tmp_path, d, "s2.csv"))


def test_cli_prints_counts_only(tmp_path, capsys):
    _w(tmp_path / "c.csv", CANDS)
    assert t.main(["export", str(tmp_path / "c.csv"), "--out", str(tmp_path / "s.csv")]) == 0
    sheet = _sheet(tmp_path, FULL)
    assert t.main(["apply", str(sheet), "--out", str(tmp_path / "o.csv")]) == 0
    printed = capsys.readouterr().out
    assert re.fullmatch(r"exported 4 rows\n(\w+=\d+ )*\w+=\d+\n", printed), printed
    for term in ("aaa beta", "zzz alpha", "mmm gamma", "ccc delta"):
        assert term not in printed


def test_cli_error_exit_code_and_no_terms_in_message(tmp_path, capsys):
    sheet = _sheet(tmp_path, {})                                      # everything blank
    assert t.main(["apply", str(sheet), "--out", str(tmp_path / "o.csv")]) == 1
    err = capsys.readouterr().err
    assert "blank decision: row(s) 2, 3, 4, 5" in err
    assert "aaa beta" not in err


def test_round_trip_on_real_batch2_file(tmp_path):
    src = ROOT / "lexicons" / "lay_to_pt_candidates_batch2.csv"
    t.export(src, tmp_path / "sheet.csv")
    rows = _r(tmp_path / "sheet.csv")
    for r in rows[1:]:
        r[3], r[5] = "accept", ("checked" if r[2] == "ambiguous" else "")
    _w(tmp_path / "done.csv", rows)
    counts = t.apply_sheet(tmp_path / "done.csv", tmp_path / "reviewed.csv")
    n = len(_r(src)) - 1
    assert counts["accepted"] == n and counts["written"] == n
    out = _r(tmp_path / "reviewed.csv")[1:]
    assert all(r[3:] == ["human_reviewed", "0"] for r in out)
