"""The replica protocol: a seed run's state, and the production-only replicas started from it.

The user's 2026-12-07 decision, in `docs/plans/2026-12-07-seed-and-replica-runs.md`: a pdc **seed** is the ordinary
chain with the `06_assessment` production leg set to the seed's duration, and a **replica** is one production-only run
that starts from that seed's final coordinates and topology with its own freshly drawn velocities.

What is pinned here is the contract the engine and the panel share: the panel's setting spellings translate onto the
builders' names, the stage list is role-aware without moving a single run, a seed's duration and skips are the plan's
own, and a replica copies the seed's bytes rather than reading them where they lie (the seed may be renamed later).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from dashboard import files, martini3, paths
from dashboard.execution import run_scripts
from detergent_pdc.execution.adapters import pdc

from tests.harness.pdc_fixtures import TEMPLATE_PATH, molecule_tree, prepared_run, settings_of

DETERGENT_ITP = '[ moleculetype ]\nDDM_CG 1\n\n[ atoms ]\n1 C1 1 DDM_CG DDM 1 0 72\n'


# --- the settings contract -----------------------------------------------------------------------------------------

def test_the_panel_spellings_reach_the_builders_names():
    numbers = pdc.normalize_settings({'pdc_protocol': 'seed', 'pdc_seed_ns': 7,
                                      'pdc_replica_ns': 42, 'pdc_replica_count': 3})

    assert numbers['protocol_role'] == 'seed'
    assert numbers['seed_ns'] == 7
    assert numbers['replica_ns'] == 42
    assert numbers['replica_count'] == 3 and isinstance(numbers['replica_count'], int)


def test_the_disagreeing_role_is_refused_by_the_adapter():
    with pytest.raises(ValueError, match='protocol_role must be one of'):
        pdc.normalize_settings({'pdc_protocol': 'family'})


def test_an_absent_role_is_the_single_run_and_leaves_no_key():
    """Every earlier pdc run named no role; its settings must not gain a value it never used."""
    numbers = pdc.normalize_settings({})

    assert 'protocol_role' not in numbers
    assert 'seed_ns' not in numbers and 'replica_ns' not in numbers
    assert pdc.SEED_NS_DEFAULT == 10 and pdc.REPLICA_NS_DEFAULT == 300 and pdc.REPLICA_COUNT_DEFAULT == 5


def test_the_queue_route_keeps_the_replica_protocol_keys():
    """`runs.py:queue` keeps only the keys an adapter advertises, so the panel's keys must be in that union."""
    kept = set(pdc.PROTOCOL.settings_specs()) | set(pdc.PROTOCOL.choice_specs())

    for key in ('pdc_protocol', 'pdc_seed_ns', 'pdc_replica_ns', 'pdc_replica_count',
                'seed_run_id', 'replica_index', 'replica_seed'):
        assert key in kept, f'{key} would be dropped before the job was created'
    assert pdc.PROTOCOL.choice_specs()['pdc_protocol'][1] == ('single', 'seed', 'replica')


# --- the role-aware stage list -----------------------------------------------------------------------------------

def test_a_replica_plan_is_its_one_production_stage():
    metadata = {'settings': {'protocol_role': 'replica'}}

    assert pdc.stages(metadata) == (pdc.REPLICA_STAGE,)
    assert pdc._plan(metadata) == [['Replica production', '06_replica/pdc_replica.sh']]
    plan, inputs, outputs = pdc.stage_contract(metadata)
    assert plan == [['Replica production', '06_replica/pdc_replica.sh']]
    assert inputs['Replica production'] == ['replica.mdp', 'start.gro', 'system.top', '../02_system/cg/']
    assert outputs['Replica production'] == ['prod/run.gro', 'prod/run.tpr', 'prod/run.xtc', 'prod/run.cpt']


def test_every_other_role_keeps_the_protocols_ten_stages():
    for metadata in ({}, {'settings': {}}, {'settings': {'protocol_role': 'single'}},
                     {'settings': {'protocol_role': 'seed'}}):
        assert pdc.stages(metadata) == pdc.STAGES, metadata
        assert pdc._plan(metadata) == [[stage.name, stage.relative] for stage in pdc.STAGES], metadata
    assert pdc.stage_contract({})[0] == [[stage.name, stage.relative] for stage in pdc.STAGES]


def test_the_replica_stage_declares_the_files_prepare_places():
    stage = pdc.stage_by_name('Replica production')

    assert stage.relative == '06_replica/pdc_replica.sh'
    assert stage.script == 'dashboard/execution/scripts/pdc_replica.sh'
    assert stage.checkpoint == 'prod/run.cpt'
    assert stage not in pdc.STAGES, 'a single run never runs the replica stage'


def test_the_replica_script_is_a_repository_file_of_this_workflow():
    stage = pdc.stage_by_name('Replica production')
    script = run_scripts.code_path(stage.script, root=pdc.__file__)

    assert script.is_file() and script.name == 'pdc_replica.sh'
    text = script.read_text()
    assert 'MDRUN_CONTINUE' in text, 'a resumed replica continues its own checkpoint'
    # The two warnings the replica's own start prints, plus one per non-bonded override row the seed's topology
    # states (the protein-water scale), so a scaled seed's replica is not refused for a deliberate override.
    assert 'grompp -f replica.mdp -p system.top -c start.gro -o prod/run.tpr -maxwarn "$(maxwarn 2)"' in text
    assert 'grompp_maxwarn' in text
    assert 'mdrun -deffnm prod/run' in text


# --- the seed role -------------------------------------------------------------------------------------------------

def _seed_settings(**extra):
    return {'pdc_seed': 20260930, 'aggregation_number': 8, 'remove_out_of_micelle': False, 'backmap': False,
            'pdc_protocol': 'seed', 'pdc_seed_ns': 10} | extra


def test_a_seed_production_leg_is_the_seed_duration_and_nothing_else(tmp_path):
    run = prepared_run(tmp_path, settings=_seed_settings())
    numbers = settings_of(run)
    manifest = json.loads((run / 'manifest.json').read_text())

    assert numbers['protocol_role'] == 'seed'
    assert numbers['seed_ns'] == 10 and numbers['assessment_ns'] == 10
    assert manifest['protocol_role'] == 'seed'
    # 10 ns at the 20 fs production step, with the default 900 ns extension NOT folded in.
    assessment = (run / 'inputs' / 'assessment.mdp').read_text()
    assert 'nsteps = 500000' in assessment


def test_a_seed_stops_after_its_production_leg(tmp_path):
    run = prepared_run(tmp_path, settings=_seed_settings())
    skipped = json.loads((run / 'manifest.json').read_text())['skipped_stages']

    assert set(skipped) >= {'CG extension MD', 'Final assessment'}
    assert all('stops after its production leg' in skipped[name] for name in ('CG extension MD', 'Final assessment'))
    assert 'Micelle assessment' in skipped, 'removal is off, so the existing rule still skips it'
    assert not (run / 'stages/08_extension').exists()
    assert not (run / 'stages/09_final_assessment').exists()
    assert (run / 'stages/06_assessment').is_dir(), 'the seed state is the production leg'
    # The plan still names the protocol's ten stages, so the run view keeps its layout.
    assert json.loads((run / 'manifest.json').read_text())['stage_plan'] == \
        [[stage.name, stage.relative] for stage in pdc.STAGES]


def test_a_seed_with_removal_on_still_skips_extension_and_final_assessment(tmp_path):
    run = prepared_run(tmp_path, settings=_seed_settings(remove_out_of_micelle=True))
    skipped = json.loads((run / 'manifest.json').read_text())['skipped_stages']

    assert 'Micelle assessment' not in skipped, 'a seed with removal on records the decision'
    assert 'CG extension MD' in skipped and 'Final assessment' in skipped
    assert not (run / 'stages/08_extension').exists()


def test_a_seed_keeps_its_automatic_analyses_in_this_slice(tmp_path):
    """No `automatic_analyses` flag is added: a seed's analyses are the engine resolver's, unchanged."""
    run = prepared_run(tmp_path, settings=_seed_settings())
    manifest = json.loads((run / 'manifest.json').read_text())

    assert 'automatic_analyses' not in manifest
    assert 'automatic_analyses' not in manifest['settings']


# --- the replica role ----------------------------------------------------------------------------------------------

def _seed_run(tmp_path, *, settings=None, directory='seed_run', status='completed'):
    """A completed seed run under a test workspace's `runs/`, with the production state its stages leave."""
    workspace = tmp_path / 'workspace'
    (workspace / 'runs').mkdir(parents=True, exist_ok=True)
    root = molecule_tree(tmp_path)
    run = workspace / 'runs' / directory
    with paths.use(paths.Paths(project_root=root, workspace=workspace)):
        pdc.prepare(run, protein='molecules/Swiss-Param/DDM/protein.pdb', template=TEMPLATE_PATH,
                    settings=_seed_settings(**(settings or {})), project_root=root)
    # The production leg's final state, the topology it wrote and the traffic the replica copies.
    stage = run / 'stages/06_assessment'
    (stage / 'prod').mkdir(parents=True, exist_ok=True)
    (stage / 'prod' / 'run.gro').write_text('seed final coordinates\n')
    martini = martini3.include('martini_v3.0.0.itp', stage)
    (stage / 'system.top').write_text(
        f'#include "../../inputs/detergent_CG.itp"\n'
        f'#include "{martini}"\n#include "../02_system/cg/molecule_0.itp"\n')
    (run / 'inputs' / 'detergent_CG.itp').write_text(DETERGENT_ITP)
    cg = run / pdc.SEED_PROTEIN_TREE
    (cg / 'nested').mkdir(parents=True, exist_ok=True)
    (cg / 'molecule_0.itp').write_text('[ moleculetype ]\nPROT 1\n')
    (cg / 'nested' / 'protein.top').write_text('#include "../molecule_0.itp"\n')
    manifest = json.loads((run / 'manifest.json').read_text())
    manifest['status'] = status
    (run / 'manifest.json').write_text(json.dumps(manifest))
    return run


def _prepare_replica(tmp_path, seed_run, *, settings=None, directory='seed_run_r1'):
    workspace = tmp_path / 'workspace'
    run = workspace / 'runs' / directory
    base = {'pdc_protocol': 'replica', 'seed_run_id': seed_run.name, 'replica_index': 1,
            'replica_count': 2, 'replica_seed': 101, 'replica_ns': 300}
    with paths.use(paths.Paths(project_root=tmp_path, workspace=workspace)):
        pdc.prepare(run, settings=base | (settings or {}), project_root=tmp_path)
    return run


def test_a_replica_copies_its_seed_state_and_runs_one_stage(tmp_path):
    seed = _seed_run(tmp_path)
    replica = _prepare_replica(tmp_path, seed)
    manifest = json.loads((replica / 'manifest.json').read_text())

    assert manifest['stage_plan'] == [['Replica production', '06_replica/pdc_replica.sh']]
    assert manifest['protocol_role'] == 'replica'
    assert manifest['settings']['seed_run_id'] == seed.name
    assert manifest['settings']['replica_index'] == 1 and manifest['settings']['replica_count'] == 2
    assert manifest['settings']['replica_seed'] == 101 and manifest['settings']['replica_ns'] == 300
    assert manifest['mdp_profiles'] == {'replica.mdp': 'pdc-replica-v1'}
    assert manifest['skipped_stages'] == {}, 'the one-stage plan is the whole run'
    # The stage directory holds every file the stage declares it reads.
    stage = replica / 'stages/06_replica'
    for relative in pdc.REPLICA_STAGE.inputs[:-1]:
        assert (stage / relative).is_file(), relative
    assert (replica / pdc.SEED_PROTEIN_TREE).is_dir()
    # The copies are the seed's bytes, and the replica reads its own.
    assert (stage / 'start.gro').read_text() == (seed / pdc.SEED_START_STRUCTURE).read_text()
    assert (stage / 'system.top').read_text() == (seed / pdc.SEED_TOPOLOGY).read_text()
    assert (replica / 'inputs' / 'detergent_CG.itp').read_text() == (seed / 'inputs' / 'detergent_CG.itp').read_text()
    assert (replica / pdc.SEED_PROTEIN_TREE / 'nested' / 'protein.top').is_file()


def test_every_copied_file_is_recorded_with_its_source_and_sha256(tmp_path):
    seed = _seed_run(tmp_path)
    replica = _prepare_replica(tmp_path, seed)
    record = json.loads((replica / 'inputs' / pdc.REPLICA_START_NAME).read_text())
    inputs = json.loads((replica / 'inputs' / 'inputs.json').read_text())['inputs']

    assert record['seed_run_id'] == seed.name
    assert {entry['path'] for entry in record['files']} == {
        'stages/06_replica/start.gro', 'stages/06_replica/system.top', 'inputs/detergent_CG.itp',
        'stages/02_system/cg/molecule_0.itp', 'stages/02_system/cg/nested/protein.top'}
    for entry in record['files']:
        copied = replica / entry['path']
        assert copied.is_file(), entry
        assert entry['sha256'] == files.sha256(copied), entry
        assert Path(entry['source']).is_file(), entry
        assert files.sha256(entry['source']) == entry['sha256'], 'the recorded digest is the seed bytes'
    recorded = {(entry['root'], entry['path']) for entry in inputs}
    assert ('run', f'inputs/{pdc.REPLICA_START_NAME}') in recorded
    assert ('run', 'inputs/detergent_CG.itp') in recorded


def test_the_copied_topology_resolves_from_the_replica_stage(tmp_path):
    seed = _seed_run(tmp_path)
    replica = _prepare_replica(tmp_path, seed)
    stage = replica / 'stages/06_replica'

    for line in (stage / 'system.top').read_text().splitlines():
        if line.strip().startswith('#include'):
            target = line.split('"')[1]
            assert (stage / target).resolve().is_file(), f'{line} does not resolve from {stage}'


def test_the_replica_mdp_draws_its_own_velocities_at_300_k(tmp_path):
    seed = _seed_run(tmp_path)
    replica = _prepare_replica(tmp_path, seed, settings={'replica_seed': 104, 'replica_ns': 300})
    mdp = {}
    for raw in (replica / 'stages/06_replica/replica.mdp').read_text().splitlines():
        line = raw.split(';', 1)[0].strip()
        if '=' in line:
            key, value = (part.strip() for part in line.split('=', 1))
            mdp[key.lower().replace('_', '-')] = value

    assert mdp['gen-vel'] == 'yes' and mdp['gen-temp'] == '300'
    assert mdp['gen-seed'] == '104' and mdp['ld-seed'] == '104'
    assert mdp['continuation'] == 'no', 'a replica starts a new trajectory rather than continuing the seed run'
    assert mdp['dt'] == '0.02'
    assert mdp['nsteps'] == str(round(300 * 1000 / 0.02)) == '15000000'
    assert mdp['pcoupl'] == 'parrinello-rahman', 'the seed production physics is the replica production physics'


def test_the_replica_inherits_the_seeds_production_physics_and_timestep(tmp_path):
    seed = _seed_run(tmp_path, settings={'pdc_production_ref_t': 310, 'nstxtcout': 250,
                                         'pdc_assessment_dt_fs': 25})
    replica = _prepare_replica(tmp_path, seed, settings={'replica_ns': 300})
    mdp = {}
    for raw in (replica / 'stages/06_replica/replica.mdp').read_text().splitlines():
        line = raw.split(';', 1)[0].strip()
        if '=' in line:
            key, value = (part.strip() for part in line.split('=', 1))
            mdp[key.lower().replace('_', '-')] = value

    assert mdp['ref-t'] == '310' and mdp['nstxtcout'] == '250'
    assert mdp['dt'] == '0.025'
    assert mdp['nsteps'] == str(round(300 * 1000 / 0.025))
    assert mdp['gen-seed'] == '101'


def test_the_replica_tools_record_names_only_the_tool_its_stage_runs(tmp_path):
    replica = _prepare_replica(tmp_path, _seed_run(tmp_path))

    assert set(json.loads((replica / 'manifest.json').read_text())['tools']) == {'gmx'}


def test_a_replicas_readiness_asks_about_the_seed_not_a_template(tmp_path):
    seed = _seed_run(tmp_path)
    workspace = tmp_path / 'workspace'

    with paths.use(paths.Paths(project_root=tmp_path, workspace=workspace)):
        ready = pdc.readiness(settings={'protocol_role': 'replica', 'seed_run_id': seed.name},
                              project_root=tmp_path)
        missing = pdc.readiness(settings={'protocol_role': 'replica', 'seed_run_id': 'no_such_seed'},
                                 project_root=tmp_path)

    assert ready['ready'] is True, ready['blockers']
    assert {check['label'] for check in ready['checks']} == {'Seed run', 'gmx'}
    assert missing['ready'] is False and any('not a run in this workspace' in blocker
                                             for blocker in missing['blockers'])


# --- the refusals --------------------------------------------------------------------------------------------------

def test_a_replica_refuses_a_seed_it_cannot_start_from(tmp_path):
    _seed_run(tmp_path)
    workspace = tmp_path / 'workspace'

    with paths.use(paths.Paths(project_root=tmp_path, workspace=workspace)):
        with pytest.raises(ValueError, match='needs the id of a seed run'):
            pdc.prepare(workspace / 'runs' / 'r0', settings={'pdc_protocol': 'replica',
                                                             'replica_index': 1, 'replica_seed': 1})
        with pytest.raises(ValueError, match='is not a run in this workspace'):
            pdc.prepare(workspace / 'runs' / 'r0', settings={'pdc_protocol': 'replica', 'seed_run_id': 'nope',
                                                             'replica_index': 1, 'replica_seed': 1})
        with pytest.raises(ValueError, match='needs the id of a seed run'):
            pdc.prepare(workspace / 'runs' / 'r0', settings={'pdc_protocol': 'replica', 'seed_run_id': '../seed',
                                                             'replica_index': 1, 'replica_seed': 1})


def test_a_replica_refuses_an_unfinished_seed(tmp_path):
    seed = _seed_run(tmp_path, status='running')
    workspace = tmp_path / 'workspace'

    with paths.use(paths.Paths(project_root=tmp_path, workspace=workspace)):
        with pytest.raises(ValueError, match='has not completed'):
            pdc.prepare(workspace / 'runs' / 'r0', settings={'pdc_protocol': 'replica', 'seed_run_id': seed.name,
                                                             'replica_index': 1, 'replica_seed': 1})


def test_a_replica_of_a_replica_is_refused(tmp_path):
    seed = _seed_run(tmp_path)
    replica = _prepare_replica(tmp_path, seed, directory='r1')
    workspace = tmp_path / 'workspace'

    with paths.use(paths.Paths(project_root=tmp_path, workspace=workspace)):
        with pytest.raises(ValueError, match='is not a seed run'):
            pdc.prepare(workspace / 'runs' / 'r2', settings={'pdc_protocol': 'replica', 'seed_run_id': replica.name,
                                                             'replica_index': 1, 'replica_seed': 1})


def test_a_replica_refuses_a_seed_missing_its_start_files(tmp_path):
    seed = _seed_run(tmp_path)
    (seed / pdc.SEED_START_STRUCTURE).unlink()
    workspace = tmp_path / 'workspace'

    with paths.use(paths.Paths(project_root=tmp_path, workspace=workspace)):
        with pytest.raises(ValueError, match='no production start coordinates'):
            pdc.prepare(workspace / 'runs' / 'r0', settings={'pdc_protocol': 'replica', 'seed_run_id': seed.name,
                                                             'replica_index': 1, 'replica_seed': 1})


def test_a_replica_refuses_a_symlinked_seed_file(tmp_path):
    seed = _seed_run(tmp_path)
    target = tmp_path / 'elsewhere.gro'
    target.write_text('not a real seed output\n')
    (seed / pdc.SEED_START_STRUCTURE).unlink()
    (seed / pdc.SEED_START_STRUCTURE).symlink_to(target)
    workspace = tmp_path / 'workspace'

    with paths.use(paths.Paths(project_root=tmp_path, workspace=workspace)):
        with pytest.raises(ValueError, match='no production start coordinates'):
            pdc.prepare(workspace / 'runs' / 'r0', settings={'pdc_protocol': 'replica', 'seed_run_id': seed.name,
                                                             'replica_index': 1, 'replica_seed': 1})


def test_a_replica_refuses_a_position_outside_its_family(tmp_path):
    seed = _seed_run(tmp_path)
    workspace = tmp_path / 'workspace'

    with paths.use(paths.Paths(project_root=tmp_path, workspace=workspace)):
        with pytest.raises(ValueError, match='cannot belong to a family of'):
            pdc.prepare(workspace / 'runs' / 'r0', settings={'pdc_protocol': 'replica', 'seed_run_id': seed.name,
                                                             'replica_index': 3, 'replica_count': 2,
                                                             'replica_seed': 1})


def test_a_replica_records_the_seeds_system_as_a_protein_run(tmp_path):
    """The analyses read `protein` and the detergent model from the replica's own manifest.

    A replica copies its seed's state, so it is the same system: an empty `protein` would make the structure analysis
    read the protein-free branch, and a dropped `detergent_model` would refuse the run for naming no residue.
    """
    seed = _seed_run(tmp_path)
    manifest = json.loads((seed / 'manifest.json').read_text())
    manifest['settings']['detergent_model'] = {'residue': 'DDM', 'beads': ['C1', 'C2']}
    manifest['settings']['tail_beads'] = ['C2']
    manifest['protein'] = 'molecules/Swiss-Param/DDM/protein.pdb'
    (seed / 'manifest.json').write_text(json.dumps(manifest))

    replica = _prepare_replica(tmp_path, seed)
    got = json.loads((replica / 'manifest.json').read_text())

    assert got['protein'] == 'molecules/Swiss-Param/DDM/protein.pdb'
    assert got['settings']['detergent_model'] == {'residue': 'DDM', 'beads': ['C1', 'C2']}
    assert got['settings']['tail_beads'] == ['C2']


def test_a_replicas_seed_detergent_model_is_copied_beside_its_topology(tmp_path):
    seed = _seed_run(tmp_path)
    (seed / 'inputs' / 'detergent_CG.json').write_text('{"residue": "DDM"}')

    replica = _prepare_replica(tmp_path, seed)

    assert (replica / 'inputs' / 'detergent_CG.json').read_text() == '{"residue": "DDM"}'
    record = json.loads((replica / 'inputs' / pdc.REPLICA_START_NAME).read_text())
    assert 'inputs/detergent_CG.json' in {entry['path'] for entry in record['files']}
