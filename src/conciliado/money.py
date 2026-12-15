"""Money helpers. Internally every amount is an integer number of centavos.

pey and Shopify both speak decimal pesos; convert at the edges with Decimal,
never with float arithmetic.
"""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation


def to_centavos(pesos) -> int:
    """Convert a pesos amount (number or numeric string) to integer centavos.

    Raises ValueError for negatives, non-numbers or sub-centavo precision.
    """
    if isinstance(pesos, bool):
        raise ValueError(f"Invalid pesos amount: {pesos!r}")
    try:
        d = Decimal(str(pesos))
    except InvalidOperation as e:
        raise ValueError(f"Invalid pesos amount: {pesos!r}") from e
    if not d.is_finite() or d < 0:
        raise ValueError(f"Invalid pesos amount: {pesos!r}")
    cents = d * 100
    rounded = cents.to_integral_value(rounding=ROUND_HALF_UP)
    # Tolerate binary float noise (e.g. 0.30000000000000004) but not real fractions of a centavo.
    if abs(cents - rounded) > Decimal("0.0001"):
        raise ValueError(f"Amount has sub-centavo precision: {pesos!r}")
    return int(rounded)


def to_pesos(centavos: int) -> Decimal:
    if not isinstance(centavos, int) or isinstance(centavos, bool) or centavos < 0:
        raise ValueError(f"Invalid centavos amount: {centavos!r}")
    return (Decimal(centavos) / 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def to_pesos_number(centavos: int) -> float:
    """Pesos as a JSON number for the pey API (e.g. 1 -> 0.01, 15000 -> 150.0)."""
    return float(to_pesos(centavos))


def format_mxn(centavos: int) -> str:
    """Human label in es-MX style, e.g. 123456 -> '$1,234.56 MXN'."""
    return f"${to_pesos(centavos):,.2f} MXN"
