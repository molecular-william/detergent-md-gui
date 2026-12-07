"""Renaming one run: the move, the row, every reference, retirement and the refusals that write nothing.

The batch migration's own tests pin `cli/rename_runs`; these pin the one service both it and the web route use.
"""
import json

import pytest
from dashboard import files
from dashboard.execution import rename
from dashboard.store import Store


def write_json(path, value):
    files.atomic_json(path, value)


def make_run(workspace, run_id, label, *, status='completed', run_type='cg', reference_run_id=None,
             created='2026-11-01T00:00:00+00:00', layout_version=None):
    """One stored run: its directory, manifest, inputs record, an analysis record and (optionally) parameterizations."""
    run = workspace / 'runs' / run_id
    (run / 'inputs').mkdir(parents=True)
    (run / 'inputs' / 'note.txt').write_text('note')
    inputs = [{'role': 'generated', 'label': 'note.txt', 'kind': 'generated', 'root': 'run',
               'path': 'inputs/note.txt'}]
    manifest = {'id': run_id, 'label': label, 'run_type': run_type, 'status': status, 'inputs': inputs}
    if reference_run_id is not None:
        manifest['reference_run_id'] = reference_run_id
        manifest['shared_reference'] = {'source_run_id': reference_run_id, 'edition': 1}
        manifest['stages'] = [{
            'name': '1_AA-reference',
            'source_run': reference_run_id,
            'shared_reference': {'source_run_id': reference_run_id},
            'log': f'/work/runs/{run_id}/logs/1_AA-reference.log',
            'command': ['bash', 'run.sh'],
        }]
    if layout_version is not None:
        manifest['layout_version'] = layout_version
    write_json(run / 'manifest.json', manifest)
    write_json(run / 'inputs' / 'inputs.json', {'inputs': inputs})
    write_json(run / 'provenance.json',
               {'reference': {'run_id': reference_run_id} if reference_run_id else {}})
    attempt = run / 'analyses' / 'snapshots' / '0001-20261116'
    attempt.mkdir(parents=True)
    write_json(attempt / 'request.json', {'run': str(run), 'kind': 'snapshots'})
    write_json(attempt / 'manifest.json', {'id': 'attempt1', 'status': 'completed',
                                           'directory': 'analyses/snapshots/0001-20261116'})
    write_json(attempt / 'result.json', {'run': run_id})
    write_json(attempt / 'progress.json', {'done': 1})
    job = {'id': run_id, 'label': label, 'status': status, 'run_type': run_type, 'created': created,
           'analyses': [{'id': 'attempt1', 'status': 'completed',
                         'directory': 'analyses/snapshots/0001-20261116'}]}
    if reference_run_id is not None:
        job['reference_run_id'] = reference_run_id
        job['shared_reference'] = {'source_run_id': reference_run_id, 'edition': 1}
    if layout_version is not None:
        job['layout_version'] = layout_version
    Store(workspace / 'jobs.sqlite3').insert(job)
    return run


def make_parameterization(workspace, run_id):
    records = workspace / 'parameterizations' / 'records'
    jobs = workspace / 'parameterizations' / 'jobs'
    records.mkdir(parents=True)
    jobs.mkdir(parents=True)
    write_json(records / 'DDM.json',
               {'current': {'aa_reference': {'run_id': run_id, 'reference_edition': 1}},
                'engine_command': ['bash', f'/work/fit-{run_id}/fit.sh']})
    write_json(jobs / '019.json', {'id': '019', 'aa_reference': {'run_id': run_id},
                                   'reference_run_id': run_id, 'work': f'/work/fit-{run_id}'})


def snapshot(root):
    """Every file's bytes, excluding the ledger the rename itself writes when asked to.

    SQLite's own `-wal` and `-shm` side files are excluded: a read through the store creates them, and they are
    journal housekeeping, not a change to a run, a row or a record.
    """
    hashes = {}
    for path in sorted(root.rglob('*')):
        relative = path.relative_to(root).as_posix()
        if not path.is_file() or path.is_symlink():
            continue
        if relative == '.named-migration' or relative.startswith('.named-migration/'):
            continue
        if path.name in ('jobs.sqlite3-wal', 'jobs.sqlite3-shm'):
            continue
        hashes[relative] = files.sha256(path)
    return hashes


def rows(workspace):
    with Store(workspace / 'jobs.sqlite3').connection() as database:
        return database.execute('SELECT id, data, revision FROM jobs ORDER BY id').fetchall()


def test_rename_one_moves_the_directory_rewrites_every_reference_and_retires_the_old_name(tmp_path):
    source = make_run(tmp_path, 'aa0000000001', 'DDM AA reference')
    consumer = make_run(tmp_path, 'aa0000000002', 'DDM-CG-100ns', reference_run_id='aa0000000001',
                        created='2026-11-02T00:00:00+00:00')
    (source / 'stages').mkdir()
    (source / 'stages' / 'out.dat').write_bytes(b'out')
    entry = {'role': 'source', 'label': 'out.dat', 'kind': 'run-output', 'root': 'runs',
             'path': 'aa0000000001/stages/out.dat'}
    manifest = json.loads((consumer / 'manifest.json').read_text())
    manifest['inputs'].append(entry)
    write_json(consumer / 'manifest.json', manifest)
    inputs = json.loads((consumer / 'inputs' / 'inputs.json').read_text())
    inputs['inputs'].append(entry)
    write_json(consumer / 'inputs' / 'inputs.json', inputs)
    make_parameterization(tmp_path, 'aa0000000001')

    outcome = rename.rename_one(tmp_path, 'aa0000000001', 'DDM-AA-reference')

    new = 'DDM-AA-reference'
    assert outcome['job']['id'] == new
    assert outcome['verification'] == []
    assert (tmp_path / 'runs' / new).is_dir()
    assert not (tmp_path / 'runs' / 'aa0000000001').exists()
    store = Store(tmp_path / 'jobs.sqlite3')
    assert store.get('aa0000000001') is None
    assert 'aa0000000001' in store.retired_names()
    assert json.loads((tmp_path / 'runs' / new / 'manifest.json').read_text())['id'] == new
    assert outcome['job']['label'] == new
    assert store.get(new)['label'] == new
    assert json.loads((tmp_path / 'runs' / new / 'manifest.json').read_text())['label'] == new

    consumer_manifest = json.loads((tmp_path / 'runs' / 'aa0000000002' / 'manifest.json').read_text())
    assert consumer_manifest['reference_run_id'] == new
    assert consumer_manifest['shared_reference']['source_run_id'] == new
    assert consumer_manifest['inputs'][-1]['path'] == f'{new}/stages/out.dat'
    consumer_job = store.get('aa0000000002')
    assert consumer_job['label'] == 'DDM-CG-100ns'
    assert consumer_job['reference_run_id'] == new
    assert consumer_job['shared_reference']['source_run_id'] == new

    source_request = json.loads((tmp_path / 'runs' / new / 'analyses' / 'snapshots' / '0001-20261116'
                                 / 'request.json').read_text())
    assert source_request['run'].endswith(new) and 'aa0000000001' not in source_request['run']
    record = json.loads((tmp_path / 'parameterizations' / 'records' / 'DDM.json').read_text())
    assert record['current']['aa_reference']['run_id'] == new
    job_record = json.loads((tmp_path / 'parameterizations' / 'jobs' / '019.json').read_text())
    assert job_record['aa_reference']['run_id'] == new and job_record['reference_run_id'] == new

    assert rename.leftovers(tmp_path, ['aa0000000001']) == []
    ledger = json.loads((tmp_path / '.named-migration' / 'run-rename.json').read_text())
    assert [item['old'] for item in ledger['runs']] == ['aa0000000001']
    assert ledger['runs'][0]['origin'] == 'web'


def refused(tmp_path, old, new, error):
    """The refusal, with nothing changed: no directory moved, no row changed, no ledger entry."""
    before = snapshot(tmp_path)
    with pytest.raises(error):
        rename.rename_one(tmp_path, old, new)
    assert snapshot(tmp_path) == before
    assert not (tmp_path / '.named-migration' / 'run-rename.json').exists()


def test_an_invalid_name_is_refused_without_writing(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference')
    refused(tmp_path, 'aa0000000001', 'not a name!', rename.RenameRefused)


def test_the_same_name_is_refused_without_writing(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference')
    refused(tmp_path, 'aa0000000001', 'aa0000000001', rename.RenameRefused)


def test_a_name_taken_by_another_run_is_refused_without_writing(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference')
    make_run(tmp_path, 'aa0000000002', 'already here', created='2026-11-02T00:00:00+00:00')
    refused(tmp_path, 'aa0000000001', 'aa0000000002', rename.RenameBlocked)


def test_a_retired_name_is_refused_without_writing(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference')
    Store(tmp_path / 'jobs.sqlite3').retire('retired-name')
    refused(tmp_path, 'aa0000000001', 'retired-name', rename.RenameBlocked)


def test_a_busy_run_refuses_without_writing(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference', status='running')
    refused(tmp_path, 'aa0000000001', 'renamed', rename.RenameBlocked)


def test_a_busy_analysis_refuses_without_writing(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference')
    job = Store(tmp_path / 'jobs.sqlite3').get('aa0000000001')
    job['analyses'][0]['status'] = 'queued'
    Store(tmp_path / 'jobs.sqlite3').update('aa0000000001', analyses=job['analyses'])
    refused(tmp_path, 'aa0000000001', 'renamed', rename.RenameBlocked)


def test_precheck_ignores_a_busy_workspace_so_the_coordinator_can_queue_it(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference', status='running')

    assert rename.precheck(tmp_path, 'aa0000000001', 'renamed') == {
        'old': 'aa0000000001', 'new': 'renamed', 'status': 'rename'}
    assert rename.busy(tmp_path) == ['aa0000000001']


def test_an_existing_target_directory_is_refused_without_writing(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference')
    (tmp_path / 'runs' / 'renamed').mkdir()
    refused(tmp_path, 'aa0000000001', 'renamed', rename.RenameBlocked)


def test_a_case_only_rename_moves_the_run_to_its_new_spelling(tmp_path):
    make_run(tmp_path, 'Glucose-AA', 'Glucose AA')

    outcome = rename.rename_one(tmp_path, 'Glucose-AA', 'glucose-aa')

    assert outcome['job']['id'] == 'glucose-aa'
    assert (tmp_path / 'runs' / 'glucose-aa').is_dir()
    assert not (tmp_path / 'runs' / 'Glucose-AA').exists()
    assert Store(tmp_path / 'jobs.sqlite3').get('glucose-aa')['id'] == 'glucose-aa'
    assert 'Glucose-AA' in Store(tmp_path / 'jobs.sqlite3').retired_names()


def test_a_second_attempt_to_rename_the_same_run_changes_nothing(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference')
    rename.rename_one(tmp_path, 'aa0000000001', 'DDM-AA-reference')
    after = snapshot(tmp_path)

    with pytest.raises(rename.RenameBlocked):
        rename.rename_one(tmp_path, 'aa0000000001', 'DDM-AA-reference')

    assert snapshot(tmp_path) == after


def test_a_pre_2_0_console_log_follows_its_run(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference')
    (tmp_path / 'aa0000000001.log').write_text('old console output')

    rename.rename_one(tmp_path, 'aa0000000001', 'DDM-AA-reference')

    assert (tmp_path / 'DDM-AA-reference.log').read_text() == 'old console output'
    assert not (tmp_path / 'aa0000000001.log').exists()


def test_an_occupied_console_log_target_is_refused_before_anything_moves(tmp_path):
    """The log is moved after the directory, so an occupied target would otherwise abort a half-done rename."""
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference')
    (tmp_path / 'aa0000000001.log').write_text('old console output')
    (tmp_path / 'DDM-AA-reference.log').write_text('someone else')

    refused(tmp_path, 'aa0000000001', 'DDM-AA-reference', rename.RenameBlocked)

    assert (tmp_path / 'runs' / 'aa0000000001').is_dir()


def test_a_layout_2_run_keeps_its_log_in_the_run_tree(tmp_path):
    make_run(tmp_path, 'aa0000000001', 'DDM AA reference', layout_version=2)
    (tmp_path / 'aa0000000001.log').write_text('not this run\'s log')

    rename.rename_one(tmp_path, 'aa0000000001', 'DDM-AA-reference')

    assert (tmp_path / 'aa0000000001.log').read_text() == 'not this run\'s log'
    assert not (tmp_path / 'DDM-AA-reference.log').exists()
