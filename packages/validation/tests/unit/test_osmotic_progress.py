"""The Runs list's view of an osmotic series: one part per concentration, each from its own files.

The series' stage log interleaves every condition running at the same time, so these tests build the per-condition
files the driver already writes and assert the reader never has to attribute a line in that shared log. The percent
is weighted by simulated time: production is 500 ns beside a 10 ns equilibration, not a third of the work each.
"""
import json

from detergent_validation.execution.adapters import osmotic_progress


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _step_log(path, step):
    _write(path, '           Step           Time\n'
                 f'{step:>15d}' + f'{step * 0.02:>17.5f}\n')


def _condition(root, name, molality, *, status=None, gpu=None, production_ps=500000.0, equilibration_ps=10000.0):
    directory = root / 'conditions' / name
    _write(directory / 'osmotic_condition.json', json.dumps({
        'molality_requested': molality, 'molality_achieved': molality, 'solute_molecules': 7,
        'dividing_area_nm2': 25.4, 'production_ps': production_ps, 'equilibration_ps': equilibration_ps}))
    if status is not None:
        _write(directory / 'condition.json', json.dumps({'status': status, 'gpu': gpu}))
    return directory


def _manifest(root, entries):
    _write(root / 'conditions.json', json.dumps({'attempts_max': 3, 'conditions': entries}))


def _entry(directory, index, molality):
    return {'directory': directory, 'index': index, 'molality': molality}


def test_each_condition_is_a_part_on_its_own_gpu_with_progress_weighted_by_simulated_time(tmp_path):
    stage = tmp_path / 'stages' / '01_simulate'
    _manifest(stage, [_entry('00_0.5molal', 0, 0.5), _entry('01_1molal', 1, 1.0),
                      _entry('02_1.5molal', 2, 1.5), _entry('03_2molal', 3, 2.0)])
    complete = _condition(stage, '00_0.5molal', 0.5, status='complete')
    _write(complete / 'md.gro', 'complete\n')

    production = _condition(stage, '01_1molal', 1.0, status='running', gpu='1')
    _write(production / 'min.gro', 'done\n')
    _write(production / 'eq.gro', 'done\n')
    _write(production / 'md.mdp', 'nsteps = 25000000\n')
    _step_log(production / 'md.log', 2_500_000)

    equilibration = _condition(stage, '02_1.5molal', 1.5, status='running', gpu='2')
    _write(equilibration / 'min.gro', 'done\n')
    _write(equilibration / 'eq.mdp', 'nsteps = 500000\n')
    _step_log(equilibration / 'eq.log', 250_000)

    _condition(stage, '03_2molal', 2.0)

    reading = osmotic_progress.reading(tmp_path, 'Osmotic series', stage)
    parts = reading['parts']
    assert [part['label'] for part in parts] == ['0.5 molal', '1 molal', '1.5 molal', '2 molal']
    assert [part['state'] for part in parts] == ['complete', 'running', 'running', 'queued']
    assert reading['summary'] == '1 complete · 2 running · 1 queued'

    assert parts[0]['percent'] == 100.0 and parts[0]['text'] == 'complete' and parts[0]['gpu'] is None
    # 10 ns equilibration + 50 ns of 500 ns production = 60 of 510 ns.
    assert parts[1]['percent'] == 11.8
    assert parts[1]['gpu'] == '1'
    assert parts[1]['leg'] == 'production'
    assert parts[1]['text'] == 'production · 11.8%'
    assert 'GPU 1' in parts[1]['title'] and '11.8% of simulated time' in parts[1]['title']
    # Half of the 10 ns equilibration is 5 of 510 ns, not "half of the condition".
    assert parts[2]['percent'] == 1.0
    assert parts[2]['gpu'] == '2'
    assert parts[2]['leg'] == 'equilibration'
    assert parts[2]['text'] == 'equilibration · 1%'
    # A queued condition has no GPU yet and no measured percentage.
    assert parts[3]['gpu'] is None and parts[3]['percent'] is None and parts[3]['text'] == 'queued'


def test_preparing_and_minimising_have_no_simulated_time_to_report_yet(tmp_path):
    stage = tmp_path / 'stages' / '01_simulate'
    _manifest(stage, [_entry('00_1molal', 0, 1.0), _entry('01_1.5molal', 1, 1.5), _entry('02_2molal', 2, 2.0)])
    _condition(stage, '00_1molal', 1.0, status='running', gpu='0')
    minimising = _condition(stage, '01_1.5molal', 1.5, status='running', gpu='1')
    _write(minimising / 'minimization.mdp', 'nsteps = 5000\n')
    _step_log(minimising / 'min.log', 100)
    failed = _condition(stage, '02_2molal', 2.0, status='failed', gpu='2')
    _write(failed / 'min.gro', 'done\n')
    _write(failed / 'eq.gro', 'done\n')
    _write(failed / 'md.mdp', 'nsteps = 25000000\n')
    _step_log(failed / 'md.log', 1_000_000)

    parts = osmotic_progress.reading(tmp_path, 'Osmotic series', stage)['parts']
    assert [(part['state'], part['percent'], part['text']) for part in parts] == [
        ('running', None, 'preparing'),
        ('running', None, 'minimisation'),
        # 10 ns + 20 ns of 510 ns; the GPU of a finished condition is history, not shown.
        ('failed', 5.9, 'failed'),
    ]
    assert parts[0]['gpu'] == '0' and parts[1]['gpu'] == '1' and parts[2]['gpu'] is None
    assert parts[1]['leg'] == 'minimisation'


def test_a_run_without_condition_directories_is_left_to_the_engine_leg_reader(tmp_path):
    stage = tmp_path / 'stages' / '01_simulate'
    stage.mkdir(parents=True)
    assert osmotic_progress.reading(tmp_path, 'Osmotic series', stage) == {}
