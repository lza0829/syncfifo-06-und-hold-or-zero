#!/bin/sh
# Empty-read dual-policy gate (syncfifo-06-und-hold-or-zero).
# Runs the same tb_und_empty stimulus twice with UND_POLICY_SEL=0 (hold last)
# and =1 (drive zero), then runs the log+VCD cross-checker which writes
# harness/policies/<slug>/report.json + evidence.md and data/runs/und_summary.json.
set -e

ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/data/runs"
mkdir -p "$OUT"
cd "$ROOT"

# Dev-workspace fallback: the user-local EDA toolchain bootstrapped without
# root lives under /tmp/toolchain. In the packaged image iverilog/yosys are
# installed system-wide, so this is a no-op there.
if ! command -v iverilog >/dev/null 2>&1 && [ -f /tmp/toolchain/env.sh ]; then
    . /tmp/toolchain/env.sh
fi

RTL="rtl/fifo_mem.v rtl/fifo_ptr.v rtl/fifo_flags.v rtl/sync_fifo.v"
TB="tb/tb_und_empty.v"

run_one() {
    slug="$1"
    code="$2"
    echo "=== run_und: $slug (UND_POLICY=$code) ==="
    iverilog -g2012 -I rtl \
        -DUND_POLICY_SEL="$code" \
        -DUND_VCD="\"$OUT/$slug.vcd\"" \
        -o "$OUT/tb_$slug.vvp" \
        $RTL "$TB"
    vvp "$OUT/tb_$slug.vvp" 2>&1 | tee "$OUT/$slug.log"
    grep -q "UND_PASS policy_code=$code" "$OUT/$slug.log"
}

run_one und_hold_last 0
run_one und_drive_zero 1

echo "UND_SIM_PASS both_policies" | tee -a "$OUT/und_summary.log"

python3 "$ROOT/harness/undflow.py" --evaluate
