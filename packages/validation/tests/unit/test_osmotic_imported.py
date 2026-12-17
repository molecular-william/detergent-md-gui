"""An osmotic series consuming an imported CG model: its own beads size the box, and the sugar gate still holds.

The imported record is built through `cg_imports.create` against the fixture workspace, with the GROMACS
preprocessing check stubbed so the test exercises the store and the osmotic adapter rather than GROMACS. Bead radii
come from the record's Martini bead types through `cg_imports.solute_beads`, and mass-zero virtual-site rows are
excluded exactly as the mapping path excludes them.
"""
import json

import pytest
from dashboard.models import cg_imports
from detergent_validation.execution.adapters import osmotic, osmotic_box

from tests.harness.support import PROJECT_ROOT

TOPOLOGY = """[ moleculetype ]
MALT 1

[ atoms ]
 1 SP1r 1 MALT B01 1 0.0 54.0
 2 SP1r 1 MALT B02 2 0.0 54.0
 3 TC4 1 MALT B03 3 0.0 0.0
 4 C1 1 MALT B04 4 0.0 72.0
 5 TC4 1 MALT B05 5 0.0 0.0
"""


def gro(rows):
    lines = ['maltose fixture', f'{len(rows):5d}']
    for index, (residue, name, xyz) in enumerate(rows, 1):
        lines.append(f'{1:5d}{residue:<5}{name:>5}{index:5d}'
                     + ''.join(f'{value:8.3f}' for value in xyz))
    lines.append('   3.00000   3.00000   3.00000')
    return '\n'.join(lines) + '\n'


COORDINATES = gro([('MALT', 'B01', (0.0, 0.0, 0.0)), ('MALT', 'B02', (0.3, 0.0, 0.0)),
                   ('MALT', 'B03', (0.15, 0.2, 0.0)), ('MALT', 'B04', (0.6, 0.0, 0.0)),
                   ('MALT', 'B05', (0.45, 0.2, 0.0))])


def imported(monkeypatch, *, molecule_id='Maltose', name='Imported Maltose', topology=TOPOLOGY,
             coordinates=COORDINATES, status='passed'):
    """Store one imported CG model in the fixture workspace and return its record."""
    monkeypatch.setattr(cg_imports, 'preprocess_check',
                        lambda *arguments, **keywords: {'status': status, 'detail': f'stub {status}'})
    return cg_imports.create(
        molecule_id=molecule_id, name=name, source='osmotic imported fixture',
        topology_name='model.itp', topology_text=topology,
        coordinates_name='model.gro', coordinates_text=coordinates)


def metadata(record, *, molalities=(1.0,), molecule_id='Maltose'):
    folder = str(cg_imports.folder(record['id']))
    return {'molecule_id': molecule_id, 'solute_root': folder,
            'molecule_root': PROJECT_ROOT / 'molecules',
            'settings': {'molalities': list(molalities), 'imported_id': record['id'],
                         'solute_root': folder}}


def test_imported_solute_takes_radii_and_physical_bead_count_from_the_store(monkeypatch):
    """S -> small, R -> regular; the mass-zero T rows are virtual sites and leave no volume."""
    from dashboard.models.sugars import recognition

    record = imported(monkeypatch)
    radii, count = osmotic.imported_solute(record)

    assert radii == [recognition.RADII_NM['S'], recognition.RADII_NM['S'], recognition.RADII_NM['R']]
    assert count == 3


def test_a_model_whose_preprocessing_did_not_pass_is_refused_and_not_used(monkeypatch):
    record = imported(monkeypatch, status='failed')

    with pytest.raises(ValueError, match='has not passed GROMACS preprocessing'):
        osmotic.imported_record(record['id'], 'Maltose')

    answer = osmotic.readiness(metadata(record))
    assert answer['ready'] is False
    assert any('preprocessing' in blocker for blocker in answer['blockers']), answer['blockers']


def test_an_imported_model_is_bound_to_the_molecule_this_series_is_for(monkeypatch):
    record = imported(monkeypatch)

    with pytest.raises(ValueError, match='attached to Maltose'):
        osmotic.imported_record(record['id'], 'Sucrose')


def test_readiness_accepts_an_imported_model_without_a_mapping(monkeypatch):
    record = imported(monkeypatch)
    answer = osmotic.readiness(metadata(record))

    assert answer['ready'] is True, answer['blockers']
    labels = [check['label'] for check in answer['checks']]
    assert 'Imported CG model' in labels and 'CG mapping' not in labels
    model_check = next(check for check in answer['checks'] if check['label'] == 'Imported CG model')
    assert model_check['ready'] is True
    assert '3 physical beads' in model_check['detail'] and '3 radii' in model_check['detail']


def test_the_sugar_gate_still_refuses_an_imported_model_attached_to_a_non_carbohydrate(monkeypatch, tmp_path):
    record = imported(monkeypatch, molecule_id='DDM', name='Imported DDM')

    answer = osmotic.readiness(metadata(record, molecule_id='DDM'))

    assert answer['ready'] is False
    assert any('not a carbohydrate' in blocker for blocker in answer['blockers']), answer['blockers']
    with pytest.raises(ValueError, match='not a carbohydrate'):
        osmotic.prepare(tmp_path / 'run', metadata(record, molecule_id='DDM'))


def test_prepare_uses_the_imported_beads_and_records_the_model_and_file_digests(monkeypatch, tmp_path):
    record = imported(monkeypatch)
    run_dir = tmp_path / 'run'
    series = osmotic.prepare(run_dir, metadata(record, molalities=[1.0]))

    expected = osmotic_box.plan_condition(1.0, bead_radii_nm=[0.230, 0.230, 0.264],
                                          solute_beads_per_molecule=3)
    condition = json.loads((run_dir / 'inputs' / 'conditions' / '00_1molal'
                            / osmotic.MANIFEST).read_text())
    assert condition['solute_beads'] == expected['solute_beads']
    assert condition['molality_achieved'] == pytest.approx(expected['achieved_molality'], rel=1e-9)
    assert condition['box_volume_nm3'] == pytest.approx(expected['box_volume_nm3'])

    manifest = json.loads((run_dir / 'manifest.json').read_text())
    block = manifest['parameterization']
    assert block['kind'] == 'imported' and block['imported_id'] == record['id']
    assert block['name'] == record['name'] and block['molecule_id'] == 'Maltose'
    assert block['files'] == record['files']
    assert manifest['series']['imported_id'] == record['id']

    written = json.loads((run_dir / 'stages' / '01_simulate' / 'conditions' / '00_1molal'
                          / osmotic.MANIFEST).read_text())
    assert written['paths']['solute.itp'] == str(cg_imports.folder(record['id']) / 'solute.itp')
    assert series['conditions'][0]['solute_beads'] == expected['solute_beads']


def test_prepare_refuses_a_solute_root_that_is_not_the_imported_models_folder(monkeypatch, tmp_path):
    record = imported(monkeypatch)
    payload = metadata(record, molalities=[1.0])
    payload['solute_root'] = str(tmp_path)
    payload['settings']['solute_root'] = str(tmp_path)

    with pytest.raises(ValueError, match='is not the imported CG model folder'):
        osmotic.prepare(tmp_path / 'run', payload)
