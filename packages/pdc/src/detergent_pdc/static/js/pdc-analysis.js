// The pdc feature's PDC analysis tab.
//
// One completed protein-detergent run at a time: the newest published `pdc-structure` record, and the run's own
// `trajectory-overview`. Every number carries its sample, cutoff, method and caveat. The producer publishes one PNG
// per plotted metric; the record's route hands back `figures: [{name, path}]` and each is fetched through the run's
// artifact route, so the tab never guesses a sibling path.
//
// Nothing here is the first word: a completed run queues `pdc-structure`, `pdc-interaction-energy` and the core
// `trajectory-overview` for itself when it stops. **Recompute structure** exists only for changed thresholds -- a
// different payload is a different attempt -- and **Compute overview** / **Compute interaction energy** are fallbacks
// for a run whose automatic attempt failed or whose tab was opened before it settled. The overview's record is the
// same one the Run view's Analysis card reads. A 404 from the record route is the "not computed yet" state, not a
// failure.
//
// The tab draws no verdict, no mild/harsh label and no trend. A v1 record answers "not measured" for the metrics it
// predates; a run with no protein answers "not defined" for the protein interface; a failed attempt reports its own
// sentence and leaves the previous published data readable.
import { $, api, artifactText, artifactUrl, cell, csvCell, extensionLeg, fixed, liveVisible, number,
         pollMilliseconds, shortTime, thousands, whenLive } from '/static/js/shared.js';

const KIND = 'pdc-structure';
const OVERVIEW = 'trajectory-overview';
const INTERACTION = 'pdc-interaction-energy';
const UNSETTLED = ('queued running').split(' ');

//: The run index: `/api/jobs` pages at 100 rows, so the panel keeps asking while the answer says there is more.
//: The cap keeps one tab from reading an unbounded list; crossing it is disclosed in the count line, never hidden.
const RUN_PAGE = 100;
const MAX_RUNS = 500;

//: The kind's own four thresholds, in the order the options disclosure states them. The keys are the producer's
//: payload names; a blank field is simply absent, which is what "the server default" means.
const THRESHOLDS = [
  {key: 'rdf_bin_nm', input: '#pdc-opt-bin', label: 'RDF bin'},
  {key: 'rdf_rmax_nm', input: '#pdc-opt-rmax', label: 'RDF maximum'},
  {key: 'contact_nm', input: '#pdc-opt-contact', label: 'Contact cutoff'},
  {key: 'water_cutoff_nm', input: '#pdc-opt-water', label: 'Water cutoff'},
];

//: The two receptor RDF rows and the four contact groups, in the papers' order. A row the record does not carry is a
//: state ("not measured"), never a zero.
const RDF_PAIRS = [['protein', 'head'], ['protein', 'tail']];
const CONTACT_GROUPS = [['protein', 'head'], ['protein', 'tail'], ['water', 'head'], ['water', 'tail']];

//: The record's per-metric figure names, which are the producer's committed names.
const FIGURES = {
  rdf: 'pdc-structure-rdf.png',
  proteinContacts: 'pdc-structure-contacts-protein.png',
  waterContacts: 'pdc-structure-contacts-water.png',
  shape: 'pdc-structure-shape.png',
  aggregation: 'pdc-structure-aggregation.png',
  sasa: 'pdc-structure-sasa.png',
  spatial: 'pdc-structure-spatial.png',
};

const pairLabel = ([first, second], curve = null) => {
  const firstLabel = curve?.first_label || (first === 'protein' && curve?.reference === 'com' ? 'receptor COM' : first);
  const secondLabel = curve?.second_label || second;
  if (first === 'protein' || first === 'receptor') return `${firstLabel} → ${secondLabel}`;
  return `${firstLabel} – ${secondLabel}`;
};

function newestTask(tasks, kind) {
  return (tasks || []).filter(task => task && task.kind === kind).at(-1) || null;
}

//: The facts a read answers for: a pending attempt's progress alone does not change its record.
function taskSignature(task) {
  if (!task) return '';
  return JSON.stringify([task.id ?? '', task.kind ?? '', task.status ?? '', task.directory ?? '',
                         task.payload ?? null, task.error ?? '']);
}

function emptyState(title, sentence) {
  const line = document.createElement('div');
  line.className = 'pds-empty';
  const lead = document.createElement('b');
  lead.textContent = title;
  line.append(lead, document.createTextNode(` ${sentence}`));
  return line;
}

function notice(title, sentence) {
  const line = document.createElement('div');
  line.className = 'pds-notice';
  line.innerHTML = `<b>${cell(title)}</b> ${cell(sentence)}`;
  return line;
}

function chip(label, kind) {
  const span = document.createElement('span');
  span.className = `pds-chip ${kind}`;
  span.textContent = label;
  return span;
}

function heading(text) {
  const line = document.createElement('h4');
  line.className = 'pds-heading';
  line.textContent = text;
  return line;
}

function subHead(title, chips, help = null) {
  const line = document.createElement('div');
  line.className = 'pds-sub-head';
  const strong = document.createElement('b');
  strong.textContent = title;
  line.append(strong, ...chips.map(([label, kind]) => chip(label, kind)));
  if (help) line.append(help);
  return line;
}

// The house info control (new-run.js's `attachHelpIcons`), here for a table title: a real focusable button whose
// `aria-describedby` names the tooltip. Hover and keyboard focus show the tip (CSS); a click pins it for touch.
function closeInfoTips() {
  document.querySelectorAll('.pdc-analysis .setting-tip.is-open').forEach(tip => tip.classList.remove('is-open'));
  const active = document.activeElement;
  if (active?.classList?.contains('info-btn') && active.closest('.pdc-analysis')) active.blur();
}

function infoTip(label, text) {
  const wrap = document.createElement('span');
  wrap.className = 'field-help';
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'info-btn';
  button.textContent = 'i';
  button.setAttribute('aria-label', `About ${label}`);
  const tip = document.createElement('span');
  tip.className = 'setting-tip';
  tip.id = `pdc-help-${label.replace(/[^a-z0-9]+/gi, '-').toLowerCase()}`;
  tip.setAttribute('role', 'tooltip');
  tip.textContent = text;
  button.setAttribute('aria-describedby', tip.id);
  button.addEventListener('click', (event) => {
    event.preventDefault();
    event.stopPropagation();
    const wasOpen = tip.classList.contains('is-open');
    closeInfoTips();
    if (!wasOpen) tip.classList.add('is-open');
  });
  wrap.append(button, tip);
  return wrap;
}

function meta(label, value) {
  const line = document.createElement('p');
  line.className = 'pds-meta';
  line.innerHTML = `${cell(label)} <b>${cell(value)}</b>`;
  return line;
}

function metric(label, value, unit = '') {
  return `<div class="pds-fig"><span>${cell(label)}</span><b>${cell(value)}`
    + `${unit ? `<span class="pds-unit">${cell(unit)}</span>` : ''}</b></div>`;
}

function table(headers, rows) {
  const host = document.createElement('table');
  const head = document.createElement('thead');
  const headRow = document.createElement('tr');
  for (const [label, numeric] of headers) {
    const th = document.createElement('th');
    th.textContent = label;
    if (numeric) th.className = 'num';
    headRow.append(th);
  }
  head.append(headRow);
  const body = document.createElement('tbody');
  for (const row of rows) {
    const tr = document.createElement('tr');
    for (const [index, [value, numeric]] of row.entries()) {
      const td = document.createElement('td');
      if (numeric) td.className = 'num';
      if (value instanceof Node) td.append(value); else td.textContent = String(value ?? '');
      tr.append(td);
    }
    body.append(tr);
  }
  host.append(head, body);
  return host;
}

function imageFigure(job, path, caption) {
  const figure = document.createElement('figure');
  figure.className = 'analysis-figure';
  const image = document.createElement('img');
  image.src = artifactUrl(job.id, path);
  image.alt = caption;
  image.loading = 'lazy';
  const note = document.createElement('figcaption');
  note.textContent = caption;
  figure.append(image, note);
  return figure;
}

function downloadUrl(job, path) {
  return `/api/jobs/${encodeURIComponent(job.id)}/artifacts/`
    + String(path).split('/').map(encodeURIComponent).join('/');
}

function link(host, label, href, {download = null} = {}) {
  const anchor = document.createElement('a');
  anchor.className = 'button secondary';
  anchor.href = href;
  anchor.textContent = label;
  if (download) anchor.download = download;
  host.append(anchor);
  return anchor;
}

function csvText(body, overview, interaction) {
  const rows = [['section', 'metric', 'value', 'unit']];
  const add = (section, name, value, unit = '') => {
    if (value === null || value === undefined || value === '') return;
    rows.push([section, name, String(value), unit]);
  };
  const sampling = body.sampling || {};
  for (const key of ['frames_in_file', 'frames_sampled', 'stride', 'span_ns', 'frame_dt_ps']) {
    add('sampling', key, sampling[key], key === 'span_ns' ? 'ns' : key === 'frame_dt_ps' ? 'ps' : '');
  }
  for (const [key, value] of Object.entries(body.thresholds || {})) add('threshold', key, value, 'nm');
  const shape = body.shape_nm || {};
  add('micelle', 'radius_of_gyration', shape.rg?.mean, 'nm');
  add('micelle', 'largest_cluster', body.aggregation?.largest_mean, 'molecules');
  add('micelle', 'free_detergents', body.aggregation?.free_mean, 'molecules');
  add('micelle', 'clusters', body.aggregation?.cluster_count_mean);
  add('micelle', 'asphericity', shape.asphericity?.mean, 'nm2');
  add('micelle', 'relative_shape_anisotropy', shape.relative_shape_anisotropy?.mean);
  for (const curve of body.rdf || []) {
    const pair = `${curve.first}_${curve.second}`;
    add('rdf', `${pair}_first_peak`, curve.first_peak_nm, 'nm');
    add('rdf', `${pair}_g_at_peak`, curve.first_peak_g);
    (curve.r_nm || []).forEach((r, index) => add('rdf', `${pair}_g`, curve.g?.[index], ''));
  }
  for (const group of body.contacts?.groups || []) {
    const pair = `${group.first}_${group.second}`;
    add('contacts', `${pair}_mean`, group.mean, group.unit || 'beads');
    add('contacts', `${pair}_sem`, group.sem, 'beads');
    add('contacts', `${pair}_cutoff`, group.cutoff_nm, 'nm');
    (group.series?.time_ns || []).forEach((time, index) =>
      add('contacts', `${pair}_series`, group.series?.contacts?.[index], `beads@${time}ns`));
  }
  if (overview?.data) {
    const data = overview.data;
    add('overview', 'rmsd_mean', data.rmsd_nm?.mean, 'nm');
    add('overview', 'rmsf_mean', data.rmsf_nm?.mean, 'nm');
    add('overview', 'rg_mean', data.gyration_nm?.mean, 'nm');
  }
  for (const pair of interaction?.data?.pairs || []) {
    const name = `${pair.first}_${pair.second}`;
    add('interaction', `${name}_lj_sr_mean`, pair.lj_sr_mean_kj_mol, 'kJ/mol');
    add('interaction', `${name}_coul_sr_mean`, pair.coul_sr_mean_kj_mol, 'kJ/mol');
    add('interaction', `${name}_total_mean`, pair.total_mean_kj_mol, 'kJ/mol');
  }
  return `${rows.map(row => row.map(csvCell).join(',')).join('\n')}\n`;
}

export function createPdcAnalysis() {
  let wired = false;
  let ready = null;
  let runs = [];
  let runsLoaded = false;
  let runsTruncated = false;
  let current = null;
  let attempts = [];
  let record = null;
  let overview = null;
  let interaction = null;
  let note = '';
  let busy = false;
  //: Whether a threshold field has been edited since the run was chosen. A published structure whose payload still
  //: equals the form is not a reason to recompute; an edit that differs from it is.
  let optionsDirty = false;
  let token = 0;
  let timer = null;
  let objectUrls = [];
  let structureKey = null;
  let structureRecord = null;
  let overviewKey = null;
  let overviewState = null;
  let interactionKey = null;
  let interactionState = null;
  let lastRender = null;

  const select = () => $('#pdc-analysis-run');
  const compute = () => $('#pdc-analysis-compute');
  const search = () => $('#pdc-analysis-search');
  const proteinFilter = () => $('#pdc-analysis-protein');
  const detergentFilter = () => $('#pdc-analysis-detergent');
  const countLine = () => $('#pdc-analysis-count');
  const title = () => $('#pdc-analysis-title');
  const identity = () => $('#pdc-analysis-identity');
  const status = () => $('#pdc-analysis-status');
  const stats = () => $('#pdc-analysis-stats');
  const body = () => $('#pdc-analysis-body');

  function clearTimer() {
    if (timer) { clearTimeout(timer); timer = null; }
  }

  function resetObjectUrls() {
    for (const url of objectUrls) URL.revokeObjectURL(url);
    objectUrls = [];
  }

  function objectUrl(text, type) {
    const url = URL.createObjectURL(new Blob([text], {type}));
    objectUrls.push(url);
    return url;
  }

  function reflectUrl(id) {
    const url = new URL(location.href);
    if (id) url.searchParams.set('run', id); else url.searchParams.delete('run');
    history.replaceState(null, '', `${url.pathname}${url.search}${url.hash}`);
  }

  function options() {
    const chosen = {};
    for (const spec of THRESHOLDS) {
      const input = $(spec.input);
      const raw = (input?.value || '').trim();
      if (!raw) continue;
      const value = Number(raw);
      if (!Number.isFinite(value)) throw new Error(`${spec.label} must be a number, not ${raw}.`);
      chosen[spec.key] = value;
    }
    return chosen;
  }

  //: The requested thresholds an attempt recorded, with object key order ignored: the same options are the same
  //: request, and a changed one is the only reason the structure button acts.
  function sameOptions(left, right) {
    const canonical = value => JSON.stringify(Object.keys(value || {}).sort()
      .map(key => [key, value[key]]));
    return canonical(left) === canonical(right);
  }

  function structureRecomputeAllowed() {
    const latest = newestTask(attempts, KIND);
    // No settled attempt (an automatic one still to come, or one that failed) is the fallback door, not a recompute.
    if (!latest || !['completed', 'skipped'].includes(latest.status)) return true;
    if (!optionsDirty) return false;
    try {
      return !sameOptions(latest.payload, options());
    } catch {
      return false;
    }
  }

  function describe(job) {
    return [job.label || job.id, job.detergent || job.molecule_id || 'molecule',
            job.created ? String(job.created).slice(0, 10) : ''].filter(Boolean).join(' · ');
  }

  // ------------------------------------------------------------------------------------------------- the run

  // A job's recorded protein is a path (`workspace/dashboard/proteins/2ydo.pdb`); the index groups by its basename,
  // the same rule a pdc run label uses. A micelle-only job has no path, so it is search-only and never offered.
  const proteinName = (job) => String(job?.protein || '').split('/').pop().replace(/\.pdb$/i, '');
  const detergentName = (job) => String(job?.detergent || job?.molecule_id || '');
  const words = (value) => String(value || '').toLowerCase().split(/\s+/).filter(Boolean);
  const completedRuns = () => runs.filter(job => job.status === 'completed');
  const filtersActive = () => Boolean((search()?.value || '').trim()
    || proteinFilter()?.value || detergentFilter()?.value);
  const micelleOnly = () => Boolean(current) && !proteinName(current);

  function matchesSearch(job, query) {
    const haystack = [job.label, job.id, proteinName(job), detergentName(job), job.created]
      .join(' ').toLowerCase();
    return words(query).every(word => haystack.includes(word));
  }

  // The offered list is the protein–detergent runs; micelle-only runs join it only when a non-empty search matches
  // them, and the protein filter is not applied to them (they have no protein to filter on).
  function filteredRuns() {
    const query = (search()?.value || '').trim();
    const protein = proteinFilter()?.value || '';
    const detergent = detergentFilter()?.value || '';
    const base = completedRuns().filter(job => !detergent || detergentName(job) === detergent);
    const proteinRuns = base.filter(job => proteinName(job)
      && (!protein || proteinName(job) === protein) && matchesSearch(job, query));
    const micelle = query
      ? base.filter(job => !proteinName(job) && matchesSearch(job, query)) : [];
    return {proteinRuns, micelle};
  }

  function setFiltersEnabled(on) {
    for (const element of [search(), proteinFilter(), detergentFilter()]) {
      if (element) element.disabled = !on;
    }
  }

  function populateFilters() {
    const offered = completedRuns();
    const proteins = [...new Set(offered.map(proteinName).filter(Boolean))].sort();
    const detergents = [...new Set(offered.map(detergentName).filter(Boolean))].sort();
    proteinFilter().replaceChildren(new Option('All proteins', ''),
      ...proteins.map(name => new Option(name, name)));
    detergentFilter().replaceChildren(new Option('All detergents', ''),
      ...detergents.map(name => new Option(name, name)));
  }

  function renderPicker() {
    if (!runsLoaded) return;
    const picker = select();
    const {proteinRuns, micelle} = filteredRuns();
    const groups = new Map();
    for (const job of proteinRuns) {
      const name = proteinName(job);
      if (!groups.has(name)) groups.set(name, []);
      groups.get(name).push(job);
    }
    picker.replaceChildren();
    const shown = new Set([...proteinRuns, ...micelle].map(job => job.id));
    if (shown.size) picker.append(new Option('Choose a completed run', ''));
    for (const name of [...groups.keys()].sort()) {
      const group = document.createElement('optgroup');
      group.label = name;
      for (const job of groups.get(name)) {
        group.append(new Option(`${job.label || job.id} · ${detergentName(job)}`, job.id));
      }
      picker.append(group);
    }
    if (micelle.length) {
      const group = document.createElement('optgroup');
      group.label = 'Micelle-only · no protein';
      for (const job of micelle) {
        group.append(new Option(`${job.label || job.id} · ${detergentName(job)} · micelle only`, job.id));
      }
      picker.append(group);
    }
    // A run chosen by `?run=` or `window.pdcSetRun` keeps an option even when the active filters hide it, so the
    // control never states a selection it does not hold.
    const job = current ? runs.find(candidate => candidate.id === current.id) : null;
    if (job && job.status === 'completed' && !shown.has(job.id)) {
      const group = document.createElement('optgroup');
      group.label = 'Selected run';
      group.append(new Option(`${job.label || job.id} · outside the filter`, job.id));
      picker.append(group);
    }
    if (!shown.size && !(job && job.status === 'completed')) {
      picker.append(new Option(filtersActive() ? 'No run matches these filters'
        : 'No completed protein–detergent run yet', ''));
    }
    picker.value = job && job.status === 'completed' ? job.id : '';
  }

  function renderCount() {
    const host = countLine();
    if (!host) return;
    const {proteinRuns, micelle} = filteredRuns();
    const totalProtein = completedRuns().filter(job => proteinName(job)).length;
    const totalMicelle = completedRuns().filter(job => !proteinName(job)).length;
    const parts = [
      `<b>${proteinRuns.length}</b> of ${totalProtein} protein–detergent `
        + `${totalProtein === 1 ? 'run' : 'runs'} offered`,
      `<b>${totalMicelle}</b> micelle-only ${totalMicelle === 1 ? 'run' : 'runs'} searchable, `
        + 'not listed by default',
    ];
    if (micelle.length) {
      parts.push(`<b>${micelle.length}</b> micelle-only `
        + `${micelle.length === 1 ? 'match' : 'matches'} shown`
        + (proteinFilter()?.value ? ' (protein filter not applied to micelle-only runs)' : ''));
    }
    if (runsTruncated) parts.push(`the run list was truncated to the first ${runs.length} pdc runs`);
    host.innerHTML = parts.join(' · ');
  }

  async function loadRuns() {
    const picker = select();
    picker.replaceChildren(new Option('Looking for completed runs…', ''));
    picker.disabled = true;
    setFiltersEnabled(false);
    runs = [];
    runsLoaded = false;
    runsTruncated = false;
    let total = 0;
    try {
      let page = 1;
      while (page <= Math.ceil(MAX_RUNS / RUN_PAGE)) {
        const payload = await api(`/api/jobs?run_type=pdc&limit=${RUN_PAGE}&page=${page}`);
        const batch = Array.isArray(payload.jobs) ? payload.jobs : [];
        runs.push(...batch);
        total = number(payload.total) ?? runs.length;
        if (runs.length >= total || batch.length < RUN_PAGE) break;
        page += 1;
      }
    } catch (error) {
      picker.replaceChildren(new Option('The run list could not be read', ''));
      if (countLine()) countLine().textContent = `The run list could not be read: ${error.message}`;
      note = `The run list could not be read: ${error.message}`;
      renderStatus();
      return;
    }
    runs = runs.filter(job => job.run_type === 'pdc');
    runsTruncated = runs.length < total;
    runsLoaded = true;
    populateFilters();
    setFiltersEnabled(true);
    picker.disabled = false;
    renderPicker();
    renderCount();
  }

  async function choose(id) {
    const job = runs.find(candidate => candidate.id === id) || null;
    reflectUrl(id || '');
    await loadJob(job);
  }

  async function loadJob(job) {
    token += 1;
    const mine = token;
    clearTimer();
    resetObjectUrls();
    current = job ? {id: job.id, label: job.label, molecule_id: job.molecule_id,
                     detergent: job.detergent, protein: job.protein,
                     status: job.status, created: job.created} : null;
    renderPicker();
    attempts = [];
    record = null;
    overview = null;
    interaction = null;
    note = '';
    busy = false;
    optionsDirty = false;
    structureKey = null;
    structureRecord = null;
    overviewKey = null;
    overviewState = null;
    interactionKey = null;
    interactionState = null;
    lastRender = null;
    updateControls();
    renderIdentity();
    renderStatus();
    title().textContent = current ? (current.label || current.id) : 'Choose a run';
    if (!current) {
      body().replaceChildren(emptyState('Choose a completed run.',
        'Shape, radial distributions and bead contacts are read from one bounded sample of the run’s production '
        + 'leg, and the run’s own trajectory overview is shown beside them.'));
      return;
    }
    if (current.status !== 'completed') {
      body().replaceChildren(notice('This run is still running.',
        'Analyses are queued on a stopped run. The structure, interaction energy and overview arrive once it completes.'));
      return;
    }
    body().replaceChildren(emptyState('Reading this run…', ''));
    await refresh(mine);
  }

  async function refresh(mine) {
    const job = current;
    if (!job || job.status !== 'completed') return;
    note = '';
    let tasks = [];
    let summaryError = '';
    try {
      tasks = await api(`/api/jobs/${encodeURIComponent(job.id)}/analyses?view=summary`);
    } catch (error) {
      if (mine !== token) return;
      summaryError = `This run’s analyses could not be read: ${error.message}`;
    }
    if (mine !== token) return;
    attempts = Array.isArray(tasks) ? tasks : [];
    const [structure, overviewRead, interactionRead] = await Promise.all([
      readStructure(job, attempts).then(answer => ({answer}), error => ({error})),
      readOverview(job, attempts),
      readInteraction(job, attempts),
    ]);
    if (mine !== token) return;
    note = summaryError;
    // A 404 is the state "nothing computed yet"; every other answer is a read that failed.
    if (structure.error && structure.error.status !== 404) {
      note = `The structure analysis could not be read: ${structure.error.message}`;
    }
    record = structure.answer && typeof structure.answer === 'object' ? structure.answer : null;
    overview = overviewRead;
    interaction = interactionRead;
    const signature = JSON.stringify([current, note, attempts.map(taskSignature)]);
    if (!lastRender || lastRender.signature !== signature || lastRender.record !== record
        || lastRender.overview !== overview || lastRender.interaction !== interaction) {
      lastRender = {signature, record, overview, interaction};
      render();
    }
    schedule(job, mine);
  }

  async function readStructure(job, tasks) {
    const task = newestTask(tasks, KIND);
    const key = `${job.id}\u0000${taskSignature(task)}`;
    if (structureKey === key) return structureRecord;
    try {
      const answer = await api(`/api/jobs/${encodeURIComponent(job.id)}/${KIND}`);
      if (answer && typeof answer === 'object') {
        structureKey = key;
        structureRecord = answer;
      }
      return answer;
    } catch (error) {
      // While the attempt is still running, its absence is the same answer until its status moves.
      if (error.status === 404 && task && UNSETTLED.includes(task.status)) {
        structureKey = key;
        structureRecord = null;
      }
      throw error;
    }
  }

  async function readInteraction(job, tasks) {
    const task = newestTask(tasks, INTERACTION);
    const key = `${job.id}\u0000${taskSignature(task)}`;
    if (interactionKey === key) return interactionState;
    let state;
    if (!task) state = {missing: true};
    else if (UNSETTLED.includes(task.status)) state = {missing: true, pending: task};
    else if (task.status !== 'completed') state = {missing: true, failed: task};
    else {
      try {
        state = {task, data: await api(`/api/jobs/${encodeURIComponent(job.id)}/${INTERACTION}`)};
      } catch (error) {
        if (error.status === 404) return {missing: true};
        return {missing: true, error: `The interaction energy could not be read: ${error.message}`};
      }
    }
    interactionKey = key;
    interactionState = state;
    return state;
  }

  async function readOverview(job, tasks) {
    const task = newestTask(tasks, OVERVIEW);
    const key = `${job.id}\u0000${taskSignature(task)}`;
    if (overviewKey === key) return overviewState;
    let state;
    if (!task) state = {missing: true};
    else if (UNSETTLED.includes(task.status)) state = {missing: true, pending: task};
    else if (task.status !== 'completed') state = {missing: true, failed: task};
    else {
      const directory = String(task.directory || '').replace(/\/+$/, '');
      if (!directory) {
        state = {missing: true, error: 'The overview attempt records no directory.'};
      } else {
        try {
          const result = JSON.parse(await artifactText(job.id, `${directory}/result.json`, {strict: true}));
          const directoryName = String(result.output_directory || '').replace(/^\.\/?$/, '');
          const output = [directory, directoryName].filter(Boolean).join('/');
          const data = JSON.parse(await artifactText(job.id, `${output}/trajectory-overview.json`, {strict: true}));
          state = {task, data, jsonPath: `${output}/trajectory-overview.json`,
                   pngPath: `${output}/trajectory-overview.png`};
        } catch (error) {
          return {missing: true, error: `The published overview could not be read: ${error.message}`};
        }
      }
    }
    overviewKey = key;
    overviewState = state;
    return state;
  }

  function schedule(job, mine) {
    clearTimer();
    if (!attempts.some(task => UNSETTLED.includes(task.status)
            && (task.kind === KIND || task.kind === OVERVIEW || task.kind === INTERACTION))) return;
    if (!liveVisible()) return;
    timer = setTimeout(() => {
      timer = null;
      if (mine === token && current && current.id === job.id && liveVisible()) refresh(mine).catch(() => {});
    }, Number(window.__pdcAnalysisPollMs) || pollMilliseconds(2000));
  }

  function resume() {
    if (!current || !liveVisible()) return;
    if (!attempts.some(task => UNSETTLED.includes(task.status)
            && (task.kind === KIND || task.kind === OVERVIEW || task.kind === INTERACTION))) return;
    clearTimer();
    refresh(token).catch(() => {});
  }

  // ------------------------------------------------------------------------------------------------ the queue

  function updateControls() {
    const ready = Boolean(current && current.status === 'completed');
    const latest = newestTask(attempts, KIND);
    const pending = Boolean(latest && UNSETTLED.includes(latest.status));
    const published = Boolean(attempts.some(task => task.kind === KIND && task.status === 'completed'));
    // The structure arrives by itself; the button is the "these thresholds are different" door, so it is enabled
    // only when the options differ from the attempt that last ran. A failed attempt is no baseline: it is retried.
    const allowed = structureRecomputeAllowed();
    const button = compute();
    if (!button) return;
    button.disabled = !ready || busy || pending || !allowed;
    button.title = !allowed ? 'Change an option to recompute the structure.' : '';
    button.textContent = busy ? 'Queueing…' : pending ? 'Computing…'
      : published ? 'Recompute structure' : 'Compute structure';
  }

  async function queue(kind, payload) {
    if (!current || current.status !== 'completed' || busy) return;
    busy = true;
    note = '';
    updateControls();
    renderStatus();
    try {
      await api(`/api/jobs/${encodeURIComponent(current.id)}/${kind}`, {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)});
    } catch (error) {
      busy = false;
      note = `The ${kind} analysis was not queued: ${error.message}`;
      updateControls();
      renderStatus();
      return;
    }
    busy = false;
    lastRender = null;
    const mine = token;
    await refresh(mine);
  }

  function requestStructure() {
    let payload;
    try {
      payload = options();
    } catch (error) {
      note = error.message;
      renderStatus();
      return;
    }
    queue(KIND, payload);
  }

  // -------------------------------------------------------------------------------------------------- the view

  function renderIdentity() {
    const host = identity();
    host.replaceChildren();
    if (!current) {
      host.textContent = 'Choose a completed protein-detergent run.';
      return;
    }
    host.textContent = describe(current);
    host.append(' ', chip('data only', 'kind'), ' ', chip('not validated', 'gmx'));
  }

  function renderStatus() {
    const host = status();
    const lines = [];
    if (note) lines.push(note);
    const pending = attempts.filter(task => UNSETTLED.includes(task.status)
      && (task.kind === KIND || task.kind === OVERVIEW || task.kind === INTERACTION));
    if (pending.length) {
      lines.push(pending.map(task => `${task.kind} ${task.status}`).join(' · '));
    }
    for (const kind of [KIND, OVERVIEW, INTERACTION]) {
      const task = newestTask(attempts, kind);
      if (!task || UNSETTLED.includes(task.status) || task.status === 'completed') continue;
      lines.push(`The latest ${kind} attempt ${task.status}: ${task.error || 'no reason recorded'}.`);
    }
    host.textContent = lines.join(' · ');
  }

  function figurePaths(body) {
    const paths = new Map();
    for (const entry of Array.isArray(body.figures) ? body.figures : []) {
      if (!entry || typeof entry !== 'object') continue;
      const name = String(entry.name || '');
      const path = String(entry.path || '');
      if (name && path) paths.set(name, path);
    }
    return paths;
  }

  function statGrid(metrics) {
    const grid = document.createElement('div');
    grid.className = 'pds-figures pdc-stat-grid';
    grid.innerHTML = metrics;
    return grid;
  }

  function figureCell(job, path, caption) {
    const cell = document.createElement('div');
    cell.className = 'pdc-row-cell pdc-figure-cell';
    cell.append(imageFigure(job, path, caption));
    return cell;
  }

  function figureRow(job, paths, specs) {
    // One row of figures, one equal column each. A figure the record does not carry is simply absent.
    const cells = [];
    for (const [name, caption] of specs) {
      const path = paths.get(name);
      if (path) cells.push(figureCell(job, path, caption));
    }
    if (!cells.length) return null;
    const row = document.createElement('div');
    row.className = `pdc-analysis-row pdc-figure-row columns-${cells.length}`;
    row.append(...cells);
    return row;
  }


  /** One figure plate with a tab per view: shape, radial distribution, contacts, protein surface. */
  function figureTabs(groups) {
    const shown = groups.filter(group => group && group.node);
    if (!shown.length) return null;
    const wrap = document.createElement('div');
    wrap.className = 'pdc-figure-tabs';
    const list = document.createElement('div');
    list.className = 'pdc-figure-tablist';
    list.setAttribute('role', 'tablist');
    const panels = document.createElement('div');
    panels.className = 'pdc-figure-panels';
    const tabs = [];
    const select = index => {
      tabs.forEach((tab, i) => tab.setAttribute('aria-selected', String(i === index)));
      [...panels.children].forEach((panel, i) => { panel.hidden = i !== index; });
    };
    shown.forEach((group, index) => {
      const tab = document.createElement('button');
      tab.type = 'button'; tab.className = 'pdc-figure-tab';
      tab.id = `pdc-figure-tab-${index}`;
      tab.setAttribute('role', 'tab');
      tab.setAttribute('aria-controls', `pdc-figure-panel-${index}`);
      tab.setAttribute('aria-selected', String(index === 0));
      tab.textContent = group.label;
      tab.addEventListener('click', () => select(index));
      const panel = document.createElement('div');
      panel.className = 'pdc-figure-panel';
      panel.id = `pdc-figure-panel-${index}`;
      panel.setAttribute('role', 'tabpanel');
      panel.setAttribute('aria-labelledby', tab.id);
      panel.hidden = index !== 0;
      panel.append(group.node);
      tabs.push(tab);
      list.append(tab);
      panels.append(panel);
    });
    wrap.append(list, panels);
    return wrap;
  }

  function cellRow(columns, children) {
    const row = document.createElement('div');
    row.className = `pdc-analysis-row columns-${columns}`;
    for (const child of children) {
      if (!child) continue;
      const cell = document.createElement('div');
      cell.className = 'pdc-row-cell';
      cell.append(child);
      row.append(cell);
    }
    return row;
  }

  function micelleStats(body) {
    const sub = document.createElement('div');
    sub.className = 'pds-sub pdc-micelle-stats';
    const shape = body.shape_nm || {};
    const aggregation = body.aggregation || {};
    const rg = shape.rg || {};
    const asphericity = shape.asphericity || shape.asphericity_nm2 || {};
    const anisotropy = shape.relative_shape_anisotropy || {};
    sub.append(subHead('Micelle', [['pdc-structure', 'kind'], ['gmx gyrate · read-only', 'gmx']]));
    sub.append(statGrid(`
      ${metric('Radius of gyration', fixed(rg.mean, 2), 'nm')}
      ${metric('Largest cluster', fixed(aggregation.largest_mean, 1), 'molecules')}
      ${metric('Free detergents', fixed(aggregation.free_mean, 1), 'molecules')}
      ${metric('Clusters', fixed(aggregation.cluster_count_mean, 1))}
      ${metric('Asphericity', fixed(asphericity.mean, 3), 'nm²')}
      ${metric('Relative shape anisotropy', fixed(anisotropy.mean, 3))}
    `));
    sub.append(meta('Subject:', body.micelle?.subject || shape.subject || 'the run’s detergent micelle'));
    return sub;
  }

  function micellePlaceholder() {
    const sub = document.createElement('div');
    sub.className = 'pds-sub pdc-micelle-stats';
    sub.append(subHead('Micelle', [['pdc-structure', 'kind']]));
    sub.insertAdjacentHTML('beforeend', '<div class="pds-empty"><b>Not computed yet.</b> The structure attempt is queued when the run stops; '
      + 'the micelle shape and aggregation numbers appear when it publishes.</div>');
    return sub;
  }

  function rdfTable(body) {
    const sub = document.createElement('div');
    sub.className = 'pds-sub';
    const curves = Array.isArray(body.rdf) ? body.rdf : [];
    const byPair = new Map(curves.map(curve => [`${curve.first}/${curve.second}`, curve]));
    const noProtein = body.protein_present === false;
    const receptorCom = curves.some(curve => curve.reference === 'com');
    const rdfSampling = body.sampling?.rdf;
    const rdfGroups = body.rdf_groups || {};
    const groups = rdfGroups.head
      ? ` Head = ${rdfGroups.head.definition}; tail = ${rdfGroups.tail?.definition || 'the recorded tail beads'}.`
      : '';
    const window = rdfSampling
      ? ` Sampled from the ${rdfSampling.basis}`
        + (rdfSampling.basis === 'last 100 ns' ? '' : ` (${fixed(rdfSampling.window_ns, 0)} ns)`)
        + ` (${cell(thousands(rdfSampling.frames_sampled))} frames, stride ${cell(rdfSampling.stride)}).`
      : '';
    const hint = (receptorCom
      ? 'How crowded the detergent is at a distance from the receptor. g(r) = 1 is the '
        + 'bulk average. The two rows use the receptor\'s centre of mass as one reference point and report '
        + 'the strongest shell. A row this record does not carry '
        + 'says “not measured”.'
      : 'How crowded the other beads are at a distance from the protein. g(r) = 1 is the bulk '
        + 'average. This record predates the receptor-centre rows; its protein rows use every protein bead. A row '
        + 'this record does not carry says “not measured”.') + groups + window;
    sub.append(subHead('Radial distribution', [['gmx rdf', 'kind'], ['data only', 'gmx']],
      infoTip('the radial distribution', hint)));
    // The pairs this record carries stay rows: an older attempt still reports its head–head and tail–tail curves,
    // and its published figure still draws them.
    const columns = [...RDF_PAIRS,
                     ...curves.map(curve => [curve.first, curve.second])
                            .filter(pair => !RDF_PAIRS.some(own => own[0] === pair[0] && own[1] === pair[1]))];
    const rows = columns.map(pair => {
      const curve = byPair.get(pair.join('/'));
      const first = pair[0] === 'protein' && noProtein;
      return [[pairLabel(pair, curve), false],
              [curve ? fixed(curve.first_peak_nm, 2) : (first ? 'not defined' : 'not measured'), true],
              [curve ? fixed(curve.first_peak_g, 2) : '—', true]];
    });
    sub.append(table([['Pair', false], ['Peak (nm)', true], ['g at peak', true]], rows));
    return sub;
  }

  function contactsTable(body) {
    const sub = document.createElement('div');
    sub.className = 'pds-sub';
    const contacts = body.contacts || {};
    const groups = Array.isArray(contacts.groups) ? contacts.groups : [];
    const byGroup = new Map(groups.map(group => [`${group.first}/${group.second}`, group]));
    const noProtein = body.protein_present === false;
    sub.append(subHead('Contacts', [['contacts · molecules or bead pairs', 'kind'],
      ['not hydrogen bonds', 'gmx']],
      infoTip('the contacts table', 'The two protein rows count detergents: a molecule is in contact when its '
        + 'head-group centre of mass (head row) or its edge-most tail bead (tail row) is within the cutoff of a '
        + 'protein bead, so a group with more beads is not reported as busier. The water rows count bead pairs, and '
        + 'a W bead stands for several waters. These are contacts, not bonds and not hydrogen bonds.')));
    const rows = CONTACT_GROUPS.map(pair => {
      const group = byGroup.get(pair.join('/'));
      const protein = pair[0] === 'protein';
      // A group the run cannot measure keeps its row with a null mean -- never a zero -- so the state is read
      // from the number, not from the row's presence.
      const measured = Boolean(group) && number(group.mean) !== null;
      // A record this old states no unit; every group it carried was a bead-pair count.
      const unit = group?.unit || 'beads';
      return [[pairLabel(pair), false],
              [measured ? fixed(group.cutoff_nm, 2) : '—', true],
              [measured ? `${fixed(group.mean, 0)} ± ${fixed(group.sem, 1)} ${cell(unit)}`
                : (protein && noProtein ? 'not defined' : 'not measured'), true]];
    });
    if (!groups.length && contacts && number(contacts.mean) !== null) {
      // The v1 record keeps one pooled protein–detergent count; it is shown as what it is, not as a group.
      rows.push([['protein – all detergent (pooled)', false],
                 [fixed(contacts.cutoff_nm, 2), true],
                 [`${fixed(contacts.mean, 0)} ± ${fixed(contacts.sem, 1)} beads`, true]]);
    }
    sub.append(table([['Group', false], ['Cutoff (nm)', true], ['Mean ± SEM', true]], rows));
    return sub;
  }

  function overviewButton(job) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'secondary';
    button.textContent = 'Compute overview';
    button.disabled = busy || attempts.some(task => task.kind === OVERVIEW && UNSETTLED.includes(task.status));
    button.onclick = () => queue(OVERVIEW, {});
    return button;
  }

  function overviewReason() {
    return overview?.error || (overview?.failed
      ? `The latest overview attempt ${overview.failed.status}: ${overview.failed.error || 'no reason recorded'}.`
      : null);
  }

  function overviewStats(job) {
    const sub = document.createElement('div');
    sub.className = 'pds-sub pdc-overview-stats';
    sub.append(subHead('Protein shape and energy', [['trajectory-overview', 'kind'], ['read, not recomputed', 'gmx']]));
    if (!overview || overview.missing) {
      sub.insertAdjacentHTML('beforeend', `<p class="pds-hint">Read from the run’s own <b>trajectory-overview</b>
        record; this tab does not run a second pass for these numbers.</p>
        <div class="pds-empty"><b>Not computed.</b> ${cell(overviewReason() || 'This run has no trajectory overview yet.')}</div>`);
      if (overview?.pending) {
        sub.insertAdjacentHTML('beforeend',
          `<p class="pds-meta"><span class="pds-dot"></span> The overview attempt is ${cell(overview.pending.status)}.</p>`);
      } else if (job.status === 'completed') {
        sub.append(overviewButton(job));
      }
      return sub;
    }
    const data = overview.data || {};
    sub.insertAdjacentHTML('beforeend', `<p class="pds-hint">Read from the run’s existing trajectory-overview record
      (the core kind on the same production leg).</p>`);
    sub.append(statGrid(`
      ${metric('RMSD', fixed(data.rmsd_nm?.mean, 2), 'nm')}
      ${metric('RMSF, mean', fixed(data.rmsf_nm?.mean, 2), 'nm')}
      ${metric('Rg, protein', fixed(data.gyration_nm?.mean, 2), 'nm')}
    `));
    if (data.energy_absent) sub.append(meta('Energy absent:', data.energy_absent));
    return sub;
  }

  function interactionButton(job) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'secondary';
    button.textContent = 'Compute interaction energy';
    button.disabled = busy || attempts.some(task => task.kind === INTERACTION && UNSETTLED.includes(task.status));
    button.onclick = () => queue(INTERACTION, {});
    return button;
  }

  function interactionEnergyTable(job) {
    const sub = document.createElement('div');
    sub.className = 'pds-sub pdc-energy-table';
    // The method and its caveat live in the title's info button; the numbers stay in the table. The frame count is
    // the record's own when there is one, so the tooltip reads as the table's own method.
    const frames = number(interaction?.data?.sampling?.frames_sampled);
    const tip = 'Short-range Lennard-Jones plus reaction-field Coulomb between the receptor and the detergent, the '
      + 'receptor itself, and water — from a rerun of the sampled frames.'
      + (interaction && !interaction.missing && interaction.data
        ? ` Values in kJ/mol; mean over ${frames === null ? 'the sampled frames' : `${thousands(frames)} frames`}, `
          + 'SEM in the record. Short-range LJ and reaction-field Coulomb only; the rows are not additive to the '
          + 'total potential and exclude bonded terms.'
        : '');
    sub.append(subHead('Receptor interaction energy', [['pdc-interaction-energy', 'kind'],
                                                       ['short-range · not a free energy', 'gmx']],
      infoTip('the receptor interaction energy', tip)));
    if (!interaction || interaction.missing) {
      const reason = interaction?.error || (interaction?.failed
        ? `The latest interaction-energy attempt ${interaction.failed.status}: ${interaction.failed.error || 'no reason recorded'}.`
        : null);
      sub.insertAdjacentHTML('beforeend', `<div class="pds-empty"><b>Not computed.</b> ${cell(reason || 'This run has no receptor interaction energy yet.')}</div>`);
      if (interaction?.pending) {
        sub.insertAdjacentHTML('beforeend',
          `<p class="pds-meta"><span class="pds-dot"></span> The interaction-energy attempt is ${cell(interaction.pending.status)}.</p>`);
      } else if (job.status === 'completed') {
        sub.append(interactionButton(job));
      }
      return sub;
    }
    const data = interaction.data || {};
    const pairs = Array.isArray(data.pairs) ? data.pairs : [];
    if (!pairs.length) {
      sub.insertAdjacentHTML('beforeend', '<div class="pds-empty"><b>No pair rows.</b> The record carries no receptor interaction pair.</div>');
      return sub;
    }
    const rows = pairs.map(pair => [
      [pair.label || `${pair.first} – ${pair.second}`, false],
      [number(pair.lj_sr_mean_kj_mol) === null ? '—' : fixed(pair.lj_sr_mean_kj_mol, 1), true],
      [number(pair.coul_sr_mean_kj_mol) === null ? '—' : fixed(pair.coul_sr_mean_kj_mol, 1), true],
      [number(pair.total_mean_kj_mol) === null ? '—' : fixed(pair.total_mean_kj_mol, 1), true],
    ]);
    sub.append(table([['Pair', false], ['LJ-SR', true], ['Coul-SR', true], ['Total', true]], rows));
    if (data.energy_absent) sub.append(meta('Energy absent:', data.energy_absent));
    return sub;
  }

  function overviewFigureBlock(job) {
    if (!overview || overview.missing) return null;
    const sub = document.createElement('div');
    sub.className = 'pds-sub pdc-overview-figure';
    sub.append(subHead('Trajectory overview', [['trajectory-overview', 'kind']]));
    sub.append(imageFigure(job, overview.pngPath, 'The overview’s own figure: RMSD, radius of gyration and the '
      + 'sampled energy trace.'));
    const data = overview.data || {};
    sub.append(meta('Sample:', `${thousands(data.frames_sampled)} of ${thousands(data.frames_in_file)} frames`
      + (data.segment ? ` from ${data.segment}` : '')));
    return sub;
  }

  function methodsSection(job, body) {
    const sub = document.createElement('div');
    sub.className = 'pds-sub';
    sub.append(subHead('Method, sampling, cutoffs', []));
    const sampling = body.sampling || {};
    if (body.method) sub.append(meta('Method:', body.method));
    sub.append(meta('Sampling:', `${thousands(sampling.frames_sampled)} of ${thousands(sampling.frames_in_file)} `
      + `frames, stride ${sampling.stride ?? '—'}`
      + (number(sampling.span_ns) !== null ? `, spanning ${fixed(sampling.span_ns, 1)} ns` : '')
      + (number(sampling.frame_dt_ps) !== null ? `, frame spacing ${fixed(sampling.frame_dt_ps, 1)} ps` : '')));
    const thresholds = body.thresholds || {};
    const firstCurve = (body.rdf || [])[0] || {};
    const parts = [];
    if (number(thresholds.rdf_bin_nm) !== null) parts.push(`RDF bin ${fixed(thresholds.rdf_bin_nm, 2)} nm`);
    if (number(thresholds.rdf_rmax_nm) !== null) parts.push(`RDF maximum ${fixed(thresholds.rdf_rmax_nm, 2)} nm`);
    if (number(body.micelle?.contact_nm) !== null) parts.push(`micelle contact ${fixed(body.micelle.contact_nm, 2)} nm`);
    if (number(thresholds.contact_nm) !== null) parts.push(`contact ${fixed(thresholds.contact_nm, 2)} nm`);
    if (number(thresholds.water_cutoff_nm) !== null) parts.push(`water ${fixed(thresholds.water_cutoff_nm, 2)} nm`);
    if (!number(thresholds.rdf_bin_nm) && number(firstCurve.bin_width_nm) !== null) {
      parts.push(`radial bin ${fixed(firstCurve.bin_width_nm, 2)} nm`);
    }
    if (!number(thresholds.rdf_rmax_nm) && number(firstCurve.r_max_nm) !== null) {
      parts.push(`radial maximum ${fixed(firstCurve.r_max_nm, 2)} nm`);
    }
    if (!number(thresholds.contact_nm) && number(body.contacts?.cutoff_nm) !== null) {
      parts.push(`contact ${fixed(body.contacts.cutoff_nm, 2)} nm`);
    }
    if (parts.length) sub.append(meta('Cutoffs:', parts.join(' · ')));
    return sub;
  }

  function caveatsSection(body) {
    if (!Array.isArray(body.caveats) || !body.caveats.length) return null;
    const caveat = document.createElement('div');
    caveat.className = 'pds-caveat';
    caveat.innerHTML = '<b>What these numbers are, and are not.</b>'
      + `<ul>${body.caveats.map(text => `<li>${cell(text)}</li>`).join('')}</ul>`;
    return caveat;
  }

  function downloadsSection(job, body, paths) {
    const sub = document.createElement('div');
    sub.className = 'pds-sub';
    sub.append(subHead('Downloads', []));
    sub.insertAdjacentHTML('beforeend', '<p class="pds-hint">The data, not a picture of the data: the report JSON, a '
      + 'CSV of the tables and series, the producer PNGs, and the overview’s own JSON/PNG.</p>');
    const host = document.createElement('div');
    host.className = 'downloads';
    // `source` is recorded from the runs root (it carries the job id); the artifact route reads from the run
    // root, so the job prefix is dropped rather than looked up below itself.
    const source = String(body.source || '');
    const relative = source.startsWith(`${job.id}/`) ? source.slice(job.id.length + 1) : source;
    link(host, 'pdc-structure.json',
         relative ? downloadUrl(job, relative) : objectUrl(JSON.stringify(body, null, 2), 'application/json'),
         {download: relative ? null : 'pdc-structure.json'});
    link(host, 'pdc-analysis.csv', objectUrl(csvText(body, overview, interaction), 'text/csv'), {download: 'pdc-analysis.csv'});
    for (const [name, path] of paths) link(host, name, downloadUrl(job, path));
    if (overview?.data) {
      link(host, 'trajectory-overview.json', downloadUrl(job, overview.jsonPath));
      link(host, 'trajectory-overview.png', downloadUrl(job, overview.pngPath));
    }
    sub.append(host);
    return sub;
  }

  function noProteinNotice(sentence) {
    return notice('This run has no protein.', sentence);
  }

  function render() {
    resetObjectUrls();
    updateControls();
    renderIdentity();
    renderStatus();
    const statsHost = stats();
    const host = body();
    statsHost.replaceChildren();
    host.replaceChildren();
    if (!current) return;
    if (current.status !== 'completed') return;
    if (!record) {
      statsHost.append(micellePlaceholder(), overviewStats(current));
      // The summary names the run's own protein, so a micelle-only run says so before it has a record.
      if (micelleOnly()) {
        host.append(noProteinNotice('It is a micelle-only run; the protein–detergent interface is not defined, so '
          + 'the protein tables and the SASA and spatial figures say “not measured”.'));
      }
      host.append(emptyState('Nothing computed yet.',
        'Shape, micelle size, radial distribution and bead contacts are read from one bounded sample of this run’s '
        + 'production leg with gmx gyrate, gmx rdf and the bead-contact counts. The attempt is queued '
        + 'automatically when the run stops and publishes here when it settles.'));
      return;
    }
    const paths = figurePaths(record);
    const legacy = !(number(record.schema_version) >= 2
      || (Array.isArray(record.contacts?.groups) && record.contacts.groups.length));
    statsHost.append(micelleStats(record), overviewStats(current));
    if (record.protein_present === false) {
      host.append(noProteinNotice('The protein–detergent interface is not defined for it, so only the detergent-only '
        + 'forms are reported: the micelle’s shape and size and the water-bead contacts.'));
    }
    if (!extensionLeg(record)) {
      host.append(notice('This is the run’s fallback production leg.',
        `${record.leg?.fallback_reason ? `The run recorded: “${record.leg.fallback_reason}”. ` : ''}`
        + `The production leg is ${record.leg?.name || 'not stated'} (${record.leg?.stage_directory || 'unstated'}); `
        + 'every number below describes that leg. Its system was never rebuilt, so it is not comparable with a run '
        + 'that has an extension leg.'));
    }
    if (legacy) {
      host.append(notice('This record predates the new metrics.',
        'The protein→tail distribution, the contact groups and the water-bead contacts say not measured. Compute '
        + 'structure publishes a new record that extends it.'));
    }
    const sampling = record.sampling || {};
    const statusLine = document.createElement('div');
    statusLine.className = 'pds-status';
    statusLine.innerHTML = `<span class="pds-dot live"></span> Published ${cell(shortTime(record.published_at))} UTC
      · attempt <code>${cell(record.attempt)}</code>
      · ${cell(thousands(sampling.frames_sampled))} of ${cell(thousands(sampling.frames_in_file))} frames, stride
      ${cell(sampling.stride)}
      · <b>${cell(record.leg?.name)}</b>
      · <span class="pds-chip gmx">scientifically_validated: ${cell(record.scientifically_validated === true)}</span>`;
    host.append(statusLine);
    // The micelle's two graphs span the card; the tables and the radial/contact graphs are separate rows of three.
    const figureTabsNode = figureTabs([
      {label: 'Shape', node: figureRow(current, paths, [
        [FIGURES.shape, 'Radius of gyration and the shape numbers over the sampled frames.'],
        [FIGURES.aggregation, 'Largest cluster and free detergents per sampled frame.'],
      ])},
      {label: 'Radial distribution', node: figureRow(current, paths, [
        [FIGURES.rdf, 'The reported radial distribution curves on one axis.'],
      ])},
      {label: 'Protein contacts', node: figureRow(current, paths, [
        [FIGURES.proteinContacts, 'Protein–head and protein–tail contacts per sampled frame.'],
      ])},
      {label: 'Protein surface', node: figureRow(current, paths, [
        [FIGURES.sasa, 'Protein SASA population over the sampled frames: hydrophilic, hydrophobic and total '
          + '(CG beads; detergent beads occlude the protein).'],
        [FIGURES.spatial, 'Two representative detergents: the head-group centre of mass in each sampled frame, in '
          + 'the protein frame.'],
      ])},
    ]);
    if (figureTabsNode) host.append(figureTabsNode);
    host.append(cellRow(3, [rdfTable(record), contactsTable(record), interactionEnergyTable(current)]));
    // The water-bead figure and the trajectory overview share one two-column row.
    const waterPath = paths.get(FIGURES.waterContacts);
    const waterCell = waterPath
      ? figureCell(current, waterPath, 'Water–head and water–tail bead contacts per sampled frame.') : null;
    const overviewFigure = overviewFigureBlock(current);
    const lastCells = [];
    if (waterCell) lastCells.push(waterCell);
    if (overviewFigure) {
      const cell = document.createElement('div');
      cell.className = 'pdc-row-cell';
      cell.append(overviewFigure);
      lastCells.push(cell);
    }
    if (lastCells.length) {
      const row = document.createElement('div');
      row.className = `pdc-analysis-row pdc-overview-row columns-${lastCells.length}`;
      row.append(...lastCells);
      host.append(row);
    }
    const foot = cellRow(2, [methodsSection(current, record), downloadsSection(current, record, paths)]);
    foot.classList.add('pdc-foot');
    host.append(foot);
    const caveats = caveatsSection(record);
    if (caveats) host.append(caveats);
  }

  // -------------------------------------------------------------------------------------------------- the wire

  function wire() {
    select().addEventListener('change', () => choose(select().value || ''));
    compute().addEventListener('click', requestStructure);
    // A changed threshold is what re-enables Recompute: the button proves the request differs from the last attempt.
    for (const spec of THRESHOLDS) {
      const input = $(spec.input);
      if (input) input.addEventListener('input', () => { optionsDirty = true; updateControls(); });
    }
    for (const element of [search(), proteinFilter(), detergentFilter()]) {
      if (element) element.addEventListener('input', () => { renderPicker(); renderCount(); });
    }
    // The engine's new-run module closes `.setting-tip.is-open` document-wide too; repeating it here keeps the tab's
    // tips working on their own, and it is what blurs the button so keyboard focus releases the tooltip.
    document.addEventListener('keydown', (event) => { if (event.key === 'Escape') closeInfoTips(); });
    document.addEventListener('click', (event) => {
      if (!event.target.closest?.('.pdc-analysis .field-help')) closeInfoTips();
    });
    // Back on the tab or the page: the same read the poll would make, so a reader who left while an attempt ran sees
    // its result without waiting for the next tick. A hidden tab pauses its timer and re-arms through whenLive.
    whenLive(resume);
    document.addEventListener('dashboard:tab', (event) => {
      if (event.detail?.id === $('#pdc')?.id) resume();
    });
    wired = true;
  }

  async function start() {
    if (!wired) wire();
    await loadRuns();
    const wanted = new URLSearchParams(location.search).get('run') || '';
    if (!wanted) {
      await loadJob(null);
      return $('#pdc');
    }
    const job = runs.find(candidate => candidate.id === wanted);
    if (!job) {
      await loadJob(null);
      noticeMissing(wanted);
      return $('#pdc');
    }
    if (job.status !== 'completed') {
      reflectUrl(wanted);
      await loadJob(job);
      return $('#pdc');
    }
    await loadJob(job);
    return $('#pdc');
  }

  function noticeMissing(id) {
    title().textContent = 'Choose a run';
    body().replaceChildren(emptyState('That run is not in the list.',
      `No protein-detergent run ${id} is in this workspace’s run list. The picker offers completed runs only.`));
  }

  return {
    mount: () => {
      ready = ready || start();
      return ready;
    },
    // The engine's hook (`window.pdcSetRun`) and the Run view's door: select the run in the picker and load it.
    setRun: async (id) => {
      ready = ready || start();
      await ready;
      await choose(String(id || ''));
      return $('#pdc');
    },
  };
}
