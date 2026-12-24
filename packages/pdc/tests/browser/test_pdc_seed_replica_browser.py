"""The protein-detergent New run panel's replicas protocol: the mode, its two bodies, and what each launch posts.

The plan's two new actions are one card's choice. A seed run is today's build with `pdc_protocol: 'seed'` and its own
`pdc_seed_ns`; replicas are not a build at all -- the seed carries the detergent, protein, box and physics -- so the
request is exactly `{seed, count, ns}` and the hidden build fields' native `required` must not be able to stop it.
The cost lines come from the measured 2.57 GB per 100 ns, and the review states the same numbers the card computes.
"""
import re

from playwright.sync_api import expect

from tests.harness import browser

TEMPLATE = 'molecules/Swiss-Param/DDM/micelle_template.json'
CATALOG = {
    'templates': [{'id': 'DDM:DDM', 'name': 'DDM skeleton', 'molecule': 'DDM', 'residue': 'DDM',
                   'template': TEMPLATE, 'registered_type': 'registered-template',
                   'files_present': True, 'missing_files': [],
                   'limitations': ['skeleton placeholder template, not a fitted detergent model']}],
    'proteins': [],
    'defaults': {'aggregation_number': 192, 'assessment_ns': 100, 'extension_ns': 900,
                 'salt_molar': 0.15, 'box_margin_nm': 2.0, 'contact_nm': 0.6, 'belt_gap_nm': 0.0,
                 'radius_nm': 3.0, 'min_body_gap_nm': 0.3, 'belt_axial_window_nm': 0.75,
                 'belt_vertical_spread_nm': 4.0, 'belt_offset_nm': 0.0,
                 'belt_outlier_distance_nm': 0.75, 'selection_threshold_fraction': 0.1},
    'help': {},
}

#: One completed seed with a protein and one without, newest first: the selector's order and the system line are read
#: from these, and the family's cost adds the chosen seed's own length to the replicas'.
SEEDS = {'seeds': [
    {'id': 'seedaaaaaaaa', 'label': 'DDM_2ydo_192_seed_10ns', 'seed_ns': 10,
     'completed_at': '2026-12-07T09:00:00+00:00', 'molecule_id': 'DDM',
     'protein': 'molecules/1qj8/1qj8.pdb', 'template': TEMPLATE, 'replica_count': 0},
    {'id': 'seedbbbbbbbb', 'label': 'DDM_2ydo_144_seed_5ns', 'seed_ns': 5,
     'completed_at': '2026-12-06T09:00:00+00:00', 'molecule_id': 'DDM',
     'protein': None, 'template': TEMPLATE, 'replica_count': 2},
]}


def open_panel(page, base_url):
    """The panel with the reads its mode card and mount make answered, and its busy state waited out."""
    browser.serve_files(page,
                        (re.compile(r'/api/pdc/catalog'), CATALOG),
                        (re.compile(r'/api/detergents'), browser.DETERGENTS),
                        (re.compile(r'/api/pdc/conformations/runs'), {'runs': []}),
                        (re.compile(r'/api/pdc/conformations/libraries'), {'libraries': []}),
                        (re.compile(r'/api/setting-presets'), {'presets': [], 'default': None}),
                        (re.compile(r'/api/readiness\?'), {'ready': True, 'checks': [], 'blockers': []}),
                        (re.compile(r'/api/pdc/seeds'), SEEDS))
    opened = browser.open_pdc_new_run(page, base_url)
    page.wait_for_function("() => document.querySelector('#new-run')?.getAttribute('aria-busy') !== 'true'",
                           timeout=30000)
    return opened


def choose_mode(page, label):
    """Click a mode card; the radio itself is visually hidden and fills the card."""
    page.locator('.new-pdc-mode .mode-card').filter(has_text=label).click()


def capture_root_post(page, posted):
    """The existing create route's POST, and nothing else: a GET on the page falls through."""
    def queue(route):
        if route.request.method != 'POST':
            route.fallback()
            return
        posted.append(route.request.post_data_json or {})
        route.fulfill(status=201, json={'id': 'pdcseed00001', 'run_type': 'pdc'})
    page.route(re.compile(r'^http://127\.0\.0\.1:\d+/$'), queue)


def capture_replicas_post(page, posted, *, status=201, body=None, error=None):
    def answer(route):
        posted.append(route.request.post_data_json or {})
        if error is not None:
            route.fulfill(status=status, json={'error': error})
            return
        route.fulfill(status=status, json=body or {'seed': posted[-1].get('seed'),
                                                   'replicas': [f'replica{index:04d}' for index in range(1, 6)]})
    page.route(re.compile(r'/api/pdc/replicas'), answer)


def test_the_card_defaults_to_a_single_run_and_shows_only_that_body(dashboard, live_page):
    page, errors = live_page
    open_panel(page, live_page.base_url)

    assert page.locator('.new-pdc-mode input[value=single]').is_checked()
    expect(page.locator('[data-protocol-block=single]')).to_be_visible()
    expect(page.locator('[data-protocol-block=seed]')).to_be_hidden()
    expect(page.locator('[data-protocol-block=replicas]')).to_be_hidden()
    expect(page.locator('[data-new-summary=protocol]')).to_have_text('Single production run')
    expect(page.locator('[data-new-summary=seed-duration]')).to_be_hidden()
    expect(page.locator('[data-new-summary=family-count]')).to_be_hidden()
    # Today's build is still the form: the detergent and stage cards are there, and the review's output is the
    # assessment+extension trajectory at the plan's own measurement (1000 ns is 25.7 GB).
    expect(page.locator('.new-pdc-detergent-card')).to_be_visible()
    expect(page.locator('#run-form fieldset.new-pdc-stages')).to_be_visible()
    expect(page.locator('[data-new-summary=output]')).to_have_text('26 GB trajectory')
    assert errors == [], errors


def test_seed_mode_states_the_duration_and_posts_the_role_and_the_length(dashboard, live_page):
    page, errors = live_page
    posted = []
    capture_root_post(page, posted)
    open_panel(page, live_page.base_url)

    choose_mode(page, 'Seed run')

    expect(page.locator('[data-protocol-block=seed]')).to_be_visible()
    expect(page.locator('[data-protocol-block=single]')).to_be_hidden()
    expect(page.locator('[name=pdc_seed_ns]')).to_have_value('10')
    expect(page.locator('[data-new-summary=seed-duration]')).to_be_visible()
    expect(page.locator('[data-new-summary=seed-duration]')).to_contain_text('10 ns')
    expect(page.locator('[data-new-summary=protocol]')).to_have_text('Seed run · 10 ns unrestrained')
    expect(page.locator('[data-new-summary=sampling]')).to_have_text('10 ns seed · one unrestrained production leg')
    expect(page.locator('.new-pdc-seed-cost')).to_contain_text('0.26 GB')
    # The workflow is the chain stopped after the seed, not the removal/extension/back-map path.
    flow = page.locator('.new-pdc-flow')
    expect(flow).to_contain_text('Seed')
    expect(flow).to_contain_text('Stop')
    expect(page.locator('.new-pdc-flow-skipped')).to_contain_text('a seed stops after its unrestrained production leg')

    seed_ns = page.locator('[name=pdc_seed_ns]')
    seed_ns.fill('12')
    seed_ns.press('Tab')
    expect(page.locator('[data-new-summary=seed-duration]')).to_contain_text('12 ns')
    expect(page.locator('.new-pdc-seed-cost')).to_contain_text('0.31 GB')

    expect(page.locator('#start-run')).to_be_enabled()
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_contain_text('Run queued.')

    assert posted, 'the seed run did not post to the create route'
    assert posted[-1]['pdc_protocol'] == 'seed'
    assert posted[-1]['pdc_seed_ns'] == 12
    assert posted[-1]['run_type'] == 'pdc'
    assert errors == [], errors


def test_a_seed_disables_the_lengths_and_steps_it_sets_for_itself(dashboard, live_page):
    """The seed's production length is the seed duration and its extension never runs; the boxes that would say
    otherwise are disabled, while the equilibration legs keep their own steps."""
    page, errors = live_page
    open_panel(page, live_page.base_url)

    choose_mode(page, 'Seed run')
    expect(page.locator('[name=label]')).to_have_value('DDM_micelle_192_1conf_seed')
    for selector in ('[name=pdc_assessment_ns]', '[name=pdc_extension_ns]',
                     '.pdc-steps[data-stage=assessment]', '.pdc-steps[data-stage=extension]'):
        expect(page.locator(selector).first).to_be_disabled()
    # The equilibration legs are the seed's own build, so their step boxes stay editable.
    expect(page.locator('[name=pdc_minimisation_steps]')).to_be_enabled()
    expect(page.locator('.pdc-steps[data-stage=nvt]').first).to_be_enabled()
    expect(page.locator('.pdc-default[data-field=pdc_assessment_ns]')).to_be_disabled()

    page.locator('details.stage-editor[data-stage=production] summary').click()
    expect(page.locator('.new-pdc-seed-fixed')).to_be_visible()
    expect(page.locator('.new-pdc-seed-fixed')).to_contain_text('extension never runs')

    choose_mode(page, 'Single production run')
    expect(page.locator('[name=label]')).to_have_value('DDM_micelle_192_1conf_1us')
    expect(page.locator('[name=pdc_assessment_ns]')).to_be_enabled()
    expect(page.locator('[name=pdc_extension_ns]')).to_be_enabled()
    expect(page.locator('.pdc-steps[data-stage=assessment]').first).to_be_enabled()
    expect(page.locator('.pdc-steps[data-stage=extension]').first).to_be_enabled()
    assert errors == [], errors


def test_replicas_mode_asks_for_seed_count_and_length_and_posts_only_those(dashboard, live_page):
    page, errors = live_page
    posted, root_posted = [], []
    capture_replicas_post(page, posted)
    capture_root_post(page, root_posted)
    open_panel(page, live_page.base_url)

    choose_mode(page, 'Replicas from a seed')

    # The build is the seed's: the System, Box and Run and stages cards step out of the way rather than being posted.
    expect(page.locator('[data-protocol-block=replicas]')).to_be_visible()
    expect(page.locator('.new-pdc-mode .mode-card.is-selected')).to_contain_text('Replicas from a seed')
    expect(page.locator('.new-run-system')).to_be_hidden()
    expect(page.locator('.new-run-box')).to_be_hidden()
    # The workflow stays: it is the family chain this launch builds, and the protocol block above only summarises it.
    expect(page.locator('.new-run-stage .new-pdc-workflow')).to_be_visible()
    expect(page.locator('.new-run-stage .new-pdc-name')).to_be_hidden()
    expect(page.locator('.new-run-stage .new-pdc-advanced')).to_be_hidden()
    expect(page.locator('.new-pdc-detergent-card')).to_be_hidden()
    expect(page.locator('.new-pdc-protein-card')).to_be_hidden()
    expect(page.locator('#run-form fieldset.new-pdc-stages')).to_be_hidden()
    expect(page.locator('[data-new-summary=family-count]')).to_be_visible()
    expect(page.locator('[data-new-summary=detergent]')).to_be_hidden()

    pick = page.locator('.new-pdc-seed-pick')
    expect(pick).to_be_visible()
    options = page.evaluate("() => [...document.querySelectorAll('.new-pdc-seed-pick option')].map(o => o.value)")
    assert options == ['seedaaaaaaaa', 'seedbbbbbbbb'], options
    expect(pick).to_have_value('seedaaaaaaaa')
    expect(page.locator('[name=pdc_replica_count]')).to_have_value('5')
    expect(page.locator('[name=pdc_replica_ns]')).to_have_value('300')
    expect(page.locator('.new-pdc-seed-system')).to_contain_text('detergent DDM')
    expect(page.locator('.new-pdc-seed-system')).to_contain_text('1qj8')

    # The review and the cost line agree with the plan's numbers: 10 + 5 x 300 ns, 0.26 + 5 x 7.7 = 39 GB.
    expect(page.locator('[data-new-summary=protocol]')).to_have_text('Replicas from a seed · 5 × 300 ns')
    expect(page.locator('[data-new-summary=family-seed]')).to_contain_text('DDM_2ydo_192_seed_10ns')
    expect(page.locator('[data-new-summary=family-count]')).to_have_text('5 independent runs')
    expect(page.locator('[data-new-summary=family-length]')).to_have_text('300 ns each')
    expect(page.locator('[data-new-summary=sampling]')).to_have_text('1510 ns family total (10 + 5 × 300)')
    expect(page.locator('[data-new-summary=output]')).to_have_text('39 GB · 5 trajectories')
    expect(page.locator('.new-pdc-family-cost')).to_contain_text('1510 ns of sampling')
    expect(page.locator('.new-pdc-family-cost')).to_contain_text('39 GB')
    expect(page.locator('.new-pdc-family-cost')).to_contain_text('5 GPU legs queued one at a time')
    expect(page.locator('#start-run')).to_be_enabled()
    expect(page.locator('#start-run-share')).to_be_disabled()

    # A change of seed is answered by a re-read of the list, and the chosen seed moves the summary.
    with page.expect_request(re.compile(r'/api/pdc/seeds')):
        pick.select_option('seedbbbbbbbb')
    expect(page.locator('[data-new-summary=family-seed]')).to_contain_text('DDM_2ydo_144_seed_5ns')
    expect(page.locator('[data-new-summary=sampling]')).to_have_text('1505 ns family total (5 + 5 × 300)')

    # The build fields' `required` attributes are still in the document; the family request must not be held by
    # them, so the seed the create route requires is cleared and the family still posts.
    page.evaluate("() => { const input = document.querySelector('[name=pdc_seed]'); if (input) input.value = ''; }")
    page.locator('#start-run').click()
    expect(page.locator('#notice')).to_contain_text('Queued 5 replica runs')

    assert posted == [{'seed': 'seedbbbbbbbb', 'count': 5, 'ns': 300}], posted
    assert root_posted == [], 'a family request must not post the build payload'
    assert errors == [], errors


def test_a_refused_family_keeps_the_mode_and_the_chosen_seed(dashboard, live_page):
    page, errors = live_page
    posted = []
    capture_replicas_post(page, posted, status=409, error='the seed is not a completed seed run')
    open_panel(page, live_page.base_url)

    choose_mode(page, 'Replicas from a seed')
    page.locator('.new-pdc-seed-pick').select_option('seedbbbbbbbb')
    page.locator('#start-run').click()

    expect(page.locator('#notice')).to_contain_text('not a completed seed run')
    expect(page.locator('.new-pdc-mode input[value=replicas]')).to_be_checked()
    expect(page.locator('[data-protocol-block=replicas]')).to_be_visible()
    expect(page.locator('.new-pdc-seed-pick')).to_have_value('seedbbbbbbbb')
    assert posted == [{'seed': 'seedbbbbbbbb', 'count': 5, 'ns': 300}], posted
    assert errors == [], errors
