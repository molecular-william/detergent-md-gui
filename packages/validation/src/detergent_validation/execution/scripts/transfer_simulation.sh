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
# The free-energy output is `prod.xvg` in each window directory: GROMACS writes the dhdl file with the `-deffnm`
# prefix and no `dhdl` in its name. The analysis reads those files; the stage writes no verdict.
#
# Inputs, in the stage directory (written by `prepare` under `inputs/`):
#   plan.json   the solvents, the lambda list, the box, the temperature, the durations and the molecule
#   solute.itp, solute.gro, octanol.gro, min.mdp, windows/<solvent>/wNN/{eq,prod}.mdp
# Environment: PYTHON, PROJECT_ROOT, GROMACS, MDRUN_LAUNCHER, MDRUN_FLAGS_AUTO (minimisation), MDRUN_FLAGS.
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

retry() {
    local label="$1"; shift
    local attempt=1
    while [ "$attempt" -le "$ATTEMPTS_MAX" ]; do
        if "$@"; then return 0; fi
        echo "### $label failed on attempt $attempt of $ATTEMPTS_MAX" >&2
        attempt=$((attempt + 1))
    done
    return 1
}

sample_window() {
    local solvent="$1" window="$2"
    (
        cd "$window"
        if [ ! -f eq.cpt ]; then
            gmx grompp -f eq.mdp -p system.top -c ../min.gro -r ../min.gro -o eq.tpr -maxwarn 2
        fi
        retry "$solvent/$window equilibration" ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm eq \
            ${MDRUN_FLAGS:--ntomp 8} -cpi eq.cpt -v
        gmx grompp -f prod.mdp -p system.top -c eq.gro -r ../min.gro -t eq.cpt -o prod.tpr -maxwarn 2
        retry "$solvent/$window production" ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm prod \
            ${MDRUN_FLAGS:--ntomp 8} -cpi prod.cpt -v
    )
}

sample_solvent() {
    local solvent="$1" window
    cd "$solvent"
    if [ ! -f min.gro ]; then
        gmx grompp -f ../../../inputs/min.mdp -p system.top -c system.gro -r system.gro -o min.tpr -maxwarn 2
        retry "$solvent minimization" ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm min ${MDRUN_FLAGS_AUTO:--ntomp 8} -v
    fi
    for window in w*; do
        if [ ! -d "$window" ]; then continue; fi
        if [ -f "$window/prod.gro" ]; then
            echo "### $solvent/$window already sampled; not entering it again"
            continue
        fi
        if ! sample_window "$solvent" "$window"; then
            echo "### $solvent/$window ended failed" >&2
            return 1
        fi
    done
    cd ..
}

# The builder writes the boxes and the window mdps. It is a no-op for a solvent whose box is already built, so a
# resumed stage adds nothing to a box its finished windows were sampled in.
"$PYTHON" -m detergent_validation.execution.scripts.transfer_windows --plan "$PLAN" --inputs ../../inputs --directory . --solvent water
"$PYTHON" -m detergent_validation.execution.scripts.transfer_windows --plan "$PLAN" --inputs ../../inputs --directory . --solvent octanol

for solvent in water octanol; do
    sample_solvent "$solvent" || exit 1
done
