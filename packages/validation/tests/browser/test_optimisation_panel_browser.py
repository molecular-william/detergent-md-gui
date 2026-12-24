"""Optimisation: the round view, the next-fit payload, the verification copy and the one automatic analysis."""
import copy
import json
import re
import urllib.parse

from playwright.sync_api import expect

from tests.harness import browser

MODEL_FILE = 'mapping_candidate_maltose.json'
PARAM = 'maltose-optimisation-model'
AA_RUN = 'Maltose-AA-200ns-20261109'
ROUND = 'Maltose-CG-verification-rev4'
RUN_SETTINGS = {
    'cg_equil_ps': 2000.0, 'cg_production_ps': 20000.0, 'temperature_k': 300.0,
    'cg_equil_dt_fs': 10.0, 'cg_production_dt_fs': 20.0,
    'output_interval_ps': 10.0, 'cg_seed': 12345, 'mdrun_ntomp': 4,
    'mdrun_ranks': 1, 'mdrun_cpt': 10, 'mdrun_gpu': 1,
    'aa_production_ps': 200000.0, 'box_nm': 3.0, 'mdrun_stepout': 1000,
    'nstlog': 2500, 'nstenergy': 1500,
}
DEFAULTS = {'values': {
    'cg_equil_ps': 5000.0, 'cg_production_ps': 100000.0, 'temperature_k': 300.0,
    'cg_equil_dt_fs': 10.0, 'cg_production_dt_fs': 20.0,
    'output_interval_ps': 10.0, 'cg_seed': 20260911, 'mdrun_ntomp': 8,
    'mdrun_ranks': 1, 'mdrun_cpt': 10, 'mdrun_gpu': 0,
    'nstlog': 100, 'nstenergy': 100, 'mdrun_stepout': 100,
}, 'sources': {}}
DEVICES = {'devices': [
    {'index': 0, 'name': 'GPU zero', 'memory_mib': 16384},
    {'index': 1, 'name': 'GPU one', 'memory_mib': 16384},
], 'in_use': {}, 'active': {}}
SASA = {
    'available': True, 'unit': 'nm²',
    'aa': {'frames': 1000, 'min': 5.5, 'q1': 5.7, 'median': 5.8, 'q3': 5.9, 'max': 6.0},
    'cg': {'frames': 1000, 'min': 5.6, 'q1': 5.8, 'median': 5.95, 'q3': 6.1, 'max': 6.3},
}
PRESET = {
    'id': 'presetquick', 'name': 'Quick verification', 'run_type': 'cg', 'is_default': False,
    'settings': {
        'cg_equil_ps': 1000.0, 'cg_production_ps': 5000.0, 'temperature_k': 298.15,
        'cg_equil_dt_fs': 5.0, 'cg_production_dt_fs': 10.0,
        'output_interval_ps': 5.0, 'cg_seed': 7, 'mdrun_ntomp': 2, 'mdrun_ranks': 1,
        'mdrun_cpt': 5, 'mdrun_gpu': 0, 'box_nm': 2.5, 'aa_production_ps': 150000.0,
        'sugar_entry': 'SUCR',
    },
}


def revision_terms():
    return [
        {'id': 'constraints:1', 'kind': 'constraints', 'beads': ['B01', 'B02'], 'function': '1', 'parameters': ['0.30']},
        {'id': 'bonds:1', 'kind': 'bonds', 'beads': ['B02', 'B05'], 'function': '1', 'parameters': ['0.274', '10000'],
         'constraint': {'id': 'constraints:2', 'kind': 'constraints', 'parameters': ['0.274']}},
        {'id': 'constraints:2', 'kind': 'constraints', 'beads': ['B02', 'B05'], 'function': '1', 'parameters': ['0.274']},
        {'id': 'angles:1', 'kind': 'angles', 'beads': ['B01', 'B02', 'B05'], 'function': '1', 'parameters': ['105', '25']},
        {'id': 'angles:2', 'kind': 'angles', 'beads': ['B02', 'B05', 'B04'], 'function': '1', 'parameters': ['112', '25']},
        {'id': 'dihedrals:1', 'kind': 'dihedrals', 'beads': ['B01', 'B02', 'B05', 'B04'], 'function': '1',
         'parameters': ['5', '10', '1']},
    ]


def comparison_terms():
    base = {
        'function': '1', 'parameters': [], 'unit': 'nm', 'circular': False,
        'peak_count_aa': None, 'peak_count_cg': None, 'peak_shift_deg': None,
        'mapping_consistency_note': None, 'ff_interactions_note': None,
        'reference': None, 'simulated': None, 'dihedral_fit': None,
    }
    return [
        {**base, 'id': 'constraints:1', 'kind': 'constraints', 'beads': ['B01', 'B02'], 'unit': 'nm',
         'parameters': ['0.30']},
        {**base, 'id': 'constraints:2', 'kind': 'constraints', 'beads': ['B02', 'B05'], 'unit': 'nm',
         'parameters': ['0.274']},
        {**base, 'id': 'bonds:1', 'kind': 'bonds', 'beads': ['B02', 'B05'], 'function': '1',
         'parameters': ['0.274', '10000'], 'constraint': {'id': 'constraints:2', 'kind': 'constraints',
                                                            'parameters': ['0.274']},
         'centre_aa': 0.410, 'centre_cg': 0.418, 'centre_difference': 0.008, 'width_ratio': 1.16,
         'overlap': 0.62, 'wasserstein': 0.018, 'hellinger': 0.41, 'ff_score': 0.5,
         'hints': [{'kind': 'shift', 'text': 'centre shifted'}, {'kind': 'width', 'text': 'wider'}],
         'reference': {'x': [0.39, 0.41, 0.43], 'density': [0.1, 1.0, 0.1]},
         'simulated': {'x': [0.39, 0.41, 0.43], 'density': [0.2, 0.8, 0.2]}},
        {**base, 'id': 'angles:1', 'kind': 'angles', 'beads': ['B01', 'B02', 'B05'], 'unit': 'degrees',
         'parameters': ['105', '25'], 'centre_aa': 105.0, 'centre_cg': 109.5, 'centre_difference': 4.5,
         'width_ratio': 1.05, 'overlap': 0.71, 'wasserstein': 2.1, 'hellinger': 0.34, 'ff_score': 0.4,
         'hints': [{'kind': 'shift', 'text': 'centre shifted'}]},
        {**base, 'id': 'angles:2', 'kind': 'angles', 'beads': ['B02', 'B05', 'B04'], 'unit': 'degrees',
         'parameters': ['112', '25'], 'centre_aa': 112.4, 'centre_cg': 112.4, 'centre_difference': 0.0,
         'width_ratio': 1.0, 'overlap': 0.88, 'wasserstein': 0.8, 'hellinger': 0.18, 'ff_score': 0.2,
         'hints': []},
        {**base, 'id': 'dihedrals:1', 'kind': 'dihedrals', 'beads': ['B01', 'B02', 'B05', 'B04'], 'unit': 'degrees',
         'parameters': ['5', '10', '1'], 'circular': True,
         'centre_aa': 0.0, 'centre_cg': 5.0, 'centre_difference': 5.0, 'width_ratio': 1.28,
         'overlap': 0.58, 'wasserstein': 12.4, 'hellinger': 0.47, 'ff_score': 0.55,
         'peak_count_aa': 2, 'peak_count_cg': 2, 'peak_shift_deg': 6.0,
         'hints': [{'kind': 'width', 'text': 'wider'}, {'kind': 'shift', 'text': 'peaks shifted'}],
         'reference': {'x': [-180, -90, 0, 90, 180], 'density': [0.0, 1.0, 0.0, 1.0, 0.0]},
         'simulated': {'x': [-180, -90, 0, 90, 180], 'density': [0.0, 0.8, 0.0, 0.8, 0.0]},
         'dihedral_fit': {'fit': {'terms': 1, 'dihedrals': [
             {'multiplicity': 1, 'force_constant_kj_mol': 11.2, 'phase_deg': -193.0}]},
             'ours': {'phase_deg': 5.0, 'force_constant': 10.0, 'multiplicity': 1}, 'multiplicities_agree': True}},
    ]


def rounds_payload(mapping_consistency='published'):
    return {
        'parameterization': PARAM,
        'current': 4,
        'revisions': [
            {'revision': 5, 'engine': 'fast-forward', 'engine_label': 'Fast-Forward fit (ff_inter)',
             'created_at': '2026-12-16T11:00:00+00:00', 'current': False, 'is_initial': False, 'is_fit': True,
             'is_manual': False, 'base_revision': 4, 'runs': []},
            {'revision': 4, 'engine': 'fast-forward', 'engine_label': 'Fast-Forward fit (ff_inter)',
             'created_at': '2026-12-16T10:00:00+00:00', 'current': True, 'is_initial': False, 'is_fit': True,
             'is_manual': False, 'base_revision': 3, 'runs': [{
                 'id': 'runrev4', 'label': ROUND, 'status': 'completed', 'stage': 'complete',
                 'created': '2026-12-16T10:05:00+00:00', 'started_at': '2026-12-16T10:05:00+00:00',
                 'ended_at': '2026-12-16T10:35:00+00:00', 'production_ns': 20.0, 'temperature_k': 300.0,
                 'settings': dict(RUN_SETTINGS),
                 'analysis_states': {'mapping-consistency': mapping_consistency,
                                     'ff-interactions': 'published', 'dihedral-fit': 'published'},
                 'summary': {'mean_overlap': 0.6975, 'mean_hellinger': 0.35},
                 'terms': comparison_terms(),
                 'sasa': copy.deepcopy(SASA),
             }]},
            {'revision': 3, 'engine': 'initial', 'engine_label': 'Automatic initial parameterization (builder v0.1)',
             'created_at': '2026-12-16T09:00:00+00:00', 'current': False, 'is_initial': True, 'is_fit': False,
             'is_manual': False, 'base_revision': None, 'runs': []},
        ],
    }


def plotting_context():
    centres = ((0.0, 0.0, 0.0), (0.25, 0.0, 0.0), (0.4, 0.2, 0.05),
               (0.55, 0.05, 0.25), (0.7, 0.4, 0.0))
    atoms = []
    for index, centre in enumerate(centres):
        for offset in (0, 1):
            atoms.append({'id': index * 2 + offset + 1,
                          'xyz': [centre[0] + 0.01 * offset, centre[1], centre[2]]})
    context = {'molecule_id': 'Maltose', 'snapshot': {'molecule_id': 'Maltose', 'family': 'Swiss-Param'},
               'atoms': atoms, 'bonds': []}
    return {'context': context, 'molecule': context, 'bead_types': []}


def model_detail():
    terms = revision_terms()
    revisions = []
    for number, base in ((5, 4), (4, 3), (3, None)):
        revisions.append({
            'revision': number, 'engine': 'fast-forward' if number > 3 else 'initial',
            'engine_label': 'Fast-Forward fit (ff_inter)' if number > 3 else 'Automatic initial parameterization (builder v0.1)',
            'created_at': f'2026-12-16T0{number}:00:00+00:00',
            'is_initial': number == 3, 'is_fit': number > 3, 'is_manual': False,
            'terms': terms,
            'aa_reference': {'run_id': AA_RUN, 'temperature_k': 300.0} if number > 3 else None,
            'base_revision': base,
            'options': {'constraints_threshold': 10000.0, 'temperature_k': 300.0,
                        'torsion_model': 'legacy', 'torsion_scale': 1.0},
            'has_coordinates': True,
            'revision_sha256': ('a' * 63 + str(number)),
            'parameters_editable': True,
            'save_in_place': False,
            'save_in_place_reason': ('fitted by fast-forward; Save as new to edit it' if number > 3
                                     else 'an automatic initial parameterization is saved as a new revision'),
        })
    return {
        'file': MODEL_FILE, 'name': 'Maltose model',
        'mapping': {
            'name': 'Maltose model', 'molecule_id': 'Maltose',
            'molecule_snapshot': {'molecule_id': 'Maltose', 'family': 'Swiss-Param'},
            'beads': [
                {'name': 'M1', 'export_name': 'B01', 'type': 'SP1r', 'size': 'S', 'atoms': [1, 2]},
                {'name': 'M2', 'export_name': 'B02', 'type': 'SP1r', 'size': 'S', 'atoms': [3, 4]},
                {'name': 'M3', 'export_name': 'B03', 'type': 'SP1r', 'size': 'S', 'atoms': [5, 6]},
                {'name': 'M4', 'export_name': 'B04', 'type': 'SP1r', 'size': 'S', 'atoms': [7, 8]},
                {'name': 'M5', 'export_name': 'B05', 'type': 'TP1', 'size': 'R', 'atoms': [9, 10]},
            ],
        },
        'record': {'name': PARAM, 'current': {'revision': 4, 'engine': 'fast-forward',
                                               'engine_label': 'Fast-Forward fit (ff_inter)'},
                   'revisions': revisions},
        'recipe': {}, 'builder_version': '0.1',
    }


def install(page, *, rounds=None, presets=None, detail=None, guess=None):
    captured = {'requests': [], 'fit': None, 'clone': None, 'first': None, 'analysis': [], 'terms': None,
                'preset_save': None, 'preset_delete': None, 'guesses': []}
    rounds_data = rounds if rounds is not None else rounds_payload()
    preset_store = copy.deepcopy(presets) if presets is not None else []

    def models(route):
        route.fulfill(json={'models': [{
            'file': MODEL_FILE, 'name': 'Maltose model', 'molecule_id': 'Maltose',
            'parameterization_name': PARAM, 'current': {'revision': 4, 'engine': 'fast-forward',
                                                         'engine_label': 'Fast-Forward fit (ff_inter)'},
            'revision_count': 3}]})

    def starting_guess(route):
        query = urllib.parse.parse_qs(urllib.parse.urlsplit(route.request.url).query)
        captured['guesses'].append(query)
        if guess is not None:
            return guess(route, query)
        kind = (query.get('kind') or ['bond'])[0]
        beads = (query.get('beads') or [''])[0].split(',')
        if kind == 'bond':
            route.fulfill(json={'available': True, 'kind': 'bond', 'beads': beads,
                                'frames': 4000, 'frames_total': 20001, 'temperature_k': 300.0,
                                'source': 'mapped AA trajectory', 'length_nm': 0.315,
                                'sigma_nm': 0.020, 'force_constant_kj_mol_nm2': 6236.0})
        else:
            route.fulfill(json={'available': True, 'kind': 'dihedral', 'beads': beads,
                                'frames': 4000, 'frames_total': 20001, 'temperature_k': 300.0,
                                'source': 'mapped AA trajectory', 'phase_deg': -65.0,
                                'force_constant_kj_mol': 8.4, 'multiplicity': 2})

    def model(route):
        route.fulfill(json=copy.deepcopy(detail if detail is not None else model_detail()))

    def context(route):
        route.fulfill(json=plotting_context())

    def optimise(route):
        route.fulfill(json=copy.deepcopy(rounds_data))

    def engines(route):
        route.fulfill(json={'engines': [
            {'value': 'fast-forward', 'label': 'Fast-Forward fit (ff_inter)', 'needs_reference': True},
            {'value': 'bartender', 'label': 'BARTENDER fit (-refit -owntraj)', 'needs_reference': True},
        ]})

    def jobs(route):
        route.fulfill(json={'jobs': []})

    def start_fit(route):
        body = json.loads(route.request.post_data or '{}')
        captured['fit'] = body
        captured['requests'].append(('POST', '/api/bonded-parameterizations', body))
        route.fulfill(status=201, json={'id': 'fitjob', 'status': 'completed', 'revision': 5,
                                        'engine': body.get('engine')})

    def clone(route):
        body = json.loads(route.request.post_data or '{}')
        captured['clone'] = body
        captured['requests'].append(('POST', route.request.url, body))
        route.fulfill(status=201, json={'id': 'newrun', 'label': body.get('label'), 'status': 'queued'})

    def terms(route):
        body = json.loads(route.request.post_data or '{}')
        captured['terms'] = body
        captured['requests'].append(('POST', route.request.url, body))
        route.fulfill(status=200, json={'current': {'revision': 6}, 'revision': 6})

    def analysis(route):
        body = json.loads(route.request.post_data or '{}')
        captured['analysis'].append((urllib.parse.urlsplit(route.request.url).path, body))
        captured['requests'].append(('POST', route.request.url, body))
        route.fulfill(status=202, json={'id': 'analysis1', 'kind': 'mapping-consistency', 'status': 'queued'})

    def first_run(route):
        body = json.loads(route.request.post_data or '{}')
        captured['first'] = body
        captured['requests'].append(('POST', route.request.url, body))
        route.fulfill(status=201, json={'id': 'firstrun', 'label': 'Maltose-CG-202ns-20261216', 'status': 'queued'})

    def defaults(route):
        route.fulfill(json=copy.deepcopy(DEFAULTS))

    def devices(route):
        route.fulfill(json=copy.deepcopy(DEVICES))

    def setting_presets(route):
        method = route.request.method
        path = urllib.parse.urlsplit(route.request.url).path
        if method == 'GET':
            route.fulfill(json={'presets': copy.deepcopy(preset_store), 'default': None})
        elif method == 'POST':
            body = json.loads(route.request.post_data or '{}')
            captured['preset_save'] = body
            record = {'id': 'preset-new', 'name': body.get('name'), 'run_type': body.get('run_type'),
                      'settings': copy.deepcopy(body.get('settings') or {}), 'is_default': False}
            preset_store.append(record)
            route.fulfill(status=201, json={'preset': copy.deepcopy(record)})
        else:
            preset_id = path.rsplit('/', 1)[-1]
            captured['preset_delete'] = preset_id
            preset_store[:] = [item for item in preset_store if item['id'] != preset_id]
            route.fulfill(json={'deleted': preset_id})

    page.route(re.compile(r'/api/defaults(?:\?.*)?$'), defaults)
    page.route(re.compile(r'/api/run/devices$'), devices)
    page.route(re.compile(r'/api/setting-presets(?:\?[^/]*)?$'), setting_presets)
    page.route(re.compile(r'/api/setting-presets/[^/]+$'), setting_presets)
    page.route(re.compile(r'/$'), first_run)
    page.route(re.compile(r'/api/parameterization/models$'), models)
    page.route(re.compile(r'/api/parameterization/model/[^/]+$'), model)
    page.route(re.compile(r'/api/mappings/context'), context)
    page.route(re.compile(r'/api/parameterization/optimisation/[^/]+/starting-guess(?:\?.*)?$'), starting_guess)
    page.route(re.compile(r'/api/parameterization/optimisation/[^/]+$'), optimise)
    page.route(re.compile(r'/api/bonded-parameterizations/engines$'), engines)
    page.route(re.compile(r'/api/bonded-parameterizations/jobs(?:\?.*)?$'), jobs)
    page.route(re.compile(r'/api/bonded-parameterizations$'), start_fit)
    page.route(re.compile(r'/api/bonded-parameterizations/[^/]+/terms$'), terms)
    page.route(re.compile(r'/api/jobs/[^/]+/clone$'), clone)
    page.route(re.compile(r'/api/jobs/[^/]+/mapping-consistency$'), analysis)
    return captured


def open_panel(page, base_url):
    def ready(page):
        expect(page.locator('#optimisation:not([hidden])')).to_be_visible()
        page.wait_for_function(
            "() => document.querySelectorAll('#optimisation-rounds button[data-revision]').length > 0",
            timeout=30000)

    return browser.open_panel(page, base_url, '/detergent-validation/optimisation', ready=ready)


def test_the_panel_lists_rounds_and_terms_and_shows_the_selected_dihedral_distribution(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    expect(page.locator('#optimisation h2')).to_have_text('Optimisation')
    expect(page.get_by_role('tab', name='Optimisation', exact=True)).to_be_visible()
    expect(page.locator('#optimisation-model')).to_be_visible()
    expect(page.locator('#optimisation-refresh')).to_be_visible()
    expect(page.locator('#optimisation-rounds-summary')).to_contain_text('3 revisions')
    expect(page.locator('#optimisation-rounds button[data-revision]')).to_have_count(3)
    expect(page.locator('#optimisation-rounds button[data-revision="4"]')).to_contain_text('Maltose-CG-verification-rev4')
    expect(page.locator('#optimisation-round-summary')).to_contain_text(ROUND)
    expect(page.locator('#optimisation-round-summary')).to_contain_text(AA_RUN)
    expect(page.locator('#optimisation-terms-summary')).to_contain_text('5 terms')
    page.wait_for_function(
        "() => document.querySelector('#optimisation-molecule-plot')?.classList.contains('js-plotly-plot')",
        timeout=30000)
    expect(page.locator('#optimisation-molecule-plot-status')).to_contain_text('Revision 4')
    assert page.evaluate("""() => {
      const plot = document.querySelector('#optimisation-molecule-plot');
      const terms = document.querySelector('#optimisation-terms');
      return plot.compareDocumentPosition(terms) & Node.DOCUMENT_POSITION_FOLLOWING ? true : false;
    }"""), 'the 3D parameterization must sit above the Flexible terms table'
    assert page.evaluate("""() => {
      const host = document.querySelector('#optimisation-molecule-plot');
      const selected = host.data.find(trace => trace.meta === 'term' && trace.line?.width === 10);
      return selected ? selected.name : null;
    }""") == 'constraints · B01 · B02'
    expect(page.locator('#optimisation-engine')).to_have_value('fast-forward')
    expect(page.locator('#optimisation-fit-options')).to_contain_text('Options follow revision 4')
    expect(page.locator('#optimisation-terms tbody tr')).to_have_count(5)
    expect(page.locator('#optimisation-terms')).to_contain_text('centre shifted')
    expect(page.locator('#optimisation-terms')).to_contain_text('wider')
    expect(page.locator('#optimisation-terms')).to_contain_text('peaks shifted')
    expect(page.locator('#optimisation-start-fit')).to_be_disabled()

    page.locator('#optimisation-terms tr[data-term-key="dihedrals:B01|B02|B05|B04"] .optimisation-term-cell').click()

    page.wait_for_function("""() => document.querySelector('#optimisation-molecule-plot').data.some(
      trace => trace.meta === 'term' && trace.line?.width === 10 && String(trace.name).startsWith('dihedrals'))""",
      timeout=30000)
    expect(page.locator('#optimisation-term-detail')).to_be_visible()
    expect(page.locator('#optimisation-term-body')).to_be_visible()
    expect(page.locator('#optimisation-term-detail')).to_contain_text('peaks shifted')
    expect(page.locator('#optimisation-term-detail')).to_contain_text('Dihedral-fit candidate')
    expect(page.locator('#optimisation-term-detail')).to_contain_text('n = 1')
    expect(page.locator('#optimisation-term-chart')).to_be_visible()
    # Loading the view starts no fit and no simulation; the run already had its comparison.
    assert captured['fit'] is None and captured['clone'] is None
    assert not any(path.startswith('/api/jobs/runrev4/clone') for _method, path, _body in captured['requests'])
    assert errors == []


def test_the_sasa_card_draws_one_box_plot_for_the_aa_reference_and_one_for_the_cg_run(dashboard, live_page):
    page, errors = live_page
    install(page)
    open_panel(page, live_page.base_url)

    page.wait_for_function("""() => {
      const host = document.querySelector('#optimisation-sasa-plot');
      return host?.classList.contains('js-plotly-plot') && host.data?.length === 2;
    }""", timeout=30000)
    expect(page.locator('#optimisation-sasa-status')).to_contain_text(
        'AA reference · 1000 frames · CG run · 1000 frames')
    expect(page.locator('#optimisation-sasa-plot')).to_be_visible()
    traces = page.locator('#optimisation-sasa-plot').evaluate(
        "host => host.data.map(trace => ({type: trace.type, name: trace.name, x: trace.x, "
        "lowerfence: trace.lowerfence, q1: trace.q1, median: trace.median, q3: trace.q3, "
        "upperfence: trace.upperfence}))")
    assert traces == [
        {'type': 'box', 'name': 'AA reference', 'x': ['AA reference'], 'lowerfence': [5.5], 'q1': [5.7],
         'median': [5.8], 'q3': [5.9], 'upperfence': [6.0]},
        {'type': 'box', 'name': 'CG run', 'x': ['CG run'], 'lowerfence': [5.6], 'q1': [5.8],
         'median': [5.95], 'q3': [6.1], 'upperfence': [6.3]},
    ]
    assert errors == []


def test_the_sasa_card_states_when_the_run_has_no_samples(dashboard, live_page):
    page, errors = live_page
    rounds = rounds_payload()
    rounds['revisions'][1]['runs'][0]['sasa'] = {
        'available': False, 'reason': 'The SASA stage has no samples for CG run yet.'}
    install(page, rounds=rounds)
    open_panel(page, live_page.base_url)

    expect(page.locator('#optimisation-sasa-status')).to_contain_text('no samples for CG run yet')
    expect(page.locator('#optimisation-sasa-plot')).to_be_hidden()
    assert errors == []


def test_ticked_terms_start_a_fit_from_the_evaluated_revision_with_its_own_options(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    page.locator('#optimisation-terms input[data-fit-term="constraints:B02|B05"]').check()
    page.locator('#optimisation-terms input[data-fit-term="dihedrals:B01|B02|B05|B04"]').check()

    expect(page.locator('#optimisation-start-fit')).to_be_enabled()
    expect(page.locator('#optimisation-start-fit')).to_have_text('Start next fit (2 terms)')
    expect(page.locator('#optimisation-fit-copy')).to_contain_text('against ' + AA_RUN)
    page.locator('#optimisation-start-fit').click()
    expect(page.locator('#optimisation-fit-status')).to_contain_text('Fit completed and wrote revision 5', timeout=30000)

    body = captured['fit']
    assert body['engine'] == 'fast-forward'
    assert body['base_revision'] == 4
    assert body['aa_reference'] == AA_RUN
    assert body['options']['temperature_k'] == 300.0
    assert body['selection'] == [
        {'kind': 'constraints', 'beads': ['B02', 'B05']},
        {'kind': 'dihedrals', 'beads': ['B01', 'B02', 'B05', 'B04']},
    ]
    assert body['mapping']['name'] == 'Maltose model'
    assert errors == []


def test_a_revision_without_a_run_copies_the_tested_run_with_its_new_revision(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    page.locator('#optimisation-rounds button[data-revision="5"]').click()
    expect(page.locator('#optimisation-queue-copy')).to_contain_text('Maltose-CG-verification-rev4')
    expect(page.locator('#optimisation-queue-run')).to_be_enabled()
    page.locator('#optimisation-queue-run').click()
    expect(page.locator('#optimisation-queue-status')).to_contain_text('Verification run queued', timeout=30000)

    body = captured['clone']
    assert body['parameterization'] == {
        'kind': 'revision', 'mapping': PARAM, 'mapping_candidate': MODEL_FILE,
        'revision': 5, 'starting_coordinates': 'stored'}
    assert body['label'] == 'Maltose-CG-verification-rev4 · rev 5'
    assert body['settings'] == RUN_SETTINGS
    assert errors == []


def test_a_tested_revision_can_be_rerun_with_the_same_settings(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    expect(page.locator('#optimisation-queue-copy')).to_contain_text('Re-runs with the settings of ' + ROUND)
    expect(page.locator('#optimisation-queue-run')).to_be_enabled()
    page.locator('#optimisation-queue-run').click()
    expect(page.locator('#optimisation-queue-status')).to_contain_text('Verification run queued', timeout=30000)

    body = captured['clone']
    assert body['label'] == ROUND
    assert body['parameterization'] == {
        'kind': 'revision', 'mapping': PARAM, 'mapping_candidate': MODEL_FILE,
        'revision': 4, 'starting_coordinates': 'stored'}
    assert body['settings'] == RUN_SETTINGS
    assert errors == []


def test_edited_verification_run_settings_override_the_copied_run(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    page.locator('#optimisation-rounds button[data-revision="5"]').click()
    expect(page.locator('#optimisation-run-settings-note')).to_contain_text(ROUND)
    expect(page.locator('#optimisation-run-settings input[name="cg_production_ps"]')).to_have_value('20000')
    expect(page.locator('#optimisation-run-settings input[name="nstlog"]')).to_have_value('2500')
    expect(page.locator('#optimisation-run-settings input[name="nstenergy"]')).to_have_value('1500')
    expect(page.locator('#optimisation-run-settings input[name="mdrun_stepout"]')).to_have_value('1000')
    expect(page.locator('#optimisation-setting-mdrun_gpu')).to_have_value('1')
    page.locator('#optimisation-run-settings input[name="cg_production_ps"]').fill('50000')
    page.locator('#optimisation-run-settings input[name="cg_production_dt_fs"]').fill('10')
    page.locator('#optimisation-run-settings input[name="temperature_k"]').fill('310.5')
    page.locator('#optimisation-run-settings input[name="nstlog"]').fill('3000')
    page.locator('#optimisation-run-settings input[name="nstenergy"]').fill('2000')
    page.locator('#optimisation-run-settings input[name="mdrun_stepout"]').fill('500')
    page.locator('#optimisation-setting-mdrun_gpu').select_option('0')
    expect(page.locator('#optimisation-queue-run')).to_be_enabled()
    page.locator('#optimisation-queue-run').click()
    expect(page.locator('#optimisation-queue-status')).to_contain_text('Verification run queued', timeout=30000)

    body = captured['clone']
    settings = body['settings']
    assert settings['cg_production_ps'] == 50000
    assert settings['cg_production_dt_fs'] == 10
    assert settings['cg_equil_dt_fs'] == 10.0
    assert settings['temperature_k'] == 310.5
    assert settings['mdrun_gpu'] == 0
    # Values the person did not change keep the copied run's settings, including keys the panel does not show.
    assert settings['cg_seed'] == 12345
    assert settings['cg_equil_ps'] == 2000
    assert settings['box_nm'] == 3.0
    assert settings['nstlog'] == 3000 and settings['nstenergy'] == 2000
    assert settings['mdrun_stepout'] == 500
    assert body['label'] == 'Maltose-CG-verification-rev4 · rev 5'
    assert errors == []


def test_a_revision_whose_base_has_no_run_copies_the_nearest_tested_ancestor(dashboard, live_page):
    page, errors = live_page
    rounds = rounds_payload()
    inherited = copy.deepcopy(rounds['revisions'][1]['runs'][0])
    inherited.update(id='runrev3', label='Maltose-CG-verification-rev3')
    rounds['revisions'][1]['runs'] = []
    rounds['revisions'][2]['runs'] = [inherited]
    captured = install(page, rounds=rounds)
    open_panel(page, live_page.base_url)

    page.locator('#optimisation-rounds button[data-revision="5"]').click()
    expect(page.locator('#optimisation-queue-copy')).to_contain_text('Maltose-CG-verification-rev3')
    expect(page.locator('#optimisation-queue-copy')).to_contain_text('revision 3')
    expect(page.locator('#optimisation-queue-run')).to_be_enabled()
    page.locator('#optimisation-queue-run').click()
    expect(page.locator('#optimisation-queue-status')).to_contain_text('Verification run queued', timeout=30000)

    body = captured['clone']
    assert body['label'] == 'Maltose-CG-verification-rev3 · rev 5'
    assert body['parameterization']['revision'] == 5
    assert body['parameterization']['starting_coordinates'] == 'stored'
    assert errors == []


def test_a_saved_verification_preset_loads_into_the_run_settings_and_the_queue(dashboard, live_page):
    page, errors = live_page
    captured = install(page, presets=[PRESET])
    open_panel(page, live_page.base_url)

    select = page.locator('.optimisation-preset-select')
    expect(select.locator('option')).to_have_count(2)
    expect(page.locator('.optimisation-preset-marker')).to_contain_text('Copied run / defaults')
    select.select_option('presetquick')
    page.locator('.optimisation-preset-load').click()
    expect(page.locator('.optimisation-preset-marker')).to_contain_text('Applied preset: Quick verification')
    expect(page.locator('#optimisation-run-settings-note')).to_contain_text('Quick verification')
    expect(page.locator('#optimisation-run-settings input[name="cg_production_ps"]')).to_have_value('5000')
    expect(page.locator('#optimisation-run-settings input[name="cg_production_dt_fs"]')).to_have_value('10')
    expect(page.locator('#optimisation-run-settings input[name="temperature_k"]')).to_have_value('298.15')
    expect(page.locator('#optimisation-setting-mdrun_gpu')).to_have_value('0')
    page.locator('#optimisation-queue-run').click()
    expect(page.locator('#optimisation-queue-status')).to_contain_text('Verification run queued', timeout=30000)

    body = captured['clone']
    assert body['settings']['box_nm'] == 2.5
    assert body['settings']['cg_production_ps'] == 5000
    assert body['settings']['cg_production_dt_fs'] == 10
    assert body['settings']['cg_equil_dt_fs'] == 5
    assert body['settings']['temperature_k'] == 298.15
    assert body['settings']['mdrun_gpu'] == 0
    # Another CG kind's key in a shared preset is dropped rather than sent to a revision run.
    assert 'sugar_entry' not in body['settings']
    # A key the preset does not name still comes from the copied run.
    assert body['settings']['mdrun_stepout'] == 1000
    assert body['settings_preset'] == {'id': 'presetquick', 'name': 'Quick verification'}
    assert errors == []


def test_saving_a_verification_preset_posts_the_full_effective_run_settings(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    page.locator('#optimisation-rounds button[data-revision="5"]').click()
    page.locator('#optimisation-run-settings input[name="cg_production_ps"]').fill('50000')
    page.locator('#optimisation-run-settings input[name="temperature_k"]').fill('310.5')
    page.on('dialog', lambda dialog: dialog.accept('Verification fast'))
    page.locator('.optimisation-preset-save').click()
    expect(page.locator('.optimisation-preset-marker')).to_contain_text('Applied preset: Verification fast', timeout=30000)

    body = captured['preset_save']
    assert body['name'] == 'Verification fast'
    assert body['run_type'] == 'cg' and body['kind'] == 'revision'
    settings = body['settings']
    assert settings['cg_production_ps'] == 50000
    assert settings['cg_production_dt_fs'] == 20.0
    assert settings['cg_equil_dt_fs'] == 10.0
    assert settings['temperature_k'] == 310.5
    assert settings['cg_seed'] == 12345
    assert settings['mdrun_gpu'] == 1
    # Keys the card does not show still travel with the copied run's settings.
    assert settings['box_nm'] == 3.0
    assert settings['mdrun_stepout'] == 1000
    assert 'gpu_sharing' not in settings
    expect(page.locator('.optimisation-preset-select')).to_contain_text('Verification fast')
    assert errors == []


def test_a_model_with_no_run_starts_its_first_verification_run_from_defaults(dashboard, live_page):
    page, errors = live_page
    rounds = rounds_payload()
    for revision in rounds['revisions']:
        revision['runs'] = []
    captured = install(page, rounds=rounds)
    open_panel(page, live_page.base_url)

    expect(page.locator('#optimisation-queue-copy')).to_contain_text('first verification run for revision 5')
    expect(page.locator('#optimisation-queue-run')).to_be_enabled()
    expect(page.locator('#optimisation-run-settings-note')).to_contain_text("CG run type's defaults")
    expect(page.locator('#optimisation-run-settings input[name="nstlog"]')).to_have_value('1000')
    expect(page.locator('#optimisation-run-settings input[name="nstenergy"]')).to_have_value('1000')
    expect(page.locator('#optimisation-run-settings input[name="mdrun_stepout"]')).to_have_value('1000')
    page.locator('#optimisation-queue-run').click()
    expect(page.locator('#optimisation-queue-status')).to_contain_text('Verification run queued', timeout=30000)

    assert captured['first'] == {
        'run_type': 'cg', 'molecule_id': 'Maltose', 'detergent': 'Maltose',
        'molecule_family': 'Swiss-Param', 'gpu_sharing': 'queue',
        'parameterization': {
            'kind': 'revision', 'mapping': PARAM, 'mapping_candidate': MODEL_FILE,
            'revision': 5, 'starting_coordinates': 'stored'},
        **DEFAULTS['values'], 'nstlog': 1000, 'nstenergy': 1000, 'mdrun_stepout': 1000}
    assert errors == []


def test_a_revision_without_an_aa_reference_cannot_queue_a_verification_run(dashboard, live_page):
    page, errors = live_page
    rounds = rounds_payload()
    for revision in rounds['revisions']:
        revision['runs'] = []
    install(page, rounds=rounds)
    open_panel(page, live_page.base_url)

    page.locator('#optimisation-rounds button[data-revision="3"]').click()
    expect(page.locator('#optimisation-queue-run')).to_be_disabled()
    expect(page.locator('#optimisation-queue-copy')).to_contain_text('no AA reference')
    assert errors == []


def test_a_completed_verification_run_without_mapping_consistency_gets_one_queue_request(dashboard, live_page):
    page, errors = live_page
    captured = install(page, rounds=rounds_payload(mapping_consistency='absent'))
    open_panel(page, live_page.base_url)

    expect(page.locator('#optimisation-status')).to_contain_text('Queued mapping-consistency', timeout=30000)
    assert captured['analysis'] == [('/api/jobs/runrev4/mapping-consistency', {})]
    # The panel does not queue the comparison twice in one visit.
    assert len(captured['analysis']) == 1
    assert captured['fit'] is None and captured['clone'] is None
    assert errors == []




def test_a_hand_edit_of_an_angle_saves_a_new_revision_from_the_fitted_one(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    angle = page.locator('#optimisation-terms tr[data-term-key="angles:B01|B02|B05"]')
    angle.locator('input.optimisation-edit-input').nth(1).fill('40')

    expect(page.locator('#optimisation-terms-summary')).to_contain_text('1 edited by hand')
    expect(page.locator('#optimisation-save-manual')).to_be_enabled()
    expect(page.locator('#optimisation-save-manual')).to_have_text('Save new revision (1 term)')
    page.locator('#optimisation-save-manual').click()

    expect(page.locator('#optimisation-manual-status')).to_contain_text('Saved revision 6', timeout=30000)
    body = captured['terms']
    assert body == {
        'mode': 'new', 'revision': 4, 'expected_revision': 4,
        'expected_sha256': 'a' * 63 + '4',
        'terms': [{'id': 'angles:1', 'parameters': [105, 40]}],
    }
    assert errors == []


def test_a_fast_forward_twin_is_one_row_and_the_constraint_row_edits_that_length(dashboard, live_page):
    """Fast-Forward's bond above the threshold is a dormant spring; the active row is its constraint."""
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    expect(page.locator('#optimisation-terms tr[data-term-key="bonds:B02|B05"]')).to_have_count(0)
    constraint = page.locator('#optimisation-terms tr[data-term-key="constraints:B02|B05"]')
    expect(constraint).to_contain_text('Spring twin available')
    expect(constraint.locator('input.optimisation-edit-input')).to_have_count(1)
    constraint.locator('input.optimisation-edit-input').fill('0.250')

    expect(page.locator('#optimisation-save-manual')).to_be_enabled()
    page.locator('#optimisation-save-manual').click()

    expect(page.locator('#optimisation-manual-status')).to_contain_text('Saved revision 6', timeout=30000)
    assert captured['terms']['terms'] == [{'id': 'constraints:2', 'parameters': [0.25]}]
    assert errors == []


def test_a_hand_edit_of_an_initial_revision_is_saved_as_a_new_revision(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    page.locator('#optimisation-rounds button[data-revision="3"]').click()
    angle = page.locator('#optimisation-terms tr[data-term-key="angles:B01|B02|B05"]')
    angle.locator('input.optimisation-edit-input').nth(1).fill('30')
    expect(page.locator('#optimisation-manual-copy')).to_contain_text('as a new revision')
    page.locator('#optimisation-save-manual').click()

    expect(page.locator('#optimisation-manual-status')).to_contain_text('Saved revision 6', timeout=30000)
    assert captured['terms'] == {
        'mode': 'new', 'revision': 3, 'expected_revision': 4,
        'expected_sha256': 'a' * 63 + '3',
        'terms': [{'id': 'angles:1', 'parameters': [105, 30]}],
    }
    assert errors == []


def test_a_pair_switch_to_spring_uses_the_aa_guess_pins_the_form_and_saves_it(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    row = page.locator('#optimisation-terms tr[data-term-key="constraints:B01|B02"]')
    row.locator('.optimisation-seg label').filter(has_text='Spring').click()

    spring = page.locator('#optimisation-terms tr[data-term-key="bonds:B01|B02"]')
    expect(spring).to_be_visible()
    expect(spring.locator('input[data-form-pair="B01|B02"][value="spring"]')).to_be_checked()
    expect(spring.locator('input.optimisation-pin-check')).to_be_checked()
    expect(spring.locator('.optimisation-use-form-guess')).to_be_visible(timeout=30000)
    expect(page.locator('#optimisation-save-manual')).to_be_disabled()

    spring.locator('.optimisation-use-form-guess').click()
    expect(page.locator('#optimisation-save-manual')).to_be_enabled()
    expect(page.locator('#optimisation-save-manual')).to_have_text('Save new revision (1 change)')
    page.locator('#optimisation-save-manual').click()
    expect(page.locator('#optimisation-manual-status')).to_contain_text('Saved revision 6', timeout=30000)

    body = captured['terms']
    assert body['terms'] == []
    assert body['conversions'] == [{'beads': ['B01', 'B02'], 'from': 'rigid', 'to': 'spring',
                                    'parameters': [0.3, 6236]}]
    assert body['pins'] == [{'beads': ['B01', 'B02'], 'form': 'spring', 'keep': True}]
    assert 'additions' not in body
    assert captured['guesses'][0]['kind'] == ['bond']
    assert captured['guesses'][0]['beads'] == ['B01,B02']
    assert captured['guesses'][0]['revision'] == ['4']
    assert errors == []


def test_a_twin_to_spring_reuses_the_stored_spring_without_an_aa_request(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    row = page.locator('#optimisation-terms tr[data-term-key="constraints:B02|B05"]')
    row.locator('.optimisation-seg label').filter(has_text='Spring').click()

    spring = page.locator('#optimisation-terms tr[data-term-key="bonds:B02|B05"]')
    expect(spring).to_be_visible()
    expect(spring.locator('input.optimisation-form-input').nth(1)).to_have_value('10000')
    expect(spring).to_contain_text('Using the stored spring twin')
    expect(page.locator('#optimisation-save-manual')).to_be_enabled()
    assert captured['guesses'] == [], 'a stored spring twin is used before asking the AA trajectory'
    assert errors == []


def test_a_pin_only_save_posts_no_term_change(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    row = page.locator('#optimisation-terms tr[data-term-key="constraints:B01|B02"]')
    row.locator('input.optimisation-pin-check').check()

    expect(page.locator('#optimisation-save-manual')).to_be_enabled()
    expect(page.locator('#optimisation-save-manual')).to_have_text('Save new revision (1 change)')
    page.locator('#optimisation-save-manual').click()
    expect(page.locator('#optimisation-manual-status')).to_contain_text('Saved revision 6', timeout=30000)

    assert captured['terms'] == {
        'mode': 'new', 'revision': 4, 'expected_revision': 4,
        'expected_sha256': 'a' * 63 + '4', 'terms': [],
        'pins': [{'beads': ['B01', 'B02'], 'form': 'rigid', 'keep': True}],
    }
    assert errors == []


def _preview_bead(page, mapping_name):
    page.evaluate(
        """(name) => {
          const host = document.querySelector('#optimisation-add-preview');
          host.emit('plotly_click', {points: [{data: {meta: 'bead'}, customdata: [name]}]});
        }""", mapping_name)
    page.wait_for_function(
        "() => document.querySelector('#optimisation-add-preview')?.dataset.clickReady === 'true'",
        timeout=30000)


def test_adding_a_bond_uses_the_local_preview_and_stages_it_for_save(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    page.locator('#optimisation-open-bond').click()
    expect(page.locator('#optimisation-add-term')).to_be_visible()
    page.wait_for_function(
        "() => document.querySelector('#optimisation-add-preview')?.classList.contains('js-plotly-plot')",
        timeout=30000)
    expect(page.locator('#optimisation-add-term #optimisation-add-preview')).to_be_visible()

    _preview_bead(page, 'M3')
    expect(page.locator('#optimisation-add-bond-a')).to_have_value('B03')
    _preview_bead(page, 'M5')
    expect(page.locator('#optimisation-add-bond-a')).to_have_value('B03')
    expect(page.locator('#optimisation-add-bond-b')).to_have_value('B05')
    assert page.evaluate("""() => {
      const host = document.querySelector('#optimisation-add-preview');
      return host.data.some(trace => trace.meta === 'term' && trace.name.includes('B03'));
    }""")
    expect(page.locator('#optimisation-add-preview-caption')).to_contain_text('Enter a positive length')

    page.locator('#optimisation-add-bond-guess').click()
    expect(page.locator('#optimisation-add-bond-guess-box')).to_be_visible(timeout=30000)
    page.locator('#optimisation-add-bond-use-guess').click()
    expect(page.locator('#optimisation-add-bond-length')).to_have_value('0.315')
    expect(page.locator('#optimisation-add-bond-k')).to_have_value('6236')
    expect(page.locator('#optimisation-add-bond-pin')).to_be_checked()
    expect(page.locator('#optimisation-add-bond-stage')).to_be_enabled()
    page.locator('#optimisation-add-bond-stage').click()

    expect(page.locator('#optimisation-terms-summary')).to_contain_text('1 pending addition')
    expect(page.locator('#optimisation-terms')).to_contain_text('B03 – B05')
    expect(page.locator('#optimisation-save-manual')).to_have_text('Save new revision (1 change)')
    page.locator('#optimisation-save-manual').click()
    expect(page.locator('#optimisation-manual-status')).to_contain_text('Saved revision 6', timeout=30000)

    assert captured['terms'] == {
        'mode': 'new', 'revision': 4, 'expected_revision': 4,
        'expected_sha256': 'a' * 63 + '4', 'terms': [],
        'additions': [{'kind': 'bond', 'beads': ['B03', 'B05'], 'form': 'spring',
                       'parameters': [0.315, 6236], 'keep_form': True}],
    }
    assert captured['guesses'][-1]['kind'] == ['bond']
    assert captured['guesses'][-1]['beads'] == ['B03,B05']
    assert errors == []


def test_adding_a_dihedral_uses_the_aa_guess_and_allows_a_non_chain_quadruple(dashboard, live_page):
    page, errors = live_page
    captured = install(page)
    open_panel(page, live_page.base_url)

    page.locator('#optimisation-open-dihedral').click()
    expect(page.locator('#optimisation-add-term')).to_be_visible()
    page.wait_for_function(
        "() => document.querySelector('#optimisation-add-preview')?.classList.contains('js-plotly-plot')",
        timeout=30000)
    page.locator('#optimisation-add-dih-a').select_option('B01')
    page.locator('#optimisation-add-dih-b').select_option('B02')
    page.locator('#optimisation-add-dih-c').select_option('B05')
    page.locator('#optimisation-add-dih-d').select_option('B03')
    expect(page.locator('#optimisation-add-dih-guess-box')).to_be_hidden()
    page.locator('#optimisation-add-dih-guess').click()
    expect(page.locator('#optimisation-add-dih-guess-box')).to_be_visible(timeout=30000)
    page.locator('#optimisation-add-dih-use-guess').click()
    expect(page.locator('#optimisation-add-dih-phase')).to_have_value('-65')
    expect(page.locator('#optimisation-add-dih-k')).to_have_value('8.4')
    expect(page.locator('#optimisation-add-dih-multiplicity')).to_have_value('2')
    expect(page.locator('#optimisation-add-preview-caption')).to_contain_text('Not a bonded chain; allowed')
    expect(page.locator('#optimisation-add-dih-stage')).to_be_enabled()
    assert page.evaluate("""() => {
      const host = document.querySelector('#optimisation-add-preview');
      return host.data.some(trace => trace.meta === 'term' && trace.name.includes('dihedrals'));
    }""")
    page.locator('#optimisation-add-dih-stage').click()

    expect(page.locator('#optimisation-terms-summary')).to_contain_text('1 pending addition')
    expect(page.locator('#optimisation-terms')).to_contain_text('B01 – B02 – B05 – B03')
    page.locator('#optimisation-save-manual').click()
    expect(page.locator('#optimisation-manual-status')).to_contain_text('Saved revision 6', timeout=30000)

    assert captured['terms'] == {
        'mode': 'new', 'revision': 4, 'expected_revision': 4,
        'expected_sha256': 'a' * 63 + '4', 'terms': [],
        'additions': [{'kind': 'dihedral', 'beads': ['B01', 'B02', 'B05', 'B03'],
                       'function': 1, 'parameters': [-65, 8.4, 2]}],
    }
    assert captured['guesses'][-1]['kind'] == ['dihedral']
    assert captured['guesses'][-1]['beads'] == ['B01,B02,B05,B03']
    assert errors == []
