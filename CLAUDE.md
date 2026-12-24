# burrmill-blood repo rules

- Pin Blood v0.0.22, or the latest working release if v0.0.22 fails to build. Record the exact version in every benchmark receipt.
- Zero AI attribution in commits, issues, PRs, docs, and code comments. Commit author: Petko Pavlovski.
- Zero em dashes anywhere. Use commas, colons, parentheses, or `->` instead.
- Differential testing is required: results must match Rust burrmill and a pinned DuckDB version exactly (100%).
- Verification rigor: every report states what was measured, on which machine, and includes an honest "What isn't proven" section. Separate speedups that come from Blood itself from speedups that come from a redesign of the algorithm or data layout.
- Report real Blood compiler or stdlib bugs upstream to `anomalyco/blood` with a minimal reproducer.
- Keep Rust `nuthatch-org/burrmill` untouched. This repo is the parallel rewrite.
- Read-only inputs: kernels and readers never write to source data files.
- Commit benchmark receipts under `bench/receipts/` as JSON.

- North star: prove burrmill-blood beats DuckDB with fair apples-to-apples reproducible benchmarks (same dataset, same queries, cold and warm clearly labeled, zero cherry-picking) plus adversarial DuckDB differential parity.
- No happy-path-only speed benchmarks. Differential parity against DuckDB must cover non-happy-path cases: NULLs, empty and single-row batches, high-cardinality and skewed group keys, boundary int64/float64/NaN/overflow, string edge cases, and malformed or corrupted inputs (clean errors, zero panics).
- Print the property/fuzz pass counts and DuckDB differential pass counts in the benchmark output, the README, and the roughly 25-second launch terminal clip. The clip is a fast-paced side-by-side DuckDB vs burrmill-blood comparison showing speed and the parity pass count together.
- Blood compiler or stdlib blockers: document them cleanly. `anomalyco/blood` locks external PRs to collaborators, so patching and using the fork `cargopete/blood` is approved; record the fork commit used.
