"""The CHARMM-GUI paper's torus: the surface its head sites sit on, the Monte Carlo that separates them, and the cell.

The method is Cheng et al. (2013), the torus-shaped micelle builder: `N` head pseudoatoms are dropped at random on a
torus wrapped around the protein's hydrophobic band, relaxed until they no longer overlap, then replaced one for one
by detergent molecules (the replacement itself lives in `pdc_placement`, because it needs the pose library).

This module is geometry and randomness only -- no template, no stage, no file:

* `band` measures the protein's hydrophobic band (`rp`, the paper's protein radius) about the membrane axis;
* `surface` samples the outer half of the torus uniformly by area (`rp = 0` is the paper's sphere);
* `relax` is the Monte Carlo: Metropolis, one tangent move per site per sweep, a soft head-head repulsion and a hard
  wall inside the protein. No other gate, by the user's decision (2026-12-07): the Monte Carlo *is* the separation;
* `box` is the paper's cell: `L = max(2(rm + rp), 2 max(rm, max|Z|)) + 2 tw`.

All lengths are nanometres. The axis is the membrane frame's normal when the protein states one, else +Z, and the
plane is its centre; every formula is measured in that frame, so a non-Z membrane is the same construction.
"""
import numpy as np

#: The paper's pseudoatom is 5.4 A across and its Monte Carlo uses a soft repulsion, so heads may sit closer than one
#: diameter; at CG the equivalent is one Martini bead's contact distance (sigma ~ 0.47 nm). This is the repulsion's
#: own scale, not a gate: it is what the Monte Carlo pulls the heads to, and a packing that still cannot reach it is
#: the mode's one refusal (the count does not fit the surface).
HEAD_SEPARATION_NM = 0.5
#: The paper's "not inside the protein": a site keeps this distance from every protein bead, applied as a hard wall
#: in the Monte Carlo (the pseudoatom is not placed in the protein's own volume either).
HEAD_CLEARANCE_NM = 0.5
#: The paper's slice (`-2.5 < Z < 2.5 A`) inside which the band's XY radius is measured a second time; the protein
#: radius is the larger of the two measurements, so one flared helix cannot inflate the whole micelle.
BAND_SLICE_NM = 0.25
#: Monte Carlo: the largest and smallest tangent trial move, the temperature of the soft repulsion, the sweep cap and
#: how many settled sweeps end the run early. Fixed constants, because changing one changes a build.
MAX_MOVE_NM = 0.05
MIN_MOVE_NM = 0.01
TEMPERATURE = 0.01
MAX_SWEEPS = 200
SETTLE_SWEEPS = 20
#: The paper's cell is cubic; the three edges are this rule's one number.
CUBIC = 'charmm-gui-torus'
#: A pair closer than half a bead after the Monte Carlo is a packing that does not fit its surface -- the mode's one
#: refusal. It is a backstop for a genuinely impossible count, not the separation itself, which the Monte Carlo owns.
SEPARATION_FLOOR_NM = 0.25


def _unit(vector):
    array = np.asarray(vector, dtype=float).reshape(3)
    length = float(np.linalg.norm(array))
    if not length:
        raise ValueError('a torus needs an axis with a direction')
    return array / length


def _basis(axis):
    """Two unit vectors perpendicular to `axis`, chosen deterministically (so the seed alone decides the draw)."""
    axis = _unit(axis)
    trial = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    first = trial - axis * float(trial @ axis)
    first /= np.linalg.norm(first)
    second = np.cross(axis, first)
    return axis, first, second


def band(points, rm, axis=(0.0, 0.0, 1.0), centre_nm=0.0):
    """The paper's protein band and radius, about the axis and its centre.

    `points` is every protein bead. A bead is in the band when its distance from the centre plane is at most `rm`
    (the paper's `|Z| <= rm`); `rp` is the larger of the band's mean radial distance and the mean radial distance of
    the band's middle slice, and `max_abs_axial_nm` is the furthest bead from the plane -- the number `LZ` reads.
    A protein with no bead in the band is still allowed: `rp = 0`, and the box then grows for the protrusion alone.
    """
    axis, first, second = _basis(axis)
    array = np.zeros((0, 3)) if points is None else np.asarray(points, dtype=float)
    if array.ndim != 2 or (array.size and array.shape[1] != 3):
        raise ValueError('protein coordinates must be a list of three-vectors')
    if not len(array):
        return {'rp_nm': 0.0, 'max_abs_axial_nm': 0.0, 'band_beads': 0, 'centre_nm': float(centre_nm),
                'axis': [float(value) for value in axis]}
    axial = array @ axis - float(centre_nm)
    radial = array - np.outer(array @ axis, axis)
    distance = np.linalg.norm(radial, axis=1)
    inside = np.abs(axial) <= rm
    if inside.any():
        slice_mask = inside & (np.abs(axial) < BAND_SLICE_NM)
        rp = max(float(distance[inside].mean()), float(distance[slice_mask].mean()) if slice_mask.any() else 0.0)
    else:
        rp = 0.0
    return {'rp_nm': round(rp, 6), 'max_abs_axial_nm': round(float(np.abs(axial).max()), 6),
            'band_beads': int(inside.sum()), 'centre_nm': float(centre_nm),
            'axis': [float(value) for value in axis]}


def surface(count, rm, rp, seed, axis=(0.0, 0.0, 1.0), centre_nm=0.0):
    """`count` points uniform by area on the outer half of the torus, with their outward normals.

    The torus is the set of points at distance `rm` from the circle of radius `rp` in the centre plane; only the half
    outside that circle is sampled (the half the paper's heads sit on). `phi` is weighted by `rp + rm cos phi`, which
    is exactly the surface's own area element; `rp = 0` makes it the paper's pure-micelle sphere.
    """
    if count < 1:
        raise ValueError('a torus needs at least one head site')
    if rm <= 0 or rp < 0:
        raise ValueError('the micelle radius must be positive and the protein radius cannot be negative')
    axis, first, second = _basis(axis)
    rng = np.random.default_rng(int(seed))
    weight = rp + rm
    phi = np.empty(0)
    while len(phi) < count:
        draw = rng.uniform(-0.5 * np.pi, 0.5 * np.pi, size=max(64, (count - len(phi)) * 2))
        accept = rng.random(draw.size) < (rp + rm * np.cos(draw)) / weight
        phi = np.concatenate([phi, draw[accept]])
    phi = phi[:count]
    psi = rng.uniform(0.0, 2.0 * np.pi, size=count)
    radial = (np.cos(psi)[:, None] * first[None, :] + np.sin(psi)[:, None] * second[None, :])
    radial_distance = rp + rm * np.cos(phi)
    centres = (radial * radial_distance[:, None]
               + axis[None, :] * (float(centre_nm) + rm * np.sin(phi))[:, None])
    normals = radial * np.cos(phi)[:, None] + axis[None, :] * np.sin(phi)[:, None]
    return centres, normals


def _positions(phi, psi, rm, rp, axis, first, second, centre_nm):
    radial = (np.cos(psi)[:, None] * first[None, :] + np.sin(psi)[:, None] * second[None, :])
    return (radial * (rp + rm * np.cos(phi))[:, None]
            + axis[None, :] * (float(centre_nm) + rm * np.sin(phi))[:, None])


def _separation(centres, diameter):
    """The minimum pair distance and the per-site overlap energy `sum(max(0, d0 - d)^2)`."""
    delta = centres[:, None, :] - centres[None, :, :]
    distances = np.sqrt((delta * delta).sum(axis=2))
    np.fill_diagonal(distances, np.inf)
    if len(centres) < 2:
        return float('inf'), np.zeros(len(centres))
    overlap = np.maximum(0.0, diameter - distances)
    return float(distances.min()), (overlap * overlap).sum(axis=1)


def _inside_protein(centres, protein, clearance):
    """Which sites are closer than `clearance` to a protein bead."""
    if protein is None or not len(protein):
        return np.zeros(len(centres), dtype=bool)
    reference = np.asarray(protein, dtype=float)
    try:
        from scipy.spatial import cKDTree
        distance, _index = cKDTree(reference).query(centres, k=1)
        return distance < clearance
    except ImportError:  # scipy is a test/analysis dependency; a preview must still answer without it
        return (np.sqrt(((centres[:, None, :] - reference[None, :, :]) ** 2).sum(axis=2)).min(axis=1)
                < clearance)


def _spacing(rm, rp, count):
    """The mean spacing the surface's own area allows: `sqrt(A / count)` on the outer half of the torus.

    `A = 2 pi rm (rp pi + 2 rm)`, the outer half's area; `rp = 0` makes it the sphere's `4 pi rm^2`. The Monte Carlo's
    soft repulsion uses half of it as its range, so the target follows the density instead of being a hard disk a
    dense micelle can never reach -- the paper's primitive model is a soft potential too, not a packing gate.
    """
    area = 4.0 * np.pi * rm * rm if rp <= 0 else 2.0 * np.pi * rm * (rp * np.pi + 2.0 * rm)
    return float(np.sqrt(area / max(count, 1)))


def relax(centres, normals, rm, rp, seed, *, protein=None, axis=(0.0, 0.0, 1.0), centre_nm=0.0,
          clearance=HEAD_CLEARANCE_NM):
    """Metropolis Monte Carlo on the torus surface: the heads spread until they sit evenly.

    Sequential single-site moves (a checkerboard would let neighbours step through each other): one random tangent
    move per site per sweep, accepted with `exp(-dU / T)`. The energy is a soft Gaussian core,
    `U = sum exp(-d^2 / 2 sigma^2)` with `sigma` half the density's mean spacing, which is a primitive model's soft
    repulsion without a hard core: heads may sit close, as the paper's 5.4 A spheres do, but the minimum energy is an
    even spread. A site entering the protein is refused. The generator is the run's seed, so a build is reproducible.
    """
    axis, first, second = _basis(axis)
    centres = np.asarray(centres, dtype=float).copy()
    rng = np.random.default_rng(int(seed) + 1)
    protein = None if protein is None else np.asarray(protein, dtype=float)
    if len(centres) < 2:
        return centres, 0
    sigma = 0.5 * _spacing(rm, rp, len(centres))
    phi = np.arcsin(np.clip((centres @ axis - float(centre_nm)) / rm, -1.0, 1.0))
    radial = centres - np.outer(centres @ axis, axis)
    psi = np.arctan2(radial @ second, radial @ first)
    settle = 0
    sweeps = 0
    for sweep in range(MAX_SWEEPS):
        sweeps = sweep + 1
        step = MIN_MOVE_NM + (MAX_MOVE_NM - MIN_MOVE_NM) * (1.0 - sweep / MAX_SWEEPS)
        accepted = 0
        for index in rng.permutation(len(centres)):
            trial_phi = float(np.clip(phi[index] + rng.normal(0.0, step / rm),
                                      -0.5 * np.pi, 0.5 * np.pi))
            circumference = max(rp + rm * np.cos(trial_phi), 1e-3)
            trial_psi = float(psi[index] + rng.normal(0.0, step / circumference))
            trial = _positions(np.array([trial_phi]), np.array([trial_psi]), rm, rp, axis, first, second,
                               centre_nm)[0]
            if protein is not None and _inside_protein(trial.reshape(1, 3), protein, clearance)[0]:
                continue
            others = np.linalg.norm(centres - trial, axis=1)
            others[index] = np.inf
            new = np.exp(-0.5 * (others / sigma) ** 2).sum()
            own = np.linalg.norm(centres - centres[index], axis=1)
            own[index] = np.inf
            old = np.exp(-0.5 * (own / sigma) ** 2).sum()
            change = new - old
            if change <= 0.0 or rng.random() < np.exp(-min(change / TEMPERATURE, 700.0)):
                centres[index] = trial
                phi[index], psi[index] = trial_phi, trial_psi
                accepted += 1
        # Three sweeps in a row with under 1% of the moves accepted is a settled packing: nothing the proposal
        # scale still offers lowers it. The cap is the backstop for a density that keeps jiggling.
        if accepted <= max(1, len(centres) // 100):
            settle += 1
            if settle >= 3:
                break
        else:
            settle = 0
    return centres, sweeps

def sites(points, rm, count, seed, *, axis=(0.0, 0.0, 1.0), centre_nm=0.0,
          clearance=HEAD_CLEARANCE_NM):
    """The full STEP-3 geometry: band, surface draw, protein exclusion and Monte Carlo.

    Returns the centres, their outward normals, the measured record, and the minimum pair distance the packing
    actually reached. A site that cannot leave the protein is redrawn from the surface (the paper's "not inside the
    protein"); the Monte Carlo then separates the heads.
    """
    measured = band(points, rm, axis=axis, centre_nm=centre_nm)
    rp = measured['rp_nm']
    centres, normals = surface(count, rm, rp, seed, axis=axis, centre_nm=centre_nm)
    protein = None if points is None or not len(points) else np.asarray(points, dtype=float)
    if protein is not None:
        # Redraw only the sites the protein covers; the rest of the draw is the seed's own, so a site list is stable.
        attempts = 0
        blocked = _inside_protein(centres, protein, clearance)
        while blocked.any() and attempts < 200:
            attempts += 1
            extra, extra_normals = surface(int(blocked.sum()), rm, rp, int(seed) + attempts, axis=axis,
                                           centre_nm=centre_nm)
            centres[blocked] = extra
            normals[blocked] = extra_normals
            blocked = _inside_protein(centres, protein, clearance)
    centres, sweeps = relax(centres, normals, rm, rp, seed, protein=protein, axis=axis, centre_nm=centre_nm,
                            clearance=clearance)
    minimum, _ = _separation(centres, 0.0)
    return {'centers': centres, 'directions': normals, 'rm_nm': float(rm), 'rp_nm': rp,
            'max_abs_axial_nm': measured['max_abs_axial_nm'], 'centre_nm': float(centre_nm),
            'axis': measured['axis'], 'band_beads': measured['band_beads'],
            'outer_radius_nm': round(float(rm + rp), 6), 'head_separation_nm': float(HEAD_SEPARATION_NM),
            'clearance_nm': float(clearance), 'sweeps': int(sweeps),
            'minimum_distance_nm': None if minimum == float('inf') else round(minimum, 6),
            'protein_free': protein is None}


def box(rm, rp, max_abs_axial_nm, water_thickness_nm):
    """The paper's cell edge: `max(2(rm+rp), 2 max(rm, max|Z|)) + 2 tw`, one cubic box."""
    if rm <= 0 or rp < 0:
        raise ValueError('the micelle radius must be positive and the protein radius cannot be negative')
    if water_thickness_nm <= 0:
        raise ValueError('the water thickness must be positive')
    length = max(2.0 * (rm + rp), 2.0 * max(rm, max_abs_axial_nm)) + 2.0 * water_thickness_nm
    return round(float(length), 6)
