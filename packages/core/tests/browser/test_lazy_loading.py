"""Tab activation fetches only visible run data, and catalogues are warmed once and reused."""
import re
from urllib.parse import urlsplit

from dashboard.execution.adapters import cg
from dashboard.models import mappings
from dashboard.models.mappings import context as mapping_context
from playwright.sync_api import expect

from tests.harness.support import physical_mapping


def test_lazy_tabs_reuse_catalogues_and_preserve_form_edits(dashboard, live_page, monkeypatch):
    context = mapping_context.build_context(dashboard.paths.project_root / 'molecules', 'DDM')
    candidate = physical_mapping()
    candidate.update(molecule_id='DDM', molecule_snapshot=context['snapshot'])
    mappings.save_draft(candidate)
    monkeypatch.setattr(cg, 'parameterization_readiness', lambda *a, **k: {'ready': False, 'checks': [], 'blockers': ['Test only']})
    owner = dashboard.coordinator
    owner.database().insert({'id': '123456abcdef', 'status': 'completed', 'detergent': 'DDM'})
    run = owner.RUNS / '123456abcdef'; run.mkdir(parents=True)
    (run / 'figure.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>')
    page, errors = live_page
    urls = []
    page.on('request', lambda r: urls.append(urlsplit(r.url).path + '?' + urlsplit(r.url).query))
    page.goto(f'{live_page.base_url}/detergent-validation/runs')
    expect(page.locator('.job')).to_have_count(1)
    # The shell warms the catalogues on idle -- that is the one eager read, and it is a list, never a hidden panel's
    # run-scoped data: no figure, artifact index, analysis record or queue answer is fetched before its panel is open.
    bad = [u for u in urls if u.startswith('/api/') and ('/figures' in u or '/artifacts?' in u or '/analyses' in u)]
    assert not bad, bad
    page.evaluate("window.tabEvents=[]; document.addEventListener('dashboard:tab', event => tabEvents.push(event.detail.id))")
    # The analysis panel is gone from this card: the figures, the controls that queue them and the task list are the
    # Run view's Analysis card, so a refresh here must ask for no figure at all. That card's own request is pinned in
    # `test_run_view_analysis_browser.py`.
    expect(page.locator('.job-analysis')).to_have_count(0)
    for _ in range(2):
        page.evaluate('window.refreshJobs()')
    assert not any('/figures?' in u for u in urls), urls
    assert not any('/artifacts?' in u for u in urls)
    page.locator('#tab-new').click()
    # A mapping with no revision is offered as its draft connectivity -- the only model this bare workspace holds.
    expect(page.locator('#run-parameterization option')).to_have_count(1)
    expect(page.locator('#run-parameterization')).to_contain_text('Draft mapping connectivity')
    expect(page.locator('#run-bonded-state')).to_have_count(0)
    expect(page.locator('#review-status')).not_to_have_text('Checking readiness…')
    # The molecule-scoped catalogue is fetched once, scoped to the molecule and family the form is bound to.
    assert [u for u in urls if u.startswith('/api/mappings?view=summary&molecule_id=DDM')] == \
        ['/api/mappings?view=summary&molecule_id=DDM&molecule_family=Swiss-Param']
    page.locator('[name=label]').fill('Unsaved local edit')
    # Auto Param. is a feature panel module loaded when its tab opens; its form reuses the catalogues already read.
    page.locator('#tab-parameterization').click()
    expect(page.locator('#parameterization:not([hidden])')).to_be_visible()
    page.wait_for_function("() => document.querySelectorAll('#parameterization-molecule option').length > 0",
                           timeout=30000)
    # Returning to New run keeps what was typed, and every click switched in place.
    page.locator('#tab-new').click()
    expect(page.locator('[name=label]')).to_have_value('Unsaved local edit')
    assert page.evaluate('tabEvents') == ['new', 'parameterization', 'new']
    catalogues = [u for u in urls if u == '/api/mappings?view=summary&molecule_id=DDM&molecule_family=Swiss-Param']
    # The molecule-scoped catalogue the form asked for is not asked again when the panels change.
    assert catalogues == ['/api/mappings?view=summary&molecule_id=DDM&molecule_family=Swiss-Param'], catalogues
    assert not [u for u in urls if u.startswith('/api/bonded-states')], urls
    assert not errors, errors


def test_catalogue_prefetch_is_what_each_panel_reuses(dashboard, live_page):
    """The idle warm-up is the one eager read, and the panels that need those lists reuse it.

    Asserts the cache identity -- one request per catalogue key across New run and Auto Param. -- rather than a
    wall-clock threshold, so a slower machine does not fail it and a removed prefetch does.
    """
    context = mapping_context.build_context(dashboard.paths.project_root / 'molecules', 'DDM')
    candidate = physical_mapping()
    candidate.update(molecule_id='DDM', molecule_snapshot=context['snapshot'])
    mappings.save_draft(candidate)
    page = live_page.page
    asked = []
    page.on('request', lambda r: asked.append(urlsplit(r.url).path + '?' + urlsplit(r.url).query))
    with page.expect_request('**/api/molecules') as prefetched:
        page.goto(f'{live_page.base_url}/detergent-validation/runs')
    assert prefetched.value, 'the shell never warmed the catalogue after idling'
    page.locator('#tab-new').click()
    page.wait_for_function("() => document.querySelectorAll('#new select[name=molecule_id] option').length > 1",
                           timeout=30000)
    page.locator('#tab-parameterization').click()
    page.wait_for_function("() => document.querySelectorAll('#parameterization-molecule option').length > 0",
                           timeout=30000)
    assert asked.count('/api/molecules?') == 1, asked
    assert asked.count('/api/cg-models?view=summary') == 1, asked
    assert asked.count('/api/mappings?view=summary') == 0, asked
    assert asked.count('/api/mappings/context') == 0, asked
    assert asked.count('/api/mappings?view=summary&molecule_id=DDM') == 1, asked
    bad = [u for u in asked if u.startswith('/api/') and ('/figures' in u or '/artifacts?' in u)]
    assert not bad, bad


def test_shared_cache_rejects_stale_refill_after_invalidation(dashboard, live_page):
    dashboard.coordinator.database().replace([])
    page = live_page.page
    page.goto(f'{live_page.base_url}/detergent-validation/runs')
    result = page.evaluate("""async () => {
        const shared = await import('/static/js/shared.js');
        let release;
        const pending = shared.loadOnce('/probe', () => new Promise(resolve => { release = resolve; }));
        await Promise.resolve(); // Let the deferred loader begin.
        shared.invalidateResource('/probe');
        release('stale');
        await pending;
        let loads = 0;
        const fresh = await shared.loadOnce('/probe', async () => { loads += 1; return 'fresh'; });
        try { await shared.loadOnce('/rejected', async () => { throw new Error('failed'); }); } catch {}
        const retried = await shared.loadOnce('/rejected', async () => 'retried');
        return {fresh, loads, retried};
    }""")
    assert result == {'fresh': 'fresh', 'loads': 1, 'retried': 'retried'}


def test_readiness_debounces_changes_and_ignores_cancelled_response(dashboard, live_page):
    dashboard.coordinator.database().replace([])
    page, errors = live_page
    page.clock.install()
    # Control only readiness responses; retain real form activation and
    # the API helper's AbortSignal so late responses can be exercised.
    page.add_init_script("""(() => {
        const originalFetch = window.fetch;
        window.readinessRequests = [];
        window.fetch = (url, options) => {
            if (!String(url).startsWith('/api/readiness?')) return originalFetch(url, options);
            return new Promise(resolve => readinessRequests.push({url, signal: options.signal,
                reply: ready => resolve(new Response(JSON.stringify({ready, checks: [], blockers: ready ? [] : ['Latest check blocked']}),
                    {headers: {'Content-Type': 'application/json'}}))}));
        };
    })()""")
    page.goto(f'{live_page.base_url}/detergent-validation/new-run')
    expect(page.locator('#new')).to_have_attribute('aria-busy', 'false')
    page.clock.fast_forward(200)
    page.wait_for_function('readinessRequests.length === 1')
    # The starting-coordinate choice is a per-run question, so changing it re-asks readiness. Two changes in a row
    # are one question, and the first request is cancelled rather than answered.
    def choose_coordinates(value):
        page.evaluate("""(value) => { const select = document.querySelector('#starting-coordinates');
            select.value = value; select.dispatchEvent(new Event('change', {bubbles: true})); }""", value)

    choose_coordinates('remap')
    choose_coordinates('stored')
    page.clock.fast_forward(200)
    page.wait_for_function('readinessRequests.length === 2')
    assert page.evaluate('readinessRequests[0].signal.aborted')
    page.evaluate('readinessRequests[1].reply(false)')
    expect(page.locator('#launch-blocker')).to_have_text('Latest check blocked')
    page.evaluate('readinessRequests[0].reply(true)')
    expect(page.locator('#start-run')).to_be_disabled()
    expect(page.locator('#launch-blocker')).to_have_text('Latest check blocked')
    choose_coordinates('remap')
    page.clock.fast_forward(200)
    page.wait_for_function('readinessRequests.length === 3')
    page.locator('#tab-runs').click()
    assert page.evaluate('readinessRequests[2].signal.aborted')
    page.evaluate('readinessRequests[2].reply(true)')
    expect(page.locator('#start-run')).to_be_disabled()
    assert errors == []


def test_a_feature_panel_module_is_fetched_when_its_tab_first_opens(dashboard, live_page):
    """The extension modules are eager; the panel modules are not.

    A feature ships both: extensions that register hooks on a shared engine panel (they must run before the first
    mount), and panel modules the shell only needs when their tab opens. The pdc distribution's `new-run-pdc.js` is
    132 KB of extension and its `pdc-analysis.js` is a panel; a Runs reader must download the first and not the
    second.
    """
    page, errors = live_page
    asked = []
    page.on('request', lambda request: asked.append(urlsplit(request.url).path))
    page.goto(f'{live_page.base_url}/protein-detergent/runs')
    expect(page.locator('#jobs')).to_be_visible(timeout=30000)

    # The extension registered itself on New run -- which is why it is fetched before any panel mounts.
    assert any(path.endswith('/feature-assets/pdc/js/new-run-pdc.js') for path in asked), asked
    # The PDC analysis panel was never opened, so its module was never fetched.
    assert not [path for path in asked if path.endswith('/feature-assets/pdc/js/pdc-analysis.js')], asked

    page.locator('#tab-pdc').click()
    expect(page.locator('#pdc')).to_be_visible()
    page.wait_for_function(
        "() => document.querySelectorAll('#pdc-analysis-run option').length > 0", timeout=30000)
    panel_requests = [path for path in asked if path.endswith('/feature-assets/pdc/js/pdc-analysis.js')]
    assert len(panel_requests) == 1, panel_requests
    assert errors == []


def test_a_feature_panel_that_fails_to_import_becomes_the_pages_notice(dashboard, live_page):
    """The lazy panel import is a promise the shell catches, not a module error the page leaves unhandled.

    Boot used to await every feature panel's import, so a broken one was the template's own notice. Now the import
    happens on the first tab open, and the same failure must still land in `#notice` rather than as an unhandled
    rejection in the console.
    """
    page, errors = live_page
    page.route(re.compile(r'/feature-assets/pdc/js/pdc-analysis\.js'),
               lambda route: route.fulfill(status=500, content_type='text/plain', body='broken module'))
    page.goto(f'{live_page.base_url}/protein-detergent/runs')
    expect(page.locator('#jobs')).to_be_visible(timeout=30000)

    page.locator('#tab-pdc').click()
    notice = page.locator('#notice')
    expect(notice).to_be_visible()
    expect(notice).to_contain_text('pdc-analysis.js')
    assert errors == [], errors
