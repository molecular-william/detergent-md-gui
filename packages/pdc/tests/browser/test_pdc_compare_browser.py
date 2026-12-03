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
PIN_DIRECTORY = 'analyses/pdc-comparison/0002-20261203'
PINNED_DIRECTORY = 'analyses/pdc-comparison/0001-20261203'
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


def row(run_id, *, jobs=None, contact=0.6, reasons=None, attempt='0007-20261130', energy=True, micelle=False,
        rmax=6.3927, energy_total=-1930.0):
    """One assembled run, shaped exactly as the reviewed contract says."""
    run = next(entry for entry in (jobs if jobs is not None else JOBS) if entry['id'] == run_id)
    return {
        'run': run_id, 'label': run['label'], 'detergent': run['detergent'],
        'aggregation_number': 192 if run['detergent'] == 'DDM' else 123,
        'protein': '2ydo' if run['protein'] else '',
        'leg': {'name': 'CG extension MD', 'stage': '08_extension'},
        'attempt': attempt,
        'frames': 395,
        'thresholds': {'contact_nm': contact, 'water_cutoff_nm': contact, 'rdf_bin_nm': 0.05, 'rdf_rmax_nm': rmax},
        'contacts': {'groups': [
            {'first': 'protein', 'second': 'head', 'unit': 'molecules', 'mean': 27.6, 'sem': 2.2},
            {'first': 'protein', 'second': 'tail', 'unit': 'molecules', 'mean': 30.9, 'sem': 2.5},
            {'first': 'water', 'second': 'head', 'unit': 'bead pairs', 'mean': 5219.7, 'sem': 63.0},
            {'first': 'water', 'second': 'tail', 'unit': 'bead pairs', 'mean': 458.0, 'sem': 30.0},
        ]},
        'rdf': [
            {'first': 'protein', 'second': 'head', 'first_label': 'receptor COM', 'second_label': 'head COM',
             'r_nm': [0.05, 0.10, 0.15], 'g': [0.0, 0.4, 1.2]},
            {'first': 'protein', 'second': 'tail', 'first_label': 'receptor COM', 'second_label': 'tail (TAIL1)',
             'r_nm': [0.05, 0.10, 0.15], 'g': [0.0, 0.3, 0.9]},
        ],
        'energy': None if not energy else {'attempt': '0003-20261126', 'pairs': [
            {'label': 'Receptor – detergent', 'first': 'protein', 'second': 'detergent',
             'lj_sr_mean_kj_mol': -1930.0, 'lj_sr_sem_kj_mol': 11.8, 'coul_sr_mean_kj_mol': 0.0,
             'coul_sr_sem_kj_mol': 0.0, 'total_mean_kj_mol': energy_total, 'total_sem_kj_mol': 11.8}]},
        'sasa': None if micelle else {'hydrophilic': {'mean': 75.6, 'sem': 0.5},
                                      'hydrophobic': {'mean': 41.4, 'sem': 1.0}},
        'shape': {'rg': {'mean': 4.73, 'sem': 0.15}, 'asphericity': {'mean': 16.7, 'sem': 1.3},
                  'relative_shape_anisotropy': {'mean': 0.27, 'sem': 0.03},
                  'subject': 'every detergent bead in the sample'},
        'aggregation': {'largest_mean': 43.0, 'cluster_count_mean': 13.8, 'free_mean': 80.0},
        'comparability': {'ok': not reasons, 'reasons': list(reasons or [])},
    }


def answer(ids, jobs=None):
    rows = []
    for index, run_id in enumerate(ids):
        if run_id == FLAGGED:
            rows.append(row(run_id, jobs=jobs, contact=0.7, micelle=True, energy=False,
                            reasons=['contact cutoff 0.7 nm differs from 0.6 nm']))
        else:
            rows.append(row(run_id, jobs=jobs, energy=index != 2, rmax=6.3186 if index == 0 else 6.3927,
                            energy_total=-1930.0 - 40.0 * index))
    return {'runs': rows, 'palettes': PALETTES, 'limits': {'runs': 12}}


def open_compare(live_page, *, jobs=None, pinned=None, record=None):
    page, errors = live_page
    state = {'requested': [], 'pinned': list(pinned or []), 'pinned_body': None, 'pinned_record': record}

    def compare_route(route):
        query = parse_qs(urlsplit(route.request.url).query)
        ids = [run_id for run_id in (query.get('runs') or [''])[0].split(',') if run_id]
        state['requested'].append(ids)
        route.fulfill(json=answer(ids, jobs))

    def analyses_route(route):
        route.fulfill(json=list(state['pinned']))

    def pin_route(route):
        state['pinned_body'] = route.request.post_data_json
        task = {'kind': 'pdc-comparison', 'status': 'queued', 'directory': PIN_DIRECTORY,
                'payload': state['pinned_body']}
        state['pinned'] = [task]
        route.fulfill(status=201, json=task)

    page.route(re.compile(r'/api/jobs(?:\?.*)?$'),
               lambda route: route.fulfill(json={'jobs': list(jobs if jobs is not None else JOBS)}))
    page.route(re.compile(r'/api/pdc/compare(?:\?.*)?$'), compare_route)
    page.route(re.compile(r'/api/jobs/[^/]+/analyses(?:\?.*)?$'), analyses_route)
    page.route(re.compile(r'/api/jobs/[^/]+/pdc-comparison$'), pin_route)
    page.route(re.compile(r'/api/jobs/[^/]+/artifacts/.*/result\.json(?:\?.*)?$'),
               lambda route: route.fulfill(json={'output_directory': 'output'}))
    page.route(re.compile(r'/api/jobs/[^/]+/artifacts/.*/pdc-comparison\.json(?:\?.*)?$'),
               lambda route: route.fulfill(json=state['pinned_record'] or {}))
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


def test_the_radial_distribution_tab_clips_to_the_common_r_max(dashboard, live_page):
    """Different boxes give different r_max (DDM 6.3186 nm, OG 6.3927 nm); the drawn grid must stop at the common
    one, so a curve is never compared past the shortest run's limit."""
    page, errors, state = open_compare(live_page)

    page.click('.pdc-compare-kind[data-chart="rdf"]')

    expect(page.locator('#pdc-compare-chart [data-common-rmax]')).to_have_attribute('data-common-rmax', '6.3186')
    expect(page.locator('#pdc-compare-rdf-pair option')).to_have_count(2)
    expect(page.locator('#pdc-compare-note')).to_contain_text('g·nm')
    assert errors == [], errors


def test_the_energy_tab_plots_the_typed_value_and_prints_an_r2(dashboard, live_page):
    page, errors, state = open_compare(live_page)

    page.click('.pdc-compare-kind[data-chart="energy"]')
    inputs = page.locator('#pdc-compare-chart input[type=number]')
    expect(inputs.first).to_be_visible()
    # The chart re-renders the editor on every change, so each value is typed into the live input and its change
    # dispatched in one step: a locator held across the re-render would act on a detached node.
    for index, value in enumerate(('42', '60', '48')):
        page.evaluate('''([index, value]) => {
          const input = document.querySelectorAll('#pdc-compare-chart input[data-annotation]')[index];
          input.value = value;
          input.dispatchEvent(new Event('change', {bubbles: true}));
        }''', [index, value])

    expect(page.locator('#pdc-compare-chart')).to_contain_text('R²')
    expect(page.locator('#pdc-compare-note')).to_contain_text('no energy record')
    assert errors == [], errors


def test_the_shape_tab_draws_three_panels_and_never_draws_a_zero(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    page.locator('#pdc-compare-runs input[type=checkbox]').nth(4).check()
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(5)

    page.click('.pdc-compare-kind[data-chart="shape"]')

    expect(page.locator('#pdc-compare-chart svg[role="img"]')).to_have_count(3)
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'never zero' in note, note
    sasa_bars = page.locator('#pdc-compare-chart div').nth(2).locator('svg rect')
    assert sasa_bars.count() < 2 * 5, 'the micelle-only run has no protein surface to bar'
    assert errors == [], errors


def test_export_png_downloads_the_current_chart(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    page.click('.pdc-compare-kind[data-chart="distributions"]')

    with page.expect_download() as download:
        page.click('#pdc-compare-png')

    assert download.value.suggested_filename == 'pdc-compare-distributions.png'
    assert errors == [], errors


def test_pinning_posts_the_runs_their_attempts_and_the_view(dashboard, live_page):
    """A pin records exactly what makes the figure reproducible: the selected runs at the attempts the page drew,
    the palette, the active chart and the typed values -- nothing derived."""
    page, errors, state = open_compare(live_page)

    page.click('#pdc-compare-pin')

    expect(page.locator('#pdc-compare-pin-status')).to_contain_text('Pinned as')
    body = state['pinned_body']
    assert [row['run'] for row in body['runs']] == ['run-c0', 'run-c1', 'run-c2', 'run-c3'], body
    assert all(row['attempt'] == '0007-20261130' for row in body['runs']), body
    assert body['palette'] == 'detergent' and body['chart'] == 'contacts', body
    assert body['colours'] == {} and body['annotations'] == {}, body
    expect(page.locator('#pdc-compare-pinned li')).to_have_count(1)
    assert errors == [], errors


def test_a_pinned_comparison_restores_its_runs_palette_and_chart(dashboard, live_page):
    """Restore re-applies the recorded inputs, and says so when a pinned attempt is no longer the newest published
    one -- the record keeps the pinned numbers, the page draws the newest."""
    inputs = {'runs': [{'run': 'run-c0', 'attempt': '0001-20260101'},
                       {'run': 'run-c1', 'attempt': '0001-20260101'}],
              'palette': 'colorblind', 'chart': 'rdf', 'colours': {}, 'annotations': {}}
    pinned = [{'kind': 'pdc-comparison', 'status': 'completed', 'directory': PINNED_DIRECTORY, 'payload': inputs}]
    page, errors, state = open_compare(live_page, pinned=pinned, record={'inputs': inputs})

    page.locator('.pdc-compare-restore').click()

    expect(page.locator('#pdc-compare-palette')).to_have_value('colorblind')
    expect(page.locator('.pdc-compare-kind[data-chart="rdf"]')).to_have_attribute('aria-selected', 'true')
    expect(page.locator('#pdc-compare-pin-status')).to_contain_text('Restored')
    expect(page.locator('#pdc-compare-pin-status')).to_contain_text('newest published attempt')
    assert page.locator('#pdc-compare-runs input[type=checkbox]:checked').count() == 2
    assert errors == [], errors


def test_the_filter_narrows_the_rail(dashboard, live_page):
    page, errors, state = open_compare(live_page)

    page.fill('#pdc-compare-filter', 'OG')

    expect(rail_rows(page)).to_have_count(2)
    assert errors == [], errors
