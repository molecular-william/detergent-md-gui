#!/bin/bash
# The transfer run, end to end: two solvent boxes, one minimization each, then every lambda window.
#
# **One stage, two solvents, N windows.** The driver builds each solvent's box, minimizes the fully coupled system
# once, then runs each window's equilibration and production in its own directory with its own checkpoint. A window
# that already wrote `prod.gro` is not entered again, so re-entering the stage -- which is what resuming the run does
# -- continues the windows that did not finish and repeats none that did. A leg that dies is retried up to three
# times, continuing from its own checkpoint; a window that still fails ends the stage with a non-zero exit, and the
# window directory says which solvent and window it was.
#
# **Several GPUs run several windows at once.** The executor writes `MDRUN_HARDWARE` when the run names more than one
# GPU: the device order, the CPU-safe concurrency and each device's mdrun flags. The driver runs one pending window
# per selected slot in a batch, each child with its GPU's flags. A single GPU (or a host with none) keeps the
# one-window-at-a-time path and the run-wide `MDRUN_FLAGS`. Minimisations stay sequential on the run-wide flags;
# windows have no dependency on one another once both boxes' minimisations exist.
#
# The free-energy output is `prod.xvg` in each window directory: GROMACS writes the dhdl file with the `-deffnm`
# prefix and no `dhdl` in its name. The analysis reads those files; the stage writes no verdict.
#
# Inputs, in the stage directory (written by `prepare` under `inputs/`):
#   plan.json   the solvents, the lambda list, the box, the temperature, the durations and the molecule
#   solute.itp, solute.gro, octanol.gro, min.mdp, windows/<solvent>/wNN/{eq,prod}.mdp
# Environment: PYTHON, PROJECT_ROOT, GROMACS, MDRUN_LAUNCHER, MDRUN_FLAGS_AUTO (minimisation), MDRUN_FLAGS,
#   MDRUN_HARDWARE (multi-GPU only).
set -euxo pipefail
GMX="${GROMACS:-/usr/local/gromacs/2026.3/bin/gmx}"
export PATH="$(dirname "$GMX"):$PATH"
PYTHON="${PYTHON:-python}"
if [ -z "${PROJECT_ROOT:-}" ]; then
  PROJECT_ROOT="$("$PYTHON" -c 'from dashboard import paths; print(paths.current().project_root)' 2>/dev/null || true)"
fi
if [ -z "${PROJECT_ROOT:-}" ]; then
  PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../../../.." && pwd)"
fi
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
PLAN="../../inputs/plan.json"
ATTEMPTS_MAX="${TRANSFER_ATTEMPTS_MAX:-3}"
# The parent owns one temp directory for every worker: a parallel batch cannot share one attempt log or failure
# snapshot, because the two windows would overwrite each other's words. Each worker writes its own pair; the
# parent's EXIT trap prints every non-empty failure snapshot last, after the batch has ended.
WORKER_DIR="$(mktemp -d "${TMPDIR:-/tmp}/transfer-workers.XXXXXX")"
ATTEMPT_LOG="$WORKER_DIR/minimisation.attempt.log"
FAILURE_FILE="$WORKER_DIR/minimisation.failure"

cleanup() {
    local status=$? file found=0
    if [ "${BASHPID:-$$}" != "$$" ]; then return; fi
    set +x
    if [ "$status" -ne 0 ]; then
        for file in "$WORKER_DIR"/*.failure; do
            [ -s "$file" ] || continue
            if [ "$found" -eq 0 ]; then
                echo "### root cause:" >&2
                found=1
            fi
            echo "### $(basename "$file" .failure)" >&2
            cat "$file" >&2
        done
    fi
    rm -rf "$WORKER_DIR"
}
trap cleanup EXIT

retry() {
    local label="$1"; shift
    local attempt=1
    while [ "$attempt" -le "$ATTEMPTS_MAX" ]; do
        if "$@" 2>&1 | tee "$ATTEMPT_LOG"; then
            : > "$FAILURE_FILE"
            return 0
        fi
        echo "### $label failed on attempt $attempt of $ATTEMPTS_MAX" >&2
        "$PYTHON" -c 'import sys; from dashboard.execution.workflow import failure_snapshot; print(failure_snapshot(sys.argv[1]))' "$ATTEMPT_LOG" > "$FAILURE_FILE" || true
        attempt=$((attempt + 1))
    done
    return 1
}

# The mdrun flags for one window's assigned GPU, read from the executor's hardware file. Without a hardware file this
# is the run-wide `MDRUN_FLAGS` path every single-GPU run already used.
gpu_flags() {
    local gpu="$1"
    if [ -n "$gpu" ] && [ -n "${MDRUN_HARDWARE:-}" ]; then
        "$PYTHON" - "$MDRUN_HARDWARE" "$gpu" <<'PY'
import json
import sys
from pathlib import Path

hardware = json.loads(Path(sys.argv[1]).read_text())
gpu = str(sys.argv[2])
entry = (hardware.get('gpus') or {}).get(gpu)
if not isinstance(entry, dict) or not isinstance(entry.get('flags'), str):
    raise SystemExit(f'GPU {gpu} has no flags in {sys.argv[1]}')
print(entry['flags'])
PY
    else
        printf '%s\n' "${MDRUN_FLAGS:--ntomp 8}"
    fi
}

# One window, in its own subshell with its own attempt log and failure snapshot. `gpu` is empty in the sequential
# path and the driver's slot string in a multi-GPU batch.
sample_window() {
    local solvent="$1" window="$2" gpu="${3:-}"
    (
        ATTEMPT_LOG="$WORKER_DIR/$solvent-$window.attempt.log"
        FAILURE_FILE="$WORKER_DIR/$solvent-$window.failure"
        local flags
        flags="$(gpu_flags "$gpu")"
        cd "$solvent/$window"
        if [ ! -f eq.cpt ]; then
            gmx grompp -f eq.mdp -p system.top -c ../min.gro -r ../min.gro -o eq.tpr -maxwarn 2
        fi
        if ! retry "$solvent/$window equilibration" ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm eq \
            ${flags} -cpi eq.cpt -v; then exit 1; fi
        gmx grompp -f prod.mdp -p system.top -c eq.gro -r ../min.gro -t eq.cpt -o prod.tpr -maxwarn 2
        if ! retry "$solvent/$window production" ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm prod \
            ${flags} -cpi prod.cpt -v; then exit 1; fi
    )
}

# One solvent's minimisation. Sequential and on the run-wide minimisation flags: it precedes every window in that
# solvent, and a minimisation has no simulated-time output to parallelise.
minimise_solvent() {
    local solvent="$1"
    (
        ATTEMPT_LOG="$WORKER_DIR/$solvent-minimisation.attempt.log"
        FAILURE_FILE="$WORKER_DIR/$solvent-minimisation.failure"
        cd "$solvent"
        if [ ! -f min.gro ]; then
            gmx grompp -f ../../../inputs/min.mdp -p system.top -c system.gro -r system.gro -o min.tpr -maxwarn 2
            if ! retry "$solvent minimization" ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm min \
                ${MDRUN_FLAGS_AUTO:--ntomp 8} -v; then exit 1; fi
        fi
    )
}

# One batch of windows, one per selected GPU slot. Every child runs in its own subshell; its status file is the
# batch's own outcome record, exactly as the osmotic driver records one condition per batch slot.
run_batch() {
    local status_dir slot_list index=0 window solvent name gpu outcome failed=0
    status_dir="$(mktemp -d "${TMPDIR:-/tmp}/transfer-batch.XXXXXX")"
    slot_list=($SCHEDULE_SLOTS)
    for window in "$@"; do
        gpu="${slot_list[$index]:-}"
        if [ -z "$gpu" ]; then
            echo "### the batch has no GPU slot for $window" >&2
            rm -rf "$status_dir"
            return 1
        fi
        index=$((index + 1))
        solvent="${window%%/*}"
        name="${window#*/}"
        echo "### $window: entering on GPU $gpu"
        (
            outcome=failed
            if sample_window "$solvent" "$name" "$gpu"; then outcome=complete; fi
            printf '%s\n' "$outcome" > "$status_dir/${solvent}_${name}.status"
        ) &
    done
    wait || true
    for window in "$@"; do
        solvent="${window%%/*}"
        name="${window#*/}"
        outcome="$(cat "$status_dir/${solvent}_${name}.status" 2>/dev/null || echo failed)"
        if [ "$outcome" != complete ]; then
            failed=$((failed + 1))
            echo "### $window ended failed" >&2
        fi
    done
    rm -rf "$status_dir"
    [ "$failed" -eq 0 ]
}

# The builder writes the boxes and the window mdps. It is a no-op for a solvent whose box is already built, so a
# resumed stage adds nothing to a box its finished windows were sampled in.
"$PYTHON" -m detergent_validation.execution.scripts.transfer_windows --plan "$PLAN" --inputs ../../inputs --directory . --solvent water
"$PYTHON" -m detergent_validation.execution.scripts.transfer_windows --plan "$PLAN" --inputs ../../inputs --directory . --solvent octanol

for solvent in water octanol; do
    if ! minimise_solvent "$solvent"; then
        echo "### $solvent minimization ended failed" >&2
        exit 1
    fi
done

# The scheduler writes `MDRUN_HARDWARE` for a multi-GPU run: its order, CPU-safe concurrency and each GPU's flags.
# Read it into shell-safe variables; a single-GPU host or a run without the file keeps the old `MDRUN_FLAGS` path.
USE_HARDWARE=0
SCHEDULE_BATCH_SIZE=1
SCHEDULE_SLOTS=""
if [ -n "${MDRUN_HARDWARE:-}" ]; then
    if [ ! -f "$MDRUN_HARDWARE" ]; then
        echo "### MDRUN_HARDWARE points at $MDRUN_HARDWARE, which is not a file" >&2
        exit 1
    fi
    "$PYTHON" - "$MDRUN_HARDWARE" "$WORKER_DIR/gpu_schedule.sh" <<'PY'
import json
import shlex
import sys
from pathlib import Path

path = Path(sys.argv[1])
try:
    hardware = json.loads(path.read_text())
except (OSError, ValueError) as exc:
    raise SystemExit(f'cannot read MDRUN_HARDWARE {path}: {exc}')
if not isinstance(hardware, dict):
    raise SystemExit(f'MDRUN_HARDWARE {path} is not a JSON object')
order = [str(gpu) for gpu in (hardware.get('order') or [])]
gpus = hardware.get('gpus') or {}
try:
    concurrency = int(hardware.get('concurrency') or 0)
except (TypeError, ValueError):
    raise SystemExit(f'MDRUN_HARDWARE {path} has no integer concurrency')
if not order:
    raise SystemExit(f'MDRUN_HARDWARE {path} names no GPU in order')
if len(order) <= 1:
    lines = ['USE_HARDWARE=0', 'SCHEDULE_BATCH_SIZE=1', 'SCHEDULE_SLOTS=']
else:
    if concurrency < 1:
        raise SystemExit(f'MDRUN_HARDWARE {path} has concurrency {concurrency}')
    slots = order[:min(concurrency, len(order))]
    for gpu in slots:
        entry = gpus.get(gpu)
        if not isinstance(entry, dict) or not isinstance(entry.get('flags'), str):
            raise SystemExit(f'MDRUN_HARDWARE {path} has no flags for GPU {gpu}')
    lines = ['USE_HARDWARE=1', f'SCHEDULE_BATCH_SIZE={len(slots)}',
             'SCHEDULE_SLOTS=' + shlex.quote(' '.join(slots))]
Path(sys.argv[2]).write_text('\n'.join(lines) + '\n')
PY
    . "$WORKER_DIR/gpu_schedule.sh"
fi

# Pending windows, in the plan's order: every solvent's finished windows are skipped, exactly as the resumed
# sequential driver skipped them. A batch launches only after the previous batch has ended, so a failure in one
# batch stops new work while its in-flight siblings finish first.
PENDING=()
for solvent in water octanol; do
    for window in "$solvent"/w*; do
        [ -d "$window" ] || continue
        if [ -f "$window/prod.gro" ]; then
            echo "### $window already sampled; not entering it again"
            continue
        fi
        PENDING+=("$window")
    done
done

if [ "${USE_HARDWARE:-0}" = 1 ]; then
    batch=()
    for window in "${PENDING[@]}"; do
        batch+=("$window")
        if [ "${#batch[@]}" -ge "$SCHEDULE_BATCH_SIZE" ]; then
            if ! run_batch "${batch[@]}"; then exit 1; fi
            batch=()
        fi
    done
    if [ "${#batch[@]}" -gt 0 ]; then
        if ! run_batch "${batch[@]}"; then exit 1; fi
    fi
else
    for window in "${PENDING[@]}"; do
        solvent="${window%%/*}"
        name="${window#*/}"
        if ! sample_window "$solvent" "$name"; then
            echo "### $window ended failed" >&2
            exit 1
        fi
    done
fi
