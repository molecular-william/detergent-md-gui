"""The Thermodynamic Integration panel: model classes, the one-solvent settings, and the partition coefficient table.

The panel is answered from a fixture catalogue so the test controls the classes, entries and their charged flags.
One test posts a reference launch and checks the body: the class and entry are sent together, and no revision is.
The partition table is answered from a fixture GET /api/transfer/logp; the panel renders the server's rows and
performs no scientific calculation of its own.
"""
import json
import re
from urllib.parse import parse_qs, urlparse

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
        'defaults': {'transfer_solvent': 'water', 'transfer_temperature_k': 300,
                     'transfer_production_ps': 20000.0, 'transfer_equilibration_ps': 500.0,
                     'transfer_box_nm': 6.0, 'sc_alpha': 0.5, 'sc_power': 1, 'sc_r_power': 6},
        'lambdas': LAMBDAS,
        'solvents': ['water', 'octanol'],
        'solvent_options': [
            {'id': 'water', 'label': 'Water', 'residue': 'W', 'placement': 'insane'},
            {'id': 'octanol', 'label': 'Octanol', 'residue': 'OCO', 'placement': 'gmx insert-molecules'},
        ],
    }


def partition_payload(rows=None, **changes):
    rows = list(rows or [])
    payload = {
        'filters': {
            'solvent_from': 'water', 'solvent_to': 'octanol', 'molecule': None,
            'solvent_options': catalogue()['solvent_options'],
            'molecule_options': ['Maltose', 'Sucrose'],
        },
        'rows': rows,
        'total': len(rows),
        'sign_convention': ('dG(solvent_from -> solvent_to) = F_solv(to) - F_solv(from); '
                            'logP = -dG / (2.303 R T)'),
    }
    payload.update(changes)
    return payload


def partition_row():
    return {
        'molecule': 'Maltose',
        'solute': {'kind': 'own', 'record': 'Maltose-automatic-mapping-builder-v0-1', 'revision': 2,
                   'molecule_class': 'own', 'residue': 'MALT', 'topology_sha256': 'a' * 64},
        'protocol': {'lambdas': LAMBDAS, 'sc_alpha': 0.5, 'sc_power': 1, 'sc_r_power': 6, 'sc_sigma': 0.3,
                     'mdp_profiles': {'minimization': 'transfer-minimization-v1',
                                      'equilibration': 'transfer-equilibration-v4',
                                      'production': 'transfer-production-v4'}},
        'temperature_k': 300.0,
        'solvents': {'from': 'water', 'to': 'octanol'},
        'runs': {
            'from': {'id': 'run-water-01', 'label': 'Maltose thermodynamic integration in water',
                     'solvent': 'water', 'solvation_kj_mol': -75.32, 'uncertainty_kj_mol': 4.83,
                     'box_nm': 6.0, 'production_ps': 20000.0, 'equilibration_ps': 500.0},
            'to': {'id': 'run-octanol-01', 'label': 'Maltose thermodynamic integration in octanol',
                   'solvent': 'octanol', 'solvation_kj_mol': -100.95, 'uncertainty_kj_mol': 2.45,
                   'box_nm': 6.0, 'production_ps': 20000.0, 'equilibration_ps': 500.0},
        },
        'dG_kj_mol': -25.63,
        'uncertainty_kj_mol': 5.41,
        'logp': 4.46,
        'latest': True,
        'sign_convention': 'dG(solvent_from -> solvent_to) = F_solv(to) - F_solv(from); logP = -dG / (2.303 R T)',
    }


def serve_panel(page, captures, runs=(), presets=(), default=None, logp=None):
    page.route(re.compile(r'/api/transfer/catalogue'), lambda route: route.fulfill(json=catalogue()))
    page.route(re.compile(r'/api/jobs\?'), lambda route: route.fulfill(
        json={'jobs': list(runs), 'total': len(runs), 'page': 1, 'limit': 20}))
    page.route(re.compile(r'/api/setting-presets\?'), lambda route: route.fulfill(
        json={'presets': list(presets), 'default': default}))
    if callable(logp):
        # A callable owns its answer (it may vary with the query); Playwright calls it with the route.
        page.route(re.compile(r'/api/transfer/logp'), logp)
    else:
        body = partition_payload() if logp is None else logp

        def answer(route, *_args):
            route.fulfill(json=body)

        page.route(re.compile(r'/api/transfer/logp'), answer)

    def launch(route):
        captures['body'] = json.loads(route.request.post_data or '{}')
        route.fulfill(status=201, json={'run_id': 'run123',
                                        'label': 'SUCR thermodynamic integration in water',
                                        'molecule': 'SUCR', 'revision': None, 'molecule_class': 'sugars',
                                        'windows': 19})

    page.route(re.compile(r'/api/transfer/runs$'), launch)


def open_panel(page, base_url):
    def ready(page):
        expect(page.locator('#water-octanol:not([hidden])')).to_be_visible()
        page.wait_for_function(
            "() => document.querySelectorAll('.transfer-class option').length > 1"
            " && document.querySelectorAll('.transfer-model option').length > 0", timeout=30000)

    return browser.open_panel(page, base_url, '/detergent-validation/water-octanol', ready=ready)


def advanced_rows(page):
    return page.locator('.transfer-advanced .transfer-settings > label').evaluate_all(
        "labels => { const rows = new Map();"
        " for (const label of labels) {"
        "   const top = Math.round(label.getBoundingClientRect().top);"
        "   rows.set(top, (rows.get(top) || 0) + 1);"
        " } return [...rows.values()]; }")


def test_the_panel_is_labelled_thermodynamic_integration_and_keeps_its_internal_id(dashboard, live_page):
    page, errors = live_page
    serve_panel(page, {})
    open_panel(page, live_page.base_url)

    expect(page.locator('#water-octanol h2')).to_have_text('Thermodynamic Integration')
    expect(page.locator('#water-octanol')).to_contain_text('prefers one solvent over another')
    expect(page.locator('.transfer-start')).to_have_text('Launch thermodynamic integration run')
    expect(page.locator('.transfer-solvent-word')).to_have_text('Water')
    expect(page.locator('.transfer-summary-solvent')).to_have_text('Water')
    expect(page.locator('.transfer-cost-ns')).to_have_text('389.5 ns')
    expect(page.locator('.transfer-cost-windows')).to_have_text('19')
    assert not errors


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
    assert body['transfer_solvent'] == 'water'
    assert body['sc_alpha'] == 0.5
    assert body['sc_power'] == 1
    assert body['sc_r_power'] == 6
    expect(page.locator('.transfer-refusal')).to_be_hidden()
    assert not errors


def test_the_solvent_combobox_posts_the_chosen_solvent(dashboard, live_page):
    page, errors = live_page
    captures = {}
    serve_panel(page, captures)
    open_panel(page, live_page.base_url)

    solvent = page.locator('select[name="transfer_solvent"]')
    expect(solvent.locator('option')).to_have_text(['Water', 'Octanol'])
    expect(solvent.locator('option').nth(0)).to_have_attribute('value', 'water')
    expect(solvent.locator('option').nth(1)).to_have_attribute('value', 'octanol')
    expect(solvent).to_have_value('water')
    expect(page.locator('.transfer-solvent-word')).to_have_text('Water')
    expect(page.locator('.transfer-callout')).to_contain_text('One solvent per run')

    solvent.select_option('octanol')
    expect(page.locator('.transfer-solvent-word')).to_have_text('Octanol')
    expect(page.locator('.transfer-summary-solvent')).to_have_text('Octanol')
    expect(page.locator('.transfer-cost-solvent')).to_have_text('Octanol')
    page.locator('.transfer-start').click()
    for _ in range(100):
        if 'body' in captures:
            break
        page.wait_for_timeout(50)
    assert captures['body']['transfer_solvent'] == 'octanol'
    assert not errors


def test_the_soft_core_controls_post_their_wire_keys(dashboard, live_page):
    page, errors = live_page
    captures = {}
    serve_panel(page, captures)
    open_panel(page, live_page.base_url)

    alpha = page.locator('input[name="transfer_sc_alpha"]')
    power = page.locator('input[name="transfer_sc_power"]')
    r_power = page.locator('input[name="transfer_sc_r_power"]')
    expect(alpha).to_have_value('0.5')
    expect(alpha).to_have_attribute('min', '0.001')
    expect(alpha).to_have_attribute('max', '2')
    expect(alpha).to_have_attribute('step', '0.001')
    expect(power).to_have_value('1')
    expect(power).to_have_attribute('min', '1')
    expect(power).to_have_attribute('max', '2')
    expect(power).to_have_attribute('step', '1')
    expect(r_power).to_have_value('6')
    expect(r_power).to_have_attribute('min', '6')
    expect(r_power).to_have_attribute('max', '48')
    expect(r_power).to_have_attribute('step', '42')

    alpha.fill('0.25')
    power.fill('2')
    r_power.fill('48')
    page.locator('.transfer-start').click()
    for _ in range(100):
        if 'body' in captures:
            break
        page.wait_for_timeout(50)
    body = captures['body']
    assert body['sc_alpha'] == 0.25
    assert body['sc_power'] == 2
    assert body['sc_r_power'] == 48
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
        ['run', 'label', 'parameterization', 'status', 'ΔG_solv (kJ/mol)'])
    expect(rows.nth(0).locator('td').nth(2)).to_have_text('Maltose-automatic-mapping-builder-v0-1 · rev 9')
    expect(rows.nth(1).locator('td').nth(2)).to_have_text('M3 Reference')
    expect(rows.nth(2).locator('td').nth(2)).to_have_text('Imported · Imported Maltose')
    assert not errors


def test_the_runs_table_renders_each_runs_solvation_free_energy(dashboard, live_page):
    page, errors = live_page
    runs = [
        {'id': 'solv-run-000001', 'label': 'Maltose thermodynamic integration in water', 'status': 'completed',
         'parameterization': {'kind': 'transfer', 'record': 'Maltose-automatic-mapping-builder-v0-1',
                              'revision': 2}},
    ]
    serve_panel(page, {}, runs=runs)
    page.route(re.compile(r'/api/jobs/solv-run-000001/analyses'),
               lambda route: route.fulfill(json=[{'kind': 'transfer-free-energy',
                                                  'result': {'solvation_kj_mol': -48.6,
                                                             'uncertainty_kj_mol': 0.2}}]))
    open_panel(page, live_page.base_url)

    expect(page.locator('.transfer-run-rows tr')).to_have_count(1)
    result = page.locator('.transfer-run-rows tr').first.locator('td').nth(4)
    expect(result).to_contain_text('ΔG_solv')
    expect(result).to_contain_text('-48.6')
    expect(result).to_contain_text('0.2')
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
        'transfer_solvent': 'octanol',
        'transfer_temperature_k': 310.0,
        'transfer_production_ps': 10000.0,
        'transfer_equilibration_ps': 1000.0,
        'transfer_lambdas': [0.0, 0.5, 1.0],
        'transfer_box_nm': 8.0,
        'nstlog': 50, 'nstenergy': 60, 'nstlist': 30, 'nstcomm': 20,
        'rlist': 1.4, 'rcoulomb': 1.2, 'rvdw': 1.2,
        'mdrun_ntomp': 4, 'mdrun_ranks': 2, 'mdrun_gpu': 1, 'mdrun_cpt': 5,
        'mdrun_stepout': 200, 'mdrun_nb': 'cpu', 'mdrun_update': 'cpu',
        'sc_alpha': 0.25, 'sc_power': 2, 'sc_r_power': 48,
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

    expect(page.locator('select[name="transfer_solvent"]')).to_have_value('octanol')
    expect(page.locator('input[name="transfer_temperature_k"]')).to_have_value('310')
    expect(page.locator('input[name="transfer_production_ns"]')).to_have_value('10')
    expect(page.locator('input[name="transfer_equilibration_ns"]')).to_have_value('1')
    expect(page.locator('textarea[name="transfer_lambdas_text"]')).to_have_value('0, 0.5, 1')
    expect(page.locator('input[name="transfer_box_nm"]')).to_have_value('8')
    expect(page.locator('input[name="transfer_nstlog"]')).to_have_value('50')
    expect(page.locator('input[name="transfer_rlist"]')).to_have_value('1.4')
    expect(page.locator('input[name="transfer_mdrun_ntomp"]')).to_have_value('4')
    expect(page.locator('select[name="transfer_mdrun_nb"]')).to_have_value('cpu')
    expect(page.locator('input[name="transfer_sc_alpha"]')).to_have_value('0.25')
    expect(page.locator('input[name="transfer_sc_power"]')).to_have_value('2')
    expect(page.locator('input[name="transfer_sc_r_power"]')).to_have_value('48')
    expect(page.locator('.transfer-cost-ns')).to_have_text('33.0 ns')
    expect(page.locator('.transfer-cost-windows')).to_have_text('3')
    expect(page.locator('.transfer-summary-solvent')).to_have_text('Octanol')
    expect(page.locator('.transfer-summary-sampling')).to_have_text('11.0 ns × 3 λ windows')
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
    assert settings['transfer_solvent'] == 'water'
    assert settings['transfer_temperature_k'] == 320
    assert settings['transfer_production_ps'] == 5000
    assert settings['nstlog'] == 250
    assert settings['mdrun_nb'] == 'cpu'
    assert settings['sc_alpha'] == 0.5
    assert settings['sc_power'] == 1
    assert settings['sc_r_power'] == 6
    assert settings['transfer_lambdas'] == LAMBDAS
    assert not {'molecule_class', 'parameterization', 'profile'} & set(settings)
    expect(page.locator('.transfer-preset-marker')).to_contain_text('Maltose warm')
    assert not errors


def test_advanced_settings_use_an_auto_fitting_grid_with_info_circles(dashboard, live_page):
    page, errors = live_page
    serve_panel(page, {})
    open_panel(page, live_page.base_url)

    # The four-across layout is the measured shape at the 1366-1440 desktop widths.
    page.set_viewport_size({'width': 1440, 'height': 900})
    labels = page.locator('.transfer-advanced .transfer-settings > label')
    expect(labels).to_have_count(17)
    rows = advanced_rows(page)
    assert len(rows) == 5 and sum(rows) == 17, rows
    assert rows[0] == 4 and max(rows) <= 4, rows
    names = ('transfer_box_nm', 'transfer_nstlog', 'transfer_nstenergy', 'transfer_nstlist',
             'transfer_nstcomm', 'transfer_rlist', 'transfer_rcoulomb', 'transfer_rvdw',
             'transfer_mdrun_ntomp', 'transfer_mdrun_ranks', 'transfer_mdrun_cpt',
             'transfer_mdrun_stepout', 'transfer_mdrun_nb', 'transfer_mdrun_update',
             'transfer_sc_alpha', 'transfer_sc_power', 'transfer_sc_r_power')
    for name in names:
        label = page.locator(f'.transfer-advanced label:has([name="{name}"])')
        expect(label).to_have_count(1)
        expect(label.locator('.field-help .info-btn')).to_have_count(1)
        expect(label.locator('.setting-tip')).to_be_hidden()

    # With the side rail present the card narrows and the auto-fitting grid wraps to three across at 1280.
    page.set_viewport_size({'width': 1280, 'height': 900})
    wrapped = advanced_rows(page)
    assert len(wrapped) > 5 and max(wrapped) == 3, wrapped
    assert not errors


def test_tooltips_stay_hidden_until_hovered(dashboard, live_page):
    page, errors = live_page
    serve_panel(page, {})
    open_panel(page, live_page.base_url)

    # The GPU help is a tooltip, not stray inline text after the info button.
    expect(page.locator('.transfer-gpus .setting-tip')).to_be_hidden()
    assert 'Each λ window' not in page.locator('.transfer-gpus-label').inner_text()
    page.locator('.transfer-gpus .info-btn').hover()
    expect(page.locator('.transfer-gpus .setting-tip')).to_be_visible()
    assert 'Each λ window' in page.locator('.transfer-gpus-label').inner_text()
    # An advanced label's help circles use the same scoped behaviour.
    tip = page.locator('.transfer-advanced label:has([name="transfer_box_nm"]) .setting-tip')
    expect(tip).to_be_hidden()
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


def test_the_partition_table_renders_compatible_pairs_from_the_logp_endpoint(dashboard, live_page):
    page, errors = live_page
    serve_panel(page, {}, logp=partition_payload([partition_row()]))
    open_panel(page, live_page.base_url)

    expect(page.locator('.transfer-partition-table')).to_be_visible()
    expect(page.locator('.transfer-partition-rows tr')).to_have_count(1)
    row = page.locator('.transfer-partition-rows tr').first
    expect(row.locator('td').nth(0)).to_contain_text('Maltose')
    expect(row.locator('td').nth(0)).to_contain_text('latest pairing')
    expect(row.locator('td').nth(1)).to_contain_text('Maltose-automatic-mapping-builder-v0-1')
    expect(row.locator('td').nth(1)).to_contain_text('own · revision 2')
    expect(row.locator('td').nth(2)).to_have_text('Water → Octanol')
    expect(row.locator('td').nth(3)).to_contain_text('−25.63')
    expect(row.locator('td').nth(3)).to_contain_text('± 5.41')
    expect(row.locator('td').nth(4)).to_contain_text('+4.46')
    expect(row.locator('td').nth(5)).to_have_text('300')
    runs = row.locator('td').nth(6)
    expect(runs).to_contain_text('Maltose thermodynamic integration in water')
    expect(runs).to_contain_text('Maltose thermodynamic integration in octanol')
    expect(runs).to_contain_text('run-water-01')
    expect(runs).to_contain_text('run-octanol-01')
    expect(runs).to_contain_text('6 nm box')
    expect(runs).to_contain_text('20.0 ns production')
    expect(runs).to_contain_text('0.5 ns equilibration')
    expect(runs).to_contain_text('19 λ windows')
    expect(page.locator('.transfer-partition-count')).to_have_text('1 compatible pair')
    expect(page.locator('.transfer-partition-empty')).to_be_hidden()
    expect(page.locator('.transfer-partition-from')).to_have_value('water')
    expect(page.locator('.transfer-partition-to')).to_have_value('octanol')
    expect(page.locator('.transfer-partition-molecule-filter option')).to_have_text(
        ['All molecules', 'Maltose', 'Sucrose'])
    expect(page.locator('.transfer-partition-note')).to_contain_text('Pairing rule')
    expect(page.locator('.transfer-partition-note')).to_contain_text('log P = −ΔG_transfer')
    assert not errors


def test_the_partition_filters_request_the_logp_endpoint_and_show_empty_states(dashboard, live_page):
    page, errors = live_page
    queries = []

    def logp(route):
        url = route.request.url
        queries.append(url)
        params = parse_qs(urlparse(url).query)
        if params.get('solvent_from') == ['octanol'] and params.get('solvent_to') == ['water']:
            row = partition_row()
            row['solvents'] = {'from': 'octanol', 'to': 'water'}
            row['runs']['from'], row['runs']['to'] = row['runs']['to'], row['runs']['from']
            row['dG_kj_mol'] = 25.63
            row['logp'] = -4.46
            body = partition_payload([row])
            body['filters']['solvent_from'] = 'octanol'
            body['filters']['solvent_to'] = 'water'
            body['filters']['molecule'] = params.get('molecule', [None])[0]
        else:
            body = partition_payload([])
        route.fulfill(json=body)

    serve_panel(page, {}, logp=logp)
    open_panel(page, live_page.base_url)

    for _ in range(100):
        if queries:
            break
        page.wait_for_timeout(50)
    assert 'solvent_from=water' in queries[0] and 'solvent_to=octanol' in queries[0]

    # An answer with no rows names the empty state explicitly.
    expect(page.locator('.transfer-partition-empty')).to_be_visible()
    expect(page.locator('.transfer-partition-empty-title')).to_contain_text('No compatible pair')
    expect(page.locator('.transfer-partition-count')).to_have_text('0 compatible pairs')

    # Equal solvents are refused in the panel without a request.
    page.locator('.transfer-partition-from').select_option('octanol')
    expect(page.locator('.transfer-partition-empty-title')).to_contain_text('Choose two different solvents')
    assert len(queries) == 1

    # A different direction requests the pair and renders the reversed row.
    page.locator('.transfer-partition-to').select_option('water')
    for _ in range(100):
        if len(queries) >= 2:
            break
        page.wait_for_timeout(50)
    assert 'solvent_from=octanol' in queries[-1] and 'solvent_to=water' in queries[-1]
    expect(page.locator('.transfer-partition-rows tr')).to_have_count(1)
    reversed_row = page.locator('.transfer-partition-rows tr').first
    expect(reversed_row.locator('td').nth(2)).to_have_text('Octanol → Water')
    expect(reversed_row.locator('td').nth(3)).to_contain_text('+25.63')
    expect(reversed_row.locator('td').nth(4)).to_contain_text('−4.46')

    # The molecule filter reaches the query and the response options stay listed.
    page.locator('.transfer-partition-molecule-filter').select_option('Maltose')
    for _ in range(100):
        if len(queries) >= 3:
            break
        page.wait_for_timeout(50)
    assert 'molecule=Maltose' in queries[-1]
    assert not errors


def test_the_partition_card_shows_a_note_when_the_logp_endpoint_is_unavailable(dashboard, live_page):
    page, errors = live_page
    serve_panel(page, {})
    page.route(re.compile(r'/api/transfer/logp'),
               lambda route: route.fulfill(status=404, json={'error': 'Not found'}))
    open_panel(page, live_page.base_url)

    expect(page.locator('.transfer-partition-status')).to_be_visible()
    expect(page.locator('.transfer-partition-status')).to_contain_text('unavailable')
    expect(page.locator('.transfer-partition-body')).to_be_hidden()
    expect(page.locator('.transfer-partition-note')).to_be_visible()
    assert not errors
