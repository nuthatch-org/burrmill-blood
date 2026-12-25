#!/bin/bash
# Stand-in for the kernel in the suites: runs it serially and at 1, 4 and 8 threads, and exits 99
# unless exit code, stdout and stderr are identical. Set BK_REAL, BK_LOG, then BLOOD_KERNEL to this.
d=$(mktemp -d); trap 'rm -rf "$d"' EXIT
"$BK_REAL" "$@" >"$d/o" 2>"$d/e"; rc=$?
for t in 1 4 8; do
    "$BK_REAL" "$@" --threads $t >"$d/po" 2>"$d/pe"; prc=$?
    if [ $prc != $rc ] || ! cmp -s "$d/o" "$d/po" || ! cmp -s "$d/e" "$d/pe"; then
        echo "MISMATCH threads=$t serial=$rc parallel=$prc $*" >>"$BK_LOG"
        exit 99
    fi
done
echo "$rc" >>"$BK_LOG"
cat "$d/o"; cat "$d/e" >&2
exit $rc
