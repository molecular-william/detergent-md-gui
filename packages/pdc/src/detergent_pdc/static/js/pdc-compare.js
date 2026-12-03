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
// and any future figure producer read one source. A per-run override wins over the palette. The choice, the chart
// kind, the radial-distribution pair, the typed measured values and the overrides survive a reload in `localStorage`
// under `pdc-compare`.
//
// Five chart kinds read the same rows and never re-query the route: the two contacts panels, an overlay of the radial
// distributions (clipped to the selection's common r_max) with the papers' tail-minus-head scalar, an energy scatter
// against a value the reader types, the shape/surface bars, and per-run distribution points. The measured values and
// the pair choice belong to the comparison, never to a run.
import { $, $$, api, artifactText, post } from '/static/js/shared.js';

//: The run index pages at 100 rows, so the tab keeps asking while the answer says there is more. The cap keeps one
//: tab from reading an unbounded list.
const RUN_PAGE = 100;
const MAX_RUNS = 500;

//: A selection change debounces so ticking four runs asks the route once, not four times.
const DEBOUNCE_MS = 150;

const PREFS_KEY = 'pdc-compare';
const PALETTE_KEYS = ['detergent', 'tab10', 'tab20', 'deep', 'muted', 'bright', 'colorblind', 'pastel', 'dark'];
const CHART_KINDS = ['contacts', 'rdf', 'energy', 'shape', 'distributions'];
const HATCH_ID = 'pdc-compare-hatch';
const COLOUR_FALLBACK = '#8a94a6';
//: The record a pinned comparison publishes; `readPinned` finds it under the attempt's own output directory.
const RECORD_NAME = 'pdc-comparison.json';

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
  // `Number(null)` is 0 and `Number('')` is 0: a record with no value must stay absent, not become a zero bar.
  if (value === null || value === undefined || value === '') return null;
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
  //: The pinned comparisons of the host run (the first selected run). A pin is an ordinary analysis attempt; the tab
  //: lists them and Restore re-applies a record's inputs. `pinnedHost` is what makes the list follow the host.
  let pinned = [];
  let pinnedHost;
  let pinnedBusy = false;
  let pinBusy = false;
  let pinStatus = '';
  const pinnedRecords = new Map();

  //: The prefs live under the bare `pdc-compare` key (not the shared helper's `ddm.` prefix): the decision and the
  //: overrides are this tab's alone, and the same key is what a reload and the tab's browser test read.
  function loadPrefs() {
    try { return JSON.parse(localStorage.getItem(PREFS_KEY)) || {}; } catch { return {}; }
  }
  const stored = loadPrefs();
  let palette = PALETTE_KEYS.includes(stored?.palette) ? stored.palette : 'detergent';
  let colours = stored?.colours && typeof stored.colours === 'object' ? { ...stored.colours } : {};
  let chartKind = CHART_KINDS.includes(stored?.chart) ? stored.chart : 'contacts';
  //: The radial-distribution pair the reader chose, spelled `first|second`; '' means the default (protein→head when a
  //: selected record carries it, otherwise the first pair any of them does).
  let rdfPair = typeof stored?.rdfPair === 'string' ? stored.rdfPair : '';
  //: The measured value the reader typed per run for the energy scatter. It belongs to the comparison, never to a run,
  //: and it is only ever read to place a point.
  let annotations = stored?.annotations && typeof stored.annotations === 'object'
    ? { ...stored.annotations } : {};

  function savePrefs() {
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify({palette, colours, chart: chartKind, rdfPair, annotations}));
    } catch {}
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

  //: The caption per chart kind: what is drawn, in what unit, and what the figure cannot draw. The flagged runs are
  //: appended once, in the same words on every kind.
  function flaggedSuffix() {
    const flaggedEntries = entries().filter(flagged);
    if (!flaggedEntries.length) return '';
    return ' Flagged and not ranked: ' + flaggedEntries
      .map(entry => `${entry.label || entry.run} (${reasonsOf(entry).join('; ')})`).join('; ') + '.';
  }

  function contactsNote() {
    return "Each bar is the mean over the run's own sampled frames; whiskers are the standard error of the mean. "
      + 'The two panels are separate because the protein rows count molecules and the water rows count bead pairs.';
  }

  function rdfNote(drawn) {
    const {skipped} = rdfAreas(drawn);
    const limits = drawn.map(entry => number(entry.thresholds?.rdf_rmax_nm))
      .filter(value => value !== null && value > 0);
    const common = limits.length ? Math.min(...limits) : null;
    const base = 'Each curve is the run\'s own radial distribution, clipped at the selection\'s common r_max'
      + `${common === null ? '' : ` of ${fixed(common, 2)} nm`} — the smallest limit any selected record states, because`
      + ' a minimum-image distance beyond it is not unique. The strip is the integral of g(r) dr from 0 to 1 nm of the'
      + ' protein→tail curve minus the protein→head curve, in g·nm.';
    const names = skipped.map(entry => entry.label || entry.run);
    return names.length ? `${base} Not in the strip: ${names.join('; ')} (a run needs both curves).` : base;
  }

  function energyNote() {
    const {noEnergy, noValue} = energyRows(entries().filter(entry => entry.attempt != null));
    const base = 'One point per run: the receptor–detergent interaction energy on x, the measured value you typed on y.'
      + ' The dashed line is a least-squares fit over the plotted points and R² is printed on it. The measured values'
      + ' are stored with the comparison and never with a run.';
    const missing = [];
    if (noEnergy.length) missing.push(`no energy record: ${noEnergy.map(entry => entry.label || entry.run).join('; ')}`);
    if (noValue.length) missing.push(`no measured value typed: ${noValue.map(entry => entry.label || entry.run).join('; ')}`);
    return missing.length ? `${base} Not plotted: ${missing.join('; ')}.` : base;
  }

  function shapeNote() {
    const subject = (entries().find(entry => entry.shape && entry.shape.subject) || {}).shape?.subject;
    return 'One bar per run: radius of gyration, relative shape anisotropy and the protein surface area, with the'
      + ' standard error where the record gives one.'
      + (subject ? ` The radius of gyration is the record's own subject: ${subject}.` : '')
      + ' A run that records no value is blank in that panel, never zero — a micelle-only run has no protein surface.';
  }

  function distributionsNote() {
    const subject = (entries().find(entry => entry.shape && entry.shape.subject) || {}).shape?.subject;
    return 'One point per run at its mean radius of gyration and relative shape anisotropy, with its standard errors'
      + " as the cross-hair." + (subject ? ` The radius of gyration is the record's own subject: ${subject}.` : '')
      + " The per-frame population — the papers' 2-D maps — needs the per-frame series, which the"
      + ' distributions slice will ask the route for; nothing here invents a cloud.';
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
    const drawn = entries().filter(entry => entry.attempt != null);
    const texts = {
      contacts: contactsNote,
      rdf: () => rdfNote(drawn),
      energy: energyNote,
      shape: shapeNote,
      distributions: distributionsNote,
    };
    host.textContent = (texts[chartKind] || contactsNote)() + flaggedSuffix();
  }

  // ------------------------------------------------------------------------------------------------------------------
  // Export PNG: the whole chart area (every panel of the current kind) at twice its on-screen size, on white.

  //: An SVG rasterised as an image needs its own width and height, and CSS custom properties do not resolve in a
  //: standalone SVG document: `var(--line)` is spelled out as the light theme's line colour here.
  function svgImage(svg) {
    return new Promise(resolve => {
      const clone = svg.cloneNode(true);
      const viewBox = (clone.getAttribute('viewBox') || '').split(/[\s,]+/).map(Number);
      clone.setAttribute('width', String(Number.isFinite(viewBox[2]) ? viewBox[2] : WIDTH));
      clone.setAttribute('height', String(Number.isFinite(viewBox[3]) ? viewBox[3] : HEIGHT));
      clone.setAttribute('xmlns', 'http://www.w3.org/2000/svg');
      const text = clone.outerHTML
        .replace(/var\(--line\)/g, '#dae2eb')
        .replace(/var\(--muted\)/g, '#5a697d');
      const url = URL.createObjectURL(new Blob([text], {type: 'image/svg+xml'}));
      const image = new Image();
      image.onload = () => { URL.revokeObjectURL(url); resolve(image); };
      image.onerror = () => { URL.revokeObjectURL(url); resolve(null); };
      image.src = url;
    });
  }

  async function exportPng() {
    const host = $('#pdc-compare-chart');
    if (!host) return;
    const svgs = [...host.querySelectorAll('svg[role="img"]')];
    if (!svgs.length) return;
    const scale = 2;
    const area = host.getBoundingClientRect();
    const canvas = document.createElement('canvas');
    canvas.width = Math.max(1, Math.round(area.width * scale));
    canvas.height = Math.max(1, Math.round(area.height * scale));
    const context = canvas.getContext('2d');
    context.fillStyle = '#ffffff';
    context.fillRect(0, 0, canvas.width, canvas.height);
    context.scale(scale, scale);
    //: The panel titles are HTML above each SVG, so the raster draws them itself instead of losing them.
    for (const title of host.querySelectorAll('.pdc-compare-panel-title')) {
      const rect = title.getBoundingClientRect();
      context.fillStyle = '#5a697d';
      context.font = '650 11px system-ui, sans-serif';
      context.fillText(title.textContent.trim(), rect.left - area.left, rect.top - area.top + 9);
    }
    for (const svg of svgs) {
      const image = await svgImage(svg);
      if (!image) continue;
      const rect = svg.getBoundingClientRect();
      context.drawImage(image, rect.left - area.left, rect.top - area.top, rect.width, rect.height);
    }
    const name = `pdc-compare-${chartKind}.png`;
    canvas.toBlob(blob => {
      if (!blob) return;
      const link = document.createElement('a');
      link.href = URL.createObjectURL(blob);
      link.download = name;
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    }, 'image/png');
  }

  // ------------------------------------------------------------------------------------------------------------------
  // The chart

  //: One renderer per chart kind: the same rows, the same colours, a different question asked of them.
  const RENDERERS = {
    contacts: drawn => PANELS.map(panel => panelHtml(panel, drawn)).join(''),
    rdf: rdfChart,
    energy: energyChart,
    shape: shapeChart,
    distributions: distributionsChart,
  };

  //: The strip states the persisted choice on load as well as after a click.
  function markKind() {
    $$('#pdc-compare-kinds .pdc-compare-kind').forEach(button => {
      button.setAttribute('aria-selected', String(button.dataset.chart === chartKind));
    });
  }

  function chart() {
    const host = $('#pdc-compare-chart');
    if (!host) return;
    host.setAttribute('aria-label', `${KIND_LABELS[chartKind] || 'Comparison'} chart`);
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
    host.innerHTML = hatchDefs() + (RENDERERS[chartKind] || RENDERERS.contacts)(drawn);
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
  // Chart kinds 2-4: the radial distributions, the energy scatter, the shape bars and the distributions grid. All four
  // read the same rows slice 1 reads; switching kind changes no route call and no record.

  const KIND_LABELS = {contacts: 'Contacts', rdf: 'Radial distribution', energy: 'Energy vs measured',
                       shape: 'Shape and surface', distributions: 'Distributions'};

  //: A frame every chart shares: a white axes rect, y gridlines with their labels, x tick labels and the two axis
  //: labels. `xMin`/`yMin` let the scatter and the distribution points use a range that does not start at zero.
  function axes({width = WIDTH, height = HEIGHT, xMin = 0, xMax = 1, yMin = 0, yMax = 1,
                 xTicks = [], yTicks = [], xLabel = '', yLabel = ''}) {
    const left = PAD.left;
    const right = width - PAD.right;
    const top = PAD.top;
    const bottom = height - PAD.bottom;
    const sx = value => left + (xMax > xMin ? ((value - xMin) / (xMax - xMin)) * (right - left) : 0);
    const sy = value => bottom - (yMax > yMin ? ((value - yMin) / (yMax - yMin)) * (bottom - top) : 0);
    const parts = [`<rect x="${left}" y="${top}" width="${right - left}" height="${bottom - top}" fill="#fff" stroke="var(--line)"/>`];
    for (const tick of yTicks) {
      const y = sy(tick);
      parts.push(`<text x="${left - 6}" y="${y + 4}" text-anchor="end" font-size="10" fill="#7c8899">${cell(formatTick(tick))}</text>`);
      if (tick !== 0) parts.push(`<line x1="${left}" x2="${right}" y1="${y}" y2="${y}" stroke="#e8edf3"/>`);
    }
    for (const tick of xTicks) {
      const x = sx(tick);
      parts.push(`<text x="${x}" y="${bottom + 15}" text-anchor="middle" font-size="10" fill="#7c8899">${cell(formatTick(tick))}</text>`);
    }
    if (xLabel) {
      parts.push(`<text x="${(left + right) / 2}" y="${height - 4}" text-anchor="middle" font-size="10.5" fill="#5a697d">${cell(xLabel)}</text>`);
    }
    if (yLabel) parts.push(`<text x="10" y="${top + 10}" font-size="10.5" fill="#5a697d">${cell(yLabel)}</text>`);
    return {parts, sx, sy, left, right, top, bottom, width, height};
  }

  //: `count + 1` evenly spaced tick values across a range, rounded so the label and the position agree.
  function evenTicks(minimum, maximum, count = 4) {
    const step = maximum > minimum ? (maximum - minimum) / count : 1;
    return Array.from({length: count + 1}, (_, index) => Number(formatTick(minimum + step * index)));
  }

  //: The zero-based y axis every bar chart uses: a round step and a top three steps above zero.
  function barTop(maximum) {
    const step = niceStep((maximum || 0) / 3);
    return {step, top: step * 3, ticks: [0, step, step * 2, step * 3]};
  }

  function panel(title, frame, parts) {
    return `<div class="pdc-compare-panel"><p class="pdc-compare-panel-title">${cell(title)}</p>`
      + `<svg viewBox="0 0 ${frame.width} ${frame.height}" role="img" aria-label="${cell(title)}">${parts.join('')}</svg></div>`;
  }

  //: The hover text every mark carries: the run's label, and the reason when the route flagged it.
  function titleOf(entry) {
    return `${entry.label || entry.run}${flagged(entry) ? ` — not comparable: ${reasonsOf(entry).join('; ')}` : ''}`;
  }

  // ---- the radial distribution ----------------------------------------------------------------------------------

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

  //: The papers' single comparable number: tail minus head density inside 1 nm. A run missing either curve is skipped
  //: and named in the caption, never drawn as zero.
  function rdfAreas(drawn) {
    const rows = [];
    const skipped = [];
    for (const entry of drawn) {
      const head = rdfCurve(entry, 'protein|head');
      const tail = rdfCurve(entry, 'protein|tail');
      if (!head || !tail) { skipped.push(entry); continue; }
      rows.push({entry, value: curveArea(tail, 1) - curveArea(head, 1)});
    }
    return {rows, skipped};
  }

  function rdfChart(drawn) {
    const pairs = rdfPairs(drawn);
    if (!pairs.length) {
      return '<p class="pds-empty">No selected run publishes a radial distribution, so there is no pair to overlay.</p>';
    }
    const pair = pairs.find(option => option.key === rdfPair)
      || pairs.find(option => option.key === 'protein|head') || pairs[0];
    const curves = drawn.map(entry => ({entry, curve: rdfCurve(entry, pair.key)})).filter(row => row.curve);
    if (!curves.length) {
      return `<p class="pds-empty">No selected run publishes ${cell(pair.label)}.</p>`;
    }
    //: Every curve is clipped to the selection's own limit: the smallest r_max any selected record states, because a
    //: minimum-image distance beyond it is not unique. When no record states one, the longest radius a curve holds.
    const limits = drawn.map(entry => number(entry.thresholds?.rdf_rmax_nm))
      .filter(value => value !== null && value > 0);
    const radii = curves.flatMap(row => (row.curve.r_nm || []).map(value => number(value)))
      .filter(value => value !== null);
    const commonRmax = limits.length ? Math.min(...limits)
      : (radii.length ? Math.max(...radii) : 1);
    let gMax = 0;
    for (const row of curves) {
      const count = Math.min(row.curve.r_nm.length, row.curve.g.length);
      for (let index = 0; index < count; index += 1) {
        const radius = number(row.curve.r_nm[index]);
        const value = number(row.curve.g[index]);
        if (radius !== null && value !== null && radius <= commonRmax && value > gMax) gMax = value;
      }
    }
    const top = barTop(gMax || 1);
    const frame = axes({width: WIDTH, height: 330, xMax: commonRmax, yMax: top.top,
      xTicks: evenTicks(0, commonRmax, 5), yTicks: top.ticks, xLabel: 'r (nm)', yLabel: 'g(r)'});
    const parts = frame.parts;
    for (const row of curves) {
      const points = [];
      const count = Math.min(row.curve.r_nm.length, row.curve.g.length);
      for (let index = 0; index < count; index += 1) {
        const radius = number(row.curve.r_nm[index]);
        const value = number(row.curve.g[index]);
        if (radius === null || value === null || radius > commonRmax) continue;
        points.push(`${frame.sx(radius).toFixed(1)},${frame.sy(value).toFixed(1)}`);
      }
      if (points.length < 2) continue;
      parts.push(`<polyline points="${points.join(' ')}" fill="none" stroke="${cell(colourOf(row.entry))}"`
        + ` stroke-width="2"${flagged(row.entry) ? ' stroke-dasharray="5 4" opacity=".5"' : ''}>`
        + `<title>${cell(titleOf(row.entry))}</title></polyline>`);
    }
    const {rows} = rdfAreas(drawn);
    return `<label class="pdc-compare-pair">Curve<select id="pdc-compare-rdf-pair" data-rdf-pair="1">`
      + pairs.map(option => `<option value="${cell(option.key)}"${option.key === pair.key ? ' selected' : ''}>`
        + `${cell(option.label)}</option>`).join('')
      + '</select></label>'
      + `<div data-common-rmax="${commonRmax}">`
      + panel(`Radial distribution · ${pair.label} · clipped at ${formatTick(commonRmax)} nm`, frame, parts)
      + '</div>' + areaStrip(rows);
  }

  function areaStrip(rows) {
    const title = 'Tail minus head density within 1 nm · g·nm';
    if (!rows.length) {
      return `<div class="pdc-compare-panel"><p class="pdc-compare-panel-title">${cell(title)}</p>`
        + '<p class="pdc-compare-empty">A run needs both the protein→head and the protein→tail curve to give this '
        + 'number.</p></div>';
    }
    const rowHeight = 26;
    const span = Math.max(1, ...rows.map(row => Math.abs(row.value)));
    const barMax = 560;
    const parts = [];
    rows.forEach((row, index) => {
      const y = index * rowHeight;
      const length = Math.abs(row.value) / span * barMax;
      const colour = cell(colourOf(row.entry));
      const label = `${row.entry.detergent || ''} · N ${row.entry.aggregation_number ?? '—'}`;
      parts.push(`<text x="0" y="${y + 15}" font-size="10.5" fill="#5a697d">${cell(label)}</text>`);
      parts.push(`<rect x="250" y="${y + 5}" width="${length}" height="11" rx="2" fill="${colour}"`
        + `${flagged(row.entry) ? ' opacity=".4"' : ''}><title>${cell(titleOf(row.entry))}</title></rect>`);
      if (flagged(row.entry)) {
        parts.push(`<rect x="250" y="${y + 5}" width="${length}" height="11" rx="2" fill="url(#${HATCH_ID})">`
          + `<title>${cell(titleOf(row.entry))}</title></rect>`);
      }
      parts.push(`<text x="${250 + length + 8}" y="${y + 15}" font-size="10.5" fill="#5a697d">${row.value.toFixed(2)}</text>`);
    });
    return `<div class="pdc-compare-panel"><p class="pdc-compare-panel-title">${cell(title)}</p>`
      + `<svg viewBox="0 0 ${WIDTH} ${rows.length * rowHeight}" role="img" aria-label="${cell(title)}">${parts.join('')}</svg></div>`;
  }

  // ---- the energy scatter --------------------------------------------------------------------------------------

  function energyPair(entry) {
    const pairs = Array.isArray(entry?.energy?.pairs) ? entry.energy.pairs : [];
    return pairs.find(pair => pair && pair.first === 'protein' && pair.second === 'detergent') || null;
  }

  //: What the scatter can and cannot plot, shared by the chart and the caption.
  function energyRows(drawn) {
    const points = [];
    const noEnergy = [];
    const noValue = [];
    const editable = [];
    for (const entry of drawn) {
      const pair = energyPair(entry);
      if (pair) editable.push(entry);
      const x = number(pair?.total_mean_kj_mol);
      if (x === null) { noEnergy.push(entry); continue; }
      const y = number(annotations[entry.run]);
      if (y === null) { noValue.push(entry); continue; }
      points.push({entry, x, y});
    }
    return {points, noEnergy, noValue, editable};
  }

  //: Least squares over the plotted points. `r2` is null when the measured values do not vary, where an R² would be a
  //: division by zero dressed up as a number.
  function fitOf(points) {
    if (points.length < 2) return null;
    const meanX = points.reduce((sum, point) => sum + point.x, 0) / points.length;
    const meanY = points.reduce((sum, point) => sum + point.y, 0) / points.length;
    let sxy = 0;
    let sxx = 0;
    let syy = 0;
    for (const point of points) {
      sxy += (point.x - meanX) * (point.y - meanY);
      sxx += (point.x - meanX) ** 2;
      syy += (point.y - meanY) ** 2;
    }
    if (!sxx) return null;
    return {slope: sxy / sxx, intercept: meanY - (sxy / sxx) * meanX, r2: syy ? (sxy * sxy) / (sxx * syy) : null};
  }

  function energyChart(drawn) {
    const {points, editable} = energyRows(drawn);
    const editor = annotationEditor(editable);
    if (!points.length) {
      return '<p class="pds-empty">Type a measured value for at least one selected run that has a receptor–detergent '
        + 'energy; the points and the fit appear here.</p>' + editor;
    }
    const energies = points.map(point => point.x);
    const measures = points.map(point => point.y);
    const padX = Math.max((Math.max(...energies) - Math.min(...energies)) * 0.12, 80);
    const padY = Math.max((Math.max(...measures) - Math.min(...measures)) * 0.2, 1);
    const xMin = Math.min(...energies) - padX;
    const xMax = Math.max(...energies) + padX;
    const yMin = Math.min(...measures) - padY;
    const yMax = Math.max(...measures) + padY;
    const frame = axes({width: WIDTH, height: 360, xMin, xMax, yMin, yMax,
      xTicks: evenTicks(xMin, xMax, 4), yTicks: evenTicks(yMin, yMax, 4),
      xLabel: 'Receptor – detergent interaction energy (kJ/mol)', yLabel: 'Measured value (you type it)'});
    const parts = frame.parts;
    parts.push(`<clipPath id="pdc-compare-energy-clip"><rect x="${frame.left}" y="${frame.top}"`
      + ` width="${frame.right - frame.left}" height="${frame.bottom - frame.top}"/></clipPath>`);
    const fit = fitOf(points);
    if (fit) {
      parts.push(`<line x1="${frame.sx(xMin)}" y1="${frame.sy(fit.intercept + fit.slope * xMin)}"`
        + ` x2="${frame.sx(xMax)}" y2="${frame.sy(fit.intercept + fit.slope * xMax)}"`
        + ' stroke="#20303f" stroke-width="1.4" stroke-dasharray="6 4" clip-path="url(#pdc-compare-energy-clip)"/>');
      const fitText = fit.r2 === null
        ? 'R² not defined (the measured values are equal)' : `R² = ${fit.r2.toFixed(4)}`;
      parts.push(`<text x="${frame.right - 10}" y="${frame.top + 16}" text-anchor="end" font-size="11"`
        + ` fill="#20303f">${cell(fitText)}</text>`);
    } else {
      parts.push(`<text x="${frame.right - 10}" y="${frame.top + 16}" text-anchor="end" font-size="11"`
        + ' fill="#5a697d">two typed values give the fit</text>');
    }
    for (const point of points) {
      const colour = cell(colourOf(point.entry));
      const title = `${titleOf(point.entry)}: ${fixed(point.x, 0)} kJ/mol, ${fixed(point.y, 2)} measured`;
      parts.push(`<circle cx="${frame.sx(point.x).toFixed(1)}" cy="${frame.sy(point.y).toFixed(1)}" r="6"`
        + ` fill="${colour}"${flagged(point.entry) ? ' fill-opacity=".35" stroke-dasharray="2 2"' : ''}`
        + ` stroke="${colour}" stroke-width="1.5"><title>${cell(title)}</title></circle>`);
      parts.push(`<text x="${frame.sx(point.x).toFixed(1)}" y="${(frame.sy(point.y) - 10).toFixed(1)}"`
        + ` text-anchor="middle" font-size="10" fill="#5a697d">${cell(point.entry.detergent || '')}</text>`);
    }
    return panel('Energy vs a measured value', frame, parts) + editor;
  }

  function annotationEditor(editable) {
    if (!editable.length) return '';
    return '<div class="pdc-compare-annotations"><p class="pdc-compare-panel-title">'
      + 'Measured value per run · stored with the comparison, never with the run</p>'
      + editable.map(entry => {
        const value = annotations[entry.run];
        return `<label>${cell(entry.detergent || '')} · ${cell(entry.aggregation_number ?? '—')}`
          + `<input type="number" step="any" data-annotation="${cell(entry.run)}" value="${cell(value ?? '')}"`
          + ` aria-label="Measured value for ${cell(entry.label || entry.run)}"></label>`;
      }).join('') + '</div>';
  }

  // ---- the shape bars and the distributions --------------------------------------------------------------------

  function sasaTotal(entry) {
    const sasa = entry?.sasa;
    if (!sasa || typeof sasa !== 'object') return null;
    const hydrophilic = number(sasa.hydrophilic?.mean);
    const hydrophobic = number(sasa.hydrophobic?.mean);
    if (hydrophilic === null || hydrophobic === null) return null;
    const semHydrophilic = number(sasa.hydrophilic?.sem);
    const semHydrophobic = number(sasa.hydrophobic?.sem);
    //: The two parts are separate means; their SEMs combine in quadrature, and a missing SEM leaves the total's SEM
    //: unknown rather than zero.
    return {mean: hydrophilic + hydrophobic,
      sem: semHydrophilic !== null && semHydrophobic !== null
        ? Math.hypot(semHydrophilic, semHydrophobic) : null};
  }

  function shapeChart(drawn) {
    const metrics = [
      {title: 'Radius of gyration · nm', get: entry => entry.shape?.rg || null},
      {title: 'Relative shape anisotropy · dimensionless', get: entry => entry.shape?.relative_shape_anisotropy || null},
      {title: 'Protein SASA · nm² (hydrophilic + hydrophobic)', get: sasaTotal},
    ];
    return metrics.map(metric => valuePanel(metric.title, drawn, metric.get)).join('');
  }

  function valuePanel(title, drawn, get) {
    const values = drawn.map(entry => number(get(entry)?.mean)).filter(value => value !== null);
    if (!values.length) {
      return `<div class="pdc-compare-panel"><p class="pdc-compare-panel-title">${cell(title)}</p>`
        + '<p class="pdc-compare-empty">No selected run records this.</p></div>';
    }
    const {top, ticks} = barTop(Math.max(...values));
    const frame = axes({width: WIDTH, height: 170, yMax: top, yTicks: ticks});
    const parts = frame.parts;
    const slot = (frame.right - frame.left) / drawn.length;
    const barWidth = Math.min(42, slot / 3.2);
    drawn.forEach((entry, index) => {
      const centre = frame.left + slot * (index + 0.5);
      parts.push(`<text x="${centre}" y="${frame.bottom + 15}" text-anchor="middle" font-size="10"`
        + ` fill="#5a697d">${cell(entry.detergent || '')}</text>`);
      const data = get(entry);
      const mean = number(data?.mean);
      if (mean === null) return;   // a run with no value is blank in that panel, never a zero bar
      const x = centre - barWidth / 2;
      const y = frame.sy(mean);
      parts.push(`<rect x="${x}" y="${y}" width="${barWidth}" height="${Math.max(0, frame.bottom - y)}"`
        + ` fill="${cell(colourOf(entry))}"${flagged(entry) ? ' opacity=".4"' : ''} rx="2">`
        + `<title>${cell(titleOf(entry))}</title></rect>`);
      if (flagged(entry)) {
        parts.push(`<rect x="${x}" y="${y}" width="${barWidth}" height="${Math.max(0, frame.bottom - y)}"`
          + ` fill="url(#${HATCH_ID})"><title>${cell(titleOf(entry))}</title></rect>`);
      }
      const sem = number(data?.sem);
      if (sem !== null && sem > 0) {
        const high = frame.sy(mean + sem);
        const low = frame.sy(mean - sem);
        const mid = x + barWidth / 2;
        parts.push(`<line x1="${mid}" x2="${mid}" y1="${high}" y2="${low}" stroke="#20303f" stroke-width="1.2"/>`);
        parts.push(`<line x1="${mid - 4}" x2="${mid + 4}" y1="${high}" y2="${high}" stroke="#20303f" stroke-width="1.2"/>`);
        parts.push(`<line x1="${mid - 4}" x2="${mid + 4}" y1="${low}" y2="${low}" stroke="#20303f" stroke-width="1.2"/>`);
      }
    });
    return panel(title, frame, parts);
  }

  function distributionsChart(drawn) {
    const rows = drawn.map(entry => {
      const rg = entry.shape?.rg;
      const anis = entry.shape?.relative_shape_anisotropy;
      return {entry, x: number(rg?.mean), y: number(anis?.mean), xSem: number(rg?.sem), ySem: number(anis?.sem)};
    });
    const plotted = rows.filter(row => row.x !== null && row.y !== null);
    if (!plotted.length) {
      return '<p class="pds-empty">No selected run records both a radius of gyration and a relative shape '
        + 'anisotropy.</p>';
    }
    const xs = plotted.flatMap(row => [row.x - (row.xSem ?? 0) * 2, row.x + (row.xSem ?? 0) * 2]);
    const ys = plotted.flatMap(row => [row.y - (row.ySem ?? 0) * 2, row.y + (row.ySem ?? 0) * 2]);
    const xPad = Math.max((Math.max(...xs) - Math.min(...xs)) * 0.1, 0.02);
    const yPad = Math.max((Math.max(...ys) - Math.min(...ys)) * 0.1, 0.01);
    const ranges = {xMin: Math.min(...xs) - xPad, xMax: Math.max(...xs) + xPad,
                    yMin: Math.min(...ys) - yPad, yMax: Math.max(...ys) + yPad};
    return '<div class="pdc-compare-grid">' + rows.map(row => distributionPanel(row, ranges)).join('') + '</div>';
  }

  function distributionPanel(row, ranges) {
    const width = 460;
    const height = 200;
    const title = row.entry.label || row.entry.run;
    if (row.x === null || row.y === null) {
      return `<div class="pdc-compare-panel"><p class="pdc-compare-panel-title">${cell(title)}</p>`
        + '<p class="pdc-compare-empty">No radius of gyration and shape anisotropy recorded.</p></div>';
    }
    const frame = axes({width, height, xMin: ranges.xMin, xMax: ranges.xMax, yMin: ranges.yMin, yMax: ranges.yMax,
      xTicks: evenTicks(ranges.xMin, ranges.xMax, 3), yTicks: evenTicks(ranges.yMin, ranges.yMax, 3),
      xLabel: 'rg (nm) →', yLabel: 'κ² →'});
    const parts = frame.parts;
    const colour = cell(colourOf(row.entry));
    const xLow = row.xSem === null ? row.x : row.x - row.xSem;
    const xHigh = row.xSem === null ? row.x : row.x + row.xSem;
    const yLow = row.ySem === null ? row.y : row.y - row.ySem;
    const yHigh = row.ySem === null ? row.y : row.y + row.ySem;
    parts.push(`<line x1="${frame.sx(xLow).toFixed(1)}" x2="${frame.sx(xHigh).toFixed(1)}"`
      + ` y1="${frame.sy(row.y).toFixed(1)}" y2="${frame.sy(row.y).toFixed(1)}" stroke="${colour}"`
      + ' stroke-width="1.2" opacity=".8"/>');
    parts.push(`<line x1="${frame.sx(row.x).toFixed(1)}" x2="${frame.sx(row.x).toFixed(1)}"`
      + ` y1="${frame.sy(yLow).toFixed(1)}" y2="${frame.sy(yHigh).toFixed(1)}" stroke="${colour}"`
      + ' stroke-width="1.2" opacity=".8"/>');
    const titleText = `${title}: rg ${fixed(row.x, 3)} ± ${fixed(row.xSem, 3)} nm, `
      + `κ² ${fixed(row.y, 3)} ± ${fixed(row.ySem, 3)}`;
    parts.push(`<circle cx="${frame.sx(row.x).toFixed(1)}" cy="${frame.sy(row.y).toFixed(1)}" r="5"`
      + ` fill="${colour}"${flagged(row.entry) ? ' fill-opacity=".35" stroke-dasharray="2 2"' : ''}`
      + ` stroke="${colour}" stroke-width="1.3"><title>${cell(titleText)}</title></circle>`);
    return `<div class="pdc-compare-panel"><p class="pdc-compare-panel-title">${cell(title)}</p>`
      + `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="${cell(title)} distributions">`
      + `${parts.join('')}</svg></div>`;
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
    markKind();
    chart();
    note();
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

  function pinPayload() {
    const pinnedRuns = entries().filter(entry => selected.has(entry.run) && entry.attempt != null);
    const ids = new Set(pinnedRuns.map(entry => entry.run));
    return {
      runs: pinnedRuns.map(entry => ({run: entry.run, attempt: entry.attempt,
        ...(entry.energy && entry.energy.attempt ? {energy_attempt: entry.energy.attempt} : {})})),
      // Only the per-run overrides travel; a palette-derived colour is the palette's, not the comparison's state.
      colours: Object.fromEntries(Object.entries(colours).filter(([run]) => ids.has(run))),
      annotations: Object.fromEntries(Object.entries(annotations).filter(([run]) => ids.has(run))),
      palette, chart: chartKind,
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
        + 'one to record its runs, attempts, palette, view and numbers.</li>';
      return;
    }
    // The summary already carries the validated payload, so the row's three facts need no second read; Restore reads
    // the record itself, so an older attempt is as readable as the newest published one.
    host.innerHTML = done.slice().reverse().map(task => {
      const inputs = task.payload && typeof task.payload === 'object' ? task.payload : {};
      const count = Array.isArray(inputs.runs) ? inputs.runs.length : '—';
      return `<li><span class="pdc-compare-pinned-id">${cell(attemptOf(task))}</span>`
        + `<span class="pdc-compare-pinned-meta">${cell(count)} runs · ${cell(inputs.chart || '—')} · `
        + `${cell(inputs.palette || '—')}</span>`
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
    if (PALETTE_KEYS.includes(inputs.palette)) palette = inputs.palette;
    if (CHART_KINDS.includes(inputs.chart)) chartKind = inputs.chart;
    colours = inputs.colours && typeof inputs.colours === 'object' ? { ...inputs.colours } : {};
    annotations = inputs.annotations && typeof inputs.annotations === 'object' ? { ...inputs.annotations } : {};
    savePrefs();
    const picker = $('#pdc-compare-palette');
    if (picker) picker.value = palette;
    markKind();
    rail();
    count();
    await fetchCompare({cache: 'no-store'});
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
    $$('#pdc-compare-kinds .pdc-compare-kind').forEach(button => {
      button.addEventListener('click', () => {
        if (!CHART_KINDS.includes(button.dataset.chart)) return;
        chartKind = button.dataset.chart;
        savePrefs();
        markKind();
        chart();
        note();
      });
    });
    //: The chart itself owns two controls: the radial-distribution pair and the typed measured values. Both are view
    //: state, so they are saved with the palette and re-drawn without asking the route again.
    $('#pdc-compare-chart')?.addEventListener('change', event => {
      const pair = event.target.closest('select[data-rdf-pair]');
      if (pair) {
        rdfPair = pair.value;
        savePrefs();
        chart();
        note();
        return;
      }
      const input = event.target.closest('input[data-annotation]');
      if (!input) return;
      const value = input.value.trim() === '' ? null : number(input.value);
      if (value === null) delete annotations[input.dataset.annotation];
      else annotations[input.dataset.annotation] = value;
      savePrefs();
      chart();
      note();
    });
    $('#pdc-compare-png')?.addEventListener('click', exportPng);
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
