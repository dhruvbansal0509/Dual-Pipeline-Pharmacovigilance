"""Tests for kappa.py (offline, invented data)."""
import math

import pytest

import kappa as k

R1 = [1, 1, 0, 0, 1, 0, 1, 0]
R2 = [1, 0, 0, 0, 1, 1, 1, 0]


def _rows(r1, r2):
    return [(f"d{i + 1}", str(a), str(b)) for i, (a, b) in enumerate(zip(r1, r2))]


def test_required_values():
    res = k.compute_kappa([(str(a), str(b)) for a, b in zip(R1, R2)])
    assert res["observed"] == pytest.approx(0.75)
    assert res["expected"] == pytest.approx(0.5)
    assert res["kappa"] == pytest.approx(0.5)
    assert res["reason"] is None


def test_disagreeing_ids():
    assert k.disagreeing_ids(_rows(R1, R2)) == ["d2", "d6"]


def test_degenerate_expected_agreement_one_is_nan_with_reason():
    res = k.compute_kappa([("a", "a")] * 5)
    assert math.isnan(res["kappa"])
    assert res["expected"] == 1.0
    assert "undefined" in res["reason"]


def test_empty_is_nan():
    res = k.compute_kappa([])
    assert math.isnan(res["kappa"]) and res["n"] == 0


def test_works_with_string_categories():
    pairs = [("yes", "yes"), ("no", "no"), ("unclear", "yes"), ("yes", "yes")]
    res = k.compute_kappa(pairs)
    assert res["observed"] == pytest.approx(0.75)


def test_unclear_reported_both_ways():
    rows = _rows(R1, R2) + [("d9", "unclear", "1")]
    rep = k.report(rows)
    # excluding unclear: back to the required 8 docs
    assert rep["excluded"] == 1
    assert rep["excluding_unclear"]["n"] == 8
    assert rep["excluding_unclear"]["kappa"] == pytest.approx(0.5)
    # unclear as own category: observed 6/9, expected 36/81 -> kappa 0.4
    assert rep["all"]["n"] == 9
    assert rep["all"]["observed"] == pytest.approx(6 / 9)
    assert rep["all"]["expected"] == pytest.approx(36 / 81)
    assert rep["all"]["kappa"] == pytest.approx(0.4)
    assert rep["disagreements"] == ["d2", "d6", "d9"]


def test_unclear_match_is_case_insensitive():
    kept, excluded = k.exclude_unclear([("d1", "Unclear", "yes"), ("d2", "yes", "yes")])
    assert excluded == 1 and [r[0] for r in kept] == ["d2"]


def test_cli_ratings_csv(tmp_path, capsys):
    path = tmp_path / "r.csv"
    path.write_text("doc_id,rater1,rater2\n" + "\n".join(
        f"d{i + 1},{a},{b}" for i, (a, b) in enumerate(zip(R1, R2))) + "\n")
    assert k.main([str(path)]) == 0
    out = capsys.readouterr().out
    assert "observed agreement: 0.7500" in out
    assert "expected agreement: 0.5000" in out
    assert "kappa: 0.5000" in out
    assert "disagreeing doc_ids (2): d2, d6" in out


def test_cli_sheets_mode_and_unmatched_docs(tmp_path, capsys):
    head = "doc_id,text,q1_personal_report\n"
    s1 = tmp_path / "s1.csv"
    s2 = tmp_path / "s2.csv"
    s1.write_text(head + "d1,t,yes\nd2,t,no\nd3,t,yes\nd4,t,yes\n")
    s2.write_text(head + "d1,t,yes\nd2,t,no\nd3,t,no\nd5,t,yes\n")
    assert k.main(["--sheets", str(s1), str(s2), "--column", "q1_personal_report"]) == 0
    out = capsys.readouterr().out
    assert "docs in only sheet 1: 1; only sheet 2: 1" in out
    assert "disagreeing doc_ids (1): d3" in out


def test_blank_rating_rejected(tmp_path):
    path = tmp_path / "r.csv"
    path.write_text("doc_id,rater1,rater2\nd1,yes,\n")
    with pytest.raises(ValueError):
        k.read_ratings(path)


def test_duplicate_doc_id_rejected(tmp_path):
    path = tmp_path / "r.csv"
    path.write_text("doc_id,rater1,rater2\nd1,yes,no\nd1,yes,no\n")
    with pytest.raises(ValueError):
        k.read_ratings(path)
