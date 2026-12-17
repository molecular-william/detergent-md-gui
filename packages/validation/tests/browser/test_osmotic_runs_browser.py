"""The Runs list and Running now show one small bar per osmotic condition, on the GPU running it.

The series is one run, so the engine's single stage bar has only one thing to show, and the stage log it would read
interleaves every active condition. This renders the per-condition progress the run itself records, with the
equilibration/production simulated time as the weight. Only the Runs surface is asserted here.
"""
import json

from playwright.sync_api import expect


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _step_log(path, step):
    _write(path, '           Step           Time\n'
                 f'{step:>15d}' + f'{step * 0.02:>17.5f}\n')


def _condition(stage, directory, molality, *, status=None, gpu=None, leg=None, step=None, steps=None):
    condition = stage / 'conditions' / directory
    _write(condition / 'osmotic_condition.json', json.dumps({
        'molality_requested': molality, 'molality_achieved': molality, 'solute_molecules': 70,
        'dividing_area_nm2': 25.41733, 'production_ps': 500000.0, 'equilibration_ps': 10000.0}))
    if status is not None:
        _write(condition / 'condition.json', json.dumps({'status': status, 'gpu': gpu}))
    if leg == 'min':
        _write(condition / 'minimization.mdp', 'nsteps = 5000\n')
        _step_log(condition / 'min.log', 100)
    elif leg == 'eq':
        _write(condition / 'min.gro', 'done\n')
        _write(condition / 'eq.mdp', f'nsteps = {steps}\n')
        _step_log(condition / 'eq.log', step)
    elif leg == 'md':
        _write(condition / 'min.gro', 'done\n')
        _write(condition / 'eq.gro', 'done\n')
        _write(condition / 'md.mdp', f'nsteps = {steps}\n')
        _step_log(condition / 'md.log', step)


def _seed_running_series(dashboard):
    runs = dashboard.coordinator.RUNS
    job_id = '0000000000b1'
    dashboard.coordinator.database().replace([{
        'id': job_id, 'label': 'Lactose osmotic series · 5 conditions', 'molecule_id': 'Lactose',
        'molecule_name': 'Lactose', 'run_type': 'osmotic', 'method': 'osmotic', 'status': 'running',
        'stage': 'Osmotic series', 'created': '2026-12-17T08:34:40+00:00',
        'started_at': '2026-12-17T08:34:40+00:00', 'layout_version': 2,
        'stage_plan': ['Osmotic series']}])
    stage = runs / job_id / 'stages' / '01_simulate'
    _write(stage / 'conditions.json', json.dumps({'attempts_max': 3, 'conditions': [
        {'directory': '00_0.5molal', 'index': 0, 'molality': 0.5},
        {'directory': '01_1molal', 'index': 1, 'molality': 1.0},
        {'directory': '02_1.5molal', 'index': 2, 'molality': 1.5},
        {'directory': '03_2molal', 'index': 3, 'molality': 2.0},
        {'directory': '04_2.5molal', 'index': 4, 'molality': 2.5},
    ]}))
    _condition(stage, '00_0.5molal', 0.5, status='complete')
    _condition(stage, '01_1molal', 1.0, status='running', gpu='1', leg='md', step=2_500_000, steps=25_000_000)
    _condition(stage, '02_1.5molal', 1.5, status='running', gpu='2', leg='eq', step=250_000, steps=500_000)
    _condition(stage, '03_2molal', 2.0)
    _condition(stage, '04_2.5molal', 2.5, status='failed', leg='md', step=1_000_000, steps=25_000_000)
    _write(runs / job_id / 'logs' / '01_simulate.log', 'series: ceiling 3 attempts per condition\n')
    _write(runs / job_id / 'manifest.json', json.dumps({
        'run_type': 'osmotic', 'stage_plan': ['Osmotic series'],
        'stages': [{'name': 'Osmotic series', 'status': 'running', 'log': 'logs/01_simulate.log',
                    'started_at': '2026-12-17T08:34:40+00:00'}],
    }))
    return job_id


def test_the_runs_row_and_running_now_show_one_bar_per_condition_and_gpu(dashboard, live_page):
    job_id = _seed_running_series(dashboard)
    page, errors = live_page
    page.goto(f'{live_page.base_url}/detergent-validation/runs')

    row = page.locator(f'.job[data-id="{job_id}"]')
    parts = row.locator('.job-parts')
    expect(parts).to_be_visible()
    expect(parts.locator('.job-parts-summary')).to_have_text('1 complete · 2 running · 1 queued · 1 failed')
    expect(parts.locator('.job-part')).to_have_count(5)
    expect(parts.locator('.job-part[data-state="running"]')).to_have_count(2)
    expect(parts.locator('.job-part[data-state="complete"]')).to_have_count(1)
    expect(parts.locator('.job-part[data-state="queued"]')).to_have_count(1)
    expect(parts.locator('.job-part[data-state="failed"]')).to_have_count(1)

    # Only the active conditions name a GPU, and each on its own row.
    expect(parts.locator('.job-part-gpu')).to_have_text(['GPU 1', 'GPU 2'])
    expect(parts.locator('.job-part').nth(1)).to_contain_text('production · 11.8%')
    expect(parts.locator('.job-part').nth(2)).to_contain_text('equilibration · 1%')
    expect(parts.locator('.job-part').nth(3)).to_contain_text('queued')
    expect(parts.locator('.job-part').nth(4)).to_contain_text('failed')
    width = parts.locator('.job-part').nth(1).locator('.job-part-fill').evaluate('(el) => el.style.width')
    assert width == '11.8%', width
    # The single stage bar, the one-stage rail and the mixed-log ETA are replaced while parts are shown.
    expect(row.locator('.job-progress')).to_be_hidden()
    expect(row.locator('.workflow-timeline')).to_be_hidden()
    expect(row.locator('.job-eta')).to_be_hidden()

    now = page.locator('#runs-now')
    expect(now).to_be_visible()
    expect(now.locator('.now-name')).to_have_text('Lactose osmotic series · 5 conditions')
    expect(now.locator('.hero-rail')).to_have_count(0)
    expect(now.locator('.now-parts .job-part')).to_have_count(5)
    expect(now.locator('.now-parts .job-parts-summary')).to_have_text(
        '1 complete · 2 running · 1 queued · 1 failed')
    expect(now.locator('.eta')).to_be_hidden()
    assert errors == [], errors
