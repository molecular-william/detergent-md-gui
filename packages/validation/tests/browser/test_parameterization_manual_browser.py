"""Manual Param.: mapping editing, seeded editable values, manual revision save and the shared refine module.

All routes are answered from the test so no simulation runs and no workspace is written: the panel's own requests are
captured and asserted (mapping drafts, /api/parameterization/manual, and the fit payload's base_revision + selection).
"""
import copy
import json
import re
import urllib.parse

from playwright.sync_api import expect

from tests.harness import browser


def open_manual(page, base_url):
    def ready(page):
        expect(page.locator('#manual-param:not([hidden])')).to_be_visible()
        page.wait_for_function(
            "() => document.querySelectorAll('#manual-molecule option').length > 0", timeout=30000)
    return browser.open_panel(page, base_url, '/detergent-validation/manual-param', ready=ready)


def terms_base():
    return [
        {'id': 'constraints:1', 'kind': 'constraints', 'beads': ['B01', 'B02'],
         'function': '1', 'parameters': ['0.361'], 'source': 'mapping'},
        {'id': 'bonds:1', 'kind': 'bonds', 'beads': ['B02', 'B05'], 'function': '1',
         'parameters': ['0.357', '11250'], 'source': 'published'},
        {'id': 'bonds:2', 'kind': 'bonds', 'beads': ['B09', 'B10'], 'function': '1',
         'parameters': ['0.500', '2800'], 'source': 'published'},
        {'id': 'angles:1', 'kind': 'angles', 'beads': ['B01', 'B02', 'B05'], 'function': '1',
         'parameters': ['150', '335'], 'source': 'geometry'},
        {'id': 'dihedrals:1', 'kind': 'dihedrals', 'beads': ['B01', 'B02', 'B05', 'B06'],
         'function': '1', 'parameters': ['25', '28', '1'], 'source': 'published'},
    ]


def seed_terms(source):
    if source == 'initial':
        return [
            {'id': 'constraints:1', 'kind': 'constraints', 'beads': ['B01', 'B02'],
             'function': '1', 'parameters': ['0.361'], 'source': 'mapping'},
            {'id': 'bonds:1', 'kind': 'bonds', 'beads': ['B02', 'B05'], 'function': '1',
             'parameters': ['0.369', '6200'], 'source': 'published'},
            {'id': 'bonds:2', 'kind': 'bonds', 'beads': ['B09', 'B10'], 'function': '1',
             'parameters': ['0.500', '2800'], 'source': 'published'},
            {'id': 'angles:1', 'kind': 'angles', 'beads': ['B01', 'B02', 'B05'], 'function': '1',
             'parameters': ['65', '40'], 'source': 'geometry'},
            {'id': 'dihedrals:1', 'kind': 'dihedrals', 'beads': ['B01', 'B02', 'B05', 'B06'],
             'function': '1', 'parameters': ['25', '28', '1'], 'source': 'published'},
        ]
    return terms_base()


def mapping_payload():
    return {
        'file': 'mapping_candidate_test.json', 'name': 'OM manual mapping', 'molecule_id': 'OM',
        'molecule_snapshot': {'molecule_id': 'OM', 'version': 'v1'},
        'parameterization_name': 'om-test-model', 'mapping_hash': 'b' * 64,
        'beads': [
            {'name': 'B01', 'type': 'SP1r', 'size': 'S', 'atoms': [1, 2]},
            {'name': 'B02', 'type': 'SP1r', 'size': 'S', 'atoms': [3, 4]},
            {'name': 'B05', 'type': 'SN6', 'size': 'S', 'atoms': [5, 6]},
            {'name': 'B09', 'type': 'C1', 'size': 'R', 'atoms': [7, 8, 9, 10]},
            {'name': 'B10', 'type': 'C1', 'size': 'R', 'atoms': [11, 12, 13, 14]},
        ],
        'rings': [], 'connections': [['B01', 'B02'], ['B02', 'B05'], ['B09', 'B10']],
    }


def context_payload():
    return {
        'molecule_id': 'OM', 'name': 'OM', 'snapshot': {'molecule_id': 'OM', 'version': 'v1'},
        'atoms': [{'id': index, 'heavy': True, 'xyz': [index * 0.1, 0.0, 0.0]} for index in range(1, 15)],
        'bonds': [{'a': index, 'b': index + 1} for index in range(1, 14)],
        'source_quality': {'bond_order': 'test'},
    }


def manual_revision(revision, terms, *, base_revision=None, selection=None):
    return {
        'revision': revision, 'engine': 'manual', 'engine_label': 'Manual parameterization',
        'created_at': '2026-12-14T10:10:00+00:00', 'is_initial': False, 'is_fit': False, 'is_manual': True,
        'base_revision': base_revision, 'selection': selection, 'terms': terms, 'aa_reference': None,
    }


def model_payload(*, initial=4, manual=None, refined=None, current=None):
    mapping = mapping_payload()
    revisions = []
    if initial is not None:
        revisions.append({
            'revision': initial, 'engine': 'initial',
            'engine_label': 'Automatic initial parameterization (builder v0.1)',
            'created_at': '2026-12-14T10:00:00+00:00', 'is_initial': True, 'is_fit': False,
            'terms': seed_terms('initial'), 'aa_reference': None,
        })
    if manual is not None:
        manual_terms = copy.deepcopy(terms_base())
        for term in manual_terms:
            if term['id'] == 'bonds:1':
                term['parameters'] = ['0.440', '11250']
                term['source'] = 'manual'
        revisions.append(manual_revision(manual, manual_terms, base_revision=initial))
    if refined is not None:
        refined_terms = copy.deepcopy(terms_base())
        for term in refined_terms:
            if term['id'] == 'bonds:1':
                term['parameters'] = ['0.305', '1727']
                term['source'] = 'ff_inter'
            if term['id'] == 'angles:1':
                term['parameters'] = ['166', '150']
                term['source'] = 'ff_inter'
        revisions.append({
            'revision': refined, 'engine': 'fast-forward', 'engine_label': 'Fast-Forward fit (ff_inter)',
            'created_at': '2026-12-14T10:15:00+00:00', 'is_initial': False, 'is_fit': True,
            'is_manual': False, 'base_revision': manual if manual is not None else initial,
            'selection': [{'kind': 'bonds', 'beads': ['B02', 'B05']},
                          {'kind': 'angles', 'beads': ['B01', 'B02', 'B05']}],
            'terms': refined_terms, 'aa_reference': {'run_id': 'OM-AA-test'},
        })
    current_revision = current if current is not None else (refined or manual or initial)
    current_engine = ('fast-forward' if current_revision == refined and refined is not None
                      else 'manual' if current_revision == manual and manual is not None else 'initial')
    current_label = {
        'fast-forward': 'Fast-Forward fit (ff_inter)',
        'manual': 'Manual parameterization',
        'initial': 'Automatic initial parameterization (builder v0.1)',
    }[current_engine]
    return {
        'file': mapping['file'], 'mapping': mapping,
        'record': {
            'name': 'om-test-model',
            'current': {'revision': current_revision, 'engine': current_engine, 'engine_label': current_label},
            'revisions': revisions,
        },
        'recipe': {'family': 'Maltoside', 'rings': 2, 'tail_length': 8, 'tail_groups': [4, 4],
                   'tail_rule': '4 + 4', 'chains': 1},
        'builder_version': '0.1',
    }


def install_manual_stubs(page, *, model=None, seed=None, validate=None, drafts=None, manual=None,
                         fit=None, patch=None):
    model = model if model is not None else model_payload()
    captured = {'validate': [], 'drafts': [], 'seed': []}
    seed = seed if seed is not None else (lambda source, file: {'file': file, 'source': source,
                                                                 'revision': 4 if source == 'initial' else None,
                                                                 'terms': seed_terms(source)})
    validate_result = validate if validate is not None else {
        'covered': 14, 'heavy_atoms': 14, 'bead_count': 5, 'represented_atoms': 14, 'mismatch': 0,
        'issues': [], 'can_save': True, 'duplicate_file': None,
    }

    def model_route(route):
        file = urllib.parse.unquote(urllib.parse.urlsplit(route.request.url).path.rsplit('/', 1)[-1])
        if model and file == model.get('file'):
            route.fulfill(json=model)
        else:
            route.fulfill(status=404, json={'error': f'No saved mapping {file}'})

    def seed_route(route):
        parsed = urllib.parse.urlsplit(route.request.url)
        file = urllib.parse.unquote(parsed.path.rsplit('/', 1)[-1])
        source = urllib.parse.parse_qs(parsed.query).get('source', ['mapping'])[0]
        captured['seed'].append({'file': file, 'source': source, 'query': parsed.query})
        body = seed(source, file) if callable(seed) else seed
        route.fulfill(json=body)

    def validate_route(route):
        captured['validate'].append(json.loads(route.request.post_data or '{}'))
        result = validate_result(route.request) if callable(validate_result) else validate_result
        route.fulfill(json=result)

    def drafts_route(route):
        body = json.loads(route.request.post_data or '{}')
        captured['drafts'].append(body)
        if callable(drafts):
            route.fulfill(status=201, json=drafts(body))
            return
        file = body.get('file') if body.get('in_place') else 'mapping_new_test.json'
        route.fulfill(status=201, json={'file': file or 'mapping_new_test.json',
                                        'name': body.get('name') or 'OM manual mapping'})

    def manual_route(route):
        body = json.loads(route.request.post_data or '{}')
        captured['manual'] = body
        if callable(manual):
            status, payload = manual(body)
            route.fulfill(status=status, json=payload)
            return
        base_terms = seed_terms(body.get('source', 'mapping'))
        if body.get('source') == 'initial' and model.get('record', {}).get('revisions'):
            base_terms = copy.deepcopy(model['record']['revisions'][0]['terms'])
        edits = {edit['id']: edit['parameters'] for edit in body.get('edits', [])}
        terms = []
        for term in base_terms:
            updated = copy.deepcopy(term)
            if term['id'] in edits:
                parameters = [str(value) for value in edits[term['id']]]
                if parameters != [str(value) for value in term['parameters']]:
                    updated['parameters'] = parameters
                    updated['source'] = 'manual'
            terms.append(updated)
        response_model = copy.deepcopy(model)
        revision = max([item['revision'] for item in response_model['record']['revisions']] or [0]) + 1
        response_model['record']['revisions'].append(
            manual_revision(revision, terms, base_revision=body.get('revision')))
        response_model['record']['current'] = {'revision': revision, 'engine': 'manual',
                                               'engine_label': 'Manual parameterization'}
        route.fulfill(status=201, json={'file': model['file'], 'revision': revision, 'model': response_model})

    def bonded_route(route):
        parsed = urllib.parse.urlsplit(route.request.url)
        path = parsed.path
        method = route.request.method
        if path.endswith('/engines'):
            route.fulfill(json={'engines': [
                {'value': 'fast-forward', 'label': 'Fast-Forward fit (ff_inter)', 'needs_reference': True},
                {'value': 'bartender', 'label': 'BARTENDER fit (-refit -owntraj)', 'needs_reference': True},
            ]})
            return
        if path.endswith('/jobs'):
            route.fulfill(json={'jobs': []})
            return
        if method == 'POST' and path.rstrip('/').endswith('/api/bonded-parameterizations'):
            body = json.loads(route.request.post_data or '{}')
            captured['fit'] = body
            if callable(fit):
                status, payload = fit(body)
                route.fulfill(status=status, json=payload)
            else:
                route.fulfill(status=201, json={'id': 'job-1', 'status': 'completed'})
            return
        if method == 'PATCH' and '/api/bonded-parameterizations/' in path:
            body = json.loads(route.request.post_data or '{}')
            captured['patch'] = body
            if callable(patch):
                status, payload = patch(body)
                route.fulfill(status=status, json=payload)
            else:
                route.fulfill(json={'name': 'om-test-model', 'revisions': []})
            return
        if method == 'DELETE' and '/api/bonded-parameterizations/' in path:
            captured['delete_parameterization'] = json.loads(route.request.post_data or '{}')
            captured['delete_parameterization_path'] = path
            model['record']['revisions'] = []
            model['record']['current'] = None
            route.fulfill(json={'name': 'om-test-model', 'deleted': True, 'revisions': [4, 5],
                                'jobs': [], 'work': [], 'distributions': None})
            return
        route.fulfill(status=404, json={'error': 'unexpected bonded route'})

    page.route(re.compile(r'/api/molecules$'), lambda route: route.fulfill(json={'molecules': [
        {'id': 'OM', 'name': 'OM', 'kind': 'aa'}]}))
    page.route(re.compile(r'/api/parameterization/models$'), lambda route: route.fulfill(json={'models': [{
        'file': 'mapping_candidate_test.json', 'name': 'OM manual mapping', 'molecule_id': 'OM',
        'parameterization_name': 'om-test-model', 'current': None, 'revision_count': 0}]}))
    page.route(re.compile(r'/api/parameterization/model/'), model_route)
    page.route(re.compile(r'/api/parameterization/seed/'), seed_route)
    page.route(re.compile(r'/api/parameterization/manual$'), manual_route)
    page.route(re.compile(r'/api/mappings/context'), lambda route: route.fulfill(
        json={'context': context_payload(), 'molecule': context_payload(),
              'bead_types': [{'type': 'SP1r'}, {'type': 'SN6'}, {'type': 'C1'}, {'type': 'SC1'}]}))
    page.route(re.compile(r'/api/mappings/overlay3d'), lambda route: route.fulfill(
        status=404, json={'error': 'overlay stubbed off for this test'}))
    def delete_mapping_route(route):
        if route.request.method != 'DELETE':
            route.fulfill(status=404, json={'error': 'unexpected mapping route'})
            return
        captured['delete_mapping'] = route.request.method + ' ' + urllib.parse.urlsplit(route.request.url).path
        route.fulfill(json={'deleted': 'mapping_candidate_test.json', 'mapping_sha256': 'd' * 64,
                            'parameterization': {'revisions': [], 'retained_by': []}})

    page.route(re.compile(r'/api/mappings/validate$'), validate_route)
    page.route(re.compile(r'/api/mappings/drafts$'), drafts_route)
    page.route(re.compile(r'/api/mappings/drafts/'), delete_mapping_route)
    page.route(re.compile(r'/api/references'), lambda route: route.fulfill(
        json={'references': [{'id': 'OM-AA-test', 'label': 'OM AA'}]}))
    page.route(re.compile(r'/api/bonded-parameterizations'), bonded_route)
    return captured


def wait_for_terms(page, count=5):
    page.wait_for_function(
        f"() => document.querySelectorAll('#manual-term-tables tbody tr[data-term-id]').length === {count}",
        timeout=30000)


def test_the_manual_panel_edits_beads_and_saves_the_mapping(dashboard, live_page):
    page, errors = live_page
    model = model_payload(initial=None)
    model['record']['revisions'] = []
    model['record']['current'] = None
    captured = install_manual_stubs(page, model=model)

    open_manual(page, live_page.base_url)
    expect(page.locator('#manual-delete-parameterization')).to_have_count(0)
    expect(page.locator('#manual-delete-mapping')).to_have_count(0)
    page.wait_for_function(
        "() => document.querySelectorAll('#manual-beads tr').length === 5", timeout=30000)
    assert page.locator('#manual-start-source option[value="initial"]').evaluate('el => el.disabled') is True
    expect(page.locator('#manual-start-source option[value="initial"]')).to_contain_text('no initial revision')
    wait_for_terms(page)
    expect(page.locator('#manual-fit-count')).to_have_text('4 of 4')
    expect(page.locator('#manual-validation-summary')).to_contain_text('14/14 heavy atoms')

    # Add a bead and edit the first bead's atom list; the checks re-run and saving sends the edited mapping.
    page.locator('#manual-add-bead').click()
    expect(page.locator('#manual-beads tr')).to_have_count(6)
    page.locator('#manual-beads tr').nth(5).locator('input[data-bead-field="atoms"]').fill('1 2')
    page.locator('#manual-beads tr').nth(5).locator('select[data-bead-field="type"]').select_option('SP1r')
    page.locator('#manual-beads tr').nth(0).locator('input[data-bead-field="atoms"]').fill('1 2 3')
    page.locator('#manual-name').fill('OM manual copy')
    page.wait_for_function(
        "() => !document.getElementById('manual-save-new').disabled", timeout=30000)
    expect(page.locator('#manual-state')).to_contain_text('unsaved mapping edits')
    expect(page.locator('#manual-mapping-status')).to_contain_text('Unsaved mapping edits')

    page.locator('#manual-save-new').click()
    page.wait_for_function(
        "() => document.getElementById('manual-mapping-status').textContent.includes('as a new mapping')",
        timeout=30000)
    draft = captured['drafts'][-1]
    assert draft.get('in_place') is not True, draft
    assert draft['name'] == 'OM manual copy'
    assert len(draft['beads']) == 6, draft['beads']
    assert draft['beads'][0]['atoms'] == [1, 2, 3]
    assert draft['beads'][-1]['atoms'] == [1, 2]
    assert draft['beads'][-1]['type'] == 'SP1r'
    assert captured['validate'], 'the mapping editor checks the edited candidate through /api/mappings/validate'
    assert any(len(body.get('beads', [])) == 6 for body in captured['validate'])

    # Save in place acts on the saved draft and sends in_place: true.
    page.wait_for_function(
        "() => !document.getElementById('manual-save-inplace').disabled", timeout=30000)
    page.locator('#manual-beads tr').nth(1).locator('input[data-bead-field="atoms"]').fill('3 4 5')
    page.locator('#manual-save-inplace').click()
    page.wait_for_function(
        "() => document.getElementById('manual-mapping-status').textContent.includes('in place')",
        timeout=30000)
    inplace = captured['drafts'][-1]
    assert inplace.get('in_place') is True, inplace
    assert inplace['file'] == 'mapping_new_test.json'
    assert inplace['beads'][1]['atoms'] == [3, 4, 5]
    assert errors == []


def test_manual_seed_edits_save_a_revision_and_validate_precision(dashboard, live_page):
    page, errors = live_page
    model = model_payload(initial=4)
    captured = install_manual_stubs(page, model=model)

    open_manual(page, live_page.base_url)
    wait_for_terms(page)
    assert page.locator('#manual-start-source option[value="initial"]').evaluate('el => el.disabled') is False
    expect(page.locator('#manual-start-source option[value="initial"]')).to_contain_text('rev 4')
    page.wait_for_function(
        "() => document.querySelectorAll('#manual-ref-engine option').length > 0", timeout=30000)
    page.wait_for_function(
        "() => !!document.getElementById('manual-ref-aa')?.value", timeout=30000)
    # No manual revision yet: the shared refine explains and never queues.
    page.locator('#manual-refine').click()
    expect(page.locator('#manual-refine-status')).to_contain_text('No manual variant yet')
    assert 'fit' not in captured

    page.locator('#manual-start-source').select_option('initial')
    page.locator('#manual-load-seed').click()
    expect(page.locator('#manual-seed-status')).to_contain_text('Copied Auto initial revision 4')
    bond = page.locator('#manual-term-tables tr[data-term-id="bonds:1"] input[data-param-index="0"]')
    expect(bond).to_have_value('0.369')
    assert any(item['source'] == 'initial' for item in captured['seed'])

    # A length with 4 decimals and an angle with 2 decimals are refused before any save.
    bond.fill('0.3615')
    expect(page.locator('#manual-terms-status')).to_contain_text('at most 3 decimal places')
    page.locator('#manual-save-variant').click()
    expect(page.locator('#manual-save-status')).to_contain_text('not saved')
    assert 'manual' not in captured
    bond.fill('0.369')
    expect(page.locator('#manual-terms-status')).to_have_text('')
    angle = page.locator('#manual-term-tables tr[data-term-id="angles:1"] input[data-param-index="0"]')
    angle.fill('122.55')
    expect(page.locator('#manual-terms-status')).to_contain_text('at most 1 decimal place')
    angle.fill('122.5')
    expect(page.locator('#manual-terms-status')).to_have_text('')
    bond.fill('0.44')
    expect(page.locator('#manual-term-tables tr[data-term-id="bonds:1"] input[data-param-index="0"]')).to_have_class(
        re.compile('parameterization-manual-value'))
    expect(page.locator('#manual-term-tables tr[data-term-id="bonds:1"] [data-source-badge]')).to_have_text('manual')
    expect(page.locator('#manual-term-tables tr[data-term-id="angles:1"] [data-source-badge]')).to_have_text('manual')
    expect(page.locator('#manual-terms-status')).to_have_text('')

    page.locator('#manual-save-variant').click()
    expect(page.locator('#manual-save-status')).to_contain_text('Saved manual revision 5', timeout=30000)
    body = captured['manual']
    assert body['mapping_file'] == 'mapping_candidate_test.json'
    assert body['source'] == 'initial'
    assert body['revision'] == 4
    edits = {edit['id']: edit['parameters'] for edit in body['edits']}
    assert set(edits) == {'constraints:1', 'bonds:1', 'bonds:2', 'angles:1', 'dihedrals:1'}
    assert edits['bonds:1'] == [0.44, 6200], edits['bonds:1']
    assert edits['angles:1'] == [122.5, 40], edits['angles:1']
    assert edits['constraints:1'] == [0.361]
    expect(page.locator('#manual-variant-starting')).to_contain_text('Revision 5')
    expect(page.locator('#manual-variant-starting')).to_contain_text('Manual parameterization')
    expect(page.locator('#manual-record')).to_contain_text('Starting variant')
    expect(page.locator('#manual-record')).to_contain_text('revision 5')
    expect(page.locator('#manual-term-tables tr[data-term-id="bonds:1"] [data-source-badge]')).to_have_text('manual')
    assert errors == []


def test_manual_refine_uses_the_latest_manual_variant_and_ticked_terms(dashboard, live_page):
    page, errors = live_page
    model = model_payload(initial=1, manual=2, refined=3, current=3)
    captured = install_manual_stubs(page, model=model)

    open_manual(page, live_page.base_url)
    wait_for_terms(page)
    expect(page.locator('#manual-variant-starting')).to_contain_text('Revision 2')
    expect(page.locator('#manual-variant-starting')).to_contain_text('manual (starting)')
    expect(page.locator('#manual-variant-refined')).to_contain_text('Revision 3')
    expect(page.locator('#manual-variant-refined')).to_contain_text('refined from the manual variant')
    expect(page.locator('#manual-fit-count')).to_have_text('4 of 4')
    expect(page.locator('#manual-fit-kinds')).to_contain_text('1 constraint stay fixed')
    expect(page.locator('#manual-compare-tables .parameterization-term-box')).to_have_count(4)
    expect(page.locator('#manual-record')).to_contain_text('Base revision')
    expect(page.locator('#manual-record')).to_contain_text('Fit selection')
    page.wait_for_function(
        "() => document.querySelectorAll('#manual-ref-engine option').length > 0", timeout=30000)
    page.wait_for_function(
        "() => !!document.getElementById('manual-ref-aa')?.value", timeout=30000)

    # No ticked terms explains and queues nothing.
    boxes = page.locator('#manual-term-tables input.fit-checkbox')
    for box in boxes.all():
        box.uncheck()
    expect(page.locator('#manual-fit-count')).to_have_text('0 of 4')
    page.locator('#manual-refine').click()
    expect(page.locator('#manual-refine-status')).to_contain_text('No terms are ticked')
    assert 'fit' not in captured

    # Leave the tail bond and the dihedral out; switching engine keeps the same ticks.
    for term_id in ('bonds:1', 'bonds:2', 'angles:1'):
        page.locator(f'#manual-term-tables tr[data-term-id="{term_id}"] input.fit-checkbox').check()
    page.locator('#manual-ref-engine').select_option('bartender')
    expect(page.locator('#manual-fit-count')).to_have_text('3 of 4')
    expect(page.locator('#manual-term-tables tr[data-term-id="dihedrals:1"] input.fit-checkbox')).not_to_be_checked()

    page.locator('#manual-refine').click()
    page.wait_for_function(
        "() => document.getElementById('manual-refine-status').textContent.includes('completed')",
        timeout=30000)
    body = captured['fit']
    assert body['engine'] == 'bartender'
    assert body['base_revision'] == 2
    assert body['aa_reference'] == 'OM-AA-test'
    assert body['mapping']['file'] == 'mapping_candidate_test.json'
    assert body['selection'] == [
        {'kind': 'bonds', 'beads': ['B02', 'B05']},
        {'kind': 'bonds', 'beads': ['B09', 'B10']},
        {'kind': 'angles', 'beads': ['B01', 'B02', 'B05']},
    ], body['selection']

    page.locator('#manual-param .parameterization-filter[data-filter="changed"]').click()
    expect(page.locator('#manual-term-meta')).to_contain_text('2 of 5 rows shown')
    page.locator('#manual-param .parameterization-filter[data-filter="all"]').click()
    expect(page.locator('#manual-term-meta')).to_contain_text('5 of 5 rows shown')

    page.locator('#manual-current-starting').click()
    expect(page.locator('#manual-adopt-status')).to_contain_text('Revision 2 is now current', timeout=30000)
    assert captured.get('patch') == {'confirm': True, 'current': 2}, captured
    assert errors == []


def test_the_manual_panel_saves_a_revision_through_the_real_routes(dashboard, live_page):
    """Real seed/model/manual routes on the fixture workspace: no workspace is written and no fit runs."""
    page, errors = live_page
    _context, saved = browser.seed_mapping_candidate(dashboard, 'OM')
    initial = dashboard.client.post('/api/parameterization/initial', json={'mapping_file': saved['file']})
    assert initial.status_code == 201, initial.get_data(as_text=True)
    assert initial.json['model']['record']['revisions'][0]['revision'] == 1

    open_manual(page, live_page.base_url)
    page.wait_for_function(
        "(file) => document.querySelector('#manual-mapping')?.value === file", arg=saved['file'], timeout=30000)
    page.wait_for_function(
        "() => document.querySelectorAll('#manual-term-tables tbody tr[data-term-id]').length > 0",
        timeout=30000)
    expect(page.locator('#manual-start-source option[value="initial"]')).to_contain_text('rev 1')
    expect(page.locator('#manual-beads tr')).to_have_count(10)
    expect(page.locator('#manual-validation-summary')).to_contain_text('heavy atoms')

    bond = page.locator('#manual-term-tables tr[data-kind="bonds"]').first.locator('input[data-param-index="0"]')
    bond.fill('0.4')
    page.locator('#manual-save-variant').click()
    expect(page.locator('#manual-save-status')).to_contain_text('Saved manual revision 2', timeout=30000)
    expect(page.locator('#manual-variant-starting')).to_contain_text('Revision 2')
    expect(page.locator('#manual-variant-starting')).to_contain_text('manual (starting)')
    expect(page.locator('#manual-record')).to_contain_text('revision 2')
    expect(page.locator('#manual-term-tables tr[data-kind="bonds"]').first.locator('[data-source-badge]')).to_have_text('manual')

    model = dashboard.client.get('/api/parameterization/model/' + saved['file']).json
    revisions = {item['revision']: item for item in model['record']['revisions']}
    assert revisions[2]['is_manual'] is True and revisions[2]['engine'] == 'manual'
    assert any(term['source'] == 'manual' for term in revisions[2]['terms'])
    assert model['record']['current']['revision'] == 2
    assert errors == []
