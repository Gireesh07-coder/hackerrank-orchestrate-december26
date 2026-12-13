"""D1 rounding policy for the report layer.

* Reported metric values: ROUND_HALF_EVEN to 2 dp (``reported``). This is
  the worked-sample convention (10/10 distinguishing ties, discovery §2.2).
* Financial calculations at defined boundaries: the existing P1.1
  ``numeric.round_half_up`` (``financial``). It is re-exported, not changed.
* Threshold checks never use either: they compare the exact value.

Both functions are exact for ``Fraction`` inputs: no float and no
intermediate decimal division is involved.
"""
from __future__ import annotations

from decimal import Decimal
from fractions import Fraction
from typing import Optional, Union

from ..allocation.numeric import round_half_up

Exact = Union[Fraction, Decimal, int]


def _fraction(value: Exact) -> Fraction:
    if isinstance(value, bool):
        raise TypeError("bool is not a number here")
    if isinstance(value, (Fraction, int)):
        return Fraction(value)
    if isinstance(value, Decimal):
        return Fraction(value)
    raise TypeError(f"exact number required, got {type(value).__name__}")


def reported(value: Optional[Exact], places: int = 2) -> Optional[Decimal]:
    """Round half to even at ``places`` decimals, exactly. None stays None."""
    if value is None:
        return None
    if places < 0:
        raise ValueError("places must be >= 0")
    x = _fraction(value)
    scaled = abs(x) * 10 ** places
    q, r = divmod(scaled.numerator, scaled.denominator)
    twice = 2 * r
    if twice > scaled.denominator or (twice == scaled.denominator and q % 2 == 1):
        q += 1
    out = Decimal(q).scaleb(-places)
    return -out if x < 0 and q else out


def financial(value: Optional[Exact], places: int = 2) -> Optional[Decimal]:
    """Financial boundary rounding: delegates to P1.1 ``round_half_up``."""
    if value is None:
        return None
    return round_half_up(_fraction(value), places)


def display(value: Optional[Decimal]) -> Optional[str]:
    """Trim trailing zeros for presentation (6.00 -> '6', 2.80 -> '2.8')."""
    if value is None:
        return None
    s = format(value, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s in ("-0", "") else s
