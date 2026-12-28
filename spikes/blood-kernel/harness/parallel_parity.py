#!/usr/bin/env python3
"""The M1 differential, fuzz and damaged-input suite run through `--threads N --morsel M`.

Every kernel call also runs the serial kernel, and exit code, stdout and stderr must be equal
byte for byte: the suite's canonical form sorts rows, so it alone would forgive a wrong order.

usage: parallel_parity.py [--config THREADS:MORSEL ...] [--fuzz N] [--out FILE]
"""
import argparse, json, os, platform, random, sys, tempfile

import common, differential

REPEATS = 100


def run_config(threads, morsel, fuzz):
    seen = {"calls": 0, "parquet_calls": 0, "identical": 0, "differences": []}

    def both(query, bkc, val=None, key=None):
        # The differential suite keeps the original Parquet beside each converted BKC1.
        parquet = os.path.splitext(bkc)[0] + ".parquet"
        if bkc.endswith(".bkc") and os.path.isfile(parquet):
            compare(query, parquet, val, key)
            seen["parquet_calls"] += 1
        return compare(query, bkc, val, key)

    def compare(query, path, val, key):
        serial = common.kernel(query, path, val, key)
        cmd = [common.BLOOD_KERNEL, query, path]
        if query == "agg":
            cmd += [val] + ([key] if key else [])
        par = common.run(cmd + ["--threads", str(threads), "--morsel", str(morsel)])
        seen["calls"] += 1
        same = (serial.returncode, serial.stdout, serial.stderr) == (par.returncode, par.stdout, par.stderr)
        seen["identical"] += same
        if not same and len(seen["differences"]) < 10:
            seen["differences"].append({"query": query, "input": os.path.basename(path),
                                        "serial": [serial.returncode, serial.stderr[:200]],
                                        "parallel": [par.returncode, par.stderr[:200]]})
        return par

    differential.kernel = both
    fd, receipt = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    sys.argv = ["differential.py", "--no-burrmill", "--fuzz", str(fuzz), "--out", receipt]
    failed = differential.main()
    with open(receipt) as f:
        suite = json.load(f)
    os.remove(receipt)
    ok = not failed and seen["parquet_calls"] > 0 and seen["identical"] == seen["calls"]
    print(f"threads={threads} morsel={morsel}: byte-identical to serial {seen['identical']}/{seen['calls']}", flush=True)
    return {"threads": threads, "morsel": morsel, "ok": ok, "totals": suite["totals"],
            "failures": suite["failures"][:10], "identical_to_serial": seen}


def scheduling(threads):
    """One many-morsel input run repeatedly: a grouped result and two kinds of overflow."""
    rng = random.Random(7)
    out = {}
    with tempfile.TemporaryDirectory() as work:
        cases = {
            "grouped": differential.Case(3, "g", "agg", differential.keyed(
                rng, 4000, lambda r: r.randrange(200), differential.small_i, "i64", knull=0.05), "v", "k"),
            "q1 overflow": differential.Case(4, "o", "q1", differential.lineitem(
                rng, 2000, extreme=True, ship=["1994-06-01"])),
        }
        for name, c in cases.items():
            p = f"{work}/c.parquet"
            common.duckdb_script(c.create() + f"\ncopy t to '{p}' (format parquet);\n")
            common.convert(p, f"{work}/c.bkc", list(c.cols), common.CHAR1 if c.query == "q1" else "-")
            cmd = [common.BLOOD_KERNEL, c.query, f"{work}/c.bkc"] + (["v", "k"] if c.query == "agg" else [])
            serial = common.run(cmd)
            want = (serial.returncode, serial.stdout, serial.stderr)
            same = 0
            for _ in range(REPEATS):
                r = common.run(cmd + ["--threads", str(threads), "--morsel", "1"])
                same += (r.returncode, r.stdout, r.stderr) == want
            out[name] = {"runs": REPEATS, "identical": same, "serial_exit": serial.returncode}
            os.remove(p)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", nargs="+", default=["1:7", "4:1", "8:7", "8:122880"])
    ap.add_argument("--fuzz", type=int, default=10000)
    ap.add_argument("--out", default=os.path.join(common.HERE, "receipts", "parallel-parity.json"))
    a = ap.parse_args()
    res = {"machine": f"{platform.system()} {platform.machine()}",
           "blood": common.run([os.path.expanduser("~/.blood/bin/blood"), "--version"]).stdout.strip(),
           "duckdb": common.run([common.DUCKDB, "-no-agent", "--version"]).stdout.strip(),
           "configs": [run_config(*map(int, c.split(":")), a.fuzz) for c in a.config],
           "scheduling": scheduling(8)}
    with open(a.out, "w") as f:
        json.dump(res, f, indent=1)
        f.write("\n")
    for name, s in res["scheduling"].items():
        print(f"scheduling {name}: {s['identical']}/{s['runs']} identical to serial")
    ok = all(c["ok"] for c in res["configs"]) and all(s["identical"] == s["runs"] for s in res["scheduling"].values())
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
