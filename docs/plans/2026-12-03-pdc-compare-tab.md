# Compare runs: a tab in the protein-detergent workspace

**Status:** plan. The draft is reviewed (`docs/design/drafts/2026-12-02-pdc-run-comparison.html`); the decisions below
are the user's. Slice 1 is approved.
**Scope:** a new `compare` tab in the protein-detergent workspace, one read-only route that assembles the selected
runs' published records, a palette book shared by the page and a future producer, and the first chart (contacts).
No analysis record, no run file and no trajectory is read or written by this work.

## Why

The two papers behind this (`ja6b08742`: short-chain detergents destabilise GPCRs; `acs.biochem.0c00183`: branched
detergents stabilise them) compare a **series of conditions** in five figure shapes: grouped bars with error bars,
a scatter against an experimental value with a fit and R², overlaid or small-multiple distance profiles, line profiles
over a molecular coordinate, and 2-D population maps. Our per-run analysis records already publish every number those
figures need — contact means, SEMs and series, the full RDF arrays, protein SASA, shape numbers, aggregation and the
receptor interaction energy — so a comparison is a read-and-plot problem, never a recompute.

## Decisions (the user's answers)

1. **Another tab** in the protein-detergent workspace, not a separate workspace module.
2. **Attempt**: the same one the run's PDC analysis panel last showed — the newest **published** attempt of the same
   kind. While a newer attempt is running, both read the previous published one; the table prints the attempt id.
3. **Mismatched runs are hatched and flagged**, never silently plotted: hatched = the run's own colour at reduced
   opacity with diagonal stripes, still readable but visibly pencilled in and excluded from any ranking or fit;
   flagged = the reason stated in the rail row, the conditions table and the bar's hover text.
4. **Colour**: detergent colours by default (a detergent keeps one colour, the PI's rule), with a palette menu
   (matplotlib `tab10`/`tab20`, seaborn `deep`/`muted`/`bright`/`colorblind`/`pastel`/`dark`) and per-run overrides.
5. **Slice 1** = rail + conditions table + contacts chart, read-only.

## Data contract

One new route in the pdc blueprint: `GET /api/pdc/compare?runs=<id,id,...>`.

- **Request**: 1–12 run ids. Each must exist and be `run_type == 'pdc'`; anything else is a 400 naming the id.
- **Response**, one object per run:
  - `run`, `detergent` (the residue), `aggregation_number`, `protein`, `label`;
  - `leg` — the record's own leg name and stage (assessment vs extension);
  - `attempt` — the id of the newest published `pdc-structure` attempt (the `newest_published` rule the panel uses),
    or `null` with `not_measured: true`;
  - `frames` and `thresholds` (`contact_nm`, `water_cutoff_nm`, `rdf_bin_nm`, `rdf_rmax_nm`) from the record;
  - `contacts.groups` — `first`, `second`, `unit`, `mean`, `sem` (the per-frame series is not sent by this route; the
    distributions slice will ask for it explicitly);
  - `rdf` — the entries with their arrays, `sasa` and `shape` summaries, `aggregation` (for later slices);
  - `comparability` — `{ok: bool, reasons: [str]}`.
- **Comparability rules, in one server-side function** (the only place that decides):
  - the contact cutoff, the water cutoff and the RDF bin must agree across the selection; a run that differs is
    flagged with the field and both values. `rdf_rmax_nm` is stated by the row but **not** compared: it is half the
    run's own shortest box edge, so two runs in different boxes always differ there (measured: DDM 6.3186 nm vs OG
    6.3927 nm) and flagging it would make a comparison of otherwise identical measurements impossible; a drawn curve
    is clipped to the selection's common limit instead;
  - the contact `unit` must agree; a record with no `unit` counts bead pairs (pre-molecule-count attempts), so it is
    flagged against molecule-count rows;
  - the production leg must agree (an assessment-leg number is not an extension-leg number);
  - a run with no published `pdc-structure` is `not_measured`, never zero.
- **Palettes** are part of the response: the detergent book plus the eight preset lists, read from one Python module
  (`detergent_pdc/palettes.py`) so the page and the future figure producer cannot disagree.

## The tab

- `feature.py`: `tabs` gains `compare`; `panels` gains `('compare', ('Compare runs', '▤'))`; `tab_ids` gains
  `('compare', 'compare')`; `panel_modules` gains `'compare': ('js/pdc-compare.js', 'createPdcCompare')`.
- New fragment `templates/panels/compare.html` with `<section id="compare" … {% if panel != 'compare' %} hidden{% endif %}>`;
  the shell includes it from the feature's templates, so no engine file names the feature.
- New module `static/js/pdc-compare.js` exporting `createPdcCompare()` with `mount()`, shaped like
  `createPdcAnalysis`. It fetches `/api/jobs` for the run list and `/api/pdc/compare` for the selected runs.
- New styles in `pdc.css`: the rail, the chart card, the colour row, the hatched bar pattern, the conditions table.

## Slices

1. **The tab and the contacts chart** (approved). Route + comparability + palette module and their unit tests; tab
   registration + fragment + module; the rail with filter and selection, the conditions table, the two-unit contacts
   panels with SEM whiskers, the hatched flag, the palette menu and per-run overrides (kept in `localStorage` per
   browser), CSV export. Browser test: the tab renders, selecting a run adds a bar group, a flagged run is hatched,
   switching the palette changes the fills.
2. **Radial distribution**: overlay/small multiples and the tail-minus-head area scalar.
3. **Energy against a typed measured value**: the annotation editor; the typed numbers live in the comparison payload,
   never in the run.
4. **Shape and distribution charts**, then PNG export (serialise the SVG to canvas).
5. **`pdc-comparison` as an analysis kind**: a recorded attempt with the figure, the palette, the overrides and the
   source attempt ids, so a paper figure is reproducible.

## What does not change

- No analysis record, no attempt, no run file, no trajectory is read or written; the page reads published JSON only.
- The conditions table and the chart print the attempt ids, so a figure can always be traced to the numbers.
- Nothing in the run pipeline: this is a reader.

## Risks

- Old records: `unit` is absent on attempts that predate the molecule-count change, so the comparability rule must
  treat "no unit" as bead pairs and flag it against molecule rows.
- Leg mismatch: the analysis docs already say a removal-off run's assessment numbers may not be compared with another
  run's extension; the flag enforces it.
- Selection size: the route caps at 12 runs, and the page requests them in one call; the run list itself is the
  existing `/api/jobs` answer, no new index.
- Palette drift: one Python book served to the page; the JS must not keep its own copy once the route exists.

## Acceptance

- The new tab opens in the protein-detergent workspace, lists completed runs with their attempt ids, and draws the
  contacts panels for the selection.
- A run with a differing cutoff or unit is hatched, flagged with the fields that differ, and left out of rankings.
- The palette menu switches every series colour and a per-run override wins over it.
- The attempt id shown equals the one the PDC analysis panel reads for that run.
