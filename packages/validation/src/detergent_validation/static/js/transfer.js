// The Thermodynamic Integration (internal id water-octanol) door.
//
// It collects the settings `execution/adapters/transfer.py` reads and posts them to `POST /api/transfer/runs` -- one
// run owning one solvent's lambda windows, built and sampled by the run type's own driver. Nothing scientific is
// computed here: the model list, its facts, the defaults, the bounds, the finished runs' solvation free energies and
// the paired partition coefficient table are the server's answers, rendered. The one arithmetic this panel does is
// the cost line.
//
// Controls are reached through `form.elements` and class hooks, never through panel-only ids: the DOM-id guard
// renders this page's ids in both directions and an id nothing addresses fails it.
import { $, setText, notice, cachedApi, api, post } from '/static/js/shared.js';

//: The measured throughput of a transfer box on this host (`06_windows`'s own logs: 2 477 ns/day for the octanol
//: box). The catalogue's defaults are the run's, not this number's, so the estimate says what it is measured on.
const FALLBACK_NS_PER_DAY = 2400.0;

export function createWaterOctanol() {
  let catalogue = null;
  let wired = false;
  let busy = false;
  let presets = [];
  let appliedPreset = null;
  let presetsGeneration = 0;
  //: The partition table's own answer: the solvent options its last response named, and one fetch per change.
  let partitionSolvents = [];
  let partitionGeneration = 0;

  const panel = () => $('.transfer-layout');
  const controls = () => (panel() ? panel().elements : {});
  const models = () => (catalogue || {}).models || [];
  const classId = () => controls().transfer_molecule_class?.value || 'own';
  const classInfo = () => ((catalogue || {}).classes || []).find(item => item.id === classId()) || null;
  const isReference = () => classId() !== 'own';
  const entries = () => (classInfo() || {}).entries || [];
  const selected = () => models().find(model => model.record === controls().transfer_parameterization?.value) || null;
  const selectedEntry = () => entries().find(item => item.id === controls().transfer_parameterization?.value)
    || (isReference() ? entries()[0] || null : null);
  const chosen = () => (isReference() ? selectedEntry() : selected());
  const gpuControls = () => Array.from(panel()?.querySelectorAll('.transfer-gpu-option input') || []);
  const selectedGpus = () => gpuControls()
    .filter(input => input.checked)
    .map(input => Number(input.value))
    .filter(value => Number.isInteger(value));

  const capitalise = value => {
    const text = String(value || '');
    return text ? text.charAt(0).toUpperCase() + text.slice(1) : '';
  };
  const catalogueSolvents = () => {
    const data = catalogue || {};
    if (Array.isArray(data.solvent_options) && data.solvent_options.length) {
      return data.solvent_options.map(item => ({
        id: String(item.id || item),
        label: String(item.label || capitalise(item.id || item)),
      }));
    }
    return (data.solvents || []).map(id => ({id: String(id), label: capitalise(id)}));
  };
  const solventLabel = id => (catalogueSolvents().find(item => item.id === String(id))?.label
    || capitalise(id) || 'Water');
  const partitionCard = () => $('.transfer-partition');
  const partitionClasses = {
    molecule: 'transfer-partition-molecule-filter',
    from: 'transfer-partition-from',
    to: 'transfer-partition-to',
  };
  const partitionSelect = role => $(`.${partitionClasses[role]}`, partitionCard());
  const partitionSolventLabel = id => {
    const found = partitionSolvents.find(item => item.id === String(id));
    return found ? found.label : solventLabel(id);
  };

  function parseLambdas() {
    const text = String(controls().transfer_lambdas_text?.value || '');
    return text.split(/[\s,]+/).filter(Boolean).map(Number);
  }

  function validLambdas(values) {
    if (values.length < 2 || values[0] !== 0 || values[values.length - 1] !== 1) return false;
    return values.every((value, index) => Number.isFinite(value) && (index === 0 || value > values[index - 1]));
  }

  function durations() {
    const production = Number(controls().transfer_production_ns?.value) || 0;
    const equilibration = Number(controls().transfer_equilibration_ns?.value) || 0;
    return {production, equilibration};
  }

  const numberOr = (control, fallback) => {
    const raw = control?.value;
    return raw === undefined || raw === null || raw === '' ? fallback : Number(raw);
  };

  function runSettings() {
    const c = controls();
    const {production, equilibration} = durations();
    const gpus = selectedGpus();
    const settings = {
      transfer_solvent: c.transfer_solvent?.value || 'water',
      transfer_lambdas: parseLambdas(),
      transfer_temperature_k: Number(c.transfer_temperature_k?.value || 300),
      transfer_production_ps: production * 1000,
      transfer_equilibration_ps: equilibration * 1000,
      transfer_box_nm: Number(c.transfer_box_nm?.value || 6),
      nstlog: Number(c.transfer_nstlog?.value || 1000),
      nstenergy: Number(c.transfer_nstenergy?.value || 1000),
      nstlist: Number(c.transfer_nstlist?.value || 20),
      nstcomm: Number(c.transfer_nstcomm?.value || 100),
      rlist: Number(c.transfer_rlist?.value || 1.35),
      rcoulomb: Number(c.transfer_rcoulomb?.value || 1.1),
      rvdw: Number(c.transfer_rvdw?.value || 1.1),
      mdrun_ntomp: Number(c.transfer_mdrun_ntomp?.value || 8),
      mdrun_ranks: Number(c.transfer_mdrun_ranks?.value || 1),
      mdrun_gpu: gpus.length ? gpus[0] : 0,
      mdrun_cpt: Number(c.transfer_mdrun_cpt?.value || 10),
      mdrun_stepout: Number(c.transfer_mdrun_stepout?.value || 100),
      mdrun_nb: c.transfer_mdrun_nb?.value || 'auto',
      mdrun_update: c.transfer_mdrun_update?.value || 'auto',
      sc_alpha: numberOr(c.transfer_sc_alpha, 0.5),
      sc_power: numberOr(c.transfer_sc_power, 1),
      sc_r_power: numberOr(c.transfer_sc_r_power, 6),
    };
    if (gpuControls().length) settings.mdrun_gpus = gpus;
    return settings;
  }

  function renderSolvents() {
    const select = controls().transfer_solvent;
    if (!select) return;
    const options = catalogueSolvents();
    if (!options.length) return;
    const previous = select.value;
    const defaults = (catalogue || {}).defaults || {};
    const wanted = options.some(item => item.id === previous) ? previous
      : (defaults.transfer_solvent || 'water');
    select.replaceChildren(...options.map(item => new Option(item.label, item.id)));
    if (options.some(item => item.id === wanted)) select.value = wanted;
    else select.value = options[0].id;
  }

  function renderParameterizations() {
    const select = controls().transfer_parameterization;
    if (!select) return;
    if (isReference()) {
      const list = entries();
      const imported = classId() === 'imported';
      const options = list.map(item => {
        const label = imported
          ? `${item.name || item.id}${item.molecule ? ' · ' + item.molecule : ''} · ${item.beads} beads${item.eligible ? '' : ' · ineligible'}`
          : `${item.id} · ${item.beads} beads${item.eligible ? '' : ' · charged'}`;
        const option = new Option(label, item.id);
        option.disabled = !item.eligible;
        if (!item.eligible) option.title = item.reason || '';
        return option;
      });
      if (!options.length) {
        options.push(new Option(classInfo()?.reason || 'No published reference is installed', ''));
      }
      select.replaceChildren(...options);
      const first = list.find(item => item.eligible) || list[0];
      select.value = first ? first.id : '';
      return;
    }
    const options = models().map(model => new Option(
      `${model.record} · ${model.molecule} · ${model.beads} beads`, model.record));
    select.replaceChildren(...(options.length ? options : [new Option('No parameterized molecule is available', '')]));
    // The first usable model opens selected: the panel is usable without a decision nobody has made yet.
    if (options.length) select.value = options[0].value;
  }

  function renderGpus() {
    const body = $('.transfer-gpu-options', panel());
    if (!body) return;
    const devices = (catalogue || {}).gpus || [];
    if (!devices.length) {
      body.replaceChildren();
      return;
    }
    const defaults = new Set(((catalogue || {}).default_gpus || devices.map(device => device.index)).map(Number));
    body.replaceChildren(...devices.map(device => {
      const label = document.createElement('label');
      label.className = 'transfer-gpu-option';
      const input = document.createElement('input');
      input.type = 'checkbox';
      input.name = 'transfer_gpu';
      input.value = String(device.index);
      input.checked = defaults.has(Number(device.index));
      label.append(input, document.createTextNode(
        ' GPU ' + device.index + (device.name ? ' — ' + device.name : '')));
      return label;
    }));
  }

  function render() {
    const reference = isReference();
    const model = chosen();
    const entry = reference ? model : null;
    const lambdas = parseLambdas();
    const good = validLambdas(lambdas);
    const {production, equilibration} = durations();
    const windows = good ? lambdas.length : 0;
    const perWindow = production + equilibration;
    const total = perWindow * windows;
    const solvent = solventLabel(controls().transfer_solvent?.value || 'water');
    const gpus = selectedGpus();
    const gpuChoice = gpuControls();
    const parallel = Math.max(1, Math.min(gpus.length || 1, windows || 1));
    setText($('.transfer-window-count', panel()), String(good ? lambdas.length : '?'));
    setText($('.transfer-pill-windows', panel()), `${good ? lambdas.length : '?'} λ windows`);
    setText($('.transfer-solvent-word', panel()), solvent);
    setText($('.transfer-cost-solvent', panel()), solvent);
    setText($('.transfer-cost-ns', panel()), `${total.toFixed(1)} ns`);
    setText($('.transfer-cost-line', panel()),
      `${good ? lambdas.length : '?'} λ windows × ${perWindow.toFixed(1)} ns per window`
      + ` (${production} ns production + ${equilibration} ns equilibration) in ${solvent}.`
      + (gpus.length > 1 ? ` Windows run across ${gpus.length} GPUs.` : '')
      + ' No trajectory is written: each window keeps its tpr, free-energy xvg, edr, log, checkpoint and structure files.');
    setText($('.transfer-cost-windows', panel()), String(windows));
    setText($('.transfer-cost-gpus', panel()), gpuChoice.length
      ? (gpus.length ? String(gpus.length) : 'none') : 'no GPU reported');
    setText($('.transfer-cost-clock', panel()), `≈ ${(total / (FALLBACK_NS_PER_DAY * parallel) * 24).toFixed(1)} h`);
    setText($('.transfer-summary-solvent', panel()), solvent);
    setText($('.transfer-summary-windows', panel()), `${good ? lambdas.length : '?'}`);
    setText($('.transfer-summary-sampling', panel()),
      good ? `${perWindow.toFixed(1)} ns × ${windows} λ windows` : '—');
    if (model) {
      const imported = reference && classId() === 'imported';
      const molecule = entry ? (imported ? (entry.molecule || entry.id) : entry.id) : model.molecule;
      const summary = entry
        ? (imported ? `${entry.name || entry.id} · ${classInfo()?.label || 'imported'}`
          : `${entry.id} · ${classInfo()?.label || 'reference'}`)
        : `${model.molecule} · rev ${controls().transfer_revision?.value || model.revision}`;
      setText($('.transfer-fact-molecule', panel()), molecule);
      setText($('.transfer-fact-beads', panel()), String(model.beads));
      setText($('.transfer-fact-charge', panel()), String(model.charge));
      setText($('.transfer-fact-frame', panel()),
        entry ? (imported ? 'imported coordinates' : 'built from the reference topology') : 'mapped.gro');
      setText($('.transfer-summary-model', panel()), summary);
      setText($('.transfer-summary-facts', panel()), `${model.beads} · ${model.charge}`);
    }
    const temperature = Number(controls().transfer_temperature_k?.value) || 0;
    setText($('.transfer-summary-temp', panel()), `${temperature} K`);
    setText($('.transfer-summary-gpus', panel()), gpuChoice.length
      ? (gpus.length ? `${gpus.length} selected (${gpus.join(', ')})` : 'none selected')
      : 'no GPU reported — one mdrun at a time');
    const gpuMissing = gpuChoice.length > 0 && !gpus.length;
    setText($('.transfer-review-note', panel()),
      gpuMissing ? 'Select at least one GPU device to launch, or use a host that reports none.' : '');
    const refusal = $('.transfer-refusal', panel());
    let title = '', reason = '';
    if (entry && entry.eligible === false) {
      title = 'This entry cannot be transfer-sampled.';
      reason = entry.reason || 'The transfer protocol decouples uncharged models only.';
    } else if (reference && entries().length === 0) {
      title = 'This reference class has no entry.';
      reason = classInfo()?.reason || 'No published reference is installed.';
    } else if (!good && lambdas.length) {
      title = 'The window list cannot be read.';
      reason = 'The λ list must start at 0, end at 1 and strictly increase.';
    }
    refusal.hidden = !reason;
    if (reason) { setText($('strong', refusal), title); setText($('span', refusal), reason); }
    const eligible = !entry || entry.eligible !== false;
    const ready = Boolean(model) && eligible && good && !gpuMissing
      && temperature >= 200 && temperature <= 400;
    const button = $('.transfer-start', panel());
    button.disabled = !ready || busy;
    setText($('.transfer-review-status', panel()), busy ? 'Queuing…' : ready ? 'Ready' : 'Not ready');
  }

  function renderRevisions() {
    const select = controls().transfer_revision;
    if (!select) return;
    if (isReference()) {
      select.replaceChildren(new Option(classId() === 'imported'
        ? 'Imported CG model (no revisions)' : 'Published reference (no revisions)', ''));
      select.disabled = true;
      return;
    }
    const model = selected();
    select.disabled = false;
    const revisions = (model && model.revisions) || [];
    select.replaceChildren(...revisions.map(item => new Option(
      `revision ${item.revision}${item.current ? ' · current' : ''}`, String(item.revision))));
    if (model) select.value = String(model.revision);
  }

  function parameterizationLabel(run) {
    const model = run.parameterization;
    if (!model || typeof model !== 'object') return '—';
    if (model.kind === 'imported' || model.molecule_class === 'imported') {
      return `Imported · ${model.name || model.imported_id || '—'}`;
    }
    if (model.reference || ['sugars', 'lipids', 'small-molecules'].includes(model.molecule_class)) {
      return 'M3 Reference';
    }
    const revision = model.revision;
    if (revision === null || revision === undefined) return model.record || model.name || '—';
    return model.record ? `${model.record} · rev ${revision}` : `rev ${revision}`;
  }

  function fillFormFromSettings(settings) {
    const set = (name, value) => {
      const control = controls()[name];
      if (control && value !== undefined && value !== null) control.value = String(value);
    };
    set('transfer_solvent', settings.transfer_solvent);
    set('transfer_temperature_k', settings.transfer_temperature_k);
    if (settings.transfer_production_ps !== undefined && settings.transfer_production_ps !== null) {
      set('transfer_production_ns', Number(settings.transfer_production_ps) / 1000);
    }
    if (settings.transfer_equilibration_ps !== undefined && settings.transfer_equilibration_ps !== null) {
      set('transfer_equilibration_ns', Number(settings.transfer_equilibration_ps) / 1000);
    }
    if (Array.isArray(settings.transfer_lambdas)) {
      set('transfer_lambdas_text', settings.transfer_lambdas.join(', '));
    }
    set('transfer_box_nm', settings.transfer_box_nm);
    const pool = settings.mdrun_gpus !== undefined && settings.mdrun_gpus !== null && settings.mdrun_gpus !== ''
      ? settings.mdrun_gpus
      : settings.mdrun_gpu;
    if (pool !== undefined && pool !== null && pool !== '') {
      const wanted = new Set(String(Array.isArray(pool) ? pool.join(',') : pool)
        .split(',').map(value => Number(value.trim())).filter(Number.isInteger));
      const boxes = gpuControls();
      if (boxes.length && wanted.size) {
        boxes.forEach(box => { box.checked = wanted.has(Number(box.value)); });
      }
    }
    const fields = [
      ['nstlog', 'transfer_nstlog'], ['nstenergy', 'transfer_nstenergy'], ['nstlist', 'transfer_nstlist'],
      ['nstcomm', 'transfer_nstcomm'], ['rlist', 'transfer_rlist'], ['rcoulomb', 'transfer_rcoulomb'],
      ['rvdw', 'transfer_rvdw'], ['mdrun_ntomp', 'transfer_mdrun_ntomp'], ['mdrun_ranks', 'transfer_mdrun_ranks'],
      ['mdrun_cpt', 'transfer_mdrun_cpt'], ['mdrun_stepout', 'transfer_mdrun_stepout'],
      ['mdrun_nb', 'transfer_mdrun_nb'], ['mdrun_update', 'transfer_mdrun_update'],
      ['sc_alpha', 'transfer_sc_alpha'], ['sc_power', 'transfer_sc_power'], ['sc_r_power', 'transfer_sc_r_power'],
    ];
    for (const [key, name] of fields) set(name, settings[key]);
  }

  function renderPresetMarker() {
    const isDefault = !!presets.find(item => item.id === appliedPreset?.id)?.is_default;
    setText($('.transfer-preset-marker', panel()), appliedPreset
      ? `Applied preset: ${appliedPreset.name}${isDefault ? ' · default' : ''}` : 'Profile defaults');
  }

  function renderPresetOptions() {
    const select = $('.transfer-preset-select', panel());
    if (!select) return;
    const chosen = appliedPreset?.id || '';
    select.replaceChildren(new Option('Profile defaults (no preset)', ''));
    for (const preset of presets) {
      select.append(new Option(`${preset.name}${preset.is_default ? ' · default' : ''}`, preset.id));
    }
    select.value = presets.some(preset => preset.id === chosen) ? chosen : '';
    if (!select.value) appliedPreset = null;
    renderPresetMarker();
  }

  async function loadPresets() {
    const generation = ++presetsGeneration;
    try {
      const answer = await api('/api/setting-presets?' + new URLSearchParams({run_type: 'transfer'}));
      if (generation !== presetsGeneration) return null;
      presets = answer.presets || [];
      renderPresetOptions();
      return answer;
    } catch (error) { notice(error.message); return null; }
  }

  function applyPreset(preset) {
    fillFormFromSettings(preset?.settings || {});
    appliedPreset = {id: preset.id, name: preset.name};
    const select = $('.transfer-preset-select', panel());
    if (select && [...select.options].some(option => option.value === preset.id)) select.value = preset.id;
    renderPresetMarker();
    render();
  }

  async function renderRuns() {
    const body = $('.transfer-run-rows', panel());
    const note = $('.transfer-runs-note', panel());
    try {
      const payload = (await api('/api/jobs?run_type=transfer&view=summary&limit=20')) || {};
      const runs = payload.jobs || [];
      body.replaceChildren();
      for (const run of runs.slice(0, 20)) {
        const row = document.createElement('tr');
        const cells = [run.id.slice(0, 12), run.label || '—', parameterizationLabel(run), run.status || '—'];
        for (const text of cells) {
          const cell = document.createElement('td');
          cell.textContent = text;
          row.append(cell);
        }
        const result = document.createElement('td');
        result.className = 'transfer-run-result';
        result.textContent = '—';
        if (run.status === 'completed') {
          try {
            const analyses = await api(`/api/jobs/${encodeURIComponent(run.id)}/analyses`);
            const found = (analyses || []).filter(task => task.kind === 'transfer-free-energy' && task.result)
              .pop();
            if (found && found.result) {
              const value = found.result.solvation_kj_mol;
              const uncertainty = found.result.uncertainty_kj_mol;
              const hasValue = value !== null && value !== undefined && value !== ''
                && Number.isFinite(Number(value));
              const hasError = uncertainty !== null && uncertainty !== undefined && uncertainty !== ''
                && Number.isFinite(Number(uncertainty));
              if (hasValue) {
                result.textContent = `ΔG_solv ${Number(value).toFixed(1)}`
                  + (hasError ? ` ± ${Number(uncertainty).toFixed(1)}` : '') + ' kJ/mol';
              }
            }
          } catch (error) {
            result.textContent = '—';
          }
        }
        row.append(result);
        body.append(row);
      }
      setText(note, runs.length
        ? 'Read from GET /api/jobs?run_type=transfer. Each run publishes one solvent\'s solvation free energy; the '
          + 'partition coefficient table pairs compatible runs into log P. The full report is in Run view.'
        : 'No thermodynamic integration run yet.');
    } catch (error) {
      setText(note, `The run list could not be read: ${error.message}`);
    }
  }

  // ---------- partition coefficient table: server-paired runs, rendered as given ----------
  function formatSigned(value) {
    if (value === null || value === undefined || value === '') return '—';
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) return '—';
    const sign = parsed > 0 ? '+' : parsed < 0 ? '−' : '';
    return `${sign}${Math.abs(parsed).toFixed(2)}`;
  }

  function formatUncertainty(value) {
    if (value === null || value === undefined || value === '') return '';
    const parsed = Number(value);
    return Number.isFinite(parsed) ? `± ${Math.abs(parsed).toFixed(2)}` : '';
  }

  function formatTemperature(value) {
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) return '—';
    return Number.isInteger(parsed) ? String(parsed) : parsed.toFixed(1);
  }

  function formatNs(ps) {
    if (ps === null || ps === undefined || ps === '') return '';
    const parsed = Number(ps);
    return Number.isFinite(parsed) ? `${(parsed / 1000).toFixed(1)} ns` : '';
  }

  function partitionRow(row) {
    const tr = document.createElement('tr');
    const fromId = row.solvents?.from ?? row.runs?.from?.solvent ?? '';
    const toId = row.solvents?.to ?? row.runs?.to?.solvent ?? '';
    const fromLabel = partitionSolventLabel(fromId);
    const toLabel = partitionSolventLabel(toId);

    const moleculeCell = document.createElement('td');
    const molecule = document.createElement('span');
    molecule.className = 'transfer-partition-molecule';
    molecule.textContent = String(row.molecule ?? '—');
    moleculeCell.append(molecule);
    if (row.latest) {
      const latest = document.createElement('span');
      latest.className = 'transfer-partition-meta';
      latest.textContent = 'latest pairing';
      moleculeCell.append(latest);
    }
    tr.append(moleculeCell);

    const soluteCell = document.createElement('td');
    const solute = row.solute && typeof row.solute === 'object' ? row.solute : {};
    const soluteName = document.createElement('span');
    soluteName.className = 'transfer-partition-model';
    soluteName.textContent = String(solute.record || solute.name || solute.imported_id
      || solute.moleculetype || '—');
    soluteCell.append(soluteName);
    const soluteParts = [];
    if (solute.kind) soluteParts.push(String(solute.kind));
    if (solute.molecule_class && solute.molecule_class !== solute.kind) {
      soluteParts.push(String(solute.molecule_class));
    }
    if (solute.revision !== null && solute.revision !== undefined) {
      soluteParts.push(`revision ${solute.revision}`);
    }
    if (solute.residue) soluteParts.push(String(solute.residue));
    if (soluteParts.length) {
      const soluteMeta = document.createElement('span');
      soluteMeta.className = 'transfer-partition-meta';
      soluteMeta.textContent = soluteParts.join(' · ');
      soluteCell.append(soluteMeta);
    }
    tr.append(soluteCell);

    const routeCell = document.createElement('td');
    const route = document.createElement('span');
    route.className = 'transfer-partition-route';
    route.textContent = `${fromLabel} → ${toLabel}`;
    routeCell.append(route);
    tr.append(routeCell);

    const dgCell = document.createElement('td');
    dgCell.className = 'num';
    const dgValue = document.createElement('span');
    dgValue.className = 'transfer-partition-value';
    dgValue.textContent = formatSigned(row.dG_kj_mol);
    dgCell.append(dgValue);
    const uncertainty = formatUncertainty(row.uncertainty_kj_mol);
    if (uncertainty) {
      const unc = document.createElement('span');
      unc.className = 'transfer-partition-unc';
      unc.textContent = ` ${uncertainty}`;
      dgCell.append(unc);
    }
    tr.append(dgCell);

    const logpCell = document.createElement('td');
    logpCell.className = 'num';
    const logpValue = document.createElement('span');
    logpValue.className = 'transfer-partition-value';
    logpValue.textContent = formatSigned(row.logp);
    logpCell.append(logpValue);
    tr.append(logpCell);

    const tempCell = document.createElement('td');
    tempCell.className = 'num';
    tempCell.textContent = formatTemperature(row.temperature_k);
    tr.append(tempCell);

    const runsCell = document.createElement('td');
    for (const [side, solventName] of [['from', fromLabel], ['to', toLabel]]) {
      const run = row.runs?.[side] || {};
      const line = document.createElement('span');
      line.className = 'transfer-partition-run';
      const tag = document.createElement('span');
      tag.className = 'transfer-solvent-tag';
      tag.textContent = solventName;
      line.append(tag);
      line.append(document.createTextNode(` ${run.label || run.id || '—'}`));
      runsCell.append(line);
      const metaParts = [];
      if (run.id && run.label && run.label !== run.id) metaParts.push(String(run.id));
      if (run.box_nm !== null && run.box_nm !== undefined && run.box_nm !== '') {
        metaParts.push(`${run.box_nm} nm box`);
      }
      const production = formatNs(run.production_ps);
      const equilibration = formatNs(run.equilibration_ps);
      if (production) metaParts.push(`${production} production`);
      if (equilibration) metaParts.push(`${equilibration} equilibration`);
      if (metaParts.length) {
        const meta = document.createElement('span');
        meta.className = 'transfer-partition-meta';
        meta.textContent = metaParts.join(' · ');
        runsCell.append(meta);
      }
    }
    const lambdas = Array.isArray(row.protocol?.lambdas) ? row.protocol.lambdas.length : null;
    if (lambdas !== null) {
      const protocolMeta = document.createElement('span');
      protocolMeta.className = 'transfer-partition-meta';
      protocolMeta.textContent = `${lambdas} λ windows`;
      runsCell.append(protocolMeta);
    }
    tr.append(runsCell);
    return tr;
  }

  function showPartitionEmpty(title, text, count) {
    const card = partitionCard();
    if (!card) return;
    const rows = $('.transfer-partition-rows', card);
    if (rows) rows.replaceChildren();
    const empty = $('.transfer-partition-empty', card);
    if (empty) {
      setText($('.transfer-partition-empty-title', empty), title);
      setText($('.transfer-partition-empty-text', empty), text);
      empty.hidden = false;
    }
    setText($('.transfer-partition-count', card), count);
  }

  function renderPartitionOptions(filters) {
    const options = Array.isArray(filters.solvent_options) && filters.solvent_options.length
      ? filters.solvent_options : catalogueSolvents();
    if (options.length) {
      partitionSolvents = options.map(item => ({
        id: String(item.id || item),
        label: String(item.label || capitalise(item.id || item)),
      }));
    }
    const fillSolvent = (select, responseValue) => {
      if (!select) return;
      const previous = select.value;
      const wanted = partitionSolvents.some(item => item.id === previous) ? previous
        : (partitionSolvents.some(item => item.id === String(responseValue))
          ? String(responseValue) : (partitionSolvents[0]?.id || previous));
      select.replaceChildren(...partitionSolvents.map(item => new Option(item.label, item.id)));
      if (partitionSolvents.some(item => item.id === wanted)) select.value = wanted;
    };
    fillSolvent(partitionSelect('from'), filters.solvent_from);
    fillSolvent(partitionSelect('to'), filters.solvent_to);
    const moleculeSelect = partitionSelect('molecule');
    if (moleculeSelect) {
      const previous = moleculeSelect.value;
      const molecules = Array.isArray(filters.molecule_options)
        ? filters.molecule_options.map(String) : [];
      const wanted = molecules.includes(previous) ? previous : '';
      moleculeSelect.replaceChildren(new Option('All molecules', ''),
        ...molecules.map(name => new Option(name, name)));
      moleculeSelect.value = wanted;
    }
  }

  async function loadPartition() {
    const card = partitionCard();
    if (!card) return;
    const generation = ++partitionGeneration;
    const fromId = partitionSelect('from')?.value || 'water';
    const toId = partitionSelect('to')?.value || 'octanol';
    const molecule = partitionSelect('molecule')?.value || '';
    const status = $('.transfer-partition-status', card);
    const body = $('.transfer-partition-body', card);
    if (fromId === toId) {
      if (status) status.hidden = true;
      if (body) body.hidden = false;
      const label = partitionSolventLabel(fromId);
      showPartitionEmpty('Choose two different solvents.',
        `From and To are both ${label}. A transfer needs a run from each solvent, so the two solvents must differ.`,
        'Choose two different solvents');
      return;
    }
    const params = new URLSearchParams({solvent_from: fromId, solvent_to: toId});
    if (molecule) params.set('molecule', molecule);
    try {
      const data = (await api('/api/transfer/logp?' + params.toString())) || {};
      if (generation !== partitionGeneration) return;
      renderPartitionOptions(data.filters || {});
      const rows = Array.isArray(data.rows) ? data.rows : [];
      const bodyRows = $('.transfer-partition-rows', card);
      if (bodyRows) bodyRows.replaceChildren(...rows.map(partitionRow));
      const empty = $('.transfer-partition-empty', card);
      if (rows.length) {
        if (empty) empty.hidden = true;
        const total = Number.isFinite(Number(data.total)) ? Number(data.total) : rows.length;
        setText($('.transfer-partition-count', card), `${total} compatible pair${total === 1 ? '' : 's'}`);
      } else {
        if (empty) {
          setText($('.transfer-partition-empty-title', empty), 'No compatible pair matches these filters.');
          setText($('.transfer-partition-empty-text', empty),
            'A pair needs a run from each selected solvent with the same molecule, solute '
            + 'model/revision/topology, temperature, lambda list and soft-core protocol. Box edge and '
            + 'production/equilibration durations may differ. Try another molecule or solvent direction, '
            + 'or run the missing solvent.');
          empty.hidden = false;
        }
        setText($('.transfer-partition-count', card), '0 compatible pairs');
      }
      if (status) status.hidden = true;
      if (body) body.hidden = false;
    } catch (error) {
      if (generation !== partitionGeneration) return;
      if (body) body.hidden = true;
      if (status) {
        status.hidden = false;
        setText(status, `Partition coefficients are unavailable: ${error.message}`);
      }
      setText($('.transfer-partition-count', card), '');
    }
  }

  async function launch(event) {
    event.preventDefault();
    if (busy) return;
    const reference = isReference();
    const model = chosen();
    if (!model) return;
    if (reference && model.eligible === false) {
      notice(model.reason || 'This entry cannot be transfer-sampled: the transfer protocol decouples uncharged models only.');
      return;
    }
    const lambdas = parseLambdas();
    if (!validLambdas(lambdas)) { notice('The λ list must start at 0, end at 1 and strictly increase.'); return; }
    if (gpuControls().length && !selectedGpus().length) {
      notice('Select at least one GPU device to launch.');
      return;
    }
    const body = {
      molecule_class: classId(),
      parameterization: reference ? model.id : model.record,
      ...runSettings(),
      profile: 'standard',
    };
    if (!reference) body.revision = Number(controls().transfer_revision?.value || model.revision);
    busy = true;
    render();
    try {
      const answer = await post('/api/transfer/runs', body);
      notice(`Thermodynamic integration run queued: ${answer.molecule}, ${answer.windows} windows, run ${answer.run_id}`);
      busy = false;
      await renderRuns();
    } catch (error) {
      busy = false;
      notice(`The thermodynamic integration run was not queued: ${error.message}`);
    }
    render();
  }

  function wireTooltips() {
    const root = panel();
    if (!root) return;
    const position = (help, tip) => {
      tip.style.left = '0px';
      const helpRect = help.getBoundingClientRect();
      const tipRect = tip.getBoundingClientRect();
      const margin = 8;
      let left = helpRect.left;
      if (left + tipRect.width > window.innerWidth - margin) left = window.innerWidth - margin - tipRect.width;
      left = Math.max(margin, left);
      tip.style.left = `${Math.round(left - helpRect.left)}px`;
    };
    root.querySelectorAll('.field-help').forEach(help => {
      const tip = $('.setting-tip', help);
      if (!tip) return;
      const open = () => { help.classList.add('is-open'); position(help, tip); };
      const close = () => { help.classList.remove('is-open'); tip.style.left = ''; };
      help.addEventListener('mouseenter', open);
      help.addEventListener('mouseleave', close);
      help.addEventListener('focusin', open);
      help.addEventListener('focusout', () => { if (!help.contains(document.activeElement)) close(); });
    });
    window.addEventListener('resize', () => {
      root.querySelectorAll('.field-help.is-open').forEach(help => {
        const tip = $('.setting-tip', help);
        if (tip) position(help, tip);
      });
    });
  }

  function wire() {
    if (wired || !panel()) return;
    wired = true;
    const form = $('.transfer-layout');
    wireTooltips();
    form.addEventListener('input', render);
    form.addEventListener('change', render);
    form.addEventListener('submit', launch);
    controls().transfer_molecule_class?.addEventListener('change', () => {
      renderParameterizations();
      renderRevisions();
      render();
    });
    controls().transfer_parameterization?.addEventListener('change', () => { renderRevisions(); render(); });
    controls().transfer_revision?.addEventListener('change', render);
    for (const role of ['molecule', 'from', 'to']) {
      partitionSelect(role)?.addEventListener('change', loadPartition);
    }
    $('.transfer-preset-load', panel())?.addEventListener('click', () => {
      const chosen = $('.transfer-preset-select', panel())?.value;
      const preset = presets.find(item => item.id === chosen);
      if (preset) applyPreset(preset);
    });
    $('.transfer-preset-save', panel())?.addEventListener('click', async () => {
      const chosen = $('.transfer-preset-select', panel())?.value;
      const selected = presets.find(item => item.id === chosen);
      const name = window.prompt('Name this preset', selected?.name || '');
      if (name === null) return;
      if (!name.trim()) { notice('A preset needs a name.'); return; }
      const lambdas = parseLambdas();
      if (!validLambdas(lambdas)) {
        notice('The λ list must start at 0, end at 1 and strictly increase.');
        return;
      }
      if (gpuControls().length && !selectedGpus().length) {
        notice('Select at least one GPU device before saving a preset.');
        return;
      }
      try {
        const answer = await post('/api/setting-presets', {name: name.trim(), run_type: 'transfer',
          settings: runSettings()});
        appliedPreset = {id: answer.preset.id, name: answer.preset.name};
        await loadPresets();
        notice(`Preset ${answer.preset.name} saved.`);
      } catch (error) { notice(error.message); }
    });
    $('.transfer-preset-default', panel())?.addEventListener('click', async () => {
      const chosen = $('.transfer-preset-select', panel())?.value;
      const preset = presets.find(item => item.id === chosen);
      if (!preset) { notice('Select a preset to make it the default.'); return; }
      try {
        await api(`/api/setting-presets/${encodeURIComponent(preset.id)}`,
          {method: 'PATCH', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({is_default: true})});
        await loadPresets();
        notice(`${preset.name} is the transfer default.`);
      } catch (error) { notice(error.message); }
    });
    $('.transfer-preset-delete', panel())?.addEventListener('click', async () => {
      const chosen = $('.transfer-preset-select', panel())?.value;
      const preset = presets.find(item => item.id === chosen);
      if (!preset) { notice('Select a preset to delete.'); return; }
      if (!window.confirm(`Delete the preset “${preset.name}”?`)) return;
      try {
        await api(`/api/setting-presets/${encodeURIComponent(preset.id)}`, {method: 'DELETE'});
        if (appliedPreset?.id === preset.id) appliedPreset = null;
        await loadPresets();
        notice(`Preset ${preset.name} deleted.`);
      } catch (error) { notice(error.message); }
    });
  }

  async function mount() {
    if (!panel()) return;
    wire();
    try {
      catalogue = await cachedApi('/api/transfer/catalogue');
    } catch (error) {
      notice(`The transfer catalogue could not be read: ${error.message}`);
      return;
    }
    const classSelect = controls().transfer_molecule_class;
    const classes = catalogue.classes || [];
    if (classSelect) {
      classSelect.replaceChildren(...(classes.length ? classes.map(item => new Option(item.label, item.id))
        : [new Option('Own Parameterizations', 'own')]));
      classSelect.value = classes.some(item => item.id === 'own') ? 'own' : (classes[0]?.id || 'own');
    }
    renderParameterizations();
    renderGpus();
    renderSolvents();
    const defaults = catalogue.defaults || {};
    if (defaults.transfer_solvent) controls().transfer_solvent.value = defaults.transfer_solvent;
    if (defaults.sc_alpha !== undefined && defaults.sc_alpha !== null) {
      controls().transfer_sc_alpha.value = defaults.sc_alpha;
    }
    if (defaults.sc_power !== undefined && defaults.sc_power !== null) {
      controls().transfer_sc_power.value = defaults.sc_power;
    }
    if (defaults.sc_r_power !== undefined && defaults.sc_r_power !== null) {
      controls().transfer_sc_r_power.value = defaults.sc_r_power;
    }
    if (defaults.transfer_temperature_k) controls().transfer_temperature_k.value = defaults.transfer_temperature_k;
    if (defaults.transfer_production_ps) {
      controls().transfer_production_ns.value = Number(defaults.transfer_production_ps) / 1000;
    }
    if (defaults.transfer_equilibration_ps) {
      controls().transfer_equilibration_ns.value = Number(defaults.transfer_equilibration_ps) / 1000;
    }
    if (defaults.transfer_box_nm) controls().transfer_box_nm.value = defaults.transfer_box_nm;
    if (defaults.nstlog) controls().transfer_nstlog.value = defaults.nstlog;
    if (defaults.nstenergy) controls().transfer_nstenergy.value = defaults.nstenergy;
    if (defaults.nstlist) controls().transfer_nstlist.value = defaults.nstlist;
    if (defaults.nstcomm) controls().transfer_nstcomm.value = defaults.nstcomm;
    if (defaults.rlist) controls().transfer_rlist.value = defaults.rlist;
    if (defaults.rcoulomb) controls().transfer_rcoulomb.value = defaults.rcoulomb;
    if (defaults.rvdw) controls().transfer_rvdw.value = defaults.rvdw;
    if (defaults.mdrun_ntomp) controls().transfer_mdrun_ntomp.value = defaults.mdrun_ntomp;
    if (defaults.mdrun_ranks) controls().transfer_mdrun_ranks.value = defaults.mdrun_ranks;
    if (defaults.mdrun_cpt) controls().transfer_mdrun_cpt.value = defaults.mdrun_cpt;
    if (defaults.mdrun_stepout) controls().transfer_mdrun_stepout.value = defaults.mdrun_stepout;
    if (defaults.mdrun_nb) controls().transfer_mdrun_nb.value = defaults.mdrun_nb;
    if (defaults.mdrun_update) controls().transfer_mdrun_update.value = defaults.mdrun_update;
    controls().transfer_lambdas_text.value = (catalogue.lambdas || []).map(value => value.toFixed(3)).join(', ');
    renderRevisions();
    render();
    const presetAnswer = await loadPresets();
    const defaultPreset = (presetAnswer?.presets || []).find(item => item.id === presetAnswer.default);
    if (defaultPreset) applyPreset(defaultPreset);
    render();
    await Promise.all([renderRuns(), loadPartition()]);
  }

  return { mount };
}
