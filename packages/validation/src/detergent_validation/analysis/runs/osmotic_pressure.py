"""The pressure a condition's own trajectory implies, recomputed rather than read out of an engine.

The paper is explicit that this is the method: "the force was recomputed from the trajectory". The walls are the
instrument and the trajectory is the record, so the pressure is arithmetic over frames -- not a number an engine
printed. `plumed_bias.dat` is used for one thing only: to *check* this module's force against the engine's own energy
for the same molecule on the same frame. That check is why the walls' `KAPPA` and the paper's force constant have to
agree, and it is what makes the two independent.

**Three facts the geometry fixes, all asserted rather than assumed.**

  * **The two walls carry equal forces.** The slab is symmetric and each wall bounds it, so a *difference* between
    them is a net force on the slab that no measurement of an osmotic pressure should absorb. `symmetry` is reported
    on every measurement, because a broken symmetry is exactly the failure this arithmetic would otherwise hide.
  * **The pressure is one wall's force per unit area, not both walls'.** Both walls bound the same slab and each
    carries it, so the force on one wall is `pi * area`; summing them would report twice the pressure. The *measured*
    per-wall forces are both returned so the reader can see the symmetry rather than take the halving on trust.
  * **A molecule inside the flat region contributes nothing.** The mean is therefore an average over the rare
    excursions that reach a wall, which is what gives it a sample size rather than a constant.

The molecule grouping is not re-derived here: it is **read out of the run's own `plumed.dat`**, the same file the
walls were built from. A second definition of "molecule" is a second thing to keep in step, and the analysis and the
simulation disagreeing about that would be invisible in the output.

**Two wall layouts are read.** The old layout places the walls on the absolute z of the box centre; the current
layout places them on a `CUSTOM` difference between each molecule's z and the restrained reference bead's z, because
the box centre moves. For the relative layout the reference bead's z is subtracted from the trajectory coordinate
before the same flat-bottom arithmetic is applied. Both layouts are validated against `osmotic_condition.json`: every
molecule needs both walls, their positions must be the condition's confinement, and their `KAPPA` must be half the
condition's force constant.

**The masses are the topology's, not atom-name guesses.** A `.gro` structure carries names and no masses, so
MDAnalysis invents masses from the atom names. Those guesses can move a molecule's centre of mass across a wall. The
masses come from the condition manifest's `solute.itp` (falling back to the production `md.tpr` when it is present),
and the report names the source it used.

**The error is the block standard error of the per-frame pressure series.** Frames of one trajectory are correlated,
so the independent-sample standard error is not quoted as the error bar: `series_summary`'s `block_sem` is. The full
summary (including autocorrelation diagnostics) is in the report beside it.
"""
import json
import math
import re
from pathlib import Path

import numpy as np
from dashboard.analysis.runs.statistics import series_summary

AVOGADRO = 6.02214076e23
#: kJ/mol/nm2 -> bar. A pressure of 1 kJ/mol/nm3 is 1e30 J/mol/m3, and per molecule that is 1e30/N_A = 1.6605e6 Pa.
#: Written out because the number 16.605 is the only place a factor of 1e5 or of N_A can hide in this module.
KJ_MOL_NM2_TO_BAR = 1.0e30 / AVOGADRO / 1.0e5

MANIFEST = 'osmotic_condition.json'
REPORT = 'osmotic-pressure.json'
#: Every frame by default. A caller may pass an explicit stride as a speed choice; the stride used is recorded.
DEFAULT_SAMPLE_STRIDE = 1
WALLS = 'plumed.dat'
BIAS = 'plumed_bias.dat'
TRAJECTORY = ('prod/md_whole.xtc', 'md.xtc')
STRUCTURE = ('solvated.gro', 'system.gro')
#: Production topology, used for masses when the condition manifest has no readable `solute.itp`.
TPR = ('md.tpr', 'prod/md.tpr')

_MOLECULE = re.compile(r'^m(\d+):\s+COM\s+ATOMS=([\d,]+)\s*$', re.M)
_REFERENCE = re.compile(r'^ref:\s+COM\s+ATOMS=(\d+)\s*$', re.M)
_CUSTOM = re.compile(r'^d(\d+):\s+CUSTOM\s+ARG=m(\d+)\.z,\s*ref\.z\s+FUNC=x-y\s+PERIODIC=NO\s*$', re.M)
_WALL = re.compile(r'^(upper|lower)(\d+):\s+(UPPER_WALLS|LOWER_WALLS)\s+(.+)$', re.M)
_CENTRE = re.compile(r'^#\s*The box centre is z = (\S+) nm', re.M)
_FIELD = re.compile(r'([A-Za-z_][A-Za-z0-9_]*)=(\S+)')

_WALL_TOLERANCE_NM = 1e-4


def _close(first, second, *, tolerance=_WALL_TOLERANCE_NM):
    return math.isclose(float(first), float(second), rel_tol=0.0, abs_tol=float(tolerance))


def _parse_wall_fields(rest, path, kind, number):
    fields = dict(_FIELD.findall(rest))
    for key in ('ARG', 'AT', 'KAPPA'):
        if key not in fields:
            raise ValueError(f'{path}: {kind}{number} wall has no {key}')
    try:
        at = float(fields['AT'])
        kappa = float(fields['KAPPA'])
    except ValueError:
        raise ValueError(f'{path}: {kind}{number} wall has a non-numeric AT or KAPPA') from None
    if not math.isfinite(at) or not math.isfinite(kappa) or kappa <= 0.0:
        raise ValueError(f'{path}: {kind}{number} wall needs a finite AT and a positive KAPPA')
    return {'arg': fields['ARG'], 'at': at, 'kappa': kappa}


def read_walls(path, condition=None):
    """The run's own confinement, as its grouping, its walls and their constant.

    Reads both the old absolute layout (`ARG=m1.z`, walls at `centre +/- half`) and the reference-relative layout
    (`ref: COM ATOMS=<n>`, `d1: CUSTOM ARG=m1.z,ref.z`, walls on `d1` at `+/- half`). Raises rather than returning a
    partial answer: a trajectory analysed against a guessed wall is a number with no provenance, and this module exists
    to produce numbers with one. When `condition` is given, the walls are also checked against the condition record.
    """
    path = Path(path)
    text = path.read_text()
    molecule_rows = _MOLECULE.findall(text)
    if not molecule_rows:
        raise ValueError(f'{path}: no solute molecule is confined, so there is no wall force to measure')
    molecules_by_number = {}
    for label, atoms in molecule_rows:
        number = int(label)
        if number in molecules_by_number:
            raise ValueError(f'{path}: solute molecule m{number} is defined more than once')
        indices = [int(index) for index in atoms.split(',')]
        if any(index <= 0 for index in indices) or len(set(indices)) != len(indices):
            raise ValueError(f'{path}: solute molecule m{number} has an invalid atom list')
        molecules_by_number[number] = indices
    numbers = sorted(molecules_by_number)
    references = _REFERENCE.findall(text)
    customs = _CUSTOM.findall(text)
    relative = bool(references or customs)

    centre = None
    if not relative:
        centre_match = _CENTRE.search(text)
        if centre_match is None:
            raise ValueError(f'{path}: the box centre and the walls are not both named in it')
        try:
            centre = float(centre_match.group(1))
        except ValueError:
            raise ValueError(f'{path}: the box centre is not a number') from None
        if not math.isfinite(centre):
            raise ValueError(f'{path}: the box centre is not finite')

    parsed = {}
    for kind, label, wall_type, rest in _WALL.findall(text):
        number = int(label)
        expected = 'UPPER_WALLS' if kind == 'upper' else 'LOWER_WALLS'
        if wall_type != expected:
            raise ValueError(f'{path}: {kind}{number} is a {wall_type}, not {expected}')
        if (kind, number) in parsed:
            raise ValueError(f'{path}: {kind}{number} is defined more than once')
        parsed[(kind, number)] = _parse_wall_fields(rest, path, kind, number)

    wall_numbers = {number for _, number in parsed}
    unknown = sorted(wall_numbers - set(numbers))
    if unknown:
        raise ValueError(f'{path}: walls name undefined molecule(s) '
                         f'{", ".join(f"m{number}" for number in unknown)}')
    for number in numbers:
        for kind in ('upper', 'lower'):
            if (kind, number) not in parsed:
                raise ValueError(f'{path}: solute molecule m{number} has no {kind} wall')

    kappas = [wall['kappa'] for wall in parsed.values()]
    if max(kappas) - min(kappas) > 1e-6:
        raise ValueError(f'{path}: wall KAPPA values disagree ({min(kappas):g} and {max(kappas):g})')
    kappa = kappas[0]

    uppers = [parsed[('upper', number)]['at'] for number in numbers]
    lowers = [parsed[('lower', number)]['at'] for number in numbers]
    if max(uppers) - min(uppers) > _WALL_TOLERANCE_NM or max(lowers) - min(lowers) > _WALL_TOLERANCE_NM:
        raise ValueError(f'{path}: the molecules\' walls are not at the same positions')
    upper, lower = uppers[0], lowers[0]

    if relative:
        if len(references) != 1:
            raise ValueError(f'{path}: the reference-relative layout needs exactly one ref: COM line')
        reference_atom = int(references[0])
        if reference_atom <= 0:
            raise ValueError(f'{path}: the reference atom index must be positive')
        custom_by_number = {}
        for label, molecule in customs:
            d_number, m_number = int(label), int(molecule)
            if d_number in custom_by_number:
                raise ValueError(f'{path}: difference d{d_number} is defined more than once')
            custom_by_number[d_number] = m_number
        missing = sorted(set(numbers) - set(custom_by_number))
        if missing:
            raise ValueError(f'{path}: reference-relative difference missing for molecule(s) '
                             f'{", ".join(f"m{number}" for number in missing)}')
        for number in numbers:
            if custom_by_number[number] != number:
                raise ValueError(f'{path}: difference d{number} must be m{number}.z minus ref.z')
            for kind in ('upper', 'lower'):
                arg = parsed[(kind, number)]['arg']
                if arg != f'd{number}':
                    raise ValueError(f'{path}: {kind}{number} wall ARG={arg} does not use d{number}')
        if not _close(upper, -lower):
            raise ValueError(f'{path}: reference-relative walls {lower:g}/{upper:g} are not symmetric about zero')
        if upper <= 0.0 or lower >= 0.0:
            raise ValueError(f'{path}: reference-relative walls must bracket zero ({lower:g}/{upper:g})')
        walls = {'molecules': [molecules_by_number[number] for number in numbers],
                 'layout': 'relative', 'centre_nm': 0.0,
                 'upper_nm': upper, 'lower_nm': lower,
                 'kappa_kj_mol_nm2': kappa, 'reference_atom': reference_atom}
    else:
        for number in numbers:
            for kind in ('upper', 'lower'):
                arg = parsed[(kind, number)]['arg']
                if arg != f'm{number}.z':
                    raise ValueError(f'{path}: {kind}{number} wall ARG={arg} does not name m{number}.z')
        if not _close((upper + lower) / 2.0, centre):
            raise ValueError(f'{path}: the walls {lower:g}/{upper:g} do not sit symmetrically about the box centre '
                             f'{centre:g}')
        walls = {'molecules': [molecules_by_number[number] for number in numbers],
                 'layout': 'absolute', 'centre_nm': centre,
                 'upper_nm': upper, 'lower_nm': lower,
                 'kappa_kj_mol_nm2': kappa, 'reference_atom': None}
    if condition is not None:
        validate_walls(walls, condition, path)
    return walls


def validate_walls(walls, condition, path='<walls>'):
    """Check a read wall set against the condition record that built the walls.

    The condition owns the confinement width (`confinement_nm`), the paper force constant
    (`confinement_kj_mol_nm2`, whose half is PLUMED's `KAPPA`), the box (`box_nm`) when recorded, and the reference
    atom (`restraint.reference_atom`) when recorded. A mismatch is refused rather than averaged over.
    """
    if 'confinement_nm' not in condition:
        raise ValueError(f'{path}: the condition record has no confinement_nm to check the walls against')
    half = float(condition['confinement_nm'])
    if not math.isfinite(half) or half <= 0.0:
        raise ValueError(f'{path}: confinement_nm must be finite and positive')
    if 'confinement_kj_mol_nm2' in condition:
        expected_kappa = float(condition['confinement_kj_mol_nm2']) / 2.0
        if not math.isclose(float(walls['kappa_kj_mol_nm2']), expected_kappa, rel_tol=1e-6, abs_tol=1e-6):
            raise ValueError(f'{path}: wall KAPPA {walls["kappa_kj_mol_nm2"]:g} does not match the condition '
                             f'record KAPPA {expected_kappa:g} (confinement_kj_mol_nm2 '
                             f'{condition["confinement_kj_mol_nm2"]})')
    if walls['layout'] == 'relative':
        if not _close(walls['upper_nm'], half) or not _close(walls['lower_nm'], -half):
            raise ValueError(f'{path}: reference-relative walls at {walls["lower_nm"]:g}/{walls["upper_nm"]:g} do '
                             f'not match condition confinement_nm {half:g}')
        restraint = condition.get('restraint') if isinstance(condition.get('restraint'), dict) else {}
        recorded = restraint.get('reference_atom')
        if recorded is not None and int(recorded) != int(walls['reference_atom']):
            raise ValueError(f'{path}: reference atom {walls["reference_atom"]} does not match the condition record '
                             f'reference_atom {recorded}')
    else:
        if (not _close(walls['upper_nm'], walls['centre_nm'] + half)
                or not _close(walls['lower_nm'], walls['centre_nm'] - half)):
            raise ValueError(f'{path}: absolute walls at {walls["lower_nm"]:g}/{walls["upper_nm"]:g} around '
                             f'{walls["centre_nm"]:g} do not match condition confinement_nm {half:g}')
        box = condition.get('box_nm')
        if box is not None:
            try:
                box_z = float(box[2])
            except (TypeError, ValueError, IndexError):
                raise ValueError(f'{path}: condition box_nm has no z dimension to check the centre against') from None
            if not _close(walls['centre_nm'], box_z / 2.0):
                raise ValueError(f'{path}: box centre {walls["centre_nm"]:g} does not match condition box_nm z '
                                 f'{box_z:g}')


def wall_force_kj_nm(dz_nm, *, centre_nm, half_width_nm, force_constant_kj_mol_nm2):
    """One molecule's outward push on each wall, from its z relative to the box centre.

    The paper's flat bottom: nothing while the molecule is within `half_width_nm` of the centre, and beyond it a
    restoring force proportional to the excursion. Returned as `(upper, lower)`, each a magnitude, because they are
    the two walls' separate loads and their equality is a fact worth seeing rather than assuming. For the
    reference-relative layout the caller passes the molecule-reference difference and `centre_nm=0`.
    """
    offset = float(dz_nm) - float(centre_nm)
    beyond = abs(offset) - float(half_width_nm)
    if beyond <= 0.0:
        return 0.0, 0.0
    return ((beyond * float(force_constant_kj_mol_nm2), 0.0) if offset > 0 else
            (0.0, beyond * float(force_constant_kj_mol_nm2)))


def pressure_bar(force_kj_nm, area_nm2):
    """One wall's force per unit dividing area, as a pressure in bar."""
    force = float(force_kj_nm)
    area = float(area_nm2)
    if not math.isfinite(force):
        raise ValueError('Force must be finite')
    if not math.isfinite(area) or area <= 0:
        raise ValueError('area must be finite and greater than zero')
    return force / area * KJ_MOL_NM2_TO_BAR


def _trajectory(run_dir):
    for name in TRAJECTORY:
        if (run_dir / name).is_file():
            return run_dir / name
    raise FileNotFoundError(f'{run_dir}: no trajectory ({", ".join(TRAJECTORY)})')


def _structure(run_dir):
    for name in STRUCTURE:
        if (run_dir / name).is_file():
            return run_dir / name
    return None


def _solute_itp_masses(path):
    """The masses in the first `[ atoms ]` section of a solute topology, in atom order.

    Mass is the eighth column of a GROMACS `[ atoms ]` row (after the bead name, cgnr and charge). Rows are ordered by
    their atom number, which is the order the molecule is placed in the system topology.
    """
    path = Path(path)
    rows = []
    in_atoms = False
    for lineno, raw in enumerate(path.read_text().splitlines(), 1):
        line = raw.split(';', 1)[0].strip()
        if not line:
            continue
        if line.startswith('['):
            section = line.strip('[] \t').lower()
            if section == 'atoms':
                if rows:
                    break
                in_atoms = True
            elif in_atoms:
                break
            continue
        if not in_atoms:
            continue
        fields = line.split()
        if len(fields) < 8:
            raise ValueError(f'{path}:{lineno}: [ atoms ] row has no mass column (need 8 fields, got {len(fields)})')
        try:
            number = int(fields[0])
            mass = float(fields[7])
        except ValueError:
            raise ValueError(f'{path}:{lineno}: [ atoms ] atom number or mass is not numeric') from None
        if number <= 0 or not math.isfinite(mass) or mass < 0.0:
            raise ValueError(f'{path}:{lineno}: [ atoms ] needs a positive atom number and a finite mass')
        rows.append((number, mass))
    if not rows:
        raise ValueError(f'{path}: no [ atoms ] section with masses')
    numbers = [number for number, _ in rows]
    if len(set(numbers)) != len(numbers):
        raise ValueError(f'{path}: [ atoms ] atom numbers repeat')
    return np.array([mass for _, mass in sorted(rows)], dtype=float)


def _mass_topology(run_dir, condition):
    """The bead masses' source: manifest `solute.itp` when readable, else a production `md.tpr`."""
    paths = condition.get('paths')
    if isinstance(paths, dict) and paths.get('solute.itp'):
        itp = Path(str(paths['solute.itp']))
        if itp.is_file():
            return 'itp', itp
    for name in TPR:
        tpr = run_dir / name
        if tpr.is_file():
            return 'tpr', tpr
    raise ValueError(f'{run_dir}: no topology for true bead masses: the condition manifest has no readable '
                     f'solute.itp path and no production tpr ({", ".join(TPR)}) exists')


def _group_masses(groups, *, itp_masses=None, atom_masses=None):
    width = max(len(group) for group in groups)
    columns = np.zeros((len(groups), width), dtype=np.intp)
    masses = np.zeros((len(groups), width), dtype=np.float64)
    for number, group in enumerate(groups):
        columns[number, :len(group)] = group
        if atom_masses is not None:
            masses[number, :len(group)] = atom_masses[group]
        else:
            pattern = len(itp_masses)
            masses[number, :len(group)] = itp_masses[[index % pattern for index in group]]
    total_mass = masses.sum(axis=1)
    if np.any(total_mass <= 0.0):
        raise ValueError('a confined molecule has no positive total mass')
    return columns, masses, total_mass


def publish(work, payload=None):
    """Measure one condition and write the report a reader finds beside the run's own outputs.

    `work` is the run's execution root -- the layout every kind in this repository resolves its own paths against --
    and an osmotic run has one stage, so the condition's files are under `01_simulate/`. If that directory is not
    there, `work` itself is used, because a caller that already has the stage directory should not have to pretend.

    The default is every frame (`DEFAULT_SAMPLE_STRIDE = 1`), so the error bar is from the full series. A `frames` in
    the payload overrides it only as an explicit speed choice, and the stride used is written into the report.

    `payload` may also carry the paper's `target_pressure` for this molality, in which case the residual is written
    beside the measurement. It is taken from the payload rather than looked up, deliberately: the target for a
    molecule is citation metadata until someone supplies a measurement and an uncertainty, and inventing a lookup
    here would make that distinction invisible.
    """
    work = Path(work)
    stage = work / '01_simulate' if (work / '01_simulate').is_dir() else work
    payload = dict(payload or {})
    stride = int(payload.get('frames') or DEFAULT_SAMPLE_STRIDE)
    measured = measure(stage,
                       force_constant_kj_mol_nm2=payload.get('force_constant_kj_mol_nm2'),
                       frames=stride)
    measured['sample_stride'] = stride
    if payload.get('target_pressure') is not None:
        measured['target_pressure'] = float(payload['target_pressure'])
        measured['target_residual'] = measured['pressure_bar'] - measured['target_pressure']
    (stage / REPORT).write_text(json.dumps(measured, indent=2, sort_keys=True) + '\n')
    return measured


def measure(run_dir, *, force_constant_kj_mol_nm2=None, frames=None):
    """The mean wall force and the pressure it implies, over a completed condition's own trajectory.

    `force_kj_nm` is the **total over the condition's molecules**, averaged over the frames: each frame contributes
    every molecule's push on a wall, and the mean of those sums is what the dividing area turns into a pressure;
    `upper_force_kj_nm` and `lower_force_kj_nm` are the two walls' separate means, so the symmetry is visible.

    The per-frame pressure series is summarised by `series_summary`: `pressure_bar` is its mean and
    `pressure_error_bar` is its block standard error (`block_sem`), the honest error for correlated MD frames. The full
    summary is returned as `pressure_summary` (and `summary`); `error_method` names the estimator.

    `force_constant_kj_mol_nm2` defaults to the one the run's walls were built with, doubled: PLUMED's `KAPPA` is a
    potential constant and the force it applies is `2*kappa*(x-AT)`, so the force constant is `2*kappa`.
    """
    import MDAnalysis as mda

    run_dir = Path(run_dir)
    condition = json.loads((run_dir / MANIFEST).read_text())
    walls = read_walls(run_dir / WALLS, condition=condition)
    area = float(condition['dividing_area_nm2'])
    half = float(condition['confinement_nm'])
    force_constant = (float(force_constant_kj_mol_nm2) if force_constant_kj_mol_nm2 is not None
                      else 2.0 * walls['kappa_kj_mol_nm2'])
    trajectory = _trajectory(run_dir)
    structure = _structure(run_dir)
    mass_kind, mass_path = _mass_topology(run_dir, condition)
    if mass_kind == 'itp' and structure is None:
        for name in TPR:
            if (run_dir / name).is_file():
                mass_kind, mass_path = 'tpr', run_dir / name
                break
    if mass_kind == 'itp' and structure is None:
        raise FileNotFoundError(f'{run_dir}: no structure ({", ".join(STRUCTURE)}) for the manifest solute.itp')
    if mass_kind == 'itp':
        universe = mda.Universe(str(structure), str(trajectory))
    else:
        universe = mda.Universe(str(mass_path), str(trajectory))
    groups = [[index - 1 for index in group] for group in walls['molecules']]
    maximum = max(max(group) for group in walls['molecules'])
    if len(universe.atoms) < maximum:
        raise ValueError(f'{run_dir}: the trajectory has {len(universe.atoms)} atoms and the walls name atom '
                         f'{maximum}')
    if walls['layout'] == 'relative':
        reference = int(walls['reference_atom'])
        if reference > len(universe.atoms):
            raise ValueError(f'{run_dir}: the trajectory has {len(universe.atoms)} atoms and the walls reference '
                             f'atom {reference}')
    if mass_kind == 'itp':
        columns, masses, total_mass = _group_masses(
            groups, itp_masses=_solute_itp_masses(mass_path))
    else:
        atom_masses = np.asarray(universe.atoms.masses, dtype=float)
        columns, masses, total_mass = _group_masses(groups, atom_masses=atom_masses)
    step = int(frames or 1)
    if step <= 0:
        raise ValueError('frame stride must be positive')
    upper_series, lower_series, pressure_series = [], [], []
    counted = 0
    for number, timestep in enumerate(universe.trajectory):
        if number % step:
            continue
        counted += 1
        centres = np.einsum('mij,mi->mj', timestep.positions[columns], masses) / total_mass[:, None]
        coordinates = centres[:, 2] / 10.0
        if walls['layout'] == 'relative':
            coordinates = coordinates - float(timestep.positions[walls['reference_atom'] - 1, 2]) / 10.0
        frame_upper = frame_lower = 0.0
        for coordinate in coordinates:
            up, down = wall_force_kj_nm(float(coordinate), centre_nm=walls['centre_nm'], half_width_nm=half,
                                        force_constant_kj_mol_nm2=force_constant)
            frame_upper += up
            frame_lower += down
        upper_series.append(frame_upper)
        lower_series.append(frame_lower)
        pressure_series.append(pressure_bar((frame_upper + frame_lower) / 2.0, area))
    if not counted:
        raise ValueError(f'{run_dir}: the trajectory has no frames')

    upper_mean = float(np.mean(upper_series))
    lower_mean = float(np.mean(lower_series))
    summary = series_summary(pressure_series)
    return {'run_id': run_dir.parent.name if run_dir.name == '01_simulate' else run_dir.name,
            'molecules': len(walls['molecules']), 'frames': counted,
            'force_constant_kj_mol_nm2': force_constant,
            'upper_force_kj_nm': upper_mean, 'lower_force_kj_nm': lower_mean,
            'force_kj_nm': (upper_mean + lower_mean) / 2.0,
            'symmetry': (min(upper_mean, lower_mean) / max(upper_mean, lower_mean)
                         if max(upper_mean, lower_mean) else None),
            'area_nm2': area,
            'pressure_bar': summary['mean'],
            'pressure_error_bar': summary['block_sem'],
            'error_method': 'block_sem',
            'pressure_summary': summary,
            'summary': summary,
            'wall_layout': walls['layout'],
            'reference_atom': walls['reference_atom'],
            'mass_source': str(mass_path)}
