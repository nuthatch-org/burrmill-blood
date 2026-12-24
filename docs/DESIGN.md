# Design

## Shared principles

- Column-oriented storage: each column is a contiguous typed array plus an optional validity bitmap for nulls.
- Selection vectors instead of copying rows when filtering.
- Differential oracle: every output is compared against Rust burrmill and a pinned DuckDB version.
- Deterministic inputs: fixed datasets with recorded checksums.

## M1: Columnar scan/filter/aggregation kernel

- Input: columnar batches loaded from pre-decoded data files (for example Arrow IPC or raw column dumps) produced by Rust burrmill or DuckDB, so M1 does not depend on a Blood file reader.
- Scan: iterate columns in fixed-size batches (1024 to 4096 rows).
- Filter: evaluate predicates into a selection vector or bitmap.
- Aggregate: accumulate count, sum, min, max over selected rows; group-by via a hash table keyed on group columns if Blood supports it well enough, otherwise sorted grouping.
- Output: a canonical text or CSV form that is easy to diff exactly, with floats compared by exact bit pattern or a documented formatting rule.
- Drivers: a Rust burrmill runner, the Blood kernel binary, and a DuckDB CLI runner, all reading the same inputs and writing the same output format.
- Benchmark harness: runs all three engines on the same host, records receipts.

## M2: CSV and Parquet reader

- CSV: delimiter, header, quoting, null handling, type inference checked against DuckDB's inferred types.
- Parquet: footer and metadata parsing, row groups, pages, plain and dictionary encodings first; other encodings added only with differential coverage.
- Readers emit the M1 columnar batch format so the kernel is reused unchanged.
- Tests: round-trip and differential checks for values, nulls, types, and row counts.

## M3: SQL parser and planner

- Tokenizer and recursive-descent parser for a SELECT-only subset: projection, WHERE, GROUP BY, aggregate functions, ORDER BY, LIMIT.
- Logical plan nodes: Scan, Filter, Project, Aggregate, Sort, Limit.
- Execution maps plan nodes onto the M1 kernel and M2 readers.
- DuckDB as oracle: a corpus of queries is run on both engines over the same data; results and error behavior are compared. Differences are filed as bugs or documented as unsupported syntax.

## Benchmark receipts standard

Each receipt is a JSON file under `bench/receipts/` containing:

- Commit SHA of this repo, Rust burrmill commit, Blood version, DuckDB version.
- Host: machine, CPU, core count, OS, and host load (1-minute load average before and after the run).
- Build mode: release build for every engine.
- Timing: median of n=10 runs, reported separately for cold (first run) and warm (repeated runs).
- Memory: heap allocations and peak RSS per engine.
- Result checksum per engine, proving output parity.
- A "What isn't proven" note and a split of any speedup into Blood vs redesign.
