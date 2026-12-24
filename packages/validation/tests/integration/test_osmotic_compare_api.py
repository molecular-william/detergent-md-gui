"""The comparison routes: per-run series rows, the figure, and parameterized mappings at the door."""
import json
from dataclasses import replace

from dashboard.models.bonded import parameterization
from dashboard.models.mappings import context as mapping_context
from dashboard.models.mappings import store as mapping_store
from detergent_validation.execution.adapters import osmotic as osmotic_adapter

from tests.harness.validation_fixtures import save_mapping

SERIES = '/api/osmotic/series'
FIGURE = '/api/osmotic/figure.png'
QUEUE = '/api/osmotic/series'


def _condition(run_dir, name, *, requested, achieved, pressure=None):
    directory = run_dir / 'stages' / '01_simulate' / 'conditions' / name
    directory.mkdir(parents=True)
    (directory / 'osmotic_condition.json').write_text(json.dumps({
        'molality_requested': requested, 'molality_achieved': achieved, 'solute_molecules': 4,
        'temperature': 308.15, 'production_ps': 500000.0, 'equilibration_ps': 10000.0,
        'output_interval_ps': 10.0, 'paths': {}}))
    (directory / 'condition.json').write_text(json.dumps({'status': 'complete'}))
    if pressure is not None:
        (directory / 'osmotic-pressure.json').write_text(json.dumps({
            'pressure_bar': pressure, 'pressure_error_bar': 0.5, 'frames': 100}))


def _run(root, name, *, molecule='Lactose', label='M3 reference — LAC', conditions=(), expected=()):
    run_dir = root / name
    run_dir.mkdir(parents=True)
    (run_dir / 'manifest.json').write_text(json.dumps({
        'run_type': 'osmotic', 'molecule_id': molecule,
        'solute_model': {'kind': 'm3_reference', 'label': label, 'entry': 'LAC'},
        'settings': {'molalities': list(expected)},
        'series': {'conditions': [{'molality': value} for value in expected]},
        'prepared_at': '2026-12-19T00:00:00+00:00'}))
    for item in conditions:
        _condition(run_dir, **item)
    return run_dir


def test_two_runs_at_one_molality_are_two_series_rows(dashboard):
    root = dashboard.coordinator.RUNS
    _run(root, 'LAC-M3', conditions=[
        {'name': '00_0.5molal', 'requested': 0.5, 'achieved': 0.5, 'pressure': 13.5}], expected=[0.5])
    _run(root, 'LAC-FIT', label='parameterized fit',
         conditions=[{'name': '00_0.5molal', 'requested': 0.5, 'achieved': 0.5, 'pressure': 14.5}],
         expected=[0.5])
    with dashboard.client as c:
        response = c.get(SERIES)
    assert response.status_code == 200, response.get_data(as_text=True)
    body = response.get_json()
    assert {row['run_id'] for row in body['series']} == {'LAC-M3', 'LAC-FIT'}
    assert all(row['n_conditions'] == 1 for row in body['series'])
    assert all(row['conditions'][0]['reference']['pressure_bar'] > 0 for row in body['series'])


def test_the_figure_route_returns_a_png_for_the_selection(dashboard):
    root = dashboard.coordinator.RUNS
    _run(root, 'LAC-M3', conditions=[
        {'name': '00_0.5molal', 'requested': 0.5, 'achieved': 0.5, 'pressure': 13.5}], expected=[0.5])
    with dashboard.client as c:
        response = c.post(FIGURE, json={'runs': ['LAC-M3']})
    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.content_type == 'image/png'
    assert response.get_data()[:8] == b'\x89PNG\r\n\x1a\n'


def test_the_figure_route_refuses_unknown_ids_and_an_empty_selection(dashboard):
    with dashboard.client as c:
        assert c.post(FIGURE, json={'runs': ['no-such-run']}).status_code == 400
        assert c.post(FIGURE, json={'runs': []}).status_code == 400
        assert c.post(FIGURE, json={'runs': [str(index) for index in range(10)]}).status_code == 400


def test_the_figure_route_takes_and_validates_the_overall_dimensions(dashboard):
    root = dashboard.coordinator.RUNS
    _run(root, 'LAC-M3', conditions=[
        {'name': '00_0.5molal', 'requested': 0.5, 'achieved': 0.5, 'pressure': 13.5}], expected=[0.5])
    with dashboard.client as c:
        response = c.post(FIGURE, json={'runs': ['LAC-M3'], 'width': 6, 'height': 5})
        assert response.status_code == 200, response.get_data(as_text=True)
        assert response.get_data()[:8] == b'\x89PNG\r\n\x1a\n'
        for bad in ({'width': 1}, {'height': 25}, {'width': 'wide'}, {'height': True}):
            assert c.post(FIGURE, json={'runs': ['LAC-M3'], **bad}).status_code == 400


def _saved_parameterized(dashboard):
    saved = save_mapping(dashboard, 'Maltose')
    context = mapping_context.build_context(dashboard.coordinator.ROOT / 'molecules', 'Maltose')
    mapping = mapping_store.get(saved['file'], context=context)
    coordinate_text = ('test solute\n    1\n'
                       '    1LIG1   B01    1   0.000   0.000   0.000\n'
                       '   2.00000   2.00000   2.00000\n')
    parameterization.save_initial(mapping, {
        'engine': 'initial', 'engine_default_source': 'published', 'ensemble': {'frames': None},
        'options': {'constraints_threshold': 10000, 'temperature_k': 300.0,
                    'torsion_model': 'legacy', 'torsion_scale': 1.0},
        'topology': '[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n1 SP4r 1 LIG1 B01 1 0 54\n',
        'aa_reference': None, 'checks': {},
    }, coordinates={'mapped.gro': coordinate_text})
    return saved


def test_only_a_parameterized_mapping_is_accepted_as_a_generated_solute(dashboard, monkeypatch):
    from dashboard.execution.coordination.coordinator import Coordinator

    monkeypatch.setattr(Coordinator, 'run_job', lambda self, jid, worker=None: None)
    saved = _saved_parameterized(dashboard)
    with dashboard.client as c:
        response = c.post(QUEUE, json={'molecule_id': 'Maltose', 'solute_model_kind': 'parameterized_mapping',
                                       'mapping_candidate': saved['file'], 'molalities': [1.0]})
    assert response.status_code == 201, response.get_data(as_text=True)
    body = response.get_json()
    assert body['solute_model_kind'] == 'parameterized_mapping'
    jobs = [job for job in dashboard.coordinator.database().all() if job.get('run_type') == 'osmotic']
    assert len(jobs) == 1
    assert jobs[0]['settings']['solute_model_kind'] == 'parameterized_mapping'
    assert 'solute_root' not in jobs[0]['settings']


def test_a_raw_mapping_is_refused_as_a_generated_solute(dashboard, monkeypatch):
    from dashboard.execution.coordination.coordinator import Coordinator

    monkeypatch.setattr(Coordinator, 'run_job', lambda self, jid, worker=None: None)
    saved = save_mapping(dashboard, 'Maltose')
    with dashboard.client as c:
        response = c.post(QUEUE, json={'molecule_id': 'Maltose', 'solute_model_kind': 'parameterized_mapping',
                                       'mapping_candidate': saved['file'], 'molalities': [1.0]})
    assert response.status_code == 400
    assert 'no parameterization revision' in response.get_data(as_text=True)


def test_the_workers_readiness_check_sees_the_parameterized_mapping(dashboard, monkeypatch):
    """The saved mapping survives the worker's pre-flight; only a running probe stops the job before prepare."""
    from dashboard.execution.coordination.coordinator import Coordinator

    monkeypatch.setattr(Coordinator, 'run_job', lambda self, jid, worker=None: None)
    saved = _saved_parameterized(dashboard)
    with dashboard.client as c:
        response = c.post(QUEUE, json={'molecule_id': 'Maltose', 'solute_model_kind': 'parameterized_mapping',
                                       'mapping_candidate': saved['file'], 'molalities': [1.0]})
    assert response.status_code == 201, response.get_data(as_text=True)
    job_id = response.get_json()['run_id']

    reached = []

    def probe_prepare(run_dir, metadata):
        reached.append(metadata)
        raise RuntimeError('probe: prepare reached')

    monkeypatch.setattr(osmotic_adapter, 'PROTOCOL',
                        replace(osmotic_adapter.PROTOCOL, prepare=probe_prepare))
    dashboard.coordinator._run_job(job_id, dashboard.coordinator.WORKERS[job_id])

    row = dashboard.coordinator.lookup(job_id)
    assert reached, 'the worker stopped at readiness before prepare: ' + str(row.get('error'))
    assert 'no saved mapping was selected' not in (row.get('error') or '')
    assert row.get('error') == 'probe: prepare reached'


def test_a_published_reference_is_queued_without_a_mapping_or_solute_root(dashboard, monkeypatch):
    """The reference sugar path needs neither a saved parameterization nor a prepared solute directory."""
    from dashboard.execution.coordination.coordinator import Coordinator

    monkeypatch.setattr(Coordinator, 'run_job', lambda self, jid, worker=None: None)
    with dashboard.client as c:
        response = c.post(QUEUE, json={'molecule_id': 'Lactose', 'solute_model_kind': 'm3_reference',
                                       'molalities': [1.0]})
    assert response.status_code == 201, response.get_data(as_text=True)
    body = response.get_json()
    assert body['solute_model_kind'] == 'm3_reference'
    assert body['mapping_candidate'] is None
    jobs = [job for job in dashboard.coordinator.database().all() if job.get('run_type') == 'osmotic']
    assert len(jobs) == 1
    settings = jobs[0]['settings']
    assert settings['solute_model_kind'] == 'm3_reference'
    assert 'solute_root' not in settings
    assert 'mapping_candidate' not in settings


def test_a_reference_for_a_sugar_without_a_published_entry_is_refused(dashboard, monkeypatch):
    from dashboard.execution.coordination.coordinator import Coordinator

    monkeypatch.setattr(Coordinator, 'run_job', lambda self, jid, worker=None: None)
    with dashboard.client as c:
        response = c.post(QUEUE, json={'molecule_id': 'Maltose', 'solute_model_kind': 'm3_reference',
                                       'molalities': [1.0]})
    assert response.status_code == 400
    assert 'no published Martini 3 sugar entry' in response.get_data(as_text=True)
