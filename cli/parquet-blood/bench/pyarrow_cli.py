"""The same six commands on PyArrow, as a Python user would write them."""
import decimal, json, sys

command, path, *rest = sys.argv[1:]
threads = rest.pop() == "mt"

import pyarrow as pa
import pyarrow.parquet as pq

if not threads:
    pa.set_cpu_count(1)
    pa.set_io_thread_count(1)


def emit(rows):
    write = sys.stdout.write
    for row in rows:
        write(json.dumps(row, default=str, separators=(",", ":")) + "\n")


if command == "inspect":
    md = pq.read_metadata(path)
    print(json.dumps(md.to_dict(), default=str))
    print(md.schema)
elif command == "head":
    emit(next(pq.ParquetFile(path).iter_batches(batch_size=10, use_threads=threads)).to_pylist())
elif command == "cat":
    for batch in pq.ParquetFile(path).iter_batches(use_threads=threads):
        emit(batch.to_pylist())
elif command == "filter-point":
    emit(pq.read_table(path, filters=[("l_orderkey", "=", int(rest[0]))], use_threads=threads).to_pylist())
elif command == "filter-scan":
    emit(pq.read_table(path, filters=[("l_quantity", "<", decimal.Decimal(2))], use_threads=threads).to_pylist())
elif command == "agg-count":
    print(json.dumps({"count": pq.read_metadata(path).num_rows}))
elif command in ("agg-flag", "agg-supp"):
    key = "l_returnflag" if command == "agg-flag" else "l_suppkey"
    columns = [key, "l_quantity"] + (["l_extendedprice", "l_shipdate"] if command == "agg-flag" else [])
    table = pq.read_table(path, columns=columns, use_threads=threads)
    aggs = [([], "count_all"), ("l_quantity", "sum")]
    names = {"count_all": "count", "l_quantity_sum": "sum_l_quantity"}
    if command == "agg-flag":
        aggs += [("l_extendedprice", "sum"), ("l_shipdate", "min"), ("l_shipdate", "max")]
        names.update(l_extendedprice_sum="sum_l_extendedprice", l_shipdate_min="min_l_shipdate",
                     l_shipdate_max="max_l_shipdate")
    out = table.group_by(key, use_threads=threads).aggregate(aggs)
    emit(out.rename_columns([names.get(n, n) for n in out.column_names]).to_pylist())
elif command == "csv2parquet":
    import pyarrow.csv as csv

    types = {n: pa.int64() for n in ("l_orderkey", "l_partkey", "l_suppkey", "l_linenumber")}
    types.update({n: pa.float64() for n in ("l_quantity", "l_extendedprice", "l_discount", "l_tax")})
    types.update({n: pa.date32() for n in ("l_shipdate", "l_commitdate", "l_receiptdate")})
    types.update({n: pa.string() for n in ("l_returnflag", "l_linestatus", "l_shipinstruct", "l_shipmode", "l_comment")})
    table = csv.read_csv(path, read_options=csv.ReadOptions(use_threads=threads),
                         convert_options=csv.ConvertOptions(column_types=types))
    pq.write_table(table, rest[0], compression="none", use_dictionary=False, row_group_size=122880,
                   write_page_checksum=True)
else:
    sys.exit("unknown command")
