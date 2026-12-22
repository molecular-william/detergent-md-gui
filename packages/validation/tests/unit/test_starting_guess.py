"""AA starting guesses read the revision's stored mapped frames and label what they measured."""
import MDAnalysis as mda
import numpy as np
import pytest
from dashboard.analysis.runs import R_GAS
from detergent_validation.models import starting_guess

TOPOLOGY = (
    '[ moleculetype ]\nMOL 1\n\n[ atoms ]\n'
    '1 C1 1 MOL B01 1 0 72\n2 C1 1 MOL B02 2 0 72\n'
    '3 C1 1 MOL B03 3 0 72\n4 C1 1 MOL B04 4 0 72\n\n'
    '[ bonds ]\n1 2 1 0.31 5000\n2 3 1 0.31 5000\n3 4 1 0.31 5000\n'
)
REVISION = {'topology': TOPOLOGY, 'aa_reference': {'run_id': 'aa123', 'temperature_k': 300.0},
            'options': {'temperature_k': 300.0}}


def write_mapped(root, identifier='model', frames=240):
    rng = np.random.default_rng(11)
    phis = rng.normal(np.radians(60), np.radians(20), frames)
    x2 = 0.31 + rng.normal(0.0, 0.02, frames)
    positions = np.zeros((frames, 4, 3), dtype=np.float32)
    positions[:, 0] = (0.0, 0.0, 0.0)
    positions[:, 1, 0] = x2
    positions[:, 2] = (0.31, 0.3, 0.0)
    positions[:, 3, 0] = 0.31 + 0.2 * np.cos(phis)
    positions[:, 3, 1] = 0.3
    positions[:, 3, 2] = 0.2 * np.sin(phis)
    positions *= 10.0
    universe = mda.Universe.empty(4, trajectory=True)
    universe.add_TopologyAttr('name', ['B01', 'B02', 'B03', 'B04'])
    universe.add_TopologyAttr('resname', ['LIG'])
    universe.add_TopologyAttr('resid', [1])
    universe.atoms.positions = positions[0]
    universe.dimensions = np.array([10.0, 10.0, 10.0, 90.0, 90.0, 90.0], dtype=np.float32)
    directory = root / f'{identifier}--aa123' / '2_mapping'
    directory.mkdir(parents=True, exist_ok=True)
    universe.atoms.write(str(directory / 'mapped.gro'))
    universe.trajectory = mda.coordinates.memory.MemoryReader(positions, order='fac')
    with mda.Writer(str(directory / 'mapped.xtc'), n_atoms=4) as writer:
        for _ in universe.trajectory:
            writer.write(universe.atoms)
    return directory


def test_a_bond_guess_reports_the_aa_mean_width_and_equipartition_constant(tmp_path, monkeypatch):
    write_mapped(tmp_path)
    monkeypatch.setattr(starting_guess.parameterization, 'work_root', lambda: tmp_path)
    answer = starting_guess.guess_for_revision('model', REVISION, 'bond', ['B01', 'B02'])

    assert answer['available'] is True
    assert answer['kind'] == 'bond' and answer['beads'] == ['B01', 'B02']
    assert answer['frames'] == 240 and answer['frames_total'] == 240
    assert answer['temperature_k'] == 300.0
    assert answer['sigma_nm'] > 0
    assert answer['force_constant_kj_mol_nm2'] == pytest.approx(
        R_GAS * 300.0 / 1000.0 / answer['sigma_nm'] ** 2)
    assert answer['length_nm'] == pytest.approx(0.31, abs=0.02)


def test_a_dihedral_guess_is_one_labelled_aa_term(tmp_path, monkeypatch):
    write_mapped(tmp_path)
    monkeypatch.setattr(starting_guess.parameterization, 'work_root', lambda: tmp_path)
    answer = starting_guess.guess_for_revision('model', REVISION, 'dihedral',
                                               ['B01', 'B02', 'B03', 'B04'])
    assert answer['available'] is True
    assert answer['kind'] == 'dihedral'
    assert answer['frames'] == 240
    assert 1 <= answer['multiplicity'] <= 6
    assert -180 <= answer['phase_deg'] <= 180
    assert answer['force_constant_kj_mol'] >= 0


def test_a_missing_mapped_trajectory_is_an_unavailable_state_not_a_crash(tmp_path, monkeypatch):
    monkeypatch.setattr(starting_guess.parameterization, 'work_root', lambda: tmp_path)
    answer = starting_guess.guess_for_revision('model', REVISION, 'bond', ['B01', 'B02'])
    assert answer == {'available': False, 'kind': 'bond', 'beads': ['B01', 'B02'],
                      'reason': 'The mapped AA trajectory for this revision is not stored under its fit directory'}


def test_an_unknown_bead_and_a_missing_aa_reference_are_refused_or_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(starting_guess.parameterization, 'work_root', lambda: tmp_path)
    with pytest.raises(ValueError, match='No bead named B99'):
        starting_guess.guess_for_revision('model', REVISION, 'bond', ['B01', 'B99'])
    with pytest.raises(ValueError, match='needs 4 distinct bead names'):
        starting_guess.guess_for_revision('model', REVISION, 'dihedral', ['B01', 'B02'])
    no_reference = {**REVISION, 'aa_reference': None}
    answer = starting_guess.guess_for_revision('model', no_reference, 'bond', ['B01', 'B02'])
    assert answer['available'] is False and 'no AA reference' in answer['reason']
