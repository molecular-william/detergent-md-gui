"""Browser acceptance test. Requires installed Playwright + Chromium."""
from playwright.sync_api import expect

from tests.harness import browser


def test_tab_switch_preserves_form_edits(dashboard, live_page):
    job = {'id': '123456abcdef', 'detergent': 'DDM', 'method': 'fast_forward', 'status': 'failed', 'stage': 'AA reference', 'created': dashboard.coordinator.now(), 'error': 'Missing mapping'}
    dashboard.coordinator.database().replace([job])
    page, errors = live_page
    page.clock.install()
    page.goto(live_page.base_url)
    expect(page.locator('.job-title')).to_contain_text('DDM')
    page.locator('.job-stage-settings > summary').first.click()
    page.get_by_role('tab', name='New run', exact=True).click()
    page.locator('[name=label]').fill('My unsent run')
    browser.choose_run_type(page, 'aa_only')
    dashboard.coordinator.database().update(job['id'], error='Updated failure explanation')
    page.get_by_role('tab', name='Runs', exact=True).click()
    expect(page.locator('.job-error')).to_have_text('Updated failure explanation')
    page.get_by_role('tab', name='New run', exact=True).click()
    expect(page.locator('[name=label]')).to_have_value('My unsent run')
    expect(page.locator('#run-form input[name=run_type][value=aa_only]')).to_be_checked()
    expect(page.locator('.job').first.locator('.job-stage-settings')).to_have_attribute('open', '')
    assert errors == []


def test_clone_and_resume_controls(dashboard, live_page):
    from dashboard import files
    jobs = [{'id': f'{i:012x}', 'label': f'Run {i}', 'detergent': 'DDM', 'method': 'fast_forward', 'profile': 'draft-smoke', 'status': 'completed', 'created': dashboard.coordinator.now(), 'settings': {'temperature_k': 310}} for i in range(22)]
    dashboard.coordinator.database().replace(jobs)
    for job in jobs:
        run = dashboard.coordinator.run_path(job); run.mkdir(parents=True)
        files.atomic_json(run/'manifest.json', {'stages': [], 'input_snapshot_sha256': {'input.txt': 'hash'}})
        (run/'result.gro').write_text('artifact')
    newest = jobs[-1]
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/run-view?run={newest["id"]}')
    # The analysis panel is not on the ledger card: the figures, the controls that queue them and the task list all
    # live in the Run view's Analysis card now. The ledger's one door is Open.
    expect(page.locator('.job-analysis')).to_have_count(0)
    expect(page.locator('#run-view-actions')).to_be_visible()
    page.locator('#run-view-actions button', has_text='Clone').click()
    expect(page.locator('#new')).to_be_visible()
    expect(page.locator('[name=temperature_k]')).to_have_value('310')
    expect(page.locator('[name=clone_of]')).to_have_value(newest['id'])
    page.get_by_role('tab', name='Run view', exact=True).click()
    expect(page.locator('#run-view-actions .resume-stage')).to_have_value('AA reference')
    assert errors == []


def test_header_meter_shows_gpus_and_cpu_cores_in_use(dashboard, live_page):
    """The header reports the coordinator's live allocation, not a local guess."""
    page, errors = live_page
    page.route('**/api/resources', lambda route: route.fulfill(json={
        'gpus': {'used': 1, 'total': 4},
        'cpu': {'used': 8, 'total': 36, 'logical_used': 16, 'logical_total': 72},
        'runs': 1,
    }))
    page.goto(live_page.base_url)
    expect(page.locator('#resource-gpus')).to_have_text('GPU 1/4')
    expect(page.locator('#resource-cpu')).to_have_text('CPU 8/36 cores')
    expect(page.locator('#resource-meter')).to_have_attribute('data-state', 'busy')
    expect(page.locator('#resource-meter')).to_have_attribute(
        'title', '1 active run · 1 of 4 GPUs in use · 8 of 36 CPU cores reserved · 16 of 72 logical CPUs')
    assert errors == []
