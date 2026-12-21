"""One osmotic series per run, read from its own files for the comparison panel.

The panel used to read `GET /api/osmotic/conditions`, which collapses one row per molality across every run. That
is right for one focused series and wrong for comparing two sugars or two parameterizations of one sugar: two runs
at the same requested molality are two rows, not one. This reader keeps each run's conditions together and attaches
the measured reference at the molality the run actually built.

It reads files only -- `manifest.json`, each condition's `osmotic_condition.json`/`condition.json`/
`osmotic-pressure.json` -- and the measured dataset. No trajectory, no GROMACS, no render.
"""
from __future__ import annotations

import json
from pathlib import Path

from dashboard.analysis.runs import layout
from detergent_validation.analysis.validation import osmotic as measured
from detergent_validation.execution.adapters import osmotic

#: The molecule a condition belongs to when its manifest is missing: this panel described only Maltose before other
#: sugars had series.
MOLECULE_FOR_SERIES = 'Maltose'
#: The temperature the measured 308 K dataset was taken at (Ebrahimi & Sadeghi 2016).
MEASURED_TEMPERATURE_K = 308.15
#: A build that lands more than this fraction away from the requested molality is labelled, not hidden.
MOLALITY_TOLERANCE = 0.05
#: The figure can draw at most this many selected series at once.
MAX_SERIES = 12


def _manifest(run_dir):
    path = Path(run_dir) / 'manifest.json'
    if not path.is_file():
        return {}
    try:
        document = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return document if isinstance(document, dict) else {}


def run_molecule(run_dir):
    manifest = _manifest(run_dir)
    molecule_id = manifest.get('molecule_id') if manifest else None
    return molecule_id or MOLECULE_FOR_SERIES


def condition_for(directory, run_id=None, molecule_id=None):
    """One condition as the comparison needs it, read from its own files."""
    directory = Path(directory)
    record_path = directory / 'osmotic_condition.json'
    if not record_path.is_file():
        return None
    try:
        record = json.loads(record_path.read_text())
    except (OSError, ValueError):
        return None
    condition = {'run_id': run_id or directory.parent.parent.name,
                 'condition': directory.name,
                 'molecule_id': molecule_id or MOLECULE_FOR_SERIES,
                 'molality_requested': record.get('molality_requested'),
                 'molality_achieved': record.get('molality_achieved'),
                 'solute_molecules': record.get('solute_molecules'),
                 'dividing_area_nm2': record.get('dividing_area_nm2'),
                 'temperature_k': record.get('temperature'),
                 'production_ps': record.get('production_ps'),
                 'equilibration_ps': record.get('equilibration_ps'),
                 'output_interval_ps': record.get('output_interval_ps'),
                 'solute_itp': ((record.get('paths') or {}).get('solute.itp')),
                 'attempted_at': record_path.stat().st_mtime,
                 'state': None, 'measured': None}
    outcome_path = directory / 'condition.json'
    if outcome_path.is_file():
        try:
            condition['state'] = json.loads(outcome_path.read_text()).get('status')
        except (OSError, ValueError):
            condition['state'] = None
    report_path = directory / 'osmotic-pressure.json'
    if report_path.is_file():
        try:
            condition['measured'] = json.loads(report_path.read_text())
        except (OSError, ValueError):
            condition['measured'] = None
    return condition


def conditions_for(run_dir):
    """Every condition a run directory holds, in the series layout or the legacy one."""
    run_dir = Path(run_dir)
    molecule_id = run_molecule(run_dir)
    stage = layout.stage_root(run_dir) / '01_simulate'
    conditions = []
    series = stage / osmotic.CONDITIONS_DIRECTORY
    if series.is_dir():
        conditions = [condition for directory in sorted(series.iterdir()) if directory.is_dir()
                      and (condition := condition_for(directory, run_dir.name, molecule_id))]
    if conditions:
        return conditions
    condition = condition_for(stage, run_dir.name, molecule_id)
    return [condition] if condition else []


def representative(conditions):
    """One condition per molality: the measured attempt if any, otherwise the most recent one."""
    best = {}
    for condition in conditions:
        key = condition['molality_requested']
        current = best.get(key)
        if current is None:
            best[key] = condition
            continue
        if condition['measured'] and not current['measured']:
            best[key] = condition
        elif bool(condition['measured']) == bool(current['measured']) and \
                condition['attempted_at'] > current['attempted_at']:
            best[key] = condition
    return sorted(best.values(), key=lambda entry: (entry['molality_requested'] is None,
                                                    entry['molality_requested'] or 0.0))


def conditions_signature(run_dir):
    """Fingerprint the files a run's conditions are read from, so unchanged runs are not re-parsed."""
    stage = layout.stage_root(run_dir) / '01_simulate'
    series = stage / osmotic.CONDITIONS_DIRECTORY
    directories = [stage] + ([directory for directory in sorted(series.iterdir()) if directory.is_dir()]
                             if series.is_dir() else [])
    signature = []
    for directory in directories:
        entries = []
        for name in ('osmotic_condition.json', 'condition.json', 'osmotic-pressure.json'):
            try:
                stat = (directory / name).stat()
            except OSError:
                entries.append(None)
            else:
                entries.append((stat.st_mtime_ns, stat.st_size))
        signature.append((directory.name, tuple(entries)))
    return tuple(signature)


def _model_summary(block, molecule_id):
    """A compact, display-ready solute model record from a manifest's stored block."""
    kind = str(block.get('kind') or 'prepared')
    if kind == 'imported':
        name = block.get('name') or block.get('imported_id')
        return {'kind': 'imported', 'name': name, 'label': f'Imported — {name}',
                'solute_root': block.get('solute_root'), 'files': block.get('files')}
    if kind == 'parameterized_mapping':
        revision = block.get('revision')
        name = block.get('name') or 'parameterized mapping'
        return {'kind': kind, 'name': name, 'revision': revision,
                'address': block.get('address'),
                'coordinates': block.get('coordinates'),
                'mapping_content_hash': block.get('mapping_content_hash'),
                'preprocess': (block.get('preprocess') or {}).get('status'),
                'label': f'{name} · revision {revision}'}
    return {'kind': kind, 'label': block.get('label') or 'Prepared solute files',
            'entry': block.get('entry'), 'source': block.get('source'),
            'sha256': block.get('sha256'), 'verified': block.get('verified'),
            'solute_root': block.get('solute_root'), 'warning': block.get('warning'),
            'files': block.get('files')}


def _solute_model(run_dir, manifest, conditions, molecule_id):
    """What this run simulated, preferring the run's own recorded block and the built files over a guess."""
    blocks = [manifest.get('solute_model'),
              (manifest.get('series') or {}).get('solute_model')]
    for block in blocks:
        if isinstance(block, dict) and block:
            return _model_summary(block, molecule_id)
    parameterization = manifest.get('parameterization')
    if isinstance(parameterization, dict) and parameterization.get('kind') == 'imported':
        return _model_summary({'kind': 'imported', **parameterization}, molecule_id)
    # An older run records no model block. Read the solute topology the condition actually points at; only its
    # recorded provenance header decides what it is.
    for condition in conditions:
        path = condition.get('solute_itp')
        if path and Path(path).is_file():
            return osmotic.read_solute_model(Path(path).parent, molecule_id)
    root = ((manifest.get('settings') or {}).get('solute_root')
            or manifest.get('solute_root'))
    if root and (Path(root) / 'solute.itp').is_file():
        return osmotic.read_solute_model(root, molecule_id)
    return {'kind': 'prepared', 'label': 'Prepared solute files', 'warning': 'the solute model is not recorded'}


def _series_label(molecule_id, model):
    kind = model.get('kind')
    if kind == 'm3_reference':
        return f'{molecule_id} · M3 reference'
    if kind == 'parameterized_mapping':
        return f"{molecule_id} · {model.get('name')} · revision {model.get('revision')}"
    if kind == 'imported':
        return f"{molecule_id} · imported {model.get('name')}"
    return f"{molecule_id} · {model.get('label') or 'prepared solute'}"


def _achieved(condition):
    value = condition.get('molality_achieved')
    if value is None:
        value = condition.get('molality_requested')
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _series_status(conditions, job):
    if isinstance(job, dict) and job.get('status'):
        return str(job['status'])
    states = [condition.get('state') for condition in conditions]
    if not conditions:
        return 'queued'
    if all(state == 'complete' for state in states):
        return 'completed'
    if any(state == 'running' for state in states):
        return 'running'
    if any(state == 'failed' for state in states):
        return 'failed'
    return 'queued'


def series_for(run_dir, *, job=None, measured_series=None):
    """One run as a comparison row: its conditions, achieved molality, measured reference and model."""
    run_dir = Path(run_dir)
    manifest = _manifest(run_dir)
    molecule_id = manifest.get('molecule_id') or run_molecule(run_dir)
    conditions = representative(conditions_for(run_dir))
    model = _solute_model(run_dir, manifest, conditions, molecule_id)
    if measured_series is None:
        measured_series = measured.load_measured()
    warnings = []
    temperatures = sorted({float(condition['temperature_k']) for condition in conditions
                           if condition.get('temperature_k') is not None})
    temperature = temperatures[0] if temperatures else None
    if temperature is not None and abs(temperature - MEASURED_TEMPERATURE_K) > 0.05:
        warnings.append(f'{temperature:g} K differs from the measured dataset at {MEASURED_TEMPERATURE_K:g} K')
    rows = []
    for condition in conditions:
        x = _achieved(condition)
        requested = condition.get('molality_requested')
        if (x is not None and requested is not None and float(requested) > 0
                and abs(x - float(requested)) / float(requested) > MOLALITY_TOLERANCE):
            warning = f'{requested:g} molal was built at {x:.3g} molal'
            warnings.append(warning)
            condition = dict(condition)
            condition['molality_warning'] = warning
        reference = measured.measured_pressure(measured_series, molecule_id, x) if x is not None else None
        report = condition.get('measured')
        ratio = (report.get('pressure_bar') / reference['pressure_bar']
                 if report and reference and reference.get('pressure_bar') else None)
        rows.append(dict(condition, molality=x, reference=reference, ratio=ratio,
                         reference_extrapolated=bool(reference and reference.get('extrapolated'))))
    production = next((condition.get('production_ps') for condition in conditions
                       if condition.get('production_ps') is not None), None)
    equilibration = next((condition.get('equilibration_ps') for condition in conditions
                          if condition.get('equilibration_ps') is not None), None)
    interval = next((condition.get('output_interval_ps') for condition in conditions
                     if condition.get('output_interval_ps') is not None), None)
    expected = []
    for condition in ((manifest.get('series') or {}).get('conditions') or []):
        if isinstance(condition, dict) and condition.get('molality') is not None:
            expected.append(float(condition['molality']))
    if not expected:
        expected = [float(value) for value in ((manifest.get('settings') or {}).get('molalities') or [])]
    prepared_at = manifest.get('prepared_at') or ''
    return {
        'run_id': run_dir.name,
        'label': _series_label(molecule_id, model),
        'molecule_id': molecule_id,
        'solute_model': model,
        'status': _series_status(conditions, job),
        'temperature_k': temperature,
        'production_ps': production,
        'equilibration_ps': equilibration,
        'output_interval_ps': interval,
        'duration_ns': production / 1000.0 if production is not None else None,
        'equilibration_ns': equilibration / 1000.0 if equilibration is not None else None,
        'conditions': rows,
        'expected_molalities': expected,
        'n_conditions': len(rows),
        'n_measured': sum(1 for row in rows if row.get('measured')),
        'warnings': warnings,
        'prepared_at': prepared_at,
        'updated_at': max([condition['attempted_at'] for condition in conditions] or [0.0]),
    }


def _is_osmotic(manifest, job):
    if manifest.get('run_type') == 'osmotic':
        return True
    return isinstance(job, dict) and job.get('run_type') == 'osmotic'


def all_series(root, *, jobs=None, measured_series=None):
    """Every osmotic series on disk, newest first. `jobs` maps run id to its job record when available."""
    root = Path(root)
    if not root.is_dir():
        return []
    jobs = jobs or {}
    if measured_series is None:
        measured_series = measured.load_measured()
    found = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir() or directory.is_symlink():
            continue
        manifest = _manifest(directory)
        job = jobs.get(directory.name)
        if not _is_osmotic(manifest, job):
            continue
        row = series_for(directory, job=job, measured_series=measured_series)
        row['updated_at'] = max(row.get('updated_at') or 0.0, directory.stat().st_mtime)
        found.append(row)
    return sorted(found, key=lambda row: row['updated_at'], reverse=True)


def series_by_id(root, run_id, *, jobs=None, measured_series=None):
    """One series by run id, or None."""
    run_id = str(run_id or '')
    if not run_id or '/' in run_id or '\\' in run_id or run_id in ('.', '..'):
        return None
    for row in all_series(root, jobs=jobs, measured_series=measured_series):
        if row['run_id'] == run_id:
            return row
    return None
