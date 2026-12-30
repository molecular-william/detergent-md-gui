"""GET /api/transfer/logp: compatible completed single-solvent runs paired into a log P table.

The run directories and job rows are built by hand the way the worker leaves them: a prepared manifest with the
transfer plan and a completed `transfer-free-energy` analysis carrying a schema-2 single-solvent report.
"""
import json
import math

import pytest

R = 8.314462618e-3
CUTOFFS = {'rlist': 1.35, 'rcoulomb': 1.1, 'rvdw': 1.1}
PROFILES = {'minimization': 'transfer-minimization-v1',
            'equilibration': 'transfer-equilibration-v4',
            'production': 'transfer-production-v4'}
SOFTCORE = {'sc_alpha': 0.5, 'sc_power': 1, 'sc_r_power': 6, 'sc_sigma': 0.3}


def solute(record='Maltose-mapping', revision=3, residue='MALT', topology='abc123'):
    return {'kind': 'own', 'record': record, 'revision': revision, 'residue': residue,
            'topology_sha256': topology, 'molecule_class': 'own', 'reference': None, 'imported_id': None}


def report(solvent='water', solvation=None, uncertainty=None, molecule='Maltose', temperature=300.0,
           revision=3, topology='abc123', schema=2):
    if solvation is None:
        solvation = -75.32 if solvent == 'water' else -100.95
    if uncertainty is None:
        uncertainty = 4.83 if solvent == 'water' else 2.45
    return {'schema_version': schema, 'solvent': solvent, 'temperature_k': temperature,
            'decoupling_work_kj_mol': -solvation, 'solvation_kj_mol': solvation,
            'uncertainty_kj_mol': uncertainty, 'molecule_id': molecule,
            'lambdas': [0.0, 0.5, 1.0], 'softcore': dict(SOFTCORE), 'cutoffs': dict(CUTOFFS),
            'mdp_profiles': dict(PROFILES),
            'solute': solute(revision=revision, topology=topology)}


def plan(solvent='water', *, molecule='Maltose', box_nm=6.0, production_ps=20000.0, equilibration_ps=500.0,
         temperature=300.0):
    return {'schema_version': 2, 'molecule_id': molecule, 'solvent': solvent, 'temperature_k': temperature,
            'box_nm': box_nm, 'production_ps': production_ps, 'equilibration_ps': equilibration_ps,
            'lambdas': [0.0, 0.5, 1.0], 'softcore': dict(SOFTCORE), 'cutoffs': dict(CUTOFFS),
            'mdp_profiles': dict(PROFILES),
            'molecule': {'record': 'Maltose-mapping', 'revision': 3, 'residue': 'MALT',
                         'topology_sha256': 'abc123'}}


def publish(dashboard, run_id, *, solvent='water', molecule='Maltose', job_status='completed',
            task_status='completed', schema=2, task_result=True, write_result_json=False,
            created='2026-12-01T00:00:00+08:00', ended_at=None, solvation=None, uncertainty=None,
            revision=3, topology='abc123', temperature=300.0, box_nm=6.0, production_ps=20000.0,
            equilibration_ps=500.0, with_analysis=True):
    run_dir = dashboard.coordinator.RUNS / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / 'manifest.json').write_text(json.dumps({
        'transfer_plan': plan(solvent, molecule=molecule, box_nm=box_nm, production_ps=production_ps,
                              equilibration_ps=equilibration_ps, temperature=temperature)}))
    analyses = []
    if with_analysis:
        task = {'id': f'task-{run_id}', 'kind': 'transfer-free-energy', 'status': task_status,
                'created_at': created, 'ended_at': ended_at or created,
                'directory': 'analyses/transfer-free-energy/0001-20261201'}
        published = report(solvent, solvation=solvation, uncertainty=uncertainty, molecule=molecule,
                           temperature=temperature, revision=revision, topology=topology, schema=schema)
        if task_result and task_status == 'completed':
            task['result'] = published
        elif write_result_json:
            attempt = run_dir / task['directory']
            attempt.mkdir(parents=True, exist_ok=True)
            (attempt / 'result.json').write_text(json.dumps(
                {'result': published, 'output_directory': 'output'}))
        analyses.append(task)
    dashboard.coordinator.database().insert(
        {'id': run_id, 'label': f'{molecule} thermodynamic integration in {solvent}',
         'detergent': molecule, 'run_type': 'transfer', 'status': job_status, 'stage': 'complete',
         'created': created, 'ended_at': ended_at or created,
         'settings': {'transfer_solvent': solvent}, 'analyses': analyses})


def pair(dashboard, molecule='Maltose', *, water_id='water-run', octanol_id='octanol-run',
         revision=3, topology='abc123'):
    publish(dashboard, water_id, solvent='water', molecule=molecule, revision=revision, topology=topology)
    publish(dashboard, octanol_id, solvent='octanol', molecule=molecule, revision=revision, topology=topology)


def test_the_logp_endpoint_pairs_water_to_octanol_with_the_documented_shape(dashboard):
    pair(dashboard)
    response = dashboard.client.get('/api/transfer/logp')
    assert response.status_code == 200, response.get_data(as_text=True)
    body = response.get_json()

    assert body['filters'] == {
        'solvent_from': 'water', 'solvent_to': 'octanol', 'molecule': None,
        'solvent_options': [
            {'id': 'water', 'label': 'Water', 'residue': 'W', 'placement': 'insane'},
            {'id': 'octanol', 'label': 'Octanol', 'residue': 'OCO', 'placement': 'gmx insert-molecules'},
        ],
        'molecule_options': ['Maltose'],
    }
    assert body['total'] == 1
    assert body['sign_convention'] == (
        'dG(solvent_from -> solvent_to) = F_solv(to) - F_solv(from); logP = -dG / (2.303 R T)')
    row = body['rows'][0]
    assert row['molecule'] == 'Maltose'
    assert row['solvents'] == {'from': 'water', 'to': 'octanol'}
    assert row['temperature_k'] == 300.0
    assert row['dG_kj_mol'] == pytest.approx(-25.63)
    assert row['uncertainty_kj_mol'] == pytest.approx(math.hypot(4.83, 2.45))
    assert row['logp'] == pytest.approx(25.63 / (2.303 * R * 300.0)) and row['logp'] > 0
    assert row['latest'] is True
    assert row['sign_convention'] == body['sign_convention']
    assert row['solute']['kind'] == 'own' and row['solute']['revision'] == 3
    assert row['protocol']['lambdas'] == [0.0, 0.5, 1.0]
    assert row['protocol']['sc_alpha'] == 0.5 and row['protocol']['sc_sigma'] == 0.3
    assert row['protocol']['mdp_profiles'] == PROFILES
    assert row['runs']['from'] == {
        'id': 'water-run', 'label': 'Maltose thermodynamic integration in water', 'solvent': 'water',
        'solvation_kj_mol': -75.32, 'uncertainty_kj_mol': 4.83, 'box_nm': 6.0,
        'production_ps': 20000.0, 'equilibration_ps': 500.0}
    assert row['runs']['to']['id'] == 'octanol-run'
    assert row['runs']['to']['solvation_kj_mol'] == -100.95


def test_reversing_the_ordered_pair_flips_the_sign_of_dg_and_logp(dashboard):
    pair(dashboard)
    forward = dashboard.client.get('/api/transfer/logp').get_json()['rows'][0]
    response = dashboard.client.get('/api/transfer/logp?solvent_from=octanol&solvent_to=water')
    assert response.status_code == 200
    body = response.get_json()
    assert body['filters']['solvent_from'] == 'octanol' and body['filters']['solvent_to'] == 'water'
    row = body['rows'][0]
    assert row['solvents'] == {'from': 'octanol', 'to': 'water'}
    assert row['dG_kj_mol'] == pytest.approx(-forward['dG_kj_mol'])
    assert row['dG_kj_mol'] == pytest.approx(25.63)
    assert row['logp'] == pytest.approx(-forward['logp'])
    assert row['runs']['from']['id'] == 'octanol-run' and row['runs']['to']['id'] == 'water-run'


def test_the_molecule_filter_narrows_rows_but_not_the_options(dashboard):
    pair(dashboard, 'Maltose', water_id='m-water', octanol_id='m-octanol')
    pair(dashboard, 'SUCR', water_id='s-water', octanol_id='s-octanol')
    everything = dashboard.client.get('/api/transfer/logp').get_json()
    assert everything['total'] == 2
    assert everything['filters']['molecule_options'] == ['Maltose', 'SUCR']

    filtered = dashboard.client.get('/api/transfer/logp?molecule=Maltose').get_json()
    assert filtered['filters']['molecule'] == 'Maltose'
    assert filtered['total'] == 1
    assert filtered['rows'][0]['molecule'] == 'Maltose'
    assert filtered['filters']['molecule_options'] == ['Maltose', 'SUCR']

    unknown = dashboard.client.get('/api/transfer/logp?molecule=Unknown').get_json()
    assert unknown['rows'] == [] and unknown['total'] == 0
    assert unknown['filters']['molecule_options'] == ['Maltose', 'SUCR']


def test_every_compatible_pairing_is_listed_and_latest_only_keeps_the_newest(dashboard):
    publish(dashboard, 'w-old', solvent='water', created='2026-11-01T00:00:00+08:00')
    publish(dashboard, 'w-new', solvent='water', created='2026-11-03T00:00:00+08:00',
            ended_at='2026-11-03T00:00:00+08:00')
    publish(dashboard, 'o-old', solvent='octanol', created='2026-11-02T00:00:00+08:00',
            ended_at='2026-11-02T00:00:00+08:00')
    publish(dashboard, 'o-new', solvent='octanol', created='2026-11-04T00:00:00+08:00',
            ended_at='2026-11-04T00:00:00+08:00')

    body = dashboard.client.get('/api/transfer/logp').get_json()
    pairs = {(row['runs']['from']['id'], row['runs']['to']['id']) for row in body['rows']}
    assert pairs == {('w-old', 'o-old'), ('w-old', 'o-new'), ('w-new', 'o-old'), ('w-new', 'o-new')}
    assert body['total'] == 4
    latest = [row for row in body['rows'] if row['latest']]
    assert len(latest) == 1
    assert (latest[0]['runs']['from']['id'], latest[0]['runs']['to']['id']) == ('w-new', 'o-new')

    only = dashboard.client.get('/api/transfer/logp?latest_only=1').get_json()
    assert only['total'] == 1
    assert only['rows'][0]['runs']['from']['id'] == 'w-new'
    assert only['rows'][0]['runs']['to']['id'] == 'o-new'
    assert only['filters']['solvent_from'] == 'water'


def test_differing_box_and_duration_are_shown_on_the_two_sides(dashboard):
    publish(dashboard, 'w', solvent='water', box_nm=6.0, production_ps=20000.0, equilibration_ps=500.0)
    publish(dashboard, 'o', solvent='octanol', box_nm=8.0, production_ps=25000.0, equilibration_ps=1000.0)
    row = dashboard.client.get('/api/transfer/logp').get_json()['rows'][0]
    assert row['runs']['from']['box_nm'] == 6.0 and row['runs']['to']['box_nm'] == 8.0
    assert row['runs']['from']['production_ps'] == 20000.0
    assert row['runs']['to']['production_ps'] == 25000.0
    assert row['runs']['from']['equilibration_ps'] == 500.0
    assert row['runs']['to']['equilibration_ps'] == 1000.0


def test_running_failed_incompatible_and_legacy_runs_are_omitted(dashboard):
    publish(dashboard, 'good-water', solvent='water')
    publish(dashboard, 'good-octanol', solvent='octanol')
    publish(dashboard, 'running-water', solvent='water', job_status='running', created='2026-12-05T00:00:00+08:00')
    publish(dashboard, 'failed-analysis', solvent='water', task_status='failed',
            created='2026-12-05T00:00:00+08:00')
    publish(dashboard, 'skipped-analysis', solvent='water', task_status='skipped',
            created='2026-12-05T00:00:00+08:00')
    publish(dashboard, 'legacy-output', solvent='water', schema=1, created='2026-12-05T00:00:00+08:00')
    publish(dashboard, 'other-revision', solvent='water', revision=9, created='2026-12-05T00:00:00+08:00')
    publish(dashboard, 'other-topology', solvent='water', topology='different',
            created='2026-12-05T00:00:00+08:00')
    publish(dashboard, 'different-temperature', solvent='water', temperature=310.0,
            created='2026-12-05T00:00:00+08:00')
    publish(dashboard, 'no-analysis', solvent='water', with_analysis=False,
            created='2026-12-05T00:00:00+08:00')

    body = dashboard.client.get('/api/transfer/logp').get_json()
    assert body['total'] == 1
    row = body['rows'][0]
    assert row['runs']['from']['id'] == 'good-water'
    assert row['runs']['to']['id'] == 'good-octanol'


def test_a_published_result_json_is_read_when_the_job_record_has_none(dashboard):
    publish(dashboard, 'water-from-file', solvent='water', task_result=False, write_result_json=True)
    publish(dashboard, 'octanol-from-file', solvent='octanol', task_result=False, write_result_json=True)
    body = dashboard.client.get('/api/transfer/logp').get_json()
    assert body['total'] == 1
    assert body['rows'][0]['dG_kj_mol'] == pytest.approx(-25.63)


def test_the_newest_completed_attempt_is_the_one_read(dashboard):
    publish(dashboard, 'water-run', solvent='water')
    publish(dashboard, 'octanol-run', solvent='octanol')
    job = dashboard.coordinator.lookup('octanol-run')
    older = job['analyses'][0]
    newer = dict(older, id='task-newer', ended_at='2026-12-02T00:00:00+08:00',
                 directory='analyses/transfer-free-energy/0002-20261202',
                 result=report('octanol', solvation=-90.0, uncertainty=1.0))
    job['analyses'].append(newer)
    dashboard.coordinator.database().update('octanol-run', analyses=job['analyses'])
    row = dashboard.client.get('/api/transfer/logp').get_json()['rows'][0]
    assert row['runs']['to']['solvation_kj_mol'] == -90.0
    assert row['dG_kj_mol'] == pytest.approx(-14.68)


def test_equal_or_unknown_solvents_and_bad_latest_only_are_refused(dashboard):
    pair(dashboard)
    same = dashboard.client.get('/api/transfer/logp?solvent_from=water&solvent_to=water')
    assert same.status_code == 400
    assert 'two different solvents' in same.get_json()['error']
    unknown = dashboard.client.get('/api/transfer/logp?solvent_from=benzene&solvent_to=octanol')
    assert unknown.status_code == 400
    assert 'water, octanol' in unknown.get_json()['error']
    bad_flag = dashboard.client.get('/api/transfer/logp?latest_only=maybe')
    assert bad_flag.status_code == 400
    assert 'latest_only' in bad_flag.get_json()['error']
