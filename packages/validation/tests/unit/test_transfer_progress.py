"""Transfer progress names the solvent, window and lambda, and counts only units the stage has finished.

The transfer stage's mdrun legs outnumber any fixed leg chain (one minimisation + two legs per lambda), and each
window's mdp lives in that window's own directory. A generic leg counter cannot say which lambda is running or how
much of the whole stage is done; this pins the reading built from the plan, the stage's own completion files and the
current log tail.
"""
from __future__ import annotations

import json

from detergent_validation.execution.adapters import transfer_progress

PLAN = {'solvent': 'water', 'lambdas': [0.0, 0.5, 1.0]}


def fixture_stage(tmp_path, *, plan=PLAN, min_steps=500, eq_steps=1000, prod_steps=1000):
    run = tmp_path / 'run'
    stage = run / 'stages' / '01_simulate'
    (run / 'inputs').mkdir(parents=True)
    (run / 'manifest.json').write_text(json.dumps({'transfer_plan': plan}))
    (run / 'inputs' / 'min.mdp').write_text(f'integrator = steep  ; minimisation\nnsteps = {min_steps}  ; the run\'s duration\n')
    for solvent in transfer_progress._plan_solvents(plan):
        (stage / solvent).mkdir(parents=True)
        for index in range(len(plan['lambdas'])):
            window = stage / solvent / f'w{index:02d}'
            window.mkdir()
            (window / 'eq.mdp').write_text(f'dt = 0.02  ; CG step\nnsteps = {eq_steps}  ; the run\'s duration\n')
            (window / 'prod.mdp').write_text(f'dt = 0.02  ; CG step\nnsteps = {prod_steps}  ; the run\'s duration\n')
    return run, stage


def read(run, stage, text):
    log = run / 'logs' / '01_simulate.log'
    log.parent.mkdir(exist_ok=True)
    log.write_text(text)
    return transfer_progress.reading(run, 'Transfer windows', stage, log)


def test_a_minimising_leg_names_its_solvent_and_no_window(tmp_path):
    run, stage = fixture_stage(tmp_path)
    reading = read(run, stage, '+ gmx mdrun -deffnm min -ntomp 8\nstep 100\n')
    assert (reading['solvent'], reading['window'], reading['lambda']) == ('water', None, None)
    assert reading['windows'] == 3
    assert (reading['leg'], reading['legs'], reading['leg_index']) == ('min', 7, 1)
    assert (reading['step'], reading['steps'], reading['measured']) == (100, 500, True)
    assert reading['percent'] == 3


def test_each_window_names_its_lambda_and_its_own_mdp_length(tmp_path):
    run, stage = fixture_stage(tmp_path)
    (stage / 'water' / 'min.gro').write_text('done\n')
    reading = read(run, stage, '+ cd w00\n+ gmx grompp -f eq.mdp -o eq.tpr\n'
                                  '+ gmx mdrun -deffnm eq\nstep 250\n')
    assert (reading['solvent'], reading['window'], reading['lambda']) == ('water', 1, 0.0)
    assert (reading['leg'], reading['leg_index'], reading['steps']) == ('eq', 2, 1000)
    assert reading['percent'] == 18

    (stage / 'water' / 'w00' / 'eq.gro').write_text('done\n')
    reading = read(run, stage, '+ gmx grompp -f prod.mdp -o prod.tpr\n'
                                  '+ gmx mdrun -deffnm prod\nstep 500\n')
    assert (reading['window'], reading['lambda'], reading['leg']) == (1, 0.0, 'prod')
    assert reading['percent'] == 36

    (stage / 'water' / 'w00' / 'prod.gro').write_text('done\n')
    reading = read(run, stage, '+ cd w01\n+ gmx grompp -f eq.mdp -o eq.tpr\n+ gmx mdrun -deffnm eq\n')
    assert (reading['window'], reading['lambda'], reading['leg']) == (2, 0.5, 'eq')
    assert reading['step'] is None and reading['measured'] is False
    assert reading['percent'] == 43, 'three completed units of seven, and the fourth has no step yet'


def test_completed_windows_count_when_a_later_window_resumes(tmp_path):
    run, stage = fixture_stage(tmp_path)
    (stage / 'water' / 'min.gro').write_text('done\n')
    for index in (0, 1):
        window = stage / 'water' / f'w{index:02d}'
        (window / 'eq.gro').write_text('done\n')
        (window / 'prod.gro').write_text('done\n')
    reading = read(run, stage, '+ gmx mdrun -deffnm eq\nstep 500\n')
    assert (reading['solvent'], reading['window'], reading['lambda']) == ('water', 3, 1.0)
    assert reading['leg_index'] == 6
    assert reading['percent'] == 79


def test_a_legacy_two_solvent_plan_still_reads_for_the_reader_tolerance(tmp_path):
    legacy = {'solvents': ['water', 'octanol'], 'lambdas': [0.0, 0.5, 1.0]}
    run, stage = fixture_stage(tmp_path, plan=legacy)
    reading = read(run, stage, '+ gmx mdrun -deffnm min -ntomp 8\nstep 100\n')
    assert (reading['solvent'], reading['legs']) == ('water', 14)


def test_a_new_command_clears_the_previous_legs_step(tmp_path):
    run, stage = fixture_stage(tmp_path)
    reading = read(run, stage, '+ gmx mdrun -deffnm min\nstep 400\n+ gmx grompp -f eq.mdp -o eq.tpr\n')
    assert reading['leg'] == 'min' and reading['step'] is None
    assert reading['measured'] is False and reading['percent'] is None


def test_no_plan_means_no_reading(tmp_path):
    run, stage = fixture_stage(tmp_path)
    (run / 'manifest.json').unlink()
    assert read(run, stage, '+ gmx mdrun -deffnm min\nstep 1\n') == {}


def test_the_run_view_uses_the_transfer_reader_through_its_adapter(dashboard, tmp_path):
    from dashboard.web import views

    run, stage = fixture_stage(tmp_path)
    log = run / 'logs' / '01_simulate.log'
    log.parent.mkdir(exist_ok=True)
    log.write_text('+ gmx mdrun -deffnm min -ntomp 8\nstep 100\n')
    job = {'id': run.name, 'run_type': 'transfer', 'status': 'running'}
    stages = [{'name': 'Transfer windows', 'status': 'running', 'log': str(log)}]

    reading = views.progress(job, stages, run_dir=run)

    assert reading['solvent'] == 'water' and reading['window'] is None
    assert reading['legs'] == 7 and reading['leg'] == 'min'
    assert reading['percent'] == 3


def test_the_run_console_log_is_not_mistaken_for_the_stage_log(tmp_path):
    run, stage = fixture_stage(tmp_path)
    log = run / 'logs' / 'console.log'
    log.parent.mkdir(exist_ok=True)
    log.write_text('## Transfer windows\n$ bash -e -o pipefail transfer_simulation.sh\n')
    assert transfer_progress.reading(run, 'Transfer windows', stage, log) == {}


def _multi_gpu_stage(tmp_path, status='running'):
    run, stage = fixture_stage(tmp_path)
    manifest = json.loads((run / 'manifest.json').read_text())
    manifest.update({'status': status,
                     'transfer_plan': {**PLAN, 'equilibration_ps': 500, 'production_ps': 20000}})
    (run / 'manifest.json').write_text(json.dumps(manifest))
    for solvent in transfer_progress._plan_solvents(PLAN):
        (stage / solvent / 'min.gro').write_text('done\n')
    (stage / 'mdrun-hardware.json').write_text(json.dumps({
        'concurrency': 2, 'order': ['0', '1'],
        'gpus': {'0': {'flags': '-gpu_id 0'}, '1': {'flags': '-gpu_id 1'}},
    }))
    return run, stage


def test_a_multi_gpu_stage_reports_one_part_per_window_with_its_gpu(tmp_path):
    run, stage = _multi_gpu_stage(tmp_path)
    for window, step in (('w00', 250), ('w01', 500)):
        (stage / 'water' / window / 'eq.log').write_text(f'Step Time\n {step} 0.5\n')
    reading = transfer_progress.reading(run, 'Transfer windows', stage, None)

    assert reading['parts_label'] == 'Windows'
    parts = {part['key']: part for part in reading['parts']}
    assert parts['water-min']['state'] == 'complete'
    assert 'octanol-min' not in parts
    assert (parts['water-w00']['state'], parts['water-w00']['gpu']) == ('running', '0')
    assert (parts['water-w01']['state'], parts['water-w01']['gpu']) == ('running', '1')
    assert parts['water-w00']['percent'] == 0.6
    assert parts['water-w01']['percent'] == 1.2
    assert parts['water-w02']['state'] == 'queued'
    assert parts['water-w02']['gpu'] is None
    assert reading['summary'] == '1 complete · 2 running · 1 queued'


def test_a_failed_multi_gpu_stage_marks_its_attempted_window_and_still_skips_completed_ones(tmp_path):
    run, stage = _multi_gpu_stage(tmp_path, status='failed')
    (stage / 'water/w00/eq.gro').write_text('done\n')
    (stage / 'water/w00/prod.gro').write_text('done\n')
    (stage / 'water/w01/eq.log').write_text('Step Time\n 250 0.5\n')
    reading = transfer_progress.reading(run, 'Transfer windows', stage, None)
    parts = {part['key']: part for part in reading['parts']}

    assert parts['water-w00']['state'] == 'complete'
    assert (parts['water-w01']['state'], parts['water-w01']['gpu']) == ('failed', '0')
    assert parts['water-w02']['state'] == 'queued'
