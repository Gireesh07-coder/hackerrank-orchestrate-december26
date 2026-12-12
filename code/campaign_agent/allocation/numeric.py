"""Exact numeric helpers for the allocation layer.

* Money is ``Decimal``, converted from the stored float through its shortest
  repr (``Decimal(str(x))``), so 369.55 stays 369.55 and never becomes
  369.5500000000000113686837721616029739379882812.
* Rates are ``fractions.Fraction`` so threshold comparisons are exact.
* Rounding happens only at explicit financial boundaries, with ROUND_HALF_UP
  (approved engineering decision Q4). Candidate generation never rounds.
"""
from decimal import ROUND_HALF_UP, Decimal
from fractions import Fraction
from typing import Optional, Union

Number = Union[int, float, str, Decimal]


def money(value: Optional[Number]) -> Optional[Decimal]:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, float):
        return Decimal(repr(value))
    return Decimal(value)


def ratio(numerator: int, denominator: int) -> Fraction:
    if denominator == 0:
        raise ZeroDivisionError("ratio with zero denominator")
    return Fraction(numerator, denominator)


def percent(numerator: int, denominator: int) -> Fraction:
    return ratio(numerator, denominator) * 100


def round_half_up(value: Union[Decimal, Fraction, int], places: int = 2) -> Decimal:
    """Round at a financial boundary (ROUND_HALF_UP). Exact for Fraction inputs."""
    if places < 0:
        raise ValueError("places must be >= 0")
    if isinstance(value, Fraction):
        # Exact: half away from zero on the rational, same as Decimal ROUND_HALF_UP.
        scaled = abs(value) * 10 ** places
        q, r = divmod(scaled.numerator, scaled.denominator)
        if 2 * r >= scaled.denominator:
            q += 1
        result = Decimal(q).scaleb(-places)
        return -result if value < 0 else result
    return Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
