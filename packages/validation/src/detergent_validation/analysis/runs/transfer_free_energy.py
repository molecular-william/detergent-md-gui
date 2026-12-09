"""Water-to-octanol transfer: BAR over each solvent's windows, then the difference.

`gmx bar` reads each window's dhdl file (`prod.xvg`, the name `-deffnm prod` gives it) and returns the work of
switching the solute's interactions off. **That work is minus the solvation free energy**: at lambda 0 the molecule is
fully coupled and at 1 it is gone, so `F_solv = -W_decouple`. The transfer free energy is

    dG_transfer(water -> octanol) = F_solv(octanol) - F_solv(water)
                                  = W_decouple(water) - W_decouple(octanol)

and logP = -dG_transfer / (2.303 R T). The sign is stated once, here, and pinned by a test: subtracting the raw BAR
numbers would give a transfer free energy with the solvation free energies' sign flipped.

The report is written beside the run's own windows and returned, so the worker publishes it immutably like every
other analysis. A run whose plan or a window's dhdl is missing raises rather than reporting a partial number.
"""
from __future__ import annotations

import json
import math
import re
import subprocess
from pathlib import Path

from dashboard.execution import tools

GAS_CONSTANT_KJ_MOL_K = 8.314462618e-3
STAGE = '01_simulate'
PLAN = 'windows.json'
REPORT = 'transfer-free-energy.json'
DHDL = 'prod.xvg'

#: `total      0 -     18,   DG 75.32 +/-  4.83` and the per-point lines above it, in this GROMACS' own spelling.
_TOTAL = re.compile(r'total\s+(\d+)\s+-\s+(\d+),\s+DG\s+([-+]?\d+(?:\.\d+)?)\s*\+/-\s*([-+]?\d+(?:\.\d+)?)')
_POINT = re.compile(r'point\s+(\d+)\s+-\s+(\d+),\s+DG\s+([-+]?\d+(?:\.\d+)?)\s*\+/-\s*([-+]?\d+(?:\.\d+)?)')


def parse_bar(text):
    """`gmx bar`'s estimate and uncertainty, and the per-window values, from its stdout.

    Raises rather than guessing: a run whose BAR output cannot be read has no number to publish.
    """
    total = _TOTAL.search(text or '')
    if total is None:
        raise ValueError('the BAR output holds no total free energy and uncertainty')
    first, last, value, uncertainty = total.groups()
    windows = [{'from': int(a), 'to': int(b), 'value_kj_mol': float(v), 'uncertainty_kj_mol': float(e)}
               for a, b, v, e in _POINT.findall(text or '')]
    if len(windows) != int(last) - int(first):
        raise ValueError(f'the BAR output states {len(windows)} window steps, not the {int(last) - int(first)} its '
                         'total spans')
    return {'value_kj_mol': float(value), 'uncertainty_kj_mol': float(uncertainty), 'windows': windows}


def transfer_report(*, water, octanol, temperature_k):
    """The two solvation free energies, the transfer free energy, logP and the propagated uncertainty."""
    temperature_k = float(temperature_k)
    if temperature_k <= 0:
        raise ValueError('temperature must be positive')
    # F_solv = -W_decouple. The uncertainty is unchanged by a sign flip.
    water_solvation = -float(water['value_kj_mol'])
    octanol_solvation = -float(octanol['value_kj_mol'])
    transfer = octanol_solvation - water_solvation
    uncertainty = math.hypot(float(water['uncertainty_kj_mol']), float(octanol['uncertainty_kj_mol']))
    logp = -transfer / (2.303 * GAS_CONSTANT_KJ_MOL_K * temperature_k)
    return {'temperature_k': temperature_k,
            'decoupling_work_kj_mol': {'water': float(water['value_kj_mol']),
                                       'octanol': float(octanol['value_kj_mol'])},
            'solvation_kj_mol': {'water': water_solvation, 'octanol': octanol_solvation},
            'transfer_kj_mol': transfer, 'uncertainty_kj_mol': uncertainty, 'logp': logp,
            'sign_convention': 'dG_solv = -W_decouple; dG_transfer = G_solv(octanol) - G_solv(water)'}


def _bar(dhdl_paths, temperature_k, executable):
    command = [str(executable), 'bar', '-f', *[str(path) for path in dhdl_paths], '-temp', f'{temperature_k:g}']
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    return parse_bar(result.stdout + result.stderr)


def measure(stage, *, executable=None):
    """Run BAR per solvent over a completed run's windows and return the transfer report."""
    stage = Path(stage)
    plan_path = stage / PLAN
    if not plan_path.is_file():
        raise ValueError(f'{plan_path} is missing: the run recorded no window plan')
    plan = json.loads(plan_path.read_text())
    executable = executable or tools.tool_path('gmx')
    if not executable:
        raise ValueError('GROMACS does not resolve, so BAR cannot be run')
    measured = {}
    for solvent in plan.get('solvents') or ('water', 'octanol'):
        windows = plan.get('windows', {}).get(solvent) or []
        if not windows:
            # The builder writes the window list into its own plan; a plan without one falls back to the lambda list.
            windows = [{'directory': f'w{index:02d}'} for index in range(len(plan.get('lambdas') or ()))]
        paths = [stage / solvent / entry['directory'] / DHDL for entry in windows]
        missing = [str(path) for path in paths if not path.is_file()]
        if missing:
            raise ValueError(f'{solvent}: {len(missing)} window dhdl files are missing, the first {missing[0]}')
        measured[solvent] = _bar(paths, plan.get('temperature_k', 300.0), executable)
        measured[solvent]['windows_measured'] = len(paths)
    report = transfer_report(water=measured['water'], octanol=measured['octanol'],
                             temperature_k=plan.get('temperature_k', 300.0))
    report.update(plan=str(plan_path), window_steps={solvent: measured[solvent]['windows']
                                                     for solvent in ('water', 'octanol')})
    (stage / REPORT).write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    return report


def publish(work, payload=None):
    """The analysis kind's entry point: `work` is the run's execution root, one stage under it."""
    work = Path(work)
    stage = work / STAGE if (work / STAGE).is_dir() else work
    return measure(stage, executable=(payload or {}).get('gmx'))
