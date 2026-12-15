"""Database: every molecule, mapping, parameterization and revision, and the one place deletion lives.

The listing and the delete routes are answered from the test so the page's own requests, confirmation text and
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


def database_payload():
    return {
        'molecules': [
            {
                'molecule_id': 'OM', 'name': 'OM', 'kind': 'aa', 'version': 'v1',
                'valid': True, 'missing': False,
                'mappings': [
                    mapping('mapping_candidate_om.json', 'OM database model', 'OM', 'om-model'),
                    mapping('mapping_candidate_om_new.json', 'OM new mapping', 'OM', 'om-new'),
                ],
                'parameterizations': [parameterization('om-model', 2, ['mapping_candidate_om.json'])],
            },
            {
                'molecule_id': 'FC12', 'name': 'FC12', 'kind': 'aa', 'version': 'v1',
                'valid': True, 'missing': False, 'mappings': [], 'parameterizations': [],
            },
            {
                'molecule_id': 'BusyMol', 'name': 'BusyMol', 'kind': 'aa', 'version': 'v1',
                'valid': True, 'missing': False,
                'mappings': [mapping('mapping_candidate_busy.json', 'Busy mapping', 'BusyMol', 'busy-model')],
                'parameterizations': [parameterization('busy-model', 1, ['mapping_candidate_busy.json'],
                                                      busy=True, numbers=(1,))],
            },
        ],
        'unattached': [
            parameterization('orphan-record', 1, [], numbers=(1,)),
        ],
        'totals': {'molecules': 3, 'mappings': 3, 'parameterizations': 3, 'revisions': 4},
    }


def recount(data):
    params = [item for group in data['molecules'] for item in group['parameterizations']]
    params += list(data['unattached'])
    data['totals'] = {
        'molecules': len(data['molecules']),
        'mappings': sum(len(group['mappings']) for group in data['molecules']),
        'parameterizations': len(params),
        'revisions': sum(len(item['revisions']) for item in params),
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


def install_database(page, data):
    """Answer the database route and implement the three delete routes over one mutable payload."""
    captured = {'requests': [], 'dialogs': []}

    def database(route):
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

    page.route(re.compile(r'/api/parameterization/database$'), database)
    page.route(re.compile(r'/api/bonded-parameterizations/'), bonded)
    page.route(re.compile(r'/api/mappings/drafts/'), mapping_delete)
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
    expect(page.locator('#database-counts')).to_have_text('3 molecules · 3 mappings · 3 parameterizations · 4 revisions')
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

    # A busy parameterization disables all three delete controls, with the reason in each title.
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

    assert captured['requests'] == []
    assert len(captured['dialogs']) == 1
    assert 'Delete the parameterization om-model' in captured['dialogs'][0]
    expect(page.locator('[data-parameterization="om-model"]')).to_have_count(1)
    assert errors == []
