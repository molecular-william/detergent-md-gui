"""The water-to-octanol transfer run: one saved parameterization, two solvent boxes, N lambda windows.

The run consumes a **saved parameterization revision** and nothing else: its topology and its stored starting frame
are copied into the run's own `inputs/` (hashed, so a later re-fit cannot move a prepared run's start), and one
solute molecule is placed in a box of water and in a box of octanol. Each box is minimized fully coupled, then every
window of the run's lambda list is equilibrated and sampled at its own state. The analysis averages the windows into
a decoupling work per solvent and reports the transfer free energy; this adapter produces the windows.

What it deliberately does not do: fit anything, read an AA reference again, add salt, or decouple a charged model. A
model with any nonzero bead charge is refused here, because the protocol's path switches off van der Waals and
Coulomb together and a charged (even zwitterionic) model needs a counterion and a finite-size correction.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from dashboard import martini3
from dashboard.execution import devices, protocol, tools
from dashboard.execution import settings as setting_rules
from dashboard.execution.environment import recorded_environment
from dashboard.execution.stages import Stage, stage_tables
from dashboard.models.bonded import parameterization as parameterizations

from . import transfer_box, transfer_mdp

VERSION = 'transfer-v1'
PROFILES = ('standard', 'draft-smoke')
SIMULATION_SCRIPT = 'dashboard/execution/scripts/transfer_simulation.sh'
WINDOWS_MODULE = 'dashboard/execution/scripts/transfer_windows.py'

#: One stage, and it is both solvents and every window. The windows, not the stages, carry the checkpoints: a window
#: that finished is skipped when the stage is entered again, and one that died resumes from its own `-cpi`.
STAGE_DEFS = (
    Stage('Transfer windows', '01_simulate/run.sh',
          ('../../inputs/plan.json', '../../inputs/solute.itp', '../../inputs/solute.gro',
           '../../inputs/octanol.gro', '../../inputs/min.mdp',
           '../../inputs/windows/*/w*/eq.mdp', '../../inputs/windows/*/w*/prod.mdp'),
          ('water/min.gro', 'water/w*/prod.gro', 'water/w*/prod.xvg',
           'octanol/min.gro', 'octanol/w*/prod.gro', 'octanol/w*/prod.xvg'),
          script=SIMULATION_SCRIPT, resumes_in_place=True),
)
STAGES, REQUIRED_INPUTS, REQUIRED_OUTPUTS = stage_tables(STAGE_DEFS)

DEFAULTS = dict(transfer_temperature_k=300.0,
                transfer_production_ps=transfer_mdp.DEFAULT_PRODUCTION_PS,
                transfer_equilibration_ps=transfer_mdp.DEFAULT_EQUILIBRATION_PS,
                transfer_box_nm=transfer_box.BOX_EDGE_NM,
                mdrun_ntomp=8, mdrun_ranks=1, mdrun_gpu=0, mdrun_cpt=10)
SETTING_SPECS = {
    'transfer_temperature_k': ('Temperature (NpT)', 200, 400),
    'transfer_production_ps': ('Production per window', 1, 2000000),
    'transfer_equilibration_ps': ('Equilibration per window', 0.1, 100000),
    'transfer_box_nm': ('Box edge', 4, 20),
    'mdrun_ntomp': ('mdrun OpenMP threads per rank', 1, 72),
    'mdrun_ranks': ('mdrun MPI ranks', 1, 72),
    'mdrun_gpu': ('mdrun GPU device', 0, 64),
    'mdrun_cpt': ('Checkpoint interval (minutes)', 1, 100000),
}
CHOICE_SPECS = {}
#: The lambda list is a list, so -- like the osmotic series' concentrations -- it is neither a bounded scalar nor one
#: of an enumerated set, and the form sends it under its own key.
LAMBDA_KEY = 'transfer_lambdas'


def stage_defaults(profile='standard'):
    if profile not in PROFILES:
        raise ValueError(f'unknown transfer profile: {profile}')
    values = dict(DEFAULTS)
    if profile != 'standard':
        values.update(transfer_production_ps=1000.0, transfer_equilibration_ps=50.0)
    return {'values': values, 'sources': {'transfer': VERSION}, 'profile': profile}


def normalize_settings(settings=None, profile='standard'):
    if settings is not None and not isinstance(settings, dict):
        raise ValueError('transfer settings must be an object')
    requested = dict(settings or {})
    requested_lambdas = requested.pop(LAMBDA_KEY, None)
    result = setting_rules.normalize(
        requested, stage_defaults(profile)['values'], specs=SETTING_SPECS, choices=CHOICE_SPECS,
        unknown_prefix='Unknown transfer setting: ', choice_text=True)
    result[LAMBDA_KEY] = list(transfer_mdp.validate_lambdas(
        transfer_mdp.LAMBDA_WINDOWS if requested_lambdas is None else requested_lambdas))
    setting_rules.coerce_integers(result, {'mdrun_gpu': 'mdrun_gpu must be a whole device index',
                                           'mdrun_cpt': 'mdrun_cpt must be a whole number of minutes'})
    for key in ('mdrun_ntomp', 'mdrun_ranks'):
        result[key] = int(result[key])
    # A duration that is not a whole number of steps, or a box too small for the molecule, is refused before a job
    # exists: the window MDPs cannot express either, and a run that discovered it mid-stage would have spent a GPU.
    transfer_mdp.window_values(moleculetype='MOL', lambdas=result[LAMBDA_KEY], window=result[LAMBDA_KEY][0],
                               temperature=result['transfer_temperature_k'],
                               production_ps=result['transfer_production_ps'],
                               equilibration_ps=result['transfer_equilibration_ps'])
    return result


def requested(metadata):
    """The model and revision a job names, from either spelling a caller may use.

    A prepared job's record carries `parameterization` as the block this run wrote (`{record, revision, ...}`); the
    panel's request carries the same two as a name and a number. Both are read here so the readiness answer and
    `prepare` see one shape.
    """
    block = (metadata or {}).get('parameterization')
    if isinstance(block, dict):
        return str(block.get('record') or block.get('name') or '').strip(), block.get('revision')
    return str(block or '').strip(), (metadata or {}).get('revision')


def _record(identifier):
    """The parameterization record a name addresses, or a refusal naming the name."""
    identifier = str(identifier or '').strip()
    if not identifier:
        raise ValueError('parameterization is required: a transfer run consumes one saved model')
    record = parameterizations.one(identifier)
    if not record.get('revisions'):
        raise ValueError(f'{identifier} has no parameterization revision to simulate')
    return record


def revision_of(record, revision=None):
    """The revision a run consumes: the named one, or the record's current one."""
    revisions = record.get('revisions') or []
    if revision is not None:
        try:
            wanted = int(revision)
        except (TypeError, ValueError):
            raise ValueError(f'revision must be a whole number, not {revision!r}') from None
        chosen = next((item for item in revisions if item.get('revision') == wanted), None)
        if chosen is None:
            raise ValueError(f'{record.get("name")} has no revision {wanted}')
        return chosen
    current = record.get('current')
    chosen = next((item for item in revisions if item.get('revision') == current), None)
    return chosen or revisions[-1]


def coordinates_of(choice):
    """The revision's stored starting frame, with its digest checked where it lies."""
    block = choice.get('coordinates') or {}
    files = block.get('files') or []
    if not block.get('directory') or not files:
        raise ValueError('this revision records no stored starting frame; choose a parameterization that has one')
    base = parameterizations.storage_root() / block['directory']
    resolved = {}
    for entry in files:
        path = base / entry['name']
        if not path.is_file():
            raise ValueError(f'the stored coordinate file {entry["name"]} is missing from {base}')
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != entry.get('sha256'):
            raise ValueError(f'the stored coordinate file {entry["name"]} does not match the digest its revision '
                             'recorded')
        resolved[entry['name']] = path
    return resolved


def _solvent_model():
    """The installed octanol model, read from the set the run will read at execution time."""
    return transfer_box.octanol(martini3.path(martini3.REQUIRED[1]).read_text())


def describe(identifier, revision=None, settings=None):
    """Everything the panel shows before a run exists, and the same numbers `prepare` writes.

    Returns the molecule's name, bead count, charge, the chosen revision, the box and the count arithmetic. Raises a
    `ValueError` with the reason a run cannot be built -- the readiness answer and the route share this one reader.
    """
    record = _record(identifier)
    chosen = revision_of(record, revision)
    topology = chosen.get('topology')
    if not isinstance(topology, str) or not topology.strip():
        raise ValueError(f'{record.get("name")} revision {chosen.get("revision")} records no topology')
    moleculetype = transfer_box.first_moleculetype(topology)
    charges = transfer_box.charges(topology)
    if any(abs(value) > 0 for value in charges):
        raise ValueError(f'{moleculetype} carries a nonzero bead charge; the transfer protocol decouples an '
                         'uncharged model only')
    coordinates = coordinates_of(chosen)
    positions = coordinates.get('mapped.gro')
    if positions is None:
        raise ValueError('this revision stores no mapped.gro starting frame')
    settings = normalize_settings({'transfer_box_nm': transfer_box.BOX_EDGE_NM,
                                   **(settings or {})}, 'standard')
    box = float(settings['transfer_box_nm'])
    solute_gro, facts = transfer_box.centered_solute(positions.read_text(), box)
    solvent = _solvent_model()
    count = transfer_box.octanol_molecules(box)
    return {
        'record': record.get('name'), 'revision': chosen.get('revision'), 'moleculetype': moleculetype,
        'beads': len(transfer_box.charges(topology)), 'charge': sum(charges), 'topology': topology,
        'solute_gro': solute_gro, 'coordinates': coordinates, 'facts': facts,
        'aa_reference': chosen.get('aa_reference') or {}, 'octanol': solvent, 'octanol_molecules': count,
        'octanol_density': transfer_box.achieved_density(box, count), 'box_nm': box,
        'topology_sha256': hashlib.sha256(topology.encode()).hexdigest(),
        'coordinates_sha256': {name: hashlib.sha256(path.read_bytes()).hexdigest()
                              for name, path in coordinates.items()},
    }


def _plan(description, settings, revision):
    return {
        'schema_version': 1,
        'molecule': {'record': description['record'], 'revision': description['revision'],
                     'residue': description['moleculetype'], 'beads': description['beads'],
                     'charge': description['charge'], 'topology_sha256': description['topology_sha256'],
                     'coordinates_sha256': description['coordinates_sha256'],
                     'aa_reference': description['aa_reference']},
        'box_nm': description['box_nm'],
        'temperature_k': settings['transfer_temperature_k'],
        'lambdas': list(settings[LAMBDA_KEY]),
        'solvents': list(transfer_box.SOLVENTS),
        'octanol_molecules': description['octanol_molecules'],
        'packing_radius_nm': description['octanol']['packing_radius_nm'],
        'production_ps': settings['transfer_production_ps'],
        'equilibration_ps': settings['transfer_equilibration_ps'],
        'mdp_profiles': {'minimization': transfer_mdp.MINIMIZATION_PROFILE,
                         'equilibration': transfer_mdp.EQUILIBRATION_PROFILE,
                         'production': transfer_mdp.PRODUCTION_PROFILE},
        'source': f'parameterization {description["record"]} revision {description["revision"]}',
    }


def tool_metadata():
    recorded = tools.record_versions('gmx', missing=lambda name: ValueError('GROMACS executable is unavailable'))
    recorded.update(tools.record_versions('insane', version=False))
    return recorded


def readiness(metadata):
    """Whether a transfer run can be built, in the shared shape."""
    checks, blockers = [], []
    identifier, revision = requested(metadata)
    try:
        description = describe(identifier, revision, metadata.get('settings'))
        checks.append({'label': 'Parameterization revision', 'path': str(identifier), 'ready': True,
                       'detail': f'revision {description["revision"]}, {description["beads"]} beads, '
                                 f'net charge {description["charge"]:g}'})
        checks.append({'label': 'Stored starting frame', 'path': str(identifier), 'ready': True,
                       'detail': 'mapped.gro verified against the revision digest'})
        checks.append({'label': 'Octanol model', 'path': 'martini_v3.0.0_solvents_v1.itp', 'ready': True,
                       'detail': f'{description["octanol"]["residue"]}, '
                                 f'{len(description["octanol"]["atoms"])} beads'})
        checks.append({'label': 'Box', 'path': f'{description["box_nm"]:g} nm', 'ready': True,
                       'detail': f'{description["facts"]["nearest_image_nm"]:.2f} nm from the molecule to its own '
                                 'periodic image'})
    except (ValueError, OSError, KeyError) as exc:
        blockers.append(str(exc))
    for name, consequence in (('gmx', 'nothing can be simulated'), ('insane', 'the water box cannot be placed')):
        if tools.tool_path(name):
            checks.append({'label': f'Tool {name}', 'path': name, 'ready': True, 'detail': 'resolved'})
        else:
            blockers.append(f'{name} does not resolve, so {consequence}')
    return {'ready': not blockers, 'checks': checks, 'blockers': blockers}


def prepare(run_dir, metadata):
    """Write the run's inputs: the solute, the solvent conformer, the plan and every window's two MDPs."""
    run_dir = Path(run_dir)
    settings = normalize_settings(metadata.get('settings') or {}, metadata.get('profile') or 'standard')
    record_name, revision = requested(metadata)
    description = describe(record_name, revision, settings)
    plan = _plan(description, settings, metadata.get('revision'))
    inputs = run_dir / 'inputs'
    inputs.mkdir(parents=True, exist_ok=True)
    (inputs / 'solute.itp').write_text(description['topology'])
    (inputs / 'solute.gro').write_text(description['solute_gro'])
    (inputs / 'octanol.gro').write_text(transfer_box.gro(
        [(description['octanol']['residue'], atom['name'], coordinate)
         for atom, coordinate in zip(description['octanol']['atoms'], description['octanol']['coordinates'])],
        1.0, title='Martini 3 octanol'))
    transfer_mdp.write_minimization(inputs / 'min.mdp')
    for solvent in transfer_box.SOLVENTS:
        for index, window in enumerate(plan['lambdas']):
            transfer_mdp.write_window(inputs / 'windows' / solvent / f'w{index:02d}',
                                      moleculetype=description['moleculetype'], lambdas=plan['lambdas'],
                                      window=window, temperature=plan['temperature_k'],
                                      production_ps=plan['production_ps'],
                                      equilibration_ps=plan['equilibration_ps'])
    (inputs / 'plan.json').write_text(json.dumps(plan, indent=2, sort_keys=True) + '\n')
    scripts = {'Transfer windows': SIMULATION_SCRIPT}
    modules = {'detergent_validation.execution.scripts.transfer_windows': WINDOWS_MODULE,
               'detergent_validation.execution.adapters.transfer_box': 'dashboard/execution/adapters/transfer_box.py',
               'detergent_validation.execution.adapters.transfer_mdp': 'dashboard/execution/adapters/transfer_mdp.py'}
    document = protocol.write_prepared_manifest(
        run_dir, {**metadata, 'run_type': 'transfer', 'settings': settings,
                  'parameterization': {'kind': 'transfer', 'record': description['record'],
                                       'revision': description['revision'],
                                       'moleculetype': description['moleculetype'],
                                       'aa_reference': description['aa_reference'],
                                       'topology_sha256': description['topology_sha256'],
                                       'coordinates_sha256': description['coordinates_sha256']},
                  'transfer_plan': plan},
        tools=tool_metadata(),
        plan=STAGES, environment=recorded_environment(), scripts=scripts, modules=modules)
    return document


def _protocol_stage_contract(metadata):
    return STAGES, REQUIRED_INPUTS, REQUIRED_OUTPUTS


def _protocol_stages(metadata):
    return tuple(STAGE_DEFS)


def _protocol_readiness(metadata):
    return readiness(metadata)


def _protocol_prepare(run_dir, metadata):
    return prepare(run_dir, metadata)


PROTOCOL = protocol.Protocol(
    name='transfer',
    stage_contract=_protocol_stage_contract,
    stages=_protocol_stages,
    settings_specs=lambda: devices.published_settings(SETTING_SPECS),
    stage_defaults=stage_defaults,
    normalize_settings=lambda settings=None, profile='standard': normalize_settings(settings, profile),
    readiness=_protocol_readiness,
    prepare=_protocol_prepare,
    choice_specs=lambda: devices.published_choices(CHOICE_SPECS),
)
