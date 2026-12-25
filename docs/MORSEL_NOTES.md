# Morsel-driven execution in Blood

A record of its own change. File reading, threading, CRC checks and the current numbers are in `INTEGRATION_NOTES.md`.

`burrmill-blood q6|q1 FILE --threads N [--morsel ROWS]`. Without `--threads` the M1 kernel runs as before.

## Verdict

Blood at 8 threads does **not** beat DuckDB at SF10 on a like-for-like basis.

| SF10, 8 threads, warm median ms | Q6 | Q1 |
|---|---:|---:|
| Blood M1 serial (1 thread, before) | 445 | 917 |
| Blood morsel (after) | 120 | 183 |
| DuckDB 2.0.1, native table | 64 | 137 |
| DuckDB 2.0.1, over Parquet | 110 | 258 |
| Rust burrmill `d725a7a`, over Parquet | 135 | 325 |

| SF10, 8 threads, cold median ms | Q6 | Q1 |
|---|---:|---:|
| Blood M1 serial (1 thread, before) | 470 | 956 |
| Blood morsel (after) | 327 | 478 |
| DuckDB native table | 106 | 175 |
| DuckDB over Parquet | 120 | 271 |
| Rust burrmill over Parquet | 179 | 369 |

- Blood reads a pre-decoded raw column file (BKC1). DuckDB and burrmill over Parquet decode as they go, so the warm Q1 lead over them (183 against 258 and 325) is partly the file format. The DuckDB native table is the nearer comparison, and Blood loses it, cold and warm.
- The brief's targets (DuckDB `262 / 477`, burrmill `368 / 629`) were measured on another machine. Blood's `120 / 183` is under them, but the numbers to compare are the ones above, measured here.

Every engine, 1, 4 and 8 threads, SF1 and SF10, n=10 with min and max: `spikes/blood-kernel/receipts/parallel-bench-sf{1,10}.{json,txt}`.

## Design

- Workers pull 122880-row morsels from one atomic counter. Each keeps its own accumulators (Q6) or group table (Q1, integer `agg`).
- Merging is exact 128-bit integer addition, so scheduling cannot change a bit. Q1 prints in key order, `agg` in first-row order.
- On overflow, the error from the earliest failing morsel is reported, which is the one the serial scan raises.
- Double sums depend on addition order, so `agg` over doubles keeps the serial scan (only its load is parallel). Q6 and Q1 are decimal throughout.
- The file is mapped, with `WillNeed` read-ahead, and each column's checksum runs as its own task. Any failure in that path re-runs the M1 parser, which owns the error message.

## Where the speed comes from

SF10 warm, ms.

| Step | Q6 | Q1 | Source |
|---|---:|---:|---|
| M1 serial | 445 | 917 | |
| Morsel path, 1 thread | 348 | 735 | redesign: mmap instead of read into a heap buffer |
| Morsel path, 8 threads | 120 | 183 | redesign: morsels and per-column checksums, on Blood's `PoolTasks` |

- Kernel time, 1 to 8 threads: Q6 118 to 23, Q1 416 to 68.
- Load at 8 threads is 93 (Q6) and 112 (Q1), now the larger part. The checksum chains every word of a column, so one column cannot be split without changing the file format.
- The Q1 row loop at one thread is slower than M1's (416 against 353). Cause not investigated.
- No speedup here is claimed for the Blood compiler over Rust: the Rust twin was not parallelised.
- `WillNeed` matters when cold. In a 3-run probe at 8 threads, Q6 and Q1 took 989 and 1061 ms without advice (1 run), 2360 and 2459 with `Sequential`, and 328 and 512 with `WillNeed`.

## Correctness

| Check, on the final kernel | Result |
|---|---|
| Serial M1 suite: DuckDB differential / fuzz / damaged | 627/627, 10000/10000, 1116/1116 |
| Same suite at threads:morsel 1:7, 4:1, 8:7, 8:122880 | 627/627, 10000/10000, 1116/1116 at each |
| Byte-identical to serial (exit, stdout, stderr) | 11746/11746 at each |
| Repeated runs, 8 threads, 1-row morsels | 100/100 grouped, 100/100 overflow |
| Real SF1 and SF10, Q6 and Q1, 1/4/8 threads against DuckDB over Parquet | 0 wrong runs |
| ThreadSanitizer, SF1 Q6 and Q1, 8 threads | 0 warnings, output equal to serial |

Fuzz seed is 20261225. DuckDB's native table differs from DuckDB over Parquet in one value of SF10 Q1 (`avg_disc`, one unit in the last place). Blood matches the Parquet answer.

## Machine and method

Apple M5 Pro, arm64, 18 CPUs (6 Super, 12 Performance), 48 GiB, macOS 26.5.1. Blood 0.0.22 (`#609f4152`), DuckDB v2.0.1 (`8d78114e90`), rustc 1.98.1. Load averages: SF1 3.1 before and 3.3 after, SF10 3.3 before and 5.1 after. Other work shares this machine.

The 32 Parquet files (`tpchgen-cli` 4.0.0) and the converted `.bkc` files match the SHA-256s in `receipts/inputs.txt`. Cold means `msync(MS_INVALIDATE)` on the inputs first; `mincore` showed 0.0% of pages resident afterwards. Every run is a fresh process.

```sh
cd spikes/blood-kernel && scripts/build.sh
export DUCKDB=<duckdb 2.0.1> TPCH=<dir with sf1, sf10> BK_DATA=<scratch>
python3 harness/differential.py --no-burrmill
python3 harness/parallel_parity.py
BURRMILL_BIN=<burrmill> BURRMILL_COMMIT=<sha> python3 harness/parallel_bench.py
```

`differential.py` writes `receipts/parity.json` unless given `--out`.

## Heap allocations and RSS

`std.perf.heap_allocs` counts the calling thread only, so worker allocations are **not measured**. Calling thread, 8 threads: Q6 5 allocations (696 bytes), Q1 27 (534744 bytes).

Peak RSS at SF10: Q6 1604 MiB, Q1 2178 MiB, which includes the mapped file. DuckDB native uses 504 and 518 MiB.

## What isn't proven

- Nothing was measured on x86_64 or Linux. The code has no architecture-specific SIMD.
- One machine, one session, two queries, no thread count above 8, no morsel size tuning at scale.
- Cold runs evict the page cache only; drive and filesystem caches are not controlled.
- Times exclude converting Parquet to BKC1 and loading the DuckDB native table.
- Mapping the input adds a failure M1 did not have: a file truncated by another process during a run would raise SIGBUS instead of a clean error. Damaged files that stay still are refused cleanly.
- The row loops are copies of `q.blood` and `agg.blood` (those files belong to another lane). A change there must be repeated in `parallel.blood`.

## Blood limitations

No compiler, codegen or stdlib blocker was hit, so there is no reproducer. One gap: heap counters are per thread, with no process-wide total.
