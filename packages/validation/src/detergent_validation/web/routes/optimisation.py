"""Optimisation: the read-only rounds a parameterization has been tested in.

The panel already has the revision terms and the saved mapping through the parameterization routes.
This route answers the other half: which CG revision runs consumed which revision, and what the
already-published distribution analyses say term by term. It runs no analysis and starts no job.
"""
from __future__ import annotations

from dashboard.models.bonded import parameterization
from dashboard.web.routes.analyses import newest_published
from dashboard.web.routes.common import coordinator
from detergent_validation.analysis.runs import ff_interactions
from detergent_validation.models import optimisation as rounds_model
from flask import Blueprint, abort, jsonify

blueprint = Blueprint('validation_optimisation', __name__)

ANALYSIS_ARTIFACTS = {
    'mapping-consistency': ('analysis/mapping_consistency.json', False),
    'ff-interactions': (ff_interactions.RECORD, True),
    'dihedral-fit': ('dihedral-fit.json', True),
}


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _published(c, job, kind):
    """The newest published record of `kind`, or None when there is none to read.

    `mapping-consistency` uses the same no-fall-through choice as the Run view's reader: an attempt that
    names a missing artifact is not a published comparison. The other two fall through to an older
    published attempt, as their own Run view readers do.
    """
    artifact, fall_through = ANALYSIS_ARTIFACTS[kind]
    found = newest_published(c, job, kind, artifact, fall_through=fall_through)
    if not found or not isinstance(found[1], dict):
        return None
    return found[1]


def _latest_task(job, kind):
    tasks = [task for task in (job.get('analyses') or [])
             if isinstance(task, dict) and task.get('kind') == kind]
    if not tasks:
        return None
    return max(tasks, key=lambda task: (task.get('created_at') or '', task.get('id') or ''))


def _analysis_state(job, kind, published):
    """A state the panel can act on: `published`, or the newest task's status, or `absent`."""
    if published is not None:
        return 'published'
    task = _latest_task(job, kind)
    return str(task.get('status') or 'absent') if task else 'absent'


def _run_entry(c, job, manifest, revision):
    published = {kind: _published(c, job, kind) for kind in ANALYSIS_ARTIFACTS}
    terms = rounds_model.comparison_terms(
        revision,
        mapping_consistency=published['mapping-consistency'],
        ff_interactions=published['ff-interactions'],
        dihedral_fit=published['dihedral-fit'])
    settings = job.get('settings') if isinstance(job.get('settings'), dict) else manifest.get('settings')
    settings = settings if isinstance(settings, dict) else {}
    production_ps = _number(settings.get('cg_production_ps'))
    return {
        'id': job.get('id'),
        'label': job.get('label'),
        'status': job.get('status'),
        'stage': job.get('stage'),
        'created': job.get('created'),
        'started_at': job.get('started_at'),
        'ended_at': job.get('ended_at'),
        'production_ns': production_ps / 1000.0 if production_ps is not None else None,
        'temperature_k': _number(settings.get('temperature_k')),
        'settings': settings,
        'analysis_states': {kind: _analysis_state(job, kind, published[kind]) for kind in ANALYSIS_ARTIFACTS},
        'summary': rounds_model.summary(terms),
        'terms': terms,
    }


@blueprint.get('/api/parameterization/optimisation/<identifier>')
def parameterization_optimisation(identifier):
    """The revisions of one parameterization and the CG verification runs that consumed them."""
    c = coordinator()
    try:
        record = parameterization.one(identifier)
    except ValueError as exc:
        abort(400, str(exc))
    revisions = record.get('revisions') or []
    if not revisions:
        abort(404, f'No parameterization record named {identifier!r} has revisions')
    name = record.get('name') or identifier
    current = (record.get('current') or {}).get('revision') if isinstance(record.get('current'), dict) else None

    grouped = {}
    for job in c.database().all():
        try:
            manifest = c.manifest_data(job)
        except Exception:
            # A record with no readable run directory cannot be a verification run; the row itself stays
            # readable through the Runs panel and its diagnostics.
            continue
        identified = rounds_model.run_revision(job, manifest)
        if identified is None:
            continue
        mapping, revision_number = identified
        if mapping != name:
            continue
        grouped.setdefault(revision_number, []).append((job, manifest))

    answer = []
    for item in revisions:
        if not isinstance(item, dict):
            continue
        number = item.get('revision')
        runs = [_run_entry(c, job, manifest, item) for job, manifest in grouped.get(number, [])]
        runs.sort(key=lambda run: (run.get('started_at') or run.get('created') or '', run.get('id') or ''),
                  reverse=True)
        engine = item.get('engine')
        answer.append({
            'revision': number,
            'engine': engine,
            'engine_label': parameterization.ENGINE_LABELS.get(engine, engine or 'Unknown source'),
            'created_at': item.get('created_at'),
            'current': number == current,
            'is_initial': engine == parameterization.INITIAL_SOURCE,
            'is_fit': engine in parameterization.ENGINES,
            'is_manual': engine == parameterization.MANUAL_SOURCE,
            'base_revision': item.get('base_revision'),
            'runs': runs,
        })
    answer.sort(key=lambda item: item.get('revision') or 0, reverse=True)
    return jsonify(parameterization=name, current=current, revisions=answer)
