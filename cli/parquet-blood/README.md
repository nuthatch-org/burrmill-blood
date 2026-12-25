# parquet-blood

A command line tool for flat Parquet files, written in Blood 0.0.22.

```sh
cd cli/parquet-blood
blood build bkernel.main --release -o build/parquet-blood
build/parquet-blood inspect FILE...
build/parquet-blood head FILE... -n 5
build/parquet-blood cat FILE... --columns a,b
build/parquet-blood filter FILE... --where 'a >= 3' --where 's is not null' --stats
build/parquet-blood agg FILE... --count --sum a --min s --max a --group-by k
build/parquet-blood csv2parquet IN.csv OUT.parquet --types a:int64,s:string --row-group-size 100000
```

Output is one JSON object per row; `inspect` prints one JSON document per file. NaN and infinities print as `NaN`, `Infinity`, `-Infinity`; `--float-bits` prints the IEEE bits instead. Decimals, sums of integers and dates are strings. Timestamps are the stored integer, in the unit `inspect` shows. Errors go to stderr with exit 2.

## Parity

**DuckDB 2.0.1 and PyArrow 27.0.0, seed 20261225, measured on macOS (Darwin 25.5.0) arm64.** Receipt: [`bench/receipts/parquet-blood-cli-parity.json`](../../bench/receipts/parquet-blood-cli-parity.json). One case is one command whose whole output equals the oracle's, floats compared by bits.

| Set | Passed |
|---|---|
| Rows, types and NULLs against PyArrow | 149/149 |
| Rows, types and NULLs against DuckDB | 149/149 |
| `inspect` against PyArrow metadata | 128/128 |
| Filters against DuckDB | 396/396 |
| Aggregates and group by against DuckDB | 172/172 |
| Every operator over sorted boundary data, with pruning | 480/480 |
| `csv2parquet` read back by PyArrow, DuckDB and this tool | 300/300 each |
| Filters over `csv2parquet` output (our statistics) | 526/526 |
| Property/fuzz | 10000/10000 |
| Unsupported features refused cleanly | 9/9 |
| Structural damage refused cleanly | 601/601 |
| Flipped bit in a page with a CRC refused | 288/288 |
| Random byte damage: no trap, no hang (2501 refused) | 6000/6000 |
| Damaged CSV refused | 7/7 |

```sh
uv venv venv && uv pip install --python venv/bin/python duckdb==2.0.1 pyarrow==27.0.0
venv/bin/python tests/parity.py --receipt ../../bench/receipts/parquet-blood-cli-parity.json
```

### The DuckDB oracle is DuckDB over materialised rows

Writers leave NaN out of Parquet min and max, and DuckDB 2.0.1 prunes with them, so its direct Parquet scan can disagree with its own answer over the same rows in a table. For example, over a file holding `[1.0, NaN]`, `x = 'nan'::double` counts 0 from the file and 1 from a table. The harness compares against the table answer. The direct scan differed in 7 of 11497 oracle queries, every one over data containing NaN or -0.0. parquet-blood follows the table answer: it never prunes a float column in a way that could drop a NaN.

## Supported

- Types: boolean, signed and unsigned integers, float, double, string, binary, date, timestamp, decimal up to precision 18.
- Data pages v1 and v2; PLAIN, dictionary, and RLE booleans; uncompressed, Snappy, Zstd.
- Several files with the same column names and types, each with its own physical layout.
- Refused with an error: nested and repeated columns, DELTA and BYTE_STREAM_SPLIT encodings, gzip, lz4, brotli, encryption. INT96, wider decimals and other logical types can be inspected but not read.
- Page CRCs are checked when present. `csv2parquet` always writes them.
- `csv2parquet` writes OPTIONAL columns, PLAIN, uncompressed. Without `--types` each column is the first of int64, double, boolean, date that reads every value, else string. An unquoted empty field is NULL and `""` is the empty string.
- `--where` is `COL OP VALUE`, repeated for AND, split on single spaces, so a column name containing a space cannot be named. An `f32` literal is converted to `f32` first.

## Capability rule

Only `src/main.blood` declares `needs`. Decoder, encoder and evaluator work on byte slices and column buffers: `grep -n needs src/*.blood` matches `main.blood`, one comment in `thrift.blood` ("as far as Parquet metadata needs it"), and nothing else.

`src/thrift.blood` and `src/codec.blood` are byte-for-byte copies of the M1 reader's, because a Blood package may not load a symlink (`src/codec.blood: is a symbolic link, and a load reads only a package's own regular files`). The test fails if they drift. `meta.blood` and `decode.blood` extend the M1 footer and page reader to more types.

## Blood 0.0.22 limitation met

There is no 128-bit integer. `fn f(x: i128) {}` is refused at load with `unbound_name: i128`, before any LLVM IR exists. `src/wide.blood` carries the sum instead. No compiler or codegen bug was found.

## What isn't proven

- Nothing was benchmarked. No speed claim is made for this tool.
- One arm64 macOS machine. Linux and x86-64 were not run for this tool.
- Only files from PyArrow 27, DuckDB 2.0.1 and `csv2parquet` were read. Spark and parquet-mr files are untested.
- Without a CRC a flipped bit in page data can decode to a wrong answer.
- Statistics are trusted for pruning: a file with false min or max values can lose rows.
- Damage testing is random and finite, not a proof that no input can trap.
- Memory is not bounded by file size: each file is read whole, and one row group of up to 67 million rows is decoded at a time. Exhaustion was not tested.
- Sums are not checked against DuckDB at overflow of 128 bits, which needs more than 2^63 rows.
