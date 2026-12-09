"""A seed run and its replica family: the row contract, the two-step creation and the retention links.

The pdc build itself is the adapter's (it owns the start-file copy and the replica stage); these tests pin what the
coordinator promises around it: every replica row is a real queued run carrying its role and links, the family waits
its turn on one GPU instead of stampeding, a seed with replicas cannot be deleted, and a rename carries the links.
The adapter is replaced with one that records the plan request, so both halves can land independently.
"""
import json
import shutil

import pytest
from dashboard import files
from dashboard.analysis import kinds
from dashboard.execution import protocol, rename, run_scripts
from dashboard.execution.coordination import admission, errors
from dashboard.execution.coordination.analysis_coordinator import family_ready
from dashboard.execution.coordination.coordinator import ROLE_FIELDS
from dashboard.execution.stages import Stage
from dashboard.web import views

SEED = 'DDM-seed-10ns'


class _Adapter:
    """A run type's protocol, recording every stage-plan request: enough for the coordinator's calls."""

    def __init__(self):
        self.calls = []

    def normalize_settings(self, settings=None, profile='standard', parameterization=None):
        return dict(settings or {})

    def readiness(self, metadata):
        return {'ready': True, 'checks': [], 'blockers': []}

    def stages(self, metadata=None):
        self.calls.append(metadata)
        if ((metadata or {}).get('settings') or {}).get('protocol_role') == 'replica':
            return (Stage('Replica production', '06_replica/pdc_replica.sh'),)
        return (Stage('CG assessment MD', '06_assessment/pdc_assessment.sh'),)


def insert_seed(owner, *, role='seed', status='completed', label='DDM seed 10ns', settings=None):
    """A seed row and its run directory, as `create_job` would have left them."""
    path = owner.RUNS / SEED
    path.mkdir(parents=True, exist_ok=True)
    numbers = {'protocol_role': role, 'seed_ns': 10, 'seed': 100, 'assessment_ns': 10, 'mdrun_gpu': 0}
    if role is None:
        numbers.pop('protocol_role')
    numbers.update(settings or {})
    seed = {'id': SEED, 'label': label, 'detergent': 'DDM', 'method': 'gromacs', 'run_type': 'pdc',
            'status': status, 'stage': 'complete' if status == 'completed' else 'input', 'created': owner.now(),
            'profile': 'standard', 'layout_version': 2, 'workflow_version': 'pdc-v1', 'settings': numbers,
            'stage_plan': ['CG assessment MD']}
    if role is not None:
        seed['protocol_role'] = role
    owner.database().insert(seed)
    return seed


def no_worker(owner, started):
    """Record a start without running it: the row keeps the state an admitted worker would briefly hold."""
    def start(jid, worker=None):
        started.append(jid)
        owner.WORKERS[jid] = worker or owner.Worker()
    return start


def test_a_completed_seed_creates_one_queued_run_per_replica(dashboard, monkeypatch):
    owner = dashboard.coordinator
    fake = _Adapter()
    monkeypatch.setattr(protocol, 'adapter_for', lambda name: fake)
    started = []
    monkeypatch.setattr(owner, '_start_run', no_worker(owner, started))
    insert_seed(owner)
    before = owner.lookup(SEED)

    rows = owner.create_replicas(SEED, 5, 300)

    assert [row['id'] for row in rows] == [f'{SEED}-r{i}' for i in range(1, 6)]
    assert [row['label'] for row in rows] == [f'DDM seed 10ns r{i}' for i in range(1, 6)]
    assert started == [f'{SEED}-r1'], 'the family started more than its first run'
    stored = [owner.lookup(row['id']) for row in rows]
    assert all(row['status'] == 'queued' and row['stage'] == 'queued' for row in stored)
    assert [row['settings']['replica_index'] for row in stored] == [1, 2, 3, 4, 5]
    assert [row['settings']['replica_seed'] for row in stored] == [101, 102, 103, 104, 105]
    for row in stored:
        assert row['settings']['protocol_role'] == 'replica'
        assert row['settings']['seed_run_id'] == SEED
        assert row['settings']['replica_count'] == 5
        assert row['settings']['replica_ns'] == 300
        assert row['settings']['gpu_sharing'] == 'queue'
        assert row['protocol_role'] == 'replica' and row['seed_run_id'] == SEED
        assert row['stage_plan'] == ['Replica production'], 'the plan came from something but the run type'
        assert row['run_type'] == 'pdc' and row['layout_version'] == 2
    assert [call['settings']['replica_index'] for call in fake.calls] == [1, 2, 3, 4, 5]
    assert owner.lookup(SEED) == before, 'creating the family wrote to its seed'
    assert stored[0].get('gpu_queue') is None, 'the started run still claims the queue'
    assert all(row['gpu_queue']['device'] == 0 for row in stored[1:])


def test_a_busy_device_holds_the_family_and_the_queue_starts_one_at_a_time(dashboard, monkeypatch):
    owner = dashboard.coordinator
    monkeypatch.setattr(protocol, 'adapter_for', lambda name: _Adapter())
    started = []
    monkeypatch.setattr(owner, '_start_run', no_worker(owner, started))
    owner.database().insert({'id': 'busy-run-0', 'label': 'busy', 'status': 'running', 'stage': 'input',
                             'created': owner.now(), 'settings': {'mdrun_gpu': 0}, 'run_type': 'pdc'})
    owner.WORKERS['busy-run-0'] = owner.Worker()
    insert_seed(owner)

    rows = owner.create_replicas(SEED, 3, 50)

    assert started == [], 'a full device did not hold the family'
    assert all(owner.lookup(row['id'])['status'] == 'queued' for row in rows)
    assert all(owner.lookup(row['id'])['gpu_queue'] for row in rows), 'a held row lost its marker'

    owner.WORKERS.pop('busy-run-0')
    owner.start_queued()
    assert started == [f'{SEED}-r1'], 'the whole family started on one free slot'
    assert owner.lookup(f'{SEED}-r2')['gpu_queue'] is not None, 'the second replica left the queue early'

    owner.WORKERS.pop(f'{SEED}-r1')
    owner.start_queued()
    assert started == [f'{SEED}-r1', f'{SEED}-r2']


def test_a_long_seed_label_still_names_every_replica_distinctly(dashboard, monkeypatch):
    """The run name's cap must not eat the family suffix: the siblings are not in the store while they are built."""
    owner = dashboard.coordinator
    monkeypatch.setattr(protocol, 'adapter_for', lambda name: _Adapter())
    monkeypatch.setattr(owner, '_start_run', no_worker(owner, []))
    insert_seed(owner, label='DDM-' + 'x' * 110)

    rows = owner.create_replicas(SEED, 3, 10)

    names = [row['id'] for row in rows]
    assert len(set(names)) == 3
    assert all(len(name) <= 80 for name in names)
    assert all(owner.lookup(name) is not None for name in names)


@pytest.mark.parametrize('count,ns', [(1, 300), (21, 300), (5, 0), (5, 10001), (2.5, 300)])
def test_a_count_or_length_outside_the_bounds_creates_nothing(dashboard, count, ns):
    owner = dashboard.coordinator
    insert_seed(owner)

    with pytest.raises(errors.InvalidRequest, match='between'):
        owner.create_replicas(SEED, count, ns)

    assert not (owner.RUNS / f'{SEED}-r1').exists()
    assert all(row['id'] != f'{SEED}-r1' for row in owner.database().all())


def test_only_a_completed_seed_with_a_directory_can_start_replicas(dashboard):
    owner = dashboard.coordinator
    insert_seed(owner, role=None)

    with pytest.raises(errors.RunConflict, match='seed run'):
        owner.create_replicas(SEED, 2, 10)

    owner.database().update(SEED, protocol_role='seed', status='running')
    with pytest.raises(errors.SourceUnavailable, match='completed'):
        owner.create_replicas(SEED, 2, 10)

    owner.database().update(SEED, status='completed')
    shutil.rmtree(owner.RUNS / SEED)
    with pytest.raises(errors.SourceUnavailable, match='directory'):
        owner.create_replicas(SEED, 2, 10)


def test_deleting_a_seed_still_naming_replicas_is_refused(dashboard, monkeypatch):
    owner = dashboard.coordinator
    monkeypatch.setattr(protocol, 'adapter_for', lambda name: _Adapter())
    monkeypatch.setattr(owner, '_start_run', no_worker(owner, []))
    insert_seed(owner)
    owner.create_replicas(SEED, 2, 10)

    with pytest.raises(errors.DependencyRetained, match='replica'):
        owner.delete_job(SEED)

    assert owner.lookup(SEED)['status'] == 'completed'
    assert (owner.RUNS / SEED).is_dir()


def test_create_job_records_the_role_fields_and_asks_for_the_role_plan(dashboard, monkeypatch):
    """The engine copies the builder's role names and passes the settings to the stage plan, no run type named."""
    owner = dashboard.coordinator
    fake = _Adapter()
    monkeypatch.setattr(protocol, 'adapter_for', lambda name: fake)
    # The payload rules are their own tests; this one is about the row and the plan request.
    monkeypatch.setattr(admission, 'validate_run_type', lambda data: None)
    monkeypatch.setattr(owner, '_start_run', no_worker(owner, []))

    job = owner.create_job('DDM', 'gromacs', label='DDM seed 10ns', run_type='pdc',
                           settings={'protocol_role': 'seed', 'seed_ns': 10})

    assert job['protocol_role'] == 'seed' and job['settings']['seed_ns'] == 10
    assert 'seed_run_id' not in job, 'a seed names no seed of its own'
    assert job['stage_plan'] == ['CG assessment MD']
    assert fake.calls[-1]['settings']['protocol_role'] == 'seed'


def test_the_family_names_are_visible_to_the_runs_list_and_the_script_is_registered():
    assert set(ROLE_FIELDS) <= views.VISIBLE_FIELDS
    # Version 3: the replica's grompp budget grows by the overridden non-bonded rows a scaled seed states (the
    # protein-water scale); version 2 was the fresh-velocity start's two warnings.
    assert run_scripts.registry_entry('pdc_replica') == {
        'path': 'dashboard/execution/scripts/pdc_replica.sh', 'version': 3}


def test_renaming_a_seed_carries_the_replica_rows_and_manifests(dashboard):
    owner = dashboard.coordinator
    insert_seed(owner)
    replica = owner.RUNS / f'{SEED}-r1'
    replica.mkdir(parents=True)
    files.atomic_json(replica / 'manifest.json', {
        'id': f'{SEED}-r1', 'label': 'DDM seed 10ns r1', 'run_type': 'pdc', 'seed_run_id': SEED,
        'settings': {'protocol_role': 'replica', 'seed_run_id': SEED}})
    owner.database().insert({'id': f'{SEED}-r1', 'label': 'DDM seed 10ns r1', 'status': 'completed',
                             'created': owner.now(), 'run_type': 'pdc', 'seed_run_id': SEED,
                             'settings': {'protocol_role': 'replica', 'seed_run_id': SEED}})

    outcome = rename.rename_one(owner.DATA.parent, SEED, 'DDM-renamed-seed')

    assert outcome['job']['id'] == 'DDM-renamed-seed'
    row = owner.lookup(f'{SEED}-r1')
    assert row['seed_run_id'] == 'DDM-renamed-seed'
    assert row['settings']['seed_run_id'] == 'DDM-renamed-seed'
    manifest = json.loads((replica / 'manifest.json').read_text())
    assert manifest['seed_run_id'] == 'DDM-renamed-seed'


def test_a_rows_own_analysis_list_is_merged_with_its_run_types(dashboard, monkeypatch):
    owner = dashboard.coordinator
    monkeypatch.setattr(protocol, 'adapter_for', lambda name: _Adapter())
    monkeypatch.setattr(owner, '_start_run', no_worker(owner, []))
    insert_seed(owner)

    rows = owner.create_replicas(SEED, 2, 300, automatic_analyses=['pdc-structure', 'pdc-comparison'])

    defaults = list(kinds.default_for('pdc'))
    assert owner.automatic_analyses(rows[0]['id']) == defaults + ['pdc-comparison']
    assert owner.automatic_analyses(SEED) == defaults, 'the seed owes the run type defaults and no extra kind'


def test_create_replicas_records_the_family_analysis_on_the_seed(dashboard, monkeypatch):
    owner = dashboard.coordinator
    monkeypatch.setattr(protocol, 'adapter_for', lambda name: _Adapter())
    monkeypatch.setattr(owner, '_start_run', no_worker(owner, []))
    insert_seed(owner)

    owner.create_replicas(SEED, 2, 300, family_analyses=['pdc-convergence'])

    assert owner.lookup(SEED)['family_analyses'] == ['pdc-convergence']


def test_a_family_is_ready_only_when_every_replicas_own_analyses_completed():
    rows = [
        {'id': 'seed', 'status': 'completed'},
        {'id': 'r1', 'seed_run_id': 'seed', 'status': 'completed', 'automatic_analyses': ['pdc-structure'],
         'analyses': [{'kind': 'pdc-structure', 'status': 'completed'}]},
        {'id': 'r2', 'seed_run_id': 'seed', 'status': 'completed', 'automatic_analyses': ['pdc-structure'],
         'analyses': [{'kind': 'pdc-structure', 'status': 'running'}]},
    ]

    assert family_ready(rows, 'seed') is None
    rows[2]['analyses'][0]['status'] = 'completed'
    assert [row['id'] for row in family_ready(rows, 'seed')] == ['r1', 'r2']
    rows[2]['status'] = 'failed'
    assert family_ready(rows, 'seed') is None
    rows[2]['status'] = 'completed'
    rows[1]['automatic_analyses'] = ['pdc-structure', 'pdc-interaction-energy']
    assert family_ready(rows, 'seed') is None
    assert family_ready(rows, 'other-seed') is None


def test_the_family_trigger_queues_the_seed_once_every_replica_settled(dashboard, monkeypatch):
    owner = dashboard.coordinator
    monkeypatch.setattr(protocol, 'adapter_for', lambda name: _Adapter())
    monkeypatch.setattr(owner, '_start_run', no_worker(owner, []))
    insert_seed(owner)
    rows = owner.create_replicas(SEED, 2, 300, automatic_analyses=['pdc-structure'],
                                 family_analyses=['pdc-convergence'])
    for row in rows:
        owner.database().update(row['id'], status='completed',
                                analyses=[{'id': 'a1', 'kind': 'pdc-structure', 'status': 'completed'}])
    queued = []
    monkeypatch.setattr(owner.analysis_coordinator, 'queue',
                        lambda jid, kind, payload, **kwargs: queued.append((jid, kind)))

    owner.analysis_coordinator.queue_family_when_settled(rows[0]['id'])

    assert queued == [(SEED, 'pdc-convergence')]
    # One replica's own structure still running holds the whole family back.
    owner.database().update(rows[1]['id'], analyses=[{'id': 'a1', 'kind': 'pdc-structure', 'status': 'running'}])
    queued.clear()
    owner.analysis_coordinator.queue_family_when_settled(rows[0]['id'])
    assert queued == []
