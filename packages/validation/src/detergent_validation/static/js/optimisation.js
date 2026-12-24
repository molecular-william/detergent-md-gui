// Optimisation: one saved parameterization's rounds -- revisions, the CG verification runs that tested
// them, and each term's AA-vs-CG distribution comparison. The panel reads the new
// /api/parameterization/optimisation route plus the existing model detail; it starts a fit and a
// verification run only on a click. A completed verification run without mapping-consistency gets that
// CPU analysis queued once, so the comparison is available on the next read.
import { $, api, cachedApi, cell, fixed, liveVisible, notice, plotTheme, post, setText, shortTime } from '/static/js/shared.js';
import { ensurePlotly } from '/static/js/plotly-loader.js';
import { mountBondedPlot } from '/static/js/bonded-plot.js';
import { beadGeometry, exportNames } from './bead-geometry.js';

const KINDS = new Set(['constraints', 'bonds', 'angles', 'dihedrals']);
const PLOT_KINDS = new Set(['constraints', 'bonds', 'angles', 'dihedrals']);
const KIND_LABEL = {constraints: 'Constraint', bonds: 'Bond', angles: 'Angle', dihedrals: 'Dihedral'};
const POLL_FIT_MS = 3000;
const REFRESH_MS = 5000;
// Verification runs default their log, EDR and mdrun progress intervals to 1000 steps unless a copied run
// records its own value. The run type's own defaults stay untouched for CG reference/composition runs.
const VERIFICATION_INTERVAL_DEFAULTS = {nstlog: 1000, nstenergy: 1000, mdrun_stepout: 1000};

const termKey = term => `${term.kind}:${(term.beads || []).join('|')}`;
const signed = (value, unit) => {
  if (value === null || value === undefined) return '—';
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return '—';
  const digits = unit === 'nm' ? 3 : 1;
  return `${parsed >= 0 ? '+' : '−'}${Math.abs(parsed).toFixed(digits)}${unit === 'nm' ? ' nm' : '°'}`;
};
const centre = (value, unit) => {
  if (value === null || value === undefined) return '—';
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return '—';
  return unit === 'nm' ? `${parsed.toFixed(3)} nm` : `${parsed.toFixed(1)}°`;
};
const metric = (value, unit, digits) => {
  if (value === null || value === undefined) return '—';
  const parsed = Number(value);
  if (!Number.isFinite(parsed)) return '—';
  return unit ? `${parsed.toFixed(digits)}${unit === 'nm' ? ' nm' : '°'}` : parsed.toFixed(digits);
};
const formatParameters = term => {
  const values = term.parameters || [];
  const number = index => (values[index] === undefined ? null : values[index]);
  if (term.kind === 'constraints') return `${number(0)} nm`;
  if (String(term.function) === '1') {
    if (term.kind === 'bonds' && number(1) !== null) return `${number(0)} nm · K ${number(1)}`;
    if (term.kind === 'angles' && number(1) !== null) return `${number(0)}° · K ${number(1)}`;
    if (term.kind === 'dihedrals' && number(2) !== null) return `φ ${number(0)}° · K ${number(1)} · n ${number(2)}`;
  }
  if (term.kind === 'dihedrals' && String(term.function) === '9') return `funct 9 · ${values.join(' ')}`;
  return values.length ? `${term.function ? `funct ${term.function} · ` : ''}${values.join(' ')}` : '—';
};

function blankTerm(term, note) {
  return {
    id: term.id || null,
    kind: term.kind,
    beads: [...(term.beads || [])],
    function: String(term.function ?? ''),
    parameters: [...(term.parameters || [])],
    constraint: term.constraint || null,
    unit: term.kind === 'bonds' || term.kind === 'constraints' ? 'nm' : 'degrees',
    centre_aa: null, centre_cg: null, centre_difference: null, width_ratio: null,
    overlap: null, wasserstein: null, hellinger: null, ff_score: null,
    circular: term.kind === 'dihedrals',
    peak_count_aa: null, peak_count_cg: null, peak_shift_deg: null,
    hints: [], mapping_consistency_note: note, ff_interactions_note: note,
    reference: null, simulated: null, dihedral_fit: null,
  };
}

const pairKeyForBeads = beads => (Array.isArray(beads) && beads.length === 2
  ? [...beads].sort().join('|') : null);

const pairKeyFor = term => {
  if (!term || (term.kind !== 'bonds' && term.kind !== 'constraints')) return null;
  return pairKeyForBeads(term.beads);
};

const formLabel = form => form === 'rigid' ? 'Rigid' : 'Spring';

// One logical row per bead pair. Fast-Forward writes a fitted bond above the threshold as a spring in one
// preprocessor branch and a constraint in the other; the CG runs use the constraint branch. The merged row
// carries the active form and keeps the dormant spring only as context for a later switch.
function mergePairTerms(terms, detail) {
  const pins = new Map((detail?.form_pins || []).map(pin => [pairKeyForBeads(pin.beads), pin.form]));
  const remembered = new Map();
  for (const event of detail?.term_conversions || []) {
    const key = pairKeyForBeads(event.beads);
    if (key && event.from === 'spring' && Array.isArray(event.before) && event.before.length >= 2) {
      remembered.set(key, event.before[1]);
    }
  }
  const groups = new Map();
  for (const term of terms || []) {
    const key = pairKeyFor(term);
    if (!key) continue;
    const group = groups.get(key) || {};
    if (term.kind === 'constraints') group.rigid = term;
    else group.spring = term;
    groups.set(key, group);
  }
  const emitted = new Set();
  const merged = [];
  for (const term of terms || []) {
    const key = pairKeyFor(term);
    if (!key) {
      merged.push(term);
      continue;
    }
    if (emitted.has(key)) continue;
    emitted.add(key);
    const group = groups.get(key) || {};
    const active = group.rigid || group.spring;
    if (!active) continue;
    const entry = {
      ...active,
      pairKey: key,
      form: active.kind === 'constraints' ? 'rigid' : 'spring',
      springTwin: group.spring && active !== group.spring
        ? {id: group.spring.id, parameters: [...(group.spring.parameters || [])], function: group.spring.function}
        : null,
      pinned: pins.get(key) || null,
      rememberedK: remembered.has(key) ? remembered.get(key) : null,
    };
    delete entry.constraint;
    merged.push(entry);
  }
  return merged;
}

export function createOptimisation() {
  const el = id => document.getElementById(id);
  const all = (selector, root = document) => [...root.querySelectorAll(selector)];
  const state = {
    wired: false, models: [], model: null, modelFile: null, parameterization: null, rounds: null,
    engines: [], engine: null, engineRevision: undefined,
    selectedRevision: null, selectedRunId: null, selectedTermKey: null, selectedTerms: new Set(),
    preferredRevision: null, generation: 0, loading: false,
    fitJob: null, fitTimer: null, refreshTimer: null, chartToken: 0, sasaToken: 0,
    autoRequested: new Set(), busyFit: false, queueing: false,
    manualEdits: new Map(), savingManual: false,
    formEdits: new Map(), pinEdits: new Map(), pinTouched: new Set(), guesses: new Map(), additions: [], additionSeq: 1,
    composer: {open: false, mode: 'bond', picks: [], bondGuess: null, dihGuess: null, candidates: []},
    previewPlot: null,
    defaults: null, devices: [], settingsSource: null, settingsError: '',
    presets: [], activePreset: null, presetsGeneration: 0,
    status: '', fitMessage: '', queueMessage: '', manualMessage: '',
    plot: null, structure: null,
  };

  const workspace = () => document.body.dataset.workspace
    || location.pathname.split('/').filter(Boolean)[0] || 'detergent-validation';
  const say = message => {
    state.status = message || '';
    setText(el('optimisation-status'), state.status);
  };
  const revisions = () => state.rounds?.revisions || [];
  const currentRevision = () => revisions().find(item => item.revision === state.selectedRevision) || null;
  const currentRun = () => {
    const revision = currentRevision();
    return (revision?.runs || []).find(run => run.id === state.selectedRunId) || null;
  };
  const modelRevision = number => (state.model?.record?.revisions || [])
    .find(item => item.revision === number) || null;
  function resetDraftState() {
    state.formEdits.clear();
    state.pinEdits.clear();
    state.pinTouched.clear();
    state.guesses.clear();
    state.additions = [];
    state.additionSeq = 1;
    state.composer = {open: false, mode: 'bond', picks: [], bondGuess: null, dihGuess: null, candidates: []};
    const composer = el('optimisation-add-term');
    if (composer) composer.hidden = true;
  }
  const fallbackTerms = revision => (modelRevision(revision)?.terms || [])
    .filter(term => KINDS.has(term.kind))
    .map(term => blankTerm(term, 'No verification run has compared this revision yet.'));
  const rawTerms = () => {
    const run = currentRun();
    return run ? (run.terms || []) : fallbackTerms(state.selectedRevision);
  };
  const currentTerms = () => mergePairTerms(rawTerms(), modelRevision(state.selectedRevision));
  const stagedParameters = (term, detail) => {
    const edit = term.pairKey ? state.formEdits.get(term.pairKey) : null;
    return edit ? edit.parameters : null;
  };
  const desiredPin = (term, edit) => {
    if (!term.pairKey) return false;
    if (state.pinEdits.has(term.pairKey)) return Boolean(state.pinEdits.get(term.pairKey));
    if (edit) return true;
    return Boolean(term.pinned);
  };
  const displayTerms = () => currentTerms().map(term => {
    if (!term.pairKey) return term;
    const edit = state.formEdits.get(term.pairKey);
    const pinned = desiredPin(term, edit);
    if (!edit) {
      return {...term, pendingForm: false, originalForm: term.form, pinned, originalPinned: Boolean(term.pinned)};
    }
    const kind = edit.to === 'rigid' ? 'constraints' : 'bonds';
    const staged = blankTerm({
      id: null, kind, beads: [...term.beads], function: '1', parameters: [...edit.parameters],
    }, `This pair is staged as ${edit.to === 'rigid' ? 'Rigid' : 'Spring'}; save the revision and run it to compare the new form.`);
    return {
      ...staged,
      pairKey: term.pairKey,
      form: edit.to,
      originalForm: edit.from,
      originalPinned: Boolean(term.pinned),
      springTwin: term.springTwin,
      rememberedK: term.rememberedK,
      pinned,
      pendingForm: true,
      stagedEdit: edit,
    };
  });
  const effectiveTarget = term => term.pendingForm ? null : (term.id || null);
  const effectiveParameters = term => term.parameters || [];
  const manualEditable = (term, detail) => Boolean(effectiveTarget(term) && detail
    && detail.parameters_editable && !term.pendingForm);
  const selectedTerms = () => displayTerms()
    .filter(term => state.selectedTerms.has(termKey(term)))
    .map(term => ({kind: term.kind, beads: [...term.beads]}));
  const beadTypes = () => {
    const map = new Map();
    (state.model?.mapping?.beads || []).forEach((bead, index) => {
      const name = bead.export_name || `B${String(index + 1).padStart(2, '0')}`;
      if (bead.type) map.set(name, bead.type);
    });
    return map;
  };
  const beadLine = (beads, types) => (beads || []).map(name => name).join(' – ');
  const typeLine = (beads, types) => (beads || []).map(name => types.get(name) || '').filter(Boolean).join(' – ');
  const revisionBadges = revision => {
    let html = '';
    if (revision.is_initial) html += '<span class="badge">initial</span>';
    else if (revision.is_fit) html += '<span class="badge">refined</span>';
    else if (revision.is_manual) html += '<span class="badge">manual</span>';
    if (revision.current) html += '<span class="badge current">current</span>';
    return html;
  };
  const primaryRun = revision => {
    const runs = revision?.runs || [];
    return runs.find(run => run.status === 'completed') || runs[0] || null;
  };
  const scoreLine = run => {
    if (!run) return '';
    const parts = [];
    if (run.summary?.mean_overlap !== null && run.summary?.mean_overlap !== undefined && !Number.isNaN(run.summary.mean_overlap)) {
      parts.push(`mean overlap ${fixed(run.summary.mean_overlap, 2)}`);
    }
    if (run.summary?.mean_hellinger !== null && run.summary?.mean_hellinger !== undefined && !Number.isNaN(run.summary.mean_hellinger)) {
      parts.push(`mean Hellinger ${fixed(run.summary.mean_hellinger, 2)}`);
    }
    return parts.join(' · ');
  };
  const analysisLine = stateText => {
    const entries = Object.entries(stateText || {});
    return entries.length ? entries.map(([kind, value]) => `${kind}: ${value}`).join(' · ') : '';
  };
  const chipHtml = hints => {
    if (!Array.isArray(hints) || !hints.length) return '<span class="hint">—</span>';
    return `<span class="optimisation-chips">${hints.map(hint =>
      `<span class="optimisation-chip ${cell(hint.kind || '')}">${cell(hint.text)}</span>`).join('')}</span>`;
  };

  // ---- loading -------------------------------------------------------------------------------------------

  async function loadEngines() {
    try {
      state.engines = (await api('/api/bonded-parameterizations/engines')).engines || [];
    } catch {
      state.engines = [];
    }
  }

  async function loadRunSettingsOptions() {
    // The CG run type's defaults for the fields the panel offers; a failure leaves the fields blank and the
    // payload then omits them, so the run still takes the same defaults the route would have applied.
    try {
      state.defaults = await api('/api/defaults?run_type=cg');
    } catch (error) {
      state.defaults = null;
      state.settingsError = `The CG defaults could not be read: ${error.message}`;
    }
    try {
      const answer = await api('/api/run/devices');
      state.devices = Array.isArray(answer.devices) ? answer.devices : [];
    } catch {
      state.devices = [];
    }
    applyRunSettingConstraints();
  }

  const presetSelect = () => $('.optimisation-preset-select');
  const presetMarker = () => $('.optimisation-preset-marker');

  function renderPresetMarker() {
    const marker = presetMarker();
    if (!marker) return;
    const isDefault = !!state.presets.find(item => item.id === state.activePreset?.id)?.is_default;
    setText(marker, state.activePreset
      ? `Applied preset: ${state.activePreset.name}${isDefault ? ' · default' : ''}`
      : 'Copied run / defaults');
  }

  function renderPresetOptions() {
    const select = presetSelect();
    if (!select) return;
    const chosen = state.activePreset?.id || '';
    select.replaceChildren(new Option('Copied run / defaults (no preset)', ''));
    for (const preset of state.presets) {
      select.append(new Option(`${preset.name}${preset.is_default ? ' · default' : ''}`, preset.id));
    }
    select.value = state.presets.some(preset => preset.id === chosen) ? chosen : '';
    if (!select.value) state.activePreset = null;
    renderPresetMarker();
  }

  async function loadPresets() {
    const generation = ++state.presetsGeneration;
    try {
      const answer = await api('/api/setting-presets?' + new URLSearchParams({run_type: 'cg'}));
      if (generation !== state.presetsGeneration) return null;
      state.presets = answer.presets || [];
      renderPresetOptions();
      return answer;
    } catch (error) {
      state.presets = [];
      renderPresetOptions();
      say(`The presets could not be read: ${error.message}`);
      return null;
    }
  }

  async function loadModels({preserve = false} = {}) {
    const select = el('optimisation-model');
    try {
      state.models = (await api('/api/parameterization/models')).models || [];
    } catch (error) {
      state.models = [];
      say(`The saved models could not be read: ${error.message}`);
    }
    if (select) {
      select.replaceChildren();
      if (!state.models.length) select.append(new Option('No saved parameterization', ''));
      else for (const model of state.models) {
        select.append(new Option(`${model.name || model.file} · ${model.molecule_id || 'model'}`, model.file));
      }
    }
    if (!state.models.length) {
      state.model = null; state.modelFile = null; state.parameterization = null; state.rounds = null;
      if (!state.status) say('No saved parameterization yet. Build one in Auto Param. first.');
      renderAll();
      return;
    }
    const keep = preserve && state.modelFile && state.models.some(model => model.file === state.modelFile)
      ? state.modelFile : state.models[0].file;
    if (select) select.value = keep;
    await loadModel(keep);
  }

  function applyRoundsSelection() {
    const all = revisions();
    const previousRevision = state.selectedRevision;
    const preferred = state.preferredRevision;
    let revision = null;
    if (preferred !== null && preferred !== undefined) {
      revision = all.find(item => item.revision === preferred) || null;
    }
    if (!revision && previousRevision !== null && previousRevision !== undefined) {
      revision = all.find(item => item.revision === previousRevision) || null;
    }
    if (!revision) {
      revision = all.find(item => item.current && (item.runs || []).length)
        || all.find(item => (item.runs || []).length)
        || all[0] || null;
    }
    if (!revision) {
      state.selectedRevision = null; state.selectedRunId = null;
      return;
    }
    const changed = revision.revision !== previousRevision;
    if (changed) {
      state.selectedTerms.clear();
      state.selectedTermKey = null;
      state.manualEdits.clear();
      state.manualMessage = '';
      resetDraftState();
    }
    state.selectedRevision = revision.revision;
    state.preferredRevision = null;
    const runs = revision.runs || [];
    const previousRun = state.selectedRunId;
    let run = previousRun && runs.find(item => item.id === previousRun);
    if (!run) run = runs.find(item => item.status === 'completed') || runs[0] || null;
    state.selectedRunId = run ? run.id : null;
  }

  async function loadStructure(moleculeId, family = '') {
    if (!moleculeId) return null;
    try {
      const query = new URLSearchParams({molecule_id: moleculeId});
      if (family) query.set('molecule_family', family);
      const payload = await cachedApi('/api/mappings/context?' + query,
        {maxAge: 60000});
      return payload?.molecule || payload?.context || null;
    } catch {
      return null;
    }
  }

  async function loadModel(file) {
    const generation = ++state.generation;
    state.loading = true;
    say('Reading the model and its rounds…');
    try {
      const model = await api('/api/parameterization/model/' + encodeURIComponent(file));
      const parameterization = model.record?.name || model.mapping?.parameterization_name || '';
      if (!parameterization) throw new Error('This model has no parameterization record');
      const [rounds, structure] = await Promise.all([
        api('/api/parameterization/optimisation/' + encodeURIComponent(parameterization)),
        loadStructure(model.mapping?.molecule_id, model.mapping?.molecule_snapshot?.family || ''),
      ]);
      if (generation !== state.generation) return;
      const changedModel = state.modelFile !== file;
      state.model = model;
      state.modelFile = file;
      state.parameterization = parameterization;
      state.rounds = rounds;
      state.structure = structure;
      if (changedModel) {
        state.selectedRevision = null; state.selectedRunId = null; state.selectedTermKey = null;
        state.selectedTerms.clear(); state.manualEdits.clear(); resetDraftState();
        state.engine = null; state.engineRevision = undefined;
        state.fitJob = null; state.busyFit = false; state.queueing = false; state.savingManual = false;
        state.fitMessage = ''; state.queueMessage = ''; state.manualMessage = '';
        state.settingsSource = null;
        clearTimeout(state.fitTimer); state.fitTimer = null;
        clearTimeout(state.refreshTimer); state.refreshTimer = null;
      }
      applyRoundsSelection();
      state.loading = false;
      renderAll();
      say('');
      await adoptFitJob();
      void autoQueueMissing();
    } catch (error) {
      if (generation !== state.generation) return;
      state.loading = false; state.model = null; state.rounds = null; state.structure = null;
      say(`The model could not be read: ${error.message}`);
      renderAll();
    }
  }

  async function reloadRounds() {
    if (!state.parameterization) return;
    const generation = ++state.generation;
    try {
      const rounds = await api('/api/parameterization/optimisation/' + encodeURIComponent(state.parameterization));
      if (generation !== state.generation) return;
      state.rounds = rounds;
      applyRoundsSelection();
      renderAll();
      void autoQueueMissing();
    } catch (error) {
      if (generation !== state.generation) return;
      say(`The rounds could not be read: ${error.message}`);
    }
  }

  // ---- rendering ------------------------------------------------------------------------------------------

  function renderRounds() {
    const host = el('optimisation-rounds');
    const withRuns = revisions().filter(revision => (revision.runs || []).length).length;
    const summary = el('optimisation-rounds-summary');
    if (summary) {
      setText(summary, revisions().length
        ? `${revisions().length} revision${revisions().length === 1 ? '' : 's'} · ${withRuns} with a verification run`
        : 'No revisions yet');
    }
    if (!host) return;
    if (!revisions().length) {
      host.innerHTML = '<p class="hint">This model has no parameterization revisions yet. Build the initial revision in Auto Param.</p>';
      return;
    }
    host.innerHTML = revisions().map(revision => {
      const run = primaryRun(revision);
      const selected = revision.revision === state.selectedRevision;
      const scores = scoreLine(run);
      return `<button type="button" class="optimisation-round${selected ? ' is-selected' : ''}"
          data-revision="${cell(revision.revision)}"${selected ? ' aria-current="true"' : ''}>
        <span class="optimisation-round-head"><strong>Revision ${cell(revision.revision)}</strong>${revisionBadges(revision)}</span>
        <span class="optimisation-round-meta">${cell(revision.engine_label || revision.engine || 'Unknown source')} · ${cell(shortTime(revision.created_at))}<br>
        ${run ? `Run <code>${cell(run.label || run.id)}</code> · ${cell(run.status)}` : '<span class="optimisation-round-none">No verification run yet</span>'}</span>
        ${scores ? `<span class="optimisation-round-scores">${cell(scores)}</span>` : ''}
      </button>`;
    }).join('');
  }

  function renderEngine() {
    const select = el('optimisation-engine');
    if (!select) return;
    const engineOptions = state.engines || [];
    select.replaceChildren(...engineOptions.map(item => new Option(item.label || item.value, item.value)));
    if (!engineOptions.length) {
      select.append(new Option('No fit engine available', ''));
      state.engine = null;
      return;
    }
    const available = engineOptions.some(item => item.value === state.engine);
    const revision = currentRevision();
    const revisionEngine = revision?.engine || modelRevision(state.selectedRevision)?.engine;
    if (state.engineRevision !== state.selectedRevision || !available) {
      state.engine = engineOptions.some(item => item.value === revisionEngine) ? revisionEngine : engineOptions[0].value;
      state.engineRevision = state.selectedRevision;
    }
    select.value = state.engine;
  }

  function renderRoundSummary() {
    const host = el('optimisation-round-summary');
    if (!host) return;
    const revision = currentRevision();
    if (!revision) {
      host.innerHTML = '<p class="hint">Select a saved model to see its rounds.</p>';
      return;
    }
    const detail = modelRevision(revision.revision);
    const runs = revision.runs || [];
    const run = currentRun();
    const runSelect = runs.length > 1
      ? `<label class="optimisation-run-select">Run <select id="optimisation-run-select" aria-label="Verification run">${
        runs.map(item => `<option value="${cell(item.id)}"${item.id === state.selectedRunId ? ' selected' : ''}>${
          cell(item.label || item.id)} · ${cell(item.status)}</option>`).join('')}</select></label>` : '';
    const applied = run
      ? `Applied by <code>${cell(run.label || run.id)}</code> · ${cell(run.status)}${run.production_ns != null ? ` · ${fixed(run.production_ns, 1)} ns production` : ''}`
      : 'No verification run has consumed this revision yet. Use Queue verification run to start one.';
    const reference = detail?.aa_reference?.run_id
      ? `AA reference <code>${cell(detail.aa_reference.run_id)}</code> · same reference this revision was fitted against`
      : 'No AA reference is recorded for this revision.';
    const base = workspace();
    const links = [
      run ? `<a class="button secondary" href="/${encodeURIComponent(base)}/run-view?run=${encodeURIComponent(run.id)}">Open run view</a>` : '',
      `<a class="button secondary" href="/${encodeURIComponent(base)}/parameterization">Open Auto Param.</a>`,
    ].filter(Boolean).join('');
    host.innerHTML = `<div class="optimisation-round-header">
        <div class="optimisation-round-title"><h3>Revision ${cell(revision.revision)}</h3>${revisionBadges(revision)}</div>
        <div class="optimisation-round-links">${links}</div>
      </div>
      <div class="optimisation-round-meta">${applied}${runSelect ? ` ${runSelect}` : ''}<br>${reference}</div>`;
  }

  function renderSasa() {
    const host = el('optimisation-sasa-plot');
    const statusHost = el('optimisation-sasa-status');
    const revision = currentRevision();
    const run = currentRun();
    const token = ++state.sasaToken;
    if (!host || !statusHost) return;
    if (!run) {
      host.hidden = true;
      host.innerHTML = '';
      setText(statusHost, revision
        ? 'This revision has no verification run yet, so it has no sampled SASA to draw.'
        : 'Choose a revision with a verification run to draw its sampled SASA.');
      return;
    }
    const sasa = run.sasa;
    if (!sasa?.available) {
      host.hidden = true;
      host.innerHTML = '';
      setText(statusHost, sasa?.reason || 'No sampled SASA has been recorded for this verification run.');
      return;
    }
    host.hidden = false;
    setText(statusHost, `AA reference · ${sasa.aa.frames} frames · CG run · ${sasa.cg.frames} frames`);
    ensurePlotly().then(() => {
      if (token !== state.sasaToken) return;
      const target = el('optimisation-sasa-plot');
      if (!target) return;
      const style = getComputedStyle(document.documentElement);
      const aa = style.getPropertyValue('--live').trim() || '#2864b5';
      const cg = style.getPropertyValue('--done').trim() || '#188b75';
      const box = (label, values, colour) => ({
        type: 'box', name: label, x: [label],
        lowerfence: [values.min], q1: [values.q1], median: [values.median],
        q3: [values.q3], upperfence: [values.max], boxpoints: false,
        marker: {color: colour}, line: {color: colour, width: 1.5},
      });
      return window.Plotly.react(target, [box('AA reference', sasa.aa, aa), box('CG run', sasa.cg, cg)], {
        margin: {l: 54, r: 12, t: 10, b: 36}, height: 270,
        showlegend: false,
        xaxis: {type: 'category', showgrid: false},
        yaxis: {title: {text: 'SASA (nm²)', font: {size: 11}}},
        ...plotTheme(),
      }, {displayModeBar: false, responsive: true});
    }).catch(error => {
      if (token !== state.sasaToken) return;
      const target = el('optimisation-sasa-plot');
      if (target) target.hidden = true;
      setText(statusHost, `The sampled SASA could not be drawn: ${error.message}`);
    });
  }

  function ensurePlot() {
    if (state.plot) return;
    const host = el('optimisation-molecule-plot');
    if (!host) return;
    state.plot = mountBondedPlot(host, {
      uirevision: 'optimisation-panel',
      onTermSelection: id => {
        const term = displayTerms().find(item => item.id === id);
        if (term) selectTerm(termKey(term));
      },
      onPlotError: text => setText(el('optimisation-molecule-plot-status'), text),
    });
  }

  function renderMoleculePlot() {
    ensurePlot();
    const host = el('optimisation-molecule-plot');
    const statusHost = el('optimisation-molecule-plot-status');
    if (!state.plot || !host) return;
    const revision = currentRevision();
    const detail = revision ? modelRevision(revision.revision) : null;
    if (!revision || !detail) {
      host.hidden = true;
      if (statusHost) setText(statusHost, 'Select a saved model and revision to draw its 3D parameterization.');
      return;
    }
    const terms = displayTerms()
      .filter(term => PLOT_KINDS.has(term.kind))
      .map(term => ({id: term.id, kind: term.kind, beads: term.beads,
                     function: term.function, parameters: term.parameters}));
    if (!state.structure) {
      host.hidden = true;
      if (statusHost) setText(statusHost, 'The molecule structure could not be read, so its 3D parameterization cannot be drawn.');
      return;
    }
    if (!terms.length) {
      host.hidden = true;
      if (statusHost) setText(statusHost, 'This revision has no terms to draw.');
      return;
    }
    const geometry = beadGeometry(state.model.mapping, state.structure);
    if (!geometry.beads.length) {
      host.hidden = true;
      if (statusHost) setText(statusHost, 'The saved mapping has no bead centres to draw.');
      return;
    }
    const selected = displayTerms().find(term => termKey(term) === state.selectedTermKey);
    const selectedTermId = selected
      ? (terms.find(term => term.id === selected.id)?.id
         || terms.find(term => termKey(term) === state.selectedTermKey)?.id || '')
      : '';
    host.hidden = false;
    state.plot.render({beads: geometry.beads, edges: geometry.edges, terms, selectedBeads: [],
                       selectedTermId, beadAliases: exportNames(state.model.mapping), height: 420});
    state.plot.resize();
    if (statusHost) {
      setText(statusHost, `Revision ${revision.revision} · ${terms.length} term${terms.length === 1 ? '' : 's'} drawn on the mapped beads. Click a term to select its row.`);
    }
  }

  function updateTermsSummary() {
    const host = el('optimisation-terms-summary');
    if (!host) return;
    const terms = displayTerms();
    const run = currentRun();
    const selected = terms.find(term => termKey(term) === state.selectedTermKey);
    const parts = [];
    if (terms.length) parts.push(`${terms.length} term${terms.length === 1 ? '' : 's'} · ${state.selectedTerms.size} ticked`);
    if (state.formEdits.size) parts.push(`${state.formEdits.size} form change${state.formEdits.size === 1 ? '' : 's'}`);
    if (state.manualEdits.size) parts.push(`${state.manualEdits.size} edited by hand`);
    if (state.additions.length) parts.push(`${state.additions.length} pending addition${state.additions.length === 1 ? '' : 's'}`);
    if (selected) parts.push(`selected term: ${KIND_LABEL[selected.kind] || selected.kind} ${selected.beads.join(' – ')}`);
    if (run) parts.push(analysisLine(run.analysis_states));
    else parts.push('no verification run yet');
    setText(host, parts.join(' · '));
  }

  function bondGuessHtml(term) {
    const guess = state.guesses.get(term.pairKey);
    if (!guess) return '';
    if (guess.status === 'loading') {
      return '<div class="optimisation-row-guess">Reading the stored mapped AA trajectory for a starting guess…</div>';
    }
    if (guess.status === 'error') {
      return `<div class="optimisation-row-guess"><b>No AA starting guess</b>${cell(guess.reason)}</div>`;
    }
    const data = guess.data;
    if (!data || !data.available) {
      return `<div class="optimisation-row-guess"><b>No AA starting guess</b>${cell(data?.reason || 'No AA samples are available for this pair.')}</div>`;
    }
    const K = Number(data.force_constant_kj_mol_nm2);
    const length = Number(data.length_nm);
    const sigma = Number(data.sigma_nm);
    const temperature = Number(data.temperature_k);
    return `<div class="optimisation-row-guess"><b>Starting guess from AA width · not a fit</b>
      mean ${Number.isFinite(length) ? fixed(length, 3) : '—'} nm · width σ ${Number.isFinite(sigma) ? fixed(sigma, 3) : '—'} nm ·
      ${Number(data.frames) || 0} frames at ${Number.isFinite(temperature) ? fixed(temperature, 1) : '—'} K →
      K ≈ ${Number.isFinite(K) ? fixed(K, 0) : '—'} kJ/mol/nm²
      <button type="button" class="optimisation-use-form-guess" data-use-form-guess="${cell(term.pairKey)}" data-guess-k="${cell(K)}">Use K guess</button></div>`;
  }

  function formCellHtml(term, detail) {
    if (!term.pairKey) return '<span class="hint">—</span>';
    const editable = Boolean(detail?.parameters_editable);
    const key = term.pairKey;
    const name = 'optimisation-pair-form-' + key.replace(/[^A-Za-z0-9]+/g, '-');
    const form = term.form;
    const changed = Boolean(term.pendingForm) || Boolean(term.pinned) !== Boolean(term.originalPinned);
    return `<div class="optimisation-seg" role="radiogroup" aria-label="${cell(`Simulation form for ${term.beads.join(' – ')}`)}">
        <label><input type="radio" name="${name}" value="spring" data-form-pair="${cell(key)}"${form === 'spring' ? ' checked' : ''}${editable ? '' : ' disabled'}><span>Spring</span></label>
        <label><input type="radio" name="${name}" value="rigid" data-form-pair="${cell(key)}"${form === 'rigid' ? ' checked' : ''}${editable ? '' : ' disabled'}><span>Rigid</span></label>
      </div>
      <label class="optimisation-pin"><input type="checkbox" class="optimisation-pin-check" data-pin-pair="${cell(key)}"${term.pinned ? ' checked' : ''}${editable ? '' : ' disabled'}> Keep form on refit</label>
      ${term.pinned ? `<span class="optimisation-pin-state">Pinned: ${cell(formLabel(term.form))}</span>` : ''}
      ${changed ? '<span class="optimisation-form-note">changed in this draft</span>' : ''}`;
  }

  function parameterCellHtml(term, detail, types) {
    if (term.pendingForm) {
      const edit = term.stagedEdit || (term.pairKey ? state.formEdits.get(term.pairKey) : null);
      if (!edit) return '';
      const editable = Boolean(detail?.parameters_editable);
      const spring = edit.to === 'spring';
      const values = edit.parameters.map(value => (value === null || value === undefined) ? '' : String(value));
      const inputs = values.map((value, index) => `<input type="number" step="any"
        class="optimisation-edit-input optimisation-form-input${spring && index === 1 && value === '' ? ' is-invalid' : ''}"
        data-form-pair="${cell(term.pairKey)}" data-param-index="${index}" value="${cell(value)}"
        aria-label="${cell(`${beadLine(term.beads || [], types)} ${spring ? (index === 0 ? 'length' : 'force constant K') : 'length'}`)}"
        ${editable ? '' : ' disabled'}>`).join('');
      const missingK = spring && (values[1] === '' || !Number.isFinite(Number(values[1])));
      const twin = spring && term.springTwin?.parameters?.length >= 2 && !missingK
        ? `<span class="optimisation-param-note">Using the stored spring twin: ${cell(term.springTwin.parameters[0])} nm · K ${cell(term.springTwin.parameters[1])}.</span>` : '';
      return `<span class="optimisation-param-inputs">${inputs}</span>${twin}${missingK ? bondGuessHtml(term) : ''}`;
    }
    const editable = manualEditable(term, detail);
    const twinNote = term.kind === 'constraints'
      ? (term.springTwin?.parameters?.length >= 2
          ? `<span class="optimisation-param-note">Rigid. Spring twin available: ${cell(term.springTwin.parameters[0])} nm, K ${cell(term.springTwin.parameters[1])}.</span>`
          : (term.rememberedK !== null && term.rememberedK !== undefined
              ? `<span class="optimisation-param-note">Rigid. Last spring K: ${cell(term.rememberedK)}.</span>`
              : '<span class="optimisation-param-note">Rigid distances are not sampled by the comparison analyses.</span>'))
      : '';
    if (!editable) return `${cell(formatParameters(term))}${twinNote}`;
    const original = effectiveParameters(term).map(value => String(value));
    const edit = state.manualEdits.get(termKey(term));
    const values = edit?.raw || original;
    const label = term.kind === 'constraints' ? 'constraint' : (term.kind || 'term');
    const inputs = values.map((value, index) => `<input type="number" step="any"
      class="optimisation-edit-input${edit?.invalid ? ' is-invalid' : ''}"
      data-param-index="${index}" data-term-key="${cell(termKey(term))}" value="${cell(value)}"
      aria-label="${cell(`${beadLine(term.beads || [], types)} ${label} parameter ${index + 1}`)}"
      aria-invalid="${edit?.invalid ? 'true' : 'false'}">`).join('');
    return `<span class="optimisation-param-inputs">${inputs}</span>${twinNote}`;
  }

  function additionRowHtml(item) {
    const shape = item.kind === 'bond'
      ? (item.form === 'spring' ? 'new spring' : 'new rigid constraint')
      : 'new proper torsion';
    const params = item.kind === 'bond'
      ? (item.form === 'spring' ? `${cell(item.length)} nm · K ${cell(item.k)}` : `${cell(item.length)} nm`)
      : `φ ${cell(item.phase)}° · K ${cell(item.k)} · n ${cell(item.multiplicity)}`;
    const pin = item.kind === 'bond' ? ` · ${item.keepForm ? 'keep form on refit' : 'no pin'}` : '';
    return `<tr class="optimisation-addition-row"><td colspan="12"><div class="optimisation-addition-line">
      <span class="badge">new</span><b>${cell(item.beads.join(' – '))}</b><span>${cell(shape)} · ${params}${pin}</span>
      <button type="button" class="optimisation-remove-addition" data-addition-id="${cell(item.id)}">Remove</button>
    </div></td></tr>`;
  }

  function renderTerms() {
    const host = el('optimisation-terms');
    if (!host) return;
    const terms = displayTerms();
    const additions = state.additions || [];
    if (!terms.length && !additions.length) {
      host.innerHTML = `<p class="hint">${currentRun() ? 'This revision has no constraint, bond, angle or dihedral terms to compare.' : 'No constraint, bond, angle or dihedral terms are stored in this revision.'}</p>`;
      updateTermsSummary();
      return;
    }
    const keys = new Set(terms.map(term => termKey(term)));
    if (terms.length && (!state.selectedTermKey || !keys.has(state.selectedTermKey))) {
      state.selectedTermKey = termKey(terms[0]);
    }
    if (!terms.length) state.selectedTermKey = null;
    const types = beadTypes();
    const revision = currentRevision();
    const detail = revision ? modelRevision(revision.revision) : null;
    const rows = terms.map(term => {
      const key = termKey(term);
      const selected = key === state.selectedTermKey;
      const beads = term.beads || [];
      const kinds = typeLine(beads, types);
      const sub = [KIND_LABEL[term.kind] || term.kind, kinds].filter(Boolean).join(' · ');
      const checked = state.selectedTerms.has(key) ? ' checked' : '';
      const nonFFConstraint = term.kind === 'constraints' && state.engine !== 'fast-forward';
      const fitDisabled = nonFFConstraint || Boolean(term.pendingForm);
      const fitTitle = term.pendingForm
        ? 'Save the new revision before fitting the changed form'
        : 'Constraints can only be fit with Fast-Forward';
      return `<tr class="optimisation-term-row${selected ? ' is-selected' : ''}" data-term-key="${cell(key)}" tabindex="0">
        <td class="optimisation-fit-cell"><input type="checkbox" class="optimisation-fit" data-fit-term="${cell(key)}"${checked}${fitDisabled ? ' disabled' : ''}
          aria-label="Fit ${cell(beadLine(beads, types) || key)}"${fitDisabled ? ` title="${fitTitle}"` : ''}></td>
        <td class="optimisation-term-cell"><b>${cell(beads.join(' – '))}</b><span>${cell(sub)}</span></td>
        <td class="optimisation-form-cell">${formCellHtml(term, detail)}</td>
        <td class="optimisation-params-cell">${parameterCellHtml(term, detail, types)}</td>
        <td class="optimisation-num">${cell(centre(term.centre_aa, term.unit))}</td>
        <td class="optimisation-num">${cell(centre(term.centre_cg, term.unit))}</td>
        <td class="optimisation-num">${cell(signed(term.centre_difference, term.unit))}</td>
        <td class="optimisation-num">${cell(fixed(term.width_ratio, 2))}</td>
        <td class="optimisation-num">${cell(metric(term.overlap, null, 3))}</td>
        <td class="optimisation-num">${cell(metric(term.wasserstein, term.unit === 'nm' ? 'nm' : 'degrees', term.unit === 'nm' ? 3 : 1))}</td>
        <td class="optimisation-num">${cell(metric(term.hellinger, null, 3))}</td>
        <td>${chipHtml(term.hints)}</td>
      </tr>`;
    }).join('');
    const additionRows = additions.map(additionRowHtml).join('');
    host.innerHTML = `<div class="table-scroll"><table class="optimisation-terms-table" aria-label="Constraints, flexible terms, their forms and their distributions">
      <thead><tr><th><span class="sr-only">Fit</span></th><th>Term</th><th>Simulation form</th><th class="optimisation-params-cell">Parameters</th><th>AA centre</th><th>CG centre</th>
      <th>Δ centre</th><th>Width CG / AA</th><th>Overlap</th><th>Wasserstein</th><th>Hellinger</th><th>Reading</th></tr></thead>
      <tbody>${rows}${additionRows}</tbody></table></div>`;
    updateTermsSummary();
  }

  function candidateHtml(term) {
    const fit = term.dihedral_fit?.fit;
    const dihedrals = fit?.dihedrals || [];
    if (!dihedrals.length) return '';
    const lines = dihedrals.map(item => `n = ${cell(item.multiplicity)} · K = ${fixed(item.force_constant_kj_mol, 1)} kJ/mol · φ = ${fixed(item.phase_deg, 1)}°`).join('<br>');
    return `<div class="optimisation-candidate"><b>Dihedral-fit candidate · same AA frames · read-only</b>
      ${lines}<br><span class="hint">Shown for comparison; adopting it is a hand edit in this panel, not an automatic change.</span></div>`;
  }

  function renderTermDetail() {
    const card = el('optimisation-term-detail');
    const host = el('optimisation-term-body');
    if (!card || !host) return;
    const term = displayTerms().find(item => termKey(item) === state.selectedTermKey);
    if (!term) {
      card.hidden = true;
      host.innerHTML = '';
      return;
    }
    card.hidden = false;
    const types = beadTypes();
    const notes = [...new Set([term.mapping_consistency_note, term.ff_interactions_note].filter(Boolean))];
    const hasChart = term.reference && term.simulated;
    const reading = term.kind === 'constraints'
      ? 'A constraint is a rigid distance; the sampled comparisons do not measure it.'
      : (term.hints?.length
        ? `The recorded numbers read: ${term.hints.map(hint => hint.text).join(', ')}.`
        : 'No centre, width or peak chip is set from the recorded numbers.');
    const constraintNote = term.pendingForm
      ? `<p class="hint"><b>Staged form.</b> Save the new revision and queue a verification run to compare the new
         form; the curves above belong to the saved revision, not the staged one.</p>`
      : (term.springTwin?.parameters?.length >= 2
        ? `<p class="hint"><b>Spring twin available.</b> The revision also stores a spring for this pair
           (${cell(term.springTwin.parameters[0])} nm, K ${cell(term.springTwin.parameters[1])}). Switch the form to
           Spring to simulate it.</p>`
        : '');
    const chart = hasChart
      ? `<div id="optimisation-term-chart" class="optimisation-chart" role="img" aria-label="AA and CG distributions for ${cell(beadLine(term.beads, types))}"></div>
         <div class="optimisation-chart-legend"><span><i class="aa"></i>AA reference</span><span><i class="cg"></i>CG simulated</span></div>`
      : `<p class="optimisation-chart-empty">${cell(notes[0] || (term.kind === 'constraints'
          ? 'Constraints are rigid distances; the distribution analyses do not sample them.'
          : 'No Fast-Forward distributions have been published for this term.'))}</p>`;
    host.innerHTML = `<div class="optimisation-detail-grid">
      <div>
        <h4>Selected term · ${cell(KIND_LABEL[term.kind] || term.kind)} ${cell(beadLine(term.beads, types))}</h4>
        ${chart}
      </div>
      <div class="optimisation-detail-text">
        <p><b>What the numbers say.</b> ${cell(reading)}</p>
        <ul>
          <li><b>Centre</b> moves the equilibrium value: a bond length, an angle value or a dihedral minimum.</li>
          <li><b>Width</b> moves the force constant: wider means softer, narrower means stiffer. For a dihedral it is the mean peak width at half height.</li>
          <li><b>Peak pattern</b> is a dihedral shape choice (multiplicity); it is not a number to nudge.</li>
        </ul>
        ${constraintNote}
        ${candidateHtml(term)}
        ${notes.length ? `<p class="hint">${notes.map(cell).join(' ')}</p>` : ''}
      </div>
    </div>`;
    drawTermChart(term);
  }

  function drawTermChart(term) {
    if (!term.reference || !term.simulated) return;
    const chart = el('optimisation-term-chart');
    if (!chart) return;
    const token = ++state.chartToken;
    ensurePlotly().then(() => {
      if (token !== state.chartToken) return;
      const host = el('optimisation-term-chart');
      if (!host) return;
      const style = getComputedStyle(document.documentElement);
      const aa = style.getPropertyValue('--live').trim() || '#2864b5';
      const cg = style.getPropertyValue('--done').trim() || '#188b75';
      const unit = term.unit === 'nm' ? 'nm' : 'degrees';
      const traces = [
        {type: 'scatter', mode: 'lines', name: 'AA reference',
         x: term.reference.x, y: term.reference.density, line: {color: aa, width: 2},
         hovertemplate: `reference · %{x:.2f} ${unit} · %{y:.4f}<extra></extra>`},
        {type: 'scatter', mode: 'lines', name: 'CG simulated',
         x: term.simulated.x, y: term.simulated.density, line: {color: cg, width: 2, dash: 'dash'},
         hovertemplate: `simulated · %{x:.2f} ${unit} · %{y:.4f}<extra></extra>`},
      ];
      return window.Plotly.react(host, traces, {
        margin: {l: 52, r: 12, t: 8, b: 36}, height: 230,
        xaxis: {title: {text: `${(KIND_LABEL[term.kind] || term.kind).toLowerCase()} (${unit})`, font: {size: 11}}},
        yaxis: {title: {text: 'probability density', font: {size: 11}}},
        showlegend: false,
        ...plotTheme(),
      }, {displayModeBar: false, responsive: true});
    }).catch(error => {
      if (token !== state.chartToken) return;
      const host = el('optimisation-term-chart');
      if (host) host.textContent = `The distribution could not be drawn: ${error.message}`;
    });
  }

  const fitActive = () => state.busyFit || (state.fitJob && ['queued', 'running'].includes(state.fitJob.status));

  function queueTemplate(revision) {
    // A re-run copies the revision's own latest run; a revision without one copies the nearest
    // ancestor's run; a model with no runs at all has nothing to copy and starts from defaults.
    const own = (revision.runs || [])[0];
    if (own) return {run: own, revision: revision.revision};
    const seen = new Set();
    let base = revision.base_revision;
    while (base !== null && base !== undefined && !seen.has(base)) {
      seen.add(base);
      const ancestor = revisions().find(item => item.revision === base);
      if (!ancestor) break;
      const runs = ancestor.runs || [];
      const run = runs.find(item => item.status === 'completed') || runs[0];
      if (run) return {run, revision: ancestor.revision};
      base = ancestor.base_revision;
    }
    const every = revisions().flatMap(item =>
      (item.runs || []).map(run => ({run, revision: item.revision})));
    if (!every.length) return null;
    return every.find(item => item.run.status === 'completed') || every[0];
  }

  const runSettingsHost = () => el('optimisation-run-settings');
  // The bounds come with the CG defaults, so a verification run cannot offer a value the adapter refuses.
  function applyRunSettingConstraints() {
    const host = runSettingsHost();
    if (!host) return;
    for (const [name, spec] of Object.entries((state.defaults && state.defaults.setting_bounds) || {})) {
      const input = host.querySelector(`input[name="${name}"]`);
      if (!input || input.type !== 'number') continue;
      if (spec.min != null) input.min = spec.min;
      if (spec.max != null) input.max = spec.max;
      else input.removeAttribute('max');
    }
  }
  const runSettingBaseline = target => {
    const defaults = (state.defaults && state.defaults.values) || {};
    const copied = target?.template?.run?.settings;
    return {...defaults, ...VERIFICATION_INTERVAL_DEFAULTS,
            ...(copied && typeof copied === 'object' ? copied : {})};
  };

  function renderGpuOptions(values) {
    const select = el('optimisation-setting-mdrun_gpu');
    const field = select?.closest('label');
    if (!field || !select) return;
    const devices = state.devices || [];
    field.hidden = !devices.length;
    if (!devices.length) {
      select.replaceChildren();
      return;
    }
    select.replaceChildren(...devices.map(device => new Option(
      `GPU ${device.index} · ${device.name || 'device'}`
        + (device.memory_mib ? ` · ${Math.round(device.memory_mib / 1024)} GB` : ''),
      String(device.index))));
    const preferred = values?.mdrun_gpu;
    const match = devices.find(device => String(device.index) === String(preferred));
    const chosen = match || devices[0];
    select.value = String(chosen.index);
  }

  function fillRunSettingsFromPreset(values) {
    const host = runSettingsHost();
    if (!host) return;
    for (const input of host.querySelectorAll('input[name]')) {
      if (input.name === 'mdrun_gpu') continue;
      const value = values?.[input.name];
      if (value === undefined || value === null) continue;
      input.value = String(value);
    }
    renderGpuOptions(values || {});
  }

  function updateRunSettingsNote() {
    const note = el('optimisation-run-settings-note');
    if (!note) return;
    const target = queueTarget();
    let text;
    if (state.activePreset) {
      text = `Filled from preset “${state.activePreset.name}”; change any value for this run.`;
    } else if (!target.enabled) text = 'Select a revision with an AA reference to queue a verification run.';
    else if (target.template) {
      text = `Filled from ${target.template.run.label || target.template.run.id}; change any value for this run.`;
    } else text = "Filled from the CG run type's defaults; change any value for this run.";
    if (!state.activePreset && state.settingsError) text += ` ${state.settingsError}`;
    setText(note, text);
  }

  function filterPresetSettings(settings) {
    // The store keys presets by run type, so a CG preset can come from another CG kind (a sugar reference's
    // `sugar_entry`, for one). Keep only keys the revision run's own form and defaults know.
    const allowed = new Set(Object.keys((state.defaults && state.defaults.values) || {}));
    const copied = queueTarget()?.template?.run?.settings;
    if (copied && typeof copied === 'object') for (const key of Object.keys(copied)) allowed.add(key);
    const host = runSettingsHost();
    if (host) for (const input of host.querySelectorAll('[name]')) allowed.add(input.name);
    const filtered = {};
    for (const [key, value] of Object.entries(settings && typeof settings === 'object' ? settings : {})) {
      if (allowed.has(key)) filtered[key] = value;
    }
    return filtered;
  }

  function applyPreset(preset) {
    state.activePreset = {id: preset.id, name: preset.name, settings: filterPresetSettings(preset.settings)};
    state.settingsSource = `preset:${preset.id}`;
    fillRunSettingsFromPreset(state.activePreset.settings);
    const select = presetSelect();
    if (select && [...select.options].some(option => option.value === preset.id)) select.value = preset.id;
    renderPresetMarker();
    updateRunSettingsNote();
  }

  function clearPreset() {
    state.activePreset = null;
    state.settingsSource = null;
    const select = presetSelect();
    if (select) select.value = '';
    renderPresetMarker();
    updateActions();
  }

  function effectiveRunSettings() {
    const base = state.activePreset ? {...state.activePreset.settings} : runSettingBaseline(queueTarget());
    const settings = {...base, ...runSettingValues()};
    if (!(state.devices || []).length) delete settings.mdrun_gpu;
    // The scheduling choice is made when the run is queued, not saved in a settings preset.
    delete settings.gpu_sharing;
    return settings;
  }

  async function savePreset() {
    const select = presetSelect();
    const selected = state.presets.find(item => item.id === (select?.value || ''));
    const name = window.prompt('Name this preset', selected?.name || '');
    if (name === null) return;
    if (!name.trim()) { notice('A preset needs a name.'); return; }
    try {
      const answer = await post('/api/setting-presets', {
        name: name.trim(), run_type: 'cg', kind: 'revision', settings: effectiveRunSettings(),
      });
      state.activePreset = {id: answer.preset.id, name: answer.preset.name,
                            settings: {...(answer.preset.settings || {})}};
      state.settingsSource = `preset:${answer.preset.id}`;
      await loadPresets();
      renderPresetMarker();
      updateRunSettingsNote();
      notice(`Preset ${answer.preset.name} saved.`);
    } catch (error) {
      notice(error.message);
    }
  }

  function loadChosenPreset() {
    const selected = presetSelect()?.value || '';
    if (!selected) { clearPreset(); return; }
    const preset = state.presets.find(item => item.id === selected);
    if (preset) applyPreset(preset);
  }

  async function deletePreset() {
    const select = presetSelect();
    const preset = state.presets.find(item => item.id === (select?.value || ''));
    if (!preset) { notice('Select a preset to delete.'); return; }
    if (!window.confirm(`Delete the preset “${preset.name}”?`)) return;
    try {
      await api(`/api/setting-presets/${encodeURIComponent(preset.id)}`, {method: 'DELETE'});
      if (state.activePreset?.id === preset.id) {
        state.activePreset = null;
        state.settingsSource = null;
      }
      await loadPresets();
      updateActions();
      notice(`Preset ${preset.name} deleted.`);
    } catch (error) {
      notice(error.message);
    }
  }

  function applyRunSettings() {
    const host = runSettingsHost();
    if (!host) return;
    const target = queueTarget();
    const source = state.activePreset ? `preset:${state.activePreset.id}`
      : (target.enabled ? (target.template ? `run:${target.template.run.id}` : 'defaults') : 'none');
    if (state.settingsSource === source) return;
    state.settingsSource = source;
    const values = state.activePreset ? state.activePreset.settings : runSettingBaseline(target);
    for (const input of host.querySelectorAll('input[name]')) {
      const value = values[input.name];
      input.value = value === undefined || value === null ? '' : String(value);
    }
    renderGpuOptions(values);
    updateRunSettingsNote();
  }

  function runSettingValues() {
    const host = runSettingsHost();
    if (!host) return {};
    const baseline = state.activePreset ? state.activePreset.settings : runSettingBaseline(queueTarget());
    const gpuAvailable = (state.devices || []).length > 0;
    const values = {};
    for (const input of host.querySelectorAll('[name]')) {
      const key = input.name;
      if (key === 'mdrun_gpu' && !gpuAvailable) continue;
      const raw = String(input.value ?? '').trim();
      if (raw === '') {
        if (baseline[key] !== undefined && baseline[key] !== null) values[key] = baseline[key];
        continue;
      }
      const parsed = Number(raw);
      // A non-number goes to the route as typed so it is refused by name, rather than silently dropped.
      values[key] = Number.isFinite(parsed) ? parsed : raw;
    }
    return values;
  }

  function queueTarget() {
    const revision = currentRevision();
    if (!revision) return {enabled: false, reason: 'Select a revision first.'};
    const detail = modelRevision(revision.revision);
    if (!detail) return {enabled: false, reason: 'This revision could not be read.'};
    if (!detail.aa_reference?.run_id) {
      return {enabled: false, reason: 'This revision records no AA reference; attach one in Auto Param. before running a verification run.'};
    }
    return {enabled: true, template: queueTemplate(revision), revision, detail,
            starting: detail.has_coordinates ? 'stored' : 'remap'};
  }

  function validConversion(edit) {
    const length = Number(edit.parameters[0]);
    if (!Number.isFinite(length) || length <= 0) return false;
    if (edit.to === 'spring') {
      const k = Number(edit.parameters[1]);
      if (edit.parameters[1] === '' || edit.parameters[1] === null || !Number.isFinite(k) || k < 0) return false;
    }
    return true;
  }

  function conversionPayloads() {
    const conversions = [];
    for (const term of displayTerms()) {
      if (!term.pendingForm) continue;
      const edit = term.pairKey ? state.formEdits.get(term.pairKey) : null;
      if (!edit) continue;
      conversions.push({beads: [...edit.beads], from: edit.from, to: edit.to,
                        parameters: edit.parameters.map(value => Number(value))});
    }
    return conversions;
  }

  function pinOperations() {
    const detail = modelRevision(state.selectedRevision);
    const original = new Map((detail?.form_pins || [])
      .map(pin => [pairKeyForBeads(pin.beads), pin.form]));
    const operations = [];
    for (const term of displayTerms()) {
      if (!term.pairKey) continue;
      const before = original.get(term.pairKey);
      const desired = Boolean(term.pinned);
      if (desired && !before) {
        operations.push({beads: [...term.beads], form: term.form, keep: true});
      } else if (!desired && before) {
        operations.push({beads: [...term.beads], keep: false});
      }
    }
    return operations;
  }

  function additionValid(item) {
    if (item.kind === 'bond') {
      const length = Number(item.length);
      if (!Number.isFinite(length) || length <= 0) return false;
      if (item.form === 'spring') {
        const k = Number(item.k);
        if (item.k === '' || item.k === null || !Number.isFinite(k) || k < 0) return false;
      }
      return true;
    }
    const phase = Number(item.phase);
    const k = Number(item.k);
    const multiplicity = Number(item.multiplicity);
    return Number.isFinite(phase) && phase >= -180 && phase <= 180
      && Number.isFinite(k) && k >= 0
      && Number.isInteger(multiplicity) && multiplicity >= 1 && multiplicity <= 6;
  }

  function additionPayloads() {
    return (state.additions || []).map(item => item.kind === 'bond'
      ? {kind: 'bond', beads: [...item.beads], form: item.form,
         parameters: item.form === 'spring'
           ? [Number(item.length), Number(item.k)] : [Number(item.length)],
         keep_form: Boolean(item.keepForm)}
      : {kind: 'dihedral', beads: [...item.beads], function: 1,
         parameters: [Number(item.phase), Number(item.k), Number(item.multiplicity)]});
  }

  function pendingStructure() {
    return state.formEdits.size > 0 || state.additions.length > 0 || pinOperations().length > 0;
  }

  function manualTarget() {
    const revision = currentRevision();
    if (!revision) return {enabled: false, reason: 'Select a revision first.', edits: [], count: 0};
    const detail = modelRevision(revision.revision);
    if (!detail) return {enabled: false, reason: 'This revision could not be read.', edits: [], count: 0};
    if (!detail.parameters_editable) {
      return {enabled: false, reason: detail.save_in_place_reason || 'This revision is read-only.',
              edits: [], count: 0, revision, detail};
    }
    const edits = [...state.manualEdits.values()];
    const conversions = conversionPayloads();
    const pins = pinOperations();
    const additions = additionPayloads();
    const invalidEdit = edits.some(edit => edit.invalid);
    const invalidConversion = [...state.formEdits.values()].some(edit => !validConversion(edit));
    const invalidAddition = (state.additions || []).some(item => !additionValid(item));
    const conversionKeys = new Set(state.formEdits.keys());
    const pinOnlyCount = pins.filter(operation => {
      const key = pairKeyForBeads(operation.beads);
      return !conversionKeys.has(key);
    }).length;
    const count = edits.length + conversions.length + pinOnlyCount + additions.length;
    if (invalidEdit) {
      return {enabled: false, reason: 'Enter a number for every edited parameter.',
              edits: [], count, revision, detail, conversions, pins, additions};
    }
    if (invalidConversion) {
      return {enabled: false, reason: 'Enter a positive length and K (or use the AA guess) for every changed form.',
              edits: [], count, revision, detail, conversions, pins, additions};
    }
    if (invalidAddition) {
      return {enabled: false, reason: 'Check the values of every staged added term before saving.',
              edits: [], count, revision, detail, conversions, pins, additions};
    }
    if (!count) {
      return {enabled: false, reason: 'Change a value, form or pin, or add a term, to save a new revision.',
              edits: [], count, revision, detail, conversions, pins, additions};
    }
    if (!detail.revision_sha256) {
      return {enabled: false, reason: 'This revision does not publish its digest; refresh the panel.',
              edits: [], count, revision, detail, conversions, pins, additions};
    }
    const onlyValue = !conversions.length && !pins.length && !additions.length;
    const label = onlyValue
      ? `Save new revision (${edits.length} term${edits.length === 1 ? '' : 's'})`
      : `Save new revision (${count} change${count === 1 ? '' : 's'})`;
    return {enabled: true, reason: '', revision, detail, count, label,
            valueCount: edits.length, conversionCount: conversions.length,
            pinCount: pins.length, pinOnlyCount, additionCount: additions.length,
            edits: edits.map(({id, parameters}) => ({id, parameters})),
            conversions, pins, additions};
  }

  function updateActions() {
    const revision = currentRevision();
    const detail = revision ? modelRevision(revision.revision) : null;
    const selection = selectedTerms();
    const count = selection.length;
    const fitSelect = el('optimisation-engine');
    const fitButton = el('optimisation-start-fit');
    const fitCopy = el('optimisation-fit-copy');
    const fitOptions = el('optimisation-fit-options');
    const fitStatus = el('optimisation-fit-status');
    const queueButton = el('optimisation-queue-run');
    const queueCopy = el('optimisation-queue-copy');
    const queueStatus = el('optimisation-queue-status');
    const manualButton = el('optimisation-save-manual');
    const manualCopy = el('optimisation-manual-copy');
    const manualStatus = el('optimisation-manual-status');
    const manual = manualTarget();
    const pending = pendingStructure();

    const reference = detail?.aa_reference?.run_id || '';
    let copy;
    if (!revision) copy = 'Select a revision and tick the terms to fit.';
    else if (pending) copy = `Save the new revision before starting a fit; the staged form, pin or added-term changes are not in revision ${revision.revision} yet.`;
    else if (!reference) copy = `Revision ${revision.revision} records no AA reference; fit it from Auto Param. or choose a revision that has one.`;
    else if (!count) copy = `Tick at least one term from revision ${revision.revision} to fit.`;
    else copy = `Fits the ${count} ticked term${count === 1 ? '' : 's'} from revision ${revision.revision} against ${reference}. All other terms are carried from revision ${revision.revision}. The fit makes a new revision; it starts no simulation.`;
    if (fitCopy) setText(fitCopy, copy);
    if (fitButton) {
      fitButton.textContent = count ? `Start next fit (${count} term${count === 1 ? '' : 's'})` : 'Start next fit';
      fitButton.disabled = !revision || pending || !reference || !count || !state.engine || state.loading || fitActive();
    }
    if (fitSelect) fitSelect.disabled = state.loading || fitActive() || !state.engines.length;
    if (fitOptions) setText(fitOptions, revision ? `Options follow revision ${revision.revision}.` : '');
    if (fitStatus) setText(fitStatus, state.fitMessage || '');

    const target = queueTarget();
    applyRunSettings();
    let queueText;
    if (!target.enabled) queueText = target.reason;
    else if (!target.template) {
      queueText = `Queues the first verification run for revision ${revision.revision} with the default run settings shown below. It does not start until you click.`;
    } else if (target.template.revision === revision.revision) {
      queueText = `Re-runs with the settings of ${target.template.run.label || target.template.run.id} and revision ${revision.revision}. Change any value under Verification run settings before queueing. It does not start until you click.`;
    } else {
      queueText = `Copies the settings of ${target.template.run.label || target.template.run.id} (revision ${target.template.revision}) with revision ${revision.revision}. Change any value under Verification run settings before queueing. It does not start until you click.`;
    }
    if (queueText && target.enabled && target.starting === 'remap') {
      queueText += ' It re-maps the starting coordinates from the AA reference.';
    }
    if (queueCopy) setText(queueCopy, queueText);
    if (queueButton) queueButton.disabled = !target.enabled || state.loading || state.queueing;
    if (queueStatus) setText(queueStatus, state.queueMessage || '');

    let manualText;
    if (!revision) manualText = 'Select a revision and edit a parameter value.';
    else if (!detail?.parameters_editable) {
      manualText = detail?.save_in_place_reason || 'This revision is read-only; its values cannot be edited.';
    } else if (!manual.enabled) manualText = manual.reason;
    else {
      const pieces = [];
      if (manual.valueCount) pieces.push(`${manual.valueCount} changed term${manual.valueCount === 1 ? '' : 's'}`);
      if (manual.conversionCount) pieces.push(`${manual.conversionCount} form change${manual.conversionCount === 1 ? '' : 's'}`);
      if (manual.pinOnlyCount) pieces.push(`${manual.pinOnlyCount} pin change${manual.pinOnlyCount === 1 ? '' : 's'}`);
      if (manual.additionCount) pieces.push(`${manual.additionCount} added term${manual.additionCount === 1 ? '' : 's'}`);
      manualText = `Saves ${pieces.join(' + ')} from revision ${revision.revision}
        as a new revision; revision ${revision.revision} stays unchanged. No fit engine is needed for the edit.`;
    }
    if (manualCopy) setText(manualCopy, manualText);
    if (manualButton) {
      manualButton.textContent = manual.enabled ? manual.label : 'Save new revision';
      manualButton.disabled = !manual.enabled || state.loading || state.savingManual;
    }
    const canEdit = Boolean(revision && detail?.parameters_editable && !state.loading);
    for (const id of ['optimisation-open-bond', 'optimisation-open-dihedral']) {
      const button = el(id);
      if (button) {
        button.disabled = !canEdit;
        button.title = canEdit ? '' : 'This revision is read-only';
      }
    }
    if (manualStatus) setText(manualStatus, state.manualMessage || '');
  }

  function renderActions() {
    updateActions();
  }

  function renderAll() {
    renderRounds();
    renderRoundSummary();
    renderSasa();
    renderEngine();
    renderTerms();
    renderMoleculePlot();
    renderTermDetail();
    renderActions();
    scheduleRefreshIfNeeded();
  }

  // ---- work the person starts -----------------------------------------------------------------------------

  function stateText(message) {
    state.fitMessage = message || '';
    if (el('optimisation-fit-status')) setText(el('optimisation-fit-status'), state.fitMessage);
  }

  function queueText(message) {
    state.queueMessage = message || '';
    if (el('optimisation-queue-status')) setText(el('optimisation-queue-status'), state.queueMessage);
  }

  async function adoptFitJob() {
    if (!state.parameterization || fitActive()) return;
    try {
      const answer = await api('/api/bonded-parameterizations/jobs?name=' + encodeURIComponent(state.parameterization));
      const active = (answer.jobs || []).find(job => ['queued', 'running'].includes(job.status));
      if (!active) return;
      state.fitJob = active; state.busyFit = true;
      stateText(`Fit job ${active.id} is ${active.status}.`);
      updateActions();
      pollFit(active);
    } catch {
      // No readable job list is not a failed fit; the status line stays whatever it already said.
    }
  }

  function pollFit(job) {
    clearTimeout(state.fitTimer);
    state.fitTimer = null;
    if (!job || !['queued', 'running'].includes(job.status)) {
      void finishFit(job);
      return;
    }
    const delay = Number(window.__optimisationPollMs) || POLL_FIT_MS;
    state.fitTimer = setTimeout(async () => {
      state.fitTimer = null;
      try {
        const answer = await api('/api/bonded-parameterizations/jobs?job_id=' + encodeURIComponent(job.id));
        const latest = (answer.jobs || []).find(item => item.id === job.id) || (answer.jobs || [])[0] || job;
        state.fitJob = latest;
        stateText(`Fit job ${latest.id} is ${latest.status}.`);
        if (['queued', 'running'].includes(latest.status)) pollFit(latest);
        else await finishFit(latest);
      } catch (error) {
        state.fitJob = null; state.busyFit = false;
        stateText(`The fit job could not be read: ${error.message}`);
        updateActions();
      }
    }, delay);
  }

  async function finishFit(job) {
    clearTimeout(state.fitTimer);
    state.fitTimer = null;
    state.fitJob = ['queued', 'running'].includes(job.status) ? job : null;
    state.busyFit = false;
    if (job.status === 'completed') {
      stateText(`Fit completed${job.revision != null ? ` and wrote revision ${job.revision}` : ''}.`);
      state.preferredRevision = job.revision ?? null;
      state.selectedRevision = null; state.selectedRunId = null; state.selectedTermKey = null;
      state.selectedTerms.clear();
      await loadModel(state.modelFile);
    } else {
      stateText(`The fit ${job.status}: ${job.error || 'see the job log'}.`);
      state.fitJob = null;
      updateActions();
    }
  }

  async function startFit() {
    if (fitActive() || state.loading) return;
    const revision = currentRevision();
    const detail = revision ? modelRevision(revision.revision) : null;
    const selection = selectedTerms();
    if (!revision || !detail || !state.model || !state.engine) {
      stateText('Select a revision with an AA reference, a fit engine and at least one ticked term.');
      updateActions();
      return;
    }
    if (!detail.aa_reference?.run_id) {
      stateText(`Revision ${revision.revision} records no AA reference to fit against.`);
      updateActions();
      return;
    }
    if (!selection.length) {
      stateText('Tick at least one term to fit.');
      updateActions();
      return;
    }
    if (state.engine !== 'fast-forward' && selection.some(item => item.kind === 'constraints')) {
      stateText('Constraints can only be fit with Fast-Forward: untick them or choose Fast-Forward.');
      updateActions();
      return;
    }
    state.busyFit = true;
    state.fitMessage = 'Queueing fit…';
    updateActions();
    try {
      const body = {
        mapping: state.model.mapping,
        engine: state.engine,
        aa_reference: detail.aa_reference.run_id,
        base_revision: revision.revision,
        selection,
      };
      if (detail.options && Object.keys(detail.options).length) body.options = detail.options;
      const job = await api('/api/bonded-parameterizations', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body), timeoutMs: 120000,
      });
      state.fitJob = job;
      state.busyFit = ['queued', 'running'].includes(job.status);
      stateText(`Fit job ${job.id} is ${job.status}.`);
      updateActions();
      if (['queued', 'running'].includes(job.status)) pollFit(job);
      else await finishFit(job);
    } catch (error) {
      state.busyFit = false;
      state.fitJob = null;
      stateText(`The fit was not queued: ${error.message}`);
      updateActions();
    }
  }

  function onManualInput(event) {
    const input = event.target.closest?.('input.optimisation-edit-input');
    if (!input || input.classList.contains('optimisation-form-input')) return;
    if (input.closest?.('#optimisation-add-term')) return;
    const row = input.closest?.('tr[data-term-key]');
    if (!row) return;
    const key = row.dataset.termKey;
    const term = displayTerms().find(item => termKey(item) === key);
    if (!term) return;
    const target = effectiveTarget(term);
    if (!target) return;
    const original = effectiveParameters(term).map(value => String(value));
    const inputs = [...row.querySelectorAll('input.optimisation-edit-input')];
    const raw = inputs.map(box => box.value);
    const numbers = raw.map(value => Number(value));
    const invalid = raw.some(value => String(value).trim() === '')
      || numbers.some(value => !Number.isFinite(value));
    const changed = raw.some((value, index) => {
      const entered = Number(value);
      const before = Number(original[index]);
      return String(value).trim() === ''
        || !Number.isFinite(entered) || !Number.isFinite(before) || Math.abs(entered - before) > 1e-12;
    });
    for (const box of inputs) {
      box.classList.toggle('is-invalid', invalid);
      box.setAttribute('aria-invalid', invalid ? 'true' : 'false');
    }
    if (!changed) state.manualEdits.delete(key);
    else state.manualEdits.set(key, {id: target, parameters: numbers, raw, invalid});
    state.manualMessage = '';
    updateTermsSummary();
    updateActions();
  }

  function clearPairFit(pairKey) {
    for (const selected of [...state.selectedTerms]) {
      const [kind, rest] = selected.split(':');
      if ((kind === 'bonds' || kind === 'constraints')
          && pairKeyForBeads((rest || '').split('|')) === pairKey) {
        state.selectedTerms.delete(selected);
      }
    }
  }

  async function fetchBondGuess(term) {
    if (!term?.pairKey || !state.parameterization) return;
    const key = term.pairKey;
    const revision = state.selectedRevision;
    const generation = state.generation;
    state.guesses.set(key, {status: 'loading'});
    try {
      const query = new URLSearchParams({revision: String(revision), kind: 'bond', beads: term.beads.join(',')});
      const data = await api('/api/parameterization/optimisation/'
        + encodeURIComponent(state.parameterization) + '/starting-guess?' + query);
      if (state.selectedRevision !== revision || state.generation !== generation || !state.formEdits.has(key)) return;
      state.guesses.set(key, {status: 'ready', data});
    } catch (error) {
      if (state.selectedRevision !== revision || state.generation !== generation || !state.formEdits.has(key)) return;
      state.guesses.set(key, {status: 'error', reason: error.message});
    }
    renderTerms();
    updateActions();
  }

  function onFormChoice(event) {
    const radio = event.target.closest?.('input[data-form-pair]');
    if (!radio || !radio.checked) return;
    const key = radio.dataset.formPair;
    const base = currentTerms().find(term => term.pairKey === key);
    if (!base) return;
    const target = radio.value;
    const existing = state.formEdits.get(key);
    const original = existing ? existing.from : base.form;
    if (target === original) {
      if (existing) state.formEdits.delete(key);
      if (!state.pinTouched.has(key)) state.pinEdits.delete(key);
      state.guesses.delete(key);
    } else {
      const manual = state.manualEdits.get(termKey(base));
      const source = existing
        ? [...existing.parameters]
        : (manual && !manual.invalid ? [...manual.parameters] : [...(base.parameters || [])].map(Number));
      let parameters;
      if (target === 'rigid') {
        parameters = [Number(source[0])];
      } else {
        let k = null;
        if (base.springTwin?.parameters?.length >= 2) k = Number(base.springTwin.parameters[1]);
        else if (base.rememberedK !== null && base.rememberedK !== undefined) k = Number(base.rememberedK);
        parameters = [Number(source[0]), k === null ? '' : k];
      }
      state.formEdits.set(key, {beads: [...base.beads], from: original, to: target, parameters});
      if (!state.pinTouched.has(key)) state.pinEdits.set(key, true);
      state.manualEdits.delete(termKey(base));
      if (target === 'spring'
          && (parameters[1] === '' || !Number.isFinite(Number(parameters[1])))
          && !state.guesses.has(key)) {
        void fetchBondGuess({...base, beads: [...base.beads]});
      }
    }
    const targetKind = target === 'rigid' ? 'constraints' : 'bonds';
    const wasSelected = Boolean(state.selectedTermKey)
      && pairKeyForBeads((state.selectedTermKey.split(':')[1] || '').split('|')) === key;
    clearPairFit(key);
    if (wasSelected) state.selectedTermKey = `${targetKind}:${base.beads.join('|')}`;
    state.manualMessage = '';
    renderTerms(); renderMoleculePlot(); renderTermDetail(); updateActions();
  }

  function onPinChange(event) {
    const box = event.target.closest?.('input.optimisation-pin-check');
    if (!box) return;
    state.pinTouched.add(box.dataset.pinPair);
    state.pinEdits.set(box.dataset.pinPair, box.checked);
    state.manualMessage = '';
    renderTerms(); updateActions();
  }

  function onFormInput(event) {
    const input = event.target.closest?.('input.optimisation-form-input');
    if (!input) return;
    const row = input.closest?.('tr[data-term-key]');
    const key = input.dataset.formPair;
    const edit = key ? state.formEdits.get(key) : null;
    if (!row || !edit) return;
    const inputs = [...row.querySelectorAll('input.optimisation-form-input')];
    edit.parameters = inputs.map(box => box.value === '' ? '' : Number(box.value));
    for (const box of inputs) {
      const invalid = box.value === '' || !Number.isFinite(Number(box.value));
      box.classList.toggle('is-invalid', invalid);
      box.setAttribute('aria-invalid', invalid ? 'true' : 'false');
    }
    state.manualMessage = '';
    updateTermsSummary();
    updateActions();
  }

  function applyFormGuess(event) {
    const button = event.target.closest?.('.optimisation-use-form-guess');
    if (!button) return;
    const key = button.dataset.useFormGuess;
    const edit = key ? state.formEdits.get(key) : null;
    if (!edit || edit.to !== 'spring') return;
    const k = Number(button.dataset.guessK);
    if (!Number.isFinite(k)) return;
    edit.parameters = [edit.parameters[0], k];
    state.manualMessage = '';
    renderTerms(); updateActions();
  }

  async function saveManual() {
    const target = manualTarget();
    const revision = currentRevision();
    if (!target.enabled || !revision || state.savingManual || state.loading) return;
    state.savingManual = true;
    state.manualMessage = 'Saving new revision…';
    updateActions();
    try {
      const current = state.model?.record?.current?.revision;
      const body = {
        mode: 'new', revision: revision.revision, expected_revision: current,
        expected_sha256: target.detail.revision_sha256, terms: target.edits,
      };
      if (target.conversions.length) body.conversions = target.conversions;
      if (target.pins.length) body.pins = target.pins;
      if (target.additions.length) body.additions = target.additions;
      const answer = await api('/api/bonded-parameterizations/' + encodeURIComponent(state.parameterization) + '/terms', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body), timeoutMs: 120000,
      });
      const newRevision = answer.current?.revision ?? answer.revision ?? null;
      state.manualEdits.clear();
      state.preferredRevision = newRevision;
      state.selectedRevision = null; state.selectedRunId = null; state.selectedTermKey = null;
      state.selectedTerms.clear();
      resetDraftState();
      await loadModel(state.modelFile);
      state.manualMessage = `Saved revision ${newRevision ?? ''}; it is now current.`;
      updateActions();
    } catch (error) {
      state.manualMessage = `The revision was not saved: ${error.message}`;
    } finally {
      state.savingManual = false;
      updateActions();
    }
  }

  async function queueVerification() {
    const target = queueTarget();
    const revision = currentRevision();
    if (!target.enabled || !revision || state.queueing || state.loading) return;
    state.queueing = true;
    state.queueMessage = 'Queueing verification run…';
    updateActions();
    try {
      const parameterization = {
        kind: 'revision', mapping: state.parameterization, mapping_candidate: state.model?.file,
        revision: revision.revision, starting_coordinates: target.starting,
      };
      const overrides = runSettingValues();
      const gpuAvailable = (state.devices || []).length > 0;
      const preset = state.activePreset;
      const presetSettings = preset ? {...preset.settings} : null;
      if (presetSettings) delete presetSettings.gpu_sharing;
      const provenance = preset ? {settings_preset: {id: preset.id, name: preset.name}} : {};
      let job;
      if (target.template) {
        const source = target.template.run.label || 'CG verification';
        const label = (target.template.revision === revision.revision
          ? source
          : `${source.replace(/\s*·\s*rev\s+\d+\s*$/i, '')} · rev ${revision.revision}`).slice(0, 160);
        const templateSettings = target.template.run.settings;
        const settings = {
          ...(templateSettings && typeof templateSettings === 'object' ? templateSettings : {}),
          ...(presetSettings || {}),
          ...overrides,
        };
        if (!gpuAvailable) delete settings.mdrun_gpu;
        job = await api('/api/jobs/' + encodeURIComponent(target.template.run.id) + '/clone', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({parameterization, label, settings, ...provenance}),
        });
      } else {
        const molecule = state.model?.mapping?.molecule_id || state.model?.name || state.parameterization;
        const family = state.model?.mapping?.molecule_snapshot?.family || '';
        const body = {
          run_type: 'cg', molecule_id: molecule, detergent: molecule,
          ...(family ? {molecule_family: family} : {}),
          ...(presetSettings || {}), parameterization, ...overrides, gpu_sharing: 'queue', ...provenance,
        };
        if (!gpuAvailable) delete body.mdrun_gpu;
        job = await api('/', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(body),
        });
      }
      state.queueMessage = `Verification run queued: ${job.label || job.id}.`;
      await reloadRounds();
    } catch (error) {
      state.queueMessage = `The verification run was not queued: ${error.message}`;
    } finally {
      state.queueing = false;
      updateActions();
    }
  }

  // ---- automatic: only the CPU comparison for a completed run --------------------------------------------------

  function scheduleRoundsRefresh(delay = REFRESH_MS) {
    if (!liveVisible()) return;
    clearTimeout(state.refreshTimer);
    state.refreshTimer = setTimeout(() => {
      state.refreshTimer = null;
      if (liveVisible() && state.parameterization) void reloadRounds();
    }, delay);
  }

  function scheduleRefreshIfNeeded() {
    const active = revisions().some(revision => (revision.runs || []).some(run =>
      ['queued', 'running'].includes(run.status)
      || Object.values(run.analysis_states || {}).some(value => ['queued', 'running'].includes(value))));
    if (active) scheduleRoundsRefresh();
  }

  async function autoQueueMissing() {
    if (!state.rounds) return;
    const pending = [];
    for (const revision of revisions()) {
      for (const run of revision.runs || []) {
        if (run.status !== 'completed') continue;
        if (run.analysis_states?.['mapping-consistency'] !== 'absent') continue;
        if (state.autoRequested.has(run.id)) continue;
        state.autoRequested.add(run.id);
        pending.push(run);
      }
    }
    let queued = 0;
    for (const run of pending) {
      try {
        await api('/api/jobs/' + encodeURIComponent(run.id) + '/mapping-consistency', {
          method: 'POST', headers: {'Content-Type': 'application/json'}, body: '{}',
        });
        queued += 1;
      } catch (error) {
        say(`Could not queue mapping-consistency for ${run.label || run.id}: ${error.message}`);
      }
    }
    if (queued) {
      say(`Queued mapping-consistency for ${queued} completed verification run${queued === 1 ? '' : 's'}.`);
      scheduleRoundsRefresh();
    }
  }

  // ---- Add bond / Add dihedral composer with a local CG preview ---------------------------------------------

  const composerStatus = which => (which === 'bond'
    ? $('#optimisation-add-bond-status') : $('#optimisation-add-dih-status'));
  const composerGuessLine = kind => (kind === 'bond'
    ? $('#optimisation-add-bond-guess-line') : $('#optimisation-add-dih-guess-line'));

  const exportNameMap = () => exportNames(state.model?.mapping || {});
  const mappingToExportName = () => new Map([...exportNameMap()].map(([exportName, mappingName]) => [mappingName, exportName]));

  function physicalExports() {
    const mapping = state.model?.mapping || {};
    const virtual = new Set((mapping.beads || []).filter(bead => bead.virtual_site).map(bead => bead.name));
    return [...exportNameMap()].filter(([, mappingName]) => mappingName && !virtual.has(mappingName))
      .map(([exportName]) => exportName);
  }

  function physicalMappingNames() {
    return ((state.model?.mapping || {}).beads || [])
      .filter(bead => !bead.virtual_site && bead.name).map(bead => bead.name);
  }

  function fillComposerSelect(id, value = '') {
    const select = el(id);
    if (!select) return;
    select.replaceChildren(new Option('—', ''), ...physicalExports().map(name => new Option(name, name)));
    select.value = value || '';
  }

  function populateComposerSelects() {
    const picks = state.composer.picks || [];
    [['optimisation-add-bond-a', 0], ['optimisation-add-bond-b', 1],
     ['optimisation-add-dih-a', 0], ['optimisation-add-dih-b', 1],
     ['optimisation-add-dih-c', 2], ['optimisation-add-dih-d', 3]].forEach(([id, index]) => {
      fillComposerSelect(id, picks[index] || '');
    });
  }

  function composerPicks() {
    return state.composer.picks || [];
  }

  function setComposerPicks(picks) {
    const limit = state.composer.mode === 'bond' ? 2 : 4;
    const allowed = new Set(physicalExports());
    const unique = [];
    for (const name of picks) {
      if (allowed.has(name) && !unique.includes(name)) unique.push(name);
    }
    state.composer.picks = unique.slice(0, limit);
  }

  function resetComposerValues() {
    const mode = state.composer.mode;
    state.composer.bondGuess = null;
    state.composer.dihGuess = null;
    const status = composerStatus(mode);
    if (status) status.textContent = '';
    const previewStatus = $('#optimisation-add-preview-status');
    if (previewStatus) previewStatus.textContent = '';
    if (mode === 'bond') {
      el('optimisation-add-bond-length').value = '';
      el('optimisation-add-bond-k').value = '';
      const box = el('optimisation-add-bond-guess-box');
      if (box) box.hidden = true;
    } else {
      el('optimisation-add-dih-phase').value = '';
      el('optimisation-add-dih-k').value = '';
      el('optimisation-add-dih-multiplicity').value = '1';
      const box = el('optimisation-add-dih-guess-box');
      if (box) box.hidden = true;
    }
  }

  function bondFormValue() {
    return document.querySelector('input[name="optimisation-add-bond-form"]:checked')?.value || 'spring';
  }

  function composerBondValuesValid() {
    const lengthRaw = String(el('optimisation-add-bond-length')?.value || '').trim();
    if (lengthRaw === '' || !Number.isFinite(Number(lengthRaw)) || Number(lengthRaw) <= 0) return false;
    if (bondFormValue() === 'spring') {
      const kRaw = String(el('optimisation-add-bond-k')?.value || '').trim();
      if (kRaw === '' || !Number.isFinite(Number(kRaw)) || Number(kRaw) < 0) return false;
    }
    return true;
  }

  function composerDihedralValuesValid() {
    const phaseRaw = String(el('optimisation-add-dih-phase')?.value || '').trim();
    const kRaw = String(el('optimisation-add-dih-k')?.value || '').trim();
    const multiplicityRaw = String(el('optimisation-add-dih-multiplicity')?.value || '').trim();
    const phase = Number(phaseRaw);
    const k = Number(kRaw);
    const multiplicity = Number(multiplicityRaw);
    return phaseRaw !== '' && Number.isFinite(phase) && phase >= -180 && phase <= 180
      && kRaw !== '' && Number.isFinite(k) && k >= 0
      && Number.isInteger(multiplicity) && multiplicity >= 1 && multiplicity <= 6;
  }

  function composerConnections() {
    const connections = new Set();
    for (const term of currentTerms()) if (term.pairKey) connections.add(term.pairKey);
    for (const item of state.additions || []) {
      if (item.kind === 'bond') connections.add(pairKeyForBeads(item.beads));
    }
    return connections;
  }

  function composerPairExists(picks) {
    return picks.length === 2 && composerConnections().has(pairKeyForBeads(picks));
  }

  function composerDihedralKeys() {
    const keys = new Set();
    const add = beads => {
      if (!Array.isArray(beads) || beads.length !== 4) return;
      keys.add(beads.join('|'));
      keys.add([...beads].reverse().join('|'));
    };
    for (const term of currentTerms()) if (term.kind === 'dihedrals') add(term.beads);
    for (const item of state.additions || []) if (item.kind === 'dihedral') add(item.beads);
    return keys;
  }

  function composerDihedralExists(picks) {
    return picks.length === 4 && composerDihedralKeys().has(picks.join('|'));
  }

  function composerChain(picks) {
    if (picks.length !== 4) return false;
    const connections = composerConnections();
    return [0, 1, 2].every(index => connections.has(pairKeyForBeads([picks[index], picks[index + 1]])));
  }

  function composerBondState() {
    const picks = composerPicks();
    const exists = composerPairExists(picks);
    const values = composerBondValuesValid();
    const spring = bondFormValue() === 'spring';
    let text;
    let tone = '';
    if (!picks.length) text = 'Pick two beads in the preview, or use the selects.';
    else if (picks.length < 2) text = `One bead picked (${picks[0]}). Pick one more.`;
    else if (exists && values) {
      tone = 'stop';
      text = `${picks[0]} – ${picks[1]} already has a bond or constraint. Switch its form or edit it in the table.`;
    } else if (!values) {
      tone = 'warn';
      text = `Enter a positive length${spring ? ' and a non-negative K' : ''} before staging.`;
    } else {
      tone = 'ok';
      text = `Proposed ${spring ? 'spring' : 'rigid constraint'} ${picks[0]} – ${picks[1]} · ${el('optimisation-add-bond-length').value} nm${spring ? ` · K ${el('optimisation-add-bond-k').value}` : ''}.`;
    }
    return {tone, text, valid: picks.length === 2 && !exists && values};
  }

  function composerDihedralState() {
    const picks = composerPicks();
    const exists = composerDihedralExists(picks);
    const values = composerDihedralValuesValid();
    const chain = composerChain(picks);
    let text;
    let tone = '';
    if (!picks.length) text = 'Pick four beads in order (A – B – C – D), or choose a missing torsion above.';
    else if (picks.length < 4) text = `${picks.length} of 4 beads picked: ${picks.join(' – ')}.`;
    else if (exists) {
      tone = 'stop';
      text = `${picks.join(' – ')} already has a dihedral. Edit or fit that row instead.`;
    } else if (!values) {
      tone = 'warn';
      text = 'Check phase (between −180° and 180°), K (non-negative) and multiplicity (1–6).';
    } else if (!chain) {
      tone = 'warn';
      text = `Proposed torsion ${picks.join(' – ')} around ${picks[1]} – ${picks[2]}. Not a bonded chain; allowed but unusual.`;
    } else {
      tone = 'ok';
      text = `Proposed proper torsion ${picks.join(' – ')} around ${picks[1]} – ${picks[2]}.`;
    }
    return {tone, text, valid: picks.length === 4 && !exists && values};
  }

  function toneInk(tone) {
    if (tone === 'stop') return '179,38,30';
    if (tone === 'warn') return '180,106,0';
    return '11,107,203';
  }

  function renderComposerPreview() {
    if (!state.composer.open) return;
    const mode = state.composer.mode;
    const stateForMode = mode === 'bond' ? composerBondState() : composerDihedralState();
    const caption = el('optimisation-add-preview-caption');
    if (caption) {
      caption.textContent = stateForMode.text;
      caption.className = 'hint optimisation-preview-caption'
        + (stateForMode.tone === 'stop' ? ' is-stop' : stateForMode.tone === 'warn' ? ' is-warn'
          : stateForMode.tone === 'ok' ? ' is-ok' : '');
    }
    const status = $('#optimisation-add-preview-status');
    if (!state.model || !state.structure) {
      if (status) setText(status, 'The molecule structure is not available, so the CG preview cannot be drawn.');
      return;
    }
    if (!ensurePreviewPlot()) return;
    const geometry = beadGeometry(state.model.mapping, state.structure);
    if (!geometry.beads.length) {
      if (status) setText(status, 'The saved mapping has no bead centres to draw.');
      return;
    }
    const picks = composerPicks();
    const exportToMapping = exportNameMap();
    const mappingToExport = mappingToExportName();
    const selectedMapping = picks.map(name => exportToMapping.get(name)).filter(Boolean);
    const labels = new Map();
    for (const bead of geometry.beads) {
      const exportName = mappingToExport.get(bead.name) || bead.name;
      const index = picks.indexOf(exportName);
      labels.set(bead.name, index >= 0 ? `${index + 1} ${exportName}` : exportName);
    }
    const form = bondFormValue();
    const terms = [];
    if (mode === 'bond' && picks.length === 2) {
      const exists = composerPairExists(picks);
      const tone = exists ? 'stop' : (composerBondValuesValid() ? 'ok' : 'warn');
      terms.push({id: 'proposed-add-bond', kind: form === 'rigid' ? 'constraints' : 'bonds',
                  beads: [...picks], function: '1', parameters: [], ink: toneInk(tone), width: 10});
    }
    if (mode === 'dihedral' && picks.length === 4) {
      const exists = composerDihedralExists(picks);
      const tone = exists ? 'stop' : (!composerDihedralValuesValid() || !composerChain(picks) ? 'warn' : 'ok');
      terms.push({id: 'proposed-add-dihedral', kind: 'dihedrals', beads: [...picks], function: '1',
                  parameters: [], ink: toneInk(tone), width: 8});
    }
    const selectionColor = stateForMode.tone === 'stop' ? '#b3261e'
      : stateForMode.tone === 'warn' ? '#b46a00' : '#0b6bcb';
    state.previewPlot.render({
      beads: geometry.beads, edges: geometry.edges, terms, selectedBeads: selectedMapping,
      selectedTermId: '', beadAliases: exportToMapping, height: 360,
      beadPickLimit: mode === 'bond' ? 2 : 4, pickableBeads: physicalMappingNames(),
      beadLabels: labels, selectionColor,
    });
    if (status && status.textContent && /could not|not available|no bead/i.test(status.textContent)) {
      setText(status, '');
    }
  }

  function ensurePreviewPlot() {
    if (state.previewPlot) return true;
    const host = el('optimisation-add-preview');
    if (!host) return false;
    state.previewPlot = mountBondedPlot(host, {
      uirevision: 'optimisation-add-preview',
      onBeadSelection: names => {
        if (!state.composer.open) return;
        const inverse = mappingToExportName();
        state.composer.picks = names.map(name => inverse.get(name)).filter(Boolean)
          .slice(0, state.composer.mode === 'bond' ? 2 : 4);
        resetComposerValues();
        renderComposer();
      },
      onPlotError: text => setText($('#optimisation-add-preview-status'), text),
    });
    return true;
  }

  function renderComposerGuess(kind) {
    const box = el(kind === 'bond' ? 'optimisation-add-bond-guess-box' : 'optimisation-add-dih-guess-box');
    const line = composerGuessLine(kind);
    const use = el(kind === 'bond' ? 'optimisation-add-bond-use-guess' : 'optimisation-add-dih-use-guess');
    if (!box || !line || !use) return;
    const data = kind === 'bond' ? state.composer.bondGuess : state.composer.dihGuess;
    if (!data) {
      box.hidden = true;
      return;
    }
    box.hidden = false;
    if (!data.available) {
      line.textContent = data.reason || 'No AA starting guess is available for this selection.';
      use.hidden = true;
      return;
    }
    use.hidden = false;
    const frames = data.frames_total && data.frames_total !== data.frames
      ? `${data.frames} of ${data.frames_total}` : `${data.frames}`;
    if (kind === 'bond') {
      line.textContent = `mean ${fixed(Number(data.length_nm), 3)} nm · width σ ${fixed(Number(data.sigma_nm), 3)} nm · ${frames} frames at ${fixed(Number(data.temperature_k), 1)} K → length ${fixed(Number(data.length_nm), 3)} nm, K ≈ ${fixed(Number(data.force_constant_kj_mol_nm2), 0)} kJ/mol/nm². Starting guess, not a fit.`;
      use.textContent = bondFormValue() === 'spring' ? 'Use this guess' : 'Use mean length';
    } else {
      line.textContent = `phase ${fixed(Number(data.phase_deg), 1)}°, K ≈ ${fixed(Number(data.force_constant_kj_mol), 1)} kJ/mol, multiplicity ${data.multiplicity} · ${frames} frames at ${fixed(Number(data.temperature_k), 1)} K. Starting guess, not a fit.`;
      use.textContent = 'Use this guess';
    }
  }

  function renderComposerCandidates() {
    const host = $('#optimisation-add-dihedral-candidates');
    if (!host) return;
    const connections = composerConnections();
    const existing = composerDihedralKeys();
    const adjacency = new Map();
    for (const key of connections) {
      const [a, b] = key.split('|');
      if (!a || !b) continue;
      if (!adjacency.has(a)) adjacency.set(a, []);
      if (!adjacency.has(b)) adjacency.set(b, []);
      adjacency.get(a).push(b);
      adjacency.get(b).push(a);
    }
    const seen = new Set();
    const candidates = [];
    for (const a of physicalExports()) {
      for (const b of adjacency.get(a) || []) {
        for (const c of adjacency.get(b) || []) {
          if (c === a || c === b) continue;
          for (const d of adjacency.get(c) || []) {
            if (d === a || d === b || d === c) continue;
            const picks = [a, b, c, d];
            const forward = picks.join('|');
            const reverse = [...picks].reverse().join('|');
            if (existing.has(forward) || existing.has(reverse)) continue;
            const canonical = forward < reverse ? forward : reverse;
            if (seen.has(canonical)) continue;
            seen.add(canonical);
            candidates.push(picks);
          }
        }
      }
    }
    candidates.sort((left, right) => left.join(' – ').localeCompare(right.join(' – ')));
    state.composer.candidates = candidates.slice(0, 6);
    host.replaceChildren();
    if (!state.composer.candidates.length) {
      const note = document.createElement('span');
      note.className = 'hint';
      note.textContent = 'No missing torsion on the current chain; pick four beads below.';
      host.appendChild(note);
      return;
    }
    for (const picks of state.composer.candidates) {
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'optimisation-torsion-candidate';
      button.dataset.beads = picks.join(' ');
      button.textContent = picks.join(' – ');
      host.appendChild(button);
    }
  }

  function renderComposer() {
    if (!state.composer.open) return;
    const mode = state.composer.mode;
    const picks = composerPicks();
    const title = $('#optimisation-add-title');
    if (title) title.textContent = mode === 'bond' ? 'Add a bond or constraint' : 'Add a dihedral';
    const bondPanel = $('#optimisation-add-bond-panel');
    const dihPanel = $('#optimisation-add-dihedral-panel');
    if (bondPanel) bondPanel.hidden = mode !== 'bond';
    if (dihPanel) dihPanel.hidden = mode !== 'dihedral';
    if (mode === 'bond') {
      el('optimisation-add-bond-a').value = picks[0] || '';
      el('optimisation-add-bond-b').value = picks[1] || '';
      const spring = bondFormValue() === 'spring';
      $('#optimisation-add-bond-k-label').hidden = !spring;
      $('#optimisation-add-bond-form-note').textContent = spring
        ? 'A Spring gets a length and K. Rigid adds a constraint with only the length.'
        : 'Rigid adds a constraint: only the length is used, and no K is stored.';
      el('optimisation-add-bond-stage').disabled = !composerBondState().valid;
      renderComposerGuess('bond');
    } else {
      ['a', 'b', 'c', 'd'].forEach((suffix, index) => {
        el(`optimisation-add-dih-${suffix}`).value = picks[index] || '';
      });
      el('optimisation-add-dih-stage').disabled = !composerDihedralState().valid;
      renderComposerGuess('dihedral');
      const candidates = $('#optimisation-add-dihedral-candidates');
      if (candidates) {
        for (const button of all('button[data-beads]', candidates)) {
          button.setAttribute('aria-pressed', String(button.dataset.beads === picks.join(' ')));
        }
      }
    }
    renderComposerPreview();
  }

  function openComposer(mode) {
    const revision = currentRevision();
    const detail = revision ? modelRevision(revision.revision) : null;
    if (!revision || !detail?.parameters_editable) {
      say('Choose an editable revision before adding a term.');
      return;
    }
    state.composer.open = true;
    state.composer.mode = mode;
    state.composer.picks = [];
    state.composer.bondGuess = null;
    state.composer.dihGuess = null;
    state.composer.candidates = [];
    const section = el('optimisation-add-term');
    if (section) section.hidden = false;
    populateComposerSelects();
    if (mode === 'bond') {
      const spring = document.querySelector('input[name="optimisation-add-bond-form"][value="spring"]');
      if (spring) spring.checked = true;
      el('optimisation-add-bond-pin').checked = true;
      el('optimisation-add-bond-length').value = '';
      el('optimisation-add-bond-k').value = '';
    } else {
      renderComposerCandidates();
      el('optimisation-add-dih-phase').value = '';
      el('optimisation-add-dih-k').value = '';
      el('optimisation-add-dih-multiplicity').value = '1';
    }
    state.composer.bondGuess = null;
    state.composer.dihGuess = null;
    const bondBox = el('optimisation-add-bond-guess-box');
    const dihBox = el('optimisation-add-dih-guess-box');
    if (bondBox) bondBox.hidden = true;
    if (dihBox) dihBox.hidden = true;
    const status = composerStatus(mode);
    if (status) status.textContent = '';
    const other = composerStatus(mode === 'bond' ? 'dihedral' : 'bond');
    if (other) other.textContent = '';
    renderComposer();
    requestAnimationFrame(() => {
      if (state.composer.open) {
        renderComposerPreview();
        state.previewPlot?.resize();
      }
    });
  }

  function closeComposer() {
    state.composer.open = false;
    state.composer.picks = [];
    state.composer.bondGuess = null;
    state.composer.dihGuess = null;
    const section = el('optimisation-add-term');
    if (section) section.hidden = true;
  }

  async function requestComposerGuess(kind) {
    const picks = composerPicks();
    const need = kind === 'bond' ? 2 : 4;
    const status = composerStatus(kind);
    if (picks.length !== need) {
      if (status) setText(status, kind === 'bond' ? 'Pick two beads first, then ask for a starting guess.' : 'Pick four beads first, then ask for a starting guess.');
      return;
    }
    if (!state.parameterization || state.selectedRevision === null) return;
    const button = el(kind === 'bond' ? 'optimisation-add-bond-guess' : 'optimisation-add-dih-guess');
    const revision = state.selectedRevision;
    const generation = state.generation;
    const expected = picks.join(',');
    if (button) button.disabled = true;
    if (status) setText(status, 'Reading the stored mapped AA trajectory for a starting guess…');
    try {
      const query = new URLSearchParams({revision: String(revision),
        kind: kind === 'bond' ? 'bond' : 'dihedral', beads: expected});
      const data = await api('/api/parameterization/optimisation/'
        + encodeURIComponent(state.parameterization) + '/starting-guess?' + query);
      if (!state.composer.open || state.composer.mode !== kind || composerPicks().join(',') !== expected
          || state.selectedRevision !== revision || state.generation !== generation) return;
      if (kind === 'bond') state.composer.bondGuess = data;
      else state.composer.dihGuess = data;
      renderComposer();
      if (status) setText(status, data.available
        ? 'Starting guess ready. Use it or type your own values.'
        : (data.reason || 'No AA starting guess is available.'));
    } catch (error) {
      if (!state.composer.open || state.composer.mode !== kind || composerPicks().join(',') !== expected
          || state.selectedRevision !== revision || state.generation !== generation) return;
      const data = {available: false, reason: `No AA starting guess: ${error.message}`};
      if (kind === 'bond') state.composer.bondGuess = data;
      else state.composer.dihGuess = data;
      renderComposer();
      if (status) setText(status, data.reason);
    } finally {
      if (button) button.disabled = false;
    }
  }

  function useComposerGuess(kind) {
    const data = kind === 'bond' ? state.composer.bondGuess : state.composer.dihGuess;
    if (!data?.available) return;
    const status = composerStatus(kind);
    if (kind === 'bond') {
      const length = Number(data.length_nm);
      el('optimisation-add-bond-length').value = String(Number(length.toFixed(3)));
      if (bondFormValue() === 'spring') {
        el('optimisation-add-bond-k').value = String(Number(Number(data.force_constant_kj_mol_nm2).toFixed(2)));
      }
      if (status) setText(status, 'Filled the AA starting guess (not a fit).');
    } else {
      el('optimisation-add-dih-phase').value = String(Number(Number(data.phase_deg).toFixed(2)));
      el('optimisation-add-dih-k').value = String(Number(Number(data.force_constant_kj_mol).toFixed(2)));
      el('optimisation-add-dih-multiplicity').value = String(Number(data.multiplicity));
      if (status) setText(status, 'Filled the AA starting guess (not a fit).');
    }
    renderComposer();
  }

  function stageComposerAddition() {
    if (!state.composer.open) return;
    const mode = state.composer.mode;
    const picks = composerPicks();
    const status = composerStatus(mode);
    if (mode === 'bond') {
      const stateBond = composerBondState();
      if (!stateBond.valid) {
        if (status) setText(status, stateBond.text);
        return;
      }
      state.additions.push({
        id: state.additionSeq++, kind: 'bond', beads: [...picks], form: bondFormValue(),
        length: Number(el('optimisation-add-bond-length').value),
        k: bondFormValue() === 'spring' ? Number(el('optimisation-add-bond-k').value) : null,
        keepForm: Boolean(el('optimisation-add-bond-pin').checked),
      });
      state.composer.picks = [];
      resetComposerValues();
      renderComposer();
      if (status) setText(status, `${picks[0]} – ${picks[1]} added to the draft. Save the new revision to write it.`);
    } else {
      const stateDih = composerDihedralState();
      if (!stateDih.valid) {
        if (status) setText(status, stateDih.text);
        return;
      }
      state.additions.push({
        id: state.additionSeq++, kind: 'dihedral', beads: [...picks],
        phase: Number(el('optimisation-add-dih-phase').value),
        k: Number(el('optimisation-add-dih-k').value),
        multiplicity: Number(el('optimisation-add-dih-multiplicity').value),
      });
      state.composer.picks = [];
      resetComposerValues();
      renderComposerCandidates();
      renderComposer();
      if (status) setText(status, `${picks.join(' – ')} added to the draft. Save the new revision to write it.`);
    }
    renderTerms();
    updateActions();
  }

  function onComposerSelectChange() {
    if (!state.composer.open) return;
    const mode = state.composer.mode;
    const ids = mode === 'bond'
      ? ['optimisation-add-bond-a', 'optimisation-add-bond-b']
      : ['optimisation-add-dih-a', 'optimisation-add-dih-b', 'optimisation-add-dih-c', 'optimisation-add-dih-d'];
    setComposerPicks(ids.map(id => el(id)?.value || '').filter(Boolean));
    resetComposerValues();
    renderComposer();
  }

  function onComposerCandidate(event) {
    const button = event.target.closest?.('button[data-beads]');
    if (!button || !state.composer.open || state.composer.mode !== 'dihedral') return;
    state.composer.picks = button.dataset.beads.split(' ').slice(0, 4);
    resetComposerValues();
    renderComposer();
  }

  function wireComposer() {
    el('optimisation-open-bond')?.addEventListener('click', () => openComposer('bond'));
    el('optimisation-open-dihedral')?.addEventListener('click', () => openComposer('dihedral'));
    $('#optimisation-add-close')?.addEventListener('click', closeComposer);
    $('#optimisation-add-clear')?.addEventListener('click', () => {
      if (!state.composer.open) return;
      state.composer.picks = [];
      resetComposerValues();
      renderComposer();
    });
    for (const id of ['optimisation-add-bond-a', 'optimisation-add-bond-b',
                      'optimisation-add-dih-a', 'optimisation-add-dih-b',
                      'optimisation-add-dih-c', 'optimisation-add-dih-d']) {
      el(id)?.addEventListener('change', onComposerSelectChange);
    }
    $('#optimisation-add-dihedral-candidates')?.addEventListener('click', onComposerCandidate);
    for (const input of all('input[name="optimisation-add-bond-form"]')) {
      input.addEventListener('change', () => { if (state.composer.open) renderComposer(); });
    }
    el('optimisation-add-bond-guess')?.addEventListener('click', () => void requestComposerGuess('bond'));
    el('optimisation-add-dih-guess')?.addEventListener('click', () => void requestComposerGuess('dihedral'));
    el('optimisation-add-bond-use-guess')?.addEventListener('click', () => useComposerGuess('bond'));
    el('optimisation-add-dih-use-guess')?.addEventListener('click', () => useComposerGuess('dihedral'));
    el('optimisation-add-bond-stage')?.addEventListener('click', stageComposerAddition);
    el('optimisation-add-dih-stage')?.addEventListener('click', stageComposerAddition);
  }

  // ---- wiring -----------------------------------------------------------------------------------------------

  function selectTerm(key) {
    if (state.selectedTermKey === key) return;
    state.selectedTermKey = key;
    renderTerms();
    renderMoleculePlot();
    renderTermDetail();
  }

  function selectRevision(number) {
    if (state.selectedRevision === number) return;
    state.selectedRevision = number;
    state.selectedRunId = null;
    state.selectedTermKey = null;
    state.selectedTerms.clear();
    state.manualEdits.clear();
    state.manualMessage = '';
    state.preferredRevision = null;
    resetDraftState();
    const revision = revisions().find(item => item.revision === number);
    const runs = revision?.runs || [];
    const run = runs.find(item => item.status === 'completed') || runs[0] || null;
    state.selectedRunId = run ? run.id : null;
    renderAll();
  }

  function wire() {
    if (state.wired) return;
    state.wired = true;
    el('optimisation-model')?.addEventListener('change', event => {
      if (event.target.value) void loadModel(event.target.value);
    });
    el('optimisation-refresh')?.addEventListener('click', () => {
      if (!state.loading) void loadModels({preserve: true});
    });
    el('optimisation-rounds')?.addEventListener('click', event => {
      const button = event.target.closest?.('button[data-revision]');
      if (button) selectRevision(Number(button.dataset.revision));
    });
    el('optimisation-round-summary')?.addEventListener('change', event => {
      const select = event.target.closest?.('#optimisation-run-select');
      if (!select) return;
      state.selectedRunId = select.value;
      updateTermsSummary();
      renderSasa();
      renderTerms();
      renderMoleculePlot();
      renderTermDetail();
      renderActions();
    });
    el('optimisation-terms')?.addEventListener('change', event => {
      const box = event.target.closest?.('input[data-fit-term]');
      if (box) {
        if (box.checked) state.selectedTerms.add(box.dataset.fitTerm);
        else state.selectedTerms.delete(box.dataset.fitTerm);
        updateTermsSummary();
        updateActions();
        return;
      }
      if (event.target.closest?.('input[data-form-pair]')) {
        onFormChoice(event);
        return;
      }
      if (event.target.closest?.('input.optimisation-pin-check')) {
        onPinChange(event);
        return;
      }
      if (event.target.closest?.('input.optimisation-form-input')) {
        renderTerms();
        updateActions();
      }
    });
    el('optimisation-terms')?.addEventListener('input', event => {
      if (event.target.closest?.('input.optimisation-form-input')) onFormInput(event);
      else onManualInput(event);
    });
    el('optimisation-terms')?.addEventListener('click', event => {
      if (event.target.closest?.('.optimisation-use-form-guess')) {
        applyFormGuess(event);
        return;
      }
      const remove = event.target.closest?.('.optimisation-remove-addition');
      if (remove) {
        state.additions = state.additions.filter(item => String(item.id) !== remove.dataset.additionId);
        state.manualMessage = '';
        renderTerms();
        updateActions();
        return;
      }
      if (event.target.closest?.('input, label, select, a, button')) return;
      const row = event.target.closest?.('tr[data-term-key]');
      if (row) selectTerm(row.dataset.termKey);
    });
    el('optimisation-terms')?.addEventListener('keydown', event => {
      if (event.target.closest?.('input, label, select, a, button')) return;
      if (!['Enter', ' '].includes(event.key)) return;
      const row = event.target.closest?.('tr[data-term-key]');
      if (!row) return;
      event.preventDefault();
      selectTerm(row.dataset.termKey);
    });
    el('optimisation-engine')?.addEventListener('change', event => {
      state.engine = event.target.value || null;
      if (state.engine !== 'fast-forward') {
        for (const key of [...state.selectedTerms]) {
          if (key.startsWith('constraints:')) state.selectedTerms.delete(key);
        }
      }
      renderTerms();
      updateActions();
    });
    el('optimisation-start-fit')?.addEventListener('click', () => void startFit());
    el('optimisation-queue-run')?.addEventListener('click', () => void queueVerification());
    el('optimisation-save-manual')?.addEventListener('click', () => void saveManual());
    $('.optimisation-preset-load')?.addEventListener('click', loadChosenPreset);
    $('.optimisation-preset-save')?.addEventListener('click', () => void savePreset());
    $('.optimisation-preset-delete')?.addEventListener('click', () => void deletePreset());
    wireComposer();
  }

  async function mount() {
    if (!el('optimisation')) return;
    wire();
    await loadEngines();
    await loadRunSettingsOptions();
    await loadPresets();
    await loadModels({preserve: Boolean(state.modelFile)});
  }

  return {mount, reload: () => loadModels({preserve: true})};
}
