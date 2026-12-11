"""Part 2 — an LP that steps aside after a bot swap, against a passive LP (plan.md).

    PYTHONPATH=src .venv/bin/python docs/research/dex-toxic-flow/lp.py [--span warmup|month] [--out FILE]

Order of the run, as declared: the planted positive control first, then the real rule, the
retail-trigger control and the random-trigger placebos.
"""
import argparse
import json

import numpy as np
import pandas as pd

from btcperp.statistic import _counts, _Spa

import common as C

B, BLOCK_HOURS, SEED, PLACEBOS = 2000, 24, 20251211, 200
ACTIONS = {"pull": 0.0, "widen": 0.5}
WINDOWS = (12, 60, 300)
GAS_PER_ACTION = 400_000
ALPHA = 0.05


def columns():
    return [(a, T) for a in ACTIONS for T in WINDOWS]


class Book:
    """Everything the grid needs, as flat arrays in chain order."""

    def __init__(self, s, span_start, span_end):
        self.ts = s["ts"].to_numpy(dtype=np.int64)
        self.block = s["block"].to_numpy()
        idx = np.arange(len(s))
        self.first_in_block = pd.Series(idx).groupby(self.block).transform("min").to_numpy()
        # the passive LP's PnL per swap, per unit of liquidity scaled to 1% of median L
        L = s["liquidity"].to_numpy(dtype=np.float64)
        self.ell = 0.01 * float(np.median(L[s["scored"].to_numpy()]))
        self.share = self.ell / (L + self.ell)
        self.pnl = self.share * s[f"pnl_{C.PRIMARY_H}"].to_numpy()
        self.fee = self.share * s["fee"].to_numpy()
        self.notional = self.share * s["notional"].to_numpy()
        self.in_span = ((self.ts >= int(span_start.timestamp()))
                        & (self.ts < int(span_end.timestamp())))
        self.hour = ((self.ts - int(span_start.timestamp())) // 3600).astype(np.int64)
        self.hours = int((span_end - span_start).total_seconds() // 3600)
        self.all_hour = (self.ts - int(C.WARMUP_START.timestamp())) // 3600
        gp = s["gas_price"].to_numpy(dtype=np.float64)
        self.block_gas = pd.Series(gp).groupby(self.block).transform("median").to_numpy()
        self.m0 = s["m0"].to_numpy()

    def last_trigger_before_block(self, trig):
        """For each swap, the latest trigger time in a strictly earlier block."""
        t = np.where(trig, self.ts, -10 ** 12)
        cm = np.maximum.accumulate(t)
        f = self.first_in_block
        return np.where(f > 0, cm[np.maximum(f - 1, 0)], -10 ** 12)

    def hourly(self, x):
        m = self.in_span
        return np.bincount(self.hour[m], weights=x[m], minlength=self.hours)

    def run(self, trig):
        """The 6 columns' hourly PnL, plus each column's action count and gas bill."""
        last = self.last_trigger_before_block(trig)
        gap = self.ts - last
        out, info = [], {}
        for a, T in columns():
            inside = gap <= T
            k = np.where(inside, ACTIONS[a], 1.0)
            out.append(self.hourly(self.pnl * k))
            # one pull/re-add pair per window opened: a trigger with no window already open
            tlast = self.last_trigger_before_block(trig)
            opens = trig & ((self.ts - tlast) > T) & self.in_span
            gas = float(np.nansum(self.block_gas[opens] * GAS_PER_ACTION / 1e18 * self.m0[opens]))
            info[f"{a}_{T}"] = {"actions": int(opens.sum()), "gas_usdc": gas,
                                "share_of_swaps_skipped": float((inside & self.in_span).sum()
                                                                / self.in_span.sum()),
                                "fees_kept": float((self.fee * k)[self.in_span].sum()
                                                   / self.fee[self.in_span].sum())}
        return np.column_stack(out), info


def spa_mean(d, counts):
    """Hansen's SPA on the mean of the columns of `d` (rows x k), the repo's `_Spa.result()`
    lines with the mean in place of the Sharpe."""
    T = d.shape[0]
    obs = d.mean(axis=0)
    with np.errstate(all="ignore"):     # macOS Accelerate leaves FPU flags dirty (statistic.py)
        draws = np.concatenate([(c @ d) / T for c in counts], axis=0)
    if not np.isfinite(draws).all():
        raise FloatingPointError("non-finite bootstrap mean")
    om = draws.std(axis=0, ddof=1)
    live = om > 0
    if not live.any():
        return {"p": None}
    z = np.where(live, obs / np.where(live, om, 1.0), -np.inf)
    threshold = -np.sqrt(2 * np.log(np.log(T)))
    keep = z >= threshold
    zb = (draws - np.where(keep, obs, 0.0)) / np.where(live, om, 1.0)
    zb = np.where(live, zb, -np.inf)
    p = float((np.maximum(zb.max(axis=1), 0.0) >= max(0.0, z.max())).mean())
    return {"p": p, "z_max": float(z.max()), "selected": int(z.argmax()),
            "trimmed": int((~keep).sum()), "obs_mean_per_hour": obs.tolist()}


def spa_sharpe(cols, bench, counts):
    names = [f"{a}_{T}" for a, T in columns()]
    pr = _Spa(cols, bench, 24 * 365, names)
    for c in counts:
        pr.feed(c)
    r = pr.result()
    return {"p": r.p, "reason": r.reason, "selected": r.selected, "z_max": r.z_max}


def placebo_triggers(book, real, rng):
    """The real triggers' count per hour, moved to swaps drawn at random within the same hour."""
    trig = np.zeros_like(real)
    hrs = book.all_hour
    order = np.argsort(hrs, kind="stable")
    bounds = np.searchsorted(hrs[order], np.arange(hrs.max() + 2))
    n_per = np.bincount(hrs[real], minlength=hrs.max() + 1)
    for h in np.flatnonzero(n_per):
        pool = order[bounds[h]:bounds[h + 1]]
        trig[rng.choice(pool, size=min(n_per[h], len(pool)), replace=False)] = True
    return trig


def planted_triggers(book, real, mk, rng):
    """Positive control: each random trigger, with probability 0.5, moved to the last swap of the
    block before one of its hour's worst-decile markout swaps (look-ahead)."""
    trig = placebo_triggers(book, real, rng)
    hrs = book.all_hour
    df = pd.DataFrame({"h": hrs, "mk": mk})
    cut = df.groupby("h")["mk"].transform(lambda x: x.quantile(0.1)).to_numpy()
    worst = np.flatnonzero((mk <= cut) & (book.first_in_block > 0))
    worst_by_h = pd.Series(worst).groupby(hrs[worst]).apply(list).to_dict()
    for i in np.flatnonzero(trig):
        if rng.random() < 0.5 and hrs[i] in worst_by_h:
            j = rng.choice(worst_by_h[hrs[i]])
            trig[i] = False
            trig[book.first_in_block[j] - 1] = True
    return trig


def evaluate(book, trig, counts, passive):
    cols, info = book.run(trig)
    d = cols - passive[:, None]
    return {"spa_mean": spa_mean(d, counts), "spa_sharpe": spa_sharpe(cols, passive, counts),
            "total_pnl_usdc": dict(zip([f"{a}_{T}" for a, T in columns()], cols.sum(axis=0).tolist())),
            "best_mean_d_per_hour": float(d.mean(axis=0).max()), "info": info}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--span", choices=["warmup", "month"], default="month")
    ap.add_argument("--placebos", type=int, default=PLACEBOS)
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    s = C.account(C.load_swaps(), C.Price())
    if s[["m0", f"pnl_{C.PRIMARY_H}"]].isna().any().any():
        raise RuntimeError("swaps without a reference price")
    group = C.label_online(s).to_numpy()
    span = ((C.WARMUP_START + pd.Timedelta(days=1), C.MONTH_START) if a.span == "warmup"
            else (C.MONTH_START, C.MONTH_END))
    book = Book(s, *span)
    rng = np.random.default_rng(SEED)
    counts = list(_counts(book.hours, BLOCK_HOURS, B, rng))
    passive = book.hourly(book.pnl)
    res = {"span": a.span, "hours": book.hours, "ell": book.ell,
           "passive": {"pnl_usdc": float(passive.sum()),
                       "fees_usdc": float(book.fee[book.in_span].sum()),
                       "markout_usdc": float(passive.sum() - book.fee[book.in_span].sum()),
                       "notional_usdc": float(book.notional[book.in_span].sum())},
           "columns": [f"{x}_{T}" for x, T in columns()]}
    real = group == "bot"
    mk = s[f"mk_{C.PRIMARY_H}"].to_numpy()

    # 1. the planted positive control, first
    res["positive_control"] = evaluate(book, planted_triggers(book, real, mk, np.random.default_rng(SEED + 1)),
                                       counts, passive)
    print("positive control p:", res["positive_control"]["spa_mean"]["p"], flush=True)
    # 2. the real rule
    res["real"] = evaluate(book, real, counts, passive)
    res["real"]["triggers_in_span"] = int((real & book.in_span).sum())
    # 3. retail-trigger control
    res["retail_trigger"] = evaluate(book, group == "retail", counts, passive)
    # 4. random-trigger placebos
    prng = np.random.default_rng(SEED + 2)
    best, ps = [], []
    for i in range(a.placebos):
        e = evaluate(book, placebo_triggers(book, real, prng), counts, passive)
        best.append(e["best_mean_d_per_hour"])
        ps.append(e["spa_mean"]["p"])
        if i % 20 == 0:
            print(f"placebo {i}: best {best[-1]:.4f} p {ps[-1]}", flush=True)
    best, ps = np.array(best), np.array(ps, dtype=float)
    r = res["real"]["best_mean_d_per_hour"]
    res["placebo"] = {"draws": len(best), "best_mean_d_per_hour": best.tolist(),
                      "real_beats_share": float((r > best).mean()),
                      "spa_rejection_rate": float((ps < ALPHA).mean())}
    pos_ok = res["positive_control"]["spa_mean"]["p"] < ALPHA
    edge = (res["real"]["spa_mean"]["p"] < ALPHA and res["placebo"]["real_beats_share"] >= 0.95 and pos_ok)
    res["verdict"] = "edge" if edge else ("underpowered" if not pos_ok else "no edge")
    # gas hurdle: the LP size at which the best column's gross gain covers its gas
    gains = {k: v - res["passive"]["pnl_usdc"] for k, v in res["real"]["total_pnl_usdc"].items()}
    res["gas"] = {k: {"gross_gain_usdc_at_ell": gains[k], "gas_usdc": res["real"]["info"][k]["gas_usdc"],
                      "breakeven_ell_multiple": (res["real"]["info"][k]["gas_usdc"] / gains[k]
                                                 if gains[k] > 0 else None)}
                  for k in gains}
    print(json.dumps({k: v for k, v in res.items() if k != "placebo"}, indent=2, default=float))
    print("placebo:", {k: v for k, v in res["placebo"].items() if k != "best_mean_d_per_hour"})
    print("verdict:", res["verdict"])
    if a.out:
        with open(a.out, "w") as fh:
            json.dump(res, fh, indent=2, default=float)


if __name__ == "__main__":
    main()
