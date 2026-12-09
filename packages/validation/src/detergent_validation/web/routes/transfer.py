"""The water-octanol transfer panel's two endpoints: what can be simulated, and launching one run.

The catalogue is the same reader the launch and the run's own `prepare` use (`transfer.describe`), so a model the
panel offers is one the run can build, and the reason a model is missing is the reason it would be refused. The
list is filtered to `detergents.json`: a sugar's transfer free energy is a different measurement, made by the
carbohydrate validation, and offering it here would be offering a run whose result nobody asked for.

**Launching refuses before anything is created.** The payload is normalized by the run type, the model is read and
its frame verified, the box is measured against the molecule, and the run type's admission rule runs -- so a
half-valid request leaves no row behind.
"""
import json
import re
from pathlib import Path

from dashboard.execution import protocol
from dashboard.execution.coordination import admission
from dashboard.models.bonded import parameterization as parameterizations
from dashboard.models.molecules import detergent_registry
from dashboard.web.routes.common import coordinator, json_object
from detergent_validation.execution.adapters import transfer
from flask import Blueprint, abort, jsonify, request

blueprint = Blueprint('transfer', __name__)


def _adapter():
    return protocol.adapter_for('transfer')


def _folded(value):
    return re.sub(r'[^A-Za-z0-9]', '', str(value)).lower()


def registry_code(molecule_id, root):
    """The registry code a molecule id matches, or None.

    The registry's abbreviations and the `molecules/` folder names disagree about punctuation for one detergent --
    the registry files it under `OG-NG` and the folder is `OGNG` -- so the match ignores case and punctuation. It is
    only ever used to answer "is this a known detergent", never to address a file.
    """
    codes = detergent_registry.codes(root)
    if molecule_id in codes:
        return molecule_id
    for code in codes:
        if _folded(code) == _folded(molecule_id):
            return code
    return None


def molecule_id(description, runs_root, root):
    """The catalogue id of the molecule this model belongs to, or None when it is not a detergent.

    The topology's residue is usually the molecule id, but not always: `detergents.json` files OGNG under the code
    `OG-NG`, while its `molecules/` folder -- and so its run `molecule_id` -- is `OGNG`. The AA reference run the
    revision was fitted against records the id, so it is read when the residue alone does not answer.
    """
    candidates = [description['moleculetype']]
    run_id = (description.get('aa_reference') or {}).get('run_id')
    if run_id:
        manifest = Path(runs_root) / str(run_id) / 'manifest.json'
        if manifest.is_file():
            try:
                candidates.append(json.loads(manifest.read_text()).get('molecule_id'))
            except (OSError, ValueError):
                pass
    for candidate in candidates:
        if candidate and registry_code(candidate, root):
            return candidate
    return None


def _catalogue_model(record, root, runs_root):
    """One saved parameterization as the panel sees it, or None when a transfer run could not use it."""
    name = record.get('name')
    try:
        description = transfer.describe(name)
    except (ValueError, OSError, KeyError):
        return None
    found = molecule_id(description, runs_root, root)
    if found is None:
        return None
    revisions = [{'revision': item.get('revision'), 'created_at': item.get('created_at')}
                 for item in record.get('revisions') or []]
    return {'record': name, 'molecule': found, 'residue': description['moleculetype'],
            'beads': description['beads'],
            'charge': description['charge'], 'revision': description['revision'],
            'revisions': revisions, 'box_nm': description['box_nm'],
            'octanol_molecules': description['octanol_molecules'],
            'nearest_image_nm': description['facts']['nearest_image_nm'],
            'aa_reference': description['aa_reference']}


@blueprint.get('/api/transfer/catalogue')
def catalogue_api():
    """The models this panel may simulate, and the run type's own defaults and bounds."""
    c = coordinator()
    models = []
    skipped = []
    for record in parameterizations.records():
        model = _catalogue_model(record, c.ROOT, c.RUNS)
        if model is not None:
            models.append(model)
        else:
            skipped.append(record.get('name'))
    adapter = _adapter()
    return jsonify({'models': models, 'unavailable': skipped,
                    'defaults': adapter.stage_defaults('standard')['values'],
                    'settings_specs': {key: {'label': value[0], 'min': value[1], 'max': value[2]}
                                       for key, value in adapter.settings_specs().items()},
                    'lambdas': list(transfer.transfer_mdp.LAMBDA_WINDOWS),
                    'solvents': list(transfer.transfer_box.SOLVENTS),
                    'profiles': list(transfer.PROFILES)})


@blueprint.post('/api/transfer/runs')
def launch_api():
    """Normalize, verify, admit, then queue one transfer run."""
    c = coordinator()
    data = json_object() or request.form
    name = str(data.get('parameterization') or '').strip()
    if not name:
        abort(400, 'parameterization is required: the saved model to simulate')
    revision = data.get('revision')
    profile = data.get('profile') or 'standard'
    adapter = _adapter()
    known = {**adapter.settings_specs(), **adapter.choice_specs()}
    requested = {key: data.get(key) for key in known if data.get(key) not in (None, '')}
    if data.get(transfer.LAMBDA_KEY) is not None:
        requested[transfer.LAMBDA_KEY] = data[transfer.LAMBDA_KEY]
    try:
        settings = adapter.normalize_settings(requested, profile)
        description = transfer.describe(name, revision, settings)
        found = molecule_id(description, c.RUNS, c.ROOT)
        code = registry_code(found, c.ROOT) if found else None
        if not code:
            raise ValueError(f"{description['moleculetype']} is not a detergent: {detergent_registry.REGISTRY_FILE} "
                             'files no entry under that name')
        admission.validate_run_type({**settings, 'run_type': 'transfer', 'parameterization': name,
                                     'reference_run_id': data.get('reference_run_id')})
    except ValueError as exc:
        abort(400, str(exc))
    label = (str(data.get('label') or '').strip()
             or f"{found} water\u2013octanol transfer")
    parameterization = {'kind': 'transfer', 'record': description['record'],
                        'revision': description['revision'],
                        'moleculetype': description['moleculetype'],
                        'aa_reference': description['aa_reference']}
    try:
        job = c.create_job(found, 'gromacs', label, profile=profile, settings=settings,
                           run_type='transfer', parameterization=parameterization)
    except (ValueError, OSError) as exc:
        abort(400, str(exc))
    return jsonify({'run_id': job['id'], 'label': job.get('label', ''),
                    'molecule': found, 'revision': description['revision'],
                    'windows': len(settings[transfer.LAMBDA_KEY]) * len(transfer.transfer_box.SOLVENTS)}), 201
