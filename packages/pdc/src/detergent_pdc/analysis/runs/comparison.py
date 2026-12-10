"""`pdc-comparison`: a pinned comparison of published analysis records.

A comparison is a view over other runs' records; this producer makes it reproducible. It stages each pinned attempt's
published `pdc-structure`, the `pdc-dynamics` record the pin names when it names one, and the run's published
`pdc-interaction-energy` (when one exists) plus the run's manifest and newest assessment, then writes one record with the
inputs verbatim and the numbers a paper would quote: the four
contact rows, the protein–head and protein–tail radial-distribution peaks and the distance between them, the
receptor–detergent energies, and the least-squares fit of those energies against the measured values the reader typed.
No trajectory is read, no GROMACS runs and nothing is recomputed: every number comes from a record the run already
published, at the attempt this comparison pins.

The pinned inputs are part of the record, not of any run: a run's attempt cannot be rewritten, so re-pinning is the
only way a comparison changes. `scientifically_validated` is false — a comparison of measurements is not a validation
of them.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

from dashboard import files
from detergent_pdc import palettes
from detergent_pdc.web import compare

RECORD = 'pdc-comparison.json'
SCHEMA_VERSION = 1
#: The chart kinds the page draws; the pinned record states which one was on screen.
CHART_KINDS = ('contacts', 'rdf', 'energy', 'shape', 'distributions', 'motion', 'convergence',
                'mobility')
#: An attempt directory's name: `NNNN-YYYYMMDD`.
ATTEMPT = re.compile(r'^\d{4}-\d{8}$')
#: A per-run override colour: the form's own spelling.
COLOUR = re.compile(r'^#[0-9a-fA-F]{6}$')
#: The stage directories an evaluation lives in, newest first by name.
ATTEMPT_PARENT = 'analyses'


# ------------------------------------------------------------------------------------------------------------------
# The payload


def validate_payload(payload):
    """The pinned comparison a request may queue: the runs and attempts, the view state, and nothing else.

    Every pin names the *attempt* it read, because "the newest attempt" changes and a figure does not. The palette,
    the overrides, the typed values and the chart are the page's state; they are pinned with the numbers so the same
    picture can be rebuilt, and none of them touches a run.
    """
    payload = payload or {}
    runs = payload.get('runs')
    if not isinstance(runs, list) or not 1 <= len(runs) <= compare.MAX_RUNS:
        raise ValueError(f'runs must be a list of 1–{compare.MAX_RUNS} pinned runs')
    pinned = []
    for entry in runs:
        if not isinstance(entry, dict):
            raise ValueError(f'a pinned run must be an object, not {entry!r}')
        run = entry.get('run')
        if not isinstance(run, str) or not run.strip():
            raise ValueError(f'a pinned run needs a non-empty run id, not {run!r}')
        attempt = entry.get('attempt')
        if not isinstance(attempt, str) or not ATTEMPT.match(attempt):
            raise ValueError(f'attempt for {run!r} must look like 0001-20260101, not {attempt!r}')
        energy_attempt = entry.get('energy_attempt')
        if energy_attempt is not None and (not isinstance(energy_attempt, str) or not ATTEMPT.match(energy_attempt)):
            raise ValueError(f'energy_attempt for {run!r} must look like 0001-20260101, not {energy_attempt!r}')
        dynamics_attempt = entry.get('dynamics_attempt')
        if dynamics_attempt is not None and (not isinstance(dynamics_attempt, str)
                                             or not ATTEMPT.match(dynamics_attempt)):
            raise ValueError(f'dynamics_attempt for {run!r} must look like 0001-20260101, '
                             f'not {dynamics_attempt!r}')
        pinned.append({'run': run.strip(), 'attempt': attempt,
                       **({'energy_attempt': energy_attempt} if energy_attempt else {}),
                       **({'dynamics_attempt': dynamics_attempt} if dynamics_attempt else {})})
    ids = [entry['run'] for entry in pinned]
    if len(set(ids)) != len(ids):
        raise ValueError('a run is pinned twice')

    palette = payload.get('palette')
    if palette not in palettes.book():
        raise ValueError(f'palette must be one of {", ".join(sorted(palettes.book()))}, not {palette!r}')
    chart = payload.get('chart')
    if chart not in CHART_KINDS:
        raise ValueError(f'chart must be one of {", ".join(CHART_KINDS)}, not {chart!r}')

    colours = payload.get('colours') or {}
    if not isinstance(colours, dict):
        raise ValueError(f'colours must be an object of run id to colour, not {colours!r}')
    for run, colour in colours.items():
        if run not in ids:
            raise ValueError(f'colours names {run!r}, which is not a pinned run')
        if not isinstance(colour, str) or not COLOUR.match(colour):
            raise ValueError(f'colour for {run!r} must look like #2455b0, not {colour!r}')

    annotations = payload.get('annotations') or {}
    if not isinstance(annotations, dict):
        raise ValueError(f'annotations must be an object of run id to number, not {annotations!r}')
    typed = {}
    for run, value in annotations.items():
        if run not in ids:
            raise ValueError(f'annotations names {run!r}, which is not a pinned run')
        if value is None:
            typed[run] = None
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f'annotation for {run!r} must be a number or null, not {value!r}')
        typed[run] = float(value)

    return {'runs': pinned, 'palette': palette, 'chart': chart,
            'colours': {run: colour for run, colour in colours.items()}, 'annotations': typed}


# ------------------------------------------------------------------------------------------------------------------
# Sources: the pinned attempts, resolved from disk


def _run_dir(run_dir, run_id):
    """The pinned run's directory: the host run itself, or a sibling under `runs/`."""
    run_dir = Path(run_dir)
    if run_dir.name == str(run_id):
        return run_dir
    return run_dir.parent / str(run_id)


def _published_attempt(run_dir, run_id, kind, attempt):
    """The published record of one pinned attempt, or a refusal naming the run and the attempt."""
    directory = Path(run_dir) / ATTEMPT_PARENT / kind / attempt
    try:
        result = json.loads((directory / 'result.json').read_text())
    except (OSError, ValueError):
        raise ValueError(f'{run_id} has no {kind} attempt {attempt}; re-pin the comparison from the tab') from None
    output = str(result.get('output_directory') or 'output')
    record = directory / output / f'{kind}.json'
    if not record.is_file():
        raise ValueError(f'{run_id} attempt {attempt} published no {kind}.json; re-pin the comparison from the tab')
    return record


def _newest_attempt(run_dir, run_id, kind):
    """The newest published attempt of a kind, or None; the producer and the hook both resolve the same way."""
    parent = Path(run_dir) / ATTEMPT_PARENT / kind
    found = []
    for result in parent.glob('*/result.json') if parent.is_dir() else ():
        try:
            payload = json.loads(result.read_text())
        except (OSError, ValueError):
            continue
        output = str(payload.get('output_directory') or 'output')
        record = result.parent / output / f'{kind}.json'
        if record.is_file():
            found.append((result.stat().st_mtime, result.parent.name, record))
    return max(found)[1:] if found else None


def _newest_assessment(run_dir):
    found = sorted(Path(run_dir).glob('stages/*/assessment.json'), key=lambda path: path.stat().st_mtime)
    return found[-1] if found else None


def sources(run_dir, payload=None):
    """Stage every pinned attempt's published records plus the run's manifest and newest assessment.

    The worker stages each entry as a link; a file from outside the host run is copied into the host run's `sources/`
    once, which is what makes the comparison readable from the host after a move. The keys are the ones `run` reads.
    """
    pinned = validate_payload(payload)
    entries = {}
    for entry in pinned['runs']:
        run_id = entry['run']
        directory = _run_dir(run_dir, run_id)
        if not directory.is_dir():
            raise ValueError(f'{run_id} is not under this workspace; the comparison cannot pin it')
        entries[f'compare/{run_id}/structure.json'] = _published_attempt(
            directory, run_id, 'pdc-structure', entry['attempt'])
        energy = entry.get('energy_attempt')
        if energy:
            entries[f'compare/{run_id}/energy.json'] = _published_attempt(
                directory, run_id, 'pdc-interaction-energy', energy)
        else:
            newest = _newest_attempt(directory, run_id, 'pdc-interaction-energy')
            if newest is not None:
                entries[f'compare/{run_id}/energy.json'] = newest[1]
        # A pin that named a dynamics record stages that one; one that named none stages none, because "the newest
        # record" changes and a pin states the attempt the page drew.
        dynamics = entry.get('dynamics_attempt')
        if dynamics:
            entries[f'compare/{run_id}/dynamics.json'] = _published_attempt(
                directory, run_id, 'pdc-dynamics', dynamics)
        manifest = directory / 'manifest.json'
        if manifest.is_file():
            entries[f'compare/{run_id}/manifest.json'] = manifest
        assessment = _newest_assessment(directory)
        if assessment is not None:
            entries[f'compare/{run_id}/assessment.json'] = assessment
    return entries


# ------------------------------------------------------------------------------------------------------------------
# The record


def _peak(entries, first, second):
    """One radial-distribution row's strongest shell from the record's own entries, or None when it is absent.

    Read from the published record rather than the assembled row: the page's row carries the curves, not the peak the
    producer already reported, and this is the number a paper quotes.
    """
    for entry in entries or []:
        if entry.get('first') == first and entry.get('second') == second:
            peak = entry.get('first_peak_nm')
            return None if peak is None else {'peak_nm': peak, 'peak_g': entry.get('first_peak_g')}
    return None


def _contact(row, first, second):
    for group in (row.get('contacts') or {}).get('groups') or []:
        if group.get('first') == first and group.get('second') == second:
            return group
    return None


def _gap(row, first, unit):
    """Head mean minus tail mean for one contact side, with the unit, or nulls when a row is absent."""
    head, tail = _contact(row, first, 'head'), _contact(row, first, 'tail')
    if not head or not tail or head.get('mean') is None or tail.get('mean') is None:
        return {'unit': unit, 'head_mean': None, 'tail_mean': None, 'gap': None}
    return {'unit': unit, 'head_mean': head.get('mean'), 'tail_mean': tail.get('mean'),
            'gap': round(float(head['mean']) - float(tail['mean']), 6)}


def _energy_total(row):
    """The receptor–detergent short-range total, or None: the pair the energy scatter plots."""
    for pair in (row.get('energy') or {}).get('pairs') or []:
        if pair.get('first') == 'protein' and pair.get('second') == 'detergent':
            return pair.get('total_mean_kj_mol')
    return None


def energy_fit(rows):
    """Least squares of the energy against the typed measured values: the pinned version of the page's fit."""
    points = []
    for row in rows:
        total = _energy_total(row)
        measured = row.get('measured')
        if total is not None and measured is not None:
            points.append((float(total), float(measured)))
    if len(points) < 2:
        return {'points': len(points), 'slope': None, 'intercept': None, 'r2': None}
    mean_x = sum(x for x, _ in points) / len(points)
    mean_y = sum(y for _, y in points) / len(points)
    sxx = sum((x - mean_x) ** 2 for x, _ in points)
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in points)
    syy = sum((y - mean_y) ** 2 for _, y in points)
    if not sxx:
        return {'points': len(points), 'slope': None, 'intercept': None, 'r2': None}
    slope = sxy / sxx
    return {'points': len(points), 'slope': round(slope, 6), 'intercept': round(mean_y - slope * mean_x, 6),
            'r2': round((sxy * sxy) / (sxx * syy), 6) if syy else None}


def run(work, payload=None):
    """Read the staged pinned records, write `pdc-comparison.json`, and answer the record."""
    pinned = validate_payload(payload)
    rows = []
    for entry in pinned['runs']:
        run_id = entry['run']
        base = Path(work) / 'compare' / run_id
        structure = files.read_json(base / 'structure.json')
        if structure is None:
            raise ValueError(f'{run_id} structure record is not staged; the comparison cannot be pinned')
        manifest = files.read_json(base / 'manifest.json') or {}
        assessment = files.read_json(base / 'assessment.json')
        energy = files.read_json(base / 'energy.json')
        dynamics = files.read_json(base / 'dynamics.json')
        # The page pins the energy attempt it drew. A payload that omits it pinned whatever was newest at staging, and
        # the record then states only the structure attempt it can know -- never a guess at the energy one.
        row = compare.row(run_id, manifest.get('label') or run_id, manifest, assessment, structure,
                          entry['attempt'], energy, entry.get('energy_attempt'),
                          dynamics=dynamics, dynamics_attempt=entry.get('dynamics_attempt'))
        row['measured'] = pinned['annotations'].get(run_id)
        row['contact_gap'] = {'protein': _gap(row, 'protein', 'molecules'),
                              'water': _gap(row, 'water', 'bead pairs')}
        head, tail = (_peak(structure.get('rdf'), 'protein', 'head'),
                      _peak(structure.get('rdf'), 'protein', 'tail'))
        row['rdf_peaks'] = {'head': head, 'tail': tail,
                            'tail_minus_head_nm': (round(tail['peak_nm'] - head['peak_nm'], 6)
                                                   if head and tail else None)}
        rows.append(row)
    compare.comparability(rows)
    record = {'schema_version': SCHEMA_VERSION, 'kind': 'pdc-comparison', 'created_at': files.now_iso(),
              'inputs': pinned, 'runs': rows, 'energy_fit': energy_fit(rows),
              'method': ("A pinned comparison reads published analysis records only: each run at the attempt this "
                         "record pins, its contact rows and radial-distribution peaks from `pdc-structure`, and its "
                         "receptor energies from `pdc-interaction-energy`. The contact gaps are head mean minus tail "
                         "mean within a run, never between runs. The energy fit is a least-squares line over the runs "
                         "that have both an energy and the measured value the reader typed; the typed values belong to "
                         "the comparison, not to any run."),
              'caveats': ["A comparison of measurements, not a validation of them: scientifically_validated is false.",
                          "A run measured differently (a different cutoff, contact unit or production leg) is flagged "
                          "in its row's comparability reasons and cannot sit in the same ranking.",
                          "The drawn figures are the page's; this record pins the inputs and the numbers, not a PNG."],
              'scientifically_validated': False}
    files.atomic_json(Path(work) / RECORD, record)
    return record
