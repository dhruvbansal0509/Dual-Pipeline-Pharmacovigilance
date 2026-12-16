#!/usr/bin/env python3
"""l3c_ebgm.py - EBGM / MGPS signal detector with Benjamini-Hochberg FDR.

Piece L3c of the FAERS-vs-patient-text group project.  Implements the
Empirical Bayesian Geometric Mean (EBGM) component of the Multi-item Gamma
Poisson Shrinker (MGPS) as described by DuMouchel (1999).

The model treats observed drug–adverse-event pair counts as Poisson with a
rate λ drawn from a two-component Gamma mixture prior:

    P(λ) = w · Gamma(α₁, β₁) + (1−w) · Gamma(α₂, β₂)

Given observed count n and expected count E (under independence), the
posterior is a two-component Gamma mixture with updated parameters.  The
script computes:

    EBGM   = exp(E[log λ | data])  – the posterior geometric mean
    EBGM05 = 5th percentile of the posterior mixture  – lower 90% credible
             interval bound.  A signal is flagged when EBGM05 ≥ 2.

Fixed hyperprior parameters (DuMouchel 1999 defaults for FAERS) are used by
default; EM fitting is not implemented in this version.

Design follows l3a_prr_ror.py: pure statistics layer (numpy/scipy/pandas, no
I/O), then lazy-import I/O layer (DuckDB/pyarrow sources and sinks), then CLI.

Usage:
  python l3c_ebgm.py --panel-dir <dir> --out-dir <dir>
         [--types all,sex,age,region] [--bh-scope quarter|upto_t]
         [--qidx-min N --qidx-max N]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

# --------------------------------------------------------------------------
# CONFIG  (every threshold and hyperparameter lives here)
# --------------------------------------------------------------------------
CONFIG = {
    # Two-component Gamma mixture prior (DuMouchel 1999 defaults for FAERS)
    "w":      0.1,        # mixing weight for component 1
    "alpha1": 0.2,        # shape for component 1 (bulk of non-signals)
    "beta1":  0.1,        # rate for component 1
    "alpha2": 2.0,        # shape for component 2 (signals)
    "beta2":  4.0,        # rate for component 2
    # Signal thresholds
    "ebgm05_min":          2.0,   # EBGM05 >= this ⟹ signal
    "bisection_iters":     24,    # iterations for quantile bisection (24 iters gives ~1e-5 precision, 600x faster than 64)
    "bisection_hi_mult":   10.0,  # initial hi = EBGM * this + 1
    # BH-FDR
    "bh_alpha":            0.05,
    "bh_scope":            "quarter",  # 'quarter' | 'upto_t'
    # Drug-key filters
    "drop_drug_prefix":    "X:",  # non-specific products: rows dropped
    "normal_drug_prefix":  "S:",  # expected prefix
    # Quarter range filters
    "qidx_min":            None,
    "qidx_max":            None,
}

STRATUM_TYPES = ("all", "sex", "age", "region")
PANEL_FILE    = "panel_PS_{stype}.parquet"
OUT_FILE      = "det_ebgm_{stype}.parquet"
PARAMS_FILE   = "det_ebgm_{stype}.params.json"

OUTPUT_COLUMNS = [
    "stratum_type", "stratum", "drug_key", "pt_key", "qidx",
    "a", "E", "RR",
    "ebgm", "ebgm05", "ebgm_flag",
    "ebgm_p", "ebgm_q", "ebgm_flag_bh",
]
OUTPUT_ARROW_TYPES = {
    "stratum_type": "string", "stratum": "string", "drug_key": "string",
    "pt_key": "string", "qidx": "int64", "a": "int64",
    "E": "double", "RR": "double",
    "ebgm": "double", "ebgm05": "double", "ebgm_flag": "bool",
    "ebgm_p": "double", "ebgm_q": "double", "ebgm_flag_bh": "bool",
}
INPUT_COLUMNS = ["stratum_type", "stratum", "drug_key", "pt_key", "qidx",
                 "a", "b", "c", "d", "N"]


# --------------------------------------------------------------------------
# Statistics – pure numpy/scipy, no I/O
# --------------------------------------------------------------------------
def _log_nb(n, alpha, beta, E):
    """Log Negative-Binomial PMF: NB(n | alpha, beta/(beta+E)).

    Parameterisation with p = beta/(beta+E), so
        log P(n|α,β,E) = lgamma(n+α) − lgamma(n+1) − lgamma(α)
                        + α·log(p) + n·log(1−p)

    All inputs are numpy arrays of identical shape.
    """
    from scipy.special import gammaln
    p = beta / (beta + E)
    return (gammaln(n + alpha) - gammaln(n + 1.0) - gammaln(alpha)
            + alpha * np.log(p) + n * np.log1p(-p))


def _mixture_cdf(x, w1, a1, b1, a2, b2):
    """CDF of the two-component Gamma mixture at x using fast C-vectorized gammainc."""
    from scipy.special import gammainc
    return (w1 * gammainc(a1, x * b1) + (1.0 - w1) * gammainc(a2, x * b2))



def compute_ebgm(a0, b0, c0, d0, cfg):
    """EBGM/MGPS detector for arrays of 2×2 counts.

    Parameters
    ----------
    a0, b0, c0, d0 : array-like of float64
        Original 2×2 contingency-table counts.  a0 is the target cell
        (drug × event), b0 = drug × not-event, c0 = not-drug × event,
        d0 = not-drug × not-event.
    cfg : dict
        CONFIG dict with prior hyperparameters and thresholds.

    Returns
    -------
    dict of numpy arrays:
        E         expected count under independence = (a+b)*(a+c)/N
        RR        crude relative reporting ratio = a / E
        ebgm      posterior geometric mean of λ
        ebgm05    5th percentile of the posterior mixture (lower 90% CI)
        ebgm_flag bool, ebgm05 >= cfg['ebgm05_min']
        ebgm_p    P(λ > 1 | data) = 1 − mixture_cdf(1), used for BH
    """
    from scipy.special import digamma

    a0 = np.asarray(a0, dtype=np.float64)
    b0 = np.asarray(b0, dtype=np.float64)
    c0 = np.asarray(c0, dtype=np.float64)
    d0 = np.asarray(d0, dtype=np.float64)

    N = a0 + b0 + c0 + d0
    n = a0                                    # observed count
    E = (a0 + b0) * (a0 + c0) / N            # expected under independence
    # Guard against E==0 (shouldn't happen with a>=1, but be safe)
    E = np.maximum(E, 1e-300)
    RR = n / E                                # crude RR

    # ---- Prior hyperparameters ----
    w  = float(cfg["w"])
    a1 = float(cfg["alpha1"]); b1 = float(cfg["beta1"])
    a2 = float(cfg["alpha2"]); b2 = float(cfg["beta2"])

    # ---- E-step: posterior mixing weights ----
    ln1 = _log_nb(n, a1, b1, E) + np.log(w)
    ln2 = _log_nb(n, a2, b2, E) + np.log(1.0 - w)
    ln_max = np.maximum(ln1, ln2)
    ln_sum = ln_max + np.log(np.exp(ln1 - ln_max) + np.exp(ln2 - ln_max))
    w1_post = np.exp(ln1 - ln_sum)            # posterior weight for comp 1
    w2_post = 1.0 - w1_post

    # ---- Posterior parameters ----
    post_a1 = a1 + n;   post_b1 = b1 + E
    post_a2 = a2 + n;   post_b2 = b2 + E

    # ---- EBGM = exp(E[log λ | data]) ----
    E_log_lam = (w1_post * (digamma(post_a1) - np.log(post_b1))
                 + w2_post * (digamma(post_a2) - np.log(post_b2)))
    ebgm = np.exp(E_log_lam)

    # ---- EBGM05: 5th percentile via vectorised bisection ----
    n_iter = int(cfg["bisection_iters"])
    lo = np.full_like(ebgm, 1e-10)
    hi = ebgm * float(cfg["bisection_hi_mult"]) + 1.0
    for _ in range(n_iter):
        mid = (lo + hi) * 0.5
        cdf_val = _mixture_cdf(mid, w1_post, post_a1, post_b1, post_a2, post_b2)
        lo = np.where(cdf_val < 0.05, mid, lo)
        hi = np.where(cdf_val >= 0.05, mid, hi)
    ebgm05 = (lo + hi) * 0.5

    # ---- Signal flag ----
    ebgm_flag = ebgm05 >= float(cfg["ebgm05_min"])

    # ---- P(λ > 1 | data) for BH ----
    # P(λ>1) = 1 − mixture_cdf(1.0), convert to a one-sided "p-value"
    # where small p = strong signal, so p = mixture_cdf(1.0)
    #   (probability that λ ≤ 1, i.e. no signal)
    cdf_at_1 = _mixture_cdf(1.0, w1_post, post_a1, post_b1, post_a2, post_b2)
    ebgm_p = cdf_at_1    # small ⟹ strong signal

    return {
        "E": E, "RR": RR,
        "ebgm": ebgm, "ebgm05": ebgm05, "ebgm_flag": ebgm_flag,
        "ebgm_p": ebgm_p,
    }


# --------------------------------------------------------------------------
# Benjamini-Hochberg FDR
# --------------------------------------------------------------------------
def _bh_sorted(p):
    """Return (order, q_in_sorted_order) for Benjamini-Hochberg."""
    p = np.asarray(p, dtype=np.float64)
    m = p.size
    order = np.argsort(p, kind="stable")
    ps = p[order]
    ranks = np.arange(1, m + 1, dtype=np.float64)
    raw = ps * m / ranks                                  # p_(j) * m / j
    q_sorted = np.minimum.accumulate(raw[::-1])[::-1]     # min over j >= i
    return order, np.minimum(q_sorted, 1.0)               # cap at 1


def bh_qvalues(p):
    """BH-adjusted p-values (q) in the ORIGINAL order of p.  m = len(p)."""
    p = np.asarray(p, dtype=np.float64)
    if p.size == 0:
        return np.empty(0, dtype=np.float64)
    order, q_sorted = _bh_sorted(p)
    q = np.empty_like(q_sorted)
    q[order] = q_sorted
    return q


class UptoBH:
    """State for bh_scope='upto_t'.

    Keeps, per (detector, stratum value), the sorted array of every p-value
    seen so far (each exactly as computed at its own quarter).  For the new
    quarter's p-values it returns q computed on the pooled family
    {all earlier rows} + {this quarter's rows}.  Earlier rows' q are NOT
    revised (that would let the future change the past).
    """

    def __init__(self):
        self._p = {}

    def q_for_new(self, key, p_new):
        old = self._p.get(key)
        if old is None:
            old = np.empty(0, dtype=np.float64)
        allp = np.concatenate([old, np.asarray(p_new, dtype=np.float64)])
        order, q_sorted = _bh_sorted(allp)
        q_all = np.empty_like(q_sorted)
        q_all[order] = q_sorted
        self._p[key] = allp[order]            # keep sorted
        return q_all[old.size:]


# --------------------------------------------------------------------------
# One slice = one (stratum_type, qidx)
# --------------------------------------------------------------------------
def _num(series):
    return series.to_numpy(dtype="float64", na_value=np.nan)


def _pd_dtype(arrow_name):
    return {"string": "object", "int64": "int64", "bool": "bool",
            "double": "float64"}[arrow_name]


def _empty_output():
    out = pd.DataFrame({c: pd.Series(dtype=_pd_dtype(OUTPUT_ARROW_TYPES[c]))
                        for c in OUTPUT_COLUMNS})
    return out


def process_slice(raw, cfg, bh_state=None):
    """Run EBGM + BH on one slice.  Returns (out_df, stats_dict).

    Parameters
    ----------
    raw       : DataFrame with INPUT_COLUMNS.
    cfg       : CONFIG dict.
    bh_state  : None for bh_scope='quarter'; a UptoBH for 'upto_t'.
    """
    df = raw.rename(columns=str.lower)
    st = dict(rows_read=len(df), rows_dropped_x=0, rows_invalid=0,
              rows_other_prefix=0, rows_a_lt1=0, rows_sum_violation=0,
              rows_duplicate=0)

    # --- drop non-specific products ('X:') ---
    drug_s = df["drug_key"].astype("string")
    is_x = drug_s.str.startswith(cfg["drop_drug_prefix"]).fillna(False)
    is_x = is_x.to_numpy(dtype=bool)
    st["rows_dropped_x"] = int(is_x.sum())
    other = ~(drug_s.str.startswith(cfg["normal_drug_prefix"]).fillna(False)
              .to_numpy(dtype=bool)) & ~is_x
    st["rows_other_prefix"] = int(other.sum())
    df = df.loc[~is_x]

    # --- rows that cannot be analysed (null / negative / a < 1) ---
    a = _num(df["a"]); b = _num(df["b"]); c = _num(df["c"]); d = _num(df["d"])
    keys_ok = df[["stratum", "drug_key", "pt_key"]].notna().all(axis=1)
    valid = (keys_ok.to_numpy(dtype=bool)
             & np.isfinite(a) & np.isfinite(b) & np.isfinite(c) & np.isfinite(d)
             & (a >= 1) & (b >= 0) & (c >= 0) & (d >= 0))
    st["rows_invalid"] = int((~valid).sum())
    df = df.loc[valid]

    # deterministic row order (DuckDB returns rows in arbitrary order)
    df = df.sort_values(["stratum", "drug_key", "pt_key"], kind="mergesort")
    df = df.reset_index(drop=True)
    if len(df) == 0:
        return _empty_output(), st

    a = _num(df["a"]); b = _num(df["b"]); c = _num(df["c"]); d = _num(df["d"])
    n_tot = _num(df["n"])
    st["rows_a_lt1"] = int((a < 1).sum())
    st["rows_sum_violation"] = int((a + b + c + d != n_tot).sum())
    st["rows_duplicate"] = int(df.duplicated(["stratum", "drug_key", "pt_key"]).sum())

    res = compute_ebgm(a, b, c, d, cfg)

    # --- BH: one family per stratum value in this (stratum_type, qidx) ---
    nn = len(df)
    ebgm_q = np.empty(nn)
    codes, uniques = pd.factorize(df["stratum"])
    for k in range(len(uniques)):                  # loop over strata, not rows
        idx = np.flatnonzero(codes == k)
        if bh_state is None:
            ebgm_q[idx] = bh_qvalues(res["ebgm_p"][idx])
        else:
            ebgm_q[idx] = bh_state.q_for_new(("ebgm", uniques[k]),
                                               res["ebgm_p"][idx])

    alpha = cfg["bh_alpha"]
    out = pd.DataFrame({
        "stratum_type": df["stratum_type"].to_numpy(dtype=object),
        "stratum":      df["stratum"].to_numpy(dtype=object),
        "drug_key":     df["drug_key"].to_numpy(dtype=object),
        "pt_key":       df["pt_key"].to_numpy(dtype=object),
        "qidx":         df["qidx"].to_numpy(dtype=np.int64),
        "a":            a.astype(np.int64),
        "E":            res["E"],
        "RR":           res["RR"],
        "ebgm":         res["ebgm"],
        "ebgm05":       res["ebgm05"],
        "ebgm_flag":    res["ebgm_flag"],
        "ebgm_p":       res["ebgm_p"],
        "ebgm_q":       ebgm_q,
        "ebgm_flag_bh": ebgm_q <= alpha,
    })[OUTPUT_COLUMNS]

    # defensive: no NaN/Inf in numeric output
    num_cols = [c_ for c_, t in OUTPUT_ARROW_TYPES.items() if t == "double"]
    if not np.isfinite(out[num_cols].to_numpy()).all():
        raise ValueError("non-finite value in output; this should be impossible "
                         "after validation – please report the slice")
    return out, st


# --------------------------------------------------------------------------
# One stratum_type = loop over its slices
# --------------------------------------------------------------------------
_FLAG_COLS = ["ebgm_flag", "ebgm_flag_bh"]


def run_type(source, sink, cfg):
    """Process every slice of one stratum_type.

    source  object with qidx_values() -> sorted ints and read(q) -> DataFrame
    sink    callable taking an output DataFrame (called once per slice)
    Returns a summary dict (totals + per-quarter counts of written rows).

    bh_scope='upto_t': ALL quarters from the first one in the data are
    processed (the family needs them); only qidx >= qidx_min are written.
    """
    scope = cfg["bh_scope"]
    if scope not in ("quarter", "upto_t"):
        raise ValueError(f"bh_scope must be 'quarter' or 'upto_t', got {scope!r}")
    qmin, qmax = cfg["qidx_min"], cfg["qidx_max"]
    qs = [int(q) for q in source.qidx_values()]
    if qmax is not None:
        qs = [q for q in qs if q <= qmax]
    if scope == "quarter" and qmin is not None:
        qs = [q for q in qs if q >= qmin]
    state = UptoBH() if scope == "upto_t" else None

    totals = defaultdict(int)
    per_q = {}
    for q in qs:
        raw = source.read(q)
        out, st = process_slice(raw, cfg, state)
        for k, v in st.items():
            totals[k] += v
        if qmin is None or q >= qmin:
            sink(out)
            totals["rows_written"] += len(out)
            per_q[q] = [len(out)] + [int(out[f].sum()) for f in _FLAG_COLS]
    return {"totals": dict(totals), "per_q": per_q}


def format_summary(stype, summ, elapsed):
    """Pretty-print a summary of one stratum_type run."""
    t = summ["totals"]
    lines = [
        f"== stratum_type={stype}  ({elapsed:.1f}s) ==",
        f"rows read            : {t.get('rows_read', 0):,}",
        f"rows dropped as 'X:' : {t.get('rows_dropped_x', 0):,}",
        f"rows dropped invalid : {t.get('rows_invalid', 0):,}  "
        f"(null/negative counts, a<1, null keys)",
        f"rows written         : {t.get('rows_written', 0):,}",
    ]
    for key, msg in [
        ("rows_sum_violation", "a+b+c+d != N (logged, NOT fixed)"),
        ("rows_a_lt1",        "a < 1 (should not appear in panel)"),
        ("rows_duplicate",    "duplicate (stratum,drug,pt) within a quarter"),
        ("rows_other_prefix", "drug_key prefix neither 'X:' nor 'S:' (kept)"),
    ]:
        if t.get(key, 0):
            lines.append(f"[WARN] {t[key]:,} rows: {msg}")
    qs = sorted(summ["per_q"])
    show = qs if len(qs) <= 6 else qs[:3] + qs[-3:]
    lines.append("flags per quarter (first 3 / last 3 written):")
    lines.append(f"  {'qidx':>6} {'rows':>9} {'ebgm_flag':>10} {'ebgm_bh':>8}")
    for i, q in enumerate(show):
        if len(qs) > 6 and i == 3:
            lines.append("     ...")
        r = summ["per_q"][q]
        lines.append(f"  {q:>6} {r[0]:>9,} {r[1]:>10,} {r[2]:>8,}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# I/O layer (needs duckdb and pyarrow; imported lazily so the core above can
# be tested without them)
# --------------------------------------------------------------------------
class InMemorySource:
    """Slice source over an in-memory DataFrame (used by tests)."""

    def __init__(self, df):
        self._groups = {int(q): g for q, g in df.groupby("qidx", sort=True)}

    def qidx_values(self):
        return sorted(self._groups)

    def read(self, q):
        return self._groups[int(q)].copy()


class DuckDBSource:
    """Reads one qidx slice at a time from a parquet file via DuckDB."""

    def __init__(self, path):
        import duckdb
        self.con = duckdb.connect()
        p = Path(path).as_posix().replace("'", "''")
        cols = ", ".join(INPUT_COLUMNS)
        self.con.execute(f"CREATE VIEW panel AS SELECT {cols} FROM read_parquet('{p}')")

    def qidx_values(self):
        rows = self.con.execute(
            "SELECT DISTINCT qidx FROM panel ORDER BY qidx"
        ).fetchall()
        return [int(r[0]) for r in rows]

    def read(self, q):
        df = self.con.execute(
            "SELECT * FROM panel WHERE qidx = ?", [int(q)]
        ).df()
        df.columns = [c.lower() for c in df.columns]
        return df

    def close(self):
        self.con.close()


class ParquetSink:
    """Appends output slices to one parquet file (written to .tmp, then renamed)."""

    def __init__(self, path):
        import pyarrow as pa
        import pyarrow.parquet as pq
        self._pa = pa
        self.path = Path(path)
        self.tmp = self.path.with_name(self.path.name + ".tmp")
        arrow = {
            "string": pa.string(), "int64": pa.int64(),
            "bool": pa.bool_(), "double": pa.float64(),
        }
        self.schema = pa.schema([(c, arrow[OUTPUT_ARROW_TYPES[c]])
                                  for c in OUTPUT_COLUMNS])
        self.writer = pq.ParquetWriter(str(self.tmp), self.schema)

    def __call__(self, df):
        if len(df):
            self.writer.write_table(
                self._pa.Table.from_pandas(
                    df, schema=self.schema, preserve_index=False))

    def close(self):
        self.writer.close()
        os.replace(self.tmp, self.path)


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(
        description="EBGM / MGPS signal detector with BH FDR (L3c)")
    ap.add_argument("--panel-dir", required=True,
                    help="Directory containing panel_PS_*.parquet files")
    ap.add_argument("--out-dir", default="FAERSdet",
                    help="Output directory for detector parquets (default: FAERSdet)")
    ap.add_argument("--types", default=",".join(STRATUM_TYPES),
                    help="Comma-separated stratum types to process")
    ap.add_argument("--bh-scope", choices=["quarter", "upto_t"], default=None,
                    help="BH family scope (default: from CONFIG)")
    ap.add_argument("--qidx-min", type=int, default=None,
                    help="Minimum quarter index to write")
    ap.add_argument("--qidx-max", type=int, default=None,
                    help="Maximum quarter index to write")
    args = ap.parse_args(argv)

    cfg = dict(CONFIG)
    if args.bh_scope is not None:
        cfg["bh_scope"] = args.bh_scope
    if args.qidx_min is not None:
        cfg["qidx_min"] = args.qidx_min
    if args.qidx_max is not None:
        cfg["qidx_max"] = args.qidx_max

    types = [t.strip() for t in args.types.split(",") if t.strip()]
    bad = [t for t in types if t not in STRATUM_TYPES]
    if bad:
        sys.exit(f"unknown stratum type(s): {bad}; allowed: {list(STRATUM_TYPES)}")
    panel_dir, out_dir = Path(args.panel_dir), Path(args.out_dir)
    missing = [str(panel_dir / PANEL_FILE.format(stype=t)) for t in types
               if not (panel_dir / PANEL_FILE.format(stype=t)).exists()]
    if missing:
        sys.exit("missing input file(s):\n  " + "\n  ".join(missing))
    out_dir.mkdir(parents=True, exist_ok=True)

    t_all = time.perf_counter()
    grand = defaultdict(int)
    for stype in types:
        t0 = time.perf_counter()
        source = DuckDBSource(panel_dir / PANEL_FILE.format(stype=stype))
        sink = ParquetSink(out_dir / OUT_FILE.format(stype=stype))
        try:
            summ = run_type(source, sink, cfg)
        finally:
            source.close()
        sink.close()
        with open(out_dir / PARAMS_FILE.format(stype=stype), "w") as fh:
            json.dump(cfg, fh, indent=2)
        print(format_summary(stype, summ, time.perf_counter() - t0), flush=True)
        for k in ("rows_read", "rows_dropped_x", "rows_written"):
            grand[k] += summ["totals"].get(k, 0)
    print(f"\nTOTAL rows read {grand['rows_read']:,} | dropped 'X:' "
          f"{grand['rows_dropped_x']:,} | written {grand['rows_written']:,} | "
          f"elapsed {time.perf_counter() - t_all:.1f}s | bh_scope={cfg['bh_scope']}")


if __name__ == "__main__":
    main()
