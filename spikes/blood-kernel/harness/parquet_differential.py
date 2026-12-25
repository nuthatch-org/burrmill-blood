#!/usr/bin/env python3
"""The Blood Parquet reader against DuckDB on the same files, plus damaged Parquet.

The M1 cases of differential.py are reused as they are, but the Blood kernel reads the Parquet
file DuckDB wrote instead of a converted BKC1 file. Layout variants (codec, page size,
dictionary fallback, many and empty row groups, several files) come on top.

usage: parquet_differential.py [--fuzz N] [--seed S] [--flips N] [--out receipts/parity-parquet.json]
"""
import argparse, json, os, random, shutil, subprocess, sys, tempfile, time
from common import *
from differential import (Case, CATEGORIES, fixed_cases, random_case, lineitem, keyed, small_i, small_f,
                          STRINGS, FLOATS, INTS)

VARIANT = os.path.join(BUILD, "bkc-parquet-variant")
# codec, rows per page, rows per group, dictionary bytes (0 = off), empty groups first
LAYOUTS = {
    "none, one page": ("none", 10**9, 10**6, 10**6, 0),
    "snappy, 7 row pages": ("snappy", 7, 10**6, 10**6, 0),
    "zstd, 100 row pages": ("zstd", 100, 10**6, 10**6, 0),
    "snappy, dictionary off": ("snappy", 333, 10**6, 0, 0),
    "zstd, dictionary falls back": ("zstd", 64, 10**6, 64, 0),
    "snappy, 50 row groups": ("snappy", 20, 50, 10**6, 0),
    "snappy, empty row groups": ("snappy", 100, 1000, 10**6, 3),
}


def compare(c, duck_csv, k):
    """None when the kernel's answer is DuckDB's, or both refused."""
    if not os.path.exists(duck_csv):
        if k.returncode == 2 and k.stderr.startswith("error:") and not k.stdout:
            return None
        return f"DuckDB errored, kernel exit {k.returncode}: {k.stdout[:200]}"
    if k.returncode != 0:
        return f"kernel exit {k.returncode}: {k.stderr[:300]}"
    want = canonical(open(duck_csv, newline="").read(), c.kinds(), "duckdb")
    got = canonical(k.stdout, c.kinds(), "kernel")
    return None if want == got else f"mismatch\n duckdb {want[:6]}\n kernel {got[:6]}"


def check_batch(cases, work, layouts, tally, failures):
    """`layouts` is None for DuckDB's own files, else one layout name per case."""
    script = ["set threads=1;"]
    for i, c in enumerate(cases):
        script.append(c.create())
        script.append(f"copy t to '{work}/{i}.src.parquet' (format parquet);")
    d = duckdb_script("\n".join(script) + "\n")
    script = ["set threads=1;"]
    for i, c in enumerate(cases):
        src, p = f"{work}/{i}.src.parquet", f"{work}/{i}.parquet"
        if not os.path.exists(src):
            continue
        if layouts is None:
            os.rename(src, p)
        else:
            codec, page, group, dict_bytes, empty = LAYOUTS[layouts[i]]
            r = run([VARIANT, src, p, codec, str(page), str(group), str(dict_bytes), str(empty)])
            if r.returncode != 0:
                failures.append({"case": c.name, "error": "fixture writer: " + r.stderr[:300]})
                continue
        q = sql(c.query, f"read_parquet('{p}')", "duckdb", c.val, c.key, c.vty(), c.kty())
        script.append(f"copy ({q}) to '{work}/{i}.duck.csv' (header, delimiter ',', nullstr '\\N');")
    duckdb_script("\n".join(script) + "\n")
    for i, c in enumerate(cases):
        group = layouts[i] if layouts else (str(c.cat) if c.cat != "fuzz" else "fuzz")
        t = tally.setdefault(group, {"cases": 0, "passed": 0, "both_error": 0})
        t["cases"] += 1
        p, csv_path = f"{work}/{i}.parquet", f"{work}/{i}.duck.csv"
        try:
            if not os.path.exists(p):
                raise RuntimeError("no fixture: " + d.stderr[:500])
            why = compare(c, csv_path, kernel(c.query, p, c.val, c.key))
            if why:
                raise RuntimeError(why)
            t["both_error"] += not os.path.exists(csv_path)
            t["passed"] += 1
        except Exception as e:  # noqa: BLE001 - every failure is recorded, none is skipped
            failures.append({"case": c.name, "group": group, "error": str(e)[:900]})
    for f in os.listdir(work):
        os.remove(os.path.join(work, f))


def pruning_cases(rng, work, tally, failures):
    """Sorted columns in many row groups, so statistics really do rule groups out, over boundary
    dates and discounts; and one table split across several files."""
    t = tally.setdefault("row-group pruning and multi-file", {"cases": 0, "passed": 0, "both_error": 0})
    ship = ["1993-12-30", "1993-12-31", "1994-01-01", "1994-12-31", "1995-01-01", "1998-09-02", "1998-09-03",
            "1999-01-01"]
    for n in (400, 3000):
        for by in ("l_shipdate", "l_discount", "l_quantity"):
            for nulls in (0.0, 0.2):
                for q in ("q6", "q1"):
                    c = Case(0, f"sorted by {by} n={n} nulls={nulls} {q}", q, lineitem(rng, n, nulls=nulls, ship=ship))
                    src, p, out = f"{work}/s.parquet", f"{work}/p.parquet", f"{work}/d.csv"
                    duckdb_script(c.create() + f"\ncopy (select * from t order by {by} nulls first) to '{src}' (format parquet);\n")
                    run([VARIANT, src, p, "snappy", "20", "50", "1000000", "0"])
                    duckdb_script(f"copy ({sql(q, f'read_parquet({chr(39)}{p}{chr(39)})')}) to '{out}' "
                                  "(header, delimiter ',', nullstr '\\N');\n")
                    t["cases"] += 1
                    why = compare(c, out, kernel(q, p))
                    if why:
                        failures.append({"case": c.name, "group": "pruning", "error": why[:900]})
                    else:
                        t["passed"] += 1
                    # The same rows as a directory of three files.
                    d = f"{work}/dir"
                    os.makedirs(d)
                    script = c.create()
                    for part in range(3):
                        script += f"\ncopy (select * from t where rowid % 3 = {part}) to '{d}/{part}.parquet' (format parquet);"
                    duckdb_script(script + f"\ncopy ({sql(q, f'read_parquet({chr(39)}{d}/*.parquet{chr(39)})')}) to "
                                  f"'{out}.dir' (header, delimiter ',', nullstr '\\N');\n")
                    t["cases"] += 1
                    why = compare(c, out + ".dir", kernel(q, d))
                    if why:
                        failures.append({"case": c.name, "group": "multi-file", "error": why[:900]})
                    else:
                        t["passed"] += 1
                    shutil.rmtree(d)
                    for f in os.listdir(work):
                        os.remove(os.path.join(work, f))


def damaged(rng, work, tally, failures, flips):
    """Structural damage must exit 2 with a message and no output. Parquet carries no checksum
    here, so a flipped bit may still decode: then exit 0 is allowed, a trap or a hang is not."""
    cols = {"k": ("str", ["a", None, "bb", "ccc"] * 200), "v": ("i64", [1, 2, None, 4] * 200)}
    li = lineitem(rng, 800, nulls=0.1)
    files = []
    for codec in ("none", "snappy", "zstd"):
        for name, c in (("agg", Case(6, "d", "agg", cols, "v", "k")), ("q6", Case(6, "d", "q6", li)),
                        ("q1", Case(6, "d", "q1", li))):
            src, p = f"{work}/{name}.src.parquet", f"{work}/{name}.{codec}.parquet"
            duckdb_script(c.create() + f"\ncopy t to '{src}' (format parquet);\n")
            run([VARIANT, src, p, codec, "100", "300", "1000000", "0"])
            files.append((c, codec, open(p, "rb").read()))
    refused = tally.setdefault("must refuse", {"cases": 0, "passed": 0})
    survive = tally.setdefault("must not trap or hang", {"cases": 0, "passed": 0, "refused": 0})
    path = f"{work}/bad.parquet"

    def attempt(c, data):
        with open(path, "wb") as f:
            f.write(data)
        try:
            cmd = [BLOOD_KERNEL, c.query, path] + ([c.val, c.key] if c.query == "agg" else [])
            k = subprocess.run(cmd, capture_output=True, timeout=60)
        except subprocess.TimeoutExpired:
            return "timeout", b"", b""
        return k.returncode, k.stdout, k.stderr

    def clean(code, out, err):
        return code == 2 and err.startswith(b"error:") and not out

    def must_refuse(c, data, label):
        code, out, err = attempt(c, data)
        refused["cases"] += 1
        if clean(code, out, err):
            refused["passed"] += 1
        else:
            failures.append({"case": label, "group": "must refuse", "error": f"exit {code}: {err[:200]!r}"})

    def must_survive(c, data, label):
        code, out, err = attempt(c, data)
        survive["cases"] += 1
        if code == 0 or clean(code, out, err):
            survive["passed"] += 1
            survive["refused"] += code == 2
        else:
            failures.append({"case": label, "group": "must not trap", "error": f"exit {code}: {err[:200]!r}"})
            shutil.copy(path, f"/tmp/bk-trap-{len(failures)}.parquet")

    for c, codec, good in files:
        tag = f"{c.query} {codec}"
        if attempt(c, good)[0] != 0:
            raise RuntimeError(f"undamaged {tag} file rejected")
        n = len(good)
        meta = int.from_bytes(good[-8:-4], "little")
        for at in sorted({0, 1, 3, 4, 7, 8, 11, 12, n // 2, n - 9, n - 8, n - 5, n - 4, n - 1}
                         | {rng.randrange(n) for _ in range(30)}):
            must_refuse(c, good[:at], f"{tag} truncated at {at}")
        must_refuse(c, b"PAR2" + good[4:], f"{tag} bad head magic")
        must_refuse(c, good[:-4] + b"PARE", f"{tag} bad tail magic")
        must_refuse(c, good + b"\0", f"{tag} trailing byte")
        for bad_len in (0, 1, 7, meta - 1, meta // 2, n - 11, n, 2**31, 2**32 - 1):
            must_refuse(c, good[:-8] + bad_len.to_bytes(4, "little") + good[-4:], f"{tag} metadata length {bad_len}")
        must_refuse(c, bytes(rng.randrange(256) for _ in range(512)), f"{tag} random bytes")
        must_refuse(c, b"PAR1" + bytes(rng.randrange(256) for _ in range(512)) + (500).to_bytes(4, "little") + b"PAR1",
                    f"{tag} random footer")
        foot = n - 8 - meta
        for i in range(flips):
            x = bytearray(good)
            # A third each: page headers and data, the footer, and runs of 0xff or zero.
            if i % 3 == 0:
                at = rng.randrange(4, foot)
                x[at] ^= 1 << rng.randrange(8)
            elif i % 3 == 1:
                at = rng.randrange(foot, n - 8)
                x[at] = rng.randrange(256)
            else:
                at = rng.randrange(4, n - 8)
                run_len = min(rng.randrange(1, 12), n - 8 - at)
                x[at:at + run_len] = bytes([rng.choice([0, 255])]) * run_len
            must_survive(c, bytes(x), f"{tag} damage {i} at {at}")
    c = files[1][0]
    for codec in ("gzip", "lz4_raw"):
        duckdb_script(c.create() + f"\ncopy t to '{path}' (format parquet, compression {codec});\n")
        k = kernel("q6", path)
        refused["cases"] += 1
        refused["passed"] += k.returncode == 2 and k.stderr.startswith("error:") and not k.stdout
    empty = f"{work}/empty-dir"
    os.makedirs(empty)
    for target in (f"{work}/does-not-exist.parquet", empty):
        k = kernel("q6", target)
        refused["cases"] += 1
        refused["passed"] += k.returncode == 2 and k.stderr.startswith("error:") and not k.stdout
    os.rmdir(empty)
    for f in os.listdir(work):
        os.remove(os.path.join(work, f))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fuzz", type=int, default=10000)
    ap.add_argument("--seed", type=int, default=20261224)
    ap.add_argument("--flips", type=int, default=600)
    ap.add_argument("--out", default=os.path.join(HERE, "receipts", "parity-parquet.json"))
    a = ap.parse_args()
    started = time.time()
    work = tempfile.mkdtemp(prefix="bkpq-")
    tally, failures = {}, []
    rng = random.Random(a.seed)
    cases = fixed_cases(rng)
    for at in range(0, len(cases), 25):
        check_batch(cases[at:at + 25], work, None, tally, failures)
    base = {k: v["cases"] for k, v in tally.items()}
    # Layouts: every layout over the same spread of fixed cases.
    spread = cases[::4]
    for name in LAYOUTS:
        for at in range(0, len(spread), 25):
            batch = spread[at:at + 25]
            check_batch(batch, work, [name] * len(batch), tally, failures)
    pruning_cases(rng, work, tally, failures)
    damaged(rng, work, tally, failures, a.flips)
    frng = random.Random(a.seed + 1)
    names = list(LAYOUTS)
    for at in range(0, a.fuzz, 200):
        batch = [random_case(frng, i) for i in range(at, min(at + 200, a.fuzz))]
        check_batch(batch, work, None, tally, failures)
    shutil.rmtree(work)

    def add(keys):
        return sum(tally[k]["passed"] for k in keys if k in tally), sum(tally[k]["cases"] for k in keys if k in tally)

    totals = {
        "m1_cases_from_parquet": add(base), "layout_and_pruning": add(list(LAYOUTS) + ["row-group pruning and multi-file"]),
        "fuzz_from_parquet": add(["fuzz"]), "damaged_refused": add(["must refuse"]),
        "damaged_no_trap": add(["must not trap or hang"]),
    }
    receipt = {"seed": a.seed, "fuzz_seed": a.seed + 1, "damage_per_file": a.flips,
               "layouts": {k: list(v) for k, v in LAYOUTS.items()},
               "categories": {(CATEGORIES[int(k)] if k.isdigit() else k): v for k, v in tally.items()},
               "totals": {k: {"passed": p, "cases": n} for k, (p, n) in totals.items()},
               "failures": failures[:60], "seconds": round(time.time() - started, 1)}
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w") as f:
        json.dump(receipt, f, indent=1)
        f.write("\n")
    for k, v in receipt["categories"].items():
        print(f"{k}: {v}")
    print("; ".join(f"{k} {p}/{n}" for k, (p, n) in totals.items()))
    for x in failures[:10]:
        print("FAIL", x.get("group"), x["case"], x["error"][:400], file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
