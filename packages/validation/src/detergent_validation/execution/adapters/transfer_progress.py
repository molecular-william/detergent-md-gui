"""Progress for the transfer stage: which solvent, window and lambda, and how far through.

The stage is one script over the run's one solvent, with a minimisation and then an equilibration and a production leg
for every lambda window. The engine's leg counter reads `+ gmx mdrun` markers and the mdp each grompp named, but here
every window keeps its own `eq.mdp`/`prod.mdp` in its own directory, so a leg's length cannot be found from the stage
directory alone; and a growing list of mdrun legs says nothing about which lambda is running.

This reader answers from two facts: the plan's ordered units (solvent minimisation, then each window's equilibration
and production), and the files each completed unit left in the stage directory. The first unit still missing its
output is the one in progress, so a resumed stage counts the windows its script skipped; the current leg's step comes
from the log's tail, and its length from that window's own mdp.

A multi-GPU run schedules windows concurrently and its stage log interleaves them, so the single-leg reader cannot
name the work. With `mdrun-hardware.json` present it instead returns one part per window (and each minimisation),
read from that window's own logs and files, with the GPU slot the schedule assigned.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from dashboard.web.progress import mdp_length

STEP = re.compile(r'\bstep\s+(\d+)\b')
_TAIL_BYTES = 65536
_LEG_NAMES = {'min': 'minimisation', 'eq': 'equilibration', 'prod': 'production'}
_STATE_ORDER = ('complete', 'running', 'queued', 'failed')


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


def _plan_solvents(plan):
    """The solvents the plan samples: the single `solvent` field, or a legacy `solvents` list."""
    if plan.get('solvent'):
        return [plan['solvent']]
    return [solvent for solvent in plan.get('solvents') or [] if isinstance(solvent, str)]


def _units(plan):
    """The stage's legs in execution order, and the number of lambda windows per solvent."""
    solvents = _plan_solvents(plan)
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


def _json(path):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _hardware_slots(stage_dir):
    """The GPU slots a multi-GPU stage schedules windows on, or None for the sequential path.

    The executor writes `mdrun-hardware.json` only when the run names more than one device. Its `order` is the
    run's own device order and `concurrency` is the CPU-safe number of slots the stage may use at once, exactly the
    slice `transfer_simulation.sh` reads. A missing or single-device file keeps the old leg-sequence record.
    """
    hardware = _json(Path(stage_dir) / 'mdrun-hardware.json')
    if not hardware:
        return None
    order = [str(gpu) for gpu in (hardware.get('order') or [])]
    try:
        concurrency = int(hardware.get('concurrency') or 0)
    except (TypeError, ValueError):
        return None
    if len(order) <= 1 or concurrency < 1:
        return None
    return order[:min(concurrency, len(order))]


def _run_status(run_dir):
    manifest = _json(Path(run_dir) / 'manifest.json') or {}
    return manifest.get('status')


def _log_step(path):
    """The latest step in a window's own GROMACS log, read from its last complete `Step Time` block."""
    try:
        path = Path(path)
        with path.open('rb') as handle:
            handle.seek(max(0, path.stat().st_size - _TAIL_BYTES))
            text = handle.read(_TAIL_BYTES).decode('utf-8', errors='replace')
    except OSError:
        return None
    step = None
    header = False
    for line in text.splitlines():
        fields = line.split()
        if fields == ['Step', 'Time']:
            header = True
            continue
        if header and fields:
            header = False
            try:
                step = int(fields[0])
            except ValueError:
                continue
    return step


def _artifacts(base, names):
    return any((Path(base) / name).is_file() for name in names)


def _state(base, complete_name, artifacts, run_status):
    if (Path(base) / complete_name).is_file():
        return 'complete'
    if not _artifacts(base, artifacts):
        return 'queued'
    return 'failed' if run_status == 'failed' else 'running'


def _window_percent(base, plan):
    """Simulated-time share of one window and its current leg name, read from that window's own logs."""
    base = Path(base)
    try:
        production_ps = float(plan.get('production_ps') or 0.0)
        equilibration_ps = float(plan.get('equilibration_ps') or 0.0)
    except (TypeError, ValueError):
        production_ps = equilibration_ps = 0.0
    total_ps = production_ps + equilibration_ps
    if (base / 'prod.gro').is_file():
        return 100.0, None
    if not (base / 'eq.gro').is_file():
        if total_ps <= 0 or not (base / 'eq.log').is_file():
            return None, 'eq'
        step = _log_step(base / 'eq.log')
        steps = mdp_length(base / 'eq.mdp')
        if step is None or not steps:
            return None, 'eq'
        return round(100.0 * equilibration_ps * min(1.0, step / steps) / total_ps, 1), 'eq'
    if total_ps <= 0:
        return None, 'prod'
    if not (base / 'prod.log').is_file():
        return round(100.0 * equilibration_ps / total_ps, 1), 'prod'
    step = _log_step(base / 'prod.log')
    steps = mdp_length(base / 'prod.mdp')
    if step is None or not steps:
        return None, 'prod'
    done = equilibration_ps + production_ps * min(1.0, step / steps)
    return round(100.0 * done / total_ps, 1), 'prod'


def _part(key, label, state, percent, leg=None, gpu=None, detail=None):
    if detail is None:
        if state == 'complete':
            detail = 'complete'
        elif state == 'failed':
            detail = 'failed'
        elif state == 'queued':
            detail = 'queued'
        else:
            leg_label = _LEG_NAMES.get(leg, leg)
            detail = leg_label if percent is None else f'{leg_label} · {percent:g}%'
    title_bits = [label, state]
    if gpu:
        title_bits.append(f'GPU {gpu}')
    if leg and state != 'complete':
        title_bits.append(_LEG_NAMES.get(leg, leg))
    if percent is not None and state != 'complete':
        title_bits.append(f'{percent:g}% of simulated time')
    return {'key': key, 'label': label, 'state': state, 'gpu': gpu or None, 'percent': percent,
            'leg': _LEG_NAMES.get(leg, leg) if leg else None, 'text': detail, 'title': ' · '.join(title_bits)}


def _parts_reading(stage_dir, stage_name, plan, slots, run_status):
    """One record per window (and the run's minimisation), for a multi-GPU stage's interleaved work."""
    stage_dir = Path(stage_dir)
    lambdas = [value for value in plan.get('lambdas') or []
               if isinstance(value, (int, float)) and not isinstance(value, bool)]
    solvents = _plan_solvents(plan)
    windows = []
    for solvent in solvents:
        for index, value in enumerate(lambdas):
            windows.append({'key': f'{solvent}-w{index:02d}', 'solvent': solvent, 'window': index + 1,
                            'window_dir': f'w{index:02d}', 'lambda': value,
                            'base': stage_dir / solvent / f'w{index:02d}'})
    # The script's pending order is the plan order with finished windows removed. A stage that has not finished all
    # its windows is still within this order because it launches batches sequentially, one window per slot.
    pending = [window for window in windows if not (window['base'] / 'prod.gro').is_file()]
    slot_of = {window['key']: slots[index % len(slots)] for index, window in enumerate(pending)}

    parts = []
    for solvent in solvents:
        base = stage_dir / solvent
        state = _state(base, 'min.gro', ('min.tpr', 'min.log', 'min.trr', 'min.edr'), run_status)
        parts.append(_part(f'{solvent}-min', f'{solvent} · minimisation', state,
                           100.0 if state == 'complete' else None, 'min'))
    for window in windows:
        base = window['base']
        state = _state(base, 'prod.gro',
                       ('eq.tpr', 'eq.log', 'eq.gro', 'prod.tpr', 'prod.log'), run_status)
        percent, leg = _window_percent(base, plan) if state != 'queued' else (None, None)
        gpu = slot_of.get(window['key']) if state in ('running', 'failed') else None
        label = f'{window["solvent"]} w{window["window_dir"][1:]} · λ {window["lambda"]:g}'
        parts.append(_part(window['key'], label, state, percent, leg, gpu))
    counts = {state: 0 for state in _STATE_ORDER}
    for part in parts:
        counts[part['state']] += 1
    summary = ' · '.join(f'{counts[state]} {state}' for state in _STATE_ORDER if counts[state])
    return {'stage': stage_name, 'parts_label': 'Windows', 'parts': parts, 'summary': summary}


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
    slots = _hardware_slots(stage_dir)
    if slots:
        return _parts_reading(stage_dir, stage_name, plan, slots, _run_status(run_dir))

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
