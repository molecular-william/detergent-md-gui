# Detergent MD project guide

The local dashboard runs AA simulations from compatible molecule directories, CG simulations from a chosen parameterization (a saved mapping revision, a published Martini 3 reference, a derived composition, or an imported CG model), a protein-detergent complex pipeline (`pdc`), a sugar osmotic-pressure series, and a thermodynamic-integration run that samples one solvent and pairs compatible runs into a partition coefficient. The packaged DDM example (`molecules/DDM`) is a worked reference.

Read [DDM calibration](DDM_CALIBRATION.md) for scientific results and bonded-workspace limitations before changing DDM scoring, fitting, or carbohydrate mapping. For the carbohydrate validation panel, target registry, Sucrose diagnostic procedure, and paper-scale evidence boundary, read [Carbohydrate Validation Operations](research/2026-09-24-carbohydrate-validation-operations.md) and [Martini 3 carbohydrate validation](research/2026-09-24-martini3-carbohydrate-validation.md).

## Start and develop

From the repository root:

```bash
.venv/bin/python -m dashboard
```

Open http://127.0.0.1:5000. Run one coordinator per workspace. The historical .venv/bin/python packages/core/src/dashboard/app.py command remains supported.

`--features validation,pdc` (the same comma list in `DASHBOARD_FEATURES`) narrows which installed features are loaded;
the default is every installed one, and a feature outside the list is never imported. A selected feature that fails to
load is skipped and its reason logged (`features.failures()`), while a name that matches no installed feature is a
start-up error, so a typo cannot pass as an installation that simply lacks it. An install with no feature still
starts: the engine registers its own `dashboard` workspace with Runs, Run view and New run for the `aa_only` and `cg`
run types it owns alone.

Check active simulation and analysis jobs and worker leases before restarting. Stored process IDs must never be signalled as if owned by a new coordinator.

## Source ownership
Three distributions own the sources: `packages/core` is the engine (`detergent-core`, import `dashboard`), and the two
features are `packages/validation` (`detergent-validation`) and `packages/pdc` (`detergent-pdc`). The engine never
imports a feature; a feature imports the engine and registers through `dashboard/features.py`.

The engine (`packages/core/src/dashboard/`):
* app.py constructs the application. features.py discovers a feature (`DASHBOARD_FEATURES` selects which) and
  registers its blueprints, run types, analysis
  kinds, workspace and hooks (admission, prepare, create_settings, readiness, run_failed, layout, planned_skips,
  protein_topologies, kind_payload, priority, templates, static, styles, panel_modules, extension_modules,
  molecule_profiles, legacy_stages); web/sections.py owns the
section order, the `DASHBOARD_TABS` filter and the engine's own fallback workspace.
A feature distribution advertises itself with the `detergent_md.features` entry point, so installing a wheel is
how a dashboard gains a workspace; the engine never imports one.
* execution/ owns coordination and stage execution: adapters/cg.py (generic CG stage pipeline) with
  cg_settings.py, aa.py (AA-only) with aa_settings.py, cg_names.py, composition.py, cg_import.py (imported ITP + GRO),
  stages.py, workflow.py with workflow_resume.py, environment.py, and coordination/ (coordinator, worker, admission,
  analysis_coordinator, resources, temporary, manifest).
* models/ owns molecular definitions: mappings/ (candidate schema, storage, context, graph, exports, suggestions,
  references, depiction over a public facade), bonded/ (generation.py with its reference_index.py reader; topology_edit.py writes pair form switches and added terms), sugars/,
  compositions/, cg_imports.py (imported CG models),
  molecules/ (AA input discovery, model
  registry, evidence gates, draft models, packaged DDM source), repository.py (JSON record storage) and catalog.py.
* analysis/runs/ owns the readers every run type shares: layout.py (registered stage directories, roles, review order,
  topology resolvers), segments.py (registered segmenters), structures.py (the GROMACS structure and CONECT writer),
  frame_series.py (an on-demand trajectory-to-series producer), statistics.py (block summaries), observability.py,
  bonded_terms.py, bonded_estimate.py, dihedral_fit.py,
  bartender_fit.py, references.py and figures.py. analysis/validation/carbohydrate_targets.py is the target registry
  that the mapping route and the validation analyses both read. kinds.py keeps the engine's own vocabulary
  (bartender-fit, bonded-cross-check, dihedral-fit); a feature adds its rows.
* web/ owns the shell: the routes every run type shares (runs, runs_viewer, mappings, catalog, cg_imports,
  maintenance, the analyses queue), templates/dashboard.html and the shell's static JS. cli/ owns the `detergent-dashboard` and
  `detergent-import-run` console scripts.

detergent-validation (`packages/validation/src/detergent_validation/`): web/routes/ (bonded, parameterization, optimisation, osmotic, osmotic_catalogue, targets, the analyses payload and the comparison/diagnostics endpoints), models/parameterization_builder.py (builder v0.1 automatic mapping and initial parameterization) and models/optimisation.py (the Optimisation panel's read-only joins and readings) and models/starting_guess.py (AA starting guesses for the Add composers), templates/panels/{parameterization,optimisation,database}.html with static/js/{parameterization,optimisation,database}.js and static/{parameterization,optimisation,database}.css (Auto Param., Optimisation and the Database deletion home), execution/adapters/osmotic.py with
osmotic_solute/osmotic_box/osmotic_mdp/osmotic_initial and the series runner,
analysis/runs/ (mapping_consistency, transferability, overlap, surfaces, refinement, osmotic_pressure, consistency,
transfer_free_energy, transfer_partition),
analysis/validation/ (report, targets, osmotic, geometry), analysis/sugar_ensemble.py, evidence.py (the
carbohydrate evidence sections and profile), and kinds.py (carbohydrate-validation, mapping-consistency,
osmotic-pressure, overlap, refinement-score, surfaces, targets, transfer-free-energy).

detergent-pdc (`packages/pdc/src/detergent_pdc/`): execution/adapters/ (pdc, pdc_settings, pdc_geometry, pdc_import,
pdc_preparation, pdc_protein, pdc_placement, pdc_box, pdc_solvation, pdc_assessment), execution/pdc_preview.py, the
repository `pdc_*.sh` scripts,
conformations/ (the detergent conformation library: source validation, extraction, selection, canonical store and
resolver), analysis/runs/encapsulation.py, layout.py (stage directories, roles, review order, detergent topology),
segments.py
(the pdc segmenter and its markers), topologies.py (the protein's moleculetypes), view.py (the queued-run skip
preview), web/routes/pdc.py (compare, preview and system) with web/routes/pdc_catalogue.py (runs, models and
libraries), and its browser surface: `templates/panels/` and
`templates/fragments/`, `static/pdc.css`, `static/js/{pdc,new-run-pdc,run-view-pdc}.js`.

### Adding a distribution
A feature is a distribution that advertises one entry point; installing it is the whole act of adding it to a
dashboard:

```toml
[project.entry-points."detergent_md.features"]
validation = "detergent_validation.feature"
```

The target is a module exporting `FEATURE = dashboard.features.Feature(...)` (or the `Feature` object itself). The
record is the contract: the blueprints to serve, the run types and their protocol builders, the analysis kinds it
owns, one workspace with its panels/blurbs/tab ids, recorded-code prefixes, code roots for the analysis fingerprint,
and the hooks its run type needs (admission, prepare, create_settings, readiness, run_failed, layout, planned_skips,
protein_topologies, kind_payload). `Feature.priority` decides registration order, because the shell opens on the first
workspace registered. Discovery reads installed metadata only. A feature that fails to load is skipped and recorded with
its reason rather than stopping the dashboard, and `DASHBOARD_FEATURES` (or `--features`) says which features this
instance loads; a requested name nothing provides is an error. A feature's browser surface is its own too: `templates` joins the Jinja search path, `static` is served
under `url_for('feature_asset', ...)`, `styles` are linked before the shell's panel sheets, and `panel_modules` maps a
panel's DOM id to an ES module and its factory. The shell includes every registered `panels/<id>.html` and boots the
modules it was handed, so an install without a feature downloads neither its markup nor its scripts. Two surfaces are
shared panels expose extension hooks instead: `new-run.js` and `run-view-*.js` accept
`registerNewRunExtension`/`registerRunViewExtension` from a feature's `extension_modules`, and the pdc feature supplies
its markup through `templates/fragments/` slots, so the engine's panels, CSS and template carry no pdc vocabulary.

The source-ownership list above is the maintained map; `AGENTS.md` holds the rules and commands. Engine module paths
below are written as they are imported (`dashboard/...`); the files live under `packages/core/src/`, and a feature's
under its own `packages/<feature>/src/` tree.

## Environment
The clone-to-running sequence -- Python packages, the third-party tools and where each one goes -- is in
`README.md`, *Install from a clone*. This section records the environment facts a maintainer needs.

The interpreter lives in .venv/ at the checkout root. Existing virtual environments cannot be moved because launchers include absolute paths. Scientific resources live under resources/; the provisioned tools and their source checkouts (Fast-Forward, BARTENDER, CG2AT2) live under tools/. Fresh setup, from the repository root:

```bash
python -m venv --system-site-packages .venv
git clone https://github.com/Martini-Force-Field-Initiative/fast_forward tools/fast_forward
git -C tools/fast_forward checkout 718ce2de
git -C tools/fast_forward apply "$PWD/resources/patches/fast_forward-dihedral-membership.patch"
.venv/bin/python -m pip install --no-build-isolation --no-deps ./tools/fast_forward
```

Fast_Forward also needs lmfit, cgsmiles, matplotlib, MDAnalysis, numba, pbr, pysmiles, tqdm and vermouth; `--no-deps` installs the package alone, so add any that are missing (`pip install lmfit cgsmiles` pulls asteval, dill and uncertainties with lmfit).

`tools/` is gitignored, which means the vendor tree and the installed package are both outside version control. A rebuilt virtualenv therefore loses the local patch and silently runs pristine upstream, where the `dihedrals` getter reports an empty system for every molecule and no angle is ever recognised as part of a dihedral, so restricted bending is never assigned, and where an angle fitted past 160 degrees is written as restricted bending (funct 10) although the same comment says it must be a harmonic (funct 1). The tracked patch `resources/patches/fast_forward-dihedral-membership.patch` is the record, `unit/test_carbohydrates.py` fails when the installed fitter is not the vendored source, and the run manifest records the sha256 of the fitted `interaction_fit.py`. The patch was written against upstream commit `718ce2de`; tags `v0.0.2` and `v0.0.3` carry both defects too, so no tag can be pinned instead of patching.

Readiness checks tool executables and imports before launch. Every run captures resolved tool paths, versions, commands, environment, and input/script hashes. No package installation happens inside simulation jobs.

## Paths, state, canonical inputs
dashboard/paths.py owns application path configuration. A workspace contains jobs.sqlite3, runs/, uploads/, mapping_drafts/, parameterizations/, model_registry/, compositions/, imported_cg/, proteins/, preview/ and conformations/. `proteins/` holds structures a pdc run imported (each with a sidecar recording its stated half-thickness and chains); `preview/` holds the New Run panel's martinize2 cache, which a run never reads. `conformations/` is the detergent conformation store (`<residue>/<key>/library.json` and `library.sha256`, written by `detergent_pdc/conformations/` and read in place by a run that names one); it is not tracked in git, and a copied directory is usable by key. The one Martini 3 set lives in the checkout, under `references/`, and every run reads it in place (`dashboard.martini3`): the official lipidome ITPs in `references/M3-Lipid-Parameters/ITPs/`, the sugar reference and its provenance, `LICENSE.txt` and `README.md`. There is no per-workspace install. The set is append-only by policy: an existing published v3.0.0 file is never edited in place, a new upstream release adds new files (or a new directory), and runs record the published `VERSION` and upstream `SOURCE`. Because a topology names the set by a relative `#include`, a run folder must stay at the same relative position to the checkout. The rest of `references/` (PDFs, partial clones, the upstream benchmark material and workbook) is not tracked; a clone ships the published files. SQLite is the only live job store; old JSON job snapshots are not read.

A run is **two things**: `runs/<id>/` and the job row that lists it, and the dashboard reads the row — the Runs list pages the store, and every panel resolves a run through `Coordinator.lookup`. A directory copied in by hand (`cp -r`, a zip, another checkout) has no row, so it is invisible until registered. `detergent-import-run` moves both when the sender's workspace is at hand; a pasted directory is registered in place with `python -m dashboard.cli.import_run --adopt --workspace <ws> --run <id> [--apply]` or `POST /api/runs/adopt {"run": "<id>"}`, and `GET /api/runs/unregistered` lists directories the workspace holds but no row names; when that list is non-empty the Runs panel shows a banner, and its dialog registers the ticked directories (AA-only first, one `POST /api/runs/adopt` each). Adoption rebuilds the row from the manifest (`execution/adoption.py`), verifies the copy's inputs against this checkout, rebuilds its analysis attempts from `analyses/*/*/*/manifest.json`, and sets `reference_eligible` only when `references.verify` passes. A `cg` run whose `reference_run_id` is not registered is refused by name: adopt the AA source first. The row records `adopted_at`; display fields the manifest never wrote (`label`, `created`, `method`, `profile`) are derived, not recovered.

AA reference records travel: `reference.json`'s `referenced_sources` name each shared source by locator (`root: repo|workspace` + relative path, or an absolute path only when it is outside the checkout) and `references.verify` resolves it through whichever checkout reads the record. A source absent on this host is a `warnings` entry — the run's own artifacts are still hashed run-relative, and that is what the trajectory is read through — while a source that is present and changed is refused. `GET /api/references` returns `unavailable: [{id, reason}]` for a run that fails verification instead of dropping it silently, and each offered reference carries its `warnings` for the Auto Param. and Optimisation reference pickers.

The host-wide, editable configuration lives under the ignored `workspace/config/` tree, shared by every workspace: `dashboard-paths.json` selects the writable workspace, `tools.json` declares tool paths and `dashboard.json` holds resource limits and GPU policy. `paths.config_file` names the files. By default the selected workspace is `workspace/dashboard/`; setting `DASHBOARD_WORKSPACE=/absolute/path` overrides that selection for an isolated instance. Paths resolve at application construction; changing configuration requires a restart after all workers stop.

One serializer defines every digest this tree writes or compares: `files.canonical_json` (sorted keys, compact
separators), with `json_sha256` and `mappings.identity` both built on it. Stored copies of the other form are
migrated by `dashboard/cli/migrate_digests.py`, which rewrites a record only when re-serializing its own body
reproduces the stored digest and leaves the rest as it found them.

molecules/, references/, and resources/ remain canonical input sources. A molecule folder is registered by its presence; `POST /api/molecules/import` (`web/routes/molecules.py`) validates submitted `.itp`/coordinates text through the catalogue's own `inspect()` in a hidden sibling directory and renames it into `molecules/<Family>/<ID>/` only when accepted, never replacing an existing folder. The import route still accepts only an ITP + coordinates pair; a raw CGenFF `.str`/`.mol2` folder is supported by placing it under `molecules/CGenFF/<id>/` directly. The request names the family (CGenFF, Swiss-Param or LigParGen); a legacy flat or versioned folder is refused (`cli/migrate_molecule_families.py` moves it). A folder whose `metadata.json` states `"kind": "cg"` is a Martini CG molecule: `models/molecules/aa.py` records `capabilities.cg`, refuses it to `aa_only`/`cg`, and pdc may use it as a detergent without a mapping (`pdc.prepare` builds the draft from its own `[ atoms ]` and `.gro`). Reference indexing copies metadata and hashes; it does not make another canonical copy of the original reference files. Each run records the inputs and
code it actually used: shared inputs by path in `inputs/inputs.json` (layout 4; a legacy digest entry still verifies),
generated data by value in `inputs/`, and the repository scripts and helpers by name and version in
`stage_scripts`/`python_modules` (`run_scripts.CODE_VERSIONS`). `provenance.json` records the same names, may carry
digests as evidence, and gates nothing.

Scientific reports and acceptance evidence are not tracked in this checkout. Working notes -- plans, design records
and research -- live under `docs/`, which is local to the checkout and gitignored except this guide. The archived
development tree `archive/dashboard-development-20260917/` earlier notes named is gone from this checkout (it was
gitignored).

## Run storage and lifecycle
Every run type writes the same two trees beneath the configured workspace:

```text
runs/<id>/
  manifest.json
  inputs/
    inputs.json           # the input record: shared inputs by path (layout 4), plus each generated file
    …                     # generated data only; aa_only/cg also mirror their stages/ tree here
  stages/                 # one directory per stage that will run, empty until its script executes
  logs/                   # console.log plus separate stage logs
  provenance.json          # code names/versions, inputs by path, reference run/edition; evidence, not a gate
  analyses/<kind>/<NNNN>-<YYYYMMDD>/
    request.json
    manifest.json
    console.log
    sources.json          # the run-relative names the attempt read (outside-run sources live under the run sources/)
    progress.json
    result.json
    output/               # published files; result.json.output_directory is how a reader finds them
```
An `inputs.json` entry is `{role, label, kind, root, path}` (a legacy layout-2/3 entry also carries `sha256`/`bytes`); `kind`
is `published`, `store`, `run-output` or `generated`, and `root` is `repo`, `workspace`, `run`, `runs` or
`absolute`. The manifest carries that record as `inputs` (layout 4) and no longer digests the document;
`workflow.run` re-resolves every entry before each stage, so a missing input refuses the next stage by name -- a
changed file at an unchanged name does not, which is the deliberate trade (a version-named path, or the code's own
version, is what detects intent). Generated data is written by value into `inputs/`;
nothing the run already had is copied. The code is not in the run either: `stage_scripts` names each stage's
repository script and `python_modules` the helpers its scripts import, each with a version from
`run_scripts.CODE_VERSIONS` re-checked before the stage starts, so an unregistered name or a changed version refuses
the stage by name. The deliberate repair is a recorded manifest edit -- bump the version and append one `code_repair`
record naming the old and new version, the commit and which stages ran on which code (`dcbb42dcb73b`, `77504a003e5e` carry one) -- never a silent edit; a run that should not
reuse its finished stages is cloned or retried into a new run instead. MDPs are rendered from the reviewed profiles in `dashboard/execution/mdp/profiles.py`, and the
manifest's `mdp_profiles` names the profile behind each file written. Output cadences are the run's own:
`nstlog`, `nstenergy` and `nstxtcout` reach the file from the panel (or the profile's default), and there is no
long-run widening rule. The New run inputs therefore control the file size and the sampling cadence directly. The CG dynamics files use the Martini 3 paper's Verlet list with `nstlist = 20` and no `rlist` -- GROMACS
sizes the cut-off at `grompp` from `verlet-buffer-tolerance = 0.005` for the system at hand. Minimisation profiles
keep their pinned list because nothing is integrated. The osmotic series builds its MDPs in `osmotic_mdp` and takes
neither rule.

A CG simulation stage writes its three legs under `4_CG_sim/`: the MDPs are `inputs/CG_min.mdp`,
`inputs/CG_equil.mdp` and `inputs/CG_prod.mdp`, and the leg files carry the same `CG_min`, `CG_equil`, `CG_prod`
prefixes (`CG_min.tpr`, `CG_equil.gro`, `CG_prod.xtc`, `CG_prod.cpt`, ...). The extracted solute outputs
(`prod/lig_CG.*`) are unchanged. The analysis readers accept the older `min`/`eq`/`md` prefixes too, because
existing runs keep their files.

`stages/` belongs to every type: `aa_only` has `common/` plus `01_solvation` … `07_reference`; a `cg` run's
revision kind has `1_AA-reference`, `2_mapping`, `3_initial_CG`, `4_CG_sim`, `5_assessment`, `6_SASA` (stage 1 is
`reused` and stage 2 is either the mapper or `stage_coordinates.sh`), its reference kind the sugar simulation, and
its composition and imported kinds `4_CG_sim` plus a skip-only `5_assessment`; `pdc` the ten numbered directories `01_prepare` …
`10_backmap`; `osmotic` `01_simulate`. A
stage the settings say will not run has no directory at all: `pdc` records it in the manifest's
`skipped_stages` with its reason, and `workflow.run` records it `skipped` and carries on. A stage that exists and
finds nothing to do exits 4 with `skip.json`.

A topology names its dependencies by a path relative to the directory it is read in, because `grompp` resolves
`#include` from the working directory: the published Martini set under `references/` (`dashboard.martini3.include`), the run's generated
`inputs/` data, and -- for `pdc` -- the detergent's itp in `inputs/` and the protein's `cg/` tree under
`stages/02_system/`. Every `pdc` stage directory is one level under `stages/`, so the same spelling resolves from
the stage that wrote the file and from each sibling it is copied forward to. Only `system.gro` and `system.top` are
copied between stages: they are the writable working copies a leg edits, while the Martini libraries, the detergent
topology and the `cg/` tree are read where they live.

A `pdc` run's nonbonded interaction can be tuned without editing the shared force field: `protein_water_scale` (a
`SETTING_SPECS` number, default 1) multiplies the Lennard-Jones epsilon of every protein-water pair. Martini 3 lists
each cross term as an explicit `[ nonbond_params ]` row and gives water its own bead type `W`, so `pdc_build` writes
only the protein chains' types against `W` as an override block inside `system.top` and `system_EMPTY.top`, between
the force field's parameter include and its molecule-type includes -- the only position `grompp` accepts a later
parameter section. A scale of 1 writes no block, and the pair count is in `prepare_report.json`'s `molecules`. The
New run panel exposes it as **Protein–water ε scale** under Advanced settings (spec 0.5–1.5, default 1); a run with
no protein hides the control and omits it from the payload.

A `pdc` run's protein **elastic network** (martinize2's `-elastic`: spring-like bonds between the protein's backbone
beads) is always on. Its three tunables are run settings, defaulting to the protocol's original values:
`protein_elastic_force_constant` (kJ/mol/nm^2, default 1000, range 1–1 000 000), `protein_elastic_cutoff_nm` (the
upper distance cutoff, default 1.0 nm, range 0.1–5) and `protein_elastic_residue_separation` (the minimum chain
separation for a linked pair, default 3, Martini 3's force-field value, range 0–1000). `pdc_protein.martinize_command`
passes them as `-ef`, `-eu` and `-ermd`; the three values are in the manifest and `pdc-settings.json`, and the build
report's `cg_command` shows the exact flags. The New run panel shows them as the protein-only **Protein elastic
network** group, and the read-only Stage settings table lists them under **System and inputs**. A build whose
settings predate these keys uses the defaults. The structure reader identifies these bonds by martinize2's
`; Rubber band` group heading, so a run with a non-default force constant still does not draw them as chemical
bonds; a topology with no heading keeps the old 1,000-force BB–BB fallback.

The layout before this one remains readable. Nine runs keep a byte copy of their prepared tree in `inputs/` and
copied `.py`/`.sh` helpers in their stages (`layout_version: 2`, the old file-hash map as the snapshot digest);
two `pdc` runs keep their stage directories at the run root. `analysis/runs/layout.stage_root` resolves both,
`dashboard/cli/migrate_run_layout.py` archives the old inputs and copied code (or moves the pdc tree under
`stages/`) and writes `legacy_layout.json`, and it never rewrites a manifest.

**Clone** creates a new run with changed settings, re-prepared against today's stores. Retry preserves
failed-attempt identity and settings in a new job, re-prepared against today's stores too, and refuses a molecule
snapshot the store no longer matches. Resume keeps the same run ID and database row and executes the current files already present
in the selected and downstream `stages/` directories. It uses the manifest's completed-stage prefix to choose the
restart point and does not restore files from `inputs/`: the input record is re-verified before each stage, so a
shared input changed since prepare refuses resume, while edits to the working stage files after the original
attempt take effect. The prior manifest and job metadata are recorded under `resume_history/`, while stage
directories and their existing scratch files remain in place. Prior analyses are marked superseded because a
rerun may change their source trajectories. Legacy copied-resume jobs remain readable; new resume requests
continue the selected run in place.

Cancellation targets process groups created by the current coordinator. Recovery marks interrupted active jobs and analyses failed, except a row whose detached stage subprocess still holds its worker lease: it stays active while that subprocess keeps working, then recovery fails it and lets auto-resume continue from its checkpoint once the lease is released. Orphan subprocess leases continue to block unsafe reuse and deletion. Logs and stage records retain commands, environment, start/end times, exit codes, hashes, and failure details. A failed stage's `error` is the tail of its own log (`workflow.failure_snapshot`: bounded, separator and shutdown-banner lines dropped), not the wrapper's `Command ... returned non-zero exit status`, and the Runs card shows it verbatim, so the tool's own refusal reaches a reader without opening the log.

SQLite transactions protect job updates and attachment/deletion relationships. Completed CG consumers keep their AA source protected from deletion. A CG run consumes a completed AA reference and queues directly; no consumer waits for a slot.

## AA-only and shared-reference protocol
See the **molecule directory contract**. A molecule lives at `molecules/<family>/<id>/`, where the family is CGenFF, Swiss-Param or LigParGen; the same id may appear in several families, and every selection, job and mapping records its family. Each molecule folder contains a matching ITP and GRO or PDB pair, optionally in nested SwissParam output directories, plus local topology dependencies. A CGenFF folder may instead hold the CGenFF server's `.str` stream and its CGenFF-output `.mol2`; inspection validates and preparation converts that pair with the vendored `cgenff_charmm2gmx.py` under the CGenFF force-field tree matching the stream's stated parameter-file version, into run-local generated ITP/coordinates while the raw sources stay canonical. A converted ITP pair takes precedence when both are present. Missing metadata.json is generated without overwriting user metadata. PDB conversion happens in immutable run preparation; original coordinates remain unchanged. Checks reject traversal, symlinks, missing includes, unsupported directives, inconsistent atom order, and incompatible force fields. GROMACS preprocessing verifies parameter resolution.

aa-single-solute-v2 accepts one pre-parameterized neutral or charged solute and runs it under a chosen force
field. The registry in `dashboard/execution/forcefields.py` holds, per entry: the GROMACS tree, its water file
and moleculetype, its counterion names, the temperature its parameterisation assumes, the mdp block GROMACS
prescribes for it, where the tree came from, and the constraints choice. The default is the MacKerell Lab's
February 2026 CHARMM36 port in its CGenFF **4.6** variant (CHARMM36m by default, `define = -DUSE_OLD_C36`
selects the older set) and the LJ-PME **5.0** variant, because the CGenFF file version must match the version
that generated a solute's topology. July 2022 pairs with Swiss-Param, and OPLS-AA/L (GROMACS 2026.3) pairs with
LigParGen. Each entry publishes the families it can pair with; the form filters the force-field list to the
selected molecule's family and prefers the molecule's recorded force field.
Stages are solvation, neutralization, minimization, NVT, NPT, NPT production, and reference publication.
Charged systems receive the entry's counterions — `SOD`/`CLA` for the CHARMM trees — and no extra salt is
added. Defaults: the entry's own temperature (303.15 K for CHARMM36m, because that is what the
parameterisation assumes), 1 bar, a **2.4 nm cubic box**, 100 ps NVT, 1000 ps NPT, 10000 ps production, 10 ps
trajectory interval, and a recorded random seed. Constraints are `all-bonds`, as the reference protocol
specifies; the GROMACS manual lists `h-bonds` for CHARMM36, and each entry records both so the deviation is
visible rather than implied. The box is a fixed cube because that is the protocol's box, and a solute that
cannot sit inside half its edge is refused during preparation rather than truncated: DDM (1.85 nm) needs an
explicitly larger box, sucrose (0.925 nm) does not. A molecule whose parameterisation version is unrecorded —
the SwissParam topologies — carries that caveat into its readiness report and into every manifest prepared
from it, without blocking the run. Simulation scripts use eight CPU threads. These defaults do not establish
equilibration or convergence.

An AA run requires no CG mapping or Fast_Forward and publishes the reference a CG parameterization is fitted against. A CG run names a parameterization of the selected molecule: a saved mapping revision, a published Martini 3 reference, a derived composition, or an imported CG model. It does not create a second AA run: the revision kind reads the AA reference that revision recorded, and readiness refuses a model whose source is missing. The reference, composition and imported kinds carry their own topology and coordinates and have no AA half. `/api/references` lists completed AA-only runs for the Auto Param. and Optimisation fit. Inherited AA settings are checked server-side and locked in the form.

Publication retains full-system GRO/TPR/XTC/CPT/EDR/log outputs and solute GRO/TPR/XTC. 07_reference/reference.json records atom order, finite frames, time coverage, composition, diagnostics with units, protocol, and artifact hashes. CG consumers read the shared source trajectory and write only their own mapped and CG products. Analysis scratch copies are temporary and counted in resource admission.

Completion, technical reference eligibility, and scientific validation are separate. The short AA adapter acceptance report demonstrates execution and sharing; it does not validate a molecular model.

## DDM draft execution test
A CG run is queued under the profile its kind owns — `protocol.profile_for_run_type` answers `cg.AA_CG_PROFILE` (`draft-smoke-reference`) for a revision run and `/api/defaults?run_type=cg&parameterization_kind=…` resolves the reference, composition and imported presets. The panel offers no profile control and sends no `profile` key, so the durations a form shows are the durations the run uses.

A caller that names no mapping still falls back to the run-local `mapping_candidate_smoke.json`: a connected 11-bead draft covering all 35 heavy atoms with one documented S-bead size exception. C1 tail beads follow the local dodecane reference; polar bead assignments are uncalibrated chemical guesses. These are software test inputs, not a validated DDM model, and the panel requires a saved mapping before it can queue anything.

The AA half runs at its standard durations (100 ps NVT, 1000 ps NPT, 10000 ps production) and the CG half at 10 ps equilibration and 10000 ps production, in pure water at 300 K. Durations only; the thread budget comes from the stage settings, whose defaults are one MPI rank and eight OpenMP threads. It runs AA → ff_map → the mapping's current parameterization or `ff_inter` → CG → ff_assess → SASA with checks at each handoff. Every run is new; retry preserves the original data.

The SASA stage runs `-ndots 48` on both passes and copies the published Rowland–Taylor `vdwradii_AA.dat` into its AA directory before the AA call (`sasa.sh`; `CODE_VERSIONS['sasa']` is 3, so a run prepared under version 2 or earlier refuses its SASA stage rather than publish a series its record does not claim). The prepared run keeps no copy -- `sasa_radii_aa` is a layout-4 input read in place -- and the validation `surfaces` analysis keeps its own `NDOTS = 240`, so only the CG run's stage changed.

Scripts live in dashboard/execution/scripts/. Scientific assets are read where they live and named in the run's input record: SwissParam and CHARMM36 from their resource folders, Martini from the published set under `references/` (never from a run's own stage directories); the solvent is placed by Insane 1.2.0 on the system's own box instead of a checked-in water box. The MDPs are written from the reviewed profiles rather than copied from the templates. `references/` holds both the published Martini set runs read and what the code parsers index; because the set is read in place, an update must add a new version rather than rewrite a published file an old run names. No ENAP molecule or script is used. GROMACS 2026 TPRs are kept for simulation; analysis uses supported ligand GRO inputs with matching trajectories. Maintained `mdrun` launchers request CUDA offload on GPU 0 for nonbonded work with thread pinning; the AA stages put PME on the GPU as well, while a CG-family leg computes no PME at all -- its MDPs use `coulombtype = reaction-field` -- so its flags carry neither `-pme` nor `-pmefft` (`workflow._uses_pme` gives the atomistic stages the PME brackets, `aa.mdrun_command_flags(..., pme=False)` the CG ones, and a PME scheme that names a device is refused there). Verify the recorded command and GROMACS log when diagnosing hardware selection.

### Stage settings

The stage settings decide the `mdrun` budget and the nonbonded and PME schemes. One helper renders them for a generated AA stage command and for the CG stage scripts, which receive three brackets as environment -- `MDRUN_FLAGS_AUTO` (the minimisation), `MDRUN_FLAGS` (equilibration and production for the CG-style scripts) and `MDRUN_FLAGS_PME` (the AA reference's dynamics) -- with `MDRUN_LAUNCHER`, so a script and a generated command cannot disagree. **The scheme choices and the checkpoint cadence apply to the equilibration and production legs only: an energy minimisation always runs with all five schemes at auto and writes no checkpoint flag.** A CG-family run has no PME to place (its legs are reaction-field): the New run form hides the PME scheme, the FFT scheme and the PME load tuning outside `aa_only`, the CG adapters retire those three keys so an old job or preset can be retried, and GROMACS refuses PME-on-GPU for a system that does not compute PME (run `6ed68979edf0` died that way). The thread, rank and device budget still applies to every stage, because it describes how the leg executes rather than what physics it runs.

One **Nonbonded and constraints** section is shared by every dynamics leg: it exposes `rlist`, `rcoulomb`, `rvdw`,
`rvdw_switch`, `vdwtype`, `vdw_modifier`, `nsttcouple`, `nstpcouple`, `lincs_order`, `lincs_warnangle`, the AA
`lincs_iter`, and the CG `coulombtype`/`epsilon_r`/`epsilon_rf`. A value equal to the reviewed profile is dropped
(`execution.nonbonded.overrides`), so an untouched run writes the reviewed MDP byte for byte, and
`nonbonded.check` refuses at queue time with a 409 the combinations GROMACS itself rejects.

Every Martini-family dynamics profile states Martini 3's LINCS values: `lincs-order = 8`, `lincs-warnangle = 90`
degrees and `lincs-iter = 2` (the CG, pdc, osmotic and transfer profiles, including the osmotic MDP writer).
Minimisations and the AA profiles are unchanged. CG legs keep `constraints = none`, so those values are inert there.

The CPU levers are `mdrun_ntomp` (OpenMP threads per rank) and `mdrun_ranks` (MPI ranks). On this host the ranks are separate processes under `mpirun`; a thread-MPI build would take them inside one process with `-ntmpi` (always written, default 1; an MPI build never gets it), which is why the adapter asks the binary for its configuration instead of assuming, and records the answer as `resource_usage.gromacs_flavour` in the stage manifest. The product of ranks and threads is checked against the machine's cores before a stage is prepared, and concurrent runs are given disjoint core blocks through `-pinoffset` (see *Runs*: the coordinator's CPU allocation).

Each AA dynamics stage — NVT, NPT and production — is a minimisable editor in the form: the summary keeps the
stage's current facts (`100 ps · 2 fs · 50 000 steps · nstlist 20`) and the body holds that stage's **duration (ps)**,
**timestep (fs)**, **neighbour-list rebuild (steps)** and **Verlet buffer tolerance** (`kJ mol⁻¹ ps⁻¹`; `-1` keeps the
profile's pinned `rlist`), plus its **thermostat** (`tcoupl`: V-rescale, Nose-Hoover, Berendsen or no) and
**thermostat coupling time** (`tau-t`). NPT equilibration and production add, because they couple pressure,
**barostat** (`pcoupl`: C-rescale, Parrinello-Rahman or no), **pressure coupling type** (`pcoupltype`: isotropic,
semiisotropic or anisotropic), **barostat coupling time** (`tau-p`) and **compressibility**; NVT fixes its box, so it
offers no barostat. A non-isotropic kind needs several values for `compressibility` and `ref-p`, so the form's one
compressibility and one pressure are repeated for every direction it requires — the file stays valid, and equal
values make the coupling isotropic in effect. The settings column takes eight of the form's twelve columns at desk
width, four controls to a row; `layout.css` scopes that split to the form with the stage editors, so the pdc
workspace's New run keeps its 6 + 6 halves. The timestep changes the step count, not the duration: `nsteps = round(ps / (fs/1000))` and
the trajectory stride is recomputed the same way, so an untouched run is byte-identical to the reviewed profile.
`nstlist` is a floor — `mdrun` may raise it — and exactly `0` for the tolerance is refused by name because GROMACS
refuses it. The timestep has a floor of 0.5 fs and **no upper bound**: a topology with larger hydrogen masses can step
further, and GROMACS' stability is the real limit.

A dynamics stage that selects Berendsen temperature or pressure coupling passes one `-maxwarn` allowance per
selected Berendsen coupling to its `grompp` (so NPT with both selects `-maxwarn 2`), because GROMACS warns about each
Berendsen coupling and those warnings are the run's own choice; every other warning stays fatal, so a stage with the
reviewed V-rescale/C-rescale coupling accepts no warnings.

**Energy minimisation** is its own editor: **maximum steps** (`aa_minimization_steps`, 20 000), **force
tolerance** (`aa_minimization_emtol`, 1000 kJ mol⁻¹ nm⁻¹) and **initial step** (`aa_minimization_emstep`, 0.01 nm).
The reviewed `aa-em-v1` profile declares those three as the run's, so the values reach `03_minimization/run.mdp`
and an untouched run still renders the reviewed file byte for byte.

**Hydrogen mass repartitioning** is one optional run setting (`mass_repartition_factor`, blank = off), because masses
belong to the topology rather than to a stage: a named factor writes GROMACS' `mass-repartition-factor` into all
three dynamics MDPs and no other stage, so every leg states the same masses. It has no default key — a blank field
writes no line at all, which is GROMACS' own default of 1 — and GROMACS refuses a factor its topology cannot take (the
bonded heavy atom would fall below the repartitioned light-atom mass); with the CHARMM36 topology here factor 3 passes
and factor 4 does not. A positive tolerance lets GROMACS size `rlist`; with the protocol's 2.5 nm box and 1.2 nm
cut-offs it usually cannot fit, and `grompp`'s refusal is what the stage console then shows.

**CG runs have the same three stage editors for their own legs** (`cg_minimization_*`, `cg_equil_*`, and the
production editor). CG minimisation states its step cap, neighbour-list rebuild and Verlet buffer tolerance; CG
equilibration and production state duration, timestep (5 fs and 20 fs by default, in `cg_equil_dt_fs`/
`cg_production_dt_fs`), neighbour-list rebuild, Verlet buffer tolerance, thermostat coupling, barostat coupling and
compressibility. The production editor also carries the cadence and cutoff overrides, which are the run's output
rather than the leg's physics. Every default is read from `PROFILES` (`cg._reviewed_stage_defaults`), so an untouched
run renders the reviewed CG MDPs byte for byte; `cg.mdp_values` converts the fs timestep to ps and recomputes the step
count and trajectory stride. The same keys are advertised by `cg`, `composition`, the published-reference sugar
adapter and `cg_import`, so all four CG kinds show the editors. pdc and osmotic still have no stage editors of this kind: their
durations are pdc's leg settings and the osmotic paper's fixed cell.

`box_shape` (AA runs only) offers the GROMACS manual's four useful cells — **Cube**, **rhombic dodecahedron
(xy-square)**, **rhombic dodecahedron (xy-hexagon)** and **truncated octahedron** — all sized by the same **minimum
image distance d** (`box_nm`). `editconf` is asked for `-box d` (or `-bt triclinic -box d d d -angles 60 60 60` for
the hexagon), so every shape has |a|=|b|=|c|=d and the cut-off rule is the same `Rc < d/2`; the manual's volumes are
1.000, 0.707, 0.707 and 0.770 d³. A CG run's box is the one its AA reference already ran.

`mdrun_nb` and `mdrun_pme` accept `auto`, `cpu` or `gpu`. `auto` emits no flag and leaves the profile's own flags untouched, which is what every run did before these settings existed; a named scheme *replaces* the flag it names rather than being appended after it, so the setting cannot be silently overridden by the profile. Choosing `gpu` for PME requires `gpu` for the nonbonded scheme, because GROMACS runs PME on the GPU only then. A run's manifest records the flags it used, and its `resource_usage` records the threads, ranks and build flavour.

Set up the isolated tool installation once from the repository root:

```bash
python -m venv --system-site-packages .venv
.venv/bin/python -m pip install --no-build-isolation --no-deps ./tools/fast_forward
python3 -m venv --system-site-packages tools/polyply-venv
tools/polyply-venv/bin/python -m pip install polyply==1.8.0 pysmiles cgsmiles
```

Readiness invokes each tool's help to check imports as well as executable discovery. Run manifests record resolved tool paths, versions, and input/script hashes. Missing dependencies block execution rather than triggering installation inside a simulation.

5_assessment/validation.json records frame and atom counts, finite coordinates, AA/mapped COG agreement, and actual comparison reports. Inspect plots and SASA curves through the artifact browser. Completion means the execution checks passed; scientifically_validated remains false.

## Dashboard workspace

### Composition models
The Molecule Combination tab is retired; saved composition records and the CG composition run kind remain. A saved
composition is an immutable coarse-grained candidate built by combining one of the 15 reference-backed Martini sugar
fragments with a named carbon-tail recipe. The old browser form submitted identifiers and choices only; the server
re-parses `references/martini_v3.0.0_sugars_v2.itp`, checks the source hash, applies the selected linkage profile and
writes the snapshot. Saved records are reported as `candidate-unvalidated` and are never promoted to scientific
validation by a successful preview, save, or screening run. A saved record also carries a **molecule name** and an
optional **head-molecule link**; `/api/cg-models` exposes it as a named CG model with a *derived* parameterization
(`engine: composition-derivation`, revision 0) built from the recipe and, when linked, the head's published reference.
It is never called fitted. New run offers it as a CG run's composition parameterization.

The saved model's current revision is what `/api/cg-models` lists and New run offers; revision 0 is the derived model,
and a saved later revision appends to `workspace/compositions/parameterizations/<id>.json` (a revision stores the
complete override list applied to the derived base, so it is independently readable and reversible). The composition
API (`POST /api/compositions`, `POST /api/compositions/preview`, `GET/POST /api/compositions/<id>/parameterizations`)
remains for those records; no panel calls it now. Constraints and virtual sites are readings, and the derived topology
today is bonds plus a virtual site. A bond's force constant is capped at 50000 kJ mol⁻¹ nm⁻² — the number the CG stage
clamps to — so a saved value is the simulated value. A `cg` run names `composition_revision` when it consumes a
specific revision, otherwise its current revision (then revision 0), and its manifest records that revision with the
base artifact digest and the staged topology digest. The composition's artifacts stay immutable; only the term overlay
is versioned. `render_gro` writes the same joined geometry — a pre-2026-11-11 record written with the old placeholder
stack would need re-derivation, and this workspace holds none.

A composition is a `cg` run's `composition` kind: one real CG simulation stage over the composition's own topology
and coordinates, plus a `CG assessment` stage that records `skipped` because there is no AA reference to score
against. It never fabricates a score and never claims to be fitted. Composition artifacts and their hashes are
immutable, so changing a choice creates another record.

### Imported CG models
A named **imported CG model** is our own coarse-grained parameterization attached to a catalogue molecule: one `.itp`
or `.top` (one moleculetype, Martini 3 bead types from the published set) and one `.gro` holding exactly those beads
in order.
`models/cg_imports.py` stores it under `<workspace>/imported_cg/<id>/` (16-hex id, name unique per molecule) with
`solute.itp`, `solute.gro`, the published water box `water.gro`, `metadata.json` (`kind: cg`), a generated
`micelle_template.json` (topology/coordinates, the beads, headgroup at the origin, tail direction `(0,0,-1)`) and
`record.json` (molecule binding, submitted names and hashes, model facts, checks). It is not a `molecules/` version:
the molecule's AA files, mappings and parameterizations are untouched.

`POST /api/cg-imports` (`{molecule_id, name, source?, topology:{name,text}, coordinates:{name,text}}`) takes at most
one `.itp` or `.top` and one `.gro` (8 MiB each). A `.top` may wrap the molecule in `[ system ]` and `[ molecules ]`
and include the published Martini 3 force-field, solvent and ion files; those wrapper sections and published includes
are removed from the stored topology, with `removed_sections`/`removed_includes` recorded. Any other include, or an
inline force-field section (`[ defaults ]`, `[ atomtypes ]`, bonded type tables), is refused rather than guessed at.
The catalogue's CG reader (`aa_molecules.cg_model`) checks the files; the
import then runs `gmx grompp` in a temporary one-molecule system with the published Martini 3 force field (warning
budget `itp.grompp_maxwarn`). The result is recorded as `passed`, `failed` (tail of GROMACS' message) or `unavailable`
(no gmx); a structurally valid import is stored even when that check fails, and only `passed` can start a run.
`GET /api/cg-imports?molecule_id=`, `GET /api/cg-imports/<id>` and `DELETE /api/cg-imports/<id>` (`{confirm: true}`,
refused while a queued or running run consumes the model; osmotic records name it in their settings) serve the store;
the Database panel owns the UI and is the only caller of the delete.

The single-molecule `cg` run has an `imported` kind (`parameterization: {kind: "imported", imported_id}`): like the
composition kind it runs one CG simulation and records the assessment `skipped` (no AA reference), and its manifest
records the imported id/name, attached molecule, residue, file digests and check. The pdc template list includes
imported models (attached molecule id; selecting one forces the mapping choice to none), the transfer catalogue has an
**Imported CG models** molecule class (the stored coordinates are the starting frame; the existing neutral-solute rule
applies), and the osmotic series offers imported models for carbohydrate molecules only (the record folder is the
solute root; bead radii come from the Martini type size classes, mass-zero virtual sites excluded).

### Runs
Run admission is per GPU: `Coordinator.admit_device` reads every device the run names (`settings.mdrun_gpus`, a
comma-separated pool of CUDA ordinals; a run without it keeps the scalar `mdrun_gpu`) and refuses a start only while a
device already holds `max_concurrent_runs` active runs, answering "This GPU is busy. Either wait for the run to stop
or choose a free GPU." A run on another device starts alongside; a host that reports no devices answers as device 0,
so its runs stay one at a time. `max_concurrent_runs` is therefore a ceiling per device, not across the host. **A run
also takes a disjoint CPU block:** `execution/cpu.py` maps its per-mdrun `mdrun_ranks * mdrun_ntomp` threads times its
GPU count to GROMACS logical cores (core-major numbering, one thread per physical core), `Coordinator` reserves the
lowest free contiguous block when the worker starts, refuses another start with `CapacityFull` when no block fits,
releases it when the worker ends, and passes the offset as `-pinoffset` through `workflow.run` and
`aa.mdrun_command_flags`; the stage records it as `resource_usage.cpu_pinoffset`. A run that takes the whole host
(threads above the physical core count) prevents another run from starting until it ends. For an osmotic series with
more than one GPU, `workflow.run` writes `stages/01_simulate/mdrun-hardware.json` with one flag set and disjoint pin
offset per device (built by `aa.mdrun_command_flags`) and exports `MDRUN_HARDWARE`; the runner reads it and keeps
one condition on each selected GPU slot, giving a GPU its next condition as soon as its current one ends (round-robin,
up to the CPU-safe concurrency). A failed condition is a gap and the series carries on; there is no stop choice. The header's **resource meter** (`#resource-meter`, `static/js/resources.js`)
polls `GET /api/resources` at boot and every 10 s while visible: it shows distinct devices with an active run over the
host's device count, and physical CPU cores reserved by active runs over the host's physical core count, with the
active run count and logical-CPU (hyperthread) total in the tooltip. The answer comes from the coordinator's own
`WORKERS`/`CPU_ALLOCATIONS` and `devices.detect()`, so it agrees with admission rather than measuring OS load; a host
with no GPU reports `0/0`. On widths at or below 700 px the meter is hidden to keep the header usable. The launch buttons state the choice: an ordinary start records `gpu_sharing='queue'`,
and **Start & share** records `'share'`, which buys one slot beyond the ceiling; `queue` is never refused for capacity.
The Osmotic series panel defaults `gpu_sharing` to `'queue'` and its **Queue series on GPU** button sends that value, so a series submitted while its selected GPU or GPUs are busy waits in the coordinator's queue; an API caller may still ask for `'share'`.
**A resumed run always queues and never shares**: `Coordinator._queue_in_place` forces `gpu_sharing='queue'`, and when
its device is full the prepared run is held (queued, `gpu_queue`, no worker) until `start_queued` finds a slot.
`reconcile` treats a held resume as never-started, not as a worker that died.

Background polling updates individual status fields every ten seconds. Forms, expanded details, mapping edits, and scroll position are not rebuilt. A run row's **Continue** recovers a stopped run (see *Run controls and persistence*), its **Cancel** stops a queued or running run while the server's `can_cancel` allows (a queued run ends before it starts; a running one is marked cancelling and its worker stops it), and a terminal run can be manually deleted from its row (**Delete** beside **Open**, shown only while the server's `can_delete` allows it) or from the Run view's actions block; active workers are protected. Tabs, form values, and mapping drafts are remembered in browser storage. Elapsed time is reported only when recorded; ETA is shown only when present in current GROMACS output. Legacy runs without timestamps show "Not recorded".

The Runs panel is one dense table — the Table/Grouped layouts and their remembered choice are gone — narrowed by a
**Filters** disclosure above it (`web/static/js/runs.js`) with four checkbox groups: run type, status, run role and
method. The run-role group is the seeded-replica protocol, read from the records rather than a separate table: a
replica is a run whose `seed_run_id` names a seed, a seed is that named run (or a run whose own `protocol_role` says
seed, so a family with no replica yet is still a seed checkpoint), and a single run is neither. The role boxes are a
fixed vocabulary rendered by the shell like the status ones; the other two come from `GET /api/run-filters`.
Values inside a group are an *or*, the groups are an *and*, and a group with nothing ticked contributes no clause, so
"no box ticked" needs no special case. The boxes come from `GET /api/run-filters`: `types` is `protocol.RUN_TYPES`
labelled by `protocol.RUN_TYPE_LABELS` overlaid by each feature's `Feature(run_type_labels=…)` (an unlabelled type
reads as its slug), and `methods` is the distinct set runs actually record, labelled by `routes/runs.py`'s
`METHOD_LABELS` — the same map the run card's Method column uses, so a card and the box that narrows to it cannot
disagree. `/api/jobs` takes each of `run_type`, `status`, `role` and `method` repeated
(`?run_type=cg&run_type=pdc`); one value answers exactly as it did before, which is why the Run view's one-type
read and Complexes' `?run_type=pdc&limit=100` index are unchanged, and an unknown run type in a list is still a 400
naming the vocabulary. A tick applies at once, returns to page 1, clears the remembered `ETag`, and is sent by the ten-second
poll too; the choice is saved in browser storage under `runsFilters`, and the panel opens itself when one is
active. A narrowed table that matches nothing says "No runs match these filters" with a Clear filters action, which
is never the "No runs yet" sentence a workspace with no runs gets. When the list's frame is narrower than the
table's 1280 px, the same rows switch to the **narrow-width view**: each run is a stacked block with no horizontal
scroll. The table header stays in the accessibility tree but is visually clipped, each field's `data-label` is
drawn above its value, the actions wrap left and the disclosures stay inside the run. The switch is a container
query on the frame's width, not the window's, so it follows the page measure; the PDC seed-family summary is one
of the same rows and takes the same view.

Each run card states, beside its id and GPU, how much storage the run's generated files occupy (`layout.run_bytes`:
every regular file under the run directory, symlinks never followed, remembered for 30 s because the panel polls),
so a reader deciding what to delete sees the bytes rather than opening the run. Every file counts, not only
trajectories: a transfer run writes no trajectory but keeps xvg, edr, log, cpt, tpr and gro files for every window.
It is a directory fact, not the stage records, because an interrupted stage can leave files its record does not
name. The same line
states the run's **highest observed throughput**, parsed from the `Performance:` lines of its own stage logs under
`logs/` (the largest ns/day GROMACS printed, read from each log's tail and remembered per file's size and mtime), so
two runs' speed is comparable without opening either; a run whose logs record none states no number. Each run card
shows the workflow stages from its manifest and, expanded, one **Stage settings** disclosure with the values the run recorded, grouped by stage (`web/stage_settings.py`; only recorded keys are shown, under the setting's concise display label so each table column keeps room for its value). For an `aa_only` run the progress bar is four contiguous segments -- minimisation, NVT, NPT, production -- whose widths are each stage's step count over their total (`aa_minimization_steps`, then `ps * 1000 / dt_fs`); the current stage fills by its own log percent, earlier stages are full and later ones muted. CG, pdc and osmotic runs keep the single fill. The Artifacts, Commands and stage records, and Console disclosures are retired; the run directory remains the artifact record (`GET /api/jobs/<id>/artifacts`) and stage records remain in the manifest and the Analysis card. The default `snapshots` analysis stays retired: a run holds only the structures and trajectories its own stages wrote, and a frame series is on demand — `frame-series` samples a chosen segment into one multi-model PDB (`analysis/runs/frame_series.py`), never on a cadence.

A run can be renamed from its Runs row. `POST /api/jobs/<jid>/rename` moves the directory, rewrites the references
that name it and retires the old name with no alias; the row's and the manifest's `label` follow the name too. A
busy workspace is not a refusal: the rename is queued on the row (`pending_rename`) and answers **202**, then
`Coordinator.apply_pending_renames` applies it when nothing is running, and `DELETE /api/jobs/<jid>/rename`
cancels it. An unchanged or invalid name is a 400 and a taken, retired or occupied one a 409 before anything is
written.

A seed's replicas are one row in the Runs table: `runs-pdc.js` listens for the engine's `dashboard:runs` event and
folds a completed seed's replicas into one row whose strip links `r1`, `r2`, ... in index order, with the engine's
per-replica rows hidden beneath it. **Show replicas** reveals those rows, so Clone/Rename/Delete/Restart stay the
engine's own. A family with one replica is left alone.

The Runs row's **Diagnostics** disclosure opens with LINCS warnings read by `analysis/runs/lincs.py` from the stage
log and the `stepN[b|c].pdb` frames (`GET /api/jobs/<jid>/lincs-warnings`, `runs-lincs.js`): a warning table, the
constrained-bond table, the neighbourhood of the worst pair, and **Show initial frame**/**Show after constraining**
in one shared dialog. An osmotic stage writes those frames inside `conditions/<condition>/` rather than beside the
series log; the reader searches the condition directories, uses a lone condition's frame, and when several share a
step chooses the one whose frame matches the warning's recorded bond lengths. An unresolved tie reports no frame.
Bond matching and the neighbourhood are minimum-image in the frame's `CRYST1` cell. Not every warning has a written
frame, and the card offers no nearest-frame fallback.

### Run view
One run, its structures and its CG chain segments, registered in **both** workspaces and scoped per
workspace by `web/sections.py`'s `run_types` (validation: `aa_only`, `cg`, `osmotic`, `transfer`;
protein-detergent: `pdc`). The panel asks `/api/jobs` for each in-scope type by name (`?run_type=`), so it
renders this workspace's runs rather than narrowing a page. The Analysis card has two modes -- **Figures** and
**Stage settings** -- and reads the latter from `GET /api/jobs/<id>` the first time it is opened for a run; it is
the same grouped record the Runs row shows. AA and CG structures come from the artifact route;
a CG structure is sized from the model's own size classes and coloured by type family through
`static/js/ngl-beads.js`, with the legend drawn from the same table. `structures.structure_records` writes each
protein bead's own `bead_element` and `bead_family` from its chain's `[ atoms ]` type column position by position
(the same name match the bonds use); a bead whose name is not the chain's at that position keeps the `C`/unstated
stand-in, never another bead's class. So a martinized protein is drawn at its own sizes and families rather than as
one grey bead set, and a frame series carries the same columns because it shares the writer. The bond rule is one
helper (`static/js/run-view-structure.js`): a file carrying CONECT is drawn from those records and never guessed at,
a coarse-grained file is `inferBonds: 'none'` even without CONECT, and only an all-atom file with no CONECT is
left to the viewer's inference. A seeded replica never runs the build stage: its `detergent_CG.itp` is copied into
its own `inputs/`, so pdc's topology lookup falls back there (`layout.molecule_topology(..., when_empty=)` /
`layout.staged_topology`) instead of drawing every detergent bead unbonded and grey.

A structure carrying both writer residues (`PRO`, `DET`) and no third is drawn in two layers, decided by the loaded
structure rather than the run type: the protein over the whole `PRO` residue in one representation, its `BB` beads in
`BACKBONE_COLOUR` (0xe6b800) and its side chains in their family colour, at `BACKBONE_BEAD_SCALE` 0.7 and
`BACKBONE_OPACITY` 1; the detergent in the family palette at `DETERGENT_OPACITY` 0.35, so the fold reads as the
dark line and the micelle as faded context. NGL's opacity is one uniform per representation, so the protein is three
layers -- a `spacefill` layer for the backbone beads (solid), one for the side chains (solid), and a
`ball+stick` `cylinderOnly` layer over the whole `PRO` residue for the bonds, which keeps the
backbone-to-side-chain bonds a two-selection split would drop.

A **Schematic view** checkbox (`#run-view-schematic-<side>`) is shown when the loaded structure has a protein
backbone or a bonded detergent tail, and redraws the component in place. It is the picture the published
protein-detergent figures use: the protein as one `licorice` backbone tube (no side-chain beads, solid) and the
detergent as a thicker `licorice` tube over all of its own bonds, with a `spacefill` layer of head beads at
`SCHEMATIC_HEAD_SCALE` 2.4 times the `BEAD_SCALE` radius, so a sugar head reads as a head. The detergent's five
families come from `SCHEMATIC_FAMILY_COLOURS`, a darker copy of the family table, and the legend is handed that
same table while the schematic view is on. The whole detergent -- head and tail -- is drawn at
`SCHEMATIC_DETERGENT_OPACITY` 0.5, so the protein stays the subject. The tail is the C family
(`pdc_placement.tail_bead`'s rule) excluding a virtual site, whose name ends `VS` because a TC4 ring site is also
C; the head selection is therefore every `DET` bead that is not a tail, which keeps the virtual sites and the
head-to-tail bond. The tube widths are NGL `licorice` radius scales
(0.9 for the backbone, 0.6 for the detergent), and a trajectory series on the stage is redrawn with the same
choice. A file with a third residue keeps the layered picture; a molecule-only run, and a detergent with no
bonded tail, hides the checkbox.

A file is drawn as a static structure until the reader asks for frames: the
**Trajectory** block (`static/js/run-view-trajectory.js`) offers one segment at a time and plays the run's one
stored `frame-series`: `analyses/frame-series/run-frames.pdb` and `frames.json`, replaced in place by every build
whatever arguments it was given (one record, `stable: true`, in `/api/jobs/<id>/analyses`). `run-frames.pdb` is
fetched only when Play is pressed — never on mount — and Play/Pause, frame seek, −1/+1, speed, loop and a
`t = <ns> · model <i>/<n>` readout come from that build's `frames.json`. **Frame options** is a disclosure, not an
action: the one submit builds, its label says Build frames while the form names other arguments than the stored
build and Recompute frames when they match, and the block says so when the stored series was built with other
arguments. A series built before this change, in `analyses/frame-series/<signature>/<attempt>/`, is still found by
matching the form's arguments. The PDB writes its bonds once, in one `CONECT` block after the last `ENDMDL` (`structures.series_pdb`), measured on the vendored
NGL to bind every model; a series with no resolvable topology says it carries no bonds rather than inventing them.
`structures.series_pdb` also writes one `CRYST1` from the sampled trajectory's box -- `None` when the run states no
usable box -- and the player adds NGL's `unitcell` representation after the frame decorations. The form
takes segment, atoms, **ns per frame** (the form opens at 0.1 ns per frame from 0 to 20 ns; a blank interval
aims at about 120 models over the chosen window, and blank start/end is the whole file; one series holds at most
400 models), start/end ns, **PBC**
(`none|mol|res|atom|whole|nojump|cluster`), **Box centre** (`tric|rect|zero`), **Centre**, **Fit**
(`none|trans|rot+trans`) and the **Group** the centre or fit acts on (`protein|solute|fragment:<letter>`). The
**Fit** and **Group** picks are the fit controls and are never disabled. The form states the arguments of the
next build, so a stored series built with a fit is described by its own summary line. The
producer converts the interval with the trajectory's own time step and records the cadence it actually got, so a
request finer than one frame is reported as one frame, never as the wish. `pbc`/`centre`/`fit` are view
modifications: `frames.json` records the `view`, `run-frames.pdb` carries a `VIEW MODIFICATIONS` REMARK, and the
trajectory itself is never rewritten. `mol`/`res`/`atom`/`whole`/`nojump` are MDAnalysis transforms in process;
`cluster` is the one treatment GROMACS alone provides, so the producer writes the sampled frames to a temporary XTC,
clusters it with `gmx trjconv -pbc cluster` and reads the result back, removing the temporary files. Its index file
names both the clustering group (`view`) and `System`, because `-n` replaces GROMACS' own group table and an output
group that is not in the file silently becomes the clustering selection. A `cluster`
request stages the trajectory's `.tpr` (`<stem>.tpr`, then `run.tpr`, then `topol.tpr` beside it) and is refused at
queue time with a sentence when the run holds none. `boxcenter` names the point `centre` moves the group's
geometric centre to (half the box-vector sum, half the diagonal, or the origin) and is passed to the cluster call;
it does not shift a PBC-only view (measured against GROMACS 2026.3). `-pbc mol -center`, `res`, `atom`, `nojump`,
centre (`tric`/`rect`/`zero`) and `cluster` are pinned by differential tests against `gmx trjconv`; `-ur` and the
remaining `trjconv` options are not offered. Submitting
arguments that already have an attempt reuses it (`200`), and changed ones queue a new attempt (`202`). An old
attempt recorded with `stride`/`assembled`/`fit: protein|beads` is read as the view it described (a frame step,
`pbc mol` + centre, a rigid fit) and is still found and played, labelled as built with a frame step. A series
built from other bytes says so: `frames.json.trajectory_identity` is compared with the segment's `identity`. A `pdc` run is drawn here too,
and its CG chain is presented as **segments**: a
protein-detergent run rebuilds its system when the removal path takes detergents out, so its legs are not one
trajectory. `GET /api/jobs/<id>/trajectory` answers them in stage order (`analysis/runs/segments.py`) — each
entry's `structure`, `trajectory`, `atoms` and `group`, the `boundaries` where the atom count changes, a
stage that only re-declares another's file marked `duplicate_of` rather than played twice, and each trajectory's
content `identity` (size and both ends) so a series can say which bytes it sampled. A `structure_url` names
`/structure` for a `.gro` and the artifact route for a `.pdb`. The panel renders one row per stage under the
frames, `data-idle` for a stage with nothing to play and `data-boundary`
for the rebuild, with both counts. Legs sharing a `group` are one system a player may concatenate; a change of
group is where it must switch files (measured on `00b9ae6db23f`: 11,708 atoms through
minimisation/NVT/NPT/assessment, 10,427 in the extension). The table is rendered only for a pdc run. `GET
/api/jobs/<id>/structure?path=<run-relative .gro>` serves a coarse-grained structure with the run's own `[
bonds ]`/`[ constraints ]` written as CONECT (the topology located by
`analysis/runs/layout.coarse_topology(run_type)`: `3_initial_CG` for a single-molecule CG run, the detergent's
`02_system/detergent_CG.itp` for a pdc one; a single-molecule run still falls back to the manifest's
`FINAL_ITP`); a `.pdb` is refused to the artifact route.

The analysis subprocess reads a work directory holding only the patterns its kind declares (`kinds.py`), so a role the layout can resolve is still invisible there until the kind copies the files. A kind whose sources its request decides declares `Kind.source_hook` instead: `frame-series` stages the chosen trajectory and structure plus the writer's topology/mapping inputs, and the queue hashes them, so changed bytes are a new signature rather than a stale series. A kind that keeps one published series per run declares `Kind.stable_directory` instead (`frame-series`: `analyses/frame-series`): the coordinator gives it one record and that directory, a build replaces the pair in place through `files.atomic_copy` with `frames.json` last, and a failed build leaves the previous pair untouched.

The on-demand **trajectory overview** (`analysis/runs/trajectory_overview.py`) samples the run's latest playable
segment -- at most 200 frames in one sequential pass -- and publishes a figure and a JSON record. The panels are
labelled generically -- **RMSD**, **Radius of gyration**, **Largest aggregate**, **Temperature**, **Pressure**,
**Potential** -- because the same figure is drawn for a protein, a micelle and a small molecule. RMSD and radius of
gyration are measured on the protein, or the largest molecule aggregate when the run has no protein; the aggregate
panel is drawn only when the segment holds more than one non-water molecule, since one molecule cannot aggregate.
Temperature, pressure and potential come from the trajectory leg's own EDR, and an AA-only run's extracted
`07_reference/lig.xtc` takes them from the production leg (`06_production/run.edr`) that wrote the source trajectory.
A third row draws the equilibration legs' own traces: **Minimisation potential** against step, **Equilibration
temperature** and **Equilibration pressure** against time (the NVT and NPT legs where the run has them). `sources()` stages one EDR per leg explicitly -- AA `03_minimization/run.edr`,
`04_nvt/run.edr`, `05_npt/run.edr`; CG `4_CG_sim/CG_min.edr` and `4_CG_sim/CG_equil.edr` (the CG equilibration is the
pressure-coupled leg); pdc `03_minimisation/system.edr`,
`04_nvt/system.edr`, `05_npt/system.edr` -- and the producer reads only the one term each panel needs, bounded to
`ENERGY_POINTS`; a leg whose file or term is absent is omitted rather than drawn empty. The record keeps those series
under `stages`, with the same summary statistics as every other series (no per-ns slope for a step-counted
minimisation).
`energy.components` carries the EDR's own component terms -- Angle, Proper-Dih., LJ-14, Coulomb-14, LJ-(SR),
Coulomb-(SR), Coul.-recip. and Potential, plus Bond and Improper when the leg wrote them -- and
`energy.pressure_tensor` carries the `Pres-*`/`Vir-*` terms when the leg wrote those, so the record can say which
term moved rather than only the total. `energy.drift` fits OLS slopes of Total-Energy, Potential and Kinetic-En.,
records their ratio |slope(total)|/|slope(potential)| and sets an `nve` flag; the flag is meaningful as energy
conservation only when the leg has neither thermostat nor barostat, and otherwise the slopes are an energy-balance
diagnostic. `energy.interactions` holds the terms whose names contain ':' (energy groups) when present; this build
sets no `energygrps` in its MDPs, because GROMACS refuses multiple energy groups with GPU nonbonded (`Multiple energy
groups is not implemented for GPUs`) and this protocol's dynamics run on the GPU. A CPU-only run, or an `mdrun -rerun`
with an energy-group tpr over the production trajectory, remains the supported route to those cross terms.
Every inter-molecular
distance is minimum-image: `whole.xtc` keeps molecules whole but does not cluster the micelle, so raw distances across
a box face would report one micelle as fragments. The record states the box and the PBC treatment.
`rmsd_nm`, `gyration_nm`, the aggregate's largest/count/free series and every energy term the EDR holds each carry
`n`, `mean`, `std` (sample standard deviation), `sem` (a naive standard error that treats the frames as independent)
and `block_sem` (the standard error of five block means, the honest one for a correlated MD series), plus `median`,
`p05`/`p95`, `min`/`max` and `first_half_mean`/`second_half_mean`; when the series carries times it also carries
`slope_per_ns`, `slope_stderr`, `r2` and `rms_from_fit`, and a series of four or more points with spread carries
`autocorr_time_samples` (the integrated autocorrelation time in frames) and `effective_samples`. `shape` summarises
the subject's radius-of-gyration tensor with the same statistics -- its three eigenvalues, the asphericity, the
acylindricity and the relative shape anisotropy -- and `rmsf_nm` adds per-atom RMSF after the same optimal rigid-body
fit as RMSD, as mean and max, with the per-atom list published for small subjects. `end_to_end_nm` carries the
maximum pairwise distance in each sampled frame, measured only for small subjects because it is O(N²) per frame.
Each panel keeps its raw samples
faint and thin under a thick opaque moving average (5% of the plotted points, 2–25 samples, stated in the legend and
recorded under `smoothing` in the JSON). Its Run view Analysis card's button posts
`/api/jobs/<id>/trajectory-overview`; a run holding no trajectory is answered by the producer's own skip.

Analysis graphs expand inline in the Run view's Analysis card: the run's current figures, ff_assess PNG plots and a Plot SASA action that generates an image from measured AA/CG XVG data. The Runs card no longer draws them. The figure tabs are images (PNG/SVG); an interactive HTML artifact is published data, not a figure tab, so `surface-comparison.html` is no longer produced and an older one stays downloadable as an artifact without being listed. Original XVG data are preserved; SVG artifacts remain previewable. Reads use byte offsets and bounded chunks; the display keeps up to 256 KB.

Each monitor's Analysis card also carries the sections a feature registers (the validation feature adds **Geometry**, **Bonded terms** and **Shape and volume**), read from `GET /api/jobs/<id>/mapping-consistency`. The old Mapping Validation tab is retired; those three per-run cards moved here, and the across-molecule table remains only as the transferability API. Every completed run gets the card: a `cg` revision run offers the three sections, a stopped one with no published comparison names the missing record and offers **Calculate the comparison**, and an `aa_only`/`pdc` run states in one line why the comparison is not defined. The button posts `/api/jobs/<id>/mapping-consistency` with `{}`; the validation feature's `_mapping_payload` fills the mapping snapshot, molecule and `cg_names.final_itp` from the run's own record, so the request cannot name another run's mapping. The engine's section registry is `web/static/js/run-view-analysis-extension.js`; features register through `registerRunViewAnalysisSection`/`registerRunViewAnalysisNotice`, and the engine imports no feature.

The sections are also perspectives on one **comparison map** above them. The engine hosts it (`registerRunViewAnalysisMap` in the same extension module) and hides it on Figures; the validation map fetches the published record plus `stages/2_mapping/model.json`/`mapped.gro`, resolves `(1,A)`, `B01` and the mapping name onto one bead key, and draws the Bonded Interactions Plotly scene — displacement and pair lines for Geometry, terms coloured by overlap for Bonded terms. The section tabs call `setMode`; the bead selection survives the switch. Selecting a term row in Bonded terms (a bond, an angle or a dihedral) dispatches `rvm-term-select` to the map, whose one `selectTerm` state draws the same line or arc at the selected width, halo and status sentence; the pane remembers the term across a tab switch and re-announces it, and the selection clears when the published comparison attempt changes. A headline and top-three ranked attention list, computed per perspective with no composite score, sit under the map; in the full-width card (`#run-view-monitors.one-column`, the second monitor minimized) the scene and that reading box sit side by side with the map head across both, while a half-width card keeps them stacked. Bonded terms groups the bonds and the angles in separate `<details>` closed by default (dihedral rows stay flat), and "Our fit against the independent estimate" is a closed `<details>` too; a map attention item opens the group that holds the row it focuses. Selecting a term also shows the Fast-Forward panel: the reference and simulated distributions from the on-demand `ff-interactions` record (`GET /api/jobs/<id>/ff-interactions`), with **FF Hellinger distance**, **FF score** and the dashboard **overlap coefficient** labelled as three different numbers. The analysis reads text `.dat`/`.out`; a reference-seeded run resolves the side from the parameterization store and records that source, and a missing side is stated rather than drawn as a one-sided comparison.

Shape and volume draws one Plotly scene from the published `surface-comparison-aa-cg.json` with the AA and Simulated CG meshes and their markers, toggled by two checkboxes that are that scene's legend, and the SASA table (Model, Mean SASA, SD -- no frames or duration) beside it in the full-width card and below it otherwise; the bead-overlap figure keeps its own smaller 640x300 frame. The card's analysis list is a checklist (`analysis-check`): one item per kind, ticked when that kind's latest attempt completed, an empty box and the last log line when it failed (no Log link; the stage log remains in the run's artifacts), and a Cancel control while it is unsettled. Every Plotly host is observed, so a width change (the monitor toggle) resizes its graph.

Shape is the exception: it replaces the map with the surfaces analysis's primary pair, drawn from `surface-comparison-aa-cg.json` — AA and Simulated CG meshes in two panels on the same probe/extent — plus a 2D SASA-vs-time chart from the per-model `sasa.xvg` files. The route rebases both the pair and the xvg paths to run-root artifacts; an attempt from before the pair existed shows its own SASA table and series plus an actionable sentence and **Recalculate surfaces**, with no figure (the surfaces analysis no longer writes the HTML comparison). The bead-overlap analysis stays a separately labelled block (`Bead overlap · separate analysis (not surface area)`), and **Calculate surfaces**/**Calculate bead overlap** queue the empty-body kinds. The overlap analysis compares the **mapped** AA trajectory (`2_mapping/mapped.*`) with the CG leg, not the all-atom reference, and reads each side's own residue name (`overlap.publish`).

### New run
Shows the exact packaged input paths, executable availability, and missing workflow requirements. The same readiness check runs server-side on submission and retry. Unsupported methods and incomplete workflows cannot be queued. The dashboard accepts registered molecule directories; arbitrary uploads and SMILES are not offered.

The form offers two run types: **AA run** (`aa_only`) and **CG run** (`cg`; `osmotic` has its own panel). A CG run chooses a **Parameterization** of the selected molecule — a saved mapping revision, a published reference, a composition, or an imported CG model — and no mapping/AA pickers of its own. An imported model's own topology and coordinates are simulated; the molecule input block states that no AA inputs are used. **Starting coordinates** is `stored` (default: the frame the fit saved with the revision) or `remap` (re-read the AA reference for analyses that need `mapped.xtc`); a revision with no stored frame refuses `stored` and says so. The "Input files consistent" block is a closed `<details>` whose summary keeps the verdict and molecule facts. Stage settings are saved as named per-workspace presets (`/api/setting-presets`), with one default per run type; a run records the preset it used as `settings_preset`. A blank label is generated as `[molecule]-[AA|CG]-[length]ns-[YYYYMMDD]` (e.g. `Lactose-CG-15ns-20261110`), with the length summing equilibration and production; the field stays editable and a **Suggest** button restores the suggestion. The retired `aa_cg`/`sugar_cg`/`cg_composition` records are migrated to `cg` by `cli/migrate_run_types.py` (manifest + job row; stages untouched); a record still naming one is refused with the CLI's name.


Exposes the AA and CG stage editors, temperature, trajectory output interval, and SASA probe radius. Each numeric value has a Default button; the two random seeds have **Generate**, which draws an integer in `1..YYYYMMDD` (today in local time) rather than a fixed default. Defaults come from the packaged Fast_Forward/CHARMM/Martini MDPs at the profile the run type owns: a CG revision run starts at 10 ps equilibration and 10000 ps production, a composition run at the same preset, and an AA-only run at the standard durations. Submitted settings are range-checked, converted to stage-specific nsteps, recorded in the manifest, and applied only inside that run directory.

The AA **NPT production** editor also carries five optional cadence boxes -- `aa_production_nstlog`, `_nstenergy`, `_nstxtcout`, `_xtc_precision` and `_nstcomm`. Blank keeps `aa.mdp_values`' own derivation (the trajectory stride from `output_interval_ps`, with energy and log capped at 500 steps); an explicit trajectory step count overrides the ps-derived stride for production only, and the precision and COM-removal lines are absent unless named. The equilibration legs keep their derivation.

Visible **Constraints** is the AA half's only distance-constraint control: `constraints` is a `CHOICE_SPECS` entry (`none`, `h-bonds`, `all-bonds`) whose value goes into every AA MDP, defaulting to the force-field entry's own (`all-bonds`). A CG reference, composition or imported run shows it disabled at `none`; the CG profiles state `none` themselves, so the control carries no CG value. It selects bond-to-constraint conversion only -- a topology's own `[ constraints ]` block is enforced by LINCS whatever it says.

The AA leg's **Topology** group carries **Virtual sites** (`vsite`: `none`, `hydrogens`, `aromatics`). `none` consumes the
stored ITP unchanged. A vsite run builds a pdb2gmx topology at prepare: an RTP residue is written from the ITP's own
atoms and explicit bond/angle/dihedral rows, a temporary force-field overlay adds the ligand's atom types plus the
MkVsites-derived dummy types, constraints and `.vsd` entries, and `gmx pdb2gmx -vsite <choice>` writes
`molecule.itp`/`molecule.gro`. The generated moleculetype, coordinates, atom types and constraint types are written
under `stages/common/molecule/`; `system.top` includes them before the molecule, and `solute.ndx` covers the
generated atom count (the CH3 dummy masses make it larger than the stored coordinate file). `vsite.json` records the
choice, the derivation report, the RTP digest, the command, the generated hashes and the mass/charge check; the
stored ITP stays the provenance. A `grompp` run on the generated topology happens before the run is published, and
its refusal is the prepare refusal -- there is no silent fallback to all-atom. `Aromatics` is GROMACS' deprecated
choice and is limited to the `.vsd` constructs MkVsites derives (terminal CH3/NH3/NH2 and OH angle constraints);
CH2/CH/NH are not converted. A CG run consumes a reference that already ran, so it does not offer this choice.

A preset saved before this choice existed does not carry a `vsite` key; loading it resets the control to
`none` rather than inheriting an earlier build. An explicit `vsite` with `mdrun_update=gpu` is refused at
queue time: GROMACS update groups cannot be combined with pdb2gmx's virtual-site types.
pdb2gmx's `-vsite hydrogens` is not selective: it converts every hydrogen, and its CH3/CH2/OH constructions
use out-of-plane or four-atom sites that update groups reject. A hybrid that keeps only linear sites would
need a custom topology builder (the naive row-removal prototype breaks on the vsite methyl carbon's bonds).

Inside the folded molecule input check, **Derive virtual sites** posts `/api/molecules/<family>/<id>/virtual-sites` and shows
what MkVsites derives from the molecule's own topology: dummy atom types and masses, dummy--dummy and
dummy--anchor constraints, OH angle constraints, and the `.vsd` lines a force field needs. The report is
read-only -- it queues no run and changes no setting -- and the action is hidden for a composition or an
invalid molecule. The same derivation is the CLI `python -m dashboard.cli.derive_vsites --itp PATH
[--force-field DIR]` (or `--rtp PATH --residue NAME`), which prints JSON or writes `--out`. The implementation
is an adapted port of MkVsites (Larsson, Kneisz & Marklund, *J. Comput. Chem.* 41:1564-1569, 2020; MIT), not
a vendored copy; it uses the molecule's exact inline bond/angle rows first and a force field's `[ bondtypes ]`/
`[ angletypes ]` only where a row carries no parameter. Its scope is MkVsites' own: terminal groups with one
heavy neighbour and the rest hydrogen, plus OH angle constraints. It does not convert CH2/CH/NH, and it does
not rewrite a topology; using the parameters in an AA run is the next phase.

The form also carries a collapsed **Other run options** group: CG production output cadence (`nstlog`, `nstenergy`, `nstxtcout`, `xtc_precision`, `nstcomm`), CG production cutoffs (`rlist`, `rcoulomb`, `rvdw`), and execution (`mdrun_pmefft`, `mdrun_update`, `mdrun_tunepme`). The CG legs' timestep, neighbour list, Verlet tolerance and couplings live in their own stage editors (above), not here. `cg_seed` is a visible CG control; `box_shape` is an AA-run control (the four cells above), and the CG production tolerance accepts `0.001`–`0.1` only, because GROMACS refuses exactly 0 and the CG profile has no pinned `rlist` to fall back on. MDP overrides are accepted only because they are in `SETTING_SPECS`/`CHOICE_SPECS`; an untouched run writes the reviewed MDP byte-for-byte. Help text is one server-side map (`execution/settings_help.py`) returned with `/api/defaults`: MDP fields quote the GROMACS 2026-rc manual, execution fields quote `gmx mdrun -h`; the template carries no prose. Info buttons are focusable and expose the tooltip through `aria-describedby`.

A CG run's **reference** parameterization is a published Martini 3 sugar entry: Sucrose `SUCR`, Trehalose `TREH`, Lactose `LAC`, Glucose `GLC`. The start is the molecule's AA coordinates mapped onto the published bead layout; the topology is the entry's own terms; the run is one molecule in Martini water with the CG profile, no AA stage and no Fast-Forward fit. Glucose's layout identifies `GAL` because aldohexoses share one bead pattern; the molecule's identity selects `GLC` and the model says so. Maltose has no published entry and is refused. `GET /api/readiness?run_type=cg&parameterization_kind=reference&sugar_entry=…` is the gate.

Lists compatible completed AA runs for AA reference reuse. Selecting one records its ID and checksum as the run's
`shared_reference` and points `AA_REFERENCE_DIR` at the already-published reference; nothing is copied, the source
is re-verified before every stage, and its artifacts are never modified.

In the **protein-detergent** workspace the same panel queues a `pdc` run and reads its controls from
`execution/adapters/pdc.py` (`validate_payload`, `SETTING_SPECS`, `CHOICE_SPECS`; the settings vocabulary lives in
`pdc_settings.py` and is re-exported): the detergent template and
protein, the **model** the belt is built from — `GET /api/pdc/models` lists that detergent's saved mappings a
build can reuse, joins each to its parameterization by content hash (a revision is keyed by content identity,
and a record's `owners` list is inferred, so a name is not an address), puts fitted ones first and labels
every entry with what it carries (`revision 2 · 11 beads · 26 terms · fitted 2026-10-22`, or `… · derived
terms`) — the **initialisation** style (`lattice`, `self-assembly` or `charmm-gui`), an aggregation number, salt, a positive
integer seed, the protein **subunit** selection, whether the back-map runs, the back-map's **protein virtual sites**
(`protein_vsite`: `none`, `hydrogens` or `aromatics`, passed as `gmx pdb2gmx -vsite` to every protein topology
CG2AT2 builds; `none` adds no flag), and the **Prepare protein** toggle
(`prepare_protein`, on by default wherever the build has a protein: the stage skips by name when `pdb2pqr` is
not resolvable). `GET /api/pdc/preview/placement` derives a live **system preview** — the frame the build
would write: the protein (and the ribbon it was coarse-grained from), the detergents' full bodies, and the unit
cell from `basis.box_nm`. **No water and no ions are drawn** (the user's decision, 2026-11-23): they are the
first equilibration leg's, not the build's, and a 10,000-40,000-bead cell both cost seconds to render and hid the
belt behind it; `basis.solvent_reason` says so in one sentence. A gate that refuses comes back as
`valid: false` with its sentences -- and, when the placement still produced centres, the same dry frame plus
`basis.problems` (the red rings and beads the card draws, with `basis.problems_truncated` when the 200-mark cap or
an out-of-box mark dropped some); a refusal with nothing to draw (no centres, a template, a preparation, a model)
carries no `pdb`. The dry system's whole-system centroid is aligned to the cell centre before
solvation; Insane's own translation is undone on the solvent, the frame is wrapped molecule-by-molecule into the
0..`box_nm` cell, and the cached ribbon is moved by that one `basis.centring.shift_nm`; the box is drawn at the origin,
so the system is at the cell middle and the solvent stays inside the edges. Its `basis` carries the protein's **secondary structure** — the DSSP letters
martinize2 was given, keyed by the residue number the frame gives each residue, the `helix`/`sheet`/`coil`
class each falls in and their counts (`pdc_preview.SECONDARY_CLASSES`, one table) — so the card colours a
backbone bead by its residue's class and prints the assignment's own totals; a residue the frame cannot give
one class to (its number holds two residues of different classes) is left uncoloured rather than guessed at.
The basis also names the **all-atom protein those beads were coarse-grained from** --
`basis.protein_structure`, a cache key and the URL of `GET /api/pdc/preview/protein?key=`, which serves
`preview/cg/<key>/protein_selected.pdb` (the prepared structure instead, for a prepared derive) and refuses a
key that is not a cache entry name with 400 and an uncached one with 404 -- so the card draws it as a neutral
ribbon **under** the beads -- with the protein's bead representations drawn translucent over it and the
detergent's left solid, because at full opacity the beads hide the very atoms they were coarse-grained from --
and a build with no protein names neither. That ribbon is the structure the beads stand for; it does not
restate the classes, which are the beads' own residues'. The **Bonds** control switches the protein's
representations between `ball+stick` and `licorice` so the frame's own CONECT records read at preview scale,
and **Ribbon** shows or hides the ribbon; both send nothing, stay out of the derive's inputs and change no
derived value. The **encapsulation estimate** (`GET /api/pdc/proteins/<entry>/encapsulation`) reports how many
detergents the apolar surface implies: the slab's apolar solvent-accessible area divided by the hemispheric area the
mapping's **free-end tail beads** present (`coverage_area_nm2 = 2*pi*sum(r^2)`; a free end is a non-virtual C/SC/TC
bead of degree one in the mapping's `connections`, so a branched detergent such as LMNG contributes two; each radius
comes from its Martini 3 size class, and a mapping with no connections or no free end is refused). The form sends
the `mapping` it has selected, so a molecule holding drafts that disagree about an end bead's size is sized from the
model the run will build from; with no mapping named, every saved mapping must agree. The panel's row is *Apolar
area one detergent covers*. Structural import lands the file in the workspace's `proteins/` with a sidecar.

The third initialisation is the CHARMM-GUI torus (`placement_mode: 'charmm-gui'`, labelled **Torus · CHARMM-GUI
2013**; the belt is labelled **Pre-assembled micelle · belt**). It reproduces Cheng et al. (2013): `N` head sites
are drawn at random on the outer half of a torus about the protein's hydrophobic band, separated by Metropolis
Monte Carlo with a soft Gaussian core and a hard wall inside the protein (no clearance or body-gap gates), then
replaced one for one by the selected conformation library's poses, head pinned and tail along the inward normal.
The cell is the paper's `L = max(2(rm+rp), 2 max(rm, max|Z|)) + 2 tw`, where `rm` is a per-detergent constant in
`resources/micelle_radii.json` (measured once from a pure-micelle run with
`python -m detergent_pdc.conformations radius <run> --workspace workspace/dashboard`) and `tw` is the **Water
thickness (nm)** setting (0.5–5, default 1.5, `water_thickness_nm`, shown only for this style). The Monte Carlo is
capped at 200 sweeps and a packing that cannot reach half a bead is refused rather than retried; one detergent per
run, CG only. The paper's method is written up in `docs/research/2026-12-07-charmm-gui-micelle-builder.md`.

Its **Stage settings** are one `fieldset.run-settings` inside the closed **Advanced settings** details, with four
editors — minimisation, NVT, NPT and one **CG production** editor for the assessment and extension legs — and, below
them, five sections that used to be a folded *Other run options* block: output cadence, neighbour search and
cutoffs, salt/seed/box, back-map and execution. Every editor starts collapsed, and the facts line in its summary still
states what it holds. The panel leads with **What to launch** (single, seed or replicas), groups the detergent,
protein, placement style and detergent shape under **System**, and puts the run name under the preview in the right
rail. Every grid is three controls across at desktop width, two below 1100 px and one on a phone; **Detergent belt
and sampling** is one three-column grid holding the count (the placement style is the System row) and the six belt
numbers (gap, minimum body-bead
distance, axial window, vertical spread, vertical offset and the outlier distance), whose labels carry only their
unit (`nm`) with the explanation in the setting's info button (`setting_help.HELP`). A dynamics
editor opens with **Duration · Timestep · Steps**: the count carries no `name` (it is derived, never posted) and
editing it back-solves the duration; a blank timestep is the reviewed profile's own dt (5 fs equilibration, 20 fs
production), so an untouched run writes the reviewed MDP byte for byte. The four timestep settings are
`pdc_nvt_dt_fs`, `pdc_npt_dt_fs`, `pdc_assessment_dt_fs` and `pdc_extension_dt_fs`; the two equilibration timesteps have a 0.5 fs floor but no upper bound, while the assessment and extension keep their 50 fs ceiling; the retired pair
`pdc_equil_dt_fs`/`pdc_production_dt_fs` is still accepted and translated in `_numbers`. The extension's own
timestep reaches only the restarted system (detergents were removed and it re-runs minimisation → equilibration →
ramp → production); the `convert-tpr -extend` continue path keeps the assessment tpr's dt, and the editor says so.

Each stage states its own physics. NVT has `pdc_nvt_nstlist`, `pdc_nvt_ref_t` and `pdc_nvt_tau_t`; NPT adds those
three to its barostat (`pdc_npt_pcoupl`, `pdc_npt_pcoupltype`, `pdc_npt_ref_p`, `pdc_npt_tau_p`,
`pdc_npt_compressibility`); the shared production editor holds `pdc_production_nstlist`, `pdc_production_ref_t`,
`pdc_production_tau_t`, `pdc_production_tau_p`, `pdc_production_ref_p` and `pdc_production_compressibility` for
both legs. `_equilibration_mdps` writes each leg's own values and `_MDP_RUN_SETTINGS` points the production
profile's `None` entries at the `pdc_production_*` names. The run-wide `nstlist`/`ref_t`/`tau_t`/`ref_p`/`tau_p`/
`compressibility` are retired from the form and from `DEFAULTS` but still advertised and translated by
`_with_leg_physics` in `_numbers`, so old payloads and presets fill the production names. The Execution section
carries **Update and constraints** (`mdrun_update`: auto/cpu/gpu), which reaches every stage through
`aa.mdrun_command_flags`; the seed has a **Generate** button drawing `1..YYYYMMDD`. A preset bar at the top of the
**Run and stage settings** fieldset saves and loads every named control in it for the `pdc` run type
(`/api/setting-presets?run_type=pdc`) -- since 2026-11-24 the run configuration and the starting box are groups of
that fieldset, so the number of detergents, the placement mode, the box x/y/z + margin and the two pipeline switches
(`remove_out_of_micelle`, `backmap`) are preset settings too; the run label is the one named control excluded,
because it names the run rather than configuring it. A checkbox is stored as a boolean and restored as a tick. There
is one default the form applies on mount; the store answers the adapter's canonical names, so the panel
translates them back to its own on load.

**Single**, **Seed** and **Replicas** are the three protocol modes. A seed stops after `06_assessment` at
`pdc_seed_ns` (default 10 ns): choosing **Seed run** disables `pdc_assessment_ns` and `pdc_extension_ns` with their
Default buttons and derived step boxes, and `prepare` forces `assessment_ns = seed_ns` and records *CG extension MD*
and *Final assessment* in `skipped_stages`. A seed's suggested name is
`[detergent]_[protein|micelle]_[count]_[libconf|1conf]_seed` (the server's `generated_label` fallback does the same);
a single run keeps the `[time]` token. A completed seed spawns `pdc_replica_count` (5) replicas of `pdc_replica_ns`
(300 ns) through `POST /api/pdc/replicas`; each copies the seed's final `run.gro`, `system.top`, `02_system/cg/`,
detergent itp/JSON and protein/template and runs one `06_replica/Replica production` leg from the `pdc-replica-v1`
profile with its own `gen-seed`/`ld-seed`. Rows carry `protocol_role`, `seed_run_id`, `replica_index`,
`replica_count`, `replica_seed` and `replica_ns`; deleting a seed with replicas is refused and a seed rename carries
the links. A replica's readiness list is `['pdc-structure']`; when the last replica's structure settles,
`AnalysisCoordinator.queue_family_when_settled` queues `pdc-convergence` on the seed, which reports per-replica
traces, the ensemble mean +- SEM and RDF peaks and declares no convergence. The Runs table and the Compare rail fold
a seed's replicas into one entry each.

The **Membrane protein** card also shows the chosen protein's own x × y × z dimensions and the initial box the build
would start from, read by `GET /api/pdc/proteins/<entry>/extent?margin_nm=&initial_z_nm=&initial_x_nm=&initial_y_nm=&chains=`. The route reads
the heavy atoms with the same reader and chain selection the belt estimate uses, and calls `pdc_box`'s own
`initial_box`/`membrane_box` rule (belt reach zero: this is the box before placement and solvent), so the number on
the card is the number the build makes rather than a second estimate. Since 2026-11-24 the run configuration and the
starting box are **groups of the Run and stage settings card** (one fieldset; the **Starting box** group states
`initial_x_nm`, `initial_y_nm` and `initial_z_nm` with `box_margin_nm` below them). A stated x/y/z is the cell's
dimension, and the preview draws and the build writes that number whenever it can hold the protein and belt; a
number below what the protein (or, for a membrane belt, the belt's radial reach) needs is **widened** to the
requirement, through `pdc_box._cell` in `initial_box`/`extended_box`/`membrane_box`, and the reason is recorded in
`box_notes` (the record's; the form no longer prints it, because the queue states the same sentence). **A queue
whose stated box cannot hold the system is refused**
before a job record exists (`Feature.admission` for `pdc`, which asks `pdc_preview`'s own placement question; the
queue panel posts with a longer deadline because a first answer may coarse-grain a protein). New runs, clones and
retries pass the same rule; the build's widening remains only as the safe fallback for a payload that reaches it. A blank field is the derived value exactly and
shows the box the **preview** draws as its placeholder, so the starting box the form states and the box the picture
shows are one number (the extent route's own line remains the protein-footprint measurement). A blank z keeps the
insertion box's reviewed 6.0 nm -- there is no `DEFAULTS` entry for it -- while the written box's z is derived unless
stated. One **Auto** derives the preview and writes the preview's own `basis.box_nm` into all three fields, so the
cell it states is the cell the picture drew (it is no longer the extent route's belt-less footprint, which a belt's
radial reach makes misleading). The labels are `Initial box x/y/z` and `Box margin`, each with `nm` as its subtext and
the blank-field / exact-dimension rule in the info button. A membrane belt's radial reach
(`2 x (radius_max_nm + detergent_length_nm) + 2 x margin`, `pdc_box.membrane_box`'s `belt_radius_nm`) is what a
stated x/y must hold, and `pdc_build` records the growth as `box_widening_nm`; self-assembly samples inside its own
initial box, so a stated x/y is the cell its cloud is drawn in. **Placement margin (nm)** (`placement_margin_nm`,
default 2.0) insets a self-assembly build's sampling region by that much per dimension without changing any cell
value; an inset that leaves no room is refused by name, and the value is recorded beside `box_margin_nm` and
forwarded to the preview, so the dry frame is the region the run will be built in.
Both lines are hidden for an empty micelle, and the panel re-asks when the
protein, its chain ticks, the box margin or any initial box value changes.

The Starting box group also states the **cell shape** (`box_shape`): the historical `rectangular` box (the default,
unchanged) or the validation panel's four single-edge cells -- cube (1.000 d³), the two rhombic dodecahedra
(0.707 d³) and the truncated octahedron (0.770 d³). A shaped cell **ignores the three Initial box lengths**
(the form hides them and their Auto) and derives one minimum image distance `d = max(required x, y, z)` from the
protein or belt and the Box margin; every vector has length d, the same cut-off room with less solvent. The exact
GROMACS vectors are `pdc_box.cell`'s (measured from `editconf` on 2026.3), the build centres on `(a+b+c)/2` and
writes the nine-value .gro box, and the preview carries `box_vectors_nm`/`box_minimum_image_nm`, wraps each molecule
by its fractional cell coordinate and draws the parallelepiped. The shape never changes the run's pressure-coupling
type (that stays the form's own choice), and a run without `box_shape` is rectangular byte for byte.

The pdc New run form's third card is **Detergent shape** (`CHOICE_SPECS['conformation_library']`): one rigid
conformation, a library built from micelle-only runs, or a stored library. A **stored library for the selected
detergent's residue is the default when one exists** (2026-11-23) -- the card selects it and the run's label says
`libconf` -- because the coordinate library is what the workspace already has; a detergent with no stored library
keeps one rigid conformation, and a reader who moves the mode keeps their choice across a detergent change. *Build
from runs* stays explicit: building one reads a trajectory, so it is never a default; a build reads only the
**final 50% of each micelle-only source's trajectory** (`extract.SOURCE_FRACTION`), the settled half, and records
each source's `first_frame`/`fraction` and the selection's `source_window`. The window is part of the library key,
so a build made before this rule is a different key and is not silently reused. *Build from runs* lists `GET /api/pdc/conformations/runs` (completed pdc runs newest first, each with its
verdict and the refusing sentence, never hidden) and carries a size and a seed; *Stored library* lists
`GET /api/pdc/conformations/libraries?residue=` and selects one by key and digest. Each stored row also has a
**Delete** button: the browser confirms, then `DELETE /api/pdc/conformations/libraries/<key>` with
`{confirm: true}` removes that one directory (400 for a key that is not the store's 16-hex form, 404 for one the
store does not hold). A library records `detergent.mapping_sha256`, the byte digest of the mapping candidate it
was built from, so the same digest lets the engine purge it: `dashboard.features.forget_mapping(workspace,
digest)` calls each installed feature's `mapping_deletions` callback, and the pdc one removes every verified
library built from that mapping. Both `DELETE /api/mappings/drafts/<name>` and
`DELETE /api/bonded-parameterizations/<identifier>` call it and report the removed keys under `conformations`.
The submit sends `conformation_library` only for the two library modes; the preview query carries the same object
as URL-encoded JSON (`conformation_library=`), and the System preview card prints the resolved key, size and
source count, never coordinates.

### Complexes (pdc analysis)

The protein-detergent workspace's **Complexes** tab shows the published analyses of one pdc run (its label is `PDC
analysis`). A completed pdc run queues its own `pdc-structure`, `pdc-interaction-energy` and core
`trajectory-overview`; `pdc-convergence` follows on a seed and `pdc-comparison` on a pinned host. `pdc-structure`
(schema 3) reads the run's own raw `prod/run.xtc` at `readers.MAX_FRAMES` (400) evenly strided frames. Protein
contacts count **molecules** -- head-group centre of mass, the edge-most tail bead, minimum image, through
`molecule_contacts` -- while the water rows stay bead-pair counts, and every group entry carries its `unit` so the
page never mixes them. `rdf_pairs` holds only `protein->head` and `protein->tail`, each with `-ref "com of
<protein> pbc"`, and reports the strongest shell (`peak_kind`), its `reference` and labels; a micelle-only run
states "not measured for this run". The head point is one bead, not a centre of mass: `terminal_head_bead` picks the
non-virtual head bead whose Martini type names a polar family (N/P/Q) and which sits farthest from the tail-group
centre of mass in the run's model -- the terminal end of the head group -- and the selection is
`resname <detergent> and name <bead>`; a run whose model names none keeps the head-group centre of mass and says so.
The RDF pair samples the final `min(100 ns, half the leg)` window (recorded
under `sampling.rdf`), `r_max` defaults to 8 nm and is cut to half the shortest box edge, and the figure draws the
raw g(r) faint, a Savitzky–Golay curve over the 0.05 nm bins (`RDF_SMOOTH_NM` 0.25, display only), the smoothed
peaks and the distance between them. Schema 3 also draws the protein SASA figure (Shrake–Rupley, probe 0.191 nm,
1000 points, size-class radii, detergent beads occluding) and a spatial figure of the two most protein-adjacent
detergent heads after a Kabsch fit. `pdc-interaction-energy` reads the leg's stage topology, geometry
(`system.gro`, else a replica's `start.gro`) and MDP in one place, and publishes the receptor–detergent,
receptor–receptor and receptor–water totals. **Recompute structure** is the changed-threshold door: it is disabled
while the form's thresholds equal the newest completed or skipped attempt's payload, and it posts the changed
payload without `refresh=1`; the overview and energy buttons are fallbacks for a missing attempt.

### Compare runs

The fifth protein-detergent tab compares several runs from the records they published. `GET /api/pdc/compare?runs=`
is the one assembler (`web/compare.py`): per run it takes the newest published `pdc-structure` attempt -- the same
record the Complexes tab shows -- and returns the two contact panels, a conditions table (detergent, N_agg, protein,
leg, frames, cutoff, attempt id), the RDF curves, the interaction-energy pairs from the newest
`pdc-interaction-energy`, and the recorded SASA, shape and aggregation summaries; never a per-frame series. A run
measured differently (another cutoff, or a contact unit the others do not use) is hatched and flagged with its
reason in the rail, the conditions row and the bar tooltip; it is not ranked. The page never recomputes anything.
Charts are server-rendered matplotlib PNGs (`web/compare_chart.py` with `web/compare_dynamics.py`; `compare_figures.py`
re-exports them, `POST /api/pdc/compare/figure.png`) with a
**Download PNG** button: contacts, radial distribution, energy vs measured (a typed value per run plus a
least-squares line and R²), shape and surface (Rg, relative shape anisotropy, protein SASA with SEM whiskers), and
distributions. The radial figure is one panel per ensemble, each drawing the receptor→head (solid) and
receptor→tail (dashed) curves together, on one shared frame sized to the maximum over the panels (the tallest
mean ± SD band and the furthest radius, with 5% headroom) rather than to whichever panel the autoscaler saw last; the distributions figure puts every ensemble's Rg/κ² point on one pair of
axes. The summary's **Tail − head peak** is the raw horizontal distance between the two curves' strongest-shell
peaks (protein→tail peak r minus protein→head peak r, in nm) -- the same number a pinned record states as
`tail_minus_head_nm`; a member that lacks either peak is skipped, never drawn as zero. The chart kind and the
selection re-request the image. Nothing is selected on the first paint. The PNG is drawn at `compare_chart.DPI`
(160) with black axis text, and a legend entry, an x tick and a radial panel's title name the detergent only -- a
run's own name overlaps its neighbour under a bar -- with same-detergent ensembles told apart by line style, marker
or hatch. The conditions table below the figures keeps five of its rows in view and scrolls the rest under a sticky
header.

Runs sharing a `seed_run_id` are one ensemble: `groups` folds them, the summary and peak tables and the figures
use the mean ± SD of the selected members (sample SD; n=1 is a dash), only the ensemble is drawn, and colours come
from `palettes.DETERGENT_COLOURS` -- one colour per detergent -- with same-detergent ensembles told apart by
line/marker/hatch. The rail folds a seed's completed replicas into one entry (ticking selects all, a partial
selection reads indeterminate, a seed checkpoint stays its own); the **Runs** filter offers All runs, Single runs
and Seeded runs, and the first paint selects nothing (the rail's checkboxes are the only selection). The page draws
one item per ensemble, so the route's readability bound is ensembles: `compare.MAX_ENSEMBLES` 12 and
`compare.MAX_SELECTION_RUNS` 60 member runs (three seed families of five are three ensembles and fifteen records --
the old 12-run cap refused them). The rail disables a tick that would exceed either bound and says which, so a tick
never starts a comparison the route refuses; the pinned `pdc-comparison` keeps its own 12-run cap (`MAX_RUNS`). **Pin this comparison** posts
`{runs, palette, chart, colours, annotations}` to `POST /api/jobs/<host>/pdc-comparison`; the pin is an ordinary
`pdc-comparison` analysis on the host run (the first selected), whose producer stages the pinned attempts as outside
sources and writes the inputs verbatim plus each row's contact gap, RDF peak distance and the energy fit. **Pinned
comparisons** lists the host's records and **Restore** re-applies one. Ceilings: a selected seed row is its own
group of one, the peak table has no member column, and a pinned record keeps the numbers it pinned even when a
newer attempt is published.

### Osmotic Series
A sugar concentration series is **one run owning N concentrations** (`settings.molalities`), gated to sugars and built by `execution/adapters/osmotic.py`; the old one-concentration `osmotic_molality` shape is removed rather than deprecated. **A solute model must be parameterized.** The catalogue offers four complete kinds: the published Martini 3 sugar reference (for the molecules in `reference.PUBLISHED_FOR`), the prepared files (`workspace/dashboard/osmotic/<sugar>/`, their own `solute.itp` header saying M3 reference or a complete Fast-Forward fit), an imported CG model (its record folder is the solute root; `solute_beads`, Martini size classes, mass-zero sites excluded), and a saved mapping with a **current parameterization revision and stored coordinates**. The published reference is generated per run from the published topology and a mapped-AA solute file into `inputs/solute/` (the condition builder then places the copies with polyply from that topology), with no prepared files or saved mapping required; prepared files and imported models are read where they live; a saved mapping is generated from the revision topology and `mapped.gro` after the same `gmx grompp` preprocessing check imported models pass. When prepared files are already a verified M3 reference, that model is offered once and the duplicate generated reference is omitted. A raw saved mapping is listed as seen but never offered as the simulated solute, and the route refuses it. The job's settings carry `solute_model_kind`, the prepared manifest records the model block (mapping name/revision for a mapping; entry/source/digest for a reference), and a failed check is refused at the catalogue, the door and prepare. The worker repeats that readiness check with the same loaded mapping snapshot: the coordinator passes the snapshot as both `mapping_snapshot` and `mapping_candidate`, so a parameterized series admitted at creation is not refused at worker start with "no saved mapping was selected". Each concentration gets its own directory (`condition_directory`) and its own checkpoint, resumed with `gmx mdrun -cpi` up to `osmotic_attempts_max` attempts; a failed condition is recorded as a gap and the series always carries on (the stop choice was retired). The run type defaults `gpu_sharing` to `'queue'`, so a series submitted while any selected GPU is busy is held by the coordinator's queue rather than refused; an explicit `'share'` is still accepted. The panel reads `GET /api/osmotic/catalogue`, queues the series with `POST /api/osmotic/series`, reads the focused series from `GET /api/osmotic/series` (one row per **run**, achieved molality and the measured reference at that x), and draws the comparison with `POST /api/osmotic/figure.png` (matplotlib small multiples in a 3x3 grid at most, with optional overall width/height in inches; no trajectory is read). The legacy `GET /api/osmotic/conditions` collapses across runs and remains only for the older single-series reader. The dividing area and the water/solute counts are recorded at build time so the analysis divides by the number the build agreed to. The runner publishes each completed condition's own `osmotic-pressure.json` beside its outputs with `osmotic_pressure.publish` (a resume backfills a missing report for a `complete` condition; the pure-solvent control has none by construction), which is the simulated value the panel reads. Beside each condition, `GET /api/osmotic/conditions` attaches the measured reference from `references/carbohydrate_osmotic_pressure_308K-v2.csv` for the condition's own sugar (the run manifest's `molecule_id`): exact measured rows, linear interpolation between neighbouring rows, and above the highest measured row a linear extrapolation from the last measured interval, flagged `extrapolated` (the panel marks it `*`); nothing below the lowest measured row, and no uncertainty because the dataset has none. The panel labels the columns `simulated` and `measured` and cites the CSV path.

The initial configuration is built with **polyply** in two passes: solute alone in a box whose z is the slab height, then the centred solute fixed while water fills the full `5.04156 x 5.04156 x 10.08312` nm box. After the solvent pass, atomistic water beads within 0.15 nm of any solute atom are moved to random positions that clear that safety floor (`osmotic_initial.repair_water_contacts`, recorded as `water_contacts`); Polyply's residue-level overlap filter can otherwise accept a water inside a sugar bead. The water count and topology order stay the same, and the solute positions are untouched. A condition re-entered with no equilibration or production checkpoint repairs its existing placement the same way before minimization. The reference bead is inserted between solute and water. The flat-bottom walls are **selectable with `restraint_target`**: `com` (the default) uses the native GROMACS pull code, two one-sided flat-bottom coordinates per solute molecule against the restrained reference bead (`direction`, `vec = 0 0 1`, `k = 1000`); `bead` uses native flat-bottom position restraints (`funct 2`, `g 5`, `z` layer, `r = 2.52078`, `k = 1000`) on every physical solute bead (virtual sites excluded) in a run-local `solute_restraint.itp`, never the prepared store file. Both use `refcoord-scaling = all` so the wall reference follows the z barostat; the stage generates high-precision `.g96` reference files because a `.gro` would round 5.04156 nm to 5.042 nm. Legacy records without `restraint.target` keep the PLUMED `CUSTOM` difference walls. Condition records carry `restraint.target` and `restraint.mechanism`. **Molality is the confinement slab's**, because the walls enclose the middle half of the box in z (`osmotic_box.slab_volume_nm3`): `plan_condition` solves the solute count against the slab's water and adds the pure solvent outside the slab as water, so the pressure the walls measure is compared at the requested concentration (counting the whole box's water halved the solute count and doubled every simulated pressure). The trajectory analysis branches by the recorded target and validates that mechanism against the condition record: `com` reads the pull groups from `index.ndx` and the coordinates from `md.mdp`, uses each molecule's true-mass COM (masses from `solute.itp` or `md.tpr`) minus the actual reference bead z, and uses the pull's own `k = 1000`; `bead` reads the restrained physical atoms from `solute_restraint.itp` and `index.ndx`, sums each atom's force from its z minus the moving box centre (`box_z / 2`), and needs no masses; legacy PLUMED reads `plumed.dat` with `KAPPA = 500`. It quotes the **block standard error** of the per-frame pressure series (`pressure_error_bar`). Production duration defaults to 500 ns but remains editable; a shorter run is recorded with its actual duration. `settings.mdrun_gpus` is an ordered pool of CUDA ordinals; the scheduler claims every device, and the runner keeps one condition on each selected GPU, starting the next pending condition on whichever GPU finishes first (round-robin, CPU-safe concurrency). Production `.log` and `.edr` record every 10000 steps (`RECORDING_INTERVAL_STEPS`); legacy PLUMED runs write their `PRINT` diagnostic every 50000 (`DEFAULT_BIAS_PRINT_STRIDE`); a subset production XTC and one-copy trajectory were validated on a short pilot but are not enabled, and the 10 ps frame interval stays until a full condition is compared at several strides.

### Thermodynamic Integration
The validation workspace's **Thermodynamic Integration** tab (rail label **Thermo. Int.**; internal panel id and URL
`water-octanol`, run type `transfer`) takes any saved parameterization revision it can build -- a neutral model with a
topology and a stored starting frame -- and samples **one solvent per run**, water or octanol (Martini 3 `W` and
`OCO`), chosen by `transfer_solvent`. The run publishes that solvent's solvation free energy (`F_solv = -W_decouple`)
in a schema-2 report; `GET /api/transfer/logp` pairs compatible completed runs into a transfer free energy and log P,
and the panel's partition-coefficient card renders the table. Every buildable revision is
offered: the current revision when it is buildable, otherwise the newest buildable one, so a newly saved initial
revision without frames does not hide an older revision's stored start. The molecule shown is its resolved molecule id
when the workspace knows it, otherwise the parameterization's own name. The job stores the model block it consumes, so
the worker's readiness and `prepare` read the same record the panel launched.

**Molecule class.** A **Molecule class** select offers **Own Parameterizations** (the saved revisions above) plus
the three published Martini 3 reference sets: **M3 Sugars** (`references/martini_v3.0.0_sugars_v2.itp`), **M3 Lipids**
(`references/M3-Lipid-Parameters/ITPs`, the lipidome) and **M3 Small Molecules**
(`references/M3-Small-Molecules/models/martini_v3.0.0_small_molecules_v1.itp`, the published Alessandri et al.
collection), and **Imported CG models** (the workspace's stored ITP + GRO imports). For a reference or imported class
the Parameterization list is every moleculetype of that set (for an imported class, every stored model), one
read-only parameterization each, and Revision is disabled. An imported model is described from its own topology and
stored coordinates; the existing neutral-solute rule refuses a charged model, and its parameterization block records
`kind: "imported"`, the imported id, name, molecule and file digests. A charged entry (any nonzero `[ atoms ]` charge, even net zero such
as DOPC) stays listed but disabled with the reason, and the launch route refuses it; `transfer_references` parses the
vendored upstream under the project root (the same tree `mappings/references.py` reads). Lipid ITP rows name
`b_*`/`a_*` tokens defined by `#define` in the lipidome's `martini_v3.0.0_ffbonded_v2.itp`; the copied topology has
those expanded to numeric columns and keeps its `#ifdef FLEXIBLE` branches, so the run's `system.top` still includes
only the published Martini force field and its own solute. The reference has no 3D coordinates: `transfer_conformer`
builds a deterministic starting frame from the active constraints, bonds and angles (projected to their stated
lengths, angles nudged, nonbonded beads repelled, final residual below 1e-5 nm), places virtual sites from their
parents, and the run's minimisation/equilibration relaxes it. The frame is written to `inputs/solute.gro`; the
prepared manifest/plan record the class, entry, source path and source sha256, and the anchor skips virtual-site
atoms (`transfer_box.virtual_atoms`). The `transfer` run type owns the run's one box and every lambda window in one stage (`Transfer windows`,
`01_simulate/run.sh`): the windows, not the stage, carry the checkpoints, so a window is equilibrated and sampled at
its own state and the driver retries a window three times and resumes from its own checkpoint. The default lambda
list is 19 nonequally spaced windows from 0 to 1 (`transfer_mdp.LAMBDA_WINDOWS`, the panel's editable list, recorded
with the run and validated by the analysis); the per-window defaults are 0.5 ns equilibration at 10 fs and 20 ns
production at 20 fs at 300 K, and the box edge is `transfer_box_nm`. Settings are `transfer_temperature_k`,
`transfer_production_ps`, `transfer_equilibration_ps`, `transfer_box_nm`, `transfer_solvent`, `transfer_lambdas`, the
soft-core controls `sc_alpha` (default 0.5, 0.001-2.0), `sc_power` (default 1; only 1 or 2) and `sc_r_power`
(default 6; only 6 or 48), the window MDP options `nstlog`, `nstenergy`, `nstlist`, `nstcomm`, `rlist`, `rcoulomb`
and `rvdw`, and the `mdrun_*` execution names (`mdrun_ntomp`, `mdrun_ranks`, `mdrun_gpu`, `mdrun_gpus`, `mdrun_cpt`,
`mdrun_stepout`, `mdrun_nb`, `mdrun_update`). `transfer_box.SOLVENT_DEFINITIONS` is the solvent catalogue: Water is
placed by Insane and Octanol by `gmx insert-molecules`; `insane` is recorded and required only for water, and an
octanol run never reads the octanol model's files until it builds its box.
The log/energy intervals default to min(window steps, 1000) and are capped at the window's own steps; the prepared
`inputs/windows/<solvent>/wNN/{eq,prod}.mdp` are what the stage copies into each window directory (it does not
re-write them from the plan), so those settings reach the minimization and the dynamics MDPs that actually run. The
shared `nonbonded.check` refuses a neighbour list inside the cut-offs or unequal Coulomb and van der Waals cut-offs;
the mdrun settings go through `aa.mdrun_command_flags`, with the minimisation on `MDRUN_FLAGS_AUTO` (auto schemes)
and the window legs on `MDRUN_FLAGS`. **A transfer run can select several GPUs**: `mdrun_gpus` is the ordered pool
(`mdrun_gpu` is its first device), the panel's device checkboxes default to every reported device, and launch is
refused when a host with devices has none selected. The executor claims every named device as one run and writes
`mdrun-hardware.json` for a multi-GPU stage; `transfer_simulation.sh` minimises the run's one solvent and then
keeps one pending window on each selected GPU slot, giving a GPU the next pending window as soon as its current one
ends (round-robin), each with that device's flags and its own checkpoint and failure snapshot. A single device keeps
the one-window-at-a-time path, and a failed window stops new launches after its in-flight siblings finish. The stage's progress reader returns one `parts` row per window (plus the run's one
minimisation) for multi-GPU runs, because the stage log interleaves their output; single-GPU runs keep the
solvent/window/lambda leg sequence. The panel reads `GET /api/transfer/catalogue` (including the reported devices)
and queues with `POST /api/transfer/runs`; the `transfer-free-energy` kind publishes the report.

**Partition coefficient table.** `GET /api/transfer/logp` pairs completed `transfer` runs whose
`transfer-free-energy` analysis published a schema-2 single-solvent report. Two runs pair only when they name the
same molecule and the same solute model (kind, model id, revision, class/import, residue and topology SHA-256), the
same temperature, the same lambda list, soft-core values and reaction-field cut-offs, and the same
equilibration/production MDP profile versions; box edge and window durations are shown on each side but are not
gates. The pair is ordered (`solvent_from -> solvent_to`, default water -> octanol):
`dG = F_solv(to) - F_solv(from)` and `logP = -dG / (2.303 R T)`, with `hypot` uncertainty from the two BAR values;
reversing the pair negates both. The response lists every compatible pairing (both run ids, a `latest` flag per
compatible group; `latest_only=1` keeps the newest), with `molecule`, `solvent_from` and `solvent_to` filters; equal
or unknown solvents are a 400 and an unknown molecule answers empty rows with the option list intact. The panel's
partition-coefficient card reads this route; the per-run result cell shows the run's own solvation free energy, not a
transfer number.

**Solute anchor.** A decoupled solute diffuses freely, and GROMACS' reaction-field free-energy kernel refuses an
excluded intramolecular pair that crosses a periodic boundary. `prepare` adds a flat-bottom sphere position restraint
to the run's copy of the solute topology on the bead nearest the centroid (`transfer_box.ANCHOR_RADIUS_NM` 0.5,
`ANCHOR_FORCE_KJ_MOL_NM2` 1000); the plan records `solute_anchor` and the prepared ITP digest. The box must leave
`ANCHOR_MARGIN_NM` beyond the anchored molecule's furthest possible excursion, or `centered_solute` refuses. The same
restraint is in every window of a run, and both runs of a pair use the same anchor protocol, so it cancels from the
water-to-octanol difference; the stage
passes the box's own frame to every `grompp` with `-r`, and both dynamic MDPs set `refcoord-scaling=all` so the
restraint does not distort pressure coupling. Water is solvated by Insane with `-center`: without that flag Insane
adds an input z centroid that is already `L/2` to the box half height and writes the centred solute at z = L, on the
periodic boundary (the octanol path already kept it centred). This placement, not the molecule's diffusion, was the
root cause of the earlier `water/w18` failure.

Measured facts: `couple-intramol` must be `yes` with reaction-field (with `no`, GROMACS replaces every intramolecular
pair by an exclusion and the kernel refuses one once it is beyond the Coulomb cut-off; a centred, anchored molecule
still failed at about 10 ps in a short test, while the same setup with `yes` completed 500 ps). The alchemical
reference's `couple-intramol = no` is a single bead under cutoff electrostatics and does not carry over to our
multi-bead reaction-field system; `yes` also means the run's `solvation_kj_mol` is relative to a solute with its
internal non-bonded interactions off, so only the water-to-octanol difference is the physical transfer quantity.
The dynamic legs use stochastic dynamics (`integrator=sd`, `tcoupl=no`, `tau-t=1.0`), not velocity-rescale `md`:
with `md`, the nearly decoupled ghost solute in the high-lambda windows (17-18) eventually became unstable and GROMACS
stopped on `Too many LINCS warnings`; `sd`—the alchemical reference's integrator and GROMACS' recommendation for the
decoupled state—completed an 8 ns lambda=1 test with the same anchor. Other measured facts: the dhdl file is
`prod.xvg`, and a 6 nm octanol box ran at 2,477 ns/day. A timed live run exists (Maltose, initial revision 1).

### Retired panels
The Bead assignment, Bond interactions and Combinations tabs were retired on 2026-12-15, and Manual Param. followed
on 2026-12-18; their URLs are 404. The mapping store and its routes remain for New run, Auto Param. and Database, and
the parameterization store, fit routes and New run's entry into them underpin Auto Param., Optimisation and Database.
The old dual-pane UI, old term-edit table, preview panes and the panel-only server reads (`/api/bonded-surfaces` and
published-lipid display) were removed with them; saved parameterization revisions and composition records stay
readable.

Mapping checks still guard every save through `POST /api/mappings/validate`: heavy-atom
coverage, duplicate assignments, unknown atoms, hydrogens, empty groups, disconnected groups, nominal bead sizes
(R=4, S=3, T=2), and the ±1 per 10 heavy-atom mismatch guideline. Branching/shape exceptions need scientific
justification. These checks do not validate bead chemistry, symmetry, bonded parameters, or physical behaviour. The
original DDM candidates have structural findings; the connected smoke draft fixes coverage and connectivity but is
still not a production model.

### Auto Param.
**Auto Param.** (`parameterization`, the former Parameterization panel) writes the `initial` revision from builder v0.1 and refines it; hand edits live in Optimisation. Its term table is read-only, and an initial revision is edited in Optimisation only as a new revision. Each initial revision also stores its starting frame (`mapped.gro`): the mapping's bead centres (virtual sites from their parents) centred in a cubic box with a 1.5 nm margin, hashed in the revision's `coordinates` block like a fit's stored frame. Existing initial revisions written before that change are not rewritten; generating initial again appends a new revision with the frame. The initial builder reads no AA trajectory, so a CG run of its terms has no reference to map or score against. Auto Param.'s **Attach AA reference (no fit)** action (`POST /api/bonded-parameterizations/reference`) fills that gap without changing a term: a background job (`fitting.start_reference`/`execute_reference`, in the same job store as a fit) maps the chosen eligible AA run with `sugar_mapping` and runs `ff_inter -dists -dist-matrix` over the base revision's topology through `fit_topology.sh`, then `parameterization.save_reference` appends a revision carrying the original topology and term provenance plus the AA reference block, `reference_measurement` command record, stored `mapped.gro`/`mapped.xtc` and the `*_distr.dat` histograms. It refuses a fitted engine (whose terms belong to another reference) and allows re-measuring an already measured revision; the new revision keeps the base revision's engine (`initial`, or `manual` for an old record), becomes current, and the ordinary CG run path consumes it with its assessment scored. A CG run can then compare those unchanged automatic terms with the chosen AA run; fitting is not involved. Both the measurement and the consuming CG run annotate the model's topology (`parameterization.annotated_topology`): Fast-Forward groups interactions by trailing comments and otherwise measures only the pairwise distances, and `ff_assess` reports an empty interaction set (`nan`) unless the seeded rows carry the labels the reference histograms were named by. `cg.prepare` stages an annotated copy of the chosen revision's topology as the assessment seed (`$INITIAL_ITP`) while `$FINAL_ITP` stays the model's exact topology; comments already present (a fit's selection labels) are left alone. The measurement job also refuses a topology that declares bonded rows when `ff_inter` wrote no interaction histograms. The panel's refine UI and fit path: step-1 Fit boxes put the selected bonds, angles and dihedrals (plus constraints when the engine is Fast-Forward; BARTENDER keeps constraints fixed); the term tables show each bead by its mapping name with type (for example `S1A (SP1r)`) and a published badge hovers its reference `path:line` into step 2's payload as `base_revision` + `selection` to `POST /api/bonded-parameterizations`, and the starting variant stays. That path stages the base revision's topology as the seed and skips the mapping ring-target pass (`FIT_BASE_REVISION`), so hand-edited constraint lengths are kept. Fast-Forward fits only the selected rows, which `models/bonded/selection.py` marks with unique comments, and its circular refinement only rewrites comment-marked dihedrals (`FIT_SELECTION_ONLY`); a refitted pair keeps only its fitted bond/constraint row(s), dropping any un-commented old bond or constraint for the same beads, and an angle does the same for its bead triple (`bonded.refine`); BARTENDER has no selection flag, so the wrapper hands it only the filtered topology and merges its fitted rows term-by-term over the base, keeping every unticked row and constraint. Independently of the mapping's torsion model, a **pure sugar oligomer** (every massive bead belongs to a ring) has its fitted ring-to-ring dihedral rewritten as one proper periodic term (`funct 1`, multiplicity 1, the published disaccharides' form), fitted from its AA samples by the one-term periodic fit; a mapping override or an unticked row leaves it alone, and detergents with a sugar head (DDM, OM and the other maltosides) keep the mapping's own torsion model. The old payload without `base_revision`/`selection` keeps its prior whole-topology fit. Starting and refined variants stay on the record; Make current still chooses what a run consumes. The panel carries no delete controls: every deletion is in the Database tab. The retired Bead assignment, Bond interactions and Manual Param. tabs are gone; saved mappings and their routes remain for New run, Auto Param. and Database.

### Optimisation
The validation tab **Optimisation** (`optimisation`) shows one saved parameterization's rounds. `GET /api/parameterization/optimisation/<identifier>` groups the revision-kind CG runs that consumed a revision and reads the already-published `mapping-consistency`, `ff-interactions` and `dihedral-fit` records for each run, plus the run's `stages/6_SASA/AA/SASA-AA.xvg` and `CG/SASA-CG.xvg` sample columns as two box summaries (minimum, quartiles, median, maximum and frame count); it measures no trajectory. For the selected run the panel lists the revision's constraints, bonds, angles and dihedrals with the two distributions' centre, width ratio, overlap, Wasserstein and Hellinger values, a selected-term chart and descriptive chips. The panel shows one logical row per bead pair: a fitted bond Fast-Forward wrote above the constraints threshold appears in its active rigid-constraint form, with the dormant `#ifdef FLEXIBLE` spring kept as context (and as the K source for switching back to Spring); a constraint is editable but has no sampled comparison. For bonds and angles the centre and width are the mapping comparison's measured mean and standard deviation. For a dihedral the centre is the circular mean of the published histogram, the width is the mean peak width at half height, and its peaks are read from that histogram; the arithmetic mean is never used across the +-180 branch cut. The chips (`centre shifted`, `wider`/`narrower`, `peaks shifted`/`peak count differs`) are descriptive, not pass/fail marks; they never tick a term or stop the loop. A `dihedral-fit` candidate, when published, is shown read-only.

The panel starts only what the person clicks: the next fit posts the existing `POST /api/bonded-parameterizations` with the tested revision's `base_revision`, ticked `selection`, its pinned AA reference and its recorded options; a verification run is queued for any revision that records an AA reference. The **Verification run settings** card pre-fills the CG equilibration and production durations and timesteps, temperature, trajectory output interval, CG seed, mdrun threads per rank, ranks, checkpoint interval and GPU device from the revision's own latest run (a re-run), else the nearest ancestor's completed run (else any run), else another run of the same model, merged over the CG run type's defaults (`GET /api/defaults?run_type=cg`; the GPU select reads `GET /api/run/devices` and is hidden on a host with no device). Each unit sits inside its input's border box (the `unit-field` wrapper carries the border; the input has none). Its preset bar reads and writes the CG preset store through `GET`/`POST /api/setting-presets` and `DELETE /api/setting-presets/<id>` (`run_type=cg`, `kind=revision`; the presets are shared with CG New run): **Save** posts the full effective CG settings (the copied run or an active preset, overlaid with the card's fields; `gpu_sharing` is not a preset setting), **Load** fills the card's fields from the chosen preset and queues with the preset's full settings, and **Delete** removes it; a loaded preset names itself in the run's `settings_preset` provenance and an empty choice returns to the copied run/defaults. A clone posts the edited values merged over the copied run's full recorded settings (an unedited key keeps its copied value); a model with no run at all posts the first run to `POST /` with the shown default settings. The run detail carries each verification run's recorded `settings`. The run uses the revision's stored coordinates when it has them and otherwise re-maps the AA reference, so rounds differ by their terms rather than their protocol. **Save new revision** sends every changed parameter row, form switch, keep-form pin and added bond/dihedral to `POST /api/bonded-parameterizations/<name>/terms` (`mode=new`, the record's current revision and the selected revision's `revision_sha256`), for fitted and initial revisions alike; the new revision becomes current and keeps the AA reference, stored coordinates and distributions, so no fit engine or AA reference is needed for a hand edit and no simulation starts. A form switch removes every old row for the pair in both preprocessor branches and writes one explicit top-level row in the target section (`models/bonded/topology_edit.py`); a `pin` is stored as the revision's `form_pins`, and `term_conversions`/`pin_edits` keep its history. A fit started while form, pin or added-term changes are pending is refused by the panel until the revision is saved. A new pair or dihedral uses the local CG preview beside the composer (`bonded-plot` with a 2/4-bead pick limit, numbered picks, virtual sites non-pickable and a proposed-term overlay); the read-only `GET /api/parameterization/optimisation/<identifier>/starting-guess?revision=&kind=&beads=` returns the labelled AA-width bond guess or the one-term AA dihedral guess from the revision's stored mapped trajectory, and returns `available: false` with a reason when no mapped frames exist. A pinned pair selected in a fit is normalized back to its pinned form by `fitting` before the checks and save, and the pin travels into the new revision. Old manual records remain readable but nothing creates one. When the panel sees a completed verification run with no `mapping-consistency` record yet, it posts that CPU analysis once; no fit, simulation or parameter change starts automatically. No stopping rule or composite verdict is computed. The model detail (`/api/parameterization/model/<file>`) also carries each revision's `options`, `has_coordinates`, `revision_sha256`, `form_pins`, `term_conversions` and edit-gate fields for this panel.

### Database
The validation tab **Database** (`database`) lists every saved mapping, its parameterization and every revision, grouped by molecule, and is the one place deletion lives. `GET /api/parameterization/database` returns every molecule in the catalogue (including one with no mappings), each saved mapping (an unreadable file is shown with its error so its file can still be deleted; a built-in, unsaved mapping carries `saved: false`), every stored parameterization record with light revision rows (number, source label, created time, current flag), and each molecule's `cg_models` (imported CG models: identity, source, model facts and preprocessing status; a model whose molecule is no longer in the catalogue is listed in a `missing` group). Records whose name no saved mapping uses are listed under "Unattached parameterizations" rather than hidden. Each record carries `busy`, true while a fit for it is queued or running; the page disables all three delete controls for that record with the reason, and both parameterization delete routes also refuse with `409` while such a fit exists. Each molecule card has an **Import CG files** button opening the import dialog (`name`, optional `source`, topology `.itp` or `.top`, coordinates `.gro`); the page reads the files as text and posts them to `/api/cg-imports`, then reloads and reports the preprocessing result. A failed or unavailable check is listed with its reason and cannot start a run. **Delete CG model** confirms and calls `DELETE /api/cg-imports/<id>` with `{confirm: true}`; a queued or running run that consumes the model refuses it with `409`.

- **Delete mapping** calls `DELETE /api/mappings/drafts/<file>` and removes the mapping and any parameterization stored under its name, unless another mapping holds the same parameterization.
- **Delete parameterization** calls `DELETE /api/bonded-parameterizations/<slug>` with `{confirm: true, revision: <current>}`; it removes the revisions, fit jobs, work/frames and recorded histograms, and leaves the saved mapping. The route refuses with `409` when the named current revision has moved on since the page read it.
- **Delete revision** calls `DELETE /api/bonded-parameterizations/<slug>/revisions/<n>` with `{confirm: true, expected_current: <current>}`; it refuses with `409` when `expected_current` no longer matches and `404` for an unknown record or revision. It removes that revision, its `records/<slug>.revisions/<n>` directory and the completed fit job stamped with that name and revision. Deleting the current revision makes the highest remaining revision current; deleting the last revision removes the whole parameterization record, its jobs and work (and purges the saved mapping's feature libraries, as Delete parameterization does). The mapping stays.
- Revision numbers are never reused. `parameterization._append_revision` numbers the next revision above the stored `revision_high_water` mark (also kept by `make_current`), so deleting the highest revision or making an earlier one current leaves a permanent gap. `delete_revision` lives in `models/bonded/parameterization_store.py` and is re-exported by
`models/bonded/parameterization.py`; the old strip's entries stay readable.

Auto Param. and Optimisation have no delete button; the `DELETE` routes and stores remain the API the Database page calls.

### Whole trajectory (pdc)

A pdc leg keeps exactly one trajectory: mdrun's `prod/run.xtc`. The stage scripts no longer write a converted
`prod/whole.xtc` (2026-12-02); the analyses sample `run.xtc` at the frames they need, the trajectory overview stages
it at sample size, the Run view's series gathers it in process, and the `/trajectory` route serves its URL. The Run
view's pdc extension still mounts a **Whole trajectory** card under the Trajectory block (the engine gives it an
empty `nodes.extension` slot per monitor): it states the raw file's size, frames and cadence and the size of an
existing converted file, estimates a rebuild, and rebuilds one on demand with `-dt` (**Frame step**, default 100 ps)
and `-ndec` (**Decimals**, default 2), for a reader who wants a smaller whole-molecule copy. The raw file is never
written; the conversion lands in a temporary `*.xtc` and is `os.replace`d, so a failure leaves the previous file
byte-identical, and the sidecar `prod/whole.xtc.json` plus `analyses/whole-trajectory/state.json` record the
options, sizes, frames and GROMACS version. Routes: `GET`/`POST /api/pdc/<job_id>/whole-trajectory`; one rebuild per
run at a time; a process restart reports a lost run as interrupted. Nothing reads the derived file, so deleting it
changes no analysis. Measured on `6c36b3c610f3`: 1.60 GB / 45,001 frames at 20 ps -> 0.24 GB / 9,001 frames at
100 ps, with the overview's aggregate unchanged (92) and Rg/RMSD within 0.3%.

### Run controls and persistence
Delete is available only for completed, failed, or cancelled runs. The server checks that no current worker owns the run, removes its run directory and console log, then atomically removes its job record. If file cleanup fails, the record remains available for retry. Deletion is irreversible and confirmed in the browser. A terminal run whose detached stage subprocess still holds its worker lease is not refused: the delete is stored on the row as `pending_delete` (the row shows `delete queued`), automatic resume skips it, and `Coordinator.apply_pending_deletes` (called from `reclaim_external_workers` and `ensure_service`) removes its directory, log and record once the lease is released. A retained replica or reference consumer still refuses the delete immediately, and a failed deferred cleanup is recorded on the marker.

Cancellation sets "Cancelling…" until the worker confirms process termination. The worker terminates only subprocess groups it created, escalating to kill when necessary. Saved PIDs from older sessions are never signalled. Runs whose workers are not owned by the current server cannot be controlled by it. The Runs row and the Run view's actions block both offer **Cancel** whenever the server's `can_cancel` allows it: a queued run and a running run the current worker owns (or a held GPU queue entry).

On the Runs row, **Continue** picks between the two: it sends Resume's checkpoint body when the run's `can_continue` is true, and otherwise restarts from the last `resume_stages` entry (the stage that stopped). It is shown disabled while the run is running or finished, and when it has no stage to continue from.

Two controls resume an existing run ID, and they are not the same work. **Resume** (the toolbar button beside Delete) is offered only for a `failed` or `cancelled` run whose stopped stage left its own mdrun checkpoint: it keeps that stage directory, hands the stage `MDRUN_CONTINUE=<checkpoint>` and the script runs `mdrun -cpi <checkpoint> -append` (no `grompp`) against the existing `.tpr`, so the trajectory, log and energy file grow. A resumed stage still runs the post-processing that turns its trajectory into the stage's required outputs: the CG, sugar CG and AA reference scripts write their `prod/` files after the continued mdrun just as they do after a fresh one. The rule is the stage's **last** mdrun: a stage that died before that mdrun started has no such checkpoint, so Resume is hidden and the button is not offered. **Restart from stage** is the older in-place resume: the selected and downstream stage directories must exist and must not be symlinks, they are archived, and their current launchers, inputs and outputs are executed as found. Both run the same lease, dependency and resource checks; Retry and Clone create new run IDs after readiness checks; original logs and simulation outputs stay intact. In-place resume records its prior manifest and job metadata in `resume_history/` without replacing current stage directories. Job updates use SQLite transactions; immutable model and review records use atomic JSON replacement. Stage failures and cancellations are recorded in manifests.
**A failed run that the Resume button would offer is continued automatically, up to three times.** After a failed
attempt (and after recovery marks a run failed because the dashboard restarted mid-attempt), `Coordinator._auto_resume`
checks `workflow.continue_plan`: if the stopped stage has a checkpoint on disk it continues in place exactly as Resume
does, increments the row's `auto_resume_count`, and queues the attempt through the same `_queue_in_place` path (so it
always queues exclusively for its GPU). A cancelled run, a run with no checkpoint, and a fourth failure are left for a
person. A self-resuming stage (the osmotic and transfer drivers) is continued only when its stage directory exists:
`continue_plan` no longer retries a stage that never prepared, so the run stays failed with its original error rather
than reporting a missing `stages/` directory, and the Run view hides **Restart from stage** when `stages/` is absent;
retry such a run as a new run. An attempt that cannot start gives its allowance back; the run's manifest history
records each continue.
**A detached stage subprocess survives a dashboard restart** because the worker passes its run lease to the
child process; the lease keeps the run's files owned and the GPU counted. `reconcile` leaves such a row active
instead of failing it, and `Coordinator.reclaim_external_workers` (checked from `ensure_service` every few
seconds) finishes recovery once the lease is released, auto-resuming the row as above. A row an earlier recovery
already left failed with the restart error is offered the same automatic continuation while its allowance remains.

Each cycle of a dynamics leg writes `<deffnm>.cpt` (and backs the previous save up as `<deffnm>_prev.cpt`); minimisation writes none. `mdrun_cpt` (minutes, `SETTING_SPECS`, default **10**) sets the cadence and is emitted as `-cpt` by the one flag builder, `aa.mdrun_command_flags`; every run records it (the AA, pdc and osmotic defaults), so the cadence is the run's own number and the forms prefill 10. Ten minutes is the project's choice: a leg that dies loses at most that much sampling to a Restart.

`mdrun_stepout` is the same builder's `-stepout`: the step interval at which mdrun writes its progress line ("step N, remaining wall clock time: … s") to the log — the line the dashboard's ETA is read from. It is a whole number of steps, 1–1,000,000, default **100**, which is GROMACS' own default and the cadence every earlier run logged; the AA, CG (revision, reference and composition), pdc and sugar tables carry it, so a prepared run records it and its mdrun states the flag. A bare settings dict handed straight to `aa.mdrun_command_flags` still emits no `-stepout`, and the minimisation receives it too although GROMACS prints no wall-clock line there. The MDP `nstlog` is a different, per-leg cadence for the log record itself.

JSON and log endpoints are under /api/jobs, /api/readiness, /api/mappings, /api/bonded-parameterizations, /api/compositions, /api/cg-models, /api/osmotic and /api/pdc. Mapping edits are stored in the configured workspace's mapping_drafts/ directory; original candidates stay under the canonical molecule source.

### Mapping diagrams
Auto Param.'s mapped shape and Optimisation's 3D view draw the assignment in three dimensions with the vendored NGL
viewer: the heavy atoms as ball-and-stick, and every bead as a translucent sphere at the centre of the atoms it maps,
sized by its R/S/T class. Spheres are served as a file of one atom per bead and drawn as one representation per size
class, because a representation carries a single radius scale. `POST /api/mappings/overlay3d` serves both files; the
unit conversion (a mapping context holds nanometres, a PDB file angstroms), the centres and the radii live in
`models/mappings/overlay3d.py` with unit tests, and the browser behavior is covered by
`packages/validation/tests/browser/test_parameterization_panel_browser.py` and
`packages/validation/tests/browser/test_parameterization_manual_browser.py`. The SVG depiction from
`models/mappings/depiction.build_scene` is still returned by `GET /api/mappings/context` for API callers.
`mappings.export_files` produces the review artifacts (.ndx, .map, .gro, and the model.json) for a candidate: matching
bead IDs B01, B02, …, original display names in model.json, and no periodic box. These are review artifacts, not fitted
parameters or a ready-to-run system. Missing, repeated, unknown, or hydrogen assignments block an export.

Carbohydrate validation is separate from mapping approval and is queued through the API rather than from a dashboard panel: `POST /api/jobs/<id>/carbohydrate-validation` takes the published `tc4` representation or the deterministic `physical_only_ring_constrained` derivative, which removes TC4 sites while retaining physical bead ownership and 1.15-scaled ring constraints. The controls that used to offer this in the dashboard were removed; the analysis, the queue route and the report endpoints are unchanged. A setup check is diagnostic-only. An evidence run requires cited targets and paper-aligned sampling before it can report `evidence_complete`.

### Analysis evidence
POST /api/jobs/<id>/surfaces runs the local GROMACS sasa -q command on the energy-minimized AA structure and mapped CG frame, preserving both source PDB surfaces, SASA XVG files, checksums, parameters, and an XY comparison SVG. This is a geometric comparison only and remains scientifically unvalidated.

POST/GET /api/jobs/<id>/targets stores schema-versioned transfer and partition free energies and other supported detergent properties with units, uncertainty, conditions, and citation. Optional measured values produce standardized residuals; absent measurements remain absent.

POST /api/jobs/<id>/refinement-score persists a versioned evidence breakdown in analysis/refinement_score.json, retaining native metric scales and explicitly listing missing evidence. The dashboard exposes this action; it is not an automatic ranking or scientific approval.

POST /api/jobs/<id>/carbohydrate-validation creates an immutable validation analysis attempt for a completed source run. The request records the mapping snapshot, representation mode, tier, target dataset, source hashes, tool versions, and protocol. Its report has the three required evidence keys: `mapped_geometry`, `transfer_free_energy`, and `osmotic_pressure`. Metadata-only or missing target datasets, missing octanol parameters, short trajectories, and incomplete concentration series remain `insufficient_data`; validation never changes mapping approval or production authorization.

### Models, analyses, and browser behavior
Each tab loads its data when activated, including keyboard and direct-link navigation. After the shell idles it warms the catalogue lists (molecules, mappings, CG models, references, defaults) and those are cached for five minutes (`CATALOGUE_MAX_AGE`); an action that changes one invalidates it. Run state, queue answers and generated figures stay live and are never warmed. Returning to Run view re-reads the live run list but does not rebuild a pair already shown. New run retains its form. New run debounces readiness checks and ignores cancelled or superseded responses.

Every live poller gates its timer on `liveVisible()` (not hidden and online) and resumes through `whenLive()` with the same read, so a returning reader never sees a stale progress line: Runs, the Analysis card, the Trajectory block, pdc's whole-trajectory card and the Auto Param. fit box. The two Run view pollers that ask the same `/api/jobs/<id>/analyses` share one in-flight request per tick through `liveApi()` (which never serves a settled answer), and the polled URL is `?view=summary` -- the same records without `result`/`environment`/`tools`/`command`, while the default answer stays whole. A panel that is still waiting says so in one `role=status` line (`panel-busy.js`'s `setPanelBusy`) and `aria-busy`; `[aria-busy="true"]` fades the section while it is busy.

The full APIs remain available. view=summary on /api/jobs, /api/mappings and /api/bonded-parameterizations returns compact catalogue and polling records; individual record endpoints retain full detail. /api/mappings/context supplies the source molecule and bead types. Mapping validation caches use candidate and source content, so changed scientific inputs invalidate previous results.

Derived analyses use isolated subprocesses, publish immutable outputs, and record actual source hashes, calculation settings, tool versions, and errors.
Unchanged requests reuse completed analysis products.

DDM remains the executable CG example. Standard production retains the reviewed scientific-model gate. Candidate screening requires a saved mapping; deleted historical mapping files are not restored as defaults. A save
whose beads, rings and connections hash to an already saved mapping's content is refused with 409 -- one content
identity is one model -- and the editor names the mapping that holds it instead of minting a second file; an
in-place save (a rename, or an edit to the same file) is the only way to keep a mapping's identity. Mapping exports, sugar virtual sites, fitting conventions, scoring interpretation, and known bonded UI gaps are documented in DDM calibration.

### Resource policy, backup, and rollback
workspace/config/dashboard.json (host-local, editable and untracked; example at resources/config/dashboard.example.json) controls concurrency, disk headroom, storage reservations, per-run and total limits, and retention review. Its one non-limit key, `gpus`, is the host's own answer to the device probe: `"auto"` probes (the default) and `"none"` states that this host has no GPU, which hides every GPU control and omits every GPU flag; `execution/devices.py:gpu_policy` reads it and `coordination/resources.py:policy` validates it beside the limits. Usage is monitored, not enforced by a filesystem quota, so it may overshoot between checks. Storage reports never delete automatically. Explicit deletion requires terminal status, no worker lease, and no retained AA-reference consumer. Model cleanup requires a reviewed, hash-verified migration inventory. Preserve unique reports and scientific evidence.

SQLite is authoritative. Back up the database with SQLite's backup facility while the coordinator is stopped, and back up model stores and run directories with it. Old generated state is not migrated into a fresh workspace.

```bash
.venv/bin/python -m dashboard.cli.reset_workspace --workspace /absolute/path --confirm
```

The reset command removes only its explicit generated-state list, recreates empty runtime directories, and writes reset-record.json. It refuses active service leases, symbolic-link roots, and missing confirmation. Never switch workspace roots while jobs are active.


Set {"workspace": "/new/workspace"} in workspace/config/dashboard-paths.json only after verification, while both workspaces remain stopped. Historical commands and manifests retain their original paths. Console display resolves recorded stage logs within the selected workspace; references and resume resolve run IDs there.

For the 2026-09 reorganization, original runtime stores were retained in archive/dashboard-development-20260917/runtime-original/. That tree is gitignored and is **gone from this checkout**; the workspace-migration hash/database proof lived beside it. The current workspace is the live store; never switch its root while jobs are active.

## Membrane-protein workflow
The protein-detergent complex pipeline (`pdc`) is the maintained implementation of this workflow and runs end to end; see Source ownership and Dashboard workspace above. The historical `memembed -> martinize -> insane -> cg2at` chain is **not** maintained: the `archive/MemProtMD/` tree earlier notes named is gone from this checkout. Insane is a declared pip dependency used only for water placement; the build and back-map stages are the maintained `pdc` code and `tools/cg2at/`. The project goal it describes is met by `pdc`, whose back-map stage uses the CG2AT2 build vendored under `tools/cg2at/`.

## Verification
Canonical tier commands live in `AGENTS.md` (`## Verify`); `pytest.ini` owns worker defaults and counts. The three
tiers in use:

```bash
.venv/bin/python -m pytest -m 'not browser and not slow' -q
.venv/bin/python -m pytest -m browser -q -n 16 --dist worksteal
.venv/bin/python -m pytest -m slow -q -n 0
```

Tests live in each distribution's own tree -- `packages/core/tests/`, `packages/validation/tests/` and
`packages/pdc/tests/ -- each with `unit/`, `integration/` and `browser/`. `tests/harness/` holds what they share:
`support.py` (root constants, `QuietHandler`, the small fixtures), `factory.py`, `bond_fixtures.py`, `pdc_fixtures.py`,
`browser.py`, `mapping_fixtures.py`, `validation_fixtures.py`, the two pytest plugins, and the selection tables. The
root `conftest.py` puts the repository on `sys.path` and registers the plugins, so the fixtures reach every tree, and
`pytest.ini` selects all three trees with `--import-mode=importlib`: modules are named by their path, so two trees may
hold the same basename and no `__init__.py` chain is needed inside a tests tree. A package's tests also run from inside
it: `cd packages/validation && ../../.venv/bin/python -m pytest tests`. Shared fixtures redirect every writable store;
tests generate their own mapping candidates.

Two collection axes select a subset. `areas.py` answers "what subject" (`-m pdc`, `-m osmotic`, `-m 'mapping and not browser'`). `modules.py` answers "which distribution owns this test" from the tree the file lives in -- `packages/<module>/tests` -- and the collection hook adds exactly one `core`, `validation` or `pdc` marker to every collected module: `packages/core/tests/unit/test_test_modules.py` fails when a file sits in no tree or in two, or when a collected item's marker disagrees with its tree. The rule is ownership, not imports -- a browser test that opens a pdc page without importing the package is `pdc`, while an engine contract test that imports both features (discovery, the analysis fingerprint, a run-type matrix) is `core`. One module's tests, at any tier:

```bash
scripts/test_module.sh core|validation|pdc [fast|browser|slow]
.venv/bin/python -m pytest -m 'validation and not browser and not slow' -q   # the same selection, spelled out
```

The selection is ownership, not isolation: every run uses the checkout's install with all three distributions present. Isolating a module's tests into an environment without the other features would be a different (and much larger) harness change. The suite checks commands, lifecycle and recovery, quota and dependency guards, parsing, API contracts, and browser interactions without long simulations. Browser tests use installed Playwright and Chrome, temporary databases, and loopback servers.

The physical half landed on 2026-10-29 (its plan and record are in git, `996990c`):
every module's tests moved into its package, the ownership table became the tree, and each package's `pyproject.toml`
carries a dev-only `test` extra. A built wheel carries no tests: `packages.find` scans `src/` only.
Tiers answer "how expensive", areas answer "what about": `tests/harness/areas.py` holds one table of module patterns per area, applied as markers by `pytest_collection_modifyitems`, so `-m pdc` is the protein-detergent work, `-m 'mapping and not browser'` the mapping tests without a browser, and `-m 'pdc and not browser and not slow'` that area's tool-free part. The areas are pdc, runs, bonded, analysis, infra, osmotic, transfer, mapping, carbohydrate, web, molecules and aa; they partition the suite exactly, which `packages/core/tests/unit/test_test_areas.py` enforces -- an unnamed module, a module two areas claim, or an area with no module fails that test. Order in the table decides an ambiguous name (a mapping test named `test_cg_mapping_script.py` is `mapping`, not `runs`), so a new file goes where its subject is, with the pattern that names it. Tier and area counts are measured in `pytest.ini`.

Optional process parallelism is provided by `requirements-dashboard-tests.txt`. That file also carries the test-only imports `playwright` (browser tests), `vermouth` (sugar topology) and `mdtraj` (pdc secondary structure; see below), so install it before running the full suite:

```bash
.venv/bin/python -m pip install -r requirements-dashboard-tests.txt
```

Use the commands above; do not re-state worker counts here. Threaded execution is unsafe because tests patch shared dashboard module state.

### Environment gaps

Tier and area counts are measured in `pytest.ini`; quote a fresh `pytest --collect-only -q` rather than a copy. `.venv/bin/ruff check packages tests conftest.py` exits 0; repo-wide `ruff check .` is clean. Two further instruments sit beside the tiers: `scripts/gate_commit.sh <message-file> <paths...>` runs the fast tier and `ruff` over the paths it is given and commits only when both are clean, and `scripts/mutation_check.py` reports which tests notice a one-line change in an engine or feature analysis module or execution adapter (11 mutants, 10 caught, 1 survived -- the control).

The two tests that used to skip by design on a missing vendor tree now run, because the Fast_Forward source tree is provisioned and patched:

| Test | Previously | Now |
| --- | --- | --- |
| `integration/test_mapping_exports.py::test_fast_forward_parser_reads_names_and_order` | skipped: `map_file_parers.py` absent | passes against the vendored source |
| `unit/test_carbohydrates.py::test_ff_dihedral_membership_controls_restricted_bending` | skipped: `interaction_fit.py` absent | passes; it pins the membership and getter patches |
| `unit/test_carbohydrates.py::test_ff_near_linear_angle_is_written_as_a_harmonic_term` | skipped: `interaction_fit.py` absent | passes; it pins the angle-function patch (funct 1 and the 0-180 mirror above 160 degrees) |

Both still resolve their path through `tests/harness/support.py` instead of a literal path, so a missing vendor tree skips with a reason rather than failing for a reason unrelated to the code under test. Provisioning is not the whole story on its own: pristine upstream passes the parser test and fails the membership test, which is why the tracked patch is part of setup (see Environment). `unit/test_carbohydrates.py::test_installed_fast_forward_is_the_vendored_source` fails when the installed package is not the vendored source, so a rebuilt virtualenv cannot silently revert to upstream behaviour.

Measured toolchain on this machine: GROMACS 2026.3 at `/usr/local/gromacs/2026.3/bin/gmx` (CUDA, OpenMPI),
Fast_Forward 0.0.1.dev2 built from the patched vendor tree (fitter sha256 `8cbe1005…`), MDAnalysis 2.9.0,
numba 0.61.2, vermouth 0.15.0. `workspace/config/tools.json` (host-local, editable and untracked; example at
`resources/config/tools.example.json`) declares those tools and `dashboard/execution/tools.py` is
the one resolver. On start-up `serve.py` calls `tools.ensure_declared_tools`, which fills each missing tool entry
with what the search path finds (the equivalent of `which gmx` on the virtualenv and PATH) and writes it there;
an entry already present is never replaced. A declared path is then verified executable before it is used, a
declared command name is resolved on the composed search path (the workspace virtualenv, the declared tools'
directories, then the inherited `PATH`), and a declaration that cannot be honoured resolves to nothing rather than
to a substitute. A name that is not declared at all (`martinize2`, `pdb2pqr`) falls back to the same search path
(`tool_path`'s `shutil.which`). Readiness reports such a declaration as a check, not a blocker. The guide's earlier text
named a hard-coded `~/Downloads/gromacs-2026.0` build; that path appears nowhere in the code now. The same
file pins the Fast_Forward source revision (`fast_forward_source`, `fast_forward_commit` = `dd05dd15…`, the
local commit carrying the dihedral fixes on top of upstream `718ce2de`); each run's tool report records it
as `fast_forward_source`, and the vendored-source guard in `unit/test_carbohydrates.py` fails when the
checkout or its cleanliness disagrees with the pin.

Two more tools enter through `requirements-dashboard-tests.txt` (`mdtraj`, `pdb2pqr`), and neither is test-only. A pdc CG stage asks martinize2 for secondary structure with the bare `-dssp` flag, which vermouth answers with `mdtraj` (`mdtraj.compute_dssp`) and with nothing else — without it the stage records a fallback to `MDAnalysis.analysis.dssp`, and the two routes disagree (42 of 230 residues on 1AT9), so the assignment's letters are written into the run report. `pdb2pqr` is the optional `prepare_protein` step; `pdc.readiness` reports it as a check, and a run that asks for the step refuses by name when the tool is not resolvable.

`unit/test_mapping_references.py` derives the expected reference ranks from the sources present rather than asserting ranks 1-3: `references/M3-Small-Molecules/` and `references/M3-Bible/` are partial clones, so `models/martini_v3.0.0_small_molecules_v1.itp` and `src/MartiniCGSmilesDB_v6.xlsx` are missing and `load_index` reports rank 1 only (verified: 1 source, 50 records, no diagnostics). Provisioning those files widens the index without changing the test.

`vermouth` was missing from requirements-dashboard-tests.txt until this review and accounted for two further failures in `unit/test_carbohydrates.py`.

## Focused validation
```bash
.venv/bin/python -m pytest \
  packages/core/tests/unit/test_bonded.py \
  packages/core/tests/unit/test_bonded_parameterization.py \
  packages/core/tests/integration/test_mapping_exports.py \
  packages/core/tests/integration/test_mapping_workspace_api.py \
  -q
node --check dashboard/web/static/js/main.js
```
Browser acceptance uses installed Playwright and Chrome:

```bash
.venv/bin/python -m pytest -m browser -v
```

The suite exercises polling without state loss, mapping edits and draft persistence, console pause/follow/copy/download, and mobile layout using isolated test jobs. Worker tests cancel an actual short-lived subprocess without running MD.


## Module notes

Detail that matters while editing one module and would only be in the way in `AGENTS.md`. Each subsection names the
code it describes; if the two disagree, the code is right and this is stale.

### Run accounting: progress, analyses, structure

`web/progress.py` counts mdrun legs in the stage log (`gmx mdrun -deffnm`) and the step within the current one, because
a three-leg script stage (`cg_simulation.sh`: min, eq, md) has no single GROMACS estimate and a tool stage
(`assess.sh`) prints no step at all. It streams the log -- leg markers stand at the start of legs -- and reports
`percent: null` rather than 0 when a leg has not printed yet. The ETA is GROMACS' own text, so the two numbers answer
different questions. The Runs row draws that record as one bar; for an `aa_only` run it draws `stage_segments`
instead -- four segments in plan order whose widths are the stages' step counts over their total, with
`progress.stage`/`progress.percent` filling the current one. A run type whose stage the leg counter cannot measure
supplies its own reader through `Protocol.progress`; the transfer adapter does, naming the current `solvent`, the
1-based `window`/`windows`, `lambda`, its `leg` among the plan's `2 * (1 + 2 * N)` minimisation/equilibration/production
units, and counting completed units from the stage's own files so a resumed stage stays right. The Runs row's progress
text and the Running now stage line render those fields (`water · window 8/19 · λ 0.16 · eq 2500/25000`). A reader may
instead return independent `parts`: the osmotic series does, one part per concentration from that condition's own
`min/eq/md.log` and completion files (`osmotic_progress.reading`), because the driver's stage log interleaves the
conditions it runs at once. Each part carries `label`, `state`, `gpu` (only while running), `percent`, `leg`, `text`
and `title`; `percent` is weighted by equilibration + production simulated time, not by equal thirds, and the part
text names the current leg. The Runs row and the Running now hero draw parts in place of the stage rail, single bar
and run-level GROMACS ETA; the condition's `condition.json` records `running`, `gpu` and `started_at` when the driver
starts it, and the terminal record keeps them.

`coordinator.automatic_analyses` is the one resolver the queueing path asks: `kinds.default_for(run_type)`.
The engine's own list is empty (the snapshot analysis is retired); `frame-series` is on demand only; a `cg` revision
run still owes `dihedral-fit` and `bonded-cross-check`, which a reference, composition or imported run records `skipped`. A
`pdc` run owes its three Complexes-tab records -- `pdc-structure`, `pdc-interaction-energy` and the core
`trajectory-overview` -- so a completed run queues them itself; the pdc panel's **Recompute structure** is only the
changed-threshold door, and its overview/energy buttons are fallbacks for a missing attempt.

The **energy-conservation** kind (`analysis/runs/energy_conservation.py`) is the paper's drift test on a run's own
production leg (de Jong et al., Comput. Phys. Commun. 199 (2016) 1-7, section 2.4). It reads the leg's `.edr` through
the shared `trajectory_overview.read_energy`, takes the last 600 ps, and publishes a figure (the whole leg and the
measured window, with the drift fits) and a record of the temperature drift, the potential-energy drift and the drift
of the ensemble's conserved quantity divided by the potential's -- with the paper's own numbers as the scale (0.3 K and
0.12 for the straight cutoff it recommends, 1.3 for the shifted potential it replaces). The ratio is a conservation
check only in NVE (total energy) or NVT (`Conserved En.`); every CG production leg is NpT, so the record states that
the ratio is exchange with the thermostat and barostat and checks instead that the temperature holds its target and the
potential energy is stationary in the window. Every `cg` run owes it: it needs one `.edr` and no trajectory.

The owed kinds are worked through **one at a time**, because `queue` takes one analysis per run and refuses a second
with `RunBusy` while the first holds the worker. `analysis_coordinator.drain` queues what it can and names the rest in
`owed`; `analysis_coordinator.chain` drains again when an attempt settles, which is how a three-kind list finishes with
nobody pressing anything. A *failed* attempt does not chain -- the kind is not current by signature, so draining from it
would queue itself again -- and waits for `POST /api/jobs/<id>/analyses/recompute`, the Run view Analysis card's
Recompute button. That route asks the same resolver, so it cannot request a set the run does not owe, and `queue`
fingerprints the analysis code, so pressing it after a code change starts fresh attempts and pressing it with nothing
changed starts none. `owed` is what the panel reports as still waiting.

An attempt's `progress.json` is written by `analysis/worker.execute`; while the producer runs, the worker also names
that file in `DASHBOARD_ANALYSIS_PROGRESS`, so a producer (or a thread it starts) can report its own phase through
`dashboard.analysis.progress.report` -- a no-op outside the worker. `surfaces` reports each variant's extraction and
gmx phase this way. The two readers (`routes/analyses.py`, `views.py`) show the record's `phase`.

An attempt **stages each source as a symlink** to the run's own file (an outside source, such as a paired AA
reference, is first copied once into the run's `sources/` and the link points at that copy), so an attempt writes no
second copy of a multi-gigabyte trajectory. `files.safe_files` skips links, so what an attempt publishes is unchanged.
The producer's input guard is `files.stat_snapshot` -- `(size, mtime_ns, mode)` per staged file, links followed --
recorded before and re-stated after; only an entry whose stat moved pays a SHA-256, against the file it was staged
from, and an in-run source's moved stat is itself the refusal. The ceiling this accepts: a buggy producer that opens a
staged source *for writing* reaches the run's file; the guard detects and refuses it, it does not prevent it, so a
producer publishes new files and never edits what it was handed. The analysis subprocess runs under `sys.executable`
-- the install that owns the module -- not a `python` resolved from the stage PATH.

`GET /api/jobs/<id>/structure?path=<run-relative .gro>` writes the run's own `[ bonds ]` and `[ constraints ]` as
CONECT, locating the topology by `analysis/runs/layout.recorded_topology` -- an `aa_only` run through its
`stages/common/molecule/molecule.itp` entry point, whose single quoted `#include` `structures.read_moleculetype` follows (refusing
`..` and symlinks), a CG or pdc run through its own directory -- and naming it from the manifest's `FINAL_ITP`. A
`.pdb` is refused. Readers never distance-guess a file that carries CONECT, and a coarse-grained file is
`inferBonds: 'none'` even without it. The element column is the run type's: an `aa_only` run's atoms state their own
chemical elements (`structures.atom_element`, read from the atom names) and no Martini family, so a viewer colours
C grey, O red and H white; a coarse-grained file keeps the size-class stand-ins and the family code, which is what a
bead's radius and colour come from.

### Re-scoring the assessment (`execution/assessment_rescore.py`)

Stage 5 is not an analysis: its score matrix and distance distributions are the stage's own outputs, written once
when the run ran, so Recompute -- which re-queues *analyses* derived from those outputs -- cannot repair a matrix
drawn against a revision that carried no pairwise references. `POST /api/jobs/<id>/assessment/rescore` stages a second
attempt instead, beside the first and with no new MD: `prepare` resolves the run's mapping to its **current**
parameterization revision, stages that revision's histograms into `stages/5_assessment@<n>/references/` through
`cg.stage_distributions` (one copy rule, one digest check), records the digests of the repository `assess.sh` and
the two scripts it calls (no copy is made), and writes `attempt.json`. `run` executes it in a background thread and appends `{attempt, directory,
started_at, ended_at, exit_code, status, references, revision, mapping_hash, log}` to the manifest's
**`assessment_attempts`** -- a key of its own, append-only, so `stages` is never touched, the first attempt's
directory is never written to, and a non-zero exit is recorded as a failed attempt rather than failing the run (which
stays `completed`). Numbering is the recorded count plus one, and never a number already on disk. Refusals are
`RunConflict` (409) with their own sentences: no assessment stage, a run that has not finished, no CG trajectory, no
current revision, and a revision with no pairwise family -- the last carrying `stage_distributions`'s own reason,
which names how many histograms it holds and how many pairs it would need.

`5_assessment@<n>` sits beside `5_assessment` in the same stage root, so `assess.sh`'s `../4_CG_sim/prod/` still
resolves. The two directories it reads are named rather than written in: `INITIAL_DIR` is the run's own
`3_initial_CG` (where `-i` finds the ITP the run simulated) and `REFERENCES` is what `-d` is handed and what the
pairwise gate counts -- the same directory for a run as it executes, the attempt's staged references for a re-score,
and the skip reason says which one it checked. In the panel, `/figures` shows the newest attempt's figures and counts
the earlier attempts as superseded (`analysis/runs/figures.current_figures`), and `/distance-diagnostics` reads the
newest attempt that published one.

### Panels: invariants and the 3D scene

A mapping revision names its `aa_reference.run_id`, and New Run's CG revision model pins that source: the value is read-only, the AA
half's stage settings are filled from that run's recorded settings and locked, and deleting the source is not offered.
The panel clears its readiness answer whenever it re-asks, so a null answer is not an unlock; release happens on a
mapping change.

A fit job is polled by `?job_id=`, never by the mapping's hash: the hash is a mapping's history, the id is the job the
panel queued. Bead size and family colouring come from one table in `ngl-beads.js` (`BEAD_RADII_NM`,
`BEAD_FAMILY_ORDER`/`BEAD_FAMILY_COLOURS`/`BEAD_FAMILY_LABELS`), and the on-screen legend is drawn from that same table
(`renderBeadLegend`), so a new family is one entry.

A revision's terms name beads by their **export** name -- `B01` is the mapping's first bead, virtual sites included
(`mappings/exports.py`) -- so anything that needs a position translates them first. The scene did not, and drew no
bonded term at all until it did.

The 3D scene has one style per term kind (`bonded-plot.TERM_STYLES`): bonds the mapping's green; constraints a darker
shade of it, left on the bond they fix; angles amber **arcs** between the two arms at alpha 0.7, radius 35% of the
shorter arm; dihedrals green dashed at alpha 0.7, drawn as spine **and** arc -- the spine names the four atoms and is
stepped off the bonds by 1.8% of the molecule's diagonal, seeded per (kind, bead set) so a re-render moves nothing and
`ff_inter`'s eight harmonics of one torsion coincide, while the arc is the torsion itself, projected onto the plane
perpendicular to the central bond and swept **signed** between the two outer atoms, because the two signs are different
torsions; impropers slate dash-dot; virtual sites violet dotted. A virtual site is drawn twice: an open diamond as a
bead (a solid circle reads as an atom the model lacks) and a violet star from the site to each parent, because the term
names the site alone and the parents live on the mapping's bead record.

The bonded panels draw the selected candidate's own molecule (`bonded.js:resolveStructure`), never the packaged
reference: reading the reference for every candidate drew sucrose, trehalose and maltose on DDM's atoms.

### Mapping identity and deletion

`identity.candidate_identity` hashes numbers as values (`numbers_as_values`), so `1` and `1.0` are one identity: a
mapping is read as JSON, posted back by a browser, and JS has no int. Hashing spellings differently gave one mapping two
identities -- the file's and the posted snapshot's -- and a fit was filed under a digest no saved mapping addressed.
Reads fall back to `legacy_content_identity` for records written before that. Only `candidate_identity` normalises;
`canonical_sha256` and the file/snapshot digests are byte digests on purpose.

`save_draft` refuses a second draft whose beads, rings and connections hash the same (`DuplicateMapping`, naming the
file that holds it); `POST /api/mappings/drafts` answers 409 with `existing`; the editor disables Save-as-new from the
validation result's `duplicate_file` and names the file in `#automatic-message`. A rename is an in-place save, so it is
not a duplicate.

A parameterization is produced by `POST /api/bonded-parameterizations` (engines `fast-forward` and `bartender`, the
latter restricted to `-refit -owntraj`). Every engine fits to an AA ensemble, so `aa_reference` is required, and the
request makes no MD. The record carries a claim list (`owners`): a save claims the mapping, a draft delete releases its
claim, and the revisions go with the last claim (`parameterization.release`); a record written before claims existed
answers `why`, so the store falls back to asking the drafts on disk. Deleting a saved mapping also deletes the fit jobs
and staged frames built for it, which is why that one route (`DELETE /api/mappings/drafts/<name>`) says what went with
it, while the panel's own control deletes the parameterization and leaves the mapping alone.

### Scoring inputs: `ff_inter` and `ff_assess`

`ff_inter` writes `funct 9`, not `funct 1`: one `phi C mult` triplet per line, eight lines for one quadruple, so eight
lines are one dihedral with eight harmonics. A reader that assumes `funct 1` refuses the topology; one that treats each
line as a dihedral measures the same torsion eight times. `dihedral_fit.read_declared_dihedrals` merges them and
compares the whole curve; `bonded_terms` keeps the lines.

`ff_assess` scores against pre-computed reference distributions (`<group>_<type>_distr.dat` in its `-d` directory) and
does not make them. `ff_inter -dists -dist-matrix` writes them while fitting -- both families, through the tool's own
`interaction_distribution` and on its own bins (599 rows for `distances`, six hundred edges from `np.arange(0, 30, 0.05)`;
a hand-rolled 600-row or 0.01-nm grid is a different array) -- so `parameterization.save` copies and hashes every
`*distr.dat` beside the revision (`records/<content>.revisions/<n>/`; the tool's own glob, so the distance histograms
travel too) and `cg.prepare` stages them into `3_initial_CG` for a consuming run, recording how many are the pairwise
family (`distributions.json` `pairs`, and `bonded.reference_pairs` in the manifest).

The pairwise family (`<resid>_<a>_<resid>_<b>_distances_distr.dat`, one per bead pair, `n(n-1)/2` of them) is the one
that decides whether the stage can score at all: `score.py` `continue`s past a pair whose file is missing and leaves its
cell at 0.00, which reads **identical**. So a revision that records none still runs, but `prepare` writes an inventory
with that reason and stage 5 exits 4 with it (`skipped`) rather than printing an all-zero matrix; the stage asks the
directory it hands `-d` how many pair histograms are there, and reads the inventory from `3_initial_CG`, where `prepare`
writes it.

The interaction family is a separate question. A model whose geometry is held by `[ constraints ]` alone -- a rigid
ring, no bond, angle or dihedral -- has nothing for that half to compare: `ff_inter` writes no interaction histogram
while fitting, `ff_assess` prints `nan` for the mean of an empty set, and the inventory counts it (`distributions.json`
`interactions`). `validate_run` reads the ITP the stage scored (`$INITIAL_DIR/$INITIAL_ITP`, which `assess.sh` exports):
when it declares no bonded row, `validation.json` records the interaction half as unscored with that reason and the
distance scores stand; when it declares one and the report is still `nan`, the stage fails, because the baseline does
not cover a term the run simulates. The stage's declared families are one pattern (`*_distr.dat`), never one per
section: a required `*_bonds_distr.dat` refuses a fit that measured everything there was to measure.

BARTENDER models get their own analysis instead (per-parameter `Bond_Hooke`/`Angle_Hooke`/`Cosine`/`Ryckaert-Belleman`
figures, 0.001 nm / 1 deg / 10 deg bins, bonded terms only) and cannot feed `ff_assess`'s histograms; unifying the two
is postponed. A bartender-parameterized mapping therefore runs with stage 5 `skipped` and its own sentence.

### Shapes, stages and series

A pdc belt is a **cylinder** about the membrane frame's normal when the protein states a membrane: its surface is
measured **locally per site** -- the furthest in-slab atom within `BELT_LOCAL_ANGLE_DEG` (10 deg) of that site's
heading **and** `belt_axial_window_nm` of its height (default 0.75 nm), plus `belt_gap_nm`, floored by
`belt_floor_nm` (0) -- and each detergent is placed at its own closest point on that local surface with its head
outward and its tail tilted 15 deg toward the axis, over a vertical band whose **total height** is
`belt_vertical_spread_nm` in nm, defaulting to 4.0 nm (so the band spans +/-2 nm about the mid-plane; the retired
`belt_vertical_half_nm` half-height and the oldest `belt_vertical_spread` multiple of the detergent length are read
only for an old payload or preset that states one without the total) (`_belt_cylinder`, `SHAPE_CYLINDER`; the
placement reads the half-height, which is what the record's `vertical_half_band_nm` states beside
`vertical_spread_nm`). A single global radius is kept in the record as the cylinder's `slab_radius_nm`; the belt's
`radius_nm` is the mean of the local surfaces, with `radius_min_nm`/`radius_max_nm` beside it, so one protruding helix
steps its own arc out instead of standing the whole belt off the bundle. Each golden-angle slot keeps its
angular/height position: the draw makes one ladder pass and tries bounded local offsets (height, then heading, then
radial) rather than relocating a rejected slot to another ladder phase. **Every** slot that fails a gate tries
that in-band ladder -- the base position is its first trial -- and a slot whose in-band trials all fail is recorded
empty with its own base geometry. **One outside-band pass then places both the empty slots and the problem heads**,
the user's 2026-11-25 decision: the slots are filled first (the count gate is what refuses a run), at their own
headings, just above or below the band; a placed head is a problem when it is more than `belt_outlier_distance_nm`
(default 0.75 nm; 0 turns this **far** criterion off) beyond the belt's own median sideways distance, or when its
head or its carried body -- the template, and the drawn library body when there is a library -- is closer to the
protein than its gate, and it is moved the same way after the small in-band heights (`BELT_PARK_INSIDE_NM`) fail. The
search tries the two faces, the `BELT_PARK_OUTSIDE_NM` heights (0.5 to 2.5 nm beyond each) and the placement's small
heading turns, and picks the side the belt has used less so far (a tie goes to the head's own side of the midpoint),
so the placed detergents are split between the two sides instead of stacking on the first one. A candidate must pass
every gate, keep the drawn body clear and (when the far criterion is on) land inside the belt. A slot or head with
no such place stays empty or keeps the draw's position, so the count never silently changes. The record's
`placed_axial_max_nm` is the tallest placed site's axial distance, `vertical_half_band_nm` stays the requested band,
`volume_nm3` uses the larger of the two, and `radial_repair` states the median, the threshold, how many slots were
filled, the side split, how many heads moved inside, and how many far/too-close heads remain. The trigger travels
from the form through the preview and admission to the build; `BELT_FAR_RADIAL_NM` is only the default, and
`belt_outlier_distance_nm` of 0 does not stop a too-close head being parked, because leaving it would refuse the
run. A refusal's count sentence states the number the placement kept ("this placement keeps N of the M detergents
asked for"); the old capacity search is retired, because its bisection assumed a smaller count always fits and that is
false for this ladder. This exists because
one side chain reaching into the membrane can push a whole detergent out -- the local surface is the sector's
maximum, not the average -- and because the belt's translation can leave a head inside the clearance. A rejected
slot keeps its own base point, outward normal, heading, height and failed gate in the band's `rejected_slots`,
which the preview's red rings and a refusal's count read. The placement's `problems` list is the same
measurements as display marks (empty slot, head/body clearance, overlap; 200-mark cap, `problems_truncated`). `min_body_gap_nm` (default 0.3 nm) is a
**body-body** gate against the run's own stamped model body (an explicit centres-only build gets the head-only gate);
`belt_gap_nm`, `min_body_gap_nm`, `belt_axial_window_nm` and `belt_offset_nm` are belt-only settings;
`belt_offset_nm` translates every placed site together along the membrane normal after the site gate; the parking
pass then moves any head the translation left too close (or far out) and the final head/body clearance checks run on
the moved geometry, so a belt raised into the protein has its offending heads parked, and is refused only where no
nearby spot clears. A
build with no stated membrane keeps a **sphere** (`SHAPE_SPHERE`) whose radius is `radius_nm` or the selected beads'
extent about their centroid plus the clearance plus the detergent's length, whichever is larger: `radius_nm` is a
floor there too, and `radius_source` records which number won -- only an empty micelle, with nothing to measure, has
`radius_nm` itself. Protein secondary structure is martinize2's `-dssp`, which vermouth answers with mdtraj
(`pdc_build.SS_SOURCE`), and MDAnalysis' own DSSP is the recorded fallback (`SS_FALLBACK_SOURCE`); the two disagreed on
42 of 230 residues of 1AT9, and the assignment travels in the run report and — keyed by the residue numbers the
preview frame gives each residue — in the New Run preview's `basis` (see *New run*).

Protein-detergent stages run the repository's own scripts (`pdc_prepare.sh`, `pdc_system.sh`, `pdc_leg.sh`,
`pdc_assessment.sh`, `pdc_assess.sh`, `pdc_extension.sh`, `pdc_backmap.sh`), each recorded by path and digest in the
manifest's `stage_scripts`; no script is written into the run. The ten stage directories are numbered in execution
order (`01_prepare` … `10_backmap`), and a stage the settings rule out gets no directory at all -- what it would have
done is recorded in `skipped_stages`. `Energy minimisation`, `NVT` and `NPT` (`pdc.LEGS`, mdps under
`resources/templates/protein_detergent/`) are the equilibration, and `CG assessment MD` is production only, reading
`../05_npt/`.

The osmotic run type is one run owning N concentrations, listed in `settings.molalities` and gated to sugars: each
concentration gets its own directory and its own checkpoint (resumed with `gmx mdrun -cpi`). A failed condition is
recorded as a gap and the series always carries on; the stop choice was retired. `mdrun_gpus` is the optional GPU
pool (the first device remains `mdrun_gpu`), and conditions can run in parallel across it. The old one-concentration shape
(`osmotic_molality`) is removed from the vocabulary, so it cannot be rebuilt by accident.

### The detergent's own terms: a fitted mapping or the derivation

A detergent's tail is the whole aliphatic carbon family -- `C*`, and Martini 3's small `SC1`-`SC6` and tiny
`TC1`-`TC6` -- read once through `structures.bead_family` in `pdc_placement.tail_bead` and used by
`pdc_build.stamp`, the body profile, the assessment's `tail_beads` and the encapsulation head estimate. A virtual
site is never a tail: a ring interaction site is `TC4` and stays on the sugar head.

A mapping that carries a **current parameterization revision** is what a pdc build simulates: `pdc.prepare` resolves
the record by the content identity of the candidate it derived from (`parameterization.content_identity` /
`parameterization.one`) and writes that revision's topology as `detergent_CG.itp`. The revision's `[ atoms ]` name
column is rewritten to the run-layout export names (`B01`...) and nothing else is touched (`detergent_cg.adopt`),
because `pdc_build.stamp` writes those names into `system.gro` and `grompp` reconciles the two by name. The
mapping's display labels (`S1A`, `BEAD01`) are the editor's vocabulary, not GROMACS atom names: the GRO field is five
characters, so a longer label is truncated there and every bead is reported as a mismatch. The derived topology is
renamed the same way, and the analyses that select the run's atoms translate the recorded tail labels through
`detergent_cg.run_name`. A topology whose atom count, bead types or molecule name disagrees with the mapping is
refused there rather than failing three stages later. A mapping with no record, or none current, keeps the derivation from the Martini 3 references and the
geometry, and `settings.detergent_model` says which happened: `source` is `the mapping's current parameterization` with
`parameterization {content_hash, revision, engine, created_at, scientifically_validated, aa_reference}` and
`term_kinds`, or `the mapping's derived topology: N reference terms, M fallbacks`. `pdc._limitations` states the same
in the run's own words, naming the revision and the AA run it was fitted from. The bead **positions** come from the
mapping either way, so the placement is identical.

### Detergent conformations: a library of drawn bodies

A micelle built from one template is one shape repeated. `detergent_pdc/conformations/` replaces that with a library
of whole molecules observed in micelle-only simulations: K = 2000 per detergent, chosen to cover the shapes the
sources visited, drawn per site at build time. The setting is `conformation_library` (`DEFAULTS` `None`, the
template's one molecule); the panel offers it as the **Detergent shape** card, and the source runs must be completed,
protein-free `pdc` runs whose detergent signature agrees. `sources.py` validates them and resolves each production
trajectory through `pdc_segments` (the last non-duplicate segment); `extract.py` reads each trajectory once with
MDAnalysis -- at most `MAX_FRAMES = 200` frames per run, evenly strided, because a CG production trajectory writes a
frame every 2 ps (50,001 frames on `b920391735dd`) and the pool only needs thousands of candidates, not millions --
makes every molecule whole from the itp's bonds, constraints and virtual-site parents, drops the non-finite and the
ones whose stated bond/constraint length leaves `[0.8, 1.2]` of the length the run's own topology states (the
mapping-derived geometry is not the reference: a fitted topology's `b0` need not equal it — measured on
`b920391735dd`, the geometry after 51.6% of `2-5` samples), and puts the survivors in the
local frame `pdc_placement.detergent_profile` already defines (head at the origin, head-ward axis +z) with four
descriptors (`length_nm`, `rg_nm`, `reach_nm`, `radial_nm`); `select.py` standardises the descriptors and splits the
widest cell at its median until there are exactly K cells, taking the candidate nearest each centre (pure numpy,
deterministic, pool smaller than K refused). A library stores no timestamp, so two builds from the same sources write
the same bytes. The trajectory is opened through a symlink inside a temporary directory, because MDAnalysis writes
its `*_offsets.npz` cache beside the file it opens and a run's outputs are immutable.

The file is `library.json` (canonical, sorted keys, compact) with `library.sha256` beside it, under
`<workspace>/conformations/<residue>/<key>/`. The `detergent` block is the detergent's own signature
(`residue`, `beads` in mapping order, `mapping_sha256`); `sources` name each run and its `trajectory_identity`; each
entry carries its head-anchored beads, descriptors and provenance (run index, time, resid). The key is the first 16
hex of the canonical spec over the format, the detergent signature, the selection size/seed/method and the sorted
`(run_id, trajectory_identity)` pairs. A spec is one of two shapes: `{runs, size, seed}` (a build, reused from the
store by key when present) or `{key, sha256}` (a reference, used as-is and never rebuilt; the source runs need not
exist). `resolve` is the one resolver; the CLI is
`python -m detergent_pdc.conformations build|show --workspace <ws>`. `library.delete(workspace, key)` removes one
stored directory (the key checked against the store's 16-hex form, the lookup through `_locate`, so a key shaped
like a path is a refusal and not a delete elsewhere), and `conformations/cleanup.py` deletes every verified library
whose `mapping_sha256` is a mapping that is going away; an unreadable directory is left alone because it is not proof
of anything, and an empty digest deletes nothing rather than everything.

A run records the resolved library like any other input: `pdc.prepare` resolves it, matches it against the run's own
mapping (residue, bead names in order, mapping digest), stores `conformations_library` (absolute path), `_key`,
`_sha256`, `_size`, `_runs`, `_mode`, `_mapping_sha256` and `_producer` in the settings file, and records the file as
the `detergent_conformations` input with its digest. The build stage re-verifies that digest before it reads the file.
Placement draws one entry index and one azimuth per site from a **separate** generator seeded
`[seed, 0xC0FF]`, so a run with no library keeps every draw it had; the clearance gate measures the drawn body, and
`pdc_build.stamp` writes that same entry and twist (head on the site, axis along the direction). A library that fails
any check stops the stage with a sentence, like a template that cannot build.

### Back-mapping

CG2AT2 is vendored under `tools/cg2at/` (`tools/cg2at/cg2at`); `pdc_backmap.sh` runs its **align** method with the
`martini_3-0_charmm36` fragment DB. The `memembed`, `martinize` and `cg2at` package names earlier notes named are not maintained trees, and no
`archive/` exists in this checkout; `insane` is a declared solvation dependency.

A detergent is converted from a fragment written out of its own mapping: `execution/scripts/cg2at_fragment.py` turns a
mapping, the molecule's topology and its coordinates into the `[ BEAD ]`-sectioned PDB and itp CG2AT2 reads, and
`extend_forcefield` builds a force-field directory beside the vendored tree (a symlink farm, `ffnonbonded.itp` rewritten)
that carries the molecule's `[ atomtypes ]` and `[ pairtypes ]`, because GROMACS refuses those sections in a molecule itp
once a moleculetype has been read. Four details of the fragment's shape and two of the force field's are measured in the
modules themselves; the tests are `test_cg2at_fragment.py`.

The converted complex is then neutralised: `execution/scripts/pdc_neutralise.py` runs `grompp` and `genion -neutral` over
the conversion's own topology, because CG2AT2 returns the atomistic protein's protonation states against the ions the CG
system carried and nothing balancing them (measured on the 4iar/DDM complex: -5). It writes `neutralisation.json` with the
charge before and after, each moleculetype's share and the ions it added, and renames the water moleculetype (CG2AT2 writes
`tip3p`, its residues are `SOL`, and `genion` matches solvent by moleculetype name).

CG2AT2's own `-maxwarn` budget is hard-coded (1 for the minimisation and merge grompp calls, 2 for the steering leg) and the
converted complex trips three warnings: a duplicate dihedral line in CHARMM's `ffbonded.itp`, a `-D NP` macro its mdp
defines and its topology does not use, and Ewald in a system with net charge. The first two are noise; the third is what
the neutralisation answers. Until that leg passes, the tool's `-o align` output is not produced and `FINAL/final_cg2at_aligned.pdb`
does not exist: the stage therefore claims `FINAL/final_cg2at_de_novo.pdb`, which is a whole converted complex, and says in
`backmap.log` which of the two it produced.

### mdrun device and stage flags

`mdrun_gpu` (an integer CUDA ordinal, default 0) is the only statement of the device. `aa.mdrun_command_flags` is the
only builder that writes `-gpu_id`, and it fills `MDRUN_FLAGS` (the nonbonded bracket) and `MDRUN_FLAGS_PME` (PME
offloaded), which `workflow.py` puts in each stage's environment; a stage script therefore states neither a device nor
an offload scheme, and `em` keeps PME on the CPU as it always did. `execution/devices.py` probes the host with
`nvidia-smi` and asks the driver API (`cuDeviceGet`/`cuDeviceGetPCIBusId`) for CUDA's own order: `detect()` reports
the CUDA ordinal as `index`, keeps `nvidia-smi`'s row as `nvml_index`, and carries `bus_id` so the two enumerations
can be checked. `detect()` is cached for 30 s per process; `in_use()`, `describe()` and `require()` read the same
record, and prepare refuses an index the host reports and does not have, by name, with the devices that do exist.
A host that reports no device is a host with no device setting: `devices.present()` gates the adapter tables
(`devices.published_settings`/`published_choices` drop `mdrun_gpu` and the `gpu` offload option), `aa.gpu_flags` writes no flag, the
select hides itself and loses its `name`, and a stage records `resource_usage.gpu: null`; `workspace/config/dashboard.json`'s non-limit key
`gpus: "auto"|"none"` states the answer when the probe cannot see the host (`devices.gpu_policy`).
`GET /api/run/devices` feeds the New run select and its sharing note; `views.gpu_name` puts the device's name in the
run view, read from the manifest rather than from the form.
