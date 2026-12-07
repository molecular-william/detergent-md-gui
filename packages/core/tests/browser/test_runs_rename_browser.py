"""The Runs panel's Rename control: a dialog that moves a run's identity and reports a refusal in place."""
from dashboard import files
from playwright.sync_api import expect


def seed(dashboard, run_id, label='A run', status='completed'):
    """A completed run the card can draw: a row, a directory and a manifest whose inputs record nothing."""
    workspace = dashboard.paths.workspace
    run = workspace / 'runs' / run_id
    (run / 'inputs').mkdir(parents=True)
    (run / 'logs').mkdir()
    files.atomic_json(run / 'inputs' / 'inputs.json', {'inputs': []})
    files.atomic_json(run / 'manifest.json',
                      {'id': run_id, 'run_type': 'cg', 'status': status, 'layout_version': 2,
                       'molecule_id': 'Fixture', 'stage_plan': [], 'stages': [], 'inputs': []})
    dashboard.coordinator.database().insert(
        {'id': run_id, 'label': label, 'detergent': 'DDM', 'method': 'gromacs', 'run_type': 'cg',
         'status': status, 'stage': 'complete', 'created': '2026-11-01T00:00:00+00:00',
         'layout_version': 2, 'analyses': []})


def test_renaming_a_run_updates_its_card_and_its_run_view_link(dashboard, live_page):
    seed(dashboard, 'old-run')
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/runs')

    card = page.locator('.job[data-id="old-run"]')
    expect(card).to_be_visible()
    card.locator('.job-rename').click()
    expect(page.locator('#rename-run-dialog')).to_be_visible()
    expect(page.locator('#rename-run-current')).to_have_text('old-run')
    expect(page.locator('#rename-run-name')).to_have_value('old-run')

    page.locator('#rename-run-name').fill('new-run')
    page.locator('#rename-run-confirm').click()

    renamed = page.locator('.job[data-id="new-run"]')
    expect(renamed).to_be_visible(timeout=15000)
    expect(renamed.locator('.job-title')).to_have_text('new-run')
    expect(page.locator('.job[data-id="old-run"]')).to_have_count(0)
    expect(page.locator('#rename-run-dialog')).to_be_hidden()
    expect(page.locator('#notice')).to_contain_text('Renamed to new-run')
    expect(renamed.locator('.job-view-run')).to_have_attribute(
        'href', '/detergent-validation/run-view?run=new-run')
    assert errors == [], errors


def test_a_refused_rename_keeps_the_dialog_open_with_the_server_sentence(dashboard, live_page):
    seed(dashboard, 'old-run')
    seed(dashboard, 'taken-run', label='The other run')
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/runs')

    page.locator('.job[data-id="old-run"] .job-rename').click()
    page.locator('#rename-run-name').fill('taken-run')
    page.locator('#rename-run-confirm').click()

    expect(page.locator('#rename-run-dialog')).to_be_visible()
    expect(page.locator('#rename-run-status')).to_contain_text('already exists or its name is retired')
    expect(page.locator('#rename-run-confirm')).to_be_enabled()
    expect(page.locator('.job[data-id="old-run"]')).to_be_visible()
    assert errors == [], errors


def test_a_rename_queued_on_a_busy_run_shows_on_the_card_and_can_be_cancelled(dashboard, live_page):
    seed(dashboard, 'old-run', status='running')
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/runs')

    card = page.locator('.job[data-id="old-run"]')
    expect(card).to_be_visible()
    card.locator('.job-rename').click()
    page.locator('#rename-run-name').fill('new-run')
    page.locator('#rename-run-confirm').click()

    expect(page.locator('#rename-run-dialog')).to_be_hidden()
    expect(page.locator('#notice')).to_contain_text('queued')
    expect(card.locator('.job-meta')).to_contain_text('rename to new-run queued')
    expect(page.locator('.job[data-id="new-run"]')).to_have_count(0)

    # Reopen: the queued name is the dialog's state, and cancelling clears only the marker.
    card.locator('.job-rename').click()
    expect(page.locator('#rename-run-pending')).to_contain_text('Queued rename to new-run')
    expect(page.locator('#rename-run-cancel-pending')).to_be_visible()
    page.locator('#rename-run-cancel-pending').click()
    expect(page.locator('#rename-run-dialog')).to_be_hidden()
    expect(page.locator('#notice')).to_contain_text('Queued rename cancelled')
    expect(card.locator('.job-meta')).not_to_contain_text('queued')

    # Queue again, then let the workspace go idle: the polled card picks up the new identity.
    card.locator('.job-rename').click()
    page.locator('#rename-run-name').fill('new-run')
    page.locator('#rename-run-confirm').click()
    expect(card.locator('.job-meta')).to_contain_text('rename to new-run queued')
    dashboard.coordinator.database().update('old-run', status='completed')
    dashboard.coordinator.apply_pending_renames()
    expect(page.locator('.job[data-id="new-run"]')).to_be_visible(timeout=15000)
    expect(page.locator('.job[data-id="old-run"]')).to_have_count(0)
    assert errors == [], errors
