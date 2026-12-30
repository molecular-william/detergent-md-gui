"""The transfer run's boxes: the octanol conformer, the counts and the centring.

Every function here is text or arithmetic, so these tests are the place the numbers a run records are decided. The
solvent model below is a fixture -- a three-bead chain with the installed model's shape -- because the *construction*
is what the parser reads, not the file's identity.
"""
import math

import pytest
from dashboard.analysis.runs import structures
from detergent_validation.execution.adapters import transfer_box

SOLVENTS = """
;;;;;; WATER
[moleculetype]
  W  1
[ atoms ]
 1 W 1 W W 1 0

;;;;;; 1-OCTANOL
[moleculetype]
; molname 	nrexcl
  OCO 		1
[ atoms ]
; id 	type 	resnr 	residu 	atom 	cgnr 	charge
  1     SC2 	1 	OCO 	C1 	1 	0
  2     SC2 	1 	OCO 	C2	2 	0
  3     SP1 	1 	OCO 	PC	3 	0
[bonds]
  1 2 	1 	0.390 	5000
  2 3 	1 	0.350	5000
[angles]
  1 2 3         2       150.0   100.0

;;;;;; ETHERS
[moleculetype]
  ETH 1
[ atoms ]
  1 N2 1 ETH CO 1 0
"""

SOLUTE_GRO = """mapped solute
    3
    1DDM    B01    1   1.000   1.000   1.000
    1DDM    B02    2   2.400   1.000   1.000
    1DDM    B03    3   1.000   1.000   1.000
    3.64428   3.64428   3.64428
"""


def test_a_moleculetype_is_the_one_asked_for_and_not_its_neighbour():
    block = transfer_box.moleculetype(SOLVENTS, 'OCO')
    assert block['name'] == 'OCO'
    assert [row[1] for _, row in block['rows']['atoms']] == ['SC2', 'SC2', 'SP1']
    with pytest.raises(ValueError):
        transfer_box.moleculetype(SOLVENTS, 'DDM')


def test_the_solvent_catalogue_names_each_solvent_and_refuses_an_unknown_one():
    assert transfer_box.SOLVENTS == ('water', 'octanol')
    assert transfer_box.solvent('water') == {
        'id': 'water', 'label': 'Water', 'residue': 'W', 'placement': 'insane', 'requires_insane': True}
    assert transfer_box.solvent('octanol') == {
        'id': 'octanol', 'label': 'Octanol', 'residue': 'OCO',
        'placement': 'gmx insert-molecules', 'requires_insane': False}
    assert transfer_box.solvent('Water')['id'] == 'water'
    assert transfer_box.solvent(' OCTANOL ')['id'] == 'octanol'
    with pytest.raises(ValueError, match='unknown solvent'):
        transfer_box.solvent('methanol')
    with pytest.raises(ValueError, match='unknown solvent'):
        transfer_box.solvent(None)


def test_the_octanol_conformer_is_built_from_the_itps_own_geometry():
    model = transfer_box.octanol(SOLVENTS)
    assert model['residue'] == 'OCO'
    assert [atom['name'] for atom in model['atoms']] == ['C1', 'C2', 'PC']
    first, second, third = model['coordinates']
    assert first == (0.0, 0.0, 0.0)
    assert second == pytest.approx((0.390, 0.0, 0.0))
    # Angle 150 at atom 2 with atom 1 on the -x side puts atom 3 at (180-150)=30 degrees from +x.
    assert third == pytest.approx((0.390 + 0.350 * math.cos(math.radians(30.0)),
                                   0.350 * math.sin(math.radians(30.0)), 0.0))
    for atom, coordinate in zip(model['atoms'], model['coordinates']):
        assert atom['type'] in ('SC2', 'SP1')
        assert abs(coordinate[2]) < 1e-12


def test_a_solvent_that_is_not_that_chain_is_refused():
    broken = SOLVENTS.replace('  2 3 \t1 \t0.350\t5000\n', '')
    with pytest.raises(ValueError):
        transfer_box.octanol(broken)


def test_a_gro_round_trips(tmp_path):
    text = transfer_box.gro([('OCO', 'C1', (0.1, 0.2, 0.3)), ('OCO', 'C2', (0.4, 0.5, 0.6))], 2.5)
    atoms = structures.read_gro_text(text)
    assert [atom['name'] for atom in atoms] == ['C1', 'C2']
    assert atoms[0]['position'] == pytest.approx((0.1, 0.2, 0.3))
    path = tmp_path / 'solute.gro'
    path.write_text(text)
    assert structures.read_gro_box(path) == pytest.approx([2.5, 2.5, 2.5])


def test_a_gro_whose_count_disagrees_with_its_lines_is_refused():
    with pytest.raises(ValueError):
        transfer_box.centered_solute(SOLUTE_GRO.replace('    3', '    4', 1))


def test_the_solute_is_centred_in_the_box_it_asked_for(tmp_path):
    text, facts = transfer_box.centered_solute(SOLUTE_GRO, 6.0)
    atoms = structures.read_gro_text(text)
    centroid = [sum(atom['position'][axis] for atom in atoms) / len(atoms) for axis in range(3)]
    # The .gro format keeps three decimals, so the centre is exact to its own precision.
    assert centroid == pytest.approx([3.0, 3.0, 3.0], abs=1e-3)
    path = tmp_path / 'centred.gro'
    path.write_text(text)
    assert structures.read_gro_box(path) == pytest.approx([6.0, 6.0, 6.0])
    assert facts['atoms'] == 3
    assert facts['box_nm'] == [6.0, 6.0, 6.0]


def test_a_box_too_small_for_the_molecule_to_clear_its_image_is_refused():
    # A 1.4 nm molecule in a 3.0 nm box leaves 0.1 nm to the image, far below the 1.35 nm cut-off.
    with pytest.raises(ValueError, match='periodic image'):
        transfer_box.centered_solute(SOLUTE_GRO, 3.0)


def test_the_octanol_count_is_a_density():
    assert transfer_box.octanol_molecules(6.0) == 823
    assert transfer_box.achieved_density(6.0, 823) == pytest.approx(0.824, abs=0.001)
    # The count scales with the volume, and the achieved density does not.
    assert transfer_box.octanol_molecules(8.0) == 1951
    assert transfer_box.achieved_density(8.0, transfer_box.octanol_molecules(8.0)) == pytest.approx(0.824, abs=0.001)


def test_the_charge_is_read_from_the_atoms_rows():
    topology = '[ atoms ]\n 1 SP1 1 DDM B01 1 0.5 54.0\n 2 SP1 1 DDM B02 2 -0.5 54.0\n'
    assert transfer_box.charge(topology) == pytest.approx(0.0)
    with pytest.raises(ValueError):
        transfer_box.charge('[ atoms ]\n 1 SP1 1 DDM B01 1\n')

def test_a_box_too_small_for_the_anchored_molecule_is_refused():
    # A two-bead molecule at the ends of a 2.6 nm span clears its own periodic image in a 6 nm box, but the
    # anchored bead at the centroid cannot stop the far bead swinging near a wall.
    stretched = """mapped solute
    2
    1TRC    B01    1   1.000   1.000   1.000
    1TRC    B02    2   3.600   1.000   1.000
    6.00000   6.00000   6.00000
"""
    with pytest.raises(ValueError, match='anchored'):
        transfer_box.centered_solute(stretched, 6.0)


def test_the_anchor_is_one_flat_bottom_bead_of_the_first_moleculetype():
    topology = """[ moleculetype ]
TRC 1
[ atoms ]
 1 C1 1 TRC B01 1 0.0 72.0
[ moleculetype ]
SOL 1
[ atoms ]
 1 W 1 SOL W 1 0.0
"""
    anchored = transfer_box.anchor_topology(topology, 1)
    assert anchored.count('[ position_restraints ]') == 1
    assert '1 2 1 0.5 1000' in anchored
    # The restraint is inside TRC, before the second moleculetype, not attached to SOL.
    assert anchored.index('[ position_restraints ]') < anchored.index('SOL 1')


def test_virtual_atoms_are_read_from_every_virtual_site_section():
    topology = """[ moleculetype ]
TRC 1
[ atoms ]
 1 C1 1 TRC B01 1 0.0 0.0
 2 C1 1 TRC B02 2 0.0 0.0
 3 C1 1 TRC B03 3 0.0 0.0
 4 TC4 1 TRC VS1 4 0.0 0.0
 5 TC4 1 TRC VS2 5 0.0 0.0
 6 TC4 1 TRC VS3 6 0.0 0.0
[ virtual_sitesn ]
 4 1 1 2 3
[ virtual_sites2 ]
 5 1 2 1 0.5
[ virtual_sites3 ]
 6 1 2 3 1 0.5 0.25
"""
    assert transfer_box.virtual_atoms(topology) == {4, 5, 6}


def test_the_anchor_skips_a_virtual_site_nearest_the_centroid():
    """A sugar's TC4 site can sit at the centroid; a restraint on it is not a restraint on the molecule."""
    gro = """solute
    4
    1TRC    B01    1   0.000   0.000   0.000
    1TRC    B02    2   2.000   0.000   0.000
    1TRC    B03    3   1.000   1.732   0.000
    1TRC     VS    4   1.000   0.577   0.000
    6.00000   6.00000   6.00000
"""
    without = transfer_box.centered_solute(gro, 10.0)
    assert without[1]['anchor']['atom'] == 4
    with_virtual = transfer_box.centered_solute(gro, 10.0, virtual_atoms={4})
    assert with_virtual[1]['anchor']['atom'] in {1, 2, 3}
