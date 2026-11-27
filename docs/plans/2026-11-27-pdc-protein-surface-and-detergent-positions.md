# PDC analysis: protein surface (SASA) and bound-detergent positions

Status: implemented 2026-11-27; user's four decisions recorded below. Extends `pdc-structure` (no new kind).

## What the panel gains

1. **Protein SASA figure.** Population curves (x = SASA nm², y = population) for the protein's **hydrophilic**,
   **hydrophobic** and **total** solvent-accessible surface over the sampled frames, modelled on the uploaded
   DDM/OG figure.
2. **Spatial-distribution figure.** Two representative detergent molecules, one panel each: the head-group centre of
   mass in every sampled frame, drawn in the protein's frame over a grey protein trace.

Both are extra figures on the existing `pdc-structure` record, so they share its one bounded sample, one Compute
button, one attempt and one download bundle. No new analysis kind, no new stage, no `gmx spatial` cube.

## The user's decisions (2026-11-27)

- SASA figure form: **distribution curves**, like the uploaded figure (not a time series, not both).
- Probe: **0.191 nm**.
- Occluders: **protein surface in the complex, detergent beads occlude**; water and ions do not.
- Spatial figure: **two panels, one molecule each, direct COM points** (not a `gmx spatial` density grid).

The method is the CG bead surface already used in this repository (`encapsulation.atom_sasa_nm2`,
`biotite.structure.sasa`, Shrake–Rupley), with radii from the run's own Martini 3 bead types. This is a bead-level
surface and the record says so; it is not an all-atom SASA and is not comparable with one.

## Method

Everything runs on the existing whole-leg sample (`sample.xtc`, at most `readers.MAX_FRAMES` = 400 frames, uniform
stride), already clustered on the detergent by `gmx trjconv -pbc cluster`. `pdc-structure` already reads that file
once with MDAnalysis in `_measure`; the new measurements join that pass.

### Assembly (one periodic image)

The sample is one image of the **detergent**; the protein may sit across a box face. The producer keeps the clustered
detergent coordinates untouched (a micelle can be wider than half a box and must not be re-shifted molecule by
molecule) and moves the protein as one rigid body:

- each protein chain is shifted to the image nearest chain 0, so the protein stays whole;
- all protein atoms are then translated by the minimum-image vector between the protein centre of mass and the
  detergent centre of mass.

This is a pure translation of the protein; the detergent geometry and any protein–detergent contacts are unchanged.
The same assembled coordinates feed the SASA, the distances and the alignment.

### Bead types, radii and polarity

- Protein beads and types: the run's own martinize output, `stages/<system>/cg/molecule_*.itp`, read through
  `dashboard.analysis.runs.structures.read_moleculetype` (the reader `pdc_topologies` already uses). Chain order is
  the trajectory's leading-atom order.
- Detergent beads and types: the staged `inputs/detergent_CG.json` (`beads[].type`); this file is already a source.
- Radius from the type's size prefix: `R` 0.264 nm (no prefix), `S` 0.230 nm, `T` 0.191 nm. This is the same
  table the CG SASA convention (`RADII_NM`) uses.
- Polarity from the type's base letter after an optional size prefix: `Q`/`P` = hydrophilic, `N`/`C` = hydrophobic.
- A missing/mismatched protein topology does not fail the analysis: the SASA is not reported (a state, not a zero)
  and a caveat names the reason. A protein-free run reports neither new figure as a measurement.

### SASA

For each sampled frame: Shrake–Rupley over **all protein + detergent beads** (probe 0.191 nm, 1000 points, the
house implementation), then sum the per-bead areas of the **protein beads only**, split by polarity. Total =
hydrophilic + hydrophobic. The per-frame values are kept as a series in the record and drawn as a Gaussian KDE
(scipy, already a dependency) with each mean marked.

Cost measured on `OG_2ydo_123_libconf_500ns-4`: 1474 beads, 0.025 s per frame after the first call → about 10 s for
393 frames, against the current ~85 s producer.

### Spatial selection and coordinates

- Head beads = the detergent's non-tail beads (the same definition the RDF head COM uses).
- Per frame: protein COM, each molecule's head COM, and the minimum-image distance between them.
- Also per frame: whether **any** detergent bead is within 0.6 nm of any protein bead (`contact_nm`, the run's own
  contact distance). This is the "not a free detergent" gate and the reported `contact_share`; head-only contact is
  reported too, because the head may point away while the body is bound.
- Selection: detergents whose body is in contact in at least half the sampled frames, ranked by the **lowest mean
  head-COM → protein-COM distance**, first two. If fewer than two qualify, the lowest mean distance fills the row
  and the record says so. The rule, the chosen names and every number are in the record.
- Alignment: Kabsch fit of the protein **backbone (BB) beads** in each frame onto frame 0; positions are relative to
  the protein COM, so the picture is translation- and rotation-free. Only rigid-body motion is removed.

One point per sampled frame; the sample is bounded (400 frames) and autocorrelated, so the cloud is a visit map, not
a free-energy density.

### Figures

- `pdc-structure-sasa.png`: the three KDE curves (blue hydrophilic, amber hydrophobic, near-black total), means
  marked, the three means in the legend, probe/occluder/radii in the figure note.
- `pdc-structure-spatial.png`: 1 × 2 panels, protein backbone trace and light bead cloud in grey, one detergent's
  head-COM points per panel (blue, amber), same axis limits and view; title per panel names the molecule, its mean
  distance to the protein COM and its contact share; note states the sample, alignment and selection.

Both follow the existing figure house style (`structure._figure`, `_note`, dpi 150, one PNG per metric, published
even when the metric is not measurable: an absent picture is drawn as "not measured", never silently dropped).

## Record contract (schema 3)

Schema stays backward-compatible: v2 readers ignore the new keys; new readers treat a missing key as "not measured".

```json
"sasa": {
  "method": "Shrake–Rupley over protein + detergent CG beads ...",
  "probe_nm": 0.191,
  "radii_nm": {"R": 0.264, "S": 0.230, "T": 0.191},
  "occluders": "protein and detergent beads; water and ions do not occlude",
  "rule": "hydrophilic = bead type base Q or P; hydrophobic = N or C",
  "hydrophilic": {"mean": 0.0, "sem": 0.0, "series": {"time_ns": [], "values_nm2": []}},
  "hydrophobic": {"mean": 0.0, "sem": 0.0, "series": {"time_ns": [], "values_nm2": []}},
  "total":       {"mean": 0.0, "sem": 0.0, "series": {"time_ns": [], "values_nm2": []}},
  "figure": "pdc-structure-sasa.png"
},
"spatial": {
  "definition": "head-group centre of mass, one point per sampled frame",
  "selection": "body within contact_nm in at least half the frames, lowest mean head COM -> protein COM distance",
  "alignment": "Kabsch on protein backbone beads to frame 0; coordinates relative to the protein COM",
  "contact_nm": 0.6,
  "molecules": [{
    "name": "OG34", "head_beads": ["S1A", "S1B", "S1C", "S1VS"],
    "mean_distance_nm": 0.0, "max_distance_nm": 0.0,
    "contact_share": 0.0, "head_contact_share": 0.0,
    "distance_nm": [], "positions_nm": [[0, 0, 0]]
  }],
  "figure": "pdc-structure-spatial.png"
}
```

`figures` gains `pdc-structure-sasa.png` and `pdc-structure-spatial.png`; `schema_version` becomes 3; the kind's
description names the protein surface and detergent positions; two caveats state the CG-bead limit and that the two
molecules are a display choice.

## Panel

`packages/pdc/src/detergent_pdc/static/js/pdc-analysis.js`:

- `FIGURES` gains `sasa` and `spatial`.
- after the RDF/protein-contact figure row, a heading **Protein surface** and one two-column row with the two new
  figures; captions state what each is and that the SASA is a CG bead surface with detergent occlusion.
- a record without the keys renders exactly as today (no row, no error); a failed attempt keeps the old record.

The Run view's `Structure and interactions` section changes only if it can show a number honestly; the figures are
the PDC analysis tab's, so the Run view is left as is.

## Tests

Unit (`packages/pdc/tests/unit/test_pdc_structure_analysis.py`, plus a new file for the new pure units):

- type → radius/polarity parsing for `R/S/T` prefixes, suffix variants (`SP1r`, `TC4`, `TP1dq`, `SQ3p`, `P2`, `Q5n`);
- a synthetic complex (a few beads) whose SASA is analytic or a monotonic case: occluding bead reduces the protein
  area, removal restores it, hydrophilic/hydrophobic split sums to total;
- protein topology parsing and the topology/protein order check (mismatch → not measured, not a crash);
- selection: a synthetic distance matrix picks the lowest mean-distance, in-contact molecules and never a free one;
- the two figures are published, non-empty PNGs and named in the record even when not measurable;
- report keys/schema/caveats.

Browser (`packages/pdc/tests/browser/test_pdc_analysis_browser.py`): a record carrying the two new figures renders
both images, their downloads and the Protein surface heading; a record without them is unchanged.

Tier: `-m 'pdc and not browser and not slow'`, the PDC browser module, and the fast tier + ruff at the gate.

## Verification

- Direct producer run on `OG_2ydo_123_libconf_500ns-4` with the dashboard untouched (the live run
  `OG_2ydo_130_libconf_500ns_2nm_gap_131312` is not disturbed): record keys, figure files, values, wall time before
  and after. The dashboard is restarted only when no run is active, as the house rule requires.
- The prototypes in `docs/design/drafts/2026-11-27-pdc-protein-surface/` show the expected figures before wiring.

## Out of scope

- `gmx spatial` cubes, isosurfaces, VMD screenshots, free-energy surfaces.
- An AA SASA or a comparison with the uploaded all-atom numbers.
- The Run view's Analysis card figures; the PDC analysis tab is the requested surface.
- A new analysis kind, payload thresholds, or a separate sampling stride.
