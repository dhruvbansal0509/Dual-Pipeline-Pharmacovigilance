"""Tests for check_generic_agreement.py on INVENTED data. Expected counts were worked out by hand."""
import csv
import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from diff_helpers import ROOT, make_tree, read_lf, run_script  # noqa: E402
import check_generic_agreement as cga  # noqa: E402

COLS = ["primaryid", "drugname", "generic_name", "drug_id", "pt"]
LEXICON = [["variant", "generic", "drug_id"],
           ["zoloft", "sertraline", "D1"], ["sertraline", "sertraline", "D1"],
           ["atorvastatin", "atorvastatin", "D2"], ["metformin", "metformin", "D3"],
           ["simvastatin", "simvastatin", "D4"]]
ROWS = [
    ["a", "zoloft", "sertraline", "D1", ""],                    # agrees
    ["b", "zoloft 50 mg tablet", "brandx", "D1", ""],           # disagrees; matched only via normalised 'zoloft'
    ["c", "zoloft", "metformin", "D1", ""],                     # disagrees; name matched as written -> NOT via normaliser
    ["d", "metformin er", "metformin", "D3", ""],               # agrees
    ["e", "mystery", "", "", ""],                               # no generic_name -> not counted
    ["f", "mystery", "foo", "", ""],                            # generic but no drug_id -> not comparable
    ["g", "zzz", "bar", "D99", ""],                             # drug_id unknown to the lexicon -> not comparable
    ["h", "Zoloft 50 mg", " Sertraline ", "D1", ""],            # case/space-insensitive agreement
    # i: disagrees (D2 is atorvastatin) but NOT counted as via-normaliser: enrich.py tries the generic_name as written
    #    before normalising, and 'simvastatin' is in the lexicon, so enrich would have matched on it (an artificial row that
    #    pins this precedence rule).
    ["i", "atorvastatin calcium", "simvastatin", "D2", ""],
    ["k", "metformin er 500 mg", "unknowngen", "D3", ""],        # disagrees; only normalize() finds 'metformin' -> via normaliser
]
EXPECTED = {"rows": 10, "rows_with_generic_name": 9, "comparable": 7, "not_comparable": 2,
            "disagree": 4, "disagree_via_normaliser": 2}


def _w(path, rows):
    with open(path, "w", encoding="utf-8", newline="") as f:
        csv.writer(f, lineterminator="\n").writerows(rows)


@pytest.fixture()
def files(tmp_path):
    _w(tmp_path / "s.csv", [COLS] + ROWS)
    _w(tmp_path / "lex.csv", LEXICON)
    return tmp_path / "s.csv", tmp_path / "lex.csv"


def test_counts_on_invented_data(files):
    assert cga.check(*files) == EXPECTED


def test_case_and_space_insensitive(files):
    s, lex = files
    _w(s, [COLS, ["h", "zoloft", " SERTRALINE ", "D1", ""]])
    c = cga.check(s, lex)
    assert (c["rows_with_generic_name"], c["comparable"], c["disagree"]) == (1, 1, 0)


def test_drug_id_with_two_generics_accepts_either(tmp_path):
    _w(tmp_path / "lex.csv", [["variant", "generic", "drug_id"], ["brandq", "gen one", "D5"], ["brandr", "gen two", "D5"]])
    _w(tmp_path / "s.csv", [COLS, ["a", "x", "gen one", "D5", ""], ["b", "x", "gen two", "D5", ""], ["c", "x", "gen three", "D5", ""]])
    c = cga.check(tmp_path / "s.csv", tmp_path / "lex.csv")
    assert (c["comparable"], c["disagree"]) == (3, 1)


def test_cli_prints_counts_only(files, capsys):
    assert cga.main([str(files[0]), str(files[1])]) == 0
    lines = capsys.readouterr().out.strip().splitlines()
    assert all(re.fullmatch(r"[a-z_]+=(\d+|unavailable)", l) for l in lines), lines
    assert dict(l.split("=") for l in lines) == {k: str(v) for k, v in EXPECTED.items()}


def test_missing_column_gives_error_exit(tmp_path, capsys):
    _w(tmp_path / "s.csv", [["primaryid", "drugname", "generic_name"], ["a", "x", "y"]])
    _w(tmp_path / "lex.csv", LEXICON)
    assert cga.main([str(tmp_path / "s.csv"), str(tmp_path / "lex.csv")]) == 1
    assert "drug_id" in capsys.readouterr().err


def test_wrong_argument_count_returns_2(capsys):
    assert cga.main(["only_one.csv"]) == 2


def _tree_with_checker(dst, with_normalizer):
    make_tree(dst, "enrich", "enrich_normalise.diff", with_normalizer)
    (dst / "check_generic_agreement.py").write_text(read_lf(ROOT / "check_generic_agreement.py"), encoding="utf-8", newline="\n")
    return dst


def test_normaliser_unavailable_is_reported_not_guessed(tmp_path):
    tree = _tree_with_checker(tmp_path / "nomod", False)
    _w(tree / "s.csv", [COLS] + ROWS)
    _w(tree / "lex.csv", LEXICON)
    out = run_script(tree, "check_generic_agreement.py", "s.csv", "lex.csv").stdout
    got = dict(l.split("=") for l in out.strip().splitlines())
    assert got["disagree"] == "4" and got["disagree_via_normaliser"] == "unavailable"


ENRICH_ROWS = [  # same shape as the enrich tests: p4 has a pre-existing generic_name that disagrees with the lexicon
    ["p1", "c1", "zoloft 50 mg tablet", "", "nausea"],
    ["p2", "c2", "Atorvastatin Calcium", "", "headache"],
    ["p3", "c3", "mystery drug", "", "vertigo"],
    ["p4", "c4", "zoloft 50 mg tablet", "brandx", "nausea"],
    ["p5", "c5", "zoloft", "", "nausea"],
    ["p6", "c6", "", "", ""],
    ["p7", "c7", "metformin er", "", ""],
]


def _enrich_then_check(tmp_path, diff):
    tree = make_tree(tmp_path / ("p" if diff else "u"), "enrich", diff, True)
    (tree / "check_generic_agreement.py").write_text(read_lf(ROOT / "check_generic_agreement.py"), encoding="utf-8", newline="\n")
    _w(tree / "in.csv", [["primaryid", "caseid", "drugname", "generic_name", "pt"]] + ENRICH_ROWS)
    _w(tree / "lex.csv", [["variant", "generic", "drug_id"], ["zoloft", "sertraline", "D1"], ["sertraline", "sertraline", "D1"],
                          ["atorvastatin", "atorvastatin", "D2"], ["metformin", "metformin", "D3"]])
    _w(tree / "pthlt.csv", [["pt", "pt_id", "hlt", "hlt_id"], ["nausea", "P1", "x", "H1"], ["headache", "P2", "y", "H2"]])
    run_script(tree, "enrich.py", "in.csv", "--drug-lexicon", "lex.csv", "--pt-hlt", "pthlt.csv", "--out", "out.csv")
    out = run_script(tree, "check_generic_agreement.py", "out.csv", "lex.csv").stdout
    return dict(l.split("=") for l in out.strip().splitlines())


def test_end_to_end_after_patched_enrich(tmp_path):
    """Only p4 disagrees (kept 'brandx', drug_id from the normalised name) and it IS a normaliser match."""
    assert _enrich_then_check(tmp_path, "enrich_normalise.diff") == {
        "rows": "7", "rows_with_generic_name": "5", "comparable": "5", "not_comparable": "0",
        "disagree": "1", "disagree_via_normaliser": "1"}


def test_end_to_end_after_unpatched_enrich(tmp_path):
    """Original enrich: p4 gets no drug_id (not comparable); only p5 resolves, so nothing disagrees."""
    assert _enrich_then_check(tmp_path, None) == {
        "rows": "7", "rows_with_generic_name": "2", "comparable": "1", "not_comparable": "1",
        "disagree": "0", "disagree_via_normaliser": "0"}
