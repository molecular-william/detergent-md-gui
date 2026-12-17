"""The fit job: a mapping and a linked AA reference become a revision, with no MD anywhere.

D2 of `docs/design/2026-10-16-parameterization-and-new-run.md`: producing a parameterization is a
job of the CG Bond Interactions panel and not a run. Its inputs are `(mapping, AA reference, engine,
options)`; its outputs are the terms, the diagnostics, the fit's provenance and the checks; it runs
with a status and can be cancelled; and it is listed in the panel rather than in Runs, because it
makes no MD and a run is a thing that does.

It lives under `models/bonded/` because its only durable output *is* a revision of a mapping
(`parameterization.save`). The execution layer is reached lazily, inside the functions that need a
tool, for the same reason `analysis.runs.bartender_fit` reaches it that way: models -> execution is
not a direction this tree takes at import time.

What a job works in is a *pair*, not a job: `work/<mapping slug>--<AA run id>/` holds the mapped
frames, the engine's output and the checks, and a second fit of the same mapping against the same
reference reuses the frames. That is what "building the mapped trajectory if the AA reference has
none" means -- minutes of CPU, no MD, and paid once per pair rather than once per fit. A directory
built before names were addresses is `<content hash>-<AA run id>/` and is still reused, so a re-fit
does not rebuild a trajectory that is already there.

Three engines, each saying which ensemble it saw (D3):

  fast-forward        `ff_inter` on the mapped AA trajectory, through the same stage script a run
                      runs, with the `-constraints` threshold recorded because it decides whether a
                      fitted pair becomes a constraint or a spring.
  bartender           `-refit -owntraj` through `analysis.runs.bartender_fit`, never its own GFN
                      sampling; its bare term sections are merged back into a topology by
                      `bartender_fit.model_topology`.

Both read an ensemble, so both need a reference: the reference-free engine that read the mapping alone was removed
(2026-10-20) with its panel button, since a revision nobody fitted is not what this panel is for. `bonded.generation`
stays -- `detergent_cg` and `POST /api/bonded-states/automatic` build bonded states with it.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path

from ... import files, paths, run_names
from ..molecules import draft as draft_model
from . import parameterization as parameterizations
from . import selection as fit_selection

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


# --- resolving the reference, starting, cancelling and reading a job ---------------------------------


def resolve_reference(aa_reference, *, runs_root=None) -> dict:
    """A named AA-only run, resolved: what a fit may measure against.

    D4: the reference is linked, not implied, and a model whose reference is gone must say so rather
    than silently fitting against nothing -- so an unresolvable one raises here rather than as a job
    that fails four minutes later.

    `aa_reference` is the run's name, or the block a revision/record carries: its `edition` (or, for a record
    written before editions, its `reference_sha256`) is handed to `references.resolve` as the pin, so a reference
    that changed under a queued fit is refused without re-reading its trajectory. The digest stays in the record as
    evidence, exactly as it did.
    """
    from ...analysis.runs import references as aa_references

    record = aa_reference if isinstance(aa_reference, dict) else {}
    run_id = aa_reference if isinstance(aa_reference, str) else record.get('run_id')
    pin = (record.get('reference_edition') if record.get('reference_edition') is not None
           else record.get('edition') if record.get('edition') is not None
           else record.get('reference_sha256'))
    root = Path(runs_root) if runs_root is not None else paths.current().runs
    directory, data = aa_references.resolve(root, run_id, pin)
    reference_file = Path(directory) / 'reference.json'
    settings = data.get('settings') or {}
    digest = files.sha256(reference_file)
    edition = data.get('edition')
    return {
        'run_id': run_id,
        'directory': str(directory),
        'reference_sha256': digest,
        'edition': edition,
        'molecule': data.get('molecule'),
        'record': {
            'reference_sha256': digest,
            'edition': edition,
            'frames': (data.get('frames') or {}).get('count'),
            'aa_reference': {
                'run_id': run_id,
                # The store names the pin: a revision records the edition it resolved, never the digest.
                'reference_edition': edition,
                'molecule_identity': data.get('molecule_identity'),
                'temperature_k': settings.get('temperature_k'),
                'production_ns': (settings.get('aa_production_ps') or 0) / 1000.0 or None,
            },
        },
    }


def start(mapping, *, engine, aa_reference=None, options=None, reference=None, molecule_root=None,
          runs_root=None, timeout=None, background=True, runner=None, overwrite=False,
          base_revision=None, selection=None) -> dict:
    """Queue a fit and return its record.

    `reference` is a reference the caller has already resolved (`resolve_reference`, or the
    coordinator's own resolution) and `aa_reference` names one for this function to resolve itself;
    either way what is recorded is the run id, its reference's `edition` when it has one, and the hash
    of its `reference.json` as evidence, because a fit is only readable beside the ensemble it came from.

    `background=False` runs the job inside this call, which is what a test and a CLI want. The
    default hands it to a thread the panel polls and can cancel.

    `runner` is the command runner a job executes its tools through. It is a parameter rather than a
    patched module global so that a test stands in for an engine without touching anything else.

    `overwrite` is the caller's explicit answer when the mapping's name already holds another model's
    record: the fit replaces it instead of the two models' revisions being mixed. Without it the name
    collision is refused here, before any minutes are spent, rather than at the save that would have to
    choose.

    `base_revision` and `selection` travel together. With them the fit starts from the stored revision's topology
    and fits only the selected bonds, angles and dihedrals (Fast-Forward may also select constraints; BARTENDER
    keeps them fixed); with neither it keeps the historical fresh-seed, all-terms path. The base revision is
    resolved and its digest pinned here so execute can refuse a record that moved after queueing.
    """
    if engine not in parameterizations.ENGINES:
        raise ValueError(f'Unknown fitting engine: {engine!r}')
    if (base_revision is None) != (selection is None):
        raise ValueError('base_revision and selection must be given together')
    existing = parameterizations.conflict(mapping)
    if existing and not overwrite:
        raise parameterizations.NameConflict(existing)
    loaded = draft_model.load(mapping, molecule_root=molecule_root)
    base_item = None
    normalised_selection = None
    if base_revision is not None:
        if isinstance(base_revision, bool) or not isinstance(base_revision, int) or base_revision < 1:
            raise ValueError('base_revision must be a positive integer revision number')
        try:
            base_item = parameterizations.get(mapping, base_revision)
        except KeyError as exc:
            message = exc.args[0] if exc.args and isinstance(exc.args[0], str) else str(exc)
            raise ValueError(f'Base revision {base_revision} is not available: {message}') from exc
        topology = base_item.get('topology')
        if not isinstance(topology, str):
            raise ValueError(f'Base revision {base_revision} carries no topology')
        normalised_selection = fit_selection.normalise_selection(
            topology, selection, allow_constraints=engine == 'fast-forward')
    resolved = reference if reference is not None else (
        resolve_reference(aa_reference, runs_root=runs_root) if aa_reference else None)
    if resolved is None:
        raise ValueError('This engine fits to an ensemble; link an AA reference')
    run_id = (resolved or {}).get('run_id')
    job_id = uuid.uuid4().hex[:16]
    record = {
        'id': job_id,
        'status': 'queued',
        'mapping_name': mapping.get('name') or mapping.get('file') or 'mapping',
        'parameterization_name': parameterizations.address(mapping),
        'overwrite': bool(overwrite),
        'molecule_id': mapping.get('molecule_id'),
        **parameterizations.identities(mapping),
        'engine': engine,
        'options': parameterizations.normalise_options(mapping, options),
        'aa_reference': (resolved or {}).get('record', {}).get('aa_reference'),
        'reference_run_id': run_id,
        'reference_sha256': (resolved or {}).get('reference_sha256'),
        'molecule_root': str(molecule_root) if molecule_root is not None else None,
        'timeout': timeout or DEFAULT_TIMEOUT,
        'steps': list(STEPS),
        'step': None,
        'completed_steps': [],
        'progress': {'done': 0, 'total': len(STEPS), 'detail': 'queued'},
        'work': str(work_dir(mapping, run_id)),
        'log': str(log_path(job_id)),
        'created_at': files.now_iso(),
        'started_at': None,
        'ended_at': None,
        'error': None,
        'revision': None,
        'cancelled_at': None,
        'scientifically_validated': False,
        'base_revision': base_revision,
        'base_revision_sha256': parameterizations.revision_sha256(base_item) if base_item is not None else None,
        'selection': normalised_selection,
    }
    files.atomic_json(_job_path(job_id), record)
    log_path(job_id).parent.mkdir(parents=True, exist_ok=True)
    log_path(job_id).write_text('')
    if not background:
        return execute(job_id, mapping=mapping, loaded=loaded, reference=resolved, runner=runner)
    with _LOCK:
        _ACTIVE[job_id] = {'cancelled': threading.Event(), 'process': None}
    # Where the workspace is, captured here and re-selected in the thread. `paths.current()` reads a
    # Flask app context first and a context variable second, and a context variable does not cross a
    # thread boundary: without this the job would resolve its records and its work directory against
    # the *default* workspace while the panel it was queued from reads its own.
    selected = paths.current()
    threading.Thread(target=_guarded, args=(job_id, loaded, resolved, mapping, runner, selected),
                     name=f'bonded-fit-{job_id}', daemon=True).start()
    return job(job_id)


def _measurement_base(mapping, base_revision):
    """The stored revision whose terms a reference measurement keeps, checked before anything is queued.

    A fitted revision is refused: attaching a different AA reference to its fitted terms would claim they were
    fitted against that ensemble. A revision that already records an AA reference is refused too, unless it was
    itself produced by a measurement (its terms were never fitted), so measuring the same unfitted terms against
    another chosen AA run remains possible.
    """
    if isinstance(base_revision, bool) or not isinstance(base_revision, int) or base_revision < 1:
        raise ValueError('base_revision must be a positive integer revision number')
    try:
        item = parameterizations.get(mapping, base_revision)
    except (KeyError, ValueError) as exc:
        raise ValueError(f'Base revision {base_revision} is not available: {exc}') from exc
    if item.get('engine') in parameterizations.ENGINES:
        raise ValueError('A fitted revision cannot take a new AA reference without refitting; '
                         'measure a revision whose terms were never fitted')
    if (item.get('aa_reference') or {}).get('run_id') and not item.get('reference_measurement'):
        raise ValueError('This revision already records an AA reference; measure a revision that has none')
    if not isinstance(item.get('topology'), str):
        raise ValueError(f'Base revision {base_revision} carries no topology')
    return item


def start_reference(mapping, *, base_revision, aa_reference=None, reference=None, molecule_root=None,
                    timeout=None, background=True, runner=None) -> dict:
    """Queue the measurement of an AA reference against an unfitted revision's unchanged terms.

    This is the missing half of the automatic builder: the builder writes terms without an AA trajectory, so a CG
    run that consumes them has no reference to map or assess against. The measurement resolves the chosen AA run,
    maps its frames, writes the reference histograms beside the revision through `parameterization.save_reference`,
    and records the AA reference; no term is fitted and no MD is run.
    """
    base_item = _measurement_base(mapping, base_revision)
    resolved = reference if reference is not None else (
        resolve_reference(aa_reference) if aa_reference else None)
    if resolved is None:
        raise ValueError('Choose an AA reference to measure')
    loaded = draft_model.load(mapping, molecule_root=molecule_root)
    run_id = (resolved or {}).get('run_id')
    job_id = uuid.uuid4().hex[:16]
    record = {
        'id': job_id,
        'operation': 'reference-measurement',
        'status': 'queued',
        'mapping_name': mapping.get('name') or mapping.get('file') or 'mapping',
        'parameterization_name': parameterizations.address(mapping),
        'molecule_id': mapping.get('molecule_id'),
        **parameterizations.identities(mapping),
        'engine': base_item.get('engine'),
        'options': base_item.get('options') or parameterizations.normalise_options(mapping),
        'aa_reference': (resolved or {}).get('record', {}).get('aa_reference'),
        'reference_run_id': run_id,
        'reference_sha256': (resolved or {}).get('reference_sha256'),
        'molecule_root': str(molecule_root) if molecule_root is not None else None,
        'timeout': timeout or DEFAULT_TIMEOUT,
        'steps': list(MEASURE_STEPS),
        'step': None,
        'completed_steps': [],
        'progress': {'done': 0, 'total': len(MEASURE_STEPS), 'detail': 'queued'},
        'work': str(work_dir(mapping, run_id)),
        'log': str(log_path(job_id)),
        'created_at': files.now_iso(),
        'started_at': None,
        'ended_at': None,
        'error': None,
        'revision': None,
        'cancelled_at': None,
        'scientifically_validated': False,
        'base_revision': base_revision,
        'base_revision_sha256': parameterizations.revision_sha256(base_item),
    }
    files.atomic_json(_job_path(job_id), record)
    log_path(job_id).parent.mkdir(parents=True, exist_ok=True)
    log_path(job_id).write_text('')
    if not background:
        return execute_reference(job_id, mapping=mapping, loaded=loaded, reference=resolved, runner=runner)
    with _LOCK:
        _ACTIVE[job_id] = {'cancelled': threading.Event(), 'process': None}
    selected = paths.current()
    threading.Thread(target=_guarded_reference, args=(job_id, loaded, resolved, mapping, runner, selected),
                     name=f'bonded-reference-{job_id}', daemon=True).start()
    return job(job_id)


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


def _guarded(job_id, loaded, reference, mapping, runner, selected):
    # The whole body, including the failure it writes, runs under the workspace the job was queued
    # from: recording a failure in the wrong workspace would leave the panel reading a job that never
    # finished and an orphan record where nobody looks.
    with paths.use(selected):
        try:
            execute(job_id, mapping=mapping, loaded=loaded, reference=reference, runner=runner)
        except Cancelled:
            pass
        except Exception as exc:                              # noqa: BLE001 - the job's own failure
            _fail(job_id, f'{type(exc).__name__}: {exc}')
        finally:
            with _LOCK:
                _ACTIVE.pop(job_id, None)


# --- running one command, cancellably ---------------------------------------------------------------


def _guarded_reference(job_id, loaded, reference, mapping, runner, selected):
    """`_guarded` for a reference measurement, under the workspace the job was queued from."""
    with paths.use(selected):
        try:
            execute_reference(job_id, mapping=mapping, loaded=loaded, reference=reference, runner=runner)
        except Cancelled:
            pass
        except Exception as exc:                              # noqa: BLE001 - the job's own failure
            _fail(job_id, f'{type(exc).__name__}: {exc}')
        finally:
            with _LOCK:
                _ACTIVE.pop(job_id, None)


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


# --- what a job does, in the order it does it --------------------------------------------------------


def execute(job_id, *, mapping, loaded=None, reference=None, runner=None, timeout=None) -> dict:
    """Run one queued job to a stored revision, synchronously.

    The body is reachable on its own -- from a CLI, from a test, from this module's own thread --
    because the queueing is the only part a thread is needed for. `runner` is the seam a test uses to
    stand in for a tool: the job's own guards decide whether an engine produced what it promised, so
    a runner that writes the artefact the guard looks for is a whole engine as far as this is
    concerned.
    """
    record = job(job_id)
    _check_cancel(job_id)
    runner = runner or run_command
    timeout = timeout or record.get('timeout') or DEFAULT_TIMEOUT
    loaded = loaded if loaded is not None else draft_model.load(mapping, molecule_root=record.get('molecule_root'))
    reference = reference if reference is not None else _stored_reference(record)
    base_item = _verified_base_revision(mapping, record)
    engine, options = record['engine'], record['options']
    log = record.get('log')

    def call(command, cwd, env=None, limit=None):
        return runner(command, cwd, env=env, timeout=limit or timeout, job_id=job_id, log=log)

    # For its effect, not its return: `_frames` writes the mapped frames beside the revision, and the record of what
    # it wrote is already in `record`.
    _frames(job_id, loaded, reference, engine, record, call, base_item=base_item)
    _check_cancel(job_id)

    _step(job_id, 'fit', f'{engine} reads the mapped frames')
    produced = _fit(engine, loaded, reference, record, options, call, timeout)
    _finished(job_id, 'fit', f'{engine} wrote {len(produced["terms"])} terms')

    _step(job_id, 'checks', 'dihedral-fit and bonded-cross-check')
    checks = _checks(engine, record, options)
    _finished(job_id, 'checks', ', '.join(f'{name}: {_word(report)}' for name, report in checks.items()))

    _check_cancel(job_id)
    _step(job_id, 'save', 'storing the revision')
    extra = produced['extra']
    payload = {
        'engine': engine,
        'options': options,
        'ensemble': produced['ensemble'],
        'aa_reference': (reference or {}).get('record', {}).get('aa_reference'),
        'temperature_source': extra.get('temperature_source'),
        'engine_command': extra.get('engine_command'),
        'engine_terms': produced['terms'],
        'engine_default_source': extra.get('engine_default_source'),
        'refinement': produced.get('refinement'),
        'diagnostics': extra.get('diagnostics'),
        'topology': produced['topology'],
        'terms': parameterizations.term_counts({'topology': produced['topology']}),
        'checks': checks,
        'notes': extra.get('notes') or [],
    }
    if record.get('base_revision') is not None:
        payload['base_revision'] = record['base_revision']
        payload['selection'] = record.get('selection')
    revision = parameterizations.save(mapping, payload, expected_revision=record.get('expected_revision'),
                                      work=record.get('work'), overwrite=bool(record.get('overwrite')))
    _finished(job_id, 'save', f'revision {revision["revision"]}')
    return _update(job_id, status='completed', ended_at=files.now_iso(), error=None,
                   revision=revision['revision'],
                   revision_sha256=parameterizations.revision_sha256(revision),
                   progress={'done': len(STEPS), 'total': len(STEPS), 'detail': f'revision {revision["revision"]}'},
                   log_tail=_tail(log))


def execute_reference(job_id, *, mapping, loaded=None, reference=None, runner=None, timeout=None) -> dict:
    """Run one queued reference measurement to a revision whose terms are unchanged.

    The mapper builds the same `2_mapping/mapped.xtc` a fit builds for the pair. `ff_inter` then measures the AA
    reference's histograms over the base revision's topology through the same fit script; the fitted topology it
    writes is discarded, and only `*_distr.dat` plus the mapped frames are copied beside the new revision.
    """
    record = job(job_id)
    _check_cancel(job_id)
    runner = runner or run_command
    timeout = timeout or record.get('timeout') or DEFAULT_TIMEOUT
    loaded = loaded if loaded is not None else draft_model.load(mapping, molecule_root=record.get('molecule_root'))
    reference = reference if reference is not None else _stored_reference(record)
    base_item = _verified_base_revision(mapping, record)
    if base_item.get('engine') in parameterizations.ENGINES:
        raise ValueError('A fitted revision cannot take a new AA reference without refitting')
    options = record.get('options') or parameterizations.normalise_options(mapping)
    log = record.get('log')

    def call(command, cwd, env=None, limit=None):
        return runner(command, cwd, env=env, timeout=limit or timeout, job_id=job_id, log=log)

    _frames(job_id, loaded, reference, 'fast-forward', record, call, base_item=base_item)
    _check_cancel(job_id)
    work = Path(record['work'])
    stage = work / '3_initial_CG'
    names = _names_for(loaded, record.get('molecule_root'))
    # Fast-Forward groups interactions by trailing comments and, without any, measures only the pairwise family.
    # The automatic initial topology has no comments, so annotate the staged copy; the revision keeps the base
    # topology exactly as stored, and a CG run annotates the same topology the same way for its assessment.
    seed = stage / names.initial_itp
    seed.write_text(parameterizations.annotated_topology(seed.read_text()))
    for stale in stage.glob('*_distr.dat'):
        stale.unlink()
    _step(job_id, 'measure reference',
          'ff_inter measures the AA reference distributions; the base terms are kept')
    produced = _fast_forward(loaded, names, record, options, call, timeout)
    found = sorted(stage.glob('*_distr.dat'))
    if not found:
        raise RuntimeError('ff_inter did not write any AA reference histograms')
    bonded = any(row.get('kind') in ('bonds', 'angles', 'dihedrals')
                 for row in parameterizations.parse_interactions(base_item['topology']))
    interaction = [path for path in found if not parameterizations.PAIR_DISTRIBUTION.match(path.name)]
    if bonded and not interaction:
        raise RuntimeError('ff_inter wrote pairwise distances but no bond, angle or dihedral histograms for a '
                           'topology that declares bonded terms; the assessment would fail on nonfinite scores')
    _finished(job_id, 'measure reference',
              f'measured {len(found)} reference histogram(s) without changing the terms')
    _check_cancel(job_id)
    _step(job_id, 'save', 'storing the reference-measured revision')
    run_id = (reference or {}).get('run_id')
    aa_reference = (reference or {}).get('record', {}).get('aa_reference')
    notes = list(base_item.get('notes') or [])
    notes.append(f'AA reference {run_id} was measured for comparison against revision {base_item["revision"]}: '
                 'the mapped frames and reference histograms are recorded and the terms are unchanged; '
                 'no term was fitted.')
    payload = {key: base_item.get(key) for key in (
        'engine', 'engine_default_source', 'options', 'engine_terms', 'builder_version', 'edited_terms',
        'temperature_source', 'engine_command', 'refinement', 'diagnostics', 'transcription') if base_item.get(key) is not None}
    frames = _frames_built(work)
    payload.update({
        'topology': base_item['topology'],
        'terms': parameterizations.term_counts({'topology': base_item['topology']}),
        'checks': {},
        'aa_reference': aa_reference,
        'ensemble': {'frames': frames, 'trajectory': '2_mapping/mapped.xtc',
                     'source': f'the mapped AA frames of {run_id}, built for comparison; the terms are unchanged'},
        'base_revision': record.get('base_revision'),
        'notes': notes,
        'reference_measurement': {
            'command': produced.get('extra', {}).get('engine_command'),
            'run_id': run_id,
            'edition': (aa_reference or {}).get('reference_edition'),
            'frames': frames,
            'histograms': len(found),
        },
    })
    revision = parameterizations.save_reference(mapping, payload, work=record.get('work'))
    _finished(job_id, 'save', f'revision {revision["revision"]}')
    return _update(job_id, status='completed', ended_at=files.now_iso(), error=None,
                   revision=revision['revision'],
                   revision_sha256=parameterizations.revision_sha256(revision),
                   progress={'done': len(MEASURE_STEPS), 'total': len(MEASURE_STEPS),
                             'detail': f'revision {revision["revision"]}'},
                   log_tail=_tail(log))


def _stored_reference(record):
    """The reference a job started in another process recorded, as far as it can be re-resolved.

    A record carries the run id, the reference's edition and its digest, and not the directory, because a
    directory is a fact about this machine rather than about the fit. Re-entering one therefore resolves it
    again, passing that pin: a reference that changed under a queued fit must not be silently fitted against.
    """
    run_id = record.get('reference_run_id')
    if not run_id:
        return None
    reference = record.get('aa_reference') if isinstance(record.get('aa_reference'), dict) else {}
    return resolve_reference({'run_id': run_id, 'edition': reference.get('edition'),
                              'reference_sha256': record.get('reference_sha256')})


# --- the engines ----------------------------------------------------------------------------------


def _verified_base_revision(mapping, record):
    """The stored base revision a job pinned, refusing one that disappeared or changed after queueing."""
    number = record.get('base_revision')
    if number is None:
        return None
    try:
        item = parameterizations.get(mapping, number)
    except KeyError as exc:
        message = exc.args[0] if exc.args and isinstance(exc.args[0], str) else str(exc)
        raise ValueError(f'Base revision {number} is no longer available: {message}') from exc
    except ValueError as exc:
        raise ValueError(f'Base revision {number} cannot be read: {exc}') from exc
    expected = record.get('base_revision_sha256')
    if not isinstance(expected, str) or parameterizations.revision_sha256(item) != expected:
        raise ValueError(f'Base revision {number} changed after the fit was queued; reload before fitting')
    return item


def _frames(job_id, loaded, reference, engine, record, call, base_item=None) -> bool:
    """Stage the pair's working directory, and build the mapped trajectory if it has none.

    The frame builder is `sugar_mapping.py`, the one mapper, run with the reference as its
    `AA_REFERENCE_DIR`: the same repository module stage 2 of a run runs, so a panel fit and a run map
    their frames identically. It refuses to overwrite an earlier mapping, which is what makes "if it has
    none" a fact about the directory rather than a flag somebody has to keep.
    """
    from ...execution.adapters import cg

    # The mapper prints nothing per frame, so this is the whole progress report for the longest step in a fit;
    # the panel states it rather than leaving a reader to conclude the job has stalled.
    _step(job_id, 'mapped frames', 'staging the pair; the mapper reports no per-frame progress')
    work = Path(record['work'])
    mapping_dir, stage_dir = work / '2_mapping', work / '3_initial_CG'
    mapping_dir.mkdir(parents=True, exist_ok=True)
    stage_dir.mkdir(parents=True, exist_ok=True)
    names = _names_for(loaded, record.get('molecule_root'))
    cg.stage_mapping(mapping_dir, loaded)
    cg.stage_parameterization(stage_dir, loaded, names=names, molecule_root=record.get('molecule_root'))
    if record.get('base_revision') is not None:
        if base_item is None:
            base_item = _verified_base_revision(loaded, record)
        base_topology = base_item.get('topology')
        if not isinstance(base_topology, str):
            raise ValueError(f"Base revision {record.get('base_revision')} carries no topology")
        if engine == 'fast-forward' and record.get('selection'):
            # Fast-Forward fits comment-marked rows and retains un-commented ones; comment only the selection.
            base_topology = fit_selection.commented_topology(
                base_topology, record['selection'], allow_constraints=True)
        (stage_dir / names.initial_itp).write_text(base_topology)
    directory = (reference or {}).get('directory')
    if directory is None:
        raise ValueError('This engine fits to an ensemble; no AA reference directory was resolved')
    built = False
    if not (mapping_dir / 'mapped.xtc').is_file():
        call([sys.executable, '-m', 'dashboard.execution.scripts.sugar_mapping'], mapping_dir,
             env={'AA_REFERENCE_DIR': directory, 'MOLECULE_TYPE': names.residue_name,
                  'PYTHONPATH': str(paths.current().project_root)})
        built = True
    missing = [name for name in ('mapped.gro', 'mapped.xtc') if not (mapping_dir / name).is_file()]
    if missing:
        raise RuntimeError('the mapper did not write ' + ', '.join(missing))
    # The engines also read the reference's own coordinates: BARTENDER's `-refit -owntraj` is handed
    # this reference's trajectory, mapped through the mapping's own `.ndx`, and never its own sample.
    reference_dir = work / '1_AA-reference' / 'prod'
    reference_dir.mkdir(parents=True, exist_ok=True)
    for name in ('lig.gro', 'lig.xtc'):
        source = Path(directory) / name
        if source.is_file() and not (reference_dir / name).is_file():
            shutil.copy2(source, reference_dir / name)
    _finished(job_id, 'mapped frames',
              'built from the AA reference' if built else 'reusing the mapped frames already built')
    return built


def _fit(engine, loaded, reference, record, options, call, timeout) -> dict:
    names = _names_for(loaded, record.get('molecule_root'))
    if engine == 'fast-forward':
        return _fast_forward(loaded, names, record, options, call, timeout)
    if engine == 'bartender':
        return _bartender(loaded, names, record, call, timeout)
    raise ValueError(f'Unknown fitting engine: {engine!r}')


def _fast_forward(loaded, names, record, options, call, timeout) -> dict:
    """`ff_inter` on the mapped AA trajectory, through the same stage script a run runs.

    The script is the repository's `dashboard/execution/scripts/fit_topology.sh`, run in this fit's
    stage directory with the fit's temperature in `RUN_SETTING_TEMPERATURE_K` exactly as a run's
    executor hands a stage its settings -- one definition of the invocation, so a panel fit and a
    run's stage 3 cannot drift apart. `refine_bonded.py` then applies the mapping's torsion model (the
    circular model when it asks for one, and a pure sugar oligomer's ring-to-ring dihedral always as one
    proper periodic term), and writes `bonded_fit.json` either way.
    """
    from ...execution.adapters import cg

    work = Path(record['work'])
    stage = work / '3_initial_CG'
    command = ['bash', '-e', '-o', 'pipefail', str(cg.SCRIPTS / 'fit_topology.sh')]
    environment = {'MOLECULE_TYPE': names.residue_name, 'INITIAL_ITP': names.initial_itp,
                   'FINAL_ITP': names.final_itp,
                   'RUN_SETTING_TEMPERATURE_K': str(options['temperature_k']),
                   'RUN_SETTING_CONSTRAINTS_THRESHOLD': str(options['constraints_threshold']),
                   'PYTHON': sys.executable,
                   'PYTHONPATH': str(paths.current().project_root)}
    if record.get('base_revision') is not None:
        # The base variant owns its constraints and edited values: skip the mapping's ring-target pass and make the
        # circular refinement touch only the comment-marked dihedrals of the selection.
        environment['FIT_BASE_REVISION'] = '1'
        environment['FIT_SELECTION_ONLY'] = '1'
    call(command, stage, env=environment, limit=timeout)
    final = stage / names.final_itp
    if not final.is_file():
        raise RuntimeError(f'ff_inter did not write {names.final_itp}; there is no fit to store')
    topology = final.read_text()
    report = files.read_json(stage / 'bonded_fit.json')
    return {
        'topology': topology,
        'terms': _term_rows(topology),
        'ensemble': {'frames': _frames_built(work), 'trajectory': '2_mapping/mapped.xtc',
                     'source': 'the mapped AA frames of the linked reference: heavy-atom centres mapped '
                               'by `sugar_mapping.py`, which is stage 2 of a run'},
        'refinement': report,
        'extra': {
            'engine_command': command,
            'engine_default_source': 'ff_inter',
            'temperature_source': 'the fit temperature this job was asked for',
            'diagnostics': {'refinement': report, 'topology': names.final_itp},
            'notes': [f'ff_inter was given `-constraints {options["constraints_threshold"]:g}`: above that '
                      'force constant a fitted pair is written as a constraint, and below it as a spring.'],
        },
    }


def _bartender(loaded, names, record, call, timeout) -> dict:
    """BARTENDER's `-refit -owntraj`, and its bare term sections merged back into a model.

    `bartender_fit.run` is the repository's own invocation: it renumbers the topology to its physical
    beads (a virtual site has no atoms to fit), writes the reference's trajectory and asks for
    `-refit -owntraj`, so BARTENDER fits to *our* AA reference through *our* mapping's `.ndx` and
    never to its own GFN sampling. What it writes is `gmx_out.itp` -- sections and no molecule -- and
    `bartender_fit.model_topology` is what turns that back into the model's topology.
    """
    from ...analysis.runs import bartender_fit

    work = Path(record['work'])
    stage = work / '3_initial_CG'
    base_revision = record.get('base_revision')
    if base_revision is None:
        _ring_constraints(work, names, call)
    # BARTENDER writes `gmx_out.itp` in the directory it runs in, which is the fit's work root (it needs the
    # `1_AA-reference/` and `2_mapping/` trees there). Reading it from `stage` was the reason a successful Glucose
    # fit still failed with "did not write gmx_out.itp".
    fitted = work / bartender_fit.FITTED
    if base_revision is not None and fitted.is_file():
        # The pair's work directory is reused across fits. A fitted topology from an earlier BARTENDER run must
        # not be merged into a new base revision or selection; remove it so this job always runs the tool.
        fitted.unlink()
    if not fitted.is_file():
        # The tool's stdout/stderr and its input writer's go to the job's log through the same cancellable
        # runner every other command uses; `subprocess.run(capture_output=True)` is what dropped
        # `panic: dcd file  error: EOF` and left the panel with an empty log.
        def tool(command, cwd, timeout=None, env=None):
            return call(command, cwd, env=env, limit=timeout)
        payload = {'cpus': 8, 'timeout': timeout}
        if base_revision is not None:
            # Name the staged base topology explicitly: a reused work directory may still hold a fitted
            # `*_ff_inter.itp` from another run, and BARTENDER must fit the base variant's terms.
            payload['topology'] = str(stage / names.initial_itp)
            payload['selection'] = record.get('selection')
        bartender_fit.run(work, payload, runner=tool)
    if not fitted.is_file():
        raise RuntimeError('BARTENDER did not write gmx_out.itp; there is no fit to store')
    terms = bartender_fit.fitted_terms(fitted.read_text())
    base_topology = (stage / names.initial_itp).read_text()
    if base_revision is not None and record.get('selection'):
        topology = bartender_fit.topology_from_fit(base_topology, terms, loaded['beads'],
                                                   selection=record['selection'])
    else:
        topology = bartender_fit.topology_from_fit(base_topology, terms, loaded['beads'])
    (stage / names.final_itp).write_text(topology)
    # The fit's interaction topology, under the name the run's own readers look for. For Fast-Forward
    # that is `refine_bonded.py`'s preserved `*_ff_inter.itp`; the name says "the fit's terms", not
    # "which tool fitted them", and it is what the two checks and the analysis layer's declared
    # sources are written against.
    (stage / f'{Path(names.final_itp).stem}_ff_inter.itp').write_text(topology)
    return {
        'topology': topology,
        'terms': _term_rows(topology),
        'ensemble': {'frames': _frames_built(work), 'trajectory': '1_AA-reference/prod/lig.xtc',
                     'source': "the linked AA reference's own atomistic trajectory, read through this "
                               "mapping's `.ndx` by BARTENDER's `-refit -owntraj`; never BARTENDER's own "
                               'GFN sampling'},
        'extra': {
            'engine_command': bartender_fit.bartender_command('bartender', 8),
            'engine_default_source': 'bartender',
            'temperature_source': 'BARTENDER reads the temperature from the trajectory it is given',
            'diagnostics': {'sections': {section: len(rows) for section, rows in terms.items()}},
            'notes': ['BARTENDER is driven with `-refit -owntraj` against this mapping\'s own mapped '
                      'reference; it is never asked to generate samples of its own.',
                      'BARTENDER fits its own bond terms, so the constraint threshold does not apply to it.'],
        },
    }


def _ring_constraints(work, names, call) -> bool:
    """Apply the mapping's AA-derived ring lengths before an engine reads the seeded topology.

    The same pass a run's stage 3 runs (`prepare_ring_constraints.py`), and it returns without
    touching anything for a mapping with no rings: `ring_targets.json` is the mapper's own output and
    only a ring mapping has one.
    """
    if not (Path(work) / '2_mapping' / 'ring_targets.json').is_file():
        return False
    call([sys.executable, '-m', 'dashboard.execution.scripts.prepare_ring_constraints'],
         Path(work) / '3_initial_CG',
         env={'INITIAL_ITP': names.initial_itp, 'MOLECULE_TYPE': names.residue_name,
              'PYTHONPATH': str(paths.current().project_root)})
    return True


def _checks(engine, record, options) -> dict:
    """The two re-derivations that need no CG trajectory (D6), run as part of producing the revision.

    They are checks and not gates: an analysis that cannot run is recorded with its own reason
    instead of failing the fit, which is the rule every other check in this tree follows -- a check
    must not be able to fail the thing it questions.
    """
    from ...analysis.runs import bonded_estimate, dihedral_fit

    work = Path(record['work'])
    if not (work / '2_mapping' / 'mapped.xtc').is_file():
        reason = 'the mapped trajectory is absent, so neither check has frames to read'
        return {name: {'error': reason} for name in parameterizations.CHECKS}
    payload = {'temperature': options['temperature_k'],
               'constraint_threshold': options['constraints_threshold'],
               'temperature_source': f"this fit's own temperature, {options['temperature_k']:g} K"}
    results = {}
    for name, function in (('dihedral-fit', dihedral_fit.publish),
                           ('bonded-cross-check', bonded_estimate.cross_check)):
        try:
            results[name] = function(work, payload)
        except (ValueError, OSError, KeyError) as exc:
            results[name] = {'error': str(exc)}
    return results


# --- small helpers ----------------------------------------------------------------------------------


def _word(report):
    if report is None:
        return 'not run'
    if isinstance(report, dict) and 'error' in report:
        return 'unavailable'
    return 'published'


def _frames_built(work):
    """How many frames the mapped trajectory has, from the mapper's own record of it."""
    record = files.read_json(Path(work) / '2_mapping' / 'mapping_validation.json') or {}
    frames = record.get('frames')
    return int(frames) if isinstance(frames, int) else None


def _term_rows(topology):
    """A stored topology's terms, as the compact rows a revision keeps beside it."""
    from . import parse_interactions
    return [{'kind': row['kind'], 'beads': row['beads'], 'function': row['function'],
             'parameters': row['parameters']}
            for row in parse_interactions(topology)]


def _names_for(loaded, molecule_root=None):
    """The naming context a model's molecule has: its registry selection, or this project's default.

    A run is prepared for a molecule the caller has already selected, so its `prepare` is handed a
    snapshot. A fit job is started for a *mapping*, so the molecule comes from the mapping's own
    `molecule_id` -- the model names its molecule, which is the same field the mapping workspace
    resolves its structure from. A mapping that names none is the packaged DDM model.
    """
    from ...execution.adapters.cg_names import CGNames

    molecule_id = loaded.get('molecule_id')
    if isinstance(molecule_id, str) and molecule_id:
        from ..molecules import aa as aa_molecules
        root = Path(molecule_root) if molecule_root is not None else paths.current().project_root / 'molecules'
        try:
            return CGNames.for_snapshot(aa_molecules.selection(root, molecule_id))
        except (ValueError, OSError, KeyError):
            # A molecule whose sources have moved is not a reason to fit against a name invented here;
            # the caller's own load has already refused anything else about this mapping.
            pass
    return CGNames.ddm_defaults()
