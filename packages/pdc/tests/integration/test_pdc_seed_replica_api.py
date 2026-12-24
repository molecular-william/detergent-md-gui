"""The seed list and the one request that starts a replica family.

A seed is a completed pdc run whose `protocol_role` says it stopped after its unrestrained production leg, and a
family is rows linked by `seed_run_id`. The coordinator owns creation (`create_replicas`), so the POST's contract
here is what the route sends it and what it answers: the seed, the count and the length in, the created ids out, and
the refusal names the module already uses for each failure. The list's contract is the form's: only completed seeds,
newest first, with the build fields the replicas inherit and the family the seed already has.
"""
from __future__ import annotations

import pytest
from dashboard.execution.coordination import errors

TEMPLATE = 'molecules/Swiss-Param/DDM/micelle_template.json'


def seed_job(seed_id, *, role='seed', status='completed', ns=10, molecule='DDM', protein=None,
             ended='2026-12-07T10:00:00+00:00', label='', settings=None):
    return {'id': seed_id, 'run_type': 'pdc', 'status': status, 'protocol_role': role,
            'settings': {'seed_ns': ns} if settings is None else settings,
            'molecule_id': molecule, 'protein': protein, 'template': TEMPLATE,
            'label': label, 'created': ended, 'ended_at': ended}


def replica_job(seed_id, replica_id, *, index=1, status='completed', ended='2026-12-07T12:00:00+00:00'):
    return {'id': replica_id, 'run_type': 'pdc', 'status': status, 'protocol_role': 'replica',
            'seed_run_id': seed_id, 'replica_index': index, 'replica_count': 2,
            'settings': {'replica_ns': 300}, 'created': ended, 'ended_at': ended}


def insert(dashboard, *jobs):
    for job in jobs:
        dashboard.coordinator.database().insert(job)


# --- GET /api/pdc/seeds -----------------------------------------------------------------------------------------

def test_the_seed_list_is_the_completed_seed_runs_newest_first(dashboard):
    """Only a completed seed is offered: a failed run, a single run and a replica are not seeds, and a non-pdc row
    is not this list's subject at all."""
    insert(dashboard,
           seed_job('seedold00001', ended='2026-12-01T09:00:00+00:00', label='old seed'),
           seed_job('seednew00001', ended='2026-12-07T09:00:00+00:00', label='new seed', ns=12,
                    protein='molecules/1qj8/1qj8.pdb'),
           seed_job('seedfailed01', status='failed'),
           seed_job('notaseed001', role='single'),
           seed_job('replicaonly1', role='replica'),
           {'id': 'aaseed000001', 'run_type': 'aa_only', 'status': 'completed', 'protocol_role': 'seed',
            'settings': {'seed_ns': 10}, 'created': '2026-12-07T11:00:00+00:00'})
    insert(dashboard, replica_job('seednew00001', 'replicaa0001'), replica_job('seednew00001', 'replicaa0002'))

    body = dashboard.client.get('/api/pdc/seeds').get_json()

    assert [row['id'] for row in body['seeds']] == ['seednew00001', 'seedold00001']
    newest, older = body['seeds']
    assert newest == {'id': 'seednew00001', 'label': 'new seed', 'seed_ns': 12,
                      'completed_at': '2026-12-07T09:00:00+00:00', 'molecule_id': 'DDM',
                      'protein': 'molecules/1qj8/1qj8.pdb', 'template': TEMPLATE, 'replica_count': 2}
    assert older['seed_ns'] == 10
    assert older['replica_count'] == 0, 'a seed with no replicas says zero, not nothing'
    assert older['protein'] is None


def test_a_seed_that_recorded_the_panels_spelling_is_read_too(dashboard):
    """The adapter stores the builder's `seed_ns`; a row carrying the panel's `pdc_seed_ns` is not a 10 ns seed."""
    insert(dashboard, seed_job('panelspell01', settings={'pdc_seed_ns': '5'}),
           seed_job('nodelength001', settings={}))

    seeds = {row['id']: row for row in dashboard.client.get('/api/pdc/seeds').get_json()['seeds']}

    assert seeds['panelspell01']['seed_ns'] == 5
    assert seeds['nodelength001']['seed_ns'] == 10, 'a seed that recorded no length planned the adapter default'


# --- POST /api/pdc/replicas -------------------------------------------------------------------------------------

def test_a_family_request_names_the_seed_the_count_and_the_length(dashboard, monkeypatch):
    """The route sends exactly three numbers to the coordinator and answers with the created run ids."""
    calls = []

    def create_replicas(seed, count, ns, **kwargs):
        calls.append((seed, count, ns, kwargs))
        return [{'id': f'{seed}r{index}', 'run_type': 'pdc'} for index in range(1, count + 1)]

    monkeypatch.setattr(dashboard.coordinator, 'create_replicas', create_replicas)

    response = dashboard.client.post('/api/pdc/replicas',
                                     json={'seed': 'seedabcdef01', 'count': 5, 'ns': 300})

    assert response.status_code == 201, response.get_json()
    assert calls == [('seedabcdef01', 5, 300,
                     {'automatic_analyses': ['pdc-structure'], 'family_analyses': ['pdc-convergence']})]
    assert response.get_json() == {'seed': 'seedabcdef01',
                                   'replicas': [f'seedabcdef01r{index}' for index in range(1, 6)]}


def test_a_creation_that_answers_with_ids_is_read_the_same_way(dashboard, monkeypatch):
    """The coordinator's return is the engine's to shape; the route only needs the ids it created."""
    monkeypatch.setattr(dashboard.coordinator, 'create_replicas',
                        lambda seed, count, ns, **kwargs: ['replicaaa01', 'replicaaa02'])

    response = dashboard.client.post('/api/pdc/replicas',
                                     json={'seed': 'seedabcdef01', 'count': 2, 'ns': 300})

    assert response.status_code == 201
    assert response.get_json()['replicas'] == ['replicaaa01', 'replicaaa02']


def test_the_route_starts_a_real_family_through_the_coordinators_own_creation(dashboard, monkeypatch):
    """The end of the real flow: the route calls the coordinator, and the rows it writes are the family.

    A replica's first launch is held unless its device has room, and the engine starts it in a worker; this test
    stops the worker at the seams the family's admission owns (`admit_device`, `_hold_for_gpu`, `_start_run`), so
    what is measured is the rows and their links, not a simulation.
    """
    c = dashboard.coordinator
    (c.RUNS / 'seedaaaaaaaa').mkdir(parents=True)
    insert(dashboard, seed_job('seedaaaaaaaa', label='DDM seed', settings={
        'seed': 1000, 'aggregation_number': 192, 'assessment_ns': 10, 'extension_ns': 0,
        'remove_out_of_micelle': False, 'backmap': False}))
    monkeypatch.setattr(c, 'admit_device', lambda job: None)
    monkeypatch.setattr(c, '_hold_for_gpu', lambda job: False)
    monkeypatch.setattr(c, '_start_run', lambda jid, worker=None: None)

    response = dashboard.client.post('/api/pdc/replicas',
                                     json={'seed': 'seedaaaaaaaa', 'count': 5, 'ns': 300})

    assert response.status_code == 201, response.get_json()
    created = response.get_json()['replicas']
    assert len(created) == 5 and len(set(created)) == 5
    rows = {job['id']: job for job in c.database().all()}
    replicas = [rows[run_id] for run_id in created]
    assert [row['replica_index'] for row in replicas] == [1, 2, 3, 4, 5]
    assert {row['seed_run_id'] for row in replicas} == {'seedaaaaaaaa'}
    assert {row['replica_count'] for row in replicas} == {5}
    assert {row['replica_ns'] for row in replicas} == {300}
    assert len({row['replica_seed'] for row in replicas}) == 5, 'every replica draws its own velocity seed'
    assert {row['protocol_role'] for row in replicas} == {'replica'}
    assert rows['seedaaaaaaaa']['protocol_role'] == 'seed', 'the family never rewrites its seed'


@pytest.mark.parametrize('body', [    {},
    {'count': 5, 'ns': 300},
    {'seed': '', 'count': 5, 'ns': 300},
    {'seed': '   ', 'count': 5, 'ns': 300},
    {'seed': 7, 'count': 5, 'ns': 300},
    {'seed': 'seedabcdef01', 'count': 1, 'ns': 300},
    {'seed': 'seedabcdef01', 'count': 21, 'ns': 300},
    {'seed': 'seedabcdef01', 'count': 5, 'ns': 0},
    {'seed': 'seedabcdef01', 'count': 5, 'ns': 10001},
    {'seed': 'seedabcdef01', 'count': 5.5, 'ns': 300},
    {'seed': 'seedabcdef01', 'count': 'five', 'ns': 300},
    {'seed': 'seedabcdef01', 'count': True, 'ns': 300},
])
def test_a_malformed_family_request_is_refused_before_the_coordinator_is_asked(dashboard, monkeypatch, body):
    called = []
    monkeypatch.setattr(dashboard.coordinator, 'create_replicas', lambda *args, **kwargs: called.append(args))

    response = dashboard.client.post('/api/pdc/replicas', json=body)

    assert response.status_code == 400, response.get_json()
    assert response.get_json()['error']
    assert called == []


@pytest.mark.parametrize('error,status', [
    (errors.InvalidRequest('count must be a whole number'), 400),
    (errors.RunNotFound('no run seedabcdef01'), 404),
    (errors.RunConflict('seedabcdef01 is not a completed seed run'), 409),
    (errors.CapacityFull('the workspace has no room for this family'), 409),
    (errors.SourceUnavailable('the seed published no production state'), 409),
    (OSError('no space left on device'), 409),
])
def test_a_family_refusal_carries_the_status_the_module_uses(dashboard, monkeypatch, error, status):
    def refuse(*_args, **_kwargs):
        raise error

    monkeypatch.setattr(dashboard.coordinator, 'create_replicas', refuse)

    response = dashboard.client.post('/api/pdc/replicas',
                                     json={'seed': 'seedabcdef01', 'count': 5, 'ns': 300})

    assert response.status_code == status
    assert response.get_json()['error']
