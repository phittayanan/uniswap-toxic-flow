# Toxic flow on a DEX, and an LP that steps aside after it — the frozen plan

**Status: frozen before any swap or price data was downloaded.** This file is committed alone,
first; every later commit on this branch is code or results. A choice below that changes after
the scored month is read is reported as a change, with the reason, beside the result.

**What this is.** A self-contained portfolio study (a DeFi market-making application). It is
**not evidence** for this repository's BTC pair: nothing here enters `CONTEXT.md`, `docs/adr/`,
`N` or `runs/trials.jsonl`, and it reads nothing under `data/`, `runs/` or `seals/`. It is
**backward-looking only**: nothing trades, nothing is deployed.

**No `Holdout` is spent.** The scored month is **June 2025**, wholly before 2025-08-01, on a
different instrument (ETH) from the one the `Holdout` protects. Nothing dated 2025-08-01 or later
is downloaded.

## The data

| | |
|---|---|
| Pool | Uniswap v3 USDC/WETH 0.05% — `0x88e6A0c2dDD26FEEb64F039a2c41296FcB3f5640` (token0 USDC, 6 dp; token1 WETH, 18 dp) |
| Swaps | every `Swap` log of the pool, from a public archive RPC, with block timestamp, tx hash, log index |
| Transactions | `from` (the EOA that signed), `to` (the entry contract), `gasPrice`, for every swap's tx |
| Warm-up | 2025-05-25 00:00 → 2025-06-01 00:00 UTC, blocks `[22556133, 22606143)` — seeds the online labels and is the only span code is debugged on; **no result is reported from it** |
| Scored month | 2025-06-01 00:00 → 2025-07-01 00:00 UTC, blocks `[22606143, 22820674)` |
| Reference price | Binance spot `ETHUSDT` and `USDCUSDT` 1-second klines (data.binance.vision), 2025-05-25 → 2025-07-01; ETH in USDC = `ETHUSDT ÷ USDCUSDT` |

`m(t)` is the close of the 1 s bar covering `[t − 1 s, t)` — the last price known at block time
`t` — forward-filled over missing bars.

## The accounting (one formula for both parts)

For one swap, from the pool's side: the LPs receive `amount_in` and pay `amount_out`. Valued at
the reference price `h` seconds later,

    LP PnL_h = amount0_USDC + amount1_ETH × m(t + h)        (signed, pool's perspective, in USDC)

which already holds the 5 bps fee (Uniswap's `amount_in` includes it). Split it as

    fee        = 0.0005 × amount_in (in USDC at m(t))
    markout_h  = LP PnL_h − fee                              (adverse selection, ex fee)

and in bps of the swap's USDC notional `|amount0|`. **Score = fees − adverse markout = LP PnL_h.**
Horizons `h ∈ {0, 12, 60, 300}` s; **`h = 60 s` is primary** (the repo's own markout horizon,
`docs/research/arena/markout.py`). The others are reported, decide nothing.

## Part 1 — who is toxic

**Labels.** A v3 pool can only be called by a contract (the swap callback), so "contract vs EOA"
is read through the transaction: the EOA `tx.from` and the contract it called, `tx.to`.

- **public entry** — a `tx.to` used by **≥ 10 distinct `tx.from`** in the window (routers,
  aggregators, settlement contracts); otherwise **private entry** (a contract one operator owns).
- **frequency** — the number of this pool's swap transactions sent by the `tx.from` in the window.

| group | rule |
|---|---|
| **bot** | private entry |
| **retail** | public entry and frequency ≤ 10 |
| **other** | public entry and frequency > 10 (heavy router users, solvers, fillers) |

Part 1 labels over the scored month as a whole (a description, look-ahead allowed). A **sandwich
leg** is a bot swap whose `tx.to` has another swap of the opposite direction in the same block;
bot figures are reported with and without them. Sensitivity: thresholds 5 and 20 in place of 10,
reported, deciding nothing.

**H1 (declared test).** Volume-weighted `markout_60` of **bot** flow is below **retail**'s: the
95% interval of `bot − retail` from a stationary bootstrap over **hours** (the repo's
`btcperp.statistic._counts`, mean block 24 h, B = 2,000) lies wholly below 0.

Reported beside it: each group's share of swaps and volume, fees paid, mean / median /
volume-weighted markout at every `h`, and the markout of swaps that follow a bot swap within
`T ∈ {12, 60, 300}` s against all swaps.

## Part 2 — an LP that steps aside after a bot swap

**The LP.** A small liquidity `ℓ`, always in range, with share `ℓ / L` of each swap, `L` the
pool's active liquidity from the `Swap` log. Small means it moves no price, so pulling it changes
no other swap. Its PnL per swap is `share × LP PnL_60`. Everything scales in `ℓ`, so results are
per unit of `ℓ` and in bps of the passive LP's notional.

**Online labels.** In Part 2 an address's label at a swap uses **only swaps in earlier blocks**,
counted from the warm-up's start. No look-ahead.

**The rules (6 columns).** A swap labelled bot (online) in block `B` is a **trigger**. The LP can
act no earlier than block `B + 1`: swaps later in block `B` are untouched. For swaps in blocks
after `B` with timestamp `≤ t_B + T`:

- **pull** — share 0;
- **widen** — share × 0.5 (spreading the same capital over a range twice as wide).

`T ∈ {12, 60, 300}` s. A new trigger inside a window extends it. **Generous on purpose:** the pull
and re-add always land first in the next block, and gas is out of the test (below).

**Benchmark.** The **passive** LP: always in, share `ℓ / L` everywhere.

**The test.** Rows are the 720 hours of June. `d_k = PnL_k − PnL_passive` per hour.
**Hansen's SPA on the mean of `d_k`** — stationary bootstrap through the repo's `_counts`, mean
block 24 h, B = 2,000, studentised by each column's bootstrap SD, Hansen's trimming at
`−√(2 log log T)`. Also reported, deciding nothing: the repo's own SPA on the **Sharpe**
difference (`btcperp.statistic._Spa`) on the same columns.

**Controls, all on the same 6-column grid:**

1. **Random-trigger placebo** — the bot triggers' count per hour kept, the triggers moved to
   swaps drawn at random within the same hour. 200 draws. The real best column's mean `d` is
   ranked among the 200 placebos' best; and the SPA's rejection rate over the placebos is the
   test's measured size (should be ≈ 5% or less).
2. **Retail-trigger control** — the same rules, triggered by retail swaps.
3. **Positive control (planted edge)** — each random trigger is moved, with probability 0.5, to
   the swap just before one of the hour's worst-decile `markout_60` swaps (a look-ahead the real
   rule cannot have). Run **first**; if the SPA does not reject on it, Part 2 is reported as
   *underpowered*, not as *no edge*.

**Verdict (declared).** **Edge** only if all three hold: SPA p < 0.05; the real best column beats
at least 95% of the random-trigger placebos; the planted control rejected. Otherwise **no edge**,
reported as such. **Gas** is then a separate hurdle: each pull/re-add pair is costed at the
median swap `gasPrice` of its block × 400,000 gas, and the LP size at which the gross gain covers
it is reported.

## Out of scope, named

Dynamic fees (a v4 hook), the swappers' response to a pulled quote, the price impact of a large
LP, intra-block ordering, and other pools or months. Each would change the answer and is listed
as a limit, not modelled.
