"""Normalise review-site drug names ("Zoloft 50 mg Tablet" -> "zoloft").

Pure standard library, no global state besides read-only constants.

What is removed
---------------
* dose/strength: number + mg/mcg/ug/g/ml/iu/meq/unit(s)/% (optionally
  "/dose", "/ml", "/24 hr" ...), ranges such as "100-50" or "70/30",
  durations such as "24 hr", and codes such as "#3".
* form/route words: tablet, capsule, oral, injection, cream, gel, solution,
  suspension, inhaler, patch, spray, drops, chewable, extended-release,
  delayed-release (plus their plural forms and a few extras, see FORM_WORDS).
  Only whole words from that list are removed; the last letter of a name is
  never trimmed ("Cialis", "Actos", "Tums" stay as they are).
* release/strength codes that do not change the active ingredient, removed
  only as standalone tokens: "xr", "er", "xl", "sr", "cr" and "ds" (double
  strength; UNVERIFIED: "Bactrim DS" -> "bactrim").
* salt words (hydrochloride, hcl, sodium, calcium, potassium, sulfate, ...)
  but NOT (a) when the salt word is the first remaining word ("sodium
  bicarbonate", "potassium chloride") and NOT (b) when the word before it is
  an inorganic cation (ferrous, ferric, magnesium, zinc, copper, ammonium):
  "ferrous sulfate" and "magnesium sulfate" stay, "morphine sulfate" ->
  "morphine".

What is kept
------------
Brand and generic words, hyphenated names ("co-codamol", "claritin-d"),
codes that signal an added ingredient ("d", "pm", "hct", "dm", "plus":
"Tylenol PM" -> "tylenol pm"), and device/propellant words ("diskus", "hfa",
"kwikpen").

"w/" is rewritten to "with" (so "Tylenol w/ codeine #3" -> "tylenol with codeine").
Never returns an empty string for non-empty input (falls back to the
lowercased, stripped input).
"""
from __future__ import annotations

import re
import unicodedata
from typing import Iterable

FORM_WORDS = frozenset({
    "tablet", "tablets", "tab", "tabs", "capsule", "capsules", "oral",
    "injection", "injections", "cream", "creams", "gel", "gels",
    "solution", "solutions", "suspension", "suspensions", "inhaler",
    "inhalers", "patch", "patches", "spray", "sprays", "drops", "chewable",
    "chewables", "extended-release", "delayed-release",
    # extras beyond the brief (route words), see "Assumptions":
    "nasal", "topical", "ophthalmic",
    # release/strength codes that do not change the active ingredient:
    "xr", "er", "xl", "sr", "cr", "ds",
})

# A salt word right after one of these is part of the compound's name.
INORGANIC_CATIONS = frozenset({
    "ferrous", "ferric", "magnesium", "zinc", "copper", "ammonium",
})

SALT_WORDS = frozenset({
    "hydrochloride", "hcl", "sodium", "calcium", "potassium", "sulfate",
    "sulphate", "tartrate", "succinate", "besylate", "maleate",
})

_NUM = r"\d+(?:[.,]\d+)*"
_UNIT = r"(?:(?:mcg|mg|ug|ml|iu|meq|units?|g)(?![a-z])|%)"
_DENOM_UNIT = (r"(?:(?:mcg|mg|ug|ml|g|l|units?|doses?|actuations?|sprays?|"
               r"puffs?|hrs?|hours?|day)(?![a-z])|%)")
_DOSE_RE = re.compile(
    rf"(?<!\w){_NUM}(?:\s*[-/]\s*{_NUM})*\s*{_UNIT}"
    rf"(?:\s*/\s*(?:{_NUM}\s*)?{_DENOM_UNIT})?"
)
_HOURS_RE = re.compile(r"(?<!\w)\d+\s*-?\s*(?:hrs?|hours?)(?![a-z])")
_BARE_RANGE_RE = re.compile(rf"(?<!\w){_NUM}(?:\s*[-/]\s*{_NUM})+(?!\w)")
_HASH_RE = re.compile(r"#\s*\d+")
_RELEASE_RE = re.compile(
    r"(?<!\w)(?:extended|delayed|sustained|controlled|modified)[\s-]+release(?!\w)"
)
_WITHOUT_RE = re.compile(r"(?<!\w)w/o(?!\w)")
_WITH_RE = re.compile(r"(?<!\w)w/\s*")
_TOKEN_RE = re.compile(r"[^\W_]+(?:[-'\u2019][^\W_]+)*")


def _normalize(name: str) -> tuple[str, bool]:
    """Return (normalised, used_fallback)."""
    if not isinstance(name, str):
        raise TypeError(f"drug name must be str, got {type(name).__name__}")
    fallback = name.lower().strip()
    s = unicodedata.normalize("NFKC", name).lower()
    s = s.replace("\u00b5", "u").replace("\u03bc", "u")  # micro sign / mu
    s = _WITHOUT_RE.sub("without ", s)
    s = _WITH_RE.sub("with ", s)
    s = _RELEASE_RE.sub(" ", s)
    s = _DOSE_RE.sub(" ", s)
    s = _HOURS_RE.sub(" ", s)
    s = _BARE_RANGE_RE.sub(" ", s)
    s = _HASH_RE.sub(" ", s)
    tokens = [t for t in _TOKEN_RE.findall(s) if t not in FORM_WORDS]
    kept = [
        t for i, t in enumerate(tokens)
        if not (i > 0 and t in SALT_WORDS and tokens[i - 1] not in INORGANIC_CATIONS)
    ]
    result = " ".join(kept)
    if not result:
        return fallback, True
    return result, False


def normalize(name: str) -> str:
    """Normalise one drug name. Raises TypeError for non-str input.

    An empty/whitespace-only input returns "" (nothing to fall back to).
    """
    return _normalize(name)[0]


def normalize_with_report(names: Iterable[str]) -> tuple[dict, dict]:
    """Normalise many names.

    Returns (mapping, stats):
      mapping: {original_name: normalised} for each distinct original.
      stats: n_inputs, n_unique_inputs, n_unique_normalized, n_changed
             (distinct originals whose output differs from the original string),
             n_fallback (distinct originals that hit the fallback), and
             merged_groups ({normalised: sorted originals} where >1 original
             collapsed to the same output).
    """
    mapping: dict[str, str] = {}
    n_inputs = 0
    n_fallback = 0
    for name in names:
        n_inputs += 1
        if name in mapping:
            continue
        out, used_fallback = _normalize(name)
        mapping[name] = out
        n_fallback += used_fallback
    groups: dict[str, list[str]] = {}
    for original, out in mapping.items():
        groups.setdefault(out, []).append(original)
    stats = {
        "n_inputs": n_inputs,
        "n_unique_inputs": len(mapping),
        "n_unique_normalized": len(groups),
        "n_changed": sum(1 for o, n in mapping.items() if o != n),
        "n_fallback": n_fallback,
        "merged_groups": {k: sorted(v) for k, v in sorted(groups.items()) if len(v) > 1},
    }
    return mapping, stats
