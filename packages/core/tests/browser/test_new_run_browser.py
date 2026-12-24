"""New run directory selection against the real API; simulation worker disabled."""
import json
import re
import shutil
from datetime import date
from urllib.parse import parse_qs, urlsplit

from dashboard.execution.adapters import cg
from playwright.sync_api import expect

from tests.harness import browser
from tests.harness.support import PROJECT_ROOT

#: The tier's own budget for an answer the server has to produce (`browser/conftest.py`): Playwright's default
#: expectation timeout is 5 s, which a loaded box outruns.
SERVER_WAIT = 30000

#: A valid composition: glucose's published head, a deterministic C12 tail, and the provenance the panel now saves.
COMPOSITION = {'head_fragment_id': 'builtin:martini-sugars-v2:GLC', 'tail_recipe_id': 'linear-c1',
               'carbon_count': 12, 'head_endpoint': {'bead': 'C'}, 'tail_endpoint': {'bead': 'C01'},
               'linkage_profile_id': 'sugar-alkyl-ether-ddm-transfer',
               'molecule_name': 'GLC-C12', 'head_molecule_id': 'Glucose'}


def open_stage(page, name):
    """Open an AA stage editor; a closed `<details>` keeps its inputs out of Playwright's reach."""
    editor = page.locator(f'#stage-aa-{name}')
    if editor.evaluate('(el) => el.open') is False:
        editor.locator('> summary').click()


def open_cg_stage(page, name):
    """Open a CG stage editor; a closed `<details>` keeps its inputs out of Playwright's reach."""
    editor = page.locator(f'#stage-cg-{name}')
    if editor.evaluate('(el) => el.open') is False:
        editor.locator('> summary').click()


def test_the_workflow_is_named_for_single_molecules(dashboard, live_page):
    """The tab and the panel heading say which workflow this is, now that there are two."""
    page, errors = live_page
    page.goto(live_page.base_url)
    expect(page.get_by_role('tab', name='New run', exact=True)).to_be_visible()
    page.get_by_role('tab', name='New run', exact=True).click()
    expect(page.locator('#new h2')).to_have_text('New run')
    assert errors == []


def test_the_run_type_is_aa_or_cg_and_nothing_else(dashboard, live_page):
    """Two run types, not four: the combined type and the two one-off CG shapes are out of the document."""
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    options = page.evaluate(
        "Array.from(document.querySelectorAll('#run-form .mode-card')).map(card => [card.querySelector('input').value, card.querySelector('.mode-title').textContent.trim()])")
    assert options == [['cg', 'CG run'], ['aa_only', 'AA run']], options
    expect(page.locator('#run-form input[name=run_type][value=cg]')).to_be_checked()
    # The controls the retired types carried are gone from the document entirely, not merely hidden.
    for selector in ('#method', '#run-mapping', '#reference-run', '#composition-run-selector', '#sugar-panel'):
        assert page.locator(selector).count() == 0, f'{selector} is still rendered'
    assert errors == []


def test_the_force_field_selector_is_the_registry(dashboard, live_page):
    """The panel offers what the server can run, each entry with its own temperature and water.

    The list is not held in the template: adding a registry entry must be enough for the panel to offer it, which
    is only true if the options come from the endpoint. Choosing an entry moves the temperature field to the value
    that entry's parameterisation assumes, and the form has to stay valid afterwards.
    """
    from dashboard.execution import forcefields
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    # The template carries two fallback options; wait for the registry's own labels, which include the temperature.
    page.wait_for_function(
        "() => Array.from(document.querySelectorAll('#force-field option'))"
        "        .some(option => /[0-9]+\\.?[0-9]* K·?/.test(option.textContent))",
        timeout=30000)
    def options():
        return page.evaluate("Array.from(document.querySelectorAll('#force-field option')).map(o => [o.value, o.textContent])")

    def offered(family):
        names = [name for name in forcefields.names() if family in forcefields.entry(name).families]
        page.wait_for_function(
            "names => Array.from(document.querySelectorAll('#force-field option')).map(o => o.value).sort().join(',')"
            " === names.slice().sort().join(',')", arg=names, timeout=30000)
        for value, text in options():
            entry = forcefields.entry(value)
            assert entry.label in text, f'{value} is offered without its label'
            assert f'{entry.temperature_k} K' in text, f'{value} is offered without its temperature'
            assert entry.water_file[: -len('.itp')].upper() in text.upper()
        return names

    # DDM is a Swiss-Param molecule: only that family's force fields are offered.
    assert offered('Swiss-Param') == ['charmm36-jul2022']
    page.locator('#force-field').select_option('charmm36-jul2022')
    expect(page.locator('[name=temperature_k]:visible').first).to_have_value('303.15')
    assert page.evaluate("document.querySelector('#run-form').checkValidity()") is True
    # The CGenFF family offers both CGenFF trees, and LigParGen offers OPLS-AA at its own temperature.
    page.locator('#molecule-family').select_option('CGenFF')
    assert offered('CGenFF') == ['charmm36-feb2026_cgenff-4.6', 'charmm36-feb2026_ljpme_cgenff-5.0']
    molecules = page.evaluate("""async () => {
      const body = await (await fetch('/api/molecules')).json();
      return body.molecules.filter(m => m.kind !== 'cg').map(m => [m.id, m.family]);
    }""")
    all_atomistic = {molecule for molecule, _family in molecules}
    listed = page.evaluate(
        "() => Array.from(document.querySelectorAll('#molecule-directory option')).map(o => o.value).filter(Boolean)")
    assert set(listed) & all_atomistic == {molecule for molecule, family in molecules if family == 'CGenFF'}, listed
    page.locator('#molecule-family').select_option('LigParGen')
    assert offered('LigParGen') == ['oplsaa']
    page.locator('#force-field').select_option('oplsaa')
    expect(page.locator('[name=temperature_k]:visible').first).to_have_value('298.15')
    assert page.evaluate("document.querySelector('#run-form').checkValidity()") is True
    assert errors == []


def test_the_run_form_accepts_the_temperatures_the_force_fields_use(dashboard, live_page):
    """The panel's own constraints must admit the values the server defaults to.

    Each force field is run at the temperature its parameterisation assumes, and two of them are not whole or
    tenths of a degree: 303.15 K is a stepMismatch against `step="0.1"`. HTML5 validation then blocks the form's
    submit event, so the click does nothing, nothing is reported, and the only visible symptom is an empty notice.
    """
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    # Wait for the server's default to reach the field, which is this claim's precondition.
    page.wait_for_function("() => document.querySelector('[name=temperature_k]').value === '303.15'", timeout=30000)
    assert page.evaluate("document.querySelector('#run-form').checkValidity()") is True, \
        'the form is invalid before anyone touches it, so no submit can ever fire'
    assert errors == []


def test_directory_selection_supports_generic_aa_and_cg_pair(dashboard, live_page, monkeypatch, tmp_path):
    root = PROJECT_ROOT
    shutil.copytree(root / 'molecules/Swiss-Param/DDM', tmp_path / 'molecules/Swiss-Param/DDM')
    (tmp_path / 'molecules/Swiss-Param/Incomplete').mkdir()
    shutil.copytree(root / 'molecules/Swiss-Param/DDM', tmp_path / 'molecules/Swiss-Param/Other')
    monkeypatch.setattr(dashboard.coordinator, 'ROOT', tmp_path)
    # A CG run's readiness reads the revision store, which this fixture workspace has none of. The form's own claims
    # are what this test is about, so the run-type answer is stubbed; the AA run goes through the real route.
    monkeypatch.setattr(cg, 'parameterization_readiness', lambda *a, **k: {'ready': True, 'checks': [], 'blockers': []})
    monkeypatch.setattr(dashboard.coordinator, 'run_job', lambda *args: None)
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    expect(page).to_have_title('Detergent MD · Laboratory')
    expect(page.locator('#molecule-directory')).to_be_visible(timeout=SERVER_WAIT)
    expect(page.locator('#molecule-directory')).to_have_value('DDM', timeout=SERVER_WAIT)
    # The input check is folded: its verdict and the molecule's facts are the summary line, and the file list and
    # notes are inside the closed <details>.
    expect(page.locator('#molecule-inputs-status')).to_contain_text('81 atoms', timeout=SERVER_WAIT)
    expect(page.locator('#molecule-details')).to_contain_text('PDB → GRO automatically', timeout=SERVER_WAIT)
    expect(page.locator('#molecule-details')).to_contain_text('metadata.json generated automatically',
                                                              timeout=SERVER_WAIT)
    page.locator('#molecule-directory').select_option('Other')
    expect(page.locator('#molecule-inputs-status')).to_contain_text('Input files consistent', timeout=SERVER_WAIT)
    expect(page.locator('#molecule-inputs')).not_to_contain_text('No execution adapter')
    page.reload()
    expect(page.locator('#molecule-directory')).to_have_value('Other', timeout=SERVER_WAIT)
    # An AA run builds its own reference, so it needs no model and starts from the real route.
    browser.choose_run_type(page, 'aa_only')
    expect(page.locator('#cg-inputs')).to_be_hidden()
    expect(page.locator('#start-run')).to_be_enabled(timeout=SERVER_WAIT)
    with page.expect_response(lambda r: r.request.method == 'POST' and r.url.endswith('/')) as response:
        page.locator('#start-run').click()
    assert response.value.status == 201, response.value.text()
    generic = dashboard.coordinator.database().all()[0]
    assert generic['run_type'] == 'aa_only' and generic['molecule_id'] == 'Other'
    assert not generic.get('mapping_snapshot')
    assert 'cg_production_ps' not in generic['settings']
    dashboard.coordinator.database().update(generic['id'], status='completed')
    dashboard.coordinator.WORKERS.clear()
    # A CG run consumes one model; admission refuses a revision with no mapping, so the queue call is answered here
    # and the payload it names is what this test reads.
    page.locator('#tab-new').click()
    browser.choose_run_type(page, 'cg')
    expect(page.locator('#cg-inputs')).to_be_visible()
    expect(page.locator('#start-run')).to_be_enabled(timeout=SERVER_WAIT)
    page.locator('[name=label]').fill('Directory selection test')
    inputs = page.locator('#run-form > .new-run-inputs').bounding_box()
    rail = page.locator('#run-form > .new-run-settings').bounding_box()
    assert rail['x'] > inputs['x'] + inputs['width']
    page.set_viewport_size({'width': 390, 'height': 844})
    browser.assert_dashboard_minimum_width(page)
    expect(page.locator('#molecule-directory')).to_be_visible()
    posted = {}
    page.route(re.compile(r'^http://127\.0\.0\.1:\d+/$'), lambda route: (
        posted.update(route.request.post_data_json or {}), route.fulfill(status=201, json={'id': '222222222222'}))[-1])
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_have_text('Run queued.')
    assert posted['run_type'] == 'cg' and posted['molecule_id'] == 'Other'
    assert posted['label'] == 'Directory selection test'
    assert posted['parameterization']['kind'] == 'revision'
    assert 'starting_coordinates' in posted['parameterization']
    assert 'method' not in posted and 'reference_run_id' not in posted
    assert not errors, errors


def test_the_run_type_shows_only_the_settings_that_leg_builds(dashboard, live_page):
    """Constraints and the AA durations belong to the AA run; a CG run consumes a reference that already ran.

    The controls stay in the document with their values, because a preset and a clone must not lose a setting to a
    toggle, but only the leg the selected run type executes is shown.
    """
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    expect(page.locator('#new')).to_have_attribute('aria-busy', 'false')
    # The panel opens on a CG run: the atomistic leg's controls are out of the way.
    expect(page.locator('#new-constraints-group')).to_be_hidden()
    expect(page.locator('[name=aa_nvt_ps]').locator('xpath=ancestor::label')).to_be_hidden()
    expect(page.locator('[name=cg_equil_ps]').locator('xpath=ancestor::label')).to_be_visible()
    expect(page.locator('[name=cg_production_ps]')).to_be_visible()
    # Each run type shows the three stage editors its own legs run.
    for stage in ('minimization', 'equilibration', 'production'):
        expect(page.locator(f'#stage-cg-{stage}')).to_be_visible()
    for stage in ('nvt', 'npt', 'production'):
        expect(page.locator(f'#stage-aa-{stage}')).to_be_hidden()
    browser.choose_run_type(page, 'aa_only')
    expect(page.locator('#new-constraints-group')).to_be_visible()
    page.locator('#stage-aa-nvt > summary').click()
    expect(page.locator('[name=aa_nvt_ps]')).to_be_visible()
    expect(page.locator('[name=cg_equil_ps]').locator('xpath=ancestor::label')).to_be_hidden()
    expect(page.locator('[name=constraints]')).to_be_enabled()
    for stage in ('minimization', 'equilibration', 'production'):
        expect(page.locator(f'#stage-cg-{stage}')).to_be_hidden()
    for stage in ('nvt', 'npt', 'production'):
        expect(page.locator(f'#stage-aa-{stage}')).to_be_visible()
    assert errors == []


def test_the_input_check_is_folded_and_keeps_the_readers_state(dashboard, live_page):
    """The verdict stays on one line and the file list lives inside a closed `<details>`.

    The block is re-rendered on every molecule selection and every readiness answer, so the open state is kept
    by the panel rather than by the element; a reader who opened it to check a file keeps it open.
    """
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    inputs = page.locator('#molecule-inputs')
    expect(page.locator('#molecule-inputs-status')).to_contain_text('Input files consistent', timeout=SERVER_WAIT)
    assert inputs.evaluate('(el) => el.open') is False, 'the input check must start folded'
    expect(page.locator('#molecule-inputs-status')).to_contain_text('atoms', timeout=SERVER_WAIT)
    inputs.locator('> summary').click()
    assert inputs.evaluate('(el) => el.open') is True
    browser.choose_run_type(page, 'aa_only')
    assert inputs.evaluate('(el) => el.open') is True, 'a readiness repaint closed the block the reader opened'
    assert errors == []


def test_the_label_is_suggested_until_edited_and_suggest_restores_it(dashboard, live_page):
    """[molecule]-[AA|CG]-[length]ns-[YYYYMMDD], following the form while nobody has typed in the field."""
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    label = page.locator('[name=label]')
    expect(label).to_have_value(re.compile(r'^DDM-CG-\d+(?:\.\d+)?ns-\d{8}$'), timeout=SERVER_WAIT)
    browser.choose_run_type(page, 'aa_only')
    expect(label).to_have_value(re.compile(r'^DDM-AA-11\.1ns-\d{8}$'), timeout=SERVER_WAIT)
    label.fill('My own label')
    open_stage(page, 'production')
    page.locator('[name=aa_production_ps]').fill('20000')
    expect(label).to_have_value('My own label')
    page.locator('#suggest-label').click()
    # 100 + 1000 + 20000 ps, in the format the server's own fallback writes.
    expect(label).to_have_value(re.compile(r'^DDM-AA-21\.1ns-\d{8}$'))
    assert errors == []


def test_generate_sets_an_integer_seed_up_to_today_for_both_halves(dashboard, live_page):
    """Both seeds are generated, not defaulted: an integer from 1 through today's date, and the form keeps it."""
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    # Each seed belongs to its own half: the panel opens on a CG run, where only the CG seed is offered.
    expect(page.locator('#generate-cg-seed')).to_be_visible(timeout=SERVER_WAIT)
    expect(page.locator('#generate-aa-seed')).to_be_hidden()
    today = int(date.today().strftime('%Y%m%d'))
    for run_type, button, field in (('aa_only', '#generate-aa-seed', 'aa_seed'),
                                    ('cg', '#generate-cg-seed', 'cg_seed')):
        browser.choose_run_type(page, run_type)
        expect(page.locator(button)).to_be_visible(timeout=SERVER_WAIT)
        # The old "Default" control is gone: these are the Generate buttons, not the generic `.use-default` ones.
        assert 'use-default' not in (page.locator(button).get_attribute('class') or '')
        page.locator(button).click()
        value = page.locator(f'[name={field}]').input_value()
        assert re.fullmatch(r'[1-9]\d*', value), (field, value)
        assert 1 <= int(value) <= today, (field, value, today)
        saved = json.loads(page.evaluate("localStorage.getItem('ddm.form')"))
        assert saved[field] == value, (field, saved.get(field))
    # The CG seed is the CG half's: an AA run does not offer it.
    browser.choose_run_type(page, 'aa_only')
    expect(page.locator('#generate-cg-seed')).to_be_hidden()
    expect(page.locator('#generate-aa-seed')).to_be_visible()
    assert errors == []


def test_a_preset_is_saved_loaded_made_default_and_deleted(dashboard, live_page):
    """The preset bar's four controls against the real routes, on the workspace's own store."""
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    browser.choose_run_type(page, 'aa_only')
    open_stage(page, 'production')
    page.locator('[name=aa_production_ps]').fill('4321')
    page.once('dialog', lambda dialog: dialog.accept('Browser preset'))
    page.locator('#preset-save').click()
    select = page.locator('#preset-select')
    expect(select.locator('option')).to_have_count(2, timeout=SERVER_WAIT)
    assert select.locator('option').nth(1).text_content() == 'Browser preset'
    open_stage(page, 'production')
    page.locator('[name=aa_production_ps]').fill('100')
    page.locator('#preset-load').click()
    expect(page.locator('[name=aa_production_ps]')).to_have_value('4321')
    page.locator('#preset-default').click()
    expect(select.locator('option').nth(1)).to_have_text('Browser preset · default', timeout=SERVER_WAIT)
    # The default is what the form opens on, so a reload lands on the preset's numbers, not the profile's.
    open_stage(page, 'production')
    page.locator('[name=aa_production_ps]').fill('100')
    page.reload()
    page.get_by_role('tab', name='New run', exact=True).click()
    expect(page.locator('[name=aa_production_ps]')).to_have_value('4321', timeout=SERVER_WAIT)
    expect(page.locator('#preset-marker')).to_contain_text('Applied preset: Browser preset · default')
    page.once('dialog', lambda dialog: dialog.accept())
    page.locator('#preset-delete').click()
    expect(select.locator('option')).to_have_count(1, timeout=SERVER_WAIT)
    assert errors == []


def test_a_cg_preset_round_trips_a_stage_editor_number(dashboard, live_page):
    """A CG preset carries the editors' own numbers, not only the durations it carried before."""
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    # The reviewed default reaches the field before the preset is saved, so the saved set is the rendered one.
    page.wait_for_function("() => document.querySelector('[name=cg_production_dt_fs]').value !== ''",
                           timeout=SERVER_WAIT)
    open_cg_stage(page, 'production')
    page.locator('[name=cg_production_dt_fs]').fill('10')
    page.once('dialog', lambda dialog: dialog.accept('CG stage preset'))
    page.locator('#preset-save').click()
    select = page.locator('#preset-select')
    expect(select.locator('option')).to_have_count(2, timeout=SERVER_WAIT)
    # Changing the field and loading the preset puts the saved stage number back, and its facts line follows it.
    page.locator('[name=cg_production_dt_fs]').fill('20')
    page.locator('#preset-load').click()
    expect(page.locator('[name=cg_production_dt_fs]')).to_have_value(re.compile(r'^10(?:\.0)?$'))
    expect(page.locator('#stage-cg-production-facts')).to_contain_text('10 fs')
    page.once('dialog', lambda dialog: dialog.accept())
    page.locator('#preset-delete').click()
    expect(select.locator('option')).to_have_count(1, timeout=SERVER_WAIT)
    assert errors == []


def test_the_cg_production_timestep_field_states_the_adapters_own_range(dashboard, live_page):
    """The input's min/max and the adapter's spec are one range: the server refuses what the form does not offer."""
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    open_cg_stage(page, 'production')
    _label, low, high = cg.SETTING_SPECS['cg_production_dt_fs']

    field = page.locator('[name=cg_production_dt_fs]')
    expect(field).to_have_attribute('min', f'{low:g}')
    expect(field).to_have_attribute('max', f'{high:g}')
    assert (low, high) == (0.5, 50), 'the production leg\'s own ceiling, wider than the equilibration leg\'s'
    assert errors == []


def test_the_form_takes_bounds_and_options_from_the_defaults_answer(dashboard, live_page):
    """The form's constraints are the adapter's published ones, not a second copy in the markup."""
    page, errors = live_page

    def constrain(route):
        response = route.fetch()
        body = response.json()
        body['setting_bounds']['output_interval_ps'] = {'min': 0.123, 'max': 45}
        body['setting_choices']['vdwtype'] = ['pme', 'custom']
        route.fulfill(status=response.status, headers=response.headers, json=body)

    page.route('**/api/defaults?*', constrain)
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    field = page.locator('#run-form [name=output_interval_ps]')
    expect(field).to_have_attribute('min', '0.123', timeout=SERVER_WAIT)
    expect(field).to_have_attribute('max', '45')
    options = page.locator('#run-form [name=vdwtype] option')
    expect(options).to_have_count(2, timeout=SERVER_WAIT)
    assert options.evaluate_all('(els) => els.map(el => el.value)') == ['pme', 'custom']
    assert errors == []


def test_a_saved_composition_is_a_molecule_and_posts_its_derived_model(dashboard, live_page):
    """A composition is offered as a CG molecule, and the run it queues names the derived model, not a mapping.

    The record is built through the API, so the catalog row New run reads is the saved composition. The payload is
    read off the request the form actually makes, and the questions it asks before it -- `/api/defaults` and
    `/api/readiness` -- are held to the composition kind too.
    """
    record = dashboard.client.post('/api/compositions', json=COMPOSITION).json
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    seen = {'defaults': [], 'readiness': []}
    page.route('**/api/defaults?*',
               lambda route: (seen['defaults'].append(route.request.url), route.continue_())[1])
    page.route('**/api/readiness?*',
               lambda route: (seen['readiness'].append(route.request.url), route.continue_())[1])

    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    option = page.locator(f'[name=molecule_id] option[value="{record["molecule_id"]}"]')
    expect(option).to_have_count(1, timeout=SERVER_WAIT)
    expect(option).to_contain_text('GLC-C12 · composition · candidate-unvalidated')
    page.locator('[name=molecule_id]').select_option(record['molecule_id'])

    expect(page.locator('#run-parameterization')).to_contain_text(
        'derived · revision 0 · composition recipe · recipe+reference', timeout=SERVER_WAIT)
    expect(page.locator('#run-aa-summary')).to_have_text('no AA stage')
    expect(page.locator('#starting-coordinates-field')).to_be_hidden()
    expect(page.locator('#molecule-inputs-status')).to_contain_text('No AA inputs')
    expect(page.locator('#start-run')).to_be_enabled(timeout=SERVER_WAIT)
    # A composition is a CG kind, so it offers the three CG editors and none of the AA ones.
    for stage in ('minimization', 'equilibration', 'production'):
        expect(page.locator(f'#stage-cg-{stage}')).to_be_visible()
    for stage in ('nvt', 'npt', 'production'):
        expect(page.locator(f'#stage-aa-{stage}')).to_be_hidden()

    posted = {}
    page.route(re.compile(r'^http://127\.0\.0\.1:\d+/$'), lambda route: (
        posted.update(route.request.post_data_json or {}),
        route.fulfill(status=201, json={'id': '333333333333'}))[-1])
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_have_text('Run queued.')

    assert posted['run_type'] == 'cg' and posted['molecule_id'] == record['molecule_id']
    assert posted['parameterization'] == {'kind': 'composition', 'composition_id': record['id'],
                                           'composition_revision': 0}
    for retired in ('mapping_candidate', 'reference_run_id', 'sugar_entry', 'method', 'profile', 'force_field'):
        assert retired not in posted, f'{retired} is still sent: {posted}'
    # The composition adapter's CG dialect, not the AA half's: the AA durations never reach this run.
    assert 'cg_equil_ps' in posted and 'cg_production_ps' in posted
    for aa_key in ('aa_nvt_ps', 'aa_npt_ps', 'aa_production_ps', 'pressure_bar', 'box_nm', 'sasa_probe_nm'):
        assert aa_key not in posted, f'{aa_key} is still sent: {posted}'

    # The two questions before the queue used the composition kind as well.
    readiness = [json.loads(parse_qs(urlsplit(url).query)['parameterization'][0])
                 for url in seen['readiness'] if 'parameterization=' in url]
    assert {'kind': 'composition', 'composition_id': record['id'], 'composition_revision': 0} in \
        readiness, readiness
    assert any(parse_qs(urlsplit(url).query).get('parameterization_kind') == ['composition']
               for url in seen['defaults']), seen['defaults']
    assert errors == []


#: A minimal MkVsites report: one CH3 dummy type and one OH angle constraint, with the snippets the panel folds.
VSITE_REPORT = {
    'source': {'kind': 'itp', 'moleculetype': 'LIG1', 'sha256': '0' * 64},
    'vsites': [{'name': 'MCH3_1', 'center': 'CR', 'heavy': 'CR', 'nH': 3, 'dummy_mass': 6.69,
                'dummy_distance_nm': 0.091795, 'anchor_distance_nm': 0.165027, 'count': 1, 'atoms': [[1, 2, 3, 4]]}],
    'angle_constraints': [{'heavy': 'CR', 'hydrogen': 'HOR', 'distance_nm': 0.193354, 'count': 1, 'atoms': [[5, 6, 7]]}],
    'forcefield': {'constraints': ['MCH3_1 MCH3_1 2 0.091795', 'MCH3_1 CR 2 0.165027'],
                   'angle_constraints': ['CR HOR 2 0.193354'],
                   'dummy_masses': ['MCH3_1 0 0.000000 0.00 A 0.0 0.0'],
                   'atomtypes': ['MCH3_1 0.00000'], 'vsd': ['CR CR MCH3_1']},
    'diagnostics': [],
}


def test_the_molecule_block_derives_virtual_sites(dashboard, live_page):
    """The per-molecule action reports MkVsites parameters without queueing a run or changing a setting."""
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    expect(page.locator('#new')).to_have_attribute('aria-busy', 'false')
    if page.locator('#molecule-inputs').evaluate('(el) => el.open') is False:
        page.locator('#molecule-inputs > summary').click()
    expect(page.locator('#derive-vsites')).to_be_visible()
    page.route(re.compile(r'/api/molecules/[^/]+/virtual-sites$'),
               lambda route: route.fulfill(status=200, json=VSITE_REPORT))
    page.locator('#derive-vsites').click()
    expect(page.locator('#vsite-status')).to_contain_text('1 vsite type · 1 OH angle constraint', timeout=SERVER_WAIT)
    expect(page.locator('#vsite-report')).to_contain_text('MCH3_1')
    expect(page.locator('#vsite-report')).to_contain_text('aminoacids.vsd')
    assert errors == []
