#!/bin/bash
# The osmotic series, end to end: one concentration at a time, in its own directory.
#
# The method is the paper's: the solute is confined to the middle of a fixed box by a flat-bottomed potential
# (2.52078 nm from the centre, 1000 kJ/mol/nm2 beyond it), pressure is coupled only in z, and the osmotic pressure
# comes from the force the solute exerts on those walls divided by the xy area. The force is NOT read from this run's
# pull machinery -- the analysis recomputes it from the trajectory -- so what this has to get right is the geometry:
# the box, the slab, and a reference whose centre of mass IS the box centre.
#
# **The series is one stage and N concentrations, and the two halves of that are this file's structure.** Invoked
# with no `OSMOTIC_CONDITION`, this script is the driver: it reads `conditions.json` and runs its conditions in the
# caller's order (one per selected GPU when the hardware schedule says so), recording each condition's outcome. A
# failed condition is a gap and the series carries on; the driver never ends early because one condition failed.
# Invoked with `OSMOTIC_CONDITION=<directory>`, it runs that one condition with the condition's own directory as its
# working directory. The process boundary is deliberate: a condition's exit code is its own outcome.
#
# **A condition that already finished is not entered again, and a condition that died resumes.** Each condition's
# `min/eq/md.cpt`, its `attempts.json` and a terminal `condition.json` live in its own directory. The driver skips a
# condition whose record says `complete`, so a second entry into the series -- which is what resuming the run does
# -- runs only what did not finish, and the retry inside a condition continues from that condition's own
# checkpoint rather than restarting it.
#
# Three choices from the paper, recorded rather than hidden:
#   * the initial configuration is built with polyply in two calls (solute in the slab-height box, then solvent in the
#     full box around the centred solute); see `osmotic_initial.build_condition`.
#   * the paper's systems are binary sugar-water. No ions are added, because the osmometry it compares against
#     measured salt-free solutions.
#   * the index file is written HERE and not by the adapter: the pull's groups are atom indices, and the indices are
#     not known until the molecules have been placed.
#
# This is the repository's own file (`detergent_validation/execution/scripts/osmotic_simulation.sh`), recorded in the run's
# `stage_scripts` by path and digest and run with the stage directory as its working directory. Nothing is stamped
# into a copy at prepare time.
#
# Inputs, in the stage directory:
#   conditions.json               the series this driver drives
#   conditions/<n>_<m>molal/      one per concentration: minimization.mdp eq.mdp md.mdp reference.itp,
#                                 osmotic_condition.json -- whose `paths` names the referenced solute files and the
#                                 installed Martini force field and solvents. Those live in the run's `inputs/` or
#                                 outside the repository, are never copied into the run, and are read from that record.
# Environment:
#   PYTHON, PROJECT_ROOT, MDRUN_LAUNCHER, MDRUN_FLAGS, MDRUN_HARDWARE, GROMACS, POLYPLY,
#   RUN_SETTING_OSMOTIC_ATTEMPTS_MAX, OSMOTIC_CONDITION, OSMOTIC_GPU
#   -- the last two are what the driver sets per condition (the directory it enters, and the GPU slot from
#   MDRUN_HARDWARE's `order`); POLYPLY is an optional explicit override of the tools-resolved polyply executable.
GROMACS="${GROMACS:-/usr/local/gromacs/2026.3/bin/gmx}"
CONDITIONS_MANIFEST="${CONDITIONS_MANIFEST:-conditions.json}"
CONDITIONS_DIRECTORY="${CONDITIONS_DIRECTORY:-conditions}"
# The run-injected flags, or the per-GPU flags from MDRUN_HARDWARE when the scheduler assigned this condition a GPU.
MDRUN_FLAGS_ACTIVE="${MDRUN_FLAGS:--ntomp 4}"
export PATH="$(dirname "$GROMACS"):$PATH"
set -euxo pipefail

# The interpreter the application runs under, and the checkout it imports. The executor sets both; a caller that
# runs this repository file by hand gets the checkout from its own location (the script lives under
# packages/validation/src/detergent_validation/execution/scripts/) when the import route below fails.
PYTHON="${PYTHON:-python}"
if [ -z "${PROJECT_ROOT:-}" ]; then
  PROJECT_ROOT="$("$PYTHON" -c 'from dashboard import paths; print(paths.PROJECT_ROOT)' 2>/dev/null || true)"
fi
if [ -z "${PROJECT_ROOT:-}" ]; then
  PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../../../.." && pwd)"
fi
REPO_ROOT="$PROJECT_ROOT"
export PYTHONPATH="$REPO_ROOT${PYTHONPATH:+:$PYTHONPATH}"

# One attempt's record, appended per attempt rather than written at the end, so it survives the condition being
# killed. Read back with `python -c "import json;print(json.load(open('attempts.json')))"`.
record_attempt() {
    "$PYTHON" - "$1" "$2" "$3" "$4" <<'PY'
import json
import os
import sys
from pathlib import Path

stage, attempt, resumed, outcome = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
path = Path('attempts.json')
data = json.loads(path.read_text()) if path.is_file() else {'attempts': []}
data.setdefault('attempts', []).append({
    'attempt': attempt,
    'stage': stage,
    'checkpoint': f'{stage}.cpt',
    'resumed': resumed == 'yes',
    'attempts_max': int(os.environ.get('OSMOTIC_ATTEMPTS_MAX', '3')),
    'outcome': outcome,
})
path.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
PY
}

# The pressure the condition's own trajectory implies, written beside the condition's outputs for the panel's
# reader. The pure-solvent control has no confined molecule and therefore no report by construction; a failed
# measurement is logged without turning a completed simulation into a failed condition.
publish_pressure() {
    "$PYTHON" - "$1" <<'PY'
import json
import sys
from pathlib import Path

directory = Path(sys.argv[1])
condition = json.loads((directory / 'osmotic_condition.json').read_text())
if int(condition.get('solute_molecules') or 0) <= 0:
    print('pressure: no solute in this condition, so there is no wall force to measure')
    raise SystemExit(0)
try:
    from detergent_validation.analysis.runs import osmotic_pressure
    report = osmotic_pressure.publish(directory)
except Exception as error:
    print(f'### osmotic pressure analysis failed: {error}', file=sys.stderr)
else:
    symmetry = report.get('symmetry')
    symmetry_text = f'{symmetry:.4f}' if symmetry is not None else 'n/a'
    print(f"pressure: {report['pressure_bar']:.3f} bar (symmetry {symmetry_text}, "
          f"{report['frames']} frames)")
PY
}

run_stage() {
    local stage="$1" attempt=1 resumed outcome
    while [ "$attempt" -le "$OSMOTIC_ATTEMPTS_MAX" ]; do
        if [ -f "$stage.cpt" ]; then resumed=yes; else resumed=no; fi
        if [ "$resumed" = no ]; then
            # Nothing to continue from: drop this stage's own partial output first, so the fresh run does not append
            # to a failed attempt's truncated trajectory and splice two runs into one file. Only the failed stage's
            # files are touched -- never another stage's, and never the tpr the grompp above just wrote.
            rm -f "$stage.trr" "$stage.xtc" "$stage.edr" "$stage.log" "$stage.gro"
        fi
        outcome=ok
        ${MDRUN_LAUNCHER:-}gmx mdrun -deffnm "$stage" -cpi "$stage.cpt" \
            ${PLUMED} ${MDRUN_FLAGS_ACTIVE} -v || outcome=failed
        record_attempt "$stage" "$attempt" "$resumed" "$outcome"
        if [ "$outcome" = ok ]; then return 0; fi
        echo "### $stage failed on attempt $attempt of $OSMOTIC_ATTEMPTS_MAX" >&2
        attempt=$((attempt + 1))
    done
    echo "### $stage failed after $OSMOTIC_ATTEMPTS_MAX attempts: the condition ends failed" >&2
    return 1
}

# The retry ceiling, read rather than stamped into the script: the executor exports the run's setting as
# `RUN_SETTING_OSMOTIC_ATTEMPTS_MAX`, and the generated `conditions.json` records it too -- so a run entered again
# from its own directory keeps the ceiling it was prepared with. `3` is the house ceiling (`attempts_max = 3` in
# `pdc.DEFAULTS` and the loop bound in `pdc_extension.py`), kept for a script run by hand.
OSMOTIC_ATTEMPTS_MAX="${OSMOTIC_ATTEMPTS_MAX:-${RUN_SETTING_OSMOTIC_ATTEMPTS_MAX:-}}"
if [ -z "$OSMOTIC_ATTEMPTS_MAX" ] && [ -f "$CONDITIONS_MANIFEST" ]; then
    OSMOTIC_ATTEMPTS_MAX="$("$PYTHON" -c "import json;print(json.load(open('$CONDITIONS_MANIFEST'))['attempts_max'])")"
fi
OSMOTIC_ATTEMPTS_MAX="${OSMOTIC_ATTEMPTS_MAX:-3}"
export OSMOTIC_ATTEMPTS_MAX

# -----------------------------------------------------------------------------------------------------------------
# One condition, or the series.
# -----------------------------------------------------------------------------------------------------------------
if [ -n "${OSMOTIC_CONDITION:-}" ]; then
cd "$OSMOTIC_CONDITION"

# When the scheduler assigned this condition a GPU from `MDRUN_HARDWARE`, use that GPU's flag set instead of the
# run-wide fallback. The hardware file is written by `workflow.run` for a multi-GPU run; a run without it keeps the
# old run-injected `MDRUN_FLAGS` path unchanged.
if [ -n "${OSMOTIC_GPU:-}" ]; then
    if [ -z "${MDRUN_HARDWARE:-}" ] || [ ! -f "$MDRUN_HARDWARE" ]; then
        echo "### OSMOTIC_GPU=$OSMOTIC_GPU names a GPU but MDRUN_HARDWARE is missing: ${MDRUN_HARDWARE:-unset}" >&2
        exit 1
    fi
    "$PYTHON" - "$MDRUN_HARDWARE" "$OSMOTIC_GPU" <<'PY'
import json
import shlex
import sys
from pathlib import Path

hardware = json.loads(Path(sys.argv[1]).read_text())
gpu = str(sys.argv[2])
entry = (hardware.get('gpus') or {}).get(gpu)
if not isinstance(entry, dict) or not isinstance(entry.get('flags'), str):
    raise SystemExit(f'GPU {gpu} has no flags in {sys.argv[1]}')
Path('gpu_flags.sh').write_text(
    'export MDRUN_FLAGS_ACTIVE=' + shlex.quote(entry['flags']) + '\n')
PY
    . ./gpu_flags.sh
fi

# The condition is active from here until the driver writes its terminal record below. The Runs list reads this
# record to show which conditions are running, on which GPU, since the driver's own stage log interleaves every
# active condition's output and cannot attribute a progress line to one concentration. Writing it before the build
# also covers the slow polyply placement, so a condition the reader sees as running is not only one already in
# mdrun; the terminal record merges the GPU and start time back in.
"$PYTHON" - "$PWD" "${OSMOTIC_GPU:-}" "$MDRUN_FLAGS_ACTIVE" <<'PY'
import datetime
import json
import re
import sys
from pathlib import Path

directory, gpu, flags = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
condition = json.loads((directory / 'osmotic_condition.json').read_text())
if not gpu:
    found = re.search(r'-gpu_id\s+(\d+)', flags)
    gpu = found.group(1) if found else ''
attempts_path = directory / 'attempts.json'
try:
    attempts = len(json.loads(attempts_path.read_text()).get('attempts') or [])
except (OSError, ValueError):
    attempts = 0
(directory / 'condition.json').write_text(json.dumps({
    'directory': directory.name,
    'molality': condition.get('molality_requested'),
    'molality_achieved': condition.get('molality_achieved'),
    'solute_molecules': condition.get('solute_molecules'),
    'dividing_area_nm2': condition.get('dividing_area_nm2'),
    'status': 'running',
    'gpu': gpu or None,
    'started_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
    'attempts': attempts,
}, indent=2, sort_keys=True) + '\n')
PY

# 1. The initial configuration, with polyply in its two steps. **Kept on a re-entry, not rebuilt**, because a failed
#    condition resumes from its checkpoint against the tpr made from these coordinates; a second random polyply
#    conformation would be a different starting system under the same checkpoint. The helper writes `placement.json`
#    last, so a half-built directory is retried from scratch.
if [ -f placement.json ] && [ -f solvated.gro ]; then
    echo "initial configuration already present: not built again"
    # A condition that failed before any dynamics checkpoint has no history to preserve.  Polyply's solvent pass
    # can leave a water bead inside a solute bead even though its coarse-resolution filter accepted the placement;
    # repair that starting structure before the minimization is rerun.  Once an equilibration or production
    # checkpoint exists the starting coordinates belong to the trajectory being resumed and must not be moved.
    if [ ! -f eq.cpt ] && [ ! -f md.cpt ]; then
        "$PYTHON" - "$PWD" <<'PY'
import sys
from pathlib import Path

from detergent_validation.execution.adapters import osmotic_initial

report = osmotic_initial.repair_placement(Path(sys.argv[1]))
print('placement: water safety floor %.3g nm, repositioned %d bead(s)'
      % (report['limit_nm'], report['repositioned']))
PY
    fi
else
    "$PYTHON" - "$PWD" <<'PY'
import os
import sys
from pathlib import Path

from detergent_validation.execution.adapters import osmotic_initial

workdir = Path(sys.argv[1])
placement = osmotic_initial.build_condition(workdir, executable=os.environ.get('POLYPLY') or None)
print('placement: polyply built %d solute molecules and %d water beads (requested %d)'
      % (placement['solute_molecules_placed'], placement['water_beads_placed'],
         placement['water_beads_requested']))
PY
fi

# 2. The topology: the force field, the solute, the reference and the water, with the counts between them.
#
#    **Written from Python, not a heredoc, and that is not style.** This was a `cat` heredoc with the molecule's own
#    name substituted into it by `$(python -c "...")`. A command substitution *inside* an unquoted heredoc is
#    expanded as the heredoc is read, and when it goes wrong bash executes the substituted text: the run that first
#    carried the PLUMED step reported "line 135: LIG1: command not found" and the script then stopped before
#    plumed.dat was ever written. A writer that cannot be re-parsed removes the class, not the instance.
"$PYTHON" - "$PWD" <<'PY'
import json
import os
import sys
from pathlib import Path

from detergent_validation.execution.adapters import osmotic

workdir = Path(sys.argv[1])
placement = json.loads((workdir / 'placement.json').read_text())
count = placement['solute_molecules_placed']
water = placement['water_atoms']
name = (workdir / 'solute_molecule.txt').read_text().strip()
condition = json.loads((workdir / 'osmotic_condition.json').read_text())
input_paths = condition['paths']
target = (condition.get('restraint') or {}).get('target')
# GROMACS resolves `#include` from the working directory, so the shared files are named relative to it: the record
# holds absolute paths because it is verified where the files live, and this is the one place they become an include.
include = {key: os.path.relpath(value, workdir) for key, value in input_paths.items()}
# **The per-bead method restrains a run-local copy of the solute topology, never the prepared store file.** The
# flat-bottom rows go on every physical bead (positive mass; a virtual site is constructed, not integrated), at the
# mechanism's own confinement and force constant. COM uses the original solute.itp. The pure-solvent control has
# no solute molecule to confine, so it keeps the original include and writes no unused restrained topology.
if target == 'bead' and count:
    topology = Path(input_paths['solute.itp']).read_text()
    (workdir / 'solute_restraint.itp').write_text(osmotic.solute_restraint_itp(
        topology, confinement_nm=condition['confinement_nm'],
        force_constant=condition['confinement_kj_mol_nm2']))
    solute_include = 'solute_restraint.itp'
else:
    solute_include = include['solute.itp']
# **A zero count is not written, and this is not tidiness.** `LIG1  0` in [ molecules ] makes grompp *segfault* --
# not refuse, crash -- because a moleculetype with bonded interactions and no copies has no edges to build. The
# pure-solvent control is exactly that case, so the entry is omitted and the file says why it is absent. The water
# count is what polyply actually built, reported in placement.json, not a second derivation here.
entries = [f'{name}  {count}'] if count else ['; no solute in this condition: the pure-solvent control']
entries.append('REFC  1')
if water:
    entries.append(f'W  {water}')
(workdir / 'system.top').write_text('\n'.join([
    # The force field, the solvents and the solute's own include are named relative to this working directory, so the
    # topology resolves them where the run references them and stays relocatable; only the reference bead and, for
    # per-bead, the generated restrained solute are beside the topology.
    f'#include "{include["force_field"]}"',
    '#include "reference.itp"',
    f'#include "{solute_include}"',
    f'#include "{include["martini_v3.0.0_solvents_v1.itp"]}"',
    '',
    '[ system ]',
    'osmotic condition',
    '',
    '[ molecules ]',
    *entries,
]) + '\n')
print('topology: %s; %d water beads; walls %s' % (entries[0] if count else 'no solute in this condition',
                                                water, target or 'plumed'))
PY

# 3. The index, now that the system is complete. **`System` must cover the solvated atoms**, and passing `-n` replaces
#     GROMACS's own group list rather than adding to it -- so an index written before solvation leaves every water
#     bead outside the thermostat and the first dynamics step fails with "1537 atoms are not part of any of the
#     T-Coupling groups". The pull's groups are the same indices either way: solvate appends.
#     **One group per solute molecule**, named MOL<i> to match the per-molecule coordinates the adapter wrote into the
#     mdps. The adapter used the *planned* count and this uses the *placed* count; if those ever diverge the index
#     cannot name a group the mdp asks for, and grompp says so rather than the run confining something unintended.
"$PYTHON" - "$PWD" <<'PY'
import json
import sys
from pathlib import Path

from detergent_validation.execution.adapters import osmotic

workdir = Path(sys.argv[1])
placement = json.loads((workdir / 'placement.json').read_text())
total = int((workdir / 'solvated.gro').read_text().splitlines()[1])
reference = placement['reference_atom']
(workdir / 'index.ndx').write_text(osmotic.index_groups(
    solute_atoms=range(1, reference), reference_atom=reference,
    solute_molecules=placement['solute_molecules_placed'],
    solvent_atoms=range(reference + 1, total + 1)))
print('index: System 1-%d, %d MOL groups, REFERENCE %d'
      % (total, placement['solute_molecules_placed'], reference))
PY

# 4. The stage's condition record learns the placed reference index, so the analysis can validate the wall file
#    against it. Only the stage copy is edited: the generated `inputs/conditions/<dir>/osmotic_condition.json` is
#    immutable provenance and still says `reference_atom: null` because prepare could not know the placed index.
"$PYTHON" - "$PWD" <<'PY'
import json
import sys
from pathlib import Path

workdir = Path(sys.argv[1])
placement = json.loads((workdir / 'placement.json').read_text())
path = workdir / 'osmotic_condition.json'
condition = json.loads(path.read_text())
condition.setdefault('restraint', {})['reference_atom'] = int(placement['reference_atom'])
path.write_text(json.dumps(condition, indent=2, sort_keys=True) + '\n')
print('condition record: restraint.reference_atom = %d' % placement['reference_atom'])
PY

# The wall mechanism: `com` (native pull), `bead` (native flat-bottom position restraints), or, for a record
# prepared before the native methods, no `target` -- the legacy PLUMED layout. The record is the one source; the
# runner does not infer the method from which files happen to exist.
TARGET="$("$PYTHON" -c 'import json; print((json.load(open("osmotic_condition.json")).get("restraint") or {}).get("target") or "plumed")')"

# 4c. The confinement. Native GROMACS methods write no PLUMED file and load no kernel: the pull coordinates are in
#     the mdp for `com`, and `solute_restraint.itp` plus the reference file carry `bead`. Old records keep the
#     reference-relative PLUMED walls they were prepared with.
if [ "$TARGET" = "com" ] || [ "$TARGET" = "bead" ]; then
    rm -f plumed.dat plumed_env.sh
    PLUMED=""
    echo "confinement: native GROMACS $TARGET"
else
#     The legacy PLUMED path: the paper's potential external to GROMACS. The coordinate is the *reference-relative*
#     z: each solute molecule's COM minus the one restrained REF bead's z, with `refcoord-scaling = all` keeping
#     that bead at the moving box centre. PLUMED evaluates the wall on that difference.
"$PYTHON" - "$PWD" <<'PY'
import json
import sys
from pathlib import Path

from detergent_validation.execution.adapters import osmotic_mdp

workdir = Path(sys.argv[1])
placement = json.loads((workdir / 'placement.json').read_text())
molecules = placement['solute_molecules_placed']
if molecules:
    reference = placement['reference_atom']
    (workdir / 'plumed.dat').write_text(osmotic_mdp.plumed_walls(
        solute_molecules=molecules, solute_atoms=range(1, reference),
        reference_atom=reference))
print('plumed: %d molecules confined relative to reference atom %d' % (molecules, reference))
PY

#     The pure-solvent control has nothing to confine, so it writes no file and passes no option: `plumed_walls`
#     refuses a zero molecule count rather than writing a wall on nothing, and PLUMED handed an empty file stops
#     mdrun. An `if` rather than `[ -f ... ] &&`, because a false test is a non-zero status and this script is
#     expected to reach the next line either way.
if [ -f plumed.dat ]; then PLUMED="-plumed plumed.dat"; else PLUMED=""; fi

#     **The kernel is loaded at run time, and GROMACS does not carry it.** This build is compiled *with* PLUMED
#     support but not against it: with no kernel on the machine, mdrun stops with "You are trying to use plumed, but
#     it is not available. Check your PLUMED_KERNEL environment variable." `workspace/config/tools.json` declares the entry
#     point, and `tools.plumed_environment` turns that into the two variables the load needs -- the kernel's path and
#     its library directory, appended after whatever is inherited. It contributes nothing when nothing is declared,
#     which is this repository's rule everywhere: the run then fails in mdrun saying exactly what is missing.
#     Written to a file and sourced rather than `eval`-ed from a command substitution, because a heredoc nested in
#     `$(...)` is precisely the construct that ran `LIG1` as a command two commits ago.
"$PYTHON" - <<'PY'
import shlex
from pathlib import Path

from dashboard.execution import tools

Path('plumed_env.sh').write_text(''.join(
    f'export {name}={shlex.quote(value)}\n'
    for name, value in tools.plumed_environment().items()))
print('plumed: ' + (Path('plumed_env.sh').read_text().strip() or 'no declaration, so no kernel is loaded'))
PY
. ./plumed_env.sh
fi

# The native mechanisms' reference coordinates: a high-precision .g96 whose named atoms sit at the stage box centre.
# `refcoord-scaling = all` then scales those reference positions with the box, so the wall reference follows it. For
# COM only the reference bead's z is reset (the pull measures against it); for per-bead every solute atom's z is reset
# so the layer is centred on the box centre rather than on that atom's starting position. `-c` stays the actual
# starting coordinates; only `-r` is this file.
make_reference() {
    local source="$1" output="$2"
    "$PYTHON" - "$source" "$output" "$TARGET" <<'PY'
import json
import sys
from pathlib import Path

from detergent_validation.execution.adapters import osmotic

source = Path(sys.argv[1])
target = sys.argv[3]
placement = json.loads(Path('placement.json').read_text())
reference = int(placement['reference_atom'])
if target == 'com':
    atoms = [reference]
elif target == 'bead':
    # Every solute atom, plus the reference bead: for the pure-solvent control there is no solute, and the
    # reference bead is still the one position-restraint target the reference file must place at the box centre.
    atoms = range(1, reference + 1)
else:
    raise SystemExit(f'no native reference is defined for wall target {target!r}')
Path(sys.argv[2]).write_text(osmotic.reference_g96(source.read_text(), atoms=atoms))
PY
}

# 5. The stages. `-n` names the one group the mdps refer to by name: `System`, for the thermostat and the barostat.
#    **Concurrency is what the pinning question was really about, and the answer is that it does not pay here.**
#    Four conditions at once measured, from PLUMED's own clock: ~291 ns/day each when all four shared cores 0-7,
#    ~130 spread across all 72, ~105 each on its own block of eight -- against **~2400 ns/day for one condition run
#    alone with `-pin on`**, which is what the 0.5 molal run measured over its whole 500 ns. So the aggregate falls
#    by roughly 4.6x when four run together, and no thread placement recovers it: a 2502-bead system pays a per-run
#    overhead that more runs cannot amortise. The machine's own numbers: 32 cores fully busy, the GPU at 13%, I/O
#    negligible -- the limit is neither cycles nor the accelerator.
#    `-pin on` is therefore restored, because serial with it is the only placement this machine has *measured* at
#    2400 ns/day. That measurement is also why **the conditions run one at a time inside this one run**: the same
#    number, read as an instruction rather than as an observation. See
#    `docs/plans/2026-10-06-osmotic-concentration-series.md` for the three-way comparison.
#    **The mdrun flags, measured rather than assumed.** Eight configurations on this system's own `md.tpr`, 0.5 ns
#    each: `-nb gpu` beat `-nb cpu` by 1.6x to 7x, and `-ntomp 4` beat every other thread count -- so `-nb gpu` was
#    right and the GPU is not idle because the flags are wrong. Then the same comparison with the confinement
#    PLUMED actually runs: **PLUMED costs a factor of three** (14255 -> 4782 ns/day at `-ntomp 4 -nb gpu`), which
#    is where the 500 ns conditions spend most of their wall clock, and `-ntomp 4` is still the best of the four
#    thread counts once it is loaded. `-ntomp 8` was the only flag worth changing, and it is worth ~1.5%: the bare
#    benchmark made it look like 6.7%.
#    Absolute rates from a 0.1-0.5 ns window are optimistic -- a short window is startup-dominated, and the same
#    system's 0.2 ns probe read 4577 against 2400 measured over a real 500 ns. The matrix ranks the options; only a
#    long run prices them.
#    **The index carries MOL<i> and REFERENCE, and the COM pull names them in the mdp**; the per-bead method restrains
#    the solute atoms directly in the topology and uses the box-centre reference, not the index groups. The legacy
#    PLUMED path reads its atoms from plumed.dat. The equilibration takes no `-t`: a steep
#    minimization writes no checkpoint -- it has no velocities to carry -- and passing min.cpt is "No such file or
#    directory" one step after the first mdrun this pipeline ever completed. Production *does* continue from the
#    equilibration's checkpoint, because that is where gen_vel went.
#    `-r` names the position restraints' reference coordinates. The native methods use a `.g96` generated from the
#    stage's starting structure with the named atoms' z set to the stage box centre (the reference bead for COM, all
#    solute atoms for per-bead); `refcoord-scaling = all` keeps those targets following the moving box. The legacy
#    PLUMED path keeps the starting structure as its reference. `-maxwarn 1` is for the
#    Berendsen barostat the paper's method
#    names -- GROMACS warns it is not a strictly correct ensemble, and here that warning is the method rather than a
#    mistake. More than one warning means something else is wrong, so the count stays at one.
#    **A failed mdrun is resumed from its own checkpoint, bounded at OSMOTIC_ATTEMPTS_MAX (default 3).** The
#    condition is one stage made of three mdrun calls, so the ceiling bounds *this condition's* attempts: one stage is
#    launched at most OSMOTIC_ATTEMPTS_MAX times, and the last failure ends the condition `failed`. The resume is
#    `-cpi`, the same flag the pdc extension stage continues with (`pdc_extension.py`: `mdrun -deffnm run -cpi
#    run.cpt`), and the two cases are not the same work:
#
#      * **a checkpoint exists** (`eq.cpt`, `md.cpt` -- mdrun writes one at its own interval) -- the stage died
#        mid-run, so the retry continues from the state it left rather than repeating what it had already
#        integrated. That is the case the retry exists for: a 500 ns production can die at 171 ns, and its sibling
#        condition of the same series survived the identical 500 ns, so the failure is stochastic rather than a
#        property of the inputs. **And it is the case a second entry into the series relies on**: the driver skips
#        the conditions that finished and re-enters the one that did not, whose `md.cpt` is still here.
#      * **no checkpoint exists** -- the stage died before mdrun wrote its first one, or before it ran at all. There
#        is nothing to continue *from*, so the stage restarts cleanly from its own tpr. GROMACS is explicit that a
#        missing checkpoint is not an error -- `gmx mdrun -h`: "if no checkpoint file is found, GROMACS just assumes a
#        normal run and starts from the first step of the .tpr file" -- and the retry must not fail on a file that
#        was never written. Minimization is always this case: `integrator = steep` writes no checkpoint, because a
#        minimization has no velocities to carry.
#    Every attempt is recorded in `attempts.json` -- the stage, the attempt number, the checkpoint, whether it
#    resumed and the outcome -- the shape `pdc_extension.py` writes.
if [ "$TARGET" = "com" ] || [ "$TARGET" = "bead" ]; then
    make_reference solvated.gro reference_min.g96
    REF_MIN=reference_min.g96
else
    REF_MIN=solvated.gro
fi
gmx grompp -f minimization.mdp -p system.top -c solvated.gro -r "$REF_MIN" -n index.ndx -o min.tpr -maxwarn 1
run_stage min
if [ "$TARGET" = "com" ] || [ "$TARGET" = "bead" ]; then
    make_reference min.gro reference_eq.g96
    REF_EQ=reference_eq.g96
else
    REF_EQ=min.gro
fi
gmx grompp -f eq.mdp -p system.top -c min.gro -r "$REF_EQ" -n index.ndx -o eq.tpr -maxwarn 1
run_stage eq
if [ "$TARGET" = "com" ] || [ "$TARGET" = "bead" ]; then
    make_reference eq.gro reference_prod.g96
    REF_PROD=reference_prod.g96
else
    REF_PROD=eq.gro
fi
gmx grompp -f md.mdp -p system.top -c eq.gro -r "$REF_PROD" -n index.ndx -t eq.cpt -o md.tpr -maxwarn 1
run_stage md

# 6. The trajectory the analysis reads, and the counts it should be told were actually built. The build predicted
#    them; a prediction is not a substitute for the number, and the difference is the whole reason molality is
#    reported as achieved rather than requested.
mkdir -p prod
printf 'System\n' | gmx trjconv -f md.xtc -s md.tpr -pbc mol -o prod/md_whole.xtc
"$PYTHON" - <<'PY'
import json
import re
from pathlib import Path

condition = json.loads(Path('osmotic_condition.json').read_text())
placement = json.loads(Path('placement.json').read_text())
topology = Path('system.top').read_text()
water = re.search(r'^W\s+(\d+)\s*$', topology, re.M)
water_built = int(water.group(1)) if water else 0
outside_water = int(condition.get('water_beads') or 0) - int(condition.get('slab_water_beads') or 0)
slab_water = water_built - outside_water
polyply = placement.get('polyply') or {}
built = {
    'water_beads_solvated': water_built,
    'slab_water_beads_solvated': slab_water,
    'water_beads_requested': placement.get('water_beads_requested'),
    'solute_molecules_placed': placement['solute_molecules_placed'],
    'solute_positions_preserved': placement.get('solute_positions_preserved'),
    'water_gate_met': water_built == placement.get('water_beads_requested'),
    'polyply_path': polyply.get('path'),
    'polyply_version': (polyply.get('version_output') or '').strip(),
}
if slab_water > 0:
    grams = slab_water * (condition['water_bead_mass'] / 1000.0) / 6.02214076e23
    built['molality_from_what_was_built'] = built['solute_molecules_placed'] / 6.02214076e23 / grams
Path('built.json').write_text(json.dumps(
    {'predicted': {'water_beads': condition['water_beads'],
                   'solute_molecules': condition['solute_molecules'],
                   'molality_achieved': condition['molality_achieved'],
                   'dividing_area_nm2': condition['dividing_area_nm2']},
     'actual': built}, indent=2, sort_keys=True) + '\n')
PY

# 7. The pressure the condition's own trajectory implies, written beside its outputs for the panel's reader.
publish_pressure "$PWD"

exit 0
fi

# -----------------------------------------------------------------------------------------------------------------
# The driver: every condition in the order `conditions.json` gives them.
# -----------------------------------------------------------------------------------------------------------------

# A condition's terminal record. Written for every condition the driver enters, so a second entry can tell a
# finished condition from one that never ran -- and so the reader has the outcome beside the condition's own files
# rather than only in this run's manifest.
record_condition() {
    "$PYTHON" - "$1" "$2" <<'PY'
import datetime
import json
import sys
from pathlib import Path

directory, status = Path(sys.argv[1]), sys.argv[2]
condition = json.loads((directory / 'osmotic_condition.json').read_text())
attempts = directory / 'attempts.json'
records = json.loads(attempts.read_text())['attempts'] if attempts.is_file() else []
try:
    previous = json.loads((directory / 'condition.json').read_text())
except (OSError, ValueError):
    previous = {}
(directory / 'condition.json').write_text(json.dumps({
    'directory': directory.name,
    'molality': condition['molality_requested'],
    'molality_achieved': condition['molality_achieved'],
    'solute_molecules': condition['solute_molecules'],
    'dividing_area_nm2': condition['dividing_area_nm2'],
    'status': status,
    'gpu': previous.get('gpu'),
    'started_at': previous.get('started_at'),
    'attempts': len(records),
    'ended_at': datetime.datetime.now(datetime.timezone.utc).isoformat(),
}, indent=2, sort_keys=True) + '\n')
PY
}

condition_status() {
    "$PYTHON" - "$1" <<'PY'
import json
import sys
from pathlib import Path

path = Path(sys.argv[1]) / 'condition.json'
try:
    print(json.loads(path.read_text()).get('status') or '')
except (OSError, ValueError):
    print('')
PY
}

echo "series: ceiling $OSMOTIC_ATTEMPTS_MAX attempts per condition; a failed condition is a gap and the series carries on"

failed=0
CONDITIONS="$("$PYTHON" -c "
import json
print(' '.join(condition['directory'] for condition in
               json.load(open('$CONDITIONS_MANIFEST'))['conditions']))")"
# A manifest that names nothing is refused rather than reported as a series that ran: the loop below would never
# execute, and `failed` would stay zero -- a green exit for a series that does not exist.
if [ -z "$CONDITIONS" ]; then
    echo "### $CONDITIONS_MANIFEST names no condition, so there is no series to run" >&2
    exit 1
fi

# The scheduler writes `MDRUN_HARDWARE` for a multi-GPU run: its order, CPU-safe concurrency and each GPU's flags.
# Read it into shell-safe variables; a single-GPU host or a run without the file keeps the old `MDRUN_FLAGS` path.
USE_HARDWARE=0
SCHEDULE_SLOTS=""
if [ -n "${MDRUN_HARDWARE:-}" ]; then
    if [ ! -f "$MDRUN_HARDWARE" ]; then
        echo "### MDRUN_HARDWARE points at $MDRUN_HARDWARE, which is not a file" >&2
        exit 1
    fi
    "$PYTHON" - "$MDRUN_HARDWARE" <<'PY'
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
    lines = ['USE_HARDWARE=0', 'SCHEDULE_SLOTS=']
else:
    if concurrency < 1:
        raise SystemExit(f'MDRUN_HARDWARE {path} has concurrency {concurrency}')
    slots = order[:min(concurrency, len(order))]
    for gpu in slots:
        entry = gpus.get(gpu)
        if not isinstance(entry, dict) or not isinstance(entry.get('flags'), str):
            raise SystemExit(f'MDRUN_HARDWARE {path} has no flags for GPU {gpu}')
    lines = ['USE_HARDWARE=1', 'SCHEDULE_SLOTS=' + shlex.quote(' '.join(slots))]
Path('gpu_schedule.sh').write_text('\n'.join(lines) + '\n')
PY
    . ./gpu_schedule.sh
    rm -f gpu_schedule.sh
fi

# Conditions on a pool of GPU slots. Each slot starts with one condition; when any condition ends, its GPU takes the
# next pending one. The parent counts failures; a child's exit status is its own outcome, exactly as in the
# sequential path.
run_conditions() {
    local directories=("$@")
    local slots=($SCHEDULE_SLOTS)
    local free_slots=("${slots[@]}")
    local next=0 active=0 total=${#directories[@]}
    local directory gpu pid finished status
    local -A directory_of_pid=() gpu_of_pid=()
    while [ "$next" -lt "$total" ] || [ "$active" -gt 0 ]; do
        while [ "${#free_slots[@]}" -gt 0 ] && [ "$next" -lt "$total" ]; do
            gpu="${free_slots[0]}"
            free_slots=("${free_slots[@]:1}")
            directory="${directories[$next]}"
            next=$((next + 1))
            echo "condition $directory: entering on GPU $gpu"
            (
                outcome=failed
                if OSMOTIC_CONDITION="$CONDITIONS_DIRECTORY/$directory" OSMOTIC_GPU="$gpu" bash "$0"; then
                    outcome=complete
                fi
                record_condition "$CONDITIONS_DIRECTORY/$directory" "$outcome"
                [ "$outcome" = complete ]
            ) &
            pid=$!
            directory_of_pid[$pid]="$directory"
            gpu_of_pid[$pid]="$gpu"
            active=$((active + 1))
        done
        if [ "$active" -eq 0 ]; then break; fi
        if wait -n -p finished; then status=0; else status=$?; fi
        directory="${directory_of_pid[$finished]}"
        gpu="${gpu_of_pid[$finished]}"
        unset 'directory_of_pid[$finished]' 'gpu_of_pid[$finished]'
        active=$((active - 1))
        free_slots+=("$gpu")
        if [ "$status" -ne 0 ]; then
            failed=$((failed + 1))
            echo "### the $directory condition ended failed; the series carries on and this is its gap" >&2
        fi
    done
}

if [ "${USE_HARDWARE:-0}" = 1 ]; then
    pending_dirs=()
    for directory in $CONDITIONS; do
        if [ ! -d "$CONDITIONS_DIRECTORY/$directory" ]; then
            echo "### $CONDITIONS_MANIFEST names $directory, which is not a directory in this stage" >&2
            exit 1
        fi
        if [ "$(condition_status "$CONDITIONS_DIRECTORY/$directory")" = complete ]; then
            echo "condition $directory already complete: not run again"
            if [ ! -s "$CONDITIONS_DIRECTORY/$directory/osmotic-pressure.json" ]; then
                publish_pressure "$CONDITIONS_DIRECTORY/$directory"
            fi
            continue
        fi
        pending_dirs+=("$directory")
    done
    if [ "${#pending_dirs[@]}" -gt 0 ]; then
        run_conditions "${pending_dirs[@]}"
    fi
else
    for directory in $CONDITIONS; do
        if [ ! -d "$CONDITIONS_DIRECTORY/$directory" ]; then
            echo "### $CONDITIONS_MANIFEST names $directory, which is not a directory in this stage" >&2
            exit 1
        fi
        if [ "$(condition_status "$CONDITIONS_DIRECTORY/$directory")" = complete ]; then
            # Already finished, in this entry into the stage or in an earlier one: it is not run again. This is what
            # makes a second entry into the series a resume -- the conditions that survived are exactly the ones the
            # retry does not repeat.
            echo "condition $directory already complete: not run again"
            if [ ! -s "$CONDITIONS_DIRECTORY/$directory/osmotic-pressure.json" ]; then
                publish_pressure "$CONDITIONS_DIRECTORY/$directory"
            fi
            continue
        fi
        echo "condition $directory: entering"
        outcome=failed
        if OSMOTIC_CONDITION="$CONDITIONS_DIRECTORY/$directory" bash "$0"; then
            outcome=complete
        fi
        record_condition "$CONDITIONS_DIRECTORY/$directory" "$outcome"
        if [ "$outcome" = complete ]; then
            continue
        fi
        failed=$((failed + 1))
        echo "### the $directory condition ended failed; the series carries on and this is its gap" >&2
    done
fi

if [ "$failed" -gt 0 ]; then
    echo "### the series ran to its end with $failed condition(s) failed: see each one's condition.json" >&2
    exit 1
fi
echo "### the series completed: every condition ended complete"
