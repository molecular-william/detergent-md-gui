"""The Database panel's listing route and the single-revision DELETE, against the real stores.

Every mapping and revision here is built through the same routes the panels use; nothing reads or writes the
developer's workspace. The listing is checked for the four things the panel must not hide: molecules with no
mappings, mappings with no parameterization, parameterizations with revisions, and records no mapping addresses.
"""
from __future__ import annotations

import hashlib
import json

from dashboard.models import cg_imports
from dashboard.models.bonded import parameterization
from dashboard.models.mappings import context as mapping_context
from detergent_pdc import conformations

from tests.harness import conformation_fixtures
from tests.harness.support import PROJECT_ROOT, gro_atom_line, parameterization_mapping, parameterization_revision

CG_TOPOLOGY = (
    '[ moleculetype ]\n'
    'TEST 1\n\n'
    '[ atoms ]\n'
    '1 C1 1 TEST B01 1 0 72\n'
    '2 C1 1 TEST B02 2 0 72\n'
)


def cg_coordinates():
    return '\n'.join([
        'Imported test CG model',
        '2',
        gro_atom_line(1, 'TEST', 'B01', 1, (0.0, 0.0, 0.0)),
        gro_atom_line(1, 'TEST', 'B02', 2, (0.3, 0.0, 0.0)),
        '   1.00000   1.00000   1.00000',
        '',
    ])


def stub_preprocess(monkeypatch):
    """Answer the GROMACS preprocessing check, so the listing test does not depend on a host gmx."""
    state = {'status': 'passed', 'detail': 'grompp completed'}

    def check(topology_text, coordinates_text, molecule_type, *, project_root=None):
        return {'status': state['status'], 'detail': state['detail'],
                'checked_at': '2026-12-17T10:00:00+00:00',
                'force_field': {'name': 'martini_v3.0.0.itp', 'version': '3.0.0'},
                'gromacs': {'path': '/usr/local/gromacs/bin/gmx', 'version': '2026.3'}}

    monkeypatch.setattr(cg_imports, 'preprocess_check', check)
    return state


def import_cg_model(dashboard, *, molecule_id='DDM', name, source='', family='Swiss-Param'):
    response = dashboard.client.post('/api/cg-imports', json={
        'molecule_id': molecule_id, 'molecule_family': family, 'name': name, 'source': source,
        'topology': {'name': 'model.itp', 'text': CG_TOPOLOGY},
        'coordinates': {'name': 'model.gro', 'text': cg_coordinates()},
    })
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.get_json()['record']


def save_mapping(dashboard, molecule_id='OM', *, name=None, mutate=None):
    """Save the mapping editor's own automatic candidate through its route."""
    context = mapping_context.build_context(dashboard.coordinator.ROOT / 'molecules', molecule_id)
    with dashboard.client as client:
        preview = client.post('/api/mappings/automatic/preview',
                              json={'molecule_id': molecule_id,
                                    'molecule_snapshot': context['snapshot']}).get_json()
        assert preview['available'] is True, preview.get('reasons')
        candidate = dict(preview['candidate'], molecule_id=molecule_id,
                         molecule_snapshot=context['snapshot'])
        if name is not None:
            candidate['name'] = name
        if mutate is not None:
            mutate(candidate)
        response = client.post('/api/mappings/drafts', json=candidate)
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.get_json()


def test_the_database_lists_every_molecule_mapping_parameterization_and_revision(dashboard):
    empty = dashboard.client.get('/api/parameterization/database')
    assert empty.status_code == 200
    assert any(group['molecule_id'] == 'OM' for group in empty.json['molecules'])
    assert any(group['molecule_id'] == 'DDM' for group in empty.json['molecules'])
    assert empty.json['unattached'] == []
    assert empty.json['totals']['mappings'] == 0
    assert empty.json['totals']['parameterizations'] == 0
    assert empty.json['totals']['imported'] == 0
    assert all(group['cg_models'] == [] for group in empty.json['molecules'])

    with_parameterization = save_mapping(dashboard, 'OM', name='OM database model')
    with_parameterization = dashboard.client.post(
        '/api/parameterization/initial', json={'mapping_file': with_parameterization['file']}).json['model']
    name = with_parameterization['record']['name']
    assert dashboard.client.post('/api/parameterization/initial',
                                 json={'mapping_file': with_parameterization['mapping']['file']}).status_code == 201
    save_mapping(dashboard, 'OM', name='OM mapping with no parameterization',
                 mutate=lambda candidate: candidate['beads'][0].update(label='v'))
    save_mapping(dashboard, 'DDM', name='DDM database model')

    orphan = parameterization_mapping(name='Orphan database record')
    parameterization.save(orphan, parameterization_revision())

    response = dashboard.client.get('/api/parameterization/database')

    assert response.status_code == 200
    data = response.json
    om = next(group for group in data['molecules'] if group['molecule_id'] == 'OM')
    assert {row['name'] for row in om['mappings']} == {'OM database model', 'OM mapping with no parameterization'}
    assert all(row['saved'] is True for row in om['mappings'])
    no_parameterization = next(row for row in om['mappings'] if row['name'] == 'OM mapping with no parameterization')
    assert no_parameterization['parameterization_name']
    held = next(item for item in om['parameterizations'] if item['name'] == name)
    assert held['current'] == 2
    assert [item['revision'] for item in held['revisions']] == [1, 2]
    assert [item['current'] for item in held['revisions']] == [False, True]
    assert held['revisions'][0]['engine'] == 'initial'
    assert held['mapping_files'] == [with_parameterization['mapping']['file']]
    assert held['busy'] is False
    ddm = next(group for group in data['molecules'] if group['molecule_id'] == 'DDM')
    assert [row['name'] for row in ddm['mappings']] == ['DDM database model']
    assert ddm['parameterizations'] == []
    fc12 = next(group for group in data['molecules'] if group['molecule_id'] == 'FC12')
    assert fc12['mappings'] == [] and fc12['parameterizations'] == []
    assert [item['name'] for item in data['unattached']] == [parameterization.address(orphan)]
    assert data['unattached'][0]['revisions'][0]['revision'] == 1
    assert data['unattached'][0]['mapping_files'] == []
    assert data['totals']['mappings'] == 3
    assert data['totals']['parameterizations'] == 2
    assert data['totals']['revisions'] == 3


def test_the_database_lists_imported_cg_models_with_checks_and_counts_them(dashboard, tmp_path, monkeypatch):
    state = stub_preprocess(monkeypatch)
    passed = import_cg_model(dashboard, name='DDM Martini 3 (paper A)',
                             source='Supporting information of paper A, 2025')
    state.update(status='failed', detail='grompp: No default bond types for atom types ...')
    failed = import_cg_model(dashboard, name='DDM test from email')
    (tmp_path / 'molecules' / 'Swiss-Param' / 'GONE').mkdir(parents=True)
    orphan = cg_imports.create(
        molecule_id='GONE', name='Model of a removed molecule',
        topology_name='gone.itp', topology_text=CG_TOPOLOGY,
        coordinates_name='gone.gro', coordinates_text=cg_coordinates(),
        molecule_root=tmp_path / 'molecules', project_root=PROJECT_ROOT)

    response = dashboard.client.get('/api/parameterization/database')

    assert response.status_code == 200
    data = response.json
    ddm = next(group for group in data['molecules'] if group['molecule_id'] == 'DDM')
    assert [row['name'] for row in ddm['cg_models']] == [
        'DDM Martini 3 (paper A)', 'DDM test from email']
    first, second = ddm['cg_models']
    assert first['id'] == passed['id']
    assert first['source'] == 'Supporting information of paper A, 2025'
    assert first['imported_at'] == passed['imported_at']
    assert first['model'] == passed['model']
    assert first['checks']['preprocess']['status'] == 'passed'
    assert first['checks']['preprocess']['detail'] == 'grompp completed'
    assert second['id'] == failed['id']
    assert second['model'] == {'molecule_type': 'TEST', 'residue': 'TEST', 'beads': 2, 'net_charge': 0}
    assert second['checks']['preprocess']['status'] == 'failed'
    assert 'No default bond types' in second['checks']['preprocess']['detail']
    fc12 = next(group for group in data['molecules'] if group['molecule_id'] == 'FC12')
    assert fc12['cg_models'] == []
    gone = next(group for group in data['molecules'] if group['molecule_id'] == 'GONE')
    assert gone['missing'] is True
    assert [row['id'] for row in gone['cg_models']] == [orphan['id']]
    assert data['totals']['imported'] == 3


def test_the_database_marks_a_record_busy_while_a_fit_is_queued(dashboard):
    saved = save_mapping(dashboard, 'OM', name='Busy database model')
    dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    name = saved['parameterization_name']
    jobs = parameterization.storage_root() / 'jobs'
    jobs.mkdir(parents=True, exist_ok=True)
    (jobs / '0123456789abcdef.json').write_text(json.dumps(
        {'id': '0123456789abcdef', 'status': 'running', 'parameterization_name': name}))

    group = next(item for item in dashboard.client.get('/api/parameterization/database').json['molecules']
                 if item['molecule_id'] == 'OM')

    assert group['parameterizations'][0]['busy'] is True


def test_deleting_one_revision_removes_only_that_revision(dashboard):
    saved = save_mapping(dashboard, 'OM', name='Revision delete model')
    dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    name = saved['parameterization_name']
    directory = parameterization.revisions_root(name) / '1'
    directory.mkdir(parents=True, exist_ok=True)
    (directory / 'recorded.dat').write_text('x')

    response = dashboard.client.delete(
        f'/api/bonded-parameterizations/{name}/revisions/1',
        json={'confirm': True, 'expected_current': 2})

    assert response.status_code == 200, response.get_data(as_text=True)
    report = response.json
    assert report['deleted'] is True and report['parameterization_removed'] is False
    assert report['revision'] == 1 and report['current'] == 2
    assert report['revisions'] == [1] and report['conformations'] == {}
    assert not directory.exists()
    record = parameterization.one(name)
    assert [item['revision'] for item in record['revisions']] == [2]
    assert record['current']['revision'] == 2


def test_deleting_the_last_revision_removes_the_parameterization_and_keeps_the_mapping(dashboard):
    saved = save_mapping(dashboard, 'OM', name='Last revision model')
    dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    name = saved['parameterization_name']

    response = dashboard.client.delete(
        f'/api/bonded-parameterizations/{name}/revisions/1',
        json={'confirm': True, 'expected_current': 1})

    assert response.status_code == 200, response.get_data(as_text=True)
    report = response.json
    assert report['parameterization_removed'] is True
    assert report['current'] is None and report['revisions'] == [1]
    assert not parameterization.exists(name)
    still_there = dashboard.client.get(f'/api/parameterization/model/{saved["file"]}')
    assert still_there.status_code == 200
    assert still_there.json['record']['revisions'] == []
    assert parameterization.one(name)['revisions'] == []
    assert dashboard.client.get('/api/parameterization/database').json['unattached'] == []


def test_deleting_the_last_revision_purges_the_library_built_from_its_mapping(dashboard):
    saved = save_mapping(dashboard, 'OM', name='Last revision purges model')
    dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    name = saved['parameterization_name']
    path = dashboard.paths.mapping_drafts / saved['file']
    run_id = 'c0f0e1234568'
    conformation_fixtures.run_tree(dashboard.paths.workspace, run_id=run_id,
                                   mapping_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
    library = conformations.resolve(dashboard.paths.workspace, {'runs': [run_id], 'size': 2, 'seed': 0})

    response = dashboard.client.delete(
        f'/api/bonded-parameterizations/{name}/revisions/1',
        json={'confirm': True, 'expected_current': 1})

    assert response.status_code == 200, response.get_data(as_text=True)
    assert response.json['conformations'] == {'pdc': [library.key]}
    assert not library.path.parent.exists()
    assert path.is_file(), 'the saved mapping stays when its last revision is deleted'


def test_deleting_a_revision_requires_confirmation_a_matching_current_and_an_existing_target(dashboard):
    saved = save_mapping(dashboard, 'OM', name='Revision refusals model')
    dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    name = saved['parameterization_name']

    without = dashboard.client.delete(
        f'/api/bonded-parameterizations/{name}/revisions/1', json={'expected_current': 2})
    assert without.status_code == 400 and 'requires confirmation' in without.json['error']

    stale = dashboard.client.delete(
        f'/api/bonded-parameterizations/{name}/revisions/1',
        json={'confirm': True, 'expected_current': 1})
    assert stale.status_code == 409 and 'reload it before deleting the revision' in stale.json['error']

    missing = dashboard.client.delete(
        f'/api/bonded-parameterizations/{name}/revisions/7',
        json={'confirm': True, 'expected_current': 2})
    assert missing.status_code == 404

    unknown = dashboard.client.delete(
        '/api/bonded-parameterizations/no-such-model/revisions/1',
        json={'confirm': True, 'expected_current': 1})
    assert unknown.status_code == 404

    assert [item['revision'] for item in parameterization.one(name)['revisions']] == [1, 2]
    assert dashboard.client.delete(
        f'/api/bonded-parameterizations/{name}/revisions/1',
        json={'confirm': True, 'expected_current': 2}).status_code == 200


def test_both_parameterization_deletes_refuse_while_a_fit_is_running(dashboard):
    saved = save_mapping(dashboard, 'OM', name='Busy delete model')
    dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    name = saved['parameterization_name']
    jobs = parameterization.storage_root() / 'jobs'
    jobs.mkdir(parents=True, exist_ok=True)
    (jobs / '0123456789abcdef.json').write_text(json.dumps(
        {'id': '0123456789abcdef', 'status': 'running', 'parameterization_name': name}))

    whole = dashboard.client.delete(
        f'/api/bonded-parameterizations/{name}', json={'confirm': True, 'revision': 1})
    revision = dashboard.client.delete(
        f'/api/bonded-parameterizations/{name}/revisions/1',
        json={'confirm': True, 'expected_current': 1})

    assert whole.status_code == 409 and 'fit of this parameterization is running' in whole.json['error']
    assert revision.status_code == 409 and 'fit of this parameterization is running' in revision.json['error']
    assert parameterization.exists(name)
