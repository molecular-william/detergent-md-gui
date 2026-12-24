"""HTTP-only request helpers shared by every route module.

Coordinator lookup, pagination, JSON body parsing, and the molecule-context
protocol live here: every route module derives the caller's context through the
same two functions, so a schema-3 payload is rejected the same way wherever it
arrives.
"""
from flask import abort, current_app, jsonify, request

from ...execution.coordination import errors
from ...models.mappings import context as mapping_context

# The lifecycle names a failure; the status code is decided here, once. These are the
# codes the surface returned before the failures were named, so the browser's
# stale-source branch and the API tests keep working unchanged.
STATUS_CODES = {
    errors.InvalidRequest: 400,
    errors.InvalidRunId: 404,
    errors.RunNotFound: 404,
    errors.RunBusy: 409,
    errors.RunConflict: 409,
    errors.CapacityFull: 409,
    errors.DependencyRetained: 409,
    errors.SourceUnavailable: 409,
}


def register_error_handlers(app):
    """Answer a domain failure with its status code, wherever it was raised."""
    def handler(error, status):
        return jsonify(error=str(error)), status

    for error, status in STATUS_CODES.items():
        app.register_error_handler(error, lambda error, _status=status: handler(error, _status))


def coordinator():
    return current_app.extensions["dashboard_coordinator"]


def _message(error):
    """A failure's own sentence, without the repr quotes a `KeyError` carries into `str`."""
    return error.args[0] if error.args and isinstance(error.args[0], str) else str(error)


def pagination():
    try:
        page = int(request.args.get('page', 1)); limit = int(request.args.get('limit', 20))
        if page < 1 or not 1 <= limit <= 100: raise ValueError()
    except ValueError: abort(400, 'Page must be positive; limit must be 1–100')
    return page, limit


def json_object(*, optional=False):
    """Return the request body as an object, or abort 400.

    ``optional`` keeps a route that used to tolerate a missing or malformed body: it gets an
    empty object instead of an abort, which is what the `request.get_json() or {}` it
    replaces did.
    """
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        if optional:
            return {}
        abort(400, 'Expected an object')
    return payload


def payload_context(payload, *, require_molecule=False):
    """Resolve and validate the molecule context embedded in a schema-3 payload.

    Returns None when the payload carries no molecule binding. Aborts 400 when
    a schema-3 payload omits molecule_id, when a required molecule_id is not a
    string, or when the context cannot be read. Aborts 409 when the caller's
    snapshot does not match the current source files.
    """
    if payload.get('schema_version') == 3 and not payload.get('molecule_id'):
        abort(400, 'schema 3 mappings require molecule_id')
    if require_molecule and not isinstance(payload.get('molecule_id'), str):
        abort(400, 'molecule_id is required')
    if not payload.get('molecule_id'):
        return None
    try:
        family = ((payload.get('molecule_snapshot') or {}).get('family')
                  or payload.get('molecule_family'))
        context = mapping_context.build_context(coordinator().ROOT / 'molecules', payload['molecule_id'],
                                                family=family)
    except (OSError, ValueError) as exc:
        abort(400, str(exc))
    if payload.get('molecule_snapshot') != context['snapshot']:
        abort(409, 'Molecule sources changed; reload the mapping workspace')
    return context


def query_context(molecule_id, family=None):
    """Resolve a read-only molecule context from query parameters, or None."""
    if not molecule_id:
        return None
    try:
        return mapping_context.build_context(coordinator().ROOT / 'molecules', molecule_id, family)
    except (OSError, ValueError) as exc:
        abort(400, str(exc))
