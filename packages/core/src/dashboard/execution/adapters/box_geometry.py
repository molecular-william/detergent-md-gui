"""Pure unit-cell geometry: the cell vectors a run builds, a stored GRO box line, and its classification.

This is the engine's own copy of the box arithmetic the New run preview draws. The vectors are the ones GROMACS
`editconf` writes for a named cell; a stored `.gro` box line is parsed in the format's own order into the same
three vectors, and a vector cell is named back to one of the shapes the forms offer or reported as a general
triclinic cell. Nothing here reads a run, a store or a workflow: every function is arithmetic over numbers.
"""
import math

#: The unit cells a run may write. `rectangular` is the historical cell, three independent edge lengths; the four
#: after it are the validation panel's shapes, every vector of length d and the same minimum image distance, so a run
#: gets the same cut-off room with less solvent. The values are `aabase.SHAPES`' spelling on purpose: one vocabulary
#: for a cell in both workspaces.
SHAPES = ('rectangular', 'cubic', 'dodecahedron', 'dodecahedron-hexagon', 'octahedron')

DEFAULT_SHAPE = 'rectangular'

#: How far a stored cell's vectors may sit from a named shape and still be read as that shape, relative to the cell's
#: scale (the longest vector). `.gro` box lines carry six significant figures, so this absorbs their rounding without
#: calling a genuinely sheared cell a named shape.
SHAPE_TOLERANCE = 1e-3


def cell(shape, lengths):
    """The three box vectors for a shape and the rectangular lengths it has to contain.

    A rectangular cell keeps its three independent edges. Every other shape has |a| = |b| = |c| = d, so its one
    number is the minimum image distance: `d = max(lengths)`, the smallest single edge that can hold the rectangular
    requirement the box rules derived. The vectors are the ones GROMACS `editconf` writes for `-bt dodecahedron`,
    `-bt triclinic -angles 60 60 60` and `-bt octahedron`; measured on the installed 2026.3 build.
    """
    if shape not in SHAPES:
        raise ValueError(f'unknown box shape {shape!r}; known: {", ".join(SHAPES)}')
    try:
        values = [float(value) for value in lengths]
    except (TypeError, ValueError) as exc:
        raise ValueError('box extents must be numbers') from exc
    if len(values) != 3:
        raise ValueError('a box needs three extents')
    if any(value <= 0 for value in values):
        raise ValueError('box extents must be positive')
    if shape == DEFAULT_SHAPE:
        vectors = [[values[0], 0.0, 0.0], [0.0, values[1], 0.0], [0.0, 0.0, values[2]]]
        minimum = min(values)
    else:
        d = max(values)
        sqrt2, sqrt3 = math.sqrt(2.0), math.sqrt(3.0)
        if shape == 'cubic':
            vectors = [[d, 0.0, 0.0], [0.0, d, 0.0], [0.0, 0.0, d]]
        elif shape == 'dodecahedron':
            vectors = [[d, 0.0, 0.0], [0.0, d, 0.0], [d / 2.0, d / 2.0, d / sqrt2]]
        elif shape == 'dodecahedron-hexagon':
            vectors = [[d, 0.0, 0.0], [d / 2.0, d * sqrt3 / 2.0, 0.0],
                       [d / 2.0, d / (2.0 * sqrt3), d * math.sqrt(2.0 / 3.0)]]
        else:
            vectors = [[d, 0.0, 0.0], [d / 3.0, 2.0 * sqrt2 * d / 3.0, 0.0],
                       [-d / 3.0, sqrt2 * d / 3.0, d * math.sqrt(2.0 / 3.0)]]
        minimum = d
    return {'shape': shape,
            'vectors': [[round(float(value), 6) for value in vector] for vector in vectors],
            'lengths': [round(math.sqrt(sum(float(value) * float(value) for value in vector)), 6)
                        for vector in vectors],
            'minimum_image_nm': round(float(minimum), 6)}


def _three_vectors(vectors):
    if len(vectors) != 3 or any(len(vector) != 3 for vector in vectors):
        raise ValueError('a cell needs three 3-vectors')
    try:
        values = [[float(value) for value in vector] for vector in vectors]
    except (TypeError, ValueError) as exc:
        raise ValueError('box vectors must be numbers') from exc
    if not all(math.isfinite(value) for vector in values for value in vector):
        raise ValueError('box vectors must be finite')
    if any(math.sqrt(sum(value * value for value in vector)) <= 0 for vector in values):
        raise ValueError('box vectors must be nonzero')
    return values


def gro_box_vectors(line):
    """The three box vectors in nm from a GROMACS `.gro` box line (3 or 9 values).

    GROMACS writes either three diagonal lengths, or nine values in the order
    `v1x v2y v3z v1y v1z v2x v2z v3x v3y`. The line is accepted as text or as an already-split sequence.
    """
    if isinstance(line, str):
        fields = line.split()
    else:
        fields = list(line)
    try:
        values = [float(value) for value in fields]
    except (TypeError, ValueError) as exc:
        raise ValueError('box line must hold numbers') from exc
    if len(values) not in (3, 9):
        raise ValueError(f'a box line needs 3 or 9 values, not {len(values)}')
    if not all(math.isfinite(value) for value in values):
        raise ValueError('box vectors must be finite')
    if len(values) == 3:
        if any(value <= 0 for value in values):
            raise ValueError('box vectors must be positive')
        return [[values[0], 0.0, 0.0], [0.0, values[1], 0.0], [0.0, 0.0, values[2]]]
    v1x, v2y, v3z, v1y, v1z, v2x, v2z, v3x, v3y = values
    vectors = [[v1x, v1y, v1z], [v2x, v2y, v2z], [v3x, v3y, v3z]]
    return _three_vectors(vectors)


def classify(vectors, *, tolerance=SHAPE_TOLERANCE):
    """Name a vector cell, or answer `triclinic` when it matches no shape the forms offer.

    A cubic cell is the rectangular cell with equal edges; both have axis-aligned vectors. The three tilted shapes
    are matched against the vectors `cell` builds at the cell's own scale. The tolerance is relative to the longest
    vector, so the same rounding allowance works at any edge.
    """
    values = _three_vectors(vectors)
    lengths = [math.sqrt(sum(value * value for value in vector)) for vector in values]
    scale = max(lengths)
    limit = tolerance * scale
    rectangular = all(abs(values[first][second]) <= limit
                      for first in range(3) for second in range(3) if first != second)
    if rectangular:
        return 'cubic' if max(lengths) - min(lengths) <= limit else 'rectangular'
    d = sum(lengths) / 3.0
    for shape in ('dodecahedron', 'dodecahedron-hexagon', 'octahedron'):
        canonical = cell(shape, [d, d, d])['vectors']
        if all(abs(values[first][second] - canonical[first][second]) <= limit
               for first in range(3) for second in range(3)):
            return shape
    return 'triclinic'


def minimum_image_distance(vectors):
    """The shortest distance between a point and one of its periodic images for these box vectors.

    For the rectangular and the four named shapes this is the cell's own minimum image distance d. For a general
    cell it is the shortest nonzero lattice vector.
    """
    values = _three_vectors(vectors)
    # ponytail: the shortest lattice vector is searched in integer combinations [-3, 3]; boxes GROMACS writes are
    # near-reduced, an arbitrarily sheared cell would need lattice reduction.
    best = None
    for first in range(-3, 4):
        for second in range(-3, 4):
            for third in range(-3, 4):
                if first == second == third == 0:
                    continue
                vector = [first * values[0][axis] + second * values[1][axis] + third * values[2][axis]
                          for axis in range(3)]
                distance = math.sqrt(sum(value * value for value in vector))
                if best is None or distance < best:
                    best = distance
    return best


def origin_and_centre(vectors):
    """The corner and the centre of a cell translated so its centre sits on the origin.

    Returns `(origin, centre)`: the cell's origin corner is `-0.5 * (v1 + v2 + v3)`, and the centre it was centred
    on is the origin. A caller centring a molecule and drawing the cell either side of it uses the same corner.
    """
    values = _three_vectors(vectors)
    origin = [-0.5 * sum(values[index][axis] for index in range(3)) for axis in range(3)]
    centre = [origin[axis] + 0.5 * sum(values[index][axis] for index in range(3)) for axis in range(3)]
    return origin, [0.0 if abs(value) < 1e-12 else value for value in centre]
