"""The parametrization-family migration: move legacy version folders and rewrite the records that name them."""
import json

from dashboard import files
from dashboard.cli import migrate_molecule_families as migration
from dashboard.models.mappings import identity
from dashboard.store import Store

from tests.harness.support import write_aa_fixture


def legacy_world(tmp_path):
    """A project with one legacy versioned molecule and a workspace whose records name its old paths."""
    project, workspace = tmp_path / 'project', tmp_path / 'workspace'
    folder = write_aa_fixture(project / 'molecules', 'MOL')
    legacy = project / 'molecules' / 'MOL' / 'v1'
    legacy.parent.mkdir()
    folder.rename(legacy)
    folder.parent.rmdir()
    metadata = legacy / 'metadata.json'
    record = json.loads(metadata.read_text())
    record['version'] = 'v1'
    metadata.write_text(json.dumps(record))

    draft = {'schema_version': 3, 'name': 'MOL draft', 'molecule_id': 'MOL',
             'molecule_snapshot': {'molecule_id': 'MOL', 'version': 'v1'},
             'beads': [{'name': 'A', 'size': 'R', 'type': 'P1', 'atoms': [1]}],
             'rings': [], 'connections': []}
    drafts = workspace / 'mapping_drafts'
    drafts.mkdir(parents=True)
    files.atomic_json(drafts / 'candidate.json', draft)
    old_hash = identity.previous_candidate_identity(draft)
    old_content = identity.previous_content_identity(draft)
    records = workspace / 'parameterizations' / 'records'
    records.mkdir(parents=True)
    files.atomic_json(records / 'mol.json', {
        'name': 'MOL draft', 'mapping_hash': old_hash, 'mapping_content_hash': old_content,
        'current': {'revision': 1, 'mapping_hash': old_hash},
        'revisions': [{'revision': 1, 'mapping_hash': old_hash}]})

    run = workspace / 'runs' / 'run1'
    files.atomic_json(run / 'manifest.json', {
        'id': 'run1', 'molecule_id': 'MOL',
        'molecule_snapshot': {'id': 'MOL', 'version': 'v1', 'path': 'molecules/MOL/v1',
                              'metadata': record, 'inputs': {'topology': 'molecule.itp'},
                              'atom_count': 5, 'adapter': 'aa-charmm36'},
        'inputs': [{'role': 'molecule', 'path': 'molecules/MOL/v1/molecule.itp'}]})
    files.atomic_json(run / 'stages/common/context.json', {
        'molecule_directory': str(legacy), 'molecule_snapshot': {'id': 'MOL', 'version': 'v1',
                                                               'path': 'molecules/MOL/v1', 'metadata': record}})
    (run / 'stages/common/molecule').mkdir(parents=True)
    (run / 'stages/common/molecule/molecule.itp').write_text(f'#include "{legacy / "molecule.itp"}"\n')
    files.atomic_json(run / 'stages/07_reference/reference.json', {
        'molecule_snapshot': {'id': 'MOL', 'version': 'v1', 'path': 'molecules/MOL/v1',
                              'metadata': record, 'adapter': 'aa-charmm36'},
        'molecule_identity': 'old'})
    store = Store(workspace / 'jobs.sqlite3')
    store.insert({'id': 'run1', 'run_type': 'aa_only', 'status': 'completed', 'molecule_id': 'MOL',
                  'molecule_snapshot': {'id': 'MOL', 'version': 'v1', 'path': 'molecules/MOL/v1',
                                        'metadata': record}})
    return project, workspace, legacy, draft


def test_plan_apply_and_rollback(tmp_path):
    project, workspace, legacy, draft = legacy_world(tmp_path)
    plan = migration.plan(project / 'molecules', workspace, {})
    assert [entry['status'] for entry in plan['moves']] == ['move']
    assert plan['moves'][0]['family'] == 'Swiss-Param'

    migration.apply(plan, project / 'molecules', workspace)

    moved = project / 'molecules' / 'Swiss-Param' / 'MOL'
    assert moved.is_dir() and not legacy.exists()
    metadata = json.loads((moved / 'metadata.json').read_text())
    assert 'version' not in metadata
    rewritten_draft = json.loads((workspace / 'mapping_drafts/candidate.json').read_text())
    assert rewritten_draft['molecule_snapshot'] == {'molecule_id': 'MOL', 'family': 'Swiss-Param'}
    record = json.loads((workspace / 'parameterizations/records/mol.json').read_text())
    assert record['mapping_hash'] == identity.candidate_identity(rewritten_draft)
    manifest = json.loads((workspace / 'runs/run1/manifest.json').read_text())
    assert manifest['molecule_snapshot']['family'] == 'Swiss-Param'
    assert 'version' not in manifest['molecule_snapshot']['metadata']
    assert manifest['molecule_family'] == 'Swiss-Param'
    assert manifest['inputs'][0]['path'] == 'molecules/Swiss-Param/MOL/molecule.itp'
    context = json.loads((workspace / 'runs/run1/stages/common/context.json').read_text())
    assert context['molecule_directory'] == str(moved)
    assert context['molecule_snapshot']['family'] == 'Swiss-Param'
    shim = (workspace / 'runs/run1/stages/common/molecule/molecule.itp').read_text()
    assert 'molecules/Swiss-Param/MOL/molecule.itp' in shim
    job = Store(workspace / 'jobs.sqlite3').get('run1')
    assert job['molecule_family'] == 'Swiss-Param'
    assert job['molecule_snapshot']['family'] == 'Swiss-Param'

    migration.rollback(workspace)
    assert (project / 'molecules' / 'MOL' / 'v1' / 'metadata.json').is_file()
    assert not moved.exists()
    assert json.loads((workspace / 'mapping_drafts/candidate.json').read_text()) == draft
    assert json.loads((workspace / 'runs/run1/manifest.json').read_text())['molecule_snapshot']['version'] == 'v1'
