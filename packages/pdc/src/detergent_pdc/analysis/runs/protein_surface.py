"""The protein's coarse-grained surface and the two detergent molecules that stay nearest it.

Two measurements join `pdc-structure`'s one bounded sample here, and neither re-reads a trajectory:

- the protein's solvent-accessible area, split into hydrophilic and hydrophobic beads, with the detergent beads of the
  same complex as occluders;
- the two detergent molecules whose head-group centre of mass stays closest to the protein's centre of mass, and the
  per-frame positions that the spatial figure draws.

The surface is a **bead** surface. Each Martini 3 bead is one sphere whose radius is its size class (`R` 0.264,
`S` 0.230, `T` 0.191 nm), the same table the repository's CG SASA convention uses, and the probe is 0.191 nm.
Hydrophilic means the bead type's base is charged (`Q`) or polar (`P`); hydrophobic means nonpolar (`N`) or apolar
(`C`). That is not an all-atom surface and is never comparable with one; the producer's record says so beside the
number.

What lives here is the arithmetic and the selection, not the trajectory reader or the figure style: the caller hands
assembled positions in nanometres, and the functions are pure numpy apart from the one Shrake-Rupley call, which is the
tested implementation in `encapsulation`.
"""
from __future__ import annotations

import numpy as np
from detergent_pdc.analysis.runs import encapsulation

#: The Martini 3 size-class radii, nm. The CG SASA convention in this repository (`models/sugars/recognition.RADII_NM`)
#: is the same three numbers; this module imports no theme, so the table is stated where the radii are used.
SIZE_RADII_NM = {'R': 0.264, 'S': 0.230, 'T': 0.191}
#: The house probe radius, nm.
PROBE_NM = 0.191
#: The single Shrake-Rupley point count: the house value `encapsulation.POINT_NUMBER`.
POINT_NUMBER = encapsulation.POINT_NUMBER
#: The bead-contact distance used for "this detergent is not free": the run's own micelle contact distance by default,
#: passed in by the caller.
CONTACT_NM = 0.6
#: The bead types whose base letter describes a polar or charged bead.
HYDROPHILIC_BASES = frozenset('PQ')
HYDROPHOBIC_BASES = frozenset('NC')


def _split_type(bead_type):
    """`(size class, base letter)` from a Martini 3 type name.

    `SP1r`, `TC4`, `TP1dq` and `SQ3p` prefix the polarity letter with their size class (`S` small, `T` tiny);
    `P2`, `Q5n`, `C1` and `N...` are regular and carry no prefix. Any other base is refused rather than guessed,
    because a guessed polarity moves area between the two sums.
    """
    text = str(bead_type).strip()
    if not text:
        raise ValueError('a bead has no type, so its size and polarity cannot be read')
    if len(text) > 1 and text[0].upper() in ('S', 'T') and text[1].upper() in HYDROPHILIC_BASES | HYDROPHOBIC_BASES:
        size, base = text[0].upper(), text[1].upper()
    else:
        size, base = 'R', text[0].upper()
    if base not in HYDROPHILIC_BASES | HYDROPHOBIC_BASES:
        raise ValueError(f'{text!r} is not a Martini 3 protein or detergent bead type: its base {base!r} is not '
                         'one of Q, P, N or C')
    return size, base


def radius_nm(bead_type):
    """The sphere radius, nm, of one bead type."""
    size, _base = _split_type(bead_type)
    return SIZE_RADII_NM[size]


def is_hydrophilic(bead_type):
    """Whether one bead type belongs to the hydrophilic sum (`Q`/`P`) rather than the hydrophobic one (`N`/`C`)."""
    _size, base = _split_type(bead_type)
    return base in HYDROPHILIC_BASES


def radii_and_polarity(bead_types):
    """`(radii_nm, hydrophilic_mask)` for a bead-type sequence, in that order."""
    types = [str(bead_type) for bead_type in bead_types]
    return (np.asarray([radius_nm(bead_type) for bead_type in types], dtype=float),
            np.asarray([is_hydrophilic(bead_type) for bead_type in types], dtype=bool))


def sasa_split(positions_nm, radii_nm, hydrophilic, protein_count, *, probe_nm=PROBE_NM,
               points=POINT_NUMBER):
    """`{'hydrophilic', 'hydrophobic'}` solvent-accessible areas, nm², of the leading `protein_count` beads.

    `positions_nm` and `radii_nm` cover the whole complex (protein beads first, detergent beads after); the surface is
    computed over all of it, so a detergent bead shadows the protein beads it covers, and only the protein beads are
    summed. The two sums partition the protein's own area, so total = hydrophilic + hydrophobic.
    """
    positions = np.asarray(positions_nm, dtype=float)
    radii = np.asarray(radii_nm, dtype=float)
    mask = np.asarray(hydrophilic, dtype=bool)
    count = int(protein_count)
    if len(positions) != len(radii) or count < 0 or count > len(positions) or len(mask) != count:
        raise ValueError(f'a surface needs matching positions/radii and a protein prefix: {len(positions)} beads, '
                         f'{len(radii)} radii, {len(mask)} protein flags, protein count {count}')
    areas = encapsulation.atom_sasa_nm2(positions, radii, probe_nm, points)
    protein = np.asarray(areas, dtype=float)[:count]
    return {'hydrophilic': float(protein[mask].sum()), 'hydrophobic': float(protein[~mask].sum())}


def kabsch(mobile, reference):
    """The row-vector rotation that best maps `mobile` onto `reference` (both already centred)."""
    covariance = np.asarray(mobile, dtype=float).T @ np.asarray(reference, dtype=float)
    left, _singular, right = np.linalg.svd(covariance)
    rotation = left @ right
    if np.linalg.det(rotation) < 0:
        left[:, -1] *= -1.0
        rotation = left @ right
    return rotation


def mean_distances(distances):
    """Per-molecule mean of a `(frames, molecules)` distance matrix."""
    return np.asarray(distances, dtype=float).mean(axis=0)


def contact_shares(contacts):
    """Per-molecule share of frames in which the molecule was in contact (`(frames, molecules)` booleans)."""
    return np.asarray(contacts, dtype=bool).mean(axis=0)


def select_bound(distances, contacts, *, count=2, minimum_share=0.5):
    """The `count` molecule indices with the lowest mean distance, preferring those in contact in enough frames.

    The user's rule is "low distance to the protein centre of mass throughout the simulation". The mean distance is
    the ranking; a molecule in contact in fewer than `minimum_share` of the frames is a transient or free molecule and
    is passed over while enough candidates remain. `relaxed` says that the contact gate could not fill the row, so the
    record never pretends two persistently bound molecules existed.
    """
    matrix = np.asarray(distances, dtype=float)
    if matrix.ndim != 2 or matrix.shape[1] == 0:
        raise ValueError('selection needs a (frames, molecules) distance matrix with at least one molecule')
    shares = contact_shares(contacts)
    if len(shares) != matrix.shape[1]:
        raise ValueError(f'{matrix.shape[1]} molecules but {len(shares)} contact shares')
    order = [int(index) for index in np.argsort(mean_distances(matrix), kind='stable')]
    chosen = [index for index in order if shares[index] >= minimum_share][:count]
    relaxed = len(chosen) < count
    if relaxed:
        chosen = (chosen + [index for index in order if index not in chosen])[:count]
    return chosen, relaxed
