"""Protein-detergent complex endpoints: the catalogue a build is configured from, and the preview it derives."""
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

from dashboard import files, paths
from dashboard.execution.coordination import errors
from dashboard.web.routes.analyses import newest_published
from dashboard.web.routes.common import coordinator, json_object
from detergent_pdc import palettes
from detergent_pdc.execution import rebuild_whole
from detergent_pdc.execution.adapters import pdc, pdc_box, pdc_import
from detergent_pdc.web import compare, compare_figures
from flask import Blueprint, Response, abort, current_app, jsonify, request

blueprint = Blueprint('pdc', __name__)

# The centre of the transmembrane slab along z. An OPM structure arrives already oriented, with the bilayer the
# xy-plane through the origin, so the centre is a property of the coordinate frame rather than a number to measure.
SLAB_CENTRE_NM = 0.0


def _whole_trajectory_run(job_id):
    """A pdc run and its directory: the only run type whose trajectory the stage converts with `trjconv`."""
    c = coordinator()
    try:
        job = c.lookup(job_id)
    except (KeyError, OSError):
        abort(404, 'unknown run')
    if job.get('run_type') != 'pdc':
        abort(400, 'only a protein-detergent run holds a whole-system trajectory to rebuild')
    return job, c.run_path(job)


@blueprint.get('/api/pdc/<job_id>/whole-trajectory')
def whole_trajectory_api(job_id):
    """The raw and derived trajectories, their sizes and cadence, and the last rebuild's state."""
    _, run_dir = _whole_trajectory_run(job_id)
    return jsonify(rebuild_whole.describe(run_dir))


@blueprint.get('/api/jobs/<job_id>/pdc-structure')
def pdc_structure_api(job_id):
    """The newest published `pdc-structure` record, or a 404 saying the run has never published one.

    The record is the analysis's own artifact (`analyses/pdc-structure/...`), not a raw run file. "Not run yet" and
    "ran and failed" are different answers for a reader, and only the second is worth looking into, so a run that
    has never published one answers 404 with the reason.

    The record's `figures` names are answered as `{name, path}`, where `path` is the run-relative artifact path the
    attempt published them to -- `/api/jobs/<id>/artifacts/<path>` reads it back. A v1 record names no figures and
    answers an empty list.
    """
    c = coordinator()
    try:
        job = c.lookup(job_id)
    except (KeyError, OSError):
        abort(404, 'unknown run')
    if job.get('run_type') != 'pdc':
        abort(400, 'only a protein-detergent run holds the production leg this analysis reads')
    found = newest_published(c, job, 'pdc-structure', 'pdc-structure.json')
    if found is None:
        abort(404, 'No structure analysis has been published for this run. It is queued by hand from the Run '
                   'view, and it reads one bounded sample of the run\'s production leg.')
    attempt, published, path = found
    figures = [{'name': name,
                'path': str((path.parent / name).relative_to(c.run_path(job)))}
               for name in published.get('figures') or []]
    return jsonify({**published,
                    'figures': figures,
                    'attempt': attempt.name,
                    'published_at': datetime.fromtimestamp(attempt.stat().st_mtime, timezone.utc).isoformat(),
                    'source': str(path.relative_to(c.RUNS))})


@blueprint.get('/api/pdc/compare')
def compare_runs_api():
    """The selected runs' published structure records, assembled for the Compare runs tab.

    The page compares runs; this route is the one place their numbers and their comparability are assembled. It
    reads only published artifacts -- the newest `pdc-structure` attempt of each run, which is the same record the
    PDC analysis panel shows, and its newest `pdc-interaction-energy` and `pdc-dynamics` attempts when they exist --
    and refuses a selection it cannot draw rather than quietly dropping a run. The per-frame series is not sent: a
    chart needs the recorded summaries and the RDF arrays, and a series would be a second contract to keep.

    Each row also states the seed it was started from, and `groups` folds the selected replicas of one seed into one
    ensemble: mean ± SD is computed from those rows, and the figure route draws the same grouping. A run that has not
    published a `pdc-dynamics` analysis is named by the page rather than drawn as zero; Recompute on the run queues
    that analysis.
    """
    ids = [part.strip() for part in (request.args.get('runs') or '').split(',') if part.strip()]
    rows, groups, _ = _compare_rows(ids)
    return jsonify({'runs': rows, 'groups': groups, 'palettes': palettes.book(),
                    'limits': {'runs': compare.MAX_SELECTION_RUNS, 'ensembles': compare.MAX_ENSEMBLES}})


def _compare_rows(ids, full_dynamics=False):
    """The compare route's rows, ensembles and (optionally) full dynamics records for a selection.

    One builder for the page and the figure route, so the two cannot group a family differently. `labels` is the
    coordinator's own name for each seed, looked up where the seed job still exists; a deleted seed falls back to its
    id in the group label. The page draws one item per **ensemble**, so that is the readability bound; the run cap
    only bounds the answer, which carries every member's record.

    `dynamics` is `{}` unless `full_dynamics` is set: then it maps a run id to its newest published `pdc-dynamics`
    record. The page's answer keeps the row's trimmed block only; the full record goes to the figure producer, whose
    convergence view needs the PC vectors the row deliberately drops.
    """
    if not 1 <= len(ids) <= compare.MAX_SELECTION_RUNS:
        raise ValueError(f'runs must name 1–{compare.MAX_SELECTION_RUNS} protein-detergent run ids')
    if len(set(ids)) != len(ids):
        raise ValueError('a run is selected twice')
    c = coordinator()
    rows, labels, dynamics = [], {}, {}
    for run_id in ids:
        try:
            job = c.lookup(run_id)
        except (errors.RunNotFound, KeyError, OSError):
            raise ValueError(f'unknown run {run_id}') from None
        if job.get('run_type') != 'pdc':
            raise ValueError(f'{run_id} is not a protein-detergent run')
        run_dir = c.run_path(job)
        found = newest_published(c, job, 'pdc-structure', 'pdc-structure.json')
        record, attempt = (found[1], found[0].name) if found else (None, None)
        energy_found = newest_published(c, job, 'pdc-interaction-energy', 'pdc-interaction-energy.json')
        energy, energy_attempt = (energy_found[1], energy_found[0].name) if energy_found else (None, None)
        dynamics_found = newest_published(c, job, 'pdc-dynamics', 'pdc-dynamics.json')
        dynamics_record = dynamics_found[1] if dynamics_found else None
        dynamics_attempt = dynamics_found[0].name if dynamics_found else None
        if full_dynamics and isinstance(dynamics_record, dict):
            dynamics[str(run_id)] = dynamics_record
        seed_run_id = job.get('seed_run_id') or (job.get('settings') or {}).get('seed_run_id')
        if seed_run_id and seed_run_id not in labels:
            try:
                labels[seed_run_id] = str(c.lookup(seed_run_id).get('label') or seed_run_id)
            except (errors.RunNotFound, KeyError, OSError):
                labels[seed_run_id] = str(seed_run_id)
        rows.append(compare.row(run_id, job.get('label') or run_id,
                                files.read_json(run_dir / 'manifest.json') or {},
                                compare.newest_assessment(run_dir), record, attempt, energy, energy_attempt,
                                seed_run_id=seed_run_id, dynamics=dynamics_record,
                                dynamics_attempt=dynamics_attempt))
    compare.comparability(rows)
    groups = compare.groups(rows, labels)
    if len(groups) > compare.MAX_ENSEMBLES:
        raise ValueError(f'a comparison draws at most {compare.MAX_ENSEMBLES} ensembles, not {len(groups)}')
    return rows, groups, dynamics


def _convergence_ready(groups, dynamics):
    """Whether a selected seeded family holds two or more members with a published PCA block to compare.

    The page offers the Convergence tab only for such a family. A family must be seeded and hold two or more
    *selected* members, and at least two of those members must have a published `pdc-dynamics` record carrying a
    `pca` block; otherwise the matrix would compare vectors that were never measured.
    """
    for group in groups:
        members = [str(run_id) for run_id in group.get('member_ids') or []]
        if not group.get('seed_run_id') or len(members) < 2:
            continue
        with_pca = sum(1 for run_id in members
                       if isinstance(dynamics.get(run_id), dict)
                       and isinstance(dynamics[run_id].get('pca'), dict))
        if with_pca >= 2:
            return True
    return False


def _mobility_ready(groups, dynamics):
    """Whether a selected seeded family holds two or more members with a published mobility block to draw.

    The page offers Detergent mobility only for such a family. A family must be seeded and hold two or more
    *selected* members, and at least two of those members must have a published `pdc-dynamics` record carrying the
    two molecules' positions; an older record without the block leaves the tab closed rather than drawing an empty
    panel.
    """
    for group in groups:
        members = [str(run_id) for run_id in group.get('member_ids') or []]
        if not group.get('seed_run_id') or len(members) < 2:
            continue
        with_mobility = sum(1 for run_id in members
                            if isinstance(dynamics.get(run_id), dict)
                            and isinstance((dynamics[run_id].get('mobility') or {}).get('molecules'), list)
                            and len(dynamics[run_id]['mobility']['molecules']) >= 2)
        if with_mobility >= 2:
            return True
    return False


@blueprint.post('/api/pdc/compare/figure.png')
def compare_figure_api():
    """One chart of the selected ensembles as a PNG, rendered per request and never stored.

    The body names the runs and the chart; `measured` carries the typed values the energy scatter places a point for,
    keyed by the ensemble key `groups` answers. The full published `pdc-dynamics` record of each selected run travels
    to the producer, whose motion and convergence views need the series and the PC vectors the GET answer drops. It is
    a POST because the typed values and a dozen run ids are a body, not a query string, and the figure itself is not
    cacheable: the same URL renders a different picture as soon as a run publishes a newer attempt.

    `convergence` is refused unless a selected seeded family holds two or more members with a published PCA block: the
    figure compares replicas, so a single run or an unseeded selection has no matrix to draw. `mobility` is refused on
    the same shape with its own sentence: two or more members whose records carry the drawn molecules.
    """
    payload = json_object()
    runs = payload.get('runs')
    if not isinstance(runs, list) or not 1 <= len(runs) <= compare.MAX_SELECTION_RUNS:
        raise ValueError(f'runs must name 1–{compare.MAX_SELECTION_RUNS} protein-detergent run ids')
    ids = []
    for run in runs:
        if not isinstance(run, str) or not run.strip():
            raise ValueError(f'a run id must be a non-empty string, not {run!r}')
        ids.append(run.strip())
    chart = payload.get('chart')
    if chart not in compare_figures.CHART_KINDS:
        raise ValueError(f'chart must be one of {", ".join(compare_figures.CHART_KINDS)}, not {chart!r}')
    measured = payload.get('measured')
    if measured is not None:
        if not isinstance(measured, dict):
            raise ValueError(f'measured must be an object of ensemble key to number, not {measured!r}')
        for key, value in measured.items():
            if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
                raise ValueError(f'the measured value for {key!r} must be a number or null, not {value!r}')
    rows, groups, dynamics = _compare_rows(ids, full_dynamics=True)
    if chart == 'convergence' and not _convergence_ready(groups, dynamics):
        raise ValueError('no selected seed family has two or more published protein-dynamics records')
    if chart == 'mobility' and not _mobility_ready(groups, dynamics):
        raise ValueError(compare_figures.MOBILITY_REFUSAL)
    png = compare_figures.render(chart, rows, groups, measured=measured, dynamics=dynamics)
    return Response(png, mimetype='image/png', headers={'Cache-Control': 'no-store'})


@blueprint.get('/api/jobs/<job_id>/pdc-interaction-energy')
def pdc_interaction_energy_api(job_id):
    """The newest published receptor interaction-energy record, or a 404 saying it has never been computed.

    The record's `pairs` are the three receptor rows; the route only reads the analysis's own artifact and never
    derives an energy itself.
    """
    c = coordinator()
    try:
        job = c.lookup(job_id)
    except (KeyError, OSError):
        abort(404, 'unknown run')
    if job.get('run_type') != 'pdc':
        abort(400, 'only a protein-detergent run holds the production leg this analysis reads')
    found = newest_published(c, job, 'pdc-interaction-energy', 'pdc-interaction-energy.json')
    if found is None:
        abort(404, 'No receptor interaction energy has been published for this run. It is queued by hand from '
                   'the PDC analysis tab, and it reruns the bounded production sample with energy groups.')
    attempt, published, path = found
    return jsonify({**published,
                    'attempt': attempt.name,
                    'published_at': datetime.fromtimestamp(attempt.stat().st_mtime, timezone.utc).isoformat(),
                    'source': str(path.relative_to(c.RUNS))})


@blueprint.get('/api/jobs/<job_id>/pdc-comparison')
def pdc_comparison_api(job_id):
    """The newest published pinned-comparison record, or a 404 saying none has been pinned.

    A pinned comparison is an ordinary analysis attempt on its host run (the first pinned run), and this route reads
    its own artifact. The record's `inputs` name every pinned run and attempt, so a figure can be rebuilt from it.
    """
    c = coordinator()
    try:
        job = c.lookup(job_id)
    except (KeyError, OSError):
        abort(404, 'unknown run')
    if job.get('run_type') != 'pdc':
        abort(400, 'only a protein-detergent run holds the records a comparison pins')
    found = newest_published(c, job, 'pdc-comparison', 'pdc-comparison.json')
    if found is None:
        abort(404, 'No comparison has been pinned on this run. Pin one from the Compare runs tab.')
    attempt, published, path = found
    return jsonify({**published,
                    'attempt': attempt.name,
                    'published_at': datetime.fromtimestamp(attempt.stat().st_mtime, timezone.utc).isoformat(),
                    'source': str(path.relative_to(c.RUNS))})


@blueprint.post('/api/pdc/<job_id>/whole-trajectory')
def rebuild_whole_trajectory_api(job_id):
    """Queue one rebuild of `whole.xtc` from `run.xtc`; the panel polls the GET route for its state."""
    _, run_dir = _whole_trajectory_run(job_id)
    payload = json_object()
    try:
        state = rebuild_whole.start(run_dir,
                                    dt_ps=payload.get('dt_ps', rebuild_whole.DEFAULT_DT_PS),
                                    decimals=payload.get('decimals', rebuild_whole.DEFAULT_DECIMALS))
    except ValueError as error:
        abort(400, str(error))
    return jsonify({**rebuild_whole.describe(run_dir), 'state': state}), 202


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


def _family_field(job, name):
    """One of a family row's own fields, whichever place the engine persisted it in.

    The coordinator writes the role and the family links at the record's top level and also inside `settings`; a row
    prepared by an older path may carry only the second. `None` and `''` both mean absent, so a value never set is not
    mistaken for a real index or length.
    """
    value = job.get(name)
    if value in (None, ''):
        value = (job.get('settings') if isinstance(job.get('settings'), dict) else {}).get(name)
    return None if value == '' else value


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
        return int(_family_field(job, 'replica_index'))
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
                 'replica_index': _family_field(job, 'replica_index'),
                 'replica_count': _family_field(job, 'replica_count'),
                 'replica_seed': _family_field(job, 'replica_seed'),
                 'replica_ns': _family_field(job, 'replica_ns'),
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
    if not molecule:
        return jsonify({'error': 'molecule_id is required: the models offered are one detergent\u2019s own saved '
                                 'mappings, so the list cannot be answered without one'}), 400
    if not detergent_registry.is_detergent(molecule, root):
        return jsonify({'error': f'{molecule} is not a detergent in {detergent_registry.REGISTRY_FILE}, so it has no '
                                 f'model this panel can build a belt from: a belt is made of the detergent\u2019s '
                                 f'own beads'}), 400
    if not (Path(root) / 'molecules' / molecule).is_dir():
        return jsonify({'error': f'{molecule} has no folder under molecules/, so it has no saved CG mapping and no '
                                 f'model to offer'}), 400
    # The same context `/api/mappings?view=summary&molecule_id=` scopes its list by, so the two agree about which
    # candidates belong to this molecule -- including the source snapshot each one was saved against.
    rows = []
    for record in mappings.list_candidates(context=query_context(molecule)):
        entry = model_entry(record)
        if entry is not None:
            rows.append((entry, record.get('created_at') or ''))
    # Fitted models first, each group newest first. A fitted model is dated by the fit it carries (a mapping fitted
    # yesterday is the newer model however old the mapping is); a derived one by when its mapping was saved.
    fitted = sorted((row for row in rows if row[0]['fitted']), key=lambda row: row[0]['fitted']['created_at'] or '',
                    reverse=True)
    derived = sorted((row for row in rows if not row[0]['fitted']), key=lambda row: row[1], reverse=True)
    return jsonify({'molecule': molecule, 'models': [entry for entry, _ in fitted + derived]})


@blueprint.post('/api/pdc/proteins/import')
def pdc_import_structure():
    """Fetch one structure from OPM into the workspace, where it stays local.

    The id becomes a file name, so it is validated before anything else happens -- including before the network is
    touched, which a test pins. A structure that is already here is answered from disk rather than fetched again: a
    second import is a question about a file, and the sidecar it came with is not overwritten either.
    """
    payload = request.get_json(silent=True) or {}
    destination = paths.current().proteins
    try:
        pdbid = pdc_import.canonical_id(payload.get('pdbid') or '')
    except ValueError as error:
        return jsonify({'error': str(error)}), 400

    structure = pdc_import.structure_path(destination, pdbid)
    if structure.is_file():
        record = pdc_import.read_sidecar(structure) or {'pdbid': pdbid, 'half_thickness_nm': None}
        return jsonify({**record, 'already_present': True}), 200
    try:
        record = pdc_import.import_structure(pdbid, destination, fetcher=current_app.config.get('PDC_FETCHER'))
    except (OSError, ValueError) as error:
        # A fetch that failed is upstream's problem, not the caller's bad request -- and nothing was written.
        return jsonify({'error': f'{pdbid} could not be fetched: {error}'}), 502
    return jsonify(record), 201


def catalogue_protein(root, entry):
    """One protein from the catalogue, by whichever of its names the caller used, or a refusal that says which.

    An entry's id and path are file paths, and a path is not a natural URL segment: an absolute one loses its
    leading slash on the way through a URL -- `%2F` is decoded before routing, so the doubled slash is redirected
    away -- which is why the comparison ignores a leading slash on either side. The stem resolves too, which is
    what a caller who has not read the catalogue will reach for. Two entries that answer to the same name are
    refused rather than picked between: they are two different structures, and a slab read from the wrong one would
    be indistinguishable from a right one.
    """
    wanted = unquote(entry).lstrip('/')
    matches = [item for item in pdc.catalog(root)['proteins']
               if wanted in (str(item.get('id') or '').lstrip('/'), str(item.get('path') or '').lstrip('/'),
                             item.get('name'))]
    if not matches:
        abort(404, f'no protein entry named {entry!r} in the catalogue')
    if len(matches) > 1:
        abort(400, f'{len(matches)} catalogue entries answer to {entry!r}; name the protein by its id')
    return matches[0]


def saved_mappings(molecule_id):
    """Every saved CG mapping for a molecule, as `(file name, record)`.

    Read the way a run reads one -- `pdc.prepare` resolves a mapping through the same store, by file name -- and
    without the mapping validator: this is a question about the beads and the connections, and an unrelated
    validation finding must not hide the mapping that would actually build a run.
    """
    from dashboard.models.mappings import store

    found = []
    for name, path in store.candidate_paths().items():
        try:
            record = json.loads(Path(path).read_text())
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get('molecule_id') == molecule_id:
            found.append((name, record))
    return found


@blueprint.get('/api/pdc/proteins/<path:entry>/encapsulation')
def pdc_encapsulation(entry):
    """The hydrophobic-surface sizing aid: the numbers, with the method and caveat they came from.

    The panel renders what the server decided rather than repeating the arithmetic in JavaScript. A protein whose
    structure states no membrane has no slab and is refused with that reason; a detergent with no saved mapping has
    no free-end tail bead and is refused with that one. `molecule_id` is the detergent, `aggregation_number` the
    count the reader asked for, and `chains` (comma-separated, or repeated) the subunits to size -- so the number
    describes the object that will be simulated rather than the whole deposited file. A chain the structure does not
    have is refused, not dropped.

    `mapping` (optional) names the saved mapping the form has selected, and the estimate then sizes that one: a
    molecule can hold more than one saved candidate -- a mapped revision and the draft it followed -- and those can
    disagree about a tail bead's size class. An unnamed mapping keeps the agreement rule over every saved one,
    because with no choice stated there is no single area to divide by; a named mapping the molecule does not hold is
    refused rather than silently sizing a different one.
    """
    from detergent_pdc.analysis.runs import encapsulation

    root = coordinator().ROOT
    protein = catalogue_protein(root, entry)
    half_thickness = protein.get('half_thickness_nm')
    if half_thickness is None:
        return jsonify({'error': f'{protein["name"]} states no membrane annotation, so it has no transmembrane slab '
                                 'to size a belt against'}), 400
    molecule_id = (request.args.get('molecule_id') or '').strip()
    if not molecule_id:
        return jsonify({'error': 'molecule_id is required: the estimate needs the detergent whose free-end tail '
                                 'beads it sizes'}), 400
    requested = request.args.get('aggregation_number', '')
    try:
        requested = int(requested)
    except (TypeError, ValueError):
        return jsonify({'error': f'aggregation_number must be a whole number of detergents, not {requested!r}'}), 400
    if requested < 1:
        return jsonify({'error': 'aggregation_number must be at least 1'}), 400

    mappings = saved_mappings(molecule_id)
    if not mappings:
        return jsonify({'error': f'{molecule_id} has no saved CG mapping, so its free-end tail beads -- and with '
                                 'them the area one detergent covers -- cannot be resolved'}), 400
    chosen = (request.args.get('mapping') or '').strip()
    if chosen:
        mappings = [(name, record) for name, record in mappings if name == chosen]
        if not mappings:
            return jsonify({'error': f'{molecule_id} has no saved mapping named {chosen!r}, so the area one '
                                     'detergent covers cannot be resolved for it'}), 400
    radii_by_mapping, coverages = {}, {}
    for name, record in mappings:
        try:
            radii = encapsulation.mapping_coverage_radii(record)
        except ValueError as error:
            return jsonify({'error': f'the saved mapping {name} has no coverage area this can size: {error}'}), 400
        radii_by_mapping[name] = radii
        coverages[name] = encapsulation.coverage_area_nm2(radii)
    # With no mapping named, every saved one must set the same coverage area before the estimate can divide by it;
    # two that disagree leave it with no single area, and picking one would hide a real disagreement. A named
    # mapping is the reader's own choice, so it is the one sized.
    if len({round(area, 3) for area in coverages.values()}) != 1:
        detail = '; '.join(f'{name} says {area:.3f} nm^2' for name, area in sorted(coverages.items()))
        return jsonify({'error': f'the saved mappings for {molecule_id} disagree about the area one detergent '
                                 f'covers: {detail}. Choose the model the run will use and the estimate follows '
                                 'that one'}), 400
    coverage_radii = radii_by_mapping[sorted(radii_by_mapping)[0]]

    chains = requested_chains(request)
    location = Path(protein['path'])
    structure = location if location.is_absolute() else Path(root) / location
    try:
        atoms = encapsulation.read_structure(structure, chains=chains)
    except (OSError, ValueError) as error:
        return jsonify({'error': f'{protein["name"]} could not be read: {error}'}), 400
    # A chain that is not in the file would size a different object than the one asked for. `chains_available` is the
    # whole file's chain list, so this is answered even when the selection came back empty.
    if chains is not None:
        missing = encapsulation.unknown_chains(atoms['chains_available'], chains)
        if missing:
            available = ', '.join(atoms['chains_available']) or 'none'
            return jsonify({'error': f'{protein["name"]} names no chain(s) {", ".join(missing)}; it names '
                                     f'{available}'}), 400
    try:
        numbers = encapsulation.estimate(atoms['positions_nm'], atoms['radii_nm'],
                                         encapsulation.apolar_mask(atoms['residues']),
                                         centre_nm=SLAB_CENTRE_NM, half_thickness_nm=half_thickness,
                                         coverage_radii_nm=coverage_radii, requested=requested,
                                         residues=atoms['residues'])
    except (OSError, ValueError) as error:
        return jsonify({'error': f'{protein["name"]} could not be sized: {error}'}), 400
    return jsonify({'protein': {'name': protein['name'], 'id': protein['id'], 'source': protein.get('source'),
                                'half_thickness_nm': half_thickness},
                    'molecule_id': molecule_id,
                    'mappings': sorted(name for name, _ in mappings),
                    'chains': {'selected': chains or 'all', 'available': atoms['chains_available'],
                               'narrowed': atoms['narrowed']},
                    'slab': {'axis': 'z', 'centre_nm': SLAB_CENTRE_NM, 'half_thickness_nm': half_thickness},
                    'atoms': numbers['atoms'], 'apolar_area_nm2': numbers['apolar_area_nm2'],
                    'coverage_area_nm2': numbers['coverage_area_nm2'],
                    'coverage_radii_nm': numbers['coverage_radii_nm'], 'tail_ends': numbers['tail_ends'],
                    'requested': numbers['requested'], 'needed': numbers['needed'],
                    'fraction': numbers['fraction'],
                    'method': encapsulation.ESTIMATE_METHOD, 'method_summary': encapsulation.ESTIMATE_SUMMARY,
                    'caveat': encapsulation.ESTIMATE_CAVEAT})


def extent_and_box(protein, positions_nm, *, margin_nm, initial_z_nm, initial_x_nm=None, initial_y_nm=None):
    """One protein's dimensions and the initial box its build starts from.

    The box is the build's own rule, `pdc_box`'s -- called here rather than restated, so the number the panel shows
    is the box the build then makes and not a second estimate kept in step by hand. A protein that states a membrane
    gets the membrane rule (centred on its slab, belt reach zero: this is the box before the belt and solvent), and
    one that states none gets the plain protein-extent box. `positions_nm` are the heavy atoms actually read, so a
    chain selection narrows both the dimensions and the box to the object that will be simulated.

    `initial_x_nm`/`initial_y_nm`/`initial_z_nm` are the stated starting cell, forwarded to the same rule as the
    cell's exact dimension: a value below the protein's footprint, or the belt's reach, is refused with that sentence
    rather than silently widened, and `None` is today's derived value exactly. A blank z still inserts the protein
    into the reviewed 6 nm box, which is the number the initial rule answers with when nothing is stated.
    """
    from detergent_pdc.execution.adapters import pdc_placement

    axes = list(zip(*positions_nm))
    dimensions = {name: round(max(values) - min(values), 3) for name, values in zip('xyz', axes)}
    half_thickness = protein.get('half_thickness_nm')
    if half_thickness is None:
        insertion_z = pdc_placement.DEFAULT_INITIAL_Z_NM if initial_z_nm is None else initial_z_nm
        return dimensions, pdc_box.initial_box(positions_nm, margin_nm=margin_nm, initial_z_nm=insertion_z,
                                               initial_x_nm=initial_x_nm, initial_y_nm=initial_y_nm), 'initial'
    return (dimensions,
            pdc_box.membrane_box(positions_nm, half_thickness_nm=half_thickness, margin_nm=margin_nm,
                                 initial_z_nm=initial_z_nm, initial_x_nm=initial_x_nm,
                                 initial_y_nm=initial_y_nm),
            'membrane')


def requested_extent_number(source, name, default):
    """An extent query's number, or a refusal that names the parameter.

    The two numbers drive a box, so a value that is not finite and positive cannot be rounded into one: a negative
    margin would shrink the box below the protein and a zero z would put a face through it. The refusal names the
    parameter and the text that arrived, so a panel or a caller can tell which one to fix.
    """
    raw = (source.args.get(name) or '').strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f'{name} must be a number, not {raw!r}') from None
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f'{name} must be a positive number, not {raw!r}')
    return value


def requested_optional_extent_number(source, name):
    """An extent query's optional number: absent is `None` (the derived value), present is validated like a stated one.

    The stated initial x/y/z are the cell's exact dimensions, and a blank field means the derived box rather than zero
    -- so the query's absence is a real answer and must not become a default. A present value that cannot be a box
    dimension is refused naming its parameter, exactly as `margin_nm` is.
    """
    if not (source.args.get(name) or '').strip():
        return None
    return requested_extent_number(source, name, None)


@blueprint.get('/api/pdc/proteins/<path:entry>/extent')
def pdc_extent(entry):
    """The protein's own x/y/z dimensions and the initial box the build starts from, in nanometres.

    A coordinate read and nothing more: the structure is read through the same `encapsulation.read_structure` the
    belt sizing uses, with the same `chains` selection, so the dimensions describe the object that will be simulated
    and not the whole deposited file. The box comes from `pdc_box`'s own rules (`extent_and_box`), never from a
    coarse-grained rebuild -- martinize2 is not run and nothing is written, which is what lets the panel ask again on
    every change to the protein, the chains, the margin or the initial-z.

    The box this route answers is the belt-less measurement, which is why it no longer carries an "auto" box for the
    form: the panel's Auto button writes the **preview's** own `basis.box_nm`, because that is the cell the reader sees
    drawn (a belt widens x and y to its radial reach, which nothing short of a placement can measure). The stated
    x/y reach `initial_box_nm` as the cell's exact dimensions, so the box line shows the cell a build would actually
    get -- or the refusal naming what it cannot hold.

    A malformed request -- a non-numeric or non-positive margin or z, a chain the file does not name -- is a 400 with
    the reason; an entry the catalogue does not hold is a 404. A structure the reader refuses (including one that
    holds no atoms) is a 400 carrying that refusal's own sentence.
    """
    from detergent_pdc.analysis.runs import encapsulation

    root = coordinator().ROOT
    protein = catalogue_protein(root, entry)
    try:
        margin_nm = requested_extent_number(request, 'margin_nm', float(pdc.DEFAULTS['box_margin_nm']))
        # Absent is the derived box, not the insertion default: a stated z is the cell's exact height now, so a
        # default here would claim every caller asked for 6 nm.
        initial_z_nm = requested_optional_extent_number(request, 'initial_z_nm')
        initial_x_nm = requested_optional_extent_number(request, 'initial_x_nm')
        initial_y_nm = requested_optional_extent_number(request, 'initial_y_nm')
    except ValueError as error:
        return jsonify({'error': str(error)}), 400
    chains = requested_chains(request)
    location = Path(protein['path'])
    structure = location if location.is_absolute() else Path(root) / location
    try:
        atoms = encapsulation.read_structure(structure, chains=chains)
    except (OSError, ValueError, IndexError) as error:
        # An atomless PDB is an IndexError out of MDAnalysis' own parser, not a `ValueError` with a sentence; both are
        # the reader refusing the file, and both are the caller's malformed request rather than a server fault.
        return jsonify({'error': f'{protein["name"]} could not be read: {error}'}), 400
    if chains is not None:
        missing = encapsulation.unknown_chains(atoms['chains_available'], chains)
        if missing:
            available = ', '.join(atoms['chains_available']) or 'none'
            return jsonify({'error': f'{protein["name"]} names no chain(s) {", ".join(missing)}; it names '
                                     f'{available}'}), 400
    try:
        dimensions, box, rule = extent_and_box(protein, atoms['positions_nm'], margin_nm=margin_nm,
                                               initial_z_nm=initial_z_nm, initial_x_nm=initial_x_nm,
                                               initial_y_nm=initial_y_nm)
    except ValueError as error:
        return jsonify({'error': f'{protein["name"]}: {error}'}), 400
    return jsonify({'protein': protein['name'], 'dimensions_nm': dimensions, 'initial_box_nm': box,
                    'rule': rule,
                    'half_thickness_nm': protein.get('half_thickness_nm'), 'chains': chains})


def requested_chains(source):
    """The subunits a caller asked the estimate to size, or `None` for the whole structure.

    `chains` is the panel's name and `protein_chains` the run's, accepted so the estimate and the build are asked the
    same question; the value is comma-separated or repeated. Absent is `None`, and `None` is every chain, which is
    what keeps an existing caller's number unchanged.
    """
    raw = source.args.getlist('chains') or source.args.getlist('protein_chains')
    chains = [part.strip() for value in raw for part in value.split(',') if part.strip()]
    return chains or None


def requested_preparation(source) -> bool:
    """The prepare step's own choice, as a form spells a boolean, or a refusal for a value that is neither.

    Absent is the adapter's own default -- off, because the plan calls the step optional -- so an existing caller
    that has never heard of it asks for exactly what it asked for before. A value that is neither a yes nor a no is a
    malformed request rather than a yes: reading `"maybe"` as one of them is how a control comes to mean the opposite
    of what it says.
    """
    raw = (source.args.get('prepare_protein') or '').strip().lower()
    if raw in ('', 'false', '0', 'no', 'off'):
        return False
    if raw in ('true', '1', 'yes', 'on'):
        return True
    raise ValueError(f'prepare_protein must be true or false, not {raw!r}')


def requested_conformations(source):
    """The `conformation_library` query as the object the preview service takes, or `None` when the form sends none.

    The panel sends the spec as URL-encoded JSON, so the route decodes it where the request's spelling is known --
    before the service sees it. A value that is not JSON is a *malformed request* (400), not a build refusal: the
    science is not in question, only the text that arrived. Whether the decoded spec is a shape a library can be
    named by is the library package's question, and the service asks it.
    """
    raw = (source.args.get('conformation_library') or '').strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError as error:
        raise ValueError(f'conformation_library must be URL-encoded JSON: {error}') from None


def preview_choices(source):
    """The panel's numbers, in the builder's spelling and by the builder's own rules.

    Everything a preview and a run must agree about: a seed (the placement is deterministic in it, so a run without
    one is not comparable with another), a count, a style, the chains, and whether the prepare step runs. The semantic
    checks are `pdc.validate_payload`'s -- the adapter's own admission, called rather than restated -- and only the
    spelling is translated here. So a preview refuses the same inputs a run refuses, in the same terms.
    """
    from detergent_pdc.execution.adapters import pdc

    def whole(name, default=None):
        raw = (source.args.get(name) or '').strip()
        if not raw:
            if default is None:
                raise ValueError(f'{name} is required: the placement is deterministic in the seed the run will '
                                 f'place with, so a preview without one is not this run')
            return default
        try:
            return int(raw)
        except ValueError:
            raise ValueError(f'{name} must be a whole number, not {raw!r}') from None

    def number(name, default):
        raw = (source.args.get(name) or '').strip()
        if not raw:
            return default
        try:
            return float(raw)
        except ValueError:
            raise ValueError(f'{name} must be a number, not {raw!r}') from None

    def box_side(name):
        """A stated initial x/y, absent -> `None`, present validated against the adapter's own advertised bounds.

        The blank field is what makes the run derive its footprint, so absence is a real value here and cannot fall
        back to a default: there is no `DEFAULTS` entry for either axis. A stated value the adapter would refuse must
        be refused by the preview in the same terms, or a frame could be drawn for a run that cannot be queued.
        """
        raw = (source.args.get(name) or '').strip()
        if not raw:
            return None
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f'{name} must be a number, not {raw!r}') from None
        low, high = pdc.SETTING_SPECS[name][1], pdc.SETTING_SPECS[name][2]
        if not math.isfinite(value) or value < low or value > high:
            raise ValueError(f'{name} must be between {low} and {high}')
        return value

    def bounded(name, default):
        """A stated number validated against the adapter's own advertised bounds.

        A setting a run would refuse must be refused by the preview in the same terms, or a frame could be drawn for
        a run that cannot be queued.
        """
        raw = (source.args.get(name) or '').strip()
        if not raw:
            return default
        try:
            value = float(raw)
        except ValueError:
            raise ValueError(f'{name} must be a number, not {raw!r}') from None
        low, high = pdc.SETTING_SPECS[name][1], pdc.SETTING_SPECS[name][2]
        if not math.isfinite(value) or value < low or value > high:
            raise ValueError(f'{name} must be between {low} and {high}')
        return value

    supplied = {'seed': whole('pdc_seed'),
                'aggregation_number': whole('aggregation_number', pdc.DEFAULTS['aggregation_number']),
                'placement_mode': (source.args.get('placement_mode') or '').strip()
                                  or pdc.DEFAULTS['placement_mode'],
                'prepare_protein': requested_preparation(source),
                'protein_chains': requested_chains(source)}
    choices = pdc.validate_payload(supplied)
    choices['box_margin_nm'] = number('box_margin_nm', float(pdc.DEFAULTS['box_margin_nm']))
    choices['placement_margin_nm'] = number('placement_margin_nm',
                                           float(pdc.DEFAULTS['placement_margin_nm']))
    choices['initial_z_nm'] = number('initial_z_nm', None)
    choices['initial_x_nm'] = box_side('initial_x_nm')
    choices['initial_y_nm'] = box_side('initial_y_nm')
    # The sphere the empty micelle is placed on. A protein build measures its own shell, where this is only a floor,
    # so the preview reads it exactly as the run does: a stated value bounded by the adapter, absent the default.
    choices['radius_nm'] = bounded('radius_nm', float(pdc.DEFAULTS['radius_nm']))
    # The CHARMM-GUI torus's own cell margin. Bounded by the adapter like every other number, so the preview and a
    # queued run refuse the same value; the other two modes carry it and never read it.
    choices['water_thickness_nm'] = bounded('water_thickness_nm',
                                            float(pdc.DEFAULTS['water_thickness_nm']))
    choices['belt_gap_nm'] = number('belt_gap_nm', float(pdc.DEFAULTS['belt_gap_nm']))
    # The belt's packing and local-surface settings. Read with the adapter's defaults, like the gap: they are
    # belt-only, so a preview of a sphere carries them and the placement never reads them.
    choices['min_body_gap_nm'] = number('min_body_gap_nm', float(pdc.DEFAULTS['min_body_gap_nm']))
    choices['belt_axial_window_nm'] = number('belt_axial_window_nm',
                                             float(pdc.DEFAULTS['belt_axial_window_nm']))
    choices['belt_vertical_spread'] = number('belt_vertical_spread',
                                             float(pdc.DEFAULTS['belt_vertical_spread']))
    # The belt's vertical spread is stated as the band's **total** height, and the placement reads its half. The
    # retired half-height and multiple are still accepted: a caller that names one and not the total keeps it, through
    # the adapter's one rule, so the picture and the run measure the same band.
    legacy_multiple = (source.args.get('belt_vertical_spread') or '').strip() or None
    half = pdc.band_half_height(number('belt_vertical_spread_nm', None),
                                number('belt_vertical_half_nm', None), legacy_multiple)
    choices['belt_vertical_half_nm'] = half
    choices['belt_offset_nm'] = number('belt_offset_nm', float(pdc.DEFAULTS['belt_offset_nm']))
    # The far-head repair's trigger distance, in nm; 0 turns the repair off. Forwarded to the same placement a run
    # uses, so the picture and the run retry the same heads.
    choices['belt_outlier_distance_nm'] = number(
        'belt_outlier_distance_nm', float(pdc.DEFAULTS['belt_outlier_distance_nm']))
    # The cell shape is a choice, not a number: read the form's spelling, else the adapter's own default, and refuse
    # an unknown value here so the preview and the queued run answer with the same sentence.
    shape = (source.args.get('box_shape') or '').strip() or pdc.DEFAULTS['box_shape']
    if shape not in pdc.CHOICE_SPECS['box_shape'][1]:
        raise ValueError('the pdc box shape must be one of ' + ', '.join(pdc.CHOICE_SPECS['box_shape'][1])
                         + f', not {shape!r}')
    choices['box_shape'] = shape
    return choices


def preview_cache_root():
    """Where a preview keeps its coarse-grained protein: the workspace's own scratch area.

    Not a run's directory, and nothing any stage reads: the preview derives its own frame and keeps only the
    coarse-grained protein, so its cache can never be mistaken for a run's input. `Paths` always resolves a workspace
    (the
    configured one, or the repository's own directory), so the missing case is a refusal rather than a fallback to
    somewhere a preview has no business writing.
    """
    from detergent_pdc.execution import pdc_preview

    workspace = paths.current().workspace
    if workspace is None:
        abort(500, 'this workspace has nowhere writable to keep a coarse-grained protein')
    return Path(workspace) / pdc_preview.CACHE_DIRECTORY


@blueprint.get('/api/pdc/preview/protein')
def pdc_preview_protein():
    """The all-atom protein the preview's frame was coarse-grained from, for the card's ribbon.

    The other half of the picture the placement route answers with: `basis['protein_structure']` names a cache entry
    and this URL, and this serves the structure inside it -- the file martinize2 was handed, unchanged, because it is
    already in the frame the beads were written in. The client is told the URL rather than building one, so the two
    halves of the answer cannot spell the same file differently.

    `key` is a cache entry's name and nothing else: `pdc_preview.CACHE_KEY_PATTERN` is hex of the key's own length,
    which is also what keeps a key from naming a path outside the cache root -- there is no separator to escape
    with. Anything that is not one is a **400** (a malformed request, the spelling the routes beside it use), and a
    well-formed key the cache does not hold is a **404** that names it: a preview whose entry was removed is a
    missing file, not a bad question. Nothing here writes, and nothing here is a run's input.
    """
    from detergent_pdc.execution import pdc_preview

    key = (request.args.get('key') or '').strip()
    if not pdc_preview.CACHE_KEY_PATTERN.fullmatch(key):
        return jsonify({'error': f'key must be a preview cache entry name ({pdc_preview.CACHE_KEY_LENGTH} hex '
                                 f'characters), not {key!r}'}), 400
    structure = pdc_preview.protein_structure_path(preview_cache_root() / key)
    if structure is None:
        abort(404, f'the preview cache holds no all-atom protein for {key}: derive the preview again, and the entry '
                   f'it builds will hold the structure its beads came from')
    return Response(structure.read_text(errors='replace'), mimetype='text/plain')


@blueprint.get('/api/pdc/preview/placement')
def pdc_preview_placement():
    """The frame these inputs would build, derived from the build's own placement step and nothing else.

    A GET, because it is a derived read-only answer about the inputs -- the same shape as
    `GET /api/pdc/proteins/<entry>/encapsulation` beside it. The picture is `structures.system_pdb`'s own output: one
    residue per molecule, the mapping's beads, the model's own bonds as `CONECT` records, and -- for the initial cell
    a run starts from -- the protein (and its ribbon), the detergents' full bodies and `basis.box_nm` drawing the
    unit cell. No water and no ions are drawn: the run's solvation is the first equilibration leg's, and drawing it
    here cost seconds and hid the belt (user's decision, 2026-11-23).

    **A refusal is an answer, not a bad request.** A template the builder's validator refuses, and a placement that
    fails the clearance gate, come back as `200` with `valid: false` and the builder's own sentences. A placement that
    still produced centres also carries its dry frame and `basis.problems` (the red marks the card draws); a refusal
    with nothing to draw -- no centres, a template, a preparation, a model -- carries no `pdb`. The panel renders the
    sentences instead of inventing a message. A *malformed* request (an unknown protein, a chain
    the file does not name, a seed that is not a whole number, a template that is not a file) is a 400 with `{error}`,
    exactly as `pdc_encapsulation` refuses.

    Nothing a run reads is written and no run is created: the only thing this route leaves on disk is a
    coarse-grained protein under the workspace's preview cache (see `execution/pdc_preview.py`), which no stage reads.
    `basis['protein_structure']` names that entry and `pdc_preview_protein` beside it, so the card can draw the
    all-atom structure the beads were coarse-grained from under them -- and it names neither for a build with no
    protein.
    """
    from dashboard.execution import tools
    from detergent_pdc.execution import pdc_preview
    from detergent_pdc.execution.adapters import pdc_preparation

    root = coordinator().ROOT
    try:
        choices = preview_choices(request)
        protein = None
        entry = (request.args.get('protein') or '').strip()
        if entry:
            # The catalogue's own spelling of the entry, so a caller naming it by id, by path or by stem gets the one
            # structure it means -- and an entry the catalogue does not hold is a 404 that says so.
            protein = catalogue_protein(root, entry)['path']
        template = (request.args.get('template') or '').strip()
        if not template:
            raise ValueError('template is required: the preview places the detergent the template names')
        conformation_library = requested_conformations(request)
        answer = pdc_preview.preview(
            project_root=root, cache_root=preview_cache_root(),
            template=template, protein=protein, chains=choices['protein_chains'],
            mapping=(request.args.get('mapping_candidate') or '').strip() or None,
            molecule_id=(request.args.get('molecule_id') or '').strip() or None,
            aggregation_number=choices['aggregation_number'], placement_mode=choices['placement_mode'],
            seed=choices['seed'], box_margin_nm=choices['box_margin_nm'], initial_z_nm=choices['initial_z_nm'],
            initial_x_nm=choices['initial_x_nm'], initial_y_nm=choices['initial_y_nm'],
            radius_nm=choices['radius_nm'], water_thickness_nm=choices['water_thickness_nm'],
            placement_margin_nm=choices['placement_margin_nm'],
            box_shape=choices['box_shape'],
            belt_gap_nm=choices['belt_gap_nm'],
            min_body_gap_nm=choices['min_body_gap_nm'], belt_axial_window_nm=choices['belt_axial_window_nm'],
            belt_vertical_spread=choices['belt_vertical_spread'],
            belt_vertical_half_nm=choices['belt_vertical_half_nm'],
            belt_offset_nm=choices['belt_offset_nm'],
            far_radial_nm=choices['belt_outlier_distance_nm'],
            prepare_protein=choices['prepare_protein'],
            # The detergent's bodies this derive would stamp, when the form names a library; the preview resolves
            # and matches it against the mapping's own model, and reports the resolved key rather than coordinates.
            conformation_library=conformation_library, workspace=paths.current().workspace,
            # The preparer the optional Prepare step runs, resolved where every other tool is: the route resolves it
            # and the service reports the refusal its absence produces, with the tool named.
            prepare_executable=tools.tool_path(pdc_preparation.TOOL),
            # The tool the build shells out to, resolved where every other tool is: a declaration that cannot be
            # honoured resolves to nothing rather than to a substitute, and the refusal then names what is missing.
            executable=tools.tool_path('martinize2'))
    except ValueError as error:
        return jsonify({'error': str(error)}), 400
    return jsonify(answer)


