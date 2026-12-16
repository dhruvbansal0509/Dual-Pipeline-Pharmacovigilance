"""v4 tests (offline, synthetic): unit naming, merge dedupe, eligibility + freeze, enrich, interface validators."""
import csv, json, os, shutil, sys, tempfile
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ["PV_SALT"] = "t"
os.environ.setdefault("PV_USER_AGENT", "pv-tests (contact: test@example.org)")   # live-request guard needs a real-looking contact
import panel, merge, eligibility, enrich, validate_interface as vi
from schema import STRUCTURED_COLUMNS, PANEL_COLUMNS

def _write(path, cols, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, restval=""); w.writeheader(); w.writerows(rows)

def test_panel_unit_reports_users_mixed():
    d = tempfile.mkdtemp(); sp = Path(d) / "s.csv"
    cols = ["primaryid", "caseid", "id_basis", "role_cod", "drugname", "generic_name", "pt", "quarter", "is_ade_report", "platform", "vader_compound"]
    base = dict(role_cod=0, drugname="x", generic_name="", pt="nausea", quarter="2011Q1", is_ade_report=1, vader_compound="")
    rows = [dict(base, primaryid="uci1", caseid="uci1", id_basis="report", platform="drugscom"),
            dict(base, primaryid="uci2", caseid="uci2", id_basis="report", platform="drugscom"),
            dict(base, primaryid="f1", caseid="hashA", id_basis="user", platform="forum"),
            dict(base, primaryid="f2", caseid="hashB", id_basis="user", platform="forum")]
    _write(sp, cols, rows)
    assert PANEL_COLUMNS[-2:] == ["report_share_a", "unit"]
    got = lambda **k: list(csv.DictReader(open(panel.build(str(sp), str(Path(d) / "p.csv"), **k))))[0]
    assert (got(platforms={"drugscom"})["unit"], got(platforms={"drugscom"})["report_share_a"]) == ("reports", "1.0")
    assert got(platforms={"forum"})["unit"] == "users"
    m = got(); assert m["unit"] == "mixed" and m["report_share_a"] == "0.5" and m["a"] == "4"
    cov = list(csv.DictReader(open(panel.coverage(str(sp), str(Path(d) / "c.csv")))))
    by = {r["platform"]: r for r in cov}
    assert by["drugscom"]["n_ade_reports"] == "2" and by["drugscom"]["n_ade_users"] == "0" and by["forum"]["n_ade_users"] == "2"

def test_merge_dedupe():
    d = tempfile.mkdtemp(); long_ = "Heart racing since taking it and I could not sleep for days."
    mk = lambda i, plat, text, date="2012-05-20", drug="Celexa": dict(doc_id=f"{plat}:{i}", platform=plat, text=text, drug_hint=drug, post_date=date)
    A = [mk("1", "drugscom", long_), mk("2", "drugscom", "Works great"), mk("1", "drugscom", "dup id")]
    B = [mk("9", "webmd", "  " + long_.upper() + "  "),            # same text/drug/date -> dropped
         mk("10", "webmd", "Works great"),                          # short -> kept
         mk("11", "webmd", long_, date="2013-01-01"),               # different date -> kept, counted
         mk("12", "webmd", long_, drug="Zoloft")]                   # different drug -> kept
    pa, pb = Path(d) / "a.jsonl", Path(d) / "b.jsonl"
    pa.write_text("\n".join(json.dumps(x) for x in A) + "\ntorn{"); pb.write_text("\n".join(json.dumps(x) for x in B))
    out = merge.merge([pa, pb], Path(d) / "m.jsonl")
    ids = [json.loads(l)["doc_id"] for l in open(out)]
    assert ids == ["drugscom:1", "drugscom:2", "webmd:10", "webmd:11", "webmd:12"], ids
    rep = json.load(open(str(out) + ".report.json"))
    assert rep["dropped_same_doc_id"] == 1 and rep["dropped_same_text_drug_date"] == 1 and rep["same_text_drug_different_date_kept"] == 1

def _structured(d):
    cols = ["primaryid", "platform", "quarter", "drugname", "generic_name"]
    rows = []
    for y in range(2010, 2015):
        for q in range(1, 5):
            for i in range(120): rows.append(dict(primaryid=f"w{y}{q}-{i}", platform="webmd", quarter=f"{y}Q{q}", drugname="x"))
    rows += [dict(primaryid=f"y{i}", platform="webmd", quarter="2012Q1", drugname="y") for i in range(5)]   # y: thin
    p = Path(d) / "s.csv"; _write(p, cols, rows); return p

def test_eligibility_reasons_freeze_and_guards():
    d = tempfile.mkdtemp(); s = _structured(d)
    cfgp = Path(d) / "cfg.json"; shutil.copy(eligibility.DEFAULT_CFG, cfgp)
    _c = json.loads(cfgp.read_text()); _c["frozen"] = False; _c.pop("frozen_at", None); cfgp.write_text(json.dumps(_c))   # the real config is already frozen; this temp copy must start unfrozen
    acts = Path(d) / "a.csv"
    _write(acts, ["action_id", "drug", "action_date"],
           [dict(action_id="a1", drug="x", action_date="2013-05-01"), dict(action_id="a2", drug="x", action_date="2010-02-01"),
            dict(action_id="a3", drug="x", action_date="2016-01-01"), dict(action_id="a4", drug="y", action_date="2013-05-01"),
            dict(action_id="a5", drug="zzz", action_date="2013-05-01"), dict(action_id="a6", drug="x", action_date="not-a-date")])
    try: eligibility.run(str(s), str(acts), str(Path(d) / "e.csv"), str(cfgp)); raise AssertionError("ran without freeze")
    except SystemExit: pass
    eligibility.freeze(str(cfgp))
    out = eligibility.run(str(s), str(acts), str(Path(d) / "e.csv"), str(cfgp))
    got = {r["action_id"]: (r["eligible"], r["reason"]) for r in csv.DictReader(open(out))}
    assert got == {"a1": ("1", ""), "a2": ("0", "before_pre_window"), "a3": ("0", "after_coverage"), "a4": ("0", "low_drug_volume"),
                   "a5": ("0", "no_drug_in_data"), "a6": ("0", "bad_action_date")}, got
    summ = json.load(open(str(out) + ".summary.json")); assert summ["windows"]["webmd"] == "2010Q1..2014Q4" and summ["warnings"]
    c = json.loads(cfgp.read_text()); c["min_pre_action_quarters"] = 1; cfgp.write_text(json.dumps(c))     # edit after freeze
    try: eligibility.run(str(s), str(acts), str(Path(d) / "e2.csv"), str(cfgp)); raise AssertionError("edit not detected")
    except SystemExit as e: assert "edited" in str(e)
    bad = Path(d) / "bad.csv"; _write(bad, ["action_id", "drug", "action_date", "faers_flag_date"], [dict(action_id="1", drug="x", action_date="2013-01-01")])
    try: eligibility.read_actions(bad); raise AssertionError("outcome column accepted")
    except SystemExit: pass
    c = json.loads(eligibility.DEFAULT_CFG.read_text()); c["min_drug_docs_pre_action"] = 5
    try: eligibility.check_cfg(c); raise AssertionError("K drift accepted")
    except ValueError: pass

def test_windows_gap_breaks_run():
    cov = {("p", q): 150 for q in range(8040, 8044)} | {("p", 8044): 10} | {("p", q): 150 for q in range(8045, 8052)}
    assert eligibility.windows(cov, 100)["p"] == (8045, 8051)

def test_enrich_and_g5():
    d = tempfile.mkdtemp(); s = Path(d) / "s.csv"
    _write(s, list(STRUCTURED_COLUMNS), [dict(primaryid="p1", drugname="celexa", pt="nausea"), dict(primaryid="p2", drugname="unknowndrug", pt="odd thing"),
                                         dict(primaryid="p3", drugname="citalopram", pt="")])
    (Path(d) / "lex.csv").write_text("variant,generic,drug_id\ncelexa,citalopram,D1\n"); (Path(d) / "pt.csv").write_text("pt,pt_id,hlt,hlt_id\nnausea,P1,nausea and vomiting symptoms,H1\n")
    out = enrich.enrich(str(s), Path(d) / "lex.csv", Path(d) / "pt.csv", str(Path(d) / "o.csv"), min_match=0.4)
    r = {x["primaryid"]: x for x in csv.DictReader(open(out))}
    assert (r["p1"]["generic_name"], r["p1"]["drug_id"], r["p1"]["pt_id"], r["p1"]["hlt"], r["p1"]["hlt_id"]) == ("citalopram", "D1", "P1", "nausea and vomiting symptoms", "H1")
    assert r["p2"]["drug_id"] == "" and r["p3"]["drug_id"] == "D1"            # generic maps to itself
    rep = json.load(open(str(out) + ".report.json")); assert rep["G5"] == "PASS" and rep["event_rows_with_hlt_share"] == 0.5
    assert json.load(open(str(enrich.enrich(str(s), Path(d) / "lex.csv", Path(d) / "pt.csv", str(Path(d) / "o2.csv"), 0.8)) + ".report.json"))["G5"].startswith("FALLBACK")

def test_validators():
    d = Path(tempfile.mkdtemp())
    (d / "pt.csv").write_text("pt,pt_id,hlt,hlt_id\nnausea,1,a,1\nnausea,1,b,2\n"); assert any(l == "ERROR" for l, _ in vi.check("pt_hlt", d / "pt.csv"))
    (d / "pt2.csv").write_text("pt,pt_id,hlt,hlt_id,is_primary\nnausea,1,a,1,1\nnausea,1,b,2,0\n"); assert not any(l == "ERROR" for l, _ in vi.check("pt_hlt", d / "pt2.csv"))
    (d / "a.csv").write_text("action_id,drug,hlt,action_date\n1,x,h,2013-02-30\n"); assert any("ISO" in t for l, t in vi.check("actions", d / "a.csv"))
    (d / "f.csv").write_text("arm,drug,hlt,first_flag_quarter\nsocial,x,h,2013Q2\nsocial,x,h,2013Q3\n"); assert any("more than one row" in t for l, t in vi.check("flags", d / "f.csv"))
    (d / "m.csv").write_text("primaryid,caseid,age,sex,role_cod,drugname,pt,drug_id,pt_id,hlt\n1,1,25,0,0,x,Nausea,1,1,h\n")
    msgs = [t for l, t in vi.check("faers_merged", d / "m.csv") if l == "ERROR"]
    assert any("caseversion" in t for t in msgs) and any("age" in t for t in msgs) and any("pt must be lowercase" in t for t in msgs), msgs
    (d / "l.csv").write_text("variant,generic,drug_id\ncelexa,citalopram,1\ncelexa,escitalopram,2\n"); assert any("two generics" in t for l, t in vi.check("drug_lexicon", d / "l.csv"))

def test_nlp_only_platforms_never_reach_signal_side():
    d = tempfile.mkdtemp(); sp = Path(d) / "s.csv"
    cols = ["primaryid", "caseid", "id_basis", "role_cod", "drugname", "generic_name", "pt", "quarter", "is_ade_report", "platform", "vader_compound"]
    base = dict(role_cod=0, drugname="x", pt="nausea", quarter="2011Q1", is_ade_report=1, id_basis="report")
    _write(sp, cols, [dict(base, primaryid="c1", caseid="c1", platform="cadec"), dict(base, primaryid="w1", caseid="w1", platform="webmd")])
    r = list(csv.DictReader(open(panel.build(str(sp), str(Path(d) / "p.csv")))))
    assert r[0]["a"] == "1" and r[0]["platform_mix"] == "webmd:1"
    assert {x["platform"] for x in csv.DictReader(open(panel.coverage(str(sp), str(Path(d) / "c.csv"))))} == {"webmd"}
    cov, _ = eligibility.scan(str(sp)); assert {p for p, _ in cov} == {"webmd"}

def test_user_agent_guard():
    import base, tempfile as tf
    old = base.USER_AGENT
    try:
        base.USER_AGENT = "x (contact: SET_EMAIL_HERE)"
        s = base.PoliteSession(Path(tf.mkdtemp()))
        try: s.get("https://example.org/x"); raise AssertionError("request allowed with placeholder UA")
        except PermissionError as e: assert "PV_USER_AGENT" in str(e)
    finally:
        base.USER_AGENT = old

if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"): f(); print("ok", n)
