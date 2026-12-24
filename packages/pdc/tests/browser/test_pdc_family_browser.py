"""The Run view's replica-family card: the seed's table, its Compute button, and the published convergence record.

The panel is the seed's only -- a replica or a single run has no family -- so the first case is the seed's card over
the family route, the second is the button posting the engine's generic analysis queue route, and the third is the
published record's summary, figure and caveat. The family route is stubbed with the shape `GET
/api/pdc/seeds/<id>/family` answers; the run row is a real one the dashboard wrote into its own store.
"""
import re

from playwright.sync_api import expect

from tests.harness import browser

JOB = '0000000000ae'
RUN_VIEW = f'/protein-detergent/run-view?run={JOB}'

FAMILY = {
    'seed': {'id': JOB, 'label': 'DDM seed 10ns', 'status': 'completed', 'seed_ns': 10,
             'molecule_id': 'DDM', 'protein': 'molecules/1qj8/1qj8.pdb',
             'template': 'molecules/Swiss-Param/DDM/micelle_template.json', 'replica_count': 2},
    'replicas': [
        {'id': 'replica00001', 'label': 'DDM seed 10ns r1', 'status': 'completed', 'replica_index': 1,
         'replica_count': 2, 'replica_seed': 101, 'replica_ns': 300,
         'structure': {'published': True, 'attempt': '0001-20260101', 'status': 'published', 'error': None}},
        {'id': 'replica00002', 'label': 'DDM seed 10ns r2', 'status': 'completed', 'replica_index': 2,
         'replica_count': 2, 'replica_seed': 102, 'replica_ns': 300,
         'structure': {'published': True, 'attempt': '0001-20260101', 'status': 'published', 'error': None}},
    ],
    'convergence': {
        'published': False, 'status': None, 'attempt': None, 'published_at': None, 'ready': True,
        'reason': 'every replica is completed and has published a structure record; '
                  'the convergence analysis has not run yet',
        'replicas': [], 'observables': [], 'rdf_peaks': [], 'figures': [], 'method': None, 'caveats': [],
        'window_fraction': None, 'scientifically_validated': False,
    },
}

PUBLISHED = {
    **FAMILY,
    'convergence': {
        'published': True, 'status': 'completed', 'attempt': '0002-20260102', 'ready': True,
        'published_at': '2026-12-07T13:00:00+00:00',
        'reason': None,
        'replicas': [{'id': 'replica00001', 'label': 'DDM seed 10ns r1', 'index': 1, 'count': 2,
                      'velocity_seed': 101, 'ns': 300}],
        'observables': [
            {'key': 'rg_nm', 'label': 'Radius of gyration', 'unit': 'nm',
             'last_window': {'ensemble': {'mean': 2.51, 'sem': 0.02, 'count': 2}},
             'whole_leg': {'mean': 2.4, 'sem': 0.05, 'count': 2}},
            {'key': 'contact_protein_head', 'label': 'Protein–head contacts', 'unit': 'molecules',
             'last_window': {'ensemble': {'mean': 27.2, 'sem': 0.4, 'count': 2}}},
        ],
        'rdf_peaks': [
            {'key': 'rdf_protein_head', 'first': 'protein', 'second': 'head',
             'label': 'receptor COM→head COM',
             'peak_nm': {'ensemble': {'mean': 1.8, 'sem': 0.02, 'count': 2}},
             'peak_g': {'ensemble': {'mean': 24.8, 'sem': 1.2, 'count': 2}}},
        ],
        'figures': [{'name': 'pdc-convergence.png',
                     'path': 'analyses/pdc-convergence/0002-20260102/output/abc123/pdc-convergence.png'}],
        'method': 'the replicas read from the records they published',
        'caveats': ['It reports the numbers and does not declare convergence: no tolerance or pass/fail verdict is '
                    'applied.', 'The SEM is across replicas.'],
        'window_fraction': 0.1, 'scientifically_validated': False,
    },
}


def seed_run(dashboard, *, role='seed'):
    """A completed pdc run the family route can answer for."""
    browser.seed_pdc_run(dashboard, JOB, created='2026-12-07T09:00:00+00:00')
    dashboard.coordinator.database().update(
        JOB, protocol_role=role, settings={'seed_ns': 10},
        protein='molecules/1qj8/1qj8.pdb', template='molecules/Swiss-Param/DDM/micelle_template.json')


def serve_family(page, payload=FAMILY):
    page.route(re.compile(rf'/api/pdc/seeds/{JOB}/family$'), lambda route: route.fulfill(json=payload))
    # The whole-trajectory card is the other pdc card under the same container; an empty answer keeps this test on
    # the family card's own behaviour.
    page.route(re.compile(rf'/api/pdc/{JOB}/whole-trajectory$'), lambda route: route.fulfill(json={}))


def test_the_seed_run_view_shows_the_family_and_its_button(dashboard, live_page):
    seed_run(dashboard)
    page, errors = live_page
    serve_family(page)
    page.goto(f'{live_page.base_url}{RUN_VIEW}', wait_until='load')

    card = page.locator('.pdc-family')
    expect(card).to_be_visible(timeout=30000)
    expect(card.locator('.summary-meta')).to_have_text('2 replicas · 600 ns planned')
    expect(card.locator('.pdc-family-role')).to_contain_text('The seed is the starting state')
    rows = card.locator('.pdc-family-table tbody tr')
    expect(rows).to_have_count(2)
    expect(rows.nth(0).locator('a')).to_have_attribute('href', re.compile(r'\?run=replica00001$'))
    expect(rows.nth(0)).to_contain_text('101')
    expect(rows.nth(0)).to_contain_text('300 ns')
    expect(rows.nth(0)).to_contain_text('published · 0001-20260101')
    button = card.locator('.pdc-family-compute')
    expect(button).to_have_text('Compute convergence')
    expect(button).to_be_enabled()
    assert errors == [], errors


def test_the_compute_button_posts_the_convergence_kind(dashboard, live_page):
    seed_run(dashboard)
    page, errors = live_page
    serve_family(page)
    posted = []
    page.route(re.compile(rf'/api/jobs/{JOB}/pdc-convergence'),
               lambda route: (posted.append((route.request.method, route.request.url,
                                             route.request.post_data_json)),
                              route.fulfill(status=202, json={'id': 'analysis1', 'status': 'queued'}))[-1])
    page.goto(f'{live_page.base_url}{RUN_VIEW}', wait_until='load')

    card = page.locator('.pdc-family')
    expect(card).to_be_visible(timeout=30000)
    with page.expect_request(re.compile(rf'/api/jobs/{JOB}/pdc-convergence')):
        card.locator('.pdc-family-compute').click()

    assert posted, 'the button did not post to the analysis queue route'
    method, url, body = posted[-1]
    assert method == 'POST'
    assert url.endswith(f'/api/jobs/{JOB}/pdc-convergence')
    assert body == {}
    assert errors == [], errors


def test_a_published_convergence_record_draws_its_summary_figure_and_caveat(dashboard, live_page):
    seed_run(dashboard)
    page, errors = live_page
    serve_family(page, PUBLISHED)
    page.goto(f'{live_page.base_url}{RUN_VIEW}', wait_until='load')

    card = page.locator('.pdc-family')
    expect(card).to_be_visible(timeout=30000)
    expect(card.locator('.pdc-family-compute')).to_have_text('Recompute convergence')
    expect(card).to_contain_text('Ensemble · last window')
    expect(card.locator('.pdc-family-convergence')).to_contain_text('Radius of gyration (nm)')
    expect(card.locator('.pdc-family-convergence')).to_contain_text('2.51 ± 0.02')
    expect(card.locator('.pdc-family-convergence')).to_contain_text('Protein–head contacts (molecules)')
    expect(card.locator('.pdc-family-convergence')).to_contain_text('receptor COM→head COM · peak r (nm)')
    image = card.locator('.pdc-family-figure img')
    expect(image).to_have_attribute('src', re.compile(
        r'/api/jobs/0000000000ae/artifacts/analyses/pdc-convergence/0002-20260102/output/abc123/'
        r'pdc-convergence.png'))
    expect(card.locator('.pdc-family-caveat')).to_contain_text('does not declare convergence')
    assert errors == [], errors


def test_a_single_run_has_no_family_card(dashboard, live_page):
    seed_run(dashboard, role='single')
    page, errors = live_page
    serve_family(page)
    page.goto(f'{live_page.base_url}{RUN_VIEW}', wait_until='load')

    expect(page.locator('.whole-trajectory')).to_be_visible(timeout=30000)
    expect(page.locator('.pdc-family')).to_have_count(0)
    assert errors == [], errors
