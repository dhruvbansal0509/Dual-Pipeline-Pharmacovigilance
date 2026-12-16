"""Tests for kappa_events.py (offline, invented data)."""
import csv
import math

import pytest

import kappa_events as ke

HEADER = ["doc_id", "text", "q1_personal_report", "q2_adverse_event_blamed",
          "q3_events_in_patient_words", "q4_relation"]


def write_sheet(path, rows):
    """rows: list of (doc_id, q3, q4)."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        for doc, q3, q4 in rows:
            w.writerow([doc, "invented text", "yes", "yes", q3, q4])


def build_sheets(tmp_path):
    """8 matched events (labels follow the kappa.py 0.5 example), one extra
    event per rater, and one matched event where rater 1 wrote unclear."""
    lab1 = ["blamed", "blamed", "negated", "negated", "blamed", "negated", "blamed", "negated"]
    lab2 = ["blamed", "negated", "negated", "negated", "blamed", "blamed", "blamed", "negated"]
    r1, r2 = [], []
    for i in range(8):
        q3a = f"event{i + 1}"
        q4a = f"event{i + 1}={lab1[i]}"
        q3b = f"Event{i + 1}"            # case differs on purpose
        q4b = f"Event{i + 1} = {lab2[i]}"
        if i == 0:                        # rater 1 lists an extra event
            q3a += " | rash"
            q4a += " | rash=co-mentioned"
        if i == 1:                        # rater 2 lists an extra event
            q3b += " |  fatigue"
            q4b += " | fatigue=blamed"
        r1.append((f"d{i + 1}", q3a, q4a))
        r2.append((f"d{i + 1}", q3b, q4b))
    r1.append(("d9", "tremor", "tremor=unclear"))
    r2.append(("d9", "TREMOR", "tremor=blamed"))
    p1, p2 = tmp_path / "s1.csv", tmp_path / "s2.csv"
    write_sheet(p1, r1)
    write_sheet(p2, r2)
    return p1, p2


def test_match_rate_and_unmatched_counts(tmp_path):
    p1, p2 = build_sheets(tmp_path)
    res = ke.compare(ke.read_sheet(p1), ke.read_sheet(p2))
    # matched: 8 + tremor = 9 ; union: 9 + rash + fatigue = 11
    assert res["matched"] == 9 and res["union"] == 11
    assert res["match_rate"] == pytest.approx(9 / 11)
    assert (res["unmatched_1"], res["unmatched_2"]) == (1, 1)
    assert (res["events_1"], res["events_2"]) == (10, 10)


def test_q4_kappa_only_on_matched_events_with_unclear_both_ways(tmp_path):
    p1, p2 = build_sheets(tmp_path)
    res = ke.compare(ke.read_sheet(p1), ke.read_sheet(p2))
    # unmatched events (rash, fatigue) never enter the kappa
    assert res["q4_events"] == 9
    assert res["kappa_all"]["n"] == 9
    assert res["kappa_all"]["kappa"] == pytest.approx(0.4)
    assert res["q4_excluded_unclear"] == 1
    assert res["kappa_excluding_unclear"]["n"] == 8
    assert res["kappa_excluding_unclear"]["observed"] == pytest.approx(0.75)
    assert res["kappa_excluding_unclear"]["expected"] == pytest.approx(0.5)
    assert res["kappa_excluding_unclear"]["kappa"] == pytest.approx(0.5)
    assert res["disagreeing_doc_ids"] == ["d2", "d6", "d9"]


def test_single_matched_event_with_agreement_gives_nan_kappa(tmp_path):
    p1, p2 = tmp_path / "a.csv", tmp_path / "b.csv"
    write_sheet(p1, [("d1", "nausea | headache", "nausea=blamed | headache=co-mentioned")])
    write_sheet(p2, [("d1", "Nausea|dizziness", "nausea=blamed|dizziness=blamed")])
    res = ke.compare(ke.read_sheet(p1), ke.read_sheet(p2))
    assert res["match_rate"] == pytest.approx(1 / 3)
    assert (res["unmatched_1"], res["unmatched_2"]) == (1, 1)
    assert math.isnan(res["kappa_all"]["kappa"])
    assert "undefined" in res["kappa_all"]["reason"]


def test_format_problems_are_counted_by_doc_id(tmp_path):
    p1, p2 = tmp_path / "a.csv", tmp_path / "b.csv"
    write_sheet(p1, [
        ("d1", "nausea", "nausea blamed"),                 # no '='
        ("d2", "nausea", "nausea=maybe"),                  # label not allowed
        ("d3", "nausea", "vomiting=blamed"),               # not in own Q3
        ("d4", "nausea", "nausea=blamed"),                 # fine
    ])
    write_sheet(p2, [("d1", "nausea", ""), ("d2", "nausea", ""),
                     ("d3", "nausea", ""), ("d4", "nausea", "nausea=blamed")])
    res = ke.compare(ke.read_sheet(p1), ke.read_sheet(p2))
    assert res["problems"] == {
        "q4_entry_without_equals": ["d1"],
        "q4_label_not_allowed": ["d2"],
        "q4_event_not_in_own_q3": ["d3"],
    }
    assert res["q4_events"] == 1                     # only d4 labelled by both
    assert res["matched_without_both_labels"] == 3   # d1-d3 matched but rater 2 left Q4 empty


def test_docs_only_in_one_sheet_are_counted_not_compared(tmp_path):
    p1, p2 = tmp_path / "a.csv", tmp_path / "b.csv"
    write_sheet(p1, [("d1", "rash", "rash=blamed"), ("d2", "rash", "rash=blamed")])
    write_sheet(p2, [("d1", "rash", "rash=blamed"), ("d3", "rash", "rash=blamed")])
    res = ke.compare(ke.read_sheet(p1), ke.read_sheet(p2))
    assert (res["docs_compared"], res["only_in_1"], res["only_in_2"]) == (1, 1, 1)


def test_empty_events_give_nan_match_rate(tmp_path):
    p1, p2 = tmp_path / "a.csv", tmp_path / "b.csv"
    write_sheet(p1, [("d1", "", "")])
    write_sheet(p2, [("d1", "", "")])
    res = ke.compare(ke.read_sheet(p1), ke.read_sheet(p2))
    assert math.isnan(res["match_rate"])


def test_cli_prints_rate_counts_and_two_kappas(tmp_path, capsys):
    p1, p2 = build_sheets(tmp_path)
    assert ke.main([str(p1), str(p2)]) == 0
    out = capsys.readouterr().out
    assert "event-match rate (matched / union): 0.8182" in out
    assert "unmatched events: rater 1 only 1, rater 2 only 1" in out
    assert "(1) 'unclear' as its own category" in out
    assert "excluded: 1" in out
    assert "kappa: 0.4000" in out and "kappa: 0.5000" in out
    assert "invented text" not in out          # never echoes sheet text


# ---------------------------------------------------------------- guidelines v2: the `none` marker
def test_none_marker_means_no_events_and_no_problems():
    assert ke.parse_cells("none", "none") == ([], {}, [])
    assert ke.parse_cells(" None ", " NONE ") == ([], {}, [])


def test_none_is_only_a_marker_when_it_is_the_whole_cell():
    ev, labels, problems = ke.parse_cells("none | headaches", "none=blamed | headaches=blamed")
    assert ev == ["none", "headaches"] and labels == {"none": "blamed", "headaches": "blamed"} and problems == []


def test_none_in_q3_with_events_in_q4_is_a_problem_not_a_silent_pass():
    ev, labels, problems = ke.parse_cells("none", "headaches=blamed")
    assert ev == [] and labels == {} and problems == ["q4_event_not_in_own_q3"]
