# An adjustable radius for the pre-formed empty micelle

Status: **landed 2026-12-04**. New-run field in the protein-detergent workspace; the user confirmed the bounds and
that it shows only for the pre-assembled micelle without a protein.

## What the reader gets

A **Micelle radius (nm)** field in the New run form's *Detergent belt and sampling* group, shown when
**No protein · empty micelle** is chosen. It states the radius of the sphere the detergent head sites are placed on.
The build's cell is measured from the placed sites, so a larger radius gives a larger micelle and a larger box. The
default 3.0 nm leaves every existing run's geometry exactly as it is.

## Today

- `pdc_placement.place_detergents(..., radius_nm=DEFAULT_RADIUS_NM)`; `DEFAULT_RADIUS_NM = 3.0`
  (`pdc_placement.py:81`). For a protein-free build, `_sphere_shell` returns exactly `radius_nm` and `pack_micelle`
  puts `aggregation_number` head sites on that sphere, deterministic in the seed.
- `pdc.prepare` already writes `radius_nm` into the run's settings — 3.0 when the caller states none
  (`pdc.py:1242-1246`) — and `pdc_build.build` already reads `settings['radius_nm']` (`pdc_build.py:661, 734`) and
  records it in the stage report. The number already travels end to end once something accepts it.
- But `radius_nm` is not in `pdc.DEFAULTS` or `pdc.SETTING_SPECS`, so `web/routes/runs.py` drops it from a new run's
  payload and a run can never state another value. The preview route also omits it (`pdc_preview.preview`'s 3.0
  default), and `Feature._box_warnings` passes the constant.
- `web/stage_settings.PDC_GROUPS` already lists `radius_nm` under *Placement and belt*, so the Run view's Stage
  settings shows the recorded number with no change.
- The form has no control. It hides the belt-only numbers for an empty micelle (`data-belt-only`), and its two
  visibility blocks (`.new-pdc-belt-block` / `.new-pdc-empty-block`) follow the protein choice.

## Design

1. **Adapter** (`execution/adapters/pdc.py`): add `'radius_nm': 3.0` to `DEFAULTS` (the placement constant's own
   value) and `'radius_nm': ('Micelle radius (nm)', 1.0, 20.0)` to `SETTING_SPECS`. Drop `prepare`'s local
   `numbers.get('radius_nm') or DEFAULT_RADIUS_NM` fallback and its lazy import: the default is the one source. Every
   existing manifest already carries the key, so no old run moves.
2. **Preview** (`web/routes/pdc.py`): `preview_choices` reads `radius_nm` with the adapter's bounds (the same way it
   reads `initial_x_nm`) and passes it to `pdc_preview.preview(...)`. Nothing else in the preview changes: it already
   has `radius_nm` in its signature, its basis and its placement call.
3. **Queue box gate** (`feature.py::_box_warnings`): pass the payload's `radius_nm` (default from `DEFAULTS`) instead
   of the constant, so a queue's box refusal measures the run's own micelle and uses the preview's sentence.
4. **Form** (`templates/fragments/new-run-pdc.html`): a label in `.new-pdc-belt-grid` carrying
   `data-micelle-only`, `name="radius_nm"`, `min=1 max=20 step=0.1`, and a `Default` button
   (`class="secondary pdc-default" data-field="radius_nm"`). No new id: the panel reads its own controls through
   `form.elements`, so the engine's id contract is untouched.
5. **JavaScript** (`static/js/new-run-pdc.js`): add `radius_nm` to `NUMBERS`; in `syncBeltGap` (the function that
   hides `[data-belt-only]`) also hide `[data-micelle-only]` unless the style is pre-assembled and there is no
   protein, and leave the key out of the run payload and the derive query in every other state (hidden-but-posted
   would let a number the reader cannot see decide a run); add the value to `previewInputs`, `previewCheap` and
   `previewQuery`; the preview's `basis.shell_radius_nm` already drives the box line, so no second calculation. The
   sentence that reads "the radius setting, which the protein did not reach past" becomes "the radius you set" when
   the micelle is empty. The defaults loader fills the field from `catalogue.defaults`, and the Default button reads
   the same table.
6. **Help** (`setting_help.py`): one `_RADIUS` sentence in the project's voice — the sphere the head sites are placed
   on; the count is independent and the placement's gates refuse an arrangement that cannot fit; the default is
   3.0 nm; the run records the value.
7. **No change** to placement, build, box, storage or the Run view: they already read the setting.

## Acceptance

- Untouched form: a new run still builds at 3.0 and, with the same seed, produces byte-identical head centres and the
  same box as before this change.
- Radius 5.0: the run's settings and build report say 5.0; the placement's shell radius is 5.0; the preview's
  `basis.shell_radius_nm` is 5.0; with all else equal the cell is about 4 nm larger in x, y and z.
- The preview's derive request carries `radius_nm`; changing it re-derives the frame (it is a cheap input), and the
  picture and box statement follow.
- The queue refuses a stated box that cannot hold the larger micelle, in the preview's sentence.
- A protein run, and a self-assembled one, does not show the field and does not send it; its value stays at the
  default and the sphere's measured floor is unchanged.
- A preset stores and loads the field; a clone or retry carries it; the Run view's Stage settings lists it (already
  grouped).
- An out-of-range value is stopped by the form's own bounds and, if it reaches the server, by the adapter: the
  preview answers 400 naming the value and the range, and a queue answers 400 likewise.

## Tests

- unit (`packages/pdc/tests/unit/`): `DEFAULTS`/`SETTING_SPECS` default and bounds; `settings_from` keeps 5.0 and
  refuses 0.2 / 21; `prepare` writes the stated value into the run's settings; a build/placement fixture (empty
  micelle, fixed seed) records shell radius 5.0 and a larger box; `preview_choices` reads and bounds it;
  `_box_warnings` uses it.
- browser (`packages/pdc/tests/browser/test_pdc_radius_browser.py`): the field is visible only for the empty
  pre-assembled micelle; the derive query and the submitted run payload carry `radius_nm` only there, and neither
  does with a protein or in self-assembly; changing it changes the box line.
- checks: the pdc fast area, then the fast tier, the browser tier and ruff; restart the dashboard and verify on the
  live URL.

## Tasks in order

1. Adapter defaults/specs and `prepare`; unit tests.
2. Preview route and admission; tests.
3. Template, JavaScript and help text; browser test.
4. `docs/HANDOFF.md` state entry; plan tracked (`git add -f docs/plans/2026-12-04-pdc-micelle-radius.md`); checks and
   restart.

## Decisions (confirmed 2026-12-04)

- Bounds **1.0–20.0 nm**, default 3.0, step 0.1.
- Shown only for *Pre-assembled micelle* with no protein. Hidden with a protein and in self-assembly, and omitted
  from the payload and the derive in those states.
- Never offered for a protein run, where the number is only a floor under the measured shell.

## Out of scope

- Changing the micelle's shape (the empty micelle is a sphere; the belt is the cylinder with a protein).
- A separate radius for the self-assembled cloud, or a derived radius from the detergent count.
- Any change to the count, the density report or the analysis.

## Build record (2026-12-04)

Landed as designed. The one integration correction: the existing New-run browser module's catalogue fixture did not
carry `radius_nm`, so its exact default-set assertion saw a blank control; `3.0` was added to that fixture's
`defaults` (and its control-count assertion moved from 37 to 38). Checks and the live verification are in
`docs/HANDOFF.md`.
