# Parquet input for the Blood kernel

A record of its own change. File reading, threading, CRC checks and the current numbers are in `INTEGRATION_NOTES.md`.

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

## Benchmark: every engine reads the same Parquet files

**Blood does not beat DuckDB here.** On one thread at SF10 it loses Q6 (warm and cold) and cold
Q1, and warm Q1 is a tie (ranges overlap). Against 8-thread DuckDB it loses everywhere.

Measured 2026-12-24 on x86_64, 13th Gen Intel Core i9-13980HX, 32 CPUs visible, CPU quota of 8
CPUs (`cpu.max` 800000 100000), shared host. Blood 0.0.22 (`#22a8a91f`), DuckDB v2.0.1, burrmill
`691f41b`. Whole fresh process per run, decode included, n=10, median (min-max) in ms. Every
answer of every run matched DuckDB. Receipts: `bench/receipts/parquet-sf{1,10}.{json,txt}`.

SF10, one-minute load 9.9 before and 11.9 after:

| Engine | Threads | Q6 cold | Q6 warm | Q1 cold | Q1 warm |
|---|---|---|---|---|---|
| Blood, Parquet | 1 | 2627 (2286-3040) | 1772 (1655-2175) | 3918 (3174-4265) | 2367 (2223-3612) |
| DuckDB, Parquet | 1 | 947 (769-1094) | 1072 (891-1195) | 3072 (2573-6536) | 2476 (2150-3527) |
| DuckDB, Parquet | 8 | 695 (664-710) | 233 (208-363) | 729 (702-1348) | 540 (472-859) |
| burrmill, Parquet | 1 | 2393 (2187-3109) | 1730 (1596-2389) | 5762 (5528-11143) | 4436 (3948-6150) |
| burrmill, Parquet | 8 | 555 (545-708) | 297 (266-471) | 906 (857-1917) | 738 (605-1216) |
| *Reference only:* Blood over the M1 raw file | 1 | 1770 (1595-3496) | 1243 (1137-1555) | 4779 (3684-10778) | 2942 (2414-4013) |

SF1, load 11.9 before and 12.9 after:

| Engine | Threads | Q6 cold | Q6 warm | Q1 cold | Q1 warm |
|---|---|---|---|---|---|
| Blood, Parquet | 1 | 297 (256-347) | 169 (143-205) | 368 (328-412) | 266 (217-339) |
| DuckDB, Parquet | 1 | 181 (148-240) | 160 (131-201) | 340 (271-455) | 317 (250-372) |
| DuckDB, Parquet | 8 | 162 (149-171) | 85 (73-97) | 145 (134-150) | 103 (90-123) |
| burrmill, Parquet | 1 | 300 (257-349) | 199 (151-227) | 586 (520-660) | 491 (421-556) |
| burrmill, Parquet | 8 | 108 (103-147) | 58 (46-64) | 147 (126-162) | 106 (94-113) |
| *Reference only:* Blood over the M1 raw file | 1 | 194 (156-236) | 112 (99-140) | 300 (261-338) | 201 (163-239) |

The M1 run (`spikes/blood-kernel/receipts/bench-sf10.txt`, a different load) recorded these SF10
warm medians. They are for reference and not comparable run to run: DuckDB Parquet 1 thread 1161
(Q6) and 2263 (Q1), 8 threads 262 and 477, Blood over the pre-converted raw file 1651 and 2786.

SF10 memory and allocations, Blood over Parquet: peak RSS 1630 MiB (Q6) and 2183 MiB (Q1)
against DuckDB's 224 and 628 MiB on one thread. Heap allocations 8888 and 14324 per process, of
which 2 and 22 are in the kernels. Warm load+decode 1473 and 1610 ms, kernel 322 and 756 ms.
DuckDB and burrmill allocations were not measured.

### All runs

A first full n=10 run was made before two dictionary gather paths (dates and one byte strings)
were added, at a higher load (24 falling to 13). It is kept in
`bench/receipts/parquet-run1-sf{1,10}.{json,txt}`. SF10 warm medians then: Blood 2792 (Q6) and
2947 (Q1), DuckDB one thread 1826 and 2785. The load differs, so the two runs do not measure what
the change gained.

### Where a difference comes from

No speedup over DuckDB is claimed, so there is none to split between Blood and a redesign. The
reader changes the input, not the kernels: at SF10, Q6 over Parquet takes 1.43x as long as over
the raw file (1772 against 1243 ms warm). Q1 over Parquet was faster than over the raw file
(2367 against 2942 ms), which fits the raw path reading and checksumming a 4 GB resident table,
but that cause was not measured on its own (inferred).

Likely reasons for the Q6 loss, none profiled at SF10: DuckDB filters while it scans and need not
build every value of every column, while Blood decodes each needed column in full and then runs
the kernel; and Blood's cold reads fault the mapped file in page by page with no readahead hint.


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
- One x86_64 machine only, shared and loaded. arm64 is not measured. No SIMD intrinsics
  are used.
- Cold runs drop the input pages with `posix_fadvise`; the machine was not rebooted.
