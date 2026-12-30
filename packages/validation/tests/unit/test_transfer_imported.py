"""Transfer runs consuming an imported CG model: the imported class, its plan, and the neutral-solute refusal.

The imported record is a real store record in the fixture workspace. Its topology and coordinates are read directly:
no mapping, no revision and no conformer build. The transfer protocol's neutral-solute rule applies unchanged, and
`prepare` writes the same anchored inputs and plan the published-reference branch writes.
"""
import hashlib
import json

import pytest
from dashboard.analysis.runs import structures
from dashboard.models import cg_imports
from detergent_validation.execution.adapters import transfer, transfer_box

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

CHARGED = TOPOLOGY.replace('1 SP1r 1 MALT B01 1 0.0 54.0', '1 SP1r 1 MALT B01 1 0.2 54.0')


def gro():
    rows = [('MALT', 'B01', (0.0, 0.0, 0.0)), ('MALT', 'B02', (0.3, 0.0, 0.0)),
            ('MALT', 'B03', (0.15, 0.2, 0.0)), ('MALT', 'B04', (0.6, 0.0, 0.0)),
            ('MALT', 'B05', (0.45, 0.2, 0.0))]
    lines = ['maltose fixture', f'{len(rows):5d}']
    for index, (residue, name, xyz) in enumerate(rows, 1):
        lines.append(f'{1:5d}{residue:<5}{name:>5}{index:5d}'
                     + ''.join(f'{value:8.3f}' for value in xyz))
    lines.append('   3.00000   3.00000   3.00000')
    return '\n'.join(lines) + '\n'


def imported(monkeypatch, *, name='Imported Maltose', topology=TOPOLOGY, status='passed'):
    monkeypatch.setattr(cg_imports, 'preprocess_check',
                        lambda *arguments, **keywords: {'status': status, 'detail': f'stub {status}'})
    return cg_imports.create(
        molecule_id='Maltose', name=name, source='transfer imported fixture', family='Swiss-Param',
        topology_name='model.itp', topology_text=topology,
        coordinates_name='model.gro', coordinates_text=gro())


def test_the_catalogue_offers_the_imported_class_and_its_records(monkeypatch):
    record = imported(monkeypatch)
    classes = transfer.published_classes(PROJECT_ROOT)
    by_id = {item['id']: item for item in classes}

    imported_class = by_id['imported']
    assert imported_class['label'] == 'Imported CG models'
    assert imported_class['reference'] is False and imported_class['available'] is True
    entry = next(item for item in imported_class['entries'] if item['id'] == record['id'])
    assert entry['name'] == 'Imported Maltose'
    assert entry['molecule'] == 'Maltose'
    assert entry['residue'] == 'MALT'
    assert entry['beads'] == 5
    assert entry['charge'] == pytest.approx(0.0)
    assert entry['eligible'] is True and entry['reason'] is None


def test_the_catalogue_marks_a_non_neutral_imported_model_ineligible(monkeypatch):
    record = imported(monkeypatch, name='Charged Maltose', topology=CHARGED)
    classes = transfer.published_classes(PROJECT_ROOT)
    imported_class = next(item for item in classes if item['id'] == 'imported')
    entry = next(item for item in imported_class['entries'] if item['id'] == record['id'])

    assert entry['eligible'] is False
    assert 'nonzero bead charge' in entry['reason']
    with pytest.raises(ValueError, match='nonzero bead charge'):
        transfer.describe(record['id'], molecule_class='imported')


def test_the_catalogue_marks_an_unchecked_imported_model_ineligible(monkeypatch):
    record = imported(monkeypatch, status='failed')
    classes = transfer.published_classes(PROJECT_ROOT)
    imported_class = next(item for item in classes if item['id'] == 'imported')
    entry = next(item for item in imported_class['entries'] if item['id'] == record['id'])

    assert entry['eligible'] is False
    assert 'preprocessing' in entry['reason']
    with pytest.raises(ValueError, match='has not passed GROMACS preprocessing'):
        transfer.describe(record['id'], molecule_class='imported')


def test_describe_reads_the_imported_topology_and_coordinates_directly(monkeypatch):
    record = imported(monkeypatch)
    description = transfer.describe(record['id'], molecule_class='imported',
                                    settings={'transfer_box_nm': 6.0})

    assert description['record'] == record['id']
    assert description['revision'] is None
    assert description['moleculetype'] == 'MALT' and description['beads'] == 5
    assert description['charge'] == pytest.approx(0.0)
    assert description['imported']['imported_id'] == record['id']
    assert description['imported']['name'] == 'Imported Maltose'
    assert description['imported']['molecule_id'] == 'Maltose'
    assert description['imported']['files'] == record['files']
    assert description['reference'] is None
    assert description['solvent'] == 'water'
    assert description['solvent_model'] is None and description['solvent_molecules'] is None
    assert description['coordinates_sha256'] == {
        'solute.gro': record['files']['coordinates']['sha256']}
    assert len(structures.read_gro_text(description['solute_gro'])) == 5
    assert description['facts']['anchor']['atom'] in {1, 2, 4}


def test_prepare_writes_an_imported_run_and_records_its_parameterization(monkeypatch, tmp_path):
    record = imported(monkeypatch)
    run_dir = tmp_path / 'run'
    metadata = {
        'run_type': 'transfer', 'profile': 'standard',
        'settings': {'transfer_box_nm': 6.0, 'transfer_production_ps': 10.0,
                     'transfer_equilibration_ps': 10.0},
        'parameterization': {'kind': 'imported', 'imported_id': record['id']},
        'project_root': str(PROJECT_ROOT),
    }
    document = transfer.prepare(run_dir, metadata)
    plan = json.loads((run_dir / 'inputs/plan.json').read_text())

    assert plan['schema_version'] == 2
    assert plan['solvent'] == 'water'
    assert plan['molecule_id'] == 'Maltose'
    assert 'solvents' not in plan
    assert plan['softcore'] == {'sc_alpha': 0.5, 'sc_power': 1, 'sc_r_power': 6, 'sc_sigma': 0.3}
    assert plan['molecule']['imported_id'] == record['id']
    assert plan['molecule']['molecule_id'] == 'Maltose'
    assert plan['molecule']['record'] == record['id']
    assert plan['source'] == f'imported CG model Imported Maltose ({record["id"]})'
    block = document['parameterization']
    assert block['kind'] == 'imported' and block['imported_id'] == record['id']
    assert block['name'] == 'Imported Maltose' and block['molecule_id'] == 'Maltose'
    assert block['files'] == record['files']
    assert block['topology_sha256'] == hashlib.sha256(
        cg_imports.model(record['id'])['topology'].encode()).hexdigest()
    description = transfer.describe(record['id'], molecule_class='imported',
                                    settings=metadata['settings'], project_root=PROJECT_ROOT)
    anchored = (run_dir / 'inputs/solute.itp').read_text()
    assert anchored == transfer_box.anchor_topology(description['topology'], plan['solute_anchor']['atom'])
    assert '[ position_restraints ]' in anchored
    assert plan['solute_itp_sha256'] == hashlib.sha256(anchored.encode()).hexdigest()
    assert not (run_dir / 'inputs/octanol.gro').exists()
    assert (run_dir / 'inputs/windows/water/w00/eq.mdp').is_file()
    assert (run_dir / 'inputs/solute.gro').read_text() == description['solute_gro']


def test_readiness_names_the_imported_model_and_its_stored_coordinates(monkeypatch):
    record = imported(monkeypatch)
    answer = transfer.readiness({
        'run_type': 'transfer',
        'parameterization': {'kind': 'imported', 'imported_id': record['id']},
        'project_root': str(PROJECT_ROOT),
    })

    labels = [check['label'] for check in answer['checks']]
    assert 'Imported CG model' in labels and 'Stored starting coordinates' in labels
    assert answer['ready'] is (answer['blockers'] == [])


def test_requested_reads_an_imported_block_or_flat_class():
    block = {'kind': 'imported', 'imported_id': '0123456789abcdef'}
    assert transfer.requested({'parameterization': block}) == ('imported', '0123456789abcdef', None)
    flat = {'molecule_class': 'imported', 'parameterization': 'fedcba9876543210'}
    assert transfer.requested(flat) == ('imported', 'fedcba9876543210', None)
    assert transfer.requested({'parameterization': {'kind': 'transfer', 'record': 'Own', 'revision': 2}}) == (
        'own', 'Own', 2)
