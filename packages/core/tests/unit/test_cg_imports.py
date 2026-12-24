"""The imported CG model store and its GROMACS preprocessing check."""
import hashlib
import json

import pytest
from dashboard.models import cg_imports

from tests.harness.support import PROJECT_ROOT

FIXTURE = PROJECT_ROOT / 'packages/core/tests/fixtures/cg_og'
ITP = (FIXTURE / 'molecule.itp').read_text()
GRO = (FIXTURE / 'molecule.gro').read_text()
CHECK = {'status': 'passed', 'checked_at': '2026-12-17T00:00:00+00:00',
         'force_field': {'name': 'martini_v3.0.0.itp', 'version': 'v3.0.0-2121527'},
         'gromacs': {'path': '/fake/gmx', 'version': '2026.3'}}


@pytest.fixture
def molecule_root(tmp_path):
    root = tmp_path / 'molecules'
    (root / 'Swiss-Param' / 'DDM').mkdir(parents=True)
    return root


@pytest.fixture
def passed(monkeypatch):
    monkeypatch.setattr(cg_imports, 'preprocess_check', lambda *arguments, **keywords: dict(CHECK))


def _create(molecule_root, **overrides):
    values = dict(molecule_id='DDM', name='OG model', source='a paper',
                  topology_name='molecule.itp', topology_text=ITP,
                  coordinates_name='molecule.gro', coordinates_text=GRO,
                  molecule_root=molecule_root)
    values.update(overrides)
    return cg_imports.create(**values)


def test_an_import_stores_one_immutable_model_with_its_provenance(molecule_root, passed):
    record = _create(molecule_root)

    assert len(record['id']) == 16
    assert record['molecule_id'] == 'DDM' and record['name'] == 'OG model'
    assert record['model'] == {'molecule_type': 'OG', 'residue': 'OG', 'beads': 3, 'net_charge': 0.0}
    assert record['checks']['file'] == {'status': 'passed'}
    assert record['checks']['preprocess']['status'] == 'passed'
    folder = cg_imports.folder(record['id'])
    assert {path.name for path in folder.iterdir()} == {
        'solute.itp', 'solute.gro', 'water.gro', 'metadata.json', 'micelle_template.json', 'record.json'}
    assert (folder / 'solute.itp').read_text() == ITP
    assert (folder / 'solute.gro').read_text() == GRO
    assert record['sources']['topology'] == {'name': 'molecule.itp',
                                             'sha256': hashlib.sha256(ITP.encode()).hexdigest()}
    assert record['files']['topology']['name'] == 'solute.itp'
    template = json.loads((folder / 'micelle_template.json').read_text())
    assert template['residue'] == 'OG' and template['topology'] == 'solute.itp'
    assert template['coordinates'] == 'solute.gro' and template['tail_direction'] == [0, 0, -1]
    assert [bead['name'] for bead in template['beads']] == ['TAIL1', 'TAIL2', 'HEAD']
    assert json.loads((folder / 'metadata.json').read_text())['kind'] == 'cg'
    assert cg_imports.records(molecule_id='DDM') == [record]
    assert cg_imports.get(record['id']) == record
    assert cg_imports.verify(record) == record
    model = cg_imports.model(record['id'])
    assert model['molecule_type'] == 'OG' and len(model['beads']) == 3
    beads = cg_imports.solute_beads(record)
    assert [bead['size'] for bead in beads] == ['R', 'R', 'R']
    assert not any(bead['virtual_site'] for bead in beads)


def test_a_duplicate_name_for_one_molecule_is_refused(molecule_root, passed):
    _create(molecule_root)
    with pytest.raises(cg_imports.DuplicateName):
        _create(molecule_root, name='og MODEL')
    assert len(cg_imports.records()) == 1


def test_the_same_name_on_another_molecule_is_its_own_model(molecule_root, passed):
    _create(molecule_root)
    other = molecule_root / 'Swiss-Param' / 'DM'
    other.mkdir()
    record = _create(molecule_root, molecule_id='DM', name='OG model')
    assert record['molecule_id'] == 'DM'
    assert len(cg_imports.records()) == 2


def test_an_unknown_molecule_is_refused(molecule_root, passed):
    with pytest.raises(ValueError, match='not a molecule'):
        _create(molecule_root, molecule_id='NOWHERE')
    assert cg_imports.records() == []


def test_files_that_do_not_agree_leave_nothing_in_the_store(molecule_root, passed):
    broken = GRO.replace('    1OG   TAIL1', '    1OG   OTHER')
    with pytest.raises(ValueError):
        _create(molecule_root, coordinates_text=broken)
    assert cg_imports.records() == []
    assert not list(cg_imports.storage_root().glob('*'))


def test_other_includes_are_refused(molecule_root, passed):
    with pytest.raises(ValueError):
        _create(molecule_root, topology_text='#include "other.itp"\n' + ITP)
    assert cg_imports.records() == []


def test_the_published_force_field_include_is_removed_and_recorded(molecule_root, passed):
    record = _create(molecule_root, topology_text='#include "martini_v3.0.0.itp"\n' + ITP)
    stored = (cg_imports.folder(record['id']) / 'solute.itp').read_text()
    assert 'martini_v3.0.0.itp' not in stored
    assert stored.lstrip().startswith(';')
    assert record['force_field_include_removed'] is True


def test_a_top_file_is_reduced_to_its_one_moleculetype(molecule_root, passed):
    top = ('#include "martini_v3.0.0.itp"\n#include "martini_v3.0.0_solvents_v1.itp"\n' + ITP
           + '\n[ system ]\nOG in water\n[ molecules ]\nOG 1\n')
    record = _create(molecule_root, topology_name='model.top', topology_text=top)

    stored = (cg_imports.folder(record['id']) / 'solute.itp').read_text()
    assert 'martini_v3.0.0' not in stored
    assert '[ system ]' not in stored and '[ molecules ]' not in stored
    assert record['sources']['topology']['name'] == 'model.top'
    assert record['removed_includes'] == ['martini_v3.0.0.itp', 'martini_v3.0.0_solvents_v1.itp']
    assert record['removed_sections'] == ['system', 'molecules']
    assert record['force_field_include_removed'] is True
    assert cg_imports.model(record['id'])['molecule_type'] == 'OG'


def test_a_top_with_another_include_or_an_inline_force_field_is_refused(molecule_root, passed):
    with pytest.raises(ValueError, match='self-contained'):
        _create(molecule_root, topology_name='model.top', topology_text='#include "molecule.itp"\n' + ITP)
    with pytest.raises(ValueError, match='force-field sections'):
        _create(molecule_root, topology_name='model.top',
                topology_text=ITP + '\n[ defaults ]\n1 2\n[ atomtypes ]\nX 0 0 A 0 0\n')
    with pytest.raises(ValueError, match=r'\.itp or \.top'):
        _create(molecule_root, topology_name='molecule.pdb')
    assert cg_imports.records() == []


def test_a_submitted_name_or_oversized_text_is_refused(molecule_root, passed):
    with pytest.raises(ValueError, match='plain file name'):
        _create(molecule_root, topology_name='../molecule.itp')
    with pytest.raises(ValueError, match='end in .gro'):
        _create(molecule_root, coordinates_name='molecule.pdb')
    with pytest.raises(ValueError, match='8 MiB'):
        _create(molecule_root, topology_text='x' * (8 * 1024 * 1024 + 1))
    assert cg_imports.records() == []


def test_a_failed_preprocessing_check_is_stored_so_its_reason_can_be_read(molecule_root, monkeypatch):
    failed = {**CHECK, 'status': 'failed', 'detail': 'grompp: No default bond types'}
    monkeypatch.setattr(cg_imports, 'preprocess_check', lambda *arguments, **keywords: failed)
    record = _create(molecule_root)
    assert record['checks']['preprocess']['status'] == 'failed'
    assert cg_imports.get(record['id'])['checks']['preprocess']['detail'] == 'grompp: No default bond types'


def test_verify_refuses_a_changed_file(molecule_root, passed):
    record = _create(molecule_root)
    folder = cg_imports.folder(record['id'])
    (folder / 'solute.gro').write_text(GRO.replace('TAIL1', 'TAIL9'))
    with pytest.raises(ValueError, match='solute.gro changed'):
        cg_imports.verify(record)


def test_delete_removes_the_record_folder(molecule_root, passed):
    record = _create(molecule_root)
    folder = cg_imports.folder(record['id'])
    assert cg_imports.delete(record['id']) == record
    assert not folder.exists()
    with pytest.raises(KeyError):
        cg_imports.get(record['id'])


# --- the preprocessing check -----------------------------------------------------------------------------------------


class _Result:
    def __init__(self, returncode=0, stdout='', stderr=''):
        self.returncode, self.stdout, self.stderr = returncode, stdout, stderr


def _fake_run(monkeypatch, result, calls):
    def run(command, **keywords):
        calls.append(command)
        if '--version' in command:
            return _Result(0, 'GROMACS version: 2026.3\n', '')
        return result
    monkeypatch.setattr(cg_imports.subprocess, 'run', run)


def test_the_check_runs_grompp_with_the_published_force_field_and_a_warning_budget(monkeypatch):
    calls = []
    monkeypatch.setattr(cg_imports.tools, 'tool_path', lambda name: '/fake/gmx')
    _fake_run(monkeypatch, _Result(0, 'grompp ok', ''), calls)
    overrides = ('\n[ nonbond_params ]\n'
                 'P1 P1 1 0.4 4.0\n'
                 'P1 P2 1 0.4 4.0\n')
    check = cg_imports.preprocess_check(ITP + overrides, GRO, 'OG')
    assert check['status'] == 'passed'
    assert check['gromacs'] == {'path': '/fake/gmx', 'version': '2026.3'}
    assert check['force_field']['name'] == 'martini_v3.0.0.itp'
    grompp = next(command for command in calls if 'grompp' in command)
    assert grompp[0] == '/fake/gmx' and 'grompp' in grompp
    assert grompp[grompp.index('-maxwarn') + 1] == '3', 'one base warning plus one per override row'


def test_a_failed_check_names_the_last_gromacs_lines(monkeypatch):
    calls = []
    monkeypatch.setattr(cg_imports.tools, 'tool_path', lambda name: '/fake/gmx')
    _fake_run(monkeypatch, _Result(1, '', 'Fatal error:\nNo default bond types\n'), calls)
    check = cg_imports.preprocess_check(ITP, GRO, 'OG')
    assert check['status'] == 'failed'
    assert 'No default bond types' in check['detail']


def test_a_missing_gmx_is_recorded_as_unavailable(monkeypatch):
    monkeypatch.setattr(cg_imports.tools, 'tool_path', lambda name: None)
    check = cg_imports.preprocess_check(ITP, GRO, 'OG')
    assert check['status'] == 'unavailable' and 'gmx' in check['detail']


def test_the_check_reads_a_boxless_gro_by_padding_its_box_only(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(cg_imports.tools, 'tool_path', lambda name: '/fake/gmx')
    _fake_run(monkeypatch, _Result(0, '', ''), calls)
    boxless = '\n'.join(GRO.splitlines()[:-1]) + '\n   0.00000   0.00000   0.00000\n'
    assert cg_imports.preprocess_check(ITP, boxless, 'OG')['status'] == 'passed'
    grompp = next(command for command in calls if 'grompp' in command)
    assert '-maxwarn' in grompp and grompp[grompp.index('-maxwarn') + 1] == '1'
