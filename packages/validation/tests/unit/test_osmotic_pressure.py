"""The osmotic pressure arithmetic, checked against the paper's own numbers rather than against itself.

Two halves. The first is the validation leg's: a series of points is complete or it is not, and an evidence-tier
series needs the paper's five hundred nanoseconds and a target with an uncertainty. The second is the *measurement*,
which the paper's method defines as arithmetic over the trajectory -- "the force was recomputed from the trajectory"
-- and whose inputs are checked against numbers that came from somewhere else: the paper prints 13.04 bar at 0.5
molal, the box is the paper's, and PLUMED's own `KAPPA` is a measurement of this engine rather than a convention.
"""
import json

import MDAnalysis as mda
import numpy as np
import pytest
from dashboard.analysis.runs.statistics import series_summary
from detergent_validation.analysis.runs import osmotic_pressure as op
from detergent_validation.analysis.validation.osmotic import pressure_from_force, validate_series
from detergent_validation.execution.adapters import osmotic, osmotic_mdp

#: Ebrahimi & Sadeghi 2016, the paper's own box: 5.04156 x 5.04156 x 10.08312 nm, so the dividing area is the xy face.
BOX_NM = (5.04156, 5.04156, 10.08312)
AREA_NM2 = BOX_NM[0] * BOX_NM[1]
CENTRE_NM = BOX_NM[2] / 2
HALF_NM = BOX_NM[2] / 4
PAPER_FORCE_CONSTANT = 1000.0
BOUNDARY_NM = CENTRE_NM + HALF_NM


def _absolute_walls(molecules, *, centre=CENTRE_NM, half=HALF_NM, kappa=500.0):
    lines = [f'# The box centre is z = {centre:g} nm, so the walls sit at {centre - half:g} and {centre + half:g}.',
             'UNITS LENGTH=nm ENERGY=kj/mol TIME=ps']
    for number, atoms in enumerate(molecules, 1):
        lines.append(f'm{number}: COM ATOMS={",".join(str(atom) for atom in atoms)}')
    for number in range(1, len(molecules) + 1):
        lines.append(f'upper{number}: UPPER_WALLS ARG=m{number}.z AT={centre + half:g} KAPPA={kappa:g} '
                     f'EXP=2 EPS=1 OFFSET=0')
        lines.append(f'lower{number}: LOWER_WALLS ARG=m{number}.z AT={centre - half:g} KAPPA={kappa:g} '
                     f'EXP=2 EPS=1 OFFSET=0')
    return '\n'.join(lines) + '\n'


def _relative_walls(molecules, reference_atom, *, half=HALF_NM, kappa=500.0):
    lines = ['UNITS LENGTH=nm ENERGY=kj/mol TIME=ps']
    for number, atoms in enumerate(molecules, 1):
        lines.append(f'm{number}: COM ATOMS={",".join(str(atom) for atom in atoms)}')
    lines.append(f'ref: COM ATOMS={reference_atom}')
    for number in range(1, len(molecules) + 1):
        lines.append(f'd{number}: CUSTOM ARG=m{number}.z,ref.z FUNC=x-y PERIODIC=NO')
    for number in range(1, len(molecules) + 1):
        lines.append(f'upper{number}: UPPER_WALLS ARG=d{number} AT={half:g} KAPPA={kappa:g} EXP=2 EPS=1 OFFSET=0')
        lines.append(f'lower{number}: LOWER_WALLS ARG=d{number} AT={-half:g} KAPPA={kappa:g} EXP=2 EPS=1 OFFSET=0')
    return '\n'.join(lines) + '\n'


def _write_run(tmp_path, names, masses, frames_nm, walls, *, condition=None, restraint=None):
    """A complete condition directory: structure, trajectory, solute itp, manifest and PLUMED file."""
    frames_nm = np.asarray(frames_nm, dtype=float)
    (tmp_path / 'prod').mkdir(parents=True, exist_ok=True)
    lines = ['a synthetic osmotic system\n', f'{len(names):5d}\n']
    for index, name in enumerate(names, 1):
        x, y, z = frames_nm[0, index - 1]
        lines.append(f'{1:5d}{"MOL":<5s}{name:>5s}{index:5d}{x:8.3f}{y:8.3f}{z:8.3f}\n')
    lines.append(f'{BOX_NM[0]:9.5f}{BOX_NM[1]:9.5f}{BOX_NM[2]:9.5f}\n')
    structure = tmp_path / op.STRUCTURE[0]
    structure.write_text(''.join(lines))
    universe = mda.Universe(str(structure))
    with mda.Writer(str(tmp_path / op.TRAJECTORY[0]), universe.atoms.n_atoms) as writer:
        for frame in frames_nm:
            universe.atoms.positions = (frame * 10.0).astype(np.float32)
            writer.write(universe.atoms)
    itp = tmp_path / 'solute.itp'
    itp.write_text('[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n' + ''.join(
        f'{index} SP1r 1 LIG1 B{index:02d} {index} 0.0 {float(mass):g}\n'
        for index, mass in enumerate(masses, 1)))
    record = {
        'dividing_area_nm2': AREA_NM2,
        'confinement_nm': HALF_NM,
        'confinement_kj_mol_nm2': PAPER_FORCE_CONSTANT,
        'box_nm': list(BOX_NM),
        'paths': {'solute.itp': str(itp)},
    }
    if restraint is not None:
        record['restraint'] = restraint
    if condition:
        record.update(condition)
    (tmp_path / op.MANIFEST).write_text(json.dumps(record))
    walls_path = tmp_path / op.WALLS
    walls_path.write_text(walls)
    return itp


def _frame(names, positions, *, side=CENTRE_NM):
    """One frame of named atoms at (x, y, z) nm."""
    frame = np.empty((len(names), 3), dtype=float)
    for index, z in enumerate(positions):
        frame[index] = (side, side, z)
    return frame


def test_pressure_from_force_uses_area_and_finite_units():
    assert pressure_from_force(10.0, 2.0) == pytest.approx(5.0)
    with pytest.raises(ValueError, match='area'):
        pressure_from_force(1.0, 0.0)


def test_series_marks_missing_concentration_incomplete():
    result = validate_series([{'molal': 0.0}, {'molal': 2.5}], 'evidence')
    assert result['complete'] is False
    assert result['missing']


def test_setup_series_can_be_short_but_remains_diagnostic():
    result = validate_series([{'molal': 0.0, 'duration_ns': 1}], 'setup')
    assert result['diagnostic_only'] is True


def test_evidence_series_requires_target_values():
    result = validate_series([{
        'molal': molal, 'duration_ns': 500, 'flat_bottom_restraint': True,
        'pressure_coupling': 'z', 'target_pressure': 1.0, 'target_uncertainty': 0.1,
    } for molal in (0, 0.5, 1, 1.5, 2, 2.5)], 'evidence')
    assert result['complete'] is True


def test_the_conversion_is_the_one_a_pressure_needs():
    """1 kJ/mol/nm3 is 1e30 J/mol/m3, and per molecule that is 1.6605e6 Pa -- 16.605 bar.

    This is the only place a factor of 1e5 or of Avogadro can hide in the measurement, so it is written as itself.
    """
    assert op.KJ_MOL_NM2_TO_BAR == pytest.approx(16.6054, rel=1e-4)
    assert op.pressure_bar(1.0, 1.0) == pytest.approx(16.6054, rel=1e-4)


def test_the_paper_s_number_comes_back_out_of_the_arithmetic():
    """The round trip that has to hold before any measurement is believed: the paper's 13.04 bar at 0.5 molal.

    13.04 bar over this box's dividing area is 0.7852 kJ/mol/nm2 of wall force; computing the pressure back from it
    must return the paper's number. If the conversion or the area were wrong by any factor, this is where it shows.
    """
    force = 13.04 / op.KJ_MOL_NM2_TO_BAR * AREA_NM2
    assert op.pressure_bar(force, AREA_NM2) == pytest.approx(13.04, rel=1e-9)
    # 13.04 bar is a *pressure*, and 0.7852 is that pressure once the area is divided out -- kJ/mol/nm2, which is
    # not the force. The force is that times the area, about 19.96 kJ/mol/nm. This assertion first said 0.7852 for
    # the force, which is a unit confusion inside the test rather than in the module.
    assert 13.04 / op.KJ_MOL_NM2_TO_BAR == pytest.approx(0.7852, rel=1e-3)
    assert force == pytest.approx(19.96, rel=1e-2)


def test_a_molecule_inside_the_flat_region_pushes_on_neither_wall():
    """The paper's flat bottom: "within 2.52078 nm of the centre", nothing. The mean force is an average over the
    rare excursions that reach a wall -- a quantity with a sample size, rather than a constant."""
    assert op.wall_force_kj_nm(CENTRE_NM, centre_nm=CENTRE_NM, half_width_nm=HALF_NM,
                               force_constant_kj_mol_nm2=PAPER_FORCE_CONSTANT) == (0.0, 0.0)
    assert op.wall_force_kj_nm(CENTRE_NM + HALF_NM - 1e-9, centre_nm=CENTRE_NM, half_width_nm=HALF_NM,
                               force_constant_kj_mol_nm2=PAPER_FORCE_CONSTANT) == (0.0, 0.0)


def test_a_molecule_beyond_a_wall_pushes_on_that_wall_and_not_the_other():
    """One wall's load at a time, proportional to the excursion -- the paper's 1000 kJ/mol/nm2."""
    excursion = 0.4
    up, down = op.wall_force_kj_nm(CENTRE_NM + HALF_NM + excursion, centre_nm=CENTRE_NM, half_width_nm=HALF_NM,
                                   force_constant_kj_mol_nm2=PAPER_FORCE_CONSTANT)
    assert (up, down) == (pytest.approx(PAPER_FORCE_CONSTANT * excursion), 0.0)

    up, down = op.wall_force_kj_nm(CENTRE_NM - HALF_NM - excursion, centre_nm=CENTRE_NM, half_width_nm=HALF_NM,
                                   force_constant_kj_mol_nm2=PAPER_FORCE_CONSTANT)
    assert (up, down) == (0.0, pytest.approx(PAPER_FORCE_CONSTANT * excursion))


def test_the_walls_are_read_from_the_file_the_simulation_ran_with(tmp_path):
    """The grouping is not re-derived: it is read out of the run's own `plumed.dat`, so the analysis and the walls
    cannot disagree about what a molecule is. The centre and the constant come from the same file for the same
    reason -- two definitions of either would be a silent disagreement."""
    (tmp_path / op.WALLS).write_text(
        '# The box centre is z = 5.04156 nm, so the walls sit at 2.52078 and 7.56234.\n'
        'UNITS LENGTH=nm ENERGY=kj/mol TIME=ps\n'
        '\n'
        'm1: COM ATOMS=1,2,3,4\n'
        'm2: COM ATOMS=5,6,7,8\n'
        'm3: COM ATOMS=9,10,11,12\n'
        '\n'
        'upper1: UPPER_WALLS ARG=m1.z AT=7.56234 KAPPA=500 EXP=2 EPS=1 OFFSET=0\n'
        'lower1: LOWER_WALLS ARG=m1.z AT=2.52078 KAPPA=500 EXP=2 EPS=1 OFFSET=0\n'
        'upper2: UPPER_WALLS ARG=m2.z AT=7.56234 KAPPA=500 EXP=2 EPS=1 OFFSET=0\n'
        'lower2: LOWER_WALLS ARG=m2.z AT=2.52078 KAPPA=500 EXP=2 EPS=1 OFFSET=0\n'
        'upper3: UPPER_WALLS ARG=m3.z AT=7.56234 KAPPA=500 EXP=2 EPS=1 OFFSET=0\n'
        'lower3: LOWER_WALLS ARG=m3.z AT=2.52078 KAPPA=500 EXP=2 EPS=1 OFFSET=0\n')

    walls = op.read_walls(tmp_path / op.WALLS)

    assert walls['molecules'] == [[1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12]]
    assert walls['centre_nm'] == pytest.approx(5.04156)
    assert walls['upper_nm'] == pytest.approx(7.56234)
    assert walls['lower_nm'] == pytest.approx(2.52078)
    assert walls['kappa_kj_mol_nm2'] == pytest.approx(500.0)
    assert walls['layout'] == 'absolute'
    assert walls['reference_atom'] is None
    # The walls sit where the centre and the half-width say: the file's own two statements have to agree, and the
    # measurement's `half` comes from the condition record rather than from here.
    assert walls['upper_nm'] - walls['centre_nm'] == pytest.approx(HALF_NM, abs=1e-5)


def test_the_reference_relative_walls_are_read_from_the_file(tmp_path):
    (tmp_path / op.WALLS).write_text(_relative_walls([[1, 2], [3, 4]], 5))
    walls = op.read_walls(tmp_path / op.WALLS)
    assert walls['layout'] == 'relative'
    assert walls['molecules'] == [[1, 2], [3, 4]]
    assert walls['reference_atom'] == 5
    assert walls['centre_nm'] == 0.0
    assert walls['upper_nm'] == pytest.approx(HALF_NM)
    assert walls['lower_nm'] == pytest.approx(-HALF_NM)
    assert walls['kappa_kj_mol_nm2'] == pytest.approx(500.0)


def test_a_run_that_confines_nothing_is_refused_rather_than_zeroed(tmp_path):
    """A file with no molecule in it would produce a force of zero and a pressure that looks like a measurement."""
    (tmp_path / op.WALLS).write_text('# The box centre is z = 5.04156 nm\nUNITS LENGTH=nm\n'
                                     'upper1: UPPER_WALLS ARG=m1.z AT=7.56234 KAPPA=500 EXP=2\n')

    with pytest.raises(ValueError, match='no solute molecule'):
        op.read_walls(tmp_path / op.WALLS)


def test_a_wall_file_without_its_centre_is_refused(tmp_path):
    """The centre, the wall and the constant are all needed; a missing one is not defaulted, because a defaulted
    centre is a pressure computed about the wrong plane."""
    (tmp_path / op.WALLS).write_text('UNITS LENGTH=nm\nm1: COM ATOMS=1,2\n'
                                     'upper1: UPPER_WALLS ARG=m1.z AT=7.56234 KAPPA=500 EXP=2\n')

    with pytest.raises(ValueError, match='box centre'):
        op.read_walls(tmp_path / op.WALLS)


def test_missing_both_walls_for_a_molecule_is_refused(tmp_path):
    """One upper wall on molecule 2 does not confine it: the force on the missing wall would silently be zero."""
    (tmp_path / op.WALLS).write_text(
        '# The box centre is z = 5.04156 nm\nUNITS LENGTH=nm ENERGY=kj/mol TIME=ps\n'
        'm1: COM ATOMS=1,2\nm2: COM ATOMS=3,4\n'
        'upper1: UPPER_WALLS ARG=m1.z AT=7.56234 KAPPA=500 EXP=2 EPS=1 OFFSET=0\n'
        'lower1: LOWER_WALLS ARG=m1.z AT=2.52078 KAPPA=500 EXP=2 EPS=1 OFFSET=0\n'
        'upper2: UPPER_WALLS ARG=m2.z AT=7.56234 KAPPA=500 EXP=2 EPS=1 OFFSET=0\n')
    with pytest.raises(ValueError, match='m2.*lower wall'):
        op.read_walls(tmp_path / op.WALLS)


def test_the_default_stride_is_every_frame():
    """The error bar is computed from the full per-frame series unless a caller explicitly asks for a speed choice."""
    assert op.DEFAULT_SAMPLE_STRIDE == 1


def test_measure_returns_the_force_the_frames_imply(tmp_path):
    """The units, end to end, on a system whose answer is known by hand.

    One molecule sits beyond the upper wall and one beyond the lower, each by the same excursion, so the two walls
    carry equal loads of `1000 * excursion` and a slab in the middle. The mean force is therefore that excursion's
    force and `symmetry` is 1.0 -- a one-sided system would halve it, which is the failure the symmetry guard exists
    to catch rather than to compute through.

    This is the test the module needed and did not have: the first version multiplied Angstroms by ten where it
    should have divided and its own comment said "Angstrom -> nm", so every other check in this file agreed with a
    force a hundred times too large. MDAnalysis reads a .gro in Angstroms, the walls are in nm, and this is where
    the two meet.
    """
    excursion = 0.43766
    deep, high = CENTRE_NM - HALF_NM - excursion, CENTRE_NM + HALF_NM + excursion
    (tmp_path / 'prod').mkdir()
    side = CENTRE_NM
    (tmp_path / op.STRUCTURE[0]).write_text(
        'a test system\n'
        '    4\n'
        f'{1:5d}{"MOL1":<5s}{"B01":>5s}{1:5d}{side:8.3f}{side:8.3f}{deep - 0.1:8.3f}\n'
        f'{1:5d}{"MOL1":<5s}{"B02":>5s}{2:5d}{side:8.3f}{side:8.3f}{deep + 0.1:8.3f}\n'
        f'{2:5d}{"MOL2":<5s}{"B01":>5s}{1:5d}{side:8.3f}{side:8.3f}{high - 0.1:8.3f}\n'
        f'{2:5d}{"MOL2":<5s}{"B02":>5s}{2:5d}{side:8.3f}{side:8.3f}{high + 0.1:8.3f}\n'
        f'{BOX_NM[0]:9.5f}{BOX_NM[1]:9.5f}{BOX_NM[2]:9.5f}\n')
    itp = tmp_path / 'solute.itp'
    itp.write_text('[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n'
                   '1 SP1r 1 LIG1 B01 1 0.0 36.0\n'
                   '2 SP1r 1 LIG1 B02 2 0.0 36.0\n')
    (tmp_path / op.WALLS).write_text(_absolute_walls([[1, 2], [3, 4]]))
    (tmp_path / op.MANIFEST).write_text(json.dumps({
        'dividing_area_nm2': AREA_NM2, 'confinement_nm': HALF_NM,
        'confinement_kj_mol_nm2': PAPER_FORCE_CONSTANT, 'box_nm': list(BOX_NM),
        'paths': {'solute.itp': str(itp)}}))
    universe = mda.Universe(str(tmp_path / op.STRUCTURE[0]))
    with mda.Writer(str(tmp_path / op.TRAJECTORY[0]), universe.atoms.n_atoms) as writer:
        for _ in range(2):
            writer.write(universe.atoms)

    measured = op.measure(tmp_path)

    # A .gro is written to three decimals, so the centre of mass of two beads 0.2 nm apart is the intended value to
    # within the file's own precision rather than exactly it: 437.78 against 437.66 is 0.03%, and the first version
    # of this assertion was tight enough to fail on it.
    assert measured['frames'] == 2
    assert measured['molecules'] == 2
    assert measured['upper_force_kj_nm'] == pytest.approx(PAPER_FORCE_CONSTANT * excursion, rel=5e-4)
    assert measured['lower_force_kj_nm'] == pytest.approx(PAPER_FORCE_CONSTANT * excursion, rel=5e-4)
    assert measured['force_kj_nm'] == pytest.approx(PAPER_FORCE_CONSTANT * excursion, rel=5e-4)
    # Two walls, each carrying the whole pressure, is the symmetry a real slab has. A one-sided reading halves the
    # mean, and `symmetry` is the number that says so.
    assert measured['symmetry'] == pytest.approx(1.0, rel=1e-3)
    assert measured['pressure_bar'] == pytest.approx(
        PAPER_FORCE_CONSTANT * excursion / AREA_NM2 * op.KJ_MOL_NM2_TO_BAR, rel=5e-4)
    assert measured['mass_source'] == str(itp)


def test_the_pressure_series_and_its_block_error_are_reported(tmp_path):
    """A known per-frame series: the mean is the mean of those pressures, and the error is their block standard error."""
    excursion = 0.4
    # A molecule inside the flat region pushes on nothing; one 0.4 nm beyond the upper wall pushes with 400 kJ/mol/nm.
    zeros = _frame(['B1', 'B2'], [CENTRE_NM, CENTRE_NM])
    pushed = _frame(['B1', 'B2'], [BOUNDARY_NM + excursion, BOUNDARY_NM + excursion])
    frames = [zeros]
    for _ in range(5):
        frames.append(pushed)
    itp = _write_run(tmp_path, ['B1', 'B2'], [36.0, 36.0], frames, _absolute_walls([[1, 2]]))
    measured = op.measure(tmp_path)

    # The reported force is averaged over the two walls, so one loaded wall carries half of it.
    pressure = PAPER_FORCE_CONSTANT * excursion / 2.0 / AREA_NM2 * op.KJ_MOL_NM2_TO_BAR
    expected = series_summary([0.0] + [pressure] * 5)
    assert measured['frames'] == 6
    assert measured['pressure_bar'] == pytest.approx(expected['mean'], rel=1e-3)
    assert measured['pressure_error_bar'] == pytest.approx(expected['block_sem'], rel=1e-2)
    assert measured['pressure_error_bar'] > 0.0
    assert measured['error_method'] == 'block_sem'
    assert measured['pressure_summary']['n'] == 6
    assert measured['pressure_summary']['block_sem'] == measured['pressure_error_bar']
    assert measured['pressure_summary']['autocorr_time_samples'] is not None
    assert measured['pressure_summary']['effective_samples'] is not None
    assert measured['summary'] == measured['pressure_summary']
    assert measured['mass_source'] == str(itp)


def test_a_correlated_series_quotes_the_block_error_not_the_independent_sem(tmp_path):
    """Ten frames with a slow transition: independent samples understate the error a block average sees."""
    excursion = 0.4
    inside = _frame(['B1', 'B2'], [CENTRE_NM, CENTRE_NM])
    outer = _frame(['B1', 'B2'], [BOUNDARY_NM + excursion, BOUNDARY_NM + excursion])
    frames = [inside] * 5 + [outer] * 5
    _write_run(tmp_path, ['B1', 'B2'], [36.0, 36.0], frames, _absolute_walls([[1, 2]]))
    measured = op.measure(tmp_path)

    pressure = PAPER_FORCE_CONSTANT * excursion / 2.0 / AREA_NM2 * op.KJ_MOL_NM2_TO_BAR
    expected = series_summary([0.0] * 5 + [pressure] * 5)
    assert measured['pressure_error_bar'] == pytest.approx(expected['block_sem'], rel=1e-2)
    assert measured['pressure_error_bar'] > expected['sem']


def test_true_masses_come_from_the_manifest_solute_itp_not_atom_name_guesses(tmp_path):
    """C1 heavy and O1 light is the opposite of MDAnalysis' name guesses, and it crosses the wall."""
    names = ['C1', 'O1']
    masses = [100.0, 1.0]
    # True COM: (100*8.0 + 1*7.0)/101 = 7.9901 nm, beyond the upper wall at 7.56234.
    # MDAnalysis name guesses (C 12.011, O 15.999): (12.011*8 + 15.999*7)/28.01 = 7.4306 nm, inside the flat region.
    frame = _frame(names, [8.0, 7.0])
    itp = _write_run(tmp_path, names, masses, [frame], _absolute_walls([[1, 2]]))
    measured = op.measure(tmp_path)

    true_com = (100.0 * 8.0 + 1.0 * 7.0) / 101.0
    expected_force = PAPER_FORCE_CONSTANT * (true_com - BOUNDARY_NM)
    assert measured['upper_force_kj_nm'] == pytest.approx(expected_force, rel=5e-3)
    assert measured['lower_force_kj_nm'] == 0.0
    assert measured['mass_source'] == str(itp)

    guessed = mda.Universe(str(tmp_path / op.STRUCTURE[0]))
    guessed_z = guessed.atoms[[0, 1]].center_of_mass()[2] / 10.0
    assert guessed_z < BOUNDARY_NM
    assert op.wall_force_kj_nm(guessed_z, centre_nm=CENTRE_NM, half_width_nm=HALF_NM,
                               force_constant_kj_mol_nm2=PAPER_FORCE_CONSTANT) == (0.0, 0.0)
    assert measured['upper_force_kj_nm'] > 0.0


def test_reference_relative_walls_subtract_the_reference_bead(tmp_path):
    """A molecule near the box centre in absolute z but beyond the wall relative to the reference bead."""
    excursion = 0.4
    reference_z = 1.0
    molecule_z = reference_z + HALF_NM + excursion
    # Absolute z = 3.92078 nm is inside the old absolute flat region (2.52 .. 7.56); relative to the reference it is
    # 2.92078 nm, which is 0.4 nm beyond the upper wall.
    frames = [_frame(['B1', 'B2', 'REF'], [molecule_z, molecule_z, reference_z])]
    _write_run(tmp_path, ['B1', 'B2', 'REF'], [36.0, 36.0, 36.0], frames,
               _relative_walls([[1, 2]], 3), restraint={'mechanism': 'reference-relative plumed', 'reference_atom': 3})
    measured = op.measure(tmp_path)

    expected_force = PAPER_FORCE_CONSTANT * excursion
    assert measured['wall_layout'] == 'relative'
    assert measured['reference_atom'] == 3
    assert measured['upper_force_kj_nm'] == pytest.approx(expected_force, rel=5e-3)
    assert measured['lower_force_kj_nm'] == 0.0
    assert measured['pressure_bar'] == pytest.approx(
        expected_force / 2.0 / AREA_NM2 * op.KJ_MOL_NM2_TO_BAR, rel=5e-3)
    # The same coordinates read as absolute would sit inside the flat region and measure nothing.
    absolute = mda.Universe(str(tmp_path / op.STRUCTURE[0]))
    absolute_z = absolute.atoms[[0, 1]].center_of_mass()[2] / 10.0
    assert op.wall_force_kj_nm(absolute_z, centre_nm=CENTRE_NM, half_width_nm=HALF_NM,
                               force_constant_kj_mol_nm2=PAPER_FORCE_CONSTANT) == (0.0, 0.0)


def test_wall_kappa_must_agree_with_the_condition_record(tmp_path):
    frame = _frame(['B1', 'B2'], [BOUNDARY_NM + 0.2, BOUNDARY_NM + 0.2])
    _write_run(tmp_path, ['B1', 'B2'], [36.0, 36.0], [frame], _absolute_walls([[1, 2]]),
               condition={'confinement_kj_mol_nm2': 1200.0})
    with pytest.raises(ValueError, match='KAPPA'):
        op.measure(tmp_path)


def test_wall_positions_must_agree_with_the_condition_record(tmp_path):
    frame = _frame(['B1', 'B2'], [BOUNDARY_NM + 0.2, BOUNDARY_NM + 0.2])
    _write_run(tmp_path, ['B1', 'B2'], [36.0, 36.0], [frame], _absolute_walls([[1, 2]]),
               condition={'confinement_nm': HALF_NM + 0.1})
    with pytest.raises(ValueError, match='confinement_nm'):
        op.measure(tmp_path)


def test_absolute_wall_centre_must_agree_with_the_condition_box(tmp_path):
    frame = _frame(['B1', 'B2'], [BOUNDARY_NM + 0.2, BOUNDARY_NM + 0.2])
    _write_run(tmp_path, ['B1', 'B2'], [36.0, 36.0], [frame], _absolute_walls([[1, 2]]),
               condition={'box_nm': [BOX_NM[0], BOX_NM[1], BOX_NM[2] + 1.0]})
    with pytest.raises(ValueError, match='box centre'):
        op.measure(tmp_path)


def test_reference_atom_must_match_the_condition_record(tmp_path):
    frames = [_frame(['B1', 'B2', 'REF'], [5.0, 5.0, 1.0])]
    _write_run(tmp_path, ['B1', 'B2', 'REF'], [36.0, 36.0, 36.0], frames,
               _relative_walls([[1, 2]], 3), restraint={'reference_atom': 4})
    with pytest.raises(ValueError, match='reference'):
        op.measure(tmp_path)


def test_reference_atom_must_be_in_the_trajectory(tmp_path):
    frames = [_frame(['B1', 'B2', 'REF'], [5.0, 5.0, 1.0])]
    _write_run(tmp_path, ['B1', 'B2', 'REF'], [36.0, 36.0, 36.0], frames,
               _relative_walls([[1, 2]], 30), restraint={'reference_atom': 30})
    with pytest.raises(ValueError, match='reference'):
        op.measure(tmp_path)


def test_the_centres_are_the_ones_center_of_mass_reports(tmp_path):
    """The gather/einsum path may only be faster: on uneven molecules with unequal atom masses it must return
    `center_of_mass()`'s own numbers, bit for bit. A padded zero-mass column must not move a sum either."""
    names = ['C1', 'O1', 'C2', 'O2', 'H1', 'C3', 'O3']
    resids = [1, 1, 2, 2, 2, 3, 3]
    groups = [[1, 2], [3, 4, 5], [6, 7]]
    frames = 3
    rng = np.random.default_rng(20261118)
    # Written in nanometres, the unit a .gro field carries: molecule 1 beyond the upper wall, 2 beyond the lower,
    # 3 inside the flat region. The x/y of an atom and the z spread differ, so masses decide the centre.
    nm = rng.uniform(4.5, 5.5, (frames, len(names), 3))
    for molecule, group in enumerate(groups):
        wall_z = (CENTRE_NM + HALF_NM + 0.31, CENTRE_NM - HALF_NM - 0.27, CENTRE_NM)[molecule]
        nm[:, np.asarray(group) - 1, 2] = wall_z + rng.uniform(-.01, .01, (frames, len(group)))
    angstrom = (nm * 10.0).astype(np.float32)
    (tmp_path / 'prod').mkdir()
    lines = ['a synthetic osmotic system\n', f'{len(names):5d}\n']
    for index, (name, resid) in enumerate(zip(names, resids), 1):
        x, y, z = (angstrom[0, index - 1] / 10.0)
        lines.append(f'{resid:5d}{"MOL":<5s}{name:>5s}{index:5d}{x:8.3f}{y:8.3f}{z:8.3f}\n')
    lines.append(f'{BOX_NM[0]:9.5f}{BOX_NM[1]:9.5f}{BOX_NM[2]:9.5f}\n')
    (tmp_path / op.STRUCTURE[0]).write_text(''.join(lines))
    universe = mda.Universe(str(tmp_path / op.STRUCTURE[0]))
    with mda.Writer(str(tmp_path / op.TRAJECTORY[0]), universe.atoms.n_atoms) as writer:
        for frame in angstrom:
            universe.atoms.positions = frame
            writer.write(universe.atoms)
    # True masses: use the same masses as MDAnalysis' name guesses for this oracle test, so the comparison is about
    # the gather/einsum arithmetic rather than about mass guessing (which has its own test above).
    guessed = mda.Universe(str(tmp_path / op.STRUCTURE[0])).atoms.masses
    itp = tmp_path / 'solute.itp'
    itp.write_text('[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n' + ''.join(
        f'{index} SP1r 1 LIG1 B{index:02d} {index} 0.0 {float(mass):g}\n'
        for index, mass in enumerate(guessed, 1)))
    (tmp_path / op.WALLS).write_text(_absolute_walls([[1, 2], [3, 4, 5], [6, 7]]))
    (tmp_path / op.MANIFEST).write_text(json.dumps({
        'dividing_area_nm2': AREA_NM2, 'confinement_nm': HALF_NM,
        'confinement_kj_mol_nm2': PAPER_FORCE_CONSTANT, 'box_nm': list(BOX_NM),
        'paths': {'solute.itp': str(itp)}}))

    measured = op.measure(tmp_path)

    walls = op.read_walls(tmp_path / op.WALLS)
    oracle = mda.Universe(str(tmp_path / op.STRUCTURE[0]), str(tmp_path / op.TRAJECTORY[0]))
    upper, lower = [], []
    for _ in oracle.trajectory:
        for group in walls['molecules']:
            z = oracle.atoms[[index - 1 for index in group]].center_of_mass()[2] / 10.0
            up, down = op.wall_force_kj_nm(z, centre_nm=walls['centre_nm'], half_width_nm=HALF_NM,
                                           force_constant_kj_mol_nm2=2.0 * walls['kappa_kj_mol_nm2'])
            upper.append(up)
            lower.append(down)
    assert measured['frames'] == frames
    assert measured['upper_force_kj_nm'] == pytest.approx(sum(upper) / frames, rel=1e-9, abs=1e-12)
    assert measured['lower_force_kj_nm'] == pytest.approx(sum(lower) / frames, rel=1e-9, abs=1e-12)
    assert measured['force_kj_nm'] == pytest.approx((sum(upper) / frames + sum(lower) / frames) / 2.0,
                                                    rel=1e-9, abs=1e-12)


def test_the_kind_is_registered_in_all_four_places():
    """A kind missing the fourth is accepted by the queue and then produces nothing -- learned here the hard way, so
    the four are asserted together rather than discovered one at a time as each failure surfaces.

    The fourth is the dispatch arm, which used to have no name to look up -- its source was read for the branch, a
    text check that a comment can fool. It is `row.run` now, so the arm is compared with the function it must be.
    """
    from dashboard.analysis import kinds
    from dashboard.analysis.kinds import TABLE

    row = TABLE['osmotic-pressure']
    assert kinds.known('osmotic-pressure') and row.name == 'osmotic-pressure'
    assert list(row.sources) == ['01_simulate/osmotic_condition.json', '01_simulate/plumed.dat',
                                 '01_simulate/index.ndx', '01_simulate/md.mdp',
                                 '01_simulate/solute_restraint.itp', '01_simulate/solvated.gro',
                                 '01_simulate/prod/md_whole.xtc']
    note, units = row.ideal_result, row.units_or_direction
    assert 'bar' in units
    assert 'converged' in note
    # The arm is the function it has to be, compared rather than read out of a source file. A dispatch that names a
    # module the worker cannot import is the failure this catches, and comparing the callable catches it exactly.
    from detergent_validation.analysis.runs import osmotic_pressure
    assert row.run is osmotic_pressure.publish


def _native_run(tmp_path, names, masses, molecules, frames_nm, *, target,
                topology='[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n'
                         '1 SP1r 1 LIG1 B01 1 0.0 36.0\n2 SP1r 1 LIG1 B02 2 0.0 36.0\n'):
    """A complete native-mechanism condition: structure, trajectory, index, mdp, and (for bead) topology."""
    frames_nm = np.asarray(frames_nm, dtype=float)
    total = len(names)
    reference = total
    (tmp_path / 'prod').mkdir(parents=True, exist_ok=True)
    lines = ['a synthetic osmotic system\n', f'{total:5d}\n']
    for index, name in enumerate(names, 1):
        x, y, z = frames_nm[0, index - 1]
        lines.append(f'{1:5d}{"MOL":<5s}{name:>5s}{index:5d}{x:8.3f}{y:8.3f}{z:8.3f}\n')
    lines.append(f'{BOX_NM[0]:9.5f}{BOX_NM[1]:9.5f}{BOX_NM[2]:9.5f}\n')
    structure = tmp_path / op.STRUCTURE[0]
    structure.write_text(''.join(lines))
    universe = mda.Universe(str(structure))
    with mda.Writer(str(tmp_path / op.TRAJECTORY[0]), universe.atoms.n_atoms) as writer:
        for frame in frames_nm:
            universe.atoms.positions = (frame * 10.0).astype(np.float32)
            writer.write(universe.atoms)
    itp = tmp_path / 'solute.itp'
    itp.write_text(topology)
    (tmp_path / op.INDEX).write_text(osmotic.index_groups(
        solute_atoms=range(1, reference), reference_atom=reference,
        solute_molecules=len(molecules)))
    mdps = osmotic_mdp.osmotic_mdps(temperature=308.15, solute_molecules=len(molecules),
                                    restraint_target=target)
    (tmp_path / op.MDP).write_text(mdps['production'])
    if target == 'bead':
        (tmp_path / op.RESTRAINT_TOPOLOGY).write_text(osmotic.solute_restraint_itp(
            topology, confinement_nm=HALF_NM, force_constant=PAPER_FORCE_CONSTANT))
    (tmp_path / op.MANIFEST).write_text(json.dumps({
        'dividing_area_nm2': AREA_NM2, 'confinement_nm': HALF_NM,
        'confinement_kj_mol_nm2': PAPER_FORCE_CONSTANT, 'box_nm': list(BOX_NM),
        'solute_molecules': len(molecules), 'solute_beads': len(names) - 1,
        'paths': {'solute.itp': str(itp)},
        'restraint': {'target': target, 'reference_atom': reference}}))
    return itp


def _masses(template, frames, reference_z=CENTRE_NM):
    """Extend per-atom frames from the solute-only tuple shape with a reference bead at `reference_z`."""
    values = np.asarray(frames, dtype=float)
    total = values.shape[1] + 1
    full = np.empty((values.shape[0], total, 3), dtype=float)
    full[:, :values.shape[1], :] = values
    full[:, :, 0] = 2.0
    full[:, :, 1] = 2.0
    full[:, -1, 2] = reference_z
    return full


def test_native_com_pull_force_uses_true_masses_and_the_reference_bead(tmp_path):
    """Two molecules beyond opposite walls and a reference bead at the box centre: the pull measures each COM
    minus the reference z, and the constant is the native 1000 (not PLUMED's half-value)."""
    excursion = 0.4
    high = CENTRE_NM + HALF_NM + excursion
    deep = CENTRE_NM - HALF_NM - excursion
    # Two beads per molecule with equal mass, so the COM is their mean; the reference is atom 5.
    frames = np.zeros((2, 4, 3), dtype=float)
    frames[:, 0, 2] = high
    frames[:, 1, 2] = high
    frames[:, 2, 2] = deep
    frames[:, 3, 2] = deep
    full = _masses(None, frames)
    _native_run(tmp_path, ['B01', 'B02', 'B01', 'B02', 'REF'], [36.0, 36.0, 36.0, 36.0, 72.0],
                [[1, 2], [3, 4]], full, target='com')
    measured = op.measure(tmp_path)

    assert measured['restraint_target'] == 'com'
    assert measured['wall_layout'] == 'pull'
    assert measured['force_constant_kj_mol_nm2'] == pytest.approx(PAPER_FORCE_CONSTANT)
    assert measured['upper_force_kj_nm'] == pytest.approx(PAPER_FORCE_CONSTANT * excursion, rel=1e-5)
    assert measured['lower_force_kj_nm'] == pytest.approx(PAPER_FORCE_CONSTANT * excursion, rel=1e-5)
    assert measured['symmetry'] == pytest.approx(1.0, rel=1e-4)
    assert measured['reference_atom'] == 5
    assert measured['mass_source'].endswith('solute.itp')


def test_native_com_pull_refuses_a_condition_whose_mdp_constant_disagrees(tmp_path):
    excursion = 0.4
    high = CENTRE_NM + HALF_NM + excursion
    frames = np.zeros((1, 4, 3), dtype=float)
    frames[:, 0:2, 2] = high
    frames[:, 2:4, 2] = CENTRE_NM
    full = _masses(None, frames)
    _native_run(tmp_path, ['B01', 'B02', 'B01', 'B02', 'REF'], [36.0, 36.0, 36.0, 36.0, 72.0],
                [[1, 2], [3, 4]], full, target='com')
    mdp = tmp_path / op.MDP
    mdp.write_text(mdp.read_text().replace('pull-coord1-k        = 1000', 'pull-coord1-k        = 600'))
    with pytest.raises(ValueError, match='condition record'):
        op.measure(tmp_path)


def test_per_bead_wall_force_sums_physical_beads_and_ignores_virtual_sites(tmp_path):
    """A virtual site far outside the slab must not add a wall force; each physical bead contributes its own."""
    excursion = 0.4
    high = CENTRE_NM + HALF_NM + excursion
    deep = CENTRE_NM - HALF_NM - excursion
    # Molecule 1: physical atom 1 beyond the upper wall, atom 2 inside, virtual atom 3 far outside.
    # Molecule 2: physical atom 1 beyond the lower wall, atom 2 inside, virtual atom 3 inside.
    frames = np.zeros((2, 6, 3), dtype=float)
    frames[:, 0, 2] = high
    frames[:, 1, 2] = CENTRE_NM
    frames[:, 2, 2] = 9.0
    frames[:, 3, 2] = deep
    frames[:, 4, 2] = CENTRE_NM
    frames[:, 5, 2] = CENTRE_NM
    full = _masses(None, frames)
    topology = ('[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n'
                '1 SP1r 1 LIG1 B01 1 0.0 36.0\n'
                '2 SP1r 1 LIG1 B02 2 0.0 36.0\n'
                '3 TC4  1 LIG1 B03 3 0.0 0.0\n')
    _native_run(tmp_path, ['B01', 'B02', 'B03', 'B01', 'B02', 'B03', 'REF'],
                [36.0, 36.0, 0.0, 36.0, 36.0, 0.0, 72.0],
                [[1, 2, 3], [4, 5, 6]], full, target='bead', topology=topology)
    measured = op.measure(tmp_path)

    assert measured['restraint_target'] == 'bead'
    assert measured['wall_layout'] == 'layer'
    assert measured['force_constant_kj_mol_nm2'] == pytest.approx(PAPER_FORCE_CONSTANT)
    assert measured['upper_force_kj_nm'] == pytest.approx(PAPER_FORCE_CONSTANT * excursion, rel=1e-5)
    assert measured['lower_force_kj_nm'] == pytest.approx(PAPER_FORCE_CONSTANT * excursion, rel=1e-5)
    assert measured['symmetry'] == pytest.approx(1.0, rel=1e-4)
    # The virtual site would have added ~3.46 kJ/mol/nm (thousands of bar) if counted.
    assert measured['force_kj_nm'] == pytest.approx(PAPER_FORCE_CONSTANT * excursion, rel=1e-5)


def test_per_bead_refuses_a_generated_topology_without_a_physical_beads_restraint(tmp_path):
    frames = np.zeros((1, 4, 3), dtype=float)
    frames[:, :, 2] = CENTRE_NM
    full = _masses(None, frames)
    _native_run(tmp_path, ['B01', 'B02', 'B01', 'B02', 'REF'], [36.0, 36.0, 36.0, 36.0, 72.0],
                [[1, 2], [3, 4]], full, target='bead')
    path = tmp_path / op.RESTRAINT_TOPOLOGY
    lines = path.read_text().splitlines()
    path.write_text('\n'.join(line for line in lines if not line.startswith('1 2 5 ')) + '\n')
    with pytest.raises(ValueError, match='do not cover exactly'):
        op.measure(tmp_path)
