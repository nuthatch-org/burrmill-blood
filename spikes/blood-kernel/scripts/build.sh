#!/usr/bin/env bash
# Builds the Blood kernel, the Rust twin and converter, and the burrmill CLI of this commit.
set -euo pipefail
here=$(cd "$(dirname "$0")/.." && pwd)
repo=$(cd "$here/../.." && pwd)
: "${BLOOD:=$HOME/.blood/bin/blood}"
: "${SPIKE_TARGET:=${CARGO_TARGET_DIR:-$HOME/.cache/bkspike-target}/bkspike}"
export CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-8}"
mkdir -p "$here/build"
(cd "$here/blood" && "$BLOOD" check && "$BLOOD" build bkernel.main --release -o "$here/build/burrmill-blood")
(cd "$here/rust" && CARGO_TARGET_DIR="$SPIKE_TARGET" cargo build --release --locked)
cp "$SPIKE_TARGET/release/bkc-convert" "$SPIKE_TARGET/release/rust-kernel" "$SPIKE_TARGET/release/bkc-parquet-variant" "$here/build/"
# In nuthatch-org/burrmill the Rust engine is this repo. In nuthatch-org/burrmill-blood it is not:
# point BURRMILL_SRC at a nuthatch-org/burrmill checkout, or BURRMILL_BIN at a built burrmill binary.
# Without either, the burrmill build is skipped; run the differential with --no-burrmill.
if [ -n "${BURRMILL_BIN:-}" ]; then
    cp "$BURRMILL_BIN" "$here/build/burrmill"
elif [ -n "${BURRMILL_SRC:-}" ]; then
    (cd "$BURRMILL_SRC" && CARGO_TARGET_DIR="$SPIKE_TARGET/burrmill" cargo build --release --locked -p burrmill-cli --bin burrmill)
    cp "$SPIKE_TARGET/burrmill/release/burrmill" "$here/build/"
elif [ "${SKIP_BURRMILL:-0}" != 1 ] && [ -d "$repo/crates/burrmill-cli" ]; then
    (cd "$repo" && CARGO_TARGET_DIR="$SPIKE_TARGET/burrmill" cargo build --release --locked -p burrmill-cli --bin burrmill)
    cp "$SPIKE_TARGET/burrmill/release/burrmill" "$here/build/"
else
    echo "burrmill not built: set BURRMILL_SRC or BURRMILL_BIN to include it" >&2
fi
