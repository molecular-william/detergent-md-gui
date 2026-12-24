import { $, $$, storage, setText, notice, api, post, cachedApi, CATALOGUE_MAX_AGE, invalidateResource, guarded, DROP, panelIds, plural } from './shared.js';
import { createGpuDevice } from './gpu-device.js';
import { ensureNgl } from './ngl-loader.js';
import { BEAD_FAMILY_PARAMETERS, BEAD_RADIUS_PARAMETERS, applyBeadRadii, renderBeadLegend } from './ngl-beads.js';
import { addBoxShape } from './ngl-box.js';

//: `{workspace slug: extension}` -- the panels installed features bring for their own workspaces.
const extensions = new Map();

/**
 * Register the New run panel for one workspace a feature owns.
 *
 * The engine's panel below serves the single-molecule workspaces. A feature whose workspace has a form of its own
 * registers here when its module loads (`Feature.extension_modules`), and `createNewRun` uses
 * `extension.create(context)` instead of the engine panel when the page's workspace matches. The extension then
 * owns the form end to end -- the hook points the engine would otherwise reach itself:
 *
 *   * build/sync: read and write the controls the server rendered for it, and keep its review summary in step;
 *   * payload: turn the form into the job body its own adapter validates and queue it;
 *   * run-type change: a feature form with a run-type choice reacts to it (a form for one run type has none);
 *   * mount: fetch what the form needs and mark the panel ready.
 *
 * `context` is `{form, selectTab, refreshJobs, refreshStorage}`; the return value is the panel interface
 * (`mount`, `cloneRun`, `clearDeletedClone`, `setCloneSource`).
 */
export function registerNewRunExtension(extension) {
  if (!extension || typeof extension !== 'object' || typeof extension.create !== 'function' || !extension.workspace) {
    throw new TypeError('registerNewRunExtension needs an object with {workspace, create(context)}');
  }
  if (extensions.has(extension.workspace) && extensions.get(extension.workspace) !== extension) {
    throw new Error(`two New run extensions claim the ${extension.workspace} workspace`);
  }
  extensions.set(extension.workspace, extension);
}

/**
 * Fill the review's detail host (`#readiness`) with one readiness answer's checks and blockers.
 *
 * That host is shell DOM: both New run panels report into it, on their own page. Its single writer is the engine's
 * panel module, so a feature's panel calls this rather than binding the host itself -- two modules that write one
 * rendered host is what `packages/core/tests/integration/test_rendered_hosts.py` fails on.
 */
export function writeReadiness(checks, blockers) {
  const panel = $('#readiness');
  panel.replaceChildren();
  for (const check of checks || []) {
    const row = document.createElement('div'); row.className = 'ready-check';
    const title = document.createElement('strong');
    title.textContent = `${check.ready ? 'Present' : 'Missing'} · ${check.label}`;
    const path = document.createElement('code'); path.textContent = check.path;
    const detail = document.createElement('p'); detail.className = 'hint'; detail.textContent = check.detail;
    row.append(title, path, detail); panel.append(row);
  }
  const list = document.createElement('ul');
  for (const blocker of blockers || []) { const li = document.createElement('li'); li.textContent = blocker; list.append(li); }
  panel.append(list);
}

//: The AA run's three dynamics stages, in the order they run. Each has its own duration, timestep, neighbour-list
//: rebuild cadence and Verlet buffer tolerance inside its own stage editor (`#stage-aa-<stage>`).
const AA_STAGES = ['nvt', 'npt', 'production'];

//: The CG run's three legs. Minimisation states a step cap; the two dynamics legs state a duration, a timestep and a
//: neighbour-list cadence. Each editor's facts host is `<host>-facts`.
const CG_STAGES = [
  {host: 'stage-cg-minimization', steps: 'cg_minimization_steps', nstlist: 'cg_minimization_nstlist'},
  {host: 'stage-cg-equilibration', ps: 'cg_equil_ps', dt: 'cg_equil_dt_fs', nstlist: 'cg_equil_nstlist'},
  {host: 'stage-cg-production', ps: 'cg_production_ps', dt: 'cg_production_dt_fs', nstlist: 'nstlist'},
];

//: Every control whose change moves a stage's facts line or the run summary: each AA stage's duration, timestep and
//: neighbour list, and the CG legs' duration, timestep, neighbour list, step cap and the rest of their new settings --
//: a Verlet tolerance or coupling time changes no fact, but it is persisted and refreshed like the numbers it sits by.
const STAGE_SUMMARY_FIELDS = [
  ...AA_STAGES.flatMap(stage => [`aa_${stage}_ps`, `aa_${stage}_dt_fs`, `aa_${stage}_nstlist`]),
  'aa_minimization_steps', 'aa_minimization_emtol', 'aa_minimization_emstep',
  'cg_minimization_steps', 'cg_minimization_nstlist', 'cg_minimization_verlet_buffer_tolerance',
  'cg_equil_ps', 'cg_equil_dt_fs', 'cg_equil_nstlist', 'cg_equil_verlet_buffer_tolerance',
  'cg_equil_tau_t', 'cg_equil_tau_p', 'cg_equil_compressibility',
  'cg_equil_pcoupl', 'cg_equil_pcoupltype', 'cg_equil_ref_p',
  'cg_production_ps', 'cg_production_dt_fs', 'nstlist',
];

/** One stage control's number, or null when the control is absent or empty (the pdc form has none of these). */
function stageNumber(form, name) {
  const raw = form?.elements?.[name]?.value;
  const text = String(raw ?? '').trim();
  if (text === '') return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : null;
}

/** A number grouped as the approved design prints it: thousands separated by a space (`50 000`). */
const groupedNumber = number => number.toLocaleString('en-GB').replace(/,/g, ' ');

/**
 * Write each stage editor's facts line: its duration, timestep, the step count they imply and its neighbour-list
 * cadence -- or, for CG minimisation, its step cap and neighbour list. A collapsed stage still says what it holds. A
 * part whose control is empty is omitted, and a page with none of these elements (the pdc form) is answered without
 * touching anything.
 */
function syncStageSummaries(form) {
  if (!form) return;
  // AA minimisation: the reviewed profile's step cap, force tolerance and uphill step. Its facts line lets the
  // closed editor still state the three numbers a run would change.
  const minimization = document.getElementById('stage-aa-minimization-facts');
  if (minimization) {
    const steps = stageNumber(form, 'aa_minimization_steps');
    const emtol = stageNumber(form, 'aa_minimization_emtol');
    const emstep = stageNumber(form, 'aa_minimization_emstep');
    const parts = [];
    if (steps !== null) parts.push(`${groupedNumber(steps)} steps`);
    if (emtol !== null) parts.push(`${groupedNumber(emtol)} kJ/mol/nm`);
    if (emstep !== null) parts.push(`${groupedNumber(emstep)} nm`);
    minimization.textContent = parts.join(' · ');
  }
  for (const stage of AA_STAGES) {
    const host = document.getElementById(`stage-aa-${stage}-facts`);
    if (!host) continue;
    const ps = stageNumber(form, `aa_${stage}_ps`);
    const dt = stageNumber(form, `aa_${stage}_dt_fs`);
    const nstlist = stageNumber(form, `aa_${stage}_nstlist`);
    const parts = [];
    if (ps !== null) parts.push(`${groupedNumber(ps)} ps`);
    if (dt !== null) parts.push(`${groupedNumber(dt)} fs`);
    if (ps !== null && dt !== null && dt > 0) parts.push(`${groupedNumber(Math.round(ps / (dt / 1000)))} steps`);
    if (nstlist !== null) parts.push(`nstlist ${groupedNumber(nstlist)}`);
    host.textContent = parts.join(' · ');
  }
  for (const stage of CG_STAGES) {
    const host = document.getElementById(`${stage.host}-facts`);
    if (!host) continue;
    const ps = stageNumber(form, stage.ps);
    const dt = stageNumber(form, stage.dt);
    const steps = stageNumber(form, stage.steps);
    const nstlist = stageNumber(form, stage.nstlist);
    const parts = [];
    if (ps !== null) parts.push(`${groupedNumber(ps)} ps`);
    if (dt !== null) parts.push(`${groupedNumber(dt)} fs`);
    if (ps !== null && dt !== null && dt > 0) parts.push(`${groupedNumber(Math.round(ps / (dt / 1000)))} steps`);
    if (steps !== null) parts.push(`${groupedNumber(steps)} steps`);
    if (nstlist !== null) parts.push(`nstlist ${groupedNumber(nstlist)}`);
    host.textContent = parts.join(' · ');
  }
}

// The info buttons: one accessible control per setting the server sent help for, and no help text in this file or
// in the template. The button is focusable, `aria-describedby` names its tooltip, the tooltip shows on hover or
// keyboard focus (CSS) and on a click for touch, and Escape closes it. Attached per form, so a feature panel that
// mounts beside the engine's (or remounts after an import) still gets exactly one icon per setting. The server
// also sends each setting's original GROMACS option and its default (or blank rule); a later defaults answer
// rewrites the tooltip so changing run type keeps the default in step.
const HELP_ATTACHED = new WeakMap();
function attachedHelp(form) {
  let attached = HELP_ATTACHED.get(form);
  if (!attached) { attached = new Map(); HELP_ATTACHED.set(form, attached); }
  return attached;
}
function closeHelpTips() {
  document.querySelectorAll('.setting-tip.is-open').forEach(tip => tip.classList.remove('is-open'));
  const active = document.activeElement;
  if (active?.classList?.contains('info-btn')) active.blur();
}
export function attachHelpIcons(form, help, meta = {}) {
  if (!form || !help || typeof help !== 'object') return;
  const attached = attachedHelp(form);
  const labels = meta.options || {}, blanks = meta.blanks || {}, values = meta.values || {};
  for (const [name, text] of Object.entries(help)) {
    if (!text) continue;
    const lines = [];
    if (labels[name]) lines.push(labels[name]);
    if (values[name] !== undefined && values[name] !== null && values[name] !== '') {
      lines.push(`Default: ${values[name]}`);
    } else if (blanks[name]) {
      lines.push(`If blank: ${blanks[name]}`);
    }
    lines.push(text);
    const content = lines.join('\n');
    const existing = attached.get(name);
    if (existing) { existing.tip.textContent = content; continue; }
    const input = form.elements[name];
    const label = input?.closest?.('label');
    if (!label) continue;
    const wrap = document.createElement('span'); wrap.className = 'field-help';
    const button = document.createElement('button');
    button.type = 'button'; button.className = 'info-btn'; button.textContent = 'i';
    button.setAttribute('aria-label', `About ${input.name.replace(/_/g, ' ')}`);
    const tip = document.createElement('span');
    tip.className = 'setting-tip'; tip.id = `setting-help-${name}`; tip.setAttribute('role', 'tooltip');
    tip.textContent = content;
    button.setAttribute('aria-describedby', tip.id);
    button.addEventListener('click', event => {
      event.preventDefault(); event.stopPropagation();
      const wasOpen = tip.classList.contains('is-open');
      closeHelpTips();
      if (!wasOpen) tip.classList.add('is-open');
    });
    wrap.append(button, tip);
    const control = label.querySelector('.setting-control');
    if (control) control.before(wrap); else label.append(wrap);
    attached.set(name, {tip});
  }
}
document.addEventListener('keydown', event => { if (event.key === 'Escape') closeHelpTips(); });
document.addEventListener('click', event => { if (!event.target.closest?.('.field-help')) closeHelpTips(); });

// Owns the persisted run form, inherited settings, and readiness checks.
//
// The panel is chosen on first use, not here. A feature's extension module is a dynamic import `boot` starts before
// it creates the panels, so it may finish registering after this factory has returned; "registered before any panel
// mounts" is the promise, not "before any panel is created". Every method resolves the panel on its first call.
export function createNewRun({ selectTab, refreshJobs, refreshStorage }) {
  const context = { form: $('#run-form'), selectTab, refreshJobs, refreshStorage };
  // Which form this is decided by the workspace the page was opened in, not by what is on it. The template renders
  // one fieldset or the other, and neither is a subset of the other: a feature form has no `run_type` and no
  // parameterization select at all, so every AA statement below would throw on its first `form.elements.<name>`.
  // The extension is resolved here, above them, so the two panels cannot read each other's fields by accident.
  let panel = null;
  // The rendered workspace, not the URL: the front door `/` renders one without naming it in the path, so a path
  // segment would say "" there and build the engine form inside a feature's markup.
  const workspace = document.body.dataset.workspace || location.pathname.split('/').filter(Boolean)[0] || '';
  const resolve = () => panel || (panel = extensions.has(workspace)
    ? extensions.get(workspace).create(context)
    : createEngineNewRun(context));
  const delegate = name => (...args) => resolve()[name](...args);
  return { mount: delegate('mount'), cloneRun: delegate('cloneRun'), clearDeletedClone: delegate('clearDeletedClone'),
           setCloneSource: delegate('setCloneSource') };
}

// The engine's own panel: the persisted form of the single-molecule workspaces.
//
// Two run types, and one parameterization selector. A CG run consumes a model -- a saved mapping's revision, or the
// molecule's published Martini 3 reference -- and never fits one; an AA run publishes the reference such a fit is
// made against. The old combined type, the per-run method and the AA-reference picker are gone: the revision records
// the reference it was fitted to, so the form states it read-only and cannot point a model outside its ensemble.
function createEngineNewRun({ form, selectTab, refreshJobs, refreshStorage }) {
  //: The two run-type radios; form.elements.run_type is a RadioNodeList, which has a value but no options list.
  const runTypeInputs = [...form.querySelectorAll('input[name="run_type"]')];
  // The atomistic half's fields. They travel in a CG run too -- the adapter mirrors a few into the CG dialect and
  // records the rest as the reference's provenance -- but only an AA run shows them.
  // Each stage's duration, timestep, neighbour-list rebuild cadence and Verlet buffer tolerance. The timestep changes
  // the step count, not the duration; the stage editor's facts line states both. The thermostat (every stage) and,
  // where the stage couples pressure, the barostat are per stage; the hydrogen-mass factor is one for the whole run.
  const AA_COUPLING_FIELDS = [
    'aa_nvt_tcoupl','aa_nvt_tau_t',
    'aa_npt_tcoupl','aa_npt_tau_t','aa_npt_pcoupl','aa_npt_pcoupltype','aa_npt_tau_p','aa_npt_compressibility',
    'aa_production_tcoupl','aa_production_tau_t','aa_production_pcoupl','aa_production_pcoupltype',
    'aa_production_tau_p','aa_production_compressibility'];
  const AA_FIELDS = ['aa_nvt_ps','aa_npt_ps','aa_production_ps',
    'aa_nvt_dt_fs','aa_npt_dt_fs','aa_production_dt_fs',
    'aa_nvt_nstlist','aa_npt_nstlist','aa_production_nstlist',
    'aa_nvt_verlet_buffer_tolerance','aa_npt_verlet_buffer_tolerance','aa_production_verlet_buffer_tolerance',
    'mass_repartition_factor',...AA_COUPLING_FIELDS,
    'temperature_k','pressure_bar','output_interval_ps','box_nm','aa_seed','mdrun_ntomp','mdrun_ranks','mdrun_nb','mdrun_pme','constraints'];
  // The device, the checkpoint cadence and mdrun's log interval are settings of *this host and run*, not of the AA
  // reference a run inherits: they travel with a clone and through a preset, and they are never inherited from a
  // reference record.
  const GPU_FIELDS = ['mdrun_gpu','mdrun_cpt','mdrun_stepout'];
  // The execution additions and the box shape describe how this run executes and what box it builds. A CG-family
  // leg keeps the reviewed no-GPU-PME policy, so its dialect carries no PME scheme, FFT scheme or PME load tuning:
  // those controls are hidden for every non-AA run and for an AA run that picks a non-PME Coulomb type; the adapter
  // retires them if an old job or preset still names one.
  const RUN_FIELDS = ['box_shape','mdrun_pmefft','mdrun_update','mdrun_tunepme'];
  const CG_RUN_FIELDS = ['mdrun_update'];
  // The CG production options the Other run options fold offers. Each has a `SETTING_SPECS` bound and is written into
  // `cg-production-v1`; the equilibration leg keeps its own reviewed values. `nstxtcout` and `rlist` have no default,
  // so an empty control leaves GROMACS' own rule (the ps interval and the Verlet buffer) in force. The ten stage-leg
  // numbers are the editors' own fields; a reference and a composition post them too, because their adapters run the
  // same three legs.
  const CG_PRODUCTION_FIELDS = ['nstlog','nstenergy','nstxtcout','xtc_precision','nstcomm','nstlist',
    'verlet_buffer_tolerance','tau_t','tau_p','compressibility'];
  // One shared Nonbonded and constraints section, posted by each kind with the vocabulary its adapter advertises.
  // Both halves read the cut-offs, the Coulomb type and modifier and the two permittivity values; only the AA half
  // reads the LINCS iterations and only the CG half reads the reaction-field defaults. A revision run carries both
  // halves' keys; it runs only the CG half, so an AA-only key it never fills simply is not posted.
  const SHARED_AA_FIELDS = ['rlist','rcoulomb','rvdw','rvdw_switch','vdwtype','vdw_modifier',
    'coulombtype','coulomb_modifier','epsilon_r','epsilon_rf',
    'nsttcouple','nstpcouple','lincs_order','lincs_warnangle','lincs_iter'];
  const SHARED_CG_FIELDS = ['rlist','rcoulomb','rvdw','rvdw_switch','vdwtype','vdw_modifier',
    'coulombtype','coulomb_modifier','epsilon_r','epsilon_rf',
    'nsttcouple','nstpcouple','lincs_order','lincs_warnangle'];
  const CG_STAGE_FIELDS = ['cg_minimization_steps','cg_minimization_nstlist','cg_minimization_verlet_buffer_tolerance',
    'cg_equil_dt_fs','cg_equil_nstlist','cg_equil_verlet_buffer_tolerance','cg_equil_tau_t','cg_equil_tau_p',
    'cg_equil_compressibility','cg_production_dt_fs'];
  // The equilibration barostat is the revision kind's own: `cg.SETTING_SPECS`/`cg.CHOICE_SPECS` advertise it, and
  // `cg.mdp_values` writes it into that leg's MDP. The sugar adapter's literal tables and the composition's choice
  // table do not carry it, so the shared form keeps the three keys off those payloads and hides the controls.
  const CG_BAROSTAT_FIELDS = ['cg_equil_pcoupl','cg_equil_pcoupltype','cg_equil_ref_p'];
  const CG_FIELDS = ['cg_equil_ps','cg_production_ps','sasa_probe_nm','cg_seed',
    ...CG_PRODUCTION_FIELDS, ...CG_STAGE_FIELDS, ...CG_BAROSTAT_FIELDS, ...SHARED_CG_FIELDS];
  // The published sugar reference's own vocabulary (`validation ... sugar_cg.SETTING_SPECS`) plus the production and
  // stage-leg overrides its three legs run: a reference run advertises those, and none of the AA half's settings, so
  // the form posts only what that adapter reads.
  const REFERENCE_FIELDS = ['sugar_entry','cg_equil_ps','cg_production_ps','temperature_k','cg_seed',
    'output_interval_ps','mdrun_ntomp','mdrun_ranks','mdrun_gpu','mdrun_cpt','mdrun_stepout','mdrun_nb',
    ...CG_PRODUCTION_FIELDS, ...CG_STAGE_FIELDS, ...SHARED_CG_FIELDS];
  // A composition is a CG molecule with a *derived* model, so its settings are the CG dialect without the AA half's
  // durations, the sugar entry or the force field (`execution/adapters/composition.py:SETTING_SPECS`). The form posts
  // only these keys, and a `cg` preset fills the ones it carries.
  const COMPOSITION_FIELDS = ['cg_equil_ps','cg_production_ps','cg_seed','temperature_k','output_interval_ps',
    'mdrun_ntomp','mdrun_ranks','mdrun_gpu','mdrun_cpt','mdrun_stepout','mdrun_nb','mdrun_update',
    ...CG_PRODUCTION_FIELDS, ...CG_STAGE_FIELDS, ...SHARED_CG_FIELDS];
  // The topology choice is the AA leg's: a CG run consumes a reference that already ran.
  const AA_TOPOLOGY_FIELDS = ['vsite'];
  // The AA production leg's output cadence is the AA half's own: a CG run consumes an AA reference that already ran.
  const AA_PRODUCTION_CADENCE_FIELDS = ['aa_production_nstlog','aa_production_nstenergy','aa_production_nstxtcout',
    'aa_production_xtc_precision','aa_production_nstcomm'];
  const AA_ONLY_FIELDS = [...AA_FIELDS, 'aa_minimization_steps', 'aa_minimization_emtol', 'aa_minimization_emstep',
    ...GPU_FIELDS, ...RUN_FIELDS, 'salt_molar', 'force_field', ...AA_TOPOLOGY_FIELDS, ...SHARED_AA_FIELDS,
    ...AA_PRODUCTION_CADENCE_FIELDS];
  const REVISION_FIELDS = [...AA_FIELDS.filter(name => name !== 'mdrun_pme'), ...GPU_FIELDS, ...CG_RUN_FIELDS,
    ...CG_FIELDS, 'force_field', ...SHARED_AA_FIELDS];
  // Which controls each run type/kind shows. The hidden ones keep their values -- the payload is filtered by
  // `presetFields` rather than by visibility -- because a preset and a clone must not lose a setting to a toggle.
  const AA_SAMPLING = ['aa_nvt_ps','aa_npt_ps','aa_production_ps',
    'aa_nvt_dt_fs','aa_npt_dt_fs','aa_production_dt_fs',
    'aa_nvt_nstlist','aa_npt_nstlist','aa_production_nstlist',
    'aa_nvt_verlet_buffer_tolerance','aa_npt_verlet_buffer_tolerance','aa_production_verlet_buffer_tolerance',
    'constraints'];
  const AA_BUILD = ['pressure_bar','box_nm','box_shape','salt_molar','aa_seed'];
  const REFERENCE_HIDES = ['force_field','sasa_probe_nm'];
  const NO_STORED_COORDINATES = 'this parameterization records no starting coordinates; choose Re-map the AA reference';

  // Persist all controls, including hidden ones inherited from a preset. The run label is suggested until the reader
  // types one; a typed label is persisted and posted, a suggested one is neither.
  let labelEdited = !!storage.get('form', {}).label;
  function formValues() {
    const values = Object.fromEntries([...form.elements]
      .filter(el => el.name && !(el.type === 'radio' && !el.checked))
      .map(el => [el.name, el.value]));
    // Dropping a label nobody typed is what keeps a suggestion from becoming the reader's own value on reload.
    if (!labelEdited) delete values.label;
    return values;
  }

  // The clone ----------------------------------------------------------------------------------------------------
  let pendingModel = null, pendingApplied = false, modelTouched = false;
  function setCloneSource(id, message='') {
    form.elements.clone_of.value = id;
    setText($('#clone-notice'), message || (id ? `Cloning ${id}. Change settings below before starting.` : ''));
    $('#leave-clone').hidden = !id;
    storage.set('form', formValues());
  }
  async function validateCloneSource() {
    const id = form.elements.clone_of.value;
    if (!id) return true;
    try {
      const source = await api(`/api/jobs/${encodeURIComponent(id)}`);
      if (form.elements.clone_of.value !== id) return false;
      // The record names the model the run consumed. On a reloaded clone the reader never saw the source, so its
      // model is the one the form should show; a choice the reader made since outranks it (`modelTouched`).
      if (!modelTouched && !pendingModel) {
        pendingModel = source.parameterization
          || (source.mapping_candidate ? {kind: 'revision', mapping_candidate: source.mapping_candidate} : null);
      }
      return true;
    } catch (error) {
      if (form.elements.clone_of.value !== id) return false;
      if (error.status !== 404) throw error;
      setCloneSource('', `Clone source ${id} is no longer available. Your settings are kept; start a new run when ready.`);
      return false;
    }
  }
  $('#leave-clone').onclick = () => setCloneSource('', 'Your settings are kept for a new run.');

  // The molecule input check --------------------------------------------------------------------------------------
  let moleculeRecords = [];
  //: The saved compositions, as `/api/cg-models` lists them: CG molecules with a derived parameterization. They are
  //: selectable molecules here, and they have no `molecules/` folder, so nothing may inspect them as an AA source.
  let compositionRecords = [];
  const compositionFor = id => compositionRecords.find(record => record.molecule_id === id) || null;
  const selectedFamily = () => form.elements.molecule_family?.value || '';
  const moleculeRecordFor = (id, family = selectedFamily()) => moleculeRecords.find(record => record.id === id && (!family || record.family === family))
    || moleculeRecords.find(record => record.id === id) || null;
  // Which molecule's input block the reader left open. `showMolecule` re-renders on every molecule selection and
  // every readiness answer, so the open state is kept here rather than left to the <details> element.
  const inputsOpen = new Map();
  let inputsKey = '';
  $('#molecule-inputs')?.addEventListener('toggle', () => {
    if (inputsKey) inputsOpen.set(inputsKey, $('#molecule-inputs').open);
  });

  // The input check: one folded line whose summary carries the verdict and the molecule's facts, with the file
  // list, blockers and notes inside. Closed by default, and each molecule remembers the reader's own state.
  function showMolecule(record) {
    const details = $('#molecule-inputs'), status = $('#molecule-inputs-status'), panel = $('#molecule-details');
    if (!details || !status || !panel) return;
    inputsKey = record?.family ? `${record.family}/${record.id}` : (record?.id || '');
    const open = inputsOpen.get(inputsKey) ?? false;
    if (details.open !== open) details.open = open;
    details.querySelector('.status-dot').dataset.state = !record ? 'pending' : record.valid ? 'ok' : 'warn';
    status.replaceChildren();
    setText($('#run-molecule-summary'), record?.name || 'Select a molecule');
    if (!record) {
      const title = document.createElement('strong'); title.textContent = 'Select a molecule directory'; status.append(title);
      panel.textContent = 'Select an available molecule directory. Missing saved selections must be replaced explicitly.';
      syncVirtualSites(null);
      return;
    }
    const title = document.createElement('strong'); title.textContent = record.valid ? 'Input files consistent' : 'Input files need attention'; status.append(title);
    // Every valid molecule is an AA source, so the atomistic capability is the one both run types check.
    const issues = record.capabilities?.aa_only?.blockers || record.blockers || [];
    const facts = document.createElement('span'); facts.className = 'hint';
    facts.textContent = record.valid ? ` · ${record.atom_count} atoms · ${record.metadata.force_field} · water: ${record.metadata.water_model} · charge: ${record.metadata.net_charge}` : ` · ${issues[0] || record.path}`;
    status.append(facts);
    const list = document.createElement('ul');
    panel.replaceChildren(list);
    for (const name of Object.keys(record.sha256)) {
      const item = document.createElement('li'); item.textContent = `${name} · ${record.sha256[name] ? 'present' : 'missing or unreadable'}`; list.append(item);
    }
    for (const issue of issues) { const item = document.createElement('li'); item.textContent = issue; list.append(item); }
    if (record.inputs?.coordinate_format === 'pdb') {
      const note = document.createElement('p'); note.className = 'hint';
      note.textContent = 'PDB → GRO automatically before simulation. The original PDB is preserved.'; panel.append(note);
    }
    if (record.metadata?.generated) {
      const note = document.createElement('p'); note.className = 'hint';
      note.textContent = `metadata.json generated automatically. ${record.metadata.provenance}`; panel.append(note);
    }
    syncVirtualSites(record);
  }

  // MkVsites derivation: a read-only parameter report for the selected molecule. The panel is inside the folded
  // input check and keeps its last report while the same molecule is selected, so a readiness refresh does not wipe
  // what the reader just asked for.
  let vsiteMolecule = null;
  function syncVirtualSites(record) {
    const panel = $('#molecule-vsites');
    if (!panel) return;
    const id = record?.valid && record.kind !== 'cg' ? `${record.family}/${record.id}` : '';
    if (id !== vsiteMolecule) {
      vsiteMolecule = id;
      $('#vsite-report')?.replaceChildren();
      setText($('#vsite-status'), '');
    }
    panel.hidden = !id;
    const button = $('#derive-vsites');
    if (button) button.disabled = false;
  }
  function forceFieldText(report) {
    const ff = report.forcefield || {};
    const sections = [
      ['ffbonded.itp — constraints', 'constraints'],
      ['ffbonded.itp — angle constraints', 'angle_constraints'],
      ['ffnonbonded.itp — dummy masses', 'dummy_masses'],
      ['atomtypes.atp — dummy types', 'atomtypes'],
      ['aminoacids.vsd — constructions', 'vsd'],
    ];
    return sections.filter(([, key]) => (ff[key] || []).length)
      .map(([title, key]) => `# ${title}\n${ff[key].join('\n')}`).join('\n\n');
  }
  function renderVirtualSites(report) {
    const host = $('#vsite-report');
    if (!host) return;
    host.replaceChildren();
    const vsites = report.vsites || [], angles = report.angle_constraints || [], diagnostics = report.diagnostics || [];
    setText($('#vsite-status'), [
      plural(vsites.length, 'vsite type', 'vsite types'),
      plural(angles.length, 'OH angle constraint', 'OH angle constraints'),
      ...(diagnostics.length ? [plural(diagnostics.length, 'diagnostic', 'diagnostics')] : []),
    ].join(' · '));
    if (!vsites.length && !angles.length) {
      const message = document.createElement('p'); message.className = 'hint';
      message.textContent = 'No MkVsites construct was derivable from this topology.';
      host.append(message);
    } else {
      const snippets = document.createElement('details');
      const summary = document.createElement('summary'); summary.textContent = 'Force-field snippets';
      const pre = document.createElement('pre'); pre.textContent = forceFieldText(report);
      snippets.append(summary, pre); host.append(snippets);
    }
    if (diagnostics.length) {
      const details = document.createElement('details');
      const summary = document.createElement('summary'); summary.textContent = 'Diagnostics';
      const list = document.createElement('ul');
      for (const item of diagnostics) {
        const row = document.createElement('li');
        row.textContent = `${item.level || 'note'}: ${item.message || item}`;
        list.append(row);
      }
      details.append(summary, list); host.append(details);
    }
    const raw = document.createElement('details');
    const rawSummary = document.createElement('summary'); rawSummary.textContent = 'Raw report';
    const rawPre = document.createElement('pre'); rawPre.textContent = JSON.stringify(report, null, 2);
    raw.append(rawSummary, rawPre); host.append(raw);
  }
  $('#derive-vsites')?.addEventListener('click', async () => {
    const id = form.elements.molecule_id.value;
    const family = selectedFamily();
    const button = $('#derive-vsites');
    if (!id || !button) return;
    button.disabled = true;
    setText($('#vsite-status'), 'Deriving…');
    $('#vsite-report')?.replaceChildren();
    try {
      renderVirtualSites(await post(`/api/molecules/${encodeURIComponent(family)}/${encodeURIComponent(id)}/virtual-sites`, {}));
    } catch (error) {
      setText($('#vsite-status'), error.message);
    } finally {
      button.disabled = false;
    }
  });

  // A composition is a CG molecule, not a folder: it has no AA topology to check and no AA stage to run. The same
  // folded block reports that, in the place the reader looks for the input verdict.
  function showCompositionModel(model) {
    const details = $('#molecule-inputs'), status = $('#molecule-inputs-status'), panel = $('#molecule-details');
    if (!details || !status || !panel) return;
    inputsKey = 'composition:' + model.id;
    const open = inputsOpen.get(inputsKey) ?? false;
    if (details.open !== open) details.open = open;
    details.querySelector('.status-dot').dataset.state = 'ok';
    status.replaceChildren();
    setText($('#run-molecule-summary'), model.molecule_name || model.name || model.molecule_id);
    const title = document.createElement('strong'); title.textContent = 'No AA inputs: derived CG model';
    const facts = document.createElement('span'); facts.className = 'hint';
    facts.textContent = ` · ${model.molecule_name || model.name} · ${model.status || 'candidate-unvalidated'}`;
    status.append(title, facts);
    const note = document.createElement('p'); note.className = 'hint';
    const revision = model.parameterization?.revision ?? 0;
    note.textContent = revision
      ? `This run reads the composition's own immutable geometry and parameterization revision ${revision}. There is `
        + 'no AA stage, no mapping and no fit.'
      : "This run reads the composition's own immutable topology and coordinates. There is no AA "
        + 'stage, no mapping and no fit; the parameterization is derived from the recipe and the head reference.';
    panel.replaceChildren(note);
    syncVirtualSites(null);
  }

  // An imported CG model is attached to a catalogue molecule, but the run consumes its own topology and
  // coordinates, not the molecule's all-atom files. Say so where the input verdict normally stands.
  function showImportedModel(model) {
    const details = $('#molecule-inputs'), status = $('#molecule-inputs-status'), panel = $('#molecule-details');
    if (!details || !status || !panel) return;
    inputsKey = 'imported:' + model.id;
    const open = inputsOpen.get(inputsKey) ?? false;
    if (details.open !== open) details.open = open;
    details.querySelector('.status-dot').dataset.state = model.status === 'passed' ? 'ok' : 'warn';
    status.replaceChildren();
    setText($('#run-molecule-summary'), (moleculeRecordFor(form.elements.molecule_id.value)?.name)
      || form.elements.molecule_id.value);
    const title = document.createElement('strong');
    title.textContent = 'No AA inputs: imported CG model';
    const facts = document.createElement('span'); facts.className = 'hint';
    facts.textContent = ` · ${model.name} · ${model.status === 'passed' ? 'GROMACS preprocessing passed'
      : `GROMACS preprocessing ${model.status}`}`;
    status.append(title, facts);
    const note = document.createElement('p'); note.className = 'hint';
    note.textContent = "This run reads the imported model's own topology and coordinates. There is no AA stage, "
      + 'no mapping and no fit.';
    panel.replaceChildren(note);
    syncVirtualSites(null);
  }

  // The run label ------------------------------------------------------------------------------------------------
  //
  // `[molecule]-[AA|CG]-[length]ns-[YYYYMMDD]`, suggested until the reader types one. The length is the total
  // simulated time for the run: NVT + NPT + production for an AA run, equilibration + production for a CG run (the
  // published reference's own durations when that is the model), rounded to 0.1 ns and printed without a trailing
  // `.0`, which is the format the server's fallback uses for an empty label.
  const labelInput = form.elements.label;
  function localDate() {
    const now = new Date();
    return `${now.getFullYear()}${String(now.getMonth() + 1).padStart(2, '0')}${String(now.getDate()).padStart(2, '0')}`;
  }
  function labelLength() {
    const runType = form.elements.run_type.value, value = name => Number(form.elements[name]?.value);
    const ps = runType === 'aa_only' ? value('aa_nvt_ps') + value('aa_npt_ps') + value('aa_production_ps')
                                     : value('cg_equil_ps') + value('cg_production_ps');
    return Number.isFinite(ps) && ps > 0 ? Math.round(ps / 100) / 10 : null;
  }
  function suggestedLabel() {
    const id = form.elements.molecule_id.value;
    const model = compositionFor(id);
    const name = (model?.molecule_name || model?.name
      || moleculeRecords.find(record => record.id === id)?.name || id || '').trim().replace(/\s+/g, '-');
    if (!name) return '';
    const tag = form.elements.run_type.value === 'aa_only' ? 'AA' : 'CG';
    const length = labelLength();
    return [name, tag, ...(length == null ? [] : [`${length}ns`]), localDate()].join('-');
  }
  function updateSuggestedLabel() {
    if (labelEdited) return;
    const suggestion = suggestedLabel();
    if (suggestion) labelInput.value = suggestion;
  }
  labelInput?.addEventListener('input', () => { labelEdited = true; syncRunSummary(); });
  $('#suggest-label').onclick = () => { labelEdited = false; updateSuggestedLabel(); syncRunSummary(); storage.set('form', formValues()); };

  // The one model selector ---------------------------------------------------------------------------------------
  //
  // A CG run consumes one parameterization of the selected molecule -- a saved mapping's revision, or its published
  // Martini 3 reference. The options are grouped by mapping and carry each revision's engine and date, so one select
  // answers "which model, which revision". The route shapes are Auto Param. and Optimisation's own, so the panels
  // name the same models from the same answers.
  const parameterizationSelect = $('#run-parameterization');
  const startingSelect = $('#starting-coordinates');
  let modelCatalog = [], modelsGeneration = 0;
  const selectedModel = () => modelCatalog.find(model => model.key === parameterizationSelect?.value) || null;

  function optionKey(file, revision) {
    return revision === null || revision === undefined ? `draft:${file}` : `revision:${file}:${revision}`;
  }
  function hasCoordinates(revision) {
    return !!(revision?.coordinates && Array.isArray(revision.coordinates.files) && revision.coordinates.files.length);
  }
  /** The model a run record names, matched against what the catalogue holds. `null` when it is not offered. */
  function matchModel(catalog, wanted) {
    if (!wanted) return null;
    if (wanted.kind === 'reference') return catalog.find(model => model.kind === 'reference') || null;
    if (wanted.kind === 'composition') {
      return catalog.find(model => model.kind === 'composition'
        && model.id === (wanted.composition_id || wanted.id)) || null;
    }
    if (wanted.kind === 'imported') {
      return catalog.find(model => model.kind === 'imported'
        && model.id === (wanted.imported_id || wanted.id)) || null;
    }
    const file = wanted.mapping_candidate || wanted.mapping;
    const address = wanted.mapping;
    if (!file && !address) return null;
    const belongs = model => (file && model.file === file) || (address && model.address === address);
    const revision = wanted.revision == null ? null : Number(wanted.revision);
    return catalog.find(model => model.kind === 'revision' && belongs(model)
                                 && (revision === null ? model.current : model.revision === revision))
        || catalog.find(model => model.kind === 'draft' && belongs(model))
        || null;
  }
  /** What the select answers when nothing is chosen: the first mapping's current revision, else its draft, else the
   * published reference. It only reads -- a mount must never make a revision current. */
  function defaultModel(catalog) {
    return catalog.find(model => model.current) || catalog.find(model => model.kind === 'draft')
        || catalog.find(model => model.kind === 'reference')
        || catalog.find(model => model.kind === 'imported') || null;
  }

  async function loadParameterizations() {
    const generation = ++modelsGeneration;
    const molecule = form.elements.molecule_id.value;
    const family = selectedFamily();
    // The choice is captured before the options are replaced: a refresh of the same molecule must not move the
    // reader's selection back to the first mapping's current revision.
    const wanted = parameterizationSelect?.value || '';
    modelCatalog = [];
    if (!molecule) {
      parameterizationSelect?.replaceChildren(new Option('Select a molecule first', ''));
      applyModel();
      return;
    }
    // A composition's model is derived, not looked up in the mapping store: it is the one the catalog lists for this
    // CG molecule, so the selector has exactly one option and no fetch.
    const composition = compositionFor(molecule);
    if (composition) { fillCompositionModel(composition); return; }
    parameterizationSelect?.replaceChildren(new Option('Reading this molecule\'s parameterizations…', ''));
    let candidates = [];
    try {
      const mappingQuery = new URLSearchParams({view: 'summary', molecule_id: molecule});
      if (family) mappingQuery.set('molecule_family', family);
      const answer = await cachedApi('/api/mappings?' + mappingQuery, {maxAge: CATALOGUE_MAX_AGE});
      candidates = (answer.candidates || []).filter(candidate => !candidate.error && candidate.file);
    } catch (error) {
      candidates = [];
    }
    const records = new Map();
    await Promise.all(candidates.map(async candidate => {
      const query = new URLSearchParams();
      // The record's name is its address; the candidate hash is provenance.
      if (candidate.parameterization_name) query.set('name', candidate.parameterization_name);
      if (candidate.mapping_hash) query.set('mapping_hash', candidate.mapping_hash);
      if (![...query].length) { records.set(candidate.file, {revisions: []}); return; }
      try {
        records.set(candidate.file, await api('/api/bonded-parameterizations?' + query));
      } catch (error) {
        // The mapping is still offered; its option says the record could not be read rather than claiming a draft.
        records.set(candidate.file, {error: error.message, revisions: []});
      }
    }));
    let reference = null;
    try {
      // A 404 is "this molecule has no published entry", which is an answer and not a failure to report.
      const referenceQuery = family ? '?molecule_family=' + encodeURIComponent(family) : '';
      reference = (await cachedApi('/api/mappings/reference/' + encodeURIComponent(molecule) + referenceQuery,
                                   {maxAge: CATALOGUE_MAX_AGE}))?.model || null;
    } catch (error) {
      reference = null;
    }
    let imported = [];
    try {
      const importQuery = new URLSearchParams({molecule_id: molecule});
      if (family) importQuery.set('molecule_family', family);
      imported = (await cachedApi('/api/cg-imports?' + importQuery,
                                   {maxAge: CATALOGUE_MAX_AGE}))?.models || [];
    } catch (error) {
      imported = [];
    }
    if (generation !== modelsGeneration || molecule !== form.elements.molecule_id.value
        || family !== selectedFamily()) return;
    fillModels(candidates, records, reference, wanted, imported);
  }

  /** The composition's current parameterization: revision 0 (the derived model), or a stored later revision. */
  function fillCompositionModel(model) {
    const key = `composition:${model.id}`;
    const parameterization = model.parameterization || {};
    const revision = parameterization.revision ?? 0;
    const base = parameterization.base || (revision ? 'edited' : 'derived');
    const source = parameterization.source ? ` · ${parameterization.source}` : '';
    const head = model.head_molecule_id ? ` · links to ${model.head_molecule_id}` : '';
    const label = `${base} · revision ${revision} · composition recipe${source}${head}`;
    const group = document.createElement('optgroup');
    group.label = 'Derived composition';
    const option = new Option(label, key);
    option.dataset.kind = 'composition';
    option.dataset.coordinates = 'none';
    group.append(option);
    parameterizationSelect?.replaceChildren(group);
    modelCatalog = [{key, kind: 'composition', id: model.id, moleculeId: model.molecule_id,
                     name: model.molecule_name || model.name, model: parameterization,
                     head_molecule_id: model.head_molecule_id, current: true, hasCoordinates: false,
                     revisionRecord: null}];
    // A clone of a composition run names the same composition; a saved form names whichever model it recorded.
    const pending = matchModel(modelCatalog, pendingModel);
    if (pending) pendingApplied = true;
    if (parameterizationSelect) parameterizationSelect.value = key;
    pendingModel = null;
    applyModel();
  }

  function fillModels(candidates, records, reference, wanted = '', imported = []) {
    const catalog = [], groups = [];
    for (const candidate of candidates) {
      const record = records.get(candidate.file);
      const name = candidate.name || candidate.file;
      const revisions = [...(record?.revisions || [])].sort((first, second) => second.revision - first.revision);
      const current = record?.summary?.revision ?? null;
      const group = document.createElement('optgroup');
      group.label = name;
      if (revisions.length) {
        for (const item of revisions) {
          const option = new Option(`${name} · Revision ${item.revision} · `
            + `${item.revision === current ? 'current' : 'earlier'} · ${item.engine || 'fit'} · `
            + `${String(item.created_at || '').slice(0, 10) || 'no date recorded'}`, optionKey(candidate.file, item.revision));
          option.dataset.kind = 'revision';
          option.dataset.mapping = candidate.file;
          option.dataset.revision = String(item.revision);
          option.dataset.coordinates = hasCoordinates(item) ? 'stored' : 'none';
          catalog.push({key: option.value, kind: 'revision', file: candidate.file, name, revision: item.revision,
                        address: record?.summary?.name || candidate.parameterization_name || '',
                        current: item.revision === current, hasCoordinates: hasCoordinates(item), revisionRecord: item});
          group.append(option);
        }
      } else {
        const option = new Option(record?.error ? 'Revisions could not be read'
          : 'Draft mapping connectivity (no parameterization)', optionKey(candidate.file, null));
        option.dataset.kind = 'draft';
        option.dataset.mapping = candidate.file;
        option.dataset.coordinates = 'none';
        catalog.push({key: option.value, kind: 'draft', file: candidate.file, name, revision: null,
                      address: record?.summary?.name || candidate.parameterization_name || '',
                      current: false, hasCoordinates: false, revisionRecord: null});
        group.append(option);
      }
      groups.push(group);
    }
    if (reference) {
      const entry = reference.reference_entry || reference.molecule_id;
      const key = `reference:${reference.molecule_id || form.elements.molecule_id.value}`;
      const group = document.createElement('optgroup');
      group.label = 'Published Martini 3 reference';
      const option = new Option(`Martini 3 reference · ${entry}`, key);
      option.dataset.kind = 'reference';
      option.dataset.entry = entry;
      option.dataset.coordinates = 'none';
      catalog.push({key, kind: 'reference', file: reference.file, name: option.text, entry, revision: null,
                    current: false, hasCoordinates: false, revisionRecord: null, model: reference});
      group.append(option);
      groups.push(group);
    }
    if (imported.length) {
      const group = document.createElement('optgroup');
      group.label = 'Imported CG models';
      for (const record of imported) {
        const key = `imported:${record.id}`;
        const status = record.checks?.preprocess?.status || 'unchecked';
        const label = `${record.name} · imported CG · ${status === 'passed' ? 'preprocessing passed' : status}`;
        const option = new Option(label, key);
        option.dataset.kind = 'imported';
        option.dataset.imported = record.id;
        option.dataset.coordinates = 'own';
        catalog.push({key, kind: 'imported', id: record.id, name: record.name, moleculeId: record.molecule_id,
                      model: record, status: record.checks?.preprocess?.status || 'unchecked',
                      current: false, hasCoordinates: false, revisionRecord: null});
        group.append(option);
      }
      groups.push(group);
    }
    modelCatalog = catalog;
    if (!groups.length) {
      parameterizationSelect?.replaceChildren(new Option('No saved parameterization for this molecule', ''));
    } else {
      parameterizationSelect?.replaceChildren(...groups);
      const pending = matchModel(catalog, pendingModel);
      if (pending) pendingApplied = true;
      const restore = catalog.find(model => model.key === wanted) || pending || defaultModel(catalog);
      parameterizationSelect.value = restore ? restore.key : '';
    }
    pendingModel = null;
    applyModel();
  }

  /** The model's kind, which decides the defaults, the settings the form posts, and which fields it shows. */
  function currentKind() {
    if (form.elements.run_type.value === 'aa_only') return 'aa_only';
    const model = selectedModel();
    if (model?.kind === 'reference') return 'reference';
    if (model?.kind === 'composition') return 'composition';
    if (model?.kind === 'imported') return 'imported';
    return 'revision';
  }
  /** The `parameterization` object the payload and the readiness question both use, so they cannot disagree. */
  function parameterizationPayload() {
    const model = selectedModel();
    if (model?.kind === 'reference') return {kind: 'reference', sugar_entry: model.entry};
    if (model?.kind === 'composition') {
      // The revision is the model the panel showed: a run names it, so a later edit cannot change what this run
      // consumes. The catalogue's row carries the current revision; revision 0 is the derived model.
      return {kind: 'composition', composition_id: model.id,
              composition_revision: model.model?.revision ?? 0};
    }
    if (model?.kind === 'imported') return {kind: 'imported', imported_id: model.id};
    // The model is named by its record name; the saved candidate file stays beside it because the queue route
    // resolves the snapshot through the mapping store with it. A mapping with no record yet still has a name, so a
    // run records the model it consumed either way.
    return {kind: 'revision',
            mapping: model?.address || '',
            mapping_candidate: model?.file || '',
            revision: model?.revision ?? null,
            starting_coordinates: startingSelect?.value || 'stored'};
  }

  // The review's rows -------------------------------------------------------------------------------------------
  function describeAaSource() {
    if (form.elements.run_type.value === 'aa_only') return 'this run';
    const model = selectedModel();
    if (model?.kind === 'reference') return 'no AA stage';
    if (model?.kind === 'composition') return 'no AA stage';
    if (model?.kind === 'imported') return 'no AA stage';
    if (model?.kind !== 'revision') return 'no parameterization selected';
    // The revision records the run it was fitted against: the source is a fact of the model, not a form choice.
    const reference = model.revisionRecord?.aa_reference || {};
    if (!reference.run_id) return 'no AA reference recorded';
    const parts = [reference.run_id];
    if (reference.temperature_k != null) parts.push(`${reference.temperature_k} K`);
    if (reference.production_ns != null) parts.push(`${reference.production_ns} ns`);
    return parts.join(' · ');
  }
  function describeCoordinates() {
    if (form.elements.run_type.value === 'aa_only') return 'this run';
    const model = selectedModel();
    if (model?.kind === 'reference') return 'Mapped AA geometry';
    if (model?.kind === 'composition') return "the composition's own geometry";
    if (model?.kind === 'imported') return "the imported model's own coordinates";
    if (model?.kind === 'revision') return model.hasCoordinates ? `stored · revision ${model.revision}` : 're-map the AA reference';
    if (model?.kind === 'draft') return 'no parameterization';
    return '—';
  }
  function lengthSentence() {
    const toNs = value => {
      const ps = Number(value);
      return Number.isFinite(ps) ? Math.round(ps / 100) / 10 : null;
    };
    const total = labelLength();
    if (total == null) return '—';
    if (form.elements.run_type.value === 'aa_only') {
      const leg = name => toNs(form.elements[name]?.value);
      const [nvt, npt, production] = ['aa_nvt_ps', 'aa_npt_ps', 'aa_production_ps'].map(leg);
      return [nvt, npt, production].some(value => value == null) ? `${total} ns total`
        : `${total} ns total · ${nvt} ns NVT + ${npt} ns NPT + ${production} ns production`;
    }
    const equil = toNs(form.elements.cg_equil_ps?.value), production = toNs(form.elements.cg_production_ps?.value);
    return equil == null || production == null ? `${total} ns total`
      : `${total} ns total · ${equil} ns equilibration + ${production} ns production`;
  }
  function syncRunSummary() {
    const runType = form.elements.run_type.value, aaOnly = runType === 'aa_only';
    const model = selectedModel();
    const moleculeId = form.elements.molecule_id.value;
    const moleculeName = compositionFor(moleculeId)?.molecule_name
      || moleculeRecords.find(record => record.id === moleculeId)?.name || moleculeId || 'Select a molecule';
    setText($('#run-type-summary'), aaOnly ? 'AA run' : 'CG run');
    setText($('#run-molecule-summary'), moleculeName);
    setText($('#run-parameterization-summary'), aaOnly ? 'not needed'
      : model ? parameterizationSelect.selectedOptions?.[0]?.textContent?.trim() || model.key : 'Select a parameterization');
    setText($('#run-aa-summary'), describeAaSource());
    setText($('#run-coordinates-summary'), describeCoordinates());
    setText($('#run-length-summary'), lengthSentence());
    updateSuggestedLabel();
    setText($('#run-label-summary'), labelInput?.value || '');
  }

  // The starting-coordinate choice, and the AA source, are the revision kind's own --------------------------------
  function syncStartingCoordinates() {
    const field = $('#starting-coordinates-field');
    const model = selectedModel();
    const revisionKind = form.elements.run_type.value === 'cg' && model?.kind === 'revision';
    if (field) field.classList.toggle('hidden', !revisionKind);
    if (!revisionKind) return;
    const storedOption = startingSelect?.options[0];
    if (storedOption) {
      storedOption.textContent = model.hasCoordinates ? 'Stored with this parameterization · default'
        : 'Stored with this parameterization · no coordinates recorded';
      storedOption.disabled = !model.hasCoordinates;
    }
    // A revision that predates the coordinates record cannot start from it: the default moves to the choice that can
    // run rather than leaving Start blocked by a value the reader never picked.
    if (!model.hasCoordinates) startingSelect.value = 'remap';
    else if (!startingSelect.value) startingSelect.value = 'stored';
    renderStartingNote();
  }
  function renderStartingNote() {
    const note = $('#starting-coordinates-note');
    if (!note) return;
    const model = selectedModel();
    if (form.elements.run_type.value !== 'cg' || model?.kind !== 'revision') { note.textContent = ''; return; }
    if (!model.hasCoordinates) { note.textContent = NO_STORED_COORDINATES; return; }
    note.textContent = startingSelect.value === 'remap'
      ? `This run re-maps the AA reference the fit measured and produces the mapped trajectory; mapping-consistency and overlap analyses become available.`
      : `The fit saved its starting frame with revision ${model.revision}; this run starts from it without re-reading the AA trajectory.`;
  }

  // Which controls this run type and kind show ----------------------------------------------------------------
  function syncVisibility() {
    for (const input of runTypeInputs) input.closest('.mode-card')?.classList.toggle('is-selected', input.checked);
    const runType = form.elements.run_type.value, aaOnly = runType === 'aa_only';
    const kind = currentKind(), reference = !aaOnly && kind === 'reference';
    const composition = !aaOnly && kind === 'composition';
    const imported = !aaOnly && kind === 'imported';
    // A reference, a composition or an imported model carries its own topology and coordinates, so the AA-only
    // settings and the force-field choice (which none of those adapters advertises) are out of the form.
    const derived = reference || composition || imported;
    $('#cg-inputs').classList.toggle('hidden', aaOnly);
    $$('.cg-setting').forEach(label => label.classList.toggle('hidden', aaOnly));
    // The CG equilibration barostat is the revision adapter's vocabulary; a reference or composition run keeps the
    // controls in the document but out of the form, rather than posting a key its own normalizer refuses.
    $$('.revision-setting').forEach(label => label.classList.toggle('hidden', aaOnly || kind !== 'revision'));
    // The stage editors are the atomistic leg's own shells: a CG run consumes a reference that already ran and must
    // not show three empty AA stages.
    $$('.aa-setting').forEach(element => element.classList.toggle('hidden', !aaOnly));
    // The PME schemes are settings only while the run actually computes PME; a non-PME Coulomb type keeps them in
    // the document for presets and clones but out of the form, and the adapter retires them from the payload.
    const pme = String(form.elements.coulombtype?.value || 'pme').toLowerCase() === 'pme';
    $$('.pme-setting').forEach(element => element.classList.toggle('hidden', !aaOnly || !pme));
    const hidden = new Set();
    if (!aaOnly) AA_SAMPLING.forEach(name => hidden.add(name));
    if (!aaOnly) AA_BUILD.forEach(name => hidden.add(name));
    if (derived) REFERENCE_HIDES.forEach(name => hidden.add(name));
    for (const name of [...AA_SAMPLING, ...AA_BUILD, ...REFERENCE_HIDES]) {
      const label = form.elements[name]?.closest('label');
      if (label) label.classList.toggle('hidden', hidden.has(name));
    }
    const constraints = $('#new-constraints-group');
    if (constraints) constraints.classList.toggle('hidden', !aaOnly);

    setText($('#run-type-help'), aaOnly
      ? 'Standalone AA execution is selected. It publishes a reference a CG parameterization can later be fitted against; the CG model controls are not needed.'
      : composition
        ? 'CG-only run of a saved composition. Its model is derived from the tail recipe and the head reference terms; there is no AA stage, no fit and no AA reference distribution to score against.'
        : imported
          ? 'CG-only run of an imported ITP + GRO model. Its own topology and coordinates are simulated; there is no AA stage, mapping or fit and the assessment records skipped.'
        : reference
          ? 'CG-only run from the published Martini 3 sugar reference. The AA coordinates place the beads; there is no AA stage, mapping comparison or fit.'
          : 'A CG run consumes an existing parameterization of this molecule. It does not run an AA simulation; the parameterization names the AA reference it was fitted against.');
  }

  // A model change is a new run's model: its defaults, its coordinates, its review row and its readiness ----------
  let lastKind = null;
  function applyModel() {
    if (startingSelect) startingSelect.value = 'stored';
    const chosen = selectedModel();
    if (form.elements.run_type.value === 'cg' && chosen?.kind === 'imported') showImportedModel(chosen);
    else if (form.elements.run_type.value === 'cg' && chosen?.kind !== 'composition') {
      const record = moleculeRecordFor(form.elements.molecule_id.value);
      if (record) showMolecule(record);
    }
    syncModel();
  }
  function syncModel() {
    const kind = currentKind();
    const previous = lastKind;
    const changed = previous !== null && kind !== previous;
    lastKind = kind;
    syncVisibility();
    syncStartingCoordinates();
    syncRunSummary();
    syncStageSummaries(form);
    storage.set('form', formValues());
    // A kind change is new defaults. The mount's own call covers the kind the form opened on, and an equal request
    // shares that fetch; gating on `mounted` instead lost the change of a molecule chosen while the panel was still
    // mounting, leaving the opened kind's defaults in place.
    if (changed || kind === 'reference' || previous === 'reference') {
      loadStageDefaults(kind === 'reference' || previous === 'reference')
        .catch(error => setText($('#defaults-source'), error.message));
    }
    refreshReadiness();
  }
  parameterizationSelect?.addEventListener('change', () => { modelTouched = true; applyModel(); });
  startingSelect?.addEventListener('change', () => {
    renderStartingNote();
    syncRunSummary();
    refreshReadiness();
    storage.set('form', formValues());
  });

  // The run type's own defaults: the durations and choices the run is stamped with.
  async function loadStageDefaults(force = false) {
    const runType = form.elements.run_type.value;
    const kind = currentKind();
    const query = new URLSearchParams({run_type: runType});
    // The reference and composition kinds are different adapters with different defaults; the revision kind's are
    // already `cg`'s. `/api/defaults` reads this before a payload exists.
    if (runType === 'cg' && (kind === 'reference' || kind === 'composition' || kind === 'imported')) query.set('parameterization_kind', kind);
    const result = await cachedApi('/api/defaults?' + query);
    // The answer is dropped if the form now asks about another run type or kind: both decide which values it holds.
    if (runType !== form.elements.run_type.value || kind !== currentKind()) return;
    stageDefaults = result;
    fillForceFields(result.force_fields);
    applySettingConstraints(result);
    attachHelpIcons(form, result.help, {options: result.setting_options,
      blanks: result.setting_blanks, values: result.values});
    for (const [field, value] of Object.entries(result.values)) {
      const input = form.elements[field];
      // A select always holds *some* value (its first option), so it is filled by kind too unless the reader, a
      // preset or a clone has already stated one. Otherwise a shared choice whose reviewed value is not the first
      // option would keep the first option's value and post it.
      if (input && (force || (input.dataset.touched !== '1'
          && (!input.value || input.tagName === 'SELECT')))) input.value = value;
    }
    setText($('#defaults-source'), 'Defaults from ' + Object.values(stageDefaults.sources).join(' · '));
    syncForceFields();
    syncVisibility();
    syncStageSummaries(form);
    syncRunSummary();
    storage.set('form', formValues());
  }

  // The molecule picker -----------------------------------------------------------------------------------------
  function renderMoleculeList(preferred = '') {
    const select = form.elements.molecule_id;
    const family = selectedFamily();
    // This form builds an AA reference or a CG model. A CG-only molecule folder (`kind: 'cg'`) is a pdc detergent,
    // and offering it here would offer a run no adapter accepts.
    const atomistic = moleculeRecords.filter(record => record.kind !== 'cg' && (!family || record.family === family));
    select.replaceChildren(new Option('Select a molecule directory', ''));
    for (const record of atomistic) select.append(new Option(`${record.name} · ${record.path}${record.valid ? '' : ' · needs attention'}`, record.id));
    if (compositionRecords.length) {
      const group = document.createElement('optgroup');
      group.label = 'CG molecules · composition';
      for (const model of compositionRecords) {
        group.append(new Option(`${model.molecule_name || model.name} · composition · ${model.status || 'candidate-unvalidated'}`,
                                model.molecule_id));
      }
      select.append(group);
    }
    const has = value => [...select.options].some(option => option.value === value);
    if (preferred && has(preferred)) select.value = preferred;
    else if (atomistic.length) select.value = atomistic[0].id;
    else if (compositionRecords.length) select.value = compositionRecords[0].molecule_id;
    else if (preferred) { select.append(new Option(`Unavailable directory · ${preferred}`, preferred)); select.value = preferred; }
    else select.value = '';
  }
  async function loadMolecules() {
    const select = form.elements.molecule_id;
    const familySelect = form.elements.molecule_family || $('#molecule-family');
    ++readinessGeneration; syncStartButtons();
    const chosen = select.value || savedForm?.molecule_id || savedForm?.detergent || 'DDM';
    const result = await guarded('molecules', () => cachedApi('/api/molecules', {maxAge: CATALOGUE_MAX_AGE}));
    if (result === DROP) return;
    moleculeRecords = result.molecules;
    // A saved composition is a CG molecule with a derived parameterization. It is offered here as a molecule -- the
    // CG run dispatches to the composition adapter -- and it is not an `molecules/` folder, so it stays out of the
    // atomistic list below.
    try {
      const answer = await cachedApi('/api/cg-models?view=summary', {maxAge: CATALOGUE_MAX_AGE});
      compositionRecords = (answer.models || []).filter(model => model.kind === 'composition' && model.parameterization);
    } catch (error) { compositionRecords = []; }
    const families = (result.families || []).length ? result.families
      : [...new Set(moleculeRecords.filter(record => record.kind !== 'cg' && record.family)
        .map(record => record.family))];
    if (familySelect) {
      const previousFamily = familySelect.value;
      familySelect.replaceChildren(...(families.length
        ? families.map(family => new Option(family, family))
        : [new Option('No parametrization family available', '')]));
      let chosenFamily = (families.includes(previousFamily) ? previousFamily : '') || savedForm?.molecule_family;
      if (!families.includes(chosenFamily)) {
        chosenFamily = moleculeRecords.find(record => record.id === chosen)?.family || families[0] || '';
      }
      familySelect.value = families.includes(chosenFamily) ? chosenFamily : '';
    }
    renderMoleculeList(chosen);
    const model = compositionFor(select.value);
    if (model) showCompositionModel(model); else showMolecule(moleculeRecordFor(select.value));
    form.elements.detergent.value = select.value;
    syncForceFields();
  }
  async function updateMolecule() {
    const id = form.elements.molecule_id.value;
    const record = moleculeRecordFor(id);
    const model = compositionFor(id);
    form.elements.detergent.value = record?.id || model?.molecule_id || '';
    if (model) showCompositionModel(model); else showMolecule(record);
    // The label names the molecule, so it is refreshed before the parameterization fetch rather than after it.
    syncRunSummary();
    syncForceFields();
    try { await loadParameterizations(); }
    catch (error) { setText($('#readiness'), error.message); }
    storage.set('form', formValues());
    refreshReadiness();
  }
  $('#refresh-molecules').onclick = () => {
    invalidateResource('/api/molecules');
    invalidateResource('/api/mappings');
    // A saved composition is offered here as a CG molecule, so refreshing this picker reads that catalogue too.
    invalidateResource('/api/cg-models');
    // Imported CG models are attached to catalogue molecules and listed with the molecule's parameterizations.
    invalidateResource('/api/cg-imports');
    mount().catch(error => setText($('#molecule-details'), error.message));
  };
  form.elements.molecule_id.addEventListener('change', updateMolecule);
  form.elements.molecule_family?.addEventListener('change', async () => {
    renderMoleculeList(form.elements.molecule_id.value);
    syncForceFields();
    await updateMolecule();
  });

  // The run type's own switch, and its presets ---------------------------------------------------------------
  async function syncRunType(forceDefaults = false) {
    // A composition is a CG molecule only. Switching to an AA run while one is selected would queue an atomistic
    // run for an id that no `molecules/` folder has, so the picker moves to an atomistic molecule first.
    if (form.elements.run_type.value === 'aa_only' && compositionFor(form.elements.molecule_id.value)) {
      const first = moleculeRecords.find(record => record.kind !== 'cg' && record.family === selectedFamily())
        || moleculeRecords.find(record => record.kind !== 'cg');
      if (first?.family && form.elements.molecule_family) {
        form.elements.molecule_family.value = first.family;
        renderMoleculeList(first.id);
      }
      form.elements.molecule_id.value = first?.id || '';
      await updateMolecule();
    }
    const kind = currentKind();
    const previous = lastKind;
    lastKind = kind;
    syncVisibility();
    syncStartingCoordinates();
    syncRunSummary();
    syncStageSummaries(form);
    storage.set('form', formValues());
    // The reference kind is the published sugar run: its durations are that adapter's, so entering or leaving it
    // replaces the durations the form was showing. AA and CG share their own fields, so switching between them keeps
    // the reader's values, which is what the AA half of a CG run is filled from.
    const force = forceDefaults || kind === 'reference' || previous === 'reference';
    // A switch made while the panel is still mounting is still a new run type: fetch its defaults now and let the
    // run-type guard in `loadStageDefaults` drop the older answer, rather than leaving the first kind's values.
    if (force || mounted || mounting) {
      loadStageDefaults(force)
        .then(() => applyDefaultPreset())
        .catch(error => setText($('#defaults-source'), error.message));
    }
    refreshReadiness();
  }
  for (const input of runTypeInputs) input.addEventListener('change', () => syncRunType());
  // A Coulomb type change decides whether the PME scheme controls apply, so their visibility follows it at once.
  form.elements.coulombtype?.addEventListener('change', () => syncVisibility());

  // The GPU device control: the host's options, and the note about a busy device.
  const gpuDevice = createGpuDevice({
    select: $('#run-gpu-device'),
    note: $('#run-gpu-note'),
    ranks: () => form.elements.mdrun_ranks?.value,
    saved: () => storage.get('form', {}).mdrun_gpu,
    onChange: () => syncStartButtons(),
  });
  form.elements.mdrun_ranks?.addEventListener('input', () => gpuDevice.refresh());

  let stageDefaults;
  let forceFieldEntries = [];
  // The force fields come from the registry, so the panel offers what the server can actually run rather than a copy
  // of the list held here. Choosing a parametrization family narrows the list to that family's force fields; choosing
  // one moves the temperature to the value that entry's parameterisation assumes.
  function syncForceFields() {
    const select = form.elements.force_field;
    if (!select || !forceFieldEntries.length) return;
    const family = selectedFamily();
    const record = moleculeRecordFor(form.elements.molecule_id.value);
    const inFamily = forceFieldEntries.filter(entry => !family || (entry.families || []).includes(family));
    const entries = inFamily.length ? inFamily : forceFieldEntries;
    const previous = select.value;
    const metadataField = String(record?.metadata?.force_field || '').replace(/\.ff$/, '');
    const allowed = new Set(entries.map(entry => entry.name));
    let chosen = allowed.has(previous) ? previous
      : (allowed.has(metadataField) ? metadataField
        : (allowed.has(stageDefaults?.values?.force_field) ? stageDefaults.values.force_field : entries[0].name));
    select.replaceChildren(...entries.map(entry =>
      new Option(`${entry.label} · ${entry.temperature_k} K · ${String(entry.water).toUpperCase()}`, entry.name)));
    select.value = chosen;
    const entry = entries.find(candidate => candidate.name === chosen);
    if (entry && chosen !== previous) form.elements.temperature_k.value = entry.temperature_k;
    select.onchange = () => {
      const selected = entries.find(candidate => candidate.name === select.value);
      if (selected) form.elements.temperature_k.value = selected.temperature_k;
      syncRunSummary(); refreshReadiness(); storage.set('form', formValues());
    };
  }
  function fillForceFields(entries) {
    if (!Array.isArray(entries) || !entries.length) return;
    forceFieldEntries = entries;
    syncForceFields();
  }
  // The server's published bounds and options are the one copy of the form's constraints. Existing options keep
  // their human labels; an empty option stays because blank means "use the reviewed default", not a setting value.
  function applySettingConstraints(result) {
    for (const [name, spec] of Object.entries(result.setting_bounds || {})) {
      const input = form.elements[name];
      if (!input || input.type !== 'number') continue;
      if (spec.min != null) input.min = spec.min;
      if (spec.max != null) input.max = spec.max;
      else input.removeAttribute('max');
    }
    for (const [name, options] of Object.entries(result.setting_choices || {})) {
      if (name === 'force_field') continue;
      const select = form.elements[name];
      if (!select || select.tagName !== 'SELECT' || !Array.isArray(options) || !options.length) continue;
      const allowed = new Set(options.map(String));
      const labels = new Map([...select.options].map(option => [option.value, option.textContent]));
      const keepBlank = [...select.options].some(option => option.value === '');
      const chosen = select.value;
      select.replaceChildren(
        ...(keepBlank ? [new Option(labels.get('') || 'Default', '')] : []),
        ...options.map(value => new Option(labels.get(String(value)) || String(value), String(value))));
      select.value = allowed.has(chosen) ? chosen : (keepBlank ? '' : String(options[0]));
    }
  }
  // The run type is one radio group now: a saved value selects the matching card, and every other named control keeps
  // the one-value path it always had.
  const savedForm = storage.get('form', {});
  for (const input of [...form.elements].filter(el => el.name)) {
    if (savedForm[input.name] !== undefined) {
      if (input.type === 'radio') input.checked = input.value === String(savedForm[input.name]);
      else { input.value = savedForm[input.name]; input.dataset.touched = '1'; }
    }
    if (input.type === 'radio') {
      input.addEventListener('change', () => storage.set('form', formValues()));
    } else {
      input.addEventListener('input', () => { input.dataset.touched = '1'; storage.set('form', formValues()); });
    }
  }
  // A collapsed stage still says what it holds: the facts line follows its duration, timestep, neighbour list and
  // (CG minimisation) step cap, and the first paint states the restored numbers before `/api/defaults` answers. The
  // summary and the stored form move with it, so a stage number is persisted like any other setting.
  for (const name of STAGE_SUMMARY_FIELDS) {
    form.elements[name]?.addEventListener('input', () => {
      syncStageSummaries(form); syncRunSummary(); storage.set('form', formValues());
    });
  }
  syncStageSummaries(form);
  // A form saved before the split names the retired `aa_cg` (or `sugar_cg`/`cg_composition`). The select has no such
  // option, so it reads ""; the CG run is the one that kept that workflow.
  if (!runTypeInputs.some(input => input.value === form.elements.run_type.value)) {
    const fallback = runTypeInputs.find(input => input.value === 'cg') || runTypeInputs[0];
    if (fallback) fallback.checked = true;
  }

  // Named stage-setting presets ----------------------------------------------------------------------------------
  //
  // The store is the workspace's (`models/setting_presets.py`, `/api/setting-presets`). A preset is the numeric and
  // choice settings of one run type: loading one never changes the molecule, the parameterization or the label. A
  // clone outranks the run type's default, which `applyDefaultPreset` honours.
  let presets = [], appliedPreset = null, presetsGeneration = 0;
  function presetFields(runType = form.elements.run_type.value, kind = currentKind()) {
    if (runType === 'aa_only') return AA_ONLY_FIELDS;
    if (kind === 'reference') return REFERENCE_FIELDS;
    if (kind === 'composition' || kind === 'imported') return COMPOSITION_FIELDS;
    return REVISION_FIELDS;
  }
  function currentStageSettings() {
    const settings = {};
    for (const key of presetFields()) {
      if (key === 'sugar_entry') {
        const model = selectedModel();
        if (model?.kind === 'reference' && model.entry) settings.sugar_entry = model.entry;
        continue;
      }
      const control = form.elements[key];
      if (!control || control.value === '' || control.value == null) continue;
      settings[key] = control.value;
    }
    return settings;
  }
  function renderPresetMarker() {
    const isDefault = !!presets.find(preset => preset.id === appliedPreset?.id)?.is_default;
    setText($('#preset-marker'), appliedPreset ? `Applied preset: ${appliedPreset.name}${isDefault ? ' · default' : ''}` : '');
    setText($('#run-preset-summary'), appliedPreset ? `${appliedPreset.name}${isDefault ? ' · default' : ''}` : 'Profile defaults');
  }
  function renderPresetOptions() {
    const select = $('#preset-select'), chosen = appliedPreset?.id || '';
    select.replaceChildren(new Option('Profile defaults (no preset)', ''));
    for (const preset of presets) select.append(new Option(`${preset.name}${preset.is_default ? ' · default' : ''}`, preset.id));
    select.value = presets.some(preset => preset.id === chosen) ? chosen : '';
    if (!select.value) appliedPreset = null;
    renderPresetMarker();
  }
  async function loadPresets(runType = form.elements.run_type.value) {
    const generation = ++presetsGeneration;
    try {
      const answer = await api('/api/setting-presets?' + new URLSearchParams({run_type: runType}));
      if (generation !== presetsGeneration || runType !== form.elements.run_type.value) return null;
      presets = answer.presets || [];
      renderPresetOptions();
      return answer;
    } catch (error) { notice(error.message); return null; }
  }
  /** Fill the stage settings from a preset. The select and a reference's entry are the model's, not a preset's. */
  function applyPreset(preset) {
    const settings = preset?.settings || {};
    for (const key of presetFields()) {
      if (key === 'sugar_entry') continue;
      const control = form.elements[key];
      if (!control || control.disabled) continue;
      if (!(key in settings)) {
        // A preset saved before the topology choice existed does not name a virtual-site build; state the all-atom
        // default instead of inheriting whatever the reader last selected. An inherited vsite plus this preset's
        // `mdrun_update=gpu` is exactly the combination GROMACS refuses for pdb2gmx vsite topologies.
        if (key === 'vsite') control.value = 'none';
        continue;
      }
      // A stored value the form cannot offer -- a GPU this host lost -- is skipped rather than blanking the control.
      if (control.tagName === 'SELECT' && ![...control.options].some(option => option.value === String(settings[key]))) continue;
      control.value = settings[key];
      control.dataset.touched = '1';
    }
    appliedPreset = {id: preset.id, name: preset.name};
    const select = $('#preset-select');
    if ([...select.options].some(option => option.value === preset.id)) select.value = preset.id;
    renderPresetMarker();
    gpuDevice.refresh();
    syncVisibility();
    syncStageSummaries(form);
    syncRunSummary();
    // A preset changes stage settings, not the inputs readiness asks about (molecule, run type, tool availability),
    // so re-asking would only disable Start for a round trip and swallow a click made while the preset was loading.
    // The queue route validates the settings themselves, and the submit finally re-checks readiness.
    storage.set('form', formValues());
  }
  /** Apply the run type's default on mount and on a run-type change. A clone's own settings outrank it. */
  async function applyDefaultPreset() {
    const answer = await loadPresets();
    if (!answer) return;
    if (form.elements.clone_of.value) return;
    const preset = (answer.presets || []).find(item => item.id === answer.default);
    if (!preset) { appliedPreset = null; renderPresetMarker(); return; }
    applyPreset(preset);
  }
  $('#preset-load').onclick = () => {
    const preset = presets.find(item => item.id === $('#preset-select').value);
    if (preset) applyPreset(preset);
  };
  $('#preset-save').onclick = async () => {
    const runType = form.elements.run_type.value;
    const selected = presets.find(item => item.id === $('#preset-select').value);
    const name = window.prompt('Name this preset', selected?.name || '');
    if (name === null) return;
    if (!name.trim()) { notice('A preset needs a name.'); return; }
    try {
      // The kind is the dialect the settings are written in: the CG run type serves three, and the reference one
      // carries a sugar entry the revision dialect refuses.
      const answer = await post('/api/setting-presets', {name: name.trim(), run_type: runType,
        kind: currentKind(), settings: currentStageSettings()});
      appliedPreset = {id: answer.preset.id, name: answer.preset.name};
      await loadPresets(runType);
      notice(`Preset ${answer.preset.name} saved.`);
    } catch (error) { notice(error.message); }
  };
  $('#preset-default').onclick = async () => {
    const preset = presets.find(item => item.id === $('#preset-select').value);
    if (!preset) { notice('Select a preset to make it the default.'); return; }
    try {
      await api(`/api/setting-presets/${encodeURIComponent(preset.id)}`,
        {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({is_default: true})});
      await loadPresets(form.elements.run_type.value);
      notice(`${preset.name} is the ${form.elements.run_type.value} default.`);
    } catch (error) { notice(error.message); }
  };
  $('#preset-delete').onclick = async () => {
    const preset = presets.find(item => item.id === $('#preset-select').value);
    if (!preset) { notice('Select a preset to delete.'); return; }
    if (!window.confirm(`Delete the preset “${preset.name}”?`)) return;
    try {
      await api(`/api/setting-presets/${encodeURIComponent(preset.id)}`, {method: 'DELETE'});
      if (appliedPreset?.id === preset.id) appliedPreset = null;
      await loadPresets(form.elements.run_type.value);
      notice(`Preset ${preset.name} deleted.`);
    } catch (error) { notice(error.message); }
  };

  let defaultsLoading;
  setText($('#clone-notice'), form.elements.clone_of.value ? `Cloning ${form.elements.clone_of.value}. Change settings below before starting.` : '');
  $('#leave-clone').hidden = !form.elements.clone_of.value;
  for (const button of $$('.use-default')) button.addEventListener('click', async () => {
    try {
      defaultsLoading ||= loadStageDefaults(); await defaultsLoading; defaultsLoading = null;
      const field = button.dataset.field;
      const input = form.elements[field];
      if (input && stageDefaults.values[field] !== undefined) input.value = stageDefaults.values[field];
      // A field whose reviewed rule is "no line" (a coupling interval, and the AA LINCS numbers) has no value to
      // restore; the button clears it instead, which is what leaves GROMACS' own default in force.
      else if (input?.hasAttribute('data-clear-default')) input.value = '';
      gpuDevice.refresh();
      syncStageSummaries(form);
      syncRunSummary(); refreshReadiness();
      storage.set('form', formValues());
    } catch (error) { notice(error.message); }
  });
  // A seed is generated, not defaulted: an integer from 1 through today's date, which is the one value a default
  // cannot supply. The generic `.use-default` handler stays off these two buttons; they carry no such class.
  function generateSeed(button, field) {
    button?.addEventListener('click', () => {
      const input = form.elements[field];
      if (!input) return;
      input.value = String(1 + Math.floor(Math.random() * Number(localDate())));
      syncRunSummary(); refreshReadiness(); storage.set('form', formValues());
    });
  }
  generateSeed($('#generate-aa-seed'), 'aa_seed');
  generateSeed($('#generate-cg-seed'), 'cg_seed');

  // Preview -------------------------------------------------------------------------------------------------------
  //
  // The server owns the scene and the cell: atom positions recentred exactly as editconf -c does, or the selected
  // revision's stored mapped frame, plus the box vectors. The browser only turns nanometres into NGL's Angstroms and
  // draws; it does not restate the cell geometry, the cut-off rule or the stored-frame lookup. Warnings are the
  // server's sentences and are the only preview result that holds a launch button.
  const previewViewer = form.querySelector('.run-preview-viewer');
  const previewMessage = form.querySelector('.run-preview-message');
  const previewBadge = form.querySelector('.run-preview-box');
  const previewWarning = form.querySelector('.run-preview-warning');
  const previewWarningText = form.querySelector('.run-preview-warning-text');
  const previewFact = form.querySelector('.run-preview-fact');
  const previewNote = form.querySelector('.run-preview-note');
  const previewLegend = form.querySelector('.run-preview-legend-host');
  const previewCells = () => [...form.querySelectorAll('.run-preview-cell')];
  const PREVIEW_BEAD_SCALE = 0.3;
  const SHAPE_LABELS = {
    cubic: 'cube',
    dodecahedron: 'rhombic dodecahedron',
    'dodecahedron-hexagon': 'rhombic dodecahedron (xy-hexagon)',
    octahedron: 'truncated octahedron',
    rectangular: 'rectangular cell',
    triclinic: 'triclinic cell',
  };
  const ELEMENT_COLOURS = {C: '#8a949e', H: '#e7e9ec', O: '#d9483b', N: '#4b6fd6', S: '#c8b400', P: '#e08a00'};
  const ELEMENT_NAMES = {C: 'carbon', H: 'hydrogen', O: 'oxygen', N: 'nitrogen', S: 'sulfur', P: 'phosphorus'};
  let previewGeneration = 0, previewTimer = 0, previewController = null, previewStage = null, previewDraw = 0;
  //: The last preview's blocking sentences. Kept apart from the readiness answer because readiness is about inputs and
  //: tools, while this is about the cell the inputs would build; both gates hold the same launch buttons.
  let previewBlockers = [];

  const number = value => (Number.isFinite(Number(value)) ? Number(value) : null);
  const previewNumber = (value, digits = 2) => {
    const parsed = number(value);
    return parsed === null ? '—' : String(Number(parsed.toFixed(digits)));
  };
  function shapeLabel(shape) { return SHAPE_LABELS[shape] || 'cell'; }
  function boxSummary(box) {
    if (!box) return '—';
    const d = number(box.minimum_image_nm ?? box.edge_nm);
    const shape = shapeLabel(box.shape);
    if (box.shape === 'rectangular' && Array.isArray(box.lengths_nm)) {
      return box.lengths_nm.map(value => previewNumber(value)).join(' × ') + ' nm rectangular cell';
    }
    return (d === null ? 'cell' : `d ${previewNumber(d)} nm`) + ' ' + shape;
  }
  function showPreviewMessage(message) {
    if (previewMessage) {
      previewMessage.hidden = !message;
      if (message) setText(previewMessage, message);
    }
    if (message && previewBadge) setText(previewBadge, '—');
  }
  function fillLegend(scene) {
    if (!previewLegend) return;
    if (scene?.kind === 'beads') { renderBeadLegend(previewLegend); return; }
    const elements = [...new Set((scene?.elements || []).map(element => String(element).toUpperCase()).filter(Boolean))];
    if (!elements.length) { previewLegend.replaceChildren(); return; }
    const list = document.createElement('ul');
    list.className = 'bead-legend-list';
    for (const element of elements) {
      const item = document.createElement('li');
      const swatch = document.createElement('span');
      swatch.className = 'swatch';
      swatch.style.backgroundColor = ELEMENT_COLOURS[element] || '#8a949e';
      if (element === 'H') swatch.style.border = '1px solid var(--rule-strong)';
      const label = document.createElement('span');
      label.textContent = ELEMENT_NAMES[element] || element;
      item.append(swatch, label);
      list.append(item);
    }
    previewLegend.replaceChildren(list);
  }
  function fillFacts(data) {
    const scene = data.scene || {};
    const box = data.box || {};
    const solute = data.solute || {};
    const name = solute.molecule_id || form.elements.molecule_id.value || 'molecule';
    const count = scene.kind === 'beads'
      ? `${Number(scene.bead_count || 0).toLocaleString()} CG beads`
      : `${Number(scene.atom_count || 0).toLocaleString()} atoms`;
    const spans = Array.isArray(scene.span_nm) ? scene.span_nm.map(value => previewNumber(value)).join(' × ') : '—';
    if (previewBadge) {
      const d = number(box.minimum_image_nm ?? box.edge_nm);
      setText(previewBadge, box.shape === 'rectangular' && Array.isArray(box.lengths_nm)
        ? `box ${box.lengths_nm.map(value => previewNumber(value)).join(' × ')} nm`
        : `box d = ${previewNumber(d)} nm`);
    }
    if (previewFact) setText(previewFact, `${name} · ${count} · spans ${spans} nm · ${boxSummary(box)}`);
    for (const cell of previewCells()) setText(cell, boxSummary(box));
    if (previewNote) {
      const base = scene.kind === 'beads'
        ? 'The molecule is recentred in the cell its mapped coordinates store.'
        : 'The molecule is recentred at the centre of the box the form would build.';
      const extra = (data.notes || []).filter(Boolean).join(' ');
      setText(previewNote, extra ? `${base} ${extra}` : base);
    }
    fillLegend(scene);
  }
  async function drawPreviewScene(data) {
    const draw = ++previewDraw;
    if (!data.available || !data.scene?.pdb) {
      previewStage?.removeAllComponents();
      showPreviewMessage(data.message || 'This run has no stored frame to preview.');
      if (previewFact) setText(previewFact, '—');
      if (previewNote) setText(previewNote, data.message || '—');
      if (previewLegend) previewLegend.replaceChildren();
      for (const cell of previewCells()) setText(cell, '—');
      return;
    }
    showPreviewMessage('');
    try { await ensureNgl(); } catch (error) {
      showPreviewMessage('The 3D viewer could not start (NGL is not available).');
      return;
    }
    if (draw !== previewDraw || !previewViewer) return;
    if (!previewStage) previewStage = new NGL.Stage(previewViewer, {backgroundColor: 'white'});
    previewStage.removeAllComponents();
    const kind = data.scene.kind === 'beads' ? 'beads' : 'atoms';
    const blob = new Blob([data.scene.pdb], {type: 'text/plain'});
    try {
      const component = await previewStage.loadFile(blob, {ext: 'pdb', inferBonds: kind === 'beads' ? 'none' : undefined});
      if (draw !== previewDraw) { previewStage.removeComponent(component); return; }
      if (kind === 'beads') {
        applyBeadRadii(component.structure, {scale: PREVIEW_BEAD_SCALE});
        component.addRepresentation('ball+stick', {sele: '*', ...BEAD_RADIUS_PARAMETERS, ...BEAD_FAMILY_PARAMETERS});
      } else {
        component.addRepresentation('ball+stick', {sele: '*'});
      }
      const box = data.box || {};
      addBoxShape(previewStage, {
        lengthsNm: box.lengths_nm, originNm: box.origin_nm, vectorsNm: box.vectors_nm, radius: 0.16,
      });
      previewStage.autoView();
      previewStage.handleResize();
    } catch (error) {
      if (draw !== previewDraw) return;
      showPreviewMessage(`The preview could not be drawn: ${error.message || error}`);
    }
  }
  function renderPreview(data) {
    const warnings = (data.warnings || []).filter(Boolean);
    if (previewWarning) previewWarning.hidden = !warnings.length;
    if (previewWarningText) setText(previewWarningText, warnings.join(' '));
    fillFacts(data);
    drawPreviewScene(data);
  }
  function renderPreviewFailure(message) {
    if (previewWarning) previewWarning.hidden = true;
    if (previewWarningText) setText(previewWarningText, '');
    previewStage?.removeAllComponents();
    showPreviewMessage(message || 'The preview could not be read.');
    if (previewFact) setText(previewFact, '—');
    if (previewNote) setText(previewNote, message || '—');
    if (previewLegend) previewLegend.replaceChildren();
    for (const cell of previewCells()) setText(cell, '—');
  }
  function previewQuery() {
    const runType = form.elements.run_type.value;
    const query = new URLSearchParams({run_type: runType, molecule_id: form.elements.molecule_id.value});
    if (form.elements.molecule_family?.value) query.set('molecule_family', form.elements.molecule_family.value);
    if (runType === 'aa_only') {
      for (const name of ['force_field', 'box_shape', 'box_nm', 'rlist', 'rcoulomb', 'rvdw']) {
        const value = form.elements[name]?.value;
        if (value !== undefined && value !== null && value !== '') query.set(name, value);
      }
    } else {
      query.set('parameterization', JSON.stringify(parameterizationPayload()));
    }
    return query;
  }
  function refreshPreviewSoon() {
    clearTimeout(previewTimer);
    if ($('#' + panelIds()['new-run']).hidden || !mounted || mounting) return;
    previewTimer = setTimeout(refreshPreview, 150);
  }
  function applyPreviewVerdict() {
    // The readiness writer and this one both own the review's verdict. A preview warning is the more specific answer
    // while readiness is ready; a readiness blocker is never hidden by a clean preview.
    if (lastReadiness === true) {
      const blocker = previewBlockers[0] || '';
      setText($('#review-status'), blocker ? 'Action required' : 'Inputs ready');
      $('#review-status').dataset.ready = String(!blocker);
      setText($('#launch-blocker'), blocker);
    }
    syncStartButtons();
  }
  async function refreshPreview() {
    ++previewGeneration;
    previewController?.abort();
    previewController = new AbortController();
    if ($('#' + panelIds()['new-run']).hidden || !mounted || mounting) return;
    const molecule = form.elements.molecule_id.value;
    if (!molecule) {
      previewBlockers = [];
      renderPreviewFailure('Select a molecule to preview.');
      applyPreviewVerdict();
      return;
    }
    const generation = previewGeneration;
    try {
      const data = await api('/api/new-run/preview?' + previewQuery(), {signal: previewController.signal});
      if (generation !== previewGeneration) return;
      previewBlockers = (data.warnings || []).filter(Boolean);
      renderPreview(data);
      applyPreviewVerdict();
    } catch (error) {
      if (generation !== previewGeneration || error.name === 'AbortError') return;
      previewBlockers = [];
      renderPreviewFailure(error.message);
      applyPreviewVerdict();
    }
  }

  // Readiness ---------------------------------------------------------------------------------------------------
  let readinessGeneration = 0, readinessTimer, readinessController;
  //: The last answer, so a re-check does not disable a Start that was already usable. A settings or molecule change
  //: can be re-checked while the reader clicks; the queue route re-validates every input and names the blocker.
  let lastReadiness = null;
  //: True from the click to the answer: both launch buttons are held while the POST is out.
  let submitting = false;
  /** Hold each launch button by its own gate: readiness and an in-flight submit for Queue, plus an active run on
   * the chosen device for Share. The dashboard's `active` answer, not NVML, is what says a run is already there. */
  function syncStartButtons() {
    const ready = lastReadiness === true && previewBlockers.length === 0;
    $('#start-run').disabled = !ready || submitting;
    const share = $('#start-run-share');
    if (share) share.disabled = !ready || submitting || !gpuDevice.hasActiveRun();
  }
  function refreshReadiness() {
    ++readinessGeneration;
    clearTimeout(readinessTimer); readinessController?.abort();
    // Everything on screen is about the inputs as they were when the question was asked, and the question is about
    // to be asked again. Until the first answer there is no answer, so Start is held; after a ready answer, keep it
    // usable while the re-check runs rather than swallow a click during the round trip.
    syncRunSummary();
    syncStartButtons();
    if ($('#' + panelIds()['new-run']).hidden || !mounted || mounting) return;
    readinessTimer = setTimeout(() => checkReadiness(readinessGeneration), 150);
    refreshPreviewSoon();
  }
  async function checkReadiness(generation) {
    readinessController = new AbortController();
    syncStartButtons();
    const runType = form.elements.run_type.value;
    // A composition names its own molecule, which is not a directory: the row the catalogue listed is the check.
    const selectedMolecule = moleculeRecordFor(form.elements.molecule_id.value) || compositionFor(form.elements.molecule_id.value);
    syncRunSummary();
    if (!selectedMolecule) {
      lastReadiness = false; syncStartButtons();
      const message = 'Select an available molecule directory before starting.';
      setText($('#readiness'), message); setText($('#launch-blocker'), message);
      setText($('#review-status'), 'Action required'); $('#review-status').dataset.ready = 'false';
      return;
    }
    try {
      const query = {run_type: runType, molecule_id: form.elements.molecule_id.value, detergent: form.elements.detergent.value};
      if (form.elements.molecule_family?.value) query.molecule_family = form.elements.molecule_family.value;
      // A CG run's question is not only the molecule: the model it will consume is part of it, in the same shape the
      // queue route accepts. Asking without it would answer about no model at all.
      if (runType === 'cg') query.parameterization = JSON.stringify(parameterizationPayload());
      const ready = await api('/api/readiness?' + new URLSearchParams(query), {signal: readinessController.signal});
      if (generation !== readinessGeneration) return;
      if (ready.molecule) showMolecule(ready.molecule);
      syncRunSummary();
      writeReadiness(ready.checks, ready.blockers);
      const previewWarning = previewBlockers[0] || '';
      const blocker = ready.ready ? previewWarning : (ready.blockers?.[0] || 'Inputs are not ready.');
      const launchable = !!ready.ready && !previewWarning;
      setText($('#review-status'), launchable ? 'Inputs ready'
        : (ready.ready || ready.blockers?.length ? 'Action required' : 'Not ready'));
      $('#review-status').dataset.ready = String(launchable);
      setText($('#launch-blocker'), launchable ? '' : blocker);
      lastReadiness = !!ready.ready;
      syncStartButtons();
    } catch (error) {
      if (generation !== readinessGeneration || error.name === 'AbortError') return;
      lastReadiness = false; syncStartButtons();
      setText($('#readiness'), error.message); setText($('#launch-blocker'), error.message);
      setText($('#review-status'), 'Readiness unavailable'); $('#review-status').dataset.ready = 'false';
    }
  }
  form.elements.temperature_k?.addEventListener('input', () => { syncRunSummary(); storage.set('form', formValues()); });
  form.elements.temperature_k?.addEventListener('input', refreshReadiness);
  // The cell and the cut-offs move the preview without moving the readiness question; both are debounced by the
  // same timer as a run-type switch.
  for (const name of ['box_shape', 'box_nm', 'rlist', 'rcoulomb', 'rvdw']) {
    form.elements[name]?.addEventListener('input', refreshPreviewSoon);
    form.elements[name]?.addEventListener('change', refreshPreviewSoon);
  }

  // Submission --------------------------------------------------------------------------------------------------
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const sharing = event.submitter?.id === 'start-run-share' ? 'share' : 'queue';
    submitting = true; syncStartButtons();
    try {
      if (!await validateCloneSource()) return;
      const runType = form.elements.run_type.value, kind = currentKind();
      const values = formValues();
      const fields = presetFields(runType, kind);
      const settings = Object.fromEntries(fields.filter(key => values[key] !== '' && values[key] != null)
        .map(key => [key, values[key]]));
      settings.gpu_sharing = sharing;
      // A reference run's entry is a choice of the sugar adapter, carried in settings where its readiness reads it
      // and inside `parameterization` where the run records it. A revision payload never carries `sugar_entry`.
      if (runType === 'cg' && kind === 'reference' && selectedModel()?.entry) settings.sugar_entry = selectedModel().entry;
      const data = {run_type: runType, molecule_id: form.elements.molecule_id.value,
                    molecule_family: form.elements.molecule_family?.value || '',
                    detergent: form.elements.detergent.value, label: values.label || '',
                    clone_of: form.elements.clone_of.value};
      if (appliedPreset) data.settings_preset = {id: appliedPreset.id, name: appliedPreset.name};
      if (!data.clone_of) {
        if (runType === 'cg') data.parameterization = parameterizationPayload();
        Object.assign(data, settings);
        await post('/', data);
      } else {
        // A clone keeps the source's model unless the reader changed it. When the source's model could not be read,
        // the payload names none and the clone route reuses the record's own -- a clone must not swap the model for
        // whichever one the form defaulted to.
        data.settings = settings;
        if (runType === 'cg' && (modelTouched || pendingApplied)) {
          data.parameterization = parameterizationPayload();
          // The route reuses the source's mapping snapshot while the payload names the same mapping; naming a
          // different one is what tells it to load the new model's snapshot instead. A composition has no mapping
          // snapshot, and admission refuses a composition run that names a mapping candidate.
          if (kind === 'revision' && selectedModel()?.file) data.mapping_candidate = selectedModel().file;
        }
        try { await post(`/api/jobs/${encodeURIComponent(data.clone_of)}/clone`, data); }
        catch (error) { if (error.status === 404 && !await validateCloneSource()) return; throw error; }
      }
      invalidateResource('/api/references'); invalidateResource('/api/storage');
      // A queued run does not take the reader off the form: the panel stays open with its inputs, and the runs table
      // is refreshed in the background for when they choose to open it.
      setCloneSource(''); notice('Run queued.'); await refreshJobs();
      // The just-created run may now be active on its device; re-read the active map in the background.
      gpuDevice.load();
    } catch (error) { notice(error.message); }
    finally { submitting = false; refreshReadiness(); }
  });

  // Mount -------------------------------------------------------------------------------------------------------
  let mounted = false, mounting = null;
  async function mount() {
    if (mounting) return mounting;
    $('#' + panelIds()['new-run']).setAttribute('aria-busy', 'true');
    syncStartButtons();
    // A clone's record names the model it consumed, and the form must show it before the reader changes it.
    if (!pendingModel && !modelTouched) await validateCloneSource();
    mounting = (async () => {
      await loadMolecules();
      await loadParameterizations();
      await loadStageDefaults(currentKind() === 'reference' && !form.elements.clone_of.value);
      await gpuDevice.load();
      // The device list and the readiness note arrive after the form's own answers: a probe of the host is not
      // something the panel's molecule picker waits on, and the note is a status line, not a gate.
      await applyDefaultPreset();
      mounted = true;
      lastKind = currentKind();
      syncVisibility(); syncStartingCoordinates(); syncRunSummary();
      refreshStorage();
    })();
    try { await mounting; }
    finally { mounting = null; $('#' + panelIds()['new-run']).setAttribute('aria-busy', 'false'); refreshReadiness(); }
  }
  document.addEventListener('dashboard:tab', event => {
    if (event.detail.id !== panelIds()['new-run']) {
      ++readinessGeneration; clearTimeout(readinessTimer); readinessController?.abort();
    } else {
      // A stage built while its tab was hidden has the old drawing size; ask it to recompute when the tab shows.
      previewStage?.handleResize();
    }
  });
  window.addEventListener('resize', () => previewStage?.handleResize());

  async function cloneRun(source) {
    selectTab('new');
    // The source's label is a choice already made, and the source's settings outrank the run type's default preset:
    // a clone keeps what it was cloned from until the reader loads a preset or edits a setting.
    labelEdited = true; appliedPreset = null; modelTouched = false; pendingApplied = false;
    pendingModel = source.parameterization
      || (source.mapping_candidate ? {kind: 'revision', mapping_candidate: source.mapping_candidate} : null);
    for (const [key, value] of Object.entries({...(source.settings || {}),
        run_type: source.run_type === 'aa_only' ? 'aa_only' : 'cg',
        molecule_id: source.molecule_id || source.detergent,
        molecule_family: source.molecule_family || (source.molecule_snapshot || {}).family || '',
        detergent: source.detergent || source.molecule_id,
        label: (source.label || source.id) + ' copy',
        clone_of: source.id})) {
      if (form.elements[key]) {
        form.elements[key].value = value;
        // A radio group is a RadioNodeList: setting its value checks the matching card, and it has no dataset.
        if (form.elements[key].dataset) form.elements[key].dataset.touched = '1';
      }
    }
    setCloneSource(source.id); syncRunType();
    await mount();
    // The device options come from the host, so a clone's own index can only be applied once they exist.
    const gpu = source.settings?.mdrun_gpu;
    if (gpu != null && [...(form.elements.mdrun_gpu?.options || [])].some(option => option.value === String(gpu))) {
      form.elements.mdrun_gpu.value = String(gpu);
    }
    gpuDevice.refresh();
    syncModel();
    refreshReadiness();
  }

  function clearDeletedClone(id) {
    if (form.elements.clone_of.value === id) setCloneSource('', 'Clone source deleted. Your settings are kept for a new run.');
  }

  return { mount, cloneRun, clearDeletedClone, setCloneSource };
}
