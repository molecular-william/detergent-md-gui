"""The New run preview API: status codes, the JSON contract, and the AA and CG happy paths."""
import json
from pathlib import Path

import pytest
from dashboard.execution.adapters import box_geometry
from dashboard.models.bonded import parameterization

from tests.harness.support import parameterization_revision

CANDIDATE_FILE = 'mapping_candidate_cam.json'
CANDIDATE_NAME = 'CAM_CG_20261021'
BOB = ('B01', 'B02')
AA_POSITIONS = [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.2, 0.0, 0.0], [0.3, 0.0, 0.0], [0.4, 0.0, 0.0]]
CG_POSITIONS = [[5.0, 2.0, -1.0], [5.4, 2.1, -0.8]]
CG_TOPOLOGY = ('[ moleculetype ]\nMOL 1\n\n[ atoms ]\n'
               '1 SP1 1 MOL B01 1 0 54\n2 TC4 1 MOL B02 2 0 36\n\n'
               '[ bonds ]\n1 2 1 0.30 5000\n')


def write_molecule(root, positions):
    folder = Path(root) / 'molecules/Swiss-Param/CAM'
    folder.mkdir(parents=True)
    names = ['C1', 'C2', 'C3', 'C4', 'H1']
    atoms = '\n'.join(f'{index} CT 1 LIG {name} {index} 0 12.011'
                       for index, name in enumerate(names, 1))
    bonds = '\n'.join(f'{index} {index + 1} 1 0.15 1000' for index in range(1, len(names)))
    (folder / 'molecule.itp').write_text(
        f'[ moleculetype ]\nLIG 1\n\n[ atoms ]\n{atoms}\n\n[ bonds ]\n{bonds}\n')
    gro = ['molecule', str(len(names))]
    for index, (name, position) in enumerate(zip(names, positions), 1):
        gro.append(f'{1:5d}{"LIG":<5}{name:>5}{index:5d}'
                   + ''.join(f'{float(value):8.3f}' for value in position))
    gro.append('1 1 1')
    (folder / 'molecule.gro').write_text('\n'.join(gro) + '\n')
    (folder / 'metadata.json').write_text(json.dumps({
        'name': 'CAM', 'molecule_type': 'LIG', 'net_charge': 0,
        'force_field': 'charmm36-jul2022.ff', 'water_model': 'tip3p'}))


def mapped_frame(positions):
    vectors = box_geometry.cell('dodecahedron', [4.0, 4.0, 4.0])['vectors']
    order = [vectors[0][0], vectors[1][1], vectors[2][2],
             vectors[0][1], vectors[0][2], vectors[1][0], vectors[1][2], vectors[2][0], vectors[2][1]]
    lines = ['mapped frame', str(len(positions))]
    for index, (name, position) in enumerate(zip(BOB, positions), 1):
        lines.append(f'{1:5d}{"MOL":<5}{name:>5}{index:5d}'
                     + ''.join(f'{float(value):8.3f}' for value in position))
    lines.append(' '.join(f'{value:.5f}' for value in order))
    return '\n'.join(lines) + '\n'


def write_candidate(dashboard):
    folder = dashboard.paths.workspace / 'mapping_drafts'
    folder.mkdir(parents=True, exist_ok=True)
    data = {'name': CANDIDATE_NAME,
            'beads': [{'name': 'B01', 'size': 'T', 'atoms': [1, 2], 'type': 'TC4'},
                      {'name': 'B02', 'size': 'T', 'atoms': [3, 4], 'type': 'TC4'}],
            'rings': [], 'connections': [['B01', 'B02']],
            'molecule_id': 'CAM',
            'molecule_snapshot': {'molecule_id': 'CAM', 'family': 'Swiss-Param'}}
    (folder / CANDIDATE_FILE).write_text(json.dumps(data))
    return data


@pytest.fixture
def workspace(dashboard, tmp_path, monkeypatch):
    """A molecule tree and mapping store this test owns; the coordinator's ROOT points at it."""
    root = tmp_path / 'root'
    monkeypatch.setattr(dashboard.coordinator, 'ROOT', root)
    write_molecule(root, AA_POSITIONS)
    dashboard.coordinator.database().replace([])
    return root


def saved_cg(dashboard, tmp_path, monkeypatch):
    root = tmp_path / 'root'
    # The manager is already pointed by the fixture; this helper is called inside the test.
    candidate = write_candidate(dashboard)
    work = tmp_path / 'work'
    (work / '2_mapping').mkdir(parents=True)
    (work / '2_mapping/mapped.gro').write_text(mapped_frame(CG_POSITIONS))
    (work / '2_mapping/mapped.xtc').write_bytes(b'fixture')
    parameterization.save(candidate, parameterization_revision(topology=CG_TOPOLOGY), work=work)
    return root


def test_aa_preview_returns_the_atom_scene_and_box_contract(dashboard, workspace):
    response = dashboard.client.get('/api/new-run/preview',
                                    query_string={'run_type': 'aa_only', 'molecule_id': 'CAM'})
    assert response.status_code == 200
    body = response.get_json()
    assert set(body) == {'run_type', 'mode', 'available', 'message', 'scene', 'box', 'solute',
                         'warnings', 'notes'}
    assert body['run_type'] == 'aa_only' and body['mode'] == 'aa'
    assert body['available'] is True and body['message'] == ''
    assert body['warnings'] == [] and body['notes'] == []
    assert set(body['scene']) == {'kind', 'pdb', 'atom_count', 'bead_count', 'span_nm', 'elements'}
    assert body['scene']['kind'] == 'atoms' and body['scene']['atom_count'] == 5
    assert body['scene']['bead_count'] is None
    assert body['scene']['elements'] == ['C', 'H']
    assert len([line for line in body['scene']['pdb'].splitlines() if line.startswith('ATOM')]) == 5
    assert 'CONECT' in body['scene']['pdb']
    assert set(body['box']) == {'shape', 'vectors_nm', 'lengths_nm', 'minimum_image_nm', 'origin_nm',
                                'edge_nm'}
    assert body['box']['shape'] == 'cubic'
    assert body['box']['edge_nm'] == 2.5 and body['box']['minimum_image_nm'] == 2.5
    assert body['box']['origin_nm'] == pytest.approx([-1.25, -1.25, -1.25])
    assert body['solute'] == {'molecule_id': 'CAM', 'family': 'Swiss-Param', 'label': 'CAM',
                              'revision': None, 'starting_coordinates': None}


def test_aa_preview_reports_a_box_warning_as_a_200_answer(dashboard, workspace):
    response = dashboard.client.get('/api/new-run/preview',
                                    query_string={'run_type': 'aa_only', 'molecule_id': 'CAM',
                                                  'box_nm': '2.4'})
    assert response.status_code == 200
    body = response.get_json()
    assert body['available'] is True
    assert any('cannot hold a 1.2 nm cut-off' in sentence for sentence in body['warnings'])


def test_cg_preview_returns_the_hashed_revision_scene_and_box(dashboard, workspace, tmp_path, monkeypatch):
    saved_cg(dashboard, tmp_path, monkeypatch)
    response = dashboard.client.get('/api/new-run/preview', query_string={
        'run_type': 'cg', 'molecule_id': 'CAM',
        'parameterization': json.dumps({'kind': 'revision', 'mapping_candidate': CANDIDATE_FILE,
                                        'revision': 1, 'starting_coordinates': 'stored'})})
    assert response.status_code == 200, response.get_data(as_text=True)
    body = response.get_json()
    assert body['run_type'] == 'cg' and body['mode'] == 'cg'
    assert body['available'] is True and body['message'] == ''
    assert body['warnings'] == [] and body['notes'] == []
    assert body['scene']['kind'] == 'beads' and body['scene']['bead_count'] == 2
    assert body['scene']['elements'] == ['C']
    assert [line[17:20].strip() for line in body['scene']['pdb'].splitlines() if line.startswith('HETATM')] ==         ['S', 'T']
    assert body['box']['shape'] == 'dodecahedron'
    assert body['box']['minimum_image_nm'] == pytest.approx(4.0)
    assert body['box']['edge_nm'] == pytest.approx(4.0)
    assert body['solute'] == {'molecule_id': 'CAM', 'family': 'Swiss-Param',
                              'label': f'{CANDIDATE_NAME} · revision 1',
                              'revision': 1, 'starting_coordinates': 'stored'}

    individual = dashboard.client.get('/api/new-run/preview', query_string={
        'run_type': 'cg', 'molecule_id': 'CAM', 'parameterization_kind': 'revision',
        'mapping_candidate': CANDIDATE_FILE, 'revision': '1', 'starting_coordinates': 'stored'})
    assert individual.status_code == 200, individual.get_data(as_text=True)
    assert individual.get_json()['available'] is True


def test_cg_preview_remap_note_and_reference_unavailable_state(dashboard, workspace, tmp_path, monkeypatch):
    saved_cg(dashboard, tmp_path, monkeypatch)
    remap = dashboard.client.get('/api/new-run/preview', query_string={
        'run_type': 'cg', 'molecule_id': 'CAM',
        'parameterization': json.dumps({'kind': 'revision', 'mapping_candidate': CANDIDATE_FILE,
                                        'revision': 1, 'starting_coordinates': 'remap'})})
    assert remap.status_code == 200
    body = remap.get_json()
    assert body['available'] is True and body['warnings'] == []
    assert body['notes'] and 're-maps the AA reference' in body['notes'][0]

    reference = dashboard.client.get('/api/new-run/preview', query_string={
        'run_type': 'cg', 'molecule_id': 'CAM',
        'parameterization': json.dumps({'kind': 'reference', 'sugar_entry': 'SUCR'})})
    assert reference.status_code == 200
    unavailable = reference.get_json()
    assert unavailable['available'] is False
    assert 'only for a saved parameterization revision' in unavailable['message']
    assert unavailable['scene'] is None and unavailable['box'] is None


@pytest.mark.parametrize('query,phrase', [
    ({}, "run_type must be 'aa_only' or 'cg'"),
    ({'run_type': 'pdc', 'molecule_id': 'CAM'}, "run_type must be 'aa_only' or 'cg'"),
    ({'run_type': 'aa_only'}, 'molecule_id is required'),
    ({'run_type': 'aa_only', 'molecule_id': 'CAM', 'box_shape': 'icosahedron'}, 'unknown box shape'),
    ({'run_type': 'aa_only', 'molecule_id': 'CAM', 'box_nm': 'wide'}, 'box_nm must be numeric'),
    ({'run_type': 'aa_only', 'molecule_id': 'CAM', 'rlist': '0.01'}, 'rlist must be between'),
    ({'run_type': 'aa_only', 'molecule_id': 'NOWHERE'}, 'not installed under a parametrization family'),
    ({'run_type': 'cg', 'molecule_id': 'CAM', 'parameterization': 'not json'},
     'parameterization must be a JSON object'),
    ({'run_type': 'cg', 'molecule_id': 'CAM', 'parameterization': '[1]'},
     'parameterization must be a JSON object'),
    ({'run_type': 'cg', 'molecule_id': 'CAM', 'parameterization_kind': 'other'},
     'parameterization.kind must be revision, reference, composition or imported'),
    ({'run_type': 'cg', 'molecule_id': 'CAM',
      'parameterization': json.dumps({'kind': 'revision', 'mapping_candidate': 'missing.json'})},
     'Selected mapping is unavailable'),
])
def test_a_bad_preview_request_is_a_400(dashboard, workspace, query, phrase):
    response = dashboard.client.get('/api/new-run/preview', query_string=query)
    assert response.status_code == 400, response.get_data(as_text=True)
    assert phrase in response.get_json()['error']
