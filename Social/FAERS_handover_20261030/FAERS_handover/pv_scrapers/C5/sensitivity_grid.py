"""sensitivity_grid.py - the pre-specified list of sensitivity analyses.

Pure functions returning a list of dicts. Factors and levels (fixed order):
    H         : 4, 8, 12
    min_count : 3, 5, 10
    role      : "PS", "PS+SS"
    match     : "PT", "HLT"
    detector  : "prr", "ror", "bcpnn", "ebgm"

Two modes
    full_grid()              -> full product, 3*3*2*2*4 = 144 entries
    one_at_a_time(defaults)  -> the default analysis first, then, factor by
                                factor, every non-default level with all other
                                factors held at the defaults:
                                1 + (2+2+1+1+3) = 10 entries

Defaults are NEVER hard-coded: they are an argument (the stats lead's choice).
On the command line they come from --defaults, e.g.

    python sensitivity_grid.py --mode oat \\
        --defaults H=8,min_count=3,role=PS,match=HLT,detector=prr

The values in that example are ASSUMED, for illustration only. All five keys
are required; unknown keys or values outside the allowed levels raise
ValueError.

Each dict holds ``analysis_id`` plus the five factors, in the order above.
analysis_id is a deterministic readable string, e.g. ``H8_mc3_PS_HLT_prr``;
"PS+SS" is written ``PSplusSS`` so ids are safe in file names. The id depends
only on the factor values, so the same analysis has the same id in both modes.
"""
from __future__ import annotations

import argparse
import csv
import itertools
import sys

FACTORS = {
    "H": (4, 8, 12),
    "min_count": (3, 5, 10),
    "role": ("PS", "PS+SS"),
    "match": ("PT", "HLT"),
    "detector": ("prr", "ror", "bcpnn", "ebgm"),
}
FIELDS = ["analysis_id", *FACTORS]


def analysis_id(config: dict) -> str:
    """Stable, readable, file-name-safe id for one factor combination."""
    role = str(config["role"]).replace("+", "plus")
    return f"H{config['H']}_mc{config['min_count']}_{role}_{config['match']}_{config['detector']}"


def _entry(config: dict) -> dict:
    ordered = {name: config[name] for name in FACTORS}
    return {"analysis_id": analysis_id(ordered), **ordered}


def full_grid() -> list:
    """Full product of all levels (144 entries), fixed order."""
    return [_entry(dict(zip(FACTORS, combo)))
            for combo in itertools.product(*FACTORS.values())]


def validate_defaults(defaults: dict) -> dict:
    """Check keys and levels; coerce numeric strings ('8') to int. Returns a copy."""
    unknown = sorted(set(defaults) - set(FACTORS))
    if unknown:
        raise ValueError(f"unknown factor(s): {', '.join(unknown)}; allowed: {', '.join(FACTORS)}")
    missing = [name for name in FACTORS if name not in defaults]
    if missing:
        raise ValueError(f"missing default(s) for: {', '.join(missing)}")
    clean = {}
    for name, levels in FACTORS.items():
        value = defaults[name]
        if isinstance(levels[0], int):
            if isinstance(value, str):
                try:
                    value = int(value.strip())
                except ValueError:
                    raise ValueError(f"{name}={defaults[name]!r} is not an integer") from None
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name}={defaults[name]!r} is not an integer")
        elif isinstance(value, str):
            value = value.strip()
        if value not in levels:
            raise ValueError(f"{name}={value!r} is not an allowed level; allowed: {list(levels)}")
        clean[name] = value
    return clean


def parse_defaults(text: str) -> dict:
    """Parse 'H=8,min_count=3,...' into a dict (validation is separate)."""
    result = {}
    for part in text.split(","):
        if "=" not in part:
            raise ValueError(f"bad --defaults item {part!r}; expected key=value")
        key, value = (s.strip() for s in part.split("=", 1))
        if key in result:
            raise ValueError(f"factor {key!r} given twice in --defaults")
        result[key] = value
    return result


def one_at_a_time(defaults: dict) -> list:
    """The default analysis, then every single-factor deviation from it."""
    base = validate_defaults(defaults)
    entries = [_entry(base)]
    for name, levels in FACTORS.items():
        for level in levels:
            if level != base[name]:
                entries.append(_entry({**base, name: level}))
    return entries


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Print the sensitivity-analysis grid as CSV.")
    parser.add_argument("--mode", required=True, choices=["full", "oat"])
    parser.add_argument("--defaults", help="e.g. H=8,min_count=3,role=PS,match=HLT,detector=prr "
                                           "(required for --mode oat)")
    parser.add_argument("--out", help="CSV path (default: stdout)")
    args = parser.parse_args(argv)
    try:
        if args.mode == "full":
            if args.defaults is not None:
                raise ValueError("--defaults is only meaningful with --mode oat")
            entries = full_grid()
        else:
            if args.defaults is None:
                raise ValueError("--mode oat requires --defaults")
            entries = one_at_a_time(parse_defaults(args.defaults))
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    handle = open(args.out, "w", newline="", encoding="utf-8") if args.out else sys.stdout
    try:
        writer = csv.DictWriter(handle, fieldnames=FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(entries)
    finally:
        if args.out:
            handle.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
