"""Per-term Fit selection: validation, Fast-Forward comment marking and BARTENDER filtering/merge."""
from __future__ import annotations

import pytest
from dashboard.models.bonded import selection

TOPOLOGY = """; a selected fixture
[ moleculetype ]
MOL 1

[ atoms ]
1 C1 1 MOL B01 1 0 72
2 C1 1 MOL B02 2 0 72
3 C1 1 MOL B03 3 0 72
4 C1 1 MOL B04 4 0 72
5 TC4 1 MOL B05 5 0 0

[ constraints ]
1 2 1 0.310 ; ring constraint

[ bonds ]
2 3 1 0.32 5000 ; old bond comment
3 4 1 0.33 5000 ; unselected bond comment

[ angles ]
1 2 3 1 120 25 ; old angle comment
2 3 4 1 130 25

[ dihedrals ]
1 2 3 4 1 -100 10 2 ; old dihedral comment

[ virtual_sitesn ]
5 1 1 2 3

[ exclusions ]
5 1 2 3
"""


def test_selection_is_canonical_and_order_insensitive():
    chosen = selection.normalise_selection(TOPOLOGY, [
        {'kind': 'dihedrals', 'beads': ['B04', 'B03', 'B02', 'B01']},
        {'kind': 'angles', 'beads': ['B03', 'B02', 'B01']},
        {'kind': 'bonds', 'beads': ['B03', 'B02']},
    ])

    assert chosen == [
        {'kind': 'bonds', 'beads': ['B02', 'B03']},
        {'kind': 'angles', 'beads': ['B01', 'B02', 'B03']},
        {'kind': 'dihedrals', 'beads': ['B01', 'B02', 'B03', 'B04']},
    ]


@pytest.mark.parametrize('bad, message', [
    (None, 'at least one'),
    ([], 'at least one'),
    ([{'kind': 'bonds'}], 'needs kind and beads'),
    ([{'kind': 'constraints', 'beads': ['B01', 'B02']}], 'Fast-Forward fit'),
    ([{'kind': 'virtual_sitesn', 'beads': ['B05']}], 'Virtual sites'),
    ([{'kind': 'impropers', 'beads': ['B01', 'B02', 'B03']}], 'Only bonds, angles and dihedrals'),
    ([{'kind': 'bonds', 'beads': ['B02', 'B03']}, {'kind': 'bonds', 'beads': ['B03', 'B02']}], 'Duplicate'),
    ([{'kind': 'bonds', 'beads': ['B02']}], 'names 2 distinct beads'),
    ([{'kind': 'bonds', 'beads': ['B02', 'B99']}], 'does not exist'),
])
def test_a_selection_that_cannot_be_fitted_is_refused(bad, message):
    with pytest.raises(ValueError, match=message):
        selection.normalise_selection(TOPOLOGY, bad)


def test_commented_topology_marks_only_selected_rows_with_unique_comments():
    prepared = selection.commented_topology(TOPOLOGY, [
        {'kind': 'bonds', 'beads': ['B02', 'B03']},
        {'kind': 'angles', 'beads': ['B01', 'B02', 'B03']},
    ])
    lines = {line.split(';', 1)[0].strip(): line for line in prepared.splitlines()}
    comments = {}
    for body, line in lines.items():
        if ';' in line and not line.lstrip().startswith(';'):
            comments[body] = line.split(';', 1)[1].strip()

    assert comments['2 3 1 0.32 5000'] == 'fit_1'
    assert comments['1 2 3 1 120 25'] == 'fit_2'
    assert '3 4 1 0.33 5000' in lines and ';' not in lines['3 4 1 0.33 5000']
    assert '2 3 4 1 130 25' in lines and ';' not in lines['2 3 4 1 130 25']
    assert '1 2 1 0.310' in lines and ';' not in lines['1 2 1 0.310'], 'constraints are retained un-commented'


def test_fast_forward_may_select_a_constraint_and_marks_only_it():
    selected = [{'kind': 'constraints', 'beads': ['B01', 'B02']}]
    chosen = selection.normalise_selection(TOPOLOGY, selected, allow_constraints=True)
    assert chosen == selected

    prepared = selection.commented_topology(TOPOLOGY, selected, allow_constraints=True)
    lines = {line.split(';', 1)[0].strip(): line for line in prepared.splitlines()}
    assert lines['1 2 1 0.310'].endswith('; fit_1')
    assert all(';' not in lines[body] for body in ('2 3 1 0.32 5000', '1 2 3 1 120 25',
                                                    '1 2 3 4 1 -100 10 2'))
    assert '1 2 3 4 1 -100 10 2' in lines and ';' not in lines['1 2 3 4 1 -100 10 2']
    assert '5 1 1 2 3' in lines and '5 1 2 3' in lines, 'virtual sites and exclusions stay'


def test_filtered_topology_keeps_only_selected_flexible_rows_and_non_term_sections():
    filtered = selection.filtered_topology(TOPOLOGY, [{'kind': 'bonds', 'beads': ['B02', 'B03']}])

    assert '2 3 1 0.32 5000' in filtered
    assert '3 4 1 0.33 5000' not in filtered
    assert '1 2 1 0.310' not in filtered
    assert '1 2 3 1 120 25' not in filtered
    assert '1 2 3 4 1 -100 10 2' not in filtered
    assert 'constraints' not in filtered
    assert '[ atoms ]' in filtered
    assert '5 TC4 1 MOL B05 5 0 0' in filtered
    assert '5 1 1 2 3' in filtered
    assert '5 1 2 3' in filtered


def test_merge_selected_rows_replaces_only_selected_terms_in_the_base():
    base = TOPOLOGY
    fitted = {
        'bonds': ['2 3 1 0.41 6000'],
        'angles': ['1 2 3 1 111 33'],
        'constraints': ['1 2 1 0.999'],
        'dihedrals': [],
    }
    merged = selection.merge_selected_rows(base, fitted, [
        {'kind': 'bonds', 'beads': ['B02', 'B03']},
        {'kind': 'angles', 'beads': ['B01', 'B02', 'B03']},
    ])
    lines = merged.splitlines()

    assert '2 3 1 0.41 6000' in lines
    assert '2 3 1 0.32 5000' not in merged
    assert '1 2 3 1 111 33' in lines
    assert '1 2 3 1 120 25' not in merged
    assert '3 4 1 0.33 5000 ; unselected bond comment' in lines, 'unselected rows stay untouched'
    assert '2 3 4 1 130 25' in lines
    assert '1 2 1 0.310 ; ring constraint' in lines, 'base constraints stay, not BARTENDER constraints'
    assert '1 2 3 4 1 -100 10 2 ; old dihedral comment' in lines
    assert '5 1 1 2 3' in lines and '5 1 2 3' in lines
    assert lines[0].startswith('; a selected fixture')


def test_merge_selected_rows_keeps_a_selected_base_row_bartender_did_not_write():
    merged = selection.merge_selected_rows(TOPOLOGY, {'bonds': []}, [
        {'kind': 'bonds', 'beads': ['B02', 'B03']},
    ])

    assert '2 3 1 0.32 5000 ; old bond comment' in merged
