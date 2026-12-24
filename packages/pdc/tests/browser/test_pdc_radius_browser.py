"""The micelle radius field: shown where it acts, sent only from there, and drawn on the preview's own box.

The field belongs to the empty pre-assembled micelle. With a protein the shell is measured from the protein, and in
self-assembly the cloud settles from a random start; in both the number is only a floor and the field is hidden -- and,
because a hidden control that still posts would let a number the reader cannot see decide the run, it is omitted from
the derive query and the run payload there too.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from dashboard.analysis.runs import structures as pdc_view
from playwright.sync_api import expect

from tests.harness import browser

PROTEIN = 'molecules/1qj8/1qj8.pdb'
TEMPLATE = 'molecules/Swiss-Param/DDM/micelle_template.json'

CATALOG = {
    'templates': [{'id': 'DDM:DDM', 'name': 'DDM skeleton', 'molecule': 'DDM', 'residue': 'DDM',
                   'template': TEMPLATE, 'registered_type': 'registered-template',
                   'files_present': True, 'missing_files': [],
                   'limitations': ['skeleton placeholder template, not a fitted detergent model']}],
    'proteins': [{'id': PROTEIN, 'name': '1qj8', 'path': PROTEIN, 'source': 'packaged',
                  'half_thickness_nm': 1.35}],
    # The adapter's own default: the panel fills the control from this table on mount.
    'defaults': {'radius_nm': 3.0, 'aggregation_number': 150, 'box_margin_nm': 2.0, 'belt_gap_nm': 0.0,
                 'min_body_gap_nm': 0.3, 'belt_axial_window_nm': 0.75, 'belt_vertical_spread_nm': 4.0,
                 'belt_offset_nm': 0.0, 'belt_outlier_distance_nm': 0.75, 'contact_nm': 0.6,
                 'selection_threshold_fraction': 0.1},
    'help': {}, 'help_sources': {},
}


def centres_pdb():
    """A three-centre empty-micelle frame, written by the writer a run's own snapshot goes through."""
    atoms = [{'residue_id': index + 1, 'residue': 'DDM', 'name': f'DD{index + 1:03d}',
              'position': [1.0 * index, 0.0, 0.0]} for index in range(3)]
    return pdc_view.system_pdb(atoms, detergent_residue='DDM', topology=None,
                               title='placement preview (DDM, AN=3, mode=lattice)')


FRAME = centres_pdb()


def answer(radius):
    """The route's answer for one radius: a distinct cell, so the box line says which number was drawn."""
    return {'valid': True, 'reasons': [], 'pdb': FRAME,
            'basis': {'protein': None, 'chains': [], 'template': 'micelle_template.json',
                      'detergent': 'DDM', 'residue': 'DDM', 'mapping': None,
                      'aggregation_number': 3, 'placement_mode': 'lattice', 'seed': 20261013,
                      'beads': 3, 'protein_beads': 0,
                      'box_nm': [6.0 + radius, 7.0 + radius, 8.0 + radius],
                      'clearance_nm': None, 'placement_shape': 'sphere',
                      'shell_radius_nm': radius, 'radius_source': 'floor',
                      'band_radius_nm': None, 'band_radius_min_nm': None, 'band_radius_max_nm': None,
                      'detergent_representation': 'one centre per molecule', 'protein_residues': 0,
                      'protein_structure': None, 'solvent': None,
                      'solvent_reason': 'not drawn: the picture is the dry system the build writes'},
            'cost': {'cg_cached': False, 'coarse_graining_seconds': 0.0, 'detergent_seconds': 0.0,
                     'placement_seconds': 0.0, 'seconds': 0.0, 'cg_bytes': 0, 'cg_key': None}}


def serve(page, requests):
    """The panel's reads, a preview whose cell follows `radius_nm`, and the requests it was asked with."""
    browser.serve_pdc_new_run(page, catalogue=CATALOG, models={'molecule': 'DDM', 'models': []})

    def route_preview(route):
        requests.append(route.request.url)
        query = parse_qs(urlparse(route.request.url).query)
        radius = float((query.get('radius_nm') or ['3.0'])[0])
        route.fulfill(json=answer(radius))

    page.route(re.compile(r'/api/pdc/preview/placement'), route_preview)


def open_panel(page, base_url, *, protein=None):
    opened = browser.open_pdc_new_run(page, base_url, protein=protein)
    page.wait_for_function("() => document.querySelector('#new-run')?.getAttribute('aria-busy') !== 'true'",
                           timeout=30000)
    return opened


def radius_label(page):
    return page.locator('label').filter(has=page.locator('[name=radius_nm]')).first


def capture_queue(page, posted):
    def queue(route):
        if route.request.method != 'POST':
            route.fallback()
            return
        posted.update(route.request.post_data_json or {})
        route.fulfill(status=201, json={'id': 'pdcqueued1', 'run_type': 'pdc'})

    page.route(re.compile(r'^http://127\.0\.0\.1:\d+/$'), queue)
    page.route(re.compile(r'/api/readiness\?'),
               lambda route: route.fulfill(json={'ready': True, 'checks': [], 'blockers': []}))


def test_the_field_is_visible_only_for_the_empty_pre_assembled_micelle(dashboard, live_page):
    page, errors = live_page
    serve(page, [])
    open_panel(page, live_page.base_url)

    expect(radius_label(page)).to_be_visible()
    expect(page.locator('[name=radius_nm]')).to_have_value('3')

    page.locator('#new-protein').select_option(PROTEIN)
    expect(radius_label(page)).to_be_hidden()

    page.locator('#new-protein').select_option('')
    page.locator('#new-placement').select_option('self-assembly')
    expect(radius_label(page)).to_be_hidden()

    page.locator('#new-placement').select_option('lattice')
    expect(radius_label(page)).to_be_visible()
    assert errors == [], errors


def test_the_derive_reads_the_radius_only_where_it_acts_and_the_box_follows(dashboard, live_page):
    page, errors = live_page
    requests = []
    serve(page, requests)
    open_panel(page, live_page.base_url)

    page.locator('.new-pdc-preview-derive').click()
    page.wait_for_function("() => !!document.querySelector('.new-pdc-preview-box')", timeout=30000)
    expect(page.locator('.new-pdc-preview-box')).to_contain_text('9.00 × 10.00 × 11.00 nm')
    assert parse_qs(urlparse(requests[0]).query).get('radius_nm') == ['3'], requests[0]

    # It is a cheap input: changing it re-derives the frame, and the box follows the stated sphere.
    page.locator('[name=radius_nm]').fill('5')
    page.wait_for_function("() => document.querySelectorAll('.new-pdc-preview-box')"
                           ".length && document.querySelector('.new-pdc-preview-box')"
                           ".textContent.includes('11.00 × 12.00 × 13.00')", timeout=30000)
    assert parse_qs(urlparse(requests[-1]).query).get('radius_nm') == ['5'], requests

    # A protein build does not send it: the measurement decides and a hidden value must not act.
    page.locator('#new-protein').select_option(PROTEIN)
    with page.expect_request(re.compile(r'/api/pdc/preview/placement')) as captured:
        page.locator('.new-pdc-preview-derive').click()
    assert 'radius_nm' not in parse_qs(urlparse(captured.value.url).query), captured.value.url

    # Nor does self-assembly, where the cloud settles from a random start.
    page.locator('#new-protein').select_option('')
    page.locator('#new-placement').select_option('self-assembly')
    with page.expect_request(re.compile(r'/api/pdc/preview/placement')) as captured:
        page.locator('.new-pdc-preview-derive').click()
    assert 'radius_nm' not in parse_qs(urlparse(captured.value.url).query), captured.value.url
    assert errors == [], errors


def test_the_run_payload_carries_the_radius_for_the_empty_pre_assembled_micelle(dashboard, live_page):
    page, errors = live_page
    posted = {}
    serve(page, [])
    capture_queue(page, posted)
    open_panel(page, live_page.base_url)

    page.locator('[name=radius_nm]').fill('5')
    page.locator('[name=pdc_seed]').fill('20261013')
    page.locator('[name=pdc_seed]').press('Tab')
    expect(page.locator('#start-run')).to_be_enabled()
    page.locator('#start-run').click()

    expect(page.locator('#notice')).to_contain_text('Run queued.', timeout=30000)
    assert posted.get('radius_nm') == 5, posted
    assert errors == [], errors


def test_a_protein_run_or_self_assembly_omits_a_hidden_radius(dashboard, live_page):
    page, errors = live_page
    posted = {}
    serve(page, [])
    capture_queue(page, posted)
    open_panel(page, live_page.base_url)

    # A value the reader can no longer see: it stays in the control but must not reach the run.
    page.locator('[name=radius_nm]').fill('8')
    page.locator('#new-protein').select_option(PROTEIN)
    page.locator('[name=pdc_seed]').fill('20261013')
    page.locator('[name=pdc_seed]').press('Tab')
    expect(page.locator('#start-run')).to_be_enabled()
    page.locator('#start-run').click()

    expect(page.locator('#notice')).to_contain_text('Run queued.', timeout=30000)
    assert 'radius_nm' not in posted, posted
    assert errors == [], errors


def test_a_self_assembled_run_omits_a_hidden_radius(dashboard, live_page):
    page, errors = live_page
    posted = {}
    serve(page, [])
    capture_queue(page, posted)
    open_panel(page, live_page.base_url)

    page.locator('[name=radius_nm]').fill('8')
    page.locator('#new-placement').select_option('self-assembly')
    page.locator('[name=pdc_seed]').fill('20261013')
    page.locator('[name=pdc_seed]').press('Tab')
    expect(page.locator('#start-run')).to_be_enabled()
    page.locator('#start-run').click()

    expect(page.locator('#notice')).to_contain_text('Run queued.', timeout=30000)
    assert 'radius_nm' not in posted, posted
    assert errors == [], errors
