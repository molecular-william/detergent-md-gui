"""The fit route's base_revision + selection contract: pass-through, validation and stored provenance."""
from __future__ import annotations

from dashboard.models.bonded import fitting, parameterization
from dashboard.models.mappings import context as mapping_context
from detergent_validation.models import parameterization_builder as builder

REFERENCE = {'run_id': 'a' * 12, 'directory': '/nonexistent/reference', 'reference_sha256': 'ab' * 32,
             'record': {'reference_sha256': 'ab' * 32, 'frames': 5,
                        'aa_reference': {'run_id': 'a' * 12, 'reference_sha256': 'ab' * 32}}}


def save_mapping(dashboard, molecule_id='OM'):
    context = mapping_context.build_context(dashboard.coordinator.ROOT / 'molecules', molecule_id)
    with dashboard.client as client:
        preview = client.post('/api/mappings/automatic/preview',
                              json={'molecule_id': molecule_id,
                                    'molecule_snapshot': context['snapshot']}).get_json()
        assert preview['available'] is True, preview.get('reasons')
        candidate = dict(preview['candidate'], molecule_id=molecule_id,
                         molecule_snapshot=context['snapshot'])
        response = client.post('/api/mappings/drafts', json=candidate)
    assert response.status_code == 201, response.get_data(as_text=True)
    return response.get_json()


def initial_model(dashboard, molecule_id='OM'):
    saved = save_mapping(dashboard, molecule_id)
    assert dashboard.client.post('/api/parameterization/initial',
                                 json={'mapping_file': saved['file']}).status_code == 201
    model = dashboard.client.get(f"/api/parameterization/model/{saved['file']}").json
    return saved, model


def start_stub(monkeypatch):
    calls = []

    def start(mapping, **kwargs):
        calls.append({'mapping': mapping, **kwargs})
        return {'id': '0123456789abcdef', 'status': 'queued', 'engine': kwargs.get('engine')}

    monkeypatch.setattr(fitting, 'start', start)
    monkeypatch.setattr(fitting, 'resolve_reference', lambda aa_reference=None, **kwargs: REFERENCE)
    return calls


def test_a_fit_with_base_revision_and_selection_passes_the_canonical_selection(dashboard, monkeypatch):
    calls = start_stub(monkeypatch)
    _saved, model = initial_model(dashboard)
    mapping = model['mapping']
    terms = model['record']['revisions'][0]['terms']
    bond = next(term for term in terms if term['kind'] == 'bonds')
    angle = next(term for term in terms if term['kind'] == 'angles')
    constraint = next(term for term in terms if term['kind'] == 'constraints')
    selection = [{'kind': 'bonds', 'beads': list(reversed(bond['beads']))},
                 {'kind': 'angles', 'beads': angle['beads']},
                 {'kind': 'constraints', 'beads': constraint['beads']}]

    response = dashboard.client.post('/api/bonded-parameterizations', json={
        'mapping': mapping, 'engine': 'fast-forward', 'aa_reference': 'a' * 12,
        'base_revision': 1, 'selection': selection})

    assert response.status_code == 201, response.get_data(as_text=True)
    assert len(calls) == 1
    call = calls[0]
    assert call['base_revision'] == 1
    assert call['selection'] == [
        {'kind': 'constraints', 'beads': constraint['beads']},
        {'kind': 'bonds', 'beads': bond['beads']},
        {'kind': 'angles', 'beads': angle['beads']},
    ]
    assert call['reference']['run_id'] == 'a' * 12

    # The old callers send neither field: the start handoff stays exactly as it was.
    old = dashboard.client.post('/api/bonded-parameterizations', json={
        'mapping': mapping, 'engine': 'fast-forward', 'aa_reference': 'a' * 12})
    assert old.status_code == 201, old.get_data(as_text=True)
    assert 'base_revision' not in calls[-1] and 'selection' not in calls[-1]


def test_fit_selection_refusals_are_400_and_queue_nothing(dashboard, monkeypatch):
    calls = start_stub(monkeypatch)
    _saved, model = initial_model(dashboard)
    mapping = model['mapping']
    terms = model['record']['revisions'][0]['terms']
    bond = next(term for term in terms if term['kind'] == 'bonds')
    constraint = next(term for term in terms if term['kind'] == 'constraints')
    valid = [{'kind': 'bonds', 'beads': bond['beads']}]
    base = {'mapping': mapping, 'engine': 'fast-forward', 'aa_reference': 'a' * 12}

    cases = [
        ({'base_revision': 1}, 'given together'),
        ({'selection': valid}, 'given together'),
        ({'base_revision': 1, 'selection': []}, 'at least one'),
        ({'engine': 'bartender', 'base_revision': 1,
          'selection': [{'kind': 'constraints', 'beads': constraint['beads']}]},
         'Fast-Forward fit'),
        ({'base_revision': 1, 'selection': [{'kind': 'bonds', 'beads': ['B99', 'B98']}]},
         'does not exist'),
        ({'base_revision': 1, 'selection': [*valid, {'kind': 'bonds', 'beads': list(reversed(bond['beads']))}]},
         'Duplicate'),
        ({'base_revision': 9, 'selection': valid}, 'not available'),
        ({'base_revision': True, 'selection': valid}, 'positive integer'),
    ]
    for fields, message in cases:
        calls.clear()
        response = dashboard.client.post('/api/bonded-parameterizations', json={**base, **fields})
        assert response.status_code == 400, (fields, response.get_data(as_text=True))
        assert message in response.json['error'], (fields, response.json)
        assert calls == [], 'a refused fit queues no job'


def test_the_model_payload_shows_hand_edited_and_fitted_revision_provenance(dashboard):
    saved, model = initial_model(dashboard)
    file = saved['file']
    mapping, _context = builder.load_saved_mapping(dashboard.coordinator.ROOT, file)
    base = parameterization.get(mapping, 1)
    bond = next(term for term in model['record']['revisions'][0]['terms'] if term['kind'] == 'bonds')
    selection = [{'kind': 'bonds', 'beads': bond['beads']}]

    parameterization.save(mapping, {
        'engine': 'fast-forward', 'topology': base['topology'], 'options': base['options'],
        'ensemble': {'frames': 0}, 'aa_reference': None, 'checks': {},
        'base_revision': 1, 'selection': selection})
    edited = dashboard.client.post(
        f"/api/bonded-parameterizations/{saved['parameterization_name']}/terms",
        json={'mode': 'new', 'revision': 1, 'expected_revision': 2,
              'expected_sha256': parameterization.revision_sha256(base),
              'terms': [{'id': 'bonds:1', 'parameters': [0.6, 2000]}]})
    assert edited.status_code == 200, edited.get_data(as_text=True)

    revisions = dashboard.client.get(f'/api/parameterization/model/{file}').json['record']['revisions']
    assert [item['revision'] for item in revisions] == [1, 2, 3]
    fitted = revisions[1]
    assert fitted['is_fit'] is True and fitted['is_manual'] is False and fitted['is_initial'] is False
    assert fitted['base_revision'] == 1 and fitted['selection'] == selection
    hand_edited = revisions[2]
    assert hand_edited['is_initial'] is True and hand_edited['is_manual'] is False
    assert hand_edited['base_revision'] == 1
    assert 'selection' not in hand_edited
