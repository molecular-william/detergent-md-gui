"""Path selection is scoped; importing modules never creates workspace state."""
import pytest
from dashboard import paths


def test_relative_workspace_and_nested_scopes(tmp_path):
    first = paths.Paths(project_root=tmp_path, workspace='one')
    second = paths.Paths(project_root=tmp_path, workspace='two')
    assert first.database == tmp_path/'one/jobs.sqlite3'
    with paths.use(first):
        assert paths.current() == first
        with paths.use(second):
            assert paths.current() == second
        assert paths.current() == first
    assert not first.workspace.exists()
    assert not second.workspace.exists()


def test_workspace_symlink_is_rejected(tmp_path):
    target = tmp_path/'target'; target.mkdir()
    alias = tmp_path/'alias'; alias.symlink_to(target, target_is_directory=True)
    with pytest.raises(ValueError, match='symbolic link'):
        paths.Paths(workspace=alias)


def test_environment_workspace_is_resolved_when_requested(tmp_path, monkeypatch):
    monkeypatch.setenv('DASHBOARD_WORKSPACE', str(tmp_path/'first'))
    assert paths.default_paths().workspace == tmp_path/'first'
    monkeypatch.setenv('DASHBOARD_WORKSPACE', str(tmp_path/'second'))
    assert paths.default_paths().workspace == tmp_path/'second'


def test_host_config_is_under_workspace_and_selects_the_workspace(tmp_path, monkeypatch):
    """The editable config belongs to the ignored host tree; workspace/config/dashboard-paths.json picks the store."""
    monkeypatch.delenv('DASHBOARD_WORKSPACE', raising=False)
    monkeypatch.setattr(paths, 'PROJECT_ROOT', tmp_path)
    assert paths.config_file('tools.json', tmp_path) == tmp_path/'workspace'/'config'/'tools.json'
    config = tmp_path/'workspace'/'config'
    config.mkdir(parents=True)
    (config/'dashboard-paths.json').write_text('{"workspace": "chosen"}')
    assert paths.default_paths().workspace == (tmp_path/'chosen').resolve()
    assert paths.Paths(project_root=tmp_path).workspace == (tmp_path/'workspace'/'dashboard').resolve()
