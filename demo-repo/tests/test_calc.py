from decimal import Decimal

from rates.calc import fuel_surcharge, total_rate


def test_no_surcharge_below_threshold():
    assert fuel_surcharge(Decimal("1000"), Decimal("2.95")) == Decimal("0.00")


def test_surcharge_steps():
    assert fuel_surcharge(Decimal("1000"), Decimal("3.45")) == Decimal("40.00")


def test_total():
    assert total_rate(Decimal("500"), Decimal("3.20")) == Decimal("510.00")
