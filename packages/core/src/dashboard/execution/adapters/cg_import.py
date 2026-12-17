"""The CG run over an imported ITP + GRO model: one real GROMACS simulation, no mapping and no AA stage.

The model is a named imported CG parameterization attached to a molecule (`dashboard.models.cg_imports`). The run is
the same shape as the composition run -- one CG simulation in Martini water and an assessment stage that records
`skipped` because there is no atomistic reference distribution to score against -- and it reuses the composition
adapter's CG-only settings, stage plan, MDP writer and stage scripts. What differs is only the source: the model's own
topology and coordinates, its residue and moleculetype, and the provenance of the record it came from.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from ... import martini3, paths
from ...models import cg_imports
from .. import devices, protocol, run_inputs, tools
from ..environment import recorded_environment
from ..stages import stage_tables
from . import cg, composition

VERSION = 'cg-imported-v1'
SIMULATION_SCRIPT = composition.SIMULATION_SCRIPT
ASSESSMENT_SCRIPT = composition.ASSESSMENT_SCRIPT
NO_REFERENCE = composition.NO_REFERENCE
STAGE_DEFS = composition.STAGE_DEFS
MDP_PROFILES = composition.MDP_PROFILES
SETTING_SPECS = composition.SETTING_SPECS
CHOICE_SPECS = composition.CHOICE_SPECS


def _payload(metadata):
    value = metadata.get('parameterization') if isinstance(metadata, dict) else None
    return value if isinstance(value, dict) else {}


def _imported_id(metadata):
    payload = _payload(metadata)
    value = payload.get('imported_id') or payload.get('id')
    if value is None and isinstance(metadata, dict):
        value = metadata.get('imported_id')
    return value


def _record(metadata):
    identifier = _imported_id(metadata)
    if not isinstance(identifier, str) or not identifier:
        raise ValueError('imported_id is required to check an imported CG run')
    return cg_imports.verify(cg_imports.get(identifier))


def _preprocess(record):
    return ((record.get('checks') or {}).get('preprocess') or {})


def _require_passed(record):
    check = _preprocess(record)
    if check.get('status') == 'passed':
        return check
    name = record.get('name') or record.get('id')
    status = check.get('status') or 'missing'
    detail = str(check.get('detail') or '').strip()
    if len(detail) > 500:
        detail = detail[-500:]
    raise ValueError(f'Imported CG model {name} cannot start a run: its GROMACS preprocessing check is {status}'
                     + (f' ({detail})' if detail else ''))


def _names(record):
    """The coordinate residue GROMACS selects by, the ITP moleculetype and the model the record holds."""
    data = cg_imports.model(record['id'])
    residue = str(data.get('residue') or '')
    if not re.fullmatch(r'[A-Za-z0-9_+-]{1,5}', residue):
        raise ValueError('The imported CG model has no usable residue name (1-5 letters, digits, _ + -)')
    final = f'{residue}.itp'
    return {'residue_name': residue, 'initial_itp': final, 'final_itp': final}, data


def _context(metadata):
    names = metadata.get('cg_names') if isinstance(metadata, dict) else None
    if not isinstance(names, dict):
        try:
            names, _data = _names(_record(metadata))
        except (OSError, ValueError, KeyError):
            names = None
    return {'itp': (names or {}).get('final_itp') or 'imported.itp'}


def stage_contract(metadata):
    return stage_tables(STAGE_DEFS, _context(metadata))


def stages(metadata):
    return tuple(stage.resolve(_context(metadata)) for stage in STAGE_DEFS)


def stage_defaults(profile='standard'):
    return composition.stage_defaults(profile, subject='imported', version=VERSION)


def normalize_settings(settings=None, profile='standard'):
    return composition.normalize_settings(settings, profile, subject='imported')


def settings_specs():
    return devices.published_settings(SETTING_SPECS)


def choice_specs():
    return devices.published_choices(CHOICE_SPECS)


def tool_metadata():
    return composition.tool_metadata()


def readiness(imported_id, molecule_id=None):
    """Can this imported-model run start? Its record, files, preprocessing result, molecule binding and GROMACS."""
    checks, blockers = [], []
    try:
        record = cg_imports.verify(cg_imports.get(imported_id))
        _names(record)
    except (OSError, ValueError, KeyError) as exc:
        return {'ready': False, 'checks': [], 'blockers': [str(exc)]}
    name = record.get('name') or record.get('id')
    checks.append({'label': f'Imported CG model {name}', 'path': str(cg_imports.folder(record['id'])),
                   'ready': True, 'detail': f"{record.get('model', {}).get('residue')} · "
                                             f"{record.get('model', {}).get('beads')} beads"})
    bound = record.get('molecule_id')
    if molecule_id and bound != molecule_id:
        blockers.append(f'This imported CG model belongs to {bound}, not {molecule_id}')
        checks.append({'label': 'Molecule binding', 'path': str(bound), 'ready': False,
                       'detail': f'bound to {bound}'})
    check = _preprocess(record)
    if check.get('status') != 'passed':
        detail = str(check.get('detail') or '').strip()[-500:]
        blockers.append(f'Imported CG model {name} cannot start a run: its GROMACS preprocessing check is '
                        f'{check.get("status") or "missing"}' + (f' ({detail})' if detail else ''))
        checks.append({'label': 'GROMACS preprocessing', 'path': 'gmx grompp', 'ready': False,
                       'detail': check.get('status') or 'missing'})
    else:
        checks.append({'label': 'GROMACS preprocessing', 'path': 'gmx grompp', 'ready': True,
                       'detail': f"passed {str(check.get('checked_at') or '')[:10]}"})
    executable = tools.tool_path('gmx')
    checks.append({'label': 'gmx', 'path': executable or 'gmx', 'ready': bool(executable),
                   'detail': 'GROMACS executable resolved' if executable else 'Executable not found'})
    if not executable:
        blockers.append('gmx: Executable not found')
    return {'ready': not blockers, 'checks': checks, 'blockers': blockers}


def _artifact_entries(record):
    workspace = paths.current().workspace.resolve()
    root = cg_imports.folder(record['id'])
    entries = []
    for name in (cg_imports.TOPOLOGY, cg_imports.COORDINATES, cg_imports.RECORD):
        source = root / name
        if not source.is_file():
            continue
        try:
            relative = source.relative_to(workspace).as_posix()
        except ValueError:
            entries.append(run_inputs.absolute('imported_cg_model', source, label=name))
        else:
            entries.append(run_inputs.store('imported_cg_model', relative, label=name, workspace_root=workspace))
    return entries


def prepare(run_dir, metadata):
    """Write the imported model's CG build and manifest. There is no AA stage, no mapping and no fit."""
    run_dir = Path(run_dir)
    record = _record(metadata)
    check = _require_passed(record)
    names, data = _names(record)
    bound = record.get('molecule_id')
    selected = metadata.get('molecule_id')
    if selected and selected != bound:
        raise ValueError(f'This imported CG model belongs to {bound}, not {selected}')
    settings = normalize_settings(metadata.get('settings'), metadata.get('profile'))
    devices.require(settings['mdrun_gpu'])
    source = cg_imports.folder(record['id'])

    stages = run_dir / 'stages'
    mapping = stages / '2_mapping'
    initial = stages / '3_initial_CG'
    sim = stages / '4_CG_sim'
    for directory in (mapping, initial, stages / '5_assessment'):
        directory.mkdir(parents=True, exist_ok=True)
    topology_bytes = (source / cg_imports.TOPOLOGY).read_bytes()
    coordinate_bytes = (source / cg_imports.COORDINATES).read_bytes()
    (mapping / 'mapped.gro').write_bytes(coordinate_bytes)
    (initial / names['final_itp']).write_bytes(topology_bytes)
    cg.write_simulation_inputs(sim, residue_name=names['residue_name'], final_itp=names['final_itp'],
                               settings=settings,
                               description=f'{names["residue_name"]} imported CG model in Martini water',
                               molecule_type=data['molecule_type'])

    references = [
        run_inputs.published('martini_force_field', martini3.relative(cg.MARTINI_FF),
                             label='Martini 3 force field (martini_v3.0.0.itp)'),
        run_inputs.published('martini_solvents', martini3.relative(cg.MARTINI_SOLVENTS),
                             label='Martini 3 solvents (martini_v3.0.0_solvents_v1.itp)'),
        *_artifact_entries(record),
    ]
    profile = metadata.get('profile') or 'standard'
    parameterization = {
        'kind': 'imported', 'imported_id': record['id'], 'name': record.get('name'),
        'molecule_id': bound, 'residue': names['residue_name'], 'molecule_type': data['molecule_type'],
        'topology_sha256': hashlib.sha256(topology_bytes).hexdigest(),
        'coordinates_sha256': hashlib.sha256(coordinate_bytes).hexdigest(),
        'preprocess_check': {'status': check.get('status'), 'checked_at': check.get('checked_at'),
                             'force_field': check.get('force_field')},
    }
    document = {
        'run_type': 'cg', 'workflow_version': VERSION, 'profile': profile,
        'execution_kind': 'cg-simulation',
        'molecule_id': bound, 'molecule_name': bound,
        'parameterization': parameterization,
        'cg_names': names,
        'settings': settings,
        'mdp_profiles': dict(MDP_PROFILES),
        'scientifically_validated': False,
        'limitations': [
            'The CG model is an imported ITP + GRO parameterization, not a model fitted to an atomistic trajectory '
            'of this molecule.',
            "The starting coordinates are the imported model's own coordinates, not a mapped AA trajectory.",
            f'The GROMACS preprocessing check passed; that checks that the parameters resolve, not scientific '
            f'validity. The CG assessment records skipped: {NO_REFERENCE}. No score and no SASA curve are produced.',
        ],
    }
    plan = [stage.name for stage in STAGE_DEFS]
    return protocol.finish_prepared_run(
        run_dir, stages, metadata=document, tools=tool_metadata(), plan=plan,
        environment=recorded_environment(), references=references,
        scripts={'CG simulation': SIMULATION_SCRIPT, 'CG assessment': ASSESSMENT_SCRIPT})


def _protocol_readiness(metadata):
    identifier = _imported_id(metadata)
    if not identifier:
        return protocol.blocked('imported_id is required to check an imported CG run')
    try:
        return readiness(identifier, metadata.get('molecule_id'))
    except (ValueError, KeyError) as exc:
        return protocol.blocked(str(exc))


def _protocol_prepare(run_dir, metadata):
    return prepare(run_dir, metadata)


PROTOCOL = protocol.Protocol(
    name='cg_imported',
    stage_contract=stage_contract,
    stages=stages,
    settings_specs=settings_specs,
    stage_defaults=stage_defaults,
    normalize_settings=normalize_settings,
    readiness=_protocol_readiness,
    prepare=_protocol_prepare,
    choice_specs=choice_specs,
)
