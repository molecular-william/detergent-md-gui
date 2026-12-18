"""Detergent placement: the builder's geometry, with the gates that decide whether a run may proceed.

`micelle.packing` owns the arrangement and `micelle.validation` owns the overlap and count gates; this module owns
the protein-relative shape, the clearance gate and the decision to stop. That split is deliberate: the builder's
design says an impossible packing writes diagnostics and produces no run, and a placement is exactly where that has
to be decided.

Two modes, and a build states which one it used:

* `lattice` (the default, and the behaviour every existing run had) places the detergents on the micelle builder's
  deterministic arrangement -- the seed choosing its phase. Its *shape* is the membrane's when the protein states
  one: a build handed a `micelle.frame.MembraneFrame` places the belt about the protein's **transmembrane cylinder**
  (the user's decision, 2026-11-16). The cylinder's **axis** is the principal axis of the protein atoms inside the
  frame's slab -- PCA over those atoms, not the frame normal -- signed to agree with the frame normal; its **radius**
  is the furthest of those atoms from that axis, and its **height** is their axial extent widened to the membrane
  thickness the frame states. Every detergent is placed at its own height and angle just outside the **local** surface
  -- the furthest in-slab atom within `BELT_LOCAL_ANGLE_DEG` of its heading and within `belt_axial_window_nm` of its
  height, not the cylinder's single global maximum -- so the belt follows the transmembrane bundle and steps out only
  over an arc a protruding helix occupies:
  its **head end stands outside the surface on the outward normal**, and its head-ward axis is that normal tilted by
  a small angle about the local tangent, so the tail end sits slightly closer to the axis than the head. The tilt is
  `TILT_DEGREES` and the belt's vertical half-height is `VERTICAL_SPREAD` times the torus's old half-height (the
  detergent's own length), symmetric about the cylinder's mid-plane. A build with no stated membrane -- every
  packaged protein, every import that states nothing, and the empty micelle -- is placed in a **sphere** whose radius
  is *measured* from the protein it is handed (see the measurements below), with `radius_nm` acting as a floor. The
  mode is still `lattice` either way: the cylinder is the lattice's own arrangement of a shape the frame decided,
  not a third generator.
* `self-assembly` places them **at random** inside the box the protein is inserted into, off the protein and off each
  other, so CG MD can let the belt find its own arrangement -- MemProtMD's Self Assembly route. The seed is the whole
  of the randomness, so the same seed rebuilds the same system and a different seed rebuilds a different one, and
  each detergent's **orientation is drawn** from that same seed (uniform on the sphere) and then flipped so its head
  faces away from the protein -- not one radial for the whole cloud, which is what every molecule used to get.

The measurements and the packing rule the module owns, and records:

* the **clearance is the detergent's own body**, not its head site alone: `detergent_profile_from_model` reads the
  beads a mapping-derived or CG-only model actually stamps (`source: model`), falling back to `detergent_profile`'s
  reading of the template's molecule; `body_beads` lays that body down at a (site, direction) pair, and a draw is
  refused when any bead comes within `BEAD_CLEARANCE_NM` of a protein bead. An explicit `body_profile=None` is a
  centres-only build whose gate is the head site, and the record says which of the three it measured.
* the **sphere's radius is measured** from the protein the placement is handed -- extent about the centroid plus the
  clearance plus the molecule's reach -- with `radius_nm` demoted to a floor, exactly the role it already plays under
  the belt's cylinder surface. A run that selects one subunit gets that subunit's shell, and `radius_source` says which of
  the two numbers decided.
* the **local surface is height-aware and the belt is packed**: a site's surface is measured over the in-slab atoms
  within the adaptive angular window *and* within `belt_axial_window_nm` of its own height, so a site above or below a
  transmembrane helix sees the bundle rather than that helix's arc. Between detergents the gate is the bodies' own
  separation (`min_body_gap_nm`); **every** slot that fails a gate tries a bounded, deterministic sequence of local
  offsets -- height first, then heading, then radially outward -- and a slot they all fail is recorded empty with its
  own base coordinate, heading, height and the gate it failed (`rejected_slots`). The **outside-band pass**
  (`_park_belt_problems`) then retries those empty slots and the placed problem heads with one search: the two sides
  of the band, the `BELT_PARK_OUTSIDE_NM` heights and the small heading turns, so a slot the protein blocks is placed
  just above/below the belt instead of lost. An empty slot the pass still cannot place stays empty, and its ring is
  what the preview's empty-slot marks and a refusal's count read.
* the **problem heads are parked above or below the belt**: after the draw and the belt's vertical translation, a
  placed head is a problem when it is more than `BELT_FAR_RADIAL_NM` beyond the belt's median sideways distance, or
  when its head or its carried body (template and drawn library body) is closer to the protein than its gate. It is
  retried at its own heading at the small in-band heights first, then at the heights just above and below the band
  (`BELT_PARK_OUTSIDE_NM`, up to 2.5 nm beyond each face); the first candidate that clears every gate, keeps the
  drawn body clear and (when the far criterion is on) lands back inside the belt replaces it. One with no such place
  keeps the draw's position, so the count never drops. The band records what happened (`radial_repair`). The trigger
  distance is the run's `belt_outlier_distance_nm` (`BELT_FAR_RADIAL_NM` is its default; 0 turns the far criterion
  off, but a too-close head is still parked because leaving it would refuse the run).
"""
import numpy as np
from dashboard.analysis.runs import structures
from micelle import torus as micelle_torus
from micelle.frame import unit_axis
from micelle.packing import golden_angle_directions, pack_micelle
from micelle.validation import validate_positions

MIN_CLEARANCE_NM = 0.5
# The gate on the detergent's **body**. `MIN_CLEARANCE_NM` stays what it has always been -- the distance a placed
# *head site* must keep from the protein -- and this is the distance any of the molecule's own beads must keep from
# it, in both generators. Kept as its own constant because the two measure different things: a head site is one point
# and a body is the molecule, so folding this into `MIN_CLEARANCE_NM` would either loosen the head gate or make the
# reported clearance mean something it does not.
BEAD_CLEARANCE_NM = 0.25
# The placement radius: the sphere's own radius for a build with no membrane. A belt no longer uses it as a floor;
# its surface is measured locally from the protein's transmembrane atoms (see `_belt_cylinder`), because a single
# global maximum let one protruding helix stand the whole belt off the bundle.
DEFAULT_RADIUS_NM = 3.0
# The shapes a lattice build can have. A build records which it used, because the coordinates alone cannot say
# whether a shell of sites about the centroid was a decision or the absence of a membrane to place them in.
SHAPE_CYLINDER = 'belt-cylinder'
SHAPE_SPHERE = 'sphere'
#: The CHARMM-GUI paper's shape: a torus about the protein's hydrophobic band. Named so a reader of the record can
#: tell it from the sphere and the belt without inspecting coordinates.
SHAPE_TORUS = 'torus'
# How each mode came by its orientations, recorded so a report can tell them apart without inspecting vectors. A
# cylinder belt's body is the outward normal tilted by `TILT_DEGREES`; the sphere's lattice body is its radial.
ORIENTATION_CYLINDER_TILTED = 'cylinder-outward-tilted'
ORIENTATION_RADIAL = 'radial'
ORIENTATION_RANDOM_OUTWARD = 'random-outward'
ORIENTATION_TORUS_OUTWARD = 'torus-outward-normal'
# The cylinder's axis is the membrane frame's normal; the record states it so a reader needs no vector inspection.
CYLINDER_AXIS_FRAME = 'frame-normal'
# The belt's vertical half-height, as a multiple of the half-height it had as a torus -- the detergent's own length,
# which every site's meridian reached. The same count therefore covers VERTICAL_SPREAD times the old vertical extent,
# symmetric about the cylinder's mid-plane. 1.1 is the reviewed setting: a little taller and lower than the torus,
# without leaving the membrane's headgroup region.
VERTICAL_SPREAD = 1.1
#: The belt's default when the pdc pipeline states the run's own setting. 1.1 was the reviewed value; 2.0 widens the
#: band to twice the detergent's length either side of the mid-plane, so the belt covers more of the membrane.
DEFAULT_BELT_VERTICAL_SPREAD = 2.0
#: The belt's vertical translation along the membrane normal, in nm. 0 keeps every previous placement; a positive
#: value moves the whole belt higher without moving the protein or the cell.
DEFAULT_BELT_OFFSET_NM = 0.0
# The belt's body is mostly the outward surface normal, tilted about the local tangent by this angle. The tilt's sign
# is chosen so the head end leans away from the cylinder's mid-plane and the tail therefore dips towards it; the
# radial component always shrinks, so the tail end is always closer to the axis than the head end.
TILT_DEGREES = 15.0
TILT_RADIANS = np.deg2rad(TILT_DEGREES)
# The arc of the protein a belt site's own surface is measured over: the furthest in-slab atom within this angle of
# the site's heading. A local maximum, not the cylinder's one global maximum, is what lets a belt follow the
# transmembrane bundle and step out only where a helix reaches past it. Ten degrees is about one helix's width: a
# narrower window would let a neighbouring site stand inside the same protrusion, and a wider one would spread one
# helix's extra radius around a larger arc than it occupies.
BELT_LOCAL_ANGLE_DEG = 10.0
# The maximum number of geometry marks one placement returns. A dense shell can put every protein bead inside a gate,
# and one browser answer must not carry thousands of marks; the issue sentences stay complete beside the cap.
MAX_PROBLEMS = 200
# A bead mark's own drawing radius, in nm. It is display geometry, not a gate: the positions and the gate distance a
# ring carries are the measured numbers.
PROBLEM_BEAD_RADIUS_NM = 0.3
# The axial half-window of that local measurement, in nm: only in-slab atoms within this axial distance of the site's
# own height set its surface. Without it a sector is one angular-only maximum, so a helix that reaches 3 nm at one
# axial end stands every site in that sector off at 3 nm, including the sites above and below it. 0.75 nm is about the
# membrane's headgroup region, so a site sees the bundle it is level with and not a protrusion a helix away.
DEFAULT_BELT_AXIAL_WINDOW_NM = 0.75
# The minimum distance between any bead of one placed detergent's body and any bead of another's, in nm. The builder's
# `MIN_DISTANCE_NM` gate is between head *sites*; this is between the bodies the build stamps, which is what an
# overlapping belt actually violates. 0 disables it; a sphere or self-assembled cloud never reads it.
DEFAULT_MIN_BODY_GAP_NM = 0.3
# A belt slot that fails its gates at its own ladder position retries a bounded, deterministic sequence of small local
# offsets before the slot is left empty: heights first (both sides), then headings both ways, then outward radial
# steps. The magnitude bounds are deliberately small -- a trial is a nudge inside the slot's own neighbourhood, not a
# relocation -- and the radial steps are the only way out of a body that reaches a protrusion the angular window missed.
BELT_TRIAL_HEIGHT_NM = (0.2, -0.2, 0.4, -0.4)
BELT_TRIAL_HEADING_DEG = (-6.0, 6.0, -12.0, 12.0)
BELT_TRIAL_RADIAL_NM = (0.35, 0.7, 1.05)
# A placed head further than this beyond the belt's **median** sideways distance looks detached from the belt: a side
# chain that reaches into the membrane can push a whole site out because the local surface is the sector's maximum.
# The user's decision (2026-11-25) is to park such a head above or below the band rather than leave it narrowing the
# belt; a head that ends too close to the protein (after the belt's vertical translation, or because its drawn library
# body reaches in) is parked for the same reason. The sites are tried at the small in-band heights first
# (`BELT_PARK_INSIDE_NM`) and then just outside each face (`BELT_PARK_OUTSIDE_NM`, up to 2.5 nm); the first candidate
# that clears every gate and the body gate is used, and one with no such place keeps the draw's position. The distance
# is a fixed nanometre number, not a fraction of the belt, so it means the same for a short and a long detergent.
BELT_FAR_RADIAL_NM = 0.75
BELT_PARK_INSIDE_NM = (0.5, -0.5, 1.0, -1.0, 1.5, -1.5)
BELT_PARK_OUTSIDE_NM = (0.5, 1.0, 1.5, 2.0, 2.5)
# Which number decided a shape's radius: the protein's own measurement, or the setting used as a floor under it.
RADIUS_MEASURED = 'measured'
RADIUS_FLOOR = 'floor'
# The element letters a molecule's own coordinate file marks its polar end with. A temperature-coupling bead and a
# DDM's ten oxygens are both "not a carbon", but only the second is a head: this is what the geometry can read when
# the molecule carries no Martini types of its own (every packaged template: one bead typed `registered-template`).
POLAR_ELEMENTS = ('O', 'N', 'S', 'P')


def tail_bead(bead) -> bool:
    """Whether one bead of a derived detergent model belongs to the molecule's aliphatic tail.

    The family is read with the engine's own reader (`structures.bead_family`), so the small and tiny spellings of
    the same apolar series count as carbon: `SC1`-`SC6` and `TC1`-`TC6` are tails exactly as `C1`-`C5` are. A
    virtual site is not a tail bead even when its type's family letter is C -- a carbohydrate ring interaction site
    is `TC4`, and it sits on the sugar head, so a model would otherwise orient with its ring site as the tail.
    """
    return not bead.get('virtual_site') and structures.bead_family(bead.get('type')) == 'C'

# The box the protein is inserted into, when the caller does not state the run's own numbers: the adapter's defaults.
DEFAULT_MARGIN_NM = 2.0
#: The default placement margin: how much smaller than the cell the region the detergents are drawn in
#: is, in total per dimension (half off each wall). The build passes the run's own value; the preview
#: opens on this one.
DEFAULT_PLACEMENT_MARGIN_NM = 2.0
DEFAULT_INITIAL_Z_NM = 6.0
# The builder's overlap gate (`micelle.validation.validate_positions`'s default). The self-assembly sampler has to
# respect the same number, or it hands back a placement the builder's own gate then refuses; the belt's own draw
# respects it as it draws, for the same reason.
MIN_DISTANCE_NM = 0.25
# The tag that makes a conformation library's draw a stream of its own: `default_rng([seed, CONFORMATION_SEED])`.
# Folding those draws into the generators' `default_rng(seed)` would move every site the moment a library was
# selected, so a placement with no library had to stay the placement it has always been, draw for draw.
CONFORMATION_SEED = 0xC0FF

PLACEMENT_MODES = ('lattice', 'self-assembly', 'charmm-gui')
DEFAULT_PLACEMENT_MODE = 'lattice'
#: The third mode's own name, spelled once. The paper's method: heads on a torus around the protein band, separated by
#: Monte Carlo, replaced by the pose library, and a cell computed from `rm`, `rp` and `tw`.
CHARMM_GUI = 'charmm-gui'


# The sentinel that says "the caller named no body profile": `place_detergents` then measures the template's own
# molecule, which is what every direct caller predates the derived model expects. An explicit `None` is a different
# claim -- a centres-only build, whose body is its head site -- and a profile dict is the body the build stamps.
_UNSET = object()


def canonical_mode(mode) -> str:
    """The mode's own spelling: the three a build offers, and nothing else.

    A mode is a choice, so an unrecognised one is refused here rather than silently falling back to the lattice --
    a build that quietly placed the belt the caller did not ask for is worse than one that stops.
    """
    name = str(mode).strip().lower().replace('_', '-')
    if name not in PLACEMENT_MODES:
        raise ValueError(f'unknown placement mode {mode!r}: expected one of {", ".join(PLACEMENT_MODES)}')
    return name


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


def place_detergents(protein_points, template, aggregation_number, seed, *, radius_nm=DEFAULT_RADIUS_NM,
                     min_clearance_nm=MIN_CLEARANCE_NM, mode=DEFAULT_PLACEMENT_MODE, margin_nm=DEFAULT_MARGIN_NM,
                     initial_z_nm=None, initial_x_nm=None, initial_y_nm=None,
                     placement_margin_nm=DEFAULT_PLACEMENT_MARGIN_NM,
                     frame=None, conformations=None,
                     belt_gap_nm=0.0, belt_floor_nm=0.0,
                     min_body_gap_nm=DEFAULT_MIN_BODY_GAP_NM,
                     belt_axial_window_nm=DEFAULT_BELT_AXIAL_WINDOW_NM, body_profile=_UNSET,
                     vertical_spread=VERTICAL_SPREAD, vertical_half_nm=None,
                     belt_offset_nm=DEFAULT_BELT_OFFSET_NM, far_radial_nm=BELT_FAR_RADIAL_NM,
                     torus_radius_nm=None):
    """Place `aggregation_number` detergents around the protein (or around nothing, for an empty micelle).

    Deterministic in the seed through whichever generator the mode names, and gated before anything runs: the
    returned mapping carries the positions, the mode, *and* the issues, so a caller cannot proceed past a failed gate
    without acknowledging it.

    Two clearances, and they measure different things. `min_clearance_nm` is the distance a placed **head site** keeps
    from the protein -- the number the panel has always reported. `BEAD_CLEARANCE_NM` is the distance any bead of the
    **molecule the build stamps** keeps from it: `body_beads` expands a (site, direction) pair into the detergent's
    own coordinates, and a draw whose body reaches inside the gate is refused rather than nudged, in both
    generators. A template whose molecule states no coordinates keeps the head-only gate, and the record says so
    (`body_profile: None` and `body_profile_reason`) rather than claiming a check it did not run.

    `frame` is the membrane the protein stated for itself (`micelle.frame`), or `None`. It is the *only* thing that
    decides the lattice's shape: with one, the belt is placed about the protein's own **transmembrane cylinder** --
    its branch of the geometry is `_belt_cylinder`, and the sites it returns are the detergents' head ends; without
    one -- or when the frame's slab holds no atom of the protein, or the detergent's own length cannot be measured --
    the placement is the sphere it has always been, and `belt_reason` says which of those it was.

    `radius_nm` is the sphere's radius and floor; the belt no longer uses it. A belt's surface is measured **locally**
    at each site: the furthest in-slab atom within `BELT_LOCAL_ANGLE_DEG` of the site's heading *and* within
    `belt_axial_window_nm` of the site's own height (a site with no atom in that axial window falls back to the
    nearest height slice in its angular sector), plus `belt_gap_nm`, floored by `belt_floor_nm` (0 by default). The
    record keeps the mean/min/max of the surfaces actually used, the gap, the floor, the axial window and
    `min_body_gap_nm`. `belt_gap_nm` is the run's extra stand-off between the protein's measured surface and the
    detergent bodies and is recorded in the band (`gap_nm`); `min_body_gap_nm` is the distance any two placed
    detergent bodies must keep from each other, and is a belt gate only (the sphere and self-assembly keep the
    head-site gate). The vertical band is `VERTICAL_SPREAD` times the detergent's own length either side of the
    cylinder's mid-plane. The sphere's shell is
    `max(radius_nm, extent about the centroid + min_clearance_nm + the molecule's own reach)`, so a shell follows the
    subunits the run actually includes instead of being the same 3 nm about the whole complex (`radius_source` says
    which of the two decided). A gap or floor never reaches the sphere: a protein that states no membrane keeps the
    geometry it had. An empty micelle has no protein to measure, so it keeps using `radius_nm` as the sphere's
    radius, and can only ever report that.

    `conformations` is a conformation library's pinned surface: a `key`, a `size` and one head-anchored, +z `profile`
    per entry (duck-typed, so this module never imports the library). Each placed site draws one entry index and one
    azimuth from a **separate** generator (`_draw_conformations`), and the body gate then measures the drawn body --
    the one `pdc_build.stamp` writes -- rather than the template's. The site generators keep every draw they had, so
    the sites are where they would have been without a library; `None` is every build that names no library, and its
    record carries `'conformations': None` and nothing else new.

    `body_profile` is the body the clearance gates and the belt's stand-off measure. `_UNSET` (the default) measures
    the template's own molecule, which is every caller before a model existed; an explicit `None` says the build
    stamps one centre per molecule, so the gate is the head site; a profile dict -- `detergent_profile_from_model`
    over a derived model -- measures the beads the build actually writes. A profile's own `length_nm` is the belt's
    stand-off when one is given, so the belt never stands an 11-bead body off at an 81-atom file's reach.
    """
    if aggregation_number < 1:
        raise ValueError('a placement needs at least one detergent')
    if float(placement_margin_nm) < 0:
        raise ValueError('the placement margin cannot be negative')
    if radius_nm <= 0 or min_clearance_nm < 0:
        raise ValueError('the placement radius must be positive and the clearance cannot be negative')
    if belt_gap_nm < 0:
        raise ValueError('the belt-protein gap cannot be negative')
    if belt_floor_nm < 0:
        raise ValueError('the belt radius floor cannot be negative')
    if min_body_gap_nm < 0:
        raise ValueError('the minimum body gap cannot be negative')
    if float(vertical_spread) <= 0:
        raise ValueError('the belt vertical spread must be positive')
    if vertical_half_nm is not None and float(vertical_half_nm) <= 0:
        raise ValueError('the belt vertical half-height must be positive')
    if belt_axial_window_nm <= 0:
        raise ValueError('the belt axial window must be positive')
    if float(far_radial_nm) < 0:
        raise ValueError('the outlier distance cannot be negative')
    belt_gap_nm = float(belt_gap_nm)
    belt_floor_nm = float(belt_floor_nm)
    min_body_gap_nm = float(min_body_gap_nm)
    belt_axial_window_nm = float(belt_axial_window_nm)
    mode = canonical_mode(mode)
    # The body the gates measure, and the belt's own stand-off. `_UNSET` keeps the template's molecule and its
    # measured length (byte-identical to every caller before a derived model); an explicit profile measures the
    # model's beads and uses their length; an explicit `None` is a centres-only build, whose belt still stands off by
    # the template's measured length but whose gate sees only the head site.
    template_length = detergent_length_nm(template)
    if body_profile is _UNSET:
        profile = detergent_profile(template)
        belt_length_nm = template_length
    elif body_profile is None:
        profile = None
        belt_length_nm = template_length
    else:
        profile = body_profile
        belt_length_nm = float(profile['length_nm'])
    points = None
    unplaced = 0
    if protein_points is not None and len(protein_points):
        points = np.asarray([[float(value) for value in point] for point in protein_points])
        if points.ndim != 2:
            raise ValueError('protein coordinates must be a list of points')
        # A bead with no position is not a bead any distance can be measured to. It is counted here and gates the
        # whole placement below: `nan < gate` is False, so a clearance check over `nan` passes every site without
        # measuring one, and the clearance reported would be a `nan` -- which stops being JSON the moment a browser
        # reads it. Measured on 4iar (2026-10-14): 20 of its 928 CG beads are `nan`, and the panel lost the build's
        # own sentence because of it.
        unplaced = int(len(points) - int(np.isfinite(points).all(axis=1).sum()))

    band, belt_reason, shell = None, None, None
    torus_record, torus_issue = None, None
    if unplaced:
        # Nothing is drawn against a protein whose beads have no position: the sampler's own box is centred on the
        # beads' mean -- a `nan` -- and `numpy` refuses to draw from it (`OverflowError`), and the belt's ladder
        # would keep every site because no rejection could be measured.
        centers, directions = np.empty((0, 3)), np.empty((0, 3))
    elif mode == 'lattice':
        if points is not None and frame is not None:
            band, belt_reason = _belt_cylinder(points, aggregation_number, seed, frame, min_clearance_nm,
                                               belt_floor_nm, profile, belt_gap_nm,
                                               min_body_gap_nm, belt_axial_window_nm, belt_length_nm,
                                               vertical_spread, vertical_half_nm)
        if band is None:
            shell = _sphere_shell(points, template, profile, radius_nm, min_clearance_nm)
            centers, directions = pack_micelle(points, template, aggregation_number, seed,
                                               radius=shell['radius_nm'])
        else:
            centers, directions = band['centers'], band['directions']
    elif mode == CHARMM_GUI:
        centers, directions, torus_record, torus_issue = _torus_placement(
            points, torus_radius_nm, aggregation_number, seed, frame)
    else:
        centers, directions = _self_assemble(points, aggregation_number, seed, radius_nm=radius_nm,
                                             min_clearance_nm=min_clearance_nm, margin_nm=margin_nm,
                                             initial_z_nm=initial_z_nm, initial_x_nm=initial_x_nm,
                                             initial_y_nm=initial_y_nm,
                                             placement_margin_nm=float(placement_margin_nm), profile=profile)

    if band is not None:
        centers = _translate_belt(band, centers, belt_offset_nm)
    # The conformations this build stamps are drawn before the final gates: the parking pass has to know the body each
    # site will carry, because a library body can reach closer to the protein than the template the site was gated
    # with. The draw depends only on the seed and the count, so drawing it here changes nothing else.
    drawn = None
    if conformations is not None:
        # Draw for every slot the ladder may offer, not only the placed ones: the outside-band pass can fill an empty
        # slot, and that new site needs its own entry. Trimming to the placed count afterwards keeps the record one
        # entry per stamped site; the first `len(centers)` entries are the same stream prefix either way.
        entries, twists = _draw_conformations(conformations, seed, aggregation_number)
        drawn = {'key': str(conformations.key), 'size': int(conformations.size),
                 'entries': entries, 'twists': twists}
    if band is not None and not unplaced and len(centers):
        centers, directions = _park_belt_problems(
            band, centers, directions, profile=profile, protein_points=points,
            min_clearance_nm=min_clearance_nm, min_body_gap_nm=min_body_gap_nm,
            far_radial_nm=float(far_radial_nm), conformations=conformations, drawn=drawn)
    if drawn is not None and len(drawn['entries']) > len(centers):
        # One entry and one twist per placed site, in site order: an empty slot the outside pass could not fill
        # consumed no draw.
        drawn['entries'] = drawn['entries'][:len(centers)]
        drawn['twists'] = drawn['twists'][:len(centers)]
    validation = None
    issues = []
    if not unplaced:
        validation = validate_positions(centers, aggregation_number)
        issues = list(validation['issues'])
    if unplaced:
        total = 0 if points is None else len(points)
        issues.append(f'the protein has {unplaced} coarse-grained bead(s) without a position, of {total}, so '
                      f'no detergent can be placed clear of it')
    if torus_issue is not None:
        issues.append(torus_issue)
    clearance = None
    head_issue = None
    if not unplaced and points is not None and len(points) and len(centers):
        clearance = min(float(np.linalg.norm(center - points, axis=1).min()) for center in centers)
        if clearance < min_clearance_nm and mode != CHARMM_GUI:
            head_issue = f'detergent too close to the protein: {clearance:.3f} nm < {min_clearance_nm} nm'
            issues.append(head_issue)
    body = None
    if not unplaced and len(centers):
        if drawn is None:
            body = placed_bead_clearance(centers, directions, profile, points)
        else:
            body = placed_bead_clearance(centers, directions, profile, points,
                                         profiles=[conformations.profiles[index] for index in drawn['entries']],
                                         twists=drawn['twists'])

    # The count gate's sentence names the number this placement actually kept: a reader lowering the count needs
    # that number, and the old capacity search's "largest count that fits" was not it.
    count_issue = None
    for index, issue in enumerate(issues):
        if issue.startswith('aggregation count'):
            count_issue = f'this placement keeps {len(centers)} of the {aggregation_number} detergents asked for'
            issues[index] = count_issue
            break

    body_issue = None
    body_sites = []
    if drawn is not None and body is not None and body < BEAD_CLEARANCE_NM and mode != CHARMM_GUI:
        body_issue = (f'a drawn detergent body reaches within {body:.3f} nm of the protein: the body gate is '
                      f'{BEAD_CLEARANCE_NM} nm')
        issues.append(body_issue)
        body_sites = placed_bead_clearance_sites(
            centers, directions, profile, points,
            profiles=[conformations.profiles[index] for index in drawn['entries']],
            twists=drawn['twists'])

    # The numbers the shape was built at, and the settings they were measured over. `radius_nm` is the radius of the
    # shape this placement built -- the sphere's shell, the belt's cylinder surface -- and `radius_floor_nm` is the
    # setting that is only a floor under it; the two are equal for an empty micelle and whenever the setting decided.
    if shell is not None:
        radius, radius_source = shell['radius_nm'], shell['radius_source']
        _with_density(shell, len(centers), shell['volume_nm3'])
    elif band is not None:
        radius, radius_source = band['record']['radius_nm'], band['record']['radius_source']
        _with_density(band['record'], len(centers), band['record']['volume_nm3'])
    elif torus_record is not None:
        radius, radius_source = torus_record['rm_nm'], 'resources/micelle_radii.json'
    else:
        # A self-assembled cloud is not a shape with a radius: `radius_nm` sizes the region an empty micelle is drawn
        # in and nothing else, so nothing was measured and nothing is claimed.
        radius, radius_source = float(radius_nm), None
    if unplaced:
        radius_source = None
    rejected_slots = band['record'].get('rejected_slots', []) if band is not None else []
    overlap_issue = next((issue for issue in issues if issue.startswith('detergent overlap')), None)
    overlap_pairs = validation['overlap_pairs'] if validation is not None else []
    problems = _collect_problems(rejected_slots=rejected_slots, count_issue=count_issue,
                                 centers=centers, points=points,
                                 head_issue=head_issue, min_clearance_nm=min_clearance_nm,
                                 body_issue=body_issue, body_sites=body_sites,
                                 overlap_issue=overlap_issue, overlap_pairs=overlap_pairs)
    problems_truncated = max(0, len(problems) - MAX_PROBLEMS)
    if problems_truncated:
        problems = problems[:MAX_PROBLEMS]
    result = {'centers': centers.tolist(), 'directions': directions.tolist(), 'mode': mode,
            # Nothing was drawn against a protein no measurement could be made of, so there is no shape to name.
            'placement_shape': None if unplaced else (
                SHAPE_TORUS if torus_record is not None
                else SHAPE_CYLINDER if band is not None else SHAPE_SPHERE),
            'band': band['record'] if band is not None else None,
            'shell': shell,
            'belt_reason': belt_reason,
            'frame': frame.as_record() if frame is not None else None,
            'aggregation_number': aggregation_number, 'radius_nm': radius,
            'radius_floor_nm': round(float(radius_nm), 6), 'radius_source': radius_source,
            # Which generator's orientations these are: the lattice's are its shape's own normals, and a
            # self-assembled cloud's are drawn from the seed and flipped so each head faces away from the protein.
            'orientation_policy': None if unplaced else (
                ORIENTATION_TORUS_OUTWARD if torus_record is not None
                else ORIENTATION_CYLINDER_TILTED if band is not None
                else ORIENTATION_RADIAL if mode == 'lattice' else ORIENTATION_RANDOM_OUTWARD),
            # The detergent's own shape, as the gate read it, and why it could not when it could not. A number here is
            # a measurement; `None` with a reason is the honest answer for a molecule that states no coordinates.
            'body_profile': _profile_record(profile),
            # A library's bodies were measured even when the template states none, so the head-only sentence would
            # claim a check was skipped that the drawn profile ran. An explicit `None` profile is a centres-only
            # build and says that, rather than claiming the template's own molecule had no coordinates.
            'body_profile_reason': None if drawn is not None
            else ('the build stamps one centre per molecule, so the clearance is measured against the head site '
                  'only and not against a body') if profile is None and body_profile is None
            else _bead_gate_sentence(profile),
            # Which library was drawn, and the entry index and azimuth each site got: the build stamps these, so the
            # placement's own record is what a reader needs to reproduce the coordinates.
            'conformations': drawn,
            'seed': seed,
            'protein_free': points is None or not len(points), 'protein_clearance_nm': clearance,
            'bead_clearance_nm': None if body is None else round(float(body), 6),
            'issues': issues, 'valid': not issues,
            # The preview's marks are the gate's own measurements written where the sentences are: an empty slot's
            # ring sits at the slot's own base point, a bead mark at the offending bead. They are display data only;
            # nothing in a run reads them.
            'problems': problems, 'problems_truncated': problems_truncated}
    if torus_record is not None:
        # Only a torus names a torus: a belt or sphere record is byte-identical to the one it always was.
        result['torus'] = torus_record
    return result


def _torus_placement(points, radius_nm, count, seed, frame):
    """The CHARMM-GUI paper's STEP 3: head sites on the torus, separated by Monte Carlo.

    `radius_nm` is the per-detergent constant `resources/micelle_radii.json` states (`micelle.radii`), resolved by the
    caller from the residue the run actually builds; the axis and plane come from the membrane frame when the
    protein states one, and the paper's `rp` is measured from the protein. The Monte Carlo is the only separation: a
    packing that cannot reach half a head bead is the mode's one refusal, and its sentence names the distance it
    reached. No clearance, body-gap or belt repair applies here (the user's decision, 2026-12-07).
    """
    if radius_nm is None or float(radius_nm) <= 0:
        return np.empty((0, 3)), np.empty((0, 3)), None, (
            'the CHARMM-GUI torus needs a measured micelle radius, and none was resolved for this detergent')
    axis = getattr(frame, 'axis', (0.0, 0.0, 1.0)) if frame is not None else (0.0, 0.0, 1.0)
    centre = float(getattr(frame, 'centre_nm', 0.0)) if frame is not None else 0.0
    result = micelle_torus.sites(points, float(radius_nm), count, seed, axis=axis, centre_nm=centre)
    record = {key: result[key] for key in
              ('rm_nm', 'rp_nm', 'max_abs_axial_nm', 'centre_nm', 'axis', 'band_beads', 'outer_radius_nm',
               'head_separation_nm', 'clearance_nm', 'sweeps', 'minimum_distance_nm', 'protein_free')}
    issue = None
    minimum = result['minimum_distance_nm']
    if minimum is not None and minimum < micelle_torus.SEPARATION_FLOOR_NM:
        issue = (f'the Monte Carlo could not pack {count} heads on the torus: the closest pair is '
                 f'{minimum:.3f} nm, below half a head bead ({micelle_torus.SEPARATION_FLOOR_NM:.2f} nm). '
                 f'Lower the aggregation number or state a larger micelle radius for this molecule.')
    return result['centers'], result['directions'], record, issue


def _sphere_shell(points, template, profile, radius_nm, min_clearance_nm) -> dict:
    """The sphere's radius, measured from the protein the placement was handed, with `radius_nm` as its floor.

    `shell = max(radius_nm, extent about the centroid + min_clearance_nm + the molecule's own reach)`, which is the
    same relationship the belt already has to its measured cylinder surface: the measurement decides and the setting
    can only push
    the shape out. The extent is the furthest bead of the *selected* protein from its centroid, so a run whose
    `protein_chains` names one subunit gets the shell that subunit needs rather than the whole complex's -- the
    chains are filtered before the placement is called, so nothing here has to filter them again.

    The molecule's own reach is its measured length (`detergent_length_nm`, the greatest atom-to-atom distance) or,
    when its bead records are the only coordinates it states, the furthest bead from its head end. Taking the larger
    of the two is what makes the shell's guarantee true: every bead of a placed detergent stands within that reach of
    its site, so a shell at that radius keeps every bead clear of every protein point by `min_clearance_nm` -- and
    the bead gate's own 0.25 nm is satisfied with room to spare.

    A protein-free build has nothing to measure and a molecule may state no coordinates at all; both keep
    `radius_nm` as the radius and say so (`radius_reason`), because a shell computed from a guessed length would be
    indistinguishable from a measured one once it is in a run.
    """
    floor = round(float(radius_nm), 6)
    extent = measured = None
    length = detergent_length_nm(template)
    reach = None if profile is None else float(profile['reach_nm'])
    span = max([value for value in (length, reach) if value is not None], default=None)
    reason = None
    if points is None or not len(points):
        reason = 'an empty micelle has no protein to measure a shell from'
    elif span is None:
        reason = ('neither the molecule\'s own structure nor its bead records state a length, so the shell '
                  'cannot be measured and the radius stays the setting')
    else:
        extent = extent_about_centroid(points)
        measured = float(extent) + float(min_clearance_nm) + float(span)
    radius = floor if measured is None else round(max(floor, measured), 6)
    return {'shape': SHAPE_SPHERE, 'radius_nm': radius, 'radius_floor_nm': floor,
            'radius_source': RADIUS_MEASURED if measured is not None and measured > floor + 1e-12 else RADIUS_FLOOR,
            'measured_shell_nm': None if measured is None else round(measured, 6),
            'measured_extent_nm': None if extent is None else round(float(extent), 6),
            'detergent_length_nm': None if length is None else round(float(length), 6),
            'shell_reach_nm': None if span is None else round(float(span), 6),
            'radius_reason': reason,
            'volume_nm3': round(4.0 / 3.0 * np.pi * radius ** 3, 6)}


def _with_density(record, count, volume_nm3) -> None:
    """Record how crowded the shape is: the count over its own volume, and the volume one detergent has.

    Reported, never acted on -- the aggregation number stays the user's number and nothing is rescaled here. The
    pair is what lets a refusal be read as "this shell is too dense for 150" rather than as a mystery.
    """
    volume = float(volume_nm3)
    record['detergents'] = int(count)
    record['estimated_density_per_nm3'] = round(count / volume, 6) if count and volume > 0 else None
    record['capacity_nm3_per_detergent'] = round(volume / count, 6) if count and volume > 0 else None


def _belt_cylinder(points, count, seed, frame, min_clearance_nm, belt_floor_nm, profile=None,
                   belt_gap_nm=0.0, min_body_gap_nm=DEFAULT_MIN_BODY_GAP_NM,
                   belt_axial_window_nm=DEFAULT_BELT_AXIAL_WINDOW_NM, belt_length_nm=_UNSET,
                   vertical_spread=VERTICAL_SPREAD, vertical_half_nm=None):
    """The belt about the protein's transmembrane cylinder, and why it is the sphere instead, or `None`.

    The cylinder is measured from the protein atoms the frame's slab holds, about the **frame's own normal**: their
    furthest distance from that axis is its **radius**; their axial extent, widened to the membrane thickness the
    frame states, is its **height**; and their count is recorded with all three. The frame is the authority for
    *which* atoms are transmembrane (its explicit slab bounds when it has them, otherwise its stated half-thickness)
    and for the axis itself.

    Every site is a detergent's **head end**, standing `length` outside the **local** surface on the outward normal
    at that detergent's own height and angle. The local surface is the furthest in-slab atom within
    `BELT_LOCAL_ANGLE_DEG` of the site's heading **and** within `belt_axial_window_nm` of the site's own height (plus
    `belt_gap_nm`, floored by `belt_floor_nm`), not the cylinder's one global maximum: a belt therefore follows the
    transmembrane bundle and steps out only over the angular sector a protruding helix occupies, and only at the
    heights that helix actually reaches, instead of standing every site in that sector off at the furthest point any
    one atom reaches. A site with no atom inside its axial window falls back to the nearest height slice in its own
    angular sector, so a thin ring still gives every site a measured surface. Its head-ward direction is that normal
    tilted by `TILT_DEGREES` about the local tangent, with the sign chosen so the head leans away from the cylinder's
    mid-plane; `pdc_build.stamp` then puts the head at the site and hangs the body back along `-direction`, so the
    tail ends up slightly closer to the axis than the head and slightly nearer the membrane's centre. The head/tail
    convention the build stamps is unchanged -- only the sites and directions are.

    The vertical half-height is `VERTICAL_SPREAD` (1.1) times the old torus's half-height, the detergent's own
    length: the same count covers a little more than the old vertical extent, symmetric about the cylinder's
    mid-plane. The sites' own heights are the golden-angle ladder's third coordinate scaled by that half-height, so
    the draw remains deterministic in the seed and the whole cylinder is covered.

    `None` is the answer when the slab holds no atom -- a stated membrane the protein is not in, or a structure whose
    atoms all sit in its soluble domains -- and when the detergent's own length cannot be measured, whether because
    no molecule was handed over or because its own structure states no coordinates. There is no measured cylinder to
    build from then, and a guessed one is indistinguishable from a measured one once it is in a run, so the caller
    keeps the sphere it had and `belt_reason` names the measurement that was missing.

    The record keeps the global cylinder measurement, the mean/min/max of the local surfaces actually used, the
    run's gap and floor, the two packing settings (`min_body_gap_nm`, `axial_window_nm`) and `radius_source`. A local
    surface above the floor is a measurement; one that is not is the floor, so a reader can still tell a measured belt
    from one the setting lifted. The old single global radius is in `cylinder['radius_nm']`; `radius_nm` itself is the
    mean local surface, because a belt whose surface varies with angle has no one surface left to report.

    The gate is applied *while the sites are drawn*: every slot of the ladder keeps its own (heading, height), and a
    site that lands within the clearance of the protein, within the overlap gate of an earlier site, within
    `BEAD_CLEARANCE_NM` of a protein bead -- or whose own body is closer than `min_body_gap_nm` to an accepted body --
    tries the module's bounded local offsets (`BELT_TRIAL_*`). A slot whose in-band trials all fail is left empty
    here and retried by the outside-band pass in `place_detergents`, so the count is the number that pass actually
    kept and the count gate refuses a count the shape could not cover. A slot is never relocated to the next ladder phase: the offsets are small nudges inside its own
    neighbourhood, which is what keeps the belt's angular and height coverage even instead of clustering sites
    wherever a pass found room. If the out-of-band fallback stands a site outside the requested band, the record's
    `placed_axial_max_nm` is the tallest placed centre and `volume_nm3` uses it; `vertical_half_band_nm` stays the band
    the run asked for.

    The draw's own counts are `detergents_drawn` (ladder slots offered to the gates), `rejected` (slots left empty
    because no trial cleared every gate), `passes` (1 when the ladder was drawn, 0 for a zero count -- the ladder is
    drawn exactly once, never re-phased) and `rejected_slots`, one record per empty slot with its own base point,
    outward normal, heading, height, failed gate and that gate's distance. The far-head repair's outcome is in the
    record's `radial_repair`; it changes positions, never the count or which slots were rejected.
    """
    frame_axis = np.asarray(unit_axis(frame.axis), dtype=float)
    bounds = _slab_bounds(frame)
    if bounds is None:
        return None, 'the membrane frame states no slab bounds and no thickness, so no cylinder can be measured'
    inside = _slab_points(points, frame_axis, bounds)
    if not len(inside):
        return None, 'the membrane frame\'s slab holds no atom of the protein, so no cylinder can be measured'
    cylinder = _transmembrane_cylinder(inside, frame_axis, bounds)
    # The stand-off: the given profile's own measured length when the caller named a body, the template's otherwise.
    length = None if belt_length_nm is None else float(belt_length_nm)
    if length is None:
        return None, ('the detergent\'s own length cannot be measured from the molecule the build carries, so the '
                      'cylinder has no surface to stand off and the placement keeps the sphere')
    # A stated half-height is the band's exact extent in nm; a blank one is the retired multiple of the detergent's
    # own length, which is what every run and preset before 2026-11-24 meant by this setting.
    half_band = (float(vertical_half_nm) if vertical_half_nm is not None
                 else float(vertical_spread) * length)
    axis = np.asarray(cylinder['axis'], dtype=float)
    origin = np.asarray(cylinder['origin'], dtype=float)
    relative = np.asarray(inside, dtype=float) - origin
    axial = relative @ axis
    radial_vectors = relative - np.outer(axial, axis)
    radial = np.linalg.norm(radial_vectors, axis=1)
    across, up = _plane_basis(axis)
    headings = np.arctan2(radial_vectors @ up, radial_vectors @ across)
    # The window is the named angle unless the protein's own atoms are sparse around the axis: a coarse-grained
    # cross-section can be four beads 90 degrees apart, and a fixed 10-degree window would then find no atom at most
    # headings and drop those sites onto a zero-radius surface. Covering the largest empty arc between adjacent
    # headings keeps every site outside the protein it is nearest; a dense bundle keeps the tight named angle.
    unique_headings = np.unique(np.round(headings, 6))
    if unique_headings.size > 1:
        gaps = np.diff(np.concatenate([unique_headings, [unique_headings[0] + 2.0 * np.pi]]))
        max_gap = float(gaps.max())
    else:
        max_gap = 2.0 * np.pi
    angular_window = max(np.deg2rad(BELT_LOCAL_ANGLE_DEG), 0.6 * max_gap)

    def surface_at(heading, height):
        """The local surface for one (heading, height): the furthest in-slab atom in its sector and axial window."""
        delta = np.abs(np.angle(np.exp(1j * (headings - float(heading)))))
        sector = delta <= angular_window
        if not sector.any():
            local = 0.0
        else:
            axial_gap = np.abs(axial - float(height))
            seen = sector & (axial_gap <= float(belt_axial_window_nm))
            if seen.any():
                local = float(radial[seen].max())
            else:
                # The nearest height slice in this sector: the protein a site level with no atom can still see, so a
                # thin ring (every atom on one plane) gives every site a measured surface rather than zero.
                nearest = float(axial_gap[sector].min())
                local = float(radial[sector & (axial_gap <= nearest + 1e-9)].max())
        return max(local + float(belt_gap_nm), float(belt_floor_nm))

    centers, directions, drawn, rejected, passes, rejected_slots = _cylinder_sites(
        count, seed, cylinder, surface_at, length, half_band, points, min_clearance_nm, profile,
        min_body_gap_nm)
    record = {
        'shape': SHAPE_CYLINDER,
        'cylinder': {
            'axis': [float(value) for value in cylinder['axis']],
            'origin_nm': [float(value) for value in cylinder['origin']],
            'radius_nm': round(float(cylinder['radius_nm']), 6),
            'height_nm': round(float(cylinder['height_nm']), 6),
            'atom_count': int(cylinder['atom_count']),
            'axis_source': cylinder['axis_source'],
            'frame_axis': [float(value) for value in frame_axis],
            'frame_thickness_nm': round(float(bounds[1] - bounds[0]), 6),
            'axial_extent_nm': round(float(cylinder['axial_extent_nm']), 6),
        },
        'slab_radius_nm': round(float(cylinder['slab_radius_nm']), 6),
        'radius_floor_nm': round(float(belt_floor_nm), 6),
        # The extra distance the run asked for between the measured surface and the belt, so the record states the
        # geometry that was actually built. It is the number the local surfaces above were computed with.
        'gap_nm': round(float(belt_gap_nm), 6),
        # The two packing settings the geometry was drawn under, so a reader can reproduce a belt that looks unusual.
        'min_body_gap_nm': round(float(min_body_gap_nm), 6),
        'axial_window_nm': round(float(belt_axial_window_nm), 6),
        'detergent_length_nm': round(float(length), 6),
        # The band the run stated: the total height the form offers (`vertical_spread_nm`, 4 nm by default) and the
        # half-height the placement reads from it. A retired multiple leaves both derived from the detergent length.
        'vertical_spread_nm': round(2.0 * float(half_band), 6),
        'vertical_half_band_nm': round(float(half_band), 6),
        'vertical_spread': round(float(vertical_spread), 6),
        'vertical_half_nm': None if vertical_half_nm is None else round(float(vertical_half_nm), 6),
        'tilt_deg': TILT_DEGREES,
        'orientation': {'policy': ORIENTATION_CYLINDER_TILTED, 'tilt_deg': TILT_DEGREES,
                        'axis_source': cylinder['axis_source']},
        'detergents_drawn': drawn, 'rejected': rejected, 'passes': passes,
        # One record per slot the gates left empty, with the slot's own base geometry and the gate it failed. This
        # is what a refusal's count and the preview's empty-slot rings read; it is not a second placement.
        'rejected_slots': rejected_slots,
        'axis': [float(value) for value in cylinder['axis']],
        'plane_low_nm': float(bounds[0]), 'plane_high_nm': float(bounds[1]), 'source': frame.source,
    }
    # One implementation of the geometry numbers (radius stats, reach, volume) fills them here and again after the
    # parking pass in `place_detergents`; a second copy in this function is what would let the two drift.
    _refresh_band_geometry(record, centers, directions, profile, float(length), float(half_band))
    record['radius_source'] = (RADIUS_MEASURED if record['radius_max_nm'] > record['radius_floor_nm'] + 1e-12
                               else RADIUS_FLOOR)
    return {'centers': centers, 'directions': directions, 'record': record, 'surface_at': surface_at}, None


def _slab_bounds(frame):
    """The frame's own slab, in absolute coordinates along its axis: explicit bounds first, else its thickness."""
    low = getattr(frame, 'plane_low_nm', None)
    high = getattr(frame, 'plane_high_nm', None)
    if low is not None and high is not None:
        return float(low), float(high)
    half = getattr(frame, 'half_thickness_nm', None)
    if half is None:
        return None
    centre = float(getattr(frame, 'centre_nm', 0.0) or 0.0)
    return centre - abs(float(half)), centre + abs(float(half))


def _slab_points(points, frame_axis, bounds):
    """The protein atoms whose position along the frame's axis lies inside its stated slab."""
    axial = np.asarray(points, dtype=float) @ frame_axis
    low, high = bounds
    return np.asarray(points, dtype=float)[(axial >= low) & (axial <= high)]


def _transmembrane_cylinder(inside, frame_axis, bounds):
    """The cylinder the transmembrane atoms state: their principal axis, radius, height and count.

    The axis is the membrane frame's normal (the membrane's own direction), so a tilted bundle still fills a
    cylinder whose ends are the membrane's planes; the record's `axis_source` states that. The radius is the furthest
    atom from that axis's line, which passes through the atoms' centroid; the slab radius
    is kept beside it as the old measurement from the frame's own axis, so a reader can see both. The height is the
    atoms' axial extent widened to the frame's stated thickness, so a thin transmembrane bundle still states the
    membrane it was measured in.
    """
    cloud = np.asarray(inside, dtype=float)
    origin = cloud.mean(axis=0)
    axis = np.asarray(frame_axis, dtype=float)
    span = float(np.linalg.norm(axis))
    axis = axis / span if span > 1e-12 else np.array([0.0, 0.0, 1.0])
    axis_source = CYLINDER_AXIS_FRAME
    centred = cloud - origin
    axial = centred @ axis
    radial = centred - np.outer(axial, axis)
    frame_axial = cloud @ frame_axis
    frame_radial = cloud - np.outer(frame_axial, frame_axis)
    return {
        'axis': axis,
        'origin': origin,
        'radius_nm': float(np.linalg.norm(radial, axis=1).max()),
        'height_nm': max(float(axial.max() - axial.min()), float(bounds[1] - bounds[0])),
        'axial_extent_nm': float(axial.max() - axial.min()),
        'atom_count': int(len(cloud)),
        'axis_source': axis_source,
        'slab_radius_nm': float(np.linalg.norm(frame_radial, axis=1).max()),
    }


def _belt_site(origin, axis, across, up, heading, height, radius_nm):
    """The head site and body direction for one (heading, height, radius) on the belt's cylinder.

    The head stands `radius_nm` out along the heading; the body is tilted `TILT_DEGREES` about the local tangent
    away from the mid-plane, so the tail the build hangs back dips towards it. Both the slot draw and the parking of
    problem heads build their candidates here, so the two cannot disagree about what a site at a height means.
    """
    outward = float(np.cos(heading)) * across + float(np.sin(heading)) * up
    candidate = origin + float(radius_nm) * outward + float(height) * axis
    lean = 1.0 if height >= 0.0 else -1.0
    direction = float(np.cos(TILT_RADIANS)) * outward + lean * float(np.sin(TILT_RADIANS)) * axis
    return candidate, direction


def _belt_trials():
    """The bounded **in-band** local offsets one belt slot may try, in order: height first, then heading, then radially.

    A trial is a small nudge inside the slot's own neighbourhood, never a move to another ladder position -- that is
    what keeps a slot that fails its gates from clustering onto a neighbour's arc. Each trial's surface is recomputed
    at its own (heading, height), so a height trial can step out of a protrusion's axial window and a radial trial can
    clear a body the local window could not see. These are the trials that stay inside the requested band; a slot
    they all fail is recorded empty and retried by the outside-band pass.
    """
    yield 0.0, 0.0, 0.0
    for offset in BELT_TRIAL_HEIGHT_NM:
        yield 0.0, offset, 0.0
    for offset in BELT_TRIAL_HEADING_DEG:
        yield float(np.deg2rad(offset)), 0.0, 0.0
    for offset in BELT_TRIAL_RADIAL_NM:
        yield 0.0, 0.0, offset


def _belt_trial_verdict(candidate, direction, profile, protein_points, kept, kept_beads,
                        min_clearance_nm, min_body_gap_nm):
    """Why one belt trial is refused, or `None` and the body its acceptance keeps.

    Every gate is authoritative and checked in the order the docstring states: the head site's clearance, the
    head-site spacing, the molecule's own body against the protein, and -- when it is positive -- the body-to-body
    gap. A refusal's reason is what the slot's own record states; an acceptance's `beads` is stacked into
    `kept_beads` so the next slot can measure its body gap without rebuilding an accepted body.
    """
    if float(np.linalg.norm(candidate - protein_points, axis=1).min()) < min_clearance_nm:
        return 'head-clearance', None
    if kept and float(np.linalg.norm(candidate - np.asarray(kept), axis=1).min()) < MIN_DISTANCE_NM:
        return 'site-spacing', None
    if body_clearance(candidate, direction, profile, protein_points) < BEAD_CLEARANCE_NM:
        return 'body-clearance', None
    beads = body_beads(candidate, direction, profile)
    reach = float(profile['reach_nm']) if profile is not None else 0.0
    if min_body_gap_nm > 0 and kept_beads.size:
        # Only a kept bead inside the gate plus the molecule's own reach can be within the gate of this body, so the
        # comparison stays small even for a full belt of a many-atom molecule.
        limit = float(min_body_gap_nm) + reach
        offsets = kept_beads - candidate
        near = kept_beads[np.einsum('ij,ij->i', offsets, offsets) <= limit * limit]
        if near.size:
            gap = beads[:, None, :] - near[None, :, :]
            if float(np.sqrt((gap * gap).sum(axis=2)).min()) < float(min_body_gap_nm):
                return 'body-gap', None
    return None, beads


def _belt_gate_distance(reason, min_clearance_nm, min_body_gap_nm) -> float:
    """The gate distance a rejected slot's ring states: the number the refusal was measured against."""
    return {'head-clearance': float(min_clearance_nm), 'site-spacing': float(MIN_DISTANCE_NM),
            'body-clearance': float(BEAD_CLEARANCE_NM), 'body-gap': float(min_body_gap_nm)}.get(reason, 0.0)


def _translate_belt(band, centers, offset_nm):
    """Move the whole belt along its axis, carrying its rejected slots and box reach with it.

    The site gate ran at the unshifted positions; the final clearance checks and the parking pass run against the
    returned centres. A rejected slot's own base is raised too, because its ring must sit where that slot would have
    stood in the frame the caller receives. `BELT_OFFSET_NM` of zero is byte-identical to no translation.
    """
    offset = float(offset_nm)
    if abs(offset) > 1e-12:
        axis = np.asarray(band['record']['cylinder']['axis'], dtype=float)
        centers = np.asarray(centers, dtype=float) + offset * axis
        for slot in band['record'].get('rejected_slots', ()):
            slot['position_nm'] = [round(float(value), 6)
                                   for value in np.asarray(slot['position_nm'], dtype=float) + offset * axis]
            slot['height_nm'] = round(float(slot['height_nm']) + offset, 6)
        # The box's z is measured from this reach; a translated belt reaches at least the old reach plus the
        # translation, so take the conservative bound rather than leave the belt outside the cell.
        band['record']['belt_reach_nm'] = round(float(band['record'].get('belt_reach_nm') or 0.0) + abs(offset), 6)
    band['record']['belt_offset_nm'] = round(offset, 6)
    return centers


def _park_belt_problems(band, centers, directions, *, profile, protein_points, min_clearance_nm, min_body_gap_nm,
                        far_radial_nm, conformations, drawn):
    """Park the belt's problem heads and refresh the record from the geometry that is finally placed."""
    record = band['record']
    axis = np.asarray(record['cylinder']['axis'], dtype=float)
    across, up = _plane_basis(axis)
    half_band = float(record['vertical_half_band_nm'])
    empty_slots = list(record.get('rejected_slots', ()))
    centers, directions, parked = _park_problem_sites(
        centers, directions, origin=np.asarray(record['cylinder']['origin_nm'], dtype=float),
        axis=axis, across=across, up=up, half_band_nm=half_band, offset_nm=float(record['belt_offset_nm']),
        length_nm=float(record['detergent_length_nm']), surface_at=band['surface_at'], profile=profile,
        protein_points=protein_points, min_clearance_nm=min_clearance_nm, min_body_gap_nm=min_body_gap_nm,
        far_radial_nm=far_radial_nm, conformations=conformations, drawn=drawn, empty_slots=empty_slots)
    unfilled = parked.pop('unfilled_slots', empty_slots)
    record['radial_repair'] = parked
    if parked['filled']:
        record['rejected'] = max(0, int(record.get('rejected', 0)) - parked['filled'])
        record['rejected_slots'] = unfilled
    _refresh_band_geometry(record, centers, directions, profile, float(record['detergent_length_nm']), half_band,
                           conformations=conformations, drawn=drawn)
    return centers, directions


def _gated_site(heading, height, *, origin, axis, across, up, length_nm, surface_at, profile, protein_points,
                other_centers, other_beads, min_clearance_nm, min_body_gap_nm, conformations, drawn, index,
                far_threshold):
    """One (heading, height) candidate with every gate applied, or `None`.

    The head's radius is the local surface at that height plus the molecule's length; its body is the template's,
    and the drawn library body when there is one. The far threshold -- when the run states one -- keeps a moved or
    newly placed head inside the belt, not just clear of the protein.
    """
    radius = surface_at(heading, height) + float(length_nm)
    candidate, direction = _belt_site(origin, axis, across, up, heading, height, radius)
    reason, beads = _belt_trial_verdict(candidate, direction, profile, protein_points, other_centers, other_beads,
                                        min_clearance_nm, min_body_gap_nm)
    if reason is not None:
        return None
    if conformations is not None and drawn is not None and body_clearance(
            candidate, direction, conformations.profiles[drawn['entries'][index]], protein_points,
            drawn['twists'][index]) < BEAD_CLEARANCE_NM:
        return None
    placed = candidate - origin
    new_radial = float(np.linalg.norm(placed - (placed @ axis) * axis))
    if far_threshold is not None and new_radial > far_threshold:
        return None
    return candidate, direction, height, new_radial, beads


def _outside_site(heading, base_height, *, prefer_above, top, bottom, origin, axis, across, up, length_nm,
                  surface_at, profile, protein_points, other_centers, other_beads, min_clearance_nm,
                  min_body_gap_nm, conformations, drawn, index, far_threshold):
    """The first accepted place outside the band, on the preferred side then the other, or `None`.

    A side gets the small heights first and then the placement's small heading turns, because the same height can be
    blocked at the head's own angle while a neighbouring one is free. This is the one search the empty-slot fill and
    the parking of problem heads both use, so a slot and a moved head are placed by the same rule.
    """
    for above in ((True, False) if prefer_above else (False, True)):
        face = top if above else bottom
        for step in BELT_PARK_OUTSIDE_NM:
            height = float(face + step if above else face - step)
            for turn in (0.0, *BELT_TRIAL_HEADING_DEG):
                accepted = _gated_site(heading + float(np.deg2rad(turn)), height, origin=origin, axis=axis,
                                       across=across, up=up, length_nm=length_nm, surface_at=surface_at,
                                       profile=profile, protein_points=protein_points,
                                       other_centers=other_centers, other_beads=other_beads,
                                       min_clearance_nm=min_clearance_nm, min_body_gap_nm=min_body_gap_nm,
                                       conformations=conformations, drawn=drawn, index=index,
                                       far_threshold=far_threshold)
                if accepted is not None:
                    return above, height, accepted
    return None


def _park_problem_sites(centers, directions, *, origin, axis, across, up, half_band_nm, offset_nm, length_nm,
                        surface_at, profile, protein_points, min_clearance_nm, min_body_gap_nm, far_radial_nm,
                        conformations=None, drawn=None, empty_slots=()):
    """Place the belt's empty slots and park its problem heads with one outside-band search.

    The two jobs are the same question asked of two sets of positions:

    * an **empty slot** (a ladder site every in-band trial refused) is retried just outside the band at its own
      heading;
    * a **problem head** -- far outside the belt's median sideways distance, or closer to the protein than its gate,
      after the belt's vertical translation or because its drawn library body reaches in -- is moved to such a place
      if its own height cannot hold it (the in-band heights are tried first).

    `_outside_site` is the one search: the side the belt has used less so far, the heights in `BELT_PARK_OUTSIDE_NM`
    beyond each face, and the placement's small heading turns. A candidate is accepted only when every gate passes,
    its carried body (template and drawn library body) keeps `BEAD_CLEARANCE_NM` from the protein, and -- when a far
    threshold is stated -- its head lands inside the belt. A head or slot with no such place keeps its position (a
    slot stays empty), so the requested count is never silently reduced.

    Empty slots are filled first, in ladder order, so the count gate sees them; the problem heads are then parked in
    ladder order. The record states the median and threshold, how many slots were filled, the side split and how many
    far/too-close heads remain. The slots that are still empty are returned in `unfilled_slots` for the caller's
    record.
    """
    centers = np.array(centers, dtype=float, copy=True)
    directions = np.array(directions, dtype=float, copy=True)
    relative = centers - origin
    heights = relative @ axis
    radial = np.linalg.norm(relative - np.outer(heights, axis), axis=1)
    median = float(np.median(radial))
    far_threshold = (median + float(far_radial_nm)) if float(far_radial_nm) > 0 else None
    template_bodies = [body_beads(center, direction, profile) for center, direction in zip(centers, directions)]
    top = offset_nm + half_band_nm
    bottom = offset_nm - half_band_nm
    moved = moved_inside = filled = parked_above = parked_below = 0

    def others(index):
        return [other for other in range(len(centers)) if other != index]

    def other_beads(indices):
        return np.vstack([template_bodies[other] for other in indices]) if indices else np.empty((0, 3), dtype=float)

    # Empty slots first: the count gate is the reason a run is refused, so a place found here is worth more than a
    # parked head. The slot's own heading and (translated) height are the base, and its draw index is the next one.
    unfilled_slots = []
    for slot in empty_slots:
        base_heading = float(slot['heading_rad'])
        base_height = float(slot['height_nm'])
        index = len(centers)
        prefer_above = (parked_above < parked_below
                        or (parked_above == parked_below and base_height >= offset_nm))
        accepted = _outside_site(base_heading, base_height, prefer_above=prefer_above, top=top, bottom=bottom,
                                 origin=origin, axis=axis, across=across, up=up, length_nm=length_nm,
                                 surface_at=surface_at, profile=profile, protein_points=protein_points,
                                 other_centers=list(centers), other_beads=other_beads(list(range(len(centers)))),
                                 min_clearance_nm=min_clearance_nm, min_body_gap_nm=min_body_gap_nm,
                                 conformations=conformations, drawn=drawn, index=index,
                                 far_threshold=far_threshold)
        if accepted is None:
            unfilled_slots.append(slot)
            continue
        above, height, (candidate, direction, height, new_radial, beads) = accepted
        centers = np.vstack([centers, candidate])
        directions = np.vstack([directions, direction])
        heights = np.append(heights, height)
        radial = np.append(radial, new_radial)
        template_bodies.append(beads)
        filled += 1
        if above:
            parked_above += 1
        else:
            parked_below += 1

    def head_gap(center):
        return float(np.linalg.norm(np.asarray(protein_points) - center, axis=1).min())

    def drawn_gap(index, center, direction):
        if conformations is None or drawn is None:
            return None
        return body_clearance(center, direction, conformations.profiles[drawn['entries'][index]],
                              protein_points, drawn['twists'][index])

    def problem_sets(head_gaps, template_gaps, drawn_gaps):
        far = set() if far_threshold is None else {
            index for index in range(len(centers)) if radial[index] > far_threshold}
        close = {index for index in range(len(centers))
                 if head_gaps[index] < float(min_clearance_nm)
                 or template_gaps[index] < BEAD_CLEARANCE_NM
                 or (drawn_gaps is not None and drawn_gaps[index] < BEAD_CLEARANCE_NM)}
        return far, close

    head_gaps = [head_gap(center) for center in centers]
    template_gaps = [body_clearance(center, direction, profile, protein_points)
                     for center, direction in zip(centers, directions)]
    drawn_gaps = ([drawn_gap(index, center, direction) for index, (center, direction) in enumerate(zip(centers, directions))]
                  if conformations is not None and drawn is not None else None)
    far_initial, close_initial = problem_sets(head_gaps, template_gaps, drawn_gaps)

    for index in sorted(far_initial | close_initial):
        others_index = others(index)
        other_centers = [centers[other] for other in others_index]
        other_beads_list = other_beads(others_index)
        offset = centers[index] - origin
        heading = float(np.arctan2(offset @ up, offset @ across))
        base = float(heights[index])
        accepted = None
        for step in BELT_PARK_INSIDE_NM:
            accepted = _gated_site(heading, float(np.clip(base + step, bottom, top)), origin=origin, axis=axis,
                                   across=across, up=up, length_nm=length_nm, surface_at=surface_at,
                                   profile=profile, protein_points=protein_points, other_centers=other_centers,
                                   other_beads=other_beads_list, min_clearance_nm=min_clearance_nm,
                                   min_body_gap_nm=min_body_gap_nm, conformations=conformations, drawn=drawn,
                                   index=index, far_threshold=far_threshold)
            if accepted is not None:
                moved_inside += 1
                break
        if accepted is None:
            prefer_above = (parked_above < parked_below
                            or (parked_above == parked_below and base >= offset_nm))
            outside = _outside_site(heading, base, prefer_above=prefer_above, top=top, bottom=bottom,
                                    origin=origin, axis=axis, across=across, up=up, length_nm=length_nm,
                                    surface_at=surface_at, profile=profile, protein_points=protein_points,
                                    other_centers=other_centers, other_beads=other_beads_list,
                                    min_clearance_nm=min_clearance_nm, min_body_gap_nm=min_body_gap_nm,
                                    conformations=conformations, drawn=drawn, index=index,
                                    far_threshold=far_threshold)
            if outside is None:
                continue
            above, height, accepted = outside
            if above:
                parked_above += 1
            else:
                parked_below += 1
        if accepted is None:
            continue
        candidate, direction, height, new_radial, beads = accepted
        centers[index] = candidate
        directions[index] = direction
        heights[index] = height
        radial[index] = new_radial
        template_bodies[index] = beads
        moved += 1

    head_gaps = [head_gap(center) for center in centers]
    template_gaps = [body_clearance(center, direction, profile, protein_points)
                     for center, direction in zip(centers, directions)]
    drawn_gaps = ([drawn_gap(index, center, direction) for index, (center, direction) in enumerate(zip(centers, directions))]
                  if conformations is not None and drawn is not None else None)
    far_after, close_after = problem_sets(head_gaps, template_gaps, drawn_gaps)
    return centers, directions, {
        'distance_nm': round(float(far_radial_nm), 6),
        'median_radius_nm': round(median, 6),
        'threshold_nm': None if far_threshold is None else round(far_threshold, 6),
        'inside_heights_nm': list(BELT_PARK_INSIDE_NM), 'outside_nm': list(BELT_PARK_OUTSIDE_NM),
        'heading_offsets_deg': [0.0, *BELT_TRIAL_HEADING_DEG],
        'filled': filled, 'moved': moved, 'moved_inside': moved_inside,
        'parked_above': parked_above, 'parked_below': parked_below,
        'far_initial': len(far_initial), 'still_far': len(far_after),
        'too_close_initial': len(close_initial), 'still_too_close': len(close_after),
        'unfilled_slots': unfilled_slots,
    }


def _refresh_band_geometry(record, centers, directions, profile, length_nm, half_band_nm,
                           conformations=None, drawn=None):
    """Recompute a belt's recorded radius, reach and volume after heads were parked outside the band.

    The parking pass moves heads, so the mean/min/max surface, the actual axial reach and the occupied volume are
    stale. They are measured again from the final centres and the bodies the gates used, so the preview's box and
    the run's report describe the placed system and not the pre-parking one. The axial reach is the larger of the
    template bodies' and the drawn library bodies', because the cell must hold the bodies the stage stamps.
    """
    origin = np.asarray(record['cylinder']['origin_nm'], dtype=float)
    axis = np.asarray(record['cylinder']['axis'], dtype=float)
    frame_axis = np.asarray(record['cylinder']['frame_axis'], dtype=float)
    relative = np.asarray(centers, dtype=float) - origin
    heights = relative @ axis
    radial = np.linalg.norm(relative - np.outer(heights, axis), axis=1)
    surfaces = radial - float(length_nm)
    floor = float(record['radius_floor_nm'])
    mean_surface = float(surfaces.mean()) if surfaces.size else floor
    min_surface = float(surfaces.min()) if surfaces.size else floor
    max_surface = float(surfaces.max()) if surfaces.size else floor
    placed_axial_max = float(np.abs(heights).max()) if heights.size else 0.0
    record['radius_nm'] = round(mean_surface, 6)
    record['radius_min_nm'] = round(min_surface, 6)
    record['radius_max_nm'] = round(max_surface, 6)
    record['cylinder']['surface_radius_nm'] = round(mean_surface, 6)
    record['cylinder']['surface_radius_min_nm'] = round(min_surface, 6)
    record['cylinder']['surface_radius_max_nm'] = round(max_surface, 6)
    record['placed_axial_max_nm'] = round(placed_axial_max, 6)
    if not len(centers):
        belt_reach = 0.0
    elif profile is not None:
        body = np.concatenate([body_beads(center, direction, profile) for center, direction in zip(centers, directions)])
        belt_reach = float(np.abs(body @ frame_axis).max())
    else:
        belt_reach = float(np.abs(np.asarray(centers, dtype=float) @ frame_axis).max()) + float(length_nm)
    if conformations is not None and drawn is not None:
        drawn_body = np.concatenate([
            body_beads(center, direction, conformations.profiles[drawn['entries'][index]], drawn['twists'][index])
            for index, (center, direction) in enumerate(zip(centers, directions))])
        belt_reach = max(belt_reach, float(np.abs(drawn_body @ frame_axis).max()))
    record['belt_reach_nm'] = round(belt_reach, 6)
    record['volume_nm3'] = round(np.pi * ((mean_surface + float(length_nm)) ** 2 - mean_surface ** 2)
                                 * (2.0 * max(float(half_band_nm), placed_axial_max)), 6)


def _cylinder_sites(count, seed, cylinder, surface_at, length, half_band, protein_points,
                    min_clearance_nm, profile=None, min_body_gap_nm=0.0):
    """`count` head sites outside the cylinder's **local** lateral surface, one per golden-angle ladder slot.

    The ladder is `pack_micelle`'s (`golden_angle_directions`), so both lattice shapes are one arrangement: its
    azimuths become the belt's angles around the cylinder and its third coordinate the height inside the vertical
    band, scaled by `half_band`. `surface_at(heading, height)` answers the height-aware surface radius of the atom
    field around (heading, height) (plus the run's gap and floor), and a site is that surface point plus `length`
    along the outward normal -- so every head end is outside the protein near its own heading and height by the
    molecule's reach, not by whatever the single furthest atom anywhere on the cylinder happened to reach.

    The direction is that outward normal tilted by `TILT_DEGREES` about the local tangent. The sign is chosen from
    the site's side of the cylinder's mid-plane: the head leans away from the mid-plane, so the tail -- which the
    build hangs back along `-direction` -- dips towards it, and its radial component is always smaller than the
    head's. Every site is its own angle, height and direction; no single heading is shared by the belt.

    **Each slot keeps the ladder's own (heading, height), and every slot that fails a gate is nudged.** Its base
    position is the first trial; when any gate refuses it, the module's bounded local offsets (`_belt_trials`) are
    tried -- height first, then heading, then radially outward -- and the first trial that clears every gate is
    accepted. A slot whose in-band trials all fail is recorded empty; the outside-band pass in `place_detergents`
    later retries it with the same two-sided heights and heading turns it uses for the placed problem heads. Trials
    are small nudges inside the slot's own neighbourhood, never a move to another ladder position, and the next
    pass's phase is never used to replace a refused slot, so coverage stays the ladder's own even spacing instead of
    clustering wherever a pass found room.

    Four gates decide a trial: the **head site** must keep `min_clearance_nm` from every protein bead (the number the
    placement reports), no two head sites may be closer than `MIN_DISTANCE_NM`, the detergent's **own body**
    (`body_beads` along the direction) must keep `BEAD_CLEARANCE_NM` from every protein bead, and -- when
    `min_body_gap_nm` is positive -- no body bead may be closer than that to any bead of an already accepted body.
    The last gate is what `MIN_DISTANCE_NM` alone cannot see: two bodies whose heads are legal can still overlap.
    The in-band trials keep the vertical band by clipping every height inside `[-half_band, half_band]`; only the
    documented out-of-band fallback stands a site outside it, and then by at most `half_band + 1.0` nm.

    A rejected slot is recorded with its **own base** coordinate, outward normal, heading, height, the gate it failed
    and that gate's distance; the record is what the refusal's count and the preview's empty-slot rings read.

    The belt's vertical translation and the parking of protruding or too-close heads happen after this function,
    in `place_detergents`, where the final geometry and the drawn library bodies are known; this draw's own
    outcome is the six values below.
    """
    axis = np.asarray(cylinder['axis'], dtype=float)
    origin = np.asarray(cylinder['origin'], dtype=float)
    across, up = _plane_basis(axis)
    kept: list[np.ndarray] = []
    kept_directions: list[np.ndarray] = []
    kept_beads = np.empty((0, 3), dtype=float)
    drawn = rejected = 0
    rejected_slots = []
    ladder = golden_angle_directions(count, seed)
    base_headings = np.arctan2(ladder[:, 1], ladder[:, 0])
    # The ladder's third coordinate is the old torus's meridian fraction, so its axial part is sin(pi/2 * z):
    # scaling that fraction by VERTICAL_SPREAD makes the measured head-height spread exactly 1.5x the old one.
    base_heights = np.sin(0.5 * np.pi * ladder[:, 2]) * half_band

    def try_site(heading, height, radial_offset=0.0):
        """One (heading, height, radial) trial: its accepted (candidate, direction, beads), or `None` and the reason.

        The local surface is re-measured at the trial's own (heading, height), and the tilt's sign comes from that
        height, so an out-of-band height leans away from the mid-plane exactly as an in-band one does.
        """
        radius = surface_at(heading, height) + float(radial_offset) + length
        candidate, direction = _belt_site(origin, axis, across, up, heading, height, radius)
        reason, beads = _belt_trial_verdict(candidate, direction, profile, protein_points, kept,
                                            kept_beads, min_clearance_nm, min_body_gap_nm)
        if reason is not None:
            return None, reason
        return (candidate, direction, beads), None

    for base_heading, base_height in zip(base_headings, base_heights):
        if len(kept) >= count:
            break
        drawn += 1
        base_outward = float(np.cos(base_heading)) * across + float(np.sin(base_heading)) * up
        base_radius = surface_at(base_heading, base_height) + length
        base_candidate = origin + base_radius * base_outward + base_height * axis
        base_reason = None
        site = None
        for heading_offset, height_offset, radial_offset in _belt_trials():
            height = float(np.clip(base_height + height_offset, -half_band, half_band))
            heading = float(base_heading + heading_offset)
            site, reason = try_site(heading, height, radial_offset)
            if site is not None:
                break
            if heading_offset == 0.0 and height_offset == 0.0 and radial_offset == 0.0:
                base_reason = reason
        accepted = site is not None
        if accepted:
            candidate, direction, beads = site
            kept.append(candidate)
            kept_directions.append(direction)
            kept_beads = np.vstack([kept_beads, beads]) if kept_beads.size else beads
        if not accepted:
            rejected += 1
            rejected_slots.append({
                'position_nm': [round(float(value), 6) for value in base_candidate],
                'normal_nm': [round(float(value), 6) for value in base_outward],
                'heading_rad': round(float(base_heading), 6),
                'height_nm': round(float(base_height), 6),
                'reason': base_reason,
                'gate_nm': round(_belt_gate_distance(base_reason, min_clearance_nm, min_body_gap_nm), 6),
            })
    passes = 1 if count else 0
    if not kept:
        return np.empty((0, 3)), np.empty((0, 3)), drawn, rejected, passes, rejected_slots
    return np.asarray(kept), np.asarray(kept_directions), drawn, rejected, passes, rejected_slots


def _plane_basis(axis):
    """Two unit vectors spanning the membrane plane, chosen from the axis, so the belt faces whichever way it does."""
    reference = np.array([1.0, 0.0, 0.0]) if abs(axis[0]) < 0.9 else np.array([0.0, 1.0, 0.0])
    across = reference - axis * float(np.dot(reference, axis))
    across = across / np.linalg.norm(across)
    return across, np.cross(axis, across)


def _self_assemble(points, count, seed, *, radius_nm, min_clearance_nm, margin_nm, initial_z_nm,
                   initial_x_nm=None, initial_y_nm=None, placement_margin_nm=0.0, profile=None):
    """A random cloud of `count` detergents inside the cell the protein is inserted into, off the protein.

    The region is the box `pdc_box.initial_box` states for the protein -- the protein's own extent plus the margin in
    x and y, and the stated initial z -- centred on the protein, and then inset by `placement_margin_nm`:
    `placement_margin_nm` is the total amount the region is smaller than the cell in each dimension, so half of it
    comes off each wall and the cell itself is unchanged. `0.0` is the cell's own extent, which is exactly every
    placement before the setting existed and what an old prepared run's missing key reads as.

    An empty micelle has no extent to measure: a run that states a starting box (any of `initial_x_nm`,
    `initial_y_nm`, `initial_z_nm`) is sampled inside that cell, per axis by the box module's own rule (a stated
    value is the dimension, a blank axis falls back to the radius cube's axis), then inset like the protein's region.
    An empty micelle that states no axis keeps the radius cube unchanged: its cell is derived from the cloud itself,
    so there is no cell to inset.

    **Orientation is drawn, not inherited.** Each detergent's direction is a normal draw (three Gaussian components,
    normalised) from the same generator and in the same order as its site, so the cloud's orientations are uniform on
    the sphere instead of all being the one radial of the cloud's centre -- which made every molecule at the top and
    every molecule at the side point the same way. Each is then flipped, never rotated, so the head faces away from
    the protein: away from the nearest protein bead to its site, or -- for an empty micelle, which has no protein --
    away from the cloud's own centre. The flip leaves the *spread* alone (it only decides which end of the drawn axis
    is the head) and keeps the chemists' requirement that a head faces the water. `ORIENTATION_RANDOM_OUTWARD`
    records the policy.

    One `numpy` generator seeded by the build's seed is the entire source of randomness; a draw that lands on the
    protein, on an earlier detergent, or -- with a molecule whose own beads are readable -- whose **body** reaches
    within `BEAD_CLEARANCE_NM` of a protein bead, is discarded, not nudged.
    """
    rng = np.random.default_rng(seed)
    cell = None
    if points is not None and len(points):
        middle = points.mean(axis=0)
        z = DEFAULT_INITIAL_Z_NM if initial_z_nm is None else initial_z_nm
        cell = np.asarray(_initial_box(points, margin_nm, z, initial_x_nm, initial_y_nm), dtype=float)
    else:
        middle = np.zeros(3, dtype=float)
        cube = 2.0 * radius_nm
        if any(value is not None for value in (initial_x_nm, initial_y_nm, initial_z_nm)):
            z = DEFAULT_INITIAL_Z_NM if initial_z_nm is None else initial_z_nm
            from detergent_pdc.execution.adapters.pdc_box import cell_axis
            cell = np.asarray([cell_axis(initial_x_nm, cube, 'x'), cell_axis(initial_y_nm, cube, 'y'),
                               cell_axis(z, cube, 'z')], dtype=float)
        else:
            # No stated box: the cell is the cloud itself, so it is not the cell the margin insets.
            extents = np.full(3, cube, dtype=float)
    if cell is not None:
        extents = cell - float(placement_margin_nm)
        if np.any(extents <= 0.0):
            index = int(np.argmin(extents))
            raise ValueError(f'placement margin {float(placement_margin_nm):g} nm leaves no room in the '
                             f'{cell[index]:g} nm {"xyz"[index]} extent of the placement cell')
    low, high = middle - extents / 2.0, middle + extents / 2.0

    accepted: list[np.ndarray] = []
    headings: list[np.ndarray] = []
    # A bounded number of draws. A region that cannot hold the count returns what it could place, and the count gate
    # then reports it as an impossible packing, rather than the sampler looping forever on a request with no answer.
    for _ in range(max(1000, 200 * count)):
        if len(accepted) >= count:
            break
        candidate = rng.uniform(low, high)
        drawn = rng.standard_normal(3)
        span = float(np.linalg.norm(drawn))
        direction = drawn / span if span > 1e-12 else np.array([0.0, 0.0, 1.0])
        nearest, nearest_point = None, None
        offsets = distances = None
        if points is not None and len(points):
            offsets = points - candidate
            distances = np.einsum('ij,ij->i', offsets, offsets)
            closest = int(np.argmin(distances))
            nearest, nearest_point = float(np.sqrt(distances[closest])), points[closest]
            if nearest < min_clearance_nm:
                continue
        if accepted and float(np.linalg.norm(candidate - np.asarray(accepted), axis=1).min()) < MIN_DISTANCE_NM:
            continue
        # The head faces away from what the detergent is up against: the protein bead nearest its site, or the
        # cloud's centre when there is no protein to be near. The flip comes **before** the body gate, because it
        # moves the body to the site's other side and the bead that has to be measured is the one that will be
        # stamped -- gate first and flipped after accepts a body nobody measured.
        away = (candidate - nearest_point) if nearest_point is not None else (candidate - middle)
        if float(np.dot(direction, away)) < 0:
            direction = -direction
        if body_clearance(candidate, direction, profile, points, offsets=offsets,
                          squared=distances) < BEAD_CLEARANCE_NM:
            continue
        accepted.append(candidate)
        headings.append(direction)

    centers = np.asarray(accepted, dtype=float) if accepted else np.empty((0, 3))
    directions = np.asarray(headings, dtype=float) if headings else np.empty((0, 3))
    return centers, directions


def _initial_box(points, margin_nm, initial_z_nm, initial_x_nm=None, initial_y_nm=None):
    """The box rule, imported where it is used: `pdc_box` is otherwise only reached through the build entry point.

    A stated x or y is the cell the reader asked for, so a self-assembly cloud is sampled inside exactly that box:
    widening or clipping it afterwards would describe a region the detergents did not come from.
    """
    from detergent_pdc.execution.adapters.pdc_box import initial_box

    return initial_box([list(point) for point in points], margin_nm=margin_nm, initial_z_nm=initial_z_nm,
                       initial_x_nm=initial_x_nm, initial_y_nm=initial_y_nm)
