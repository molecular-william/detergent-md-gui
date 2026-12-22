"""The read-only AA starting-guess route for the Optimisation Add composers."""
import MDAnalysis as mda
import numpy as np
from dashboard.models.bonded import parameterization

from tests.harness.support import parameterization_mapping, parameterization_revision

TOPOLOGY = (
    '[ moleculetype ]\nMOL 1\n\n[ atoms ]\n'
    '1 C1 1 MOL B01 1 0 72\n2 C1 1 MOL B02 2 0 72\n'
    '3 C1 1 MOL B03 3 0 72\n4 C1 1 MOL B04 4 0 72\n\n'
    '[ bonds ]\n1 2 1 0.31 5000\n2 3 1 0.31 5000\n3 4 1 0.31 5000\n'
)


def write_mapped(root, name, run_id, frames=120):
    rng = np.random.default_rng(5)
    phis = rng.normal(np.radians(45), np.radians(20), frames)
    positions = np.zeros((frames, 4, 3), dtype=np.float32)
    positions[:, 1, 0] = 0.31 + rng.normal(0.0, 0.02, frames)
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
    directory = root / f'{name}--{run_id}' / '2_mapping'
    directory.mkdir(parents=True, exist_ok=True)
    universe.atoms.write(str(directory / 'mapped.gro'))
    universe.trajectory = mda.coordinates.memory.MemoryReader(positions, order='fac')
    with mda.Writer(str(directory / 'mapped.xtc'), n_atoms=4) as writer:
        for _ in universe.trajectory:
            writer.write(universe.atoms)


def stored_record(dashboard):
    candidate = parameterization_mapping(name='Guess model',
                                         beads=[{'name': f'B{index:02d}'} for index in range(1, 5)])
    name = parameterization.address(candidate)
    item = parameterization.save(candidate, parameterization_revision(
        topology=TOPOLOGY, terms={'bonds': 3, 'angles': 0, 'dihedrals': 0}))
    write_mapped(parameterization.work_root(), name, 'a54ac8f64710')
    return name, item


def test_the_route_returns_a_labelled_bond_guess_from_the_stored_mapped_frames(dashboard):
    name, item = stored_record(dashboard)
    response = dashboard.client.get(
        f'/api/parameterization/optimisation/{name}/starting-guess',
        query_string={'revision': 1, 'kind': 'bond', 'beads': 'B01,B02'})

    assert response.status_code == 200, response.get_json()
    answer = response.get_json()
    assert answer['available'] is True and answer['kind'] == 'bond'
    assert answer['beads'] == ['B01', 'B02']
    assert answer['frames'] == 120 and answer['frames_total'] == 120
    assert answer['temperature_k'] == 300.0
    assert answer['sigma_nm'] > 0 and answer['force_constant_kj_mol_nm2'] > 0
    assert parameterization.one(name)['revisions'][0] == item, 'the route writes nothing'


def test_the_route_returns_one_labelled_dihedral_guess_and_refuses_bad_requests(dashboard):
    name, _item = stored_record(dashboard)
    response = dashboard.client.get(
        f'/api/parameterization/optimisation/{name}/starting-guess',
        query_string={'revision': 1, 'kind': 'dihedral', 'beads': 'B01,B02,B03,B04'})
    assert response.status_code == 200
    answer = response.get_json()
    assert answer['available'] is True and answer['kind'] == 'dihedral'
    assert 1 <= answer['multiplicity'] <= 6
    assert -180 <= answer['phase_deg'] <= 180

    bad_kind = dashboard.client.get(
        f'/api/parameterization/optimisation/{name}/starting-guess',
        query_string={'revision': 1, 'kind': 'angle', 'beads': 'B01,B02'})
    assert bad_kind.status_code == 400
    bad_bead = dashboard.client.get(
        f'/api/parameterization/optimisation/{name}/starting-guess',
        query_string={'revision': 1, 'kind': 'bond', 'beads': 'B01,B99'})
    assert bad_bead.status_code == 400
    assert 'No bead named B99' in bad_bead.get_json()['error']
    missing = dashboard.client.get(
        '/api/parameterization/optimisation/no-such-model/starting-guess',
        query_string={'revision': 1, 'kind': 'bond', 'beads': 'B01,B02'})
    assert missing.status_code == 404
