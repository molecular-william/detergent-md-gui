"""Where a run keeps the files an analysis reads, across the two stage layouts in use.

An AA-only run publishes its solute reference under `07_reference/`. A CG consumer keeps its own atomistic
reference under `1_AA-reference/prod/`, the trajectory mapped onto the CG bead sets under `2_mapping/`, and
the coarse-grained trajectory under `4_CG_sim/prod/`. Both layouts are live in the workspace at once, so a
reader that wants "this run's atomistic trajectory" has to say which layout it found rather than falling back
to the other one: a run that holds neither, or both, is an error that names what was looked for.

Two roots are read with these roles. A caller reading a run on disk finds them under `stages/`; the work
directory an analysis subprocess is handed holds the same files at its own root, because that is where
`analysis.worker.source_entries` copies them from. Both spellings are searched, and only two spellings of the
*same* role count as an ambiguity. `stage_root` is the one answer to "where does this run keep its stages", so a
reader no longer needs `environment.execution_root`: `stages/` when the run has it, the run root for a legacy run,
and the directory itself for a work directory.

A protein-detergent run also has two spellings of its own: the numbered directories (`02_system/` … `10_backmap/`)
a current run writes, and the names it wrote before that (`1_system/` … `6_backmap/`). The stage table a feature
registers (`STAGE_DIRECTORIES`) says which directory is which stage, and `stage_path`/`stage_dir` read through it.

Nothing here opens a topology file. The roles are paths, and the caller decides whether absence is fatal; the one
record read is the manifest `recorded_topology` searches for the name a run recorded.
"""
import json
import os
import time
from pathlib import Path

#: The suffixes a molecular-dynamics trajectory is written with. `.xtc` and `.trr` are GROMACS', `.tng` is the
#: container-written one and `.h5` the H5MD spelling; a run's checkpoints, energies and structures are not
#: trajectories and are not counted.
TRAJECTORY_SUFFIXES = ('.xtc', '.trr', '.tng', '.h5')
#: A run's trajectory files are written by a stage and then left alone, but a running stage adds to them, so the
#: answer is remembered only briefly. The Runs panel asks for every listed run on each poll.
TRAJECTORY_CACHE_SECONDS = 30
_TRAJECTORY_CACHE = {}


def trajectory_bytes(root) -> int:
    """How many bytes of trajectory files a run directory holds, symlinks never followed.

    The Runs panel shows this so a reader can see what deleting a run would free. It is a directory fact rather than
    a manifest fact: a run's stages record the trajectory files they wrote, but a run interrupted mid-stage, or one
    whose files were migrated from an older layout, may hold a file its record does not name, and a deletion
    decision must see the bytes on disk. Nothing here parses a trajectory.
    """
    path = Path(root)
    key = str(path)
    now = time.monotonic()
    remembered = _TRAJECTORY_CACHE.get(key)
    if remembered and remembered[0] > now:
        return remembered[1]
    total = 0
    for directory, dirs, names in os.walk(path, followlinks=False):
        dirs[:] = [name for name in dirs if not (Path(directory) / name).is_symlink()]
        for name in names:
            if Path(name).suffix.lower() not in TRAJECTORY_SUFFIXES:
                continue
            candidate = Path(directory) / name
            if candidate.is_symlink():
                continue
            try:
                total += candidate.stat().st_size
            except OSError:
                continue
    _TRAJECTORY_CACHE[key] = (now + TRAJECTORY_CACHE_SECONDS, total)
    return total


def clear_trajectory_cache():
    """Forget the remembered sizes: a test's seam, and what a deletion asks for after removing bytes."""
    _TRAJECTORY_CACHE.clear()


#: role -> the relative paths looked for, in order, relative to the execution root. Only one may exist.
CANDIDATES = {
    'aa_trajectory': ('07_reference/lig.xtc', '1_AA-reference/prod/lig.xtc'),
    'aa_structure': ('07_reference/lig.gro', '1_AA-reference/prod/lig.gro'),
    'mapped_trajectory': ('2_mapping/mapped.xtc',),
    'mapped_structure': ('2_mapping/mapped.gro',),
    'cg_trajectory': ('4_CG_sim/prod/lig_CG.xtc',),
    'cg_structure': ('4_CG_sim/prod/lig_CG.gro',),
    #: The CG simulation stage's own output, before the pipeline extracted the solute: the whole box, solvent
    #: included. A current run holds these *and* `cg_trajectory`, which is why a review picks between them by
    #: preference rather than by `resolve`'s exactly-one rule.
    'cg_stage_trajectory': ('4_CG_sim/CG_prod.xtc', '4_CG_sim/md.xtc'),
    'cg_stage_structure': ('4_CG_sim/CG_prod.gro', '4_CG_sim/md.gro'),
    'cg_equilibrium_trajectory': ('4_CG_sim/CG_equil.xtc', '4_CG_sim/eq.xtc'),
    'cg_equilibrium_structure': ('4_CG_sim/CG_equil.gro', '4_CG_sim/eq.gro'),
    #: Where a consumer run wrote its atomistic half before the reference/consumer split.
    'legacy_aa_trajectory': ('1_AA-reference/3-run.xtc',),
    'legacy_aa_structure': ('1_AA-reference/3-run.tpr',),
    'solute_topology': ('common/molecule/molecule.itp',),
}

#: The directory a run directory keeps those stages in, and which a work directory does not have.
STAGES = 'stages'

#: An assessment attempt's directory names, newest first; a feature registers its own.
ASSESSMENT_DIRECTORIES: list[str] = []

#: The stage directories a feature knows, keyed by the stage itself: `start -> (numbered, legacy, ...)`. The engine
#: owns the mechanism (one directory per stage, and a run's older spelling still readable) and a feature supplies the
#: table, so a stage name it does not own is not a name this file has to know.
STAGE_DIRECTORIES: dict[str, tuple[str, ...]] = {}

#: Stage directory name -> the stage it means, filled in by `register`.
STAGE_KEYS: dict[str, str] = {}


def register(*, roles=None, stage_directories=None, review_sources=(), topology=None, assessment=()):
    """Add one feature's run layout: role spellings, stage directories, review order and topology resolver.

    The tables are mutated, not rebound: `views`, the worker and the analysis code imported this module and read it
    through it. A feature's review pairs are spliced between the engine's CG band and the AA fallbacks, because order
    decides which trajectory a dual-layout run offers.
    """
    CANDIDATES.update(roles or {})
    for stage, names in (stage_directories or {}).items():
        STAGE_DIRECTORIES[stage] = tuple(names)
        for name in names:
            STAGE_KEYS[name] = stage
    _FEATURE_REVIEW_PAIRS.extend(review_sources)
    _TOPOLOGY_RESOLVERS.update(topology or {})
    ASSESSMENT_DIRECTORIES.extend(assessment)

#: `{run type: (root, name) -> Path}` for a feature's own build layout; the engine answers `aa_cg` itself.
_TOPOLOGY_RESOLVERS: dict[str, object] = {}


def stage_root(root):
    """Where a run keeps its stage directories: `stages/` when it exists, the run root for a legacy run.

    The one answer every reader uses instead of `environment.execution_root`: a current run -- of any type -- keeps
    its stages under `stages/`, and the numbered layouts' predecessors keep them at the run root. A staged analysis
    work directory has no `stages/` of its own, so its files are at its root; that spelling is the same case as a
    legacy run and needs no separate branch.
    """
    root = Path(root)
    stages = root / STAGES
    return stages if stages.is_dir() else root


def _stage_bases(root):
    """The directories a stage-relative path may sit under, stage root first, then the directory itself."""
    root = Path(root)
    return (root / STAGES, root) if (root / STAGES).is_dir() else (root,)


def stage_directories(stage):
    """Every directory name that can hold `stage`, newest layout first, as the registered table spells them."""
    try:
        return STAGE_DIRECTORIES[stage]
    except KeyError as error:
        raise ValueError(f'Unknown stage {stage!r}; known stages are {sorted(STAGE_DIRECTORIES)}') from error


def stage_key(directory):
    """The stage a directory name means, or `None` for a directory that is not one."""
    return STAGE_KEYS.get(str(directory))


def stage_path(root, stage, relative, *, directory=False):
    """One path inside a stage, in every registered spelling; `None` when none holds it.

    `root` may be the run directory, its `stages/` root, or an analysis work directory: the candidates are the
    layout's own names under `root/stages/` and under `root`, which is the same pair `_spellings` searches.
    """
    relative = Path(relative)
    for name in stage_directories(stage):
        for base in _stage_bases(root):
            path = base / name / relative
            if path.is_dir() if directory else path.is_file():
                return path
    return None


def stage_dir(root, stage):
    """The directory a stage wrote, in every registered spelling, or `None` when none is there."""
    for name in stage_directories(stage):
        for base in _stage_bases(root):
            path = base / name
            if path.is_dir():
                return path
    return None


#: The CG topology is named for the molecule's residue (`CGNames.for_snapshot`), so it is found rather than spelled.
#: System topologies in the same directory are not molecule topologies.
CG_TOPOLOGY_DIR = '3_initial_CG'
CG_TOPOLOGY_PATTERN = '*.itp'
CG_TOPOLOGY_EXCLUDED = ('system', 'topol')
#: Where a CG run with no mapping stage stages the moleculetype it simulates. `sugar_cg` writes the published entry
#: as `inputs/{entry}.itp` and records it as `FINAL_ITP`, because a reference or derived model has no `3_initial_CG/`
#: to be written by a mapping -- so the run's own recorded name is what finds it.
CG_TOPOLOGY_INPUTS = 'inputs'


def candidates(role):
    """The relative paths that would satisfy one role, as the execution root spells them."""
    try:
        return tuple(Path(path) for path in CANDIDATES[role])
    except KeyError as error:
        raise ValueError(f'Unknown run role {role!r}; known roles are {sorted(CANDIDATES)}') from error


def _spellings(root, relative):
    """Every path that could satisfy `relative` under this root: at its root, and under `stages/`."""
    root = Path(root)
    return (root / relative, root / STAGES / relative)


def _present(root, relative):
    return tuple(path for path in _spellings(root, relative) if path.is_file())


def _looked_for(role):
    return ' or '.join([f'{path} (or {STAGES}/{path})' for path in candidates(role)])


def resolve(root, role):
    """The one path that satisfies a role, or a `ValueError` naming every candidate and which were present.

    Absence is not silence: the message carries the paths, so a report about a run can say the stage is
    missing instead of producing an empty comparison.
    """
    found = [path for relative in candidates(role) for path in _present(root, relative)]
    if len(found) == 1:
        return found[0]
    if not found:
        raise ValueError(f'{root} has no {role}; looked for ' + _looked_for(role))
    raise ValueError(f'{root} holds more than one {role}: '
                     + ', '.join(str(path) for path in found))


def _directories(directory):
    """One stage directory name, or the tuple of spellings a stage may be kept under."""
    return (directory,) if isinstance(directory, str) else tuple(directory)


def _itps(root, directory):
    """Every molecule topology in one stage directory, at either root spelling, system files out."""
    return [path for name in _directories(directory)
            for spelling in _spellings(root, name)
            for path in sorted(spelling.glob(CG_TOPOLOGY_PATTERN))
            if not path.name.startswith(CG_TOPOLOGY_EXCLUDED)]


def molecule_topology(root, directory, default_name, label, ambiguous_label, name=None, *, when_empty=None):
    """One stage directory's molecule topology, selected by recorded name, default name, then uniqueness.

    The two run types differ only in the directory their build writes, whether a default filename answers when
    the run recorded none, and what the refusal calls the file. A recorded name the directory does not hold is
    refused naming what it does hold; a recorded name it holds twice is itself the refusal when there is no
    default name to fall back to, which is the CG consumer's case. Only a directory with one candidate and no
    recorded answer is selected by count.

    `when_empty(root, name)` is consulted only when the stage directory holds no topology at all: a run whose build
    stage never ran keeps its moleculetype elsewhere. It is not consulted when the directory holds candidates the
    recorded name misses, because that is an ambiguity or a wrong record, never a reason to read another file.
    """
    root = Path(root)
    pattern = ' or '.join(f'{name}/{CG_TOPOLOGY_PATTERN}' for name in _directories(directory))
    found = _itps(root, directory)
    if not found and when_empty is not None:
        answer = when_empty(root, name)
        if answer is not None:
            return answer
    duplicate = None
    for wanted in (name, default_name):
        if not wanted:
            continue
        chosen = [path for path in found if path.name == wanted]
        if len(chosen) == 1:
            return chosen[0]
        if len(chosen) > 1 and duplicate is None:
            duplicate = (wanted, chosen)
    if name is not None:
        if duplicate is not None and duplicate[0] == name and default_name is None:
            raise ValueError(f'{root} holds more than one {name}: '
                             + ', '.join(str(path) for path in duplicate[1]))
        here = ', '.join(path.name for path in found) or 'nothing'
        raise ValueError(f'{root} has no {name}; under {pattern} it holds {here}')
    if len(found) == 1:
        return found[0]
    if not found:
        raise ValueError(f'{root} has no {label}; looked for {pattern} excluding {CG_TOPOLOGY_EXCLUDED}')
    raise ValueError(f'{root} holds more than one {ambiguous_label}: '
                     + ', '.join(path.name for path in found))


def staged_topology(root, name):
    """The run's own file called `name` under `inputs/`, when exactly one is there.

    The name is the run's record rather than a guess, and it is looked for only after the build directory has nothing
    to offer, so a fitted run's `3_initial_CG/` copy still answers first. A name the run holds twice is refused here
    as everywhere: the topology is what decides which beads exist.

    Public because two run types stage a topology in `inputs/`: a reference or derived CG run its published entry,
    and a replica the detergent topology its own `system.top` includes. Both ask through this one lookup.
    """
    found = [path for spelling in _spellings(root, CG_TOPOLOGY_INPUTS)
             for path in (spelling / name,) if path.is_file()]
    if not found:
        return None
    if len(found) > 1:
        raise ValueError(f'{root} holds more than one {name} under {CG_TOPOLOGY_INPUTS}: '
                         + ', '.join(str(path) for path in found))
    return found[0]


def cg_topology(root, name=None):
    """The CG consumer's molecule topology under `3_initial_CG/`, named for the residue.

    A fitted run leaves six `.itp` files in that directory — the seeded topology, its coordinate-seeded copy,
    Fast_Forward's annotated copy, the fitted topology the simulation ran with, and two bundled libraries — so
    "the only `.itp` here" stops being a selector as soon as a run completes. `name` is the file the run itself
    recorded (`cg_names` in its manifest, which a mapping snapshot also yields through
    `CGNames.for_snapshot`). Without a name a single `.itp` still answers; anything else is refused rather than
    ranked, because the topology an analysis reads decides which beads exist.

    A reference or derived CG run has no mapping stage and so no `3_initial_CG/`: it stages the published entry it
    simulates in `inputs/` and records its name, and that recorded name answers here. Without this, such a run's
    structure was drawn with no bonds, no bead size class and no polarity family — measured on `0c5f5738089c`.
    """
    try:
        return molecule_topology(root, CG_TOPOLOGY_DIR, None, 'CG molecule topology', 'CG molecule topology', name)
    except ValueError:
        staged = staged_topology(root, name) if name is not None else None
        if staged is None:
            raise
        return staged


def aa_topology(root, name=None):
    """The all-atom moleculetype an `aa_only` run simulated: its own `common/molecule/molecule.itp`.

    The file the run holds is a one-line shim -- `aa.prepare_run` writes it to include the molecule stored in its
    folder, which the run reads in place rather than carrying a copy -- so this answers with the entry point, not the
    moleculetype itself, and the reader follows that one include (`structures.read_moleculetype`). `name` is accepted
    and unused, because an AA run records no `FINAL_ITP`: one AA run holds one molecule.

    A run that holds no such entry point answers exactly as it did before this resolver existed, from the CG build
    directory: every run type's molecule used to come from there, and a run with nothing there still gets `None` from
    `recorded_topology` rather than a new refusal.
    """
    try:
        return resolve(root, 'solute_topology')
    except ValueError:
        return cg_topology(root, name)


#: The engine's own run types answer through the same table a feature registers into: `aa_only` from the solute's own
#: entry point, and every CG run type from `3_initial_CG/` unless its feature claims it.
_TOPOLOGY_RESOLVERS['aa_only'] = aa_topology


def coarse_topology(root, run_type=None, name=None):
    """The coarse-grained molecule topology a run simulated, from the directory its own layout keeps it in.

    A protein-detergent run's detergent is under `02_system/` (numbered layout) or `1_system/`, written by its build
    stage; a single-molecule CG build's molecule is under `3_initial_CG/`, written by the mapping. `run_type` decides
    when the caller has the run's own record -- the structure route does -- and a caller without one gets whichever
    layout the run wrote, because neither run type writes both.
    """
    resolver = _TOPOLOGY_RESOLVERS.get(run_type)
    if resolver is not None:
        return resolver(root, name)
    if run_type is not None:
        return cg_topology(root, name)
    for resolver in _TOPOLOGY_RESOLVERS.values():
        try:
            return resolver(root, name)
        except ValueError:
            continue
    return cg_topology(root, name)


def recorded_topology(run_dir, run_type=None, manifest=None):
    """The topology a run's own record names, or `None` when it names none that the run holds.

    `FINAL_ITP` -- recorded by every CG stage in its environment -- is the file the simulation ran with, which
    matters because a fitted run leaves several copies of the moleculetype in one directory. The manifest is
    loaded from `run_dir` when the caller does not supply it; a missing or unreadable record leaves the build's
    own default filename to answer, through `coarse_topology`. Every absent or ambiguous case is `None` rather
    than a ranked guess, because the topology is what decides which beads exist.
    """
    run_dir = Path(run_dir)
    if manifest is None:
        try:
            manifest = json.loads((run_dir / 'manifest.json').read_text())
        except (OSError, ValueError):
            manifest = {}
    name = None
    for stage in manifest.get('stages') or []:
        name = (stage.get('environment') or {}).get('FINAL_ITP')
        if name:
            break
    try:
        return coarse_topology(run_dir, run_type, name)
    except ValueError:
        return None


def rank_model(paths):
    """The CG model among a run's ITPs, best first: the fitted interaction topology, the draft, then the rest.

    A fitted stage directory holds several -- the reference the mapping was fitted against, a coordinate seed, and the
    model the simulation was built from -- and taking the first by name has already picked a seed, silently fitting
    against a different parameter set. One ranking, because three modules used to spell it out and only one of them
    also handled the names this does not know.
    """
    return sorted(paths, key=lambda path: (0 if path.stem.endswith('_ff_inter') else
                                           1 if path.stem.endswith('_initial') else 2, path.name))


def model_topology(work, name=None):
    """The topology an analysis reads out of a job's working directory, with where it came from.

    `name` is the file the run recorded (`cg_names`), which is the answer when there is one. Without it, the ranking
    above decides and the provenance says which step produced the file; a directory holding neither a fit nor a draft
    falls back to the one-topology rule, which refuses ambiguity by naming what it found rather than guessing.
    """
    work = Path(work)
    if name is not None:
        return cg_topology(work, name), 'the topology this run recorded'
    found = [path for directory in _spellings(work, CG_TOPOLOGY_DIR)
             for path in sorted(directory.glob(CG_TOPOLOGY_PATTERN))
             if not path.name.startswith(CG_TOPOLOGY_EXCLUDED)]
    ranked = rank_model(found)
    if ranked:
        best = ranked[0]
        provenance = ('the Fast_Forward fit' if best.stem.endswith('_ff_inter')
                      else 'the draft geometry, because no fit has been run for this job')
        return best, provenance
    # The sentence the two readers already answered with, kept: it says what is missing from the run, not from a glob.
    raise ValueError('no topology to compare: neither a fit nor a draft is in this run')


def _any_present(root, role):
    return any(_present(root, relative) for relative in candidates(role))


#: The trajectory a run offers for frame-by-frame review, most preferred first, as `(trajectory, structure)`
#: role pairs. A current CG run holds two of these at once -- the stage's raw `md.xtc` (system and solvent) and
#: the solute the pipeline extracted from it (`prod/lig_CG.xtc`) -- because they are two generations of one
#: artifact rather than two spellings of one, and `resolve`'s exactly-one rule would refuse such a run outright.
#: So the preference is stated here instead of ranked at runtime: the extracted solute is what a frame should
#: draw, then the stage's own production output, then its equilibration, and only then the atomistic reference
#: the model was built from. A run spelling *one* of these roles two ways is still the ambiguity `resolve` refuses.
_CG_REVIEW = (
    ('cg_trajectory', 'cg_structure'),
    ('cg_stage_trajectory', 'cg_stage_structure'),
    ('cg_equilibrium_trajectory', 'cg_equilibrium_structure'),
)
_AA_REVIEW = (
    ('aa_trajectory', 'aa_structure'),
    ('legacy_aa_trajectory', 'legacy_aa_structure'),
)
#: A feature's own preference, spliced between the CG band and the AA fallbacks so a dual-layout run prefers its own
#: production to the atomistic reference it was built from.
_FEATURE_REVIEW_PAIRS: list[tuple[str, str]] = []


def review_sources():
    """The trajectory roles a run offers for review, most preferred first, as `(trajectory, structure)` pairs."""
    return _CG_REVIEW + tuple(_FEATURE_REVIEW_PAIRS) + _AA_REVIEW


def revision_parameterization(work):
    """How a run recorded the parameterization it consumed: `revision`, `reference`, `composition` or `imported`.

    A run written before the `cg` type states its kind in `cg_model_kind`; a run written after it states the same
    fact in `parameterization.kind`. An old `aa_cg` record names neither and was a revision run by definition.
    """
    manifest = Path(work) / 'manifest.json'
    if not manifest.is_file():
        return 'revision'
    try:
        data = json.loads(manifest.read_text())
    except ValueError:
        return 'revision'
    return ((data.get('parameterization') or {}).get('kind') or data.get('cg_model_kind') or 'revision')


def require_revision_parameterization(work, analysis):
    """Refuse an analysis that reads the mapped trajectory a parameterization revision produced.

    A `reference`-, `composition`- or `imported`-kind CG run simulated a model whose coordinates came elsewhere. It
    owes every run's analyses, but it has no `2_mapping/` frames, so the honest answer is a skip with the reason
    rather than a failed read of a missing file or, worse, a number read from another run's mapping.
    """
    kind = revision_parameterization(work)
    if kind != 'revision':
        article = 'an' if kind == 'imported' else 'a'
        raise NoTrajectory(f'{analysis} reads the mapped trajectory a parameterization revision produced; this run '
                           f'consumed {article} {kind} parameterization and has none')


class NoTrajectory(ValueError):
    """A run offers no trajectory for a caller to review.

    A subclass of `ValueError`, so a reader that refused such a run as a value error still does -- and so a caller
    that has something else to say about it can say it. The analysis layer catches *this* type to record a **skip**
    rather than a failure: a run with nothing to sample has not failed at sampling, and `frame_source`'s own message
    is what the record carries.
    """


def frame_source(root):
    """`(trajectory, structure, role)` for the one trajectory this run offers to review, by the order above.

    Which layout the run was written in is the run's own answer and not a stage name a caller supplies: an AA-only
    run publishes under `07_reference/`, a CG consumer keeps its output under `4_CG_sim/`, and the work directory
    an analysis subprocess is handed holds the same files at its root rather than under `stages/`. A run with no
    trajectory at all is a `NoTrajectory` that names every spelling it looked for, so a report can say what is
    missing instead of drawing nothing. Nothing here opens a file; the caller does.
    """
    root = Path(root)
    for trajectory_role, structure_role in review_sources():
        if not _any_present(root, trajectory_role):
            continue
        return resolve(root, trajectory_role), resolve(root, structure_role), trajectory_role
    raise NoTrajectory(f'{root} offers no trajectory to review; looked for '
                       + ', then '.join(_looked_for(trajectory) for trajectory, _ in review_sources()))
