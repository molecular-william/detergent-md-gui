# Rename an MD run: its name, its folder and its URL

Status: **landed 2026-12-04**. The user's choice (2026-12-04): rename the run's own name, not just the display
label, and let an old link stop working rather than store an alias. This plan is the B in that conversation; A
(edit the label) is not part of it.

## What the reader gets

A **Rename…** control on a run's row in the Runs panel. It opens a small dialog with the run's current name and a
name field. On success the run keeps its files, analyses, references and history, but is addressed by the new name
everywhere: the folder `runs/<name>`, its row in `jobs.sqlite3`, its URL
(`/<workspace>/run-view?run=<name>`), and every other record that names it. The old name is retired so no later run
can take it.

## Today

- `packages/core/src/dashboard/run_names.py` is the one name rule: 1–80 letters, digits, `-` or `_`, starting and
  ending alphanumeric, uniqueness compared casefolded. `slug()` makes a name from a label; `unique()` suffixes a
  collision.
- A new run is named by slugging its label (`Coordinator._claim_name`, `coordinator.py:912`). That name is the
  directory, the row's primary key and the URL segment.
- `Store.rename(old, new, rewrite)` and `Store.retire(name)` already exist (`store.py:153`, `store.py:173`).
- `packages/core/src/dashboard/cli/rename_runs.py` already performs the whole rewrite for a batch: it moves
  `runs/<old>` to `runs/<new>`, rewrites the row and every cross-reference, rewrites `manifest.json`,
  `inputs/inputs.json`, `provenance.json`, analysis records, stage-7 reference records and parameterization records,
  retires the old name, verifies the renamed run through the project's readers, and keeps a rollback ledger at
  `<workspace>/.named-migration/run-rename.json`. It is dry-run by default and idempotent. Ten tests pin it
  (`packages/core/tests/unit/test_rename_runs.py`).
- There is no route and no control: the job routes are list, detail, clone, resume, retry, delete and cancel.

So this is wiring an operation that already exists to a request and a dialog, not writing a new rename algorithm.

## Decisions

1. Rename the run's **identity**: id, folder, URL, cross-references. The run's title (its `label`) becomes the new
   name too (user decision, 2026-12-07): the row and the run's own manifest carry it, so a card cannot show a second,
   stale identity. There is still no separate label editor; the name is the one title.
2. **Retire** the old name, exactly as the migration does. A later run can never take it, so an old reference can
   never resolve to a different run. Consequence: an old bookmark 404s, and renaming *back* is refused. Name
   aliases/redirects are out of scope; if they are wanted later, a `former_names` list on the row plus one redirect
   in the run view is the small follow-up.
3. Refuse while **any** run or analysis is queued, running or cancelling, the migration's rule. A live stage holds the
   run directory as its working directory and its logs open; a move would break it.
4. Allow a **case-only** rename (`Glucose-AA` → `glucose-aa`). Uniqueness is casefolded, so only the run itself is an
   allowed collision. On a case-sensitive filesystem `os.replace` handles it; on a case-insensitive copy the code
   hops through a temporary name.
5. Reuse the migration's ledger for crash recovery, with `origin: 'web'` on each new record. `--rollback` stays a
   CLI tool for the migration; it is not exposed in the UI.

## Design

### 1. One rename service

New module `packages/core/src/dashboard/execution/rename.py`. Move the reusable machinery there from
`cli/rename_runs.py` unchanged in behaviour: `_read_rows`, `_busy`, `_rewrite_references`, `_rewrite_own_strings`,
`_text_rewritten`, `_atomic_text`, `_snapshot`, `_collect_files`, `_target_path`, `_load_ledger`, `_save_ledger`,
`_rewrite_rows`, `_apply_one`, `leftovers`, `verify`. Add two functions:

- `check(workspace, old, new)` returns the one-entry plan: the name is valid; it differs from the old one; it is not
  taken by a live or retired name (casefolded, the run itself excepted); `runs/<old>` is a real directory, not a
  symlink; the target is free (or is the same directory, for a case-only rename); the legacy log's target is free;
  no run or analysis is busy. It raises `RenameRefused` (HTTP 400: an invalid or unchanged name) or `RenameBlocked`
  (HTTP 409: a taken/retired name, a busy run or analysis, a missing row, or a path in the way) before any write.
  It reads the rows through the store, not the migration's immutable dry-run connection, because this runs in the
  live dashboard where a recent write may still be in the WAL.
- `rename_one(workspace, old, new)` calls `check`, snapshots the rows into the ledger on first use, calls
  `_apply_one`, then `verify` for this rename only (`olds=[old]`), and returns
  `{'job': <the new row>, 'verification': [<failures>]}`.

One detail the batch migration did not need: a pre-2.0 record's console log lives outside the run tree
(`<workspace>/<old>.log`; `Coordinator.log_path` takes that branch when the record does not carry
`layout_version: 2`). It is moved to `<new>.log` when it exists, so the path the route serves and the file agree.
No live run takes that branch today — every current record is `layout_version: 2` and keeps its log inside
`runs/<name>/logs/` — but an adopted old run could.

`cli/rename_runs.py` keeps `plan`, `apply`, `rollback` and `main`, and imports the moved helpers. Its tests must stay
green untouched, which is the proof the extraction changed no behaviour.

### 2. Coordinator

`Coordinator.rename_job(jid, new)` holds `JOBS_LOCK`, calls `lookup(jid)` and then
`rename_one(self.DATA.parent, jid, new)`, and returns the service's outcome (`job` and `verification`). One lock,
because a rename must not race a create, delete or resume; returning the outcome is what keeps the route from
verifying the run a second time. A refusal raises the service's own exceptions.

### 3. Route

`POST /api/jobs/<jid>/rename`, body `{"name": "..."}`, read with `json_object` the way clone and resume read theirs.

- 400 — `RenameRefused`: an invalid or unchanged name;
- 404 — unknown run (the existing `lookup` behaviour);
- 409 — `RenameBlocked`: name taken or retired, workspace busy, missing row, or a directory or log already at the
  target;
- 200 — `view_of(c, job) | {'verification': [...]}`. A non-empty `verification` is **not** a failed request: the
  rename has happened, and the list is shown to the reader as a warning.

No CSRF or auth is added: the dashboard is a single-user local service, and the existing write routes share that
assumption.

### 4. UI

`packages/core/src/dashboard/web/templates/dashboard.html` and `web/static/js/runs.js`:

- a **Rename…** secondary button in the card's action toolbar, beside Clone (or a pencil beside the title; one
  placement, chosen at implementation);
- a `<dialog id="rename-run-dialog">` in the pattern of `adopt-runs-dialog`, with the current name as static text, a
  text input (`maxlength=80`, HTML `pattern` as a first guard only), the rule in one sentence, Cancel and Rename;
- submit → `POST /api/jobs/<id>/rename`; on success close, `refreshJobs()`, and if the Run view is open on that id,
  replace the URL with the new id; a notice names the new name, and a `verification` list is shown as a warning;
- a refusal shows the server's sentence and leaves the dialog open.

The server is the authority on the rule; the input's `pattern` only catches the obvious typo before a round trip.

### 5. Tests

- unit, `packages/core/tests/unit/test_rename_run.py`: rename a fixture run — directory moved, row id and every
  cross-reference rewritten, old name retired, `leftovers` empty, `verify` passes; refusals (invalid name, same
  name, taken, retired, busy run, busy analysis, target in the way); case-only rename; a second attempt is
  idempotent; the legacy console log moves.
- integration, `packages/core/tests/integration/test_rename_run_api.py`: 200 returns the new id and row;
  `GET /api/jobs/<old>` is 404; 400 and 409 cases; nothing written on a refusal; a run that another run references
  (`reference_run_id`) is renamed and the reference still resolves.
- browser, `packages/core/tests/browser/test_runs_rename_browser.py`: the button, the dialog, a successful rename
  updates the row and the Run view URL, and a refusal states the server's sentence.

### Acceptance

- Rename a completed run: `runs/<new>` exists, `runs/<old>` is gone; the row id, manifest id, `inputs.json`,
  `provenance.json`, analysis records, parameterization records and the other runs' `run_id` / `source_run_id` /
  `reference_run_id` name the new id; `leftovers` is empty; `verify` passes.
- Any refusal writes nothing: no directory moved, no row changed, no ledger entry.
- A crash between the directory move and the row update leaves a ledger entry, and repeating the same rename
  completes it rather than half-doing it again.
- The Runs panel shows the new name immediately and the new URL works; an old bookmark 404s (stated in the dialog).

### Tasks in order

1. Extract `execution/rename.py`; add `check`, `rename_one` and the console-log move; keep the CLI tests green.
2. `Coordinator.rename_job`.
3. The route and its error mapping.
4. The dialog, button and JavaScript.
5. Unit, integration and browser tests.
6. `docs/HANDOFF.md` state entry; plan tracked (`git add -f docs/plans/2026-12-04-run-rename.md`); restart the
   dashboard and verify on the live URL.

### Out of scope / known ceilings

- No separate label editor (the label follows the name) and no alias/redirect for retired names.
- The `artifacts` cache rows keyed by the old id are left behind; they are a cache and are refilled on demand. The
  implementation may delete them, but that is a line in the service, not a design question.
- A retired name is never removed; no reuse of an old name, by design.

## Build record (2026-12-04)

Landed as planned, with four integration-time corrections:

- the coordinator returns the service's outcome, so the route does not run `verify` a second time;
- `check` reads through the store rather than SQLite's immutable mode (a live WAL read can otherwise miss a busy
  run or a live name), and the pre-2.0 console log's target is judged there, before the directory moves;
- the write-free unit tests exclude SQLite's own `-wal`/`-shm` files from their snapshot; they are journal
  housekeeping, not a change to a run, a row or a record;
- two pre-existing browser tests were stale from the 2026-12-03 Compare-tab slice (they expected four subtabs in
  the protein-detergent workspace); reproduced at HEAD 50813c8 and corrected to the fifth tab.

Checks and the live verification are in `docs/HANDOFF.md`.
