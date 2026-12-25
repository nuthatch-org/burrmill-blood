# burrmill-blood

A parallel rewrite of [burrmill](https://github.com/nuthatch-org/burrmill), an analytical SQL engine, in the [Blood](https://github.com/anomalyco/blood) language.

## North star

Beat DuckDB on Parquet with fair, apples-to-apples, reproducible benchmarks: same dataset, same queries, same input files, cold and warm clearly labeled, zero cherry-picking. Every speed claim must be backed by bit-for-bit, row-for-row differential parity against DuckDB, including adversarial non-happy-path cases.

**Status (measured on one Apple M5 Pro, SF10, warm, 8 threads, same Parquet files):** Q6 88 ms against DuckDB 2.0.1's 109, Q1 128 ms against 252. Against DuckDB's native table Blood loses Q6 (88 against 66), and over Parquet it loses Q6 cold. Not measured on x86_64. DuckDB differential 627/627, property/fuzz 10000/10000, from Parquet too; serial and 1, 4, 8 threads byte-identical. Details, every row and what isn't proven: [`docs/INTEGRATION_NOTES.md`](docs/INTEGRATION_NOTES.md). The M1 sections below are history.

## M1 correctness (measured)

M1 is a standalone Blood 0.0.22 kernel for TPC-H Q6 and Q1 style scan, filter and aggregation, ported from [nuthatch-org/burrmill#683](https://github.com/nuthatch-org/burrmill/pull/683) (head `771fc2a`). Code, harness and receipts live under [`spikes/blood-kernel/`](spikes/blood-kernel/).

**DuckDB differential: 627/627 passed; property/fuzz: 10000/10000 passed; damaged input: 1116/1116 refused cleanly**

| Category | Passed |
|---|---|
| TPC-H shaped and predicate boundaries | 51/51 |
| NULLs | 36/36 |
| Empty, single-row and batch boundaries | 99/99 |
| High-cardinality and skewed keys | 18/18 |
| int64/float64 boundaries, NaN, infinities, overflow | 389/389 |
| String edge cases | 34/34 |
| **Total DuckDB differential** | **627/627** |
| Property/fuzz, random inputs (seed 20261225) | 10000/10000 |
| Damaged input (clean error, nonzero exit, no crash; no DuckDB oracle for this file format) | 1116/1116 |

On real data, Q6 (1 row) and Q1 (4 rows) match DuckDB over Parquet exactly on SF1 (6,001,215 rows) and SF10 (59,986,052 rows). Oracle: DuckDB v2.0.1, one thread, no tolerance.

## M1 speed at TPC-H SF10 (measured, warm median ms, n=10)

| Engine | Threads | Q6 | Q1 |
|---|---|---|---|
| Blood 0.0.22 kernel | 1 | 1651 | 2786 |
| Rust twin (same algorithm) | 1 | 1628 | 1798 |
| DuckDB over Parquet | 1 | 1161 | 2263 |
| burrmill (Rust) | 1 | 2068 | 4171 |
| DuckDB over Parquet | 8 | 262 | 477 |
| burrmill (Rust) | 8 | 368 | 629 |

**Fairness caveat:** in M1 the Blood kernel and the Rust twin read a raw columnar file converted ahead of time, while DuckDB and burrmill decode the Parquet files. The conversion is not in the timings. So these rows are not yet apples-to-apples on input. The Blood kernel alone was 9% to 37% slower than the same algorithm in Rust.

Full results, cold rows, SF1, memory, and the "What isn't proven" section: [`spikes/blood-kernel/BENCHMARK.md`](spikes/blood-kernel/BENCHMARK.md). Demo clip: [`spikes/blood-kernel/demo/blood-kernel-demo.mp4`](spikes/blood-kernel/demo/blood-kernel-demo.mp4) (24.6 s; versions and Q6 answers run live, parity and benchmark screens show recorded receipts and say so).

## parquet-blood CLI

[`cli/parquet-blood/`](cli/parquet-blood/) inspects, prints, filters and aggregates flat Parquet files and converts CSV to Parquet, in Blood.

**Against DuckDB 2.0.1 and PyArrow 27.0.0: rows 149/149 each; filters 396/396; aggregates 172/172; pruning 480/480; property/fuzz 10000/10000; structural damage 601/601 refused cleanly; byte damage 6000/6000 without a trap or hang.** Measured on macOS arm64; not benchmarked. Details and limits: [its README](cli/parquet-blood/README.md).

## Reproduce M1

```sh
cd spikes/blood-kernel
scripts/build.sh                     # Blood kernel, Rust twin, converter
python3 harness/differential.py --no-burrmill
python3 harness/bench.py --sf 1 10
```

Set `BURRMILL_SRC` or `BURRMILL_BIN` to include Rust burrmill, and drop `--no-burrmill` to compare it too. `DUCKDB` and `TPCH` override the DuckDB CLI and dataset paths.

## Relationship to Rust burrmill

This repo runs in parallel. Rust `nuthatch-org/burrmill` stays live and maintained, and nothing in this repo changes it.

## Pre-alpha caveat

Blood is pre-alpha (pinned at v0.0.22, or the latest working release if that one fails to build). There is no backward compatibility promise before 1.0, so compiler and stdlib behavior may change between releases. Do not treat anything here as production-ready.

## Roadmap

1. **M1:** Columnar scan/filter/aggregation kernel in Blood, a head-to-head Rust burrmill vs Blood vs DuckDB benchmark, and a roughly 25-second terminal demo clip. Landed under `spikes/blood-kernel/`.
2. **M2:** Standalone CSV and Parquet reader in Blood, differentially tested against Rust burrmill and DuckDB.
3. **M3:** SQL parser and planner in Blood, verified differentially against DuckDB as the oracle.

Each milestone has a tracking issue in this repo.

## Upstream bugs

Real Blood compiler or stdlib bugs found here are reported to [`anomalyco/blood`](https://github.com/anomalyco/blood/issues) with a minimal reproducer, the Blood version, and the platform. Workarounds in this repo are labeled as such.

## Verification

See [verify.md](verify.md) for the checklist every change must pass, and [docs/](docs/) for product, design and security notes.

## License

Licensed under either of

- Apache License, Version 2.0 ([LICENSE-APACHE](LICENSE-APACHE))
- MIT license ([LICENSE-MIT](LICENSE-MIT))

at your option.
