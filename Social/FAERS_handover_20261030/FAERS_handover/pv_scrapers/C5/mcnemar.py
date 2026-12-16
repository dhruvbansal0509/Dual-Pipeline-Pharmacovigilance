"""mcnemar.py - exact McNemar test for paired detection arms. Stdlib only.

b = pairs flagged before the action ONLY by arm A (discordant, A-only)
c = pairs flagged before the action ONLY by arm B (discordant, B-only)

Two-sided exact p-value (binomial, p = 0.5):

    p = min(1, 2 * P(X <= min(b, c))),  X ~ Binomial(b + c, 0.5);
    b + c == 0  ->  1.0

CAUTION (small discordant counts): the exact test is conservative, and with
few discordant pairs (say b + c < 10) it has little power. A non-significant
result there is weak evidence of NO difference between arms; it only means
the data cannot distinguish them. Report b and c alongside the p-value.
"""
from __future__ import annotations

import math
import numbers
from typing import NamedTuple


def _check_count(name: str, value) -> int:
    if isinstance(value, bool) or not isinstance(value, numbers.Integral) or value < 0:
        raise ValueError(f"{name} must be a non-negative integer, got {value!r}")
    return int(value)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from discordant counts."""
    b = _check_count("b", b)
    c = _check_count("c", c)
    n = b + c
    if n == 0:
        return 1.0
    k = min(b, c)
    tail = sum(math.comb(n, i) for i in range(k + 1))  # exact integer arithmetic
    return min(1.0, 2 * tail / 2 ** n)


class ArmComparison(NamedTuple):
    b: int                # flagged before action only by arm A
    c: int                # flagged before action only by arm B
    n_shared: int         # ids present in both arms
    n_only_in_a: int      # ids dropped because arm B has no entry for them
    n_only_in_b: int      # ids dropped because arm A has no entry for them
    p_value: float


def compare_arms(flagged_before_A: dict[str, bool],
                 flagged_before_B: dict[str, bool]) -> ArmComparison:
    """Build b and c on the ids present in BOTH arms and run the exact test.

    Ids found in only one arm are not used, but they are COUNTED in the result
    so a silent mismatch of id sets is visible. Values must be real bools.
    """
    for label, mapping in (("A", flagged_before_A), ("B", flagged_before_B)):
        bad = sorted(str(k) for k, v in mapping.items() if not isinstance(v, bool))
        if bad:
            raise ValueError(f"arm {label}: non-bool flag for id(s): {', '.join(bad)}")
    shared = set(flagged_before_A) & set(flagged_before_B)
    b = sum(1 for i in shared if flagged_before_A[i] and not flagged_before_B[i])
    c = sum(1 for i in shared if flagged_before_B[i] and not flagged_before_A[i])
    return ArmComparison(
        b=b,
        c=c,
        n_shared=len(shared),
        n_only_in_a=len(set(flagged_before_A) - shared),
        n_only_in_b=len(set(flagged_before_B) - shared),
        p_value=mcnemar_exact(b, c),
    )
