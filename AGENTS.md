# Project guidance for coding agents

Rules and facts for working here. State and open items: `docs/HANDOFF.md`; layout, persistence and procedures: `PROJECT_GUIDE.md`; scoring: `DDM_CALIBRATION.md`.

## What belongs in this file
A line belongs here only if an agent could damage the project by not knowing it before opening another file: a rule, an
invariant, a decision not to re-litigate, or a command. How a subsystem works goes in `PROJECT_GUIDE.md`, incidents in
`HANDOFF.md`, scoring in `DDM_CALIBRATION.md`; `test_agents_contract.py` enforces the budget, headings and code-or-pointer invariants.

## Goal
One local Python service orchestrating resumable GROMACS/Martini jobs -- AA to CG, protein-detergent, osmotic series,
water-octanol transfer -- behind a Flask dashboard over persisted manifests and logs. Reproducible; outputs immutable;
analyses derived from them.

## Where things are
- Runs: `aa.py` for an AA run; `cg_run.py` dispatches a CG run's parameterization to `cg.py` (mapping revision),
  the sugar adapter (published reference), `composition.py` (derived) or `cg_import.py` (imported ITP + GRO). An
  imported model is a named record in `workspace/imported_cg/<id>/` attached to a molecule (`models/cg_imports.py`),
  never a `molecules/` version; pdc reads its generated template, transfer its imported class, carbohydrate osmotic
  its solute files. A `kind: "cg"` molecule is a pdc detergent only, never an AA source or bead-editor entry; a
  composition is a CG model with a molecule name, not a folder.
- Protein-detergent: `pdc.py` owns the ten stages, each running a repository `pdc_*.sh`; placement is
  `pdc_placement.py` (belt/cylinder, CHARMM-GUI torus) over `micelle/` (lattice, torus and overlap gates). Osmotic:
  `osmotic.py` with `osmotic_box.py`/`osmotic_mdp.py` and the polyply initial-configuration helper `osmotic_initial.py`.
- Tools resolve through `workspace/config/tools.json` and `execution/tools.py`: missing entries are filled on start
  (like `which gmx`), an existing entry is verified or resolves to nothing, never a substitute; every manifest records
  the resolved version and path.
- `packages/` holds three distributions: `core` is the engine (`detergent-core`, import `dashboard`); `validation` and
  `pdc` are features registering through the `detergent_md.features` entry point, and the engine never imports one.
  Code map, routes and ownership: `PROJECT_GUIDE.md` *Source ownership*.
- Tests live in `packages/<name>/tests/{unit,integration,browser}`; `tests/harness/` holds the shared fixtures,
  plugins and the area table.
- GitNexus is gone; do not reinstall it. graphify (`.agents/skills/graphify`, workspace-local) builds the gitignored
  `graphify-out/` through `.venv/bin/graphify`; navigation only, never a check -- use `query`/`path`/`explain`, and
  find callers by search and pin them with tests.

## Run contract
- Run types: `aa_only`, `cg`, `pdc`, `osmotic`, `transfer`; a `cg` run's `parameterization.kind` (revision, reference, composition, imported)
  picks its adapter and `STAGES`; `pdc`'s ten directories are `01_prepare` … `10_backmap` in `pdc.STAGES`/`stage_by_name`,
  and `pdc.LEGS` names only the three equilibration legs (minimisation, NVT, NPT).
- A prepared run reads shared inputs in place from `inputs/inputs.json` (layout 4); `stage_scripts`/`python_modules`
  name the repository code with a version a not-yet-run stage re-checks, and `mdp_profiles` each MDP's profile, so no
  `.py` or copied `.sh` lives in a run. Detail: `PROJECT_GUIDE.md` *Run storage and lifecycle*.
- Every stage records start/end, command, environment, inputs, outputs, exit code and log path.
- A stage with nothing to do records `skipped` (exit 4) with `skip.json`; a stage `prepare` rules out gets no directory
  and is recorded `skipped` from `skipped_stages`.
- Migrations (`cli/migrate_run_layout.py`, `migrate_run_types.py`, `migrate_named_analyses.py`, `migrate_named_records.py`, `migrate_molecule_families.py`, `migrate_molecule_versions.py`, `migrate_mapping_identities.py`, `migrate_reference_pins.py`, `migrate_reference_identities.py`, `migrate_martini3_source.py`) rewrite records once, verify their output, keep a `--rollback` ledger, and are never re-run by hand on already-migrated data.
- A run's status ends `completed`, `failed`, `cancelled` or `blocked`; `complete` is the last stage label.
- A failed run whose stopped stage has a checkpoint continues automatically up to three times (`auto_resume_count`);
  a resume always queues exclusively for its GPU (`gpu_sharing='queue'`) and is held when the device is full. A
  cancelled run, no checkpoint, or the fourth failure is left for a person.

## Invariants
- One name is one saved mapping (`records/<slug>.json`): `save_draft` refuses a name another model holds (409 with
  `existing`), a rename is an in-place save that moves the record and its revisions, and only the name addresses it
  (`legacy_hash` is a provenance stamp, not a lookup).
- A parameterization is addressed by that name: `<slug>.revisions/<n>`, highest current, deleted by name; only
  `Make current` changes what a run consumes (the shown revision is display-only).
- A mapping's identity must not depend on how its numbers were spelled: only `candidate_identity` normalises
  (`numbers_as_values`); the `canonical_sha256` digests are byte digests on purpose.
- A `cg` revision run consumes the revision it names (default current) and pins its AA source to that revision's
  `aa_reference.run_id`; a null readiness answer is not an unlock.
- A revision records the mapped starting coordinates it built; a `cg` run defaults to them and refuses `stored` with
  a reason when the revision has none, while `remap` re-reads the AA reference (`stage_coordinates.sh`).
- `ff_inter` writes `funct 9`: one `phi C mult` triplet per line, eight lines per dihedral. A reader that assumes
  `funct 1` refuses the topology; one that reads each line as a dihedral measures one torsion eight times, and a writer must collapse the block's lines (`refine`).
- `ff_assess` scores against histograms it does not make. A revision recording none still runs, and its assessment stage
  records `skipped` with that reason rather than scoring 0.00.
- A topology carrying `[ nonbond_params ]` override rows costs one grompp warning per row: `itp.override_rows`
  counts them and `itp.grompp_maxwarn(path, base)` adds the budget (pdc re-exports both as `topology.*`), which every
  grompp reading such a topology must use (`pdc_leg.sh`, `pdc_assessment.sh`, `pdc_replica.sh`, solvation, restart,
  interaction energy, the imported-CG preprocessing check).
- `coordinator.automatic_analyses` is the one resolver for a run type's default analyses: `kinds.default_for` is the
  only list, and a `cg` revision run owes exactly that list's kinds while a `pdc` run owes its structure, interaction
  energy and trajectory overview; one with nothing to do records `skipped`, never a fabricated pass.
- A resume changes only its scheduling choice: `_queue_in_place` merges `gpu_sharing='queue'` into the manifest's
  settings instead of replacing them, so what `prepare` derived (detergent model, tail beads, force-field edition)
  survives; a pdc run that loses it cannot tell its detergents apart and `pdc-structure` refuses.
- A pdc belt is a **cylinder** about the membrane normal: surface measured locally per site
  (`BELT_LOCAL_ANGLE_DEG` 10 deg, axial `belt_axial_window_nm`, `belt_gap_nm`); `min_body_gap_nm` gates body
  against body; failed slots try local offsets, then one outside-band pass retries empty slots and far/too-close
  heads above/below; a refusal names the kept count (`pdc_placement._belt_cylinder`; GUIDE *Shapes*).
- A placement the gates refuse is still previewed when it produced centres: `valid: false` with the dry frame and
  `basis.problems` (the red rings/beads), never the valid path's key; a refusal with nothing to draw has no `pdb`,
  and the run still refuses (`pdc_preview.preview`).
- A stated initial x/y/z box is the cell's dimension, and a queue whose box cannot hold the protein and belt is
  **refused at admission** with the preview's own sentence (new runs, clones and retries); a payload that reaches the
  build anyway is widened and records `box_notes`, and a blank axis is the derived box (`Feature.admission`,
  `pdc_box._cell`, `pdc_build.build`).
- A run's progress counts mdrun legs from the stage log and its ETA is GROMACS' own text; `percent` is `null` until a
  leg prints. An osmotic series returns `progress.parts` (one bar per condition, read from that condition's own files
  by `osmotic_progress.reading`), because its conditions run at once and the stage log interleaves.
- Osmotic molality is the confinement slab's: the walls sit at `CONFINEMENT_NM` (a quarter of the box's z length), so
  `osmotic_box.plan_condition` solves solute and water against the slab's water, not the whole box's (~twice as much).
  A solute model must be parameterized (prepared M3/FF, published Martini 3 sugar reference, imported, or a saved
  mapping's current revision); a raw mapping is never simulated. `.edr`/`.log` record every 10000 steps; other trims wait.
- Simulation admission is per GPU: `Coordinator.admit_device` compares every device the run names (its
  `mdrun_gpus` pool, or `mdrun_gpu` alone), and `max_concurrent_runs` is a per-device ceiling, so runs on different
  GPUs start together and a multi-GPU series claims each selected device.
- A run holds one frame series at `analyses/frame-series/` (`Kind.stable_directory`): each build replaces the pair
  through `files.atomic_copy`, `frames.json` last, and a failed build leaves the previous pair. The PDB carries one
  `CONECT` block after the last `ENDMDL` (`structures.series_pdb`), measured to bind every model in the viewer.
- `GET /api/jobs/<id>/structure?path=` writes the run's own bonds and constraints as CONECT and refuses a `.pdb`; a file
  carrying CONECT is never distance-guessed.
- A revision's terms name beads by their export name (`B01` is the first bead, virtual sites included), so anything
  that needs a position translates them first.
- The bonded scene draws one style per term kind (`bonded-plot.TERM_STYLES`), a fit job is polled by `?job_id=` never
  by the mapping's hash, and the panels draw the selected candidate's own molecule (`bonded.js:resolveStructure`).
- Carbohydrate validation is an immutable analysis on a completed source run: a `setup` analysis proves execution,
  never validity, and checked-in targets are citation metadata until molecule-specific measurements exist.
- `mdrun_gpu`, `mdrun_ntomp`, `mdrun_ranks`, `mdrun_cpt` and `mdrun_stepout` are the run's, not its reference's: `cg.run_settings` keeps
  them and `aa.mdrun_command_flags` is the only builder, so a stage script states neither a device nor an offload
  scheme. Each stage records `resource_usage.gpu`; the index is the CUDA ordinal, with the NVML row and PCI bus id
  beside it. A host with no device (`devices.present`) offers no GPU setting and writes no GPU flag.
- A run setting is advertised by its run type's adapter (`settings_specs()`/`choice_specs()`), which publishes the
  dialect's `SETTING_SPECS`/`CHOICE_SPECS`: `web/routes/runs.py` keeps only advertised keys, so an unadvertised setting
  is dropped without a word and the run silently uses the default.
- Provenance is the `inputs.json` record and `stage_scripts` names/versions (plus `provenance.json`, which gates nothing), not a copy: the one Martini 3 set is read in place from
  `references/` (`dashboard.martini3`, append-only: existing published files are never edited in place, a new upstream release adds new files/a directory) and every run records its version/commit; a molecule folder is `molecules/<family>/<id>/` (families CGenFF, Swiss-Param, LigParGen; no version directory); a selection names its family and a mapping's molecule binding is `{molecule_id, family}`, and a shared AA reference is pinned by its edition.

## Engineering rules
- Read `docs/HANDOFF.md` before the first edit and leave it current: the next session starts there, not from your
  transcript.
- A Python change is live only after the dashboard restarts; `static/` is read per request. Check active jobs and
  worker leases first, then restart the unit -- a live check can compare a new page against an old engine.
- When a request is ambiguous, ask one round of numbered questions: the user decides the science; a UI change shows an
  HTML draft and a cross-layer change a plan under `docs/` before code.
- `docs/` is local to the checkout except `docs/PROJECT_GUIDE.md`, which is the only tracked file there: a plan, a
  draft or a research note stays in `docs/` and is never committed. Add a new tracked guide by editing
  `docs/PROJECT_GUIDE.md`, not by adding a file beside it.
- Trace inputs, state transitions, outputs and failure handling before editing; fix the cause, measure before and
  after, and report each check's command and result. Reproduce a suspected pre-existing failure at HEAD first.
- Test against fixtures, never the developer's workspace, and build the record through the route the UI uses. Shared
  fixtures hold the *construction*, never the meaning -- a file keeps its arguments because copies drift.
- Test command construction, stage transitions, failure recovery and analysis parsing without long simulations. A
  feature that reads a *production* trajectory gets one timed live run before commit: fixture trajectories hide both
  its cost and its filesystem side effects.
- When work is parallel, lanes own disjoint files, one integrator runs the tiers and commits, and shared tables
  (`tests/harness/areas.py`) and a form's markup belong to the integrator. Before the gate the integrator reads
  `git status` in full: a path nobody named is restored or explained.
- After a confirmed code update that is validated and passes all tests, always commit it; do not leave verified work
  uncommitted.
- Keep force-field and tool versions and exact commands in run metadata; never silently overwrite a run.
- Validate uploaded structures, detergent definitions, resource limits and paths at trust boundaries.
- Stages are resumable, idempotent, cancellable and safe to run concurrently.
- Simulation outputs are immutable; analyses reference their source trajectory. A reader that makes a tool cache beside
  its input (MDAnalysis' `*_offsets.npz`) opens the file through a symlink in a temporary directory, never in the run
  tree.
- An analysis attempt stages each source as a symlink; its producer publishes new files and never edits a staged
  input. `files.stat_snapshot` detects a write through the link; it does not prevent it (`PROJECT_GUIDE.md` *Run accounting*).
- GROMACS + Martini by default; anything else only with measured need.

## Do not
- Read files with shell commands (`cat`, `head`, `sed`): use read for files, glob for paths, grep for contents.
- One coordinator per workspace. Never kill by an unfiltered listener: DSH is 3080, the dashboard 5000.
- Push; the user pushes. Commit only after the relevant checks pass; `scripts/gate_commit.sh` is the gate.
- Clean or reset paths you are not changing: name the paths, and leave `git clean`, `git reset --hard` and a broad `git checkout` alone.
- Exercise a destructive control against the live workspace. Point it at a fixture, or inspect what the client sends.
- Delete simulation data, or rebuild a file to stand in for a lost record.
- Signal a PID from a previous coordinator session; only the current worker owns its subprocess groups.
- Treat a notebook as production orchestration, or a completed diagnostic as scientific validation.
- Assume a detergent has Martini parameters because it is available.

## Standing decisions
- **The two fitting engines keep separate analyses** (2026-10-20, the user's decision): `ff_assess` for Fast-Forward,
  its own graphs for BARTENDER; unifying them is postponed, not planned, and a bartender model runs stage 5 `skipped`,
  never the FF baseline.
- CG production 20 fs, CG equilibration 5 fs, AA half 2 fs; each MDP is its reviewed `mdp.PROFILES` entry's own.
- Analyses batch with `np.vecdot`, so `packages/core/pyproject.toml` declares `numpy>=2`; another summation order moves
  a fitted angle across the +-180 branch cut.
- This GROMACS is an MPI-only build: `-ntomp` is the knob, `-ntmpi` is invalid. A thread-MPI build instead gets
  `-ntmpi <ranks>` always (default 1); an MPI build uses `mpirun -np <ranks>` and never `-ntmpi`. In use:
  `/usr/local/gromacs/2026.3/bin/gmx`.
- Internal consistency is the primary evidence; the reference's own numbers are context, not a pass mark.
- A mapping states its own ring scale and the guard is a range; ring scale is closed as the cause of the DDM failure,
  and fitted linkage values are not a diagnosis -- spend no further arm on either.
- The published M3-Lipid set is tracked at `references/M3-Lipid-Parameters` (Apache-2.0) and read in place, never
  copied per workspace; update it deliberately by adding a new version (never edit v3.0.0 files in place), never
  per run. GLYCAM06 is dropped.
- The scheduled cron drivers and the mapping-refinement panel are cancelled; do not rebuild either.
- Insane 1.2.0 is the solvent placer for every CG/pdc run (`dashboard.execution.scripts.insane_solvate`, declared `insane` in `workspace/config/tools.json`); `gmx solvate` is not used. It replaced the replicated water box after measured water–head contacts fell inside the Martini bead radii.
- `-improperIncrement 10` goes to every BARTENDER fit, so impropers fitted since are not comparable with earlier ones.
- The pdc preview draws the dry system only: the protein, the detergents' full bodies and the unit cell. No water,
  no ions -- those are the run's first equilibration leg (`pdc_preview.preview`, the user's 2026-11-23 decision).
- Phase 4 (sucrose and maltose experimental sources) is deferred, not abandoned.

## Verify
```
.venv/bin/python -m pytest -m 'not browser and not slow' -q      # fast tier; -m core|validation|pdc, or packages/<m>/tests, for one module
.venv/bin/python -m pytest -m browser -q -n 16 --dist worksteal   # browser tier
.venv/bin/python -m pytest -m slow -q -n 0                       # slow tier, serial
.venv/bin/ruff check packages tests conftest.py                 # F, E9, I must exit 0
scripts/gate_commit.sh <message-file> <paths...>                # fast tier + ruff over named paths
.venv/bin/python scripts/mutation_check.py                       # 11 mutants: 9 caught, 1 stale anchor, 1 control survived; run after committing
```
Twelve areas in `tests/harness/areas.py` cover the suite (`test_test_areas.py` fails on an unnamed module); compose an
area with a tier, e.g. `-m 'pdc and not browser and not slow'`. Counts drift: quote a fresh `pytest --collect-only -q`.
Private `MPLCONFIGDIR`; lint your own paths; the mutation script refuses a file with uncommitted changes, so it runs on
the committed tree.
