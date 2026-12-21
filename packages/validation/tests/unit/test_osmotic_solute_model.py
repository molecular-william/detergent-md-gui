"""Solute-model truth: the prepared file's provenance, and parameterized mappings generated per run."""
import pytest
from dashboard.models.bonded import parameterization
from dashboard.models.sugars import reference
from detergent_validation.execution.adapters import osmotic


def _mapping(name='Test mapping'):
    return {'name': name, 'molecule_id': 'Maltose',
            'molecule_snapshot': {'molecule_id': 'Maltose', 'version': 'v1'},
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


def test_the_box_radii_come_from_physical_atoms_only():
    topology = ('[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n'
                '1 SP4r 1 LIG1 B01 1 0 54\n'
                '2 TC4 1 LIG1 B02 2 0 0\n'
                '3 SN6 1 LIG1 B03 3 0 54\n')
    assert osmotic.solute_atom_count(topology) == 3
    assert len(osmotic.solute_bead_radii_from_topology(topology)) == 2
