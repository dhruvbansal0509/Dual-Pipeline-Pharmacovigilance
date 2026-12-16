"""
Stage B (baseline): RawDoc rows -> FAERS-aligned LONG table (one row per doc x drug x event).
    python structure.py data/drugscom/raw_docs.jsonl data/askapatient/raw_docs.jsonl --out structured.csv
Core columns use the FAERS-data-toolkit encodings (schema.STRUCTURED_COLUMNS).

Progressive-flow note (every model replaces a stated limitation):
  rule/lexicon baseline -> SciSpaCy NER + fuzzy match : lexicon misses misspellings & unseen terms
  cue-word relation rule -> SVM relation classifier   : hand-written cues miss paraphrase
  seed lay->PT table     -> Consumer Health Vocabulary: seed covers ~40 terms
This file is the plumbing + a deterministic baseline so the downstream panel can be built and tested now.
Roles follow proposal 5.6: PS only when the relation step says "blamed" (baseline: cue words), else C. Being the
page's drug on a review site does NOT make it PS. A doc is an ADE report (is_ade_report=1) if it has >=1 PS+event row.
Rows with an EMPTY pt (drug mentioned, no event) are kept with is_ade_report=0: report-classifier negatives + coverage
counts (gate G3). They do NOT enter the 2x2 (proposal: PRR_social uses ADE-report posts only) - see panel.py.
"""
import csv, json, re, sys
from pathlib import Path
from schema import (STRUCTURED_COLUMNS, AGE_BIN_EDGES, SEX_CODE, ROLE_CODE, quarter_of, iter_jsonl_safe)

try:
    from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    _V = SentimentIntensityAnalyzer()
except Exception:                       # optional dependency
    _V = None

LEX = Path(__file__).parent / "lexicons"
CUES = re.compile(r"\b(since (?:taking|starting|i started)|after (?:taking|starting)|made me|caused|gave me|"
                  r"side effects?|because of|due to|started (?:having|getting)|ever since)\b", re.I)


def load_map(path, k, v):
    with open(path, encoding="utf-8") as f:
        return {r[k].strip().lower(): r[v].strip().lower() for r in csv.DictReader(f)}


def parse_age_band(raw):
    """'45' -> (45,45) ; '25-34' -> (25,34) ; '75 or over' -> (75,None) ; '<18'/unparseable -> None"""
    if not raw or "<" in raw:
        return None
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", raw)]
    if not nums:
        return None
    if len(nums) == 1:
        return (nums[0], None) if re.search(r"over|older|\+|or more|and up", raw, re.I) else (nums[0], nums[0])
    return (nums[0], nums[1])


def parse_age(raw):
    """years: exact age, band midpoint, or the lower bound of an open band"""
    b = parse_age_band(raw)
    if not b:
        return None
    return b[0] if b[1] is None else (b[0] + b[1]) / 2


def age_bin_band(b):
    """toolkit bin 1..10, or None when the band STRADDLES bins (we refuse to guess a bin)."""
    if not b:
        return None
    lo, hi = b
    if hi is None:
        return len(AGE_BIN_EDGES) - 1 if lo >= AGE_BIN_EDGES[-2] else None
    for i in range(len(AGE_BIN_EDGES) - 1):
        if AGE_BIN_EDGES[i] < lo and hi <= AGE_BIN_EDGES[i + 1]:
            return i + 1
    return None


def age_stratum(b):
    """Coarse strata that nest EXACTLY into toolkit edges 18/44/64, so FAERS subgroup tables can use the same ones."""
    if not b:
        return None
    lo, hi = b
    if lo > 64:
        return "65+"
    if hi is None:
        return None
    if hi <= 18: return "<=18"
    if lo > 18 and hi <= 44: return "19-44"
    if lo > 44 and hi <= 64: return "45-64"
    return None


def age_bin(y):
    return age_bin_band((y, y)) if y is not None else None


def sex_code(raw):
    r = (raw or "").strip().lower()
    return SEX_CODE["M"] if r in ("m", "male") else SEX_CODE["F"] if r in ("f", "female") else SEX_CODE["UNK"]


def norm_name(x):
    x = (x or "").strip().lower().replace("\\", "/")
    return x[:-1] if x.endswith(".") else x


def sentences(text):
    return [s for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]


class BaselineExtractor:
    """-> list of (drugname, generic, pt, lay_term, role, rule). Replaceable by the NLP stack."""
    def __init__(self, drugs, lay):
        self.drugs, self.lay = drugs, lay
        self.d_re = re.compile(r"\b(" + "|".join(map(re.escape, sorted(drugs, key=len, reverse=True))) + r")\b", re.I) if drugs else None
        self.l_re = re.compile(r"\b(" + "|".join(map(re.escape, sorted(lay, key=len, reverse=True))) + r")\b", re.I) if lay else None

    def __call__(self, doc):
        out = []
        events = []                                   # (pt, lay, sentence_has_cue, sentence_index)
        sents = sentences(doc["text"])
        for i, s in enumerate(sents):
            for m in (self.l_re.finditer(s) if self.l_re else []):
                events.append((self.lay[m.group(1).lower()], m.group(1).lower(), bool(CUES.search(s)), i))
        # review sites are drug-indexed: the page's drug IS the subject (the site's own structure)
        if doc.get("drug_hint"):
            drugs = [(norm_name(doc["drug_hint"]), self.drugs.get(norm_name(doc["drug_hint"]), ""), None)]
        else:                                          # forums/microblogs: drugs come from text mentions
            drugs = []
            for i, s in enumerate(sents):
                for m in (self.d_re.finditer(s) if self.d_re else []):
                    w = m.group(1).lower()
                    drugs.append((w, self.drugs[w], i))
        seen = set()
        for dn, gen, di in drugs:
            evs = events if di is None else [e for e in events if abs(e[3] - di) <= 1]   # same/adjacent sentence
            if not evs:
                key = (dn, "")
                if key not in seen:
                    seen.add(key); out.append((dn, gen, "", "", ROLE_CODE["C"], "no_event"))
            for pt, lay, cue, _ in evs:
                key = (dn, pt)
                if key in seen:
                    continue
                seen.add(key)
                # PS only with a blame cue in the event's sentence (baseline for the SVM relation classifier)
                role = ROLE_CODE["PS"] if cue else ROLE_CODE["C"]
                out.append((dn, gen, pt, lay, role, "cue" if cue else "cooccur"))
        return out


def to_rows(doc, extractor):
    band = parse_age_band(doc.get("age_raw"))
    yrs = parse_age(doc.get("age_raw"))
    vader = _V.polarity_scores(doc["text"])["compound"] if _V else None
    ext = list(extractor(doc))
    is_ade = int(any(r[4] == ROLE_CODE["PS"] and r[2] for r in ext))
    for dn, gen, pt, lay, role, rule in ext:
        yield {
            "primaryid": doc["doc_id"], "caseid": doc.get("author_hash") or doc["doc_id"],
            "id_basis": "user" if doc.get("author_hash") else "report",
            "age": age_bin_band(band), "age_stratum": age_stratum(band), "sex": sex_code(doc.get("gender_raw")), "wt": None, "role_cod": role,
            "drugname": dn, "pt": pt, "drug_id": None, "pt_id": None, "caseversion": 1,
            "quarter": quarter_of(doc.get("post_date")), "event_dt": doc.get("post_date"), "age_years": yrs,
            "has_event": int(bool(pt)), "is_ade_report": is_ade, "drug_indexed": int(bool(doc.get("drug_hint"))), "generic_name": gen or None, "lay_term": lay or None,
            "indi_pt": (doc.get("condition_hint") or "").lower() or None, "dur_raw": doc.get("duration_raw"),
            "occp_cod": "CN", "outc_cod": None, "hlt": None, "vader_compound": vader, "relation_rule": rule,
            "platform": doc["platform"], "source_type": doc["source_type"], "url": doc["url"],
        }


def run(inputs, out="structured.csv", drug_lex=None, lay_lex=None):
    drugs = load_map(drug_lex or LEX / "drug_lexicon_seed.csv", "variant", "generic")
    lay = load_map(lay_lex or LEX / "lay_to_pt_seed.csv", "lay_term", "pt")
    ex = BaselineExtractor(drugs, lay)
    n = 0
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(STRUCTURED_COLUMNS)); w.writeheader()
        for p in inputs:
            for doc in iter_jsonl_safe(p):
                for row in to_rows(doc, ex):
                    w.writerow(row); n += 1
    print(f"{n} rows -> {out}")
    return out


if __name__ == "__main__":
    a = sys.argv[1:]; out = "structured.csv"
    if "--out" in a:
        i = a.index("--out"); out = a[i + 1]; del a[i:i + 2]
    run(a, out)
