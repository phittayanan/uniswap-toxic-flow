"""Post-hoc checks on Part 2, written after the frozen verdict. Not in plan.md; they change
nothing in `results-part2.json` or its verdict.

    PYTHONPATH=src python docs/research/dex-toxic-flow/posthoc.py [--out FILE]

0. HEAD control: rebuild the frozen real rule and the 200 frozen placebos (same seed), and stop
   unless they give results-part2.json's numbers.
1. A placebo matched on time out of the pool: the real June triggers shifted by one random
   offset per draw (circular within June, 1 day to 29 days), each shifted time mapped to the
   first June swap at or after it. Keeps the real triggers' clustering, so the LP is out for a
   share of swaps close to the real rule's.
2. Gas priced at the trigger block's `baseFeePerGas` only (no priority fee), one pull + re-add
   pair per block, 400k gas, ETH at lp.py's `m0`. Needs `data/basefee.jsonl` (fetch_basefee.py).
"""
import argparse
import json
import os

import numpy as np

import common as C
import lp

HERE = os.path.dirname(os.path.abspath(__file__))
SHIFT_SEED, DRAWS, DAY = 20251214, 200, 86400
NAMES = [f"{a}_{T}" for a, T in lp.columns()]


def mean_d(book, trig, passive):
    cols, info = book.run(trig)
    return (cols - passive[:, None]).mean(axis=0), info


def shifted_triggers(book, real, rng):
    t0, L = int(C.MONTH_START.timestamp()), int((C.MONTH_END - C.MONTH_START).total_seconds())
    mi = np.flatnonzero(book.in_span)
    mts = book.ts[mi]
    rt = book.ts[real & book.in_span]
    d = int(rng.integers(DAY, L - DAY + 1))
    shifted = t0 + (rt - t0 + d) % L
    j = np.searchsorted(mts, shifted, side="left")
    j[j == len(mi)] = 0                              # past June's last swap: wrap to its first
    trig = np.zeros_like(real)
    trig[mi[j]] = True
    return trig, d


def summarise(real_d, real_info, draws):
    """draws: list of (mean_d per column, info)."""
    D = np.array([x[0] for x in draws])
    skip = np.array([[x[1][n]["share_of_swaps_skipped"] for n in NAMES] for x in draws])
    out = {}
    for k, n in enumerate(NAMES):
        out[n] = {"real_skipped": real_info[n]["share_of_swaps_skipped"],
                  "median_placebo_skipped": float(np.median(skip[:, k])),
                  "real_mean_d_per_hour": float(real_d[k]),
                  "median_placebo_mean_d_per_hour": float(np.median(D[:, k])),
                  "real_beats_share": float((real_d[k] > D[:, k]).mean())}
    best = D.max(axis=1)
    return out, {"best_mean_d_per_hour_median": float(np.median(best)),
                 "best_mean_d_per_hour_p95": float(np.percentile(best, 95)),
                 "real_beats_share": float((real_d.max() > best).mean()),
                 "best_mean_d_per_hour": best.tolist()}


def gas(book, real, gains, basefee):
    tlast = book.last_trigger_before_block(real)
    out = {}
    for a, T in lp.columns():
        n = f"{a}_{T}"
        opens = real & ((book.ts - tlast) > T) & book.in_span
        idx = np.flatnonzero(opens)
        _, first = np.unique(book.block[idx], return_index=True)
        one = idx[first]
        eth = lp.GAS_PER_ACTION / 1e18
        g_frozen = float(np.nansum(book.block_gas[idx] * eth * book.m0[idx]))
        g_one = float(np.nansum(book.block_gas[one] * eth * book.m0[one]))
        bf = {}
        for lag in (0, 1):
            fee = np.array([basefee[b + lag] for b in book.block[one]], dtype=np.float64)
            bf[lag] = float((fee * eth * book.m0[one]).sum())
        g = gains[n]
        out[n] = {"gross_gain_usdc": g, "actions_frozen": int(len(idx)), "actions_one_per_block": int(len(one)),
                  "gas_frozen_usdc": g_frozen, "gas_one_per_block_usdc": g_one,
                  "gas_basefee_one_per_block_usdc": bf[0],
                  "gas_basefee_next_block_one_per_block_usdc": bf[1],
                  "ratio_frozen": g_frozen / g, "ratio_one_per_block": g_one / g,
                  "ratio_basefee_one_per_block": bf[0] / g,
                  "ratio_basefee_next_block_one_per_block": bf[1] / g}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    ap.add_argument("--draws", type=int, default=DRAWS)
    a = ap.parse_args()
    frozen = json.load(open(f"{HERE}/results-part2.json"))
    s = C.account(C.load_swaps(), C.Price())
    group = C.label_online(s).to_numpy()
    book = lp.Book(s, C.MONTH_START, C.MONTH_END)
    passive = book.hourly(book.pnl)
    real = group == "bot"

    # 0. HEAD control against the frozen file
    real_d, real_info = mean_d(book, real, passive)
    cols, _ = book.run(real)
    gains = dict(zip(NAMES, (cols.sum(axis=0) - passive.sum()).tolist()))
    prng = np.random.default_rng(lp.SEED + 2)
    old = [mean_d(book, lp.placebo_triggers(book, real, prng), passive) for _ in range(a.draws)]
    old_cols, old_best = summarise(real_d, real_info, old)
    control = {"triggers_in_span": int((real & book.in_span).sum()),
               "real_best_mean_d_per_hour": float(real_d.max()),
               "real_beats_share": old_best["real_beats_share"],
               "pull_60_gas_usdc": real_info["pull_60"]["gas_usdc"],
               "pull_60_gross_gain_usdc": gains["pull_60"]}
    ok = (control["triggers_in_span"] == frozen["real"]["triggers_in_span"]
          and np.isclose(control["real_best_mean_d_per_hour"], frozen["real"]["best_mean_d_per_hour"])
          and np.allclose(old_best["best_mean_d_per_hour"], frozen["placebo"]["best_mean_d_per_hour"])
          and control["real_beats_share"] == frozen["placebo"]["real_beats_share"]
          and np.isclose(control["pull_60_gas_usdc"], frozen["gas"]["pull_60"]["gas_usdc"])
          and np.isclose(control["pull_60_gross_gain_usdc"], frozen["gas"]["pull_60"]["gross_gain_usdc_at_ell"]))
    print("HEAD control:", control, "match" if ok else "MISMATCH", flush=True)
    if not ok:
        raise SystemExit("HEAD control does not match results-part2.json; nothing else run")

    # 1. placebo matched on time out of the pool
    srng = np.random.default_rng(SHIFT_SEED)
    new, offsets, counts = [], [], []
    for _ in range(a.draws):
        trig, d = shifted_triggers(book, real, srng)
        new.append(mean_d(book, trig, passive))
        offsets.append(d)
        counts.append(int((trig & book.in_span).sum()))
    new_cols, new_best = summarise(real_d, real_info, new)
    check1 = {"draws": a.draws, "seed": SHIFT_SEED,
              "offset_days": {"min": min(offsets) / DAY, "max": max(offsets) / DAY},
              "placebo_triggers_in_span": {"min": min(counts), "median": float(np.median(counts)),
                                           "max": max(counts)},
              "columns": {n: {"real_skipped": old_cols[n]["real_skipped"],
                              "median_skipped_frozen_placebo": old_cols[n]["median_placebo_skipped"],
                              "median_skipped_shift_placebo": new_cols[n]["median_placebo_skipped"],
                              "real_mean_d_per_hour": old_cols[n]["real_mean_d_per_hour"],
                              "median_mean_d_frozen_placebo": old_cols[n]["median_placebo_mean_d_per_hour"],
                              "median_mean_d_shift_placebo": new_cols[n]["median_placebo_mean_d_per_hour"],
                              "real_beats_frozen_placebo": old_cols[n]["real_beats_share"],
                              "real_beats_shift_placebo": new_cols[n]["real_beats_share"]}
                          for n in NAMES},
              "best_column": {"frozen_placebo": {k: v for k, v in old_best.items() if k != "best_mean_d_per_hour"},
                              "shift_placebo": {k: v for k, v in new_best.items() if k != "best_mean_d_per_hour"},
                              "shift_placebo_best_mean_d_per_hour": new_best["best_mean_d_per_hour"]}}

    # 2. gas at base fee, one action per block
    basefee = {}
    with open(f"{C.DATA}/basefee.jsonl") as fh:
        for line in fh:
            x = json.loads(line)
            basefee[x["block"]] = x["baseFeePerGas"]
    check2 = gas(book, real, gains, basefee)

    res = {"note": "post hoc, not in plan.md; the frozen verdict stands", "head_control": control,
           "check1_shift_placebo": check1, "check2_gas": check2}
    print(json.dumps({k: v for k, v in res.items() if k != "check1_shift_placebo"}, indent=1))
    print(json.dumps({k: v for k, v in check1.items() if k != "best_column"}, indent=1))
    print(json.dumps({k: v for k, v in check1["best_column"].items() if k != "shift_placebo_best_mean_d_per_hour"}, indent=1))
    if a.out:
        with open(a.out, "w") as fh:
            json.dump(res, fh, indent=2)


if __name__ == "__main__":
    main()
