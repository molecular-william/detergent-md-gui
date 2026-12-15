#!/bin/bash
set -euxo pipefail
# The interpreter the application runs under, and the checkout it imports from. A stage runs with the stage directory
# as its working directory, so the two helpers are repository modules reached through `-m`, not files beside the
# script: the run records their paths and digests instead of carrying copies.
PYTHON="${PYTHON:-python}"
REPO_ROOT="${PROJECT_ROOT:-$(cd "$(dirname "$0")/../../.." && pwd)}"
export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"
# GRO supplies ligand atom order/residue names; TPR 138 is unsupported by MDAnalysis 2.10.
# XTC positions are molecule-whole from GROMACS. ITP supplies interaction connectivity.
# The ring pass runs for every mapping: a mapping with no rings has nothing to expand (`ring_targets.json` is absent
# and `prepare_ring_constraints.py` returns). After the fit, the refinement follows the mapping's torsion model
# (`bonded_options.torsion_model`, the mapping's own switch -- D4a) and always writes a pure sugar oligomer's
# ring-to-ring dihedral as one proper periodic term (funct 1, multiplicity 1). The `BOND_STATE.itp` path that used to
# short-circuit this script is gone with the run control that staged one: nothing hands a run a pre-fitted topology
# any more (D1).
# A fit starting from a stored base revision (manual or initial) owns its constraints and edited values: the
# mapping's ring-target pass would overwrite a manual constraint edit, so it runs only on the fresh-seed path.
if [ "${FIT_BASE_REVISION:-}" != "1" ]; then
"$PYTHON" -m dashboard.execution.scripts.prepare_ring_constraints
fi
gmx grompp -f initial.mdp -p topol.top -c ../2_mapping/mapped.gro -o mapped.tpr
# This bundled FF version has no -itp-only switch. Use the AA temperature, rounded: this version's
# -temperature argument is an int, and it feeds a Boltzmann inversion, so a fractional run temperature (303.15 K)
# is rounded for this one argument while the manifest and the MDPs keep the value as written. The number is the
# run's own setting, arriving as environment: this file is the same file for every run.
FIT_TEMPERATURE=$(printf '%.0f' "${RUN_SETTING_TEMPERATURE_K:-300}")
# `-constraints` is the fitted force constant above which ff_inter writes a bond as a constraint instead of a
# bond. FF's own default is 10000; this file used to pass 1000000000, which disables the conversion for every
# bond -- so the DDM link FF fitted at k=12964.8 stayed harmonic at a 20 fs timestep and the run died at ~200 ps
# (ring arms 860eb013a82c and e08dc53410f9). The panel's constraint threshold arrives as environment, exactly as
# the temperature does; a caller that names none keeps FF's own default.
CONSTRAINTS_THRESHOLD="${RUN_SETTING_CONSTRAINTS_THRESHOLD:-10000}"
ff_inter -f ../2_mapping/mapped.xtc -s ../2_mapping/mapped.gro -i "$INITIAL_ITP" -temperature "$FIT_TEMPERATURE" -constraints "$CONSTRAINTS_THRESHOLD" -dists -plots -dist-matrix
"$PYTHON" -m dashboard.execution.scripts.refine_bonded
