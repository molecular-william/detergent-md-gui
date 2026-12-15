"""A derived frame-model sterol draft.

The published M3 cholesterol model is not four-to-one: four massive beads, and five particles placed by
GROMACS' "3out" formula from three of them. Its atom-to-bead partition is not installed as data, so this
module derives one for the molecule at hand and says so in the candidate's limitations.

Derivation, in order:
  1. the tetracyclic carbocyclic fused-ring core (the steroid skeleton), with its terminal methyl/hydroxyl
     substituents, is split into connected groups of at most four heavy atoms;
  2. four groups become the massive beads; the three of them whose centres form the largest triangle are
     the frame parents;
  3. every other core group becomes a virtual site, and its three 3out coefficients are solved from the
     site group's centre and the frame, so the site reproduces that group's centre exactly in this
     conformation.

The gate refuses a draft when the core is absent, when four massive groups cannot be connected through
direct AA bonds, when the frame triangle is degenerate, or when a fitted coefficient is implausible. A
draft that passes is still a geometric derivation, not the published model: a CG run is its first test.
"""
import itertools

from ..sugars import coords as sugar_coords
from ..sugars import recognition
from ..sugars.coords import connected_chunks, graph

#: The frame is refused below this triangle area of its three parent centres (nm^2): a nearly collinear
#: frame makes the 3out coefficients unstable.
MIN_FRAME_AREA_NM2 = 0.01
#: Plausibility bounds on a fitted in-plane (a, b) and out-of-plane (c, nm^-1) coefficient. The published
#: cholesterol sites sit around |a|,|b| < 1.1 and |c| < 1.0; these are deliberately loose.
MAX_IN_PLANE = 6.0
MAX_OUT_OF_PLANE = 20.0


def _bond_ends(bond):
    if isinstance(bond, dict):
        return int(bond['a']), int(bond['b'])
    return int(bond[0]), int(bond[1])


def _centre(atoms, group):
    points = [atoms[atom]['xyz'] for atom in group]
    return [sum(point[axis] for point in points) / len(points) for axis in range(3)]


def _distance(point):
    return sum(value * value for value in point) ** 0.5


def _cross(first, second):
    return [first[1] * second[2] - first[2] * second[1],
            first[2] * second[0] - first[0] * second[2],
            first[0] * second[1] - first[1] * second[0]]


def _solve(columns, target):
    """Solve the 3x3 system whose columns are `columns` for x, or None when it is degenerate."""
    matrix = [[columns[column][row] for column in range(3)] for row in range(3)]
    determinant = (matrix[0][0] * (matrix[1][1] * matrix[2][2] - matrix[1][2] * matrix[2][1])
                   - matrix[0][1] * (matrix[1][0] * matrix[2][2] - matrix[1][2] * matrix[2][0])
                   + matrix[0][2] * (matrix[1][0] * matrix[2][1] - matrix[1][1] * matrix[2][0]))
    if abs(determinant) < 1e-12:
        return None
    # Cramer's rule.
    solution = []
    for column in range(3):
        replaced = [row[:] for row in matrix]
        for row in range(3):
            replaced[row][column] = target[row]
        value = (replaced[0][0] * (replaced[1][1] * replaced[2][2] - replaced[1][2] * replaced[2][1])
                 - replaced[0][1] * (replaced[1][0] * replaced[2][2] - replaced[1][2] * replaced[2][0])
                 + replaced[0][2] * (replaced[1][0] * replaced[2][1] - replaced[1][1] * replaced[2][0]))
        solution.append(value / determinant)
    return solution


def _core(atoms, adjacency, structure):
    """The steroid core's connected groups, or None when the molecule has no tetracyclic carbocycle."""
    rings = [ring for ring in recognition.identify_rings(structure) if ring.get('oxygen') is None]
    components = []
    for ring in rings:
        merged = [ring]
        for component in [item for item in components if any(ring['atoms'] & other['atoms'] for other in item)]:
            merged += component
            components.remove(component)
        components.append(merged)
    components.sort(key=len, reverse=True)
    if not components or len(components[0]) < 4:
        return None
    ring_atoms = set().union(*[ring['atoms'] for ring in components[0]])
    terminal = set()
    for atom in sorted(ring_atoms):
        for neighbour in adjacency[atom]:
            if neighbour not in ring_atoms and not (adjacency[neighbour] - {atom}):
                terminal.add(neighbour)
    core = ring_atoms | terminal
    return connected_chunks(adjacency, core)


def _group_adjacency(groups, adjacency):
    edges = set()
    for first, second in itertools.combinations(range(len(groups)), 2):
        if any(adjacency[atom] & set(groups[second]) for atom in groups[first]):
            edges.add((first, second))
    return edges


def _triangle_area(points):
    return 0.5 * _distance(_cross(
        [points[1][axis] - points[0][axis] for axis in range(3)],
        [points[2][axis] - points[0][axis] for axis in range(3)]))


def _frame(groups, atoms, adjacency):
    """The best four massive groups with a fitted frame, searched over the connected group sets.

    The published frame is a bonded triangle of three parents plus a fourth massive bead. Which four of
    this molecule's groups play those parts is decided by geometry and connectivity: any four groups are
    tried, the three with the largest triangle are the parents, the remaining groups become sites whose
    coefficients are solved, and the set is refused when the frame is degenerate or a coefficient is
    implausible. Physical connectivity is checked when the candidate is assembled.
    """
    centres = [_centre(atoms, group) for group in groups]
    candidates = []
    for subset in itertools.combinations(range(len(groups)), 4):
        best = None
        for triple in itertools.combinations(subset, 3):
            area = _triangle_area([centres[index] for index in triple])
            if best is None or area > best[0]:
                best = (area, triple)
        if best is None or best[0] < MIN_FRAME_AREA_NM2:
            continue
        area, parents = best
        massive = list(parents) + [index for index in subset if index not in parents]
        extra = massive[-1]
        # The fourth massive bead is bonded to the frame through a direct AA bond when one exists, so
        # prefer a fourth group adjacent to a parent; otherwise the frame edges added below keep the
        # physical graph connected.
        neighbours = _group_adjacency(groups, adjacency)
        if not any(tuple(sorted((extra, parent))) in neighbours for parent in parents):
            continue
        origin, second, third = [centres[index] for index in parents]
        first_column = [second[axis] - origin[axis] for axis in range(3)]
        second_column = [third[axis] - origin[axis] for axis in range(3)]
        third_column = _cross(first_column, second_column)
        fitted = {}
        for index in range(len(groups)):
            if index in massive:
                continue
            coefficients = _solve([first_column, second_column, third_column],
                                  [centres[index][axis] - origin[axis] for axis in range(3)])
            if coefficients is None:
                fitted = None
                break
            if (any(abs(value) > MAX_IN_PLANE for value in coefficients[:2])
                    or abs(coefficients[2]) > MAX_OUT_OF_PLANE):
                fitted = None
                break
            fitted[index] = coefficients
        if fitted is None:
            continue
        candidates.append((area, -len(groups), tuple(massive), tuple(parents), fitted))
    candidates.sort(reverse=True)
    return [(list(massive), list(parents), fitted)
            for _area, _weight, massive, parents, fitted in candidates]


def _type_for_group(atoms, group, *, site):
    """The M3 sterol's type vocabulary, chosen by the group's size and chemistry."""
    elements = [atoms[atom]['element'] for atom in group]
    if site and 'O' in elements:
        return 'P1', 'ROH'
    if len(group) >= 4:
        return ('SC3' if site else 'SC4'), None
    if len(group) == 3:
        return 'SC3', None
    return 'TC2', None


def _connections(beads, structure):
    owner = {atom: bead['name'] for bead in beads if not bead.get('virtual_site')
             for atom in bead.get('atoms', [])}
    edges = set()
    for bond in structure.get('bonds', []):
        first, second = _bond_ends(bond)
        if first in owner and second in owner and owner[first] != owner[second]:
            edges.add(tuple(sorted((owner[first], owner[second]))))
    return [list(edge) for edge in sorted(edges)]


def _connected(beads, edges):
    physical = {bead['name'] for bead in beads if not bead.get('virtual_site')}
    if not physical:
        return False
    seen = {sorted(physical)[0]}
    while True:
        expanded = seen | {other for edge in edges for other in edge if edge[0] in seen or edge[1] in seen}
        if expanded == seen:
            return seen == physical
        seen = expanded


def candidate(structure, name, molecule_id=None):
    """A derived frame-model draft for a steroid, or None when the molecule has no usable core."""
    atoms, adjacency = graph(structure)
    groups = _core(atoms, adjacency, structure)
    if not groups or len(groups) < 5:
        return None
    frames = _frame(groups, atoms, adjacency)
    if not frames:
        return None
    layer = sugar_coords.ring_layer(structure, name)
    assigned = set(layer['assigned']) if layer is not None else set()
    assigned |= set().union(*(set(group) for group in groups))
    remaining, notes = sugar_coords.remainder_beads(atoms, adjacency, assigned)
    names = ['R1', 'R2', 'C1', 'C2']
    for massive, parents, fitted in frames:
        site_names = {index: ('ROH' if any(atoms[atom]['element'] == 'O' for atom in groups[index])
                              else f'R{number}')
                      for number, index in enumerate(sorted(fitted), start=3)}
        beads = []
        for slot, index in enumerate(massive):
            bead_type, _ = _type_for_group(atoms, groups[index], site=False)
            size = 'S' if bead_type.startswith('S') else 'T' if bead_type.startswith('T') else 'R'
            beads.append({'name': names[slot], 'size': size, 'type': bead_type,
                          'atoms': sorted(groups[index]), 'fragment': 'derived-sterol-frame'})
        parent_names = [names[massive.index(index)] for index in parents]
        for index in sorted(fitted):
            bead_type, forced_name = _type_for_group(atoms, groups[index], site=True)
            size = 'S' if bead_type.startswith('S') else 'T' if bead_type.startswith('T') else 'R'
            beads.append({'name': forced_name or site_names[index], 'size': size, 'type': bead_type,
                          'atoms': sorted(groups[index]), 'fragment': 'derived-sterol-frame',
                          'virtual_site': {'function': 4, 'parents': parent_names,
                                           'coefficients': [float(value) for value in fitted[index]]}})
        if layer is not None:
            beads = layer['beads'] + beads
        beads += remaining
        connections = _connections(beads, structure)
        # The frame is a bonded triangle: the three parents are joined as a manual CG constraint even
        # where the AA bond graph has no direct edge, the way the published sterol model constrains its
        # three constructing particles. Real AA edges are kept once.
        for first, second in itertools.combinations(parent_names, 2):
            edge = tuple(sorted((first, second)))
            if list(edge) not in connections:
                connections.append(list(edge))
        connections.sort()
        if not _connected(beads, connections):
            continue
        limitations = [
            'Sterol frame derived geometrically from this molecule: the published M3 cholesterol atom-to-bead '
            'partition is not installed, so the massive groups and site coefficients are this derivation, not '
            'the published model.',
            'The three frame parents are joined as manual CG constraint pairs; where the AA bond graph has no '
            'direct edge this is the frame model\'s own rigidity choice, not an AA bond.',
            'The four-to-one size convention does not apply to a frame document; the sites are placed by their '
            'three coefficients and reproduce their own atoms for this AA conformation only.',
            'A CG run is the first physical validation of the derived frame; treat this as a review draft.',
        ] + notes
        return {'name': f'{molecule_id or name} derived sterol frame draft', 'beads': beads,
                'rings': [] if layer is None else layer['rings'],
                'connections': connections, 'schema_version': 3,
                'molecule_id': molecule_id or name,
                'molecule_snapshot': structure.get('snapshot') or {},
                'status': 'candidate-unvalidated', 'martini_version': '3',
                'source_structure': structure.get('source', ''),
                'algorithm': 'Derived sterol frame: four massive beads and coefficient-placed 3out sites over the '
                             'tetracyclic carbocyclic core; the rest of the molecule follows the ring layer and the '
                             'connected remainder.',
                'limitations': limitations, 'warnings': notes}
    return None
