from strat import indicators as ind


def test_sma_and_ema_basic():
    vals = [1, 2, 3, 4, 5]
    assert ind.sma(vals, 3) == [None, None, 2.0, 3.0, 4.0]
    e = ind.ema(vals, 3)
    assert e[:2] == [None, None] and e[2] == 2.0 and abs(e[4] - 4.0) < 1e-9


def test_rsi_extremes():
    up = list(range(1, 30))
    assert ind.rsi(up, 14)[-1] == 100.0
    down = list(range(30, 1, -1))
    assert ind.rsi(down, 14)[-1] < 1.0


def test_crosses():
    a = [1, 2, 3]
    b = [2, 2, 2]
    assert ind.crossed_above(a, b)
    assert not ind.crossed_below(a, b)


def test_highest_lowest():
    assert ind.highest([1, 5, 2, 4], 2) == [None, 5, 5, 4]
    assert ind.lowest([1, 5, 2, 4], 2) == [None, 1, 2, 2]
