# Stop writing the derived whole trajectory, and migrate the 31 GB on disk

**Status:** plan. The readers are already off the file (commits `149e89c`, `84dc97f`); the producer change and the
migration tool are not implemented yet.
**Scope:** the two pdc stage scripts that write `prod/whole.xtc`, the pdc layout role, a one-shot migration for the
runs that already hold the file, and the docs. No analysis record, no published attempt and no `run.xtc` changes.

## Why

`prod/whole.xtc` was the derived, whole-molecule copy of a leg's `run.xtc`: 93 s and 2.8 GB per production leg at the
500 ns cadence. Every consumer now reads `run.xtc` and gathers the frames it uses itself — `pdc-structure` and
`pdc-interaction-energy` (sample-level `trjconv`), the Run view's frame series (its own in-process gather), the
trajectory overview (a 400-frame gather), and the `/trajectory` route (serves the raw URL). Nothing reads the copy.

Measured on this workspace today: **14 protein-detergent runs hold 14 `prod/whole.xtc` files, 31.0 GB in total; every
one has `prod/run.xtc` beside it, and none has a `whole.xtc.json` sidecar** (the sidecar is written only by the
rebuild panel). Keeping the copies also keeps a second trajectory to explain, audit and trust.

## What changes

1. **The stage scripts** (`pdc_assessment.sh`: the normal path *and* the `MDRUN_CONTINUE` resume path;
   `pdc_extension.sh`): drop the three `gmx trjconv -pbc mol -center … -o prod/whole.xtc` lines. The leg's trajectory
   is `prod/run.xtc`, which is what mdrun wrote.
2. **`detergent_pdc/layout.py`**: the `pdc_trajectory` role names the raw files first
   (`08_extension/prod/run.xtc`, `4_extension/prod/run.xtc`) and keeps the old runs' spellings as further candidates,
   so a run with either file resolves. The code deletes nothing.
3. **`PROJECT_GUIDE.md`**: the leg's trajectory is `run.xtc`; an older run may also hold `whole.xtc`; the rebuild
   panel is how a whole copy is produced now.

The rebuild panel (`rebuild_whole.py`) is unchanged and becomes the on-demand way to get a whole copy: it converts
`run.xtc` with `-pbc mol -center` (optionally `-dt`/`-ndec`) and writes `whole.xtc.json` with the source sha256, the
options and the command. No existing run has that sidecar, and none needs one — a sidecar records a rebuild, it is
not a requirement for reading a run.

## What does not change

- `run.xtc` is never written, moved or deleted by this work.
- No analysis record changes; published attempts keep their own samples and figures.
- The engine's segment table and the layout still accept the old spelling, so an old run (before or after migration)
  and a new run resolve the same way.
- Tests and fixtures that plant a `whole.xtc` stay: they describe old runs, which keep theirs.

## Migrating the 14 old runs (31.0 GB)

A one-shot migration in this repository's convention (`migrate_*.py`: one pass, a ledger, verification,
`--rollback`, never re-run by hand on already-migrated data).

| Mode | Behaviour |
|---|---|
| no flag | **Report only** — each pdc run and leg, the `whole.xtc` size, whether `run.xtc` is beside it, whether a sidecar exists, and the total freed. Writes nothing. |
| `--apply` | Deletes `prod/whole.xtc` (and `whole.xtc.json` when present) **only** where `prod/run.xtc` exists. Writes one ledger JSON per run: run name, every leg, the raw path with its size and sha256, the whole size, the exact rebuild command, the timestamp. Prints the freed total. |
| `--rollback` | For each ledger entry, rebuilds `whole.xtc` with the recorded command (93 s per 500 ns leg), checks the rebuilt file's size and frame count against the ledger, then removes the ledger. Rolling back restores by rebuilding; it is not a backup. |

Safety rules:

- Refuse a leg whose `run.xtc` is missing — never delete the only copy of anything.
- Refuse while an analysis attempt for that run is running.
- Touch only the two derived names under `stages/*/prod/`; every other file is out of scope.
- The ledger is the authority: a run without one is never touched.

Verification after `--apply`, per run (scripted):

1. `segments.segments(run)` resolves a playable trajectory, and it is the raw one.
2. `layout.frame_source(run)` returns an existing file.
3. `GET /api/jobs/<id>/trajectory` answers a `trajectory_url` whose artifact exists.
4. One spot-check run: build a frame series and run the trajectory overview; both complete, and the overview's
   numbers match the attempt recorded before the migration.

Order: producer change → migration tool with tests → report, then `--apply`, then verification → HANDOFF.

## Slices

1. **Scripts, layout and tests** (one commit). The three `trjconv` lines; the layout role; the tests that name
   `whole.xtc` (`test_run_layout`, `test_run_trajectory_overview`, `test_run_trajectory_route`, the pdc layout
   readers, the run-view fixtures). The stage scripts are exercised by the existing stage tests; the resume branch is
   asserted too, because a resumed leg must not recreate the file.
2. **Migration tool** (one commit). `cli/migrate_whole_trajectories.py` with the report, the refusal paths, the ledger
   and the rollback command, shaped after `migrate_run_layout.py`; unit tests for each.
3. **Run it** (no commit). Report, `--apply`, the four verifications. The freed totals go into HANDOFF.
4. **Docs** (one commit). HANDOFF entry and the `PROJECT_GUIDE` paragraph.

## Risks

- A resumed stage appends to `run.xtc`; the removed conversion must not reappear in that branch (covered by the stage
  test).
- `layout.frame_source` returning `None` for a migrated run would blank the engine's segment table: the layout change
  and its test land first.
- Anyone scripting a download of `prod/whole.xtc` by path is out of contract; the route serves the raw URL.
- Reclaiming the disk is permanent for a run until a rebuild; the ledger records the exact command, so that is a
  93 s operation (or 49 s at 100 ps).

## Acceptance

- A new protein-detergent run completes **without** `prod/whole.xtc`, and its `pdc-structure`, trajectory overview and
  Run-view playback all work.
- After `--apply`, the same is true of the 14 existing runs, with 31.0 GB freed and `--rollback` proven on one of
  them.
