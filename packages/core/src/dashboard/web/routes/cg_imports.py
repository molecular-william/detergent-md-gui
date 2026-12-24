"""Imported CG parameterizations: named ITP + GRO models attached to a molecule in the catalogue.

The route validates the submission's shape and trust boundaries, then lets `cg_imports.create` run the catalogue's
own CG reader and the GROMACS preprocessing check before the record enters the store. Deletion is only called from the
Database panel and refuses while a queued or running run names the model, because a queued run has not staged its
inputs yet.
"""
from flask import Blueprint, abort, jsonify, request

from ...models import cg_imports
from ...models.molecules import aa as aa_molecules
from .common import coordinator
from .molecules import IMPORT_LIMIT, _import_file

blueprint = Blueprint('cg_imports', __name__)


def _identifier(value):
    try:
        return cg_imports._validate_id(value)
    except ValueError as exc:
        abort(400, str(exc))


def _record(identifier):
    try:
        return cg_imports.get(identifier)
    except KeyError:
        abort(404, f'No imported CG model {identifier}')
    except ValueError as exc:
        abort(400, str(exc))


def _busy_runs(identifier):
    """The queued or running runs whose recorded parameterization names this imported model."""
    busy = []
    for job in coordinator().database().all():
        if job.get('status') not in ('queued', 'running'):
            continue
        block = job.get('parameterization')
        if isinstance(block, dict) and block.get('kind') == 'imported' \
                and block.get('imported_id') == identifier:
            busy.append(job.get('id'))
            continue
        # Osmotic series record the imported model in their settings rather than in a parameterization block.
        if (job.get('settings') or {}).get('imported_id') == identifier:
            busy.append(job.get('id'))
    return busy


@blueprint.get('/api/cg-imports')
def list_cg_imports():
    molecule_id = request.args.get('molecule_id')
    family = request.args.get('molecule_family') or None
    if molecule_id is not None:
        try:
            molecule_id = aa_molecules.validate_id(molecule_id)
        except ValueError as exc:
            abort(400, str(exc))
    if family is not None:
        try:
            family = aa_molecules.validate_family(family)
        except ValueError as exc:
            abort(400, str(exc))
    return jsonify(models=cg_imports.records(molecule_id=molecule_id, family=family))


@blueprint.get('/api/cg-imports/<identifier>')
def one_cg_import(identifier):
    return jsonify(record=_record(_identifier(identifier)))


@blueprint.post('/api/cg-imports')
def import_cg():
    """Store one molecule's ITP + GRO pair under a new named CG model; refused without writing on invalid files."""
    request.max_content_length = 5 * IMPORT_LIMIT
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        abort(400, 'Expected a JSON object describing the CG model to import')
    try:
        molecule_id = aa_molecules.validate_id(payload.get('molecule_id'))
        family = aa_molecules.validate_family(payload.get('molecule_family') or payload.get('family'))
        topology_name, topology_text, _topology_bytes = _import_file(
            payload.get('topology'), field='topology', suffixes=('.itp', '.top'))
        coordinates_name, coordinates_text, _coordinates_bytes = _import_file(
            payload.get('coordinates'), field='coordinates', suffixes=('.gro',))
    except ValueError as exc:
        abort(400, str(exc))
    try:
        record = cg_imports.create(
            molecule_id=molecule_id, name=payload.get('name'), source=payload.get('source'),
            topology_name=topology_name, topology_text=topology_text,
            coordinates_name=coordinates_name, coordinates_text=coordinates_text,
            molecule_root=coordinator().ROOT / 'molecules', family=family)
    except cg_imports.DuplicateName as exc:
        abort(409, str(exc))
    except ValueError as exc:
        abort(400, str(exc))
    return jsonify(record=record), 201


@blueprint.delete('/api/cg-imports/<identifier>')
def delete_cg_import(identifier):
    """Delete one imported model after an explicit confirmation and while no queued/running run consumes it."""
    _record(_identifier(identifier))
    body = request.get_json(silent=True) or {}
    if not isinstance(body, dict) or body.get('confirm') is not True:
        abort(400, 'Deleting an imported CG model requires {"confirm": true}')
    busy = _busy_runs(identifier)
    if busy:
        abort(409, f'Imported CG model {identifier} is used by run {", ".join(str(item) for item in busy)}; '
                   'cancel it before deleting the model')
    try:
        record = cg_imports.delete(identifier)
    except KeyError:
        abort(404, f'No imported CG model {identifier}')
    except (OSError, ValueError) as exc:
        abort(409, str(exc))
    return jsonify(deleted=True, record=record)
