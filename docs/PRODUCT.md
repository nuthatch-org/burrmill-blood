# Product

## Scope

burrmill-blood explores a Blood implementation of burrmill's analytical query path, starting from pure-compute kernels on already-decoded columnar data and growing toward reading files and planning SQL. The product question is narrow: can Blood produce exactly the same answers as Rust burrmill and DuckDB, and how fast and how memory-efficient is it?

## Milestones

### M1: Columnar scan/filter/aggregation kernel
- Standalone Blood kernel over columnar integer and floating-point columns.
- Filters (comparisons, conjunctions) and aggregations (count, sum, min, max, group-by where feasible).
- Differential test against Rust burrmill and DuckDB on real Parquet/IPC-derived data.
- Head-to-head benchmark: Rust burrmill vs Blood vs DuckDB.
- Roughly 25-second terminal demo clip.

### M2: CSV and Parquet reader
- Standalone readers in Blood for CSV and Parquet (uncompressed and common encodings first).
- Output fed into the M1 kernel.
- Differentially tested against Rust burrmill and DuckDB for schema, types, nulls, and values.

### M3: SQL parser and planner
- SQL parser for a SELECT-only subset and a logical planner in Blood.
- Verified differentially against DuckDB as the oracle: same query, same data, identical results.

## Non-goals while Blood is pre-alpha

- Replacing or deprecating Rust burrmill.
- Production use, published releases, or stability guarantees.
- Writes, DDL, DML, transactions, or updates.
- Distributed execution, networking, or a server mode.
- Full SQL coverage (joins beyond simple cases, window functions, subqueries) before M3 is verified.
- Performance claims without committed receipts.

## North star

Prove burrmill-blood beats DuckDB with fair, apples-to-apples, reproducible benchmarks plus adversarial DuckDB differential parity:

- Same dataset and same queries for every engine, cold and warm clearly labeled, zero cherry-picking.
- Differential parity against DuckDB on non-happy-path cases (NULLs, empty and single-row batches, high-cardinality and skewed group keys, boundary int64/float64/NaN/overflow, string edge cases, malformed or corrupted inputs with clean errors and zero panics), backed by property/fuzz tests.
- The benchmark output, README, and launch clip print the property/fuzz and DuckDB differential pass counts, leading with correctness parity.
- Once verified, ship a fast-paced roughly 25-second side-by-side DuckDB vs burrmill-blood terminal clip showing speed and the parity pass count together.
