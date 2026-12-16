"""Offline tests for evaluate_strata.py (slot C4, task A). Fixtures are invented."""
import csv
import json
import os

import pytest

import evaluate as ev
import evaluate_strata as es

FIX = os.path.join(os.path.dirname(__file__), "fixtures")
ACTIONS = os.path.join(FIX, "actions.csv")
ELIG = os.path.join(FIX, "eligibility.csv")
FAERS_POOLED = os.path.join(FIX, "flags_faers_ml.csv")
FAERS_STRAT = os.path.join(FIX, "faers_strata.csv")
SOCIAL_STRAT = os.path.join(FIX, "social_strata.csv")
SOCIAL_PLAIN = os.path.join(FIX, "flags_social.csv")
FILES = ["results_table.csv", "e4_curve.csv", "e2.json", "quadrants.json"]


def read_rows(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def write_filtered(src, dst, stratum):
    """Independent filter: keep only rows of one stratum (all rows if None)."""
    rows = read_rows(src)
    with open(dst, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=list(rows[0].keys()) if rows else
                           ["arm", "drug", "hlt", "first_flag_quarter", "stratum"])
        w.writeheader()
        w.writerows(r for r in rows if stratum is None or r["stratum"] == stratum)


def run(out, faers=FAERS_POOLED, social=SOCIAL_STRAT, extra=()):
    es.main(["--actions", ACTIONS, "--eligibility", ELIG, "--faers", faers,
             "--social", social, "--out", str(out), *extra])


def slurp(path):
    with open(path, "rb") as fh:
        return fh.read()


# ---- equality with evaluate.py on filtered flags ---------------------------

@pytest.mark.parametrize("faers, strata", [
    (FAERS_POOLED, ["F", "M"]),
    (FAERS_STRAT, ["F", "M", "U"]),
])
def test_each_stratum_equals_evaluate_py_on_filtered_flags(tmp_path, faers, strata):
    out = tmp_path / "strata"
    run(out, faers=faers)
    for st in strata:
        social_f = tmp_path / f"social_{st}.csv"
        write_filtered(SOCIAL_STRAT, social_f, st)
        if faers == FAERS_POOLED:
            faers_f = faers
        else:
            faers_f = tmp_path / f"faers_{st}.csv"
            write_filtered(FAERS_STRAT, faers_f, st)
        ref = tmp_path / f"ref_{st}"
        ev.main(["--actions", ACTIONS, "--eligibility", ELIG, "--faers", str(faers_f),
                 "--social", str(social_f), "--out", str(ref)])
        for name in FILES:  # every field of every file, byte for byte
            assert slurp(out / f"stratum={st}" / name) == slurp(ref / name), (st, name)
    # combined file = results_table rows, field for field
    combined = read_rows(out / "results_by_stratum.csv")
    for st in strata:
        ref_rows = read_rows(out / f"stratum={st}" / "results_table.csv")
        mine = [r for r in combined if r["stratum"] == st]
        assert len(mine) == len(ref_rows) == 4
        for m, r in zip(mine, ref_rows):
            assert {k: v for k, v in m.items()
                    if k not in ("stratum", "n_flagged_pairs_in_stratum")} == r


def test_hand_computed_values_pooled_faers(tmp_path):
    """Hand work. Eligible actions A1..A6 (A7 ineligible), n=6.
    Social F: A1 min(2013Q3,2014Q2)=2013Q3 vs 2015Q2 lead 7; A3 2014Q1 vs 2014Q3
      lead 2; A4 2016Q1 vs 2015Q4 = after, not counted; A6 2014Q3 vs 2015Q1
      lead 2. -> 3 flagged, leads [7,2,2], median 2, pct 0.5.
    Social M: A1 2015Q1 vs 2015Q2 lead 1; A2 2015Q4 vs 2016Q1 lead 1; A6 2014Q1
      vs 2015Q1 lead 4; A7 ineligible; A5 2016Q2 vs 2016Q2 same quarter, not
      counted. -> 3 flagged, leads [1,1,4], median 1.
    Pooled FAERS (all strata): A1,A2,A6 flagged before (A4 same quarter) ->
      3 flagged, median 3.
    """
    out = tmp_path / "o"
    run(out)
    got = {(r["stratum"], r["arm"]): r for r in read_rows(out / "results_by_stratum.csv")}
    assert float(got[("F", "social")]["median_lead_q"]) == 2
    assert got[("F", "social")]["n_flagged_before"] == "3"
    assert got[("F", "social")]["pct_flagged_before"] == "0.5"
    assert float(got[("M", "social")]["median_lead_q"]) == 1
    assert got[("M", "social")]["n_flagged_before"] == "3"
    for st in "FM":
        assert got[(st, "faers")]["n_flagged_before"] == "3"
        assert float(got[(st, "faers")]["median_lead_q"]) == 3
        assert got[(st, "faers")]["n_eligible"] == "6"


# ---- zero social flags ------------------------------------------------------

def test_stratum_with_zero_social_flags_still_has_rows(tmp_path):
    """Stratum U has FAERS rows only. FAERS: A3 2013Q4 vs 2014Q3 lead 3;
    A5 2015Q3 vs 2016Q2 lead 3 -> 2 flagged, median 3. Social: none."""
    out = tmp_path / "o"
    run(out, faers=FAERS_STRAT)
    rows = {r["arm"]: r for r in read_rows(out / "results_by_stratum.csv")
            if r["stratum"] == "U"}
    assert set(rows) == {"faers", "social", "union", "agreement"}
    assert rows["social"]["n_flagged_before"] == "0"
    assert rows["social"]["median_lead_q"] == "NA"
    assert rows["social"]["ci_low"] == "NA"
    assert rows["agreement"]["n_flagged_before"] == "0"
    assert rows["faers"]["n_flagged_before"] == "2"
    assert float(rows["faers"]["median_lead_q"]) == 3
    assert rows["union"]["n_flagged_before"] == "2"
    assert rows["social"]["n_flagged_pairs_in_stratum"] == "2"  # 2 FAERS pairs, 0 social


# ---- names, column handling, determinism ------------------------------------

def test_safe_names_rules_and_collisions():
    vals = ["", "../x", "A_B", "a b", "a/b", "a_b", "é", "age 18-44"]
    m = es.safe_names(vals)
    assert m["age 18-44"] == "age_18-44"
    assert m["../x"] == "___x"
    assert "/" not in "".join(m.values()) and "." not in "".join(m.values())
    assert m["A_B"] == "A_B"        # already safe: keeps its name
    assert m["a_b"] == "a_b_2"      # case-insensitive clash with A_B
    assert m["a b"] == "a_b_3" and m["a/b"] == "a_b_4"
    assert m[""] == "_" and m["é"] == "__2"
    assert len({v.lower() for v in m.values()}) == len(m)


def test_unsafe_stratum_names_end_to_end(tmp_path):
    social = tmp_path / "s.csv"
    with open(social, "w", newline="") as fh:
        fh.write("arm,drug,hlt,first_flag_quarter,stratum\r\n"
                 "social,drugA,h1,2013Q3,a/b\r\n"
                 "social,drugA,h1,2013Q3,a b\r\n"
                 "social,drugA,h1,2013Q3,\"x,y\"\r\n")
    out = tmp_path / "o"
    run(out, social=str(social))
    dirs = sorted(d for d in os.listdir(out) if d.startswith("stratum="))
    assert dirs == ["stratum=a_b", "stratum=a_b_2", "stratum=x_y"]
    assert not os.path.exists(out / "stratum=a")           # no nested path escape
    strata = {r["stratum"] for r in read_rows(out / "results_by_stratum.csv")}
    assert strata == {"a/b", "a b", "x,y"}                 # originals kept in CSV


def test_missing_stratum_column_exits_2(tmp_path, capsys):
    out = tmp_path / "o"
    with pytest.raises(SystemExit) as e:
        run(out, social=SOCIAL_PLAIN)
    assert e.value.code == 2
    assert "evaluate.py" in capsys.readouterr().err
    assert not out.exists()


def test_same_seed_same_output_and_column_order(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    run(a, extra=["--boot", "300", "--seed", "5"])
    run(b, extra=["--boot", "300", "--seed", "5"])
    for root, _, files in os.walk(a):
        for f in files:
            rel = os.path.relpath(os.path.join(root, f), a)
            assert slurp(os.path.join(root, f)) == slurp(b / rel), rel
    header = read_rows(a / "results_by_stratum.csv")[0]
    cols = list(header.keys())
    assert cols[0] == "stratum" and cols[-1] == "n_flagged_pairs_in_stratum"
    assert cols[1:-1] == es.RESULT_COLS


def test_prints_n_eligible_and_thin_warning(tmp_path, capsys):
    run(tmp_path / "o")
    text = capsys.readouterr().out
    assert "n_eligible=6" in text
    assert "CI not informative" in text   # every arm here has < 5 flagged pairs


# ---- regression: evaluate.py itself is unchanged in behaviour ---------------

def test_evaluate_py_matches_advisor_expected_results(tmp_path):
    exp = json.load(open(os.path.join(FIX, "expected_results.json")))
    ev.main(["--actions", ACTIONS, "--eligibility", ELIG, "--faers", FAERS_POOLED,
             "--social", SOCIAL_PLAIN, "--out", str(tmp_path)])
    rows = {r["arm"]: r for r in read_rows(tmp_path / "results_table.csv")}
    e4 = {}
    for r in read_rows(tmp_path / "e4_curve.csv"):
        e4[(r["arm"], int(r["k"]))] = float(r["share"])
    assert exp["n_eligible"] == int(rows["faers"]["n_eligible"])
    for arm, want in exp["arms"].items():
        r = rows[arm]
        assert int(r["n_flagged_before"]) == want["n_flagged_before"]
        assert float(r["pct_flagged_before"]) == pytest.approx(want["E1_share"], abs=1e-4)
        assert float(r["median_lead_q"]) == want["median_lead_quarters"]
        for k, share in want["E4_cumulative_by_k"].items():
            assert e4[(arm, int(k))] == pytest.approx(share, abs=1e-4), (arm, k)
    e2 = json.load(open(tmp_path / "e2.json"))
    assert e2 == exp["E2_lead_faers_minus_social_among_both_before"]
    assert json.load(open(tmp_path / "quadrants.json")) == \
        exp["concordance_quadrants_flagged_before_action"]


# ---- extra tests added after the first mutation round ------------------------

def test_collision_is_case_insensitive_when_upper_case_comes_second():
    # "a_b" is safe and claimed first; "A b" sanitises to "A_b", which clashes
    # with "a_b" on a case-insensitive file system.
    assert es.safe_names(["a_b", "A b"]) == {"a_b": "a_b", "A b": "A_b_2"}


def test_seed_and_boot_are_passed_through_to_evaluate(monkeypatch, tmp_path):
    seen = []
    real = ev.evaluate

    def spy(actions, faers, social, n_boot=2000, seed=11):
        seen.append((n_boot, seed))
        return real(actions, faers, social, n_boot, seed)

    monkeypatch.setattr(es.ev, "evaluate", spy)
    run(tmp_path / "o", extra=["--boot", "50", "--seed", "5"])
    assert seen == [(50, 5), (50, 5)]          # one call per stratum (F, M)


def test_stratum_values_are_stripped(tmp_path):
    social = tmp_path / "s.csv"
    social.write_text("arm,drug,hlt,first_flag_quarter,stratum\n"
                      "social,drugA,h1,2013Q3,F\n"
                      "social,drugC,h3,2014Q1, F \n")
    run(tmp_path / "o", social=str(social))
    assert {r["stratum"] for r in read_rows(tmp_path / "o" / "results_by_stratum.csv")} == {"F"}
