"""Post-hoc data for `posthoc.py` check 2 (not in plan.md): `baseFeePerGas` of every block that
holds a real Part 2 trigger in June 2025, and of the block after it.

    PYTHONPATH=src python docs/research/dex-toxic-flow/fetch_basefee.py [--rpc URL]

Writes `data/basefee.jsonl` (git-ignored), one {"block", "baseFeePerGas"} per line. Resumable.
Every block asked for lies in [22606143, 22820674], June 2025, before the repo's `Holdout`.
"""
import argparse
import json
import os
import time

import common as C
from fetch import rpc

BATCH = 100


def trigger_blocks():
    s = C.load_swaps()
    group = C.label_online(s).to_numpy()
    real = (group == "bot") & s["scored"].to_numpy()
    b = set(s["block"].to_numpy()[real].tolist())
    out = sorted(b | {x + 1 for x in b})
    assert C.MONTH_BLOCK <= out[0] and out[-1] <= C.END_BLOCK, (out[0], out[-1])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--rpc", default="https://rpc.mevblocker.io")
    ap.add_argument("--out", default=f"{C.DATA}/basefee.jsonl")
    a = ap.parse_args()
    blocks = trigger_blocks()
    done = set()
    if os.path.exists(a.out):
        with open(a.out) as fh:
            done = {json.loads(line)["block"] for line in fh}
    todo = [b for b in blocks if b not in done]
    print(f"blocks: {len(blocks)}, {len(done)} done, {len(todo)} to fetch", flush=True)
    with open(a.out, "a") as fh:
        i = 0
        while i < len(todo):
            part = todo[i:i + BATCH]
            out = rpc(a.rpc, [{"jsonrpc": "2.0", "id": j, "method": "eth_getBlockByNumber",
                               "params": [hex(b), False]} for j, b in enumerate(part)])
            if not isinstance(out, list) or any(not o.get("result") for o in out):
                print(f"  batch error at {part[0]}: {str(out)[:200]}; sleeping 30s", flush=True)
                time.sleep(30)
                continue
            for o in out:
                r = o["result"]
                fh.write(json.dumps({"block": int(r["number"], 16),
                                     "baseFeePerGas": int(r["baseFeePerGas"], 16)}) + "\n")
            fh.flush()
            i += BATCH
            if (i // BATCH) % 50 == 0:
                print(f"basefee {i}/{len(todo)}", flush=True)
            time.sleep(0.3)
    print("done", flush=True)


if __name__ == "__main__":
    main()
