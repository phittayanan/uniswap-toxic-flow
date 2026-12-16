# Who is toxic on a Uniswap v3 pool, and can an LP step aside?

A markout study of the Uniswap v3 USDC/WETH 0.05% pool in June 2025: which swappers leave the
liquidity providers worse off, and whether an LP that pulls its liquidity right after a bot swap
beats one that stays in.

**Answer: not by the declared tests.** Bot flow marks out 7.5 bps worse than retail at 60 s, but
the 95% interval is [−14.9, +1.8] bps. Stepping aside after a bot swap beats a passive LP, but so
does stepping aside at random: the real trigger beats 86.5% of 200 random placebos, short of the
95% required. At the plan's gas pricing, acting on it costs far more than it gains.

## Question

A passive LP is paid a 5 bps fee on every swap, and loses whenever the swapper knew where the
price was going (adverse selection). Two questions:

1. **Who is toxic?** Is flow from privately owned contracts ("bots") worse for the LP than retail
   flow through public routers?
2. **Can an LP use that?** If the LP pulls or widens its liquidity for a few seconds after a bot
   swap, does it beat staying in?

## Data

- **Pool:** Uniswap v3 USDC/WETH 0.05%, `0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640`.
- **Swaps:** every `Swap` log from a public archive RPC, joined to each transaction's sender,
  entry contract and gas price. 156,507 swaps in 152,076 transactions in June 2025.
- **Reference price:** Binance spot `ETHUSDT ÷ USDCUSDT`, 1-second klines from
  [data.binance.vision](https://data.binance.vision/). No missing seconds.
- **Warm-up:** 2025-05-25 → 2025-06-01, used only to seed the online labels and debug the code.
  No number from it is reported.

## Method

Every rule was frozen in [`plan.md`](plan.md) before any data was downloaded.

- **Markout** of a swap, from the pool's side: `amount0_USDC + amount1_ETH × m(t + h)` minus the
  fee, in bps of the swap's USDC notional. `h = 60 s` is primary; 0, 12 and 300 s are reported.
  Negative is bad for the LP.
- **Labels:** a swap's entry contract is *public* if 10 or more distinct senders use it.
  **bot** = private entry; **retail** = public entry and at most 10 swaps by the sender;
  **other** = public entry and more than 10.
- **Part 1 test (H1):** bot volume-weighted markout below retail's, with the 95% interval of the
  difference wholly below 0. Stationary bootstrap over hours, 24 h blocks, B = 2,000.
- **Part 2 LP:** a small LP, always in range, takes its share of every swap. After a swap labelled
  bot (online, no look-ahead) it **pulls** (share 0) or **widens** (share × 0.5) for
  T ∈ {12, 60, 300} s, starting from the next block.
- **Part 2 verdict:** edge only if all three hold: Hansen's SPA against the passive LP p < 0.05;
  the best rule beats 95% of 200 random-trigger placebos; and a planted look-ahead control is
  detected first, to show the test has power.

## Results

**Part 1: who is toxic**

| group | swaps | volume share | vw markout 60 s (bps) |
|---|---:|---:|---:|
| bot (private entry) | 35,367 | 22.7% | **−1.71** |
| retail (public entry, ≤ 10 swaps) | 65,745 | 12.9% | **+5.82** |
| other (public entry, > 10 swaps) | 55,395 | 64.4% | **−9.51** |

- **H1 fails.** Bot minus retail is −7.53 bps, 95% interval [−14.92, +1.80].
- **Toxic flow clusters in time.** Swaps within 12 s after a bot swap mark out at −9.42 bps,
  against −4.57 for the rest.
- **Post-hoc, not a test:** most toxic flow is not labelled bot. Three shared contracts that the
  sender-count rule calls public carry 46.9% of the month's volume at −11.98 bps.

**Part 2: an LP that steps aside**

| check | result |
|---|---|
| Passive LP over June | fees +$15,048, markout −$19,184, net −$4,136 (−1.37 bps) |
| Best rule | pull for 60 s after a bot swap: +$8.68 per hour vs passive |
| Planted look-ahead control | SPA p = 0.001, so the test has power |
| Real rule, SPA vs passive | p = 0.002 |
| Random-trigger placebos | real rule beats **86.5%** (95% needed) |
| Retail-trigger control | also rejects (p < 0.001) |
| **Verdict** | **no edge** |

- **Why SPA rejects but the verdict is no edge.** The passive LP lost money this month, so any
  rule that is out of the pool part of the time beats it. Random and retail triggers do too. The
  SPA's rejection rate over the placebos was 100%, not 5%.
- **Gas.** Pulling for 60 s takes 14,140 pull-and-re-add pairs costing $133,610 against a
  $6,251 gross gain at the study's LP size. Post-hoc, at base fee only, pulling for 300 s would
  cover its gas (0.61×), but its gain is one the random placebos match or beat.

Post-hoc checks added after the verdict (a time-shifted placebo, and gas at base fee only) do not
change it. Full numbers, tables and limits: [`results.md`](results.md) and the `results-*.json`
files.

## Limits

- One pool, one month, one fee tier.
- Swappers do not react to a pulled quote; no intra-block ordering; no dynamic (v4) fees.
- "Bot" means a private entry contract, not a verified identity. The post-hoc finding points to a
  better label (per-contract markout history, or clustering senders by operator), which would need
  its own frozen plan and a fresh month.
- Backward-looking only. Nothing here trades or is deployed.

## Run it

```bash
pip install -r requirements.txt          # Python 3.9+, the versions the results were made with
python fetch.py                          # Binance zips, pool logs, tx senders into data/
python study.py   --out results-part1.json
python lp.py      --out results-part2.json
python explore.py --out results-explore.json
python fetch_basefee.py                  # post-hoc check 2 only
python posthoc.py --out results-posthoc.json
python -m pytest -q test_toxic.py        # synthetic checks, no data needed
```

`fetch.py` uses a free public archive RPC by default; pass `--rpc` for another Ethereum archive
node if it refuses or rate-limits. No API key is needed. The download is about 265 `eth_getLogs`
calls and over 1,500 batches of 100 transaction lookups. Seeds
are fixed in the scripts, and the raw data in `data/` is not committed.

## Files

| file | what it is |
|---|---|
| [`plan.md`](plan.md) | the frozen plan, written before any data was downloaded |
| [`results.md`](results.md) | full results, controls, post-hoc checks and limits |
| `fetch.py`, `fetch_basefee.py` | data download |
| `common.py` | loading, labels and the markout formula |
| `study.py`, `lp.py` | Part 1 and Part 2 |
| `explore.py`, `posthoc.py` | post-hoc analysis, after the verdict |
| `stats.py` | stationary bootstrap and SPA |
| `test_toxic.py` | synthetic tests of the accounting, labels and trigger windows |

## History

The study was first run inside a larger private research repository. Its first five commits
were moved here with their original messages and dates; only the folder changed (the files lived
in a subfolder there, so their run instructions name other paths):

1. 2026-12-11 23:20 +07:00: the plan is frozen (`plan.md` alone).
2. 2026-12-12 00:59 +07:00: the code, then the results, in two commits.
3. 2026-12-14: a wording fix in `results.md`, then the post-hoc checks.

The last two commits made it run on its own here and fixed the review points.

`plan.md` is kept unchanged. Its mentions of that repository's `Holdout` rule, `CONTEXT.md`,
`btcperp.statistic` and BTC work do not apply here; `btcperp.statistic` is `stats.py`.

## How it was built

Built as a DeFi market-making study on liquidity provider adverse selection. The code was written
with AI coding agents.
