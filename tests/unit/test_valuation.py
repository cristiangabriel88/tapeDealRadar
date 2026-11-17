import pytest

from retroradar.pipeline.valuation import Assumptions, Comp, estimate


def comps(*prices: float) -> list[Comp]:
    return [Comp(f"Akai GX-F91 #{n}", p, "RON", p, f"https://olx.ro/{n}", "OLX search") for n, p in enumerate(prices)]


A = Assumptions(repair_cost=100, shipping=25, fee_pct=0, haggle_pct=10, margin_pct=25)


def test_fewer_than_three_prices_is_insufficient():
    est = estimate(500, comps(1000, 1200), A)
    assert est.insufficient and est.profit is None and est.max_bid is None
    assert len(est.used) == 2


def test_profit_and_max_bid():
    est = estimate(500, comps(1000, 1100, 1200, 1300, 1400), A)
    assert (est.p25, est.median, est.p75) == (1100, 1200, 1300)
    assert est.resale == pytest.approx(1080)  # 10% haggle off the median asking price
    assert est.profit == pytest.approx(1080 - 100 - 25 - 500)
    assert est.profit_low == pytest.approx(1100 * 0.9 - 125 - 500)
    assert est.profit_high == pytest.approx(1300 * 0.9 - 125 - 500)
    assert est.max_bid == pytest.approx(1080 - 125 - 0.25 * 1080)


def test_outliers_are_left_out():
    est = estimate(500, comps(1000, 1100, 1200, 1300, 9000), A)
    assert [c.price for c in est.used] == [1000, 1100, 1200, 1300]
    assert est.median == 1150


def test_repair_override_and_selling_fee():
    base = estimate(500, comps(1000, 1200, 1400), A)
    assert estimate(500, comps(1000, 1200, 1400), A, repair_override=0).profit == pytest.approx(base.profit + 100)
    with_fee = estimate(500, comps(1000, 1200, 1400), Assumptions(fee_pct=10, haggle_pct=10))
    assert with_fee.fees == pytest.approx(108)
    assert with_fee.profit == pytest.approx(base.profit - 108)


def test_no_asking_price_still_gives_max_bid():
    est = estimate(None, comps(1000, 1200, 1400), A)
    assert est.profit is None and est.max_bid == pytest.approx(1080 - 125 - 270)


def test_max_bid_never_negative():
    assert estimate(10, comps(100, 110, 120), A).max_bid == 0


def test_currency_conversion():
    a = Assumptions(eur_ron=5)
    assert a.to_ron(100, "EUR") == 500
    assert a.to_ron(100, "RON") == 100 and a.to_ron(100, None) == 100
    assert a.to_ron(100, "USD") is None and a.to_ron(None, "RON") is None
