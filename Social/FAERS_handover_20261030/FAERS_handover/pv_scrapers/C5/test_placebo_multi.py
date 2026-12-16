"""Tests for placebo_multi.py on INVENTED universes (no real data).

Expected values are derived by hand from the matching rule and from an
independent oracle built only on random.Random(seed).random() -- the same
stream placebo.py documents -- NOT from placebo.py's own outputs.

Oracle for the processing order (placebo.py rule 1): confirmed ids sorted, then
Fisher-Yates driven by rng.random(): for i = n-1 .. 1: j = int(r*(i+1));
swap(i, j). For TWO items [x, y] one draw r gives j = int(2r): j == 0 swaps them
(so y is processed first iff r < 0.5).
"""
import itertools
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest

import placebo
import placebo_multi as pm
from c5_common import read_csv

HERE = Path(__file__).parent
SEEDS = list(range(1, 51))


# ---------------------------------------------------------------- helpers
def conf(aid, drug, hlt, vol):
    return {"action_id": aid, "drug": drug, "hlt": hlt, "action_date": "2024-01-01",
            "volume": str(vol)}


def uni(drug, hlt, vol):
    return {"drug": drug, "hlt": hlt, "volume": str(vol)}


def fy_order(ids_sorted, seed):
    """Independent Fisher-Yates oracle."""
    rng = random.Random(seed)
    out = list(ids_sorted)
    for i in range(len(out) - 1, 0, -1):
        j = int(rng.random() * (i + 1))
        out[i], out[j] = out[j], out[i]
    return out


def stab(result):
    return {r["action_id"]: r for r in result.stability_rows}


def used_sets(result):
    return [frozenset((r["drug"], r["hlt"]) for r in res.placebo) for res in result.per_seed]


def write_fixture(tmp, confirmed, universe, exclude=()):
    def dump(name, header, rows):
        p = tmp / name
        p.write_text("\n".join([",".join(header)] + [",".join(r) for r in rows]) + "\n",
                     encoding="utf-8")
        return str(p)
    c = dump("confirmed.csv", ["action_id", "drug", "hlt", "action_date", "volume"],
             [[r["action_id"], r["drug"], r["hlt"], r["action_date"], r["volume"]]
              for r in confirmed])
    u = dump("universe.csv", ["drug", "hlt", "volume"],
             [[r["drug"], r["hlt"], r["volume"]] for r in universe])
    x = dump("exclude.csv", ["drug", "hlt"], [list(e) for e in exclude])
    return c, u, x


# --------------------------------------------------------------- universes
# U1: each confirmed pair has exactly ONE admissible candidate.
#   P-1 is drugA, P-2 is drugB. Candidate (drugB, hltQ) is inadmissible for P-2
#   (same drug), so only P-1 can take it; (drugA, hltR) only P-2. Whatever
#   order is processed, P-1 -> (drugB, hltQ) and P-2 -> (drugA, hltR).
U1_CONF = [conf("P-1", "drugA", "hltX", 1000), conf("P-2", "drugB", "hltY", 1000)]
U1_UNI = [uni("drugB", "hltQ", 1000), uni("drugA", "hltR", 1000)]

# U2: contested. 4 confirmed, all volume 1000 and all different drugs; 4
#   candidates with different drugs at log10 distances 0.1, 0.2, 0.3, 0.4 from
#   the target (no ties, so no tie-break draw). Every candidate is admissible
#   for every confirmed pair, so the id processed at rank r takes candidate r.
U2_CONF = [conf(f"Q-{i}", f"drug{i}", "hltX", 1000) for i in range(1, 5)]
U2_CANDS = [("candE1", 10 ** 3.1), ("candE2", 10 ** 3.2), ("candE3", 10 ** 3.3),
            ("candE4", 10 ** 3.4)]
U2_UNI = [uni(d, "hltZ", repr(v)) for d, v in U2_CANDS]

# U3: order-dependent SET. R-1 target 1000, R-2 target 1500; candidates
#   c1 = 1200, c2 = 2000, c3 = 700 (distinct drugs, hand log10 gaps below).
#   R-1: c1 .079, c2 .301, c3 .155      R-2: c1 .097, c2 .125, c3 .331
#   R-1 first: R-1 -> c1; R-2 -> c2 (.125 < .331)  => set {c1, c2}
#   R-2 first: R-2 -> c1; R-1 -> c3 (.155 < .301)  => set {c1, c3}
#   Jaccard({c1,c2},{c1,c3}) = 1/3. No ties anywhere.
U3_CONF = [conf("R-1", "drugA", "hltX", 1000), conf("R-2", "drugB", "hltY", 1500)]
U3_UNI = [uni("drugC", "hlt1", 1200), uni("drugD", "hlt2", 2000), uni("drugE", "hlt3", 700)]
C1, C2, C3 = ("drugC", "hlt1"), ("drugD", "hlt2"), ("drugE", "hlt3")

# U4: one confirmed pair (1000) and two candidates exactly 1.0 in log10 away on
#   either side (100 and 10000): a genuine tie, broken by the first rng draw.
U4_CONF = [conf("T-1", "drugA", "hltX", 1000)]
U4_UNI = [uni("drugB", "hltLow", 100), uni("drugC", "hltHigh", 10000)]

# U5: two confirmed pairs of the SAME drug but one candidate -> one is always
#   unmatched; the permutation decides which.
U5_CONF = [conf("S-1", "drugA", "hltX", 1000), conf("S-2", "drugA", "hltY", 1000)]
U5_UNI = [uni("drugB", "hltQ", 1000)]


# ------------------------------------------------------------ 1. forced
@pytest.mark.parametrize("order", ["shuffle", "id"])
def test_single_admissible_candidate_is_fully_stable(order):
    res = pm.run_multi(U1_CONF, U1_UNI, [], SEEDS, order=order)
    s = stab(res)
    assert (s["P-1"]["modal_placebo_drug"], s["P-1"]["modal_placebo_hlt"]) == ("drugB", "hltQ")
    assert (s["P-2"]["modal_placebo_drug"], s["P-2"]["modal_placebo_hlt"]) == ("drugA", "hltR")
    for r in res.stability_rows:
        assert float(r["modal_share"]) == 1.0
        assert r["n_distinct_placebos"] == 1
        assert r["n_unmatched_seeds"] == 0
        assert r["n_seeds"] == 50
    assert res.overlap["mean_jaccard"] == 1.0
    assert res.overlap["min_jaccard"] == 1.0
    assert res.overlap["share_ids_never_changed"] == 1.0
    assert res.overlap["n_seed_pairs"] == 50 * 49 // 2


# --------------------------------------- 2. same SET, different assignment
def test_contested_set_constant_but_assignment_changes():
    # Why: all 4 candidates are consumed whatever the order, so each seed uses
    # the SAME set of 4 pairs (Jaccard 1.0); only WHICH confirmed id gets which
    # candidate depends on the processing rank, so per-id stability is < 1.
    res = pm.run_multi(U2_CONF, U2_UNI, [], SEEDS, order="shuffle")
    ids = ["Q-1", "Q-2", "Q-3", "Q-4"]
    cand_names = [d for d, _ in U2_CANDS]       # nearest first
    assert res.overlap["mean_jaccard"] == 1.0
    assert res.overlap["min_jaccard"] == 1.0
    ranks = {i: [] for i in ids}                # hand oracle: rank -> candidate
    for seed, r in zip(SEEDS, res.per_seed):
        order = fy_order(ids, seed)
        got = {row["matched_to"]: row["drug"] for row in r.placebo}
        for rank, i in enumerate(order):
            assert got[i] == cand_names[rank]   # rank-r id takes r-th nearest
            ranks[i].append(rank)
    s = stab(res)
    for i in ids:
        assert s[i]["n_distinct_placebos"] == len(set(ranks[i]))
        top = max(ranks[i].count(k) for k in set(ranks[i]))
        assert float(s[i]["modal_share"]) == pytest.approx(top / 50)
    assert any(s[i]["n_distinct_placebos"] > 1 for i in ids)
    assert any(float(s[i]["modal_share"]) < 1.0 for i in ids)
    assert res.overlap["share_ids_never_changed"] < 1.0


# ------------------------------------------------ 3. spare candidate: SET moves
def test_spare_candidate_makes_the_set_depend_on_seed():
    res = pm.run_multi(U3_CONF, U3_UNI, [], SEEDS, order="shuffle")
    # R-2 is processed first iff the single draw r < 0.5 (two-item oracle)
    r2_first = [random.Random(s).random() < 0.5 for s in SEEDS]
    a, b = sum(r2_first), 50 - sum(r2_first)
    assert a > 0 and b > 0                       # both orders occur in seeds 1-50
    for first, got in zip(r2_first, used_sets(res)):
        assert got == (frozenset({C1, C3}) if first else frozenset({C1, C2}))
    expected_mean = ((a * (a - 1) // 2) + (b * (b - 1) // 2) + a * b / 3) / (50 * 49 // 2)
    assert res.overlap["mean_jaccard"] == pytest.approx(expected_mean)
    assert res.overlap["mean_jaccard"] < 1.0
    assert res.overlap["min_jaccard"] == pytest.approx(1 / 3)
    s = stab(res)
    # R-1 gets c1 when processed first (b seeds) else c3; R-2 gets c1 (a seeds) else c2
    assert s["R-1"]["n_distinct_placebos"] == 2 and s["R-2"]["n_distinct_placebos"] == 2
    assert float(s["R-1"]["modal_share"]) == pytest.approx(max(a, b) / 50)
    assert res.overlap["share_ids_never_changed"] == 0.0


# ------------------------------------------------------- 4. order id
def test_order_id_gives_identical_sets_and_assignments():
    res = pm.run_multi(U3_CONF, U3_UNI, [], SEEDS, order="id")
    # id order: R-1 first always -> set {c1, c2}, no ties, no draws matter
    assert all(s == frozenset({C1, C2}) for s in used_sets(res))
    assert res.overlap["mean_jaccard"] == 1.0 and res.overlap["min_jaccard"] == 1.0
    assert res.overlap["share_ids_never_changed"] == 1.0
    assert all(float(r["modal_share"]) == 1.0 for r in res.stability_rows)


def test_order_id_still_varies_through_tie_break_draws_only():
    # In id order no permutation is drawn, so the first draw decides the tie:
    # tied (sorted by volume) = [100, 10000]; pick index int(r * 2).
    res = pm.run_multi(U4_CONF, U4_UNI, [], SEEDS, order="id")
    for seed, got in zip(SEEDS, used_sets(res)):
        low = int(random.Random(seed).random() * 2) == 0
        assert got == frozenset({("drugB", "hltLow") if low else ("drugC", "hltHigh")})
    n_low = sum(int(random.Random(s).random() * 2) == 0 for s in SEEDS)
    assert 0 < n_low < 50
    n_pairs = 50 * 49 // 2
    same = n_low * (n_low - 1) // 2 + (50 - n_low) * (49 - n_low) // 2
    assert res.overlap["mean_jaccard"] == pytest.approx(same / n_pairs)
    assert res.overlap["min_jaccard"] == 0.0


# -------------------------------------------------------- unmatched handling
def test_unmatched_seeds_are_counted():
    res = pm.run_multi(U5_CONF, U5_UNI, [], SEEDS, order="shuffle")
    s2_first = [random.Random(s).random() < 0.5 for s in SEEDS]   # [S-1,S-2] swapped
    n_s2 = sum(s2_first)
    s = stab(res)
    assert s["S-1"]["n_unmatched_seeds"] == n_s2          # S-1 loses when S-2 is first
    assert s["S-2"]["n_unmatched_seeds"] == 50 - n_s2
    assert s["S-1"]["n_unmatched_seeds"] + s["S-2"]["n_unmatched_seeds"] == 50
    assert float(s["S-1"]["modal_share"]) == pytest.approx((50 - n_s2) / 50)
    assert all(r["n_matched"] == 1 and r["n_unmatched"] == 1 for r in res.summary_rows)


def test_id_never_matched_has_blank_modal_and_share_zero():
    res = pm.run_multi(U5_CONF, [], [], [1, 2, 3])        # empty universe
    for r in res.stability_rows:
        assert r["modal_placebo_drug"] == "" and float(r["modal_share"]) == 0.0
        assert r["n_unmatched_seeds"] == 3 and r["n_distinct_placebos"] == 0
    assert res.overlap["mean_jaccard"] == 1.0             # empty set vs empty set
    assert all(r["mean_abs_dlog"] == "" for r in res.summary_rows)


def test_summary_gaps_match_hand_values():
    # U3, R-1 first (seed with r >= .5): gaps log10(1200/1000), log10(2000/1500)
    seed = next(s for s in SEEDS if random.Random(s).random() >= 0.5)
    res = pm.run_multi(U3_CONF, U3_UNI, [], [seed])
    g1, g2 = 0.0791812460, 0.1249387366
    row = res.summary_rows[0]
    assert row["n_matched"] == 2 and row["n_unmatched"] == 0
    assert float(row["mean_abs_dlog"]) == pytest.approx((g1 + g2) / 2, abs=1e-6)
    assert float(row["max_abs_dlog"]) == pytest.approx(g2, abs=1e-6)


# -------------------------------------------------------------- 5. seeds
def test_parse_seeds_forms():
    assert pm.parse_seeds("1-5") == [1, 2, 3, 4, 5]
    assert pm.parse_seeds("1,2,5") == [1, 2, 5]
    assert pm.parse_seeds("7") == [7]
    assert pm.parse_seeds("1-3,7") == [1, 2, 3, 7]
    assert pm.parse_seeds(" 4 - 6 , 9 ") == [4, 5, 6, 9]
    assert pm.parse_seeds("0") == [0]


@pytest.mark.parametrize("bad", ["", "  ", "5-1", "a", "1,1", "1-3,2", "-1", "1-", "1,,2", "1.5"])
def test_parse_seeds_rejects(bad):
    with pytest.raises(ValueError):
        pm.parse_seeds(bad)


def test_single_seed_has_null_overlap():
    res = pm.run_multi(U3_CONF, U3_UNI, [], [7])
    assert res.overlap["n_seeds"] == 1 and res.overlap["n_seed_pairs"] == 0
    assert res.overlap["mean_jaccard"] is None and res.overlap["min_jaccard"] is None
    assert res.overlap["share_ids_never_changed"] == 1.0
    assert all(float(r["modal_share"]) == 1.0 and r["n_distinct_placebos"] == 1
               for r in res.stability_rows)


def test_jaccard_values():
    assert pm.jaccard(frozenset("ab"), frozenset("bc")) == pytest.approx(1 / 3)
    assert pm.jaccard(frozenset(), frozenset()) == 1.0
    assert pm.jaccard(frozenset("a"), frozenset("b")) == 0.0


# --------------------------------------------------------------- CLI / files
def test_cli_outputs_counts_only_and_valid_files(tmp_path, capsys):
    c, u, x = write_fixture(tmp_path, U3_CONF, U3_UNI)
    out = tmp_path / "out"
    rc = pm.main(["--confirmed", c, "--universe", u, "--exclude", x, "--seeds", "1-20",
                  "--out-dir", str(out)])
    assert rc == 0
    printed = capsys.readouterr().out
    for name in ("drugA", "drugC", "hlt1", "R-1"):
        assert name not in printed                       # counts only
    assert "seeds run: 20" in printed and "confirmed ids: 2" in printed
    _, summary = read_csv(str(out / "multi_summary.csv"),
                          ["seed", "n_matched", "n_unmatched", "mean_abs_dlog", "max_abs_dlog"])
    assert [r["seed"] for r in summary] == [str(s) for s in range(1, 21)]
    _, st = read_csv(str(out / "multi_stability.csv"), pm.STABILITY_FIELDS)
    assert [r["action_id"] for r in st] == ["R-1", "R-2"]
    ov = json.loads((out / "multi_overlap.json").read_text(encoding="utf-8"))
    assert set(ov) == {"n_seeds", "n_seed_pairs", "mean_jaccard", "min_jaccard",
                       "share_ids_never_changed"}
    assert not list(out.glob("seed_*"))                  # no --keep, no folders


def test_keep_is_byte_identical_to_running_placebo_alone(tmp_path):
    c, u, x = write_fixture(tmp_path, U3_CONF + [conf("R-3", "drugF", "hltW", 1000)],
                            U3_UNI + [uni("drugG", "hltBad", "oops"),
                                      uni("drugH", "hlt4", 1000)])
    out = tmp_path / "out"
    seeds = [1, 2, 3, 4, 5, 6]
    assert pm.main(["--confirmed", c, "--universe", u, "--exclude", x,
                    "--seeds", "1-6", "--out-dir", str(out), "--keep"]) == 0
    for s in seeds:
        solo = tmp_path / f"solo_{s}"
        proc = subprocess.run([sys.executable, str(HERE / "placebo.py"), "--confirmed", c,
                               "--universe", u, "--exclude", x, "--seed", str(s),
                               "--out-dir", str(solo)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        for name in ("placebo_pairs.csv", "unmatched.csv", "rejected_universe.csv"):
            assert (out / f"seed_{s}" / name).read_bytes() == (solo / name).read_bytes()


def test_keep_with_id_order_matches_placebo_alone(tmp_path):
    c, u, x = write_fixture(tmp_path, U3_CONF, U3_UNI)
    out = tmp_path / "out"
    assert pm.main(["--confirmed", c, "--universe", u, "--exclude", x, "--seeds", "3",
                    "--order", "id", "--out-dir", str(out), "--keep"]) == 0
    solo = tmp_path / "solo"
    subprocess.run([sys.executable, str(HERE / "placebo.py"), "--confirmed", c,
                    "--universe", u, "--exclude", x, "--seed", "3", "--order", "id",
                    "--out-dir", str(solo)], check=True, capture_output=True)
    for name in ("placebo_pairs.csv", "unmatched.csv", "rejected_universe.csv"):
        assert (out / "seed_3" / name).read_bytes() == (solo / name).read_bytes()


def test_custom_volume_col_is_passed_through(tmp_path):
    conf_rows = [dict(r, vol_x=r["volume"]) for r in U1_CONF]
    uni_rows = [dict(r, vol_x=r["volume"]) for r in U1_UNI]
    res = pm.run_multi(conf_rows, uni_rows, [], [1, 2], volume_col="vol_x")
    assert all(r["n_matched"] == 2 for r in res.summary_rows)


def test_bad_input_returns_exit_2(tmp_path, capsys):
    c, u, x = write_fixture(tmp_path, U3_CONF, U3_UNI)
    assert pm.main(["--confirmed", c, "--universe", u, "--exclude", x, "--seeds", "5-1",
                    "--out-dir", str(tmp_path / "o")]) == 2
    assert pm.main(["--confirmed", str(tmp_path / "nope.csv"), "--universe", u,
                    "--exclude", x, "--seeds", "1", "--out-dir", str(tmp_path / "o")]) == 2
    dup = write_fixture(tmp_path, [conf("D", "a", "b", 10), conf("D", "c", "d", 10)], U3_UNI)
    assert pm.main(["--confirmed", dup[0], "--universe", dup[1], "--exclude", dup[2],
                    "--seeds", "1", "--out-dir", str(tmp_path / "o")]) == 2
    assert "ERROR" in capsys.readouterr().err


def test_modal_tie_goes_to_smallest_key():
    # seeds 1 and 2 pick different tied candidates (oracle: int(r*2) = 0 and 1),
    # so each pair has count 1 of 2; tie -> smallest key (drugb, hltlow) wins.
    assert int(random.Random(1).random() * 2) == 0 and int(random.Random(2).random() * 2) == 1
    res = pm.run_multi(U4_CONF, U4_UNI, [], [1, 2], order="id")
    row = res.stability_rows[0]
    assert (row["modal_placebo_drug"], row["modal_placebo_hlt"]) == ("drugB", "hltLow")
    assert float(row["modal_share"]) == 0.5 and row["n_distinct_placebos"] == 2
    assert res.overlap["mean_jaccard"] == 0.0 and res.overlap["share_ids_never_changed"] == 0.0
