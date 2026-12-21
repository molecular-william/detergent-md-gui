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

export function createOptimisation() {
  const el = id => document.getElementById(id);
  const state = {
    wired: false, models: [], model: null, modelFile: null, parameterization: null, rounds: null,
    engines: [], engine: null, engineRevision: undefined,
    selectedRevision: null, selectedRunId: null, selectedTermKey: null, selectedTerms: new Set(),
    preferredRevision: null, generation: 0, loading: false,
    fitJob: null, fitTimer: null, refreshTimer: null, chartToken: 0, sasaToken: 0,
    autoRequested: new Set(), busyFit: false, queueing: false,
    manualEdits: new Map(), savingManual: false,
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
  const fallbackTerms = revision => (modelRevision(revision)?.terms || [])
    .filter(term => KINDS.has(term.kind))
    .map(term => blankTerm(term, 'No verification run has compared this revision yet.'));
  const currentTerms = () => {
    const run = currentRun();
    if (run) return run.terms || [];
    return fallbackTerms(state.selectedRevision);
  };
  const effectiveTarget = term => term.id || null;
  const effectiveParameters = term => term.parameters || [];
  const shadowedBond = term => term.kind === 'bonds' && Boolean(term.constraint);
  const manualEditable = (term, detail) => Boolean(effectiveTarget(term) && detail
    && detail.parameters_editable && !shadowedBond(term));
  const selectedTerms = () => currentTerms()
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
    }
    state.selectedRevision = revision.revision;
    state.preferredRevision = null;
    const runs = revision.runs || [];
    const previousRun = state.selectedRunId;
    let run = previousRun && runs.find(item => item.id === previousRun);
    if (!run) run = runs.find(item => item.status === 'completed') || runs[0] || null;
    state.selectedRunId = run ? run.id : null;
  }

  async function loadStructure(moleculeId) {
    if (!moleculeId) return null;
    try {
      const payload = await cachedApi('/api/mappings/context?molecule_id=' + encodeURIComponent(moleculeId),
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
        loadStructure(model.mapping?.molecule_id),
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
        state.selectedTerms.clear(); state.manualEdits.clear();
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
        const term = currentTerms().find(item => item.id === id);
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
    const terms = (detail.terms || [])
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
    const selected = currentTerms().find(term => termKey(term) === state.selectedTermKey);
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
    const terms = currentTerms();
    const run = currentRun();
    const selected = terms.find(term => termKey(term) === state.selectedTermKey);
    const parts = [];
    if (terms.length) parts.push(`${terms.length} term${terms.length === 1 ? '' : 's'} · ${state.selectedTerms.size} ticked`);
    if (state.manualEdits.size) parts.push(`${state.manualEdits.size} edited by hand`);
    if (selected) parts.push(`selected term: ${KIND_LABEL[selected.kind] || selected.kind} ${selected.beads.join(' – ')}`);
    if (run) parts.push(analysisLine(run.analysis_states));
    else parts.push('no verification run yet');
    setText(host, parts.join(' · '));
  }

  function parameterCellHtml(term, detail, types) {
    const editable = manualEditable(term, detail);
    if (!editable) {
      const text = cell(formatParameters(term));
      return term.constraint
        ? `${text}<span class="optimisation-param-note">simulated as a rigid constraint; edit its constraint row</span>`
        : text;
    }
    const original = effectiveParameters(term).map(value => String(value));
    const edit = state.manualEdits.get(termKey(term));
    const values = edit?.raw || original;
    const label = term.constraint ? 'constraint' : (term.kind || 'term');
    const inputs = values.map((value, index) => `<input type="number" step="any"
      class="optimisation-edit-input${edit?.invalid ? ' is-invalid' : ''}"
      data-param-index="${index}" data-term-key="${cell(termKey(term))}" value="${cell(value)}"
      aria-label="${cell(`${beadLine(term.beads || [], types)} ${label} parameter ${index + 1}`)}"
      aria-invalid="${edit?.invalid ? 'true' : 'false'}">`).join('');
    const note = '';
    return `<span class="optimisation-param-inputs">${inputs}</span>${note}`;
  }

  function renderTerms() {
    const host = el('optimisation-terms');
    if (!host) return;
    const terms = currentTerms();
    if (!terms.length) {
      host.innerHTML = `<p class="hint">${currentRun() ? 'This revision has no constraint, bond, angle or dihedral terms to compare.' : 'No constraint, bond, angle or dihedral terms are stored in this revision.'}</p>`;
      updateTermsSummary();
      return;
    }
    const keys = new Set(terms.map(term => termKey(term)));
    if (!state.selectedTermKey || !keys.has(state.selectedTermKey)) state.selectedTermKey = termKey(terms[0]);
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
      const fitDisabled = term.kind === 'constraints' && state.engine !== 'fast-forward';
      return `<tr class="optimisation-term-row${selected ? ' is-selected' : ''}" data-term-key="${cell(key)}" tabindex="0">
        <td class="optimisation-fit-cell"><input type="checkbox" class="optimisation-fit" data-fit-term="${cell(key)}"${checked}${fitDisabled ? ' disabled' : ''}
          aria-label="Fit ${cell(beadLine(beads, types) || key)}"${fitDisabled ? ' title="Constraints can only be fit with Fast-Forward"' : ''}></td>
        <td class="optimisation-term-cell"><b>${cell(beads.join(' – '))}</b><span>${cell(sub)}</span></td>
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
    host.innerHTML = `<div class="table-scroll"><table class="optimisation-terms-table" aria-label="Constraints, flexible terms and their distributions">
      <thead><tr><th><span class="sr-only">Fit</span></th><th>Term</th><th class="optimisation-params-cell">Parameters</th><th>AA centre</th><th>CG centre</th>
      <th>Δ centre</th><th>Width CG / AA</th><th>Overlap</th><th>Wasserstein</th><th>Hellinger</th><th>Reading</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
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
    const term = currentTerms().find(item => termKey(item) === state.selectedTermKey);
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
    const constraintNote = term.constraint
      ? `<p class="hint"><b>Simulated as a constraint.</b> CG runs use ${cell(beadLine(term.beads, types))}
         as a rigid constraint (${cell((term.constraint.parameters || []).join(' '))} nm), not the fitted spring
         (${cell(formatParameters(term))}); edit the constraint row to change the length the simulation uses.</p>`
      : '';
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
    const count = edits.length;
    if (edits.some(edit => edit.invalid)) {
      return {enabled: false, reason: 'Enter a number for every edited parameter.',
              edits: [], count, revision, detail};
    }
    if (!count) {
      return {enabled: false, reason: 'Change a value in the Parameters column to save a new revision.',
              edits: [], count, revision, detail};
    }
    if (!detail.revision_sha256) {
      return {enabled: false, reason: 'This revision does not publish its digest; refresh the panel.',
              edits: [], count, revision, detail};
    }
    return {enabled: true, reason: '', revision, detail, count,
            edits: edits.map(({id, parameters}) => ({id, parameters}))};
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

    const reference = detail?.aa_reference?.run_id || '';
    let copy;
    if (!revision) copy = 'Select a revision and tick the terms to fit.';
    else if (!reference) copy = `Revision ${revision.revision} records no AA reference; fit it from Auto Param. or choose a revision that has one.`;
    else if (!count) copy = `Tick at least one term from revision ${revision.revision} to fit.`;
    else copy = `Fits the ${count} ticked term${count === 1 ? '' : 's'} from revision ${revision.revision} against ${reference}. All other terms are carried from revision ${revision.revision}. The fit makes a new revision; it starts no simulation.`;
    if (fitCopy) setText(fitCopy, copy);
    if (fitButton) {
      fitButton.textContent = count ? `Start next fit (${count} term${count === 1 ? '' : 's'})` : 'Start next fit';
      fitButton.disabled = !revision || !reference || !count || !state.engine || state.loading || fitActive();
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
      manualText = `Saves ${manual.count} changed term${manual.count === 1 ? '' : 's'} from revision ${revision.revision}
        as a new revision; revision ${revision.revision} stays unchanged. No fit engine is needed for the edit.`;
    }
    if (manualCopy) setText(manualCopy, manualText);
    if (manualButton) {
      manualButton.textContent = manual.count
        ? `Save new revision (${manual.count} term${manual.count === 1 ? '' : 's'})`
        : 'Save new revision';
      manualButton.disabled = !manual.enabled || state.loading || state.savingManual;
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
    if (!input) return;
    const row = input.closest?.('tr[data-term-key]');
    if (!row) return;
    const key = row.dataset.termKey;
    const term = currentTerms().find(item => termKey(item) === key);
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
      const answer = await api('/api/bonded-parameterizations/' + encodeURIComponent(state.parameterization) + '/terms', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body), timeoutMs: 120000,
      });
      const newRevision = answer.current?.revision ?? answer.revision ?? null;
      state.manualEdits.clear();
      state.preferredRevision = newRevision;
      state.selectedRevision = null; state.selectedRunId = null; state.selectedTermKey = null;
      state.selectedTerms.clear();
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
        const body = {
          run_type: 'cg', molecule_id: molecule, detergent: molecule,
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
      if (!box) return;
      if (box.checked) state.selectedTerms.add(box.dataset.fitTerm);
      else state.selectedTerms.delete(box.dataset.fitTerm);
      updateTermsSummary();
      updateActions();
    });
    el('optimisation-terms')?.addEventListener('input', onManualInput);
    el('optimisation-terms')?.addEventListener('click', event => {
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
