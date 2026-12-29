"""The Osmotic series panel: the sugar and its refusal, the concentrations and the tally, the duration, the
failure behaviour, and the review.

Every claim here is about behaviour the panel has in a real browser against a real server. Most tests answer the
catalogue from the test, because a fixture workspace has no saved mapping and no prepared solute files, and the
point of those tests is the *panel's* handling of each of the three states a sugar can be in. One test goes
through the real route instead, because a stub cannot tell a wrong URL from a right one.

The two-column layout is measured, not eyeballed: two halves have different `x` and each is about half the form.
A stacked panel renders every control too, so a presence assertion would pass on the failure it exists to catch.
"""
import base64
import copy
import re

from playwright.sync_api import expect

from tests.harness import browser

#: The catalogue the panel reads, in the states the repository is actually in: Maltose has a molecule folder, a
#: saved mapping and its solute files; Sucrose has the first two and is *provisional*; Trehalose is missing one
#: solute file by name; Glucose has a folder in neither place, so it has no mapping and no box.

def _prepared(entry, solute_root, present, missing, *, label=None, ready=True, state='ready', blockers=()):
    return {'kind': 'prepared', 'id': 'prepared', 'name': label or ('M3 reference — ' + entry),
            'label': label or ('M3 reference — ' + entry), 'solute_model_kind': 'prepared',
            'solute_root': solute_root, 'entry': entry, 'source': 'references/martini_v3.0.0_sugars_v2.itp',
            'verified': True, 'ready': ready, 'state': state, 'blockers': list(blockers),
            'solute_files_present': present, 'solute_files_missing': list(missing)}


#: The catalogue the panel reads, in the states the repository is actually in: Maltose has its prepared
#: Fast-Forward solute files; Sucrose has raw mappings only and is *provisional*; Trehalose is missing one solute
#: file by name; Glucose has a folder in neither place and no complete model. A raw mapping is never a solute model.
CATALOGUE = {
    'sugars': [
        {'molecule_id': 'Maltose', 'label': 'Maltose', 'molecule_folder': True,
         'mappings': [{'file': 'mapping_candidate_maltose.json', 'name': 'Maltose carbohydrate paper draft',
                       'raw_only': True}],
         'raw_mappings': [{'file': 'mapping_candidate_maltose.json', 'name': 'Maltose carbohydrate paper draft'}],
         'solute_root': '/scratch/workspace/osmotic/maltose',
         'solute_files': ['solute.gro', 'solute.itp', 'water.gro'],
         'solute_files_present': 3, 'solute_files_missing': [], 'ready': True, 'state': 'ready', 'blockers': [],
         'solute_models': [_prepared('MAL', '/scratch/workspace/osmotic/maltose', 3, [],
                                     label='Prepared solute files — Fast-Forward fit')],
         'prepared_model': _prepared('MAL', '/scratch/workspace/osmotic/maltose', 3, [],
                                     label='Prepared solute files — Fast-Forward fit'),
         'imported_models': [], 'provisional': False},
        {'molecule_id': 'Sucrose', 'label': 'Sucrose', 'molecule_folder': True,
         'mappings': [{'file': 'mapping_candidate_sucrose.json', 'name': 'Sucrose carbohydrate paper draft',
                       'raw_only': True}],
         'raw_mappings': [{'file': 'mapping_candidate_sucrose.json', 'name': 'Sucrose carbohydrate paper draft'}],
         'solute_root': '/scratch/workspace/osmotic/sucrose',
         'solute_files': ['solute.gro', 'solute.itp', 'water.gro'],
         'solute_files_present': 0,
         'solute_files_missing': ['solute.gro', 'solute.itp', 'water.gro'],
         'ready': False, 'state': 'blocked',
         'blockers': ['Solute files not prepared: /scratch/workspace/osmotic/sucrose is missing solute.gro, '
                      'solute.itp, water.gro',
                      'The mapping is provisional: the recogniser maps one hexopyranose ring and preserves the rest '
                      'as a draft, so a generated Sucrose mapping is a diagnostic input rather than an official '
                      'Martini parameter set'],
         'solute_models': [_prepared('SUCR', '/scratch/workspace/osmotic/sucrose', 0,
                                     ['solute.gro', 'solute.itp', 'water.gro'],
                                     ready=False, state='blocked',
                                     blockers=['Solute files not prepared: /scratch/workspace/osmotic/sucrose is '
                                               'missing solute.gro, solute.itp, water.gro'])],
         'prepared_model': _prepared('SUCR', '/scratch/workspace/osmotic/sucrose', 0,
                                     ['solute.gro', 'solute.itp', 'water.gro'],
                                     ready=False, state='blocked',
                                     blockers=['Solute files not prepared: /scratch/workspace/osmotic/sucrose is '
                                               'missing solute.gro, solute.itp, water.gro']),
         'imported_models': [], 'provisional': True},
        {'molecule_id': 'Trehalose', 'label': 'Trehalose', 'molecule_folder': True,
         'mappings': [], 'raw_mappings': [],
         'solute_root': '/scratch/workspace/osmotic/trehalose',
         'solute_files': ['solute.gro', 'solute.itp', 'water.gro'],
         'solute_files_present': 2, 'solute_files_missing': ['water.gro'],
         'ready': False, 'state': 'blocked',
         'blockers': ['Solute files not prepared: /scratch/workspace/osmotic/trehalose is missing water.gro'],
         'solute_models': [_prepared('TREH', '/scratch/workspace/osmotic/trehalose', 2, ['water.gro'],
                                     ready=False, state='blocked',
                                     blockers=['Solute files not prepared: /scratch/workspace/osmotic/trehalose is '
                                               'missing water.gro'])],
         'prepared_model': _prepared('TREH', '/scratch/workspace/osmotic/trehalose', 2, ['water.gro'],
                                     ready=False, state='blocked',
                                     blockers=['Solute files not prepared: /scratch/workspace/osmotic/trehalose is '
                                               'missing water.gro']),
         'imported_models': [], 'provisional': False},
        {'molecule_id': 'Glucose', 'label': 'Glucose', 'molecule_folder': False, 'mappings': [],
         'raw_mappings': [],
         'solute_root': '/scratch/workspace/osmotic/glucose',
         'solute_files': ['solute.gro', 'solute.itp', 'water.gro'],
         'solute_files_present': 0,
         'solute_files_missing': ['solute.gro', 'solute.itp', 'water.gro'],
         'ready': False, 'state': 'refused',
         'blockers': ['No saved CG mapping: Glucose has no folder under molecules/, so it has no mapping candidate '
                      'to build one from'],
         'solute_models': [_prepared('GLC', '/scratch/workspace/osmotic/glucose', 0,
                                     ['solute.gro', 'solute.itp', 'water.gro'],
                                     ready=False, state='blocked',
                                     blockers=['Solute files not prepared: /scratch/workspace/osmotic/glucose is '
                                               'missing solute.gro, solute.itp, water.gro'])],
         'prepared_model': _prepared('GLC', '/scratch/workspace/osmotic/glucose', 0,
                                     ['solute.gro', 'solute.itp', 'water.gro'],
                                     ready=False, state='blocked',
                                     blockers=['Solute files not prepared: /scratch/workspace/osmotic/glucose is '
                                               'missing solute.gro, solute.itp, water.gro']),
         'imported_models': [], 'provisional': False},
    ],
    'solute_files': ['solute.gro', 'solute.itp', 'water.gro'],
    'molality_range': [0.0, 2.5],
    'ns_per_day': 2400.0,
    'defaults': {'duration_ns': 500, 'temperature_k': 308.15, 'production_ps': 500000.0,
                 'equilibration_ps': 10000.0, 'output_interval_ps': 10.0, 'restraint_target': 'com',
                 'mdrun_ntomp': 4, 'mdrun_ranks': 1, 'mdrun_cpt': 10, 'attempts_max': 3},
    'setup': {'box_nm': [5.04156, 5.04156, 10.08312], 'box_volume_nm3': 256.286,
              'dividing_area_nm2': 25.41733, 'confinement_nm': 2.52078,
              'confinement_kj_mol_nm2': 1000.0, 'restraint_target': 'com',
              'restraint_targets': [
                  {'value': 'com', 'label': 'COM — one flat-bottom wall pair per molecule (native pull)'},
                  {'value': 'bead', 'label': 'Per bead — one flat-bottom z layer per physical solute bead '
                                              '(native position restraints)'}],
              'restraint_kj_mol_nm2': 10000.0, 'mdrun_ntomp': 4, 'mdrun_ranks': 1,
              'placement': 'polyply', 'polyply': '/scratch/tools/polyply',
              'gpus': [{'index': 0, 'name': 'GPU zero'}, {'index': 1, 'name': 'GPU one'}],
              'default_gpus': [0, 1]},
}


def serve_catalogue(page, catalogue=None):
    """Answer the catalogue from the test. The series reader and the run list are answered by the same call,
    because they are two more requests the panel makes on mount: `test_the_series_as_it_stands_...` and
    `test_the_run_list_is_asked_for_this_run_type_alone` register their own answers after this one, and a later
    registration is the one that wins."""
    serve_conditions(page)
    serve_series(page)
    serve_jobs(page)
    page.route(re.compile(r'/api/osmotic/catalogue'),
               lambda route: route.fulfill(json=catalogue or CATALOGUE))


def serve_conditions(page, conditions=None):
    page.route(re.compile(r'/api/osmotic/conditions'),
               lambda route: route.fulfill(json={'molecule_id': 'Maltose',
                                                 'citation': 'references/carbohydrate_osmotic_pressure_308K-v2.csv',
                                                 'conditions': conditions or [], 'measured': 0, 'total': 0,
                                                 'attempts_on_disk': 0}))


def serve_series(page, series=None):
    """The per-run comparison reader; the setup test is not about a figure or a rail."""
    body = {'series': series or [],
            'citation': 'references/carbohydrate_osmotic_pressure_308K-v2.csv',
            'measured_temperature_k': 308.15, 'max_series': 9}

    def answer(route):
        if route.request.method == 'GET':
            route.fulfill(json=body)
        else:
            route.fallback()

    page.route(re.compile(r'/api/osmotic/series'), answer)


def _series_row(run_id, conditions, *, expected=None, status='completed'):
    """One comparison row as `GET /api/osmotic/series` returns it, for the panel's reader and rail."""
    measured = sum(1 for condition in conditions if condition.get('measured'))
    return {
        'run_id': run_id, 'label': 'Maltose · Prepared solute files — Fast-Forward fit', 'molecule_id': 'Maltose',
        'solute_model': {'kind': 'prepared', 'label': 'Prepared solute files — Fast-Forward fit'},
        'status': status, 'temperature_k': 308.15, 'production_ps': 500000.0, 'equilibration_ps': 10000.0,
        'output_interval_ps': 10.0, 'duration_ns': 500.0, 'equilibration_ns': 10.0,
        'conditions': conditions, 'expected_molalities': expected or [c.get('molality_requested') for c in conditions],
        'n_conditions': len(conditions), 'n_measured': measured, 'warnings': [], 'updated_at': 1.0,
    }


def serve_jobs(page, jobs=None, total=None):
    """The run list, as the run-type filter answers it: `{jobs, total, page, limit}`."""
    body = {'jobs': jobs or [], 'total': len(jobs or []) if total is None else total, 'page': 1, 'limit': 20}
    page.route(re.compile(r'/api/jobs\?'),
               lambda route: route.fulfill(json=body))


def open_panel(page, base_url):
    def ready(page):
        expect(page.locator('#osmotic-pressure:not([hidden])')).to_be_visible()
        page.wait_for_function("() => document.querySelectorAll('.osmotic-sugar option').length > 1", timeout=30000)

    return browser.open_panel(page, base_url, '/detergent-validation/osmotic-pressure', ready=ready)


def choose(page, molecule_id):
    page.locator('.osmotic-sugar').select_option(molecule_id)


def test_the_panel_offers_the_sugar_the_concentrations_the_duration_and_the_review(dashboard, live_page):
    """The panel exists, named as the mock names it, with the five measured points as its default."""
    page, errors = live_page
    serve_catalogue(page)
    open_panel(page, live_page.base_url)

    expect(page.locator('#osmotic-pressure h2')).to_have_text('Osmotic series')
    expect(page.locator('#subtabs .subtab[aria-selected=true]')).to_contain_text('Osmotic series')

    options = page.evaluate("() => Array.from(document.querySelectorAll('.osmotic-sugar option')).map(o => o.value)")
    assert options == ['Maltose', 'Sucrose', 'Trehalose', 'Glucose'], options
    # The ready sugar opens selected, so the panel is usable without a decision nobody has made yet.
    assert page.locator('.osmotic-sugar').input_value() == 'Maltose'

    # The default set is the five measured points, and the 0.0 control is not among them.
    values = page.evaluate("() => Array.from(document.querySelectorAll('.osmotic-conc-row input')).map(i => i.value)")
    assert values == ['0.5', '1', '1.5', '2', '2.5'], values
    expect(page.locator('.osmotic-count-line')).to_have_text('5 runs · 2,500 ns')
    expect(page.locator('.osmotic-count-detail')).to_contain_text('0.5, 1.0, 1.5, 2.0, 2.5 molal · 500 ns each')
    assert page.locator('[name=osmotic_duration_ns]').input_value() == '500'

    # The review names every value the series will carry.
    expect(page.locator('.osmotic-summary-sugar')).to_have_text('Maltose')
    expect(page.locator('.osmotic-summary-mapping')).to_have_text('Prepared solute files — Fast-Forward fit')
    expect(page.locator('.osmotic-summary-solute')).to_contain_text('3 of 3 present')
    expect(page.locator('.osmotic-summary-count')).to_have_text('5')
    expect(page.locator('.osmotic-summary-conc')).to_have_text('0.5, 1.0, 1.5, 2.0, 2.5 molal')
    expect(page.locator('.osmotic-summary-duration')).to_have_text('500 ns each · 2,500 ns total')
    expect(page.locator('.osmotic-summary-gpus')).to_have_text('2 selected (0, 1)')
    expect(page.locator('.osmotic-summary-temp')).to_have_text('308.15 K')
    expect(page.locator('.osmotic-review-status')).to_have_text('Ready')
    expect(page.locator('.osmotic-start')).to_be_enabled()
    expect(page.locator('.osmotic-start')).to_have_text('Queue series on GPU')

    # The standing values are shown rather than offered, each with the number the pipeline reads.
    setup = page.locator('.osmotic-setup-table').inner_text()
    assert '5.04156' in setup and '25.41733' in setup and '2.52078' in setup and '1000' in setup
    assert 'polyply' in setup and '10000' in setup
    assert 'COM' in setup and 'per bead' in setup and 'funct 2, g 5' in setup
    assert errors == []


def test_the_concentrations_add_remove_edit_and_the_tally_follows(dashboard, live_page):
    """The count equals the rows and the total equals count x duration, in every state."""
    page, errors = live_page
    serve_catalogue(page)
    open_panel(page, live_page.base_url)

    page.locator('.osmotic-add-conc').click()
    expect(page.locator('.osmotic-conc-row')).to_have_count(6)
    expect(page.locator('.osmotic-count-line')).to_have_text('6 runs · 3,000 ns')

    page.locator('.osmotic-conc-row').nth(5).locator('.osmotic-conc-remove').click()
    expect(page.locator('.osmotic-conc-row')).to_have_count(5)
    expect(page.locator('.osmotic-count-line')).to_have_text('5 runs · 2,500 ns')

    # Four rows at 500 ns each is 2,000 ns, and the duration is a number the tally re-reads on every keystroke.
    page.locator('.osmotic-conc-row').nth(4).locator('.osmotic-conc-remove').click()
    expect(page.locator('.osmotic-conc-row')).to_have_count(4)
    expect(page.locator('.osmotic-count-line')).to_have_text('4 runs · 2,000 ns')
    assert page.locator('.osmotic-summary-count').inner_text() == '4'
    assert page.locator('.osmotic-summary-duration').inner_text() == '500 ns each · 2,000 ns total'

    page.locator('[name=osmotic_duration_ns]').fill('250')
    expect(page.locator('.osmotic-count-line')).to_have_text('4 runs · 1,000 ns')

    # Reset restores exactly the five measured points -- the concentrations, which is what its label names. The
    # duration is the user's own number and Reset leaves it alone.
    page.locator('.osmotic-reset-conc').click()
    values = page.evaluate("() => Array.from(document.querySelectorAll('.osmotic-conc-row input')).map(i => i.value)")
    assert values == ['0.5', '1', '1.5', '2', '2.5'], values
    assert page.locator('[name=osmotic_duration_ns]').input_value() == '250'
    expect(page.locator('.osmotic-count-line')).to_have_text('5 runs · 1,250 ns')
    assert errors == []


def test_a_molality_outside_the_paper_range_is_refused_at_the_row_and_excluded_from_the_count(dashboard, live_page):
    """The bound is the run type's own (`osmic_box.MOLALITY_RANGE`, 0.0-2.5), it is named, and nothing is queued until fixed."""
    page, errors = live_page
    serve_catalogue(page)
    open_panel(page, live_page.base_url)

    page.locator('.osmotic-conc-row').first.locator('input').fill('3.0')
    warning = page.locator('.osmotic-range-warning')
    expect(warning).to_be_visible()
    expect(warning).to_contain_text('3.0')
    expect(warning).to_contain_text('0.0–2.5')
    # The offending row is out of the count, so five rows with one bad read four.
    expect(page.locator('.osmotic-count-line')).to_have_text('4 runs · 2,000 ns')
    expect(page.locator('.osmotic-start')).to_be_disabled()

    # The bound is inclusive at 2.5, so the top measured point is not refused.
    page.locator('.osmotic-conc-row').first.locator('input').fill('2.5')
    expect(warning).to_be_hidden()
    expect(page.locator('.osmotic-count-line')).to_have_text('5 runs · 2,500 ns')
    expect(page.locator('.osmotic-start')).to_be_enabled()

    # A 0.0 row is legitimate, counted, and says what it is: the control, with no measurement.
    page.locator('.osmotic-conc-row').first.locator('input').fill('0.0')
    expect(page.locator('.osmotic-count-line')).to_have_text('5 runs · 2,500 ns')
    expect(page.locator('.osmotic-conc-row').first).to_contain_text('pure-solvent control')
    expect(page.locator('.osmotic-start')).to_be_enabled()
    assert errors == []


def test_a_sugar_with_no_mapping_is_refused_with_the_reason_and_start_is_disabled(dashboard, live_page):
    """Refuse with a reason, never a generic 'cannot run': the refusal names the missing mapping."""
    page, errors = live_page
    serve_catalogue(page)
    open_panel(page, live_page.base_url)

    choose(page, 'Glucose')
    status = page.locator('.osmotic-sugar-status')
    expect(status).to_contain_text('Refused')
    expect(status).to_contain_text('Glucose has no folder under molecules/')
    expect(page.locator('.osmotic-review-status')).to_have_text('Blocked')
    expect(page.locator('.osmotic-start')).to_be_disabled()
    expect(page.locator('.osmotic-review-note')).to_contain_text('no complete solute model')
    assert errors == []


def test_a_sugar_with_a_mapping_but_no_solute_files_names_the_file_that_is_missing(dashboard, live_page):
    """Blocked is not refused: the mapping exists and the file that is not there is named in the text."""
    page, errors = live_page
    serve_catalogue(page)
    open_panel(page, live_page.base_url)

    choose(page, 'Trehalose')
    status = page.locator('.osmotic-sugar-status')
    expect(status).to_contain_text('Blocked')
    expect(status).to_contain_text('water.gro')
    expect(page.locator('.osmotic-start')).to_be_disabled()

    # Sucrose says the second thing the repository says about it: the mapping is provisional.
    choose(page, 'Sucrose')
    expect(page.locator('.osmotic-sugar-status')).to_contain_text('provisional')

    panel_text = page.locator('#osmotic-pressure').inner_text()
    assert 'does not establish scientific validation' in panel_text, panel_text[-600:]
    assert errors == []


def test_the_two_halves_sit_side_by_side_and_stack_at_the_breakpoint(dashboard, live_page):
    """Measured, not merely present: twelve tracks, different x, each about half the form; one column at 1000 px."""
    page, errors = live_page
    serve_catalogue(page)
    open_panel(page, live_page.base_url)

    tracks = page.evaluate("() => getComputedStyle(document.querySelector('.osmotic-layout')).gridTemplateColumns")
    assert len(tracks.split()) == 12, tracks

    form = page.locator('.osmotic-layout').bounding_box()
    inputs = page.locator('.osmotic-inputs').bounding_box()
    settings = page.locator('.osmotic-settings').bounding_box()
    assert inputs['x'] < settings['x'], (inputs, settings)
    browser.assert_side_by_side(page, '.osmotic-inputs', '.osmotic-settings')
    assert settings['x'] + settings['width'] <= form['x'] + form['width'] + 1, 'the right half leaves the form'
    half = form['width'] / 2
    assert abs(inputs['width'] - half) <= 20, (inputs['width'], half)
    assert abs(settings['width'] - half) <= 20, (settings['width'], half)

    page.set_viewport_size({'width': 1000, 'height': 900})
    stacked = (page.locator('.osmotic-inputs').bounding_box(), page.locator('.osmotic-settings').bounding_box())
    assert stacked[1]['y'] >= stacked[0]['y'] + stacked[0]['height'] - 1, stacked

    # And nothing in the panel widens the page past its minimum width. The failure choice's own labels were the one
    # place it did: a bare text node in a flex row did not shrink, so it ran past the card at every width.
    page.set_viewport_size({'width': 390, 'height': 844})
    browser.assert_dashboard_minimum_width(page)
    assert errors == []


def test_clearing_every_gpu_refuses_the_queue_and_names_why(dashboard, live_page):
    """A series needs at least one device when the host offered devices; the start is disabled with that reason."""
    page, errors = live_page
    serve_catalogue(page)
    open_panel(page, live_page.base_url)

    for box in page.locator('.osmotic-gpu-option input').all():
        box.uncheck()
    expect(page.locator('.osmotic-summary-gpus')).to_have_text('none selected')
    expect(page.locator('.osmotic-review-status')).to_have_text('No GPUs')
    expect(page.locator('.osmotic-review-note')).to_contain_text('select at least one GPU')
    expect(page.locator('.osmotic-start')).to_be_disabled()
    assert errors == []


def test_the_panel_queues_the_payload_the_osmotic_route_reads(dashboard, live_page):
    """The body carries the keys `routes/osmotic.series_api` reads, and nothing it would refuse."""
    page, errors = live_page
    posted = {}
    serve_catalogue(page)

    def queue(route):
        if route.request.method != 'POST':
            route.fallback()
            return
        posted.update(route.request.post_data_json or {})
        route.fulfill(status=201, json={'series_id': 'abc123abc123', 'run_id': 'run000000001',
                                        'count': 5, 'molalities': [0.5, 1.0, 1.5, 2.0, 2.5]})

    page.route(re.compile(r'/api/osmotic/series'), queue)
    open_panel(page, live_page.base_url)
    expect(page.locator('.osmotic-start')).to_be_enabled()
    page.locator('.osmotic-start').click()

    # The notice names the count, the run and the series: one run owns the concentrations.
    expect(page.locator('#notice')).to_contain_text('5 conditions', timeout=30000)
    expect(page.locator('#notice')).to_contain_text('run run000000001')
    expect(page.locator('#notice')).to_contain_text('abc123abc123')
    assert posted == {
        'molecule_id': 'Maltose',
        'solute_model_kind': 'prepared',
        'molalities': [0.5, 1.0, 1.5, 2.0, 2.5],
        'osmotic_production_ps': 500000,
        'osmotic_equilibration_ps': 10000,
        'osmotic_output_interval_ps': 10,
        'mdrun_ntomp': 4,
        'mdrun_ranks': 1,
        'mdrun_cpt': 10,
        'osmotic_attempts_max': 3,
        'temperature_k': 308.15,
        'restraint_target': 'com',
        'gpu_sharing': 'queue',
        'solute_root': '/scratch/workspace/osmotic/maltose',
        'mdrun_gpus': [0, 1],
    }, posted
    assert errors == []


def test_the_run_settings_are_editable_and_the_review_and_payload_follow_them(dashboard, live_page):
    """CPU threads, ranks, checkpoint, retries and durations are the run's own settings, not standing facts."""
    page, errors = live_page
    posted = {}
    serve_catalogue(page)

    def queue(route):
        if route.request.method != 'POST':
            route.fallback()
            return
        posted.update(route.request.post_data_json or {})
        route.fulfill(status=201, json={'series_id': 'settings0001', 'run_id': 'run000000004',
                                        'count': 5, 'molalities': [0.5, 1.0, 1.5, 2.0, 2.5]})

    page.route(re.compile(r'/api/osmotic/series'), queue)
    open_panel(page, live_page.base_url)

    page.locator('[name=osmotic_mdrun_ntomp]').fill('2')
    page.locator('[name=osmotic_mdrun_ranks]').fill('1')
    page.locator('[name=osmotic_mdrun_cpt]').fill('15')
    page.locator('[name=osmotic_attempts_max]').fill('5')
    page.locator('[name=osmotic_equilibration_ns]').fill('4')
    page.locator('[name=osmotic_output_interval_ps]').fill('5')
    page.locator('[name=osmotic_restraint_target]').select_option('bead')
    expect(page.locator('.osmotic-summary-cpu')).to_have_text('2 CPU cores per condition (threads 2 × ranks 1)')
    expect(page.locator('.osmotic-summary-checkpoint')).to_have_text('15 min')
    expect(page.locator('.osmotic-summary-equilibration')).to_have_text('4 ns')
    expect(page.locator('.osmotic-summary-output')).to_have_text('5 ps')
    expect(page.locator('.osmotic-summary-onfail')).to_contain_text('up to 5 attempts')
    expect(page.locator('.osmotic-summary-walls')).to_contain_text('Per bead')

    page.locator('.osmotic-start').click()
    expect(page.locator('#notice')).to_contain_text('settings0001', timeout=30000)
    assert posted['mdrun_ntomp'] == 2, posted
    assert posted['mdrun_ranks'] == 1, posted
    assert posted['mdrun_cpt'] == 15, posted
    assert posted['osmotic_attempts_max'] == 5, posted
    assert posted['osmotic_equilibration_ps'] == 4000, posted
    assert posted['osmotic_output_interval_ps'] == 5, posted
    assert posted['restraint_target'] == 'bead', posted
    assert errors == []


def test_the_panel_renders_the_route_it_is_wired_to(dashboard, live_page, monkeypatch):
    """No stub: the real catalogue answers, so a wrong URL or a missing section cannot pass as a working panel."""
    from dashboard.execution import tools as execution_tools

    page, errors = live_page
    monkeypatch.setattr(execution_tools, 'tool_path',
                        lambda command, *args, **kwargs: '/scratch/tools/polyply'
                        if command == 'polyply' else None)
    serve_conditions(page)
    open_panel(page, live_page.base_url)

    # The registry names four sugars; Lactose is a fifth sugar folder the recogniser accepts, and the order is
    # the catalogue's own folder order.
    options = page.evaluate("() => Array.from(document.querySelectorAll('.osmotic-sugar option')).map(o => o.value)")
    assert options == ['Swiss-Param/Glucose', 'Swiss-Param/Lactose', 'Swiss-Param/Maltose',
                       'Swiss-Param/Sucrose', 'Swiss-Param/Trehalose'], options
    families = page.evaluate(
        "() => Array.from(document.querySelectorAll('.osmotic-family option')).map(o => o.value)")
    assert families == ['Swiss-Param'], families
    # Glucose has no prepared solute files but its published GLC entry is offered, so the panel is usable
    # without a saved mapping or a parameterization round.
    expect(page.locator('.osmotic-sugar-status')).to_contain_text('Ready')
    expect(page.locator('.osmotic-sugar-status')).to_contain_text('published Martini 3')
    expect(page.locator('.osmotic-mapping')).to_have_value('reference')
    expect(page.locator('.osmotic-start')).to_be_enabled()
    assert errors == []


def test_the_family_selector_filters_the_sugars(dashboard, live_page):
    """Choosing a family narrows the sugar picker to that family's molecules."""
    page, errors = live_page
    catalogue = copy.deepcopy(CATALOGUE)
    catalogue['families'] = ['CGenFF', 'Swiss-Param']
    catalogue['sugars'] = [{key: value for key, value in sugar.items() if key != 'molecule_family'}
                           | {'molecule_family': 'Swiss-Param'} for sugar in catalogue['sugars']]
    extra = copy.deepcopy(catalogue['sugars'][0])
    extra.update({'molecule_id': 'CGenFFSugar', 'label': 'CGenFFSugar', 'molecule_family': 'CGenFF',
                  'ready': False, 'state': 'blocked', 'blockers': ['No solute model']})
    catalogue['sugars'].insert(0, extra)
    serve_catalogue(page, catalogue)
    open_panel(page, live_page.base_url)

    families = page.evaluate(
        "() => Array.from(document.querySelectorAll('.osmotic-family option')).map(o => o.value)")
    assert families == ['CGenFF', 'Swiss-Param'], families
    assert page.locator('.osmotic-family').input_value() == 'Swiss-Param'
    page.locator('.osmotic-family').select_option('CGenFF')
    page.wait_for_function(
        "() => Array.from(document.querySelectorAll('.osmotic-sugar option'))"
        "  .map(o => o.value).join(',') === 'CGenFF/CGenFFSugar'", timeout=30000)
    assert errors == [], errors


def test_the_series_as_it_stands_is_rendered_from_the_route_and_not_recomputed(dashboard, live_page):
    """The control row has no measurement by construction and is shown as a row, not dropped; no curve is drawn."""
    page, errors = live_page
    serve_catalogue(page)
    # Registered after `serve_catalogue`, so this answer is the one the panel's reader gets.
    serve_series(page, series=[_series_row('series000001', [
        {'molality_requested': 0.0, 'molality': 0.0, 'solute_molecules': 0, 'state': 'complete',
         'measured': None, 'reference': None, 'ratio': None},
        {'molality_requested': 0.5, 'molality': 0.5, 'solute_molecules': 70, 'state': 'complete',
         'measured': {'pressure_bar': 13.04, 'pressure_error_bar': 0.44, 'frames': 50001},
         'reference': {'pressure_bar': 13.00, 'interpolated': False, 'extrapolated': True}, 'ratio': 1.003},
    ], expected=[0.0, 0.5])])
    open_panel(page, live_page.base_url)

    rows = page.locator('.osmotic-series-rows tr')
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text('— control')
    expect(rows.nth(1)).to_contain_text('13.040 ± 0.440 bar')
    expect(rows.nth(1)).to_contain_text('13.00 bar*')
    expect(page.locator('.osmotic-reader-source')).to_contain_text(
        'references/carbohydrate_osmotic_pressure_308K-v2.csv')
    expect(page.locator('.osmotic-reader-source')).to_contain_text('extrapolated')
    assert errors == []


# --- the run list, through the run-type filter ------------------------------------------------------------------

def test_the_run_list_is_asked_for_this_run_type_alone(dashboard, live_page):
    """The panel asks `/api/jobs` for `run_type=osmotic`, and renders the runs it is given.

    This is the panel's half of the filter: without it the run list would be every run in the repository, and the
    panel would be filtering in the browser after a page had already been chosen.
    """
    page, errors = live_page
    asked = []

    def jobs(route):
        asked.append(route.request.url)
        route.fulfill(json={'jobs': [
            {'id': 'series000001', 'label': 'Maltose osmotic series · 5 conditions', 'status': 'completed',
             'run_type': 'osmotic', 'settings': {'molalities': [0.5, 1.0, 1.5, 2.0, 2.5]}},
            {'id': 'series000002', 'label': 'Maltose osmotic series · 2 conditions', 'status': 'failed',
             'run_type': 'osmotic', 'settings': {'molalities': [0.5, 1.0]}},
        ], 'total': 2, 'page': 1, 'limit': 20})

    serve_catalogue(page)
    page.route(re.compile(r'/api/jobs\?'), jobs)
    open_panel(page, live_page.base_url)

    expect(page.locator('.osmotic-run-rows tr')).to_have_count(2)
    assert all('run_type=osmotic' in url for url in asked), asked
    rows = page.locator('.osmotic-run-rows tr')
    expect(rows.nth(0)).to_contain_text('series000001')
    expect(rows.nth(0)).to_contain_text('completed')
    expect(rows.nth(0)).to_contain_text('5')
    expect(rows.nth(1)).to_contain_text('series000002')
    expect(page.locator('.osmotic-runs-note')).to_contain_text('2 of 2 run(s)')
    assert errors == []


def test_a_condition_that_failed_is_a_row_that_says_so(dashboard, live_page):
    """The gap a series leaves is shown as failed -- not as a condition nobody has got to yet."""
    page, errors = live_page
    serve_catalogue(page)
    serve_series(page, series=[_series_row('series000001', [
        {'molality_requested': 0.5, 'molality': 0.5, 'solute_molecules': 70, 'state': 'failed',
         'measured': None, 'reference': None, 'ratio': None},
        {'molality_requested': 1.0, 'molality': 1.0, 'solute_molecules': 0, 'state': 'complete',
         'measured': None, 'reference': None, 'ratio': None},
    ], expected=[0.5, 1.0])])
    open_panel(page, live_page.base_url)

    rows = page.locator('.osmotic-series-rows tr')
    expect(rows).to_have_count(2)
    expect(rows.nth(0)).to_contain_text('— failed')
    expect(rows.nth(1)).to_contain_text('— not simulated')
    assert errors == []


def test_an_imported_cg_model_is_listed_and_queued_instead_of_a_mapping(dashboard, live_page):
    """The panel offers a carbohydrate's imported model beside its mapping and posts the imported id and folder."""
    page, errors = live_page
    catalogue = copy.deepcopy(CATALOGUE)
    maltose = catalogue['sugars'][0]
    maltose['mappings'] = []
    maltose['mapping_ready'] = False
    maltose['solute_models'] = []
    maltose['prepared_model'] = None
    maltose['imported_models'] = [{
        'id': '0123456789abcdef', 'name': 'Imported Maltose', 'molecule_id': 'Maltose',
        'residue': 'MALT', 'beads': 5, 'charge': 0.0, 'preprocess': 'passed',
        'solute_root': '/scratch/workspace/imported_cg/0123456789abcdef',
        'solute_files': ['solute.gro', 'solute.itp', 'water.gro'],
        'solute_files_present': 3, 'solute_files_missing': [],
        'ready': True, 'state': 'ready', 'blockers': [],
    }]
    maltose['state'] = 'ready'
    maltose['ready'] = True
    maltose['blockers'] = []
    posted = {}
    serve_catalogue(page, catalogue)

    def queue(route):
        if route.request.method != 'POST':
            route.fallback()
            return
        posted.update(route.request.post_data_json or {})
        route.fulfill(status=201, json={'series_id': 'imported0001', 'run_id': 'run000000003',
                                        'count': 5, 'molalities': [0.5, 1.0, 1.5, 2.0, 2.5]})

    page.route(re.compile(r'/api/osmotic/series'), queue)
    open_panel(page, live_page.base_url)

    expect(page.locator('.osmotic-imported')).to_have_value('0123456789abcdef')
    expect(page.locator('.osmotic-mapping')).to_be_disabled()
    expect(page.locator('.osmotic-summary-mapping')).to_contain_text('Imported Maltose')
    expect(page.locator('.osmotic-sugar-status')).to_contain_text('Imported CG model')
    expect(page.locator('.osmotic-start')).to_be_enabled()
    page.locator('.osmotic-start').click()
    expect(page.locator('#notice')).to_contain_text('imported0001', timeout=30000)
    assert posted['imported_id'] == '0123456789abcdef'
    assert posted['solute_root'] == '/scratch/workspace/imported_cg/0123456789abcdef'
    assert 'mapping_candidate' not in posted
    assert posted['molecule_id'] == 'Maltose'
    assert errors == []


# --- the comparison section and the parameterized-mapping door ------------------------------------------------

PNG_1X1 = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Zl2sAAAAASUVORK5CYII=')


def _compare_series(run_id, *, molecule='Maltose', label=None, model=None, conditions=None,
                    expected=None, status='completed', duration_ps=500000.0):
    conditions = conditions or []
    model = model or {'kind': 'prepared', 'label': 'Prepared solute files — Fast-Forward fit'}
    return {
        'run_id': run_id, 'label': label or (molecule + ' · ' + model.get('label', 'model')),
        'molecule_id': molecule, 'solute_model': model, 'status': status,
        'temperature_k': 308.15, 'production_ps': duration_ps, 'equilibration_ps': 10000.0,
        'output_interval_ps': 10.0, 'duration_ns': duration_ps / 1000.0, 'equilibration_ns': 10.0,
        'conditions': conditions, 'expected_molalities': expected or [],
        'n_conditions': len(conditions), 'n_measured': sum(1 for c in conditions if c.get('measured')),
        'warnings': [], 'updated_at': 1.0,
    }


def _figure_answer(page, calls):
    def answer(route):
        calls.append(route.request.post_data_json or {})
        route.fulfill(status=200, content_type='image/png', body=PNG_1X1)
    page.route(re.compile(r'/api/osmotic/figure\.png'), answer)


def test_the_comparison_restores_its_selection_draws_the_figure_and_offers_a_download(dashboard, live_page):
    page, errors = live_page
    serve_catalogue(page)
    calls = []
    _figure_answer(page, calls)
    series = [
        _compare_series('MALTOSE-1', conditions=[
            {'molality_requested': 0.5, 'molality': 0.5, 'state': 'complete',
             'measured': {'pressure_bar': 13.5, 'pressure_error_bar': 0.5}, 'reference': None, 'ratio': None},
        ], expected=[0.5]),
        _compare_series('LACTOSE-1', molecule='Lactose',
                        model={'kind': 'm3_reference', 'label': 'M3 reference — LAC', 'entry': 'LAC'},
                        conditions=[
                            {'molality_requested': 0.5, 'molality': 0.5, 'state': 'complete',
                             'measured': {'pressure_bar': 13.4, 'pressure_error_bar': 0.5},
                             'reference': None, 'ratio': None},
                        ], expected=[0.5]),
    ]
    serve_series(page, series=series)
    open_panel(page, live_page.base_url)

    rows = page.locator('.osmotic-series-row')
    expect(rows).to_have_count(2)
    # The newest completed series for the setup's sugar opens ticked; the other is one click away.
    expect(rows.nth(0).locator('input')).to_be_checked()
    expect(rows.nth(1).locator('input')).not_to_be_checked()
    expect(page.locator('.osmotic-summary-rows tr')).to_have_count(1)
    expect(page.locator('.osmotic-figure-img')).to_be_visible()
    expect(page.locator('.osmotic-download')).to_be_enabled()
    assert calls and calls[-1]['runs'] == ['MALTOSE-1'], calls

    rows.nth(1).locator('input').check()
    expect(page.locator('.osmotic-summary-rows tr')).to_have_count(2)
    expect(page.locator('.osmotic-rail-count')).to_contain_text('2 of 2')
    assert calls[-1]['runs'] == ['MALTOSE-1', 'LACTOSE-1'], calls
    expect(page.locator('.osmotic-comparable')).to_contain_text('Comparable')

    page.locator('.osmotic-figure-width').fill('6')
    page.locator('.osmotic-figure-width').blur()
    expect(page.locator('.osmotic-figure-status')).to_contain_text('Rendered')
    assert calls[-1]['width'] == 6 and 'height' not in calls[-1], calls[-1]
    page.locator('.osmotic-figure-height').fill('5')
    page.locator('.osmotic-figure-height').blur()
    expect(page.locator('.osmotic-figure-status')).to_contain_text('Rendered')
    assert calls[-1]['width'] == 6 and calls[-1]['height'] == 5, calls[-1]

    stored = page.evaluate("() => localStorage.getItem('osmotic.compare.selection.v1')")
    assert 'LACTOSE-1' in stored, stored
    assert errors == []


def test_different_durations_are_named_not_hidden(dashboard, live_page):
    page, errors = live_page
    serve_catalogue(page)
    _figure_answer(page, [])
    series = [
        _compare_series('MALTOSE-1', conditions=[], expected=[0.5]),
        _compare_series('LACTOSE-2', molecule='Lactose',
                        model={'kind': 'm3_reference', 'label': 'M3 reference — LAC', 'entry': 'LAC'},
                        conditions=[], expected=[0.5], duration_ps=100000.0),
    ]
    serve_series(page, series=series)
    open_panel(page, live_page.base_url)
    page.locator('.osmotic-select-newest').click()
    expect(page.locator('.osmotic-summary-rows tr')).to_have_count(2)
    expect(page.locator('.osmotic-comparable')).to_contain_text('Not directly comparable')
    expect(page.locator('.osmotic-comparable')).to_contain_text('100 ns')
    assert errors == []


def test_selecting_a_parameterized_mapping_queues_its_revision(dashboard, live_page):
    page, errors = live_page
    catalogue = copy.deepcopy(CATALOGUE)
    maltose = catalogue['sugars'][0]
    parameterized = {
        'kind': 'parameterized_mapping', 'id': 'mapping:mapping_candidate_fit.json',
        'name': 'Maltose fit', 'file': 'mapping_candidate_fit.json',
        'label': 'Maltose fit · revision 3', 'solute_model_kind': 'parameterized_mapping',
        'mapping_candidate': 'mapping_candidate_fit.json', 'revision': 3, 'address': 'maltose-fit',
        'preprocess': 'passed', 'ready': True, 'state': 'ready', 'blockers': [],
    }
    maltose['solute_models'] = list(maltose['solute_models']) + [parameterized]
    posted = {}
    serve_catalogue(page, catalogue)

    def queue(route):
        if route.request.method != 'POST':
            route.fallback()
            return
        posted.update(route.request.post_data_json or {})
        route.fulfill(status=201, json={'series_id': 'fit000000001', 'run_id': 'run000000009',
                                        'count': 5, 'molalities': [0.5, 1.0, 1.5, 2.0, 2.5]})

    page.route(re.compile(r'/api/osmotic/series'), queue)
    open_panel(page, live_page.base_url)
    page.locator('.osmotic-mapping').select_option('mapping:mapping_candidate_fit.json')
    expect(page.locator('.osmotic-provenance')).to_contain_text('Parameterized CG mapping')
    expect(page.locator('.osmotic-sugar-status')).to_contain_text('revision 3')
    expect(page.locator('.osmotic-summary-mapping')).to_contain_text('revision 3')
    expect(page.locator('.osmotic-start')).to_be_enabled()
    page.locator('.osmotic-start').click()
    expect(page.locator('#notice')).to_contain_text('fit000000001', timeout=30000)
    assert posted['solute_model_kind'] == 'parameterized_mapping', posted
    assert posted['mapping_candidate'] == 'mapping_candidate_fit.json', posted
    assert 'solute_root' not in posted, posted
    assert errors == []


def test_selecting_a_published_reference_queues_no_mapping_or_solute_root(dashboard, live_page):
    """A reference sugar is usable without a saved mapping or a prepared workspace solute directory."""
    page, errors = live_page
    catalogue = copy.deepcopy(CATALOGUE)
    sucrose = catalogue['sugars'][1]
    reference = {
        'kind': 'm3_reference', 'id': 'reference', 'name': 'Martini 3 sugar reference · SUCR',
        'label': 'M3 reference — SUCR', 'entry': 'SUCR', 'solute_model_kind': 'm3_reference',
        'source': 'references/martini_v3.0.0_sugars_v2.itp', 'verified': True,
        'ready': True, 'state': 'ready', 'blockers': [],
    }
    sucrose['solute_models'] = [*sucrose['solute_models'], reference]
    sucrose['ready'] = True
    sucrose['state'] = 'ready'
    sucrose['blockers'] = []
    posted = {}
    serve_catalogue(page, catalogue)

    def queue(route):
        if route.request.method != 'POST':
            route.fallback()
            return
        posted.update(route.request.post_data_json or {})
        route.fulfill(status=201, json={'series_id': 'ref00000001', 'run_id': 'run000000010',
                                        'count': 5, 'molalities': [0.5, 1.0, 1.5, 2.0, 2.5]})

    page.route(re.compile(r'/api/osmotic/series'), queue)
    open_panel(page, live_page.base_url)
    choose(page, 'Sucrose')
    expect(page.locator('.osmotic-mapping')).to_have_value('reference')
    expect(page.locator('.osmotic-provenance')).to_contain_text('M3 reference')
    expect(page.locator('.osmotic-provenance')).to_contain_text('generated for this run')
    expect(page.locator('.osmotic-sugar-status')).to_contain_text('Generated into this run')
    expect(page.locator('.osmotic-summary-solute')).to_contain_text('published SUCR topology')
    expect(page.locator('.osmotic-start')).to_be_enabled()
    page.locator('.osmotic-start').click()
    expect(page.locator('#notice')).to_contain_text('ref00000001', timeout=30000)
    assert posted['solute_model_kind'] == 'm3_reference', posted
    assert posted['molecule_id'] == 'Sucrose', posted
    assert 'solute_root' not in posted, posted
    assert 'mapping_candidate' not in posted, posted
    assert errors == []


def test_an_info_circle_pins_on_click_and_closes_on_escape(dashboard, live_page):
    page, errors = live_page
    serve_catalogue(page)
    open_panel(page, live_page.base_url)
    button = page.locator('[aria-describedby="osmotic-tip-mapping"]')
    tip = page.locator('#osmotic-tip-mapping')
    expect(tip).to_be_hidden()
    button.click()
    expect(tip).to_be_visible()
    expect(tip).to_contain_text('parameterized CG mapping')
    # Hover also opens the tip (the house behaviour); move off the button before testing the Escape close of the
    # pinned state.
    page.mouse.move(5, 5)
    page.keyboard.press('Escape')
    expect(tip).to_be_hidden()
    assert errors == []
