"""Offline tests for laptop_check.py (task v6-7, Task B).  The project is a FAKE tree in a temp folder whose lanes are tiny stub folders.

Run:   py -m pytest -v tests/test_laptop_check.py
The stub scripts print the real output formats of the C2/C3/C5 scripts (recorded from real runs of the attached scripts),
so the numbers compared are the runbook's expected values read from laptop_expectations.json.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
PROJECT = HERE.parent
sys.path.insert(0, str(PROJECT))
import laptop_check as lc  # noqa: E402

REAL_EXPECT = json.loads((PROJECT / "laptop_expectations.json").read_text(encoding="utf-8"))

SPANS = """== STRICT ==
label        support    TP    FP    FN        P        R       F1
ADR                3     1     2     2   0.3333   0.3333   0.3333
micro              3     1     3     2   0.2500   0.3333   0.2857
macro              3     -     -     -   0.1667   0.1667   0.1667

== RELAXED ==
label        support    TP    FP    FN        P        R       F1
ADR                3     2     1     1   0.6667   0.6667   0.6667
micro              3     2     2     1   0.5000   0.6667   0.5714
macro              3     -     -     -   0.3333   0.3333   0.3333
"""
CLF = "docs: 6  positives: 3\nprecision 0.6667  recall 0.6667  F1 0.6667\naverage precision (pessimistic ties): 0.7222\nprecision@3: 0.6667\n"
KAPPA = ("(1) all docs, 'unclear' as its own category\n  n docs: 8\n  observed agreement: 0.7500\n  expected agreement: 0.5000\n  kappa: 0.5000\n"
         "(2) excluding docs where either rater wrote 'unclear' (excluded: 0)\n  observed agreement: 0.7500\n  expected agreement: 0.5000\n  kappa: 0.5000\n")


def py(body: str) -> str:
    return "import sys, pathlib\na = sys.argv[1:]\n" + body


STUBS = {
    "C2/score_spans.py": py(f"print({SPANS!r})"),
    "C2/score_classifier.py": py(f"print({CLF!r})"),
    "C2/kappa.py": py(f"print({KAPPA!r})"),
    "C5/placebo.py": py("""
d = pathlib.Path(a[a.index('--out-dir') + 1]); d.mkdir(parents=True, exist_ok=True)
(d / 'placebo_pairs.csv').write_text('action_id,drug,hlt,action_date,matched_to,volume,matched_volume\\n'
    'PLC-A1,drugC,hltX,2015-03-01,A1,90,100\\nPLC-A2,drugE,hltY,2016-06-01,A2,900,1000\\n')
print('placebo pairs written: 2')"""),
    "C5/sensitivity_grid.py": py("""
rows = ['analysis_id,H'] + [f'x{i},{i}' for i in range(10 if a[a.index('--mode') + 1] == 'oat' else 144)]
if '--out' in a: pathlib.Path(a[a.index('--out') + 1]).write_text('\\n'.join(rows) + '\\n')
else: print('\\n'.join(rows))"""),
    "C3/detect_social.py": py("""
d = pathlib.Path(a[a.index('--out') + 1]); d.mkdir(parents=True, exist_ok=True)
for i in range(12): (d / f'f{i}.csv').write_text('x')
print('summary rows_read=13 pairs=4')"""),
    "check_install.py": py("print('OK   Python\\nWARN vaderSentiment missing\\n\\nRESULT: PASS (0 failures)')"),
    "demo_e2e.py": py("print('ok something\\n\\nDEMO E2E: ALL 9 CHECKS PASSED')"),
    "check_privacy.py": py("print('NOTE     1 line\\nscanned 5 files. RESULT: PASS (0 findings, 1 notes)')"),
    # the real run_pipeline.py refuses freeze with exit 2 and prints plan lines; eligibility.py here only records if it is ever called with freeze
    "run_pipeline.py": py("""
if 'freeze' in a: print('REFUSED: freeze'); sys.exit(2)
print('RESULT: 2 missing input(s): step 1 train; step 1 test'); sys.exit(1)"""),
    "eligibility.py": py("pathlib.Path('FREEZE_WAS_CALLED').write_text('x') if 'freeze' in a else None"),
}
COUNTS = {"base": 5, "C1": 2, "C2": 4, "C3": 3, "C3ref": 2, "C4": 1, "C5": 2, "C6": 5, "C7": 2}


def stub_tests(n: int, fail: bool = False) -> str:
    body = "".join(f"def test_{i}():\n    assert True\n" for i in range(n - (1 if fail else 0)))
    return body + ("def test_broken():\n    assert False\n" if fail else "")


def make_fake(tmp: Path, name="fake", counts=None, frozen=False) -> Path:
    counts = {**COUNTS, **(counts or {})}
    root = tmp / name
    for rel, text in STUBS.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    for lane in ("C1", "C2", "C3", "C3ref", "C4", "C5"):
        (root / lane).mkdir(exist_ok=True)
        (root / lane / f"test_{lane.lower()}.py").write_text(stub_tests(counts[lane]), encoding="utf-8")
    (root / "C3" / "fixtures" / "C3").mkdir(parents=True)
    for f in ("panel_fixture.csv", "pt_hlt_fixture.csv"):
        (root / "C3" / "fixtures" / "C3" / f).write_text("x\n")
    (root / "tests").mkdir()
    for f, n in (("test_contract.py", 1), ("test_v4.py", 1), ("test_wrappers.py", 1), ("test_freeze_guard.py", 1), ("test_w9_loaders.py", 1), ("test_c6_stub.py", counts["C6"]), ("test_c7.py", counts["C7"])):
        (root / "tests" / f).write_text(stub_tests(n), encoding="utf-8")
    (root / "eligibility_config.json").write_text(json.dumps({"frozen": frozen, "frozen_at": None}), encoding="utf-8")
    exp = json.loads(json.dumps(REAL_EXPECT))
    for lane, n in counts.items():
        exp["pytest"][lane]["passed"] = n
    exp["root_total"]["passed"] = counts["base"] + counts["C6"] + counts["C7"]
    exp["smoke"]["c6"]["lexicon_rows"] = [248, 300]
    (root / "laptop_expectations.json").write_text(json.dumps(exp), encoding="utf-8")
    return root


def tree_state(root: Path) -> dict:
    return {p.relative_to(root).as_posix(): (p.stat().st_size, p.stat().st_mtime_ns) for p in root.rglob("*") if p.is_file()}


def check(out: lc.Outcome, lane: str, name: str) -> lc.Result:
    hits = [r for r in out.results if r.lane == lane and r.check == name]
    assert len(hits) == 1, f"{lane} {name}: {[r.line() for r in out.results]}"
    return hits[0]


@pytest.fixture(scope="module")
def good(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("good")
    root = make_fake(tmp)
    before, lines = tree_state(root), []
    out = lc.run_checks(lc.Options(root=root), echo=lines.append)
    return {"root": root, "out": out, "before": before, "after": tree_state(root), "lines": lines}


# ------------------------------------------------------------------ the happy path
def test_good_tree_passes_every_check_and_exits_0(good, tmp_path):
    statuses = {(r.lane, r.check): r.status for r in good["out"].results}
    assert not good["out"].failed, [r.line() for r in good["out"].results if r.status != "PASS"]
    assert {k for k, v in statuses.items() if v == "SKIP"} == {("C6", "normaliser"), ("C6", "lexicon-rows")}   # no C6 module in the fake tree
    assert set(statuses.values()) == {"PASS", "SKIP"}
    assert statuses[("C7", "frozen-flag")] == "PASS" and statuses[("root", "tests-total")] == "PASS"
    assert lc.main(["--lanes", "C4"], root=good["root"], echo=lambda s: None) == 0


def test_one_line_per_check_in_the_required_format(good):
    check_lines = [x for x in good["lines"] if re.match(r"^(PASS|FAIL|SKIP|INFO) ", x)]
    assert len(check_lines) == len(good["out"].results)
    for x in check_lines:
        status, lane, name, *detail = x.split(None, 3)
        assert status in ("PASS", "FAIL", "SKIP", "INFO") and lane in (*lc.LANES, "root", "all") and re.fullmatch(r"[a-z0-9-]+", name)


def test_c6_smoke_is_skip_when_the_c6_files_are_not_there(good):
    assert check(good["out"], "C6", "normaliser").status == "SKIP"
    assert check(good["out"], "C6", "lexicon-rows").status == "SKIP"


# ------------------------------------------------------------------ pytest lanes
def test_failing_pytest_lane_gives_fail_and_exit_1(tmp_path):
    root = make_fake(tmp_path)
    (root / "C3" / "test_c3.py").write_text(stub_tests(3, fail=True), encoding="utf-8")
    lines = []
    code = lc.main(["--lanes", "C3"], root=root, echo=lines.append)
    assert code == 1
    assert any(x.startswith("FAIL C3 pytest 1 failed") for x in lines)


def test_wrong_count_gives_fail_with_expected_versus_found(tmp_path):
    root = make_fake(tmp_path)
    exp = json.loads((root / "laptop_expectations.json").read_text())
    exp["pytest"]["C4"]["passed"] = 2                                   # the stub folder holds 1 test
    (root / "laptop_expectations.json").write_text(json.dumps(exp))
    out = lc.run_checks(lc.Options(root=root, lanes=("C4",)), echo=lambda s: None)
    r = check(out, "C4", "pytest")
    assert r.status == "FAIL" and "expected 2 found 1" in r.detail
    assert lc.main(["--lanes", "C4"], root=root, echo=lambda s: None) == 1


def test_missing_lane_folder_gives_skip_and_does_not_fail(tmp_path):
    root = make_fake(tmp_path)
    shutil.rmtree(root / "C4")
    out = lc.run_checks(lc.Options(root=root, lanes=("C4", "C3")), echo=lambda s: None)
    r = check(out, "C4", "pytest")
    assert r.status == "SKIP" and "folder C4 not found" in r.detail
    assert check(out, "C3", "pytest").status == "PASS" and not out.failed


def test_claimed_unreconciled_count_is_info_not_fail(tmp_path):
    root = make_fake(tmp_path)
    exp = json.loads((root / "laptop_expectations.json").read_text())
    exp["pytest"]["C6"]["passed"] = 92                                  # the stub C6 folder holds 5 tests
    exp["root_total"]["passed"] = 5 + 92 + 2                            # keep the file itself consistent
    (root / "laptop_expectations.json").write_text(json.dumps(exp))
    out = lc.run_checks(lc.Options(root=root, lanes=("base", "C6", "C7")), echo=lambda s: None)
    r = check(out, "C6", "pytest")
    assert r.status == "INFO" and "expected 92 found 5" in r.detail and "claimed, unreconciled" in r.detail
    assert check(out, "root", "tests-total").status == "INFO" and not out.failed
    assert check(out, "root", "expectations-consistent").status == "PASS"      # 3 + 92 + 2 vs the total in the file
    assert "FAIL" not in {x.status for x in out.results}


def test_failing_test_in_a_claimed_unreconciled_lane_still_fails(tmp_path):
    root = make_fake(tmp_path)
    (root / "tests" / "test_c6_stub.py").write_text(stub_tests(5, fail=True), encoding="utf-8")
    out = lc.run_checks(lc.Options(root=root, lanes=("C6",)), echo=lambda s: None)
    assert check(out, "C6", "pytest").status == "FAIL"


def test_lane_sums_must_match_the_whole_folder_in_the_expectations(tmp_path):
    root = make_fake(tmp_path)
    exp = json.loads((root / "laptop_expectations.json").read_text())
    exp["root_total"]["passed"] += 1
    (root / "laptop_expectations.json").write_text(json.dumps(exp))
    out = lc.run_checks(lc.Options(root=root, lanes=("base", "C6", "C7")), echo=lambda s: None)
    assert check(out, "root", "expectations-consistent").status == "FAIL"


def test_this_slots_own_test_files_are_outside_every_lane_and_the_total(tmp_path):
    root = make_fake(tmp_path)
    (root / "tests" / "test_e2e_real_scripts.py").write_text(stub_tests(7), encoding="utf-8")
    (root / "tests" / "test_laptop_check.py").write_text(stub_tests(9), encoding="utf-8")
    out = lc.run_checks(lc.Options(root=root, lanes=("base", "C6", "C7")), echo=lambda s: None)
    assert check(out, "C6", "pytest").status == "PASS" and check(out, "root", "tests-total").status == "PASS"


def test_a_test_file_in_no_lane_is_caught_by_the_total(tmp_path):
    root = make_fake(tmp_path)
    exp = json.loads((root / "laptop_expectations.json").read_text())
    exp["pytest"]["C6"]["files"] = ["test_c6_stub.py"]                  # explicit list; a new file then belongs to no lane
    (root / "laptop_expectations.json").write_text(json.dumps(exp))
    (root / "tests" / "test_extra.py").write_text(stub_tests(4), encoding="utf-8")
    out = lc.run_checks(lc.Options(root=root, lanes=("base", "C6", "C7")), echo=lambda s: None)
    r = check(out, "root", "tests-total")
    assert r.status == "FAIL" and "whole folder 16 != sum of lanes 12" in r.detail


# ------------------------------------------------------------------ smoke tests
def test_smoke_numbers_are_compared_with_the_expectations(good):
    for lane, name in (("C2", "smoke-spans"), ("C2", "smoke-classifier"), ("C2", "smoke-kappa"), ("C3", "smoke-detect"),
                       ("C5", "smoke-placebo"), ("C5", "smoke-placebo-order-id"), ("C5", "smoke-grid-oat"), ("C5", "smoke-grid-full")):
        assert check(good["out"], lane, name).status == "PASS", name
    assert "STRICT TP1 FP3 FN2; RELAXED TP2 FP2 FN1" in check(good["out"], "C2", "smoke-spans").detail


@pytest.mark.parametrize("script,old,new,lane,name", [
    ("C2/score_spans.py", "1     3     2   0.2500", "1     3     3   0.2500", "C2", "smoke-spans"),
    ("C2/score_classifier.py", "0.7222", "0.7000", "C2", "smoke-classifier"),
    ("C2/kappa.py", "kappa: 0.5000\\n(2)", "kappa: 0.4000\\n(2)", "C2", "smoke-kappa"),
])
def test_a_wrong_printed_number_fails_and_shows_the_command(tmp_path, script, old, new, lane, name):
    root = make_fake(tmp_path)
    text = (root / script).read_text()
    assert old in text, "test setup: pattern not found"
    (root / script).write_text(text.replace(old, new))
    out = lc.run_checks(lc.Options(root=root, lanes=(lane,)), echo=lambda s: None)
    r = check(out, lane, name)
    assert r.status == "FAIL" and "command:" in r.detail and Path(script).name in r.detail and "<project>" in r.detail


def test_a_cli_that_differs_from_the_runbook_fails_and_shows_the_command(tmp_path):
    root = make_fake(tmp_path)
    (root / "C5" / "placebo.py").write_text("import sys; sys.exit(2)\n")          # e.g. argparse rejecting the runbook's flags
    out = lc.run_checks(lc.Options(root=root, lanes=("C5",)), echo=lambda s: None)
    r = check(out, "C5", "smoke-placebo")
    assert r.status == "FAIL" and "exit 2" in r.detail and "--confirmed" in r.detail and "placebo.py" in r.detail


def test_placebo_pairs_that_differ_fail(tmp_path):
    root = make_fake(tmp_path)
    p = root / "C5" / "placebo.py"
    p.write_text(p.read_text().replace("PLC-A2,drugE,hltY", "PLC-A2,drugF,hltY"))
    r = check(lc.run_checks(lc.Options(root=root, lanes=("C5",)), echo=lambda s: None), "C5", "smoke-placebo")
    assert r.status == "FAIL" and "PLC-A2->drugE/hltY" in r.detail and "PLC-A2->drugF/hltY" in r.detail


def test_grid_row_counts_are_checked(tmp_path):
    root = make_fake(tmp_path)
    p = root / "C5" / "sensitivity_grid.py"
    p.write_text(p.read_text().replace("else 144", "else 143"))
    r = check(lc.run_checks(lc.Options(root=root, lanes=("C5",)), echo=lambda s: None), "C5", "smoke-grid-full")
    assert r.status == "FAIL" and "expected 144 rows found 143" in r.detail


def test_c3_flag_file_count_is_checked(tmp_path):
    root = make_fake(tmp_path)
    p = root / "C3" / "detect_social.py"
    p.write_text(p.read_text().replace("range(12)", "range(11)"))
    r = check(lc.run_checks(lc.Options(root=root, lanes=("C3",)), echo=lambda s: None), "C3", "smoke-detect")
    assert r.status == "FAIL" and "expected 12 flag files found 11" in r.detail and "detect_social.py" in r.detail


def test_c6_smoke_runs_when_the_c6_files_exist(tmp_path):
    root = make_fake(tmp_path)
    (root / "normalize_drug_name.py").write_text(
        "def normalize(x):\n    return {'Cialis 20 mg Tablets':'cialis','Actos 30 mg':'actos','Tums':'tums','Wellbutrin XL 150 mg':'wellbutrin',"
        "'Ferrous Sulfate 325 mg':'ferrous sulfate','Atorvastatin Calcium':'atorvastatin','Bactrim DS':'bactrim'}[x]\n")
    (root / "lexicons").mkdir()
    for name, n in (("lay_to_pt_candidates.csv", 248), ("drug_lexicon_candidates.csv", 300)):
        (root / "lexicons" / name).write_text("a,b\n" + "1,2\n" * n)
    out = lc.run_checks(lc.Options(root=root, lanes=("C6",)), echo=lambda s: None)
    assert check(out, "C6", "normaliser").status == "PASS" and check(out, "C6", "lexicon-rows").detail == "248 300"
    (root / "lexicons" / "drug_lexicon_candidates.csv").write_text("a,b\n" + "1,2\n" * 299)
    out = lc.run_checks(lc.Options(root=root, lanes=("C6",)), echo=lambda s: None)
    assert check(out, "C6", "lexicon-rows").status == "FAIL"


# ------------------------------------------------------------------ the absolute rules
def test_no_command_contains_freeze_except_the_refused_probe(good):
    root = good["root"]
    with_freeze = [c["argv"] for c in good["out"].commands if any("freeze" in re.split(r"[=\s/\\]+", a.lower()) for a in c["argv"])]
    assert with_freeze == [[sys.executable, "-B", str(root / "run_pipeline.py"), "freeze"]]
    assert not any(Path(c["argv"][2]).name == "eligibility.py" for c in good["out"].commands if len(c["argv"]) > 2)
    assert not (root / "FREEZE_WAS_CALLED").exists()


def test_no_command_is_given_help(good):
    assert not [c for c in good["out"].commands if {"--help", "-h"} & set(c["argv"])]


def test_the_runner_refuses_freeze_and_help_before_launching(tmp_path):
    r = lc.Runner(tmp_path)
    for argv in ([sys.executable, "eligibility.py", "freeze"], [sys.executable, "-B", "x.py", "--config=freeze"],
                 [sys.executable, "-B", str(tmp_path / "other" / "run_pipeline.py"), "freeze"], [sys.executable, "x.py", "--help"],
                 [sys.executable, "x.py", "-h"], [sys.executable, "-B", "eligibility.py", "FREEZE"]):
        with pytest.raises(lc.Refused):
            r.run(argv, tmp_path)
    assert r.log == []                                                      # nothing was launched
    r.guard([sys.executable, "-B", str(tmp_path / "run_pipeline.py"), "freeze"])        # the one allowed probe passes the guard


def test_every_command_runs_in_the_project_or_a_lane_folder_and_writes_nothing_there(good):
    assert good["before"] == good["after"], "the fake project folder changed"
    allowed = {str(good["root"])} | {str(good["root"] / lane) for lane in ("C1", "C2", "C3", "C3ref", "C4", "C5")}
    assert {c["cwd"] for c in good["out"].commands} <= allowed
    assert not [p for p in good["after"] if "__pycache__" in p or ".pytest_cache" in p]
    assert check(good["out"], "all", "project-unchanged").status == "PASS"


def test_a_write_into_the_project_is_detected(tmp_path):
    root = make_fake(tmp_path)
    (root / "C2" / "kappa.py").write_text(py("pathlib.Path('leak.txt').write_text('x')\nprint(" + repr(KAPPA) + ")"))
    out = lc.run_checks(lc.Options(root=root, lanes=("C2",)), echo=lambda s: None)
    r = check(out, "all", "project-unchanged")
    assert r.status == "FAIL" and "C2/leak.txt" in r.detail


def test_data_and_recon_folders_are_never_walked(tmp_path):
    root = make_fake(tmp_path)
    for d in ("data", "recon"):
        (root / d).mkdir()
        (root / d / "secret.txt").write_text("x")
    snap = lc.snapshot(root)
    assert not [k for k in snap if k.startswith(("data/", "recon/"))]


def test_scratch_default_is_removed_and_keep_and_explicit_survive(tmp_path, monkeypatch):
    root = make_fake(tmp_path)
    tmpdir = tmp_path / "systmp"
    tmpdir.mkdir()
    monkeypatch.setattr("tempfile.tempdir", str(tmpdir))
    out = lc.run_checks(lc.Options(root=root, lanes=("C2",)), echo=lambda s: None)
    assert out.scratch is None and list(tmpdir.iterdir()) == []              # default scratch removed
    out = lc.run_checks(lc.Options(root=root, lanes=("C2",), keep=True), echo=lambda s: None)
    assert out.scratch and (out.scratch / "laptop_check" / "gold.jsonl").is_file()
    mine = tmp_path / "mine"
    out = lc.run_checks(lc.Options(root=root, lanes=("C2",), scratch=mine), echo=lambda s: None)
    assert (mine / "laptop_check" / "scores.csv").is_file()                  # an explicit scratch folder is never deleted


def test_scratch_inside_the_project_is_refused(tmp_path):
    root = make_fake(tmp_path)
    before = tree_state(root)
    lines = []
    assert lc.main(["--scratch", str(root / "sub")], root=root, echo=lines.append) == 2
    assert "outside the project" in lines[-1] and tree_state(root) == before and not (root / "sub").exists()


# ------------------------------------------------------------------ the freeze probe and the config
def test_freeze_probe_must_be_refused_with_exit_2(tmp_path):
    root = make_fake(tmp_path)
    (root / "run_pipeline.py").write_text(py("print('oops'); sys.exit(0)"))
    r = check(lc.run_checks(lc.Options(root=root, lanes=("C7",)), echo=lambda s: None), "C7", "freeze-refused")
    assert r.status == "FAIL" and "expected exit 2 found 0" in r.detail


def test_already_frozen_config_is_informational_not_a_failure(tmp_path):
    root = make_fake(tmp_path, frozen=True)
    out = lc.run_checks(lc.Options(root=root, lanes=("C7",)), echo=lambda s: None)
    r = check(out, "C7", "frozen-flag")
    assert r.status == "INFO" and "already frozen" in r.detail and not out.failed


def test_a_probe_that_changes_the_config_is_a_failure(tmp_path):
    root = make_fake(tmp_path)
    (root / "run_pipeline.py").write_text(py("""
if 'freeze' in a:
    pathlib.Path('eligibility_config.json').write_text('{"frozen": true, "frozen_at": "x"}'); sys.exit(2)
print('RESULT: 0 missing input(s)')"""))
    r = check(lc.run_checks(lc.Options(root=root, lanes=("C7",)), echo=lambda s: None), "C7", "frozen-flag")
    assert r.status == "FAIL" and "CHANGED" in r.detail


def test_plan_exit_code_must_fit_its_result_line(tmp_path):
    root = make_fake(tmp_path)
    assert check(lc.run_checks(lc.Options(root=root, lanes=("C7",)), echo=lambda s: None), "C7", "plan").status == "PASS"
    (root / "run_pipeline.py").write_text(py("print('RESULT: 3 missing input(s)') if 'freeze' not in a else sys.exit(2)"))        # exit 0 with missing inputs
    assert check(lc.run_checks(lc.Options(root=root, lanes=("C7",)), echo=lambda s: None), "C7", "plan").status == "FAIL"


def test_privacy_findings_fail_and_only_kinds_are_shown(tmp_path):
    root = make_fake(tmp_path)
    (root / "check_privacy.py").write_text(py("print('FINDING  PV_SALT-value-in-tracked-file: secret_name.py:3')\n"
                                              "print('scanned 5 files. RESULT: FAIL (1 findings, 0 notes)'); sys.exit(1)"))
    r = check(lc.run_checks(lc.Options(root=root, lanes=("C7",)), echo=lambda s: None), "C7", "privacy")
    assert r.status == "FAIL" and "PV_SALT-value-in-tracked-file x1" in r.detail and "secret_name" not in r.detail


def test_skip_privacy_option(tmp_path):
    root = make_fake(tmp_path)
    out = lc.run_checks(lc.Options(root=root, lanes=("C7",), skip_privacy=True), echo=lambda s: None)
    assert check(out, "C7", "privacy").status == "SKIP"
    assert not [c for c in out.commands if c["argv"][2].endswith("check_privacy.py")]


# ------------------------------------------------------------------ options
def test_quick_skips_the_slow_parts(tmp_path):
    root = make_fake(tmp_path)
    out = lc.run_checks(lc.Options(root=root, quick=True), echo=lambda s: None)
    for lane, name in (("C5", "pytest"), ("base", "demo-e2e"), ("root", "tests-total"), ("C5", "smoke-grid-full")):
        r = check(out, lane, name)
        assert r.status == "SKIP" and r.detail == "--quick"


def test_lane_selection_and_unknown_lane(tmp_path):
    root = make_fake(tmp_path)
    out = lc.run_checks(lc.Options(root=root, lanes=("C4",)), echo=lambda s: None)
    assert {r.lane for r in out.results} == {"C4", "all"}
    lines = []
    assert lc.main(["--lanes", "C9"], root=root, echo=lines.append) == 2 and "unknown lane" in lines[-1]


def test_bad_expectations_file_is_a_usage_error(tmp_path):
    root = make_fake(tmp_path)
    (root / "laptop_expectations.json").write_text("{not json")
    lines = []
    assert lc.main([], root=root, echo=lines.append) == 2 and lines[-1].startswith("error:")
    assert lc.main(["--expect", str(tmp_path / "nope.json")], root=root, echo=lines.append) == 2


def test_counts_come_from_the_json_not_from_the_code():
    src = (PROJECT / "laptop_check.py").read_text(encoding="utf-8")
    for number in ("69", "111", "141", "0.7222", "0.6667", "144"):
        assert not re.search(rf"(?<![\w.]){re.escape(number)}(?![\w.])", src), f"{number} is hard-coded in laptop_check.py"


# ------------------------------------------------------------------ the report block
def runbook_block():
    p = PROJECT / "LAPTOP_VERIFY_ALL_LANES.md"
    if not p.is_file():
        return None
    m = re.search(r"## Report block.*?```\n(.*?)```", p.read_text(encoding="utf-8"), re.S)
    return m.group(1).splitlines() if m else None


def test_report_block_has_the_runbook_lines_in_order(good):
    lines = good["out"].report.splitlines()
    assert [next(h for h in lc.REPORT_HEADS if x.startswith(h)) for x in lines] == lc.REPORT_HEADS
    template = dict(lc.report_template(lc.load_expectations(good["root"] / "laptop_expectations.json")))
    for x in lines:
        head = next(h for h in lc.REPORT_HEADS if x.startswith(h))
        parts = [p.strip() for p in x[len(head):].split(" | ")] if template[head] else []
        assert len(parts) == len(template[head])
        for part, label in zip(parts, template[head]):
            assert part.startswith(label), (label, part)
    assert "```" in "\n".join(good["lines"]) and lines[-1].startswith("Anything odd: ")


def test_report_block_matches_the_runbook_template_when_it_is_present():
    block = runbook_block()
    if block is None:
        pytest.skip("LAPTOP_VERIFY_ALL_LANES.md not in the project folder")
    mine = lc.report_template(REAL_EXPECT)
    assert len(block) == len(mine)
    for line, (head, labels) in zip(block, mine):
        assert line.startswith(head)
        assert [x.strip() for x in line[len(head):].split("|") if x.strip()] == labels      # same labels, same order, same counts


def test_report_block_shows_a_failure_and_info_under_anything_odd(tmp_path):
    root = make_fake(tmp_path, counts={"C4": 1})
    exp = json.loads((root / "laptop_expectations.json").read_text())
    exp["pytest"]["C4"]["passed"] = 5
    (root / "laptop_expectations.json").write_text(json.dumps(exp))
    out = lc.run_checks(lc.Options(root=root, lanes=("C4",)), echo=lambda s: None)
    last = out.report.splitlines()[-1]
    assert last.startswith("Anything odd: FAIL C4 pytest: expected 5 found 1")
    assert "C4: tests line: FAIL: expected 5 found 1" in out.report


# ------------------------------------------------------------------ run as a script, found relative to its own location
def test_script_finds_its_lanes_relative_to_its_own_location(tmp_path):
    root = make_fake(tmp_path)
    shutil.copy2(PROJECT / "laptop_check.py", root / "laptop_check.py")
    before = tree_state(root)
    other = tmp_path / "elsewhere"
    other.mkdir()
    p = subprocess.run([sys.executable, "-B", str(root / "laptop_check.py"), "--lanes", "C4,C3"], cwd=other, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    assert "PASS C4 pytest 1 passed" in p.stdout and "PASS C3 pytest 3 passed" in p.stdout and "REPORT BLOCK" in p.stdout
    assert tree_state(root) == before
    shutil.rmtree(root / "C3")
    p = subprocess.run([sys.executable, "-B", str(root / "laptop_check.py"), "--lanes", "C3"], cwd=other, capture_output=True, text=True)
    assert p.returncode == 0 and "SKIP C3 pytest folder C3 not found" in p.stdout
    (root / "C4" / "test_c4.py").write_text(stub_tests(1, fail=True))
    p = subprocess.run([sys.executable, "-B", str(root / "laptop_check.py"), "--lanes", "C4"], cwd=other, capture_output=True, text=True)
    assert p.returncode == 1 and "FAIL C4 pytest" in p.stdout


# ------------------------------------------------------------------ W10: lanes C1 and C3ref
def test_c1_and_c3ref_are_lanes_with_their_own_counts():
    assert "C1" in lc.LANES and "C3ref" in lc.LANES
    assert REAL_EXPECT["pytest"]["C1"]["dir"] == "C1" and REAL_EXPECT["pytest"]["C3ref"]["dir"] == "C3ref"


def test_c3ref_wrong_count_fails_and_c1_wrong_count_is_info(tmp_path):
    root = make_fake(tmp_path, counts={"C3ref": 3, "C1": 3})
    exp = json.loads((root / "laptop_expectations.json").read_text())
    exp["pytest"]["C3ref"]["passed"], exp["pytest"]["C1"]["passed"] = 2, 2          # tree has 3 each
    (root / "laptop_expectations.json").write_text(json.dumps(exp))
    out = lc.run_checks(lc.Options(root=root, lanes=("C1", "C3ref")), echo=lambda s: None)
    assert check(out, "C3ref", "pytest").status == "FAIL" and "expected 2 found 3" in check(out, "C3ref", "pytest").detail
    assert check(out, "C1", "pytest").status == "INFO"          # C1 is claimed_unreconciled in the real expectations
