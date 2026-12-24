#!/bin/bash
set -euxo pipefail
# A resumed stage names the checkpoint of this stage's own mdrun. The build, the solvation and the two equilibration
# legs already happened in this directory, so only the production leg re-runs -- appending to the trajectory it was
# writing rather than replacing it. The post-processing after the `if` runs for both paths, because the assessment
# and SASA stages require `prod/lig_CG.*` whether the production leg was fresh or resumed.
if [ -n "${MDRUN_CONTINUE:-}" ]; then
  ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm CG_prod -cpi "$MDRUN_CONTINUE" -append ${MDRUN_FLAGS:--ntomp 8} -v
else
# The interpreter the application runs under, and the checkout it imports from; the water box below is a published
# file read where it lives, so nothing has to be linked or copied into the stage.
PYTHON="${PYTHON:-python}"
PROJECT_ROOT="${PROJECT_ROOT:-$(cd "$(dirname "$0")/../../.." && pwd)}"
export PYTHONPATH="$PROJECT_ROOT${PYTHONPATH:+:$PYTHONPATH}"
# The mdrun budget, the device and the scheme choices arrive as environment, because these stages are scripts
# rather than commands the adapter generates: MDRUN_LAUNCHER is an mpirun prefix or empty, MDRUN_FLAGS the
# equilibration/production flags and MDRUN_FLAGS_AUTO the minimisation ones. The default below is the case with
# no executor and no device named -- threads only -- because the device is decided in one place
# (`aa.mdrun_command_flags`, from `mdrun_gpu`) and a second copy here would be a second opinion about which GPU
# this run used. The minimisation reads AUTO so the Other run options cannot reach it.
# No -ntmpi anywhere: /usr/local/gromacs/2026.3/bin/gmx is a symlink to gmx_mpi, an MPI build with no
# thread-MPI, where that flag aborts mdrun before the first step. -ntomp is valid for both builds.
# Fitted output is copied forward; the seed topology and reference stay immutable.
cp ../3_initial_CG/$FINAL_ITP $FINAL_ITP
# ff_inter can fit numerically extreme bond force constants that make the
# short draft system unstable. Cap only pathological fitted bonds before the
# exploratory CG run; the original fitted topology remains preserved upstream.
"$PYTHON" - "$FINAL_ITP" <<'PY'
from pathlib import Path
import sys
if Path('../2_mapping/ring_targets.json').is_file():
    raise SystemExit(0)  # paper topology retains fitted link constants; no silent capping
p = Path(sys.argv[1])
lines = p.read_text().splitlines()
in_bonds = False
for i, line in enumerate(lines):
    s = line.split(';', 1)[0].split()
    if line.strip().startswith('['):
        in_bonds = line.strip().lower() == '[ bonds ]'
    elif in_bonds and len(s) >= 5 and s[0].isdigit() and s[1].isdigit():
        try:
            if float(s[4]) > 50000:
                s[4] = '50000'
                comment = (' ;' + line.split(';', 1)[1]) if ';' in line else ''
                lines[i] = ' '.join(s) + comment
        except ValueError:
            pass
p.write_text('\n'.join(lines) + '\n')
PY
cp system_EMPTY.top system.top
CG_START=../2_mapping/mapped.gro
if [ -f ../2_mapping/mapped_scaled.gro ]; then CG_START=../2_mapping/mapped_scaled.gro; fi
gmx editconf -f "$CG_START" -c -d 1.5 -bt dodecahedron -o boxed.gro
"$PYTHON" -m dashboard.execution.scripts.insane_solvate --structure boxed.gro --topology system.top --output solvated.gro
gmx grompp -f inputs/CG_min.mdp -p system.top -c solvated.gro -o CG_min.tpr
${MDRUN_LAUNCHER:-}gmx mdrun -deffnm CG_min ${MDRUN_FLAGS_AUTO:--ntomp 8} -v
gmx grompp -f inputs/CG_equil.mdp -p system.top -c CG_min.gro -o CG_equil.tpr -maxwarn 1
${MDRUN_LAUNCHER:-}gmx mdrun -deffnm CG_equil ${MDRUN_FLAGS:--ntomp 8} -v
gmx grompp -f inputs/CG_prod.mdp -p system.top -c CG_equil.gro -t CG_equil.cpt -o CG_prod.tpr -maxwarn 1
${MDRUN_LAUNCHER:-}gmx mdrun -deffnm CG_prod ${MDRUN_FLAGS:--ntomp 8} -v
fi
# Both paths produce the stage outputs the assessment and SASA stages require.
mkdir -p prod
rm -f prod/lig_CG.gro prod/lig_CG.tpr prod/lig_CG.xtc
printf "$MOLECULE_TYPE\n$MOLECULE_TYPE\n" | gmx trjconv -f CG_prod.xtc -s CG_prod.tpr -pbc mol -center -o prod/lig_CG.xtc
printf "$MOLECULE_TYPE\n" | gmx convert-tpr -s CG_prod.tpr -o prod/lig_CG.tpr
printf 'System\n' | gmx trjconv -f prod/lig_CG.xtc -s prod/lig_CG.tpr -dump 0 -o prod/lig_CG.gro
