#!/bin/bash
# Run-local SwissParam/CHARMM reference; retain all logs and full-system outputs.
#
# The mdrun budget, the device and the scheme choices arrive as environment, from the one builder that reads
# `mdrun_gpu` (`aa.mdrun_command_flags`): MDRUN_LAUNCHER is an mpirun prefix or empty, MDRUN_FLAGS_AUTO the
# minimisation bracket (schemes forced to auto), MDRUN_FLAGS the equilibration bracket, and MDRUN_FLAGS_PME the
# dynamics bracket (PME on the GPU, which this launcher has always asked for). The
# defaults are the case with no executor and no device named -- threads only -- because a device written here
# would be a second opinion about which GPU the run used.
#
# No -ntmpi anywhere: /usr/local/gromacs/2026.3/bin/gmx is a symlink to gmx_mpi, an MPI build with no
# thread-MPI, where that flag aborts mdrun before the first step. -ntomp is valid for both builds; extra ranks
# need mpirun, which MDRUN_LAUNCHER supplies.
set -euxo pipefail
# A resumed stage names the checkpoint of this stage's production mdrun. The minimisation and equilibration legs in
# front of it already happened, so only that leg re-runs -- appending to the trajectory it was writing rather than
# replacing it. The dynamics bracket is `MDRUN_FLAGS_PME`, the one the fresh production mdrun takes. The
# post-processing after the `if` runs for both paths, writing the `prod/lig.*` outputs downstream stages require.
if [ -n "${MDRUN_CONTINUE:-}" ]; then
  ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm 3-run -cpi "$MDRUN_CONTINUE" -append ${MDRUN_FLAGS_PME:--ntomp 8} -v
else
cp system_EMPTY.top system.top
gmx editconf -f molecule.pdb -d 1.5 -c -bt dodecahedron -o boxed.gro
gmx grompp -f em.mdp -c boxed.gro -p system.top -o vacuum.tpr
${MDRUN_LAUNCHER:-}gmx mdrun -deffnm vacuum ${MDRUN_FLAGS_AUTO:--ntomp 8} -v
gmx solvate -cp vacuum.gro -cs spc216.gro -p system.top -o solvated.gro
gmx grompp -f em.mdp -c solvated.gro -p system.top -o 1-em.tpr
${MDRUN_LAUNCHER:-}gmx mdrun -deffnm 1-em ${MDRUN_FLAGS_AUTO:--ntomp 8} -v
gmx grompp -f eq.mdp -c 1-em.gro -p system.top -o 2-eq.tpr
${MDRUN_LAUNCHER:-}gmx mdrun -deffnm 2-eq ${MDRUN_FLAGS_PME:--ntomp 8} -v
gmx grompp -f run.mdp -c 2-eq.gro -t 2-eq.cpt -p system.top -o 3-run.tpr
${MDRUN_LAUNCHER:-}gmx mdrun -deffnm 3-run ${MDRUN_FLAGS_PME:--ntomp 8} -v
fi
# Both paths produce the stage outputs every downstream stage requires.
mkdir -p prod
rm -f prod/lig.gro prod/lig.tpr prod/lig.xtc
printf 'LIG1\nLIG1\n' | gmx trjconv -f 3-run.xtc -s 3-run.tpr -pbc mol -center -o prod/lig.xtc
printf 'LIG1\n' | gmx convert-tpr -s 3-run.tpr -o prod/lig.tpr
printf 'System\n' | gmx trjconv -f prod/lig.xtc -s prod/lig.tpr -dump 0 -o prod/lig.gro
