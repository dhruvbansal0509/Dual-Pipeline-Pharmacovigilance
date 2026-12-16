"""Tests for enrich_normalise.diff. The attached enrich.py is COPIED to a temp dir, the diff is applied there, and the
patched copy is run on INVENTED data. Expected values below were derived by hand from the brief, not from the code."""
import csv
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from diff_helpers import ROOT, apply_diff, make_tree, read_lf, run_script, apply_unified_diff  # noqa: E402

DIFF = "enrich_normalise.diff"
COLS = ["primaryid", "caseid", "drugname", "generic_name", "pt"]
MAIN_ROWS = [
    ["p1", "c1", "zoloft 50 mg tablet", "", "nausea"],      # resolves via normalised 'zoloft'
    ["p2", "c2", "Atorvastatin Calcium", "", "headache"],   # resolves via normalised 'atorvastatin'
    ["p3", "c3", "mystery drug", "", "vertigo"],            # unknown drug; PT not in the PT->HLT table
    ["p4", "c4", "zoloft 50 mg tablet", "brandx", "nausea"],  # non-empty generic_name must stay
    ["p5", "c5", "zoloft", "", "nausea"],                   # direct hit, no normalisation needed
    ["p6", "c6", "", "", ""],                               # empty drug name, no event
    ["p7", "c7", "metformin er", "", ""],                   # resolves via normalised 'metformin'
]
NO_NORM_ROWS = [
    ["p1", "c1", "zoloft", "", "nausea"],                   # direct hit
    ["p2", "c2", "mystery drug", "", "headache"],           # unknown; normalises to itself
    ["p3", "c3", "", "", ""],
]
LEXICON = [["variant", "generic", "drug_id"],
           ["zoloft", "sertraline", "D1"], ["sertraline", "sertraline", "D1"],
           ["atorvastatin", "atorvastatin", "D2"], ["metformin", "metformin", "D3"]]
PT_HLT = [["pt", "pt_id", "hlt", "hlt_id"],
          ["nausea", "P1", "gastrointestinal signs and symptoms", "H1"],
          ["headache", "P2", "headaches nec", "H2"]]


def _write(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows(rows)


def _run(tree: Path, structured_rows, tag="out"):
    d = tree
    _write(d / f"{tag}_in.csv", [COLS] + structured_rows)
    _write(d / "lex.csv", LEXICON)
    _write(d / "pthlt.csv", PT_HLT)
    run_script(d, "enrich.py", f"{tag}_in.csv", "--drug-lexicon", "lex.csv", "--pt-hlt", "pthlt.csv",
               "--out", f"{tag}.csv", "--min-match", "0.8")
    out_bytes = (d / f"{tag}.csv").read_bytes()
    rep = json.loads((d / f"{tag}.csv.report.json").read_text())
    return out_bytes, rep


def _rows(out_bytes):
    return list(csv.DictReader(out_bytes.decode("utf-8").splitlines()))


@pytest.fixture()
def trees(tmp_path):
    return {
        "plain": make_tree(tmp_path / "plain", "enrich", None, True),          # unpatched reference
        "patched": make_tree(tmp_path / "patched", "enrich", DIFF, True),
        "nomod": make_tree(tmp_path / "nomod", "enrich", DIFF, False),         # normalize_drug_name hidden
        "plain_nomod": make_tree(tmp_path / "plain_nomod", "enrich", None, False),
    }


def test_diff_applies_cleanly_and_python_applier_agrees(tmp_path):
    a = make_tree(tmp_path / "a", "enrich", DIFF, False)
    b = make_tree(tmp_path / "b", "enrich", DIFF, False, force_python=True)
    assert (a / "enrich.py").read_text() == (b / "enrich.py").read_text()
    assert "matched_via_normalised" in (a / "enrich.py").read_text()


def test_python_applier_rejects_a_diff_that_does_not_match():
    """The fallback applier must fail loudly (not silently skip) when a context line is different."""
    src = read_lf(ROOT / "enrich.py").replace("bad_d, bad_p = Counter(), Counter()", "bad_d = Counter()")
    with pytest.raises(ValueError):
        apply_unified_diff(src, read_lf(ROOT / DIFF))


def test_resolution_and_untouched_generic(trees):
    out, rep = _run(trees["patched"], MAIN_ROWS)
    rows = _rows(out)
    got = [(r["generic_name"], r["drug_id"], r["pt_id"], r["hlt_id"]) for r in rows]
    assert got == [
        ("sertraline", "D1", "P1", "H1"),     # "Zoloft 50 mg Tablet" -> zoloft -> sertraline
        ("atorvastatin", "D2", "P2", "H2"),   # "Atorvastatin Calcium" -> atorvastatin
        ("", "", "", ""),                     # unknown name stays unresolved
        ("brandx", "D1", "P1", "H1"),         # non-empty generic_name NOT overwritten (drug_id may be filled)
        ("sertraline", "D1", "P1", "H1"),
        ("", "", "", ""),
        ("metformin", "D3", "", ""),
    ]


def test_counters_patched(trees):
    _, rep = _run(trees["patched"], MAIN_ROWS)
    assert rep["rows"] == 7
    assert rep["matched_via_normalised"] == 4          # rows p1, p2, p4, p7 (not p5, which matched as written)
    assert rep["drug_mapped_share"] == round(5 / 7, 3)
    assert rep["event_rows"] == 5
    assert rep["event_rows_with_hlt_share"] == 0.8
    assert rep["G5"] == "PASS"
    assert rep["top_unmapped_drugs"] == [["mystery drug", 1], ["", 1]]
    assert rep["top_unmapped_pts"] == [["vertigo", 1]]
    assert "normaliser_unavailable" not in rep


def test_unpatched_reference_values(trees):
    """Hand-derived values for the ORIGINAL enrich.py, so the comparison below is meaningful."""
    out, rep = _run(trees["plain"], MAIN_ROWS)
    assert rep["drug_mapped_share"] == round(1 / 7, 3)   # only p5 matched as written
    assert rep["event_rows_with_hlt_share"] == 0.8


def test_g5_is_unaffected_and_exactly_one_new_counter(trees):
    _, plain = _run(trees["plain"], MAIN_ROWS, "p")
    _, patched = _run(trees["patched"], MAIN_ROWS, "q")
    assert set(patched) - set(plain) == {"matched_via_normalised"}
    assert set(plain) - set(patched) == set()
    for k in ("rows", "event_rows", "event_rows_with_hlt_share", "G5", "top_unmapped_pts"):
        assert patched[k] == plain[k], k       # HLT lookup is by PT only: the G5 verdict cannot move


def test_no_normalisation_needed_gives_byte_identical_output(trees):
    out_plain, rep_plain = _run(trees["plain"], NO_NORM_ROWS, "p")
    out_patched, rep_patched = _run(trees["patched"], NO_NORM_ROWS, "q")
    assert out_patched == out_plain
    assert rep_patched["matched_via_normalised"] == 0
    rest = {k: v for k, v in rep_patched.items() if k != "matched_via_normalised"}
    assert rest == rep_plain


def test_import_failure_behaves_like_unpatched_and_counts_once(trees):
    out_plain, rep_plain = _run(trees["plain_nomod"], MAIN_ROWS, "p")
    out_nomod, rep_nomod = _run(trees["nomod"], MAIN_ROWS, "q")     # no crash, several rows would have needed it
    assert out_nomod == out_plain
    assert rep_nomod["normaliser_unavailable"] == 1
    assert rep_nomod["matched_via_normalised"] == 0
    extra = {k: v for k, v in rep_nomod.items() if k not in ("matched_via_normalised", "normaliser_unavailable")}
    assert extra == rep_plain


def test_output_columns_unchanged(trees):
    out_plain, _ = _run(trees["plain"], MAIN_ROWS, "p")
    out_patched, _ = _run(trees["patched"], MAIN_ROWS, "q")
    assert out_patched.split(b"\n", 1)[0] == out_plain.split(b"\n", 1)[0]
