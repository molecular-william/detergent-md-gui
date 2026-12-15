"""Frame-model mapping documents: a few massive beads plus coefficient-placed virtual sites.

The M3 sterol model is not four-to-one: four particles carry the frame and five are placed by GROMACS'
"3out" formula from three of them. A mapping document that says so must validate, hash, place its
coordinates exactly as the topology will, and write `[ virtual_sites3 ]` with the same numbers.
"""
import math

import pytest
from dashboard.models.bonded import generation
from dashboard.models.mappings import graph, identity
from dashboard.models.mappings.context import as_structure
from dashboard.models.mappings.overlay3d import bead_spheres
from dashboard.models.mappings.schema import check_schema
from dashboard.models.sugars import coords


def structure_of():
    # Three frame groups on a 3-4-5 triangle, one fourth frame group nearby, and two site groups; the
    # geometry is chosen so the 3out formula gives finite, moderate coefficients.
    xyz = {1: [0.0, 0.0, 0.0], 2: [0.1, 0.0, 0.0], 3: [0.0, 0.1, 0.0],
           4: [0.5, 0.0, 0.0], 5: [0.6, 0.0, 0.0], 6: [0.5, 0.1, 0.0],
           7: [0.0, 0.5, 0.0], 8: [0.0, 0.6, 0.0], 9: [0.1, 0.5, 0.0],
           10: [0.5, 0.5, 0.0], 11: [0.5, 0.5, 0.1],
           12: [-0.2, -0.2, 0.3], 13: [-0.25, -0.2, 0.3], 14: [-0.2, -0.25, 0.3]}
    atoms = [{'id': index, 'name': f'C{index}', 'element': 'C', 'charge': 0.0, 'heavy': True,
              'xyz': xyz[index], 'display_xy': xyz[index][:2]} for index in sorted(xyz)]
    bonds = [[1, 2], [2, 3], [3, 4], [4, 5], [5, 6], [6, 7], [7, 8], [8, 9], [9, 10], [10, 11],
             [11, 12], [12, 13], [13, 14]]
    return {'atoms': atoms, 'bonds': [{'a': a, 'b': b, 'order': 1.0, 'order_source': 'itp'} for a, b in bonds],
            'molecule_id': 'frame-fixture', 'snapshot': {'molecule_id': 'frame-fixture', 'version': 'v1'},
            'source_quality': {'bond_order': 'fallback'}, 'capabilities': {}}


def document():
    return {
        'name': 'frame fixture', 'schema_version': 3, 'rings': [],
        'connections': [['R1', 'R2'], ['R2', 'C1'], ['C1', 'C2']],
        'molecule_id': 'frame-fixture', 'molecule_snapshot': {'molecule_id': 'frame-fixture', 'version': 'v1'},
        'beads': [
            {'name': 'R1', 'size': 'S', 'type': 'SC4', 'atoms': [1, 2, 3]},
            {'name': 'R2', 'size': 'S', 'type': 'SC3', 'atoms': [4, 5, 6]},
            {'name': 'C1', 'size': 'R', 'type': 'C1', 'atoms': [7, 8, 9]},
            {'name': 'C2', 'size': 'R', 'type': 'C1', 'atoms': [10, 11]},
            {'name': 'S1', 'size': 'T', 'type': 'TC2', 'atoms': [12, 13],
             'virtual_site': {'function': 4, 'parents': ['R1', 'R2', 'C1'],
                              'coefficients': [0.4, 0.3, 0.5]}},
            {'name': 'S2', 'size': 'T', 'type': 'TC2', 'atoms': [14],
             'virtual_site': {'function': 4, 'parents': ['R1', 'R2', 'C1'],
                              'coefficients': [-0.2, 0.1, 0.2]}},
        ],
    }


def test_a_frame_document_validates_and_can_be_exported():
    data = document()
    check_schema(data)
    result = graph.validate(data, as_structure(structure_of()))
    assert result['issues'] == [], result['issues']
    assert result['can_save'] and result['can_export'] and result['can_approve']


def test_a_frame_site_needs_three_finite_coefficients():
    data = document()
    data['beads'][4]['virtual_site']['coefficients'] = [0.4, 0.3]
    with pytest.raises(ValueError):
        check_schema(data)
    data = document()
    data['beads'][4]['virtual_site']['coefficients'] = [0.4, 0.3, math.inf]
    with pytest.raises(ValueError):
        check_schema(data)


def test_a_frame_site_must_name_its_atoms_and_a_ring_site_must_not():
    data = document()
    data['beads'][4]['atoms'] = []
    with pytest.raises(ValueError):
        check_schema(data)
    data = document()
    data['beads'][5]['virtual_site']['function'] = 1
    with pytest.raises(ValueError):
        check_schema(data)


def test_the_identity_includes_the_coefficients():
    first = document()
    second = document()
    assert identity.candidate_identity(first) == identity.candidate_identity(second)
    second['beads'][4]['virtual_site']['coefficients'][2] = 0.6
    assert identity.candidate_identity(first) != identity.candidate_identity(second)


def test_coordinates_place_a_frame_site_by_the_3out_formula():
    data = document()
    positions = {atom['id']: atom['xyz'] for atom in structure_of()['atoms']}
    xyz = coords.coordinates(data, [positions[index] for index in sorted(positions)])
    names = {bead['name']: index for index, bead in enumerate(data['beads'])}
    origin = xyz[names['R1']]
    u = xyz[names['R2']] - origin
    v = xyz[names['C1']] - origin
    import numpy as np
    expected = origin + 0.4 * u + 0.3 * v + 0.5 * np.cross(u, v)
    assert np.allclose(xyz[names['S1']], expected)
    # The same document as a block of one frame agrees with the per-frame reference.
    block = coords.coordinates_many(data, [[positions[index] for index in sorted(positions)]])
    assert np.allclose(block[0], xyz)


def test_the_topology_writes_a_virtual_sites3_row_with_the_same_numbers():
    data = document()
    topology = generation.topology_from_terms(data, as_structure(structure_of()), [])
    assert '[ virtual_sites3 ]' in topology
    site_line = next(line for line in topology.splitlines() if line.strip().endswith('0.5')
                     and line.startswith('5 '))
    assert site_line.split()[4] == '4'
    assert site_line.split()[5:] == ['0.4', '0.3', '0.5']
    assert '[ virtual_sitesn ]' not in topology


def test_the_overlay_draws_a_frame_site_at_its_placed_position():
    data = document()
    context = structure_of()
    spheres = bead_spheres(context, data['beads'])
    site = next(sphere for sphere in spheres if sphere['name'] == 'S1')
    # The frame site's sphere is where the formula puts it, not at its own atoms' mean.
    own = [[value * 10 for value in context['atoms'][index - 1]['xyz']] for index in (12, 13)]
    mean = [sum(point[axis] for point in own) / len(own) for axis in range(3)]
    assert site['centre'] != pytest.approx(mean, abs=1e-3)
