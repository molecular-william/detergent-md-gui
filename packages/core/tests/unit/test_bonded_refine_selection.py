"""The selection-only circular refinement: only comment-marked dihedrals are rewritten."""
from __future__ import annotations

import numpy as np
import pytest
from dashboard.models import bonded

CANDIDATE = {
    'beads': [{'name': f'B0{index}'} for index in range(1, 7)],
    'bonded_options': {'torsion_model': 'circular-harmonic', 'torsion_scale': 1},
}

TOPOLOGY = """[ moleculetype ]
MOL 1

[ atoms ]
1 C1 1 MOL B01 1 0 72
2 C1 1 MOL B02 2 0 72
3 C1 1 MOL B03 3 0 72
4 C1 1 MOL B04 4 0 72
5 C1 1 MOL B05 5 0 72
6 C1 1 MOL B06 6 0 72

[ dihedrals ]
1 2 3 4 9 0.1 -0.5 1 ; fit_1
2 3 4 5 9 0.2 -1.0 1
"""


def test_selection_only_rewrites_only_the_comment_marked_dihedral(tmp_path):
    np.savetxt(tmp_path / 'fit_1_dihedrals.dat', [-110, -100, -90])

    result, report = bonded.refine(TOPOLOGY, CANDIDATE, tmp_path, 300, selection_only=True)

    dihedrals = result.split('[ dihedrals ]')[1].splitlines()
    assert dihedrals[1].startswith('1 2 3 4 2 ') and '; fit_1' in dihedrals[1]
    assert dihedrals[2] == '2 3 4 5 9 0.2 -1.0 1', 'the unselected dihedral is untouched'
    assert [torsion['beads'] for torsion in report['torsions']] == [[1, 2, 3, 4]]
    assert not (tmp_path / 'fit_1_B05_dihedrals.dat').exists()


def test_selection_only_does_not_fail_when_no_dihedral_was_selected(tmp_path):
    topology = TOPOLOGY.split('[ dihedrals ]')[0] + '[ dihedrals ]\n'
    selected_none = topology.replace(' ; fit_1', '')

    result, report = bonded.refine(selected_none, CANDIDATE, tmp_path, 300, selection_only=True)

    assert result == selected_none
    assert report['torsions'] == []
    with pytest.raises(ValueError, match='no torsions'):
        bonded.refine(topology, CANDIDATE, tmp_path, 300)


OVERRIDE_TOPOLOGY = """[ moleculetype ]
MOL 1

[ atoms ]
1 C1 1 MOL B01 1 0 72
2 C1 1 MOL B02 2 0 72
3 C1 1 MOL B03 3 0 72
4 C1 1 MOL B04 4 0 72

[ bonds ]
2 3 1 0.320 5000 ; fit_1
3 4 1 0.330 5000

[ angles ]
1 2 3 1 120 25
2 3 4 1 130 25 ; fit_2
"""


def _override_candidate():
    return {
        'beads': [{'name': f'B0{i}'} for i in range(1, 5)],
        'bonded_options': {'torsion_model': 'legacy'},
        'bonded_overrides': [
            {'section': 'bonds', 'beads': ['B02', 'B03'], 'function': 1, 'parameters': [0.41, 4100]},
            {'section': 'bonds', 'beads': ['B03', 'B04'], 'function': 1, 'parameters': [0.44, 4400]},
            {'section': 'angles', 'beads': ['B01', 'B02', 'B03'], 'function': 1, 'parameters': [135, 35]},
            {'section': 'angles', 'beads': ['B02', 'B03', 'B04'], 'function': 1, 'parameters': [140, 40]},
        ],
    }


def test_selection_only_applies_overrides_only_to_comment_marked_rows(tmp_path):
    result, report = bonded.refine(OVERRIDE_TOPOLOGY, _override_candidate(), tmp_path, 300, selection_only=True)

    assert '2 3 1 0.41 4100 ; fit_1' in result
    assert '3 4 1 0.330 5000' in result, 'the unselected bond keeps its base value, not its mapping override'
    assert '0.44 4400' not in result
    assert '1 2 3 1 120 25' in result, 'the unselected angle keeps its base value'
    assert '135 35' not in result
    assert '2 3 4 1 140 40 ; fit_2' in result
    assert {tuple(term['beads']) for term in report['manual_overrides']} == {
        ('B02', 'B03'), ('B02', 'B03', 'B04')}


def test_default_refine_still_applies_every_override_and_rejects_a_stale_one(tmp_path):
    result, report = bonded.refine(OVERRIDE_TOPOLOGY, _override_candidate(), tmp_path, 300)

    assert '2 3 1 0.41 4100 ; fit_1' in result
    assert '3 4 1 0.44 4400' in result
    assert '1 2 3 1 135 35' in result
    assert '2 3 4 1 140 40 ; fit_2' in result
    assert len(report['manual_overrides']) == 4

    stale = _override_candidate()
    stale['bonded_overrides'].append(
        {'section': 'bonds', 'beads': ['B01', 'B04'], 'function': 1, 'parameters': [0.5, 5000]})
    with pytest.raises(ValueError, match='Override does not match'):
        bonded.refine(OVERRIDE_TOPOLOGY, stale, tmp_path, 300, selection_only=True)


OVERLAP_TOPOLOGY = """[ moleculetype ]
MOL 1

[ atoms ]
1 C1 1 MOL B01 1 0 72
2 C1 1 MOL B02 2 0 72
3 C1 1 MOL B03 3 0 72
4 C1 1 MOL B04 4 0 72

[ bonds ]
#ifdef FLEXIBLE
2 3 1 0.30 12000 ; fit_1
#endif
3 4 1 0.35 5000

[ constraints ]
2 3 1 0.40
#ifndef FLEXIBLE
2 3 1 0.30 ; fit_1
#endif
3 4 1 0.31 ; fit_2

[ angles ]
1 2 3 1 100 20
3 2 1 1 120 30 ; fit_3
2 3 4 1 110 20
"""


def test_a_refitted_pair_drops_the_stale_bond_and_constraint_rows(tmp_path):
    candidate = {'beads': [{'name': f'B0{i}'} for i in range(1, 5)],
                 'bonded_options': {'torsion_model': 'legacy'}}

    result, _report = bonded.refine(OVERLAP_TOPOLOGY, candidate, tmp_path, 300, selection_only=True)

    assert '2 3 1 0.30 12000 ; fit_1' in result
    assert '2 3 1 0.30 ; fit_1' in result
    assert '2 3 1 0.40' not in result, 'the old constraint for the fitted pair is gone'
    assert '3 4 1 0.35 5000' not in result, 'the old bond for the fitted constraint is gone'
    assert '3 4 1 0.31 ; fit_2' in result
    assert '1 2 3 1 100 20' not in result, 'the old angle for the fitted triple is gone'
    assert '3 2 1 1 120 30 ; fit_3' in result
    assert '2 3 4 1 110 20' in result, 'an unrelated angle is untouched'
