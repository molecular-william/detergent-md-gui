"""The osmotic series endpoint: one run that owns every concentration, refused before anything is created.

**The series is the run type.** A series used to be N `osmotic` jobs queued together sharing a `series_id`, which
`max_concurrent_runs: 1` turns into a one-condition series: `create_job` refuses the second with `CapacityFull`,
and nothing starts a job that is merely `queued`. So the route queues *one* job whose settings carry the
concentrations, and the run type builds and runs them one at a time.

A series is only comparable if every condition in it was built the same way, so this route still checks
everything first and creates nothing if anything is refused -- a half-queued series would be conditions whose
relationship to each other is a guess.
"""
import uuid
from pathlib import Path

from dashboard.execution import protocol
from dashboard.execution.coordination import admission
from dashboard.models import cg_imports, mappings
from dashboard.models.mappings import context as mapping_context
from dashboard.models.molecules import aa as aa_molecules
from dashboard.web.routes.common import coordinator, json_object
from detergent_validation.analysis.validation import osmotic as osmotic_validation
from detergent_validation.execution.adapters import osmotic
from detergent_validation.web import osmotic_figures, osmotic_series
from detergent_validation.web.routes.osmotic_catalogue import (  # noqa: F401
    PROVISIONAL_MAPPINGS,
    SOLUTE_DIRECTORY,
    _adapter_defaults,
    _imported_model,
    _molecule_folders,
    _saved_mappings,
    _sugar_record,
    catalogue_api,
    solute_root_for,
    static_setup,
)
from flask import Blueprint, Response, abort, current_app, jsonify, request

blueprint = Blueprint('osmotic', __name__)

def _requested_molalities(data):
    """The concentrations the caller named, through the run type's own parser, or a 400 naming its refusal.

    **No default, and that is the point.** A default used to be filled in here, which made a payload that named no
    concentrations and a payload that asked for the paper's six indistinguishable -- and left behind a series whose
    concentrations nobody had named. A payload with no `molalities` is the shape the hand-queued one-condition runs
    had, so it is refused with the run type's own reason rather than defaulted.
    """
    try:
        return osmotic.molalities(data.get(osmotic.SERIES_KEY))
    except ValueError as error:
        abort(400, str(error))


@blueprint.post('/api/osmotic/series')
def series_api():
    """Queue the series: one run, N concentrations, one directory each.

    Nothing is created until everything has been checked: the molecule is a sugar, the solvent files are there, the
    run type accepts the payload and every molality can be placed. The alternative -- creating what it can and
    reporting the rest -- leaves a series whose conditions do not correspond to each other.
    """
    c = coordinator()
    data = json_object() or request.form

    molecule_id = str(data.get('molecule_id') or '').strip()
    if not molecule_id:
        abort(400, 'molecule_id is required: a series belongs to one solute')
    try:
        aa_molecules.validate_id(molecule_id)
    except ValueError as exc:
        abort(400, str(exc))
    molecule_family = str(data.get('molecule_family') or '').strip() or None
    if molecule_family:
        try:
            aa_molecules.validate_family(molecule_family)
        except ValueError as exc:
            abort(400, str(exc))

    # The sugar gate at the door. `osmic.refuse_non_sugar` is the run type's own rule -- the carbohydrate registry
    # or the recogniser on the molecule's own structure -- and it is enforced here so the reason is a 400 the
    # caller reads rather than a failure inside a stage. The same function is the adapter's `readiness` blocker
    # and its `prepare` refusal, so a payload that reaches the coordinator without this route is refused too.
    refused = osmotic.refuse_non_sugar(molecule_id, molecule_root=c.ROOT / 'molecules', root=c.ROOT,
                                       family=molecule_family)
    if refused:
        abort(400, refused)

    imported_id = str(data.get('imported_id') or '').strip()
    solute_root = str(data.get('solute_root') or '').strip()
    solver_kind = str(data.get('solute_model_kind') or '').strip()
    if solver_kind and solver_kind not in osmotic.SOLUTE_MODEL_KINDS:
        abort(400, 'solute_model_kind must be one of ' + ', '.join(osmotic.SOLUTE_MODEL_KINDS))
    imported = None
    if imported_id:
        if solver_kind and solver_kind != 'imported':
            abort(400, 'imported_id is only valid with solute_model_kind "imported"')
        solver_kind = 'imported'
        try:
            imported = osmotic.imported_record(imported_id, molecule_id)
            folder = cg_imports.folder(imported_id)
        except (KeyError, ValueError, OSError) as exc:
            abort(400, str(exc))
        if solute_root and Path(solute_root).resolve() != folder.resolve():
            abort(400, f'solute_root {solute_root} is not the imported CG model folder {folder}')
        # The record folder is the solute root; it is resolved from the store rather than trusted as a free path.
        solute_root = str(folder)
    elif solver_kind == 'imported':
        abort(400, 'imported_id is required with solute_model_kind "imported"')

    mapping_candidate = str(data.get('mapping_candidate') or '').strip()
    if not solver_kind:
        solver_kind = 'prepared'
        if mapping_candidate:
            # A saved mapping with a parameterization is a solute model that is generated for the run. A raw
            # mapping has no bonded terms or coordinates, so it is never the model; at most it sized an older box,
            # and the prepared files are what is simulated.
            try:
                context = mapping_context.build_context(c.ROOT / 'molecules', molecule_id, molecule_family)
                candidate = mappings.get(mapping_candidate, context=context)
                osmotic.parameterized_mapping(candidate)
                solver_kind = 'parameterized_mapping'
            except (KeyError, ValueError, OSError):
                solver_kind = 'prepared'
    job_mapping_candidate = None
    if solver_kind == 'parameterized_mapping':
        if not mapping_candidate:
            abort(400, 'mapping_candidate is required with solute_model_kind "parameterized_mapping"')
        try:
            context = mapping_context.build_context(c.ROOT / 'molecules', molecule_id, molecule_family)
            candidate = mappings.get(mapping_candidate, context=context)
            osmotic.parameterized_mapping(candidate)
        except (KeyError, ValueError, OSError) as exc:
            abort(400, str(exc))
        if solute_root:
            abort(400, 'solute_root must not be given for a parameterized CG mapping: the run generates its '
                       'solute from the mapping revision')
        job_mapping_candidate = mapping_candidate
    elif solver_kind == 'm3_reference':
        if solute_root:
            abort(400, 'solute_root must not be given for an M3 reference: the run generates its solute from the '
                       'published topology and the molecule\'s mapped AA geometry')
        if mapping_candidate:
            abort(400, 'mapping_candidate is not valid with solute_model_kind "m3_reference"')
        try:
            osmotic.reference_model(molecule_id, molecule_root=c.ROOT / 'molecules', project_root=c.ROOT,
                                    family=molecule_family)
        except (KeyError, ValueError, OSError) as exc:
            abort(400, str(exc))
    elif solver_kind == 'prepared':
        if not solute_root:
            abort(400, 'solute_root is required: the directory holding ' + ', '.join(osmotic.SOLUTE_FILES))
    else:
        solver_kind = 'imported'

    try:
        admission.validate_run_type(dict(data, run_type='osmotic', solute_root=solute_root,
                                         imported_id=imported_id or None,
                                         solute_model_kind=solver_kind,
                                         mapping_candidate=job_mapping_candidate or ''))
    except ValueError as exc:
        abort(400, str(exc))

    molalities = _requested_molalities(data)
    profile = data.get('profile', 'standard')

    # The settings this run type accepts, asked of the run type: the route assembled the same union of two adapter
    # tables the runs route did, which is the answer for a run type only by coincidence.
    adapter = protocol.adapter_for('osmotic')
    base = {key: data.get(key) for key in {**adapter.settings_specs(), **adapter.choice_specs()}
            if data.get(key) not in (None, '')}
    series_id = uuid.uuid4().hex[:12]
    # The concentrations and the GPU pool are both lists, so neither is in the scalar/choice tables. They travel
    # through the run type's own normalizer, which is also where a value outside the box's range or a multi-GPU
    # request on a host with no devices is refused before a job exists.
    settings = dict(base, **{osmotic.SERIES_KEY: molalities, 'series_id': series_id,
                             'solute_model_kind': solver_kind})
    if solver_kind in ('parameterized_mapping', 'm3_reference'):
        settings.pop('solute_root', None)
    else:
        settings['solute_root'] = solute_root
    if imported is not None:
        settings['imported_id'] = imported['id']
    if data.get('mdrun_gpus') not in (None, ''):
        settings['mdrun_gpus'] = data.get('mdrun_gpus')
    try:
        settings = adapter.normalize_settings(settings, profile)
    except ValueError as exc:
        abort(400, str(exc))

    reference_run_id = data.get('reference_run_id') or None
    # The method is how the CG topology was fitted, not which workflow this is -- `pdc` posts `method: 'bartender'`
    # with `run_type: 'pdc'`. Fast_Forward is the method this repository's CG path fits with, so it is the default
    # here; a caller whose reference was fitted some other way names it.
    method = str(data.get('method') or 'fast_forward')
    label = f'{molecule_id} osmotic series · {len(molalities)} condition' + ('' if len(molalities) == 1 else 's')
    job = c.create_job(molecule_id, method, label, profile=profile, settings=settings,
                       reference_run_id=reference_run_id, mapping_candidate=job_mapping_candidate,
                       molecule_id=molecule_id, molecule_family=molecule_family, run_type='osmotic')

    return jsonify({'series_id': series_id, 'run_id': job['id'], 'label': job.get('label', ''),
                    'molecule_id': molecule_id, 'molecule_family': molecule_family,
                    'solute_root': solute_root,
                    'solute_model_kind': solver_kind,
                    'mapping_candidate': job_mapping_candidate,
                    'imported_id': imported['id'] if imported is not None else None,
                    'molalities': molalities, 'count': len(molalities),
                    'gpus': [int(gpu) for gpu in str(settings.get('mdrun_gpus') or '').split(',') if gpu]}), 201


@blueprint.get('/api/osmotic/conditions')
def conditions_api():
    """The series as it stands: one condition per molality, with the measured values beside them.

    Read from the runs directory rather than from the job store, because what the panel needs is what was *built and
    measured* -- the molality actually achieved and the report -- and both are files. `representative` then collapses
    the abandoned attempts, of which this series has many: thirteen at 0.5 molal and seven at 1.0, from the PLUMED
    work and the thread experiments. Those runs are why the number exists and are readable through their own run
    entries; they are not six extra rows here.

    Beside each condition is the measured value from `references/carbohydrate_osmotic_pressure_308K-v2.csv` for the
    condition's own sugar: interpolated between its rows, extrapolated from its last measured interval above the
    span, and absent below it. The dataset has no uncertainty column, so none is invented. The directory comes from
    the coordinator's own `RUNS` -- the path a fixture
    redirects -- rather than from the environment, so a test drives this route against a fixture instead of against
    whatever the developer's workspace happens to hold.
    """
    c = coordinator()
    runs = c.RUNS
    cache = current_app.extensions.setdefault('osmotic_conditions', {})
    run_dirs = sorted(runs.iterdir())
    live = {str(run_dir) for run_dir in run_dirs}
    for key in list(cache):
        if key not in live:
            cache.pop(key, None)
    conditions = []
    for run_dir in run_dirs:
        key = str(run_dir)
        signature = osmotic_series.conditions_signature(run_dir)
        remembered = cache.get(key)
        if remembered and remembered[0] == signature:
            conditions.extend(remembered[1])
        else:
            found = osmotic_series.conditions_for(run_dir)
            cache[key] = (signature, found)
            conditions.extend(found)
    shown = [dict(entry) for entry in osmotic_series.representative(conditions)]
    series = osmotic_validation.load_measured(c.ROOT / osmotic_validation.MEASURED_DATASET)
    for entry in shown:
        reference = osmotic_validation.measured_pressure(
            series, entry.get('molecule_id'), entry.get('molality_requested'))
        if reference is not None:
            entry['reference'] = reference
            measured = entry.get('measured')
            entry['ratio'] = (measured['pressure_bar'] / reference['pressure_bar']
                              if measured and reference['pressure_bar'] else None)
    molecules = {entry.get('molecule_id') for entry in shown if entry.get('molecule_id')}
    return jsonify({'molecule_id': next(iter(molecules)) if len(molecules) == 1 else osmotic_series.MOLECULE_FOR_SERIES,
                    'citation': osmotic_validation.MEASURED_DATASET.as_posix(),
                    'conditions': shown,
                    'measured': sum(1 for entry in shown if entry['measured']),
                    'total': len(shown),
                    'attempts_on_disk': len(conditions)})


# --- the comparison: one series per run, and one figure of the selection --------------------------------

def _osmotic_jobs(coordinator_object):
    """The run records of this run type, keyed by run id, for the status the file reader cannot know."""
    try:
        records = coordinator_object.database().all()
    except (OSError, ValueError):
        records = []
    return {record['id']: record for record in records if record.get('run_type') == 'osmotic'}


@blueprint.get('/api/osmotic/series')
def series_list_api():
    """Every osmotic run as one series, for the comparison rail and figure -- per run, never collapsed by molality."""
    c = coordinator()
    rows = osmotic_series.all_series(c.RUNS, jobs=_osmotic_jobs(c))
    return jsonify({'series': rows,
                    'citation': osmotic_validation.MEASURED_DATASET.as_posix(),
                    'measured_temperature_k': osmotic_series.MEASURED_TEMPERATURE_K,
                    'max_series': osmotic_series.MAX_SERIES})


@blueprint.post('/api/osmotic/figure.png')
def figure_api():
    """The selected series as one PNG, drawn per request and never stored.

    The selection is a body because a dozen ids and their order are not a query string; the same URL renders a
    different picture as soon as a condition publishes a newer report. Unknown ids are refused by name.
    """
    payload = json_object()
    runs = payload.get('runs') if isinstance(payload, dict) else None
    if not isinstance(runs, list) or not 1 <= len(runs) <= osmotic_series.MAX_SERIES:
        abort(400, f'runs must name 1–{osmotic_series.MAX_SERIES} osmotic series run ids')
    ids = []
    for run in runs:
        if not isinstance(run, str) or not run.strip():
            abort(400, f'a run id must be a non-empty string, not {run!r}')
        ids.append(run.strip())
    if len(set(ids)) != len(ids):
        abort(400, 'a run id is named more than once in the figure selection')
    c = coordinator()
    jobs = _osmotic_jobs(c)
    rows = [osmotic_series.series_by_id(c.RUNS, run_id, jobs=jobs) for run_id in ids]
    unknown = [run_id for run_id, row in zip(ids, rows) if row is None]
    if unknown:
        abort(400, 'unknown osmotic series: ' + ', '.join(unknown))
    try:
        png = osmotic_figures.render(rows, osmotic_validation.load_measured(),
                                     width=payload.get('width'), height=payload.get('height'))
    except ValueError as exc:
        abort(400, str(exc))
    return Response(png, mimetype='image/png', headers={'Cache-Control': 'no-store'})
