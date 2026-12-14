# Toxic flow on a DEX, and an LP that steps aside after it — results

Uniswap v3 USDC/WETH 0.05% (`0x88e6…5640`), June 2025 (156,507 swaps in 152,076 transactions),
priced against Binance 1 s `ETHUSDT / USDCUSDT` (no missing seconds). Every rule below was frozen
in [`plan.md`](plan.md) (commit `1f45b484b`) before any data was downloaded; the warm-up week was
used only to debug the code and no number from it is reported. The month predates 2025-08-01,
so the repo's `Holdout` is untouched, and nothing here is evidence about the BTC perp work.

**Bottom line.**

- **Part 1:** the declared test **fails**. Bot flow's markout is 7.5 bps below retail's, but the
  95% interval is [−14.9, +1.8] bps, which does not lie wholly below 0.
- **Part 2:** the verdict is **no edge**. Stepping aside after a bot swap beats a passive LP, but
  so does stepping aside at random, and the real trigger sits at the 86.5th percentile of 200
  random placebos (95th needed). Gas alone would also eat the gain many times over at the
  declared LP size.
- The most useful finding is post-hoc and **not** a test: most of the toxic flow does not carry
  the frozen "bot" label. It sits in three shared contracts that the `≥ 10 senders` rule marks
  as public.

Files: [`results-part1.json`](results-part1.json), [`results-part2.json`](results-part2.json),
[`results-explore.json`](results-explore.json); code in this folder (`fetch.py`, `common.py`,
`study.py`, `lp.py`, `explore.py`, `test_toxic.py`).

Sign convention: markout is the LP's PnL **before** the fee (adverse selection only), in bps of
the swap's USDC notional. The LP's net PnL is markout + fee (about +5 bps).
**Negative is bad for the LP** (the swapper was informed); `−5 bps` means the price move
cancelled the 5 bps fee and the LP broke even.

## Part 1 — who is toxic

| group (frozen rule) | swaps | volume share | vw markout 0 s | 12 s | **60 s** | 300 s | mean 60 s | median 60 s |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **bot** — private entry | 35,367 | 22.7% | −0.56 | −1.19 | **−1.71** | −2.23 | −1.33 | −2.20 |
| **retail** — public entry, ≤ 10 swaps | 65,745 | 12.9% | +5.39 | +5.05 | **+5.83** | +6.14 | −0.12 | −0.37 |
| **other** — public entry, > 10 swaps | 55,395 | 64.4% | −10.31 | −10.36 | **−9.51** | −9.98 | −4.96 | −4.62 |

(vw = volume-weighted. One bot swap with `amount0 = 0` is left out of the bot mean and median,
because per-swap bps is undefined for it.)

**H1 (declared): bot below retail at 60 s.** The difference is −7.53 bps, with a 95% interval
over hours of [−14.92, +1.80]. This comes from a stationary bootstrap with 24 h blocks and
B = 2,000. **Fail.** The point estimate has the expected sign, but the month cannot place it
below zero.

Reported beside H1, deciding nothing:

- **Sandwich legs.** 372 swaps. Without them, bot vw markout at 60 s is −1.83 bps.
- **Thresholds.** At 5 and at 20 in place of 10, bot vw markout at 60 s is −1.11 and −6.33 bps,
  and retail's is +7.22 and +4.16. The bot figure depends heavily on the threshold, which is the
  first sign that the label is the weak part (see below).
- **After a bot swap.** Swaps within 12 s after a bot swap mark out at −9.42 bps, against −4.57
  for all other swaps. At 60 s the figures are −6.99 vs −3.75; at 300 s, −5.81 vs −4.64. Toxic
  flow clusters in time, and the effect fades with distance. That is the premise of Part 2.

### Post-hoc: where the toxic flow actually is (`explore.py`, written after reading the above)

- **The toxic flow is in three contracts the label calls public.** They carry **46.9% of the
  month's volume at −11.98 bps**; the rest of `other` carries 17.6% at −2.92 bps.
  - Each has 18 to 223 distinct senders, so the `≥ 10 senders` rule calls them public.
  - In one of them, a single EOA does 89% of the volume.
  - The most likely reading is that a single operator rotates many sending EOAs through one
    contract. That is ordinary for searchers and solvers, and a sender count cannot see it.
- **Retail's high volume-weighted figure comes from size, not from per-swap luck.**

  | retail swap size (USDC) | swaps | share of retail volume | vw markout 60 s (bps) |
  |---|---:|---:|---:|
  | < 1k | 42,422 | 2.2% | −0.29 |
  | 1k–10k | 15,757 | 13.1% | −0.13 |
  | 10k–100k | 6,933 | 48.6% | +0.95 |
  | 100k–1M | 630 | 34.5% | +11.11 |
  | ≥ 1M | 3 | 1.6% | +98.33 |

  Small retail swaps are close to fair at the fee. Large ones pay their own price impact, and
  arbitrage then hands that impact to the LP.

## Part 2 — an LP that steps aside after a bot swap

**Setup.**

- **LP size.** `ℓ` is 1% of the month's median active liquidity, always in range.
- **Passive LP.** Earned **$15,048 in fees** and lost **$19,184 to markout**, for a net
  **−$4,136** on $30.1M of notional (−1.37 bps). This is adverse selection, or LVR, in its
  plainest form.
- **Triggers.** 37,705 triggers came from online "bot" labels (no look-ahead). Each acts from
  the next block onward.

| column | swaps skipped | Δ vs passive, $/hour | total PnL ($) |
|---|---:|---:|---:|
| pull 12 s | 18.1% | +6.83 | +783 |
| **pull 60 s** | 54.8% | **+8.68** | **+2,115** |
| pull 300 s | 94.8% | +5.66 | −58 |
| widen 12 s | 18.1% | +3.42 | −1,677 |
| widen 60 s | 54.8% | +4.34 | −1,011 |
| widen 300 s | 94.8% | +2.83 | −2,097 |

| control / test | result |
|---|---|
| Positive control (planted look-ahead), run first | SPA p = 0.001: **rejects**, so the test has power |
| Real rule, Hansen SPA on mean Δ | p = 0.002 (best column: pull 60 s) |
| Real rule, repo `_Spa` on Sharpe Δ (deciding nothing) | p = 0.023 |
| Retail-trigger control | SPA p < 0.001: **also rejects** |
| Random-trigger placebos (200, same count per hour) | best Δ: median 5.71, 95th pct 9.54 $/h; real 8.68 beats **86.5%** |
| SPA rejection rate over the placebos (measured size) | **100%** |
| **Verdict (declared)** | **no edge**: fails the placebo condition |

**Why SPA rejects but the verdict is no edge.**

- In this month the passive LP loses money. Any rule that is out of the pool part of the time
  beats it, whatever the trigger says. Random triggers and retail triggers do so too.
- So the SPA against passive tests "be out more", not "know when to be out". Its measured size
  over the placebos is 100%, not 5%.
- The placebo condition is what isolates the information in the trigger. The bot trigger is
  better than most random draws but not better than 95% of them.
- This is why the plan required all three conditions and not SPA alone.

**Gas, a separate hurdle.**

- Each pull and re-add pair is costed at 400k gas at the block's median `gasPrice`.
- **pull 60 s:** 14,140 actions cost **$133,610** against a gross gain of $6,251 at `ℓ`.
- **pull 300 s, the cheapest:** $11,203 of gas against $4,079.
- Break-even needs `ℓ` about 2.7× (pull 300 s) to 56× (pull 12 s) larger. At that size the
  small-LP assumption no longer holds, and the gain being paid for is the same one random
  triggers earn.

## What this does and does not show

- **Shows:**
  - On this pool and month, flow following a labelled-bot swap is markedly more toxic for
    about a minute.
  - A passive LP at the 0.05% tier lost money net of fees.
  - A trigger built on a sender-count label does not beat random timing by the declared margin,
    and the gas to act on it costs far more than it saves.
- **Does not show:**
  - That no toxicity-aware LP works. The post-hoc finding points to a better label: per-contract
    history of markout, or operator clustering across EOAs. That would be a **new** hypothesis
    and needs its own frozen plan and a fresh month. It was not run here, so as not to tune on
    the month that is being reported.
- **Limits, as named in the plan:**
  - One pool, one month, one fee tier.
  - Swappers do not react to a pulled quote.
  - No intra-block ordering, no dynamic (v4) fees.
  - "Bot" means private entry contract, not a verified identity.

## Reproduce

```bash
cd docs/research/dex-toxic-flow
python fetch.py                        # Binance zips, pool logs, tx senders (free archive RPC)
cd ../../..
PYTHONPATH=src python docs/research/dex-toxic-flow/study.py --out docs/research/dex-toxic-flow/results-part1.json
PYTHONPATH=src python docs/research/dex-toxic-flow/lp.py --out docs/research/dex-toxic-flow/results-part2.json
PYTHONPATH=src python docs/research/dex-toxic-flow/explore.py --out docs/research/dex-toxic-flow/results-explore.json
PYTHONPATH=src python -m pytest -q docs/research/dex-toxic-flow/test_toxic.py
```

Seeds are fixed in the scripts. The raw data (`data/`) is gitignored.
