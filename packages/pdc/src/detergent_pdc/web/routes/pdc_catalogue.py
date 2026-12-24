"""Protein-detergent catalogue endpoints: runs, seeds, replica families, conformation libraries and models."""
import json
from datetime import datetime, timezone
from pathlib import Path

from dashboard import paths
from dashboard.web.routes.analyses import newest_published
from dashboard.web.routes.common import coordinator, json_object
from detergent_pdc.execution.adapters import pdc
from detergent_pdc.web import compare
from flask import Blueprint, abort, jsonify, request

blueprint = Blueprint('pdc_catalogue', __name__)


@blueprint.get('/api/pdc/catalog')
def pdc_catalog():
    return jsonify(pdc.catalog(coordinator().ROOT))


def _manifest(run):
    """A run's manifest, or an empty record: a run whose files are gone is still listed with its sentence."""
    try:
        data = json.loads((Path(run) / 'manifest.json').read_text())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _detergent_residue(run, manifest):
    """The detergent a run states, read from its own geometry when the library's validation refused it.

    An ineligible run still belongs in the list, and the row that says why it is ineligible is the one that says
    which detergent it is -- so the residue is read from the file the run's own model came from, not left blank
    because the reason was about something else.
    """
    try:
        return json.loads((Path(run) / 'inputs' / pdc.DETERGENT_GEOMETRY).read_text()).get('residue')
    except (OSError, ValueError):
        pass
    return ((manifest.get('settings') or {}).get('detergent_model') or {}).get('residue')


def _planned_ns(settings):
    """The CG sampling a run's manifest planned, in nanoseconds: its assessment plus its extension.

    A run prepared before the durations were recorded planned the adapter's defaults, which is what it then ran.
    """
    return sum(float(pdc.DEFAULTS[key] if settings.get(key) is None else settings[key])
               for key in ('assessment_ns', 'extension_ns'))


@blueprint.get('/api/pdc/conformations/runs')
def pdc_conformations_runs():
    """The completed pdc runs a conformation library may be built from, newest first -- and why each one is not.

    Eligibility is the library package's own verdict, not a second reading of a manifest here: `sources` is the
    gate a build actually passes through, so a run this list offers as eligible is one the build will not then
    refuse. A refusal is *listed*, with its sentence, because a reader choosing source runs needs to know that the
    protein-bearing run in the table is there and why it cannot be used -- hiding it would read as "no such run".
    """
    from detergent_pdc import conformations

    workspace = paths.current().workspace
    runs = []
    for job in coordinator().database().all():
        if str(job.get('status') or '') != 'completed' or str(job.get('run_type') or '') != 'pdc':
            continue
        run_id = str(job['id'])
        run = Path(workspace) / 'runs' / run_id
        manifest = _manifest(run)
        settings = manifest.get('settings') or {}
        try:
            source = conformations.sources(workspace, [run_id])[0]
        except ValueError as error:
            eligible, reason = False, str(error)
            residue = _detergent_residue(run, manifest)
        else:
            eligible, reason, residue = True, None, source['detergent']
        runs.append({'id': run_id, 'label': str(job.get('label') or ''), 'residue': residue,
                     'protein': bool(manifest.get('protein')),
                     'completed': str(manifest.get('status') or '') == 'completed',
                     'duration_ns': _planned_ns(settings), 'eligible': eligible, 'reason': reason})
    return jsonify({'runs': runs})


# --- Seed runs and their replica families -----------------------------------------------------------------------
#
# A family is rows linked by `seed_run_id`, not a new directory shape: the seed is an ordinary completed pdc run whose
# `protocol_role` is `seed`, and each replica records the seed's id, its own index, the family's count and the velocity
# seed it drew. The adapter and the coordinator own those roles and the family's creation; this module owns the two
# reads and the one request the New run panel makes.

SEED_ROLE = 'seed'
REPLICA_COUNT_RANGE = (2, 20)
REPLICA_NS_RANGE = (1, 10000)


def _seed_nanoseconds(job):
    """The seed's planned unrestrained production, in ns: its settings' `seed_ns`, else the adapter's default.

    The adapter stores the builder's name (`seed_ns`); a payload still carrying the panel's spelling (`pdc_seed_ns`)
    is read too, so a seed created before the normalisation moved is not listed as a default-length run.
    """
    settings = job.get('settings') if isinstance(job.get('settings'), dict) else {}
    for key in ('seed_ns', 'pdc_seed_ns'):
        value = settings.get(key)
        if value in (None, ''):
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            break
        return int(number) if number.is_integer() else number
    default = pdc.DEFAULTS.get('seed_ns', 10) if isinstance(pdc.DEFAULTS, dict) else 10
    return int(default) if float(default).is_integer() else float(default)


@blueprint.get('/api/pdc/seeds')
def pdc_seeds():
    """The completed seed runs a family can start from, newest first, with what the form needs to name them.

    A seed is not a separate record kind: it is a completed pdc run whose `protocol_role` says it was stopped after
    its unrestrained production leg. `replica_count` is the family a seed already has, so the form can say that a
    second request makes a second family rather than silently adding to the first. The build fields travel because
    the replicas inherit them: the form states the seed's system without asking the reader to re-enter it.
    """
    c = coordinator()
    rows = [job for job in c.database().all() if str(job.get('run_type') or '') == 'pdc']
    families = {}
    for job in rows:
        seed_id = str(job.get('seed_run_id') or '')
        if seed_id:
            families[seed_id] = families.get(seed_id, 0) + 1
    seeds = []
    for job in rows:
        if str(job.get('protocol_role') or '') != SEED_ROLE or str(job.get('status') or '') != 'completed':
            continue
        seeds.append({'id': str(job['id']),
                      'label': str(job.get('label') or job['id']),
                      'seed_ns': _seed_nanoseconds(job),
                      'completed_at': job.get('ended_at') or job.get('created'),
                      'molecule_id': job.get('molecule_id') or job.get('detergent') or None,
                      'protein': job.get('protein') or None,
                      'template': job.get('template') or None,
                      'replica_count': families.get(str(job['id']), 0)})
    seeds.sort(key=lambda row: str(row['completed_at'] or ''), reverse=True)
    return jsonify({'seeds': seeds})


def _latest_analysis(job, kind):
    """The newest task the run's own `analyses` list holds for `kind`, or None.

    The record's status is what the panel needs to tell "not queued yet" from "queued/running" from "failed"; the
    published record itself is found on disk, because a task could have been pruned while its attempt still stands.
    """
    for task in reversed(job.get('analyses') or []):
        if isinstance(task, dict) and task.get('kind') == kind:
            return task
    return None


def _family_structure(c, job):
    """Whether one replica has published the `pdc-structure` record its family's convergence reads."""
    task = _latest_analysis(job, 'pdc-structure')
    found = newest_published(c, job, 'pdc-structure', 'pdc-structure.json')
    if found is not None:
        return {'published': True, 'attempt': found[0].name, 'status': 'published',
                'error': None}
    status = str((task or {}).get('status') or '')
    return {'published': False, 'attempt': None,
            'status': status or 'not queued',
            'error': (task or {}).get('error')}


def _family_convergence(c, seed):
    """The seed's newest published `pdc-convergence` record as the panel's payload, or an unpublished stub.

    Only the last-window summary, the per-replica rows and the figure travel: the record's per-bin series is a hundred
    values per observable and the panel draws no series, so sending it would be a second contract with no reader.
    """
    task = _latest_analysis(seed, 'pdc-convergence')
    status = str((task or {}).get('status') or '')
    found = newest_published(c, seed, 'pdc-convergence', 'pdc-convergence.json')
    if found is None:
        return {'published': False, 'status': status or None, 'attempt': None, 'published_at': None,
                'reason': None, 'replicas': [], 'observables': [], 'rdf_peaks': [], 'figures': [],
                'method': None, 'caveats': [], 'window_fraction': None,
                'scientifically_validated': False}
    attempt, record, path = found
    root = c.run_path(seed)
    observables = []
    for key, item in (record.get('observables') or {}).items():
        if not isinstance(item, dict):
            continue
        observables.append({'key': str(key), 'label': item.get('label'), 'unit': item.get('unit'),
                            'last_window': item.get('last_window'),
                            'whole_leg': (item.get('whole_leg') or {}).get('ensemble')})
    peaks = []
    for key, item in (record.get('rdf_peaks') or {}).items():
        if isinstance(item, dict):
            peaks.append({'key': str(key), 'first': item.get('first'), 'second': item.get('second'),
                          'label': item.get('label'), 'peak_nm': item.get('peak_nm'),
                          'peak_g': item.get('peak_g')})
    figures = [{'name': str(name), 'path': str((path.parent / str(name)).relative_to(root))}
               for name in record.get('figures') or []]
    return {'published': True, 'status': status or 'completed', 'attempt': attempt.name,
            'published_at': datetime.fromtimestamp(attempt.stat().st_mtime, timezone.utc).isoformat(),
            'reason': None, 'replicas': record.get('replicas') or [], 'observables': observables,
            'rdf_peaks': peaks, 'figures': figures, 'method': record.get('method'),
            'caveats': record.get('caveats') or [],
            'window_fraction': record.get('window_fraction'),
            'scientifically_validated': bool(record.get('scientifically_validated'))}


def _family_convergence_reason(replicas, task):
    """Why the seed has no published convergence record, naming the family member or analysis that is missing.

    The panel says what is outstanding rather than offering a button that would fail: a replica that is still running,
    one whose structure record was never published, and a convergence attempt that failed are different answers.
    """
    if not replicas:
        return 'the seed has no replicas yet'
    outstanding = [row for row in replicas if str(row['status'] or '') != 'completed']
    if outstanding:
        return (f"the family has {len(replicas)} replica{'s' if len(replicas) != 1 else ''} but "
                f"{len(outstanding)} {'are' if len(outstanding) != 1 else 'is'} not completed yet")
    missing = [row for row in replicas if not row['structure']['published']]
    if missing:
        noun = 'has' if len(missing) == 1 else 'have'
        return (f"the family has {len(replicas)} completed replica{'s' if len(replicas) != 1 else ''} but "
                f"{len(missing)} {noun} no structure record")
    status = str((task or {}).get('status') or '')
    if status in ('queued', 'running'):
        return f'the convergence analysis is {status}'
    if status in ('failed', 'cancelled'):
        return f"the convergence analysis {status}: {task.get('error') or 'no error was recorded'}"
    if status == 'skipped':
        return f"the convergence analysis was skipped: {task.get('error') or 'no reason was recorded'}"
    return ('every replica is completed and has published a structure record; '
            'the convergence analysis has not run yet')


def _replica_index(job):
    """A replica's index for ordering; a row with none sorts after the numbered ones, never before them."""
    try:
        return int(compare.manifest_field(job, 'replica_index'))
    except (TypeError, ValueError):
        return 10 ** 6


@blueprint.get('/api/pdc/seeds/<job_id>/family')
def pdc_family(job_id):
    """One seed's replica family: its rows, each replica's structure record, and the convergence record.

    A family is rows linked by `seed_run_id`, not a directory shape, so the seed's own record is the lookup and the
    coordinator's database is the family store. The route answers a viewer, not a build: it reads the records the
    replicas published and the one the seed published, and it never queues or derives anything. A run that is not a
    seed is a conflict -- it has no family to answer -- while an unknown run is a 404.
    """
    c = coordinator()
    try:
        seed = c.lookup(job_id)
    except (KeyError, OSError):
        abort(404, 'unknown run')
    if str(seed.get('run_type') or '') != 'pdc':
        abort(404, 'only a protein-detergent seed has a replica family')
    if str(seed.get('protocol_role') or '') != SEED_ROLE:
        abort(409, 'this run is not a seed: only a seed run has a replica family')
    family = sorted((job for job in c.database().all()
                     if str(job.get('seed_run_id') or '') == str(seed['id'])
                     and str(job.get('run_type') or '') == 'pdc'),
                    key=lambda job: (_replica_index(job), str(job.get('id'))))
    replicas = [{'id': str(job['id']),
                 'label': str(job.get('label') or job['id']),
                 'status': str(job.get('status') or ''),
                 'replica_index': compare.manifest_field(job, 'replica_index'),
                 'replica_count': compare.manifest_field(job, 'replica_count'),
                 'replica_seed': compare.manifest_field(job, 'replica_seed'),
                 'replica_ns': compare.manifest_field(job, 'replica_ns'),
                 'structure': _family_structure(c, job)}
                for job in family]
    ready = bool(replicas) and all(row['status'] == 'completed' and row['structure']['published']
                                   for row in replicas)
    convergence = _family_convergence(c, seed)
    convergence['ready'] = ready
    if not convergence['published']:
        convergence['reason'] = _family_convergence_reason(
            replicas, _latest_analysis(seed, 'pdc-convergence'))
    return jsonify({
        'seed': {'id': str(seed['id']),
                 'label': str(seed.get('label') or seed['id']),
                 'status': str(seed.get('status') or ''),
                 'seed_ns': _seed_nanoseconds(seed),
                 'molecule_id': seed.get('molecule_id') or seed.get('detergent') or None,
                 'protein': seed.get('protein') or None,
                 'template': seed.get('template') or None,
                 'replica_count': len(replicas)},
        'replicas': replicas,
        'convergence': convergence,
    })


def _whole_field(payload, name, bounds):
    """One of the replicas request's whole numbers, or a refusal that names the value that arrived."""
    value = payload.get(name)
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        raise ValueError(f'{name} must be a whole number, not {value!r}')
    try:
        number = int(value)
    except (TypeError, ValueError):
        raise ValueError(f'{name} must be a whole number, not {value!r}') from None
    low, high = bounds
    if not low <= number <= high:
        raise ValueError(f'{name} must be between {low} and {high}')
    return number


def _replica_ids(created):
    """The ids of the runs a family creation returned, from the records or the ids it hands back.

    The coordinator's `create_replicas` returns what it created; this route's contract is the ids alone. A record is
    read by its `id`, and a bare id is kept as it arrived, so a container of either shape answers the same JSON.
    """
    if isinstance(created, dict):
        created = created.get('replicas') or created.get('jobs') or []
    return [str(item.get('id')) if isinstance(item, dict) else str(item) for item in (created or [])]


@blueprint.post('/api/pdc/replicas')
def pdc_replicas():
    """Create one replica family from a completed seed: N production-only runs, each with fresh velocities.

    The seed, the count and the length are the whole request -- the detergent, protein, box and physics are the
    seed's -- so a build field in the body is ignored rather than posted as if it were this family's. The
    coordinator decides the family's refusals (unknown seed, a seed that is not completed, capacity) and the module's
    error handlers answer them; a malformed request is refused here, before the coordinator is asked.
    """
    payload = json_object()
    seed = payload.get('seed')
    if not isinstance(seed, str) or not seed.strip():
        return jsonify({'error': 'seed is required: a family starts from one completed seed run'}), 400
    try:
        count = _whole_field(payload, 'count', REPLICA_COUNT_RANGE)
        ns = _whole_field(payload, 'ns', REPLICA_NS_RANGE)
    except ValueError as error:
        return jsonify({'error': str(error)}), 400
    try:
        created = coordinator().create_replicas(
            seed.strip(), count, ns,
            # `automatic_analyses` here is the readiness list the family convergence waits on -- the structure
            # record it reads -- not the whole set the replica queues: the run type's own defaults add the
            # interaction energy and trajectory overview, and the seed names the analysis its completed family owes.
            automatic_analyses=['pdc-structure'], family_analyses=['pdc-convergence'])
    except OSError as error:
        # A disk that cannot hold the family is a conflict with the workspace, not a malformed request.
        return jsonify({'error': f'the replica family could not be written: {error}'}), 409
    return jsonify({'seed': seed.strip(), 'replicas': _replica_ids(created)}), 201


@blueprint.get('/api/pdc/conformations/libraries')
def pdc_conformations_libraries():
    """The stored libraries a run may select by key, from the workspace's own store.

    `available` is the store's reader: a directory whose document or sidecar cannot be verified is not listed, so a
    row here is one `resolve` will accept. `?residue=` narrows the list to one detergent, which is what the panel
    asks for the shape it is building.
    """
    from detergent_pdc import conformations

    residue = (request.args.get('residue') or '').strip() or None
    return jsonify({'libraries': conformations.available(paths.current().workspace, residue)})


@blueprint.delete('/api/pdc/conformations/libraries/<key>')
def pdc_conformations_library_delete(key):
    """Delete one stored library, after a browser confirm.

    A stored library is an input a prepared run may pin, so this is irreversible in the same sense the panel's other
    destructive controls are: `confirm: true` is required, and a key that is not the store's own 16-hex form is a
    malformed request rather than a lookup that misses. The store validates the key again and only ever removes a
    directory it found under its own root, so this route cannot name a path. A verified library that is already gone
    is a 404 -- a panel showing a stale row is a missing file, not a bad request.
    """
    from detergent_pdc.conformations import library

    payload = json_object(optional=True)
    if payload.get('confirm') is not True:
        return jsonify({'error': 'Deleting a stored library requires confirmation'}), 400
    try:
        deleted = library.delete(paths.current().workspace, key)
    except ValueError as error:
        return jsonify({'error': str(error)}), 400
    except KeyError:
        return jsonify({'error': f'the store holds no library {key!r}'}), 404
    return jsonify({'deleted': deleted['key'], 'residue': deleted['residue'], 'path': deleted['path']})


def model_entry(record):
    """One saved mapping as a model the picker can offer, or `None` for one a build could not reuse.

    A model is a mapping *and* the parameterization fitted to it. The mapping decides the beads and where they sit;
    its parameterization decides the bonded terms when it carries one, and a mapping without one is built on terms
    derived from the Martini 3 references. The join is by the mapping's **name**: a revision belongs to the record the
    name addresses, and its content identity is recorded on the revision as provenance.

    `can_reuse` is the only reason a saved mapping is left out. It is the same verdict the CG half's picker reads and
    `models/molecules/draft.py` refuses a build on, so this list cannot offer a mapping the build would reject at
    preparation -- and the rule is not restated anywhere else.

    `label` is the sentence the picker shows, built here so that what a model carries has one home: JavaScript
    renders it and never decides fitted from derived. `terms` is `total_terms` (which excludes `virtual_sitesn`, the
    count a panel prints) while `term_kinds` is the full row of counts `pdc.prepare` records.
    """
    from dashboard.models.bonded import parameterization

    if not isinstance(record, dict) or record.get('error'):
        return None
    if (record.get('validation') or {}).get('can_reuse') is not True:
        return None
    content_hash = parameterization.content_identity(record)
    current = parameterization.current(record) or {}
    fitted = None
    if current:
        fitted = {'revision': current.get('revision'), 'terms': parameterization.total_terms(current),
                  'term_kinds': parameterization.term_counts(current), 'engine': current.get('engine'),
                  'created_at': current.get('created_at'),
                  'scientifically_validated': bool(current.get('scientifically_validated'))}
    beads = len(record.get('beads') or [])
    name = record.get('name') or record.get('file')
    label = (f'{name} \u00b7 revision {fitted["revision"]} \u00b7 {beads} beads \u00b7 {fitted["terms"]} terms \u00b7 '
             f'fitted {str(fitted["created_at"] or "")[:10]}') if fitted else f'{name} \u00b7 {beads} beads \u00b7 derived terms'
    return {'file': record.get('file'), 'name': record.get('name'), 'beads': beads, 'content_hash': content_hash,
            'fitted': fitted, 'label': label}


@blueprint.get('/api/pdc/models')
def pdc_models():
    """The detergent's saved mappings as the models a build can choose between, fitted ones first.

    This is what the panel's picker reads, and it exists because the picker used to offer mapping *files*: a reader
    chose an opaque name and could not see that one of the candidates carried a fitted parameterization while another
    would be built on derived terms. So the list is filtered to the chosen detergent (a belt is built from that
    detergent's own beads), joined to the parameterization store by content hash, and labelled with what each model
    carries -- `fitted` first, newest first, because a model with a fit is the one a run should consume.

    A missing or unknown `molecule_id` is a **400** that names it: the list is one detergent's models, and there is no
    honest default for which detergent a caller meant.
    """
    from dashboard.models import mappings
    from dashboard.models.molecules import detergent_registry
    from dashboard.web.routes.common import query_context

    root = coordinator().ROOT
    molecule = (request.args.get('molecule_id') or '').strip()
    family = (request.args.get('molecule_family') or '').strip() or None
    if not molecule:
        return jsonify({'error': 'molecule_id is required: the models offered are one detergent\u2019s own saved '
                                 'mappings, so the list cannot be answered without one'}), 400
    if not detergent_registry.is_detergent(molecule, root):
        return jsonify({'error': f'{molecule} is not a detergent in {detergent_registry.REGISTRY_FILE}, so it has no '
                                 f'model this panel can build a belt from: a belt is made of the detergent\u2019s '
                                 f'own beads'}), 400
    from dashboard.models.molecules import aa as aa_molecules
    try:
        _folder, family = aa_molecules.resolve(Path(root) / 'molecules', molecule, family)
    except ValueError as exc:
        return jsonify({'error': f'{molecule} has no folder under molecules/, so it has no saved CG mapping and no '
                                 f'model to offer: {exc}'}), 400
    # The same context `/api/mappings?view=summary&molecule_id=` scopes its list by, so the two agree about which
    # candidates belong to this molecule -- including the source snapshot each one was saved against.
    rows = []
    for record in mappings.list_candidates(context=query_context(molecule, family)):
        entry = model_entry(record)
        if entry is not None:
            rows.append((entry, record.get('created_at') or ''))
    # Fitted models first, each group newest first. A fitted model is dated by the fit it carries (a mapping fitted
    # yesterday is the newer model however old the mapping is); a derived one by when its mapping was saved.
    fitted = sorted((row for row in rows if row[0]['fitted']), key=lambda row: row[0]['fitted']['created_at'] or '',
                    reverse=True)
    derived = sorted((row for row in rows if not row[0]['fitted']), key=lambda row: row[1], reverse=True)
    return jsonify({'molecule': molecule, 'molecule_family': family,
                    'models': [entry for entry, _ in fitted + derived]})
