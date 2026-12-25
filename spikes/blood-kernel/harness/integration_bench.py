#!/usr/bin/env python3
"""Q6 and Q1 on the same Parquet files for every engine, at 1 and 8 threads, on macOS.

usage: integration_bench.py --base BINARY [--sf 10] [--runs 10]
BINARY is the kernel built from the commit this work started at. Writes
bench/receipts/integration-sf{N}.{json,txt}. Every run is a fresh process, decode included.
Cold: inputs are dropped from the page cache first (see parallel_bench.evict).
"""
import argparse, glob, hashlib, json, os

import bench
from common import *
from parallel_bench import evict, host, sha256

RECEIPTS = os.path.join(HERE, "..", "..", "bench", "receipts")


def parity():
    out = {}
    for name in ("bkc", "parquet"):
        with open(f"{RECEIPTS}/integration-parity-{name}.json") as f:
            out[name] = json.load(f)["totals"]
    return out


def engines(q, src, db, base):
    files = sorted(glob.glob(f"{src}/*.parquet"))
    pq = f"read_parquet('{src}/*.parquet')"
    duck = [DUCKDB, "-no-agent", "-csv", "-nullvalue", "\\N"]
    e = {
        "blood main 74f441d serial": (1, [base, q, src, "--timing"], files, "kernel"),
        "blood serial": (1, [BLOOD_KERNEL, q, src, "--timing"], files, "kernel"),
        "blood t1": (1, [BLOOD_KERNEL, q, src, "--threads", "1", "--timing"], files, "kernel"),
        "blood t8": (8, [BLOOD_KERNEL, q, src, "--threads", "8", "--timing"], files, "kernel"),
    }
    for n in (1, 8):
        e[f"duckdb parquet t{n}"] = (n, duck + ["-c", f"set threads={n}; {sql(q, pq)}"], files, "duckdb")
    for n in (1, 8):
        e[f"duckdb native t{n}"] = (n, duck + [db, "-readonly", "-c", f"set threads={n}; {sql(q, 'lineitem')}"],
                                    [db], "duckdb")
    return e


def table(res):
    h, c = res["host"], res["correctness"]
    out = ["Correctness first (passed/cases, serial and 1, 4, 8 threads byte-identical):"]
    for name, totals in c.items():
        out.append(f"  {name}: " + ", ".join(f"{k} {v['passed']}/{v['cases']}" for k, v in totals.items()
                                             if isinstance(v, dict)) if name == "parquet" else
                   f"  {name}: DuckDB differential {totals['duckdb_passed']}/{totals['duckdb_cases']}, fuzz "
                   f"{totals['fuzz_passed']}/{totals['fuzz_cases']}, damaged {totals['damaged_passed']}/{totals['damaged_cases']}")
    out.append(f"TPC-H SF{res['sf']}, n={res['runs']}, {h['cpu']} {h['arch']}, {h['logical_cpus']} CPUs "
               f"{h['performance_levels']}, {h['memory_gib']} GiB, {h['os']}, load "
               f"{res['load_before'][0]:.1f} before, {res['load_after'][0]:.1f} after")
    out.append(f"{h['blood']}; DuckDB {h['duckdb']}")
    for q, r in res["queries"].items():
        out.append(f"\n{q.upper()}")
        out.append(f"{'engine':27} {'thr':>3} {'cold ms med (min-max)':>23} {'warm ms med (min-max)':>23} "
                   f"{'RSS MiB':>8} {'load':>6} {'kernel':>6}  wrong")
        for name, e in r["engines"].items():
            f = lambda s: f"{s['median']:.0f} ({s['min']:.0f}-{s['max']:.0f})"
            part = lambda k: f"{e[k]['median']:.0f}" if k in e else "-"
            out.append(f"{name:27} {e['threads']:>3} {f(e['cold_ms']):>23} {f(e['warm_ms']):>23} "
                       f"{e['peak_rss_mib']:>8.0f} {part('load_ms'):>6} {part('kernel_ms'):>6}  "
                       f"{e['differs']}/{2 * res['runs']}")
        worst = max(e["cold_resident_max"] for e in r["engines"].values())
        out.append(f"cold runs: at most {worst:.1%} of input pages resident after eviction")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--sf", type=int, default=10)
    ap.add_argument("--runs", type=int, default=10)
    a = ap.parse_args()
    src = f"{bench.TPCH}/sf{a.sf}/lineitem"
    out = f"{bench.DATA}/sf{a.sf}"
    os.makedirs(out, exist_ok=True)
    db = f"{out}/lineitem.duckdb"
    if not os.path.exists(db):
        r = run([DUCKDB, "-no-agent", db, "-c",
                 f"create table lineitem as select {','.join(LINEITEM)} from read_parquet('{src}/*.parquet')"])
        assert r.returncode == 0, r.stderr
    res = {"sf": a.sf, "runs": a.runs, "host": host(), "load_before": os.getloadavg(), "correctness": parity(),
           "inputs_sha256": {os.path.basename(f): sha256(f) for f in sorted(glob.glob(f"{src}/*.parquet"))},
           "binaries_sha256": {"blood": sha256(BLOOD_KERNEL), "base": sha256(a.base), "duckdb": sha256(DUCKDB)},
           "queries": {}}
    for q in ("q6", "q1"):
        e = engines(q, src, db, a.base)
        ref = canonical(bench.timed(e["duckdb parquet t1"][1])[2], KINDS[q], "duckdb")
        rec = {n: {"threads": t, "cold": [], "warm": [], "rss": [], "differs": 0, "timing": [], "resident": []}
               for n, (t, *_) in e.items()}
        for mode in ("cold", "warm"):
            for i in range(a.runs):
                names = list(e)
                for name in names[i % len(names):] + names[:i % len(names)]:
                    _, cmd, files, who = e[name]
                    r = rec[name]
                    if mode == "cold":
                        r["resident"].append(evict(files))
                    else:
                        bench.timed(cmd)
                    wall, rss, stdout, stderr = bench.timed(cmd)
                    r[mode].append(wall * 1000)
                    r["rss"].append(rss)
                    if canonical(stdout, KINDS[q], who) != ref:
                        r["differs"] += 1
                    if mode == "warm" and "kernel_ns" in stderr:
                        r["timing"].append(bench.fields(stderr))
        for r in rec.values():
            r["cold_ms"], r["warm_ms"] = bench.stats(r.pop("cold")), bench.stats(r.pop("warm"))
            r["peak_rss_mib"] = max(r.pop("rss")) / (1 << 20)
            r["cold_resident_max"] = max(r.pop("resident"))
            t = r.pop("timing")
            if t:
                r["load_ms"] = bench.stats([x["load_ns"] / 1e6 for x in t])
                r["kernel_ms"] = bench.stats([x["kernel_ns"] / 1e6 for x in t])
                # Blood counts the calling thread only; worker allocations are not visible.
                r["heap_allocs_calling_thread"] = t[0].get("total_allocs", t[0]["kernel_allocs"])
                r["kernel_allocs_calling_thread"] = t[0]["kernel_allocs"]
        res["queries"][q] = {"reference_rows": ref,
                             "answer_sha256": hashlib.sha256("\n".join(ref).encode()).hexdigest(), "engines": rec}
    res["load_after"] = os.getloadavg()
    with open(f"{RECEIPTS}/integration-sf{a.sf}.json", "w") as f:
        json.dump(res, f, indent=1)
        f.write("\n")
    text = table(res)
    with open(f"{RECEIPTS}/integration-sf{a.sf}.txt", "w") as f:
        f.write(text)
    print(text)


if __name__ == "__main__":
    main()
