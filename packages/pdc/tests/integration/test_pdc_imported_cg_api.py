"""Imported CG models through the pdc routes: the catalogue lists them and the preview/readiness use them.

The import itself goes through the real `/api/cg-imports` route (with the GROMACS preprocessing check stubbed), so the
record the pdc routes read is the one the import writes into the test workspace.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from dashboard.models import cg_imports

from tests.harness.support import PROJECT_ROOT

FIXTURE = PROJECT_ROOT / 'packages/core/tests/fixtures/cg_og'
ITP = (FIXTURE / 'molecule.itp').read_text()
GRO = (FIXTURE / 'molecule.gro').read_text()
PASSED = {'status': 'passed', 'checked_at': '2026-12-17T00:00:00+00:00',
          'force_field': {'name': 'martini_v3.0.0.itp', 'version': 'v3.0.0-2121527'},
          'gromacs': {'path': '/fake/gmx', 'version': '2026.3'}}
FAILED = {**PASSED, 'status': 'failed', 'detail': 'grompp: No default bond types'}


@pytest.fixture
def preprocess_ok(monkeypatch):
    monkeypatch.setattr(cg_imports, 'preprocess_check', lambda *arguments, **keywords: dict(PASSED))


def body(name='OG model', **overrides):
    values = {'molecule_id': 'DDM', 'molecule_family': 'Swiss-Param', 'name': name,
              'topology': {'name': 'molecule.itp', 'text': ITP},
              'coordinates': {'name': 'molecule.gro', 'text': GRO}}
    values.update(overrides)
    return values


def imported(dashboard, name='OG model', **overrides):
    response = dashboard.client.post('/api/cg-imports', json=body(name, **overrides))
    assert response.status_code == 201, response.get_json()
    return response.get_json()['record']


def imported_template(dashboard, record):
    catalog = dashboard.client.get('/api/pdc/catalog').get_json()
    return next(entry for entry in catalog['templates']
                if entry.get('kind') == 'imported' and entry.get('imported_id') == record['id'])


def test_the_catalog_lists_an_imported_cg_model_as_a_pdc_template(dashboard, preprocess_ok):
    record = imported(dashboard)

    entry = imported_template(dashboard, record)

    assert entry['id'] == f"DDM:OG:imported:{record['id']}"
    assert entry['name'] == record['name']
    assert entry['molecule'] == 'DDM' and entry['residue'] == 'OG'
    assert Path(entry['template']).is_absolute()
    assert Path(entry['template']).is_file()
    assert entry['files_present'] is True and entry['missing_files'] == []
    assert entry['registered_type'] == 'imported CG model'
    assert 'imported' in ' '.join(entry['limitations'])


def test_the_preview_route_draws_an_imported_cg_models_beads(dashboard, preprocess_ok):
    record = imported(dashboard)
    entry = imported_template(dashboard, record)

    response = dashboard.client.get('/api/pdc/preview/placement', query_string={
        'template': entry['template'], 'molecule_id': 'DDM', 'aggregation_number': 4, 'pdc_seed': 20261013})

    assert response.status_code == 200, response.get_json()
    body = response.get_json()
    assert body['valid'] is True, body.get('reasons')
    assert body['basis']['detergent_representation'] != 'one centre per molecule'
    assert body['basis']['detergent'] == 'DDM' and body['basis']['residue'] == 'OG'
    assert body['basis']['beads'] == 4 * 3


def test_the_readiness_route_refuses_a_failed_imported_model(dashboard, preprocess_ok, monkeypatch):
    good = imported(dashboard, 'good imported model')
    good_template = str(cg_imports.folder(good['id']) / cg_imports.TEMPLATE)
    monkeypatch.setattr(cg_imports, 'preprocess_check',
                        lambda *arguments, **keywords: dict(FAILED))
    bad = imported(dashboard, 'bad imported model')
    bad_template = str(cg_imports.folder(bad['id']) / cg_imports.TEMPLATE)

    accepted = dashboard.client.get('/api/readiness', query_string={
        'run_type': 'pdc', 'molecule_id': 'DDM', 'protein': '', 'template': good_template})
    assert accepted.status_code == 200, accepted.get_json()
    accepted_checks = {check['label']: check for check in accepted.get_json()['checks']}
    assert accepted_checks['Imported CG model']['ready'] is True

    refused = dashboard.client.get('/api/readiness', query_string={
        'run_type': 'pdc', 'molecule_id': 'DDM', 'protein': '', 'template': bad_template})
    assert refused.status_code == 200, refused.get_json()
    payload = refused.get_json()
    assert payload['ready'] is False
    assert any('preprocessing' in blocker for blocker in payload['blockers']), payload['blockers']
    checks = {check['label']: check for check in payload['checks']}
    assert checks['Imported CG model']['ready'] is False
