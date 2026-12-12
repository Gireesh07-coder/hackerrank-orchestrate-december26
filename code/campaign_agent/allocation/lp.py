"""Exact rational linear programming for small packing problems.

Solves  maximize c·x  subject to  A x <= b,  x >= 0,  with b >= 0
using a dense tableau simplex over ``fractions.Fraction`` and Bland's rule
(lowest-index entering and leaving variables), so it is exact, terminates
and is deterministic. Sizes here are at most ~10 variables and ~25 rows.

It is deliberately independent of the greedy optimizer: the verifier uses
it as an optimality bound, and the optimizer uses it only when the cap
family is not laminar (where greedy has no optimality guarantee).
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import List, Sequence, Tuple


@dataclass(frozen=True)
class LPResult:
    value: Fraction
    x: Tuple[Fraction, ...]
    pivots: int


class Unbounded(ValueError):
    pass


def maximize(c: Sequence, A: Sequence[Sequence], b: Sequence, max_pivots: int = 10_000) -> LPResult:
    n, m = len(c), len(A)
    c = [Fraction(v) for v in c]
    b = [Fraction(v) for v in b]
    if any(v < 0 for v in b):
        raise ValueError("right-hand side must be non-negative (origin feasible)")
    # tableau rows: [A | I | b]; objective row: [-c | 0 | 0]
    T: List[List[Fraction]] = []
    for i in range(m):
        row = [Fraction(v) for v in A[i]] + [Fraction(int(i == j)) for j in range(m)] + [b[i]]
        T.append(row)
    z = [-v for v in c] + [Fraction(0)] * m + [Fraction(0)]
    basis = [n + i for i in range(m)]
    pivots = 0
    while True:
        enter = next((j for j in range(n + m) if z[j] < 0), None)
        if enter is None:
            break
        best = None
        for i in range(m):
            a = T[i][enter]
            if a > 0:
                ratio = T[i][-1] / a
                key = (ratio, basis[i])
                if best is None or key < best[0]:
                    best = (key, i)
        if best is None:
            raise Unbounded("objective is unbounded")
        r = best[1]
        piv = T[r][enter]
        T[r] = [v / piv for v in T[r]]
        for i in range(m):
            if i != r and T[i][enter] != 0:
                f = T[i][enter]
                T[i] = [vi - f * vr for vi, vr in zip(T[i], T[r])]
        if z[enter] != 0:
            f = z[enter]
            z = [vz - f * vr for vz, vr in zip(z, T[r])]
        basis[r] = enter
        pivots += 1
        if pivots > max_pivots:
            raise RuntimeError("pivot limit exceeded")
    x = [Fraction(0)] * n
    for i, v in enumerate(basis):
        if v < n:
            x[v] = T[i][-1]
    return LPResult(z[-1], tuple(x), pivots)
