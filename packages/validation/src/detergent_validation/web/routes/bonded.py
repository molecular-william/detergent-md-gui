"""CG bonded endpoints: the parameterization a bead mapping carries.

One store answers here. `parameterization` is the revision store, whose revisions are what a run stages and
simulates from, and `fitting` is the job that produces one without simulating anything. The flat `bonded_states`
store and its seven routes went on 2026-10-21: a parameterization belongs to a mapping, and a hand-edited term set
that belonged to nothing was a second way to say the same thing with no run behind it.

The routes are the contract in `docs/design/2026-10-16-parameterization-and-new-run.md`: the panel sends the
payload keys it names, and each route is a thin shell over one model call.
"""

import re
from pathlib import Path

from dashboard import features, paths
from dashboard.models import mappings
from dashboard.models.bonded import fitting as bonded_fitting
from dashboard.models.bonded import parameterization
from dashboard.models.bonded import selection as bonded_selection
from dashboard.models.mappings import store as mapping_store
from dashboard.web.routes.common import _message, coordinator, json_object
from flask import Blueprint, abort, jsonify, request

blueprint = Blueprint('bonded', __name__)


def _parameterization_record(name=None, mapping_hash=None):
    """The stored record a name addresses, or a stored history that answers the candidate's provenance.

    `parameterization.one` answers an empty document for a well-formed address with no record, because "this
    model carries no parameterization" is a state a caller asks about and not a fault -- the panel renders it
    as the honest absence (D5). A `mapping_hash` is the *candidate* identity, which a rename changes, so it is
    answered by scanning the history through `parameterization.matches`, exactly as the store's own readers do.
    """
    record = parameterization.one(parameterization.address_from(name)) if name else None
    if record is None or not record.get('revisions'):
        for candidate in parameterization.records():
            if parameterization.matches(candidate, candidate_hash=mapping_hash):
                return candidate
    if record is not None:
        return record
    # No record, and no stored history answers the candidate hash: the empty document the store itself answers with,
    # so the panel renders "this model carries no parameterization" rather than an error it cannot act on.
    return {'mapping_hash': mapping_hash, 'mapping_content_hash': None,
            'revision': 0, 'current': None, 'revisions': [],
            'name': parameterization.address_from(name) if name else None}


def _parameterization_mapping(identifier):
    """The saved candidate whose revisions these are, so an earlier one can be made current again.

    `make_current(mapping, revision)` takes a mapping, and a `PATCH` names only the record's address: the mapping
    store is asked which of its candidates is stored under this name. The name rule is the store's own
    (`parameterization_name`), not a second one.
    """
    by_name = parameterization.address_from(identifier)
    for candidate in mappings.list_candidates(summary=True):
        if candidate.get('error'):
            continue
        if (candidate.get('parameterization_name') or '').casefold() == by_name.casefold():
            try:
                return mappings.get(candidate['file'])
            except (OSError, ValueError) as exc:
                abort(400, str(exc))
    abort(404, f'No saved mapping is stored under {identifier}')


def _purge_libraries(identifier):
    """Remove the feature libraries built from the saved mappings this record's name addresses."""
    purged = {}
    for digest in mapping_store.sha256_for_parameterization(identifier):
        for name, keys in features.forget_mapping(paths.current().workspace, digest).items():
            purged.setdefault(name, []).extend(keys)
    return purged


def _active_fit(identifier):
    """Whether a fit for this parameterization is queued or running, so deletion cannot race it."""
    return any(item.get('status') in ('queued', 'running')
               for item in bonded_fitting.jobs(name=parameterization.address_from(identifier)))


def _molecule_root(value=None):
    """The molecule sources a fit reads: this project's, unless the caller names a directory."""
    root = coordinator().ROOT
    if value is None:
        return root / 'molecules'
    if not isinstance(value, str) or not value.strip():
        abort(400, 'molecule_root must be a directory path')
    selected = Path(value).expanduser()
    return selected if selected.is_absolute() else root / selected


@blueprint.get('/api/bonded-parameterizations/engines')
def parameterization_engines():
    """The engines a fit may run, with the one fact the panel's reference picker needs.

    `needs_reference` is what makes the AA-reference select required: an engine that fits to an ensemble
    cannot run without one, and an engine that reads the mapping alone must not be asked for one.
    """
    return jsonify(engines=parameterization.published())


@blueprint.get('/api/bonded-parameterizations/jobs')
def parameterization_jobs():
    """The job box's list: newest first, optionally one mapping's, which it polls while a fit runs.

    Which jobs are this mapping's is `fitting.jobs`'s question; the name this request carries is handed to
    it, and an address no stored job carries answers the empty list, never every job.
    """
    name = request.args.get('name')
    return jsonify(jobs=bonded_fitting.jobs(
        job_id=request.args.get('job_id'),
        name=parameterization.address_from(name) if name else None))


@blueprint.post('/api/bonded-parameterizations/jobs/<job_id>/cancel')
def parameterization_job_cancel(job_id):
    """Ask a fit to stop. A job that already ended answers with its own record, unchanged."""
    try:
        return jsonify(bonded_fitting.cancel(job_id))
    except (KeyError, ValueError) as exc:
        abort(404, _message(exc))


@blueprint.get('/api/bonded-parameterizations')
def parameterization_list():
    """One record with its whole history, or every record when the caller names no mapping.

    Addressed by `name` (the record's address: the slug of the mapping's display name), or by
    `mapping_hash` (provenance: which saved candidate a revision was made for). `revisions` is the stored
    history itself and not a summary of it, because a revision's terms are what the panel's compare view reads and
    no other route carries them.
    """
    name = request.args.get('name')
    mapping_hash = request.args.get('mapping_hash')
    if not name and not mapping_hash:
        return jsonify(records=parameterization.records())
    record = _parameterization_record(name, mapping_hash)
    # The jobs are the model's this request named, not whatever the record happens to carry: the store's
    # empty document names no model when only a candidate hash was asked about, and an absent hash is no filter
    # at all. `fitting.jobs` owns the matching (name = the record, candidate = provenance) and applies its limit
    # after it.
    # Each revision carries the digest the panel must send back to save it: an in-place write keeps the revision
    # number, so the digest -- not the number -- is what detects a revision that changed since this read. It is
    # computed here and never stored, or it would include itself. The gate is read-time too: `edit_gate` answers
    # whether the table may edit this revision and whether Save in place may write it, so it never enters a digest.
    revisions = []
    for item in record.get('revisions') or []:
        if not isinstance(item, dict):
            continue
        gate = parameterization.edit_gate(item)
        revisions.append({**item, 'sha256': parameterization.revision_sha256(item),
                          'parameters_editable': gate['editable'],
                          'save_in_place': gate['save_in_place'],
                          'save_in_place_reason': gate['reason']})
    return jsonify(summary=parameterization.view(record),
                   revisions=revisions,
                   jobs=bonded_fitting.jobs(
                       name=parameterization.address_from(name) if name else None,
                       mapping_hash=mapping_hash or record.get('mapping_hash')))


@blueprint.post('/api/bonded-parameterizations')
def parameterization_start():
    """Queue a fit and answer `201` with the job record the panel polls.

    The AA reference comes in as the twelve-hex run id the panel's picker carries, and is resolved here through
    `fitting.resolve_reference` -- the same resolution every other consumer of an AA reference goes through
    (`analysis.runs.references.resolve`, which verifies the run, its hashes and its eligibility) -- so the job is
    handed the reference it must measure against rather than a name it would resolve four minutes later.
    """
    payload = json_object()
    mapping = payload.get('mapping')
    if not isinstance(mapping, dict):
        abort(400, 'A mapping snapshot is required')
    engine = payload.get('engine')
    if engine not in parameterization.ENGINES:
        abort(400, f'Unknown fitting engine: {engine!r}')
    options = payload.get('options')
    if options is not None and not isinstance(options, dict):
        abort(400, 'options must be an object')
    base_revision = payload.get('base_revision')
    selection = payload.get('selection')
    if (base_revision is None) != (selection is None):
        abort(400, 'base_revision and selection must be given together')
    fit_selection = None
    if base_revision is not None:
        if isinstance(base_revision, bool) or not isinstance(base_revision, int) or base_revision < 1:
            abort(400, 'base_revision must be a positive integer revision number')
        try:
            base_item = parameterization.get(mapping, base_revision)
        except (KeyError, ValueError) as exc:
            abort(400, f'Base revision {base_revision} is not available: {_message(exc)}')
        try:
            fit_selection = bonded_selection.normalise_selection(
                base_item.get('topology'), selection, allow_constraints=engine == 'fast-forward')
        except ValueError as exc:
            abort(400, _message(exc))
    timeout = payload.get('timeout')
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
        abort(400, 'timeout must be a positive number of seconds')
    needs_reference = next(item['needs_reference'] for item in parameterization.published()
                           if item['value'] == engine)
    aa_reference = payload.get('aa_reference')
    if needs_reference and not aa_reference:
        abort(400, 'This engine fits to an ensemble; link an AA reference or choose another engine')
    reference = None
    if aa_reference:
        try:
            reference = bonded_fitting.resolve_reference(aa_reference)
        except ValueError as exc:
            abort(400, str(exc))
        except FileNotFoundError:
            abort(404, f'No AA reference run {aa_reference} in this workspace')
    # `start` refuses an unknown option value or an unloadable mapping with a `ValueError`, which `app.py` already
    # answers as `400`: a second translation here would be a second place to keep the two agree. A name another
    # model's record already answers is the one refusal with a choice in it, so it answers 409 and names the record:
    # the caller renames the mapping, or asks again with `overwrite` to replace that record's revisions with this fit.
    fit_fields = ({'base_revision': base_revision, 'selection': fit_selection}
                  if base_revision is not None else {})
    try:
        job = bonded_fitting.start(mapping, engine=engine, reference=reference, options=options,
                                   molecule_root=_molecule_root(payload.get('molecule_root')), timeout=timeout,
                                   overwrite=payload.get('overwrite') is True, **fit_fields)
    except parameterization.NameConflict as exc:
        return jsonify(error=str(exc), existing=exc.existing), 409
    return jsonify(job), 201


@blueprint.post('/api/bonded-parameterizations/reference')
def parameterization_reference():
    """Measure one chosen AA reference against an unfitted revision's unchanged terms.

    The automatic builder records no AA reference, so a CG run of its terms cannot resolve the source its mapping
    and assessment stages read. This route queues the measurement only -- mapped frames and the AA reference's
    histograms are recorded beside a new revision whose topology is the base revision's, and no term is fitted.
    """
    payload = json_object()
    mapping = payload.get('mapping')
    if not isinstance(mapping, dict):
        abort(400, 'A mapping snapshot is required')
    base_revision = payload.get('base_revision')
    if isinstance(base_revision, bool) or not isinstance(base_revision, int) or base_revision < 1:
        abort(400, 'base_revision must be a positive integer revision number')
    timeout = payload.get('timeout')
    if timeout is not None and (isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or timeout <= 0):
        abort(400, 'timeout must be a positive number of seconds')
    aa_reference = payload.get('aa_reference')
    if not isinstance(aa_reference, str) or not aa_reference:
        abort(400, 'Choose an AA reference to measure')
    try:
        reference = bonded_fitting.resolve_reference(aa_reference)
    except ValueError as exc:
        abort(400, str(exc))
    except FileNotFoundError:
        abort(404, f'No AA reference run {aa_reference} in this workspace')
    try:
        job = bonded_fitting.start_reference(
            mapping, base_revision=base_revision, reference=reference,
            molecule_root=_molecule_root(payload.get('molecule_root')), timeout=timeout)
    except (KeyError, ValueError) as exc:
        abort(400, _message(exc))
    return jsonify(job), 201


@blueprint.delete('/api/bonded-parameterizations/<identifier>')
def parameterization_delete(identifier):
    """Remove a model's parameterization, and nothing else.

    The *mapping* is not this route's to remove: it is the user's model, the file a run is queued from, and this panel
    edits models rather than deleting them -- the editor's own Delete still does that, through
    `DELETE /api/mappings/drafts/<name>`. What goes here is what this panel is about: the revisions, the fit jobs that
    produced them, the frames and working directories those jobs built, and the reference histograms recorded with the
    revisions.

    `confirm: true` is required because revisions are history: the terms are recoverable only by fitting again. A
    caller that names `revision` says which one it believed was current, and a record that has moved on since answers
    409 rather than deleting a newer model's work -- the same optimistic check `save` keeps.

    The mapping itself stays, but the libraries a feature built from it are that mapping's artifacts: the digest of
    each saved mapping this record belongs to is read before the record goes, and the registry removes what was built
    from it. `conformations` is that report, empty when no saved mapping answers this record's name.
    """
    payload = json_object(optional=True)
    if payload.get('confirm') is not True:
        abort(400, 'Deleting a parameterization requires confirmation')
    try:
        record = parameterization.one(identifier)
    except ValueError as exc:
        abort(400, _message(exc))
    expected = payload.get('revision')
    if expected is not None:
        if isinstance(expected, bool) or not isinstance(expected, int):
            abort(400, 'A revision number is required when one is named')
        if (record.get('current') or {}).get('revision') != expected:
            abort(409, 'This parameterization changed; reload it before deleting')
    if _active_fit(identifier):
        abort(409, 'A fit of this parameterization is running: cancel it before deleting')
    purged = _purge_libraries(identifier) if parameterization.exists(identifier) else {}
    report = parameterization.delete(identifier)
    report['conformations'] = purged
    return jsonify(report)


@blueprint.delete('/api/bonded-parameterizations/<identifier>/revisions/<int:revision>')
def parameterization_revision_delete(identifier, revision):
    """Remove one revision; the last one removes the parameterization it belongs to.

    The target is named in the path, so the caller states exactly which history entry it means. The optional
    `expected_current` is the optimistic check: a record whose current revision moved since the list was read
    answers 409 rather than letting a stale page delete from a history it did not see. When the deleted revision
    is the last, `parameterization.delete` removes the record, all its fit jobs and work, and the route purges the
    saved mapping's libraries from the feature registry exactly as Delete parameterization does. The mapping is
    not this route's to remove.
    """
    payload = json_object(optional=True)
    if payload.get('confirm') is not True:
        abort(400, 'Deleting a revision requires confirmation')
    if revision < 1:
        abort(400, 'revision must be a positive integer revision number')
    expected = payload.get('expected_current')
    if expected is not None:
        if isinstance(expected, bool) or not isinstance(expected, int) or expected < 1:
            abort(400, 'expected_current must be a positive integer revision number')
    try:
        exists = parameterization.exists(identifier)
        record = parameterization.one(identifier)
    except ValueError as exc:
        abort(400, _message(exc))
    if not exists:
        abort(404, f'No parameterization is stored as {identifier}')
    if expected is not None and (record.get('current') or {}).get('revision') != expected:
        abort(409, 'This parameterization changed; reload it before deleting the revision')
    if _active_fit(identifier):
        abort(409, 'A fit of this parameterization is running: cancel it before deleting')
    try:
        report = parameterization.delete_revision(identifier, revision)
    except KeyError as exc:
        abort(404, _message(exc))
    except ValueError as exc:
        abort(400, _message(exc))
    purged = _purge_libraries(identifier) if report.get('parameterization_removed') else {}
    report['conformations'] = purged
    return jsonify(report)


@blueprint.patch('/api/bonded-parameterizations/<identifier>')
def parameterization_current(identifier):
    """Point a model at an earlier revision, without rewriting the history that came after it.

    `confirm: true` is required because the next run prepared from this model stages the revision this call
    chooses: it is a decision about what gets simulated, not a view preference.
    """
    payload = json_object()
    if payload.get('confirm') is not True:
        abort(400, 'Making a revision current requires confirmation')
    revision = payload.get('current')
    if isinstance(revision, bool) or not isinstance(revision, int):
        abort(400, 'A revision number is required')
    mapping = _parameterization_mapping(identifier)
    try:
        parameterization.make_current(mapping, revision)
    except (KeyError, ValueError) as exc:
        abort(404, _message(exc))
    return jsonify(parameterization.one(identifier))

@blueprint.post('/api/bonded-parameterizations/<identifier>/terms')
def parameterization_terms(identifier):
    """Edit a stored revision's bonded parameters.

    `mode='in_place'` rewrites the revision the panel shows and is accepted only while it is the record's current
    revision and `parameterization.edit_gate` allows saving it (a fresh fit's first edit is Save as new, and a
    transcription is read-only); `mode='new'` appends a clone of the shown revision and makes it current. The route is
    a thin shell over `parameterization.save_terms`: the checks that need the record are the model's, and the
    statuses here name them.
    """
    payload = json_object()
    # The published Martini 3 reference is display-only now: a CG run consumes it directly, so there is no revision
    # to seed and the seed's request is refused before any stored record is read.
    if payload.get('from_reference') is True:
        abort(400, 'The published Martini 3 reference is read-only; a CG run consumes it directly.')
    mode = payload.get('mode')
    if mode not in ('in_place', 'new'):
        abort(400, 'mode must be "in_place" or "new"')
    if mode == 'in_place' and payload.get('confirm') is not True:
        abort(400, 'Saving terms in place requires confirmation')
    revision = payload.get('revision')
    if isinstance(revision, bool) or not isinstance(revision, int):
        abort(400, 'A revision number is required')
    expected = payload.get('expected_revision')
    if isinstance(expected, bool) or not isinstance(expected, int) or expected < 0:
        abort(400, 'A revision number is required')
    terms = payload.get('terms')
    if not isinstance(terms, list) or len(terms) > 300:
        abort(400, 'terms must be a list of at most 300 edits')
    for name in ('conversions', 'pins', 'additions'):
        value = payload.get(name)
        if value is not None and (not isinstance(value, list) or len(value) > 300):
            abort(400, f'{name} must be a list of at most 300 changes')
    expected_sha256 = payload.get('expected_sha256')
    if expected_sha256 is None:
        abort(400, 'expected_sha256 is required to save a stored revision')
    if not isinstance(expected_sha256, str) or not re.fullmatch(r'[a-f0-9]{64}', expected_sha256):
        abort(400, 'expected_sha256 must be a revision digest')
    mapping = _parameterization_mapping(identifier)
    try:
        record = parameterization.save_terms(
            mapping, mode=mode, edits=terms, conversions=payload.get('conversions'),
            pins=payload.get('pins'), additions=payload.get('additions'),
            revision=revision, expected_revision=expected, expected_sha256=expected_sha256)
    except parameterization.StaleRevision as exc:
        abort(409, _message(exc))
    except parameterization.Refused as exc:
        abort(409, _message(exc))
    except KeyError as exc:
        abort(404, _message(exc))
    except ValueError as exc:
        abort(400, _message(exc))
    return jsonify(record)
