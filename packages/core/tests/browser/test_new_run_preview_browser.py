"""The validation New run panel's shared shell and live 3D preview.

The preview is the server's own answer: AA positions recentred in the cell the form would build, or the CG revision's
stored mapped frame and cell. These tests read what the browser asks for and draws, not a second copy of that geometry.
"""
import shutil

from playwright.sync_api import expect

from tests.harness import browser
from tests.harness.support import PROJECT_ROOT

SOURCE = PROJECT_ROOT / 'workspace/dashboard'
CANDIDATE = 'mapping_candidate_3047c8c6fe2f453bb8328a0578e0268f.json'
RECORD = 'DDM_CG_20261021'


def seed_ddm_record(dashboard):
    """Copy the stored DDM model into this test's workspace: no test may read the developer's store."""
    target = dashboard.paths.workspace
    (target / 'mapping_drafts').mkdir(parents=True, exist_ok=True)
    shutil.copy2(SOURCE / 'mapping_drafts' / CANDIDATE, target / 'mapping_drafts' / CANDIDATE)
    records = target / 'parameterizations/records'
    records.mkdir(parents=True, exist_ok=True)
    shutil.copy2(SOURCE / 'parameterizations/records' / (RECORD + '.json'), records / (RECORD + '.json'))
    shutil.copytree(SOURCE / 'parameterizations/records' / (RECORD + '.revisions'),
                    records / (RECORD + '.revisions'), dirs_exist_ok=True)


def open_panel(page, base_url):
    def ready(page):
        expect(page.locator('#new')).to_have_attribute('aria-busy', 'false', timeout=30000)
    return browser.open_panel(page, base_url, '/detergent-validation/new-run', ready=ready)


def quiet_readiness(page):
    page.route('**/api/readiness?*', lambda route: route.fulfill(json={'ready': True, 'checks': [], 'blockers': []}))


def test_the_shared_shell_has_four_left_cards_and_a_preview_then_review_rail(dashboard, live_page):
    page, errors = live_page
    quiet_readiness(page)
    open_panel(page, live_page.base_url)

    left = page.locator('.new-run-inputs > .card')
    assert left.count() == 4
    classes = left.evaluate_all("cards => cards.map(card => card.className)")
    assert [name.split()[1] for name in classes] == ['new-run-what', 'new-run-system', 'new-run-box', 'new-run-stage'], classes
    right = page.locator('.new-run-settings > .card')
    assert right.count() == 2
    assert 'run-preview' in right.first.get_attribute('class')
    assert 'run-review' in right.nth(1).get_attribute('class')
    tops = right.evaluate_all("cards => cards.map(card => card.getBoundingClientRect().top)")
    assert tops[0] < tops[1], tops
    expect(right.first).to_contain_text('What these inputs would build')
    expect(page.locator('.new-run-system')).to_contain_text('System')
    expect(page.locator('.new-run-box')).to_contain_text('Box')
    expect(page.locator('.new-run-stage')).to_contain_text('Run and stages')
    assert errors == [], errors


def test_the_aa_preview_draws_the_molecule_and_holds_queue_when_the_cutoffs_do_not_fit(dashboard, live_page):
    page, errors = live_page
    quiet_readiness(page)
    open_panel(page, live_page.base_url)
    browser.choose_run_type(page, 'aa_only')

    expect(page.locator('[name=box_nm]')).to_be_visible()
    expect(page.locator('[name=box_nm]')).to_have_value('2.5', timeout=30000)
    page.locator('[name=box_nm]').fill('2.4')
    expect(page.locator('.run-preview-warning')).to_be_visible(timeout=30000)
    expect(page.locator('.run-preview-warning')).to_contain_text('cannot hold a 1.2 nm cut-off')
    # The preview, not readiness, is holding the button: readiness is answered ready by the fixture.
    expect(page.locator('#start-run')).to_be_disabled()
    expect(page.locator('#review-status')).to_have_text('Action required')

    page.locator('[name=box_nm]').fill('4.0')
    expect(page.locator('.run-preview-warning')).to_be_hidden(timeout=30000)
    expect(page.locator('#start-run')).to_be_enabled(timeout=30000)
    expect(page.locator('#review-status')).to_have_text('Inputs ready')
    expect(page.locator('.run-preview-fact')).to_contain_text('DDM · 81 atoms')
    expect(page.locator('.run-preview-box')).to_contain_text('box d = 4 nm')
    expect(page.locator('.run-preview-viewer canvas')).to_have_count(1, timeout=30000)
    assert errors == [], errors


def test_the_cg_preview_is_the_stored_frame_and_the_box_fields_are_read_only(dashboard, live_page):
    seed_ddm_record(dashboard)
    page, errors = live_page
    quiet_readiness(page)
    open_panel(page, live_page.base_url)
    page.wait_for_function("() => document.querySelectorAll('#run-parameterization option').length > 1", timeout=30000)

    # The default CG model is the copied revision's current one, and its stored frame is what the preview draws.
    expect(page.locator('.run-preview-fact')).to_contain_text('11 CG beads', timeout=30000)
    expect(page.locator('.run-preview-fact')).to_contain_text('rhombic dodecahedron')
    expect(page.locator('.run-preview-box')).to_contain_text('d = 3.96 nm')
    expect(page.locator('.run-preview-viewer canvas')).to_have_count(1, timeout=30000)
    expect(page.locator('.new-run-box .box-readonly')).to_be_visible()
    expect(page.locator('.new-run-box .box-readonly')).to_contain_text('d 3.96 nm rhombic dodecahedron')
    expect(page.locator('label:has([name=box_nm])')).to_be_hidden()

    browser.choose_run_type(page, 'aa_only')
    expect(page.locator('label:has([name=box_nm])')).to_be_visible()
    expect(page.locator('.new-run-box .box-readonly')).to_be_hidden()
    expect(page.locator('.run-preview-fact')).to_contain_text('81 atoms', timeout=30000)
    assert errors == [], errors
