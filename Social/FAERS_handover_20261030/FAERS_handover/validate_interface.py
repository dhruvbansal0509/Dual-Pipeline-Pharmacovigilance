"""
Check a file that ANOTHER person produced against the agreed interface, before it enters the pipeline.
    python validate_interface.py <kind> <file.csv>
kinds: faers_merged | drug_lexicon | pt_hlt | actions | flags
Exit code 1 if any ERROR (WARN does not fail). Reads at most the whole file once; prints counts and column names only.
"""
import csv, re, sys
from datetime import date

QRE = re.compile(r"^\d{4}Q[1-4]$")
OUTCOME_LIKE = re.compile(r"flag|score|prob|label|social|faers|lead", re.I)
ARMS = {"faers_ml", "faers_stat", "social", "union", "agreement"}


def _iso(x):
    try:
        date.fromisoformat(x); return bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", x))
    except (ValueError, TypeError):
        return False


def _rows(path, limit=None):
    with open(path, encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f); rows = []
        for i, r in enumerate(rd):
            rows.append(r)
            if limit and i + 1 >= limit: break
        return rd.fieldnames or [], rows


def _need(cols, req, msgs):
    miss = [c for c in req if c not in cols]
    if miss: msgs.append(("ERROR", f"missing columns: {miss}"))
    return not miss


def check(kind, path):
    msgs = []
    cols, rows = _rows(path)
    if not rows: msgs.append(("ERROR", "file has no data rows"))
    if kind == "faers_merged":
        _need(cols, ["primaryid", "caseid", "caseversion", "age", "sex", "role_cod", "drugname", "pt", "drug_id", "pt_id", "hlt"], msgs)
        if "quarter" not in cols and "event_dt" not in cols:
            msgs.append(("ERROR", "need 'quarter' or 'event_dt' (the toolkit DROPS event_dt/quarter/caseversion: the table must differ from toolkit defaults)"))
        # value checks run on every column that IS present, so all problems are reported in one pass
        bad = lambda c, ok: sum(1 for r in rows if c in cols and r[c] != "" and not ok(r[c]))
        if bad("age", lambda v: v.isdigit() and 1 <= int(v) <= 10): msgs.append(("ERROR", "age must be the toolkit BIN 1..10 (not years)"))
        if bad("sex", lambda v: v in ("0", "1", "2")): msgs.append(("ERROR", "sex must be 0=M 1=F 2=UNK"))
        if bad("role_cod", lambda v: v in ("0", "1", "2", "3")): msgs.append(("ERROR", "role_cod must be 0=PS 1=SS 2=C 3=I"))
        if bad("drugname", lambda v: v == v.lower().strip()): msgs.append(("WARN", "drugname not lowercased/stripped"))
        if bad("pt", lambda v: v == v.lower().strip()): msgs.append(("ERROR", "pt must be lowercase/stripped: the join to social pt is exact"))
        if bad("quarter", lambda v: QRE.match(v)): msgs.append(("ERROR", "quarter must look like 2011Q3 (calendar quarters)"))
        for c in ("drug_id", "pt_id", "hlt"):
            if c in cols and rows and sum(1 for r in rows if not r[c]) / len(rows) > 0.05: msgs.append(("WARN", f">5% empty '{c}'"))
    elif kind == "drug_lexicon":
        if _need(cols, ["variant", "generic", "drug_id"], msgs):
            seen = {}
            for r in rows:
                v, g = r["variant"].strip().lower(), r["generic"].strip().lower()
                if v != r["variant"]: msgs.append(("WARN", f"variant not lowercase/stripped: {r['variant']!r}")); break
            for r in rows:
                v, g = r["variant"].strip().lower(), r["generic"].strip().lower()
                if v in seen and seen[v] != g: msgs.append(("ERROR", f"variant {v!r} maps to two generics")); break
                seen[v] = g
            if any(not r["drug_id"].strip() for r in rows): msgs.append(("ERROR", "empty drug_id"))
    elif kind == "pt_hlt":
        if _need(cols, ["pt", "pt_id", "hlt", "hlt_id"], msgs):
            prim = [r for r in rows if "is_primary" not in cols or str(r["is_primary"]).strip() in ("1", "true", "True", "Y", "y")]
            c = {}
            for r in prim: c[r["pt"].strip().lower()] = c.get(r["pt"].strip().lower(), 0) + 1
            if any(v > 1 for v in c.values()):
                msgs.append(("ERROR", "a PT has more than one HLT: supply ONE per PT (or an is_primary column) and use the SAME rule on the FAERS side"))
            if any(r["pt"] != r["pt"].lower().strip() for r in rows): msgs.append(("WARN", "pt not lowercase/stripped"))
    elif kind == "actions":
        if _need(cols, ["action_id", "drug", "hlt", "action_date"], msgs):
            if [c for c in cols if OUTCOME_LIKE.search(c)]: msgs.append(("ERROR", f"outcome-like columns {[c for c in cols if OUTCOME_LIKE.search(c)]} not allowed"))
            if any(not _iso(r["action_date"]) for r in rows): msgs.append(("ERROR", "action_date must be a real ISO date yyyy-mm-dd"))
            if len({r["action_id"] for r in rows}) != len(rows): msgs.append(("ERROR", "action_id not unique"))
            if any(_iso(r["action_date"]) and date.fromisoformat(r["action_date"]) > date.today() for r in rows): msgs.append(("WARN", "future action_date"))
    elif kind == "flags":
        if _need(cols, ["arm", "drug", "hlt", "first_flag_quarter"], msgs):
            if any(r["arm"] not in ARMS for r in rows): msgs.append(("ERROR", f"arm must be one of {sorted(ARMS)}"))
            if any(not QRE.match(r["first_flag_quarter"]) for r in rows): msgs.append(("ERROR", "first_flag_quarter must look like 2011Q3"))
            k = [(r["arm"], r["drug"], r["hlt"]) for r in rows]
            if len(set(k)) != len(k): msgs.append(("ERROR", "more than one row per (arm, drug, hlt): keep the FIRST flag quarter only"))
    else:
        msgs.append(("ERROR", f"unknown kind {kind!r}"))
    return msgs


if __name__ == "__main__":
    if len(sys.argv) != 3: sys.exit(__doc__)
    m = check(sys.argv[1], sys.argv[2])
    for lv, t in m: print(f"{lv}: {t}")
    print("RESULT:", "FAIL" if any(l == "ERROR" for l, _ in m) else "PASS", f"({sum(l == 'WARN' for l, _ in m)} warnings)")
    sys.exit(1 if any(l == "ERROR" for l, _ in m) else 0)
