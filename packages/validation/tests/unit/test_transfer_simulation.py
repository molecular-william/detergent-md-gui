"""A failed transfer leg names GROMACS's reason and does not cascade into the next leg.

The stage used to retry a failed equilibration and then grompp production anyway, which failed on the missing
`eq.cpt` and left the run's error card quoting shell traces of the retry loop instead of GROMACS's own reason.
"""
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
    (run_dir / 'inputs/plan.json').write_text('{"lambdas": [0.0, 1.0], "solvents": ["water", "octanol"]}')
    (stage / 'water/w00').mkdir(parents=True)
    (stage / 'octanol').mkdir(parents=True)
    (stage / 'water/window-plan.json').write_text('{"molecules": 0, "windows": []}')
    (stage / 'octanol/window-plan.json').write_text('{"molecules": 0, "windows": []}')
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
