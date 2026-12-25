#!/usr/bin/env python3
"""Differential parity, property/fuzz and damaged-input tests for parquet-blood.

Oracles: DuckDB and PyArrow (versions printed and recorded). One case is one
command whose whole output must equal the oracle's, floats compared by bits.
"""
import argparse, csv, datetime, decimal, io, json, math, os, random, struct, subprocess, sys, tempfile

import duckdb
import pyarrow as pa
import pyarrow.parquet as pq

HERE = os.path.dirname(os.path.abspath(__file__))
TOOL = os.path.join(HERE, "..", "build", "parquet-blood")
SEED = 20261225

counts = {}
failures = []


def check(group, ok, what=""):
    passed, total = counts.get(group, (0, 0))
    counts[group] = (passed + bool(ok), total + 1)
    if not ok:
        failures.append(f"{group}: {what}"[:600])


def run(*args, timeout=30):
    return subprocess.run([TOOL, *args], capture_output=True, timeout=timeout)


def lines(*args):
    p = run(*args)
    if p.returncode != 0:
        return ("exit", p.returncode, p.stderr.decode(errors="replace").strip())
    return [json.loads(x) for x in p.stdout.decode().split("\n") if x]


# ---- canonical values --------------------------------------------------------

def f64(x):
    return "f64:" + struct.pack(">d", x).hex()


def f32(x):
    return "f32:" + struct.pack(">f", x).hex()


def canon(v, t):
    """A PyArrow or DuckDB value as parquet-blood prints it. `t` is the Arrow type."""
    if v is None:
        return None
    if pa.types.is_float32(t):
        return f32(v)
    if pa.types.is_floating(t):
        return f64(v)
    if pa.types.is_decimal(t):
        return format(v, "f")
    if pa.types.is_date(t):
        return v.isoformat()
    if pa.types.is_binary(t) or pa.types.is_fixed_size_binary(t):
        return "0x" + v.hex()
    return v


def arrow_rows(table):
    cols = []
    for field, col in zip(table.schema, table.columns):
        if pa.types.is_timestamp(field.type):
            cols.append(col.cast(pa.int64()).to_pylist())
        elif pa.types.is_float32(field.type) or pa.types.is_float64(field.type):
            cols.append([canon(v, field.type) for v in col.to_pylist()])
        else:
            cols.append([canon(v, field.type) for v in col.to_pylist()])
    return [dict(zip(table.column_names, r)) for r in zip(*cols)] if table.num_rows else []


def q(name):
    return '"' + name.replace('"', '""') + '"'


def source(files):
    return "read_parquet([" + ",".join("'" + f + "'" for f in files) + "])"


def duck_expr(name, t):
    if pa.types.is_timestamp(t):
        fn = {"ms": "epoch_ms", "us": "epoch_us", "ns": "epoch_ns"}[t.unit]
        return f"{fn}({q(name)})"
    return q(name)


# DuckDB prunes Parquet row groups and answers min/max from statistics that leave NaN out, so for
# NaN and signed zero its direct scan can disagree with its own answer over the same rows in a
# table. The oracle is the table; every disagreement of the direct scan is counted and printed.
direct_scan = [0, 0]
differing = []
unexplained = [0]


def oracle(con, files, sql, params):
    con.execute(f"create or replace temp table m as select * from {source(files)}")
    want = con.execute(sql.replace("@", "m"), list(params)).fetchall()
    other = con.execute(sql.replace("@", source(files)), list(params)).fetchall()
    direct_scan[1] += 1
    if sorted(map(repr, want)) != sorted(map(repr, other)):
        direct_scan[0] += 1
        differing.append(f"{sql[:120]} {params}")
        floats = [n for n, t, *_ in con.execute("describe m").fetchall() if t in ("FLOAT", "DOUBLE")]
        odd = " or ".join(f"isnan({q(n)}) or ({q(n)} = 0 and signbit({q(n)}))" for n in floats) or "false"
        unexplained[0] += con.execute(f"select count(*) from m where {odd}").fetchall()[0][0] == 0
    return want


def duck_rows(con, files, schema, where="", params=()):
    select = ",".join(duck_expr(f.name, f.type) for f in schema)
    rows = oracle(con, files, f"select {select} from @ {where}", params)
    return [{f.name: canon(v, f.type) for f, v in zip(schema, r)} for r in rows]


# ---- data --------------------------------------------------------------------

STRINGS = ["", "a", "b", "ab", "zz", " ", "a b", "a,b", 'q"uote', "back\\slash", "line\nbreak", "tab\t",
           "\x01", "\x7f", "héllo", "日本語", "🦀", "123", "-1.5", "null", "NULL", "nan", "x" * 300]
FLOATS = [0.0, -0.0, 1.5, -1.5, math.inf, -math.inf, math.nan, 5e-324, 1.7976931348623157e308,
          -1.7976931348623157e308, 0.1, 1e16, 1.0000000000000002, 100.0, 1e-7, 123456789.125]
INTS = [0, 1, -1, 2**63 - 1, -(2**63), 2**31, -(2**31) - 1, 42]

TYPES = {
    "i64": (pa.int64(), lambda r: r.choice(INTS + [r.randrange(-50, 50)] * 8)),
    "i32": (pa.int32(), lambda r: r.choice([0, -1, 2**31 - 1, -(2**31), r.randrange(-9, 9)])),
    "i8": (pa.int8(), lambda r: r.randrange(-128, 128)),
    "u32": (pa.uint32(), lambda r: r.choice([0, 1, 2**32 - 1, 2**31, r.randrange(20)])),
    "u64": (pa.uint64(), lambda r: r.choice([0, 1, 2**64 - 1, 2**63, r.randrange(20)])),
    "f64": (pa.float64(), lambda r: r.choice(FLOATS + [r.uniform(-1e6, 1e6)] * 4)),
    "f32": (pa.float32(), lambda r: r.choice([0.0, -0.0, 1.5, math.inf, -math.inf, math.nan, 0.1, 3.4e38,
                                              r.uniform(-1e3, 1e3)])),
    "b": (pa.bool_(), lambda r: r.random() < 0.5),
    "s": (pa.string(), lambda r: r.choice(STRINGS + [str(r.randrange(10_000))] * 6)),
    "bin": (pa.binary(), lambda r: bytes(r.randrange(256) for _ in range(r.randrange(6)))),
    "d": (pa.date32(), lambda r: datetime.date.fromordinal(r.choice([1, 719163, 3652059, r.randrange(700000, 740000)]))),
    "dec": (pa.decimal128(15, 2), lambda r: decimal.Decimal(r.choice([0, 999999999999999, -999999999999999,
                                                                      r.randrange(-10000, 10000)])).scaleb(-2)),
    "dec18": (pa.decimal128(18, 4), lambda r: decimal.Decimal(r.choice([10**18 - 1, -(10**18 - 1), r.randrange(-99, 99)])).scaleb(-4)),
    "ts": (pa.timestamp("us"), lambda r: r.choice([0, -1, 1_700_000_000_000_000, r.randrange(-10**12, 10**12)])),
    "tsms": (pa.timestamp("ms"), lambda r: r.randrange(-10**10, 10**10)),
    "tsns": (pa.timestamp("ns", tz="UTC"), lambda r: r.randrange(-10**18, 10**18)),
}


def table(r, names, n, null_rate, cardinality=None):
    cols = {}
    for name in names:
        t, gen = TYPES[name]
        pool = [gen(r) for _ in range(cardinality)] if cardinality else None
        values = [None if r.random() < null_rate else (r.choice(pool) if pool else gen(r)) for _ in range(n)]
        cols[name] = pa.array(values, type=t)
    return pa.table(cols)


def write_options(r):
    return dict(
        compression=r.choice(["NONE", "snappy", "zstd"]),
        use_dictionary=r.random() < 0.6,
        data_page_version=r.choice(["1.0", "2.0"]),
        data_page_size=r.choice([64, 1024, 1 << 20]),
        dictionary_pagesize_limit=r.choice([64, 1 << 20]),
        write_page_checksum=r.random() < 0.5,
        store_decimal_as_integer=r.random() < 0.5,
        write_statistics=r.random() < 0.9,
    )


def write(path, t, row_group_size, **opts):
    # PyArrow's v2 default for some types is a DELTA or RLE encoding; only the supported ones are asked for.
    if not opts.get("use_dictionary", True):
        opts["column_encoding"] = {f.name: "RLE" if pa.types.is_boolean(f.type) and opts.get("data_page_version") == "2.0"
                                   else "PLAIN" for f in t.schema}
    pq.write_table(t, path, row_group_size=row_group_size, **opts)


# ---- predicates and aggregates ------------------------------------------------

FILTERABLE = ["i64", "i32", "i8", "u32", "u64", "f64", "f32", "b", "s", "d", "dec", "dec18", "ts", "tsms", "bin"]
CAST = {"ts": "BIGINT", "tsms": "BIGINT", "bin": "BLOB", "i64": "BIGINT", "i32": "INTEGER", "i8": "TINYINT", "u32": "UINTEGER", "u64": "UBIGINT", "f64": "DOUBLE",
        "f32": "FLOAT", "b": "BOOLEAN", "s": "VARCHAR", "d": "DATE", "dec": "DECIMAL(15,2)", "dec18": "DECIMAL(18,4)"}


def literal_of(name, v):
    if name in ("f64", "f32"):
        return repr(v)
    if name == "b":
        return "true" if v else "false"
    if name in ("dec", "dec18"):
        return format(v, "f")
    return str(v)


def sql_col(name):
    return {"ts": f"epoch_us({q(name)})", "tsms": f"epoch_ms({q(name)})"}.get(name, q(name))


def predicate(r, t):
    names = [n for n in t.column_names if n in FILTERABLE]
    name = r.choice(names)
    if r.random() < 0.12:
        op = r.choice(["is null", "is not null"])
        return f"{name} {op}", f"{q(name)} {op}", []
    column = t[name].cast(pa.int64()) if name in ("ts", "tsms") else t[name]
    present = [v for v in column.to_pylist() if v is not None]
    v = r.choice(present) if present and r.random() < 0.8 else TYPES[name][1](r)
    if name == "bin":
        # The tool takes the literal's bytes as they are, so only plain text can be asked for.
        v = r.choice(["", "a", "M", "zz"])
    lit = literal_of(name, v)
    if name == "s":
        if "\n" in lit or "\x00" in lit:
            lit, v = "a b", "a b"
        cli = f"'{lit}'"
    else:
        cli = lit
    op = r.choice(["=", "!=", "<", "<=", ">", ">="])
    return f"{name} {op} {cli}", f"{sql_col(name)} {op} cast(? as {CAST[name]})", [lit]


def filter_case(group, con, files, t, preds, what):
    args = []
    for p in preds:
        args += ["--where", p[0]]
    got = lines("filter", *files, "--float-bits", *args)
    where = "where " + " and ".join(p[1] for p in preds)
    want = duck_rows(con, files, t.schema, where, [x for p in preds for x in p[2]])
    check(group, got == want, f"{what} {[p[0] for p in preds]} got={str(got)[:200]} want={str(want)[:200]}")


SUMMABLE = ["i64", "i32", "i8", "u32", "u64", "f64", "f32", "dec", "dec18"]
ORDERABLE = [n for n in FILTERABLE if n != "bin"]


def agg_case(group, con, files, t, r, what, key="?", preds=()):
    names = t.column_names
    if key == "?":
        key = r.choice(names + [None]) if names else None
        if key in ("bin",):
            key = None
    args, selects, out = ["--count"], ["count(*)"], [("count", pa.int64())]
    for op in ("sum", "min", "max", "of"):
        pool = [n for n in names if n in (SUMMABLE if op == "sum" else ORDERABLE)]
        if not pool:
            continue
        n = r.choice(pool)
        ft = t.schema.field(n).type
        label = f"{'count' if op == 'of' else op}_{n}"
        args += [f"--{op}", n]
        if op == "of":
            selects.append(f"count({q(n)})")
            out.append((label, pa.int64()))
        elif op == "sum":
            selects.append(f"sum({q(n)})")
            if pa.types.is_floating(ft):
                out.append((label, pa.float64()))
            elif pa.types.is_decimal(ft):
                out.append((label, pa.decimal128(38, ft.scale)))
            else:
                out.append((label, "intsum"))
        else:
            selects.append(f"{op}({duck_expr(n, ft)})")
            out.append((label, pa.int64() if pa.types.is_timestamp(ft) else ft))
    if key:
        args += ["--group-by", key]
        selects.insert(0, duck_expr(key, t.schema.field(key).type))
        kt = t.schema.field(key).type
        out.insert(0, (key, pa.int64() if pa.types.is_timestamp(kt) else kt))
    for p in preds:
        args += ["--where", p[0]]
    sql = f"select {','.join(selects)} from @"
    if preds:
        sql += " where " + " and ".join(p[1] for p in preds)
    if key:
        sql += f" group by {q(key)}"
    want = []
    for row in oracle(con, files, sql, [x for p in preds for x in p[2]]):
        item = {}
        for (label, ty), v in zip(out, row):
            if ty == "intsum":
                item[label] = None if v is None else str(v)
            else:
                item[label] = canon(v, ty)
        want.append(item)
    got = lines("agg", *files, "--float-bits", *args)
    if isinstance(got, list) and key:
        dump = lambda rows: sorted(json.dumps(x, sort_keys=True) for x in rows)
        ok = dump(got) == dump(want)
        if not ok:
            what += f" ONLY-got={sorted(set(dump(got)) - set(dump(want)))[:3]} ONLY-want={sorted(set(dump(want)) - set(dump(got)))[:3]} n={len(got)}/{len(want)}"
    else:
        ok = got == want
    check(group, ok, f"{what} {args} got={str(got)[:250]} want={str(want)[:250]}")


def read_cases(con, files, tables, what, group_pa="pyarrow read", group_duck="duckdb read"):
    whole = pa.concat_tables(tables)
    got = lines("cat", *files, "--float-bits")
    check(group_pa, got == arrow_rows(whole), f"{what} got={str(got)[:250]} want={str(arrow_rows(whole))[:250]}")
    want = duck_rows(con, files, whole.schema)
    check(group_duck, got == want, f"{what} got={str(got)[:250]} want={str(want)[:250]}")


def inspect_case(path, what):
    p = run("inspect", path, "--float-bits")
    if p.returncode != 0:
        check("pyarrow metadata", False, f"{what} {p.stderr}")
        return
    got = json.loads(p.stdout)
    md = pq.read_metadata(path)
    schema = pq.read_schema(path)
    codec = {"UNCOMPRESSED": "UNCOMPRESSED", "SNAPPY": "SNAPPY", "ZSTD": "ZSTD"}
    ok = got["rows"] == md.num_rows and [c["name"] for c in got["columns"]] == schema.names
    ok = ok and [c["nullable"] for c in got["columns"]] == [f.nullable for f in schema]
    ok = ok and [c["physical"] for c in got["columns"]] == [md.schema.column(i).physical_type for i in range(md.num_columns)]
    ok = ok and len(got["row_groups"]) == md.num_row_groups
    for g in range(md.num_row_groups if ok else 0):
        rg = md.row_group(g)
        ok = ok and got["row_groups"][g]["rows"] == rg.num_rows
        for i in range(md.num_columns):
            a, b = got["row_groups"][g]["chunks"][i], rg.column(i)
            ok = ok and a["codec"] == codec[b.compression] and set(a["encodings"]) == set(b.encodings)
            ok = ok and a["compressed_size"] == b.total_compressed_size
            s = b.statistics
            ok = ok and a["nulls"] == (s.null_count if s is not None and s.has_null_count else None)
    check("pyarrow metadata", ok, f"{what} {str(got)[:300]}")


# ---- suites ------------------------------------------------------------------

def differential(tmp, con):
    r = random.Random(SEED)
    every = list(TYPES)
    n = 0

    def path():
        nonlocal n
        n += 1
        return os.path.join(tmp, f"d{n}.parquet")

    layouts = []
    for comp in ["NONE", "snappy", "zstd"]:
        for dictionary in [False, True]:
            for version in ["1.0", "2.0"]:
                layouts.append(dict(compression=comp, use_dictionary=dictionary, data_page_version=version,
                                    write_page_checksum=True))
    layouts.append(dict(data_page_size=64, write_page_checksum=True))
    layouts.append(dict(use_dictionary=True, dictionary_pagesize_limit=64))
    layouts.append(dict(store_decimal_as_integer=True))
    layouts.append(dict(write_statistics=False))
    shapes = [("empty", 0, 0.0, 10, None), ("one row", 1, 0.0, 10, None), ("one null row", 1, 1.0, 10, None),
              ("all null", 40, 1.0, 16, None), ("mixed", 500, 0.2, 100, None), ("required", 200, 0.0, 64, None),
              ("low cardinality", 3000, 0.1, 700, 5), ("high cardinality", 3000, 0.0, 1000, None)]
    for li, opts in enumerate(layouts):
        for label, rows, nulls, group, card in shapes:
            t = table(r, every, rows, nulls, card)
            if label == "required":
                t = t.cast(pa.schema([f.with_nullable(False) for f in t.schema]))
            f = path()
            write(f, t, group, **opts)
            what = f"layout {li} {label}"
            read_cases(con, [f], [t], what)
            inspect_case(f, what)
            if rows:
                for _ in range(3):
                    filter_case("duckdb filter", con, [f], t, [predicate(r, t)], what)
                agg_case("duckdb agg", con, [f], t, r, what)

    # DuckDB as the writer.
    for codec in ["uncompressed", "snappy", "zstd"]:
        for rows in [0, 1, 5000]:
            t = table(r, [x for x in every if x not in ("tsms",)], rows, 0.15)
            f = path()
            con.register("src", t)
            con.execute(f"copy (select * from src) to '{f}' (format parquet, compression '{codec}', row_group_size 2048)")
            con.unregister("src")
            written = pq.read_table(f)
            read_cases(con, [f], [written], f"duckdb writer {codec} {rows}")
            for _ in range(8 if rows else 0):
                filter_case("duckdb filter", con, [f], written, [predicate(r, written)], f"duckdb writer {codec}")

    # Several files, one of them empty, with required and optional columns mixed.
    for i in range(12):
        ts = [table(r, every, k, 0.1) for k in (r.randrange(1, 80), 0, r.randrange(1, 80))]
        fs = [path() for _ in ts]
        for f, t in zip(fs, ts):
            write(f, t, 17, **write_options(r))
        read_cases(con, fs, ts, f"multi {i}")
        whole = pa.concat_tables(ts)
        filter_case("duckdb filter", con, fs, whole, [predicate(r, whole)], f"multi {i}")
        agg_case("duckdb agg", con, fs, whole, r, f"multi {i}")

    # Every operator on every filterable type over boundary values, sorted so pruning bites.
    for name in FILTERABLE:
        t = table(r, [name], 400, 0.05)
        t = t.take(pa.compute.sort_indices(t[name]))
        f = path()
        write(f, t, 20, write_page_checksum=True)
        for op in ["=", "!=", "<", "<=", ">", ">="]:
            for _ in range(5):
                p = predicate(r, t)
                while " is " in p[0]:
                    p = predicate(r, t)
                parts = p[0].split(" ", 2)
                p = (f"{parts[0]} {op} {parts[2]}", f"{sql_col(name)} {op} cast(? as {CAST[name]})", p[2])
                filter_case("duckdb pruning", con, [f], t, [p], f"sorted {name}")
        for op in ["is null", "is not null"]:
            filter_case("duckdb pruning", con, [f], t, [(f"{name} {op}", f"{q(name)} {op}", [])], name)
        for op in (["sum"] if name in SUMMABLE else []) + ["min"]:
            agg_case("duckdb agg", con, [f], t, r, f"boundary {name}", key=name)
            agg_case("duckdb agg", con, [f], t, r, f"boundary {name}", key=None)

    # Pruning must actually happen, or the cases above prove nothing about it.
    t = pa.table({"i64": pa.array(range(1000), pa.int64())})
    f = path()
    write(f, t, 100)
    p = run("filter", f, "--where", "i64 = 555", "--stats")
    check("pruning happens", b"row_groups_scanned=1 row_groups_pruned=9" in p.stderr, p.stderr)
    p = run("head", f, "-n", "3", "--float-bits")
    check("head", [json.loads(x) for x in p.stdout.split()] == [{"i64": 0}, {"i64": 1}, {"i64": 2}], p.stdout)


def csv_cases(tmp, con):
    r = random.Random(SEED + 1)
    kinds = {"int64": (pa.int64(), lambda: r.choice(INTS)), "double": (pa.float64(), lambda: r.choice(FLOATS)),
             "boolean": (pa.bool_(), lambda: r.random() < 0.5), "string": (pa.string(), lambda: r.choice(STRINGS + ["a\r\nb"])),
             "date": (pa.date32(), lambda: datetime.date.fromordinal(r.choice([1, 719162, 719163, 3652059])))}
    for i in range(300):
        rows = r.choice([0, 1, 2, 9, 50, 500])
        names = r.sample(list(kinds), r.randrange(1, 6))
        null_rate = r.choice([0.0, 0.2, 1.0])
        data = {n: [None if r.random() < null_rate else kinds[n][1]() for _ in range(rows)] for n in names}
        out = io.StringIO()
        out.write(",".join(names) + "\n")
        for k in range(rows):
            cells = []
            for n in names:
                v = data[n][k]
                if v is None:
                    cells.append("")
                elif n == "string":
                    cells.append('"' + v.replace('"', '""') + '"')
                elif n == "boolean":
                    cells.append("true" if v else "false")
                else:
                    cells.append(repr(v) if n == "double" else str(v))
            out.write(",".join(cells) + "\n")
        src, dst = os.path.join(tmp, f"c{i}.csv"), os.path.join(tmp, f"c{i}.parquet")
        open(src, "w", newline="").write(out.getvalue())
        p = run("csv2parquet", src, dst, "--types", ",".join(f"{n}:{n}" for n in names),
                "--row-group-size", str(r.choice([1, 7, 100, 100000])) if rows < 100 else "64")
        if p.returncode != 0:
            check("csv2parquet pyarrow", False, f"csv {i} {p.stderr}")
            continue
        want = pa.table({n: pa.array(data[n], kinds[n][0]) for n in names})
        try:
            got = pq.read_table(dst, page_checksum_verification=True)
            check("csv2parquet pyarrow", got.schema.equals(want.schema) and arrow_rows(got) == arrow_rows(want),
                  f"csv {i} {got} {want}")
            check("csv2parquet duckdb", duck_rows(con, [dst], want.schema) == arrow_rows(want), f"csv {i}")
        except Exception as e:
            check("csv2parquet pyarrow", False, f"csv {i} {e}")
            continue
        check("csv2parquet own reader", lines("cat", dst, "--float-bits") == arrow_rows(want), f"csv {i}")
        # The statistics we wrote must be safe for another engine to prune with.
        if rows:
            for n in names:
                short = {"int64": "BIGINT", "double": "DOUBLE", "boolean": "BOOLEAN", "string": "VARCHAR", "date": "DATE"}[n]
                present = [v for v in data[n] if v is not None]
                if not present:
                    continue
                v = r.choice(present)
                lit = v if n == "string" else repr(v) if n == "double" else str(v).lower() if n == "boolean" else str(v)
                op = r.choice(["=", "<", ">="])
                mine = lines("filter", dst, "--float-bits", "--where", f"{n} {op} {chr(39) + lit + chr(39) if n == 'string' else lit}")
                con.register("mem", want)
                b = con.execute(f"select count(*) from mem where {q(n)} {op} cast(? as {short})", [lit]).fetchall()[0][0]
                con.unregister("mem")
                a = len(mine) if isinstance(mine, list) else mine
                if n == "string" and ("\n" in lit or "\r" in lit):
                    continue
                check("csv2parquet statistics", a == b, f"STATS {n} {op} {lit!r} {a} != {b} {[x for x in present][:8]}")


def fuzz(tmp, con, cases):
    r = random.Random(SEED + 2)
    f = os.path.join(tmp, "fuzz.parquet")
    for i in range(cases):
        names = r.sample(list(TYPES), r.randrange(1, 6))
        if not any(n in FILTERABLE for n in names):
            names.append("i64")
        rows = r.choice([0, 1, 2, 7, 64, 300])
        t = table(r, names, rows, r.choice([0.0, 0.1, 0.9, 1.0]), r.choice([None, None, 1, 3]))
        write(f, t, r.choice([1, 10, 1000]) if rows < 100 else 50, **write_options(r))
        what = f"fuzz {i}"
        kind = i % 3
        if kind == 0:
            got = lines("cat", f, "--float-bits")
            check("property/fuzz", got == arrow_rows(t) == duck_rows(con, [f], t.schema), f"{what} {str(got)[:300]}")
        elif kind == 1:
            filter_case("property/fuzz", con, [f], t, [predicate(r, t) for _ in range(r.randrange(1, 3))], what)
        else:
            preds = [predicate(r, t)] if r.random() < 0.5 else []
            agg_case("property/fuzz", con, [f], t, r, what, preds=preds)


def clean_error(group, args, what):
    try:
        p = run(*args, timeout=20)
    except subprocess.TimeoutExpired:
        check(group, False, f"{what}: hang")
        return
    check(group, p.returncode == 2 and p.stderr.startswith(b"error: "), f"{what}: exit {p.returncode} {p.stderr[:200]}")


def unsupported(tmp):
    f = os.path.join(tmp, "u.parquet")
    ints = pa.table({"x": pa.array(range(100), pa.int64())})
    strings = pa.table({"x": pa.array(["a", "b"] * 50)})
    cases = [("gzip", ints, dict(compression="gzip")), ("lz4", ints, dict(compression="lz4")),
             ("brotli", ints, dict(compression="brotli")),
             ("delta", ints, dict(use_dictionary=False, column_encoding={"x": "DELTA_BINARY_PACKED"})),
             ("delta strings", strings, dict(use_dictionary=False, column_encoding={"x": "DELTA_BYTE_ARRAY"})),
             ("int96", pa.table({"x": pa.array([1], pa.timestamp("us"))}), dict(use_deprecated_int96_timestamps=True)),
             ("list", pa.table({"x": pa.array([[1, 2]])}), {}), ("struct", pa.table({"x": pa.array([{"a": 1}])}), {}),
             ("decimal38", pa.table({"x": pa.array([decimal.Decimal(1)], pa.decimal128(38, 0))}), {})]
    for what, t, opts in cases:
        pq.write_table(t, f, **opts)
        clean_error("unsupported refused", ["cat", f], what)
    # The Thrift and Snappy code is the M1 reader's, copied because a package cannot load a symlink.
    for name in ("thrift.blood", "codec.blood"):
        a = os.path.join(HERE, "..", "src", name)
        b = os.path.join(HERE, "..", "..", "..", "spikes", "blood-kernel", "blood", "src", "parquet", name)
        check("shared source identical", open(a, "rb").read() == open(b, "rb").read(), name)


def damaged(tmp, byte_cases):
    r = random.Random(SEED + 3)
    bad = os.path.join(tmp, "bad.parquet")
    bases = []
    for comp in ["NONE", "snappy", "zstd"]:
        for version in ["1.0", "2.0"]:
            for crc in [False, True]:
                t = table(r, list(TYPES), 60, 0.2)
                f = os.path.join(tmp, "base.parquet")
                write(f, t, 25, compression=comp, data_page_version=version, write_page_checksum=crc,
                      use_dictionary=r.random() < 0.5)
                bases.append((open(f, "rb").read(), crc, f"{comp} {version} crc={crc}"))

    def emit(data):
        open(bad, "wb").write(data)

    for data, _, what in bases:
        n = len(data)
        meta = struct.unpack("<I", data[n - 8:n - 4])[0]
        structural = [data[:k] for k in [0, 1, 4, 11, 12, n // 2, n - 9, n - 8, n - 4, n - 1]]
        structural += [b"XXXX" + data[4:], data[:-4] + b"XXXX"]
        structural += [data[:-8] + struct.pack("<I", k) + data[-4:] for k in [0, n, n - 11, 2**31, 2**32 - 1]]
        structural += [data[:n - 8 - meta] + bytes(r.randrange(256) for _ in range(meta)) + data[-8:] for _ in range(8)]
        for i, d in enumerate(structural):
            emit(d)
            for command in (["inspect"], ["cat"]):
                clean_error("damaged structure", [*command, bad], f"{what} structural {i}")
    clean_error("damaged structure", ["cat", os.path.join(tmp, "missing.parquet")], "missing file")

    # A flipped byte inside a page with a CRC must be refused; in the last footer or header it may go unnoticed.
    for data, crc, what in bases:
        if not crc:
            continue
        emit(data)
        md = pq.read_metadata(bad)
        for g in range(md.num_row_groups):
            for i in range(md.num_columns):
                c = md.row_group(g).column(i)
                start = c.dictionary_page_offset or c.data_page_offset
                # The chunk's last byte is always page payload.
                at = start + c.total_compressed_size - 1
                emit(data[:at] + bytes([data[at] ^ (1 << r.randrange(8))]) + data[at + 1:])
                clean_error("page CRC", ["cat", bad], f"{what} chunk {g}/{i}")

    refused = 0
    for k in range(byte_cases):
        data, crc, what = bases[k % len(bases)]
        d = bytearray(data)
        for _ in range(r.choice([1, 1, 1, 4, 16])):
            at = r.randrange(len(d)) if k % 2 else r.randrange(len(d) - 8 - 600, len(d) - 8)
            d[at] = r.randrange(256) if r.random() < 0.5 else d[at] ^ (1 << r.randrange(8))
        emit(bytes(d))
        command = r.choice([["cat"], ["inspect"], ["agg", "--count", "--min", "s", "--sum", "i64", "--group-by", "i8"],
                            ["filter", "--where", "i64 > 3"]])
        try:
            p = run(command[0], bad, *command[1:], timeout=20)
        except subprocess.TimeoutExpired:
            check("damaged bytes", False, f"{what} byte case {k}: hang")
            continue
        ok = p.returncode == 0 or (p.returncode == 2 and p.stderr.startswith(b"error: "))
        refused += p.returncode == 2
        check("damaged bytes", ok, f"{what} byte case {k} {command}: exit {p.returncode} {p.stderr[:200]}")
        if not ok:
            open(os.path.join(HERE, "..", "build", f"crash-{k}.parquet"), "wb").write(bytes(d))

    for i, text in enumerate([b"", b"a,b\n1\n", b'a\n"x', b'a\n"x"y\n', b"a,a\n1,2\n", b",b\n1,2\n", b"a\n\xff\xfe\n"]):
        src = os.path.join(tmp, "bad.csv")
        open(src, "wb").write(text)
        clean_error("damaged CSV", ["csv2parquet", src, bad], f"csv {i}")
    return refused


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fuzz", type=int, default=3000)
    ap.add_argument("--damage", type=int, default=6000)
    ap.add_argument("--receipt")
    a = ap.parse_args()
    con = duckdb.connect()
    con.execute("set threads=1")
    print(f"DuckDB {duckdb.__version__}, PyArrow {pa.__version__}, seed {SEED}")
    with tempfile.TemporaryDirectory() as tmp:
        differential(tmp, con)
        csv_cases(tmp, con)
        fuzz(tmp, con, a.fuzz)
        unsupported(tmp)
        refused = damaged(tmp, a.damage)
    for group, (passed, total) in counts.items():
        print(f"  {group:24} {passed}/{total}")
    print(f"  damaged bytes refused    {refused}")
    print(f"  DuckDB direct scan differed from DuckDB table: {direct_scan[0]}/{direct_scan[1]}")
    print(f"  ... of which without a NaN or -0.0 in the data: {unexplained[0]}")
    for x in differing:
        print("  direct scan:", x)
    for x in failures[:25]:
        print("FAIL", x)
    if a.receipt:
        blood = subprocess.run([os.path.expanduser("~/.blood/bin/blood"), "--version"], capture_output=True, text=True).stdout.strip()
        json.dump({"duckdb": duckdb.__version__, "pyarrow": pa.__version__, "blood": blood, "seed": SEED,
                   "machine": f"{os.uname().sysname} {os.uname().release} {os.uname().machine}",
                   "results": {g: {"passed": p, "total": t} for g, (p, t) in counts.items()},
                   "damaged_bytes_refused": refused,
                   "duckdb_direct_scan_differs": {"cases": direct_scan[0], "of": direct_scan[1],
                                                "without_nan_or_negative_zero": unexplained[0]}}, open(a.receipt, "w"), indent=2)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
