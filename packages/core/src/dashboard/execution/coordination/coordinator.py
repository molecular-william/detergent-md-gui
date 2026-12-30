"""Application-owned execution coordination and persistent job lifecycle."""
import fcntl
import json
import re
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone

from dashboard import files, paths, run_names, store

from ... import features
from ...analysis import kinds
from ...analysis.runs import observability
from ...analysis.runs import references as aa_references
from ...models import mappings
from ...models.mappings import context as mapping_context
from ...models.molecules import aa as aa_molecules
from ...web import views
from .. import cpu, devices, protocol, run_inputs, workflow
from .. import rename as run_rename
from ..adapters import aa, cg
from . import admission, resources, temporary
from .analysis_coordinator import AnalysisCoordinator
from .attempt import attempt as managed_attempt
from .errors import CapacityFull, DependencyRetained, InvalidRequest, InvalidRunId, RunBusy, RunConflict, RunNotFound, SourceUnavailable
from .manifest import ManifestCache
from .manifest import stage_log_path as resolve_stage_log
from .worker import Worker


def generated_label(molecule, run_type, settings=None, profile='standard', *, protein=None):
    """`[molecule]-[AA|CG]-[length]ns-[YYYYMMDD]`: the label an unnamed run is given.

    The New run panel suggests the same string while its label field is untouched (`new-run.js`), so a caller
    that posts none gets what the form would have shown. Length is the total simulated time: the AA half's
    NVT + NPT + production, the CG half's equilibration + production. A composition run configures no
    duration, so its label carries no length segment rather than a false `0ns`.

    A run type whose ``Protocol`` names a label generator answers with its own vocabulary instead -- the pdc
    label names the protein, the belt size and the sampling -- so the engine carries no feature's naming rule.
    """
    adapter = None
    try:
        adapter = protocol.adapter_for(run_type)
    except ValueError:
        pass        # the run's own normalisation refuses this type a moment later; the label must not be the refusal
    if adapter is not None and adapter.label is not None:
        return adapter.label(molecule, settings, protein=protein)
    name = re.sub(r'\s+', '-', str(molecule or '').strip()) or 'run'
    tag = 'AA' if run_type == 'aa_only' else 'CG'
    try:
        values = (adapter or protocol.adapter_for(run_type)).normalize_settings(settings, profile)
    except ValueError:
        # The run's own normalization refuses these settings a moment later; the label must not be the thing
        # that changes the refusal, so it is derived from what can be read and the length is left out.
        values = settings if isinstance(settings, dict) else {}
    total = simulated_nanoseconds(run_type, values)
    tail = '-'.join([tag] + ([f'{total:g}ns'] if total is not None else [])
                    + [datetime.now().strftime('%Y%m%d')])
    # The cap trims the molecule's name, never the tail: a cut date or run-type tag would stop naming the run.
    return f'{name[:max(1, 160 - len(tail) - 1)]}-{tail}'


def simulated_nanoseconds(run_type, settings):
    """The total simulated length a run's settings state, in ns rounded to 0.1; `None` when they state none."""
    keys = (('aa_nvt_ps', 'aa_npt_ps', 'aa_production_ps') if run_type == 'aa_only'
            else ('cg_equil_ps', 'cg_production_ps'))
    try:
        ps = sum(float(settings[key]) for key in keys)
    except (KeyError, TypeError, ValueError):
        return None
    return round(ps / 1000, 1) if ps > 0 else None


def preset_record(value):
    """The `settings_preset` provenance a queue payload may carry, or `None`.

    It is metadata, not a setting: the run records which named preset its form started from, so where its
    numbers came from is readable later. Anything that is not an id/name pair is no record rather than an
    error -- a preset deleted between opening the form and starting the run must not cost the run.
    """
    if not isinstance(value, dict):
        return None
    preset_id, name = value.get('id'), value.get('name')
    if not isinstance(preset_id, str) or not preset_id.strip():
        return None
    caption = name.strip()[:120] if isinstance(name, str) and name.strip() else preset_id.strip()[:64]
    return {'id': preset_id.strip()[:64], 'name': caption}


#: The settings names a protocol family records top-level on the run row: the role and the links to the run it came
#: from. A row with none of them is a single run. They are the settings builder's spelling, not a run type's panel
#: vocabulary, so the engine can copy them without naming any feature.
ROLE_FIELDS = ('protocol_role', 'seed_run_id', 'replica_index', 'replica_count', 'replica_seed', 'replica_ns')


def _bounded_number(value, label, low, high):
    """A replica count or length the request states, or InvalidRequest naming the bound it left."""
    if isinstance(value, bool):
        raise InvalidRequest(f'{label} must be a number between {low} and {high}')
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise InvalidRequest(f'{label} must be a number between {low} and {high}') from None
    if not low <= number <= high:
        raise InvalidRequest(f'{label} must be between {low} and {high}')
    return int(number) if number.is_integer() else number


class Coordinator:
    """One application's jobs, worker ownership, admission and recovery."""

    #: How many times a failed but resumable run is continued automatically before it is left for a person.
    AUTO_RESUME_LIMIT = 3
    #: The error recovery records for a run whose worker process stopped with the dashboard.
    RESTART_ERROR = 'Dashboard restarted before worker completion; inspect logs and resume this run.'
    #: Seconds between checks for a run whose detached stage subprocess still holds its lease.
    EXTERNAL_RECLAIM_SECONDS = 5.0

    def __init__(self, app, selected_paths):
        self.app = app
        self.ROOT = selected_paths.project_root
        self.DATA = selected_paths.database
        self.RUNS = selected_paths.runs
        self.UPLOADS = selected_paths.uploads
        self.WORKERS = {}
        #: `{run id: {'offset', 'span', 'threads'}}` for the active workers; the offset is the `-pinoffset` their
        #: mdrun receives, so two runs on different GPUs never pin to the same cores.
        self.CPU_ALLOCATIONS = {}
        self.ANALYSIS_WORKERS = {}
        #: Runs whose automated analyses have been announced but not queued yet (the completion thread waits for
        #: the run's worker to let go). A rename must not take the id out from under that thread.
        self.AWAITING_ANALYSES = set()
        self.SERVICES = {}
        self.JOBS_LOCK = threading.RLock()
        self.MANIFEST_CACHE = ManifestCache()
        self.analysis_coordinator = AnalysisCoordinator(self)
        self._reclaimed_at = 0.0

    def Worker(self, run_dir=None):
        return Worker(self, run_dir)

    def close(self):
        if self.WORKERS or self.ANALYSIS_WORKERS:
            raise ValueError('Cannot close a coordinator with active workers')
        for lease_file in self.SERVICES.values():
            lease_file.close()
        self.SERVICES.clear()

    def now(self):
        """The one timestamp format the records carry; every stage and record uses it."""
        return datetime.now(timezone.utc).isoformat()


    def database(self):
        """The store this coordinator writes through: the runs directory decides where it lives."""
        return store.Store(self.DATA)


    def lookup(self, jid):
        """The record for a run, or RunNotFound: an unknown run is a domain failure here."""
        job = self.database().get(jid)
        if job is None: raise RunNotFound('Unknown run')
        return job


    def resume_in_place(self, jid, stage):
        """Queue an in-place restart from a stage boundary on the existing job and run directory."""
        def prepare(path, analyses):
            if stage not in workflow.resumable_stages(path):
                raise RunConflict('Cannot resume that stage; choose a completed-stage boundary')
            return workflow.prepare_resume_in_place(path, stage, analyses=analyses, finalize=False)
        return self._queue_in_place(jid, ('failed', 'cancelled', 'completed'), prepare)


    def continue_in_place(self, jid):
        """Queue continuing the stopped stage from its checkpoint, keeping its directory and files."""
        def prepare(path, analyses):
            return workflow.prepare_continue_in_place(path, analyses=analyses)
        return self._queue_in_place(jid, ('failed', 'cancelled'), prepare)


    def _queue_in_place(self, jid, statuses, prepare):
        """The one in-place queue path: admission, lease, preparation, then the worker.

        Resume and Continue differ in which statuses they accept and what preparing the run writes; every check
        that admits them -- another worker, an active analysis, a retained consumer, capacity, the quota and the
        filesystem -- is this code, so the two cannot drift apart in what they refuse.
        """
        with self.JOBS_LOCK:
            job = self.lookup(jid)
            if job.get('status') not in statuses or jid in self.WORKERS:
                raise RunBusy('Run must be stopped before it can be resumed')
            if any(key[0] == jid for key in list(self.ANALYSIS_WORKERS)) or any(
                    task.get('status') in ('queued', 'running', 'cancelling') for task in job.get('analyses', [])):
                raise RunBusy('Active analyses must finish before the run can be resumed')
            if self.externally_busy(job):
                raise RunBusy('An external worker still holds this run')
            others = [other for other in self.database().all() if other.get('id') != jid]
            if any(other.get('reference_run_id') == jid for other in others):
                raise DependencyRetained('The run has retained consumers; resume the consumers or clone this run')
            if any(other.get('seed_run_id') == jid for other in others):
                raise DependencyRetained('The run is a seed for replica runs; finish or delete them before resuming it')
            # A resumed run always queues for its GPU and never shares it, whatever the run was launched with: a
            # resume is a rerun, and the person asking for it is not asking to co-run with a new one. Forcing the
            # choice before admission is what makes it win over a recorded `share`.
            settings = dict(job.get('settings') or {})
            settings['gpu_sharing'] = 'queue'
            job['settings'] = settings
            # The claim is taken on a copy: `_hold_for_gpu` marks the row it is given as queued, and the failure
            # rollback below must still see the run's terminal status.
            resume_job = dict(job)
            self.admit_device(resume_job, honor_queue=True)
            try:
                resources.check_worker(self.run_path(job), self.RUNS, self.limits())
            except (OSError, ValueError) as exc:
                raise RunBusy(str(exc))
            path = self.run_path(job)
            try:
                lease = self.lease(path / '.worker.lock')
            except ValueError as exc:
                raise RunBusy(str(exc))
            reserved = False
            held = False
            try:
                try:
                    prepared = prepare(path, job.get('analyses', []))
                except RunConflict:
                    raise
                except (OSError, ValueError, KeyError) as exc:
                    raise RunConflict(str(exc))
                # The preparation is done; only then is the device claim taken, so a held run has a real manifest
                # and a checkpoint to start from when a slot opens.
                held = self._hold_for_gpu(resume_job)
                if not held:
                    try:
                        self._cpu_allocation(resume_job)
                        reserved = True
                    except CapacityFull:
                        workflow.recover_resume_journal(path, job)
                        raise
                try:
                    updated = self.database().update(jid, status='queued', stage='queued', started_at=None, ended_at=None,
                                              error=None, command=None, resume_count=prepared['resume_count'],
                                              resume_from=prepared.get('resume_from'), resume_requested_at=prepared.get('resume_requested_at'),
                                              resume_in_place=True, reference_eligible=False,
                                              analyses=prepared.get('analyses', job.get('analyses', [])),
                                              resume_history=prepared.get('resume_history', []),
                                              settings=settings, gpu_queue=resume_job.get('gpu_queue') if held else None)
                except Exception:
                    workflow.recover_resume_journal(path, job)
                    raise
                workflow.recover_resume_journal(path, updated)
                recorded_settings = prepared.get('settings')
                if not isinstance(recorded_settings, dict):
                    recorded_settings = {}
                if recorded_settings.get('gpu_sharing') != 'queue':
                    # The resume's scheduling choice is the run's record too: it must not still say `share`.
                    # Only that choice changes. The manifest's settings also carry what the run's own prepare
                    # derived (the detergent model, its tail beads, the force-field edition); replacing the block
                    # with the job row's advertised settings dropped those, and a resumed pdc run then could not
                    # tell its detergent molecules apart.
                    prepared['settings'] = {**recorded_settings, 'gpu_sharing': 'queue'}
                    files.atomic_json(path / 'manifest.json', prepared)
                worker = self.Worker()
            except Exception:
                if reserved:
                    self._release_cpu(jid)
                raise
            finally:
                lease.close()
            if held:
                # `queue` when the device is full: wait with the marker, and start now if a slot has opened.
                self.start_queued()
                return updated
            try:
                self._start_run(jid, worker)
            except Exception as exc:
                self._release_cpu(jid)
                self.database().update(jid, status='failed', stage='queued', error=str(exc), ended_at=self.now())
                self.start_queued()
                raise
            return updated


    def _auto_resume(self, jid, record):
        """Continue a failed, resumable run from its checkpoint automatically, at most three times.

        Only a run the UI would offer Resume for is resumed: the stopped stage must have a checkpoint on disk. The
        attempt goes through `continue_in_place`, so it is prepared in place, queued for its GPU and recorded as
        exclusive (`gpu_sharing='queue'`), never shared. The allowance lives on the row (`auto_resume_count`); a
        failure that never started gives it back, and the fourth failure leaves the run for a person.
        """
        if (record or {}).get('status') != 'failed':
            return
        job = self.lookup(jid)
        if job.get('status') != 'failed' or isinstance(job.get('pending_delete'), dict):
            return
        attempts = int(job.get('auto_resume_count') or 0)
        if attempts >= self.AUTO_RESUME_LIMIT:
            return
        try:
            path = self.run_path(job)
            metadata = json.loads((path / 'manifest.json').read_text())
            if workflow.continue_plan(path, metadata=metadata) is None:
                return
        except (OSError, ValueError):
            return
        try:
            self.database().update(jid, auto_resume_count=attempts + 1)
            self.continue_in_place(jid)
        except Exception as exc:
            try:
                self.database().update(jid, auto_resume_count=attempts)
            except KeyError:
                pass
            self.app.logger.warning('Auto-resume of %s could not start: %s', jid, exc)


    def lease(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        fp = path.open('a')
        try: fcntl.flock(fp, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fp.close(); raise ValueError('A worker still holds this run; wait for it to stop before reuse or deletion')
        return fp


    def externally_busy(self, job):
        path = self.run_path(job)/'.worker.lock'
        if job['id'] in self.WORKERS or any(key[0] == job['id'] for key in list(self.ANALYSIS_WORKERS)) or not path.is_file(): return False
        try:
            with self.lease(path): return False
        except ValueError: return True

    @staticmethod
    def may_hold_lease(job):
        """Whether a row can hold its `.worker.lock` in another process.

        A run's own worker holds it while the row is queued, running or cancelling; an analysis worker holds
        the same lock on a completed, failed or cancelled run while one of its analysis tasks is active.
        """
        if job.get('status') in ('queued', 'running', 'cancelling'):
            return True
        return any(isinstance(task, dict) and task.get('status') in ('queued', 'running', 'cancelling')
                   for task in job.get('analyses') or [])


    @staticmethod
    def devices_of(job):
        """Every CUDA ordinal a run's own mdrun names, in the order its settings name them."""
        settings = job.get('settings') if isinstance(job, dict) else None
        try:
            return devices.gpu_indices(settings if isinstance(settings, dict) else {})
        except (TypeError, ValueError):
            return [0]

    @staticmethod
    def device_of(job):
        """The first CUDA ordinal a run's own mdrun names; 0 when its settings name none (every adapter's default)."""
        return Coordinator.devices_of(job)[0]

    @staticmethod
    def sharing_of(job):
        """The run's `gpu_sharing` choice, or `None` for the historical refusal when its device is busy."""
        settings = job.get('settings') if isinstance(job, dict) else None
        value = (settings if isinstance(settings, dict) else {}).get('gpu_sharing')
        return value if value in ('queue', 'share') else None

    def _device_has_room(self, job):
        """Whether every device the run names still has a slot under the per-device ceiling."""
        busy = self.busy_devices()
        ceiling = self.limits()['max_concurrent_runs']
        return all(len(busy.get(index, [])) < ceiling for index in self.devices_of(job))

    def _cpu_allocation(self, job):
        """Reserve a disjoint block of logical CPU cores for a run that is starting.

        GROMACS' `-pin on` starts from core 0 in every process, so the offset is what keeps two runs on different
        GPUs from pinning to the same cores. The block is held until the worker finishes (or the start fails) and
        recorded in `CPU_ALLOCATIONS`; a later start asks for the lowest free contiguous span. Callers hold
        `JOBS_LOCK`.
        """
        jid = job['id']
        existing = self.CPU_ALLOCATIONS.get(jid)
        if existing is not None:
            return existing
        logical = cpu.logical_cores()
        per_core = cpu.threads_per_core()
        threads = cpu.threads_of(job.get('settings') or {})
        wanted = cpu.span(threads, logical, per_core)
        offset = cpu.first_fit(self.CPU_ALLOCATIONS.values(), wanted, logical)
        if offset is None:
            used = sum(item['span'] for item in self.CPU_ALLOCATIONS.values())
            raise CapacityFull(
                f'Not enough free CPU cores for {threads} threads: {used} of {logical} logical cores are '
                'already allocated. Wait for a run to stop or lower mdrun_ntomp or mdrun_ranks.')
        allocation = {'offset': offset, 'span': wanted, 'threads': threads}
        self.CPU_ALLOCATIONS[jid] = allocation
        return allocation

    def _release_cpu(self, jid):
        self.CPU_ALLOCATIONS.pop(jid, None)

    def busy_devices(self):
        """Which device each active run holds: this coordinator's workers, and another process's live leases.

        A multi-GPU run is listed under every device it names. A worker whose row has gone (a test's stand-in, or a
        deleted run) is counted on device 0, which is what a run that names no device would use anyway: an
        unreadable claim must not read as a free GPU.
        """
        busy = {}

        def claim(job, jid):
            for index in self.devices_of(job):
                busy.setdefault(index, []).append(jid)

        for jid in list(self.WORKERS):
            claim(self.database().get(jid) or {}, jid)
        for job in self.database().all():
            if self.may_hold_lease(job) and self.externally_busy(job):
                claim(job, job['id'])
        return busy

    def resource_usage(self):
        """The header meter's live tally: active devices and CPU cores reserved for active runs.

        The CPU figure is physical cores reserved by `CPU_ALLOCATIONS`, not an OS load average; `logical_used` is
        the underlying GROMACS logical-core span for the tooltip. A host with no device reports `gpus.total = 0`
        and no device is counted as used, even when a run names the fallback index 0.
        """
        with self.JOBS_LOCK:
            busy = self.busy_devices()
            allocations = list(self.CPU_ALLOCATIONS.values())
            # A run using several GPUs is one run in the total and one held device per device it names.
            runs = len({jid for ids in busy.values() for jid in ids})
        logical = max(1, cpu.logical_cores())
        per_core = max(1, cpu.threads_per_core())
        physical = max(1, logical // per_core)
        total_gpus = len(devices.detect() if devices.present() else [])
        used_gpus = len([index for index in busy if 0 <= index < total_gpus]) if total_gpus else 0
        used_logical = min(logical, sum(item['span'] for item in allocations))
        used_cores = min(physical, sum(min(item['threads'], physical) for item in allocations))
        return {'gpus': {'used': used_gpus, 'total': total_gpus},
                'cpu': {'used': used_cores, 'total': physical,
                        'logical_used': used_logical, 'logical_total': logical},
                'runs': runs}

    def admit_device(self, job, *, honor_queue=True):
        """Refuse a run only while its own GPU is at `max_concurrent_runs`; a different GPU starts alongside.

        The device is the one the run's own settings name (`mdrun_gpu`), which is the device its mdrun will use.
        A host that reports no devices answers the same way -- every run names index 0 -- so its runs keep the old
        one-at-a-time behaviour. `share` may take one slot beyond that ceiling; `queue` is never refused for capacity
        and is held by `_hold_for_gpu` instead. Callers hold `JOBS_LOCK`, so the look and the registration cannot
        interleave.

        `honor_queue=False` is the in-place resume path: a run resumed with `queue` among its recorded settings is
        still a run that must respect the device ceiling, and holding it has no meaning once it has a directory.
        """
        sharing = self.sharing_of(job)
        if sharing == 'queue':
            if honor_queue:
                return
            sharing = None
        busy = self.busy_devices()
        ceiling = self.limits()['max_concurrent_runs'] + (1 if sharing == 'share' else 0)
        if any(len(busy.get(index, [])) >= ceiling for index in self.devices_of(job)):
            # A host with no GPU still answers as one device, but the refusal must not claim a GPU exists there.
            message = ('This GPU is busy. Either wait for the run to stop or choose a free GPU.'
                       if devices.present() else
                       'A simulation is already running on this host. Wait for it to stop before starting another.')
            raise CapacityFull(message)

    def _hold_for_gpu(self, job):
        """Mark a `queue` run held when its device is full; return whether it was held.

        A held row is created queued with `gpu_queue` and no worker, so it waits for a slot instead of being refused.
        A `share` run is never held (its ceiling is one higher) and a run that names no `gpu_sharing` keeps today's
        refusal, which `admit_device` has already made.
        """
        if self.sharing_of(job) != 'queue' or self._device_has_room(job):
            return False
        job['status'] = 'queued'
        job['stage'] = 'queued'
        job['gpu_queue'] = {'device': self.device_of(job), 'devices': list(self.devices_of(job)),
                            'requested_at': self.now()}
        return True

    def _start_run(self, jid, worker=None):
        """Register a run's worker and start its thread: the one way a run is started.

        The caller holds `JOBS_LOCK`; the new thread blocks on it until the caller releases, so the row is
        registered before the worker can observe it.
        """
        worker = worker or self.Worker()
        self.WORKERS[jid] = worker
        try:
            threading.Thread(target=self.run_job, args=(jid, worker), daemon=True).start()
        except Exception:
            self.WORKERS.pop(jid, None)
            raise
        return worker

    @staticmethod
    def held_for_gpu(job):
        """Whether this record is a run waiting for the GPU it names, rather than one this process is running."""
        return (job.get('status') == 'queued' and isinstance(job.get('gpu_queue'), dict)
                and job.get('gpu_queue', {}).get('device') is not None)

    def start_queued(self):
        """Start held `queue` runs whose device now has room, oldest first.

        A held row carries `gpu_queue` and no run directory. Called wherever a run's worker is released and from
        `ensure_service` after `reconcile`, so the queue resumes by itself after a restart. Starting a held run is
        the same registration, thread and row path as a run created with room; the marker is cleared once it is no
        longer waiting, because its status becomes the worker's.
        """
        with self.JOBS_LOCK:
            held = [job for job in self.database().all()
                    if job.get('status') == 'queued' and self.sharing_of(job) == 'queue'
                    and isinstance(job.get('gpu_queue'), dict)]
            for job in sorted(held, key=lambda row: row.get('created') or ''):
                if not self._device_has_room(job):
                    continue
                try:
                    self._cpu_allocation(job)
                except CapacityFull:
                    continue
                try:
                    self._start_run(job['id'])
                except Exception:
                    self._release_cpu(job['id'])
                    raise
                try:
                    self.database().update(job['id'], gpu_queue=None)
                except KeyError:
                    pass

    def _held_queue_row(self, job):
        """A `queue` run waiting for its device: queued, carrying the marker, with no unstarted run yet.

        A created run has no directory, and a resumed one already has its prepared directory: both have never
        started, so neither is a worker that died. The marker is what tells them apart from a row whose worker died
        mid-run, which `reconcile` still fails. They keep waiting, and `start_queued` starts them when a slot opens.
        """
        if job.get('status') != 'queued' or not isinstance(job.get('gpu_queue'), dict):
            return False
        if job.get('resume_in_place'):
            return True
        try:
            return not self.run_path(job).is_dir()
        except (InvalidRunId, RunConflict):
            return False

    def _active_unowned(self, job):
        """Whether a row claims an active worker that this coordinator does not own."""
        return (job.get('status') in ('running','queued','cancelling') and job.get('id') not in self.WORKERS
                and not self._held_queue_row(job))

    def _fail_interrupted(self, job, *, error):
        """The row update for a run whose worker is gone, with its manifest and stale analyses failed."""
        ended_at = self.now()
        updates = {'status': 'failed', 'ended_at': ended_at, 'error': error}
        path = self.run_path(job)/'manifest.json'
        try:
            with self.lease(self.run_path(job)/'.worker.lock'):
                data = json.loads(path.read_text())
                if not isinstance(data,dict): raise ValueError('Manifest must be an object')
                data.update(status='failed', ended_at=ended_at, error=error)
                for stage in data.get('stages', []):
                    if isinstance(stage,dict) and stage.get('status') == 'running':
                        stage.update(status='failed', ended_at=ended_at, error=error)
                files.atomic_json(path, data)
        except (OSError, ValueError): pass
        tasks = job.get('analyses', [])
        for task in tasks:
            if task['status'] in ('queued','running','cancelling') and (job['id'],task['id']) not in self.ANALYSIS_WORKERS:
                task.update(status='failed', ended_at=ended_at, error='Dashboard restarted during analysis; retry creates a new attempt.')
                updates['analyses'] = tasks
                if task.get('directory'):
                    attempt = self.run_path(job)/task['directory']
                    if attempt.is_dir(): files.atomic_json(attempt/'manifest.json',task)
        return updates

    def reconcile(self):
        failed = []
        for job in self.database().all():
            updates = {}
            try:
                workflow.recover_resume_journal(self.run_path(job), job)
            except (OSError, ValueError, KeyError):
                updates.update(status='failed', ended_at=self.now(), error='Resume preparation journal could not be recovered; inspect the run history before retrying.')
            if self._active_unowned(job):
                if not updates and self.externally_busy(job):
                    # A detached stage subprocess from the previous process still holds the run's worker lease and
                    # may still be working (the osmotic series driver keeps its conditions running). Leave the row
                    # active; `reclaim_external_workers` recovers it once that subprocess releases the lease.
                    continue
                updates.update(self._fail_interrupted(job, error=self.RESTART_ERROR))
            else:
                tasks = job.get('analyses', [])
                for task in tasks:
                    if task['status'] in ('queued','running','cancelling') and (job['id'],task['id']) not in self.ANALYSIS_WORKERS:
                        task.update(status='failed', ended_at=self.now(), error='Dashboard restarted during analysis; retry creates a new attempt.')
                        updates['analyses'] = tasks
                        if task.get('directory'):
                            attempt = self.run_path(job)/task['directory']
                            if attempt.is_dir(): files.atomic_json(attempt/'manifest.json',task)
            if updates:
                self.database().update(job['id'], **updates)
                if updates.get('status') == 'failed':
                    failed.append(job['id'])
        for jid in failed:
            self._auto_resume(jid, {'status': 'failed'})

    def reclaim_external_workers(self):
        """Recover runs whose detached stage subprocess outlived the dashboard that started it.

        A stage subprocess inherits the run's worker lease, so a run that still has a live detached subprocess keeps
        its active row and cannot be started a second time. Once the lease is released, an active row is failed as
        interrupted and continued from its own checkpoint exactly as after a restart; a row an earlier recovery
        already left failed with the restart error is offered the same automatic continuation (up to its allowance).
        This is what lets a long series carry on across a dashboard restart: the old subprocess finishes its work,
        then the coordinator resumes whatever conditions remain.
        """
        with self.JOBS_LOCK:
            self.apply_pending_deletes()
            prepared = []
            for job in self.database().all():
                if job.get('id') in self.WORKERS or isinstance(job.get('pending_delete'), dict):
                    continue
                if self._active_unowned(job):
                    if self.externally_busy(job):
                        continue
                    updates = self._fail_interrupted(job, error=self.RESTART_ERROR)
                    self.database().update(job['id'], **updates)
                    prepared.append(job['id'])
                elif (job.get('status') == 'failed' and job.get('error') == self.RESTART_ERROR
                      and int(job.get('auto_resume_count') or 0) < self.AUTO_RESUME_LIMIT):
                    if self.externally_busy(job) or any(
                            task.get('status') in ('queued','running','cancelling')
                            for task in job.get('analyses', [])):
                        continue
                    prepared.append(job['id'])
            for jid in prepared:
                self._auto_resume(jid, {'status': 'failed'})


    def ensure_service(self):
        if self.app.config.get('DISABLE_COORDINATOR'): return
        key = str(self.DATA.resolve())
        with self.JOBS_LOCK:
            if key not in self.SERVICES:
                try: self.SERVICES[key] = self.lease(self.DATA.with_suffix('.service.lock'))
                except ValueError: raise RunBusy('Another dashboard process owns this database; use one coordinator process')
                self.reconcile()
                # A delete asked for while an external worker held the run is applied once that worker releases it.
                self.apply_pending_deletes()
                # A queued rename survives the restart on its row; if the restart left nothing working, it applies.
                self.apply_pending_renames()
                # A held `queue` row survives the restart above; this starts the ones whose device now has room.
                self.start_queued()
                temporary.cleanup(self.database().all(), self.RUNS, self.database())
            else:
                now = time.monotonic()
                if now - self._reclaimed_at >= self.EXTERNAL_RECLAIM_SECONDS:
                    self._reclaimed_at = now
                    self.reclaim_external_workers()


    def limits(self):
        return resources.policy(paths.config_file('dashboard.json', self.ROOT))


    def storage_report(self):
        return resources.report(self.RUNS, self.database().all(), self.limits())


    def artifact_index(self, job, refresh=False):
        entries, updated = self.database().artifacts(job['id'])
        if entries is None or refresh or (job['status'] in ('running','cancelling') and time.time()-updated > 15):
            entries = observability.artifacts(self.run_path(job))
            self.database().artifacts(job['id'], entries)
            self.database().update(job['id'], artifact_revision=time.time())
        return entries


    def run_path(self, job):
        # Never use arbitrary manifest/log paths supplied by a client or old metadata. One validator, because a name the
        # resolver accepts and the view refuses is a run that exists and cannot be seen (run_names).
        try:
            run_names.validate(job['id'], what='Run name')
        except (KeyError, TypeError, ValueError):
            raise InvalidRunId('Invalid run name') from None
        path = self.RUNS / job['id']
        if path.is_symlink(): raise RunConflict('Run directories must not be symbolic links')
        return path


    def log_path(self, job):
        return self.run_path(job)/'logs/console.log' if job.get('layout_version') == 2 else self.DATA.parent / f'{self.run_path(job).name}.log'


    def stage_log_path(self, job, recorded):
        """Resolve captured log provenance within this run after workspace moves."""
        return resolve_stage_log(self.run_path(job), recorded=recorded)


    def ownership(self, job):
        """can_cancel / can_retry / can_delete for a run one of this instance's workers holds.

        The view takes these flags as an argument; only the coordinator knows which of
        its workers is holding a run.
        """
        return views.ownership_flags(job, active=job['id'] in self.WORKERS,
                                     analysis_active=any(key[0] == job['id'] for key in list(self.ANALYSIS_WORKERS)),
                                     held=self.held_for_gpu(job))


    def run_job(self, jid, worker=None):
        with self.app.app_context():
            return self._run_job(jid, worker)

    def _run_job(self, jid, worker=None):
        worker = worker or self.Worker()
        with self.JOBS_LOCK:
            if jid in self.WORKERS and self.WORKERS[jid] is not worker:
                return
            self.WORKERS[jid] = worker
        job = self.lookup(jid)
        work, log = self.run_path(job), self.log_path(job)
        in_place = bool(job.get('resume_in_place'))
        created = False
        record = {'status': 'failed', 'error': None}

        def write_job(rec, **fields):
            """How this site writes: the entry transition goes to the database at once.

            The terminal status stays local, because the exit hook below must be able to override it
            from `worker.limit_error` before anything is written. A terminal write here would land
            before that override and record the wrong thing for a run the worker killed.
            """
            if fields.get('status') == 'running':
                self.database().update(jid, **fields)
            rec.update(fields)

        def finish_job(rec):
            """The one terminal write: the manifest, then the job row, then the artifact index."""
            status, error = rec['status'], rec['error']
            try:
                if worker.cancel.is_set():
                    status, error = ('failed', worker.limit_error) if worker.limit_error else ('cancelled', 'Cancelled by user')
                manifest = work / 'manifest.json'
                if created and manifest.is_file():
                    try:
                        data = json.loads(manifest.read_text())
                        if not isinstance(data,dict): raise ValueError('Manifest must be an object')
                        if job.get('molecule_snapshot'):
                            data.update(molecule_id=job['molecule_id'], molecule_snapshot=job['molecule_snapshot'])
                        if job.get('molecule_family'):
                            data['molecule_family'] = job['molecule_family']
                        data.update(status=status, error=error, ended_at=self.now())
                        files.atomic_json(manifest, data)
                    except (OSError, ValueError) as exc:
                        status,error='failed',f'Manifest finalization failed: {exc}'
                self.database().update(jid,status=status,stage='complete' if status=='completed' else self.lookup(jid).get('stage','input'),ended_at=self.now(),error=error,
                           reference_eligible=bool(status=='completed' and job.get('run_type')=='aa_only'))
                self.artifact_index(self.lookup(jid), refresh=True)
            finally:
                if worker.lease_file: worker.lease_file.close()
                with self.JOBS_LOCK:
                    self.WORKERS.pop(jid, None)
                    self._release_cpu(jid)
                    # If this was the last worker, a queued rename may apply now. A held `queue` row still counts
                    # as work, so such a rename waits until the whole workspace is idle.
                    self.apply_pending_renames()
                    # The slot this run held is free: a held `queue` row on the same device may start now.
                    self.start_queued()
            rec['status'], rec['error'] = status, error

        try:
            with managed_attempt(record, update=write_job,
                                 running={'stage': 'input', 'started_at': self.now(),
                                          'log': str(log.relative_to(self.DATA.parent))},
                                 on_exit=finish_job):
                if worker.cancel.is_set():
                    raise workflow.Cancelled('Cancelled by user')
                if in_place:
                    if not work.is_dir(): raise FileNotFoundError(f'Existing run directory is missing: {work}')
                    created = True
                else:
                    work.mkdir(parents=True, exist_ok=False)
                    created = True
                if job.get('layout_version') == 2: (work/'logs').mkdir(exist_ok=True)
                worker.run_dir = work
                worker.lease_file = self.lease(work/'.worker.lock')
                with self.JOBS_LOCK:
                    cpu_pinoffset = self._cpu_allocation(job)['offset']
                if not in_place:
                    files.atomic_json(work/'manifest.json', {'id': jid, 'status': 'running', 'stages': [], **{k:job[k] for k in ('run_type','workflow_version','protocol_version','stage_plan','reference_run_id','shared_reference','molecule_id','molecule_family','molecule_snapshot','composition_id','composition_snapshot_sha256') if k in job}})
                if job.get('molecule_snapshot') and not in_place:
                    aa_molecules.verify_selection(self.ROOT/'molecules', job['molecule_snapshot'])
                aa_only=job.get('run_type')=='aa_only'
                resuming = in_place
                if resuming:
                    readiness = {'ready': True}
                else:
                    readiness = protocol.adapter_for(protocol.run_type_of(job)).readiness({
                        'molecule_id': job.get('molecule_id') or job.get('detergent'),
                        'molecule_family': job.get('molecule_family') or (job.get('molecule_snapshot') or {}).get('family'),
                        'molecule_root': self.ROOT / 'molecules', 'method': job.get('method'),
                        'profile': job.get('profile', 'standard'), 'mapping_candidate': job.get('mapping_snapshot'),
                        'mapping_snapshot': job.get('mapping_snapshot'),
                        'composition_id': job.get('composition_id'), 'root': self.ROOT,
                        'protein': job.get('protein'), 'template': job.get('template'),
                        'settings': job.get('settings') or {},
                        'parameterization': job.get('parameterization'),
                        'molecule_snapshot': job.get('molecule_snapshot'), 'runs_root': self.RUNS,
                        'solute_root': (job.get('settings') or {}).get('solute_root'),
                        'project_root': str(self.ROOT)})
                prepare_metadata = features.prepare_for(job.get('run_type'))
                if not readiness['ready']:
                    raise ValueError('; '.join(readiness['blockers']))
                source_id = None if in_place else job.get('reference_run_id')
                source_lease = self.lease(self.RUNS/source_id/'.worker.lock') if source_id else None
                try:
                    if not in_place and prepare_metadata is not None:
                        # A feature's run type states the arguments its own adapter's `prepare` takes; the CG kwargs
                        # below describe a molecule and are not a shape every run type shares.
                        protocol.adapter_for(job.get('run_type')).prepare(work, prepare_metadata(job, self.ROOT))
                    elif not in_place:
                        # The same door the feature branch above uses. The run type's own prepare now owns the stage
                        # directory, the `inputs/` copy and the manifest, and applies its own settings dialect -- the
                        # coordinator used to filter the settings and assemble the arguments before calling into the
                        # orchestrator, which put a run type's vocabulary in the queue.
                        protocol.adapter_for(protocol.run_type_of(job)).prepare(work, {
                            'detergent': job.get('detergent'), 'profile': job.get('profile', 'standard'),
                            'settings': job.get('settings') or {},
                            'mapping_candidate': job.get('mapping_snapshot'),
                            'molecule_snapshot': job.get('molecule_snapshot'),
                            'molecule_root': self.ROOT / 'molecules',
                            'molecule_id': job.get('molecule_id') or job.get('detergent'),
                            'molecule_family': job.get('molecule_family') or (job.get('molecule_snapshot') or {}).get('family'),
                            'composition_id': job.get('composition_id'),
                            'parameterization': job.get('parameterization'),
                            'runs_root': self.RUNS,
                            **({'shared_reference': job['shared_reference'], 'reference_root': self.RUNS}
                               if job.get('shared_reference') else {})})
                finally:
                    if source_lease: source_lease.close()
                prepared = json.loads((work/'manifest.json').read_text())
                if job.get('molecule_snapshot'):
                    if aa_only:
                        # A prepared run names its inputs by reference, and this verifies the record before a stage
                        # reads bytes the run did not write.
                        run_inputs.verify_manifest(work, prepared)
                    elif (job.get('run_type') == 'cg'
                          and (job.get('parameterization') or {}).get('kind', 'revision') == 'revision'
                          and not job.get('shared_reference')):
                        # Only a revision-kind CG run consumes an AA reference. A reference or composition run
                        # carries its own coordinates and topology.
                        raise ValueError('CG run is missing its shared AA reference')
                    prepared.update(molecule_id=job['molecule_id'], molecule_snapshot=job['molecule_snapshot'])
                    if job.get('molecule_family'):
                        prepared['molecule_family'] = job['molecule_family']
                if job.get('composition_id'):
                    prepared.update(composition_id=job['composition_id'])
                    if job.get('composition_snapshot_sha256'):
                        prepared['composition_snapshot_sha256'] = job['composition_snapshot_sha256']
                prepared.update(id=jid, status='running', started_at=self.now(),run_type=protocol.run_type_of(job),workflow_version=job.get('workflow_version','aa-cg-v2'))
                if job.get('shared_reference'):prepared['settings']=job['settings']
                files.atomic_json(work/'manifest.json', prepared)
                def stage_changed(name, entry):
                    if worker.cancel.is_set():
                        raise workflow.Cancelled('Cancelled by user')
                    self.database().update(jid, stage=name, command=' '.join(entry['command']))
                workflow.run(work, log, execute=worker.execute, on_stage=stage_changed,
                             pinoffset=cpu_pinoffset)
                # An AA-to-CG run used to be able to stop itself here after the fit ("fit only") and record the
                # topology it produced as a reusable bonded state. Fitting is the run type's own now (D1): the
                # run's fit is its stage 3 record -- `3_initial_CG/{final_itp}`, `*_ff_inter.itp` and
                # `bonded_fit.json` -- and nothing about the fit is a per-run choice, so neither the stop nor the
                # state write has a caller left.
                if aa_only:aa_references.verify(work,molecule_snapshot=job['molecule_snapshot'])
        except Exception as exc:
            # The lifecycle has already recorded the failure; the run log line is this site's own.
            if created:
                with log.open('a') as fp:
                    fp.write(f'\nRun failed: {exc}\n')
            self._auto_resume(jid, record)


    def create_job(self, detergent, method, label='', retry_of=None, profile='standard', settings=None, reference_run_id=None, mapping_candidate=None, mapping_snapshot=None, temporary_validation=False, molecule_id=None, molecule_snapshot=None, run_type=None, composition_id=None, protein=None, template=None, settings_preset=None, parameterization=None, molecule_family=None):
        try:
            admission.validate_run_type({'run_type': run_type, 'composition_id': composition_id,
                                         'molecule_id': molecule_id, 'molecule_family': molecule_family,
                                         'molecule_snapshot': molecule_snapshot,
                                         'reference_run_id': reference_run_id, 'mapping_candidate': mapping_candidate,
                                         'mapping_snapshot': mapping_snapshot,
                                         'method': method, 'parameterization': parameterization,
                                         **(settings or {})})
        except ValueError as exc:
            raise InvalidRequest(str(exc))
        # An unnamed run gets the panel's own suggestion, derived here so an API caller that posts no label is
        # not left with a run that has none. The settings are the ones the run will use, so the length is the
        # length the manifest will state.
        if not str(label or '').strip():
            label = generated_label(molecule_id or detergent, run_type, settings, profile, protein=protein)
        settings_preset = preset_record(settings_preset)
        if run_type=='aa_only':
            if molecule_snapshot:
                try:aa_molecules.verify_selection(self.ROOT/'molecules',molecule_snapshot)
                except (OSError,ValueError) as exc:raise RunConflict(str(exc))
            if molecule_family:
                try: aa_molecules.validate_family(molecule_family)
                except ValueError as exc: raise InvalidRequest(str(exc))
            job=self.aa_job_record(molecule_id or detergent,label,settings,snapshot=molecule_snapshot,
                                   profile=profile,family=molecule_family)
            job.update(retry_of=retry_of,settings_preset=settings_preset)
            return self.admit_jobs([job],job)
        # The CG run type's parameterization kind decides whether it consumes a shared AA reference. Only the
        # `revision` kind does: a published reference and a composition carry their own coordinates and topology.
        parameterization = dict(parameterization) if isinstance(parameterization, dict) else {}
        if run_type == 'cg':
            parameterization.setdefault('kind', 'revision')
            if parameterization['kind'] == 'revision':
                parameterization.setdefault('starting_coordinates', 'stored')
                mapping_candidate = (mapping_candidate or parameterization.get('mapping_candidate')
                                     or parameterization.get('mapping'))
                if not parameterization.get('mapping_candidate') and mapping_candidate:
                    parameterization['mapping_candidate'] = mapping_candidate
            if parameterization['kind'] == 'reference':
                # The entry is a choice of the sugar adapter, carried in settings where its readiness reads it.
                settings = {**(settings or {}),
                            'sugar_entry': parameterization.get('sugar_entry') or (settings or {}).get('sugar_entry', 'SUCR')}
            if parameterization['kind'] == 'composition' and not composition_id:
                composition_id = parameterization.get('composition_id')
        shared = run_type == 'cg' and parameterization.get('kind') == 'revision'
        # A composition's molecule is the saved CG model itself, not an `molecules/` folder: its `molecule_id` is the
        # composition record's id, and the composition adapter is what validates the binding. An imported CG model
        # likewise carries its own topology and coordinates and only names the catalogue molecule it is attached to.
        # Reading either through the atomistic catalogue would refuse a well-formed run as a missing AA molecule.
        composition_model = run_type == 'cg' and parameterization.get('kind') in ('composition', 'imported')
        if shared and molecule_id is None:
            molecule_id = detergent
        if molecule_id is not None:
            try:
                aa_molecules.validate_id(molecule_id)
                if molecule_family:
                    aa_molecules.validate_family(molecule_family)
            except ValueError as exc: raise InvalidRequest(str(exc))
            if not composition_model:
                try:
                    # A retry or clone stays on the family its record pinned; only a fresh selection may choose.
                    family = ((molecule_snapshot or {}).get('family') or molecule_family)
                    selected = aa_molecules.selection(self.ROOT/'molecules', molecule_id, family=family)
                    if molecule_snapshot and selected != molecule_snapshot:
                        raise ValueError('Molecule files changed; clone with a fresh selection instead')
                    molecule_snapshot = selected
                except (OSError, ValueError) as exc: raise RunConflict(str(exc))
        if mapping_snapshot is not None:
            mapping_snapshot = cg.draft_model.load(mapping_snapshot, molecule_root=self.ROOT / 'molecules')
        elif mapping_candidate:
            if not isinstance(mapping_candidate, str): raise InvalidRequest('Mapping candidate must be a saved filename')
            try:
                context = (mapping_context.build_context(self.ROOT / 'molecules', molecule_snapshot['id'],
                                                         molecule_snapshot.get('family'))
                           if molecule_snapshot else None)
                mapping_snapshot = cg.draft_model.load(
                    mappings.get(mapping_candidate, context=context),
                    molecule_root=self.ROOT / 'molecules',
                )
            except FileNotFoundError: raise InvalidRequest('Selected mapping is unavailable; refresh the candidate list')
        # A mapping's beads were placed on one parametrization family; the run must read that geometry, not whatever
        # another family holds. The mapping's own snapshot decides, and the job records the family it used.
        if mapping_snapshot is not None and molecule_id is not None and not composition_model:
            bound = (mapping_snapshot.get('molecule_snapshot') or {}).get('family')
            if bound and (molecule_snapshot or {}).get('family') != bound:
                try:
                    molecule_snapshot = aa_molecules.selection(self.ROOT / 'molecules', molecule_id, family=bound)
                except (OSError, ValueError) as exc:
                    raise RunConflict(str(exc))
        # A run used to be able to name a fitted bonded state and reuse it instead of fitting (`bonded_state_id`
        # with `bonded_intent='reuse_state'`), which is what the three refusals here protected: the state had to
        # exist, had to belong to the selected mapping, and had to be complete. Fitting is a property of the run
        # type rather than a per-run choice (D1), so nothing can be handed to a run any more and there is nothing
        # left to refuse. `models/bonded` keeps the states and their own compatibility checks untouched: they are
        # still fitted, edited and compared in the Bonded workspace.
        adapter = protocol.adapter_for(run_type)
        if run_type == 'cg':
            settings = adapter.normalize_settings(settings, profile, parameterization=parameterization)
        else:
            settings = adapter.normalize_settings(settings, profile)
        tweak = features.create_settings_for(run_type)
        if tweak is not None:
            settings = tweak(settings, {'protein': protein, 'template': template,
                                        'mapping_snapshot': mapping_snapshot, 'settings': settings})
        reference_snapshot=None
        expected_reference=None
        if shared:
            # The AA reference is the revision's own, never a new AA parent job. The revision records the run it was
            # fitted against and that run's digests, and this verifies both: a revision pointing at a reference that
            # changed under it is refused here rather than three stages in.
            try:
                chosen = cg.chosen_revision(mapping_snapshot, parameterization.get('revision'))
            except KeyError as exc:
                raise InvalidRequest(str(exc)) from None
            recorded_reference = (chosen or {}).get('aa_reference') or {}
            if parameterization.get('revision') is None and chosen is not None:
                parameterization['revision'] = chosen['revision']
            if not recorded_reference.get('run_id'):
                raise SourceUnavailable('The chosen parameterization records no AA reference to reuse')
            reference_run_id = recorded_reference['run_id']
            # A revision pins the edition when it has one (the named identity). `reference_edition` is the spelling
            # the store migration stamps, `edition` the one a fit writes, and `reference_sha256` the legacy digest
            # `resolve` now refuses -- kept as the last fallback so that refusal names the pin it was handed. A
            # revision that records none of the three has no pin at all, which is refused here rather than read as
            # "whatever the reference holds today".
            expected_reference = recorded_reference.get('reference_edition')
            if expected_reference is None:
                expected_reference = recorded_reference.get('edition')
            if expected_reference is None:
                expected_reference = recorded_reference.get('reference_sha256')
            if expected_reference is None:
                raise SourceUnavailable('The chosen parameterization revision records no AA reference edition to pin')
            try:
                _,reference_snapshot=aa_references.resolve(self.RUNS,reference_run_id,expected_reference,
                                                           molecule_snapshot=molecule_snapshot)
                if self.lookup(reference_run_id).get('status')!='completed':raise ValueError('AA source must be completed')
            except (OSError,ValueError) as exc:raise SourceUnavailable(str(exc))
            reference_edition = reference_snapshot.get('edition')
            if reference_edition is None:
                raise SourceUnavailable('The shared AA reference publishes no edition to pin')
        elif reference_run_id:
            raise SourceUnavailable('CG runs require a shared AA reference')
        question = features.readiness_for(run_type)
        if question is not None:
            # A feature's run type is checked by its own adapter: asking the CG adapter about a protein-detergent
            # build is how a pdc job used to be refused.
            ready = question({'protein': protein, 'template': template, 'molecule_id': molecule_id or detergent,
                              'molecule_family': molecule_family or (molecule_snapshot or {}).get('family'),
                              'method': method, 'profile': profile, 'mapping_snapshot': mapping_snapshot,
                              'mapping_candidate': mapping_snapshot,
                              'parameterization': parameterization,
                              'settings': settings or {}, 'molecule_root': self.ROOT / 'molecules',
                              'solute_root': (settings or {}).get('solute_root')}, self.ROOT)
        else:
            ready = adapter.readiness({'molecule_id': molecule_id or detergent, 'method': method,
                                       'molecule_family': molecule_family or (molecule_snapshot or {}).get('family'),
                                       'profile': profile, 'mapping_candidate': mapping_snapshot,
                                       'molecule_snapshot': molecule_snapshot,
                                       'molecule_root': self.ROOT / 'molecules', 'runs_root': self.RUNS,
                                       'composition_id': composition_id, 'settings': settings or {},
                                       'parameterization': parameterization})
        if not ready['ready']:
            raise RunConflict('; '.join(ready['blockers']))
        job = {'id': uuid.uuid4().hex[:12], 'detergent': detergent, 'method': method, 'label': str(label)[:160],
               'status': 'queued', 'stage': 'queued', 'created': self.now(), 'retry_of': retry_of, 'profile': profile, 'settings': settings, 'reference_run_id': reference_run_id, 'scientifically_validated': False, 'temporary_validation': bool(temporary_validation),
               'settings_preset': settings_preset}
        # What the run will fit is the mapping it was given; no bonded state and no intent ride on the record any
        # more (D1). A run that finds one in an old payload simply ignores it, which is where the retired pair of
        # controls now leads.
        # The run type has to be on the record before the worker starts: everything downstream -- readiness, the
        # stage plan, which adapter writes the run -- is chosen by it, and a job that only carries a method is read
        # as a CG run by the adapter that answers about methods.
        job['run_type'] = run_type
        if run_type in ('cg', 'transfer'):
            job['parameterization'] = parameterization
        if protein is not None:
            job['protein'] = protein
        if template is not None:
            job['template'] = template
        if mapping_snapshot is not None:
            job.update(mapping_candidate=mapping_snapshot.get('file'), mapping_snapshot=mapping_snapshot)
        if molecule_snapshot is not None:
            job.update(molecule_id=molecule_snapshot['id'], molecule_snapshot=molecule_snapshot,
                       molecule_family=molecule_snapshot.get('family'))
        elif composition_model and molecule_id is not None:
            # A composition's molecule is its own record, so there is no snapshot to store beside it; the id is kept
            # so a retry, a clone and the run's own reader name the same model.
            job['molecule_id'] = molecule_id
        job.update(layout_version=2)
        # A run created as part of a protocol family carries its role and the family links on the row, so the Runs
        # list, the run view and the retention rules read them without opening any run type's settings dialect. The
        # names are the settings builder's: a run type with no family never sets them, and a single run stays a row
        # with no role at all. Whether a role is legal is that run type's business, not the engine's.
        role = settings.get('protocol_role') if isinstance(settings, dict) else None
        if role:
            job.update({key: settings[key] for key in ROLE_FIELDS if key in settings})
        # The stage plan and the workflow version belong to the run's own type. Stamping every job that reaches here
        # as a CG run is why a protein-detergent job was answered by the CG adapter's readiness check -- which knows
        # only the methods it fits -- and refused as "not connected to an executable workflow".
        if job['run_type'] == 'cg':
            job.update(workflow_version=f"cg-{parameterization.get('kind', 'revision')}-v1",
                       stage_plan=[stage.name for stage in adapter.stages({'parameterization': parameterization})])
        else:
            # A run type's role can decide its plan (a replica runs one production stage), so the normalised
            # settings are what the plan is asked for; a run type that ignores metadata keeps its plan unchanged.
            job.update(workflow_version=f"{job['run_type']}-v1",
                       stage_plan=[stage.name for stage in protocol.adapter_for(job['run_type']).stages(
                           {'settings': settings})])
        if shared:
            # A CG run reuses a published AA reference; it never creates one, so there is no waiting job and no AA
            # parent to admit. The reference was resolved and verified above, so the job pins the edition it consumed
            # -- never the digest map, which is published evidence a reader cannot use as a pin.
            job['shared_reference']={'source_run_id':reference_run_id,'edition':reference_edition}
            return self.admit_jobs([job],job)
        with self.JOBS_LOCK:
            source_id = reference_run_id
            required = 2*resources.usage(self.RUNS/source_id) if source_id else 0
            return self._admit_rows([job], job, required=required, claim=True)


    def create_replicas(self, seed_jid, count, ns, *, automatic_analyses=(), family_analyses=()):
        """Create `count` production-only replicas from one completed seed run.

        A seed run is a checkpoint, not a measurement: the replicas copy its start files in their own `prepare` and
        differ only in the fresh velocities each records (`replica_seed`). The rows are built here and queued one at a
        time: the first starts if its device has room, every other row is stored held (`gpu_queue`) and `start_queued`
        starts it when the previous one releases the device. Nothing is re-validated as a build -- the replica's own
        prepare owns the files -- and the seed row is read, never written. The family shares the seed's settings
        except the role and the links; `gpu_sharing` is `queue` so a family never stampedes one GPU.
        """
        count = _bounded_number(count, 'Replica count', 2, 20)
        if not isinstance(count, int):
            raise InvalidRequest('Replica count must be a whole number between 2 and 20')
        ns = _bounded_number(ns, 'Replica length (ns)', 1, 10000)
        with self.JOBS_LOCK:
            seed = self.lookup(seed_jid)
            if seed.get('protocol_role') != 'seed':
                raise RunConflict('Only a seed run can start replicas')
            if seed.get('status') != 'completed':
                raise SourceUnavailable('The seed run must be completed before its replicas can start')
            if not self.run_path(seed).is_dir():
                raise SourceUnavailable('The seed run directory is missing; its start files cannot be copied')
            run_type = protocol.run_type_of(seed)
            adapter = protocol.adapter_for(run_type)
            base = dict(seed.get('settings') or {})
            try:
                # The family's velocity seeds are consecutive from the seed's own: a seed that named none starts at
                # 101, which is what the panel shows, and each replica's value is distinct and recorded.
                velocity = int(base.get('seed') or 100)
            except (TypeError, ValueError):
                velocity = 100
            label = str(seed.get('label') or seed_jid)
            rows = []
            for index in range(1, count + 1):
                settings = {**base, 'protocol_role': 'replica', 'seed_run_id': seed_jid, 'replica_index': index,
                            'replica_count': count, 'replica_seed': velocity + index, 'replica_ns': ns,
                            'gpu_sharing': 'queue'}
                row_label = f'{label} r{index}'
                # The suffix has to survive the name's own cap, or every replica of a long-labelled seed would ask
                # for one name (the store does not hold the siblings yet while the family is being built).
                name_label = f'{label[:run_names.MAX - 4]} r{index}'
                row = {'id': self._claim_name(name_label), 'label': str(row_label)[:160],
                       'detergent': seed.get('detergent'), 'method': seed.get('method'),
                       'status': 'queued', 'stage': 'queued', 'created': self.now(),
                       'profile': seed.get('profile', 'standard'), 'settings': settings, 'run_type': run_type,
                       'workflow_version': seed.get('workflow_version') or f'{run_type}-v1',
                       'layout_version': seed.get('layout_version', 2),
                       'stage_plan': [stage.name for stage in adapter.stages({'settings': settings})],
                       'scientifically_validated': False, 'temporary_validation': False, 'reference_eligible': False,
                       'automatic_analyses': list(automatic_analyses),
                       **{key: settings[key] for key in ROLE_FIELDS}}
                for key in ('molecule_id', 'molecule_family', 'molecule_snapshot', 'protein', 'template', 'mapping_candidate',
                            'mapping_snapshot', 'composition_id', 'composition_snapshot_sha256', 'reference_run_id'):
                    if seed.get(key) is not None:
                        row[key] = seed[key]
                rows.append(row)
            first = rows[0]
            self._admit_rows(rows, first, siblings=True)
            if family_analyses:
                # The seed names the analyses its completed family owes; the analysis coordinator reads this list
                # when the last replica's own analyses settle, so the engine never spells a pdc kind.
                self.database().update(seed_jid, family_analyses=list(family_analyses))
        return rows


    def aa_job_record(self, molecule_id,label,settings,snapshot=None,profile='standard',family=None):
        try:
            aa_molecules.validate_id(molecule_id)
            family = ((snapshot or {}).get('family') or family)
            selected=snapshot or aa_molecules.selection(self.ROOT/'molecules',molecule_id,run_type='aa_only',family=family)
            settings=aa.normalize_settings(settings,profile)
            if not snapshot:
                ready=aa.readiness(self.ROOT/'molecules',molecule_id,family=family)
                if not ready['ready']:raise ValueError('; '.join(ready['blockers']))
        except (ValueError,OSError) as exc:raise RunConflict(str(exc))
        return {'id':uuid.uuid4().hex[:12],'detergent':molecule_id,'molecule_id':molecule_id,
                'molecule_family':selected.get('family'),'molecule_snapshot':selected,
                'method':'gromacs','run_type':'aa_only','workflow_version':aa.VERSION,'protocol_version':aa.VERSION,
                'stage_plan':[name for name,_ in aa.STAGES],'label':str(label)[:160],
                'status':'queued','stage':'queued','created':self.now(),'settings':settings,'profile':profile,
                'layout_version':2,'scientifically_validated':False,'reference_eligible':False,'settings_preset':None}


    def _claim_name(self, label):
        """The run's name, from its label, unique casefolded among the live and the retired names.

        The caller holds JOBS_LOCK, which is what makes the probe-then-insert atomic: two creates of one label cannot both
        read the name free. A collision is not an error -- a retry or a clone of the same label is expected to collide -- it
        is the next free suffix.
        """
        return run_names.unique(label, self.database().name_taken)


    def rename_job(self, jid, new):
        """Rename one run's identity under the job lock, or queue the rename while the workspace is busy.

        The lock is the whole reason this is here rather than in the route: a rename must not race a create, a
        delete, a resume or its own queue. The move itself -- directory, row, cross-references, retirement -- is the
        one service `execution.rename`, and its refusals are what a caller sees. A busy workspace is not refused: the
        request is `precheck`ed (every permanent refusal still answers now) and stored on the row as
        `pending_rename`, then applied by `apply_pending_renames` when the last run or analysis lets go. The outcome
        carries the verification warnings the service already measured, so the route does not read the run's records
        a second time.
        """
        with self.JOBS_LOCK:
            self.lookup(jid)
            run_rename.precheck(self.DATA.parent, jid, new)
            if self._rename_busy():
                self.database().update(jid, pending_rename={'name': new, 'requested_at': self.now()})
                return {'queued': True, 'job': self.database().get(jid)}
            return {'queued': False, **run_rename.rename_one(self.DATA.parent, jid, new)}

    def _rename_busy(self):
        """Executing workers and the store's busy statuses.

        A worker that has written its terminal status but is still in its own release path still holds the run's
        files; `run_rename.busy` reads statuses, so the in-memory worker set is the other half of the same rule.
        """
        return bool(self.WORKERS or self.ANALYSIS_WORKERS or self.AWAITING_ANALYSES) or bool(
            run_rename.busy(self.DATA.parent))

    def cancel_pending_rename(self, jid):
        """Clear a queued rename. Returns whether one was queued; a second cancel is a no-op."""
        with self.JOBS_LOCK:
            job = self.lookup(jid)
            if not isinstance(job.get('pending_rename'), dict):
                return False
            self.database().update(jid, pending_rename=None)
            return True

    def apply_pending_renames(self):
        """Apply queued renames once nothing is working.

        Called from the places a worker or analysis lets go, from a delete, and from `ensure_service`: no timer and
        no extra thread, so a queued rename needs no process to keep it alive. `rename_one` runs its own full check
        again; a refusal that appeared while the queue waited (the name was taken, the directory vanished) is
        recorded on the marker instead of thrown at the release path that happened to drain it.
        """
        with self.JOBS_LOCK:
            try:
                if self._rename_busy():
                    return
                store = self.database()
                queued = [job for job in store.all() if isinstance(job.get('pending_rename'), dict)]
                for job in sorted(queued, key=lambda row: str(row['pending_rename'].get('requested_at') or '')):
                    marker, old, name = job['pending_rename'], job['id'], job['pending_rename'].get('name')
                    if not isinstance(name, str) or not name or marker.get('error'):
                        continue
                    if name == old:
                        store.update(old, pending_rename=None)
                        continue
                    try:
                        run_rename.rename_one(self.DATA.parent, old, name)
                    except (run_rename.RenameRefused, run_rename.RenameBlocked) as exc:
                        store.update(old, pending_rename={**marker, 'error': str(exc)})
                    # On success `rename_one` already dropped the marker from the renamed row.
            except Exception:
                # A release path must not fail because a queued rename could not be drained: the marker stays and
                # the next release, startup or request tries again. The service's own refusals are handled above.
                pass

    def _admit_rows(self, records, first, *, required=0, claim=False, siblings=False):
        """Admit, store and start a batch of new rows under the one lock.

        `required` is the bytes the source copies will need, `claim` names the rows from their labels, and
        `siblings` marks every row after the first as waiting for the same device. Returns `first`.
        """
        with self.JOBS_LOCK:
            if claim:
                for record in records:
                    record['id'] = self._claim_name(record.get('label'))
            self.admit_device(first)
            if required > self.limits()['max_run_bytes']:
                raise CapacityFull('Source copies exceed the per-run storage limit')
            resources.admit(self.storage_report(),
                            len(self.WORKERS) + len(self.ANALYSIS_WORKERS) + len(records) - 1, required)
            held = self._hold_for_gpu(first)
            if not held:
                self._cpu_allocation(first)
            if siblings:
                for row in records[1:]:
                    row['gpu_queue'] = {'device': self.device_of(row), 'devices': list(self.devices_of(row)),
                                        'requested_at': self.now()}
            try:
                self.database().insert_many(records)
            except Exception:
                if not held:
                    self._release_cpu(first['id'])
                raise
            if not held:
                try:
                    self._start_run(first['id'])
                except Exception:
                    self._release_cpu(first['id'])
                    raise
        return first


    def admit_jobs(self, records, first):
        return self._admit_rows(records, first, claim=True)


    def manifest_data(self, job):
        """The run's manifest, read through the run's own path and the shared cache."""
        return self.MANIFEST_CACHE.read(self.run_path(job)/'manifest.json')


    def automatic_analyses(self, jid):
        """The kinds a run queues for itself when it stops: its run type's own defaults.

        The list is a facet of the kind table rather than a list kept here. `kinds.default_for(run_type)` is the run
        type's own, which is where an AA-to-CG run's `dihedral-fit` and `bonded-cross-check` come from (D5): they
        read stages 2 and 3 only, so they are available the moment the fit is. A `pdc` run owes its structure, its
        interaction energy and the core trajectory overview, so the Complexes tab has its three records without
        anyone pressing a button. A run type with no defaults of its own still runs its stages; it simply owes no
        analysis.

        A record that names no run type gets nothing: this run type's defaults are not every run's, and a record
        that cannot say what it is does not get to claim them.
        """
        job = self.lookup(jid)
        run_type = job.get('run_type')
        wanted = list(kinds.default_for(run_type)) if run_type else []
        # A row may name analyses its own kind does not default to: a replica owes the structure record the
        # convergence analysis over its family reads. The list is the feature's; this only merges it, so a row that
        # names none still gets its run type's defaults.
        for name in job.get('automatic_analyses') or []:
            if name not in wanted:
                wanted.append(name)
        return wanted





    def delete_job(self, jid):
        with self.JOBS_LOCK:
            job = self.lookup(jid)
            if job['status'] not in ('completed', 'failed', 'cancelled','blocked'):
                raise RunConflict('Only completed, failed, or cancelled runs can be deleted')
            if jid in self.WORKERS or any(key[0] == jid for key in list(self.ANALYSIS_WORKERS)):
                raise RunBusy('This run still has an active worker')
            self._refuse_delete_dependents(jid)
            if self.externally_busy(job):
                # A detached stage subprocess from an earlier coordinator still owns the run's files and may still be
                # working. The request is recorded on the row and applied by `apply_pending_deletes` once the lease is
                # released; the marker also keeps automatic resume from starting the run again.
                marker = {'requested_at': self.now()}
                self.database().update(jid, pending_delete=marker)
                return {'deleted': False, 'queued': True, 'pending_delete': marker}
            try:
                self._delete_run(job)
            except (OSError, ValueError) as exc:
                raise RunConflict(f'Run cleanup failed; the run record is retained for retry: {exc}')
            self.apply_pending_renames()
        return {'deleted': jid}

    def _refuse_delete_dependents(self, jid):
        """Refuse a deletion that would strand retained replicas or consumers of this run."""
        # A replica's start files are its own copies, so the seed's directory is not what the family reads; the
        # family panel and the provenance link are. Deleting the seed would leave rows naming a run that no
        # longer exists, so the replicas go first -- the same retained-consumer rule as a pinned AA source.
        others = [other for other in self.database().all() if other.get('id') != jid]
        replicas = sorted(other['id'] for other in others if other.get('seed_run_id') == jid)
        if replicas:
            raise DependencyRetained('This seed still has replica runs; delete the replicas first: '
                                     + ', '.join(replicas[:5]) + (', ...' if len(replicas) > 5 else ''))
        dependent = next((other['id'] for other in others if other.get('reference_run_id') == jid), None)
        if dependent is not None:
            raise RunConflict(f'Run {dependent} depends on this source; delete its consumers first')

    def _delete_run(self, job):
        """Remove one terminal run's directory, log and record, refusing any retained dependents."""
        jid = job['id']
        self._refuse_delete_dependents(jid)
        # Keep the record visible if filesystem cleanup fails, so deletion can be retried.
        run_dir = self.run_path(job)
        log = self.log_path(job)
        if run_dir.is_symlink():
            raise RunConflict('Refusing to delete a run directory that is a symbolic link')
        def cleanup():
            if run_dir.exists():
                with self.lease(run_dir/'.worker.lock'):
                    shutil.rmtree(run_dir)
            log.unlink(missing_ok=True)
        self.database().delete_with_cleanup(jid, cleanup)

    def apply_pending_deletes(self):
        """Delete queued runs once their external worker lease and any other holder is gone.

        A delete requested while a detached stage subprocess still holds the run's lease is stored on the row as
        `pending_delete`, and the marker also keeps `_auto_resume` from starting that run again. Once the lease is
        released this performs the deletion through the same `_delete_run` path a direct delete uses; a permanent
        refusal (a retained consumer that appeared meanwhile, or a filesystem failure) is recorded on the marker.
        """
        with self.JOBS_LOCK:
            try:
                store = self.database()
                queued = [job for job in store.all() if isinstance(job.get('pending_delete'), dict)]
                for job in sorted(queued, key=lambda row: str(row['pending_delete'].get('requested_at') or '')):
                    jid = job['id']
                    if jid in self.WORKERS or any(key[0] == jid for key in list(self.ANALYSIS_WORKERS)):
                        continue
                    if self.externally_busy(job):
                        continue
                    try:
                        self._delete_run(job)
                    except (RunConflict, DependencyRetained, OSError, ValueError) as exc:
                        store.update(jid, pending_delete={**job['pending_delete'], 'error': str(exc)})
                    else:
                        self.apply_pending_renames()
            except Exception:
                # A release path must not fail because a queued delete could not be drained: the marker stays and the
                # next release, startup or request tries again.
                pass


    def cancel_job(self, jid):
        with self.JOBS_LOCK:
            job = self.lookup(jid)
            if job['status'] in ('cancelled', 'cancelling'):
                return job, 200
            worker = self.WORKERS.get(jid)
            if worker is None and self.held_for_gpu(job):
                # A run waiting for a device has no worker to signal, so cancellation is the record's own move: it ends
                # here, and `start_queued` cannot pick it up afterwards because the row is no longer queued.
                return self.database().update(jid, status='cancelled', stage='queued', ended_at=self.now(),
                                              error='Cancelled while waiting for a free GPU', gpu_queue=None), 200
            if worker is None or job['status'] not in ('queued', 'running'):
                raise RunBusy('This server does not own an active worker for this run')
            # Persist the request before acknowledgement by the worker.
            self.database().update(jid, status='cancelling')
            worker.cancel.set()
            return self.lookup(jid), 202
