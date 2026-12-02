"""The first look at a completed trajectory: RMSD, radius of gyration, shape, RMSF, energy and the stage traces.

One sequential pass over the run's latest playable segment, sampled to at most `MAX_FRAMES` frames. The questions are
the ones a reader asks before any modelling claim: did the protein (or, in an empty micelle, the largest detergent
aggregate) keep its shape, how large is it, how many detergent molecules stay in one aggregate, and do the
temperature, pressure and potential hold still. The record keeps the full series statistics, the gyration tensor's
shape descriptors, per-atom RMSF, the end-to-end distance on a small subject, and one summary per EDR term. A third
row of the figure draws the equilibration legs' own traces -- the minimisation potential against step, the NVT
temperature and the NPT pressure against time -- as bounded samples of one term each rather than a second EDR copy.

Every inter-molecular distance is minimum-image. The run's `whole.xtc` makes molecules whole and centres the whole
system, but it does not cluster the micelle; a micelle across a box face would otherwise read as two fragments and
its radius of gyration would span two periodic images. Measured on a 9.4 nm box: the raw reading swung the largest
aggregate between 26 and 92 molecules and Rg between 2.25 and 5.36 nm, while the minimum-image answer was one
92-molecule aggregate with Rg 2.09-2.15 nm at every sampled frame.

Nothing here decides whether a run is scientifically valid. The output is a figure, a JSON record of the series it
drew, and a sentence saying what was measured and on how many sampled frames.
"""
import math
import os
import re
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np

from ... import features, files
from ...execution import tools
from . import frame_series, readers, segments, structures
from .statistics import series_summary

try:
    import MDAnalysis as mda
    from scipy.spatial.distance import cdist
except ImportError:  # a trajectory overview needs a reader and a distance matrix; `run` refuses in its own words
    mda = cdist = None

#: The most frames one overview reads: the shared sampling bound (`readers.MAX_FRAMES`).
MAX_FRAMES = readers.MAX_FRAMES
#: The `gmx energy` terms the figure draws, in the order the XVG columns appear.
ENERGY_TERMS = ('Temperature', 'Pressure', 'Potential')
#: The energy terms whose statistics belong with the thermodynamics, whatever else the EDR holds.
ENERGY_COMPONENTS = ('Angle', 'Proper-Dih.', 'Improper-Dih.', 'Bond', 'LJ-14', 'Coulomb-14',
                     'LJ-(SR)', 'Coulomb-(SR)', 'Coul.-recip.', 'Potential')
#: How many energy points the record keeps, so the JSON stays a summary rather than a second copy of the EDR.
ENERGY_POINTS = 600
#: The moving average drawn over the raw samples: a centred window of about this fraction of the plotted points,
#: floored at two samples and capped so a long energy series keeps its shape instead of flattening to one line.
SMOOTHING_FRACTION = 0.05
#: The largest subject whose O(N²) quantities are measured: the pairwise end-to-end distance per sampled frame and
#: the per-atom RMSF list. Above it the record keeps the aggregate RMSF and says why end-to-end is absent.
PAIR_ATOM_CAP = 512
#: How many candidate bead pairs one aggregate block holds before the next: a micelle's candidate set is evaluated in
#: bounded blocks, so no (atoms x atoms) matrix is ever materialised for a bead-heavy system.
AGGREGATE_PAIR_BLOCK = 4_000_000
#: A potential slope below this (kJ/mol per ns) is read as no drift, so the energy-balance ratio is not a division
#: by rounding noise.
SLOPE_EPSILON = 1e-9


def _window(length):
    """The moving-average window for a series of `length` points."""
    return max(2, min(25, round(length * SMOOTHING_FRACTION)))


def _moving_average(values, window):
    """A centred moving average, averaging only the points that exist at each end (never zero-padding them away)."""
    values = np.asarray(list(values), dtype=float)
    if values.size < 2:
        return values.copy()
    half = max(0, (max(1, min(int(window), values.size)) - 1) // 2)
    cumulative = np.concatenate(([0.0], np.cumsum(values)))
    return np.array([(cumulative[min(values.size, index + half + 1)] - cumulative[max(0, index - half)])
                     / (min(values.size, index + half + 1) - max(0, index - half))
                     for index in range(values.size)])


def _run_type(work):
    return segments._manifest(work).get('run_type')


def _segment(run_dir):
    """The latest playable segment of the run, or `None` when it offers no trajectory."""
    answer = segments.segments(Path(run_dir), _run_type(run_dir))
    playable = [entry for entry in answer.get('segments', [])
                if entry.get('trajectory') and not entry.get('duplicate_of')]
    return playable[-1] if playable else None


#: The energy file names a GROMACS leg writes, most specific first. Explicit, never a glob: a stage also holds
#: `eq.edr` and `min.edr`, and either would answer a production trajectory.
ENERGY_NAMES = ('md.edr', 'run.edr')

#: Every equilibration leg a run can write, the energy file each carries, and the one term its trace draws. Explicit,
#: never a glob: `4_CG_sim` holds `min.edr`, `eq.edr` and `md.edr` in one directory, so a glob would let a production
#: request answer with the minimisation file. First existing candidate wins per leg, and a leg whose file or term is
#: absent is simply omitted from the record.
STAGE_ENERGY = {
    'minimisation': {'term': 'Potential', 'x_unit': 'step',
                     'candidates': ('03_minimization/run.edr', '4_CG_sim/min.edr', '03_minimisation/system.edr')},
    'nvt': {'term': 'Temperature', 'x_unit': 'time_ps',
            'candidates': ('04_nvt/run.edr', '4_CG_sim/eq.edr', '04_nvt/system.edr')},
    'npt': {'term': 'Pressure', 'x_unit': 'time_ps',
            'candidates': ('05_npt/run.edr', '4_CG_sim/eq.edr', '05_npt/system.edr')},
}

#: The production leg's energy file, by the paths a run records it under. `_energy` falls back to these when the
#: trajectory's own sibling search finds nothing, before the old single-staged-file guess.
PRODUCTION_ENERGY = ('07_reference/run.edr', '06_production/run.edr',
                     '4_CG_sim/md.edr', '06_assessment/prod/run.edr')

#: The third figure row, in the order the run runs the legs: the record's leg, its title and its y-axis label.
STAGE_PANELS = (
    ('minimisation', 'Minimisation potential', 'Potential (kJ/mol)'),
    ('nvt', 'Equilibration temperature', 'Temperature (K)'),
    ('npt', 'Equilibration pressure', 'Pressure (bar)'),
)


def _energy_beside(trajectory):
    """The energy file of the leg that wrote `trajectory`, or `None`.

    A stage writes a trajectory and the energy file it belongs to in the same directory. One case separates them:
    the AA-CG pipeline extracts the solute into `prod/lig_CG.xtc` while the leg's `md.edr` stays in the stage
    directory above. So the search is the trajectory's own directory first, then that directory's parent. The names
    are explicit because a glob would happily return `eq.edr` or `min.edr` for a production trajectory.
    """
    trajectory = Path(trajectory)
    for directory in (trajectory.parent, trajectory.parent.parent):
        for name in (f'{trajectory.stem}.edr', *ENERGY_NAMES):
            candidate = directory / name
            if candidate.is_file():
                return candidate
    return None


def _reference_leg_energy(trajectory):
    """The production leg's energy file for an AA reference publication, or `None`.

    An AA-only run's reviewable trajectory is `07_reference/lig.xtc`, extracted from `06_production/run.xtc` by
    `gmx trjconv`; the leg's energy stays in the production stage directory rather than beside the extracted solute.
    Only that leg is considered: `05_npt/run.edr` and `04_nvt/run.edr` describe other segments of the run.
    """
    stage_root = Path(trajectory).parent.parent
    candidate = stage_root / '06_production' / 'run.edr'
    return candidate if candidate.is_file() else None


def sources(run_dir, payload=None):
    """Stage the latest segment's trajectory, structure and energy files; nothing else from the run.

    The producer finds the pair again by scanning the staged tree, so the hook and the producer cannot disagree
    about *which* segment this overview describes without disagreeing about the run itself: the staged tree holds
    exactly the one trajectory the hook chose. The production energy file is the leg's own, found by
    `_energy_beside`: beside the trajectory, or in the stage directory above it when the trajectory is an extracted
    solute. An AA-only run's extracted reference has no sibling energy, so its production leg's `.edr` is staged
    instead. The equilibration legs are staged explicitly from `STAGE_ENERGY`: the producer reads one term from each,
    and a leg with no file is not an error -- it is a run whose equilibration the record cannot show.
    """
    run_dir = Path(run_dir)
    chosen = _segment(run_dir)
    if chosen is None:
        return {}
    # The leg's own mdrun output when the segmenter names one: the producer gathers the frames it samples with
    # `trjconv`, so the 2.8 GB `whole.xtc` a pdc stage derives is no longer read here.
    relative = chosen.get('raw') or chosen['trajectory']
    entries = frame_series.sources(run_dir, {'trajectory': relative, 'structure': chosen['structure']})
    trajectory = segments.present(run_dir, relative)
    run_input = _run_input_beside(trajectory) if trajectory is not None else None
    if run_input is not None and run_input.is_relative_to(run_dir):
        entries[str(run_input.relative_to(run_dir))] = run_input
    if trajectory is not None:
        edr = _energy_beside(trajectory)
        if edr is None and _run_type(run_dir) == 'aa_only':
            edr = _reference_leg_energy(trajectory)
        if edr is not None and edr.is_relative_to(run_dir):
            entries[str(edr.relative_to(run_dir))] = edr
    for spec in STAGE_ENERGY.values():
        for relative in spec['candidates']:
            found = segments.present(run_dir, relative)
            if found is not None and found.is_relative_to(run_dir):
                entries.setdefault(str(found.relative_to(run_dir)), found)
                break
    return entries


def _chosen(work):
    """The staged trajectory this overview reads: the largest `.xtc`, with its sibling structure."""
    try:
        return readers.chosen_trajectory(work)
    except readers.MissingTrajectory:
        # The error the inline `max()` this replaced raised for a work tree with no trajectory.
        raise ValueError('max() iterable argument is empty') from None
    except readers.MissingStructure as error:
        raise ValueError(f'the run stages no structure beside {error.trajectory.name}, so its atoms cannot be '
                         'read') from None


#: The frames this producer samples, made whole: written beside the record and removed before it is returned.
SAMPLE = 'overview-sample.xtc'


def _run_input_beside(trajectory):
    """The leg's run input beside a trajectory: its own stem, then `run.tpr`, then `topol.tpr`."""
    directory = Path(trajectory).parent
    for name in (f'{Path(trajectory).stem}.tpr', 'run.tpr', 'topol.tpr'):
        candidate = directory / name
        if candidate.is_file():
            return candidate
    return None


def _whole_sample(work, trajectory, structure, indices):
    """Write the sampled frames of the staged trajectory, made whole, and answer `(universe, treatment)`.

    The staged trajectory is the leg's own mdrun output, where a molecule across a box face is written as two pieces.
    Every number below is molecular geometry, and `_unwrap` moves whole molecules into one image rather than gluing a
    split one back together, so the frames are gathered before they are measured -- at sample size, not on the leg's
    2.8 GB. Measured on the 500 ns leg: 0.2 s to write 40 frames by indexed reads and 0.8 s for the conversion,
    against 93 s for the stage's converted `whole.xtc`. The sample is an intermediate; `run` deletes it.

    The gather is `gmx trjconv -pbc mol -center`, the tool and the operation the stage itself used, so the positions
    are the ones that conversion produces. A tree with no run input beside its trajectory (a fixture, or a run that
    kept no `.tpr`) has no tool to read the molecule split with, so its molecules are gathered in numpy instead: each
    molecule's atoms move to the image nearest its first atom. That is the same minimum-image move `_unwrap`
    documents, and its limit is the same one -- a molecule wider than half a box is not one image.
    """
    raw, target = work / 'overview-raw.xtc', Path(work) / SAMPLE
    gmx, tpr = tools.tool_path('gmx'), _run_input_beside(trajectory)
    universe = mda.Universe(str(structure), str(trajectory))
    if gmx is not None and tpr is not None:
        with mda.Writer(str(raw), universe.atoms.n_atoms) as writer:
            for index in indices:
                universe.trajectory[int(index)]
                writer.write(universe.atoms)
        result = subprocess.run([gmx, 'trjconv', '-s', str(tpr), '-f', str(raw), '-o', str(target), '-pbc', 'mol',
                                 '-center'], cwd=str(work), input='System\nSystem\n', capture_output=True,
                                text=True, timeout=1800)
        raw.unlink(missing_ok=True)
        if result.returncode:
            raise RuntimeError(f'gmx trjconv could not gather the sampled frames ({result.returncode}): '
                               + (result.stderr.strip().splitlines() or ['no message'])[-1])
        return mda.Universe(str(structure), str(target)), 'gmx trjconv -pbc mol -center on the sampled frames'
    protein, _ = _protein(universe, work)
    groups = _molecules(universe, protein)
    with mda.Writer(str(target), universe.atoms.n_atoms) as writer:
        for index in indices:
            universe.trajectory[int(index)]
            positions = universe.atoms.positions.copy()
            box = np.asarray(universe.dimensions[:3], dtype=float) if universe.dimensions is not None else np.zeros(0)
            if box.size == 3 and np.all(box > 0):
                for group in groups:
                    anchored = positions[group] - positions[group[0]]
                    anchored -= box * np.round(anchored / box)
                    positions[group] = positions[group[0]] + anchored
                universe.atoms.positions = positions
            writer.write(universe.atoms)
    return mda.Universe(str(structure), str(target)), (
        'minimum-image gather per molecule in numpy (no run input beside the trajectory)')


def _protein(universe, work):
    """The protein's atom indices: the moleculetypes' own count, else MDAnalysis' protein selection."""
    try:
        topologies = features.protein_topologies(work) or []
    except (OSError, ValueError):
        topologies = []
    leading = sum(len(row.get('atoms') or ()) for row in topologies)
    if topologies and 0 < leading <= len(universe.atoms):
        return np.arange(leading, dtype=int), 'protein'
    try:
        selected = universe.select_atoms('protein')
    except (AttributeError, ValueError):
        selected = None
    if selected is not None and len(selected):
        return np.asarray(selected.indices, dtype=int), 'protein'
    return None, None


def _molecules(universe, protein):
    """Every non-water residue outside the protein, one array of atom indices each, in file order."""
    water = structures.WATER_RESIDUES
    protein = set(int(index) for index in (protein if protein is not None else ()))
    groups = []
    for residue in universe.residues:
        name = str(residue.resname).strip().upper()
        if name in water:
            continue
        indices = np.asarray(residue.atoms.indices, dtype=int)
        if len(protein) and all(int(index) in protein for index in indices):
            continue
        groups.append(indices)
    return groups


def _minimum_image(delta, box):
    """Fold a displacement into the periodic cell: the shortest vector between two equivalent positions."""
    return readers.minimum_image(delta, box)


def _aggregates(molecule_sizes, positions, threshold, box):
    """The connected aggregates of molecules, by the minimum-image distance between any two of their beads.

    Two molecules belong to one aggregate when their closest beads are within `threshold` nanometres: the same
    contact distance the run's own placement uses (`contact_nm`), so the number means what the build meant by it.
    The distances are minimum-image: `whole.xtc` keeps molecules whole but does not cluster the micelle, so a micelle
    across a box face has its two halves on opposite faces of the same cell. A raw distance would call those halves
    separate aggregates -- measured on a 9.4 nm box, that turned one 92-molecule micelle into fragments of 26, 25,
    22 and 19. The box is the reader's responsibility; this function states it in its one argument.

    A bounding sphere is tested first, and only the molecule pairs whose spheres reach each other pay for atom-level
    distances. The two tests are exact, not approximate: two molecules cannot touch unless their spheres do, and a
    pair the spheres rule out is not measured because its answer cannot change the grouping. Measured on a 192-molecule
    micelle (2,112 detergent atoms), 2,450 of 18,336 molecule pairs survive the sphere test; the pairwise matrix this
    replaced cost 81 s of a 92 s overview, and a dense-system KD-tree over periodic images was *worse* than it
    (347k atom pairs against 296k for the candidate set), so the sphere prefilter is the one that pays.
    """
    sizes = np.asarray(molecule_sizes, dtype=int)
    offsets = np.cumsum(np.concatenate(([0], sizes)))
    count = int(sizes.size)
    positions = np.asarray(positions, dtype=float)
    if count == 0:
        return []

    centres = np.add.reduceat(positions, offsets[:-1], axis=0) / sizes[:, None]
    radii = np.array([float(np.linalg.norm(positions[offsets[index]:offsets[index + 1]] - centres[index],
                                           axis=1).max()) for index in range(count)])
    centre_delta = _minimum_image(centres[:, None, :] - centres[None, :, :], box)
    reach = threshold + radii[:, None] + radii[None, :]
    first, second = np.nonzero(np.triu(np.sqrt((centre_delta ** 2).sum(axis=-1)) <= reach, 1))

    parent = list(range(count))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    if first.size:
        widths = sizes[first]
        per_pair = widths * sizes[second]
        boundaries = np.concatenate(([0], np.cumsum(per_pair)))
        touching = np.empty(first.size, dtype=float)
        # A pair's atom pairs are contiguous, so one `repeat` builds every index array and one `reduceat` takes each
        # pair's minimum: no scatter, no per-element search. A bead-heavy system's candidate set is still evaluated in
        # blocks (on pair boundaries, so no pair is split) rather than as one unbounded array.
        begin = 0
        while begin < first.size:
            end = max(1 + begin, int(np.searchsorted(boundaries, boundaries[begin] + AGGREGATE_PAIR_BLOCK,
                                                      side='right')) - 1)
            end = min(end, first.size)
            local_per = per_pair[begin:end]
            index = np.arange(int(boundaries[begin]), int(boundaries[end]))
            pair = np.repeat(np.arange(begin, end), local_per)
            within = index - np.repeat(boundaries[begin:end], local_per)
            width = np.repeat(widths[begin:end], local_per)
            atoms_first = offsets[first[pair]] + within % width
            atoms_second = offsets[second[pair]] + within // width
            delta = _minimum_image(positions[atoms_first] - positions[atoms_second], box)
            squared = (delta ** 2).sum(axis=-1)
            touching[begin:end] = np.minimum.reduceat(squared, np.concatenate(([0], np.cumsum(local_per)[:-1])))
            begin = end
        for index in np.nonzero(touching <= threshold * threshold)[0]:
            root, other = find(int(first[index])), find(int(second[index]))
            if root != other:
                parent[other] = root

    groups = {}
    for index in range(count):
        groups.setdefault(find(index), []).append(index)
    return sorted(groups.values(), key=len, reverse=True)



def _unwrap(positions, groups, box):
    """Move whole molecules into one periodic image around their common centre, by minimum image.

    `positions` is the full coordinate array in ångström and `groups` are the atom indices of the molecules to
    bring together. Only the molecules of the aggregate are moved; their internal geometry is untouched.
    """
    moved = positions.copy()
    centres = np.array([positions[group].mean(axis=0) for group in groups])
    # Anchor on a real molecule, not on the mean of wrapped centres: a cluster split symmetrically about the box
    # face has a mean in the middle, where both halves look local and neither is moved. The shift is a whole number
    # of boxes towards the anchor; a cluster wider than half a box is not one image and would need a graph walk.
    anchor = centres[0]
    shifts = -np.round((centres - anchor) / box) * box
    for group, shift in zip(groups, shifts):
        moved[group] += shift
    return moved


def _radius_of_gyration(positions):
    """Rg in nanometres from ångström coordinates already brought into one periodic image."""
    return float(np.sqrt(((positions - positions.mean(axis=0)) ** 2).sum(axis=1).mean()) / 10.0)


def _gyration_tensor_eigenvalues(positions):
    """The gyration tensor's three eigenvalues in nm², largest first, from unwrapped ångström coordinates.

    The tensor is the mean outer product of the centred coordinates, so its trace is Rg²; sorting makes the shape
    metrics below read λ1 ≥ λ2 ≥ λ3 without re-checking order at every call.
    """
    centred = np.asarray(positions, dtype=float) - np.asarray(positions, dtype=float).mean(axis=0)
    tensor = centred.T @ centred / len(centred)
    return np.sort(np.linalg.eigvalsh(tensor))[::-1] / 100.0


def _shape_metrics(eigenvalues):
    """Asphericity, acylindricity and shape anisotropy in nm² from one frame's three eigenvalues."""
    first, second, third = (float(value) for value in eigenvalues)
    total = first + second + third
    # A point subject (all three eigenvalues zero) has no anisotropy to state; zero is the finite limit, not a guess.
    anisotropy = (1.5 * ((first ** 2 + second ** 2 + third ** 2) / total ** 2 - 1.0 / 3.0)
                  if total > 0.0 else 0.0)
    return first - (second + third) / 2.0, second - third, anisotropy


def _rounded(summary):
    """A `series_summary` with its floats rounded to six decimals; ints and `None` pass through unchanged."""
    return {key: round(value, 6) if isinstance(value, float) else value for key, value in summary.items()}


def _eigenvalue_summary(frames):
    """Mean, standard deviation and half-means of each eigenvalue across the sampled frames, rounded to 6 decimals."""
    frames = np.asarray(frames, dtype=float)
    count = len(frames)
    split = count // 2
    std = frames.std(axis=0, ddof=1) if count > 1 else np.zeros(frames.shape[1])
    first = frames[:split].mean(axis=0) if split else frames.mean(axis=0)
    # The odd frame belongs to the second half, the same split `series_summary` uses.
    second = frames[split:].mean(axis=0)
    return {'mean': [round(float(value), 6) for value in frames.mean(axis=0)],
            'std': [round(float(value), 6) for value in std],
            'first_half': [round(float(value), 6) for value in first],
            'second_half': [round(float(value), 6) for value in second]}


def _kabsch_fit(mobile, reference):
    """The least-squares rigid superposition: (fitted mobile, centred reference), both in ångström.

    Translation and rotation are removed, so the residual is the internal difference the two conformations hold.
    """
    mobile = np.asarray(mobile, dtype=float)
    reference = np.asarray(reference, dtype=float)
    centred_m = mobile - mobile.mean(axis=0)
    centred_r = reference - reference.mean(axis=0)
    left, _, right = np.linalg.svd(centred_m.T @ centred_r)
    sign = np.sign(np.linalg.det(left @ right))
    rotation = left @ np.diag([1.0, 1.0, sign]) @ right
    return centred_m @ rotation, centred_r


def _xvg_columns(path):
    """One XVG file's column labels, time column and data columns, through the shared reader."""
    return readers.xvg_columns(path)


def _energy_menu(text):
    """The `(index, name)` pairs in a `gmx energy` menu, in order, or `[]` when there is no parseable menu.

    `gmx energy` prints its term list on stderr. The rows are numbered from 1 and a zero (or an empty line) ends a
    selection, so the pairs -- not their count -- are what the second call must send. A dashed rule may stand before
    or after the rows (this GROMACS prints it before them), so collection starts at the first numbered row after the
    "Select the terms" heading and stops at the first line that carries no numbered pair.
    """
    start = text.find('Select the terms')
    if start < 0:
        return []
    pairs, seen, started = [], set(), False
    for line in text[start:].splitlines():
        found = re.findall(r'(\d+)\s+(\S+)', line)
        if not found:
            if started:
                break
            continue
        started = True
        for index, name in found:
            if name in seen:
                continue
            seen.add(name)
            pairs.append((int(index), name))
    return pairs


def _is_no(value):
    """Whether a recorded coupling setting says `no` (the MDP's spelling, case and spacing ignored)."""
    return value is not None and str(value).strip().lower() == 'no'


def _coupling(manifest):
    """The AA production leg's recorded (thermostat, barostat) settings, each `None` when unrecorded."""
    settings = manifest.get('settings') or {}
    return settings.get('aa_production_tcoupl'), settings.get('aa_production_pcoupl')


def _nve(manifest):
    """Whether the manifest records an NVE AA production leg.

    A non-AA leg is not NVE (its coupling settings are not the keys this record describes). An AA leg is NVE only
    when both coupling keys are present and both say `no`; a present key that names a coupling is `False`, and a
    missing key is `None` -- an unrecorded coupling is unknown, not conservation.
    """
    if manifest.get('run_type') != 'aa_only':
        return False
    thermostat, barostat = _coupling(manifest)
    if thermostat is None or barostat is None:
        return None
    return _is_no(thermostat) and _is_no(barostat)


def _drift_basis(manifest, nve):
    """One sentence saying what the leg's coupling was and what the drift ratio therefore means."""
    if nve is True:
        return ('No thermostat or barostat is recorded for this AA production leg (aa_production_tcoupl and '
                'aa_production_pcoupl are both "no"), so the ratio is energy balance, not a conservation check.')
    if manifest.get('run_type') == 'aa_only':
        thermostat, barostat = _coupling(manifest)
        if thermostat is None or barostat is None:
            return ('The manifest does not record this AA production leg\'s thermostat and barostat, so the ratio '
                    'is energy balance, not a conservation check.')
        return (f'This AA production leg records tcoupl={thermostat!r} and pcoupl={barostat!r}, so it runs with a '
                'thermostat and/or barostat and the ratio is energy balance, not conservation.')
    return ('This leg is not an AA production leg, so no NVE coupling setting is recorded for it; the ratio is '
            'energy balance, not a conservation check.')


def _energy_term_key(name):
    """A term's name with GROMACS' XVG spelling folded: `Total-Energy` and `Total Energy` are the same term."""
    return name.replace('-', ' ').strip().lower()


def _term_summary(terms, name):
    """The summary of `name`, matching the XVG legend's spelling when it differs from the menu's."""
    if name in terms:
        return terms[name]
    wanted = _energy_term_key(name)
    return next((summary for label, summary in terms.items() if _energy_term_key(label) == wanted), {})


def _drift(work, terms):
    """The Total-Energy/Potential drift and their ratio, with the manifest-derived coupling verdict."""
    manifest = segments._manifest(work)
    total = _term_summary(terms, 'Total-Energy').get('slope_per_ns')
    potential = _term_summary(terms, 'Potential').get('slope_per_ns')
    ratio = (round(abs(total) / abs(potential), 6)
             if total is not None and potential is not None and abs(potential) > SLOPE_EPSILON else None)
    nve = _nve(manifest)
    return {'total_energy_slope_per_ns': total,
            'potential_slope_per_ns': potential,
            'kinetic_energy_slope_per_ns': _term_summary(terms, 'Kinetic-En.').get('slope_per_ns'),
            'ratio': ratio,
            'nve': nve,
            'basis': _drift_basis(manifest, nve)}


def _production_energy(work):
    """The production leg's staged energy file, by its known record paths, or `None`.

    The symmetric answer to a run whose trajectory was extracted elsewhere: the staged tree names the leg
    explicitly, so the several equilibration `.edr`s staged beside it do not make "which leg" a guess.
    """
    for relative in PRODUCTION_ENERGY:
        found = segments.present(Path(work), relative)
        if found is not None:
            return found
    return None


def read_energy(edr, work, terms=None):
    """One `.edr` read through `gmx energy`: its column labels, times in ps, raw columns and per-term summaries.

    `(data, None)`, or `(None, reason)` when the file cannot be read. The term menu is discovered first -- without
    `-o`, `gmx energy` prints the terms the file holds on stderr -- and every parsed index is selected in the second
    call, so the XVG carries the whole file. `terms` narrows that selection to the menu entries whose spelling folds
    to one of the names (`_energy_term_key`), which is what a producer that keeps only a few terms should ask for; the
    requested names are the fallback request when the menu cannot be parsed. `None` keeps the all-term read the
    trajectory overview records. Shared with the energy-conservation analysis, which measures a 600 ps window and
    therefore needs the unsampled columns rather than one summary per term.
    """
    gmx = tools.tool_path('gmx')
    if gmx is None:
        return None, 'gmx is not available, so the .edr cannot be read'
    discovery = subprocess.run([gmx, 'energy', '-f', str(edr)], input='0\n',
                               capture_output=True, text=True)
    menu = _energy_menu(discovery.stderr) or _energy_menu(discovery.stdout)
    requested = None if terms is None else {_energy_term_key(name) for name in terms}
    # A pool can read two EDRs at once, so the XVG is unique per call rather than one fixed name in the work tree.
    # The name is reserved and then released: GROMACS backs up an output that already exists as `#<name>.1#`, and
    # that backup is not hidden, so it would be published as a produced file (measured: a 0-byte `#...#` beside the
    # attempt's outputs). The name is unique because mkstemp created it; the file must not be.
    descriptor, name = tempfile.mkstemp(prefix='.gmx-energy-', suffix='.xvg', dir=work)
    os.close(descriptor)
    os.unlink(name)
    output = Path(name)
    try:
        if menu:
            # One menu index per line, then the zero that ends the selection. `None` selects every term: the overview
            # record summarises each one and draws its own three by legend. A narrowed read selects only its terms.
            chosen = [index for index, label in menu
                      if requested is None or _energy_term_key(label) in requested]
            selection = '\n'.join([*(str(index) for index in chosen), '0', ''])
        else:
            selection = '\n'.join([*(terms if terms is not None else ENERGY_TERMS), '0', ''])
        done = subprocess.run([gmx, 'energy', '-f', str(edr), '-o', str(output)],
                              input=selection, capture_output=True, text=True)
        if done.returncode != 0 or not output.is_file():
            return None, f'gmx energy refused the .edr: {(done.stdout + done.stderr).strip().splitlines()[-1:]}'
        labels, times, columns = _xvg_columns(output)
    finally:
        output.unlink(missing_ok=True)
    if not times or not columns:
        return None, 'gmx energy wrote no data'
    time_ns = [time / 1000.0 for time in times]
    terms = {}
    for position, label in enumerate(labels):
        if position >= len(columns):
            continue
        terms[label] = _rounded(series_summary(columns[position], times_ns=time_ns))
    if not terms:
        return None, f'gmx energy wrote no {", ".join(ENERGY_TERMS)} column'
    return {'labels': labels, 'times_ps': times, 'columns': columns, 'terms': terms}, None


def _energy(work, trajectory):
    """Every term in the leg's EDR as a series summary, or None with the reason energy is absent.

    `sources` stages the production energy file and up to one `.edr` per equilibration leg, and the production one
    need not sit beside the trajectory: an AA reference publication extracts `07_reference/lig.xtc` while its
    `06_production/run.edr` stays in the production stage directory. So the fallbacks are, in order, the staged tree's
    known production paths and then the old single-staged-`.edr` guess -- several staged files make that guess
    meaningless, which is why the explicit paths resolve first.

    Discovery runs first: `gmx energy` without `-o` prints its term menu on stderr, and the parsed names decide which
    indices the plotting run asks for. The menu is not always parseable, so the three plotted terms remain the
    fallback. Only those three keep `time_ps`/`values`; every other term is statistics-only, which keeps the JSON
    bounded while the shape of the full EDR is still recorded.
    """
    edr = _energy_beside(trajectory)
    if edr is None:
        edr = _production_energy(work)
    if edr is None:
        staged = sorted(path for path in Path(work).rglob('*.edr') if path.is_file())
        edr = staged[0] if len(staged) == 1 else None
    if edr is None:
        return None, 'no .edr is staged beside the trajectory or at a known production path'
    data, reason = read_energy(edr, work)
    if data is None:
        return None, reason
    labels, times, columns, terms = data['labels'], data['times_ps'], data['columns'], data['terms']
    step = max(1, math.ceil(len(times) / ENERGY_POINTS))
    for position, label in enumerate(labels):
        if position >= len(columns) or label not in ENERGY_TERMS:
            continue
        values = columns[position]
        terms[label]['time_ps'] = [round(times[offset], 4) for offset in range(0, len(values), step)]
        terms[label]['values'] = [round(values[offset], 6) for offset in range(0, len(values), step)]
    return {'source': edr.name,
            'terms': terms,
            'components': {name: summary for name in ENERGY_COMPONENTS
                           if (summary := _term_summary(terms, name))},
            'pressure_tensor': {name: summary for name, summary in terms.items()
                                if name.startswith(('Pres-', 'Vir-')) or name == '#Surf*SurfTen'},
            'drift': _drift(work, terms),
            'interactions': {name: summary for name, summary in terms.items() if ':' in name}}, None


def _stage_term(menu, term):
    """The menu index of `term`, spelling folded, or `None` when this EDR does not carry it."""
    wanted = _energy_term_key(term)
    return next((index for index, name in menu if _energy_term_key(name) == wanted), None)


def _stage_trace(work, leg, edr, spec, gmx):
    """One equilibration leg's trace: the single requested term, bounded to `ENERGY_POINTS` points, or `None`.

    Only the leg's own term is read. The record keeps the samples the figure draws (`x`, `values`) plus the same
    `series_summary` every other series carries; an EDR without the term, or a `gmx energy` that refuses it, omits
    the leg rather than drawing an empty curve.
    """
    discovery = subprocess.run([gmx, 'energy', '-f', str(edr)], input='0\n',
                               capture_output=True, text=True)
    menu = _energy_menu(discovery.stderr) or _energy_menu(discovery.stdout)
    index = _stage_term(menu, spec['term'])
    if index is None:
        return None
    output = Path(work) / f'.trajectory-overview-{leg}.xvg'
    try:
        done = subprocess.run([gmx, 'energy', '-f', str(edr), '-o', str(output)],
                              input=f'{index}\n0\n', capture_output=True, text=True)
        if done.returncode != 0 or not output.is_file():
            return None
        labels, times, columns = _xvg_columns(output)
    finally:
        output.unlink(missing_ok=True)
    wanted = _energy_term_key(spec['term'])
    position = next((index for index, label in enumerate(labels) if _energy_term_key(label) == wanted), None)
    if position is None or position >= len(columns) or not times:
        return None
    values = columns[position]
    step = max(1, math.ceil(len(times) / ENERGY_POINTS))
    if spec['x_unit'] == 'step':
        # A minimisation EDR counts steps, not time, so the axis is the step number and no per-ns slope is claimed.
        x = [int(round(times[offset])) for offset in range(0, len(times), step)]
        summary = _rounded(series_summary(values[::step]))
    else:
        x = [round(times[offset], 4) for offset in range(0, len(times), step)]
        summary = _rounded(series_summary(values[::step], times_ns=[time / 1000.0 for time in x]))
    return {'term': spec['term'],
            'source': str(edr.relative_to(work)),
            'x': x,
            'x_unit': spec['x_unit'],
            'values': [round(values[offset], 6) for offset in range(0, len(values), step)],
            **summary}


def _stages(work):
    """Each equilibration leg's trace, keyed by leg; a leg with no staged file or no term is absent.

    Explicit paths, not a glob: `4_CG_sim` writes `min.edr`, `eq.edr` and `md.edr` in one directory, and a stage
    trace must read the leg it names. The first existing candidate wins, the same rule `sources` stages by, so the
    hook and the producer cannot disagree about which file a leg means. Each leg is two independent `gmx energy`
    calls, so the legs run on a small pool (one thread per leg) and are joined in `STAGE_ENERGY` order, which is the
    order the record publishes.
    """
    gmx = tools.tool_path('gmx')
    if gmx is None:
        return {}
    legs = []
    for leg, spec in STAGE_ENERGY.items():
        for relative in spec['candidates']:
            edr = segments.present(Path(work), relative)
            if edr is None:
                continue
            legs.append((leg, edr, spec))
            break
    stages = {}
    if legs:
        with ThreadPoolExecutor(max_workers=len(legs)) as pool:
            futures = [pool.submit(_stage_trace, work, leg, edr, spec, gmx) for leg, edr, spec in legs]
            for (leg, _, _), future in zip(legs, futures):
                entry = future.result()
                if entry is not None:
                    stages[leg] = entry
    return stages


def _draw(path, series, labels, energy, reason, *, aggregate=True, stages=None):
    """Draw the overview: shape, production energy, then the equilibration stage traces.

    Titles are generic on purpose: the same figure is drawn for a protein, a micelle and a small molecule, so a
    title that named a detergent would be wrong on most runs. The aggregate panel and its cell are absent for a
    single-molecule run, so the grid closes rather than showing a hole.
    """
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    fig = Figure(figsize=(14, 10), layout='constrained')
    FigureCanvasAgg(fig)
    rows = fig.subplots(3, 3)
    rmsd_axis, gyration_axis, third = rows[0]
    if not aggregate:
        # No aggregate curve to draw: remove its cell rather than leave a hole with nothing in it. The eight
        # remaining panels are row 1's RMSD and Rg, production energy, and the three stage traces.
        fig.delaxes(third)

    def line(axis, times, values, colour, title, ylabel, xlabel='Time (ns)'):
        # The raw samples stay visible at low alpha; the moving average is the line a reader reads. Both are the
        # same data -- the window is stated in the legend -- so the picture never hides the points behind the trend.
        window = _window(len(values))
        axis.plot(times, values, color=colour, linewidth=0.8, alpha=.3, label='sampled')
        axis.plot(times, _moving_average(values, window), color=colour, linewidth=2.2, alpha=1.0,
                  label=f'moving average ({window} samples)')
        axis.set(title=title, xlabel=xlabel, ylabel=ylabel)
        axis.legend(fontsize=7, frameon=False)
        axis.grid(alpha=.18)

    line(rmsd_axis, series['times_ns'], series['rmsd_nm'], '#2455b0', 'RMSD', 'RMSD (nm)')
    line(gyration_axis, series['times_ns'], series['gyration_nm'], '#169186', 'Radius of gyration', 'Rg (nm)')
    if aggregate:
        line(third, series['times_ns'], series['aggregate_largest'], '#8a5a12', 'Largest aggregate', 'molecules')

    for axis, term, colour in zip(rows[1], ENERGY_TERMS, ('#b03a48', '#6a4ea8', '#2f6b3a')):
        entry = (energy or {}).get('terms', {}).get(term)
        if entry:
            line(axis, [t / 1000 for t in entry['time_ps']], entry['values'], colour,
                 f"{term} · mean {entry['mean']:g}", term)
        else:
            axis.text(.5, .5, reason or 'not available', ha='center', va='center', wrap=True, fontsize=9)
            axis.grid(alpha=.18)

    for axis, (leg, title, ylabel) in zip(rows[2], STAGE_PANELS):
        entry = (stages or {}).get(leg)
        if entry:
            xlabel = 'Step' if entry['x_unit'] == 'step' else 'Time (ps)'
            # The value the leg settled at: the final half's mean, with the whole-leg mean only as the fallback an
            # older record has.
            settled = entry.get('second_half_mean')
            if settled is None:
                settled = entry['mean']
            line(axis, entry['x'], entry['values'], '#5a5a5a',
                 f"{title} · final-half mean {settled:g}", ylabel, xlabel=xlabel)
        else:
            axis.text(.5, .5, 'not available', ha='center', va='center', wrap=True, fontsize=9)
            axis.grid(alpha=.18)

    fig.suptitle(f"Trajectory overview · {labels['segment']}", fontsize=13)
    fig.savefig(path, dpi=150)


def run(work, payload=None):
    """Measure one run's latest segment and write `trajectory-overview.png` and `.json`."""
    if mda is None or cdist is None:
        raise RuntimeError('MDAnalysis and scipy are required for a trajectory overview')
    work = Path(work)
    trajectory, structure = _chosen(work)
    frames_in_file = len(mda.Universe(str(structure), str(trajectory)).trajectory)
    if frames_in_file < 1:
        raise ValueError(f'{trajectory.name} holds no frames')
    stride = readers.frame_stride(frames_in_file)
    indices = list(range(0, frames_in_file, stride))
    universe, sample_treatment = _whole_sample(work, trajectory, structure, indices)
    frames = len(universe.trajectory)
    indices = list(range(frames))

    universe.trajectory[indices[0]]
    box = np.asarray(universe.dimensions[:3], dtype=float)
    protein, _ = _protein(universe, work)
    molecules = _molecules(universe, protein)
    molecule_sizes = [len(group) for group in molecules]
    detergent_atoms = np.concatenate(molecules) if molecules else np.array([], dtype=int)
    threshold = float((segments._manifest(work).get('settings') or {}).get('contact_nm') or 0.6)

    # The subject is one thing: the protein, or -- in an empty micelle -- the aggregate the detergents form. The
    # aggregate is chosen once, on the first sampled frame, and those molecules are tracked for the whole segment;
    # aggregation itself is still measured on every detergent in every frame.
    if protein is not None:
        selection = protein
        groups = [protein]
        subject = 'protein'
    else:
        if not len(molecules):
            raise ValueError('this segment holds no protein and no detergent, so there is nothing to measure')
        first = _aggregates(molecule_sizes, universe.atoms.positions[detergent_atoms] / 10.0, threshold,
                            box / 10.0)
        if not first:
            raise ValueError('this segment holds detergent molecules but no aggregate to measure')
        groups = [molecules[index] for index in first[0]]
        selection = np.concatenate(groups)
        # One molecule is its own subject; only a run holding several has an aggregate to name.
        subject = 'molecule' if len(molecules) == 1 else 'largest detergent aggregate'

    reference = _unwrap(universe.atoms.positions, groups, box)[selection]
    times, rmsds, gyrations, largest, counts, free = [], [], [], [], [], []
    eigenvalues, asphericities, acylindricities, anisotropies, end_to_end = [], [], [], [], []
    # The per-atom squared residual after the same fit that gives RMSD; its frame mean is the atom's RMSF.
    squared_deviation = np.zeros(len(selection), dtype=float)
    pair_cap = len(selection) <= PAIR_ATOM_CAP
    # Indexed reads through MDAnalysis' frame-offset cache, not one sequential pass. A seek without that cache scans
    # the file from its start (measured on a live 2.5 GB file: 1.7 s a frame), which is why this loop used to decode
    # every frame in the segment and throw most of them away. MDAnalysis writes `_offsets.npz` beside the trajectory
    # it opened -- in an analysis work tree that is the attempt's own staged copy, never the run's tree -- and the
    # first indexed read pays one header scan to build it. Measured: a 4001-frame 0.23 GB micelle trajectory cost
    # 3.3 s decoding every frame against 0.17 s for its 201 indexed frames; 20k-frame AA segments 1.5 s against
    # 0.02 s.
    for index in indices:
        universe.trajectory[index]
        times.append(round(float(universe.trajectory.time) / 1000.0, 4))
        positions = universe.atoms.positions
        box = np.asarray(universe.dimensions[:3], dtype=float)
        # One periodic image for the subject's molecules before its shape is measured; MDAnalysis states positions
        # in ångström, so every length leaves this block in nanometres.
        subject_positions = _unwrap(positions, groups, box)[selection]
        frame_eigenvalues = _gyration_tensor_eigenvalues(subject_positions)
        eigenvalues.append(frame_eigenvalues)
        asphericity, acylindricity, anisotropy = _shape_metrics(frame_eigenvalues)
        asphericities.append(asphericity)
        acylindricities.append(acylindricity)
        anisotropies.append(anisotropy)
        fitted, reference_centred = _kabsch_fit(subject_positions, reference)
        deviation = fitted - reference_centred
        squared_deviation += (deviation ** 2).sum(axis=1)
        rmsds.append(round(float(np.sqrt((deviation ** 2).sum(axis=1).mean()) / 10.0), 6))
        gyrations.append(round(_radius_of_gyration(subject_positions), 6))
        if pair_cap:
            end_to_end.append(round(float(cdist(subject_positions, subject_positions).max()) / 10.0, 6))
        if len(molecules):
            aggregates = _aggregates(molecule_sizes, positions[detergent_atoms] / 10.0, threshold,
                                     box / 10.0)
            largest.append(len(aggregates[0]) if aggregates else 0)
            counts.append(len(aggregates))
            free.append(len(molecules) - len(aggregates[0]) if aggregates else len(molecules))
        else:
            largest.append(0)
            counts.append(0)
            free.append(0)

    # The production EDR read and the stage traces are independent gmx calls, so they overlap on two threads; each
    # result is joined before use and the record keeps its own order. `_draw` stays here, on the main thread.
    with ThreadPoolExecutor(max_workers=2) as pool:
        energy_read = pool.submit(_energy, work, trajectory)
        stage_read = pool.submit(_stages, work)
        energy, energy_reason = energy_read.result()
        stages = stage_read.result()
    series = {'times_ns': times, 'rmsd_nm': rmsds, 'gyration_nm': gyrations,
              'aggregate_largest': largest, 'aggregates': counts, 'aggregate_free': free}
    segment = _segment(work)
    labels_for_figure = {'segment': segment['name'] if segment else trajectory.stem}
    # One molecule cannot aggregate: its largest aggregate is always itself, so that panel is left out rather than
    # drawn as a flat line at 1. A protein-only segment likewise has no molecule to count.
    aggregate = len(molecules) > 1
    figure = work / 'trajectory-overview.png'
    _draw(figure, series, labels_for_figure, energy,
          (energy_reason if energy is None else '') or 'not available', aggregate=aggregate, stages=stages)

    rmsd_summary = _rounded(series_summary(rmsds, times_ns=times))
    rmsd_summary['se'] = rmsd_summary['block_sem']
    gyration_summary = _rounded(series_summary(gyrations, times_ns=times))
    gyration_summary['se'] = gyration_summary['block_sem']
    largest_summary = _rounded(series_summary(largest, times_ns=times))
    count_summary = _rounded(series_summary(counts, times_ns=times))
    free_summary = _rounded(series_summary(free, times_ns=times))
    rmsf = np.sqrt(squared_deviation / len(times)) / 10.0
    shape = {'rg_eigenvalues_nm': _eigenvalue_summary(eigenvalues),
             'asphericity': _rounded(series_summary(asphericities, times_ns=times)),
             'acylindricity': _rounded(series_summary(acylindricities, times_ns=times)),
             'shape_anisotropy': _rounded(series_summary(anisotropies, times_ns=times))}
    end_to_end_summary = (_rounded(series_summary(end_to_end, times_ns=times)) if pair_cap else None)
    plotted = None
    if energy and energy.get('terms'):
        plotted = next((energy['terms'][term] for term in ENERGY_TERMS if term in energy['terms']), None)
        if plotted is None:
            plotted = next(iter(energy['terms'].values()))
    record = {
        'segment': labels_for_figure['segment'],
        'trajectory': str(trajectory.relative_to(work)),
        'structure': str(structure.relative_to(work)),
        'frames_sampled': len(indices),
        'frames_in_file': frames_in_file,
        'stride': stride,
        'sample': {'frames': frames, 'file': SAMPLE, 'treatment': sample_treatment, 'removed': True},
        'subject': subject,
        'molecules': len(molecules),
        'contact_nm': threshold,
        'pbc': {'treatment': 'minimum image (molecules whole, micelle not clustered)',
                'box_nm': [round(float(value) / 10.0, 3) for value in box]},
        'rmsd_nm': rmsd_summary,
        'gyration_nm': gyration_summary,
        'shape': shape,
        'rmsf_nm': {'atoms': int(len(selection)),
                    'mean': round(float(rmsf.mean()), 6),
                    'max': round(float(rmsf.max()), 6),
                    'per_atom': ([round(float(value), 6) for value in rmsf] if pair_cap else None)},
        'end_to_end_nm': end_to_end_summary,
        'aggregates': {'largest_mean': round(largest_summary['mean'], 3),
                       'largest_second_half_mean': round(largest_summary['second_half_mean'], 3),
                       'free_mean': round(free_summary['mean'], 3),
                       'count_mean': round(count_summary['mean'], 3),
                       'largest': largest_summary,
                       'count': count_summary,
                       'free': free_summary},
        'energy': energy,
        'energy_absent': energy_reason,
        # Top level, not under `energy`: a run can stage its equilibration legs while its production EDR is
        # unreadable, and the stage traces do not depend on the production file to exist.
        'stages': stages,
        'smoothing': {'fraction': SMOOTHING_FRACTION, 'frames': _window(len(times)),
                      'energy_samples': _window(len(plotted['values'])) if plotted else None},
        'series': series,
        'scientifically_validated': False,
        'note': ('A first-look record of one sampled segment. Distances are minimum-image; the radius of gyration is '
                 'the subject\'s, not every molecule in the box. It measures the sampled frames and says nothing '
                 'about convergence or model validity.'),
    }
    if not pair_cap:
        record['end_to_end_absent'] = (f'the subject has {len(selection)} atoms, above the {PAIR_ATOM_CAP}-atom cap '
                                       'for the O(N²) end-to-end distance')
    (Path(work) / SAMPLE).unlink(missing_ok=True)
    files.atomic_json(work / 'trajectory-overview.json', record)
    return {'files': ['trajectory-overview.png', 'trajectory-overview.json'],
            'figure': 'trajectory-overview.png', 'frames': len(indices), 'molecules': len(molecules),
            'rmsd_nm': record['rmsd_nm']['mean'], 'gyration_nm': record['gyration_nm']['mean'],
            'largest_aggregate': record['aggregates']['largest_mean']}
