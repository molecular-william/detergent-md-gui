# pdc analyses sample from the raw trajectory

**Status:** accepted, implemented in slices.
**Scope:** `detergent_pdc` analyses (`pdc-structure`, `pdc-interaction-energy`), their sources, and the sample
pipeline. No change to run stages, records, the panel or any published number.

## The problem

Every pdc analysis reads `stages/<leg>/prod/whole.xtc`, a 2.8 GB derived copy the leg's stage script builds with
`gmx trjconv -pbc mol -center` (93 s measured on the 500 ns OG run). The analyses use **at most 400 frames** of it
(2 % of 20,001), and every consumer that needs it keeps paying for that copy: the rebuild panel, a strip/restore
cycle, and 2.8 GB per production leg on disk.

## What was measured before deciding

| Check | Result |
|---|---|
| Extract 40 frames from the raw `run.xtc` by seeking (MDAnalysis offsets) | **0.2 s**, 5.9 MB |
| `gmx trjconv -pbc mol -center` on those 40 frames | **0.78 s** (so ~2.4 s for a 400-frame sample) |
| Positions of the sample-level fix vs `whole.xtc`, same frames | **1.2e-4 nm** worst difference (XTC precision) |
| Protein Rg, both | identical (2.263 nm) |
| Water–head contact counts, both | identical (0 differences over 40 frames) |
| Full `whole.xtc` rebuild for comparison | 93 s, 2.8 GB |

So a sample taken from the raw trajectory and fixed at sample size reproduces the whole trajectory's numbers to
writing precision, in seconds instead of a minute and a half.

## The design

1. **Sources stage the raw leg trajectory.** `structure.sources()` stages `prod/run.xtc` beside the chosen leg's
   `whole.xtc` when the raw file exists (it always does: it is mdrun's own output), and falls back to the segmenter's
   choice otherwise. The staged tree then holds exactly one `.xtc`, which is what `readers.chosen_trajectory` picks.
2. **Each sample is made whole at sample size.** `trjconv -pbc mol -center` runs on the extracted sample
   (`sample-raw.xtc` → `sample-whole.xtc`, and `rdf-raw.xtc` → `rdf-sample.xtc`) instead of on the whole trajectory.
   The existing `-pbc cluster` step keeps reading `sample-whole.xtc`, so the micelle is still put in one image.
3. **`pdc-interaction-energy` gets the same fix** on its own sample before `grompp`/`mdrun -rerun`, because a broken
   molecule also makes the rerun's bonded terms nonsense.
4. **Nothing published changes.** The samples still carry every atom (GROMACS `gyrate`, `sasa`, `rdf` and the rerun
   need a trajectory that matches the run's `.tpr`), and every measurement reads the same whole, clustered frames as
   before. The record states the fix in its method text.

## What this does not do (and why)

- **The stage still writes `whole.xtc`.** The Run view's frame series and the trajectory download read it; removing
  it needs that decision separately. This plan removes the *analyses'* dependency, which is what the rebuild cost
  was paying for.
- **Water is still stored in the sample.** Truncating water breaks the atom-count match with the run's `.tpr` that
  every GROMACS call in the producer relies on. Measured separately (2026-12-02): a distance shell cannot replace it
  because water exchanges completely between sampled frames (union over 400 frames = 100 % of the box water).

## Proof

- The 93 s rebuild is no longer on any analysis's path: the sample pipeline costs ~3 s.
- Numbers unchanged: same frames, same whole molecules, same cluster, same cut-offs.
- Tests pin the command sequence (whole step before cluster, raw source staged) and the fallback.

## Follow-ups

1. Drop `whole.xtc` from the stage scripts once the viewer and the download route read the raw trajectory or a
   sample; that is the 2.8 GB per leg.
2. If the water rows are ever recomputed from a stripped archive, stream them from `run.xtc` (they are minimum-image
   bead counts and need no whole molecules).
