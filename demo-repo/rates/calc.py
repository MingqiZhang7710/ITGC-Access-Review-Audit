"""Freight rate helpers for a fictional carrier."""
from decimal import ROUND_HALF_UP, Decimal


def fuel_surcharge(base: Decimal, diesel_price: Decimal) -> Decimal:
    """Surcharge is 1% of the base rate for every $0.10 of diesel above $3.00/gal."""
    steps = max(Decimal(0), (diesel_price - Decimal("3.00")) / Decimal("0.10")).to_integral_value()
    return (base * steps / Decimal(100)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def total_rate(base: Decimal, diesel_price: Decimal) -> Decimal:
    return base + fuel_surcharge(base, diesel_price)
