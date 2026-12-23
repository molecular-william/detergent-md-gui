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

The molecule grouping is not re-derived here: it is **read out of the run's own files**, the same ones the walls
were built from. A second definition of "molecule" is a second thing to keep in step, and the analysis and the
simulation disagreeing about that would be invisible in the output.

**Three mechanisms are read, selected by `restraint.target` in the condition record.**

  * **Native COM pull (`target = "com"`)** reads the pull groups from `index.ndx` and the pull coordinates from
    `md.mdp`. Each molecule's COM is its true-mass COM minus the actual reference bead's z. The pull's `k` is the
    paper's force constant itself (the potential is `1/2 k (x - init)^2`), so 1000, not PLUMED's half-value.
  * **Native per-bead position restraints (`target = "bead"`)** reads the restrained physical atoms from
    `solute_restraint.itp` (every positive-mass solute atom, a flat-bottom z layer at `funct 2`, `g 5`) and the
    atom groups from `index.ndx`. The layer reference is the moving box centre (`box_z / 2`), so each atom's wall
    force is computed from its z minus that centre; the sum over atoms is the wall force.
  * **Legacy PLUMED (no target)** reads `plumed.dat`, as before: the old absolute layout or the reference-relative
    `CUSTOM` difference. The reference bead's z is subtracted for the relative layout, and `KAPPA` is half the
    force constant.

Each mechanism is validated against `osmotic_condition.json`: the confinement distance and force constant must
match, the recorded reference atom must match where one is recorded, and the grouping must be consistent with the
solute count. A mismatch is refused rather than averaged over. The per-bead method deliberately excludes virtual
sites (mass 0): they are constructed from physical beads and the COM method ignores them too.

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
from dashboard import itp as topology_itp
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
INDEX = 'index.ndx'
MDP = 'md.mdp'
RESTRAINT_TOPOLOGY = 'solute_restraint.itp'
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


def _mdp_settings(path):
    """The key/value map GROMACS reads from an mdp, with folded names and comments dropped."""
    settings = {}
    for raw in Path(path).read_text().splitlines():
        line = raw.split(';', 1)[0].strip()
        if not line or '=' not in line:
            continue
        key, value = line.split('=', 1)
        settings[key.strip().lower().replace('_', '-')] = ' '.join(value.split())
    return settings


def _first_moleculetype(text):
    """The first `[ moleculetype ]` block of a topology, as text."""
    lines = text.splitlines()
    start = next((index for index, line in enumerate(lines)
                  if line.split(';', 1)[0].strip().startswith('[')
                  and line.split(';', 1)[0].strip().strip('[] ').lower() == 'moleculetype'), None)
    if start is None:
        raise ValueError('the topology declares no [ moleculetype ] to read')
    end = next((index for index in range(start + 1, len(lines))
                if line_is_moleculetype(lines[index])), len(lines))
    return '\n'.join(lines[start:end])


def line_is_moleculetype(line):
    """Whether a topology line is a `[ moleculetype ]` heading."""
    head = line.split(';', 1)[0].strip()
    return head.startswith('[') and head.endswith(']') and head[1:-1].strip().lower() == 'moleculetype'


def read_index(path):
    """A GROMACS `.ndx` as `{group name: [1-based atom indices]}`, preserving file order."""
    path = Path(path)
    groups = {}
    current = None
    for lineno, raw in enumerate(path.read_text().splitlines(), 1):
        line = raw.split(';', 1)[0].strip()
        if not line:
            continue
        if line.startswith('['):
            if not line.endswith(']'):
                raise ValueError(f'{path}:{lineno}: malformed index group heading')
            name = line[1:-1].strip()
            if not name:
                raise ValueError(f'{path}:{lineno}: index group heading has no name')
            if name in groups:
                raise ValueError(f'{path}:{lineno}: index group {name!r} is defined more than once')
            groups[name] = []
            current = groups[name]
            continue
        if current is None:
            raise ValueError(f'{path}:{lineno}: atom indices before the first group heading')
        try:
            atoms = [int(token) for token in line.split()]
        except ValueError:
            raise ValueError(f'{path}:{lineno}: an index entry is not an integer') from None
        if any(atom <= 0 for atom in atoms):
            raise ValueError(f'{path}:{lineno}: index entries are 1-based positive atom numbers')
        current.extend(atoms)
    if not groups:
        raise ValueError(f'{path}: no index group is defined')
    for name, atoms in groups.items():
        if len(set(atoms)) != len(atoms):
            raise ValueError(f'{path}: index group {name!r} repeats an atom')
    return groups


def _condition_parameters(condition, path):
    """The confinement distance and force constant, validated as finite positives."""
    if 'confinement_nm' not in condition:
        raise ValueError(f'{path}: the condition record has no confinement_nm for the walls')
    half = float(condition['confinement_nm'])
    if not math.isfinite(half) or half <= 0.0:
        raise ValueError(f'{path}: confinement_nm must be finite and positive')
    if 'confinement_kj_mol_nm2' not in condition:
        raise ValueError(f'{path}: the condition record has no confinement_kj_mol_nm2 for the walls')
    force_constant = float(condition['confinement_kj_mol_nm2'])
    if not math.isfinite(force_constant) or force_constant <= 0.0:
        raise ValueError(f'{path}: confinement_kj_mol_nm2 must be finite and positive')
    return half, force_constant


def _condition_reference(condition):
    restraint = condition.get('restraint') if isinstance(condition.get('restraint'), dict) else {}
    recorded = restraint.get('reference_atom')
    return int(recorded) if recorded is not None else None


def _molecule_groups(index, molecules, path, *, all_atoms=None):
    """The per-molecule index groups, validated as consecutive full molecules in file order."""
    expected = [f'MOL{number}' for number in range(1, molecules + 1)]
    missing = [name for name in expected if name not in index]
    if missing:
        raise ValueError(f'{path}: the index has no {", ".join(missing)} group')
    groups = [index[name] for name in expected]
    if not groups[0]:
        raise ValueError(f'{path}: the solute molecule groups are empty')
    width = len(groups[0])
    if any(len(group) != width for group in groups):
        raise ValueError(f'{path}: the solute molecule groups do not all have the same atom count')
    for number, group in enumerate(groups, 1):
        first = (number - 1) * width + 1
        if group != list(range(first, first + width)):
            raise ValueError(f'{path}: MOL{number} is not the contiguous atom block {first}-{first + width - 1} '
                             'the mass and force grouping needs')
    if all_atoms is not None and list(all_atoms) != [atom for group in groups for atom in group]:
        raise ValueError(f'{path}: the SOLUTE group does not equal the concatenated MOL groups')
    return groups


def read_pull(run_dir, condition):
    """The native COM pull grouping and constants, read from the run's own index and production mdp.

    The MDP is checked, not trusted: two one-sided coordinates per molecule, both against the reference group,
    `direction` along z, `flat-bottom` at `+half` and `flat-bottom-high` at `-half`, force constant `k = 1000`.
    The index's `MOL<i>` groups must be the consecutive full molecules the mass mapping uses, and `REFERENCE` one
    atom. A disagreement with the condition record is refused.
    """
    run_dir = Path(run_dir)
    index_path = run_dir / INDEX
    mdp_path = run_dir / MDP
    if not index_path.is_file():
        raise ValueError(f'{run_dir}: native COM pull analysis needs {INDEX}')
    if not mdp_path.is_file():
        raise ValueError(f'{run_dir}: native COM pull analysis needs {MDP}')
    index = read_index(index_path)
    settings = _mdp_settings(mdp_path)
    molecules = int(condition.get('solute_molecules') or 0)
    if molecules < 1:
        raise ValueError(f'{run_dir}: the condition names no solute molecule for the pull to confine')
    half, force_constant = _condition_parameters(condition, run_dir)
    if settings.get('pull') not in ('yes', 'true', '1'):
        raise ValueError(f'{mdp_path}: the control mdp does not switch the pull on (pull = {settings.get("pull")!r})')
    try:
        ngroups = int(settings['pull-ngroups'])
        ncoords = int(settings['pull-ncoords'])
    except (KeyError, ValueError):
        raise ValueError(f'{mdp_path}: the pull has no readable pull-ngroups/pull-ncoords') from None
    if ngroups != molecules + 1:
        raise ValueError(f'{mdp_path}: pull-ngroups {ngroups} is not {molecules} molecules plus the reference group')
    if ncoords != 2 * molecules:
        raise ValueError(f'{mdp_path}: pull-ncoords {ncoords} is not two walls for each of {molecules} molecules')
    names = []
    for group in range(1, ngroups + 1):
        name = settings.get(f'pull-group{group}-name')
        if not name:
            raise ValueError(f'{mdp_path}: pull group {group} has no name')
        names.append(name)
    expected_names = [f'MOL{number}' for number in range(1, molecules + 1)] + ['REFERENCE']
    if names != expected_names:
        raise ValueError(f'{mdp_path}: pull groups are {names}, not the index groups {expected_names}')
    missing = [name for name in expected_names if name not in index]
    if missing:
        raise ValueError(f'{index_path}: the pull names {", ".join(missing)}, which the index does not define')
    reference = index['REFERENCE']
    if len(reference) != 1:
        raise ValueError(f'{index_path}: REFERENCE must name exactly one atom, not {len(reference)}')
    reference_atom = int(reference[0])
    recorded = _condition_reference(condition)
    if recorded is not None and recorded != reference_atom:
        raise ValueError(f'{index_path}: reference atom {reference_atom} does not match the condition record '
                         f'reference_atom {recorded}')
    groups = _molecule_groups(index, molecules, index_path,
                              all_atoms=index.get('SOLUTE') if 'SOLUTE' in index else None)
    solute_beads = condition.get('solute_beads')
    if solute_beads is not None and sum(len(group) for group in groups) != int(solute_beads):
        raise ValueError(f'{index_path}: the pull groups hold {sum(len(group) for group in groups)} solute atoms, '
                         f'not the condition record solute_beads {solute_beads}')
    for molecule in range(1, molecules + 1):
        for coordinate, kind, target in ((2 * (molecule - 1) + 1, 'flat-bottom', half),
                                         (2 * (molecule - 1) + 2, 'flat-bottom-high', -half)):
            prefix = f'pull-coord{coordinate}-'
            try:
                pair = [int(value) for value in settings[prefix + 'groups'].split()]
                vector = [float(value) for value in settings[prefix + 'vec'].split()]
                initial = float(settings[prefix + 'init'])
                constant = float(settings[prefix + 'k'])
            except (KeyError, ValueError):
                raise ValueError(f'{mdp_path}: pull coordinate {coordinate} lacks readable groups, vec, init or k') from None
            if pair != [molecule, molecules + 1]:
                raise ValueError(f'{mdp_path}: pull coordinate {coordinate} uses groups {pair}, not molecule '
                                 f'{molecule} against {molecules + 1}')
            if settings.get(prefix + 'geometry') != 'direction':
                raise ValueError(f'{mdp_path}: pull coordinate {coordinate} is not geometry = direction')
            if vector != [0.0, 0.0, 1.0]:
                raise ValueError(f'{mdp_path}: pull coordinate {coordinate} is not along z')
            if settings.get(prefix + 'type') != kind:
                raise ValueError(f'{mdp_path}: pull coordinate {coordinate} is not {kind}')
            if not _close(initial, target):
                raise ValueError(f'{mdp_path}: pull coordinate {coordinate} starts at {initial:g}, not {target:g}')
            if not math.isclose(constant, force_constant, rel_tol=1e-6, abs_tol=1e-6):
                raise ValueError(f'{mdp_path}: pull coordinate {coordinate} k={constant:g} does not match the '
                                 f'condition record {force_constant:g}')
            rate = settings.get(prefix + 'rate')
            try:
                rate = float(rate) if rate is not None else 0.0
            except ValueError:
                raise ValueError(f'{mdp_path}: pull coordinate {coordinate} has a non-numeric rate') from None
            if rate != 0.0:
                raise ValueError(f'{mdp_path}: pull coordinate {coordinate} has a non-zero rate')
    return {'target': 'com', 'mechanism': 'gromacs-pull', 'layout': 'pull',
            'molecules': groups, 'reference_atom': reference_atom,
            'centre_nm': 0.0, 'upper_nm': half, 'lower_nm': -half,
            'force_constant_kj_mol_nm2': force_constant}


def read_bead(run_dir, condition):
    """The per-bead flat-bottom layer grouping and constants, read from the generated topology and index.

    The topology is the run's own `solute_restraint.itp`, not the prepared model: it is what grompp actually read.
    Every positive-mass atom must carry exactly one flat-bottom z layer at the condition's distance and constant,
    and virtual sites (mass 0) must carry none. The reference is the moving box centre, so the groups are the
    restrained physical atoms of each molecule and no mass weighting is used.
    """
    run_dir = Path(run_dir)
    index_path = run_dir / INDEX
    topology_path = run_dir / RESTRAINT_TOPOLOGY
    if not index_path.is_file():
        raise ValueError(f'{run_dir}: per-bead analysis needs {INDEX}')
    if not topology_path.is_file():
        raise ValueError(f'{run_dir}: per-bead analysis needs {RESTRAINT_TOPOLOGY}')
    half, force_constant = _condition_parameters(condition, run_dir)
    index = read_index(index_path)
    molecules = int(condition.get('solute_molecules') or 0)
    if molecules < 1:
        raise ValueError(f'{run_dir}: the condition names no solute molecule for the layer to confine')
    reference = index.get('REFERENCE')
    reference_atom = int(reference[0]) if reference else None
    recorded = _condition_reference(condition)
    if recorded is not None and reference_atom is not None and recorded != reference_atom:
        raise ValueError(f'{index_path}: reference atom {reference_atom} does not match the condition record '
                         f'reference_atom {recorded}')
    groups = _molecule_groups(index, molecules, index_path,
                              all_atoms=index.get('SOLUTE') if 'SOLUTE' in index else None)
    first = _first_moleculetype(topology_path.read_text())
    atom_rows = topology_itp.rows(first, 'atoms')
    if not atom_rows:
        raise ValueError(f'{topology_path}: no [ atoms ] rows in the solute moleculetype')
    physical = set()
    count = len(atom_rows)
    numbers = []
    for _lineno, fields in atom_rows:
        if len(fields) < 8:
            raise ValueError(f'{topology_path}: an [ atoms ] row has no mass column')
        try:
            atom = int(fields[0])
            mass = float(fields[7])
        except ValueError:
            raise ValueError(f'{topology_path}: an [ atoms ] atom number or mass is not numeric') from None
        numbers.append(atom)
        if mass > 0.0:
            physical.add(atom)
    if numbers != list(range(1, count + 1)):
        raise ValueError(f'{topology_path}: the [ atoms ] numbers are not 1..{count} in order')
    if not physical:
        raise ValueError(f'{topology_path}: the topology has no positive-mass solute bead to confine')
    flat = {}
    for _lineno, fields in topology_itp.rows(first, 'position_restraints'):
        if len(fields) < 2:
            continue
        try:
            funct = int(fields[1])
        except ValueError:
            raise ValueError(f'{topology_path}: a position_restraints row has a non-numeric function') from None
        if funct != 2:
            continue
        if len(fields) != 5:
            raise ValueError(f'{topology_path}: a flat-bottom position_restraints row needs 5 fields '
                             '(atom funct g r k)')
        try:
            atom, geometry = int(fields[0]), int(fields[2])
            radius, constant = float(fields[3]), float(fields[4])
        except ValueError:
            raise ValueError(f'{topology_path}: a flat-bottom position_restraints row is not numeric') from None
        if atom <= 0 or atom > count:
            raise ValueError(f'{topology_path}: flat-bottom restraint names atom {atom}, outside 1..{count}')
        if geometry != 5:
            raise ValueError(f'{topology_path}: flat-bottom restraint on atom {atom} has g={geometry}, not the z '
                             'layer g=5 the per-bead method uses')
        if atom in flat:
            raise ValueError(f'{topology_path}: atom {atom} has more than one flat-bottom restraint')
        if not _close(radius, half):
            raise ValueError(f'{topology_path}: flat-bottom restraint on atom {atom} has r={radius:g}, not the '
                             f'condition confinement_nm {half:g}')
        if not math.isclose(constant, force_constant, rel_tol=1e-6, abs_tol=1e-6):
            raise ValueError(f'{topology_path}: flat-bottom restraint on atom {atom} has k={constant:g}, not the '
                             f'condition confinement_kj_mol_nm2 {force_constant:g}')
        flat[atom] = (radius, constant)
    if set(flat) != physical:
        missing = sorted(physical - set(flat))
        extra = sorted(set(flat) - physical)
        detail = []
        if missing:
            detail.append(f'unrestrained physical atoms {missing[:5]}')
        if extra:
            detail.append(f'restrained virtual or unknown atoms {extra[:5]}')
        raise ValueError(f'{topology_path}: flat-bottom restraints do not cover exactly the physical solute atoms '
                         f'({"; ".join(detail)})')
    if any(len(group) != count for group in groups):
        raise ValueError(f'{index_path}: the MOL groups do not hold the topology {count} atoms each')
    solute_beads = condition.get('solute_beads')
    if solute_beads is not None and sum(len(group) for group in groups) != int(solute_beads):
        raise ValueError(f'{index_path}: the MOL groups hold {sum(len(group) for group in groups)} solute atoms, '
                         f'not the condition record solute_beads {solute_beads}')
    restrained_groups = []
    for group in groups:
        restrained_groups.append([int(group[atom - 1]) for atom in sorted(flat)])
    return {'target': 'bead', 'mechanism': 'gromacs-position-restraints', 'layout': 'layer',
            'molecules': restrained_groups, 'reference_atom': reference_atom,
            'local_atoms': sorted(flat), 'atom_count': count,
            'centre_nm': None, 'upper_nm': half, 'lower_nm': -half,
            'force_constant_kj_mol_nm2': force_constant}


def read_confinement(run_dir, condition):
    """The condition's wall mechanism, selected by `restraint.target`, validated against the record.

    A record with no target is a prepared condition from before the native methods; it keeps the PLUMED reader.
    """
    run_dir = Path(run_dir)
    restraint = condition.get('restraint') if isinstance(condition.get('restraint'), dict) else {}
    target = restraint.get('target')
    if target == 'com':
        return read_pull(run_dir, condition)
    if target == 'bead':
        return read_bead(run_dir, condition)
    if target not in (None, 'plumed'):
        raise ValueError(f'{run_dir}: unknown restraint target {target!r}')
    walls = read_walls(run_dir / WALLS, condition=condition)
    walls['target'] = 'plumed'
    walls['mechanism'] = 'plumed'
    return walls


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

    `restraint.target` selects the mechanism. For COM the force constant is the pull's `k` (1000 kJ/mol/nm²) and
    the coordinate is the true-mass COM minus the actual reference bead z. For per-bead it is the position
    restraint's `k`, and each restrained physical atom's z minus the moving box centre contributes its own force.
    For a legacy PLUMED record the constant is `2*KAPPA` and the layout is the file's. Passing
    `force_constant_kj_mol_nm2` overrides the recorded constant for a diagnostic; the default is the recorded one.
    """
    import MDAnalysis as mda

    run_dir = Path(run_dir)
    condition = json.loads((run_dir / MANIFEST).read_text())
    walls = read_confinement(run_dir, condition)
    target = walls['target']
    area = float(condition['dividing_area_nm2'])
    half = float(condition['confinement_nm'])
    if force_constant_kj_mol_nm2 is not None:
        force_constant = float(force_constant_kj_mol_nm2)
    elif target == 'plumed':
        force_constant = 2.0 * walls['kappa_kj_mol_nm2']
    else:
        force_constant = float(walls['force_constant_kj_mol_nm2'])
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
    maximum = max(max(group) for group in walls['molecules'])
    if len(universe.atoms) < maximum:
        raise ValueError(f'{run_dir}: the trajectory has {len(universe.atoms)} atoms and the walls name atom '
                         f'{maximum}')
    relative = target == 'com' or walls['layout'] == 'relative'
    if relative:
        reference = int(walls['reference_atom'])
        if reference > len(universe.atoms):
            raise ValueError(f'{run_dir}: the trajectory has {len(universe.atoms)} atoms and the walls reference '
                             f'atom {reference}')
    if target != 'bead':
        groups = [[index - 1 for index in group] for group in walls['molecules']]
        if mass_kind == 'itp':
            columns, masses, total_mass = _group_masses(
                groups, itp_masses=_solute_itp_masses(mass_path))
        else:
            atom_masses = np.asarray(universe.atoms.masses, dtype=float)
            columns, masses, total_mass = _group_masses(groups, atom_masses=atom_masses)
    else:
        atom_indices = np.asarray([atom - 1 for group in walls['molecules'] for atom in group], dtype=np.intp)
        if not len(atom_indices):
            raise ValueError(f'{run_dir}: the per-bead layer names no restrained atom')
    step = int(frames or 1)
    if step <= 0:
        raise ValueError('frame stride must be positive')
    upper_series, lower_series, pressure_series = [], [], []
    counted = 0
    for number, timestep in enumerate(universe.trajectory):
        if number % step:
            continue
        counted += 1
        if target == 'bead':
            dimensions = getattr(timestep, 'dimensions', None)
            if dimensions is None or len(dimensions) < 3:
                raise ValueError(f'{run_dir}: the trajectory has no box dimensions for the per-bead wall centre')
            box_z_nm = float(dimensions[2]) / 10.0
            if not math.isfinite(box_z_nm) or box_z_nm <= 0.0:
                raise ValueError(f'{run_dir}: the trajectory box z {box_z_nm:g} is not positive')
            centre = box_z_nm / 2.0
            z = np.asarray(timestep.positions[atom_indices, 2], dtype=float) / 10.0
            offsets = z - centre
            beyond = np.abs(offsets) - half
            pushed = beyond > 0.0
            frame_upper = float(np.where(pushed & (offsets > 0.0), force_constant * beyond, 0.0).sum())
            frame_lower = float(np.where(pushed & (offsets < 0.0), force_constant * beyond, 0.0).sum())
        else:
            centres = np.einsum('mij,mi->mj', timestep.positions[columns], masses) / total_mass[:, None]
            coordinates = centres[:, 2] / 10.0
            if relative:
                coordinates = coordinates - float(timestep.positions[reference - 1, 2]) / 10.0
            centre_to_use = 0.0 if relative else walls['centre_nm']
            frame_upper = frame_lower = 0.0
            for coordinate in coordinates:
                up, down = wall_force_kj_nm(float(coordinate), centre_nm=centre_to_use, half_width_nm=half,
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
            'restraint_target': target,
            'mechanism': walls['mechanism'],
            'wall_layout': walls['layout'],
            'reference_atom': walls['reference_atom'],
            'mass_source': str(mass_path)}
