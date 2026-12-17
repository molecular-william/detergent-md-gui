"""The Martini 3 source migration: one copy under references/, records and stage digests rewritten once.

Every fixture is a temporary project and workspace; the live workspace is never read or written.
"""
import hashlib
import json

import pytest
from dashboard import files, martini3
from dashboard.cli import migrate_martini3_source as migration
from dashboard.store import Store

MARTINI = 'martini_v3.0.0.itp'
SOLVENTS = 'martini_v3.0.0_solvents_v1.itp'
OLD_INCLUDE = '../../../../martini3/v3.0.0-2121527/'


def upstream(project):
    itps = project / 'references' / 'M3-Lipid-Parameters' / 'ITPs'
    itps.mkdir(parents=True)
    for name in (MARTINI, SOLVENTS, 'martini_v3.0.0_ions_v1.itp'):
        (itps / name).write_text(f'; {name}\n[ moleculetype ]\nW 1\n')
    (itps / 'README.md').write_text('readme\n')
    (project / 'references' / 'M3-Lipid-Parameters' / 'LICENSE.txt').write_text('Apache-2.0\n')
    (project / 'references' / 'martini_v3.0.0_sugars_v2.itp').write_text('; sugars\n')
    (project / 'references' / 'martini_v3.0.0_sugars_v2.source.json').write_text('{"martini_version": 3}\n')


def entry(name, role='martini_force_field'):
    old = f'martini3/{martini3.VERSION}/{name}'
    return {'role': role, 'label': name, 'kind': 'published', 'root': 'workspace', 'path': old}


def world(tmp_path):
    project, workspace = tmp_path / 'project', tmp_path / 'workspace'
    upstream(project)
    run = workspace / 'runs' / 'r1'
    stage = run / 'stages' / '4_CG_sim'
    stage.mkdir(parents=True)
    topology = stage / 'system_EMPTY.top'
    topology.write_text(f'#include "{OLD_INCLUDE}{MARTINI}"\n'
                        f'#include "{OLD_INCLUDE}{SOLVENTS}"\n'
                        '#include "DDM.itp"\n')
    old_sha = hashlib.sha256(topology.read_bytes()).hexdigest()
    inputs = [entry(MARTINI), entry(SOLVENTS, 'martini_solvents')]
    files.atomic_json(run / 'manifest.json', {
        'id': 'r1', 'run_type': 'cg', 'settings': {
            'force_field': {'repository': 'repo', 'commit': '2121527', 'doi': '10.0', 'license': 'Apache-2.0',
                            'version': martini3.VERSION, 'files': [MARTINI, SOLVENTS],
                            'root': str(workspace / 'martini3')}},
        'inputs': inputs,
        'inputs_sha256': {'4_CG_sim/system_EMPTY.top': old_sha},
        'stages': [{'name': 'CG simulation', 'cwd': str(stage),
                    'inputs_sha256': {'system_EMPTY.top': old_sha},
                    'dependency_sha256': {'4_CG_sim/system_EMPTY.top': old_sha},
                    'outputs_sha256': {}}]})
    files.atomic_json(run / 'inputs' / 'inputs.json', {'inputs': inputs})
    files.atomic_json(run / 'provenance.json', {'code': {}, 'inputs': inputs, 'reference': None})
    work = workspace / 'parameterizations' / 'work' / 'job' / '3_initial_CG'
    work.mkdir(parents=True)
    (work / 'topol.top').write_text(f'#include "{OLD_INCLUDE}{MARTINI}"\n#include "model.itp"\n')
    # Historical snapshots are left alone.
    history = run / 'resume_history' / '0001'
    history.mkdir(parents=True)
    files.atomic_json(history / 'manifest.before.json', {'inputs': [entry(MARTINI)]})
    (stage / '#system_EMPTY.top.1#').write_text(f'#include "{OLD_INCLUDE}{MARTINI}"\n')
    return project, workspace, run, stage, work


def snapshot(root):
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob('*'))
            if path.is_file() and path.name != 'jobs.sqlite3'
            and migration.BACKUP.as_posix() not in path.relative_to(root).as_posix()}


def test_the_dry_run_reports_every_rewrite_and_writes_nothing(tmp_path):
    project, workspace, run, stage, work = world(tmp_path)
    before = snapshot(workspace)

    entries = migration.plan(workspace, project_root=project)

    assert entries['busy'] == []
    written = {(item['path'], item['kind']) for item in entries['entries'] if item['status'] == 'write'}
    assert ('runs/r1/stages/4_CG_sim/system_EMPTY.top', 'topology') in written
    assert ('runs/r1/manifest.json', 'record') in written
    assert ('runs/r1/inputs/inputs.json', 'record') in written
    assert ('runs/r1/provenance.json', 'record') in written
    assert ('parameterizations/work/job/3_initial_CG/topol.top', 'topology') in written
    assert not any('resume_history' in path or path.endswith('#') for path, _ in written)
    assert snapshot(workspace) == before, 'a dry run reads only'
    assert not (workspace / migration.BACKUP).exists()


def test_apply_rewrites_includes_records_and_digests(tmp_path):
    project, workspace, run, stage, work = world(tmp_path)
    top = stage / 'system_EMPTY.top'

    migration.apply(migration.plan(workspace, project_root=project), workspace, project_root=project)

    text = top.read_text()
    include = martini3.include(MARTINI, stage, project_root=project)
    assert f'#include "{include}"' in text and 'martini3/' not in text
    assert (stage / include).resolve() == martini3.path(MARTINI, project_root=project).resolve()
    assert '#include "DDM.itp"' in text
    manifest = json.loads((run / 'manifest.json').read_text())
    assert all(item['root'] == 'repo' for item in manifest['inputs'])
    assert [item['path'] for item in manifest['inputs']] == [martini3.relative(name, project_root=project)
                                                             for name in (MARTINI, SOLVENTS)]
    assert manifest['settings']['force_field']['root'] == 'references'
    assert manifest['settings']['force_field']['version'] == martini3.VERSION
    new_sha = hashlib.sha256(top.read_bytes()).hexdigest()
    assert manifest['inputs_sha256']['4_CG_sim/system_EMPTY.top'] == new_sha
    assert manifest['stages'][0]['inputs_sha256']['system_EMPTY.top'] == new_sha
    assert manifest['stages'][0]['dependency_sha256']['4_CG_sim/system_EMPTY.top'] == new_sha
    for name in ('inputs/inputs.json', 'provenance.json'):
        document = json.loads((run / name).read_text())
        assert document['inputs'][0]['root'] == 'repo'
        assert document['inputs'][0]['path'] == martini3.relative(MARTINI, project_root=project)
    assert 'martini3/' not in (work / 'topol.top').read_text()
    assert 'martini3/' in (run / 'resume_history/0001/manifest.before.json').read_text(), \
        'a historical snapshot is never rewritten'
    assert 'martini3/' in (stage / '#system_EMPTY.top.1#').read_text(), 'a GROMACS backup is left alone'


def test_the_second_plan_is_unchanged_and_rollback_restores_every_byte(tmp_path):
    project, workspace, *_ = world(tmp_path)
    before = snapshot(workspace)
    migration.apply(migration.plan(workspace, project_root=project), workspace, project_root=project)
    after = snapshot(workspace)

    entries = migration.plan(workspace, project_root=project)

    assert not [item for item in entries['entries'] if item['status'] == 'write']
    assert migration.apply(entries, workspace, project_root=project) == []
    assert snapshot(workspace) == after
    assert migration.rollback(workspace) == 5
    assert snapshot(workspace) == before


def test_an_unknown_published_name_refuses_the_whole_plan(tmp_path):
    project, workspace, run, stage, _ = world(tmp_path)
    (stage / 'system_EMPTY.top').write_text(f'#include "{OLD_INCLUDE}not_published.itp"\n')

    with pytest.raises(migration.Refusal, match='not a file of the published Martini 3 set'):
        migration.plan(workspace, project_root=project)


def test_a_working_run_refuses_apply(tmp_path):
    project, workspace, *_ = world(tmp_path)
    Store(workspace / 'jobs.sqlite3').insert({'id': 'busy1', 'run_type': 'cg', 'status': 'running'})

    entries = migration.plan(workspace, project_root=project)

    assert entries['busy'] == ['busy1']
    with pytest.raises(RuntimeError, match='busy1'):
        migration.apply(entries, workspace, project_root=project)
