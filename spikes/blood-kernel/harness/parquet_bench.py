#!/usr/bin/env python3
"""Q6 and Q1 with every engine reading the same .parquet files, decode included in every timing.

usage: parquet_bench.py [--sf 1 10] [--runs 10]   (writes bench/receipts/parquet-sf{N}.json and .txt)

Every timed run is a fresh process, engines taking turns. Cold: the input files are dropped from
the page cache first (posix_fadvise). Warm: after one unrecorded run. The Blood kernel over the
pre-converted M1 raw file is listed for reference only: it does not read the same input.
"""
import argparse, glob, hashlib, json, os
from common import *
from bench import TPCH, DATA, THREADS, engines, evict, timed, fields, stats, host, prepare

REPO = os.path.dirname(os.path.dirname(HERE))
OUT = os.path.join(REPO, "bench", "receipts")
REFERENCE = "ref: blood raw file (M1)"


def pick(q, src, out, db):
    e = engines(q, src, out, db)
    files = sorted(glob.glob(f"{src}/*.parquet"))

    def kern(o):
        return canonical(o, KINDS[q], "kernel")

    chosen = {"blood parquet": (1, [BLOOD_KERNEL, q, src, "--timing"], files, kern)}
    for n in (1, THREADS):
        chosen[f"duckdb parquet t{n}"] = e[f"duckdb parquet t{n}"]
        if os.path.exists(BURRMILL):
            chosen[f"burrmill parquet t{n}"] = e[f"burrmill parquet t{n}"]
    chosen[REFERENCE] = e["blood kernel"]
    return chosen


def bench(sf, runs, parity):
    src, out, db, _ = prepare(sf)
    res = {"sf": sf, "runs": runs, "host": host(), "arch": os.uname().machine,
           "load_before": os.getloadavg(), "parity": parity, "queries": {},
           "inputs": {os.path.basename(f): os.path.getsize(f) for f in sorted(glob.glob(f"{src}/*.parquet"))},
           "git_head": run(["git", "-C", HERE, "rev-parse", "HEAD"]).stdout.strip()}
    res["host"]["burrmill_commit"] = os.environ.get("BURRMILL_COMMIT", "not recorded")
    for q in ("q6", "q1"):
        e = pick(q, src, out, db)
        ref = e["duckdb parquet t1"][3](timed(e["duckdb parquet t1"][1])[2])
        rec = {n: {"threads": v[0], "cold": [], "warm": [], "rss_kib": [], "differs": 0, "timing": []}
               for n, v in e.items()}
        loads = []
        for mode in ("cold", "warm"):
            if mode == "warm":
                for name in e:
                    timed(e[name][1])
            for i in range(runs):
                names = list(e)
                loads.append(os.getloadavg()[0])
                for name in names[i % len(names):] + names[:i % len(names)]:
                    _, cmd, files, parse = e[name]
                    if mode == "cold":
                        evict(files)
                    wall, rss, stdout, stderr = timed(cmd)
                    r = rec[name]
                    r[mode].append(wall * 1000)
                    r["rss_kib"].append(rss)
                    r["differs"] += parse(stdout) != ref
                    if "kernel_ns" in stderr:
                        r["timing"].append(dict(fields(stderr), mode=mode))
        for r in rec.values():
            r["cold_ms"], r["warm_ms"] = stats(r.pop("cold")), stats(r.pop("warm"))
            r["peak_rss_mib"] = max(r.pop("rss_kib")) / 1024
            t = [x for x in r.pop("timing") if x["mode"] == "warm"]
            if t:
                r["load_ms"] = stats([x["load_ns"] / 1e6 for x in t])
                r["kernel_ms"] = stats([x["kernel_ns"] / 1e6 for x in t])
                r["total_allocs"] = t[0]["total_allocs"]
                r["kernel_allocs"] = t[0]["kernel_allocs"]
        res["queries"][q] = {"reference_rows": ref, "sha256": hashlib.sha256("\n".join(ref).encode()).hexdigest(),
                             "load_1m_per_round": loads, "engines": rec}
    res["load_after"] = os.getloadavg()
    return res


def report(res):
    t = res["parity"]["totals"]
    h = res["host"]

    def c(k):
        return f"{t[k]['passed']}/{t[k]['cases']}"

    out = ["Correctness first (Parquet input, DuckDB differential):",
           f"  M1 cases {c('m1_cases_from_parquet')}, layouts and pruning {c('layout_and_pruning')}, "
           f"property/fuzz {c('fuzz_from_parquet')}",
           f"  damaged: refused {c('damaged_refused')}, no trap or hang {c('damaged_no_trap')}", "",
           f"TPC-H SF{res['sf']} lineitem Parquet, {res['runs']} runs each, {h['cpu']} ({res['arch']}), "
           f"{h['cpus_usable']} CPUs visible, load {res['load_before'][0]:.1f} before, "
           f"{res['load_after'][0]:.1f} after"]
    for q, r in res["queries"].items():
        out.append(f"\n{q.upper()}  answer sha256 {r['sha256'][:16]}")
        out.append(f"{'engine':26} {'thr':>3} {'cold ms med (min-max)':>24} {'warm ms med (min-max)':>24} "
                   f"{'RSS MiB':>8}  runs differing")
        for name, e in r["engines"].items():
            def f(s):
                return f"{s['median']:.0f} ({s['min']:.0f}-{s['max']:.0f})"
            out.append(f"{name:26} {e['threads']:>3} {f(e['cold_ms']):>24} {f(e['warm_ms']):>24} "
                       f"{e['peak_rss_mib']:>8.0f}  {e['differs']}")
        for name in ("blood parquet", REFERENCE):
            e = r["engines"][name]
            out.append(f"  {name}, warm medians: load+decode {e['load_ms']['median']:.0f} ms, kernel "
                       f"{e['kernel_ms']['median']:.0f} ms, heap allocations {e['total_allocs']} "
                       f"({e['kernel_allocs']} in the kernel)")
        out.append("  heap allocations not measured for DuckDB and burrmill")
    return "\n".join(out) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sf", type=int, nargs="+", default=[1, 10])
    ap.add_argument("--runs", type=int, default=10)
    a = ap.parse_args()
    parity = json.load(open(os.path.join(HERE, "receipts", "parity-parquet.json")))
    os.makedirs(OUT, exist_ok=True)
    for sf in a.sf:
        res = bench(sf, a.runs, parity)
        with open(os.path.join(OUT, f"parquet-sf{sf}.json"), "w") as f:
            json.dump(res, f, indent=1)
        text = report(res)
        with open(os.path.join(OUT, f"parquet-sf{sf}.txt"), "w") as f:
            f.write(text)
        print(text, flush=True)


if __name__ == "__main__":
    main()
