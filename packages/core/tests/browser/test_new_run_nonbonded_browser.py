"""The New run form's one Nonbonded and constraints section.

The section is shared by the AA and CG legs (docs/plans/2026-11-18-new-run-nonbonded-and-constraints.md): the AA
run's PME stages and the CG run's reaction-field legs read the same controls, and a control that belongs to one
kind is hidden for the other. The reviewed values prefill the boxes; a control whose blank is the reviewed rule
clears on its Default button and is never posted blank.
"""

from playwright.sync_api import expect

from tests.harness import browser, new_run_defaults


def stub(page):
    def defaults(route):
        values = new_run_defaults.values('cg' if 'run_type=cg' in route.request.url else 'aa_only')
        route.fulfill(json={'values': values, 'sources': {'AA': 'CHARMM AA protocol', 'CG': 'cg profiles'},
                            'profile': 'standard', 'force_fields': []})
    page.route('**/api/defaults?*', defaults)
    page.route('**/api/readiness?*', lambda route: route.fulfill(json={'ready': True, 'checks': [], 'blockers': []}))
    page.route('**/api/setting-presets?*', lambda route: route.fulfill(json={'presets': [], 'default': None}))


def open_form(page, base_url, run_type):
    page.add_init_script("localStorage.setItem('ddm.form', JSON.stringify({run_type:'%s',molecule_id:'DDM'}))"
                         % run_type)
    page.goto(f'{base_url}/detergent-validation/new-run')
    expect(page.locator('#new-nonbonded-title')).to_be_visible(timeout=30000)


def test_the_aa_form_shows_the_shared_section_with_the_force_fields_own_values(dashboard, live_page):
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    open_form(page, live_page.base_url, 'aa_only')

    # The section replaced the old CG-production cut-off group inside Other run options.
    assert page.locator('[name=rlist]').count() == 1
    assert page.locator('#new-cutoffs-title').count() == 0
    expect(page.locator('[name=rlist]')).to_have_value('1.2')
    expect(page.locator('[name=rcoulomb]')).to_have_value('1.2')
    expect(page.locator('[name=rvdw]')).to_have_value('1.2')
    expect(page.locator('[name=rvdw_switch]')).to_have_value('1')
    expect(page.locator('[name=vdw_modifier]')).to_have_value('force-switch')
    # The AA half is PME: the reaction-field controls belong to the CG form and stay out of this one.
    expect(page.locator('[name=epsilon_rf]')).to_be_hidden()
    expect(page.locator('[name=lincs_iter]')).to_be_visible()

    # A control whose reviewed rule is "no line" starts blank and its Default button clears it.
    expect(page.locator('[name=nsttcouple]')).to_have_value('')
    page.locator('[name=nsttcouple]').fill('50')
    page.locator('button.use-default[data-field=nsttcouple]').click()
    expect(page.locator('[name=nsttcouple]')).to_have_value('')
    page.locator('[name=nsttcouple]').fill('50')

    submissions = []
    page.route(f'{live_page.base_url}/', lambda route: (
        submissions.append(route.request.post_data_json), route.fulfill(status=201, json={'id': '555555555555'}))[1])
    page.locator('[name=rvdw]').fill('1.1')
    page.locator('[name=rvdw_switch]').fill('0.9')
    page.locator('[name=lincs_order]').fill('6')
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_have_text('Run queued.')
    body = submissions[0]
    assert (body['rlist'], body['rcoulomb'], body['rvdw'], body['rvdw_switch']) == ('1.2', '1.2', '1.1', '0.9')
    assert body['nsttcouple'] == '50' and body['lincs_order'] == '6'
    # A blank LINCS field writes no setting at all: the reviewed profile keeps its own line.
    assert 'lincs_iter' not in body and 'epsilon_rf' not in body
    assert not errors, errors


def test_the_cg_form_shows_the_reaction_field_controls_and_hides_the_aa_lincs_one(dashboard, live_page):
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    stub(page)
    open_form(page, live_page.base_url, 'cg')

    expect(page.locator('[name=rcoulomb]')).to_have_value('1.1')
    expect(page.locator('[name=rvdw]')).to_have_value('1.1')
    expect(page.locator('[name=vdw_modifier]')).to_have_value('potential-shift-verlet')
    expect(page.locator('[name=coulombtype]')).to_have_value('reaction-field')
    expect(page.locator('[name=epsilon_r]')).to_have_value('15')
    expect(page.locator('[name=epsilon_rf]')).to_have_value('0')
    # rlist is the one shared control the CG profile leaves to GROMACS: the box is blank, not a pinned number.
    expect(page.locator('[name=rlist]')).to_have_value('')
    # LINCS is inert for a CG model (its profiles state constraints = none); the AA-only iteration count is out.
    expect(page.locator('[name=lincs_order]')).to_have_value('4')
    expect(page.locator('[name=lincs_iter]')).to_be_hidden()
    page.set_viewport_size({'width': 390, 'height': 844})
    browser.assert_no_horizontal_scroll(page)
    assert not errors, errors
