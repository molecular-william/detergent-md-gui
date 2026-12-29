"""The initial configuration of one osmotic condition, built with polyply in two steps.

The paper builds its initial configuration with polyply. This module follows the two-step layout the plan names:

1. Build the solute alone in a thin box whose x/y are the paper's and whose z is the slab height between the walls
   (`2 * confinement_nm`, 5.04156 nm here). The generated slab is then shifted to the centre of the full box
   (`5.04156 x 5.04156 x 10.08312 nm`).
2. Feed the centred solute positions back to a second `polyply gen_coords` call as fixed starting coordinates, with a
   topology that also names the requested number of water beads. Polyply builds only the water around them.

The reference bead is inserted at the box centre after solvent generation, between the solute and the water in atom
order -- the place the rest of the pipeline (`osmotic.index_groups`, the condition record) already expects. Because
water is one bead per molecule (`W`), the water atom count is the water bead count; the achieved count is checked
against the requested one rather than silently accepted.

No `gmx insert-molecules` path exists here: a polyply failure is a refusal, not a fallback.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import time
from pathlib import Path

import numpy as np
from dashboard import files
from dashboard.execution import tools

MANIFEST = 'osmotic_condition.json'
SOLUTE_MOLECULE = 'solute_molecule.txt'
WATER_MOLECULE = 'W'
REFERENCE_LINE_PREFIX = '    1REFC'
REFERENCE_ATOM_NAME = 'REF'
POLYPLY_NAME = 'osmotic'
#: Polyply's solvent pass builds the water at coarse (residue) resolution.  A water bead can therefore land inside a
#: solute bead even though Polyply's meta-molecule overlap filter accepted it.  This is a *safety* floor, not a
#: physical contact criterion: the minimum simulated W-solute spacing is much larger.  Anything below it makes the
#: initial LJ force non-finite at the paper's force field and the minimization cannot start.
WATER_CONTACT_NM = 0.15
WATER_CONTACT_SEED = 20261006


def _gro_atoms(path):
    """The atom lines and box of a `.gro` file, as written lines."""
    lines = Path(path).read_text().splitlines()
    if len(lines) < 3:
        raise ValueError(f'{path} is not a .gro file')
    count = int(lines[1].strip())
    atoms = lines[2:2 + count]
    if len(atoms) != count:
        raise ValueError(f'{path} declares {count} atoms but has {len(atoms)} atom lines')
    box = [float(value) for value in lines[2 + count].split()[:3]]
    if len(box) != 3:
        raise ValueError(f'{path} does not carry a three-dimensional box')
    return atoms, box


def _box_line(box):
    return ''.join(f'{float(value):10.5f}' for value in box)


def _write_gro(path, title, atoms, box):
    Path(path).write_text('\n'.join([title, f'{len(atoms):5d}', *atoms, _box_line(box)]) + '\n')


def _coordinates(line):
    return float(line[20:28]), float(line[28:36]), float(line[36:44])


def _with_coordinates(line, x, y, z):
    return line[:20] + f'{x:8.3f}{y:8.3f}{z:8.3f}'


def _minimum_distances(points, others, box):
    """The minimum-image distance from each point to every point in ``others``."""
    points = np.asarray(points, dtype=float).reshape(-1, 3)
    others = np.asarray(others, dtype=float).reshape(-1, 3)
    if not len(points):
        return np.empty(0, dtype=float)
    if not len(others):
        return np.full(len(points), np.inf)
    box = np.asarray(box, dtype=float)
    result = np.full(len(points), np.inf)
    for other in others:
        delta = points - other
        delta -= box * np.round(delta / box)
        result = np.minimum(result, np.sqrt(np.einsum('ij,ij->i', delta, delta)))
    return result


def _minimum_distance(point, others, box):
    """The minimum-image distance from one point to an array of points."""
    others = np.asarray(others, dtype=float).reshape(-1, 3)
    if not len(others):
        return math.inf
    delta = others - np.asarray(point, dtype=float)
    delta -= np.asarray(box, dtype=float) * np.round(delta / np.asarray(box, dtype=float))
    return math.sqrt(float(np.einsum('ij,ij->i', delta, delta).min()))


def _smallest_or_none(values):
    values = np.asarray(values, dtype=float)
    return float(values.min()) if len(values) and math.isfinite(float(values.min())) else None


def repair_water_contacts(solute, water, box, *, limit_nm=WATER_CONTACT_NM, seed=WATER_CONTACT_SEED):
    """Move water beads that are closer than a safety floor to a solute.

    Polyply's water placement works at residue resolution: it can leave a water bead inside a sugar bead while its
    coarse overlap check considers the whole sugar.  The resulting short-range LJ force can be infinite and the
    steepest-descent minimization then stops without converging.  Only water beads are moved; the solute positions,
    water count and topology order are unchanged.  New positions are drawn uniformly in the box and rejected until
    they clear every solute atom and every other water by ``limit_nm``.  The seed and the number moved are returned
    so the starting configuration remains inspectable and repeatable.  Water-water contacts from Polyply are not
    moved as a class: its solvent grid already imposes a 0.2 nm spacing; they are only part of the placement test for
    a moved bead.
    """
    limit = float(limit_nm)
    if not math.isfinite(limit) or limit <= 0.0:
        raise ValueError('the water contact safety floor must be finite and positive')
    box = np.asarray(box, dtype=float)
    if box.shape != (3,) or any(value <= 0.0 for value in box):
        raise ValueError('the water contact repair needs three positive box dimensions')
    solute = np.asarray(solute, dtype=float).reshape(-1, 3)
    water = np.asarray(water, dtype=float).reshape(-1, 3)
    solute_contacts = _minimum_distances(water, solute, box)
    bad = np.where(solute_contacts < limit)[0]
    if len(bad):
        keep = np.ones(len(water), dtype=bool)
        keep[bad] = False
        positions = [water[index] for index in range(len(water)) if keep[index]]
        rng = np.random.default_rng(seed)
        for _ in bad:
            for _attempt in range(100000):
                point = rng.random(3) * box
                if positions and _minimum_distance(point, positions, box) < limit:
                    continue
                if len(solute) and _minimum_distance(point, solute, box) < limit:
                    continue
                positions.append(point)
                break
            else:
                raise ValueError(
                    f'could not place {len(bad)} water beads clear of contacts closer than {limit:g} nm')
        repaired = water.copy()
        repaired[bad] = np.asarray(positions[-len(bad):])
    else:
        repaired = water.copy()
    report = {
        'limit_nm': limit,
        'seed': int(seed),
        'repositioned': int(len(bad)),
        'min_solute_water_nm': _smallest_or_none(_minimum_distances(repaired, solute, box)),
    }
    return repaired, report


def repair_placement(workdir, *, limit_nm=WATER_CONTACT_NM):
    """Apply the atomistic water-contact floor to an already-built placement and record the result.

    A condition whose minimization failed before any checkpoint has no trajectories to keep consistent, so its
    existing starting coordinates may be repaired rather than thrown away.  The caller must not use this after an
    equilibration or production checkpoint exists; the starting structure then belongs to a history that is still
    being continued.
    """
    workdir = Path(workdir)
    placement_path = workdir / 'placement.json'
    placement = json.loads(placement_path.read_text())
    path = workdir / 'solvated.gro'
    lines = path.read_text().splitlines()
    title = lines[0]
    atoms, box = _gro_atoms(path)
    solute_count = int(placement['solute_atoms_in_system'])
    water_count = int(placement['water_beads_placed'])
    if len(atoms) != solute_count + 1 + water_count:
        raise ValueError(
            f'{path} has {len(atoms)} atoms, not the placed {solute_count} solute + 1 reference + {water_count} water')
    solute_lines = atoms[:solute_count]
    reference_line = atoms[solute_count]
    water_lines = atoms[solute_count + 1:]
    solute = np.asarray([_coordinates(line) for line in solute_lines], dtype=float).reshape(-1, 3)
    water = np.asarray([_coordinates(line) for line in water_lines], dtype=float).reshape(-1, 3)
    repaired, report = repair_water_contacts(solute, water, box, limit_nm=limit_nm)
    if report['repositioned']:
        repaired_lines = [_with_coordinates(line, *point) for line, point in zip(water_lines, repaired)]
        _write_gro(path, title, [*solute_lines, reference_line, *repaired_lines], box)
    placement['water_contacts'] = report
    placement_path.write_text(json.dumps(placement, indent=2, sort_keys=True) + '\n')
    return report


def solute_molecule_name(solute_itp):
    """The moleculetype `solute.itp` declares, which is what `[ molecules ]` has to name it by."""
    lines = Path(solute_itp).read_text().splitlines()
    try:
        header = next(number for number, line in enumerate(lines) if line.strip().startswith('[ moleculetype'))
    except StopIteration as exc:
        raise ValueError(f'{solute_itp} declares no [ moleculetype ]') from exc
    for line in lines[header + 1:]:
        stripped = line.split(';', 1)[0].strip()
        if stripped:
            return stripped.split()[0]
    raise ValueError(f'{solute_itp} has an empty [ moleculetype ] section')


def solute_topology(*, force_field, solute_itp, molecule, molecules):
    """The topology for the solute-only thin-box call."""
    molecules = int(molecules)
    if molecules < 1:
        raise ValueError('a solute-only topology needs at least one solute molecule')
    return '\n'.join([
        f'#include "{force_field}"',
        f'#include "{solute_itp}"',
        '',
        '[ system ]',
        'osmotic solute slab',
        '',
        '[ molecules ]',
        f'{molecule} {molecules}',
    ]) + '\n'


def full_topology(*, force_field, solute_itp=None, solvents, molecule=None, solute_molecules=0, water_molecules=0):
    """The topology for the full-box call: force field, solute (if any), and solvents."""
    solute_molecules, water_molecules = int(solute_molecules), int(water_molecules)
    if solute_molecules < 0 or water_molecules < 0:
        raise ValueError('molecule counts cannot be negative')
    includes = [f'#include "{force_field}"']
    entries = []
    if solute_molecules:
        if not solute_itp or not molecule:
            raise ValueError('a solute count needs the solute topology and moleculetype')
        includes.append(f'#include "{solute_itp}"')
        entries.append(f'{molecule} {solute_molecules}')
    includes.append(f'#include "{solvents}"')
    if water_molecules:
        entries.append(f'{WATER_MOLECULE} {water_molecules}')
    if not entries:
        raise ValueError('a full topology needs at least one molecule')
    return '\n'.join([*includes, '', '[ system ]', 'osmotic condition', '', '[ molecules ]', *entries]) + '\n'


def resolve_polyply(executable=None):
    """The polyply path and version, through the existing tools resolver unless a caller names one.

    `executable` exists for an explicit environment override and for tests; the default route is
    `tools.record_versions('polyply')`, so a declared installation is verified and never substituted.
    """
    if executable:
        path = str(Path(executable))
        if not (Path(path).is_file() and os.access(path, os.X_OK)):
            raise ValueError(f'polyply is not an executable file: {path}')
        result = subprocess.run([path, '--version'], capture_output=True, text=True, check=False)
        if result.returncode != 0:
            raise ValueError(f'{path} --version failed: {(result.stderr or result.stdout).strip()}')
        return {'path': path, 'version_output': result.stdout, 'sha256': files.sha256(path)}
    try:
        recorded = tools.record_versions(
            'polyply', missing=lambda name: ValueError(f'{name} is unavailable: declare it in workspace/config/tools.json'))
    except FileNotFoundError as exc:
        raise ValueError('polyply executable is unavailable: declare it in workspace/config/tools.json') from exc
    return recorded['polyply']


def polyply_command(executable, *, topology, output, box, coordinates=None):
    """The exact `polyply gen_coords` command for one step."""
    if len(box) != 3:
        raise ValueError('a polyply box must have three dimensions')
    command = [str(executable), 'gen_coords', '-p', str(topology), '-o', str(output),
               '-name', POLYPLY_NAME, '-box', *(f'{float(value):.10g}' for value in box)]
    if coordinates is not None:
        command += ['-c', str(coordinates)]
    return command


def run_polyply(command, *, log_path, cwd):
    """Run one polyply call, keeping its own log and refusing a non-zero exit."""
    result = subprocess.run(command, cwd=str(cwd), capture_output=True, text=True, check=False)
    Path(log_path).write_text((result.stdout or '') + (result.stderr or ''))
    if result.returncode != 0:
        tail = '\n'.join(Path(log_path).read_text().splitlines()[-8:])
        raise RuntimeError(f'polyply failed with exit {result.returncode}; see {log_path}\n{tail}')
    return result


def _thin_box(box, confinement_nm):
    thin = (float(box[0]), float(box[1]), 2.0 * float(confinement_nm))
    if thin[2] <= 0.0 or thin[2] >= float(box[2]):
        raise ValueError(f'slab height {thin[2]:g} nm does not fit inside box z {box[2]:g} nm')
    return thin


def _reference_line(reference_atom, box):
    x, y, z = (float(box[0]) / 2.0, float(box[1]) / 2.0, float(box[2]) / 2.0)
    return f'{REFERENCE_LINE_PREFIX:<10}{REFERENCE_ATOM_NAME:<5}{int(reference_atom):5d}{x:8.3f}{y:8.3f}{z:8.3f}'


def build_condition(workdir, *, executable=None):
    """Build `solvated.gro` and `placement.json` for one condition from its `osmotic_condition.json`.

    The thin solute slab and centred solver coordinates are kept beside the result as `solute_only.gro` and
    `centred_solute.gro`; the two polyply topologies and logs are kept too, so the recorded command and the inputs it
    read remain inspectable. The placement record is written last, so an interrupted build is not mistaken for a
    finished one and can be retried from scratch.
    """
    workdir = Path(workdir).resolve()
    manifest = json.loads((workdir / MANIFEST).read_text())
    paths = manifest['paths']
    box = [float(value) for value in manifest['box_nm']]
    confinement = float(manifest['confinement_nm'])
    count = int(manifest['solute_molecules'])
    water_target = int(manifest['water_beads'])
    if count < 0 or water_target < 0:
        raise ValueError('solute and water molecule counts cannot be negative')

    solute_itp = Path(paths['solute.itp'])
    force_field = Path(paths['force_field'])
    solvents = Path(paths['martini_v3.0.0_solvents_v1.itp'])
    molecule = solute_molecule_name(solute_itp)
    (workdir / SOLUTE_MOLECULE).write_text(molecule + '\n')
    polyply = resolve_polyply(executable)
    polyply_path = polyply['path']

    started = time.monotonic()
    commands = []
    thin = _thin_box(box, confinement) if count else None
    offset_z = (box[2] - thin[2]) / 2.0 if thin else 0.0

    whole_solute = []
    if count:
        solute_atoms, _ = _gro_atoms(paths['solute.gro'])
        per_molecule = len(solute_atoms)
        if per_molecule < 1:
            raise ValueError(f'{paths["solute.gro"]} has no atoms')
        thin_top = workdir / 'polyply_solute.top'
        thin_top.write_text(solute_topology(force_field=force_field, solute_itp=solute_itp,
                                            molecule=molecule, molecules=count))
        thin_out = workdir / 'solute_only.gro'
        command = polyply_command(polyply_path, topology=thin_top, output=thin_out, box=thin)
        commands.append(command)
        run_polyply(command, log_path=workdir / 'polyply_solute.log', cwd=workdir)
        generated, generated_box = _gro_atoms(thin_out)
        if len(generated) != per_molecule * count:
            raise ValueError(f'polyply built {len(generated)} solute atoms for {count} molecules of {per_molecule} atoms')
        if any(abs(a - b) > 5e-4 for a, b in zip(generated_box, thin)):
            raise ValueError(f'polyply solute box {generated_box} is not the thin box {list(thin)}')
        whole_solute = []
        wrapped_solute = []
        for line in generated:
            x, y, z = _coordinates(line)
            shifted_z = z + offset_z
            whole_solute.append(_with_coordinates(line, x, y, shifted_z))
            wrapped_solute.append(_with_coordinates(line, x % box[0], y % box[1], shifted_z % box[2]))
        centred = workdir / 'centred_solute.gro'
        _write_gro(centred, 'solute slab centred in the full box', wrapped_solute, box)
    else:
        wrapped_solute = []
        centred = None

    full_top = workdir / 'polyply_solvent.top'
    full_top.write_text(full_topology(
        force_field=force_field, solute_itp=solute_itp if count else None, solvents=solvents,
        molecule=molecule if count else None, solute_molecules=count, water_molecules=water_target))
    full_out = workdir / 'polyply_solvated.gro'
    command = polyply_command(polyply_path, topology=full_top, output=full_out, box=box,
                              coordinates=centred if count else None)
    commands.append(command)
    run_polyply(command, log_path=workdir / 'polyply_solvent.log', cwd=workdir)
    generated, generated_box = _gro_atoms(full_out)
    if any(abs(a - b) > 5e-4 for a, b in zip(generated_box, box)):
        raise ValueError(f'polyply full box {generated_box} is not the requested box {box}')
    solute_atom_count = len(whole_solute)
    if len(generated) < solute_atom_count:
        raise ValueError(f'polyply lost the solute: {len(generated)} atoms cannot hold {solute_atom_count} solute atoms')
    if count:
        # The second call must leave the supplied solute coordinates where they were; the atom order in the
        # topology is LIG1 then W, so the first block is the solute.
        supplied = [line[:44] for line in wrapped_solute]
        returned = [line[:44] for line in generated[:solute_atom_count]]
        if supplied != returned:
            raise ValueError('polyply changed the supplied solute positions or their order')
    water_atoms = [line[:44] for line in generated[solute_atom_count:]]
    if len(water_atoms) != water_target:
        raise ValueError(
            f'polyply built {len(water_atoms)} water beads, not the requested {water_target}; '
            'a shorter or longer solvent count is a refusal, not a silent fallback')

    solute_coordinates = np.asarray([_coordinates(line) for line in whole_solute], dtype=float).reshape(-1, 3)
    water_coordinates = np.asarray([_coordinates(line) for line in water_atoms], dtype=float).reshape(-1, 3)
    water_coordinates, water_contacts = repair_water_contacts(solute_coordinates, water_coordinates, box)
    water_atoms = [_with_coordinates(line, *point) for line, point in zip(water_atoms, water_coordinates)]

    reference_atom = solute_atom_count + 1
    system_atoms = [*whole_solute, _reference_line(reference_atom, box), *water_atoms]
    _write_gro(workdir / 'solvated.gro', 'polyply solute and solvent, reference bead at the box centre',
               system_atoms, box)

    placement = {
        'solute_molecules_placed': count,
        'solute_atoms_in_system': solute_atom_count,
        'reference_atom': reference_atom,
        'water_atoms': len(water_atoms),
        'water_beads_requested': water_target,
        'water_beads_placed': len(water_atoms),
        'box_nm': box,
        'wall_layout': 'reference_relative',
        'reference_bead_position_nm': [box[0] / 2.0, box[1] / 2.0, box[2] / 2.0],
        'solute_positions_preserved': True,
        'water_contacts': water_contacts,
        'polyply': polyply,
        'generation': {
            'method': 'polyply two-step: solute slab, then solvent around centred solute',
            'thin_box_nm': list(thin) if thin else None,
            'slab_offset_nm': offset_z,
            'commands': commands,
            'elapsed_seconds': round(time.monotonic() - started, 3),
        },
    }
    (workdir / 'placement.json').write_text(json.dumps(placement, indent=2, sort_keys=True) + '\n')
    return placement
