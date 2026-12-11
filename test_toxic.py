"""Synthetic checks of the accounting, the labels and the trigger windows. No downloaded data.

    PYTHONPATH=src .venv/bin/python -m pytest -q docs/research/dex-toxic-flow/test_toxic.py
"""
import os
import sys

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import common as C  # noqa: E402
import lp  # noqa: E402
from btcperp.statistic import _counts  # noqa: E402


class FlatPrice:
    def __init__(self, path):
        self.path = path            # {ts: price}

    def at(self, ts):
        ts = np.asarray(ts)
        keys = np.array(sorted(self.path))
        vals = np.array([self.path[k] for k in keys])
        i = np.searchsorted(keys, ts - 1, side="right") - 1
        return vals[np.clip(i, 0, len(vals) - 1)]


def swaps(rows):
    s = pd.DataFrame(rows, columns=["block", "ts", "tx", "eoa", "entry", "amount0", "amount1"])
    s["log_index"] = range(len(s))
    s["liquidity"] = 1e18
    s["gas_price"] = 1e9
    s["scored"] = True
    s["swapper_buys_eth"] = s["amount1"] < 0
    return s


def test_lp_pnl_holds_the_fee_and_the_markout():
    # the swapper buys 1 ETH for 2001 USDC at m = 2000; ETH rises to 2010 a minute later
    s = swaps([(1, 1000, "t", "e", "r", 2001.0, -1.0)])
    px = FlatPrice({999: 2000.0, 1059: 2010.0})
    a = C.account(s, px).iloc[0]
    assert np.isclose(a["fee"], 0.0005 * 2001)
    assert np.isclose(a["pnl_0"], 1.0)                       # 2001 - 2000
    assert np.isclose(a["pnl_60"], 2001 - 2010)              # the LP sold ETH before a rise
    assert np.isclose(a["mk_60"], a["pnl_60"] - a["fee"])


def test_month_labels():
    rows = [(1, 10, f"r{i}", f"u{i}", "router", 1.0, -0.0005) for i in range(10)]
    rows += [(2, 20, f"b{i}", "botEOA", "botC", 1.0, -0.0005) for i in range(3)]
    rows += [(3, 30, f"h{i}", "u0", "router", 1.0, -0.0005) for i in range(11)]
    s = swaps(rows)
    g = C.label_month(s)
    assert set(g[s["entry"] == "botC"]) == {"bot"}
    assert set(g[s["eoa"] == "u0"]) == {"other"}                 # 12 txs > 10
    assert set(g[(s["entry"] == "router") & (s["eoa"] != "u0")]) == {"retail"}


def test_online_labels_never_look_ahead():
    # the router reaches 10 senders only in block 10; before that it reads as private
    rows = [(b, b * 12, f"t{b}", f"u{b}", "router", 1.0, -0.0005) for b in range(1, 12)]
    s = swaps(rows)
    g = C.label_online(s).to_numpy()
    assert (g[:10] == "bot").all()          # blocks 1..10: fewer than 10 senders in earlier blocks
    assert g[10] == "retail"                # block 11: 10 senders seen in blocks 1..10


def test_windows_start_in_the_next_block():
    rows = [(1, 12, "a", "x", "botC", 1.0, -1e-3), (1, 12, "b", "y", "r", 1.0, -1e-3),
            (2, 24, "c", "y", "r", 1.0, -1e-3), (3, 36, "d", "y", "r", 1.0, -1e-3),
            (8, 96, "e", "y", "r", 1.0, -1e-3)]
    s = swaps(rows)
    s["m0"] = 2000.0
    s["fee"] = 0.0
    s["notional"] = 1.0
    s[f"pnl_{C.PRIMARY_H}"] = 1.0
    book = lp.Book(s, pd.Timestamp(0, unit="s", tz="UTC"), pd.Timestamp(3600, unit="s", tz="UTC"))
    trig = np.array([True, False, False, False, False])
    gap = book.ts - book.last_trigger_before_block(trig)
    inside_12 = gap <= 12
    # same block as the trigger: untouched; block 2 (12 s later): pulled; block 3 (24 s): not
    assert inside_12.tolist() == [False, False, True, False, False]
    assert ((gap <= 60).tolist()) == [False, False, True, True, False]


def test_spa_mean_rejects_a_plant_and_not_noise():
    rng = np.random.default_rng(0)
    T = 720
    counts = list(_counts(T, 24, 500, np.random.default_rng(1)))
    noise = rng.normal(size=(T, 6))
    assert lp.spa_mean(noise, counts)["p"] > 0.05
    plant = noise.copy()
    plant[:, 2] += 0.3
    assert lp.spa_mean(plant, counts)["p"] < 0.01
