#!/usr/bin/env python3
"""Before and after for the Blood block kernels, one thread, on macOS. harness/bench.py is
Linux-only (posix_fadvise, /proc), so this reuses its timing and adds a macOS page eviction.

usage: llvm_opt_bench.py --before OLD_KERNEL --sf 1 10 [--runs 10]
env: DUCKDB, TPCH, BK_DATA as in harness/bench.py. Writes bench/receipts/llvm-opt-sfN.json.
"""
import argparse, ctypes, glob, hashlib, json, mmap, os, platform, sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(HERE, "harness"))
from bench import COLUMNS, DATA, fields, in_memory_duckdb, prepare, stats, timed, version
from common import BLOOD_KERNEL, BUILD, DUCKDB, KINDS, canonical, sql
from differential import headline

RECEIPTS = os.path.join(HERE, "..", "..", "bench", "receipts")
libc = ctypes.CDLL(None, use_errno=True)
libc.mmap.restype = ctypes.c_void_p
libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_longlong]
for fn in (libc.munmap, libc.msync, libc.mincore):
    fn.argtypes = None
MS_INVALIDATE, MS_SYNC = 0x2, 0x10


def evict(files):
    """msync(MS_INVALIDATE) each file, and return the share of pages still resident."""
    resident = total = 0
    for f in files:
        size = os.path.getsize(f)
        fd = os.open(f, os.O_RDONLY)
        at = libc.mmap(None, size, mmap.PROT_READ, mmap.MAP_SHARED, fd, 0)
        assert at not in (None, ctypes.c_void_p(-1).value), "mmap failed"
        p, n = ctypes.c_void_p(at), ctypes.c_size_t(size)
        assert libc.msync(p, n, MS_INVALIDATE | MS_SYNC) == 0, "msync failed"
        pages = (size + mmap.PAGESIZE - 1) // mmap.PAGESIZE
        vec = ctypes.create_string_buffer(pages)
        assert libc.mincore(p, n, vec) == 0, "mincore failed"
        resident += sum(b & 1 for b in vec.raw[:pages])
        total += pages
        libc.munmap(p, n)
        os.close(fd)
    return resident / total


def sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 22), b""):
            h.update(block)
    return h.hexdigest()


def bench(sf, runs, before):
    src, out, db, _ = prepare(sf)
    parquet = sorted(glob.glob(f"{src}/*.parquet"))
    duck = [DUCKDB, "-no-agent", "-csv", "-nullvalue", "\\N"]
    res = {"sf": sf, "runs": runs, "load_before": os.getloadavg(), "queries": {},
           "inputs": {f"parquet/{os.path.basename(f)}": sha(f) for f in parquet}}
    for q in COLUMNS:
        bkc = f"{out}/{q}.bkc"
        res["inputs"][f"{q}.bkc"] = sha(bkc)
        kern = lambda o, q=q: canonical(o, KINDS[q], "kernel")
        dk = lambda o, q=q: canonical(o, KINDS[q], "duckdb")
        e = {
            "blood before": ([before, q, bkc, "--timing"], [bkc], kern),
            "blood after": ([BLOOD_KERNEL, q, bkc, "--timing"], [bkc], kern),
            "rust twin": ([os.path.join(BUILD, "rust-kernel"), q, bkc, "--timing"], [bkc], kern),
            "duckdb parquet t1": (duck + ["-c", f"set threads=1; {sql(q, f'''read_parquet('{src}/*.parquet')''')}"],
                                  parquet, dk),
            "duckdb native t1": (duck + [db, "-readonly", "-c", f"set threads=1; {sql(q, 'lineitem')}"], [db], dk),
        }
        ref = dk(timed(e["duckdb parquet t1"][0])[2])
        rec = {n: {"cold": [], "warm": [], "rss": [], "differs": 0, "timing": [], "resident": []} for n in e}
        names = list(e)
        for mode in ("cold", "warm"):
            if mode == "warm":
                for name in names:
                    timed(e[name][0])
            for i in range(runs):
                k = i % len(names)
                for name in names[k:] + names[:k]:
                    cmd, files, parse = e[name]
                    r = rec[name]
                    if mode == "cold":
                        r["resident"].append(evict(files))
                    wall, rss, stdout, stderr = timed(cmd)
                    r[mode].append(wall * 1000)
                    r["rss"].append(rss)
                    r["differs"] += parse(stdout) != ref
                    if "kernel_ns" in stderr:
                        r["timing"].append(dict(fields(stderr), mode=mode))
        for name, r in rec.items():
            r["cold_ms"], r["warm_ms"] = stats(r.pop("cold")), stats(r.pop("warm"))
            # ru_maxrss is bytes on macOS.
            r["peak_rss_mib"] = max(r.pop("rss")) / 2**20
            resident = r.pop("resident")
            r["max_resident_after_evict"] = max(resident)
            t = [x for x in r.pop("timing") if x["mode"] == "warm"]
            if t:
                r["kernel_ms"] = stats([x["kernel_ns"] / 1e6 for x in t])
                r["load_ms"] = stats([x["load_ns"] / 1e6 for x in t])
                for key in ("kernel_allocs", "kernel_alloc_bytes", "total_allocs"):
                    r[key] = t[0][key]
        res["queries"][q] = {"sha256": hashlib.sha256("\n".join(ref).encode()).hexdigest(), "engines": rec,
                             "duckdb_in_memory_ms": in_memory_duckdb(q, src, runs)}
    res["load_after"] = os.getloadavg()
    return res


def report(res, parity):
    out = [headline(parity["totals"]),
           f"SF{res['sf']}, {res['runs']} runs, 1 thread, load {res['load_before'][0]:.1f} -> {res['load_after'][0]:.1f}"]
    for q, r in res["queries"].items():
        out.append(f"{q.upper()} answer {r['sha256'][:16]}")
        out.append(f"  {'engine':18} {'cold med (min-max) ms':>24} {'warm med (min-max) ms':>24} "
                   f"{'kernel':>7} {'load':>7} {'RSS MiB':>8} wrong")
        for name, e in r["engines"].items():
            f = lambda s: f"{s['median']:.0f} ({s['min']:.0f}-{s['max']:.0f})"
            k = f"{e['kernel_ms']['median']:.1f}" if "kernel_ms" in e else "-"
            load = f"{e['load_ms']['median']:.0f}" if "load_ms" in e else "-"
            out.append(f"  {name:18} {f(e['cold_ms']):>24} {f(e['warm_ms']):>24} {k:>7} {load:>7} "
                       f"{e['peak_rss_mib']:>8.0f} {e['differs']}")
        m = r["duckdb_in_memory_ms"]
        out.append(f"  duckdb in-memory table, query only: {m['median']:.0f} ms ({m['min']:.0f}-{m['max']:.0f})")
    return "\n".join(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", required=True)
    ap.add_argument("--sf", type=int, nargs="+", default=[1, 10])
    ap.add_argument("--runs", type=int, default=10)
    a = ap.parse_args()
    parity = json.load(open(os.path.join(RECEIPTS, "llvm-opt-parity.json")))
    sysctl = lambda k: version(["sysctl", "-n", k])
    host = {"cpu": sysctl("machdep.cpu.brand_string"), "arch": platform.machine(), "cpus": os.cpu_count(),
            "memory_gib": int(sysctl("hw.memsize")) // 2**30, "os": f"macOS {platform.mac_ver()[0]}",
            "rustc": version(["rustc", "--version"]), "duckdb": version([DUCKDB, "-no-agent", "--version"]),
            "blood": version([os.path.expanduser("~/.blood/bin/blood"), "--version"]),
            "before_commit": "93e2a75", "before_sha256": sha(a.before), "after_sha256": sha(BLOOD_KERNEL)}
    for sf in a.sf:
        res = bench(sf, a.runs, a.before)
        res = {"host": host, "parity": parity["totals"], **res}
        with open(os.path.join(RECEIPTS, f"llvm-opt-sf{sf}.json"), "w") as f:
            json.dump(res, f, indent=1)
            f.write("\n")
        print(report(res, parity), flush=True)


if __name__ == "__main__":
    main()
