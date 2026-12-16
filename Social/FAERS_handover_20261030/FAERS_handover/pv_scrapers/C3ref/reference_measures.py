"""Reference disproportionality measures (slot C3, task v6-3, part A).

One reference implementation of the shared conventions, so the FAERS side's
numbers can be checked mechanically (see ``compare_measures.py``).
Pure functions, no I/O, standard library only.

Flow
----
    (a, b, c, d) --> prr / chi2 / ror / ic          closed-form measures
    (n, E, hyper) --> ebgm_posterior
          log-marginals f1, f2 (negative binomial) --> weight q1
          q1, q2 + digamma                          --> EBGM
          mixture CDF (regularised incomplete gamma)
              --> bisection on ln(x)                --> EB05, EB95
    [(n, E), ...] --> fit_prior (Nelder-Mead, fixed starts) --> hyper

Numerical building blocks written here (no scipy): ``digamma`` and
``gammainc_lower_reg``.  Their accuracy is stated at each function and is
checked in ``test_reference_measures.py`` against closed forms.
"""
from __future__ import annotations

import math
from typing import NamedTuple, Sequence

Z95 = 1.959964  # fixed by the brief (not the more precise 1.95996398...)

Hyper = tuple  # (alpha1, beta1, alpha2, beta2, p)


# --------------------------------------------------------------------------
# 2x2 table measures
# --------------------------------------------------------------------------
def _check_cells(a, b, c, d) -> None:
    for name, v in (("a", a), ("b", b), ("c", c), ("d", d)):
        if not math.isfinite(v) or v < 0:
            raise ValueError(f"cell {name}={v!r} must be a finite number >= 0")


def _haldane(a, b, c, d):
    """+0.5 on all four cells if ANY cell is zero (Haldane-Anscombe)."""
    if 0 in (a, b, c, d):
        return a + .5, b + .5, c + .5, d + .5
    return a, b, c, d


def prr(a, b, c, d) -> float:
    """PRR = (a/(a+b)) / (c/(c+d)), zero-cell rule applied first."""
    _check_cells(a, b, c, d)
    pa, pb, pc, pd = _haldane(a, b, c, d)
    return (pa / (pa + pb)) / (pc / (pc + pd))


def chi2(a, b, c, d) -> float:
    """Pearson chi-square on RAW counts: 1 df, no continuity correction,
    no zero-cell adjustment; 0.0 when the denominator is 0."""
    _check_cells(a, b, c, d)
    n = a + b + c + d
    denom = (a + b) * (c + d) * (a + c) * (b + d)
    return n * (a * d - b * c) ** 2 / denom if denom else 0.0


def ror(a, b, c, d) -> tuple[float, float, float]:
    """(ROR, lcl, ucl): ROR = ad/(bc) after the zero-cell rule,
    SE(ln ROR) = sqrt(1/a+1/b+1/c+1/d), 95% limits exp(ln ROR -/+ Z95*SE)."""
    _check_cells(a, b, c, d)
    pa, pb, pc, pd = _haldane(a, b, c, d)
    value = (pa * pd) / (pb * pc)
    se = math.sqrt(1 / pa + 1 / pb + 1 / pc + 1 / pd)
    centre = math.log(value)
    return value, math.exp(centre - Z95 * se), math.exp(centre + Z95 * se)


def ror_signal(a, b, c, d, min_a: int) -> bool:
    """Project rule for ROR: a >= min_a and lower 95% limit > 1."""
    return a >= min_a and ror(a, b, c, d)[1] > 1


def ic(a, b, c, d) -> tuple[float, float]:
    """(IC, IC025).  E=(a+b)(a+c)/N; IC=log2((a+.5)/(E+.5));
    IC025 = IC - 3.3(a+.5)^-1/2 - 2(a+.5)^-3/2.  No zero-cell rule."""
    _check_cells(a, b, c, d)
    n = a + b + c + d
    expected = (a + b) * (a + c) / n if n else 0.0
    value = math.log2((a + .5) / (expected + .5))
    low = value - 3.3 * (a + .5) ** -0.5 - 2 * (a + .5) ** -1.5
    return value, low


bcpnn = ic  # alias required by the brief


# --------------------------------------------------------------------------
# Special functions (stdlib only)
# --------------------------------------------------------------------------
_EULER_GAMMA = 0.5772156649015328606


def digamma(x: float) -> float:
    """psi(x) for x > 0.

    Shift up with psi(x) = psi(x+1) - 1/x until x >= 10, then the asymptotic
    series ln x - 1/2x - sum B_2k / (2k x^2k) through the x^-14 term; the first
    omitted term is below 1e-16 at x = 10.  Measured accuracy vs mpmath on
    ~515 points in [1e-3, 1e4]: max abs error 1.1e-13 (at the smallest x,
    where |psi| ~ 1000, i.e. ~1e-16 relative); tests use closed forms with
    a 1e-12 tolerance.
    """
    if not x > 0:
        raise ValueError(f"digamma needs x > 0, got {x!r}")
    shift = 0.0
    while x < 10.0:
        shift -= 1.0 / x
        x += 1.0
    inv = 1.0 / x
    inv2 = inv * inv
    series = inv2 * (1 / 12 - inv2 * (1 / 120 - inv2 * (1 / 252 - inv2 * (
        1 / 240 - inv2 * (1 / 132 - inv2 * (691 / 32760 - inv2 / 12))))))
    return shift + math.log(x) - 0.5 * inv - series


def gammainc_lower_reg(a: float, x: float) -> float:
    """Regularised lower incomplete gamma P(a, x), a > 0, x >= 0.

    Series for x < a + 1, modified-Lentz continued fraction for Q otherwise
    (P = 1 - Q).  Prefactor x^a e^-x / Gamma(a) is built in log space with
    math.lgamma, so large a does not overflow.  Measured accuracy vs mpmath on
    182 points (a in [0.05, 500], x from 1e-6*a to 14*a, both sides of the
    branch point): max error 4.3e-13 (relative where P < 0.5, absolute
    otherwise); the loss at large a comes from lgamma/log in the prefactor.
    Tests use closed forms with a 1e-11 tolerance.
    """
    if not a > 0:
        raise ValueError(f"gammainc needs a > 0, got {a!r}")
    if x < 0:
        raise ValueError(f"gammainc needs x >= 0, got {x!r}")
    if x == 0:
        return 0.0
    log_pref = a * math.log(x) - x - math.lgamma(a)
    eps, tiny = 1e-16, 1e-300
    if x < a + 1.0:
        term = total = 1.0 / a
        k = a
        for _ in range(100000):
            k += 1.0
            term *= x / k
            total += term
            if abs(term) < abs(total) * eps:
                break
        else:
            raise ArithmeticError("gammainc series did not converge")
        return min(1.0, total * math.exp(log_pref))
    b = x + 1.0 - a
    c = 1.0 / tiny
    d = 1.0 / b
    h = d
    for i in range(1, 100000):
        an = -i * (i - a)
        b += 2.0
        d = an * d + b
        if abs(d) < tiny:
            d = tiny
        c = b + an / c
        if abs(c) < tiny:
            c = tiny
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < eps:
            break
    else:
        raise ArithmeticError("gammainc continued fraction did not converge")
    return max(0.0, 1.0 - math.exp(log_pref) * h)


# --------------------------------------------------------------------------
# EBGM posterior
# --------------------------------------------------------------------------
def _check_hyper(hyper: Sequence[float]) -> tuple:
    if len(hyper) != 5:
        raise ValueError("hyper must be (alpha1, beta1, alpha2, beta2, p)")
    a1, b1, a2, b2, p = (float(v) for v in hyper)
    if min(a1, b1, a2, b2) <= 0 or not 0 < p < 1:
        raise ValueError("need alpha, beta > 0 and 0 < p < 1")
    return a1, b1, a2, b2, p


def _log_marginal(n, e, alpha, beta) -> float:
    """ln of the negative-binomial marginal f_i(n) given E."""
    return (math.lgamma(alpha + n) - math.lgamma(alpha) - math.lgamma(n + 1)
            + alpha * math.log(beta / (beta + e)) + n * math.log(e / (beta + e)))


def _weights(n, e, hyper) -> tuple[float, float]:
    """Posterior component weights (q1, q2), computed stably in log space."""
    a1, b1, a2, b2, p = hyper
    gap = (math.log(p) + _log_marginal(n, e, a1, b1)
           - math.log1p(-p) - _log_marginal(n, e, a2, b2))  # ln(p f1/((1-p) f2))
    if gap >= 0:
        q1 = 1.0 / (1.0 + math.exp(-gap))
    else:
        z = math.exp(gap)
        q1 = z / (1.0 + z)
    return q1, 1.0 - q1


def posterior_cdf(x: float, n, e, hyper) -> float:
    """CDF at x of the posterior mixture of Gamma(alpha_i+n, rate beta_i+E)."""
    a1, b1, a2, b2, _ = hyper = _check_hyper(hyper)
    q1, q2 = _weights(n, e, hyper)
    return (q1 * gammainc_lower_reg(a1 + n, (b1 + e) * x)
            + q2 * gammainc_lower_reg(a2 + n, (b2 + e) * x))


def _quantile(prob: float, n, e, hyper) -> float:
    """Posterior-mixture quantile: bracket, then bisect on ln(x) to a relative
    width of ~1e-15 (so the root-find, not the CDF, never limits accuracy)."""
    hi = 1.0
    while posterior_cdf(hi, n, e, hyper) < prob:
        hi *= 2.0
        if hi > 1e300:
            raise ArithmeticError("quantile bracket failed (upper)")
    lo = hi
    while posterior_cdf(lo, n, e, hyper) > prob:
        lo /= 2.0
        if lo < 1e-300:
            raise ArithmeticError("quantile bracket failed (lower)")
    lo_t, hi_t = math.log(lo), math.log(hi)
    for _ in range(200):
        mid = 0.5 * (lo_t + hi_t)
        if posterior_cdf(math.exp(mid), n, e, hyper) < prob:
            lo_t = mid
        else:
            hi_t = mid
        if hi_t - lo_t < 1e-15:
            break
    return math.exp(0.5 * (lo_t + hi_t))


def ebgm_posterior(n, E, hyper, *, quantiles: bool = True) -> dict:
    """Posterior summary for a cell with observed count n and expected E.

    hyper = (alpha1, beta1, alpha2, beta2, p); prior for lambda is
    p*Gamma(alpha1, rate beta1) + (1-p)*Gamma(alpha2, rate beta2).
    Returns {"q1", "ebgm", "eb05", "eb95"}.  n = 0 is allowed; E must be > 0.
    ``quantiles=False`` skips the root-finds (eb05/eb95 are then None).
    """
    if n < 0 or n != int(n):
        raise ValueError(f"n must be a non-negative integer, got {n!r}")
    n = int(n)
    if not (math.isfinite(E) and E > 0):
        raise ValueError(f"E must be finite and > 0, got {E!r}")
    hyper = _check_hyper(hyper)
    a1, b1, a2, b2, _ = hyper
    q1, q2 = _weights(n, E, hyper)
    ebgm = math.exp(q1 * (digamma(a1 + n) - math.log(b1 + E))
                    + q2 * (digamma(a2 + n) - math.log(b2 + E)))
    out = {"q1": q1, "ebgm": ebgm, "eb05": None, "eb95": None}
    if quantiles:
        out["eb05"] = _quantile(0.05, n, E, hyper)
        out["eb95"] = _quantile(0.95, n, E, hyper)
    return out


# --------------------------------------------------------------------------
# Prior fitting
# --------------------------------------------------------------------------
class FitResult(NamedTuple):
    hyper: tuple
    loglik: float
    evals: int


DEFAULT_STARTS = (  # deliberately generic; none equals the brief's reference hyper
    (0.3, 0.2, 1.5, 3.0, 0.4),
    (0.5, 0.5, 3.0, 3.0, 0.5),
    (0.1, 0.05, 1.0, 1.0, 0.2),
    (1.0, 1.0, 5.0, 5.0, 0.7),
)


def log_likelihood(cells: Sequence[tuple], hyper: Sequence[float]) -> float:
    """sum over (n, E) of ln( p f1(n) + (1-p) f2(n) )."""
    a1, b1, a2, b2, p = _check_hyper(hyper)
    lp, lq = math.log(p), math.log1p(-p)
    gl_cache: dict[int, tuple[float, float]] = {}
    total = 0.0
    for n, e in cells:
        if n not in gl_cache:
            gl_cache[n] = (math.lgamma(a1 + n) - math.lgamma(a1),
                           math.lgamma(a2 + n) - math.lgamma(a2))
        g1, g2 = gl_cache[n]
        lf = math.lgamma(n + 1)
        t1 = lp + g1 - lf + a1 * math.log(b1 / (b1 + e)) + n * math.log(e / (b1 + e))
        t2 = lq + g2 - lf + a2 * math.log(b2 / (b2 + e)) + n * math.log(e / (b2 + e))
        m = max(t1, t2)
        total += m + math.log(math.exp(t1 - m) + math.exp(t2 - m))
    return total


def _to_hyper(u: Sequence[float]) -> tuple:
    clip = lambda v: max(-14.0, min(14.0, v))  # keeps exp() sane
    return (math.exp(clip(u[0])), math.exp(clip(u[1])),
            math.exp(clip(u[2])), math.exp(clip(u[3])),
            1.0 / (1.0 + math.exp(-clip(u[4]))))


def _from_hyper(h: Sequence[float]) -> list[float]:
    p = h[4]
    return [math.log(h[0]), math.log(h[1]), math.log(h[2]), math.log(h[3]),
            math.log(p / (1 - p))]


def _nelder_mead(f, x0, step, max_iter, tol=1e-11):
    """Plain Nelder-Mead (reflect 1, expand 2, contract .5, shrink .5).
    Deterministic: no randomness, fixed initial simplex."""
    dim = len(x0)
    pts = [list(x0)] + [[v + (step if j == i else 0.0) for j, v in enumerate(x0)]
                        for i in range(dim)]
    vals = [f(p) for p in pts]
    evals = len(pts)
    for _ in range(max_iter):
        order = sorted(range(dim + 1), key=lambda i: vals[i])
        pts = [pts[i] for i in order]
        vals = [vals[i] for i in order]
        if abs(vals[-1] - vals[0]) < tol * (1 + abs(vals[0])):
            break
        cen = [sum(p[j] for p in pts[:-1]) / dim for j in range(dim)]
        move = lambda t: [cen[j] + t * (pts[-1][j] - cen[j]) for j in range(dim)]
        xr = move(-1.0)
        fr = f(xr); evals += 1
        if fr < vals[0]:
            xe = move(-2.0)
            fe = f(xe); evals += 1
            pts[-1], vals[-1] = (xe, fe) if fe < fr else (xr, fr)
        elif fr < vals[-2]:
            pts[-1], vals[-1] = xr, fr
        else:
            xc = move(-0.5) if fr < vals[-1] else move(0.5)
            fc = f(xc); evals += 1
            if fc < min(fr, vals[-1]):
                pts[-1], vals[-1] = xc, fc
            else:
                best = pts[0]
                pts = [best] + [[best[j] + 0.5 * (p[j] - best[j]) for j in range(dim)]
                                for p in pts[1:]]
                vals = [vals[0]] + [f(p) for p in pts[1:]]
                evals += dim
    i = min(range(dim + 1), key=lambda k: vals[k])
    return pts[i], vals[i], evals


def fit_prior(cells: Sequence[tuple], start=None, *, max_iter: int = 1500,
              restarts: int = 3) -> FitResult:
    """Maximum-likelihood hyperparameters from (n, E) cells.

    ``start`` = one hyper tuple, or None for the fixed ``DEFAULT_STARTS`` (best
    log-likelihood wins).  Nelder-Mead on (ln a1, ln b1, ln a2, ln b2,
    logit p), restarted from its own best point ``restarts`` times because a
    single NM run tends to stall.  Deterministic.  The two components are
    weakly identifiable (and can swap labels): compare log-likelihoods, not
    parameters.
    """
    cells = [(int(n), float(e)) for n, e in cells]
    if not cells:
        raise ValueError("no cells to fit")
    starts = DEFAULT_STARTS if start is None else (tuple(start),)
    objective = lambda u: -log_likelihood(cells, _to_hyper(u))
    best = None
    total_evals = 0
    for s in starts:
        _check_hyper(s)
        x, fx, ev = _nelder_mead(objective, _from_hyper(s), 0.5, max_iter)
        total_evals += ev
        for _ in range(restarts):
            x, fx, ev = _nelder_mead(objective, x, 0.2, max_iter)
            total_evals += ev
        if best is None or fx < best[1]:
            best = (x, fx)
    return FitResult(_to_hyper(best[0]), -best[1], total_evals)
