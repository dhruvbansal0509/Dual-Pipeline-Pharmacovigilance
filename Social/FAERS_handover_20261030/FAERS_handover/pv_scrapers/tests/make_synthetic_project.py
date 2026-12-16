"""Write a COMPLETE, INVENTED project input into a directory (task v6-7, Task A).

    from make_synthetic_project import build, write_test_config
    paths = build(some_temp_dir)          # -> dict of Paths, see build()

Nothing here is real: four made-up drug names, templated sentences with a serial number, no names, no places,
no real-looking personal text.  Everything is deterministic (fixed seed, no clock, no environment).
UNVERIFIED: I cannot check offline that none of the four invented names happens to be a real product name.

What is written (the formats follow the docstrings of ucidrugs.py, webmddata.py, enrich.py, eligibility.py):
  uci/train.tsv, uci/test.tsv   UCI-style TSV (first header cell empty, then drugName, condition, review, rating, date, usefulCount)
  webmd/webmd.csv               WebMD-style CSV (Age, Condition, Date, Drug, DrugId, EaseofUse, Effectiveness, Reviews,
                                Satisfaction, Sex, Sides, UsefulCount)
  tables/drug_lexicon.csv       variant, generic, drug_id
  tables/pt_hlt.csv             pt, pt_id, hlt, hlt_id
  actions/actions.csv           action_id, drug, action_date
16 calendar quarters (2010Q1 .. 2013Q4).  Per quarter: 120 drugscom (UCI) docs and 40 webmd docs.
That is why the shipped threshold M = 100 is reached by drugscom only, and the test threshold M = 25 by both platforms.
"""
from __future__ import annotations

import csv
import json
import random
from pathlib import Path

SEED = 20261027
YEARS = (2010, 2011, 2012, 2013)                 # 16 quarters
N_QUARTERS = 4 * len(YEARS)
DOCS_PER_QUARTER = {"drugscom": 120, "webmd": 40}
LAST_Q = N_QUARTERS - 1                          # index of 2013Q4

# invented drugs: brand -> (generic, drug_id)
DRUGS = {"zorvanex": ("vanexamide", "D001"), "quelmitrin": ("quelmitrin", "D002"),
         "daxovel": ("daxovelin", "D003"), "pirnotabe": ("pirnotabine", "D004")}
# fixed docs per quarter and platform for three drugs; the 4th (daxovel) takes the remainder so the totals are exact.
FIXED = {"zorvanex": {"drugscom": 25, "webmd": 10},
         "quelmitrin": {"drugscom": 3, "webmd": 3},
         "pirnotabe": {"drugscom": 5, "webmd": 2}}       # pirnotabe exists ONLY in the last quarter
# lay term used in the text -> PT the shipped seed table (lexicons/lay_to_pt_seed.csv) maps it to
LAY_TERMS = [("headache", "headache"), ("nausea", "nausea"), ("dizzy", "dizziness"), ("insomnia", "insomnia")]
HLT = {"headache": ("P001", "invented head group", "H001"), "nausea": ("P002", "invented stomach group", "H002"),
       "dizziness": ("P003", "invented head group", "H001"), "insomnia": ("P004", "invented sleep group", "H003")}

# (action_id, drug, date) and what the rule must say.  Derived BY HAND from the rule in eligibility.py's docstring.
ACTIONS = [("A1", "zorvanex", "2012-05-10"), ("A2", "quelmitrin", "2012-02-10"), ("A3", "daxovel", "2013-08-01"),
           ("A4", "pirnotabe", "2013-11-20"), ("A5", "zorvanex", "2010-08-15"), ("A6", "zorvanex", "2014-05-01"),
           ("A7", "zorvanax", "2012-05-10"), ("A8", "zorvanex", "May 2012")]
# "" = eligible.  A7 is a MISSPELLING of zorvanex on purpose (name mismatch -> no_drug_in_data).
EXPECTED_REASONS_TEST = {"A1": "", "A2": "", "A3": "", "A4": "low_drug_volume", "A5": "before_pre_window",
                         "A6": "after_coverage", "A7": "no_drug_in_data", "A8": "bad_action_date"}
EXPECTED_REASONS_SHIPPED = {**EXPECTED_REASONS_TEST, "A2": "low_drug_volume"}   # K=30, webmd never reaches M=100
EXPECTED_N_PRE_TEST = {"A1": 315, "A2": 48, "A3": 1666, "A4": 0}
EXPECTED_N_PRE_SHIPPED = {"A1": 225, "A2": 24, "A3": 1288, "A4": 0}

# the ONLY values changed in the copy of eligibility_config.json used by the e2e test: key -> (shipped, test)
TEST_CONFIG_CHANGES = {
    "min_docs_per_quarter_for_coverage": (100, 25),   # M: webmd has 40 docs/quarter, shipped M would give it no window
    "p_min_for_derivation": (0.10, 0.5),              # with min_a = 3 the derived K = ceil(3 / 0.5) = 6 ...
    "min_drug_docs_pre_action": (30, 6),              # ... K changed in step so check_cfg() stays consistent
}


def core(cfg: dict) -> dict:
    """The config without the two fields the freeze adds (they are not part of the config hash either)."""
    return {k: v for k, v in cfg.items() if k not in ("frozen", "frozen_at")}


def write_test_config(src: Path, dst: Path) -> dict:
    """Copy src to dst with ONLY TEST_CONFIG_CHANGES applied (and frozen reset to false, so a frozen project still works as a source).
    Raises if the shipped config no longer has the documented values."""
    cfg = json.loads(Path(src).read_text(encoding="utf-8"))
    cfg["frozen"], cfg["frozen_at"] = False, None
    for key, (old, new) in TEST_CONFIG_CHANGES.items():
        if cfg.get(key) != old:
            raise ValueError(f"shipped config has {key}={cfg.get(key)!r}, the documented value is {old!r}: update TEST_CONFIG_CHANGES")
        cfg[key] = new
    Path(dst).write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    return cfg


def _counts(platform: str, q: int) -> dict:
    """Docs per drug for one platform and quarter index (0..15)."""
    c = {d: FIXED[d][platform] for d in ("zorvanex", "quelmitrin")}
    c["pirnotabe"] = FIXED["pirnotabe"][platform] if q == LAST_Q else 0
    c["daxovel"] = DOCS_PER_QUARTER[platform] - sum(c.values())
    return c


def _text(serial: int) -> str:
    """Templated, invented text.  ade (blame cue + lay term) / co-mention (lay term, no cue) / nothing."""
    term = LAY_TERMS[(serial // 4) % 4][0]
    if serial % 4 == 0:
        return f"Since taking this I get a {term} most days. Entry {serial}."
    if serial % 7 == 3:
        return f"I had a {term} once last year. Entry {serial}."
    return f"Nothing much to report so far. Entry {serial}."


def _docs(platform: str, rng: random.Random):
    """Yield (drug, year, month, day, serial) in a fixed order."""
    serial = 0
    for q in range(N_QUARTERS):
        year, qq = YEARS[q // 4], q % 4
        for drug, n in _counts(platform, q).items():
            for _ in range(n):
                serial += 1
                yield drug, year, qq * 3 + rng.randint(1, 3), rng.randint(1, 28), serial


def build(dest) -> dict:
    """Write every input file below dest; return {name: Path}."""
    dest = Path(dest)
    p = {k: dest / v for k, v in {
        "train": "uci/train.tsv", "test": "uci/test.tsv", "webmd": "webmd/webmd.csv", "drug_lexicon": "tables/drug_lexicon.csv",
        "pt_hlt": "tables/pt_hlt.csv", "actions": "actions/actions.csv"}.items()}
    for path in p.values():
        path.parent.mkdir(parents=True, exist_ok=True)
    rng = random.Random(SEED)
    months = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]

    uci = [("", "drugName", "condition", "review", "rating", "date", "usefulCount")]
    for drug, y, m, d, s in _docs("drugscom", rng):
        uci.append((100000 + s, drug, "invented condition", _text(s), float(rng.randint(1, 10)), f"{months[m - 1]} {d:02d}, {y}", rng.randint(0, 30)))
    for path, rows in ((p["train"], [uci[0]] + [r for r in uci[1:] if r[0] % 5 != 0]), (p["test"], [uci[0]] + [r for r in uci[1:] if r[0] % 5 == 0])):
        with open(path, "w", encoding="utf-8", newline="") as f:
            csv.writer(f, delimiter="\t").writerows(rows)

    bands, sexes = ["25-34", "35-44", "45-54", "55-64"], ["Female", "Male"]
    with open(p["webmd"], "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Age", "Condition", "Date", "Drug", "DrugId", "EaseofUse", "Effectiveness", "Reviews", "Satisfaction", "Sex", "Sides", "UsefulCount"])
        for drug, y, m, d, s in _docs("webmd", rng):       # M/D/Y; days above 12 occur, so the loader can decide the order from the data
            w.writerow([rng.choice(bands), "invented condition", f"{m}/{d}/{y}", drug, list(DRUGS).index(drug) + 1, 4, 4, _text(s),
                        rng.randint(1, 5), rng.choice(sexes), "invented boilerplate list", rng.randint(0, 30)])

    with open(p["drug_lexicon"], "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["variant", "generic", "drug_id"])
        w.writerows([[brand, g, did] for brand, (g, did) in DRUGS.items()])
    with open(p["pt_hlt"], "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["pt", "pt_id", "hlt", "hlt_id"])
        w.writerows([[pt, *v[:1], v[1], v[2]] for pt, v in HLT.items()])
    with open(p["actions"], "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["action_id", "drug", "action_date"]); w.writerows(ACTIONS)
    return p


if __name__ == "__main__":      # python tests/make_synthetic_project.py <existing empty folder>
    import sys
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    for name, path in build(sys.argv[1]).items():
        print(name, "->", path)
