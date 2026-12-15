"""BARTENDER per-term selection: filtered input topology, explicit base path and term-by-term merge."""
from __future__ import annotations

import json

import MDAnalysis as mda
import numpy as np
from dashboard.analysis.runs import bartender_fit

BEADS = [
    {'name': 'R1', 'atoms': [1, 2], 'type': 'SP1r', 'size': 'S'},
    {'name': 'R2', 'atoms': [3], 'type': 'SP1r', 'size': 'S'},
    {'name': 'R3', 'atoms': [4], 'type': 'SN6', 'size': 'S'},
    {'name': 'VS', 'virtual_site': {'function': 1, 'parents': ['R1', 'R2', 'R3']}, 'type': 'TC4'},
    {'name': 'TAIL', 'atoms': [5], 'type': 'C1', 'size': 'R'},
]

TOPOLOGY = """; a base model
[ moleculetype ]
MOL 1

[ atoms ]
1 SP1r 1 MOL R1 1 0 54
2 SP1r 1 MOL R2 2 0 54
3 SN6 1 MOL R3 3 0 54
4 TC4 1 MOL VS 4 0 0
5 C1 1 MOL TAIL 5 0 72

[ constraints ]
1 2 1 0.310
1 3 1 0.359
2 3 1 0.299

[ bonds ]
1 5 1 0.528 394.25
2 3 1 0.31 5000

[ angles ]
2 1 3 1 52.42 2154.81
1 5 2 1 140 25

[ dihedrals ]
2 5 1 3 1 -111 11 3

[ virtual_sitesn ]
4 1 1 2 3

[ exclusions ]
4 1 2 3
"""

FITTED = """[bonds]
  1 4   1   0.500   400
[constraints]
  1 2   1   0.111   99999
[angles]
  2 1 3  1   60   2000
[dihedrals]
  2 4 1 3  1   -408.38  7.30  4
"""


def test_a_selected_merge_replaces_only_selected_rows_and_keeps_base_constraints():
    merged = bartender_fit.topology_from_fit(
        TOPOLOGY, bartender_fit.fitted_terms(FITTED), BEADS,
        selection=[{'kind': 'bonds', 'beads': ['TAIL', 'R1']},
                   {'kind': 'angles', 'beads': ['R2', 'R1', 'R3']}])
    lines = merged.splitlines()

    assert '1 5 1 0.500 400' in lines
    assert '1 5 1 0.528 394.25' not in merged
    assert '2 3 1 0.31 5000' in lines, 'the unselected bond is unchanged'
    assert '2 1 3 1 60 2000' in lines
    assert '2 1 3 1 52.42 2154.81' not in merged
    assert '1 5 2 1 140 25' in lines, 'the unselected angle is unchanged'
    assert '1 2 1 0.310' in lines and '1 3 1 0.359' in lines and '2 3 1 0.299' in lines
    assert '0.111' not in merged, "BARTENDER's fitted constraints are not merged in a selection"
    assert '2 5 1 3 1 -111 11 3' in lines, 'the unselected dihedral is unchanged'
    assert '-408.38' not in merged
    assert '4 1 1 2 3' in lines and '4 1 2 3' in lines
    assert '1 SP1r 1 MOL R1 1 0 54' in lines


def test_old_full_section_merge_without_selection_is_unchanged():
    merged = bartender_fit.topology_from_fit(TOPOLOGY, bartender_fit.fitted_terms(FITTED), BEADS)

    assert '1 2 1 0.111 99999' in merged, 'without a selection the historical whole-section merge runs'
    assert '1 5 1 0.528 394.25' not in merged


def _work_tree(tmp_path):
    work = tmp_path / 'work'
    reference = work / '1_AA-reference' / 'prod'
    mapping = work / '2_mapping'
    stage = work / '3_initial_CG'
    for directory in (reference, mapping, stage):
        directory.mkdir(parents=True)
    universe = mda.Universe.empty(5, trajectory=True)
    universe.add_TopologyAttr('name', ['C1', 'C2', 'C3', 'C4', 'C5'])
    universe.add_TopologyAttr('resname', ['LIG'])
    universe.add_TopologyAttr('resid', [1])
    start = np.array([[0.0, 0.0, 0.0], [0.15, 0.0, 0.0], [0.30, 0.10, 0.0],
                      [0.45, 0.10, 0.05], [0.60, 0.20, 0.0]], dtype=np.float32)
    universe.atoms.positions = start
    universe.atoms.write(str(reference / 'lig.gro'))
    positions = np.asarray([start + shift for shift in (0.0, 0.05)], dtype=np.float32)
    universe.trajectory = mda.coordinates.memory.MemoryReader(positions, order='fac')
    with mda.Writer(str(reference / 'lig.xtc'), n_atoms=5) as writer:
        for _ in universe.trajectory:
            writer.write(universe.atoms)
    (mapping / 'model.json').write_text(json.dumps({'molecule_id': 'LIG', 'beads': BEADS}))
    (mapping / 'mapping.ndx').write_text('[ R1 ]\n1\n')
    base = stage / 'base.itp'
    base.write_text(TOPOLOGY)
    # A stale fitted topology from another run: the explicit base path must be used instead.
    (stage / 'LIG1_ff_inter.itp').write_text(TOPOLOGY.replace('0.528 394.25', '0.99 99'))
    return work, base


def test_run_filters_the_topology_it_hands_bartender_to_the_selection(tmp_path, monkeypatch):
    work, base = _work_tree(tmp_path)
    monkeypatch.setattr('dashboard.execution.tools.tool_path', lambda _name: str(tmp_path / 'bartender'))
    seen = []

    def runner(command, cwd, *, timeout=None, env=None):
        seen.append(command)
        return None

    bartender_fit.run(work, {'cpus': 1, 'timeout': 10, 'topology': str(base),
                             'selection': [{'kind': 'bonds', 'beads': ['R1', 'TAIL']}]},
                      runner=runner)

    physical = (work / 'physical.itp').read_text()
    assert '1 4 1 0.528 394.25' in physical, 'the base topology was chosen, not the stale *_ff_inter.itp'
    assert '0.99' not in physical
    assert 'constraints' not in physical
    assert '2 3 1 0.31 5000' not in physical, 'unselected terms are not handed to BARTENDER'
    assert 'angles' not in physical and 'dihedrals' not in physical
    assert 'virtual_sitesn' not in physical
    assert seen, 'the writer and BARTENDER commands were invoked'
