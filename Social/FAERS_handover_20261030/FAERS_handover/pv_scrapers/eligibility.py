"""
Eligibility of (drug, action date) pairs for the SOCIAL arm  ==  proposal gate G3 made executable.
Rule (decided: EXCLUDE, never "label negative"): social detection is rule-based and cannot see what its sources do not cover.

    python eligibility.py windows  --structured structured.csv                    # descriptive: observed window per platform
    python eligibility.py freeze                                                  # lock eligibility_config.json (do this BEFORE any flag file exists)
    python eligibility.py run      --structured structured.csv --actions fda_actions.csv --out eligibility.csv
    python eligibility.py demo     --structured structured.csv                    # plumbing test on real data, NOT for results

Input actions file (CSV): action_id, drug, action_date (ISO yyyy-mm-dd)   [optional: drug_id, hlt, pt, action_type]
Columns that look like outcomes (flag/score/prob/label/social/faers/lead) are REFUSED: eligibility may only see
what exists independently of the result (drug + date + what the social sources contain).
Use the SAME config on real pairs, negative controls and placebo pairs.

A pair is eligible iff, in this order (first failing reason is reported):
  after_coverage     action quarter is later than the end of every platform's observed window
  before_pre_window  no platform has an observed window that started >= W quarters before the action
  no_drug_in_data    the drug has zero docs anywhere (usually a NAME MISMATCH: plug in the shared lexicon via enrich.py)
  low_drug_volume    pooled docs mentioning the drug, in covered quarters strictly before the action quarter, < K
Platform window = longest contiguous run of quarters with >= M docs. Docs = distinct primaryid with a drug mention in structured.csv.
Run it on the ENRICHED structured file: with the 4-drug seed lexicon, forum/microblog coverage is underestimated.
"""
import csv, hashlib, json, math, re, sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from schema import quarter_of, NLP_ONLY_PLATFORMS
from panel import qi, qs

HERE = Path(__file__).parent
DEFAULT_CFG = HERE / "eligibility_config.json"
_UNHASHED = {"frozen", "frozen_at"}
FORBIDDEN_COLS = re.compile(r"flag|score|prob|label|social|faers|lead", re.I)


# ------------------------------------------------------------------ config + freeze
def load_cfg(path=None):
    path = Path(path or DEFAULT_CFG)
    return json.loads(path.read_text(encoding="utf-8"))


def cfg_hash(cfg):
    core = {k: v for k, v in cfg.items() if k not in _UNHASHED}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16]


def check_cfg(cfg):
    k_derived = math.ceil(cfg["min_a_for_derivation"] / cfg["p_min_for_derivation"])
    if cfg["min_drug_docs_pre_action"] != k_derived and not cfg.get("k_override_reason"):
        raise ValueError(f"K={cfg['min_drug_docs_pre_action']} differs from the derived {k_derived}; fill k_override_reason or fix K")


def freeze(path=None):
    path = Path(path or DEFAULT_CFG); cfg = load_cfg(path); check_cfg(cfg)
    if cfg.get("frozen"):      # frozen_at is not hashed, so a second freeze would silently rewrite the logged date
        raise SystemExit("Config is already frozen: refusing to freeze again. A change needs a logged reason and a deliberate new config file.")
    cfg["frozen"], cfg["frozen_at"] = True, datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    path.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    h = cfg_hash(cfg); Path(str(path) + ".lock").write_text(h)
    print(f"FROZEN at {cfg['frozen_at']}  hash={h}\nLog this in the proposal decision log (hash + date) before any flag file is produced.")
    return h


def verify_frozen(path=None):
    path = Path(path or DEFAULT_CFG); cfg = load_cfg(path); check_cfg(cfg)
    lock = Path(str(path) + ".lock")
    if not cfg.get("frozen") or not lock.exists():
        raise SystemExit("Config is not frozen. Run: python eligibility.py freeze  (then never edit the config).")
    if lock.read_text().strip() != cfg_hash(cfg):
        raise SystemExit("Config was edited after freezing (hash mismatch). Restore the frozen values; changes need a logged reason and a new freeze.")
    return cfg


# ------------------------------------------------------------------ scanning structured.csv
def _keys(r):
    ks = {(r.get("generic_name") or "").strip().lower(), (r.get("drugname") or "").strip().lower(), (r.get("drug_id") or "").strip().lower()}
    return {k for k in ks if k}


def scan(structured, wanted=None):
    """-> cov[(platform, qi)] = n docs ; vol[(key, platform, qi)] = n docs.  wanted = set of keys to count (None = none)."""
    cov_s, vol_s = defaultdict(set), defaultdict(set)
    with open(structured, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if not r.get("quarter") or r["platform"] in NLP_ONLY_PLATFORMS:
                continue
            q, pid, pl = qi(r["quarter"]), r["primaryid"], r["platform"]
            cov_s[(pl, q)].add(pid)
            for k in (_keys(r) & wanted if wanted else ()):
                vol_s[(k, pl, q)].add(pid)
    return {k: len(v) for k, v in cov_s.items()}, {k: len(v) for k, v in vol_s.items()}


def windows(cov, M):
    """Per platform: longest contiguous run of quarters with >= M docs (ties -> the later run). None if no such quarter."""
    out = {}
    for pl in {p for p, _ in cov}:
        qs_ok = sorted(q for (p, q), n in cov.items() if p == pl and n >= M)
        best = None; run = []
        for q in qs_ok:
            run = run + [q] if run and q == run[-1] + 1 else [q]
            if best is None or len(run) >= len(best): best = list(run)
        out[pl] = (best[0], best[-1]) if best else None
    return out


# ------------------------------------------------------------------ the rule
def evaluate(action_q, keys, win, vol, cfg):
    """-> (eligible, reason, covering_platforms, n_pre_docs)"""
    W, K = cfg["min_pre_action_quarters"], cfg["min_drug_docs_pre_action"]
    wins = {p: w for p, w in win.items() if w}
    if not wins or all(action_q > e for _, e in wins.values()):
        return 0, "after_coverage", [], 0
    covering = [p for p, (s, e) in wins.items() if action_q <= e and action_q >= s + W]
    if not covering:
        return 0, "before_pre_window", [], 0
    if not any(k in keys for (k, _, _) in vol):
        return 0, "no_drug_in_data", covering, 0
    n = sum(vol.get((k, p, q), 0) for p in covering for k in keys for q in range(wins[p][0], action_q))
    return (1, "", covering, n) if n >= K else (0, "low_drug_volume", covering, n)


def read_actions(path):
    with open(path, encoding="utf-8", newline="") as f:
        rd = csv.DictReader(f); cols = rd.fieldnames or []
        bad = [c for c in cols if FORBIDDEN_COLS.search(c)]
        if bad:
            raise SystemExit(f"Refusing actions file: outcome-like columns {bad}. Eligibility must not see flags, scores or labels.")
        miss = [c for c in ("action_id", "drug", "action_date") if c not in cols]
        if miss:
            raise SystemExit(f"actions file lacks required columns {miss}")
        return list(rd)


def run(structured, actions, out="eligibility.csv", cfg_path=None, demo=False):
    cfg = load_cfg(cfg_path) if demo else verify_frozen(cfg_path); check_cfg(cfg)
    acts = read_actions(actions)
    for a in acts:
        a["_q"] = quarter_of(a["action_date"]) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", a["action_date"] or "") else None
        a["_keys"] = {(a.get("drug_id") or "").strip().lower()} - {""} or {a["drug"].strip().lower()}
    wanted = set().union(*(a["_keys"] for a in acts)) if acts else set()
    cov, vol = scan(structured, wanted)
    win = windows(cov, cfg["min_docs_per_quarter_for_coverage"])
    h = "DEMO-NOT-FOR-RESULTS" if demo else cfg_hash(cfg)
    rows, tally = [], defaultdict(int)
    for a in acts:
        if not a["_q"]:
            ok, why, cp, n = 0, "bad_action_date", [], 0
        else:
            ok, why, cp, n = evaluate(qi(a["_q"]), a["_keys"], win, vol, cfg)
        tally[why or "ELIGIBLE"] += 1
        rows.append([a["action_id"], a["drug"], a["action_date"], a["_q"] or "", ok, why, "|".join(sorted(cp)), n, cfg["min_drug_docs_pre_action"], h])
    with open(out, "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f); w.writerow(["action_id", "drug", "action_date", "action_quarter", "eligible", "reason", "sources_covering", "n_pre_docs", "K", "config_hash"])
        w.writerows(rows)
    n_el = tally.get("ELIGIBLE", 0)
    summary = {"config_hash": h, "n_actions": len(acts), "n_eligible": n_el, "attrition": dict(tally),
               "windows": {p: (f"{qs(w[0])}..{qs(w[1])}" if w else None) for p, w in sorted(win.items())},
               "warnings": ([f"only {n_el} eligible pairs (< {cfg['min_eligible_for_inference']}): social arms are DESCRIPTIVE ONLY (gates G1/G3)"]
                            if n_el < cfg["min_eligible_for_inference"] else []) +
                           (["'no_drug_in_data' present: check drug-name matching / plug in the shared lexicon (enrich.py)"] if tally.get("no_drug_in_data") else [])}
    Path(str(out) + ".summary.json").write_text(json.dumps(summary, indent=2))
    print(json.dumps(summary, indent=2))
    return out


def show_windows(structured, cfg_path=None):
    cfg = load_cfg(cfg_path); cov, _ = scan(structured)
    for p, w in sorted(windows(cov, cfg["min_docs_per_quarter_for_coverage"]).items()):
        print(p, f"{qs(w[0])} .. {qs(w[1])}" if w else "no quarter reaches M docs")


def demo(structured, out="eligibility_DEMO.csv", cfg_path=None):
    """Plumbing check on REAL data: top-3 drugs by volume x 3 invented dates (mid-window, before window, after window)."""
    cfg = load_cfg(cfg_path); cov, _ = scan(structured); win = {p: w for p, w in windows(cov, cfg["min_docs_per_quarter_for_coverage"]).items() if w}
    cnt = defaultdict(set)
    with open(structured, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            k = (r.get("generic_name") or r.get("drugname") or "").lower()
            if k: cnt[k].add(r["primaryid"])
    top = sorted(cnt, key=lambda k: -len(cnt[k]))[:3]
    if not win or not top:
        raise SystemExit("no usable window or no drugs: check structured.csv")
    lo, hi = min(w[0] for w in win.values()), max(w[1] for w in win.values()); mid = (lo + hi) // 2
    tmp = Path(out).with_suffix(".actions.csv")
    with open(tmp, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["action_id", "drug", "action_date"])
        for d in top:
            for tag, q in (("mid", mid), ("early", lo - 8), ("late", hi + 8)):
                w.writerow([f"DEMO-{d}-{tag}", d, f"{q // 4}-{(q % 4) * 3 + 1:02d}-15"])
    print("DEMO ONLY: invented dates on real drug names. Expect per drug: mid -> eligible, early -> before_pre_window, late -> after_coverage.")
    return run(structured, str(tmp), out, cfg_path, demo=True)


if __name__ == "__main__":
    a = sys.argv[1:]
    if not a: sys.exit(__doc__)
    cmd, rest = a[0], a[1:]
    def opt(n, d=None):
        if n in rest:
            i = rest.index(n); v = rest[i + 1]; del rest[i:i + 2]; return v
        return d
    cfgp = opt("--config")
    if cmd == "freeze":
        if rest:       # e.g. `freeze --help` used to be ignored and then froze the config
            sys.exit(f"freeze takes no arguments except --config <file>; got: {' '.join(rest)}. Nothing was changed.")
        freeze(cfgp)
    elif cmd == "windows": show_windows(opt("--structured"), cfgp)
    elif cmd == "run": run(opt("--structured"), opt("--actions"), opt("--out", "eligibility.csv"), cfgp)
    elif cmd == "demo": demo(opt("--structured"), opt("--out", "eligibility_DEMO.csv"), cfgp)
    else: sys.exit(__doc__)
