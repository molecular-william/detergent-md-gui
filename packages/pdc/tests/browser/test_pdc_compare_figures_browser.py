"""Compare runs with seed ensembles: the summary, the tail-minus-head peak and the static matplotlib figure.

The fixture states two DDM ensembles (one seed with two runs, one seed with one) and an OG run with no seed, so one
detergent appears twice (one colour, two ensembles) and a run without a seed is an ensemble of one. Both routes are
stubbed with the reviewed contract, which lets this file prove the page's own paths before the figure producer lands.
"""
from __future__ import annotations

import base64
import re
from urllib.parse import parse_qs, urlsplit

import pytest
from playwright.sync_api import expect

from tests.harness import browser

PANEL = '/protein-detergent/compare'
PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=')

JOBS = [
    {'id': 'run-a0', 'run_type': 'pdc', 'status': 'completed', 'label': 'DDM_2ydo_192_seedA',
     'molecule_id': 'DDM', 'detergent': 'DDM', 'seed_run_id': 'run-a0',
     'protein': 'workspace/dashboard/proteins/2ydo.pdb', 'created': '2026-12-06T00:00:00+00:00',
     'analyses': [{'kind': 'pdc-structure', 'status': 'completed'}]},
    {'id': 'run-a1', 'run_type': 'pdc', 'status': 'completed', 'label': 'DDM_2ydo_192_seedA-2',
     'molecule_id': 'DDM', 'detergent': 'DDM', 'seed_run_id': 'run-a0',
     'protein': 'workspace/dashboard/proteins/2ydo.pdb', 'created': '2026-12-05T00:00:00+00:00',
     'analyses': [{'kind': 'pdc-structure', 'status': 'completed'}]},
    {'id': 'run-b0', 'run_type': 'pdc', 'status': 'completed', 'label': 'DDM_2ydo_144_seedB',
     'molecule_id': 'DDM', 'detergent': 'DDM', 'seed_run_id': 'run-b0',
     'protein': 'workspace/dashboard/proteins/2ydo.pdb', 'created': '2026-12-04T00:00:00+00:00',
     'analyses': [{'kind': 'pdc-structure', 'status': 'completed'}]},
    {'id': 'run-c0', 'run_type': 'pdc', 'status': 'completed', 'label': 'OG_2ydo_123_libconf_500ns-1',
     'molecule_id': 'OG', 'detergent': 'OG', 'seed_run_id': None,
     'protein': 'workspace/dashboard/proteins/2ydo.pdb', 'created': '2026-12-03T00:00:00+00:00',
     'analyses': [{'kind': 'pdc-structure', 'status': 'completed'}]},
]

PALETTES = {
    'detergent': {'DDM': '#2455b0', 'DM': '#c98a1f', 'OG': '#2f7d5b', 'NG': '#7a4fa0', 'other': '#8a94a6'},
}

#: One row per run. The two peaks are the strongest-shell positions the record states; the page reports the tail's
#: minus the head's: a0 and a1 -0.5, b0 -0.4, c0 -0.5 nm.
RUNS = {
    'run-a0': {'detergent': 'DDM', 'seed': 'run-a0', 'rg': 4.70, 'aggregation': 192,
               'head_peak': 2.6, 'tail_peak': 2.1,
               'contacts': {'protein': 27.6, 'protein_tail': 30.9},
               'energy': {'water': -20.0, 'detergent': -340.0, 'protein': 5.0}},
    'run-a1': {'detergent': 'DDM', 'seed': 'run-a0', 'rg': 4.90, 'aggregation': 190,
               'head_peak': 2.7, 'tail_peak': 2.2,
               'contacts': {'protein': 27.8, 'protein_tail': 31.1},
               'energy': {'water': -22.0, 'detergent': -320.0, 'protein': 7.0}},
    'run-b0': {'detergent': 'DDM', 'seed': 'run-b0', 'rg': 4.60, 'aggregation': 144,
               'head_peak': 2.4, 'tail_peak': 2.0,
               'contacts': {'protein': 24.0, 'protein_tail': 25.0},
               'energy': {'water': -10.0, 'detergent': -200.0, 'protein': 3.0}},
    'run-c0': {'detergent': 'OG', 'seed': None, 'rg': 3.95, 'aggregation': 123,
               'head_peak': 2.8, 'tail_peak': 2.3,
               'contacts': {'protein': 20.0, 'protein_tail': 21.0},
               'energy': {'water': -8.0, 'detergent': -150.0, 'protein': 2.0}},
}


#: The two runs of the `run-a0` seed family publish a protein-motion record, so that family opens the Convergence tab;
#: the seed with one selected run and the seedless OG run do not.
DYNAMICS = {
    'run-a0': {'attempt': '0002-20261206', 'published': True, 'protein_present': True,
               'rmsd_nm': {'mean': 0.30, 'max': 0.42}, 'rmsf_nm': {'mean': 0.15, 'max': 0.31},
               'pca': {'components': 8, 'fraction': [0.38] + [0.08] * 7,
                       'cumulative': [0.38, 0.46, 0.54, 0.62, 0.70, 0.78, 0.85, 0.91]}},
    'run-a1': {'attempt': '0003-20261206', 'published': True, 'protein_present': True,
               'rmsd_nm': {'mean': 0.40, 'max': 0.52}, 'rmsf_nm': {'mean': 0.25, 'max': 0.44},
               'pca': {'components': 8, 'fraction': [0.42] + [0.07] * 7,
                       'cumulative': [0.42, 0.49, 0.56, 0.63, 0.70, 0.77, 0.84, 0.90]}},
}


def curve(second, label, peak, height):
    """One RDF curve with a single strongest shell at `peak`, on the record's own 0.1 nm grid."""
    radii = [round(index * 0.1, 2) for index in range(31)]
    values = [0.0] * len(radii)
    values[min(range(len(radii)), key=lambda index: abs(radii[index] - peak))] = height
    return {'first': 'protein', 'second': second, 'first_label': 'receptor COM', 'second_label': label,
            'r_nm': radii, 'g': values}


def row(run_id):
    spec = RUNS[run_id]
    job = next(entry for entry in JOBS if entry['id'] == run_id)
    pairs = [
        {'label': 'Receptor – water', 'first': 'protein', 'second': 'water',
         'total_mean_kj_mol': spec['energy']['water'], 'total_sem_kj_mol': 1.0},
        {'label': 'Receptor – detergent', 'first': 'protein', 'second': 'detergent',
         'lj_sr_mean_kj_mol': -1000.0, 'lj_sr_sem_kj_mol': 11.0, 'coul_sr_mean_kj_mol': -400.0,
         'coul_sr_sem_kj_mol': 4.0, 'total_mean_kj_mol': spec['energy']['detergent'], 'total_sem_kj_mol': 12.0},
        {'label': 'Receptor – receptor', 'first': 'protein', 'second': 'protein',
         'total_mean_kj_mol': spec['energy']['protein'], 'total_sem_kj_mol': 0.5},
    ]
    return {
        'run': run_id, 'label': job['label'], 'detergent': spec['detergent'], 'seed_run_id': spec['seed'],
        'family_key': (f"seed:{spec['seed']}" if spec['seed'] else f'run:{run_id}'),
        'aggregation_number': spec['aggregation'],
        'protein': '2ydo', 'leg': {'name': 'CG extension MD', 'stage': '08_extension'},
        'attempt': '0007-20261206', 'frames': 395,
        'dynamics': DYNAMICS.get(run_id),
        'thresholds': {'contact_nm': 0.6, 'water_cutoff_nm': 0.6, 'rdf_bin_nm': 0.05, 'rdf_rmax_nm': 6.3},
        'contacts': {'groups': [
            {'first': 'protein', 'second': 'head', 'unit': 'molecules', 'mean': spec['contacts']['protein'], 'sem': 2.0},
            {'first': 'protein', 'second': 'tail', 'unit': 'molecules', 'mean': spec['contacts']['protein_tail'],
             'sem': 2.2},
            {'first': 'water', 'second': 'head', 'unit': 'bead pairs', 'mean': 5000.0, 'sem': 60.0},
            {'first': 'water', 'second': 'tail', 'unit': 'bead pairs', 'mean': 450.0, 'sem': 25.0},
        ]},
        'rdf': [curve('head', 'head COM', spec['head_peak'], 3.0),
                curve('tail', 'tail (TAIL1)', spec['tail_peak'], 6.0)],
        'energy': {'attempt': '0003-20261205', 'pairs': pairs},
        'sasa': {'hydrophilic': {'mean': 75.6, 'sem': 0.5}, 'hydrophobic': {'mean': 41.4, 'sem': 1.0}},
        'shape': {'rg': {'mean': spec['rg'], 'sem': 0.15},
                  'asphericity': {'mean': 16.7, 'sem': 1.3},
                  'relative_shape_anisotropy': {'mean': 0.27, 'sem': 0.03},
                  'subject': 'every detergent bead in the sample'},
        'aggregation': {'largest_mean': 43.0, 'cluster_count_mean': 13.8, 'free_mean': 80.0},
        'comparability': {'ok': True, 'reasons': []},
    }


def groups_for(rows):
    groups = {}
    for entry in rows:
        seed = entry.get('seed_run_id')
        key = f'seed:{seed}' if seed else f"run:{entry['run']}"
        if key not in groups:
            groups[key] = {'key': key, 'seed_run_id': seed, 'detergent': entry['detergent'],
                           'label': (f"{entry['detergent']} · seed {seed}" if seed else entry['label']),
                           'member_ids': [], 'n': 0}
        groups[key]['member_ids'].append(entry['run'])
        groups[key]['n'] += 1
    return list(groups.values())


def answer(ids):
    rows = [row(run_id) for run_id in ids if run_id in RUNS]
    return {'runs': rows, 'groups': groups_for(rows), 'palettes': PALETTES, 'limits': {'runs': 60, 'ensembles': 12}}


def open_compare(live_page):
    """Open the tab, then tick all three rail entries: the first paint selects nothing."""
    page, errors = live_page
    state = {'requested': [], 'figures': []}

    def compare_route(route):
        query = parse_qs(urlsplit(route.request.url).query)
        ids = [run_id for run_id in (query.get('runs') or [''])[0].split(',') if run_id]
        state['requested'].append(ids)
        route.fulfill(json=answer(ids))

    def figure_route(route):
        state['figures'].append(route.request.post_data_json or {})
        route.fulfill(status=200, body=PNG, content_type='image/png')

    page.route(re.compile(r'/api/jobs(?:\?.*)?$'), lambda route: route.fulfill(json={'jobs': list(JOBS)}))
    page.route(re.compile(r'/api/pdc/compare(?:\?.*)?$'), compare_route)
    page.route(re.compile(r'/api/pdc/compare/figure\.png(?:\?.*)?$'), figure_route)
    page.route(re.compile(r'/api/jobs/[^/]+/analyses(?:\?.*)?$'), lambda route: route.fulfill(json=[]))
    browser.open_panel(page, live_page.base_url, PANEL,
                       ready=lambda opened: expect(opened.locator('#pdc-compare-runs li')).to_have_count(
                           3, timeout=20000))
    boxes = page.locator('#pdc-compare-runs input[type=checkbox]')
    for index in range(boxes.count()):
        boxes.nth(index).check()
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(4, timeout=20000)
    return page, errors, state


def figure_response(response):
    return response.request.method == 'POST' and response.url.endswith('/api/pdc/compare/figure.png')


def wait_for_figure(page):
    page.wait_for_function("() => document.querySelector('#pdc-compare-image')?.naturalWidth > 0", timeout=20000)


def test_the_summary_has_one_row_per_ensemble_with_mean_and_sample_sd(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    rows = page.locator('#pdc-compare-summary tr')
    expect(rows).to_have_count(3)
    summary = page.locator('#pdc-compare-summary').inner_text()
    assert 'DDM · seed run-a0' in summary, summary
    assert 'DDM · seed run-b0' in summary, summary
    assert 'OG_2ydo_123_libconf_500ns-1' in summary, summary
    # Two DDM runs: the mean of 4.70 and 4.90 with the sample SD of those two.
    assert '4.80 ± 0.14' in summary, summary
    # A seed whose only selected run is the seed itself, and a run without a seed: one member, a dash for SD.
    assert '4.60 ± —' in summary, summary
    assert '3.95 ± —' in summary, summary
    counts = [rows.nth(index).locator('td').nth(1).inner_text() for index in range(3)]
    assert counts == ['2', '1', '1'], counts
    assert errors == [], errors


def test_the_peak_table_prints_the_raw_tail_head_distance(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    with page.expect_response(figure_response) as info:
        page.click('.pdc-compare-kind[data-chart="rdf"]')
    body = info.value.request.post_data_json
    assert body['chart'] == 'rdf' and 'rdf_pair' not in body, body

    expect(page.locator('.pdc-compare-density-table tbody tr')).to_have_count(3)
    peaks = page.locator('.pdc-compare-density-table').inner_text()
    # Tail minus head, in nm: 2.1-2.6 and 2.2-2.7 -> -0.50 ± 0.00; 2.0-2.4 -> -0.40; 2.3-2.8 -> -0.50.
    assert '-0.50 ± 0.00' in peaks, peaks
    assert '-0.40 ± —' in peaks, peaks
    assert re.search(r'-?\d+\.\d{2} ± (?:\d+\.\d{2}|—)', peaks), peaks
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'strongest-shell' in note and 'in nm' in note, note
    assert '6.30 nm' in note, note
    assert 'receptor→head' in note and 'receptor→tail' in note, note
    assert errors == [], errors


def test_the_figure_is_a_png_from_the_post(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    assert state['figures'], 'the page never asked the figure route'
    body = state['figures'][-1]
    assert body['chart'] == 'contacts', body
    assert sorted(body['runs']) == ['run-a0', 'run-a1', 'run-b0', 'run-c0'], body
    image = page.locator('#pdc-compare-image')
    expect(image).to_be_visible()
    assert image.get_attribute('src').startswith('blob:')
    assert page.evaluate("() => document.querySelector('#pdc-compare-image').naturalWidth") > 0
    expect(page.locator('#pdc-compare-png')).to_have_text('Download PNG')
    assert errors == [], errors


def test_a_chart_kind_button_re_requests_the_figure(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    with page.expect_response(figure_response) as info:
        page.click('.pdc-compare-kind[data-chart="shape"]')

    assert info.value.request.post_data_json['chart'] == 'shape', info.value.request.post_data_json
    wait_for_figure(page)
    assert state['figures'][-1]['chart'] == 'shape'
    assert errors == [], errors


def test_the_measured_value_table_feeds_the_energy_figures_measured_map(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    with page.expect_response(figure_response) as first:
        page.click('.pdc-compare-kind[data-chart="energy"]')
    assert first.value.request.post_data_json['chart'] == 'energy'

    fields = page.locator('#pdc-compare-chart input[data-measure]')
    expect(fields).to_have_count(3)
    field = fields.first
    key = field.get_attribute('data-measure')
    field.fill('42')
    with page.expect_response(figure_response) as second:
        field.dispatch_event('change')
    body = second.value.request.post_data_json
    assert body['measured'] == {key: 42}, body
    assert errors == [], errors


def test_the_download_button_saves_the_current_chart(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)
    with page.expect_response(figure_response):
        page.click('.pdc-compare-kind[data-chart="energy"]')
    wait_for_figure(page)

    with page.expect_download() as download:
        page.click('#pdc-compare-png')

    assert download.value.suggested_filename == 'pdc-compare-energy.png'
    assert errors == [], errors


@pytest.mark.parametrize('chart', ['motion', 'convergence'])
def test_the_protein_motion_and_convergence_tabs_request_and_download_their_chart(dashboard, live_page, chart):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    with page.expect_response(figure_response) as info:
        page.click(f'.pdc-compare-kind[data-chart="{chart}"]')
    assert info.value.request.post_data_json['chart'] == chart, info.value.request.post_data_json
    wait_for_figure(page)
    assert state['figures'][-1]['chart'] == chart, state['figures']

    with page.expect_download() as download:
        page.click('#pdc-compare-png')

    assert download.value.suggested_filename == f'pdc-compare-{chart}.png'
    assert errors == [], errors


def test_the_legend_and_rows_are_by_detergent_not_by_run(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    spans = page.locator('#pdc-compare-legend span')
    expect(spans).to_have_count(3)
    text = page.locator('#pdc-compare-legend').inner_text()
    assert text.count('DDM') == 2, text
    assert text.count('OG') == 1, text
    # The two DDM ensembles share the detergent's colour; OG takes its own.
    colours = [page.locator('#pdc-compare-legend i').nth(index).evaluate(
        "element => getComputedStyle(element).backgroundColor") for index in range(3)]
    assert colours[0] == colours[1], colours
    assert colours[0] != colours[2], colours
    assert colours[0] == 'rgb(36, 85, 176)', colours
    assert colours[2] == 'rgb(47, 125, 91)', colours
    assert errors == [], errors
