"""The Water-octanol panel's Molecule class: own revisions, the published reference classes and their refusals.

The panel is answered from a fixture catalogue so the test controls the classes, entries and their charged flags.
One test posts a reference launch and checks the body: the class and entry are sent together, and no revision is.
"""
import json
import re

from playwright.sync_api import expect

from tests.harness import browser

LAMBDAS = [0.0, 0.005, 0.01, 0.02, 0.04, 0.08, 0.16, 0.24, 0.32, 0.40, 0.50,
           0.60, 0.68, 0.76, 0.84, 0.92, 0.96, 0.98, 1.0]


def catalogue():
    return {
        'models': [{
            'record': 'Own-model', 'molecule': 'Maltose', 'beads': 8, 'charge': 0.0, 'revision': 2,
            'revisions': [{'revision': 1, 'created_at': None, 'current': False},
                          {'revision': 2, 'created_at': None, 'current': True}],
            'box_nm': 6.0, 'octanol_molecules': 823, 'nearest_image_nm': 2.5, 'aa_reference': {},
        }],
        'unavailable': [],
        'classes': [
            {'id': 'own', 'label': 'Own Parameterizations', 'reference': False},
            {'id': 'sugars', 'label': 'M3 Sugars', 'reference': True, 'available': True, 'reason': None,
             'sources': [], 'entries': [
                 {'id': 'SUCR', 'moleculetype': 'SUCR', 'beads': 8, 'charge': 0.0, 'eligible': True, 'reason': None},
                 {'id': 'GLA', 'moleculetype': 'GLA', 'beads': 5, 'charge': -1.0, 'eligible': False,
                  'reason': 'GLA carries a nonzero bead charge; the transfer protocol decouples an uncharged model only'},
             ]},
            {'id': 'lipids', 'label': 'M3 Lipids', 'reference': True, 'available': True, 'reason': None,
             'sources': [], 'entries': [
                 {'id': 'DOPC', 'moleculetype': 'DOPC', 'beads': 12, 'charge': 0.0, 'eligible': False,
                  'reason': 'DOPC carries a nonzero bead charge; the transfer protocol decouples an uncharged model '
                            'only'},
             ]},
            {'id': 'small-molecules', 'label': 'M3 Small Molecules', 'reference': True, 'available': True,
             'reason': None, 'sources': [], 'entries': [
                 {'id': 'BENZ', 'moleculetype': 'BENZ', 'beads': 3, 'charge': 0.0, 'eligible': True, 'reason': None},
             ]},
        ],
        'defaults': {'transfer_temperature_k': 300, 'transfer_production_ps': 20000.0,
                     'transfer_equilibration_ps': 500.0, 'transfer_box_nm': 6.0},
        'lambdas': LAMBDAS,
        'solvents': ['water', 'octanol'],
    }


def serve_panel(page, captures, runs=(), presets=(), default=None):
    page.route(re.compile(r'/api/transfer/catalogue'), lambda route: route.fulfill(json=catalogue()))
    page.route(re.compile(r'/api/jobs\?'), lambda route: route.fulfill(
        json={'jobs': list(runs), 'total': len(runs), 'page': 1, 'limit': 20}))
    page.route(re.compile(r'/api/setting-presets\?'), lambda route: route.fulfill(
        json={'presets': list(presets), 'default': default}))

    def launch(route):
        captures['body'] = json.loads(route.request.post_data or '{}')
        route.fulfill(status=201, json={'run_id': 'run123', 'label': 'SUCR water-octanol transfer',
                                        'molecule': 'SUCR', 'revision': None, 'molecule_class': 'sugars',
                                        'windows': 38})

    page.route(re.compile(r'/api/transfer/runs$'), launch)


def open_panel(page, base_url):
    def ready(page):
        expect(page.locator('#water-octanol:not([hidden])')).to_be_visible()
        page.wait_for_function(
            "() => document.querySelectorAll('.transfer-class option').length > 1"
            " && document.querySelectorAll('.transfer-model option').length > 0", timeout=30000)

    return browser.open_panel(page, base_url, '/detergent-validation/water-octanol', ready=ready)


def test_switching_to_a_reference_class_lists_its_entries_and_disables_revisions(dashboard, live_page):
    page, errors = live_page
    captures = {}
    serve_panel(page, captures)
    open_panel(page, live_page.base_url)

    class_select = page.locator('select[name="transfer_molecule_class"]')
    model_select = page.locator('select[name="transfer_parameterization"]')
    revision = page.locator('select[name="transfer_revision"]')
    expect(class_select.locator('option')).to_have_text(
        ['Own Parameterizations', 'M3 Sugars', 'M3 Lipids', 'M3 Small Molecules'])
    expect(class_select).to_have_value('own')
    expect(model_select.locator('option').first).to_contain_text('Own-model · Maltose · 8 beads')
    expect(revision).to_be_enabled()
    expect(revision.locator('option')).to_have_count(2)
    expect(revision).to_have_value('2')

    class_select.select_option('sugars')
    expect(model_select.locator('option')).to_have_count(2)
    expect(model_select.locator('option').nth(0)).to_contain_text('SUCR · 8 beads')
    expect(model_select).to_have_value('SUCR')
    expect(revision).to_be_disabled()
    expect(revision.locator('option')).to_have_text(['Published reference (no revisions)'])
    expect(page.locator('.transfer-fact-molecule')).to_have_text('SUCR')
    expect(page.locator('.transfer-fact-frame')).to_have_text('built from the reference topology')
    expect(page.locator('.transfer-summary-model')).to_contain_text('SUCR · M3 Sugars')
    expect(page.locator('.transfer-start')).to_be_enabled()

    # A charged entry is visible but disabled, and choosing its class shows the reason instead of a launch.
    class_select.select_option('lipids')
    expect(model_select.locator('option').first).to_contain_text('DOPC · 12 beads · charged')
    expect(model_select.locator('option').first).to_have_js_property('disabled', True)
    expect(page.locator('.transfer-start')).to_be_disabled()
    expect(page.locator('.transfer-refusal')).to_be_visible()
    expect(page.locator('.transfer-refusal')).to_contain_text('nonzero bead charge')

    class_select.select_option('small-molecules')
    expect(model_select.locator('option').first).to_contain_text('BENZ · 3 beads')
    expect(model_select).to_have_value('BENZ')
    expect(page.locator('.transfer-start')).to_be_enabled()
    assert not errors


def test_launching_a_reference_posts_the_class_and_entry_without_a_revision(dashboard, live_page):
    page, errors = live_page
    captures = {}
    serve_panel(page, captures)
    open_panel(page, live_page.base_url)

    page.locator('select[name="transfer_molecule_class"]').select_option('sugars')
    page.locator('.transfer-start').click()
    for _ in range(100):
        if 'body' in captures:
            break
        page.wait_for_timeout(50)
    body = captures['body']
    assert body['molecule_class'] == 'sugars'
    assert body['parameterization'] == 'SUCR'
    assert 'revision' not in body
    assert body['transfer_temperature_k'] == 300
    assert body['transfer_lambdas'] == LAMBDAS
    expect(page.locator('.transfer-refusal')).to_be_hidden()
    assert not errors


def test_the_runs_table_shows_the_parameterization_revision_or_m3_reference(dashboard, live_page):
    """Each row names the saved parameterization revision it used, or M3 Reference for a published entry."""
    page, errors = live_page
    captures = {}
    runs = [
        {'id': 'own-run-000001', 'label': 'Maltose water–octanol transfer', 'status': 'failed',
         'parameterization': {'kind': 'transfer', 'record': 'Maltose-automatic-mapping-builder-v0-1',
                              'revision': 9}},
        {'id': 'ref-run-000002', 'label': 'LAC water–octanol transfer', 'status': 'failed',
         'parameterization': {'kind': 'transfer', 'record': 'LAC', 'revision': None,
                              'molecule_class': 'sugars', 'reference': 'LAC'}},
        {'id': 'imp-run-000003', 'label': 'Imported Maltose water–octanol transfer', 'status': 'failed',
         'parameterization': {'kind': 'imported', 'imported_id': '0123456789abcdef',
                              'name': 'Imported Maltose', 'revision': None}},
    ]
    serve_panel(page, captures, runs=runs)
    open_panel(page, live_page.base_url)

    rows = page.locator('.transfer-run-rows tr')
    expect(rows).to_have_count(3)
    expect(page.locator('.transfer-runs-table thead th')).to_have_text(
        ['run', 'label', 'parameterization', 'status', 'result'])
    expect(rows.nth(0).locator('td').nth(2)).to_have_text('Maltose-automatic-mapping-builder-v0-1 · rev 9')
    expect(rows.nth(1).locator('td').nth(2)).to_have_text('M3 Reference')
    expect(rows.nth(2).locator('td').nth(2)).to_have_text('Imported · Imported Maltose')
    assert not errors


def test_switching_back_to_own_restores_the_saved_revision_list(dashboard, live_page):
    page, errors = live_page
    captures = {}
    serve_panel(page, captures)
    open_panel(page, live_page.base_url)

    class_select = page.locator('select[name="transfer_molecule_class"]')
    revision = page.locator('select[name="transfer_revision"]')
    class_select.select_option('sugars')
    expect(revision).to_be_disabled()
    class_select.select_option('own')
    expect(revision).to_be_enabled()
    expect(revision.locator('option')).to_have_count(2)
    expect(revision).to_have_value('2')
    expect(page.locator('select[name="transfer_parameterization"]')).to_have_value('Own-model')
    assert not errors


def test_an_imported_cg_model_class_lists_its_records_and_launches_with_the_imported_id(dashboard, live_page):
    """The Imported CG models class is offered through the catalogue and posts its record id without a revision."""
    page, errors = live_page
    captures = {}
    serve_panel(page, captures)
    data = catalogue()
    data['classes'].append({
        'id': 'imported', 'label': 'Imported CG models', 'reference': False, 'available': True,
        'reason': None, 'sources': [],
        'entries': [{'id': '0123456789abcdef', 'moleculetype': 'MALT', 'name': 'Imported Maltose',
                     'molecule': 'Maltose', 'residue': 'MALT', 'beads': 5, 'charge': 0.0,
                     'eligible': True, 'reason': None}],
    })
    page.route(re.compile(r'/api/transfer/catalogue'), lambda route: route.fulfill(json=data))
    open_panel(page, live_page.base_url)

    class_select = page.locator('select[name="transfer_molecule_class"]')
    model_select = page.locator('select[name="transfer_parameterization"]')
    class_select.select_option('imported')
    expect(model_select.locator('option').first).to_contain_text('Imported Maltose · Maltose · 5 beads')
    expect(model_select).to_have_value('0123456789abcdef')
    expect(page.locator('.transfer-fact-frame')).to_have_text('imported coordinates')
    expect(page.locator('.transfer-start')).to_be_enabled()
    page.locator('.transfer-start').click()
    for _ in range(100):
        if 'body' in captures:
            break
        page.wait_for_timeout(50)
    body = captures['body']
    assert body['molecule_class'] == 'imported'
    assert body['parameterization'] == '0123456789abcdef'
    assert 'revision' not in body
    assert not errors


def preset_settings():
    return {
        'transfer_temperature_k': 310.0,
        'transfer_production_ps': 10000.0,
        'transfer_equilibration_ps': 1000.0,
        'transfer_lambdas': [0.0, 0.5, 1.0],
        'transfer_box_nm': 8.0,
        'nstlog': 50, 'nstenergy': 60, 'nstlist': 30, 'nstcomm': 20,
        'rlist': 1.4, 'rcoulomb': 1.2, 'rvdw': 1.2,
        'mdrun_ntomp': 4, 'mdrun_ranks': 2, 'mdrun_gpu': 1, 'mdrun_cpt': 5,
        'mdrun_stepout': 200, 'mdrun_nb': 'cpu', 'mdrun_update': 'cpu',
    }


def test_loading_a_preset_fills_the_measurement_and_advanced_controls(dashboard, live_page):
    page, errors = live_page
    preset = {'id': 'preset000001', 'name': 'Warm standard', 'run_type': 'transfer',
              'is_default': False, 'settings': preset_settings()}
    serve_panel(page, {}, presets=[preset])
    open_panel(page, live_page.base_url)

    expect(page.locator('.transfer-preset-marker')).to_have_text('Profile defaults')
    page.locator('.transfer-preset-select').select_option(preset['id'])
    page.locator('.transfer-preset-load').click()

    expect(page.locator('input[name="transfer_temperature_k"]')).to_have_value('310')
    expect(page.locator('input[name="transfer_production_ns"]')).to_have_value('10')
    expect(page.locator('input[name="transfer_equilibration_ns"]')).to_have_value('1')
    expect(page.locator('textarea[name="transfer_lambdas_text"]')).to_have_value('0, 0.5, 1')
    expect(page.locator('input[name="transfer_box_nm"]')).to_have_value('8')
    expect(page.locator('input[name="transfer_nstlog"]')).to_have_value('50')
    expect(page.locator('input[name="transfer_rlist"]')).to_have_value('1.4')
    expect(page.locator('input[name="transfer_mdrun_ntomp"]')).to_have_value('4')
    expect(page.locator('select[name="transfer_mdrun_nb"]')).to_have_value('cpu')
    expect(page.locator('.transfer-cost-windows')).to_have_text('6')
    expect(page.locator('.transfer-preset-marker')).to_have_text('Applied preset: Warm standard')
    assert not errors


def test_a_default_transfer_preset_is_applied_when_the_panel_opens(dashboard, live_page):
    page, errors = live_page
    preset = {'id': 'preset000002', 'name': 'Warm standard', 'run_type': 'transfer',
              'is_default': True, 'settings': {**preset_settings(), 'transfer_temperature_k': 315.0}}
    serve_panel(page, {}, presets=[preset], default=preset['id'])
    open_panel(page, live_page.base_url)

    expect(page.locator('input[name="transfer_temperature_k"]')).to_have_value('315')
    expect(page.locator('.transfer-preset-select')).to_have_value(preset['id'])
    expect(page.locator('.transfer-preset-marker')).to_have_text('Applied preset: Warm standard · default')
    assert not errors


def test_saving_a_transfer_preset_posts_its_settings(dashboard, live_page):
    page, errors = live_page
    captures = {}
    served = []
    saved = {'id': 'saved000001', 'name': 'Maltose warm', 'run_type': 'transfer', 'is_default': False,
             'settings': preset_settings()}
    serve_panel(page, captures)
    page.route(re.compile(r'/api/setting-presets\?'), lambda route: route.fulfill(
        json={'presets': list(served), 'default': None}))

    def save(route):
        captures['body'] = json.loads(route.request.post_data or '{}')
        served.append(saved)
        route.fulfill(status=201, json={'preset': saved})

    page.route(re.compile(r'/api/setting-presets$'), save)
    open_panel(page, live_page.base_url)
    page.locator('input[name="transfer_temperature_k"]').fill('320')
    page.locator('input[name="transfer_production_ns"]').fill('5')
    page.locator('input[name="transfer_nstlog"]').fill('250')
    page.locator('select[name="transfer_mdrun_nb"]').select_option('cpu')
    page.once('dialog', lambda dialog: dialog.accept('Maltose warm'))
    page.locator('.transfer-preset-save').click()
    for _ in range(100):
        if 'body' in captures:
            break
        page.wait_for_timeout(50)

    body = captures['body']
    assert body['name'] == 'Maltose warm' and body['run_type'] == 'transfer'
    settings = body['settings']
    assert settings['transfer_temperature_k'] == 320
    assert settings['transfer_production_ps'] == 5000
    assert settings['nstlog'] == 250
    assert settings['mdrun_nb'] == 'cpu'
    assert settings['transfer_lambdas'] == LAMBDAS
    assert not {'molecule_class', 'parameterization', 'profile'} & set(settings)
    expect(page.locator('.transfer-preset-marker')).to_contain_text('Maltose warm')
    assert not errors


def test_advanced_settings_put_three_inputs_on_each_row(dashboard, live_page):
    page, errors = live_page
    serve_panel(page, {})
    open_panel(page, live_page.base_url)

    rows = page.locator('.transfer-advanced .transfer-three label').evaluate_all(
        "labels => { const rows = new Map();"
        " for (const label of labels) {"
        "   const top = Math.round(label.getBoundingClientRect().top);"
        "   rows.set(top, (rows.get(top) || 0) + 1);"
        " } return [...rows.values()]; }")
    assert rows == [3, 3, 3, 3, 2], rows
    assert not errors


def test_the_gpu_pool_selects_devices_and_posts_the_pool(dashboard, live_page):
    page, errors = live_page
    captures = {}
    serve_panel(page, captures)
    data = catalogue()
    data['gpus'] = [{'index': 0, 'name': 'GPU zero'}, {'index': 1, 'name': 'GPU one'}]
    data['default_gpus'] = [0, 1]
    page.route(re.compile(r'/api/transfer/catalogue'), lambda route: route.fulfill(json=data))
    open_panel(page, live_page.base_url)

    options = page.locator('.transfer-gpu-option input')
    expect(options).to_have_count(2)
    expect(options.nth(0)).to_be_checked()
    expect(options.nth(1)).to_be_checked()
    expect(page.locator('.transfer-summary-gpus')).to_have_text('2 selected (0, 1)')
    expect(page.locator('.transfer-cost-gpus')).to_have_text('2')

    options.nth(0).uncheck()
    options.nth(1).uncheck()
    expect(page.locator('.transfer-start')).to_be_disabled()
    expect(page.locator('.transfer-review-note')).to_contain_text('Select at least one GPU device')

    options.nth(0).check()
    expect(page.locator('.transfer-summary-gpus')).to_have_text('1 selected (0)')
    page.locator('select[name="transfer_molecule_class"]').select_option('sugars')
    page.locator('.transfer-start').click()
    for _ in range(100):
        if 'body' in captures:
            break
        page.wait_for_timeout(50)
    assert captures['body']['mdrun_gpus'] == [0]
    assert captures['body']['mdrun_gpu'] == 0
    assert not errors
