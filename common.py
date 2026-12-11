"""Shared loading and accounting for the study (plan.md). One formula for both parts:

    LP PnL_h = amount0_USDC + amount1_ETH * m(t + h)    (pool's side; holds the 5 bps fee)
    fee      = 0.0005 * amount_in, in USDC at m(t)
    markout_h = LP PnL_h - fee

`m(t)` is the close of the Binance 1 s bar covering [t - 1 s, t), ETHUSDT / USDCUSDT,
forward-filled over missing bars.
"""
import json
import os
import zipfile

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("DEX_DATA", f"{HERE}/data")

FEE = 0.0005
HORIZONS = (0, 12, 60, 300)
PRIMARY_H = 60
WARMUP_START = pd.Timestamp("2025-05-25", tz="UTC")
MONTH_START = pd.Timestamp("2025-06-01", tz="UTC")
MONTH_END = pd.Timestamp("2025-07-01", tz="UTC")
FIRST_BLOCK, MONTH_BLOCK, END_BLOCK = 22556133, 22606143, 22820674

# plan.md, Part 1 labels
PUBLIC_MIN_SENDERS = 10
RETAIL_MAX_TXS = 10


def _int256(h):
    v = int(h, 16)
    return v - (1 << 256) if v >= 1 << 255 else v


def load_swaps(data=DATA):
    """Every Swap log, one row each, in chain order, joined to its transaction."""
    rows = []
    d = f"{data}/logs"
    for f in sorted(os.listdir(d), key=lambda s: int(s.split(".")[0]) if s[0].isdigit() else -1):
        if not f.endswith(".jsonl"):
            continue
        with open(f"{d}/{f}") as fh:
            for line in fh:
                x = json.loads(line)
                if x.get("removed"):
                    continue
                w = x["data"][2:]
                a0, a1 = _int256(w[0:64]), _int256(w[64:128])
                rows.append((int(x["blockNumber"], 16), int(x["logIndex"], 16),
                             int(x["blockTimestamp"], 16), x["transactionHash"],
                             "0x" + x["topics"][1][-40:], "0x" + x["topics"][2][-40:],
                             a0 / 1e6, a1 / 1e18, int(w[192:256], 16)))
    s = pd.DataFrame(rows, columns=["block", "log_index", "ts", "tx", "sender", "recipient",
                                    "amount0", "amount1", "liquidity"])
    s = s.sort_values(["block", "log_index"], kind="stable").reset_index(drop=True)
    tx = pd.read_json(f"{data}/txs.jsonl", lines=True, dtype=False)
    tx = tx.drop_duplicates("hash")
    tx["gas_price"] = tx["gasPrice"].map(lambda v: int(v, 16) if isinstance(v, str) else np.nan)
    tx = tx.rename(columns={"hash": "tx", "from": "eoa", "to": "entry"})[["tx", "eoa", "entry", "gas_price"]]
    s = s.merge(tx, on="tx", how="left")
    missing = s["eoa"].isna().sum()
    if missing:
        raise RuntimeError(f"{missing} swaps have no transaction row; re-run fetch.py")
    s["eoa"] = s["eoa"].str.lower()
    s["entry"] = s["entry"].str.lower()
    s["time"] = pd.to_datetime(s["ts"], unit="s", utc=True)
    s["scored"] = (s["block"] >= MONTH_BLOCK) & (s["block"] < END_BLOCK)
    # the swapper buys ETH when ETH leaves the pool
    s["swapper_buys_eth"] = s["amount1"] < 0
    return s


def _kline_closes(path):
    with zipfile.ZipFile(path) as z, z.open(z.namelist()[0]) as fh:
        k = pd.read_csv(fh, header=None, usecols=[0, 4], names=["open_time", "close"])
    if not np.issubdtype(k["open_time"].dtype, np.number):      # a header row, if present
        k = k[pd.to_numeric(k["open_time"], errors="coerce").notna()].astype(float)
    t = k["open_time"].to_numpy(dtype=np.int64)
    # Binance spot files switched to microseconds on 2025-01-01
    t = np.where(t > 10 ** 14, t // 1_000_000, t // 1_000)
    return t, k["close"].to_numpy(dtype=np.float64)


class Price:
    """ETH in USDC by the second: `at(t)` is the close of the bar opening at t - 1."""

    def __init__(self, data=DATA):
        b = f"{data}/binance"
        self.t0 = int(WARMUP_START.timestamp())
        n = 38 * 86400
        grids, self.missing_seconds = {}, {}
        for sym in ("ETHUSDT", "USDCUSDT"):
            g = np.full(n, np.nan)
            files = sorted(f for f in os.listdir(b) if f.startswith(sym + "-1s-"))
            for f in files:
                t, c = _kline_closes(f"{b}/{f}")
                i = t - self.t0
                ok = (i >= 0) & (i < n)
                g[i[ok]] = c[ok]
            self.missing_seconds[sym] = int(np.isnan(g).sum())     # filled forward below
            grids[sym] = pd.Series(g).ffill().to_numpy()
        self.eth_usdt = grids["ETHUSDT"]
        self.usdc_usdt = grids["USDCUSDT"]
        self.grid = self.eth_usdt / self.usdc_usdt

    def at(self, ts):
        i = np.asarray(ts, dtype=np.int64) - 1 - self.t0
        return self.grid[i]


def account(s, px):
    """Adds m(t), notional, fee, and LP PnL / markout at each horizon (USDC and bps)."""
    s = s.copy()
    s["m0"] = px.at(s["ts"])
    s["notional"] = s["amount0"].abs()
    usdc_in = s["amount0"] > 0
    s["fee"] = FEE * np.where(usdc_in, s["amount0"], s["amount1"] * s["m0"])
    for h in HORIZONS:
        m = px.at(s["ts"] + h)
        s[f"pnl_{h}"] = s["amount0"] + s["amount1"] * m
        s[f"mk_{h}"] = s[f"pnl_{h}"] - s["fee"]
        s[f"mk_bps_{h}"] = s[f"mk_{h}"] / s["notional"] * 1e4
    s["fee_bps"] = s["fee"] / s["notional"] * 1e4
    return s


def label_month(s, min_senders=PUBLIC_MIN_SENDERS, max_txs=RETAIL_MAX_TXS):
    """Part 1 labels over the rows given (a description: look-ahead allowed)."""
    senders = s.groupby("entry")["eoa"].nunique()
    freq = s.groupby("eoa")["tx"].nunique()
    public = s["entry"].map(senders) >= min_senders
    heavy = s["eoa"].map(freq) > max_txs
    return pd.Series(np.where(~public, "bot", np.where(heavy, "other", "retail")), index=s.index)


def sandwich_legs(s, group):
    """A bot swap whose entry contract has an opposite-direction swap, in another tx, in the
    same block."""
    b = s[group == "bot"][["block", "entry", "tx", "swapper_buys_eth"]]
    g = b.groupby(["block", "entry"])
    both_sides = g["swapper_buys_eth"].transform("nunique") > 1
    many_tx = g["tx"].transform("nunique") > 1
    out = pd.Series(False, index=s.index)
    out.loc[b.index] = (both_sides & many_tx).to_numpy()
    return out


def label_online(s, min_senders=PUBLIC_MIN_SENDERS, max_txs=RETAIL_MAX_TXS):
    """Part 2 labels: at a swap in block B, only swaps in blocks < B count (from the warm-up's
    start). `s` must be in chain order."""
    blocks = s["block"].to_numpy()
    # entry is public at B when its min_senders-th distinct sender first appeared before B
    first = s.groupby(["entry", "eoa"])["block"].min().reset_index()
    first = first.sort_values(["entry", "block"], kind="stable")
    first["rank"] = first.groupby("entry").cumcount() + 1
    public_from = first[first["rank"] == min_senders].set_index("entry")["block"]
    pf = s["entry"].map(public_from).fillna(np.inf).to_numpy()
    public = pf < blocks
    # an EOA's tx count in earlier blocks
    t = s.drop_duplicates("tx")[["tx", "eoa", "block"]].copy()
    t["n"] = t.groupby("eoa").cumcount()        # txs before this one, in chain order
    # txs in the same block are not "earlier": take the count at the eoa's first tx in the block
    t["n_before_block"] = t.groupby(["eoa", "block"])["n"].transform("min")
    n_before = s["tx"].map(t.set_index("tx")["n_before_block"]).to_numpy()
    heavy = n_before > max_txs
    return pd.Series(np.where(~public, "bot", np.where(heavy, "other", "retail")), index=s.index)
