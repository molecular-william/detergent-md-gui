// The Osmotic Series set-up door and the series comparison.
//
// It collects the settings `execution/adapters/osmotic.py` reads and posts them to `POST /api/osmotic/series` --
// **one run, N concentrations**, one directory and one checkpoint each. It reads the comparison through
// `GET /api/osmotic/series` (one row per run) and draws the figure through `POST /api/osmotic/figure.png`.
// Nothing is recomputed here: the catalogue, the series, the measured values and the figure are the server's
// answers, rendered.
//
// Controls are reached through `form.elements` and class hooks, never panel-only ids, except the info-button
// `aria-describedby` targets in the markup, which the DOM-id guard reads in both directions.

import { $, $$, setText, notice, api, cachedApi, post } from '/static/js/shared.js';

const DEFAULT_SERIES = [0.5, 1.0, 1.5, 2.0, 2.5];
const FALLBACK_RANGE = [0.0, 2.5];
const FALLBACK_NS_PER_DAY = 2400.0;
const MAX_SERIES = 9;
const SELECTION_KEY = 'osmotic.compare.selection.v1';
//: Matches `osmotic_figures.SERIES_COLOURS` so a rail swatch, a summary row and the figure panel agree.
const SERIES_COLOURS = ['#2f6db3', '#d07a1f', '#2f8f6b', '#a34f9b', '#b0573a', '#6b7c93',
  '#8a6d3b', '#3f7f9f', '#c0392b', '#6a8f2f', '#7d5ba6', '#b8860b'];

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function statusLabel(status) {
  if (status === 'completed') return 'complete';
  return status || 'queued';
}

function statusClass(status) {
  if (status === 'completed') return 'done';
  if (status === 'running') return 'running';
  if (status === 'failed') return 'failed';
  return 'queued';
}

let globalInfoWired = false;

// The house info control: a real button whose tooltip shows on hover, keyboard focus or a click (touch); Escape or
// an outside click closes a pinned tip. The markup carries the button and its `aria-describedby` target.
function wireInfoTips(root) {
  if (globalInfoWired) return;
  globalInfoWired = true;
  const close = () => {
    document.querySelectorAll('.osmotic-panel .setting-tip.is-open')
      .forEach(tip => tip.classList.remove('is-open'));
    // `:focus-within` also shows a tip, so Escape must drop focus too or the pinned tip would stay painted.
    const active = document.activeElement;
    if (active?.classList?.contains('info-btn')) active.blur();
  };
  root.addEventListener('click', event => {
    const button = event.target.closest('.info-btn');
    if (!button) {
      if (!event.target.closest?.('.field-help')) close();
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    const tip = document.getElementById(button.getAttribute('aria-describedby'));
    if (!tip) return;
    const wasOpen = tip.classList.contains('is-open');
    close();
    if (!wasOpen) tip.classList.add('is-open');
  });
  document.addEventListener('click', event => {
    if (!event.target.closest?.('.osmotic-panel .field-help')) close();
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape') close();
  });
}

export function createOsmoticSeries() {
  let catalogue = null;
  let wired = false;
  let outside = 0;
  let series = [];
  let citation = '';
  let selection = [];
  let selectedInitialised = false;
  let search = '';
  let figureUrl = '';
  let figureBlob = null;
  let figureGeneration = 0;

  const root = () => $('.osmotic-panel');
  const form = () => $('.osmotic-layout', root());
  const controls = () => (form() ? form().elements : {});
  const range = () => ((catalogue || {}).molality_range || FALLBACK_RANGE);
  const numberInput = () => (controls().osmotic_duration_ns ? controls().osmotic_duration_ns : null);
  const maxSeries = () => ((catalogue || {}).max_series || MAX_SERIES);

  const sugarKey = sugar => sugar.molecule_family ? `${sugar.molecule_family}/${sugar.molecule_id}` : sugar.molecule_id;
  const selectedFamily = () => (controls().osmotic_family || {}).value || '';

  function selectedSugar() {
    const element = controls().osmotic_sugar;
    const value = element && element.value;
    return ((catalogue || {}).sugars || []).find(sugar => sugarKey(sugar) === value) || null;
  }

  function renderSugarOptions({preferred = null} = {}) {
    const select = controls().osmotic_sugar;
    if (!select) return;
    const family = selectedFamily();
    const sugars = ((catalogue || {}).sugars || []).filter(sugar => !family || sugar.molecule_family === family);
    const readyCount = sugar => soluteModels(sugar).filter(item => item.ready).length;
    select.replaceChildren(...sugars.map(sugar => {
      const ready = readyCount(sugar);
      const text = sugar.state === 'ready'
        ? ready + ' ready solute model' + (ready === 1 ? '' : 's')
        : sugar.state === 'blocked' ? 'blocked or files missing' : 'no usable solute model (refused)';
      return new Option(sugar.molecule_id + ' · ' + text, sugarKey(sugar));
    }));
    const wanted = preferred && sugars.find(sugar => sugarKey(sugar) === preferred);
    const fallback = sugars.find(sugar => sugar.state === 'ready') || sugars[0];
    if (wanted) select.value = sugarKey(wanted);
    else if (fallback) select.value = sugarKey(fallback);
    else select.replaceChildren(new Option('No carbohydrate in this parametrization family', ''));
  }

  function soluteModels(sugar) {
    return (sugar && sugar.solute_models) || [];
  }

  function mappingModels(sugar) {
    return soluteModels(sugar).filter(item => item.kind !== 'imported');
  }

  function importedModels(sugar) {
    return (sugar && sugar.imported_models) || [];
  }

  function selectedImported() {
    const value = (controls().osmotic_imported_model || {}).value || '';
    if (!value) return null;
    const item = importedModels(selectedSugar()).find(entry => entry.id === value);
    return item ? {...item, kind: 'imported'} : null;
  }

  function selectedMappingModel() {
    const value = (controls().osmotic_mapping_candidate || {}).value || '';
    const sugar = selectedSugar();
    const item = mappingModels(sugar).find(entry => entry.id === value);
    if (!item) return null;
    // A running engine may predate `kind: m3_reference` and send the published reference as `prepared` with the
    // label; the label is the fact, so read it rather than show the generic prepared text.
    const kind = item.kind === 'prepared' && /^M3 reference\b/.test(item.label || '') ? 'm3_reference' : item.kind;
    return {...item, kind};
  }

  function activeModel(sugar = selectedSugar()) {
    return selectedImported() || selectedMappingModel() || null;
  }

  function durationNs() {
    const element = numberInput();
    const value = Math.floor(Number(element && element.value) || 0);
    return value > 0 ? value : 1;
  }

  function settingNumber(name, fallback) {
    const element = controls()[name];
    if (!element) return fallback;
    const raw = String(element.value).trim();
    return raw === '' ? fallback : Number(raw);
  }

  function attemptsMax() {
    return settingNumber('osmotic_attempts_max', (catalogue || {}).defaults?.attempts_max ?? 3);
  }

  function selectedGpus() {
    return $$('.osmotic-gpu-option input:checked', root())
      .map(input => Number(input.value))
      .filter(value => Number.isInteger(value));
  }

  function gpuControls() {
    return $$('.osmotic-gpu-option input', root());
  }

  function readRows() {
    const low = range()[0], high = range()[1];
    const good = [], bad = [];
    $$('.osmotic-conc-row', root()).forEach(row => {
      const input = $('input', row);
      const note = $('.osmotic-row-note', row);
      const raw = input.value.trim();
      const value = raw === '' ? NaN : Number(raw);
      const rejected = !Number.isFinite(value) || value < low || value > high;
      input.classList.toggle('bad-value', rejected);
      if (rejected) {
        note.textContent = '— outside ' + low.toFixed(1) + '–' + high.toFixed(1) + ' molal';
        note.style.color = 'var(--danger)';
        bad.push(raw === '' ? '(blank)' : raw);
      } else {
        note.textContent = value === 0 ? '— pure-solvent control, no wall force' : '';
        note.style.color = '';
        good.push(value);
      }
    });
    return {good, bad};
  }

  function row(value) {
    const item = el('li', 'osmotic-conc-row');
    const input = el('input');
    input.type = 'number';
    input.min = '0';
    input.max = '2.5';
    input.step = '0.1';
    input.value = value;
    input.setAttribute('aria-label', 'Molality');
    const note = el('span', 'osmotic-molality-note');
    note.append(document.createTextNode('molal '), el('span', 'osmotic-row-note'));
    const remove = el('button', 'secondary osmotic-conc-remove', 'Remove');
    remove.type = 'button';
    remove.setAttribute('aria-label', 'Remove this concentration');
    item.append(input, note, remove);
    return item;
  }

  function fill(values) {
    const list = $('.osmotic-concentrations', root());
    if (list) list.replaceChildren(...values.map(row));
    recount();
  }

  function recount() {
    const {good, bad} = readRows();
    outside = bad.length;
    const duration = durationNs();
    const count = good.length;
    const total = count * duration;
    const perDay = (catalogue || {}).ns_per_day || FALLBACK_NS_PER_DAY;
    const gpus = selectedGpus();
    const gpuNote = gpuControls().length
      ? (gpus.length ? gpus.length + ' GPU' + (gpus.length === 1 ? '' : 's') + ' selected; up to '
          + Math.min(gpus.length, count) + ' condition' + (Math.min(gpus.length, count) === 1 ? '' : 's')
          + ' run in parallel.' : 'No GPU device selected.')
      : 'No GPU device reported.';

    setText($('.osmotic-count-line', root()),
            count + (count === 1 ? ' run · ' : ' runs · ') + total.toLocaleString() + ' ns');
    setText($('.osmotic-count-detail', root()), count
      ? good.map(value => value.toFixed(1)).join(', ') + ' molal · ' + duration + ' ns each · ' + gpuNote
        + ' Single-condition rate ' + perDay.toFixed(0) + ' ns/day.'
      : 'No concentration is set, so there is no series to queue.');
    setText($('.osmotic-summary-count', root()), String(count));
    setText($('.osmotic-summary-conc', root()),
            count ? good.map(value => value.toFixed(1)).join(', ') + ' molal' : '—');
    setText($('.osmotic-summary-duration', root()),
            duration + ' ns each · ' + total.toLocaleString() + ' ns total');

    const warning = $('.osmotic-range-warning', root());
    if (warning) {
      warning.hidden = !bad.length;
      if (bad.length) {
        warning.innerHTML = '<strong>Refused:</strong> ' + bad.join(', ')
          + ' is outside the ' + range()[0].toFixed(1) + '–' + range()[1].toFixed(1)
          + ' molal range (<code>osmotic_molality</code>). The route checks every condition before it creates '
          + 'anything, so one value out of range refuses the whole series — nothing is queued until it is corrected.';
      }
    }
    review();
  }

  function modelDetail(model) {
    if (!model) return '';
    if (model.kind === 'parameterized_mapping') {
      return 'Generated into this run\'s inputs from revision ' + model.revision
        + '; the topology passed GROMACS preprocessing.';
    }
    if (model.kind === 'imported') {
      return 'Imported CG model <code>' + model.name + '</code> supplies its solute files in <code>'
        + model.solute_root + '</code>; the box is sized from its own beads.';
    }
    if (model.kind === 'm3_reference') {
      if (model.solute_model_kind === 'm3_reference') {
        return 'Generated into this run from the published Martini 3 topology and the molecule\'s mapped AA '
          + 'geometry; the topology is not a fit and no saved mapping is used.';
      }
      return 'M3 reference solute files present; the box is sized from the reference beads. No saved mapping is used.';
    }
    return 'Prepared solute files present; the box is sized from the topology\'s own beads.';
  }

  function renderProvenance(sugar) {
    const host = $('.osmotic-provenance', root());
    if (!host) return;
    const model = activeModel(sugar);
    host.replaceChildren();
    if (!model) return;
    const pill = el('span', 'pill', model.kind === 'm3_reference' ? 'M3 reference'
      : model.kind === 'parameterized_mapping' ? 'Parameterized CG mapping'
        : model.kind === 'imported' ? 'Imported CG model' : 'Prepared solute');
    const text = el('span');
    if (model.kind === 'm3_reference') {
      text.append('Published Martini 3 sugar topology: ', el('strong', '', model.entry || ''), ' · ');
      text.append(el('code', '', model.source || 'martini_v3.0.0_sugars_v2.itp'));
      if (model.solute_model_kind === 'm3_reference') text.append(' · generated for this run');
      else text.append(' · prepared files');
    } else if (model.kind === 'parameterized_mapping') {
      text.append(el('strong', '', model.name || ''), ' · revision ' + model.revision + ' · ');
      text.append(el('code', '', model.address || ''));
    } else if (model.kind === 'imported') {
      text.append(el('strong', '', model.name || ''), ' · ', el('code', '', model.solute_root || ''));
    } else {
      text.append(model.label || 'Prepared solute files', ' · ', el('code', '', sugar ? sugar.solute_root : ''));
    }
    host.append(pill, text);
    const raw = (sugar && sugar.raw_mappings) || [];
    if (raw.length) host.append(document.createTextNode(' · raw mappings not accepted: ' + raw.map(item => item.name).join(', ')));
  }

  function renderSugarStatus(sugar) {
    const status = $('.osmotic-sugar-status', root());
    if (!status) return;
    if (!sugar) {
      status.className = 'osmotic-sugar-status bad';
      status.innerHTML = '<strong>No catalogue.</strong> The carbohydrate list could not be read, so no series '
        + 'can be set up. Reload the panel, or check that the dashboard is still running.';
      return;
    }
    const model = activeModel(sugar);
    if (!model) {
      status.className = 'osmotic-sugar-status bad';
      const state = sugar.state === 'blocked' ? 'Blocked' : 'Refused';
      status.innerHTML = '<strong>' + state + ' — no usable solute model.</strong> '
        + (sugar.blockers || []).join(' ');
      return;
    }
    if (!model.ready) {
      status.className = 'osmotic-sugar-status bad';
      status.innerHTML = '<strong>' + (model.state === 'refused' ? 'Refused' : 'Blocked') + ' — '
        + model.label + '.</strong> ' + (model.blockers || []).join(' ');
      return;
    }
    status.className = 'osmotic-sugar-status ok';
    if (model.kind === 'imported') {
      status.innerHTML = '<strong>Ready.</strong> Imported CG model <code>' + model.name
        + '</code> supplies its solute files in <code>' + model.solute_root
        + '</code>, and the box is sized from its own beads\' Martini size classes.';
    } else if (model.kind === 'parameterized_mapping') {
      status.innerHTML = '<strong>Ready.</strong> Parameterized CG mapping <code>' + model.name
        + '</code> revision ' + model.revision + ' will be generated into this run\'s inputs; its GROMACS '
        + 'preprocessing check passed.';
    } else {
      status.innerHTML = '<strong>Ready.</strong> ' + modelDetail(model);
    }
  }

  function renderGpus(setup) {
    const body = $('.osmotic-gpu-options', root());
    if (!body) return;
    const devices = (setup && setup.gpus) || [];
    if (!devices.length) {
      body.replaceChildren();
      return;
    }
    const defaults = new Set((setup.default_gpus || devices.map(device => device.index)).map(Number));
    body.replaceChildren(...devices.map(device => {
      const label = el('label', 'osmotic-gpu-option');
      const input = el('input');
      input.type = 'checkbox';
      input.name = 'osmotic_gpu';
      input.value = String(device.index);
      input.checked = defaults.has(Number(device.index));
      label.append(input, document.createTextNode(
        ' GPU ' + device.index + (device.name ? ' — ' + device.name : '')));
      return label;
    }));
  }

  function renderMapping(sugar) {
    const select = controls().osmotic_mapping_candidate;
    if (!select) return;
    const models = mappingModels(sugar);
    const previous = select.value;
    const options = models.length
      ? models.map(model => {
        const detail = model.ready ? '' : ' · ' + (model.state || 'blocked');
        const option = new Option((model.label || model.name) + detail, model.id);
        option.disabled = !model.ready;
        if (!model.ready) option.title = (model.blockers || []).join(' ');
        return option;
      })
      : [new Option('— no complete solute model —', '')];
    select.replaceChildren(...options);
    select.disabled = !models.length || Boolean(selectedImported());
    const usable = [...select.options].filter(option => !option.disabled);
    if ([...select.options].some(option => option.value === previous && !option.disabled)) select.value = previous;
    else if (usable.length) select.value = usable[0].value;
    else select.value = '';
  }

  function renderImported(sugar) {
    const select = controls().osmotic_imported_model;
    if (!select) return;
    const items = importedModels(sugar);
    const previous = select.value;
    const options = [new Option('— use the solute model —', '')];
    for (const item of items) {
      const detail = item.state === 'ready' ? '' : ' · ' + item.state;
      const option = new Option(
        item.name + ' · ' + (item.residue || '') + ' · ' + item.beads + ' beads' + detail, item.id);
      option.disabled = item.state !== 'ready';
      if (item.state !== 'ready') option.title = (item.blockers || []).join(' ');
      options.push(option);
    }
    select.replaceChildren(...options);
    select.disabled = !items.length;
    if (items.some(item => item.id === previous && item.state === 'ready')) {
      select.value = previous;
    } else if (mappingModels(sugar).some(item => item.ready)) {
      select.value = '';
    } else {
      const firstReady = items.find(item => item.state === 'ready');
      select.value = firstReady ? firstReady.id : '';
    }
  }

  function review() {
    const sugar = selectedSugar();
    const model = activeModel(sugar);
    renderSugarStatus(sugar);
    renderProvenance(sugar);
    const count = Number(($('.osmotic-summary-count', root()) || {}).textContent) || 0;
    const status = $('.osmotic-review-status', root());
    const noteEl = $('.osmotic-review-note', root());
    const start = $('.osmotic-start', root());
    const gpus = selectedGpus();
    const gpuChoice = gpuControls();

    setText($('.osmotic-summary-sugar', root()), sugar ? sugar.label : '—');
    setText($('.osmotic-summary-gpus', root()),
            gpuChoice.length
              ? (gpus.length ? gpus.length + ' selected (' + gpus.join(', ') + ')' : 'none selected')
              : 'no GPU reported — one mdrun at a time');
    setText($('.osmotic-summary-mapping', root()), model ? (model.label || model.name) : '—');
    let soluteText = '—';
    if (sugar) {
      if (model && model.kind === 'parameterized_mapping') {
        soluteText = 'generated per run from ' + model.name + ' · revision ' + model.revision;
      } else if (model && model.kind === 'imported') {
        soluteText = model.solute_root + ' · ' + sugar.solute_files_present + ' of ' + sugar.solute_files.length
          + ' present';
      } else if (model && model.kind === 'm3_reference' && model.solute_model_kind === 'm3_reference') {
        soluteText = 'generated per run from the published ' + (model.entry || '')
          + ' topology and the mapped AA geometry';
      } else if (sugar.state === 'refused') {
        soluteText = '— not prepared —';
      } else {
        const rootText = (model && model.solute_root) || sugar.solute_root;
        soluteText = rootText + ' · ' + sugar.solute_files_present + ' of ' + sugar.solute_files.length + ' present';
      }
    }
    setText($('.osmotic-summary-solute', root()), soluteText);
    const threads = settingNumber('osmotic_mdrun_ntomp', 4);
    const ranks = settingNumber('osmotic_mdrun_ranks', 1);
    const cpu = threads * ranks;
    const checkpoint = settingNumber('osmotic_mdrun_cpt', 10);
    const equilibration = settingNumber('osmotic_equilibration_ns', 10);
    const output = settingNumber('osmotic_output_interval_ps', 10);
    setText($('.osmotic-summary-cpu', root()),
            cpu + ' CPU core' + (cpu === 1 ? '' : 's') + ' per condition (threads ' + threads
            + ' × ranks ' + ranks + ')');
    setText($('.osmotic-summary-checkpoint', root()), checkpoint + ' min');
    setText($('.osmotic-summary-equilibration', root()), equilibration + ' ns');
    setText($('.osmotic-summary-output', root()), output + ' ps');
    const wallTarget = (controls().osmotic_restraint_target || {}).value || 'com';
    setText($('.osmotic-summary-walls', root()),
            wallTarget === 'bead'
              ? 'Per bead — each physical solute bead, native flat-bottom position restraints'
              : 'COM — each molecule\'s centre of mass, native pull');
    setText($('.osmotic-summary-onfail', root()),
            'Resume from the last checkpoint, up to ' + attemptsMax()
            + ' attempts · then carry on past a failed condition');

    let statusText = 'Ready', note = '';
    if (!sugar) {
      statusText = 'Blocked';
      note = 'Start is disabled: no carbohydrate catalogue was read.';
    } else if (!model) {
      statusText = 'Blocked';
      note = 'Start is disabled: no complete solute model (prepared files, a published M3 sugar reference, a '
        + 'parameterized CG mapping, or a ready imported CG model) is available.';
    } else if (!model.ready) {
      statusText = 'Blocked';
      note = 'Start is disabled: this solute model is not ready ('
        + (model.blockers || []).join(' ') + ').';
    } else if (!count) {
      statusText = 'No series';
      note = 'Start is disabled: add at least one concentration.';
    } else if (outside) {
      statusText = 'Refused';
      note = 'Start is disabled: ' + outside + ' concentration is outside the paper\'s range, and the route '
        + 'refuses the whole series rather than part of it.';
    } else if (gpuChoice.length > 0 && !gpus.length) {
      statusText = 'No GPUs';
      note = 'Start is disabled: select at least one GPU device, or use a host that reports none.';
    } else {
      note = 'Queues ' + count + ' condition' + (count === 1 ? '' : 's') + ' as one run: they run one per selected '
        + 'GPU, each in its own directory with its own checkpoint. A failed one resumes where it stopped and the '
        + 'ones that finished are not repeated. If the selected GPU or GPUs are busy, the series waits in the queue '
        + 'instead of refusing the submission.';
    }
    setText(status, statusText);
    if (status) status.className = 'osmotic-review-status ' + (statusText === 'Ready' ? 'ready' : 'blocked');
    setText(noteEl, note);
    if (start) start.disabled = !sugar || !model || !model.ready || !count || outside > 0
      || (gpuChoice.length > 0 && !gpus.length);
  }

  function renderSetup(setup) {
    const body = $('.osmotic-setup-rows', root());
    if (!body || !setup) return;
    const box = setup.box_nm || [];
    const rows = [
      ['Box', box.join(' × ') + ' nm — the paper\'s box, fixed for the whole series'],
      ['Dividing area', setup.dividing_area_nm2 + ' nm² — the wall force is divided by this, recorded at build time'],
      ['Confinement', 'flat within ' + setup.confinement_nm + ' nm of the box centre, '
        + setup.confinement_kj_mol_nm2 + ' kJ/mol/nm² beyond it — the paper\'s flat bottom, a quarter of the box in z'],
      ['Molality basis', 'the confinement slab\'s water, not the whole box\'s — the basis the build solves against'],
      ['Placement', '<code>' + (setup.placement || 'polyply') + '</code> — solute starts in the central slab, water '
        + 'fills the rest of the box'],
      ['Walls', 'GROMACS-native, selected above: <code>COM</code> — two flat-bottom pull coordinates per molecule '
        + 'against the reference bead at <code>k = ' + setup.confinement_kj_mol_nm2 + '</code>; <code>per bead</code> — '
        + 'a flat-bottom z layer (<code>funct 2, g 5</code>) on every physical solute bead at <code>r = '
        + setup.confinement_nm + '</code> and the same <code>k</code>. The legacy PLUMED walls remain readable for old runs.'],
      ['Restraint', 'the reference bead <code>REF</code>, restrained to the moving box centre in z at '
        + setup.restraint_kj_mol_nm2 + ' kJ/mol/nm² with <code>refcoord-scaling = all</code>; the per-bead method '
        + 'uses that box centre as its layer reference'],
      ['Salt / seed', 'no salt (the osmometry is salt-free) · the mdps fix <code>gen-seed = -1</code>'],
    ];
    body.replaceChildren(...rows.map(([label, text]) => {
      const tr = el('tr');
      const head = el('td', '', label);
      const cell = el('td');
      cell.innerHTML = text;
      tr.append(head, cell);
      return tr;
    }));
  }

  // The focused series: the first selected series, otherwise the newest for the setup's sugar, otherwise the newest.
  function focusedSeries() {
    if (selection.length) {
      const found = series.find(item => item.run_id === selection[0]);
      if (found) return found;
    }
    const sugar = selectedSugar();
    if (sugar) {
      const newest = series.find(item => item.molecule_id === sugar.molecule_id && item.status === 'completed');
      if (newest) return newest;
    }
    return null;
  }

  function readerRow(condition) {
    const measured = condition.measured;
    const reference = condition.reference;
    const requested = condition.molality_requested;
    const built = condition.molality;
    const measuredError = measured && measured.pressure_error_bar !== undefined
      && measured.pressure_error_bar !== null
      ? ' ± ' + Number(measured.pressure_error_bar).toFixed(3) : '';
    const cells = [
      requested === null || requested === undefined ? '—' : Number(requested).toFixed(1),
      built === null || built === undefined ? '—' : Number(built).toFixed(3),
      measured ? Number(measured.pressure_bar).toFixed(3) + measuredError + ' bar'
        : (condition.state === 'failed' ? '— failed'
          : (Number(built) === 0 ? '— control' : '— not simulated')),
      reference ? Number(reference.pressure_bar).toFixed(2) + ' bar' + (reference.extrapolated ? '*' : '') : '—',
      condition.ratio === null || condition.ratio === undefined ? '—' : Number(condition.ratio).toFixed(2),
    ];
    const tr = el('tr');
    cells.forEach(text => tr.append(el('td', '', text)));
    return tr;
  }

  function renderReader() {
    const rows = $('.osmotic-series-rows', root());
    if (!rows) return;
    const focus = focusedSeries();
    const title = $('.osmotic-reader-title', root());
    const source = $('.osmotic-reader-source', root());
    const note = $('.osmotic-reader-note', root());
    if (!focus) {
      rows.replaceChildren();
      setText(title, 'As it stands');
      setText(source, citation ? 'Measured values: ' + citation + ' — linearly interpolated between neighbouring rows; '
        + '* above the highest measured row, extrapolated from the last measured interval.' : '');
      setText(note, 'No series yet. Run a series above; the chart appears once a condition has a pressure report.');
      return;
    }
    setText(title, focus.label);
    rows.replaceChildren(...(focus.conditions || []).map(readerRow));
    setText(source, citation ? 'Measured: ' + citation
      + ' — interpolated between rows; * extrapolated above the highest measured row; no value below the measured '
      + 'range; the dataset reports no uncertainty.' : 'No measured-values dataset is available.');
    const measuredCount = (focus.conditions || []).filter(condition => condition.measured).length;
    const total = (focus.conditions || []).length;
    const warnings = focus.warnings || [];
    setText(note, total
      ? measuredCount + ' of ' + total + ' conditions have a simulated pressure; the rest are a gap, and no curve '
        + 'is drawn through one. Points sit at the achieved molality. A completed series is execution and '
        + 'measurement, not a validated model.' + (warnings.length ? ' ' + warnings.join('; ') + '.' : '')
      : 'This series has no built condition yet.');
  }

  function seriesColour(runId) {
    const index = selection.indexOf(runId);
    return index >= 0 ? SERIES_COLOURS[index % SERIES_COLOURS.length] : '#aeb8c5';
  }

  function seriesExpected(seriesRow) {
    if (seriesRow.expected_molalities && seriesRow.expected_molalities.length) return seriesRow.expected_molalities.length;
    return seriesRow.n_conditions || 0;
  }

  function seriesMeanRatio(row) {
    const ratios = (row.conditions || []).map(condition => condition.ratio)
      .filter(value => value !== null && value !== undefined && Number.isFinite(Number(value)));
    if (!ratios.length) return null;
    return ratios.reduce((sum, value) => sum + Number(value), 0) / ratios.length;
  }

  function seriesMaxDeviation(row) {
    const ratios = (row.conditions || []).map(condition => condition.ratio)
      .filter(value => value !== null && value !== undefined && Number.isFinite(Number(value)));
    if (!ratios.length) return null;
    return Math.max(...ratios.map(value => Math.abs(Number(value) - 1)));
  }

  function railItem(item, checked) {
    const li = el('li', 'osmotic-series-row');
    const box = el('input');
    box.type = 'checkbox';
    box.checked = checked;
    box.setAttribute('aria-label', item.label);
    box.addEventListener('change', () => {
      if (box.checked) {
        if (!selection.includes(item.run_id) && selection.length < maxSeries()) selection.push(item.run_id);
        else if (selection.length >= maxSeries()) { box.checked = false; notice('At most ' + maxSeries() + ' series can be compared at once.'); }
      } else {
        selection = selection.filter(runId => runId !== item.run_id);
      }
      orderSelection();
      persistSelection();
      renderRail();
      renderCompare();
    });
    const copy = el('div', 'osmotic-series-copy');
    const title = el('div', 'osmotic-series-title');
    const dot = el('span', 'dot');
    dot.style.background = seriesColour(item.run_id);
    const strong = el('strong', '', item.label || item.run_id);
    const badge = el('span', 'badge ' + statusClass(item.status), statusLabel(item.status));
    title.append(dot, strong, badge);
    const model = item.solute_model || {};
    const modelText = model.kind === 'm3_reference'
      ? 'published ' + (model.entry || '') + ' · martini_v3.0.0_sugars_v2.itp'
      : model.kind === 'parameterized_mapping'
        ? 'parameterized CG mapping · revision ' + model.revision + ' · ' + (model.address || '')
        : model.kind === 'imported'
          ? 'imported CG model · ' + (model.name || '')
          : 'prepared solute files';
    const modelLine = el('span', 'osmotic-series-model', modelText);
    const meta = el('span', 'osmotic-series-meta');
    meta.append('run ', el('code', '', item.run_id), ' · ', item.n_measured + ' of ' + seriesExpected(item)
      + ' conditions measured · ' + (item.temperature_k === null || item.temperature_k === undefined
        ? 'T not recorded' : Number(item.temperature_k).toFixed(2) + ' K') + ' · '
      + (item.duration_ns === null || item.duration_ns === undefined
        ? 'duration not recorded' : item.duration_ns + ' ns'));
    copy.append(title, modelLine, meta);
    li.append(box, copy);
    return li;
  }

  function renderRail() {
    const list = $('.osmotic-rail-list', root());
    if (!list) return;
    const needle = search.trim().toLowerCase();
    const shown = series.filter(item => {
      if (!needle) return true;
      const model = item.solute_model || {};
      return [item.label, item.run_id, item.molecule_id, model.label, model.name, model.entry]
        .filter(Boolean).join(' ').toLowerCase().includes(needle);
    });
    list.replaceChildren(...shown.map(item => railItem(item, selection.includes(item.run_id))));
    setText($('.osmotic-rail-count', root()), selection.length + ' of ' + series.length + ' selected');
    if (!series.length) {
      const empty = el('li', 'osmotic-rail-empty', 'No osmotic series on disk yet.');
      list.replaceChildren(empty);
    } else if (!shown.length) {
      list.replaceChildren(el('li', 'osmotic-rail-empty', 'No series matches that search.'));
    }
  }

  function summaryRow(item) {
    const tr = el('tr');
    const first = el('td');
    const swatch = el('span', 'swatch');
    swatch.style.background = seriesColour(item.run_id);
    first.append(swatch, document.createTextNode(item.label || item.run_id));
    tr.append(first,
      (() => { const td = el('td'); td.append(el('span', 'badge ' + statusClass(item.status), statusLabel(item.status))); return td; })(),
      el('td', '', item.n_measured + ' of ' + seriesExpected(item)),
      el('td', '', item.temperature_k === null || item.temperature_k === undefined ? '—' : Number(item.temperature_k).toFixed(2)),
      el('td', '', item.duration_ns === null || item.duration_ns === undefined ? '—' : String(item.duration_ns)),
      el('td', '', seriesMeanRatio(item) === null ? '—' : seriesMeanRatio(item).toFixed(2)),
      el('td', '', seriesMaxDeviation(item) === null ? '—' : seriesMaxDeviation(item).toFixed(2)),
      el('td', 'id', item.run_id));
    return tr;
  }

  function factRow(item) {
    const tr = el('tr');
    const model = item.solute_model || {};
    tr.append(el('td', '', item.label || item.run_id),
      el('td', '', item.molecule_id || '—'),
      el('td', '', model.label || model.name || '—'),
      el('td', '', item.temperature_k === null || item.temperature_k === undefined ? '—' : Number(item.temperature_k).toFixed(2)),
      el('td', '', item.duration_ns === null || item.duration_ns === undefined ? '—' : String(item.duration_ns)),
      el('td', '', item.equilibration_ns === null || item.equilibration_ns === undefined ? '—' : String(item.equilibration_ns)),
      el('td', '', item.output_interval_ps === null || item.output_interval_ps === undefined ? '—' : String(item.output_interval_ps)),
      el('td', '', item.n_measured + ' of ' + seriesExpected(item)),
      el('td', 'id', item.run_id));
    return tr;
  }

  function comparableText(chosen) {
    if (!chosen.length) return 'Select at least one series.';
    const parts = [];
    const temperature = [...new Set(chosen.map(item => item.temperature_k).filter(value => value !== null && value !== undefined))];
    const duration = [...new Set(chosen.map(item => item.production_ps).filter(value => value !== null && value !== undefined))];
    const interval = [...new Set(chosen.map(item => item.output_interval_ps).filter(value => value !== null && value !== undefined))];
    if (temperature.length > 1) parts.push('temperatures ' + temperature.map(value => Number(value).toFixed(2)).join(', ') + ' K');
    if (duration.length > 1) parts.push('durations ' + duration.map(value => String(Number(value) / 1000)).join(', ') + ' ns');
    if (interval.length > 1) parts.push('output intervals ' + interval.map(String).join(', ') + ' ps');
    const unfinished = chosen.filter(item => item.status !== 'completed');
    const note = el('span');
    if (parts.length) {
      note.append(el('strong', '', 'Not directly comparable: '), parts.join('; ') + '. The comparison is still drawn, labelled here.');
    } else {
      note.append(el('strong', '', 'Comparable: '), 'the selected series share temperature, duration and output interval, '
        + 'so the difference plotted is the sugar and the solute model.');
    }
    if (unfinished.length) {
      note.append(document.createTextNode(' Unfinished: ' + unfinished.map(item => item.label).join(', ')
        + '; their unmeasured conditions are gaps.'));
    }
    return note;
  }

  function renderCompare() {
    const chosen = selection.map(runId => series.find(item => item.run_id === runId)).filter(Boolean);
    const summary = $('.osmotic-summary-rows', root());
    if (summary) summary.replaceChildren(...chosen.map(summaryRow));
    const facts = $('.osmotic-facts-rows', root());
    if (facts) facts.replaceChildren(...chosen.map(factRow));
    const comparable = $('.osmotic-comparable', root());
    if (comparable) {
      comparable.replaceChildren();
      const content = comparableText(chosen);
      if (typeof content === 'string') comparable.textContent = content;
      else comparable.append(content);
      comparable.classList.toggle('not-comparable', chosen.length > 0 && /Not directly|Unfinished/.test(comparable.textContent));
    }
    setText($('.osmotic-rail-count', root()), selection.length + ' of ' + series.length + ' selected');
    renderReader();
    drawFigure(chosen);
  }

  async function drawFigure(chosen) {
    const img = $('.osmotic-figure-img', root());
    const caption = $('.osmotic-figure-caption', root());
    const status = $('.osmotic-figure-status', root());
    const download = $('.osmotic-download', root());
    const generation = ++figureGeneration;
    if (!img) return;
    if (!chosen.length) {
      img.hidden = true;
      img.removeAttribute('src');
      if (download) download.disabled = true;
      setText(status, 'Select at least one series to draw the figure.');
      setText(caption, 'The figure appears once at least one series is selected and a condition has a pressure report.');
      return;
    }
    if (chosen.length > maxSeries()) {
      img.hidden = true;
      if (download) download.disabled = true;
      setText(status, 'At most ' + maxSeries() + ' series can be drawn at once; deselect some.');
      return;
    }
    const names = chosen.map(item => item.label || item.run_id);
    if (download) download.disabled = true;
    setText(status, 'Drawing ' + chosen.length + ' series…');
    try {
      const width = $('.osmotic-figure-width', root());
      const height = $('.osmotic-figure-height', root());
      const body = {runs: chosen.map(item => item.run_id)};
      if (width && width.value !== '') body.width = Number(width.value);
      if (height && height.value !== '') body.height = Number(height.value);
      const response = await fetch('/api/osmotic/figure.png', {
        method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(body),
      });
      if (!response.ok) {
        let error = 'Request failed (' + response.status + ')';
        try { error = (await response.json()).error || error; } catch { /* not JSON */ }
        throw new Error(error);
      }
      const blob = await response.blob();
      if (generation !== figureGeneration) return;
      if (figureUrl) URL.revokeObjectURL(figureUrl);
      figureUrl = URL.createObjectURL(blob);
      figureBlob = blob;
      img.src = figureUrl;
      img.hidden = false;
      img.alt = 'Osmotic pressure against achieved molality: one subplot per selected series ('
        + names.join('; ') + '). Each subplot has the sugar\'s measured curve, solid inside the measured rows and '
        + 'dotted where extrapolated, and that series\' simulated points in its own colour.';
      setText(caption, 'One subplot per selected series in a 3x3 grid at most. The measured curve is solid within '
        + 'the measured rows and dotted where extrapolated above the sugar\'s highest measured row; simulated '
        + 'points carry each condition\'s block-SEM error bar in the series\' own colour. Shared axes; points are '
        + 'at the achieved molality. Width and height optionally set the overall figure size in inches; blank '
        + 'keeps the default. The summary table keeps the mean simulated/measured ratio and maximum deviation.');
      setText(status, 'Rendered for ' + chosen.length + ' series · '
        + chosen.reduce((sum, item) => sum + item.n_measured, 0) + ' measured conditions.');
      if (download) download.disabled = false;
    } catch (error) {
      if (generation !== figureGeneration) return;
      img.hidden = true;
      if (download) download.disabled = true;
      setText(status, 'The figure could not be drawn: ' + error.message);
    }
  }

  function orderSelection() {
    selection = series.map(item => item.run_id).filter(runId => selection.includes(runId));
  }

  function persistSelection() {
    try { localStorage.setItem(SELECTION_KEY, JSON.stringify(selection)); } catch { /* storage may be disabled */ }
  }

  function remembered() {
    try {
      const value = JSON.parse(localStorage.getItem(SELECTION_KEY) || '[]');
      return Array.isArray(value) ? value.filter(item => typeof item === 'string') : [];
    } catch { return []; }
  }

  function restoreSelection() {
    if (selectedInitialised) return;
    selectedInitialised = true;
    const known = remembered().filter(runId => series.some(item => item.run_id === runId));
    if (known.length) {
      selection = known;
      orderSelection();
      persistSelection();
      return;
    }
    const sugar = selectedSugar();
    const newest = sugar && series.find(item => item.molecule_id === sugar.molecule_id && item.status === 'completed');
    selection = newest ? [newest.run_id] : [];
    orderSelection();
    persistSelection();
  }

  async function loadSeries() {
    const body = await api('/api/osmotic/series');
    series = body.series || [];
    citation = body.citation || '';
    restoreSelection();
    selection = selection.filter(runId => series.some(item => item.run_id === runId));
    renderRail();
    renderCompare();
  }

  function runRow(job) {
    const molalities = ((job.settings || {}).molalities || []).length;
    const tr = el('tr');
    [job.id, job.label || '—', job.status || '—', molalities ? String(molalities) : '—']
      .forEach(text => tr.append(el('td', '', text)));
    if (job.id) tr.dataset.run = job.id;
    return tr;
  }

  function renderRuns() {
    return api('/api/jobs?run_type=osmotic&limit=20').then(body => {
      const rows = $('.osmotic-run-rows', root());
      if (!rows) return;
      const jobs = body.jobs || [];
      rows.replaceChildren(...jobs.map(runRow));
      setText($('.osmotic-runs-note', root()), jobs.length
        ? jobs.length + ' of ' + body.total + ' run(s) of this run type' + (jobs.length < body.total
          ? ' — the newest page, as the endpoint pages at 20. ' : '. ')
          + 'One run owns every concentration: a series is not N jobs.'
        : 'No run of this type exists yet, so there is nothing to read beside the conditions.');
    }, error => {
      setText($('.osmotic-runs-note', root()), 'The runs could not be read: ' + error.message);
    });
  }

  function queue(event) {
    event.preventDefault();
    const sugar = selectedSugar();
    const model = activeModel(sugar);
    if (!sugar || !model || !model.ready) return;
    const body = {
      molecule_id: sugar.molecule_id,
      molalities: readRows().good,
      osmotic_production_ps: durationNs() * 1000,
      osmotic_equilibration_ps: settingNumber('osmotic_equilibration_ns', 10) * 1000,
      osmotic_output_interval_ps: settingNumber('osmotic_output_interval_ps', 10),
      mdrun_ntomp: settingNumber('osmotic_mdrun_ntomp', 4),
      mdrun_ranks: settingNumber('osmotic_mdrun_ranks', 1),
      mdrun_cpt: settingNumber('osmotic_mdrun_cpt', 10),
      osmotic_attempts_max: attemptsMax(),
      temperature_k: Number(controls().osmotic_temperature_k.value),
      restraint_target: (controls().osmotic_restraint_target || {}).value || 'com',
      gpu_sharing: 'queue',
    };
    if (sugar.molecule_family) body.molecule_family = sugar.molecule_family;
    if (model.kind === 'imported') {
      body.solute_model_kind = 'imported';
      body.imported_id = model.imported_id || model.id;
      body.solute_root = model.solute_root;
    } else if (model.kind === 'parameterized_mapping') {
      body.solute_model_kind = 'parameterized_mapping';
      body.mapping_candidate = model.mapping_candidate || model.file;
    } else if (model.kind === 'm3_reference' && model.solute_model_kind === 'm3_reference') {
      body.solute_model_kind = 'm3_reference';
    } else {
      body.solute_model_kind = 'prepared';
      body.solute_root = model.solute_root || sugar.solute_root;
    }
    const gpus = selectedGpus();
    if (gpuControls().length) body.mdrun_gpus = gpus;
    const start = $('.osmotic-start', root());
    if (start) start.disabled = true;
    return post('/api/osmotic/series', body).then(result => {
      const count = result.count || (result.molalities || []).length;
      notice('Series queued: ' + count + ' condition' + (count === 1 ? '' : 's') + ' in run '
        + (result.run_id || '') + ' (series ' + (result.series_id || '') + '). One run owns them all: conditions '
        + 'run across the selected GPUs and the series carries on past a failed condition. Scientific validation '
        + 'is not established by a completed series.');
      return loadSeries().then(() => {
        if (result.run_id && !selection.includes(result.run_id)) {
          selection = [result.run_id, ...selection].slice(0, maxSeries());
          orderSelection();
          persistSelection();
          renderRail();
          renderCompare();
        }
        return renderRuns();
      });
    }, error => {
      notice('The series was not queued: ' + error.message);
    }).finally(review);
  }

  function wire() {
    if (wired) return;
    wired = true;
    const panel = root();
    const layout = form();
    controls().osmotic_family?.addEventListener('change', () => {
      renderSugarOptions();
      renderImported(selectedSugar());
      renderMapping(selectedSugar());
      recount();
    });
    const list = $('.osmotic-concentrations', panel);
    list.addEventListener('input', recount);
    list.addEventListener('click', event => {
      const remove = event.target.closest('.osmotic-conc-remove');
      if (!remove) return;
      remove.closest('.osmotic-conc-row').remove();
      recount();
    });
    $('.osmotic-add-conc', panel).addEventListener('click', () => {
      const rows = $$('.osmotic-conc-row input', panel);
      const last = rows.length ? Number(rows[rows.length - 1].value) || 0 : 0;
      list.append(row(Math.min(range()[1], rows.length ? last + 0.5 : 0.5).toFixed(1)));
      recount();
    });
    $('.osmotic-reset-conc', panel).addEventListener('click', () => fill(DEFAULT_SERIES));
    numberInput().addEventListener('input', recount);
    layout.addEventListener('change', event => {
      if (event.target.name === 'osmotic_sugar') {
        renderImported(selectedSugar());
        renderMapping(selectedSugar());
        recount();
        selection = [];
        selectedInitialised = false;
        restoreSelection();
        renderRail();
        renderCompare();
      }
      if (event.target.name === 'osmotic_imported_model') {
        renderMapping(selectedSugar());
        recount();
      }
      if (event.target.name === 'osmotic_mapping_candidate') recount();
      if (event.target.name === 'osmotic_gpu') recount();
      if (event.target.name === 'osmotic_restraint_target') review();
    });
    layout.addEventListener('input', event => {
      if (event.target.name === 'osmotic_temperature_k') {
        setText($('.osmotic-summary-temp', panel), (Number(event.target.value) || 0).toFixed(2) + ' K');
      }
      if (event.target.closest('.osmotic-run-settings')) recount();
    });
    layout.addEventListener('submit', queue);

    $('.osmotic-compare-search', panel).addEventListener('input', event => {
      search = event.target.value || '';
      renderRail();
    });
    $('.osmotic-refresh', panel).addEventListener('click', () => {
      loadSeries().then(renderRuns, error => notice('The series could not be refreshed: ' + error.message));
    });
    $('.osmotic-select-newest', panel).addEventListener('click', () => {
      const seen = new Set();
      selection = series.filter(item => {
        if (seen.has(item.molecule_id)) return false;
        seen.add(item.molecule_id);
        return true;
      }).map(item => item.run_id);
      orderSelection();
      persistSelection();
      renderRail();
      renderCompare();
    });
    $('.osmotic-deselect-all', panel).addEventListener('click', () => {
      selection = [];
      persistSelection();
      renderRail();
      renderCompare();
    });
    $('.osmotic-download', panel).addEventListener('click', () => {
      if (!figureUrl || !figureBlob) return;
      const link = document.createElement('a');
      link.href = figureUrl;
      link.download = 'osmotic-comparison.png';
      document.body.append(link);
      link.click();
      link.remove();
    });
    for (const selector of ['.osmotic-figure-width', '.osmotic-figure-height']) {
      const input = $(selector, panel);
      if (!input) continue;
      input.addEventListener('change', () => {
        drawFigure(selection.map(runId => series.find(item => item.run_id === runId)).filter(Boolean));
      });
    }
    wireInfoTips(panel);
  }

  async function mount() {
    const panel = root();
    if (!panel) return;
    wire();
    catalogue = await cachedApi('/api/osmotic/catalogue');
    const sugars = catalogue.sugars || [];
    const families = [...new Set((catalogue.families || sugars.map(sugar => sugar.molecule_family)).filter(Boolean))];
    const familySelect = controls().osmotic_family;
    if (familySelect) {
      const preferredSugar = sugars.find(sugar => sugar.state === 'ready') || sugars[0];
      const wantedFamily = preferredSugar?.molecule_family || families[0] || '';
      familySelect.replaceChildren(...families.map(family => new Option(family, family)));
      familySelect.value = families.includes(wantedFamily) ? wantedFamily : (families[0] || '');
    }
    renderSugarOptions();
    renderImported(selectedSugar());
    renderMapping(selectedSugar());
    const defaults = catalogue.defaults || {};
    const setup = catalogue.setup || {};
    const settingDefaults = {
      osmotic_mdrun_ntomp: defaults.mdrun_ntomp ?? setup.mdrun_ntomp,
      osmotic_mdrun_ranks: defaults.mdrun_ranks ?? setup.mdrun_ranks,
      osmotic_mdrun_cpt: defaults.mdrun_cpt,
      osmotic_attempts_max: defaults.attempts_max,
      osmotic_equilibration_ns: defaults.equilibration_ps === undefined
        ? undefined : defaults.equilibration_ps / 1000,
      osmotic_output_interval_ps: defaults.output_interval_ps,
      osmotic_restraint_target: defaults.restraint_target,
    };
    for (const [name, value] of Object.entries(settingDefaults)) {
      if (value !== undefined && value !== null && controls()[name]) controls()[name].value = value;
    }
    renderSetup(catalogue.setup);
    renderGpus(catalogue.setup);
    if (defaults.temperature_k && controls().osmotic_temperature_k) {
      controls().osmotic_temperature_k.value = defaults.temperature_k;
    }
    if (defaults.duration_ns && numberInput()) numberInput().value = defaults.duration_ns;
    setText($('.osmotic-summary-temp', panel),
            (Number((controls().osmotic_temperature_k || {}).value) || 0).toFixed(2) + ' K');
    if (!$('.osmotic-conc-row', panel)) fill(DEFAULT_SERIES);
    recount();
    await Promise.all([loadSeries(), renderRuns()]);
  }

  return { mount };
}
