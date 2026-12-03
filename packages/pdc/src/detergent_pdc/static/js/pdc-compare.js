// The pdc feature's Compare runs tab.
//
// One chart across several completed protein-detergent runs, drawn entirely from their **published** analysis
// records: `/api/pdc/compare` answers one entry per selected run, and every number here comes from that answer. The
// page computes no analysis, reads no trajectory and writes nothing to a run.
//
// A run is read at the same attempt its PDC analysis panel last showed: the newest published `pdc-structure` attempt.
// While a newer attempt is running both panels keep reading the previous published one, so they cannot disagree.
//
// The two panels are separate on purpose. The protein rows count **molecules in contact** (one representative point per
// detergent); the water rows count **bead pairs**. Drawing them on one axis would manufacture a ranking out of two
// different units. A run the route flags as not comparable is drawn hatched in its own colour, stays readable, and is
// left out of the caption's ranking sentence.
//
// Colours: the route carries the palette book (the detergent book plus the matplotlib/seaborn presets), so the screen
// and any future figure producer read one source. A per-run override wins over the palette. The choice and the
// overrides survive a reload in `localStorage` under `pdc-compare`.
import { $, $$, api } from '/static/js/shared.js';

//: The run index pages at 100 rows, so the tab keeps asking while the answer says there is more. The cap keeps one
//: tab from reading an unbounded list.
const RUN_PAGE = 100;
const MAX_RUNS = 500;

//: A selection change debounces so ticking four runs asks the route once, not four times.
const DEBOUNCE_MS = 150;

const PREFS_KEY = 'pdc-compare';
const PALETTE_KEYS = ['detergent', 'tab10', 'tab20', 'deep', 'muted', 'bright', 'colorblind', 'pastel', 'dark'];
const HATCH_ID = 'pdc-compare-hatch';
const COLOUR_FALLBACK = '#8a94a6';

//: The four contact groups the CSV states, in the order the two panels draw them. `panel` is the unit group the row
//: belongs to, which is also the one-word unit the export carries.
const CONTACT_ROWS = [
  ['protein', 'head', 'molecules'],
  ['protein', 'tail', 'molecules'],
  ['water', 'head', 'bead_pairs'],
  ['water', 'tail', 'bead_pairs'],
];

//: The two stacked panels: each carries its own axes, its own title and its own unit.
const PANELS = [
  {title: 'Protein contacts · molecules in contact', rows: [['protein', 'head'], ['protein', 'tail']]},
  {title: 'Water contacts · bead pairs', rows: [['water', 'head'], ['water', 'tail']]},
];

const WIDTH = 980;
const HEIGHT = 250;
const PAD = {left: 56, right: 18, top: 8, bottom: 36};

const number = (value) => {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
};
const fixed = (value, digits = 2) => {
  const parsed = number(value);
  return parsed === null ? '—' : parsed.toFixed(digits);
};
const cell = (value) => String(value ?? '').replace(/[&<>"]/g, character => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[character]));

//: A round axis step: 1, 2, 2.5, 5 or 10 times a power of ten, rounded up. Four ticks from zero means the top of the
//: axis is three steps, so the step is a third of the largest bar.
function niceStep(value) {
  if (!(value > 0) || !Number.isFinite(value)) return 1;
  const power = 10 ** Math.floor(Math.log10(value));
  const fraction = value / power;
  const nice = fraction <= 1 ? 1 : fraction <= 2 ? 2 : fraction <= 2.5 ? 2.5 : fraction <= 5 ? 5 : 10;
  return nice * power;
}

const formatTick = (value) => String(Number(value.toFixed(3)));

function csvCell(value) {
  const text = String(value ?? '');
  return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

//: The diagonal hatch the flagged bars carry, defined once per render. It has no background of its own, so the run's
//: colour shows through underneath it.
function hatchDefs() {
  return `<svg class="pdc-compare-hatch-defs" width="0" height="0" aria-hidden="true" focusable="false">`
    + `<defs><pattern id="${HATCH_ID}" patternUnits="userSpaceOnUse" width="6" height="6" patternTransform="rotate(45)">`
    + '<line x1="0" y1="0" x2="0" y2="6" stroke="#20303f" stroke-width="1.4" opacity=".55"/></pattern></defs></svg>';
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

  //: The prefs live under the bare `pdc-compare` key (not the shared helper's `ddm.` prefix): the decision and the
  //: overrides are this tab's alone, and the same key is what a reload and the tab's browser test read.
  function loadPrefs() {
    try { return JSON.parse(localStorage.getItem(PREFS_KEY)) || {}; } catch { return {}; }
  }
  const stored = loadPrefs();
  let palette = PALETTE_KEYS.includes(stored?.palette) ? stored.palette : 'detergent';
  let colours = stored?.colours && typeof stored.colours === 'object' ? { ...stored.colours } : {};

  function savePrefs() {
    try { localStorage.setItem(PREFS_KEY, JSON.stringify({palette, colours})); } catch {}
  }

  const entries = () => (Array.isArray(answer?.runs) ? answer.runs : []);
  const entryFor = (id) => entries().find(entry => entry && entry.run === id) || null;
  const jobFor = (id) => runs.find(job => job.id === id) || null;
  const group = (entry, first, second) => {
    const groups = Array.isArray(entry?.contacts?.groups) ? entry.contacts.groups : [];
    return groups.find(candidate => candidate && candidate.first === first && candidate.second === second) || null;
  };
  const flagged = (entry) => entry?.comparability?.ok === false;
  const reasonsOf = (entry) => (Array.isArray(entry?.comparability?.reasons) ? entry.comparability.reasons : []);

  //: The colour of one run: a per-run override wins, then the route's palette book. `detergent` mode addresses the
  //: detergent's own colour (the PI's rule: one detergent, one colour); a preset addresses the run's position in the
  //: selection, so the same run keeps its colour while the selection is unchanged.
  function colourOf(entry) {
    const id = entry?.run;
    if (id && colours[id]) return colours[id];
    if (!answer?.palettes) return COLOUR_FALLBACK;
    if (palette === 'detergent') {
      const book = answer.palettes.detergent || {};
      return book[entry?.detergent] ?? book.other ?? COLOUR_FALLBACK;
    }
    const list = Array.isArray(answer.palettes[palette]) ? answer.palettes[palette]
      : (Array.isArray(answer.palettes.tab10) ? answer.palettes.tab10 : []);
    const index = Math.max(0, entries().indexOf(entry));
    return list.length ? list[index % list.length] : COLOUR_FALLBACK;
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
    const colour = colourOf(entry || {run: job.id, detergent: job.detergent});
    let meta = '';
    if (entry) {
      const second = entry.attempt == null
        ? 'no published structure analysis'
        : `${cell(entry.frames ?? '—')} frames · attempt ${cell(entry.attempt)}`;
      meta = `${cell(entry.detergent || job.detergent || '—')} · N ${cell(entry.aggregation_number ?? '—')}`
        + ` · ${cell(entry.protein || '—')}<br>${second}`;
    }
    const flag = flagged(entry)
      ? `<span class="pdc-compare-flag" title="${cell(reasonsOf(entry).join('; '))}">not comparable</span>`
      : '';
    return `<li><label class="pdc-compare-run">`
      + `<input type="checkbox" data-run="${cell(job.id)}"${checked}>`
      + `<span class="pdc-compare-swatch" data-swatch="${cell(job.id)}" style="background:${cell(colour)}"></span>`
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
    host.textContent = `${selected.size} selected · ${flaggedCount} flagged · `
      + `${missing} without a published structure analysis`;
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

  function legend() {
    const host = $('#pdc-compare-legend');
    if (!host) return;
    host.innerHTML = entries().map(entry =>
      `<span><i style="background:${cell(colourOf(entry))}"></i>${cell(entry.label || entry.run)}`
      + `${flagged(entry) ? ' · not comparable' : ''}</span>`).join('');
  }

  function colourInputs() {
    const host = $('#pdc-compare-colours');
    if (!host) return;
    host.innerHTML = entries().map(entry =>
      `<label>${cell(entry.detergent || entry.run)} · ${cell(entry.aggregation_number ?? '—')}`
      + `<input type="color" value="${cell(colourOf(entry))}" data-colour="${cell(entry.run)}"`
      + ` aria-label="Colour for ${cell(entry.label || entry.run)}"></label>`).join('');
  }

  //: Refresh the rail swatches after an override without replacing the checkboxes (which would drop focus).
  function swatches() {
    $$('#pdc-compare-runs .pdc-compare-swatch').forEach(swatch => {
      const entry = entryFor(swatch.dataset.swatch);
      const job = jobFor(swatch.dataset.swatch);
      swatch.style.background = colourOf(entry || {run: swatch.dataset.swatch, detergent: job?.detergent});
    });
  }

  function note() {
    const host = $('#pdc-compare-note');
    if (!host) return;
    host.classList.toggle('is-error', Boolean(errorNote));
    if (errorNote) {
      host.textContent = errorNote;
      return;
    }
    if (!selected.size) {
      host.textContent = 'Select at least one completed run to compare.';
      return;
    }
    const base = "Each bar is the mean over the run's own sampled frames; whiskers are the standard error of the mean. "
      + 'The two panels are separate because the protein rows count molecules and the water rows count bead pairs.';
    const flaggedEntries = entries().filter(flagged);
    if (!flaggedEntries.length) {
      host.textContent = base;
      return;
    }
    const names = flaggedEntries.map(entry =>
      `${entry.label || entry.run} (${reasonsOf(entry).join('; ')})`).join('; ');
    host.textContent = `${base} Flagged and not ranked: ${names}.`;
  }

  // ------------------------------------------------------------------------------------------------------------------
  // The chart

  function chart() {
    const host = $('#pdc-compare-chart');
    if (!host) return;
    if (!selected.size) {
      host.innerHTML = '<p class="pds-empty">Select at least one completed run to compare.</p>';
      return;
    }
    const all = entries();
    if (!all.length) {
      host.innerHTML = '<p class="pds-empty">The selected runs have no comparison data yet.</p>';
      return;
    }
    const drawn = all.filter(entry => entry.attempt != null);
    if (!drawn.length) {
      host.innerHTML = '<p class="pds-empty">No selected run has a published structure analysis, so there is nothing '
        + 'to draw yet. The PDC analysis tab computes one for a run.</p>';
      return;
    }
    host.innerHTML = hatchDefs() + PANELS.map(panel => panelHtml(panel, drawn)).join('');
  }

  function panelHtml(panel, drawn) {
    const values = [];
    for (const entry of drawn) {
      for (const [first, second] of panel.rows) {
        const mean = number(group(entry, first, second)?.mean);
        if (mean !== null) values.push(mean);
      }
    }
    const maximum = Math.max(0, ...values);
    const step = niceStep(maximum / 3);
    const top = step * 3;
    const left = PAD.left;
    const right = WIDTH - PAD.right;
    const topY = PAD.top;
    const bottom = HEIGHT - PAD.bottom;
    const scale = (value) => bottom - (Math.min(Math.max(value, 0), top) / top) * (bottom - topY);
    const parts = [];
    parts.push(`<rect x="${left}" y="${topY}" width="${right - left}" height="${bottom - topY}" fill="#fff" stroke="var(--line)"/>`);
    for (const tick of [0, step, step * 2, step * 3]) {
      const y = scale(tick);
      parts.push(`<text x="${left - 6}" y="${y + 4}" text-anchor="end" font-size="10" fill="#7c8899">${formatTick(tick)}</text>`);
      if (tick > 0) parts.push(`<line x1="${left}" x2="${right}" y1="${y}" y2="${y}" stroke="#e8edf3"/>`);
    }
    const slot = (right - left) / drawn.length;
    const barWidth = Math.min(30, slot / 3.4);
    drawn.forEach((entry, index) => {
      const centre = left + slot * (index + 0.5);
      panel.rows.forEach(([first, second], rowIndex) => {
        const data = group(entry, first, second);
        const mean = number(data?.mean);
        if (mean === null) return;
        const x = centre - barWidth - 3 + rowIndex * (barWidth + 6);
        const y = scale(mean);
        const height = Math.max(0, bottom - y);
        const title = `${entry.label || entry.run}`
          + (flagged(entry) ? ` — not comparable: ${reasonsOf(entry).join('; ')}` : '');
        parts.push(`<rect x="${x}" y="${y}" width="${barWidth}" height="${height}" fill="${cell(colourOf(entry))}"`
          + `${flagged(entry) ? ' opacity=".4"' : ''} rx="2"><title>${cell(title)}</title></rect>`);
        if (flagged(entry)) {
          parts.push(`<rect x="${x}" y="${y}" width="${barWidth}" height="${height}"`
            + ` fill="url(#${HATCH_ID})" opacity=".95"><title>${cell(title)}</title></rect>`);
        }
        const sem = number(data?.sem);
        if (sem !== null && sem > 0) {
          const high = scale(mean + sem);
          const low = scale(mean - sem);
          const mid = x + barWidth / 2;
          parts.push(`<line x1="${mid}" x2="${mid}" y1="${high}" y2="${low}" stroke="#20303f" stroke-width="1.2"/>`);
          parts.push(`<line x1="${mid - 4}" x2="${mid + 4}" y1="${high}" y2="${high}" stroke="#20303f" stroke-width="1.2"/>`);
          parts.push(`<line x1="${mid - 4}" x2="${mid + 4}" y1="${low}" y2="${low}" stroke="#20303f" stroke-width="1.2"/>`);
        }
      });
      parts.push(`<text x="${centre}" y="${bottom + 16}" text-anchor="middle" font-size="10" fill="#5a697d">${cell(entry.detergent || '')}</text>`);
    });
    return `<div class="pdc-compare-panel"><p class="pdc-compare-panel-title">${cell(panel.title)}</p>`
      + `<svg viewBox="0 0 ${WIDTH} ${HEIGHT}" role="img" aria-label="${cell(panel.title)}">${parts.join('')}</svg></div>`;
  }

  // ------------------------------------------------------------------------------------------------------------------
  // The CSV

  function exportCsv() {
    const all = entries();
    if (!all.length) return;
    const rows = [['run', 'detergent', 'aggregation_number', 'attempt', 'panel', 'row', 'mean', 'sem', 'comparable', 'reasons']];
    for (const entry of all) {
      //: A run with no published analysis is not comparable to anything: the export says so instead of leaving an
      //: empty row with a "yes" beside it.
      const measured = entry.attempt != null;
      const reasons = reasonsOf(entry).join('; ') || (measured ? '' : 'no published structure analysis');
      const comparable = flagged(entry) || !measured ? 'no' : 'yes';
      for (const [first, second, panel] of CONTACT_ROWS) {
        const data = group(entry, first, second);
        rows.push([entry.run, entry.detergent ?? '', entry.aggregation_number ?? '', entry.attempt ?? '',
                   panel, second, data?.mean ?? '', data?.sem ?? '', comparable, reasons]);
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
    legend();
    colourInputs();
    chart();
    note();
  }

  // ------------------------------------------------------------------------------------------------------------------
  // Wiring

  function wire() {
    if (wired) return;
    wired = true;
    const palettePicker = $('#pdc-compare-palette');
    if (palettePicker) {
      palettePicker.value = palette;
      palettePicker.addEventListener('change', event => {
        palette = PALETTE_KEYS.includes(event.target.value) ? event.target.value : 'detergent';
        savePrefs();
        colourInputs();
        swatches();
        chart();
        legend();
      });
    }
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
    $('#pdc-compare-colours')?.addEventListener('input', event => {
      const input = event.target.closest('input[data-colour]');
      if (!input) return;
      colours[input.dataset.colour] = input.value;
      savePrefs();
      chart();
      legend();
      swatches();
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
