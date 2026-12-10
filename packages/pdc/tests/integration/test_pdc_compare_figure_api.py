"""The Compare runs figure route and the ensemble fields the compare route answers.

The producer's schema and maths are pinned by the unit tests; this file pins the seam the page reads. An attempt is
written the way `analysis.worker` leaves one behind -- an immutable attempt under `analyses/<kind>/<NNNN-YYYYMMDD>/`
whose `result.json` names the content-addressed output directory -- so no analysis runs here and no trajectory exists.
"""
from __future__ import annotations

import json

import pytest
from detergent_pdc.web import compare, compare_figures

PNG_MAGIC = b'\x89PNG\r\n\x1a\n'
CONVERGENCE_REFUSAL = 'no selected seed family has two or more published protein-dynamics records'


def structure(offset=0.0):
    return {
        'leg': {'name': 'CG assessment MD', 'stage_directory': '06_assessment'},
        'sampling': {'frames_sampled': 393},
        'thresholds': {'contact_nm': 0.6, 'water_cutoff_nm': 0.6, 'rdf_bin_nm': 0.05, 'rdf_rmax_nm': 2.0},
        'contacts': {'groups': [
            {'first': 'protein', 'second': 'head', 'unit': 'molecules', 'mean': 27.6 + offset, 'sem': 1.0},
            {'first': 'protein', 'second': 'tail', 'unit': 'molecules', 'mean': 30.9 + offset, 'sem': 1.1},
            {'first': 'water', 'second': 'head', 'unit': 'bead pairs', 'mean': 2160.6, 'sem': 20.0},
            {'first': 'water', 'second': 'tail', 'unit': 'bead pairs', 'mean': 458.0, 'sem': 10.0},
        ]},
        'rdf': [
            {'first': 'protein', 'second': 'head', 'first_label': 'receptor COM', 'second_label': 'head COM',
             'r_nm': [0.0, 0.5, 1.0, 1.5, 2.0], 'g': [0.0, 1.0 + offset, 2.0, 2.2, 2.1]},
        ],
        'sasa': {'hydrophilic': {'mean': 75.7, 'sem': 0.5}, 'hydrophobic': {'mean': 41.4, 'sem': 1.0}},
        'shape_nm': {'rg': {'mean': 4.73, 'sem': 0.15},
                     'relative_shape_anisotropy': {'mean': 0.27, 'sem': 0.03}},
        'aggregation': {'largest_mean': 43.0, 'cluster_count_mean': 13.8, 'free_mean': 80.0},
    }


def energy(total=-300.0):
    return {'pairs': [
        {'first': 'protein', 'second': 'detergent', 'label': 'Receptor – detergent',
         'lj_sr_mean_kj_mol': total - 100.0, 'lj_sr_sem_kj_mol': 2.0,
         'coul_sr_mean_kj_mol': 100.0, 'coul_sr_sem_kj_mol': 1.0,
         'total_mean_kj_mol': total, 'total_sem_kj_mol': 2.0},
        {'first': 'protein', 'second': 'water', 'label': 'Receptor – water',
         'lj_sr_mean_kj_mol': 10.0, 'coul_sr_mean_kj_mol': 5.0, 'total_mean_kj_mol': 15.0},
        {'first': 'protein', 'second': 'protein', 'label': 'Receptor only',
         'lj_sr_mean_kj_mol': -50.0, 'coul_sr_mean_kj_mol': -25.0, 'total_mean_kj_mol': -75.0},
    ]}


def job(dashboard, job_id, label, detergent='DDM', seed=None):
    """A completed pdc run, its manifest, and (optionally) the replica's link to its seed."""
    row = {'id': job_id, 'label': label, 'run_type': 'pdc', 'status': 'completed', 'stage': 'complete',
           'detergent': detergent, 'created': '2026-12-01T00:00:00+00:00'}
    if seed:
        row['seed_run_id'] = seed
    dashboard.coordinator.database().insert(row)
    run_dir = dashboard.coordinator.RUNS / job_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / 'manifest.json').write_text(json.dumps({
        'protein': 'workspace/dashboard/proteins/2ydo.pdb',
        'settings': {'detergent_model': {'residue': detergent}, 'aggregation_number': 192,
                     'contact_nm': 0.6, 'tail_beads': ['TAIL1', 'TAIL2']}}))


def publish(dashboard, job_id, kind, artifact, record, attempt='0001-20261201'):
    """One published attempt beside the run, exactly the layout the analysis worker leaves."""
    directory = dashboard.coordinator.RUNS / job_id / 'analyses' / kind / attempt
    output = directory / 'output/abc123'
    output.mkdir(parents=True)
    (directory / 'result.json').write_text(json.dumps({'output_directory': 'output/abc123'}))
    (output / artifact).write_text(json.dumps(record))


def seed(dashboard):
    """A seed, its two replicas and one ordinary run: the compare route's ensembles in miniature."""
    job(dashboard, 'seed-1', '20261201')
    job(dashboard, 'r1', 'DDM seed 20261201 r1', seed='seed-1')
    job(dashboard, 'r2', 'DDM seed 20261201 r2', seed='seed-1')
    job(dashboard, 'og', 'OG run', detergent='OG')
    for job_id, offset in (('r1', 0.0), ('r2', 2.0), ('og', 1.0)):
        publish(dashboard, job_id, 'pdc-structure', 'pdc-structure.json', structure(offset))
    publish(dashboard, 'r1', 'pdc-interaction-energy', 'pdc-interaction-energy.json', energy(-300.0))


def dynamics(pca=True):
    """One published `pdc-dynamics` record, full: the series and the PC vectors the GET answer must trim."""
    record = {
        'schema_version': 1, 'kind': 'pdc-dynamics', 'created_at': '2026-12-10T00:00:00+00:00',
        'structure_attempt': '0001-20261201',
        'leg': {'name': 'CG production MD', 'stage_directory': '06_replica'},
        'sampling': {'frames_sampled': 301, 'stride': 20},
        'subject': {'selection': 'protein backbone beads', 'backbone': 'name BB', 'atoms': 180,
                    'residues': 180, 'names_sha256': 'abc', 'chains': 1},
        'protein_present': True,
        'reference': {'method': 'gromos', 'cutoff_nm': 0.2, 'clusters': 12},
        'rmsd_nm': {'times_ns': [0.0, 1.0, 2.0], 'values': [0.11, 0.14, 0.16], 'mean': 0.30, 'max': 0.42},
        'rmsf_nm': {'values': [0.10, 0.22, 0.18], 'mean': 0.15, 'max': 0.41},
        'method': 'one MDAnalysis pass', 'caveats': ['scientifically_validated is false'],
        'scientifically_validated': False,
    }
    if pca:
        record['pca'] = {'components': 8, 'fraction': [0.38, 0.15], 'cumulative': [0.38, 0.53],
                         'loadings': [[0.01, -0.02]], 'reference_nm': [[1.2, 0.3, -0.44]]}
        record['mobility'] = {'seed': 11, 'available': 192, 'molecules': [
            {'name': 'DDM1', 'index': 1, 'residue': 'DDM', 'bead': 'S2B', 'bead_type': 'SP4r',
             'positions_nm': [[1.0, 0.5, 0.2], [1.1, 0.6, 0.3], [1.2, 0.7, 0.4]],
             'mean_distance_nm': 0.5, 'max_distance_nm': 0.9, 'contact_share': 0.25},
            {'name': 'DDM2', 'index': 2, 'residue': 'DDM', 'bead': 'S2B', 'bead_type': 'SP4r',
             'positions_nm': [[0.0, 0.0, 0.0], [0.1, 0.0, 0.0], [0.2, 0.0, 0.0]],
             'mean_distance_nm': 0.7, 'max_distance_nm': 1.1, 'contact_share': 0.1}]}
    return record


def capture_render(monkeypatch):
    """Answer a tiny PNG and record the exact arguments the route passes the producer."""
    calls = {}

    def fake_render(chart, rows, groups, measured=None, dynamics=None):
        calls.update({'chart': chart, 'rows': rows, 'groups': groups, 'measured': measured,
                      'dynamics': dynamics})
        return PNG_MAGIC

    monkeypatch.setattr(compare_figures, 'render', fake_render)
    return calls


def keys(value):
    """Every dictionary key in a nested answer."""
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from keys(item)


# -------------------------------------------------------------------------------------------------- the compare route


def test_the_compare_route_states_the_seed_and_family_of_every_row(dashboard):
    seed(dashboard)

    body = dashboard.client.get('/api/pdc/compare?runs=r1,r2,og').get_json()

    rows = {entry['run']: entry for entry in body['runs']}
    assert rows['r1']['seed_run_id'] == 'seed-1' and rows['r1']['family_key'] == 'seed:seed-1'
    assert rows['r2']['family_key'] == 'seed:seed-1'
    assert rows['og']['seed_run_id'] is None and rows['og']['family_key'] == 'run:og'


def test_the_compare_route_folds_a_seed_into_one_ensemble(dashboard):
    seed(dashboard)

    body = dashboard.client.get('/api/pdc/compare?runs=r1,r2,og').get_json()

    assert body['groups'] == [
        {'key': 'seed:seed-1', 'seed_run_id': 'seed-1', 'detergent': 'DDM',
         'label': 'DDM · seed 20261201', 'member_ids': ['r1', 'r2'], 'n': 2},
        {'key': 'run:og', 'seed_run_id': None, 'detergent': 'OG', 'label': 'OG run',
         'member_ids': ['og'], 'n': 1},
    ]
    assert body['limits'] == {'runs': compare.MAX_SELECTION_RUNS, 'ensembles': compare.MAX_ENSEMBLES}


def test_three_seed_families_of_five_are_three_ensembles(dashboard):
    """The page draws one item per ensemble, so the route's readability bound is ensembles, not runs.

    Ticking three seeded runs in the rail selects their fifteen replicas -- the comparison the old 12-run cap refused.
    """
    families = ('a', 'b', 'c')
    for family in families:
        for index in range(5):
            job(dashboard, f'{family}{index}', f'DDM seed {family} r{index}', seed=f'seed-{family}')
    ids = ','.join(f'{family}{index}' for family in families for index in range(5))

    body = dashboard.client.get(f'/api/pdc/compare?runs={ids}').get_json()

    assert len(body['runs']) == 15
    assert [group['key'] for group in body['groups']] == [f'seed:seed-{family}' for family in families]


def test_a_selection_of_too_many_ensembles_answers_400_with_its_sentence(dashboard):
    for index in range(compare.MAX_ENSEMBLES + 1):
        job(dashboard, f'run-{index}', f'run {index}')
    ids = ','.join(f'run-{index}' for index in range(compare.MAX_ENSEMBLES + 1))

    response = dashboard.client.get(f'/api/pdc/compare?runs={ids}')

    assert response.status_code == 400
    assert f'at most {compare.MAX_ENSEMBLES} ensembles' in response.get_json()['error']


@pytest.mark.parametrize('runs', ['missing', 'r1,r2,missing'])
def test_a_selection_the_route_cannot_read_answers_400_with_its_sentence(dashboard, runs):
    seed(dashboard)

    response = dashboard.client.get(f'/api/pdc/compare?runs={runs}')

    assert response.status_code == 400
    assert 'unknown run' in response.get_json()['error']


# --------------------------------------------------------------------------------------------- the figure route


def test_the_figure_route_answers_a_png_and_never_caches_it(dashboard):
    seed(dashboard)

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['r1', 'r2', 'og'], 'chart': 'contacts'})

    assert response.status_code == 200
    assert response.headers['Content-Type'] == 'image/png'
    assert response.headers['Cache-Control'] == 'no-store'
    assert response.data.startswith(PNG_MAGIC)
    assert len(response.data) > 4000


def test_the_energy_figure_places_a_point_for_the_typed_ensemble_value(dashboard):
    seed(dashboard)

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['r1', 'r2', 'og'], 'chart': 'energy',
                                           'measured': {'seed:seed-1': 40.0, 'run:og': 55.0}})

    assert response.status_code == 200
    assert response.data.startswith(PNG_MAGIC)


def test_the_radial_figure_draws_the_head_and_tail_of_every_ensemble(dashboard):
    seed(dashboard)

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['r1', 'r2', 'og'], 'chart': 'rdf'})

    assert response.status_code == 200
    assert response.data.startswith(PNG_MAGIC)


def test_a_selected_run_with_no_published_record_still_renders_the_empty_state(dashboard):
    job(dashboard, 'bare', 'bare run')

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['bare'], 'chart': 'contacts'})

    assert response.status_code == 200
    assert response.data.startswith(PNG_MAGIC)


def test_the_compare_route_carries_the_trimmed_dynamics_block(dashboard):
    """The GET answer states the summaries and never the series or the PC vectors: those stay in the record."""
    seed(dashboard)
    publish(dashboard, 'r1', 'pdc-dynamics', 'pdc-dynamics.json', dynamics())

    body = dashboard.client.get('/api/pdc/compare?runs=r1,r2,og').get_json()
    rows = {entry['run']: entry for entry in body['runs']}

    assert rows['r1']['dynamics'] == {
        'attempt': '0001-20261201', 'published': True,
        'leg': {'name': 'CG production MD', 'stage': '06_replica'},
        'frames': 301, 'atoms': 180, 'residues': 180, 'protein_present': True,
        'rmsd_nm': {'mean': 0.30, 'max': 0.42},
        'rmsf_nm': {'mean': 0.15, 'max': 0.41},
        'pca': {'components': 8, 'fraction': [0.38, 0.15], 'cumulative': [0.38, 0.53]},
        'mobility': {'seed': 11, 'available': 192, 'molecules': [
            {'name': 'DDM1', 'bead': 'S2B', 'mean_distance_nm': 0.5, 'max_distance_nm': 0.9,
             'contact_share': 0.25},
            {'name': 'DDM2', 'bead': 'S2B', 'mean_distance_nm': 0.7, 'max_distance_nm': 1.1,
             'contact_share': 0.1}]},
    }
    assert rows['r2']['dynamics'] is None, 'a run without the analysis is named by the page, not drawn as zero'
    assert not set(keys(body['runs'])) & {'times_ns', 'values', 'loadings', 'reference_nm', 'positions_nm',
                                          'schema_version'}


def test_the_motion_figure_gets_each_selected_runs_full_dynamics_record(dashboard, monkeypatch):
    seed(dashboard)
    full = dynamics()
    publish(dashboard, 'r1', 'pdc-dynamics', 'pdc-dynamics.json', full)
    calls = capture_render(monkeypatch)

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['r1', 'r2'], 'chart': 'motion'})

    assert response.status_code == 200
    assert response.data.startswith(PNG_MAGIC)
    assert calls['chart'] == 'motion'
    assert calls['dynamics']['r1'] == full, 'the producer gets the record, not the row trim'
    assert calls['dynamics']['r1']['pca']['loadings'], 'the vectors travel to the producer'
    assert 'r2' not in calls['dynamics'], 'a member without a record is absent, and the figure names it'
    assert [group['key'] for group in calls['groups']] == ['seed:seed-1']
    assert calls['measured'] is None


def test_the_convergence_figure_gets_the_seeded_members_full_records(dashboard, monkeypatch):
    seed(dashboard)
    first, second = dynamics(), dynamics()
    publish(dashboard, 'r1', 'pdc-dynamics', 'pdc-dynamics.json', first)
    publish(dashboard, 'r2', 'pdc-dynamics', 'pdc-dynamics.json', second)
    calls = capture_render(monkeypatch)

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['r1', 'r2'], 'chart': 'convergence'})

    assert response.status_code == 200
    assert response.data.startswith(PNG_MAGIC)
    assert calls['chart'] == 'convergence'
    assert set(calls['dynamics']) == {'r1', 'r2'}
    assert calls['dynamics']['r1']['pca']['reference_nm'] == [[1.2, 0.3, -0.44]]
    assert calls['groups'][0]['seed_run_id'] == 'seed-1' and calls['groups'][0]['member_ids'] == ['r1', 'r2']


def test_convergence_on_a_single_run_is_refused_with_its_sentence(dashboard):
    seed(dashboard)
    publish(dashboard, 'og', 'pdc-dynamics', 'pdc-dynamics.json', dynamics())

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['og'], 'chart': 'convergence'})

    assert response.status_code == 400
    assert response.get_json()['error'] == CONVERGENCE_REFUSAL


def test_the_mobility_figure_draws_a_seeded_family_and_gets_the_full_records(dashboard, monkeypatch):
    seed(dashboard)
    publish(dashboard, 'r1', 'pdc-dynamics', 'pdc-dynamics.json', dynamics())
    publish(dashboard, 'r2', 'pdc-dynamics', 'pdc-dynamics.json', dynamics())
    calls = capture_render(monkeypatch)

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['r1', 'r2'], 'chart': 'mobility'})

    assert response.status_code == 200
    assert response.data.startswith(PNG_MAGIC)
    assert calls['chart'] == 'mobility'
    assert set(calls['dynamics']) == {'r1', 'r2'}
    assert calls['dynamics']['r1']['mobility']['molecules'][0]['positions_nm'][0] == [1.0, 0.5, 0.2], \
        'the positions travel to the producer, not to the page'
    assert calls['groups'][0]['seed_run_id'] == 'seed-1' and calls['groups'][0]['member_ids'] == ['r1', 'r2']


def test_the_mobility_figure_route_answers_a_png(dashboard):
    seed(dashboard)
    for job_id in ('r1', 'r2'):
        publish(dashboard, job_id, 'pdc-dynamics', 'pdc-dynamics.json', dynamics())

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['r1', 'r2'], 'chart': 'mobility'})

    assert response.status_code == 200
    assert response.data.startswith(PNG_MAGIC) and len(response.data) > 4000


def test_mobility_on_a_single_run_is_refused_with_its_sentence(dashboard):
    seed(dashboard)
    publish(dashboard, 'og', 'pdc-dynamics', 'pdc-dynamics.json', dynamics())

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['og'], 'chart': 'mobility'})

    assert response.status_code == 400
    assert response.get_json()['error'] == compare_figures.MOBILITY_REFUSAL


def test_a_family_whose_records_lack_the_mobility_block_is_refused(dashboard):
    seed(dashboard)
    for job_id in ('r1', 'r2'):
        publish(dashboard, job_id, 'pdc-dynamics', 'pdc-dynamics.json', dynamics(pca=False))

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['r1', 'r2'], 'chart': 'mobility'})

    assert response.status_code == 400
    assert response.get_json()['error'] == compare_figures.MOBILITY_REFUSAL


def test_a_family_with_only_one_dynamics_record_still_refuses_convergence(dashboard):
    seed(dashboard)
    publish(dashboard, 'r1', 'pdc-dynamics', 'pdc-dynamics.json', dynamics())

    response = dashboard.client.post('/api/pdc/compare/figure.png',
                                     json={'runs': ['r1', 'r2'], 'chart': 'convergence'})

    assert response.status_code == 400
    assert response.get_json()['error'] == CONVERGENCE_REFUSAL


@pytest.mark.parametrize('body, sentence', [
    ({'runs': ['r1'], 'chart': 'bar-chart'}, 'chart must be one of'),
    ({'runs': [], 'chart': 'contacts'}, 'runs must name'),
    ({'runs': ['r1'] * (compare.MAX_SELECTION_RUNS + 1), 'chart': 'contacts'}, 'runs must name'),
    ({'runs': ['missing'], 'chart': 'contacts'}, 'unknown run'),
    ({'runs': ['r1', 'r1'], 'chart': 'contacts'}, 'a run is selected twice'),
    ({'runs': ['r1'], 'chart': 'contacts', 'measured': 'high'}, 'measured must be an object'),
    ({'runs': ['r1'], 'chart': 'energy', 'measured': {'run:r1': 'high'}}, 'must be a number or null'),
])
def test_a_bad_figure_body_answers_400_with_the_sentence(dashboard, body, sentence):
    seed(dashboard)

    response = dashboard.client.post('/api/pdc/compare/figure.png', json=body)

    assert response.status_code == 400
    assert sentence in response.get_json()['error']


def test_only_the_png_route_is_registered(dashboard):
    rules = {rule.rule for rule in dashboard.app.url_map.iter_rules()}
    assert '/api/pdc/compare/figure.png' in rules
    assert dashboard.client.post('/api/pdc/compare/figure.svg', json={}).status_code == 404
