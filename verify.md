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
