"""Part 1 — who is toxic (plan.md). Labels the scored month's flow and measures LP markout per group.

    PYTHONPATH=src .venv/bin/python docs/research/dex-toxic-flow/study.py [--span warmup|month] [--out FILE]

`--span warmup` is the debugging span named in plan.md; its numbers are never reported.
"""
import argparse
import json

import numpy as np
import pandas as pd

from btcperp.statistic import _counts

import common as C

B, BLOCK_HOURS, SEED = 2000, 24, 20251211
WINDOWS = (12, 60, 300)


def group_table(s, group):
    out = {}
    tot_n, tot_v = len(s), s["notional"].sum()
    for g in ("bot", "retail", "other"):
        x = s[group == g]
        if x.empty:
            continue
        row = {"swaps": int(len(x)), "share_swaps": len(x) / tot_n,
               "volume_usdc": float(x["notional"].sum()), "share_volume": x["notional"].sum() / tot_v,
               "entries": int(x["entry"].nunique()), "eoas": int(x["eoa"].nunique()),
               "fees_usdc": float(x["fee"].sum()),
               "fee_bps_vw": float(x["fee"].sum() / x["notional"].sum() * 1e4),
               # per-swap bps is undefined where |amount0| is 0 (dust swaps); unweighted
               # mean and median skip them, the volume-weighted figures are unaffected
               "zero_notional_swaps": int((x["notional"] == 0).sum())}
        xn = x[x["notional"] > 0]
        for h in C.HORIZONS:
            row[f"markout_bps_vw_{h}"] = float(x[f"mk_{h}"].sum() / x["notional"].sum() * 1e4)
            row[f"markout_bps_mean_{h}"] = float(xn[f"mk_bps_{h}"].mean())
            row[f"markout_bps_median_{h}"] = float(xn[f"mk_bps_{h}"].median())
            row[f"lp_pnl_usdc_{h}"] = float(x[f"pnl_{h}"].sum())
        out[g] = row
    return out


def h1(s, group, h=C.PRIMARY_H):
    """Bootstrap over hours of vw markout(bot) - vw markout(retail)."""
    hour = ((s["ts"] - int(C.MONTH_START.timestamp())) // 3600).astype(int).to_numpy()
    group = group.to_numpy()
    hours = int((C.MONTH_END - C.MONTH_START).total_seconds() // 3600)
    def per_hour(mask, col):
        return np.bincount(hour[mask], weights=s.loc[mask, col], minlength=hours)
    bm, bn = per_hour(group == "bot", f"mk_{h}"), per_hour(group == "bot", "notional")
    rm, rn = per_hour(group == "retail", f"mk_{h}"), per_hour(group == "retail", "notional")
    obs = (bm.sum() / bn.sum() - rm.sum() / rn.sum()) * 1e4
    rng = np.random.default_rng(SEED)
    diffs = []
    for c in _counts(hours, BLOCK_HOURS, B, rng):
        with np.errstate(all="ignore"):     # macOS Accelerate leaves FPU flags dirty
            diffs.append(((c @ bm) / (c @ bn) - (c @ rm) / (c @ rn)) * 1e4)
    d = np.concatenate(diffs)
    if not np.isfinite(d).all():
        raise FloatingPointError("non-finite bootstrap draw")
    lo, hi = np.percentile(d, [2.5, 97.5])
    return {"h": h, "bot_minus_retail_bps": float(obs), "ci95": [float(lo), float(hi)],
            "pass": bool(hi < 0), "bootstrap": {"B": B, "block_hours": BLOCK_HOURS, "rows": hours}}


def after_bot(s, group, h=C.PRIMARY_H):
    """vw markout of swaps in a later block within T s of a bot swap, against all swaps."""
    ts = s["ts"].to_numpy()
    blk = s["block"].to_numpy()
    trig = np.where((group == "bot").to_numpy(), ts, -10 ** 12).astype(np.int64)
    cm = np.maximum.accumulate(trig)
    first = pd.Series(np.arange(len(s))).groupby(blk).transform("min").to_numpy()
    last_before = np.where(first > 0, cm[np.maximum(first - 1, 0)], -10 ** 12)
    out = {"all": float(s[f"mk_{h}"].sum() / s["notional"].sum() * 1e4)}
    for T in WINDOWS:
        inside = (ts - last_before) <= T
        x = s[inside]
        out[f"within_{T}s"] = {"swaps": int(inside.sum()),
                               "markout_bps_vw": float(x[f"mk_{h}"].sum() / x["notional"].sum() * 1e4),
                               "outside_markout_bps_vw": float(s[~inside][f"mk_{h}"].sum()
                                                               / s[~inside]["notional"].sum() * 1e4)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--span", choices=["warmup", "month"], default="month")
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    s = C.load_swaps()
    px = C.Price()
    s = C.account(s, px)
    s = s[s["scored"]] if a.span == "month" else s[~s["scored"]]
    s = s.reset_index(drop=True)
    bad = s[[f"pnl_{h}" for h in C.HORIZONS] + ["m0"]].isna().any(axis=1)
    if bad.any():
        raise RuntimeError(f"{bad.sum()} swaps without a reference price")
    group = C.label_month(s)
    sw = C.sandwich_legs(s, group)
    res = {"span": a.span, "swaps": int(len(s)), "txs": int(s["tx"].nunique()),
           "binance_missing_seconds": px.missing_seconds,
           "groups": group_table(s, group)}
    res["bot_without_sandwich_legs"] = group_table(s[~sw], group[~sw]).get("bot")
    res["sandwich_legs"] = int(sw.sum())
    res["sensitivity"] = {}
    for k in (5, 20):
        gk = C.label_month(s, min_senders=k, max_txs=k)
        res["sensitivity"][f"threshold_{k}"] = {
            g: {kk: v[kk] for kk in ("swaps", "share_volume", f"markout_bps_vw_{C.PRIMARY_H}")}
            for g, v in group_table(s, gk).items()}
    res["H1"] = h1(s, group) if a.span == "month" else "not run on the warm-up"
    res["after_bot_swap"] = after_bot(s, group)
    top = (s.assign(group=group).groupby(["group", "entry"])["notional"].sum()
           .sort_values(ascending=False).groupby(level=0).head(5))
    res["top_entries_by_volume"] = {f"{g}:{e}": float(v) for (g, e), v in top.items()}
    print(json.dumps(res, indent=2))
    if a.out:
        with open(a.out, "w") as fh:
            json.dump(res, fh, indent=2)


if __name__ == "__main__":
    main()
