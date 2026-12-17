"""A starting conformer for a published Martini 3 reference topology.

The published reference sets carry bead types and bonded terms, not 3D coordinates. A transfer run needs one frame
to place the molecule in each solvent box; its own minimisation and equilibration then relax it. This module builds
that frame from the topology's active terms: rigid constraints (and the bonds) are projected to their stated
lengths, angles are nudged towards their stated values, and nonbonded beads repel from one another. The final
projection makes the constraints and bonds exact to well below a .gro file's 0.001 nm precision.

Virtual sites are excluded from the geometry and placed from their parents afterwards. GROMACS reconstructs them at
runtime; the transfer anchor also never lands on one (`transfer_box.centered_solute`).
"""
from __future__ import annotations

import hashlib
import math

import numpy as np
from dashboard import itp

#: How many constraint/bond projection passes the final fix may take before giving up on a stubborn topology.
MAX_FINAL_PASSES = 5000
#: The largest constraint/bond residual we accept from the final projection, in nm (.gro stores 0.001 nm).
FINAL_TOLERANCE_NM = 1e-5
#: A pair of physical beads closer than this (not bonded and not 1-3) is pushed apart during the build.
REPULSION_NM = 0.32
#: Iterations of the angle/repulsion loop before the final exact projection.
ITERATIONS = 400
PROJECTION_PASSES = 4


def _section_rows(text):
    """Active section rows of one moleculetype, as field lists; `defines=()` means FLEXIBLE/CBT are off."""
    sections = {}
    for name, rows in itp.sections(text, defines=()):
        sections.setdefault(name, []).extend(line.split() for _number, line in rows)
    return sections


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _float(value):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def _virtual_atoms(sections):
    """0-based indices of the atoms constructed by the three virtual-site sections this project's sets use."""
    found = set()
    for name in ('virtual_sitesn', 'virtual_sites2', 'virtual_sites3', 'virtual_sites4'):
        for row in sections.get(name, ()):
            index = _int(row[0]) if row else None
            if index is not None and index >= 0:
                found.add(index - 1)
    return found


def _terms(sections, physical):
    """The projected pairs and the angle rows, restricted to physical beads and expressed in their order."""
    position = {atom: order for order, atom in enumerate(physical)}
    pairs = {}
    for name in ('constraints', 'bonds'):
        for row in sections.get(name, ()):
            if len(row) < 4 or _int(row[2]) != 1:
                continue
            first, second = _int(row[0]), _int(row[1])
            length = _float(row[3])
            if first is None or second is None or length is None:
                continue
            first, second = first - 1, second - 1
            if first not in position or second not in position or first == second:
                continue
            key = (min(position[first], position[second]), max(position[first], position[second]))
            # A constraint is the rigid term; if a pair somehow appears in both sections, it wins.
            if key not in pairs or name == 'constraints':
                pairs[key] = length
    angles = []
    for row in sections.get('angles', ()):
        if len(row) < 5:
            continue
        indexes = [_int(value) for value in row[:3]]
        angle = _float(row[4])
        if angle is None or any(index is None for index in indexes):
            continue
        atoms = [index - 1 for index in indexes]
        if any(atom not in position for atom in atoms) or len(set(atoms)) != 3:
            continue
        angles.append((position[atoms[0]], position[atoms[1]], position[atoms[2]], angle))
    return [(first, second, length) for (first, second), length in sorted(pairs.items())], angles


def _virtual_coordinates(sections, full, masses):
    """Fill every virtual site from its parents; a few passes cover a site whose parent is another site."""
    for _pass in range(4):
        for row in sections.get('virtual_sitesn', ()):
            if len(row) < 3:
                continue
            site = _int(row[0])
            parents = [_int(value) for value in row[2:]]
            if site is None or not parents or any(parent is None or parent < 1 or parent > len(full)
                                                  for parent in parents):
                continue
            weights = [masses[parent - 1] if row[1] == '2' else 1.0 for parent in parents]
            total = sum(weights)
            if total <= 0:
                weights, total = [1.0] * len(parents), float(len(parents))
            full[site - 1] = sum(weight * full[parent - 1] for weight, parent in zip(weights, parents)) / total
        for row in sections.get('virtual_sites2', ()):
            if len(row) < 5:
                continue
            site, first, second, weight = _int(row[0]), _int(row[1]), _int(row[2]), _float(row[4])
            if None in (site, first, second, weight) or not (1 <= site <= len(full)) \
                    or not (1 <= first <= len(full)) or not (1 <= second <= len(full)):
                continue
            full[site - 1] = (1.0 - weight) * full[first - 1] + weight * full[second - 1]
        for row in sections.get('virtual_sites3', ()):
            if len(row) < 6:
                continue
            site = _int(row[0])
            parents = [_int(value) for value in row[1:4]]
            if site is None or any(parent is None for parent in parents) \
                    or not all(1 <= parent <= len(full) for parent in parents):
                continue
            # The projection is a starting frame only; GROMACS recomputes the exact site from the topology.
            full[site - 1] = sum(full[parent - 1] for parent in parents) / 3.0
    return full


def build(topology_text, *, seed=None):
    """Build one starting frame for an active moleculetype and return it with its constraint residual.

    `coordinates` has one row per `[ atoms ]` row, virtual sites included, in the same order as the topology and a
    .gro file. `virtual_atoms` lists their 1-based atom indices. `residual_nm` is the largest constraint/bond
    length error left by the final projection.
    """
    sections = _section_rows(topology_text)
    atoms = sections.get('atoms', [])
    if not atoms:
        raise ValueError('the reference topology declares no [ atoms ] to place')
    virtual = _virtual_atoms(sections)
    physical = [index for index in range(len(atoms)) if index not in virtual]
    if not physical:
        raise ValueError('the reference topology holds only virtual sites')
    pairs, angles = _terms(sections, physical)
    count = len(physical)
    if seed is None:
        seed = int.from_bytes(hashlib.sha256(topology_text.encode()).digest()[:4], 'big')
    rng = np.random.default_rng(int(seed) % (2 ** 32))
    if count == 1:
        positions = np.zeros((1, 3))
    else:
        positions = rng.uniform(-0.5, 0.5, (count, 3))

    first = np.array([item[0] for item in pairs], dtype=int) if pairs else np.array([], dtype=int)
    second = np.array([item[1] for item in pairs], dtype=int) if pairs else np.array([], dtype=int)
    lengths = np.array([item[2] for item in pairs], dtype=float) if pairs else np.array([], dtype=float)
    if angles:
        ai = np.array([item[0] for item in angles], dtype=int)
        aj = np.array([item[1] for item in angles], dtype=int)
        ak = np.array([item[2] for item in angles], dtype=int)
        targets = np.deg2rad(np.array([item[3] for item in angles], dtype=float))
        target_cos = np.cos(targets)
    bounded = set()
    for a, b, _length in pairs:
        bounded.add((a, b))
        bounded.add((b, a))
    neighbours = [set() for _ in range(count)]
    for a, b in bounded:
        neighbours[a].add(b)
    close_pairs = [(a, b) for a in range(count) for b in range(a + 1, count)
                   if b not in neighbours[a] and not (neighbours[a] & neighbours[b])]
    if close_pairs:
        ni = np.array([pair[0] for pair in close_pairs], dtype=int)
        nj = np.array([pair[1] for pair in close_pairs], dtype=int)

    for _iteration in range(ITERATIONS):
        if angles:
            u = positions[ai] - positions[aj]
            v = positions[ak] - positions[aj]
            du = np.maximum(np.linalg.norm(u, axis=1), 1e-9)[:, None]
            dv = np.maximum(np.linalg.norm(v, axis=1), 1e-9)[:, None]
            un, vn = u / du, v / dv
            cosine = np.sum(un * vn, axis=1)
            error = cosine - target_cos
            du_step = (vn - cosine[:, None] * un) / du
            dv_step = (un - cosine[:, None] * vn) / dv
            gradient = np.zeros_like(positions)
            first_force, second_force = error[:, None] * du_step, error[:, None] * dv_step
            np.add.at(gradient, ai, first_force)
            np.add.at(gradient, ak, second_force)
            np.add.at(gradient, aj, -first_force - second_force)
            largest = float(np.max(np.abs(gradient))) if gradient.size else 0.0
            if largest > 0:
                positions -= 0.002 * gradient / max(1.0, largest)
        if close_pairs:
            difference = positions[ni] - positions[nj]
            distance = np.linalg.norm(difference, axis=1)
            close = distance < REPULSION_NM
            if close.any():
                coefficient = np.where(close, (REPULSION_NM - distance) / np.maximum(distance, 1e-9), 0.0)[:, None]
                push = coefficient * difference
                np.add.at(positions, ni, -0.5 * push)
                np.add.at(positions, nj, 0.5 * push)
        for _pass in range(PROJECTION_PASSES):
            if not pairs:
                break
            vector = positions[first] - positions[second]
            distance = np.maximum(np.linalg.norm(vector, axis=1), 1e-9)
            correction = 0.5 * ((distance - lengths) / distance)[:, None] * vector
            np.add.at(positions, first, -correction)
            np.add.at(positions, second, correction)
        positions -= positions.mean(axis=0)

    if pairs:
        for _pass in range(MAX_FINAL_PASSES):
            vector = positions[first] - positions[second]
            distance = np.maximum(np.linalg.norm(vector, axis=1), 1e-9)
            error = float(np.max(np.abs(distance - lengths)))
            if error < FINAL_TOLERANCE_NM:
                break
            correction = 0.5 * ((distance - lengths) / distance)[:, None] * vector
            np.add.at(positions, first, -correction)
            np.add.at(positions, second, correction)
    residual = 0.0
    if pairs:
        residual = float(np.max(np.abs(np.linalg.norm(positions[first] - positions[second], axis=1) - lengths)))
    full = np.zeros((len(atoms), 3))
    full[physical] = positions
    masses = []
    for row in atoms:
        mass = _float(row[7]) if len(row) > 7 else None
        masses.append(mass if mass is not None and mass > 0 else 1.0)
    full = _virtual_coordinates(sections, full, masses)
    return {'coordinates': full.tolist(), 'residual_nm': residual,
            'virtual_atoms': sorted(index + 1 for index in virtual)}
