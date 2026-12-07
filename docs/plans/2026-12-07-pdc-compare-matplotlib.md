# Plan: Compare runs figures from matplotlib, with seed ensembles and raw values

Status: **implemented 2026-12-07.** See *Build record* at the end. The visual sketch is
`docs/design/drafts/2026-12-07-pdc-compare-figures.html` (screenshot beside it; the two example figures are real
matplotlib output from synthetic numbers). No code yet.

## What the request changes

1. **Matplotlib, not hand-drawn SVG.** Every Compare runs chart is rendered on the server with matplotlib and served
   as a PNG with a download link. The page keeps the chart-kind buttons, the RDF pair selector and the
   palette choice; each re-requests the figure.
2. **Seed ensembles.** Runs created from one seed (`seed_run_id`) are one entry. Figures and tables show the
   **mean** of the entry's runs and the **sample standard deviation (SD)** across them, not one line or bar per
   replica. A run without a seed is an entry of one and shows no SD.
3. **Energy comparison.** A dedicated energy figure: the three measured pair totals (protein–water,
   protein–detergent, protein–protein) as grouped bars per ensemble, and a second panel splitting the
   protein–detergent pair into short-range Lennard-Jones and reaction-field Coulomb. The record's caveat that these
   terms are **not** a decomposition of the total potential travels with the figure.
4. **Raw density.** `Tail minus head density within 1 nm · g·nm` is printed with four decimals (raw), not rounded to
   two: the live page currently shows `0.00` for runs whose value is 0.0043, which reads like a clipped/thresholded
   number. For an ensemble it is the mean ± SD; the 1 nm is the integral's upper limit, stated in the caption.
5. **Legend by detergent.** One detergent keeps one colour from `palettes.DETERGENT_COLOURS` (the PI's rule, already
   in the palette book), and every figure legend names the detergent. Two ensembles of one detergent share the colour
   and differ by line style, marker or hatch; their legend entries name the seed and ensemble size.

## Current state (read before coding)

- The Compare runs tab is `packages/pdc/src/detergent_pdc/static/js/pdc-compare.js` (core panel module) and the
  figure data comes from `GET /api/pdc/compare` in `web/routes/pdc.py`, assembled by `web/compare.py` from each run's
  published `pdc-structure` and `pdc-interaction-energy` records. The charts are hand-built SVG in that JS; the
  existing **Download** rasterises the SVG through a canvas. There is no matplotlib in the page path.
- `pdc-compare.js` has five chart kinds (`contacts`, `rdf`, `energy`, `shape`, `distributions`), per-run colours
  (the palette book's `detergent` map is the default), an energy scatter of protein–detergent total against a typed
  measured value, and the `areaStrip` density bars whose labels are `.toFixed(2)`.
- `packages/pdc/src/detergent_pdc/palettes.py` already keys colours by detergent and its docstring names the future
  figure producer; `DETERGENT_COLOURS` is the colour source. `analysis/runs/comparison.py` pins the same rows for the
  `pdc-comparison` analysis record and its docstring says the drawn figures are the page's; the producer here should
  be importable by that analysis too.
- The compare rows carry `run`, `label`, `detergent`, `aggregation_number`, `protein`, `leg`, `frames`,
  `thresholds`, contacts, RDF curves/peaks, shape, aggregation, `energy.pairs` (three pairs with LJ/Coulomb/total
  means and SEM), `attempt` and comparability. They do **not** carry `seed_run_id` today; the route can read it from
  the job row (the compare route already reads the job/manifest) and add the ensemble grouping.
- Matplotlib is installed for the analysis figures (`pdc-structure` writes PNGs); use the Agg backend, a private
  `MPLCONFIGDIR` is already the test convention.

## Design

### Figure producer and route

- New `packages/pdc/src/detergent_pdc/web/compare_figures.py` (pure, no Flask): `render(chart, rows, groups, options)`
  returns bytes for `png`/`svg`; one function per chart kind; shared style (palette, grid, title/axis/notes). It
  imports `palettes.DETERGENT_COLOURS` and is importable by the `pdc-comparison` analysis.
- New route `GET /api/pdc/compare/figure.<png|svg>` with the same selection parameters as `/api/pdc/compare`
  (`runs`, `chart`, `rdf_pair`, `palette`) and the typed measured values only where the energy scatter needs them
  (the page can send them, or the route reads the pinned/typed values; decide in implementation). It answers the
  image with the right content type; 400 for an unknown chart/too many runs, 404 for no published record. Figures are
  rendered per request; nothing is stored in a run or the workspace.
- The compare route also returns the **ensemble grouping**: each row gains `seed_run_id`, and a `groups` list
  (`{key, label, detergent, seed, members: [run ids], n}`) so the page and the figure route agree on the families.

### Ensembles

- A group key is the seed id when present, else the run's own id. The group's **number** is the mean of its members'
  values; the **SD** is the sample SD (`ddof=1`); `n=1` shows a dash, never 0. The group's label is
  `<detergent> · seed <seed label/id>` (or the run label for a singleton).
- Curves (RDF): the members' curves are put on a common radius grid (the overlap of their ranges, capped by the
  record's `rdf_rmax_nm`), averaged, and drawn with a ±1 SD band. Only the ensemble is drawn; no member lines. The table shows the
  group mean ± SD.
- Contacts, shape, distributions and the energy bars use the same group mean/SD. The conditions table groups by
  ensemble; the member list is available under each group.

### Energy

- Panel A: grouped bars, x = the three pair totals, one bar per ensemble, total mean ± SD (kJ/mol); the zero line is
  drawn. A single run's error bar is its record's SEM (label it; an ensemble's is the SD across replicas).
- Panel B: the protein–detergent pair split into LJ-SR and the reaction-field Coulomb, per ensemble (stacked or
  grouped; draft uses grouped); the caveat is in the caption.
- Panel C: the measured-value scatter (typed value vs the protein–detergent total) with the least-squares fit and R²,
  kept as its own panel because it answers the calibration question, not the ranking question. The typed values stay
  in the table/form; static figures cannot be edited on the canvas.

### Density

- Replace the length-as-value bar strip with a plain table: ensemble, raw value (mean ± SD), member values; four
  decimal places (or three significant figures for very small values). The caption says the 1 nm is the integration
  limit. No normalisation or bar-length scaling.

### Legend, colours and downloads

- Colour = detergent (`palettes.DETERGENT_COLOURS`, unknown → `OTHER`); family distinction by line style/marker/hatch;
  the legend names detergent + seed + n. The palette selector can remain as an override for an unlisted detergent but
  the default is the detergent book.
- Each figure has **Download PNG** (PNG only; SVG was declined). A "Download all" ZIP is out of scope unless
  asked.

## Tests

- Unit: the aggregation math (mean/SD, n=1, missing members), each chart kind returns a PNG with the right magic
  and a non-empty legend, the density value keeps four decimals, the colour map is detergent-keyed.
- Integration: `/api/pdc/compare/figure.png` with fixture runs (content type, 400/404), the compare route's `groups`
  shape.
- Browser: the figures render as `<img>`; the chart-kind and pair controls re-request; download links exist; the
  density table shows four decimals; an ensemble table shows mean ± SD; legends name the detergent.
- No GROMACS; fixture records only. The existing compare browser tests are updated, not weakened.

## Confirmed decisions (2026-12-07)

1. **Ensembles:** show only the ensemble mean ± SD. No individual replica lines.
2. **Energy:** keep all three panels — the pair totals, the protein–detergent LJ/Coulomb split, and the measured-value
   scatter.
3. **Static figures:** accepted. The typed measured values move into a table; the on-canvas annotation editor and the
   hover annotations go away.
4. **Downloads:** PNG only.


## Build record (2026-12-07)

- **Backend.** `web/compare.py` adds `seed_run_id`/`family_key` to a row, `groups(rows, seed_labels)` for the selected
  runs (members are only the selected rows) and `mean_sd()` with the sample SD (`ddof=1`, n=1 → null).
  `web/compare_figures.py` is the pure matplotlib producer: Agg, BytesIO, PNG only, colours from
  `palettes.DETERGENT_COLOURS` (unknown → `OTHER`), same-detergent families distinguished by line style/marker/hatch,
  and a legend naming detergent + group + n. It draws the five chart kinds: contacts (protein/water × head/tail),
  RDF (the selected pair's group mean with a ±1 SD band on a common grid), energy (pair totals, protein–detergent
  LJ/Coulomb split, measured scatter + fit), shape (Rg, anisotropy, surface), distributions (per-group Rg vs κ² with
  SD crosshairs). `GET /api/pdc/compare` returns the `groups`; `POST /api/pdc/compare/figure.png` takes
  `{runs, chart, rdf_pair, measured}` and returns the PNG (400/404 mapped by the module; an unanalysed run renders the
  empty-state PNG).
- **Front end.** The compare template and `pdc-compare.js` show one static `<img>` per chart from the POST, with a
  **Download PNG** button; chart-kind buttons, the RDF pair selector and the run selection re-request it. The page has
  an **ensemble summary** table (mean ± SD of the selected members' Rg, aggregation, the four contact groups and the
  three pair totals), a **raw four-decimal** tail−head density table (group, value ± SD, n; no bars), a
  measured-values table feeding the energy scatter, and a detergent legend. The palette selector, per-run colour
  inputs, the on-canvas annotation editor and the canvas rasterisation are gone. The pinned comparison keeps its
  existing validator by expanding the ensemble measured values to each member and collapsing them back on restore.
- **Tests.** 34 new unit/integration tests (grouping, every chart, the route), 7 new browser tests; the existing
  compare browser tests updated. Targeted compare + structural suite 99 passed; pdc browser 168; whole fast tier
  **3457 passed / 1 xfailed**; whole browser tier **482 passed**; ruff and `node --check` clean.
- **Ceilings.** The summary's contact/energy columns use the recorded group means; the density table has no member
  column; a selected seed row is its own group of one because it carries no `seed_run_id`; the measured scatter is one
  point per selected group; the pinned `pdc-comparison` record still pins per-run annotations.
