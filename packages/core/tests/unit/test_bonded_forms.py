"""Pair forms, keep-form pins and added terms through the revision store."""
import pytest
from dashboard.models.bonded import parameterization

from tests.harness.support import parameterization_mapping as mapping
from tests.harness.support import parameterization_revision as revision

TOPOLOGY = (
    '[ moleculetype ]\nMOL 1\n\n[ atoms ]\n'
    '1 C1 1 MOL B01 1 0 72\n2 C1 1 MOL B02 2 0 72\n3 C1 1 MOL B03 3 0 72\n4 C1 1 MOL B04 4 0 72\n\n'
    '[ bonds ]\n1 2 1 0.30 5000 ; B01_B02\n2 3 1 0.31 5000 ; B02_B03\n\n'
    '[ angles ]\n1 2 3 1 120 25 ; B01_B02_B03\n\n'
    '[ dihedrals ]\n1 2 3 4 1 5 10 1 ; B01_B02_B03_B04\n'
)


def sha(item):
    return parameterization.revision_sha256(item)


def candidate(**overrides):
    values = {'name': 'Forms model',
              'beads': [{'name': f'B{index:02d}'} for index in range(1, 5)],
              'rings': [], 'connections': []}
    values.update(overrides)
    return mapping(**values)


def base_payload(**overrides):
    values = {'topology': TOPOLOGY, 'terms': {'bonds': 2, 'angles': 1, 'dihedrals': 1}}
    values.update(overrides)
    return revision(**values)


def test_one_save_converts_a_pair_pins_it_and_adds_a_bond_and_a_dihedral():
    candidate_mapping = candidate()
    first = parameterization.save(candidate_mapping, base_payload())
    record = parameterization.save_terms(
        candidate_mapping, mode='new', revision=1, expected_revision=1, expected_sha256=sha(first),
        edits=[],
        conversions=[{'beads': ['B01', 'B02'], 'from': 'spring', 'to': 'rigid', 'parameters': [0.30]}],
        pins=[{'beads': ['B01', 'B02'], 'form': 'rigid', 'keep': True}],
        additions=[
            {'kind': 'bond', 'beads': ['B01', 'B04'], 'form': 'spring', 'parameters': [0.34, 4000],
             'keep_form': True},
            {'kind': 'dihedral', 'beads': ['B01', 'B03', 'B02', 'B04'], 'function': 1,
             'parameters': [5, 10, 1]},
        ])
    stored = record['current']

    assert stored['revision'] == 2 and record['revision'] == 2
    assert stored['engine'] == first['engine'] and stored['checks'] == {}
    assert '1 2 1 0.3 ; B01_B02' in stored['topology']
    assert '1 2 1 0.30 5000' not in stored['topology'], 'the spring row is replaced by the constraint'
    assert '1 4 1 0.34 4000' in stored['topology']
    assert '1 3 2 4 1 5 10 1' in stored['topology']
    assert {tuple(sorted(pin['beads'])): pin['form'] for pin in stored['form_pins']} == {
        ('B01', 'B02'): 'rigid', ('B01', 'B04'): 'spring'}
    assert stored['term_conversions'][0]['from'] == 'spring'
    assert stored['term_conversions'][0]['to'] == 'rigid'
    assert stored['term_conversions'][0]['before'] == [0.3, 5000.0]
    assert stored['term_conversions'][0]['after'] == [0.3]
    assert len(stored['pin_edits']) >= 2
    assert parameterization.edit_gate(stored)['save_in_place'] is True
    # The added and converted rows read as manual, not as the engine's.
    manual = {tuple(sorted(row['beads'])) for row in stored['sources'] if row['source'] == 'manual'}
    assert {('B01', 'B02'), ('B01', 'B04')} <= manual
    assert any(row['kind'] == 'dihedrals' and row['source'] == 'manual'
               and list(row['beads']) == ['B01', 'B03', 'B02', 'B04'] for row in stored['sources'])
    assert first['topology'] == TOPOLOGY, 'the source revision is untouched'
    assert 'form_pins' not in first


def test_a_pin_only_save_counts_as_a_hand_edit_and_the_pin_can_be_removed():
    candidate_mapping = candidate()
    first = parameterization.save(candidate_mapping, base_payload())
    record = parameterization.save_terms(
        candidate_mapping, mode='new', revision=1, expected_revision=1, expected_sha256=sha(first),
        edits=[], pins=[{'beads': ['B02', 'B03'], 'form': 'spring', 'keep': True}])
    pinned = record['current']

    assert pinned['revision'] == 2
    assert pinned['form_pins'] == [{'beads': ['B02', 'B03'], 'form': 'spring'}]
    assert pinned['edited_terms'] == []
    assert parameterization.edit_gate(pinned)['save_in_place'] is True

    cleared = parameterization.save_terms(
        candidate_mapping, mode='in_place', revision=2, expected_revision=2, expected_sha256=sha(pinned),
        edits=[], pins=[{'beads': ['B02', 'B03'], 'keep': False}])['current']
    assert 'form_pins' not in cleared
    assert cleared['pin_edits'][-1]['keep'] is False
    assert parameterization.edit_gate(cleared)['save_in_place'] is True


def test_a_conversion_moves_an_existing_pin_to_the_new_form():
    candidate_mapping = candidate()
    first = parameterization.save(candidate_mapping, base_payload(form_pins=[
        {'beads': ['B01', 'B02'], 'form': 'spring'}]))
    stored = parameterization.save_terms(
        candidate_mapping, mode='new', revision=1, expected_revision=1, expected_sha256=sha(first),
        edits=[], conversions=[{'beads': ['B01', 'B02'], 'from': 'spring', 'to': 'rigid',
                                'parameters': [0.30]}])['current']
    assert stored['form_pins'] == [{'beads': ['B01', 'B02'], 'form': 'rigid'}]


def test_a_pin_must_name_the_active_form_and_an_addition_must_be_new():
    candidate_mapping = candidate()
    first = parameterization.save(candidate_mapping, base_payload())
    before = parameterization.get(candidate_mapping, 1)

    with pytest.raises(ValueError, match='currently spring, not rigid'):
        parameterization.save_terms(
            candidate_mapping, mode='new', revision=1, expected_revision=1, expected_sha256=sha(first),
            edits=[], pins=[{'beads': ['B02', 'B03'], 'form': 'rigid', 'keep': True}])
    with pytest.raises(ValueError, match='already has a bond or constraint'):
        parameterization.save_terms(
            candidate_mapping, mode='new', revision=1, expected_revision=1, expected_sha256=sha(first),
            edits=[], additions=[{'kind': 'bond', 'beads': ['B02', 'B03'], 'form': 'spring',
                                  'parameters': [0.3, 5000]}])
    with pytest.raises(ValueError, match='No parameter edits were given'):
        parameterization.save_terms(
            candidate_mapping, mode='new', revision=1, expected_revision=1, expected_sha256=sha(first),
            edits=[], pins=[])
    assert parameterization.get(candidate_mapping, 1) == before, 'a refused save writes nothing'


def test_a_value_edit_cannot_target_a_pair_being_converted():
    candidate_mapping = candidate()
    first = parameterization.save(candidate_mapping, base_payload())
    with pytest.raises(ValueError, match='belongs to a pair being converted'):
        parameterization.save_terms(
            candidate_mapping, mode='new', revision=1, expected_revision=1, expected_sha256=sha(first),
            edits=[{'id': 'bonds:1', 'parameters': [0.33, 6000]}],
            conversions=[{'beads': ['B01', 'B02'], 'from': 'spring', 'to': 'rigid',
                          'parameters': [0.3]}])
