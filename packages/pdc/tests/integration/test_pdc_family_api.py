"""The seed's replica family: the rows, each replica's structure record, and the convergence summary.

A family is rows linked by `seed_run_id`, so the route's contract is read from the database plus the published
attempts the records wrote. The tests construct both: a seed, its replicas, and (for the last cases) a convergence
record in the shape `analysis/worker` leaves behind. The record is a summary the panel can draw, so the assertions
pin what travels -- last-window means, RDF peaks and the figure path -- and that the per-bin series does not.
"""
from __future__ import annotations

import json

import pytest

TEMPLATE = 'molecules/Swiss-Param/DDM/micelle_template.json'
SEED = 'seedaaaaaaaa'


def seed_job(seed_id=SEED, *, role='seed', status='completed', ns=10, molecule='DDM',
             protein='molecules/1qj8/1qj8.pdb', label='DDM seed 10ns', analyses=None):
    return {'id': seed_id, 'run_type': 'pdc', 'status': status, 'protocol_role': role,
            'settings': {'seed_ns': ns}, 'molecule_id': molecule, 'protein': protein,
            'template': TEMPLATE, 'label': label, 'created': '2026-12-07T09:00:00+00:00',
            'analyses': analyses or []}


def replica_job(seed_id, replica_id, *, index=1, count=2, status='completed', structure='completed',
                seed_value=None, ns=300, analyses=None):
    return {'id': replica_id, 'run_type': 'pdc', 'status': status, 'protocol_role': 'replica',
            'seed_run_id': seed_id, 'replica_index': index, 'replica_count': count,
            'replica_seed': seed_value if seed_value is not None else 100 + index,
            'replica_ns': ns, 'label': f'DDM seed 10ns r{index}',
            'settings': {'replica_index': index, 'replica_count': count,
                         'replica_seed': seed_value if seed_value is not None else 100 + index,
                         'replica_ns': ns},
            'analyses': analyses if analyses is not None else
                        ([{'kind': 'pdc-structure', 'status': structure}] if structure else [])}


def insert(dashboard, *jobs):
    for job in jobs:
        dashboard.coordinator.database().insert(job)


def publish(dashboard, run_id, kind, artifact, record, attempt='0001-20260101', output='output/abc123'):
    """An immutable attempt exactly as the analysis worker leaves one behind."""
    directory = dashboard.coordinator.RUNS / run_id / 'analyses' / kind / attempt
    (directory / output).mkdir(parents=True)
    (directory / output / artifact).write_text(json.dumps(record))
    (directory / 'result.json').write_text(json.dumps(
        {'result': record, 'output_directory': output, 'wall_seconds': 3.5}))


def structure_record():
    return {'kind': 'pdc-structure', 'schema_version': 3,
            'shape_nm': {'rg': {'mean': 2.52, 'sem': 0.01}},
            'aggregation': {'largest_mean': 43.0},
            'protein_present': True, 'scientifically_validated': False}


def convergence_record(*, figure=True):
    return {
        'schema_version': 1, 'kind': 'pdc-convergence', 'created_at': '2026-12-07T13:00:00+00:00',
        'seed': {'id': SEED, 'label': 'DDM seed 10ns', 'ns': 10},
        'replicas': [{'id': 'replicaaaa01', 'label': 'seed r1', 'index': 1, 'count': 2,
                      'velocity_seed': 101, 'ns': 300},
                     {'id': 'replicaaaa02', 'label': 'seed r2', 'index': 2, 'count': 2,
                      'velocity_seed': 102, 'ns': 300}],
        'observables': {
            'rg_nm': {'label': 'Radius of gyration', 'unit': 'nm',
                      'whole_leg': {'ensemble': {'mean': 2.51, 'sem': 0.02, 'count': 2}},
                      'last_window': {'start_ns': 240.0, 'end_ns': 300.0, 'fraction': 0.1,
                                      'replicas': {'replicaaaa01': 2.52, 'replicaaaa02': 2.49},
                                      'ensemble': {'mean': 2.505, 'sem': 0.015, 'count': 2}},
                      'series': {'time_ns': [1.0, 2.0] * 50,
                                 'replicas': {'replicaaaa01': [2.5] * 100, 'replicaaaa02': [2.4] * 100},
                                 'ensemble': {'mean': [2.45] * 100, 'sem': [0.05] * 100,
                                              'count': [2] * 100}}},
            'contact_protein_head': {'label': 'Protein–head contacts', 'unit': 'molecules',
                                      'last_window': {'ensemble': {'mean': 27.2, 'sem': 0.4, 'count': 2}}},
        },
        'rdf_peaks': {
            'rdf_protein_head': {'first': 'protein', 'second': 'head', 'label': 'receptor COM→head COM',
                                 'peak_nm': {'replicas': {'replicaaaa01': 1.8}, 'ensemble': {'mean': 1.8,
                                                                                             'sem': None,
                                                                                             'count': 1}},
                                 'peak_g': {'ensemble': {'mean': 24.8, 'sem': 1.2, 'count': 2}}},
        },
        'figures': ['pdc-convergence.png'] if figure else [],
        'method': 'the replicas read from the records they published',
        'caveats': ['It reports the numbers and does not declare convergence.',
                    'The SEM is across replicas.'],
        'scientifically_validated': False,
    }


def family(dashboard):
    response = dashboard.client.get(f'/api/pdc/seeds/{SEED}/family')
    return response, response.get_json()


# --- the family rows --------------------------------------------------------------------------------------------

def test_a_seed_family_lists_its_replicas_and_each_structure_record(dashboard):
    insert(dashboard, seed_job(),
           replica_job(SEED, 'replicaaaa01', index=1),
           replica_job(SEED, 'replicaaaa02', index=2))
    publish(dashboard, 'replicaaaa01', 'pdc-structure', 'pdc-structure.json', structure_record())

    response, body = family(dashboard)

    assert response.status_code == 200, body
    assert body['seed'] == {'id': SEED, 'label': 'DDM seed 10ns', 'status': 'completed', 'seed_ns': 10,
                            'molecule_id': 'DDM', 'protein': 'molecules/1qj8/1qj8.pdb',
                            'template': TEMPLATE, 'replica_count': 2}
    assert [row['id'] for row in body['replicas']] == ['replicaaaa01', 'replicaaaa02']
    first, second = body['replicas']
    assert first['replica_index'] == 1 and first['replica_count'] == 2
    assert first['replica_seed'] == 101 and first['replica_ns'] == 300
    assert first['label'] == 'DDM seed 10ns r1' and first['status'] == 'completed'
    assert first['structure'] == {'published': True, 'attempt': '0001-20260101',
                                  'status': 'published', 'error': None}
    assert second['structure']['published'] is False
    assert second['structure']['attempt'] is None
    assert body['convergence']['published'] is False
    assert body['convergence']['ready'] is False
    assert '2 completed replicas' in body['convergence']['reason']
    assert '1 has no structure record' in body['convergence']['reason']


def test_a_replica_of_another_seed_is_not_in_this_family(dashboard):
    insert(dashboard, seed_job(), seed_job('seedbbbbbbbb', label='other seed'),
           replica_job(SEED, 'replicaaaa01', index=1),
           replica_job('seedbbbbbbbb', 'replicabbbb01', index=1))

    _, body = family(dashboard)

    assert [row['id'] for row in body['replicas']] == ['replicaaaa01']


def test_a_family_whose_analysis_is_still_running_says_so(dashboard):
    """An unpublised record whose task is running is not "not queued": the record states what it is doing."""
    insert(dashboard, seed_job(),
           replica_job(SEED, 'replicaaaa01', index=1,
                       analyses=[{'kind': 'pdc-structure', 'status': 'running'}]))

    _, body = family(dashboard)

    structure = body['replicas'][0]['structure']
    assert structure['published'] is False
    assert structure['status'] == 'running'


def test_an_unfinished_replica_keeps_the_family_from_being_ready(dashboard):
    insert(dashboard, seed_job(),
           replica_job(SEED, 'replicaaaa01', index=1),
           replica_job(SEED, 'replicaaaa02', index=2, status='running', structure=None))
    publish(dashboard, 'replicaaaa01', 'pdc-structure', 'pdc-structure.json', structure_record())

    _, body = family(dashboard)

    assert body['convergence']['ready'] is False
    assert '1 is not completed yet' in body['convergence']['reason']


def test_a_seed_with_no_replicas_is_answered_not_refused(dashboard):
    insert(dashboard, seed_job())

    response, body = family(dashboard)

    assert response.status_code == 200
    assert body['replicas'] == []
    assert body['convergence'] == {
        'published': False, 'status': None, 'attempt': None, 'published_at': None,
        'reason': 'the seed has no replicas yet', 'ready': False, 'replicas': [],
        'observables': [], 'rdf_peaks': [], 'figures': [], 'method': None, 'caveats': [],
        'window_fraction': None, 'scientifically_validated': False}


# --- the convergence record -------------------------------------------------------------------------------------

def test_the_published_convergence_record_is_summarised_with_its_figure(dashboard):
    insert(dashboard, seed_job(),
           replica_job(SEED, 'replicaaaa01', index=1),
           replica_job(SEED, 'replicaaaa02', index=2))
    for replica_id in ('replicaaaa01', 'replicaaaa02'):
        publish(dashboard, replica_id, 'pdc-structure', 'pdc-structure.json', structure_record())
    publish(dashboard, SEED, 'pdc-convergence', 'pdc-convergence.json', convergence_record())
    (dashboard.coordinator.RUNS / SEED / 'analyses/pdc-convergence/0001-20260101/output/abc123'
     / 'pdc-convergence.png').write_bytes(b'png')

    response, body = family(dashboard)

    assert response.status_code == 200, body
    convergence = body['convergence']
    assert convergence['published'] is True
    assert convergence['ready'] is True
    assert convergence['attempt'] == '0001-20260101'
    assert convergence['scientifically_validated'] is False
    assert convergence['method'] == 'the replicas read from the records they published'
    assert convergence['caveats'][0] == 'It reports the numbers and does not declare convergence.'
    assert convergence['figures'] == [
        {'name': 'pdc-convergence.png',
         'path': 'analyses/pdc-convergence/0001-20260101/output/abc123/pdc-convergence.png'}]
    assert [row['key'] for row in convergence['observables']] == ['rg_nm', 'contact_protein_head']
    rg = convergence['observables'][0]
    assert rg['label'] == 'Radius of gyration' and rg['unit'] == 'nm'
    assert rg['last_window']['ensemble'] == {'mean': 2.505, 'sem': 0.015, 'count': 2}
    assert 'series' not in rg, 'a hundred bins per observable is not this route\'s payload'
    assert convergence['rdf_peaks'][0]['peak_nm']['ensemble']['mean'] == 1.8
    assert convergence['replicas'][0]['velocity_seed'] == 101


def test_the_seed_analysis_status_is_reported_before_its_record_is(dashboard):
    insert(dashboard, seed_job(analyses=[{'kind': 'pdc-convergence', 'status': 'queued'}]),
           replica_job(SEED, 'replicaaaa01', index=1),
           replica_job(SEED, 'replicaaaa02', index=2))
    for replica_id in ('replicaaaa01', 'replicaaaa02'):
        publish(dashboard, replica_id, 'pdc-structure', 'pdc-structure.json', structure_record())

    _, body = family(dashboard)

    assert body['convergence']['published'] is False
    assert body['convergence']['ready'] is True
    assert body['convergence']['status'] == 'queued'
    assert body['convergence']['reason'] == 'the convergence analysis is queued'


def test_a_failed_convergence_analysis_says_what_failed(dashboard):
    insert(dashboard, seed_job(analyses=[{'kind': 'pdc-convergence', 'status': 'failed',
                                          'error': 'no structure record for r2'}]),
           replica_job(SEED, 'replicaaaa01', index=1),
           replica_job(SEED, 'replicaaaa02', index=2))
    for replica_id in ('replicaaaa01', 'replicaaaa02'):
        publish(dashboard, replica_id, 'pdc-structure', 'pdc-structure.json', structure_record())

    _, body = family(dashboard)

    assert body['convergence']['status'] == 'failed'
    assert body['convergence']['reason'] == 'the convergence analysis failed: no structure record for r2'


# --- refusals ---------------------------------------------------------------------------------------------------

def test_an_unknown_run_is_a_404(dashboard):
    response = dashboard.client.get('/api/pdc/seeds/doesnotexist/family')

    assert response.status_code == 404
    assert 'unknown run' in response.get_json()['error'].lower()


@pytest.mark.parametrize('row,status', [
    (seed_job(role='single'), 409),
    (seed_job(role='replica'), 409),
    ({'id': SEED, 'run_type': 'aa_only', 'status': 'completed', 'protocol_role': 'seed'}, 404),
])
def test_a_run_that_is_not_a_seed_has_no_family(dashboard, row, status):
    insert(dashboard, row)

    response = dashboard.client.get(f'/api/pdc/seeds/{SEED}/family')

    assert response.status_code == status
    assert response.get_json()['error']
