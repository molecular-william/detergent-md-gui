// The pdc feature's Compare runs tab.
//
// One chart across several completed protein-detergent runs, drawn entirely from their **published** analysis
// records: `/api/pdc/compare` answers one entry per selected run, and every number here comes from that answer. The
// page computes no analysis, reads no trajectory and writes nothing to a run.
//
// A run is read at the same attempt its PDC analysis panel last showed: the newest published `pdc-structure` attempt.
// While a newer attempt is running both panels keep reading the previous published one, so they cannot disagree.
//
// Runs created from one seed are one **ensemble**. The rail folds a seed's completed replicas into one entry (its
// checkbox selects all of them) and can be filtered to single runs or seeded runs; the summary and every figure show
// one row/line per ensemble: the mean of its members and their sample standard deviation (SD). A run with no seed is
// an ensemble of one and shows a dash for its SD, never zero. A seed checkpoint is its own entry, not a member of the
// family it starts: it is a short unrestrained start, not another replica.
//
// The figures are static: the server renders them with matplotlib and `POST /api/pdc/compare/figure.png` answers the
// PNG. Each chart kind and the selection re-request it; Download PNG fetches the same POST again.
// Colours are one per detergent from the answer's palette book (unknown -> the neutral `other` colour); the legend is
// by ensemble, and the server owns each figure's own legend. The chart kind and the typed measured values survive a
// reload in `localStorage` under `pdc-compare`. Nothing is selected on the first paint.
import { $, $$, api, artifactText, cell, fixed, number, post } from '/static/js/shared.js';

//: The run index pages at 100 rows, so the tab keeps asking while the answer says there is more. The cap keeps one
//: tab from reading an unbounded list.
const RUN_PAGE = 100;
const MAX_RUNS = 500;
//: The compare route's own bounds (`compare.MAX_ENSEMBLES` / `compare.MAX_SELECTION_RUNS`): the page draws one item
//: per ensemble and carries every member's record, so the rail stops a tick that would exceed either. The two are
//: hardcoded like the route's numbers: the rail is drawn before any answer arrives, so it cannot read them from one.
const MAX_COMPARE_ENSEMBLES = 12;
const MAX_COMPARE_RUNS = 60;

//: A selection change debounces so ticking four runs asks the route once, not four times.
const DEBOUNCE_MS = 150;

const PREFS_KEY = 'pdc-compare';
const CHART_KINDS = ['contacts', 'rdf', 'energy', 'shape', 'distributions', 'motion', 'convergence', 'mobility'];
const COLOUR_FALLBACK = '#8a94a6';
//: The record a pinned comparison publishes; `readPinned` finds it under the attempt's own output directory.
const RECORD_NAME = 'pdc-comparison.json';
const KIND_LABELS = {contacts: 'Contacts', rdf: 'Radial distribution', energy: 'Energy and measured values',
                     shape: 'Shape and surface', distributions: 'Distributions',
                     motion: 'Protein motion', convergence: 'Convergence',
                     mobility: 'Detergent mobility'};

//: The four contact groups the CSV states, in the tuple order the export uses. `panel` is the unit group the row
//: belongs to, which is also the one-word unit the export carries.
const CONTACT_ROWS = [
  ['protein', 'head', 'molecules'],
  ['protein', 'tail', 'molecules'],
  ['water', 'head', 'bead pairs'],
  ['water', 'tail', 'bead pairs'],
];

function csvCell(value) {
  const text = String(value ?? '');
  return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

export function createPdcCompare() {
  let wired = false;
  let ready = null;
  let runs = [];
  let selected = new Set();
  let answer = null;
  let errorNote = '';
  let fetchToken = 0;
  let timer = null;
  //: The figure is a static PNG from a POST. `figureUrl` is the current blob, `figureBusy` the request in flight (the
  //: page stays usable and the previous figure stays on screen), `figureError` the sentence the note shows on failure.
  let figureUrl = null;
  let figureBusy = false;
  let figureError = '';
  let figureToken = 0;
  //: The pinned comparisons of the host run (the first selected run). A pin is an ordinary analysis attempt; the tab
  //: lists them and Restore re-applies a record's inputs. `pinnedHost` is what makes the list follow the host.
  let pinned = [];
  let pinnedHost;
  let pinnedBusy = false;
  let pinBusy = false;
  let pinStatus = '';
  const pinnedRecords = new Map();

  //: The prefs live under the bare `pdc-compare` key (not the shared helper's `ddm.` prefix): the view state is this
  //: tab's alone, and the same key is what a reload and the tab's browser test read.
  function loadPrefs() {
    try { return JSON.parse(localStorage.getItem(PREFS_KEY)) || {}; } catch { return {}; }
  }
  const stored = loadPrefs();
  let chartKind = CHART_KINDS.includes(stored?.chart) ? stored.chart : 'contacts';
  //: A stored or restored Convergence view the selection cannot draw falls back to Protein motion, and the note says so
  //: once rather than leaving a disabled tab selected.
  let convergenceFallback = false;
  //: The same, for a stored or restored Detergent mobility view the selection cannot draw.
  let mobilityFallback = false;
  //: The measured value the reader typed per **ensemble** for the energy figure. It belongs to the comparison, never
  //: to a run, and it is only ever sent to the figure route.
  let measured = stored?.measured && typeof stored.measured === 'object' ? { ...stored.measured } : {};

  function savePrefs() {
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify({chart: chartKind, measured}));
    } catch {}
  }

  const entries = () => (Array.isArray(answer?.runs) ? answer.runs : []);
  const entryFor = (id) => entries().find(entry => entry && entry.run === id) || null;
  const jobFor = (id) => runs.find(job => job.id === id) || null;
  const contactOf = (entry, first, second) => {
    const groups = Array.isArray(entry?.contacts?.groups) ? entry.contacts.groups : [];
    return groups.find(candidate => candidate && candidate.first === first && candidate.second === second) || null;
  };
  const flagged = (entry) => entry?.comparability?.ok === false;
  const reasonsOf = (entry) => (Array.isArray(entry?.comparability?.reasons) ? entry.comparability.reasons : []);

  // ------------------------------------------------------------------------------------------------------------------
  // Ensembles and their numbers

  //: The answer's ensembles when the route states them; otherwise one ensemble per seed (or per run), so a page opening
  //: against an older route still draws rather than breaking.
  function groupsOf() {
    if (Array.isArray(answer?.groups) && answer.groups.length) return answer.groups;
    const groups = new Map();
    for (const entry of entries()) {
      if (!entry?.run) continue;
      const seed = entry.seed_run_id || null;
      const key = String(entry.family_key || (seed ? `seed:${seed}` : `run:${entry.run}`));
      if (!groups.has(key)) {
        groups.set(key, {key, seed_run_id: seed, detergent: entry.detergent,
          label: seed ? `${entry.detergent || '—'} · seed ${seed}` : (entry.label || entry.run),
          member_ids: [], n: 0});
      }
      groups.get(key).member_ids.push(entry.run);
    }
    for (const ensemble of groups.values()) ensemble.n = ensemble.member_ids.length;
    return [...groups.values()];
  }

  function groupOf(entry) {
    const hit = groupsOf().find(ensemble => (ensemble.member_ids || []).includes(entry?.run));
    if (hit) return hit;
    const seed = entry?.seed_run_id || null;
    return {key: entry?.family_key || (seed ? `seed:${seed}` : `run:${entry?.run}`), seed_run_id: seed,
            detergent: entry?.detergent, label: entry?.label || entry?.run,
            member_ids: entry?.run ? [entry.run] : [], n: entry?.run ? 1 : 0};
  }

  function groupLabel(ensemble) {
    if (ensemble?.label) return String(ensemble.label);
    const detergent = ensemble?.detergent || '—';
    if (ensemble?.seed_run_id) return `${detergent} · seed ${ensemble.seed_run_id}`;
    const member = entryFor((ensemble?.member_ids || [])[0]);
    return member?.label || member?.run || String(ensemble?.key || '—');
  }

  const memberEntries = (ensemble) => (Array.isArray(ensemble?.member_ids) ? ensemble.member_ids : [])
    .map(entryFor).filter(Boolean);

  //: The ensemble's colour comes from the detergent book alone. An unknown detergent (or no detergent) is the book's
  //: neutral `other`, never a colour invented per run.
  function colourOf(detergent) {
    const book = answer?.palettes?.detergent;
    if (!book || typeof book !== 'object') return COLOUR_FALLBACK;
    return book[detergent] ?? book.other ?? COLOUR_FALLBACK;
  }

  //: Mean and sample SD across the values actually present. `sd` is null for one value so the page prints a dash, never
  //: a zero; `n` is the number that contributed, which a missing record lowers.
  function statsOf(values) {
    const clean = values.map(number).filter(value => value !== null);
    if (!clean.length) return null;
    const mean = clean.reduce((sum, value) => sum + value, 0) / clean.length;
    const sd = clean.length > 1
      ? Math.sqrt(clean.reduce((sum, value) => sum + (value - mean) ** 2, 0) / (clean.length - 1))
      : null;
    return {mean, sd, n: clean.length};
  }

  function statOf(ensemble, pick) {
    return statsOf(memberEntries(ensemble).map(pick));
  }

  function statText(stat, digits) {
    if (!stat) return '—';
    return `${fixed(stat.mean, digits)} ± ${stat.sd === null ? '—' : fixed(stat.sd, digits)}`;
  }

  // ---- the radial distributions ----------------------------------------------------------------------------------

  //: Whether a record publishes any radial distribution at all: the RDF figure draws the head and tail curves of
  //: every ensemble, so the page only needs to know that one exists before asking for the figure.
  const hasRdf = (entry) => (Array.isArray(entry?.rdf) ? entry.rdf : [])
    .some(curve => curve && curve.first != null && curve.second != null);

  function rdfCurve(entry, key) {
    const [first, second] = key.split('|');
    const curves = Array.isArray(entry?.rdf) ? entry.rdf : [];
    return curves.find(curve => curve && String(curve.first) === first
      && String(curve.second) === second) || null;
  }

  //: A curve's strongest-shell peak position, in nm: the record's own `first_peak_nm` when it states one, else the
  //: highest positive g. A curve with no positive density has no peak, and gives no value.
  function rdfPeak(entry, key) {
    const curve = rdfCurve(entry, key);
    if (!curve) return null;
    const stated = number(curve.first_peak_nm);
    if (stated !== null) return stated;
    const radii = Array.isArray(curve.r_nm) ? curve.r_nm : [];
    const values = Array.isArray(curve.g) ? curve.g : [];
    let best = null;
    let bestG = 0;
    for (let index = 0; index < Math.min(radii.length, values.length); index += 1) {
      const r = number(radii[index]);
      const g = number(values[index]);
      if (r === null || g === null || g <= bestG) continue;
      best = r;
      bestG = g;
    }
    return best;
  }

  //: The single comparable width: how much farther from the receptor the tail's density peaks than the head's, in nm.
  //: The raw horizontal distance between the two strongest-shell peaks, tail minus head. A member missing either peak
  //: gives no value and is skipped, never drawn as zero.
  function rdfPeakGap(entry) {
    const head = rdfPeak(entry, 'protein|head');
    const tail = rdfPeak(entry, 'protein|tail');
    if (head === null || tail === null) return null;
    return tail - head;
  }

  function rdfPeaks(ensembles) {
    const rows = [];
    const skipped = [];
    for (const ensemble of ensembles) {
      const stat = statsOf(memberEntries(ensemble).map(rdfPeakGap));
      if (!stat) { skipped.push(ensemble); continue; }
      rows.push({ensemble, stat});
    }
    return {rows, skipped};
  }

  // ---- protein motion and convergence ----------------------------------------------------------------------------

  //: Whether a run publishes a protein-motion record the figures can draw: the trimmed block states a protein and at
  //: least one principal component. A micelle-only record, or one with too few frames to define a component, does not
  //: open the tab and is never drawn as zero.
  const hasDynamics = (entry) => Boolean(entry?.dynamics) && typeof entry.dynamics === 'object'
    && entry.dynamics.protein_present === true
    && Array.isArray(entry.dynamics.pca?.fraction) && entry.dynamics.pca.fraction.length > 0;

  const motionMembers = (ensemble) => memberEntries(ensemble).filter(hasDynamics);

  //: The seeded families the Convergence tab can draw: two or more selected members, at least two of them with a
  //: published protein-motion record. The route refuses any smaller family, so the page never asks for one.
  function convergenceFamilies() {
    return groupsOf().filter(ensemble => Boolean(ensemble.seed_run_id)
      && (ensemble.member_ids || []).length >= 2 && motionMembers(ensemble).length >= 2);
  }

  const gateOpen = () => convergenceFamilies().length > 0;

  //: The sentence the disabled tab's title and the route both use, so the reader and the record say the same thing.
  const GATE_TITLE = 'Convergence needs a seeded family with two or more published protein-motion records';

  //: Whether a run publishes the mobility block the figure draws: the trimmed record states its two drawn molecules.
  const hasMobility = (entry) => Boolean(entry?.dynamics) && typeof entry.dynamics === 'object'
    && entry.dynamics.protein_present === true
    && Array.isArray(entry.dynamics.mobility?.molecules) && entry.dynamics.mobility.molecules.length >= 2;

  const mobilityMembers = (ensemble) => memberEntries(ensemble).filter(hasMobility);

  //: The seeded families Detergent mobility can draw: two or more selected members, at least two with the block.
  function mobilityFamilies() {
    return groupsOf().filter(ensemble => Boolean(ensemble.seed_run_id)
      && (ensemble.member_ids || []).length >= 2 && mobilityMembers(ensemble).length >= 2);
  }

  const mobilityGateOpen = () => mobilityFamilies().length > 0;

  //: The sentence the disabled tab's title and the route both use.
  const MOBILITY_GATE_TITLE = 'Detergent mobility needs a seeded family with two or more published protein-dynamics '
    + 'records that include detergent mobility';

  // ------------------------------------------------------------------------------------------------------------------
  // Rendering

  //: The rail's entries: an ordinary run or seed checkpoint is one; every completed replica of one seed is one
  //: family entry whose checkbox selects all its members. The server groups by the same `seed_run_id`, so the rail
  //: and the summary cannot disagree about which runs form an ensemble.
  function railEntries() {
    const entries = [];
    const families = new Map();
    for (const job of runs) {
      const seed = job.seed_run_id || job.settings?.seed_run_id || null;
      const role = job.protocol_role || job.settings?.protocol_role;
      if (!seed) {
        entries.push({key: `run:${job.id}`, kind: role === 'seed' ? 'seeded' : 'single',
                      seed_run_id: null, jobs: [job]});
        continue;
      }
      let family = families.get(seed);
      if (!family) {
        family = {key: `seed:${seed}`, kind: 'seeded', seed_run_id: seed, jobs: [], seedLabel: seed};
        families.set(seed, family);
        entries.push(family);
      }
      family.jobs.push(job);
    }
    for (const family of families.values()) {
      const seedJob = runs.find(job => job.id === family.seed_run_id);
      family.seedLabel = seedJob?.label || family.seed_run_id;
      family.label = `${family.jobs[0]?.detergent ? `${family.jobs[0].detergent} · ` : ''}seed ${family.seedLabel}`;
    }
    return entries;
  }

  const entryLabel = (entry) => entry.seed_run_id
    ? entry.label : (entry.jobs[0]?.label || entry.jobs[0]?.id || '—');

  //: The ensemble keys the current selection names, from the rail's own grouping rather than the last answer (which
  //: is stale until the next fetch answers). A seed family is one key; a run without a seed is its own.
  function selectedEnsembles() {
    const keys = new Set();
    for (const id of selected) {
      const job = jobFor(id);
      const seed = job?.seed_run_id || job?.settings?.seed_run_id || null;
      keys.add(seed ? `seed:${seed}` : `run:${id}`);
    }
    return keys.size;
  }

  //: Whether ticking these run ids would take the selection past either of the route's bounds. A family none of whose
  //: members is selected adds one ensemble; a partly selected one adds runs only. The constants are the route's own
  //: (`compare.MAX_ENSEMBLES` / `compare.MAX_SELECTION_RUNS`), paired here because the rail is drawn before any answer
  //: exists to read them from; `test_pdc_compare.py` pins the pairing on the route side.
  function overLimitIds(ids) {
    const adding = ids.filter(id => !selected.has(id));
    if (!adding.length) return false;
    // A family already in the selection (even partly) is already one drawn ensemble; anything else adds one -- a
    // single run with no seed included.
    const newEnsembles = ids.some(id => selected.has(id)) ? 0 : 1;
    return selected.size + adding.length > MAX_COMPARE_RUNS
      || selectedEnsembles() + newEnsembles > MAX_COMPARE_ENSEMBLES;
  }

  const overLimit = (entry) => overLimitIds(entry.jobs.map(job => job.id));

  const proteinStem = (path) => String(path || '').split('/').pop().replace(/\.pdb$/i, '');

  //: The structure attempt the run list itself records, for an entry the compare answer does not include. The answer
  //: still owns the frames and thresholds; this only keeps an unselected row from claiming it has no published record.
  function attemptFromJob(job) {
    const task = (job?.analyses || []).filter(entry => entry && entry.kind === 'pdc-structure'
      && entry.status === 'completed').at(-1);
    const directory = String(task?.directory || '').replace(/\/+$/, '');
    return directory ? directory.split('/').pop() : null;
  }

  function rail() {
    const list = $('#pdc-compare-runs');
    if (!list) return;
    if (!runs.length) {
      list.innerHTML = '<li class="pdc-compare-empty">No completed protein-detergent run could be read.</li>';
      return;
    }
    const query = ($('#pdc-compare-filter')?.value || '').trim().toLowerCase();
    const want = $('#pdc-compare-kind')?.value || 'all';
    const visible = railEntries().filter(entry => {
      if (want === 'single' && entry.kind !== 'single') return false;
      if (want === 'seeded' && !entry.seed_run_id) return false;
      if (!query) return true;
      return [entryLabel(entry), entry.seed_run_id, ...entry.jobs.flatMap(job =>
        [job.label, job.id, job.detergent, job.protein])]
        .some(value => String(value ?? '').toLowerCase().includes(query));
    });
    list.innerHTML = visible.map(rowHtml).join('')
      || '<li class="pdc-compare-empty">No run matches that search or filter.</li>';
    // A family whose replicas are only partly selected reads as neither checked nor empty.
    for (const input of list.querySelectorAll('input[data-runs]')) {
      const ids = String(input.dataset.runs || '').split(',').filter(Boolean);
      input.indeterminate = ids.some(id => selected.has(id)) && !ids.every(id => selected.has(id));
    }
  }

  function rowHtml(entry) {
    const members = entry.jobs.map(job => job.id);
    const full = members.length > 0 && members.every(id => selected.has(id));
    const checked = full ? ' checked' : '';
    const first = entryFor(members[0]);
    const job = entry.jobs[0];
    const detergent = first?.detergent || job?.detergent;
    const seeded = Boolean(entry.seed_run_id);
    let meta;
    const protein = first?.protein || proteinStem(job?.protein);
    if (seeded) {
      meta = `${cell(detergent || '—')} · ${cell(members.length)} replica${members.length === 1 ? '' : 's'}`
        + `${protein ? ` · ${cell(protein)}` : ''}<br>seed ${cell(entry.seedLabel)}`;
    } else {
      const attempt = first?.attempt ?? attemptFromJob(job);
      const second = attempt == null
        ? 'no published structure analysis'
        : `${first ? `${cell(first.frames ?? '—')} frames · ` : ''}attempt ${cell(attempt)}`;
      meta = `${cell(detergent || '—')} · N ${cell(first?.aggregation_number ?? '—')}`
        + ` · ${cell(protein || '—')}${entry.kind === 'seeded' ? ' · seed checkpoint' : ''}`
        + `<br>${second}`;
    }
    const flag = flagged(first)
      ? `<span class="pdc-compare-flag" title="${cell(reasonsOf(first).join('; '))}">not comparable</span>`
      : '';
    const blocked = !full && overLimit(entry);
    const disabled = blocked ? ' disabled' : '';
    const title = blocked
      ? ` title="A comparison holds at most ${MAX_COMPARE_ENSEMBLES} ensembles (${MAX_COMPARE_RUNS} runs)."`
      : '';
    return `<li><label class="pdc-compare-run${blocked ? ' is-disabled' : ''}"${title}>`
      + `<input type="checkbox" data-runs="${cell(members.join(','))}"${checked}${disabled}>`
      + `<span class="pdc-compare-swatch" data-swatch="${cell(members[0])}" style="background:${cell(colourOf(detergent))}"></span>`
      + `<span class="pdc-compare-run-body"><span class="pdc-compare-run-name">${cell(entryLabel(entry))}</span>`
      + (meta ? `<span class="pdc-compare-run-meta">${meta}</span>` : '')
      + flag + '</span></label></li>';
  }

  function count() {
    const host = $('#pdc-compare-count');
    if (!host) return;
    const all = entries();
    const flaggedCount = all.filter(flagged).length;
    const missing = all.filter(entry => entry.attempt == null).length;
    const ensembles = groupsOf().length;
    host.textContent = `${ensembles} ensemble${ensembles === 1 ? '' : 's'} · ${selected.size} selected · `
      + `${flaggedCount} flagged · ${missing} without a published structure analysis`;
  }

  function conditions() {
    const body = $('#pdc-compare-conditions');
    if (!body) return;
    const all = entries();
    if (!all.length) {
      body.innerHTML = '<tr><td colspan="8" class="pdc-compare-empty">No run selected.</td></tr>';
      return;
    }
    body.innerHTML = all.map(entry => {
      const leg = entry.leg && typeof entry.leg === 'object'
        ? (entry.leg.name || entry.leg.stage_directory || '—')
        : (entry.leg || '—');
      const contact = number(entry.thresholds?.contact_nm) === null
        ? '—' : `${fixed(entry.thresholds.contact_nm, 2)} nm`;
      const flag = flagged(entry)
        ? `<br><span class="pdc-compare-flag" title="${cell(reasonsOf(entry).join('; '))}">not comparable</span>`
        : '';
      return `<tr><td class="pdc-compare-mono">${cell(entry.run)}${flag}</td>`
        + `<td>${cell(entry.detergent || '—')}</td>`
        + `<td class="pdc-compare-num">${cell(entry.aggregation_number ?? '—')}</td>`
        + `<td>${cell(entry.protein || '—')}</td>`
        + `<td>${cell(leg)}</td>`
        + `<td class="pdc-compare-num">${cell(entry.frames ?? '—')}</td>`
        + `<td class="pdc-compare-num">${cell(contact)}</td>`
        + `<td class="pdc-compare-mono">${cell(entry.attempt ?? 'no published structure analysis')}</td></tr>`;
    }).join('');
  }

  //: The headline table: one row per ensemble, the mean ± SD across its members. `n` is the ensemble's size; a member
  //: that records no value for a metric leaves that cell a dash, not a zero.
  function summary() {
    const body = $('#pdc-compare-summary');
    if (!body) return;
    const ensembles = groupsOf();
    if (!ensembles.length) {
      body.innerHTML = '<tr><td colspan="12" class="pdc-compare-empty">No run selected.</td></tr>';
      return;
    }
    body.innerHTML = ensembles.map(ensemble => {
      const flaggedMembers = memberEntries(ensemble).filter(flagged);
      const flag = flaggedMembers.length
        ? `<br><span class="pdc-compare-flag" title="${cell(flaggedMembers.flatMap(reasonsOf).join('; '))}">`
          + 'not comparable</span>'
        : '';
      const rg = statOf(ensemble, entry => entry.shape?.rg?.mean);
      const aggregation = statOf(ensemble, entry => entry.aggregation_number);
      const head = statOf(ensemble, entry => contactOf(entry, 'protein', 'head')?.mean);
      const tail = statOf(ensemble, entry => contactOf(entry, 'protein', 'tail')?.mean);
      const waterHead = statOf(ensemble, entry => contactOf(entry, 'water', 'head')?.mean);
      const waterTail = statOf(ensemble, entry => contactOf(entry, 'water', 'tail')?.mean);
      const peakGap = statsOf(memberEntries(ensemble).map(rdfPeakGap));
      const water = statOf(ensemble, entry => energyPair(entry, 'protein', 'water')?.total_mean_kj_mol);
      const detergent = statOf(ensemble, entry => energyPair(entry, 'protein', 'detergent')?.total_mean_kj_mol);
      const protein = statOf(ensemble, entry => energyPair(entry, 'protein', 'protein')?.total_mean_kj_mol);
      return `<tr><td><i class="pdc-compare-legend-dot" style="background:${cell(colourOf(ensemble.detergent))}">`
        + `</i>${cell(groupLabel(ensemble))}${flag}</td>`
        + `<td class="pdc-compare-num">${cell(ensemble.n ?? memberEntries(ensemble).length)}</td>`
        + `<td class="pdc-compare-num">${cell(statText(rg, 2))}</td>`
        + `<td class="pdc-compare-num">${cell(statText(aggregation, 1))}</td>`
        + `<td class="pdc-compare-num">${cell(statText(head, 1))}</td>`
        + `<td class="pdc-compare-num">${cell(statText(tail, 1))}</td>`
        + `<td class="pdc-compare-num">${cell(statText(waterHead, 1))}</td>`
        + `<td class="pdc-compare-num">${cell(statText(waterTail, 1))}</td>`
        + `<td class="pdc-compare-num">${cell(statText(peakGap, 2))}</td>`
        + `<td class="pdc-compare-num">${cell(statText(water, 0))}</td>`
        + `<td class="pdc-compare-num">${cell(statText(detergent, 0))}</td>`
        + `<td class="pdc-compare-num">${cell(statText(protein, 0))}</td></tr>`;
    }).join('');
  }

  function energyPair(entry, first, second) {
    const pairs = Array.isArray(entry?.energy?.pairs) ? entry.energy.pairs : [];
    return pairs.find(pair => pair && pair.first === first && pair.second === second) || null;
  }

  function legend() {
    const host = $('#pdc-compare-legend');
    if (!host) return;
    host.innerHTML = groupsOf().map(ensemble =>
      `<span><i style="background:${cell(colourOf(ensemble.detergent))}"></i>${cell(groupLabel(ensemble))}</span>`)
      .join('');
  }

  //: The caption per chart kind: what is drawn, in what unit, and what the figure cannot draw. The flagged runs are
  //: appended once, in the same words on every kind.
  function flaggedSuffix() {
    const flaggedEntries = entries().filter(flagged);
    if (!flaggedEntries.length) return '';
    return ' Flagged and not ranked: ' + flaggedEntries
      .map(entry => `${entry.label || entry.run} (${reasonsOf(entry).join('; ')})`).join('; ') + '.';
  }

  function contactsNote() {
    return "Each bar is the mean across the ensemble's runs; whiskers are the sample SD across them. "
      + 'The two panels are separate because the protein rows count molecules and the water rows count bead pairs.';
  }

  function rdfNote() {
    const {skipped} = rdfPeaks(groupsOf());
    const limits = entries().filter(entry => entry.attempt != null)
      .map(entry => number(entry.thresholds?.rdf_rmax_nm)).filter(value => value !== null && value > 0);
    const common = limits.length ? Math.min(...limits) : null;
    const base = "One panel per ensemble: the receptor→head curve (solid) and the receptor→tail curve (dashed), each"
      + " the ensemble's mean with a ±1 SD band across its runs, clipped at"
      + ` the selection's common r_max${common === null ? '' : ` of ${fixed(common, 2)} nm`} — the smallest limit any`
      + ' selected record states, because a minimum-image distance beyond it is not unique. The head point is the'
      + ' terminal polar head bead the run names, or the head-group centre of mass when its model names none; the'
      + ' legend states which. The table gives the raw horizontal distance between the two curves\' strongest-shell'
      + ' peaks: the protein→tail peak r minus the protein→head peak r, in nm.';
    const names = skipped.map(groupLabel);
    return names.length ? `${base} Not in the table: ${names.join('; ')} (an ensemble needs both curves).` : base;
  }

  function energyNote() {
    return 'Three panels: the three measured pair totals as grouped bars per ensemble, the protein–detergent pair split'
      + ' into short-range Lennard-Jones and reaction-field Coulomb, and the measured value you type against the'
      + ' protein–detergent total with its least-squares fit. The terms are the recorded means and are not a'
      + ' decomposition of the total potential. The measured values belong to the comparison, never to a run.';
  }

  function shapeNote() {
    const subject = (entries().find(entry => entry.shape && entry.shape.subject) || {}).shape?.subject;
    return 'One bar per ensemble: radius of gyration, relative shape anisotropy and the protein surface area, with the'
      + ' SD across the ensemble where more than one run records a value.'
      + (subject ? ` The radius of gyration is the record's own subject: ${subject}.` : '')
      + ' A run that records no value is blank in that panel, never zero — a micelle-only run has no protein surface.';
  }

  function distributionsNote() {
    const subject = (entries().find(entry => entry.shape && entry.shape.subject) || {}).shape?.subject;
    return 'Every ensemble on one pair of axes: one point at its mean radius of gyration and relative shape anisotropy,'
      + ' with the SD across its runs as the cross-hair, so the ensembles can be read against each other.'
      + (subject ? ` The radius of gyration is the record's own subject: ${subject}.` : '')
      + ' The per-frame population needs the per-frame series, which the distributions slice asks the route for;'
      + ' nothing here invents a cloud.';
  }

  function motionNote() {
    return "Two panels, both read from each run's published protein-motion record. Left: the protein's RMSD from its own"
      + ' most-populated conformation — the shape the run visited most often — against simulation time. Right: RMSF per'
      + " protein residue over the same fitting. The line is the mean across the ensemble's runs and the band is the"
      + ' sample SD across them. A run with no published record is named below the figure, never drawn as zero.';
  }

  function convergenceNote() {
    return "Offered only for a seeded family with two or more published protein-motion records. Top: each replica's"
      + " share of the protein's motion explained by the first eight principal components, filled for one component and"
      + " hollow for the cumulative sum. Bottom: Pearson's coefficient between every pair of replicas' PC1 and PC2"
      + ' vectors, from 0 to 1, where 1.00 is the same motion. Each replica\'s vectors are rotated onto the family\'s'
      + " first replica's reference shape first, because every replica was analysed in its own frame; a component's"
      + ' sign is arbitrary, so the figure takes the absolute value. At most three families and eight replicas per'
      + ' family are drawn.';
  }

  //: The mobility caption: what the two clouds are, and that the draw is the record's, not the page's.
  function mobilityNote() {
    return 'Offered only for a seeded family with two or more published protein-dynamics records that include '
      + 'detergent mobility. Two detergents are drawn at random from each replica, and the position of their terminal '
      + 'head bead — the head bead farthest from the tail centre — is drawn through the simulation, one point per '
      + "sampled frame, on top of that replica's own most-populated protein conformation (grey). A cloud hugging the "
      + 'protein stayed bound; a cloud trailing away left. Blue is the first molecule drawn, amber the second, and the '
      + 'colours name the molecules rather than the detergent. Each replica is rotated onto its row\'s first, so the '
      + 'panels share one protein orientation; each panel is framed to its own points, so compare them with the "out '
      + 'to" numbers and the table below. At most three families and six replicas per family are drawn.';
  }

  //: Said once when the gate closed a stored or restored convergence view.
  const FALLBACK_NOTE = ' The Convergence chart needs a seeded family with two or more published protein-motion records;'
    + ' showing Protein motion instead.';
  //: Said once when the gate closed a stored or restored mobility view.
  const MOBILITY_FALLBACK_NOTE = ' Detergent mobility needs a seeded family with two or more published '
    + 'protein-dynamics records that include detergent mobility; showing Protein motion instead.';

  function note() {
    const host = $('#pdc-compare-note');
    if (!host) return;
    host.classList.toggle('is-error', Boolean(errorNote || figureError));
    if (errorNote) {
      host.textContent = errorNote;
      return;
    }
    if (figureError) {
      host.textContent = figureError;
      return;
    }
    if (!selected.size) {
      host.textContent = 'Select at least one completed run to compare.';
      return;
    }
    const texts = {
      contacts: contactsNote,
      rdf: rdfNote,
      energy: energyNote,
      shape: shapeNote,
      distributions: distributionsNote,
      motion: motionNote,
      convergence: convergenceNote,
      mobility: mobilityNote,
    };
    host.textContent = (texts[chartKind] || contactsNote)() + flaggedSuffix()
      + (convergenceFallback ? FALLBACK_NOTE : '') + (mobilityFallback ? MOBILITY_FALLBACK_NOTE : '');
  }

  // ------------------------------------------------------------------------------------------------------------------
  // The static figure: one POST, one PNG, and the download of the same POST

  //: The runs the figure can read: only those with a published structure analysis. A run without one is still in the
  //: page's tables (as a dash) but the route would 404 the whole figure for it.
  function drawableIds() {
    const withRecord = new Set(entries().filter(entry => entry.attempt != null).map(entry => entry.run));
    return [...selected].filter(id => withRecord.has(id));
  }

  function figurePayload() {
    const payload = {runs: drawableIds(), chart: chartKind};
    if (chartKind === 'energy') {
      const typed = {};
      for (const ensemble of groupsOf()) {
        const value = number(measured[String(ensemble.key)]);
        if (value !== null) typed[String(ensemble.key)] = value;
      }
      payload.measured = typed;
    }
    return payload;
  }

  async function figureBlob() {
    const response = await fetch('/api/pdc/compare/figure.png', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(figurePayload()),
    });
    if (!response.ok) {
      let message = `Request failed (${response.status})`;
      try {
        const data = await response.json();
        if (data?.error) message = data.error;
      } catch {}
      throw new Error(message);
    }
    return response.blob();
  }

  function setFigureStatus(text) {
    const host = $('#pdc-compare-figure-status');
    if (host) host.textContent = text;
  }

  function setFigureBusy(value) {
    figureBusy = value;
    const host = $('#pdc-compare-chart');
    if (host) host.setAttribute('aria-busy', String(value));
  }

  function updateDownload() {
    const button = $('#pdc-compare-png');
    if (!button) return;
    button.textContent = 'Download PNG';
    button.disabled = figureBusy || !selected.size || !drawableIds().length;
    button.title = button.disabled
      ? 'Select a run with a published structure analysis first'
      : `Download the ${KIND_LABELS[chartKind] || 'current'} figure as a PNG`;
  }

  function figureAlt() {
    return `${KIND_LABELS[chartKind] || 'Comparison'} figure for ${groupsOf().length} ensemble(s)`;
  }

  function paintFigure() {
    const host = $('#pdc-compare-chart');
    const image = host?.querySelector('.pdc-compare-image');
    if (!image) { renderChart(); return; }
    image.src = figureUrl;
    image.alt = figureAlt();
    image.hidden = false;
    const placeholder = host.querySelector('.pdc-compare-figure-placeholder');
    if (placeholder) placeholder.hidden = true;
  }

  async function requestFigure() {
    const ids = drawableIds();
    // The RDF requirement is that chart's alone. The convergence chart is never asked for when its gate is closed: the
    // route refuses it, and the page's empty state is the honest answer.
    if (!ids.length || (chartKind === 'rdf' && !entries().some(hasRdf))
        || (chartKind === 'convergence' && !gateOpen())
        || (chartKind === 'mobility' && !mobilityGateOpen())) {
      figureError = '';
      setFigureStatus('');
      updateDownload();
      return;
    }
    figureToken += 1;
    const mine = figureToken;
    setFigureBusy(true);
    setFigureStatus('Rendering the figure…');
    updateDownload();
    try {
      const blob = await figureBlob();
      if (mine !== figureToken) return;
      if (!blob || !blob.size) throw new Error('the route answered an empty image');
      if (figureUrl) URL.revokeObjectURL(figureUrl);
      figureUrl = URL.createObjectURL(blob);
      figureError = '';
      paintFigure();
      setFigureStatus('');
    } catch (error) {
      if (mine !== figureToken) return;
      figureError = `The figure could not be rendered: ${error.message}.`;
      setFigureStatus('');
    } finally {
      if (mine === figureToken) {
        setFigureBusy(false);
        updateDownload();
        note();
      }
    }
  }

  //: Downloading asks the route again, so the file is the same figure the page is showing for the current view.
  async function downloadFigure() {
    try {
      const blob = await figureBlob();
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = `pdc-compare-${chartKind}.png`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    } catch (error) {
      figureError = `The figure could not be downloaded: ${error.message}.`;
      note();
    }
  }

  // ------------------------------------------------------------------------------------------------------------------
  // The chart scaffold

  //: The peak table below the RDF figure: the raw horizontal distance between the two strongest-shell peaks, with the
  //: ensemble and the number of members that contributed.
  function peakHtml() {
    const {rows, skipped} = rdfPeaks(groupsOf());
    const title = 'Tail minus head peak · nm';
    if (!rows.length) {
      return `<div class="pdc-compare-density"><p class="pdc-compare-panel-title">${cell(title)}</p>`
        + '<p class="pdc-compare-empty">An ensemble needs both the protein→head and the protein→tail curve in at '
        + 'least one of its runs to give this number.</p></div>';
    }
    return `<div class="pdc-compare-density"><p class="pdc-compare-panel-title">${cell(title)}</p>`
      + '<div class="table-scroll"><table class="pdc-compare-density-table">'
      + '<thead><tr><th scope="col">Ensemble</th><th scope="col">Raw value</th><th scope="col">n</th></tr></thead>'
      + '<tbody>' + rows.map(row => '<tr>'
        + `<td><i class="pdc-compare-legend-dot" style="background:${cell(colourOf(row.ensemble.detergent))}"></i>`
        + `${cell(groupLabel(row.ensemble))}</td>`
        + `<td class="pdc-compare-num">${cell(statText(row.stat, 2))}</td>`
        + `<td class="pdc-compare-num">${cell(row.stat.n)}</td>`
        + '</tr>').join('') + '</tbody></table></div>'
      + `<p class="pdc-compare-density-note">The value is the protein→tail peak r minus the protein→head peak r, in nm.`
      + ` A member without both curves is skipped, and n states how many contributed.`
      + (skipped.length ? ` No number: ${skipped.map(ensemble => cell(groupLabel(ensemble))).join('; ')}.` : '')
      + '</p></div>';
  }

  //: The typed values are a table below the figure, never an editor on the canvas: the static figure cannot be edited,
  //: and each input feeds the `measured` map of the next figure POST.
  function measuredHtml() {
    const ensembles = groupsOf();
    if (!ensembles.length) return '';
    return '<div class="pdc-compare-measured"><p class="pdc-compare-panel-title">Measured value per ensemble · stored '
      + 'with the comparison, never with the run</p>'
      + ensembles.map(ensemble => `<label>${cell(groupLabel(ensemble))}`
        + `<input type="number" step="any" data-measure="${cell(ensemble.key)}"`
        + ` value="${cell(measured[String(ensemble.key)] ?? '')}"`
        + ` aria-label="Measured value for ${cell(groupLabel(ensemble))}"></label>`).join('')
      + '</div>';
  }

  //: A mean that states its spread only when a sample SD exists: one contributing member gives the value alone, never
  //: a `± —` the reader could mistake for a measured spread.
  function spreadText(stat, digits) {
    if (!stat) return '—';
    return stat.sd === null ? fixed(stat.mean, digits) : `${fixed(stat.mean, digits)} ± ${fixed(stat.sd, digits)}`;
  }

  const rmsdOf = (entry) => number(entry?.dynamics?.rmsd_nm?.mean);
  const rmsfOf = (entry) => number(entry?.dynamics?.rmsf_nm?.mean);

  //: The motion readout: one row per ensemble, the mean and sample SD of its members' own published means. n states
  //: how many members contributed, and an ensemble with none is named instead of drawn as a zero.
  function motionReadoutHtml() {
    const rows = groupsOf().map(ensemble => {
      const members = motionMembers(ensemble).filter(entry => rmsdOf(entry) !== null);
      return {ensemble, n: members.length, rmsd: statsOf(members.map(rmsdOf)),
              rmsf: statsOf(members.map(rmsfOf))};
    });
    const skipped = rows.filter(row => !row.n).map(row => row.ensemble);
    return '<div class="pdc-compare-density"><p class="pdc-compare-panel-title">Protein motion · mean and sample SD per '
      + 'ensemble</p><div class="table-scroll"><table class="pdc-compare-density-table" data-readout="motion">'
      + '<thead><tr><th scope="col">Ensemble</th><th scope="col">n</th>'
      + '<th scope="col">Mean RMSD (nm)</th><th scope="col">Mean RMSF (nm)</th></tr></thead><tbody>'
      + rows.map(row => '<tr>'
        + `<td><i class="pdc-compare-legend-dot" style="background:${cell(colourOf(row.ensemble.detergent))}"></i>`
        + `${cell(groupLabel(row.ensemble))}</td>`
        + `<td class="pdc-compare-num">${cell(row.n)}</td>`
        + `<td class="pdc-compare-num">${cell(spreadText(row.rmsd, 2))}</td>`
        + `<td class="pdc-compare-num">${cell(spreadText(row.rmsf, 2))}</td></tr>`).join('')
      + '</tbody></table></div>'
      + "<p class=\"pdc-compare-density-note\">Each ensemble's mean and sample SD are taken across its members' own "
      + 'published means; n states how many contributed. A run without a published protein-motion record is not drawn '
      + 'as zero.'
      + (skipped.length ? ` No number: ${skipped.map(ensemble => cell(groupLabel(ensemble))).join('; ')}.` : '')
      + '</p></div>';
  }

  const pcShareOf = (entry, index) => {
    const fraction = entry?.dynamics?.pca?.fraction;
    return Array.isArray(fraction) ? number(fraction[index]) : null;
  };

  //: The record keeps eight components, so the cumulative share at eight is its own cumulative array's last value.
  function cumulativeAt8(entry) {
    const cumulative = entry?.dynamics?.pca?.cumulative;
    if (!Array.isArray(cumulative) || !cumulative.length) return null;
    return number(cumulative[Math.min(7, cumulative.length - 1)]);
  }

  //: The convergence readout: one row per drawable seeded family, the mean and sample SD of its replicas' PC1 share
  //: and cumulative share at eight, `n` stating how many replicas contributed.
  function convergenceReadoutHtml() {
    const families = convergenceFamilies();
    return '<div class="pdc-compare-density"><p class="pdc-compare-panel-title">Convergence · PC variance per seeded '
      + 'family</p><div class="table-scroll"><table class="pdc-compare-density-table" data-readout="convergence">'
      + '<thead><tr><th scope="col">Ensemble</th><th scope="col">n</th><th scope="col">PC1 share</th>'
      + '<th scope="col">First 8 PCs</th></tr></thead><tbody>'
      + families.map(ensemble => {
        const members = motionMembers(ensemble);
        return '<tr>'
          + `<td><i class="pdc-compare-legend-dot" style="background:${cell(colourOf(ensemble.detergent))}"></i>`
          + `${cell(groupLabel(ensemble))}</td>`
          + `<td class="pdc-compare-num">${cell(members.length)}</td>`
          + `<td class="pdc-compare-num">${cell(spreadText(statsOf(members.map(entry => pcShareOf(entry, 0))), 2))}`
          + '</td>'
          + `<td class="pdc-compare-num">${cell(spreadText(statsOf(members.map(cumulativeAt8)), 2))}</td></tr>`;
      }).join('')
      + '</tbody></table></div>'
      + '<p class="pdc-compare-density-note">PC1 share is the fraction of the protein\'s motion the first component '
      + 'explains; First 8 PCs is the cumulative share of the first eight. Each ensemble\'s mean and sample SD are '
      + 'across its drawable replicas, and n states how many contributed.</p></div>';
  }

  //: The mobility readout: one row per replica of every drawable seeded family, the two molecules' mean and maximum
  //: distance and the share of frames in contact. The figure is the picture; this table is the numbers behind it.
  function mobilityReadoutHtml() {
    const rows = [];
    for (const ensemble of mobilityFamilies()) {
      const members = mobilityMembers(ensemble).slice().sort((left, right) =>
        (number(left.replica_index) ?? 0) - (number(right.replica_index) ?? 0)
        || String(left.run).localeCompare(String(right.run)));
      for (const entry of members) {
        rows.push({ensemble, entry, molecules: entry.dynamics.mobility.molecules});
      }
    }
    if (!rows.length) return '';
    const distance = (value) => { const number_ = number(value); return number_ === null ? '—' : fixed(number_, 2); };
    const contact = (value) => {
      const share = number(value);
      return share === null ? '—' : `${fixed(share * 100, 0)}%`;
    };
    const named = groupsOf().filter(ensemble => Boolean(ensemble.seed_run_id)
      && (ensemble.member_ids || []).length >= 2 && mobilityMembers(ensemble).length < 2)
      .map(ensemble => groupLabel(ensemble));
    return '<div class="pdc-compare-density"><p class="pdc-compare-panel-title">Detergent mobility · the two '
      + 'molecules drawn in each replica</p><div class="table-scroll"><table class="pdc-compare-density-table" '
      + 'data-readout="mobility"><thead><tr><th scope="col">Ensemble</th><th scope="col">Replica</th>'
      + '<th scope="col">First molecule</th><th scope="col">Mean d (nm)</th><th scope="col">Max d (nm)</th>'
      + '<th scope="col">Contact</th><th scope="col">Second molecule</th><th scope="col">Mean d (nm)</th>'
      + '<th scope="col">Max d (nm)</th><th scope="col">Contact</th></tr></thead><tbody>'
      + rows.map(row => {
        const [first, second] = row.molecules;
        return '<tr>'
          + '<td><i class="pdc-compare-legend-dot" '
          + `style="background:${cell(colourOf(row.ensemble.detergent))}"></i>`
          + `${cell(groupLabel(row.ensemble))}</td>`
          + `<td>${cell(row.entry.replica_index ? `r${row.entry.replica_index}` : row.entry.run)}</td>`
          + `<td>${cell(first?.name ?? '—')}</td>`
          + `<td class="pdc-compare-num">${cell(distance(first?.mean_distance_nm))}</td>`
          + `<td class="pdc-compare-num">${cell(distance(first?.max_distance_nm))}</td>`
          + `<td class="pdc-compare-num">${cell(contact(first?.contact_share))}</td>`
          + `<td>${cell(second?.name ?? '—')}</td>`
          + `<td class="pdc-compare-num">${cell(distance(second?.mean_distance_nm))}</td>`
          + `<td class="pdc-compare-num">${cell(distance(second?.max_distance_nm))}</td>`
          + `<td class="pdc-compare-num">${cell(contact(second?.contact_share))}</td></tr>`;
      }).join('')
      + '</tbody></table></div>'
      + "<p class=\"pdc-compare-density-note\">Mean and maximum distance are from the terminal bead to the nearest "
      + "protein bead of any kind; Contact is the share of sampled frames at or within the run's contact distance. "
      + 'The two molecules are drawn at random per replica, and the draw is recorded with the analysis.'
      + (named.length ? ` No panel: ${named.map(ensemble => cell(ensemble)).join('; ')}.` : '')
      + '</p></div>';
  }

  //: The strip states the persisted choice on load as well as after a click.
  function markKind() {
    $$('#pdc-compare-kinds .pdc-compare-kind').forEach(button => {
      button.setAttribute('aria-selected', String(button.dataset.chart === chartKind));
    });
  }

  //: The Convergence tab is offered only when the selection holds a seeded family with two or more published
  //: protein-motion records. The button states why it is closed, and a stored or restored convergence view falls back
  //: to Protein motion instead of asking the route for a picture it refuses.
  function applyKindGate() {
    const button = $$('#pdc-compare-kinds .pdc-compare-kind')
      .find(candidate => candidate.dataset.chart === 'convergence');
    const open = gateOpen();
    if (button) {
      button.disabled = !open;
      if (open) button.removeAttribute('title');
      else button.title = GATE_TITLE;
    }
    if (!open && selected.size && chartKind === 'convergence') {
      chartKind = 'motion';
      convergenceFallback = true;
      savePrefs();
    } else if (open) {
      // The gate reopening makes a fallback sentence stale: the tab is offered again.
      convergenceFallback = false;
    }
    const mobilityButton = $$('#pdc-compare-kinds .pdc-compare-kind')
      .find(candidate => candidate.dataset.chart === 'mobility');
    const mobilityOpen = mobilityGateOpen();
    if (mobilityButton) {
      mobilityButton.disabled = !mobilityOpen;
      if (mobilityOpen) mobilityButton.removeAttribute('title');
      else mobilityButton.title = MOBILITY_GATE_TITLE;
    }
    if (!mobilityOpen && selected.size && chartKind === 'mobility') {
      chartKind = 'motion';
      mobilityFallback = true;
      savePrefs();
    } else if (mobilityOpen) {
      mobilityFallback = false;
    }
  }

  function renderChart() {
    const host = $('#pdc-compare-chart');
    if (!host) return;
    host.setAttribute('aria-label', figureAlt());
    if (!selected.size) {
      host.innerHTML = '<p class="pds-empty">Select at least one completed run to compare.</p>';
      return;
    }
    if (!entries().length) {
      host.innerHTML = '<p class="pds-empty">The selected runs have no comparison data yet.</p>';
      return;
    }
    if (!drawableIds().length) {
      host.innerHTML = '<p class="pds-empty">No selected run has a published structure analysis, so there is nothing '
        + 'to draw yet. The PDC analysis tab computes one for a run.</p>';
      return;
    }
    if (chartKind === 'motion' && !entries().some(hasDynamics)) {
      host.innerHTML = '<p class="pds-empty">No selected run publishes a protein-motion record yet, so there is nothing '
        + 'to plot.</p>';
      return;
    }
    if (chartKind === 'convergence' && !gateOpen()) {
      host.innerHTML = '<p class="pds-empty">Convergence is offered only for a seeded family with two or more '
        + 'published protein-motion records.</p>';
      return;
    }
    if (chartKind === 'mobility' && !mobilityGateOpen()) {
      host.innerHTML = '<p class="pds-empty">Detergent mobility is offered only for a seeded family with two or more '
        + 'published protein-dynamics records that include detergent mobility.</p>';
      return;
    }
    if (chartKind === 'rdf' && !entries().some(hasRdf)) {
      host.innerHTML = '<p class="pds-empty">No selected run publishes a radial distribution, so there is nothing to '
        + 'plot.</p>';
      return;
    }
    const parts = [];
    parts.push('<figure class="pdc-compare-figure-card">'
      + `<img id="pdc-compare-image" class="pdc-compare-image" alt="${cell(figureAlt())}"`
      + `${figureUrl ? ` src="${cell(figureUrl)}"` : ' hidden'}>`
      + `<p class="pdc-compare-figure-placeholder"${figureUrl ? ' hidden' : ''}>`
      + 'The server is rendering this figure…</p></figure>');
    if (chartKind === 'rdf') parts.push(peakHtml());
    if (chartKind === 'energy') parts.push(measuredHtml());
    if (chartKind === 'motion') parts.push(motionReadoutHtml());
    if (chartKind === 'convergence') parts.push(convergenceReadoutHtml());
    if (chartKind === 'mobility') parts.push(mobilityReadoutHtml());
    host.innerHTML = parts.join('');
  }

  // ------------------------------------------------------------------------------------------------------------------
  // The CSV

  function exportCsv() {
    const all = entries();
    if (!all.length) return;
    const rows = [['run', 'seed_run_id', 'detergent', 'aggregation_number', 'attempt', 'panel', 'row', 'mean', 'sem',
                   'comparable', 'reasons']];
    for (const entry of all) {
      //: A run with no published analysis is not comparable to anything: the export says so instead of leaving an
      //: empty row with a "yes" beside it.
      const analysed = entry.attempt != null;
      const reasons = reasonsOf(entry).join('; ') || (analysed ? '' : 'no published structure analysis');
      const comparable = flagged(entry) || !analysed ? 'no' : 'yes';
      for (const [first, second, panel] of CONTACT_ROWS) {
        const data = contactOf(entry, first, second);
        rows.push([entry.run, entry.seed_run_id ?? '', entry.detergent ?? '', entry.aggregation_number ?? '',
                   entry.attempt ?? '', panel, second, data?.mean ?? '', data?.sem ?? '', comparable, reasons]);
      }
    }
    const text = rows.map(row => row.map(csvCell).join(',')).join('\n') + '\n';
    const link = document.createElement('a');
    link.href = URL.createObjectURL(new Blob([text], {type: 'text/csv'}));
    link.download = 'pdc-compare.csv';
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  }

  // ------------------------------------------------------------------------------------------------------------------
  // Data

  async function loadRuns() {
    runs = [];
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
      runs = [];
      errorNote = `The run list could not be read: ${error.message}.`;
      return;
    }
    runs = runs.filter(job => job && job.run_type === 'pdc' && job.status === 'completed');
    runs.sort((a, b) => String(b.created || '').localeCompare(String(a.created || ''))
      || String(b.id).localeCompare(String(a.id)));
    // The first paint selects nothing: the reader picks the runs, and the empty state says so. A pinned comparison's
    // Restore is the one thing that selects runs without the rail.
  }

  function scheduleFetch() {
    clearTimeout(timer);
    timer = setTimeout(fetchCompare, DEBOUNCE_MS);
  }

  async function fetchCompare({cache = 'default'} = {}) {
    const ids = [...selected];
    if (!ids.length) {
      answer = null;
      errorNote = '';
      figureError = '';
      render();
      return;
    }
    fetchToken += 1;
    const mine = fetchToken;
    const countHost = $('#pdc-compare-count');
    if (countHost) countHost.textContent = 'Loading the comparison…';
    try {
      const data = await api(`/api/pdc/compare?runs=${ids.map(encodeURIComponent).join(',')}`, {cache});
      if (mine !== fetchToken) return;
      answer = data;
      errorNote = '';
      figureError = '';
      render();
    } catch (error) {
      if (mine !== fetchToken) return;
      // The previous chart stays on the page: an unreadable answer is a state, not a reason to blank the figure.
      errorNote = `The comparison could not be read: ${error.message}. The previous chart is still shown.`;
      note();
      count();
    }
  }

  function render() {
    rail();
    count();
    conditions();
    summary();
    legend();
    applyKindGate();
    markKind();
    renderChart();
    note();
    updateDownload();
    updateClear();
    requestFigure();
    updatePin();
    if (hostId() !== pinnedHost) loadPinned();
  }

  // ------------------------------------------------------------------------------------------------------------------
  // Pinned comparisons: one ordinary analysis attempt on the host run, recording the inputs and the numbers behind the
  // figure. The page keeps drawing; the record keeps what makes the picture reproducible.

  function hostId() {
    const first = entries().find(entry => entry && selected.has(entry.run));
    return first ? first.run : ([...selected][0] || null);
  }

  function updateClear() {
    const button = $('#pdc-compare-clear');
    if (button) button.disabled = !selected.size;
  }

  function updatePin() {
    const button = $('#pdc-compare-pin');
    if (!button) return;
    const missing = entries().filter(entry => selected.has(entry.run) && entry.attempt == null).length;
    button.disabled = !selected.size || pinBusy || missing > 0;
    button.title = !selected.size ? 'Select at least one run to pin a comparison'
      : missing > 0 ? 'A run without a published structure analysis cannot be pinned'
        : 'Pin the selected runs, their attempts and this view as a recorded comparison';
  }

  //: The pinned record still keeps a measured value per run (the analysis it queues reads them that way), while the
  //: page types one per ensemble: every member of an ensemble is pinned with its ensemble's value.
  function pinPayload() {
    const pinnedRuns = entries().filter(entry => selected.has(entry.run) && entry.attempt != null);
    const annotations = {};
    for (const entry of pinnedRuns) {
      const value = number(measured[String(groupOf(entry).key)]);
      if (value !== null) annotations[entry.run] = value;
    }
    return {
      runs: pinnedRuns.map(entry => ({run: entry.run, attempt: entry.attempt,
        ...(entry.energy && entry.energy.attempt ? {energy_attempt: entry.energy.attempt} : {}),
        ...(entry.dynamics && entry.dynamics.attempt ? {dynamics_attempt: entry.dynamics.attempt} : {})})),
      // The figure colour is the detergent book's now, so no per-run override travels.
      colours: {},
      annotations,
      palette: 'detergent',
      chart: chartKind,
    };
  }

  function pinnedStatus() {
    const host = $('#pdc-compare-pin-status');
    if (host) host.textContent = pinStatus;
  }

  async function pin() {
    if (pinBusy) return;
    const host = hostId();
    if (!host) return;
    pinBusy = true;
    pinStatus = 'Queuing the pinned comparison…';
    updatePin();
    pinnedStatus();
    try {
      const task = await post(`/api/jobs/${encodeURIComponent(host)}/pdc-comparison`, pinPayload());
      pinStatus = task && task.directory ? `Pinned as ${task.directory}.` : 'The comparison is queued.';
      pinnedRecords.clear();
      pinnedHost = undefined;
      await loadPinned();
    } catch (error) {
      pinStatus = `The comparison could not be pinned: ${error.message}`;
    } finally {
      pinBusy = false;
      updatePin();
      pinnedStatus();
    }
  }

  async function loadPinned() {
    if (pinnedBusy) return;
    pinnedBusy = true;
    pinnedHost = hostId();
    try {
      if (!pinnedHost) { pinned = []; renderPinned(); return; }
      let tasks = [];
      try {
        tasks = await api(`/api/jobs/${encodeURIComponent(pinnedHost)}/analyses?view=summary`);
      } catch { tasks = []; }
      pinned = (Array.isArray(tasks) ? tasks : []).filter(task => task && task.kind === 'pdc-comparison');
      renderPinned();
    } finally {
      pinnedBusy = false;
    }
  }

  function attemptOf(task) {
    return String(task?.directory || '').split('/').filter(Boolean).pop() || '—';
  }

  function renderPinned() {
    const host = $('#pdc-compare-pinned');
    if (!host) return;
    pinnedStatus();
    if (!pinnedHost) {
      host.innerHTML = '<li class="pdc-compare-empty">Select a run to see its pinned comparisons.</li>';
      return;
    }
    const done = pinned.filter(task => task.status === 'completed');
    if (!done.length) {
      host.innerHTML = `<li class="pdc-compare-empty">No comparison is pinned on ${cell(pinnedHost)} yet. Pin this `
        + 'one to record its runs, attempts, chart and numbers.</li>';
      return;
    }
    // The summary already carries the validated payload, so the row's facts need no second read; Restore reads the
    // record itself, so an older attempt is as readable as the newest published one.
    host.innerHTML = done.slice().reverse().map(task => {
      const inputs = task.payload && typeof task.payload === 'object' ? task.payload : {};
      const count = Array.isArray(inputs.runs) ? inputs.runs.length : '—';
      return `<li><span class="pdc-compare-pinned-id">${cell(attemptOf(task))}</span>`
        + `<span class="pdc-compare-pinned-meta">${cell(count)} runs · ${cell(inputs.chart || '—')}</span>`
        + `<button type="button" class="secondary pdc-compare-restore" data-directory="${cell(task.directory)}">`
        + 'Restore</button></li>';
    }).join('');
  }

  async function readPinned(host, directory) {
    const key = `${host}|${directory}`;
    if (pinnedRecords.has(key)) return pinnedRecords.get(key);
    try {
      const result = JSON.parse(await artifactText(host, `${directory}/result.json`, {strict: true}));
      const output = [directory, String(result.output_directory || '').replace(/^\.\/?$/, '')]
        .filter(Boolean).join('/');
      pinnedRecords.set(key, JSON.parse(await artifactText(host, `${output}/${RECORD_NAME}`, {strict: true})));
    } catch {
      pinnedRecords.set(key, null);
    }
    return pinnedRecords.get(key);
  }

  async function restore(directory) {
    const host = hostId();
    if (!host) return;
    const record = await readPinned(host, directory);
    if (!record || !record.inputs) {
      pinStatus = 'That pinned comparison could not be read.';
      pinnedStatus();
      return;
    }
    const inputs = record.inputs;
    const wanted = Array.isArray(inputs.runs) ? inputs.runs : [];
    const available = wanted.filter(row => runs.some(job => job.id === row.run));
    if (!available.length) {
      pinStatus = "None of that comparison's runs is in this workspace.";
      pinnedStatus();
      return;
    }
    selected = new Set(available.map(row => row.run));
    if (CHART_KINDS.includes(inputs.chart)) chartKind = inputs.chart;
    // The restored view is a fresh choice, not the earlier fallback's; a gate that still refuses it says so again.
    convergenceFallback = false;
    mobilityFallback = false;
    // The pinned record keeps a value per run; the page types one per ensemble, so a member's value restores its
    // ensemble's field once the answer has named the ensembles.
    measured = {};
    savePrefs();
    markKind();
    rail();
    count();
    await fetchCompare({cache: 'no-store'});
    for (const entry of entries()) {
      const value = number(inputs.annotations?.[entry.run]);
      if (value === null) continue;
      const key = String(groupOf(entry).key);
      if (measured[key] === undefined) measured[key] = value;
    }
    savePrefs();
    render();
    const moved = entries().filter(entry => {
      const pinnedRow = wanted.find(row => row.run === entry.run);
      return pinnedRow && entry.attempt !== pinnedRow.attempt;
    });
    const notes = [];
    if (available.length !== wanted.length) {
      notes.push(`${wanted.length - available.length} pinned run(s) are not in this workspace`);
    }
    if (moved.length) {
      notes.push(`the page now draws the newest published attempt for ${moved.map(entry => entry.run).join(', ')}`
        + "; the record keeps the pinned attempt's numbers");
    }
    pinStatus = notes.length ? `Restored: ${notes.join('; ')}.` : 'Restored that pinned comparison.';
    pinnedStatus();
  }

  // ------------------------------------------------------------------------------------------------------------------
  // Wiring

  function wire() {
    if (wired) return;
    wired = true;
    $$('#pdc-compare-kinds .pdc-compare-kind').forEach(button => {
      button.addEventListener('click', () => {
        if (!CHART_KINDS.includes(button.dataset.chart)) return;
        chartKind = button.dataset.chart;
        // A deliberate choice replaces whatever an earlier fallback said in the note.
        convergenceFallback = false;
        mobilityFallback = false;
        // A click cannot reach the disabled Convergence tab, but the guard keeps a stored or restored view honest.
        applyKindGate();
        savePrefs();
        markKind();
        renderChart();
        updateDownload();
        requestFigure();
        note();
      });
    });
    //: The chart's own controls are the RDF pair and the typed measured values. Both are view state, and both
    //: re-request the static figure instead of drawing anything in the page.
    $('#pdc-compare-chart')?.addEventListener('change', event => {
      const input = event.target.closest('input[data-measure]');
      if (!input) return;
      const value = input.value.trim() === '' ? null : number(input.value);
      if (value === null) delete measured[input.dataset.measure];
      else measured[input.dataset.measure] = value;
      savePrefs();
      requestFigure();
      note();
    });
    $('#pdc-compare-png')?.addEventListener('click', downloadFigure);
    $('#pdc-compare-clear')?.addEventListener('click', () => {
      selected.clear();
      rail();
      count();
      updateClear();
      fetchCompare();
    });
    $('#pdc-compare-pin')?.addEventListener('click', pin);
    $('#pdc-compare-pinned')?.addEventListener('click', event => {
      const button = event.target.closest('button[data-directory]');
      if (button) restore(String(button.dataset.directory || ''));
    });
    $('#pdc-compare-filter')?.addEventListener('input', rail);
    $('#pdc-compare-kind')?.addEventListener('change', rail);
    $('#pdc-compare-refresh')?.addEventListener('click', () => {
      errorNote = '';
      fetchCompare({cache: 'no-store'});
    });
    $('#pdc-compare-csv')?.addEventListener('click', exportCsv);
    $('#pdc-compare-runs')?.addEventListener('change', event => {
      const input = event.target.closest('input[data-runs]');
      if (!input) return;
      const ids = String(input.dataset.runs || '').split(',').filter(Boolean);
      if (input.checked && overLimitIds(ids)) {
        // The rail disables such a row, so this is the guard behind it: a tick is never sent as a selection the route
        // would refuse, and the note says which bound stopped it rather than replacing the chart with an error.
        input.checked = false;
        errorNote = `A comparison holds at most ${MAX_COMPARE_ENSEMBLES} ensembles and ${MAX_COMPARE_RUNS} runs; `
          + 'deselect something before adding this.';
        rail();
        count();
        note();
        return;
      }
      errorNote = '';
      if (input.checked) ids.forEach(id => selected.add(id));
      else ids.forEach(id => selected.delete(id));
      // Which rows are addable depends on what is selected, so the rail is redrawn with the new bounds state.
      rail();
      count();
      updateClear();
      note();
      scheduleFetch();
    });
  }

  async function start() {
    wire();
    await loadRuns();
    render();
    if (selected.size) await fetchCompare();
    return $('#compare');
  }

  return {
    //: Idempotent: the engine calls `mount` every time the tab opens, and the first call owns the one load.
    mount: () => {
      ready = ready || start();
      return ready;
    },
  };
}
