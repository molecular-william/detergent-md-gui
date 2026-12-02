"""The whole-trajectory migration: report writes nothing, apply deletes only the derived copy, rollback rebuilds it.

Every run is synthetic. The header read is stubbed: a leg's playability is proved by the real trajectory in a live
check, and what these tests own is the accounting -- which file goes, what the ledger records, what a refusal keeps.
"""
import json

from dashboard.cli import migrate_whole_trajectories as migration


def write(path, body=b'x'):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body if isinstance(body, bytes) else body.encode())


def workspace_with_leg(root, *, raw=True, sidecar=False):
    """One protein-detergent leg: mdrun's trajectory, its tpr and structure, and the stage's derived copy."""
    prod = root / 'runs' / 'pdc0001' / 'stages' / '06_assessment' / 'prod'
    write(prod / 'run.gro', 'structure\n0\n 1.0 1.0 1.0\n')
    write(prod / 'run.tpr', 'tpr')
    write(prod / 'whole.xtc', 'whole')
    if raw:
        write(prod / 'run.xtc', 'raw')
    if sidecar:
        write(prod / 'whole.xtc.json', '{}')
    return root


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob('*')) if path.is_file()}


def stub_header(monkeypatch, frames=1000):
    monkeypatch.setattr(migration, '_read_header', lambda workspace, entry: {'frames': frames})


def test_the_report_names_the_copy_and_deletes_nothing(tmp_path, monkeypatch):
    workspace = workspace_with_leg(tmp_path)
    stub_header(monkeypatch)
    before = snapshot(workspace)

    entries = migration.plan(workspace)

    assert [entry['leg'] for entry in entries['runs']] == ['06_assessment']
    assert entries['total_bytes'] == len(b'whole')
    assert snapshot(workspace) == before, 'a report writes nothing'


def test_apply_deletes_the_derived_copy_and_records_how_to_rebuild_it(tmp_path, monkeypatch):
    workspace = workspace_with_leg(tmp_path, sidecar=True)
    stub_header(monkeypatch, frames=1000)

    result = migration.apply(migration.plan(workspace), workspace)

    prod = workspace / 'runs' / 'pdc0001' / 'stages' / '06_assessment' / 'prod'
    assert not (prod / 'whole.xtc').exists()
    assert not (prod / 'whole.xtc.json').exists(), 'the sidecar describes the file that went'
    assert (prod / 'run.xtc').read_bytes() == b'raw', 'the simulation output is never touched'
    assert [entry['leg'] for entry in result['removed']] == ['06_assessment']
    entry = result['removed'][0]
    assert entry['raw_frames'] == 1000
    assert entry['command'] == ['gmx', 'trjconv', '-s', 'run.tpr', '-f', 'run.xtc', '-o', 'whole.xtc',
                                '-pbc', 'mol', '-center']
    assert entry['raw_sha256'] and entry['whole_bytes'] == len(b'whole')
    ledger = json.loads((workspace / migration.DIRECTORY / migration.LEDGER).read_text())
    assert [row['leg'] for row in ledger['entries']] == ['06_assessment']


def test_a_second_apply_finds_nothing_to_do(tmp_path, monkeypatch):
    workspace = workspace_with_leg(tmp_path)
    stub_header(monkeypatch)
    migration.apply(migration.plan(workspace), workspace)

    again = migration.plan(workspace)
    result = migration.apply(again, workspace)

    assert result['removed'] == [] and again['total_bytes'] == 0


def test_a_leg_without_its_raw_trajectory_is_refused_and_keeps_its_copy(tmp_path, monkeypatch):
    workspace = workspace_with_leg(tmp_path, raw=False)
    stub_header(monkeypatch)

    result = migration.apply(migration.plan(workspace), workspace)

    prod = workspace / 'runs' / 'pdc0001' / 'stages' / '06_assessment' / 'prod'
    assert result['removed'] == []
    assert (prod / 'whole.xtc').exists(), 'the only copy of a leg is never deleted'
    assert 'no run.xtc beside it' in result['skipped'][0]['reason']


def test_apply_refuses_while_an_analysis_attempt_is_running(tmp_path, monkeypatch):
    workspace = workspace_with_leg(tmp_path)
    stub_header(monkeypatch)
    attempt = workspace / 'runs' / 'pdc0001' / 'analyses' / 'pdc-structure' / '0001-20261202'
    (attempt / '.work-abc').mkdir(parents=True)
    before = snapshot(workspace)

    entries = migration.plan(workspace)
    assert entries['busy'], 'a live attempt work directory is a running analysis'

    import pytest
    with pytest.raises(migration.Refusal):
        migration.apply(entries, workspace)
    assert snapshot(workspace) == before


def test_rollback_rebuilds_the_copy_with_the_recorded_command(tmp_path, monkeypatch):
    workspace = workspace_with_leg(tmp_path)
    stub_header(monkeypatch)
    migration.apply(migration.plan(workspace), workspace)
    prod = workspace / 'runs' / 'pdc0001' / 'stages' / '06_assessment' / 'prod'
    calls = []

    def fake_run(arguments, **kwargs):
        calls.append((arguments, kwargs.get('cwd')))
        (prod / 'whole.xtc').write_bytes(b'rebuilt')

        class Result:
            returncode, stdout, stderr = 0, '', ''
        return Result()

    monkeypatch.setattr(migration.tools, 'tool_path', lambda name: '/usr/local/bin/gmx')
    monkeypatch.setattr(migration.subprocess, 'run', fake_run)

    result = migration.rollback(workspace)

    assert (prod / 'whole.xtc').read_bytes() == b'rebuilt'
    assert calls[0][0] == ['/usr/local/bin/gmx', 'trjconv', '-s', 'run.tpr', '-f', 'run.xtc', '-o', 'whole.xtc',
                           '-pbc', 'mol', '-center']
    assert result['failed'] == []
    assert not (workspace / migration.DIRECTORY / migration.LEDGER).exists(), 'the ledger went with the rebuild'


def test_rollback_refuses_a_leg_whose_raw_trajectory_changed(tmp_path, monkeypatch):
    workspace = workspace_with_leg(tmp_path)
    stub_header(monkeypatch)
    migration.apply(migration.plan(workspace), workspace)
    prod = workspace / 'runs' / 'pdc0001' / 'stages' / '06_assessment' / 'prod'
    (prod / 'run.xtc').write_bytes(b'a different trajectory')
    monkeypatch.setattr(migration.tools, 'tool_path', lambda name: '/usr/local/bin/gmx')
    monkeypatch.setattr(migration.subprocess, 'run', lambda *a, **k: (_ for _ in ()).throw(AssertionError('ran')))

    result = migration.rollback(workspace)

    assert result['restored'] == []
    assert 'changed since the migration' in result['failed'][0]['reason']
    assert (workspace / migration.DIRECTORY / migration.LEDGER).is_file(), 'a failed rollback keeps the ledger'
