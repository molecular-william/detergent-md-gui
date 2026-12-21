"""Detergent body, profile and clearance geometry, relocated from `pdc_placement` without behaviour change.

`pdc_placement` owns the placement algorithms and the gates that stop a run; this module owns what one detergent's
body is (`detergent_profile`, `body_beads`), how a placement measures its clearance from the protein, and the problem
marks and drawn bodies those measurements record. `pdc_placement` re-exports every name here.
"""
import numpy as np
from dashboard.analysis.runs import structures

MIN_CLEARANCE_NM = 0.5
# The gate on the detergent's **body**. `MIN_CLEARANCE_NM` stays what it has always been -- the distance a placed
# *head site* must keep from the protein -- and this is the distance any of the molecule's own beads must keep from
# it, in both generators. Kept as its own constant because the two measure different things: a head site is one point
# and a body is the molecule, so folding this into `MIN_CLEARANCE_NM` would either loosen the head gate or make the
# reported clearance mean something it does not.
BEAD_CLEARANCE_NM = 0.25


# The maximum number of geometry marks one placement returns. A dense shell can put every protein bead inside a gate,
# and one browser answer must not carry thousands of marks; the issue sentences stay complete beside the cap.
MAX_PROBLEMS = 200
# A bead mark's own drawing radius, in nm. It is display geometry, not a gate: the positions and the gate distance a
# ring carries are the measured numbers.
PROBLEM_BEAD_RADIUS_NM = 0.3


# The element letters a molecule's own coordinate file marks its polar end with. A temperature-coupling bead and a
# DDM's ten oxygens are both "not a carbon", but only the second is a head: this is what the geometry can read when
# the molecule carries no Martini types of its own (every packaged template: one bead typed `registered-template`).
POLAR_ELEMENTS = ('O', 'N', 'S', 'P')


# The tag that makes a conformation library's draw a stream of its own: `default_rng([seed, CONFORMATION_SEED])`.
# Folding those draws into the generators' `default_rng(seed)` would move every site the moment a library was
# selected, so a placement with no library had to stay the placement it has always been, draw for draw.
CONFORMATION_SEED = 0xC0FF


def tail_bead(bead) -> bool:
    """Whether one bead of a derived detergent model belongs to the molecule's aliphatic tail.

    The family is read with the engine's own reader (`structures.bead_family`), so the small and tiny spellings of
    the same apolar series count as carbon: `SC1`-`SC6` and `TC1`-`TC6` are tails exactly as `C1`-`C5` are. A
    virtual site is not a tail bead even when its type's family letter is C -- a carbohydrate ring interaction site
    is `TC4`, and it sits on the sugar head, so a model would otherwise orient with its ring site as the tail.
    """
    return not bead.get('virtual_site') and structures.bead_family(bead.get('type')) == 'C'


def detergent_length_nm(template) -> float | None:
    """The detergent's own length, measured from the molecule the template names, or `None` when it has none.

    The belt stands this number outside the measured cylinder's surface -- not a setting and not a constant -- so it
    is *measured* from the molecule the build actually places: the template's own coordinate file, whose greatest
    atom-to-atom distance is the molecule's own head-to-tail reach. Measured that way, the packaged DDM states 2.1431
    nm (its 81-atom structure, hydrogens included), and a molecule whose file holds no coordinate records states
    nothing -- `None`, which is the answer that keeps the sphere rather than inventing a radius.

    The template is the one input every caller of `place_detergents` has (`pdc_build` and `pdc_preview` both hand
    over the loaded record), so a length measured here is the same number in a preview and in the run it previews.
    """
    if template is None:
        return None
    from detergent_pdc.execution.adapters.pdc_import import structure_atoms

    try:
        atoms = structure_atoms(template.coordinates)
    except (OSError, ValueError):
        return None
    if len(atoms) < 2:
        return None
    points = np.asarray([[float(value) for value in atom['position']] for atom in atoms])
    # sqrt of the squared-difference sum is memory-hungry for a large molecule, so the pairwise distances are taken
    # in chunks: a molecule of a few hundred atoms costs nothing either way, and one of a few thousand should not
    # decide whether a preview answers.
    span = 0.0
    for start in range(0, len(points), 1024):
        block = points[start:start + 1024]
        offsets = block[:, None, :] - points[None, :, :]
        span = max(span, float(np.sqrt((offsets * offsets).sum(axis=2)).max()))
    return round(span, 6) if span > 0 else None


def detergent_profile(template) -> dict | None:
    """The molecule's own body: its head end, its head-ward axis, and every bead's offset from that head end.

    `None` when the molecule states no coordinates at all: a profile invented from a length would be a guess the
    clearance gate then treats as a measurement -- the same reason `_belt_cylinder` refuses to build a belt without a
    length, and the reason the placement records `body_profile: None` instead of claiming a check it did not run.

    The positions are the molecule's own, in the order `detergent_length_nm` already reads them: the template's bead
    records when they carry coordinates (a mapping-derived template does), and the file the template names otherwise
    (`template.coordinates`, the DDM's 81-atom structure). Nothing here invents a bead.

    The **head end** is read from the molecule rather than assumed, in this order:

    * a bead whose record says `role: head` (the mapping's own label), against the beads labelled `tail`;
    * a bead whose Martini `type` distinguishes them the way `pdc_build.stamp` does -- a `C`-type bead is a tail, and
      anything else is a head;
    * a coordinate file's polar atoms (`O`, `N`, `S`, `P`): the sugar end of a DDM, and the only head a template
      with one bead typed `registered-template` states about itself;
    * failing all three, the principal component of the molecule's own bead centres, signed so the head faces away
      from the template's stated `tail_direction`.

    `head_source` in the record says which of the four it was, so a reader can tell a labelled head from a
    geometric one. The head **anchor** is the furthest bead along that axis -- the point `pdc_build.stamp` puts at
    the site -- so every recorded offset is zero-or-behind and `body_beads` reproduces the body the build stamps.
    """
    if template is None:
        return None
    beads = [bead for bead in (getattr(template, 'beads', ()) or ()) if isinstance(bead, dict)]
    stated = [bead.get('position') for bead in beads]
    if beads and all(isinstance(position, (list, tuple)) and len(position) == 3 for position in stated):
        points = np.asarray([[float(value) for value in position] for position in stated], dtype=float)
        labels, source = beads, 'beads'
    else:
        from detergent_pdc.execution.adapters.pdc_import import structure_atoms

        try:
            atoms = structure_atoms(template.coordinates)
        except (OSError, ValueError):
            return None
        points = np.asarray([[float(value) for value in atom['position']] for atom in atoms], dtype=float)
        labels, source = atoms, 'coordinates'
    if len(points) < 2 or not np.isfinite(points).all():
        return None
    return _profile_from_points(points, labels, source, getattr(template, 'tail_direction', (0.0, 0.0, -1.0)))


def detergent_profile_from_model(model, template=None) -> dict | None:
    """The body **the build actually stamps**, read from a derived detergent model's own beads.

    A mapping-derived model (`detergent_cg.derive` or `pdc_build._cg_draft`) states every bead's name, type and
    position -- eleven beads for a DDM instead of the packaged template's 81 all-atom coordinates. Measuring the
    gate against the template told a run that its bodies did not fit when the bodies it stamps would, and measured
    an all-atom structure the system never contains.

    Falls back to `detergent_profile(template)` when the model carries fewer than two beads or any bead without a
    finite three-vector position: a bare centre is not a measured body, and the template is the only other shape the
    caller has stated. `source` in the record is `model` when the model's beads were used, so a reader can tell which
    body the gate measured.
    """
    beads = [bead for bead in ((model or {}).get('beads') or ()) if isinstance(bead, dict)]
    if len(beads) >= 2:
        stated = [bead.get('position') for bead in beads]
        if all(isinstance(position, (list, tuple)) and len(position) == 3 for position in stated):
            points = np.asarray([[float(value) for value in position] for position in stated], dtype=float)
            if np.isfinite(points).all():
                tail = getattr(template, 'tail_direction', (0.0, 0.0, -1.0)) if template is not None else None
                return _profile_from_points(points, beads, 'model', tail)
    return detergent_profile(template)


def _profile_from_points(points, labels, source, tail_direction=None) -> dict | None:
    """The head end, head-ward axis and every bead's offset from it, from bead positions and their labels.

    Shared by the template's own molecule and a derived model's beads so the two cannot disagree about which end is
    the head: the labelled/typed/polar rules below are applied to whichever set of beads the caller has.
    """
    axis, head_source = None, None
    roles = [str(label.get('role') or '').strip().lower() for label in labels]
    types = [str(label.get('type') or '').strip() for label in labels]
    names = [str(label.get('name') or '').strip() for label in labels]
    tails = [tail_bead(label) for label in labels]
    if 'head' in roles and 'tail' in roles:
        head = np.asarray([role == 'head' for role in roles])
        head_source = 'roles'
    elif any(types) and any(tails) and not all(tails):
        head = np.asarray([not tail for tail in tails])
        head_source = 'types'
    elif any(name[:1].upper() in POLAR_ELEMENTS for name in names) \
            and any(name[:1].upper() not in POLAR_ELEMENTS for name in names):
        head = np.asarray([name[:1].upper() in POLAR_ELEMENTS for name in names])
        head_source = 'polar-atoms'
    else:
        head = None
    if head is not None:
        direction = points[head].mean(axis=0) - points[~head].mean(axis=0)
        span = float(np.linalg.norm(direction))
        if span > 1e-9:
            axis = direction / span
    if axis is None:
        axis = _principal_axis(points, tail_direction)
        head_source = 'principal-axis'
        if axis is None:
            return None

    # The head anchor: the point on the axis at the furthest bead's own projection. Everything below is measured
    # from it, which is what makes the site the molecule's *head end* rather than its centre of mass.
    centroid = points.mean(axis=0)
    head_point = centroid + axis * (float((points @ axis).max()) - float(centroid @ axis))
    offsets = points - head_point
    axial = offsets @ axis
    radial = offsets - np.outer(axial, axis)
    return {'offsets': offsets, 'axis': axis, 'head_point': head_point,
            'length_nm': float(-axial.min()), 'reach_nm': float(np.linalg.norm(offsets, axis=1).max()),
            'radial_nm': float(np.linalg.norm(radial, axis=1).max()),
            'bead_count': int(len(points)), 'source': source, 'head_source': head_source}


def _principal_axis(points, tail_direction=None):
    """The molecule's longest axis, signed so its head end is the end the tail direction points away from.

    The eigenvector of the largest eigenvalue of the bead centres' covariance -- the axis a molecule with no labelled
    head is longest along. Its sign is a choice, and it is decided by the template's own `tail_direction` when that
    says anything about this axis; a molecule whose stated tail is perpendicular to its long axis (every two-atom
    fixture, whose atoms lie along x and whose default tail points down z) is signed by its largest component
    instead, so the answer is the same on every call and never depends on the eigensolver's sign.
    """
    if len(points) < 2:
        return None
    centred = points - points.mean(axis=0)
    values, vectors = np.linalg.eigh(centred.T @ centred)
    axis = np.asarray(vectors[:, int(np.argmax(values))], dtype=float)
    span = float(np.linalg.norm(axis))
    if span <= 1e-12:
        return None
    axis = axis / span
    stated = None if tail_direction is None else np.asarray(tail_direction, dtype=float)
    if stated is not None and float(np.linalg.norm(stated)) > 0:
        projected = float(axis @ (stated / np.linalg.norm(stated)))
        if abs(projected) > 1e-6:
            # The head faces away from the stated tail: `axis` is head-ward, so its dot with the tail is negative.
            return axis if projected < 0 else -axis
    largest = int(np.argmax(np.abs(axis)))
    return axis if axis[largest] > 0 else -axis


def body_beads(site, direction, profile, twist=0.0) -> np.ndarray:
    """Every bead of one detergent, in world coordinates, for a head at `site` and a body along `direction`.

    The rotation is the one `pdc_build.stamp` applies -- the minimal rotation taking the molecule's head-ward axis
    onto `direction`, then the azimuth about +z -- so the body measured here is the body the build writes, not an
    approximation of it. `twist` is the library's drawn azimuth in radians and is zero for a template body, whose
    orientation has no azimuth to choose. A template with no profile (`None`) answers with the head site alone, which
    is the gate this module had before the molecule's own shape was readable: one point per molecule.
    """
    site = np.asarray(site, dtype=float).reshape(3)
    if profile is None:
        return site.reshape(1, 3)
    target = np.asarray(direction, dtype=float).reshape(3)
    span = float(np.linalg.norm(target))
    target = target / span if span > 1e-12 else np.array([0.0, 0.0, 1.0])
    rotation = alignment(profile['axis'], target)
    if twist:
        rotation = rotation @ _about_z(twist)
    return site + profile['offsets'] @ rotation.T


def _about_z(twist):
    """The rotation by `twist` radians about +z: the azimuth a library entry is turned by before it is aimed.

    The library stores each molecule's internal geometry with its head-ward axis along +z, so the azimuth is a turn
    about that same axis -- the order `pdc_build.stamp` applies is `R @ Rz(twist)`.
    """
    cosine, sine = float(np.cos(twist)), float(np.sin(twist))
    return np.array([[cosine, -sine, 0.0], [sine, cosine, 0.0], [0.0, 0.0, 1.0]])


def alignment(axis, target):
    """The minimal rotation taking one unit vector onto another, including the antiparallel case.

    The same map `pdc_build.stamp` applies to a molecule, written here because the gate has to measure the body the
    stage writes and `pdc_build` imports this module (so this cannot import it back). `axis` is a library profile's
    field as well as a template's, so it is read as an array: the pinned profile spells it as a list.
    """
    axis = np.asarray(axis, dtype=float).reshape(3)
    cross = np.cross(axis, target)
    sine = float(np.linalg.norm(cross))
    cosine = float(np.dot(axis, target))
    if sine < 1e-9:
        if cosine > 0:
            return np.eye(3)
        perpendicular = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
        perpendicular = perpendicular - axis * float(np.dot(perpendicular, axis))
        perpendicular = perpendicular / np.linalg.norm(perpendicular)
        return 2.0 * np.outer(perpendicular, perpendicular) - np.eye(3)
    cross = cross / sine
    skew = np.array([[0.0, -cross[2], cross[1]], [cross[2], 0.0, -cross[0]], [-cross[1], cross[0], 0.0]])
    return np.eye(3) + sine * skew + (1.0 - cosine) * (skew @ skew)


def _bead_gate_sentence(profile) -> str | None:
    """Why the body gate is not being applied, or `None` when it is.

    A placement may never claim a check it did not run: a template whose molecule states no coordinates keeps the
    head-only gate and says so in its record.
    """
    if profile is not None:
        return None
    return ('the template\'s molecule states no coordinates, so the clearance is measured against the head site '
            'only and not against the detergent\'s own beads')


def body_clearance(site, direction, profile, points, twist=0.0, *, offsets=None, squared=None) -> float:
    """The closest approach of one placed detergent's own beads to any protein point, in nm.

    `twist` is the conformation library's drawn azimuth, so a body the stage stamps is measured as it will stand.
    `inf` when there is nothing to measure against (no protein, or a template with no profile) -- which is the value
    that reads as "this gate has nothing to say", not the value that reads as "clear". `offsets` and `squared` let a
    caller that already measured `points - site` reuse those values instead of computing them again.
    """
    if profile is None or points is None or not len(points):
        return float('inf')
    if offsets is None:
        offsets = np.asarray(points, dtype=float) - np.asarray(site, dtype=float)
    if squared is None:
        squared = np.einsum('ij,ij->i', offsets, offsets)
    # Only a protein point within the molecule's own reach plus the gate can be within the gate of any bead, and the
    # triangle inequality makes that exact -- so a draw far from the protein costs one distance per point.
    limit = profile['reach_nm'] + BEAD_CLEARANCE_NM
    near = offsets[squared <= limit * limit]
    if not len(near):
        return float('inf')
    # Both sides in the site's own frame, so the comparison is bead-to-point and not offset-to-offset.
    beads = body_beads(site, direction, profile, twist) - np.asarray(site, dtype=float)
    gap = beads[:, None, :] - near[None, :, :]
    return float(np.sqrt((gap * gap).sum(axis=2)).min())


def placed_bead_clearance(centers, directions, profile, points, *, profiles=None, twists=None) -> float | None:
    """The closest any placed detergent's own bead comes to any protein point, over the whole placement.

    The gate above answers *yes or no* cheaply, because a protein bead far from the site cannot be within the gate of
    any bead. A reported number cannot be got that way -- the answer is the minimum over every bead and every point,
    including the ones far away -- so it is measured once, here, in blocks of detergents so the intermediate array
    stays small: 16 molecules of 81 atoms against 928 protein beads is 1.2 M distances, and the whole set is a few
    hundred milliseconds at most. `None` means there was nothing to measure (no protein, or a template with no
    profile), which is not the same answer as "zero".

    `profiles` and `twists` are a conformation library's draw: one body and one azimuth per site, in site order, in
    place of the one template body. That is what makes the reported number the placement's own -- the body the build
    stamps -- rather than the template's, which is the one molecule a site no longer has to carry.
    """
    if points is None or not len(points) or not len(centers):
        return None
    if profiles is None:
        if profile is None:
            return None
        profiles = [profile] * len(centers)
    angles = [0.0] * len(centers) if twists is None else [float(twist) for twist in twists]
    cloud = np.asarray(points, dtype=float)
    best = float('inf')
    for start in range(0, len(centers), 16):
        block = np.asarray(centers[start:start + 16], dtype=float)
        headings = np.asarray(directions[start:start + 16], dtype=float)
        beads = np.concatenate([body_beads(site, direction, body, twist)
                                for site, direction, body, twist
                                in zip(block, headings, profiles[start:start + 16], angles[start:start + 16])])
        gap = beads[:, None, :] - cloud[None, :, :]
        best = min(best, float(np.sqrt((gap * gap).sum(axis=2)).min()))
    return None if not np.isfinite(best) else best


def placed_bead_clearance_sites(centers, directions, profile, points, *, profiles=None, twists=None) -> list[dict]:
    """Each placed detergent's own closest bead-to-protein approach, with the offending pair.

    `placed_bead_clearance` answers only the smallest number over the whole placement, which is enough for the gate
    but not for a mark that has to point at the bead and the protein point it is near. This is the same measurement
    kept per molecule: `distance_nm` is that molecule's minimum, `bead_nm` the detergent bead that reached it and
    `protein_point_nm` the protein point. An empty list is the same answer as `placed_bead_clearance`'s `None` --
    there was nothing to measure.
    """
    if points is None or not len(points) or not len(centers):
        return []
    if profiles is None:
        if profile is None:
            return []
        profiles = [profile] * len(centers)
    angles = [0.0] * len(centers) if twists is None else [float(twist) for twist in twists]
    cloud = np.asarray(points, dtype=float)
    records = []
    for index, (site, direction, body, twist) in enumerate(zip(centers, directions, profiles, angles)):
        beads = body_beads(site, direction, body, twist)
        gap = beads[:, None, :] - cloud[None, :, :]
        distances = np.sqrt((gap * gap).sum(axis=2))
        flat = int(np.argmin(distances))
        bead_index, point_index = divmod(flat, distances.shape[1])
        records.append({'molecule': index + 1,
                        'distance_nm': float(distances[bead_index, point_index]),
                        'bead_nm': beads[bead_index].tolist(),
                        'protein_point_nm': cloud[point_index].tolist()})
    return records


def _finite_point(point) -> bool:
    """Whether one recorded mark position is three finite numbers: a `nan` is dropped, never drawn."""
    if point is None:
        return False
    values = np.asarray(point, dtype=float).reshape(-1)
    return values.size == 3 and bool(np.isfinite(values).all())


def _rounded_point(point) -> list[float]:
    """One mark position, rounded the way the placement's record rounds a measured number."""
    return [round(float(value), 6) for value in np.asarray(point, dtype=float).reshape(3)]


def _collect_problems(*, rejected_slots, count_issue, centers, points, head_issue, min_clearance_nm,
                      body_issue, body_sites, overlap_issue, overlap_pairs) -> list[dict]:
    """The preview's marks, made from the measurements the gate already took and the sentences already written.

    Order is deterministic and is the cap's order: empty slots first (their own ladder order), then molecules by
    1-based index. A sentence in `issues` is the `detail` of every mark it explains, verbatim, so no mark can say
    something the refusal does not; a mark whose position is not finite is dropped and the sentence keeps the count.
    """
    marks = []
    if count_issue is not None:
        for slot in rejected_slots or ():
            position, normal = slot.get('position_nm'), slot.get('normal_nm')
            gate = slot.get('gate_nm')
            if not _finite_point(position) or not _finite_point(normal):
                continue
            if gate is None or not np.isfinite(gate):
                continue
            marks.append({'kind': 'empty-slot', 'detail': count_issue, 'molecule': None,
                          'position_nm': _rounded_point(position), 'normal_nm': _rounded_point(normal),
                          'radius_nm': round(float(gate), 6), 'protein_beads': []})
    ordered = []
    if head_issue is not None and points is not None and len(points) and len(centers):
        cloud = np.asarray(points, dtype=float)
        offsets = np.asarray(centers, dtype=float)[:, None, :] - cloud[None, :, :]
        distances = np.sqrt((offsets * offsets).sum(axis=2))
        nearest = distances.argmin(axis=1)
        for index in range(len(centers)):
            if float(distances[index, nearest[index]]) >= min_clearance_nm:
                continue
            site, bead = centers[index], cloud[nearest[index]]
            if not _finite_point(site) or not _finite_point(bead):
                continue
            ordered.append((index, {'kind': 'head-clearance', 'detail': head_issue, 'molecule': index + 1,
                                    'position_nm': _rounded_point(site), 'normal_nm': None,
                                    'radius_nm': PROBLEM_BEAD_RADIUS_NM,
                                    'protein_beads': [_rounded_point(bead)]}))
    if body_issue is not None:
        for record in body_sites:
            if record['distance_nm'] >= BEAD_CLEARANCE_NM:
                continue
            bead, point = record['bead_nm'], record['protein_point_nm']
            if not _finite_point(bead) or not _finite_point(point):
                continue
            ordered.append((record['molecule'] - 1, {
                'kind': 'body-clearance', 'detail': body_issue, 'molecule': record['molecule'],
                'position_nm': _rounded_point(bead), 'normal_nm': None,
                'radius_nm': PROBLEM_BEAD_RADIUS_NM, 'protein_beads': [_rounded_point(point)]}))
    if overlap_issue is not None:
        center_rows = np.asarray(centers, dtype=float)
        for pair in overlap_pairs or ():
            first, second = int(pair[0]), int(pair[1])
            if not (0 <= first < len(center_rows) and 0 <= second < len(center_rows)):
                continue
            for mine, partner in ((first, second), (second, first)):
                if not _finite_point(center_rows[mine]) or not _finite_point(center_rows[partner]):
                    continue
                # One mark per member so both indices are recorded; the partner's own centre is the bead the mark
                # points at, exactly as a body-clearance mark points at its protein bead.
                ordered.append((mine, {'kind': 'overlap', 'detail': overlap_issue, 'molecule': mine + 1,
                                       'position_nm': _rounded_point(center_rows[mine]), 'normal_nm': None,
                                       'radius_nm': PROBLEM_BEAD_RADIUS_NM,
                                       'protein_beads': [_rounded_point(center_rows[partner])]}))
    ordered.sort(key=lambda item: item[0])
    marks.extend(mark for _, mark in ordered)
    return marks


def _draw_conformations(conformations, seed, count):
    """One entry index and one azimuth per site, drawn from the library's own generator.

    `default_rng([seed, CONFORMATION_SEED])` is a second stream: the generators that place the sites keep every draw
    they had, so a library changes which bodies stand at the sites and never where the sites are. The azimuth is
    rounded to six decimals because the number recorded here is the number `pdc_build.stamp` turns the body by, and
    the clearance gate has to measure that one.
    """
    rng = np.random.default_rng([int(seed), CONFORMATION_SEED])
    entries, twists = [], []
    for _ in range(int(count)):
        entries.append(int(rng.integers(0, int(conformations.size))))
        twists.append(round(float(rng.uniform(0.0, 2.0 * np.pi)), 6))
    return entries, twists


def extent_about_centroid(points) -> float:
    """How far the protein's own coordinates reach from their centroid: the extent a shell has to clear.

    Measured from the centroid and not from the nearest point, so the number is a property of the selection handed
    in -- `protein_chains` are filtered before the placement sees the beads, and a smaller selection measures less.
    """
    cloud = np.asarray(points, dtype=float)
    if not len(cloud):
        return 0.0
    return float(np.linalg.norm(cloud - cloud.mean(axis=0), axis=1).max())


def _profile_record(profile) -> dict | None:
    """The body profile as the placement records it: the numbers the gate used, never the coordinates."""
    if profile is None:
        return None
    return {'bead_count': profile['bead_count'], 'length_nm': round(profile['length_nm'], 6),
            'radial_nm': round(profile['radial_nm'], 6), 'reach_nm': round(profile['reach_nm'], 6),
            'head_source': profile['head_source'], 'source': profile['source']}
