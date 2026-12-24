# Parquet input for the Blood kernel

The kernel in `spikes/blood-kernel/` can now read the same `.parquet` files DuckDB reads, with no
conversion step. Pass a `.parquet` file or a directory of them where a BKC1 file went:

```sh
spikes/blood-kernel/build/burrmill-blood q6 "$TPCH/sf10/lineitem" --timing
```

## How it works

`blood/src/parquet/`:

| File | What it does |
|---|---|
| `thrift.blood` | Thrift compact protocol, bounds checked, depth limited |
| `meta.blood` | footer (schema, row groups, column chunks, statistics) and page headers |
| `codec.blood` | raw Snappy (written in Blood), RLE / bit-packed hybrid; Zstd comes from `std.compress.zstd` |
| `read.blood` | pages to columns, definition levels, dictionaries, row-group pruning |

The reader decodes only the columns a query needs into the same in-memory column layout the M1
kernels already take, so `q.blood`, `agg.blood` and `sum.blood` are unchanged. Files are memory
mapped, one column at a time, on one thread.

Supported: data pages v1; PLAIN and RLE_DICTIONARY / PLAIN_DICTIONARY; RLE definition levels
(flat REQUIRED and OPTIONAL columns); UNCOMPRESSED, SNAPPY, ZSTD; INT64, INT32 and INT64
decimals, DATE, DOUBLE, UTF8 strings.

Refused with `error:` and exit 2: data page v2 and its DELTA and BYTE_STREAM_SPLIT encodings,
other codecs, repeated columns, fixed length byte array decimals (precision above 18), booleans,
timestamps, plain INT32, unsigned integers, encryption, chunks in external files.

## The dataset

`parquet-rs 60.0.0` wrote TPC-H SF10 `lineitem`: 16 files, 528 row groups, every needed column
REQUIRED, SNAPPY, dictionary encoded (with PLAIN pages after dictionary fallback in
`l_extendedprice`). Row-group pruning for Q6 and Q1 is implemented, but on this data it rules out
**0 of 528 row groups**: every group spans almost the whole `l_shipdate` range. It contributes
nothing to the timings below.

## Correctness

Oracle: DuckDB v2.0.1 reading the same Parquet file, `threads=1`, exact comparison as in M1.
Receipt: `spikes/blood-kernel/receipts/parity-parquet.json`.

| Set | Passed |
|---|---|
| All M1 differential cases, kernel reading DuckDB's Parquet | 627/627 |
| Layouts (7 kinds: codecs, 7 row pages, dictionary off and fallback, 50 row groups, empty row groups), pruning over sorted data, three-file directories | 1147/1147 |
| Property/fuzz, seed 20261225, from Parquet | 10000/10000 |
| Structural damage (truncation, magic, metadata length, random footer, gzip, lz4, missing file): exit 2, message, no output | 525/525 |
| Byte and bit damage: no trap, no hang (exit 0 or 2; 2480 were refused) | 5400/5400 |

The M1 suite over BKC1 input, rerun with this binary and Rust burrmill `691f41b`: DuckDB
differential 627/627, property/fuzz 10000/10000, damaged input 1116/1116. burrmill itself matches
DuckDB on 523/627 fixed cases, the same count M1 recorded. Receipt:
`bench/receipts/parquet-m1-suite-parity.json`.

Reproduce:

```sh
cd spikes/blood-kernel
scripts/build.sh
python3 harness/parquet_differential.py   # parity and damage
python3 harness/parquet_bench.py          # bench/receipts/parquet-sf{1,10}.{json,txt}
```

@@BENCH@@

## Where Blood stands

No Blood compiler, codegen or stdlib blocker was hit, so there is no reproducer to file. Two
things slowed the work: `blood build` strips symbols unless given `--symbols`, and a `catch` arm
cannot use `Enum { .. }` to match any variant of an enum (the diagnostic says to write `_`).

The decode loops (`snappy_into`, `hybrid`) use `@overflow(wrap)`: their inputs are capped and
compared before use, and slice indexing stays bounds checked. The rest of the reader and the
kernels keep overflow checks.

## What isn't proven

- A flipped bit inside page data can decode to a wrong answer: the reader does not verify page
  CRCs (these writers emit none). M1's BKC1 checksum has no equivalent here.
- Damage testing is random and finite. It is not a proof that no input can trap.
- Memory use is not bounded by the file size: a small file may legally declare billions of RLE
  rows. Rows are capped at 2^31 - 1 and the table at 16 GiB, and an allocation past the machine's
  memory has not been tested.
- The whole table is decoded before the kernel runs, so peak memory grows with the data. DuckDB
  streams. Nothing above SF10 was run.
- Only files from DuckDB 2.0.1, parquet-rs 59 and parquet-rs 60 were read. Files from pyarrow,
  Spark or parquet-mr are untested.
- Blood ran on one thread. Comparisons with 8-thread DuckDB are between different thread counts.
- One x86_64 machine only, shared and heavily loaded. arm64 is not measured. No SIMD intrinsics
  are used.
- Cold runs drop the input pages with `posix_fadvise`; the machine was not rebooted.
