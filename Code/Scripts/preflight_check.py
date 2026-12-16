"""
preflight_check.py  --  READ-ONLY health check of your setup before the FAERS L2 pipeline is run.

Run from the project folder (the one that contains Norm\\ and Scripts\\), with the venv active:

    python Scripts\\preflight_check.py             # fast (about 1 minute)
    python Scripts\\preflight_check.py --deep      # also validates the brand -> ingredient mapping (about 3-5 minutes)
    python Scripts\\preflight_check.py --no-net    # skip the FDA website check

It changes nothing except a temporary folder FAERSdb\\_preflight_tmp (deleted at the end), and writes
preflight_report.txt next to Norm\\. Every line is [PASS] / [WARN] / [FAIL] / [INFO].
Send me the console text (or preflight_report.txt).
"""
import os
import re
import sys
import csv
import glob
import shutil
import argparse
import importlib
import importlib.metadata as md

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
HOME = os.environ.get("FAERS_HOME", os.getcwd())
NORM = os.path.join(HOME, "Norm")
TAB = "\t"

LINES = []
COUNTS = {"PASS": 0, "WARN": 0, "FAIL": 0, "INFO": 0}


def out(s=""):
    print(s)
    LINES.append(s)


def rec(status, msg):
    COUNTS[status] += 1
    out("[%s] %s" % (status, msg))


def section(title):
    out("")
    out("== %s ==" % title)


def sqlp(p):
    return str(p).replace("\\", "/").replace("'", "''")


def guarded(fn):
    def wrap(*a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:  # noqa
            rec("FAIL", "%s crashed: %s: %s" % (fn.__name__, type(e).__name__, str(e)[:300]))
    wrap.__name__ = fn.__name__
    return wrap


def count_lines(path):
    n = 0
    with open(path, "rb") as f:
        for _ in f:
            n += 1
    return n


def tsv_header(path):
    with open(path, "r", encoding="utf-8", errors="replace") as f:
        return [c.strip().lower() for c in f.readline().rstrip("\r\n").split(TAB)]


def total_ram_gb():
    try:
        import psutil
        return psutil.virtual_memory().total / 2 ** 30
    except Exception:  # noqa
        pass
    if os.name == "nt":
        import ctypes

        class MS(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("sullAvailExtendedVirtual", ctypes.c_ulonglong)]
        ms = MS()
        ms.dwLength = ctypes.sizeof(ms)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms))
        return ms.ullTotalPhys / 2 ** 30
    try:
        return os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") / 2 ** 30
    except Exception:  # noqa
        return None


# ============================================================================ 1 environment
@guarded
def check_environment():
    section("1. Python environment")
    rec("INFO", "python %s | %s" % (sys.version.split()[0], sys.executable))
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    if in_venv and ".DDA3" in sys.prefix:
        rec("PASS", "running inside the .DDA3 virtual environment")
    elif in_venv:
        rec("WARN", "running inside a venv, but not .DDA3: %s" % sys.prefix)
    else:
        rec("FAIL", "NOT inside the venv (this looks like conda base / system Python). Run  .\\.DDA3\\Scripts\\Activate.ps1  and retry")
    if sys.version_info < (3, 9):
        rec("FAIL", "Python 3.9+ is needed")

    need = [("duckdb", "duckdb"), ("pandas", "pandas"), ("rapidfuzz", "rapidfuzz"), ("requests", "requests"),
            ("bs4", "beautifulsoup4"), ("tqdm", "tqdm"), ("openpyxl", "openpyxl")]
    optional = [("lxml", "lxml")]
    missing = []
    for imp, dist in need + optional:
        try:
            importlib.import_module(imp)
            try:
                ver = md.version(dist)
            except Exception:  # noqa
                ver = "?"
            if imp == "duckdb":
                major_minor = tuple(int(x) for x in re.findall(r"\d+", ver)[:2]) if ver != "?" else (0, 0)
                if major_minor < (1, 2):
                    rec("FAIL", "duckdb %s is too old (need >= 1.2): pip install -U duckdb" % ver)
                    continue
            rec("PASS", "%s %s" % (dist, ver))
        except Exception:  # noqa
            if (imp, dist) in need:
                rec("FAIL", "%s not installed" % dist)
                missing.append(dist)
            else:
                rec("WARN", "%s not installed (optional; the downloader falls back to another HTML parser)" % dist)
    if missing:
        rec("INFO", "fix with:  pip install -r Scripts\\requirements.txt")


@guarded
def check_duckdb_reader():
    section("2. DuckDB can read FAERS-style files on this machine")
    try:
        import duckdb
    except Exception:  # noqa
        rec("FAIL", "duckdb missing, cannot test the reader")
        return
    tmp = os.path.join(HOME, "FAERSdb", "_preflight_tmp")
    os.makedirs(tmp, exist_ok=True)
    try:
        f = os.path.join(tmp, "t.txt")
        o = os.path.join(tmp, "t.parquet")
        # \xe9 = e-acute, \x92 = Windows-1252 curly quote (the byte that broke the first real run)
        with open(f, "wb") as fh:
            fh.write(b"isr$case$pt\n1$A$caf\xe9\n2$B$it\x92s\n3$C$x$extra\n4$D$ok$\n")
        con = duckdb.connect()
        try:
            con.execute(f"select * from read_csv('{sqlp(f)}', delim='$', quote='', escape='', header=true, all_varchar=true, encoding='latin-1')").fetchall()
            rec("INFO", "DuckDB's own latin-1 reader accepted the 0x92 byte on this machine")
        except Exception as e:  # noqa
            rec("INFO", "DuckDB's latin-1 reader rejects 0x80-0x9F bytes (%s) -> the pipeline transcodes cp1252 -> UTF-8 first" % str(e).split("\n")[0][:60])
        from quarter_tag import to_utf8
        u = os.path.join(tmp, "t_utf8.txt")
        to_utf8(f, u)
        con.execute(f"""COPY (SELECT NULLIF(trim("isr"),'') AS id, NULLIF(trim("pt"),'') AS pt
                         FROM read_csv('{sqlp(u)}', delim='$', quote='', escape='', header=true,
                                       names=['isr','case','pt'], all_varchar=true,
                                       null_padding=true, ignore_errors=true))
                      TO '{sqlp(o)}' (FORMAT PARQUET, COMPRESSION ZSTD)""")
        rows = con.execute(f"select id, pt from read_parquet('{sqlp(o)}') order by id").fetchall()
        ok = len(rows) == 4 and rows[0][1] == "caf\u00e9" and rows[1][1] == "it\u2019s"
        rec("PASS" if ok else "FAIL", "cp1252 transcode + '$' delimiter + ragged rows + parquet/ZSTD (path with spaces ok: %s) -> %d rows" % (
            "yes" if " " in HOME else "n/a", len(rows)))
        if not ok:
            rec("INFO", "rows read: %s" % rows)
        con.close()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ============================================================================ 3 layout
@guarded
def check_layout():
    section("3. Folder layout, scripts and machine")
    rec("INFO", "project folder (FAERS_HOME / current directory): %s" % HOME)
    rec("INFO", "scripts folder: %s" % HERE)
    if os.path.isdir(NORM):
        rec("PASS", "Norm\\ found in the project folder")
    else:
        parent = os.path.dirname(HOME)
        hint = " -- Norm\\ exists one level up (%s): run from there, e.g.  cd \"%s\"" % (parent, parent) if os.path.isdir(os.path.join(parent, "Norm")) else ""
        rec("FAIL", "Norm\\ NOT found under %s%s" % (HOME, hint))

    required = ["faers_config.py", "faersDownloader.py", "quarter_tag.py", "deduplicate.py", "faersPreprocess.py",
                "faersDrugNormalize.py", "faersReactionNormalize.py", "faersDataMerge.py", "filter_prim_sus.py",
                "faersPanel.py", "faers_qc.py", "data_pipeline_run.py", "selftest_l2.py", "requirements.txt"]
    markers = {
        "faers_config.py": ["MEDDRA_SOURCE", "LINK_ERAS"],
        "faersReactionNormalize.py": ["build_from_adrecs"],
        "faers_qc.py": ["meta_meddra", "LINK_ERAS"],
        "quarter_tag.py": ["dsg_drug_seq"],
        "deduplicate.py": ["caseid_raw"],
        "faersPanel.py": ["pairs_rid"],
        "faersDownloader.py": ["FIRST_QUARTER"],
        "faersDrugNormalize.py": ["FUZZY_MIN_COUNT"],
        "requirements.txt": ["openpyxl"],
        "selftest_l2.py": ["SELFTEST_MEDDRA"],
    }
    absent = [f for f in required if not os.path.exists(os.path.join(HERE, f))]
    if absent:
        rec("FAIL", "script files missing in %s: %s" % (HERE, absent))
    else:
        rec("PASS", "all %d script files present" % len(required))
    stale = []
    for f, keys in markers.items():
        p = os.path.join(HERE, f)
        if os.path.exists(p):
            txt = open(p, encoding="utf-8", errors="replace").read()
            if not all(k in txt for k in keys):
                stale.append(f)
    if stale:
        rec("FAIL", "OLD versions of: %s -- replace them with the latest files from the chat (the ADReCS/era-link versions)" % stale)
    elif not absent:
        rec("PASS", "script versions look current (ADReCS loader, as-of dedup, THER/INDI aliases present)")

    gi = os.path.join(HOME, ".gitignore")
    if os.path.exists(gi):
        txt = open(gi, encoding="utf-8", errors="replace").read()
        miss = [k for k in ("Norm/", "FAERSdata/", "FAERSstage/", "FAERSdb/", "FAERSpanel/", ".DDA3/") if k not in txt]
        rec("PASS" if not miss else "WARN", ".gitignore covers data folders%s" % ("" if not miss else " -- missing lines: %s" % miss))
    else:
        rec("WARN", ".gitignore not found in %s" % HOME)

    gb = shutil.disk_usage(HOME).free / 2 ** 30
    rec("PASS" if gb >= 60 else ("WARN" if gb >= 30 else "FAIL"),
        "free disk space on this drive: %.0f GB (rough need: 60+ GB for raw files, parquet, database and panel -- an estimate)" % gb)
    ram = total_ram_gb()
    if ram is None:
        rec("INFO", "could not read RAM size")
    else:
        rec("PASS" if ram >= 12 else ("WARN" if ram >= 8 else "FAIL"),
            "RAM: %.1f GB. If a step runs out of memory set  $env:FAERS_MEM=\"%dGB\"  (about half of RAM)" % (ram, max(2, int(ram / 2))))
    if "onedrive" in HOME.lower() or "dropbox" in HOME.lower() or "google drive" in HOME.lower():
        rec("WARN", "project folder looks cloud-synced; syncing multi-GB files slows everything. Move it outside OneDrive/Dropbox")
    envs = {k: v for k, v in os.environ.items() if k.startswith("FAERS_")}
    rec("INFO", "FAERS_* environment variables set: %s" % (envs or "none (defaults: roles=PS, min a=3, strata=all,sex,age,region)"))


# ============================================================================ 4 athena
@guarded
def check_athena(deep):
    section("4. Athena vocabulary files (Norm\\)")
    needed = {
        "CONCEPT.csv": ["concept_id", "concept_name", "domain_id", "vocabulary_id", "concept_class_id", "standard_concept", "invalid_reason"],
        "CONCEPT_SYNONYM.csv": ["concept_id", "concept_synonym_name", "language_concept_id"],
        "CONCEPT_RELATIONSHIP.csv": ["concept_id_1", "concept_id_2", "relationship_id"],
        "CONCEPT_ANCESTOR.csv": ["ancestor_concept_id", "descendant_concept_id", "min_levels_of_separation"],
        "VOCABULARY.csv": ["vocabulary_id", "vocabulary_name"],
    }
    for fn, cols in needed.items():
        p = os.path.join(NORM, fn)
        if not os.path.exists(p):
            rec("FAIL", "%s missing" % fn)
            continue
        hdr = tsv_header(p)
        miss = [c for c in cols if c not in hdr]
        rec("PASS" if not miss else "FAIL", "%s  %.0f MB  tab-delimited header ok%s" % (
            fn, os.path.getsize(p) / 2 ** 20, "" if not miss else " -- MISSING columns %s (found %s)" % (miss, hdr[:8])))

    vp = os.path.join(NORM, "VOCABULARY.csv")
    if os.path.exists(vp):
        with open(vp, encoding="utf-8", errors="replace", newline="") as f:
            rd = csv.reader(f, delimiter=TAB, quoting=csv.QUOTE_NONE)
            hdr = next(rd)
            ids = [r[0] for r in rd if r]
        has = lambda v: v in ids
        rec("PASS" if has("RxNorm") else "FAIL", "VOCABULARY.csv lists RxNorm: %s" % has("RxNorm"))
        rec("PASS" if has("RxNorm Extension") else "WARN", "VOCABULARY.csv lists RxNorm Extension: %s" % has("RxNorm Extension"))
        rec("INFO", "VOCABULARY.csv lists MedDRA: %s  (%d vocabularies in total)" % (has("MedDRA"), len(ids)))

    try:
        import duckdb
    except Exception:  # noqa
        rec("FAIL", "duckdb missing; cannot inspect CONCEPT.csv")
        return
    cp = os.path.join(NORM, "CONCEPT.csv")
    if not os.path.exists(cp):
        return
    con = duckdb.connect()
    mem = os.environ.get("FAERS_MEM", "4GB")
    con.execute("PRAGMA memory_limit='%s'" % mem)
    rd = f"read_csv('{sqlp(cp)}', delim='{TAB}', quote='', escape='', header=true, all_varchar=true, ignore_errors=true)"
    print("   scanning CONCEPT.csv (about 20-40 s) ...")
    n_db = con.execute(f"select count(*) from {rd}").fetchone()[0]
    n_lines = count_lines(cp) - 1
    lost = n_lines - n_db
    rec("PASS" if lost <= max(5, n_lines * 0.0001) else "WARN",
        "CONCEPT.csv: %s lines in file, %s rows parsed (difference %s)" % (f"{n_lines:,}", f"{n_db:,}", f"{lost:,}"))
    rows = con.execute(f"""select vocabulary_id, concept_class_id, count(*) from {rd}
                           where vocabulary_id in ('RxNorm','RxNorm Extension','MedDRA')
                             and (invalid_reason is null or trim(invalid_reason)='')
                           group by 1,2 order by 1,2""").fetchall()
    d = {(v, c): n for v, c, n in rows}
    ing = d.get(("RxNorm", "Ingredient"), 0)
    rec("PASS" if ing >= 3000 else ("WARN" if ing > 0 else "FAIL"), "valid RxNorm Ingredient concepts: %s" % f"{ing:,}")
    brand = d.get(("RxNorm", "Brand Name"), 0)
    rec("PASS" if brand >= 1000 else "WARN", "valid RxNorm Brand Name concepts: %s (needed for brand -> ingredient)" % f"{brand:,}")
    branded = sum(n for (v, c), n in d.items() if v == "RxNorm" and c.lower().startswith("branded"))
    rec("PASS" if branded > 0 else "WARN", "valid RxNorm 'Branded ...' concepts: %s" % f"{branded:,}")
    pt = d.get(("MedDRA", "PT"), 0)
    rec("INFO", "MedDRA PT concepts in CONCEPT.csv: %s  (%s)" % (
        f"{pt:,}", "Athena path will be used" if pt else "none -> the pipeline will use the ADReCS file instead"))
    rec("INFO", "RxNorm/MedDRA concept classes found: %s" % {f"{v}/{c}": n for (v, c), n in d.items()})

    sp = os.path.join(NORM, "CONCEPT_SYNONYM.csv")
    if os.path.exists(sp):
        rds = f"read_csv('{sqlp(sp)}', delim='{TAB}', quote='', escape='', header=true, all_varchar=true, ignore_errors=true)"
        n_s = con.execute(f"select count(*) from {rds}").fetchone()[0]
        langs = con.execute(f"select language_concept_id, count(*) from {rds} group by 1 order by 2 desc limit 3").fetchall()
        rec("PASS" if n_s > 0 else "WARN", "CONCEPT_SYNONYM.csv rows: %s; top language ids: %s (English = 4180186)" % (f"{n_s:,}", langs))

    for fn, c1, c2 in (("CONCEPT_RELATIONSHIP.csv", "concept_id_1", "concept_id_2"),
                       ("CONCEPT_ANCESTOR.csv", "ancestor_concept_id", "descendant_concept_id")):
        p = os.path.join(NORM, fn)
        if os.path.exists(p):
            r = con.execute(f"""select count(*), count(try_cast({c1} as bigint)), count(try_cast({c2} as bigint)) from
                                (select * from read_csv('{sqlp(p)}', delim='{TAB}', quote='', escape='', header=true,
                                                        all_varchar=true, ignore_errors=true) limit 100000)""").fetchone()
            rec("PASS" if r[0] > 0 and r[1] == r[0] and r[2] == r[0] else "WARN",
                "%s first 100k rows parse as numeric ids: %s/%s ok" % (fn, min(r[1], r[2]), r[0]))

    if deep:
        deep_brand_check(con, rd)
    else:
        rec("INFO", "brand -> ingredient mapping not validated in fast mode (run with --deep to test it)")
    con.close()


def deep_brand_check(con, rd_concept):
    print("   --deep: validating brand -> ingredient mapping (3-5 minutes, large files) ...")
    rp = os.path.join(NORM, "CONCEPT_RELATIONSHIP.csv")
    ap = os.path.join(NORM, "CONCEPT_ANCESTOR.csv")
    if not (os.path.exists(rp) and os.path.exists(ap)):
        rec("FAIL", "relationship/ancestor file missing, brand mapping impossible")
        return
    con.execute(f"""create temp table c as select try_cast(concept_id as bigint) id, concept_class_id cls, vocabulary_id voc
                    from {rd_concept}
                    where vocabulary_id in ('RxNorm','RxNorm Extension') and (invalid_reason is null or trim(invalid_reason)='')""")
    n_brand = con.execute("select count(*) from c where cls='Brand Name'").fetchone()[0]
    con.execute(f"""create temp table rel as
        select try_cast(concept_id_1 as bigint) a, try_cast(concept_id_2 as bigint) b, relationship_id r
        from read_csv('{sqlp(rp)}', delim='{TAB}', quote='', escape='', header=true, all_varchar=true, ignore_errors=true)
        where try_cast(concept_id_1 as bigint) in (select id from c where cls='Brand Name')
          and try_cast(concept_id_2 as bigint) in (select id from c where cls ilike 'Branded%')""")
    rels = con.execute("select r, count(*) from rel group by 1 order by 2 desc limit 6").fetchall()
    rec("INFO", "relationship ids linking Brand Name -> Branded Drug*: %s" % rels)
    con.execute(f"""create temp table anc as
        select try_cast(descendant_concept_id as bigint) d, try_cast(ancestor_concept_id as bigint) a
        from read_csv('{sqlp(ap)}', delim='{TAB}', quote='', escape='', header=true, all_varchar=true, ignore_errors=true)
        where try_cast(descendant_concept_id as bigint) in (select distinct b from rel)
          and try_cast(ancestor_concept_id as bigint) in (select id from c where cls='Ingredient')""")
    mapped = con.execute("select count(distinct rel.a) from rel join anc on anc.d = rel.b").fetchone()[0]
    pct = 100.0 * mapped / max(n_brand, 1)
    rec("PASS" if pct >= 80 else ("WARN" if pct >= 40 else "FAIL"),
        "brand names that resolve to an ingredient: %s of %s (%.0f%%)" % (f"{mapped:,}", f"{n_brand:,}", pct))
    ex = con.execute("""select b.nm from (select distinct rel.a from rel join anc on anc.d=rel.b limit 5) m join
                        (select try_cast(concept_id as bigint) id, concept_name as nm from """ + rd_concept + """) b on b.id = m.a""").fetchall()
    rec("INFO", "sample mapped brand names: %s" % [e[0] for e in ex])


# ============================================================================ 5 adrecs
PROBE = ["nausea", "headache", "fatigue", "dizziness", "vomiting", "diarrhoea", "rash", "pruritus", "pyrexia", "dyspnoea",
         "cough", "asthenia", "malaise", "insomnia", "anxiety", "depression", "arthralgia", "myalgia", "back pain",
         "abdominal pain", "constipation", "hypertension", "hypotension", "tachycardia", "syncope", "oedema peripheral",
         "anaemia", "thrombocytopenia", "neutropenia", "pneumonia", "sepsis", "urinary tract infection", "renal failure",
         "acute kidney injury", "rhabdomyolysis", "myocardial infarction", "cerebrovascular accident", "pulmonary embolism",
         "weight decreased", "decreased appetite", "alopecia", "hepatotoxicity", "completed suicide", "suicidal ideation",
         "fall", "death", "drug ineffective", "off label use", "drug interaction", "product use issue",
         "injection site pain", "injection site erythema", "toxicity to various agents", "condition aggravated",
         "pain", "pain in extremity", "disease progression", "dyspepsia", "angioedema", "anaphylactic reaction"]


@guarded
def check_adrecs():
    section("5. ADReCS file (MedDRA-derived hierarchy)")
    folder = os.path.join(NORM, "adrecs")
    if not os.path.isdir(folder):
        rec("FAIL", "Norm\\adrecs\\ folder not found")
        return
    files = [f for f in sorted(glob.glob(os.path.join(folder, "*"))) if f.lower().endswith((".xlsx", ".xls", ".csv", ".tsv", ".txt"))]
    if not files:
        rec("FAIL", "no .xlsx/.csv file in Norm\\adrecs\\")
        return
    rec("INFO", "files in Norm\\adrecs\\: %s" % [os.path.basename(f) for f in files])
    import pandas as pd
    df = None
    for f in files:
        try:
            if f.lower().endswith((".xlsx", ".xls")):
                sheets = pd.read_excel(f, dtype=str, sheet_name=None)
            else:
                sheets = {"csv": pd.read_csv(f, dtype=str, sep=None, engine="python")}
        except Exception as e:  # noqa
            rec("WARN", "could not read %s: %s" % (os.path.basename(f), str(e)[:150]))
            continue
        for name, d in sheets.items():
            d.columns = [str(c).strip().lower() for c in d.columns]
            if {"adrecs_id", "adr_term", "meddra_code"} <= set(d.columns):
                df = d
                rec("PASS", "usable table: %s, sheet '%s', %s rows, columns %s" % (os.path.basename(f), name, f"{len(d):,}", list(d.columns)))
                break
        if df is not None:
            break
    if df is None:
        rec("FAIL", "no sheet has the columns ADRECS_ID, ADR_TERM, MEDDRA_CODE")
        return

    df = df.dropna(subset=["adrecs_id", "adr_term", "meddra_code"]).copy()
    ids = df["adrecs_id"].astype(str).str.strip()
    ok = ids.str.match(r"^\d+(\.\d+){0,3}$")
    rec("PASS" if (~ok).mean() <= 0.001 else "FAIL", "ADRECS_ID looks like a dotted path in %.2f%% of rows" % (100 * ok.mean()))
    if (~ok).any():
        rec("INFO", "examples of bad ADRECS_ID: %s" % ids[~ok].head(5).tolist())
    ids = ids[ok]
    df = df[ok]
    lvl = ids.str.count(r"\.") + 1
    lc = lvl.value_counts().sort_index().to_dict()
    rec("INFO", "rows per level (1=SOC 2=HLGT 3=HLT 4=PT): %s" % lc)
    expect = {1: (20, 30), 2: (250, 400), 3: (1000, 2000), 4: (5000, 40000)}
    odd = {k: lc.get(k, 0) for k, (lo, hi) in expect.items() if not lo <= lc.get(k, 0) <= hi}
    rec("PASS" if not odd else "WARN", "level counts in the expected MedDRA-like ranges%s" % ("" if not odd else " -- outside range: %s" % odd))
    pad = ids[lvl == 1].str.len().eq(2).mean() if (lvl == 1).any() else 0
    rec("PASS" if pad > 0.99 else "FAIL", "SOC ids are zero-padded text ('01', not 1): %.0f%%" % (100 * pad))
    dup = ids.duplicated().sum()
    rec("PASS" if dup == 0 else "WARN", "duplicate ADRECS_ID values: %d" % dup)

    code = df["meddra_code"].astype(str).str.strip()
    rec("PASS" if code.str.match(r"^\d{8}$").mean() > 0.99 else "WARN",
        "MEDDRA_CODE is an 8-digit number in %.1f%% of rows; with a '.0' suffix: %d" % (100 * code.str.match(r"^\d{8}$").mean(), code.str.contains(r"\.0$").sum()))
    pts = df[lvl.values == 4]
    rec("INFO", "PT rows: %s | distinct PT codes: %s | PTs placed under more than one HLT: %s" % (
        f"{len(pts):,}", f"{code[lvl.values == 4].nunique():,}", f"{len(pts) - code[lvl.values == 4].nunique():,} extra rows"))

    terms = set(pts["adr_term"].astype(str).str.strip().str.lower())
    syns = set()
    sample = []
    seps = {";": 0, "|": 0, "\n": 0, ",": 0}
    if "adr_synonyms" in pts.columns:
        for s in pts["adr_synonyms"]:
            if isinstance(s, str) and s.strip().lower() != "not available":
                for k in seps:
                    if k in s:
                        seps[k] += 1
                if len(sample) < 4 and len(s) > 25:
                    sample.append(s)
                for t in re.split(r"[;|\n]+", s):
                    t = t.strip().lower()
                    if t:
                        syns.add(t)
    rec("INFO", "synonym cells containing each separator: %s" % {repr(k): v for k, v in seps.items()})
    for i, s in enumerate(sample):
        rec("INFO", "raw ADR_SYNONYMS sample %d: %r" % (i + 1, s[:220]))
    hit_t = [p for p in PROBE if p in terms]
    hit_s = [p for p in PROBE if p not in terms and p in syns]
    miss = [p for p in PROBE if p not in terms and p not in syns]
    pct = 100.0 * (len(hit_t) + len(hit_s)) / len(PROBE)
    rec("PASS" if pct >= 85 else ("WARN" if pct >= 60 else "FAIL"),
        "coverage probe: %d of %d very common FAERS reaction names found (%d as PT, %d via synonym) = %.0f%%" % (
            len(hit_t) + len(hit_s), len(PROBE), len(hit_t), len(hit_s), pct))
    if miss:
        rec("INFO", "probe names NOT found: %s" % miss)
    rec("INFO", "the probe is only a rough guide; the real coverage is printed by faersReactionNormalize.py and faers_qc.py")


# ============================================================================ 6 FDA site
@guarded
def check_fda():
    section("6. FDA website (downloader link parsing)")
    os.makedirs(os.path.join(HOME, "FAERSdb"), exist_ok=True)
    try:
        import faersDownloader as dl
    except Exception as e:  # noqa
        rec("FAIL", "could not import faersDownloader.py: %s" % str(e)[:200])
        return
    import io
    import contextlib
    buf = io.StringIO()
    try:
        with contextlib.redirect_stdout(buf):
            urls = dl.get_urls()
    except Exception as e:  # noqa
        rec("FAIL", "could not read the FDA page (internet/proxy/firewall?): %s" % str(e)[:200])
        return
    if not urls:
        rec("FAIL", "no quarterly ASCII links found on the FDA page (page layout may have changed)")
        return
    keys = sorted(urls)
    legacy = [k for k in keys if k < "2012Q4"]
    modern = [k for k in keys if k >= "2012Q4"]
    rec("PASS" if "2004Q1" in keys else "WARN", "found %d quarterly files: %s .. %s (legacy AERS %d, FAERS %d)" % (len(keys), keys[0], keys[-1], len(legacy), len(modern)))
    allq = []
    y, q = int(keys[0][:4]), int(keys[0][5])
    while "%dQ%d" % (y, q) <= keys[-1]:
        allq.append("%dQ%d" % (y, q))
        q += 1
        if q == 5:
            y, q = y + 1, 1
    gaps = [k for k in allq if k not in urls]
    rec("PASS" if not gaps else "WARN", "quarters missing from the FDA list between first and last: %s" % (gaps or "none"))
    rec("INFO", "sample links: %s | %s" % (urls[keys[0]], urls[keys[-1]]))
    try:
        import requests
        r = requests.get(urls[keys[-1]], stream=True, timeout=30)
        size = r.headers.get("Content-Length")
        r.close()
        rec("PASS" if r.status_code == 200 else "WARN", "newest zip reachable: HTTP %s, size %s MB" % (
            r.status_code, "%.0f" % (int(size) / 2 ** 20) if size else "?"))
    except Exception as e:  # noqa
        rec("WARN", "could not reach the newest zip: %s" % str(e)[:150])


# ============================================================================ 7 existing state
@guarded
def check_state():
    section("7. What already exists on disk (information only)")
    raw = os.path.join(HOME, "FAERSdata")
    done = glob.glob(os.path.join(raw, ".done_*"))
    rec("INFO", "downloaded quarters (markers in FAERSdata\\): %d" % len(done))
    for t in ("demo", "drug", "reac", "outc", "ther", "indi", "rpsr"):
        n = len(glob.glob(os.path.join(HOME, "FAERSstage", t, "*.parquet")))
        if n:
            rec("INFO", "staged %s parquet files: %d" % (t.upper(), n))
    db = os.path.join(HOME, "FAERSdb", "faers.duckdb")
    rec("INFO", "database FAERSdb\\faers.duckdb: %s" % ("%.0f MB" % (os.path.getsize(db) / 2 ** 20) if os.path.exists(db) else "not created yet"))
    old = [f for f in glob.glob(os.path.join(HOME, "FAERSdataMerge")) if os.path.isdir(f)]
    if old:
        rec("WARN", "an old FAERSdataMerge\\ folder exists (output of the previous scripts); it is not used any more -- do not mix it in")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--deep", action="store_true")
    ap.add_argument("--no-net", action="store_true")
    a = ap.parse_args()
    out("FAERS L2 preflight check")
    check_environment()
    check_duckdb_reader()
    check_layout()
    check_athena(a.deep)
    check_adrecs()
    if not a.no_net:
        check_fda()
    check_state()
    section("SUMMARY")
    out("PASS %d | WARN %d | FAIL %d" % (COUNTS["PASS"], COUNTS["WARN"], COUNTS["FAIL"]))
    if COUNTS["FAIL"] == 0:
        out("READY for the small real-data trial (3 quarters). WARN lines are things to read, not blockers.")
    else:
        out("NOT READY: fix every [FAIL] line first, then rerun this check.")
    rp = os.path.join(HOME, "preflight_report.txt")
    try:
        with open(rp, "w", encoding="utf-8") as f:
            f.write("\n".join(LINES) + "\n")
        out("report saved: %s" % rp)
    except Exception as e:  # noqa
        out("could not save report: %s" % e)
    sys.exit(1 if COUNTS["FAIL"] else 0)


if __name__ == "__main__":
    main()
