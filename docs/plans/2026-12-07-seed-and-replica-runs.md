# Plan: seed runs and replica simulations for protein-detergent

Status: **decisions confirmed 2026-12-07; ready for implementation.** No code yet. The panel sketch is
`docs/design/drafts/2026-12-07-seed-and-replica-runs.html`.

## The protocol this adds

The paper's workflow: restrained equilibration, then a short unrestrained run that becomes the **seed**, then several
independent production runs started from that seed with different initial velocities, then a convergence analysis of
the ensemble.

The pdc chain already has the pieces. `03_minimisation → 04_nvt → 05_npt` is the restrained equilibration; the
`06_assessment` leg is unrestrained production, and with out-of-micelle removal off, 07–10 are skipped. A 5 ns
`06_assessment` is therefore a seed **without a new stage**. A replica needs one new start stage: it reads the seed's
final coordinates and topology, draws fresh velocities, and runs the production leg for its own duration.

## Proposed behaviour (science defaults, for confirmation)

1. **Seed run** — one pdc run, **10 ns** of unrestrained production from the NPT state, then stop (editable; the
   duration is a setting). Stages 01–06 run; 07–10 are skipped by default (removal and back-map are off, editable).
   Automatic analyses are off: a seed is a starting state, not a measurement. The seed's
   `06_assessment/prod/run.gro` and `system.top` are the seed state.
2. **Replica runs** — N independent pdc runs created from one completed seed, each **300 ns** by default (editable),
   N = 5 by default. A replica does not rebuild or re-equilibrate: it copies the seed's final coordinates and the
   small topology tree, draws fresh velocities at 300 K with its own recorded seed, and runs the production physics
   at 20 fs. Stages 01–05 and 07–10 are skipped. Each replica gets its own directory, console log, checkpoint and
   trajectory. Replicas are production-only.
3. **Velocities** — every replica has a distinct `gen-seed`; the value is recorded in the run's manifest and shown in
   the family panel. The replicas share coordinates and topology only.
4. **Convergence** — a new pdc analysis on the seed, queued when the last replica completes. It reads the replicas'
   published `pdc-structure` records (no trajectories, the `pdc-comparison` pattern) and reports per-replica traces,
   the ensemble mean ± SEM over time, and the last-window means for Rg, micelle shape, aggregation number, the four
   contact groups and the RDF peaks. **Report only: no pass/fail verdict** (confirmed 2026-12-07).
5. **Cost** — the panel shows total sampling, an estimated trajectory size and that replicas queue one at a time on
   the GPU. Measured on a 192-DDM pdc box: 100 ns of `06_assessment` trajectory is **2.57 GB**, i.e. ≈ 7.7 GB per
   300 ns replica, so five replicas are ≈ **39 GB** plus overhead; the 10 ns seed is ≈ 0.26 GB. Admission already
   enforces per-run and total storage quotas.

## Run model

Rows keep one run per directory; a family is a set of rows linked by the seed.

- `protocol_role`: `single` (absent = single), `seed`, `replica`.
- Seed row: `seed_ns` in settings (default 10, editable), `replica_plan` (optional, for a one-click future), label
  `<detergent> seed 5ns`. The `06_assessment` stage's display name is **Seed (unrestrained)** for a seed run; its
  directory stays `06_assessment` so the existing readers keep working.
- Replica row: `seed_run_id`, `replica_index` (1…N), `replica_count`, `replica_seed` (the velocity seed),
  `replica_ns` (default 300, editable), label `<seed label> r<i>`. Its stage plan is one stage, **Replica production**
  (`06_replica/pdc_replica.sh`), whose script copies the prepared start files, runs `grompp` with
  `replica.mdp` (`gen-vel=yes`, `gen-seed=<replica_seed>`, `nsteps` for `replica_ns`) and `mdrun`.
- The replica's start state and topology are **copied at prepare** into its own run, with source and sha256 in
  `inputs.json`: the seed may be moved or renamed later and the replica still reads its own bytes. The seed's
  `02_system/cg/` tree and `inputs/detergent_CG.itp` are small; the start structure is a few MB.
- Automatic analyses: a replica queues the pdc default set (structure and interaction energy). A seed queues none.

## Creation flow

- **Seed**: New run panel → protocol **Seed run** → one job with the seed duration (default 10 ns). Removal,
  extension and back-map default off and stay editable; turning removal on for a seed only records the decision,
  so a family normally leaves it off.
- **Replicas**: New run panel → protocol **Replicas from a seed** → choose a completed seed (the selector lists
  seed-role runs), count (default 5) and length (default 300 ns) → one request creates N rows with distinct velocity
  seeds, queued on the GPU. The seed's Run view offers the same **Start replicas…** action.
- **One-click seed + replicas** is deliberately a later step: it needs a seed-role completion hook and `blocked`
  replica rows. The two-step flow is the smallest complete path and keeps the seed as a visible checkpoint.

## Retention, rename and delete

- Deleting a seed that has replicas is refused with the existing retained-consumer sentence; the replicas' own
  copies keep working, but the provenance link and the family view need the seed row.
- Renaming a seed adds `seed_run_id` to the rename's cross-reference keys, so the replica rows and manifests follow;
  the copied start files do not move.
- Deleting a replica is normal. A convergence record already published stays as measured; a new one is a new attempt.

## Analyses and family view

- New kind `pdc-convergence` (pdc feature). Its `sources(run_dir, payload)` scans the workspace's runs for
  `seed_run_id == seed`, requires a published `pdc-structure` attempt for each replica, and stages those records plus
  each replica's manifest (the `pdc-comparison` pattern). The producer writes one record with the per-replica series,
  the ensemble statistics, the observables and the caveat that no tolerance was applied.
- The seed's Run view gets a **Replicas** panel: the family rows with status and length, the family sampling total,
  and the convergence record/figure when it exists. The Runs table keeps its one-row-per-run listing; a replica card
  names its seed and index in the identity line.

## Panel (see the draft)

A new **Replica protocol** card sits beside the existing run settings:

- Mode: **Single production run** (default) · **Seed run** · **Replicas from a seed**.
- Seed: duration (10 ns), a note that the run stops after it, and the removal/back-map toggles (off by default).
- Replicas: seed selector, count (5), length (300 ns), the velocity-seed line (e.g. `101–105`, recorded), convergence
  on/off, and the cost line (total sampling, estimated trajectory bytes, queue note).
- The Workflow diagram and Review summary gain the seed/replica/convergence rows.

## Tasks, in order

1. Adapter: `seed_ns`/`replica_ns`/`replica_count`/`replica_seed` settings and bounds; role-aware stage plan;
   seed role (06 renamed, analyses off); replica prepare (copy + verify the seed, write `replica.mdp`, one stage);
   `validate_payload`/`prepare` refusals (unknown seed, unfinished seed, missing start files, a replica of a
   replica). Unit tests for the adapter and the start files.
2. Engine: `Coordinator.create_replicas(seed, count, ns)` (distinct seeds, labels, queued admission);
   `protocol_role`, `seed_run_id` and the family fields in the row; delete/rename/retention handling; the family
   lookup used by the analysis and the view.
3. Routes/UI: seed mode on the existing create route; `POST /api/pdc/replicas` for the family; the seed selector;
   the new card, workflow and review rows; the Run view Replicas panel.
4. Analysis: `pdc-convergence` kind, sources hook, producer and figure; queue it on the last replica's completion.
5. Tests: unit (settings, prepare, rows), integration (create family, queue, retention, rename links), browser (mode
   toggle, seed selector, summary, family panel), analysis fixture, gate.
6. Docs: HANDOFF; this plan's status and measurements; the draft re-rendered after any UI change.

## Confirmed decisions (2026-12-07)

1. Seed length **10 ns** at the production timestep (20 fs), from the NPT state. Editable.
2. **5 replicas of 300 ns** each. Both numbers editable.
3. Fresh velocities only (no re-minimisation, no short ramp). The existing 100 ps ramp stays the fallback if LINCS
   failures appear.
4. Out-of-micelle removal and back-map are **off by default**; both stay editable. A seed with removal on only
   records the decision — the family should normally leave it off.
5. Convergence reports all `pdc-structure` observables and the ensemble SEM. **No pass/fail.**
6. Replicas are **production-only** (no extension or back-map).
7. **Two-step flow first** (seed, then start replicas); one-click seed + replicas is a later convenience.
