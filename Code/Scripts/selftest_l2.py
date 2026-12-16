"""
selftest_l2.py  --  proves the L2 chain end to end on SYNTHETIC data (no internet, ~1 minute).

  python selftest_l2.py

It fabricates (a) legacy AERS-format and modern FAERS-format raw files, with multi-version cases that add/drop events,
(b) a tiny Athena vocabulary (RxNorm ingredient/brand, MedDRA PT/LLT/HLT/SOC), runs the real pipeline in a temp folder, and
compares the panel with counts computed independently in plain Python from the generator's own ground truth.
Run it after any edit to the scripts. Passing here does NOT prove the real FDA files parse -- faers_qc.py does that.
"""
import os
import sys
import random
import shutil
import tempfile
import subprocess
import collections

import duckdb

HERE = os.path.dirname(os.path.abspath(__file__))
TMP = tempfile.mkdtemp(prefix="faers_selftest_")
RAW = os.path.join(TMP, "FAERSdata")
NORM = os.path.join(TMP, "Norm")
os.makedirs(RAW)
os.makedirs(NORM)
random.seed(11)
TAB = "\t"
MED = os.environ.get("SELFTEST_MEDDRA", "athena")   # athena | adrecs : which MedDRA hierarchy source to test

# ---------------------------------------------------------------- Athena (tiny)
concepts = [
    # id, name, domain, vocab, class, std, invalid
    (1001, "Atorvastatin", "Drug", "RxNorm", "Ingredient"), (1002, "Metformin", "Drug", "RxNorm", "Ingredient"),
    (1003, "Amlodipine", "Drug", "RxNorm", "Ingredient"), (1004, "Valsartan", "Drug", "RxNorm", "Ingredient"),
    (2001, "Lipitor", "Drug", "RxNorm", "Brand Name"),
    (1005, "Salmeterol", "Drug", "RxNorm", "Ingredient"), (1006, "Adalimumab", "Drug", "RxNorm", "Ingredient"),
    (1007, "Acetaminophen", "Drug", "RxNorm", "Ingredient"), (1101, "Salmeterol xinafoate", "Drug", "RxNorm", "Precise Ingredient"),
    (2002, "Humira", "Drug", "RxNorm", "Brand Name"), (3002, "adalimumab 40 MG Pen Injector [Humira]", "Drug", "RxNorm", "Branded Drug"),
    (3001, "atorvastatin 10 MG Oral Tablet [Lipitor]", "Drug", "RxNorm", "Branded Drug"),
    (5001, "Myalgia", "Condition", "MedDRA", "PT"), (5002, "Rhabdomyolysis", "Condition", "MedDRA", "PT"),
    (5003, "Nausea", "Condition", "MedDRA", "PT"), (7001, "Muscle pain", "Condition", "MedDRA", "LLT"),
    (6001, "Muscle pains", "Condition", "MedDRA", "HLT"), (6002, "Muscle disorders NEC", "Condition", "MedDRA", "HLT"),
    (6003, "Nausea and vomiting symptoms", "Condition", "MedDRA", "HLT"), (6004, "Myalgic conditions", "Condition", "MedDRA", "HLT"),
    (6501, "Musculoskeletal HLGT", "Condition", "MedDRA", "HLGT"), (8001, "Musculoskeletal disorders", "Condition", "MedDRA", "SOC"),
]
if MED == "adrecs":
    concepts = [c for c in concepts if c[3] != "MedDRA"]
with open(os.path.join(NORM, "CONCEPT.csv"), "w") as f:
    f.write(TAB.join(["concept_id", "concept_name", "domain_id", "vocabulary_id", "concept_class_id", "standard_concept",
                      "concept_code", "valid_start_date", "valid_end_date", "invalid_reason"]) + "\n")
    for cid, nm, dom, voc, cls in concepts:
        f.write(TAB.join([str(cid), nm, dom, voc, cls, "S", "x", "19700101", "20991231", ""]) + "\n")
with open(os.path.join(NORM, "CONCEPT_SYNONYM.csv"), "w") as f:
    f.write(TAB.join(["concept_id", "concept_synonym_name", "language_concept_id"]) + "\n")
    f.write(TAB.join(["1001", "atorvastatin calcium", "4180186"]) + "\n")
with open(os.path.join(NORM, "CONCEPT_RELATIONSHIP.csv"), "w") as f:
    f.write(TAB.join(["concept_id_1", "concept_id_2", "relationship_id", "valid_start_date", "valid_end_date", "invalid_reason"]) + "\n")
    f.write(TAB.join(["2001", "3001", "Brand name of", "19700101", "20991231", ""]) + "\n")
    f.write(TAB.join(["2002", "3002", "Brand name of", "19700101", "20991231", ""]) + "\n")
    f.write(TAB.join(["1101", "1005", "Form of", "19700101", "20991231", ""]) + "\n")
with open(os.path.join(NORM, "drug_aliases.csv"), "w") as f:
    f.write("alias,canonical\nparacetamol,acetaminophen\n")
anc = [(1001, 3001, 1, 1), (1006, 3002, 1, 1)]
if MED == "athena":
    anc.append((5001, 7001, 1, 1))
    for pt, hlts in {5001: [6001, 6004], 5002: [6002], 5003: [6003]}.items():
        for h in hlts:
            anc.append((h, pt, 1, 1))
        anc.append((6501, pt, 2, 2))
        anc.append((8001, pt, 3, 3))
with open(os.path.join(NORM, "CONCEPT_ANCESTOR.csv"), "w") as f:
    f.write(TAB.join(["ancestor_concept_id", "descendant_concept_id", "min_levels_of_separation", "max_levels_of_separation"]) + "\n")
    for r in anc:
        f.write(TAB.join(map(str, r)) + "\n")

# ---------------------------------------------------------------- ground truth generator
DRUGNAMES = {   # raw drugname / prod_ai strings -> ingredient id(s)
    "salmeterol xinafoate": [1005], "HUMIRA PEN": [1006], "paracetamol": [1007], "VITAMINS": [0],
    "atorvastatin": [1001], "atorvastatin\x92": [1001], "ATORVASTATIN CALCIUM": [1001], "LIPITOR": [1001], "metformin hcl": [1002],
    "METFORMIN": [1002], "amlodipine": [1003], "VALSARTAN": [1004],
}
if MED == "athena":
    PTS = {"myalgia": 5001, "MUSCLE PAIN": 5001, "rhabdomyolysis": 5002, "nausea": 5003, "NAUSEA": 5003}
else:   # ADReCS: PT keys are official MedDRA codes
    PTS = {"myalgia": 10028411, "MUSCLE PAIN": 10028411, "rhabdomyolysis": 10039020, "nausea": 10028813, "NAUSEA": 10028813}
    import pandas as pd
    os.makedirs(os.path.join(NORM, "adrecs"))
    rows = [
        ("01", "BADD_1", "Musculoskeletal and connective tissue disorders", "Not Available", "10028395"),
        ("01.01", "BADD_2", "Muscle disorders", "Not Available", "10028302"),
        ("01.01.01", "BADD_3", "Muscle pains", "Not Available", "10028309"),
        ("01.01.01.001", "BADD_4", "Myalgia", "Muscle pain; Muscular pain", "10028411"),
        ("01.01.02", "BADD_5", "Myalgic conditions", "Not Available", "10028312"),
        ("01.01.02.001", "BADD_6", "Myalgia", "Muscle pain; Muscular pain", "10028411"),     # second placement of the same PT
        ("01.01.03", "BADD_7", "Muscle disorders NEC", "Not Available", "10028313"),
        ("01.01.03.001", "BADD_8", "Rhabdomyolysis", "Not Available", "10039020"),
        ("02", "BADD_9", "Gastrointestinal disorders", "Not Available", "10017947"),
        ("02.01", "BADD_10", "GI signs and symptoms", "Not Available", "10017977"),
        ("02.01.01", "BADD_11", "Nausea and vomiting symptoms", "Not Available", "10028817"),
        ("02.01.01.001", "BADD_12", "Nausea", "Not Available", "10028813"),
    ]
    pd.DataFrame(rows, columns=["ADRECS_ID", "ADR_ID", "ADR_TERM", "ADR_SYNONYMS", "MEDDRA_CODE"]).to_excel(
        os.path.join(NORM, "adrecs", "ADReCS_ADR_terminology.xlsx"), index=False)
QUARTERS = ["2011Q3", "2011Q4", "2012Q4", "2013Q1", "2013Q2"]   # legacy, legacy, then FAERS; 2012Q1-Q3 deliberately absent
qi = lambda q: int(q[:4]) * 4 + int(q[5]) - 1
versions = []   # dicts
for c in range(1, 241):
    first = random.choice(QUARTERS[:4])
    nv = random.choice([1, 1, 1, 2, 2, 3])
    qs = sorted(random.sample([q for q in QUARTERS if q >= first], min(nv, len([q for q in QUARTERS if q >= first]))))
    drug = random.choice(["salmeterol xinafoate", "HUMIRA PEN", "paracetamol", "VITAMINS", "atorvastatin", "atorvastatin\x92", "ATORVASTATIN CALCIUM", "LIPITOR", "metformin hcl", "METFORMIN", "amlodipine", "VALSARTAN"])
    pts = random.sample(list(PTS), random.choice([1, 2]))
    sex = random.choice(["M", "F", "F"])
    for v, q in enumerate(qs, 1):
        legacy = q < "2012Q4"
        pts_v = list(pts)
        if v >= 2 and random.random() < 0.4:
            pts_v = [random.choice(list(PTS))]          # content changes between versions
        versions.append(dict(case=c, ver=v, q=q, legacy=legacy, drug=drug, pts=pts_v, sex=sex,
                             role=random.choice(["PS", "PS", "SS"]), fda="%s%02d15" % (q[:4], int(q[5]) * 3 - 1)))

EV = lambda v: "2011%02d%02d" % (1 + v["case"] % 12, 1 + v["case"] % 28)
# ---------------------------------------------------------------- write raw files
byq = collections.defaultdict(list)
for i, v in enumerate(versions):
    v["pid"] = str(9000000 + i) if v["legacy"] else "%d%d" % (v["case"] + 100000, v["ver"])
    byq[v["q"]].append(v)
for q, vs in byq.items():
    yy, n = q[2:4], q[5]
    legacy = vs[0]["legacy"]
    w = lambda t, lines: open(os.path.join(RAW, "%s%sQ%s.%s" % (t, yy, n, "TXT" if legacy else "txt")), "w", encoding="latin-1").write("\n".join(lines) + "\n")
    # NB the downloader normalises names to .txt; mimic that
    def wr(t, header, rows):
        with open(os.path.join(RAW, "%s%sQ%s.txt" % (t, yy, n)), "w", encoding="latin-1") as f:
            f.write("$".join(header) + "\n" + "\n".join("$".join(r) for r in rows) + "\n")
    if legacy:
        wr("DEMO", "ISR$CASE$I_F_COD$FOLL_SEQ$IMAGE$EVENT_DT$MFR_DT$FDA_DT$REPT_COD$MFR_NUM$MFR_SNDR$AGE$AGE_COD$GNDR_COD$E_SUB$WT$WT_COD$REPT_DT$OCCP_COD$DEATH_DT$TO_MFR$CONFID$REPORTER_COUNTRY".split("$"),
           [[v["pid"], str(v["case"]), "I", str(v["ver"]), "", EV(v), "", v["fda"], "EXP", "", "", str(30 + v["case"] % 50), "YR", v["sex"], "Y", "70", "KG", "", "MD", "", "", "N", "UNITED STATES"] for v in vs])
        wr("DRUG", "ISR$DRUG_SEQ$ROLE_COD$DRUGNAME$VAL_VBM$ROUTE$DOSE_VBM$DECHAL$RECHAL$LOT_NUM$EXP_DT$NDA_NUM".split("$"),
           [[v["pid"], "1", v["role"], v["drug"].upper(), "1", "ORAL", "", "U", "U", "", "", ""] for v in vs] +
           [[v["pid"], "2", "C", "ASPIRIN", "1", "ORAL", "", "U", "U", "", "", ""] for v in vs])
        wr("REAC", ["ISR", "PT"], [[v["pid"], p.upper()] for v in vs for p in v["pts"]])
        wr("OUTC", ["ISR", "OUTC_COD"], [[v["pid"], "HO"] for v in vs if v["case"] % 3 == 0])
        wr("THER", "ISR$DRUG_SEQ$START_DT$END_DT$DUR$DUR_COD".split("$"), [[v["pid"], "1", v["fda"][:4] + "0101", "", "10", "DAY"] for v in vs])
        wr("INDI", ["ISR", "DRUG_SEQ", "INDI_PT"], [[v["pid"], "1", "Hypercholesterolaemia"] for v in vs])
    else:
        wr("DEMO", "primaryid$caseid$caseversion$i_f_code$event_dt$mfr_dt$init_fda_dt$fda_dt$rept_cod$auth_num$mfr_num$mfr_sndr$lit_ref$age$age_cod$age_grp$sex$e_sub$wt$wt_cod$rept_dt$to_mfr$occp_cod$reporter_country$occr_country".split("$"),
           [[v["pid"], str(v["case"]), str(v["ver"]), "I", EV(v), "", v["fda"], v["fda"], "EXP", "", "", "", "", str(30 + v["case"] % 50), "YR", "", v["sex"], "Y", "70", "KG", "", "", "MD", "US", "US"] for v in vs])
        wr("DRUG", "primaryid$caseid$drug_seq$role_cod$drugname$prod_ai$val_vbm$route$dose_vbm$cum_dose_chr$cum_dose_unit$dechal$rechal$lot_num$exp_dt$nda_num$dose_amt$dose_unit$dose_form$dose_freq".split("$"),
           [[v["pid"], str(v["case"]), "1", v["role"], v["drug"].upper(), v["drug"].upper() if v["drug"] != "LIPITOR" else "", "1", "ORAL", "", "", "", "U", "U", "", "", "", "", "", "", ""] for v in vs] +
           [[v["pid"], str(v["case"]), "2", "C", "ASPIRIN", "ASPIRIN", "1", "ORAL", "", "", "", "U", "U", "", "", "", "", "", "", ""] for v in vs])
        wr("REAC", ["primaryid", "caseid", "pt", "drug_rec_act"], [[v["pid"], str(v["case"]), p, ""] for v in vs for p in v["pts"]])
        wr("OUTC", ["primaryid", "caseid", "outc_cod"], [[v["pid"], str(v["case"]), "HO"] for v in vs if v["case"] % 3 == 0])
        wr("THER", ["primaryid", "caseid", "dsg_drug_seq", "start_dt", "end_dt", "dur", "dur_cod"], [[v["pid"], str(v["case"]), "1", v["fda"][:4] + "0101", "", "10", "DAY"] for v in vs])
        wr("INDI", ["primaryid", "caseid", "indi_drug_seq", "indi_pt"], [[v["pid"], str(v["case"]), "1", "Hypercholesterolaemia"] for v in vs])

# ---------------------------------------------------------------- run the real pipeline
env = dict(os.environ, FAERS_HOME=TMP, FAERS_MEM="2GB", FAERS_THREADS="2")
for roles in ("PS", "PS,SS"):
    env["FAERS_ROLES"] = roles
    cmd = [sys.executable, os.path.join(HERE, "data_pipeline_run.py"), "--skip-download"]
    if roles == "PS,SS":
        cmd += ["--from", "filter_prim_sus.py"]
    print("\n######## RUN roles=%s ########" % roles)
    rc = subprocess.run(cmd, env=env, cwd=TMP).returncode
    print("exit code:", rc)
    # QC exits 1 on FAIL; WARN (e.g. the deliberate quarter gap) is expected here
    if rc != 0:
        print("PIPELINE FAILED"); sys.exit(1)

# ---------------------------------------------------------------- independent ground truth
def expected(role_set, stratum_fn, drug_id, pt_id, link=False):
    out = {}
    cases = collections.defaultdict(list)
    for v in versions:
        cases[v["case"] if link else (v["legacy"], v["case"])].append(v)
    for t in range(qi("2011Q3"), qi("2013Q2") + 1):
        N = nd = npt = a = 0
        for c, vs in cases.items():
            cur = [v for v in vs if qi(v["q"]) <= t]
            if not cur:
                continue
            v = max(cur, key=lambda x: ((0 if x["legacy"] else 1), x["ver"]))
            if v["role"] not in role_set:
                continue            # universe requires a drug in the chosen roles (aspirin is concomitant)
            st = stratum_fn(v)
            if st is None:
                continue
            ids = DRUGNAMES[v["drug"]]
            ptids = {PTS[p] for p in v["pts"]}
            out.setdefault(st, {}).setdefault(t, [0, 0, 0, 0])
            out[st][t][3] += 1                    # N
            if drug_id in ids:
                out[st][t][1] += 1                # nd
            if pt_id in ptids:
                out[st][t][2] += 1                # np
            if drug_id in ids and pt_id in ptids:
                out[st][t][0] += 1                # a
    return out

con = duckdb.connect()
ok = True
for roles, rs in (("PS", {"PS"}), ("PS_SS", {"PS", "SS"})):
    for stype, fn in (("all", lambda v: "all"), ("sex", lambda v: v["sex"])):
        f = os.path.join(TMP, "FAERSpanel", "panel_%s_%s.parquet" % (roles, stype)).replace("\\", "/")
        got = {(r[0], r[1]): r[2:] for r in con.execute(
            "select stratum, qidx, a,b,c,d from read_parquet('%s') where drug_key='1001' and pt_key='%d'" % (f, PTS["myalgia"])).fetchall()}
        exp = expected(rs, fn, 1001, PTS["myalgia"])
        n_checked = 0
        for st, per in exp.items():
            for t, (a, nd, npt, N) in per.items():
                if a < 3:
                    assert (st, t) not in got, "row below min a present"
                    continue
                want = (a, nd - a, npt - a, N - nd - npt + a)
                have = tuple(got.get((st, t), ()))
                if want != have:
                    ok = False
                    print("MISMATCH roles=%s stratum=%s/%s q=%d want=%s have=%s" % (roles, stype, st, t, want, have))
                n_checked += 1
        print("roles=%-5s strata=%-4s atorvastatin x myalgia: %d cells match ground truth" % (roles, stype, n_checked))
        if n_checked == 0:
            ok = False
            print("  (no cells with a>=3 -- generator too sparse)")

# ---- linked-eras variant: same case number in both eras = same case
env["FAERS_ROLES"] = "PS"
env["FAERS_LINK_ERAS"] = "1"
print("\n######## RUN linked eras ########")
rc = subprocess.run([sys.executable, os.path.join(HERE, "data_pipeline_run.py"), "--skip-download", "--from", "deduplicate.py"], env=env, cwd=TMP, stdout=subprocess.DEVNULL).returncode
print("exit code:", rc)
f = os.path.join(TMP, "FAERSpanel", "panel_PS_all.parquet").replace("\\", "/")
got = {(r[0], r[1]): r[2:] for r in con.execute("select stratum, qidx, a,b,c,d from read_parquet('%s') where drug_key='1001' and pt_key='%d'" % (f, PTS["myalgia"])).fetchall()}
exp = expected({"PS"}, lambda v: "all", 1001, PTS["myalgia"], link=True)
n = 0
for st, per in exp.items():
    for t, (a, nd, npt, N) in per.items():
        if a >= 3:
            n += 1
            if tuple(got.get((st, t), ())) != (a, nd - a, npt - a, N - nd - npt + a):
                ok = False
                print("MISMATCH linked q=%d want=%s have=%s" % (t, (a, nd - a, npt - a, N - nd - npt + a), got.get((st, t))))
print("linked eras: %d cells match ground truth" % n)

dbc = duckdb.connect(os.path.join(TMP, "FAERSdb", "faers.duckdb"), read_only=True)
print("\nMedDRA source used:", dbc.execute("select source from meta_meddra").fetchone()[0])
print("PT->HLT rows for myalgia:", dbc.execute("select hlt_name from pt_hlt where pt_key='%d' order by 1" % PTS["myalgia"]).fetchall())
print("PT->SOC rows for myalgia:", dbc.execute("select soc_name from pt_soc where pt_key='%d' order by 1" % PTS["myalgia"]).fetchall())
print("drug_xref sample:", dbc.execute("select drugname, prod_ai, drug_name, match_type from drug_xref where drugname in ('lipitor','atorvastatin calcium') limit 4").fetchall())
print("PT xref match types:", dbc.execute("select match_type, sum(n) from pt_xref group by 1").fetchall())
chk = {"salmeterol xinafoate": ("1005", "precise"), "humira pen": ("1006", "brand"), "paracetamol": ("1007", None),
       "vitamins": ("X:vitamins", "nonspecific"), "atorvastatin calcium": ("1001", None)}
for dn, (key, mt) in chk.items():
    r = dbc.execute("select drug_key, match_type from drug_xref where drugname=?", [dn]).fetchall()
    good = any(k == key and (mt is None or m.startswith(mt)) for k, m in r)
    print("normalisation check %-22s -> %s %s" % (dn, r[:2], "OK" if good else "WRONG"))
    ok = ok and good
print("\nSELFTEST", "PASSED" if ok else "FAILED", " (temp folder: %s)" % TMP)
sys.exit(0 if ok else 1)
