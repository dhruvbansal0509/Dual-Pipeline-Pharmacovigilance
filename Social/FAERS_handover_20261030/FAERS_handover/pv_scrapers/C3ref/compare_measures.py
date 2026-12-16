"""Compare a table's disproportionality columns with the reference values
(slot C3, task v6-3, part B).

Flow
----
    table.csv --csv.DictReader--> rows (line numbers kept)
        --> per row: parse a,b,c,d  (and n,E for EBGM columns)
        --> reference_measures.* gives the reference value per requested column
        --> per column: parseable? within rtol? track max relative difference
        --> report: counts and ROW NUMBERS only (never cell values)
        --> exit 0 all clean | 1 any mismatch or unparseable row | 2 usage/IO error

Row numbers are FILE LINE NUMBERS (header = line 1, first data row = line 2),
the same convention as ``detect_social.load_panel`` error messages.

Mismatch rule: relative difference |x - ref| / max(|ref|, 1e-12) > rtol.
Cells that are empty or not numbers are UNPARSEABLE (counted and listed, never
dropped).  "nan"/"inf" parse as numbers and so count as mismatches.  Unparseable
rows also make the exit code 1: a checker that passes while skipping rows would
be silent about exactly what it should report.

CLI:
    python compare_measures.py table.csv --cells a,b,c,d
        [--prr COL] [--chi2 COL] [--ror COL] [--ror-lcl COL] [--ror-ucl COL]
        [--ic COL] [--ic025 COL]
        [--ebgm COL] [--eb05 COL] [--eb95 COL] [--n COL] [--e COL]
        [--hyper a1,b1,a2,b2,p] [--rtol 1e-3]
"""
from __future__ import annotations

import argparse
import csv
import math
import sys

import reference_measures as R

MAX_LISTED = 10
FLOOR = 1e-12  # denominator floor for the relative difference

# option name -> measure label, grouped by which input columns they need
TABLE_MEASURES = {"prr": "prr", "chi2": "chi2", "ror": "ror", "ror_lcl": "ror_lcl",
                  "ror_ucl": "ror_ucl", "ic": "ic", "ic025": "ic025"}
EB_MEASURES = {"ebgm": "ebgm", "eb05": "eb05", "eb95": "eb95"}


def parse_number(text) -> float | None:
    """float(text) or None if empty / not a number."""
    if text is None:
        return None
    try:
        return float(text.strip())
    except ValueError:
        return None


def parse_count(text) -> int | None:
    """Non-negative integer count (an integer-valued float like '10.0' is ok)."""
    v = parse_number(text)
    if v is None or not math.isfinite(v) or v < 0 or v != int(v):
        return None
    return int(v)


def rel_diff(x: float, ref: float) -> float:
    """|x - ref| / max(|ref|, FLOOR); inf if x is not finite."""
    if not math.isfinite(x):
        return math.inf
    return abs(x - ref) / max(abs(ref), FLOOR)


def reference_for_table(measure: str, a: int, b: int, c: int, d: int) -> float:
    if measure == "prr":
        return R.prr(a, b, c, d)
    if measure == "chi2":
        return R.chi2(a, b, c, d)
    if measure in ("ror", "ror_lcl", "ror_ucl"):
        value, lcl, ucl = R.ror(a, b, c, d)
        return {"ror": value, "ror_lcl": lcl, "ror_ucl": ucl}[measure]
    value, low = R.ic(a, b, c, d)
    return value if measure == "ic" else low


def new_stats() -> dict:
    return {"compared": 0, "mismatches": 0, "unparseable": 0,
            "mismatch_rows": [], "unparseable_rows": [], "max_rel_diff": 0.0}


def compare_table(path, cells, columns: dict, rtol: float,
                  n_col=None, e_col=None, hyper=None) -> dict:
    """Compare every requested column.

    columns: {measure label: column name in the table}.
    Returns {"rows": total data rows, "columns": {label: stats}}.
    Row lists are capped at MAX_LISTED (counts are not).
    """
    stats = {m: new_stats() for m in columns}
    eb_wanted = [m for m in columns if m in EB_MEASURES]
    need_quantiles = any(m in ("eb05", "eb95") for m in eb_wanted)
    eb_cache: dict = {}
    total = 0
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        header = reader.fieldnames or []
        wanted = list(cells) + list(columns.values()) + [c for c in (n_col, e_col) if c]
        missing = sorted({c for c in wanted if c not in header})
        if missing:
            raise ValueError(f"column(s) not in table header: {missing}")
        for row in reader:
            line = reader.line_num
            total += 1
            parsed = [parse_count(row[c]) for c in cells]
            table_ok = None not in parsed
            ref_cache: dict = {}
            eb_ref = None
            eb_ok = False
            if eb_wanted:
                n = parse_count(row[n_col])
                e = parse_number(row[e_col])
                eb_ok = n is not None and e is not None and math.isfinite(e) and e > 0
                if eb_ok:
                    key = (n, e)
                    if key not in eb_cache:
                        eb_cache[key] = R.ebgm_posterior(n, e, hyper, quantiles=need_quantiles)
                    eb_ref = eb_cache[key]
            for measure, col in columns.items():
                st = stats[measure]
                value = parse_number(row[col])
                inputs_ok = eb_ok if measure in EB_MEASURES else table_ok
                if value is None or not inputs_ok:
                    st["unparseable"] += 1
                    if len(st["unparseable_rows"]) < MAX_LISTED:
                        st["unparseable_rows"].append(line)
                    continue
                if measure in EB_MEASURES:
                    ref = eb_ref[measure]
                else:
                    if measure not in ref_cache:
                        ref_cache[measure] = reference_for_table(measure, *parsed)
                    ref = ref_cache[measure]
                diff = rel_diff(value, ref)
                st["compared"] += 1
                if diff > st["max_rel_diff"]:
                    st["max_rel_diff"] = diff
                if diff > rtol:
                    st["mismatches"] += 1
                    if len(st["mismatch_rows"]) < MAX_LISTED:
                        st["mismatch_rows"].append(line)
    return {"rows": total, "columns": stats}


def format_report(result: dict, columns: dict) -> list[str]:
    """Counts and row numbers only."""
    lines = [f"rows_in_table={result['rows']}"]
    for measure, col in columns.items():
        s = result["columns"][measure]
        lines.append(
            f"measure={measure} column={col} rows_compared={s['compared']} "
            f"rows_outside_tolerance={s['mismatches']} unparseable={s['unparseable']} "
            f"max_rel_diff={s['max_rel_diff']:.3g}")
        lines.append(f"  first_mismatch_rows={s['mismatch_rows']}")
        if s["unparseable"]:
            lines.append(f"  first_unparseable_rows={s['unparseable_rows']}")
    return lines


def any_failure(result: dict) -> bool:
    return any(s["mismatches"] or s["unparseable"] for s in result["columns"].values())


def _split(text: str, count: int, what: str) -> list[str]:
    parts = [p.strip() for p in text.split(",")]
    if len(parts) != count or not all(parts):
        raise ValueError(f"{what} needs exactly {count} comma-separated values")
    return parts


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("table", help="CSV table to check")
    p.add_argument("--cells", help="column names holding a,b,c,d (comma-separated)")
    for opt, label in (("prr", "PRR"), ("chi2", "chi-square"), ("ror", "ROR"),
                       ("ror-lcl", "ROR lower 95%% limit"), ("ror-ucl", "ROR upper 95%% limit"),
                       ("ic", "IC"), ("ic025", "IC025"), ("ebgm", "EBGM"),
                       ("eb05", "EB05"), ("eb95", "EB95")):
        p.add_argument(f"--{opt}", metavar="COL", help=f"column with {label}")
    p.add_argument("--n", metavar="COL", help="column with observed count n (EBGM)")
    p.add_argument("--e", metavar="COL", help="column with expected count E (EBGM)")
    p.add_argument("--hyper", help="alpha1,beta1,alpha2,beta2,p (EBGM prior)")
    p.add_argument("--rtol", type=float, default=1e-3, help="relative tolerance (default 1e-3)")
    return p


def main(argv=None) -> int:
    args = build_parser().parse_args(argv)
    try:
        columns = {}
        for opt in list(TABLE_MEASURES) + list(EB_MEASURES):
            col = getattr(args, opt)
            if col:
                columns[opt] = col
        if not columns:
            raise ValueError("name at least one measure column (e.g. --prr COL)")
        if args.rtol < 0 or not math.isfinite(args.rtol):
            raise ValueError("--rtol must be a finite number >= 0")
        cells = []
        if any(m in TABLE_MEASURES for m in columns):
            if not args.cells:
                raise ValueError("--cells a,b,c,d is required for prr/chi2/ror/ic columns")
            cells = _split(args.cells, 4, "--cells")
        hyper = None
        if any(m in EB_MEASURES for m in columns):
            if not (args.n and args.e and args.hyper):
                raise ValueError("EBGM columns need --n COL, --e COL and --hyper a1,b1,a2,b2,p")
            try:
                hyper = tuple(float(v) for v in _split(args.hyper, 5, "--hyper"))
            except ValueError:
                raise ValueError("--hyper needs exactly 5 comma-separated numbers") from None
            R._check_hyper(hyper)
        result = compare_table(args.table, cells, columns, args.rtol,
                               args.n, args.e, hyper)
    except (ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print("\n".join(format_report(result, columns)))
    return 1 if any_failure(result) else 0


if __name__ == "__main__":
    sys.exit(main())
