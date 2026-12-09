"""The boxes and topologies for a water-to-octanol transfer run: the text, and the arithmetic.

Every function here is text or a number. The tools that place molecules -- Insane for water, `gmx insert-molecules`
for octanol -- run from the stage script, so a box can be planned and tested without a device and the run records
what it asked for before anything executes.

Two facts decide the arithmetic, and both are read rather than recalled:

* **The octanol conformer is the installed solvent model's own.** Its three beads, bond lengths and angle come from
  `martini_v3.0.0_solvents_v1.itp`, so a changed solvent file changes the conformer rather than leaving a stale copy.
* **The octanol count is a density, not a guess.** 1-octanol at 300 K is 0.824 g/cm3 and its molar mass is
  130.23 g/mol, so the number of molecules a box holds follows from the volume. NpT then relaxes whatever the
  packing left imperfect; the count is recorded so the achieved density can be checked afterwards.
"""
from __future__ import annotations

import math

from dashboard import itp

#: The single-molecule cell. The largest mapped frame among this workspace's parameterized detergents has a radius
#: under 1.3 nm, so a 6 nm cube leaves more than 1.35 nm between the molecule and its nearest periodic image -- the
#: run's own cut-off -- on every side.
BOX_EDGE_NM = 6.0
WATER = 'W'
OCTANOL = 'OCO'
SOLVENTS = ('water', 'octanol')
OCTANOL_DENSITY_G_CM3 = 0.824
OCTANOL_MOLAR_MASS_G = 130.23
AVOGADRO = 6.02214076e23
#: The radius handed to `gmx insert-molecules` for the packing: the atoms C1, C2 and PC are not in GROMACS'
#: `vdwradii.dat`, so this value is the one that is used. A Martini bead's diameter is 0.47 nm; 0.33 leaves the soft
#: overlap that the minimization removes and keeps a 0.82 g/cm3 box packable in the attempts allowed.
PACKING_RADIUS_NM = 0.33
#: The nearest a molecule may come to its own periodic image: the transfer run's largest cut-off.
CUTOFF_NM = 1.35


def moleculetype(text, name):
    """One `[ moleculetype ]` block of a topology: its name and the sections it owns, in file order.

    A block ends at the next `[ moleculetype ]`, so a solvent file holding dozens of models returns the one asked
    for and nothing of its neighbours.
    """
    block = None
    for section, rows in itp.sections(text):
        if section == 'moleculetype':
            if block is not None:
                if block['name'] == name:
                    return block
                block = None
            if not rows:
                continue
            fields = rows[0][1].split()
            block = {'name': fields[0], 'rows': {}}
        elif block is not None and rows:
            block['rows'].setdefault(section, []).extend((number, line.split()) for number, line in rows)
    if block is not None and block['name'] == name:
        return block
    raise ValueError(f'the topology holds no [ moleculetype ] named {name!r}')


def first_moleculetype(text):
    """The name of the first `[ moleculetype ]` a topology declares -- the solute, in a revision's file."""
    for section, rows in itp.sections(text):
        if section == 'moleculetype' and rows:
            return rows[0][1].split()[0]
    raise ValueError('the topology declares no [ moleculetype ]')


def _solvent_rows(block, section):
    return [fields for _, fields in block['rows'].get(section) or ()]


def octanol(text, name=OCTANOL):
    """The octanol model as one conformer: its atoms and coordinates built from its own bond lengths and angle.

    The model is a chain: atom 1 to atom 2 at the itp's first bond length, atom 3 at the second, with the itp's
    angle at atom 2. The conformer lies in the xy plane at z = 0; `insert-molecules` rotates every copy at random.
    """
    block = moleculetype(text, name)
    atoms = _solvent_rows(block, 'atoms')
    if len(atoms) != 3 or not all(len(row) >= 7 for row in atoms):
        raise ValueError(f'the {name} model is not the three-bead chain this conformer builds from')
    bonds = {(int(row[0]), int(row[1])): row for row in _solvent_rows(block, 'bonds') if len(row) >= 4}
    first = bonds.get((1, 2)) or bonds.get((2, 1))
    second = bonds.get((2, 3)) or bonds.get((3, 2))
    angle = next((row for row in _solvent_rows(block, 'angles') if len(row) >= 5 and
                  [int(row[0]), int(row[1]), int(row[2])] == [1, 2, 3]), None)
    if first is None or second is None or angle is None:
        raise ValueError(f'the {name} model has no 1-2-3 bond, bond, angle chain to build a conformer from')
    if first[2] != '1' or second[2] != '1' or angle[3] != '2':
        raise ValueError(f'the {name} model states a bond or angle function this builder does not read')
    length_one, length_two = float(first[3]), float(second[3])
    # The angle is the interior one at atom 2, between 1->2 and 2->3. With atom 1 on the -x side of atom 2, the
    # direction of 2->3 makes (180 - angle) with +x.
    turn = math.radians(180.0 - float(angle[4]))
    coordinates = [(0.0, 0.0, 0.0),
                   (length_one, 0.0, 0.0),
                   (length_one + length_two * math.cos(turn), length_two * math.sin(turn), 0.0)]
    return {
        'residue': str(atoms[0][3]),
        'atoms': [{'name': row[4], 'type': row[1], 'charge': float(row[6])} for row in atoms],
        'coordinates': coordinates,
        'packing_radius_nm': PACKING_RADIUS_NM,
    }


def gro(entries, box_edge_nm, title='Water-octanol transfer'):
    """A `.gro` file: `entries` are `(residue, atom_name, (x, y, z))`, all in one residue index.

    Coordinates are written in the fixed-column form GROMACS reads (5-5-5-5 then three 8.3 fields).
    """
    lines = [title, f'{len(entries):5d}']
    for index, (residue, atom, (x, y, z)) in enumerate(entries, start=1):
        lines.append(f'{1:5d}{str(residue)[:5]:<5}{str(atom)[:5]:>5}{index:5d}'
                     f'{x:8.3f}{y:8.3f}{z:8.3f}')
    edge = float(box_edge_nm)
    lines.append(f'{edge:10.5f}{edge:10.5f}{edge:10.5f}')
    return '\n'.join(lines) + '\n'


def read_gro(text):
    """A `.gro` file's atoms and box: `([(residue, atom, (x, y, z))], (x, y, z))`.

    Only the fixed-column layout GROMACS writes is read, which is the layout `gro` above writes.
    """
    lines = text.splitlines()
    if len(lines) < 3:
        raise ValueError('a .gro file needs a title, an atom count and a box line')
    try:
        count = int(lines[1].strip())
    except ValueError as exc:
        raise ValueError(f'a .gro file\'s second line is its atom count, not {lines[1]!r}') from exc
    if len(lines) != count + 3:
        raise ValueError(f'the .gro file says {count} atoms but holds {len(lines) - 3} lines of them')
    atoms = []
    for line in lines[2:2 + count]:
        atoms.append((line[5:10].strip(), line[10:15].strip(),
                      (float(line[20:28]), float(line[28:36]), float(line[36:44]))))
    box = tuple(float(value) for value in lines[-1].split())
    if len(box) not in (3, 9):
        raise ValueError(f'a .gro box line holds three or nine numbers, not {lines[-1]!r}')
    return atoms, box[:3]


def centered_solute(text, box_edge_nm=BOX_EDGE_NM, *, cutoff_nm=CUTOFF_NM):
    """The mapped solute's frame, translated to the centre of a cubic box of the given edge.

    The distance from the molecule's furthest atom to its own periodic image must stay above the run's cut-off, so a
    box that is too small is refused here -- with the two numbers that decided it -- rather than simulated with the
    solute interacting with itself.
    """
    atoms, _ = read_gro(text)
    if not atoms:
        raise ValueError('the mapped solute holds no atoms')
    edge = float(box_edge_nm)
    if edge <= 0:
        raise ValueError('the box edge must be positive')
    centroid = [sum(coordinate[axis] for _, _, coordinate in atoms) / len(atoms) for axis in range(3)]
    radii = [math.dist(coordinate, centroid) for _, _, coordinate in atoms]
    radius = max(radii)
    nearest_image = edge / 2.0 - radius
    if nearest_image < float(cutoff_nm):
        raise ValueError(f'a {edge:g} nm box leaves {nearest_image:.2f} nm between this molecule and its own '
                         f'periodic image, less than the {cutoff_nm:g} nm cut-off; use a box edge above '
                         f'{2 * (radius + cutoff_nm):.2f} nm')
    moved = [(residue, atom, (coordinate[0] - centroid[0] + edge / 2.0,
                              coordinate[1] - centroid[1] + edge / 2.0,
                              coordinate[2] - centroid[2] + edge / 2.0))
             for residue, atom, coordinate in atoms]
    return gro(moved, edge, title='Water-octanol transfer: solute'), {
        'atoms': len(atoms), 'box_nm': [edge, edge, edge],
        'radius_nm': radius, 'nearest_image_nm': nearest_image}


def charges(topology_text):
    """Every `[ atoms ]` row's charge, in file order; a row without one is refused rather than read as zero."""
    found = []
    for _, fields in itp.rows(topology_text, 'atoms'):
        if len(fields) < 7:
            raise ValueError('an [ atoms ] row does not carry a charge column')
        found.append(float(fields[6]))
    return found


def charge(topology_text):
    """The solute's total charge, from its own `[ atoms ]` rows.

    A charged model is refused by the run type: the protocol decouples one molecule in a neutral box, and a charged
    one needs a counterion and a finite-size correction the method does not carry.
    """
    return sum(charges(topology_text))


def octanol_molecules(box_edge_nm, density=OCTANOL_DENSITY_G_CM3, molar_mass=OCTANOL_MOLAR_MASS_G):
    """How many octanol molecules a cubic box of the given edge holds at a liquid density.

    The arithmetic is in nanometres: 1 g/cm3 is 1e-21 g/nm3, so molecules = density * V * N_A / M.
    """
    volume_nm3 = float(box_edge_nm) ** 3
    if volume_nm3 <= 0:
        raise ValueError('the box edge must be positive')
    grams = float(density) * volume_nm3 * 1e-21
    return int(round(grams * AVOGADRO / float(molar_mass)))


def achieved_density(box_edge_nm, molecules, molar_mass=OCTANOL_MOLAR_MASS_G):
    """The density a box holds at a molecule count, in g/cm3 -- what the run reports beside the requested 0.824."""
    volume_cm3 = (float(box_edge_nm) ** 3) * 1e-21
    return float(molecules) * float(molar_mass) / AVOGADRO / volume_cm3


def add_solvent(topology_text, name, count):
    """Set one solvent's row in a topology's `[ molecules ]`, keeping everything else as it was."""
    if int(count) <= 0:
        raise ValueError(f'a solvent needs a positive molecule count, not {count!r}')
    lines = str(topology_text).splitlines()
    try:
        start = next(index for index, line in enumerate(lines) if line.strip().startswith('[ molecules ]'))
    except StopIteration:
        raise ValueError('the topology has no [ molecules ] section') from None
    kept = [line for line in lines[start + 1:]
            if (line.split(';', 1)[0].split() or [''])[0] != name]
    return '\n'.join(lines[:start + 1] + kept + [f'{name:<10} {int(count):7d}']) + '\n'
