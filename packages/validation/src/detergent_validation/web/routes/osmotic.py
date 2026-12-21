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

from dashboard.execution import devices, protocol, tools
from dashboard.execution.coordination import admission
from dashboard.models import cg_imports, mappings
from dashboard.models.mappings import context as mapping_context
from dashboard.models.molecules import aa as aa_molecules
from dashboard.web.routes.common import coordinator, json_object
from detergent_validation.analysis.validation import osmotic as osmotic_validation
from detergent_validation.execution.adapters import osmotic, osmotic_box, osmotic_mdp
from detergent_validation.web import osmotic_figures, osmotic_series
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

    # The sugar gate at the door. `osmic.refuse_non_sugar` is the run type's own rule -- the carbohydrate registry
    # or the recogniser on the molecule's own structure -- and it is enforced here so the reason is a 400 the
    # caller reads rather than a failure inside a stage. The same function is the adapter's `readiness` blocker
    # and its `prepare` refusal, so a payload that reaches the coordinator without this route is refused too.
    refused = osmotic.refuse_non_sugar(molecule_id, molecule_root=c.ROOT / 'molecules', root=c.ROOT)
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
                context = mapping_context.build_context(c.ROOT / 'molecules', molecule_id)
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
            context = mapping_context.build_context(c.ROOT / 'molecules', molecule_id)
            candidate = mappings.get(mapping_candidate, context=context)
            osmotic.parameterized_mapping(candidate)
        except (KeyError, ValueError, OSError) as exc:
            abort(400, str(exc))
        if solute_root:
            abort(400, 'solute_root must not be given for a parameterized CG mapping: the run generates its '
                       'solute from the mapping revision')
        job_mapping_candidate = mapping_candidate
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
    if solver_kind == 'parameterized_mapping':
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
                       molecule_id=molecule_id, run_type='osmotic')

    return jsonify({'series_id': series_id, 'run_id': job['id'], 'label': job.get('label', ''),
                    'molecule_id': molecule_id, 'solute_root': solute_root,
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


# --- the set-up door: GET /api/osmotic/catalogue ---------------------------------------------------------------
#
# The panel renders this answer; it recomputes none of it. Three things decide whether a carbohydrate can be
# run, and every one of them is a fact about the tree rather than a guess made in JavaScript: the molecule has a
# folder under `molecules/`, so its beads can be mapped at all; a saved CG mapping exists for it, so
# `osmotic.solute_bead_radii` has radii and `prepare` can size the box; and its solute files are present, so
# `prepare` can copy the molecule, its topology and the water tile. What is missing is named.

#: The carbohydrate vocabulary now lives in the run type itself (`osmic.carbohydrate_names`), because it is the
#: Where a molecule's solute files sit: under the selected workspace, beside `runs/`. Resolved here and never
#: typed into a field -- a free-text filesystem path in a browser form is the wrong control for it.
SOLUTE_DIRECTORY = 'osmotic'

#: The mapping facts that are standing decisions rather than measurements, so the panel can say them where the
#: blocker is shown. `AGENTS.md`: the recogniser maps one hexopyranose ring and preserves the rest of the graph
#: as a draft, so a generated Sucrose mapping is a diagnostic input, not an official Martini parameter set.
PROVISIONAL_MAPPINGS = {
    'Sucrose': 'the mapping is provisional: the recogniser maps one hexopyranose ring and preserves the rest as '
               'a draft (AGENTS.md), so a generated Sucrose mapping is a diagnostic input, not an official '
               'Martini parameter set',
}


def _molecule_folders(root):
    """The molecule directories the repository carries, which is where a mapping context can be built from."""
    directory = Path(root) / 'molecules'
    if not directory.is_dir() or directory.is_symlink():
        return []
    return [entry.name for entry in sorted(directory.iterdir())
            if entry.is_dir() and not entry.is_symlink() and not entry.name.startswith('.')]


def _saved_mappings(root, molecule_id):
    """A molecule's saved CG mappings, with the parameterization check each one needs to be a solute model.

    A mapping is only a *model* when it has a current parameterization revision with stored starting coordinates
    and a complete topology that passes GROMACS preprocessing. A raw mapping is still returned so the panel can
    say it was seen and is not offered; it is never selectable as the simulated solute.
    """
    try:
        context = mapping_context.build_context(Path(root) / 'molecules', molecule_id)
    except (OSError, ValueError):
        return []
    found = []
    for item in mappings.list_candidates(context=context):
        if item.get('error'):
            continue
        entry = {'file': item['file'], 'name': item.get('name') or item['file'], 'raw_only': True}
        try:
            info = osmotic.parameterized_model_info(item)
            revision = info['revision']
            check = info['preprocess']
            blockers = []
            if check.get('status') != 'passed':
                blockers.append(f'parameterization revision {revision.get("revision")} failed GROMACS '
                                f'preprocessing ({check.get("status")})'
                                + (f': {check.get("detail")}' if check.get('detail') else ''))
            if not info['bead_radii']:
                blockers.append('the parameterization topology declares no physical bead radii to size the box from')
            entry.update({
                'raw_only': False, 'parameterized': True,
                'revision': revision.get('revision'),
                'label': f"{entry['name']} · revision {revision.get('revision')}",
                'address': info['address'],
                'preprocess': check.get('status'),
                'ready': not blockers,
                'state': 'ready' if not blockers else 'refused',
                'blockers': blockers,
            })
        except (KeyError, ValueError, OSError) as exc:
            entry.update({'parameterized': False, 'ready': False, 'state': 'refused',
                          'reason': str(exc), 'blockers': [str(exc)],
                          'label': f"{entry['name']} · no usable parameterization"})
        found.append(entry)
    return found


def solute_root_for(coordinator_object, molecule_id):
    """The directory `prepare` copies a molecule's files out of, resolved for the selected workspace."""
    return Path(coordinator_object.RUNS).parent / SOLUTE_DIRECTORY / str(molecule_id).lower()


def _imported_model(record):
    """One imported CG model as the osmotic panel offers it: its folder, files and state.

    The same three states the mapping path uses: `ready` when the model passed preprocessing, its files verify and
    it supplies physical beads; `blocked` when a solute file or the placement tool is missing; `refused` when the
    model itself cannot be used (a failed or unavailable preprocessing check, changed files, or no physical beads).
    """
    identifier = record['id']
    name = record.get('name') or identifier
    model = record.get('model') or {}
    root = cg_imports.folder(identifier)
    check = (record.get('checks') or {}).get('preprocess') or {}
    blockers = []
    model_error = None
    if check.get('status') != 'passed':
        detail = str(check.get('detail') or '').strip()
        model_error = (f'Imported CG model {name} has not passed GROMACS preprocessing '
                       f'({check.get("status") or "unknown"})' + (f': {detail}' if detail else ''))
    else:
        try:
            cg_imports.verify(record)
            radii, count = osmotic.imported_solute(record)
            if not radii:
                model_error = f'Imported CG model {name} has no physical beads to size the box from'
        except (OSError, ValueError) as exc:
            model_error = str(exc)
    if model_error:
        blockers.append(model_error)
    missing = [name for name in osmotic.SOLUTE_FILES if not (root / name).is_file()]
    present = [name for name in osmotic.SOLUTE_FILES if name not in missing]
    if missing:
        blockers.append(f'Solute files not prepared: {root} is missing ' + ', '.join(missing))
    polyply = tools.tool_path('polyply')
    if not polyply:
        blockers.append('Polyply is not available: declare the polyply executable in workspace/config/tools.json')
    if model_error:
        state = 'refused'
    elif missing or not polyply:
        state = 'blocked'
    else:
        state = 'ready'
    return {'id': identifier, 'kind': 'imported', 'name': name, 'molecule_id': record.get('molecule_id'),
            'model': model, 'residue': model.get('residue'), 'beads': model.get('beads'),
            'charge': model.get('net_charge'), 'preprocess': check.get('status'),
            'solute_root': str(root),
            'solute_files': list(osmotic.SOLUTE_FILES),
            'solute_files_present': len(present), 'solute_files_missing': missing,
            'ready': state == 'ready', 'state': state, 'blockers': blockers}


def _sugar_record(coordinator_object, molecule_id, folder_exists):
    """One carbohydrate as the panel needs it: what is there, what is missing, and which solute models can run.

    The selectable models are complete parameterized models only: the prepared files (the published M3 reference
    or a complete fitted topology), each saved mapping that has a current parameterization revision and stored
    coordinates, and each imported CG model. A raw saved mapping is reported as seen but not offered.
    """
    root = coordinator_object.ROOT
    saved = _saved_mappings(root, molecule_id) if folder_exists else []
    solute_root = solute_root_for(coordinator_object, molecule_id)
    missing = [name for name in osmotic.SOLUTE_FILES if not (solute_root / name).is_file()]
    present = [name for name in osmotic.SOLUTE_FILES if name not in missing]
    polyply = tools.tool_path('polyply')
    provisional = PROVISIONAL_MAPPINGS.get(molecule_id)
    imported_models = [_imported_model(record) for record in cg_imports.records(molecule_id=molecule_id)]

    models = []
    # The prepared files are one model, and their own header says which one: M3 reference, a Fast-Forward fit, or
    # an unrecognised complete topology. Missing files or a contradiction is a blocked option, not a silent ready.
    prepared_model = None
    if not missing:
        model = osmotic.read_solute_model(solute_root, molecule_id)
        topology = (solute_root / 'solute.itp').read_text(errors='replace')
        radii = osmotic.solute_bead_radii_from_topology(topology)
        blocked = []
        if model.get('warning'):
            blocked.append(str(model['warning']))
        if not radii:
            blocked.append('solute.itp declares no physical bead radii, so the box cannot be sized')
        if not polyply:
            blocked.append('Polyply is not available: declare the polyply executable in workspace/config/tools.json')
        state = 'ready' if not blocked else 'refused'
        prepared_model = {
            'kind': model.get('kind') if model.get('kind') in ('m3_reference', 'prepared') else 'prepared',
            'id': 'prepared', 'name': model.get('label'),
            'label': model.get('label'), 'solute_model_kind': 'prepared',
            'solute_root': str(solute_root),
            'entry': model.get('entry'), 'source': model.get('source'),
            'sha256': model.get('sha256'), 'verified': model.get('verified'),
            'ready': state == 'ready', 'state': state, 'blockers': blocked,
            'solute_files_present': len(present), 'solute_files_missing': missing,
            'warning': model.get('warning'),
        }
    else:
        blocked = [f'Solute files not prepared: {solute_root} is missing ' + ', '.join(missing)]
        if not polyply:
            blocked.append('Polyply is not available: declare the polyply executable in workspace/config/tools.json')
        prepared_model = {
            'kind': 'prepared', 'id': 'prepared', 'name': 'Prepared solute files',
            'label': 'Prepared solute files', 'solute_model_kind': 'prepared',
            'solute_root': str(solute_root), 'ready': False, 'state': 'blocked', 'blockers': blocked,
            'solute_files_present': len(present), 'solute_files_missing': missing,
        }
    models.append(prepared_model)

    raw_mappings = []
    for item in saved:
        if not item.get('parameterized'):
            raw_mappings.append({'file': item['file'], 'name': item['name'],
                                 'reason': item.get('reason') or 'no parameterization revision'})
            continue
        blocked = list(item.get('blockers') or [])
        if not polyply:
            blocked.append('Polyply is not available: declare the polyply executable in workspace/config/tools.json')
        ready = bool(item.get('ready')) and not blocked
        models.append({
            'kind': 'parameterized_mapping', 'id': 'mapping:' + item['file'], 'name': item['name'],
            'file': item['file'], 'label': item['label'], 'solute_model_kind': 'parameterized_mapping',
            'mapping_candidate': item['file'], 'revision': item.get('revision'),
            'address': item.get('address'), 'preprocess': item.get('preprocess'),
            'ready': ready, 'state': 'ready' if ready else ('refused' if item.get('blockers') else 'blocked'),
            'blockers': blocked,
        })

    for item in imported_models:
        models.append({
            'kind': 'imported', 'id': 'imported:' + item['id'], 'imported_id': item['id'],
            'name': item['name'], 'label': 'Imported — ' + item['name'],
            'solute_model_kind': 'imported', 'solute_root': item['solute_root'],
            'residue': item.get('residue'), 'beads': item.get('beads'), 'preprocess': item.get('preprocess'),
            'ready': item['ready'], 'state': item['state'], 'blockers': list(item.get('blockers') or []),
        })

    ready = any(item['ready'] for item in models)
    if ready:
        state = 'ready'
    elif any(item['state'] == 'blocked' for item in models):
        state = 'blocked'
    else:
        state = 'refused'
    blockers = []
    if not ready:
        blockers.extend(blocker for item in models for blocker in item.get('blockers') or [])
        if not folder_exists:
            blockers.append(f'No saved CG mapping: {molecule_id} has no folder under molecules/, so it has no '
                            'mapping candidate to build one from')
        elif raw_mappings and not any(item['kind'] == 'parameterized_mapping' for item in models):
            names = ', '.join(item['name'] for item in raw_mappings)
            blockers.append(f'No parameterized CG mapping: {names} records bead membership only, so it has no '
                            'bonded terms, virtual sites or starting coordinates to simulate')
        if provisional and saved:
            blockers.append(provisional[0].upper() + provisional[1:])
    mapping_ready = any(item['kind'] != 'imported' and item['ready'] for item in models)
    return {'molecule_id': molecule_id, 'label': molecule_id, 'molecule_folder': bool(folder_exists),
            'mappings': saved, 'mapping_ready': mapping_ready,
            'raw_mappings': raw_mappings,
            'solute_models': models,
            'prepared_model': prepared_model,
            'imported_models': imported_models,
            'solute_root': str(solute_root),
            'solute_files': list(osmotic.SOLUTE_FILES),
            'solute_files_present': len(present), 'solute_files_missing': missing,
            'ready': ready, 'state': state,
            'blockers': blockers,
            'provisional': bool(provisional)}


def _adapter_defaults(adapter):
    """The osmotic run type's own defaults."""
    return dict(adapter.stage_defaults('standard')['values'])


def static_setup():
    """The physical setup the pipeline reads, each value from the module that decides it, so nothing is restated."""
    found = devices.detect() if devices.present() else []
    return {'box_nm': list(osmotic_box.BOX_NM),
            'box_volume_nm3': osmotic_box.box_volume_nm3(),
            'dividing_area_nm2': osmotic_box.dividing_area_nm2(),
            'confinement_nm': osmotic_box.CONFINEMENT_NM,
            'confinement_kj_mol_nm2': osmotic_box.CONFINEMENT_KJ_MOL_NM2,
            'molality_range': list(osmotic_box.MOLALITY_RANGE),
            # PLUMED writes the wall as V = KAPPA*(x-AT)^2, so the constant it is given is half the paper's.
            'kappa': osmotic_mdp.DEFAULT_CONFINEMENT_KJ_MOL_NM2 / 2,
            'restraint_kj_mol_nm2': osmotic.REFERENCE_RESTRAINT,
            'salt': False,
            'seed': 20261006,
            'placement': 'polyply',
            'polyply': tools.tool_path('polyply'),
            'gpus': [{'index': device['index'], 'name': device.get('name')} for device in found],
            'default_gpus': [device['index'] for device in found],
            'mdrun_ntomp': osmotic.DEFAULTS['mdrun_ntomp'],
            'mdrun_ranks': osmotic.DEFAULTS['mdrun_ranks'],
            'mdrun_gpu': osmotic.DEFAULTS['mdrun_gpu'],
            'temperature_source': 'user-specified; the paper requires the experimental dataset\'s temperature'}


@blueprint.get('/api/osmotic/catalogue')
def catalogue_api():
    """The sugars this repository can build a series for, and what each one is missing.

    The list is the run type's own sugar gate: every registry name, plus every molecule folder whose structure
    the recogniser accounts for entirely by sugar rings (Lactose is one), ordered so the ones the repository
    carries a folder for come first -- which is the order that puts what can be built above what cannot. Nothing
    about readiness is decided in the browser: a name with no folder, no mapping or no solute file is returned
    with its blocker, so the panel can refuse with the reason rather than omitting the molecule.
    """
    c = coordinator()
    adapter = protocol.adapter_for('osmotic')
    folders = _molecule_folders(c.ROOT)
    names = osmotic.carbohydrate_names(c.ROOT)
    known = set(names)
    molecule_root = c.ROOT / 'molecules'
    sugar_folders = [name for name in folders
                     if name in known
                     or osmotic.refuse_non_sugar(name, molecule_root=molecule_root, root=c.ROOT) is None]
    # The folder order first -- `molecules/` is alphabetical, which puts what can be built above what cannot --
    # then the names the registry carries without a folder.
    ordered = sugar_folders + [name for name in names if name not in set(folders)]
    defaults = _adapter_defaults(adapter)
    return jsonify({
        'sugars': [_sugar_record(c, name, name in folders) for name in ordered],
        'solute_files': list(osmotic.SOLUTE_FILES),
        'molality_range': list(osmotic_box.MOLALITY_RANGE),
        'ns_per_day': 2400.0,
        'defaults': {'duration_ns': int(float(defaults.get('osmotic_production_ps',
                                                          osmotic_mdp.DEFAULT_PRODUCTION_PS)) / 1000),
                     'production_ps': float(defaults.get('osmotic_production_ps',
                                                        osmotic_mdp.DEFAULT_PRODUCTION_PS)),
                     'equilibration_ps': float(defaults.get('osmotic_equilibration_ps',
                                                            osmotic_mdp.DEFAULT_EQUILIBRATION_PS)),
                     'output_interval_ps': float(defaults.get('osmotic_output_interval_ps',
                                                              osmotic_mdp.DEFAULT_OUTPUT_INTERVAL_PS)),
                     'temperature_k': float(defaults.get('temperature_k', osmotic.DEFAULTS['temperature_k'])),
                     'mdrun_ntomp': int(defaults.get('mdrun_ntomp', osmotic.DEFAULTS['mdrun_ntomp'])),
                     'mdrun_ranks': int(defaults.get('mdrun_ranks', osmotic.DEFAULTS['mdrun_ranks'])),
                     'mdrun_cpt': int(defaults.get('mdrun_cpt', osmotic.DEFAULTS['mdrun_cpt'])),
                     'attempts_max': int(defaults.get('osmotic_attempts_max',
                                                       osmotic.DEFAULTS['osmotic_attempts_max']))},
        'setup': static_setup(),
        # The route's own answer, repeated where the panel can show it: a completed series is execution and
        # measurement, and agreement with the paper's points is evidence about the model and the mapping at once.
        'scientifically_validated': False,
    })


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
    png = osmotic_figures.render(rows, osmotic_validation.load_measured())
    return Response(png, mimetype='image/png', headers={'Cache-Control': 'no-store'})
