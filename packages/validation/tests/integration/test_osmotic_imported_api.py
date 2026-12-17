"""The osmotic catalogue and series route for imported CG models attached to carbohydrates.

The imported record is created through the core store in the fixture workspace, so the route reads the same store
and record folder a real import writes. The series route still refuses a non-carbohydrate even when it carries an
imported model, and a successful launch records the imported id and folder in the job's settings.
"""
from dashboard.execution.coordination.coordinator import Coordinator
from dashboard.models import cg_imports

CATALOGUE = '/api/osmotic/catalogue'
SERIES = '/api/osmotic/series'

TOPOLOGY = """[ moleculetype ]
MALT 1

[ atoms ]
 1 SP1r 1 MALT B01 1 0.0 54.0
 2 SP1r 1 MALT B02 2 0.0 54.0
 3 TC4 1 MALT B03 3 0.0 0.0
 4 C1 1 MALT B04 4 0.0 72.0
 5 TC4 1 MALT B05 5 0.0 0.0
"""


def _gro():
    rows = [('MALT', 'B01', (0.0, 0.0, 0.0)), ('MALT', 'B02', (0.3, 0.0, 0.0)),
            ('MALT', 'B03', (0.15, 0.2, 0.0)), ('MALT', 'B04', (0.6, 0.0, 0.0)),
            ('MALT', 'B05', (0.45, 0.2, 0.0))]
    lines = ['maltose fixture', f'{len(rows):5d}']
    for index, (residue, name, xyz) in enumerate(rows, 1):
        lines.append(f'{1:5d}{residue:<5}{name:>5}{index:5d}'
                     + ''.join(f'{value:8.3f}' for value in xyz))
    lines.append('   3.00000   3.00000   3.00000')
    return '\n'.join(lines) + '\n'


def imported(monkeypatch, *, molecule_id='Maltose', name='Imported Maltose', status='passed'):
    monkeypatch.setattr(cg_imports, 'preprocess_check',
                        lambda *arguments, **keywords: {'status': status, 'detail': f'stub {status}'})
    return cg_imports.create(
        molecule_id=molecule_id, name=name, source='osmotic API fixture',
        topology_name='model.itp', topology_text=TOPOLOGY,
        coordinates_name='model.gro', coordinates_text=_gro())


def _sugar(body, molecule_id):
    return next(item for item in body['sugars'] if item['molecule_id'] == molecule_id)


def _no_worker(monkeypatch):
    monkeypatch.setattr(Coordinator, 'run_job', lambda self, jid, worker=None: None)


def test_the_catalogue_offers_a_carbohydrates_imported_models_with_state(dashboard, monkeypatch):
    record = imported(monkeypatch)

    with dashboard.client as c:
        body = c.get(CATALOGUE).get_json()

    maltose = _sugar(body, 'Maltose')
    assert maltose['mapping_ready'] is False
    assert maltose['state'] == 'ready' and maltose['ready'] is True
    entry = next(item for item in maltose['imported_models'] if item['id'] == record['id'])
    assert entry['name'] == 'Imported Maltose'
    assert entry['state'] == 'ready' and entry['ready'] is True
    assert entry['solute_root'] == str(cg_imports.folder(record['id']))
    assert entry['beads'] == record['model']['beads']
    assert entry['solute_files_present'] == len(entry['solute_files'])
    # The mapping path still reports the same facts; the imported model sits beside it.
    assert 'mappings' in maltose and 'solute_root' in maltose


def test_an_imported_model_that_failed_preprocessing_is_refused_in_the_catalogue(dashboard, monkeypatch):
    record = imported(monkeypatch, status='failed')

    with dashboard.client as c:
        body = c.get(CATALOGUE).get_json()

    maltose = _sugar(body, 'Maltose')
    entry = next(item for item in maltose['imported_models'] if item['id'] == record['id'])
    assert entry['state'] == 'refused' and entry['ready'] is False
    assert any('preprocessing' in blocker for blocker in entry['blockers']), entry['blockers']
    assert maltose['ready'] is False
    assert any('preprocessing' in blocker for blocker in maltose['blockers']), maltose['blockers']


def test_the_series_route_refuses_an_imported_model_on_a_non_carbohydrate(dashboard, monkeypatch):
    record = imported(monkeypatch, molecule_id='DDM', name='Imported DDM')

    with dashboard.client as c:
        response = c.post(SERIES, json={
            'molecule_id': 'DDM', 'imported_id': record['id'],
            'solute_root': str(cg_imports.folder(record['id'])),
            'molalities': [1.0]})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert 'not a carbohydrate' in response.get_data(as_text=True)


def test_the_series_route_requires_the_imported_records_own_folder(dashboard, monkeypatch, tmp_path):
    record = imported(monkeypatch)

    with dashboard.client as c:
        response = c.post(SERIES, json={
            'molecule_id': 'Maltose', 'imported_id': record['id'],
            'solute_root': str(tmp_path), 'molalities': [1.0]})

    assert response.status_code == 400
    assert 'is not the imported CG model folder' in response.get_data(as_text=True)


def test_the_series_route_records_an_imported_model_in_the_job_settings(dashboard, monkeypatch):
    _no_worker(monkeypatch)
    record = imported(monkeypatch)
    folder = str(cg_imports.folder(record['id']))

    with dashboard.client as c:
        response = c.post(SERIES, json={
            'molecule_id': 'Maltose', 'imported_id': record['id'],
            'solute_root': folder, 'molalities': [1.0]})

    assert response.status_code == 201, response.get_data(as_text=True)
    body = response.json
    assert body['imported_id'] == record['id']
    assert body['solute_root'] == folder
    job = dashboard.coordinator.lookup(body['run_id'])
    assert job['settings']['imported_id'] == record['id']
    assert job['settings']['solute_root'] == folder
    assert job['molecule_id'] == 'Maltose'
    # The route did not resolve or pass a mapping: the imported model is the solute source.
    assert job.get('mapping_snapshot') is None
