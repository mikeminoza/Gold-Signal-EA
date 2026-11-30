import pytest

from goldsignals.risk import lot_size


@pytest.mark.parametrize(
    "balance,risk,sl,lots,amount,fits",
    [
        (1000, 1.0, 2640, 0.01, 10.0, True),  # $10 away -> exactly 0.01
        (1000, 1.0, 2635, 0.01, 15.0, False),  # min lot forced, 1.5% > 1%
        (3000, 1.0, 2640, 0.03, 30.0, True),  # float trap: 0.03 must not floor to 0.02
        (1000, 2.5, 2640, 0.02, 20.0, True),  # rounds down
        (5000, 1.0, 2640, 0.05, 50.0, True),
    ],
)
def test_lot_size(balance, risk, sl, lots, amount, fits):
    r = lot_size(balance, risk, 2645.0, 2650.0, sl)
    assert (r.lots, r.risk_amount, r.fits, r.limit_pct) == (lots, amount, fits, risk)


def test_sell_uses_furthest_entry_from_sl():
    r = lot_size(1000, 1.0, 2655.0, 2660.0, 2665.0)  # furthest entry 2655 -> $10 away
    assert (r.lots, r.risk_amount, r.risk_pct) == (0.01, 10.0, 1.0)
