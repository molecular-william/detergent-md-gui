# Plan: queue a run rename while the workspace is busy

Status: **built (2026-12-04).** Extends the rename slice of `2026-12-04-run-rename.md`.

Rules this plan is held to: `AGENTS.md` engineering rules (measure, test at the route the UI uses, no weakened
tests), and `docs/plans/README.md` (status, acceptance criteria, tasks in execution order).

## Problem

`execution.rename.check` refuses to move a run while any run or analysis in the workspace is working. The refusal
is right — the rename rewrites every record that names the run, and a live writer would be torn (see
`2026-12-04-run-rename.md`). But a reader who wants to rename a finished run should not have to wait for an
unrelated run to stop, then retry by hand.

## Decision

Store the request on the run's own row and apply it when the workspace is quiet:

- `pending_rename: {'name': str, 'requested_at': str, 'error': str | absent}` on the job row.
- `POST /api/jobs/<jid>/rename` with a busy workspace answers **202** and writes the marker; a quiet workspace keeps
  today's **200** and renames at once.
- Permanent refusals stay immediate and write nothing: an invalid name or the current name is 400; a name taken or
  retired, an occupied target directory, a missing/symlink run directory and a missing job row are 409.
- A queued rename is applied by `Coordinator.apply_pending_renames`, called where work lets go
  (`finish_job`, the analysis worker's `finish`, `delete_job`) and from `ensure_service` after `reconcile`. It holds
  `JOBS_LOCK` and re-runs `execution.rename.rename_one`, whose `check` re-tests the busy rule, the name and the
  directory. A refusal records `error` on the marker and leaves the run untouched.
- The old name is retired exactly as a direct rename does; aliases stay out of scope.
- `DELETE /api/jobs/<jid>/rename` cancels a queued rename (204/JSON with the row).
- The Runs card shows "rename to X queued" (or the recorded error), the dialog offers **Cancel queued rename**, and
  the polled list picks up the new id after the background apply. A 202 notice says the rename is queued.
- A run with no directory yet (a held `queue` run that has never started) is still refused by the directory check:
  there is nothing to move. That is the one shape the queue does not cover.

The quiet rule is unchanged: a pending rename waits for any run or analysis the store still records as
`queued`/`running`/`cancelling`, including a held GPU queue. It drains when the workspace is idle, not when the
renamed run alone is idle. That keeps the rewrite's "no live writer" guarantee intact.

## Acceptance criteria

1. A valid rename while a run (or an analysis) is working answers 202; the old row keeps its id, the directory tree
   is unchanged, and the row carries `pending_rename` with the requested name.
2. Once the workspace is quiet, `apply_pending_renames` moves exactly as a direct rename: directory, row, URL,
   cross-references, retirement; the marker is cleared and the verification list is not a failure.
3. A queued rename that can no longer apply (name taken meanwhile, directory gone) records the refusal sentence in
   `pending_rename.error`, moves nothing, and can be cancelled.
4. Cancel clears only the marker. It cannot race the apply: both hold `JOBS_LOCK`.
5. Invalid/unchanged names are 400; taken/retired names, occupied targets and missing directories are 409 — before
   anything, marker included, is written.
6. The card shows the queued name (or the error), the dialog can cancel it, and after the background apply the card's
   id and Run view link point at the new name.
7. The rename service's own busy refusal is unchanged for direct callers (`cli/rename_runs.py`, `rename_one`).

## Tasks, in order

1. Split `execution/rename.py::check` into `precheck` (name, conflicts, directory) and `busy` (the working rows), with
   `check` = precheck + busy. No behaviour change.
2. `Coordinator`: `rename_job` queues when busy and returns `{'queued', 'job'}`; `cancel_pending_rename`;
   `apply_pending_renames` with the re-check and error recording; call it from `finish_job` (after the worker
   releases), the analysis worker's `finish`, `delete_job`, and `ensure_service` after `reconcile`.
3. Route: 202 for a queued answer; add `DELETE /api/jobs/<jid>/rename`; add `pending_rename` to `views.VISIBLE_FIELDS`.
4. Runs panel: queued/error text on the card meta; dialog pending line and cancel button; 202 path in the submit
   handler; `api(..., {method:'DELETE'})` for cancel.
5. Tests: unit `precheck`/`busy` split and queued apply (including the stale-name error); integration 202 + apply +
   cancel + apply-refusal; browser queued card + cancel; keep every existing direct-rename test.
6. `docs/HANDOFF.md` entry; gate commit.

## Out of scope

- Aliases or redirects for the retired name (unchanged from the rename plan).
- Renaming a run that has never written a directory (held queue row).
- A persistent timer or background thread: the apply is driven by worker releases and startup.

## Execution record (2026-12-04)

- The precheck/busy split is `execution/rename.py` (`precheck`, `busy`, `check` unchanged for direct callers); the
  queue is `pending_rename` on the row, written by `Coordinator.rename_job` and drained by
  `apply_pending_renames` from `finish_job`, the analysis `finish`, `delete_job` and `ensure_service`.
  `_rename_busy` also counts a worker that has written its terminal status but is still in its release path.
- `_rewrite_rows`' own-row rewrite drops `pending_rename`, so a direct rename supersedes a queued one and a drained
  one leaves no marker.
- `DELETE /api/jobs/<jid>/rename` cancels; `views.VISIBLE_FIELDS` carries `pending_rename` to the Runs list.
- Checks at build time: unit + integration **23 passed**; rename browser **4 passed**; fast tier **3339 passed / 1
  xfailed**; ruff clean on every changed Python path; `node --check` clean on `runs.js`.
- Live verification is pending a dashboard restart: a run (`LMNG_micelle_96_libconf_500ns_preassem`) was executing,
  and a restart would have killed its `mdrun`.
