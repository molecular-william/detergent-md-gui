"""Additive Parameterization panel API: one saved mapping and its stored revisions.

This route module is purely additive. It reads the existing mapping and parameterization stores and the
engine's generation module, and writes only through the stores' own doors: `mappings.save_draft` for the
v0.1 automatic mapping and `parameterization.save_initial` for its automatic initial revision. It never
fits a model, reads an AA trajectory, queues a simulation or changes the saved parameterization
interactions routes.

Contract:
  GET  /api/parameterization/models?molecule_id=   saved models with their current revision
  GET  /api/parameterization/model/<file>          one saved mapping, its record/terms and recipe
  POST /api/parameterization/initial               body {molecule_id, mapping_file?}: build (or reuse) the
                                                   v0.1 automatic mapping and/or save its initial revision
"""
from dashboard.models import cg_imports, mappings
from dashboard.models.bonded import fitting, parameterization
from dashboard.models.mappings import context as mapping_context
from dashboard.models.molecules import aa as aa_molecules
from dashboard.web.routes.common import _message, coordinator, json_object
from detergent_validation.models import parameterization_builder as builder
from flask import Blueprint, abort, jsonify, request

blueprint = Blueprint('parameterization', __name__)


def _parameterization_name(mapping):
    return mapping.get('parameterization_name') or parameterization.address(mapping)


def _saved_mapping(root, file, missing_status):
    try:
        return builder.load_saved_mapping(root, file)
    except FileNotFoundError:
        abort(missing_status, f'No saved mapping {file}')
    except ValueError as exc:
        abort(400, _message(exc))


def _stored_record(name):
    try:
        return parameterization.one(name)
    except ValueError as exc:
        abort(400, _message(exc))


def _engine_flags(engine):
    return {'is_initial': engine == parameterization.INITIAL_SOURCE,
            'is_fit': engine in parameterization.ENGINES,
            'is_manual': engine == parameterization.MANUAL_SOURCE}


def _current_summary(record):
    current = record.get('current') if isinstance(record, dict) else None
    if not isinstance(current, dict) or current.get('revision') is None:
        return None
    engine = current.get('engine')
    return {'revision': current.get('revision'), 'engine': engine,
            'engine_label': parameterization.ENGINE_LABELS.get(engine)}


def _revision_summary(revision, mapping):
    engine = revision.get('engine')
    gate = parameterization.edit_gate(revision)
    summary = {
        'revision': revision.get('revision'),
        'engine': engine,
        'engine_label': parameterization.ENGINE_LABELS.get(engine),
        'created_at': revision.get('created_at'),
        **_engine_flags(engine),
        'terms': builder.term_rows(revision, mapping),
        'aa_reference': revision.get('aa_reference'),
        'reference_measurement': revision.get('reference_measurement'),
        # The Optimisation panel starts its next fit with the tested revision's own fit options and
        # needs to know whether this revision can start a verification run without re-reading the store.
        'options': revision.get('options') or {},
        'has_coordinates': bool(revision.get('coordinates')),
        # The Optimisation panel saves hand edits through the same optimistic-save and edit-gate rules.
        'revision_sha256': parameterization.revision_sha256(revision),
        'parameters_editable': gate['editable'],
        'save_in_place': gate['save_in_place'],
        'save_in_place_reason': gate['reason'],
        # Pair-level choices the Optimisation panel reads back: the keep-form pins and the conversion history
        # (the latter is how a rigid pair can recall the K it had before it was made rigid).
        'form_pins': list(revision.get('form_pins') or []),
        'term_conversions': list(revision.get('term_conversions') or []),
    }
    for key in ('base_revision', 'selection'):
        if key in revision:
            summary[key] = revision[key]
    return summary


def _model_payload(file, mapping, record, structure=None):
    return {
        'file': file,
        'mapping': mapping,
        'record': {
            'name': record.get('name') or _parameterization_name(mapping),
            'current': _current_summary(record),
            'revisions': [_revision_summary(item, mapping)
                          for item in record.get('revisions') or [] if isinstance(item, dict)],
        },
        'recipe': builder.recipe_summary(mapping, structure),
        'builder_version': builder.BUILDER_VERSION,
    }


@blueprint.get('/api/parameterization/models')
def parameterization_models():
    """Saved mappings joined with their parameterization record, optionally for one molecule."""
    molecule_id = request.args.get('molecule_id')
    family = request.args.get('molecule_family') or None
    models = []
    for candidate in mappings.list_candidates(summary=True):
        if candidate.get('error'):
            continue
        if molecule_id and candidate.get('molecule_id') != molecule_id:
            continue
        if family and ((candidate.get('molecule_snapshot') or {}).get('family')) != family:
            continue
        name = candidate.get('name') or candidate.get('file')
        parameterization_name = candidate.get('parameterization_name') or parameterization.address_from(name)
        try:
            record = parameterization.one(parameterization_name)
        except ValueError:
            continue
        current = record.get('current')
        revisions = record.get('revisions') or []
        models.append({
            'file': candidate.get('file'),
            'name': name,
            'molecule_id': candidate.get('molecule_id'),
            'molecule_family': (candidate.get('molecule_snapshot') or {}).get('family'),
            'parameterization_name': parameterization_name,
            'current': _current_summary(record) if current else None,
            'revision_count': len(revisions),
        })
    return jsonify(models=models)


def _database_revision(revision, current):
    """A revision row for the Database: enough to name and delete it, never its whole topology."""
    engine = revision.get('engine')
    return {
        'revision': revision.get('revision'),
        'engine': engine,
        'engine_label': parameterization.ENGINE_LABELS.get(engine, engine or 'Unknown source'),
        'created_at': revision.get('created_at'),
        'current': revision.get('revision') == current,
        **_engine_flags(engine),
    }


def _database_parameterization(record, mapping_files, busy):
    """One parameterization record with revision rows and the mappings that address its name."""
    current = (record.get('current') or {}).get('revision')
    return {
        'name': record.get('name'),
        'current': current,
        'mapping_files': sorted(mapping_files),
        'busy': bool(busy),
        'revisions': [_database_revision(item, current)
                      for item in record.get('revisions') or [] if isinstance(item, dict)],
    }


def _database_cg_model(record):
    """One imported CG model row for the Database: identity, source, model summary and its preprocessing check."""
    checks = record.get('checks') if isinstance(record.get('checks'), dict) else {}
    preprocess = checks.get('preprocess') if isinstance(checks.get('preprocess'), dict) else {}
    return {
        'id': record.get('id'),
        'name': record.get('name'),
        'molecule_id': record.get('molecule_id') or None,
        'source': record.get('source') or '',
        'imported_at': record.get('imported_at'),
        'model': record.get('model') if isinstance(record.get('model'), dict) else {},
        'checks': {'preprocess': preprocess},
    }


@blueprint.get('/api/parameterization/database')
def parameterization_database():
    """Every molecule, saved mapping, parameterization, revision and imported CG model, grouped for the panel.

    Molecules come from the catalogue itself, so a molecule with no mappings is still shown. Mappings are the
    mapping store's own saved list (including an unreadable candidate, which is shown with its error so its file
    can still be deleted). Parameterizations are every stored record; a record whose name no mapping uses is
    returned under `unattached` rather than hidden. Imported CG models are attached to their molecule's group,
    with the same group appended under `missing` when their molecule is no longer in the catalogue, so none is
    hidden. `busy` is whether a fit for that record is queued or running, which is the page's guard for the mapping,
    parameterization and revision delete controls.
    """
    root = coordinator().ROOT
    groups = {}
    for item in aa_molecules.catalogue(root / 'molecules'):
        molecule_id = item.get('id') or item.get('name') or ''
        family = item.get('family')
        key = (family or '', molecule_id)
        groups[key] = {
            'molecule_id': molecule_id or None,
            'molecule_family': family,
            'name': item.get('name') or molecule_id,
            'kind': item.get('kind'),
            'valid': bool(item.get('valid', False)),
            'missing': False,
            'mappings': [],
            'parameterizations': [],
            'cg_models': [],
        }

    def group_for(molecule_id, family=None):
        key = (family or '', molecule_id or '')
        group = groups.get(key)
        if group is None:
            group = {
                'molecule_id': molecule_id or None,
                'molecule_family': family or None,
                'name': molecule_id or 'Unspecified molecule',
                'kind': None,
                'valid': False,
                'missing': bool(molecule_id),
                'mappings': [],
                'parameterizations': [],
                'cg_models': [],
            }
            groups[key] = group
        return group

    cg_model_rows = []
    for record in cg_imports.records():
        row = _database_cg_model(record)
        cg_model_rows.append(row)
        group_for(record.get('molecule_id') or '', record.get('family'))['cg_models'].append(row)

    records = {}
    for record in parameterization.records():
        name = record.get('name')
        if isinstance(name, str) and name:
            records[name] = record
    files_for_record = {}
    molecules_for_file = {}
    mapping_rows = []
    for candidate in mappings.list_candidates():
        file = candidate.get('file')
        if not isinstance(file, str) or not file:
            continue
        name = candidate.get('name') or file
        parameterization_name = candidate.get('parameterization_name')
        if not parameterization_name:
            try:
                parameterization_name = parameterization.address_from(name)
            except ValueError:
                parameterization_name = None
        molecule_id = candidate.get('molecule_id') or ''
        family = (candidate.get('molecule_snapshot') or {}).get('family')
        row = {
            'file': file,
            'name': name,
            'molecule_id': molecule_id or None,
            'molecule_family': family,
            'parameterization_name': parameterization_name,
            'status': candidate.get('status'),
            'error': candidate.get('error'),
            'saved': (mappings.storage_root() / file).is_file(),
        }
        mapping_rows.append(row)
        group_for(molecule_id, family)['mappings'].append(row)
        if parameterization_name:
            files_for_record.setdefault(parameterization_name, []).append(file)
        molecules_for_file.setdefault(file, set()).add((family or '', molecule_id or ''))
    busy_names = {job['parameterization_name'].casefold() for job in fitting.jobs()
                  if job.get('status') in ('queued', 'running')
                  and isinstance(job.get('parameterization_name'), str)}
    entries = {}
    attached = set()
    for name, record in records.items():
        files = files_for_record.get(name, [])
        busy = name.casefold() in busy_names
        entry = _database_parameterization(record, files, busy)
        entries[name] = entry
        if not files:
            continue
        attached.add(name)
        molecule_keys = {key for file in files for key in molecules_for_file.get(file, ())}
        for key in molecule_keys:
            group = groups.get(key)
            if group is not None:
                group['parameterizations'].append(entry)
    ordered = []
    for group in groups.values():
        group['mappings'].sort(key=lambda row: ((row.get('name') or '').casefold(), row.get('file') or ''))
        group['parameterizations'].sort(key=lambda item: (item.get('name') or '').casefold())
        group['cg_models'].sort(key=lambda row: ((row.get('name') or '').casefold(), row.get('id') or ''))
        ordered.append(group)
    unattached = sorted((entry for name, entry in entries.items() if name not in attached),
                        key=lambda item: (item.get('name') or '').casefold())
    totals = {
        'molecules': len(groups),
        'mappings': len(mapping_rows),
        'parameterizations': len(entries),
        'revisions': sum(len(entry['revisions']) for entry in entries.values()),
        'imported': len(cg_model_rows),
    }
    return jsonify(molecules=ordered, unattached=unattached, totals=totals)


@blueprint.get('/api/parameterization/model/<file>')
def parameterization_model(file):
    """One saved mapping with its record's revisions (terms and sources) and its recipe."""
    root = coordinator().ROOT
    mapping, context = _saved_mapping(root, file, 404)
    parameterization_name = _parameterization_name(mapping)
    record = _stored_record(parameterization_name)
    structure = mapping_context.as_structure(context)
    return jsonify(_model_payload(file, mapping, record, structure))


@blueprint.post('/api/parameterization/initial')
def parameterization_initial():
    """Save the v0.1 automatic mapping (or reuse an identical one) and its initial revision."""
    body = json_object()
    root = coordinator().ROOT
    mapping_file = body.get('mapping_file')
    if mapping_file is not None:
        if not isinstance(mapping_file, str) or not mapping_file.strip():
            abort(400, 'mapping_file must be the name of a saved mapping')
        file = mapping_file
    else:
        molecule_id = body.get('molecule_id')
        if not isinstance(molecule_id, str) or not molecule_id.strip():
            abort(400, 'molecule_id is required when mapping_file is not given')
        try:
            context = mapping_context.build_context(root / 'molecules', molecule_id.strip(),
                                                    body.get('molecule_family'))
            mapping = builder.save_automatic_mapping(context, root=root)
        except (OSError, ValueError) as exc:
            abort(400, _message(exc))
        file = mapping.get('file')
        if not file:
            abort(400, 'The automatic mapping store returned no file')
    mapping, context = _saved_mapping(root, file, 400)
    try:
        payload, coordinates = builder.initial_revision(mapping, root, context=context,
                                                        structure=mapping_context.as_structure(context))
    except (OSError, ValueError, KeyError) as exc:
        abort(400, _message(exc))
    try:
        parameterization.save_initial(mapping, payload, coordinates=coordinates)
    except parameterization.NameConflict as exc:
        return jsonify(error=str(exc), existing=exc.existing), 409
    except ValueError as exc:
        abort(400, _message(exc))
    parameterization_name = _parameterization_name(mapping)
    record = _stored_record(parameterization_name)
    structure = mapping_context.as_structure(context)
    return jsonify(file=file, model=_model_payload(file, mapping, record, structure)), 201
