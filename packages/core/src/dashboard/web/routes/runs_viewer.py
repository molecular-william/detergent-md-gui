"""Run-file viewer endpoints: artifacts, figures, trajectory, structure and LINCS warnings."""
from pathlib import Path
from urllib.parse import quote

from dashboard import files
from flask import Blueprint, Response, abort, jsonify, request, send_file

from ... import features
from ...analysis.runs import layout, lincs, structures
from ...analysis.runs.figures import FIGURE_SUFFIXES, current_figures
from .common import coordinator, pagination

blueprint = Blueprint('runs_viewer', __name__)


@blueprint.get('/api/jobs/<jid>/artifacts')
def artifacts_api(jid):
    """One shape for every request form, as /api/jobs answers: an object naming the page."""
    c = coordinator()
    # A client that has just changed this run's files asks for a re-read: `media=1` where it is about to show the
    # figures, `refresh=1` where it queued an analysis and is waiting for what that analysis will publish. The index
    # is cached in the store, and a *completed* run's is otherwise frozen for the life of the process -- which is
    # what a run that published frames would have to wait for a restart to show.
    entries = c.artifact_index(c.lookup(jid), refresh=request.args.get('refresh') == '1'
                               or request.args.get('media') == '1')
    page, limit = pagination(); search = request.args.get('search','').lower()
    entries = [e for e in entries if search in e['path'].lower()]
    if request.args.get('media') == '1': entries = [e for e in entries if e['path'].endswith(FIGURE_SUFFIXES)]
    return jsonify(artifacts=entries[(page-1)*limit:page*limit], total=len(entries), page=page, limit=limit)


@blueprint.get('/api/jobs/<jid>/figures')
def figures_api(jid):
    """The figures the run currently publishes, and how many published sets a newer one replaced.

    Not every image the index holds: an analysis publishes its figures again on every attempt, so the plain listing
    is mostly a file's own earlier selves -- measured, this workspace's sucrose CG run holds 38 images of which 33
    are the same three snapshot SVGs. `dashboard.analysis.runs.figures` holds the rule and its reasoning; the older
    sets stay on disk and are reachable through the artifact route the Runs gallery reads.
    """
    c = coordinator()
    job = c.lookup(jid)
    entries = c.artifact_index(job, refresh=request.args.get('refresh') == '1')
    figures, superseded = current_figures(
        [e for e in entries if e['path'].endswith(FIGURE_SUFFIXES)])
    return jsonify(artifacts=figures, superseded=superseded)


def structure_target(run_dir, relative: str) -> Path:
    """The file a run-relative path names, or a refusal that says which.

    A path is relative to the run directory and to nothing else, so a path that resolves outside it -- through
    `..`, or through a symlink anywhere along the way -- is a 404 rather than a way to read the filesystem. The
    guard is `files.contained`, shared with the artifact route; the two answer differently: that one serves any
    file, this one refuses anything that is not a `.gro`.
    """
    run_dir = Path(run_dir).resolve()
    if not relative:
        abort(400, 'path is required: the run-relative .gro this route serves')
    path = files.contained(run_dir, relative)
    if path is None or not path.is_file():
        abort(404, f'{relative} is not a file in this run')
    if path.suffix.lower() != '.gro':
        abort(400, f'{relative} is not a .gro: this route writes the bonds a .gro cannot carry, and a .pdb '
                   'already carries its own records — the artifact route serves it')
    return path


@blueprint.get('/api/jobs/<jid>/trajectory')
def run_trajectory_api(jid):
    """What a run offers to play, as ordered segments rather than one file.

    A single-molecule run has one trajectory. A protein-detergent run has several, because its system is rebuilt when the
    removal path takes detergents out and re-solvates: measured on `00b9ae6db23f`, 11,708 atoms through minimisation, NVT,
    NPT and the assessment, then 10,427 in the extension. Legs with the same atom count merge; a change of count is a
    boundary a player must switch files at, and `segments` reports both facts so the panel does not have to guess them.

    The answer carries run-relative paths, because the files are served by the artifact route; a run with nothing to play
    is a 200 with `why`, not an error -- "this run has no trajectory" is a state a panel draws.
    """
    from ...analysis.runs import segments as segments_module
    from ...analysis.runs import trajectory_header

    c = coordinator()
    job = c.lookup(jid)
    run_dir = c.run_path(job)
    answer = segments_module.segments(run_dir, job.get('run_type'))
    for entry in answer['segments']:
        # How many frames the segment holds and how many ns it spans, read from the trajectory's own header (measured
        # 0.045 s on a 1.7 GB file; never a walk over its frames). A header that cannot be read is `null`, and the
        # panel says the number is not recorded rather than printing one it invented. The span is last frame time
        # minus first -- GROMACS' own total -- so 45,001 frames at 20 ps from 0.0 state 900 ns, not 900.02.
        entry['frames'] = None
        entry['time_ns'] = None
        entry['first_ns'] = None
        entry['dt_ps'] = None
        if entry.get('trajectory'):
            # The leg's own mdrun output when the segmenter names one: the Run view's series reads it (it gathers
            # each molecule itself), and the URL below serves it, so no consumer depends on the stage's converted
            # whole file any more.
            relative = entry.get('raw') or entry['trajectory']
            source = segments_module.present(run_dir, relative)
            if source is not None:
                # The segment's own content identity: a series built from these bytes can say which trajectory it
                # sampled, and a panel can tell a trajectory that was replaced from one whose path merely moved.
                entry['identity'] = segments_module.identity(source)
            structure_path = (segments_module.present(run_dir, entry['structure'])
                              if entry.get('structure') else None)
            header = trajectory_header.read(structure_path, source) if source is not None else None
            if header is not None:
                entry['frames'] = header['frames']
                entry['time_ns'] = header['time_ns']
                entry['first_ns'] = header['first_ns']
                entry['dt_ps'] = header['dt_ps']
        # A `.gro` is served with the run's own bonds written as CONECT; the structure route refuses a `.pdb` because
        # a PDB already carries, or declines, its own records, and the artifact route serves it. The URL therefore
        # names the route that will answer for this file's own type, so every URL in the answer is fetchable.
        structure = entry.get('structure')
        entry['structure_url'] = (f'/api/jobs/{jid}/artifacts/{quote(structure)}?inline=1'
                                  if structure and structure.lower().endswith('.pdb')
                                  else (f'/api/jobs/{jid}/structure?path={quote(structure)}'
                                        if structure else None))
        entry['trajectory_url'] = (f'/api/jobs/{jid}/artifacts/{quote(entry.get("raw") or entry["trajectory"])}'
                                   if entry.get('trajectory') else None)
    answer['id'] = jid
    return jsonify(answer)


@blueprint.get('/api/jobs/<jid>/structure')
def run_structure_api(jid):
    """A run's own structure file, with the model's own bonds written onto it.

    Measured on this box: a `.gro` carries no bond records, and this vendored viewer's GRO parser guesses from
    distances regardless of `inferBonds` -- eight mapped beads came back with four guessed bonds whichever flag was
    passed -- so the client clears the store and a coarse-grained run's mapped model, the picture that run exists to
    publish, comes out as beads with no connectivity at all. The run's own moleculetype -- under
    `stages/3_initial_CG/` for a single-molecule CG build, `stages/1_system/` for a protein-detergent run's
    detergent -- states which beads are bonded, and this route writes those `[ bonds ]` and `[ constraints ]` as
    CONECT records over the file's own coordinates, through the same writer the complex system view uses
    (`execution.adapters.structures.structure_pdb`). The client's CONECT branch then draws exactly those bonds and
    leaves its distance guess off, which is the one rule this repository already had.

    The topology is located by the run's own layout rule (`analysis.runs.layout.coarse_topology`, named by the
    manifest's `FINAL_ITP` when the run recorded one), so a picture and an analysis read the same file. A topology
    that is absent or unreadable is a state the answer reports -- coordinates, no CONECT, and a REMARK saying so --
    never a guess, because the topology is what decides which beads exist.

    A `.pdb` is refused with a reason: it already carries, or declines, its own records and the artifact route
    serves it, so this route would be a second writer for the same bytes.
    """
    c = coordinator()
    job = c.lookup(jid)
    run_dir = c.run_path(job)
    path = structure_target(run_dir, request.args.get('path', '').strip())
    # The run's own coarse-grained moleculetype, resolved by the layout rule: the run's manifest names the one it
    # simulated (`FINAL_ITP`, recorded in every CG stage's environment); a run that states none resolves to `None`.
    topology = layout.recorded_topology(run_dir, job.get('run_type'), c.manifest_data(job))
    moleculetype = None
    if topology is not None:
        try:
            moleculetype = structures.read_moleculetype(topology)
        except (OSError, ValueError):
            moleculetype = None
    try:
        # The same fragments the frames carry: a reader who fits a series on one ring sees the same letters on the
        # single structure it came from, because both are written from the run's own mapping. The protein chains'
        # own moleculetypes are passed too, so the protein is drawn bonded here exactly as it is in a series; a
        # run without them (every single-molecule run) gets the same file it always did.
        text = structures.structure_pdb(path, topology=moleculetype, subunits=structures.read_subunits(run_dir),
                                      protein_topologies=features.protein_topologies(run_dir),
                                      # An aa_only run's structure is atoms; every other run type's is beads.
                                      atomistic=job.get('run_type') == 'aa_only',
                                      title=f'{path.name} (run {jid})')
    except (OSError, ValueError) as error:
        abort(400, f'{path.name} could not be read for the viewer: {error}')
    return Response(text, mimetype='text/plain')


@blueprint.get('/api/jobs/<jid>/artifacts/<path:relative>')
def artifact_file(jid, relative):
    c = coordinator()
    run_dir = c.run_path(c.lookup(jid)).resolve()
    path = files.contained(run_dir, relative)
    if path is None or not path.is_file():
        abort(404, 'Unknown artifact')
    response = send_file(path, as_attachment=request.args.get('inline') != '1', download_name=path.name)
    if path.suffix == '.html': response.headers['Content-Security-Policy'] = "sandbox allow-scripts; default-src 'none'; script-src 'unsafe-inline' 'unsafe-eval'; style-src 'unsafe-inline'; img-src data: blob:; font-src data:; worker-src blob:"
    return response


def _relative_inside(root: Path, path: Path) -> Path | None:
    """A path expressed under the run, or None when it is outside it.

    The manifest is a run's record, but it is still data: an absolute path from a copied-in record must not let a
    diagnostic read a file outside this run, and a symlink must not either.
    """
    resolved = files.contained(root, path)
    return None if resolved is None else resolved.relative_to(Path(root).resolve())


#: Parsed LINCS warnings per stage log, and parsed warning frames per PDB, by path and file identity
#: (inode, mtime_ns, size). Both are pure functions of the file's bytes, so a changed file replaces its entry.
_LINCS_LOG_CACHE = {}
_LINCS_FRAME_CACHE = {}
_LINCS_CACHE_MAX = 512


def _lincs_cached(store, path, build, default):
    """`build(path)` cached by path and file identity; `default` when the file cannot be stated or built."""
    try:
        stat = path.stat()
    except OSError:
        return default
    identity = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
    key = str(path)
    entry = store.get(key)
    if entry is not None and entry[0] == identity:
        return entry[1]
    try:
        value = build(path)
    except (OSError, ValueError):
        return default
    if len(store) >= _LINCS_CACHE_MAX:
        store.clear()
    store[key] = (identity, value)
    return value


def _lincs_log(path):
    """`(fatal, warnings)` parsed from one stage log."""
    text = path.read_text(errors='replace')
    return lincs.fatal_warnings(text), lincs.warnings_from_log(text)


def _lincs_frame(path):
    """The atoms of one warning frame, by serial."""
    return lincs.read_pdb(path)


def _lincs_frame_name(path, stage_directory):
    """The frame path a reader sees: condition-relative when the stage holds a series."""
    if stage_directory is not None:
        try:
            return path.relative_to(stage_directory).as_posix()
        except ValueError:
            pass
    return path.name


@blueprint.get('/api/jobs/<jid>/lincs-warnings')
def lincs_warnings_api(jid):
    """The LINCS warnings a run's stage logs recorded, with the frames GROMACS wrote for them.

    One reader for the Runs panel's Diagnostics block. It reads every stage's own log, maps the warnings' 1-based atom
    numbers to the PDB serials of the written frame, and measures the neighbourhood of the max-deviation pair in the
    *initial* frame (the constrained one is the explosion). An osmotic stage's condition frames are found inside its
    condition directory. A warning whose step wrote no pair keeps its exact bond table and reports no coordinates;
    nothing here starts a simulation or writes into the run.
    """
    c = coordinator()
    job = c.lookup(jid)
    run_dir = c.run_path(job).resolve()
    manifest = c.manifest_data(job)
    warnings, fatal = [], None
    for stage in manifest.get('stages', []):
        log = stage.get('log')
        if not isinstance(log, str) or not log:
            continue
        log_relative = _relative_inside(run_dir, Path(log))
        if log_relative is None or not (run_dir / log_relative).is_file():
            continue
        parsed = _lincs_cached(_LINCS_LOG_CACHE, run_dir / log_relative, _lincs_log, None)
        if parsed is None:
            continue
        count, found = parsed
        if count is not None:
            fatal = count
        if not found:
            continue
        stage_directory = None
        cwd = stage.get('cwd')
        if isinstance(cwd, str) and cwd:
            stage_relative = _relative_inside(run_dir, Path(cwd))
            if stage_relative is not None:
                stage_directory = run_dir / stage_relative
        # A frame is the identity for every warning of this stage, not only the one that wrote it: the atom order is
        # the system's, so any written frame names the same serials.
        frame_sets = [lincs.frames_for(stage_directory, warning['step'], bonds=warning['bonds'])
                      for warning in found]
        stage_atoms = {}
        for frames in frame_sets:
            source = frames.get('initial') or frames.get('constrained')
            if source is not None:
                stage_atoms = _lincs_cached(_LINCS_FRAME_CACHE, source, _lincs_frame, {})
                if stage_atoms:
                    break
        for warning, frames in zip(found, frame_sets, strict=True):
            # The cached parse is shared between requests; each request decorates its own copies.
            warning = dict(warning)
            warning['stage'] = stage.get('name')
            warning['log'] = str(log_relative)
            warning['frames'] = {key: {'name': _lincs_frame_name(path, stage_directory),
                                       'url': f'/api/jobs/{jid}/artifacts/'
                                              f'{quote(str(path.relative_to(run_dir)), safe="/")}?inline=1'}
                                 for key, path in frames.items()}
            source_key = 'initial' if 'initial' in frames else ('constrained' if 'constrained' in frames else None)
            source_atoms = _lincs_cached(_LINCS_FRAME_CACHE, frames[source_key], _lincs_frame, {}) if source_key else {}
            warning['neighbours'] = lincs.neighbours(source_atoms, warning['atoms'], warning['bonds'])
            warning['neighbour_cutoff_nm'] = lincs.NEIGHBOUR_CUTOFF_NM
            warning['short_contact_nm'] = lincs.SHORT_CONTACT_NM
            referenced = set(warning['atoms'][:2])
            for bond in warning['bonds']:
                referenced.update((bond['a'], bond['b']))
            for row in warning['neighbours']:
                referenced.update((row['atom'], row['other']))
            warning['identities'] = lincs.identities(stage_atoms, referenced)
            warnings.append(warning)
    # The default is the last warning that actually wrote a frame, so the card opens on something a reader can see;
    # a run whose warnings wrote none keeps the last warning and says that its coordinates are missing.
    selected = max((index for index, warning in enumerate(warnings) if warning.get('frames')),
                   default=(len(warnings) - 1 if warnings else None))
    return jsonify(status=job.get('status'), run_type=job.get('run_type'), warnings=warnings,
                   selected=selected, fatal_warnings=fatal)
