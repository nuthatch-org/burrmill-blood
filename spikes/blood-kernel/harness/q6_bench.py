#!/usr/bin/env python3
"""Before and after for Q6 and Q1 on SF10, with each technique on its own, on macOS.

usage: q6_bench.py --base BIN --late BIN --ahead BIN [--runs 10]
base: the kernel at the starting commit. late: late materialization without read-ahead.
ahead: read-ahead without late materialization. BLOOD_KERNEL is both. Writes
bench/receipts/q6-sf10.{json,txt}. Every run is a fresh process; engines take turns.
"""
import argparse, glob, hashlib, json, os, subprocess, tempfile, time

import bench
from common import *
from parallel_bench import evict, host, sha256

RECEIPTS = os.path.join(HERE, "..", "..", "bench", "receipts")


def timed(cmd):
    """(wall s, peak RSS bytes, CPU s, stdout)."""
    with tempfile.TemporaryFile("w+") as out:
        start = time.perf_counter()
        p = subprocess.Popen(cmd, stdout=out, stderr=subprocess.DEVNULL)
        _, status, use = os.wait4(p.pid, 0)
        wall = time.perf_counter() - start
        p.returncode = os.waitstatus_to_exitcode(status)
        assert p.returncode == 0, cmd
        out.seek(0)
        return wall, use.ru_maxrss, use.ru_utime + use.ru_stime, out.read()


def main():
    ap = argparse.ArgumentParser()
    for name in ("base", "late", "ahead"):
        ap.add_argument(f"--{name}", required=True)
    ap.add_argument("--runs", type=int, default=10)
    a = ap.parse_args()
    src = f"{bench.TPCH}/sf10/lineitem"
    files = sorted(glob.glob(f"{src}/*.parquet"))
    out = f"{bench.DATA}/sf10"
    os.makedirs(out, exist_ok=True)
    db = f"{out}/lineitem.duckdb"
    if not os.path.exists(db):
        r = run([DUCKDB, "-no-agent", db, "-c",
                 f"create table lineitem as select {','.join(LINEITEM)} from read_parquet('{src}/*.parquet')"])
        assert r.returncode == 0, r.stderr
    duck = [DUCKDB, "-no-agent", "-csv", "-nullvalue", "\\N"]
    bins = {"base": a.base, "late only": a.late, "read-ahead only": a.ahead, "new": BLOOD_KERNEL}
    res = {"host": host(), "runs": a.runs, "load_before": os.getloadavg(),
           "inputs_sha256": {os.path.basename(f): sha256(f) for f in files},
           "binaries_sha256": {k: sha256(v) for k, v in {**bins, "duckdb": DUCKDB}.items()}, "queries": {}}
    text = []
    for q in ("q6", "q1"):
        cols = bench.COLUMNS[q]
        bkc = f"{out}/{q}.bkc"
        if not os.path.exists(bkc):
            convert(src, bkc, cols, CHAR1 if q == "q1" else "-")
        engines = {}
        for n in (1, 8):
            for k, b in bins.items():
                if q == "q1" and k == "late only":
                    continue  # late materialization is Q6 only
                engines[f"blood {k} t{n}"] = ([b, q, src, "--threads", str(n)], files, "kernel")
            for k in ("base", "new"):
                engines[f"blood {k} BKC1 t{n}"] = ([bins[k], q, bkc, "--threads", str(n)], [bkc], "kernel")
            engines[f"duckdb parquet t{n}"] = (duck + ["-c", f"set threads={n}; {sql(q, f'read_parquet({src!r} || {chr(39)}/*.parquet{chr(39)})')}"], files, "duckdb")
            engines[f"duckdb native t{n}"] = (duck + [db, "-readonly", "-c", f"set threads={n}; {sql(q, 'lineitem')}"], [db], "duckdb")
        for k in ("base", "new"):
            engines[f"blood {k} serial"] = ([bins[k], q, src], files, "kernel")
        ref = canonical(timed(engines["duckdb parquet t1"][0])[3], KINDS[q], "duckdb")
        rec = {n: {"cold_ms": [], "warm_ms": [], "cold_cpu_ms": [], "warm_cpu_ms": [], "rss": 0, "wrong": 0,
                   "cold_resident_max": 0} for n in engines}
        names = list(engines)
        for mode in ("cold", "warm"):
            for i in range(a.runs):
                for name in names[i % len(names):] + names[:i % len(names)]:
                    cmd, inputs, who = engines[name]
                    r = rec[name]
                    if mode == "cold":
                        r["cold_resident_max"] = max(r["cold_resident_max"], evict(inputs))
                    else:
                        timed(cmd)
                    wall, rss, cpu, stdout = timed(cmd)
                    r[f"{mode}_ms"].append(round(wall * 1000, 1))
                    r[f"{mode}_cpu_ms"].append(round(cpu * 1000, 1))
                    r["rss"] = max(r["rss"], rss)
                    r["wrong"] += canonical(stdout, KINDS[q], who) != ref
        res["queries"][q] = {"reference_rows": ref, "answer_sha256": hashlib.sha256("\n".join(ref).encode()).hexdigest(),
                             "engines": rec}
        text.append(f"\n{q.upper()}\n{'engine':28} {'cold med (min-max)':>20} {'warm med (min-max)':>20} "
                    f"{'cpu c/w':>10} {'RSS MiB':>8}  wrong")
        for name, r in rec.items():
            f = lambda k: bench.stats(r[k])
            s = lambda k: f"{f(k)['median']:.0f} ({f(k)['min']:.0f}-{f(k)['max']:.0f})"
            cpu = f"{f('cold_cpu_ms')['median']:.0f}/{f('warm_cpu_ms')['median']:.0f}"
            text.append(f"{name:28} {s('cold_ms'):>20} {s('warm_ms'):>20} {cpu:>10} {r['rss'] / (1 << 20):>8.0f}  "
                        f"{r['wrong']}/{2 * a.runs}")
    res["load_after"] = os.getloadavg()
    res["correctness"] = {}
    for k in ("bkc", "parquet"):
        with open(f"{RECEIPTS}/q6-parity-{k}.json") as f:
            res["correctness"][k] = json.load(f)["totals"]
    b, p, h = res["correctness"]["bkc"], res["correctness"]["parquet"], res["host"]
    head = [f"DuckDB differential {b['duckdb_passed']}/{b['duckdb_cases']}, fuzz {b['fuzz_passed']}/{b['fuzz_cases']}, "
            f"damaged {b['damaged_passed']}/{b['damaged_cases']} (BKC1)",
            "Parquet: " + ", ".join(f"{k} {v['passed']}/{v['cases']}" for k, v in p.items() if isinstance(v, dict)),
            f"TPC-H SF10, ms, n={a.runs}, {h['cpu']} {h['arch']}, {h['memory_gib']} GiB, {h['os']}, load "
            f"{res['load_before'][0]:.1f} before, {res['load_after'][0]:.1f} after; {h['blood']}; DuckDB {h['duckdb']}"]
    text = "\n".join(head + text) + "\n"
    with open(f"{RECEIPTS}/q6-sf10.json", "w") as f:
        json.dump(res, f, separators=(",", ":"))
        f.write("\n")
    with open(f"{RECEIPTS}/q6-sf10.txt", "w") as f:
        f.write(text)
    print(text)


if __name__ == "__main__":
    main()
