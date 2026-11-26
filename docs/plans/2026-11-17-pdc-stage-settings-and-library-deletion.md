# Plan · pdc New run: one Stage settings fieldset, per-stage timesteps, presets, deletable libraries

Status: **implemented 2026-11-17**. Extends
`docs/design/drafts/2026-11-17-pdc-new-run-clarity.html` (the stage-editor layout already implemented in `830c72e`).

## What the user asked for

1. Every group under `Other run options` moves into **Stage settings** (no separate fold), as sections of that
   fieldset, in the validation panel's style.
2. Each equilibration step gets **its own timestep**, and so does each production step (assessment and extension).
   Each stage row carries **three boxes**: Duration, Timestep, Step count.
3. **Presets** in the pdc New run panel, same bar as detergent-validation (Load / Save current as preset / Set as
   default / Delete), for the `pdc` run type.
4. Delete the two folded statements on the preview card: *"It is the placement, and nothing after it: what it does not
   show"* and *"Where this picture comes from, what it costs, and when there is none"*.
5. Increase the vertical height of the 3D preview viewer.
6. Stored detergent-shape libraries become **deletable**, each row with a Delete button and a browser confirm. When a
   CG mapping **or its parameterization** is deleted, every stored library built from that mapping is deleted too.

## Decisions taken by the user (2026-11-17)

- Three boxes per dynamics stage: **Duration · Timestep · Step count**. The step count is editable and back-solves the
  duration (`duration = steps × dt`); a blank timestep keeps the reviewed profile's dt, exactly as before.
- The former Other-run-options groups become **sections inside the Stage settings fieldset**, not a fold and not
  distributed into editors.
- A preset captures **every control in Stage settings**, i.e. every named control inside that fieldset.
- The extension's own timestep applies **only where the extension restarts the system** (detergents were removed and it
  re-runs minimisation → equilibration → ramp → production). The `convert-tpr -extend` continue path keeps the
  assessment tpr's timestep, and the form says so.

## Settings (the adapter's vocabulary is the authority)

New, advertised in `pdc.SETTING_SPECS` (blank = the reviewed profile's own dt):

| setting | range (fs) | legs |
|---|---|---|
| `pdc_nvt_dt_fs` | ≥0.5, no upper bound | NVT equilibration |
| `pdc_npt_dt_fs` | ≥0.5, no upper bound | NPT equilibration |
| `pdc_assessment_dt_fs` | 0.5–50 | CG assessment |
| `pdc_extension_dt_fs` | 0.5–50 | CG extension, restarted path only |

Retired but still accepted: `pdc_equil_dt_fs` → NVT + NPT, `pdc_production_dt_fs` → assessment + extension. They are
translated in one place (`_numbers`) and no longer rendered; a stored preset that names them keeps working.

## Contracts shared by the lanes

- Form: no `#new-advanced`. The Stage settings fieldset (`fieldset.new-pdc-stages`) holds the five stage editors,
  then six `section.new-option-group` blocks (output cadence, neighbour search and cutoffs, thermostat and barostat,
  salt/seed/box, back-map, execution), then the existing "What these numbers mean" note.
- Each of NVT / NPT / assessment / extension opens with a `.pdc-time-row` of three boxes: duration (`name=pdc_*` as
  today), timestep (`name=pdc_<leg>_dt_fs`), and a step box that carries **no `name`**:
  `input.pdc-steps[data-stage=<leg>]`, so it never reaches the payload.
- Preset bar ids are the engine's own (`#preset-select`, `#preset-load`, `#preset-save`, `#preset-default`,
  `#preset-delete`, `#preset-marker`), which the validation page renders, so `test_dom_ids` still holds. The pdc
  module owns its handlers; `/api/setting-presets?run_type=pdc` is the store.
- Library deletion: `DELETE /api/pdc/conformations/libraries/<key>` with JSON `{confirm: true}`; 404 unknown, 400 a
  key that is not the store's 16-hex form. Answer `{deleted: <key>, residue: <residue>, path: <library.json>}`.
- Auto-deletion seam: `dashboard.features.Feature` gains `mapping_deletions` (callables
  `(workspace, mapping_sha256) -> list[str]`) and `dashboard.features.forget_mapping(workspace, sha256)` calls each
  one. `pdc` registers a callback that removes every verified stored library whose `detergent.mapping_sha256`
  equals the deleted mapping file's byte digest. Both `DELETE /api/mappings/drafts/<name>` (core) and
  `DELETE /api/bonded-parameterizations/<identifier>` (validation) report the removed library keys.
- A library's `mapping_sha256` is the sha256 of the mapping candidate file (`mapping_candidate*.json`): `store.get`
  already reports the same digest as `sha256`, so nothing in the library format changes and no existing library is
  rebuilt.

## Lanes (disjoint write scopes)

| Lane | Owns | Work |
|---|---|---|
| A · form | `packages/pdc/src/detergent_pdc/templates/fragments/new-run-pdc.html`, `static/pdc.css`, `static/js/new-run-pdc.js`, `packages/pdc/tests/browser/test_pdc_new_run_browser.py`, `test_pdc_pairing_browser.py`, `test_pdc_backmap_browser.py`, new `packages/pdc/tests/browser/test_pdc_presets_browser.py`, new `packages/pdc/tests/browser/test_pdc_conformation_delete_browser.py`, new `packages/pdc/tests/integration/test_pdc_presets_api.py` | Merge the groups; per-stage dt + steps box; preset bar; delete button + confirm; drop the two details; taller viewer. |
| B · adapter | `packages/pdc/src/detergent_pdc/execution/adapters/pdc.py`, `execution/scripts/pdc_extension.py` only if needed, `packages/pdc/tests/unit/test_pdc_protocol.py`, `test_pdc_equilibration_stages.py`, `test_pdc_assessment_production.py`, `test_pdc_extension_helper.py` | Per-leg timesteps; retired-key translation; zero-step guard per leg; extension.mdp at its own dt on the restart path. |
| C · library store + deletion seam | `packages/pdc/src/detergent_pdc/conformations/library.py`, `web/routes/pdc.py`, `feature.py`, new `packages/pdc/src/detergent_pdc/conformations/cleanup.py`, `packages/core/src/dashboard/features.py`, `models/mappings/store.py`, `web/routes/mappings.py`, `packages/validation/src/detergent_validation/web/routes/bonded.py`, unit/integration tests for all of it | `library.delete`, `forget_mapping`, DELETE route, registry hook, both delete routes report what they purged. |
| D · lead | plan, `docs/HANDOFF.md`, final diff and tiers | Integrate, run fast + pdc + browser + slow (as needed), ruff, gate. |

Order: A and B and C in parallel. B's four setting names are fixed by this plan so A can build against them before B
lands. D runs the tiers once after all three report.

## Test contracts that move

- `test_pdc_new_run_browser.py::test_the_panel_asks_for_the_pdc_inputs_and_for_nothing_else` — `#new-advanced` is gone;
  the names list gains the four dt settings and drops the two retired ones.
- `::test_the_other_run_options_are_compact_when_expanded` — replaced by a fieldset-sections test (groups inside
  `fieldset.new-pdc-stages`, no `#new-advanced`).
- `::test_the_stage_settings_start_on_the_catalogues_own_numbers` — four dt boxes blank instead of two.
- `::test_each_stage_editor_states_what_it_holds_even_while_closed` — per-stage dt names; step box edits duration.
- `::test_the_panel_queues_the_payload_the_pdc_adapter_reads` — four dt keys, no retired keys.
- `test_pdc_pairing_browser.py`, `test_pdc_backmap_browser.py` — `#new-advanced` opens replaced by direct access.
- Unit: `test_pdc_protocol.py` specs/bounds/zero-step guard; `test_pdc_equilibration_stages.py` per-leg dt;
  `test_pdc_assessment_production.py`; `test_pdc_extension_helper.py`.
- New: library delete route (unknown key 404, bad key 400, confirm required), `forget_mapping` (matches by digest,
  leaves other libraries), both delete routes reporting purged keys, preset round-trip for `pdc`.

## Acceptance criteria

- The pdc form shows one Stage settings fieldset containing everything that used to be under Other run options; no
  `#new-advanced` exists in the document.
- NVT, NPT, assessment and extension each render Duration · Timestep · Steps; stating a timestep changes only its own
  leg's step count; editing Steps back-solves that leg's duration; a blank timestep keeps the reviewed profile's dt.
- The preset bar loads, saves, sets a default and deletes presets for the `pdc` run type; a preset restores every
  control in the fieldset.
- The two folded statements are gone from the preview card; the viewer is taller (measured in a browser test).
- A stored library row has a Delete button; the browser asks "are you sure" before sending the DELETE, and the list
  drops the row afterwards.
- Deleting a mapping, and deleting a parameterization, each remove the stored libraries built from that mapping and
  say which keys went.
- Fast tier, pdc tests, browser tier, ruff and `scripts/gate_commit.sh` pass.

## Verification

```
.venv/bin/python -m pytest -m 'not browser and not slow' -q -p no:cacheprovider
.venv/bin/python -m pytest -m 'pdc' -q -p no:cacheprovider
.venv/bin/python -m pytest -m browser -q -n 16 --dist worksteal
.venv/bin/ruff check packages tests conftest.py
scripts/gate_commit.sh <message-file> <paths...>
```

## Landed notes (2026-11-17)

- The preset bar keeps the engine's ids in the pdc fragment, but the pdc module reads its copy through
  `preset-select`/`preset-load`/... classes: `packages/core/tests/integration/test_rendered_hosts.py` allows one
  module per host, and the engine's `new-run.js` writes those ids on the validation page.
- The store answers the adapter's builder names (`nvt_ps`, `npt_ps`, `assessment_ns`, `extension_ns`, `seed`,
  `minimisation_steps`); `new-run-pdc.js` translates them back on load, `seed` included (it has no catalogue entry).
- `packages/pdc/tests/unit/test_pdc_mdps.py` was outside lane B's scope and was updated by the integrator: it now
  computes each leg at its own dt, and the extension's steps from the extension duration.
- Browser tier: 394 passed at `-n 8`; two tests flake at `-n 16` under load and pass alone (recorded in HANDOFF).
