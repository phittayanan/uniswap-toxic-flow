"""Download the study's raw data into `data/` (git-ignored). Resumable: re-run to continue.

    python3 docs/research/dex-toxic-flow/fetch.py [--data DIR] [--rpc URL]

1. `Swap` logs of the Uniswap v3 USDC/WETH 0.05% pool over blocks [22556133, 22820674)
   (2025-05-25 → 2025-07-01 UTC), 1,000 blocks per call, one JSON-lines file per chunk.
2. `from`, `to`, `gasPrice` of every swap transaction, 100 per JSON-RPC batch.
3. Binance spot ETHUSDT and USDCUSDT 1 s klines, one zip per day, 2025-05-25 → 2025-07-01.

Standard library only. Nothing dated 2025-08-01 or later is requested (see plan.md).
"""
import argparse
import datetime as dt
import json
import os
import time
import urllib.error
import urllib.request

POOL = "0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640"
SWAP_TOPIC = "0xc42079f94a6350d7e6235f29174924f928cc2ac818eb64fed8004e115fbcca67"
FIRST_BLOCK, END_BLOCK = 22556133, 22820674          # plan.md: warm-up start, month end
CHUNK = 1000
BATCH = 100
DAYS = [dt.date(2025, 5, 25) + dt.timedelta(days=i) for i in range(38)]   # through 2025-07-01
BINANCE = "https://data.binance.vision/data/spot/daily/klines/{sym}/1s/{sym}-1s-{day}.zip"
HEADERS = {"content-type": "application/json", "user-agent": "Mozilla/5.0 (research script)"}

assert DAYS[-1] == dt.date(2025, 7, 1) and DAYS[-1] < dt.date(2025, 8, 1)


def rpc(url, payload, tries=8):
    body = json.dumps(payload).encode()
    for k in range(tries):
        try:
            req = urllib.request.Request(url, data=body, headers=HEADERS)
            return json.load(urllib.request.urlopen(req, timeout=120))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, ConnectionError) as e:
            wait = min(60, 2 ** k)
            print(f"  retry {k + 1} after {type(e).__name__}: {str(e)[:80]} (sleep {wait}s)", flush=True)
            time.sleep(wait)
    raise RuntimeError("RPC failed after retries")


def fetch_logs(url, out):
    os.makedirs(out, exist_ok=True)
    for lo in range(FIRST_BLOCK, END_BLOCK, CHUNK):
        hi = min(lo + CHUNK, END_BLOCK) - 1
        path = f"{out}/{lo}.jsonl"
        if os.path.exists(path):
            continue
        d = rpc(url, {"jsonrpc": "2.0", "id": 1, "method": "eth_getLogs",
                      "params": [{"address": POOL, "topics": [SWAP_TOPIC],
                                  "fromBlock": hex(lo), "toBlock": hex(hi)}]})
        if "result" not in d:
            raise RuntimeError(f"getLogs {lo}-{hi}: {d.get('error')}")
        tmp = path + ".tmp"
        with open(tmp, "w") as fh:
            for x in d["result"]:
                fh.write(json.dumps(x) + "\n")
        os.replace(tmp, path)
        print(f"logs {lo}-{hi}: {len(d['result'])}", flush=True)


def fetch_txs(url, logs_dir, path):
    hashes = []
    for f in sorted(os.listdir(logs_dir)):
        if f.endswith(".jsonl"):
            with open(f"{logs_dir}/{f}") as fh:
                hashes.extend(json.loads(line)["transactionHash"] for line in fh)
    hashes = list(dict.fromkeys(hashes))
    done = set()
    if os.path.exists(path):
        with open(path) as fh:
            done = {json.loads(line)["hash"] for line in fh}
    todo = [h for h in hashes if h not in done]
    print(f"txs: {len(hashes)} unique, {len(done)} done, {len(todo)} to fetch", flush=True)
    with open(path, "a") as fh:
        for i in range(0, len(todo), BATCH):
            part = todo[i:i + BATCH]
            out = rpc(url, [{"jsonrpc": "2.0", "id": j, "method": "eth_getTransactionByHash",
                             "params": [h]} for j, h in enumerate(part)])
            if not isinstance(out, list):
                print(f"  batch error: {str(out)[:200]}; sleeping 30s", flush=True)
                time.sleep(30)
                continue
            got = 0
            for o in out:
                r = o.get("result")
                if r:
                    fh.write(json.dumps({"hash": r["hash"], "from": r["from"], "to": r["to"],
                                         "gasPrice": r.get("gasPrice"),
                                         "blockNumber": r["blockNumber"]}) + "\n")
                    got += 1
            fh.flush()
            if (i // BATCH) % 20 == 0:
                print(f"txs {i + got}/{len(todo)}", flush=True)
            time.sleep(0.3)


def fetch_binance(out):
    os.makedirs(out, exist_ok=True)
    for sym in ("ETHUSDT", "USDCUSDT"):
        for day in DAYS:
            path = f"{out}/{sym}-1s-{day}.zip"
            if os.path.exists(path):
                continue
            url = BINANCE.format(sym=sym, day=day)
            for k in range(6):
                try:
                    req = urllib.request.Request(url, headers={"user-agent": HEADERS["user-agent"]})
                    data = urllib.request.urlopen(req, timeout=120).read()
                    break
                except urllib.error.URLError as e:
                    print(f"  retry {url}: {e}", flush=True)
                    time.sleep(2 ** k)
            else:
                raise RuntimeError(url)
            with open(path + ".tmp", "wb") as fh:
                fh.write(data)
            os.replace(path + ".tmp", path)
            print(f"binance {sym} {day}: {len(data):,} bytes", flush=True)


def main():
    here = os.path.dirname(os.path.abspath(__file__))
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=f"{here}/data")
    ap.add_argument("--rpc", default="https://rpc.mevblocker.io")
    ap.add_argument("--only", choices=["logs", "txs", "binance"], default=None)
    a = ap.parse_args()
    if a.only in (None, "binance"):
        fetch_binance(f"{a.data}/binance")
    if a.only in (None, "logs"):
        fetch_logs(a.rpc, f"{a.data}/logs")
    if a.only in (None, "txs"):
        fetch_txs(a.rpc, f"{a.data}/logs", f"{a.data}/txs.jsonl")
    print("done", flush=True)


if __name__ == "__main__":
    main()
