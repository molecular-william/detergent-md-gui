"""The fit job store: job records, logs, cancellation and the cancellable subprocess runner.

`fitting.py` queues and runs jobs; this module owns their files under `parameterizations/jobs/` and
the command runner a running job can be cancelled through. Public names are re-exported by
`fitting.py` so existing callers keep the same door.
"""
from __future__ import annotations

import json
import re
import subprocess
import threading
import time
from pathlib import Path

from ... import files, run_names
from . import parameterization as parameterizations

#: The steps a job passes through, in order, as the panel's progress box names them.
STEPS = ('mapped frames', 'fit', 'checks', 'save')

#: The steps of a reference measurement: the same mapper, then only the AA reference's histograms, then the save.
#: It does not run the fit checks because it changes no term; it records the mapped frames and histograms beside
#: the revision's unchanged terms so a CG run can be scored against the chosen AA run.
MEASURE_STEPS = ('mapped frames', 'measure reference', 'save')

STATUSES = ('queued', 'running', 'completed', 'failed', 'cancelled')

#: A fit reads a trajectory and histograms it; it does not simulate. Minutes, not hours, and a job
#: that never returns is worse than one that fails. `ff_inter` on a ten-nanosecond reference is the
#: slow one, and BARTENDER is slower still when a linkage goes in as an improper.
DEFAULT_TIMEOUT = 3600

#: The panel renders the last 4,000 characters; the file is cut back after every command so a chatty tool
#: cannot grow a job's log without bound.
LOG_LIMIT = 64_000

_JOB = re.compile(r'[a-f0-9]{16}')

#: The live jobs of *this process*: the cancellation flag and the process to end. A running job also
#: reads its own record's status, so a cancellation from another process still stops it at the next
#: poll; this is only the part that can be reached immediately.
_ACTIVE: dict[str, dict] = {}
_LOCK = threading.RLock()


class Cancelled(RuntimeError):
    """Raised inside a job whose cancellation was asked for: it stops, and its record says so."""


def jobs_root() -> Path:
    return parameterizations.storage_root() / 'jobs'


def _validate(job_id) -> str:
    if not isinstance(job_id, str) or not _JOB.fullmatch(job_id):
        raise ValueError('Invalid fit job ID')
    return job_id


def _job_path(job_id) -> Path:
    return jobs_root() / f'{_validate(job_id)}.json'


def log_path(job_id) -> Path:
    return jobs_root() / f'{_validate(job_id)}.log'


def job(job_id) -> dict:
    path = _job_path(job_id)
    if not path.is_file():
        raise KeyError(f'Unknown fit job: {job_id}')
    return json.loads(path.read_text())


def _update(job_id, **fields) -> dict:
    """Read, change and write a job's record under one lock.

    The status is read back before every step and every poll, so a cancellation that lands while a
    tool runs is seen rather than overwritten by the next write of a record that predates it.
    """
    with _LOCK:
        record = job(job_id)
        record.update(fields)
        files.atomic_json(_job_path(job_id), record)
        return record


def jobs(mapping=None, *, content_hash=None, mapping_hash=None, name=None, job_id=None, limit=None) -> list:
    """Every fit job known, newest first, optionally only one mapping's.

    The panel's own list. It is deliberately not the run store: nothing here will ever be simulated,
    so a line in Runs would be a run-shaped claim about minutes of CPU that produced a document.

    A caller may hold hashes instead of a mapping, and the two hashes answer the two questions the
    revision store's `matches` asks: `content_hash` is compatibility (a rename keeps its jobs),
    `mapping_hash` is provenance (the candidate a job was queued for -- all a caller can know before
    the job has saved a record). A job belongs to the model when either hash it carries is one of
    those asked about, so this is the one place that decides "which jobs are this mapping's". The
    newest are kept first and `limit` is applied *after* the filter, so a limit can never hide a
    model's own job behind another model's newer one.

    `job_id` answers the panel's other question -- "what is *my* job doing" -- by the one key it already
    holds. A poll that asks by the mapping's hash is right only while the job's own hash agrees with it,
    and a disagreement (an identity that moved, two copies of one mapping) left the box showing the
    record it queued forever, with no answer saying why.

    `name` is the store's own address for a model: a job is stamped with the record name it was queued
    for, so the store's deletion finds a job even when the mapping's content has since changed.

    A `job_id` request is answered from that one record's file: the panel polls it every few seconds while
    a fit runs, and the unkeyed listing is the only caller that needs every job. An id no job carries (or an
    id that is not a job id at all) is the empty list, never the whole directory.
    """
    if job_id:
        try:
            record = job(job_id)
        except (KeyError, OSError, ValueError):
            record = None
        records = [record] if isinstance(record, dict) else []
    else:
        records = []
        root = jobs_root()
        if root.is_dir():
            for path in sorted(root.glob('*.json')):
                try:
                    record = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue
                if not isinstance(record, dict) or not isinstance(record.get('id'), str):
                    continue
                records.append(record)
    if mapping is not None:
        # A mapping speaks for compatibility alone: `changed` bead assignments are their own model,
        # while a rename is the same one (D5's own reading, and the reason a revision is keyed by it).
        content_hash = parameterizations.content_identity(mapping)
    if job_id:
        records = [record for record in records if record.get('id') == job_id]
    folded = name.casefold() if isinstance(name, str) and name else None
    if content_hash or mapping_hash or folded:
        records = [record for record in records
                   if (content_hash and record.get('mapping_content_hash') == content_hash)
                   or (mapping_hash and record.get('mapping_hash') == mapping_hash)
                   or (folded and isinstance(record.get('parameterization_name'), str)
                       and record['parameterization_name'].casefold() == folded)]
    records.sort(key=lambda record: record.get('created_at') or '', reverse=True)
    return records[:limit] if limit else records


def work_dir(mapping, reference_run_id=None) -> Path:
    """The working directory of one (mapping, AA reference) pair: `work/<slug>--<AA run id>`.

    The reference is part of the key because the frames are its own: the same mapping against a
    different AA reference is a different fit and must not read the other one's trajectory. The slug is
    the record name and cannot contain `--`, so the separator is unambiguous even when the run id
    contains a dash.
    """
    if reference_run_id is not None:
        run_names.validate(reference_run_id, what='AA reference run ID')
    reference = reference_run_id or 'no-reference'
    return parameterizations.work_root() / f'{parameterizations.address(mapping)}--{reference}'


def cancel(job_id) -> dict:
    """Ask a job to stop, and end the process it is in if it is in one.

    Cancellation is asked for rather than imposed: the job notices between steps, and a tool that is
    mid-call is terminated rather than left to finish a fit nobody will read.
    """
    record = job(job_id)
    if record['status'] in ('completed', 'failed', 'cancelled'):
        return record
    with _LOCK:
        active = _ACTIVE.get(_validate(job_id))
        if active:
            active['cancelled'].set()
            process = active.get('process')
            if process is not None and process.poll() is None:
                process.terminate()
    return _update(job_id, status='cancelled', cancelled_at=files.now_iso(), ended_at=files.now_iso(),
                   progress={**record.get('progress', {}), 'detail': 'cancelled'})


# --- reading and writing a job's own progress --------------------------------------------------------


def _tail(path, limit=2000) -> str:
    try:
        return Path(path).read_text()[-limit:]
    except OSError:
        return ''


def _trim_log(path, limit=LOG_LIMIT) -> None:
    """Keep only the tail of a job's log, after a command has finished writing it."""
    try:
        if path.stat().st_size <= limit:
            return
        path.write_text(path.read_text(errors='replace')[-limit:])
    except OSError:
        pass


def _is_cancelled(job_id) -> bool:
    with _LOCK:
        active = _ACTIVE.get(_validate(job_id))
        if active and active['cancelled'].is_set():
            return True
    try:
        return job(job_id).get('status') == 'cancelled'
    except (OSError, ValueError, KeyError):
        return False


def _check_cancel(job_id) -> None:
    if _is_cancelled(job_id):
        raise Cancelled('cancelled')


def _step(job_id, step, detail='') -> dict:
    """Enter a step: the record names the work in progress, so the panel's box can show it."""
    _check_cancel(job_id)
    record = job(job_id)
    done = record.get('completed_steps') or []
    total = len(record.get('steps') or STEPS)
    return _update(job_id, status='running', started_at=record.get('started_at') or files.now_iso(),
                   step=step, progress={'done': len(done), 'total': total, 'detail': detail or step},
                   log_tail=_tail(record.get('log')))


def _finished(job_id, step, detail='') -> dict:
    record = job(job_id)
    done = list(record.get('completed_steps') or [])
    if step not in done:
        done.append(step)
    return _update(job_id, completed_steps=done, step=None,
                   progress={'done': len(done), 'total': len(STEPS), 'detail': detail or step})


def _fail(job_id, message) -> dict:
    record = job(job_id)
    if record.get('status') == 'cancelled':
        return record
    return _update(job_id, status='failed', error=message, ended_at=files.now_iso(),
                   progress={**record.get('progress', {}), 'detail': 'failed'},
                   log_tail=_tail(record.get('log'), 4000))


# --- running one command, cancellably ---------------------------------------------------------------


def run_command(command, cwd, *, env=None, timeout=None, job_id=None, log=None):
    """Run one tool with a handle on it, so a cancellation can reach it.

    `subprocess.run`, which `bartender_fit._run` uses, cannot be interrupted: the only handle on the
    child is the call that is already blocked. A job the panel can cancel needs the handle, so this
    uses `Popen` and polls -- and sets `stdin=DEVNULL` for the reason that module documents, which is
    that an unattended subprocess has to get past a prompt with nothing to answer it.

    The child's stdout and stderr go to the job's log. A non-zero exit is raised with the first line
    that says what went wrong, not just the status: the panel shows the log, and "exited 2" alone is
    not a report.
    """
    timeout = timeout or DEFAULT_TIMEOUT
    log_path = Path(log) if log else None
    start = log_path.stat().st_size if log_path is not None and log_path.is_file() else 0
    target = log_path.open('a') if log_path is not None else None
    try:
        process = subprocess.Popen(command, cwd=cwd, env=_environment(env), stdin=subprocess.DEVNULL,
                                   stdout=target or subprocess.DEVNULL, stderr=subprocess.STDOUT, text=True)
    finally:
        if target is not None:
            target.close()
    if job_id:
        with _LOCK:
            active = _ACTIVE.get(job_id)
            if active is not None:
                active['process'] = process
    deadline = time.monotonic() + timeout
    failure = None
    try:
        while process.poll() is None:
            if job_id and _is_cancelled(job_id):
                _end(process)
                raise Cancelled('cancelled')
            if time.monotonic() > deadline:
                _end(process)
                raise TimeoutError(f'{command[0]} did not return within {timeout:g} s')
            time.sleep(0.2)
    finally:
        if job_id:
            with _LOCK:
                active = _ACTIVE.get(job_id)
                if active is not None:
                    active['process'] = None
        # Computed before the trim, so `start` still indexes the bytes the tool wrote.
        if process.returncode not in (None, 0):
            from ...execution.environment import failure_detail
            output = ''
            if log_path is not None:
                try:
                    output = log_path.read_bytes()[start:].decode('utf-8', 'replace')
                except OSError:
                    pass
            failure = (f'{Path(str(command[0])).name} '
                       f'{failure_detail(subprocess.CompletedProcess(command, process.returncode, output, ""))}')
        if log_path is not None:
            _trim_log(log_path)
    if failure is not None:
        raise RuntimeError(failure)
    return process


def _end(process):
    process.terminate()
    try:
        process.wait(timeout=30)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=30)


def _environment(extra=None):
    from ...execution.environment import environment
    values = dict(environment())
    values.update({key: str(value) for key, value in (extra or {}).items() if value is not None})
    return values
