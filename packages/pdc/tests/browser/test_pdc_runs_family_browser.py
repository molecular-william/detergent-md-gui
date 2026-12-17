"""The Runs table folds a seed's replicas into one summary row, with the engine's own replica rows beneath it.

The rows are the engine's: this module plants real jobs in the store, opens the Runs panel, and reads the summary row
`runs-pdc.js` adds after each render. The summary row is the default view; Show replicas reveals the same per-run
rows, with their Clone/Rename/Delete/Restart actions untouched.
"""
from playwright.sync_api import expect

from tests.harness import browser

SEED = 'DDM_0000000000001'
REPLICAS = [f'{SEED}-r{index}' for index in (1, 2, 3)]
SINGLE = 'OG_0000000000002'
RUNS = '/protein-detergent/runs'


def plant(dashboard):
    """A seed, three replicas and one ordinary run, as the coordinator's rows would name them."""
    for offset, job_id in enumerate([SEED, *REPLICAS, SINGLE]):
        browser.seed_pdc_run(dashboard, job_id, created=f'2026-12-{10 - offset:02d}T10:00:00+00:00')
    database = dashboard.coordinator.database()
    database.update(SEED, label='DDM seed', protocol_role='seed', detergent='DDM')
    for index, job_id in enumerate(REPLICAS, 1):
        database.update(job_id, label=f'DDM seed r{index}', protocol_role='replica', seed_run_id=SEED,
                        replica_index=index, replica_ns=300, detergent='DDM')
    database.update(SINGLE, label='a single run', detergent='OG')


def test_a_seeds_replicas_are_one_summary_row_and_unfold_on_request(dashboard, live_page):
    plant(dashboard)
    page, errors = live_page
    page.goto(f'{live_page.base_url}{RUNS}')

    group = page.locator('#jobs > tbody.job-family')
    expect(group).to_have_count(1, timeout=30000)
    expect(group).to_contain_text('DDM seed · replicas')
    expect(group).to_contain_text('3 replicas · 900 ns planned')
    expect(group.locator('tr.run-row')).to_have_count(1)

    links = group.locator('.job-family-members a')
    expect(links).to_have_count(3)
    assert [links.nth(index).inner_text() for index in range(3)] == ['r1', 'r2', 'r3']
    assert links.nth(0).get_attribute('href').endswith(f'run-view?run={REPLICAS[0]}')

    # The summary is the default: the engine's replica rows exist but are folded away.
    for job_id in REPLICAS:
        expect(page.locator(f'#jobs > tbody.job[data-id="{job_id}"]')).to_be_hidden()
    expect(page.locator(f'#jobs > tbody.job[data-id="{SEED}"]')).to_be_visible()
    expect(page.locator(f'#jobs > tbody.job[data-id="{SINGLE}"]')).to_be_visible()

    group.get_by_role('button', name='Show replicas').click()
    for job_id in REPLICAS:
        expect(page.locator(f'#jobs > tbody.job[data-id="{job_id}"]')).to_be_visible()

    group.get_by_role('button', name='Hide replicas').click()
    for job_id in REPLICAS:
        expect(page.locator(f'#jobs > tbody.job[data-id="{job_id}"]')).to_be_hidden()

    # The narrow view draws the family summary as a labelled card too: its replica links and toggle stay reachable.
    page.set_viewport_size({'width': 1000, 'height': 900})
    expect(group).to_be_visible()
    expect(group.locator('.job-family-members a')).to_have_count(3)
    method_label = group.locator('.job-method').evaluate("el => getComputedStyle(el, '::before').content")
    assert method_label == '"Method"', method_label
    browser.assert_no_horizontal_scroll(page)
    assert page.locator('.run-table-scroll').evaluate('el => el.scrollWidth <= el.clientWidth + 1')
    group.get_by_role('button', name='Show replicas').click()
    for job_id in REPLICAS:
        expect(page.locator(f'#jobs > tbody.job[data-id="{job_id}"]')).to_be_visible()

    assert errors == [], errors


def test_a_family_with_one_replica_keeps_its_own_row(dashboard, live_page):
    """Nothing to fold: one replica is shown as the engine's row, not as a family summary."""
    browser.seed_pdc_run(dashboard, SEED, created='2026-12-10T10:00:00+00:00')
    browser.seed_pdc_run(dashboard, f'{SEED}-r1', created='2026-12-09T10:00:00+00:00')
    database = dashboard.coordinator.database()
    database.update(SEED, label='DDM seed', protocol_role='seed', detergent='DDM')
    database.update(f'{SEED}-r1', label='DDM seed r1', protocol_role='replica', seed_run_id=SEED,
                    replica_index=1, replica_ns=300, detergent='DDM')

    page, errors = live_page
    page.goto(f'{live_page.base_url}{RUNS}')
    expect(page.locator(f'#jobs > tbody.job[data-id="{SEED}-r1"]')).to_be_visible(timeout=30000)
    expect(page.locator('#jobs > tbody.job-family')).to_have_count(0)
    assert errors == [], errors
