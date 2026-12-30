"""Published Martini 3 reference parameterizations for transfer runs: the catalogue, the starting frame and a
prepared run.

The references are the vendored upstream under the project root (project data, not a developer workspace), and the
Martini force field is the suite's installed set. No simulation is started here: `prepare` writes the run's inputs
and grompp is exercised only through the topology text's own terms.
"""
import hashlib
import json

import pytest
from dashboard import itp
from dashboard.analysis.runs import structures
from detergent_validation.execution.adapters import transfer, transfer_conformer, transfer_references

from tests.harness.support import PROJECT_ROOT


def _entry(class_id, entry_id):
    return transfer_references.entry(class_id, entry_id, PROJECT_ROOT)


def test_the_classes_offer_every_entry_of_each_published_set():
    classes = transfer.published_classes(PROJECT_ROOT)
    assert [item['id'] for item in classes] == ['own', 'sugars', 'lipids', 'small-molecules', 'imported']
    by_id = {item['id']: item for item in classes}
    assert by_id['own']['reference'] is False and 'entries' not in by_id['own']
    assert by_id['imported']['label'] == 'Imported CG models' and by_id['imported']['reference'] is False
    assert by_id['sugars']['reference'] is True and by_id['sugars']['available'] is True
    assert {'SUCR', 'TREH', 'LAC', 'GLC'} <= {entry['id'] for entry in by_id['sugars']['entries']}
    assert len(by_id['sugars']['entries']) == 15
    assert by_id['lipids']['available'] is True
    assert {'DOPC', 'CHOL', 'DOTAP'} <= {entry['id'] for entry in by_id['lipids']['entries']}
    assert by_id['small-molecules']['available'] is True
    assert {'BENZ', 'XNAPH', 'TECE'} <= {entry['id'] for entry in by_id['small-molecules']['entries']}
    assert len(by_id['small-molecules']['entries']) == 90


def test_a_charged_reference_is_listed_disabled_with_its_reason():
    lipids = next(item for item in transfer.published_classes(PROJECT_ROOT) if item['id'] == 'lipids')
    dopc = next(entry for entry in lipids['entries'] if entry['id'] == 'DOPC')
    assert dopc['charge'] == 0.0
    assert dopc['eligible'] is False
    assert 'nonzero bead charge' in dopc['reason']
    assert _entry('lipids', 'DOPC')['eligible'] is False
    with pytest.raises(ValueError, match='nonzero bead charge'):
        transfer.describe('DOPC', molecule_class='lipids', project_root=PROJECT_ROOT)


def test_lipid_named_parameters_are_expanded_in_the_copied_topology():
    topology = _entry('lipids', 'DOPC')['topology']
    rows = itp.rows(topology, 'bonds', defines=())
    assert rows[0][1][2:5] == ['1', '0.404', '7000.0']
    assert rows[1][1][2:5] == ['1', '0.440', '1500.0']
    assert 'b_NC3_PO4_def' not in topology
    angle = itp.rows(topology, 'angles', defines=())[0][1]
    assert angle[3:6] == ['1', '125.0', '15.0']


def test_the_starting_frame_satisfies_the_topology_constraints_and_bonds():
    for class_id, entry_id in (('sugars', 'SUCR'), ('sugars', 'TREH'), ('sugars', 'LAC'), ('sugars', 'GLC'),
                               ('lipids', 'DOPC'), ('lipids', 'CHOL'), ('small-molecules', 'BENZ'),
                               ('small-molecules', 'TECE'), ('small-molecules', 'XNAPH')):
        entry = _entry(class_id, entry_id)
        frame = transfer_conformer.build(entry['topology'])
        assert frame['residual_nm'] < 1e-3, (class_id, entry_id, frame['residual_nm'])
        assert len(frame['coordinates']) == entry['beads']
        assert len(frame['virtual_atoms']) == len(set(frame['virtual_atoms']))
        for atom, coordinate in zip(entry['atom_names'], frame['coordinates']):
            assert all(isinstance(value, float) for value in coordinate), (entry_id, atom)


def test_the_same_reference_always_gets_the_same_starting_frame():
    topology = _entry('small-molecules', 'XNAPH')['topology']
    first = transfer_conformer.build(topology)
    second = transfer_conformer.build(topology)
    assert first['coordinates'] == second['coordinates']


def test_virtual_sites_are_placed_from_their_parents_and_listed_by_one_based_index():
    sucrose = transfer_conformer.build(_entry('sugars', 'SUCR')['topology'])
    assert sucrose['virtual_atoms'] == [4, 8]
    cholesterol = transfer_conformer.build(_entry('lipids', 'CHOL')['topology'])
    assert {1, 4, 5, 6, 7} <= set(cholesterol['virtual_atoms'])


def test_a_reference_description_builds_a_frame_and_anchors_a_physical_bead():
    description = transfer.describe('SUCR', molecule_class='sugars', project_root=PROJECT_ROOT)
    assert description['record'] == 'SUCR' and description['revision'] is None
    assert description['moleculetype'] == 'SUCR' and description['beads'] == 8
    assert description['solvent'] == 'water'
    assert description['solvent_model'] is None and description['solvent_molecules'] is None
    assert description['reference']['molecule_class'] == 'sugars'
    assert description['reference']['entry'] == 'SUCR'
    assert description['reference']['source'] == 'references/martini_v3.0.0_sugars_v2.itp'
    assert description['reference']['source_sha256'] == hashlib.sha256(
        (PROJECT_ROOT / 'references/martini_v3.0.0_sugars_v2.itp').read_bytes()).hexdigest()
    atoms = structures.read_gro_text(description['solute_gro'])
    assert len(atoms) == 8
    assert description['facts']['anchor']['atom'] in {1, 2, 3, 5, 6, 7}
    assert description['facts']['conformer_residual_nm'] < 1e-3
    assert description['coordinates_sha256']['solute.gro'] == hashlib.sha256(
        description['solute_gro'].encode()).hexdigest()


def test_a_water_description_never_reads_the_octanol_model(monkeypatch):
    selected = transfer.describe('SUCR', molecule_class='sugars', settings={'transfer_solvent': 'octanol'},
                                 project_root=PROJECT_ROOT)
    assert selected['solvent'] == 'octanol'
    assert selected['solvent_model']['residue'] == 'OCO'
    assert selected['solvent_molecules'] == 823

    def refuse():
        raise AssertionError('a water run must not read the octanol model')

    monkeypatch.setattr(transfer, '_solvent_model', refuse)
    description = transfer.describe('SUCR', molecule_class='sugars', project_root=PROJECT_ROOT)
    assert description['solvent'] == 'water'
    assert description['solvent_model'] is None


def test_prepare_writes_a_reference_run_with_its_published_source(tmp_path):
    run_dir = tmp_path / 'run'
    metadata = {
        'run_type': 'transfer', 'profile': 'standard',
        'settings': {'transfer_box_nm': 6.0, 'transfer_production_ps': 10.0,
                     'transfer_equilibration_ps': 10.0},
        'parameterization': {'kind': 'transfer', 'molecule_class': 'sugars', 'reference': 'SUCR',
                             'record': 'SUCR', 'revision': None},
        'project_root': str(PROJECT_ROOT),
    }
    document = transfer.prepare(run_dir, metadata)
    plan = json.loads((run_dir / 'inputs/plan.json').read_text())
    assert plan['schema_version'] == 2
    assert plan['solvent'] == 'water'
    assert plan['molecule_id'] == 'SUCR'
    assert 'solvents' not in plan
    assert plan['softcore'] == {'sc_alpha': 0.5, 'sc_power': 1, 'sc_r_power': 6, 'sc_sigma': 0.3}
    assert plan['molecule']['record'] == 'SUCR'
    assert plan['molecule']['revision'] is None
    assert plan['molecule']['reference']['entry'] == 'SUCR'
    assert plan['source'] == ('published M3 Sugars reference SUCR '
                              '(references/martini_v3.0.0_sugars_v2.itp)')
    block = document['parameterization']
    assert block['molecule_class'] == 'sugars' and block['reference'] == 'SUCR'
    assert block['reference_source_sha256'] == plan['molecule']['reference']['source_sha256']
    assert plan['solute_anchor']['atom'] not in {4, 8}
    anchored = (run_dir / 'inputs/solute.itp').read_text()
    assert '[ position_restraints ]' in anchored
    assert plan['solute_itp_sha256'] == hashlib.sha256(anchored.encode()).hexdigest()
    assert not (run_dir / 'inputs/octanol.gro').exists()
    assert (run_dir / 'inputs/windows/water/w00/eq.mdp').is_file()
    assert not (run_dir / 'inputs/windows/octanol').exists()
    assert (run_dir / 'inputs/solute.gro').read_text() == transfer.describe(
        'SUCR', molecule_class='sugars', settings=metadata['settings'],
        project_root=PROJECT_ROOT)['solute_gro']


def test_a_reference_readiness_answer_names_the_published_source():
    metadata = {
        'run_type': 'transfer',
        'parameterization': {'kind': 'transfer', 'molecule_class': 'sugars', 'reference': 'SUCR',
                             'record': 'SUCR', 'revision': None},
        'project_root': str(PROJECT_ROOT),
    }
    answer = transfer.readiness(metadata)
    labels = [check['label'] for check in answer['checks']]
    assert 'Published reference parameterization' in labels
    assert 'Starting frame' in labels
    assert 'Water placement' in labels and 'Octanol model' not in labels
    assert answer['ready'] is (answer['blockers'] == [])
    octanol = transfer.readiness({**metadata, 'settings': {'transfer_solvent': 'octanol'}})
    assert 'Octanol model' in [check['label'] for check in octanol['checks']]


def test_the_catalogue_reports_a_class_whose_published_file_is_missing(tmp_path):
    classes = transfer_references.catalogue(tmp_path)
    by_id = {item['id']: item for item in classes}
    assert by_id['sugars']['available'] is False
    assert 'not installed' in by_id['sugars']['reason']
    assert by_id['lipids']['available'] is False
    assert by_id['small-molecules']['available'] is False
    with pytest.raises(ValueError, match='not installed'):
        transfer_references.entry('sugars', 'SUCR', tmp_path)
    with pytest.raises(ValueError, match='unknown molecule class'):
        transfer_references.entry('not-a-class', 'SUCR', PROJECT_ROOT)
    with pytest.raises(ValueError, match='has no published parameterization named NOPE'):
        transfer_references.entry('sugars', 'NOPE', PROJECT_ROOT)


def test_a_reference_selection_with_a_revision_is_not_read_as_a_saved_revision():
    metadata = {'parameterization': {'kind': 'transfer', 'molecule_class': 'sugars', 'reference': 'SUCR',
                                     'revision': 2}}
    assert transfer.requested(metadata) == ('sugars', 'SUCR', None)


def test_an_own_model_still_reads_its_record_and_revision():
    metadata = {'parameterization': {'kind': 'transfer', 'record': 'Own-model', 'revision': 3}}
    assert transfer.requested(metadata) == ('own', 'Own-model', 3)
    assert transfer.requested({'parameterization': 'Own-model', 'revision': 3}) == ('own', 'Own-model', 3)
