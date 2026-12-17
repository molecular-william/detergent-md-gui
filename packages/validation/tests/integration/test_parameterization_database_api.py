"""The Database panel's listing route and the single-revision DELETE, against the real stores.

Every mapping and revision here is built through the same routes the panels use; nothing reads or writes the
developer's workspace. The listing is checked for the four things the panel must not hide: molecules with no
mappings, mappings with no parameterization, parameterizations with revisions, and records no mapping addresses.
"""
from __future__ import annotations

import hashlib
import json

from dashboard.models.bonded import parameterization
from dashboard.models.mappings import context as mapping_context
from detergent_pdc import conformations

from tests.harness import conformation_fixtures
from tests.harness.support import parameterization_mapping, parameterization_revision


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
