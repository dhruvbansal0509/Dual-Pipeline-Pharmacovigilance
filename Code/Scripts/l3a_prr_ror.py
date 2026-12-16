#!/usr/bin/env python3
"""l3a_prr_ror.py - PRR / ROR signal detectors with Benjamini-Hochberg FDR.

Piece L3a of the FAERS-vs-patient-text group project.  Reads the cumulative
2x2 panel (one row = drug x adverse-event term x quarter), one
(stratum_type, qidx) slice at a time through DuckDB, and writes one parquet
per stratum_type to the output folder.

Design: the statistics (compute_detectors, bh_qvalues, process_slice) are
pure numpy/scipy/pandas and know nothing about files.  DuckDB and pyarrow
are imported lazily, only by the I/O classes at the bottom of the module.

Usage:
  python l3a_prr_ror.py --panel-dir <dir> --out-dir <dir>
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
from scipy.stats import norm

# --------------------------------------------------------------------------
# CONFIG  (R3: every threshold lives here; defaults are those of the brief)
# --------------------------------------------------------------------------
CONFIG = {
    "yates": False,             # True -> Yates continuity correction in chi2
    "cc_add": 0.5,              # added to a,b,c,d when any of b,c,d == 0
    "evans_prr_min": 2.0,       # prr_flag: PRR >= this
    "evans_chi2_min": 4.0,      # prr_flag: chi2 >= this
    "evans_a_min": 3,           # prr_flag: ORIGINAL a >= this
    "ror_ci_z": 1.96,           # ror_lo95 = exp(ln ROR - z * se)
    "ror_lo_min": 1.0,          # ror_flag: ror_lo95 > this (strict)
    "bh_alpha": 0.05,           # *_flag_bh: q <= this
    "bh_scope": "quarter",      # 'quarter' | 'upto_t'
    "drop_drug_prefix": "X:",   # non-specific products: rows dropped
    "normal_drug_prefix": "S:", # only used to count/warn on unknown prefixes
    "qidx_min": None,           # None = no lower bound (see README for upto_t)
    "qidx_max": None,           # None = no upper bound
}

STRATUM_TYPES = ("all", "sex", "age", "region")
PANEL_FILE = "panel_PS_{stype}.parquet"
OUT_FILE = "det_prrror_{stype}.parquet"
PARAMS_FILE = "det_prrror_{stype}.params.json"

OUTPUT_COLUMNS = [
    "stratum_type", "stratum", "drug_key", "pt_key", "qidx", "a", "cc_applied",
    "prr", "prr_chi2", "prr_p", "prr_q", "prr_flag", "prr_flag_bh",
    "ror", "ror_se", "ror_lo95", "ror_p", "ror_q", "ror_flag", "ror_flag_bh",
]
# Output dtypes (the brief fixes names, not dtypes; these are my assumption).
OUTPUT_ARROW_TYPES = {  # name -> pyarrow type string (used by ParquetSink / T8)
    "stratum_type": "string", "stratum": "string", "drug_key": "string",
    "pt_key": "string", "qidx": "int64", "a": "int64", "cc_applied": "bool",
    "prr": "double", "prr_chi2": "double", "prr_p": "double",
    "prr_q": "double", "prr_flag": "bool", "prr_flag_bh": "bool",
    "ror": "double", "ror_se": "double", "ror_lo95": "double",
    "ror_p": "double", "ror_q": "double", "ror_flag": "bool",
    "ror_flag_bh": "bool",
}
INPUT_COLUMNS = ["stratum_type", "stratum", "drug_key", "pt_key", "qidx",
                 "a", "b", "c", "d", "N"]


# --------------------------------------------------------------------------
# Statistics
# --------------------------------------------------------------------------
def compute_detectors(a0, b0, c0, d0, cfg):
    """PRR and ROR for arrays of ORIGINAL counts a0,b0,c0,d0.

    Returns a dict of equal-length numpy arrays.  No Python loop over rows.
    """
    a0 = np.asarray(a0, dtype=np.float64)
    b0 = np.asarray(b0, dtype=np.float64)
    c0 = np.asarray(c0, dtype=np.float64)
    d0 = np.asarray(d0, dtype=np.float64)

    cc = (b0 == 0) | (c0 == 0) | (d0 == 0)
    add = np.where(cc, float(cfg["cc_add"]), 0.0)
    a, b, c, d = a0 + add, b0 + add, c0 + add, d0 + add   # ALL four cells
    S = a + b + c + d

    # ---- PRR ----
    prr = (a / (a + b)) / (c / (c + d))
    num = np.abs(a * d - b * c)
    if cfg["yates"]:
        num = np.maximum(num - S / 2.0, 0.0)   # clamp at 0 (standard Yates)
    chi2 = S * num ** 2 / ((a + b) * (c + d) * (a + c) * (b + d))
    z_prr = np.sign(np.log(prr)) * np.sqrt(chi2)
    prr_p = norm.sf(z_prr)                      # one-sided
    prr_flag = ((prr >= cfg["evans_prr_min"])
                & (chi2 >= cfg["evans_chi2_min"])
                & (a0 >= cfg["evans_a_min"]))   # original a

    # ---- ROR ----
    ror = (a * d) / (b * c)
    ln_ror = np.log(ror)
    se = np.sqrt(1.0 / a + 1.0 / b + 1.0 / c + 1.0 / d)
    ror_lo95 = np.exp(ln_ror - cfg["ror_ci_z"] * se)
    ror_p = norm.sf(ln_ror / se)                # one-sided
    ror_flag = ror_lo95 > cfg["ror_lo_min"]

    return {
        "cc_applied": cc, "prr": prr, "prr_chi2": chi2, "prr_p": prr_p,
        "prr_flag": prr_flag, "ror": ror, "ror_se": se, "ror_lo95": ror_lo95,
        "ror_p": ror_p, "ror_flag": ror_flag,
    }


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
    """BH-adjusted p-values (q) in the ORIGINAL order of p. m = len(p)."""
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
    revised (that would let the future change the past: R1).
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
    """Run both detectors + BH on one slice.  Returns (out_df, stats_dict).

    raw       DataFrame with INPUT_COLUMNS (any column-name case).
    bh_state  None for bh_scope='quarter'; a UptoBH for 'upto_t'.
    """
    df = raw.rename(columns=str.lower)
    st = dict(rows_read=len(df), rows_dropped_x=0, rows_invalid=0,
              rows_other_prefix=0, rows_a_lt3=0, rows_sum_violation=0,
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

    # --- rows that cannot be analysed at all (null / negative / a < 1) ---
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
    st["rows_a_lt3"] = int((a < cfg["evans_a_min"]).sum())
    st["rows_sum_violation"] = int((a + b + c + d != n_tot).sum())  # logged only
    st["rows_duplicate"] = int(df.duplicated(["stratum", "drug_key", "pt_key"]).sum())

    res = compute_detectors(a, b, c, d, cfg)

    # --- BH: one family per stratum value in this (stratum_type, qidx) ---
    n = len(df)
    prr_q = np.empty(n); ror_q = np.empty(n)
    codes, uniques = pd.factorize(df["stratum"])
    for k in range(len(uniques)):                  # loop over strata, not rows
        idx = np.flatnonzero(codes == k)
        if bh_state is None:
            prr_q[idx] = bh_qvalues(res["prr_p"][idx])
            ror_q[idx] = bh_qvalues(res["ror_p"][idx])
        else:
            prr_q[idx] = bh_state.q_for_new(("prr", uniques[k]), res["prr_p"][idx])
            ror_q[idx] = bh_state.q_for_new(("ror", uniques[k]), res["ror_p"][idx])

    alpha = cfg["bh_alpha"]
    out = pd.DataFrame({
        "stratum_type": df["stratum_type"].to_numpy(dtype=object),
        "stratum": df["stratum"].to_numpy(dtype=object),
        "drug_key": df["drug_key"].to_numpy(dtype=object),
        "pt_key": df["pt_key"].to_numpy(dtype=object),
        "qidx": df["qidx"].to_numpy(dtype=np.int64),
        "a": a.astype(np.int64),
        "cc_applied": res["cc_applied"],
        "prr": res["prr"], "prr_chi2": res["prr_chi2"], "prr_p": res["prr_p"],
        "prr_q": prr_q, "prr_flag": res["prr_flag"], "prr_flag_bh": prr_q <= alpha,
        "ror": res["ror"], "ror_se": res["ror_se"], "ror_lo95": res["ror_lo95"],
        "ror_p": res["ror_p"], "ror_q": ror_q, "ror_flag": res["ror_flag"],
        "ror_flag_bh": ror_q <= alpha,
    })[OUTPUT_COLUMNS]

    num_cols = [c_ for c_, t in OUTPUT_ARROW_TYPES.items() if t == "double"]
    if not np.isfinite(out[num_cols].to_numpy()).all():       # defensive
        raise ValueError("non-finite value in output; this should be impossible "
                         "after validation - please report the slice")
    return out, st


# --------------------------------------------------------------------------
# One stratum_type = loop over its slices
# --------------------------------------------------------------------------
_FLAG_COLS = ["prr_flag", "prr_flag_bh", "ror_flag", "ror_flag_bh"]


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
    t = summ["totals"]
    lines = [f"== stratum_type={stype}  ({elapsed:.1f}s) ==",
             f"rows read            : {t.get('rows_read', 0):,}",
             f"rows dropped as 'X:' : {t.get('rows_dropped_x', 0):,}",
             f"rows dropped invalid : {t.get('rows_invalid', 0):,}  (null/negative counts, a<1, null keys)",
             f"rows written         : {t.get('rows_written', 0):,}"]
    for key, msg in [("rows_sum_violation", "a+b+c+d != N (logged, NOT fixed)"),
                     ("rows_a_lt3", "a < 3 (schema says impossible)"),
                     ("rows_duplicate", "duplicate (stratum,drug,pt) within a quarter"),
                     ("rows_other_prefix", "drug_key prefix neither 'X:' nor 'S:' (kept)")]:
        if t.get(key, 0):
            lines.append(f"[WARN] {t[key]:,} rows: {msg}")
    qs = sorted(summ["per_q"])
    show = qs if len(qs) <= 6 else qs[:3] + qs[-3:]
    lines.append("flags per quarter (first 3 / last 3 written):")
    lines.append(f"  {'qidx':>6} {'rows':>9} {'prr_flag':>9} {'prr_bh':>8} {'ror_flag':>9} {'ror_bh':>8}")
    for i, q in enumerate(show):
        if len(qs) > 6 and i == 3:
            lines.append("     ...")
        r = summ["per_q"][q]
        lines.append(f"  {q:>6} {r[0]:>9,} {r[1]:>9,} {r[2]:>8,} {r[3]:>9,} {r[4]:>8,}")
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
    """Reads one qidx slice at a time from a parquet file via DuckDB (R2)."""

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
        # explicit mapping: pyarrow's boolean constructor is pa.bool_(), not pa.bool()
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
    ap = argparse.ArgumentParser(description="PRR/ROR detectors with BH FDR (L3a)")
    ap.add_argument("--panel-dir", required=True)
    ap.add_argument("--out-dir", default="FAERSdet")
    ap.add_argument("--types", default=",".join(STRATUM_TYPES))
    ap.add_argument("--bh-scope", choices=["quarter", "upto_t"], default=None)
    ap.add_argument("--qidx-min", type=int, default=None)
    ap.add_argument("--qidx-max", type=int, default=None)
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
