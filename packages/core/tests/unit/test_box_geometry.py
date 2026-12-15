"""The pure box geometry: the five cells, a GRO box line, shape classification and the centred origin."""
import math

import pytest
from dashboard.execution.adapters import box_geometry as geometry


def test_the_five_cells_keep_the_gromacs_vectors_and_minimum_image_distance():
    rectangular = geometry.cell('rectangular', [18.0, 18.0, 13.0])
    assert rectangular == {
        'shape': 'rectangular',
        'vectors': [[18.0, 0.0, 0.0], [0.0, 18.0, 0.0], [0.0, 0.0, 13.0]],
        'lengths': [18.0, 18.0, 13.0],
        'minimum_image_nm': 13.0,
    }
    volumes = {'cubic': 1.0, 'dodecahedron': math.sqrt(2) / 2, 'dodecahedron-hexagon': math.sqrt(2) / 2,
               'octahedron': 4 * math.sqrt(3) / 9}
    for shape, factor in volumes.items():
        cell = geometry.cell(shape, [10.0, 10.0, 8.0])
        vectors = cell['vectors']
        assert cell['shape'] == shape
        assert cell['lengths'] == [10.0, 10.0, 10.0]
        assert cell['minimum_image_nm'] == 10.0
        determinant = (vectors[0][0] * (vectors[1][1] * vectors[2][2] - vectors[1][2] * vectors[2][1])
                       - vectors[0][1] * (vectors[1][0] * vectors[2][2] - vectors[1][2] * vectors[2][0])
                       + vectors[0][2] * (vectors[1][0] * vectors[2][1] - vectors[1][1] * vectors[2][0]))
        assert determinant == pytest.approx(factor * 1000.0, abs=0.01), shape


def test_an_unknown_shape_or_bad_extent_is_refused():
    with pytest.raises(ValueError, match='unknown box shape'):
        geometry.cell('icosahedron', [1.0, 1.0, 1.0])
    with pytest.raises(ValueError, match='positive'):
        geometry.cell('cubic', [1.0, 0.0, 1.0])
    with pytest.raises(ValueError, match='three extents'):
        geometry.cell('cubic', [1.0, 1.0])


def test_a_gro_box_line_reads_three_diagonal_lengths():
    assert geometry.gro_box_vectors('   2.50000   3.00000   4.00000') == [
        [2.5, 0.0, 0.0], [0.0, 3.0, 0.0], [0.0, 0.0, 4.0]]


def test_a_gro_box_line_reads_the_nine_value_order():
    # The order GROMACS writes: v1x v2y v3z v1y v1z v2x v2z v3x v3y.
    line = '4.0 4.0 2.82843 0.0 0.0 0.0 0.0 2.0 2.0'
    assert geometry.gro_box_vectors(line) == [[4.0, 0.0, 0.0], [0.0, 4.0, 0.0], [2.0, 2.0, 2.82843]]


def test_a_gro_box_line_round_trips_every_named_cell():
    for shape in ('cubic', 'dodecahedron', 'dodecahedron-hexagon', 'octahedron'):
        vectors = geometry.cell(shape, [4.0, 4.0, 4.0])['vectors']
        order = [vectors[0][0], vectors[1][1], vectors[2][2],
                 vectors[0][1], vectors[0][2], vectors[1][0], vectors[1][2], vectors[2][0], vectors[2][1]]
        read_back = geometry.gro_box_vectors(' '.join(f'{value:.5f}' for value in order))
        assert read_back == [[pytest.approx(value, abs=1e-5) for value in vector] for vector in vectors]
    rectangular = geometry.cell('rectangular', [2.0, 3.0, 4.0])['vectors']
    assert geometry.gro_box_vectors('2.0 3.0 4.0') == rectangular


def test_a_gro_box_line_with_the_wrong_number_of_values_or_a_bad_vector_is_refused():
    with pytest.raises(ValueError, match='3 or 9 values'):
        geometry.gro_box_vectors('1.0 2.0 3.0 4.0')
    with pytest.raises(ValueError, match='positive'):
        geometry.gro_box_vectors('1.0 -2.0 3.0')
    with pytest.raises(ValueError, match='nonzero'):
        geometry.gro_box_vectors('0 0 0 0 0 0 0 0 0')


def test_every_standard_cell_classifies_as_itself():
    for shape in ('rectangular', 'cubic', 'dodecahedron', 'dodecahedron-hexagon', 'octahedron'):
        vectors = geometry.cell(shape, [2.0, 3.0, 4.0] if shape == 'rectangular' else [4.0, 4.0, 4.0])['vectors']
        assert geometry.classify(vectors) == shape
        # The rounded five-decimal GRO box line still names the same shape.
        rounded = [[round(value, 5) for value in vector] for vector in vectors]
        assert geometry.classify(rounded) == shape


def test_a_skewed_cell_is_triclinic():
    assert geometry.classify([[4.0, 0.0, 0.0], [0.7, 4.0, 0.0], [0.2, 0.5, 4.0]]) == 'triclinic'


def test_the_origin_helper_puts_a_centred_cell_at_the_origin():
    for vectors in ([[2.0, 0.0, 0.0], [0.0, 3.0, 0.0], [0.0, 0.0, 4.0]],
                    geometry.cell('dodecahedron', [4.0, 4.0, 4.0])['vectors'],
                    geometry.cell('dodecahedron-hexagon', [5.0, 5.0, 5.0])['vectors']):
        origin, centre = geometry.origin_and_centre(vectors)
        assert origin == pytest.approx([-0.5 * sum(vector[axis] for vector in vectors) for axis in range(3)])
        assert centre == pytest.approx([0.0, 0.0, 0.0])
    assert geometry.origin_and_centre([[2.0, 0.0, 0.0], [0.0, 3.0, 0.0], [0.0, 0.0, 4.0]])[0] ==         pytest.approx([-1.0, -1.5, -2.0])


def test_the_minimum_image_distance_is_the_shortest_lattice_vector():
    assert geometry.minimum_image_distance([[2.0, 0.0, 0.0], [0.0, 3.0, 0.0], [0.0, 0.0, 4.0]]) ==         pytest.approx(2.0)
    for shape in ('cubic', 'dodecahedron', 'dodecahedron-hexagon', 'octahedron'):
        vectors = geometry.cell(shape, [4.0, 4.0, 4.0])['vectors']
        assert geometry.minimum_image_distance(vectors) == pytest.approx(4.0)
