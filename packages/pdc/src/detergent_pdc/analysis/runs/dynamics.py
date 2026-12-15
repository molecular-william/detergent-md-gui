"""`pdc-dynamics`: one production sample's protein backbone, its most-populated shape, and how the protein moves.

The question is each run's own: how far the protein sits from the shape it spent most of its time in, which residues
move, and how much of the motion the first few principal components explain. It reads the `sample.xtc` that the run's
`pdc-structure` attempt already published -- the one bounded sample every pdc analysis reads -- so no second
extraction is made and the leg's multi-gigabyte trajectory is never opened.

The reference is the middle structure of the largest GROMOS cluster (`gmx cluster`, cutoff `CLUSTER_CUTOFF_NM`), which
is `pdc-structure`'s own vocabulary for "the shape the protein visited most often". Every sampled frame is then fitted
to it by a least-squares rigid superposition: RMSD is the per-frame root-mean-square distance to the reference, RMSF is
the per-bead spread about the bead's mean fitted position, and PCA is the SVD of the fitted, centred coordinates. Only
the protein backbone (`name BB`) is measured, and only the first `COMPONENTS` components are kept.

The same pass also follows **two detergents drawn at random** from the run. Each is located by the model's own
geometry: the head-group bead farthest from the tail beads' centre of mass (`terminal_bead`), one per molecule. Its
minimum-image position across the fit -- and its distance to the nearest protein bead of any kind -- is the record's
`mobility` block: the bead's place in the reference frame, the draw's seed and the two molecules' distance summaries.
The positions are relative to the reference backbone centroid, so a figure can draw them on that reference.

The per-run record stays in the **run's own** frame. Superposing two runs' references to compare their PC vectors, or
to draw their detergents on one protein, is a view the Compare runs figure computes from these records; the record
keeps what that run measured.

Nothing here decides whether a run is scientifically valid. The record carries `scientifically_validated: false`, its
sampling, its reference and how it was found, its method and its caveats beside every number.
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import tempfile
from pathlib import Path

import numpy as np
from dashboard import files
from dashboard.analysis import progress
from dashboard.analysis.runs import layout, readers
from dashboard.execution import tools
from detergent_pdc.analysis.runs import protein_surface
from detergent_pdc.models.molecules.detergent_cg import run_name

from . import comparison, structure

try:  # the pass needs a reader; `run` refuses in its own words when it is absent
    import MDAnalysis as mda
except ImportError:  # pragma: no cover - exercised by an install without the dependency
    mda = None

RECORD = 'pdc-dynamics.json'
SCHEMA_VERSION = 1
#: The published sample `pdc-structure` leaves behind. This analysis stages that file, never the leg's own trajectory.
SAMPLE = structure.SAMPLE
#: The GROMOS clustering cutoff, in nm. A stated choice, not a hidden default: the record states it, and the caveats
#: say that "most-populated" means "most populated at this cutoff".
CLUSTER_CUTOFF_NM = 0.20
#: The backbone bead name. A run whose protein names no such bead is measured over all its protein beads instead, and
#: the record says so.
BACKBONE = 'BB'
#: How many principal components the record keeps. The page's figure draws these and no more; a reader who wants more
#: needs a new attempt, because the payload is empty.
COMPONENTS = 8
#: An SVD of fewer than three frames cannot state a variance (T - 1 < 2 is noise, not a direction).
MIN_PCA_FRAMES = 3
#: How many detergents the mobility block follows: two, the approved figure's draw.
MOBILITY_MOLECULES = 2
#: One clustering call over at most `readers.MAX_FRAMES` frames. Measured at 2.2 s for a 376-frame replica sample.
CLUSTER_TIMEOUT_S = 600
#: `gmx cluster` writes these beside its own outputs; only `clusters.pdb`, `sizes.xvg` and `cluster.log` are read.
CLUSTER_REPRESENTATIVES = 'clusters.pdb'
CLUSTER_SIZES = 'sizes.xvg'
CLUSTER_LOG = 'cluster.log'
#: The chain-joined backbone written for GROMACS. It lands in a temporary directory, never in the attempt's output.
BACKBONE_TRAJECTORY = 'backbone.xtc'
BACKBONE_STRUCTURE = 'backbone.gro'
BACKBONE_INDEX = 'backbone.ndx'


# ------------------------------------------------------------------------------------------------------------------
# The payload


def validate_payload(payload):
    """The payload contract: this analysis takes no options.

    Its scope is fixed by the question and by the plan's review -- protein backbone only, the first eight components
    only -- so there is nothing a request could narrow. An unknown key is refused rather than dropped: a reader who
    typed one would believe it took effect.
    """
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValueError('the pdc-dynamics payload must be an object')
    if payload:
        raise ValueError(f'pdc-dynamics takes no payload, not the key(s) '
                         f'{", ".join(str(key) for key in sorted(payload, key=str))}')
    return {}


# ------------------------------------------------------------------------------------------------------------------
# Sources: the run's own published sample, plus what pdc-structure stages


def sources(run_dir, payload=None):
    """Stage the run's published `pdc-structure` sample, its record, and the leg's structure and inputs.

    The leg's own trajectory is deliberately not staged: the sample is the input, and staging a 2.8 GB file to read
    376 of its frames would make this analysis the most expensive thing on the page. `structure.sources` names exactly
    what `pdc-structure` reads, so the run input, the structure, the assessment, the detergent model and the protein
    topology come from it with its own spelling; every `.xtc` entry is dropped and the published sample takes the
    place beside the chosen structure, so `readers.chosen_trajectory` finds the pair.

    A run with no published structure attempt has nothing to read: `layout.NoTrajectory` records the attempt `skipped`
    with that sentence rather than failing, because the run has not failed at anything.
    """
    validate_payload(payload)
    run_dir = Path(run_dir)
    entries = {key: path for key, path in structure.sources(run_dir).items()
               if not str(key).lower().endswith('.xtc')}
    structure_key = next((key for key in sorted(entries) if key.lower().endswith('.gro')), None)
    if structure_key is None:
        raise layout.NoTrajectory('the run publishes no pdc-structure sample to read')

    run_id = str((files.read_json(run_dir / 'manifest.json') or {}).get('id') or run_dir.name)
    newest = comparison._newest_attempt(run_dir, run_id, 'pdc-structure')
    if newest is None:
        raise layout.NoTrajectory('the run publishes no pdc-structure sample to read')
    attempt, record_path = newest
    sample = Path(record_path).parent / SAMPLE
    if not sample.is_file():
        raise layout.NoTrajectory("the run's pdc-structure attempt publishes no sample.xtc to read")

    entries[str(Path(structure_key).with_name(SAMPLE))] = sample
    entries[f'published/{attempt}/{structure.RECORD}'] = record_path
    return entries


def _published(work):
    """`(attempt, record)` of the staged `pdc-structure` record, or `(None, {})` when the hook staged none."""
    found = sorted((Path(work) / 'published').glob(f'*/{structure.RECORD}'))
    if not found:
        return None, {}
    record = files.read_json(found[-1])
    return found[-1].parent.name, record if isinstance(record, dict) else {}


# ------------------------------------------------------------------------------------------------------------------
# The periodic-boundary join, the fit, and the measurements


def whole_chains(points, chains, box, orthorhombic):
    """One periodic image of the protein backbone, with every chain joined along its own residue order, nm.

    `box` is the six-value cell in nm (three lengths and three angles): `structure.lattice_shifts` reads its lengths
    for an orthorhombic cell and the whole cell for a triclinic one.

    `pbc` bookkeeping is per molecule, and a protein whose backbone is written in two images is two fragments of one
    chain: measured on a DDM replica, five percent of the sampled frames had residues 209-309 one cell away from
    1-208, and a fit to those frames reported 6.5 nm where the protein's own radius of gyration is 2.3 nm. Walking
    the chain and adding each whole-cell translation the shortest image needs rejoins it, and the same frames then
    sit 0.3-0.5 nm from the reference.

    The walk is along the chain's own residue order, so a genuine gap wider than half the box would be joined too;
    the record's caveats say so. Chains are then placed in the image nearest chain 0 (`assemble_protein`), so a
    protein whose chains were written on different sides of a face is whole as one body.
    """
    points = np.asarray(points, dtype=float)
    moved = points.copy()
    groups = [np.asarray(chain, dtype=int) for chain in chains] if len(chains) else [np.arange(len(points))]
    for chain in groups:
        offset = np.zeros(3)
        for position, index in enumerate(chain[1:], start=1):
            delta = points[index] - points[chain[position - 1]]
            offset = offset + structure.lattice_shifts(delta[None], box, orthorhombic)[0]
            moved[index] = points[index] + offset
    if len(groups) > 1:
        moved = structure.assemble_protein(groups, moved, moved.mean(axis=0), box, orthorhombic)
    return moved


def fit_frames(frames, reference):
    """Every sampled frame fitted onto `reference`; `(fitted T x N x 3, rmsd per frame)`.

    The rotation is `protein_surface.kabsch` on the centred arrays -- the same least-squares superposition the surface
    measurement uses -- so a frame is compared to the reference as a rigid body, never as an absolute position.
    """
    frames = np.asarray(frames, dtype=float)
    reference = np.asarray(reference, dtype=float)
    centre = reference.mean(axis=0)
    fitted = np.empty_like(frames)
    rmsd = np.empty(len(frames), dtype=float)
    for index, frame in enumerate(frames):
        middle = frame.mean(axis=0)
        rotation = protein_surface.kabsch(frame - middle, reference - centre)
        placed = (frame - middle) @ rotation + centre
        fitted[index] = placed
        rmsd[index] = float(np.sqrt(((placed - reference) ** 2).sum(axis=1).mean()))
    return fitted, rmsd


def rmsf(fitted):
    """The per-bead root-mean-square deviation from the bead's own mean fitted position, nm."""
    fitted = np.asarray(fitted, dtype=float)
    mean = fitted.mean(axis=0)
    return np.sqrt(((fitted - mean) ** 2).sum(axis=2).mean(axis=0))


def pca(fitted, components=COMPONENTS):
    """The first `components` PCA shares and directions of the fitted coordinates.

    `fraction` is the share of the total variance each component explains and `cumulative` adds them up; `loadings` is
    the flat `components x 3N` direction array and `reference_nm` the `N x 3` reference the vectors are expressed
    against. A component's sign is arbitrary (an SVD may return either), so the record states that and any comparison
    takes the absolute value.
    """
    fitted = np.asarray(fitted, dtype=float)
    if len(fitted) < 2:
        raise ValueError('one frame states no variance, so no principal component is defined')
    flat = fitted.reshape(len(fitted), -1)
    centred = flat - flat.mean(axis=0)
    _left, singular, right = np.linalg.svd(centred, full_matrices=False)
    variance = singular ** 2 / (len(flat) - 1)
    total = float(variance.sum())
    if not total > 0:
        raise ValueError('the fitted frames hold no variance, so no principal component is defined')
    # A sample of T frames states T - 1 directions at most: the last singular value of a T-row matrix is zero, and a
    # record that kept it would claim a component with no share.
    kept = min(int(components), len(fitted) - 1)
    fraction = variance[:kept] / total
    return {'fraction': [float(value) for value in fraction],
            'cumulative': [float(value) for value in np.cumsum(fraction)],
            'loadings': right[:kept]}


def _mobility(measured, reference, contact_nm):
    """The drawn molecules' terminal-bead positions in the reference frame, with their distance summaries.

    Each frame is fitted to the reference by the same centred Kabsch rotation `fit_frames` uses, and the bead's
    minimum-image displacement from that frame's backbone centroid is carried through that rotation. The published
    position is relative to the reference centroid, so a figure can draw the reference centred and the points on it.
    """
    molecules = measured.get('molecules')
    beads = measured.get('beads')
    if not molecules or beads is None or not len(beads):
        return None
    centre = reference.mean(axis=0)
    placed = np.empty_like(np.asarray(beads, dtype=float))
    for index, frame in enumerate(measured['frames']):
        middle = frame.mean(axis=0)
        rotation = protein_surface.kabsch(frame - middle, reference - centre)
        relative = structure.min_image_vectors(beads[index] - middle, measured['cell_nm'], measured['orthorhombic'])
        placed[index] = relative @ rotation
    distances = np.asarray(measured['distances'], dtype=float)
    entries = []
    for number, molecule in enumerate(molecules):
        values = distances[:, number]
        entry = {key: molecule[key] for key in ('name', 'index', 'residue', 'bead', 'bead_type')}
        entry['positions_nm'] = [[_rounded(value, 4) for value in row] for row in placed[:, number, :]]
        entry['mean_distance_nm'] = _rounded(float(values.mean()))
        entry['max_distance_nm'] = _rounded(float(values.max()))
        entry['contact_share'] = (_rounded(float((values <= float(contact_nm)).mean()))
                                  if contact_nm is not None else None)
        entries.append(entry)
    return {'seed': measured.get('seed'), 'available': measured.get('available'), 'molecules': entries,
            'definition': ("the terminal head-group bead: the head bead farthest from the tail beads' centre of "
                           "mass in the model's reference geometry; one point per sampled frame"),
            'alignment': ('every frame is fitted on the protein backbone to the record reference by a rigid '
                          'superposition; positions are relative to the reference backbone centroid, in nm, and the '
                          'record keeps the run in its own frame. The distance is to the nearest protein bead of any '
                          'kind, minimum-image.')}


# ------------------------------------------------------------------------------------------------------------------
# GROMACS: one cluster call over the joined backbone


def cluster_arguments():
    """`gmx cluster` over the written backbone: GROMOS, the stated cutoff, and the two files the producer reads.

    `-cl` writes one middle structure per cluster and `-sz` the cluster sizes; `-g` is left at the log GROMACS writes
    anyway, because that log's table is where each cluster's middle-structure time is stated. The index holds one
    group (every atom of the backbone trajectory), so the group prompt has one answer and the producer supplies it.
    """
    return ['cluster', '-s', BACKBONE_STRUCTURE, '-f', BACKBONE_TRAJECTORY, '-n', BACKBONE_INDEX,
            '-method', 'gromos', '-cutoff', f'{CLUSTER_CUTOFF_NM:.2f}',
            '-cl', CLUSTER_REPRESENTATIVES, '-sz', CLUSTER_SIZES]


def cluster_sizes(path):
    """`[(cluster number, frame count)]` from `sizes.xvg`, in the file's own order.

    GROMACS writes the cluster number as x and the number of structures as y with no legend, so the table is read as
    numbers rather than through a legend that may be absent.
    """
    rows = []
    for line in Path(path).read_text().splitlines():
        line = line.strip()
        if not line or line[0] in '#@':
            continue
        fields = line.split()
        if len(fields) < 2:
            continue
        try:
            rows.append((int(float(fields[0])), int(float(fields[1]))))
        except ValueError:
            continue
    if not rows:
        raise ValueError(f'{Path(path).name} states no cluster sizes, so the most-populated shape cannot be chosen')
    return rows


def middle_structures(path):
    """`{cluster number: middle-structure time in ps}` from `gmx cluster`'s own log table.

    The table's middle-structure cell is "time rmsd", where the time is the frame the middle structure was taken from.
    Reading it lets the producer take that frame from its own joined coordinates instead of from the written PDB,
    which GROMACS wraps into the primary box and could tear across a face.
    """
    found = {}
    for line in Path(path).read_text().splitlines():
        if '|' not in line:
            continue
        cells = [cell.strip() for cell in line.split('|')]
        try:
            number = int(cells[0])
        except (IndexError, ValueError):
            continue
        fields = (cells[2] if len(cells) > 2 else '').split()
        if not fields:
            continue
        try:
            found[number] = float(fields[0])
        except ValueError:
            continue
    if not found:
        raise ValueError(f"{Path(path).name} states no middle-structure times, so the reference frame cannot be "
                         'found')
    return found


def largest_cluster(sizes):
    """`(cluster number, frame count, total frames, fraction)` of the most populated cluster.

    A tie is broken by the lower cluster number: GROMACS numbers equal-sized clusters in the order it found them, and
    a record that changed its reference between two identical attempts would be a bad record.
    """
    total = sum(count for _number, count in sizes)
    number, count = min(sizes, key=lambda row: (-row[1], row[0]))
    return number, int(count), int(total), count / total if total else None


def representative_index(times_ps, middle_ps):
    """The sampled frame a middle-structure time names; refuses a time that matches no frame.

    A middle structure is one of the cluster's own frames, so the time must land on a sample. A log that names an
    interpolated time is not something this producer can honour, and guessing the nearest frame would make the
    reference a shape the clustering never chose.
    """
    times = np.asarray(times_ps, dtype=float)
    index = int(np.argmin(np.abs(times - float(middle_ps))))
    spacing = float(np.median(np.diff(times))) if len(times) > 1 else 0.0
    if abs(times[index] - float(middle_ps)) >= max(spacing, 1e-6) / 2:
        raise RuntimeError(f"gmx cluster names a middle structure at {middle_ps} ps, which is not one of the "
                           'sampled frames')
    return index


def write_backbone(directory, frames, cell_nm, names):
    """Write the joined backbone as a GRO structure and an XTC trajectory, in Å, for `gmx cluster`.

    MDAnalysis writes both into the temporary directory this producer owns, so no cache or intermediate lands in the
    attempt's published output and the run tree is never written. The reference frame's own structure is the GRO, so
    GROMACS states the same atom count for both files.
    """
    from_path = Path(directory)
    atoms = int(frames.shape[1])
    universe = mda.Universe.empty(atoms, n_residues=atoms, atom_resindex=np.arange(atoms), trajectory=True)
    universe.add_TopologyAttr('name', [str(name)[:4] for name in names])
    universe.add_TopologyAttr('resname', ['PRO'] * atoms)
    universe.add_TopologyAttr('resid', np.arange(1, atoms + 1))
    universe.dimensions = np.asarray(cell_nm, dtype=np.float32)
    universe.atoms.positions = np.asarray(frames[0], dtype=float) * 10.0
    universe.atoms.write(str(from_path / BACKBONE_STRUCTURE))
    (from_path / BACKBONE_INDEX).write_text('[ backbone ]\n' +
                                            ' '.join(str(number) for number in range(1, atoms + 1)) + '\n')
    with mda.Writer(str(from_path / BACKBONE_TRAJECTORY), atoms) as writer:
        for frame in frames:
            universe.atoms.positions = np.asarray(frame, dtype=float) * 10.0
            writer.write(universe.atoms)
    return from_path / BACKBONE_TRAJECTORY


def _cluster(gmx, frames, times_ns, cell_nm, names):
    """Run `gmx cluster` over the joined backbone and answer the reference frame's index and cluster facts."""
    with tempfile.TemporaryDirectory(prefix='pdc-dynamics-cluster-') as directory:
        write_backbone(directory, frames, cell_nm, names)
        progress.report(f'pdc-dynamics: gmx cluster (GROMOS, {CLUSTER_CUTOFF_NM:.2f} nm)')
        structure._gmx(gmx, cluster_arguments(), Path(directory), stdin='0\n', timeout=CLUSTER_TIMEOUT_S)
        sizes = cluster_sizes(Path(directory) / CLUSTER_SIZES)
        middles = middle_structures(Path(directory) / CLUSTER_LOG)
        number, count, total, fraction = largest_cluster(sizes)
        if number not in middles:
            raise RuntimeError(f"gmx cluster's log names no middle structure for its largest cluster {number}")
        index = representative_index([time * 1000.0 for time in times_ns], middles[number])
    return {'index': index, 'clusters': len(sizes), 'frames': count, 'total': total, 'fraction': fraction}


# ------------------------------------------------------------------------------------------------------------------
# The MDAnalysis pass


def backbone_selection(universe, residue_name):
    """`(backbone indices, chain groups over the backbone, names, residues, detergent atoms)` for one sample.

    A residue is protein when it is neither the run's detergent nor a solvent residue -- the same rule `pdc-structure`
    uses for its surface. Inside the protein the selection is `name BB`; a run whose protein names no such bead falls
    back to every protein bead, which `subject` and the caveats state. The chain groups come from the protein's own
    topology when it is staged, so each chain is joined separately; without one the protein is walked as one chain,
    and that is stated too.
    """
    residue_name = str(residue_name).strip()
    protein, detergent = [], []
    for residue in universe.residues:
        name = str(residue.resname).strip()
        indices = np.asarray(residue.atoms.indices, dtype=int)
        if name == residue_name:
            detergent.append(indices)
        elif name.upper() in structure.SOLVENT_RESIDUES:
            continue
        else:
            protein.append(indices)
    protein_atoms = np.concatenate(protein) if protein else np.array([], dtype=int)
    detergent_atoms = np.concatenate(detergent) if detergent else np.array([], dtype=int)
    names = [str(universe.atoms[int(index)].name).strip() for index in protein_atoms]
    backbone = np.asarray([index for index, name in enumerate(names) if name == BACKBONE], dtype=int)
    fallback = False
    if len(backbone) == 0:
        backbone = np.arange(len(protein_atoms))
        fallback = True
    return {'protein': protein_atoms, 'detergent': detergent_atoms, 'backbone': backbone, 'fallback': fallback,
            'names': [names[int(index)] for index in backbone],
            'residues': len(protein)}


def chain_groups(protein_models, protein_atoms, backbone):
    """The chain groups as indices into the backbone array, from the staged protein topology; `[]` when absent.

    The topology states each chain's bead count, in the trajectory's protein order. A topology whose total does not
    match the trajectory is not usable for this: it would split the wrong residues, so the caller walks the protein as
    one chain and says so.
    """
    lengths = [len(model.get('atoms') or ()) for model in protein_models]
    if not lengths or sum(lengths) != len(protein_atoms):
        return []
    groups, start = [], 0
    for length in lengths:
        stop = start + length
        inside = [position for position, atom in enumerate(backbone)
                  if start <= int(protein_atoms[atom]) < stop]
        groups.append(np.asarray(inside, dtype=int))
        start = stop
    return [group for group in groups if len(group)]


def terminal_bead(model):
    """The head-group bead farthest from the tail beads' centre of mass, from the model's own geometry.

    A detergent's head group is several beads, so "the terminal head group polar bead" is located by geometry rather
    than a bead name: the non-tail, non-virtual bead farthest from the tail group's centre of mass in the model's
    reference geometry. The rule is the approved one, and a new detergent needs no code change.

    Answers `{'name', 'run_name', 'type'}`, or `None` when the model states no bead it can choose between. `name` is
    the mapping's label and `run_name` the run-layout atom name the trajectory carries.
    """
    beads = model.get('beads') if isinstance(model, dict) else None
    if not isinstance(beads, list) or not beads:
        return None
    tails, head = [], []
    for bead in beads:
        if not isinstance(bead, dict):
            continue
        name = str(bead.get('name') or '')
        position = bead.get('position')
        if not isinstance(position, (list, tuple)) or len(position) != 3:
            continue
        point = np.asarray(position, dtype=float)
        if name.upper().startswith('TAIL'):
            tails.append(point)
        elif not bead.get('virtual_site'):
            head.append({'name': name, 'run_name': run_name(bead),
                         'type': str(bead.get('type') or ''), 'point': point})
    if not tails or not head:
        return None
    centre = np.mean(tails, axis=0)
    chosen = max(head, key=lambda entry: float(np.linalg.norm(entry['point'] - centre)))
    return {'name': chosen['name'], 'run_name': chosen['run_name'], 'type': chosen['type']}


def draw_molecules(count, run_id, draw=MOBILITY_MOLECULES):
    """The molecule positions drawn and the seed: sorted, so a re-read draws the same pair, seeded by the run id."""
    seed = int(hashlib.sha256(str(run_id).encode('utf-8')).hexdigest()[:8], 16)
    return sorted(random.Random(seed).sample(range(int(count)), min(int(draw), int(count)))), seed


def _draw_detergents(universe, selection, model, run_id):
    """The drawn detergents, the atom each terminal bead is, and the family facts; empty when none can be drawn.

    Every detergent residue must hold exactly one atom of the model's terminal bead name, or the sample and the
    model disagree and no draw is made: a wrong bead would be a wrong picture, not a missing one. The molecule's
    `index` is its 1-based place in the run's detergent order, the same spelling pdc-structure's spatial figure uses.
    """
    bead = terminal_bead(model) if model else None
    if bead is None or not len(selection['detergent']):
        return [], np.array([], dtype=int), None, None
    residues = sorted(universe.atoms[selection['detergent']].residues, key=lambda residue: int(residue.resid))
    if len(residues) < MOBILITY_MOLECULES:
        return [], np.array([], dtype=int), len(residues), None
    atoms = []
    for residue in residues:
        found = [atom for atom in residue.atoms if str(atom.name).strip() == bead['run_name']]
        if len(found) != 1:
            return [], np.array([], dtype=int), len(residues), None
        atoms.append(int(found[0].index))
    picks, seed = draw_molecules(len(residues), run_id)
    molecules = []
    for position in picks:
        molecules.append({'name': f'{str(residues[position].resname).strip()}{position + 1}', 'index': position + 1,
                          'residue': str(residues[position].resname).strip(), 'bead': bead['name'],
                          'bead_type': bead['type'], 'atom': atoms[position]})
    return molecules, np.asarray([molecule['atom'] for molecule in molecules], dtype=int), len(residues), seed


def _read(work, structure_path, trajectory, criterion, protein_models, model=None, run_id=None):
    """One pass over the published sample: the joined backbone, its times, the box and the drawn detergents.

    The sample is opened through symlinks in a temporary directory: MDAnalysis writes its `*_offsets.npz` cache beside
    the file it is given, and every file this producer leaves in `work` is published as the attempt's output. The two
    detergents the mobility block follows are resolved from the run's own model, and their terminal bead's raw
    position and minimum-image distance to the nearest protein bead are carried frame by frame; the fit onto the
    reference happens once the reference is known.
    """
    with tempfile.TemporaryDirectory(prefix='pdc-dynamics-reader-') as directory:
        linked_structure = Path(directory) / f'structure{structure_path.suffix or ".gro"}'
        linked_sample = Path(directory) / f'sample{trajectory.suffix or ".xtc"}'
        os.symlink((Path(work) / structure_path).resolve(), linked_structure)
        os.symlink((Path(work) / trajectory).resolve(), linked_sample)
        universe = mda.Universe(str(linked_structure), str(linked_sample))
        selection = backbone_selection(universe, criterion['detergent_residue'])
        if not len(selection['protein']):
            raise ValueError(f'the run records a protein but {Path(trajectory).name} holds no non-solvent bead for it')
        groups = chain_groups(protein_models, selection['protein'], selection['backbone'])
        molecules, atom_indices, available, seed = _draw_detergents(universe, selection, model, run_id)
        frames, times_ns, cell_nm, orthorhombic = [], [], None, True
        beads, distances = [], []
        for step in universe.trajectory:
            positions = universe.atoms.positions / 10.0
            if cell_nm is None:
                cell_nm = np.asarray(universe.dimensions, dtype=float).copy()
                cell_nm[:3] /= 10.0
                orthorhombic = bool(np.allclose(cell_nm[3:], 90.0))
            joined = whole_chains(positions[selection['protein']][selection['backbone']], groups, cell_nm,
                                  orthorhombic)
            frames.append(joined)
            times_ns.append(round(float(step.time) / 1000.0, 6))
            if molecules:
                raw = positions[atom_indices]
                protein_positions = positions[selection['protein']]
                beads.append(raw)
                # The distance is to the nearest protein bead of any kind, minimum-image: the protein's body, not
                # only the backbone a figure draws.
                distances.append([float(np.linalg.norm(
                    structure.min_image_vectors(bead - protein_positions, cell_nm, orthorhombic), axis=1).min())
                    for bead in raw])
    return {'frames': np.asarray(frames, dtype=float), 'times_ns': times_ns, 'cell_nm': cell_nm,
            'orthorhombic': orthorhombic, 'selection': selection, 'chains': groups,
            'molecules': molecules, 'beads': np.asarray(beads, dtype=float) if molecules else None,
            'distances': np.asarray(distances, dtype=float) if molecules else None,
            'available': available, 'seed': seed}


# ------------------------------------------------------------------------------------------------------------------
# The record


def _rounded(value, digits=6):
    number = float(value)
    return None if not math.isfinite(number) else round(number, digits)


def _names_digest(names):
    """A digest of the backbone bead names in selection order: two runs are comparable only when it agrees."""
    return hashlib.sha256(' '.join(str(name) for name in names).encode('utf-8')).hexdigest()


def _subject(selection, chains):
    subject = {'selection': 'protein backbone beads', 'backbone': f'name {BACKBONE}',
               'atoms': int(len(selection['backbone'])), 'residues': int(selection['residues']),
               'names_sha256': _names_digest(selection['names'])}
    if selection['fallback']:
        subject['fallback'] = ('the protein names no BB backbone bead, so every protein bead is measured')
    if not chains:
        subject['chains'] = 'not stated by the staged protein topology; the protein is walked as one chain'
    else:
        subject['chains'] = int(len(chains))
        # The backbone count per chain: a figure can draw the joined reference without bridging two chains.
        subject['chain_backbone'] = [int(len(group)) for group in chains]
    return subject


def _reference(cluster, cutoff_nm=CLUSTER_CUTOFF_NM):
    return {'method': 'gromos', 'cutoff_nm': float(cutoff_nm), 'clusters': int(cluster['clusters']),
            'largest_cluster_frames': int(cluster['frames']), 'total_frames': int(cluster['total']),
            'largest_cluster_fraction': _rounded(cluster['fraction']),
            'representative': 'middle structure of the largest cluster',
            'representative_frame': int(cluster['index'])}


def _method():
    return ('One MDAnalysis pass over the sample of at most 400 frames that pdc-structure already published; the '
            'production leg itself is never read again. The protein is every residue that is neither the detergent '
            'nor a solvent bead, and the measured beads are the backbone beads (name BB) -- or every protein bead '
            'when the protein names none. Each chain is joined along its own residue order by the whole-cell '
            'translation its shortest periodic image needs, so a backbone written in two images is one chain again, '
            f'and the chains are placed in one image. The joined backbone is clustered with `gmx cluster -method '
            f'gromos -cutoff {CLUSTER_CUTOFF_NM:.2f}`, and the middle structure of the largest cluster is the '
            'reference. Every sampled frame is fitted to that reference by a least-squares rigid superposition: RMSD '
            'is the root-mean-square distance of the backbone beads to the reference, RMSF is each bead\'s '
            'root-mean-square deviation from its own mean fitted position, and PCA is the SVD of the fitted, centred '
            f'coordinates with the first {COMPONENTS} components kept (variance s^2/(T-1)). The record stays in this '
            'run\'s own reference frame; superposing two runs is a comparison view, not a measurement this record '
            'makes. Two detergents drawn at random are carried through the same fit: their terminal head bead\'s '
            'positions in the reference frame and its distance to the nearest protein bead are the mobility block.')


def _caveats(*, clustered, components, frames):
    caveats = [
        'It measures one run and establishes no validation: scientifically_validated is false.',
        'The reference is the middle structure of the largest cluster at a GROMOS cutoff of '
        f'{CLUSTER_CUTOFF_NM:.2f} nm. "Most-populated" is relative to that cutoff and that clustering method: a '
        'different cutoff would name a different shape, and the record states the one it used.',
        'Every frame was fitted to the reference by a rigid superposition, so RMSD measures a change of shape from '
        'that reference, not a displacement in the simulation box.',
        'The chain is joined along its residue order by the shortest periodic image. A genuine gap wider than half '
        'the box would be joined as well; the record cannot tell the two apart from one sample.',
        'A principal component\'s sign is arbitrary: an SVD may return a direction or its negative, so a comparison '
        'of two runs\' components takes the absolute value of their correlation.',
        f'The record keeps the first {COMPONENTS} components only, which is what the Compare runs figure draws. '
        'More would need a new attempt (the payload is empty).',
        'Only the protein backbone beads are measured. Side-chain and detergent motion are not in these numbers.',
    ]
    if not clustered:
        caveats.append('The sample holds fewer than two frames, so no clustering was made and the middle sampled frame '
                       'is the reference.')
    if components == 0:
        caveats.append(f'The sample holds fewer than {MIN_PCA_FRAMES} frames, so no principal component is '
                       'defined and the PCA block is absent.')
    elif components < COMPONENTS:
        caveats.append(f'The sample yields {components} component(s): a variance needs T - 1 directions, so fewer '
                       f'than the {COMPONENTS} this analysis keeps were available.')
    if frames < 3:
        caveats.append('With this few frames the RMSD and RMSF are what the sample holds, not a description of the '
                       'run\'s motion.')
    return caveats


def _no_protein_record(sampling, attempt):
    """A published record for a run with no protein: no series, no reference, and the reason in words."""
    return {
        'schema_version': SCHEMA_VERSION, 'kind': 'pdc-dynamics', 'created_at': files.now_iso(),
        'structure_attempt': attempt, 'leg': {}, 'sampling': sampling, 'protein_present': False,
        'subject': {'selection': 'protein backbone beads', 'backbone': f'name {BACKBONE}', 'atoms': 0,
                    'residues': 0, 'names_sha256': None},
        'reference': None,
        'method': _method(),
        'caveats': ['This run records no protein, so there is no protein motion to measure: the Compare runs figure '
                    'names it instead of drawing a zero.',
                    'It establishes no validation: scientifically_validated is false.'],
        'scientifically_validated': False,
    }


def _sampling(published, times_ns):
    """The sampling block: what the run's structure record states, with this analysis's own frame count and span."""
    source = (published or {}).get('sampling') or {}
    times = [float(value) for value in times_ns]
    return {'frames_sampled': len(times) or source.get('frames_sampled'), 'stride': source.get('stride'),
            'first_ns': _rounded(times[0]) if times else None,
            'dt_ps': _rounded((times[1] - times[0]) * 1000.0) if len(times) > 1 else None,
            'time_ns': _rounded(times[-1]) if times else None,
            'extracted_trajectory': SAMPLE}


def run(work, payload=None):
    """Read the staged sample, write `pdc-dynamics.json`, and answer the numbers a reader checks first."""
    validate_payload(payload)
    work = Path(work)
    attempt, published = _published(work)
    manifest = readers.run_manifest(work)
    criterion = structure._criterion(manifest, structure._staged_assessment(work))
    # The model's own geometry names the terminal bead; the model is a run input pdc-structure already stages.
    model = files.read_json(work / 'inputs' / 'detergent_CG.json')
    model = model if isinstance(model, dict) else None
    sampling = _sampling(published, [])
    if not criterion['protein_present']:
        record = _no_protein_record(sampling, attempt)
        files.atomic_json(work / RECORD, record)
        return {'protein_present': False, 'frames': 0, 'components': 0}

    if mda is None:
        raise RuntimeError('MDAnalysis is required for the protein pass of pdc-dynamics')
    try:
        trajectory, structure_path = readers.chosen_trajectory(work)
    except readers.MissingTrajectory:
        raise layout.NoTrajectory('the run publishes no pdc-structure sample to read') from None
    except readers.MissingStructure as error:
        raise ValueError(f'the run stages no structure beside {error.trajectory.name}, so its beads cannot be read') \
            from None

    progress.report('pdc-dynamics: reading the protein backbone from the published sample')
    measured = _read(work, structure_path, trajectory, criterion, structure._staged_protein_models(work),
                     model=model, run_id=str(manifest.get('id') or ''))
    frames, times_ns = measured['frames'], measured['times_ns']
    gmx = tools.tool_path('gmx')
    if not gmx:
        raise FileNotFoundError('GROMACS is not available')

    cluster = None
    if len(frames) >= 2:
        cluster = _cluster(gmx, frames, times_ns, measured['cell_nm'], measured['selection']['names'])
        reference = frames[cluster['index']]
    else:
        reference = frames[len(frames) // 2]

    progress.report('pdc-dynamics: fitting the frames to the reference')
    fitted, rmsd = fit_frames(frames, reference)
    spread = rmsf(fitted)
    pca_block = None
    if len(frames) >= MIN_PCA_FRAMES:
        pca_block = pca(fitted)
    # The mobility block needs the reference the PCA block publishes, so it is written only when a component exists.
    mobility = _mobility(measured, reference, criterion.get('contact_nm')) if pca_block is not None else None

    sampling = _sampling(published, times_ns)
    record = {
        'schema_version': SCHEMA_VERSION, 'kind': 'pdc-dynamics', 'created_at': files.now_iso(),
        'structure_attempt': attempt,
        'leg': {key: (published.get('leg') or {}).get(key) for key in ('name', 'stage_directory')
                if (published.get('leg') or {}).get(key) is not None},
        'sampling': sampling,
        'subject': _subject(measured['selection'], measured['chains']),
        'protein_present': True,
        'reference': _reference(cluster) if cluster else {
            'method': 'none', 'cutoff_nm': None, 'clusters': None, 'largest_cluster_frames': None,
            'total_frames': len(frames), 'largest_cluster_fraction': None,
            'representative': 'middle sampled frame (too few frames to cluster)',
            'representative_frame': len(frames) // 2},
        'rmsd_nm': {'times_ns': times_ns, 'values': [_rounded(value) for value in rmsd],
                    'mean': _rounded(rmsd.mean()), 'max': _rounded(rmsd.max())},
        'rmsf_nm': {'values': [_rounded(value) for value in spread],
                    'mean': _rounded(spread.mean()), 'max': _rounded(spread.max())},
        'method': _method(),
        'caveats': _caveats(clustered=cluster is not None,
                            components=len(pca_block['fraction']) if pca_block else 0, frames=len(frames)),
        'scientifically_validated': False,
    }
    if pca_block is not None:
        record['pca'] = {'components': int(len(pca_block['fraction'])),
                         'fraction': [_rounded(value) for value in pca_block['fraction']],
                         'cumulative': [_rounded(value) for value in pca_block['cumulative']],
                         'loadings': [[_rounded(value) for value in row] for row in pca_block['loadings']],
                         'reference_nm': [[_rounded(value, 4) for value in row] for row in reference]}
    if mobility is not None:
        record['mobility'] = mobility
        record['caveats'].append(
            'Detergent mobility follows two detergents drawn at random (the seed is recorded). Their terminal '
            'head bead is placed in the reference frame by the same fit, and the distance is to the nearest '
            'protein bead of any kind; a different pair needs a new attempt.')
    files.atomic_json(work / RECORD, record)
    return {'protein_present': True, 'frames': len(frames), 'atoms': record['subject']['atoms'],
            'rmsd_nm': record['rmsd_nm']['mean'], 'rmsf_nm': record['rmsf_nm']['mean'],
            'components': record.get('pca', {}).get('components', 0)}
