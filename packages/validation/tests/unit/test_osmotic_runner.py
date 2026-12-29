"""The osmotic runner: a condition resumes from its own checkpoint, and the series drives its conditions.

Three subjects, and they are different:

* **What the runner executes.** Read off the script's own non-comment lines, because the script legitimately
  names the flag it must pass in the comment that explains why -- an assertion on the whole file would pass on a
  change that removed the flag.
* **What one condition does.** A stub `gmx` fails the equilibration every time, writing a checkpoint as it dies;
  the condition's own entry into the runner then has to end `failed` after three attempts with no fourth launch.
* **What the series does.** The stage is one driver over N condition directories. A condition that fails does
  not take the ones after it with it -- the series always carries on and records the gap -- and a condition that
  already finished is not entered again, which is what makes a second entry into the series a *resume* rather than
  a restart.

The stub writes `eq.cpt` because that is what a real equilibration does when it dies mid-run, and it is the only
way to exercise *both* branches: attempt 1 has no checkpoint (restart cleanly) and attempts 2 and 3 resume. The
single question a stub cannot answer is whether GROMACS itself integrates -- it does not here, and these tests do
not claim it: the subject is the runner's control flow, not the engine.
"""
import json
import os
import subprocess
from pathlib import Path

import pytest
from detergent_validation.execution.adapters import osmotic, osmotic_initial

SCRIPTS = Path(osmotic.__file__).resolve().parents[1] / 'scripts'
MAPPING = {'beads': [{'name': 'S1A', 'type': 'SP1r', 'atoms': [1, 2, 3]},
                     {'name': 'S1B', 'type': 'SP4r', 'atoms': [4, 5, 6]},
                     {'name': 'S1C', 'type': 'SP1r', 'atoms': [7, 8, 9]},
                     {'name': 'VS1', 'type': 'TC4', 'atoms': []}]}

#: A stub engine. `mdrun` records each launch, naming the condition directory it is working in, and fails the
#: equilibration of the conditions named in `$STUB_FAIL` after writing that condition's checkpoint. Every other
#: subcommand succeeds; `trjconv` writes the file it was asked for, because the stage's own output check reads it.
STUB = r'''#!/bin/sh
sub="$1"
condition="$(basename "$PWD")"
case "$sub" in
  grompp) exit 0 ;;
  trjconv)
    shift
    out=""
    while [ $# -gt 0 ]; do
      [ "$1" = -o ] && out="$2"
      shift
    done
    if [ -n "$out" ]; then
      python - "$out" <<'PY'
import sys
from pathlib import Path
import MDAnalysis as mda

target = Path(sys.argv[1])
target.parent.mkdir(parents=True, exist_ok=True)
universe = mda.Universe('solvated.gro')
with mda.Writer(str(target), universe.atoms.n_atoms) as writer:
    for _ in range(3):
        writer.write(universe.atoms)
PY
    fi
    exit 0
    ;;
  mdrun)
    stage="$3"                       # $2 is -deffnm, $3 the stage
    echo "$condition:$stage" >> "$STUB_DIR/mdrun_calls"
    echo "$condition:$stage:$*" >> "$STUB_DIR/mdrun_args"
    # A real mdrun writes the stage's final coordinates, which the next stage uses as its starting point and
    # from which the native mechanism builds its reference file.
    cp solvated.gro "$stage.gro"
    if [ "$stage" = eq ]; then
      : > "$STUB_DIR/$condition.eq.started"
      if [ "$condition" = "${STUB_BLOCK_CONDITION:-}" ]; then
        for attempt in $(seq 1 100); do
          [ -f "$STUB_DIR/${STUB_WAIT_CONDITION}.eq.started" ] && break
          sleep 0.05
        done
        if [ ! -f "$STUB_DIR/${STUB_WAIT_CONDITION}.eq.started" ]; then
          echo "$condition never saw ${STUB_WAIT_CONDITION} start while it was still running" >&2
          exit 1
        fi
      fi
    fi
    if [ "$stage" = eq ] && echo ",$STUB_FAIL," | grep -q ",$condition,"; then : > eq.cpt; exit 1; fi
    exit 0
    ;;
  *) exit 0 ;;
esac
'''

#: A stub polyply. It reads the topology the helper wrote (the molecule entries and the solute `.itp` atoms),
#: generates a deterministic solute slab on the first call, copies the supplied centred solute coordinates on the
#: second while appending the requested water beads, and records every invocation. `STUB_POLYPLY_SKIP_WATER` drops
#: that many water beads to exercise the achieved-count refusal.
POLYPLY_STUB = r'''#!/usr/bin/env python3
import json
import os
import re
import sys
from pathlib import Path

args = sys.argv[1:]
if '--version' in args:
    print('polyply version 1.8.0-stub')
    sys.exit(0)
if not args or args[0] != 'gen_coords':
    sys.exit('unsupported polyply invocation: ' + ' '.join(args))


def option(name):
    return args[args.index(name) + 1] if name in args else None


top = Path(option('-p'))
out = Path(option('-o'))
coord = Path(option('-c')) if option('-c') else None
box = [float(args[args.index('-box') + i]) for i in (1, 2, 3)]
text = top.read_text()
includes = re.findall(r'^#include\s+"([^"]+)"', text, re.M)
entries = []
in_molecules = False
for line in text.splitlines():
    stripped = line.split(';', 1)[0].strip()
    if stripped.startswith('['):
        in_molecules = stripped.replace(' ', '').lower() == '[molecules]'
        continue
    if in_molecules and stripped:
        parts = stripped.split()
        entries.append((parts[0], int(parts[1])))
solute_count = sum(count for name, count in entries if name != 'W')
water_count = sum(count for name, count in entries if name == 'W')


def atoms_in_solute_itp():
    for inc in reversed(includes):
        path = Path(inc)
        if not path.is_absolute():
            path = (top.parent / inc).resolve()
        if not path.is_file():
            continue
        in_atoms = False
        found = 0
        for line in path.read_text().splitlines():
            stripped = line.split(';', 1)[0].strip()
            if stripped.startswith('['):
                in_atoms = stripped.replace(' ', '').lower() == '[atoms]'
                continue
            if in_atoms and stripped:
                found += 1
        if found:
            return found
    return 0


solute_lines = []
if coord is not None:
    coord_lines = coord.read_text().splitlines()
    n = int(coord_lines[1].strip())
    solute_lines = coord_lines[2:2 + n]
else:
    per = atoms_in_solute_itp() if solute_count else 0
    serial = 0
    for mol in range(solute_count):
        for atom in range(per):
            serial += 1
            label = f'B{atom + 1:02d}'
            x = 0.5 + ((mol * per + atom) * 0.17) % max(0.1, box[0] - 1.0)
            y = 0.5 + ((mol * per + atom) * 0.29) % max(0.1, box[1] - 1.0)
            z = 0.5 + ((mol * per + atom) * 0.41) % max(0.1, box[2] - 1.0)
            solute_lines.append(f'{1:5d}{"LIG":<5}{label:<5}{serial:5d}{x:8.3f}{y:8.3f}{z:8.3f}')

skip_water = int(os.environ.get('STUB_POLYPLY_SKIP_WATER', '0'))
water_lines = []
for j in range(max(0, water_count - skip_water)):
    serial = len(solute_lines) + j + 1
    x = (j * 0.37) % max(0.1, box[0] - 0.2)
    y = (j * 0.53) % max(0.1, box[1] - 0.2)
    z = (j * 0.71) % max(0.1, box[2] - 0.2)
    water_lines.append(f'{1:5d}{"W":<5}{"W":<5}{serial:5d}{x:8.3f}{y:8.3f}{z:8.3f}')
lines = solute_lines + water_lines
out.write_text('\n'.join(['stub polyply ' + ' '.join(args), f'{len(lines):5d}', *lines,
                          ''.join(f'{value:10.5f}' for value in box)]) + '\n')
calls = Path(os.environ['STUB_DIR']) / 'polyply_calls'
with calls.open('a') as handle:
    handle.write(json.dumps({'args': args, 'solute': len(solute_lines), 'water': len(water_lines)}) + '\n')
'''


def _executed_lines(text):
    """The lines the shell actually runs, with the comment lines that explain them stripped out."""
    return [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith('#')]


def _solute_root(tmp_path):
    root = tmp_path / 'solute'
    root.mkdir()
    (root / 'solute.gro').write_text('a written molecule\n    2\n'
                                     '    1LIG1   B01    1   1.000   1.000   1.000\n'
                                     '    1LIG1   B02    2   1.260   1.000   1.000\n'
                                     '   4.00000   4.00000   4.00000\n')
    (root / 'solute.itp').write_text('[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n'
                                     '1  SP1r  1  LIG1  B01  1  0.0  36.0\n'
                                     '2  SP1r  1  LIG1  B02  1  0.0  36.0\n')
    # A tile with a real second atom line: the runner reads `lines[2]` out of this file to make its one-bead
    # insertion template, so a one-line placeholder stops the script before it ever reaches a stage.
    (root / 'water.gro').write_text('a water tile\n    2\n'
                                    '    1W   W01    1   1.000   1.000   1.000\n'
                                    '    1W   W02    2   1.500   1.500   1.500\n'
                                    '   3.64428   3.64428   3.64428\n')
    (root / 'martini_v3.0.0_solvents_v1.itp').write_text('placeholder\n')
    return root


def _prepare(tmp_path, molalities, **settings):
    """A prepared series on disk, with the stub engine beside it."""
    osmotic.prepare(tmp_path, {'molecule_id': 'Maltose', 'solute_root': str(_solute_root(tmp_path)),
                               'mapping_snapshot': MAPPING,
                               'settings': dict({'molalities': molalities}, **settings),
                               'profile': 'standard'})
    stub = tmp_path / 'gmx'
    stub.write_text(STUB)
    stub.chmod(0o755)
    poly = tmp_path / 'polyply'
    poly.write_text(POLYPLY_STUB)
    poly.chmod(0o755)
    return stub


def _run(tmp_path, failing=(), **environment):
    """Run the series stage for real, with the stub standing in for GROMACS and polyply.

    The stage runs the repository script, as the executor does -- `stage_scripts` names it and the stage directory is
    the working directory. It runs under the checkout's virtualenv, which is where the real executor points
    `python` (`tools.search_path` puts `.venv/bin` first), and the runner derives the checkout from the environment
    the executor sets or, by hand, from its own location.
    """
    from dashboard import paths

    stage = tmp_path / 'stages' / '01_simulate'
    venv = paths.PROJECT_ROOT / '.venv' / 'bin'
    env = {**os.environ, 'GROMACS': str(tmp_path / 'gmx'), 'POLYPLY': str(tmp_path / 'polyply'),
           'MDRUN_LAUNCHER': '', 'STUB_DIR': str(tmp_path), 'STUB_FAIL': ','.join(failing),
           'PATH': f'{venv}:{os.environ["PATH"]}'}
    env.pop('MDRUN_HARDWARE', None)
    env.update(environment)
    return subprocess.run(['bash', str(SCRIPTS / 'osmotic_simulation.sh')], cwd=stage, capture_output=True,
                          text=True, check=False, env=env)


def _launches(tmp_path):
    path = tmp_path / 'mdrun_calls'
    return path.read_text().split() if path.is_file() else []


def _condition(tmp_path, directory):
    return tmp_path / 'stages' / '01_simulate' / 'conditions' / directory


def _status(tmp_path, directory):
    """The condition's own terminal record, which is what a second entry into the series reads."""
    path = _condition(tmp_path, directory) / 'condition.json'
    return json.loads(path.read_text())['status'] if path.is_file() else None


def _polyply_calls(tmp_path):
    path = tmp_path / 'polyply_calls'
    return [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else []


def _mdrun_args(tmp_path):
    path = tmp_path / 'mdrun_args'
    return path.read_text().splitlines() if path.is_file() else []


def test_the_runner_reads_its_ceiling_and_checkout_from_the_environment_and_the_run_record():
    """No per-run value is stamped into the repository script: the executor's variables and the run's own record
    carry them, so the file that runs is the file the manifest recorded."""
    executed = _executed_lines((SCRIPTS / 'osmotic_simulation.sh').read_text())
    text = '\n'.join(executed)

    assert 'RUN_SETTING_OSMOTIC_ATTEMPTS_MAX' in text
    assert 'PYTHON="${PYTHON:-python}"' in executed
    assert 'PROJECT_ROOT' in text, 'the checkout is read from the executor, not stamped'
    assert 'REPO_ROOT="."' not in text, 'the old prepare-time stamp must be gone'


def test_the_runner_resumes_a_failed_stage_from_its_own_checkpoint():
    """`-cpi <stage>.cpt` is how the pdc extension stage continues, and it is how this runner must.

    Asserted on the executed lines rather than the whole file, because the comment beside the flag names it: a bare
    `'-cpi' in text` would pass on a runner that documented the flag and never passed it.
    """
    executed = _executed_lines((SCRIPTS / 'osmotic_simulation.sh').read_text())
    mdrun = [line for line in executed if 'mdrun' in line]

    assert mdrun, 'the runner launches mdrun'
    for line in mdrun:
        assert '-cpi ' in line, line
        assert '-cpi "$stage.cpt"' in line, line
    # The comment that says what a missing checkpoint means is part of the artefact and stays.
    script = (SCRIPTS / 'osmotic_simulation.sh').read_text()
    assert 'if no checkpoint file is found' in script


@pytest.mark.slow
def test_the_third_failure_ends_the_condition_and_no_fourth_mdrun_is_launched(tmp_path):
    """The ceiling is the condition's, not the stage's: three launches of the failing stage and no more."""
    _prepare(tmp_path, [1.0])
    result = _run(tmp_path, failing=('00_1molal',))

    launches = _launches(tmp_path)
    assert launches == ['00_1molal:min', '00_1molal:eq', '00_1molal:eq', '00_1molal:eq'], launches
    assert result.returncode != 0, 'a condition whose equilibration never succeeds ends the series failed'

    attempts = json.loads((_condition(tmp_path, '00_1molal') / 'attempts.json').read_text())['attempts']
    equilibration = [record for record in attempts if record['stage'] == 'eq']
    assert [record['attempt'] for record in equilibration] == [1, 2, 3]
    assert [record['resumed'] for record in equilibration] == [False, True, True], (
        'attempt 1 found no checkpoint and restarted; the two after it resumed the one the failure wrote')
    assert all(record['checkpoint'] == 'eq.cpt' for record in equilibration)
    assert all(record['outcome'] == 'failed' for record in equilibration)
    assert all(record['attempts_max'] == osmotic.DEFAULTS['osmotic_attempts_max'] for record in attempts)
    assert [record['stage'] for record in attempts] == ['min', 'eq', 'eq', 'eq']
    assert attempts[0]['outcome'] == 'ok', 'the minimization succeeded and is recorded as such'
    assert _status(tmp_path, '00_1molal') == 'failed'


@pytest.mark.slow
def test_a_series_runs_its_conditions_one_at_a_time_in_order(tmp_path):
    """One at a time is the stage's own loop: each condition's three stages, then the next condition."""
    _prepare(tmp_path, [0.5, 1.0])
    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr[-2000:]
    assert _launches(tmp_path) == ['00_0.5molal:min', '00_0.5molal:eq', '00_0.5molal:md',
                                   '01_1molal:min', '01_1molal:eq', '01_1molal:md']
    assert [_status(tmp_path, name) for name in ('00_0.5molal', '01_1molal')] == ['complete', 'complete']


@pytest.mark.slow
def test_a_failed_condition_does_not_take_the_conditions_after_it_with_it(tmp_path):
    """The series always carries on, and in one run it is the driver that has to honour it.

    The failed condition is *recorded* -- it is the gap the reader shows -- and the ones after it still run.
    """
    _prepare(tmp_path, [0.5, 1.0, 1.5])
    result = _run(tmp_path, failing=('01_1molal',))

    assert [_status(tmp_path, name) for name in ('00_0.5molal', '01_1molal', '02_1.5molal')] == \
           ['complete', 'failed', 'complete']
    assert '02_1.5molal:md' in _launches(tmp_path), 'the condition after the failure ran'
    assert result.returncode != 0, 'the series ran to its end, and one of its conditions failed'


@pytest.mark.slow
def test_a_condition_that_already_finished_is_not_run_again_and_a_failed_one_resumes(tmp_path):
    """The whole point of a checkpoint per concentration, in one flow.

    A second entry into the series -- which is what resuming the run does -- enters only the condition that did
    not finish: the completed ones are skipped by their own record, and the failed one continues from the
    checkpoint its failure wrote rather than repeating what it had already integrated.

    `min` runs again inside the condition, and that is the documented ceiling rather than a leak: a steep
    minimization writes no checkpoint (it has no velocities to carry), so there is nothing for it to continue
    from. The equilibration and the production -- where a 500 ns condition spends its wall clock -- do resume.
    """
    _prepare(tmp_path, [0.5, 1.0])
    _run(tmp_path, failing=('00_0.5molal',))
    first = _launches(tmp_path)
    assert first == ['00_0.5molal:min', '00_0.5molal:eq', '00_0.5molal:eq', '00_0.5molal:eq',
                     '01_1molal:min', '01_1molal:eq', '01_1molal:md']
    (tmp_path / 'mdrun_calls').unlink()
    polyply_before = len(_polyply_calls(tmp_path))
    missing_report = _condition(tmp_path, '01_1molal') / 'osmotic-pressure.json'
    missing_report.unlink()

    second = _run(tmp_path)
    assert second.returncode == 0, second.stderr[-2000:]
    assert _launches(tmp_path) == ['00_0.5molal:min', '00_0.5molal:eq', '00_0.5molal:md'], (
        'the finished condition is not entered again; the failed one resumes from its own checkpoint')
    assert missing_report.is_file(), 'a completed condition whose report is missing is analysed on resume'
    # The failed condition re-enters the script but keeps the initial configuration it already built: regenerating
    # a random polyply conformation would put a different system under the same checkpoint.
    assert len(_polyply_calls(tmp_path)) == polyply_before
    # `resumed` is the flag that says the retry continued rather than restarted: the equilibration found the
    # checkpoint its own failure wrote, and the minimization had none to find.
    attempts = json.loads((_condition(tmp_path, '00_0.5molal') / 'attempts.json').read_text())['attempts']
    assert [(record['stage'], record['resumed']) for record in attempts[-3:]] == \
           [('min', False), ('eq', True), ('md', False)]
    assert [_status(tmp_path, name) for name in ('00_0.5molal', '01_1molal')] == ['complete', 'complete']


def _g96_z(condition, stage, atom):
    """The z coordinate of one atom (1-based) in a generated reference `.g96`."""
    text = (condition / f'reference_{stage}.g96').read_text().splitlines()
    start = text.index('POSITION') + 1
    atom_lines = []
    for line in text[start:]:
        if line.strip() == 'END':
            break
        atom_lines.append(line)
    fields = atom_lines[atom - 1].split()
    return float(fields[-1])


def test_the_runner_builds_with_polyply_and_writes_the_native_com_walls(tmp_path):
    """The whole condition flow: polyply builds solute then solvent, the reference bead is placed at the box
    centre, the stage condition record learns its index, and the default COM method writes pull coordinates into
    the mdps and a high-precision reference at the box centre."""
    _prepare(tmp_path, [0.5])
    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr[-3000:]
    condition = _condition(tmp_path, '00_0.5molal')
    placement = json.loads((condition / 'placement.json').read_text())
    assert placement['solute_molecules_placed'] > 0
    assert placement['water_beads_placed'] == placement['water_beads_requested'] == placement['water_atoms']
    assert placement['solute_positions_preserved'] is True
    assert placement['water_contacts']['limit_nm'] == osmotic_initial.WATER_CONTACT_NM
    assert placement['water_contacts']['min_solute_water_nm'] is None or (
        placement['water_contacts']['min_solute_water_nm'] >= osmotic_initial.WATER_CONTACT_NM)
    assert placement['polyply']['path'] == str(tmp_path / 'polyply')
    assert 'stub' in placement['polyply']['version_output']
    commands = placement['generation']['commands']
    assert len(commands) == 2 and all(call[1] == 'gen_coords' for call in commands)
    assert commands[1][commands[1].index('-c') + 1].endswith('centred_solute.gro')
    calls = _polyply_calls(tmp_path)
    assert len(calls) == 2
    assert calls[0]['solute'] == placement['solute_atoms_in_system']
    assert calls[0]['water'] == 0
    assert calls[1]['water'] == placement['water_beads_placed']

    lines = (condition / 'solvated.gro').read_text().splitlines()
    assert int(lines[1].strip()) == placement['solute_atoms_in_system'] + 1 + placement['water_atoms']
    reference = lines[2 + placement['solute_atoms_in_system']]
    assert reference[5:10].strip() == 'REFC'
    assert [float(reference[20:28]), float(reference[28:36]), float(reference[36:44])] == pytest.approx(
        [2.521, 2.521, 5.042], abs=1e-3)

    # No PLUMED file for a native mechanism. The mdp carries the pull, and the reference files put the reference
    # bead at the exact box centre (5.04156 nm, not the .gro's rounded 5.042).
    assert not (condition / 'plumed.dat').exists()
    mdp = (condition / 'md.mdp').read_text()
    assert 'pull                     = yes' in mdp
    assert 'pull-ncoords' in mdp and 'REFERENCE' in mdp
    for stage in ('min', 'eq', 'prod'):
        assert (condition / f'reference_{stage}.g96').is_file()
        assert _g96_z(condition, stage, placement['reference_atom']) == pytest.approx(5.04156, abs=1e-7)
    assert 'solute_restraint.itp' not in (condition / 'system.top').read_text()

    record = json.loads((condition / 'osmotic_condition.json').read_text())
    assert record['restraint']['target'] == 'com'
    assert record['restraint']['reference_atom'] == placement['reference_atom']
    # The immutable generated copy under inputs/ is not edited by the runner.
    generated = json.loads(
        (tmp_path / 'inputs' / 'conditions' / '00_0.5molal' / 'osmotic_condition.json').read_text())
    assert generated['restraint']['reference_atom'] is None
    built = json.loads((condition / 'built.json').read_text())
    assert built['actual']['water_beads_solvated'] == placement['water_beads_placed']
    assert built['actual']['water_gate_met'] is True
    assert built['actual']['polyply_path'] == str(tmp_path / 'polyply')
    assert record['slab_water_beads'] < record['water_beads']
    assert built['actual']['molality_from_what_was_built'] == pytest.approx(record['molality_achieved'], rel=1e-6)
    pressure = json.loads((condition / 'osmotic-pressure.json').read_text())
    assert pressure['frames'] == 3 and pressure['molecules'] > 0
    assert pressure['restraint_target'] == 'com'
    assert pressure['pressure_bar'] == pytest.approx(pressure['summary']['mean'])
    assert pressure['error_method'] == 'block_sem'


def test_water_beads_below_the_safety_floor_are_moved():
    """Polyply's residue-level water placement can leave a water inside a solute bead.

    The guard moves only the water: the count and order stay the same, and the new position clears the floor.
    """
    solute = [[1.0, 1.0, 1.0]]
    water = [[1.02, 1.0, 1.0], [3.0, 3.0, 3.0]]

    repaired, report = osmotic_initial.repair_water_contacts(solute, water, [5.0, 5.0, 5.0])

    assert len(repaired) == 2
    assert report['repositioned'] == 1
    assert report['min_solute_water_nm'] >= osmotic_initial.WATER_CONTACT_NM


def test_the_per_bead_runner_writes_a_local_topology_with_physical_bead_restraints(tmp_path):
    """The per-bead choice restricts the run-local topology to flat-bottom z layers on the solute's physical
    beads, leaves the prepared solute model untouched, and puts every solute atom's reference z at the box centre."""
    _prepare(tmp_path, [0.5], restraint_target='bead')
    original = (tmp_path / 'solute' / 'solute.itp').read_text()
    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr[-3000:]
    condition = _condition(tmp_path, '00_0.5molal')
    placement = json.loads((condition / 'placement.json').read_text())
    assert placement['solute_molecules_placed'] > 0
    # The store file is unchanged and the generated one restrains its two physical atoms, not the reference bead.
    assert 'position_restraints' not in (tmp_path / 'solute' / 'solute.itp').read_text()
    assert (tmp_path / 'solute' / 'solute.itp').read_text() == original
    restraint = (condition / 'solute_restraint.itp').read_text()
    assert '[ position_restraints ]' in restraint
    assert '1 2 5 2.52078 1000' in restraint and '2 2 5 2.52078 1000' in restraint
    assert '3 2 5' not in restraint
    assert 'solute_restraint.itp' in (condition / 'system.top').read_text()
    assert not (condition / 'plumed.dat').exists()
    mdp = (condition / 'md.mdp').read_text()
    assert 'pull                     = yes' not in mdp
    assert 'solute_restraint.itp' in mdp
    for stage in ('min', 'eq', 'prod'):
        for atom in (1, 2):
            assert _g96_z(condition, stage, atom) == pytest.approx(5.04156, abs=1e-7)
    record = json.loads((condition / 'osmotic_condition.json').read_text())
    assert record['restraint']['target'] == 'bead'
    pressure = json.loads((condition / 'osmotic-pressure.json').read_text())
    assert pressure['frames'] == 3 and pressure['molecules'] == placement['solute_molecules_placed']
    assert pressure['restraint_target'] == 'bead'
    assert pressure['wall_layout'] == 'layer'


def test_the_script_has_no_insert_molecules_fallback():
    executed = _executed_lines((SCRIPTS / 'osmotic_simulation.sh').read_text())
    text = '\n'.join(executed)

    assert 'insert-molecules' not in text
    assert 'build_condition(workdir' in text
    assert 'reference_atom=reference' in text


def test_polyply_topologies_carry_the_force_field_solute_water_and_counts():
    solute = osmotic_initial.solute_topology(force_field='/ff.itp', solute_itp='/solute.itp',
                                             molecule='LIG1', molecules=3)
    assert '#include "/ff.itp"' in solute
    assert '#include "/solute.itp"' in solute
    assert '[ molecules ]\nLIG1 3' in solute

    full = osmotic_initial.full_topology(force_field='/ff.itp', solute_itp='/solute.itp', solvents='/solv.itp',
                                         molecule='LIG1', solute_molecules=3, water_molecules=1886)
    includes = [line for line in full.splitlines() if line.startswith('#include')]
    assert includes == ['#include "/ff.itp"', '#include "/solute.itp"', '#include "/solv.itp"']
    assert '[ molecules ]\nLIG1 3\nW 1886' in full

    solvent_only = osmotic_initial.full_topology(force_field='/ff.itp', solvents='/solv.itp',
                                                solute_molecules=0, water_molecules=10)
    assert 'LIG1' not in solvent_only
    assert '[ molecules ]\nW 10' in solvent_only

    with pytest.raises(ValueError, match='at least one solute'):
        osmotic_initial.solute_topology(force_field='/ff.itp', solute_itp='/solute.itp',
                                        molecule='LIG1', molecules=0)
    with pytest.raises(ValueError, match='at least one molecule'):
        osmotic_initial.full_topology(force_field='/ff.itp', solvents='/solv.itp',
                                      solute_molecules=0, water_molecules=0)


def test_a_short_water_count_is_refused_and_the_pure_solvent_control_has_only_water_plus_reference(
        tmp_path, monkeypatch):
    monkeypatch.setenv('STUB_DIR', str(tmp_path))
    _prepare(tmp_path, [0.5])
    condition = _condition(tmp_path, '00_0.5molal')
    monkeypatch.setenv('STUB_POLYPLY_SKIP_WATER', '1')
    with pytest.raises(ValueError, match='not the requested'):
        osmotic_initial.build_condition(condition, executable=str(tmp_path / 'polyply'))
    assert not (condition / 'placement.json').exists(), 'a refused build is not a finished placement'


def test_the_pure_solvent_control_uses_polyply_for_water_and_places_the_reference_first(tmp_path, monkeypatch):
    monkeypatch.setenv('STUB_DIR', str(tmp_path))
    _prepare(tmp_path, [0.0])
    condition = _condition(tmp_path, '00_0molal')
    placement = osmotic_initial.build_condition(condition, executable=str(tmp_path / 'polyply'))

    assert placement['solute_molecules_placed'] == 0
    assert placement['reference_atom'] == 1
    assert placement['water_beads_placed'] == placement['water_beads_requested'] > 0
    calls = _polyply_calls(tmp_path)
    assert len(calls) == 1, 'no solute-only call for the pure-solvent control'
    assert '-c' not in calls[0]['args']
    lines = (condition / 'solvated.gro').read_text().splitlines()
    assert int(lines[1].strip()) == 1 + placement['water_atoms']
    assert lines[2][5:10].strip() == 'REFC'


def test_the_pure_solvent_control_runs_with_the_per_bead_reference_at_the_box_centre(tmp_path):
    """Zero solute means no layer but still one reference bead to place. The stage must not hand the reference
    writer an empty atom list, and there is no wall force and therefore no pressure report to publish."""
    _prepare(tmp_path, [0.0], restraint_target='bead')
    result = _run(tmp_path)

    assert result.returncode == 0, result.stderr[-3000:]
    condition = _condition(tmp_path, '00_0molal')
    assert _status(tmp_path, '00_0molal') == 'complete'
    assert not (condition / 'osmotic-pressure.json').exists()
    assert not (condition / 'plumed.dat').exists()
    assert 'solute_restraint.itp' not in (condition / 'system.top').read_text()
    assert 'pull                     = yes' not in (condition / 'md.mdp').read_text()
    assert _g96_z(condition, 'min', 1) == pytest.approx(10.08312 / 2, abs=1e-7)


def test_a_multi_gpu_hardware_file_assigns_each_condition_its_gpu_flags(tmp_path):
    _prepare(tmp_path, [0.5, 1.0, 1.5])
    hardware = tmp_path / 'mdrun-hardware.json'
    hardware.write_text(json.dumps({
        'concurrency': 2,
        'order': ['0', '1'],
        'gpus': {'0': {'flags': '-nb gpu -pinoffset 0 -ntomp 2', 'pinoffset': 0},
                 '1': {'flags': '-nb gpu -pinoffset 4 -ntomp 2', 'pinoffset': 4}},
    }))
    result = _run(tmp_path, MDRUN_HARDWARE=str(hardware))

    assert result.returncode == 0, result.stderr[-3000:]
    assert [_status(tmp_path, name) for name in ('00_0.5molal', '01_1molal', '02_1.5molal')] == \
           ['complete', 'complete', 'complete']
    args = _mdrun_args(tmp_path)
    gpu0, gpu1 = '-pinoffset 0 -ntomp 2', '-pinoffset 4 -ntomp 2'
    # The third condition takes whichever GPU frees first, so it is pinned only to one whole GPU's flags.
    for directory, allowed in (('00_0.5molal', (gpu0,)), ('01_1molal', (gpu1,)),
                               ('02_1.5molal', (gpu0, gpu1))):
        launches = [line for line in args if line.startswith(directory + ':')]
        assert len(launches) == 3, launches
        assert len([expected for expected in allowed if all(expected in line for line in launches)]) == 1, launches


def test_a_failed_condition_on_a_gpu_pool_is_a_gap_and_the_series_still_fails(tmp_path):
    _prepare(tmp_path, [0.5, 1.0, 1.5])
    hardware = tmp_path / 'mdrun-hardware.json'
    hardware.write_text(json.dumps({
        'concurrency': 2,
        'order': ['0', '1'],
        'gpus': {'0': {'flags': '-nb gpu -pinoffset 0 -ntomp 2', 'pinoffset': 0},
                 '1': {'flags': '-nb gpu -pinoffset 4 -ntomp 2', 'pinoffset': 4}},
    }))
    result = _run(tmp_path, failing=('00_0.5molal',), MDRUN_HARDWARE=str(hardware))

    assert result.returncode != 0, 'a failed condition on a GPU pool is still a failed series'
    assert [_status(tmp_path, name) for name in ('00_0.5molal', '01_1molal', '02_1.5molal')] == \
           ['failed', 'complete', 'complete']


def test_a_freed_gpu_starts_the_next_condition_while_a_slow_one_is_still_running(tmp_path):
    _prepare(tmp_path, [0.5, 1.0, 1.5])
    hardware = tmp_path / 'mdrun-hardware.json'
    hardware.write_text(json.dumps({
        'concurrency': 2,
        'order': ['0', '1'],
        'gpus': {'0': {'flags': '-nb gpu -pinoffset 0 -ntomp 2', 'pinoffset': 0},
                 '1': {'flags': '-nb gpu -pinoffset 4 -ntomp 2', 'pinoffset': 4}},
    }))
    result = _run(tmp_path, MDRUN_HARDWARE=str(hardware),
                  STUB_BLOCK_CONDITION='01_1molal', STUB_WAIT_CONDITION='02_1.5molal')

    assert result.returncode == 0, result.stderr[-3000:]
    assert [_status(tmp_path, name) for name in ('00_0.5molal', '01_1molal', '02_1.5molal')] == \
           ['complete', 'complete', 'complete']
    args = _mdrun_args(tmp_path)
    for directory, expected in (('00_0.5molal', '-pinoffset 0 -ntomp 2'),
                                ('01_1molal', '-pinoffset 4 -ntomp 2'),
                                ('02_1.5molal', '-pinoffset 0 -ntomp 2')):
        launches = [line for line in args if line.startswith(directory + ':')]
        assert len(launches) == 3, launches
        assert all(expected in line for line in launches), launches


def test_without_a_hardware_file_the_old_injected_mdrun_flags_are_used(tmp_path):
    _prepare(tmp_path, [0.5])
    result = _run(tmp_path, MDRUN_FLAGS='-nb gpu -ntomp 3')

    assert result.returncode == 0, result.stderr[-3000:]
    args = _mdrun_args(tmp_path)
    assert args and all('-nb gpu -ntomp 3' in line for line in args), args
