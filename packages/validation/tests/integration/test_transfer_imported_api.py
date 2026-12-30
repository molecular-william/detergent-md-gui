"""The transfer catalogue and launch route for an imported CG model.

The model is a real core-store record in the fixture workspace, so the route reads its own folder and coordinates.
Launching records a parameterization block with `kind: "imported"` and the imported id, resolves the attached
molecule for the label, and the protocol's neutral-solute rule refuses a charged import before a job exists.
"""
from dashboard.models import cg_imports

TOPOLOGY = """[ moleculetype ]
MALT 1

[ atoms ]
 1 SP1r 1 MALT B01 1 0.0 54.0
 2 SP1r 1 MALT B02 2 0.0 54.0
 3 TC4 1 MALT B03 3 0.0 0.0
 4 C1 1 MALT B04 4 0.0 72.0
 5 TC4 1 MALT B05 5 0.0 0.0
"""

CHARGED = TOPOLOGY.replace('1 SP1r 1 MALT B01 1 0.0 54.0', '1 SP1r 1 MALT B01 1 0.2 54.0')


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


def imported(monkeypatch, *, name='Imported Maltose', topology=TOPOLOGY):
    monkeypatch.setattr(cg_imports, 'preprocess_check',
                        lambda *arguments, **keywords: {'status': 'passed', 'detail': 'stub'})
    # Pin the tracked `Swiss-Param` family: the developer workspace may hold the same molecule in another family
    # as untracked scratch data, and resolving by id alone is then ambiguous. The test is about the transfer route,
    # not about family discovery.
    return cg_imports.create(
        molecule_id='Maltose', family='Swiss-Param', name=name, source='transfer API fixture',
        topology_name='model.itp', topology_text=topology,
        coordinates_name='model.gro', coordinates_text=_gro())


def test_the_catalogue_lists_an_imported_model_in_its_own_class(dashboard, monkeypatch):
    record = imported(monkeypatch)

    with dashboard.client as c:
        body = c.get('/api/transfer/catalogue').get_json()

    imported_class = next(item for item in body['classes'] if item['id'] == 'imported')
    assert imported_class['label'] == 'Imported CG models'
    assert imported_class['available'] is True
    entry = next(item for item in imported_class['entries'] if item['id'] == record['id'])
    assert entry['name'] == 'Imported Maltose'
    assert entry['molecule'] == 'Maltose' and entry['residue'] == 'MALT'
    assert entry['beads'] == 5 and entry['charge'] == 0.0
    assert entry['eligible'] is True


def test_launching_an_imported_model_records_the_imported_parameterization(dashboard, monkeypatch):
    record = imported(monkeypatch)

    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={
            'molecule_class': 'imported', 'parameterization': record['id'],
            'transfer_box_nm': 6.0, 'transfer_production_ps': 10.0, 'transfer_equilibration_ps': 10.0,
            'profile': 'standard'})

    assert response.status_code == 201, response.get_data(as_text=True)
    body = response.json
    assert body['molecule'] == 'Maltose'
    assert body['revision'] is None
    assert body['molecule_class'] == 'imported'
    assert body['imported_id'] == record['id']
    assert body['windows'] == 19
    assert body['label'] == 'Maltose thermodynamic integration in water'
    job = dashboard.coordinator.lookup(body['run_id'])
    block = job['parameterization']
    assert block['kind'] == 'imported' and block['imported_id'] == record['id']
    assert block['name'] == 'Imported Maltose' and block['molecule_id'] == 'Maltose'
    assert block['moleculetype'] == 'MALT'
    assert block['files'] == record['files']


def test_a_charged_imported_model_is_refused_by_the_neutral_solute_rule(dashboard, monkeypatch):
    record = imported(monkeypatch, name='Charged Maltose', topology=CHARGED)

    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={
            'molecule_class': 'imported', 'parameterization': record['id']})

    assert response.status_code == 400, response.get_data(as_text=True)
    assert 'nonzero bead charge' in response.get_data(as_text=True)


def test_an_imported_model_does_not_take_a_revision(dashboard, monkeypatch):
    record = imported(monkeypatch)

    with dashboard.client as c:
        response = c.post('/api/transfer/runs', json={
            'molecule_class': 'imported', 'parameterization': record['id'], 'revision': 1})

    assert response.status_code == 400
    assert 'read-only form' in response.get_data(as_text=True)
