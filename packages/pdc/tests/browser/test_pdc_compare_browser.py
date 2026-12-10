"""The Compare runs tab: the rail, the ensemble summary, the conditions table and the static figure.

`GET /api/pdc/compare` and `POST /api/pdc/compare/figure.png` are intercepted: a published analysis attempt is an
immutable directory the worker writes, so what this tab owes a reader is the render, the states and the requests it
makes. The mocks hold the reviewed contract (one assembled row per run, the ensemble groups and the palette book), and
the figure route answers a real one-pixel PNG so the page's `<img>` path is exercised, not stubbed inside the page.
"""
from __future__ import annotations

import base64
import json
import re
from urllib.parse import parse_qs, urlsplit

from playwright.sync_api import expect

from tests.harness import browser

PANEL = '/protein-detergent/compare'
PIN_DIRECTORY = 'analyses/pdc-comparison/0002-20261203'
PINNED_DIRECTORY = 'analyses/pdc-comparison/0001-20261203'
RUNS = '/protein-detergent/runs'
FLAGGED = 'run-c4'
#: A real 1×1 PNG: the browser decodes it, so `naturalWidth > 0` proves the blob path works, not just the request.
PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII=')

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

#: A seed checkpoint, two replicas of it and an ordinary single run: the rail folds the two replicas into one entry
#: while the seed and the single stay their own. Four runs, three entries.
SEEDED_JOBS = [
    {'id': 'seed-a', 'run_type': 'pdc', 'status': 'completed', 'label': 'DDM_2ydo_192_seedA',
     'molecule_id': 'DDM', 'detergent': 'DDM', 'protocol_role': 'seed',
     'protein': 'workspace/dashboard/proteins/2ydo.pdb', 'created': '2026-12-02T00:00:00+00:00',
     'analyses': [{'kind': 'pdc-structure', 'status': 'completed',
                           'directory': 'analyses/pdc-structure/0007-20261201'}]},
    {'id': 'rep-a2', 'run_type': 'pdc', 'status': 'completed', 'label': 'DDM_2ydo_192_seedA r2',
     'molecule_id': 'DDM', 'detergent': 'DDM', 'protocol_role': 'replica', 'seed_run_id': 'seed-a',
     'protein': 'workspace/dashboard/proteins/2ydo.pdb', 'created': '2026-12-01T00:00:00+00:00',
     'analyses': [{'kind': 'pdc-structure', 'status': 'completed',
                           'directory': 'analyses/pdc-structure/0007-20261201'}]},
    {'id': 'rep-a1', 'run_type': 'pdc', 'status': 'completed', 'label': 'DDM_2ydo_192_seedA r1',
     'molecule_id': 'DDM', 'detergent': 'DDM', 'protocol_role': 'replica', 'seed_run_id': 'seed-a',
     'protein': 'workspace/dashboard/proteins/2ydo.pdb', 'created': '2026-11-30T00:00:00+00:00',
     'analyses': [{'kind': 'pdc-structure', 'status': 'completed',
                           'directory': 'analyses/pdc-structure/0007-20261201'}]},
    {'id': 'single-1', 'run_type': 'pdc', 'status': 'completed', 'label': 'OG_2ydo_123_libconf_500ns-1',
     'molecule_id': 'OG', 'detergent': 'OG',
     'protein': 'workspace/dashboard/proteins/2ydo.pdb', 'created': '2026-11-29T00:00:00+00:00',
     'analyses': [{'kind': 'pdc-structure', 'status': 'completed',
                           'directory': 'analyses/pdc-structure/0007-20261201'}]},
]

PALETTES = {
    'detergent': {'DDM': '#2455b0', 'DM': '#c98a1f', 'OG': '#2f7d5b', 'NG': '#7a4fa0', 'other': '#8a94a6'},
    'tab10': ['#1f77b4', '#ff7f0e', '#2ca02c', '#d62728', '#9467bd', '#8c564b', '#e377c2', '#7f7f7f', '#bcbd22',
              '#17becf'],
    'deep': ['#4c72b0', '#dd8452', '#55a868', '#c44e52', '#8172b3', '#937860', '#da8bc3', '#8c8c8c', '#ccb974',
             '#64b5cd'],
}

#: The two replicas of `seed-a` publish a protein-motion record, so their family opens the Convergence tab. Nothing else
#: does: a micelle-only or too-short record never opens it, and a single run never does.
DYNAMICS = {
    'rep-a1': {'attempt': '0002-20261201', 'published': True, 'protein_present': True,
               'rmsd_nm': {'mean': 0.30, 'max': 0.42}, 'rmsf_nm': {'mean': 0.15, 'max': 0.31},
               'pca': {'components': 8, 'fraction': [0.38] + [0.10] * 7,
                       'cumulative': [0.38, 0.48, 0.58, 0.68, 0.78, 0.88, 0.94, 0.98]},
               'mobility': {'seed': 11, 'available': 192, 'molecules': [
                   {'name': 'DDM1', 'bead': 'S2B', 'mean_distance_nm': 0.50, 'max_distance_nm': 0.90,
                    'contact_share': 0.25},
                   {'name': 'DDM2', 'bead': 'S2B', 'mean_distance_nm': 0.70, 'max_distance_nm': 1.10,
                    'contact_share': 0.10}]}},
    'rep-a2': {'attempt': '0003-20261202', 'published': True, 'protein_present': True,
               'rmsd_nm': {'mean': 0.40, 'max': 0.52}, 'rmsf_nm': {'mean': 0.25, 'max': 0.44},
               'pca': {'components': 8, 'fraction': [0.42] + [0.08] * 7,
                       'cumulative': [0.42, 0.52, 0.62, 0.72, 0.80, 0.86, 0.90, 0.94]},
               'mobility': {'seed': 12, 'available': 192, 'molecules': [
                   {'name': 'DDM3', 'bead': 'S2B', 'mean_distance_nm': 0.40, 'max_distance_nm': 1.30,
                    'contact_share': 0.55},
                   {'name': 'DDM4', 'bead': 'S2B', 'mean_distance_nm': 0.60, 'max_distance_nm': 1.50,
                    'contact_share': 0.20}]}},
}


def row(run_id, *, jobs=None, contact=0.6, reasons=None, attempt='0007-20261130', energy=True, micelle=False,
        rmax=6.3927, energy_total=-1930.0, seed=None):
    """One assembled run, shaped exactly as the reviewed contract says."""
    run = next(entry for entry in (jobs if jobs is not None else JOBS) if entry['id'] == run_id)
    return {
        'run': run_id, 'label': run['label'], 'detergent': run['detergent'],
        'seed_run_id': seed, 'family_key': f'seed:{seed}' if seed else f'run:{run_id}',
        'aggregation_number': 192 if run['detergent'] == 'DDM' else 123,
        'protein': '2ydo' if run['protein'] else '',
        'leg': {'name': 'CG extension MD', 'stage': '08_extension'},
        'attempt': attempt,
        'frames': 395,
        'dynamics': DYNAMICS.get(run_id),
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
             'r_nm': [0.05, 0.10, 0.15], 'g': [0.0, 1.0, 0.2]},
        ],
        'energy': None if not energy else {'attempt': '0003-20261126', 'pairs': [
            {'label': 'Receptor – water', 'first': 'protein', 'second': 'water',
             'total_mean_kj_mol': -20.0, 'total_sem_kj_mol': 1.0},
            {'label': 'Receptor – detergent', 'first': 'protein', 'second': 'detergent',
             'lj_sr_mean_kj_mol': -1930.0, 'lj_sr_sem_kj_mol': 11.8, 'coul_sr_mean_kj_mol': 0.0,
             'coul_sr_sem_kj_mol': 0.0, 'total_mean_kj_mol': energy_total, 'total_sem_kj_mol': 11.8},
            {'label': 'Receptor – receptor', 'first': 'protein', 'second': 'protein',
             'total_mean_kj_mol': 5.0, 'total_sem_kj_mol': 0.5}]},
        'sasa': None if micelle else {'hydrophilic': {'mean': 75.6, 'sem': 0.5},
                                      'hydrophobic': {'mean': 41.4, 'sem': 1.0}},
        'shape': {'rg': {'mean': 4.73, 'sem': 0.15}, 'asphericity': {'mean': 16.7, 'sem': 1.3},
                  'relative_shape_anisotropy': {'mean': 0.27, 'sem': 0.03},
                  'subject': 'every detergent bead in the sample'},
        'aggregation': {'largest_mean': 43.0, 'cluster_count_mean': 13.8, 'free_mean': 80.0},
        'comparability': {'ok': not reasons, 'reasons': list(reasons or [])},
    }


def groups_for(rows):
    """One ensemble per seed, or per run when it has none: the contract the figure and table share."""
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


def answer(ids, jobs=None):
    rows = []
    catalogue = list(jobs if jobs is not None else JOBS)
    for index, run_id in enumerate(ids):
        job = next(entry for entry in catalogue if entry['id'] == run_id)
        seed = job.get('seed_run_id')
        if run_id == FLAGGED:
            rows.append(row(run_id, jobs=jobs, contact=0.7, micelle=True, energy=False, seed=seed,
                            reasons=['contact cutoff 0.7 nm differs from 0.6 nm']))
        else:
            rows.append(row(run_id, jobs=jobs, energy=index != 2, seed=seed,
                            rmax=6.3186 if index == 0 else 6.3927,
                            energy_total=-1930.0 - 40.0 * index))
    return {'runs': rows, 'groups': groups_for(rows), 'palettes': PALETTES,
            'limits': {'runs': 60, 'ensembles': 12}}


#: The page's run bound (`compare.MAX_SELECTION_RUNS`): one tick is judged against it and the ensemble bound.
MAX_COMPARE_RUNS = 60


def rail_count(jobs):
    """How many rail rows a job list makes: replicas fold into their seed's family, everything else is its own."""
    catalogue = [job for job in (JOBS if jobs is None else jobs)
                 if job.get('run_type') == 'pdc' and job.get('status') == 'completed']
    seeds = {(job.get('seed_run_id') or (job.get('settings') or {}).get('seed_run_id'))
             for job in catalogue} - {None}
    return sum(1 for job in catalogue
               if not (job.get('seed_run_id') or (job.get('settings') or {}).get('seed_run_id'))) + len(seeds)


def open_compare(live_page, *, jobs=None, pinned=None, record=None, figure_error=None, select=4, storage=None):
    """Open the tab, then tick `select` rail rows: the first paint selects nothing, so each test picks its runs.

    `select=0` leaves the page as it opens, which is the state the default-empty test reads. `storage` seeds
    `localStorage` before the panel mounts, which is how a persisted chart kind is restored.
    """
    page, errors = live_page
    state = {'requested': [], 'figures': [], 'pinned': list(pinned or []), 'pinned_body': None,
             'pinned_record': record}
    if storage:
        page.add_init_script(';'.join(
            f'localStorage.setItem({json.dumps(key)}, {json.dumps(value)});' for key, value in storage.items()))

    def compare_route(route):
        query = parse_qs(urlsplit(route.request.url).query)
        ids = [run_id for run_id in (query.get('runs') or [''])[0].split(',') if run_id]
        state['requested'].append(ids)
        route.fulfill(json=answer(ids, jobs))

    def figure_route(route):
        body = route.request.post_data_json or {}
        state['figures'].append(body)
        if figure_error:
            route.fulfill(status=404, json={'error': figure_error})
            return
        route.fulfill(status=200, body=PNG, content_type='image/png')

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
    page.route(re.compile(r'/api/pdc/compare/figure\.png(?:\?.*)?$'), figure_route)
    page.route(re.compile(r'/api/jobs/[^/]+/analyses(?:\?.*)?$'), analyses_route)
    page.route(re.compile(r'/api/jobs/[^/]+/pdc-comparison$'), pin_route)
    page.route(re.compile(r'/api/jobs/[^/]+/artifacts/.*/result\.json(?:\?.*)?$'),
               lambda route: route.fulfill(json={'output_directory': 'output'}))
    page.route(re.compile(r'/api/jobs/[^/]+/artifacts/.*/pdc-comparison\.json(?:\?.*)?$'),
               lambda route: route.fulfill(json=state['pinned_record'] or {}))
    browser.open_panel(page, live_page.base_url, PANEL,
                       ready=lambda opened: expect(opened.locator('#pdc-compare-runs li')).to_have_count(
                           rail_count(jobs), timeout=20000))
    if select:
        boxes = page.locator('#pdc-compare-runs input[type=checkbox]')
        total = 0
        for index in range(min(select, boxes.count())):
            total += len((boxes.nth(index).get_attribute('data-runs') or '').split(','))
            boxes.nth(index).check()
        expect(page.locator('#pdc-compare-conditions tr')).to_have_count(
            min(total, MAX_COMPARE_RUNS), timeout=20000)
    return page, errors, state


def rail_rows(page):
    return page.locator('#pdc-compare-runs li')


def wait_for_figure(page):
    """Wait until the blob has decoded: the request alone would not prove the `<img>` path works."""
    page.wait_for_function("() => document.querySelector('#pdc-compare-image')?.naturalWidth > 0", timeout=20000)


def figure_response(response):
    return response.request.method == 'POST' and response.url.endswith('/api/pdc/compare/figure.png')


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


def test_a_selection_draws_one_server_figure_and_one_summary_row_per_ensemble(dashboard, live_page):
    page, errors, state = open_compare(live_page)

    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(4)
    expect(page.locator('#pdc-compare-summary tr')).to_have_count(4)
    assert state['requested'], 'the page never asked the compare route'
    assert len(state['requested'][-1]) == 4, state['requested']
    wait_for_figure(page)
    assert state['figures'], 'the page never asked the figure route'
    assert state['figures'][-1]['chart'] == 'contacts', state['figures']
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'sample SD' in note, note
    attempts = page.locator('#pdc-compare-conditions').inner_text()
    assert '0007-20261130' in attempts, 'the conditions table prints the attempt id'
    assert errors == [], errors


def test_the_ensemble_summary_states_the_mean_and_sample_sd(dashboard, live_page):
    """The summary is per ensemble: every row states a mean and a spread, never one row per run."""
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    expect(page.locator('#pdc-compare-summary tr')).to_have_count(4)
    summary = page.locator('#pdc-compare-summary').inner_text()
    assert '±' in summary, summary
    assert errors == [], errors


def test_a_flagged_run_is_named_in_the_conditions_and_the_summary(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    page.locator('#pdc-compare-runs input[type=checkbox]').nth(4).check()
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(5)
    expect(page.locator('#pdc-compare-summary tr')).to_have_count(5)
    wait_for_figure(page)

    conditions = page.locator('#pdc-compare-conditions').inner_text()
    assert 'not comparable' in conditions.lower() or 'differs' in conditions.lower(), conditions
    summary = page.locator('#pdc-compare-summary').inner_text()
    assert 'not comparable' in summary.lower(), summary
    expect(page.locator('#pdc-compare-note')).to_contain_text('Flagged and not ranked')
    assert state['figures'][-1]['runs'], state['figures']
    assert errors == [], errors


def test_each_detergent_keeps_the_palette_books_colour(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    expect(page.locator('#pdc-compare-legend span')).to_have_count(4)
    expect(page.locator('#pdc-compare-legend i').first).to_have_attribute('style', 'background:#2455b0')
    assert PALETTES['detergent']['DDM'] in page.locator('#pdc-compare-legend').inner_html()
    assert errors == [], errors


def test_the_first_paint_selects_nothing(dashboard, live_page):
    """The reader picks the runs: the tab opens empty rather than starting a comparison nobody asked for."""
    page, errors, state = open_compare(live_page, select=0)

    expect(page.locator('#pdc-compare-runs input[type=checkbox]:checked')).to_have_count(0)
    expect(page.locator('#pdc-compare-conditions')).to_contain_text('No run selected')
    expect(page.locator('#pdc-compare-note')).to_contain_text('Select at least one completed run')
    assert state['requested'] == [], 'the page asked the compare route before a run was selected'
    assert state['figures'] == [], 'the page asked the figure route before a run was selected'
    assert errors == [], errors


def test_the_radial_distribution_tab_draws_both_curves_and_shows_the_peak_gap(dashboard, live_page):
    """The RDF figure is one request for the whole chart; the page's table states the tail-minus-head peak distance."""
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    with page.expect_response(figure_response) as info:
        page.click('.pdc-compare-kind[data-chart="rdf"]')
    body = info.value.request.post_data_json
    assert body['chart'] == 'rdf' and 'rdf_pair' not in body, body
    expect(page.locator('.pdc-compare-density-table tbody tr')).to_have_count(4)
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'receptor→head' in note and 'receptor→tail' in note, note
    peaks = page.locator('.pdc-compare-density-table').inner_text()
    # The tail peaks at 0.10 nm and the head at 0.15 nm: 0.10 - 0.15 = -0.05 nm.
    assert re.search(r'-?\d+\.\d{2}', peaks), peaks
    assert '-0.05' in peaks, peaks
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'strongest-shell' in note and 'in nm' in note, note
    assert '6.32 nm' in note, note
    assert errors == [], errors


def test_the_energy_tab_types_one_measured_value_per_ensemble_into_the_post(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    with page.expect_response(figure_response) as first:
        page.click('.pdc-compare-kind[data-chart="energy"]')
    assert first.value.request.post_data_json['chart'] == 'energy'
    inputs = page.locator('#pdc-compare-chart input[data-measure]')
    expect(inputs).to_have_count(4)
    field = inputs.first
    key = field.get_attribute('data-measure')
    field.fill('42')
    with page.expect_response(figure_response) as second:
        field.dispatch_event('change')
    body = second.value.request.post_data_json
    assert body['measured'] == {key: 42}, body
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'not a decomposition' in note, note
    assert errors == [], errors


def test_the_shape_tab_requests_the_shape_figure(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)

    with page.expect_response(figure_response) as info:
        page.click('.pdc-compare-kind[data-chart="shape"]')

    body = info.value.request.post_data_json
    assert body['chart'] == 'shape', body
    wait_for_figure(page)
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'never zero' in note, note
    assert errors == [], errors


def test_the_compare_strip_offers_protein_motion_convergence_and_mobility(dashboard, live_page):
    page, errors, state = open_compare(live_page, jobs=SEEDED_JOBS, select=0)

    expect(page.locator('.pdc-compare-kind[data-chart="motion"]')).to_have_text('Protein motion')
    expect(page.locator('.pdc-compare-kind[data-chart="convergence"]')).to_have_text('Convergence')
    expect(page.locator('.pdc-compare-kind[data-chart="mobility"]')).to_have_text('Detergent mobility')
    assert errors == [], errors


def test_the_motion_tab_requests_its_figure_and_states_the_ensemble_mean_and_sd(dashboard, live_page):
    """The two replicas of seed-a carry a motion record: the family's means and sample SDs are what the table states."""
    page, errors, state = open_compare(live_page, jobs=SEEDED_JOBS)
    wait_for_figure(page)

    with page.expect_response(figure_response) as info:
        page.click('.pdc-compare-kind[data-chart="motion"]')
    body = info.value.request.post_data_json
    assert body['chart'] == 'motion' and 'rdf_pair' not in body, body
    wait_for_figure(page)
    assert state['figures'][-1]['chart'] == 'motion', state['figures']
    expect(page.locator('.pdc-compare-kind[data-chart="motion"]')).to_have_attribute('aria-selected', 'true')

    expect(page.locator('table[data-readout="motion"] tbody tr')).to_have_count(3)
    readout = page.locator('table[data-readout="motion"]').inner_text()
    # 0.30 and 0.40 -> 0.35 ± 0.07; 0.15 and 0.25 -> 0.20 ± 0.07.
    assert '0.35 ± 0.07' in readout, readout
    assert '0.20 ± 0.07' in readout, readout
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'most-populated conformation' in note and 'never drawn as zero' in note, note
    assert errors == [], errors


def test_convergence_is_disabled_for_a_single_run_and_says_why(dashboard, live_page):
    page, errors, state = open_compare(live_page, jobs=SEEDED_JOBS, select=0)
    page.locator('#pdc-compare-runs input[type=checkbox]').nth(2).check()
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(1)
    wait_for_figure(page)

    convergence = page.locator('.pdc-compare-kind[data-chart="convergence"]')
    expect(convergence).to_be_disabled()
    expect(convergence).to_have_attribute(
        'title', 'Convergence needs a seeded family with two or more published protein-motion records')
    assert all(body.get('chart') != 'convergence' for body in state['figures']), state['figures']
    assert errors == [], errors


def test_a_seeded_family_opens_the_convergence_tab_and_its_readout(dashboard, live_page):
    page, errors, state = open_compare(live_page, jobs=SEEDED_JOBS, select=0)
    page.locator('#pdc-compare-runs input[type=checkbox]').nth(1).check()
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(2)

    convergence = page.locator('.pdc-compare-kind[data-chart="convergence"]')
    expect(convergence).to_be_enabled()
    assert convergence.get_attribute('title') is None, 'an open tab states no reason'
    with page.expect_response(figure_response) as info:
        convergence.click()
    assert info.value.request.post_data_json['chart'] == 'convergence'
    expect(page.locator('table[data-readout="convergence"] tbody tr')).to_have_count(1)
    readout = page.locator('table[data-readout="convergence"]').inner_text()
    # PC1 0.38 and 0.42 -> 0.40 ± 0.03; cumulative at 8 0.98 and 0.94 -> 0.96 ± 0.03.
    assert '0.40 ± 0.03' in readout, readout
    assert '0.96 ± 0.03' in readout, readout
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'Pearson' in note and 'absolute value' in note, note
    assert errors == [], errors


def test_a_stored_convergence_view_falls_back_to_motion_over_a_single_run(dashboard, live_page):
    """A saved chart the selection cannot draw is not left selected, and the note says what happened."""
    page, errors, state = open_compare(
        live_page, jobs=SEEDED_JOBS, select=0,
        storage={'pdc-compare': json.dumps({'chart': 'convergence', 'measured': {}})})
    page.locator('#pdc-compare-runs input[type=checkbox]').nth(2).check()
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(1)

    expect(page.locator('.pdc-compare-kind[data-chart="motion"]')).to_have_attribute('aria-selected', 'true')
    expect(page.locator('.pdc-compare-kind[data-chart="convergence"]')).to_be_disabled()
    expect(page.locator('#pdc-compare-note')).to_contain_text(
        'The Convergence chart needs a seeded family with two or more published protein-motion records; showing '
        'Protein motion instead.')
    assert page.evaluate("() => JSON.parse(localStorage.getItem('pdc-compare')).chart") == 'motion'
    assert all(body.get('chart') != 'convergence' for body in state['figures']), state['figures']
    assert errors == [], errors


def test_mobility_is_disabled_for_a_single_run_and_says_why(dashboard, live_page):
    page, errors, state = open_compare(live_page, jobs=SEEDED_JOBS, select=0)
    page.locator('#pdc-compare-runs input[type=checkbox]').nth(2).check()
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(1)
    wait_for_figure(page)

    mobility = page.locator('.pdc-compare-kind[data-chart="mobility"]')
    expect(mobility).to_be_disabled()
    expect(mobility).to_have_attribute(
        'title', 'Detergent mobility needs a seeded family with two or more published protein-dynamics records that '
                 'include detergent mobility')
    assert all(body.get('chart') != 'mobility' for body in state['figures']), state['figures']
    assert errors == [], errors


def test_a_seeded_family_opens_the_mobility_tab_and_its_readout(dashboard, live_page):
    page, errors, state = open_compare(live_page, jobs=SEEDED_JOBS, select=0)
    page.locator('#pdc-compare-runs input[type=checkbox]').nth(1).check()
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(2)

    mobility = page.locator('.pdc-compare-kind[data-chart="mobility"]')
    expect(mobility).to_be_enabled()
    assert mobility.get_attribute('title') is None, 'an open tab states no reason'
    with page.expect_response(figure_response) as info:
        mobility.click()
    assert info.value.request.post_data_json['chart'] == 'mobility'

    expect(page.locator('table[data-readout="mobility"] tbody tr')).to_have_count(2)
    readout = page.locator('table[data-readout="mobility"]').inner_text()
    assert 'DDM1' in readout and 'DDM3' in readout, readout
    assert '0.50' in readout and '0.90' in readout and '25%' in readout, readout
    assert '0.40' in readout and '1.30' in readout and '55%' in readout, readout
    note = page.locator('#pdc-compare-note').inner_text()
    assert 'terminal head bead' in note and 'first molecule' in note, note
    assert errors == [], errors


def test_a_stored_mobility_view_falls_back_to_motion_over_a_single_run(dashboard, live_page):
    page, errors, state = open_compare(
        live_page, jobs=SEEDED_JOBS, select=0,
        storage={'pdc-compare': json.dumps({'chart': 'mobility', 'measured': {}})})
    page.locator('#pdc-compare-runs input[type=checkbox]').nth(2).check()
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(1)

    expect(page.locator('.pdc-compare-kind[data-chart="motion"]')).to_have_attribute('aria-selected', 'true')
    expect(page.locator('.pdc-compare-kind[data-chart="mobility"]')).to_be_disabled()
    expect(page.locator('#pdc-compare-note')).to_contain_text(
        'Detergent mobility needs a seeded family with two or more published protein-dynamics records that include '
        'detergent mobility; showing Protein motion instead.')
    assert page.evaluate("() => JSON.parse(localStorage.getItem('pdc-compare')).chart") == 'motion'
    assert all(body.get('chart') != 'mobility' for body in state['figures']), state['figures']
    assert errors == [], errors


def test_download_png_asks_the_figure_route_and_names_the_chart(dashboard, live_page):
    page, errors, state = open_compare(live_page)
    wait_for_figure(page)
    with page.expect_response(figure_response):
        page.click('.pdc-compare-kind[data-chart="distributions"]')
    wait_for_figure(page)

    with page.expect_download() as download:
        page.click('#pdc-compare-png')

    assert download.value.suggested_filename == 'pdc-compare-distributions.png'
    assert errors == [], errors


def test_a_failed_figure_is_explained_in_the_note(dashboard, live_page):
    page, errors, state = open_compare(live_page, figure_error='no published pdc-structure record')

    expect(page.locator('#pdc-compare-note')).to_contain_text('could not be rendered')
    expect(page.locator('#pdc-compare-note')).to_contain_text('no published pdc-structure record')
    expect(page.locator('.pdc-compare-figure-placeholder')).to_be_visible()
    assert errors == [], errors


def test_pinning_posts_the_runs_their_attempts_and_the_view(dashboard, live_page):
    """A pin records exactly what makes the figure reproducible: the selected runs at the attempts the page drew,
    the chart and the typed values -- nothing derived."""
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


def test_a_pinned_comparison_restores_its_runs_chart_and_measured_values(dashboard, live_page):
    """Restore re-applies the recorded inputs, and says so when a pinned attempt is no longer the newest published
    one -- the record keeps the pinned numbers, the page draws the newest."""
    inputs = {'runs': [{'run': 'run-c0', 'attempt': '0001-20260101'},
                       {'run': 'run-c1', 'attempt': '0001-20260101'}],
              'palette': 'colorblind', 'chart': 'energy', 'colours': {}, 'annotations': {'run-c0': 12, 'run-c1': 12}}
    pinned = [{'kind': 'pdc-comparison', 'status': 'completed', 'directory': PINNED_DIRECTORY, 'payload': inputs}]
    page, errors, state = open_compare(live_page, pinned=pinned, record={'inputs': inputs})

    page.locator('.pdc-compare-restore').click()

    expect(page.locator('.pdc-compare-kind[data-chart="energy"]')).to_have_attribute('aria-selected', 'true')
    expect(page.locator('#pdc-compare-pin-status')).to_contain_text('Restored')
    expect(page.locator('#pdc-compare-pin-status')).to_contain_text('newest published attempt')
    assert page.locator('#pdc-compare-runs input[type=checkbox]:checked').count() == 2
    fields = page.locator('#pdc-compare-chart input[data-measure]')
    expect(fields).to_have_count(2)
    assert fields.first.input_value() == '12'
    assert errors == [], errors


def test_the_filter_narrows_the_rail(dashboard, live_page):
    page, errors, state = open_compare(live_page)

    page.fill('#pdc-compare-filter', 'OG')

    expect(rail_rows(page)).to_have_count(2)
    assert errors == [], errors


def test_the_rail_folds_replicas_of_one_seed_into_one_entry_that_selects_them_all(dashboard, live_page):
    """Two replicas are one row, and ticking it sends both runs to the comparable route."""
    page, errors, state = open_compare(live_page, jobs=SEEDED_JOBS)

    expect(rail_rows(page)).to_have_count(3)
    text = page.locator('#pdc-compare-runs').inner_text()
    assert 'seed DDM_2ydo_192_seedA' in text and '2 replicas' in text, text
    assert 'DDM_2ydo_192_seedA r1' not in text, 'a replica is not a rail row of its own'
    expected = sorted(['seed-a', 'rep-a1', 'rep-a2', 'single-1'])
    assert sorted(state['requested'][-1]) == expected, state['requested']

    family = page.locator('#pdc-compare-runs input[data-runs*="rep-a1"]')
    expect(family).to_be_checked()
    family.uncheck()

    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(2)
    assert sorted(state['requested'][-1]) == ['seed-a', 'single-1'], state['requested']
    assert errors == [], errors


def test_three_seed_families_of_five_are_one_comparison(dashboard, live_page):
    """The rail folds replicas into a family, so three seeded runs are fifteen runs and three ensembles.

    The route's bound is ensembles, not runs: this is the selection the old twelve-run cap refused with "runs must
    name 1–12 protein-detergent run ids".
    """
    jobs = [{'id': f'seed-{family}-r{index}', 'run_type': 'pdc', 'status': 'completed',
             'label': f'DDM seed {family} r{index}', 'molecule_id': 'DDM', 'detergent': 'DDM',
             'protocol_role': 'replica', 'seed_run_id': f'seed-{family}',
             'protein': 'workspace/dashboard/proteins/2ydo.pdb',
             'created': f'2026-11-{20 + index:02d}T00:00:00+00:00'}
            for family in 'abc' for index in range(5)]
    page, errors, state = open_compare(live_page, jobs=jobs, select=3)

    expect(page.locator('#pdc-compare-runs input[type=checkbox]:checked')).to_have_count(3)
    expect(page.locator('#pdc-compare-count')).to_contain_text('3 ensembles · 15 selected')
    expect(page.locator('#pdc-compare-conditions tr')).to_have_count(15)
    # The runs table keeps five rows in view and scrolls for the rest: fifteen rows in one box pushed the figures off
    # the column. Measured on the box, because the cap is a height and a narrow column wraps a row taller.
    box = page.locator('.pdc-compare-conditions-wrap').evaluate("""el => {
        const head = el.querySelector('thead tr').getBoundingClientRect().height;
        const row = el.querySelector('tbody tr').getBoundingClientRect().height;
        return {client: el.clientHeight, scroll: el.scrollHeight, visible: (el.clientHeight - head) / row};
    }""")
    assert box['scroll'] > box['client'], box
    assert 4.5 <= box['visible'] <= 5.5, box
    assert sorted(state['requested'][-1]) == sorted(job['id'] for job in jobs), state['requested'][-1]
    assert errors == [], errors


def test_a_tick_that_would_draw_a_thirteenth_ensemble_is_stopped(dashboard, live_page):
    """The rail stops the tick rather than sending a selection the route would refuse.

    Twelve one-run ensembles fill the ensemble bound; the thirteenth row is disabled, so the note replaces the chart
    only when a reader asks for something the route cannot draw.
    """
    jobs = [{'id': f'run-s{index}', 'run_type': 'pdc', 'status': 'completed', 'label': f'run {index}',
             'molecule_id': 'DDM', 'detergent': 'DDM',
             'protein': 'workspace/dashboard/proteins/2ydo.pdb',
             'created': f'2026-11-{10 + index:02d}T00:00:00+00:00'} for index in range(13)]
    page, errors, state = open_compare(live_page, jobs=jobs, select=12)

    thirteenth = page.locator('#pdc-compare-runs input[type=checkbox]').nth(12)
    expect(thirteenth).to_be_disabled()
    expect(page.locator('#pdc-compare-count')).to_contain_text('12 selected')
    assert all(len(ids) <= 12 for ids in state['requested']), state['requested']
    assert errors == [], errors


def test_the_run_kind_filter_shows_single_or_seeded_runs(dashboard, live_page):
    page, errors, state = open_compare(live_page, jobs=SEEDED_JOBS)

    expect(rail_rows(page)).to_have_count(3)
    page.select_option('#pdc-compare-kind', 'single')
    expect(rail_rows(page)).to_have_count(1)
    assert 'OG_2ydo_123_libconf_500ns-1' in page.locator('#pdc-compare-runs').inner_text()

    page.select_option('#pdc-compare-kind', 'seeded')
    expect(rail_rows(page)).to_have_count(1)
    text = page.locator('#pdc-compare-runs').inner_text()
    assert 'seed DDM_2ydo_192_seedA' in text and '2 replicas' in text, text
    assert 'seed checkpoint' not in text, 'a seed checkpoint is not a seeded family'

    page.select_option('#pdc-compare-kind', 'all')
    expect(rail_rows(page)).to_have_count(3)
    assert errors == [], errors

def test_the_choose_runs_controls_share_one_row(dashboard, live_page):
    """Search, the Runs filter and the four action buttons sit on one line: the row is vertical space saved."""
    page, errors, state = open_compare(live_page)

    selectors = ('#pdc-compare-filter', '#pdc-compare-kind', '#pdc-compare-refresh',
                 '#pdc-compare-csv', '#pdc-compare-pin', '#pdc-compare-clear')
    bottoms = []
    for selector in selectors:
        box = page.locator(selector).bounding_box()
        assert box, selector
        bottoms.append(round(box['y'] + box['height']))
    assert max(bottoms) - min(bottoms) <= 2, bottoms
    assert errors == [], errors


def test_deselect_all_clears_every_tick_and_the_comparison(dashboard, live_page):
    page, errors, state = open_compare(live_page, jobs=SEEDED_JOBS)

    clear = page.locator('#pdc-compare-clear')
    expect(clear).to_be_enabled()
    expect(page.locator('#pdc-compare-runs input[type=checkbox]:checked')).to_have_count(3)

    clear.click()

    expect(page.locator('#pdc-compare-runs input[type=checkbox]:checked')).to_have_count(0)
    expect(clear).to_be_disabled()
    expect(page.locator('#pdc-compare-conditions')).to_contain_text('No run selected')
    expect(page.locator('#pdc-compare-chart')).to_contain_text('Select at least one completed run')
    # An unselected row still names the attempt the run list records; it must not claim it has none.
    rail = page.locator('#pdc-compare-runs').inner_text()
    assert 'attempt 0007-20261201' in rail, rail
    assert 'no published structure analysis' not in rail, rail
    assert errors == [], errors
