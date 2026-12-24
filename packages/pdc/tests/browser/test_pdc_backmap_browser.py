"""T11: back-mapping is optional, and the review says what the run will and will not produce.

CG2AT2 becomes a toggle, off by default: the CG system is the run's own product and converting it is an opt-in. The
panel has to say the difference out loud:
switched on, the run ends atomistic; switched off, the back-map stage records `skipped` and the run stops
coarse-grained. A review that said the same thing either way would let a reader mistake a run without back-mapping
for one with it, so the two states are asserted to be different strings, and the toggle's value is asserted to
travel on the payload.
"""
import re

from playwright.sync_api import expect

from tests.harness import browser

CATALOG = {
    'templates': [{'id': 'DDM:DDM', 'name': 'DDM skeleton', 'molecule': 'DDM', 'residue': 'DDM',
                   'template': 'molecules/Swiss-Param/DDM/micelle_template.json', 'registered_type': 'registered-template',
                   'files_present': True, 'missing_files': [],
                   'limitations': ['skeleton placeholder template, not a fitted detergent model']}],
    'proteins': [{'id': 'molecules/1qj8/1qj8.pdb', 'name': '1qj8', 'path': 'molecules/1qj8/1qj8.pdb',
                  'source': 'packaged', 'half_thickness_nm': 1.35}],
    'defaults': {'aggregation_number': 150, 'assessment_ns': 100, 'extension_ns': 900, 'salt_molar': 0.15,
                 'box_margin_nm': 2.0, 'contact_nm': 0.6,
                 'selection_threshold_fraction': 0.1},
}


def serve(page):
    browser.serve_pdc_new_run(page, catalogue=CATALOG)
    page.route(re.compile(r'/api/setting-presets'),
               lambda route: route.fulfill(json={'presets': [], 'default': None}))
    page.route(re.compile(r'/encapsulation'),
               lambda route: route.fulfill(status=400, json={'error': 'sizing is not exercised here'}))


def open_panel(page, base_url):
    return browser.open_pdc_new_run(page, base_url, protein='molecules/1qj8/1qj8.pdb')


def test_the_toggle_is_off_by_default_and_the_review_names_the_coarse_grained_end(dashboard, live_page):
    """Off by default: a run that never touches the toggle stops coarse-grained."""
    page, errors = live_page
    serve(page)
    open_panel(page, live_page.base_url)

    toggle = page.locator('[name=backmap]')
    expect(toggle).to_be_visible()
    assert not toggle.is_checked(), 'back-mapping is the run\'s own opt-in'
    expect(page.locator('[data-new-summary=backmap]')).to_contain_text('coarse-grained')
    assert page.locator('.new-pdc-backmap-node').count() == 0, 'a skipped back-map is not drawn as a stage'
    expect(page.locator('.new-pdc-backmap-note')).to_contain_text('skipped')
    assert errors == [], errors


def test_switching_it_on_says_the_run_ends_atomistic(dashboard, live_page):
    """The two states must not read alike: a reader cannot mistake one for the other."""
    page, errors = live_page
    serve(page)
    open_panel(page, live_page.base_url)

    summary = page.locator('[data-new-summary=backmap]')
    off_text = summary.inner_text()
    assert 'coarse-grained' in off_text, off_text

    page.locator('[name=backmap]').check()
    on_text = summary.inner_text()
    assert 'atomistic' in on_text, on_text
    assert on_text != off_text
    # The active path adds the stage that will run; the result says what the run actually produces.
    # The ordinal is the stage's place in the path this run will take, so it moves with the other toggles; the
    # subject here is that the stage is drawn at all.
    expect(page.locator('.new-pdc-backmap-node text.title')).to_contain_text('Back-map')
    expect(page.locator('.new-pdc-flow [data-stage=result]')).to_contain_text('atomistic complex')
    expect(page.locator('.new-pdc-backmap-note')).to_contain_text('atomistic')

    # And back off: the coarse-grained sentence returns, so the review tracks the toggle rather than a stale render.
    page.locator('[name=backmap]').uncheck()
    expect(summary).to_contain_text('coarse-grained')
    assert errors == [], errors


def test_the_toggle_value_reaches_the_payload(dashboard, live_page):
    """On and off are both stated, so a run cannot be read as back-mapped when it is not."""
    page, errors = live_page
    posted = {}
    serve(page)

    def queue(route):
        if route.request.method != 'POST':
            route.fallback()
            return
        posted.update(route.request.post_data_json or {})
        route.fulfill(status=201, json={'id': 'pdcqueued1', 'run_type': 'pdc'})

    page.route(re.compile(r'^http://127\.0\.0\.1:\d+/$'), queue)
    open_panel(page, live_page.base_url)

    page.locator('[name=backmap]').uncheck()
    expect(page.locator('#start-run')).to_be_enabled()
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_contain_text('Run queued.', timeout=30000)
    assert posted['backmap'] is False, posted

    posted.clear()
    page.get_by_role('tab', name='New run', exact=True).click()
    page.locator('[name=backmap]').check()
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_contain_text('Run queued.', timeout=30000)
    assert posted['backmap'] is True, posted
    assert errors == [], errors


def test_the_protein_virtual_site_choice_is_offered_and_reaches_the_payload(dashboard, live_page):
    """The back-map's pdb2gmx choice: three values, `none` by default, and the chosen one on the payload.

    The control is a section of the Stage settings fieldset now. The review names the value and the flag it becomes,
    so a reader can tell whether this run's pdb2gmx will virtualise the protein.
    """
    page, errors = live_page
    posted = {}
    serve(page)

    def queue(route):
        if route.request.method != 'POST':
            route.fallback()
            return
        posted.update(route.request.post_data_json or {})
        route.fulfill(status=201, json={'id': 'pdcqueued1', 'run_type': 'pdc'})

    page.route(re.compile(r'^http://127\.0\.0\.1:\d+/$'), queue)
    open_panel(page, live_page.base_url)

    # This choice reaches pdb2gmx inside the back-map, which is off by default now: switch it on so the review names
    # the flag this test is about.
    page.locator('[name=backmap]').check()
    choice = page.locator('[name=protein_vsite]')
    expect(choice).to_be_visible()
    assert choice.input_value() == 'none', 'the default is the flag-less back-map every earlier run had'
    options = page.evaluate("Array.from(document.querySelectorAll('[name=protein_vsite] option'))"
                            ".map(o => [o.value, o.textContent])")
    assert options == [['none', 'None'], ['hydrogens', 'Hydrogens'], ['aromatics', 'Aromatics']], options
    expect(page.locator('[data-new-summary=vsite]')).to_contain_text('none')

    choice.select_option('hydrogens')
    expect(page.locator('[data-new-summary=vsite]')).to_contain_text('pdb2gmx -vsite hydrogens')
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_contain_text('Run queued.', timeout=30000)
    assert posted['protein_vsite'] == 'hydrogens', posted
    assert errors == [], errors
