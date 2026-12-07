"""Helpers the one-shot migrations share: the selected workspace, its rows, its busy runs and the summary count.

Only CLI drivers import this module; the engine never does.
"""
from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

from dashboard import paths
from dashboard.store import Store

#: A status that means a run or an analysis is working. The database is the record of both.
BUSY = ('queued', 'running', 'cancelling')


@contextmanager
def _selected(root=None, project_root=None):
    """Read and write one workspace's store, named or the live one."""
    base = Path(project_root) if project_root is not None else paths.current().project_root
    workspace = Path(root) if root is not None else Path(paths.current().workspace)
    with paths.use(paths.Paths(project_root=base, workspace=workspace)):
        yield Path(workspace)


def _read(path):
    """The JSON object at `path`, or None when it does not parse as one."""
    try:
        record = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return record if isinstance(record, dict) else None


def _job_rows(workspace):
    """Every job row's stored text, data and revision, or none when the workspace has no database."""
    database = Path(workspace) / 'jobs.sqlite3'
    if not database.is_file():
        return []
    store = Store(database)
    with store.connection() as db:
        return [{'text': row[0], 'data': json.loads(row[0]), 'revision': row[1]}
                for row in db.execute('SELECT data, revision FROM jobs ORDER BY rowid')]


def _busy(workspace, *, stringify=False):
    """Every working run or analysis, by name, in the order the rows list them.

    `stringify` spells each run id with `str()`, which one driver's messages did and the other's did not; the
    difference is kept here so neither driver's output changes.
    """
    busy = []
    for row in _job_rows(workspace):
        job = row['data']
        if job.get('status') in BUSY:
            busy.append(str(job.get('id')) if stringify else job.get('id'))
        for task in job.get('analyses') or []:
            if isinstance(task, dict) and task.get('status') in BUSY:
                busy.append(f'{job.get("id")}/{task.get("id")}')
    return [name for name in busy if name]


def summary(entries):
    """The count of entries by status, so a dry run prints one line instead of every record."""
    counts = {}
    for entry in entries:
        counts[entry['status']] = counts.get(entry['status'], 0) + 1
    return counts
