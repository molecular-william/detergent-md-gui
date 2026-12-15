"""`pdc-structure`: one bounded sample of a run's production leg, read by GROMACS' own analyses.

The definitions are `docs/plans/2026-11-09-pdc-analyses-definitions.md` §3 and the report schema v3 is
`docs/plans/2026-11-24-pdc-complex-data-panel.md` §3.4, extended by
`docs/plans/2026-11-27-pdc-protein-surface-and-detergent-positions.md`. The leg is the run's own segmenter's latest
playable segment -- the extension when it ran, else the assessment. It is sampled once, with `gmx trjconv`, and every
tool reads that one file: `gmx gyrate` for the radius of gyration, `gmx rdf` for the radial distributions (receptor
COM→head and receptor COM→tail), `gmx select` + `gmx mindist -on` for the
protein–detergent groups and the pooled contact, and the producer's periodic KD-tree for the water–head /
water–tail bead counts. One MDAnalysis pass over the same sample also gives the protein's coarse-grained
hydrophilic/hydrophobic SASA (with the detergent beads as occluders) and the two representative detergents'
head-group positions; see `protein_surface.py`.

The micelle membership is not re-derived. It is the run's own criterion, `pdc_assessment.assess_micelle`, applied
frame by frame: tail beads within the run's `contact_nm`, the largest connected cluster. The gyration tensor is the
one number GROMACS does not give (§1.1): its eigenvalues are a numpy calculation on the same sample, and its derived
shape numbers state their formula in the record.

The four tunable thresholds are the payload contract (`validate_payload`) and are recorded with their effective
values: the RDF bin, the RDF range (cut to half the shortest box edge), the contact cutoff (the run's own micelle
criterion by default) and the water-bead cutoff. Each metric is drawn to its own PNG, so a reader can read a number
without the panel that drew it.

Nothing here decides whether a run is scientifically valid. The record carries `scientifically_validated: false`,
its method, its sampling, its cutoffs and its caveats beside every number.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from dashboard import files
from dashboard.analysis import progress
from dashboard.analysis.runs import layout, readers, structures, trajectory_header
from dashboard.analysis.runs import segments as engine_segments
from dashboard.analysis.runs.statistics import block_summary
from detergent_pdc.models.molecules.detergent_cg import run_name
from scipy.spatial import cKDTree

MAX_FRAMES = readers.MAX_FRAMES
from dashboard.execution import tools
from detergent_pdc import segments as pdc_segments
from detergent_pdc import topologies as pdc_topologies
from detergent_pdc.analysis.runs import protein_surface
from detergent_pdc.execution.adapters import pdc_assessment

try:  # the aggregation pass needs a reader; `run` refuses in its own words when it is absent
    import MDAnalysis as mda
except ImportError:  # pragma: no cover - exercised by an install without the dependency
    mda = None

RECORD = 'pdc-structure.json'
#: The one extracted sample every tool reads. It is published with the report, so a reader can rerun a tool on the
#: same frames without copying the leg.
SAMPLE = 'sample.xtc'
#: `gmx mindist` writes two optional defaults even when only `-on` is asked for: `-od` (the distance distribution,
#: default `mindist.xvg`) and `-o` (the closest atom pair, default `atm-pair.out`). Every call names both and the
#: producer removes them: an unnamed default leaves `mindist.xvg` plus one `#mindist.xvg.N#` backup per group in the
#: published output, which is clutter a reader cannot use. `-o`'s own parser requires the `.out` suffix.
MINDIST_DISTANCE = 'mindist-distance.out'
MINDIST_DISTRIBUTION = 'mindist-distance-distribution.xvg'
#: The extraction's own output, deleted after clustering so only the file every tool reads is published.
RAW_SAMPLE = 'sample-raw.xtc'
#: `sample-raw.xtc` made whole (`trjconv -pbc mol -center`), then clustered into `SAMPLE`. The leg's raw `run.xtc` is
#: what this attempt stages, so the periodic-boundary fix is paid at sample size (a few seconds), not on the leg's
#: 2.8 GB derived copy.
WHOLE_SAMPLE = 'sample-whole.xtc'
#: The RDF curves' own sample: the final window of the leg, so they describe the late organization rather than the
#: whole trajectory. The other measurements keep the whole-leg sample.
RDF_SAMPLE = 'rdf-sample.xtc'
#: The RDF extraction's own output, made whole into `RDF_SAMPLE` and then deleted.
RDF_RAW = 'rdf-raw.xtc'
RDF_WINDOW_NS = 100.0
#: The radial distribution's own interval: 0.05 nm bins, out to 8 nm as the literature-style receptor-centre
#: measurement needs the detergent shell (~2-3 nm). Both are the analysis's choice, not the run's (Q8); `r_max` is
#: cut to half the shortest box edge because a minimum-image distance beyond it is not unique. The payload can
#: override both (`validate_payload`).
BIN_WIDTH_NM = 0.05
R_MAX_NM = 8.0
#: The bead-contact cutoff. The run's own micelle contact distance is the smallest defensible default: it is a
#: number the run recorded and the distance its own criterion already calls a contact (Q8's cutoff is the user's).
CONTACT_NM = pdc_assessment.CONTACT_NM
#: The water-bead contact cutoff: a Martini W bead near a head or tail bead. It is a bead coordination count, not
#: the papers' all-atom hydration number -- one W bead stands for several waters.
WATER_CUTOFF_NM = 0.6
#: The only residue name the water contact groups count. Ions are not water, so `SOLVENT_RESIDUES` is not reused.
WATER_RESIDUE = 'W'
#: The allowed range of each payload threshold (plan §3.3). A blank field means the default.
THRESHOLD_RANGES = {'rdf_bin_nm': (0.01, 0.20), 'rdf_rmax_nm': (0.5, 8.0),
                    'contact_nm': (0.2, 1.5), 'water_cutoff_nm': (0.2, 1.5)}
#: One PNG per plotted metric, published beside the report and named there (`figures`).
FIGURES = ('pdc-structure-rdf.png', 'pdc-structure-contacts-protein.png', 'pdc-structure-contacts-water.png',
           'pdc-structure-shape.png', 'pdc-structure-aggregation.png', 'pdc-structure-sasa.png',
           'pdc-structure-spatial.png')
#: One pass over a multi-gigabyte leg is minutes, not the seconds a parsed xvg takes.
EXTRACT_TIMEOUT_S = 1800
TOOL_TIMEOUT_S = 600
#: The solvent residue names the protein selection excludes. The engine's own set, reused rather than restated.
SOLVENT_RESIDUES = structures.WATER_RESIDUES


# ------------------------------------------------------------------------------------------------------------ units

def parse_xvg(path):
    """`(x, {legend: values})` from one XVG, every column labelled by its own `@ sN legend` line.

    The columns are not in the order a request named them, so a reader that counted columns would label every curve
    with the one next to it. This is the shared rule `readers.xvg_columns` keeps for `gmx energy`; `gmx gyrate`
    writes `Rg`, `Rg/sX/N`, ... and `gmx mindist` writes `<reference>-<probe>`.
    """
    labels, times, columns = readers.xvg_columns(path)
    data: dict[str, list[float]] = {}
    # Row-major, so two columns sharing a legend interleave exactly as they did when this walked the rows itself.
    for row in range(len(times)):
        for index, column in enumerate(columns):
            data.setdefault(labels[index], []).append(column[row])
    return list(times), data


def stride_for(frames_in_file, max_frames=MAX_FRAMES):
    """The existing frame bound: one frame in every `stride`, at most `max_frames` frames."""
    return readers.frame_stride(frames_in_file, max_frames)


def rdf_window(first_ns, span_ns, frame_dt_ps, max_frames=MAX_FRAMES):
    """The final RDF window: `min(100 ns, half the leg)`, and the stride that samples at most `max_frames`.

    The user asked for the shorter of the final 100 ns and the final half of the leg. The window is a *time* window;
    `frames_in_window` is its frame count and `stride` is the frame stride that keeps the sample within the bound.
    `None` when the leg states no usable time span, so the caller can fall back to the whole-leg sample.
    """
    try:
        first_ns = float(first_ns)
        span_ns = float(span_ns)
        frame_dt_ps = float(frame_dt_ps)
    except (TypeError, ValueError):
        return None
    if not (span_ns > 0 and frame_dt_ps > 0):
        return None
    window_ns = min(RDF_WINDOW_NS, span_ns / 2.0)
    start_ns = first_ns + span_ns - window_ns
    frames_in_window = max(1, int(round(window_ns * 1000.0 / frame_dt_ps)))
    stride = max(1, math.ceil(frames_in_window / int(max_frames)))
    end_ns = first_ns + span_ns
    return {'window_ns': round(window_ns, 6), 'start_ns': round(start_ns, 6),
            'end_ns': round(end_ns, 6),
            # `trjconv -e` includes a frame exactly at the end; stop half a step short so the window's frame count
            # is the one the stride was computed for (a 100 ns, 25 ps window is 4000 frames, not 4001).
            'extraction_end_ns': round(end_ns - frame_dt_ps / 2000.0, 6),
            'frames_in_window': frames_in_window, 'stride': stride,
            'basis': ('last 100 ns' if RDF_WINDOW_NS <= span_ns / 2.0 else 'last 50% of the leg')}


def sample_arguments(frames_in_file, first_ns, dt_ps):
    """`(trjconv arguments, stride)` for the one extraction.

    `-dt` takes a time, not a frame count, so the stride is converted with the file's own step. A file whose first
    frame is not at t = 0, or that states no step, is sampled with `-skip`: the stride is then exact and the bound
    still holds, and the command list shows which of the two was used.
    """
    stride = stride_for(frames_in_file)
    if dt_ps and not first_ns:
        return ['-dt', f'{stride * float(dt_ps):g}'], stride
    return ['-skip', str(stride)], stride


# ------------------------------------------------------------------------------------------------------- thresholds

def validate_payload(payload):
    """The queue-time threshold contract: the four tunable values, or `ValueError` naming the bad one.

    A blank field -- absent, `None` or an empty string -- means the default, so it is dropped rather than stored as a
    second spelling of it. The returned dict is the payload the attempt's identity is built from: floats for the
    values that were given, nothing else. Unknown keys are refused, because a payload that silently lost a misspelt
    threshold would report the default while the reader believed otherwise.
    """
    if payload is None:
        return {}
    if not isinstance(payload, dict):
        raise ValueError('the pdc-structure payload must be an object of threshold values')
    unknown = sorted(set(payload) - set(THRESHOLD_RANGES))
    if unknown:
        raise ValueError(f'unknown pdc-structure threshold(s): {", ".join(unknown)}')
    cleaned = {}
    for key, value in payload.items():
        if value is None:
            continue
        if isinstance(value, str):
            value = value.strip()
            if not value:
                continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f'{key} must be a number') from None
        if not math.isfinite(number):
            raise ValueError(f'{key} must be a finite number')
        low, high = THRESHOLD_RANGES[key]
        if not low <= number <= high:
            raise ValueError(f'{key} must be between {low:g} and {high:g}')
        cleaned[key] = number
    return cleaned


def resolve_thresholds(payload, contact_nm):
    """The thresholds one attempt uses: the validated payload over the run's own contact and the defaults."""
    given = validate_payload(payload)
    return {'rdf_bin_nm': given.get('rdf_bin_nm', BIN_WIDTH_NM),
            'rdf_rmax_nm': given.get('rdf_rmax_nm', R_MAX_NM),
            'contact_nm': given.get('contact_nm', float(contact_nm)),
            'water_cutoff_nm': given.get('water_cutoff_nm', WATER_CUTOFF_NM)}


def effective_rmax(requested_nm, box_nm):
    """The requested `r_max`, cut to half the shortest box edge; beyond it a minimum-image distance is not unique."""
    box_nm = [float(value) for value in (box_nm or [])]
    half = min(box_nm) / 2.0 if len(box_nm) == 3 and min(box_nm) > 0 else None
    return round(min(float(requested_nm), half) if half else float(requested_nm), 4)


def strongest_peak(r_nm, g):
    """The global maximum of `g`, as `(r_nm, g)`: the shell maximum the receptor-centre rows report.

    A receptor-centre RDF can have a small depletion bump below bulk at short range; calling that the "first peak"
    would report the wrong thing. The strongest point is the detergent shell, and the record states that kind.
    """
    values = [float(value) for value in g]
    if not values:
        return None, None
    best = int(np.argmax(values))
    return float(r_nm[best]), values[best]


def gyration_tensor(points):
    """The gyration tensor's eigenvalues in nm², largest first, from points already in one periodic image.

    `S = (1/N) Σ (r_i - <r>)(r_i - <r>)^T` (§3.2), unweighted on purpose: every bead is one point, and `gmx
    gyrate`'s mass-weighted Rg is a different number reported beside it.
    """
    points = np.asarray(points, dtype=float)
    centred = points - points.mean(axis=0)
    return [float(value) for value in np.linalg.eigvalsh(centred.T @ centred / len(points))[::-1]]


def shape_metrics(eigenvalues):
    """Asphericity in nm² and the relative shape anisotropy from the eigenvalues, largest first.

    `b = λ1 - (λ2 + λ3) / 2` and `κ² = (3/2) (Σλ² / (Σλ)² - 1/3)` (Q2's option a). Both are stated as formulas in
    the report's method; a sphere gives 0 and a line gives 1 for `κ²`.
    """
    first, second, third = (float(value) for value in eigenvalues[:3])
    total = first + second + third
    anisotropy = (1.5 * (sum(value ** 2 for value in (first, second, third)) / total ** 2 - 1.0 / 3.0)
                  if total > 0 else 0.0)
    return {'asphericity_nm2': first - (second + third) / 2.0,
            'relative_shape_anisotropy': max(0.0, min(1.0, anisotropy))}


def unwrap(molecules, positions, box):
    """Move whole molecules into one periodic image around the first molecule; nm in, nm out.

    `whole.xtc` keeps molecules whole but does not cluster the micelle, so a micelle across a box face would
    otherwise read as two fragments and its shape would span two periodic images (measured on a 9.4 nm box:
    `trajectory_overview.py:180-188`). Only whole molecules are moved; their internal geometry is untouched.
    """
    moved = np.asarray(positions, dtype=float).copy()
    centres = np.array([moved[group].mean(axis=0) for group in molecules])
    if len(centres) < 2:
        return moved
    box = np.asarray(box, dtype=float)
    shifts = -np.round((centres - centres[0]) / box) * box
    for group, shift in zip(molecules, shifts):
        moved[group] += shift
    return moved


def min_image_vectors(vectors, box, orthorhombic):
    """The shortest periodic image of each vector, nm; `box` is the six-value cell in nm.

    An orthorhombic cell is the round-to-nearest-cell shift every other pass here uses; a triclinic one is
    MDAnalysis' own minimum-image formula, so a measurement never assumes a rectangular cell it does not have.
    """
    vectors = np.atleast_2d(np.asarray(vectors, dtype=float))
    box = np.asarray(box, dtype=float)
    if orthorhombic:
        return vectors - np.round(vectors / box[:3]) * box[:3]
    from MDAnalysis.lib.distances import minimize_vectors
    return minimize_vectors(vectors, box)


def lattice_shifts(vectors, box, orthorhombic):
    """The whole-cell translations that put each vector in its nearest periodic image, nm.

    This is the other half of `min_image_vectors`: a shift is a whole number of cell vectors, never the residual.
    Moving two separate molecules into one image is a lattice shift -- their real offset is kept -- while a distance
    or a position in the protein frame is the residual after that shift. Tearing the two apart is the bug a sign
    error here produces, and the two chains of a protein are the case that shows it.
    """
    vectors = np.atleast_2d(np.asarray(vectors, dtype=float))
    box = np.asarray(box, dtype=float)
    if orthorhombic:
        return -np.round(vectors / box[:3]) * box[:3]
    from MDAnalysis.lib.distances import minimize_vectors
    return minimize_vectors(vectors, box) - vectors


def assemble_protein(chains, positions, micelle_centre, box, orthorhombic):
    """One periodic image of the protein, nm, with every chain whole and the protein beside the micelle.

    The detergent coordinates are left exactly as the clustered sample wrote them: a micelle can be wider than half a
    box, and shifting its molecules one at a time would tear it. The protein is the part that moves. Each chain is
    brought to the image nearest chain 0 first, so a protein whose chains were written across a face is whole, and
    then the whole protein is translated by one minimum-image vector toward the detergent centre of mass.
    """
    moved = np.asarray(positions, dtype=float).copy()
    if len(chains) > 1:
        base = moved[chains[0]].mean(axis=0)
        for chain in chains[1:]:
            moved[chain] += lattice_shifts(moved[chain].mean(axis=0) - base, box, orthorhombic)[0]
    centre = moved.mean(axis=0)
    moved += lattice_shifts(centre - np.asarray(micelle_centre, dtype=float), box, orthorhombic)[0]
    return moved


# --------------------------------------------------------------------------------------------------------- the files

def _manifest(work):
    return readers.run_manifest(work)


def _run_type(run_dir):
    return _manifest(run_dir).get('run_type') or 'pdc'


def _run_input(root, trajectory):
    """The run input beside a trajectory: its own stem, then a production `run.tpr`, then `topol.tpr`."""
    directory = Path(root) / Path(trajectory).parent
    for name in (f'{Path(trajectory).stem}.tpr', 'run.tpr', 'topol.tpr'):
        path = directory / name
        if path.is_file():
            return path
    return None


def _assessment_path(root):
    """The newest micelle assessment the run wrote, or `None`: the final assessment answers first."""
    for stage in ('final_assessment', 'micelle_assessment'):
        path = layout.stage_path(Path(root), stage, 'assessment.json')
        if path is not None:
            return path
    return None


def _leg(work):
    """The one staged trajectory this attempt reads, with the structure beside it.

    The shared reader selects both; this translates its refusals into this analysis's own vocabulary -- the leg's
    absent trajectory is `NoTrajectory` (the worker records a producer with nothing to do as `skipped`), and the
    structure it names is the beads this report reads.
    """
    try:
        return readers.chosen_trajectory(work, exclude=(SAMPLE,))
    except readers.MissingTrajectory:
        raise layout.NoTrajectory('this run offers no trajectory to sample') from None
    except readers.MissingStructure as error:
        raise ValueError(f'the run stages no structure beside {error.trajectory.name}, so its beads cannot be '
                         'read') from None


def _staged_assessment(work):
    """The staged assessment record, newest stage first, or `None` when this run wrote none."""
    found = sorted(path for path in Path(work).rglob('assessment.json') if path.is_file())
    for path in reversed(found):
        try:
            data = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if isinstance(data, dict):
            return data
    return None


def _work_name(work, path):
    return Path(path).relative_to(Path(work)).as_posix()


def _staged_protein_models(work):
    """The protein's moleculetypes from the staged martinize output, in chain order; `[]` when none is usable."""
    paths = sorted(Path(work).glob('stages/*/cg/molecule_*.itp'), key=pdc_topologies.molecule_order)
    models = []
    for path in paths:
        try:
            models.append(structures.read_moleculetype(path))
        except (OSError, ValueError):
            return []
    return models


def _staged_detergent_bead_types(work):
    """`{bead name: Martini 3 type}` from the staged detergent model; `{}` when it is absent or unreadable."""
    path = Path(work) / 'inputs' / 'detergent_CG.json'
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return {run_name(bead): str(bead.get('type') or '')
            for bead in data.get('beads') or () if bead.get('name')}


# ----------------------------------------------------------------------------------------------------------- the leg

def sources(run_dir, payload=None):
    """Stage exactly what this report reads: the leg's raw trajectory, structure and run input, its assessment.

    The leg is the pdc segmenter's latest playable segment (`segments.py:50-97`), which for a removal run is the
    extension and for a removal-off run is the assessment. `09_final_assessment` can never be chosen: it writes no
    trajectory. The run's manifest is staged by the worker itself.

    The trajectory is the leg's own `run.xtc`, not the stage's `whole.xtc`: the samples are made whole at sample size
    (`whole_steps`), so the 2.8 GB derived copy is never read and never needs rebuilding for an analysis. The raw
    file is mdrun's output, so it is always there; a run that somehow keeps only the whole copy still resolves.
    """
    run_dir = Path(run_dir)
    answer = engine_segments.segments(run_dir, _run_type(run_dir))
    playable = [entry for entry in answer.get('segments', [])
                if entry.get('trajectory') and not entry.get('duplicate_of')]
    if not playable:
        return {}
    chosen = playable[-1]
    entries = {}
    trajectory = engine_segments.present(run_dir, chosen['trajectory'])
    raw = engine_segments.present(run_dir, str(Path(chosen['trajectory']).with_name('run.xtc')))
    if raw is not None:
        trajectory = raw
    for field, path in (('trajectory', trajectory),
                        ('structure', engine_segments.present(run_dir, chosen.get('structure')))):
        if path is not None:
            entries[str(path.relative_to(run_dir))] = path
    run_input = _run_input(run_dir, chosen['trajectory'])
    if run_input is not None:
        entries[str(run_input.relative_to(run_dir))] = run_input
    assessment = _assessment_path(run_dir)
    if assessment is not None:
        entries[str(assessment.relative_to(run_dir))] = assessment
    model = run_dir / 'inputs' / 'detergent_CG.json'
    if model.is_file():
        entries[str(model.relative_to(run_dir))] = model
    for path in pdc_topologies.protein_topology_paths(run_dir):
        entries[str(path.relative_to(run_dir))] = path
    return entries


def _criterion(manifest, assessment):
    """The run's own micelle criterion and its system's names, read from its own records.

    `assessment.json` answers first because the run wrote those values when it judged the micelle; the manifest's
    settings answer for a run whose removal path was off and wrote no assessment at all. Neither is re-derived.
    """
    settings = manifest.get('settings') or {}
    record = assessment or {}
    residue = record.get('detergent_residue') or (settings.get('detergent_model') or {}).get('residue')
    if not residue:
        raise ValueError('the run records no detergent residue, so its detergent molecules cannot be told apart')
    tails = record.get('tail_beads') or settings.get('tail_beads') or []
    aggregation = record.get('aggregation_number') or settings.get('aggregation_number')
    contact = record.get('contact_nm') or settings.get('contact_nm') or CONTACT_NM
    return {'detergent_residue': str(residue),
            'tail_beads': [str(name) for name in tails],
            'contact_nm': float(contact),
            'aggregation_number': int(aggregation) if aggregation else None,
            'protein_present': bool(str(manifest.get('protein') or '').strip())}


def _stage_directory(trajectory):
    """The stage directory a run-relative trajectory sits in, as the run spells it."""
    parts = Path(trajectory).parts
    return parts[1] if parts and parts[0] == 'stages' else (parts[0] if parts else None)


# ---------------------------------------------------------------------------------------------------------- GROMACS

def whole_steps(source):
    """The two `trjconv -pbc mol -center` calls that make the extracted samples' molecules whole.

    The analyses stage the leg's raw `run.xtc`, where a molecule across a box face is written as two pieces; every
    measurement that needs molecular geometry (a detergent's size, the protein's shape) would read those pieces as
    one stretched molecule. Fixing the leg's whole trajectory costs 93 s and 2.8 GB for 20,001 frames; fixing the
    sample costs a few seconds for 400 frames and was measured to reproduce the trajectory's positions to 1.2e-4 nm.
    `trjconv` asks twice -- which group to centre and which to write -- and `System` answers both, as the stage
    scripts already do. The RDF sample's call is included only when that sample exists.
    """
    return ([['trjconv', '-s', source, '-f', RAW_SAMPLE, '-o', WHOLE_SAMPLE, '-pbc', 'mol', '-center'],
             ['trjconv', '-s', source, '-f', RDF_RAW, '-o', RDF_SAMPLE, '-pbc', 'mol', '-center']],
            'System\nSystem\n')


def cluster_steps(source, residue):
    """The two GROMACS calls that put the assembly in one periodic image before any tool reads the sample.

    Whole molecules are not enough: a micelle can sit across a box face with every molecule intact, and then
    `gmx gyrate` measures the distance between its two images. Measured on `d17de0a443f3` (80 DDM): Rg 6.48 nm on
    the staged `whole.xtc`, 1.96 nm once clustered — the wrong answer is a factor of three, so this is part of the
    measurement, not a polish. `trjconv` asks twice: which group to cluster (the detergent) and which to write
    (everything). The index is built with `all` first and the detergent second, so the answers are `1` and `0`.
    The input is `WHOLE_SAMPLE`, which `whole_steps` has already made whole.
    """
    return ([['select', '-s', source, '-select', 'all', f'resname {residue}', '-on', 'cluster.ndx']],
            ['trjconv', '-s', source, '-f', WHOLE_SAMPLE, '-n', 'cluster.ndx', '-o', SAMPLE, '-pbc', 'cluster'],
            '1\n0\n')


def error_tail(output):
    """The last few lines a person can act on: MPI's abort banner is not an error message.

    `trjconv -pbc cluster` prints one progress line per clustering iteration, and on failure GROMACS ends with the
    MPI shutdown banner. Reporting the last three lines therefore reported "You may or may not see output from other
    processes" and nothing else (seen once in four live runs of this producer); the real reason is above that.
    """
    lines = [line.strip() for line in str(output or '').splitlines() if line.strip()]
    boilerplate = ('MPI_ABORT', 'Open MPI', 'mpirun', 'You may or may not see output')
    useful = [line for line in lines if not any(phrase in line for phrase in boilerplate)
              and not set(line) <= {'-', '='}]
    return ' / '.join(useful[-4:]) or 'no output'


def _gmx(gmx, arguments, work, *, stdin=None, timeout=TOOL_TIMEOUT_S):
    result = subprocess.run([gmx, *arguments], cwd=work, input=stdin, capture_output=True, text=True,
                            timeout=timeout)
    if result.returncode:
        raise RuntimeError(f'gmx {arguments[0]} failed ({result.returncode}): '
                           f'{error_tail(result.stdout + result.stderr)}')
    return result


def _invoke(gmx, commands, step, arguments, work, *, stdin=None, timeout=TOOL_TIMEOUT_S):
    commands.append({'step': step, 'argv': ['gmx', *arguments]})
    return _gmx(gmx, arguments, work, stdin=stdin, timeout=timeout)


def _detergent_selection(residue):
    return f'resname {residue}'


def _tail_selection(residue, tails):
    return f'resname {residue} and name {" ".join(tails)}'


def _head_selection(residue, tails):
    return f'resname {residue} and not name {" ".join(tails)}' if tails else _detergent_selection(residue)


def _protein_selection(residue):
    return f'not resname {residue} {" ".join(SOLVENT_RESIDUES)}'

def _head_com_selection(residue, tails):
    """One head-group centre-of-mass position per detergent molecule."""
    return f'res_com of ({_head_selection(residue, tails)})'


def _head_point_selection(residue, tails, head_bead):
    """The one terminal polar head bead per detergent molecule, or the head-group centre of mass.

    The bead is the model's own point (one atom per molecule); the centre of mass is the fallback for a run whose
    model names no usable polar head bead.
    """
    return f'resname {residue} and name {head_bead}' if head_bead else _head_com_selection(residue, tails)


def _tail_edge_selection(residue, edge_tail):
    """The one edge-most tail bead per detergent molecule, or the whole tail group when the edge is unknown."""
    return _tail_selection(residue, [edge_tail] if edge_tail else [])


def _model_beads(path):
    """`(beads, positions)` from a staged detergent model, or `(None, None)` when it is unreadable.

    `positions` is keyed by bead name. The caller checks the file exists first, so it can state the different
    fallback its own measurement needs for a run that stages no model at all.
    """
    try:
        data = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None, None
    beads = [bead for bead in data.get('beads') or [] if bead.get('name')]
    positions = {str(bead.get('name')): np.asarray(bead.get('position'), dtype=float)
                 for bead in beads if bead.get('position') is not None}
    return beads, positions


def _run_tail_names(work, tails):
    """The run's atom names for the recorded tail beads: the model's export names, or the labels when it states none.

    `tails` is the manifest's tail list, which names the mapping's beads (`TAIL1`, `BEAD02`). The run's atoms are the
    export names (`B08`, `B02`); a two-character difference, and a GROMACS selection over the trajectory needs the
    second. An older run whose model states no export name, or a run with no model, keeps the labels, which is what
    its coordinates carry.
    """
    path = Path(work) / 'inputs' / 'detergent_CG.json'
    beads, _ = _model_beads(path) if path.is_file() else (None, None)
    if not beads:
        return [str(name) for name in tails]
    by_label = {str(bead['name']): run_name(bead) for bead in beads}
    return [by_label.get(str(name), str(name)) for name in tails]


def edge_tail_bead(work, tails):
    """`(edge bead name, source sentence, head bead names)` from the run's own detergent model geometry.

    The edge-most tail bead is the recorded tail bead farthest from the centre of mass of the head beads in the
    model the run prepared. It is a property of the molecule's recorded geometry, not of one trajectory frame; the
    model is the same one the build stamped. `None` when the run stages no model or the model has no usable tail:
    the caller then keeps the whole recorded tail group and says so.
    """
    path = Path(work) / 'inputs' / 'detergent_CG.json'
    if not path.is_file():
        return None, 'the run stages no detergent model, so the tail keeps every recorded tail bead', []
    beads, positions = _model_beads(path)
    if beads is None:
        return None, 'the run stages an unreadable detergent model, so the tail keeps every recorded tail bead', []
    head = [bead for bead in beads if bead.get('name') not in tails]
    tail = [bead for bead in beads if bead.get('name') in tails]
    if not head or not tail or any(str(bead.get('name')) not in positions for bead in head + tail):
        return None, 'the detergent model has no usable head/tail geometry, so the tail keeps every recorded tail bead', []
    centre = np.mean([positions[str(bead['name'])] for bead in head], axis=0)
    edge = max(tail, key=lambda bead: float(np.linalg.norm(positions[str(bead['name'])] - centre)))
    return (run_name(edge),
            'the tail bead farthest from the head-group centre of mass in the run\'s own detergent model',
            [run_name(bead) for bead in head])


#: The Martini 3 polarity families a head bead may name to be a *polar* bead. `C` is apolar and `unstated` names no
#: family at all, so neither is a polar head bead.
POLAR_FAMILIES = ('N', 'P', 'Q')


def terminal_head_bead(work, tails):
    """`(bead name, source sentence)` for the receptor→head RDF's head point, from the run's model geometry.

    The head point is one real (non-virtual) head bead whose Martini type names a polar family, chosen as the polar
    bead farthest from the tail-group centre of mass inside the run's own detergent model -- the terminal end of the
    head group, opposite the tails. A single bead is the head's location, so the curve measures the receptor to the
    outer bead rather than to the (often buried) centre of mass of a multi-bead head. `None` when the model is absent,
    unreadable, or names no usable polar head bead: the caller then keeps the head-group centre of mass and says so.
    """
    path = Path(work) / 'inputs' / 'detergent_CG.json'
    if not path.is_file():
        return None, 'the run stages no detergent model, so the head keeps the head-group centre of mass'
    beads, positions = _model_beads(path)
    if beads is None:
        return None, 'the run stages an unreadable detergent model, so the head keeps the head-group centre of mass'
    head = [bead for bead in beads if bead.get('name') not in tails]
    tail = [bead for bead in beads if bead.get('name') in tails]
    if not head or not tail or any(str(bead.get('name')) not in positions for bead in head + tail):
        return None, ('the detergent model has no usable head/tail geometry, so the head keeps the head-group '
                      'centre of mass')
    polar = [bead for bead in head
             if not bead.get('virtual_site')
             and structures.bead_family(bead.get('type')) in POLAR_FAMILIES]
    if not polar:
        return None, ('the detergent model names no polar head bead, so the head keeps the head-group centre of '
                      'mass')
    centre = np.mean([positions[str(bead['name'])] for bead in tail], axis=0)
    bead = max(polar, key=lambda bead: float(np.linalg.norm(positions[str(bead['name'])] - centre)))
    return (run_name(bead),
            "the polar head bead farthest from the tail-group centre of mass in the run's own detergent model")


def _water_selection():
    """The water group: `resname W` only. `SOLVENT_RESIDUES` also names ions, and an ion is not a water bead."""
    return f'resname {WATER_RESIDUE}'


#: A hair past the stated cutoff, so the KD-tree's candidate search never drops a pair that numpy would call a
#: contact. The tree's C distance and numpy's can disagree in the last bits at exactly the cutoff; the distance
#: filter below makes the decision, as `pdc_assessment` does for the micelle graph.
_CONTACT_SLACK = 1.0 + 1e-12


def periodic_contact_counts(first, second, box, cutoff_nm):
    """Pairs within `cutoff_nm` between two point sets, minimum image, for an orthorhombic box.

    `gmx mindist -on` is the reference definition -- one contact per bead pair -- but on a 20k-bead water group it
    spent 34 s and 18 s in the two water groups of a 199-frame sample. The same counts from a periodic KD-tree took
    about 2 s, and all four groups plus the pooled count matched `gmx mindist -on` on every frame of that sample.
    A triclinic box has no rectangular `boxsize`, so the caller keeps GROMACS for it.
    """
    first = np.asarray(first, dtype=float)
    second = np.asarray(second, dtype=float)
    box = np.asarray(box, dtype=float)
    if len(first) == 0 or len(second) == 0:
        return 0
    first = np.mod(first, box)
    second = np.mod(second, box)
    found = cKDTree(second, boxsize=box).query_ball_point(first, r=cutoff_nm * _CONTACT_SLACK)
    counts = np.fromiter((len(neighbours) for neighbours in found), dtype=int, count=len(found))
    if counts.sum() == 0:
        return 0
    row = np.repeat(np.arange(len(first)), counts)
    column = np.concatenate([np.asarray(neighbours, dtype=int) for neighbours in found])
    # The tree found the pair; numpy decides the cutoff on the minimum image, so a boundary pair is not counted
    # from the two points' raw separation.
    difference = first[row] - second[column]
    difference -= box * np.round(difference / box)
    return int(np.count_nonzero(np.einsum('ij,ij->i', difference, difference) <= cutoff_nm ** 2))


def _cell_nm(dimensions):
    """MDAnalysis' Å lengths and degree angles as an all-nm cell: only the lengths are scaled.

    Scaling the whole six-value `dimensions` array turns a 90 degree angle into 9, which reads as a triclinic box
    and sends the distance array a nonsense cell; that mistake produced 140 molecule contacts where the answer was 1.
    """
    cell = np.array(dimensions, dtype=float)
    cell[:3] /= 10.0
    return cell


def _nearest_protein_distance(points, protein, cell, orthorhombic):
    """Distance from each point to the nearest protein bead, minimum image, in nm.

    An orthorhombic cell uses a periodic KD-tree; a triclinic one falls back to MDAnalysis' own distance array,
    which is the pass the protein surface already uses for that cell.
    """
    points = np.asarray(points, dtype=float)
    protein = np.asarray(protein, dtype=float)
    if len(points) == 0 or len(protein) == 0:
        return np.full(len(points), np.inf)
    if orthorhombic:
        cell = np.asarray(cell, dtype=float)
        return cKDTree(np.mod(protein, cell[:3]), boxsize=cell[:3]).query(
            np.mod(points, cell[:3]), k=1)[0]
    from MDAnalysis.lib.distances import distance_array
    return distance_array(points, protein, box=cell).min(axis=1)


def molecule_contacts(groups, positions, protein, cell, cutoff_nm, *, centre_of_mass, orthorhombic=True):
    """How many molecules are in contact: their one representative point is within `cutoff_nm` of a protein bead.

    `groups` are per-molecule atom-index groups. With `centre_of_mass` the point is the group's centre of mass (a
    head group); otherwise the group is one bead (the edge-most tail bead) and its position is the point. Counting
    molecules rather than bead pairs keeps two groups of different bead count comparable: DDM has eight head beads
    and three tail beads, and a pair count would report the head group as busier before any chemistry entered.
    """
    if not groups:
        return 0
    coordinates = np.asarray(positions, dtype=float)
    if centre_of_mass:
        points = np.array([coordinates[group].mean(axis=0) for group in groups])
    else:
        points = np.array([coordinates[int(group[0])] for group in groups])
    distances = _nearest_protein_distance(points, protein, cell, orthorhombic)
    return int(np.count_nonzero(distances <= cutoff_nm))


#: The four contact groups the report states, in the order the panel reads them. `first`/`second` are the labels the
#: report and the panel use; the cutoff is a thresholds key, never a literal, because the payload can move it. The
#: two protein rows count detergents (one point per molecule, the same points the RDF rows sample); the water rows
#: stay bead-pair counts, because a W bead stands for several waters and the two sides are not one molecule each.
CONTACT_GROUPS = (
    ('protein', 'head', 'contact_nm', 'molecules',
     'detergents whose head-group centre of mass is within the cutoff of any protein bead, minimum image '
     '(one contact per molecule); not hydrogen bonds'),
    ('protein', 'tail', 'contact_nm', 'molecules',
     'detergents whose edge-most tail bead is within the cutoff of any protein bead, minimum image '
     '(one contact per molecule; the tail-group centre of mass when the run names no edge bead); '
     'not hydrogen bonds'),
    ('water', 'head', 'water_cutoff_nm', 'bead pairs',
     'W beads within the cutoff of a head bead, minimum image (one contact per bead pair); a bead '
     'coordination count, not an all-atom hydration number, and not hydrogen bonds'),
    ('water', 'tail', 'water_cutoff_nm', 'bead pairs',
     'W beads within the cutoff of a tail bead, minimum image (one contact per bead pair); a bead '
     'coordination count, not an all-atom hydration number, and not hydrogen bonds'),
)


# --------------------------------------------------------------------------------------------- the MDAnalysis pass

def _measure(work, structure, trajectory, criterion, contact_nm, water_cutoff_nm, *, edge_tail=None,
             protein_models=(), detergent_bead_types=None):
    """Aggregation, the gyration tensor, the water contacts, the protein surface and the bound detergent positions.

    The sample is opened through symlinks in a temporary directory: MDAnalysis writes its `*_offsets.npz` cache
    beside the file it is given, and every file this producer leaves in `work` is published as the attempt's output.
    The protein contacts are per-molecule counts in this one pass -- a detergent is in contact when its head-group
    centre of mass, or its edge-most tail bead, is within the cutoff of any protein bead -- and the water contacts
    are bead-pair counts from the same pass. The pooled protein–detergent count stays a bead-pair count for the v1
    contract and is measured here too when the box is orthorhombic; `gmx mindist` reads the sample again only for a
    triclinic box's pooled count.

    The new measurements join the same pass. The detergent coordinates are left as the clustered sample wrote them
    and the protein is translated, as one rigid body, to the image beside the micelle; the surface is then computed
    over the protein's and the detergent's beads with the protein's own bead types, and the head-group centres of
    mass are aligned to the first sampled frame on the protein backbone. Neither measurement re-reads the trajectory.
    """
    residue = criterion['detergent_residue']
    tails = set(_run_tail_names(work, criterion['tail_beads']))
    with tempfile.TemporaryDirectory(prefix='pdc-structure-reader-') as directory:
        linked_structure = Path(directory) / f'structure{structure.suffix or ".gro"}'
        linked_sample = Path(directory) / f'sample{trajectory.suffix or ".xtc"}'
        os.symlink((work / structure).resolve(), linked_structure)
        os.symlink((work / SAMPLE).resolve(), linked_sample)
        universe = mda.Universe(str(linked_structure), str(linked_sample))
        molecules, tail_groups, protein_residues, detergent_atoms = [], [], [], []
        head_groups, water_atoms = [], []
        water_present = False
        for group in universe.residues:
            name = str(group.resname).strip()
            indices = np.asarray(group.atoms.indices, dtype=int)
            if name == residue:
                molecules.append(indices)
                detergent_atoms.append(indices)
                tail_group = np.asarray([atom.index for atom in group.atoms
                                         if str(atom.name).strip() in tails], dtype=int)
                tail_groups.append(tail_group)
                head_group = np.setdiff1d(indices, tail_group, assume_unique=True)
                head_groups.append(head_group)
            elif name.upper() in SOLVENT_RESIDUES:
                if name.upper() == WATER_RESIDUE:
                    water_present = True
                    water_atoms.extend(indices.tolist())
                continue
            else:
                protein_residues.append(indices)
        if not molecules:
            raise ValueError(f'{trajectory.name} holds no {residue} beads, so the analysis has nothing to read')
        protein = (np.concatenate(protein_residues) if protein_residues else np.array([], dtype=int))
        if criterion['protein_present'] and len(protein) == 0:
            raise ValueError(f'the run records a protein but {trajectory.name} holds no non-solvent bead for it')
        cloud = np.concatenate(detergent_atoms)
        head_atoms = (np.concatenate(head_groups) if head_groups else np.array([], dtype=int))
        water_atoms = np.asarray(water_atoms, dtype=int)
        tail_atoms = np.concatenate(tail_groups) if tail_groups else np.array([], dtype=int)
        head_beads = int(len(head_atoms))
        molecule_starts = np.cumsum([0] + [len(group) for group in molecules])[:-1]
        # The two contact points, one per molecule: the head-group centre of mass, and the edge-most tail bead the
        # run's model names. A model that names no edge bead (or a tail bead the run's own tail list lacks) keeps
        # the tail group's centre of mass instead -- a stated fallback, not a guessed bead.
        atom_names = np.asarray([str(name).strip() for name in universe.atoms.names])
        tail_points = ([[int(index) for index in group if atom_names[index] == edge_tail]
                        for group in tail_groups] if edge_tail else [])
        tail_is_edge = bool(tail_points) and all(len(points) == 1 for points in tail_points)

        # --- the protein's bead model and the detergent's, for the surface; each is a state, never a guessed number.
        protein_names = [str(universe.atoms[int(index)].name).strip() for index in protein]
        chain_lengths = [len(model.get('atoms') or ()) for model in protein_models]
        protein_types = []
        surface_reason = None
        if not criterion['protein_present'] or len(protein) == 0:
            surface_reason = ('this run has no protein, so its surface and the detergent positions around it are '
                              'not defined')
        elif not protein_models:
            surface_reason = 'the run stages no protein topology, so its bead size classes cannot be read'
        elif sum(chain_lengths) != len(protein):
            surface_reason = ("the run's protein topology does not match the trajectory's protein beads "
                              f"({sum(chain_lengths)} topology beads, {len(protein)} structure beads)")
        else:
            topology_names = [str(name) for model in protein_models for name in (model.get('atoms') or ())]
            topology_types = [str(value) for model in protein_models for value in (model.get('types') or ())]
            if topology_names != protein_names:
                surface_reason = "the run's protein topology does not name the trajectory's protein beads in order"
            elif len(topology_types) != len(protein_names):
                surface_reason = "the run's protein topology states no bead types"
            else:
                protein_types = topology_types
        spatial_reason = surface_reason if not criterion['protein_present'] or len(protein) == 0 else None
        if spatial_reason is None and not head_groups:
            spatial_reason = ('the run names every detergent bead a tail, so no head-group centre of mass exists')

        protein_radii = protein_polar = None
        detergent_radii = None
        if surface_reason is None:
            try:
                protein_radii, protein_polar = protein_surface.radii_and_polarity(protein_types)
            except ValueError as error:
                surface_reason = str(error)
        detergent_types = []
        if surface_reason is None:
            missing = []
            for index in cloud:
                name = str(universe.atoms[int(index)].name).strip()
                bead_type = (detergent_bead_types or {}).get(name)
                if bead_type:
                    detergent_types.append(str(bead_type))
                elif name not in missing:
                    missing.append(name)
            if not detergent_bead_types:
                surface_reason = 'the run stages no detergent model, so the detergent beads have no radii'
            elif missing:
                surface_reason = ('the run stages no bead type for the detergent beads '
                                  f'{", ".join(sorted(missing)[:4])}, so the occluding surface is incomplete')
            else:
                try:
                    detergent_radii = np.asarray([protein_surface.radius_nm(bead_type)
                                                  for bead_type in detergent_types], dtype=float)
                except ValueError as error:
                    surface_reason = str(error)

        chain_groups = []
        if len(protein):
            if surface_reason is None:
                start = 0
                for length in chain_lengths:
                    chain_groups.append(np.arange(start, start + length))
                    start += length
            else:
                chain_groups = [np.arange(len(protein))]
        backbone = np.asarray([index for index, name in enumerate(protein_names) if name == 'BB'], dtype=int)
        if len(backbone) == 0:
            backbone = np.arange(len(protein))

        largest, counts, free, sizes, eigenvalues = [], [], [], [], []
        box_nm = None
        frames = 0
        orthorhombic = None
        water_contacts = None
        protein_contacts = None
        contact_times_ns = []
        surface_times_ns = []
        sasa_hydrophilic, sasa_hydrophobic = [], []
        head_distances, head_contacts, body_contacts, aligned_frames = [], [], [], []
        reference = None
        protein_reference = None
        for _step in universe.trajectory:
            frames += 1
            positions = universe.atoms.positions / 10.0
            cell = _cell_nm(universe.dimensions)
            box = cell[:3]
            if box_nm is None:
                box_nm = box
                # `cKDTree` has a rectangular `boxsize` only; a triclinic box keeps the GROMACS path for the water
                # contacts, which is why those are optional in this record. The protein rows count molecules, which
                # the distance array measures for either cell, and the pooled pair count keeps GROMACS there.
                orthorhombic = bool(np.allclose(cell[3:], 90.0))
                if orthorhombic and len(water_atoms):
                    water_contacts = {}
                    if len(head_atoms):
                        water_contacts[('water', 'head')] = []
                    if len(tail_atoms):
                        water_contacts[('water', 'tail')] = []
                    if not water_contacts:
                        water_contacts = None
                if criterion['protein_present'] and len(protein):
                    if orthorhombic:
                        protein_contacts = {('protein', 'detergent'): []}
                    else:
                        protein_contacts = {}
                    if len(head_atoms):
                        protein_contacts[('protein', 'head')] = []
                    if len(tail_atoms):
                        protein_contacts[('protein', 'tail')] = []
                    if not protein_contacts:
                        protein_contacts = None
            if water_contacts is not None:
                wrapped = np.mod(positions, box)
                if ('water', 'head') in water_contacts:
                    water_contacts[('water', 'head')].append(
                        periodic_contact_counts(wrapped[head_atoms], wrapped[water_atoms], box, water_cutoff_nm))
                if ('water', 'tail') in water_contacts:
                    water_contacts[('water', 'tail')].append(
                        periodic_contact_counts(wrapped[tail_atoms], wrapped[water_atoms], box, water_cutoff_nm))
            if protein_contacts is not None:
                if ('protein', 'head') in protein_contacts:
                    protein_contacts[('protein', 'head')].append(
                        molecule_contacts(head_groups, positions, positions[protein], cell, contact_nm,
                                          centre_of_mass=True, orthorhombic=orthorhombic))
                if ('protein', 'tail') in protein_contacts:
                    protein_contacts[('protein', 'tail')].append(
                        molecule_contacts(tail_points if tail_is_edge else tail_groups, positions,
                                          positions[protein], cell, contact_nm,
                                          centre_of_mass=not tail_is_edge, orthorhombic=orthorhombic))
                if ('protein', 'detergent') in protein_contacts:
                    wrapped = np.mod(positions, box)
                    protein_contacts[('protein', 'detergent')].append(
                    periodic_contact_counts(wrapped[protein], wrapped[cloud], box, contact_nm))
            if water_contacts is not None or protein_contacts is not None:
                contact_times_ns.append(round(float(_step.time) / 1000.0, 4))
            moved = unwrap(molecules, positions, box)
            if tails:
                detergents = [{'name': f'{residue}{index + 1}', 'tail': moved[group].tolist()}
                              for index, group in enumerate(tail_groups)]
                verdict = pdc_assessment.assess_micelle(
                    detergents, None, contact_nm=criterion['contact_nm'],
                    aggregation_number=criterion['aggregation_number'] or 1)
                largest.append(verdict['largest_cluster'])
                counts.append(len(verdict['cluster_sizes']))
                free.append(len(molecules) - verdict['largest_cluster'])
                sizes.extend(verdict['cluster_sizes'])
            eigenvalues.append(gyration_tensor(moved[cloud]))

            if surface_reason is not None and spatial_reason is not None:
                continue
            cell_nm = np.asarray(universe.dimensions, dtype=float).copy()
            cell_nm[:3] /= 10.0
            assembled = assemble_protein(chain_groups, positions[protein], positions[cloud].mean(axis=0),
                                         cell_nm, orthorhombic)
            protein_centre = assembled.mean(axis=0)
            if spatial_reason is None:
                head_positions = np.array([positions[group].mean(axis=0) for group in head_groups])
                vectors = min_image_vectors(head_positions - protein_centre, cell_nm, orthorhombic)
                head_distances.append(np.linalg.norm(vectors, axis=1))
                if orthorhombic:
                    tree = cKDTree(np.mod(assembled, cell_nm[:3]), boxsize=cell_nm[:3])
                    nearest = tree.query(np.mod(positions[cloud], cell_nm[:3]), k=1)[0]
                    body_contacts.append(np.minimum.reduceat(nearest, molecule_starts) <= contact_nm)
                    head_contacts.append(
                        tree.query(np.mod(head_positions, cell_nm[:3]), k=1)[0] <= contact_nm)
                else:
                    from MDAnalysis.lib.distances import distance_array
                    body = distance_array(positions[cloud], assembled, box=cell_nm)
                    body_contacts.append(np.minimum.reduceat(body.min(axis=1), molecule_starts) <= contact_nm)
                    head_contacts.append(
                        distance_array(head_positions, assembled, box=cell_nm).min(axis=1) <= contact_nm)
                fit = assembled[backbone]
                if reference is None:
                    reference = fit - protein_centre
                    protein_reference = assembled - protein_centre
                    rotation = np.eye(3)
                else:
                    rotation = protein_surface.kabsch(fit - protein_centre, reference)
                aligned_frames.append(vectors @ rotation)
            if surface_reason is None:
                cloud_positions = np.vstack([assembled, positions[cloud]])
                cloud_radii = np.concatenate([protein_radii, detergent_radii])
                areas = protein_surface.sasa_split(cloud_positions, cloud_radii, protein_polar, len(protein))
                sasa_hydrophilic.append(areas['hydrophilic'])
                sasa_hydrophobic.append(areas['hydrophobic'])
                surface_times_ns.append(round(float(_step.time) / 1000.0, 4))

    sasa = None
    if surface_reason is None and sasa_hydrophilic:
        sasa = {'hydrophilic': sasa_hydrophilic, 'hydrophobic': sasa_hydrophobic,
                'times_ns': surface_times_ns}
    spatial = None
    if spatial_reason is None and head_distances:
        distances = np.asarray(head_distances, dtype=float)
        contacts = np.asarray(body_contacts, dtype=bool)
        chosen, relaxed = protein_surface.select_bound(distances, contacts, count=2, minimum_share=0.5)
        aligned = np.asarray(aligned_frames, dtype=float)
        heads = np.asarray(head_contacts, dtype=bool)
        entries = []
        for index in chosen:
            bead_names = [str(universe.atoms[int(bead)].name).strip() for bead in head_groups[index]]
            entries.append({
                'name': f'{residue}{index + 1}',
                'head_beads': bead_names,
                'mean_distance_nm': round(float(distances[:, index].mean()), 4),
                'max_distance_nm': round(float(distances[:, index].max()), 4),
                'contact_share': round(float(contacts[:, index].mean()), 4),
                'head_contact_share': round(float(heads[:, index].mean()), 4),
                'distance_nm': [round(float(value), 4) for value in distances[:, index]],
                'positions_nm': [[round(float(value), 4) for value in row]
                                 for row in aligned[:, index, :]],
            })
        spatial = {
            'molecules': entries,
            'relaxed': bool(relaxed),
            'contact_nm': float(contact_nm),
            'definition': 'the head-group centre of mass, one point per sampled frame',
            'selection': ('the two detergent molecules with the lowest mean minimum-image distance from the '
                          'head-group centre of mass to the protein centre of mass, preferring molecules whose '
                          'body is within the contact distance of a protein bead in at least half the frames'),
            'alignment': ('Kabsch fit on the protein backbone (BB) beads to the first sampled frame; positions '
                          'relative to the protein centre of mass'),
        }
    return {'frames': frames, 'molecules': len(molecules), 'head_beads': head_beads,
            'protein_beads': int(len(protein)), 'water_present': water_present,
            'box_nm': [float(value) for value in box_nm] if box_nm is not None else [],
            'largest': largest, 'counts': counts, 'free': free, 'sizes': sizes, 'eigenvalues': eigenvalues,
            'water_contacts': water_contacts, 'protein_contacts': protein_contacts,
            'contact_times_ns': contact_times_ns,
            'sasa': sasa, 'spatial': spatial,
            'surface_reason': surface_reason, 'spatial_reason': spatial_reason,
            'protein_reference': protein_reference,
            'protein_chains': [np.asarray(group, dtype=int).tolist() for group in chain_groups]}


def write_sample(work, trajectory, structure, indices, name):
    """Write selected frames of `trajectory` to `work/name` with MDAnalysis random access."""
    trajectory, structure = Path(trajectory), Path(structure)
    with tempfile.TemporaryDirectory(prefix='pdc-sample-extract-') as directory:
        linked_structure = Path(directory) / f'structure{structure.suffix or ".gro"}'
        linked_trajectory = Path(directory) / f'trajectory{trajectory.suffix or ".xtc"}'
        os.symlink((Path(work) / structure).resolve(), linked_structure)
        os.symlink((Path(work) / trajectory).resolve(), linked_trajectory)
        universe = mda.Universe(str(linked_structure), str(linked_trajectory))
        with mda.Writer(str(Path(work) / name), universe.atoms.n_atoms) as writer:
            for index in indices:
                universe.trajectory[int(index)]
                writer.write(universe.atoms)


def _extract_samples(work, trajectory, structure, whole_indices, rdf_indices):
    """Write the whole-leg and final-window samples with MDAnalysis' XTC random access.

    XTC is sequential, so `gmx trjconv` reads and decodes every frame before the sampled ones; on the 2.3 GB 500 ns
    file that was 37.4 s for the whole sample and 9.1 s for the final window. MDAnalysis' XTCReader builds a frame
    offset cache once (beside the symlink in a temporary directory, never in the run tree) and then seeks straight to
    the selected frames; the same two samples took 3.0 s together.

    The frames are written exactly as the leg's trajectory holds them, so a molecule across a box face is still in
    two pieces here; `whole_steps` fixes that at sample size, and `cluster_steps` then puts the assembly in one image.
    """
    with tempfile.TemporaryDirectory(prefix='pdc-structure-extract-') as directory:
        linked_structure = Path(directory) / f'structure{structure.suffix or ".gro"}'
        linked_trajectory = Path(directory) / f'trajectory{trajectory.suffix or ".xtc"}'
        os.symlink((work / structure).resolve(), linked_structure)
        os.symlink((work / trajectory).resolve(), linked_trajectory)
        universe = mda.Universe(str(linked_structure), str(linked_trajectory))
        for name, indices in ((RAW_SAMPLE, whole_indices), (RDF_RAW, rdf_indices)):
            if not indices:
                continue
            with mda.Writer(str(work / name), universe.atoms.n_atoms) as writer:
                for index in indices:
                    universe.trajectory[int(index)]
                    writer.write(universe.atoms)


# ------------------------------------------------------------------------------------------------------- the figures

#: One colour per RDF row, in report order: protein→head, protein→tail.
RDF_COLOURS = ('#2455b0', '#c98a1f')
#: The RDF figure's smoothing window, in nm. The record's bins are 0.05 nm, so 0.25 nm is five bins: enough that the
#: main shell is one distinct hump rather than a run of noise, small enough that the marked peak stays within a bin or
#: two of the raw maximum. Display only -- the record's reported peaks remain the producer's own raw strongest shell.
RDF_SMOOTH_NM = 0.25
#: One colour per contact group within a figure: the head group then the tail group.
CONTACT_COLOURS = ('#2455b0', '#c98a1f')


def _figure(figsize=(10, 6)):
    """One Agg figure and its canvas. No pyplot: a producer's figure is never shown, only saved."""
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure

    figure = Figure(figsize=figsize, layout='constrained')
    FigureCanvasAgg(figure)
    return figure


def _note(figure, text):
    """A figure's own method footnote: the sample size and the cutoff belong on the picture, not only in the JSON.

    The band below the axes is reserved centrally rather than per figure, so the note never sits on a bottom
    x-axis label. The engine's rect is [left, bottom, width, height] in figure coordinates, so the height stops at
    the figure's top (1.0 - 0.055); a figure with no layout engine keeps the plain note.
    """
    engine = figure.get_layout_engine()
    if engine is not None:
        engine.set(rect=(0.0, 0.055, 1.0, 0.945))
    figure.text(0.01, 0.005, text, fontsize=7.5, color='#5a697d')


def _rdf_label(entry):
    first = entry.get('first_label', entry['first'])
    second = entry.get('second_label', entry['second'])
    return f'{first}→{second}' if entry.get('first') in ('protein', 'receptor') else f'{first}–{second}'


def smooth_curve(r_nm, g, window_nm=RDF_SMOOTH_NM):
    """The g(r) curve smoothed for display, on the same r grid.

    A Savitzky-Golay filter of polynomial order 2 over the odd number of bins nearest `window_nm`. A curve shorter
    than that window is returned unchanged: there is nothing to average over, and a handful of bins is not a shape.
    Display only -- the producer's recorded peaks are computed from the raw g, not from this.
    """
    r = np.asarray(r_nm, dtype=float)
    values = np.asarray(g, dtype=float)
    if values.size < 3 or r.size != values.size:
        return values
    spacing = float(np.median(np.diff(r)))
    if not math.isfinite(spacing) or spacing <= 0:
        return values
    window = max(3, int(round(window_nm / spacing)))
    if window % 2 == 0:
        window += 1
    if window > values.size:
        return values
    from scipy.signal import savgol_filter
    return savgol_filter(values, window, 2)


def smoothed_peak(r_nm, g):
    """The (r, g) of the smoothed curve's maximum, first bin on a tie; None for an empty curve."""
    r = np.asarray(r_nm, dtype=float)
    smoothed = smooth_curve(r, g)
    if r.size == 0 or smoothed.size == 0:
        return None
    index = int(np.argmax(smoothed))
    return float(r[index]), float(smoothed[index])


def rdf_peak_distance(rdf):
    """The signed distance from the first row's smoothed peak to the second's, or None without exactly two peaks."""
    peaks = [smoothed_peak(entry.get('r_nm') or [], entry.get('g') or []) for entry in rdf]
    if len(peaks) != 2 or any(peak is None for peak in peaks):
        return None
    return peaks[1][0] - peaks[0][0]


def contact_mean_gap(groups, first):
    """The absolute gap between the two means of a first selection, with the unit they state.

    None unless both rows of that selection report a mean: one row has no gap to draw. The unit comes from the rows
    and is None for a record that predates it; a caller with its own unit word (the figure's) uses that instead.
    """
    rows = [entry for entry in groups if entry.get('first') == first and entry.get('mean') is not None]
    if len(rows) != 2:
        return None
    unit = next((entry.get('unit') for entry in rows if entry.get('unit')), None)
    return abs(float(rows[1]['mean']) - float(rows[0]['mean'])), unit


def draw_rdf_figure(path, rdf, thresholds, frames, window=None):
    """The receptor's two g(r) curves, smoothed for reading: raw data light, smoothed line, peak marked and named.

    The two smoothed peaks are joined by one bar stating their distance, so the shell separation the eye is asked to
    compare is written on the picture rather than measured off the axis.
    """
    figure = _figure((10, 6))
    axis = figure.subplots()
    peaks = []
    for entry, colour in zip(rdf, RDF_COLOURS):
        axis.plot(entry['r_nm'], entry['g'], color=colour, linewidth=0.8, alpha=0.25)
        axis.plot(entry['r_nm'], smooth_curve(entry['r_nm'], entry['g']), color=colour, linewidth=1.6,
                  label=_rdf_label(entry))
        peak = smoothed_peak(entry['r_nm'], entry['g'])
        if peak is not None:
            peaks.append(peak)
            axis.plot([peak[0]], [peak[1]], 'o', color=colour, markersize=4)
            axis.annotate(f"{entry.get('second', '')} {peak[0]:.2f} nm", peak, textcoords='offset points',
                          xytext=(7, 6), fontsize=7.5, color=colour)
    axis.set(xlabel='r (nm)', ylabel='g(r)',
             title=f'Radial distribution · smoothed over {RDF_SMOOTH_NM:g} nm · peaks marked')
    if rdf:
        axis.legend(frameon=False)
    else:
        axis.text(.5, .5, 'not measured for this run', ha='center', va='center', transform=axis.transAxes)
    gap = rdf_peak_distance(rdf)
    if gap is not None:
        first, second = peaks
        low, high = axis.get_ylim()
        above = max(first[1], second[1]) + 0.10 * (high - low)
        axis.annotate('', xy=(second[0], above), xytext=(first[0], above),
                      arrowprops=dict(arrowstyle='<->', color='#20303f', lw=1.0))
        axis.text((first[0] + second[0]) / 2.0, above, f'Δr = {abs(gap):.2f} nm',
                  ha='center', va='bottom', fontsize=8, color='#20303f')
        axis.set_ylim(low, max(high, above + 0.10 * (high - low)))
    axis.grid(alpha=.18)
    where = (f' · final {window["window_ns"]:g} ns' if window else '')
    _note(figure, f'{frames} sampled frames{where} · bin {thresholds["rdf_bin_nm"]:g} nm · '
                  f'r_max {thresholds["rdf_rmax_nm"]:g} nm · gmx rdf -norm rdf · peaks on the smoothed curves')
    figure.savefig(path, dpi=150)


def draw_contact_figure(path, groups, first, title, frames, unit='bead pairs'):
    """One contact figure: the per-frame counts of the two groups whose first selection is `first`.

    Each group's mean is drawn as a dashed line in its colour, and where both groups have a series and a mean their
    distance is written as one bar between them -- the same two numbers the legend states, read as a gap.
    """
    figure = _figure((10, 6))
    axis = figure.subplots()
    drawn = []
    for entry, colour in zip([entry for entry in groups if entry['first'] == first], CONTACT_COLOURS):
        series = entry.get('series')
        if not series:
            continue
        mean, sem = entry.get('mean'), entry.get('sem')
        label = f'{entry["first"]}–{entry["second"]}'
        if mean is not None:
            label += f' · mean {mean:.1f}' + (f' ± {sem:.1f}' if sem is not None else '')
            axis.axhline(mean, color=colour, linestyle='--', linewidth=1.0)
        axis.plot(series['time_ns'], series['contacts'], color=colour, linewidth=1.0, label=label)
        drawn.append(entry)
    cutoff = next((entry['cutoff_nm'] for entry in groups if entry['first'] == first), None)
    ylabel = 'detergents in contact' if unit == 'molecules' else f'contacts ({unit})'
    if drawn:
        axis.set(xlabel='time (ns)', ylabel=ylabel, title=f'{title} · cutoff {cutoff:g} nm')
        axis.legend(frameon=False)
        gap = contact_mean_gap(groups, first)
        if gap is not None and len(drawn) == 2:
            distance, stated = gap
            low, high = axis.get_ylim()
            x0, x1 = axis.get_xlim()
            bar_x = x0 + 0.94 * (x1 - x0)
            means = [entry['mean'] for entry in drawn]
            axis.annotate('', xy=(bar_x, means[1]), xytext=(bar_x, means[0]),
                          arrowprops=dict(arrowstyle='<->', color='#20303f', lw=1.0))
            axis.text(bar_x, max(means) + 0.02 * (high - low), f'Δ = {distance:.1f} {stated or unit}',
                      ha='right', va='bottom', fontsize=8, color='#20303f')
            axis.set_ylim(low, max(high, max(means) + 0.08 * (high - low)))
    else:
        axis.text(.5, .5, 'not measured for this run', ha='center', va='center', transform=axis.transAxes)
        axis.set(title=title)
    axis.grid(alpha=.18)
    per = 'one contact per molecule' if unit == 'molecules' else 'one contact per bead pair'
    _note(figure, f'{frames} sampled frames · minimum image, {per} · not hydrogen bonds')
    figure.savefig(path, dpi=150)


def draw_shape_figure(path, shape, frames):
    """Rg, asphericity and relative shape anisotropy over the sampled frames."""
    figure = _figure((10, 6))
    axes = figure.subplots(3, 1)
    panels = (('rg', 'series', 'rg_nm', 'Radius of gyration', 'Rg (nm)'),
              ('asphericity_nm2', 'series', 'values', 'Asphericity', 'nm²'),
              ('relative_shape_anisotropy', 'series', 'values', 'Relative shape anisotropy', 'κ²'))
    for axis, (key, series_key, values_key, title, ylabel) in zip(axes, panels):
        block = shape.get(key) or {}
        series = block.get(series_key) or {}
        times, values = series.get('time_ns'), series.get(values_key)
        if times and values:
            axis.plot(times, values, color='#2455b0', linewidth=1.0)
            axis.set(title=f'{title} · mean {block.get("mean", 0.0):g}', xlabel='time (ns)', ylabel=ylabel)
        else:
            axis.text(.5, .5, 'not measured for this run', ha='center', va='center', transform=axis.transAxes)
            axis.set(title=title, ylabel=ylabel)
        axis.grid(alpha=.18)
    _note(figure, f'{frames} sampled frames · Rg from gmx gyrate (mass-weighted); the shape numbers are the '
                  "producer's own unweighted gyration tensor")
    figure.savefig(path, dpi=150)


def draw_aggregation_figure(path, aggregation, frames):
    """Largest cluster and free detergents per sampled frame."""
    figure = _figure((10, 6))
    axis = figure.subplots()
    series = (aggregation or {}).get('series') or {}
    if series.get('time_ns') and series.get('largest'):
        axis.plot(series['time_ns'], series['largest'], color='#2455b0', linewidth=1.0, label='largest cluster')
        axis.plot(series['time_ns'], series['free'], color='#c98a1f', linewidth=1.0, label='free detergents')
        axis.set(xlabel='time (ns)', ylabel='molecules',
                 title='Aggregation · ' + (f'largest mean {aggregation["largest_mean"]:g}, '
                                           f'free mean {aggregation["free_mean"]:g}'))
        axis.legend(frameon=False)
    else:
        axis.text(.5, .5, 'not measured: the run records no tail beads', ha='center', va='center',
                  transform=axis.transAxes)
        axis.set(title='Aggregation')
    axis.grid(alpha=.18)
    _note(figure, f'{frames} sampled frames · the run\'s own micelle criterion (tail beads within the run\'s '
                  'contact distance, largest connected cluster)')
    figure.savefig(path, dpi=150)


#: The SASA curves: key, legend label, colour. Hydrophilic blue, hydrophobic amber, total near-black.
SASA_COLOURS = (('hydrophilic', 'Hydrophilic', '#2f6fd0'),
                ('hydrophobic', 'Hydrophobic', '#c98a1f'),
                ('total', 'Total', '#26313d'))
#: One colour per spatial panel, in the record's molecule order.
SPATIAL_COLOURS = ('#2455b0', '#c98a1f')
#: A backbone segment longer than this is a chain break, not a bond, and is not drawn as one.
BACKBONE_JUMP_NM = 1.2
#: The 3D camera: `zoom` enlarges the scene inside its axes without changing any marker, and `span` is half the
#: axis width as a fraction of the widest span in the scene (the protein plus both point clouds).
SPATIAL_ZOOM = 2.0
SPATIAL_SPAN = 0.55


def draw_sasa_figure(path, sasa, frames):
    """Population curves of the protein's hydrophilic, hydrophobic and total SASA over the sampled frames."""
    from scipy.stats import gaussian_kde

    figure = _figure((10, 6))
    axis = figure.subplots()
    plotted = False
    for key, label, colour in SASA_COLOURS:
        block = (sasa or {}).get(key) or {}
        values = np.asarray((block.get('series') or {}).get('values_nm2') or [], dtype=float)
        if len(values) == 0:
            continue
        plotted = True
        mean = float(values.mean())
        spread = float(np.ptp(values))
        if len(values) > 1 and spread > 0.0:
            density = gaussian_kde(values)
            grid = np.linspace(values.min() - 0.2 * spread, values.max() + 0.2 * spread, 240)
            curve = density(grid)
            axis.plot(grid, curve, color=colour, linewidth=2.0, label=f'{label} · mean {mean:.1f} nm²')
            axis.fill_between(grid, 0.0, curve, color=colour, alpha=0.12)
        else:
            # One frame, or a constant series: a curve would be invented, so the value is drawn as the line it is.
            axis.axvline(mean, color=colour, linewidth=2.0, label=f'{label} · mean {mean:.1f} nm²')
        axis.axvline(mean, color=colour, linewidth=1.0, linestyle=':')
    if plotted:
        axis.set(xlabel='SASA (nm²)', ylabel='Population',
                 title='Protein SASA · hydrophilic, hydrophobic and total')
        axis.legend(frameon=False)
    else:
        axis.text(.5, .5, 'not measured: the run records no bead types for a surface', ha='center', va='center',
                  transform=axis.transAxes)
        axis.set(title='Protein SASA')
    axis.grid(alpha=.18)
    _note(figure, f'{frames} sampled frames · CG beads, Shrake–Rupley, probe {protein_surface.PROBE_NM:g} nm · '
                  'detergent beads occlude the protein · water and ions do not')
    figure.savefig(path, dpi=150)


def _plot_backbone(axis, chain_positions):
    """One chain's backbone as its own segments, broken where a jump is a chain gap rather than a bond."""
    block = np.asarray(chain_positions, dtype=float)
    if len(block) < 2:
        if len(block):
            axis.scatter(block[:, 0], block[:, 1], block[:, 2], s=6, color='#8e99a5', depthshade=False)
        return
    steps = np.linalg.norm(np.diff(block, axis=0), axis=1)
    start = 0
    for index, step in enumerate(steps):
        if step <= BACKBONE_JUMP_NM:
            continue
        if index > start:
            segment = block[start:index + 1]
            axis.plot(segment[:, 0], segment[:, 1], segment[:, 2], color='#8e99a5', linewidth=2.3, alpha=0.95)
        start = index + 1
    segment = block[start:]
    if len(segment) >= 2:
        axis.plot(segment[:, 0], segment[:, 1], segment[:, 2], color='#8e99a5', linewidth=2.3, alpha=0.95)


def draw_spatial_figure(path, spatial, protein_reference, protein_chains, frames):
    """Two representative detergents' head-group positions in the protein frame, one panel each."""
    figure = _figure((10, 6))
    molecules = list((spatial or {}).get('molecules') or [])
    if not molecules or protein_reference is None:
        axis = figure.subplots()
        axis.text(.5, .5, 'not measured: the run has no protein or no detergent head-group centre of mass',
                  ha='center', va='center', transform=axis.transAxes)
        axis.set_axis_off()
        _note(figure, f'{frames} sampled frames')
        figure.savefig(path, dpi=150)
        return
    protein = np.asarray(protein_reference, dtype=float)
    clouds = [np.asarray(molecule.get('positions_nm') or [], dtype=float) for molecule in molecules]
    limits = np.vstack([protein] + clouds)
    centre = limits.mean(axis=0)
    span = float(np.ptp(limits, axis=0).max()) * SPATIAL_SPAN or 1.0
    for index, (molecule, cloud, colour) in enumerate(zip(molecules, clouds, SPATIAL_COLOURS)):
        axis = figure.add_subplot(1, 2, index + 1, projection='3d')
        for chain in protein_chains or [np.arange(len(protein))]:
            _plot_backbone(axis, protein[np.asarray(chain, dtype=int)])
        axis.scatter(protein[:, 0], protein[:, 1], protein[:, 2], s=5, color='#c7ced6', alpha=0.35,
                     depthshade=False)
        if len(cloud):
            axis.scatter(cloud[:, 0], cloud[:, 1], cloud[:, 2], s=9, color=colour, alpha=0.5,
                         depthshade=False)
        axis.set_xlim(centre[0] - span, centre[0] + span)
        axis.set_ylim(centre[1] - span, centre[1] + span)
        axis.set_zlim(centre[2] - span, centre[2] + span)
        axis.set_box_aspect((1, 1, 1), zoom=SPATIAL_ZOOM)
        axis.view_init(elev=18, azim=-60)
        axis.set_axis_off()
        axis.set_title(f"{molecule.get('name', 'detergent')} head COM · mean "
                       f"{molecule.get('mean_distance_nm', 0.0):.2f} nm\nin contact "
                       f"{molecule.get('contact_share', 0.0):.0%} of frames", fontsize=9.5)
    figure.suptitle('Two representative detergents · head-group centre of mass in the protein frame', fontsize=12)
    _note(figure, f'{frames} sampled frames · one point per frame · protein-aligned on backbone beads to frame 0 · '
                  'grey: protein backbone and beads · selection: lowest mean distance to the protein COM')
    figure.savefig(path, dpi=150)


def write_figures(work, *, rdf, contact_groups, shape, aggregation, thresholds, frames,
                  rdf_frames=None, rdf_window=None, sasa=None, spatial=None,
                  protein_reference=None, protein_chains=None):
    """Write the seven per-metric PNGs and return their names, in the report's order."""
    work = Path(work)
    draw_rdf_figure(work / FIGURES[0], rdf, thresholds, rdf_frames if rdf_frames is not None else frames,
                    rdf_window)
    draw_contact_figure(work / FIGURES[1], contact_groups, 'protein', 'Protein–detergent contacts', frames,
                        unit='molecules')
    draw_contact_figure(work / FIGURES[2], contact_groups, 'water', 'Water-bead contacts', frames,
                        unit='bead pairs')
    draw_shape_figure(work / FIGURES[3], shape, frames)
    draw_aggregation_figure(work / FIGURES[4], aggregation, frames)
    draw_sasa_figure(work / FIGURES[5], sasa, frames)
    draw_spatial_figure(work / FIGURES[6], spatial, protein_reference, protein_chains, frames)
    return list(FIGURES)


# ----------------------------------------------------------------------------------------------------------- the report

def build_report(*, leg, sampling, thresholds, micelle, shape, aggregation, rdf, contacts, figures, commands,
                 caveats, protein_present, rdf_groups=None, sasa=None, spatial=None):
    """The §3.4 v3 record, with its method paragraph and the two flags every report carries.

    Every v1 key is retained. The v2 additions are `thresholds` (the effective values the measurements used), the
    protein→tail RDF entry, `contacts.groups` and `figures`; v3 adds the protein surface (`sasa`) and the two
    representative detergent positions (`spatial`). A reader that ignores them still reads every number it read
    before; a key that is absent is not measured, never a zero.
    """
    return {
        'kind': 'pdc-structure',
        'schema_version': 3,
        'leg': leg,
        'sampling': sampling,
        'thresholds': thresholds,
        'micelle': micelle,
        'shape_nm': shape,
        'aggregation': aggregation,
        'rdf': rdf,
        'rdf_groups': rdf_groups or {},
        'contacts': contacts,
        'sasa': sasa,
        'spatial': spatial,
        'figures': list(figures),
        'commands': commands,
        'method': ("one production leg, read from the leg's own run.xtc: MDAnalysis' XTC random-access reader "
                   'wrote a whole-leg sample for the shape, contacts and aggregation numbers, and a second '
                   'final-window sample for the radial distributions, and the protein contacts and the water bead '
                   'counts; both samples were made whole with gmx trjconv -pbc mol -center at sample size, so the '
                   "leg's derived whole.xtc is never read. gmx gyrate (Rg), the gyration "
                   'tensor and the aggregation numbers read the whole-leg file, gmx rdf reads the final-window file. '
                   'The two '
                   "protein RDF rows use the receptor's centre of mass as one reference point and report the "
                   'strongest shell; the head row samples the terminal polar head bead (or the head-group '
                   'centre of mass when the model names none) and the tail row the edge-most tail bead. '
                   'The two protein contact rows count detergents, one point per molecule: a detergent is in '
                   'contact when its head-group centre of mass (head row) or its edge-most tail bead (tail row) is '
                   'within the cutoff of any protein bead. The water rows are bead-pair counts from the same '
                   'periodic KD-tree pass, with gmx mindist as the fallback for a triclinic box; the pooled '
                   'protein–detergent count stays a bead-pair count. The '
                   "micelle membership is the run's own criterion (pdc_assessment.assess_micelle: tail beads "
                   'within the contact distance, largest connected cluster); the gyration tensor and its shape '
                   "numbers are the producer's own (numpy eigvalsh: b = λ1 - (λ2 + λ3)/2, "
                   'κ² = (3/2)(Σλ²/(Σλ)² - 1/3)); the water groups count Martini W beads, not waters'),
        'caveats': list(caveats),
        'scientifically_validated': False,
        'protein_present': bool(protein_present),
    }


def rdf_pairs(criterion, head_present, edge_tail=None, edge_head=None):
    """The RDF pairs this report states, in report order, as `(first, second, reference, selection)`.

    Protein→head and protein→tail use the receptor's **center of mass** as one reference point, the literature-style
    measurement of detergent organization around the receptor. The head is the single terminal polar head bead the
    model names (`edge_head`), else the per-molecule centre of mass of the head beads; the tail is the single
    edge-most tail bead when the model identifies one (`edge_tail`), else the whole recorded tail group. The
    detergent–detergent curves (head–head, tail–tail) are not reported.
    """
    residue, tails = criterion['detergent_residue'], criterion.get('run_tail_beads', criterion['tail_beads'])
    head = _head_point_selection(residue, tails, edge_head)
    tail = _tail_edge_selection(residue, edge_tail) if edge_tail else _tail_selection(residue, tails)
    receptor = f'com of {_protein_selection(residue)} pbc'
    pairs = []
    if criterion['protein_present']:
        if head_present:
            pairs.append(('protein', 'head', receptor, head))
        if tails:
            pairs.append(('protein', 'tail', receptor, tail))
    return pairs


def _rdf_entries(work, gmx, commands, structure, criterion, thresholds, head_present, sample=SAMPLE,
                 edge_tail=None, edge_head=None):
    """The radial distributions this report states: the receptor's centre to the terminal head bead and the edge tail.

    Both rows report the **strongest shell** (`strongest_peak`): a receptor-centre RDF can have a small depletion
    bump below bulk at short range, which a "first peak" would report instead of the detergent shell.
    """
    entries = []
    tail_label = f'tail ({edge_tail})' if edge_tail else 'tail'
    head_label = f'head ({edge_head})' if edge_head else 'head COM'
    plans = []
    for first, second, reference, selection in rdf_pairs(criterion, head_present, edge_tail, edge_head):
        name = f'rdf-{first}-{second}.xvg'
        arguments = ['rdf', '-s', _work_name(work, structure), '-f', sample,
                     '-ref', reference, '-sel', selection,
                     '-bin', f'{thresholds["rdf_bin_nm"]:g}', '-rmax', f'{thresholds["rdf_rmax_nm"]:g}',
                     '-norm', 'rdf', '-o', name]
        plans.append((first, second, name, arguments))
        commands.append({'step': f'gmx rdf ({first}–{second})', 'argv': ['gmx', *arguments]})
    progress.report(f'pdc-structure: gmx rdf ({len(plans)} pairs, concurrent)')
    with ThreadPoolExecutor(max_workers=max(1, len(plans))) as pool:
        list(pool.map(lambda plan: _gmx(gmx, plan[3], work), plans))
    for first, second, name, _arguments in plans:
        r_nm, columns = parse_xvg(work / name)
        if not columns:
            raise RuntimeError(f'gmx rdf wrote no dataset for {first}–{second}')
        legend = next(iter(columns))
        g = columns[legend]
        peak_r, peak_g = strongest_peak(r_nm, g)
        first_label = 'receptor COM'
        second_label = head_label if second == 'head' else tail_label
        entries.append({'tool': 'gmx rdf', 'first': first, 'second': second,
                        'first_label': first_label, 'second_label': second_label,
                        'reference': 'com',
                        'peak_kind': 'strongest_shell',
                        'r_nm': [round(value, 4) for value in r_nm],
                        'g': [round(value, 6) for value in g],
                        'norm': 'rdf',
                        'normalization': 'gmx rdf -norm rdf (bulk density per selection)',
                        'bin_width_nm': thresholds['rdf_bin_nm'], 'r_max_nm': thresholds['rdf_rmax_nm'],
                        'first_peak_nm': peak_r, 'first_peak_g': peak_g})
    return entries


def _contact_reading(path, cutoff_nm, first, second, definition):
    """One `gmx mindist -on` XVG as the report's group entry: mean, SEM and the per-frame series."""
    times_ps, columns = parse_xvg(path)
    if not columns:
        raise RuntimeError(f'gmx mindist wrote no contact column for {first}–{second}')
    values = columns[next(iter(columns))]
    summary = block_summary(values)
    return {'first': first, 'second': second, 'cutoff_nm': float(cutoff_nm),
            'mean': round(summary['mean'], 3), 'sem': round(summary['stderr'], 3),
            'series': {'time_ns': [round(value / 1000.0, 4) for value in times_ps],
                       'contacts': [round(value, 3) for value in values]},
            'definition': definition}


def contact_group_plan(criterion, head_present, water_present):
    """The four reported groups, each with the selections it reads and whether this run can measure it.

    A group the run cannot measure stays in the list with null numbers, so the panel's four rows never change shape:
    no protein means no protein–detergent interface, no tail beads means no tail group, and no `W` bead means no
    water group. A zero would claim a measurement this run never made.
    """
    residue, tails = criterion['detergent_residue'], criterion.get('run_tail_beads', criterion['tail_beads'])
    head = _head_selection(residue, tails)
    tail = _tail_selection(residue, tails)
    plan = []
    for first, second, cutoff_key, unit, definition in CONTACT_GROUPS:
        first_selection = _protein_selection(residue) if first == 'protein' else _water_selection()
        second_selection = head if second == 'head' else tail
        available = (water_present if first == 'water' else criterion['protein_present']) \
            and (head_present if second == 'head' else bool(tails))
        plan.append({'first': first, 'second': second, 'cutoff_key': cutoff_key, 'unit': unit,
                     'first_selection': first_selection, 'second_selection': second_selection,
                     'available': available, 'definition': definition})
    return plan


def _contact_groups(work, gmx, commands, structure, plan, thresholds, *, protein_series=None,
                    protein_times=None, water_series=None, water_times=None):
    """The four contact rows, per frame.

    The two protein rows are molecule counts the producer's MDAnalysis pass measured (head-group centre of mass and
    edge-most tail bead; `molecules`), and they have no GROMACS fallback: `gmx mindist -on` counts bead pairs, which
    is not the number those rows report. The water rows are bead-pair counts from the same pass when the box is
    orthorhombic, and a triclinic box, or a sample this pass did not measure, keeps `gmx mindist -on` for them (one
    group pair at a time, `-ng 1`). A group a run cannot measure is reported with null numbers rather than dropped,
    so the panel's four rows are stable.
    """
    available = [group for group in plan if group['available']]
    measured = {}
    from_sample, from_gmx = [], []
    for group in available:
        key = (group['first'], group['second'])
        series = protein_series if group['first'] == 'protein' else water_series
        times = protein_times if group['first'] == 'protein' else water_times
        if series is not None and key in series and times is not None and len(times) == len(series[key]):
            from_sample.append(group)
        elif group['first'] == 'protein':
            continue  # a molecule count has no `gmx mindist` form; the row stays unmeasured
        else:
            from_gmx.append(group)
    for group in from_sample:
        key = (group['first'], group['second'])
        cutoff = thresholds[group['cutoff_key']]
        series = protein_series if group['first'] == 'protein' else water_series
        times = protein_times if group['first'] == 'protein' else water_times
        summary = block_summary(series[key])
        measured[key] = {'first': group['first'], 'second': group['second'], 'cutoff_nm': float(cutoff),
                         'tool': ('producer periodic KD-tree (one point per molecule)' if group['first'] == 'protein'
                                  else 'producer periodic KD-tree (same pair definition as gmx mindist -on)'),
                         'unit': group['unit'],
                         'mean': round(summary['mean'], 3), 'sem': round(summary['stderr'], 3),
                         'series': {'time_ns': [round(float(value), 4) for value in times],
                                    'contacts': [round(float(value), 3) for value in series[key]]},
                         'definition': group['definition']}
    if from_gmx:
        selections = []
        for group in from_gmx:
            for key in ('first_selection', 'second_selection'):
                if group[key] not in selections:
                    selections.append(group[key])
        _invoke(gmx, commands, 'gmx select (contact group selections)',
                ['select', '-s', _work_name(work, structure), '-select', *selections,
                 '-on', 'contact-groups.ndx'], work)
        for group in from_gmx:
            cutoff = thresholds[group['cutoff_key']]
            name = f'contacts-{group["first"]}-{group["second"]}.xvg'
            (work / MINDIST_DISTANCE).unlink(missing_ok=True)
            (work / MINDIST_DISTRIBUTION).unlink(missing_ok=True)
            arguments = ['mindist', '-s', _work_name(work, structure), '-f', SAMPLE, '-n', 'contact-groups.ndx',
                         '-ng', '1', '-d', f'{cutoff:g}', '-on', name,
                         '-od', MINDIST_DISTRIBUTION, '-o', MINDIST_DISTANCE]
            progress.report(f'pdc-structure: gmx mindist ({group["first"]}–{group["second"]})')
            _invoke(gmx, commands, f'gmx mindist ({group["first"]}–{group["second"]})', arguments, work,
                    stdin=f'{selections.index(group["first_selection"])}\n'
                          f'{selections.index(group["second_selection"])}\n')
            (work / MINDIST_DISTANCE).unlink(missing_ok=True)
            (work / MINDIST_DISTRIBUTION).unlink(missing_ok=True)
            entry = _contact_reading(work / name, cutoff, group['first'], group['second'], group['definition'])
            entry['tool'] = 'gmx mindist -on'
            entry['unit'] = group['unit']
            measured[(group['first'], group['second'])] = entry
    return [measured.get((group['first'], group['second']))
            or {'first': group['first'], 'second': group['second'],
                'cutoff_nm': thresholds[group['cutoff_key']], 'tool': None,
                'unit': group['unit'], 'mean': None, 'sem': None, 'series': None,
                'definition': group['definition']}
            for group in plan]


def _contacts(work, gmx, commands, structure, residue, cutoff_nm, *, protein_series=None,
              protein_times=None):
    """The pooled protein–detergent contacts the v1 record and the Run view read, per frame.

    The new groups split this interface into head and tail; this object stays because it is the v1 contract and the
    Run view's one contact number, and because it is measured on the same sample with the same cutoff. When the
    producer's KD-tree pass measured the pooled `protein`/`detergent` pair, that series is used instead of a second
    `gmx mindist` read.
    """
    if (protein_series is not None and ('protein', 'detergent') in protein_series and protein_times is not None
            and len(protein_times) == len(protein_series[('protein', 'detergent')])):
        values = protein_series[('protein', 'detergent')]
        summary = block_summary(values)
        return {'definition': 'protein bead–detergent bead pairs within the cutoff, minimum image '
                              '(one contact per bead pair); not hydrogen bonds',
                'tool': 'producer periodic KD-tree (same pair definition as gmx mindist -on)',
                'cutoff_nm': float(cutoff_nm), 'group': False,
                'mean': round(summary['mean'], 3), 'sem': round(summary['stderr'], 3),
                'series': {'time_ns': [round(float(value), 4) for value in protein_times],
                           'contacts': [round(float(value), 3) for value in values]}}
    _invoke(gmx, commands, 'gmx select (index groups)',
            ['select', '-s', _work_name(work, structure), '-select', _protein_selection(residue),
             _detergent_selection(residue), '-on', 'contacts.ndx'], work)
    (work / MINDIST_DISTANCE).unlink(missing_ok=True)
    (work / MINDIST_DISTRIBUTION).unlink(missing_ok=True)
    arguments = ['mindist', '-s', _work_name(work, structure), '-f', SAMPLE, '-n', 'contacts.ndx', '-ng', '1',
                 '-d', f'{cutoff_nm:g}', '-on', 'numcont.xvg',
                 '-od', MINDIST_DISTRIBUTION, '-o', MINDIST_DISTANCE]
    progress.report('pdc-structure: gmx mindist (contacts)')
    _invoke(gmx, commands, 'gmx mindist (contacts)', arguments, work, stdin='0\n1\n')
    (work / MINDIST_DISTANCE).unlink(missing_ok=True)
    (work / MINDIST_DISTRIBUTION).unlink(missing_ok=True)
    entry = _contact_reading(work / 'numcont.xvg', cutoff_nm, 'protein', 'detergent',
                             'protein bead–detergent bead pairs within the cutoff, minimum image '
                             '(gmx mindist -on, one contact per bead pair); not hydrogen bonds')
    return {'definition': entry['definition'], 'tool': 'gmx mindist -on',
            'cutoff_nm': entry['cutoff_nm'], 'group': False,
            'mean': entry['mean'], 'sem': entry['sem'], 'series': entry['series']}


# ----------------------------------------------------------------------------------------------------------- the run

def run(work, payload=None):
    """Sample the run's production leg once and write `pdc-structure.json` and its five per-metric PNGs."""
    if mda is None:
        raise RuntimeError('MDAnalysis is required for the aggregation pass of pdc-structure')
    work = Path(work)
    trajectory, structure = _leg(work)
    manifest = _manifest(work)
    criterion = _criterion(manifest, _staged_assessment(work))
    criterion['run_tail_beads'] = _run_tail_names(work, criterion['tail_beads'])
    edge_tail, edge_source, head_beads = edge_tail_bead(work, criterion['tail_beads'])
    edge_head, head_source = terminal_head_bead(work, criterion['tail_beads'])
    run_input = _run_input(work, trajectory)
    source = run_input or structure
    header = trajectory_header.read(structure, trajectory)
    if not header or not header.get('frames'):
        raise ValueError(f'{trajectory.name} states no readable frame count, so it cannot be sampled')
    _, stride = sample_arguments(header['frames'], header['first_ns'], header['dt_ps'])
    gmx = tools.tool_path('gmx')
    if not gmx:
        raise FileNotFoundError('GROMACS is not available')

    commands = []
    rdf_info = rdf_window(header.get('first_ns'), header.get('time_ns'), header.get('dt_ps'))
    whole_indices = range(0, header['frames'], stride)
    rdf_indices = []
    if rdf_info is not None:
        first_ns = header.get('first_ns') or 0.0
        start_index = int(round((rdf_info['start_ns'] - first_ns) * 1000.0 / header['dt_ps']))
        rdf_indices = range(start_index, start_index + rdf_info['frames_in_window'], rdf_info['stride'])
    commands.append({'step': 'extract sample', 'argv': ['MDAnalysis', 'XTCReader random access'],
                     'frames': len(whole_indices), 'stride': stride})
    if rdf_info is not None:
        commands.append({'step': 'extract RDF sample', 'argv': ['MDAnalysis', 'XTCReader random access'],
                         'frames': len(rdf_indices), 'stride': rdf_info['stride']})
    progress.report('pdc-structure: extracting the whole-leg and final-window samples' if rdf_info
                    else f'pdc-structure: extracting one sample of at most {MAX_FRAMES} frames')
    _extract_samples(work, trajectory, structure, whole_indices, rdf_indices)
    whole_arguments, whole_stdin = whole_steps(_work_name(work, source))
    progress.report('pdc-structure: making the samples whole')
    for step, arguments in zip(('gmx trjconv -pbc mol -center (whole-leg sample)',
                               'gmx trjconv -pbc mol -center (final-window sample)'), whole_arguments):
        # The final-window sample exists only when the leg is long enough to have one.
        if (work / arguments[4]).is_file():
            _invoke(gmx, commands, step, arguments, work, stdin=whole_stdin, timeout=EXTRACT_TIMEOUT_S)
    rdf_sample = SAMPLE
    if rdf_info is not None:
        rdf_header = trajectory_header.read(structure, work / RDF_SAMPLE)
        rdf_info['frames_sampled'] = rdf_header.get('frames') if rdf_header else None
        rdf_info['extracted_trajectory'] = RDF_SAMPLE
        rdf_sample = RDF_SAMPLE

    select_steps, cluster_arguments, cluster_stdin = cluster_steps(_work_name(work, source),
                                                                   criterion['detergent_residue'])
    for step in select_steps:
        _invoke(gmx, commands, 'gmx select (cluster groups)', step, work)
    progress.report('pdc-structure: clustering the sample on the detergent')
    _invoke(gmx, commands, 'gmx trjconv -pbc cluster', cluster_arguments, work, stdin=cluster_stdin,
            timeout=EXTRACT_TIMEOUT_S)
    for name in (RAW_SAMPLE, WHOLE_SAMPLE, RDF_RAW):
        (work / name).unlink(missing_ok=True)

    thresholds = resolve_thresholds(payload, criterion['contact_nm'])
    measured = _measure(work, structure, trajectory, criterion, thresholds['contact_nm'],
                        thresholds['water_cutoff_nm'], edge_tail=edge_tail,
                        protein_models=_staged_protein_models(work),
                        detergent_bead_types=_staged_detergent_bead_types(work))
    box_nm = measured['box_nm']
    box_half = min(box_nm) / 2.0 if len(box_nm) == 3 and min(box_nm) > 0 else None
    requested_rmax_nm = thresholds['rdf_rmax_nm']
    thresholds['rdf_rmax_nm'] = effective_rmax(requested_rmax_nm, box_nm)

    progress.report('pdc-structure: gmx gyrate (Rg)')
    _invoke(gmx, commands, 'gmx gyrate (Rg)',
            ['gyrate', '-s', _work_name(work, source), '-f', SAMPLE, '-o', 'gyrate.xvg',
             '-sel', _detergent_selection(criterion['detergent_residue'])],
            work)
    times_ps, gyrate = parse_xvg(work / 'gyrate.xvg')
    rg = gyrate.get('Rg')
    if not rg:
        raise RuntimeError('gmx gyrate wrote no Rg column')
    times_ns = [round(value / 1000.0, 4) for value in times_ps]
    rg_summary = block_summary(rg)
    axis_components = {label: round(block_summary(values)['mean'], 6)
                       for label, values in gyrate.items() if label != 'Rg'}
    shape = {
        'rg': {'tool': 'gmx gyrate', 'weighting': 'mass',
               'mean': round(rg_summary['mean'], 6), 'sem': round(rg_summary['stderr'], 6),
               'axis_components_nm': axis_components,
               'series': {'time_ns': times_ns,
                          'rg_nm': [round(value, 6) for value in rg]}},
        'gyration_eigenvalues_nm2': {
            'tool': 'producer (numpy eigvalsh)',
            'mean': [round(float(np.mean([row[index] for row in measured['eigenvalues']])), 6)
                     for index in range(3)]},
        'asphericity_nm2': None,
        'relative_shape_anisotropy': None,
        'subject': 'every detergent bead in the sample',
    }
    if measured['eigenvalues']:
        metrics = [shape_metrics(row) for row in measured['eigenvalues']]
        for key in ('asphericity_nm2', 'relative_shape_anisotropy'):
            values = [row[key] for row in metrics]
            summary = block_summary(values)
            shape[key] = {'formula': ('λ1 - (λ2 + λ3)/2' if key == 'asphericity_nm2'
                                      else '(3/2)(Σλ²/(Σλ)² - 1/3)'),
                          'mean': round(summary['mean'], 6), 'sem': round(summary['stderr'], 6),
                          'series': {'time_ns': times_ns,
                                     'values': [round(value, 6) for value in values]}}

    head_present = measured['head_beads'] > 0
    water_present = measured['water_present']
    rdf = _rdf_entries(work, gmx, commands, source, criterion, thresholds, head_present, rdf_sample,
                       edge_tail, edge_head)
    group_plan = contact_group_plan(criterion, head_present, water_present)
    groups = _contact_groups(work, gmx, commands, source, group_plan, thresholds,
                             protein_series=measured.get('protein_contacts'),
                             protein_times=measured.get('contact_times_ns'),
                             water_series=measured.get('water_contacts'),
                             water_times=measured.get('contact_times_ns'))
    pooled = _contacts(work, gmx, commands, source, criterion['detergent_residue'],
                       thresholds['contact_nm'], protein_series=measured.get('protein_contacts'),
                       protein_times=measured.get('contact_times_ns')) if criterion['protein_present'] else None
    contacts = {
        'definition': (pooled['definition'] if pooled else
                       'protein bead–detergent bead pairs within the cutoff, minimum image '
                       '(gmx mindist -on, one contact per bead pair); not hydrogen bonds'),
        'tool': pooled['tool'] if pooled else 'gmx mindist -on', 'group': False,
        'cutoff_nm': thresholds['contact_nm'],
        'mean': pooled['mean'] if pooled else None,
        'sem': pooled['sem'] if pooled else None,
        'series': pooled['series'] if pooled else None,
        'groups': groups,
    }

    largest = measured['largest']
    aggregation = None
    if largest:
        sizes = measured['sizes']
        bins = sorted(set(sizes))
        aggregation = {
            'largest_mean': round(float(np.mean(largest)), 3),
            'cluster_count_mean': round(float(np.mean(measured['counts'])), 3),
            'free_mean': round(float(np.mean(measured['free'])), 3),
            'size_distribution': {'bins': bins,
                                  'counts': [sizes.count(size) for size in bins]},
            'series': {'time_ns': times_ns,
                       'largest': [int(value) for value in largest],
                       'clusters': [int(value) for value in measured['counts']],
                       'free': [int(value) for value in measured['free']]}}
    shape_summary = {key: value for key, value in shape.items() if value is not None}

    stage_directory = _stage_directory(_work_name(work, trajectory))
    skipped = manifest.get('skipped_stages') or {}
    fallback_reason = skipped.get('CG extension MD') if stage_directory in ('06_assessment', '2_assessment') else None
    leg = {'name': _segment_name(stage_directory),
           'stage_directory': stage_directory,
           'trajectory': _work_name(work, trajectory),
           'structure': _work_name(work, structure),
           'run_input': _work_name(work, run_input) if run_input else None,
           'chosen_by': "the run's own segmenter: the latest playable segment (extension, else assessment)",
           'fallback_reason': fallback_reason}

    first_ns, span_ns = header.get('first_ns'), header.get('time_ns')
    sampling = {'frames_in_file': header['frames'],
                'frames_sampled': measured['frames'],
                'stride': stride,
                'first_ns': first_ns,
                'last_ns': (round(first_ns + span_ns, 6) if first_ns is not None and span_ns is not None else None),
                'span_ns': span_ns,
                'frame_dt_ps': header.get('dt_ps'),
                'read': ("the leg's raw run.xtc: MDAnalysis' XTCReader random access wrote one whole-leg sample and "
                         'one final-window sample; both were made whole with gmx trjconv -pbc mol -center at sample '
                         'size, the whole-leg sample was then clustered on the detergent (sample.xtc) for shape, '
                         'contacts and aggregation, and the final-window sample (rdf-sample.xtc) feeds the RDF '
                         'curves; the header was read by trajectory_header.read'),
                'rdf': rdf_info,
                'surface': 'the same whole-leg sample as the shape, contacts and aggregation numbers'}
    micelle = {'definition': ('largest connected cluster of tail beads, run criterion '
                              '(pdc_assessment.assess_micelle)'),
               'contact_nm': criterion['contact_nm'],
               'aggregation_number_requested': criterion['aggregation_number'],
               'tail_beads': sorted(criterion['tail_beads']),
               'detergent_residue': criterion['detergent_residue']}

    rdf_groups = {
        'head': {'definition': (f'the terminal polar head bead ({edge_head}) — the polar head bead farthest '
                                "from the tail-group centre of mass in the run's model" if edge_head else head_source),
                 'bead': edge_head,
                 'beads': head_beads,
                 'selection': _head_point_selection(criterion['detergent_residue'],
                                                    criterion['run_tail_beads'], edge_head)},
        'tail': {'definition': (f'the edge-most tail bead ({edge_tail}) — the one farthest from the head-group '
                                "centre of mass in the run's model" if edge_tail else edge_source),
                 'bead': edge_tail,
                 'selection': (_tail_edge_selection(criterion['detergent_residue'], edge_tail) if edge_tail else
                               _tail_selection(criterion['detergent_residue'], criterion['run_tail_beads']))},
    }

    sasa = None
    if measured.get('sasa'):
        series = measured['sasa']
        blocks = {}
        for key in ('hydrophilic', 'hydrophobic'):
            summary = block_summary(series[key])
            blocks[key] = {'mean': round(summary['mean'], 6), 'sem': round(summary['stderr'], 6),
                           'series': {'time_ns': series['times_ns'],
                                      'values_nm2': [round(float(value), 6) for value in series[key]]}}
        total = [hydrophilic + hydrophobic
                 for hydrophilic, hydrophobic in zip(series['hydrophilic'], series['hydrophobic'])]
        summary = block_summary(total)
        blocks['total'] = {'mean': round(summary['mean'], 6), 'sem': round(summary['stderr'], 6),
                           'series': {'time_ns': series['times_ns'],
                                      'values_nm2': [round(float(value), 6) for value in total]}}
        sasa = {
            'method': (f'Shrake–Rupley over the protein and detergent CG beads (probe '
                       f'{protein_surface.PROBE_NM:g} nm, {protein_surface.POINT_NUMBER} points); the '
                       "protein's bead areas are summed by bead-type polarity"),
            'probe_nm': protein_surface.PROBE_NM,
            'radii_nm': dict(protein_surface.SIZE_RADII_NM),
            'occluders': 'the detergent beads of the same complex; water and ions do not occlude',
            'rule': 'hydrophilic = bead type base Q or P; hydrophobic = N or C',
            'figure': FIGURES[5],
            **blocks,
        }
    spatial = measured.get('spatial')
    if spatial is not None:
        spatial = {**spatial, 'figure': FIGURES[6]}

    caveats = [
        f'{measured["frames"]} frames of {header["frames"]} (stride {stride}): the {MAX_FRAMES}-frame bound is a '
        'cost bound, not a sampling-science claim, and frames that far apart are neither independent nor a '
        'converged ensemble.',
        (f'The RDF curves use their own sample: {rdf_info["frames_sampled"]} frames from the final '
         f'{rdf_info["window_ns"]:g} ns (the shorter of 100 ns and half the leg; {rdf_info["basis"]}), while the '
         'shape, contact and aggregation numbers use the whole-leg sample.'
         if rdf_info else
         'The RDF curves use the whole-leg sample because the leg states no usable time span for a final-window '
         'sample.'),
        "These numbers describe this leg's coordinates only; they are not comparable with another run's, or with a "
        'leg of a different atom count.',
        f'Rg is gmx gyrate\'s mass-weighted radius over every {criterion["detergent_residue"]} bead in the sample; '
        'the aggregation numbers are the run\'s own criterion (tail beads within the run\'s contact distance, the '
        'largest connected cluster).',
        'The sample is made whole and clustered on the detergent (gmx trjconv -pbc cluster) before any tool '
        'reads it, so a micelle across a box face is one object. gmx gyrate is mass-weighted over the detergent '
        'beads; the gyration tensor is the producer\'s own unweighted eigenvalues, so the two Rg numbers are '
        'not one measurement.',
        'Bead contacts, not hydrogen bonds: a Martini bead has no hydrogen, so gmx hbond cannot run on this system. '
        'The two protein rows count molecules (one contact per molecule, so two groups with different bead counts '
        'compare); the water rows and the pooled number are bead-pair counts.',
        "The two protein RDF rows use the receptor's centre of mass as a single reference point (the "
        'literature-style measurement) and report the strongest shell; the head row samples the terminal polar '
        'head bead (or the head-group centre of mass when the model names none) and the tail row the edge-most '
        'tail bead. A receptor-centre curve can have a small depletion '
        'bump below bulk at short range, which the first local maximum would otherwise mistake for the shell.',
        'The gyration-tensor eigenvalues, asphericity and relative shape anisotropy are the producer\'s own, '
        "unweighted calculation; gmx gyrate's axis components are a different quantity reported beside them.",
        'Molecules are brought into one periodic image around the first detergent molecule; an assembly wider than '
        'half a box is not one image.',
        'Not validation: scientifically_validated is false, and this record states what was measured and on how '
        'many frames.',
    ]
    if box_half and thresholds['rdf_rmax_nm'] < requested_rmax_nm:
        caveats.append(f'r_max is {thresholds["rdf_rmax_nm"]:g} nm, the smaller of the requested '
                       f'{requested_rmax_nm:g} nm and half the shortest box edge ({box_half:g} nm); beyond it a '
                       'minimum-image distance is not unique.')
    if not criterion['tail_beads']:
        caveats.append('The run records no tail beads, so its own micelle criterion could not be applied: the '
                       'aggregation numbers are not reported, and the tail RDF and tail contact groups are not '
                       'measured.')
    if not criterion['aggregation_number']:
        caveats.append('The run records no requested aggregation number, so the criterion was run without one.')
    if not head_present:
        caveats.append('The run names every detergent bead a tail, so no head bead set exists and the '
                       'protein→head, protein–head and water–head measurements are not reported.')
    if not criterion['protein_present']:
        caveats.append('This run has no protein, so the protein–detergent interface is not defined; only the '
                       'detergent-only forms and the water-bead groups are reported.')
    if not water_present:
        caveats.append('The run stages no W bead, so the water–head and water–tail bead contacts are not measured.')
    caveats.append('The water–head and water–tail numbers count Martini W beads within the cutoff of a head or tail '
                   'bead (one contact per bead pair); a W bead stands for several waters, so this is a bead '
                   'coordination count, not an all-atom hydration number.')
    caveats.append('The water groups use the same pair definition as gmx mindist -on, computed by a periodic '
                   'KD-tree over the sample; a pair at the cutoff can be decided differently by GROMACS (it '
                   'undercounts), so a frame may differ by one pair.')
    caveats.append('The measurement cutoff (thresholds.contact_nm) is the bead-contact distance; it is separate '
                   'from the micelle criterion\'s own contact distance (micelle.contact_nm), which is unchanged by '
                   'the payload.')
    if fallback_reason:
        caveats.append('This run\'s extension leg did not run, so the production leg is the CG assessment\'s: its '
                       'system was never rebuilt, and its numbers are not comparable with an extension leg\'s.')
    if criterion['protein_present']:
        if sasa:
            caveats.append('The protein surface is a coarse-grained bead surface: Shrake–Rupley over the protein and '
                           "detergent beads with the run's own Martini 3 size-class radii (R 0.264, S 0.230, "
                           'T 0.191 nm) and a 0.191 nm probe. Detergent beads occlude the protein and water and ions '
                           'do not; these numbers are not an all-atom SASA and are not comparable with one.')
        else:
            caveats.append('The protein surface is not reported: '
                           f'{measured.get("surface_reason") or "the run offers no usable surface input"}.')
        if spatial:
            caveats.append('The spatial figure draws one head-group centre of mass per sampled frame for the two '
                           'molecules with the lowest mean distance to the protein centre of mass. The cloud is a '
                           'visit map over a bounded, autocorrelated sample, not a free-energy density, and two '
                           'molecules are a display choice, not a representative ensemble; the backbone fit removes '
                           'only rigid-body motion.')
            if spatial.get('relaxed'):
                caveats.append('No detergent molecule was within the contact distance of the protein in at least '
                               'half the sampled frames; the two nearest by mean distance are drawn and '
                               'spatial.relaxed is true.')
        else:
            caveats.append('The detergent positions are not reported: '
                           f'{measured.get("spatial_reason") or "the run offers no usable input"}.')

    figures = write_figures(work, rdf=rdf, contact_groups=groups, shape=shape_summary,
                            aggregation=aggregation, thresholds=thresholds, frames=measured['frames'],
                            rdf_frames=(rdf_info or {}).get('frames_sampled') or measured['frames'],
                            rdf_window=rdf_info, sasa=sasa, spatial=spatial,
                            protein_reference=measured.get('protein_reference'),
                            protein_chains=measured.get('protein_chains'))
    report = build_report(leg=leg, sampling=sampling, thresholds=thresholds, micelle=micelle,
                          shape=shape_summary, aggregation=aggregation, rdf=rdf, contacts=contacts,
                          figures=figures, commands=commands, caveats=caveats,
                          protein_present=criterion['protein_present'], rdf_groups=rdf_groups,
                          sasa=sasa, spatial=spatial)
    files.atomic_json(work / RECORD, report)
    labels = [path.name for path in work.iterdir() if path.is_file() and path.name != 'manifest.json']
    return {'files': sorted(labels), 'figures': figures, 'thresholds': thresholds, 'leg': leg['name'],
            'frames_sampled': measured['frames'], 'stride': stride, 'molecules': measured['molecules'],
            'rg_nm': shape['rg']['mean'], 'aggregation': aggregation is not None,
            'rdf': [f'{entry["first"]}–{entry["second"]}' for entry in rdf],
            'contacts': contacts['mean'],
            'contact_groups': {f'{entry["first"]}–{entry["second"]}': entry['mean'] for entry in groups},
            'sasa': ({key: sasa[key]['mean'] for key in ('hydrophilic', 'hydrophobic', 'total')}
                     if sasa else None),
            'spatial': [molecule['name'] for molecule in spatial['molecules']] if spatial else []}


def _segment_name(stage_directory):
    """The segment name the run's own segment table gives a stage directory."""
    key = layout.stage_key(stage_directory)
    for name, stage, *_rest in pdc_segments.STAGES:
        if stage == key:
            return name
    return stage_directory
