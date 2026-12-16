"""Counts-only check: do the generic_name values in an ENRICHED structured CSV agree with the drug lexicon?

    python check_generic_agreement.py structured_enriched.csv drug_lexicon.csv

Prints counts only (no drug names, no text):
  rows                      data rows read
  rows_with_generic_name    rows whose generic_name is non-empty
  comparable                of those, rows whose drug_id is non-empty AND known to the lexicon
  not_comparable            rows_with_generic_name - comparable (empty drug_id, or a drug_id not in the lexicon)
  disagree                  comparable rows whose generic_name differs (case/space-insensitive) from every lexicon generic
                            that carries the row's drug_id
  disagree_via_normaliser   of the disagreeing rows, how many were matched ONLY through normalize_drug_name
                            ('unavailable' if that module cannot be imported)

"Matched via the normaliser" is RECOMPUTED here with enrich.py's own rule (the enriched CSV does not record it): the drug
name is not in the lexicon as written, the generic_name is not in the lexicon as written, but normalize(drug name) is.
This is exact for rows whose generic_name was already non-empty before enrichment (enrich.py never overwrites it), which is
what every disagreeing row normally is. The lexicon is loaded with enrich.load_lexicon so both use the same rules.
Expected columns in the CSV: drugname, generic_name, drug_id. Standard library only (plus enrich.py/schema.py of this project).
"""
from __future__ import annotations

import csv
import sys
from collections import defaultdict

from enrich import load_lexicon

NEEDED = ("drugname", "generic_name", "drug_id")


def _lc(x):
    return (x or "").strip().lower()


def check(structured, lexicon_path):
    """Return the counts dict described in the module docstring."""
    lex = load_lexicon(lexicon_path)                       # variant -> (generic, drug_id)
    id_generics = defaultdict(set)
    for generic, did in lex.values():
        if did:
            id_generics[did].add(_lc(generic))
    try:
        from normalize_drug_name import normalize
    except Exception:
        normalize = None
    c = {"rows": 0, "rows_with_generic_name": 0, "comparable": 0, "not_comparable": 0,
         "disagree": 0, "disagree_via_normaliser": 0 if normalize else "unavailable"}
    with open(structured, encoding="utf-8-sig", newline="") as f:
        rd = csv.DictReader(f)
        missing = [k for k in NEEDED if k not in (rd.fieldnames or [])]
        if missing:
            raise ValueError(f"{structured}: missing column(s) {missing}")
        for r in rd:
            c["rows"] += 1
            gen = _lc(r["generic_name"])
            if not gen:
                continue
            c["rows_with_generic_name"] += 1
            did = (r["drug_id"] or "").strip()
            if not did or did not in id_generics:
                c["not_comparable"] += 1
                continue
            c["comparable"] += 1
            if gen in id_generics[did]:
                continue
            c["disagree"] += 1
            name = _lc(r["drugname"])
            if normalize and name and lex.get(name) is None and lex.get(gen) is None and lex.get(_lc(normalize(name))) is not None:
                c["disagree_via_normaliser"] += 1
    return c


def main(argv=None):
    a = list(sys.argv[1:] if argv is None else argv)
    if len(a) != 2:
        print(__doc__)
        return 2
    try:
        counts = check(a[0], a[1])
    except (ValueError, OSError) as e:
        print(f"ERROR {e}", file=sys.stderr)
        return 1
    for k, v in counts.items():
        print(f"{k}={v}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
