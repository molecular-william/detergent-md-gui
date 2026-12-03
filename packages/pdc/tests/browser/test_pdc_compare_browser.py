"""The Compare runs tab: the rail, the conditions table and the contacts panels, read from the compare route.

`GET /api/pdc/compare` is intercepted: a published analysis attempt is an immutable directory the worker writes, so
what this tab owes a reader is the render, the states and the requests it makes. The mock holds the reviewed contract
(one assembled row per run plus the palette book); `GET /api/jobs` answers the run list the rail filters.
"""
from __future__ import annotations

import re
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect

from tests.harness import browser

PANEL = '/protein-detergent/compare'
RUNS = '/protein-detergent/runs'
FLAGGED = 'run-c4'

JOBS = [
    {'id': 'run-c0', 'run_type': 'pdc', 'status': 'completed', 'label': 'DDM_2ydo_192_libconf_500ns-5',
     'molecule_id': 'DDM', 'detergent': 'DDM', 'protein': 'workspace/dashboard/proteins/2ydo.pdb',
     'created': '2026-11-30T00:00:00+00:00'},
    {'id': 'run-c1', 'run_type': 'pdc', 'status': 'completed', 'label': 'OG_2ydo_123_libconf_500ns-4',
     'molecule_id': 'OG', 'detergent': 'OG', 'protein': 'workspace/dashboard/proteins/2ydo.pdb',
     'created': '2026-11-29T00:00:00+00:00'},
    {'id': 'run-c2', 'run_type': 'pdc', 'status': 'completed', 'label': 'DM_2ydo_144_libconf_500ns-2',
     'molecule_id': 'DDM', 'detergent': 'DM', 'protein': 'workspace/dashboard/proteins/2ydo.pdb',
     'created': '2026-11-28T00:00:00+00:00'},
    {'id': 'run-c3', 'run_type': 'pdc', 'status': 'completed', 'label': 'NG_2ydo_155_libconf_500ns-5',
     'molecule_id': 'NG', 'detergent': 'NG', 'protein': 'workspace/dashboard/proteins/2ydo.pdb',
     'created': '2026-11-27T00:00:00+00:00'},
    {'id': FLAGGED, 'run_type': 'pdc', 'status': 'completed', 'label': 'OG_micelle_123_1conf_500ns-3',
     'molecule_id': 'OG', 'detergent': 'OG', 'protein': '',
     'created': '2026-11-26T00:00:00+00:00'},
    {'id': 'run-running', 'run_type': 'pdc', 'status': 'running', 'label': 'DDM_2ydo_192_libconf_500ns-6',
     'molecule_id': 'DDM', 'detergent': 'DDM', 'protein': 'workspace/dashboard/proteins/2ydo.pdb',
     'created': '2026-11-25T00:00:00+00:00'},
    {'id': 'run-cg', 'run_type': 'cg', 'status': 'completed', 'label': 'a CG run',
     'molecule_id': 'DDM', 'created': '2026-11-24T00:00:00+00:00'},
]

PALETTES = {
    'detergent': {'DDM': '#2455b0', 'DM': '#c98a1f', 'OG': '#2f7d5b', 'NG': '#7a4fa0', 'other': '#8a94a6'},
    'tab10': ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd', '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22',
              '#17becf'],
    'deep': ['#4c72b0', '#dd8452', '#55a868', '#c44e52', '#8172b3', '#937860', '#da8bc3', '#8c8c8c', '#ccb974',
             '#64b5cd'],
    'colorblind': ['#0173b2', '#de8f05', '#029e73', '#d55e00', '#cc78bc', '#ca9161', '#fbafe4', '#949494', '#ece133',
                   '#56b4e9'],
    'tab20': ['#1f77b4', '#aec7e8', '#ff7f0e', '#ffbb78', '#2ca02c', '#98df8a', '#d62728', '#ff9896', '#9467bd',
              '#c5b0d5'],
    'muted': ['#4878d0', '#ee854a', '#6acc64', '#d65f5f', '#956cb4', '#8c613c', '#dc7ec0', '#797979', '#d5bb67',
              '#82c6e2'],
    'bright': ['#023eff', '#ff7c00', '#1ac938', '#e8000b', '#8b2be2', '#9f4800', '#f14cc1', '#a3a3a3', '#ffc400',
               '#00d7ff'],
    'pastel': ['#a1c9f4', '#ffb482', '#8de5a1', '#ff9f9b', '#d0bbff', '#debb9b', '#fab0e4', '#cfcfcf', '#fffea3',
               '#b9f2f0'],
    'dark': ['#001c7f', '#b1400d', '#12711c', '#8c0800', '#591e71', '#592f0d', '#a23582', '#3c3c3c', '#b8850a',
             '#006374'],
}


def row(run_id, *, jobs=None, contact=0.6, reasons=None, attempt='0007-20261130'):
    """One assembled run, shaped exactly as the reviewed contract says."""
    run = next(entry for entry in (jobs if jobs is not None else JOBS) if entry['id'] == run_id)
    return {
        'run': run_id, 'label': run['label'], 'detergent': run['detergent'],
        'aggregation_number': 192 if run['detergent'] == 'DDM' else 123,
        'protein': '2ydo' if run['protein'] else '',
        'leg': {'name': 'CG extension MD', 'stage': '08_extension'},
        'attempt': attempt,
        'frames': 395,
        'thresholds': {'contact_nm': contact, 'water_cutoff_nm': contact, 'rdf_bin_nm': 0.05, 'rdf_rmax_nm': 6.39},
        'contacts': {'groups': [
            {'first': 'protein', 'second': 'head', 'unit': 'molecules', 'mean': 27.6, 'sem': 2.2},
            {'first': 'protein', 'second': 'tail', 'unit': 'molecules', 'mean': 30.9, 'sem': 2.5},
            {'first': 'water', 'second': 'head', 'unit': 'bead pairs', 'mean': 5219.7, 'sem': 63.0},
            {'first': 'water', 'second': 'tail', 'unit': 'bead pairs', 'mean': 458.0, 'sem': 30.0},
        ]},
        'comparability': {'ok': not reasons, 'reasons': list(reasons or [])},
    }


def answer(ids, jobs=None):
    return {'runs': [row(run_id, jobs=jobs, contact=0.7, reasons=[
        'contact cutoff 0.7 nm differs from 0.6 nm']) if run_id == FLAGGED else row(run_id, jobs=jobs)
        for run_id in ids], 'palettes': PALETTES, 'limits': {'runs': 12}}


def open_compare(live_page, *, jobs=None):
    page, errors = live_page
    state = {'requested': []}

    def compare_route(route):
        query = parse_qs(urlsplit(route.request.url).query)
        ids = [run_id for run_id in (query.get('runs') or [''])[0].split(',') if run_id]
        state['requested'].append(ids)
        route.fulfill(json=answer(ids, jobs))

    page.route(re.compile(r'/api/jobs(?:\?.*)?$'),
               lambda route: route.fulfill(json={'jobs': list(jobs if jobs is not None else JOBS)}))
    page.route(re.compile(r'/api/pdc/compare(?:\?.*)?$'), compare_route)
    browser.open_panel(page, live_page.base_url, PANEL,
                       ready=lambda opened: expect(opened.locator('#pdc-compare-conditions tr')).to_have_count(
                           min(4, len(jobs if jobs is not None else JOBS)), timeout=20000))
    return page, errors, state


def rail_rows(page):
    return page.locator('#pdc-compare-runs li')


def test_compare_is_a_subtab_of_the_workspace_and_its_panel_opens(dashboard, live_page):
    page, errors, state = open_compare(live_page)

    expect(page.locator('#subtabs a[href="/protein-detergent/compare"]')).to_have_count(1)
    expect(page.locator('#compare')).to_be_visible()
    assert errors == [], errors


def test_the_rail_offers_only_completed_protein_detergent_runs(dashboard, live_page):
    page, errors, state = open_compare(live_page)

    expect(rail_rows(page)).to_have_count(5)
    text = page.locator('#pdc-compare-runs').inner_text()
    assert 'DDM_2ydo_192_libconf_500ns-5' in text and 'OG_micelle_123_1conf_500ns-3' in text, text
    assert 'DDM_2ydo_192_libconf_500ns-6' not in text, 'a running run is not offered'
    assert 'a CG run' not in text, 'the tab is protein-detergent only'
    assert errors == [], errors


def test_the_default_selection_reads_four_runs_and_draws_two_unit_separated_panels(dashboard, live_page):
    page, errors, state = open_compare(live_page)

    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(4)
    assert state['requested'], 'the page never asked the compare route'
    assert len(state['requested'][-1]) == 4, state['requested']
    expect(page.locator('#pdc-compare-chart svg[role="img"]')).to_have_count(2)
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'bead pairs' in note.lower() or 'molecules' in note.lower(), note
    attempts = page.locator('#pdc-compare-conditions').inner_text()
    assert '0007-20261130' in attempts, 'the conditions table prints the attempt id'
    assert errors == [], errors


def test_a_flagged_run_is_hatched_named_and_kept_out_of_the_ranking(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    page.locator('#pdc-compare-runs input[type=checkbox]').nth(4).check()
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(5)

    conditions = page.locator('#pdc-compare-conditions').inner_text()
    assert 'not comparable' in conditions.lower() or 'differs' in conditions.lower(), conditions
    hatched = page.locator('#pdc-compare-chart rect[fill^="url("]')
    assert hatched.count() > 0, 'a flagged run is drawn hatched'
    titles = page.locator('#pdc-compare-chart title').all_text_contents()
    assert any(FLAGGED in title or 'differs' in title for title in titles), titles
    assert errors == [], errors


def test_the_palette_menu_recolours_the_series(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    bars = page.locator('#pdc-compare-chart rect[fill^="#"]:not([fill="#fff"])')
    before = bars.first.get_attribute('fill')

    page.select_option('#pdc-compare-palette', 'colorblind')

    expect(bars.first).to_have_attribute('fill', PALETTES['colorblind'][0])
    assert before != PALETTES['colorblind'][0], 'the default detergent colour must differ from a preset pick'
    assert errors == [], errors


def test_the_default_selection_prefers_runs_that_already_hold_a_published_analysis(dashboard, live_page):
    """The first paint shows a comparison, not three "no published analysis" rows: the newest two runs have no
    completed pdc-structure, so the older four that do are selected instead."""
    jobs = [
        {**JOBS[0], 'id': 'run-new-1', 'label': 'newest run, no analysis', 'created': '2026-12-02T00:00:00+00:00',
         'analyses': []},
        {**JOBS[0], 'id': 'run-new-2', 'label': 'second newest, no analysis',
         'created': '2026-12-01T00:00:00+00:00', 'analyses': [{'kind': 'pdc-structure', 'status': 'failed'}]},
        {**JOBS[1], 'id': 'run-old-1', 'label': 'analysed one', 'created': '2026-11-30T00:00:00+00:00',
         'analyses': [{'kind': 'pdc-structure', 'status': 'completed'}]},
        {**JOBS[2], 'id': 'run-old-2', 'label': 'analysed two', 'created': '2026-11-29T00:00:00+00:00',
         'analyses': [{'kind': 'pdc-structure', 'status': 'completed'}]},
        {**JOBS[3], 'id': 'run-old-3', 'label': 'analysed three', 'created': '2026-11-28T00:00:00+00:00',
         'analyses': [{'kind': 'pdc-structure', 'status': 'completed'}]},
        {**JOBS[4], 'id': 'run-old-4', 'label': 'analysed four', 'created': '2026-11-27T00:00:00+00:00',
         'analyses': [{'kind': 'pdc-structure', 'status': 'completed'}]},
    ]
    page, errors, state = open_compare(live_page, jobs=jobs)

    assert sorted(state['requested'][-1]) == ['run-old-1', 'run-old-2', 'run-old-3', 'run-old-4'], state['requested']
    assert errors == [], errors


def test_the_filter_narrows_the_rail(dashboard, live_page):
    page, errors, state = open_compare(live_page)

    page.fill('#pdc-compare-filter', 'OG')

    expect(rail_rows(page)).to_have_count(2)
    assert errors == [], errors
