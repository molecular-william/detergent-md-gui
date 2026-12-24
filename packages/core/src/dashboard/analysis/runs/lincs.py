"""LINCS warnings a run's stage log recorded, and the frame GROMACS wrote beside it.

GROMACS names the constrained atoms in every ``LINCS WARNING`` block and, for the severe ones, writes
``step<step>b.pdb`` (initial coordinates) and ``step<step>c.pdb`` (coordinates after constraining) next to the stage's
log. The warning's atom numbers are 1-based system indices and are the PDB serials of those files, so one reader maps
the warning to residue/bead names and measures the neighbourhood the reader has to look at.

An osmotic stage writes its frames in the condition directory that ran the MD, not beside the series log. The reader
finds candidate pairs there; a lone candidate is used, and when conditions share a step the warning's own recorded
bond lengths choose the matching frame. A tie reports no frame rather than guessing.

This is a diagnostic reader, not a producer: it touches no file, starts no tool, and never invents a frame. A warning
whose step has no written pair keeps its exact bond table and reports no coordinates.
"""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

WARNING = re.compile(r'^Step\s+(\d+),\s+time\s+([\d.eE+-]+)\s+\(ps\)\s+LINCS WARNING\s*$', re.M)
MAX_PAIR = re.compile(r'max\s+([\d.eE+-]+)\s+\(between atoms\s+(\d+)\s+and\s+(\d+)\)')
BOND_ROW = re.compile(r'^\s*(\d+)\s+(\d+)\s+([\d.]+)\s+([\d.eE+-]+)\s+([\d.eE+-]+)\s+([\d.]+)\s*$', re.M)
FATAL = re.compile(r'Too many LINCS warnings\s*\((\d+)\)')
CRYST1 = re.compile(r'^CRYST1\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)')

#: Residues a neighbour is reported as solvent for. GROMACS writes the whole system into the warning frame; water and
#: ions are context, not the thing a reader is looking for, so they get their own row kind rather than being called a
#: short nonbonded contact.
SOLVENT_RESIDUES = {'W', 'SW', 'PW', 'SOL', 'HOH', 'TIP3', 'NA', 'CL', 'ION', 'K', 'CA', 'MG'}
#: The neighbourhood the card reports, in nm: enough to see the ring of beads around the failure without turning the
#: table into the whole box. The short-contact mark is deliberately below a bead radius: it names a clash, not a bond.
NEIGHBOUR_CUTOFF_NM = 0.5
SHORT_CONTACT_NM = 0.25
NEIGHBOUR_LIMIT = 30
#: PDB coordinates are written to 0.001 A, so a listed bond length can differ from its printed warning value by
#: rounding; this tolerance is well below a bead radius and large enough to absorb that rounding.
FRAME_LENGTH_TOLERANCE_NM = 0.001


class Frame(dict):
    """Atoms by serial, with the minimum-image box the PDB states in nm, when it states one."""

    box_vectors_nm = None


def warnings_from_log(text: str) -> list[dict]:
    """Every ``LINCS WARNING`` block in one stage log, in the order mdrun wrote them.

    A block is the text between one warning header and the next. Only the block's own numbers are read: the step and
    time from the header, the maximum relative constraint deviation and its atom pair, and the table of bonds that
    rotated more than the profile's warning angle. Repeated rows are collapsed -- mdrun repeats a bond line while the
    system is already exploding, and one row per constrained bond is what a reader can use.
    """
    matches = list(WARNING.finditer(text))
    warnings = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        block = text[match.end():end]
        pair = MAX_PAIR.search(block)
        bonds, seen = [], set()
        for a, b, angle, previous, current, constraint in BOND_ROW.findall(block):
            key = (int(a), int(b))
            if key in seen:
                continue
            seen.add(key)
            bonds.append({'a': int(a), 'b': int(b), 'angle_deg': float(angle),
                          'previous_nm': float(previous), 'current_nm': float(current),
                          'constraint_nm': float(constraint)})
        warnings.append({
            'step': int(match.group(1)),
            'time_ps': float(match.group(2)),
            'max_deviation': float(pair.group(1)) if pair else None,
            'atoms': [int(pair.group(2)), int(pair.group(3))] if pair else [],
            'bonds': bonds,
        })
    return warnings


def fatal_warnings(text: str) -> int | None:
    """The count mdrun reported when it stopped, when this log is the one that stopped it."""
    match = FATAL.search(text)
    return int(match.group(1)) if match else None


def _box_vectors(lengths, angles):
    """The three row vectors of a general triclinic cell, or None when the dimensions are unusable."""
    a, b, c = (float(value) for value in lengths[:3])
    alpha, beta, gamma = (np.deg2rad(float(value)) for value in angles[:3])
    if not all(np.isfinite(value) for value in (a, b, c, alpha, beta, gamma)) or min(a, b, c) <= 0:
        return None
    sin_gamma = np.sin(gamma)
    if abs(sin_gamma) < 1e-12:
        return None
    c_x = c * np.cos(beta)
    c_y = c * (np.cos(alpha) - np.cos(beta) * np.cos(gamma)) / sin_gamma
    c_z_squared = c * c - c_x * c_x - c_y * c_y
    if c_z_squared <= 0:
        return None
    return np.array([[a, 0.0, 0.0],
                     [b * np.cos(gamma), b * sin_gamma, 0.0],
                     [c_x, c_y, np.sqrt(c_z_squared)]], dtype=float)


def _minimum_image(delta, box_vectors):
    """Fold a displacement to its shortest periodic image in the frame's own box."""
    if box_vectors is None:
        return delta
    delta = np.asarray(delta, dtype=float)
    fractional = np.linalg.solve(np.asarray(box_vectors, dtype=float).T, delta.T).T
    fractional -= np.round(fractional)
    return fractional @ box_vectors


def read_pdb(path) -> Frame:
    """The atoms of a warning frame by their serial, with the residue and bead name each record states.

    The serial is the identity the log's atom numbers use, so nothing here depends on the order of a second file. A
    malformed record is skipped rather than aborting the diagnostic: the rest of the frame is still readable. A
    `CRYST1` record contributes the cell used for minimum-image distances, so a molecule split by the periodic
    boundary is measured in the geometry GROMACS constrained, not across the box.
    """
    atoms = Frame()
    for line in Path(path).read_text(errors='replace').splitlines():
        if line.startswith('CRYST1') and atoms.box_vectors_nm is None:
            values = CRYST1.match(line)
            if values is not None:
                try:
                    lengths = [float(value) / 10.0 for value in values.groups()[:3]]
                    angles = values.groups()[3:]
                    atoms.box_vectors_nm = _box_vectors(lengths, angles)
                except ValueError:
                    pass
            continue
        if not line.startswith(('ATOM  ', 'HETATM')):
            continue
        try:
            serial = int(line[6:11])
            position = [float(line[30:38]) / 10.0, float(line[38:46]) / 10.0, float(line[46:54]) / 10.0]
        except ValueError:
            continue
        atoms[serial] = {'serial': serial, 'name': line[12:16].strip(), 'residue': line[17:20].strip(),
                         'residue_id': line[22:26].strip(), 'position_nm': position}
    return atoms


def _frames_in(directory, step: int) -> dict:
    """The written initial/constrained frame paths inside one directory, when GROMACS wrote them."""
    found = {}
    for suffix, key in (('b', 'initial'), ('c', 'constrained')):
        path = Path(directory) / f'step{step}{suffix}.pdb'
        if path.is_file() and not path.is_symlink():
            found[key] = path
    return found


def _matches_bonds(atoms: dict, bonds, length_key: str) -> bool:
    """Whether a frame's listed bonded distances are the lengths the warning recorded."""
    box_vectors = getattr(atoms, 'box_vectors_nm', None)
    for bond in bonds:
        left, right = atoms.get(bond['a']), atoms.get(bond['b'])
        if left is None or right is None:
            return False
        delta = _minimum_image(np.asarray(left['position_nm']) - np.asarray(right['position_nm']), box_vectors)
        distance = float(np.linalg.norm(delta))
        if abs(distance - bond[length_key]) > FRAME_LENGTH_TOLERANCE_NM:
            return False
    return True


def frames_for(stage_directory, step: int, *, bonds=()) -> dict:
    """The written initial/constrained frame paths for one warning step, when GROMACS wrote them.

    A stage directory's own pair wins. For an osmotic stage whose frames live in ``conditions/<condition>/``, one
    candidate is used as written, including an exploded frame whose printed geometry no longer matches the warning.
    Several candidates are separated by the warning's bond table; without a match that identifies one condition, no
    frame is reported.
    """
    if stage_directory is None:
        return {}
    directory = Path(stage_directory)
    found = _frames_in(directory, step)
    if found:
        return found
    conditions = directory / 'conditions'
    if conditions.is_symlink() or not conditions.is_dir():
        return {}
    candidates = []
    for condition in sorted(conditions.iterdir()):
        if condition.is_symlink() or not condition.is_dir():
            continue
        frames = _frames_in(condition, step)
        if frames:
            candidates.append(frames)
    if not candidates:
        return {}
    if len(candidates) == 1:
        return candidates[0]
    if not bonds:
        return {}
    matches = []
    for frames in candidates:
        source_key = 'initial' if 'initial' in frames else 'constrained'
        length_key = 'previous_nm' if source_key == 'initial' else 'current_nm'
        try:
            atoms = read_pdb(frames[source_key])
        except OSError:
            continue
        if _matches_bonds(atoms, bonds, length_key):
            matches.append(frames)
    return matches[0] if len(matches) == 1 else {}


def identities(atoms: dict, serials) -> dict:
    """The named atoms a warning references, keyed by serial, from the frame that was read."""
    named = {}
    for serial in serials:
        atom = atoms.get(int(serial))
        if atom:
            named[int(serial)] = {'serial': atom['serial'], 'name': atom['name'],
                                  'residue': atom['residue'], 'residue_id': atom['residue_id']}
    return named


def _kind(pair, bonds, other, atoms) -> str:
    if frozenset(pair) in bonds:
        return 'bonded'
    residue = atoms.get(other, {}).get('residue', '').upper()
    return 'solvent' if residue in SOLVENT_RESIDUES else 'nonbonded'


def neighbours(atoms: dict, pair, bonds, *, cutoff_nm: float = NEIGHBOUR_CUTOFF_NM,
               short_nm: float = SHORT_CONTACT_NM, limit: int = NEIGHBOUR_LIMIT) -> list[dict]:
    """The nearest atoms to the warning's max-deviation pair, with the kind of contact each one is.

    Distances are measured in the initial frame when the caller hands it: the constrained frame is already the
    explosion, so a saturated distance there says nothing about the geometry that failed. A bonded pair is shown
    because its constraint length is what the warning is about; a nonbonded pair below ``short_nm`` is the mark a
    reader should look at first. The limit keeps the table readable; the caller can lower the cutoff rather than
    printing the box.
    """
    if not atoms or len(pair) < 1:
        return []
    serials = sorted(atoms)
    xyz = np.asarray([atoms[serial]['position_nm'] for serial in serials], dtype=float)
    box_vectors = getattr(atoms, 'box_vectors_nm', None)
    seeds = [int(serial) for serial in pair if int(serial) in atoms]
    bond_pairs = {frozenset((row['a'], row['b'])) for row in bonds}
    found, seen = [], set()
    for seed in seeds:
        delta = xyz - np.asarray(atoms[seed]['position_nm'], dtype=float)
        distances = np.linalg.norm(_minimum_image(delta, box_vectors), axis=1)
        for index, serial in enumerate(serials):
            other = int(serial)
            if other == seed:
                continue
            contact = frozenset((seed, other))
            if contact in seen:
                continue
            distance = float(distances[index])
            if distance >= cutoff_nm:
                continue
            seen.add(contact)
            kind = _kind((seed, other), bond_pairs, other, atoms)
            found.append({
                'atom': seed, 'other': other, 'distance_nm': round(distance, 4), 'kind': kind,
                'short': kind == 'nonbonded' and distance < short_nm,
            })
    found.sort(key=lambda row: (row['distance_nm'], row['atom'], row['other']))
    return found[:limit]
