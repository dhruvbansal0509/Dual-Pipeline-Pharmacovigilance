"""Offline tests for placebo_compare.py (slot C4, task B). Fixtures are invented.

HAND WORKING for fixtures/placebo (quarter = year*4 + q - 1; lead = action
quarter - flag quarter, counted only if flag quarter < action quarter).

Pairs (conf id / placebo id), action quarter, and flag quarters (f = FAERS, s = social):
 P1 C1/PLC-1 aq 2015Q2  conf f 2014Q4 s 2014Q2 | plac f - s 2015Q1
 P2 C2/PLC-2 aq 2016Q1  conf f 2015Q2 s -      | plac f - s 2015Q4
 P3 C3/PLC-3 aq 2015Q4  conf f 2015Q4 s 2015Q1 | plac -  -     (conf f is a SAME-QUARTER TRAP)
 P4 C4/PLC-4 aq 2014Q3  never flagged on either side
 P5 C5/PLC-5 aq 2016Q3  conf f 2015Q3 s 2016Q1 | plac f 2016Q1 s 2016Q2
 P6 C6/PLC-6 aq 2016Q4  conf f 2016Q1 s 2016Q2 | plac f 2017Q1 (AFTER action) s -
 P7 C7 ineligible       (conf f 2013Q1 s 2013Q2, plac none)  -> dropped; if wrongly
                         kept it would add 1 to b in every arm
 P8 PLC-8 ineligible    (conf none, plac f 2014Q1 s 2014Q2)  -> dropped; if wrongly
                         kept it would add 1 to c in every arm
Used pairs: P1..P6 (n=6), n_dropped=2 (1 confirmed-only, 1 placebo-only).

Per arm, flagged-before (1/0) for P1..P6 and leads:
 faers    conf [1,1,0,0,1,1] leads P1 2, P2 3, P5 4, P6 3 -> [2,3,3,4] median 3
          plac [0,0,0,0,1,0] lead P5 2 -> median 2
          b = P1,P2,P6 = 3; c = 0; p = 2*P(X<=0), n=3 = 2/8 = 0.25
          pct .6667 / .1667, diff 4/6-1/6 = 0.5
 social   conf [1,0,1,0,1,1] leads 4,3,2,2 -> [2,2,3,4] median 2.5
          plac [1,1,0,0,1,0] leads 1,1,1 -> median 1
          b = P3,P6 = 2; c = P2 = 1; p = 2*P(X<=1), n=3 = 2*4/8 -> min(1,1) = 1.0
          pct .6667 / .5, diff 1/6 = 0.1667
 union    (min flag) conf [1,1,1,0,1,1] leads P1 4, P2 3, P3 3 (2015Q1), P5 4, P6 3
          -> [3,3,3,4,4] median 3
          plac [1,1,0,0,1,0] P1 2015Q1 lead 1, P2 2015Q4 lead 1, P5 2016Q1 lead 2
          -> [1,1,2] median 1
          b = P3,P6 = 2; c = 0; p = 2*(1/4) = 0.5
          pct .8333 / .5, diff 2/6 = 0.3333
 agreement (max flag, needs both) conf [1,0,0,0,1,1]: P1 max(2014Q4,2014Q2)=2014Q4
          lead 2; P2 only f -> none; P3 max = 2015Q4 = action quarter -> NOT before;
          P5 max = 2016Q1 lead 2; P6 max = 2016Q2 lead 2 -> [2,2,2] median 2
          plac [0,0,0,0,1,0]: P1 only s, P2 only s, P6 only f -> none; P5 max =
          2016Q2 lead 1 -> median 1
          b = P1,P6 = 2; c = 0; p = 0.5
          pct .5 / .1667, diff 2/6 = 0.3333
Bootstrap CIs cannot be done by hand; they are checked against an independent
re-implementation plus sanity bounds, and degenerate cases that are exact by hand.
"""
import csv
import json
import os
import random

import pytest

import placebo_compare as pc

FIX = os.path.join(os.path.dirname(__file__), "fixtures", "placebo")
ARGS = {k: os.path.join(FIX, v) for k, v in {
    "actions": "actions.csv", "placebo": "placebo_pairs.csv",
    "eligibility": "eligibility.csv", "faers": "flags_faers.csv",
    "social": "flags_social.csv"}.items()}

EXPECTED = {  # arm: (conf_fb, plac_fb, b, c, p, pct_conf, pct_plac, diff, med_conf, med_plac)
    "faers":     (4, 1, 3, 0, 0.25, 0.6667, 0.1667, 0.5, 3, 2),
    "social":    (4, 3, 2, 1, 1.0, 0.6667, 0.5, 0.1667, 2.5, 1),
    "union":     (5, 3, 2, 0, 0.5, 0.8333, 0.5, 0.3333, 3, 1),
    "agreement": (3, 1, 2, 0, 0.5, 0.5, 0.1667, 0.3333, 2, 1),
}
DIFF_VECTORS = {  # per-pair conf minus placebo flag, P1..P6 (from the working above)
    "faers": [1, 1, 0, 0, 0, 1], "social": [0, -1, 1, 0, 0, 1],
    "union": [0, 0, 1, 0, 0, 1], "agreement": [1, 0, 0, 0, 0, 1]}


def run(out, **over):
    return pc.main(["--out", str(out)] + [x for k, v in {**ARGS, **over}.items()
                                          for x in (f"--{k}", str(v))])


def table(out):
    with open(os.path.join(out, "placebo_table.csv"), newline="") as fh:
        return {r["arm"]: r for r in csv.DictReader(fh)}


def slurp(path):
    with open(path, "rb") as fh:
        return fh.read()


# ---- McNemar ----------------------------------------------------------------

@pytest.mark.parametrize("b, c, want", [
    (7, 1, 0.0703125), (0, 0, 1.0), (5, 5, 1.0), (6, 0, 0.03125),   # advisor values
    (1, 7, 0.0703125), (3, 0, 0.25), (2, 0, 0.5), (1, 2, 1.0)])      # symmetry + hand
def test_mcnemar_reference_values(b, c, want):
    assert pc.mcnemar_exact_p(b, c) == pytest.approx(want, abs=1e-12)


# ---- hand-computed table ----------------------------------------------------

def test_table_matches_hand_computation(tmp_path):
    run(tmp_path)
    t = table(tmp_path)
    assert list(t) == ["faers", "social", "union", "agreement"]
    for arm, (cf, pf, b, c, p, pc_, pp, d, mc, mp) in EXPECTED.items():
        r = t[arm]
        assert (r["n_pairs_used"], r["n_dropped"]) == ("6", "2")
        assert (int(r["conf_flagged_before"]), int(r["plac_flagged_before"])) == (cf, pf)
        assert (int(r["b"]), int(r["c"])) == (b, c)
        assert float(r["mcnemar_p"]) == pytest.approx(p, abs=1e-12)
        assert float(r["pct_conf"]) == pytest.approx(pc_, abs=1e-4)
        assert float(r["pct_plac"]) == pytest.approx(pp, abs=1e-4)
        assert float(r["diff"]) == pytest.approx(d, abs=1e-4)
        assert float(r["median_lead_conf"]) == mc
        assert float(r["median_lead_plac"]) == mp


def test_table_header_exact(tmp_path):
    run(tmp_path)
    with open(tmp_path / "placebo_table.csv") as fh:
        assert fh.readline().strip() == ",".join(pc.TABLE_COLS)
    assert pc.TABLE_COLS == ["arm", "n_pairs_used", "n_dropped", "conf_flagged_before",
                             "plac_flagged_before", "b", "c", "mcnemar_p", "pct_conf",
                             "pct_plac", "diff", "diff_ci_low", "diff_ci_high",
                             "median_lead_conf", "median_lead_plac"]


def test_dropped_counts_json_and_printed_counts_only(tmp_path, capsys):
    run(tmp_path)
    j = json.load(open(tmp_path / "placebo_dropped_counts.json"))
    assert j["n_pairs_total"] == 8 and j["n_pairs_used"] == 6 and j["n_dropped"] == 2
    assert j["dropped_by_reason"] == {"missing_eligibility_row": 0, "both_ineligible": 0,
                                      "confirmed_ineligible_only": 1,
                                      "placebo_ineligible_only": 1}
    assert j["confirmed_without_placebo"] == 0
    out = capsys.readouterr().out
    assert "used=6" in out and "dropped=2" in out
    assert "C7" not in out and "PLC-8" not in out        # counts only, no ids


# ---- dropping rules ---------------------------------------------------------

def test_pair_dropped_when_either_side_ineligible_or_missing():
    conf = ("d", "h", 100)
    pairs = [("C1", conf, "PLC-1", conf),   # both eligible -> used
             ("C2", conf, "PLC-2", conf),   # conf ineligible
             ("C3", conf, "PLC-3", conf),   # placebo ineligible
             ("C4", conf, "PLC-4", conf),   # both ineligible
             ("C5", conf, "PLC-5", conf)]   # PLC-5 has no eligibility row
    elig = {"C1": True, "PLC-1": True, "C2": False, "PLC-2": True,
            "C3": True, "PLC-3": False, "C4": False, "PLC-4": False, "C5": True}
    used, dropped = pc.split_pairs(pairs, elig)
    assert len(used) == 1
    assert dropped == {"missing_eligibility_row": 1, "both_ineligible": 1,
                       "confirmed_ineligible_only": 1, "placebo_ineligible_only": 1}


def test_ineligible_pairs_do_not_leak_into_numbers(tmp_path):
    """Flipping PLC-8 / C7 to eligible must change the table (they are traps)."""
    elig = tmp_path / "e.csv"
    text = open(ARGS["eligibility"]).read().replace("C7,0,after_coverage", "C7,1,") \
        .replace("PLC-8,0,after_coverage", "PLC-8,1,")
    elig.write_text(text)
    run(tmp_path / "o", eligibility=elig)
    t = table(tmp_path / "o")
    assert t["faers"]["n_pairs_used"] == "8"
    assert (t["faers"]["b"], t["faers"]["c"]) == ("4", "1")   # +1 b (P7), +1 c (P8)


# ---- errors -----------------------------------------------------------------

def _placebo_with(tmp_path, old, new):
    p = tmp_path / "p.csv"
    p.write_text(open(ARGS["placebo"]).read().replace(old, new))
    return p


def test_matched_to_not_in_actions_is_error(tmp_path, capsys):
    bad = _placebo_with(tmp_path, "PLC-3,pdrug3,phlt3,2015-10-01,C3",
                        "PLC-3,pdrug3,phlt3,2015-10-01,C99")
    with pytest.raises(pc.PlaceboError, match="C99"):
        pc.run(out=tmp_path / "o", **{**ARGS, "placebo": bad})
    with pytest.raises(SystemExit) as e:
        run(tmp_path / "o2", placebo=bad)
    assert e.value.code == 2 and "C99" in capsys.readouterr().err
    assert not (tmp_path / "o2").exists()


@pytest.mark.parametrize("old, new, msg", [
    ("PLC-4,", "XYZ-4,", "PLC-"),
    ("PLC-2,pdrug2", "PLC-1,pdrug2", "duplicate"),
    ("2014-07-01,C4", "2014-07-01,C1", "more than one"),
    ("volume,matched_volume", "volume", "columns"),            # header short, rows long
    ("volume,matched_volume", "volume,matched_volume,extra", "columns"),
])
def test_other_placebo_input_errors(tmp_path, old, new, msg):
    bad = _placebo_with(tmp_path, old, new)
    with pytest.raises(pc.PlaceboError, match=msg):
        pc.run(out=tmp_path / "o", **{**ARGS, "placebo": bad})


def test_stratum_column_in_flags_is_rejected(tmp_path):
    f = tmp_path / "f.csv"
    f.write_text("arm,drug,hlt,first_flag_quarter,stratum\nsocial,a,b,2014Q1,F\n")
    with pytest.raises(pc.PlaceboError, match="stratum"):
        pc.run(out=tmp_path / "o", **{**ARGS, "social": f})


# ---- bootstrap --------------------------------------------------------------

def _independent_ci(d, n_boot, seed):
    """Re-implementation using random() directly (not rng.choices)."""
    rng = random.Random(seed)
    n = len(d)
    means = sorted(sum(d[int(rng.random() * n)] for _ in range(n)) / n
                   for _ in range(n_boot))
    return means[int(0.025 * (n_boot - 1))], means[int(round(0.975 * (n_boot - 1)))]


# (60, 3) and (100, 2) are chosen so that int() and round() of the upper
# percentile index give different answers for some arm (kills an index-rounding break)
@pytest.mark.parametrize("seed, boot", [(11, 2000), (3, 500), (3, 60), (2, 100)])
def test_ci_matches_independent_reimplementation(tmp_path, seed, boot):
    pc.main(["--out", str(tmp_path), "--boot", str(boot), "--seed", str(seed)] +
            [x for k, v in ARGS.items() for x in (f"--{k}", v)])
    t = table(tmp_path)
    for arm, d in DIFF_VECTORS.items():
        lo, hi = _independent_ci(d, boot, seed)
        assert float(t[arm]["diff_ci_low"]) == pytest.approx(lo, abs=1e-4)
        assert float(t[arm]["diff_ci_high"]) == pytest.approx(hi, abs=1e-4)
        assert -1 <= float(t[arm]["diff_ci_low"]) <= float(t[arm]["diff_ci_high"]) <= 1


def test_ci_degenerate_cases_exact_by_hand():
    assert pc.paired_ci([1, 1, 1, 1], 200, 1) == (1.0, 1.0)     # every pair +1
    assert pc.paired_ci([0, 0, 0], 200, 1) == (0.0, 0.0)
    assert pc.paired_ci([1], 200, 1) == (None, None)            # < 2 pairs
    assert pc.paired_ci([], 200, 1) == (None, None)


def test_zero_used_pairs_gives_na_rows():
    rows = pc.compare([], {}, {}, n_dropped=3)
    assert len(rows) == 4
    for r in rows:
        assert r["n_pairs_used"] == 0 and r["n_dropped"] == 3
        assert r["pct_conf"] == "NA" and r["diff"] == "NA"
        assert r["diff_ci_low"] == "NA" and r["median_lead_conf"] == "NA"
        assert r["mcnemar_p"] == 1.0


def test_same_seed_same_output_different_seed_can_differ(tmp_path):
    a, b, c = tmp_path / "a", tmp_path / "b", tmp_path / "c"
    run(a)
    run(b)
    for name in ("placebo_table.csv", "placebo_dropped_counts.json"):
        assert slurp(a / name) == slurp(b / name)
    pc.main(["--out", str(c), "--seed", "99"] +
            [x for k, v in ARGS.items() for x in (f"--{k}", v)])
    ta, tc = table(a), table(c)
    # everything except the bootstrap CI columns is seed-independent
    for arm in ta:
        for col in pc.TABLE_COLS:
            if not col.startswith("diff_ci"):
                assert ta[arm][col] == tc[arm][col]
