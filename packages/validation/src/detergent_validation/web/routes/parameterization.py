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
  GET  /api/parameterization/seed/<file>?source=mapping|initial
                                                   starting terms for Manual Param. (mapping seed or a stored
                                                   initial revision), rounded to the starting-value precision
  POST /api/parameterization/manual                body {mapping_file, source, revision?, edits}: validate,
                                                   round and append a manual revision (always a new revision)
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
    models = []
    for candidate in mappings.list_candidates(summary=True):
        if candidate.get('error'):
            continue
        if molecule_id and candidate.get('molecule_id') != molecule_id:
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
        key = item.get('id') or item.get('name') or ''
        groups[key] = {
            'molecule_id': key or None,
            'name': item.get('name') or key,
            'kind': item.get('kind'),
            'version': item.get('version'),
            'valid': bool(item.get('valid', False)),
            'missing': False,
            'mappings': [],
            'parameterizations': [],
            'cg_models': [],
        }

    def group_for(molecule_id):
        key = molecule_id or ''
        group = groups.get(key)
        if group is None:
            group = {
                'molecule_id': molecule_id or None,
                'name': molecule_id or 'Unspecified molecule',
                'kind': None,
                'version': None,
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
        group_for(record.get('molecule_id') or '')['cg_models'].append(row)

    records = {}
    for record in parameterization.records():
        name = record.get('name')
        if isinstance(name, str) and name:
            records[name] = record
    files_for_record = {}
    molecules_for_file = {}
    mapping_rows = []
    for candidate in mappings.list_candidates(summary=True):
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
        row = {
            'file': file,
            'name': name,
            'molecule_id': molecule_id or None,
            'parameterization_name': parameterization_name,
            'status': candidate.get('status'),
            'error': candidate.get('error'),
            'saved': (mappings.storage_root() / file).is_file(),
        }
        mapping_rows.append(row)
        group_for(molecule_id)['mappings'].append(row)
        if parameterization_name:
            files_for_record.setdefault(parameterization_name, []).append(file)
        molecules_for_file.setdefault(file, set()).add(molecule_id or '')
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
            context = mapping_context.build_context(root / 'molecules', molecule_id.strip())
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

def _seed_base(root, file, source, revision=None):
    """Resolve the server-side starting variant for a Manual Param. seed or save.

    `source='mapping'` derives the builder's initial payload without saving; `source='initial'` reads the latest
    automatic initial revision (or the named revision, which must itself be an initial revision). Returns the
    mapping, its context/structure, the record name, the base revision number (None for the mapping seed) and the
    base revision/payload dictionary.
    """
    if source not in ('mapping', 'initial'):
        raise ValueError("source must be 'mapping' or 'initial'")
    mapping, context = builder.load_saved_mapping(root, file)
    structure = mapping_context.as_structure(context)
    parameterization_name = _parameterization_name(mapping)
    if source == 'mapping':
        base = builder.initial_payload(mapping, root, context=context, structure=structure)
        return mapping, context, structure, parameterization_name, None, base
    record = _stored_record(parameterization_name)
    revisions = [item for item in record.get('revisions') or []
                 if isinstance(item, dict) and item.get('engine') == parameterization.INITIAL_SOURCE]
    if revision is not None:
        match = next((item for item in record.get('revisions') or []
                      if isinstance(item, dict) and item.get('revision') == revision), None)
        if match is None:
            raise ValueError(f'Unknown parameterization revision: {revision}')
        if match.get('engine') != parameterization.INITIAL_SOURCE:
            raise ValueError(f'Revision {revision} is not an automatic initial revision')
        chosen = match
    else:
        if not revisions:
            raise ValueError('This model has no automatic initial revision to copy; build the initial variant first')
        chosen = max(revisions, key=lambda item: item.get('revision') or 0)
    return mapping, context, structure, parameterization_name, chosen.get('revision'), chosen


def _rounded_seed_terms(base, mapping):
    rows = builder.term_rows(base, mapping)
    for row in rows:
        row['parameters'] = builder.round_seed_parameters(row['kind'], row['function'], row['parameters'])
    return rows


@blueprint.get('/api/parameterization/seed/<file>')
def parameterization_seed(file):
    """Manual Param.'s starting terms: the mapping seed or an automatic initial revision, rounded for editing."""
    source = request.args.get('source')
    if source not in ('mapping', 'initial'):
        abort(400, "source must be 'mapping' or 'initial'")
    revision = None
    raw_revision = request.args.get('revision')
    if raw_revision not in (None, ''):
        try:
            revision = int(raw_revision)
        except (TypeError, ValueError):
            abort(400, 'revision must be a positive integer revision number')
        if revision < 1:
            abort(400, 'revision must be a positive integer revision number')
    root = coordinator().ROOT
    try:
        mapping, _context, _structure, _name, base_revision, base = _seed_base(root, file, source, revision)
        terms = _rounded_seed_terms(base, mapping)
    except FileNotFoundError:
        abort(404, f'No saved mapping {file}')
    except (OSError, ValueError, KeyError) as exc:
        abort(400, _message(exc))
    return jsonify(file=file, source=source, revision=base_revision, terms=terms)


@blueprint.post('/api/parameterization/manual')
def parameterization_manual():
    """Validate, round and append a Manual Param. variant; a manual save is always a new revision."""
    body = json_object()
    root = coordinator().ROOT
    file = body.get('mapping_file')
    if not isinstance(file, str) or not file.strip():
        abort(400, 'mapping_file is required')
    source = body.get('source')
    if source not in ('mapping', 'initial'):
        abort(400, "source must be 'mapping' or 'initial'")
    revision = body.get('revision')
    if revision is not None and (isinstance(revision, bool) or not isinstance(revision, int) or revision < 1):
        abort(400, 'revision must be a positive integer revision number')
    edits = body.get('edits')
    if not isinstance(edits, list):
        abort(400, 'edits must be a list of {id, parameters} term edits')
    try:
        mapping, _context, structure, parameterization_name, base_revision, base = _seed_base(
            root, file, source, revision)
    except FileNotFoundError:
        abort(400, f'No saved mapping {file}')
    except (OSError, ValueError, KeyError) as exc:
        abort(400, _message(exc))
    base_topology = base.get('topology')
    if not isinstance(base_topology, str):
        abort(400, 'The starting variant carries no topology')
    try:
        rewritten, validated = parameterization.apply_term_edits(
            base_topology, edits, round_parameters=builder.round_edit_parameters)
        # The panel may send every row; a row whose rounded value equals its base value is not an edit, so it keeps
        # the base variant's provenance badge and the base topology's exact line.
        changed = {term_id: edit for term_id, edit in validated.items()
                   if list(edit['before']) != list(edit['parameters'])}
        if len(changed) != len(validated):
            rewritten, validated = parameterization.apply_term_edits(
                base_topology,
                [{'id': term_id, 'parameters': edit['parameters']} for term_id, edit in changed.items()],
                round_parameters=builder.round_edit_parameters)
    except (ValueError, KeyError) as exc:
        abort(400, _message(exc))
    origin = (f'initial revision {base_revision}' if base_revision is not None else 'the mapping seed')
    payload = {
        'engine': parameterization.MANUAL_SOURCE,
        'topology': rewritten,
        'terms': parameterization.term_counts({'topology': rewritten}),
        'engine_terms': base.get('engine_terms') or [],
        'engine_default_source': base.get('engine_default_source'),
        'ensemble': base.get('ensemble') or {'frames': None, 'source': [
            'the saved mapping and its molecule coordinates; no AA trajectory was read']},
        'aa_reference': base.get('aa_reference'),
        'options': base.get('options') or parameterization.normalise_options(mapping),
        'checks': {},
        'edited_terms': parameterization.merge_edited_terms(base.get('edited_terms'), validated),
        'notes': list(base.get('notes') or []) + [
            f'Manual parameterization saved as a new revision from {origin}; nothing was fitted.'],
    }
    if base.get('reference_measurement'):
        payload['reference_measurement'] = base['reference_measurement']
    if base_revision is not None:
        payload['base_revision'] = base_revision
    try:
        item = parameterization.save_manual(mapping, payload, source=base)
    except parameterization.NameConflict as exc:
        return jsonify(error=str(exc), existing=exc.existing), 409
    except ValueError as exc:
        abort(400, _message(exc))
    record = _stored_record(parameterization_name)
    return jsonify(file=file, revision=item.get('revision'),
                   model=_model_payload(file, mapping, record, structure)), 201
