"""Run normalize() over every variant of drug_lexicon_candidates.csv."""
import csv
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from normalize_drug_name import normalize  # noqa: E402

LEXICON = ROOT / "lexicons" / "drug_lexicon_candidates.csv"

# No exceptions: every variant must already be in normalised form.
FIXED_POINT_EXCEPTIONS: dict = {}


def _variants():
    with open(LEXICON, newline="", encoding="utf-8") as f:
        return [r["variant"] for r in csv.DictReader(f)]


def test_normalize_is_idempotent_on_every_variant():
    """normalize(normalize(v)) == normalize(v) for every row, no exceptions."""
    bad = [v for v in _variants() if normalize(normalize(v)) != normalize(v)]
    assert bad == []


def test_every_variant_is_a_fixed_point_with_no_exceptions():
    """normalize(v) == v for ALL variants; the exception list must stay empty."""
    assert FIXED_POINT_EXCEPTIONS == {}
    changed = {v: normalize(v) for v in _variants() if normalize(v) != v}
    assert changed == {}


def test_equal_normalised_forms_map_to_same_generic():
    """Two variants that normalise to the same string must share one generic."""
    with open(LEXICON, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    by_norm = {}
    for r in rows:
        by_norm.setdefault(normalize(r["variant"]), []).append((r["variant"], r["generic"]))
    conflicts = {k: v for k, v in by_norm.items() if len({g for _, g in v}) > 1}
    assert conflicts == {}, f"conflicting pairs: {conflicts}"
