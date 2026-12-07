// The pdc feature's Compare runs tab.
//
// One chart across several completed protein-detergent runs, drawn entirely from their **published** analysis
// records: `/api/pdc/compare` answers one entry per selected run, and every number here comes from that answer. The
// page computes no analysis, reads no trajectory and writes nothing to a run.
//
// A run is read at the same attempt its PDC analysis panel last showed: the newest published `pdc-structure` attempt.
// While a newer attempt is running both panels keep reading the previous published one, so they cannot disagree.
//
// Runs created from one seed are one **ensemble**. The rail still lists runs, so the reader selects members, but the
// summary and every figure show one row/line per ensemble: the mean of its members and their sample standard
// deviation (SD). A run with no seed is an ensemble of one and shows a dash for its SD, never zero.
//
// The figures are static: the server renders them with matplotlib and `POST /api/pdc/compare/figure.png` answers the
// PNG. Each chart kind, the RDF pair and the selection re-request it; Download PNG fetches the same POST again.
// Colours are one per detergent from the answer's palette book (unknown -> the neutral `other` colour); the legend is
// by ensemble, and the server owns each figure's own legend. The chart kind, the RDF pair and the typed measured
// values survive a reload in `localStorage` under `pdc-compare`.
import { $, $$, api, artifactText, cell, fixed, number, post } from '/static/js/shared.js';

//: The run index pages at 100 rows, so the tab keeps asking while the answer says there is more. The cap keeps one
//: tab from reading an unbounded list.
const RUN_PAGE = 100;
const MAX_RUNS = 500;

//: A selection change debounces so ticking four runs asks the route once, not four times.
const DEBOUNCE_MS = 150;

const PREFS_KEY = 'pdc-compare';
const CHART_KINDS = ['contacts', 'rdf', 'energy', 'shape', 'distributions'];
const COLOUR_FALLBACK = '#8a94a6';
//: The record a pinned comparison publishes; `readPinned` finds it under the attempt's own output directory.
const RECORD_NAME = 'pdc-comparison.json';
//: The metric's integration limit, in nm. Stated in the caption, never applied as a display threshold.
const DENSITY_LIMIT_NM = 1;

const KIND_LABELS = {contacts: 'Contacts', rdf: 'Radial distribution', energy: 'Energy and measured values',
                     shape: 'Shape and surface', distributions: 'Distributions'};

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
  //: The radial-distribution pair the reader chose, spelled `first|second`; '' means the default (protein→head when a
  //: selected record carries it, otherwise the first pair any of them does).
  let rdfPair = typeof stored?.rdfPair === 'string' ? stored.rdfPair : '';
  //: The measured value the reader typed per **ensemble** for the energy figure. It belongs to the comparison, never
  //: to a run, and it is only ever sent to the figure route.
  let measured = stored?.measured && typeof stored.measured === 'object' ? { ...stored.measured } : {};

  function savePrefs() {
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify({chart: chartKind, rdfPair, measured}));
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

  function rdfPairs(drawn) {
    const pairs = new Map();
    for (const entry of drawn) {
      for (const curve of (Array.isArray(entry.rdf) ? entry.rdf : [])) {
        if (!curve || curve.first == null || curve.second == null) continue;
        const key = `${curve.first}|${curve.second}`;
        if (!pairs.has(key)) {
          pairs.set(key, {key,
            label: `${curve.first_label || curve.first} → ${curve.second_label || curve.second}`});
        }
      }
    }
    return [...pairs.values()];
  }

  function rdfCurve(entry, key) {
    const [first, second] = key.split('|');
    const curves = Array.isArray(entry?.rdf) ? entry.rdf : [];
    return curves.find(curve => curve && String(curve.first) === first
      && String(curve.second) === second) || null;
  }

  function activePair() {
    const pairs = rdfPairs(entries());
    return pairs.find(option => option.key === rdfPair)
      || pairs.find(option => option.key === 'protein|head') || pairs[0] || null;
  }

  //: Trapezoid integral of g(r) dr from 0 to `limit` nm. A curve that starts after zero integrates only its own span;
  //: one that ends before `limit` stops there, and the last partial bin is cut linearly.
  function curveArea(curve, limit) {
    const radii = Array.isArray(curve?.r_nm) ? curve.r_nm : [];
    const values = Array.isArray(curve?.g) ? curve.g : [];
    let area = 0;
    for (let index = 1; index < Math.min(radii.length, values.length); index += 1) {
      const r0 = number(radii[index - 1]);
      const r1 = number(radii[index]);
      const g0 = number(values[index - 1]);
      const g1 = number(values[index]);
      if (r0 === null || r1 === null || g0 === null || g1 === null) continue;
      if (r0 >= limit) break;
      const end = Math.min(r1, limit);
      const share = r1 > r0 ? (end - r0) / (r1 - r0) : 0;
      area += ((g0 + (g1 - g0) * share) + g0) / 2 * (end - r0);
    }
    return area;
  }

  //: The papers' single comparable number: tail minus head density inside 1 nm. A member missing either curve gives no
  //: value and is skipped, never drawn as zero.
  function rdfDensity(entry) {
    const head = rdfCurve(entry, 'protein|head');
    const tail = rdfCurve(entry, 'protein|tail');
    if (!head || !tail) return null;
    return curveArea(tail, DENSITY_LIMIT_NM) - curveArea(head, DENSITY_LIMIT_NM);
  }

  function rdfAreas(ensembles) {
    const rows = [];
    const skipped = [];
    for (const ensemble of ensembles) {
      const stat = statsOf(memberEntries(ensemble).map(rdfDensity));
      if (!stat) { skipped.push(ensemble); continue; }
      rows.push({ensemble, stat});
    }
    return {rows, skipped};
  }

  // ------------------------------------------------------------------------------------------------------------------
  // Rendering

  function rail() {
    const list = $('#pdc-compare-runs');
    if (!list) return;
    if (!runs.length) {
      list.innerHTML = '<li class="pdc-compare-empty">No completed protein-detergent run could be read.</li>';
      return;
    }
    const query = ($('#pdc-compare-filter')?.value || '').trim().toLowerCase();
    const visible = runs.filter(job => {
      if (!query) return true;
      return [job.label, job.id, job.detergent, job.protein]
        .some(value => String(value ?? '').toLowerCase().includes(query));
    });
    list.innerHTML = visible.map(rowHtml).join('')
      || '<li class="pdc-compare-empty">No run matches that search.</li>';
  }

  function rowHtml(job) {
    const entry = entryFor(job.id);
    const checked = selected.has(job.id) ? ' checked' : '';
    const detergent = entry?.detergent || job.detergent;
    let meta = '';
    if (entry) {
      const seed = entry.seed_run_id || job.seed_run_id;
      const second = entry.attempt == null
        ? 'no published structure analysis'
        : `${cell(entry.frames ?? '—')} frames · attempt ${cell(entry.attempt)}`;
      meta = `${cell(detergent || '—')} · N ${cell(entry.aggregation_number ?? '—')}`
        + ` · ${cell(entry.protein || '—')}${seed ? ` · seed ${cell(seed)}` : ''}<br>${second}`;
    } else {
      const seed = job.seed_run_id;
      meta = `${cell(detergent || '—')}${seed ? ` · seed ${cell(seed)}` : ''}`;
    }
    const flag = flagged(entry)
      ? `<span class="pdc-compare-flag" title="${cell(reasonsOf(entry).join('; '))}">not comparable</span>`
      : '';
    return `<li><label class="pdc-compare-run">`
      + `<input type="checkbox" data-run="${cell(job.id)}"${checked}>`
      + `<span class="pdc-compare-swatch" data-swatch="${cell(job.id)}" style="background:${cell(colourOf(detergent))}"></span>`
      + `<span class="pdc-compare-run-body"><span class="pdc-compare-run-name">${cell(job.label || job.id)}</span>`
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
      const density = statsOf(memberEntries(ensemble).map(rdfDensity));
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
        + `<td class="pdc-compare-num">${cell(statText(density, 4))}</td>`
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
    const {skipped} = rdfAreas(groupsOf());
    const limits = entries().filter(entry => entry.attempt != null)
      .map(entry => number(entry.thresholds?.rdf_rmax_nm)).filter(value => value !== null && value > 0);
    const common = limits.length ? Math.min(...limits) : null;
    const base = "Each line is the ensemble's mean radial distribution with a ±1 SD band across its runs, clipped at"
      + ` the selection's common r_max${common === null ? '' : ` of ${fixed(common, 2)} nm`} — the smallest limit any`
      + ' selected record states, because a minimum-image distance beyond it is not unique. The table gives the raw'
      + " integral of g(r) dr from 0 to 1 nm of the protein→tail curve minus the protein→head curve, in g·nm; 1 nm is"
      + " the integral's upper limit, not a display threshold.";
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
    return 'One point per ensemble at its mean radius of gyration and relative shape anisotropy, with the SD across its'
      + ' runs as the cross-hair.' + (subject ? ` The radius of gyration is the record's own subject: ${subject}.` : '')
      + ' The per-frame population needs the per-frame series, which the distributions slice asks the route for;'
      + ' nothing here invents a cloud.';
  }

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
    };
    host.textContent = (texts[chartKind] || contactsNote)() + flaggedSuffix();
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
    const pair = activePair();
    if (chartKind === 'rdf' && pair) payload.rdf_pair = pair.key;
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
    if (!ids.length || (chartKind === 'rdf' && !activePair())) {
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

  function pairControl() {
    const pairs = rdfPairs(entries());
    if (!pairs.length) return '';
    const active = activePair();
    return '<label class="pdc-compare-pair">Curve<select id="pdc-compare-rdf-pair" data-rdf-pair="1">'
      + pairs.map(option => `<option value="${cell(option.key)}"${option.key === active?.key ? ' selected' : ''}>`
        + `${cell(option.label)}</option>`).join('')
      + '</select></label>';
  }

  //: The density table replaces the old length-as-value bar strip: the raw integral difference, four decimals, with
  //: the ensemble and the number of members that contributed.
  function densityHtml() {
    const {rows, skipped} = rdfAreas(groupsOf());
    const title = 'Tail minus head density within 1 nm · g·nm';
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
        + `<td class="pdc-compare-num">${cell(statText(row.stat, 4))}</td>`
        + `<td class="pdc-compare-num">${cell(row.stat.n)}</td>`
        + '</tr>').join('') + '</tbody></table></div>'
      + `<p class="pdc-compare-density-note">The 1 nm is the integral's upper limit, not a display threshold. A member`
      + ` without both curves is skipped, and n states how many contributed.`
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

  //: The strip states the persisted choice on load as well as after a click.
  function markKind() {
    $$('#pdc-compare-kinds .pdc-compare-kind').forEach(button => {
      button.setAttribute('aria-selected', String(button.dataset.chart === chartKind));
    });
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
    if (chartKind === 'rdf' && !rdfPairs(entries()).length) {
      host.innerHTML = '<p class="pds-empty">No selected run publishes a radial distribution, so there is no pair to '
        + 'plot.</p>';
      return;
    }
    const parts = [];
    if (chartKind === 'rdf') parts.push(pairControl());
    parts.push('<figure class="pdc-compare-figure-card">'
      + `<img id="pdc-compare-image" class="pdc-compare-image" alt="${cell(figureAlt())}"`
      + `${figureUrl ? ` src="${cell(figureUrl)}"` : ' hidden'}>`
      + `<p class="pdc-compare-figure-placeholder"${figureUrl ? ' hidden' : ''}>`
      + 'The server is rendering this figure…</p></figure>');
    if (chartKind === 'rdf') parts.push(densityHtml());
    if (chartKind === 'energy') parts.push(measuredHtml());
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
    // The first paint should show a comparison, not a page of "no published analysis": prefer the newest runs that
    // already hold a completed `pdc-structure`, and fall back to the newest four when none of them does.
    const analysed = runs.filter(job => (job.analyses || []).some(task => task && task.kind === 'pdc-structure'
      && task.status === 'completed'));
    const preferred = analysed.length ? analysed : runs;
    if (!selected.size) selected = new Set(preferred.slice(0, 4).map(job => job.id));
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
    markKind();
    renderChart();
    note();
    updateDownload();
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
        ...(entry.energy && entry.energy.attempt ? {energy_attempt: entry.energy.attempt} : {})})),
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
      const pair = event.target.closest('select[data-rdf-pair]');
      if (pair) {
        rdfPair = pair.value;
        savePrefs();
        requestFigure();
        note();
        return;
      }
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
    $('#pdc-compare-pin')?.addEventListener('click', pin);
    $('#pdc-compare-pinned')?.addEventListener('click', event => {
      const button = event.target.closest('button[data-directory]');
      if (button) restore(String(button.dataset.directory || ''));
    });
    $('#pdc-compare-filter')?.addEventListener('input', rail);
    $('#pdc-compare-refresh')?.addEventListener('click', () => {
      errorNote = '';
      fetchCompare({cache: 'no-store'});
    });
    $('#pdc-compare-csv')?.addEventListener('click', exportCsv);
    $('#pdc-compare-runs')?.addEventListener('change', event => {
      const input = event.target.closest('input[data-run]');
      if (!input) return;
      if (input.checked) selected.add(input.dataset.run);
      else selected.delete(input.dataset.run);
      count();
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
