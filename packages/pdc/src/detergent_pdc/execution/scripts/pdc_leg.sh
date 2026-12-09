#!/bin/bash
# One equilibration leg of a protein-detergent complex run: energy minimisation (03), NVT (04), or NPT (05).
#
# Shared by the three legs and recorded in `stage_scripts` by path and digest; the stage directory it is run in names
# the leg, and `inputs/<that directory>.json` carries the run's own numbers for it -- its mdp, the phase whose system
# it copies in, whether its opening act is solvation, and the checkpoint it continues from. The physics is the
# template mdp's, untouched except for the run's step count and (NVT) its velocity seed.
#
# The mdrun budget, the device and the scheme choices arrive as environment -- MDRUN_LAUNCHER is an mpirun prefix or
# empty, MDRUN_FLAGS the flags -- because this stage is a script rather than a generated command. No -ntmpi appears in
# the executed lines: this host's `gmx` is an MPI-only build where that flag aborts mdrun before the first step, while
# -ntomp is valid for every build.
set -euxo pipefail

STAGE=$(basename "$(pwd)")
# The scheme choices describe the equilibration and production legs; the minimisation leg always runs them at auto.
# This script serves 03_minimisation, 04_nvt and 05_npt, so the leg's own directory decides which bracket it reads.
if [ "$STAGE" = "03_minimisation" ]; then
  LEG_FLAGS="${MDRUN_FLAGS_AUTO:-${MDRUN_FLAGS:--ntomp 8}}"
else
  LEG_FLAGS="${MDRUN_FLAGS:--ntomp 8}"
fi

# A resumed stage names the checkpoint of this leg's own mdrun. The copy, the solvation and the grompp in front of it
# already happened in this directory, so only the mdrun re-runs -- from that checkpoint, appending to its trajectory.
if [ -n "${MDRUN_CONTINUE:-}" ]; then
  ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm system -cpi "$MDRUN_CONTINUE" -append ${LEG_FLAGS} -v
  exit 0
fi

# The interpreter the application runs under, and the repository it imports from. `python` on the stage PATH is this
# workspace's virtualenv (`tools.search_path` puts it first); a caller that exports PYTHON/PROJECT_ROOT wins.
PYTHON="${PYTHON:-python}"
REPO_ROOT="${PROJECT_ROOT:-$("$PYTHON" -c 'from dashboard import paths; print(paths.PROJECT_ROOT)')}"
export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"

LEG="../../inputs/${STAGE}.json"
field() {
  "$PYTHON" -c 'import json,sys;value=json.load(open(sys.argv[1]))[sys.argv[2]];print("" if value is None else value)' \
    "$LEG" "$1"
}
setting() {
  "$PYTHON" -c 'import json,sys
value = json.load(open(sys.argv[1]))
for key in sys.argv[2].split("."):
    value = value[key]
print(value)' ../../inputs/pdc-settings.json "$1"
}
# grompp prints one warning for each non-bonded pair row the run's topology overrides over the force field (the
# protein-water scale), and -maxwarn is the only switch that lets a deliberate override through; the leg's own budget
# grows by that many rows.
maxwarn() {
  "$PYTHON" -c 'import sys
from detergent_pdc.execution.scripts import topology
print(topology.grompp_maxwarn(sys.argv[1], int(sys.argv[2])))' system.top "$1"
}

MDP=$(field mdp)
FROM=$(field from)

# The phase before this one stays immutable, so its system is copied in rather than edited where it lies. Only the
# writable working copy moves -- this leg solvates and rewrites `system.top`. The topology it copies names the
# detergent's, the protein's `cg/` tree and the installed Martini 3 set where they already are, by paths relative to
# this stage, so no stage copies any of them.
cp -f "$FROM/system.gro" "$FROM/system.top" .
cp -f "../../inputs/$MDP" .

# The checkpoint the leg before this one left, when it left one: those are the velocities the thermostat equilibrated.
CHECKPOINT_FILE=$(field checkpoint)
CHECKPOINT=""
if [ -n "$CHECKPOINT_FILE" ] && [ -f "$CHECKPOINT_FILE" ]; then CHECKPOINT="-t $CHECKPOINT_FILE"; fi

if [ "$(field solvate)" = "True" ]; then
  # The built system is dry, so solvation and ions are this leg's opening act -- through `pdc_solvation`, the tested
  # place that decides the water bead radius, the ion names and the group genion may replace.
  cp -f ../../inputs/ions.mdp .
  mkdir -p inputs
  "$PYTHON" -m detergent_pdc.execution.scripts.pdc_solvate --topology system.top --structure system.gro \
    --salt-molar "$(setting salt_molar)"
fi

# `-r` is required since GROMACS 2018 whenever the mdp opens a position-restraint window (-DPOSRES): the
# minimisation and NPT legs of a restrained protein carry one, and grompp refuses to guess the reference
# coordinates. The leg's own input structure is the reference, so a leg with no restraints passes the same file
# harmlessly.
gmx grompp -f "$MDP" -p system.top -c system.gro -r system.gro $CHECKPOINT -o system.tpr \
  -maxwarn "$(maxwarn 1)"
${MDRUN_LAUNCHER:-}gmx mdrun -deffnm system ${LEG_FLAGS} -v
