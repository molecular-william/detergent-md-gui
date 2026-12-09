#!/bin/bash
# One replica of a seed's production ensemble: the production physics started from the seed's final state.
#
# Production only, like the assessment leg, and shorter in front of it: `prepare` copied the seed's final coordinates,
# its `system.top` and the small topology tree the topology includes, wrote `replica.mdp` from the production profile
# with `gen-vel = yes` and this replica's own recorded `gen-seed`/`ld-seed`, and this stage grompps and runs it. There
# is no rebuild and no equilibration -- the seed already did both -- and no removal, extension or back-map phase.
#
# The topology names the detergent's, the protein's `cg/` tree and the installed Martini 3 set by paths relative to
# this stage, and `prepare` copied the first two into the run, so grompp resolves them where they lie.
#
# The mdrun budget, the device and the scheme choices arrive as environment -- MDRUN_LAUNCHER is an mpirun prefix or
# empty, MDRUN_FLAGS the flags -- because this stage is a script rather than a generated command. The default below is
# the case with no executor and no device named, threads only: the device is decided in one place
# (`aa.mdrun_command_flags`, from `mdrun_gpu`), so this file states no second opinion about it.
#
# No -ntmpi anywhere: /usr/local/gromacs/2026.3/bin/gmx is a symlink to gmx_mpi, an MPI build with no thread-MPI,
# where that flag aborts mdrun before the first step. -ntomp is valid for both builds.
set -euxo pipefail

# A resumed stage keeps the directory the failed attempt left, so the grompp in front of the production mdrun already
# happened. Only that mdrun re-runs -- from the checkpoint, appending to its trajectory. The replica's trajectory is
# `prod/run.xtc`; readers gather the frames they use, so no converted copy is written here.
if [ -n "${MDRUN_CONTINUE:-}" ]; then
  ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm prod/run -cpi "$MDRUN_CONTINUE" -append ${MDRUN_FLAGS:--ntomp 8} -v
  exit 0
fi

# The interpreter the application runs under, and the repository it imports from. `python` on the stage PATH is this
# workspace's virtualenv (`tools.search_path` puts it first); a caller that exports PYTHON/PROJECT_ROOT wins.
PYTHON="${PYTHON:-python}"
REPO_ROOT="${PROJECT_ROOT:-$("$PYTHON" -c 'from dashboard import paths; print(paths.PROJECT_ROOT)')}"
export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"

# One grompp warning per non-bonded pair row the seed's topology overrides over the force field (the protein-water
# scale); this replica's own two-warning budget grows by that many rows.
maxwarn() {
  "$PYTHON" -c 'import sys
from detergent_pdc.execution.scripts import topology
print(topology.grompp_maxwarn(sys.argv[1], int(sys.argv[2])))' system.top "$1"
}

# No `-t`: the velocities are this replica's own, drawn by `gen-vel = yes` from the recorded `gen-seed`, so a state
# file's velocities would replace exactly the thing that differs between replicas.
#
# Two warnings are tolerated, and both come from the production physics the replica inherits. One is the
# Parrinello-Rahman tau-p/nstpcouple warning every production grompp prints (the seed's assessment leg allows that
# one too). The other is grompp's "generating velocities with Parrinello-Rahman" warning, which `gen-vel = yes` adds
# and which is about an equilibration start -- a replica starts from the seed's equilibrated state, so GROMACS'
# "you can probably ignore this warning" applies. `-maxwarn 1` was enough only for the seed's continuation start; a
# fresh-velocity start prints two, and GROMACS treats the second as fatal at that budget. A third warning still stops
# the stage.
mkdir -p prod
gmx grompp -f replica.mdp -p system.top -c start.gro -o prod/run.tpr -maxwarn "$(maxwarn 2)"
${MDRUN_LAUNCHER:-}gmx mdrun -deffnm prod/run ${MDRUN_FLAGS:--ntomp 8} -v

# The trajectory is `prod/run.xtc`, mdrun's own output. Nothing converts it here: every reader takes the frames it
# needs from it and gathers the molecules itself (the analyses at sample size, the Run view's series in-process).
