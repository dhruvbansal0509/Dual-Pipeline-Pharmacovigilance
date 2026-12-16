"""W9: loaders exit 1 when more than 5% of rows are rejected; real_run_report prints reason COUNTS only. INVENTED data."""
import json, subprocess, sys
from pathlib import Path
import pytest
import real_run_report as rr
import schema

ROOT = Path(__file__).resolve().parent.parent


def uci_file(path, good, bad):
    lines = ["uid\tdrugName\tcondition\treview\tdate\trating"]
    for i in range(good):
        lines.append(f"{i}\tZolvaxin\tmigraine\t\"Took it, felt fine {i}.\"\tMay 20, 2012\t8")
    for i in range(bad):                                   # empty text -> rejected
        lines.append(f"{1000 + i}\tZolvaxin\tmigraine\t\t May 20, 2012\t8")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def webmd_file(path, good, bad):
    lines = ["Drug,DrugId,Condition,Date,Age,Sex,Reviews,Satisfaction,Sides"]
    for i in range(good):
        lines.append(f"zolvaxin,1,migraine,5/20/2012,25-34,Female,\"fine number {i}\",4,x")
    for i in range(bad):                                   # empty text; Age varies so the rows are not de-duplicated
        lines.append(f"zolvaxin,1,migraine,5/20/2012,{i},Female,,4,x")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def run(script, *args):
    return subprocess.run([sys.executable, str(ROOT / script), *args], cwd=ROOT, capture_output=True, text=True, timeout=120)


@pytest.mark.parametrize("good,bad,code", [(100, 0, 0), (96, 4, 0), (90, 10, 1)])
def test_uci_exit_code_follows_reject_share(tmp_path, good, bad, code):
    r = run("ucidrugs.py", uci_file(tmp_path / "u.tsv", good, bad), "--out", str(tmp_path / "o"))
    assert r.returncode == code, r.stdout + r.stderr
    assert (tmp_path / "o" / "drugscom" / "raw_docs_uci.jsonl").exists()          # outputs are written either way
    assert ("ATTENTION" in r.stdout) == bool(code)


@pytest.mark.parametrize("good,bad,code", [(100, 0, 0), (96, 4, 0), (90, 10, 1)])
def test_webmd_exit_code_follows_reject_share(tmp_path, good, bad, code):
    r = run("webmddata.py", webmd_file(tmp_path / "w.csv", good, bad), "--out", str(tmp_path / "o"))
    assert r.returncode == code, r.stdout + r.stderr
    assert ("ATTENTION" in r.stdout) == bool(code)


def test_helper_boundaries():
    assert schema.reject_exit_code(95, 5, "x") == 0        # exactly 5% is allowed
    assert schema.reject_exit_code(94, 6, "x") == 1
    assert schema.reject_exit_code(0, 0, "x") == 0


def test_reason_counts_are_buckets_without_values(tmp_path):
    p = tmp_path / "rej.jsonl"
    rows = [{"_errors": ["empty text"]}, {"_errors": ["empty text", "unparsed date: 'SECRETDATE'"]},
            {"_errors": ["post_date out of range: 1850-01-01"]}, {"_errors": ["unknown platform 'SECRETNAME'"]}]
    p.write_text("\n".join(json.dumps(x) for x in rows) + "\nnot json\n\n", encoding="utf-8")
    c = rr.reason_counts(p)
    assert c["empty text"] == 2 and c["unparsed date"] == 1 and c["post_date out of range"] == 1
    assert c["unknown platform"] == 1 and c["(unreadable line)"] == 1
    assert not any("SECRET" in k or "1850" in k for k in c)


def test_reason_counts_missing_file_is_empty(tmp_path):
    assert not rr.reason_counts(tmp_path / "nope.jsonl")
