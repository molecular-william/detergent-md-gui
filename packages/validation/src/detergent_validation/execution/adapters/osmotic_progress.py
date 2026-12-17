"""Per-concentration progress for an osmotic series, read from each condition's own files.

The series is one stage and one driver, and the driver's stage log interleaves every condition running at the same
time. The engine's leg counter reads two conditions' `gmx mdrun` lines as one leg sequence, so it cannot answer a
multi-GPU series. Each condition already keeps its own `min.log`, `eq.log`, `md.log` and its own completion files,
and its `condition.json` records whether it is preparing, running, complete or failed. This reader joins those files
into one part per concentration; the engine draws each part as its own small bar, with the GPU the driver assigned.

`percent` is weighted by simulated time (equilibration + production), not by legs. Production is 500 ns beside a
10 ns equilibration, so equal thirds would call a condition two-thirds done when almost all of its work remains.
Minimisation has no simulated time; until it finishes the bar is indeterminate. `percent` stays None until a running
leg has printed a step, so a bar at zero always means "known to be at the start", never "not measured".
"""
from __future__ import annotations

import json
from pathlib import Path

from dashboard.web.progress import mdp_length

_TAIL_BYTES = 65536
_LEG_LABELS = {
    'preparing': 'preparing',
    'min': 'minimisation',
    'eq': 'equilibration',
    'md': 'production',
    'finishing': 'finishing',
}
_STATE_ORDER = ('complete', 'running', 'queued', 'failed')


def _read_json(path):
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _tail_step(path):
    """The latest step in the log's tail, read from the last complete GROMACS `Step Time` block."""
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


def _current_leg(condition):
    """`(leg key, step, total steps)` for the first leg that has not written its final structure.

    A leg's `.gro` is written only when its mdrun succeeds, so the first missing one is the current one -- or the one
    that failed. A missing log before minimisation is the build, not a leg.
    """
    if not (condition / 'min.gro').is_file():
        if not (condition / 'min.log').is_file():
            return 'preparing', None, None
        return 'min', _tail_step(condition / 'min.log'), mdp_length(condition / 'minimization.mdp')
    if not (condition / 'eq.gro').is_file():
        return 'eq', _tail_step(condition / 'eq.log'), mdp_length(condition / 'eq.mdp')
    if not (condition / 'md.gro').is_file():
        return 'md', _tail_step(condition / 'md.log'), mdp_length(condition / 'md.mdp')
    return 'finishing', None, None


def _percent(condition, leg, step, steps, equilibration_ps, production_ps):
    """The share of simulated time done, or None while no leg has a readable step."""
    total_ps = equilibration_ps + production_ps
    if leg == 'finishing':
        return 100.0
    if leg not in ('eq', 'md') or total_ps <= 0:
        return None

    def partial(duration_ps):
        if step is None or not steps or steps <= 0:
            return None
        return duration_ps * min(1.0, max(0.0, step / steps))

    if leg == 'eq':
        done = partial(equilibration_ps)
        return None if done is None else round(100.0 * done / total_ps, 1)
    # Production starts only after equilibration wrote its final structure; when production's first step has not
    # printed yet the completed equilibration still gives the condition its known simulated-time share.
    done_md = 0.0 if step is None else partial(production_ps)
    if done_md is None or not (condition / 'eq.gro').is_file():
        return None
    return round(100.0 * (equilibration_ps + done_md) / total_ps, 1)


def _label(record, manifest_molality, directory_name):
    value = record.get('molality_requested')
    if value is None:
        value = manifest_molality
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return f'{value:g} molal'
    return str(value) if value is not None else directory_name


def _part(condition, directory_name, manifest_molality):
    condition_record = _read_json(condition / 'osmotic_condition.json') or {}
    label = _label(condition_record, manifest_molality, directory_name)
    outcome = _read_json(condition / 'condition.json') or {}
    state = outcome.get('status')
    if state not in ('complete', 'failed', 'running'):
        state = 'queued'

    leg = None
    percent = None
    detail = 'queued'
    if state == 'complete':
        percent = 100.0
        detail = 'complete'
    elif state != 'queued':
        leg, step, steps = _current_leg(condition)
        try:
            equilibration_ps = float(condition_record.get('equilibration_ps') or 0.0)
            production_ps = float(condition_record.get('production_ps') or 0.0)
        except (TypeError, ValueError):
            equilibration_ps = production_ps = 0.0
        percent = _percent(condition, leg, step, steps, equilibration_ps, production_ps)
        leg_label = _LEG_LABELS.get(leg, leg)
        if state == 'failed':
            detail = 'failed'
        elif leg_label is None:
            detail = 'running'
        elif percent is None:
            detail = leg_label
        else:
            detail = f'{leg_label} · {percent:g}%'

    # Only an active condition names its GPU: a queued one has not been assigned a slot yet, and a finished one's
    # device is history rather than something the reader is doing now.
    gpu = outcome.get('gpu') if state == 'running' else None
    if gpu in ('', None):
        gpu = None
    else:
        gpu = str(gpu)

    title_bits = [label, state]
    if gpu:
        title_bits.append(f'GPU {gpu}')
    if leg:
        title_bits.append(_LEG_LABELS.get(leg, leg))
    if percent is not None and state != 'complete':
        title_bits.append(f'{percent:g}% of simulated time')
    return {
        'key': directory_name,
        'label': label,
        'state': state,
        'gpu': gpu,
        'percent': percent,
        'leg': _LEG_LABELS.get(leg, leg) if leg else None,
        'text': detail,
        'title': ' · '.join(title_bits),
    }


def _entries(stage_dir, series):
    manifest = _read_json(stage_dir / 'conditions.json') or {}
    entries = [(str(item['directory']), item.get('molality'))
               for item in (manifest.get('conditions') or [])
               if isinstance(item, dict) and item.get('directory')]
    if entries:
        return entries
    return [(directory.name, None) for directory in sorted(series.iterdir()) if directory.is_dir()]


def reading(run_dir, stage_name, stage_dir=None, log_path=None):
    """The series as one part per concentration, or `{}` when the stage holds no condition directories.

    `log_path` is accepted for the `Protocol.progress` signature and ignored: the series' own stage log interleaves
    the conditions, which is exactly why this reader does not use it.
    """
    stage_dir = Path(stage_dir) if stage_dir is not None else Path(run_dir) / 'stages' / '01_simulate'
    series = stage_dir / 'conditions'
    if not series.is_dir():
        return {}
    parts = []
    for directory_name, manifest_molality in _entries(stage_dir, series):
        condition = series / directory_name
        if condition.is_dir():
            parts.append(_part(condition, directory_name, manifest_molality))
    if not parts:
        return {}
    counts = {state: 0 for state in _STATE_ORDER}
    for part in parts:
        counts[part['state']] += 1
    summary = ' · '.join(f'{counts[state]} {state}' for state in _STATE_ORDER if counts[state])
    return {'stage': stage_name, 'parts_label': 'Conditions', 'parts': parts, 'summary': summary}
