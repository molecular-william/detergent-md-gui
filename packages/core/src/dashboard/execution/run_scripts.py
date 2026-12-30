"""The code a run executes, recorded by name and version.

A run used to hold a copy of every stage script. The copy made a run look self-contained, and it meant an old run
re-executed the code of its own day -- but the same helper also lived in the repository, so there were two copies to
fix and two answers to "what ran".

This module records the repository file instead: `{name, version}` per stage, from the registry below, written into
the manifest at prepare time. The executor runs the repository file with the stage directory as the working directory,
and checks the recorded name still resolves and still carries the recorded version before the stage starts. A changed
version refuses the stage by name, which is the honest answer: the run can no longer claim to be running the code it
recorded. A manifest written before this record carries a `{path, sha256}` pair instead, and that one is still
verified by digest -- an old run keeps its own claim.
"""
from __future__ import annotations

import importlib
from pathlib import Path

from .. import files, paths

#: A run records the code it executes by repository path, spelled `dashboard/<rest>` since before the package moved
#: to `packages/core/src/dashboard`. The spelling stays the record's -- an installed distribution has no checkout to
#: name -- and the path is resolved against the package here, once, instead of in every adapter.
_DECLARED_PREFIX = 'dashboard/'

#: `(recorded prefix, distribution, prefix inside that package)` for code a feature took over. A prepared run records
#: the spelling of its day; the file is looked for where its distribution keeps it now. Nothing rewrites a manifest --
#: the recorded name is what resolves, wherever the file moved.
_FEATURE_PREFIXES: list[tuple[str, str, str]] = []

#: One entry per file a stage executes or imports, by the name the record carries. A version changes when the file's
#: behaviour changes, and that is what refuses a not-yet-run stage: there is no digest to re-measure. The name is
#: human-readable and unique; `path` is the declared repository spelling the resolver already understands.
CODE_VERSIONS: dict[str, dict] = {
    # Version 2: a resumed stage now also runs the post-processing commands that write `prod/lig.*`; version 1's
    # resume exit skipped them, so the stage completed its mdrun but failed its required outputs.
    'aa_reference': {'path': 'dashboard/execution/scripts/aa_reference.sh', 'version': 2},
    'map_trajectory': {'path': 'dashboard/execution/scripts/map_trajectory.sh', 'version': 1},
    'fit_topology': {'path': 'dashboard/execution/scripts/fit_topology.sh', 'version': 1},
    # Version 2: a resumed stage now also runs the post-processing commands that write `prod/lig_CG.*`; version 1's
    # resume exit skipped them, so a resumed simulation completed but failed its required outputs.
    # Version 3: the three legs are named CG_min/CG_equil/CG_prod (MDPs and outputs), so a run prepared under
    # version 2 would look for its inputs and checkpoint under the old min/eq/md names.
    'cg_simulation': {'path': 'dashboard/execution/scripts/cg_simulation.sh', 'version': 3},
    'use_parameterization': {'path': 'dashboard/execution/scripts/use_parameterization.sh', 'version': 1},
    'stage_coordinates': {'path': 'dashboard/execution/scripts/stage_coordinates.sh', 'version': 1},
    'assess': {'path': 'dashboard/execution/scripts/assess.sh', 'version': 1},
    # Version 2: the script now runs both passes at 48 dots per atom instead of 4800 (the trajectory mean is
    # unchanged, the per-frame curve is noisier), so a run prepared under version 1 would not publish the series its
    # own record claims. Version 3: the AA pass reads the published Rowland-Taylor radii in place instead of letting
    # GROMACS guess them, which moves the AA surface ~2%.
    'sasa': {'path': 'dashboard/execution/scripts/sasa.sh', 'version': 3},
    'composition_assessment': {'path': 'dashboard/execution/scripts/composition_assessment.sh', 'version': 1},
    # Version 2: a resumed stage now also runs the post-processing commands that write `prod/lig_CG.*`; version 1's
    # resume exit skipped them, so a resumed simulation completed but failed its required outputs.
    # Version 3: the three legs are named CG_min/CG_equil/CG_prod (MDPs and outputs).
    'sugar_cg_simulation': {'path': 'dashboard/execution/scripts/sugar_cg_simulation.sh', 'version': 3},
    # Version 2: initial configuration comes from polyply, the walls are reference-relative, and conditions may run
    # concurrently across a selected GPU pool. Version 1 would prepare the old absolute walls and custom placement.
    # Version 3: each completed condition publishes its own `osmotic-pressure.json` beside its outputs (and a resume
    # backfills a missing one), and `built.json` reports molality against the confinement slab's water rather than the
    # whole box's, so the osmotic panel reads the simulated pressures instead of an empty column.
    # Version 4: native GROMACS confinement. `com` writes pull coordinates into the mdp; `bead` writes
    # `solute_restraint.itp` and both native methods use a generated high-precision `.g96` reference at the box
    # centre. A prepared PLUMED condition (no `restraint.target`) is still run by the legacy branch.
    # Version 5: a multi-GPU series gives a freed GPU its next pending condition instead of waiting for a batch.
    # Version 6: a condition re-entered with no dynamics checkpoint repairs atomistic water-solute overlaps before
    # the minimization is rerun.
    'osmotic_simulation': {'path': 'dashboard/execution/scripts/osmotic_simulation.sh', 'version': 6},
    # Version 2: every grompp now receives the `-r` reference frame the anchored solute's position restraint
    # needs; version 1 would build a tpr whose restraint cannot use the box's centred solute.
    # Version 3: a failed equilibration stops its window instead of cascading into a production grompp that
    # blames a missing checkpoint, and the final lines quote the failed attempt's GROMACS reason.
    # Version 4: a multi-GPU run schedules pending windows one per selected GPU slot, each with its own hardware
    # flags and its own failure snapshot. Version 3 ran every window sequentially on one device.
    # Version 5: a freed GPU takes the next pending window instead of waiting for every GPU in the batch.
    # Version 6: the driver reads one solvent from the plan and builds, minimises and schedules only that box.
    'transfer_simulation': {'path': 'dashboard/execution/scripts/transfer_simulation.sh', 'version': 6},
    # Version 2: the window directories copy the prepared MDPs instead of re-writing them from a plan that did not
    # carry the run's advanced settings. Version 1 silently ran the defaults.
    # Version 3: the builder refuses a plan/solvent mismatch and writes only the chosen solvent's box.
    'transfer_windows': {'path': 'dashboard/execution/scripts/transfer_windows.py', 'version': 3},
    'pdc_prepare': {'path': 'dashboard/execution/scripts/pdc_prepare.sh', 'version': 1},
    # Version 2: the build this stage runs now asks martinize2 for the backbone position-restraint block
    # (`pdc_protein.POSITION_RESTRAINTS`), so a run prepared under version 1 would not produce the file its own
    # POSRES window expects. The shell is unchanged; the module it imports is not.
    'pdc_system': {'path': 'dashboard/execution/scripts/pdc_system.sh', 'version': 2},
    # Version 3: the protein-water scale prints one grompp warning per overridden pair row, and the leg's `-maxwarn`
    # now grows by those rows (the helper reads the topology it is about to run). A run prepared under version 2
    # would refuse a scaled topology's grompp with "Too many warnings".
    'pdc_leg': {'path': 'dashboard/execution/scripts/pdc_leg.sh', 'version': 3},
    # Version 2: the same override budget for the production grompp.
    'pdc_assessment': {'path': 'dashboard/execution/scripts/pdc_assessment.sh', 'version': 2},
    # A replica's whole plan: copy the seed's start files, draw fresh velocities and run the production leg.
    # Version 2: `grompp -maxwarn 2`, because the fresh-velocity start prints the inherited Parrinello-Rahman warning
    # plus the gen-vel one. Under version 1 every replica died at grompp with "Too many warnings (2)".
    # Version 3: two plus one per overridden pair row a scaled seed's topology states (the protein-water scale).
    'pdc_replica': {'path': 'dashboard/execution/scripts/pdc_replica.sh', 'version': 3},
    'pdc_assess': {'path': 'dashboard/execution/scripts/pdc_assess.sh', 'version': 1},
    # Version 2: its restart plan's grompp budget grows by the overridden pair rows (the protein-water scale).
    'pdc_extension': {'path': 'dashboard/execution/scripts/pdc_extension.sh', 'version': 2},
    'pdc_backmap': {'path': 'dashboard/execution/scripts/pdc_backmap.sh', 'version': 1},
    'references': {'path': 'dashboard/analysis/runs/references.py', 'version': 1},
    # Version 2: raw CGenFF stream/mol2 inputs are discovered, validated and converted at preparation; version 1
    # only read a stored ITP + coordinates pair.
    'molecules_aa': {'path': 'dashboard/models/molecules/aa.py', 'version': 2},
    'cgenff_conversion': {'path': 'dashboard/models/molecules/cgenff.py', 'version': 1},
    'files': {'path': 'dashboard/files.py', 'version': 1},
    'sugar_mapping': {'path': 'dashboard/execution/scripts/sugar_mapping.py', 'version': 1},
    'refine_bonded': {'path': 'dashboard/execution/scripts/refine_bonded.py', 'version': 1},
    'prepare_ring_constraints': {'path': 'dashboard/execution/scripts/prepare_ring_constraints.py', 'version': 1},
    'use_parameterization_module': {'path': 'dashboard/execution/scripts/use_parameterization.py', 'version': 1},
    'validate_run': {'path': 'dashboard/execution/scripts/validate_run.py', 'version': 1},
    'distance_diagnostics': {'path': 'dashboard/execution/scripts/distance_diagnostics.py', 'version': 1},
    'insane_solvate': {'path': 'dashboard/execution/scripts/insane_solvate.py', 'version': 1},
    # Version 2: a pure sugar oligomer's ring-to-ring dihedral is now rewritten to one proper periodic term
    # (funct 1, multiplicity 1) instead of the fit's harmonic improper; a run prepared under version 1 would not
    # produce the topology its own record now expects.
    'bonded_models': {'path': 'dashboard/models/bonded/__init__.py', 'version': 2},
    # Version 2: the run type carries the mdrun_gpus pool and requires polyply. Version 1's prepared run has no
    # pool and no polyply tool record.
    # Version 3: `restraint_target` selects native COM pull (`com`) or native flat-bottom position restraints
    # (`bead`); the record carries `restraint.target`. Version 2's prepared runs have the legacy PLUMED record.
    'osmotic_adapter': {'path': 'dashboard/execution/adapters/osmotic.py', 'version': 3},
    # Version 2: the wall layout is relative to the restrained reference bead. Version 1's prepared plumed.dat would
    # put walls on an absolute z that no longer follows the box centre after the barostat moves it.
    # Version 3: native mechanisms replace the PLUMED file for new runs. `com` writes the pull block and `bead`
    # a note, with the same confinement numbers the condition record carries.
    'osmotic_mdp': {'path': 'dashboard/execution/adapters/osmotic_mdp.py', 'version': 3},
    # Version 2: Polyply's residue-level solvent pass is checked at atomistic resolution and water beads below a
    # 0.15 nm safety floor are moved before the structure is written.
    'osmotic_initial': {'path': 'dashboard/execution/adapters/osmotic_initial.py', 'version': 2},
    # Version 2: the run's solute topology is anchored with a flat-bottom position restraint, and the plan records
    # the anchor. Version 1's prepared runs have no anchor and must not be re-executed under this code.
    # Version 3: a run also consumes a published Martini 3 reference entry (sugars, lipids, small molecules), whose
    # starting frame is built from that entry's topology. Version 4: a run may name an `mdrun_gpus` pool and its
    # window stage schedules one window per selected device. Version 5: a run samples one solvent (schema-2 plan)
    # and carries the soft-core settings.
    'transfer_adapter': {'path': 'dashboard/execution/adapters/transfer.py', 'version': 5},
    # Version 3: the anchor skips virtual-site atoms; their positions are reconstructed from their parents.
    # Version 4: the solvent catalogue and accessor replace the two-solvent constants.
    'transfer_box': {'path': 'dashboard/execution/adapters/transfer_box.py', 'version': 4},
    # Version 2: equilibration is 10 fs and the reference scale is set; version 3: the window legs use stochastic
    # dynamics, because the nearly decoupled solute's ghost state is unstable with velocity-rescale md.
    # Version 4: sc-alpha/sc-power/sc-r-power reach the MDPs from the run's settings.
    'transfer_mdp': {'path': 'dashboard/execution/adapters/transfer_mdp.py', 'version': 4},
    'execution_tools': {'path': 'dashboard/execution/tools.py', 'version': 1},
}


def register_prefixes(entries) -> None:
    """Let a feature answer for recorded paths whose files now live in its distribution."""
    for recorded, distribution, inside in entries:
        _FEATURE_PREFIXES.append((recorded, distribution, inside))


def _feature_file(text):
    """The file a moved recorded path names, or None when no registered feature holds it."""
    from .. import features
    features.ensure()
    for recorded, distribution, inside in _FEATURE_PREFIXES:
        if not text.startswith(recorded):
            continue
        package = importlib.import_module(distribution)
        candidate = Path(package.__file__).resolve().parent / inside / text[len(recorded):]
        if candidate.is_file():
            return candidate
    return None


def code_path(declared, *, root):
    """The file a recorded code path names: in this package, in a feature that moved it, or under the data root."""
    text = str(declared)
    moved = _feature_file(text)
    if moved is not None:
        return moved
    if text.startswith(_DECLARED_PREFIX):
        return paths.PACKAGE_ROOT / text[len(_DECLARED_PREFIX):]
    source = Path(text)
    return source if source.is_absolute() else Path(root) / source


def registry_entry(name):
    """The registry entry a recorded name resolves to, or a refusal naming the name."""
    entry = CODE_VERSIONS.get(name)
    if not isinstance(name, str) or entry is None:
        raise ValueError(f'no code version is registered for {name!r}')
    return entry


def _name_for_path(path):
    """The registry name of a declared repository path, refusing code nobody registered."""
    for name, entry in CODE_VERSIONS.items():
        if entry['path'] == path:
            return name
    raise ValueError(f'no code version is registered for {path}')


def record(scripts, *, root):
    """`{stage name: repository path}` -> the manifest's `stage_scripts` record, as `{name, version}`."""
    records = {}
    for name, path in scripts.items():
        source = code_path(path, root=root)
        if source.is_symlink() or not source.is_file():
            raise ValueError(f'stage script for {name} is not a regular file: {source}')
        text = str(path)
        if text.startswith(_DECLARED_PREFIX):
            # The declaration is the record's spelling; it names a file in this package, not in the checkout. Runs
            # prepared before the package moved recorded the same spelling, so their names still resolve.
            relative = text
        else:
            try:
                relative = source.resolve().relative_to(Path(root).resolve()).as_posix()
            except ValueError as exc:
                raise ValueError(f'stage script for {name} is outside the repository: {source}') from exc
        code = _name_for_path(relative)
        records[name] = {'name': code, 'version': int(CODE_VERSIONS[code]['version'])}
    return records


def recorded_path(declared, *, root):
    """The file a `{name, version}` record names. A legacy `{path, sha256}` record resolves its own path."""
    if 'sha256' in declared:
        return code_path(declared['path'], root=root)
    return code_path(registry_entry(declared.get('name'))['path'], root=root)


def verify_one(name, declared, *, root):
    """Check one recorded script or module, naming the stage and the file when it changed.

    A legacy record carries `path` and `sha256` and is re-hashed, exactly as before. A named record must resolve
    in the registry and the code must still be the version it recorded.
    """
    if 'sha256' in declared:
        path = code_path(declared['path'], root=root)
        if path.is_symlink() or not path.is_file():
            raise ValueError(f'the stage script for {name} is missing: {path}')
        measured = files.sha256(path)
        if measured != declared['sha256']:
            raise ValueError(f'the stage script for {name} changed since this run was prepared: {path} '
                             f'(recorded {declared["sha256"]}, found {measured})')
        return path
    entry = registry_entry(declared.get('name'))
    path = code_path(entry['path'], root=root)
    if path.is_symlink() or not path.is_file():
        raise ValueError(f'the stage script for {name} is missing: {path}')
    if int(entry['version']) != declared.get('version'):
        raise ValueError(f'the stage script for {name} changed since this run was prepared: {path} '
                         f'(recorded version {declared.get("version")}, code version {entry["version"]})')
    return path


def script_for(manifest, name, fallback, *, root):
    """The script a stage runs: the recorded repository file, or its own copy in a legacy run."""
    declared = (manifest.get('stage_scripts') or {}).get(name)
    if declared is None:
        return Path(fallback)
    return verify_one(name, declared, root=root)
