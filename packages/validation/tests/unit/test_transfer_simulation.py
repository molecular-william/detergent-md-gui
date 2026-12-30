"""A failed transfer leg names GROMACS's reason and does not cascade into the next leg.

The stage used to retry a failed equilibration and then grompp production anyway, which failed on the missing
`eq.cpt` and left the run's error card quoting shell traces of the retry loop instead of GROMACS's own reason.
"""
import json
import os
import subprocess
import sys

from dashboard.execution import workflow

from tests.harness.support import PROJECT_ROOT

SCRIPT = (PROJECT_ROOT / 'packages/validation/src/detergent_validation/execution/scripts/'
          'transfer_simulation.sh')

GROMACS_ERROR = """hwloc/linux: Ignoring PCI device with non-16bit domain.
                     :-) GROMACS - gmx mdrun, 2026.3 (-:
Program:     gmx mdrun, version 2026.3
Source file: src/gromacs/taskassignment/decidegpuusage.cpp (line 872)
Function:    bool gmx::decideWhetherToUseGpuForUpdate()
Inconsistency in user input:
Update task can not run on the GPU, because the following condition(s) were
not satisfied:
  Only the md integrator is supported.
For more information and tips for troubleshooting, please check the GROMACS
website at https://manual.gromacs.org/current/user-guide/run-time-errors.html
------------------------------------------------------
MPI_ABORT was invoked on rank 0 in communicator MPI_COMM_WORLD
with errorcode 1.
"""


def test_a_failed_equilibration_stops_the_window_and_quotes_gromacs(tmp_path):
    run_dir = tmp_path / 'run'
    stage = run_dir / 'stages/01_simulate'
    (run_dir / 'inputs').mkdir(parents=True)
    (run_dir / 'inputs/plan.json').write_text('{"lambdas": [0.0, 1.0], "solvent": "water"}')
    (stage / 'water/w00').mkdir(parents=True)
    (stage / 'water/window-plan.json').write_text('{"molecules": 0, "windows": []}')
    for name in ('min.gro', 'w00/eq.mdp', 'w00/prod.mdp'):
        (stage / 'water' / name).write_text('x')
    fake_gmx = tmp_path / 'bin/gmx'
    fake_gmx.parent.mkdir()
    fake_gmx.write_text("""#!/bin/bash
if [ "$1" = mdrun ]; then
cat <<'END'
""" + GROMACS_ERROR + """END
exit 1
fi
exit 0
""")
    fake_gmx.chmod(0o755)
    log = tmp_path / 'stage.log'
    environment = {**os.environ, 'PYTHON': sys.executable, 'PROJECT_ROOT': str(PROJECT_ROOT),
                   'GROMACS': str(fake_gmx), 'TRANSFER_ATTEMPTS_MAX': '1'}
    with log.open('w') as handle:
        result = subprocess.run(['bash', '-e', '-o', 'pipefail', str(SCRIPT)], cwd=stage, env=environment,
                                stdout=handle, stderr=subprocess.STDOUT, check=False)

    assert result.returncode == 1
    text = log.read_text()
    assert 'grompp -f prod.mdp' not in text, 'production must not start after its equilibration failed'
    assert '### root cause:' in text
    snapshot = workflow.failure_snapshot(log)
    assert 'Update task can not run on the GPU' in snapshot
    assert 'Only the md integrator is supported.' in snapshot
    assert 'MPI_ABORT' not in snapshot
    assert not (stage / 'octanol').exists()


def test_a_multi_gpu_hardware_file_runs_two_windows_at_once_on_their_own_gpu_flags(tmp_path):
    run_dir = tmp_path / 'run'
    stage = run_dir / 'stages/01_simulate'
    (run_dir / 'inputs').mkdir(parents=True)
    (run_dir / 'inputs/plan.json').write_text('{"lambdas": [0.0, 1.0], "solvent": "water"}')
    (stage / 'water').mkdir(parents=True)
    (stage / 'water' / 'min.gro').write_text('done\n')
    (stage / 'water' / 'window-plan.json').write_text('{"molecules": 0, "windows": []}')
    for window in ('w00', 'w01'):
        directory = stage / 'water' / window
        directory.mkdir()
        for name in ('eq.mdp', 'prod.mdp'):
            (directory / name).write_text('x')
    record = tmp_path / 'mdrun-record.txt'
    sync = tmp_path / 'sync'
    sync.mkdir()
    fake_gmx = tmp_path / 'bin/gmx'
    fake_gmx.parent.mkdir()
    fake_gmx.write_text("""#!/bin/bash
if [ "$1" != mdrun ]; then exit 0; fi
printf '%s|%s\\n' "$PWD" "$*" >> "$MDRUN_RECORD"
deffnm=""
previous=""
for argument in "$@"; do
    if [ "$previous" = "-deffnm" ]; then deffnm="$argument"; fi
    previous="$argument"
done
if [ "$deffnm" = "eq" ]; then
    touch "$SYNC_DIR/$(basename "$PWD").started"
    for attempt in $(seq 1 100); do
        if [ "$(find "$SYNC_DIR" -name '*.started' | wc -l)" -ge 2 ]; then break; fi
        sleep 0.05
    done
    if [ "$(find "$SYNC_DIR" -name '*.started' | wc -l)" -lt 2 ]; then
        echo "the two windows never ran at the same time" >&2
        exit 1
    fi
fi
touch "${deffnm}.gro"
exit 0
""")
    fake_gmx.chmod(0o755)
    hardware = tmp_path / 'mdrun-hardware.json'
    hardware.write_text(json.dumps({
        'concurrency': 2,
        'order': ['0', '1'],
        'gpus': {
            '0': {'flags': '-gpu_id 0 -ntomp 2 -pinoffset 0', 'pinoffset': 0},
            '1': {'flags': '-gpu_id 1 -ntomp 2 -pinoffset 2', 'pinoffset': 2},
        },
    }))
    log = tmp_path / 'stage.log'
    environment = {**os.environ, 'PYTHON': sys.executable, 'PROJECT_ROOT': str(PROJECT_ROOT),
                   'GROMACS': str(fake_gmx), 'TRANSFER_ATTEMPTS_MAX': '1',
                   'MDRUN_HARDWARE': str(hardware), 'MDRUN_RECORD': str(record), 'SYNC_DIR': str(sync),
                   'MDRUN_FLAGS': '-gpu_id 9 -ntomp 1'}
    with log.open('w') as handle:
        result = subprocess.run(['bash', '-e', '-o', 'pipefail', str(SCRIPT)], cwd=stage, env=environment,
                                stdout=handle, stderr=subprocess.STDOUT, check=False)

    assert result.returncode == 0, log.read_text()[-3000:]
    launches = record.read_text().splitlines()
    for window, expected in (('w00', '-gpu_id 0 -ntomp 2 -pinoffset 0'),
                             ('w01', '-gpu_id 1 -ntomp 2 -pinoffset 2')):
        lines = [line for line in launches if str(stage / 'water' / window) in line]
        assert len(lines) == 2, lines
        assert all(expected in line for line in lines), lines
    assert not any('-gpu_id 9' in line for line in launches)
    assert (stage / 'water/w00/prod.gro').is_file()
    assert (stage / 'water/w01/prod.gro').is_file()
    assert not (stage / 'octanol').exists()

def test_a_freed_gpu_starts_the_next_window_while_a_slow_window_is_still_running(tmp_path):
    run_dir = tmp_path / 'run'
    stage = run_dir / 'stages/01_simulate'
    (run_dir / 'inputs').mkdir(parents=True)
    (run_dir / 'inputs/plan.json').write_text('{"lambdas": [0.0, 0.5, 1.0], "solvent": "water"}')
    (stage / 'water').mkdir(parents=True)
    (stage / 'water' / 'min.gro').write_text('done\n')
    (stage / 'water' / 'window-plan.json').write_text('{"molecules": 0, "windows": []}')
    for window in ('w00', 'w01', 'w02'):
        directory = stage / 'water' / window
        directory.mkdir()
        for name in ('eq.mdp', 'prod.mdp'):
            (directory / name).write_text('x')
    record = tmp_path / 'mdrun-record.txt'
    sync = tmp_path / 'sync'
    sync.mkdir()
    fake_gmx = tmp_path / 'bin/gmx'
    fake_gmx.parent.mkdir()
    fake_gmx.write_text("""#!/bin/bash
if [ "$1" != mdrun ]; then exit 0; fi
printf '%s|%s\\n' "$PWD" "$*" >> "$MDRUN_RECORD"
deffnm=""
previous=""
for argument in "$@"; do
    if [ "$previous" = "-deffnm" ]; then deffnm="$argument"; fi
    previous="$argument"
done
if [ "$deffnm" = "eq" ]; then
    window="$(basename "$PWD")"
    touch "$SYNC_DIR/$window.started"
    if [ "$window" = "w01" ]; then
        for attempt in $(seq 1 100); do
            if [ -f "$SYNC_DIR/w02.started" ]; then break; fi
            sleep 0.05
        done
        if [ ! -f "$SYNC_DIR/w02.started" ]; then
            echo "w02 never started while w01 was still running" >&2
            exit 1
        fi
    fi
fi
touch "${deffnm}.gro"
exit 0
""")
    fake_gmx.chmod(0o755)
    hardware = tmp_path / 'mdrun-hardware.json'
    hardware.write_text(json.dumps({
        'concurrency': 2,
        'order': ['0', '1'],
        'gpus': {
            '0': {'flags': '-gpu_id 0 -ntomp 2 -pinoffset 0', 'pinoffset': 0},
            '1': {'flags': '-gpu_id 1 -ntomp 2 -pinoffset 2', 'pinoffset': 2},
        },
    }))
    log = tmp_path / 'stage.log'
    environment = {**os.environ, 'PYTHON': sys.executable, 'PROJECT_ROOT': str(PROJECT_ROOT),
                   'GROMACS': str(fake_gmx), 'TRANSFER_ATTEMPTS_MAX': '1',
                   'MDRUN_HARDWARE': str(hardware), 'MDRUN_RECORD': str(record), 'SYNC_DIR': str(sync),
                   'MDRUN_FLAGS': '-gpu_id 9 -ntomp 1'}
    with log.open('w') as handle:
        result = subprocess.run(['bash', '-e', '-o', 'pipefail', str(SCRIPT)], cwd=stage, env=environment,
                                stdout=handle, stderr=subprocess.STDOUT, check=False)

    assert result.returncode == 0, log.read_text()[-3000:]
    launches = record.read_text().splitlines()
    for window, expected in (('w00', '-gpu_id 0 -ntomp 2 -pinoffset 0'),
                             ('w01', '-gpu_id 1 -ntomp 2 -pinoffset 2'),
                             ('w02', '-gpu_id 0 -ntomp 2 -pinoffset 0')):
        lines = [line for line in launches if str(stage / 'water' / window) in line]
        assert len(lines) == 2, lines
        assert all(expected in line for line in lines), lines
    assert (stage / 'water/w02/prod.gro').is_file()


def test_a_legacy_two_solvent_plan_is_refused_before_anything_runs(tmp_path):
    run_dir = tmp_path / 'run'
    stage = run_dir / 'stages/01_simulate'
    (run_dir / 'inputs').mkdir(parents=True)
    stage.mkdir(parents=True)
    (run_dir / 'inputs/plan.json').write_text('{"lambdas": [0.0, 1.0], "solvents": ["water", "octanol"]}')
    log = tmp_path / 'stage.log'
    environment = {**os.environ, 'PYTHON': sys.executable, 'PROJECT_ROOT': str(PROJECT_ROOT),
                   'TRANSFER_ATTEMPTS_MAX': '1'}
    with log.open('w') as handle:
        result = subprocess.run(['bash', '-e', '-o', 'pipefail', str(SCRIPT)], cwd=stage, env=environment,
                                stdout=handle, stderr=subprocess.STDOUT, check=False)

    assert result.returncode != 0
    assert 'not a single-solvent plan' in log.read_text()
    assert not (stage / 'water').exists() and not (stage / 'octanol').exists()
