"""The AA run: its own vocabulary, its own review rows, and no CG model to carry.

An AA run publishes the reference a later parameterization is fitted against. It has no model selector, no AA-source
picker and no CG settings in its payload; its stage settings are the atomistic leg's. The simulation requests are
intercepted: what this file reads is the payload the panel builds, not a run.
"""
import json
import re
import time

from playwright.sync_api import expect

from tests.harness import browser, new_run_defaults


def stub(page):
    page.route('**/api/defaults?*', lambda route: route.fulfill(
        json={'values': new_run_defaults.values(
        'aa_only', box_nm=4.0, cg_equil_ps=10, cg_production_ps=50, sasa_probe_nm=0.191,
        mass_repartition_factor=None), 'sources': {'AA': 'CHARMM AA protocol v1'}, 'profile': 'draft-smoke',
              'force_fields': []}))
    page.route('**/api/readiness?*', lambda route: route.fulfill(json={'ready': True, 'checks': [], 'blockers': []}))
    page.route('**/api/setting-presets?*', lambda route: route.fulfill(json={'presets': [], 'default': None}))


def test_an_aa_run_posts_only_its_own_vocabulary_and_says_this_run(dashboard, live_page):
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    submissions = []
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify({run_type:'aa_only',molecule_id:'DDM',"
                         "cg_production_ps:'250',temperature_k:'305'}))")
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')

    expect(page.locator('[name=aa_nvt_ps]')).to_have_value('100', timeout=30000)
    expect(page.locator('#run-form input[name=run_type][value=aa_only]')).to_be_checked()
    expect(page.locator('#cg-inputs')).to_be_hidden()
    expect(page.locator('#run-parameterization-summary')).to_have_text('not needed')
    expect(page.locator('#run-aa-summary')).to_have_text('this run')
    expect(page.locator('#run-coordinates-summary')).to_have_text('this run')
    expect(page.locator('[name=label]')).to_have_value(re.compile(r'^DDM-AA-11\.1ns-\d{8}$'), timeout=30000)
    # There is no AA-source picker any more: the AA run is its own source.
    assert page.locator('[name=reference_run_id]').count() == 0
    # The topology choice is the AA leg's; a CG run does not rebuild the reference it consumes.
    expect(page.locator('[name=vsite]')).to_be_visible()
    page.locator('[name=vsite]').select_option('hydrogens')
    # The saved CG durations are kept for the CG form, not posted by this run.
    saved = json.loads(page.evaluate("localStorage.getItem('ddm.form')"))
    assert saved['cg_production_ps'] == '250'

    url = f'{live_page.base_url}/'

    def submit(route):
        submissions.append(route.request.post_data_json)
        route.fulfill(status=201, json={'id': '222222222222'})

    page.route(url, submit)
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_have_text('Run queued.')
    body = submissions[0]
    assert body['run_type'] == 'aa_only' and body['molecule_id'] == 'DDM'
    assert body['aa_nvt_ps'] == '100' and body['temperature_k'] == '305'
    for retired in ('mapping_candidate', 'reference_run_id', 'parameterization', 'method', 'profile'):
        assert retired not in body, f'{retired} is still sent: {body}'
    assert 'cg_production_ps' not in body and 'cg_seed' not in body
    assert body['vsite'] == 'hydrogens'
    # A blank hydrogen-mass box writes no setting at all: the run keeps GROMACS' own default (no repartitioning).
    assert 'mass_repartition_factor' not in body
    # The AA controls are the ones the run type executes; a CG run's are hidden again.
    page.locator('#tab-new').click()
    browser.choose_run_type(page, 'cg')
    expect(page.locator('#cg-inputs')).to_be_visible()
    expect(page.locator('[name=vsite]')).to_be_hidden()
    expect(page.locator('[name=cg_production_ps]')).to_have_value('250')
    expect(page.locator('#run-aa-summary')).to_have_text('no parameterization selected')
    page.set_viewport_size({'width': 390, 'height': 844})
    browser.assert_dashboard_minimum_width(page)
    assert not errors, errors


def test_a_salt_concentration_is_an_aa_only_ensemble_setting_and_posts(dashboard, live_page):
    from dashboard.execution import settings_help

    dashboard.coordinator.database().replace([])
    page, errors = live_page
    page.route('**/api/defaults?*', lambda route: route.fulfill(json={
        'values': new_run_defaults.values('aa_only'), 'sources': {'AA': 'stub'}, 'profile': 'stub',
        'force_fields': [], 'help': settings_help.HELP, 'setting_options': settings_help.OPTION_LABELS,
        'setting_blanks': settings_help.BLANK_DEFAULTS}))
    page.route('**/api/readiness?*', lambda route: route.fulfill(json={'ready': True, 'checks': [], 'blockers': []}))
    page.route('**/api/setting-presets?*', lambda route: route.fulfill(json={'presets': [], 'default': None}))
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify({run_type:'aa_only',molecule_id:'DDM'}))")
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    expect(page.locator('[name=salt_molar]')).to_have_value('0', timeout=30000)
    label = page.locator('label:has([name=salt_molar])')
    expect(label.locator('.unit')).to_have_text('M')
    expect(label.locator('button.info-btn')).to_have_count(1)
    expect(label.locator('.setting-tip')).to_contain_text('GROMACS genion option: -conc (not an MDP option)')
    expect(label.locator('.setting-tip')).to_contain_text('Default: 0')
    page.locator('[name=salt_molar]').fill('0.15')

    submissions = []
    page.route(f'{live_page.base_url}/', lambda route: (
        submissions.append(route.request.post_data_json), route.fulfill(status=201, json={'id': '555555555555'}))[1])
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_have_text('Run queued.')
    assert submissions[0]['salt_molar'] == '0.15'

    browser.choose_run_type(page, 'cg')
    expect(page.locator('label:has([name=salt_molar])')).to_be_hidden()
    assert not errors, errors


def test_the_stage_editors_state_their_numbers_and_post_while_collapsed(dashboard, live_page):
    """The three AA stages are minimisable editors: NVT open, NPT and production collapsed with their facts.

    The facts line is the stage's own arithmetic -- duration, timestep, the steps they imply and the neighbour-list
    cadence -- so a collapsed stage still says what it holds. A collapsed `<details>` keeps its inputs in the form,
    so its numbers post; only the visible face of the editor is minimised.
    """
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify({run_type:'aa_only',molecule_id:'DDM'}))")
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')

    expect(page.locator('#stage-aa-nvt-facts')).to_have_text(
        '100 ps · 2 fs · 50 000 steps · nstlist 20', timeout=30000)
    # The minimisation editor is the accordion's open stage now; the first dynamics stage starts collapsed.
    assert page.locator('#stage-aa-minimization').evaluate('(el) => el.open') is True
    assert page.locator('#stage-aa-nvt').evaluate('(el) => el.open') is False
    page.locator('#stage-aa-nvt > summary').click()
    assert page.locator('#stage-aa-nvt').evaluate('(el) => el.open') is True
    assert page.locator('#stage-aa-npt').evaluate('(el) => el.open') is False
    assert page.locator('#stage-aa-production').evaluate('(el) => el.open') is False
    expect(page.locator('#stage-aa-npt-facts')).to_have_text('1 000 ps · 2 fs · 500 000 steps · nstlist 20')
    expect(page.locator('#stage-aa-production-facts')).to_have_text(
        '10 000 ps · 2 fs · 5 000 000 steps · nstlist 20')
    # The CG legs are the other run type's: their three editors are out of the AA form's way.
    for stage in ('minimization', 'equilibration', 'production'):
        expect(page.locator(f'#stage-cg-{stage}')).to_be_hidden()

    # A shorter timestep is more steps over the same duration.
    page.locator('[name=aa_nvt_dt_fs]').fill('1')
    expect(page.locator('#stage-aa-nvt-facts')).to_have_text('100 ps · 1 fs · 100 000 steps · nstlist 20')

    # A part whose control is empty is omitted rather than guessed.
    page.locator('[name=aa_nvt_ps]').fill('')
    expect(page.locator('#stage-aa-nvt-facts')).to_have_text('1 fs · nstlist 20')
    page.locator('[name=aa_nvt_ps]').fill('100')
    expect(page.locator('#stage-aa-nvt-facts')).to_have_text('100 ps · 1 fs · 100 000 steps · nstlist 20')

    # Open production, change one of its numbers and two output-cadence boxes, close it again: a collapsed stage
    # still posts, and a blank cadence box writes no setting at all.
    page.locator('#stage-aa-production > summary').click()
    page.locator('[name=aa_production_nstlist]').fill('50')
    page.locator('[name=aa_production_nstlog]').fill('250')
    page.locator('[name=aa_production_xtc_precision]').fill('500')
    page.locator('#stage-aa-production > summary').click()
    assert page.locator('#stage-aa-production').evaluate('(el) => el.open') is False
    expect(page.locator('#stage-aa-production-facts')).to_have_text(
        '10 000 ps · 2 fs · 5 000 000 steps · nstlist 50')

    submissions = []
    page.route(f'{live_page.base_url}/', lambda route: (
        submissions.append(route.request.post_data_json), route.fulfill(status=201, json={'id': '444444444444'}))[1])
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_have_text('Run queued.')
    body = submissions[0]
    assert body['aa_nvt_dt_fs'] == '1'
    assert (body['aa_npt_dt_fs'], body['aa_production_dt_fs']) == ('2', '2')
    assert body['aa_npt_nstlist'] == '20'
    assert body['aa_production_nstlist'] == '50'
    assert body['aa_production_verlet_buffer_tolerance'] == '-1'
    assert body['aa_production_nstlog'] == '250'
    assert body['aa_production_xtc_precision'] == '500'
    # The cadence boxes left blank are not posted: the run keeps the derived rule and GROMACS' defaults.
    assert 'aa_production_nstenergy' not in body and 'aa_production_nstxtcout' not in body
    assert 'aa_production_nstcomm' not in body

    # A CG run consumes a reference that already ran: none of the three AA stage editors is offered, and the three
    # CG editors take their place.
    page.locator('#tab-new').click()
    browser.choose_run_type(page, 'cg')
    for stage in ('nvt', 'npt', 'production'):
        expect(page.locator(f'#stage-aa-{stage}')).to_be_hidden()
    for stage in ('minimization', 'equilibration', 'production'):
        expect(page.locator(f'#stage-cg-{stage}')).to_be_visible()
    expect(page.locator('h4.new-option-title.cg-setting')).to_be_visible()
    # The stage group's heading, its blurb and the box-shape note go with the controls they describe.
    expect(page.locator('h4.new-option-title.aa-setting')).to_be_hidden()
    expect(page.locator('p.hint.aa-setting').first).to_be_hidden()
    assert not errors, errors


def test_the_stage_settings_take_the_wider_half_and_fit_four_in_a_row(dashboard, live_page):
    """The AA form's settings half is the wider one, and four settings of a stage editor share a row.

    Only this form carries the stage editors, so `layout.css` widens the settings column on `:has(.stage-editor)`;
    the pdc workspace's form keeps its 6 + 6 halves. Four per row is the outcome at the default viewport (NVT holds
    six controls -- duration, timestep, neighbour list, Verlet tolerance, thermostat and its coupling time -- so the
    last two wrap), the page still fits the window, and below the breakpoint both halves take the full width.
    """
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify({run_type:'aa_only',molecule_id:'DDM'}))")
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    expect(page.locator('#stage-aa-nvt')).to_be_visible(timeout=30000)
    # Measure only once the stylesheet has laid the grid out; a page whose CSS is still in flight stacks the labels
    # and would read as a layout failure.
    page.wait_for_function("""() => {
      const grid = document.querySelector('#stage-aa-nvt .settings-grid');
      return grid && getComputedStyle(grid).gridTemplateColumns.split(' ').filter(Boolean).length === 4;
    }""", timeout=30000)

    cells = page.locator('#stage-aa-nvt .settings-grid > label').evaluate_all(
        "els => els.map(el => { const box = el.getBoundingClientRect(); return {x: box.x, y: box.y} })")
    assert len(cells) == 6, cells
    first, wrapped = cells[:4], cells[4:]
    assert max(cell['y'] for cell in first) - min(cell['y'] for cell in first) <= 4, cells
    assert len({round(cell['x']) for cell in first}) == 4, cells
    assert all(cell['y'] > max(cell['y'] for cell in first) + 4 for cell in wrapped), cells

    # Read both boxes in one evaluate: the molecule input check settles asynchronously, and two separate
    # bounding_box calls can straddle a reflow and report boxes from two different layouts.
    inputs, settings = page.evaluate("""() => {
      const box = selector => {
        const rect = document.querySelector(selector).getBoundingClientRect();
        return {x: rect.x, y: rect.y, width: rect.width, height: rect.height};
      };
      return [box('#run-form > .new-run-inputs'), box('#run-form > .new-run-settings')];
    }""")
    assert inputs['width'] > settings['width'] + 40, (inputs, settings)
    browser.assert_no_horizontal_scroll(page)

    # Below the breakpoint the scoped spans must not beat the full-width rule: both halves stack.
    page.set_viewport_size({'width': 1000, 'height': 900})
    # Wait for the narrower layout to settle: the half must be full width and the settings half below it, not
    # measured mid-reflow while the two-column spans are still in place.
    page.wait_for_function("""() => {
      const inputs = document.querySelector('#run-form > .new-run-inputs').getBoundingClientRect();
      const settings = document.querySelector('#run-form > .new-run-settings').getBoundingClientRect();
      return Math.abs(settings.width - inputs.width) <= 2 && settings.y >= inputs.y + inputs.height - 1;
    }""", timeout=30000)
    stacked, stacked_settings = page.evaluate("""() => {
      const box = selector => {
        const rect = document.querySelector(selector).getBoundingClientRect();
        return {x: rect.x, y: rect.y, width: rect.width, height: rect.height};
      };
      return [box('#run-form > .new-run-inputs'), box('#run-form > .new-run-settings')];
    }""")
    assert abs(stacked_settings['width'] - stacked['width']) <= 2, (stacked, stacked_settings)
    assert stacked_settings['y'] >= stacked['y'] + stacked['height'] - 1, (stacked, stacked_settings)
    browser.assert_no_horizontal_scroll(page)
    assert not errors, errors


def test_the_help_map_renders_accessible_info_buttons(dashboard, live_page):
    """The info icon is a real button whose text comes from the server's map, and Escape closes the click-opened tip.

    The template carries no help sentence: `dashboard.html` renders the control, `new-run.js` attaches a button per
    entry in `/api/defaults`' `help`, and the button's `aria-describedby` names its tooltip. Hover and keyboard focus
    show it through CSS; a click opens it for touch, and Escape closes it.
    """
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    defaults = {'values': {'box_shape': 'cubic', 'aa_nvt_ps': 100}, 'sources': {'AA': 'stub'}, 'profile': 'draft-smoke',
                'help': {'box_shape': 'The unit cell the protocol builds (stub text).', 'aa_nvt_ps': 'The NVT leg.',
                         'nstlog': 'number of steps between log lines (stub text)'}}
    page.route('**/api/defaults?*', lambda r: r.fulfill(json=defaults))
    page.route('**/api/readiness?*', lambda r: r.fulfill(json={'ready': False, 'checks': [], 'blockers': ['stub']}))
    url = f'{live_page.base_url}/detergent-validation/new-run'
    with page.expect_response(lambda response: '/api/defaults?' in response.url):
        page.goto(url)
    # The panel opens on a CG run, whose fields are the CG leg's; the AA run is the one that builds a box.
    browser.choose_run_type(page, 'aa_only')
    label = page.locator('label:has([name=box_shape])')
    button = label.locator('button.info-btn')
    expect(button).to_have_count(1)
    # The button sits on the caption's line at its right, above the control row.
    geometry = label.evaluate("""el => {
      const help = el.querySelector('.field-help').getBoundingClientRect();
      const control = el.querySelector('.setting-control').getBoundingClientRect();
      const cell = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return {helpY: help.y - cell.y, helpX: help.x - cell.x, controlY: control.y - cell.y,
              marginTop: style.marginTop, marginBottom: style.marginBottom};
    }""")
    assert geometry['helpY'] < 8, geometry
    assert geometry['helpX'] > 20, geometry
    assert geometry['controlY'] > geometry['helpY'] + 12, geometry
    assert geometry['marginTop'] == '0px' and geometry['marginBottom'] == '0px', geometry
    described = button.get_attribute('aria-describedby')
    assert described, 'the info button must name its tooltip'
    tip = page.locator(f'#{described}')
    expect(tip).to_have_attribute('role', 'tooltip')
    # The answer's values also give the tooltip its default line; the stub's help map has no option-label metadata.
    expect(tip).to_contain_text('Default: cubic')
    expect(tip).to_contain_text('The unit cell the protocol builds (stub text).')
    expect(tip).to_be_hidden()
    button.focus()
    expect(tip).to_be_visible()
    button.click()
    expect(tip).to_be_visible()
    page.keyboard.press('Escape')
    assert 'is-open' not in (tip.get_attribute('class') or '')
    page.mouse.move(0, 0)
    expect(tip).to_be_hidden()
    # The fold starts collapsed and opens to the CG production group and the execution controls.
    advanced = page.locator('#new-advanced')
    assert advanced.evaluate('(el) => el.open') is False
    advanced.locator('> summary').click()
    expect(advanced).to_be_visible()
    expect(page.locator('label:has([name=nstlog]) button.info-btn')).to_have_count(1)
    assert not errors, errors


def test_units_ride_inside_inputs_and_info_circles_carry_the_option_and_default(dashboard, live_page):
    """Units sit inside every numeric box; the info circle names the original option and its default or blank rule."""
    from dashboard.execution import settings_help

    dashboard.coordinator.database().replace([])
    page, errors = live_page

    def defaults(route):
        run_type = 'cg' if 'run_type=cg' in route.request.url else 'aa_only'
        route.fulfill(json={'values': new_run_defaults.values(run_type), 'sources': {'stub': 'stub'},
                            'profile': 'stub', 'force_fields': [],
                            'help': settings_help.HELP,
                            'setting_options': settings_help.OPTION_LABELS,
                            'setting_blanks': settings_help.BLANK_DEFAULTS})

    page.route('**/api/defaults?*', defaults)
    page.route('**/api/readiness?*', lambda route: route.fulfill(json={'ready': True, 'checks': [], 'blockers': []}))
    page.route('**/api/setting-presets?*', lambda route: route.fulfill(json={'presets': [], 'default': None}))
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify({run_type:'aa_only',molecule_id:'DDM'}))")
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')

    expect(page.locator('[name=aa_nvt_ps]')).to_have_value('100', timeout=30000)
    # Every settings control has one info button, and its tooltip starts with the original option name.
    controls = page.locator('.run-settings .settings-grid > label').evaluate_all("""els => els.map(el => {
      const control = el.querySelector('input[name], select[name]');
      if (!control) return null;
      return {name: control.name, hasButton: !!el.querySelector('button.info-btn'),
              text: el.querySelector('.setting-tip')?.textContent || ''};
    }).filter(Boolean)""")
    assert controls
    for row in controls:
        assert row['hasButton'], row
        assert row['name'] in settings_help.OPTION_LABELS, row
        assert row['text'].startswith(settings_help.OPTION_LABELS[row['name']]), row

    # The unit lives in the bordered wrapper with the input, not as a caption hint.
    label = page.locator('label:has([name=aa_nvt_ps])')
    assert label.locator('.hint').count() == 0
    expect(label.locator('.unit-field .unit')).to_have_text('ps')
    wrapper = label.locator('.unit-field').bounding_box()
    number = label.locator('[name=aa_nvt_ps]').bounding_box()
    unit = label.locator('.unit').bounding_box()
    assert wrapper and number and unit
    assert number['x'] >= wrapper['x'] - 1 and number['x'] + number['width'] <= unit['x'] + 1
    assert unit['x'] + unit['width'] <= wrapper['x'] + wrapper['width'] + 1

    # The reviewed default and the blank rule each appear in the info circle.
    tip = label.locator('.setting-tip')
    expect(tip).to_contain_text('MDP option: nsteps (duration converted with the timestep)')
    expect(tip).to_contain_text('Default: 100')
    expect(page.locator('label:has([name=lincs_order]) .setting-tip')).to_contain_text(
        'If blank: GROMACS default 4')
    expect(page.locator('label:has([name=coulomb_modifier]) .setting-tip')).to_contain_text(
        'MDP option: coulomb-modifier')
    expect(page.locator('label:has([name=coulomb_modifier]) .setting-tip')).to_contain_text(
        'If blank: GROMACS default Potential-shift-Verlet')
    # A blank box has no placeholder repeating its default.
    assert page.locator('[name=lincs_order]').get_attribute('placeholder') is None
    assert page.locator('[name=coulomb_modifier]').get_attribute('placeholder') is None

    # Switching run type rewrites the tooltip: the shared neighbour cut-off has a reviewed AA default but the CG
    # profile leaves it to GROMACS.
    browser.choose_run_type(page, 'cg')
    page.wait_for_function("""() => {
      const tip = document.querySelector('label:has([name=rlist]) .setting-tip');
      return tip && tip.textContent.includes('If blank: GROMACS sizes the neighbour list');
    }""", timeout=30000)
    expect(page.locator('label:has([name=rlist]) .setting-tip')).not_to_contain_text('Default: 1.2')
    assert not errors, errors


def test_the_coupling_hmr_timestep_and_label_are_editable_and_post(dashboard, live_page):
    """Thermostat on every dynamics stage, barostat where the stage couples pressure, one HMR factor, no dt ceiling.

    The NVT leg fixes its box, so it has no barostat control at all; NPT and production have all six. The label is
    free text and takes the row's spare width rather than the 9 rem numeric-control cap.
    """
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify({run_type:'aa_only',molecule_id:'DDM'}))")
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')

    # The minimisation editor opens first, so the NVT stage is opened before its controls are used.
    page.locator('#stage-aa-nvt > summary').click()
    # The old 4 fs ceiling is gone; the floor stays.
    timestep = page.locator('[name=aa_nvt_dt_fs]')
    expect(timestep).to_have_value('2', timeout=30000)
    assert timestep.get_attribute('max') is None
    timestep.fill('5')

    expect(page.locator('[name=aa_nvt_tcoupl]')).to_have_value('V-rescale')
    assert page.locator('[name=aa_nvt_pcoupl]').count() == 0, 'NVT fixes the box; it has no barostat'

    # `name="aa-stages"` is an accordion, so each stage is opened (closing the previous one) before it is read or
    # filled; its controls stay in the form even when the editor is collapsed again.
    page.locator('#stage-aa-npt > summary').click()
    for field in ('tcoupl', 'tau_t', 'pcoupl', 'pcoupltype', 'tau_p', 'compressibility'):
        assert page.locator(f'[name=aa_npt_{field}]').count() == 1, field
    expect(page.locator('[name=aa_npt_pcoupl]')).to_have_value('C-rescale')
    page.locator('[name=aa_npt_tcoupl]').select_option('Berendsen')
    page.locator('[name=aa_npt_tau_t]').fill('2')
    page.locator('[name=aa_npt_pcoupltype]').select_option('semiisotropic')
    page.locator('[name=aa_npt_compressibility]').fill('2e-5')

    page.locator('#stage-aa-production > summary').click()
    for field in ('tcoupl', 'tau_t', 'pcoupl', 'pcoupltype', 'tau_p', 'compressibility'):
        assert page.locator(f'[name=aa_production_{field}]').count() == 1, field
    expect(page.locator('[name=aa_production_pcoupl]')).to_have_value('Parrinello-Rahman')
    page.locator('[name=aa_production_tau_p]').fill('7')
    page.locator('[name=mass_repartition_factor]').fill('3')

    # The label box is wider than the numeric controls' cap (9 rem = 144 px).
    assert page.locator('[name=label]').bounding_box()['width'] > 250

    submissions = []
    page.route(f'{live_page.base_url}/', lambda route: (
        submissions.append(route.request.post_data_json), route.fulfill(status=201, json={'id': '555555555555'}))[1])
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_have_text('Run queued.')
    body = submissions[0]
    assert body['aa_nvt_dt_fs'] == '5'
    assert (body['aa_npt_tcoupl'], body['aa_npt_tau_t']) == ('Berendsen', '2')
    assert body['aa_npt_pcoupltype'] == 'semiisotropic'
    assert body['aa_npt_compressibility'] == '2e-5'
    assert body['aa_production_tau_p'] == '7'
    assert body['mass_repartition_factor'] == '3'
    assert body['aa_nvt_tcoupl'] == 'V-rescale' and body['aa_nvt_tau_t'] == '1'
    assert not errors, errors


def test_a_preset_saved_before_the_topology_choice_does_not_inherit_a_stale_vsite(dashboard, live_page):
    """The preset supplies the all-atom default when it predates the field; it must not carry a prior vsite over.

    `Glucose-AA-fast1` was saved before the Topology group existed and pins `mdrun_update=gpu`, which GROMACS
    refuses for a pdb2gmx vsite topology. Loading it after selecting Hydrogens must therefore reset the choice.
    """
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    page.route('**/api/setting-presets?*', lambda route: route.fulfill(json={
        'presets': [{'id': 'old', 'name': 'old preset', 'run_type': 'aa_only',
                     'settings': {'box_nm': 3.0, 'mdrun_update': 'gpu'}}],
        'default': None}))
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    expect(page.locator('#new')).to_have_attribute('aria-busy', 'false')
    browser.choose_run_type(page, 'aa_only')
    expect(page.locator('[name=vsite]')).to_be_visible()
    page.locator('[name=vsite]').select_option('hydrogens')
    page.locator('#preset-select').select_option('old')
    page.locator('#preset-load').click()
    expect(page.locator('[name=vsite]')).to_have_value('none')
    expect(page.locator('[name=box_nm]')).to_have_value('3')
    assert errors == []


def test_loading_a_preset_keeps_start_usable_while_readiness_is_slow(dashboard, live_page):
    """A preset changes settings readiness does not read; re-asking must not disable Start and swallow the click.

    The reported failure was exactly this: `Glucose-AA-VS-0` loads, Start appears disabled, and no request is made.
    """
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    page.route('**/api/setting-presets?*', lambda route: route.fulfill(json={
        'presets': [{'id': 'vs', 'name': 'Glucose-AA-VS-0', 'run_type': 'aa_only',
                     'settings': {'box_nm': 3.0, 'vsite': 'hydrogens', 'mdrun_update': 'cpu'}}],
        'default': None}))

    def slow_readiness(route):
        time.sleep(1)
        route.fulfill(json={'ready': True, 'checks': [], 'blockers': []})

    def queue(route):
        if route.request.method != 'POST':
            route.fallback()
            return
        route.fulfill(status=201, json={'id': '333333333333'})

    page.route('**/api/readiness?*', slow_readiness)
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify("
                         "{run_type:'aa_only',molecule_id:'DDM',vsite:'none',mdrun_update:'cpu'}))")
    page.route(f'{live_page.base_url}/', queue)
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    expect(page.locator('#new')).to_have_attribute('aria-busy', 'false')
    expect(page.locator('#start-run')).to_be_enabled()
    page.locator('#start-run').scroll_into_view_if_needed()
    page.locator('#preset-select').select_option('vs')
    page.locator('#preset-load').click()
    # Click immediately, as a reader does after the preset bar: locator.click would wait for enabled and hide the bug.
    page.locator('#start-run').scroll_into_view_if_needed()
    box = page.locator('#start-run').bounding_box()
    page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    expect(page.locator('#notice')).to_have_text('Run queued.')
    assert not errors, errors


def test_a_hidden_out_of_range_setting_does_not_block_start(dashboard, live_page):
    """Native validation used to inspect controls this run does not send; a hidden invalid CG value killed Start."""
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    submitted = []
    page.route(f'{live_page.base_url}/', lambda route: (
        submitted.append(route.request.post_data_json), route.fulfill(status=201, json={'id': '444444444444'}))[1]
        if route.request.method == 'POST' else route.fallback())
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify("
                         "{run_type:'aa_only',molecule_id:'DDM'}))")
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    expect(page.locator('#new')).to_have_attribute('aria-busy', 'false')
    expect(page.locator('#start-run')).to_be_enabled()
    # A CG value left out of range is hidden on an AA form, and its native bubble has nowhere to appear.
    page.evaluate("document.querySelector('[name=cg_production_ps]').value = '0'")
    assert page.evaluate("document.querySelector('#run-form').checkValidity()") is False
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_have_text('Run queued.')
    assert 'cg_production_ps' not in submitted[0]
    assert not errors, errors


def test_start_stays_usable_while_a_readiness_recheck_is_slow(dashboard, live_page):
    """After a ready answer, a settings-triggered re-check must not disable Start and swallow the click."""
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    page.route('**/api/readiness?*', lambda route: (time.sleep(3), route.fulfill(
        json={'ready': True, 'checks': [], 'blockers': []}))[1])
    page.route(f'{live_page.base_url}/', lambda route: route.fulfill(status=201, json={'id': '555555555555'})
               if route.request.method == 'POST' else route.fallback())
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify("
                         "{run_type:'aa_only',molecule_id:'DDM'}))")
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    page.get_by_role('tab', name='New run', exact=True).click()
    expect(page.locator('#new')).to_have_attribute('aria-busy', 'false')
    expect(page.locator('#start-run')).to_be_enabled(timeout=15000)
    page.locator('#start-run').scroll_into_view_if_needed()
    # Changing a setting re-asks readiness; the button must stay usable while that answer is outstanding. The fill
    # scrolls to its own field now that Run and stages is in the left stack, so bring the launch row back into view
    # before clicking it (the layout move is not what this test measures).
    page.locator('[name=temperature_k]').fill('305')
    page.locator('#start-run').scroll_into_view_if_needed()
    assert page.locator('#start-run').is_enabled()
    box = page.locator('#start-run').bounding_box()
    page.mouse.click(box['x'] + box['width'] / 2, box['y'] + box['height'] / 2)
    expect(page.locator('#notice')).to_have_text('Run queued.')
    assert not errors, errors

def test_the_energy_minimization_editor_states_posts_and_restores_its_reviewed_values(dashboard, live_page):
    """The AA minimisation editor is the reviewed aa-em-v1 profile's three numbers, and they behave like a stage.

    Its facts line states them while the editor is collapsed, changing the step cap refreshes it and reaches the
    queue payload, and the generic Default button restores the value `/api/defaults` advertised.
    """
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify({run_type:'aa_only',molecule_id:'DDM'}))")
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')

    expect(page.locator('[name=aa_minimization_steps]')).to_have_value('20000', timeout=30000)
    expect(page.locator('[name=aa_minimization_emtol]')).to_have_value('1000')
    expect(page.locator('[name=aa_minimization_emstep]')).to_have_value('0.01')
    expect(page.locator('#stage-aa-minimization-facts')).to_have_text(
        '20 000 steps · 1 000 kJ/mol/nm · 0.01 nm')

    # A changed step cap refreshes the facts line before the run is queued.
    page.locator('[name=aa_minimization_steps]').fill('30000')
    expect(page.locator('#stage-aa-minimization-facts')).to_have_text(
        '30 000 steps · 1 000 kJ/mol/nm · 0.01 nm')

    # The Default button restores the reviewed value, and the facts line follows it.
    page.locator('#stage-aa-minimization button[data-field="aa_minimization_steps"]').click()
    expect(page.locator('[name=aa_minimization_steps]')).to_have_value('20000')
    expect(page.locator('#stage-aa-minimization-facts')).to_have_text(
        '20 000 steps · 1 000 kJ/mol/nm · 0.01 nm')

    # A changed step cap is what the queued run carries.
    page.locator('[name=aa_minimization_steps]').fill('30000')
    submissions = []
    page.route(f'{live_page.base_url}/', lambda route: (
        submissions.append(route.request.post_data_json), route.fulfill(status=201, json={'id': '666666666666'}))[1])
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_have_text('Run queued.')
    body = submissions[0]
    assert body['aa_minimization_steps'] == '30000'
    assert (body['aa_minimization_emtol'], body['aa_minimization_emstep']) == ('1000', '0.01')
    assert not errors, errors
