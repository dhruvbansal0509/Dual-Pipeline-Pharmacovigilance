"""Tests for score_spans.py (offline, invented data)."""
import json

import pytest

import score_spans as ss


def _docs():
    gold = {"d1": [(0, 5, "ADR"), (10, 20, "ADR"), (30, 40, "ADR")]}
    pred = {"d1": [(0, 5, "ADR"), (12, 18, "ADR"), (50, 55, "ADR"), (30, 40, "DRUG")]}
    return gold, pred


def test_required_strict_values():
    gold, pred = _docs()
    m = ss.score(gold, pred)["strict"]["micro"]
    assert (m["tp"], m["fp"], m["fn"]) == (1, 3, 2)
    assert m["precision"] == pytest.approx(0.25)
    assert m["recall"] == pytest.approx(1 / 3)


def test_required_relaxed_values():
    gold, pred = _docs()
    m = ss.score(gold, pred)["relaxed"]["micro"]
    assert (m["tp"], m["fp"], m["fn"]) == (2, 2, 1)
    assert m["precision"] == pytest.approx(0.5)
    assert m["recall"] == pytest.approx(2 / 3)


def test_per_label_counts_and_support():
    gold, pred = _docs()
    res = ss.score(gold, pred)
    adr = res["strict"]["labels"]["ADR"]
    drug = res["strict"]["labels"]["DRUG"]
    assert (adr["tp"], adr["fp"], adr["fn"], adr["support"]) == (1, 2, 2, 3)
    assert (drug["tp"], drug["fp"], drug["fn"], drug["support"]) == (0, 1, 0, 0)


def test_labels_filter_adr_only_strict_fp_is_2():
    gold, pred = _docs()
    m = ss.score(gold, pred, ["ADR"])["strict"]["micro"]
    assert (m["tp"], m["fp"], m["fn"]) == (1, 2, 2)


def test_macro_includes_label_with_zero_denominator():
    gold, pred = _docs()
    macro = ss.score(gold, pred)["strict"]["macro"]
    # ADR: P=1/3 R=1/3 ; DRUG: P=0 (tp+fp=1, tp=0) and R=0.0 (tp+fn=0)
    assert macro["precision"] == pytest.approx((1 / 3 + 0.0) / 2)
    assert macro["recall"] == pytest.approx((1 / 3 + 0.0) / 2)


def test_two_predictions_overlap_one_gold_span():
    gold = {"d1": [(10, 20, "ADR")]}
    pred = {"d1": [(10, 15, "ADR"), (15, 20, "ADR")]}
    res = ss.score(gold, pred)
    r = res["relaxed"]["micro"]
    assert (r["tp"], r["fp"], r["fn"]) == (1, 1, 0)
    s = res["strict"]["micro"]
    assert (s["tp"], s["fp"], s["fn"]) == (0, 2, 1)


def test_one_prediction_overlaps_two_gold_spans_matches_only_one():
    gold = {"d1": [(0, 10, "ADR"), (10, 20, "ADR")]}
    pred = {"d1": [(5, 15, "ADR")]}
    r = ss.score(gold, pred)["relaxed"]["micro"]
    assert (r["tp"], r["fp"], r["fn"]) == (1, 0, 1)


def test_touching_spans_do_not_overlap():
    gold = {"d1": [(0, 5, "ADR")]}
    pred = {"d1": [(5, 9, "ADR")]}
    r = ss.score(gold, pred)["relaxed"]["micro"]
    assert (r["tp"], r["fp"], r["fn"]) == (0, 1, 1)


def test_doc_missing_from_pred_counts_as_no_predictions():
    gold = {"d1": [(0, 5, "ADR")], "d2": [(1, 4, "ADR")]}
    pred = {"d1": [(0, 5, "ADR")]}
    m = ss.score(gold, pred)["strict"]["micro"]
    assert (m["tp"], m["fp"], m["fn"]) == (1, 0, 1)


def test_invalid_span_rejected(tmp_path):
    p = tmp_path / "bad.jsonl"
    p.write_text(json.dumps({"doc_id": "d1", "spans": [{"start": 5, "end": 5, "label": "ADR"}]}) + "\n")
    with pytest.raises(ValueError):
        ss.load_spans(p)


def test_cli_end_to_end(tmp_path, capsys):
    gold, pred = _docs()
    for name, data in (("gold.jsonl", gold), ("pred.jsonl", pred)):
        with open(tmp_path / name, "w") as fh:
            for doc, spans in data.items():
                fh.write(json.dumps({"doc_id": doc, "spans": [
                    {"start": s, "end": e, "label": l} for s, e, l in spans]}) + "\n")
    rc = ss.main([str(tmp_path / "gold.jsonl"), str(tmp_path / "pred.jsonl")])
    out = capsys.readouterr().out
    assert rc == 0
    assert "== STRICT ==" in out and "== RELAXED ==" in out
    assert "support" in out and "TP" in out and "micro" in out and "macro" in out
    rc = ss.main([str(tmp_path / "gold.jsonl"), str(tmp_path / "pred.jsonl"), "--labels", "ADR"])
    assert rc == 0
    assert "DRUG" not in capsys.readouterr().out
