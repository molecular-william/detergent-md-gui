"""The per-run comparison reader: one row per run, achieved molality, and the measured reference at that x."""
import json

from detergent_validation.web import osmotic_series

CITATION = 'references/carbohydrate_osmotic_pressure_308K-v2.csv'


def _condition(run_dir, name, *, requested, achieved, pressure=None, state='complete'):
    directory = run_dir / 'stages' / '01_simulate' / 'conditions' / name
    directory.mkdir(parents=True)
    (directory / 'osmotic_condition.json').write_text(json.dumps({
        'molality_requested': requested, 'molality_achieved': achieved, 'solute_molecules': 4,
        'temperature': 308.15, 'production_ps': 500000.0, 'equilibration_ps': 10000.0,
        'output_interval_ps': 10.0, 'paths': {}}))
    (directory / 'condition.json').write_text(json.dumps({'status': state}))
    if pressure is not None:
        (directory / 'osmotic-pressure.json').write_text(json.dumps({
            'pressure_bar': pressure, 'pressure_error_bar': 0.5, 'frames': 100}))
    return directory


def _run(root, name, *, molecule='Lactose', model=None, conditions=(), molalities=()):
    run_dir = root / name
    run_dir.mkdir(parents=True)
    manifest = {'run_type': 'osmotic', 'molecule_id': molecule,
                'solute_model': model or {'kind': 'm3_reference', 'label': 'M3 reference — LAC', 'entry': 'LAC'},
                'settings': {'molalities': list(molalities)},
                'series': {'conditions': [{'molality': value} for value in molalities]},
                'prepared_at': '2026-12-19T00:00:00+00:00'}
    (run_dir / 'manifest.json').write_text(json.dumps(manifest))
    for item in conditions:
        _condition(run_dir, **item)
    return run_dir


def test_two_runs_at_the_same_requested_molality_are_two_series(tmp_path):
    _run(tmp_path, 'LAC-M3', molecule='Lactose',
         conditions=[{'name': '00_0.5molal', 'requested': 0.5, 'achieved': 0.5, 'pressure': 13.5}],
         molalities=[0.5])
    _run(tmp_path, 'LAC-FIT', molecule='Lactose',
         model={'kind': 'parameterized_mapping', 'name': 'LAC fit', 'revision': 2, 'address': 'LAC-fit'},
         conditions=[{'name': '00_0.5molal', 'requested': 0.5, 'achieved': 0.5, 'pressure': 14.5}],
         molalities=[0.5])
    rows = osmotic_series.all_series(tmp_path)
    assert {row['run_id'] for row in rows} == {'LAC-M3', 'LAC-FIT'}
    assert {row['label'] for row in rows} == {'Lactose · M3 reference', 'Lactose · LAC fit · revision 2'}
    assert all(row['n_conditions'] == 1 and row['n_measured'] == 1 for row in rows)


def test_the_point_and_reference_sit_at_the_achieved_molality(tmp_path):
    _run(tmp_path, 'LAC', conditions=[
        {'name': '00_0.5molal', 'requested': 0.5, 'achieved': 0.8, 'pressure': 20.0}], molalities=[0.5])
    row = osmotic_series.series_by_id(tmp_path, 'LAC')
    condition = row['conditions'][0]
    assert condition['molality'] == 0.8
    assert condition['reference']['pressure_bar'] > 0
    assert condition['ratio'] == condition['measured']['pressure_bar'] / condition['reference']['pressure_bar']
    assert any('built at 0.8' in warning for warning in row['warnings'])


def test_a_missing_measurement_is_a_gap_not_a_zero(tmp_path):
    _run(tmp_path, 'LAC', conditions=[
        {'name': '00_0.5molal', 'requested': 0.5, 'achieved': 0.5, 'pressure': None, 'state': 'failed'},
        {'name': '01_1molal', 'requested': 1.0, 'achieved': 1.0, 'pressure': 26.0}],
        molalities=[0.5, 1.0])
    row = osmotic_series.series_by_id(tmp_path, 'LAC')
    assert row['n_measured'] == 1
    assert row['conditions'][0]['measured'] is None
    assert row['conditions'][1]['measured']['pressure_bar'] == 26.0


def test_an_old_run_without_a_model_block_reads_the_prepared_topology(tmp_path):
    from dashboard.models.sugars import reference
    solute = tmp_path / 'prepared'
    solute.mkdir()
    topology = reference.run_topology('LAC', provenance={
        'path': 'references/martini_v3.0.0_sugars_v2.itp', 'sha256': reference.sha256()})
    (solute / 'solute.itp').write_text(topology)
    run_dir = _run(tmp_path, 'OLD', conditions=[
        {'name': '00_0.5molal', 'requested': 0.5, 'achieved': 0.5, 'pressure': 13.5}], molalities=[0.5])
    manifest = json.loads((run_dir / 'manifest.json').read_text())
    manifest.pop('solute_model')
    (run_dir / 'manifest.json').write_text(json.dumps(manifest))
    record = run_dir / 'stages/01_simulate/conditions/00_0.5molal/osmotic_condition.json'
    payload = json.loads(record.read_text())
    payload['paths'] = {'solute.itp': str(solute / 'solute.itp')}
    record.write_text(json.dumps(payload))
    row = osmotic_series.series_by_id(tmp_path, 'OLD')
    assert row['solute_model']['kind'] == 'm3_reference'
    assert row['solute_model']['entry'] == 'LAC'
    assert row['label'] == 'Lactose · M3 reference'


def test_a_search_builds_the_same_series_shape(tmp_path):
    _run(tmp_path, 'LAC', conditions=[
        {'name': '00_0.5molal', 'requested': 0.5, 'achieved': 0.5, 'pressure': 13.5}], molalities=[0.5])
    row = osmotic_series.series_by_id(tmp_path, 'LAC')
    assert row['expected_molalities'] == [0.5]
    assert row['status'] == 'completed'
    assert row['temperature_k'] == 308.15
