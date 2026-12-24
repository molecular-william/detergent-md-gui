"""The additive Parameterization panel routes against the real stores in a fixture workspace.

Every saved mapping and revision is built through the routes the panels use (`/api/mappings/automatic/preview`,
`/api/mappings/drafts`, `/api/parameterization/initial`) and every read goes back through the routes; nothing
reads or writes the developer's workspace.
"""
from __future__ import annotations

from dashboard.models.bonded import parameterization
from dashboard.models.mappings import context as mapping_context
from detergent_validation.models import parameterization_builder as builder

from tests.harness.support import parameterization_revision


def save_mapping_through_route(dashboard, molecule_id='OM', *, name=None, mutate=None):
    """Save the mapping editor's own automatic candidate through the existing route."""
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


def test_the_models_route_joins_a_saved_mapping_with_its_record(dashboard):
    saved = save_mapping_through_route(dashboard, 'OM')

    response = dashboard.client.get('/api/parameterization/models?molecule_id=OM')

    assert response.status_code == 200
    models = response.json['models']
    assert len(models) == 1
    model = models[0]
    assert model['file'] == saved['file']
    assert model['molecule_id'] == 'OM'
    assert model['name'] == saved['name']
    assert model['parameterization_name'] == saved['parameterization_name']
    assert model['current'] is None
    assert model['revision_count'] == 0
    assert dashboard.client.get('/api/parameterization/models?molecule_id=FC12').json['models'] == []

    initial = dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    assert initial.status_code == 201, initial.get_data(as_text=True)
    joined = dashboard.client.get('/api/parameterization/models?molecule_id=OM').json['models'][0]
    assert joined['current'] == {
        'revision': 1, 'engine': 'initial',
        'engine_label': parameterization.ENGINE_LABELS[parameterization.INITIAL_SOURCE]}
    assert joined['revision_count'] == 1


def test_the_model_route_returns_mapping_record_terms_recipe_and_a_404(dashboard):
    assert dashboard.client.get('/api/parameterization/model/missing.json').status_code == 404
    saved = save_mapping_through_route(dashboard, 'OM')
    posted = dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    assert posted.status_code == 201, posted.get_data(as_text=True)
    file = posted.json['file']

    response = dashboard.client.get(f'/api/parameterization/model/{file}')

    assert response.status_code == 200
    model = response.json
    assert model == posted.json['model']
    assert set(model) == {'file', 'mapping', 'record', 'recipe', 'builder_version'}
    assert model['file'] == file
    assert model['builder_version'] == '0.1'
    assert model['mapping']['file'] == file and model['mapping']['molecule_id'] == 'OM'
    assert [bead['atoms'] for bead in model['mapping']['beads'] if bead['name'].startswith('TAIL')] == \
        [[1, 2, 3, 4], [5, 6, 7, 8]]
    assert model['recipe'] == {'family': 'Maltoside', 'rings': 2, 'tail_length': 8,
                               'tail_groups': [4, 4], 'tail_rule': '4n -> 4s', 'chains': 1}

    record = model['record']
    assert set(record) == {'name', 'current', 'revisions'}
    assert record['name'] == saved['parameterization_name']
    assert record['current'] == {
        'revision': 1, 'engine': 'initial',
        'engine_label': 'Automatic initial parameterization (builder v0.1)'}
    revision = record['revisions'][0]
    assert revision['revision'] == 1
    assert revision['engine'] == 'initial'
    assert revision['engine_label'] == 'Automatic initial parameterization (builder v0.1)'
    assert revision['created_at']
    assert revision['is_initial'] is True and revision['is_fit'] is False
    assert revision['aa_reference'] is None
    terms = revision['terms']
    assert terms and all(set(term) - {'references'} == {'id', 'kind', 'beads', 'function', 'parameters', 'source'}
                         for term in terms)
    rows = {(term['kind'], tuple(term['beads'])): term for term in terms}
    assert {'mapping', 'published', 'geometry'} <= {term['source'] for term in terms}
    assert rows[('bonds', ('B01', 'B10'))]['source'] == 'geometry'
    assert rows[('angles', ('B02', 'B01', 'B10'))]['source'] == 'geometry'
    assert rows[('angles', ('B03', 'B01', 'B10'))]['source'] == 'geometry'
    assert rows[('bonds', ('B09', 'B10'))]['source'] == 'published'
    assert rows[('constraints', ('B01', 'B02'))]['source'] == 'mapping'

    stored = parameterization.one(saved['parameterization_name'])['current']
    stored_terms = {(term['kind'], tuple(term['beads'])): term for term in stored['engine_terms']}
    joint_bond = stored_terms[('bonds', ('B01', 'B10'))]['provenance']
    joint_angle = stored_terms[('angles', ('B02', 'B01', 'B10'))]['provenance']
    assert joint_bond['fallback'] is True and joint_bond['references'] == []
    assert joint_angle['fallback'] is True and joint_angle['references'] == []
    for term in stored['engine_terms']:
        paths = [reference.get('path', '')
                 for reference in (term.get('provenance') or {}).get('references') or []]
        assert not any('references/bartender/' in path for path in paths)
        if paths:
            # A term may carry MAD beside the M3 sugars file; at least one reference must be published M3.
            assert any(path == 'references/martini_v3.0.0_sugars_v2.itp'
                       or path.startswith('references/M3-Lipid-Parameters/') for path in paths), paths


def test_the_initial_route_builds_then_reuses_the_v01_automatic_mapping(dashboard):
    first = dashboard.client.post('/api/parameterization/initial', json={'molecule_id': 'OM'})

    assert first.status_code == 201, first.get_data(as_text=True)
    body = first.json
    assert set(body) == {'file', 'model'}
    file = body['file']
    mapping = body['model']['mapping']
    tails = [bead for bead in mapping['beads'] if bead['name'].startswith('TAIL')]
    assert [tail['atoms'] for tail in tails] == [[1, 2, 3, 4], [5, 6, 7, 8]]
    assert all(tail['size'] == 'R' and tail['type'] == 'C1' for tail in tails)
    assert body['model']['recipe']['tail_groups'] == [4, 4]
    assert body['model']['record']['revisions'][0]['is_initial'] is True

    again = dashboard.client.post('/api/parameterization/initial', json={'molecule_id': 'OM'})

    assert again.status_code == 201, again.get_data(as_text=True)
    assert again.json['file'] == file, 'an identical automatic mapping is reused, not saved twice'
    assert [item['revision'] for item in again.json['model']['record']['revisions']] == [1, 2]
    models = dashboard.client.get('/api/parameterization/models?molecule_id=OM').json['models']
    assert len(models) == 1 and models[0]['revision_count'] == 2

    c10 = dashboard.client.post('/api/parameterization/initial', json={'molecule_id': 'DM'})
    assert c10.status_code == 201, c10.get_data(as_text=True)
    assert c10.json['model']['recipe'] == {
        'family': 'Maltoside', 'rings': 2, 'tail_length': 10, 'tail_groups': [5, 5],
        'tail_rule': '4n+2 -> 5+5', 'chains': 1}
    c10_tails = [bead for bead in c10.json['model']['mapping']['beads'] if bead['name'].startswith('TAIL')]
    assert [tail['atoms'] for tail in c10_tails] == [[1, 2, 3, 4, 5], [6, 7, 8, 9, 10]]


def test_the_initial_route_builds_fos_choline_models(dashboard):
    for molecule_id, tail_length, tail_groups in (
            ('FC12', 12, [4, 4, 4]), ('FC16', 16, [4, 4, 4, 4])):
        response = dashboard.client.post('/api/parameterization/initial',
                                          json={'molecule_id': molecule_id, 'molecule_family': 'CGenFF'})
        assert response.status_code == 201, response.get_data(as_text=True)
        model = response.json['model']
        assert model['recipe'] == {
            'family': 'Fos-choline', 'rings': 0, 'tail_length': tail_length,
            'tail_groups': tail_groups, 'tail_rule': '4n -> 4s', 'chains': 1}
        assert {'Q5', 'SP1', 'Q1'} <= {bead['type'] for bead in model['mapping']['beads']}
        assert model['record']['revisions'][0]['is_initial'] is True


def test_the_initial_route_refuses_unknown_molecules_and_mappings(dashboard):
    assert dashboard.client.post('/api/parameterization/initial',
                                 json={'molecule_id': 'NoSuchMolecule'}).status_code == 400
    missing = dashboard.client.post('/api/parameterization/initial', json={})
    assert missing.status_code == 400 and 'molecule_id' in missing.json['error']
    unknown = dashboard.client.post('/api/parameterization/initial', json={'mapping_file': 'missing.json'})
    assert unknown.status_code == 400 and 'missing.json' in unknown.json['error']


def test_the_initial_route_answers_409_for_a_name_another_model_holds(dashboard):
    first = save_mapping_through_route(dashboard, 'OM', name='Shared model')
    saved_first = dashboard.client.post('/api/parameterization/initial', json={'mapping_file': first['file']})
    assert saved_first.status_code == 201, saved_first.get_data(as_text=True)
    assert saved_first.json['model']['record']['name'] == 'Shared-model'

    def mutate(candidate):
        candidate['beads'][0]['label'] = 'v'

    second = save_mapping_through_route(dashboard, 'OM', name='Shared model', mutate=mutate)
    conflict = dashboard.client.post('/api/parameterization/initial', json={'mapping_file': second['file']})

    assert conflict.status_code == 409
    assert conflict.json['existing'] == 'Shared-model'
    assert 'Shared-model' in conflict.json['error']


def test_a_fit_revision_appears_beside_initial_and_make_current_still_switches(dashboard):
    posted = dashboard.client.post('/api/parameterization/initial', json={'molecule_id': 'DDM'})
    assert posted.status_code == 201, posted.get_data(as_text=True)
    file = posted.json['file']
    parameterization_name = posted.json['model']['record']['name']
    mapping, _context = builder.load_saved_mapping(dashboard.coordinator.ROOT, file)
    fit = parameterization.save(mapping, parameterization_revision())
    assert fit['revision'] == 2

    model = dashboard.client.get(f'/api/parameterization/model/{file}').json
    revisions = {item['revision']: item for item in model['record']['revisions']}
    assert set(revisions) == {1, 2}
    assert revisions[1]['is_initial'] is True and revisions[1]['is_fit'] is False
    assert revisions[2]['is_initial'] is False and revisions[2]['is_fit'] is True
    assert revisions[2]['engine'] == 'fast-forward'
    assert 'ff_inter' in {term['source'] for term in revisions[2]['terms']}
    assert model['record']['current']['revision'] == 2

    switched = dashboard.client.patch(f'/api/bonded-parameterizations/{parameterization_name}',
                                      json={'confirm': True, 'current': 1})

    assert switched.status_code == 200, switched.get_data(as_text=True)
    after = dashboard.client.get(f'/api/parameterization/model/{file}').json
    assert after['record']['current'] == {
        'revision': 1, 'engine': 'initial',
        'engine_label': 'Automatic initial parameterization (builder v0.1)'}


def test_the_old_panel_engine_picker_is_unchanged(dashboard):
    response = dashboard.client.get('/api/bonded-parameterizations/engines')

    assert response.status_code == 200
    assert [item['value'] for item in response.json['engines']] == ['fast-forward', 'bartender']
    assert all(item['needs_reference'] for item in response.json['engines'])


def test_the_initial_route_stores_the_starting_frame_it_read(dashboard):
    import hashlib
    from pathlib import Path

    posted = dashboard.client.post('/api/parameterization/initial', json={'molecule_id': 'OM'})
    assert posted.status_code == 201, posted.get_data(as_text=True)
    name = posted.json['model']['record']['name']
    revision = parameterization.one(name)['current']

    assert [item['name'] for item in revision['coordinates']['files']] == ['mapped.gro']
    path = (Path(parameterization.storage_root()) / revision['coordinates']['directory'] / 'mapped.gro')
    assert path.is_file()
    assert revision['coordinates']['files'][0]['sha256'] == hashlib.sha256(path.read_bytes()).hexdigest()
