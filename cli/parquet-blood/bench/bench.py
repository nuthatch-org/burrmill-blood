#!/usr/bin/env python3
"""Head-to-head timings of parquet-blood, DuckDB and PyArrow on the same files.

Each run is one whole process, so startup is included. Peak RSS comes from wait4. A cold run is
data-cold only: the input's pages are dropped from the page cache (msync MS_INVALIDATE, checked
with mincore); executables and libraries stay cached. Outputs are compared before anything is timed.
"""
import argparse, ctypes, datetime, decimal, hashlib, json, os, platform, shutil, statistics, subprocess, sys, time

import duckdb
import pyarrow

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = {"PATH": "/usr/bin:/bin", "HOME": os.environ["HOME"], "LANG": "en_US.UTF-8"}

libc = ctypes.CDLL(None, use_errno=True)
libc.mmap.restype = ctypes.c_void_p
libc.mmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_long]
libc.msync.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_int]
libc.munmap.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
libc.mincore.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_void_p]


def evict(path):
    """Drops the file from the page cache and returns the fraction still resident."""
    size = os.path.getsize(path)
    fd = os.open(path, os.O_RDONLY)
    at = libc.mmap(None, size, 1, 1, fd, 0)
    assert at != ctypes.c_void_p(-1).value, "mmap"
    assert libc.msync(at, size, 2) == 0, "msync"
    pages = (size + os.sysconf("SC_PAGE_SIZE") - 1) // os.sysconf("SC_PAGE_SIZE")
    vec = ctypes.create_string_buffer(pages)
    assert libc.mincore(at, size, vec) == 0, "mincore"
    libc.munmap(at, size)
    os.close(fd)
    return sum(b & 1 for b in vec.raw) / pages


def run(argv, stdout=os.devnull, ok=(0,)):
    out = os.open(stdout, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
    err = os.open(os.devnull, os.O_WRONLY)
    start = time.perf_counter()
    pid = os.posix_spawn(argv[0], argv, ENV, file_actions=[(os.POSIX_SPAWN_DUP2, out, 1), (os.POSIX_SPAWN_DUP2, err, 2)])
    _, status, usage = os.wait4(pid, 0)
    seconds = time.perf_counter() - start
    os.close(out)
    os.close(err)
    code = os.waitstatus_to_exitcode(status)
    if code not in ok:
        sys.exit(f"exit {code}: {argv}")
    rss = usage.ru_maxrss if sys.platform == "darwin" else usage.ru_maxrss * 1024
    return seconds, rss


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while block := f.read(1 << 22):
            h.update(block)
    return h.hexdigest()


LINEITEM = {"l_orderkey": "BIGINT", "l_partkey": "BIGINT", "l_suppkey": "BIGINT", "l_linenumber": "BIGINT",
            "l_quantity": "DECIMAL(15,2)", "l_extendedprice": "DECIMAL(15,2)", "l_discount": "DECIMAL(15,2)",
            "l_tax": "DECIMAL(15,2)", "l_returnflag": "VARCHAR", "l_linestatus": "VARCHAR", "l_shipdate": "DATE",
            "l_commitdate": "DATE", "l_receiptdate": "DATE", "l_shipinstruct": "VARCHAR", "l_shipmode": "VARCHAR",
            "l_comment": "VARCHAR"}
# csv2parquet writes no decimals, so every converter is asked for doubles.
CSV_TYPES = {n: ("DOUBLE" if t.startswith("DECIMAL") else t) for n, t in LINEITEM.items()}
BLOOD_TYPES = {"BIGINT": "int64", "DOUBLE": "double", "DATE": "date", "VARCHAR": "string"}
POINT = 4999
WHERE = {"filter-point": f"l_orderkey = {POINT}", "filter-scan": "l_quantity < 2"}
AGGS = {
    "agg-count": ("count(*) as count", None, ["--count"]),
    "agg-flag": ("count(*) as count, sum(l_quantity) as sum_l_quantity, sum(l_extendedprice) as sum_l_extendedprice, "
                 "min(l_shipdate) as min_l_shipdate, max(l_shipdate) as max_l_shipdate", "l_returnflag",
                 ["--count", "--sum", "l_quantity", "--sum", "l_extendedprice", "--min", "l_shipdate", "--max",
                  "l_shipdate", "--group-by", "l_returnflag"]),
    "agg-supp": ("count(*) as count, sum(l_quantity) as sum_l_quantity", "l_suppkey",
                 ["--count", "--sum", "l_quantity", "--group-by", "l_suppkey"]),
}


class Bench:
    def __init__(self, a):
        self.a = a
        self.tmp = os.path.join(a.data, "tmp")
        os.makedirs(self.tmp, exist_ok=True)
        self.engines = {"parquet-blood": a.tool, "duckdb": None, "duckdb-1t": None, "pyarrow": None, "pyarrow-1t": None}
        if a.before:
            self.engines["parquet-blood-before"] = a.before

    def argv(self, engine, command, path, out):
        if engine.startswith("parquet-blood"):
            tool = self.engines[engine]
            if command in ("inspect", "head", "cat"):
                return [tool, command, path]
            if command in WHERE:
                return [tool, "filter", path, "--where", WHERE[command]]
            if command in AGGS:
                return [tool, "agg", path, *AGGS[command][2]]
            types = ",".join(f"{n}:{BLOOD_TYPES[t]}" for n, t in CSV_TYPES.items())
            return [tool, "csv2parquet", path, out, "--types", types, "--row-group-size", "122880"]
        if engine.startswith("pyarrow"):
            extra = [str(POINT)] if command == "filter-point" else [out] if command == "csv2parquet" else []
            return [sys.executable, "-I", os.path.join(HERE, "pyarrow_cli.py"), command, path, *extra,
                    "st" if engine.endswith("1t") else "mt"]
        src = f"'{path}'"
        stdout = "to '/dev/stdout' (format json)"
        if command == "inspect":
            sql = f"copy (select * from parquet_schema({src})) {stdout}; copy (select * from parquet_metadata({src})) {stdout}"
        elif command == "head":
            sql = f"copy (select * from {src} limit 10) {stdout}"
        elif command == "cat":
            sql = f"copy (select * from {src}) {stdout}"
        elif command in WHERE:
            sql = f"copy (select * from {src} where {WHERE[command]}) {stdout}"
        elif command in AGGS:
            select, key, _ = AGGS[command]
            sql = f"copy (select {key + ', ' if key else ''}{select} from {src}{' group by ' + key if key else ''}) {stdout}"
        else:
            cols = ", ".join(f"'{n}': '{t}'" for n, t in CSV_TYPES.items())
            sql = (f"copy (select * from read_csv({src}, header=true, columns={{{cols}}})) to '{out}' "
                   "(format parquet, compression uncompressed, row_group_size 122880, dictionary_size_limit 0)")
        threads = ["-c", "set threads=1"] if engine.endswith("1t") else []
        return [self.a.duckdb, "-init", "/dev/null", *threads, "-c", sql]

    def fingerprint(self, engine, command, path):
        """An order independent digest of what the engine produced, computed by DuckDB."""
        con = duckdb.connect()
        out = os.path.join(self.tmp, "check.out")
        pq_out = os.path.join(self.tmp, "check.parquet")
        run(self.argv(engine, command, path, pq_out), stdout=out)
        if command == "inspect":
            if engine.startswith("parquet-blood"):
                d = json.load(open(out))
                got = (d["rows"], len(d["columns"]), len(d["row_groups"]))
            elif engine.startswith("pyarrow"):
                d = json.loads(open(out).readline())
                got = (d["num_rows"], d["num_columns"], d["num_row_groups"])
            else:
                rows = [json.loads(x) for x in open(out)]
                chunks = [r for r in rows if "row_group_id" in r]
                groups = {r["row_group_id"]: r["row_group_num_rows"] for r in chunks}
                got = (sum(groups.values()), len({r["column_id"] for r in chunks}), len(groups))
        elif command in AGGS:
            def value(v):
                if isinstance(v, str) and v.replace(".", "", 1).isdigit() or isinstance(v, (int, decimal.Decimal)):
                    return str(decimal.Decimal(str(v)).normalize())
                return v
            rows = [json.loads(x, parse_float=decimal.Decimal) for x in open(out)]
            got = sorted(json.dumps({k: str(value(v)) for k, v in r.items()}, sort_keys=True) for r in rows)
        else:
            types = CSV_TYPES if command == "csv2parquet" else LINEITEM
            if command == "csv2parquet":
                source = f"read_parquet('{pq_out}')"
            else:
                cols = ", ".join(f"'{n}': '{t}'" for n, t in types.items())
                source = f"read_json('{out}', format='newline_delimited', columns={{{cols}}})"
            if os.path.getsize(pq_out if command == "csv2parquet" else out) == 0:
                got = (0, None)
            else:
                got = con.execute(f"select count(*), sum(hash({', '.join(types)})::hugeint)::varchar from {source}").fetchone()
        for f in (out, pq_out):
            if os.path.exists(f):
                os.remove(f)
        return hashlib.sha256(repr(got).encode()).hexdigest()

    def cell(self, command, label, path, reps):
        engines = list(self.engines)
        if command == "agg-count":
            engines = [e for e in engines if e != "parquet-blood-before"]
        digests = {}
        for e in engines:
            digests[e] = self.fingerprint(e, command, path)
        agree = len(set(digests.values())) == 1
        print(f"{command} {label}: outputs {'agree' if agree else 'DIFFER ' + str(digests)}", flush=True)
        if not agree and not self.a.keep_going:
            sys.exit(1)
        result = {"command": command, "dataset": label, "outputs_agree": agree, "output_digest": digests["parquet-blood"],
                  "load_before": os.getloadavg(), "engines": {}}
        out = os.path.join(self.tmp, "timed.parquet")
        for mode in ("warm", "cold"):
            samples = {e: [] for e in engines}
            resident = 0.0
            if mode == "warm":
                for e in engines:
                    if reps.get(e, self.a.n) > 1:
                        run(self.argv(e, command, path, out))
            for i in range(self.a.n):
                for e in engines:
                    if i >= reps.get(e, self.a.n):
                        continue
                    if mode == "cold":
                        resident = max(resident, evict(path))
                    samples[e].append(run(self.argv(e, command, path, out)))
                    if command == "csv2parquet":
                        result.setdefault("output_bytes", {})[e] = os.path.getsize(out)
                        os.remove(out)
            for e in engines:
                s = [x for x, _ in samples[e]]
                result["engines"].setdefault(e, {})[mode] = {
                    "n": len(s), "median_s": statistics.median(s), "min_s": min(s), "max_s": max(s),
                    "peak_rss_bytes": max(r for _, r in samples[e]), "samples_s": [round(x, 5) for x in s]}
            if mode == "cold":
                result["cold_max_resident_fraction"] = resident
        result["load_after"] = os.getloadavg()
        for e in engines:
            w, c = result["engines"][e]["warm"], result["engines"][e]["cold"]
            print(f"  {e:22} warm {w['median_s']:9.4f}s  cold {c['median_s']:9.4f}s  rss {w['peak_rss_bytes']/2**20:8.0f} MiB  n={w['n']}", flush=True)
        return result


def sh(*argv):
    return subprocess.run(argv, capture_output=True, text=True, env=ENV).stdout.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tool", required=True)
    ap.add_argument("--before", help="an unoptimised parquet-blood, timed beside the others")
    ap.add_argument("--duckdb", required=True)
    ap.add_argument("--data", required=True)
    ap.add_argument("--parity", help="output of tests/parity.py, printed before the timings")
    ap.add_argument("--receipt", required=True)
    ap.add_argument("-n", type=int, default=10)
    ap.add_argument("--only", help="comma separated datasets")
    ap.add_argument("--keep-going", action="store_true")
    a = ap.parse_args()
    a.tool, a.duckdb, a.data = (os.path.abspath(x) for x in (a.tool, a.duckdb, a.data))
    a.before = a.before and os.path.abspath(a.before)
    bench = Bench(a)

    parity = open(a.parity).read().split("  DuckDB direct scan")[0] if a.parity else "not supplied\n"
    print(parity, flush=True)
    meta = {
        "date": datetime.date.today().isoformat(),
        "host": {"cpu": sh("/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"), "logical_cpus": os.cpu_count(),
                 "memory_bytes": int(sh("/usr/sbin/sysctl", "-n", "hw.memsize")), "arch": platform.machine(),
                 "os": f"macOS {platform.mac_ver()[0]}, Darwin {platform.release()}"},
        "versions": {"parquet-blood": sh("git", "-C", HERE, "rev-parse", "HEAD"),
                     "blood": sh(os.path.expanduser("~/.blood/bin/blood"), "--version"),
                     "duckdb_cli": sh(a.duckdb, "-init", "/dev/null", "-noheader", "-list", "-c", "select version()"),
                     "pyarrow": pyarrow.__version__, "python": platform.python_version(),
                     "parquet-tools": shutil.which("parquet-tools") or "not installed"},
        "binary_bytes": {"parquet-blood": os.path.getsize(a.tool), "duckdb_cli": os.path.getsize(a.duckdb),
                         "pyarrow_package": sum(os.path.getsize(os.path.join(d, f))
                                                for d, _, fs in os.walk(os.path.dirname(pyarrow.__file__)) for f in fs)},
        "parity": parity.splitlines(),
    }

    startup = {
        "parquet-blood (usage error, no file)": ([a.tool], (2,)),
        "duckdb (select 1)": ([a.duckdb, "-init", "/dev/null", "-c", "select 1"], (0,)),
        "python (empty)": ([sys.executable, "-I", "-c", "pass"], (0,)),
        "python (import pyarrow.parquet)": ([sys.executable, "-I", "-c", "import pyarrow.parquet"], (0,)),
    }
    meta["startup"] = {}
    samples = {k: [] for k in startup}
    for i in range(a.n + 1):
        for k, (argv, ok) in startup.items():
            s = run(argv, ok=ok)
            if i:
                samples[k].append(s)
    for k, s in samples.items():
        meta["startup"][k] = {"n": len(s), "median_s": statistics.median(x for x, _ in s), "peak_rss_bytes": max(r for _, r in s)}
        print(f"startup {k:40} {meta['startup'][k]['median_s']*1000:8.2f} ms", flush=True)

    meta["datasets"] = {}
    cells = []
    wanted = a.only.split(",") if a.only else ["small", "medium", "sf1", "sf10"]
    for label in wanted:
        for ext in ("parquet", "csv"):
            path = os.path.join(a.data, f"lineitem-{label}.{ext}")
            src = f"'{path}'" if ext == "parquet" else f"read_csv('{path}')"
            meta["datasets"][f"lineitem-{label}.{ext}"] = {
                "bytes": os.path.getsize(path), "sha256": sha256(path),
                "rows": duckdb.sql(f"select count(*) from {src}").fetchall()[0][0]}
    # sf1 is for csv2parquet only, and sf10 has no csv2parquet: its CSV needs more memory than this host can spare.
    reads = ["inspect", "head", "cat", "filter-point", "filter-scan", *AGGS]
    for label in wanted:
        for command in [] if label == "sf1" else reads:
            reps = {"pyarrow": 1, "pyarrow-1t": 1} if (command, label) == ("cat", "sf10") else {}
            cells.append((command, label, os.path.join(a.data, f"lineitem-{label}.parquet"), reps))
        if label != "sf10":
            cells.append(("csv2parquet", label, os.path.join(a.data, f"lineitem-{label}.csv"), {}))
    meta["cells"] = []
    for c in cells:
        meta["cells"].append(bench.cell(*c))
        with open(a.receipt, "w") as f:
            json.dump(meta, f, indent=1)


if __name__ == "__main__":
    main()
