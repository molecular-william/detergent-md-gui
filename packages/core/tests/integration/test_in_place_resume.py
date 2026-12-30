import json
import shutil
from pathlib import Path

import pytest
from dashboard import files
from dashboard.execution import workflow
from dashboard.execution.stages import Stage


def _stage_run(root):
    inputs = root / 'inputs'
    stages = root / 'stages'
    for name in ('first', 'second', 'third'):
        for base in (inputs, stages):
            directory = base / name
            directory.mkdir(parents=True)
            (directory / 'run.sh').write_text(f'echo {name}\n')
            (directory / 'run.mdp').write_text(f'{name}\n')
    (stages / 'first' / 'result.txt').write_text('upstream')
    (stages / 'second' / 'result.txt').write_text('partial')
    (stages / 'third' / 'result.txt').write_text('stale downstream')
    plan = (('first', 'first/run.sh'), ('second', 'second/run.sh'), ('third', 'third/run.sh'))
    outputs = {name: ('result.txt',) for name, _ in plan}
    entries = []
    for name, relative in plan[:2]:
        directory = stages / Path(relative).parent
        entries.append({'name': name, 'status': 'completed', 'outputs': ['result.txt'],
                        'outputs_sha256': files.hashes(directory)})
    metadata = {'id': '123456abcdef', 'run_type': 'aa_only', 'layout_version': 2,
                'stages': entries, 'input_snapshot_sha256': files.hashes(inputs),
                'inputs': [], 'status': 'failed', 'stage_plan': [name for name, _ in plan]}
    files.atomic_json(root / 'inputs' / 'inputs.json', {'inputs': []})
    files.atomic_json(root / 'manifest.json', metadata)
    return plan, outputs


def test_in_place_preparation_keeps_current_stage_files(tmp_path, monkeypatch):
    plan, outputs = _stage_run(tmp_path)
    monkeypatch.setattr(workflow, 'stage_definitions', lambda metadata: (plan, {}, outputs))

    prepared = workflow.prepare_resume_in_place(tmp_path, 'second')

    assert prepared['resume_count'] == 1
    assert [stage['name'] for stage in prepared['stages']] == ['first']
    assert (tmp_path / 'stages/first/result.txt').read_text() == 'upstream'
    assert (tmp_path / 'stages/second/result.txt').read_text() == 'partial'
    assert (tmp_path / 'stages/third/result.txt').read_text() == 'stale downstream'
    assert (tmp_path / 'stages/second/run.sh').read_text() == 'echo second\n'
    history = tmp_path / 'resume_history/0001'
    assert (history / 'manifest.before.json').is_file()
    assert not (history / 'stages').exists()
    assert not (tmp_path / 'resume_journal.json').exists()


def test_in_place_preparation_ignores_changed_inputs_and_outputs(tmp_path, monkeypatch):
    plan, outputs = _stage_run(tmp_path)
    monkeypatch.setattr(workflow, 'stage_definitions', lambda metadata: (plan, {}, outputs))
    manifest_before = (tmp_path / 'manifest.json').read_bytes()
    (tmp_path / 'inputs/second/run.sh').write_text('changed input')
    (tmp_path / 'stages/first/result.txt').write_text('tampered')

    prepared = workflow.prepare_resume_in_place(tmp_path, 'second')

    assert prepared['status'] == 'queued'
    assert (tmp_path / 'manifest.json').read_bytes() != manifest_before
    assert (tmp_path / 'stages/second/result.txt').read_text() == 'partial'


@pytest.fixture
def resume_service(tmp_path, monkeypatch):
    from dashboard.app import create_app
    from dashboard.execution.adapters import aa
    from dashboard.paths import Paths
    app = create_app(Paths(workspace=tmp_path), {'TESTING': True, 'DISABLE_COORDINATOR': True})
    owner = app.extensions['dashboard_coordinator']
    job = {'id': '123456abcdef', 'status': 'failed', 'run_type': 'aa_only',
           'layout_version': 2, 'created': '2026-09-20T00:00:00+00:00',
           'label': 'Original run', 'method': 'gromacs', 'detergent': 'DDM',
           'stage': 'second', 'error': 'interrupted', 'ended_at': '2026-09-21T00:00:00+00:00',
           'molecule_snapshot': None}
    root = owner.run_path(job)
    plan, outputs = _stage_run(root)
    # The real subprocess executes only selected/downstream stages. Upstream
    # data and current stage files stay in place, so launchers must tolerate
    # existing scratch directories.
    for base in ('inputs', 'stages'):
        (root/base/'second/run.sh').write_text('test -f ../first/result.txt\nmkdir -p prod\necho resumed > result.txt\n')
        (root/base/'third/run.sh').write_text('cat ../second/result.txt > result.txt\n')
    (root/'stages/second/prod').mkdir()
    (root/'stages/second/prod/partial.xtc').write_text('old trajectory')
    (root/'logs').mkdir()
    (root/'logs/console.log').write_text('original console')
    metadata = json.loads((root/'manifest.json').read_text())
    metadata['input_snapshot_sha256'] = files.hashes(root/'inputs')
    files.atomic_json(root/'manifest.json', metadata)
    owner.database().insert(job)
    monkeypatch.setattr(workflow, 'stage_definitions', lambda metadata: (plan, {}, outputs))
    monkeypatch.setattr(aa, 'tool_metadata', lambda: {'gmx': {'path': 'fixture'}})
    # Admission stays real; execute its worker explicitly to assert persisted state.
    monkeypatch.setattr('threading.Thread.start', lambda self: None)
    yield app.test_client(), owner, root, job
    for worker in owner.WORKERS.values():
        if worker.lease_file: worker.lease_file.close()
    owner.WORKERS.clear()
    owner.ANALYSIS_WORKERS.clear()


def test_resume_queues_same_id_and_worker_completes_without_repreparing(resume_service, monkeypatch):
    from dashboard.analysis.runs import references as aa_references
    client, owner, root, job = resume_service
    upstream = files.hashes(root/'stages/first')
    inputs = files.hashes(root/'inputs')
    response = client.post('/api/jobs/123456abcdef/resume', json={'stage': 'second'})
    assert response.status_code == 200, response.json
    assert response.json['id'] == job['id']
    assert response.json['created'] == job['created']
    assert response.json['label'] == job['label']
    assert response.json['status'] == 'queued'
    assert response.json['error'] is None and response.json['ended_at'] is None
    assert len(owner.database().all()) == 1
    assert client.post('/api/jobs/123456abcdef/resume', json={'stage': 'second'}).status_code == 409
    worker = owner.WORKERS[job['id']]
    assert worker is not None
    monkeypatch.setattr(aa_references, 'verify', lambda *a, **k: {})
    owner.run_job(job['id'], worker)
    manifest = json.loads((root/'manifest.json').read_text())
    assert owner.lookup(job['id'])['status'] == 'completed', (manifest.get('error'), list((root/'logs').rglob('*')))
    assert (root/'stages/third/result.txt').read_text() == 'resumed\n'
    assert files.hashes(root/'stages/first') == upstream
    assert files.hashes(root/'inputs') == inputs
    assert (root/'stages/second/prod/partial.xtc').read_text() == 'old trajectory'
    assert (root/'logs/console.log').read_text().startswith('original console')
    assert (root/'logs/resume-0001/second.log').is_file()
    # Repeated Resume still updates this row, not its old historical source.
    response = client.post('/api/jobs/123456abcdef/resume', json={'stage': 'third'})
    assert response.status_code == 200
    assert response.json['resume_count'] == 2
    assert len(response.json['resume_history']) == 2
    assert len(owner.database().all()) == 1


def test_database_update_failure_rolls_back_prepared_resume(resume_service, monkeypatch):
    client, owner, root, job = resume_service
    before = files.hashes(root)
    manifest_before = (root / 'manifest.json').read_bytes()

    def fail_update(*args, **kwargs):
        raise OSError('injected database failure')

    monkeypatch.setattr(type(owner.database()), 'update', fail_update)
    with pytest.raises(OSError, match='injected database failure'):
        owner.resume_in_place(job['id'], 'second')

    assert owner.lookup(job['id']) == job
    assert files.hashes(root) == before
    assert (root / 'manifest.json').read_bytes() == manifest_before
    assert not (root / 'resume_journal.json').exists()
    assert not owner.WORKERS


def test_resume_uses_current_stage_files_without_checksum_gate(resume_service):
    client, owner, root, job = resume_service
    current_script = '#!/bin/bash\ncustom-current-stage-launcher\n'
    (root / 'inputs/second/run.sh').write_text('changed-input-launcher\n')
    (root / 'stages/first/result.txt').write_text('changed-upstream-output')
    (root / 'stages/second/run.sh').write_text(current_script)

    response = client.post('/api/jobs/123456abcdef/resume', json={'stage': 'second'})

    assert response.status_code == 200, response.json
    assert (root / 'stages/second/run.sh').read_text() == current_script
    assert (root / 'stages/first/result.txt').read_text() == 'changed-upstream-output'
    assert (root / 'resume_history/0001/manifest.before.json').is_file()
    assert not (root / 'resume_history/0001/stages').exists()


@pytest.mark.parametrize('broken', ['symlink', 'invalid_stage'])
def test_bad_resume_does_not_mutate_state(resume_service, broken):
    client, owner, root, job = resume_service
    if broken == 'symlink':
        shutil.rmtree(root/'stages/second')
        (root/'stages/second').symlink_to(root/'inputs/second', target_is_directory=True)
    before = files.hashes(root)
    response = client.post('/api/jobs/123456abcdef/resume', json={'stage': 'unknown' if broken == 'invalid_stage' else 'second'})
    assert response.status_code == 409, response.json
    assert owner.lookup(job['id']) == job
    assert files.hashes(root) == before
    assert not owner.WORKERS


def test_missing_upstream_output_does_not_block_current_file_resume(resume_service):
    client, owner, root, job = resume_service
    (root / 'stages/first/result.txt').unlink()
    response = client.post('/api/jobs/123456abcdef/resume', json={'stage': 'second'})

    assert response.status_code == 200, response.json
    assert owner.lookup(job['id'])['status'] == 'queued'
    assert not (root / 'stages/first/result.txt').exists()


@pytest.mark.parametrize('blocker', ['worker', 'analysis', 'external', 'consumer', 'quota'])
def test_resume_admission_preserves_terminal_run_on_rejection(resume_service, monkeypatch, blocker):
    from dashboard.execution.coordination import resources
    client, owner, root, job = resume_service
    lease = None
    if blocker == 'worker': owner.WORKERS[job['id']] = owner.Worker()
    if blocker == 'analysis': owner.ANALYSIS_WORKERS[(job['id'], 'analysis')] = owner.Worker()
    if blocker == 'external': lease = owner.lease(root/'.worker.lock')
    if blocker == 'consumer': owner.database().insert_many([{'id': '222222222222', 'reference_run_id': job['id'], 'status': 'completed'}])
    if blocker == 'quota': monkeypatch.setattr(owner, 'limits', lambda: dict(resources.DEFAULTS, max_run_bytes=1))
    before = files.hashes(root)
    try:
        response = client.post('/api/jobs/123456abcdef/resume', json={'stage': 'second'})
        assert response.status_code == 409, response.json
        assert owner.lookup(job['id']) == job
        assert files.hashes(root) == before
    finally:
        if lease: lease.close()


def test_a_resume_queues_for_a_busy_gpu_and_never_shares(resume_service, monkeypatch):
    """Capacity is no longer a refusal for a resume: it waits for its own GPU, recorded as queue, never share."""
    from dashboard.execution.coordination import resources
    client, owner, root, job = resume_service
    owner.database().update(job['id'], settings={'mdrun_gpu': 0, 'gpu_sharing': 'share'})
    monkeypatch.setattr(owner, 'limits', lambda: dict(resources.DEFAULTS, max_concurrent_runs=1))
    owner.WORKERS['busy'] = owner.Worker()

    response = client.post('/api/jobs/123456abcdef/resume', json={'stage': 'second'})

    assert response.status_code == 200, response.json
    row = owner.lookup(job['id'])
    assert row['status'] == 'queued' and row['stage'] == 'queued'
    assert row['settings']['gpu_sharing'] == 'queue', 'a resume is never shared'
    assert row['gpu_queue']['device'] == 0
    assert job['id'] not in owner.WORKERS, 'a held resume has no worker yet'
    manifest = json.loads((root/'manifest.json').read_text())
    assert manifest['settings']['gpu_sharing'] == 'queue', 'the run record says queue too'
    # The slot frees: the queued resume starts, and its marker is cleared.
    owner.WORKERS.pop('busy')
    owner.start_queued()
    assert job['id'] in owner.WORKERS
    assert owner.lookup(job['id']).get('gpu_queue') is None


def test_a_resume_keeps_the_derived_settings_and_only_changes_gpu_sharing(resume_service):
    """A resume records the scheduling choice; it must not drop settings the run's own prepare derived.

    The job row holds the user-facing settings (the adapter advertises only those), while the run's manifest also
    records values its prepare computed: the detergent model, its tail beads, the force-field edition. Replacing the
    whole settings block with the job's left a resumed pdc run with no `detergent_model`, and `pdc-structure` then
    refused with "the run records no detergent residue".
    """
    client, owner, root, job = resume_service
    manifest = json.loads((root / 'manifest.json').read_text())
    manifest['settings'] = {'gpu_sharing': 'share', 'mdrun_gpu': 0,
                            'detergent_model': {'residue': 'DDM', 'beads': 11},
                            'tail_beads': ['T1', 'T2'],
                            'force_field': {'version': 'v3.0.0-2121527'}}
    files.atomic_json(root / 'manifest.json', manifest)
    owner.database().update(job['id'], settings={'gpu_sharing': 'share', 'mdrun_gpu': 0})

    response = client.post('/api/jobs/123456abcdef/resume', json={'stage': 'second'})

    assert response.status_code == 200, response.json
    recorded = json.loads((root / 'manifest.json').read_text())['settings']
    assert recorded['gpu_sharing'] == 'queue', 'the resume records the exclusive scheduling choice'
    assert recorded['detergent_model'] == {'residue': 'DDM', 'beads': 11}, 'the run keeps what it derived'
    assert recorded['tail_beads'] == ['T1', 'T2']
    assert recorded['force_field'] == {'version': 'v3.0.0-2121527'}


def test_resume_supersedes_analysis_but_retains_evidence(resume_service):
    client, owner, root, job = resume_service
    evidence = root/'analyses/old/numerical_stability.json'
    evidence.parent.mkdir(parents=True)
    evidence.write_text('old analysis')
    task = {'id': 'old', 'kind': 'stability', 'status': 'completed', 'directory': 'analyses/old',
            'outputs': ['analyses/old/numerical_stability.json']}
    owner.database().update(job['id'], analyses=[task])
    response = client.post('/api/jobs/123456abcdef/resume', json={'stage': 'second'})
    assert response.status_code == 200, response.json
    updated = owner.lookup(job['id'])
    assert updated['analyses'][0]['status'] == 'superseded'
    assert owner.analysis_coordinator.dependencies(updated) == {}
    assert evidence.read_text() == 'old analysis'
    assert json.loads((root/'resume_history/0001/job.before.json').read_text())['analyses'] == [task]


def test_reconcile_recovers_leftover_resume_journal(resume_service):
    client, owner, root, job = resume_service
    manifest_before = (root / 'manifest.json').read_bytes()
    archive = root / 'resume_history/0001'
    (archive / 'stages').mkdir(parents=True)
    shutil.move(str(root / 'stages/second'), str(archive / 'stages/second'))
    (archive / 'manifest.before.json').write_bytes(manifest_before)
    files.atomic_json(root / 'resume_journal.json', {
        'status': 'preparing', 'archive': 'resume_history/0001',
        'moved': [{'relative': 'second'}], 'created': [],
    })

    owner.reconcile()

    assert (root / 'stages/second/result.txt').read_text() == 'partial'
    assert (root / 'manifest.json').read_bytes() == manifest_before
    assert not (root / 'resume_journal.json').exists()
    assert not archive.exists()


def _running_second_stage(owner, root, job):
    manifest = json.loads((root / 'manifest.json').read_text())
    manifest.update(status='running')
    manifest['stages'] = [{'name': 'second', 'status': 'running'}]
    files.atomic_json(root / 'manifest.json', manifest)
    owner.database().update(job['id'], status='running', stage='second', error=None, ended_at=None)


def test_reconcile_leaves_a_run_with_a_live_external_lease_active(resume_service):
    """A detached stage subprocess from the previous process still owns the run and may still be working."""
    client, owner, root, job = resume_service
    _running_second_stage(owner, root, job)

    with owner.lease(root / '.worker.lock'):
        owner.reconcile()
        row = owner.lookup(job['id'])
        assert row['status'] == 'running'
        assert row['error'] is None
        assert json.loads((root / 'manifest.json').read_text())['stages'][0]['status'] == 'running'


def test_reclaim_continues_the_run_once_the_detached_lease_is_released(resume_service, monkeypatch):
    """After its orphaned subprocess exits, the run recovers and resumes from the stage it stopped in."""
    client, owner, root, job = resume_service
    _running_second_stage(owner, root, job)
    monkeypatch.setattr(workflow, 'plan_for', lambda metadata: (Stage('second', 'second/run.sh', resumes_in_place=True),))
    lease = owner.lease(root / '.worker.lock')

    owner.reclaim_external_workers()
    assert owner.lookup(job['id'])['status'] == 'running', 'a live subprocess must keep blocking reuse'

    lease.close()
    owner.reclaim_external_workers()

    row = owner.lookup(job['id'])
    assert row['status'] == 'queued'
    assert row['resume_in_place'] is True
    assert row['resume_from'] == 'second'
    assert row['auto_resume_count'] == 1


def test_reclaim_retries_a_restart_failure_left_failed_by_an_earlier_recovery(resume_service, monkeypatch):
    """A recovery blocked by the detached lease used to leave the row failed with no automatic retry."""
    client, owner, root, job = resume_service
    _running_second_stage(owner, root, job)
    monkeypatch.setattr(workflow, 'plan_for', lambda metadata: (Stage('second', 'second/run.sh', resumes_in_place=True),))
    owner.database().update(job['id'], status='failed', stage='second', error=owner.RESTART_ERROR,
                            auto_resume_count=0)
    lease = owner.lease(root / '.worker.lock')

    owner.reclaim_external_workers()
    assert owner.lookup(job['id'])['status'] == 'failed'

    lease.close()
    owner.reclaim_external_workers()

    row = owner.lookup(job['id'])
    assert row['status'] == 'queued'
    assert row['resume_from'] == 'second'
    assert row['auto_resume_count'] == 1


def test_delete_on_a_run_with_a_live_external_lease_is_queued_until_it_exits(resume_service, monkeypatch):
    """Delete is offered for an externally held run; it waits for the detached worker instead of racing its files."""
    client, owner, root, job = resume_service
    _running_second_stage(owner, root, job)
    owner.database().update(job['id'], status='failed', error=owner.RESTART_ERROR, auto_resume_count=0)
    monkeypatch.setattr(workflow, 'plan_for', lambda metadata: (Stage('second', 'second/run.sh', resumes_in_place=True),))
    log = owner.log_path(job)
    lease = owner.lease(root / '.worker.lock')

    response = client.delete('/api/jobs/' + job['id'])

    assert response.status_code == 202
    assert response.get_json()['queued'] is True
    assert owner.lookup(job['id'])['pending_delete']['requested_at']
    assert root.is_dir()

    # While the lease is held, recovery neither resumes the queued-for-delete run nor removes its files.
    owner.reclaim_external_workers()
    assert owner.lookup(job['id'])['status'] == 'failed'
    assert root.is_dir()

    lease.close()
    owner.reclaim_external_workers()

    assert owner.database().get(job['id']) is None
    assert not root.exists()
    assert not log.exists()
