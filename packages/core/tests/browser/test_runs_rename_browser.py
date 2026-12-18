"""The Run view's Rename control: a dialog that moves a run's identity and reports a refusal in place."""
import re

from dashboard import files
from playwright.sync_api import expect


def seed(dashboard, run_id, label='A run', status='completed'):
    """A completed run the panel can hold: a row, a directory and a manifest whose inputs record nothing."""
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


def open_run_view(page, base_url, run_id):
    page.goto(f'{base_url}/detergent-validation/run-view?run={run_id}')
    expect(page.locator('#run-view-actions')).to_be_visible(timeout=15000)


def rename_button(page):
    return page.locator('#run-view-actions button', has_text='Rename…')


def test_renaming_a_run_from_the_runs_list_moves_its_row_to_the_new_name(dashboard, live_page):
    seed(dashboard, 'old-run')
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/runs')
    old_row = page.locator('.job[data-id="old-run"]')
    expect(old_row).to_be_visible()

    old_row.locator('.job-rename').click()
    expect(page.locator('#rename-run-dialog')).to_be_visible()
    expect(page.locator('#rename-run-current')).to_have_text('old-run')
    expect(page.locator('#rename-run-name')).to_have_value('old-run')

    page.locator('#rename-run-name').fill('new-run')
    page.locator('#rename-run-confirm').click()

    expect(page.locator('#rename-run-dialog')).to_be_hidden()
    new_row = page.locator('.job[data-id="new-run"]')
    expect(new_row).to_be_visible(timeout=15000)
    expect(page.locator('.job[data-id="old-run"]')).to_have_count(0)
    expect(new_row.locator('.job-meta')).to_contain_text('new-run')
    assert errors == [], errors


def test_renaming_a_run_moves_the_run_view_and_its_actions_to_the_new_name(dashboard, live_page):
    seed(dashboard, 'old-run')
    page, errors = live_page
    open_run_view(page, live_page.base_url, 'old-run')

    rename_button(page).click()
    expect(page.locator('#rename-run-dialog')).to_be_visible()
    expect(page.locator('#rename-run-current')).to_have_text('old-run')
    expect(page.locator('#rename-run-name')).to_have_value('old-run')

    page.locator('#rename-run-name').fill('new-run')
    page.locator('#rename-run-confirm').click()

    expect(page).to_have_url(re.compile(r'run=new-run'), timeout=15000)
    expect(page.locator('#rename-run-dialog')).to_be_hidden()
    expect(page.locator('#run-view-actions')).to_contain_text('new-run', timeout=15000)
    assert errors == [], errors


def test_a_refused_rename_keeps_the_dialog_open_with_the_server_sentence(dashboard, live_page):
    seed(dashboard, 'old-run')
    seed(dashboard, 'taken-run', label='The other run')
    page, errors = live_page
    open_run_view(page, live_page.base_url, 'old-run')

    rename_button(page).click()
    page.locator('#rename-run-name').fill('taken-run')
    page.locator('#rename-run-confirm').click()

    expect(page.locator('#rename-run-dialog')).to_be_visible()
    expect(page.locator('#rename-run-status')).to_contain_text('already exists or its name is retired')
    expect(page.locator('#rename-run-confirm')).to_be_enabled()
    expect(page).to_have_url(re.compile(r'run=old-run'))
    expect(page.locator('#run-view-actions')).to_contain_text('A run')
    assert errors == [], errors


def test_a_rename_queued_on_a_busy_run_can_be_cancelled_from_the_dialog(dashboard, live_page):
    seed(dashboard, 'old-run', status='running')
    page, errors = live_page
    open_run_view(page, live_page.base_url, 'old-run')

    rename_button(page).click()
    page.locator('#rename-run-name').fill('new-run')
    page.locator('#rename-run-confirm').click()

    expect(page.locator('#rename-run-dialog')).to_be_hidden()
    expect(page.locator('#notice')).to_contain_text('queued')
    expect(page.locator('#run-view-actions')).to_contain_text('A run')

    # Reopen: the queued name is the dialog's state, and cancelling clears only the marker.
    rename_button(page).click()
    expect(page.locator('#rename-run-pending')).to_contain_text('Queued rename to new-run')
    expect(page.locator('#rename-run-cancel-pending')).to_be_visible()
    page.locator('#rename-run-cancel-pending').click()
    expect(page.locator('#rename-run-dialog')).to_be_hidden()
    expect(page.locator('#notice')).to_contain_text('Queued rename cancelled')

    # Queue again, then let the workspace go idle: the coordinator applies it and the link by the new name opens it.
    rename_button(page).click()
    page.locator('#rename-run-name').fill('new-run')
    page.locator('#rename-run-confirm').click()
    expect(page.locator('#notice')).to_contain_text('queued')
    dashboard.coordinator.database().update('old-run', status='completed')
    dashboard.coordinator.apply_pending_renames()
    open_run_view(page, live_page.base_url, 'new-run')
    expect(page.locator('#run-view-actions')).to_contain_text('new-run', timeout=15000)
    assert errors == [], errors
