"""The New run preview model: AA centring/PDB/warnings and the CG revision's stored, hashed frame."""
import json
from pathlib import Path

import pytest
from dashboard.execution.adapters import box_geometry
from dashboard.models import new_run_preview
from dashboard.models.bonded import parameterization

from tests.harness.support import parameterization_mapping, parameterization_revision

BEADS = ('B01', 'B02', 'B03', 'B04', 'B05')
SIZES = ('S', 'S', 'S', 'T', 'R')
FAMILY_CODES = (3, 2, 4, 1, 0)
TOPOLOGY = ('[ moleculetype ]\nMOL 1\n\n[ atoms ]\n'
            '1 SP1 1 MOL B01 1 0 54\n2 SN6 1 MOL B02 2 0 54\n3 SQ1 1 MOL B03 3 0 54\n'
            '4 TC4 1 MOL B04 4 0 36\n5 BB 1 MOL B05 5 0 72\n\n'
            '[ bonds ]\n1 2 1 0.30 5000\n3 4 1 0.31 5000\n\n'
            '[ constraints ]\n1 5 1 0.50\n')
PRISTINE = [[5.0, 2.0, -1.0], [5.2, 2.1, -0.9], [5.4, 1.9, -0.8], [5.6, 2.2, -1.1], [5.8, 2.0, -0.7]]


def molecule(root, positions, *, names=None, molecule_id='CAM'):
    """A minimal atomistic molecule version: an ITP, its coordinates and metadata, under `root/molecules`."""
    names = list(names or ['C1', 'C2', 'C3', 'C4', 'H1'])
    folder = Path(root) / 'molecules' / 'Swiss-Param' / molecule_id
    folder.mkdir(parents=True)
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
        'name': molecule_id, 'molecule_type': 'LIG', 'net_charge': 0,
        'force_field': 'charmm36-jul2022.ff', 'water_model': 'tip3p'}))
    return folder


def pdb_records(text, prefix):
    return [line for line in text.splitlines() if line.startswith(prefix)]


def pdb_element(lines):
    return {line[76:78].strip() for line in lines}


def pdb_coordinates(lines):
    return [[float(line[30:38]), float(line[38:46]), float(line[46:54])] for line in lines]


def box_line(shape='dodecahedron', d=4.0):
    vectors = box_geometry.cell(shape, [d, d, d])['vectors']
    order = [vectors[0][0], vectors[1][1], vectors[2][2],
             vectors[0][1], vectors[0][2], vectors[1][0], vectors[1][2], vectors[2][0], vectors[2][1]]
    return ' '.join(f'{value:.5f}' for value in order)


def mapped_frame(positions, shape='dodecahedron', d=4.0):
    lines = ['mapped frame', str(len(positions))]
    for index, (name, position) in enumerate(zip(BEADS, positions), 1):
        lines.append(f'{1:5d}{"MOL":<5}{name:>5}{index:5d}'
                     + ''.join(f'{float(value):8.3f}' for value in position))
    lines.append(box_line(shape, d))
    return '\n'.join(lines) + '\n'


def saved_revision(tmp_path, mapping=None, *, positions=PRISTINE, topology=TOPOLOGY, with_work=True,
                   starting=None):
    """Save one revision through the store, optionally with its hashed `mapped.gro`/`mapped.xtc`."""
    mapping = mapping or parameterization_mapping(name='DDM_CG_20261021',
                                                  beads=[{'name': name} for name in BEADS])
    work = None
    if with_work:
        work = tmp_path / 'work'
        (work / '2_mapping').mkdir(parents=True)
        (work / '2_mapping/mapped.gro').write_text(mapped_frame(positions))
        (work / '2_mapping/mapped.xtc').write_bytes(b'not-read-by-the-preview')
    revision = parameterization.save(mapping, parameterization_revision(topology=topology), work=work)
    request = {'kind': 'revision', 'revision': None, 'starting_coordinates': starting or 'stored'}
    return mapping, revision, request


def test_aa_preview_writes_every_atom_centred_with_real_elements_and_the_topology_bonds(tmp_path):
    root = tmp_path / 'root'
    positions = [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.2, 0.0, 0.0], [0.3, 0.0, 0.0], [0.4, 0.0, 0.0]]
    molecule(root, positions)
    preview = new_run_preview.aa_preview(root, 'CAM')

    assert preview['run_type'] == 'aa_only' and preview['mode'] == 'aa'
    assert preview['available'] is True and preview['message'] == ''
    assert preview['warnings'] == [] and preview['notes'] == []
    scene = preview['scene']
    assert scene['kind'] == 'atoms' and scene['atom_count'] == 5 and scene['bead_count'] is None
    atoms = pdb_records(scene['pdb'], 'ATOM')
    assert len(atoms) == 5, 'hydrogens are written too'
    assert pdb_element(atoms) == {'C', 'H'}
    assert len(pdb_records(scene['pdb'], 'CONECT')) == 4
    coordinates = pdb_coordinates(atoms)
    for axis in range(3):
        assert sum(point[axis] for point in coordinates) / len(coordinates) == pytest.approx(0.0, abs=1e-3)
    assert scene['span_nm'] == pytest.approx([0.4, 0.0, 0.0])
    assert scene['elements'] == ['C', 'H']
    box = preview['box']
    assert box['shape'] == 'cubic'
    assert box['vectors_nm'] == [[2.5, 0.0, 0.0], [0.0, 2.5, 0.0], [0.0, 0.0, 2.5]]
    assert box['lengths_nm'] == [2.5, 2.5, 2.5]
    assert box['minimum_image_nm'] == 2.5 and box['edge_nm'] == 2.5
    assert box['origin_nm'] == pytest.approx([-1.25, -1.25, -1.25])
    assert preview['solute'] == {'molecule_id': 'CAM', 'family': 'Swiss-Param', 'label': 'CAM',
                                 'revision': None, 'starting_coordinates': None}


def test_aa_preview_defaults_leave_no_warning_while_a_too_small_box_warns(tmp_path):
    root = tmp_path / 'root'
    small = [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.2, 0.0, 0.0], [0.3, 0.0, 0.0], [0.4, 0.0, 0.0]]
    molecule(root, small)
    assert new_run_preview.aa_preview(root, 'CAM')['warnings'] == []

    # The reviewed AA cut-offs are 1.2 nm, so the strict half-box rule refuses a 2.4 nm edge. The molecule's own
    # half-edge fit check stays admission's job (aa_box.check_fit); this route's warning is the cut-off one the
    # draft's Queue gate names.
    preview = new_run_preview.aa_preview(root, 'CAM', box_nm='2.4')
    assert preview['available'] is True
    warnings = preview['warnings']
    assert any('cannot hold a 1.2 nm cut-off' in sentence for sentence in warnings), warnings
    assert len(warnings) == 1, 'each distinct refusal is one sentence'


def test_aa_preview_refuses_an_unknown_shape_or_numeric_value(tmp_path):
    root = tmp_path / 'root'
    molecule(root, [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.2, 0.0, 0.0], [0.3, 0.0, 0.0], [0.4, 0.0, 0.0]])
    with pytest.raises(ValueError, match='unknown box shape'):
        new_run_preview.aa_preview(root, 'CAM', box_shape='icosahedron')
    with pytest.raises(ValueError, match='box_nm must be numeric'):
        new_run_preview.aa_preview(root, 'CAM', box_nm='wide')
    with pytest.raises(ValueError, match='rlist must be between'):
        new_run_preview.aa_preview(root, 'CAM', rlist='0.01')


def test_cg_preview_reads_the_hashed_stored_frame_and_writes_beads_with_class_and_family(tmp_path):
    mapping, revision, request = saved_revision(tmp_path)
    preview = new_run_preview.cg_preview(tmp_path / 'root', 'DDM', request, mapping_candidate=mapping)

    assert preview['run_type'] == 'cg' and preview['mode'] == 'cg'
    assert preview['available'] is True and preview['message'] == ''
    assert preview['warnings'] == [] and preview['notes'] == []
    scene = preview['scene']
    assert scene['kind'] == 'beads' and scene['bead_count'] == 5 and scene['atom_count'] is None
    assert scene['elements'] == ['C']
    lines = pdb_records(scene['pdb'], 'HETATM')
    assert len(lines) == 5
    assert [line[17:20].strip() for line in lines] == list(SIZES)
    assert [float(line[60:66]) for line in lines] == [float(code) for code in FAMILY_CODES]
    assert pdb_element(lines) == {'C'}
    assert len(pdb_records(scene['pdb'], 'CONECT')) == 3
    assert set(pdb_records(scene['pdb'], 'CONECT')) == {
        f'CONECT{1:5d}{2:5d}', f'CONECT{3:5d}{4:5d}', f'CONECT{1:5d}{5:5d}'}
    coordinates = pdb_coordinates(lines)
    for axis in range(3):
        assert sum(point[axis] for point in coordinates) / len(coordinates) == pytest.approx(0.0, abs=5e-3)
    assert scene['span_nm'] == pytest.approx([0.8, 0.3, 0.4])
    box = preview['box']
    assert box['shape'] == 'dodecahedron'
    expected = box_geometry.cell('dodecahedron', [4.0, 4.0, 4.0])['vectors']
    assert box['vectors_nm'] == [[pytest.approx(value, abs=1e-5) for value in vector] for vector in expected]
    assert box['lengths_nm'] == pytest.approx([4.0, 4.0, 4.0])
    assert box['minimum_image_nm'] == pytest.approx(4.0) and box['edge_nm'] == pytest.approx(4.0)
    assert box['origin_nm'] == pytest.approx([-3.0, -3.0, -2.0 / 2 ** 0.5], abs=1e-4)
    assert preview['solute'] == {'molecule_id': 'DDM', 'family': None, 'label': 'DDM_CG_20261021 · revision 1',
                                 'revision': 1, 'starting_coordinates': 'stored'}


def test_cg_preview_remap_still_shows_the_stored_frame_with_a_note_and_no_warning(tmp_path):
    mapping, revision, _request = saved_revision(tmp_path)
    preview = new_run_preview.cg_preview(
        tmp_path / 'root', 'DDM',
        {'kind': 'revision', 'revision': 1, 'starting_coordinates': 'remap'},
        mapping_candidate=mapping)
    assert preview['available'] is True
    assert preview['scene']['kind'] == 'beads' and preview['scene']['bead_count'] == 5
    assert preview['warnings'] == []
    assert preview['notes'] and 're-maps the AA reference' in preview['notes'][0]
    assert preview['solute']['starting_coordinates'] == 'remap'


def test_cg_preview_refuses_a_changed_or_missing_mapped_gro(tmp_path):
    mapping, revision, request = saved_revision(tmp_path)
    stored = revision['coordinates']
    path = parameterization.storage_root() / stored['directory'] / 'mapped.gro'
    assert path.is_file()

    path.write_text(mapped_frame([[0.0, 0.0, 0.0]] * 5))
    changed = new_run_preview.cg_preview(tmp_path / 'root', 'DDM', request, mapping_candidate=mapping)
    assert changed['available'] is False and changed['scene'] is None and changed['box'] is None
    assert 'sha256' in changed['message'] and changed['warnings'] == []

    path.unlink()
    missing = new_run_preview.cg_preview(tmp_path / 'root', 'DDM', request, mapping_candidate=mapping)
    assert missing['available'] is False and missing['scene'] is None and missing['box'] is None
    assert 'missing' in missing['message']


def test_cg_preview_refuses_a_revision_with_no_stored_frame_for_stored_and_remap(tmp_path):
    mapping, revision, _request = saved_revision(tmp_path, with_work=False)
    assert revision.get('coordinates') is None
    stored = new_run_preview.cg_preview(
        tmp_path / 'root', 'DDM', {'kind': 'revision', 'starting_coordinates': 'stored'},
        mapping_candidate=mapping)
    assert stored['available'] is False and 'no stored starting frame' in stored['message']
    assert stored['solute']['revision'] == 1 and stored['warnings'] == []
    remap = new_run_preview.cg_preview(
        tmp_path / 'root', 'DDM', {'kind': 'revision', 'starting_coordinates': 'remap'},
        mapping_candidate=mapping)
    assert remap['available'] is False and 're-maps the AA reference' in remap['message']
    assert remap['warnings'] == []


@pytest.mark.parametrize('kind', ['reference', 'composition', 'imported'])
def test_cg_preview_answers_an_honest_unavailable_state_for_other_kinds(tmp_path, kind):
    preview = new_run_preview.cg_preview(tmp_path / 'root', 'DDM', {'kind': kind})
    assert preview['run_type'] == 'cg' and preview['mode'] == 'cg'
    assert preview['available'] is False
    assert 'only for a saved parameterization revision' in preview['message']
    assert preview['scene'] is None and preview['box'] is None
    assert preview['warnings'] == [] and preview['notes'] == []
