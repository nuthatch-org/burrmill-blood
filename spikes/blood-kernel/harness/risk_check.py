#!/usr/bin/env python3
"""The two reader risks: a damaged page under a CRC, and a file truncated while it is being read.

usage: risk_check.py LINEITEM_PARQUET [--out JSON]   (needs pyarrow, for a writer that emits CRCs)
"""
import argparse, collections, json, os, random, shutil, subprocess, sys, tempfile, threading, time

import pyarrow as pa
import pyarrow.parquet as pq

from common import BLOOD_KERNEL, convert, LINEITEM

THREADS = (None, 1, 8)


def kernel(args, threads):
    extra = [] if threads is None else ["--threads", str(threads)]
    return subprocess.run([BLOOD_KERNEL] + args + extra, capture_output=True, timeout=60)


def crc(work, table, flips, rng):
    """One flipped bit inside page bytes, in files written with and without page checksums."""
    out = {}
    for name, checksum in (("with_crc", True), ("without_crc", False)):
        path = f"{work}/{name}.parquet"
        pq.write_table(table, path, write_page_checksum=checksum, compression="none",
                       use_dictionary=False, data_page_size=4096, store_decimal_as_integer=True)
        clean = kernel(["q6", path], None)
        assert clean.returncode == 0, clean.stderr
        meta = pq.ParquetFile(path).metadata
        ci = [meta.row_group(0).column(i) for i in range(meta.num_columns)]
        price = next(c for c in ci if c.path_in_schema == "l_extendedprice")
        data = open(path, "rb").read()
        tally = collections.Counter()
        at_rng = random.Random(rng)
        for _ in range(flips):
            at = price.data_page_offset + at_rng.randrange(price.total_compressed_size)
            bad = bytearray(data)
            bad[at] ^= 1 << at_rng.randrange(8)
            with open(f"{work}/bad.parquet", "wb") as f:
                f.write(bad)
            for t in THREADS:
                r = kernel(["q6", f"{work}/bad.parquet"], t)
                if r.returncode == 2:
                    tally["refused"] += 1
                elif r.returncode == 0:
                    tally["same_answer" if r.stdout == clean.stdout else "wrong_answer"] += 1
                else:
                    tally["trap"] += 1
        out[name] = dict(tally)
    return out


def truncation(path, args_of, threads, seconds):
    """Runs the kernel while another thread cuts the file short and restores it."""
    data = open(path, "rb").read()
    stop = threading.Event()

    def cut():
        rng = random.Random(1)
        fd = os.open(path, os.O_WRONLY)
        while not stop.is_set():
            os.ftruncate(fd, rng.randrange(len(data) // 2))
            time.sleep(rng.random() * 0.01)
            os.pwrite(fd, data, 0)
            time.sleep(rng.random() * 0.02)
        os.pwrite(fd, data, 0)
        os.close(fd)

    want = kernel(args_of, threads)
    assert want.returncode == 0, want.stderr
    worker = threading.Thread(target=cut)
    worker.start()
    tally = collections.Counter()
    end = time.time() + seconds
    try:
        while time.time() < end:
            r = kernel(args_of, threads)
            key = {0: "ok" if r.stdout == want.stdout else "wrong_answer", 2: "clean_error"}.get(r.returncode)
            tally[key or (f"signal_{-r.returncode}" if r.returncode < 0 else f"exit_{r.returncode}")] += 1
    finally:
        stop.set()
        worker.join()
    return dict(tally)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("parquet")
    ap.add_argument("--flips", type=int, default=200)
    ap.add_argument("--seconds", type=float, default=15)
    ap.add_argument("--out")
    a = ap.parse_args()
    work = tempfile.mkdtemp(prefix="bkrisk-")
    table = pq.read_table(a.parquet, columns=LINEITEM[:4])
    res = {"crc": crc(work, table.slice(0, 20000), a.flips, 20261225), "truncation": {}}
    target = f"{work}/t.parquet"
    shutil.copy(a.parquet, target)
    bkc = f"{work}/t.bkc"
    convert(a.parquet, bkc, LINEITEM[:4])
    for label, path in (("parquet", target), ("bkc", bkc)):
        for t in THREADS:
            res["truncation"][f"{label} threads={t or 'serial'}"] = truncation(path, ["q6", path], t, a.seconds)
    shutil.rmtree(work)
    text = json.dumps(res, indent=1)
    print(text)
    if a.out:
        open(a.out, "w").write(text + "\n")


if __name__ == "__main__":
    main()
