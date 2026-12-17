"""Manual Param. seed/save routes: rounding, provenance, append-only saves and refusals."""
from __future__ import annotations

from dashboard.models.bonded import parameterization
from dashboard.models.mappings import context as mapping_context


def save_mapping(dashboard, molecule_id='OM', *, name=None, mutate=None):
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


def decimals(text):
    return len(str(text).split('.')[1]) if '.' in str(text) else 0


def test_seed_returns_rounded_mapping_and_initial_terms_with_refusals(dashboard):
    saved = save_mapping(dashboard, 'OM')
    file = saved['file']

    mapping_seed = dashboard.client.get(f'/api/parameterization/seed/{file}?source=mapping')

    assert mapping_seed.status_code == 200, mapping_seed.get_data(as_text=True)
    body = mapping_seed.json
    assert set(body) == {'file', 'source', 'revision', 'terms'}
    assert body['file'] == file and body['source'] == 'mapping' and body['revision'] is None
    assert body['terms']
    for term in body['terms']:
        assert set(term) - {'references'} == {'id', 'kind', 'beads', 'function', 'parameters', 'source'}
        if term['kind'] in ('constraints', 'bonds'):
            assert decimals(term['parameters'][0]) <= 3, term
        if term['kind'] in ('angles', 'dihedrals'):
            assert decimals(term['parameters'][0]) <= 1, term

    missing_initial = dashboard.client.get(f'/api/parameterization/seed/{file}?source=initial')
    assert missing_initial.status_code == 400
    assert 'no automatic initial revision' in missing_initial.json['error']

    assert dashboard.client.post('/api/parameterization/initial', json={'mapping_file': file}).status_code == 201
    initial = dashboard.client.get(f'/api/parameterization/seed/{file}?source=initial')
    assert initial.status_code == 200
    assert initial.json['source'] == 'initial' and initial.json['revision'] == 1
    assert initial.json['terms']
    for term in initial.json['terms']:
        if term['kind'] in ('constraints', 'bonds'):
            assert decimals(term['parameters'][0]) <= 3, term
        if term['kind'] in ('angles', 'dihedrals'):
            assert decimals(term['parameters'][0]) <= 1, term

    assert dashboard.client.post('/api/parameterization/initial', json={'mapping_file': file}).status_code == 201
    assert dashboard.client.get(f'/api/parameterization/seed/{file}?source=initial').json['revision'] == 2
    older = dashboard.client.get(f'/api/parameterization/seed/{file}?source=initial&revision=1')
    assert older.status_code == 200 and older.json['revision'] == 1
    assert dashboard.client.get(f'/api/parameterization/seed/{file}?source=initial&revision=9').status_code == 400
    assert dashboard.client.get('/api/parameterization/seed/missing.json?source=mapping').status_code == 404
    assert dashboard.client.get(f'/api/parameterization/seed/{file}?source=other').status_code == 400


def test_manual_save_from_the_mapping_seed_rounds_edits_and_preserves_provenance(dashboard):
    saved = save_mapping(dashboard, 'OM')
    file = saved['file']
    terms = dashboard.client.get(f'/api/parameterization/seed/{file}?source=mapping').json['terms']
    rows = {term['id']: term for term in terms}
    assert {'constraints:1', 'bonds:1', 'angles:1'} <= set(rows)
    # OM's mapping seed has no dihedral: its inter-ring linkage has no published torsion matching its bead
    # types, and torsions inside a constrained ring are not emitted (pinned by test_parameterization_builder).
    assert 'dihedrals:1' not in rows
    edits = [
        {'id': 'constraints:1', 'parameters': [0.123456]},
        {'id': 'bonds:1', 'parameters': [0.512345, 1234.5678]},
        {'id': 'angles:1', 'parameters': [147.234, 25.555]},
    ]

    response = dashboard.client.post('/api/parameterization/manual',
                                     json={'mapping_file': file, 'source': 'mapping', 'edits': edits})

    assert response.status_code == 201, response.get_data(as_text=True)
    body = response.json
    assert set(body) == {'file', 'revision', 'model'}
    assert body['file'] == file and body['revision'] == 1
    model = body['model']
    assert model['record']['current'] == {
        'revision': 1, 'engine': 'manual', 'engine_label': 'Manual parameterization'}
    revision = model['record']['revisions'][0]
    assert revision['is_manual'] is True and revision['is_initial'] is False and revision['is_fit'] is False
    assert 'base_revision' not in revision
    edited = {term['id']: term for term in revision['terms']}
    assert edited['constraints:1']['parameters'] == ['0.123'] and edited['constraints:1']['source'] == 'manual'
    assert edited['bonds:1']['parameters'] == ['0.512', '1234.5678'] and edited['bonds:1']['source'] == 'manual'
    assert edited['angles:1']['parameters'] == ['147.2', '25.555'] and edited['angles:1']['source'] == 'manual'
    sources = {term['source'] for term in revision['terms']}
    assert {'mapping', 'published', 'geometry', 'manual'} <= sources
    assert edited['constraints:2']['source'] == 'mapping'
    assert edited['bonds:2']['source'] == 'published', 'the unedited linkage bond keeps its published source'
    assert edited['bonds:3']['source'] == 'published', 'the unedited tail bond keeps its published source'
    assert any(term['source'] == 'geometry' and term['id'] not in
               {'constraints:1', 'bonds:1', 'angles:1'}
               for term in revision['terms']), 'unedited geometry-start rows keep their geometry source'

    name = saved['parameterization_name']
    stored = parameterization.one(name)['current']
    assert stored['engine'] == 'manual'
    assert stored['engine_default_source'] == 'published'
    assert stored['engine_terms'], 'the base engine_terms provenance is kept'
    assert {row['id']: row['after'] for row in stored['edited_terms']}['constraints:1'] == [0.123]
    assert {row['id']: row['before'] for row in stored['edited_terms']}['constraints:1'] == [0.361]
    assert '1 2 1 0.123' in stored['topology']
    assert '2 1 10 1 147.2 25.555' in stored['topology']

    second = dashboard.client.post('/api/parameterization/manual', json={
        'mapping_file': file, 'source': 'mapping',
        'edits': [{'id': 'bonds:1', 'parameters': [0.6, 2000]}]})
    assert second.status_code == 201, second.get_data(as_text=True)
    assert second.json['revision'] == 2
    revisions = second.json['model']['record']['revisions']
    assert [item['revision'] for item in revisions] == [1, 2]
    assert all(item['is_manual'] for item in revisions)


def test_manual_save_from_an_initial_revision_keeps_base_revision_and_durable_provenance(dashboard):
    saved = save_mapping(dashboard, 'OM')
    file = saved['file']
    initial = dashboard.client.post('/api/parameterization/initial', json={'mapping_file': file})
    assert initial.status_code == 201, initial.get_data(as_text=True)
    initial_terms = {term['id']: term for term in initial.json['model']['record']['revisions'][0]['terms']}
    edit = {'id': 'constraints:1', 'parameters': [0.45]}
    _ = initial_terms

    response = dashboard.client.post('/api/parameterization/manual', json={
        'mapping_file': file, 'source': 'initial', 'revision': 1, 'edits': [edit]})

    assert response.status_code == 201, response.get_data(as_text=True)
    body = response.json
    assert body['revision'] == 2
    revision = body['model']['record']['revisions'][-1]
    assert revision['engine'] == 'manual' and revision['is_manual'] is True
    assert revision['base_revision'] == 1
    assert revision['has_coordinates'] is True, 'the clone still has the stored starting frame'
    stored_initial, stored_manual = parameterization.one(saved['parameterization_name'])['revisions']
    assert stored_initial['coordinates']
    assert stored_manual['coordinates'] == stored_initial['coordinates']
    assert revision['terms'][0]['source'] == 'manual'
    assert {term['source'] for term in revision['terms']} >= {'mapping', 'published', 'geometry', 'manual'}
    later = dashboard.client.get(f'/api/parameterization/model/{file}').json['record']['revisions']
    assert [item['revision'] for item in later] == [1, 2]
    assert [item['is_initial'] for item in later] == [True, False]


def test_manual_save_refuses_unknown_rows_bad_ranges_and_other_models_names(dashboard):
    saved = save_mapping(dashboard, 'OM')
    file = saved['file']

    def post(body):
        return dashboard.client.post('/api/parameterization/manual', json=body)

    assert post({}).status_code == 400
    assert post({'mapping_file': 'missing.json', 'source': 'mapping', 'edits': []}).status_code == 400
    assert post({'mapping_file': file, 'source': 'other', 'edits': []}).status_code == 400
    assert post({'mapping_file': file, 'source': 'mapping', 'edits': {}}).status_code == 400
    unknown = post({'mapping_file': file, 'source': 'mapping',
                    'edits': [{'id': 'bonds:99', 'parameters': [0.3, 5000]}]})
    assert unknown.status_code == 400 and 'No editable term' in unknown.json['error']
    virtual = post({'mapping_file': file, 'source': 'mapping',
                    'edits': [{'id': 'virtual_sitesn:1', 'parameters': []}]})
    assert virtual.status_code == 400 and "virtual site" in virtual.json['error']
    out_of_range = post({'mapping_file': file, 'source': 'mapping',
                         'edits': [{'id': 'constraints:1', 'parameters': [9.0]}]})
    assert out_of_range.status_code == 400 and 'length' in out_of_range.json['error']
    duplicate = post({'mapping_file': file, 'source': 'mapping',
                      'edits': [{'id': 'bonds:1', 'parameters': [0.3, 5000]},
                                {'id': 'bonds:1', 'parameters': [0.31, 5000]}]})
    assert duplicate.status_code == 400 and 'Duplicate' in duplicate.json['error']
    assert post({'mapping_file': file, 'source': 'initial', 'edits': []}).status_code == 400
    assert parameterization.one(saved['parameterization_name'])['revisions'] == []

    ddm = save_mapping(dashboard, 'DDM')
    initial = dashboard.client.post('/api/parameterization/initial', json={'mapping_file': ddm['file']})
    assert initial.status_code == 201
    manual = dashboard.client.post('/api/parameterization/manual', json={
        'mapping_file': ddm['file'], 'source': 'initial',
        'edits': [{'id': 'bonds:1', 'parameters': [0.5, 2000]}]})
    assert manual.status_code == 201
    not_initial = post({'mapping_file': ddm['file'], 'source': 'initial', 'revision': 2, 'edits': []})
    assert not_initial.status_code == 400 and 'not an automatic initial revision' in not_initial.json['error']


def test_manual_save_answers_409_for_a_name_another_model_holds(dashboard):
    first = save_mapping(dashboard, 'OM', name='Shared manual model')
    saved_first = dashboard.client.post('/api/parameterization/manual', json={
        'mapping_file': first['file'], 'source': 'mapping', 'edits': []})
    assert saved_first.status_code == 201, saved_first.get_data(as_text=True)
    assert saved_first.json['model']['record']['name'] == 'Shared-manual-model'

    def mutate(candidate):
        candidate['beads'][0]['label'] = 'v'

    second = save_mapping(dashboard, 'OM', name='Shared manual model', mutate=mutate)
    conflict = dashboard.client.post('/api/parameterization/manual', json={
        'mapping_file': second['file'], 'source': 'mapping', 'edits': []})

    assert conflict.status_code == 409
    assert conflict.json['existing'] == 'Shared-manual-model'


def test_manual_save_with_only_unchanged_rows_marks_nothing_manual(dashboard):
    saved = save_mapping(dashboard, 'OM')
    file = saved['file']
    seed = dashboard.client.get(f'/api/parameterization/seed/{file}?source=mapping').json['terms']
    edits = [{'id': term['id'],
              'parameters': [float(value) if '.' in str(value) else int(value)
                             for value in term['parameters']]}
             for term in seed if term['kind'] in ('constraints', 'bonds', 'angles', 'dihedrals')]

    response = dashboard.client.post('/api/parameterization/manual', json={
        'mapping_file': file, 'source': 'mapping', 'edits': edits})

    assert response.status_code == 201, response.get_data(as_text=True)
    revision = response.json['model']['record']['revisions'][0]
    assert revision['is_manual'] is True
    assert {term['source'] for term in revision['terms']} <= {'mapping', 'published', 'geometry'}
    stored = parameterization.one(saved['parameterization_name'])['current']
    assert stored.get('edited_terms') == []
    assert '1 2 1 0.361' in stored['topology']
