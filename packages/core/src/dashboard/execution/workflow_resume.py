"""Resumable and continue-in-place workflow state split out of `workflow.py`.

The stage contract (`stage_definitions`) and the resolved plan (`plan_for`) are looked up through the `workflow`
module at call time so monkeypatching them there still drives these helpers; `workflow` re-exports every name here.
"""
from __future__ import annotations

import datetime
import json
import os
import shutil
from pathlib import Path, PurePosixPath

from .. import files


def stage_root(run_dir):
    """Where a run keeps its stage directories: `stages/`, and only that.

    The legacy fallback (`stages/` when present, else the run root) was the one rule that let pdc and osmotic write
    stage directories at the run root. Every run now has `stages/`, and a run without it is refused rather than
    guessed at -- a reader that silently takes the run root for an execution root is how the two layouts stayed
    indistinguishable.
    """
    run_dir = Path(run_dir)
    stages = run_dir / 'stages'
    if run_dir.is_symlink() or stages.is_symlink():
        raise ValueError('Execution directories must not be symbolic links')
    if not stages.is_dir():
        raise ValueError(f'{run_dir} has no stages/ directory')
    return stages


def resumable_stages(run_dir, metadata=None):
    if metadata is None:
        try:
            metadata = json.loads((run_dir / 'manifest.json').read_text())
        except (ValueError, OSError): return []
    data = metadata
    if not isinstance(data,dict): return []
    from . import workflow
    choices = []
    for name, _ in workflow.stage_definitions(data)[0]:
        entry = next((e for e in reversed(data.get('stages', [])) if isinstance(e,dict) and e.get('name') == name), {})
        # A skipped stage is a completed part of the prefix but has no directory to resume into, so it is never offered
        # as a start -- and it does not end the prefix: stopping there would make every later stage unreachable. Every
        # other stage is offered before the prefix is tested, which is what keeps a run whose first stage never ran
        # resumable from the start.
        if entry.get('status') != 'skipped': choices.append(name)
        if entry.get('status') not in ('completed', 'reused', 'skipped'): break
    return choices


def _stopped_stage(metadata):
    """The first stage in the run's plan that is not completed, reused or skipped.

    A stage the run's own prepare ruled out (`skipped_stages`) counts as skipped even when it never reached the
    manifest, so a failed run whose first unfinished stage is one that will never run still names the stage that
    stopped it.
    """
    if not isinstance(metadata, dict):
        return None
    from . import workflow
    plan = workflow.plan_for(metadata)
    recorded = {}
    for entry in reversed(metadata.get('stages') or []):
        if isinstance(entry, dict) and entry.get('name') not in recorded:
            recorded[entry['name']] = entry.get('status')
    skipped = set(metadata.get('skipped_stages') or {})
    for stage in plan:
        if recorded.get(stage.name) in ('completed', 'reused', 'skipped') or stage.name in skipped:
            continue
        return stage
    return None


def continue_plan(run_dir, metadata=None):
    """The stage that stopped and the checkpoint Resume would continue it from, or None.

    The checkpoint is the first existing one the stage's declaration names, spelled relative to the stage directory
    for the record and absolute for the stage that runs it. A stage that resumes itself (`resumes_in_place`) is
    continued with no checkpoint at all, because re-entry is the whole of its resume. None means Resume is not
    offered: no stage is left, its stage directory is missing (a prepare that failed before creating it), or the
    stopped stage declares no checkpoint that exists.
    """
    run_dir = Path(run_dir)
    if metadata is None:
        try:
            metadata = json.loads((run_dir / 'manifest.json').read_text())
        except (OSError, ValueError):
            return None
    if not isinstance(metadata, dict):
        return None
    stage = _stopped_stage(metadata)
    if stage is None:
        return None
    if getattr(stage, 'resumes_in_place', False):
        # A stage that resumes itself still has to exist: a run whose prepare failed before making the stage
        # directory has nothing to re-enter, and offering Resume would start a run the executor refuses.
        try:
            directory = stage_root(run_dir) / Path(stage.relative).parent
        except (OSError, ValueError):
            return None
        if not directory.is_dir():
            return None
        return {'name': stage.name, 'relative': stage.relative, 'checkpoint': None,
                'checkpoint_relative': None, 'resumes_in_place': True}
    declared = getattr(stage, 'checkpoint', None)
    if isinstance(declared, str):
        declared = (declared,)
    if not declared:
        return None
    try:
        directory = stage_root(run_dir) / Path(stage.relative).parent
    except (OSError, ValueError):
        # A run directory without its stages/ tree has nothing for a reader to offer; the view reports that run
        # unrepairable rather than this helper raising out of a page.
        return None
    for candidate in declared:
        if not isinstance(candidate, str) or not candidate:
            continue
        path = directory / candidate
        if path.is_file() and not path.is_symlink():
            return {'name': stage.name, 'relative': stage.relative,
                    'checkpoint': str(path.absolute()),
                    'checkpoint_relative': PurePosixPath(candidate).as_posix(),
                    'resumes_in_place': False}
    return None


def _resume_attempt(run_dir):
    history = Path(run_dir) / 'resume_history'
    history.mkdir(parents=True, exist_ok=True)
    attempts = [int(path.name) for path in history.iterdir() if path.is_dir() and path.name.isdigit()]
    return history / f'{max(attempts, default=0) + 1:04d}'


def _restore_resume_journal(run_dir, journal):
    run_dir = Path(run_dir)
    archive = run_dir / journal['archive']
    root = stage_root(run_dir)
    for relative in reversed(journal.get('created', [])):
        current = root / relative
        if current.is_symlink() or current.is_file():
            current.unlink()
        elif current.is_dir():
            shutil.rmtree(current)
    for item in reversed(journal.get('moved', [])):
        current = root / item['relative']
        saved = archive / 'stages' / item['relative']
        if current.is_symlink() or current.is_file():
            current.unlink()
        elif current.is_dir():
            shutil.rmtree(current)
        if saved.exists():
            current.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(saved), str(current))
    before = archive / 'manifest.before.json'
    if before.is_file():
        restored = run_dir / '.manifest.resume.restore'
        restored.write_bytes(before.read_bytes())
        os.replace(restored, run_dir / 'manifest.json')
    journal_path = run_dir / 'resume_journal.json'
    if journal_path.is_file(): journal_path.unlink()
    if archive.is_dir(): shutil.rmtree(archive)


def recover_resume_journal(run_dir, job=None):
    """Finish or roll back an interrupted in-place resume preparation."""
    run_dir = Path(run_dir)
    journal_path = run_dir / 'resume_journal.json'
    if not journal_path.is_file(): return
    journal = json.loads(journal_path.read_text())
    if journal.get('status') == 'committed' and job and job.get('status') in ('queued', 'running'):
        journal_path.unlink()
        return
    _restore_resume_journal(run_dir, journal)


def prepare_resume_in_place(run_dir, from_stage, analyses=None, finalize=True):
    """Prepare an in-place resume while preserving current stage files and run ID."""
    run_dir = Path(run_dir)
    manifest_path = run_dir / 'manifest.json'
    metadata = json.loads(manifest_path.read_text())
    if from_stage not in resumable_stages(run_dir, metadata):
        raise ValueError('That stage is outside the completed-stage prefix; choose an earlier stage or clone the run')
    from . import workflow
    plan, _, _ = workflow.stage_definitions(metadata)
    names = [name for name, _ in plan]
    start = names.index(from_stage)
    if run_dir.joinpath('resume_journal.json').is_file():
        recover_resume_journal(run_dir, {'status': 'failed'})
    attempt = _resume_attempt(run_dir)
    archive = attempt.relative_to(run_dir)
    if analyses is not None and analyses != metadata.get('analyses', []):
        metadata['analyses'] = analyses
    files.atomic_json(attempt / 'manifest.before.json', metadata)
    files.atomic_json(attempt / 'job.before.json', metadata)
    journal_path = run_dir / 'resume_journal.json'
    journal = {'status': 'preparing', 'archive': str(archive), 'moved': [], 'created': []}
    files.atomic_json(journal_path, journal)
    try:
        root = stage_root(run_dir)
        skipped = set(metadata.get('skipped_stages') or {})
        for name, relative in plan[start:]:
            relative_dir = Path(relative).parent
            source = root / relative_dir
            if source.is_symlink(): raise ValueError(f'{relative_dir}: stage directory must not be symbolic')
            if name in skipped:
                # The run's own prepare decided this stage will not run, so it has no directory to archive or resume.
                continue
            if not source.is_dir():
                raise FileNotFoundError(f'{relative_dir}: current stage directory is missing')
        history = metadata.setdefault('resume_history', [])
        history.append({'attempt': attempt.name, 'from_stage': from_stage, 'status': metadata.get('status'),
                        'stages': metadata.get('stages', []), 'analyses': metadata.get('analyses', []),
                        'archived_at': datetime.datetime.now(datetime.timezone.utc).isoformat()})
        metadata['stages'] = [entry for entry in metadata.get('stages', []) if entry.get('name') in names[:start]]
        metadata['analyses'] = [dict(task, status='superseded', superseded_at=datetime.datetime.now(datetime.timezone.utc).isoformat())
                                for task in metadata.get('analyses', [])]
        metadata.update(status='queued', error=None, ended_at=None, resume_count=metadata.get('resume_count', 0) + 1,
                        resume_from=from_stage, resume_requested_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                        resume_in_place=True)
        files.atomic_json(manifest_path, metadata)
        journal['status'] = 'committed'
        files.atomic_json(journal_path, journal)
        if finalize:
            journal_path.unlink()
        return metadata
    except Exception:
        _restore_resume_journal(run_dir, journal)
        raise


def prepare_continue_in_place(run_dir, analyses=None):
    """Prepare continuing the stopped stage from its checkpoint, keeping its directory and files.

    Resume and Restart differ in one thing here: Restart archives the stages from its boundary, so the stage starts
    from its inputs. Continue keeps the failed stage's directory as it is, removes only its manifest record, and
    records the checkpoint the worker hands that stage. The stage script decides what to skip and appends to what is
    already there; nothing is archived and nothing is deleted.
    """
    run_dir = Path(run_dir)
    manifest_path = run_dir / 'manifest.json'
    metadata = json.loads(manifest_path.read_text())
    plan = continue_plan(run_dir, metadata=metadata)
    if plan is None:
        stage = _stopped_stage(metadata)
        if stage is None:
            raise ValueError('This run has no stage left to continue; use Restart from stage')
        raise ValueError(f'{stage.name} has no checkpoint to continue from; use Restart from stage')
    from . import workflow
    names = [name for name, _ in workflow.stage_definitions(metadata)[0]]
    try:
        start = names.index(plan['name'])
    except ValueError as exc:
        raise ValueError(f'{plan["name"]} is not a stage of this run; use Restart from stage') from exc
    if run_dir.joinpath('resume_journal.json').is_file():
        recover_resume_journal(run_dir, {'status': 'failed'})
    if analyses is not None and analyses != metadata.get('analyses', []):
        metadata['analyses'] = analyses
    now = datetime.datetime.now(datetime.timezone.utc).isoformat()
    metadata['stages'] = [entry for entry in metadata.get('stages', []) if entry.get('name') in names[:start]]
    metadata['analyses'] = [dict(task, status='superseded', superseded_at=now)
                            for task in metadata.get('analyses', [])]
    metadata.update(status='queued', error=None, ended_at=None,
                    resume_count=metadata.get('resume_count', 0) + 1,
                    resume_mode='continue', continue_stage=plan['name'],
                    continue_checkpoint=plan['checkpoint_relative'],
                    resume_from=plan['name'], resume_requested_at=now, resume_in_place=True)
    files.atomic_json(manifest_path, metadata)
    return metadata
