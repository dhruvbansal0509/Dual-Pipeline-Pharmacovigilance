"""
Offline loader for the public 'WebMD Drug Reviews Dataset' (Kaggle: rohanharode07/webmd-drug-reviews-dataset,
~0.36M reviews up to Mar 2020; mirrored on OpenML). No HTTP. CHECK THE KAGGLE LICENCE before use and cite it as
secondary data: it was itself scraped from WebMD.
    python webmddata.py webmd.csv --out data
Columns (verified from the dataset pages): Age, Condition, Date, Drug, DrugId, EaseofUse, Effectiveness, Reviews,
Satisfaction, Sex, Sides, UsefulCount.

Decisions (read these):
 * 'Sides' is NOT put in the text. In the verified sample, different reviews of one drug carry identical Sides text and
   the file has ~1.6k unique values for ~360k rows: it is WebMD's drug-level side-effect LIST, not the reviewer's words.
   Using it would inject label content (circular with FDA labels/actions) into the social signal. The loader MEASURES
   this on your file and prints the verdict instead of trusting the sample.
 * Dates: the CSV may hold M/D/Y, a JS-style string ('Sun Sep 21 2014 00:00:00 GMT+0000 ...') or ISO. For slash dates
   the day/month order is DETECTED from the data (a value >12 settles it); if undecidable it defaults to M/D (US site)
   and says so; if both orders appear the load stops.
 * Age bands ('25-34', '75 or over') and Sex are kept raw; structure.py maps them (and drops bands that straddle bins).
 * Rating = Satisfaction on a 1-5 scale; values outside 0-5 are rejected and listed, not silently clipped.
 * No review id exists: doc_id = webmd:wmd + hash(DrugId|date|age|sex|text).  UsefulCount/EaseofUse/Effectiveness unused.
"""
import csv, hashlib, html, json, re, statistics, sys
from collections import defaultdict
from pathlib import Path
from dates import to_iso
from schema import RawDoc, now_utc, SCRAPER_SCHEMA_VERSION, reject_exit_code

URL = "https://www.kaggle.com/datasets/rohanharode07/webmd-drug-reviews-dataset"
JS_RE = re.compile(r"^[A-Za-z]{3},? ([A-Za-z]{3}) (\d{1,2}),? (\d{4})")
SLASH_RE = re.compile(r"^(\d{1,2})/(\d{1,2})/(\d{2,4})$")


def detect_slash_order(values):
    """'MDY' | 'DMY' decided by values that cannot be the other order. Raises if both occur."""
    first_big = second_big = 0
    for v in values:
        m = SLASH_RE.match((v or "").strip())
        if m:
            first_big += int(m.group(1)) > 12
            second_big += int(m.group(2)) > 12
    if first_big and second_big:
        raise ValueError("date column mixes D/M and M/D formats; split the file or fix the source before loading")
    return "DMY" if first_big else "MDY", bool(first_big or second_big)       # (order, decided_by_data)


def parse_date(raw, order="MDY"):
    raw = (raw or "").strip()
    if re.match(r"^\d{4}-\d{2}-\d{2}", raw):
        return to_iso(raw[:10], ["%Y-%m-%d"])
    m = JS_RE.match(raw)
    if m:
        return to_iso(f"{m.group(1)} {m.group(2)} {m.group(3)}", ["%b %d %Y"])
    if SLASH_RE.match(raw):
        return to_iso(raw, ["%d/%m/%Y", "%d/%m/%y"] if order == "DMY" else ["%m/%d/%Y", "%m/%d/%y"])
    return None


def _rows(path):
    csv.field_size_limit(10**7)
    with open(path, encoding="utf-8", errors="replace", newline="") as f:
        for r in csv.DictReader(f):
            yield {(k or "").strip().lower(): (v or "").strip() for k, v in r.items()}


def to_doc(r, src, order):
    text = html.unescape(r.get("reviews", ""))
    iso = parse_date(r.get("date"), order)
    try:
        rating = float(r["satisfaction"]) if r.get("satisfaction") else None
    except ValueError:
        rating = None
    key = hashlib.sha1(f"{r.get('drugid')}|{r.get('date')}|{r.get('age')}|{r.get('sex')}|{text}".encode()).hexdigest()[:14]
    return RawDoc(doc_id=f"webmd:wmd{key}", platform="webmd", source_type="review", url=URL, text=text,
                  drug_hint=r.get("drug") or None, condition_hint=html.unescape(r.get("condition", "")) or None,
                  post_date=iso, post_date_raw=r.get("date") or None, age_raw=r.get("age") or None,
                  gender_raw=r.get("sex") or None, rating=rating, rating_max=5.0 if rating is not None else None,
                  scraped_at=now_utc(), scraper_version=f"webmd-kaggle/s{SCRAPER_SCHEMA_VERSION}", raw_path=str(src))


def load(path, out_dir="data"):
    path = Path(path)
    order, decided = detect_slash_order(r.get("date") for r in _rows(path))
    out = Path(out_dir) / "webmd"; out.mkdir(parents=True, exist_ok=True)
    ok = bad = 0; seen = set(); dates = []; has_age = has_sex = 0
    sides = defaultdict(set)
    with open(out / "raw_docs_webmd.jsonl", "w", encoding="utf-8") as fo, \
         open(out / "rejected_webmd.jsonl", "w", encoding="utf-8") as fb:
        for r in _rows(path):
            if r.get("sides") and len(sides[r.get("drugid") or r.get("drug")]) < 50:
                sides[r.get("drugid") or r.get("drug")].add(r["sides"])
            d = to_doc(r, path, order)
            if d.doc_id in seen:
                continue
            seen.add(d.doc_id)
            errs = d.validate()
            (fb if errs else fo).write(json.dumps({**d.to_row(), **({"_errors": errs} if errs else {})}, ensure_ascii=False) + "\n")
            if errs:
                bad += 1
            else:
                ok += 1; dates.append(d.post_date); has_age += bool(d.age_raw); has_sex += bool(d.gender_raw)
    one = sum(1 for v in sides.values() if len(v) == 1)
    summary = {"ok": ok, "rejected": bad, "date_order": order, "date_order_decided_by_data": decided,
               "date_min": min(dates) if dates else None, "date_max": max(dates) if dates else None,
               "share_with_age": round(has_age / ok, 3) if ok else None, "share_with_sex": round(has_sex / ok, 3) if ok else None,
               "sides_drugs_checked": len(sides), "sides_single_value_share": round(one / len(sides), 3) if sides else None,
               "sides_verdict": ("drug-level boilerplate (excluded from text)" if sides and one / len(sides) >= 0.9
                                 else "NOT clearly boilerplate: inspect before trusting; still excluded from text")}
    (out / "summary_webmd.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    if not decided:
        print("WARNING: no slash date proved the day/month order; defaulted to M/D/Y. Spot-check a few dates.")
    load.counts = (ok, bad)
    return out / "raw_docs_webmd.jsonl"


if __name__ == "__main__":
    a = sys.argv[1:]; out = "data"
    if "--out" in a:
        i = a.index("--out"); out = a[i + 1]; del a[i:i + 2]
    load(a[0], out)
    sys.exit(reject_exit_code(*load.counts, "WebMD"))
