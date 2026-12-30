"""Raw CGenFF stream/mol2 inputs: discovery, conversion, metadata and run preparation."""
import json
import shutil
from pathlib import Path

import pytest
from dashboard import files
from dashboard.execution.adapters import aa as aa_adapter
from dashboard.models.mappings import context as mapping_context
from dashboard.models.molecules import aa as aa_molecules
from dashboard.models.molecules import cgenff

FIXTURE = Path(__file__).resolve().parents[1] / 'fixtures' / 'cgenff_maltose'


@pytest.fixture
def raw_maltose(tmp_path):
    folder = tmp_path / 'molecules' / 'CGenFF' / 'Maltose'
    shutil.copytree(FIXTURE, folder)
    return tmp_path / 'molecules', folder


def test_raw_cgenff_is_discovered_and_generates_the_5_0_metadata(raw_maltose):
    root, folder = raw_maltose
    before = files.hashes(folder)

    record = aa_molecules.inspect(root, 'Maltose', family='CGenFF')

    assert record['valid'] and record['executable']
    assert record['capabilities']['aa_only'] == {'executable': True, 'blockers': []}
    assert record['inputs'] == {'source': 'cgenff', 'stream': 'smiles.str',
                                'molecule': 'smiles.cgenff.mol2', 'coordinate_format': 'mol2'}
    assert record['atom_count'] == 45
    assert set(record['sha256']) == {'smiles.str', 'smiles.cgenff.mol2', 'metadata.json'}
    assert set(record['reference_sha256']) == {'smiles.str', 'smiles.cgenff.mol2', 'molecule.itp', 'molecule.gro'}
    metadata = record['metadata']
    assert metadata['generated'] is True
    assert metadata['molecule_type'] == 'LIG1'
    assert metadata['force_field'] == 'charmm36-feb2026_ljpme_cgenff-5.0.ff'
    assert metadata['water_model'] == 'tip3p' and metadata['net_charge'] == 0
    assert metadata['parameterization'] == 'CGenFF 5.0'
    assert metadata['parameterization_version'] == 'cgenff-5.0'
    assert any('param penalty' in caveat for caveat in metadata['caveats'])
    after = files.hashes(folder)
    assert {name: digest for name, digest in after.items() if name != 'metadata.json'} == before
    assert after['metadata.json'] == record['sha256']['metadata.json']

    selected = aa_molecules.selection(root, 'Maltose', run_type='aa_only', family='CGenFF')
    aa_molecules.verify_selection(root, selected)
    assert selected['inputs'] == record['inputs']


def test_raw_cgenff_context_and_preview_read_the_converted_topology(raw_maltose):
    root, _folder = raw_maltose
    context = mapping_context.build_context(root, 'Maltose', family='CGenFF')
    assert len(context['atoms']) == 45 and len(context['bonds']) == 46
    assert context['atoms'][0]['name'] == 'O1' and context['atoms'][0]['residue'] == 'LIG1'
    assert context['source_quality']['chemical_sources'] == ['smiles.cgenff.mol2']


def test_the_cgenff_output_mol2_is_the_one_matched_not_the_gasteiger_input(raw_maltose):
    root, folder = raw_maltose
    (folder / 'smiles.cgenff.mol2').unlink()

    record = aa_molecules.inspect(root, 'Maltose', family='CGenFF')

    assert not record['valid']
    assert 'atom names match its ATOM order' in ' '.join(record['issues'])


def test_a_converted_itp_pair_takes_precedence_over_raw_cgenff(raw_maltose):
    _root, folder = raw_maltose
    (folder / 'molecule.itp').write_text('[ moleculetype ]\nLIG1 3\n[ atoms ]\n1 C 1 LIG1 C1 1 0 12\n')
    (folder / 'molecule.gro').write_text('Example\n1\n    1LIG1     C1    1   0.000   0.000   0.000\n1 1 1\n')

    inputs = aa_molecules.discover(folder)

    assert inputs == {'topology': 'molecule.itp', 'coordinates': 'molecule.gro', 'coordinate_format': 'gro'}


def test_a_mismatched_force_field_tree_is_refused_by_the_converter(raw_maltose):
    root, folder = raw_maltose
    (folder / 'metadata.json').write_text(json.dumps({
        'name': 'Maltose', 'molecule_type': 'LIG1', 'net_charge': 0,
        'force_field': 'charmm36-feb2026_cgenff-4.6.ff', 'water_model': 'tip3p'}))

    record = aa_molecules.inspect(root, 'Maltose', family='CGenFF')

    assert not record['valid']
    assert 'cgenff-5.0' in ' '.join(record['issues'])


def test_prepare_converts_raw_cgenff_into_run_local_generated_files(raw_maltose, tmp_path, monkeypatch):
    root, folder = raw_maltose
    selected = aa_molecules.selection(root, 'Maltose', run_type='aa_only', family='CGenFF')
    before = files.hashes(folder)
    run = tmp_path / 'run'
    run.mkdir()
    monkeypatch.setattr(aa_adapter, 'tool_metadata', lambda: {})
    monkeypatch.setattr(aa_adapter, 'gromacs_flavour', lambda *arguments, **keywords: 'mpi')

    aa_adapter.prepare_run(run, root, selected,
                           {'force_field': 'charmm36-feb2026_ljpme_cgenff-5.0', 'box_nm': 4.0})

    assert files.hashes(folder) == before
    prepared = run / 'inputs/common/molecule'
    assert sorted(path.name for path in prepared.iterdir()) == ['molecule.gro', 'molecule.itp']
    converted = aa_molecules.materialize_cgenff(folder, selected['inputs'])
    assert (prepared / 'molecule.itp').read_text() == converted.itp
    assert (prepared / 'molecule.gro').read_text() == aa_molecules.pdb_gro(converted.pdb)
    assert 'LIG1' in (prepared / 'molecule.itp').read_text()
    assert '[ dihedraltypes ]' in (prepared / 'molecule.itp').read_text()
    manifest = json.loads((run / 'manifest.json').read_text())
    record = manifest['input_preparation']['cgenff']
    assert record['residue'] == 'LIG1' and record['stream_version'] == '5.0'
    assert record['force_field'] == 'charmm36-feb2026_ljpme_cgenff-5.0'
    assert record['converter']['sha256'] == cgenff.CONVERTER_EXPECTED_SHA256
    assert manifest['python_modules']['cgenff_conversion'] == {'name': 'cgenff_conversion', 'version': 1}
    molecule_refs = {entry['label'] for entry in manifest['inputs'] if entry['role'] == 'molecule'}
    assert molecule_refs == {'CGenFF/Maltose/smiles.str', 'CGenFF/Maltose/smiles.cgenff.mol2',
                             'CGenFF/Maltose/metadata.json'}


def test_prepare_refuses_a_force_field_tree_that_does_not_match_the_stream_version(raw_maltose, tmp_path, monkeypatch):
    root, _folder = raw_maltose
    selected = aa_molecules.selection(root, 'Maltose', run_type='aa_only', family='CGenFF')
    run = tmp_path / 'run'
    run.mkdir()
    monkeypatch.setattr(aa_adapter, 'tool_metadata', lambda: {})
    monkeypatch.setattr(aa_adapter, 'gromacs_flavour', lambda *arguments, **keywords: 'mpi')

    with pytest.raises(ValueError, match='cgenff-5.0'):
        aa_adapter.prepare_run(run, root, selected,
                               {'force_field': 'charmm36-feb2026_cgenff-4.6', 'box_nm': 4.0})
