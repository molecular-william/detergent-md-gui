"""The engine's New run preview endpoint: what the single-molecule form would build, without queueing anything.

The route is the trust boundary and the HTTP spelling of the request; the model in
`dashboard.models.new_run_preview` owns the geometry and the answer. A bad query value is a 400 with the model's
sentence; a preview state that has nothing to draw is a 200 with `available: false` and its own message.
"""
import json

from flask import Blueprint, abort, jsonify, request

from ...models import new_run_preview
from .common import coordinator

blueprint = Blueprint('new_run', __name__)


def _parameterization_argument():
    """The CG parameterization, from one JSON query parameter or the same individual fields readiness accepts."""
    raw = request.args.get('parameterization')
    if raw:
        try:
            value = json.loads(raw)
        except ValueError:
            abort(400, 'parameterization must be a JSON object')
        if not isinstance(value, dict):
            abort(400, 'parameterization must be a JSON object')
        if not (value.get('mapping_candidate') or value.get('mapping')):
            name = request.args.get('mapping_candidate') or request.args.get('mapping')
            if name:
                value['mapping_candidate'] = name
        if 'revision' not in value and request.args.get('revision') not in (None, ''):
            try:
                value['revision'] = int(request.args['revision'])
            except ValueError:
                abort(400, f"revision must be an integer, not {request.args['revision']!r}")
        if not value.get('starting_coordinates') and request.args.get('starting_coordinates'):
            value['starting_coordinates'] = request.args['starting_coordinates']
        return value
    kind = request.args.get('parameterization_kind') or request.args.get('kind') or 'revision'
    value = {'kind': kind}
    if kind == 'revision':
        value['mapping_candidate'] = request.args.get('mapping_candidate') or request.args.get('mapping')
        revision = request.args.get('revision')
        if revision in (None, ''):
            value['revision'] = None
        else:
            try:
                value['revision'] = int(revision)
            except ValueError:
                abort(400, f'revision must be an integer, not {revision!r}')
        value['starting_coordinates'] = request.args.get('starting_coordinates') or 'stored'
    elif kind == 'reference':
        value['sugar_entry'] = request.args.get('sugar_entry') or 'SUCR'
    elif kind == 'composition':
        value['composition_id'] = request.args.get('composition_id')
    elif kind == 'imported':
        value['imported_id'] = request.args.get('imported_id')
    return value


@blueprint.get('/api/new-run/preview')
def new_run_preview_api():
    c = coordinator()
    run_type = request.args.get('run_type')
    if run_type not in ('aa_only', 'cg'):
        abort(400, "run_type must be 'aa_only' or 'cg'")
    molecule_id = (request.args.get('molecule_id') or '').strip()
    if not molecule_id:
        abort(400, 'molecule_id is required')
    family = request.args.get('molecule_family') or None
    try:
        if run_type == 'aa_only':
            payload = new_run_preview.aa_preview(
                c.ROOT, molecule_id, family=family,
                box_shape=request.args.get('box_shape'),
                box_nm=request.args.get('box_nm'),
                force_field=request.args.get('force_field'),
                rlist=request.args.get('rlist'),
                rcoulomb=request.args.get('rcoulomb'),
                rvdw=request.args.get('rvdw'))
        else:
            payload = new_run_preview.cg_preview(c.ROOT, molecule_id, _parameterization_argument(),
                                                 family=family)
    except (ValueError, OSError) as exc:
        abort(400, str(exc))
    return jsonify(payload)
