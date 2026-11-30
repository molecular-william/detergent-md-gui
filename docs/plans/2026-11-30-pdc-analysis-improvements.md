# PDC analysis improvements: figure rows, options, info tips, run index, green dark mode

Status: implemented 2026-11-30. User decisions: **B** (700 px cap only, keep the 1fr split); micelle-only runs
**searchable only** (not in the default list) and loadable; forest-green dark theme with teal running; native
grouped select + filters. Draft UI:
`docs/design/drafts/2026-11-30-pdc-analysis-improvements/index.html`.

## What was asked

1. The Rg / asphericity / relative-shape-anisotropy plot should be the same height as the aggregation plot beside it.
2. The SASA plot should be shorter and the representative-detergent plot taller, so those two match.
3. The thresholds options box should be a little wider.
4. The permanent subtext under the Radial distribution, Contacts and Receptor interaction energy tables should
   move into an info circle beside each table title.
5. As runs grow, the PDC analysis run chooser needs a searchable index by protein and detergent; micelle-only runs
   should not be offered.
6. Dark mode should be green.

## Measurements (live panel at a 1700 px window)

- Each figure cell is 794 px wide; image height is width × intrinsic aspect (figures are displayed `width:100%`).
- Micelle row: shape `11×9` renders 794×651.5; aggregation `10×6` renders 794×480.4 (1.36× taller).
- Protein-surface row: SASA `9×6` renders 794×532.7; spatial `11.5×5.4` renders 794×378.1 (1.42× taller).
- Options: the right column is 794 px but `.analysis-options` is capped at 620 px; at 1280 the column is 584 px, so
  the cap is inert there. The browser test pins `options.width <= 621`.
- Run list: 14 completed pdc runs today, 9 with a recorded protein and 5 micelle-only. The summary has no
  `protein`; the job record and every pdc manifest do. `/api/jobs` caps at 100 rows per page.
- Dark theme: one palette block plus blue-tinted literals; one browser test pins two RGB values.

## Evaluation and proposed changes

### 1 + 2. Equal figure heights

Recommended: give every per-metric figure the **same 10 × 6 in canvas** at 150 dpi (1500 × 900 px):

- `draw_shape_figure` 11×9 → 10×6 (aggregation is already 10×6). The three stacked panels remain readable
  (2 in per panel, the same text scale as the existing 10×6 RDF/aggregation figures).
- `draw_sasa_figure` 9×6 → 10×6; `draw_spatial_figure` 11.5×5.4 → 10×6.
- At 1700 px every figure row then displays at 480.4 px, matching the aggregation and RDF rows.
- Wrap the spatial panel title after the mean distance so two lines fit at the narrower panel width:
  `OG34 head COM · mean 2.13 nm` / `in contact 78% of frames`.
- Fix the pre-existing footnote/x-label collision by reserving a bottom band in the shared `_note()` helper
  (`get_layout_engine().set(rect=(0, 0.055, 1, 0.945))` — the rect is `[left, bottom, width, height]`, so the
  height stops at the top of the figure) instead of the one-off line in `draw_sasa_figure`.
- Pin the seven PNGs' pixel size in the producer unit test (1500×900). A browser assertion cannot see this: the
  browser fixture serves 1×1 PNGs, so all image aspects are identical there.
- Old published attempts keep their old-size PNGs until recomputed; their rows may remain uneven. That is a
  display-only state, not a failure.

### 3. Wider thresholds box

Chosen: **B**, `.analysis-options { max-width: 700px }` with the existing 1fr/1fr top grid (no ratio change).

- At 1700 px: options reach 700 px with no stats change; at 1280 the column limit is 584 px, so the change is
  not visible there.
- Only test change: `assert options.width <= 621` becomes an approximate 700 assertion; `grid_columns(top)==2`,
  `assert_right_of(...)` and the narrow-window stacking test stay valid.

### 4. Info circles for the three tables

Recommended: a real button (house pattern, scoped to `.pdc-analysis`) next to each table title:

- `subHead(title, chips, help)` appends `<span class="field-help"><button class="info-btn" …>` plus a
  `span.setting-tip[role=tooltip]`; the button has an accessible label and `aria-describedby`.
- Hover shows, keyboard focus shows, click/tap pins, Escape and outside click close. The engine already closes
  `.setting-tip.is-open` globally (new-run.js document handlers); the PDC buttons reuse the class names.
- Tooltip contents: the existing RDF hint (dynamic head group/window text included), the contacts hint, and the
  interaction method + "not additive" note. The tip width is capped to the card so the three-column row cannot
  overflow; dark colours follow the theme variables.
- The RDF/Contacts/Interaction cards lose their permanent `<p class="pds-hint">`. The scientific caveats remain in
  the record's visible caveat list below the tables.
- Trade-offs: hidden text is a discoverability/print cost; the button is keyboard-accessible and
  `role=tooltip` text is announced on focus. The existing tests that read the hint text still see it in
  `textContent`; they must open the tip and assert it is visible, or they would stop proving reachability.
- Test additions: hover/focus/click/Escape/outside-click, one dynamic RDF tip, no horizontal overflow.

### 5. Run index, search and micelle-only exclusion

Recommended: a **native grouped select + three filters**, not a custom listbox:

- Backend: add `protein` to `views.VISIBLE_FIELDS`; in `run_view`, after the manifest is known, use the manifest's
  `protein` when the job record has none (summary and full modes). This keeps `summary ⊆ full`; micelle-only rows
  have no key and stay excluded. No second field: the client derives `2ydo` from the path basename, the same rule
  the pdc run label uses.
- Request `?run_type=pdc&limit=100` (the route supports it) so other run types cannot starve the pdc list; fetch
  further pages while `total` says more than the page (bounded, e.g. 500) and disclose any truncation in the count
  line. The 100-row cap is real today and will be reached as runs grow.
- UI: Search (label/id/protein/detergent, all words must match), Protein select, Detergent select, and the run
  select grouped by `<optgroup label="2ydo">`; a `role="status"` count line says how many completed runs are
  offered and how many micelle-only runs are searchable. Filters disabled until the list arrives; zero matches
  shows a placeholder, never an empty silent list.
- **Micelle-only runs are searchable, not listed by default.** With an empty search the default list is
  protein–detergent runs only. A non-empty search that matches a micelle-only run adds a "Micelle-only · no
  protein" group; selecting one loads it and shows the existing "This run has no protein." notice (the pdc
  structure analysis supports no-protein runs). The protein filter is not applied to micelle-only entries because
  they have no protein; the count line says so when a protein filter is active.
- Keep the doors: `?run=<id>` and `window.pdcSetRun` still select a run that the active filters hide; the picker
  gets a transient "Selected run" option (`… · outside the filter`) so the control is truthful. A micelle-only
  run selected explicitly still loads and shows the no-protein notice. This preserves the Run view and documented
  deep-link contract.
- Tests: summary protein (record, manifest fallback, empty), optgroups/filter counts, zero-match state, hidden
  selected run, micelle-only not offered, pagination/truncation, deep link and `pdcSetRun`, stub `?run_type=pdc`.

### 6. Green dark mode (accepted)

Palette (contrast held AA; light theme stays blue):

| token | value | token | value |
|---|---|---|---|
| `--bg` | `#0b1410` | `--line` | `#263b31` |
| `--surface` | `#121e18` | `--ink` | `#d5e8dd` |
| `--surface-2` | `#17251e` | `--muted` | `#86a999` |
| `--surface-3` | `#1e3128` | `--accent` | `#1f7f4e` |
| `--card` | `#121e18` | `--accent-ink` | `#5ed69a` |

Blue-tinted literal backgrounds move to `#123020` (selection/hover), `#2a5f45` (accent borders), `#173d2b`
(info-button hover), with `--line`'s literal copies at `#263b31`. Red/amber/success status families stay.
Running runs keep a distinct **teal** badge (`#12302e` background, `#6fd9e0` text, `#2aa9b8` dot) so "running" does
not collapse into the green "completed". Also fix the PDC workflow node labels that are dark-on-dark today
(`#16324a`/`#5b7085` get `var(--ink)`/`var(--muted)`) and the leftover blue-grey arrow/dot colours.
One test update: `test_theme_browser.py` dark background/color to `rgb(11, 20, 16)` / `rgb(213, 232, 221)`.

## Workstreams and ownership

1. **Producer figures** (pdc lane): structure.py canvas sizes, `_note` band, spatial title wrap,
   `test_pdc_protein_surface.py` size pin. No record schema change.
2. **Panel layout + info tips** (pdc lane): pdc.css, pdc.html (filter controls), pdc-analysis.js (filters, grouped
   select, count line, selected-run option, info tips), browser tests.
3. **Jobs summary** (core lane): views.py protein field + fallback; core summary tests.
4. **Green theme** (core lane): theme.css + theme browser test; PDC css label/arrow colours in the pdc lane.
5. **Integrator** (Lead): assemble, run pdc/core fast + browser tiers, live restart when no run is active, queue
   one `pdc-structure` and inspect the panel, HANDOFF, commit.

Backend, template and Python changes need a dashboard restart; static CSS/JS are read per request. Restart only
when no run is active, per the house rule. If the new JS were live before the backend restart, every run would be
filtered out (no `protein` field), so restart the engine before refreshing the page.

## Verification

- `pytest -m 'pdc and not browser and not slow'` and the PDC browser module; core unit/integration for the summary;
  full fast + full browser tiers; ruff; mutation check after commit.
- Figure check: all seven PNGs 1500×900, rows equal in the browser at 1700 px; spatial titles wrapped.
- Run index: on the live 14 pdc runs, 9 protein runs offered and 5 micelle-only search-only; filters/search,
  live micelle selection, and a hidden selected run.
- Theme: computed dark background/ink, contrast spot checks, PDC workflow labels readable.
- One live panel inspection after the restart with a recomputed attempt (if no run is active).

## Review draft behaviors (v2)

The draft is interactive and covers every decision:

- **Theme** (top right): forest-green dark (default) ↔ light; the running/completed/queued/failed samples under the
  review bar show the teal-vs-green rule.
- **Options width** (review bar): A · 700 px + 1.1fr vs B · 700 px cap only; the readout prints the measured
  stats/options widths in the current window.
- **Run index**: default list is protein–detergent runs grouped by protein; search `micelle` to reveal the
  micelle-only group, select one, and the no-protein notice appears; clear the search and the selected run stays
  as "Selected run · outside the filter". The preview list is a draft aid; the app uses the native select.
- **Info circles**: hover, Tab focus, click to pin, Escape/outside click to close.
- Figures are the real 10×6 producer renders, so the equal-height rows are the actual result.

## Decisions (2026-11-30)

1. Options width: **B** — 700 px cap only, keep the 1fr split.
2. Micelle-only: searchable only; not in the default list, loadable with the no-protein notice.
3. Green dark theme: forest palette, teal running.
4. Run chooser: native grouped select + Search/Protein/Detergent filters.

## Implementation result (2026-11-30)

- Figure producer: all seven PNGs are 1500 × 900; the shared `_note` band and two-line spatial titles removed the
  bottom-label collision and the title overlap. The live attempt `0002-20261130` published all seven at 1500 × 900;
  the browser measured every figure row at 794 × 480.4 at a 1700 px window.
- Panel: options box 700 px with the 1fr split; Search/Protein/Detergent controls; grouped run list (2ydo); count
  line; micelle-only group under search and a no-protein notice when loaded; transient selected-run option; the
  three table hints became accessible info tips; dark PDC workflow labels now use theme ink/muted.
- Core: `/api/jobs` summaries carry `protein` (manifest fallback); live API shows 9 with a protein and 5 micelle-only
  of 14 pdc runs. Forest-green dark palette with teal running, green completed, red/amber statuses unchanged.
- Checks: full fast tier **3,244 passed / 1 xfailed**; full browser tier **442 passed**; PDC browser **19 passed**;
  theme browser **1 passed**; core fast **2,047 passed** (lane); ruff clean. The dashboard was restarted when no run
  was active, a live `pdc-structure` attempt completed in about 48 s, and the live panel was inspected at 1700 px
  (green dark body rgb(11, 20, 16), options 700 px, all rows equal, info tip visible, micelle-only search/load and
  no-protein notice, light theme unchanged).
