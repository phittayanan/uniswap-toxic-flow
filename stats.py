"""The two bootstrap pieces the study uses, copied unchanged from the private research library it
was first run in (`btcperp.statistic`), so this repository runs on its own and reproduces the
same seeded draws.

- `_counts`: stationary bootstrap (Politis-Romano 1994), yielded as per-row counts.
- `_Spa`: Hansen's SPA on the difference of annualised Sharpes against one benchmark leg.
  `lp.py` reports it beside its own SPA on the mean, deciding nothing.

Comments that cite ADRs or issue numbers refer to that library's own records.
"""

import numpy as np

DEGENERATE = 1e-6

# ------------------------------------------------------------------ the bootstrap ---------------
#: Resamples per chunk. Memory, not statistics: a chunk handed on is `(chunk, rows)` float64, and
#: 250 keeps that inside a few hundred MB on the deciding grid's 42,819 rows.
_CHUNK = 250


def _counts(rows, block, draws, rng, chunk=_CHUNK):
    """Stationary bootstrap (Politis-Romano 1994), yielded as **counts** rather than indices.

    A resample's mean and variance depend only on how many times each row was drawn, so the whole
    bootstrap collapses to one matrix multiply per chunk. That is what makes the deciding grid
    (tens of thousands of rows at B = 2,000) affordable at all.
    """
    p, ar = 1.0 / block, np.arange(rows)
    for lo in range(0, draws, chunk):
        b = min(chunk, draws - lo)
        # One resample at a time, in the generator's own order (#664): a chunk's block starts are
        # all drawn before its first block offset, as they were when each was one `(b, rows)`
        # call, and a call for `(b, rows)` values takes them row after row. The counts are the
        # same counts (`tests/test_streamed_counts.py`); what is alive at once is the chunk
        # handed on, its starts as bool, and one resample's working arrays — not six `(b, rows)`
        # int64 arrays, which on a 1-minute pair's whole `Compared span` is more than the machine.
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


# ------------------------------------------------------------------ counts reused across rows ----
#: The run's store while a caller holds `reused_counts()`, and `None` everywhere else — the default,
#: under which `_spa_curve` draws its own counts exactly as it always has.
_STORE = None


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
    benchmark's own dispersion.

    ADR-0006 says a degenerate column leaves the matrix *before anything is computed*, and that is
    every reader of the matrix, not only the bootstrap: an idle-cash line whose sample standard
    deviation is 1e-19 rather than exactly 0 has a finite, enormous Sharpe and a meaningless
    skew and kurtosis, and it voids DSR as surely as it decides the SPA. `std > 0` is not the
    test — the scale relative to the benchmark is.
    """
    m, b, obs = _excess(columns, leg, ann)
    return np.isfinite(obs) & (m.std(axis=0, ddof=1) > DEGENERATE * b.std(ddof=1))


class GateResult:
    """One gate at one block length.

    `p is None` means **no p-value exists**, and `reason` says which of the two guards produced
    that — ADR-0006 keeps them as *"two conditions, not one"* and a matrix of never-trades columns
    is a guard (a) event, not a replica. `None` is never "not computed", and never `p = 1.0`.

    `replica_columns` is the fact the first draft of this module threw away: guard (b) excludes a
    replica **per column**, because its `0/0` would otherwise reach the max and decide the family.
    Where other columns survive, the gate still returns a p-value computed on them — and the
    excluded column left no trace at all. It is counted here for the same reason guard (a)'s drop
    is counted on the `trial`: a column that leaves the matrix is a fact about the run.

    `selected` is the column the best-of picked — the name at `z.max()`, which is the whole of
    what Hansen's statistic is a statement about. It is on the row because ADR-0009 test 7 asks a
    question no other field can answer: *a family whose selected column is `ruined` comes back
    `ruled out`*. Without it a caller would have to guess which column carried the verdict, and a
    guess is exactly what that rule cannot be built on. `None` where no p-value exists.

    `om` is each live column's bootstrap dispersion, `{column: om}` — what its `z` was divided by.
    `z_max` is the selected column's alone, so a row whose own column was not selected cannot read
    its own `om` off it; `trial.py` writes that one onto the row (#380). **A disclosure**: nothing
    that decides reads it. `None` on a gate (`_bind()`), and where no p-value exists.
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
        #: On a gate: each member's own `GateResult`, and the members whose `p` is the gate's —
        #: more than one on a tie. `None` on a member's result, which is one SPA problem.
        self.members, self.bound_by = members, bound_by
        #: True only when the **whole matrix** is a replica — ADR-0006's guard (b) is a statement
        #: about a matrix. A replica sitting beside real columns is in `replica_columns`.
        self.replica = reason == "replica"
        self.z_max, self.trimming_threshold = z_max, trimming_threshold




class _Spa:
    """One SPA problem: a family's columns for **one** gate against **that gate's** benchmark leg.

    It is constructed only from `Matrix.gate()`, which is why it cannot be given a crossed pair.
    """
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
        #: #754, both `None` unless `_spa_curves` sets them: the column products this problem
        #: shares with the gate's other members, and its leg's draws where they exist already.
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
        benchmark is `"replica"`. Both return no p-value, and ADR-0006 keeps them as two
        conditions, so the row keeps them as two reasons.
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
        # quantity — `sqrt(T)*f/w == f/(w/sqrt(T))`. Dividing by `om/sqrt(T)` instead inflates z by
        # another sqrt(T) — 42.9x on the deciding grid — and made the threshold that much too
        # aggressive in an early draft. `z_max` is on the row so ADR-0006 test 5 can measure it.
        z = obs / om
        threshold = -np.sqrt(2 * np.log(np.log(self.rows)))
        keep = z >= threshold
        zb = (d - np.where(keep, obs, 0.0)) / om
        p = float((np.maximum(zb.max(axis=1), 0.0) >= max(0.0, z.max())).mean())
        live_names = [n for n, k in zip(self.kept, live) if k]
        return GateResult(p, None, int((~keep).sum()), self.dropped, replicas,
                          float(z.max()), float(threshold), live_names[int(z.argmax())],
                          om={n: float(x) for n, x in zip(live_names, om)})

