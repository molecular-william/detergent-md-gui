"""The PDC analysis tab over a completed protein-detergent run.

The tab replaces the old Complexes panel: one completed run at a time, its newest published `pdc-structure` record and
the run's own `trajectory-overview` and `pdc-interaction-energy`. Those three are queued by the run itself when it
stops; Recompute structure applies changed thresholds, and the two overview/energy buttons are the fallback for a
missing attempt. The routes are intercepted here because a published attempt is an immutable directory the worker
writes; what the tab owes a reader is the render, the states and the requests it makes, and those are what these cases
pin.

The contract the mocks hold is the real one: `GET /api/jobs/<id>/pdc-structure` answers the record plus
`figures: [{name, path}]`, each figure fetched through `/api/jobs/<id>/artifacts/<path>?inline=1`, and the overview is
found through `GET /api/jobs/<id>/analyses?view=summary` and read through the same artifact route.
"""
from __future__ import annotations

import base64
import copy
import re
from urllib.parse import parse_qs, unquote, urlsplit

from playwright.sync_api import expect

from tests.harness import browser

JOB = '0000000000bd'
PROTEIN_RUN = '0000000000c0'
MICELLE_RUN = '0000000000c1'
RUNNING = '0000000000be'
CG_RUN = '0000000000bf'
PANEL = '/protein-detergent/complexes'
RUN_LIST = '/protein-detergent/runs'

#: A valid 1x1 PNG, so the published figures are images the page actually decodes.
PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')

#: The run index: two completed protein–detergent runs on different proteins, one completed micelle-only run (no
#: protein, so search-only), a running run (reachable by `?run=` but not offered) and a CG run the pdc request filters.
JOBS = [
    {'id': JOB, 'run_type': 'pdc', 'status': 'completed', 'label': 'DM_2ydo_144_libconf_500ns',
     'molecule_id': 'DDM', 'detergent': 'DM', 'protein': 'workspace/dashboard/proteins/2ydo.pdb',
     'created': '2026-11-20T00:00:00+00:00'},
    {'id': PROTEIN_RUN, 'run_type': 'pdc', 'status': 'completed', 'label': 'OG_1abc_130_libconf_500ns',
     'molecule_id': 'OG', 'detergent': 'OG', 'protein': 'workspace/dashboard/proteins/1abc.pdb',
     'created': '2026-11-22T00:00:00+00:00'},
    {'id': MICELLE_RUN, 'run_type': 'pdc', 'status': 'completed', 'label': 'DM_micelle_144_1conf_500ns',
     'molecule_id': 'DDM', 'detergent': 'DM', 'protein': '',
     'created': '2026-11-18T00:00:00+00:00'},
    {'id': RUNNING, 'run_type': 'pdc', 'status': 'running', 'label': 'DDM_2ydo_192_libconf_500ns-4',
     'molecule_id': 'DDM', 'detergent': 'DDM', 'protein': 'workspace/dashboard/proteins/2ydo.pdb',
     'created': '2026-11-21T00:00:00+00:00'},
    {'id': CG_RUN, 'run_type': 'cg', 'status': 'completed', 'label': 'a CG run',
     'molecule_id': 'DDM', 'created': '2026-11-19T00:00:00+00:00'},
]


def protein_run(index):
    """One completed protein–detergent job, for a run list longer than a page."""
    return {'id': f'page-run-{index:03d}', 'run_type': 'pdc', 'status': 'completed',
            'label': f'DM_2ydo_{index}_libconf_500ns', 'molecule_id': 'DDM', 'detergent': 'DM',
            'protein': 'workspace/dashboard/proteins/2ydo.pdb',
            'created': '2026-11-20T00:00:00+00:00'}

#: The producer's committed figure names; the last two are the protein-surface figures a schema-2 record lacks.
SURFACE_FIGURES = ('pdc-structure-sasa.png', 'pdc-structure-spatial.png')
FIGURE_NAMES = ('pdc-structure-rdf.png', 'pdc-structure-contacts-protein.png',
                'pdc-structure-contacts-water.png', 'pdc-structure-shape.png',
                'pdc-structure-aggregation.png') + SURFACE_FIGURES
ATTEMPT = 'analyses/pdc-structure/0002-20261124'
OVERVIEW_DIRECTORY = 'analyses/trajectory-overview/0001-20261123'
INTERACTION_DIRECTORY = 'analyses/pdc-interaction-energy/0001-20261123'


def figure_paths():
    return [{'name': name, 'path': f'{ATTEMPT}/output/abc123/{name}'} for name in FIGURE_NAMES]


V2 = {
    'kind': 'pdc-structure', 'schema_version': 2,
    'leg': {'name': 'CG extension MD', 'stage_directory': '08_extension',
            'trajectory': 'stages/08_extension/prod/whole.xtc',
            'structure': 'stages/08_extension/prod/run.gro',
            'chosen_by': 'the latest playable production segment', 'fallback_reason': None},
    'sampling': {'frames_in_file': 45001, 'frames_sampled': 200, 'stride': 226, 'first_ns': 0.0,
                 'last_ns': 900.0, 'span_ns': 900.0, 'frame_dt_ps': 20.0,
                 'read': 'one gmx trjconv sample extracted once',
                 'rdf': {'basis': 'last 100 ns', 'frames_sampled': 200, 'stride': 226}},
    'thresholds': {'rdf_bin_nm': 0.05, 'rdf_rmax_nm': 2.0, 'contact_nm': 0.6, 'water_cutoff_nm': 0.6},
    'micelle': {'definition': 'largest connected cluster of tail beads, the run criterion',
                'contact_nm': 0.6, 'aggregation_number_requested': 144,
                'tail_beads': ['C1', 'C2', 'C3'], 'detergent_residue': 'DDM'},
    'shape_nm': {
        'rg': {'tool': 'gmx gyrate', 'weighting': 'mass', 'mean': 3.21, 'sem': 0.02, 'series': {}},
        'gyration_eigenvalues_nm2': {'mean': [12.1, 9.4, 7.8]},
        'asphericity': {'mean': 0.14, 'sem': 0.01},
        'relative_shape_anisotropy': {'mean': 0.07, 'sem': 0.0},
        'subject': 'the detergent micelle'},
    'aggregation': {'largest_mean': 141.0, 'cluster_count_mean': 2.0, 'free_mean': 3.0,
                    'size_distribution': {'bins': [141, 2, 3], 'counts': [180, 180, 20]}},
    'rdf': [
        {'tool': 'gmx rdf', 'first': 'protein', 'second': 'head', 'reference': 'com',
         'peak_kind': 'strongest_shell', 'r_nm': [0.05, 0.1],
         'g': [0.1, 0.2], 'norm': 'rdf', 'excl': False, 'bin_width_nm': 0.05, 'r_max_nm': 2.0,
         'first_peak_nm': 1.18, 'first_peak_g': 1.31},
        {'tool': 'gmx rdf', 'first': 'protein', 'second': 'tail', 'reference': 'com',
         'peak_kind': 'strongest_shell', 'r_nm': [0.05, 0.1],
         'g': [0.1, 0.2], 'norm': 'rdf', 'excl': False, 'bin_width_nm': 0.05, 'r_max_nm': 2.0,
         'first_peak_nm': 0.96, 'first_peak_g': 1.95},
        {'tool': 'gmx rdf', 'first': 'head', 'second': 'head', 'reference': 'group',
         'peak_kind': 'first_peak', 'r_nm': [0.05, 0.1],
         'g': [0.1, 0.2], 'norm': 'rdf', 'excl': True, 'bin_width_nm': 0.05, 'r_max_nm': 2.0,
         'first_peak_nm': 0.71, 'first_peak_g': 2.10},
        {'tool': 'gmx rdf', 'first': 'tail', 'second': 'tail', 'reference': 'group',
         'peak_kind': 'first_peak', 'r_nm': [0.05, 0.1],
         'g': [0.1, 0.2], 'norm': 'rdf', 'excl': True, 'bin_width_nm': 0.05, 'r_max_nm': 2.0,
         'first_peak_nm': 0.54, 'first_peak_g': 2.45},
    ],
    'rdf_groups': {'head': {'definition': 'S beads within the contact distance'},
                   'tail': {'definition': 'the tail beads C1–C3'}},
    'contacts': {
        'definition': 'beads of the second selection within r of the first, minimum image; not hydrogen bonds',
        'tool': 'gmx mindist -on', 'group': False, 'cutoff_nm': 0.6, 'mean': 318.0, 'sem': 11.0,
        'series': {'time_ns': [], 'contacts': []},
        'groups': [
            {'first': 'protein', 'second': 'head', 'cutoff_nm': 0.6, 'mean': 208.0, 'sem': 7.0,
             'series': {'time_ns': [], 'contacts': []}, 'definition': 'bead pairs, not H-bonds'},
            {'first': 'protein', 'second': 'tail', 'cutoff_nm': 0.6, 'mean': 331.0, 'sem': 10.0,
             'series': {'time_ns': [], 'contacts': []}, 'definition': 'bead pairs, not H-bonds'},
            {'first': 'water', 'second': 'head', 'cutoff_nm': 0.6, 'mean': 1842.0, 'sem': 39.0,
             'series': {'time_ns': [], 'contacts': []},
             'definition': 'W beads within r of head beads; a bead count, not an all-atom hydration number'},
            {'first': 'water', 'second': 'tail', 'cutoff_nm': 0.6, 'mean': 2415.0, 'sem': 52.0,
             'series': {'time_ns': [], 'contacts': []},
             'definition': 'W beads within r of tail beads; a bead count, not an all-atom hydration number'},
        ],
    },
    'method': ('one bounded sample of one production leg, read by gmx gyrate (Rg), gmx rdf and gmx mindist; the '
               "run's own micelle criterion"),
    'caveats': ['A bounded sample, not an ensemble: 200 of 45,001 frames.',
                'Not validation: scientifically_validated is false.'],
    'scientifically_validated': False,
    'protein_present': True,
    'attempt': '0002-20261124', 'published_at': '2026-11-24T10:12:00+00:00',
    'source': f'{JOB}/{ATTEMPT}/output/abc123/pdc-structure.json',
    'figures': figure_paths(),
}

INTERACTION = {
    'kind': 'pdc-interaction-energy', 'schema_version': 1,
    'sampling': {'frames_sampled': 199, 'frames_in_file': 20001},
    'pairs': [
        {'first': 'protein', 'second': 'detergent', 'label': 'Receptor – detergent',
         'lj_sr_mean_kj_mol': -1929.3, 'coul_sr_mean_kj_mol': 0.0, 'total_mean_kj_mol': -1929.3},
        {'first': 'protein', 'second': 'protein', 'label': 'Receptor only',
         'lj_sr_mean_kj_mol': -5405.8, 'coul_sr_mean_kj_mol': -314.7, 'total_mean_kj_mol': -5720.5},
        {'first': 'protein', 'second': 'water', 'label': 'Receptor – water',
         'lj_sr_mean_kj_mol': -6612.6, 'coul_sr_mean_kj_mol': 0.0, 'total_mean_kj_mol': -6612.6},
    ],
    'energy_absent': None,
}


V1 = {
    'kind': 'pdc-structure', 'schema_version': 1,
    'leg': {'name': 'CG assessment MD', 'stage_directory': '06_assessment',
            'trajectory': 'stages/06_assessment/prod/whole.xtc',
            'structure': 'stages/06_assessment/prod/run.gro',
            'chosen_by': 'the latest playable production segment',
            'fallback_reason': 'the run switched out-of-micelle removal off, so there is nothing to extend'},
    'sampling': {'frames_in_file': 25001, 'frames_sampled': 200, 'stride': 126, 'first_ns': 0.0,
                 'last_ns': 500.0, 'span_ns': 500.0, 'frame_dt_ps': 20.0,
                 'read': 'one gmx trjconv sample extracted once'},
    'micelle': {'definition': 'largest connected cluster of tail beads, the run criterion',
                'contact_nm': 0.6, 'aggregation_number_requested': 144,
                'tail_beads': ['C1', 'C2', 'C3'], 'detergent_residue': 'DDM'},
    'shape_nm': {
        'rg': {'mean': 2.41, 'sem': 0.02},
        'asphericity_nm2': {'mean': 0.14, 'sem': 0.01},
        'relative_shape_anisotropy': {'mean': 0.02, 'sem': 0.0},
    },
    'aggregation': {'largest_mean': 92.0, 'cluster_count_mean': 4.0, 'free_mean': 7.0,
                    'size_distribution': {'bins': [], 'counts': []}},
    'rdf': [
        {'first': 'protein', 'second': 'head', 'r_nm': [0.05], 'g': [0.1],
         'bin_width_nm': 0.05, 'r_max_nm': 2.0, 'first_peak_nm': 0.47, 'first_peak_g': 2.1},
        {'first': 'head', 'second': 'head', 'r_nm': [0.05], 'g': [0.1],
         'bin_width_nm': 0.05, 'r_max_nm': 2.0, 'first_peak_nm': 0.52, 'first_peak_g': 2.4},
        {'first': 'tail', 'second': 'tail', 'r_nm': [0.05], 'g': [0.1],
         'bin_width_nm': 0.05, 'r_max_nm': 2.0, 'first_peak_nm': 0.54, 'first_peak_g': 2.6},
    ],
    'contacts': {'definition': 'protein–detergent bead pairs within the cutoff; not hydrogen bonds',
                 'tool': 'gmx mindist -on', 'cutoff_nm': 0.6, 'group': False, 'mean': 318.0, 'sem': 11.0,
                 'series': {'time_ns': [], 'contacts': []}},
    'caveats': ['A bounded sample, not an ensemble.'],
    'scientifically_validated': False, 'protein_present': True,
    'attempt': '0001-20261001', 'published_at': '2026-10-01T09:00:00+00:00',
    'source': f'{JOB}/analyses/pdc-structure/0001-20261001/output/def456/pdc-structure.json',
    'figures': [],
}

OVERVIEW = {
    'segment': 'CG assessment MD',
    'frames_in_file': 25001, 'frames_sampled': 199, 'stride': 126,
    'subject': 'the protein',
    'rmsd_nm': {'mean': 0.41, 'se': 0.01},
    'rmsf_nm': {'mean': 0.29, 'max': 0.51, 'atoms': 3000},
    'gyration_nm': {'mean': 10.56, 'se': 0.03},
    'energy': {'source': 'run.edr', 'components': {
        'Potential': {'mean': -209000.0}, 'LJ-(SR)': {'mean': -187000.0},
        'Coulomb-(SR)': {'mean': -20400.0}}},
    'energy_absent': None,
    'scientifically_validated': False,
}


def task(kind, status, *, error=None, directory=None, payload=None, created='2026-11-24T10:00:00+00:00'):
    return {'id': f'{kind}-{status}', 'kind': kind, 'status': status, 'error': error,
            'directory': directory, 'payload': payload or {}, 'created_at': created}


class Stub:
    """The panel's reads, answered from one mutable state rather than from separate stubs.

    `record` is the `pdc-structure` answer for any run (``None`` -> the 404), `tasks` the analyses summary, and
    `overview_data` the published overview the artifact route serves when a `completed` overview task names a
    directory. `job_list` is the run index a paged `/api/jobs?run_type=pdc` request walks; every job id shares the
    same record state.
    """

    def __init__(self, page, *, record=None, tasks=(), overview_data=None, interaction_data=None, job_list=None):
        self.page = page
        self.record = record
        self.tasks = list(tasks)
        self.overview_data = overview_data
        self.interaction_data = interaction_data
        self.jobs = list(JOBS if job_list is None else job_list)
        self.posts = []
        self.summary_reads = 0
        self.job_requests = []
        self.after_post = None
        self.on_summary = None
        page.route(re.compile(r'/api/jobs\?run_type=pdc&limit=\d+&page=\d+$'), self.job_list)
        page.route(re.compile(r'/api/jobs/([^/]+)/pdc-structure(?:\?.*)?$'), self.structure)
        page.route(re.compile(r'/api/jobs/([^/]+)/trajectory-overview$'), self.overview)
        page.route(re.compile(r'/api/jobs/([^/]+)/pdc-interaction-energy$'), self.interaction)
        page.route(re.compile(r'/api/jobs/([^/]+)/analyses\?view=summary$'), self.summary)
        page.route(re.compile(r'/api/jobs/([^/]+)/artifacts/'), self.artifact)

    def job_list(self, route):
        query = parse_qs(urlsplit(route.request.url).query)
        run_type = (query.get('run_type') or [''])[0]
        limit = int((query.get('limit') or ['100'])[0])
        page = int((query.get('page') or ['1'])[0])
        self.job_requests.append((page, limit))
        matching = [job for job in self.jobs if not run_type or job.get('run_type') == run_type]
        start = (page - 1) * limit
        route.fulfill(json={'jobs': matching[start:start + limit], 'total': len(matching),
                            'page': page, 'limit': limit})

    def structure(self, route):
        if route.request.method == 'POST':
            payload = route.request.post_data_json or {}
            self.posts.append(('pdc-structure', payload))
            if self.after_post:
                self.after_post('pdc-structure', payload)
            route.fulfill(status=202, json={'id': 'queued-1', 'kind': 'pdc-structure',
                                            'status': 'queued'})
            return
        if self.record is None:
            route.fulfill(status=404, json={'error': 'No structure analysis has been published for this run.'})
        else:
            route.fulfill(json=self.record)

    def overview(self, route):
        if route.request.method != 'POST':
            route.fulfill(status=405)
            return
        self.posts.append(('trajectory-overview', route.request.post_data_json or {}))
        if self.after_post:
            self.after_post('trajectory-overview')
        route.fulfill(status=202, json={'id': 'queued-2', 'kind': 'trajectory-overview',
                                        'status': 'queued'})

    def interaction(self, route):
        if route.request.method == 'POST':
            self.posts.append(('pdc-interaction-energy', route.request.post_data_json or {}))
            if self.after_post:
                self.after_post('pdc-interaction-energy')
            route.fulfill(status=202, json={'id': 'queued-3', 'kind': 'pdc-interaction-energy',
                                            'status': 'queued'})
            return
        if self.interaction_data is None:
            route.fulfill(status=404, json={'error': 'No receptor interaction energy has been published.'})
        else:
            route.fulfill(json=self.interaction_data)

    def summary(self, route):
        self.summary_reads += 1
        if self.on_summary:
            self.on_summary()
        route.fulfill(json=self.tasks)

    def artifact(self, route):
        path = unquote(urlsplit(route.request.url).path.split('/artifacts/', 1)[1])
        if path.endswith('result.json'):
            route.fulfill(json={'output_directory': 'output/hash'})
        elif path.endswith('trajectory-overview.json') and self.overview_data is not None:
            route.fulfill(json=self.overview_data)
        elif path.endswith('.png'):
            route.fulfill(body=PNG, content_type='image/png')
        else:
            route.fulfill(status=404, json={'error': path})


def publish(stub, record, *, overview_data=None):
    """The callback a POST causes: one completed attempt, exactly what the worker leaves behind."""
    def answered(kind, payload=None):
        if kind == 'pdc-structure':
            stub.record = record
            stub.tasks = [task('pdc-structure', 'completed', directory=ATTEMPT, payload=payload)]
        else:
            stub.tasks = [task('trajectory-overview', 'completed', directory=OVERVIEW_DIRECTORY)]
            if overview_data is not None:
                stub.overview_data = overview_data
    return answered


def overview_task():
    return task('trajectory-overview', 'completed', directory=OVERVIEW_DIRECTORY)


def interaction_task():
    return task('pdc-interaction-energy', 'completed', directory=INTERACTION_DIRECTORY)


def grid_columns(locator):
    """The number of used tracks of a CSS grid, read from its computed `grid-template-columns`."""
    return len(locator.evaluate('el => getComputedStyle(el).gridTemplateColumns').split())


def shares_a_row(left, right):
    """True when two boxes' vertical spans overlap, so they are in the same layout row."""
    first, second = left.bounding_box(), right.bounding_box()
    assert first and second, (first, second)
    return first['y'] < second['y'] + second['height'] and second['y'] < first['y'] + first['height']


def assert_right_of(left, right):
    """Assert the right box starts at or after the left one ends, as a two-column row does."""
    first, second = left.bounding_box(), right.bounding_box()
    assert first and second, (first, second)
    assert second['x'] >= first['x'] + first['width'] - 1, (
        f'{right} is not beside {left}: {first} {second}')


def card(body, title):
    """A table card by its own heading. The Downloads card links `pdc-structure-contacts-*.png`, so a plain
    `has_text="Contacts"` would match it too."""
    return body.locator(f'.pds-sub:has(.pds-sub-head b:text-is("{title}"))')


def test_the_tab_is_pdc_analysis_and_lists_only_completed_pdc_runs(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page)
    page.goto(f'{live_page.base_url}{RUN_LIST}')

    tab = page.get_by_role('tab', name='PDC analysis', exact=True)
    expect(tab).to_be_visible()
    tab.click()
    expect(page.locator('#pdc')).to_be_visible()

    picker = page.locator('#pdc-analysis-run')
    expect(picker.locator('option')).to_have_count(3, timeout=30000)
    expect(picker).to_contain_text('DM_2ydo_144_libconf_500ns')
    expect(picker).to_contain_text('OG_1abc_130_libconf_500ns')
    groups = picker.locator('optgroup')
    expect(groups).to_have_count(2)
    expect(groups.nth(0)).to_have_attribute('label', '1abc')
    expect(groups.nth(1)).to_have_attribute('label', '2ydo')
    offered = picker.inner_html()
    assert RUNNING not in offered and CG_RUN not in offered, offered
    # A micelle-only run has no protein, so it is searchable but not offered by default.
    assert MICELLE_RUN not in offered, offered
    count = page.locator('#pdc-analysis-count')
    expect(count).to_contain_text('2 of 2 protein–detergent runs offered')
    expect(count).to_contain_text('1 micelle-only run searchable, not listed by default')
    # The filters arrive with their data: two proteins (1abc, 2ydo) and two detergents (DM, OG) among completed runs.
    expect(page.locator('#pdc-analysis-protein')).to_be_enabled()
    expect(page.locator('#pdc-analysis-protein option')).to_have_count(3)
    expect(page.locator('#pdc-analysis-detergent option')).to_have_count(3)

    picker.select_option(JOB)
    expect(page.locator('#pdc-analysis-title')).to_have_text('DM_2ydo_144_libconf_500ns')
    body = page.locator('#pdc-analysis-body')
    expect(body).to_contain_text('Nothing computed yet', timeout=30000)
    expect(page.locator('#pdc-analysis-compute')).to_be_enabled()
    assert errors == [], errors


def test_micelle_only_runs_are_search_only_and_load_without_a_record(dashboard, live_page):
    """A micelle-only run is not offered by default; a search reveals it, it loads, and it says it has no protein."""
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page)
    page.goto(f'{live_page.base_url}{PANEL}')
    picker = page.locator('#pdc-analysis-run')
    count = page.locator('#pdc-analysis-count')
    expect(picker.locator('optgroup')).to_have_count(2, timeout=30000)
    assert MICELLE_RUN not in picker.inner_html()
    expect(count).to_contain_text('1 micelle-only run searchable, not listed by default')

    search = page.locator('#pdc-analysis-search')
    search.fill('micelle')
    group = picker.locator('optgroup[label="Micelle-only · no protein"]')
    expect(group).to_have_count(1)
    expect(group).to_contain_text('DM_micelle_144_1conf_500ns · DM · micelle only')
    expect(count).to_contain_text('1 micelle-only match shown')

    picker.select_option(MICELLE_RUN)
    expect(page.locator('#pdc-analysis-title')).to_have_text('DM_micelle_144_1conf_500ns')
    body = page.locator('#pdc-analysis-body')
    # The run's summary says it has no protein, so the notice is readable before any record exists.
    expect(body).to_contain_text('This run has no protein', timeout=30000)
    expect(body).to_contain_text('Nothing computed yet')
    expect(page.locator('#pdc-analysis-compute')).to_be_enabled()

    # Clearing the search would hide it; the selected run stays as a truthful transient option.
    search.fill('')
    expect(picker).to_have_value(MICELLE_RUN)
    expect(picker.locator('optgroup[label="Selected run"]')).to_have_count(1)
    expect(picker).to_contain_text('DM_micelle_144_1conf_500ns · outside the filter')
    expect(body).to_contain_text('This run has no protein')
    assert errors == [], errors


def test_the_run_index_groups_by_protein_and_filters(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page)
    page.goto(f'{live_page.base_url}{PANEL}')
    picker = page.locator('#pdc-analysis-run')
    count = page.locator('#pdc-analysis-count')
    protein = page.locator('#pdc-analysis-protein')
    detergent = page.locator('#pdc-analysis-detergent')
    search = page.locator('#pdc-analysis-search')
    expect(picker.locator('optgroup')).to_have_count(2, timeout=30000)
    expect(count).to_contain_text('2 of 2 protein–detergent runs offered')

    # One protein filter narrows the list and the count; the other protein's run disappears.
    protein.select_option('2ydo')
    expect(picker.locator('option')).to_have_count(2)
    expect(picker).to_contain_text('DM_2ydo_144_libconf_500ns')
    assert 'OG_1abc_130_libconf_500ns' not in picker.inner_html()
    expect(count).to_contain_text('1 of 2 protein–detergent runs offered')

    # A protein and a detergent that never meet leave a named empty state, never a silent empty list.
    detergent.select_option('OG')
    expect(picker.locator('option')).to_have_count(1)
    expect(picker).to_contain_text('No run matches these filters')
    expect(count).to_contain_text('0 of 2 protein–detergent runs offered')

    # The detergent filter alone finds the second run; the search matches a date and every word.
    protein.select_option('')
    expect(picker.locator('option')).to_have_count(2)
    expect(picker).to_contain_text('OG_1abc_130_libconf_500ns')
    search.fill('2026-11-22')
    expect(picker).to_contain_text('OG_1abc_130_libconf_500ns')
    search.fill('OG 1abc')
    expect(picker).to_contain_text('OG_1abc_130_libconf_500ns')
    assert 'DM_2ydo_144_libconf_500ns' not in picker.inner_html()

    # Micelle-only runs are search-only; the detergent filter applies to them, the protein filter does not.
    search.fill('micelle')
    assert 'Micelle-only · no protein' not in picker.inner_html()  # the DM micelle run fails the OG filter
    detergent.select_option('')
    protein.select_option('1abc')
    expect(picker.locator('optgroup[label="Micelle-only · no protein"]')).to_have_count(1)
    expect(count).to_contain_text('(protein filter not applied to micelle-only runs)')
    assert errors == [], errors


def test_a_selected_run_outside_the_filters_stays_in_the_picker(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page, record=V2)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    picker = page.locator('#pdc-analysis-run')
    expect(picker).to_have_value(JOB, timeout=30000)

    # A filter that hides the selected run keeps it as a transient "Selected run" option.
    page.locator('#pdc-analysis-protein').select_option('1abc')
    expect(picker).to_have_value(JOB)
    expect(picker).to_contain_text('DM_2ydo_144_libconf_500ns · outside the filter')

    # `window.pdcSetRun` still selects a run the filters then hide.
    page.evaluate(f"window.pdcSetRun('{PROTEIN_RUN}')")
    expect(page.locator('#pdc-analysis-title')).to_have_text('OG_1abc_130_libconf_500ns')
    expect(picker).to_have_value(PROTEIN_RUN)
    page.locator('#pdc-analysis-protein').select_option('2ydo')
    expect(picker).to_have_value(PROTEIN_RUN)
    expect(picker).to_contain_text('OG_1abc_130_libconf_500ns · outside the filter')
    expect(page.locator('#pdc-analysis-title')).to_have_text('OG_1abc_130_libconf_500ns')
    assert errors == [], errors


def test_the_run_index_reads_every_page(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    stub = Stub(page, job_list=[protein_run(index) for index in range(130)])
    page.goto(f'{live_page.base_url}{PANEL}')
    expect(page.locator('#pdc-analysis-count')).to_contain_text(
        '130 of 130 protein–detergent runs offered', timeout=30000)
    assert stub.job_requests == [(1, 100), (2, 100)], stub.job_requests
    assert errors == [], errors


def test_the_run_index_discloses_truncation(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    stub = Stub(page, job_list=[protein_run(index) for index in range(501)])
    page.goto(f'{live_page.base_url}{PANEL}')
    count = page.locator('#pdc-analysis-count')
    expect(count).to_contain_text('truncated to the first 500 pdc runs', timeout=30000)
    assert [request[0] for request in stub.job_requests] == [1, 2, 3, 4, 5], stub.job_requests
    assert errors == [], errors


def test_a_url_names_a_run_and_the_engine_hook_selects_one(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')

    expect(page.locator('#pdc-analysis-run')).to_have_value(JOB, timeout=30000)
    expect(page.locator('#pdc-analysis-identity')).to_contain_text('DM_2ydo_144_libconf_500ns')
    expect(page.locator('#pdc-analysis-body')).to_contain_text('Nothing computed yet')
    assert page.url.endswith(f'?run={JOB}')

    # `window.pdcSetRun` is the Run view's and the browser tests' door; a running run is selected-and-refused.
    page.evaluate(f"window.pdcSetRun('{RUNNING}')")
    body = page.locator('#pdc-analysis-body')
    expect(body).to_contain_text('This run is still running', timeout=30000)
    expect(page.locator('#pdc-analysis-run')).to_have_value('')
    expect(page.locator('#pdc-analysis-compute')).to_be_disabled()
    assert errors == [], errors


def test_recompute_structure_is_for_changed_thresholds_only(dashboard, live_page):
    """The run queues its own structure; the button is the "these thresholds are different" door.

    A published attempt whose payload equals the blank form leaves it disabled, and a changed field is what enables
    it. The request carries the changed payload and no `refresh` flag: the changed payload is already a new identity.
    """
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    stub = Stub(page)
    stub.after_post = publish(stub, V2)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    expect(page.locator('#pdc-analysis-body')).to_contain_text('Nothing computed yet', timeout=30000)

    compute = page.locator('#pdc-analysis-compute')
    # No attempt yet -- an automatic one that has not landed, or one that failed before it recorded -- is offered.
    expect(compute).to_be_enabled()
    compute.click()
    assert stub.posts == [('pdc-structure', {})], stub.posts
    expect(page.locator('#pdc-analysis-stats')).to_contain_text('Radius of gyration', timeout=30000)
    expect(compute).to_have_text('Recompute structure')
    expect(compute).to_be_disabled()
    assert compute.get_attribute('title') == 'Change an option to recompute the structure.'

    # A stated threshold travels alone; the blank fields stay absent, which is what "the default" means.
    page.locator('.analysis-options > summary').click()
    page.locator('#pdc-opt-bin').fill('0.1')
    expect(compute).to_be_enabled()
    compute.click()
    assert stub.posts[1] == ('pdc-structure', {'rdf_bin_nm': 0.1}), stub.posts[1]
    expect(compute).to_be_disabled(timeout=30000)
    assert errors == [], errors


def test_a_v2_record_draws_every_metric_its_figures_and_the_overview(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page, record=V2, tasks=[overview_task()], overview_data=OVERVIEW)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    body = page.locator('#pdc-analysis-body')
    stats = page.locator('#pdc-analysis-stats')
    expect(stats).to_contain_text('Radius of gyration', timeout=30000)

    # Micelle, RDF and contacts are the record's own numbers. The summary statistics live beside the options; the
    # tables keep only their own numbers.
    expect(stats.locator('.pds-fig', has_text='Radius of gyration')).to_contain_text('3.21')
    expect(stats.locator('.pds-fig', has_text='Largest cluster')).to_contain_text('141')
    rdf_table = card(body, 'Radial distribution')
    expect(rdf_table.locator('tr', has_text='receptor COM → tail')).to_contain_text('0.96')
    expect(rdf_table.locator('tr', has_text='receptor COM → head')).to_contain_text('1.18')
    # A v2 attempt still reports its detergent–detergent rows, and its published figure still draws them.
    expect(rdf_table.locator('tr', has_text='head – head')).to_contain_text('0.71')
    expect(rdf_table.locator('tr', has_text='tail – tail')).to_contain_text('0.54')
    # The method is behind the title's info button now; its dynamic head-group and window text is the record's own.
    rdf_tip = rdf_table.locator('.setting-tip')
    assert rdf_tip.is_hidden()
    rdf_table.get_by_role('button', name='About the radial distribution').hover()
    expect(rdf_tip).to_be_visible()
    expect(rdf_tip).to_contain_text('strongest shell')
    expect(rdf_tip).to_contain_text('Head = S beads within the contact distance')
    expect(rdf_tip).to_contain_text('Sampled from the last 100 ns')
    page.mouse.move(0, 0)
    expect(rdf_tip).to_be_hidden()
    contacts_table = card(body, 'Contacts')
    expect(contacts_table.locator('tr', has_text='water – head')).to_contain_text('1842')
    # The permanent hint paragraph is gone from both cards; the method lives in the button's tooltip.
    expect(rdf_table.locator('p.pds-hint')).to_have_count(0)
    expect(contacts_table.locator('p.pds-hint')).to_have_count(0)
    contacts_table.get_by_role('button', name='About the contacts table').hover()
    expect(contacts_table.locator('.setting-tip')).to_contain_text('not bonds and not hydrogen bonds')
    page.mouse.move(0, 0)
    expect(body).to_contain_text('scientifically_validated: false')

    # Each per-metric PNG is fetched from the artifact route at the path the record's route gave.
    rdf = page.locator('img[src*="pdc-structure-rdf.png"]')
    expect(rdf).to_have_attribute(
        'src', re.compile(rf'/api/jobs/{JOB}/artifacts/{ATTEMPT}/output/abc123/pdc-structure-rdf\.png\?inline=1$'))
    for name in FIGURE_NAMES[1:]:
        expect(page.locator(f'img[src*="{name}"]')).to_have_count(1)

    # The overview's summary values live in the statistics column; its own PNG is full width.
    expect(stats.locator('.pds-fig', has_text='RMSD')).to_contain_text('0.41')
    expect(stats.locator('.pds-fig', has_text='RMSF, mean')).to_contain_text('0.29')
    expect(page.locator('img[src*="trajectory-overview.png"]')).to_have_count(1)

    # Downloads carry the record's own run-relative source (the job prefix dropped), the CSV and each PNG.
    json_link = page.locator('.downloads a', has_text='pdc-structure.json')
    expect(json_link).to_have_attribute(
        'href', re.compile(rf'/api/jobs/{JOB}/artifacts/{ATTEMPT}/output/abc123/pdc-structure\.json$'))
    expect(page.locator('.downloads a', has_text='pdc-analysis.csv')).to_have_count(1)
    for name in FIGURE_NAMES:
        expect(page.locator('.downloads a', has_text=name)).to_have_count(1)

    # Data only: no verdict, no mild/harsh label, no trend.
    words = page.locator('#pdc').inner_text()
    banned = [word for word in ('verdict', 'mild', 'harsh', 'trend', 'slope')
              if re.search(rf'\b{word}\b', words, re.IGNORECASE)]
    assert not banned, f'the panel states a conclusion: {banned}'
    assert errors == [], errors


def test_a_record_that_names_its_units_states_molecules_for_the_protein_rows(dashboard, live_page):
    """The two protein rows count detergents; only the water rows are bead-pair counts, and each row says its own."""
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    record = copy.deepcopy(V2)
    record['contacts']['groups'] = [
        {**group, 'unit': 'molecules' if group['first'] == 'protein' else 'bead pairs'}
        for group in V2['contacts']['groups']]
    Stub(page, record=record, tasks=[overview_task()], overview_data=OVERVIEW)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    body = page.locator('#pdc-analysis-body')
    expect(page.locator('#pdc-analysis-stats')).to_contain_text('Radius of gyration', timeout=30000)

    contacts_table = card(body, 'Contacts')
    expect(contacts_table.locator('tr', has_text='protein → head')).to_contain_text('molecules')
    expect(contacts_table.locator('tr', has_text='water – head')).to_contain_text('bead pairs')
    # An older record states no unit; its groups were bead counts, so the table keeps saying beads.
    assert 'beads' in V2['contacts']['groups'][0].get('unit', 'beads')
    assert errors == [], errors


def test_the_table_info_tips_open_and_close(dashboard, live_page):
    """Hover and keyboard focus show a table's method; a click pins it; Escape and an outside click close it."""
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page, record=V2)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    body = page.locator('#pdc-analysis-body')
    rdf_card = card(body, 'Radial distribution')
    expect(rdf_card).to_have_count(1, timeout=30000)
    button = rdf_card.get_by_role('button', name='About the radial distribution')
    tip = rdf_card.locator('.setting-tip')
    assert tip.is_hidden()

    button.hover()
    expect(tip).to_be_visible()
    page.mouse.move(0, 0)
    expect(tip).to_be_hidden()

    button.focus()
    expect(tip).to_be_visible()
    page.keyboard.press('Escape')
    expect(tip).to_be_hidden()

    # A click pins the tip for touch; moving the pointer away leaves it open, Escape closes it.
    button.click()
    page.mouse.move(0, 0)
    expect(tip).to_be_visible()
    page.keyboard.press('Escape')
    expect(tip).to_be_hidden()

    button.click()
    page.mouse.move(0, 0)
    expect(tip).to_be_visible()
    page.locator('#pdc-analysis-title').click()
    expect(tip).to_be_hidden()

    # Capped to the card: it neither overflows the three-column cell nor widens the page.
    button.click()
    page.mouse.move(0, 0)
    expect(tip).to_be_visible()
    tip_box, card_box = tip.bounding_box(), rdf_card.bounding_box()
    assert tip_box and card_box, (tip_box, card_box)
    assert tip_box['x'] >= card_box['x'] - 1, (tip_box, card_box)
    assert tip_box['x'] + tip_box['width'] <= card_box['x'] + card_box['width'] + 1, (tip_box, card_box)
    browser.assert_no_horizontal_scroll(page)
    assert errors == [], errors


def test_the_layout_separates_statistics_tables_and_figures(dashboard, live_page):
    """Statistics left of a narrower Options; the figures on one plate with a tab per view; three tables in a row;
    water contacts + trajectory overview in a row; method and downloads together."""
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    # A fallback leg so the record also carries a notice, which must span the body like the status line and caveat.
    record = {**V2, 'leg': {**V2['leg'], 'name': 'CG assessment MD', 'stage_directory': '06_assessment'}}
    Stub(page, record=record, tasks=[overview_task()], overview_data=OVERVIEW)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    stats = page.locator('#pdc-analysis-stats')
    body = page.locator('#pdc-analysis-body')
    expect(stats).to_contain_text('Radius of gyration', timeout=30000)

    top = page.locator('.pdc-analysis-top')
    assert grid_columns(top) == 2, top.evaluate('el => getComputedStyle(el).gridTemplateColumns')
    micelle = stats.locator('.pds-sub', has_text=re.compile(r'^Micelle'))
    protein = stats.locator('.pds-sub', has_text=re.compile(r'^Protein shape and energy'))
    expect(micelle).to_have_count(1)
    expect(protein).to_have_count(1)
    page.locator('.analysis-options > summary').click()
    options = page.locator('.pdc-analysis-top > .analysis-options')
    # Both statistics blocks sit left of the options; the protein block is one row below the micelle block. The
    # options table itself is capped at 700 px -- narrower than the 794 px right-hand column at this window.
    assert_right_of(micelle, options)
    assert_right_of(protein, options)
    assert protein.bounding_box()['y'] >= micelle.bounding_box()['y'] + micelle.bounding_box()['height'] - 1
    width = options.bounding_box()['width']
    assert 520 <= width <= 700, options.bounding_box()

    # One figure plate, four tabs; the first view is drawn and the other three wait behind their tabs.
    tabs = body.locator('.pdc-figure-tab')
    expect(tabs).to_have_count(4)
    expect(tabs.nth(0)).to_have_attribute('aria-selected', 'true')
    panels = body.locator('.pdc-figure-panel')
    expect(panels).to_have_count(4)
    expect(panels.nth(0)).to_be_visible()
    for index in (1, 2, 3):
        expect(panels.nth(index)).to_be_hidden()
    shape_figures = panels.nth(0).locator('figure.analysis-figure')
    expect(shape_figures).to_have_count(2)
    assert shares_a_row(shape_figures.nth(0), shape_figures.nth(1))

    # The table row: one cell each for radial distribution, contacts and receptor interaction energy, with no figure
    # among them.
    table_row = body.locator('.pdc-analysis-row.columns-3:not(.pdc-figure-row)')
    assert grid_columns(table_row) == 3
    expect(table_row.locator('.pds-sub')).to_have_count(3)
    expect(table_row.locator('.pds-sub', has_text='Radial distribution')).to_have_count(1)
    expect(table_row.locator('.pds-sub', has_text='Contacts')).to_have_count(1)
    expect(table_row.locator('.pds-sub', has_text='Receptor interaction energy')).to_have_count(1)
    expect(table_row.locator('figure.analysis-figure')).to_have_count(0)
    table_cells = table_row.locator('.pdc-row-cell')
    expect(table_cells).to_have_count(3)
    table_boxes = [table_cells.nth(index).bounding_box() for index in range(3)]
    assert max(box['y'] for box in table_boxes) - min(box['y'] for box in table_boxes) <= 1
    assert max(box['width'] for box in table_boxes) - min(box['width'] for box in table_boxes) <= 1

    # Each tab brings its own view, and only that view.
    rdf_figure = panels.nth(1).locator('figure.analysis-figure')
    tabs.nth(1).click()
    expect(panels.nth(1)).to_be_visible()
    expect(panels.nth(0)).to_be_hidden()
    expect(rdf_figure).to_have_count(1)
    tabs.nth(2).click()
    expect(panels.nth(2).locator('figure.analysis-figure')).to_have_count(1)
    tabs.nth(3).click()
    surface_figures = panels.nth(3).locator('figure.analysis-figure')
    expect(surface_figures).to_have_count(2)
    assert shares_a_row(surface_figures.nth(0), surface_figures.nth(1))
    expect(surface_figures.nth(0).locator('figcaption')).to_contain_text('Protein SASA population')
    expect(surface_figures.nth(1).locator('figcaption')).to_contain_text('Two representative detergents')
    for index, name in enumerate(SURFACE_FIGURES):
        expect(surface_figures.nth(index).locator('img')).to_have_attribute(
            'src', re.compile(rf'/api/jobs/{JOB}/artifacts/{ATTEMPT}/output/abc123/{re.escape(name)}'
                              r'\?inline=1$'))
    assert errors == [], errors

    # The water-bead graph and the trajectory overview share one two-column row.
    overview_row = body.locator('.pdc-analysis-row.pdc-overview-row')
    expect(overview_row).to_have_count(1)
    assert grid_columns(overview_row) == 2
    last_figures = overview_row.locator('figure.analysis-figure')
    expect(last_figures).to_have_count(2)
    assert shares_a_row(last_figures.nth(0), last_figures.nth(1))
    assert_right_of(last_figures.nth(0), last_figures.nth(1))
    expect(last_figures.nth(0).locator('figcaption')).to_contain_text('Water–head')
    expect(overview_row).to_contain_text('Trajectory overview')
    last_boxes = [last_figures.nth(index).bounding_box() for index in range(2)]
    assert max(box['width'] for box in last_boxes) - min(box['width'] for box in last_boxes) <= 1

    # Method and downloads share their own row.
    method_row = body.locator('.pdc-analysis-row.pdc-foot')
    expect(method_row.locator('.pds-sub', has_text='Method, sampling, cutoffs')).to_have_count(1)
    expect(method_row.locator('.downloads')).to_have_count(1)

    # Notices, the published status line and the caveat span the body, not one column.
    width = body.bounding_box()['width']
    for line in (body.locator('.pds-notice').first, body.locator('.pds-status'), body.locator('.pds-caveat')):
        assert abs(line.bounding_box()['width'] - width) <= 1, (line.bounding_box(), width)
    assert errors == [], errors


def test_each_figure_view_is_equal_and_each_figure_is_separate_from_the_tables(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page, record=V2, tasks=[overview_task()], overview_data=OVERVIEW)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    body = page.locator('#pdc-analysis-body')
    expect(body.locator('.pdc-figure-tab')).to_have_count(4, timeout=30000)
    panels = body.locator('.pdc-figure-panel')

    shape = panels.nth(0).locator('figure.analysis-figure')
    expect(shape).to_have_count(2)
    assert shares_a_row(shape.nth(0), shape.nth(1))
    expect(shape.nth(0).locator('img')).to_have_attribute('loading', 'lazy')
    expect(shape.nth(0).locator('figcaption')).to_contain_text('Radius of gyration')
    expect(shape.nth(1).locator('figcaption')).to_contain_text('Largest cluster')

    body.locator('.pdc-figure-tab').nth(1).click()
    rdf = panels.nth(1).locator('figure.analysis-figure')
    expect(rdf).to_have_count(1)
    expect(rdf.locator('img')).to_have_attribute('loading', 'lazy')
    expect(rdf.locator('figcaption')).to_contain_text('radial distribution')

    body.locator('.pdc-figure-tab').nth(2).click()
    contacts = panels.nth(2).locator('figure.analysis-figure')
    expect(contacts).to_have_count(1)
    expect(contacts.locator('figcaption')).to_contain_text('Protein–head')

    body.locator('.pdc-figure-tab').nth(3).click()
    surface = panels.nth(3).locator('figure.analysis-figure')
    expect(surface).to_have_count(2)
    assert shares_a_row(surface.nth(0), surface.nth(1))
    for index in range(2):
        expect(surface.nth(index).locator('img')).to_have_attribute('loading', 'lazy')
    expect(surface.nth(0).locator('figcaption')).to_contain_text('Protein SASA population')
    expect(surface.nth(1).locator('figcaption')).to_contain_text('Two representative detergents')

    overview_row = body.locator('.pdc-analysis-row.pdc-overview-row')
    expect(overview_row).to_have_count(1)
    overview_figures = overview_row.locator('figure.analysis-figure')
    expect(overview_figures).to_have_count(2)
    assert shares_a_row(overview_figures.nth(0), overview_figures.nth(1))
    expect(overview_figures.nth(0).locator('figcaption')).to_contain_text('Water–head')
    expect(overview_figures.nth(1).locator('img')).to_have_attribute('loading', 'lazy')
    expect(overview_row).to_contain_text('Trajectory overview')

    # Tables and figures are different blocks: no table row carries a figure, and every figure is in a figure panel
    # or the overview row.
    expect(body.locator('.pdc-analysis-row.columns-3:not(.pdc-figure-row) figure.analysis-figure')).to_have_count(0)
    assert body.locator('figure.analysis-figure').count() == body.locator(
        '.pdc-figure-panel figure.analysis-figure, '
        '.pdc-analysis-row.pdc-overview-row figure.analysis-figure').count()
    assert errors == [], errors


def test_a_narrow_window_stacks_every_row(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page, record=V2, tasks=[overview_task()], overview_data=OVERVIEW)
    page.set_viewport_size({'width': 820, 'height': 1000})
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    expect(page.locator('#pdc-analysis-stats')).to_contain_text('Radius of gyration', timeout=30000)

    top = page.locator('.pdc-analysis-top')
    assert grid_columns(top) == 1, top.evaluate('el => getComputedStyle(el).gridTemplateColumns')
    stats = page.locator('#pdc-analysis-stats')
    page.locator('.analysis-options > summary').click()
    options = page.locator('.pdc-analysis-top > .analysis-options')
    assert options.bounding_box()['y'] >= stats.bounding_box()['y'] + stats.bounding_box()['height'] - 1
    for row in page.locator('.pdc-analysis-row:visible').all():
        assert grid_columns(row) == 1, row.evaluate('el => getComputedStyle(el).gridTemplateColumns')

    # The existing 640 px behaviour is untouched: the four threshold fields become one per row.
    page.set_viewport_size({'width': 600, 'height': 1000})
    opt_grid = page.locator('.analysis-options .opt-grid')
    assert grid_columns(opt_grid) == 1, opt_grid.evaluate('el => getComputedStyle(el).gridTemplateColumns')
    assert errors == [], errors


def test_the_receptor_interaction_table_replaces_the_total_energy_terms(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page, record=V2, tasks=[overview_task(), interaction_task()],
         overview_data=OVERVIEW, interaction_data=INTERACTION)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    body = page.locator('#pdc-analysis-body')
    expect(body).to_contain_text('Receptor interaction energy', timeout=30000)

    table = card(body, 'Receptor interaction energy')
    expect(table.locator('tr', has_text='Receptor – detergent')).to_contain_text('-1929.3')
    expect(table.locator('tr', has_text='Receptor only')).to_contain_text('-5720.5')
    expect(table.locator('tr', has_text='Receptor – water')).to_contain_text('-6612.6')
    # The method and the not-additive caveat moved into the title's info button; the frame count is the record's own.
    expect(table.locator('p.pds-hint')).to_have_count(0)
    table.get_by_role('button', name='About the receptor interaction energy').hover()
    tip = table.locator('.setting-tip')
    expect(tip).to_be_visible()
    expect(tip).to_contain_text('not additive')
    expect(tip).to_contain_text('mean over 199 frames')
    page.mouse.move(0, 0)
    expect(tip).to_be_hidden()
    expect(table.get_by_role('button', name='Compute interaction energy')).to_have_count(0)
    # The whole-system energy table is gone; the receptor rows are the energy table now.
    expect(body.locator('.pds-sub', has_text='Energy terms')).to_have_count(0)
    assert errors == [], errors


def test_a_v1_record_marks_the_new_metrics_not_measured(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    Stub(page, record=V1)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    body = page.locator('#pdc-analysis-body')
    expect(page.locator('#pdc-analysis-stats')).to_contain_text('Radius of gyration', timeout=30000)
    expect(body).to_contain_text('This record predates the new metrics')
    rdf_table = body.locator('.pds-sub', has_text='Radial distribution')
    contacts_table = card(body, 'Contacts')
    expect(contacts_table.locator('tr', has_text='protein → tail')).to_contain_text('not measured')
    expect(contacts_table.locator('tr', has_text='water – head')).to_contain_text('not measured')
    expect(contacts_table.locator('tr', has_text='water – tail')).to_contain_text('not measured')
    # The v1 pooled protein–detergent count stays readable, as what it is.
    expect(contacts_table.locator('tr', has_text='protein – all detergent (pooled)')).to_contain_text('318')
    expect(rdf_table.locator('tr', has_text='protein → head')).to_contain_text('0.47')
    expect(rdf_table.locator('tr', has_text='protein → tail')).to_contain_text('not measured')
    assert page.locator('img[src*="pdc-structure-rdf.png"]').count() == 0
    # A v1 record carries none of the figure entries, so no figure row at all -- and no protein-surface row.
    expect(body.locator('h4.pds-heading', has_text='Protein surface')).to_have_count(0)
    expect(body.locator('.pdc-analysis-row.pdc-figure-row')).to_have_count(0)
    for name in SURFACE_FIGURES:
        assert page.locator(f'img[src*="{name}"]').count() == 0
    assert errors == [], errors


def test_a_record_without_the_surface_figures_has_no_protein_surface_row(dashboard, live_page):
    """The figures array is the only contract: strip the two names and the tab renders exactly what it did before."""
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    record = {**V2, 'figures': [entry for entry in figure_paths() if entry['name'] not in SURFACE_FIGURES]}
    Stub(page, record=record, tasks=[overview_task()], overview_data=OVERVIEW)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    body = page.locator('#pdc-analysis-body')
    expect(page.locator('#pdc-analysis-stats')).to_contain_text('Radius of gyration', timeout=30000)
    expect(body.locator('.pdc-figure-tab', has_text='Protein surface')).to_have_count(0)
    expect(body.locator('.pdc-figure-tab')).to_have_count(3)
    for name in SURFACE_FIGURES:
        assert page.locator(f'img[src*="{name}"]').count() == 0
    expect(body.locator('.downloads a', has_text='pdc-structure-sasa.png')).to_have_count(0)
    assert errors == [], errors


def test_a_record_with_no_protein_and_a_fallback_leg_says_both(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    record = {
        **V2,
        'protein_present': False,
        'contacts': {**V2['contacts'],
                     'groups': [group for group in V2['contacts']['groups'] if group['first'] == 'water']},
        'rdf': [curve for curve in V2['rdf'] if curve['first'] != 'protein'],
        'leg': {**V2['leg'], 'name': 'CG assessment MD', 'stage_directory': '06_assessment',
                'fallback_reason': 'the run switched out-of-micelle removal off'},
        'schema_version': 2,
    }
    Stub(page, record=record)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    body = page.locator('#pdc-analysis-body')
    expect(body).to_contain_text('This run has no protein', timeout=30000)
    expect(body).to_contain_text('fallback production leg')
    expect(body).to_contain_text('out-of-micelle removal off')
    contacts_table = card(body, 'Contacts')
    expect(contacts_table.locator('tr', has_text='protein → head')).to_contain_text('not defined')
    expect(contacts_table.locator('tr', has_text='water – head')).to_contain_text('1842')
    assert errors == [], errors


def test_compute_overview_queues_the_core_kind_and_reads_the_cached_record(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    stub = Stub(page, record=V2)
    stub.after_post = publish(stub, V2, overview_data=OVERVIEW)
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')
    body = page.locator('#pdc-analysis-body')
    stats = page.locator('#pdc-analysis-stats')
    expect(stats).to_contain_text('Radius of gyration', timeout=30000)
    expect(body).to_contain_text('Not computed')

    page.get_by_role('button', name='Compute overview').click()
    expect(stats).to_contain_text('RMSD', timeout=30000)
    assert stub.posts == [('trajectory-overview', {})], stub.posts
    # The overview's cached attempt is the record; once it exists the button is gone.
    expect(page.get_by_role('button', name='Compute overview')).to_have_count(0)
    assert errors == [], errors


def test_a_running_attempt_disables_compute_and_a_failure_reports_its_sentence(dashboard, live_page):
    browser.seed_pdc_run(dashboard, JOB, created='2026-11-20T00:00:00+00:00')
    page, errors = live_page
    page.add_init_script('window.__pdcAnalysisPollMs = 40')
    stub = Stub(page, tasks=[task('pdc-structure', 'running')])
    reads = []

    def flip():
        reads.append(stub.summary_reads)
        if len(reads) >= 2:
            stub.tasks = [task('pdc-structure', 'failed',
                               error='gmx trjconv exited 1: no such trajectory')]

    stub.on_summary = flip
    page.goto(f'{live_page.base_url}{PANEL}?run={JOB}')

    compute = page.locator('#pdc-analysis-compute')
    expect(compute).to_be_disabled(timeout=30000)
    expect(compute).to_have_text('Computing…')
    expect(page.locator('#pdc-analysis-status')).to_contain_text('gmx trjconv exited 1', timeout=30000)
    expect(compute).to_be_enabled()
    assert errors == [], errors
