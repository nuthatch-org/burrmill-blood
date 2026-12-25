#!/bin/sh
# TPC-H lineitem from DuckDB dbgen, as Parquet (DuckDB defaults) and CSV.
# usage: gen_data.sh DUCKDB_CLI OUTDIR. The datasets are never committed.
set -eu
duckdb=$1
out=$2
mkdir -p "$out"
for pair in small:0.001 medium:0.1 sf1:1 sf10:10; do
    name=${pair%:*}
    "$duckdb" -init /dev/null "$out/gen-$name.db" -c "install tpch; load tpch; call dbgen(sf=${pair#*:});
        copy lineitem to '$out/lineitem-$name.parquet' (format parquet);
        copy lineitem to '$out/lineitem-$name.csv' (header)"
    rm "$out/gen-$name.db"
done
