# Integration: block kernels, 8-thread morsels and native Parquet

This brings the block-at-a-time kernels of PR #4 onto `main` (native Parquet from #5, morsels from #6) and runs the threaded path directly on `.parquet` files. It supersedes PR #4: `d491dad` is included here as a cherry-pick.

## Verdict

Measured on one Apple M5 Pro, TPC-H SF10, warm, 8 threads: Blood is ahead of DuckDB 2.0.1 reading the same Parquet files on both queries, ahead of DuckDB's native table on Q1 by a small margin, and **behind the native table on Q6**. It is behind DuckDB over Parquet on Q6 cold (1 and 8 threads) and Q6 warm on 1 thread.

## Results

Whole fresh process per run, decode included, n=10, median (min-max) in ms. Every engine reads the same 16 files, except "native", which reads a DuckDB database loaded beforehand (load not timed). "main" is the kernel built from `74f441d`. Every run is listed; receipts: `bench/receipts/integration-sf10.{json,txt}`.

| Q6 | Threads | Cold | Warm | Peak RSS MiB |
|---|---:|---:|---:|---:|
| Blood main, serial | 1 | 1439 (1433-1502) | 707 (702-730) | 1632 |
| Blood, serial | 1 | 981 (971-983) | 632 (626-644) | 1610 |
| Blood, `--threads 1` | 1 | 883 (876-889) | 537 (530-543) | 12 |
| Blood, `--threads 8` | 8 | 160 (156-161) | 88 (87-89) | 89 |
| DuckDB, Parquet | 1 | 520 (512-530) | 511 (499-515) | 57 |
| DuckDB, Parquet | 8 | 120 (117-120) | 109 (108-111) | 177 |
| DuckDB, native | 1 | 459 (440-462) | 196 (195-197) | 501 |
| DuckDB, native | 8 | 105 (105-107) | 66 (64-67) | 504 |

| Q1 | Threads | Cold | Warm | Peak RSS MiB |
|---|---:|---:|---:|---:|
| Blood main, serial | 1 | 2040 (1955-2058) | 1251 (1237-1263) | 2182 |
| Blood, serial | 1 | 1441 (1426-1466) | 964 (958-969) | 2183 |
| Blood, `--threads 1` | 1 | 1190 (1183-1203) | 830 (819-853) | 13 |
| Blood, `--threads 8` | 8 | 212 (209-214) | 128 (126-130) | 107 |
| DuckDB, Parquet | 1 | 1391 (1382-1422) | 1381 (1375-1418) | 499 |
| DuckDB, Parquet | 8 | 266 (263-274) | 252 (250-256) | 695 |
| DuckDB, native | 1 | 868 (864-876) | 585 (580-595) | 508 |
| DuckDB, native | 8 | 171 (169-173) | 134 (131-137) | 513 |

Host: Apple M5 Pro, arm64, 18 CPUs (6 Super, 12 Performance), 48 GiB, macOS 26.5.1. Blood 0.0.22 (`#609f4152`), DuckDB v2.0.1 (`8d78114e90`). Load average 2.2 before, 3.8 after. Cold means `msync(MS_INVALIDATE)` on the inputs first, with 0.0% of pages resident afterwards.

The receipt marks DuckDB's native Q1 as differing in 20/20 runs from the reference, which is DuckDB over Parquet. It is one value: `avg_disc` of group `A,F`, one unit in the last place. Blood matches the Parquet answer. Every Blood run matched.

Heap allocations (calling thread only, so worker allocations are **not measured**): serial 1913 (Q6) and 1957 (Q1); `--threads 8` 155 and 288. DuckDB's were not measured.

## Blood against redesign

Warm ms, Q6 / Q1. No gain here is claimed for the Blood compiler or stdlib.

| Step | Q6 | Q1 | What changed |
|---|---|---|---|
| main serial | 707 | 1251 | |
| serial, this branch | 632 | 964 | source restructure (PR #4 block loops: kernel 106 -> 44, 418 -> 158) and positional reads in place of `mmap` |
| `--threads 1` | 537 | 830 | redesign: decode and aggregate one row group at a time, no whole table in memory |
| `--threads 8` | 88 | 128 | redesign: row groups as morsels on Blood's `PoolTasks` |

The block loops give LLVM code it can optimize. A Rust kernel given the same shape might gain as much.

## Design

- **One definition of the loops.** `q6_range` and `q1_range` in `q.blood` serve the serial path, BKC1 morsels and Parquet row groups. The copies in `parallel.blood` are gone, and so is the duplicate `group_of`. The grouped `agg` loop is still a copy of `agg.blood`.
- **Parquet morsels.** Footers are read once. Each worker claims a row group, reads its column chunks with `std.sys.Fs.read_at`, decodes and aggregates them into its own state. Merging is exact 128-bit addition. `--morsel` does not apply.
- **Errors.** If any row group fails, the whole query is rerun on the serial path, which owns the message. A refused input therefore costs two passes.
- **`agg` over Parquet** decodes on one thread; only the aggregation is parallel.

## Capability rule

`grep -n needs` over `load.blood`, `sum.blood`, `q.blood`, `agg.blood` and `parquet/{thrift,meta,codec,read}.blood` finds two lines, both the English word inside comments. There are **zero `needs` clauses** in the evaluator and decoder. Clauses are confined to `main.blood`, `parallel.blood` (threads, file) and `parquet/open.blood` (file). `parallel.blood` also still holds some pure merge and `agg` helpers.

## Correctness

Final binary. `harness/identity.sh` stood in for the kernel in the suites, running every invocation serially and at 1, 4 and 8 threads and failing unless exit code, stdout and stderr were identical.

| Suite | Result |
|---|---|
| M1 (BKC1): DuckDB differential / fuzz (seed 20261225) / damaged refused | 627/627, 10000/10000, 1116/1116 |
| Parquet: M1 cases / layouts and pruning / fuzz | 627/627, 1147/1147, 10000/10000 |
| Parquet: damaged refused / no trap or hang | 525/525, 5400/5400 |
| Block-path cases (`scripts/block_check.py`) | 412/412 |
| Serial against 1, 4, 8 threads, all invocations above | 0 mismatches in 29866 |
| BKC1 at threads:morsel 1:7, 4:1, 8:7, 8:122880 | 11746/11746 identical at each |
| Repeated runs, 8 threads, 1-row morsels | 100/100 grouped, 100/100 overflow |

Receipts: `bench/receipts/integration-{parity-bkc,parity-parquet,identity}.json`. Rust burrmill was not built in this run (`--no-burrmill`), so this is DuckDB parity only.

## The two reader risks

`harness/risk_check.py`, receipt `bench/receipts/integration-risks.json`.

**Truncation during a run (SIGBUS).** Fixed for Parquet: the reader no longer maps files, so a short read is a clean error. **Still present for BKC1 with `--threads`**, which keeps its mapping for speed.

| While another process truncates and restores the file | Runs | Signals | Wrong answers |
|---|---:|---:|---:|
| Parquet, serial, 1 and 8 threads | 11400 | 0 | 0 |
| BKC1, serial | 3559 | 0 | 0 |
| BKC1, 1 and 8 threads | 9623 | 3 SIGBUS | 0 |

**Page CRCs.** Now verified when a page header carries one. 200 single-bit flips in page data, each run serially and at 1 and 8 threads (600 runs):

| File written by pyarrow | Refused | Right answer | Wrong answer |
|---|---:|---:|---:|
| with page checksums | 600 | 0 | 0 |
| without | 3 | 585 | 12 |

**The CRC is optional in Parquet. The TPC-H files used here carry none, so a flipped data bit in them can still give a wrong answer, and the benchmark does no CRC work.**

## Blood limitations

No new compiler, codegen or stdlib blocker was hit, so there is no new reproducer. Those in `docs/LLVM_OPT_NOTES.md` (no 64-bit integer SIMD type, no `&` on `bool`, peak memory doubling on a read past 2 GiB) stand, with their IR excerpt. No fork was used.

## What isn't proven

- One arm64 machine, shared. Nothing was measured on x86_64 or Linux, where the earlier Parquet lane lost.
- Two queries, SF10 only, one file layout (parquet-rs, 528 row groups). A file with one huge row group would not parallelise, and memory scales with row group size.
- Why Q6 cold trails DuckDB was not profiled. The lack of read-ahead with positional reads is a guess.
- Columns with NULLs take the row-at-a-time loops; their speed was not measured.
- The truncation test is a race: zero signals in finite runs is supported by the absence of any mapping on the Parquet path, not proved by the count. A file rewritten in place with the same length is not detected without CRCs.
- The CRC test covers one column's data pages from one writer.
- DuckDB streams and has a general engine; these are two hand-written kernels.

## Reproduce

```sh
cd spikes/blood-kernel && SKIP_BURRMILL=1 scripts/build.sh
# build 74f441d elsewhere for the "main" rows
export DUCKDB=<duckdb 2.0.1> TPCH=<dir with sf1, sf10> BK_DATA=<scratch>
export BK_REAL=$PWD/build/burrmill-blood
BK_LOG=<log> BLOOD_KERNEL=$PWD/harness/identity.sh python3 harness/differential.py --no-burrmill --out ../../bench/receipts/integration-parity-bkc.json
BK_LOG=<log> BLOOD_KERNEL=$PWD/harness/identity.sh python3 harness/parquet_differential.py --out ../../bench/receipts/integration-parity-parquet.json
python3 scripts/block_check.py && python3 harness/parallel_parity.py
python3 harness/risk_check.py <lineitem.parquet> --out ../../bench/receipts/integration-risks.json   # needs pyarrow
python3 harness/integration_bench.py --base <main binary>
```

TPC-H input: `tpchgen-cli parquet -s 10 --tables=lineitem --parts=16 --output-dir=$TPCH/sf10` (4.0.0; hashes in the receipt).
