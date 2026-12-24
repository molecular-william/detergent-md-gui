"""The coverage estimate the panel renders, from the route that computes it.

The estimate is the server's: the panel asks
`GET /api/pdc/proteins/<entry>/encapsulation?molecule_id=<detergent>&aggregation_number=N` and renders what comes
back -- the verdict it implies from the server's own fraction, the numbers, the method the route states and its
caveat -- and when the route refuses, the route's own reason. The panel sizes nothing itself.

The live workspace has no packaged protein entry to size, so the answer is served as a fixture on the route, not
read from the developer's workspace: the panel's contract is with the route's response, and that is what these
tests pin by hand.
"""
import re
from urllib.parse import unquote, urlsplit

from playwright.sync_api import expect

from tests.harness import browser

# The catalogue and the mapping list the panel reads: one protein and one saved mapping, so both questions the
# route needs can be asked.
PROTEIN = {'id': 'molecules/1qj8/1qj8.pdb', 'name': '1qj8', 'path': 'molecules/1qj8/1qj8.pdb',
           'source': 'packaged', 'half_thickness_nm': 1.35}
CATALOG = {'templates': [{'id': 'DDM:DDM', 'name': 'DDM skeleton', 'molecule': 'DDM', 'residue': 'DDM',
                          'template': 'molecules/Swiss-Param/DDM/micelle_template.json',
                          'registered_type': 'registered-template', 'files_present': True, 'missing_files': [],
                          'limitations': ['skeleton placeholder template, not a fitted detergent model']}],
           'proteins': [PROTEIN],
           'defaults': {'aggregation_number': 150, 'assessment_ns': 100, 'extension_ns': 900, 'salt_molar': 0.15,
                        'box_margin_nm': 2.0, 'contact_nm': 0.6,
                        'selection_threshold_fraction': 0.1}}
MAPPING_FILE = 'mapping_candidate_fixture.json'
#: One model, as `/api/pdc/models` answers: a saved mapping and what it carries. The server has already joined the
#: parameterization and written the label, so a stub without a label offers nothing to choose.
MODELS = {'molecule': 'DDM', 'models': [{'file': MAPPING_FILE, 'name': 'DDM draft', 'beads': 11,
                                         'content_hash': 'ab' * 32, 'fitted': None,
                                         'label': 'DDM draft · 11 beads · derived terms'}]}

METHOD = ('Flat-area estimate from the deposited structure, no simulation. Per-atom solvent-accessible area by '
          'Shrake-Rupley (biotite.structure.sasa), summed over the transmembrane slab, divided by the hemispheric '
          'area of the detergent\u2019s free-end tail beads.')
#: The short form the panel's bubble shows, beside the long method above: the panel reads the summary, the route keeps
#: the full statement for anyone checking the number.
SUMMARY = ('Apolar area of the transmembrane slab divided by the hemispheric area of one detergent\u2019s free-end '
           'tail beads (2 * pi * sum r^2, each r from its Martini 3 size class). No simulation.')
CAVEAT = ('This is a sizing aid and not a verdict: it treats the protein as a flat surface, with no curvature, '
          'packing or shape, so it says the requested count is roughly the right order and never that the micelle '
          'forms.')

# The three refusals the route states, each in the route's own words.
REFUSALS = {
    'membrane': "1qj8 states no membrane annotation, so it has no transmembrane slab to size a belt against",
    'mapping': "DDM has no saved CG mapping, so its free-end tail beads -- and with them the area one detergent "
               "covers -- cannot be resolved",
    'coverage': 'the saved mapping mapping_candidate_fixture.json has no coverage area this can size: the detergent '
                'mapping has no free-end tail bead: every tail bead is bonded to more than one partner, so the '
                'area one detergent covers cannot be read',
}


def estimate_body(requested=150, fraction=0.797, needed=188.2):
    """A response shaped as the route answers, with numbers chosen so the formatting is checkable by hand."""
    return {'protein': {'name': '1qj8', 'id': PROTEIN['id'], 'source': 'packaged', 'half_thickness_nm': 1.35},
            'molecule_id': 'DDM', 'mappings': [MAPPING_FILE],
            'slab': {'axis': 'z', 'centre_nm': 0.0, 'half_thickness_nm': 1.35},
            'atoms': 1200, 'apolar_area_nm2': 41.2, 'coverage_area_nm2': 0.4378,
            'coverage_radii_nm': [0.264], 'tail_ends': 1,
            'requested': requested, 'needed': needed, 'fraction': fraction,
            'method': METHOD, 'method_summary': SUMMARY, 'caveat': CAVEAT}


def serve(page, body, catalog=None):
    """The reads the panel makes before it can ask, and the route under test.

    `body` handles every encapsulation request, so a case can answer 200, answer a refusal, or hold the request and
    fulfil it later in an order of its own choosing.
    """
    browser.serve_pdc_new_run(page, catalogue=catalog or CATALOG, models=MODELS)
    page.route(re.compile(r'/encapsulation'), body)


def open_panel(page, base_url, *, protein=PROTEIN['id']):
    return browser.open_pdc_new_run(page, base_url, protein=protein)


def move_count(page, value):
    """Move the count, which is how a reader changes the question while an answer is in flight.

    The count is a number input now -- the coarse range slider went in T10 -- and the panel re-asks the estimate on
    its `input` event, so dispatching one is the same gesture the slider used to make.
    """
    page.evaluate("""value => {
        const count = document.querySelector('#new-count');
        count.value = String(value);
        count.dispatchEvent(new Event('input', {bubbles: true}));
    }""", value)


def test_the_estimate_renders_the_servers_numbers_its_method_and_its_caveat(dashboard, live_page):
    page, errors = live_page
    asked = []

    def answer(route):
        asked.append(route.request.url)
        route.fulfill(json=estimate_body())

    serve(page, answer)
    open_panel(page, live_page.base_url)
    # A detergent with a saved mapping, chosen: the server is the one that resolves it, so this only says the
    # control a reader would set is set.
    page.locator('#new-mapping').select_option(MAPPING_FILE)

    expect(page.locator('.new-pdc-verdict')).to_contain_text('150 detergents cover about 80% of the apolar slab')
    expect(page.locator('.new-pdc-apolar')).to_have_text('41.2 nm²')
    expect(page.locator('.new-pdc-coverage')).to_have_text('0.438 nm²')
    expect(page.locator('.new-pdc-estimate-table')).to_contain_text('Apolar area one detergent covers')
    expect(page.locator('.new-pdc-need')).to_have_text('188 detergents')
    expect(page.locator('.new-pdc-have')).to_have_text('79.7%')
    # The bubble carries the short form; the caveat is the route's own sentence, unchanged.
    expect(page.locator('.new-pdc-method')).to_contain_text('free-end tail bead')
    expect(page.locator('.new-pdc-caveat')).to_contain_text('flat surface')
    expect(page.locator('.new-pdc-shortfall')).to_contain_text('expect bare patches')

    assert asked, 'the panel never asked the route it renders'
    assert 'aggregation_number=150' in asked[-1] and 'molecule_id=DDM' in asked[-1], asked
    # The area comes from the mapping the run will build from, so the selected model travels with every question.
    assert any(f'mapping={MAPPING_FILE}' in url for url in asked), asked
    assert 'not built' not in page.locator('#new-belt-block').inner_text(), 'the retired sentence is still on the panel'
    assert errors == [], errors


def test_a_count_that_covers_the_slab_says_so_and_asks_for_nothing_more(dashboard, live_page):
    page, errors = live_page
    serve(page, lambda route: route.fulfill(json=estimate_body(requested=150, fraction=1.2, needed=125.0)))
    open_panel(page, live_page.base_url)

    expect(page.locator('.new-pdc-verdict')).to_have_text('150 detergents cover the apolar slab (120%).')
    expect(page.locator('.new-pdc-verdict')).to_have_class(re.compile(r'\benough\b'))
    expect(page.locator('.new-pdc-shortfall')).to_have_text('')
    assert errors == [], errors


def test_every_refusal_renders_the_servers_own_reason_and_never_a_blank_block(dashboard, live_page):
    page, errors = live_page
    served = {'body': {'error': REFUSALS['membrane']}}
    serve(page, lambda route: route.fulfill(status=400, json=served['body']))
    open_panel(page, live_page.base_url)

    verdict = page.locator('.new-pdc-verdict')
    expect(verdict).to_contain_text(REFUSALS['membrane'])
    assert verdict.inner_text().strip(), 'the refusal left the block blank'
    expect(page.locator('.new-pdc-estimate-table')).to_be_hidden()

    # The route's other two refusals travel the same way: whatever the reason is, those are the words shown, and no
    # number is invented beside them.
    for value, reason in ((200, REFUSALS['mapping']), (250, REFUSALS['coverage'])):
        served['body'] = {'error': reason}
        move_count(page, value)
        expect(verdict).to_contain_text(reason)
        expect(verdict).to_have_class(re.compile(r'\brefused\b'))
        expect(page.locator('.new-pdc-estimate-table')).to_be_hidden()
        assert '%' not in verdict.inner_text(), 'a refused estimate still states a coverage'
    assert errors == [], errors


def test_the_empty_micelle_keeps_the_experimental_number_and_asks_the_route_nothing(dashboard, live_page):
    page, errors = live_page
    asked = []
    serve(page, lambda route: (asked.append(route.request.url), route.fulfill(json=estimate_body()))[1])
    open_panel(page, live_page.base_url, protein=None)

    expect(page.locator('#new-empty-block')).to_be_visible()
    expect(page.locator('#new-belt-block')).to_be_hidden()
    expect(page.locator('.new-pdc-empty-number')).to_have_text('— not recorded yet')
    expect(page.locator('.new-pdc-empty-count')).to_have_text('150')
    assert asked == [], 'an empty micelle has no belt, so no estimate may be asked for'
    assert errors == [], errors


def test_the_servers_answer_stands_for_either_initialisation_style(dashboard, live_page):
    page, errors = live_page
    serve(page, lambda route: route.fulfill(json=estimate_body()))
    open_panel(page, live_page.base_url)

    expect(page.locator('.new-pdc-verdict')).to_contain_text('150 detergents cover about 80%')
    expect(page.locator('.new-pdc-estimate-table')).to_be_visible()

    # Changing the style redraws the review without discarding the route's answer.
    page.locator('#new-placement').select_option('self-assembly')
    expect(page.locator('.new-pdc-verdict')).to_contain_text('150 detergents cover about 80%')
    expect(page.locator('.new-pdc-estimate-table')).to_be_visible()
    assert errors == [], errors


def test_a_catalogue_id_that_is_a_path_is_asked_for_the_way_the_route_reads_it(dashboard, live_page):
    """An imported structure's id is an absolute path, and the route reads it with the leading slash stripped.

    That is also the only spelling the route answers directly: a percent-encoded leading slash decodes to `//` in
    the path, which the server answers with a redirect rather than the estimate.
    """
    page, errors = live_page
    asked = []
    imported = {**PROTEIN, 'id': '/workspace/proteins/1qj8.pdb', 'path': '/workspace/proteins/1qj8.pdb',
                'source': 'imported'}
    serve(page, lambda route: (asked.append(route.request.url), route.fulfill(json=estimate_body()))[1],
          catalog={**CATALOG, 'proteins': [imported]})
    open_panel(page, live_page.base_url, protein=imported['id'])

    expect(page.locator('.new-pdc-verdict')).to_contain_text('150 detergents cover about 80%')
    assert asked, 'the panel never asked the route'
    path = unquote(urlsplit(asked[-1]).path)
    assert path == '/api/pdc/proteins/workspace/proteins/1qj8.pdb/encapsulation', path
    assert errors == [], errors


def test_an_older_answer_never_overwrites_a_newer_one(dashboard, live_page):
    """The reader can move the count while a request is in flight; the last question asked is the one on screen."""
    page, errors = live_page
    held = []
    serve(page, lambda route: held.append(route))
    open_panel(page, live_page.base_url)

    def wait_for_held(count):
        for _ in range(60):
            if len(held) >= count:
                return
            page.wait_for_timeout(100)
        raise AssertionError(f'the panel asked the route {len(held)} times, expected {count}')

    wait_for_held(1)
    move_count(page, 300)
    wait_for_held(2)

    oldest, newest = held[0], held[1]
    assert 'aggregation_number=150' in oldest.request.url, oldest.request.url
    assert 'aggregation_number=300' in newest.request.url, newest.request.url

    # The newer answer is delivered first, the older one second: without a guard the late, stale answer would win.
    newest.fulfill(json=estimate_body(requested=300, fraction=0.9, needed=111.0))
    expect(page.locator('.new-pdc-verdict')).to_contain_text('300 detergents cover about 90%')
    oldest.fulfill(json=estimate_body(requested=150, fraction=0.1, needed=1882.0))
    page.wait_for_timeout(300)

    expect(page.locator('.new-pdc-verdict')).to_contain_text('300 detergents cover about 90%')
    assert '10%' not in page.locator('#new-belt-block').inner_text(), 'the stale answer overwrote the newer one'
    assert errors == [], errors


def test_the_method_lives_in_a_bubble_the_reader_opens_and_closes(dashboard, live_page):
    """The verdict and the table are the answer; the method and its caveat wait behind the info button.

    The bubble is the dashboard's own control: a real button, so it is focusable and announced, its tooltip shows on
    keyboard focus as well as on a click (a tap has no hover), Escape closes it, and the retired `<details>` and the
    static sentence that used to repeat the caveat are gone from the panel. Asserted by visibility, not by text: the
    prose is in the DOM either way.
    """
    page, errors = live_page
    serve(page, lambda route: route.fulfill(json=estimate_body()))
    open_panel(page, live_page.base_url)

    tip = page.locator('.new-pdc-estimate-head .setting-tip')
    button = page.locator('.new-pdc-estimate-head .info-btn')
    expect(page.locator('.new-pdc-verdict')).to_be_visible()
    expect(page.locator('.new-pdc-estimate-table')).to_be_visible()
    expect(tip).to_be_hidden()
    expect(page.locator('.new-pdc-explanation')).to_have_count(0)
    expect(page.locator('.new-pdc-about')).to_have_count(0)

    button.click()
    expect(tip).to_be_visible()
    expect(button).to_have_attribute('aria-expanded', 'true')
    expect(page.locator('.new-pdc-method')).to_contain_text('free-end tail bead')
    expect(page.locator('.new-pdc-caveat')).to_contain_text('flat surface')
    # The number and the verdict stay where they were: the bubble explains them, it is not a second pane.
    expect(page.locator('.new-pdc-verdict')).to_be_visible()
    expect(page.locator('.new-pdc-estimate-table')).to_be_visible()

    # The pointer is parked off the button first: hover shows the tip through CSS, exactly as keyboard focus does, and
    # Escape closes what the reader opened -- it cannot clear a hover that is still there.
    page.mouse.move(0, 0)
    page.keyboard.press('Escape')
    expect(tip).to_be_hidden()
    expect(button).to_have_attribute('aria-expanded', 'false')

    # Keyboard focus alone opens it too: the CSS :focus-within half of the contract, which a mouse-only test misses.
    button.focus()
    expect(tip).to_be_visible()
    # Focus shows the tip without the click state claiming to be open.
    expect(button).to_have_attribute('aria-expanded', 'false')
    assert errors == [], errors
