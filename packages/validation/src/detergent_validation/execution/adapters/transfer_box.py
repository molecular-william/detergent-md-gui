"""The boxes and topologies for a transfer run: one solvent at a time, the text, and the arithmetic.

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
from dashboard.analysis.runs import structures

#: The single-molecule cell. The largest mapped frame among this workspace's parameterized detergents has a radius
#: under 1.3 nm, so a 6 nm cube leaves more than 1.35 nm between the molecule and its nearest periodic image -- the
#: run's own cut-off -- on every side.
BOX_EDGE_NM = 6.0
WATER = 'W'
OCTANOL = 'OCO'
SOLVENTS = ('water', 'octanol')
#: The solvent catalogue: one run simulates the one solvent it names. `placement` names the tool that builds the box,
#: and `requires_insane` is what records and requires that tool -- only water is placed by Insane; octanol is packed
#: by `gmx insert-molecules`.
SOLVENT_DEFINITIONS = {
    'water': {'id': 'water', 'label': 'Water', 'residue': WATER,
              'placement': 'insane', 'requires_insane': True},
    'octanol': {'id': 'octanol', 'label': 'Octanol', 'residue': OCTANOL,
                'placement': 'gmx insert-molecules', 'requires_insane': False},
}
OCTANOL_DENSITY_G_CM3 = 0.824
OCTANOL_MOLAR_MASS_G = 130.23
AVOGADRO = 6.02214076e23
#: The radius handed to `gmx insert-molecules` for the packing: the atoms C1, C2 and PC are not in GROMACS'
#: `vdwradii.dat`, so this value is the one that is used. A Martini bead's diameter is 0.47 nm; 0.33 leaves the soft
#: overlap that the minimization removes and keeps a 0.82 g/cm3 box packable in the attempts allowed.
PACKING_RADIUS_NM = 0.33
#: The nearest a molecule may come to its own periodic image: the transfer run's largest cut-off.
CUTOFF_NM = 1.35
#: The solute anchor: a flat-bottom sphere position restraint on the bead nearest the centroid. A decoupled
#: molecule diffuses freely; this keeps it away from the box wall so the free-energy kernel never sees its excluded
#: pairs across a periodic image. The restraint is the same at every lambda, and both runs of a pair use the same
#: anchor protocol, so it cancels from the water-to-octanol difference. The sphere allows this much drift before the
#: harmonic force acts.
ANCHOR_RADIUS_NM = 0.5
ANCHOR_FORCE_KJ_MOL_NM2 = 1000.0
#: The distance the molecule must keep from the box wall at its largest possible excursion.
ANCHOR_MARGIN_NM = 0.5


def solvent(name):
    """The catalogue entry for one solvent id, or a refusal naming the ids a run may choose."""
    key = str(name or '').strip().lower()
    if key not in SOLVENT_DEFINITIONS:
        raise ValueError(f'unknown solvent {name!r}; expected one of ' + ', '.join(SOLVENTS))
    return dict(SOLVENT_DEFINITIONS[key])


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


def virtual_atoms(text):
    """The 1-based atom indices a topology builds as virtual sites, from its `virtual_sites*` sections.

    A virtual site is not an independent particle: GROMACS recomputes its position from its parents, and a position
    restraint on one is not a restraint on the molecule. The transfer anchor therefore skips these indices.
    """
    found = set()
    for section in ('virtual_sitesn', 'virtual_sites2', 'virtual_sites3', 'virtual_sites4'):
        for _number, row in itp.rows(text, section):
            try:
                found.add(int(row[0]))
            except (IndexError, ValueError):
                continue
    return found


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


def centered_solute(text, box_edge_nm=BOX_EDGE_NM, *, cutoff_nm=CUTOFF_NM, virtual_atoms=()):
    """The mapped solute's frame, translated to the centre of a cubic box of the given edge.

    The distance from the molecule's furthest atom to its own periodic image must stay above the run's cut-off, so a
    box that is too small is refused here -- with the two numbers that decided it -- rather than simulated with the
    solute interacting with itself. The atom nearest the centroid is the anchor; the box must also leave room for
    that anchored molecule to rotate and drift inside its flat-bottom sphere without touching a wall. Atoms named in
    `virtual_atoms` (1-based) are not anchors: their positions are reconstructed from their parents.
    """
    atoms = [(atom['residue'], atom['name'], atom['position'])
             for atom in structures.read_gro_text(text, finite_box=True)]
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
    constructed = {int(index) for index in virtual_atoms}
    choices = [index for index in range(len(atoms)) if index + 1 not in constructed] or list(range(len(atoms)))
    anchor_index = min(choices, key=lambda index: radii[index])
    anchor_offset = radii[anchor_index]
    # The anchored bead can sit anchor_offset from the centroid, drift ANCHOR_RADIUS, and the far side of the
    # molecule can be another (radius + anchor_offset) away: radius + 2*anchor_offset + ANCHOR_RADIUS from centre.
    anchor_reach = radius + 2.0 * anchor_offset + ANCHOR_RADIUS_NM
    if edge / 2.0 - anchor_reach < ANCHOR_MARGIN_NM:
        raise ValueError(f'a {edge:g} nm box leaves only {edge / 2.0 - anchor_reach:.2f} nm beyond the anchored '
                         f'molecule at its furthest excursion, less than the {ANCHOR_MARGIN_NM:g} nm margin; use a '
                         f'box edge above {2 * (anchor_reach + ANCHOR_MARGIN_NM):.2f} nm')
    moved = [(residue, atom, (coordinate[0] - centroid[0] + edge / 2.0,
                              coordinate[1] - centroid[1] + edge / 2.0,
                              coordinate[2] - centroid[2] + edge / 2.0))
             for residue, atom, coordinate in atoms]
    return gro(moved, edge, title='Water-octanol transfer: solute'), {
        'atoms': len(atoms), 'box_nm': [edge, edge, edge],
        'radius_nm': radius, 'nearest_image_nm': nearest_image,
        'anchor': {'atom': anchor_index + 1, 'offset_nm': anchor_offset,
                   'geometry': 'flat-bottom-sphere', 'radius_nm': ANCHOR_RADIUS_NM,
                   'force_constant_kj_mol_nm2': ANCHOR_FORCE_KJ_MOL_NM2, 'reach_nm': anchor_reach}}


def _section_name(line):
    """The lower-case section name of a topology line, or None outside a `[ section ]` heading."""
    head = line.split(';', 1)[0].strip()
    if head.startswith('[') and head.endswith(']'):
        return head[1:-1].strip().lower()
    return None


def anchor_topology(text, atom_index, *, radius_nm=ANCHOR_RADIUS_NM,
                    force_constant_kj_mol_nm2=ANCHOR_FORCE_KJ_MOL_NM2):
    """The solute topology with a flat-bottom position restraint on one bead of its first moleculetype.

    GROMACS reads the restraint's reference positions from the `-r` coordinate file, so the stage passes the box's
    own centred frame there. The section is inserted before the next moleculetype, not merely appended, so a
    topology carrying more than one moleculetype keeps the restraint on the solute.
    """
    atom = int(atom_index)
    if atom < 1:
        raise ValueError('the anchored solute bead must be a 1-based atom index')
    lines = text.splitlines()
    start = next((index for index, line in enumerate(lines) if _section_name(line) == 'moleculetype'), None)
    if start is None:
        raise ValueError('the solute topology declares no [ moleculetype ] to anchor')
    insert = len(lines)
    for index in range(start + 1, len(lines)):
        if _section_name(lines[index]) == 'moleculetype':
            insert = index
            break
    block = ['', '[ position_restraints ]',
             f'; flat-bottom sphere anchor on solute bead {atom}: within {radius_nm:g} nm of its starting position',
             f'{atom} 2 1 {radius_nm:g} {force_constant_kj_mol_nm2:g}']
    return '\n'.join(lines[:insert] + block + lines[insert:]) + '\n'


def charges(topology_text):
    """Every `[ atoms ]` row's charge, in file order; a row without one is refused rather than read as zero.

    Preprocessor branches are evaluated with no defines, the way GROMACS reads a topology that sets none, so a
    conditional block sitting between `[ atoms ]` and the next section is not mistaken for an atom row.
    """
    found = []
    for _, fields in itp.rows(topology_text, 'atoms', defines=()):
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
