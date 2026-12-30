"""One solvent's solvation free energy: BAR over that solvent's decoupling windows.

`gmx bar` reads each window's dhdl file (`prod.xvg`, the name `-deffnm prod` gives it) and returns the work of
switching the solute's interactions off. **That work is minus the solvation free energy**: at lambda 0 the molecule is
fully coupled and at 1 it is gone, so `F_solv = -W_decouple`. A run samples one solvent, so its own analysis reports
one solvation free energy and its uncertainty, with the solvent's protocol in the report. Pairing two compatible
runs into a transfer free energy and a partition coefficient is the log P table's job
(`analysis.runs.transfer_partition`), not this report's.

The report is self-contained (schema 2) so the table reader can pair two runs from their own results. It is written
beside the run's own windows and returned, so the worker publishes it immutably like every other analysis. A run
whose plan or a window's dhdl is missing raises rather than reporting a partial number; a legacy two-solvent plan is
refused by name rather than silently reduced to one.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from dashboard.execution import tools

REPORT_SCHEMA = 2
SIGN_CONVENTION = 'F_solv = -W_decouple'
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


def solvation_report(bar, *, solvent, temperature_k):
    """BAR decoupling work for one solvent -> F_solv = -W_decouple."""
    temperature_k = float(temperature_k)
    if temperature_k <= 0:
        raise ValueError('temperature must be positive')
    work = float(bar['value_kj_mol'])
    return {'schema_version': REPORT_SCHEMA, 'solvent': str(solvent),
            'temperature_k': temperature_k,
            'decoupling_work_kj_mol': work,
            'solvation_kj_mol': -work,
            'uncertainty_kj_mol': float(bar['uncertainty_kj_mol']),
            'sign_convention': SIGN_CONVENTION}


def plan_solvent(plan):
    """The one solvent a window plan names, refusing a legacy two-solvent plan by name.

    New plans state `solvent`; a one-item `solvents` list is the cheap reader-side tolerance the writer used to
    leave. A two-item list (or nothing at all) cannot be analysed as one solvation free energy.
    """
    plan = plan or {}
    named = plan.get('solvent')
    if isinstance(named, str) and named.strip():
        return named.strip()
    listed = plan.get('solvents')
    if isinstance(listed, str) and listed.strip():
        return listed.strip()
    if isinstance(listed, (list, tuple)) and len(listed) == 1 and str(listed[0]).strip():
        return str(listed[0]).strip()
    raise ValueError('legacy two-solvent plan: thermodynamic integration analyses one solvent per run')


def _solute_block(molecule):
    """The solute identity the log P table pairs on, normalised into one shape from the plan's molecule block."""
    molecule = molecule or {}
    reference = molecule.get('reference')
    if isinstance(reference, dict):
        reference_entry = reference.get('entry')
        reference_class = reference.get('molecule_class')
    else:
        reference_entry = reference if isinstance(reference, str) and reference else None
        reference_class = None
    imported_id = molecule.get('imported_id')
    if reference_entry:
        kind = 'reference'
        molecule_class = reference_class or molecule.get('molecule_class') or 'reference'
    elif imported_id:
        kind = 'imported'
        molecule_class = 'imported'
    else:
        kind = 'own'
        molecule_class = molecule.get('molecule_class') or 'own'
    return {'kind': kind,
            'record': molecule.get('record'),
            'revision': None if kind != 'own' else molecule.get('revision'),
            'residue': molecule.get('residue') or molecule.get('moleculetype'),
            'topology_sha256': molecule.get('topology_sha256'),
            'molecule_class': molecule_class,
            'reference': reference_entry,
            'imported_id': imported_id}


def _bar(dhdl_paths, temperature_k, executable):
    command = [str(executable), 'bar', '-f', *[str(path) for path in dhdl_paths], '-temp', f'{temperature_k:g}']
    result = subprocess.run(command, capture_output=True, text=True, check=True)
    return parse_bar(result.stdout + result.stderr)


def measure(stage, *, executable=None):
    """Run BAR once over the one solvent's windows and return the schema-2 solvation report."""
    stage = Path(stage)
    plan_path = stage / PLAN
    if not plan_path.is_file():
        raise ValueError(f'{plan_path} is missing: the run recorded no window plan')
    plan = json.loads(plan_path.read_text())
    solvent = plan_solvent(plan)
    windows = (plan.get('windows') or {}).get(solvent) or []
    if not windows:
        # The builder copies the window list into its own plan; a plan without one falls back to the lambda list.
        windows = [{'directory': f'w{index:02d}'} for index in range(len(plan.get('lambdas') or ()))]
    paths = [stage / solvent / entry['directory'] / DHDL for entry in windows]
    missing = [str(path) for path in paths if not path.is_file()]
    if missing:
        raise ValueError(f'{solvent}: {len(missing)} window dhdl files are missing, the first {missing[0]}')
    executable = executable or tools.tool_path('gmx')
    if not executable:
        raise ValueError('GROMACS does not resolve, so BAR cannot be run')
    temperature_k = plan.get('temperature_k', 300.0)
    bar = _bar(paths, temperature_k, executable)
    report = solvation_report(bar, solvent=solvent, temperature_k=temperature_k)
    report.update(lambdas=list(plan.get('lambdas') or ()),
                  softcore=dict(plan.get('softcore') or {}),
                  cutoffs=dict(plan.get('cutoffs') or {}),
                  mdp_profiles=dict(plan.get('mdp_profiles') or {}),
                  molecule_id=plan.get('molecule_id'),
                  solute=_solute_block(plan.get('molecule')),
                  windows_measured=len(paths),
                  window_steps=bar.get('windows') or [],
                  plan=str(plan_path))
    (stage / REPORT).write_text(json.dumps(report, indent=2, sort_keys=True) + '\n')
    return report


def publish(work, payload=None):
    """The analysis kind's entry point: `work` is the run's execution root, one stage under it."""
    work = Path(work)
    stage = work / STAGE if (work / STAGE).is_dir() else work
    return measure(stage, executable=(payload or {}).get('gmx'))
