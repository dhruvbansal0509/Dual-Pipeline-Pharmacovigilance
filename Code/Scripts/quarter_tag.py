"""
quarter_tag.py  (L2 PREP, step 1)

Reads the raw FDA '$'-delimited files and writes ONE harmonised parquet per table x quarter into FAERSstage/.
Raw files are never modified.

What it does:
  * tags every row with quarter_id ('2013Q1'), qidx (integer quarter index) and era ('AERS' legacy / 'FAERS')
  * harmonises the legacy AERS schema (2004Q1-2012Q3) to the FAERS names:
        isr -> primaryid, case -> caseid (prefixed 'L' so legacy and FAERS case numbers can never collide),
        foll_seq -> caseversion, gndr_cod -> sex, i_f_cod -> i_f_code;  FAERS THER/INDI: dsg_drug_seq / indi_drug_seq -> drug_seq
  * real FDA files contain Windows-1252 bytes (0x80-0x9F, e.g. curly quotes) that DuckDB's latin-1 reader REJECTS
    ("File is not latin-1 encoded"), so every raw file is first transcoded cp1252 -> UTF-8 into a temp file
    (raw file untouched), then read as text (all_varchar), tolerant of ragged lines, and LOGS raw-lines vs rows-loaded so that
    silent line loss is visible (table ingest_log)
  * idempotent: a parquet newer than its raw file is skipped (use --force to redo)

Legacy-schema column names are written from the FDA AERS layout; the QC step (faers_qc.py) checks the result.
"""
import os
import re
import sys
import argparse
from datetime import datetime

from faers_config import RAW_DIR, STAGE_DIR, DB_DIR, connect, qidx, sqlp

PAT = re.compile(r"^(DEMO|DRUG|REAC|OUTC|THER|INDI|RPSR)(\d{2})Q([1-4])\.txt$", re.I)

SPEC = {
    "DEMO": ["primaryid", "caseid", "caseversion", "i_f_code", "event_dt", "fda_dt", "init_fda_dt", "rept_cod",
             "age", "age_cod", "sex", "wt", "wt_cod", "occp_cod", "reporter_country", "occr_country"],
    "DRUG": ["primaryid", "drug_seq", "role_cod", "drugname", "prod_ai", "dechal", "rechal"],
    "REAC": ["primaryid", "pt"],
    "OUTC": ["primaryid", "outc_cod"],
    "THER": ["primaryid", "drug_seq", "start_dt", "end_dt", "dur", "dur_cod"],
    "INDI": ["primaryid", "drug_seq", "indi_pt"],
    "RPSR": ["primaryid", "rpsr_cod"],
}
ALIAS = {"isr": "primaryid", "gndr_cod": "sex", "i_f_cod": "i_f_code", "foll_seq": "caseversion",
         "dsg_drug_seq": "drug_seq", "indi_drug_seq": "drug_seq"}   # THER / INDI name the drug sequence differently in FAERS


def header_cols(path):
    with open(path, "r", encoding="latin-1") as f:
        line = f.readline()
    line = line.replace("\xef\xbb\xbf", "").rstrip("\r\n")
    cols = [c.strip().lower() for c in line.split("$")]
    while cols and cols[-1] == "":          # some files end every line with a stray '$'
        cols.pop()
    return cols


def count_lines(path):
    n = 0
    with open(path, "rb") as f:
        for _ in f:
            n += 1
    return n


def to_utf8(src, dst, chunk=1 << 26):
    """Stream-transcode a Windows-1252/latin-1 file to UTF-8. Single-byte encoding, so chunk edges are safe.
    newline='' keeps line endings exactly as they are (no CRLF doubling on Windows); NUL bytes become spaces."""
    with open(src, "rb") as fin, open(dst, "w", encoding="utf-8", newline="") as fout:
        while True:
            b = fin.read(chunk)
            if not b:
                break
            fout.write(b.replace(b"\x00", b" ").decode("cp1252", errors="replace"))


def build_select(table, cols):
    have = set(cols)
    era = "FAERS" if "primaryid" in have else "AERS"

    def src(name):
        if name in have:
            return name
        for a, t in ALIAS.items():
            if t == name and a in have:
                return a
        return None

    parts = {}
    for name in SPEC[table]:
        s = src(name)
        parts[name] = ("NULLIF(trim(\"%s\"),'')" % s) if s else "NULL::VARCHAR"

    if table == "DEMO":
        pid = parts["primaryid"]
        if era == "AERS":
            case_src = "NULLIF(trim(\"case\"),'')" if "case" in have else "NULL"
            parts["caseid"] = "'L' || COALESCE(%s, %s)" % (case_src, pid)
        else:
            parts["caseid"] = "COALESCE(%s, 'N' || %s)" % (parts["caseid"], pid)
    return era, ", ".join("%s AS %s" % (v, k) for k, v in parts.items())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true")
    a = ap.parse_args()

    con = connect()
    con.execute("""CREATE TABLE IF NOT EXISTS ingest_log(
                   file VARCHAR, raw_lines BIGINT, rows_loaded BIGINT, lost BIGINT, era VARCHAR, ts VARCHAR)""")
    files = sorted(f for f in os.listdir(RAW_DIR) if PAT.match(f))
    if not files:
        raise SystemExit("No FAERS files found in %s. Did the download step succeed?" % RAW_DIR)

    tagged = skipped = 0
    for fn in files:
        m = PAT.match(fn)
        table = m.group(1).upper()
        qid = "20%s" % m.group(2) + "Q" + m.group(3)
        if int(m.group(2)) >= 90:               # not expected; guard against 19xx
            qid = "19%s" % m.group(2) + "Q" + m.group(3)
        raw = os.path.join(RAW_DIR, fn)
        outdir = os.path.join(STAGE_DIR, table.lower())
        os.makedirs(outdir, exist_ok=True)
        out = os.path.join(outdir, "%s%sQ%s.parquet" % (table, m.group(2), m.group(3)))
        if os.path.exists(out) and os.path.getmtime(out) >= os.path.getmtime(raw) and not a.force:
            skipped += 1
            continue
        cols = header_cols(raw)
        era, sel = build_select(table, cols)
        if "primaryid" not in cols and "isr" not in cols:
            print("WARNING %s: no primaryid/isr column in header %s -- skipped" % (fn, cols[:6]))
            continue
        names = ", ".join("'%s'" % c.replace("'", "''") for c in cols)
        idcol = "primaryid" if era == "FAERS" else "isr"
        tmp_txt = os.path.join(DB_DIR, "_tag_tmp.txt")
        os.makedirs(DB_DIR, exist_ok=True)
        to_utf8(raw, tmp_txt)
        try:
            con.execute(f"""
                COPY (SELECT {sel}, '{qid}' AS quarter_id, {qidx(qid)} AS qidx, '{era}' AS era
                      FROM read_csv('{sqlp(tmp_txt)}', delim='$', quote='', escape='', header=true, names=[{names}],
                                    all_varchar=true, null_padding=true, ignore_errors=true)
                      WHERE NULLIF(trim("{idcol}"),'') IS NOT NULL)
                TO '{sqlp(out)}' (FORMAT PARQUET, COMPRESSION ZSTD)""")
        finally:
            if os.path.exists(tmp_txt):
                os.remove(tmp_txt)
        rows = con.execute("select count(*) from read_parquet('%s')" % sqlp(out)).fetchone()[0]
        raw_lines = count_lines(raw) - 1
        lost = raw_lines - rows
        con.execute("DELETE FROM ingest_log WHERE file=?", [fn])
        con.execute("INSERT INTO ingest_log VALUES (?,?,?,?,?,?)",
                    [fn, raw_lines, rows, lost, era, datetime.now().isoformat(timespec="seconds")])
        flag = "   <-- CHECK" if raw_lines and lost / raw_lines > 0.001 else ""
        print("Tagged %-14s %-5s %10d rows (raw lines %d, diff %d)%s" % (fn, era, rows, raw_lines, lost, flag))
        tagged += 1
    print("quarter_tag done. tagged=%d, up-to-date skipped=%d" % (tagged, skipped))
    con.close()


if __name__ == "__main__":
    main()
