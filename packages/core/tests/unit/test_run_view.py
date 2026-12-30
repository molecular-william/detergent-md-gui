"""The run view: what the browser is shown about a run, built from plain inputs.

Deciding which fields a run presents, where its logs are, and what its ETA says is a
view concern. It lives in one module that takes a job record, the run's directory, its
manifest and the ownership flags as arguments -- so it can be tested without a Flask
app, and so a request cannot be aborted from inside it.
"""
import json
from datetime import datetime, timedelta, timezone

from dashboard.execution import protocol
from dashboard.web import views

RUN_ID = 'a' * 12


def job(**overrides):
    record = {'id': RUN_ID, 'status': 'completed', 'created': '2026-09-24T00:00:00+00:00',
              'edited': None, 'run_type': 'aa_only', 'stage': 'complete'}
    record.update(overrides)
    return record


def test_run_view_builds_without_flask(tmp_path):
    view = views.run_view(job(), run_dir=tmp_path, manifest={'stages': [], 'stage_plan': ['AA solvation']},
                          ownership={'can_delete': True}, summary=True)
    assert view['id'] == RUN_ID
    assert view['stages'] == []
    assert view['workflow_stages'] == ['AA solvation']
    assert view['elapsed_seconds'] is None


def test_an_unusable_run_id_is_reported_in_the_view_not_raised():
    """A view built from a record that cannot address a directory says so.

    The coordinator used to abort(404) from inside the same method that builds the
    view; a pure view has nothing to abort, so it reports the record as unrepairable.
    """
    view = views.run_view({'id': '../not-a-run', 'status': 'completed'}, run_dir=None)
    assert view['status'] == 'failed'
    assert 'Invalid persisted run name' in view['error']
    assert (view['can_cancel'], view['can_retry'], view['can_delete']) == (False, False, False)
    assert view['stages'] == [] and view['elapsed_seconds'] is None and view['analyses'] == []


# D1's line needs two integers on every run card, so the view carries them rather than each card fetching a
# comparison of its own. They are projected from the summary the analysis published -- the same counts card 1 of the
# panel badges -- and never recomputed here. A view is only built at all when `run_dir` is a directory: with no
# directory the run is reported unrepairable, whatever its analyses say.


def test_a_published_comparison_puts_its_counts_on_the_view(tmp_path):
    view = views.run_view(job(analyses=[
        {'kind': 'mapping-consistency', 'status': 'completed', 'id': 'a1',
         'result': {'pairs': {'pairs': 6, 'compared': 6, 'cg_outside_aa_range': 1}}}]), run_dir=tmp_path)

    assert view['consistency'] == {'pairs': 6, 'compared': 6, 'outside': 1}


def test_a_run_with_nothing_comparable_has_no_consistency(tmp_path):
    assert views.run_view(job(), run_dir=tmp_path)['consistency'] is None
    assert views.run_view(job(analyses=[{'kind': 'surfaces', 'status': 'completed'}]),
                          run_dir=tmp_path)['consistency'] is None


def test_a_comparison_that_did_not_finish_is_not_a_summary(tmp_path):
    """A count from an attempt that did not finish is not something a card may state."""
    for status in ('failed', 'running', 'queued'):
        view = views.run_view(job(analyses=[
            {'kind': 'mapping-consistency', 'status': status,
             'result': {'pairs': {'pairs': 6, 'cg_outside_aa_range': 0}}}]), run_dir=tmp_path)
        assert view['consistency'] is None, status


def test_the_newest_completed_attempt_is_the_one_stated(tmp_path):
    view = views.run_view(job(analyses=[
        {'kind': 'mapping-consistency', 'status': 'completed', 'id': 'older',
         'result': {'pairs': {'pairs': 6, 'cg_outside_aa_range': 2}}},
        {'kind': 'mapping-consistency', 'status': 'completed', 'id': 'newer',
         'result': {'pairs': {'pairs': 6, 'cg_outside_aa_range': 0}}}]), run_dir=tmp_path)

    assert view['consistency']['outside'] == 0, 'the later attempt is the one that answers'


def test_a_comparison_without_pair_counts_states_nothing(tmp_path):
    """An older artifact may carry no `pairs` block; the card falls back rather than inventing a zero."""
    view = views.run_view(job(analyses=[{'kind': 'mapping-consistency', 'status': 'completed',
                                         'result': {'comparison': 'AA vs CG'}}]), run_dir=tmp_path)

    assert view['consistency'] is None


def test_an_incomplete_analysis_record_does_not_raise(tmp_path):
    """`directory` is written for every attempt, but the view reports rather than raises, so a record without one
    costs the runs list a progress line and not a 500."""
    view = views.run_view(job(analyses=[{'kind': 'mapping-consistency', 'status': 'running'}]), run_dir=tmp_path)

    assert view['consistency'] is None
    assert view['analyses'][0]['status'] == 'running'


def test_the_summary_shape_hides_the_heavy_fields(tmp_path):
    stages = [{'name': 'AA solvation', 'status': 'complete', 'started_at': 'T0', 'ended_at': 'T1',
               'command': ['gmx', 'solvate'], 'log': str(tmp_path / 'logs/x.log')}]
    record = job(pid=4242, gromacs_eta='soon', internal_note='kept in the full view')
    manifest = {'stages': stages, 'stage_plan': ['AA solvation']}
    full = views.run_view(record, run_dir=tmp_path, manifest=manifest)
    # The full view is the record minus the hidden fields; summary is an allowlist.
    assert 'pid' not in full and 'gromacs_eta' not in full
    assert full['internal_note'] == 'kept in the full view'
    assert full['stages'][0]['command'] == ['gmx', 'solvate']
    assert 'detail_revision' not in full
    summary = views.run_view(record, run_dir=tmp_path, manifest=manifest, summary=True)
    assert set(summary['stages'][0]) == {'name', 'status', 'started_at', 'ended_at'}
    assert 'internal_note' not in summary
    assert summary['detail_revision']


def test_the_protein_is_in_the_summary_when_the_record_names_one(tmp_path):
    """The run index groups pdc runs by protein and reads the list's summary, so the field must survive the allowlist."""
    view = views.run_view(job(run_type='pdc', protein='1AT9'), run_dir=tmp_path,
                          manifest={'stages': [], 'protein': 'proteins/1AT9.pdb'}, summary=True)
    assert view['protein'] == '1AT9'


def test_the_protein_falls_back_to_the_manifest_in_both_views(tmp_path):
    """An older pdc record predates its own `protein` field; the manifest it wrote is the only place that names it."""
    manifest = {'stages': [], 'protein': 'molecules/2ydo/v1/2ydo.pdb'}
    for summary in (False, True):
        view = views.run_view(job(run_type='pdc'), run_dir=tmp_path, manifest=manifest, summary=summary)
        assert view['protein'] == 'molecules/2ydo/v1/2ydo.pdb', summary


def test_a_micelle_only_manifest_adds_no_protein_key(tmp_path):
    """A micelle-only run records the absence as an empty string; the row must not gain a key for it."""
    for summary in (False, True):
        view = views.run_view(job(run_type='pdc'), run_dir=tmp_path,
                              manifest={'stages': [], 'protein': ''}, summary=summary)
        assert 'protein' not in view, summary


def test_elapsed_time_comes_from_the_recorded_timestamps(tmp_path):
    record = job(status='running', started_at='2026-09-24T00:00:00+00:00', ended_at='2026-09-24T00:10:00+00:00')
    view = views.run_view(record, run_dir=tmp_path, manifest={'stages': []})
    assert view['elapsed_seconds'] == 600
    assert view['metadata_warnings'] == []
    broken = views.run_view(job(started_at='yesterday'), run_dir=tmp_path, manifest={'stages': []})
    assert broken['elapsed_seconds'] is None
    assert any('timestamp' in warning for warning in broken['metadata_warnings'])


def test_the_eta_comes_from_the_running_stage_log(tmp_path):
    log = tmp_path / 'logs' / '01_solvation.log'
    log.parent.mkdir(parents=True)
    log.write_text('starting mdrun\nwill finish Thu Sep 24 12:00:00 2026\n')
    record = job(status='running', stage_plan=['AA solvation'])
    stages = [{'name': 'AA solvation', 'status': 'running', 'log': str(log)}]
    view = views.run_view(record, run_dir=tmp_path,
                          manifest={'stages': stages, 'stage_plan': ['AA solvation']})
    assert view['gromacs_eta'] == 'Thu Sep 24 12:00:00 2026'
    assert view['eta_source'] == 'GROMACS console output'


def test_a_resumed_attempt_does_not_read_the_previous_attempts_console_log(tmp_path):
    """The same contract the log resolver pins, at the level the browser sees it."""
    logs = tmp_path / 'logs'
    logs.mkdir()
    (logs / 'console.log').write_text('starting mdrun\nwill finish OLD ATTEMPT\n')
    record = job(status='running', resume_in_place=True, resume_count=1, stage_plan=['AA solvation'])
    stages = [{'name': 'AA solvation', 'status': 'running',
               'log': str(logs / 'resume-0001' / '01_solvation.log')}]
    manifest = {'stages': stages, 'stage_plan': ['AA solvation']}
    assert 'gromacs_eta' not in views.run_view(record, run_dir=tmp_path, manifest=manifest,
                                               console_log=logs / 'console.log')
    current = logs / 'resume-0001' / '01_solvation.log'
    current.parent.mkdir(parents=True)
    current.write_text('starting mdrun\nwill finish CURRENT ATTEMPT\n')
    view = views.run_view(record, run_dir=tmp_path, manifest=manifest, console_log=logs / 'console.log')
    assert view['gromacs_eta'] == 'CURRENT ATTEMPT'


def test_a_run_types_own_parts_are_not_replaced_by_the_generic_leg_counter(tmp_path, monkeypatch):
    """The osmotic series returns one part per concentration; the engine must not overwrite them with a leg count
    from the shared stage log, which is exactly the reading the series reader exists to avoid."""
    log = tmp_path / 'logs' / '01_solvation.log'
    log.parent.mkdir(parents=True)
    log.write_text('+ gmx mdrun -deffnm min\nstep 1\n')
    parts = {'stage': 'Osmotic series', 'parts_label': 'Conditions',
             'parts': [{'label': '0.5 molal', 'state': 'running', 'percent': None, 'text': 'minimisation'}],
             'summary': '1 running'}
    real = protocol.adapter_for

    class PartsAdapter:
        def __init__(self, adapter):
            self._adapter = adapter

        def __getattr__(self, name):
            return getattr(self._adapter, name)

        progress = staticmethod(lambda run_dir, name, directory, path: dict(parts))

    monkeypatch.setattr(protocol, 'adapter_for', lambda run_type: PartsAdapter(real(run_type)))
    record = job(status='running', stage_plan=['AA solvation'])
    stages = [{'name': 'AA solvation', 'status': 'running', 'log': str(log)}]
    view = views.run_view(record, run_dir=tmp_path, manifest={'stages': stages, 'stage_plan': ['AA solvation']})
    assert view['progress']['parts'] == parts['parts']
    assert view['progress']['summary'] == '1 running'
    assert 'legs' not in view['progress']


def test_analyses_are_summarised_and_a_running_one_reports_its_phase(tmp_path):
    directory = tmp_path / 'analyses/abc'
    directory.mkdir(parents=True)
    (directory / 'progress.json').write_text(json.dumps({'phase': 'parsing trajectory'}))
    record = job(analyses=[{'id': 'abc', 'kind': 'sasa', 'status': 'running', 'directory': 'analyses/abc',
                            'outputs': [{'name': 'heavy'}], 'created_at': 'T0'}])
    full = views.run_view(record, run_dir=tmp_path, manifest={'stages': []})
    assert full['analyses'][0]['outputs'] == [{'name': 'heavy'}]
    assert full['analyses'][0]['progress'] == 'parsing trajectory'
    summary = views.run_view(record, run_dir=tmp_path, manifest={'stages': []}, summary=True)
    assert 'outputs' not in summary['analyses'][0]
    assert summary['analyses'][0]['progress'] == 'parsing trajectory'


def test_an_unreadable_manifest_is_reported_and_still_yields_a_view(tmp_path):
    (tmp_path / 'manifest.json').write_text('{not json')
    view = views.run_view(job(), run_dir=tmp_path, manifest={})
    assert view['stages'] == []
    assert any('unreadable' in warning for warning in view['metadata_warnings'])


def test_an_external_worker_blocks_reuse_and_offers_queued_deletion(tmp_path):
    record = job(status='completed')
    view = views.run_view(record, run_dir=tmp_path, manifest={'stages': []},
                          ownership={'can_delete': True, 'can_cancel': False, 'can_retry': False}, busy=True)
    assert view['can_delete'] is True
    assert view['resume_stages'] == []
    assert any('external worker' in warning for warning in view['metadata_warnings'])


def test_a_queued_delete_is_shown_and_suppresses_the_delete_button(tmp_path):
    record = job(status='failed', pending_delete={'requested_at': 'T0'})
    view = views.run_view(record, run_dir=tmp_path, manifest={'stages': []},
                          ownership={'can_delete': True, 'can_cancel': False, 'can_retry': True})
    assert view['pending_delete'] == {'requested_at': 'T0'}
    assert view['can_delete'] is False
    assert any('queued' in warning for warning in view['metadata_warnings'])

    failed = job(status='failed', pending_delete={'requested_at': 'T0', 'error': 'locked'})
    view = views.run_view(failed, run_dir=tmp_path, manifest={'stages': []},
                          ownership={'can_delete': True, 'can_cancel': False, 'can_retry': True})
    assert view['can_delete'] is True
    assert any('locked' in warning for warning in view['metadata_warnings'])


def test_the_detail_revision_follows_the_manifest(tmp_path):
    record = job()
    first = views.run_view(record, run_dir=tmp_path, manifest={'stages': [], 'stage_plan': ['AA solvation']}, summary=True)
    second = views.run_view(record, run_dir=tmp_path, manifest={'stages': [], 'stage_plan': ['CG simulation']}, summary=True)
    assert first['detail_revision'] != second['detail_revision']


def test_the_eta_parser_ignores_estimates_before_the_latest_mdrun(tmp_path):
    text = 'will finish STALE\nstarting mdrun\nremaining wall clock time: 42.5 s\n'
    assert views.parse_gromacs_eta(text) == {'eta_source': 'GROMACS console output',
                                             'gromacs_remaining_seconds': 42.5}
    assert views.parse_gromacs_eta('nothing to see') == {}


def test_a_running_run_reports_live_throughput_from_its_step_counter(tmp_path):
    run = tmp_path / ('a' * 12)
    (run / 'logs').mkdir(parents=True)
    stage = run / 'stages/4_CG_sim/inputs'
    stage.mkdir(parents=True)
    (stage / 'CG_prod.mdp').write_text('integrator = md\nnsteps = 400\ndt = 0.01\n')
    log = run / 'logs/4_CG_sim.log'
    log.write_text('+ gmx grompp -f inputs/CG_prod.mdp -o CG_prod.tpr\n+ gmx mdrun -deffnm CG_prod\nstep 200\n')
    started = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat()
    record = job(status='running', run_type='cg', started_at=started)
    stages = [{'name': 'CG simulation', 'status': 'running', 'log': str(log), 'started_at': started}]
    view = views.run_view(record, run_dir=run, manifest={'run_type': 'cg', 'stages': stages,
                                                          'stage_plan': ['CG simulation']})
    # 200 steps at 10 fs is 0.002 ns in ten minutes, i.e. 0.288 ns/day, not the previous leg's Performance line.
    assert 0 < view['ns_per_day'] < 1, view['ns_per_day']


def test_live_throughput_is_simulated_nanoseconds_over_wall_time():
    now = datetime(2026, 11, 13, 12, 0, tzinfo=timezone.utc)
    progress = {'ns_done': 2.0, 'started_at': (now - timedelta(minutes=10)).isoformat()}
    assert views.live_ns_per_day(progress, now=now) == 288.0
    assert views.live_ns_per_day({'ns_done': 0.0, 'started_at': now.isoformat()}, now=now) is None
    assert views.live_ns_per_day({'ns_done': 2.0}, now=now) is None


def test_tail_returns_the_end_of_a_log_and_nothing_for_a_missing_one(tmp_path):
    log = tmp_path / 'x.log'
    log.write_text('a' * 100 + 'END')
    assert views.tail(log, limit=3) == 'END'
    assert views.tail(tmp_path / 'absent.log') == ''


# The card states the run's own GROMACS throughput, so the view reads it from the stage logs the run wrote. A
# multi-leg stage prints one `Performance:` per leg, and the best leg is the number a reader compares.

def test_the_highest_throughput_among_the_stage_logs_is_the_one_stated(tmp_path):
    logs = tmp_path / 'logs'
    logs.mkdir()
    (logs / '01_nvt.log').write_text('Performance:     1200.5        0.011        0.163            9.259\n')
    (logs / '04_md.log').write_text('Performance:     2124.666        0.011        0.163            9.259\n')

    assert views.performance_ns_per_day(tmp_path) == 2124.666


def test_a_performance_line_after_the_tail_window_still_parses(tmp_path):
    """A production log is large; its final leg's line is at the end, which is exactly what the tail covers."""
    logs = tmp_path / 'logs'
    logs.mkdir()
    log = logs / 'md.log'
    log.write_text('step 0  0.0  0.0\n' * 8192 + 'Performance:     2124.666        0.011        0.163            9.259\n')
    assert log.stat().st_size > 65536

    assert views.performance_ns_per_day(tmp_path) == 2124.666


def test_a_run_whose_logs_state_no_throughput_reports_none(tmp_path):
    assert views.performance_ns_per_day(tmp_path) is None
    assert views.run_view(job(), run_dir=tmp_path, manifest={'stages': []})['ns_per_day'] is None


def test_the_summary_view_carries_the_throughput(tmp_path):
    logs = tmp_path / 'logs'
    logs.mkdir()
    (logs / '04_nvt.log').write_text('Performance:     2124.666        0.011        0.163            9.259\n')

    view = views.run_view(job(), run_dir=tmp_path, manifest={'stages': []}, summary=True)

    assert view['ns_per_day'] == 2124.666


def test_a_screening_stub_says_so_in_the_view(tmp_path):
    """The Runs tab must not present a stub as a completed simulation."""
    from dashboard.web import views
    job = {'id': 'a' * 12, 'status': 'completed', 'run_type': 'cg',
           'parameterization': {'kind': 'composition', 'composition_id': 'c' * 16},
           'execution_kind': 'screening-stub'}
    assert views.run_view(job, run_dir=tmp_path, summary=True)['execution_note'] == 'screening stub — no MD executed'
    plain = views.run_view({**job, 'execution_kind': None}, run_dir=tmp_path, summary=True)
    assert 'execution_note' not in plain, 'only a run that declares itself a stub says so'
