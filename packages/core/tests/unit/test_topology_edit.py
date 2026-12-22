"""Structural topology edits: form switches and new bond/dihedral rows."""
import pytest
from dashboard.models.bonded import topology_edit as edit

TWIN = (
    '[ moleculetype ]\nMOL 1\n\n[ atoms ]\n'
    '1 C1 1 MOL B01 1 0 72\n2 C1 1 MOL B02 2 0 72\n3 C1 1 MOL B03 3 0 72\n'
    '4 C1 1 MOL B04 4 0 72\n5 C1 1 MOL B05 5 0 72\n\n'
    '[ bonds ]\n1 2 1 0.30 5000 ; B01_B02\n\n'
    '#ifdef FLEXIBLE\n2 3 1 0.31 10000 ; B02_B03\n#endif\n\n'
    '[ constraints ]\n#ifndef FLEXIBLE\n2 3 1 0.31 ; B02_B03\n#endif\n'
)


def test_the_active_pair_form_reads_the_live_branch_of_a_fast_forward_twin():
    assert edit.active_pair_form(TWIN, ['B02', 'B03']) == 'rigid'
    assert edit.active_pair_form(TWIN, ['B01', 'B02']) == 'spring'


def test_a_conversion_writes_one_explicit_row_for_the_pair_in_both_branches():
    rewritten, conversions, additions = edit.apply_changes(
        TWIN, conversions=[{'beads': ['B02', 'B03'], 'from': 'rigid', 'to': 'spring',
                            'parameters': [0.31, 8000]}])

    assert additions == []
    assert conversions[0]['from'] == 'rigid' and conversions[0]['to'] == 'spring'
    assert edit.active_pair_form(rewritten, ['B02', 'B03']) == 'spring'
    rows = [row for row in edit.pair_rows(rewritten, ['B02', 'B03'])[0]]
    assert len(rows) == 1 and rows[0]['section'] == 'bonds'
    assert rows[0]['parameters'] == [0.31, 8000.0]
    assert '2 3 1 0.31 10000' not in rewritten
    assert '2 3 1 0.31 ; B02_B03' not in rewritten
    # The other pair and the preprocessor text around it survive.
    assert '1 2 1 0.30 5000 ; B01_B02' in rewritten


def test_a_new_bond_and_dihedral_are_appended_and_read_back():
    rewritten, conversions, additions = edit.apply_changes(
        TWIN,
        additions=[
            {'kind': 'bond', 'beads': ['B01', 'B05'], 'form': 'rigid', 'parameters': [0.42],
             'keep_form': True},
            {'kind': 'dihedral', 'beads': ['B01', 'B02', 'B03', 'B05'], 'function': 1,
             'parameters': [5, 10, 1]},
        ])

    assert conversions == []
    assert [item['kind'] for item in additions] == ['bond', 'dihedral']
    assert edit.active_pair_form(rewritten, ['B01', 'B05']) == 'rigid'
    assert len(edit.dihedral_rows(rewritten, ['B01', 'B02', 'B03', 'B05'])) == 1
    assert edit.pair_rows(rewritten, ['B01', 'B05'])[0][0]['parameters'] == [0.42]


def test_a_bond_addition_refuses_a_pair_that_already_has_a_bond_or_constraint():
    with pytest.raises(ValueError, match='already has a bond or constraint'):
        edit.apply_changes(TWIN, additions=[
            {'kind': 'bond', 'beads': ['B02', 'B03'], 'form': 'spring', 'parameters': [0.31, 8000]},
        ])


def test_a_dihedral_addition_refuses_a_duplicate_in_either_direction_and_function_two():
    topology = TWIN + '\n[ dihedrals ]\n1 2 3 4 1 5 10 1 ; B01_B02_B03_B04\n'
    with pytest.raises(ValueError, match='already exists'):
        edit.apply_changes(topology, additions=[
            {'kind': 'dihedral', 'beads': ['B04', 'B03', 'B02', 'B01'], 'function': 1,
             'parameters': [5, 10, 1]},
        ])
    with pytest.raises(ValueError, match='Only a proper periodic dihedral'):
        edit.apply_changes(topology, additions=[
            {'kind': 'dihedral', 'beads': ['B01', 'B02', 'B05', 'B03'], 'function': 2,
             'parameters': [5, 10]},
        ])


def test_a_conversion_refuses_the_wrong_source_form_and_an_invalid_parameter_count():
    with pytest.raises(ValueError, match='currently spring'):
        edit.apply_changes(TWIN, conversions=[
            {'beads': ['B01', 'B02'], 'from': 'rigid', 'to': 'spring', 'parameters': [0.3, 5000]},
        ])
    with pytest.raises(ValueError, match='takes 1 parameter'):
        edit.apply_changes(TWIN, conversions=[
            {'beads': ['B01', 'B02'], 'from': 'spring', 'to': 'rigid', 'parameters': [0.3, 5000]},
        ])


def test_force_pair_form_uses_the_engine_values_and_leaves_one_explicit_row():
    rewritten = edit.force_pair_form(TWIN, ['B02', 'B03'], 'spring', [0.32, 7500])
    assert edit.active_pair_form(rewritten, ['B02', 'B03']) == 'spring'
    rows = edit.pair_rows(rewritten, ['B02', 'B03'])[0]
    assert len(rows) == 1 and rows[0]['parameters'] == [0.32, 7500.0]


def test_a_virtual_site_bond_or_conversion_is_refused():
    with_site = TWIN + '\n[ virtual_sitesn ]\n4 1 1 2 3\n'
    with pytest.raises(ValueError, match='virtual site cannot be a new bond'):
        edit.apply_changes(with_site, additions=[
            {'kind': 'bond', 'beads': ['B01', 'B04'], 'form': 'spring', 'parameters': [0.3, 5000]},
        ])
    with_constraint = TWIN.replace('[ constraints ]\n', '[ constraints ]\n1 4 1 0.2\n') + \
        '\n[ virtual_sitesn ]\n4 1 1 2 3\n'
    with pytest.raises(ValueError, match='virtual site cannot be converted'):
        edit.apply_changes(with_constraint, conversions=[
            {'beads': ['B01', 'B04'], 'from': 'rigid', 'to': 'spring', 'parameters': [0.2, 5000]},
        ])
