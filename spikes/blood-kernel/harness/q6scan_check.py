#!/usr/bin/env python3
"""Q6 from column chunks (`--threads`) against DuckDB and against the full decode (serial).

usage: q6scan_check.py [--cases N] [--flips N] [--out FILE]   (needs pyarrow)
Aims at what the other suites touch lightly: several pages per chunk with different boundaries per
column, dictionary pages that fall back to PLAIN, survivors spread across pages, a NULL turning up
in a late column or row group after survivors were already summed, overflow, and damaged files.
"""
import argparse, datetime, decimal, json, os, random, subprocess, sys, tempfile
import pyarrow as pa
import pyarrow.parquet as pq
from common import BLOOD_KERNEL, DUCKDB, KINDS, canonical, run, sql

NAMES = ["l_shipdate", "l_discount", "l_quantity", "l_extendedprice"]


def table(rng, rows, nulls_from, huge):
    day = datetime.date(1970, 1, 1)
    lo, hi = rng.choice([(8766, 9130), (8600, 9300), (8760, 8772), (8000, 10000)])
    dates = [day + datetime.timedelta(rng.randint(lo, hi)) for _ in range(rows)]
    disc = [decimal.Decimal(rng.randint(0, 10)).scaleb(-2) for _ in range(rows)]
    qty = [decimal.Decimal(rng.choice([rng.randint(100, 5000), 2399, 2400, -100])).scaleb(-2) for _ in range(rows)]
    top = rng.choice([50, 100000, 10**7])
    price = [decimal.Decimal(rng.randint(-top, top)).scaleb(-2) for _ in range(rows)]
    if huge and rows:
        for _ in range(rng.randint(1, 3)):
            price[rng.randrange(rows)] = decimal.Decimal(rng.choice([1, -1]) * 999_999_999_999_999_999).scaleb(-2)
    cols = [dates, disc, qty, price]
    if nulls_from is not None and rows:
        c = rng.randrange(4)
        for i in rng.choices(range(rows // 2 if nulls_from else 0, rows), k=rng.randint(1, 4)):
            cols[c][i] = None
    types = [pa.date32()] + [pa.decimal128(rng.choice([15, 18]), 2) for _ in range(2)]
    types.append(pa.decimal128(18, 2))
    schema = pa.schema([pa.field(n, t, nullable=True) for n, t in zip(NAMES, types)])
    return pa.table([pa.array(c, t) for c, t in zip(cols, types)], schema=schema)


def write(rng, t, path):
    opts = dict(row_group_size=rng.choice([64, 500, 3000, 100000]),
                data_page_size=rng.choice([64, 512, 4096, 1 << 20]),
                write_batch_size=rng.choice([1, 7, 64, 1024]),
                use_dictionary=rng.choice([True, False, ["l_discount", "l_quantity"]]),
                dictionary_pagesize_limit=rng.choice([32, 256, 1 << 20]),
                compression=rng.choice(["snappy", "zstd", "none"]),
                write_page_checksum=rng.choice([True, False]))
    # INT32 and INT64 decimals are the ones the reader supports.
    opts["store_decimal_as_integer"] = True
    pq.write_table(t, path, **opts)


def kernel(path, threads):
    extra = ["--threads", str(threads)] if threads else []
    r = subprocess.run([BLOOD_KERNEL, "q6", path] + extra, capture_output=True, text=True, timeout=60)
    return r.returncode, r.stdout, r.stderr


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", type=int, default=1500)
    ap.add_argument("--flips", type=int, default=3000)
    ap.add_argument("--seed", type=int, default=20261225)
    ap.add_argument("--out")
    a = ap.parse_args()
    rng = random.Random(a.seed)
    res = {"seed": a.seed, "duckdb": {"cases": 0, "passed": 0, "errors_both": 0, "nulls": 0},
           "damaged": {"cases": 0, "same_as_serial": 0, "refused": 0, "signals": 0}}
    failures = []
    with tempfile.TemporaryDirectory() as work:
        path = f"{work}/c.parquet"
        for i in range(a.cases):
            rows = rng.choice([0, 1, 63, 64, 65, 1000, 5000, 20000])
            nulls = rng.choice([None, None, None, False, True])
            write(rng, table(rng, rows, nulls, rng.random() < 0.08), path)
            runs = [kernel(path, n) for n in (0, 1, 4, 8)]
            duck = run([DUCKDB, "-no-agent", "-csv", "-nullvalue", "\\N", "-c", sql("q6", f"read_parquet('{path}')")])
            d = res["duckdb"]
            d["cases"] += 1
            d["nulls"] += nulls is not None
            ok = all(r == runs[0] for r in runs)
            code, out, err = runs[0]
            if duck.returncode != 0:
                d["errors_both"] += code != 0
                ok = ok and code == 2
            else:
                ok = ok and code == 0 and canonical(out, KINDS["q6"], "kernel") == canonical(duck.stdout, KINDS["q6"], "duckdb")
            d["passed"] += ok
            if not ok:
                failures.append([i, runs, duck.stdout, duck.stderr])
        base = []
        for _ in range(12):
            write(rng, table(rng, 3000, None, False), path)
            base.append(open(path, "rb").read())
        for i in range(a.flips):
            data = bytearray(rng.choice(base))
            for _ in range(rng.choice([1, 1, 2, 8])):
                data[rng.randrange(len(data))] ^= 1 << rng.randrange(8)
            open(path, "wb").write(data)
            runs = [kernel(path, n) for n in (0, 1, 8)]
            d = res["damaged"]
            d["cases"] += 1
            same = all(r == runs[0] for r in runs)
            d["same_as_serial"] += same
            d["refused"] += runs[0][0] == 2
            d["signals"] += any(r[0] not in (0, 2) for r in runs)
            if not same:
                failures.append([f"flip {i}", runs])
    res["failures"] = len(failures)
    print(json.dumps(res))
    for f in failures[:5]:
        print(f)
    if a.out:
        json.dump(res, open(a.out, "w"), indent=1)
    sys.exit(1 if failures or res["damaged"]["signals"] else 0)


if __name__ == "__main__":
    main()
