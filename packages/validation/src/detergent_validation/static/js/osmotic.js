// The Osmotic Series set-up door.
//
// It collects the settings `execution/adapters/osmotic.py` reads and posts them to the existing
// `POST /api/osmotic/series` -- **one run, N concentrations**, one directory and one checkpoint each, run one at a
// time by the run type's own driver. Nothing is recomputed here: the carbohydrate list, what each one is missing,
// the two failure choices, the standing setup and the series as it stands are all the server's answers, rendered.
//
// The run list is read through the run-type filter on `/api/jobs`, so this panel asks for the series and not for
// every run in the workspace.
//
// Controls are reached through `form.elements` and class hooks, never through panel-only ids: the DOM-id guard
// renders this page's ids in both directions, and an id nothing addresses fails it.

import { $, $$, setText, notice, api, cachedApi, post } from '/static/js/shared.js';

//: The panel's default series: the five measured points Ebrahimi & Sadeghi report for maltose at 308.15 K. The
//: 0.0 control is skipped on purpose -- it is the same for every sugar, so it is not this series' business to
//: run it, and `+ Add a concentration` puts it back for a run that wants it. The route fills in nothing behind
//: a caller; the panel sends this set, so this five is what is queued.
const DEFAULT_SERIES = [0.5, 1.0, 1.5, 2.0, 2.5];
//: `osmotic_box.MOLALITY_RANGE`, as `osmotic_molality`'s own spec enforces it. The catalogue states it; this is
//: only for a panel whose catalogue has not arrived.
const FALLBACK_RANGE = [0.0, 2.5];
//: The measured throughput of one condition alone, so the tally can say how long the series will take.
const FALLBACK_NS_PER_DAY = 2400.0;

export function createOsmoticSeries() {
  let catalogue = null;
  let wired = false;
  let outside = 0;

  const panel = () => $('.osmotic-layout');
  const form = () => panel();
  const controls = () => (form() ? form().elements : {});
  const range = () => ((catalogue || {}).molality_range || FALLBACK_RANGE);
  const numberInput = () => (controls().osmotic_duration_ns ? controls().osmotic_duration_ns : null);

  function selectedSugar() {
    const element = controls().osmotic_sugar;
    return ((catalogue || {}).sugars || []).find(sugar => sugar.molecule_id === (element && element.value)) || null;
  }

  function importedModels(sugar) {
    return (sugar && sugar.imported_models) || [];
  }

  function selectedImported() {
    const value = (controls().osmotic_imported_model || {}).value || '';
    if (!value) return null;
    return importedModels(selectedSugar()).find(item => item.id === value) || null;
  }

  function mappingReady(sugar) {
    if (!sugar) return false;
    if (sugar.mapping_ready !== undefined) return Boolean(sugar.mapping_ready);
    return (sugar.mappings || []).length > 0 && sugar.state === 'ready';
  }

  function durationNs() {
    const element = numberInput();
    const value = Math.floor(Number(element && element.value) || 0);
    return value > 0 ? value : 1;
  }

  // Read a setting exactly as typed. An empty box is the run type's default; a typed 0 or 1.5 is sent as-is so the
  // route refuses it instead of the panel quietly replacing a number the user chose.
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
    return $$('.osmotic-gpu-option input:checked', panel())
      .map(input => Number(input.value))
      .filter(value => Number.isInteger(value));
  }

  function gpuControls() {
    return $$('.osmotic-gpu-option input', panel());
  }

  // Every row's value, and the ones outside the paper's range -- named at the row, and left out of the count,
  // because the route refuses the whole series rather than part of it.
  function readRows() {
    const low = range()[0], high = range()[1];
    const good = [], bad = [];
    $$('.osmotic-conc-row', panel()).forEach(row => {
      const input = $('input', row);
      const note = $('.osmotic-row-note', row);
      const raw = input.value.trim();
      const value = raw === '' ? NaN : Number(raw);
      const rejected = !Number.isFinite(value) || value < low || value > high;
      input.classList.toggle('bad-value', rejected);
      if (rejected) {
        note.textContent = '— outside the paper\'s ' + low.toFixed(1) + '–' + high.toFixed(1) + ' range';
        note.style.color = 'var(--danger)';
        bad.push(raw === '' ? '(blank)' : raw);
      } else {
        note.textContent = value === 0 ? '— the 0.0 control: no measurement, and the same for every sugar' : '';
        note.style.color = '';
        good.push(value);
      }
    });
    return {good, bad};
  }

  function row(value) {
    const item = document.createElement('li');
    item.className = 'osmotic-conc-row';
    item.innerHTML = '<input type="number" min="0" max="2.5" step="0.1" value="' + value + '" aria-label="molality">'
      + '<span class="osmotic-molality-note">molal <span class="osmotic-row-note"></span></span>'
      + '<button type="button" class="secondary osmotic-conc-remove" aria-label="Remove this concentration">Remove</button>';
    return item;
  }

  function fill(values) {
    const list = $('.osmotic-concentrations', panel());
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

    setText($('.osmotic-count-line', panel()),
            count + (count === 1 ? ' run · ' : ' runs · ') + total.toLocaleString() + ' ns');
    setText($('.osmotic-count-detail', panel()), count
      ? good.map(value => value.toFixed(1)).join(', ') + ' molal · ' + duration + ' ns each · ' + gpuNote
        + ' The single-condition rate is ' + perDay.toFixed(0) + ' ns/day; parallel GPUs lower the wall clock.'
      : 'No concentration is set, so there is no series to queue.');
    setText($('.osmotic-summary-count', panel()), String(count));
    setText($('.osmotic-summary-conc', panel()),
            count ? good.map(value => value.toFixed(1)).join(', ') + ' molal' : '—');
    setText($('.osmotic-summary-duration', panel()),
            duration + ' ns each · ' + total.toLocaleString() + ' ns total');

    const warning = $('.osmotic-range-warning', panel());
    if (warning) {
      warning.hidden = !bad.length;
      if (bad.length) {
        warning.innerHTML = '<strong>Refused:</strong> ' + bad.join(', ')
          + ' is outside the paper\'s ' + range()[0].toFixed(1) + '–' + range()[1].toFixed(1)
          + ' molal range (<code>osmotic_molality</code>, 0.0–2.5). The route checks every condition before it '
          + 'creates anything, so one value out of range refuses the whole series — nothing is queued until it '
          + 'is corrected.';
      }
    }
    review();
  }

  // The sugar gate. The state comes from the catalogue (`ready`, `blocked`, `refused`) rather than being worked
  // out from the parts, so the browser cannot disagree with the server about which one applies.
  function renderSugarStatus(sugar) {
    const status = $('.osmotic-sugar-status', panel());
    if (!status) return;
    if (!sugar) {
      status.className = 'osmotic-sugar-status bad';
      status.innerHTML = '<strong>No catalogue.</strong> The carbohydrate list could not be read, so no series '
        + 'can be set up. Reload the panel, or check that the dashboard is still running.';
      return;
    }
    if (sugar.state === 'refused') {
      status.className = 'osmotic-sugar-status bad';
      status.innerHTML = '<strong>Refused — no usable solute model.</strong> ' + sugar.blockers.join(' ');
    } else if (sugar.state === 'blocked') {
      status.className = 'osmotic-sugar-status bad';
      status.innerHTML = '<strong>Blocked — the solute files or a solver tool are not there.</strong> '
        + sugar.blockers.join(' ');
    } else {
      const imported = selectedImported();
      status.className = 'osmotic-sugar-status ok';
      if (imported) {
        status.innerHTML = '<strong>Ready.</strong> Imported CG model <code>' + imported.name
          + '</code> supplies its solute files in <code>' + imported.solute_root
          + '</code>, and the box is sized from its own beads\' Martini size classes.';
      } else {
        status.innerHTML = '<strong>Ready.</strong> ' + sugar.mappings.length
          + (sugar.mappings.length === 1 ? ' mapping, its solute files present in ' : ' mappings, their solute files present in ')
          + '<code>' + sugar.solute_root + '</code>, and the box sized from the mapping\'s own beads.';
      }
    }
  }

  function renderGpus(setup) {
    const body = $('.osmotic-gpu-options', panel());
    if (!body) return;
    const devices = (setup && setup.gpus) || [];
    if (!devices.length) {
      body.replaceChildren();
      return;
    }
    const defaults = new Set((setup.default_gpus || devices.map(device => device.index)).map(Number));
    body.replaceChildren(...devices.map(device => {
      const label = document.createElement('label');
      label.className = 'osmotic-gpu-option';
      const input = document.createElement('input');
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
    const mappings = (sugar && sugar.mappings) || [];
    select.replaceChildren(...(mappings.length
      ? mappings.map(mapping => new Option(mapping.name, mapping.file))
      : [new Option('— none offered —', '')]));
    select.disabled = !mappings.length || Boolean(selectedImported());
  }

  function renderImported(sugar) {
    const select = controls().osmotic_imported_model;
    if (!select) return;
    const items = importedModels(sugar);
    const mapReady = mappingReady(sugar);
    const options = [new Option('— use the CG mapping —', '')];
    if (!mapReady) options[0].disabled = true;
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
    const firstReady = items.find(item => item.state === 'ready');
    select.value = mapReady || !firstReady ? '' : firstReady.id;
  }

  function review() {
    const sugar = selectedSugar();
    renderSugarStatus(sugar);
    const summaryCount = $('.osmotic-summary-count', panel());
    const count = summaryCount ? Number(summaryCount.textContent) || 0 : 0;
    const status = $('.osmotic-review-status', panel());
    const noteEl = $('.osmotic-review-note', panel());
    const start = $('.osmotic-start', panel());
    const gpus = selectedGpus();
    const gpuChoice = gpuControls();

    setText($('.osmotic-summary-sugar', panel()), sugar ? sugar.label : '—');
    setText($('.osmotic-summary-gpus', panel()),
            gpuChoice.length
              ? (gpus.length ? gpus.length + ' selected (' + gpus.join(', ') + ')' : 'none selected')
              : 'no GPU reported — one mdrun at a time');
    const imported = selectedImported();
    const mapping = sugar && (sugar.mappings || []).find(
      entry => entry.file === (controls().osmotic_mapping_candidate || {}).value);
    setText($('.osmotic-summary-mapping', panel()),
            imported ? imported.name + ' · imported' : (mapping ? mapping.name : '—'));
    setText($('.osmotic-summary-solute', panel()), sugar
      ? (imported
        ? imported.solute_root + ' · ' + imported.solute_files_present + ' of ' + imported.solute_files.length
          + ' present'
        : (sugar.state === 'refused'
          ? '— not prepared —'
          : sugar.solute_root + ' · ' + sugar.solute_files_present + ' of ' + sugar.solute_files.length
            + ' present'))
      : '—');
    const threads = settingNumber('osmotic_mdrun_ntomp', 4);
    const ranks = settingNumber('osmotic_mdrun_ranks', 1);
    const cpu = threads * ranks;
    const checkpoint = settingNumber('osmotic_mdrun_cpt', 10);
    const equilibration = settingNumber('osmotic_equilibration_ns', 10);
    const output = settingNumber('osmotic_output_interval_ps', 10);
    setText($('.osmotic-summary-cpu', panel()),
            cpu + ' CPU core' + (cpu === 1 ? '' : 's') + ' per condition (threads ' + threads
            + ' × ranks ' + ranks + ')');
    setText($('.osmotic-summary-checkpoint', panel()), checkpoint + ' min');
    setText($('.osmotic-summary-equilibration', panel()), equilibration + ' ns');
    setText($('.osmotic-summary-output', panel()), output + ' ps');
    setText($('.osmotic-summary-onfail', panel()),
            'Resume from the last checkpoint, up to ' + attemptsMax()
            + ' attempts · then carry on past a failed condition');

    const refused = !sugar
      || (imported ? imported.state === 'refused' : sugar.state === 'refused');
    const blocked = !refused
      && (imported ? imported.state === 'blocked' : sugar.state === 'blocked');
    const noGpu = gpuChoice.length > 0 && !gpus.length;
    let statusText = 'Ready', note = '';
    if (refused) {
      statusText = 'Blocked';
      note = imported
        ? 'Start is disabled: this imported CG model is not ready ('
          + (imported.blockers || []).join(' ') + ').'
        : 'Start is disabled: this carbohydrate has no mapping and no ready imported CG model, so the box '
          + 'cannot be sized.';
    } else if (blocked) {
      statusText = 'Blocked';
      note = 'Start is disabled: the run would fail in prepare, where the missing file is named.';
    } else if (!count) {
      statusText = 'No series';
      note = 'Start is disabled: add at least one concentration.';
    } else if (outside) {
      statusText = 'Refused';
      note = 'Start is disabled: ' + outside + ' concentration is outside the paper\'s range, and the route '
        + 'refuses the whole series rather than part of it.';
    } else if (noGpu) {
      statusText = 'No GPUs';
      note = 'Start is disabled: select at least one GPU device, or use a host that reports none.';
    } else {
      note = 'Queues ' + count + ' condition' + (count === 1 ? '' : 's') + ' as one run: they run one per selected '
        + 'GPU, up to the safe CPU limit, each in its own directory with its own checkpoint. A failed one resumes '
        + 'where it stopped and the ones that finished are not repeated.';
    }
    setText(status, statusText);
    if (status) status.className = 'osmotic-review-status ' + (statusText === 'Ready' ? 'ready' : 'blocked');
    setText(noteEl, note);
    if (start) start.disabled = refused || blocked || !count || outside > 0 || noGpu;
  }

  function renderSetup(setup) {
    const body = $('.osmotic-setup-rows', panel());
    if (!body || !setup) return;
    const box = setup.box_nm || [];
    const rows = [
      ['Box', box.join(' × ') + ' nm — <code>osmotic_box.BOX_NM</code>, the paper\'s box, fixed for the whole series'],
      ['Dividing area', setup.dividing_area_nm2 + ' nm² — <code>osmotic_box.dividing_area_nm2()</code>; the force '
        + 'is divided by this, and the build records it so the analysis never recomputes it'],
      ['Confinement', 'flat within ' + setup.confinement_nm + ' nm of the box centre, '
        + setup.confinement_kj_mol_nm2 + ' kJ/mol/nm² beyond it — the paper\'s flat bottom, exactly the quarter box'],
      ['Placement', '<code>' + (setup.placement || 'polyply') + '</code> — the paper\'s initial-configuration '
        + 'generator; solute molecules start inside the central slab and water fills the rest of the box'],
      ['Walls', 'PLUMED, one <code>UPPER_WALLS</code>/<code>LOWER_WALLS</code> pair per molecule at <code>KAPPA = '
        + setup.kappa + '</code> — half the paper\'s constant because PLUMED writes <code>V = KAPPA·(x−AT)²</code>. '
        + 'The wall coordinate is relative to the restrained <code>REF</code> bead, so the walls follow the box '
        + 'centre as the z length changes'],
      ['Restraint', 'the reference bead <code>REF</code>, restrained to the box centre in z at '
        + setup.restraint_kj_mol_nm2 + ' kJ/mol/nm² with <code>refcoord-scaling = all</code> — '
        + '<code>osmotic.REFERENCE_RESTRAINT</code>'],
      ['Salt', 'none added — the osmometry it compares against measured salt-free solutions'],
      ['Seed', 'the mdps fix <code>gen-seed = -1</code>; polyply generates the initial configuration. '
        + 'Not a control: a series is comparable because its conditions share these'],
    ];
    body.replaceChildren(...rows.map(([label, text]) => {
      const tr = document.createElement('tr');
      const head = document.createElement('td');
      head.textContent = label;
      const cell = document.createElement('td');
      cell.innerHTML = text;
      tr.append(head, cell);
      return tr;
    }));
  }

  function conditionRow(condition) {
    const measured = condition.measured;
    const paper = condition.paper;
    const molality = condition.molality_requested;
    const measuredError = measured && measured.pressure_error_bar !== undefined
      && measured.pressure_error_bar !== null
      ? ' ± ' + Number(measured.pressure_error_bar).toFixed(3) : '';
    const cells = [
      molality === null || molality === undefined ? '—' : Number(molality).toFixed(1),
      condition.solute_molecules === null || condition.solute_molecules === undefined
        ? '—' : String(condition.solute_molecules),
      measured ? Number(measured.pressure_bar).toFixed(3) + measuredError + ' bar'
        : (condition.state === 'failed' ? '— failed'
          : (Number(molality) === 0 ? '— control' : '— not measured')),
      paper ? Number(paper.pressure_bar).toFixed(2) + ' ± ' + Number(paper.uncertainty_bar).toFixed(2) : '—',
      condition.ratio === null || condition.ratio === undefined ? '—' : Number(condition.ratio).toFixed(2),
    ];
    const tr = document.createElement('tr');
    cells.forEach(text => {
      const cell = document.createElement('td');
      cell.textContent = text;
      tr.append(cell);
    });
    return tr;
  }

  function runRow(job) {
    const molalities = ((job.settings || {}).molalities || []).length;
    const cells = [
      job.id,
      job.label || '—',
      job.status || '—',
      molalities ? String(molalities) : '—',
    ];
    const tr = document.createElement('tr');
    if (job.id) tr.dataset.run = job.id;
    cells.forEach(text => {
      const cell = document.createElement('td');
      cell.textContent = text;
      tr.append(cell);
    });
    return tr;
  }

  // The run-type filter on the run list: one request, this run type only. The conditions the panel already reads
  // are *files* of one of these runs; this is the other half, the runs themselves -- the one that shows a series
  // that failed before it measured anything.
  function renderRuns() {
    return api('/api/jobs?run_type=osmotic&limit=20').then(body => {
      const rows = $('.osmotic-run-rows', panel());
      if (!rows) return;
      const jobs = body.jobs || [];
      rows.replaceChildren(...jobs.map(runRow));
      setText($('.osmotic-runs-note', panel()), jobs.length
        ? jobs.length + ' of ' + body.total + ' run(s) of this run type' + (jobs.length < body.total
          ? ' — the newest page, as the endpoint pages at 20. ' : '. ')
          + 'One run owns every concentration: a series is not N jobs.'
        : 'No run of this type exists yet, so there is nothing to read beside the conditions.');
    }, error => {
      setText($('.osmotic-runs-note', panel()), 'The runs could not be read: ' + error.message);
    });
  }

  function renderSeries() {
    return api('/api/osmotic/conditions').then(body => {
      const rows = $('.osmotic-series-rows', panel());
      if (!rows) return;
      const conditions = body.conditions || [];
      rows.replaceChildren(...conditions.map(conditionRow));
      setText($('.osmotic-reader-title', panel()), (body.molecule_id || 'The series') + ', measured');
      const measured = conditions.filter(condition => condition.measured).length;
      setText($('.osmotic-reader-note', panel()), conditions.length
        ? measured + ' of ' + conditions.length + ' conditions have a measurement; the rest are a gap, and no '
          + 'curve is drawn through one. A completed series is execution and measurement, not a validated model.'
        : 'No condition has recorded a measurement yet, so there is no series to show.');
    }, error => {
      setText($('.osmotic-reader-note', panel()), 'The series could not be read: ' + error.message);
    });
  }

  function queue(event) {
    event.preventDefault();
    const sugar = selectedSugar();
    const imported = selectedImported();
    if (!sugar || (!imported && sugar.state !== 'ready')) return;
    if (imported && imported.state !== 'ready') return;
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
      solute_root: imported ? imported.solute_root : sugar.solute_root,
    };
    if (imported) body.imported_id = imported.id;
    else body.mapping_candidate = controls().osmotic_mapping_candidate.value;
    const gpus = selectedGpus();
    if (gpuControls().length) body.mdrun_gpus = gpus;
    const start = $('.osmotic-start', panel());
    if (start) start.disabled = true;
    return post('/api/osmotic/series', body).then(result => {
      const count = result.count || (result.molalities || []).length;
      notice('Series queued: ' + count + ' condition' + (count === 1 ? '' : 's') + ' in run '
        + (result.run_id || '') + ' (series ' + (result.series_id || '') + '). One run owns them all: conditions '
        + 'run across the selected GPUs and the series carries on past a failed condition. Scientific validation '
        + 'is not established by a completed series.');
    }, error => {
      notice('The series was not queued: ' + error.message);
    }).finally(review);
  }

  function wire() {
    if (wired) return;
    wired = true;
    const root = form();
    const list = $('.osmotic-concentrations', root);
    list.addEventListener('input', recount);
    list.addEventListener('click', event => {
      const remove = event.target.closest('.osmotic-conc-remove');
      if (!remove) return;
      remove.closest('.osmotic-conc-row').remove();
      recount();
    });
    $('.osmotic-add-conc', panel()).addEventListener('click', () => {
      const rows = $$('.osmotic-conc-row input', panel());
      const last = rows.length ? Number(rows[rows.length - 1].value) || 0 : 0;
      list.append(row(Math.min(range()[1], rows.length ? last + 0.5 : 0.5).toFixed(1)));
      recount();
    });
    $('.osmotic-reset-conc', panel()).addEventListener('click', () => fill(DEFAULT_SERIES));
    numberInput().addEventListener('input', recount);
    root.addEventListener('change', event => {
      if (event.target.name === 'osmotic_sugar') {
        renderImported(selectedSugar());
        renderMapping(selectedSugar());
        recount();
      }
      if (event.target.name === 'osmotic_imported_model') {
        renderMapping(selectedSugar());
        recount();
      }
      if (event.target.name === 'osmotic_mapping_candidate') recount();
      if (event.target.name === 'osmotic_gpu') recount();
    });
    root.addEventListener('input', event => {
      if (event.target.name === 'osmotic_temperature_k') {
        setText($('.osmotic-summary-temp', panel()), (Number(event.target.value) || 0).toFixed(2) + ' K');
      }
      if (event.target.closest('.osmotic-run-settings')) recount();
    });
    root.addEventListener('submit', queue);
  }

  async function mount() {
    const root = panel();
    if (!root) return;
    wire();
    catalogue = await cachedApi('/api/osmotic/catalogue');
    const sugars = catalogue.sugars || [];
    const select = controls().osmotic_sugar;
    // The ready sugar opens selected when there is one -- the panel is usable without a decision nobody has
    // made yet -- otherwise the first, whose refusal is then the panel's own statement.
    const preferred = sugars.find(sugar => sugar.state === 'ready') || sugars[0];
    const mappings = sugar => (sugar.mappings || []);
    const imported = sugar => (sugar.imported_models || []);
    select.replaceChildren(...sugars.map(sugar => new Option(
      sugar.molecule_id + ' · ' + (sugar.state === 'ready'
        ? (mappingReady(sugar)
          ? mappings(sugar).length + (mappings(sugar).length === 1 ? ' mapping, solute files present'
            : ' mappings, solute files present')
          : imported(sugar).length + (imported(sugar).length === 1 ? ' imported model, ready'
            : ' imported models, ready'))
        : sugar.state === 'blocked' ? 'blocked or files missing' : 'no usable solute model (refused)'),
      sugar.molecule_id)));
    if (preferred) select.value = preferred.molecule_id;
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
    setText($('.osmotic-summary-temp', panel()), (Number((controls().osmotic_temperature_k || {}).value) || 0).toFixed(2) + ' K');
    if (!$('.osmotic-conc-row', panel())) fill(DEFAULT_SERIES);
    recount();
    await Promise.all([renderSeries(), renderRuns()]);
  }

  return { mount };
}