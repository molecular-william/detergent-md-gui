"""Imported CG models through the routes and the single-molecule CG run kind."""
import json

import pytest
from dashboard.execution.adapters import cg_import, cg_run, composition
from dashboard.execution.coordination import admission
from dashboard.execution.coordination import coordinator as coordinator_module
from dashboard.models import cg_imports
from dashboard.web.routes import runs as runs_route

from tests.harness.support import PROJECT_ROOT

pytestmark = pytest.mark.usefixtures('gpu_host')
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
    monkeypatch.setattr(cg_import.tools, 'tool_path', lambda name, **keywords: '/fake/gmx')


@pytest.fixture
def quiet_worker(monkeypatch):
    monkeypatch.setattr(coordinator_module.Coordinator, 'run_job', lambda *arguments, **keywords: None)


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


def run_payload(record):
    return {'run_type': 'cg', 'molecule_id': 'DDM', 'molecule_family': 'Swiss-Param',
            'detergent': 'DDM', 'method': 'fast_forward',
            'parameterization': {'kind': 'imported', 'imported_id': record['id']}}


def test_the_import_route_stores_lists_and_deletes_a_model(dashboard, preprocess_ok):
    record = imported(dashboard)
    identifier = record['id']
    assert record['checks']['preprocess']['status'] == 'passed'
    listed = dashboard.client.get('/api/cg-imports', query_string={'molecule_id': 'DDM'})
    assert listed.status_code == 200 and [item['id'] for item in listed.get_json()['models']] == [identifier]
    one = dashboard.client.get(f'/api/cg-imports/{identifier}')
    assert one.status_code == 200 and one.get_json()['record'] == record
    assert dashboard.client.get('/api/cg-imports/not-an-id').status_code == 400

    refused = dashboard.client.delete(f'/api/cg-imports/{identifier}', json={})
    assert refused.status_code == 400 and 'confirm' in refused.get_json()['error']
    deleted = dashboard.client.delete(f'/api/cg-imports/{identifier}', json={'confirm': True})
    assert deleted.status_code == 200 and deleted.get_json()['deleted'] is True
    assert cg_imports.records() == []
    assert dashboard.client.get(f'/api/cg-imports/{identifier}').status_code == 404


def test_the_import_route_accepts_a_top_topology_and_reduces_it_to_the_molecule(dashboard, preprocess_ok):
    top = '#include "martini_v3.0.0.itp"\n' + ITP + '\n[ system ]\nOG in water\n[ molecules ]\nOG 1\n'
    response = dashboard.client.post('/api/cg-imports', json=body(
        'top model', topology={'name': 'model.top', 'text': top}))
    assert response.status_code == 201, response.get_json()
    record = response.get_json()['record']
    assert record['sources']['topology']['name'] == 'model.top'
    assert record['removed_sections'] == ['system', 'molecules']
    assert record['force_field_include_removed'] is True
    stored = (cg_imports.folder(record['id']) / 'solute.itp').read_text()
    assert '[ system ]' not in stored and '[ molecules ]' not in stored
    assert 'martini_v3.0.0' not in stored
    assert record['model'] == {'molecule_type': 'OG', 'residue': 'OG', 'beads': 3, 'net_charge': 0.0}


def test_the_import_route_refuses_bad_files_a_missing_molecule_and_a_duplicate_name(dashboard, preprocess_ok):
    imported(dashboard)
    duplicate = dashboard.client.post('/api/cg-imports', json=body('og model'))
    assert duplicate.status_code == 409 and 'already has' in duplicate.get_json()['error']
    missing = dashboard.client.post('/api/cg-imports', json=body('other', molecule_id='NOWHERE'))
    assert missing.status_code == 400 and 'not a molecule' in missing.get_json()['error']
    bad = dashboard.client.post('/api/cg-imports', json=body(
        'broken', coordinates={'name': 'molecule.gro', 'text': GRO.replace('TAIL1', 'OTHER', 1)}))
    assert bad.status_code == 400
    assert len(cg_imports.records()) == 1


def test_by_default_an_import_checks_the_files_and_the_preprocessing(dashboard, monkeypatch):
    calls = []

    def check(topology, coordinates, molecule_type, **keywords):
        calls.append(molecule_type)
        return dict(PASSED)

    monkeypatch.setattr(cg_imports, 'preprocess_check', check)
    record = imported(dashboard)
    assert calls == ['OG'] and record['model']['molecule_type'] == 'OG'


def test_readiness_accepts_a_passed_import_and_refuses_a_failed_one(dashboard, preprocess_ok, monkeypatch):
    good = imported(dashboard, 'good model')
    query = {**run_payload(good), 'parameterization': json.dumps({'kind': 'imported', 'imported_id': good['id']})}
    ready = dashboard.client.get('/api/readiness', query_string=query)
    assert ready.status_code == 200, ready.get_json()
    assert ready.get_json()['ready'] is True, ready.get_json()

    def failed(*arguments, **keywords):
        return dict(FAILED)

    monkeypatch.setattr(cg_imports, 'preprocess_check', failed)
    bad = imported(dashboard, 'bad model')
    query = {**run_payload(bad), 'parameterization': json.dumps({'kind': 'imported', 'imported_id': bad['id']})}
    refused = dashboard.client.get('/api/readiness', query_string=query).get_json()
    assert refused['ready'] is False
    assert any('preprocessing check is failed' in blocker for blocker in refused['blockers'])
    assert any('No default bond types' in blocker for blocker in refused['blockers'])


def test_an_imported_model_bound_to_another_molecule_is_refused(dashboard, preprocess_ok):
    record = imported(dashboard)
    other = imported(dashboard, 'DM model', molecule_id='DM')
    query = {**run_payload(record), 'molecule_id': 'DM',
             'parameterization': json.dumps({'kind': 'imported', 'imported_id': record['id']})}
    refused = dashboard.client.get('/api/readiness', query_string=query).get_json()
    assert refused['ready'] is False
    assert any('belongs to DDM, not DM' in blocker for blocker in refused['blockers'])
    assert other['molecule_id'] == 'DM'


def test_defaults_and_preview_know_the_imported_kind(dashboard, preprocess_ok):
    defaults = dashboard.client.get('/api/defaults', query_string={
        'run_type': 'cg', 'parameterization_kind': 'imported'})
    assert defaults.status_code == 200, defaults.get_json()
    assert defaults.get_json()['values'] == composition.stage_defaults('draft-smoke-reference')['values']
    assert 'CG' in defaults.get_json()['sources'] and 'imported' in defaults.get_json()['sources']
    record = imported(dashboard)
    preview = dashboard.client.get('/api/new-run/preview', query_string={
        'run_type': 'cg', 'molecule_id': 'DDM',
        'parameterization': json.dumps({'kind': 'imported', 'imported_id': record['id']})})
    assert preview.status_code == 200
    assert preview.get_json()['available'] is False
    assert 'an imported run' in preview.get_json()['message']


def test_a_queued_imported_run_records_its_model_and_blocks_deletion(dashboard, preprocess_ok, quiet_worker):
    record = imported(dashboard)
    response = dashboard.client.post('/', json=run_payload(record))
    assert response.status_code == 201, response.get_json()
    job = response.get_json()
    assert job['run_type'] == 'cg'
    assert job['parameterization'] == {'kind': 'imported', 'imported_id': record['id']}
    busy = dashboard.client.delete(f'/api/cg-imports/{record["id"]}', json={'confirm': True})
    assert busy.status_code == 409 and 'used by run' in busy.get_json()['error']
    assert cg_imports.get(record['id'])['id'] == record['id']


def test_deletion_is_refused_for_an_osmotic_job_that_names_the_model_in_its_settings(dashboard, preprocess_ok):
    record = imported(dashboard)
    dashboard.coordinator.database().replace([{
        'id': 'osmoticjob0001', 'status': 'running', 'run_type': 'osmotic',
        'settings': {'imported_id': record['id']}}])
    busy = dashboard.client.delete(f'/api/cg-imports/{record["id"]}', json={'confirm': True})
    assert busy.status_code == 409 and 'osmoticjob0001' in busy.get_json()['error']


def test_prepare_stages_the_imported_model_and_records_its_source(dashboard, preprocess_ok, monkeypatch, tmp_path):
    record = imported(dashboard)
    monkeypatch.setattr(cg_import, 'tool_metadata', lambda: {})
    run = tmp_path / 'run'
    prepared = cg_run.prepare(run, run_payload(record))

    assert prepared['run_type'] == 'cg' and prepared['workflow_version'] == cg_import.VERSION
    assert prepared['parameterization']['kind'] == 'imported'
    assert prepared['parameterization']['imported_id'] == record['id']
    assert prepared['parameterization']['topology_sha256'] == record['files']['topology']['sha256']
    assert prepared['molecule_id'] == 'DDM'
    assert prepared['cg_names'] == {'residue_name': 'OG', 'initial_itp': 'OG.itp', 'final_itp': 'OG.itp'}
    assert prepared['stage_plan'] == ['CG simulation', 'CG assessment']
    assert prepared['mdp_profiles'] == composition.MDP_PROFILES
    assert prepared['scientifically_validated'] is False
    assert any('imported ITP + GRO' in limitation for limitation in prepared['limitations'])
    stages = run / 'stages'
    assert (stages / '2_mapping/mapped.gro').read_text() == GRO
    assert (stages / '3_initial_CG/OG.itp').read_text() == ITP
    system = (stages / '4_CG_sim/system_EMPTY.top').read_text()
    assert 'martini_v3.0.0.itp' in system and '#include "OG.itp"' in system
    assert '[ molecules ]\nOG 1' in system
    for name in ('CG_min', 'CG_equil', 'CG_prod'):
        assert (stages / f'4_CG_sim/inputs/{name}.mdp').is_file()
    assert not list(run.rglob('*.sh')) and not list(run.rglob('*.py'))
    input_record = json.loads((run / 'inputs/inputs.json').read_text())
    kinds = {entry['label']: entry['kind'] for entry in input_record['inputs']}
    assert kinds['solute.itp'] == 'store' and kinds['solute.gro'] == 'store'
    assert kinds['record.json'] == 'store'
    assert kinds['2_mapping/mapped.gro'] == 'generated'


def test_prepare_refuses_a_failed_or_tampered_import(dashboard, preprocess_ok, monkeypatch, tmp_path):
    record = imported(dashboard)
    folder = cg_imports.folder(record['id'])
    stored = json.loads((folder / 'record.json').read_text())
    stored['checks']['preprocess'] = dict(FAILED)
    (folder / 'record.json').write_text(json.dumps(stored))
    with pytest.raises(ValueError, match='preprocessing check is failed'):
        cg_run.prepare(tmp_path / 'failed', run_payload(record))

    (folder / 'record.json').write_text(json.dumps(record))
    (folder / 'solute.gro').write_text(GRO.replace('TAIL1', 'TAIL9'))
    with pytest.raises(ValueError, match='changed since it was imported'):
        cg_run.prepare(tmp_path / 'tampered', run_payload(record))


def test_admission_accepts_an_imported_parameterization_and_refuses_a_missing_id():
    admission.validate_run_type({'run_type': 'cg', 'molecule_id': 'DDM',
                                 'parameterization': {'kind': 'imported', 'imported_id': 'abc'}})
    with pytest.raises(ValueError, match='imported_id'):
        admission.validate_run_type({'run_type': 'cg', 'molecule_id': 'DDM',
                                     'parameterization': {'kind': 'imported'}})
    with pytest.raises(ValueError, match='cannot include mapping_candidate'):
        admission.validate_run_type({'run_type': 'cg', 'molecule_id': 'DDM', 'mapping_candidate': 'x.json',
                                     'parameterization': {'kind': 'imported', 'imported_id': 'abc'}})


def test_a_retry_payload_carries_the_imported_model():
    assert runs_route._parameterization_of(
        {'parameterization': {'kind': 'imported', 'imported_id': 'abc'}}) == \
        {'kind': 'imported', 'imported_id': 'abc'}
    assert runs_route._parameterization_of({'cg_model_kind': 'imported', 'imported_id': 'abc'}) == \
        {'kind': 'imported', 'imported_id': 'abc'}
