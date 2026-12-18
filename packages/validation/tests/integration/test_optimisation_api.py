"""The Optimisation route: rounds grouped by revision and the already-published term readings."""
from __future__ import annotations

import json
import math

from dashboard.models.bonded import parameterization

from tests.harness.support import parameterization_mapping, parameterization_revision
from tests.harness.validation_fixtures import publish_ff, save_mapping

TOPOLOGY = (
    '[ moleculetype ]\nMOL 1\n\n[ atoms ]\n'
    '1 C1 1 MOL B01 1 0 72\n2 C1 1 MOL B02 2 0 72\n3 C1 1 MOL B03 3 0 72\n'
    '4 C1 1 MOL B04 4 0 72\n5 C1 1 MOL B05 5 0 72\n\n'
    '[ constraints ]\n1 2 1 0.30\n\n'
    '[ bonds ]\n2 5 1 0.41 3200\n\n'
    '[ angles ]\n1 2 5 1 105 25\n2 5 4 1 112 25\n\n'
    '[ dihedrals ]\n1 2 5 4 1 5 10 1\n'
)


def histogram(centres, width):
    x = list(range(-179, 181, 2))
    density = []
    for angle in x:
        total = 0.0
        for centre in centres:
            delta = (angle - centre + 180.0) % 360.0 - 180.0
            total += math.exp(-0.5 * (delta / width) ** 2)
        density.append(total)
    return {'x': x, 'density': density}


COMPARISON = {'terms': [
    {'section': 'bonds', 'atoms': [1, 4], 'compared': True,
     'aa': {'mean': 0.410, 'std': 0.010, 'stderr': 0.001},
     'cg': {'mean': 0.418, 'std': 0.0116, 'stderr': 0.001},
     'overlap': 0.62, 'wasserstein': 0.018},
    {'section': 'angles', 'atoms': [0, 1, 4], 'compared': True,
     'aa': {'mean': 105.0, 'std': 5.0, 'stderr': 0.2},
     'cg': {'mean': 109.5, 'std': 5.25, 'stderr': 0.2},
     'overlap': 0.71, 'wasserstein': 2.1},
    {'section': 'angles', 'atoms': [1, 4, 3], 'compared': True,
     'aa': {'mean': 112.4, 'std': 4.0, 'stderr': 1.0},
     'cg': {'mean': 112.4, 'std': 4.0, 'stderr': 1.0},
     'overlap': 0.88, 'wasserstein': 0.8},
    {'section': 'dihedrals', 'atoms': [0, 1, 4, 3], 'compared': True,
     'aa': {'mean': 150.0, 'std': 20.0, 'stderr': 1.0},
     'cg': {'mean': -150.0, 'std': 20.0, 'stderr': 1.0},
     'overlap': 0.58, 'wasserstein': 12.4},
]}

FF = {'terms': [
    {'section': 'bonds', 'beads': ['B02', 'B05'],
     'reference': histogram([0.41], 0.01), 'simulated': histogram([0.418], 0.012),
     'hellinger': 0.41, 'ff_score': 0.5},
    {'section': 'angles', 'beads': ['B01', 'B02', 'B05'],
     'reference': histogram([105.0], 5.0), 'simulated': histogram([109.5], 5.2),
     'hellinger': 0.34, 'ff_score': 0.4},
    {'section': 'angles', 'beads': ['B02', 'B05', 'B04'],
     'reference': histogram([112.4], 4.0), 'simulated': histogram([112.4], 4.0),
     'hellinger': 0.18, 'ff_score': 0.2},
    {'section': 'dihedrals', 'beads': ['B01', 'B02', 'B05', 'B04'],
     'reference': histogram([-60.0, 60.0], 14.0),
     'simulated': histogram([-55.0, 65.0], 18.0),
     'hellinger': 0.47, 'ff_score': 0.55},
]}

DIHEDRAL_FIT = {'rows': [{
    'beads': ['B01', 'B02', 'B05', 'B04'],
    'fit': {'terms': 1, 'dihedrals': [{'multiplicity': 1, 'force_constant_kj_mol': 11.2, 'phase_deg': -193.0}]},
    'ours': {'phase_deg': 5.0, 'force_constant': 10.0, 'multiplicity': 1},
    'multiplicities_agree': True,
}]}


def record(dashboard):
    mapping = parameterization_mapping(name='Optimisation model', beads=[{'name': f'B{index:02d}'} for index in range(1, 6)])
    name = parameterization.address(mapping)
    first = parameterization.save(mapping, parameterization_revision(
        topology=TOPOLOGY, terms={'bonds': 1, 'angles': 2, 'dihedrals': 1}))
    parameterization.save(mapping, parameterization_revision(
        topology=TOPOLOGY, base_revision=first['revision'],
        selection=[{'kind': 'bonds', 'beads': ['B02', 'B05']}],
        terms={'bonds': 1, 'angles': 2, 'dihedrals': 1}))
    return name


def add_run(dashboard, jid, name, revision, *, label='Maltose-CG-verification-rev2', **overrides):
    block = overrides.pop('parameterization', {'kind': 'revision', 'mapping': name, 'revision': revision})
    run_type = overrides.pop('run_type', 'cg')
    settings = overrides.pop('settings', {'cg_production_ps': 20000, 'temperature_k': 300})
    run = dashboard.coordinator.RUNS / jid
    run.mkdir(parents=True, exist_ok=True)
    (run / 'manifest.json').write_text(json.dumps({
        'run_type': run_type, 'parameterization': block, 'settings': settings}))
    job = {'id': jid, 'label': label, 'detergent': 'Maltose', 'method': 'fast_forward', 'run_type': run_type,
           'profile': 'standard', 'molecule_id': 'Maltose', 'status': 'completed', 'stage': 'complete',
           'created': dashboard.coordinator.now(), 'settings': settings, 'parameterization': block,
           **overrides}
    dashboard.coordinator.database().insert(job)
    return job


def publish_consistency(dashboard, jid, payload=None):
    attempt = dashboard.coordinator.RUNS / jid / 'analyses/mapping-consistency/0001-20261001'
    output = attempt / 'output/abc123/analysis'
    output.mkdir(parents=True)
    (output / 'mapping_consistency.json').write_text(json.dumps(payload if payload is not None else COMPARISON))
    (attempt / 'result.json').write_text(json.dumps(
        {'result': {'artifact': 'analysis/mapping_consistency.json', 'comparison': 'AA vs CG'},
         'output_directory': 'output/abc123', 'wall_seconds': 1.0}))


def publish_sasa(dashboard, jid, aa=None, cg=None):
    stage = dashboard.coordinator.RUNS / jid / 'stages/6_SASA'
    for folder, name, values in (('AA', 'SASA-AA.xvg', aa), ('CG', 'SASA-CG.xvg', cg)):
        if values is None:
            continue
        (stage / folder).mkdir(parents=True, exist_ok=True)
        rows = '\n'.join(f'{index * 10}.0 {value}' for index, value in enumerate(values))
        (stage / folder / name).write_text(f'# sampled SASA\n@ s0 legend "Total"\n{rows}\n')


def publish_dihedral_fit(dashboard, jid, payload=None):
    attempt = dashboard.coordinator.RUNS / jid / 'analyses/dihedral-fit/0001-20261001'
    output = attempt / 'output/abc123'
    output.mkdir(parents=True)
    (output / 'dihedral-fit.json').write_text(json.dumps(payload if payload is not None else DIHEDRAL_FIT))
    (attempt / 'result.json').write_text(json.dumps(
        {'result': payload if payload is not None else DIHEDRAL_FIT, 'output_directory': 'output/abc123'}))


def test_the_optimisation_route_reads_one_round_and_its_published_terms(dashboard):
    name = record(dashboard)
    add_run(dashboard, 'abc123abc123', name, 2)
    publish_consistency(dashboard, 'abc123abc123')
    publish_ff(dashboard, 'abc123abc123', FF)
    publish_dihedral_fit(dashboard, 'abc123abc123')
    # A run that fitted its own terms and a reference run are not verification runs of this model.
    add_run(dashboard, 'def456def456', name, 2, parameterization=None)
    add_run(dashboard, 'a1b2c3d4e5f6', name, None,
            parameterization={'kind': 'reference', 'mapping': name})

    response = dashboard.client.get('/api/parameterization/optimisation/' + name)

    assert response.status_code == 200, response.get_data(as_text=True)
    body = response.json
    assert body['parameterization'] == name
    assert body['current'] == 2
    assert [revision['revision'] for revision in body['revisions']] == [2, 1]
    by_revision = {item['revision']: item for item in body['revisions']}
    assert by_revision[1]['runs'] == []
    runs = by_revision[2]['runs']
    assert [run['id'] for run in runs] == ['abc123abc123']
    run = runs[0]
    assert run['production_ns'] == 20.0 and run['temperature_k'] == 300.0
    assert run['settings'] == {'cg_production_ps': 20000, 'temperature_k': 300}
    assert run['analysis_states'] == {
        'mapping-consistency': 'published', 'ff-interactions': 'published', 'dihedral-fit': 'published'}
    assert run['summary']['mean_overlap'] == round((0.62 + 0.71 + 0.88 + 0.58) / 4, 4)
    assert len(run['terms']) == 5
    constraint, bond, angle, quiet_angle, dihedral = run['terms']
    assert constraint['kind'] == 'constraints' and constraint['parameters'] == ['0.30']
    assert constraint['mapping_consistency_note'] is None and constraint['ff_interactions_note'] is None
    assert [hint['text'] for hint in bond['hints']] == ['centre shifted', 'wider']
    assert [hint['text'] for hint in angle['hints']] == ['centre shifted']
    assert quiet_angle['hints'] == []
    assert abs(dihedral['centre_aa']) < 10
    assert dihedral['peak_shift_deg'] >= 5.0
    assert dihedral['dihedral_fit']['fit']['dihedrals'][0]['force_constant_kj_mol'] == 11.2


def test_the_sasa_box_summaries_read_both_sampled_series_and_state_a_missing_side(dashboard):
    name = record(dashboard)
    add_run(dashboard, 'abc123abc123', name, 2)
    publish_sasa(dashboard, 'abc123abc123', aa=[5.0, 6.0, 7.0, 8.0, 9.0],
                 cg=[6.0, 6.5, 7.0, 7.5, 8.0])
    add_run(dashboard, 'def456def456', name, 2)
    publish_sasa(dashboard, 'def456def456', aa=[5.0, 5.5, 6.0])
    add_run(dashboard, 'a1b2c3d4e5f6', name, 1)

    response = dashboard.client.get('/api/parameterization/optimisation/' + name)

    assert response.status_code == 200, response.get_data(as_text=True)
    by_run = {run['id']: run for revision in response.json['revisions'] for run in revision['runs']}
    sasa = by_run['abc123abc123']['sasa']
    assert sasa['available'] is True and sasa['unit'] == 'nm²'
    assert sasa['aa'] == {'frames': 5, 'min': 5.0, 'q1': 6.0, 'median': 7.0, 'q3': 8.0, 'max': 9.0}
    assert sasa['cg'] == {'frames': 5, 'min': 6.0, 'q1': 6.5, 'median': 7.0, 'q3': 7.5, 'max': 8.0}
    partial = by_run['def456def456']['sasa']
    assert partial['available'] is False and 'CG run' in partial['reason']
    absent = by_run['a1b2c3d4e5f6']['sasa']
    assert absent['available'] is False
    assert 'AA reference' in absent['reason'] and 'CG run' in absent['reason']


def test_a_run_without_published_records_states_the_missing_side_and_keeps_the_term_rows(dashboard):
    name = record(dashboard)
    add_run(dashboard, 'abc123abc123', name, 2,
            analyses=[{'id': 'a1', 'kind': 'mapping-consistency', 'status': 'running'},
                      {'id': 'a2', 'kind': 'ff-interactions', 'status': 'failed'}])

    response = dashboard.client.get('/api/parameterization/optimisation/' + name)

    run = response.json['revisions'][0]['runs'][0]
    assert run['analysis_states'] == {
        'mapping-consistency': 'running', 'ff-interactions': 'failed', 'dihedral-fit': 'absent'}
    assert run['summary'] == {'mean_overlap': None, 'mean_hellinger': None}
    assert len(run['terms']) == 5
    assert all(term['hints'] == [] for term in run['terms'])
    assert 'no mapping-consistency' in run['terms'][1]['mapping_consistency_note']
    assert 'no ff-interactions' in run['terms'][1]['ff_interactions_note']


def test_an_unknown_parameterization_is_404_and_the_model_detail_carries_fit_options_and_coordinates(dashboard):
    missing = dashboard.client.get('/api/parameterization/optimisation/no-such-model')
    assert missing.status_code == 404
    assert 'has revisions' in missing.get_json()['error']

    saved = save_mapping(dashboard, 'Maltose')
    response = dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    assert response.status_code == 201, response.get_data(as_text=True)
    model = dashboard.client.get('/api/parameterization/model/' + saved['file']).json
    revision = model['record']['revisions'][0]
    assert isinstance(revision['options'], dict)
    assert isinstance(revision['has_coordinates'], bool)
    stored = parameterization.one(saved['parameterization_name'])['current']
    assert revision['revision_sha256'] == parameterization.revision_sha256(stored)
    assert revision['parameters_editable'] is True
    assert revision['save_in_place_reason'] == 'an automatic initial parameterization is saved as a new revision'
    assert revision['terms'][0]['id'], 'the panel edits terms by their stored ids'


def test_an_initial_revisions_constraint_can_be_saved_as_a_new_revision(dashboard):
    saved = save_mapping(dashboard, 'Maltose')
    file = saved['file']
    initial = dashboard.client.post('/api/parameterization/initial', json={'mapping_file': file})
    assert initial.status_code == 201, initial.get_data(as_text=True)
    revision = initial.json['model']['record']['revisions'][0]
    constraint = next(term for term in revision['terms'] if term['kind'] == 'constraints')

    response = dashboard.client.post(
        f"/api/bonded-parameterizations/{saved['parameterization_name']}/terms",
        json={'mode': 'new', 'revision': 1, 'expected_revision': 1,
              'expected_sha256': revision['revision_sha256'],
              'terms': [{'id': constraint['id'], 'parameters': [0.35]}]})

    assert response.status_code == 200, response.get_data(as_text=True)
    stored = response.json['current']
    assert stored['revision'] == 2 and stored['engine'] == 'initial'
    assert {row['id']: row['after'] for row in stored['edited_terms']}[constraint['id']] == [0.35]
    assert {row['id']: row['source'] for row in stored['sources']}[constraint['id']] == 'manual'

def test_a_cg_verification_preset_round_trips_through_the_preset_store(dashboard):
    client = dashboard.client
    settings = {
        'cg_equil_ps': 2000, 'cg_production_ps': 20000, 'temperature_k': 300,
        'cg_equil_dt_fs': 10, 'cg_production_dt_fs': 20,
        'output_interval_ps': 10, 'cg_seed': 42, 'mdrun_ntomp': 4,
        'mdrun_ranks': 1, 'mdrun_cpt': 10,
    }
    saved = client.post('/api/setting-presets', json={
        'name': 'Quick verification', 'run_type': 'cg', 'kind': 'revision', 'settings': settings})
    assert saved.status_code == 201, saved.data
    preset = saved.get_json()['preset']
    assert preset['run_type'] == 'cg'
    for key, value in settings.items():
        assert preset['settings'][key] == value
    listed = client.get('/api/setting-presets?run_type=cg').get_json()
    assert [item['name'] for item in listed['presets']] == ['Quick verification']
