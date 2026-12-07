"""Renaming a run over HTTP: the identity moves, an old link 404s, and every refusal writes nothing."""

from dashboard import files
from dashboard.store import Store

RUN = 'old-run'


def create_run(dashboard, run_id=RUN, **extra):
    """A completed run the table can list and the rename can verify: a row, a directory, a manifest and its inputs."""
    workspace = dashboard.paths.workspace
    run = workspace / 'runs' / run_id
    (run / 'inputs').mkdir(parents=True)
    (run / 'logs').mkdir()
    files.atomic_json(run / 'inputs' / 'inputs.json', {'inputs': []})
    manifest = {'id': run_id, 'run_type': 'cg', 'status': 'completed', 'layout_version': 2,
                'molecule_id': 'Fixture', 'stage_plan': [], 'stages': [], 'inputs': []}
    manifest.update(extra)
    files.atomic_json(run / 'manifest.json', manifest)
    job = {'id': run_id, 'label': 'A run', 'detergent': 'DDM', 'method': 'gromacs', 'run_type': 'cg',
           'status': 'completed', 'stage': 'complete', 'created': '2026-11-01T00:00:00+00:00',
           'layout_version': 2, 'analyses': []}
    dashboard.coordinator.database().insert(job)
    return run


def state(dashboard):
    """What a refusal must leave alone: the run tree, the rows, the retired names and the ledger."""
    workspace = dashboard.paths.workspace
    tree = {}
    runs = workspace / 'runs'
    if runs.is_dir():
        for path in sorted(runs.rglob('*')):
            if path.is_file() and not path.is_symlink():
                tree[path.relative_to(workspace).as_posix()] = files.sha256(path)
    with Store(workspace / 'jobs.sqlite3').connection() as database:
        rows = database.execute('SELECT id, data, revision FROM jobs ORDER BY id').fetchall()
        retired = database.execute('SELECT name FROM retired_runs ORDER BY name').fetchall()
    return {'tree': tree, 'rows': rows, 'retired': retired,
            'ledger': (workspace / '.named-migration' / 'run-rename.json').exists()}


def test_renaming_a_run_answers_with_its_new_identity_and_old_links_stop_working(dashboard):
    create_run(dashboard)

    response = dashboard.client.post(f'/api/jobs/{RUN}/rename', json={'name': 'new-run'})

    assert response.status_code == 200, response.get_json()
    answer = response.get_json()
    assert answer['id'] == 'new-run'
    assert answer['label'] == 'new-run'
    assert answer['verification'] == []
    assert dashboard.client.get('/api/jobs/new-run').status_code == 200
    assert dashboard.client.get(f'/api/jobs/{RUN}').status_code == 404
    workspace = dashboard.paths.workspace
    assert (workspace / 'runs' / 'new-run').is_dir()
    assert not (workspace / 'runs' / RUN).exists()


def test_an_invalid_or_unchanged_name_is_a_400_that_writes_nothing(dashboard):
    create_run(dashboard)
    before = state(dashboard)

    for name in ('not a name!', RUN):
        response = dashboard.client.post(f'/api/jobs/{RUN}/rename', json={'name': name})
        assert response.status_code == 400, response.data
        assert state(dashboard) == before


def test_a_taken_name_is_a_409_that_writes_nothing(dashboard):
    create_run(dashboard)
    create_run(dashboard, run_id='taken-run')
    before = state(dashboard)

    response = dashboard.client.post(f'/api/jobs/{RUN}/rename', json={'name': 'taken-run'})

    assert response.status_code == 409, response.data
    assert b'already exists or its name is retired' in response.data
    assert state(dashboard) == before


def test_a_busy_run_queues_the_rename_and_applies_it_when_the_workspace_stops(dashboard):
    create_run(dashboard)
    coordinator = dashboard.coordinator
    workspace = dashboard.paths.workspace
    coordinator.database().update(RUN, status='running')

    response = dashboard.client.post(f'/api/jobs/{RUN}/rename', json={'name': 'new-run'})

    assert response.status_code == 202, response.data
    answer = response.get_json()
    assert answer['queued'] is True
    assert answer['id'] == RUN
    assert answer['pending_rename']['name'] == 'new-run'
    assert (workspace / 'runs' / RUN).is_dir()
    assert not (workspace / 'runs' / 'new-run').exists()
    assert coordinator.database().get(RUN)['pending_rename']['name'] == 'new-run'

    # The last worker stops; the drain that runs at that moment is what applies the queue.
    coordinator.database().update(RUN, status='completed')
    coordinator.apply_pending_renames()

    assert (workspace / 'runs' / 'new-run').is_dir()
    assert not (workspace / 'runs' / RUN).exists()
    assert dashboard.client.get('/api/jobs/new-run').status_code == 200
    assert dashboard.client.get(f'/api/jobs/{RUN}').status_code == 404
    assert coordinator.database().get('new-run').get('pending_rename') is None
    assert coordinator.database().get('new-run')['label'] == 'new-run'


def test_a_queued_rename_can_be_cancelled_before_it_applies(dashboard):
    create_run(dashboard)
    coordinator = dashboard.coordinator
    workspace = dashboard.paths.workspace
    coordinator.database().update(RUN, status='running')
    dashboard.client.post(f'/api/jobs/{RUN}/rename', json={'name': 'new-run'})

    response = dashboard.client.delete(f'/api/jobs/{RUN}/rename')

    assert response.status_code == 200, response.data
    assert response.get_json()['cancelled'] is True
    assert coordinator.database().get(RUN).get('pending_rename') is None
    coordinator.database().update(RUN, status='completed')
    coordinator.apply_pending_renames()
    assert (workspace / 'runs' / RUN).is_dir()
    assert not (workspace / 'runs' / 'new-run').exists()


def test_a_queued_rename_that_loses_its_name_records_the_refusal_and_moves_nothing(dashboard):
    create_run(dashboard)
    coordinator = dashboard.coordinator
    workspace = dashboard.paths.workspace
    coordinator.database().update(RUN, status='running')
    dashboard.client.post(f'/api/jobs/{RUN}/rename', json={'name': 'new-run'})
    create_run(dashboard, run_id='new-run', label='The run that took the name')
    coordinator.database().update(RUN, status='completed')

    coordinator.apply_pending_renames()

    job = coordinator.database().get(RUN)
    assert 'already exists or its name is retired' in job['pending_rename']['error']
    assert (workspace / 'runs' / RUN).is_dir()
    assert (workspace / 'runs' / 'new-run').is_dir()
    # A failed queue stays cancellable; it does not retry against the same taken name forever.
    assert dashboard.client.delete(f'/api/jobs/{RUN}/rename').get_json()['cancelled'] is True
    assert coordinator.database().get(RUN).get('pending_rename') is None


def test_a_permanent_refusal_is_immediate_even_while_the_workspace_is_busy(dashboard):
    create_run(dashboard)
    create_run(dashboard, run_id='other-run', label='Another run')
    coordinator = dashboard.coordinator
    coordinator.database().update(RUN, status='running')

    invalid = dashboard.client.post(f'/api/jobs/{RUN}/rename', json={'name': 'not a name!'})
    taken = dashboard.client.post(f'/api/jobs/{RUN}/rename', json={'name': 'other-run'})

    assert invalid.status_code == 400, invalid.data
    assert taken.status_code == 409, taken.data
    assert coordinator.database().get(RUN).get('pending_rename') is None


def test_an_unknown_run_is_still_a_404(dashboard):
    response = dashboard.client.post('/api/jobs/nowhere/rename', json={'name': 'new-run'})
    assert response.status_code == 404


def test_a_run_awaiting_its_automatic_analyses_still_queues_the_rename(dashboard):
    create_run(dashboard)
    dashboard.coordinator.AWAITING_ANALYSES.add(RUN)

    response = dashboard.client.post(f'/api/jobs/{RUN}/rename', json={'name': 'new-run'})

    assert response.status_code == 202, response.data
    assert dashboard.coordinator.database().get(RUN)['pending_rename']['name'] == 'new-run'
