"""Auto Param.: the automatic builder, read-only terms with the shared Fit selection, and the 4 comparison tables.

The first test goes through the real routes on the fixture workspace: it chooses OM, presses Generate, and the v0.1
builder writes the automatic mapping and its initial revision. The remaining tests answer the model routes from the
test so the Fit ticks and the refine payload (base_revision + selection) are exercised without a real fit.
"""
import copy
import json
import re

from playwright.sync_api import expect

from tests.harness import browser


def open_panel(page, base_url):
    def ready(page):
        expect(page.locator('#parameterization:not([hidden])')).to_be_visible()
        page.wait_for_function(
            "() => document.querySelectorAll('#parameterization-molecule option').length > 0", timeout=30000)
    return browser.open_panel(page, base_url, '/detergent-validation/parameterization', ready=ready)


def test_the_automatic_builder_writes_an_initial_model_and_the_panel_draws_it(dashboard, live_page):
    page, errors = live_page
    open_panel(page, live_page.base_url)
    expect(page.locator('#parameterization h2')).to_have_text('Auto Param.')
    expect(page.locator('#parameterization-delete-parameterization')).to_have_count(0)
    expect(page.locator('#parameterization-delete-mapping')).to_have_count(0)
    page.locator('#parameterization-molecule').select_option('OM')
    page.wait_for_function(
        "() => document.querySelector('#parameterization-model')?.value === '__auto__'", timeout=30000)
    page.locator('#parameterization-generate').click()
    expect(page.locator('#parameterization-status')).to_contain_text(
        'Initial parameterization written', timeout=60000)
    page.wait_for_function(
        "() => document.querySelectorAll('#parameterization-initial-terms tbody tr[data-term-id]').length > 0",
        timeout=30000)
    expect(page.locator('#parameterization-term-tables .parameterization-term-box')).to_have_count(4)
    expect(page.locator('#parameterization-beads tbody tr')).to_have_count(10)
    expect(page.locator('#parameterization-initial-terms .parameterization-badge').first).to_be_visible()
    page.wait_for_function(
        "() => document.querySelector('#parameterization-plot')?.classList.contains('js-plotly-plot')",
        timeout=30000)
    page.wait_for_function(
        "() => document.querySelector('#parameterization-overlay')?.overlayStage?.compList?.length >= 2",
        timeout=60000)

    # Every term kind carries a Fit box; constraints are fit by Fast-Forward (the default engine).
    expect(page.locator('#parameterization-initial-terms input.fit-checkbox').first).to_be_visible()
    expect(page.locator('#parameterization-initial-terms tr[data-kind="constraints"] input.fit-checkbox').first).to_be_visible()
    expect(page.locator('#parameterization-initial-terms tr[data-kind="constraints"] input.fit-checkbox').first).to_be_checked()
    assert page.locator('#parameterization-initial-terms tr[data-kind="constraints"] .parameterization-badge.parameterization-lock').count() == 0
    expect(page.locator('#parameterization-fit-count')).not_to_have_text('—')
    expect(page.locator('#parameterization-fit-kinds')).to_contain_text('bonds')
    expect(page.locator('#parameterization-fit-kinds')).to_contain_text('of 6 constraints')
    expect(page.locator('#parameterization-initial-terms tbody tr td:first-child').first).to_contain_text('(')
    expect(page.locator('#parameterization-initial-terms tbody tr td:first-child').first).to_contain_text('S1A')
    expect(page.locator('#parameterization-initial-terms tbody tr td:first-child').first).not_to_contain_text('B01')
    expect(page.locator('#parameterization-beads tbody tr td:first-child').first).not_to_contain_text('B01')
    published = page.locator('#parameterization-initial-terms .parameterization-badge.parameterization-pub').first
    assert 'references/' in (published.get_attribute('title') or '')

    page.locator('#parameterization-initial-section details summary').click()
    page.locator('#parameterization-beads tbody tr[data-bead="B01"]').click()
    expect(page.locator('#parameterization-initial-terms tr.parameterization-lit').first).to_be_visible()

    page.locator('#parameterization .parameterization-filter[data-filter="changed"]').click()
    expect(page.locator('#parameterization-term-meta')).to_contain_text('0 of')
    page.locator('#parameterization .parameterization-filter[data-filter="all"]').click()
    expect(page.locator('#parameterization-term-meta')).to_contain_text('rows shown')

    expect(page.locator('#parameterization-variant-initial')).to_contain_text('Revision 1')
    expect(page.locator('#parameterization-current-initial')).to_be_disabled()
    assert errors == []


def test_the_parametrization_family_narrows_the_molecule_choices(dashboard, live_page):
    """The family select chooses which family's molecules Auto Param. offers."""
    page, errors = live_page
    open_panel(page, live_page.base_url)

    families = page.evaluate(
        "() => Array.from(document.querySelectorAll('#parameterization-family option')).map(o => o.value)")
    assert {'CGenFF', 'Swiss-Param', 'LigParGen'} <= set(families), families
    expected = page.evaluate("""async () => {
      const body = await (await fetch('/api/molecules')).json();
      return body.molecules.filter(m => m.kind !== 'cg' && m.family === 'CGenFF').map(m => m.id).sort();
    }""")
    assert expected, 'the repository carries CGenFF molecules'
    page.locator('#parameterization-family').select_option('CGenFF')
    page.wait_for_function(
        "expected => JSON.stringify(Array.from(document.querySelectorAll('#parameterization-molecule option'))"
        "  .map(o => o.value).sort()) === JSON.stringify(expected)", arg=expected, timeout=30000)
    page.locator('#parameterization-family').select_option('LigParGen')
    page.wait_for_function(
        "() => document.querySelectorAll('#parameterization-molecule option').length === 0", timeout=30000)
    assert errors == [], errors


def _terms():
    return {
        'constraints': [{'id': 'constraints:1', 'kind': 'constraints', 'beads': ['B01', 'B02'],
                         'function': '1', 'parameters': ['0.360'], 'source': 'mapping'}],
        'bonds': [
            {'id': 'bonds:1', 'kind': 'bonds', 'beads': ['B02', 'B05'], 'function': '1',
             'parameters': ['0.357', '11250'], 'source': 'published',
             'references': [{'path': 'references/test.itp', 'line': 7}]},
            {'id': 'bonds:2', 'kind': 'bonds', 'beads': ['B09', 'B10'], 'function': '1',
             'parameters': ['0.500', '2800'], 'source': 'published'},
        ],
        'angles': [{'id': 'angles:1', 'kind': 'angles', 'beads': ['B01', 'B02', 'B05'], 'function': '1',
                    'parameters': ['150', '335'], 'source': 'published'}],
        'dihedrals': [{'id': 'dihedrals:1', 'kind': 'dihedrals', 'beads': ['B01', 'B02', 'B05', 'B06'],
                       'function': '1', 'parameters': ['25', '28', '1'], 'source': 'published'}],
    }


def model_payload():
    terms = _terms()
    initial = [term for group in terms.values() for term in group]
    refined = copy.deepcopy(initial)
    for term in refined:
        if term['kind'] == 'bonds' and term['beads'] == ['B02', 'B05']:
            term['parameters'] = ['0.305', '1727']
            term['source'] = 'ff_inter'
        if term['kind'] == 'angles':
            term['parameters'] = ['166', '150']
            term['source'] = 'ff_inter'
    refined = [term for term in refined if term['kind'] != 'dihedrals']
    mapping = {
        'file': 'mapping_candidate_test.json', 'name': 'OM test model', 'molecule_id': 'OM',
        'molecule_snapshot': {'molecule_id': 'OM', 'family': 'Swiss-Param'},
        'parameterization_name': 'om-test-model', 'mapping_hash': 'a' * 64,
        'beads': [
            {'name': 'B01', 'type': 'SP1r', 'size': 'S', 'atoms': [1, 2]},
            {'name': 'B02', 'type': 'SP1r', 'size': 'S', 'atoms': [3, 4]},
            {'name': 'B05', 'type': 'SN6', 'size': 'S', 'atoms': [5, 6]},
            {'name': 'B09', 'type': 'C1', 'size': 'R', 'atoms': [7, 8, 9, 10]},
            {'name': 'B10', 'type': 'C1', 'size': 'R', 'atoms': [11, 12, 13, 14]},
        ],
        'rings': [], 'connections': [['B01', 'B02'], ['B02', 'B05'], ['B09', 'B10']],
    }
    return {
        'file': mapping['file'], 'mapping': mapping,
        'record': {
            'name': 'om-test-model', 'current': {'revision': 1, 'engine': 'initial'},
            'revisions': [
                {'revision': 1, 'engine': 'initial', 'engine_label': 'Automatic initial parameterization (builder v0.1)',
                 'created_at': '2026-12-14T10:00:00+00:00', 'is_initial': True, 'is_fit': False,
                 'terms': initial, 'aa_reference': None},
                {'revision': 2, 'engine': 'fast-forward', 'engine_label': 'Fast-Forward fit (ff_inter)',
                 'created_at': '2026-12-14T10:05:00+00:00', 'is_initial': False, 'is_fit': True,
                 'base_revision': 1,
                 'selection': [{'kind': 'bonds', 'beads': ['B02', 'B05']},
                               {'kind': 'angles', 'beads': ['B01', 'B02', 'B05']}],
                 'terms': refined, 'aa_reference': {'run_id': 'OM-AA-test'}},
            ],
        },
        'recipe': {'family': 'Maltoside', 'rings': 2, 'tail_length': 8, 'tail_groups': [4, 4],
                   'tail_rule': '4 + 4', 'chains': 1},
        'builder_version': '0.1',
    }


def install_model_stubs(page, payload=None, *, captured=None, fit_response=None):
    payload = payload if payload is not None else model_payload()
    captured = captured if captured is not None else {}

    def models(route):
        route.fulfill(json={'models': [{'file': 'mapping_candidate_test.json', 'name': 'OM test model',
                                        'molecule_id': 'OM', 'parameterization_name': 'om-test-model',
                                        'current': {'revision': 1, 'engine': 'initial'},
                                        'revision_count': 2}]})

    def context(route):
        route.fulfill(status=404, json={'error': 'no molecule in this stubbed fixture'})

    def fit(route):
        captured['fit'] = json.loads(route.request.post_data or '{}')
        route.fulfill(status=201, json=fit_response or {'id': 'job-1', 'status': 'completed'})

    def patch(route):
        captured['patch'] = json.loads(route.request.post_data or '{}')
        route.fulfill(json={'name': 'om-test-model', 'revision': 2, 'current': {'revision': 2}, 'revisions': []})

    def parameterization_action(route):
        if route.request.method == 'DELETE':
            captured['delete_parameterization'] = json.loads(route.request.post_data or '{}')
            captured['delete_parameterization_path'] = route.request.url.split('/api', 1)[1]
            payload['record']['revisions'] = []
            payload['record']['current'] = None
            route.fulfill(json={'name': 'om-test-model', 'deleted': True, 'revisions': [1, 2],
                                'jobs': ['job-1'], 'work': [], 'distributions': None})
            return
        patch(route)

    def delete_mapping(route):
        captured['delete_mapping'] = route.request.method + ' ' + route.request.url.split('/api', 1)[1]
        route.fulfill(json={'deleted': 'mapping_candidate_test.json', 'mapping_sha256': 'c' * 64,
                            'parameterization': {'revisions': [], 'retained_by': []}})

    page.route(re.compile(r'/api/molecules$'), lambda route: route.fulfill(json={'molecules': [
        {'id': 'OM', 'name': 'OM', 'kind': 'aa'}]}))
    page.route(re.compile(r'/api/parameterization/models$'), models)
    page.route(re.compile(r'/api/parameterization/model/'), lambda route: route.fulfill(json=payload))
    page.route(re.compile(r'/api/mappings/context'), context)
    page.route(re.compile(r'/api/mappings/overlay3d'), context)
    page.route(re.compile(r'/api/mappings/drafts/'), delete_mapping)
    page.route(re.compile(r'/api/bonded-parameterizations/engines$'), lambda route: route.fulfill(
        json={'engines': [
            {'value': 'fast-forward', 'label': 'Fast-Forward fit (ff_inter)', 'needs_reference': True},
            {'value': 'bartender', 'label': 'BARTENDER fit (-refit -owntraj)', 'needs_reference': True},
        ]}))
    page.route(re.compile(r'/api/references'), lambda route: route.fulfill(
        json={'references': [{'id': 'OM-AA-test', 'label': 'OM AA'}]}))
    def reference(route):
        captured['reference'] = json.loads(route.request.post_data or '{}')
        route.fulfill(status=201, json={'id': 'ref-job-1', 'status': 'completed',
                                        'operation': 'reference-measurement'})

    page.route(re.compile(r'/api/bonded-parameterizations/jobs'), lambda route: route.fulfill(json={'jobs': []}))
    page.route(re.compile(r'/api/bonded-parameterizations/reference$'), reference)
    page.route(re.compile(r'/api/bonded-parameterizations$'), fit)
    page.route(re.compile(r'/api/bonded-parameterizations/om-test-model$'), parameterization_action)
    return captured


def test_the_4_tables_filter_changed_terms_and_make_refined_current(dashboard, live_page):
    page, errors = live_page
    captured = install_model_stubs(page)

    open_panel(page, live_page.base_url)
    page.wait_for_function(
        "() => document.querySelector('#parameterization-model')?.value === 'mapping_candidate_test.json'",
        timeout=30000)
    expect(page.locator('#parameterization-model option[value="__auto__"]')).to_have_count(1)
    expect(page.locator('#parameterization-model option[value="__auto__"]')).to_contain_text('New automatic mapping')
    page.wait_for_function(
        "() => document.querySelectorAll('#parameterization-term-tables tbody tr').length > 0", timeout=30000)
    expect(page.locator('#parameterization-term-tables .parameterization-term-box')).to_have_count(4)
    expect(page.locator('#parameterization-term-tables tbody tr td:first-child').first).to_contain_text('(')
    expect(page.locator('#parameterization-term-tables .parameterization-badge.parameterization-pub').first).to_have_attribute(
        'title', re.compile(r'references/test\.itp:7'))
    expect(page.locator('#parameterization-variant-refined')).to_contain_text('Revision 2')
    expect(page.locator('#parameterization-variant-refined')).to_contain_text('refined from the initial variant')

    page.locator('#parameterization .parameterization-filter[data-filter="changed"]').click()
    expect(page.locator('#parameterization-term-meta')).to_contain_text('3 of 5 rows shown')
    visible = page.evaluate(
        "() => [...document.querySelectorAll('#parameterization-term-tables tbody tr')].filter(r => !r.hidden).length")
    assert visible == 3, visible
    page.locator('#parameterization .parameterization-filter[data-filter="all"]').click()
    expect(page.locator('#parameterization-term-meta')).to_contain_text('5 of 5 rows shown')

    expect(page.locator('#parameterization-record')).to_contain_text('Base revision')
    expect(page.locator('#parameterization-record')).to_contain_text('revision 1')
    expect(page.locator('#parameterization-record')).to_contain_text('Fit selection')
    expect(page.locator('#parameterization-record')).to_contain_text('OM-AA-test')

    page.locator('#parameterization-current-refined').click()
    expect(page.locator('#parameterization-adopt-status')).to_contain_text(
        'Revision 2 is now current', timeout=30000)
    assert captured.get('patch') == {'confirm': True, 'current': 2}, captured
    assert errors == []


def test_fit_ticks_drive_the_refine_selection_and_engine_change_keeps_it(dashboard, live_page):
    page, errors = live_page
    captured = install_model_stubs(page)

    open_panel(page, live_page.base_url)
    page.wait_for_function(
        "() => document.querySelectorAll('#parameterization-initial-terms tbody tr[data-term-id]').length > 0",
        timeout=30000)
    # 5 rows: 1 constraint (Fast-Forward-fit), 2 bonds, 1 angle and 1 dihedral -> all 5 ticked.
    expect(page.locator('#parameterization-fit-count')).to_have_text('5 of 5')
    expect(page.locator('#parameterization-fit-kinds')).to_contain_text('1 of 1 constraint')
    expect(page.locator('#parameterization-fit-kinds')).to_contain_text('2 of 2 bonds')
    expect(page.locator('#parameterization-fit-kinds')).to_contain_text('1 of 1 angle')
    expect(page.locator('#parameterization-fit-kinds')).to_contain_text('1 of 1 dihedral')

    tail = page.locator('#parameterization-initial-terms tr[data-term-id="bonds:2"] input.fit-checkbox')
    tail.uncheck()
    expect(page.locator('#parameterization-fit-count')).to_have_text('4 of 5')
    expect(page.locator('#parameterization-fit-kinds')).to_contain_text('1 of 2 bonds')

    # Changing the engine keeps the flexible selection; BARTENDER leaves the constraint fixed.
    page.locator('#parameterization-engine').select_option('bartender')
    expect(page.locator('#parameterization-fit-count')).to_have_text('3 of 4')
    expect(tail).not_to_be_checked()
    constraint = page.locator('#parameterization-initial-terms tr[data-term-id="constraints:1"] input.fit-checkbox')
    expect(constraint).to_be_disabled()
    expect(constraint).not_to_be_checked()

    page.locator('#parameterization-fit').click()
    page.wait_for_function(
        "() => document.querySelector('#parameterization-fit-status')?.textContent.includes('completed')",
        timeout=30000)
    body = captured.get('fit')
    assert body, captured
    assert body['engine'] == 'bartender'
    assert body['base_revision'] == 1
    assert body['aa_reference'] == 'OM-AA-test'
    assert body['mapping']['file'] == 'mapping_candidate_test.json'
    assert body['selection'] == [
        {'kind': 'bonds', 'beads': ['B02', 'B05']},
        {'kind': 'angles', 'beads': ['B01', 'B02', 'B05']},
        {'kind': 'dihedrals', 'beads': ['B01', 'B02', 'B05', 'B06']},
    ], body['selection']
    assert errors == []


def test_refine_explains_no_ticks_and_queues_nothing(dashboard, live_page):
    page, errors = live_page
    payload = model_payload()
    payload['record']['revisions'] = [payload['record']['revisions'][0]]
    payload['record']['current'] = {'revision': 1, 'engine': 'initial'}
    captured = install_model_stubs(page, payload)

    open_panel(page, live_page.base_url)
    page.wait_for_function(
        "() => document.querySelectorAll('#parameterization-initial-terms tbody tr[data-term-id]').length > 0",
        timeout=30000)
    for box in page.locator('#parameterization-initial-terms input.fit-checkbox').all():
        box.uncheck()
    expect(page.locator('#parameterization-fit-count')).to_have_text('0 of 5')
    page.locator('#parameterization-fit').click()
    expect(page.locator('#parameterization-fit-status')).to_contain_text('No terms are ticked')
    assert 'fit' not in captured
    assert errors == []


def test_attach_aa_reference_queues_the_measurement_without_fitting(dashboard, live_page):
    page, errors = live_page
    payload = model_payload()
    payload['record']['revisions'] = [payload['record']['revisions'][0]]
    payload['record']['current'] = {'revision': 1, 'engine': 'initial'}
    captured = install_model_stubs(page, payload)

    open_panel(page, live_page.base_url)
    page.wait_for_function(
        "() => document.querySelectorAll('#parameterization-initial-terms tbody tr[data-term-id]').length > 0",
        timeout=30000)
    page.locator('#parameterization-attach-reference').click()
    page.wait_for_function(
        "() => document.querySelector('#parameterization-fit-status')?.textContent.includes('AA reference was measured')",
        timeout=30000)
    body = captured.get('reference')
    assert body, captured
    assert body['mapping']['file'] == 'mapping_candidate_test.json'
    assert body['base_revision'] == 1
    assert body['aa_reference'] == 'OM-AA-test'
    assert 'selection' not in body and 'engine' not in body
    assert 'fit' not in captured
    assert errors == []
