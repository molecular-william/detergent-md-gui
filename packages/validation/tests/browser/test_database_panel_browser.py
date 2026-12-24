"""Database: every molecule, mapping, parameterization, revision and imported CG model, and the one place deletion lives.

The listing, import and delete routes are answered from the test so the page's own requests, confirmation text and
reloads are what is asserted. The stores' own semantics are pinned by the core unit and validation integration files.
"""
import copy
import json
import re
import urllib.parse

from playwright.sync_api import expect

from tests.harness import browser


def revision(number, current):
    return {
        'revision': number,
        'engine': 'fast-forward' if number % 2 == 0 else 'initial',
        'engine_label': 'Fast-Forward fit (ff_inter)' if number % 2 == 0 else 'Automatic initial parameterization (builder v0.1)',
        'created_at': f'2026-12-15T10:{number:02d}:00+00:00',
        'current': number == current,
        'is_initial': number % 2 == 1,
        'is_fit': number % 2 == 0,
        'is_manual': False,
    }


def parameterization(name, current, files, *, busy=False, numbers=(2, 1)):
    return {
        'name': name,
        'current': current,
        'mapping_files': list(files),
        'busy': busy,
        'revisions': [revision(number, current) for number in numbers],
    }


def mapping(file, name, molecule_id, parameterization_name):
    return {
        'file': file,
        'name': name,
        'molecule_id': molecule_id,
        'parameterization_name': parameterization_name,
        'status': 'candidate-unvalidated',
        'error': None,
        'saved': True,
    }


def cg_model(identifier, name, *, molecule_id='OM', source='', status='passed', detail='',
             residue='OM', beads=9, charge=0, imported_at='2026-12-17T10:05:00+00:00'):
    return {
        'id': identifier,
        'name': name,
        'molecule_id': molecule_id,
        'source': source,
        'imported_at': imported_at,
        'model': {'molecule_type': residue, 'residue': residue, 'beads': beads, 'net_charge': charge},
        'checks': {'preprocess': {'status': status, 'detail': detail,
                                  'checked_at': imported_at,
                                  'force_field': {'name': 'martini_v3.0.0.itp', 'version': '3.0.0'}}},
    }


def database_payload():
    return {
        'molecules': [
            {
                'molecule_id': 'OM', 'molecule_family': 'Swiss-Param', 'name': 'OM', 'kind': 'aa',
                'valid': True, 'missing': False,
                'mappings': [
                    mapping('mapping_candidate_om.json', 'OM database model', 'OM', 'om-model'),
                    mapping('mapping_candidate_om_new.json', 'OM new mapping', 'OM', 'om-new'),
                ],
                'parameterizations': [parameterization('om-model', 2, ['mapping_candidate_om.json'])],
                'cg_models': [
                    cg_model('aaaaaaaaaaaaaaaa', 'OM Martini 3 (paper A)',
                             source='Supporting information of paper A, 2025'),
                    cg_model('bbbbbbbbbbbbbbbb', 'OM test from email', status='failed',
                             detail='grompp: No default bond types for atom types ...'),
                ],
            },
            {
                'molecule_id': 'FC12', 'molecule_family': 'CGenFF', 'name': 'FC12', 'kind': 'aa',
                'valid': True, 'missing': False, 'mappings': [], 'parameterizations': [], 'cg_models': [],
            },
            {
                'molecule_id': 'BusyMol', 'molecule_family': 'Swiss-Param', 'name': 'BusyMol', 'kind': 'aa',
                'valid': True, 'missing': False,
                'mappings': [mapping('mapping_candidate_busy.json', 'Busy mapping', 'BusyMol', 'busy-model')],
                'parameterizations': [parameterization('busy-model', 1, ['mapping_candidate_busy.json'],
                                                      busy=True, numbers=(1,))],
                'cg_models': [],
            },
            {
                'molecule_id': 'GONE', 'molecule_family': None, 'name': 'GONE', 'kind': None,
                'valid': False, 'missing': True, 'mappings': [], 'parameterizations': [],
                'cg_models': [cg_model('cccccccccccccccc', 'Model of a removed molecule', molecule_id='GONE',
                                       residue='GONE', beads=4, charge=-1, status='unavailable',
                                       detail='gmx is not declared or runnable, so no preprocessing check was run')],
            },
        ],
        'unattached': [
            parameterization('orphan-record', 1, [], numbers=(1,)),
        ],
        'totals': {'molecules': 4, 'mappings': 3, 'parameterizations': 3, 'revisions': 4, 'imported': 3},
    }


def recount(data):
    params = [item for group in data['molecules'] for item in group['parameterizations']]
    params += list(data['unattached'])
    data['totals'] = {
        'molecules': len(data['molecules']),
        'mappings': sum(len(group['mappings']) for group in data['molecules']),
        'parameterizations': len(params),
        'revisions': sum(len(item['revisions']) for item in params),
        'imported': sum(len(group.get('cg_models', [])) for group in data['molecules']),
    }


def find_parameterization(data, name):
    for group in data['molecules']:
        for item in group['parameterizations']:
            if item['name'] == name:
                return group, item
    for item in data['unattached']:
        if item['name'] == name:
            return None, item
    return None, None


def remove_parameterization(data, name):
    for group in data['molecules']:
        group['parameterizations'] = [item for item in group['parameterizations'] if item['name'] != name]
    data['unattached'] = [item for item in data['unattached'] if item['name'] != name]


def install_database(page, data, *, import_checks=None, import_refusal=None):
    """Answer the database route and implement the delete and CG-import routes over one mutable payload."""
    captured = {'requests': [], 'dialogs': [], 'database_reads': 0, 'import_record': None}

    def database(route):
        captured['database_reads'] += 1
        route.fulfill(json=copy.deepcopy(data))

    def bonded(route):
        path = urllib.parse.urlsplit(route.request.url).path
        if route.request.method != 'DELETE':
            route.fulfill(status=404, json={'error': 'unexpected bonded route'})
            return
        body = json.loads(route.request.post_data or '{}')
        captured['requests'].append(('DELETE', path, body))
        matched = re.fullmatch(r'/api/bonded-parameterizations/([^/]+)/revisions/(\d+)', path)
        if matched:
            name = urllib.parse.unquote(matched.group(1))
            number = int(matched.group(2))
            group, item = find_parameterization(data, name)
            item['revisions'] = [row for row in item['revisions'] if row['revision'] != number]
            parameterization_removed = False
            if not item['revisions']:
                remove_parameterization(data, name)
                parameterization_removed = True
                current = None
            elif item['current'] == number:
                current = max(row['revision'] for row in item['revisions'])
                item['current'] = current
            else:
                current = item['current']
            for row in item['revisions']:
                row['current'] = row['revision'] == current
            recount(data)
            route.fulfill(json={'name': name, 'revision': number, 'deleted': True, 'current': current,
                                'parameterization_removed': parameterization_removed,
                                'revisions': [number], 'jobs': ['job-1']})
            return
        name = urllib.parse.unquote(path.rsplit('/', 1)[-1])
        _group, item = find_parameterization(data, name)
        removed = [row['revision'] for row in (item['revisions'] if item else [])]
        remove_parameterization(data, name)
        recount(data)
        route.fulfill(json={'name': name, 'deleted': True, 'revisions': removed,
                            'jobs': ['job-1'] if removed else [], 'work': [], 'distributions': None})

    def mapping_delete(route):
        path = urllib.parse.urlsplit(route.request.url).path
        captured['requests'].append((route.request.method, path, None))
        file = urllib.parse.unquote(path.rsplit('/', 1)[-1])
        for group in data['molecules']:
            group['mappings'] = [row for row in group['mappings'] if row['file'] != file]
        recount(data)
        route.fulfill(json={'deleted': file, 'mapping_sha256': 'c' * 64,
                            'parameterization': {'revisions': [], 'retained_by': []}})

    def cg_imports(route):
        path = urllib.parse.urlsplit(route.request.url).path
        method = route.request.method
        if method == 'POST' and path == '/api/cg-imports':
            body = json.loads(route.request.post_data or '{}')
            captured['requests'].append(('POST', path, body))
            if import_refusal is not None:
                route.fulfill(status=400, json={'error': import_refusal})
                return
            molecule_id = body.get('molecule_id')
            molecule_family = body.get('molecule_family') or ''
            group = next((item for item in data['molecules']
                          if item['molecule_id'] == molecule_id
                          and (item.get('molecule_family') or '') == molecule_family), None)
            topology = body.get('topology') or {}
            coordinates = body.get('coordinates') or {}
            if (group is None or not body.get('name')
                    or not str(topology.get('name', '')).endswith(('.itp', '.top'))
                    or not str(coordinates.get('name', '')).endswith('.gro')):
                route.fulfill(status=400, json={'error': 'Invalid CG import payload'})
                return
            checks = import_checks or {'status': 'passed', 'detail': ''}
            record = {
                'id': 'dddddddddddddddd',
                'name': body['name'],
                'molecule_id': molecule_id,
                'family': molecule_family,
                'source': body.get('source', ''),
                'imported_at': '2026-12-17T10:30:00+00:00',
                'model': {'molecule_type': molecule_id, 'residue': molecule_id, 'beads': 3, 'net_charge': 0},
                'checks': {'preprocess': {'status': checks.get('status', 'passed'),
                                          'detail': checks.get('detail', ''),
                                          'checked_at': '2026-12-17T10:30:00+00:00'}},
            }
            group['cg_models'].append({
                key: record[key] for key in
                ('id', 'name', 'molecule_id', 'source', 'imported_at', 'model', 'checks')})
            recount(data)
            captured['import_record'] = record
            route.fulfill(status=201, json={'record': record})
            return
        matched = re.fullmatch(r'/api/cg-imports/([a-f0-9]{16})', path)
        if method == 'DELETE' and matched:
            identifier = matched.group(1)
            body = json.loads(route.request.post_data or '{}')
            captured['requests'].append(('DELETE', path, body))
            removed = None
            for group in data['molecules']:
                kept = []
                for model in group.get('cg_models', []):
                    if model['id'] == identifier:
                        removed = model
                    else:
                        kept.append(model)
                group['cg_models'] = kept
            if removed is None:
                route.fulfill(status=404, json={'error': f'No imported CG model {identifier}'})
                return
            recount(data)
            route.fulfill(json={'deleted': True, 'record': removed})
            return
        route.fulfill(status=404, json={'error': 'unexpected cg-imports route'})

    page.route(re.compile(r'/api/parameterization/database$'), database)
    page.route(re.compile(r'/api/bonded-parameterizations/'), bonded)
    page.route(re.compile(r'/api/mappings/drafts/'), mapping_delete)
    page.route(re.compile(r'/api/cg-imports'), cg_imports)
    return captured


def open_database(page, base_url):
    def ready(page):
        expect(page.locator('#database:not([hidden])')).to_be_visible()
        page.wait_for_function(
            "() => document.querySelectorAll('#database-content .database-molecule').length > 0", timeout=30000)
    return browser.open_panel(page, base_url, '/detergent-validation/database', ready=ready)


def click_and_wait(page, selector, status):
    with page.expect_response(lambda response: response.request.method == 'DELETE'):
        page.locator(selector).click()
    expect(page.locator('#database-status')).to_contain_text(status, timeout=30000)


def test_the_database_lists_molecules_mappings_parameterizations_and_revisions(dashboard, live_page):
    page, errors = live_page
    install_database(page, database_payload())

    open_database(page, live_page.base_url)

    expect(page.locator('#database h2')).to_have_text('Database')
    expect(page.locator('#database-counts')).to_have_text(
        '4 molecules · 3 mappings · 3 parameterizations · 4 revisions · 3 CG models')
    expect(page.locator('#database-refresh')).to_be_visible()
    expect(page.locator('.database-molecule[data-molecule="OM"]')).to_contain_text('OM database model')
    expect(page.locator('.database-molecule[data-molecule="OM"]')).to_contain_text('OM new mapping')
    expect(page.locator('.database-molecule[data-molecule="OM"] tr[data-mapping-file="mapping_candidate_om_new.json"]'))
    expect(page.locator('[data-parameterization="om-model"] tr[data-revision]')).to_have_count(2)
    expect(page.locator('[data-parameterization="om-model"] tr[data-revision="2"]')).to_contain_text('current')
    expect(page.locator('[data-parameterization="om-model"] tr[data-revision="1"]')).to_contain_text('earlier')
    expect(page.locator('[data-parameterization="om-model"] tr[data-revision="1"] button[data-delete="revision"]')).to_be_enabled()
    expect(page.locator('.database-molecule[data-molecule="FC12"]')).to_contain_text('No saved mappings')
    expect(page.locator('.database-molecule[data-molecule="FC12"]')).to_contain_text('No parameterization has been built')
    expect(page.locator('.database-unattached')).to_contain_text('Unattached parameterizations')
    expect(page.locator('.database-unattached')).to_contain_text('orphan-record')
    expect(page.locator('.database-unattached [data-delete="mapping"]')).to_have_count(0)

    # Every catalogue card offers the import button; the imported models list their source, model summary and check.
    om = page.locator('.database-molecule[data-molecule="OM"]')
    expect(om.locator('button[data-import-cg="OM"]')).to_be_visible()
    expect(page.locator('button[data-import-cg="FC12"]')).to_be_visible()
    expect(om).to_contain_text('CG models (imported)')
    passed = page.locator('tr[data-cg-model="aaaaaaaaaaaaaaaa"]')
    expect(passed).to_contain_text('OM Martini 3 (paper A)')
    expect(passed).to_contain_text('Supporting information of paper A, 2025')
    expect(passed).to_contain_text('OM · 9 beads · neutral')
    expect(passed).to_contain_text('2026-12-17 10:05')
    expect(passed).to_contain_text('preprocessing passed')
    failed = page.locator('tr[data-cg-model="bbbbbbbbbbbbbbbb"]')
    expect(failed).to_contain_text('preprocessing failed')
    expect(failed.locator('.reason')).to_have_text('grompp: No default bond types for atom types ...')
    expect(passed.locator('[data-delete="cg-model"]')).to_be_enabled()
    expect(page.locator('.database-rules')).to_contain_text('Delete CG model')
    expect(page.locator('.database-rules')).to_contain_text(
        'Runs that already consumed it keep their own staged copy.')

    # A model whose molecule is no longer in the catalogue is still listed, in a missing-molecule group without an
    # import button.
    gone = page.locator('.database-molecule[data-molecule="GONE"]')
    expect(gone).to_contain_text('molecule folder missing')
    expect(gone).to_contain_text('Model of a removed molecule')
    expect(gone).to_contain_text('GONE · 4 beads · net charge -1')
    expect(gone).to_contain_text('preprocessing unavailable')
    expect(gone.locator('tr[data-cg-model="cccccccccccccccc"] .reason')).to_have_text(
        'gmx is not declared or runnable, so no preprocessing check was run')
    expect(gone.locator('[data-import-cg]')).to_have_count(0)

    # A busy parameterization disables its mapping, parameterization and revision delete controls, with the reason in
    # each title.
    busy = page.locator('.database-molecule[data-molecule="BusyMol"]')
    expect(busy.locator('[data-delete="mapping"]')).to_be_disabled()
    expect(busy.locator('[data-parameterization="busy-model"] [data-delete="parameterization"]')).to_be_disabled()
    expect(busy.locator('[data-parameterization="busy-model"] [data-delete="revision"]')).to_be_disabled()
    expect(busy.locator('[data-parameterization="busy-model"] [data-delete="revision"]')).to_have_attribute(
        'title', re.compile('cancel it before deleting a revision'))
    assert errors == []


def test_deleting_the_current_revision_then_the_last_one_from_the_database(dashboard, live_page):
    page, errors = live_page
    data = database_payload()
    captured = install_database(page, data)
    page.on('dialog', lambda dialog: (captured['dialogs'].append(dialog.message), dialog.accept()))
    open_database(page, live_page.base_url)

    # Revision 2 is current: deleting it makes revision 1 current and says so before and after.
    click_and_wait(page, '[data-parameterization="om-model"] tr[data-revision="2"] [data-delete="revision"]',
                   'Revision 2 deleted. Revision 1 is now current.')
    method, path, body = captured['requests'][-1]
    assert (method, path) == ('DELETE', '/api/bonded-parameterizations/om-model/revisions/2')
    assert body == {'confirm': True, 'expected_current': 2}
    warning = captured['dialogs'][-1]
    assert 'Delete revision 2 of om-model?' in warning
    assert 'revision 1 becomes current' in warning
    assert 'Runs that already recorded these terms keep their own copy.' in warning
    expect(page.locator('[data-parameterization="om-model"] tr[data-revision="2"]')).to_have_count(0)
    expect(page.locator('[data-parameterization="om-model"] tr[data-revision="1"]')).to_contain_text('current')

    # Revision 1 is now the only one: deleting it removes the whole parameterization and says so.
    click_and_wait(page, '[data-parameterization="om-model"] tr[data-revision="1"] [data-delete="revision"]',
                   'Revision 1 deleted; it was the last revision, so the parameterization om-model was removed too.')
    method, path, body = captured['requests'][-1]
    assert (method, path) == ('DELETE', '/api/bonded-parameterizations/om-model/revisions/1')
    assert body == {'confirm': True, 'expected_current': 1}
    warning = captured['dialogs'][-1]
    assert 'It is the only revision, so the whole parameterization is removed with it' in warning
    expect(page.locator('[data-parameterization="om-model"]')).to_have_count(0)
    expect(page.locator('.database-molecule[data-molecule="OM"]')).to_contain_text('No parameterization has been built')
    assert errors == []


def test_deleting_a_parameterization_and_a_mapping_from_the_database(dashboard, live_page):
    page, errors = live_page
    data = database_payload()
    captured = install_database(page, data)
    page.on('dialog', lambda dialog: (captured['dialogs'].append(dialog.message), dialog.accept()))
    open_database(page, live_page.base_url)

    click_and_wait(page, '[data-parameterization="om-model"] [data-delete="parameterization"]',
                   'Parameterization deleted: its 2 revisions went and the fit that built it.')
    method, path, body = captured['requests'][-1]
    assert (method, path) == ('DELETE', '/api/bonded-parameterizations/om-model')
    assert body == {'confirm': True, 'revision': 2}
    warning = captured['dialogs'][-1]
    assert 'Delete the parameterization om-model of OM database model' in warning
    assert 'Its 2 revisions go with them' in warning
    assert 'The saved mapping is not touched.' in warning
    expect(page.locator('[data-parameterization="om-model"]')).to_have_count(0)
    expect(page.locator('tr[data-mapping-file="mapping_candidate_om.json"]')).to_have_count(1)
    expect(page.locator('tr[data-mapping-file="mapping_candidate_om_new.json"]')).to_have_count(1)

    click_and_wait(page, 'tr[data-mapping-file="mapping_candidate_om_new.json"] [data-delete="mapping"]',
                   'Mapping deleted.')
    method, path, _body = captured['requests'][-1]
    assert (method, path) == ('DELETE', '/api/mappings/drafts/mapping_candidate_om_new.json')
    warning = captured['dialogs'][-1]
    assert 'Delete the saved mapping OM new mapping (mapping_candidate_om_new.json)?' in warning
    assert 'another mapping holds the same parameterization' in warning
    expect(page.locator('tr[data-mapping-file="mapping_candidate_om_new.json"]')).to_have_count(0)
    assert errors == []


def test_cancelling_a_database_delete_sends_no_request(dashboard, live_page):
    page, errors = live_page
    captured = install_database(page, database_payload())
    page.on('dialog', lambda dialog: (captured['dialogs'].append(dialog.message), dialog.dismiss()))
    open_database(page, live_page.base_url)

    page.locator('[data-parameterization="om-model"] [data-delete="parameterization"]').click()
    page.locator('tr[data-cg-model="aaaaaaaaaaaaaaaa"] [data-delete="cg-model"]').click()

    assert captured['requests'] == []
    assert len(captured['dialogs']) == 2
    assert 'Delete the parameterization om-model' in captured['dialogs'][0]
    assert 'Delete the imported CG model OM Martini 3 (paper A)?' in captured['dialogs'][1]
    expect(page.locator('[data-parameterization="om-model"]')).to_have_count(1)
    expect(page.locator('tr[data-cg-model="aaaaaaaaaaaaaaaa"]')).to_have_count(1)
    assert errors == []


TOPOLOGY_TEXT = '[ moleculetype ]\nOM 1\n'
COORDINATES_TEXT = 'Imported OM\n2\n    1OM   B01    1   0.000   0.000   0.000\n'
IMPORTED_ID = 'dddddddddddddddd'


def fill_import_dialog(page, *, name, source='', topology_name='om.itp', topology_text=TOPOLOGY_TEXT,
                       coordinates_name='om.gro', coordinates_text=COORDINATES_TEXT):
    page.locator('#import-cg-name').fill(name)
    if source:
        page.locator('#import-cg-source').fill(source)
    page.locator('#import-cg-topology').set_input_files({
        'name': topology_name, 'mimeType': 'text/plain', 'buffer': topology_text.encode(),
    })
    page.locator('#import-cg-coordinates').set_input_files({
        'name': coordinates_name, 'mimeType': 'text/plain', 'buffer': coordinates_text.encode(),
    })


def test_cancelling_the_cg_import_dialog_sends_nothing(dashboard, live_page):
    page, errors = live_page
    captured = install_database(page, database_payload())
    open_database(page, live_page.base_url)

    page.locator('button[data-import-cg="OM"]').click()
    expect(page.locator('#import-cg-dialog')).to_be_visible()
    fill_import_dialog(page, name='OM cancelled model')
    page.locator('#import-cg-cancel').click()

    expect(page.locator('#import-cg-dialog')).not_to_be_visible()
    assert captured['requests'] == []
    expect(page.locator('tr[data-cg-model="dddddddddddddddd"]')).to_have_count(0)
    assert errors == []


def test_importing_cg_files_posts_the_files_reloads_and_reports_the_check(dashboard, live_page):
    page, errors = live_page
    data = database_payload()
    captured = install_database(page, data)
    open_database(page, live_page.base_url)

    expect(page.locator('#import-cg-dialog')).not_to_be_visible()
    page.locator('button[data-import-cg="OM"]').click()
    expect(page.locator('#import-cg-dialog')).to_be_visible()
    expect(page.locator('#import-cg-title')).to_have_text('Import CG files for OM')
    fill_import_dialog(page, name='OM imported model', source='Supporting information',
                       topology_text=TOPOLOGY_TEXT, coordinates_text=COORDINATES_TEXT)
    reads_before = captured['database_reads']
    with page.expect_response(
            lambda response: response.request.method == 'POST'
            and urllib.parse.urlsplit(response.url).path == '/api/cg-imports') as answer:
        page.locator('#import-cg-confirm').click()

    assert answer.value.status == 201
    expect(page.locator('#import-cg-dialog')).not_to_be_visible()
    expect(page.locator('#database-status')).to_contain_text(
        'CG model imported: OM imported model (preprocessing passed).')
    method, path, body = captured['requests'][-1]
    assert (method, path) == ('POST', '/api/cg-imports')
    assert body == {
        'molecule_id': 'OM',
        'molecule_family': 'Swiss-Param',
        'name': 'OM imported model',
        'source': 'Supporting information',
        'topology': {'name': 'om.itp', 'text': TOPOLOGY_TEXT},
        'coordinates': {'name': 'om.gro', 'text': COORDINATES_TEXT},
    }
    assert captured['database_reads'] >= reads_before + 1
    row = page.locator('tr[data-cg-model="' + IMPORTED_ID + '"]')
    expect(row).to_be_visible()
    expect(row).to_contain_text('OM imported model')
    expect(row).to_contain_text('OM · 3 beads · neutral')
    expect(row).to_contain_text('preprocessing passed')
    expect(page.locator('#import-cg-confirm')).to_be_enabled()
    assert errors == []


def test_a_molecule_in_two_families_imports_into_the_chosen_family(dashboard, live_page):
    """Two family cards for one id are distinct, and their import targets carry their own family."""
    page, errors = live_page
    data = database_payload()
    other = copy.deepcopy(next(group for group in data['molecules'] if group['molecule_id'] == 'OM'))
    other.update({'molecule_family': 'CGenFF', 'mappings': [], 'parameterizations': [], 'cg_models': []})
    data['molecules'].append(other)
    recount(data)
    captured = install_database(page, data)
    open_database(page, live_page.base_url)

    expect(page.locator('.database-molecule[data-molecule="OM"]')).to_have_count(2)
    page.locator('button[data-import-cg="OM"][data-import-family="CGenFF"]').click()
    expect(page.locator('#import-cg-dialog')).to_be_visible()
    fill_import_dialog(page, name='OM CGenFF model', topology_name='om.itp', coordinates_text=COORDINATES_TEXT)
    with page.expect_response(
            lambda response: response.request.method == 'POST'
            and urllib.parse.urlsplit(response.url).path == '/api/cg-imports') as answer:
        page.locator('#import-cg-confirm').click()

    assert answer.value.status == 201
    assert captured['requests'][-1][2]['molecule_family'] == 'CGenFF'
    row = page.locator('.database-molecule[data-molecule="OM"][data-molecule-family="CGenFF"] '
                       'tr[data-cg-model="' + IMPORTED_ID + '"]')
    expect(row).to_be_visible()
    swiss = page.locator('.database-molecule[data-molecule="OM"][data-molecule-family="Swiss-Param"]')
    expect(swiss.locator('tr[data-cg-model="' + IMPORTED_ID + '"]')).to_have_count(0)
    assert errors == []


def test_a_failed_preprocessing_check_is_reported_and_shown_with_its_reason(dashboard, live_page):
    page, errors = live_page
    data = database_payload()
    detail = 'grompp: No default bond types for atom types ...'
    captured = install_database(page, data, import_checks={'status': 'failed', 'detail': detail})
    open_database(page, live_page.base_url)

    page.locator('button[data-import-cg="FC12"]').click()
    expect(page.locator('#import-cg-dialog')).to_be_visible()
    expect(page.locator('#import-cg-title')).to_have_text('Import CG files for FC12')
    fill_import_dialog(page, name='FC12 draft', topology_name='fc12.itp', coordinates_name='fc12.gro')
    with page.expect_response(
            lambda response: response.request.method == 'POST'
            and urllib.parse.urlsplit(response.url).path == '/api/cg-imports') as answer:
        page.locator('#import-cg-confirm').click()

    assert answer.value.status == 201
    expect(page.locator('#import-cg-dialog')).not_to_be_visible()
    expect(page.locator('#database-status')).to_contain_text(
        'CG model imported: FC12 draft (preprocessing failed).')
    assert captured['requests'][-1][2]['molecule_family'] == 'CGenFF'
    row = page.locator('.database-molecule[data-molecule="FC12"] tr[data-cg-model="' + IMPORTED_ID + '"]')
    expect(row).to_be_visible()
    expect(row).to_contain_text('preprocessing failed')
    expect(row.locator('.reason')).to_have_text(detail)
    assert errors == []


def test_importing_a_top_topology_posts_its_own_name(dashboard, live_page):
    page, errors = live_page
    data = database_payload()
    captured = install_database(page, data)
    open_database(page, live_page.base_url)

    page.locator('button[data-import-cg="OM"]').click()
    expect(page.locator('#import-cg-dialog')).to_be_visible()
    top = '#include "martini_v3.0.0.itp"\n' + TOPOLOGY_TEXT + '\n[ system ]\nOM\n[ molecules ]\nOM 1\n'
    fill_import_dialog(page, name='OM top model', topology_name='om.top', topology_text=top,
                       coordinates_text=COORDINATES_TEXT)
    with page.expect_response(
            lambda response: response.request.method == 'POST'
            and urllib.parse.urlsplit(response.url).path == '/api/cg-imports') as answer:
        page.locator('#import-cg-confirm').click()

    assert answer.value.status == 201
    expect(page.locator('#database-status')).to_contain_text(
        'CG model imported: OM top model (preprocessing passed).')
    method, path, body = captured['requests'][-1]
    assert (method, path) == ('POST', '/api/cg-imports')
    assert body['topology'] == {'name': 'om.top', 'text': top}
    assert errors == []


def test_a_refused_import_stays_in_the_dialog_with_the_server_message(dashboard, live_page):
    page, errors = live_page
    data = database_payload()
    captured = install_database(page, data, import_refusal='topology.name must end in .itp')
    open_database(page, live_page.base_url)

    page.locator('button[data-import-cg="OM"]').click()
    expect(page.locator('#import-cg-dialog')).to_be_visible()
    fill_import_dialog(page, name='OM refused model', topology_name='om.txt')
    reads_before = captured['database_reads']
    with page.expect_response(
            lambda response: response.request.method == 'POST'
            and urllib.parse.urlsplit(response.url).path == '/api/cg-imports') as answer:
        page.locator('#import-cg-confirm').click()

    assert answer.value.status == 400
    expect(page.locator('#import-cg-dialog')).to_be_visible()
    expect(page.locator('#import-cg-status')).to_contain_text('topology.name must end in .itp')
    expect(page.locator('#import-cg-confirm')).to_be_enabled()
    expect(page.locator('#import-cg-cancel')).to_be_enabled()
    assert captured['database_reads'] == reads_before
    expect(page.locator('tr[data-cg-model="' + IMPORTED_ID + '"]')).to_have_count(0)
    assert errors == []


def test_deleting_a_cg_model_confirms_sends_the_delete_and_reloads(dashboard, live_page):
    page, errors = live_page
    data = database_payload()
    captured = install_database(page, data)
    page.on('dialog', lambda dialog: (captured['dialogs'].append(dialog.message), dialog.accept()))
    open_database(page, live_page.base_url)

    reads_before = captured['database_reads']
    click_and_wait(page, 'tr[data-cg-model="aaaaaaaaaaaaaaaa"] [data-delete="cg-model"]',
                   'CG model deleted: OM Martini 3 (paper A). Runs that already consumed it keep their copy.')
    method, path, body = captured['requests'][-1]
    assert (method, path) == ('DELETE', '/api/cg-imports/aaaaaaaaaaaaaaaa')
    assert body == {'confirm': True}
    warning = captured['dialogs'][-1]
    assert 'Delete the imported CG model OM Martini 3 (paper A)?' in warning
    assert 'Runs that already consumed it keep their own staged copy.' in warning
    assert 'The molecule and its AA files stay.' in warning
    expect(page.locator('tr[data-cg-model="aaaaaaaaaaaaaaaa"]')).to_have_count(0)
    assert captured['database_reads'] >= reads_before + 1
    expect(page.locator('#database-counts')).to_contain_text('· 2 CG models')
    assert errors == []
