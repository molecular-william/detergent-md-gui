"""The LINCS warning reader: the log's atom numbers, the written frame, and the neighbourhood it measures."""
from __future__ import annotations

import pytest
from dashboard.analysis.runs import lincs

LOG = """Step 768688, time 23060.6 (ps)  LINCS WARNING
relative constraint deviation after LINCS:
rms 0.013671, max 0.490974 (between atoms 2 and 3)
bonds that rotated more than 30 degrees:
 atom 1 atom 2  angle  previous, current, constraint length
    1    2   42.3    0.3301   0.4920      0.3300
    2    3   70.5    0.3301   0.4920      0.3300
    2    3   70.5    0.3301   0.4920      0.3300

Step 768689, time 23060.7 (ps)  LINCS WARNING
relative constraint deviation after LINCS:
rms 19.1, max 371.9 (between atoms 2 and 3)
bonds that rotated more than 30 degrees:
 atom 1 atom 2  angle  previous, current, constraint length
    2    3   126.7    0.4920 114.6050      0.3300
Wrote pdb files with previous and current coordinates

Fatal error:
Too many LINCS warnings (1556)
"""


def pdb(positions, box=None):
    lines = []
    if box is not None:
        a, b, c = box
        lines.append(f'CRYST1{a:9.3f}{b:9.3f}{c:9.3f}{90.0:7.2f}{90.0:7.2f}{90.0:7.2f} P 1           1')
    for serial, (name, residue, resid, xyz) in enumerate(positions, 1):
        x, y, z = xyz
        lines.append(f'ATOM  {serial:5d} {name:>4s} {residue:>3s} A{resid:4d}    '
                     f'{x:8.3f}{y:8.3f}{z:8.3f}  1.00  0.00')
    return '\n'.join(lines) + '\n'


POSITIONS = [('BB', 'LEU', 162, (0.0, 0.0, 0.0)), ('BB', 'PHE', 163, (3.3, 0.0, 0.0)),
             ('BB', 'GLU', 164, (6.6, 0.0, 0.0)), ('SC1', 'GLU', 164, (6.6, 3.0, 0.0)),
             ('BB', 'ASP', 165, (8.5, 0.0, 0.0)), ('W', 'W', 1, (5.3, 3.0, 0.0))]


def test_a_warning_block_keeps_its_pair_and_one_row_per_bond():
    warnings = lincs.warnings_from_log(LOG)

    assert [warning['step'] for warning in warnings] == [768688, 768689]
    first = warnings[0]
    assert first['max_deviation'] == pytest.approx(0.490974)
    assert first['atoms'] == [2, 3]
    assert len(first['bonds']) == 2, 'the repeated bond line is one bond'
    assert first['bonds'][1]['current_nm'] == pytest.approx(0.4920)
    assert lincs.fatal_warnings(LOG) == 1556


def test_the_written_frame_names_the_atoms_the_warning_names(tmp_path):
    stage = tmp_path / 'stages' / '06_assessment'
    stage.mkdir(parents=True)
    (stage / 'step768689b.pdb').write_text(pdb(POSITIONS))
    (stage / 'step768689c.pdb').write_text(pdb(POSITIONS))
    warning = lincs.warnings_from_log(LOG)[1]

    frames = lincs.frames_for(stage, warning['step'])
    assert set(frames) == {'initial', 'constrained'}
    atoms = lincs.read_pdb(frames['initial'])
    named = lincs.identities(atoms, [2, 3, 5])

    assert named[2]['residue'] == 'PHE' and named[2]['residue_id'] == '163'
    assert named[5]['name'] == 'BB' and named[5]['residue'] == 'ASP'
    assert lincs.frames_for(stage, 768688) == {}, 'a step with no written pair reports none'


def frame_with_bond_2_3(separation_angstrom):
    """Three atoms whose 2-3 distance is the number a warning prints, in angstroms."""
    return pdb([('BB', 'LEU', 162, (0.0, 0.0, 0.0)), ('BB', 'PHE', 163, (3.3, 0.0, 0.0)),
                ('BB', 'GLU', 164, (3.3 + separation_angstrom, 0.0, 0.0))])


def test_an_osmotic_stage_uses_a_lone_condition_frame(tmp_path):
    stage = tmp_path / 'stages' / '01_simulate'
    condition = stage / 'conditions' / '00_0.5molal'
    condition.mkdir(parents=True)
    (condition / 'step768689b.pdb').write_text(pdb(POSITIONS))
    (condition / 'step768689c.pdb').write_text(pdb(POSITIONS))
    warning = lincs.warnings_from_log(LOG)[1]

    frames = lincs.frames_for(stage, warning['step'], bonds=warning['bonds'])

    assert frames == {'initial': condition / 'step768689b.pdb',
                      'constrained': condition / 'step768689c.pdb'}


def test_conditions_sharing_a_step_are_separated_by_the_warnings_own_bond_lengths(tmp_path):
    stage = tmp_path / 'stages' / '01_simulate'
    expected = stage / 'conditions' / '00_0.5molal'
    other = stage / 'conditions' / '01_1molal'
    for directory, separation in ((expected, 4.92), (other, 4.0)):
        directory.mkdir(parents=True)
        frame = frame_with_bond_2_3(separation)
        (directory / 'step768689b.pdb').write_text(frame)
        (directory / 'step768689c.pdb').write_text(frame)
    warning = lincs.warnings_from_log(LOG)[1]

    assert lincs.frames_for(stage, warning['step']) == {}, 'a shared step alone does not choose a condition'
    frames = lincs.frames_for(stage, warning['step'], bonds=warning['bonds'])

    assert frames['initial'] == expected / 'step768689b.pdb'
    assert frames['constrained'] == expected / 'step768689c.pdb'


def test_conditions_that_both_match_the_warning_do_not_guess(tmp_path):
    stage = tmp_path / 'stages' / '01_simulate'
    for name in ('00_0.5molal', '01_1molal'):
        directory = stage / 'conditions' / name
        directory.mkdir(parents=True)
        (directory / 'step768689b.pdb').write_text(frame_with_bond_2_3(4.92))
    warning = lincs.warnings_from_log(LOG)[1]

    assert lincs.frames_for(stage, warning['step'], bonds=warning['bonds']) == {}


def test_a_bond_across_the_periodic_boundary_still_selects_its_condition(tmp_path):
    stage = tmp_path / 'stages' / '01_simulate'
    expected = stage / 'conditions' / '00_0.5molal'
    other = stage / 'conditions' / '01_1molal'
    for directory, third in ((expected, 96.08), (other, 50.0)):
        directory.mkdir(parents=True)
        frame = pdb([('BB', 'LEU', 162, (0.0, 0.0, 0.0)), ('BB', 'PHE', 163, (1.0, 0.0, 0.0)),
                     ('BB', 'GLU', 164, (third, 0.0, 0.0))], box=(100.0, 100.0, 100.0))
        (directory / 'step768689b.pdb').write_text(frame)
    warning = lincs.warnings_from_log(LOG)[1]

    frames = lincs.frames_for(stage, warning['step'], bonds=warning['bonds'])

    assert frames['initial'] == expected / 'step768689b.pdb'


def test_a_symlinked_condition_directory_is_not_read(tmp_path):
    outside = tmp_path / 'outside'
    outside.mkdir()
    (outside / 'step768689b.pdb').write_text(pdb(POSITIONS))
    stage = tmp_path / 'stages' / '01_simulate'
    (stage / 'conditions').mkdir(parents=True)
    (stage / 'conditions' / '00_0.5molal').symlink_to(outside, target_is_directory=True)

    assert lincs.frames_for(stage, 768689) == {}


def test_the_neighbourhood_marks_the_short_contact_and_keeps_bonds_separate():
    # Build the same frame the route reads, without a file: the reader is one function over a mapping.
    atoms = {serial: {'serial': serial, 'name': name, 'residue': residue, 'residue_id': str(resid),
                      'position_nm': [value / 10 for value in xyz]}
             for serial, (name, residue, resid, xyz) in enumerate(POSITIONS, 1)}
    warning = lincs.warnings_from_log(LOG)[1]

    rows = lincs.neighbours(atoms, warning['atoms'], warning['bonds'])

    short = [row for row in rows if row['short']]
    assert short, rows
    assert short[0]['atom'] in (2, 3) and short[0]['other'] == 5
    assert short[0]['distance_nm'] == pytest.approx(0.19, abs=0.01)
    kinds = {(row['atom'], row['other']): row['kind'] for row in rows}
    assert kinds[(2, 3)] == 'bonded'
    assert kinds[(2, 6)] == 'solvent'


def test_a_split_pair_is_measured_across_the_frames_periodic_boundary(tmp_path):
    path = tmp_path / 'step50b.pdb'
    path.write_text(pdb([('B01', 'LIG', 1, (1.0, 50.0, 50.0)), ('B02', 'LIG', 2, (99.0, 50.0, 50.0))],
                        box=(100.0, 100.0, 100.0)))
    atoms = lincs.read_pdb(path)

    rows = lincs.neighbours(atoms, [1, 2], [], cutoff_nm=1.0)

    assert atoms.box_vectors_nm is not None
    assert rows and rows[0]['distance_nm'] == pytest.approx(0.2)
