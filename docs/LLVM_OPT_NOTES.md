# LLVM IR and codegen notes: the Q6 and Q1 hot loops

A record of its own change. File reading, threading, CRC checks and the current numbers are in `INTEGRATION_NOTES.md`.

Host for every number here: Apple M5 Pro (arm64), macOS. The M1 spike was measured on an x86_64
Linux host, so its milliseconds are not comparable with these. Before and after were both rebuilt
and run here on the same inputs. Nothing was measured on x86_64 for this change.

## Summary

- The kernels now work a fixed-length block at a time when no input column has NULLs. A block is
  bounds checked once per column, not once per row.
- Kernel-only time falls by roughly half or more. Whole-process time falls much less, because
  reading and checksumming the file dominates.
- This is a source-level restructuring. **It is not a Blood compiler gain.** The Rust twin was not
  restructured the same way, so "after" against the twin compares two different loop shapes.
- Parity is unchanged: DuckDB differential 627/627, property/fuzz 10000/10000 (seed 20261225),
  damaged input 1116/1116 refused cleanly, plus 412/412 block-path cases.

## Results

All 1 thread, median of n=10, whole process in ms with (min-max). "Kernel" and "load" are the
warm medians of the in-process timers. M1 compares against the Rust twin and DuckDB over Parquet.

### SF10, load 4.3

| Query | Engine | Cold | Warm | Kernel | Load | Peak RSS MiB | Kernel allocs |
|---|---|---|---|---|---|---|---|
| Q6 | Blood before | 490 (481-500) | 453 (451-458) | 110.4 | 326 | 1604 | 2 |
| Q6 | Blood after | 421 (414-434) | 387 (385-393) | 43.7 | 326 | 1860 | 2 |
| Q6 | Rust twin | 492 (484-503) | 461 (454-474) | 119.7 | 325 | 1604 | 2 |
| Q6 | DuckDB 2.0.1, Parquet | 533 (525-545) | 536 (531-548) | - | - | 65 | not measured |
| Q6 | DuckDB 2.0.1, native | 466 (448-476) | 199 (198-203) | - | - | 502 | not measured |
| Q1 | Blood before | 1018 (998-1063) | 947 (932-988) | 348.7 | 575 | 4736 | 22 |
| Q1 | Blood after | 852 (829-923) | 779 (765-812) | 176.6 | 577 | 5248 | 22 |
| Q1 | Rust twin | 827 (814-837) | 779 (776-818) | 315.5 | 440 | 2176 | 62 |
| Q1 | DuckDB 2.0.1, Parquet | 1455 (1425-1510) | 1445 (1419-1494) | - | - | 508 | not measured |
| Q1 | DuckDB 2.0.1, native | 908 (892-923) | 598 (586-621) | - | - | 508 | not measured |

DuckDB in-memory table, query time only: Q6 84 ms, Q1 825 ms.

### SF10, loaded run (load 7 to 34), kept for the record

| Query | Engine | Cold | Warm | Kernel | Load | Peak RSS MiB | Kernel allocs |
|---|---|---|---|---|---|---|---|
| Q6 | Blood before | 512 (490-520) | 522 (470-845) | 138.9 | 359 | 1860 | 2 |
| Q6 | Blood after | 437 (425-454) | 436 (402-657) | 53.4 | 357 | 1604 | 2 |
| Q6 | Rust twin | 515 (499-534) | 530 (474-813) | 139.9 | 366 | 1604 | 2 |
| Q6 | DuckDB 2.0.1, Parquet | 544 (522-568) | 688 (546-1402) | - | - | 70 | not measured |
| Q6 | DuckDB 2.0.1, native | 474 (464-497) | 251 (199-489) | - | - | 502 | not measured |
| Q1 | Blood before | 2262 (1963-3110) | 1632 (1518-1769) | 693.4 | 892 | 5248 | 22 |
| Q1 | Blood after | 2027 (1580-2371) | 1304 (1230-1458) | 331.1 | 943 | 5248 | 22 |
| Q1 | Rust twin | 2056 (1658-2669) | 1340 (1172-1407) | 649.7 | 625 | 2176 | 62 |
| Q1 | DuckDB 2.0.1, Parquet | 3587 (3185-3867) | 3476 (3144-3648) | - | - | 567 | not measured |
| Q1 | DuckDB 2.0.1, native | 3219 (2589-3877) | 1441 (1286-1603) | - | - | 508 | not measured |

DuckDB in-memory table, query time only: Q6 216 ms, Q1 1698 ms.

### SF1, load 6.7 to 7.2

| Query | Engine | Cold | Warm | Kernel | Load | Peak RSS MiB | Kernel allocs |
|---|---|---|---|---|---|---|---|
| Q6 | Blood before | 57 (56-61) | 52 (50-55) | 12.0 | 35 | 162 | 2 |
| Q6 | Blood after | 50 (49-53) | 45 (44-46) | 4.9 | 35 | 162 | 2 |
| Q6 | Rust twin | 58 (55-382) | 52 (52-54) | 12.9 | 35 | 162 | 2 |
| Q6 | DuckDB 2.0.1, Parquet | 86 (82-89) | 83 (82-88) | - | - | 50 | not measured |
| Q6 | DuckDB 2.0.1, native | 74 (72-81) | 45 (44-49) | - | - | 79 | not measured |
| Q1 | Blood before | 96 (92-99) | 92 (90-99) | 37.7 | 49 | 219 | 22 |
| Q1 | Blood after | 76 (74-78) | 71 (69-73) | 17.2 | 48 | 219 | 22 |
| Q1 | Rust twin | 93 (92-96) | 88 (86-93) | 34.7 | 48 | 219 | 62 |
| Q1 | DuckDB 2.0.1, Parquet | 183 (181-191) | 179 (176-182) | - | - | 101 | not measured |
| Q1 | DuckDB 2.0.1, native | 123 (120-127) | 87 (85-90) | - | - | 87 | not measured |

DuckDB in-memory table, query time only: Q6 10 ms, Q1 84 ms.

### Reading the SF10 numbers (load 4.3)

| Warm ms | Q6 | Q1 |
|---|---|---|
| Blood before -> after, whole process | 453 -> 387 | 947 -> 779 |
| Blood before -> after, kernel only | 110.4 -> 43.7 | 348.7 -> 176.6 |
| Rust twin, whole process | 461 | 779 |
| DuckDB over Parquet, whole process | 536 | 1445 |
| DuckDB native, whole process | 199 | 598 |

- Blood after is ahead of DuckDB over Parquet and **behind DuckDB native on both queries**.
- On Q1 Blood after only ties the Rust twin end to end: its kernel is faster, its load is slower
  (577 against 440 ms), which is consistent with limitation 3 below.
- Peak RSS for Q6 came out as 1604 or 1860 MiB for either binary across the two SF10 runs, so
  that difference is not attributable to the change. Allocation counts are unchanged.
- Host: Apple M5 Pro, arm64. CPU count, memory, tool versions and input hashes are in
  `bench/receipts/llvm-opt-*.json`.

## Caveats on the comparison

- Blood and the Rust twin read a pre-converted raw BKC1 file holding only the query's columns, and
  verify its checksum. DuckDB "parquet" decodes Parquet. DuckDB "native" reads a database loaded
  beforehand. Conversion and loading are in no timing.
- The Parquet files were generated here with `tpchgen-cli` 4.0.0, 16 parts, so their hashes differ
  from M1's. The canonical answer hashes for Q6 and Q1 match M1's at SF1 and SF10.
- DuckDB native differs from DuckDB Parquet in one value of Q1 (`avg_disc`, last bit) on every
  run. M1 recorded the same. The kernels match DuckDB over Parquet.
- burrmill was not built or measured in this lane.

## How the code was inspected

```sh
cd spikes/blood-kernel/blood
blood build bkernel.main --release --emit ir -o kernel.ll      # a directory of .ll shards, before LLVM -O
blood build bkernel.main --release --symbols -o sym            # without --symbols there are no names
/opt/homebrew/opt/llvm/bin/llvm-objdump -d --no-show-raw-insn sym
/opt/homebrew/opt/llvm/bin/opt -O3 -S <shard>.ll               # optimized IR for one shard
```

`q6`, `q1`, `parse` and `checksum` are all inlined into `bkernel.run`, so the loops are found by
their constants (8766, 10471), not by symbol.

## Findings before the change (commit 93e2a75)

Q6, per row, in the optimized arm64:

```text
adds x1, x20, x15 ; b.hs trap        # index + column base overflow check, per column
cmp  x1, x23      ; b.hs trap        # bounds check, per column
ldrb w1, [x5, x1] ; cbz w1, next     # validity branch, per column
lsr  x1, x15, #62 ; cbnz x1, trap    # i * 4 overflow check
...
udiv x7, x16, x6                     # DECIMAL overflow check in mul, on large values
```

- Bounds and index overflow checks on every column of every row.
- A branch after every filter column and a trap exit after every check: no vectorization.
- Q1 also re-indexed `groups[g]` for each of five sums, with the 128-bit add done in memory.
- No redundant copies of column data were found: the columns are read straight from the buffer.

## What changed

`blood/src/q.blood`, `blood/src/sum.blood`. `load.blood`, `main.blood`, `agg.blood` and
`scripts/build.sh` are unchanged.

1. **Block slices.** `d[a..a + BLOCK * 8]` has a length LLVM can see, so every
   `load_u64_le(slice, i * 8)` with `i < BLOCK` is provably in range and its check disappears.
2. **Q6, branchless selection.** Each predicate becomes a 0 or 1 `u64`, they are joined with `&`,
   and the product is masked. LLVM vectorizes the compares and adds with NEON (two 64-bit lanes,
   unrolled). The 64-bit multiplies are moved to scalar registers, since NEON has none.
3. **Q1.** Sums go into a 64-slot array on the stack (eight groups), folded into the 128-bit sums
   once per block. The filter stays a branch (about 98.6% of rows pass in TPC-H, so it predicts
   well). The loop is scalar: it is a grouped scatter. No bounds checks remain in the row path.
4. **Guards, so answers and errors do not change.** Plain wrapping arithmetic is used only when
   it cannot overflow. Q6 gives up on a block whose selected prices exceed 2^40 in magnitude. Q1
   gives up on a block with a quantity or price past 2^30, a discount or tax past 2^10, or more
   than eight groups. A block given up is redone by the old row loop, which raises the same error
   for the same row. NULLs in any input column, and the tail rows, use the old loop too.

Block sizes are 64 (Q6) and 256 (Q1). Sizes 64, 256 and 1024 were within 3% of each other in the
kernel-only median of seven, and small blocks let small test tables reach the fast path.

Tried and dropped:

| Attempt | Result |
|---|---|
| `&&` between Q6 predicates | kept a branch on the date, scalar loop, 62 ms against 44 ms |
| Multiply by 5, 6 or 7 as three masked shifts, to avoid scalar `mul` | 57 ms against 44 ms |
| Checksum over 64-byte slices to drop its bounds checks | no gain (390 against 381 ms load): FNV-1a is one dependency chain |

The `scripts/block_check.py` differential exists because most M1 fixtures are smaller than a
256-row block. Each of the three guards was removed in turn and the script failed each time.

## Build flags

`blood build` has `--dev`, `--release`, `--opt 0|1|2|3|s|z`, `--lto off|thin|full`,
`--pgo generate|use`, `--target`, and the sanitizers. The CPU is set by the `BLOOD_CPU`
environment variable, which takes clang-style flags. The default target CPU here is `apple-m1`,
and `-mcpu=native` gives `apple-m4` on this M5.

SF10 kernel-only median ms, 15 interleaved runs each, on the changed source, load about 10:

| Build | Q6 | Q1 |
|---|---|---|
| `--release` (used) | 55.5 | 204.9 |
| `--release --opt 2` | 52.9 | 204.2 |
| `--release --opt 3` | 55.3 | 206.3 |
| `--release --lto full` | 60.9 | 200.1 |
| `--release --lto thin` | 62.6 | 203.3 |
| `BLOOD_CPU=-mcpu=native --release` | 55.4 | 204.1 |
| `--release --pgo use=` (profile from SF1) | 60.7 | 201.5 |

No flag moved anything beyond the run to run spread, so `build.sh` keeps plain `--release`.

## Blood limitations, with reproducers

Blood 0.0.22 (#609f4152), release build of tag v0.0.22, no fork or patch used. Nothing was pushed
to any Blood repository. None of these blocks the work.

### 1. No 64-bit integer SIMD type

`std.simd` has no `i64x2` or `u64x2`, so decimal columns cannot be vectorized by hand.

```blood
namespace t;
pub fn main() -> u8 { let v = std.simd.i64x2.splat(1i64)
    0 }
```

```text
[load] rejected unbound_name: std.simd.i64x2.splat is not bound; did you mean std.simd.boolx16.splat ...
```

There is no IR: the program is refused before code generation.

### 2. No `&` or `|` on `bool`

Branchless predicates need `if c { 1 } else { 0 }` for each term.

```blood
namespace t;
pub fn main() -> u8 { let a: bool = true
    let b = a & (1u64 < 2)
    0 }
```

```text
[check] rejected invalid_operator: found `bool`
```

### 3. A file read past 2 GiB nearly doubles peak memory

Seen on Linux by M1, and here on macOS:

```sh
mkfile -n 2147000000 big; /usr/bin/time -l burrmill-blood q6 big   # 2,148,745,216 bytes max RSS
mkfile -n 2148000000 big; /usr/bin/time -l burrmill-blood q6 big   # 4,297,277,440 bytes max RSS
```

Both end with `error: bad magic`, so this is `std.sys.Fs.read` alone. The likely cause is the
per-call read limit followed by buffer growth: inferred, not checked in the library source. It is
why Q1 at SF10 peaks far above the Rust twin. Unchanged by this work.

### 4. PGO profiles need LLVM 21 tools

`--pgo generate` writes raw profile version 10. Homebrew LLVM 23's `llvm-profdata` refuses it
(`expected version = 11`). LLVM 21's merges it.

### Not a Blood fault, noted for completeness

LLVM does not vectorize a 64-bit multiply-and-add reduction on NEON, because NEON has no 64-bit
multiply. From `opt -O3` on a shard of a two-column dot product over 64-row slices, the
"vector" body is four scalar copies:

```llvm
vector.body:
  %index = phi i64 [ 0, %slsok_3 ], [ %index.next, %vector.body ]
  %vec.phi = phi i64 [ 0, %slsok_3 ], [ %27, %vector.body ]
  ...
  %11 = load i64, ptr %7, align 1
```

The same IR shows the point of the block slices: one `icmp` and trap branch per slice before the
loop, none inside it.

## What isn't proven

- One arm64 machine, shared, with other jobs' builds running. Load is in each receipt.
- Nothing measured on x86_64, so no claim about AVX2 or about M1's host.
- The speedup applies to NULL-free columns. A single NULL in any input column of a query sends the
  whole query down the old loop. Its speed with NULLs was not measured separately.
- The guards' bounds are argued from arithmetic and exercised by test cases, not formally proved.
- The Rust twin was not given the same block structure. It might well gain as much or more.
- Cold means pages evicted with `msync(MS_INVALIDATE)`, checked at 0% resident with `mincore`.
  It is not a reboot, and binaries stay cached.
- burrmill, multiple threads and Parquet reading are outside this lane.

## Reproduce

```sh
cd spikes/blood-kernel
# first build 93e2a75 in another worktree and keep its build/burrmill-blood as the "before" binary
SKIP_BURRMILL=1 scripts/build.sh
export DUCKDB=/path/to/duckdb-2.0.1 TPCH=/path/to/tpch BK_DATA=/path/to/bkc
python3 harness/differential.py --no-burrmill --out ../../bench/receipts/llvm-opt-parity.json
python3 scripts/block_check.py
python3 scripts/llvm_opt_bench.py --before /path/to/93e2a75/burrmill-blood --sf 1 10
```

TPC-H input: `tpchgen-cli parquet -s N --tables=lineitem --parts=16 --output-dir=$TPCH/sfN`.
