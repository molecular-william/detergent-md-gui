"""The factory fixture builds an application the test owns.

The autouse fixture patched the import-time singleton and had to remember six attributes; the
factory builds an application instead, so what a test touches is that application's own
coordinator and its own workspace. This pins the fixture itself, since the migration depends on
it being a real second application and not a second name for the singleton.
"""
from dashboard.app import default_coordinator


def test_the_fixture_builds_an_application_of_its_own(dashboard):
    assert dashboard.coordinator is not default_coordinator
    assert dashboard.coordinator.app is dashboard.app
    assert dashboard.client.get('/api/jobs').status_code == 200


def test_the_factory_workspace_is_the_tests_own(dashboard):
    """The database and run directories hang off the workspace the factory chose."""
    assert dashboard.coordinator.DATA == dashboard.paths.database
    assert dashboard.paths.database.parent == dashboard.paths.workspace
    assert dashboard.paths.runs.parent == dashboard.paths.workspace


def test_the_factory_accepts_config_for_the_application(tmp_path):
    from tests.harness import factory
    built = factory.build(tmp_path, MAX_CONTENT_LENGTH=2048)
    assert built.app.config['MAX_CONTENT_LENGTH'] == 2048
    assert built.app.config['DISABLE_COORDINATOR'] is True, 'config defaults still apply'


def test_the_launcher_serves_the_application_the_module_imported(monkeypatch):
    """One process, one coordinator.

    `dashboard.app` builds its application at import time. The launcher used to call the factory a second time,
    so the server ran with two coordinators over one database. Each registered its own completion hook, so a
    finished run queued two analyses that could mint the same attempt directory: the worker that lost the run's
    lock recorded a failure over the winner's record, and the kinds behind it were never queued.
    """
    import os

    from dashboard import app as app_module
    from dashboard.cli import serve
    from dashboard.constants import HOST
    from dashboard.execution import tools

    served, ensured = [], []
    monkeypatch.setattr(app_module.app, 'run', lambda **kwargs: served.append(kwargs))
    monkeypatch.setattr(tools, 'ensure_declared_tools', lambda: ensured.append(True) or {})

    def refuse_a_second_application(*_args, **_kwargs):
        raise AssertionError('the launcher built a second application over the same workspace')

    monkeypatch.setattr(app_module, 'create_app', refuse_a_second_application)
    previous = os.environ.get('DASHBOARD_FEATURES')
    try:
        serve.main(['--port', '5999'])
    finally:
        if previous is None:
            os.environ.pop('DASHBOARD_FEATURES', None)
        else:
            os.environ['DASHBOARD_FEATURES'] = previous

    assert served == [{'host': HOST, 'port': 5999, 'debug': False}]
    assert ensured == [True], 'start-up fills missing tool entries before serving'
