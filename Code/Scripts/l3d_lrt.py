#!/usr/bin/env python3
"""l3d_lrt.py - Likelihood Ratio Test (LRT) detector with FDR control.

Piece L3d of the FAERS-vs-patient-text group project.  Reads the cumulative
2×2 panel (one row = drug × adverse-event term × quarter), one
(stratum_type, qidx) slice at a time through DuckDB, and writes one parquet
per stratum_type to the output folder.

The LRT tests whether the observed count for a drug-event pair is
significantly greater than expected under independence, using a Poisson
model.  The test statistic is the log-likelihood ratio:

    LLR = 2 * (a * log(a / E) - (a - E))

where E = (a+b)*(a+c) / N is the expected count under H₀: independence.

p-values may be obtained via:
  1.  Chi-squared approximation (default):  LLR ~ χ²(1)  under H₀.
  2.  Monte-Carlo null (optional):  simulate B draws from Poisson(E),
      compute LLR for each, p = (#{LLR_sim ≥ LLR_obs} + 1) / (B + 1).

FDR control is by Benjamini-Hochberg per (stratum, quarter) or upto_t.

Design: the statistics layer (compute_lrt, bh_qvalues, process_slice)
is pure numpy/scipy/pandas and knows nothing about files.  DuckDB and
pyarrow are imported lazily, only by the I/O classes at the bottom.

Usage:
  python l3d_lrt.py --panel-dir <dir> --out-dir <dir>
         [--types all,sex,age,region] [--bh-scope quarter|upto_t]
         [--mc-null] [--mc-B 10000]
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
from scipy.stats import chi2 as _chi2_dist, poisson

# --------------------------------------------------------------------------
# CONFIG  (every threshold lives here; defaults are those of the brief)
# --------------------------------------------------------------------------
CONFIG = {
    "lrt_min_a": 3,             # minimum observed count
    "mc_null": False,           # True -> Monte Carlo null; False -> chi2
    "mc_B": 10000,              # number of MC simulations
    "mc_seed": 42,              # RNG seed for MC
    "bh_alpha": 0.05,           # flag_bh: q <= this
    "bh_scope": "quarter",      # 'quarter' | 'upto_t'
    "drop_drug_prefix": "X:",   # non-specific products: rows dropped
    "normal_drug_prefix": "S:", # only used to count/warn on unknown prefixes
    "lrt_flag_alpha": 0.05,     # lrt_flag: p < this (before BH)
    "qidx_min": None,           # None = no lower bound
    "qidx_max": None,           # None = no upper bound
}

STRATUM_TYPES = ("all", "sex", "age", "region")
PANEL_FILE = "panel_PS_{stype}.parquet"
OUT_FILE = "det_lrt_{stype}.parquet"
PARAMS_FILE = "det_lrt_{stype}.params.json"

OUTPUT_COLUMNS = [
    "stratum_type", "stratum", "drug_key", "pt_key", "qidx",
    "a", "E", "RR", "lrt_llr", "lrt_p", "lrt_q",
    "lrt_flag", "lrt_flag_bh",
]
OUTPUT_ARROW_TYPES = {
    "stratum_type": "string", "stratum": "string", "drug_key": "string",
    "pt_key": "string", "qidx": "int64", "a": "int64",
    "E": "double", "RR": "double", "lrt_llr": "double",
    "lrt_p": "double", "lrt_q": "double",
    "lrt_flag": "bool", "lrt_flag_bh": "bool",
}
INPUT_COLUMNS = ["stratum_type", "stratum", "drug_key", "pt_key", "qidx",
                 "a", "b", "c", "d", "N"]


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------
def compute_lrt(a0, b0, c0, d0, cfg):
    """Likelihood Ratio Test for arrays of 2×2 counts.

    Parameters
    ----------
    a0, b0, c0, d0 : array-like
        Original 2×2 cell counts.  a0 is the observed count for the
        drug-event pair; b0, c0, d0 complete the table.
    cfg : dict
        Configuration dict (see CONFIG).

    Returns
    -------
    dict of equal-length numpy arrays:
        E      - expected count under H₀ independence
        RR     - relative risk  a / E
        lrt_llr - 2 * (a * log(a/E) - (a - E))
        lrt_p  - p-value (chi2 or MC)
        lrt_flag - p < lrt_flag_alpha
    """
    a0 = np.asarray(a0, dtype=np.float64)
    b0 = np.asarray(b0, dtype=np.float64)
    c0 = np.asarray(c0, dtype=np.float64)
    d0 = np.asarray(d0, dtype=np.float64)

    N = a0 + b0 + c0 + d0
    E = (a0 + b0) * (a0 + c0) / N
    RR = np.where(E > 0, a0 / E, 0.0)

    # Appendix A2: Exact Poisson LLR and exact one-sided Poisson p-value
    with np.errstate(divide='ignore', invalid='ignore'):
        llr = a0 * np.log(a0 / E) + (N - a0) * np.log((N - a0) / (N - E))
    lrt_llr = 2.0 * np.where(a0 > E, llr, 0.0)

    # Exact one-sided Poisson tail P(X >= a | lambda = 1)
    lrt_p = poisson.sf(a0 - 1.0, E)

    lrt_flag = lrt_p < cfg["lrt_flag_alpha"]

    return {
        "E": E,
        "RR": RR,
        "lrt_llr": lrt_llr,
        "lrt_p": lrt_p,
        "lrt_flag": lrt_flag,
    }


def _mc_pvalue(a_obs, E, llr_obs, cfg):
    """Monte-Carlo p-values for the Poisson LRT.

    For each element, simulate B draws from Poisson(E_i), compute
    LLR for each draw, and p = (#{LLR_sim >= LLR_obs} + 1) / (B + 1).

    Vectorised over all elements: we generate a (B, n) matrix of
    Poisson draws.  This is memory-heavy for large n; for production
    use the chi2 approximation.
    """
    B = int(cfg["mc_B"])
    rng = np.random.default_rng(cfg["mc_seed"])
    n = len(a_obs)
    # (B, n) matrix of Poisson draws
    sims = rng.poisson(lam=E, size=(B, n)).astype(np.float64)

    # LLR for simulated values: 2*(sim*log(sim/E) - (sim - E))
    # When sim == 0: LLR = 2*E  (limiting case)
    E_broad = E[np.newaxis, :]          # (1, n)
    safe = sims > 0
    log_ratio = np.zeros_like(sims)
    log_ratio[safe] = np.log(sims[safe] / np.broadcast_to(E_broad, sims.shape)[safe])
    llr_sim = 2.0 * (sims * log_ratio - (sims - E_broad))
    # When sim == 0: llr_sim should be 2*E
    llr_sim[~safe] = 2.0 * E_broad.broadcast_to(sims.shape)[~safe]

    # p = (count of LLR_sim >= LLR_obs + 1) / (B + 1)
    exceed = (llr_sim >= llr_obs[np.newaxis, :]).sum(axis=0)   # (n,)
    p = (exceed + 1.0) / (B + 1.0)
    return p


# --------------------------------------------------------------------------
# BH FDR  (identical logic to l3a_prr_ror.py)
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


def _empty_output():
    out = pd.DataFrame({c: pd.Series(dtype=_pd_dtype(OUTPUT_ARROW_TYPES[c]))
                        for c in OUTPUT_COLUMNS})
    return out


def _pd_dtype(arrow_name):
    return {"string": "object", "int64": "int64", "bool": "bool",
            "double": "float64"}[arrow_name]


def process_slice(raw, cfg, bh_state=None):
    """Run LRT detector + BH on one slice.  Returns (out_df, stats_dict).

    Parameters
    ----------
    raw : DataFrame
        Must contain INPUT_COLUMNS (any column-name case).
    cfg : dict
        Configuration dict (see CONFIG).
    bh_state : None | UptoBH
        None for bh_scope='quarter'; a UptoBH instance for 'upto_t'.

    Returns
    -------
    out_df : DataFrame
        Detector results with OUTPUT_COLUMNS.
    stats : dict
        Diagnostic counts for logging / params JSON.
    """
    df = raw.rename(columns=str.lower)
    st = dict(rows_read=len(df), rows_dropped_x=0, rows_invalid=0,
              rows_other_prefix=0, rows_a_lt_min=0, rows_sum_violation=0,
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

    # --- drop rows with a < lrt_min_a (need a >= 3 for meaningful LRT) ---
    a = _num(df["a"])
    min_a = cfg["lrt_min_a"]
    keep = a >= min_a
    st["rows_a_lt_min"] = int((~keep).sum())
    df = df.loc[keep]

    # deterministic row order (DuckDB returns rows in arbitrary order)
    df = df.sort_values(["stratum", "drug_key", "pt_key"], kind="mergesort")
    df = df.reset_index(drop=True)
    if len(df) == 0:
        return _empty_output(), st

    a = _num(df["a"]); b = _num(df["b"]); c = _num(df["c"]); d = _num(df["d"])
    n_tot = _num(df["n"])
    st["rows_sum_violation"] = int((a + b + c + d != n_tot).sum())   # logged only
    st["rows_duplicate"] = int(df.duplicated(["stratum", "drug_key", "pt_key"]).sum())

    res = compute_lrt(a, b, c, d, cfg)

    # --- BH: one family per stratum value in this (stratum_type, qidx) ---
    n = len(df)
    lrt_q = np.empty(n)
    codes, uniques = pd.factorize(df["stratum"])
    for k in range(len(uniques)):                  # loop over strata, not rows
        idx = np.flatnonzero(codes == k)
        if bh_state is None:
            lrt_q[idx] = bh_qvalues(res["lrt_p"][idx])
        else:
            lrt_q[idx] = bh_state.q_for_new(("lrt", uniques[k]), res["lrt_p"][idx])

    alpha = cfg["bh_alpha"]
    out = pd.DataFrame({
        "stratum_type": df["stratum_type"].to_numpy(dtype=object),
        "stratum": df["stratum"].to_numpy(dtype=object),
        "drug_key": df["drug_key"].to_numpy(dtype=object),
        "pt_key": df["pt_key"].to_numpy(dtype=object),
        "qidx": df["qidx"].to_numpy(dtype=np.int64),
        "a": a.astype(np.int64),
        "E": res["E"],
        "RR": res["RR"],
        "lrt_llr": res["lrt_llr"],
        "lrt_p": res["lrt_p"],
        "lrt_q": lrt_q,
        "lrt_flag": res["lrt_flag"],
        "lrt_flag_bh": lrt_q <= alpha,
    })[OUTPUT_COLUMNS]

    num_cols = [c_ for c_, t in OUTPUT_ARROW_TYPES.items() if t == "double"]
    if not np.isfinite(out[num_cols].to_numpy()).all():       # defensive
        raise ValueError("non-finite value in output; this should be impossible "
                         "after validation - please report the slice")
    return out, st


# --------------------------------------------------------------------------
# One stratum_type = loop over its slices
# --------------------------------------------------------------------------
_FLAG_COLS = ["lrt_flag", "lrt_flag_bh"]


def run_type(source, sink, cfg):
    """Process every slice of one stratum_type.

    Parameters
    ----------
    source : object
        Must expose qidx_values() -> sorted ints and read(q) -> DataFrame.
    sink : callable
        Called with an output DataFrame once per slice.
    cfg : dict
        Configuration dict.

    Returns
    -------
    dict
        Summary with totals and per-quarter flag counts.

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
    """Human-readable summary string for one stratum_type run."""
    t = summ["totals"]
    lines = [f"== stratum_type={stype}  ({elapsed:.1f}s) ==",
             f"rows read            : {t.get('rows_read', 0):,}",
             f"rows dropped as 'X:' : {t.get('rows_dropped_x', 0):,}",
             f"rows dropped invalid : {t.get('rows_invalid', 0):,}  (null/negative counts, a<1, null keys)",
             f"rows dropped a<min   : {t.get('rows_a_lt_min', 0):,}  (a < lrt_min_a)",
             f"rows written         : {t.get('rows_written', 0):,}"]
    for key, msg in [("rows_sum_violation", "a+b+c+d != N (logged, NOT fixed)"),
                     ("rows_duplicate", "duplicate (stratum,drug,pt) within a quarter"),
                     ("rows_other_prefix", "drug_key prefix neither 'X:' nor 'S:' (kept)")]:
        if t.get(key, 0):
            lines.append(f"[WARN] {t[key]:,} rows: {msg}")
    qs = sorted(summ["per_q"])
    show = qs if len(qs) <= 6 else qs[:3] + qs[-3:]
    lines.append("flags per quarter (first 3 / last 3 written):")
    lines.append(f"  {'qidx':>6} {'rows':>9} {'lrt_flag':>9} {'lrt_bh':>8}")
    for i, q in enumerate(show):
        if len(qs) > 6 and i == 3:
            lines.append("     ...")
        r = summ["per_q"][q]
        lines.append(f"  {q:>6} {r[0]:>9,} {r[1]:>9,} {r[2]:>8,}")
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
        rows = self.con.execute("SELECT DISTINCT qidx FROM panel ORDER BY qidx").fetchall()
        return [int(r[0]) for r in rows]

    def read(self, q):
        df = self.con.execute("SELECT * FROM panel WHERE qidx = ?", [int(q)]).df()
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
        arrow = {"string": pa.string(), "int64": pa.int64(),
                 "bool": pa.bool_(), "double": pa.float64()}
        self.schema = pa.schema([(c, arrow[OUTPUT_ARROW_TYPES[c]])
                                 for c in OUTPUT_COLUMNS])
        self.writer = pq.ParquetWriter(str(self.tmp), self.schema)

    def __call__(self, df):
        if len(df):
            self.writer.write_table(
                self._pa.Table.from_pandas(df, schema=self.schema, preserve_index=False))

    def close(self):
        self.writer.close()
        os.replace(self.tmp, self.path)


# --------------------------------------------------------------------------
# Command line
# --------------------------------------------------------------------------
def main(argv=None):
    """CLI entry point for the LRT detector."""
    ap = argparse.ArgumentParser(description="LRT detector with BH FDR (L3d)")
    ap.add_argument("--panel-dir", required=True,
                    help="Directory containing panel_PS_*.parquet files")
    ap.add_argument("--out-dir", default="FAERSdet",
                    help="Output directory (default: FAERSdet)")
    ap.add_argument("--types", default=",".join(STRATUM_TYPES),
                    help="Comma-separated stratum types to process")
    ap.add_argument("--bh-scope", choices=["quarter", "upto_t"], default=None,
                    help="BH family scope (default: quarter)")
    ap.add_argument("--mc-null", action="store_true", default=False,
                    help="Use Monte Carlo null instead of chi2 approximation")
    ap.add_argument("--mc-B", type=int, default=None,
                    help="Number of MC simulations (default: 10000)")
    ap.add_argument("--qidx-min", type=int, default=None,
                    help="Minimum qidx to output (inclusive)")
    ap.add_argument("--qidx-max", type=int, default=None,
                    help="Maximum qidx to output (inclusive)")
    args = ap.parse_args(argv)

    cfg = dict(CONFIG)
    if args.bh_scope is not None:
        cfg["bh_scope"] = args.bh_scope
    if args.mc_null:
        cfg["mc_null"] = True
    if args.mc_B is not None:
        cfg["mc_B"] = args.mc_B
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
    mc_tag = f"mc_B={cfg['mc_B']}" if cfg["mc_null"] else "chi2"
    print(f"\nTOTAL rows read {grand['rows_read']:,} | dropped 'X:' "
          f"{grand['rows_dropped_x']:,} | written {grand['rows_written']:,} | "
          f"elapsed {time.perf_counter() - t_all:.1f}s | bh_scope={cfg['bh_scope']} | "
          f"p-method={mc_tag}")


if __name__ == "__main__":
    main()
