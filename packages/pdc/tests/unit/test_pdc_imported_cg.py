"""Imported CG models as pdc detergents: listed templates, mapping-free builds and preview wording.

An imported model lives in the workspace's `imported_cg/<id>/` store, which may lie outside the project root, and
carries its own `solute.itp` + `solute.gro` and generated `micelle_template.json`. These tests build the record through
`cg_imports.create` (with the GROMACS preprocessing check stubbed) and exercise the pdc paths that consume it: the
template list, `prepare`'s mapping-free branch, the failed-check refusal, and the preview's beads and wording.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from dashboard.models import cg_imports
from detergent_pdc.execution import pdc_preview
from detergent_pdc.execution.adapters import pdc
from detergent_pdc.execution.scripts import pdc_build

from tests.harness.pdc_fixtures import (
    inputs_dir,
    molecule_tree,
    prepared_run,
    settings_of,
    system_stage,
)
from tests.harness.support import PROJECT_ROOT

CG_FIXTURE = PROJECT_ROOT / 'packages/core/tests/fixtures/cg_og'


def imported_tree(tmp_path: Path) -> Path:
    """A molecule tree with the CG OG versioned molecule and an `OG` directory to attach an import to."""
    root = molecule_tree(tmp_path)
    shutil.copytree(CG_FIXTURE, root / 'molecules' / 'OG' / 'v1')
    metadata = root / 'molecules' / 'OG' / 'v1' / 'metadata.json'
    metadata.write_text(json.dumps({**json.loads(metadata.read_text()), 'version': 'v1'}))
    return root


def import_model(monkeypatch, root: Path, *, status: str = 'passed', name: str = 'our imported OG'):
    """Store one imported model attached to `OG`, with the preprocessing check reporting `status`."""
    def check(topology_text, coordinates_text, molecule_type, **kwargs):
        return {'checked_at': '2026-12-17T00:00:00+00:00',
                'force_field': {'name': 'martini_v3.0.0.itp', 'version': '3.0.0'},
                'gromacs': {'path': '/stub/gmx', 'version': 'stub'},
                'status': status,
                'detail': '' if status == 'passed' else f'stub grompp {status} detail'}
    monkeypatch.setattr(cg_imports, 'preprocess_check', check)
    return cg_imports.create(
        molecule_id='OG', name=name, source='pdc test import',
        topology_name='molecule.itp', topology_text=(CG_FIXTURE / 'molecule.itp').read_text(),
        coordinates_name='molecule.gro', coordinates_text=(CG_FIXTURE / 'molecule.gro').read_text(),
        molecule_root=root / 'molecules')


def template_of(record: dict) -> str:
    return str(cg_imports.folder(record['id']) / cg_imports.TEMPLATE)


def test_the_template_list_carries_an_imported_cg_model_beside_the_molecule_folders(tmp_path, monkeypatch):
    root = imported_tree(tmp_path)
    record = import_model(monkeypatch, root)

    entries = pdc._templates(root)
    imported = [entry for entry in entries if entry.get('kind') == 'imported']

    assert len(imported) == 1
    entry = imported[0]
    assert entry['id'] == f"OG:OG:imported:{record['id']}"
    assert entry['name'] == record['name']
    assert entry['molecule'] == 'OG' and entry['residue'] == 'OG'
    assert entry['template'] == template_of(record)
    assert Path(entry['template']).is_absolute(), 'an imported template may live outside the project root'
    assert entry['files_present'] is True and entry['missing_files'] == []
    assert entry['registered_type'] == 'imported CG model'
    assert entry['imported_id'] == record['id']
    said = ' '.join(entry['limitations'])
    assert 'imported CG model' in said and 'no mapping' in said
    assert 'one centre per molecule' not in said
    # The CG-only molecule folder is still listed as its own template and is not marked imported.
    molecule_folders = [entry for entry in entries if entry.get('kind') != 'imported'
                        and entry['molecule'] == 'OG']
    assert [entry['id'] for entry in molecule_folders] == ['OG:OG:v1']


def test_the_template_list_reports_a_missing_imported_file(tmp_path, monkeypatch):
    root = imported_tree(tmp_path)
    record = import_model(monkeypatch, root)
    (cg_imports.folder(record['id']) / cg_imports.COORDINATES).unlink()

    entry = next(entry for entry in pdc._templates(root) if entry.get('kind') == 'imported')

    assert entry['files_present'] is False
    assert 'solute.gro' in entry['missing_files']


def test_an_imported_template_prepares_from_its_own_topology_and_geometry_without_a_mapping(tmp_path, monkeypatch):
    root = imported_tree(tmp_path)
    record = import_model(monkeypatch, root)
    run = prepared_run(tmp_path, template=template_of(record), project_root=root, protein=None,
                       settings={'aggregation_number': 4})

    settings = settings_of(run)
    model = settings['detergent_model']
    assert model['mapping'] is None and model['kind'] == 'cg'
    assert model['molecule'] == 'OG' and model['molecule'] != record['id'], \
        'the attached molecule id, not the imported record id'
    assert model['residue'] == 'OG' and model['beads'] == 3
    assert model['imported_id'] == record['id'] and model['imported_name'] == record['name']
    parameterization = model['parameterization']
    assert parameterization['kind'] == 'imported'
    assert parameterization['imported_id'] == record['id']
    assert parameterization['name'] == record['name']
    assert parameterization['molecule_id'] == 'OG' and parameterization['residue'] == 'OG'
    assert parameterization['topology_sha256'] == record['files']['topology']['sha256']
    assert parameterization['coordinates_sha256'] == record['files']['coordinates']['sha256']
    assert parameterization['preprocess_check']['status'] == 'passed'
    assert model['source'].startswith('the imported CG model')

    manifest = json.loads((run / 'manifest.json').read_text())
    said = ' '.join(manifest['limitations'])
    assert 'imported CG model' in said and record['name'] in said and record['id'] in said
    assert 'no mapping' in said and 'no conformation library' in said
    assert 'one centre per molecule' not in said

    geometry = json.loads((inputs_dir(run) / pdc.DETERGENT_GEOMETRY).read_text())
    assert [bead['name'] for bead in geometry['beads']] == ['TAIL1', 'TAIL2', 'HEAD']
    assert [bead['type'] for bead in geometry['beads']] == ['C1', 'C1', 'P1']
    assert geometry['beads'][0]['position'] == pytest.approx([-0.47, 0.0, 0.0])
    assert geometry['beads'][2]['position'] == pytest.approx([0.47, 0.0, 0.0])
    assert (inputs_dir(run) / pdc.DETERGENT_TOPOLOGY).read_text().rstrip() == (
        CG_FIXTURE / 'molecule.itp').read_text().rstrip()
    assert settings['tail_beads'] == ['TAIL1', 'TAIL2']
    assert "imported CG model's own topology" in settings['tail_beads_source']

    roles = {entry['role']: entry for entry in manifest['inputs']}
    assert roles['detergent_template']['kind'] == 'store'
    assert roles['detergent_template']['root'] == 'workspace'
    assert roles['detergent_template']['path'].endswith('solute.itp')
    assert roles['detergent_model']['kind'] == 'store'
    assert roles['detergent_model']['root'] == 'workspace'


def test_an_imported_template_builds_the_system_from_its_own_beads(tmp_path, monkeypatch):
    root = imported_tree(tmp_path)
    record = import_model(monkeypatch, root)
    run = prepared_run(tmp_path, template=template_of(record), project_root=root, protein=None,
                       settings={'aggregation_number': 4})
    stage = system_stage(run)

    assert pdc_build.build(stage) == 0

    top = (stage / 'system.top').read_text()
    assert re.search(r'^\[ molecules \]$', top, re.M)
    assert re.search(r'^OG\s+4$', top, re.M), top
    report = json.loads((stage / 'prepare_report.json').read_text())
    assert report['valid'] and report['placed_detergents'] == 4
    assert report['atoms'] == 4 * 3
    assert report['detergent_model']['parameterization']['kind'] == 'imported'


@pytest.mark.parametrize('status', ['failed', 'unavailable'])
def test_an_import_whose_preprocessing_check_did_not_pass_is_refused(tmp_path, monkeypatch, status):
    root = imported_tree(tmp_path)
    record = import_model(monkeypatch, root, status=status)

    with pytest.raises(ValueError) as error:
        pdc.prepare(tmp_path / 'run', template=template_of(record),
                    settings={'seed': 1, 'aggregation_number': 4}, project_root=root)

    message = str(error.value)
    assert 'preprocessing' in message and status in message


def test_readiness_refuses_an_import_whose_preprocessing_check_failed(tmp_path, monkeypatch):
    root = imported_tree(tmp_path)
    record = import_model(monkeypatch, root, status='failed')

    answer = pdc.readiness(protein=None, template=template_of(record), project_root=root)

    assert answer['ready'] is False
    assert any('preprocessing' in blocker for blocker in answer['blockers']), answer['blockers']


def test_an_imported_record_changed_since_import_is_refused(tmp_path, monkeypatch):
    root = imported_tree(tmp_path)
    record = import_model(monkeypatch, root)
    (cg_imports.folder(record['id']) / cg_imports.TOPOLOGY).write_text('; tampered topology\n')

    with pytest.raises(ValueError) as error:
        pdc.prepare(tmp_path / 'run', template=template_of(record),
                    settings={'seed': 1, 'aggregation_number': 4}, project_root=root)

    message = str(error.value)
    assert 'solute.itp changed since it was imported' in message


def test_the_preview_draws_an_imported_models_beads_and_does_not_say_one_centre(tmp_path, monkeypatch):
    root = imported_tree(tmp_path)
    record = import_model(monkeypatch, root)

    answer = pdc_preview.preview(project_root=root, cache_root=tmp_path / 'cache',
                                 template=template_of(record), seed=20261013, aggregation_number=4,
                                 molecule_id='OG')

    assert answer['valid'] is True, answer['reasons']
    basis = answer['basis']
    assert basis['detergent_representation'] != 'one centre per molecule'
    assert 'beads' in basis['detergent_representation']
    assert basis['detergent'] == 'OG' and basis['residue'] == 'OG'
    assert basis['beads'] == 4 * 3
    assert basis['detergent_terms']['source'].startswith('the imported CG model')
    assert basis['detergent_terms']['terms'] == 0
    assert 'CONECT' in answer['pdb'], 'the imported topology supplies the bonds the picture draws'


def test_the_preview_refuses_an_import_whose_preprocessing_check_failed(tmp_path, monkeypatch):
    root = imported_tree(tmp_path)
    record = import_model(monkeypatch, root, status='failed')

    answer = pdc_preview.preview(project_root=root, cache_root=tmp_path / 'cache',
                                 template=template_of(record), seed=20261013, aggregation_number=4,
                                 molecule_id='OG')

    assert answer['valid'] is False and answer['pdb'] is None
    assert any('preprocessing' in reason for reason in answer['reasons']), answer['reasons']


def test_the_preview_draws_a_cg_molecule_folders_beads_without_a_mapping(tmp_path):
    root = imported_tree(tmp_path)

    answer = pdc_preview.preview(project_root=root, cache_root=tmp_path / 'cache',
                                 template=str(root / 'molecules' / 'OG' / 'v1' / 'micelle_template.json'),
                                 seed=20261013, aggregation_number=4, molecule_id='OG')

    assert answer['valid'] is True, answer['reasons']
    assert answer['basis']['detergent_representation'] != 'one centre per molecule'
    assert answer['basis']['beads'] == 4 * 3
