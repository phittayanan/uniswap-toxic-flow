"""The two bootstrap pieces the study uses, copied from the private research library it was first
run in (`btcperp.statistic`), so this repository runs on its own and reproduces the same seeded
draws. The code is unchanged; comments that only made sense in that library were shortened.

- `_counts`: stationary bootstrap (Politis-Romano 1994), yielded as per-row counts.
- `_Spa`: Hansen's SPA on the difference of annualised Sharpes against one benchmark leg.
  `lp.py` reports it beside its own SPA on the mean, deciding nothing.
"""

import numpy as np

DEGENERATE = 1e-6

# ------------------------------------------------------------------ the bootstrap ---------------
#: Resamples per chunk. Memory, not statistics.
_CHUNK = 250


def _counts(rows, block, draws, rng, chunk=_CHUNK):
    """Stationary bootstrap (Politis-Romano 1994), yielded as **counts** rather than indices.

    A resample's mean and variance depend only on how many times each row was drawn, so the whole
    bootstrap collapses to one matrix multiply per chunk.
    """
    p, ar = 1.0 / block, np.arange(rows)
    for lo in range(0, draws, chunk):
        b = min(chunk, draws - lo)
        # One resample at a time, in the generator's own order: all of a chunk's block starts are
        # drawn before its block offsets.
        u = np.empty((b, rows), dtype=bool)
        for i in range(b):
            u[i] = rng.random(rows) < p
        u[:, 0] = True
        c = np.empty((b, rows), dtype=np.float64)
        for i in range(b):
            bid = np.cumsum(u[i]) - 1
            off = ar - np.maximum.accumulate(np.where(u[i], ar, 0))
            idx = (rng.integers(0, rows, size=rows)[bid] + off) % rows
            c[i] = np.bincount(idx, minlength=rows)
        del u
        yield c
        # Not held while the next chunk is drawn: the caller's reference is the only one left.
        del c


def _sharpes(counts, centred, squared, mu, ann):
    """Annualised Sharpe of every column under every resample. `centred` arrives already centred
    and `mu` carries the means back, so a resampled variance is never computed as the difference
    of two nearly equal large numbers."""
    rows = counts.shape[1]
    with np.errstate(all="ignore"):     # macOS Accelerate leaves FPU flags dirty on large matmuls
        mc = (counts @ centred) / rows
        #: A floor, not a tolerance: a resampled variance is a sum of squares and cannot be
        #: negative, so anything at or below this is floating-point noise around an exactly
        #: constant resample. The `isfinite` check below is what actually guards the result.
        v = np.maximum((counts @ squared) / rows - mc * mc, 1e-24)
    out = (mc + mu) / np.sqrt(v) * np.sqrt(ann)
    if not np.isfinite(out).all():
        raise FloatingPointError("non-finite Sharpe reached the maximum — guard (a) let a column "
                                 "through that has no Sharpe")
    return out


def _annualised(x, ann):
    with np.errstate(all="ignore"):
        return x.mean(axis=0) / x.std(axis=0, ddof=1) * np.sqrt(ann)


def _excess(columns, leg, ann):
    """Each column's annualised Sharpe **minus the benchmark leg's** — the observed statistic, and
    the same expression guard (a) and the bootstrap both start from."""
    m = np.ascontiguousarray(columns, dtype=np.float64)
    b = np.ascontiguousarray(leg, dtype=np.float64).reshape(-1, 1)
    with np.errstate(all="ignore"):
        return m, b, _annualised(m, ann) - _annualised(b, ann)[0]


def retained(columns, leg, ann):
    """Guard (a) as a mask: which columns **have a Sharpe at all**, measured against the
    benchmark's own dispersion. A column whose standard deviation is
    below `DEGENERATE` x the benchmark\'s has no usable Sharpe and leaves before anything is computed.
    """
    m, b, obs = _excess(columns, leg, ann)
    return np.isfinite(obs) & (m.std(axis=0, ddof=1) > DEGENERATE * b.std(ddof=1))


class GateResult:
    """One SPA answer.

    `p is None` means no p-value exists, and `reason` says which guard produced that:
    "all degenerate" (no column has a Sharpe) or "replica" (every column tracks the benchmark).
    `selected` is the column at `z.max()`; `om` is each live column's bootstrap dispersion.
    """
    __slots__ = ("p", "replica", "reason", "trimmed", "dropped", "replica_columns",
                 "z_max", "trimming_threshold", "selected", "members", "bound_by", "om")

    def __init__(self, p, reason, trimmed, dropped, replica_columns, z_max, trimming_threshold,
                 selected=None, members=None, bound_by=None, om=None):
        self.p, self.reason, self.trimmed = p, reason, trimmed
        self.selected, self.om = selected, om
        self.dropped = list(dropped)
        self.replica_columns = (dict(replica_columns) if isinstance(replica_columns, dict)
                                else list(replica_columns))
        self.members, self.bound_by = members, bound_by
        #: True only when the whole matrix is a replica.
        self.replica = reason == "replica"
        self.z_max, self.trimming_threshold = z_max, trimming_threshold




class _Spa:
    """One SPA problem: the columns' annualised Sharpes against one benchmark leg."""
    __slots__ = ("ann", "names", "rows", "obs", "kept", "dropped", "all_degenerate",
                 "mu", "mu_b", "centred", "bench", "squared", "bench_squared",
                 "draws", "bench_draws", "keep", "once", "bench_kept")

    def __init__(self, columns, leg, ann, names):
        self.ann, self.names = ann, list(names)
        m, b, obs = _excess(columns, leg, ann)
        keep = retained(m, b, ann)                                       # guard (a)
        self.dropped = [n for n, k in zip(self.names, keep) if not k]
        self.kept = [n for n, k in zip(self.names, keep) if k]
        self.rows = m.shape[0]
        self.all_degenerate = not keep.any()
        self.draws, self.bench_draws = [], []
        #: Caches for sharing work across problems; `None` here.
        self.keep, self.once, self.bench_kept = keep, None, None
        if self.all_degenerate:
            self.obs = obs[:0]
            return
        m, self.obs = m[:, keep], obs[keep]
        self.mu, self.mu_b = m.mean(axis=0), b.mean(axis=0)
        self.centred, self.bench = m - self.mu, b - self.mu_b
        self.squared, self.bench_squared = self.centred ** 2, self.bench ** 2

    def feed(self, counts):
        if self.all_degenerate:
            return
        i = len(self.draws)                 # which chunk of the block `counts` is
        srb = (self.bench_kept[i] if self.bench_kept is not None
               else _sharpes(counts, self.bench, self.bench_squared, self.mu_b, self.ann))
        if self.once is None:
            columns = _sharpes(counts, self.centred, self.squared, self.mu, self.ann)
        else:
            if self.once.at != i:
                self.once.at, self.once.out = i, _sharpes(counts, self.centred, self.squared,
                                                          self.mu, self.ann)
            columns = self.once.out
        self.draws.append(columns - srb)
        self.bench_draws.append(srb)

    def result(self):
        """One gate's whole answer.

        **Guard (a) and guard (b) are reported apart.** A matrix in which every column has no
        Sharpe is `"all degenerate"`; a matrix in which every surviving column tracks the
        benchmark is `"replica"`. Both return no p-value, as two separate reasons.
        """
        if self.all_degenerate:
            return GateResult(None, "all degenerate", 0, self.dropped, [], None, None)
        d = np.concatenate(self.draws, axis=0)
        om = d.std(axis=0, ddof=1)
        bench_disp = np.concatenate(self.bench_draws, axis=0)[:, 0].std(ddof=1)
        live = om > DEGENERATE * bench_disp                              # guard (b)
        replicas = [n for n, k in zip(self.kept, live) if not k]
        if not live.any():
            return GateResult(None, "replica", 0, self.dropped, replicas, None, None)
        d, om, obs = d[:, live], om[live], self.obs[live]
        # **The studentiser is a standard deviation, not a standard error of the mean.** Hansen
        # writes the trimming statistic as `sqrt(T)*f/w` with the sqrt(T) explicit, so `w` is the
        # long-run SD of the per-row difference; here the statistic is already an annualised Sharpe
        # difference and `om` is the bootstrap dispersion **of that statistic**, which is the same
        # quantity — `sqrt(T)*f/w == f/(w/sqrt(T))`. Dividing by `om/sqrt(T)` instead would inflate
        # z by another sqrt(T) and make the trimming threshold far too aggressive.
        z = obs / om
        threshold = -np.sqrt(2 * np.log(np.log(self.rows)))
        keep = z >= threshold
        zb = (d - np.where(keep, obs, 0.0)) / om
        p = float((np.maximum(zb.max(axis=1), 0.0) >= max(0.0, z.max())).mean())
        live_names = [n for n, k in zip(self.kept, live) if k]
        return GateResult(p, None, int((~keep).sum()), self.dropped, replicas,
                          float(z.max()), float(threshold), live_names[int(z.argmax())],
                          om={n: float(x) for n, x in zip(live_names, om)})

