# Verification checklist

Run every item before calling a change, milestone, or benchmark done. Attach the outputs as proof.

## Correctness

- [ ] Blood output is 100% exactly equal to Rust burrmill output on every test dataset and query.
- [ ] Blood output is 100% exactly equal to the pinned DuckDB version's output on every test dataset and query.
- [ ] Null handling, types, and row counts match, not only values.
- [ ] The pinned DuckDB version and Rust burrmill commit are recorded.

## Performance

- [ ] Release builds for every engine.
- [ ] Median of n=10 runs, with cold and warm rows reported separately.
- [ ] Heap allocations and peak RSS recorded per engine.
- [ ] Host, CPU, and host load recorded.
- [ ] Receipts committed under `bench/receipts/` as JSON with output checksums.

## Honesty

- [ ] An honest "What isn't proven" section is included.
- [ ] Any speedup is split into what comes from Blood vs what comes from a redesign.
- [ ] Claims are labeled measured, inferred, or guessed.

## Hygiene

- [ ] Zero AI attribution: a case-insensitive search of all files, commit messages, and issue text for assistant vendor or tool names and co-author trailers returns 0 matches.
- [ ] Zero em dashes: `grep -rn $'\u2014' .` returns 0 matches.
- [ ] Rust `nuthatch-org/burrmill` is unchanged.
- [ ] Blood version is pinned and recorded.

## North star: fair speed plus adversarial parity

The goal is to prove burrmill-blood beats DuckDB with fair, apples-to-apples, reproducible benchmarks, plus adversarial DuckDB differential parity. Every benchmark must show both.

### Adversarial DuckDB differential parity (mandatory)

- [ ] No happy-path-only speed benchmarks ship.
- [ ] burrmill-blood output matches DuckDB bit-for-bit and row-for-row on non-happy-path cases:
  - [ ] NULLs (filter columns, aggregated columns, all-NULL columns, NULL group keys).
  - [ ] Empty and single-row batches, and empty results after filtering.
  - [ ] High-cardinality and skewed group keys.
  - [ ] Boundary int64 and float64 values, -0.0, NaN, +/-Infinity, and overflow (matching DuckDB's error or promotion behavior).
  - [ ] String edge cases (empty, long, non-ASCII / UTF-8, embedded separators, numeric-looking, NULL).
  - [ ] Malformed or corrupted file or batch inputs fail with a clean error and nonzero exit, with zero panics or crashes.
- [ ] A property/fuzz harness checks generated cases across these categories against DuckDB, with the seed recorded.

### Counts shown everywhere

- [ ] The benchmark output prints the DuckDB differential pass count and the property/fuzz pass count before the timing table.
- [ ] The README prints the same pass counts.
- [ ] The roughly 25-second launch terminal clip prints the same pass counts, leading with correctness parity, then speed.

### Fair benchmark rules

- [ ] Same dataset and same queries for every engine.
- [ ] Cold and warm runs clearly labeled.
- [ ] Zero cherry-picking: every query, dataset, and run that was measured is reported, including losses.
- [ ] Thread counts, versions, host, and host load recorded.

### Launch clip

- [ ] A fast-paced roughly 25-second side-by-side DuckDB vs burrmill-blood terminal clip, showing speed and the parity pass count together, is published only after the checks above pass.

## Blood toolchain blockers

- [ ] If a Blood compiler or stdlib blocker is hit, it is documented with a minimal reproducer, the exact error, and the Blood version. `anomalyco/blood` currently locks external PRs to collaborators, so patching and using the fork `cargopete/blood` is approved for such blockers; the fork commit used is recorded.
