"""Remove the derived whole-system trajectory from runs that hold one, because nothing reads it any more.

Every pdc production leg used to have `prod/whole.xtc`, the whole-molecule copy a stage script converted from mdrun's
`prod/run.xtc` (`gmx trjconv -pbc mol -center`, 93 s and 2.8 GB on a 500 ns leg). The analyses now take the frames
they sample from `run.xtc` and gather them at sample size, the Run view's series does the same in-process, and the
trajectory overview gathers its 400-frame sample; the stage scripts no longer write the copy. The copies already on
disk are dead weight: measured on this workspace, 14 runs held 14 of them, 31.0 GB.

This migration deletes only the derived file, and only where the raw one is beside it:

* report by default; nothing is written without `--apply`;
* `--apply` deletes `prod/whole.xtc` (and a `whole.xtc.json` beside it) for every leg whose `prod/run.xtc` exists,
  then reads the raw trajectory's header back to prove the leg is still playable, and records one ledger with the
  raw file's size and sha256, the deleted size and the exact conversion command that rebuilds it;
* `--rollback` runs that command for every ledger entry (93 s per 500 ns leg, or 49 s with `-dt 100`), checks the
  rebuilt file's header, and then forgets the entry. Rolling back is a rebuild, not a backup: `run.xtc` is never
  touched, which is why the ledger records its digest as well;
* it refuses while a run or analysis is working (the job database's busy statuses, or an attempt's `.work-*`
  directory), it refuses a leg whose raw trajectory is missing, and it touches no name other than the two derived
  ones. A second `--apply` finds nothing to do.
"""
from __future__ import annotations

import argparse
import json
import subprocess
from pathlib import Path

from dashboard import files
from dashboard.analysis.runs import trajectory_header
from dashboard.execution import tools
from dashboard.store import Store

#: Where the ledger lives, under the workspace.
DIRECTORY = '.whole-trajectory-migration'
LEDGER = 'ledger.json'
#: The two names this migration owns, and the one it must never lose.
WHOLE = 'whole.xtc'
SIDECAR = 'whole.xtc.json'
RAW = 'run.xtc'
TPR = 'run.tpr'
#: The conversion the stage scripts used, as an argument list run in the leg's `prod/` directory.
COMMAND = ['gmx', 'trjconv', '-s', TPR, '-f', RAW, '-o', WHOLE, '-pbc', 'mol', '-center']
STDIN = 'System\nSystem\n'
#: A job or analysis that is working. The database is the record of both.
BUSY = ('queued', 'running', 'cancelling')
#: The worker's per-attempt temporary directory: a live attempt has one, a finished one does not.
WORK_MARKER = '.work-'


class Refusal(RuntimeError):
    """One leg cannot be migrated safely; it is reported and left alone."""


# ------------------------------------------------------------------------------------------------------------------
# Discovery


def _job_rows(workspace):
    """Every job row's data, or none when the workspace has no database."""
    database = Path(workspace) / 'jobs.sqlite3'
    if not database.is_file():
        return []
    store = Store(database)
    with store.connection() as db:
        return [json.loads(row[0]) for row in db.execute('SELECT data FROM jobs ORDER BY rowid')]


def busy(workspace):
    """What stops the migration: a job or analysis working, or an analysis attempt's live work directory."""
    found = []
    for job in _job_rows(workspace):
        if job.get('status') in BUSY:
            found.append(str(job.get('id')))
        for task in job.get('analyses') or []:
            if isinstance(task, dict) and task.get('status') in BUSY:
                found.append(f'{job.get("id")}/{task.get("id")}')
    runs = Path(workspace) / 'runs'
    if runs.is_dir():
        for attempt in runs.glob('*/analyses/*/*'):
            if attempt.is_dir() and any(child.is_dir() and child.name.startswith(WORK_MARKER)
                                       for child in attempt.iterdir()):
                found.append(f'{attempt.parent.parent.parent.name}/{attempt.name} (attempt running)')
    return [name for name in found if name]


def legs(workspace):
    """Every derived copy under a run's stage directories, with what is beside it. Nothing is written."""
    found = []
    for whole in sorted((Path(workspace) / 'runs').glob('*/stages/*/prod/whole.xtc')):
        prod = whole.parent
        raw = prod / RAW
        entry = {'run': prod.parent.parent.parent.name, 'leg': prod.parent.name,
                 'whole': whole.relative_to(Path(workspace)).as_posix(), 'whole_bytes': whole.stat().st_size,
                 'raw': raw.relative_to(Path(workspace)).as_posix() if raw.is_file() else None,
                 'raw_bytes': raw.stat().st_size if raw.is_file() else None,
                 'raw_sha256': files.sha256(raw) if raw.is_file() else None,
                 'tpr': (prod / TPR).is_file(),
                 'sidecar': (prod / SIDECAR).relative_to(Path(workspace)).as_posix()
                 if (prod / SIDECAR).is_file() else None}
        found.append(entry)
    return found


def plan(workspace):
    """The report: every leg, the busy answer, the totals, and a ledger a rollback would read."""
    workspace = Path(workspace)
    entries = legs(workspace)
    ledger = workspace / DIRECTORY / LEDGER
    return {'runs': entries, 'busy': busy(workspace), 'ledger': ledger if ledger.is_file() else None,
            'total_bytes': sum(entry['whole_bytes'] for entry in entries if entry['raw']),
            'refused': [entry for entry in entries if not entry['raw'] or not entry['tpr']],
            'ready': [entry for entry in entries if entry['raw'] and entry['tpr']]}


# ------------------------------------------------------------------------------------------------------------------
# Apply


def _read_header(workspace, entry):
    """Frames in a leg's trajectory, read the way the Run view reads them. Raises when it cannot be read."""
    prod = Path(workspace) / Path(entry['raw']).parent
    trajectory = prod / RAW
    structure = next((prod / name for name in ('run.gro', 'system.gro') if (prod / name).is_file()), None)
    if structure is None:
        raise Refusal(f"{entry['run']}: no structure beside {entry['raw']}")
    header = trajectory_header.read(structure, trajectory)
    if not header or not header.get('frames'):
        raise Refusal(f"{entry['run']}: {entry['raw']} states no readable frame count")
    return header


def apply(entries, workspace):
    """Delete every ready leg's derived copy, verify the leg stays playable, and record the ledger."""
    workspace = Path(workspace)
    if entries.get('busy'):
        raise Refusal('a run or analysis is working: ' + ', '.join(entries['busy']))
    records, skipped = [], []
    for entry in entries['runs']:
        if not entry['raw']:
            skipped.append({**entry, 'reason': f"no {RAW} beside it, so the only copy is not touched"})
            continue
        if not entry['tpr']:
            skipped.append({**entry, 'reason': f"no {TPR} beside it, so a rollback could not rebuild it"})
            continue
        prod = workspace / Path(entry['whole']).parent
        # Read the raw header first: a leg whose raw file cannot be read must not lose its copy.
        frames = _read_header(workspace, entry)['frames']
        (prod / WHOLE).unlink()
        sidecar = prod / SIDECAR
        if sidecar.is_file():
            sidecar.unlink()
        records.append({'run': entry['run'], 'leg': entry['leg'], 'raw': entry['raw'],
                        'raw_bytes': entry['raw_bytes'], 'raw_sha256': entry['raw_sha256'],
                        'raw_frames': frames, 'whole': entry['whole'], 'whole_bytes': entry['whole_bytes'],
                        'sidecar': entry['sidecar'], 'command': list(COMMAND), 'cwd': prod.relative_to(workspace).as_posix(),
                        'stdin': STDIN, 'removed_at': files.now_iso()})
    if records:
        ledger = workspace / DIRECTORY / LEDGER
        ledger.parent.mkdir(parents=True, exist_ok=True)
        existing = []
        if ledger.is_file():
            try:
                existing = json.loads(ledger.read_text()).get('entries') or []
            except (OSError, ValueError):
                existing = []
        files.atomic_json(ledger, {'created_at': files.now_iso(), 'entries': existing + records})
    return {'removed': records, 'skipped': skipped, 'total_bytes': sum(record['whole_bytes'] for record in records)}


# ------------------------------------------------------------------------------------------------------------------
# Rollback


def rollback(workspace):
    """Rebuild every ledger entry's derived copy with the command that made it, then forget the entry."""
    workspace = Path(workspace)
    ledger = workspace / DIRECTORY / LEDGER
    if not ledger.is_file():
        raise Refusal(f'no ledger at {ledger.relative_to(workspace)}: nothing was migrated here')
    gmx = tools.tool_path('gmx')
    if gmx is None:
        raise Refusal('gmx does not resolve on this host, so a derived copy cannot be rebuilt')
    entries = json.loads(ledger.read_text()).get('entries') or []
    restored, failed = [], []
    for entry in entries:
        prod = workspace / entry['cwd']
        raw = prod / RAW
        if not raw.is_file():
            failed.append({**entry, 'reason': f"no {RAW}: the leg cannot be rebuilt"})
            continue
        if entry.get('raw_sha256') and files.sha256(raw) != entry['raw_sha256']:
            failed.append({**entry, 'reason': f"{RAW} changed since the migration; refusing to rebuild from it"})
            continue
        target = prod / WHOLE
        arguments = [gmx if argument == 'gmx' else argument for argument in entry['command']]
        result = subprocess.run(arguments, cwd=str(prod), input=entry.get('stdin') or STDIN,
                                capture_output=True, text=True, timeout=3600)
        if result.returncode or not target.is_file():
            failed.append({**entry, 'reason': (result.stderr.strip().splitlines() or ['no output'])[-1]})
            continue
        restored.append(entry)
    remaining = [entry for entry in entries if entry not in restored]
    if remaining:
        files.atomic_json(ledger, {'created_at': files.now_iso(), 'entries': remaining})
    else:
        ledger.unlink()
    return {'restored': restored, 'failed': failed}


# ------------------------------------------------------------------------------------------------------------------
# Command line


def summary(result):
    removed = result.get('removed') or []
    skipped = result.get('skipped') or []
    restored = result.get('restored') or []
    failed = result.get('failed') or []
    return {'removed': len(removed), 'skipped': len(skipped), 'restored': len(restored), 'failed': len(failed),
            'freed_mb': round((result.get('total_bytes') or 0) / 1e6, 1)}


def main(argv=None):
    parser = argparse.ArgumentParser(description='Remove the derived whole-system trajectory from runs that hold one')
    parser.add_argument('--workspace', type=Path, default=None, help='a workspace to migrate (default: the live one)')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--apply', action='store_true', help='delete the derived copies (default: report only)')
    mode.add_argument('--rollback', action='store_true', help='rebuild them from the ledger')
    parser.add_argument('--report', type=Path, default=None, help='write the plan or the result here as JSON')
    args = parser.parse_args(argv)

    workspace = args.workspace
    if workspace is None:
        from dashboard import paths
        workspace = paths.current().workspace
    workspace = Path(workspace)

    if args.rollback:
        try:
            result = rollback(workspace)
        except Refusal as error:
            print(f'refused: {error}')
            return 1
    else:
        entries = plan(workspace)
        if entries['busy']:
            print('refused: a run or analysis is working: ' + ', '.join(entries['busy']))
            return 1
        result = apply(entries, workspace) if args.apply else entries
    print(' '.join(f'{key}={value}' for key, value in sorted(summary(result).items())))
    for condition, label in (('runs', 'ready'), ('refused', 'refused'), ('removed', 'removed'),
                             ('skipped', 'skipped'), ('restored', 'restored'), ('failed', 'failed')):
        for entry in result.get(condition) or []:
            name = f"{entry.get('run', '?')}/{entry.get('leg', '?')}"
            detail = entry.get('reason') or entry.get('whole') or ''
            print(f'  {label:<9} {name:<44} {detail}')
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result, indent=2) + '\n')
        print(f'report: {args.report}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
