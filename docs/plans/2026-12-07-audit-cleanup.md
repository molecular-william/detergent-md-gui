# Audit cleanup: the ten accepted cuts (2026-12-07)

The 2026-12-04 ponytail audit listed ten cuts. The user asked for all ten. This is a
behaviour-preserving cleanup across the three distributions: no run format, no API
shape and no MIME/content changes. Where the audit named a `verify-first` check, the
check is the test file named below.

## Lanes (disjoint write scopes, one integrator)

- **A — front end.** Dead CSS blocks; one lazy-bundle loader behind the two existing
  `ensureNgl`/`ensurePlotly` exports; one copy of the pdc number/cell formatting
  helpers in `shared.js`.
- **B — pdc Python.** One band-half-height resolver and the adapter's one settings
  reader in the preview/admission path; delete six helpers with no production caller.
- **C — core infrastructure.** One `_atomic` writer in `files.py` (with `atomic_text`),
  and the migration/rename workspace helpers in `cli/_workspace.py`.
- **D — core web/models.** Drop dead re-exports from `models/mappings/__init__.py` and
  `models/sugars/__init__.py`; one run-relative path guard in `web/routes/runs.py`;
  one bounded memo helper for the three `web/views.py` caches.

## Decisions

- `atomic_text` moves to `dashboard.files`; `execution/rename.py` imports it. The CLI
  workspace helpers stay under `cli/` because only CLI drivers use them — the engine
  gains no dependency on the command-line layer.
- The route path guard keeps each route's own status code and sentence: the helper
  answers "the file, or None", and the caller aborts.
- Deleted pdc helpers take their test modules' cases with them; the surrounding tests
  stay.
- No dependency changes: every declared dependency has a live importer.

## Checks

- Per lane: its named unit/browser files, `ruff` on every touched Python path,
  `node --check` on every touched JS module.
- Integrator: full fast tier, full browser tier, repo-wide ruff, full diff review,
  `scripts/gate_commit.sh` with every changed path. Update `docs/HANDOFF.md`.
