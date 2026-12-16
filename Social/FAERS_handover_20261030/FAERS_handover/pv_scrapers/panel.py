"""
Social PANEL (proposal 5.1/5.2 mirrored for the social side; feeds L3 PRR_social / IC_social).
    python panel.py structured.csv --out panel.csv [--platforms drugscom,webmd] [--stratify age_stratum|sex]
    python panel.py structured.csv --coverage coverage.csv         (platform x quarter coverage table, for gate G3)
One row per generic drug x PT x quarter, CUMULATIVE as of that quarter (past data only), same 2x2 as FAERS:
  a = users with drug d (PS) and event e      b = users with d and another event
  c = users with e on other drugs             d = users with neither
Rules taken from the proposal: ADE-report docs only (is_ade_report=1); drug counted only when role_cod=PS (0);
detection at PT level; unit = DISTINCT VOICES (caseid). Calendar-quarter grid. Counts only: no PRR/IC here (that is L3).
UNIT (v4): a voice is a distinct USER only where the source gives an author id (structured.id_basis == 'user'). On anonymous
sources (UCI, WebMD dataset, drugs.com, AskaPatient) caseid == primaryid, so a voice is a distinct REPORT. Each panel row carries
report_share_a (share of cell-a voices that are reports) and unit = users | reports | mixed. Build per-platform panels
(--platforms) when a clean unit is needed; the 3/5/10 sensitivity then reads "minimum distinct users" or "... reports" accordingly.
Drug key = generic_name if resolved else drugname (brand/generic split until the shared lexicon is plugged in).
"""
import csv, sys
from collections import defaultdict
from schema import PANEL_COLUMNS, ROLE_CODE, NLP_ONLY_PLATFORMS

def qi(q):  return int(q[:4]) * 4 + int(q[5]) - 1
def qs(i):  return f"{i // 4}Q{i % 4 + 1}"

def _core(rows, min_a=1):
    """rows: iterable of structured dicts -> list of panel rows (lists)."""
    fd, fe, fp = defaultdict(dict), defaultdict(dict), defaultdict(dict)   # first quarter per user
    fN = {}
    docs = defaultdict(dict)       # pair -> doc_id -> (q, platform, vader)
    anon = defaultdict(dict)       # pair -> user -> is_anon
    PS = str(ROLE_CODE["PS"])
    for r in rows:
        if r["is_ade_report"] != "1" or r["role_cod"] != PS or not r["pt"] or not r["quarter"]:
            continue
        q, u, d, e = qi(r["quarter"]), r["caseid"], (r["generic_name"] or r["drugname"]), r["pt"]
        for dic, k in ((fd, d), (fe, e), (fp, (d, e))):
            dic[k][u] = min(q, dic[k].get(u, q))
        fN[u] = min(q, fN.get(u, q))
        docs[(d, e)].setdefault(r["primaryid"], (q, r["platform"], r["vader_compound"]))
        anon[(d, e)][u] = (r["id_basis"] == "report") if r.get("id_basis") else (u == r["primaryid"])   # older files: infer
    if not fN:
        return []
    lo, hi = min(fN.values()), max(fN.values())
    grid = range(lo, hi + 1)

    def cum(firsts):                      # {user: first_q} -> {q: distinct users so far}
        c = defaultdict(int)
        for q in firsts.values(): c[q] += 1
        run, res = 0, {}
        for q in grid:
            run += c.get(q, 0); res[q] = run
        return res
    cN = cum(fN); cd = {k: cum(v) for k, v in fd.items()}; ce = {k: cum(v) for k, v in fe.items()}
    res = []
    if True:
        for (d, e), users in fp.items():
            ca = cum(users)
            by_q = defaultdict(list)
            for did, (q, plat, v) in docs[(d, e)].items(): by_q[q].append((plat, v))
            plats, vs, n_posts = defaultdict(int), [], 0
            for q in grid:
                for plat, v in by_q.get(q, []):
                    plats[plat] += 1; n_posts += 1
                    if v not in (None, ""): vs.append(float(v))
                a = ca[q]
                if a < min_a: continue
                nd, ne = cd[d][q], ce[e][q]
                u_q = [u for u, fq in users.items() if fq <= q]
                share = round(sum(anon[(d, e)][u] for u in u_q) / len(u_q), 3)
                res.append([d, e, qs(q), a, nd - a, ne - a, cN[q] - nd - ne + a, cN[q], n_posts,
                            "|".join(f"{k}:{v}" for k, v in sorted(plats.items())),
                            round(sum(vs) / len(vs), 4) if vs else "",
                            share, "reports" if share == 1 else "users" if share == 0 else "mixed"])
    return res


def build(structured, out="panel.csv", min_a=1, platforms=None, stratify=None):
    """platforms: keep only these platforms (the grid then ends at THEIR last quarter, so a source is never carried
    forward past its own coverage). stratify: a structured column (e.g. age_stratum, sex); the whole 2x2 is rebuilt
    inside each stratum value (comparator = same stratum), adding a 'stratum' column."""
    with open(structured, encoding="utf-8", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r["platform"] not in NLP_ONLY_PLATFORMS and (not platforms or r["platform"] in platforms)]
    cols = PANEL_COLUMNS + (["stratum"] if stratify else [])
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(cols)
        if not stratify:
            w.writerows(_core(rows, min_a))
        else:
            for val in sorted({r[stratify] for r in rows if r.get(stratify, "") != ""}):
                w.writerows([x + [val] for x in _core([r for r in rows if r[stratify] == val], min_a)])
    return out


def coverage(structured, out="coverage.csv"):
    """Per platform x quarter: docs, ADE-report docs, and the ADE voices split by unit (real users vs anonymous reports).
    This is what gate G3 and the eligibility rule (eligibility.py) are computed from."""
    agg = defaultdict(lambda: {"docs": set(), "ade": set(), "users": set(), "reports": set()})
    with open(structured, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if not r["quarter"] or r["platform"] in NLP_ONLY_PLATFORMS:
                continue
            c = agg[(r["platform"], r["quarter"])]
            c["docs"].add(r["primaryid"])
            if r["is_ade_report"] == "1":
                c["ade"].add(r["primaryid"])
                is_report = (r["id_basis"] == "report") if r.get("id_basis") else (r["caseid"] == r["primaryid"])
                c["reports" if is_report else "users"].add(r["caseid"])
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["platform", "quarter", "n_docs", "n_ade_docs", "n_ade_users", "n_ade_reports", "report_share"])
        for (p, q), c in sorted(agg.items()):
            tot = len(c["users"]) + len(c["reports"])
            w.writerow([p, q, len(c["docs"]), len(c["ade"]), len(c["users"]), len(c["reports"]), round(len(c["reports"]) / tot, 3) if tot else ""])
    return out

if __name__ == "__main__":
    a = sys.argv[1:]
    def opt(name, default=None):
        if name in a:
            i = a.index(name); v = a[i + 1]; del a[i:i + 2]; return v
        return default
    out, plats, strat, cov = opt("--out", "panel.csv"), opt("--platforms"), opt("--stratify"), opt("--coverage")
    if cov:
        print("coverage ->", coverage(a[0], cov))
    else:
        print("panel ->", build(a[0], out, platforms=set(plats.split(",")) if plats else None, stratify=strat))
