"""Post-hoc look at the scored month, written after results-part1.json was read. Not in plan.md;
nothing here changes a verdict. It asks two questions the frozen labels raised:

1. Where is the toxic flow the "bot" label missed? The `other` group (public entry, EOA with
   more than 10 swaps) holds most volume and the worst markout. Split it by entry.
2. Why is retail's volume-weighted markout far above its per-swap mean? Split retail by size.

    PYTHONPATH=src .venv/bin/python docs/research/dex-toxic-flow/explore.py [--out FILE]
"""
import argparse
import json

import numpy as np

import common as C

H = C.PRIMARY_H


def vw(x):
    return float(x[f"mk_{H}"].sum() / x["notional"].sum() * 1e4)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    a = ap.parse_args()
    s = C.account(C.load_swaps(), C.Price())
    s = s[s["scored"]].reset_index(drop=True)
    group = C.label_month(s)
    s = s.assign(group=group)
    tot = s["notional"].sum()
    res = {"horizon_s": H}

    o = s[s["group"] == "other"]
    by = o.groupby("entry")
    tab = by.agg(swaps=("tx", "size"), eoas=("eoa", "nunique"), volume=("notional", "sum"),
                 mk=(f"mk_{H}", "sum")).sort_values("volume", ascending=False)
    senders = s.groupby("entry")["eoa"].nunique()
    rows = []
    for e, r in tab.head(10).iterrows():
        x = o[o["entry"] == e]
        top_eoa_share = float(x.groupby("eoa")["notional"].sum().max() / r["volume"])
        rows.append({"entry": e, "swaps": int(r["swaps"]), "eoas_in_other": int(r["eoas"]),
                     "senders_all_groups": int(senders[e]), "share_month_volume": r["volume"] / tot,
                     "top_eoa_share_of_entry": top_eoa_share, "markout_bps_vw": vw(x)})
    res["other_top_entries"] = rows
    top3 = tab.head(3).index
    res["other_top3"] = {"share_month_volume": float(o[o["entry"].isin(top3)]["notional"].sum() / tot),
                         "markout_bps_vw": vw(o[o["entry"].isin(top3)])}
    res["other_rest"] = {"share_month_volume": float(o[~o["entry"].isin(top3)]["notional"].sum() / tot),
                         "markout_bps_vw": vw(o[~o["entry"].isin(top3)])}

    r = s[s["group"] == "retail"]
    edges = [0, 1e3, 1e4, 1e5, 1e6, np.inf]
    res["retail_by_size"] = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        x = r[(r["notional"] >= lo) & (r["notional"] < hi)]
        if len(x):
            res["retail_by_size"].append({"usdc_from": lo, "usdc_to": None if hi == np.inf else hi,
                                          "swaps": int(len(x)),
                                          "share_retail_volume": float(x["notional"].sum() / r["notional"].sum()),
                                          "markout_bps_vw": vw(x)})
    print(json.dumps(res, indent=2))
    if a.out:
        with open(a.out, "w") as fh:
            json.dump(res, fh, indent=2)


if __name__ == "__main__":
    main()
