"""Runs HTTP endpoints."""
import codecs
import hashlib
import json
import os
import tempfile
import zipfile

from dashboard import files
from flask import Blueprint, Response, abort, current_app, jsonify, redirect, render_template, request, send_file, url_for

from ... import features
from ...execution import adoption, devices, protocol
from ...execution import rename as run_rename
from ...execution.coordination import admission
from ...models.molecules import aa as aa_molecules
from .. import views
from ..sections import PANELS, TAB_IDS, enabled, home, legacy_tab_targets, run_types_for, section_by_slug, shown, visible
from .common import coordinator, json_object, pagination
from .runs_viewer import (  # noqa: F401  (re-exported: existing callers import them from runs)
    _LINCS_CACHE_MAX,
    _LINCS_FRAME_CACHE,
    _LINCS_LOG_CACHE,
    _lincs_cached,
    _lincs_frame,
    _lincs_log,
    _relative_inside,
    artifact_file,
    artifacts_api,
    figures_api,
    lincs_warnings_api,
    run_structure_api,
    run_trajectory_api,
    structure_target,
)

blueprint = Blueprint('runs', __name__)


def view_of(c, job, summary=False):
    """The browser's view of one run: the view module decides, the coordinator supplies.

    Two of its inputs are the coordinator's to know -- which of its workers holds the
    run, and where the console log is (outside the run directory in the pre-2.0 layout).
    """
    run_dir = c.run_path(job) if views.usable_run_id(job) else None
    if run_dir is None:
        return views.run_view(job, summary=summary)
    return views.run_view(job, run_dir=run_dir, manifest=c.manifest_data(job),
                          ownership=c.ownership(job), busy=c.externally_busy(job),
                          console_log=c.log_path(job), summary=summary)


def workspace_context(section, panel):
    """What the shell needs to render a workspace: the active workspace, its panel, and the registries.

    One place rather than three, because the three routes that render it must not be able to disagree about what the
    template is handed -- and `legacy_tabs` is what answers the old `/#tab` bookmarks the previous navigation wrote.

    `section` arrives as a URL **slug** and `workspace` is that slug's record. An unknown slug raises rather than
    resolving to `None`, and that guard is the fix for a real failure: the front door passed the registry's *key*
    where a slug was expected, `section_by_slug` returned `None`, and the template's `{% for slug in workspace.tabs %}`
    iterated an undefined value -- which Jinja does silently. The page rendered its two workspace tabs and an empty
    row beneath them, with no error in the console and no test noticing. A `TypeError` here is a far better outcome
    than a page that is quietly missing a third of itself.
    """
    chosen = enabled(current_app.config['PATHS'])
    found = section_by_slug(section, chosen)
    if found is None:
        raise ValueError(f'no workspace has the slug {section!r}')
    found = visible(found)
    workspaces = shown(chosen)
    return dict(section=section, panel=panel, workspace=found, workspaces=workspaces,
                panel_info=PANELS, tab_ids=TAB_IDS, legacy_tabs=legacy_tab_targets(workspaces),
                # The Run view panel's scope, from the registry's own per-workspace `run_types`: the panel asks
                # `/api/jobs` for these by name, so what it can reach is the registry's answer and not a list the
                # JavaScript keeps for itself. Handed to the template rather than to the module, because the
                # module must not have to know which workspace rendered the page.
                run_view_scope={'slug': found['slug'], 'types': list(run_types_for(found))})


@blueprint.get('/')
def index():
    """The front door, and the only page whose workspace is not in its URL.

    It renders validation -- a browser with no memory of another workspace lands there -- and the shell replaces the
    URL with the remembered one if there is one. Rendering rather than redirecting is deliberate: a redirect would
    put a chosen-looking URL in the history when the root is not somewhere anyone chose to be, and it would give
    validation two canonical paths instead of one.
    """
    first = visible(home(enabled(current_app.config['PATHS'])))
    return render_template('dashboard.html', **workspace_context(first['slug'], first['tabs'][0]))


@blueprint.get('/<section>')
def section_view(section):
    """A workspace, opened on its first panel; one whose module is hidden lands on the Runs front door.

    The distinction is between a workspace this dashboard **does not have** (a typo or a retired slug: 404) and one
    it has but is not showing because its module is switched off. The second is a link that was valid a moment ago,
    so it redirects rather than dead-ending -- the front door renders the Runs panel of the first shown workspace.
    """
    if section_by_slug(section) is None:
        abort(404)
    found = section_by_slug(section, enabled(current_app.config['PATHS']))
    if found is None:
        return redirect(url_for('runs.index'))
    return render_template('dashboard.html', **workspace_context(section, found['tabs'][0]))


@blueprint.get('/<section>/<panel>')
def panel_view(section, panel):
    """One panel of one workspace.

    A panel this workspace does not have is a **404**, not a substituted tab. The old page answered a tab name it did
    not recognise with the first tab it had, which is how a wrong link became a wrong page with no report; a URL that
    names a panel is checkable, so it is checked.
    """
    if section_by_slug(section) is None:
        abort(404)
    found = section_by_slug(section, enabled(current_app.config['PATHS']))
    if found is None:
        return redirect(url_for('runs.index'))
    if panel not in visible(found)['tabs']:
        abort(404)
    return render_template('dashboard.html', **workspace_context(section, panel))


#: What a run's recorded `method` is called where a person reads it. The run cards and the filter box share this one
#: map, so a card and the box that narrows to it cannot disagree. A method with no entry reads as its stored spelling.
METHOD_LABELS = {'fast_forward': 'Fast_Forward', 'bartender': 'Bartender', 'gromacs': 'GROMACS'}

#: The seeded-replica protocol a run can play: a single run, a seed checkpoint, or one replica of a seed. Closed, so
#: the Runs panel's boxes and the route agree on the whole vocabulary.
RUN_ROLES = ('single', 'seed', 'replica')


def _requested(name):
    """The repeated values of one query parameter, blanks dropped and repeats collapsed, in the caller's order."""
    values = [value.strip() for value in request.args.getlist(name)]
    return list(dict.fromkeys(value for value in values if value))


@blueprint.get('/api/run-filters')
def run_filters_api():
    """The vocabulary the Runs panel's filter boxes offer: run types with their labels, and the methods on disk.

    Run types are `protocol.RUN_TYPES` -- the registry a feature adds to when it registers -- so a type whose runs
    exist only in a feature appears in the boxes without an engine edit. The labels are the engine's own
    (`protocol.RUN_TYPE_LABELS`) overlaid by each feature's (`Feature.run_type_labels`); an unlabelled type reads as
    its slug rather than being dropped, because a filter a reader cannot name is worse than a slug.

    Methods are the distinct values actually recorded, not a fixed list: this repository's runs carry `fast_forward`,
    `bartender` and `gromacs`, and a method nobody has run would be a checkbox that can only ever empty the table.
    The one exception is the order -- the three known methods keep their declared order, and anything else follows
    alphabetically.

    No page and no narrowing: it is one session-long read of the vocabulary, which is why the panel caches it.
    """
    labels = dict(protocol.RUN_TYPE_LABELS)
    for feature in features.ensure():
        labels.update(feature.run_type_labels)
    with coordinator().database().connection() as db:
        recorded = {row[0] for row in db.execute("SELECT DISTINCT json_extract(data,'$.method') FROM jobs")
                    if row[0]}
    ordered = [name for name in METHOD_LABELS if name in recorded] + sorted(recorded - set(METHOD_LABELS))
    return jsonify({'types': [{'name': name, 'label': labels.get(name, name)} for name in protocol.RUN_TYPES],
                    'methods': [{'name': name, 'label': METHOD_LABELS.get(name, name)} for name in ordered]})


@blueprint.get('/api/runs/unregistered')
def unregistered_runs_api():
    """Run directories this workspace holds that no job row lists.

    The Runs list pages the store, so a directory copied in by hand (`cp -r runs/<id> ...`) is invisible until a
    row is registered for it. This is what lets a reader see such a directory before adopting it; a directory whose
    manifest is unreadable or still names a running run is not listed.
    """
    return jsonify(runs=adoption.unregistered(current_app.config['PATHS']))


@blueprint.post('/api/runs/adopt')
def adopt_run_api():
    """Register one directory already under `runs/`, building its job row from the manifest it carries.

    The dry-run report `execution.adoption` produces is what a caller sees without `apply`; this route always
    applies, because a POST that only planned would be a second, hidden way to ask the read-only question. The
    copy is verified against this checkout before the row is inserted -- a run whose recorded inputs are not here
    is refused by name, and a `cg` run whose AA source row is missing says so rather than half-registering.
    """
    data = json_object()
    run_id = data.get('run')
    if not run_id:
        abort(400, 'run is required: the name of a directory under runs/')
    report = adoption.adopt(current_app.config['PATHS'], run_id, apply=True)
    return jsonify(report), 201


@blueprint.get('/api/run/devices')
def run_devices_api():
    """The GPUs this host offers mdrun, and what is already running on each.

    The panel's one source for the device select: it offers what exists, and `in_use` is `{index: process
    count}` for the devices that have a compute process *now*. Both are readiness facts and neither is a
    gate -- an empty `devices` means this host reports none, and an index that is not there is refused at
    prepare, where the run is built, rather than here. `in_use` empty means "nothing reported", not "idle": a
    device with no processes at this instant is not a device that will be free when mdrun starts.

    `active` is the dashboard's own view of which device each run holds (`{index: [run ids]}`), which is
    what the New run form asks before offering to share a device: NVML's `in_use` is empty between create
    and mdrun, so it cannot answer that question.
    """
    c = coordinator()
    return jsonify({'devices': devices.detect(), 'in_use': devices.in_use(),
                    'active': {str(index): run_ids for index, run_ids in c.busy_devices().items()}})


@blueprint.get('/api/resources')
def resources_api():
    """The header meter's live answer: GPUs in use and CPU cores reserved for active runs.

    Display values, not an OS load probe: the GPU count is devices with at least one active run, and the CPU count
    is the physical cores the coordinator's active allocations reserve. Polling it every ten seconds is cheap;
    `devices.detect()` is cached for 30 seconds.
    """
    return jsonify(coordinator().resource_usage())


@blueprint.get('/api/jobs')
def jobs_api():
    """One shape for every request form: an object that names the page it answered.

    The bare array this used to return when `page` was absent gave one endpoint two
    response shapes, and every client had to defend against both.

    **`run_type` narrows the list, and its absence changes nothing.** Every existing caller -- the run table's own
    refresh, the mapping-validation workspace, the pdc workspace, all three at `?limit=100` -- sends no
    `run_type` and gets exactly what it got before. A caller that names one gets only that run type, with `total`,
    `page` and `limit` describing the narrowed list rather than a hidden superset: a panel that filters after
    paging would show twenty rows and claim there were more of another kind. The value is checked against the
    registry of run types rather than accepted as free text, so a typo is a 400 that names the vocabulary instead
    of an empty page that reads as "none of those exist".

    **A type, a status, a method and a role may each be named more than once** (`?run_type=aa_cg&run_type=pdc`).
    Values within one name are an *or*, and the names are an *and* -- the Runs panel's checkbox groups. The single
    value form is what the other panels send, and it answers as it always did. `method` is the run's recorded
    fitting method, not validated against a list because it is not a closed vocabulary: a method no run records
    simply matches nothing. `role` is the seeded-replica protocol -- `single`, `seed` or `replica` -- and is a closed
    vocabulary, so a typo is a 400 naming it rather than an empty page.
    """
    c = coordinator()
    # The list answers with the summary unless a caller asks for the whole record. Measured before this: 100 runs were
    # 434 kB, of which the panels that read the list used `id`, `status`, `run_type`, `molecule_id` and the stage names --
    # 24 kB. A caller that needs `settings`, outputs or a stage's detail says `view=full` and pays for it.
    summary = request.args.get('view') != 'full'
    page, limit = pagination()
    run_types = _requested('run_type')
    for name in run_types:
        if name not in protocol.RUN_TYPES:
            abort(400, 'Unknown run type; one of: ' + ', '.join(protocol.RUN_TYPES))
    roles = _requested('role')
    for name in roles:
        if name not in RUN_ROLES:
            abort(400, 'Unknown run role; one of: ' + ', '.join(RUN_ROLES))
    # The narrowing clauses live in `Store.page`: the caller's groups pass through unchanged, so the filtered answer is
    # the unfiltered one narrowed. Each parameter is a sequence -- several values in one group are an *or* and the groups
    # are an *and*, one placeholder per value -- and a group with no values contributes no clause. The route is what
    # checks a run type against the registry.
    rows, total = c.database().page(page, limit, _requested('status'), request.args.get('search', '')[:160],
                                    run_types, _requested('method'), roles)
    payload = {'jobs': [view_of(c, j, summary=summary) | {'revision': revision} for j, revision in rows],
               'total': total, 'page': page, 'limit': limit}
    etag = hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()
    if request.if_none_match.contains(etag): return Response(status=304, headers={'ETag': etag})
    response = jsonify(payload); response.set_etag(etag); return response


@blueprint.post('/')
def queue():
    c = coordinator()
    data = json_object(optional=True) or request.form
    admission.validate_run_type(data)
    if 'molecule_id' in data:
        try: aa_molecules.validate_id(data['molecule_id'])
        except ValueError as exc: abort(400, str(exc))
    if data.get('molecule_family'):
        try: aa_molecules.validate_family(data['molecule_family'])
        except ValueError as exc: abort(400, str(exc))
    # There is no per-run bonded intent or bonded-state selection to read any more (D1): `aa_cg` always fits its own
    # bonded parameters from the AA reference. The run contract lost both fields, so the route neither validates an
    # intent nor passes either key to `create_job` -- `admission.validate_run_type` is what still refuses a payload
    # that names a field its run type does not own (`AA_ONLY_FORBIDDEN`).
    # One question to the run type: which settings does it accept? The route used to answer this by unioning the AA
    # and CG dialect tables itself -- `cg.SETTING_SPECS | aa.SETTING_SPECS | aa.CHOICE_SPECS` for everything that was
    # not `aa_only` or `pdc`. That is the right answer for the run types composing those two halves and the wrong one
    # for `osmotic`, whose own settings (the molality above all) are in neither.
    run_type = protocol.run_type_of(data)
    adapter = protocol.adapter_for(run_type)
    specs = set(adapter.settings_specs()) | set(adapter.choice_specs())
    # The AA-CG run type's profile is the run type's own, not a panel choice (D2): the New run panel no longer offers
    # it, so a request that names none is stamped with the shape recorded by every AA-CG run, and the manifest keeps
    # saying which shape ran. A caller that names one explicitly still gets what it asked for -- an AA-CG run attaching
    # a short AA reference is a case the reference-compatibility check below has to be able to see and refuse.
    profile = data.get('profile') or protocol.profile_for_run_type(run_type)
    job = c.create_job(data.get('detergent') or data.get('molecule_id') or data.get('composition_id'), data.get('method'), data.get('label', ''), profile=profile, settings={k: data.get(k) for k in specs if data.get(k) not in (None, '')}, reference_run_id=data.get('reference_run_id') or None, mapping_candidate=data.get('mapping_candidate'), temporary_validation=str(data.get('temporary_validation','')).lower() in ('1','true','yes'), molecule_id=data.get('molecule_id'),molecule_family=data.get('molecule_family'),run_type=data.get('run_type'), composition_id=data.get('composition_id'), protein=data.get('protein') or None, template=data.get('template') or None, settings_preset=data.get('settings_preset'), parameterization=data.get('parameterization'))
    return jsonify(view_of(c, job)), 201


@blueprint.post('/control/<jid>/<action>')
def control(jid, action):
    c = coordinator()
    if action != 'cancel': abort(400, 'Only cancellation is supported')
    job, status = c.cancel_job(jid)
    return jsonify(view_of(c, job)), status


def _parameterization_of(job):
    """The model a run consumed, for a retry or a clone; a migrated record states its kind in `cg_model_kind`.

    A retry rebuilds the same run, so it must carry the same model. A record written after the migration has the
    payload; one the migration rewrote keeps the old fields, and its kind plus the mapping it was built from is
    enough to reconstruct the choice.
    """
    if isinstance(job.get('parameterization'), dict):
        return job['parameterization']
    kind = job.get('cg_model_kind') or job.get('run_type')
    if kind == 'revision' or job.get('mapping_candidate'):
        return {'kind': 'revision', 'mapping_candidate': job.get('mapping_candidate'),
                'starting_coordinates': job.get('starting_coordinates') or 'remap'}
    if kind == 'reference':
        return {'kind': 'reference', 'sugar_entry': (job.get('sugar') or {}).get('entry')}
    if kind == 'composition':
        return {'kind': 'composition', 'composition_id': job.get('composition_id')}
    if kind == 'imported':
        return {'kind': 'imported', 'imported_id': job.get('imported_id')}
    return None


def _carried_job_kwargs(source, data=None):
    """The `create_job` arguments a retry or clone carries from the record it rebuilds.

    A retry carries the record's own fields; a clone starts from the same fields and lets the payload override them.
    One list stops a field from being carried by one rebuild and forgotten by the other -- a composition clone
    without its composition, or a complex retry without its protein/template, is a different system that happens to
    share a run type.
    """
    overrides = data or {}
    return {
        'profile': overrides.get('profile', source.get('profile', 'standard')),
        'settings': overrides.get('settings', source.get('settings')),
        'reference_run_id': overrides.get('reference_run_id', source.get('reference_run_id')),
        'mapping_candidate': overrides.get('mapping_candidate'),
        'molecule_id': overrides.get('molecule_id', source.get('molecule_id')),
        'molecule_family': overrides.get('molecule_family', source.get('molecule_family')),
        'run_type': overrides.get('run_type', source.get('run_type')),
        'composition_id': overrides.get('composition_id', source.get('composition_id')),
        'protein': (overrides.get('protein', source.get('protein')) or None),
        'template': (overrides.get('template', source.get('template')) or None),
        'settings_preset': overrides.get('settings_preset', source.get('settings_preset')),
        'parameterization': overrides.get('parameterization', _parameterization_of(source)),
    }


def _carried_payload(job):
    """The payload a retry re-queues: the job's own settings and inputs, in admission's spelling.

    A retry is a queue, so it passes the same admission a new run does -- a pdc run whose stated box cannot hold its
    system must not be re-queued any more than it can be queued.
    """
    return {**(job.get('settings') or {}), 'run_type': job.get('run_type'), 'method': job.get('method'),
            'molecule_id': job.get('molecule_id'), 'molecule_family': job.get('molecule_family'),
            'protein': job.get('protein') or None,
            'template': job.get('template') or None,
            'mapping_candidate': job.get('mapping_candidate') or job.get('mapping_snapshot'),
            'reference_run_id': job.get('reference_run_id'),
            'parameterization': _parameterization_of(job)}


@blueprint.post('/retry/<jid>')
def retry(jid):
    c = coordinator()
    job = c.lookup(jid)
    if job['status'] != 'failed':
        abort(409, 'Only failed runs can be retried')
    admission.validate_run_type(_carried_payload(job))
    # A retry rebuilds the same run, so it carries the fields that run was built from: a composition run without its
    # `composition_id` is refused by admission, and a complex run without `protein`/`template` is built from whatever
    # the defaults name -- a different system that happens to share a run type.
    kwargs = _carried_job_kwargs(job)
    kwargs['mapping_snapshot'] = job.get('mapping_snapshot')
    kwargs['molecule_snapshot'] = job.get('molecule_snapshot')
    new = c.create_job(job['detergent'], job['method'], job.get('label', ''), retry_of=jid, **kwargs)
    return jsonify(view_of(c, new)), 201


@blueprint.get('/api/jobs/<jid>/log')
def console_api(jid):
    c = coordinator()
    job = c.lookup(jid)
    path = c.log_path(job)
    if job.get('layout_version') == 2 and request.args.get('download') != '1':
        stage = next((s for s in reversed(c.manifest_data(job).get('stages', [])) if s.get('log')), None)
        if stage:
            candidate = c.stage_log_path(job, stage['log'])
            if candidate: path = candidate
    source_key = str(path.relative_to(c.run_path(job))) if path.is_relative_to(c.run_path(job)) else path.name
    if request.args.get('download') == '1':
        if job.get('layout_version') == 2:
            buffer = tempfile.SpooledTemporaryFile(max_size=8*1024*1024)
            with zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
                for item in files.safe_files(c.run_path(job)/'logs'): archive.write(item, item.name)
            buffer.seek(0)
            response = send_file(buffer, as_attachment=True, download_name=f'{jid}-logs.zip', mimetype='application/zip')
            response.call_on_close(buffer.close)
            return response
        if not path.is_file():
            abort(404, 'No console output yet')
        return send_file(path, as_attachment=True, download_name=f'{jid}.log', mimetype='text/plain')
    try:
        offset = int(request.args.get('offset', '0'))
        if offset < 0:
            raise ValueError
    except ValueError:
        abort(400, 'Invalid log offset')
    if not path.is_file():
        return jsonify(text='', offset=0, reset=offset != 0)
    with path.open('rb') as fp:
        size = os.fstat(fp.fileno()).st_size
        reset = offset > size or request.args.get('source', source_key) != source_key
        if reset: offset = 0
        # First open shows the tail. Subsequent reads append bounded chunks.
        if offset == 0: offset = max(0, size - 65536)
        fp.seek(offset)
        data = fp.read(65536)
        decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        text = decoder.decode(data, final=fp.tell() >= size)
        unread = len(decoder.getstate()[0])
        return jsonify(text=text, offset=fp.tell() - unread, reset=reset, source=source_key)


@blueprint.delete('/api/jobs/<jid>')
def delete_job(jid):
    """Delete a terminal run; one still held by a detached worker is queued on its row (202)."""
    answer = coordinator().delete_job(jid)
    return jsonify(answer), 202 if answer.get('queued') else 200


@blueprint.post('/api/jobs/<jid>/rename')
def rename_job(jid):
    """Rename one run's identity: its directory, row, URL segment and every record that names it.

    The old name is retired, so a link to it stops resolving; aliases and redirects are deliberately absent. The name
    is the server's rule (`execution.rename.precheck`), so an invalid or unchanged name is a 400 and a taken, retired
    or occupied one is a 409, before anything is written. A busy workspace is not a refusal: the rename is queued on
    the row (`pending_rename`) and answers **202**; the coordinator applies it when no run or analysis is working.
    A non-empty `verification` is a **warning**, not a failed request: the rename happened, and the list is what the
    reader should look at.
    """
    c = coordinator()
    data = json_object(optional=True)
    try:
        outcome = c.rename_job(jid, data.get('name'))
    except run_rename.RenameRefused as exc:
        abort(400, str(exc))
    except run_rename.RenameBlocked as exc:
        abort(409, str(exc))
    body = view_of(c, outcome['job'])
    if outcome.get('queued'):
        return jsonify(body | {'queued': True}), 202
    return jsonify(body | {'verification': outcome['verification']})


@blueprint.delete('/api/jobs/<jid>/rename')
def cancel_pending_rename(jid):
    """Cancel a queued rename. A run with none answers `cancelled: false`; the row is the authority."""
    c = coordinator()
    cancelled = c.cancel_pending_rename(jid)
    return jsonify(cancelled=cancelled, job=view_of(c, c.lookup(jid)))


@blueprint.get('/api/jobs/<jid>')
def job_detail(jid):
    c = coordinator()
    job = c.lookup(jid)
    return jsonify(view_of(c, job) | {'tools': c.manifest_data(job).get('tools', {})})


@blueprint.post('/api/jobs/<jid>/clone')
def clone_job(jid):
    c = coordinator()
    source = c.lookup(jid); data = json_object(optional=True)
    effective_type=data.get('run_type',source.get('run_type'))
    # What the source states and the payload does not is still part of the run being cloned: validation and the new
    # record both read the same merged view, so a composition clone cannot lose the composition it is a clone of.
    carried={key:source.get(key) for key in ('composition_id','protein','template') if source.get(key)}
    carried['parameterization'] = _parameterization_of(source)
    # The method is the source's -- `create_job` takes it from the record, not from the payload -- so the payload this
    # check sees carries that one too. Without it, every clone whose payload did not restate `method` (the panel does
    # not) was refused, whatever its run type.
    admission.validate_run_type({**carried, **data, 'method':source.get('method'), 'run_type':effective_type})
    if 'molecule_id' in data:
        try: aa_molecules.validate_id(data['molecule_id'])
        except ValueError as exc: abort(400, str(exc))
    if data.get('molecule_family'):
        try: aa_molecules.validate_family(data['molecule_family'])
        except ValueError as exc: abort(400, str(exc))
    kwargs = _carried_job_kwargs(source, data)
    kwargs['reference_run_id'] = ((data.get('reference_run_id', source.get('reference_run_id')) or None)
                                  if effective_type != 'aa_only' else None)
    kwargs['mapping_snapshot'] = (source.get('mapping_snapshot')
                                  if data.get('run_type', source.get('run_type')) != 'aa_only'
                                  and data.get('mapping_candidate', source.get('mapping_candidate')) == source.get('mapping_candidate')
                                  else None)
    kwargs['settings_preset'] = data.get('settings_preset')
    new = c.create_job(source['detergent'], source['method'], data.get('label', source.get('label','')+' copy'),
                       retry_of=jid, **kwargs)
    return jsonify(view_of(c, new)), 201


@blueprint.post('/api/jobs/<jid>/resume')
def resume_job(jid):
    c = coordinator()
    data = json_object(optional=True)
    # No stage means Resume: the stopped stage continues from its own checkpoint. A stage means Restart from
    # stage: the stages from that boundary are archived and re-run, which is what the picker asks for.
    if 'stage' in data:
        job = c.resume_in_place(jid, data.get('stage'))
    else:
        job = c.continue_in_place(jid)
    return jsonify(view_of(c, job)), 200
