"""Progress for the water-octanol transfer stage: which solvent, window and lambda, and how far through.

The stage is one script over two solvents, each with a minimisation and then an equilibration and a production leg
for every lambda window. The engine's leg counter reads `+ gmx mdrun` markers and the mdp each grompp named, but here
every window keeps its own `eq.mdp`/`prod.mdp` in its own directory, so a leg's length cannot be found from the stage
directory alone; and a growing list of mdrun legs says nothing about which lambda is running.

This reader answers from two facts: the plan's ordered units (solvent minimisation, then each window's equilibration
and production), and the files each completed unit left in the stage directory. The first unit still missing its
output is the one in progress, so a resumed stage counts the windows its script skipped; the current leg's step comes
from the log's tail, and its length from that window's own mdp.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from dashboard.web.progress import mdp_length

STEP = re.compile(r'\bstep\s+(\d+)\b')
_TAIL_BYTES = 65536


def _plan(run_dir):
    """The run's transfer plan, from the manifest or the prepared inputs."""
    run_dir = Path(run_dir)
    try:
        manifest = json.loads((run_dir / 'manifest.json').read_text())
        plan = manifest.get('transfer_plan')
        if isinstance(plan, dict):
            return plan
    except (OSError, ValueError):
        pass
    try:
        plan = json.loads((run_dir / 'inputs' / 'plan.json').read_text())
    except (OSError, ValueError):
        return None
    return plan if isinstance(plan, dict) else None


def _units(plan):
    """The stage's legs in execution order, and the number of lambda windows per solvent."""
    solvents = [solvent for solvent in plan.get('solvents') or [] if isinstance(solvent, str)]
    lambdas = [value for value in plan.get('lambdas') or []
               if isinstance(value, (int, float)) and not isinstance(value, bool)]
    units = []
    for solvent in solvents:
        units.append({'solvent': solvent, 'leg': 'min', 'window': None, 'window_dir': None, 'lambda': None})
        for index, value in enumerate(lambdas):
            window_dir = f'w{index:02d}'
            units.append({'solvent': solvent, 'leg': 'eq', 'window': index + 1,
                          'window_dir': window_dir, 'lambda': value})
            units.append({'solvent': solvent, 'leg': 'prod', 'window': index + 1,
                          'window_dir': window_dir, 'lambda': value})
    return units, len(lambdas)


def _done(stage_dir, unit):
    """Whether a unit left its final structure, which is the stage script's own skip marker."""
    base = Path(stage_dir) / unit['solvent']
    if unit['leg'] == 'min':
        return (base / 'min.gro').is_file()
    return (base / unit['window_dir'] / f'{unit["leg"]}.gro').is_file()


def _mdp_path(run_dir, stage_dir, unit):
    if unit['leg'] == 'min':
        return Path(run_dir) / 'inputs' / 'min.mdp'
    return Path(stage_dir) / unit['solvent'] / unit['window_dir'] / f'{unit["leg"]}.mdp'


def _tail_step(path):
    """The latest mdrun step in the log's tail, and whether the tail looked like a stage log at all.

    Any xtrace command since the last step means the next leg's counter has not printed yet (or this leg finished);
    the tail of a long production carries only its progress lines, so its step survives. `signalled` is what tells
    the run's console log (which has neither a `+ ...` command line nor a step line) from the stage's own log.
    """
    try:
        path = Path(path)
        with path.open('rb') as handle:
            handle.seek(max(0, path.stat().st_size - _TAIL_BYTES))
            text = handle.read(_TAIL_BYTES).decode('utf-8', errors='replace')
    except OSError:
        return None, False
    step = None
    signalled = False
    for line in text.splitlines():
        if line.startswith('+ '):
            signalled = True
            step = None
            continue
        found = STEP.search(line)
        if found:
            signalled = True
            step = int(found.group(1))
    return step, signalled


def reading(run_dir, stage_name, stage_dir, log_path):
    """The stage's progress record with its solvent, window and lambda, or `{}` when the plan is unreadable."""
    plan = _plan(run_dir)
    if not plan:
        return {}
    units, windows = _units(plan)
    if not units or not stage_dir:
        return {}
    stage_dir = Path(stage_dir)
    if not stage_dir.is_dir():
        return {}

    current_index = len(units)
    current = None
    for index, unit in enumerate(units):
        if not _done(stage_dir, unit):
            current_index = index
            current = unit
            break
    finished = current is None
    if finished:
        current_index = len(units) - 1
        current = units[-1]

    step, signalled = _tail_step(log_path)
    if not signalled:
        return {}
    steps = mdp_length(_mdp_path(run_dir, stage_dir, current))
    measured = step is not None and bool(steps)
    if finished:
        fraction, percent = 1.0, 100
    else:
        fraction = min(1.0, step / steps) if measured else 0.0
        if measured or current_index:
            percent = round(100 * (current_index + fraction) / len(units))
        else:
            percent = None
    return {'stage': stage_name, 'leg': current['leg'], 'legs': len(units),
            'leg_index': current_index + 1, 'step': step, 'steps': steps, 'percent': percent,
            'measured': measured, 'ns_done': None,
            'solvent': current['solvent'], 'window': current['window'], 'windows': windows,
            'lambda': current['lambda']}
