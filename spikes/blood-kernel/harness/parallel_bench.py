#!/usr/bin/env python3
"""Q6 and Q1 at 1, 4 and 8 threads on macOS: parallel Blood, serial Blood, the Rust twin,
DuckDB and (when BURRMILL_BIN is set) Rust burrmill.

usage: parallel_bench.py [--sf 1 10] [--runs 10]   (writes receipts/parallel-bench-sf{N}.json and .txt)

Every run is a fresh process. Cold: the input files are dropped from the page cache first
(msync MS_INVALIDATE; the fraction left resident is checked with mincore and recorded).
Warm: each engine has read them just before. Engines take turns. Wall time includes process
start, file load and checksum verification.
"""
import argparse, ctypes, ctypes.util, glob, hashlib, json, os, platform, subprocess, sys

import bench
from common import *

COUNTS = (1, 4, 8)
BURRMILL_BIN = os.environ.get("BURRMILL_BIN")
BURRMILL_COMMIT = os.environ.get("BURRMILL_COMMIT", "unrecorded")

libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
libc.mmap.restype = ctypes.c_void_p
libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long]
libc.msync.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
libc.munmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
libc.mincore.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_char_p]
PROT_READ, MAP_SHARED, MS_INVALIDATE = 1, 1, 2
PAGE = os.sysconf("SC_PAGE_SIZE")


def evict(files):
    """Returns the share of the files' pages still resident afterwards."""
    resident = total = 0
    for f in files:
        size = os.path.getsize(f)
        fd = os.open(f, os.O_RDONLY)
        os.fsync(fd)
        at = libc.mmap(None, size, PROT_READ, MAP_SHARED, fd, 0)
        os.close(fd)
        if at in (None, ctypes.c_void_p(-1).value):
            raise OSError(ctypes.get_errno(), "mmap")
        if libc.msync(at, size, MS_INVALIDATE) != 0:
            raise OSError(ctypes.get_errno(), "msync")
        pages = (size + PAGE - 1) // PAGE
        vec = ctypes.create_string_buffer(pages)
        if libc.mincore(at, size, vec) != 0:
            raise OSError(ctypes.get_errno(), "mincore")
        resident += sum(b & 1 for b in vec.raw[:pages])
        total += pages
        libc.munmap(at, size)
    return resident / total


def engines(q, src, out, db):
    """name -> (threads, command, input files, parser of stdout)."""
    duck = [DUCKDB, "-no-agent", "-csv", "-nullvalue", "\\N"]
    parquet = sorted(glob.glob(f"{src}/*.parquet"))
    pq = f"read_parquet('{src}/*.parquet')"
    bkc = f"{out}/{q}.bkc"

    def kern(o):
        return canonical(o, KINDS[q], "kernel")

    def dk(o):
        return canonical(o, KINDS[q], "duckdb")

    def bm(o):
        """burrmill prints Q1's keys as text; the other engines are asked for hex."""
        if q == "q1":
            head, *rows = o.strip().split("\n")
            o = "\n".join([head] + [",".join([x.encode().hex().upper() for x in r.split(",")[:2]] + r.split(",")[2:])
                                    for r in rows])
        return dk(o)

    e = {
        "blood M1 serial": (1, [BLOOD_KERNEL, q, bkc, "--timing"], [bkc], kern),
        "rust twin": (1, [os.path.join(BUILD, "rust-kernel"), q, bkc, "--timing"], [bkc], kern),
    }
    for n in COUNTS:
        e[f"blood morsel t{n}"] = (n, [BLOOD_KERNEL, q, bkc, "--timing", "--threads", str(n)], [bkc], kern)
        e[f"duckdb parquet t{n}"] = (n, duck + ["-c", f"set threads={n}; {sql(q, pq)}"], parquet, dk)
        e[f"duckdb native t{n}"] = (n, duck + [db, "-readonly", "-c", f"set threads={n}; {sql(q, 'lineitem')}"],
                                    [db], dk)
        if BURRMILL_BIN:
            e[f"burrmill parquet t{n}"] = (n, [BURRMILL_BIN, "q", sql(q, "lineitem", "burrmill"), f"lineitem={src}",
                                               "--threads", str(n), "--format", "csv"], parquet, bm)
    return e


def sysctl(name):
    return run(["sysctl", "-n", name]).stdout.strip()


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def host():
    return {
        "cpu": sysctl("machdep.cpu.brand_string"), "arch": platform.machine(),
        "logical_cpus": os.cpu_count(), "memory_gib": int(sysctl("hw.memsize")) >> 30,
        "performance_levels": {sysctl(f"hw.perflevel{i}.name"): int(sysctl(f"hw.perflevel{i}.logicalcpu"))
                               for i in range(int(sysctl("hw.nperflevels")))},
        "os": f"macOS {platform.mac_ver()[0]}",
        "rustc": bench.version(["rustc", "--version"]),
        "blood": bench.version([os.path.expanduser("~/.blood/bin/blood"), "--version"]),
        "duckdb": bench.version([DUCKDB, "-no-agent", "--version"]),
        "burrmill_commit": BURRMILL_COMMIT if BURRMILL_BIN else None,
    }


def bench_sf(sf, runs, parity):
    src, out, db, converted = bench.prepare(sf)
    res = {"sf": sf, "runs": runs, "host": host(), "load_before": os.getloadavg(), "converted_s": converted,
           "correctness": parity, "queries": {}}
    for q in ("q6", "q1"):
        e = engines(q, src, out, db)
        ref = e["duckdb parquet t1"][3](bench.timed(e["duckdb parquet t1"][1])[2])
        rec = {n: {"threads": t, "cold": [], "warm": [], "rss": [], "differs": 0, "timing": [], "resident": []}
               for n, (t, *_) in e.items()}
        for mode in ("cold", "warm"):
            for i in range(runs):
                names = list(e)
                for name in names[i % len(names):] + names[:i % len(names)]:
                    _, cmd, files, parse = e[name]
                    r = rec[name]
                    if mode == "cold":
                        r["resident"].append(evict(files))
                    else:
                        bench.timed(cmd)
                    wall, rss, stdout, stderr = bench.timed(cmd)
                    r[mode].append(wall * 1000)
                    r["rss"].append(rss)
                    if parse(stdout) != ref:
                        r["differs"] += 1
                    if mode == "warm" and "kernel_ns" in stderr:
                        r["timing"].append(bench.fields(stderr))
        for r in rec.values():
            r["cold_ms"], r["warm_ms"] = bench.stats(r.pop("cold")), bench.stats(r.pop("warm"))
            # ru_maxrss is in bytes on macOS.
            r["peak_rss_mib"] = max(r.pop("rss")) / (1 << 20)
            r["cold_resident_max"] = max(r.pop("resident"))
            t = r.pop("timing")
            if t:
                r["load_ms"] = bench.stats([x["load_ns"] / 1e6 for x in t])
                r["kernel_ms"] = bench.stats([x["kernel_ns"] / 1e6 for x in t])
                r["kernel_allocs_calling_thread"] = t[0]["kernel_allocs"]
                r["kernel_alloc_bytes_calling_thread"] = t[0]["kernel_alloc_bytes"]
        files = {os.path.basename(f): sha256(f) for f in e["blood M1 serial"][2]}
        res["queries"][q] = {"reference_rows": ref, "bkc_sha256": files, "engines": rec}
    res["load_after"] = os.getloadavg()
    return res


def report(res):
    h = res["host"]
    c = res["correctness"]
    first = c["configs"][0]["totals"]
    out = [f"Correctness first. DuckDB differential {first['duckdb_passed']}/{first['duckdb_cases']}, "
           f"property/fuzz {first['fuzz_passed']}/{first['fuzz_cases']}, damaged input "
           f"{first['damaged_passed']}/{first['damaged_cases']}, at each of {len(c['configs'])} thread/morsel settings.",
           f"TPC-H SF{res['sf']}, n={res['runs']}, {h['cpu']} {h['arch']}, {h['logical_cpus']} CPUs "
           f"{h['performance_levels']}, {h['memory_gib']} GiB, {h['os']}, "
           f"load {res['load_before'][0]:.1f} before, {res['load_after'][0]:.1f} after",
           f"{h['blood']}; DuckDB {h['duckdb']}; {h['rustc']}; burrmill {h['burrmill_commit']}"]
    for q, r in res["queries"].items():
        out.append(f"\n{q.upper()}")
        out.append(f"{'engine':22} {'thr':>3} {'cold ms med (min-max)':>24} {'warm ms med (min-max)':>24} "
                   f"{'RSS MiB':>8} {'load':>6} {'kernel':>6}  wrong runs")
        for name, e in r["engines"].items():
            def f(s):
                return f"{s['median']:.0f} ({s['min']:.0f}-{s['max']:.0f})"
            part = lambda k: f"{e[k]['median']:.0f}" if k in e else "-"
            out.append(f"{name:22} {e['threads']:>3} {f(e['cold_ms']):>24} {f(e['warm_ms']):>24} "
                       f"{e['peak_rss_mib']:>8.0f} {part('load_ms'):>6} {part('kernel_ms'):>6}  "
                       f"{e['differs']}/{2 * res['runs']}")
        worst = max(e["cold_resident_max"] for e in r["engines"].values())
        out.append(f"cold runs: at most {worst:.1%} of input pages still resident after eviction")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sf", type=int, nargs="+", default=[1, 10])
    ap.add_argument("--runs", type=int, default=10)
    a = ap.parse_args()
    with open(os.path.join(HERE, "receipts", "parallel-parity.json")) as f:
        parity = json.load(f)
    for sf in a.sf:
        res = bench_sf(sf, a.runs, parity)
        with open(os.path.join(HERE, "receipts", f"parallel-bench-sf{sf}.json"), "w") as f:
            json.dump(res, f, indent=1)
            f.write("\n")
        text = report(res)
        with open(os.path.join(HERE, "receipts", f"parallel-bench-sf{sf}.txt"), "w") as f:
            f.write(text)
        print(text, flush=True)


if __name__ == "__main__":
    main()
