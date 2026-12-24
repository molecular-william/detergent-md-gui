"""Migrating pre-version AA reference records to the named molecule selection and identity."""
import copy
import json
import shutil

import pytest
from dashboard import files, paths
from dashboard.analysis.runs import references
from dashboard.cli import migrate_reference_identities as migration
from dashboard.models.molecules import aa

RUN = 'aa0000000001'
MOLECULE = 'Glucose'


def selected(project):
    return aa.selection(project / 'molecules', MOLECULE, 'aa_only')


def legacy_snapshot(project):
    current = selected(project)
    legacy = copy.deepcopy(current)
    legacy.pop('version')
    legacy['name'] = current['id']
    legacy['path'] = f'molecules/{MOLECULE}'
    legacy['metadata'] = {key: value for key, value in current['metadata'].items() if key != 'version'}
    folder = project / 'molecules' / MOLECULE / 'v1'
    names = ('metadata.json', current['inputs']['topology'], current['inputs']['coordinates'])
    legacy['sha256'] = {name: files.sha256(folder / name) for name in names}
    legacy['reference_sha256'] = {'molecule.itp': legacy['sha256'][current['inputs']['topology']]}
    return legacy


def write_run(workspace, project, run=RUN):
    folder = workspace / 'runs' / run / 'stages/07_reference'
    folder.mkdir(parents=True)
    files.atomic_json(workspace / 'runs' / run / 'manifest.json',
                      {'id': run, 'run_type': 'aa_only', 'status': 'completed'})
    (folder / 'lig.gro').write_text('gro\n')
    (folder / 'lig.xtc').write_text('xtc\n')
    files.atomic_json(folder / 'reference.json', {
        'schema_version': 2, 'edition': 1, 'reference_eligible': True,
        'molecule': MOLECULE, 'molecule_snapshot': legacy_snapshot(project),
        'molecule_identity': 'ab' * 32,
        'artifacts': {'lig.gro': 'stages/07_reference/lig.gro',
                      'lig.xtc': 'stages/07_reference/lig.xtc'},
        'sha256': {'stages/07_reference/lig.gro': files.sha256(folder / 'lig.gro'),
                   'stages/07_reference/lig.xtc': files.sha256(folder / 'lig.xtc')},
    })
    return folder / 'reference.json'


@pytest.fixture
def world(tmp_path):
    project, workspace = tmp_path / 'project', tmp_path / 'workspace'
    target = project / 'molecules' / MOLECULE / 'v1'
    shutil.copytree(paths.PROJECT_ROOT / 'molecules' / 'Swiss-Param' / MOLECULE, target)
    metadata = target / 'metadata.json'
    record = json.loads(metadata.read_text())
    record['version'] = 'v1'
    metadata.write_text(json.dumps(record))
    path = write_run(workspace, project)
    return project, workspace, path


def read(path):
    return json.loads(path.read_text())


def test_the_dry_run_reports_the_reference_and_writes_nothing(world):
    project, workspace, path = world
    original = path.read_text()

    entries = migration.plan(workspace, project_root=project)

    assert [(entry['run'], entry['status']) for entry in entries] == [(RUN, 'write')]
    assert entries[0]['version'] == 'v1'
    assert path.read_text() == original
    assert not (workspace / migration.BACKUP).exists()


def test_apply_writes_the_named_selection_and_identity_and_verifies(world):
    project, workspace, path = world
    original = read(path)

    migration.apply(migration.plan(workspace, project_root=project), workspace, project_root=project)

    migrated = read(path)
    current = selected(project)
    assert migrated['molecule_snapshot'] == current
    assert migrated['molecule_identity'] == references.identity(current)
    assert migrated['molecule'] == MOLECULE and migrated['edition'] == 1
    assert migrated['sha256'] == original['sha256']
    assert migrated['artifacts'] == original['artifacts']
    assert references.verify(workspace / 'runs' / RUN, molecule_snapshot=current)['molecule_identity'] == \
        references.identity(current)
    ledger = read(workspace / migration.BACKUP)
    assert ledger['references'][RUN]['original'] == original
    # A second pass has nothing to do and writes nothing.
    assert [entry['status'] for entry in migration.plan(workspace, project_root=project)] == ['unchanged']
    assert migration.apply(migration.plan(workspace, project_root=project), workspace, project_root=project) == []


def test_a_changed_molecule_file_refuses_and_writes_nothing(world):
    project, workspace, path = world
    original = path.read_text()
    topology = project / 'molecules' / MOLECULE / 'v1' / read(path)['molecule_snapshot']['inputs']['topology']
    topology.write_text(topology.read_text() + '\n; changed\n')

    entries = migration.plan(workspace, project_root=project)

    assert entries[0]['status'] == 'refused' and 'changed' in entries[0]['reason']
    with pytest.raises(ValueError, match='writes nothing'):
        migration.apply(entries, workspace, project_root=project)
    assert path.read_text() == original and not (workspace / migration.BACKUP).exists()


def test_a_changed_metadata_value_refuses(world):
    project, workspace, path = world
    record = read(path)
    record['molecule_snapshot']['metadata']['net_charge'] = 1
    files.atomic_json(path, record)

    entries = migration.plan(workspace, project_root=project)

    assert entries[0]['status'] == 'refused' and 'metadata differs' in entries[0]['reason']


def test_one_refused_reference_writes_nothing_for_any_reference(world):
    project, workspace, path = world
    original = path.read_text()
    second = write_run(workspace, project, 'aa0000000002')
    broken = read(second)
    del broken['molecule_snapshot']['id']
    files.atomic_json(second, broken)

    entries = migration.plan(workspace, project_root=project)

    assert {entry['run']: entry['status'] for entry in entries} == {RUN: 'write', 'aa0000000002': 'refused'}
    with pytest.raises(ValueError, match='writes nothing'):
        migration.apply(entries, workspace, project_root=project)
    assert path.read_text() == original and not (workspace / migration.BACKUP).exists()


def test_rollback_restores_the_original_reference(world):
    project, workspace, path = world
    original = read(path)
    migration.apply(migration.plan(workspace, project_root=project), workspace, project_root=project)
    assert read(path) != original

    assert migration.rollback(workspace) == 1

    assert read(path) == original
    assert [entry['status'] for entry in migration.plan(workspace, project_root=project)] == ['write']
    assert migration.rollback(workspace / 'absent-workspace') is None


def test_main_is_a_dry_run_until_apply(world):
    project, workspace, path = world
    original = path.read_text()
    with paths.use(paths.Paths(project_root=project, workspace=workspace)):
        assert migration.main([]) == 0
        assert path.read_text() == original and not (workspace / migration.BACKUP).exists()
        assert migration.main(['--apply']) == 0
        assert read(path)['molecule_snapshot']['version'] == 'v1'
        assert migration.main(['--rollback']) == 0
        assert path.read_text() == original
