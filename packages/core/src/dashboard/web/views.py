"""What the browser is shown about a run: a view built from plain inputs.

The coordinator owns a run's lifecycle. Which fields a run presents, where its logs are
and what the ETA read from them says are view concerns, so they live here as functions
of the record, the run's directory, its manifest and the ownership flags -- testable
without a Flask app, and with nothing inside that can abort a request.

Two of the inputs exist because the view must not reach for them itself: ``ownership``
(the coordinator knows which of its workers holds a run) and ``console_log`` (the
console log lives outside the run directory in the pre-2.0 layout).
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from pathlib import Path

from .. import features, run_names
from ..analysis.runs import layout
from ..execution import protocol, workflow
from ..execution.adapters import cg
from ..execution.coordination.manifest import stage_log_path as resolve_stage_log
from . import progress as stage_progress
from . import stage_settings

VISIBLE_FIELDS = frozenset((
    'id','label','detergent','molecule_name','molecule_id','method','profile','protein',
    'status','stage','created','started_at','ended_at','error',
    'artifact_revision','run_type','execution_kind','run_bytes','pending_rename','pending_delete','parameterization',
    # A protocol family's role and links: which runs are seeds, which are replicas of which seed, and the count, index
    # and velocity seed a replica records. A single run carries none of them.
    'protocol_role','seed_run_id','replica_index','replica_count','replica_seed','replica_ns',
))
HIDDEN_FIELDS = frozenset((
    'pid','gromacs_eta','gromacs_remaining_seconds','eta_minutes','stage_estimate_minutes',
))
ANALYSIS_SUMMARY_FIELDS = frozenset((
    'id','kind','status','created_at','started_at','ended_at','error','directory',
))
STAGE_SUMMARY_FIELDS = frozenset(('name','status','started_at','ended_at'))
UNREPAIRABLE = 'Invalid persisted run name; repair the metadata before using this record'
# GROMACS prints `Performance: <ns/day> <ns/day/GPU?> <hours> <hours>` per mdrun leg; the first number is the leg's
# throughput. The parser sees only a log's tail, so one match per file is enough, and the highest wins across legs.
PERFORMANCE = re.compile(r'Performance:\s+([0-9]+(?:\.[0-9]+)?)')
# A running log is appended and an ended run's is immutable; `/api/jobs` re-reads up to 100 runs every ten seconds,
# so the tail of each log is parsed once per (path, mtime, size). The cap bounds a long-lived dashboard's memory; clearing wholesale
# is safe because every entry is a pure function of the file it names.
PERFORMANCE_CACHE = {}
PERFORMANCE_CACHE_MAX = 4096
# `eta` re-parses a running log's last 64 KiB on every poll for GROMACS' own estimate, and `detail_revision` serialises
# and hashes a manifest for every summary row. Both are pure functions of a file at a (path, mtime, size), so each keeps
# its own bounded dict beside the throughput cache: the same poll over an unchanged run costs no parse and no digest.
ETA_CACHE = {}
DETAIL_CACHE = {}


def _bounded(store, key, build):
    """The value cached under `key`, built once; a full store is cleared wholesale.

    Every cache here keys on a file's (path, mtime, size), and every value is a pure function of that file, so
    clearing costs a re-parse and never a wrong answer.
    """
    if key in store:
        return store[key]
    value = build()
    if len(store) >= PERFORMANCE_CACHE_MAX:
        store.clear()
    store[key] = value
    return value


def usable_run_id(job) -> bool:
    """Whether a record's id can address a run directory at all.

    The rule is run_names' own, not a second spelling of it: the panel, the path resolver and adoption must agree, or a
    run exists and cannot be seen.
    """
    try:
        run_names.validate(job.get('id'))
    except (TypeError, ValueError):
        return False
    return True


def tail(path, limit=65536) -> str:
    """The end of a log file, or nothing when it is not there."""
    path = Path(path)
    if not path.is_file():
        return ''
    with path.open('rb') as fp:
        fp.seek(max(0, path.stat().st_size - limit))
        return fp.read(limit).decode('utf-8', errors='replace')


def performance_ns_per_day(run_dir):
    """The run's highest GROMACS throughput among its own stage logs, in ns/day, or None.

    Read from the run's logs rather than its record: `Performance:` is what mdrun printed, and a multi-leg stage
    states it once per leg, so the best leg is the number a reader compares. Logs can be large, so each file is read
    only from its tail, and only once per (path, mtime, size) -- they do not change after a run ends.
    """
    logs = Path(run_dir) / 'logs'
    try:
        paths = sorted(logs.glob('*.log'))
    except OSError:
        return None
    best = None
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue
        key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
        found = _bounded(PERFORMANCE_CACHE, key,
                         lambda: max((float(match) for match in PERFORMANCE.findall(tail(path))), default=None))
        if found is not None and (best is None or found > best):
            best = found
    return best


def live_ns_per_day(progress, now=None):
    """A running stage's throughput from simulated nanoseconds and wall time, or None when either is unknown.

    GROMACS prints `Performance:` once, when a leg ends, so the log's own number cannot move during the leg a reader is
    watching. The step counter and the stage's start are available every poll; this turns them into the same unit.
    """
    if not isinstance(progress, dict):
        return None
    ns_done, started = progress.get('ns_done'), progress.get('started_at')
    try:
        ns = float(ns_done)
        began = datetime.fromisoformat(started)
    except (TypeError, ValueError):
        return None
    if not ns > 0:
        return None
    current = now or (datetime.now() if began.tzinfo is None else datetime.now(began.tzinfo))
    try:
        seconds = (current - began).total_seconds()
    except TypeError:
        return None
    if seconds <= 0:
        return None
    return round(ns / (seconds / 86400), 1)


def parse_gromacs_eta(text) -> dict:
    """The estimate GROMACS reported after its latest mdrun start/end marker."""
    text = re.split(r'(?:starting mdrun|Finished mdrun)', text, flags=re.I)[-1]
    matches = list(re.finditer(r'remaining wall clock time:\s*([0-9]+(?:\.[0-9]+)?)\s*s|will finish\s+([^\r\n]+)', text, re.I))
    if not matches:
        return {}
    latest = matches[-1]
    data = {'eta_source': 'GROMACS console output'}
    if latest.group(1):
        data['gromacs_remaining_seconds'] = float(latest.group(1))
    else:
        data['gromacs_eta'] = latest.group(2).strip()
    return data


def ownership_flags(job, *, active=False, analysis_active=False, held=False) -> dict:
    """can_cancel / can_retry / can_delete for a run, given who holds it locally.

    `held` is a run queued for a GPU that has no free slot: no worker owns it, but the reader may still cancel it --
    it has not started, and the queue is the only thing keeping it alive.
    """
    return {
        'can_cancel': (active or held) and job['status'] in ('queued','running'),
        'can_retry': job['status'] == 'failed',
        'can_delete': job['status'] in ('completed','failed','cancelled','blocked') and not active and not analysis_active,
    }


def analysis_view(job, summary) -> list:
    """Public analysis records; summary drops the heavy 'outputs' list."""
    keys = ANALYSIS_SUMMARY_FIELDS if summary else ANALYSIS_SUMMARY_FIELDS | {'outputs'}
    return [{k: v for k, v in task.items() if k in keys} for task in job.get('analyses', [])]


def with_running_progress(tasks, run_dir):
    """Each running attempt's phase from its own `progress.json`, written in place.

    `directory` is written by the worker for every attempt, but a record that lacks it must cost the runs list a
    progress line rather than a 500: a view's one promise is to report instead of raising. The route and the run view
    share this so a running attempt reads the same in both.
    """
    for task in tasks:
        if task['status'] == 'running' and task.get('directory'):
            try: task['progress'] = json.loads((Path(run_dir) / task['directory'] / 'progress.json').read_text())['phase']
            except (OSError, ValueError): pass
    return tasks


def consistency_summary(job):
    """The integers a run card states about its comparison, or `None` when there is nothing to state.

    Projected from the summary the analysis published into the job record -- the same counts card 1 of the panel
    badges -- rather than exposing the analyses' `result` wholesale: a card needs two numbers, and the same field on
    a surfaces analysis weighs 3.5 kB of commands and checksums. Only a `completed` attempt answers and the newest
    one wins, because a count from an attempt that did not finish is not something a card may state.
    """
    for task in reversed(job.get('analyses') or []):
        if task.get('kind') != 'mapping-consistency' or task.get('status') != 'completed':
            continue
        pairs = (task.get('result') or {}).get('pairs')
        if not isinstance(pairs, dict) or not isinstance(pairs.get('pairs'), int):
            return None
        return {'pairs': pairs['pairs'], 'compared': pairs.get('compared'),
                'outside': pairs.get('cg_outside_aa_range') or 0}
    return None


def elapsed(job):
    """(elapsed_seconds, warnings); (None, []) when the record has no started_at."""
    start = job.get('started_at')
    if not start:
        return None, []
    try:
        began = datetime.fromisoformat(start)
        ended = datetime.fromisoformat(job['ended_at']) if job.get('ended_at') else datetime.now(began.tzinfo)
        return max(0, (ended - began).total_seconds()), []
    except (ValueError, TypeError):
        return None, ['Invalid persisted timestamp; elapsed time unavailable']


def plan_names(job, manifest=None):
    """The workflow's stage names, whichever spelling the plan arrives in.

    A manifest's `stage_plan` is the workflow's `(name, script)` pairs, and the timeline looks each stage up in the run's
    own stage records *by name*: pairs left every lookup empty, so a protein-detergent build -- the one run type whose
    plan is always recorded in the manifest -- drew ten blank dots with no tick for the seven stages it had completed.
    The plan also comes from the job's own run type; `cg.STAGES` is only the last resort for a record that states neither.
    """
    plan = (manifest or {}).get('stage_plan') or job.get('stage_plan')
    if not plan:
        try:
            plan = workflow.stage_definitions(job)[0]
        except (KeyError, ValueError, IndexError, TypeError):
            plan = cg.STAGES
    return [entry[0] if isinstance(entry, (list, tuple)) else entry for entry in plan]


def stage_view(job, manifest):
    """(stages, workflow_stages) with defensive type checks."""
    stages = manifest.get('stages', []) if manifest else []
    if not isinstance(stages, list) or any(not isinstance(stage, dict) for stage in stages):
        stages = []
    return stages, plan_names(job, manifest)


def running_stage(job, stages):
    """(the stage this run is in, the directory its script ran in) or (None, None)."""
    if job.get('status') != 'running':
        return None, None
    current = next((s for s in reversed(stages) if s.get('status') == 'running'), None)
    if not current:
        return None, None
    stage_dir = next((Path(rel).parent for name, rel in workflow.stage_definitions(job)[0] if name == current['name']), None)
    return current, stage_dir


def stage_log_candidates(job, current, stage_dir, *, run_dir, console_log=None) -> list:
    """Every file that could hold the running stage's log, most specific first.

    A stage's recorded `log` is not proof of what is in it. Prepare records the run's console log against a stage
    that has not started yet, and `run()` replaces it with the stage's own `logs/<stage>.log` -- so a run prepared
    one way and executed another records a file that exists and carries none of GROMACS' output. Existence cannot
    choose between them; the callers below pick by what the file says.
    """
    attempt = None
    if job.get('resume_in_place') and job.get('resume_count'):
        try:
            attempt = int(job['resume_count']) or None
        except (TypeError, ValueError):
            attempt = None
    candidates = []
    if current.get('log'):
        recorded = resolve_stage_log(run_dir, recorded=current['log'])
        if recorded is not None:
            candidates.append(recorded)
    if stage_dir:
        encoded = resolve_stage_log(run_dir, name=stage_dir.name, resume_count=attempt)
        if encoded is not None:
            candidates.append(encoded)
    if not attempt and console_log is not None:
        # The recorded path first, then the location this run would have written. While
        # resuming, the console log is not a fallback: its tail belongs to the attempt
        # being resumed from, so an ETA read from it would report progress not yet made.
        candidates.append(Path(console_log))
    return candidates


def eta(job, stages, *, run_dir, console_log=None) -> dict:
    """GROMACS ETA parsed from the first log of the running stage that carries one.

    Same reason as `progress`: the recorded file exists on every stage and on a run prepared differently from how it
    was executed it is the console log, whose GROMACS block belongs to whichever stage last wrote there -- or to none.
    """
    current, stage_dir = running_stage(job, stages)
    if current is None:
        return {}
    for path in stage_log_candidates(job, current, stage_dir, run_dir=run_dir, console_log=console_log):
        found = _tail_eta(path)
        if found:
            return found
    return {}


def _tail_eta(path) -> dict:
    """`parse_gromacs_eta(tail(path))`, parsed once per (path, mtime, size) for a poll's unchanged log."""
    try:
        stat = path.stat()
    except OSError:
        return {}
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    return _bounded(ETA_CACHE, key, lambda: parse_gromacs_eta(tail(path)))


def stage_directory(run_dir, stage_dir):
    """The directory a stage's script ran in, in either spelling.

    An AA-to-CG run's stages sit under `runs/<id>/stages/`; a protein-detergent build's sit at the run root --
    `0_prepare`, `1_system`, `2_minimisation`, `3_nvt`, ... -- which is the same difference `analysis/runs/layout.py`
    resolves for the analysis readers. A reader that knows one spelling cannot find the other's mdp, so the length of
    the leg is unknown, `percent` stays `None`, and a stage whose log states every step shows an empty bar.
    """
    if stage_dir is None:
        return None
    path = Path(stage_dir)
    if path.is_absolute():
        return path
    # One resolver: `stages/` when the run has it, the run root for a legacy run. The stage plan names the directory
    # in the *current* adapter's spelling, while an old run on disk keeps the legacy one, so a numbered name that is
    # not there falls back to the same stage's legacy directory (and the other way, for the plan of a run whose
    # adapter spoke the old names). A directory that exists resolves as it is, which is the common case.
    root = layout.stage_root(run_dir)
    candidate = root / path
    if candidate.is_dir():
        return candidate
    stage = layout.stage_key(path.parts[0])
    if stage is not None:
        found = layout.stage_dir(run_dir, stage)
        if found is not None:
            return found.joinpath(*path.parts[1:])
    return candidate


def progress(job, stages, *, run_dir, console_log=None) -> dict:
    """How far the running stage has got: its legs and the step within the current one.

    `eta` answers "when will this leg finish"; this answers "how much of the stage is done", which is the question a
    three-leg script (`cg_simulation.sh`: min, eq, md) leaves unanswered for two thirds of its life. A reader a run
    type supplies through `Protocol.progress` owns the whole record: one that answers with independent `parts` (the
    osmotic series' concentrations) is returned as it is rather than replaced by the leg counter.
    """
    current, stage_dir = running_stage(job, stages)
    if current is None:
        return {}
    # `stage_dir` is the workflow's own relative path (`4_CG_sim`); the mdps the log names are relative to it, so the
    # reading needs the directory, not the relative name.
    # Stage scripts and the mdps their logs name live under `stages/` for an AA-to-CG run and at the run root for a
    # protein-detergent build; `stage_dir` is the workflow's own relative name, and both spellings are resolved here.
    directory = stage_directory(run_dir, stage_dir)
    # The file, not a tail: leg markers stand at the start of legs, which on a long production is megabytes from the end.
    # And the *content* chooses: a recorded console log exists on every stage and states no legs, so trusting the first
    # file that opens is what left this bar empty on a run whose own `logs/4_CG_sim.log` said 93%.
    name = current.get('name') or ''
    reader = getattr(protocol.adapter_for(protocol.run_type_of(job)), 'progress', None)
    for path in stage_log_candidates(job, current, stage_dir, run_dir=run_dir, console_log=console_log):
        reading = reader(run_dir, name, directory, path) if reader is not None else {}
        if not reading:
            reading = stage_progress.progress_from_file(name, directory, path)
        if reading:
            # The view owns the clock: the progress reader sees the log, not when the stage began.
            reading['started_at'] = current.get('started_at')
            return reading
    return {}


def gpu_name(manifest, job=None):
    """The mdrun device a run used, by the name the host reported for it, or None when it recorded none.

    Read from the manifest, not from the form that asked for it: a prepared run records every device the host
    had (`environment.devices`) and each stage records the index, name and UUID it ran on
    (`resource_usage.gpu`). A run prepared before this setting existed records no device and therefore shows
    no name; a run on a host that reported none records its index with an empty name, which is the honest
    answer rather than the driver's guess.
    """
    settings = manifest.get('settings')
    if not isinstance(settings, dict):
        settings = (job or {}).get('settings')
    index = settings.get('mdrun_gpu', 0) if isinstance(settings, dict) else 0
    try:
        choice = int(0 if index in (None, '') else index)
    except (TypeError, ValueError):
        return None
    environment = manifest.get('environment')
    for device in (environment.get('devices') if isinstance(environment, dict) else None) or []:
        if isinstance(device, dict) and device.get('index') == choice and device.get('name'):
            return device['name']
    for stage in reversed(manifest.get('stages') or []):
        usage = stage.get('resource_usage') if isinstance(stage, dict) else None
        device = usage.get('gpu') if isinstance(usage, dict) else None
        if isinstance(device, dict) and device.get('index') == choice and device.get('name'):
            return device['name']
    return None


def detail_revision(manifest, run_dir) -> str:
    """The summary row's digest of the merged manifest: the client's key for whether its detail is stale.

    Every summary poll re-serialised and hashed every manifest. The digest is a pure function of the manifest and the
    run type merged into it, so it is computed once per unchanged `manifest.json` and run type. A run whose manifest
    is not on disk (a record with no run directory, or a caller handing a view a manifest directly) is hashed as before
    and not cached: there is no file version to key the answer on.
    """
    path = Path(run_dir) / 'manifest.json'
    try:
        stat = path.stat()
    except OSError:
        return _manifest_digest(manifest)
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size, manifest.get('run_type'))
    return _bounded(DETAIL_CACHE, key, lambda: _manifest_digest(manifest))


def _manifest_digest(manifest) -> str:
    return hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()


def run_view(job, *, run_dir=None, manifest=None, ownership=None, busy=False, console_log=None, summary=False) -> dict:
    """One run as the browser sees it.

    ``run_dir`` is None when the record's id cannot address a directory: the view then
    reports the record as unrepairable instead of raising, which is the one thing a view
    can do that a request handler cannot.
    """
    result = {k: v for k, v in job.items()
              if k not in HIDDEN_FIELDS and (not summary or k in VISIBLE_FIELDS)}
    result['metadata_warnings'] = []
    supplied_manifest = manifest or {}
    # The record is the authority, but an older pdc record predates its own protein field while the manifest it wrote
    # always names the structure: without the fallback a run the protein index can find would be listed as protein-free.
    if not result.get('protein') and supplied_manifest.get('protein'):
        result['protein'] = supplied_manifest['protein']
    # The job record is the authority for a run whose manifest is partial or predates `run_type`; the stage helpers
    # resolve an adapter by this field, and a view must not report a readable run as one with no run type.
    manifest = {**supplied_manifest, 'run_type': supplied_manifest.get('run_type') or job.get('run_type')}
    # The segments are arithmetic over the settings the run recorded, so the list payload carries them: a row's bar
    # is drawn before the row is expanded. The groups are the detail's, and a summary request does not ask for them.
    if summary:
        result['stage_segments'] = stage_settings.segments(job, manifest)[0]
    else:
        result['stage_settings'] = stage_settings.payload(job, manifest)
        result['stage_segments'] = result['stage_settings']['segments']
    if run_dir is None or not usable_run_id(job):
        return result | {'status': 'failed', 'error': UNREPAIRABLE, 'can_cancel': False,
                         'can_delete': False, 'can_retry': False, 'stages': [],
                         'can_continue': False, 'continue_stage': None,
                         'workflow_stages': plan_names(job),
                         'elapsed_seconds': None, 'analyses': [], 'consistency': None}
    run_dir = Path(run_dir)
    result.update(ownership or {})
    result['gpu_name'] = gpu_name(manifest, job)
    result['run_bytes'] = layout.run_bytes(run_dir)
    result['ns_per_day'] = performance_ns_per_day(run_dir)
    result['analyses'] = analysis_view(job, summary)
    result['consistency'] = consistency_summary(job)
    if result.get('execution_kind') == 'screening-stub':
        # A stub must not be read as a completed simulation anywhere it is displayed.
        result['execution_note'] = 'screening stub — no MD executed'
    stages, workflow_stages = stage_view(job, manifest)
    result['stages'] = stages
    result['workflow_stages'] = workflow_stages
    result['workflow_skips'] = features.planned_skips(job, manifest)
    # Restart from stage re-enters a prepared stage tree; a run whose prepare stopped before creating `stages/`
    # has no stage to restart, so do not offer a control that the executor would refuse.
    result['resume_stages'] = (workflow.resumable_stages(run_dir, metadata=manifest)
                              if (run_dir / 'stages').is_dir()
                              and job.get('status') in ('failed','cancelled','completed') else [])
    # Resume continues the stopped stage from its own checkpoint; Restart from stage is the picker above. Both are
    # read from the run's own record, so a run that declared nothing to continue from offers no button rather than
    # one that would fail when pressed.
    continued = (workflow.continue_plan(run_dir, metadata=manifest)
                 if job.get('status') in ('failed','cancelled') else None)
    result['can_continue'] = bool(continued)
    result['continue_stage'] = continued['name'] if continued else None
    if busy:
        result['resume_stages'] = []
        result['can_continue'] = False
        result['metadata_warnings'].append(
            'An external worker still holds this run; reuse is blocked until it exits, and Delete is queued until then')
    pending_delete = job.get('pending_delete')
    if isinstance(pending_delete, dict):
        if pending_delete.get('error'):
            result['metadata_warnings'].append(f"Queued deletion failed: {pending_delete['error']}")
        else:
            result['can_delete'] = False
            result['metadata_warnings'].append('Deletion is queued; the run is removed once its detached worker exits')
    if (run_dir / 'manifest.json').is_file() and not supplied_manifest:
        result['metadata_warnings'].append('Manifest is unreadable; inspect the original artifact')
    seconds, warnings = elapsed(job)
    result['elapsed_seconds'] = seconds
    result['metadata_warnings'].extend(warnings)
    result.update(eta(job, stages, run_dir=run_dir, console_log=console_log))
    result['progress'] = progress(job, stages, run_dir=run_dir, console_log=console_log)
    # While a stage runs, prefer the measured rate: the log's own Performance line belongs to the previous leg.
    live = live_ns_per_day(result['progress']) if job.get('status') == 'running' else None
    if live is not None:
        result['ns_per_day'] = live
    with_running_progress(result['analyses'], run_dir)
    if summary:
        # A skipped stage's reason travels with the summary: it is the stage's own sentence about work it did not do,
        # and a run that completes without a score is exactly where a reader needs it. A failed stage's error is already
        # at run level, so the whitelist stays the whitelist.
        result['stages'] = [{k: v for k, v in stage.items() if k in STAGE_SUMMARY_FIELDS}
                            | ({'error': stage['error']} if stage.get('status') == 'skipped' and stage.get('error') else {})
                            for stage in stages]
        result['detail_revision'] = detail_revision(manifest, run_dir)
    return result
