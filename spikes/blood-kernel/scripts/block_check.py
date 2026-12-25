#!/usr/bin/env python3
"""DuckDB differential aimed at the Q6 and Q1 block paths, which most M1 fixtures are too small to
reach: NULL-free tables around the block sizes, one out-of-range row at a chosen place, values on
either side of each guard, and more groups than a block accumulates.

usage: block_check.py   (same DUCKDB override as harness/differential.py)
"""
import os, random, shutil, sys, tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "harness"))
from differential import SQLTYPE, Case, check_batch, dec, lineitem

# A DECIMAL(15,2) price cannot overflow Q6, a DECIMAL(18,2) one can.
SQLTYPE["dec18"] = "DECIMAL(18,2)"
WIDE = [s * v for s in (1, -1) for v in (2**57, 999999999999999999 // 5, 999999999999999999 // 7 + 1, 10**18 - 1)]

SIZES = [63, 64, 65, 127, 128, 129, 255, 256, 257, 511, 512, 513, 1000, 1024]
# Cents either side of the guards: 2^10 for discount and tax, 2^30 and 2^40 for price and quantity.
EDGES = {
    "l_extendedprice": [s * (2**b + d) for b in (30, 40) for s in (1, -1) for d in (-1, 0, 1)],
    "l_quantity": [s * (2**30 + d) for s in (1, -1) for d in (-1, 0, 1)],
    "l_discount": [s * (2**10 + d) for s in (1, -1) for d in (-1, 0, 1)],
    "l_tax": [s * (2**10 + d) for s in (1, -1) for d in (-1, 0, 1)],
}
# Large enough that DuckDB refuses the multiplication.
HUGE = [999999999999999, -999999999999999]
# Every row passes both filters unless a case says otherwise.
ALL = {"ship": ["1994-06-01"], "disc": ["0.05", "0.06", "0.07"], "qty": ["1.00"]}


def cases(rng):
    out = []

    def both(name, cols):
        out.extend(Case(0, f"{name} {q}", q, cols) for q in ("q6", "q1"))

    for n in SIZES:
        both(f"mixed {n}", lineitem(rng, n))
        both(f"all pass {n}", lineitem(rng, n, **ALL))
        for flags in ("AN", "ABC", "ABCDEFGH"):
            both(f"groups {flags} {n}", lineitem(rng, n, flags=flags, **ALL))
    for n in (256, 512, 700):
        for at in (0, 63, 64, 255, n - 1):
            for col, values in list(EDGES.items()) + [("l_extendedprice", HUGE), ("l_tax", HUGE)]:
                cols = lineitem(rng, n, flags="AN", **ALL)
                cols[col][1][at] = dec(rng.choice(values))
                both(f"one {col} at {at} of {n}", cols)
    for at in (0, 63, 64, 599):
        for v in WIDE:
            cols = lineitem(rng, 600, flags="AN", **ALL)
            price = cols["l_extendedprice"][1]
            price[at] = dec(v)
            cols["l_extendedprice"] = ("dec18", price)
            out.append(Case(0, f"wide price {v} at {at}", "q6", cols))
    for col, values in EDGES.items():
        for v in values:
            cols = lineitem(rng, 600, flags="AN", **ALL)
            cols[col] = (cols[col][0], [dec(v)] * 600)
            both(f"every {col} {v}", cols)
    return out


def main():
    work = tempfile.mkdtemp(prefix="bkblock-")
    tally, failures = {}, []
    todo = cases(random.Random(20261224))
    for at in range(0, len(todo), 25):
        check_batch(todo[at:at + 25], work, False, tally, failures)
    shutil.rmtree(work)
    t = tally[0]
    print(f"block-path DuckDB differential: {t['passed']}/{t['cases']} passed, "
          f"{t['both_error']} of them refused by both")
    for f in failures[:8]:
        print("FAIL", f["case"], f["error"][:300], file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
