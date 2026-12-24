"""The water-octanol transfer panel's two endpoints: what can be simulated, and launching one run.

The catalogue is the same reader the launch and the run's own `prepare` use (`transfer.describe`), so a model the
panel offers is one the run can build, and the reason a model is missing is the reason it would be refused. Every
saved parameterization the run can build is offered under **Own Parameterizations**; the **M3 Sugars**, **M3 Lipids**
and **M3 Small Molecules** classes offer every entry of their published references from `transfer_references`. A
saved model's molecule id is shown when the workspace recognises it, and its own parameterization name stands in
when it does not; a reference is shown by its published entry id.

**Launching refuses before anything is created.** The payload is normalized by the run type, the model or reference
entry is read and its frame verified or built, the box is measured against the molecule, and the run type's
admission rule runs -- so a half-valid request leaves no row behind.
"""
import json
import re
from pathlib import Path

from dashboard.execution import devices, protocol
from dashboard.execution.coordination import admission
from dashboard.models.bonded import parameterization as parameterizations
from dashboard.models.molecules import detergent_registry
from dashboard.web.routes.common import coordinator, json_object
from detergent_validation.execution.adapters import transfer, transfer_references
from flask import Blueprint, abort, jsonify, request

blueprint = Blueprint('transfer', __name__)


def _adapter():
    return protocol.adapter_for('transfer')


def _folded(value):
    return re.sub(r'[^A-Za-z0-9]', '', str(value)).lower()


def known_molecule(molecule_id, root):
    """The known molecule a molecule id matches, or None.

    A molecule is known when `detergents.json` files it under an abbreviation or when `molecules/` has a folder of
    its own -- the second is what lets a sugar or another non-detergent molecule be simulated too. A registry
    abbreviation and a folder name can still be spelled differently -- case, or `-` against nothing, the way
    `(OG-NG / C7-NG / OGNG)` covers one folder -- so the match returns the registry code or folder name and ignores
    case and punctuation. It is only ever used to answer "is this a known molecule", never to address a file.
    """
    if not molecule_id:
        return None
    codes = detergent_registry.codes(root)
    from dashboard.models.molecules import aa as aa_molecules
    folders = Path(root) / 'molecules'
    names = []
    if folders.is_dir() and not folders.is_symlink():
        for family in aa_molecules.FAMILIES:
            family_dir = folders / family
            if family_dir.is_symlink() or not family_dir.is_dir():
                continue
            for path in family_dir.iterdir():
                if path.is_dir() and not path.is_symlink() \
                        and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', path.name):
                    names.append(path.name)
    if molecule_id in codes or molecule_id in names:
        return molecule_id
    folded = _folded(molecule_id)
    for code in codes:
        if _folded(code) == folded:
            return code
    for name in names:
        if _folded(name) == folded:
            return name
    return None


def molecule_id(description, runs_root, root):
    """The catalogue id of the molecule this model belongs to, or None when no known molecule answers.

    The topology's residue is usually the molecule id, but not always: a residue can be a generic name (`LIG1`), or
    an abbreviation the registry files under a different spelling. The AA reference run the revision was fitted
    against records the id, so it is read when the residue alone does not answer. Detergents and non-detergents are
    resolved the same way; `known_molecule` decides whether the answer names one this workspace knows.
    """
    candidates = [description.get('molecule_id'), description['moleculetype']]
    run_id = (description.get('aa_reference') or {}).get('run_id')
    if run_id:
        manifest = Path(runs_root) / str(run_id) / 'manifest.json'
        if manifest.is_file():
            try:
                candidates.append(json.loads(manifest.read_text()).get('molecule_id'))
            except (OSError, ValueError):
                pass
    for candidate in candidates:
        found = known_molecule(candidate, root)
        if found:
            return found
    return None


def model_molecule(description, runs_root, root):
    """The molecule a model shows as: its resolved id, or its own parameterization name when unresolved."""
    return molecule_id(description, runs_root, root) or description['record']


def _catalogue_model(record, root, runs_root):
    """One saved parameterization as the panel sees it, or None when no revision can build a transfer run.

    Every revision the run can build is offered, not only the current one: a newly saved initial revision has no
    stored starting frame, and the stored frame of an older revision is still a valid start. The current revision is
    chosen when it is buildable, otherwise the newest buildable one.
    """
    name = record.get('name')
    current = record.get('current')
    current_revision = current.get('revision') if isinstance(current, dict) else current
    usable = []
    for item in record.get('revisions') or []:
        number = item.get('revision')
        if number is None:
            continue
        try:
            description = transfer.describe(name, number)
        except (ValueError, OSError, KeyError):
            continue
        usable.append((number, item, description))
    if not usable:
        return None
    usable.sort(key=lambda entry: entry[0])
    chosen = next((entry for entry in usable if entry[0] == current_revision), usable[-1])
    description = chosen[2]
    found = model_molecule(description, runs_root, root)
    revisions = [{'revision': number, 'created_at': item.get('created_at'),
                  'current': number == current_revision} for number, item, _ in usable]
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
    found = devices.detect() if devices.present() else []
    return jsonify({'models': models, 'unavailable': skipped,
                    'classes': transfer.published_classes(c.ROOT),
                    'defaults': adapter.stage_defaults('standard')['values'],
                    'settings_specs': {key: {'label': value[0], 'min': value[1], 'max': value[2]}
                                       for key, value in adapter.settings_specs().items()},
                    'lambdas': list(transfer.transfer_mdp.LAMBDA_WINDOWS),
                    'solvents': list(transfer.transfer_box.SOLVENTS),
                    'profiles': list(transfer.PROFILES),
                    'gpus': [{'index': device['index'], 'name': device.get('name')} for device in found],
                    'default_gpus': [device['index'] for device in found]})


@blueprint.post('/api/transfer/runs')
def launch_api():
    """Normalize, verify, admit, then queue one transfer run."""
    c = coordinator()
    data = json_object() or request.form
    molecule_class = str(data.get('molecule_class') or 'own').strip()
    if molecule_class not in transfer_references.CLASS_LABELS:
        abort(400, 'unknown molecule class; expected one of '
                   + ', '.join(transfer_references.CLASS_LABELS))
    name = str(data.get('parameterization') or '').strip()
    if not name:
        abort(400, 'parameterization is required: the saved model or published reference to simulate')
    revision = data.get('revision')
    if molecule_class in transfer_references.READ_ONLY_CLASSES and revision not in (None, ''):
        abort(400, 'A published reference parameterization or imported CG model has one read-only form; '
                   'send no revision')
    profile = data.get('profile') or 'standard'
    adapter = _adapter()
    known = {**adapter.settings_specs(), **adapter.choice_specs()}
    requested = {key: data.get(key) for key in known if data.get(key) not in (None, '')}
    # The lambda list and the GPU pool are lists, so neither is a scalar/choice setting the loop above can carry.
    if data.get(transfer.LAMBDA_KEY) is not None:
        requested[transfer.LAMBDA_KEY] = data[transfer.LAMBDA_KEY]
    if data.get('mdrun_gpus') not in (None, ''):
        requested['mdrun_gpus'] = data.get('mdrun_gpus')
    try:
        settings = adapter.normalize_settings(requested, profile)
        description = transfer.describe(name, revision, settings, molecule_class=molecule_class,
                                        project_root=c.ROOT)
        found = model_molecule(description, c.RUNS, c.ROOT)
        admission.validate_run_type({**settings, 'run_type': 'transfer', 'parameterization': name,
                                     'reference_run_id': data.get('reference_run_id')})
    except ValueError as exc:
        abort(400, str(exc))
    label = (str(data.get('label') or '').strip()
             or f"{found} water\u2013octanol transfer")
    if description.get('imported'):
        imported = description['imported']
        parameterization = {'kind': 'imported', 'imported_id': imported['imported_id'],
                            'name': imported['name'], 'molecule_id': imported['molecule_id'],
                            'molecule_class': transfer_references.IMPORTED_CLASS,
                            'record': description['record'], 'revision': None,
                            'moleculetype': description['moleculetype'],
                            'aa_reference': description['aa_reference'],
                            'topology_sha256': description['topology_sha256'],
                            'coordinates_sha256': description['coordinates_sha256'],
                            'files': dict(imported.get('files') or {})}
    else:
        parameterization = {'kind': 'transfer', 'record': description['record'],
                            'revision': description['revision'],
                            'moleculetype': description['moleculetype'],
                            'aa_reference': description['aa_reference']}
        if description.get('reference'):
            parameterization.update({
                'molecule_class': description['reference']['molecule_class'],
                'reference': description['reference']['entry'],
                'reference_source': description['reference']['source'],
                'reference_source_sha256': description['reference']['source_sha256'],
            })
    try:
        job = c.create_job(found, 'gromacs', label, profile=profile, settings=settings,
                           run_type='transfer', parameterization=parameterization)
    except (ValueError, OSError) as exc:
        abort(400, str(exc))
    return jsonify({'run_id': job['id'], 'label': job.get('label', ''),
                    'molecule': found, 'revision': description['revision'],
                    'molecule_class': molecule_class,
                    'imported_id': imported['imported_id'] if description.get('imported') else None,
                    'windows': len(settings[transfer.LAMBDA_KEY]) * len(transfer.transfer_box.SOLVENTS)}), 201
