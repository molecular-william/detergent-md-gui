"""The published Martini 3 set: one copy under `references/` that every run reads.

The checks here are the module's promises, not its file list: every file of the official set is named once under
`references/`, a name the set does not hold is refused, and an include is a *relative* path resolving from the
directory the topology is read in. The published files are append-only by policy; the version string names the
upstream commit recorded beside them.
"""
import json

import pytest
from dashboard import martini3, paths
from dashboard.execution import run_inputs

LIBRARIES = ('martini_v3.0.0.itp', 'martini_v3.0.0_solvents_v1.itp', 'martini_v3.0.0_ions_v1.itp')


@pytest.fixture
def upstream(tmp_path):
    """A repository-shaped upstream: the lipidome's ITPs, the sugar reference and their licences."""
    root = tmp_path / 'repo'
    itps = root / 'references/M3-Lipid-Parameters/ITPs'
    itps.mkdir(parents=True)
    for name in LIBRARIES:
        (itps / name).write_text(f'; {name}\n[ moleculetype ]\nW 1\n')
    (itps / 'README.md').write_text('put martini_v3.0.0_ffbonded_v2.itp before any other lipid topology\n')
    (root / 'references/M3-Lipid-Parameters/LICENSE.txt').write_text('Apache-2.0\n')
    (root / 'references/martini_v3.0.0_sugars_v2.itp').write_text('; the published sugar reference\n')
    (root / 'references/martini_v3.0.0_sugars_v2.source.json').write_text('{"martini_version": 3}\n')
    return root


def test_every_published_file_is_named_once_under_references(upstream):
    assert set(martini3.names(upstream)) == {*LIBRARIES, 'README.md', 'LICENSE.txt',
                                             *martini3.SUGARS}
    for name in martini3.names(upstream):
        spelling = martini3.relative(name, project_root=upstream)
        assert spelling.startswith('references/') and spelling.endswith(name), spelling
        assert martini3.path(name, project_root=upstream) == upstream / spelling


def test_the_published_file_is_read_where_the_repository_holds_it(upstream):
    source = martini3.path('martini_v3.0.0.itp', project_root=upstream)

    assert source == upstream / 'references/M3-Lipid-Parameters/ITPs/martini_v3.0.0.itp'
    assert source.is_file()
    assert martini3.relative('martini_v3.0.0.itp', project_root=upstream) == \
        'references/M3-Lipid-Parameters/ITPs/martini_v3.0.0.itp'


def test_a_name_the_set_does_not_hold_is_refused(upstream):
    with pytest.raises(ValueError, match='not a file of the published Martini 3 set'):
        martini3.path('martini_v9.9.9.itp', project_root=upstream)
    with pytest.raises(ValueError, match='not a file of the published Martini 3 set'):
        martini3.relative('README.txt', project_root=upstream)


def test_a_missing_published_file_is_refused(upstream):
    (upstream / 'references/M3-Lipid-Parameters/ITPs/martini_v3.0.0_ions_v1.itp').unlink()

    with pytest.raises(ValueError, match='not a file of the published Martini 3 set'):
        martini3.path('martini_v3.0.0_ions_v1.itp', project_root=upstream)


def test_an_include_is_a_relative_path_that_resolves_where_the_topology_is_read(tmp_path, upstream):
    stage = tmp_path / 'runs' / 'abcdef' / 'stages' / '03_minimisation'
    stage.mkdir(parents=True)

    include = martini3.include('martini_v3.0.0.itp', stage, project_root=upstream)

    assert not include.startswith('/'), 'an absolute include does not survive a moved tree'
    assert (stage / include).resolve() == martini3.path('martini_v3.0.0.itp', project_root=upstream).resolve()


def test_system_topology_names_the_published_files_from_the_stage(tmp_path, upstream):
    stage = tmp_path / 'stage'
    stage.mkdir()

    text = martini3.system_topology(stage, 'model.itp', 'DDM', 'test',
                                    force_field='martini_v3.0.0.itp',
                                    solvents='martini_v3.0.0_solvents_v1.itp',
                                    ions='martini_v3.0.0_ions_v1.itp', project_root=upstream)

    for name in martini3.REQUIRED:
        assert f'#include "{martini3.include(name, stage, project_root=upstream)}"' in text


def test_a_published_input_records_the_repository_path(tmp_path, upstream):
    workspace = tmp_path / 'workspace'
    workspace.mkdir()
    with paths.use(paths.Paths(project_root=upstream, workspace=workspace)):
        entry = run_inputs.published('martini_force_field',
                                     martini3.relative('martini_v3.0.0.itp', project_root=upstream),
                                     label='martini_v3.0.0.itp')
    assert (entry['root'], entry['kind']) == ('repo', 'published')
    assert entry['path'] == martini3.relative('martini_v3.0.0.itp', project_root=upstream)
    assert run_inputs.verify_entry(entry, repo_root=upstream) == martini3.path('martini_v3.0.0.itp',
                                                                              project_root=upstream)


def test_the_published_set_is_tracked_so_a_clone_can_read_it():
    """A clone must hold the force field without a download; the upstream benchmark stays out of git.

    The set lives under `references/`, which is mostly untracked upstream reading, so its presence on a developer's
    disk proves nothing about a clone. This reads git's own index -- `.gitignore`'s exceptions are the contract.
    """
    import subprocess

    root = paths.PROJECT_ROOT
    if not (root / '.git').exists():
        pytest.skip('not a git checkout')
    tracked = set(subprocess.run(['git', '-C', str(root), 'ls-files', '--', 'references'],
                                 capture_output=True, text=True, check=True).stdout.splitlines())
    required = [f'references/M3-Lipid-Parameters/ITPs/{name}' for name in martini3.REQUIRED]
    required += ['references/M3-Lipid-Parameters/ITPs/martini_v3.0.0_ffbonded_v2.itp',
                 'references/M3-Lipid-Parameters/ITPs/README.md',
                 'references/M3-Lipid-Parameters/LICENSE.txt',
                 'references/martini_v3.0.0_sugars_v2.itp',
                 'references/martini_v3.0.0_sugars_v2.source.json']
    missing = [path for path in required if path not in tracked]
    assert not missing, f'not tracked, so a clone cannot read the force field: {missing}'
    assert not [path for path in tracked if 'Benchmark' in path or 'autobuild' in path], (
        'the upstream benchmark material and property workbook stay untracked by decision')


def test_the_version_names_the_vendored_upstream():
    """The published version and upstream commit this code serves are the ones recorded beside the vendored set."""
    source = json.loads((paths.PROJECT_ROOT / 'references/M3-Lipid-Parameters.source.json').read_text())
    assert martini3.SOURCE['commit'] == source['commit']
    assert martini3.SOURCE['repository'] == source['repository']
    assert martini3.SOURCE['doi'] == source['doi']
    assert martini3.VERSION == f'v3.0.0-{source["commit"]}'
