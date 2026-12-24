"""Solute-model truth: prepared files, parameterized mappings and published M3 references generated per run."""
import json

import pytest
from dashboard.models.bonded import parameterization
from dashboard.models.sugars import reference
from detergent_validation.execution.adapters import osmotic

from tests.harness.support import PROJECT_ROOT


def _mapping(name='Test mapping'):
    return {'name': name, 'molecule_id': 'Maltose',
            'molecule_snapshot': {'molecule_id': 'Maltose', 'family': 'Swiss-Param'},
            'beads': [{'name': 'B01', 'size': 'S', 'type': 'SP4r', 'atoms': [1]}], 'connections': []}


def _initial_payload():
    return {
        'engine': 'initial', 'engine_default_source': 'published', 'ensemble': {'frames': None},
        'options': {'constraints_threshold': 10000, 'temperature_k': 300.0,
                    'torsion_model': 'legacy', 'torsion_scale': 1.0},
        'topology': '[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n1 SP4r 1 LIG1 B01 1 0 54\n',
        'aa_reference': None, 'checks': {},
    }


def _prepared(tmp_path, entry):
    root = tmp_path / 'prepared'
    root.mkdir()
    (root / 'solute.itp').write_text(reference.run_topology(entry, provenance={
        'path': 'references/martini_v3.0.0_sugars_v2.itp', 'sha256': reference.sha256()}))
    return root


def test_the_m3_reference_header_is_verified_not_guessed(tmp_path):
    model = osmotic.read_solute_model(_prepared(tmp_path, 'LAC'), 'Lactose')
    assert model['kind'] == 'm3_reference'
    assert model['entry'] == 'LAC'
    assert model['verified'] is True
    assert model['label'] == 'M3 reference — LAC'


def test_a_mismatched_provenance_is_prepared_with_the_mismatch_named(tmp_path):
    root = _prepared(tmp_path, 'LAC')
    text = (root / 'solute.itp').read_text().replace('sha256=' + reference.sha256(), 'sha256=deadbeef')
    (root / 'solute.itp').write_text(text)
    model = osmotic.read_solute_model(root, 'Lactose')
    assert model['kind'] == 'prepared'
    assert 'digest does not match' in model['warning']


def test_a_fast_forward_fit_is_labelled_prepared(tmp_path):
    root = tmp_path / 'prepared'
    root.mkdir()
    (root / 'solute.itp').write_text(
        '; This file was generated using the following command:\n; ff_inter ...\n[ moleculetype ]\nLIG1 1\n')
    model = osmotic.read_solute_model(root, 'Maltose')
    assert model['kind'] == 'prepared'
    assert 'Fast-Forward' in model['label']


def test_a_raw_mapping_with_no_revision_is_refused():
    with pytest.raises(ValueError, match='no parameterization revision'):
        osmotic.parameterized_mapping(_mapping())


def test_a_parameterized_mapping_generates_the_three_solute_files(dashboard, tmp_path):
    mapping = _mapping()
    coordinate_text = ('test solute\n    1\n'
                       '    1LIG1   B01    1   0.000   0.000   0.000\n'
                       '   2.00000   2.00000   2.00000\n')
    revision = parameterization.save_initial(
        mapping, _initial_payload(), coordinates={'mapped.gro': coordinate_text})
    output = osmotic.solute_from_mapping(tmp_path / 'solute', mapping)
    assert output['kind'] == 'parameterized_mapping'
    assert output['revision'] == revision['revision']
    assert output['preprocess']['status'] == 'passed'
    assert set(output['files']) == {'solute.gro', 'solute.itp', 'water.gro'}
    model = osmotic.read_solute_model(tmp_path / 'solute', 'Maltose')
    assert model['kind'] == 'parameterized_mapping'
    assert 'revision 1' in model['label']


def test_a_published_reference_generates_the_published_lac_topology_and_water(tmp_path):
    """The reference is the paper's LAC entry, not the automatic mapping's shorter ring constraints."""
    info = osmotic.reference_model('Lactose', molecule_root=PROJECT_ROOT / 'molecules',
                                   project_root=PROJECT_ROOT)
    output = osmotic.solute_from_reference(tmp_path / 'solute', info)

    assert output['kind'] == 'm3_reference'
    assert output['entry'] == 'LAC'
    assert output['label'] == 'M3 reference — LAC'
    assert output['source'] == 'references/martini_v3.0.0_sugars_v2.itp'
    assert set(output['files']) == set(osmotic.SOLUTE_FILES)
    topology = (tmp_path / 'solute' / 'solute.itp').read_text()
    for published in ('1 2 1 0.36', '1 3 1 0.467', '2 3 1 0.389',
                      '5 6 1 0.317', '5 7 1 0.481', '6 7 1 0.382'):
        assert published in topology
    assert '1 3 1 0.414' not in topology, 'the automatic mapping constraint is not the reference'
    gro = (tmp_path / 'solute' / 'solute.gro').read_text().splitlines()
    assert gro[1].strip() == '8'
    assert [line[10:15].strip() for line in gro[2:10]] == [f'B{index:02d}' for index in range(1, 9)]
    assert (tmp_path / 'solute' / 'water.gro').is_file()
    model = osmotic.read_solute_model(tmp_path / 'solute', 'Lactose')
    assert model['kind'] == 'm3_reference' and model['verified'] is True


def test_a_sugar_without_a_published_entry_cannot_take_a_reference():
    with pytest.raises(ValueError, match='no published Martini 3 sugar entry'):
        osmotic.reference_model('Maltose', molecule_root=PROJECT_ROOT / 'molecules',
                                project_root=PROJECT_ROOT)


def test_readiness_accepts_a_published_reference_without_a_solute_root():
    answer = osmotic.readiness({
        'molecule_id': 'Lactose', 'molecule_root': PROJECT_ROOT / 'molecules',
        'project_root': PROJECT_ROOT,
        'settings': {'molalities': [1.0], 'solute_model_kind': 'm3_reference'},
    })
    assert answer['ready'] is True, answer['blockers']
    reference_check = next(check for check in answer['checks']
                           if check['label'] == 'Published Martini 3 sugar reference')
    assert reference_check['ready'] is True
    assert 'LAC' in reference_check['detail'] and 'published' in reference_check['detail']
    assert not any('solute_root is required' in blocker for blocker in answer['blockers'])


def test_prepare_generates_a_reference_solute_inside_the_run(tmp_path, monkeypatch):
    monkeypatch.setattr(osmotic, 'tool_metadata', lambda: {})
    run = tmp_path / 'run'
    osmotic.prepare(run, {
        'molecule_id': 'Lactose', 'molecule_root': PROJECT_ROOT / 'molecules',
        'project_root': str(PROJECT_ROOT),
        'settings': {'molalities': [1.0], 'solute_model_kind': 'm3_reference'},
        'profile': 'standard',
    })

    root = run / 'inputs' / 'solute'
    assert set(name for name in osmotic.SOLUTE_FILES if (root / name).is_file()) == set(osmotic.SOLUTE_FILES)
    document = json.loads((run / 'manifest.json').read_text())
    assert document['settings']['solute_model_kind'] == 'm3_reference'
    assert document['solute_model']['kind'] == 'm3_reference'
    assert document['solute_model']['entry'] == 'LAC'
    assert document['solute_model']['verified'] is True
    assert document['parameterization']['kind'] == 'm3_reference'
    paths = {item['path']: item for item in document['inputs']}
    assert 'inputs/solute/solute.itp' in paths
    assert 'inputs/solute/solute.gro' in paths
    assert 'inputs/solute/water.gro' in paths
    condition = json.loads((run / 'inputs' / 'conditions' / '00_1molal' / 'osmotic_condition.json').read_text())
    assert all(str(root / name) == condition['paths'][name] for name in osmotic.SOLUTE_FILES)


def test_the_box_radii_come_from_physical_atoms_only():
    topology = ('[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n'
                '1 SP4r 1 LIG1 B01 1 0 54\n'
                '2 TC4 1 LIG1 B02 2 0 0\n'
                '3 SN6 1 LIG1 B03 3 0 54\n')
    assert osmotic.solute_atom_count(topology) == 3
    assert len(osmotic.solute_bead_radii_from_topology(topology)) == 2
