"""The thermodynamic integration run: one solute model, one solvent box, N lambda windows.

The run consumes one **saved parameterization revision** or one **published Martini 3 reference entry** (a sugar,
lipidome or small-molecule moleculetype). Its topology and starting frame are copied into the run's own `inputs/`
(hashed, so a later re-fit cannot move a prepared run's start), and one solute molecule is placed in a box of the
run's one solvent (water by default, or octanol). A reference entry has no stored 3D frame: `transfer_conformer` builds one from its own
bond/constraint terms, and the run's minimisation relaxes it. Each box is minimized fully coupled, then every window
of the run's lambda list is equilibrated and sampled at its own state. The analysis averages the windows into a
decoupling work for that solvent and reports its solvation free energy; this adapter produces the windows.

What it deliberately does not do: fit anything, read an AA reference again, add salt, or decouple a charged model. A
model with any nonzero bead charge is refused here, because the protocol's path switches off van der Waals and
Coulomb together and a charged (even zwitterionic) model needs a counterion and a finite-size correction.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from dashboard import martini3, paths
from dashboard.execution import devices, nonbonded, protocol, tools
from dashboard.execution import settings as setting_rules
from dashboard.execution.environment import recorded_environment
from dashboard.execution.stages import Stage, stage_tables
from dashboard.models.bonded import parameterization as parameterizations

from . import transfer_box, transfer_conformer, transfer_mdp, transfer_progress, transfer_references

VERSION = 'transfer-v5'
PROFILES = ('standard', 'draft-smoke')
SIMULATION_SCRIPT = 'dashboard/execution/scripts/transfer_simulation.sh'
WINDOWS_MODULE = 'dashboard/execution/scripts/transfer_windows.py'

def stage_defs(solvent):
    """The one stage, for the solvent the run samples. The windows, not the stages, carry the checkpoints: a window
    that finished is skipped when the stage is entered again, and one that died resumes from its own `-cpi`."""
    information = transfer_box.solvent(solvent)
    inputs = ['../../inputs/plan.json', '../../inputs/solute.itp', '../../inputs/solute.gro',
              '../../inputs/min.mdp',
              f'../../inputs/windows/{information["id"]}/w*/eq.mdp',
              f'../../inputs/windows/{information["id"]}/w*/prod.mdp']
    if information['id'] == 'octanol':
        inputs.insert(3, '../../inputs/octanol.gro')
    outputs = (f'{information["id"]}/min.gro',
               f'{information["id"]}/w*/prod.gro',
               f'{information["id"]}/w*/prod.xvg')
    return (Stage('Transfer windows', '01_simulate/run.sh', tuple(inputs), outputs,
                  script=SIMULATION_SCRIPT, resumes_in_place=True),)


def solvent_of(metadata):
    """The solvent a run's metadata names: the plan's one solvent first, then settings, then water."""
    metadata = metadata or {}
    plan = metadata.get('transfer_plan') or {}
    if isinstance(plan, dict):
        if plan.get('solvent'):
            return transfer_box.solvent(plan['solvent'])['id']
        listed = plan.get('solvents')
        if isinstance(listed, list) and len(listed) == 1:
            return transfer_box.solvent(listed[0])['id']
    settings = metadata.get('settings') or {}
    if settings.get('transfer_solvent'):
        return transfer_box.solvent(settings['transfer_solvent'])['id']
    return 'water'

DEFAULTS = dict(transfer_temperature_k=300.0,
                transfer_production_ps=transfer_mdp.DEFAULT_PRODUCTION_PS,
                transfer_equilibration_ps=transfer_mdp.DEFAULT_EQUILIBRATION_PS,
                transfer_box_nm=transfer_box.BOX_EDGE_NM,
                transfer_solvent='water',
                sc_alpha=transfer_mdp.DEFAULT_SC_ALPHA,
                sc_power=transfer_mdp.DEFAULT_SC_POWER,
                sc_r_power=transfer_mdp.DEFAULT_SC_R_POWER,
                nstlog=1000, nstenergy=1000, nstlist=20, nstcomm=100,
                rlist=transfer_mdp.DEFAULT_RLIST_NM, rcoulomb=transfer_mdp.DEFAULT_RCOULOMB_NM,
                rvdw=transfer_mdp.DEFAULT_RVDW_NM,
                mdrun_ntomp=8, mdrun_ranks=1, mdrun_gpu=0, mdrun_cpt=10,
                mdrun_stepout=100, mdrun_nb='auto', mdrun_update='auto')
SETTING_SPECS = {
    'transfer_temperature_k': ('Temperature (NpT)', 200, 400),
    'transfer_production_ps': ('Production per window', 1, 2000000),
    'transfer_equilibration_ps': ('Equilibration per window', 0.1, 100000),
    'transfer_box_nm': ('Box edge', 4, 20),
    'sc_alpha': ('Soft-core alpha', 0.001, 2.0),
    'sc_power': ('Soft-core power', 1, 2),
    'sc_r_power': ('Soft-core r power', 6, 48),
    'nstlog': ('Log interval (steps)', 1, 1000000),
    'nstenergy': ('Energy interval (steps)', 1, 1000000),
    'nstlist': ('Neighbour list rebuild (steps)', 1, 10000),
    'nstcomm': ('Centre-of-mass removal (steps)', 1, 1000000),
    'rlist': ('Neighbour cut-off (nm)', 0.1, 5.0),
    'rcoulomb': ('Coulomb cut-off (nm)', 0.1, 5.0),
    'rvdw': ('van der Waals cut-off (nm)', 0.1, 5.0),
    'mdrun_ntomp': ('mdrun OpenMP threads per rank', 1, 72),
    'mdrun_ranks': ('mdrun MPI ranks', 1, 72),
    'mdrun_gpu': ('mdrun GPU device', 0, 64),
    'mdrun_cpt': ('Checkpoint interval (minutes)', 1, 100000),
    'mdrun_stepout': ('Progress line interval (steps)', 1, 1000000),
}
CHOICE_SPECS = {
    'transfer_solvent': ('Solvent', transfer_box.SOLVENTS),
    'mdrun_nb': ('Nonbonded scheme', ('auto', 'cpu', 'gpu')),
    # Stochastic dynamics has no GPU update path in GROMACS; only auto and cpu are valid for these windows.
    'mdrun_update': ('Update and constraints', ('auto', 'cpu')),
}
#: The lambda list is a list, so -- like the osmotic series' concentrations -- it is neither a bounded scalar nor one
#: of an enumerated set, and the form sends it under its own key. `LIST_SPECS` is what lets a preset carry it.
#: `mdrun_gpus` is the multi-GPU pool (an ordered list of device indices); it is a list too, so a preset can carry it.
LAMBDA_KEY = 'transfer_lambdas'
LIST_SPECS = {LAMBDA_KEY: ('Lambda windows',), 'mdrun_gpus': ('GPU pool',)}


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
    requested_gpus = requested.pop('mdrun_gpus', None)
    if str(requested.get('mdrun_update') or '') == 'gpu':
        raise ValueError('mdrun_update gpu cannot be used for thermodynamic integration: the transfer equilibration '
                         'and production windows run stochastic dynamics (integrator = sd), and GROMACS only allows '
                         'GPU update with integrator = md ("Only the md integrator is supported"). Choose auto or cpu '
                         'for Update and constraints.')
    result = setting_rules.normalize(
        requested, stage_defaults(profile)['values'], specs=SETTING_SPECS, choices=CHOICE_SPECS,
        unknown_prefix='Unknown transfer setting: ', choice_text=True)
    result['transfer_solvent'] = transfer_box.solvent(result['transfer_solvent'])['id']
    result[LAMBDA_KEY] = list(transfer_mdp.validate_lambdas(
        transfer_mdp.LAMBDA_WINDOWS if requested_lambdas is None else requested_lambdas))
    setting_rules.coerce_integers(result, {
        'mdrun_gpu': 'mdrun_gpu must be a whole device index',
        'mdrun_cpt': 'mdrun_cpt must be a whole number of minutes',
        'nstlog': 'nstlog must be a whole number of steps',
        'nstenergy': 'nstenergy must be a whole number of steps',
        'nstlist': 'nstlist must be a whole number of steps',
        'nstcomm': 'nstcomm must be a whole number of steps',
        'mdrun_stepout': 'mdrun_stepout must be a whole number of steps',
        'sc_power': 'sc_power must be a whole number',
        'sc_r_power': 'sc_r_power must be a whole number',
    })
    if result['sc_power'] not in (1, 2):
        raise ValueError('sc_power must be 1 or 2 (GROMACS soft-core lambda powers)')
    if result['sc_r_power'] not in (6, 48):
        raise ValueError('sc_r_power must be 6 or 48 (GROMACS soft-core r powers)')
    # A multi-GPU transfer run is still one run. `mdrun_gpu` stays the first device (the scalar every existing reader
    # knows); `mdrun_gpus` carries the ordered pool and is stored as a string so the executor's `RUN_SETTING_*`
    # environment passes it to the stage script unchanged.
    gpus = ([result['mdrun_gpu']] if requested_gpus in (None, '', [])
            else devices.gpu_indices({'mdrun_gpus': requested_gpus}))
    if len(gpus) > 1 and not devices.present():
        raise ValueError('mdrun_gpus names more than one GPU, but this host reports no GPU devices')
    result['mdrun_gpu'] = gpus[0]
    result['mdrun_gpus'] = ','.join(str(gpu) for gpu in gpus)
    for key in ('mdrun_ntomp', 'mdrun_ranks'):
        result[key] = int(result[key])
    nonbonded.check(result, {'rlist': transfer_mdp.DEFAULT_RLIST_NM,
                             'rcoulomb': transfer_mdp.DEFAULT_RCOULOMB_NM,
                             'rvdw': transfer_mdp.DEFAULT_RVDW_NM}, coulombtype='reaction-field')
    # A duration that is not a whole number of steps, or a box too small for the molecule, is refused before a job
    # exists: the window MDPs cannot express either, and a run that discovered it mid-stage would have spent a GPU.
    transfer_mdp.window_values(moleculetype='MOL', lambdas=result[LAMBDA_KEY], window=result[LAMBDA_KEY][0],
                               temperature=result['transfer_temperature_k'],
                               production_ps=result['transfer_production_ps'],
                               equilibration_ps=result['transfer_equilibration_ps'],
                               nstlog=result['nstlog'], nstenergy=result['nstenergy'],
                               nstlist=result['nstlist'], nstcomm=result['nstcomm'],
                               rlist=result['rlist'], rcoulomb=result['rcoulomb'], rvdw=result['rvdw'],
                               sc_alpha=result['sc_alpha'], sc_power=result['sc_power'],
                               sc_r_power=result['sc_r_power'])
    return result


def published_classes(project_root=None):
    """The molecule classes the panel offers: own parameterizations plus the three published reference sets."""
    return transfer_references.catalogue(project_root or paths.current().project_root)


def requested(metadata):
    """The molecule class, identifier and revision a job names, in one shape for readiness and `prepare`.

    A prepared job's record carries `parameterization` as the block this run wrote. An own run's block is
    `{record, revision, ...}`; a reference run's carries `{molecule_class, reference, revision: null, ...}`; an
    imported run's carries `{kind: "imported", imported_id, ...}`. The panel's request carries the same choices as
    flat fields, so both spellings are read here.
    """
    metadata = metadata or {}
    block = metadata.get('parameterization')
    if isinstance(block, dict):
        group = str(block.get('molecule_class') or 'own').strip()
        if block.get('kind') == 'imported' or group == transfer_references.IMPORTED_CLASS:
            identifier = block.get('imported_id') or block.get('record') or block.get('name')
            return transfer_references.IMPORTED_CLASS, str(identifier or '').strip(), None
        if group in transfer_references.REFERENCE_CLASSES:
            identifier = block.get('reference') or block.get('entry') or block.get('record')
            return group, str(identifier or '').strip(), None
        return 'own', str(block.get('record') or block.get('name') or '').strip(), block.get('revision')
    group = str(metadata.get('molecule_class') or 'own').strip()
    if group == transfer_references.IMPORTED_CLASS:
        return group, str(block or '').strip(), None
    if group in transfer_references.REFERENCE_CLASSES:
        return group, str(block or '').strip(), None
    return 'own', str(block or '').strip(), metadata.get('revision')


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
    current_revision = current.get('revision') if isinstance(current, dict) else current
    chosen = next((item for item in revisions if item.get('revision') == current_revision), None)
    return chosen or revisions[-1]


def coordinates_of(choice):
    """The revision's stored starting frame paths and their verified digests, checked where they lie."""
    block = choice.get('coordinates') or {}
    files = block.get('files') or []
    if not block.get('directory') or not files:
        raise ValueError('this revision records no stored starting frame; choose a parameterization that has one')
    base = parameterizations.storage_root() / block['directory']
    resolved, digests = {}, {}
    for entry in files:
        path = base / entry['name']
        if not path.is_file():
            raise ValueError(f'the stored coordinate file {entry["name"]} is missing from {base}')
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if digest != entry.get('sha256'):
            raise ValueError(f'the stored coordinate file {entry["name"]} does not match the digest its revision '
                             'recorded')
        resolved[entry['name']] = path
        digests[entry['name']] = digest
    return resolved, digests


def _solvent_model():
    """The installed octanol model, read from the set the run will read at execution time."""
    return transfer_box.octanol(martini3.path(martini3.REQUIRED[1]).read_text())


def _solvent_facts(solvent, box_nm):
    """What a description records about its one solvent; water never reads the octanol model."""
    solvent = transfer_box.solvent(solvent)['id']
    if solvent == 'octanol':
        model = _solvent_model()
        count = transfer_box.octanol_molecules(box_nm)
        return {'solvent': 'octanol', 'solvent_model': model, 'solvent_molecules': count,
                'solvent_density': transfer_box.achieved_density(box_nm, count),
                'packing_radius_nm': model['packing_radius_nm']}
    return {'solvent': 'water', 'solvent_model': None, 'solvent_molecules': None,
            'solvent_density': None, 'packing_radius_nm': None}


def describe(identifier, revision=None, settings=None, *, molecule_class='own', project_root=None):
    """Everything the panel shows before a run exists, and the same numbers `prepare` writes.

    With the default `own` class it reads a saved parameterization revision. A reference class reads the published
    entry instead and builds its starting frame from the entry's own topology. Raises a `ValueError` with the
    reason a run cannot be built -- the readiness answer and the route share this one reader.
    """
    group = str(molecule_class or 'own').strip()
    if group == transfer_references.IMPORTED_CLASS:
        return _describe_imported(identifier, settings=settings, project_root=project_root)
    if group in transfer_references.REFERENCE_CLASSES:
        return _describe_reference(identifier, settings=settings, molecule_class=group,
                                   project_root=project_root)
    if group != 'own':
        raise ValueError(f'unknown molecule class {group!r}; expected one of '
                         + ', '.join(transfer_references.CLASS_LABELS))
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
    coordinates, coordinate_digests = coordinates_of(chosen)
    positions = coordinates.get('mapped.gro')
    if positions is None:
        raise ValueError('this revision stores no mapped.gro starting frame')
    settings = normalize_settings({'transfer_box_nm': transfer_box.BOX_EDGE_NM,
                                   **(settings or {})}, 'standard')
    box = float(settings['transfer_box_nm'])
    solute_gro, facts = transfer_box.centered_solute(
        positions.read_text(), box, virtual_atoms=transfer_box.virtual_atoms(topology))
    return {
        'record': record.get('name'), 'revision': chosen.get('revision'), 'moleculetype': moleculetype,
        'beads': len(charges), 'charge': sum(charges), 'topology': topology,
        'solute_gro': solute_gro, 'coordinates': coordinates, 'facts': facts,
        'aa_reference': chosen.get('aa_reference') or {},
        **_solvent_facts(settings['transfer_solvent'], box), 'box_nm': box,
        'topology_sha256': hashlib.sha256(topology.encode()).hexdigest(),
        'coordinates_sha256': coordinate_digests, 'reference': None,
    }


def _describe_reference(identifier, *, settings, molecule_class, project_root):
    """One published reference entry described exactly like an own model, with a frame built from its topology."""
    root = Path(project_root) if project_root else paths.current().project_root
    item = transfer_references.entry(molecule_class, identifier, root)
    if not item['eligible']:
        raise ValueError(item['reason'])
    topology = item['topology']
    moleculetype = item['moleculetype']
    charges = transfer_box.charges(topology)
    if any(abs(value) > 0 for value in charges):
        raise ValueError(f'{moleculetype} carries a nonzero bead charge; the transfer protocol decouples an '
                         'uncharged model only')
    settings = normalize_settings({'transfer_box_nm': transfer_box.BOX_EDGE_NM,
                                   **(settings or {})}, 'standard')
    box = float(settings['transfer_box_nm'])
    frame = transfer_conformer.build(topology)
    raw = transfer_box.gro(
        [(moleculetype, name, coordinate) for name, coordinate in zip(item['atom_names'], frame['coordinates'])],
        1.0, title=f'{transfer_references.CLASS_LABELS[molecule_class]} reference: {moleculetype}')
    solute_gro, facts = transfer_box.centered_solute(raw, box, virtual_atoms=frame['virtual_atoms'])
    facts['conformer_residual_nm'] = frame['residual_nm']
    reference = {'molecule_class': molecule_class, 'entry': item['id'], 'source': item['source'],
                 'source_sha256': item['source_sha256'], 'frame': 'built from the reference topology',
                 'residual_nm': frame['residual_nm']}
    return {
        'record': item['id'], 'revision': None, 'moleculetype': moleculetype,
        'beads': len(charges), 'charge': sum(charges), 'topology': topology,
        'solute_gro': solute_gro, 'coordinates': {}, 'facts': facts,
        'aa_reference': {},
        **_solvent_facts(settings['transfer_solvent'], box), 'box_nm': box,
        'topology_sha256': hashlib.sha256(topology.encode()).hexdigest(),
        'coordinates_sha256': {'solute.gro': hashlib.sha256(solute_gro.encode()).hexdigest()},
        'reference': reference,
    }


def _describe_imported(identifier, *, settings, project_root):
    """One stored imported CG model described like a published reference, from its own topology and coordinates.

    The layer never builds a conformer here: the import's `solute.gro` is its starting frame, verified against the
    digest the record made, and the normalisation of `transfer_box.centered_solute` places it in the box exactly as
    the own-revision branch does. The neutral-solute rule is the same one every transfer model follows.
    """
    root = Path(project_root) if project_root else paths.current().project_root
    item = transfer_references.entry(transfer_references.IMPORTED_CLASS, identifier, root)
    if not item['eligible']:
        raise ValueError(item['reason'])
    topology = item['topology']
    moleculetype = item['moleculetype']
    charges = transfer_box.charges(topology)
    if any(abs(value) > 0 for value in charges):
        raise ValueError(f'{moleculetype} carries a nonzero bead charge; the transfer protocol decouples an '
                         'uncharged model only')
    settings = normalize_settings({'transfer_box_nm': transfer_box.BOX_EDGE_NM,
                                   **(settings or {})}, 'standard')
    box = float(settings['transfer_box_nm'])
    solute_gro, facts = transfer_box.centered_solute(
        item['coordinates_text'], box, virtual_atoms=transfer_box.virtual_atoms(topology))
    imported = {'imported_id': item['id'], 'name': item['name'], 'molecule_id': item['molecule_id'],
                'residue': item['residue'], 'files': dict(item.get('files') or {})}
    return {
        'record': item['id'], 'revision': None, 'moleculetype': moleculetype,
        'beads': len(charges), 'charge': sum(charges), 'topology': topology,
        'solute_gro': solute_gro, 'coordinates': {}, 'facts': facts,
        'aa_reference': {},
        **_solvent_facts(settings['transfer_solvent'], box), 'box_nm': box,
        'topology_sha256': hashlib.sha256(topology.encode()).hexdigest(),
        'coordinates_sha256': {'solute.gro': item['coordinates_sha256']},
        'reference': None, 'imported': imported, 'molecule_id': item['molecule_id'],
    }


def _molecule_plan(description):
    molecule = {
        'record': description['record'], 'revision': description['revision'],
        'residue': description['moleculetype'], 'beads': description['beads'],
        'charge': description['charge'], 'topology_sha256': description['topology_sha256'],
        'coordinates_sha256': description['coordinates_sha256'],
        'aa_reference': description['aa_reference'],
    }
    if description.get('reference'):
        molecule['reference'] = dict(description['reference'])
    if description.get('imported'):
        imported = description['imported']
        molecule['imported_id'] = imported['imported_id']
        molecule['imported_name'] = imported['name']
        molecule['molecule_id'] = imported['molecule_id']
    return molecule


def _plan(description, settings, revision=None, molecule_id=None):
    reference = description.get('reference')
    imported = description.get('imported')
    source = (f'imported CG model {imported["name"]} ({imported["imported_id"]})' if imported
              else f'published {transfer_references.CLASS_LABELS[reference["molecule_class"]]} reference '
                   f'{reference["entry"]} ({reference["source"]})' if reference
              else f'parameterization {description["record"]} revision {description["revision"]}')
    return {
        'schema_version': 2,
        'molecule_id': molecule_id or description.get('molecule_id') or description['record'],
        'solvent': description['solvent'],
        'solvent_model': description['solvent_model'],
        'solvent_molecules': description['solvent_molecules'],
        'solvent_density_g_cm3': description['solvent_density'],
        'packing_radius_nm': description['packing_radius_nm'],
        'molecule': _molecule_plan(description),
        'solute_anchor': dict(description['facts']['anchor']),
        'box_nm': description['box_nm'],
        'temperature_k': settings['transfer_temperature_k'],
        'lambdas': list(settings[LAMBDA_KEY]),
        'softcore': {'sc_alpha': settings['sc_alpha'], 'sc_power': settings['sc_power'],
                     'sc_r_power': settings['sc_r_power'], 'sc_sigma': transfer_mdp.DEFAULT_SC_SIGMA},
        'cutoffs': {'rlist': settings['rlist'], 'rcoulomb': settings['rcoulomb'],
                    'rvdw': settings['rvdw']},
        'production_ps': settings['transfer_production_ps'],
        'equilibration_ps': settings['transfer_equilibration_ps'],
        'mdp_profiles': {'minimization': transfer_mdp.MINIMIZATION_PROFILE,
                         'equilibration': transfer_mdp.EQUILIBRATION_PROFILE,
                         'production': transfer_mdp.PRODUCTION_PROFILE},
        'source': source,
    }


def tool_metadata(solvent='water'):
    """The tools this run's solvent needs: GROMACS always, Insane only when it places the water box."""
    information = transfer_box.solvent(solvent)
    recorded = tools.record_versions('gmx', missing=lambda name: ValueError('GROMACS executable is unavailable'))
    if information['requires_insane']:
        recorded.update(tools.record_versions('insane', version=False))
    return recorded


def readiness(metadata):
    """Whether a transfer run can be built, in the shared shape."""
    checks, blockers = [], []
    molecule_class, identifier, revision = requested(metadata)
    root = (metadata or {}).get('project_root') or paths.current().project_root
    solvent = None
    try:
        solvent = solvent_of(metadata)
        settings = dict((metadata or {}).get('settings') or {})
        if not settings.get('transfer_solvent'):
            settings['transfer_solvent'] = solvent
        description = describe(identifier, revision, settings,
                               molecule_class=molecule_class, project_root=root)
        solvent = description['solvent']
        if description.get('imported'):
            imported = description['imported']
            checks.append({'label': 'Imported CG model', 'path': imported['imported_id'], 'ready': True,
                           'detail': f'{imported["name"]} attached to {imported["molecule_id"]}, '
                                     f'{description["beads"]} beads, net charge {description["charge"]:g}'})
            checks.append({'label': 'Stored starting coordinates', 'path': 'solute.gro', 'ready': True,
                           'detail': 'the imported coordinates verified against the recorded digest'})
        elif description.get('reference'):
            reference = description['reference']
            checks.append({'label': 'Published reference parameterization', 'path': reference['source'],
                           'ready': True,
                           'detail': f'{transfer_references.CLASS_LABELS[molecule_class]} {identifier}, '
                                     f'{description["beads"]} beads, net charge {description["charge"]:g}'})
            checks.append({'label': 'Starting frame', 'path': reference['frame'], 'ready': True,
                           'detail': f'{reference["residual_nm"]:.5f} nm largest bond/constraint residual'})
        else:
            checks.append({'label': 'Parameterization revision', 'path': str(identifier), 'ready': True,
                           'detail': f'revision {description["revision"]}, {description["beads"]} beads, '
                                     f'net charge {description["charge"]:g}'})
            checks.append({'label': 'Stored starting frame', 'path': str(identifier), 'ready': True,
                           'detail': 'mapped.gro verified against the revision digest'})
        if solvent == 'octanol':
            model = description['solvent_model']
            checks.append({'label': 'Octanol model', 'path': 'martini_v3.0.0_solvents_v1.itp', 'ready': True,
                           'detail': f'{model["residue"]}, {len(model["atoms"])} beads'})
        else:
            checks.append({'label': 'Water placement', 'path': 'insane', 'ready': True,
                           'detail': 'Insane places the water box and records its molecule count'})
        checks.append({'label': 'Box', 'path': f'{description["box_nm"]:g} nm', 'ready': True,
                       'detail': f'{description["facts"]["nearest_image_nm"]:.2f} nm from the molecule to its own '
                                 'periodic image'})
    except (ValueError, OSError, KeyError) as exc:
        blockers.append(str(exc))
    needed = [('gmx', 'nothing can be simulated')]
    if solvent == 'water':
        needed.append(('insane', 'the water box cannot be placed'))
    for name, consequence in needed:
        if tools.tool_path(name):
            checks.append({'label': f'Tool {name}', 'path': name, 'ready': True, 'detail': 'resolved'})
        else:
            blockers.append(f'{name} does not resolve, so {consequence}')
    return {'ready': not blockers, 'checks': checks, 'blockers': blockers}


def _parameterization_block(description):
    """What the run records about the model it consumed; a reference keeps its published source and entry."""
    imported = description.get('imported')
    if imported:
        return {'kind': 'imported', 'imported_id': imported['imported_id'], 'name': imported['name'],
                'molecule_id': imported['molecule_id'], 'molecule_class': transfer_references.IMPORTED_CLASS,
                'record': description['record'], 'revision': None,
                'moleculetype': description['moleculetype'], 'aa_reference': description['aa_reference'],
                'topology_sha256': description['topology_sha256'],
                'coordinates_sha256': description['coordinates_sha256'],
                'files': dict(imported.get('files') or {})}
    block = {'kind': 'transfer', 'record': description['record'], 'revision': description['revision'],
             'moleculetype': description['moleculetype'], 'aa_reference': description['aa_reference'],
             'topology_sha256': description['topology_sha256'],
             'coordinates_sha256': description['coordinates_sha256']}
    reference = description.get('reference')
    if reference:
        block.update({'molecule_class': reference['molecule_class'], 'reference': reference['entry'],
                      'reference_source': reference['source'],
                      'reference_source_sha256': reference['source_sha256']})
    return block


def prepare(run_dir, metadata):
    """Write the run's inputs: the solute, the octanol conformer when chosen, the plan and the solvent's window MDPs."""
    run_dir = Path(run_dir)
    metadata = metadata or {}
    settings = normalize_settings(metadata.get('settings') or {}, metadata.get('profile') or 'standard')
    solvent = transfer_box.solvent(settings['transfer_solvent'])['id']
    molecule_class, record_name, revision = requested(metadata)
    root = metadata.get('project_root') or paths.current().project_root
    description = describe(record_name, revision, settings, molecule_class=molecule_class, project_root=root)
    plan = _plan(description, settings, metadata.get('revision'), metadata.get('molecule_id'))
    inputs = run_dir / 'inputs'
    inputs.mkdir(parents=True, exist_ok=True)
    # The driver runs with the run's stages/ directory as its working root; a prepared run that lacks one cannot be
    # started (the executor refuses it before the first stage), so the stage directory is part of "prepared".
    stage_plan = stage_tables(stage_defs(solvent))[0]
    (run_dir / 'stages' / Path(stage_defs(solvent)[0].relative).parent).mkdir(parents=True, exist_ok=True)
    anchored_topology = transfer_box.anchor_topology(description['topology'],
                                                     description['facts']['anchor']['atom'])
    (inputs / 'solute.itp').write_text(anchored_topology)
    (inputs / 'solute.gro').write_text(description['solute_gro'])
    if solvent == 'octanol':
        model = description['solvent_model']
        (inputs / 'octanol.gro').write_text(transfer_box.gro(
            [(model['residue'], atom['name'], coordinate)
             for atom, coordinate in zip(model['atoms'], model['coordinates'])],
            1.0, title='Martini 3 octanol'))
    transfer_mdp.write_minimization(inputs / 'min.mdp', nstlist=settings['nstlist'],
                                    rlist=settings['rlist'], rcoulomb=settings['rcoulomb'],
                                    rvdw=settings['rvdw'])
    for index, window in enumerate(plan['lambdas']):
        transfer_mdp.write_window(inputs / 'windows' / solvent / f'w{index:02d}',
                                  moleculetype=description['moleculetype'], lambdas=plan['lambdas'],
                                  window=window, temperature=plan['temperature_k'],
                                  production_ps=plan['production_ps'],
                                  equilibration_ps=plan['equilibration_ps'],
                                  nstlog=settings['nstlog'], nstenergy=settings['nstenergy'],
                                  nstlist=settings['nstlist'], nstcomm=settings['nstcomm'],
                                  rlist=settings['rlist'], rcoulomb=settings['rcoulomb'],
                                  rvdw=settings['rvdw'],
                                  sc_alpha=settings['sc_alpha'], sc_power=settings['sc_power'],
                                  sc_r_power=settings['sc_r_power'])
    plan['solute_itp_sha256'] = hashlib.sha256(anchored_topology.encode()).hexdigest()
    (inputs / 'plan.json').write_text(json.dumps(plan, indent=2, sort_keys=True) + '\n')
    scripts = {'Transfer windows': SIMULATION_SCRIPT}
    modules = {'detergent_validation.execution.scripts.transfer_windows': WINDOWS_MODULE,
               'detergent_validation.execution.adapters.transfer_box': 'dashboard/execution/adapters/transfer_box.py',
               'detergent_validation.execution.adapters.transfer_mdp': 'dashboard/execution/adapters/transfer_mdp.py'}
    document = protocol.write_prepared_manifest(
        run_dir, {**metadata, 'run_type': 'transfer', 'settings': settings,
                  'parameterization': _parameterization_block(description),
                  'transfer_plan': plan},
        tools=tool_metadata(solvent),
        plan=stage_plan, environment=recorded_environment(), scripts=scripts, modules=modules)
    return document


def generated_label(molecule, settings=None, *, protein=None):
    """An unnamed run's label in the feature's own vocabulary, naming the one solvent it samples."""
    supplied = settings if isinstance(settings, dict) else {}
    try:
        solvent = transfer_box.solvent(normalize_settings(supplied)['transfer_solvent'])['id']
    except ValueError:
        solvent = str(supplied.get('transfer_solvent') or 'water')
    name = str(molecule or '').strip() or 'run'
    return f'{name} thermodynamic integration in {solvent}'[:160]


PROTOCOL = protocol.Protocol(
    name='transfer',
    stage_contract=lambda metadata: stage_tables(stage_defs(solvent_of(metadata))),
    stages=lambda metadata: stage_defs(solvent_of(metadata)),
    settings_specs=lambda: devices.published_settings(SETTING_SPECS),
    stage_defaults=stage_defaults,
    normalize_settings=lambda settings=None, profile='standard': normalize_settings(settings, profile),
    readiness=readiness,
    prepare=prepare,
    choice_specs=lambda: devices.published_choices(CHOICE_SPECS),
    list_specs=lambda: LIST_SPECS,
    label=generated_label,
    progress=transfer_progress.reading,
)
