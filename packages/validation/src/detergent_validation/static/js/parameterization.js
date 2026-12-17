// Auto Param. and Manual Param.: one saved mapping and one parameterization record, two doors to it.
//
// Auto Param. keeps the automatic builder's read-only initial revision and adds the shared refine module's Fit
// selection. Manual Param. edits the bead mapping through the existing mapping store routes (/api/mappings/context,
// /api/mappings/validate, /api/mappings/drafts, /api/mappings/<file>), edits starting constraint, bond, angle and
// dihedral values seeded from the mapping or a copy of the current Auto initial variant, saves a manual revision
// (POST /api/parameterization/manual), and shares the same refine module (POST /api/bonded-parameterizations with
// base_revision + selection), variants, comparison tables, adopt controls and record.
//
// Imported by main.js through two factories in this one module: createAutoParameterization and
// createManualParameterization. Everything else here is private to the pair.
import { api, cachedApi, fillMoleculeOptions, liveVisible, setText, shortTime, whenLive, invalidateResource }
  from '/static/js/shared.js';
import { mountBondedPlot } from '/static/js/bonded-plot.js';
import { mountOverlay3d } from '/static/js/mapping-ngl.js';
import { createEditor, addBead, removeBead, renameBead } from '/static/js/mapping-state.js';

const AUTO = '__auto__';
const NEW_MAPPING = '__new__';
const DEFAULT_CONSTRAINTS = 10000;
const DEFAULT_TEMPERATURE = 300;
const POLL_MS = 3000;
const KINDS = [['constraints', 'Constraints'], ['bonds', 'Bonds'], ['angles', 'Angles'], ['dihedrals', 'Dihedrals']];
const KIND_ORDER = KINDS.map(([kind]) => kind);
const KIND_LABELS = Object.fromEntries(KINDS);
const KIND_SINGULAR = {constraints: 'constraint', bonds: 'bond', angles: 'angle', dihedrals: 'dihedral'};
const KIND_PLURAL = {constraints: 'constraints', bonds: 'bonds', angles: 'angles', dihedrals: 'dihedrals'};
const SELECTABLE_KINDS = new Set(['constraints', 'bonds', 'angles', 'dihedrals']);
const SOURCE_LABELS = {
  mapping: 'template',
  published: 'published',
  geometry: 'geometry start',
  manual: 'manual',
  'ff_inter': 'ff_inter',
  'fast-forward': 'ff_inter',
  bartender: 'bartender',
  initial: 'initial',
};
const SOURCE_CLASSES = {
  mapping: 'parameterization-tpl',
  published: 'parameterization-pub',
  geometry: 'parameterization-geo',
  manual: 'parameterization-manual',
  'ff_inter': 'parameterization-fit',
  'fast-forward': 'parameterization-fit',
  bartender: 'parameterization-fit',
};

const esc = value => String(value ?? '').replace(/[&<>"']/g, character => (
  {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[character]));
const sourceLabel = source => SOURCE_LABELS[source] || source || '—';
const sourceClass = source => SOURCE_CLASSES[source] || '';
const pad = value => String(value).padStart(2, '0');

function referenceTitle(references) {
  const located = (references || []).filter(item => item && item.path);
  if (!located.length) return '';
  return 'Source:\n' + located.map(item => `${item.path}${item.line != null ? ':' + item.line : ''}`).join('\n');
}

function badge(source, references) {
  const title = referenceTitle(references);
  return `<span class="parameterization-badge ${sourceClass(source)}"${title ? ` title="${esc(title)}"` : ''}>${esc(sourceLabel(source))}</span>`;
}

function formatParameters(kind, parameters) {
  const p = (parameters || []).map(String);
  if (!p.length) return '—';
  if (kind === 'constraints') return `${p[0]} nm`;
  if (kind === 'bonds') return p.length >= 2 ? `${p[0]} nm · k ${p[1]}` : p.join(' ');
  if (kind === 'angles') return p.length >= 2 ? `${p[0]}° · k ${p[1]}` : p.join(' ');
  if (kind === 'dihedrals') {
    if (p.length >= 3) return `${p[0]}° · k ${p[1]} · mult ${p[2]}`;
    if (p.length === 2) return `${p[0]}° · k ${p[1]}`;
  }
  return p.join(' ');
}

function sameNumber(left, right) {
  const a = Number(left), b = Number(right);
  return Number.isFinite(a) && Number.isFinite(b) ? a === b : String(left) === String(right);
}

function sameParameters(first, second) {
  const a = first || [], b = second || [];
  return a.length === b.length && a.every((value, index) => sameNumber(value, b[index]));
}

function deltaText(kind, first, second, hasRefined) {
  if (!hasRefined) return '—';
  if (!first || !second) return first ? 'removed' : (second ? 'added' : '—');
  if (sameParameters(first.parameters, second.parameters)) return '—';
  const a = Number((first.parameters || [])[0]), b = Number((second.parameters || [])[0]);
  if (!Number.isFinite(a) || !Number.isFinite(b) || a === b) return 'changed';
  const difference = b - a;
  const unit = kind === 'constraints' || kind === 'bonds' ? ' nm' : '°';
  const digits = Math.abs(difference) < 0.01 ? 4 : 1;
  return `${difference > 0 ? '+' : ''}${difference.toFixed(digits)}${unit}`;
}

function canonicalBeads(kind, beads) {
  const names = (beads || []).map(String);
  if (kind === 'bonds' || kind === 'constraints') return [...names].sort().join('|');
  const forward = names.join('|');
  const reverse = [...names].reverse().join('|');
  return forward <= reverse ? forward : reverse;
}

function termKey(kind, beads) {
  return `${kind}|${canonicalBeads(kind, beads)}`;
}

function exportNames(mapping) {
  const names = new Map();
  (mapping?.beads || []).forEach((bead, index) => {
    names.set(`B${pad(index + 1)}`, bead.name);
  });
  return names;
}

function beadInfoMap(mapping) {
  const infos = new Map();
  (mapping?.beads || []).forEach((bead, index) => {
    infos.set(`B${pad(index + 1)}`, {name: bead.name || '', type: bead.type || 'Unspecified'});
  });
  return infos;
}

function beadDisplay(name, infos) {
  const info = infos?.get(name);
  return info?.name || name;
}

function beadsText(beads, infos) {
  return (beads || []).map(name => beadDisplay(name, infos)).join('–');
}

function beadsHtml(beads, infos) {
  return esc((beads || []).map(name => {
    const info = infos?.get(name);
    const label = info?.name || name;
    return info?.type ? `${label} (${info.type})` : label;
  }).join('–'));
}

function revisionNumber(value) {
  if (value == null) return null;
  if (typeof value === 'number') return value;
  if (typeof value === 'object' && 'revision' in value) return value.revision;
  return Number(value);
}

function findVariants(record, startingKind = 'initial') {
  const revisions = (record?.revisions || []).slice().sort((a, b) => a.revision - b.revision);
  const isInitial = item => item.is_initial === true || item.engine === 'initial';
  const isManual = item => item.is_manual === true || item.engine === 'manual';
  const isFit = item => item.is_fit === true || item.engine === 'fast-forward' || item.engine === 'bartender';
  const initial = [...revisions].reverse().find(isInitial) || null;
  const manual = [...revisions].reverse().find(isManual) || null;
  const refined = [...revisions].reverse().find(isFit) || null;
  const current = revisionNumber(record?.current);
  const starting = startingKind === 'manual' ? manual : initial;
  return {initial, manual, starting, refined, current, revisions};
}

function beadGeometry(mapping, context) {
  const atoms = new Map(((context?.atoms) || []).map(atom => [Number(atom.id), atom]));
  const legacyAngstrom = !context?.molecule_id && !context?.snapshot;
  const factor = legacyAngstrom ? 0.1 : 1;
  const centres = new Map();
  for (const bead of mapping?.beads || []) {
    if (bead.virtual_site && !(bead.atoms || []).length) continue;
    const points = (bead.atoms || []).map(id => atoms.get(Number(id))?.xyz).filter(Boolean);
    if (points.length) centres.set(bead.name, points[0].map((_, axis) => points.reduce((sum, point) => sum + point[axis], 0) / points.length));
  }
  for (const bead of mapping?.beads || []) {
    if (!bead.virtual_site || centres.has(bead.name)) continue;
    const site = bead.virtual_site;
    const points = (site.parents || []).map(name => centres.get(name)).filter(Boolean);
    if (!points.length) continue;
    if ((site.kind === '3out' || site.function === 4) && points.length === 3) {
      const [first, second, third] = points;
      const [a, b, c] = (site.coefficients || []).map(Number);
      const u = second.map((value, index) => value - first[index]);
      const v = third.map((value, index) => value - first[index]);
      const cross = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
      centres.set(bead.name, first.map((value, index) =>
        value + (a || 0) * u[index] + (b || 0) * v[index] + (c || 0) * cross[index]));
    } else {
      centres.set(bead.name, points[0].map((_, axis) => points.reduce((sum, point) => sum + point[axis], 0) / points.length));
    }
  }
  const physical = new Set((mapping?.beads || []).filter(bead => !bead.virtual_site).map(bead => bead.name));
  let edges = (mapping?.connections || []).map(pair => [...pair]);
  if (!edges.length) {
    const owners = new Map();
    for (const bead of mapping?.beads || []) for (const atomId of bead.atoms || []) owners.set(Number(atomId), bead.name);
    edges = ((context?.bonds) || []).map(edge => (Array.isArray(edge) ? edge : [edge.a, edge.b]))
      .map(([first, second]) => [owners.get(Number(first)), owners.get(Number(second))])
      .filter(([first, second]) => first && second && first !== second && physical.has(first) && physical.has(second));
  }
  return {
    beads: [...centres].map(([name, position]) => {
      const definition = (mapping?.beads || []).find(bead => bead.name === name) || {};
      return {name, position: position.map(value => Number(value) * factor), size: definition.size || 'R',
              type: definition.type || 'Unspecified', virtual_site: definition.virtual_site};
    }),
    edges,
  };
}

function parameterLabels(term) {
  const count = (term.parameters || []).length;
  if (term.kind === 'constraints') return ['Length (nm)'];
  if (term.kind === 'bonds') return ['Length (nm)', 'Force k'];
  if (term.kind === 'angles') return ['Angle (°)', 'Force k'];
  if (term.kind === 'dihedrals') return count >= 3 ? ['Phase (°)', 'Force k', 'Multiplicity'] : ['Phase (°)', 'Force k'];
  return Array.from({length: count}, (_, index) => `Parameter ${index + 1}`);
}

function maxDecimals(term, index) {
  if (index !== 0) return null;
  return term.kind === 'constraints' || term.kind === 'bonds' ? 3 : 1;
}

function integerParameter(term, index) {
  return term.kind === 'dihedrals' && index === 2;
}

function decimalCount(text) {
  const raw = String(text ?? '').trim();
  if (!raw || !/^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(raw)) return null;
  if (/[eE]/.test(raw)) {
    const value = Number(raw);
    if (!Number.isFinite(value)) return null;
    const normalized = String(value);
    if (/[eE]/.test(normalized)) {
      const [mantissa, exponent] = normalized.toLowerCase().split('e');
      const fraction = (mantissa.split('.')[1] || '').length;
      return Math.max(0, fraction - Number(exponent));
    }
    return (normalized.split('.')[1] || '').length;
  }
  const dot = raw.indexOf('.');
  return dot < 0 ? 0 : raw.slice(dot + 1).length;
}

function parameterError(term, index, value) {
  const text = String(value ?? '').trim();
  if (!text) return 'The value is required.';
  const numeric = Number(text);
  if (!Number.isFinite(numeric)) return 'Enter a finite number.';
  const cap = maxDecimals(term, index);
  if (cap !== null) {
    const places = decimalCount(text);
    if (places === null || places > cap) {
      return cap === 3 ? 'Lengths have at most 3 decimal places.' : 'Angles and dihedral phases have at most 1 decimal place.';
    }
  }
  if (integerParameter(term, index)) {
    if (!Number.isInteger(numeric)) return 'The dihedral multiplicity must be a whole number.';
    if (numeric < 1 || numeric > 6) return 'The dihedral multiplicity must be between 1 and 6.';
  }
  return null;
}

function termChanged(term) {
  const parameters = term.parameters || [];
  return parameters.some((value, index) => !sameNumber(value, term.original?.[index] ?? value));
}

function checkboxHtml(term, fitChoices, beadsInfo) {
  if (!SELECTABLE_KINDS.has(term.kind)) {
    return '<span class="parameterization-badge parameterization-lock">fixed</span>';
  }
  const key = termKey(term.kind, term.beads);
  const checked = fitChoices && fitChoices.has(key) ? fitChoices.get(key) : true;
  return `<input type="checkbox" class="fit-checkbox" data-kind="${esc(term.kind)}"${checked ? ' checked' : ''} `
    + `aria-label="Fit ${esc(KIND_SINGULAR[term.kind])} ${esc(beadsText(term.beads, beadsInfo))}">`;
}

/** Four term-kind boxes. `editable` renders one input per parameter and highlights edits against the row's seed. */
function renderTermBoxes(terms, {editable = false, fitChoices = null, beadsInfo = null} = {}) {
  const boxes = [];
  for (const [kind, label] of KINDS) {
    const rows = terms.filter(term => term.kind === kind);
    const body = rows.map(term => {
      const key = termKey(term.kind, term.beads);
      const beadsLabel = beadsHtml(term.beads, beadsInfo);
      const source = editable ? (termChanged(term) ? 'manual' : (term.source || '')) : (term.source || '');
      const sourceHover = editable && termChanged(term) ? '' : referenceTitle(term.references);
      let valueCell;
      if (editable) {
        const labels = parameterLabels(term);
        const inputs = (term.parameters || []).map((value, index) => {
          const changed = !sameNumber(value, term.original?.[index] ?? value);
          const aria = `${beadsText(term.beads, beadsInfo)} ${(labels[index] || `parameter ${index + 1}`).toLowerCase()}`;
          return `<input type="text" class="parameterization-edit-input${changed ? ' parameterization-manual-value' : ''}" `
            + `data-param-index="${index}" value="${esc(value)}" aria-label="${esc(aria)}" inputmode="decimal">`;
        }).join(' ');
        valueCell = `<td class="parameterization-value-cell"><span class="parameterization-value-inputs">${inputs}</span></td>`;
      } else {
        valueCell = `<td class="parameterization-num">${esc(formatParameters(term.kind, term.parameters))}</td>`;
      }
      return `<tr data-term-id="${esc(term.id)}" data-kind="${esc(term.kind)}" data-beads="${esc((term.beads || []).join(' '))}" `
        + `data-term-key="${esc(key)}" data-changed="0">
        <td class="parameterization-num">${beadsLabel}</td>
        ${valueCell}
        <td class="parameterization-source-cell"><span class="parameterization-badge ${sourceClass(source)}" data-source-badge${sourceHover ? ` title="${esc(sourceHover)}"` : ''}>${esc(sourceLabel(source))}</span></td>
        <td class="parameterization-fit-cell">${checkboxHtml(term, fitChoices, beadsInfo)}</td></tr>`;
    }).join('');
    const hint = kind === 'constraints'
      ? '<p class="parameterization-box-hint">Constraints are rigid distances: Fast-Forward can fit a ticked one, BARTENDER leaves them fixed; their values can be edited here.</p>'
      : kind === 'bonds'
        ? '<p class="parameterization-box-hint">Bonds are harmonic springs: a length (nm) and a force constant k.</p>'
        : kind === 'angles'
          ? '<p class="parameterization-box-hint">Angles are harmonic angles: an angle (°) and a force constant k.</p>'
          : '<p class="parameterization-box-hint">Dihedrals carry a phase (°), a force constant k and a multiplicity.</p>';
    boxes.push(`<div class="parameterization-term-box" data-kind-box="${kind}">
      <h4>${esc(label)} <span class="hint">${rows.length} row${rows.length === 1 ? '' : 's'}</span></h4>
      <div class="parameterization-terms-scroll"><table class="parameterization-term-table">
        <thead><tr><th>Beads</th><th>${editable ? 'Parameters' : 'Value'}</th><th>Source</th><th class="parameterization-fit-cell">Fit</th></tr></thead>
        <tbody>${body || `<tr><td colspan="4" class="hint">No ${esc(KIND_PLURAL[kind])} of this kind.</td></tr>`}</tbody>
      </table></div>${editable ? hint : ''}</div>`);
  }
  return boxes.join('');
}

/** The shared refine module: AA ref, engine, Fit selection, job polling, variants, 4 comparison tables and adopt. */
function setupRefine({startingKind, elements, getModel, reloadModel, refreshModels, onSelectionChange}) {
  const state = {engines: [], busy: false, timer: null, job: null, comparison: {total: 0, changed: 0, filter: 'all'}};
  const model = () => getModel();
  const starting = () => {
    const current = model();
    return current?.variants ? current.variants[startingKind] : null;
  };
  const refined = () => model()?.variants?.refined || null;
  const currentNumber = () => model()?.variants?.current ?? null;
  const fitStatus = text => setText(elements.fitStatus, text || '');
  const adoptStatus = text => setText(elements.adoptStatus, text || '');
  const startingLabel = () => startingKind === 'manual' ? 'manual' : 'initial';

  function constraintsFittable() {
    return elements.engine?.value === 'fast-forward';
  }

  function syncConstraintBoxes() {
    if (!elements.termTables) return;
    const allowed = constraintsFittable();
    for (const box of elements.termTables.querySelectorAll('input.fit-checkbox[data-kind="constraints"]')) {
      if (!allowed) {
        if (!box.disabled) box.dataset.remembered = box.checked ? '1' : '0';
        box.checked = false;
      } else if (box.disabled && box.dataset.remembered != null) {
        box.checked = box.dataset.remembered === '1';
      }
      box.disabled = !allowed;
      box.title = allowed ? '' : 'Constraints can only be fit with Fast-Forward';
    }
    updateSummary();
  }

  function updateSummary() {
    if (!elements.termTables) return;
    const allowed = constraintsFittable();
    const counts = {constraints: {checked: 0, total: 0}, bonds: {checked: 0, total: 0},
                    angles: {checked: 0, total: 0}, dihedrals: {checked: 0, total: 0}};
    let constraints = 0, checkedTotal = 0, total = 0;
    for (const row of elements.termTables.querySelectorAll('tbody tr[data-term-id]')) {
      const kind = row.dataset.kind;
      if (!SELECTABLE_KINDS.has(kind)) continue;
      if (kind === 'constraints') {
        constraints += 1;
        if (!allowed) continue;
      }
      counts[kind].total += 1;
      total += 1;
      const box = row.querySelector('input.fit-checkbox');
      if (box && box.checked) { counts[kind].checked += 1; checkedTotal += 1; }
    }
    setText(elements.fitCount, `${checkedTotal} of ${total}`);
    const parts = ['constraints', 'bonds', 'angles', 'dihedrals'].filter(kind => kind !== 'constraints' || allowed).map(kind => {
      const {checked, total: kindTotal} = counts[kind];
      const noun = kindTotal === 1 ? KIND_SINGULAR[kind] : KIND_PLURAL[kind];
      return `${checked} of ${kindTotal} ${noun}`;
    });
    const fixed = allowed ? '' : ` · ${constraints} constraint${constraints === 1 ? ' needs' : 's need'} Fast-Forward`;
    setText(elements.fitKinds, `${parts.join(' · ')}${fixed}`);
  }

  function collectSelection() {
    const selection = [];
    if (!elements.termTables) return selection;
    const allowed = constraintsFittable();
    for (const row of elements.termTables.querySelectorAll('tbody tr[data-term-id]')) {
      const kind = row.dataset.kind;
      if (!SELECTABLE_KINDS.has(kind)) continue;
      if (kind === 'constraints' && !allowed) continue;
      const box = row.querySelector('input.fit-checkbox');
      if (!box || !box.checked || box.disabled) continue;
      const beads = String(row.dataset.beads || '').split(/\s+/).filter(Boolean);
      if (beads.length) selection.push({kind, beads});
    }
    return selection;
  }

  function selectionText(selection, mapping = null) {
    if (!Array.isArray(selection) || !selection.length) return '—';
    const infos = beadInfoMap(mapping);
    const counts = {constraints: 0, bonds: 0, angles: 0, dihedrals: 0};
    for (const item of selection) {
      if (item && item.kind in counts) counts[item.kind] += 1;
    }
    const parts = Object.entries(counts).filter(([, count]) => count > 0)
      .map(([kind, count]) => `${count} ${count === 1 ? KIND_SINGULAR[kind] : KIND_PLURAL[kind]}`);
    const beads = selection.slice(0, 6)
      .map(item => `${KIND_SINGULAR[item.kind] || item.kind} ${beadsText(item.beads, infos)}`)
      .join(', ');
    return `${selection.length} term${selection.length === 1 ? '' : 's'} · ${parts.join(' + ')}`
      + (beads ? ` <span class="hint">(${esc(beads)}${selection.length > 6 ? '…' : ''})</span>` : '');
  }

  function renderVariants() {
    if (!elements.variantStarting || !elements.variantRefined) return;
    const m = model(), s = starting(), r = refined(), current = currentNumber();
    if (!m) {
      elements.variantStarting.innerHTML = `<span class="parameterization-variant-tag">A · ${startingKind} (starting)</span><strong>No model selected.</strong>`;
      elements.variantRefined.innerHTML = `<span class="parameterization-variant-tag">B · refined</span><strong>No model selected.</strong>`;
      elements.variantStarting.classList.remove('parameterization-current');
      elements.variantRefined.classList.remove('parameterization-current');
      return;
    }
    elements.variantStarting.classList.toggle('parameterization-current', !!s && s.revision === current);
    elements.variantRefined.classList.toggle('parameterization-current', !!r && r.revision === current);
    const startTag = startingKind === 'manual'
      ? 'A · manual (starting)'
      : `A · initial (builder v${m.builder_version || '0.1'})`;
    const startHint = startingKind === 'manual'
      ? 'the starting point — saved by hand; never overwritten by a fit'
      : 'the starting point — read-only; never overwritten by a fit';
    elements.variantStarting.innerHTML = `<span class="parameterization-variant-tag">${esc(startTag)}</span>
      <strong>${s ? `Revision ${esc(s.revision)} · ${esc(s.engine_label || s.engine)}` : (startingKind === 'manual' ? 'No manual revision yet.' : 'No initial revision yet.')}</strong>
      <span class="hint">${s ? `${esc(shortTime(s.created_at))}${s.revision === current ? ' · current' : ''} · ${esc(startHint)}`
        : (startingKind === 'manual' ? 'Save a manual variant to create it.' : 'Generate the initial parameterization to create it.')}</span>`;
    const refinedHint = r
      ? `${esc(shortTime(r.created_at))}${r.revision === current ? ' · current' : ''} · refined from the ${esc(startingLabel())} variant`
        + `${r.base_revision != null ? ` (revision ${esc(r.base_revision)})` : ''}`
        + `${Array.isArray(r.selection) ? ` · ${r.selection.length} selected term${r.selection.length === 1 ? '' : 's'} fitted` : ''}`
      : 'Run a fit to compare.';
    elements.variantRefined.innerHTML = `<span class="parameterization-variant-tag">B · refined</span>
      <strong>${r ? `Revision ${esc(r.revision)} · ${esc(r.engine_label || r.engine)}` : 'No refined revision yet.'}</strong>
      <span class="hint">${refinedHint}</span>`;
  }

  function applyFilter(kind) {
    const host = elements.compareHost;
    if (!host) return;
    const rows = [...host.querySelectorAll('tbody tr[data-changed]')];
    let visible = 0;
    for (const row of rows) {
      const show = kind === 'all' || (kind === 'changed' && row.dataset.changed === '1');
      row.hidden = !show;
      if (show) visible += 1;
    }
    state.comparison = {...state.comparison, filter: kind};
    if (elements.termMeta) {
      setText(elements.termMeta, `${visible} of ${state.comparison.total} rows shown · ${state.comparison.changed} changed`);
    }
    for (const button of elements.filters?.querySelectorAll('.parameterization-filter') || []) {
      button.classList.toggle('is-active', button.dataset.filter === kind);
    }
  }

  function renderComparison() {
    const host = elements.compareHost;
    if (!host) return;
    const m = model();
    if (!m) {
      host.innerHTML = '<p class="parameterization-empty">Select a model to compare its revisions.</p>';
      if (elements.termMeta) setText(elements.termMeta, '');
      state.comparison = {total: 0, changed: 0, filter: state.comparison.filter || 'all'};
      return;
    }
    const s = starting(), r = refined(), hasRefined = !!r;
    const aLabel = startingLabel();
    const beadsInfo = beadInfoMap(m.mapping);
    let total = 0, changed = 0;
    const boxes = [];
    for (const [kind, label] of KINDS) {
      const rows = new Map();
      for (const term of (s?.terms || [])) {
        if (term.kind !== kind) continue;
        rows.set(termKey(kind, term.beads), {beads: term.beads, a: term, b: null});
      }
      for (const term of (r?.terms || [])) {
        if (term.kind !== kind) continue;
        const key = termKey(kind, term.beads);
        if (rows.has(key)) rows.get(key).b = term;
        else rows.set(key, {beads: term.beads, a: null, b: term});
      }
      const ordered = [...rows.values()];
      let kindChanged = 0;
      const body = ordered.map(row => {
        const isChanged = hasRefined && (!row.a || !row.b || !sameParameters(row.a.parameters, row.b.parameters));
        if (isChanged) { changed += 1; kindChanged += 1; }
        total += 1;
        const provenance = row.a || row.b;
        return `<tr data-beads="${esc((row.beads || []).join(' '))}" data-changed="${isChanged ? '1' : '0'}">
          <td class="parameterization-num">${beadsHtml(row.beads, beadsInfo)}</td>
          <td class="parameterization-num">${row.a ? esc(formatParameters(kind, row.a.parameters)) : '—'}</td>
          <td class="parameterization-num">${row.b ? esc(formatParameters(kind, row.b.parameters)) : '—'}</td>
          <td class="parameterization-num parameterization-delta">${esc(deltaText(kind, row.a, row.b, hasRefined))}</td>
          <td class="parameterization-source-cell">${badge(provenance?.source, provenance?.references)}</td></tr>`;
      }).join('');
      const meta = `${ordered.length} row${ordered.length === 1 ? '' : 's'}`
        + `${hasRefined ? (kindChanged ? ` · ${kindChanged} changed` : ' · unchanged') : ''}`;
      boxes.push(`<div class="parameterization-term-box" data-kind-box="${kind}">
        <h4>${esc(label)} <span class="hint">${meta}</span></h4>
        <div class="parameterization-terms-scroll"><table class="parameterization-term-table">
          <thead><tr><th>Beads</th><th>A — ${esc(aLabel)}</th><th>B — refined</th><th>Δ</th><th>Origin of A</th></tr></thead>
          <tbody>${body || '<tr><td colspan="5" class="hint">No terms of this kind.</td></tr>'}</tbody>
        </table></div></div>`);
    }
    host.innerHTML = boxes.join('');
    state.comparison = {total, changed, filter: state.comparison.filter || 'all'};
    applyFilter(state.comparison.filter);
  }

  function renderRecord() {
    const host = elements.record;
    if (!host) return;
    const m = model();
    if (!m) {
      host.innerHTML = '<dt>Model</dt><dd>Select a saved model.</dd>';
      if (elements.currentStarting) elements.currentStarting.disabled = true;
      if (elements.currentRefined) elements.currentRefined.disabled = true;
      return;
    }
    const mapping = m.mapping || {};
    const record = m.record || {};
    const {starting: s, refined: r, current, revisions} = m.variants || {};
    const aaReference = r?.aa_reference?.run_id
      || revisions?.map(item => item.aa_reference?.run_id).find(Boolean) || null;
    const edition = r?.aa_reference?.edition;
    const editedCount = s ? (s.terms || []).filter(term => term.source === 'manual').length : 0;
    const rows = [
      ['Molecule', esc(mapping.molecule_id || '—')],
      ['Mapping', `${esc(mapping.name || mapping.file || '—')} <span class="hint">(${esc(mapping.file || '—')})</span>`],
      ['Parameterization', esc(record.name || mapping.parameterization_name || '—')],
      ['Revisions', revisions?.length
        ? revisions.map(item => `rev ${esc(item.revision)} · ${esc(item.engine_label || item.engine)}${item.revision === current ? ' · current' : ''}`).join('<br>')
        : '—'],
      ['Current', current != null ? `revision ${esc(current)}` : '—'],
      ['Starting variant', startingKind === 'manual'
        ? (s ? `revision ${esc(s.revision)} · manual parameterization${editedCount ? ` · ${editedCount} edited term${editedCount === 1 ? '' : 's'}` : ''}` : 'none yet')
        : (s ? `revision ${esc(s.revision)} · builder v${esc(m.builder_version || '0.1')}` : 'none yet')],
      ['Refined', r ? `revision ${esc(r.revision)} · ${esc(r.engine_label || r.engine)}` : 'none yet'],
      ['AA reference', aaReference
        ? `<span class="parameterization-code">${esc(aaReference)}${edition ? ` · edition ${esc(edition)}` : ''}</span>`
        : '—'],
      ['Base revision', r && r.base_revision != null ? `revision ${esc(r.base_revision)}` : '—'],
      ['Fit selection', r ? selectionText(r.selection, mapping) : '—'],
      ['Starting source', startingKind === 'manual'
        ? (s ? `manual${editedCount ? ` · ${editedCount} edited term${editedCount === 1 ? '' : 's'}` : ' · values from the seed'}` : 'none yet')
        : (s ? 'automatic initial parameterization' : 'none yet')],
      ['Builder', `automatic detergent <span class="parameterization-code">v${esc(m.builder_version || '0.1')}</span>`],
      ['Mapping hash', `<span class="parameterization-code">${esc((mapping.mapping_hash || '').slice(0, 12) || '—')}${mapping.mapping_hash ? '…' : ''}</span>`],
    ];
    host.innerHTML = rows.map(([key, value]) => `<dt>${esc(key)}</dt><dd>${value}</dd>`).join('');
    if (elements.currentStarting) elements.currentStarting.disabled = !s || current === s.revision;
    if (elements.currentRefined) elements.currentRefined.disabled = !r || current === r.revision;
  }

  function renderAll() {
    updateSummary();
    renderVariants();
    renderComparison();
    renderRecord();
  }

  function renderJob(job) {
    const host = elements.job;
    if (!host) return;
    if (!job) { host.hidden = true; host.textContent = ''; host.dataset.status = ''; return; }
    host.hidden = false;
    host.dataset.status = job.status || '';
    const detail = job.progress && job.progress.detail ? ` · ${job.progress.detail}` : '';
    const error = job.error ? ` · ${job.error}` : '';
    const label = job.operation === 'reference-measurement' ? 'Reference measurement' : 'Fit job';
    host.textContent = `${label} ${job.id || ''} · ${job.status || 'queued'}${detail}${error}`;
  }

  function stopWatching() {
    if (state.timer) clearTimeout(state.timer);
    state.timer = null;
  }

  whenLive(() => {
    if (state.job && !state.timer) watchJob(state.job);
  });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopWatching();
  });

  function setBusy(busy) {
    state.busy = busy;
    if (elements.fitButton) elements.fitButton.disabled = busy;
    if (elements.attachReference) elements.attachReference.disabled = busy;
  }

  async function onJobEnd(job) {
    setBusy(false);
    const measured = job.operation === 'reference-measurement';
    if (job.status === 'completed') {
      fitStatus(measured
        ? 'The AA reference was measured into a new revision; the terms are unchanged.'
        : 'The fit completed and wrote a refined revision.');
      try { await refreshModels?.(); } catch { /* the reload below reports a read failure */ }
      await reloadModel?.();
    } else {
      fitStatus(`${measured ? 'The reference measurement' : 'The fit'} ${job.status}: ${job.error || 'see the job log'}`);
    }
  }

  function watchJob(job) {
    if (!job || job.__ended) return;
    const delay = Number(window.__parameterizationPollMs) || POLL_MS;
    if (job.status !== 'queued' && job.status !== 'running') {
      state.job = null;
      stopWatching();
      onJobEnd(job);
      return;
    }
    state.job = job;
    stopWatching();
    if (!liveVisible()) return;
    state.timer = setTimeout(async () => {
      state.timer = null;
      if (!liveVisible()) return;
      try {
        const answer = await api('/api/bonded-parameterizations/jobs?job_id=' + encodeURIComponent(job.id));
        const latest = (answer.jobs || []).find(item => item.id === job.id) || (answer.jobs || [])[0] || job;
        renderJob(latest);
        if (latest.status === 'queued' || latest.status === 'running') {
          watchJob(latest);
        } else {
          state.job = null;
          await onJobEnd(latest);
        }
      } catch (error) {
        state.job = null;
        renderJob({...job, status: 'failed', error: error.message});
        setBusy(false);
        fitStatus(`The fit job could not be read: ${error.message}`);
      }
    }, delay);
  }

  async function refreshReferences() {
    if (!elements.reference) return;
    const previous = elements.reference.value;
    elements.reference.replaceChildren();
    const m = model();
    if (!m) { elements.reference.append(new Option('Select a model first', '')); return; }
    const moleculeId = m.mapping?.molecule_id;
    try {
      const query = moleculeId ? '?molecule_id=' + encodeURIComponent(moleculeId) : '';
      const answer = await cachedApi('/api/references' + query, {maxAge: 10000});
      const references = answer?.references || [];
      elements.reference.replaceChildren();
      if (!references.length) {
        elements.reference.append(new Option(answer?.unavailable?.[0]?.reason || 'No completed AA-only run is available to fit against.', ''));
        return;
      }
      elements.reference.append(new Option('Choose an AA reference…', ''));
      for (const reference of references) {
        elements.reference.append(new Option(`${reference.label || reference.id} · ${reference.id}`, reference.id));
      }
      if (previous && [...elements.reference.options].some(option => option.value === previous)) elements.reference.value = previous;
      else if (references.length === 1) elements.reference.value = references[0].id;
    } catch (error) {
      elements.reference.replaceChildren(new Option('The AA reference list could not be read', ''));
      fitStatus(`The AA reference list could not be read: ${error.message}`);
    }
  }

  async function refreshEngines() {
    try {
      const answer = await api('/api/bonded-parameterizations/engines');
      state.engines = answer?.engines || [];
    } catch { state.engines = []; }
    if (!elements.engine) return;
    const previous = elements.engine.value;
    elements.engine.replaceChildren(...state.engines.map(item => new Option(item.label || item.value, item.value)));
    if (!state.engines.length) elements.engine.append(new Option('No fit engine available', ''));
    else if (previous && [...elements.engine.options].some(option => option.value === previous)) elements.engine.value = previous;
    syncConstraintBoxes();
  }

  async function refine() {
    if (state.busy || !model()) { fitStatus('Select a saved model first.'); return; }
    const engine = elements.engine?.value;
    const reference = elements.reference?.value;
    if (!engine) { fitStatus('Choose a fit engine first.'); return; }
    const chosen = state.engines.find(item => item.value === engine);
    if (!reference) { fitStatus('Choose an AA reference: this engine fits to its ensemble.'); return; }
    const s = starting();
    if (!s) {
      fitStatus(startingKind === 'manual'
        ? 'No manual variant yet: save a manual variant in step 1 before refining.'
        : 'No initial variant yet: generate the initial parameterization before refining.');
      return;
    }
    const selection = collectSelection();
    if (!selection.length) {
      fitStatus(engine === 'fast-forward'
        ? 'No terms are ticked to fit: tick at least one constraint, bond, angle or dihedral in step 1.'
        : 'No terms are ticked to fit: tick at least one bond, angle or dihedral in step 1.');
      return;
    }
    if (engine !== 'fast-forward' && selection.some(item => item.kind === 'constraints')) {
      fitStatus('Constraints can only be fit with Fast-Forward: untick them or choose Fast-Forward.');
      return;
    }
    const body = {
      mapping: model().mapping,
      engine,
      options: {constraints_threshold: DEFAULT_CONSTRAINTS, temperature_k: DEFAULT_TEMPERATURE, torsion_model: 'legacy'},
      aa_reference: reference,
      base_revision: s.revision,
      selection,
    };
    setBusy(true);
    fitStatus(`Queueing a ${chosen?.label || engine} fit of ${model().mapping?.name || model().mapping?.file || 'the model'}…`);
    try {
      let job;
      try {
        job = await api('/api/bonded-parameterizations', {
          method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body), timeoutMs: 120000,
        });
      } catch (error) {
        if (error.status === 409 && error.existing) {
          throw new Error(`A parameterization is already stored under the name "${error.existing}" for a different model. Choose another mapping name or model.`);
        }
        throw error;
      }
      fitStatus('');
      renderJob(job);
      watchJob(job);
    } catch (error) {
      setBusy(false);
      fitStatus(`The fit was not queued: ${error.message}`);
    }
  }

  async function attachReference() {
    if (state.busy || !model()) { fitStatus('Select a saved model first.'); return; }
    const reference = elements.reference?.value;
    if (!reference) { fitStatus('Choose an AA reference to measure.'); return; }
    const s = starting();
    if (!s) {
      fitStatus(startingKind === 'manual'
        ? 'No manual variant yet: save a manual variant in step 1 before measuring a reference.'
        : 'No initial variant yet: generate the initial parameterization before measuring a reference.');
      return;
    }
    if (s.aa_reference?.run_id && !s.reference_measurement) {
      fitStatus('This revision already records an AA reference from a fit; measure an unfitted revision instead.');
      return;
    }
    setBusy(true);
    fitStatus(`Measuring AA reference ${reference} without changing the terms…`);
    try {
      let job;
      try {
        job = await api('/api/bonded-parameterizations/reference', {
          method: 'POST', headers: {'Content-Type': 'application/json'},
          body: JSON.stringify({mapping: model().mapping, base_revision: s.revision, aa_reference: reference}),
          timeoutMs: 120000,
        });
      } catch (error) {
        throw error;
      }
      fitStatus('');
      renderJob(job);
      watchJob(job);
    } catch (error) {
      setBusy(false);
      fitStatus(`The AA reference was not measured: ${error.message}`);
    }
  }

  async function makeCurrent(which) {
    const m = model();
    if (!m) return;
    const variant = which === 'starting' ? starting() : refined();
    if (!variant) {
      const label = which === 'starting' ? startingLabel() : 'refined';
      adoptStatus(`There is no ${label} revision to make current.`);
      return;
    }
    const name = m.record?.name || m.mapping?.parameterization_name;
    if (!name) { adoptStatus('This model has no parameterization record.'); return; }
    adoptStatus(`Making revision ${variant.revision} current…`);
    try {
      await api('/api/bonded-parameterizations/' + encodeURIComponent(name), {
        method: 'PATCH', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({confirm: true, current: variant.revision}),
      });
      adoptStatus(`Revision ${variant.revision} is now current; runs consume it.`);
      try { await refreshModels?.(); } catch { /* the reload below reports a read failure */ }
      await reloadModel?.();
    } catch (error) {
      adoptStatus(`Revision ${variant.revision} was not made current: ${error.message}`);
    }
  }

  async function adoptLiveJob() {
    const m = model();
    if (!m) { setBusy(false); renderJob(null); return; }
    let liveJob = null;
    try {
      const answer = await api('/api/bonded-parameterizations/jobs?name='
        + encodeURIComponent(m.record?.name || m.mapping?.parameterization_name || ''));
      liveJob = (answer.jobs || []).find(item => item.status === 'queued' || item.status === 'running') || null;
    } catch { liveJob = null; }
    if (liveJob) { setBusy(true); renderJob(liveJob); watchJob(liveJob); }
    else { setBusy(false); renderJob(null); }
  }

  function wire() {
    elements.fitButton?.addEventListener('click', refine);
    elements.attachReference?.addEventListener('click', attachReference);
    elements.engine?.addEventListener('change', syncConstraintBoxes);
    elements.currentStarting?.addEventListener('click', () => makeCurrent('starting'));
    elements.currentRefined?.addEventListener('click', () => makeCurrent('refined'));
    elements.selectAll?.addEventListener('click', () => {
      if (!elements.termTables) return;
      for (const box of elements.termTables.querySelectorAll('input.fit-checkbox')) box.checked = !box.disabled;
      updateSummary();
      onSelectionChange?.();
    });
    elements.termTables?.addEventListener('change', event => {
      if (!event.target.matches?.('input.fit-checkbox')) return;
      updateSummary();
      onSelectionChange?.();
    });
    elements.filters?.addEventListener('click', event => {
      const button = event.target.closest('.parameterization-filter');
      if (!button) return;
      applyFilter(button.dataset.filter);
    });
  }

  function reset() {
    stopWatching();
    state.job = null;
    setBusy(false);
    if (elements.fitButton) elements.fitButton.disabled = true;
    if (elements.attachReference) elements.attachReference.disabled = true;
    fitStatus('');
    adoptStatus('');
    renderJob(null);
    state.comparison = {total: 0, changed: 0, filter: 'all'};
    renderAll();
  }

  return {wire, refreshReferences, refreshEngines, renderAll, updateSummary, syncConstraintBoxes, adoptLiveJob, reset};
}

// --- Auto Param. -------------------------------------------------------------------------------------------

export function createAutoParameterization() {
  let wired = false;
  let refineController = null;
  let models = [];
  let selected = null;
  let structure = null;
  let overlay = null;
  let overlayMolecule = null;
  let plot = null;
  let loadToken = 0;
  let lastFitFile = null;
  const fitChoices = new Map();
  const referenceCache = new Map();

  const modelSelect = () => document.getElementById('parameterization-model');
  const moleculeSelect = () => document.getElementById('parameterization-molecule');
  const status = text => setText(document.getElementById('parameterization-status'), text || '');

  async function loadStructure(moleculeId) {
    if (!moleculeId) return null;
    if (referenceCache.has(moleculeId)) return referenceCache.get(moleculeId);
    const payload = await cachedApi('/api/mappings/context?molecule_id=' + encodeURIComponent(moleculeId), {maxAge: 60000});
    const answer = payload?.molecule || payload?.context || null;
    if (answer) referenceCache.set(moleculeId, answer);
    return answer;
  }

  async function ensureOverlay(mapping) {
    const host = document.getElementById('parameterization-overlay');
    const moleculeId = mapping?.molecule_id;
    if (!host || !moleculeId) return null;
    const context = await loadStructure(moleculeId);
    if (!context) return null;
    if (overlay && overlayMolecule === moleculeId) {
      await overlay.update(mapping);
      return context;
    }
    if (overlay) overlay.destroy();
    overlay = null;
    overlayMolecule = moleculeId;
    host.replaceChildren();
    try {
      overlay = await mountOverlay3d(host, context);
      if (overlay.setLabels) overlay.setLabels(false);
      await overlay.update(mapping);
    } catch (error) {
      overlay = null;
      setText(host, `The mapped shape could not be drawn: ${error.message}`);
    }
    return context;
  }

  function clearDisplay() {
    selected = null;
    structure = null;
    if (overlay) { overlay.destroy(); overlay = null; overlayMolecule = null; }
    const host = document.getElementById('parameterization-overlay');
    if (host) host.replaceChildren();
    renderRecipe(null);
    renderInitial(null);
    renderPlot(null);
    renderStats(null);
    refineController?.reset();
    const ref = document.getElementById('parameterization-reference');
    if (ref) ref.replaceChildren(new Option('Select a model first', ''));
    setText(document.getElementById('parameterization-state'), 'No saved model selected');
    const state = document.getElementById('parameterization-state');
    if (state) state.dataset.status = 'blocked';
  }

  function renderRecipe(recipe) {
    const host = document.getElementById('parameterization-recipe');
    if (!host) return;
    if (!recipe) { host.innerHTML = '<dt>Recipe</dt><dd>Select a model, or generate the automatic one from the molecule.</dd>'; return; }
    const rings = Number(recipe.rings) || 0;
    const groups = (recipe.tail_groups || []).map(String).join(' + ') || recipe.tail_rule || '—';
    const tail = recipe.tail_length ? `C${recipe.tail_length} → ${groups}` : '—';
    host.innerHTML = `
      <dt>Family</dt><dd>${esc(recipe.family || 'Unresolved')}</dd>
      <dt>Head</dt><dd>${rings} sugar ring${rings === 1 ? '' : 's'}</dd>
      <dt>Tail</dt><dd>${esc(tail)}</dd>
      <dt>Chains</dt><dd>${esc(recipe.chains ?? '—')}</dd>
      <dt>Builder</dt><dd>automatic detergent <span class="parameterization-code">v0.1</span></dd>`;
  }

  function renderStats(model) {
    const state = document.getElementById('parameterization-state');
    if (!model) {
      if (state) state.dataset.status = 'blocked';
      setText(document.getElementById('parameterization-stat-family'), '—');
      setText(document.getElementById('parameterization-stat-beads'), '—');
      setText(document.getElementById('parameterization-stat-terms'), '—');
      setText(document.getElementById('parameterization-stat-current'), '—');
      return;
    }
    const {initial, refined, current, revisions} = model.variants;
    const recipe = model.recipe || {};
    setText(document.getElementById('parameterization-stat-family'), recipe.family || '—');
    setText(document.getElementById('parameterization-stat-beads'), String((model.mapping?.beads || []).length || '—'));
    setText(document.getElementById('parameterization-stat-terms'),
      initial ? String((initial.terms || []).filter(term => KIND_ORDER.includes(term.kind)).length) : '—');
    const currentRev = revisions.find(item => item.revision === current) || null;
    setText(document.getElementById('parameterization-stat-current'),
      currentRev ? `rev ${currentRev.revision} · ${currentRev.engine_label || currentRev.engine}` : '—');
    if (state) {
      state.dataset.status = revisions.length ? 'completed' : 'blocked';
      setText(state, revisions.length
        ? (currentRev && initial && currentRev.revision === initial.revision
          ? `Auto Param. · initial parameterization · builder v0.1 · rev ${currentRev.revision}`
          : currentRev ? `Auto Param. · refined · rev ${currentRev.revision}` : 'Auto Param. · mapping only')
        : 'Auto Param. · mapping only · no parameterization');
    }
  }

  function sourceSummary(terms) {
    const counts = new Map();
    for (const term of terms) {
      const label = sourceLabel(term.source);
      counts.set(label, (counts.get(label) || 0) + 1);
    }
    return [...counts].map(([label, count]) => `${count} ${label}`).join(' · ');
  }

  function syncFitChoices() {
    const host = document.getElementById('parameterization-initial-terms');
    if (!host) return;
    for (const row of host.querySelectorAll('tbody tr[data-term-id]')) {
      const box = row.querySelector('input.fit-checkbox');
      if (box) fitChoices.set(row.dataset.termKey, box.checked);
    }
  }

  function renderInitial(model) {
    const host = document.getElementById('parameterization-initial-terms');
    const meta = document.getElementById('parameterization-initial-meta');
    const beadHost = document.getElementById('parameterization-beads');
    if (!host || !meta || !beadHost) return;
    if (!model) {
      host.innerHTML = '<p class="parameterization-empty">Select a saved model, or generate the automatic mapping and initial parameterization from the molecule.</p>';
      meta.textContent = '';
      beadHost.innerHTML = '';
      refineController?.updateSummary();
      return;
    }
    const initial = model.variants.initial;
    const mapping = model.mapping || {};
    const terms = initial ? (initial.terms || []).filter(term => KIND_ORDER.includes(term.kind)) : [];
    if (!terms.length) {
      host.innerHTML = '<p class="parameterization-empty">This model has no initial parameterization yet. Use “Generate initial parameterization”.</p>';
      meta.textContent = 'No initial revision';
    } else {
      terms.sort((a, b) => KIND_ORDER.indexOf(a.kind) - KIND_ORDER.indexOf(b.kind));
      host.innerHTML = renderTermBoxes(terms, {editable: false, fitChoices, beadsInfo: beadInfoMap(mapping)});
      meta.textContent = `${terms.length} terms · rev ${initial.revision} · ${sourceSummary(terms)}`;
    }
    const names = exportNames(mapping);
    beadHost.innerHTML = `<table class="parameterization-term-table parameterization-beads-table">
      <thead><tr><th>Bead</th><th>Type</th><th>Atoms</th></tr></thead>
      <tbody>${(mapping.beads || []).map((bead, index) => {
        const exportName = `B${pad(index + 1)}`;
        const atoms = bead.virtual_site
          ? `virtual site · ${(bead.virtual_site.parents || []).map(name => names.get(name) || name).join(' ')}`
          : (bead.atoms || []).join(' ');
        return `<tr data-bead="${esc(exportName)}"><td class="parameterization-num">${esc(bead.name || exportName)}</td>
          <td>${esc(bead.type || '—')}</td><td class="parameterization-num">${esc(atoms)}</td></tr>`;
      }).join('')}</tbody></table>`;
    refineController?.syncConstraintBoxes?.();
    refineController?.updateSummary();
  }

  function renderPlot(model) {
    const statusHost = document.getElementById('parameterization-plot-status');
    const host = document.getElementById('parameterization-plot');
    if (!plot || !host) return;
    if (!model || !model.variants.initial) {
      host.hidden = true;
      if (statusHost) setText(statusHost, 'Generate the initial parameterization to draw bonds and angles.');
      return;
    }
    host.hidden = false;
    const geometry = beadGeometry(model.mapping, structure);
    const aliases = exportNames(model.mapping);
    const terms = (model.variants.initial.terms || [])
      .filter(term => KIND_ORDER.includes(term.kind))
      .map(term => ({id: term.id, kind: term.kind, beads: term.beads, function: term.function, parameters: term.parameters}));
    plot.render({beads: geometry.beads, edges: geometry.edges, terms, selectedBeads: [], selectedTermId: '',
                 beadAliases: aliases});
    plot.resize();
    if (statusHost) setText(statusHost, `Initial parameterization · rev ${model.variants.initial.revision} · bonds, constraints and angle arcs on the mapped beads.`);
  }

  async function refreshReferences() {
    await refineController?.refreshReferences();
  }

  async function refreshEngines() {
    await refineController?.refreshEngines();
  }

  async function refreshModels(keepSelection = false) {
    const answer = await api('/api/parameterization/models');
    models = answer.models || [];
    const previous = keepSelection ? modelSelect()?.value : null;
    renderModelOptions(previous);
  }

  function renderModelOptions(preferred = null) {
    const select = modelSelect();
    if (!select) return;
    const molecule = moleculeSelect()?.value || '';
    const saved = models.filter(model => !molecule || model.molecule_id === molecule);
    const options = [new Option('New automatic mapping · builder v0.1', AUTO)];
    for (const model of saved) {
      const current = model.current ? ` · rev ${model.current.revision} · ${model.current.engine_label || model.current.engine}` : ' · no parameterization';
      options.push(new Option(`${model.name}${current}`, model.file));
    }
    select.replaceChildren(...options);
    const has = value => [...select.options].some(option => option.value === value);
    if (has(preferred)) select.value = preferred;
    else if (saved.length) select.value = saved[0].file;
    else select.value = AUTO;
  }

  async function loadModel(file) {
    const token = ++loadToken;
    if (!file || file === AUTO) { clearDisplay(); status('The automatic mapping will be built when you generate the initial parameterization.'); return; }
    status('Reading the saved model…');
    let model;
    try {
      model = await api('/api/parameterization/model/' + encodeURIComponent(file));
    } catch (error) {
      if (token !== loadToken) return;
      clearDisplay();
      status(`The model could not be read: ${error.message}`);
      return;
    }
    if (token !== loadToken) return;
    selected = model;
    selected.variants = findVariants(model.record || {}, 'initial');
    if (file !== lastFitFile) { fitChoices.clear(); lastFitFile = file; }
    status('');
    try {
      structure = await ensureOverlay(model.mapping);
    } catch (error) {
      structure = null;
      status(`The mapped shape could not be read: ${error.message}`);
    }
    if (token !== loadToken) return;
    renderRecipe(model.recipe);
    renderInitial(model);
    renderPlot(model);
    renderStats(model);
    refineController?.renderAll();
    await Promise.all([refreshReferences(), refreshEngines()]);
    if (token !== loadToken) return;
    await refineController?.adoptLiveJob();
  }

  async function generate() {
    const molecule = moleculeSelect()?.value;
    if (!molecule) { status('Choose a molecule first.'); return; }
    const chosen = modelSelect()?.value;
    const body = {molecule_id: molecule};
    if (chosen && chosen !== AUTO) body.mapping_file = chosen;
    const button = document.getElementById('parameterization-generate');
    if (button) button.disabled = true;
    status('Building the initial parameterization (builder v0.1)…');
    try {
      const answer = await api('/api/parameterization/initial', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body), timeoutMs: 120000,
      });
      const file = answer.file;
      models = (await api('/api/parameterization/models')).models || [];
      fitChoices.clear();
      lastFitFile = file;
      renderModelOptions(file);
      await loadModel(file);
      status(`Initial parameterization written for ${answer.model?.mapping?.name || file} (builder v0.1).`);
    } catch (error) {
      status(`The initial parameterization was not written: ${error.message}`);
    } finally {
      if (button) button.disabled = false;
    }
  }

  function initRefine() {
    refineController = setupRefine({
      startingKind: 'initial',
      elements: {
        reference: document.getElementById('parameterization-reference'),
        engine: document.getElementById('parameterization-engine'),
        fitButton: document.getElementById('parameterization-fit'),
        attachReference: document.getElementById('parameterization-attach-reference'),
        fitStatus: document.getElementById('parameterization-fit-status'),
        job: document.getElementById('parameterization-job'),
        fitSummary: document.getElementById('parameterization-fit-summary'),
        fitCount: document.getElementById('parameterization-fit-count'),
        fitKinds: document.getElementById('parameterization-fit-kinds'),
        selectAll: document.getElementById('parameterization-select-all'),
        variantStarting: document.getElementById('parameterization-variant-initial'),
        variantRefined: document.getElementById('parameterization-variant-refined'),
        filters: document.getElementById('parameterization-filters'),
        termMeta: document.getElementById('parameterization-term-meta'),
        compareHost: document.getElementById('parameterization-term-tables'),
        termTables: document.getElementById('parameterization-initial-terms'),
        currentStarting: document.getElementById('parameterization-current-initial'),
        currentRefined: document.getElementById('parameterization-current-refined'),
        adoptStatus: document.getElementById('parameterization-adopt-status'),
        record: document.getElementById('parameterization-record'),
      },
      getModel: () => selected,
      refreshModels: () => refreshModels(true),
      reloadModel: () => loadModel(modelSelect()?.value),
      onSelectionChange: syncFitChoices,
    });
  }

  function wire() {
    if (wired) return;
    wired = true;
    refineController.wire();
    moleculeSelect()?.addEventListener('change', async () => {
      renderModelOptions();
      await loadModel(modelSelect()?.value);
    });
    modelSelect()?.addEventListener('change', () => loadModel(modelSelect()?.value));
    document.getElementById('parameterization-generate')?.addEventListener('click', generate);

    document.getElementById('parameterization-beads')?.addEventListener('click', event => {
      const row = event.target.closest('tr[data-bead]');
      if (!row) return;
      row.classList.toggle('parameterization-bead-hit');
      const litBeads = new Set([...document.querySelectorAll('#parameterization-beads tr.parameterization-bead-hit')]
        .map(item => item.dataset.bead));
      for (const selector of ['#parameterization-initial-terms', '#parameterization-term-tables']) {
        for (const termRow of document.querySelectorAll(selector + ' tr[data-beads]')) {
          const names = String(termRow.dataset.beads || '').split(' ');
          termRow.classList.toggle('parameterization-lit', names.some(name => litBeads.has(name)));
        }
      }
    });
    const selectTerm = event => {
      if (event.target.closest('input, select, button, label')) return;
      const row = event.target.closest('tr[data-beads]');
      if (!row) return;
      const names = String(row.dataset.beads || '').split(' ');
      const was = row.classList.contains('parameterization-selected');
      for (const other of document.querySelectorAll('#parameterization-initial-terms tr.parameterization-selected, #parameterization-term-tables tr.parameterization-selected')) {
        other.classList.remove('parameterization-selected');
      }
      for (const beadRow of document.querySelectorAll('#parameterization-beads tr[data-bead]')) {
        beadRow.classList.toggle('parameterization-bead-hit', !was && names.includes(beadRow.dataset.bead));
      }
      if (!was) row.classList.add('parameterization-selected');
    };
    document.getElementById('parameterization-initial-terms')?.addEventListener('click', selectTerm);
    document.getElementById('parameterization-term-tables')?.addEventListener('click', selectTerm);
  }

  function ensurePlot() {
    if (plot) return;
    const host = document.getElementById('parameterization-plot');
    if (!host) return;
    plot = mountBondedPlot(host, {
      uirevision: 'parameterization-panel',
      onPlotError: text => setText(document.getElementById('parameterization-plot-status'), text),
    });
  }

  async function mount() {
    const root = document.getElementById('parameterization');
    if (!root) return;
    if (!wired) { initRefine(); wire(); }
    ensurePlot();
    try {
      await fillMoleculeOptions(moleculeSelect(), {preferred: 'OM'});
    } catch { /* the select keeps its empty state; the builder will say why */ }
    try {
      const answer = await api('/api/parameterization/models');
      models = answer.models || [];
    } catch (error) {
      models = [];
      status(`The saved models could not be read: ${error.message}`);
    }
    const moleculeIds = [...(moleculeSelect()?.options || [])].map(option => option.value);
    const preferred = (moleculeIds.includes('OM') ? 'OM' : null)
      || models.find(model => moleculeIds.includes(model.molecule_id))?.molecule_id
      || moleculeIds[0] || '';
    if (preferred && moleculeSelect().value !== preferred) moleculeSelect().value = preferred;
    renderModelOptions();
    let chosen = modelSelect()?.value;
    if (chosen === AUTO && models.some(model => model.molecule_id === moleculeSelect().value)) {
      chosen = models.find(model => model.molecule_id === moleculeSelect().value).file;
      modelSelect().value = chosen;
    }
    await loadModel(chosen);
  }

  return {mount};
}

// --- Manual Param. -----------------------------------------------------------------------------------------

export function createManualParameterization() {
  let wired = false;
  let refineController = null;
  let models = [];
  let selectedModel = null;
  let selectedFile = null;
  let context = null;
  let beadTypes = [];
  let editor = null;
  let editorOverlay = null;
  let overlayMolecule = null;
  let plot = null;
  let plotTimer = null;
  let mappingToken = 0;
  let seedToken = 0;
  let validationToken = 0;
  let derivedToken = 0;
  let validationResult = null;
  let mappingDirty = false;
  let mappingMessage = '';
  let termRows = [];
  let manualBase = {source: 'mapping', revision: null};
  let lastFitFile = null;
  const fitChoices = new Map();

  const moleculeSelect = () => document.getElementById('manual-molecule');
  const mappingSelect = () => document.getElementById('manual-mapping');
  const seedSelect = () => document.getElementById('manual-start-source');
  const saveStatus = () => document.getElementById('manual-save-status');
  const seedStatus = () => document.getElementById('manual-seed-status');
  const termsStatus = () => document.getElementById('manual-terms-status');
  const setMappingMessage = message => { mappingMessage = message || ''; renderMappingStatus(); };
  const setSeedStatus = message => setText(seedStatus(), message || '');
  const setTermsStatus = message => setText(termsStatus(), message || '');

  function renderMappingStatus() {
    const host = document.getElementById('manual-mapping-status');
    if (!host) return;
    let text = mappingMessage;
    if (!text) {
      if (!editor) text = 'Choose a molecule and mapping to begin.';
      else if (mappingDirty) text = 'Unsaved mapping edits — save the mapping separately; starting values follow the saved mapping.';
      else if (!selectedFile) text = 'New local mapping draft — save it to load starting values.';
      else text = `Editing saved mapping ${selectedFile}.`;
    }
    setText(host, text);
  }

  function renderStateBadge() {
    const state = document.getElementById('manual-state');
    if (!state) return;
    const molecule = moleculeSelect()?.value || '';
    if (!editor) {
      state.dataset.status = 'blocked';
      setText(state, molecule ? `${molecule} · no mapping loaded` : 'Reading saved mappings…');
      return;
    }
    if (mappingDirty) {
      state.dataset.status = 'blocked';
      setText(state, `${molecule} · unsaved mapping edits`);
      return;
    }
    const manual = selectedModel?.variants?.manual;
    if (manual) {
      state.dataset.status = 'completed';
      setText(state, `Manual Param. · manual rev ${manual.revision}`);
    } else {
      state.dataset.status = 'blocked';
      setText(state, `${molecule} · mapping only · no manual revision`);
    }
  }

  function rowsFromTerms(terms) {
    const rows = [];
    for (const term of terms || []) {
      if (!KIND_ORDER.includes(term.kind)) continue;
      const parameters = (term.parameters || []).map(String);
      rows.push({
        id: term.id,
        kind: term.kind,
        beads: (term.beads || []).map(String),
        function: term.function,
        parameters,
        original: [...parameters],
        source: term.source || null,
        references: term.references || [],
      });
    }
    return rows;
  }

  function adoptTermsFromRevision(revision) {
    termRows = revision && Array.isArray(revision.terms) ? rowsFromTerms(revision.terms) : [];
  }

  function syncFitChoices() {
    const host = document.getElementById('manual-term-tables');
    if (!host) return;
    for (const row of host.querySelectorAll('tbody tr[data-term-id]')) {
      const box = row.querySelector('input.fit-checkbox');
      if (box) fitChoices.set(row.dataset.termKey, box.checked);
    }
  }

  function updateTermRowUI(row, term) {
    if (!row || !term) return;
    const changed = termChanged(term);
    const source = changed ? 'manual' : (term.source || '');
    const badgeEl = row.querySelector('[data-source-badge]');
    if (badgeEl) {
      badgeEl.className = `parameterization-badge ${sourceClass(source)}`;
      badgeEl.textContent = sourceLabel(source);
    }
    for (const input of row.querySelectorAll('input.parameterization-edit-input')) {
      const index = Number(input.dataset.paramIndex);
      const differs = !sameNumber(input.value, term.original?.[index] ?? input.value);
      input.classList.toggle('parameterization-manual-value', differs);
    }
  }

  function renderTermTables() {
    const host = document.getElementById('manual-term-tables');
    if (!host) return;
    if (!termRows.length) {
      host.innerHTML = `<p class="parameterization-empty">${selectedFile
        ? 'Load starting values from the mapping seed or the current Auto initial variant.'
        : 'Save the mapping to load starting values.'}</p>`;
      refineController?.updateSummary();
      return;
    }
    host.innerHTML = renderTermBoxes(termRows, {editable: true, fitChoices, beadsInfo: beadInfoMap(editor?.candidate || selectedModel?.mapping)});
    refineController?.syncConstraintBoxes?.();
    refineController?.updateSummary();
  }

  function renderRefreshTerms() {
    renderTermTables();
    renderManualPlot();
  }

  function termForRow(row) {
    return row ? termRows.find(term => term.id === row.dataset.termId) || null : null;
  }

  function validateTermRow(row, term) {
    let firstError = null;
    for (const input of row.querySelectorAll('input.parameterization-edit-input')) {
      const index = Number(input.dataset.paramIndex);
      const error = parameterError(term, index, input.value);
      input.classList.toggle('parameterization-invalid', !!error);
      input.setAttribute('aria-invalid', error ? 'true' : 'false');
      if (error && !firstError) firstError = `${beadsText(term.beads, beadInfoMap(editor?.candidate || selectedModel?.mapping))}: ${error}`;
    }
    return firstError;
  }

  function validateAllTerms() {
    const host = document.getElementById('manual-term-tables');
    if (!host) return null;
    let firstError = null;
    for (const row of host.querySelectorAll('tbody tr[data-term-id]')) {
      const term = termForRow(row);
      if (!term) continue;
      const error = validateTermRow(row, term);
      if (error && !firstError) firstError = error;
    }
    return firstError;
  }

  async function onTermInput(event) {
    const input = event.target.closest('input.parameterization-edit-input');
    if (!input) return;
    const row = input.closest('tr[data-term-id]');
    const term = termForRow(row);
    if (!term) return;
    const index = Number(input.dataset.paramIndex);
    if (!Number.isInteger(index) || index < 0 || index >= term.parameters.length) return;
    term.parameters[index] = input.value;
    updateTermRowUI(row, term);
    const error = validateAllTerms();
    setTermsStatus(error || '');
  }

  function renderBeadRows() {
    const tbody = document.getElementById('manual-beads');
    if (!tbody) return;
    tbody.replaceChildren();
    if (!editor) return;
    for (const [index, bead] of (editor.candidate.beads || []).entries()) {
      const row = document.createElement('tr');
      row.dataset.bead = bead.name;
      const chosen = editor.selectedBead === bead.name;
      row.classList.toggle('parameterization-selected', chosen);
      row.setAttribute('aria-selected', String(chosen));
      row.addEventListener('click', event => {
        if (event.target.closest('input, select, button, label')) return;
        selectManualBead(bead.name);
      });
      const fields = ['name', 'size', 'type', 'atoms'];
      for (const field of fields) {
        const cell = document.createElement('td');
        const input = field === 'size' || field === 'type' ? document.createElement('select') : document.createElement('input');
        input.dataset.beadField = field;
        input.setAttribute('aria-label', `Bead ${index + 1} ${field}`);
        if (field === 'size') {
          for (const size of ['R', 'S', 'T']) input.append(new Option(size, size));
          input.value = bead.size || 'S';
        }
        if (field === 'type') {
          input.append(new Option('Choose type', ''));
          for (const item of beadTypes || []) input.append(new Option(item.type, item.type));
          if (bead.type && ![...input.options].some(option => option.value === bead.type)) {
            input.append(new Option(`${bead.type} · unsupported`, bead.type));
          }
          input.value = bead.type || '';
          input.className = 'parameterization-type-select';
        }
        if (field === 'atoms') {
          input.value = bead.virtual_site ? (bead.virtual_site.parents || []).join(' ') : (bead.atoms || []).join(' ');
          input.className = 'parameterization-atoms-input';
        }
        if (field === 'name') {
          input.value = bead.name || '';
          input.className = 'parameterization-name-input';
        }
        if (bead.virtual_site && ['size', 'type'].includes(field)) input.disabled = true;
        input.addEventListener(field === 'size' || field === 'type' ? 'change' : 'input',
          () => updateBeadField(index, field, input.value));
        cell.append(input);
        row.append(cell);
      }
      const actionCell = document.createElement('td');
      const removeButton = document.createElement('button');
      removeButton.type = 'button';
      removeButton.className = 'secondary parameterization-remove-bead';
      removeButton.textContent = '×';
      removeButton.setAttribute('aria-label', `Remove bead ${bead.name}`);
      removeButton.onclick = event => {
        event.stopPropagation();
        try {
          removeBead(editor, bead.name);
          mappingDirty = true;
          mappingMessage = '';
          renderBeadRows();
          renderMappingStatus();
          renderStateBadge();
          validateEditor();
          updateOverlay();
          schedulePlot();
        } catch (error) {
          setMappingMessage(error.message);
        }
      };
      actionCell.append(removeButton);
      row.append(actionCell);
      tbody.append(row);
    }
    updateBeadButtons();
  }

  function renderNameInput() {
    const input = document.getElementById('manual-name');
    if (input && editor) input.value = editor.candidate.name || '';
  }

  function updateBeadButtons() {
    const remove = document.getElementById('manual-delete-bead');
    if (remove) remove.disabled = !editor?.selectedBead;
    const saveNew = document.getElementById('manual-save-new');
    if (saveNew) saveNew.disabled = !validationResult?.can_save || !!validationResult?.duplicate_file;
    const saveInplace = document.getElementById('manual-save-inplace');
    if (saveInplace) saveInplace.disabled = !editor?.candidate?.file || !validationResult?.can_save;
  }

  function selectManualBead(name) {
    if (!editor) return;
    editor.selectedBead = editor.selectedBead === name ? null : name;
    renderBeadRows();
    if (editorOverlay) {
      const bead = (editor.candidate.beads || []).find(item => item.name === editor.selectedBead);
      const raw = bead ? (bead.virtual_site ? bead.virtual_site.parents : bead.atoms) : [];
      const atoms = (raw || []).map(Number).filter(id => Number.isInteger(id) && id > 0);
      editorOverlay.highlight?.(atoms);
    }
  }

  function updateBeadField(index, field, value) {
    const bead = editor?.candidate?.beads?.[index];
    if (!bead) return;
    if (field === 'name') {
      try { renameBead(editor, bead.name, value); }
      catch (error) { setMappingMessage(error.message); return; }
    } else if (field === 'atoms') {
      if (bead.virtual_site) bead.virtual_site.parents = String(value).trim().split(/[\s,]+/).filter(Boolean);
      else bead.atoms = String(value).trim() ? String(value).trim().split(/[\s,]+/).map(Number) : [];
    } else {
      bead[field] = value;
    }
    editor.dirty = true;
    mappingDirty = true;
    mappingMessage = '';
    renderMappingStatus();
    renderStateBadge();
    validateEditor();
    updateOverlay();
    schedulePlot();
  }

  function updateOverlay() {
    if (!editorOverlay || !editor) return;
    try { Promise.resolve(editorOverlay.update(editor.candidate)).catch(() => {}); } catch { /* a failed redraw is reported on the host */ }
  }

  function schedulePlot() {
    if (plotTimer) clearTimeout(plotTimer);
    plotTimer = setTimeout(() => { plotTimer = null; renderManualPlot(); }, 140);
  }

  async function ensureManualOverlay() {
    const host = document.getElementById('manual-overlay');
    if (!host || !context || !editor) return;
    if (!editorOverlay || overlayMolecule !== context.molecule_id) {
      if (editorOverlay) { try { editorOverlay.destroy(); } catch { /* already gone */ } }
      editorOverlay = null;
      overlayMolecule = context.molecule_id;
      host.replaceChildren();
      try {
        editorOverlay = await mountOverlay3d(host, context);
        if (editorOverlay.setLabels) editorOverlay.setLabels(false);
      } catch (error) {
        editorOverlay = null;
        setText(host, `The mapped shape could not be drawn: ${error.message}`);
        return;
      }
    }
    if (!editorOverlay || !editor) return;
    try { await editorOverlay.update(editor.candidate); } catch { /* update reports its own error */ }
  }

  function ensureManualPlot() {
    if (plot) return;
    const host = document.getElementById('manual-plot');
    if (!host) return;
    plot = mountBondedPlot(host, {
      uirevision: 'manual-param-panel',
      onPlotError: text => setText(document.getElementById('manual-plot-status'), text),
    });
  }

  function renderManualPlot() {
    ensureManualPlot();
    const host = document.getElementById('manual-plot');
    const statusHost = document.getElementById('manual-plot-status');
    if (!plot || !host) return;
    if (!context || !editor) {
      host.hidden = true;
      if (statusHost) setText(statusHost, 'Select a mapping to draw its bonds and angles.');
      return;
    }
    if (!termRows.length) {
      host.hidden = true;
      if (statusHost) setText(statusHost, 'Load starting values to draw bonds and angles.');
      return;
    }
    host.hidden = false;
    const geometry = beadGeometry(editor.candidate, context);
    const aliases = exportNames(editor.candidate);
    const terms = termRows.map(term => ({id: term.id, kind: term.kind, beads: term.beads,
      function: term.function, parameters: term.parameters}));
    plot.render({beads: geometry.beads, edges: geometry.edges, terms, selectedBeads: [], selectedTermId: '',
                 beadAliases: aliases});
    plot.resize();
    if (statusHost) setText(statusHost, `Starting values · ${termRows.length} terms on the mapped beads.`);
  }

  async function validateEditor() {
    if (!editor) return;
    const token = ++validationToken;
    const candidate = editor.candidate;
    try {
      const result = await api('/api/mappings/validate', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(candidate),
      });
      if (token !== validationToken) return;
      renderValidation(result);
    } catch (error) {
      if (token !== validationToken) return;
      validationResult = null;
      updateBeadButtons();
      setMappingMessage(`The mapping checks could not run: ${error.message}`);
    }
  }

  function renderValidation(result) {
    validationResult = result;
    const summary = document.getElementById('manual-validation-summary');
    const issues = document.getElementById('manual-validation-issues');
    if (!summary || !issues) return;
    if (!result) {
      setText(summary, 'Choose a mapping to run its checks.');
      issues.replaceChildren();
      updateBeadButtons();
      return;
    }
    setText(summary, `${result.covered}/${result.heavy_atoms} heavy atoms · ${result.bead_count} beads · `
      + `nominal ${result.represented_atoms} atoms · difference ${result.mismatch > 0 ? '+' : ''}${result.mismatch}`);
    issues.replaceChildren();
    for (const item of result.issues || []) {
      const li = document.createElement('li');
      li.textContent = item.message;
      issues.append(li);
    }
    if (!(result.issues || []).length) {
      const li = document.createElement('li');
      li.textContent = 'Structural checks passed. Bead chemistry and physical behaviour still need review.';
      issues.append(li);
    }
    const ownFile = editor?.candidate?.file || selectedFile || '';
    if (result.duplicate_file && result.duplicate_file !== ownFile) {
      setMappingMessage(`This mapping already exists as ${result.duplicate_file}. Change the assignments before saving a new mapping.`);
    }
    updateBeadButtons();
  }

  async function refreshSavedModels() {
    try {
      const answer = await api('/api/parameterization/models');
      models = answer.models || [];
    } catch (error) {
      models = [];
      setMappingMessage(`The saved mappings could not be read: ${error.message}`);
    }
  }

  function renderMappingOptions(preferred = null) {
    const select = mappingSelect();
    if (!select) return;
    const molecule = moleculeSelect()?.value || '';
    const saved = models.filter(model => !molecule || model.molecule_id === molecule);
    const previous = preferred ?? select.value;
    const options = saved.map(model => {
      const current = model.current
        ? ` · rev ${model.current.revision} · ${model.current.engine_label || model.current.engine}`
        : ' · no parameterization';
      return new Option(`${model.name}${current}`, model.file);
    });
    options.push(new Option('New local mapping draft', NEW_MAPPING));
    select.replaceChildren(...options);
    const has = value => [...select.options].some(option => option.value === value);
    if (has(previous)) select.value = previous;
    else if (saved.length) select.value = saved[0].file;
    else select.value = NEW_MAPPING;
  }

  function fillSeedOptions(model) {
    const select = seedSelect();
    if (!select) return;
    const previous = select.value;
    select.replaceChildren();
    select.append(new Option('Mapping seed · published defaults + mapped geometry', 'mapping'));
    const initial = model?.variants?.initial;
    const initialOption = new Option(initial
      ? `Copy current Auto initial variant (rev ${initial.revision})`
      : 'Copy current Auto initial variant (no initial revision yet)', 'initial');
    initialOption.disabled = !initial;
    select.append(initialOption);
    const has = value => [...select.options].some(option => option.value === value && !option.disabled);
    if (has(previous)) select.value = previous;
    else select.value = 'mapping';
  }

  async function loadSeed(source, {automatic = false} = {}) {
    if (!selectedFile) {
      if (!automatic) setSeedStatus('Save the mapping first: starting values are tied to the saved mapping.');
      return false;
    }
    const token = ++seedToken;
    setSeedStatus('Loading starting values…');
    try {
      const answer = await api('/api/parameterization/seed/' + encodeURIComponent(selectedFile)
        + '?source=' + encodeURIComponent(source), {timeoutMs: 120000});
      if (token !== seedToken) return false;
      termRows = rowsFromTerms(answer.terms || []);
      manualBase = {source: answer.source || source, revision: answer.revision ?? null};
      fitChoices.clear();
      setTermsStatus('');
      setText(saveStatus(), '');
      renderRefreshTerms();
      setSeedStatus(source === 'initial'
        ? `Copied Auto initial revision ${answer.revision ?? ''}.`
        : 'Loaded starting values from the mapping seed.');
      return true;
    } catch (error) {
      if (token !== seedToken) return false;
      setSeedStatus(`Starting values could not be loaded: ${error.message}`);
      return false;
    }
  }

  async function reloadSelectedModel() {
    if (!selectedFile) { renderDerived(); return; }
    const token = ++derivedToken;
    try {
      const model = await api('/api/parameterization/model/' + encodeURIComponent(selectedFile));
      if (token !== derivedToken) return;
      selectedModel = model;
      selectedModel.variants = findVariants(selectedModel.record || {}, 'manual');
      renderDerived();
    } catch (error) {
      if (token !== derivedToken) return;
      setSeedStatus(`The model could not be read: ${error.message}`);
    }
  }

  function renderDerived() {
    if (selectedModel) selectedModel.variants = findVariants(selectedModel.record || {}, 'manual');
    renderStateBadge();
    if (selectedModel) fillSeedOptions(selectedModel);
    refineController?.renderAll();
  }

  function syncMappingTokens() {
    // A mapping switch supersedes loader and seed answers from the previous mapping.
    mappingToken += 1;
    seedToken += 1;
    derivedToken += 1;
    validationToken += 1;
  }

  async function loadMappingSelection(file) {
    const token = ++mappingToken;
    seedToken += 1;
    derivedToken += 1;
    const moleculeId = moleculeSelect()?.value || '';
    selectedFile = file && file !== NEW_MAPPING ? file : null;
    mappingDirty = false;
    mappingMessage = '';
    validationResult = null;
    setMappingMessage('Loading mapping…');
    let contextAnswer;
    try {
      contextAnswer = await api('/api/mappings/context?molecule_id=' + encodeURIComponent(moleculeId));
    } catch (error) {
      if (token !== mappingToken) return;
      context = null; beadTypes = []; editor = null; selectedModel = null; termRows = [];
      renderBeadRows(); renderValidation(null); renderMappingStatus(); renderStateBadge();
      renderRefreshTerms(); refineController?.reset();
      setMappingMessage(`The mapping context could not be read: ${error.message}`);
      return;
    }
    if (token !== mappingToken) return;
    context = contextAnswer?.context || contextAnswer?.molecule || null;
    beadTypes = contextAnswer?.bead_types || [];
    if (!context) {
      editor = null; selectedModel = null; termRows = [];
      renderBeadRows(); renderMappingStatus(); renderStateBadge(); renderRefreshTerms();
      setMappingMessage('The server returned no molecule context for this mapping.');
      return;
    }
    let model = null;
    if (selectedFile) {
      try {
        model = await api('/api/parameterization/model/' + encodeURIComponent(selectedFile));
      } catch (error) {
        if (token !== mappingToken) return;
        editor = null; selectedModel = null; termRows = [];
        renderBeadRows(); renderMappingStatus(); renderStateBadge(); renderRefreshTerms();
        refineController?.reset();
        setMappingMessage(`The saved model could not be read: ${error.message}`);
        return;
      }
      if (token !== mappingToken) return;
    }
    selectedModel = model || null;
    if (selectedModel) selectedModel.variants = findVariants(selectedModel.record || {}, 'manual');
    editor = createEditor(context, model ? model.mapping : null);
    if (selectedFile && !editor.candidate.file) editor.candidate.file = selectedFile;
    if (selectedFile !== lastFitFile) { fitChoices.clear(); lastFitFile = selectedFile; }
    renderNameInput();
    renderBeadRows();
    renderValidation(null);
    renderMappingStatus();
    renderStateBadge();
    ensureManualOverlay();
    validateEditor();
    if (selectedModel) {
      fillSeedOptions(selectedModel);
      if (selectedModel.variants.manual) {
        adoptTermsFromRevision(selectedModel.variants.manual);
        manualBase = {source: 'mapping', revision: null};
        if (seedSelect()) seedSelect().value = 'mapping';
        setSeedStatus(`Showing manual revision ${selectedModel.variants.manual.revision} as the starting values.`);
        renderRefreshTerms();
      } else {
        manualBase = {source: 'mapping', revision: null};
        if (seedSelect()) seedSelect().value = 'mapping';
        termRows = [];
        renderRefreshTerms();
        await loadSeed('mapping', {automatic: true});
        if (token !== mappingToken) return;
      }
      renderDerived();
      await Promise.all([refineController.refreshReferences(), refineController.refreshEngines()]);
      if (token !== mappingToken) return;
      await refineController.adoptLiveJob();
    } else {
      fillSeedOptions(null);
      if (seedSelect()) seedSelect().value = 'mapping';
      setSeedStatus('Save the mapping to load starting values.');
      renderRefreshTerms();
      refineController?.reset();
      await refineController?.refreshEngines();
    }
    setText(saveStatus(), '');
    setTermsStatus('');
    mappingMessage = '';
    renderMappingStatus();
    renderStateBadge();
  }

  async function saveMapping(inPlace) {
    if (!editor) return;
    if (!validationResult?.can_save) {
      setMappingMessage('The mapping has checks to fix before it can be saved.');
      return;
    }
    const payload = inPlace ? {...editor.candidate, in_place: true} : {...editor.candidate};
    setMappingMessage(inPlace ? 'Saving the mapping in place…' : 'Saving a new mapping…');
    const newButton = document.getElementById('manual-save-new');
    const inPlaceButton = document.getElementById('manual-save-inplace');
    if (newButton) newButton.disabled = true;
    if (inPlaceButton) inPlaceButton.disabled = true;
    try {
      const saved = await api('/api/mappings/drafts', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload), timeoutMs: 120000,
      });
      invalidateResource('/api/mappings');
      await refreshSavedModels();
      const file = saved.file || payload.file || selectedFile;
      const savedMapping = {...editor.candidate, ...saved, file};
      selectedFile = file || null;
      const notice = inPlace
        ? `Saved mapping ${savedMapping.name || file} in place.`
        : `Saved ${savedMapping.name || file} as a new mapping.`;
      renderMappingOptions(file || null);
      const select = mappingSelect();
      if (select && file && ![...select.options].some(option => option.value === file)) {
        select.append(new Option(savedMapping.name || file, file));
      }
      if (select && file) select.value = file;
      editor = createEditor(context, savedMapping);
      mappingDirty = false;
      mappingMessage = notice;
      renderNameInput();
      renderBeadRows();
      renderMappingStatus();
      renderStateBadge();
      validationResult = null;
      validateEditor();
      selectedModel = null;
      if (file) {
        try {
          const model = await api('/api/parameterization/model/' + encodeURIComponent(file));
          selectedModel = model;
          selectedModel.variants = findVariants(selectedModel.record || {}, 'manual');
        } catch { selectedModel = null; }
      }
      fillSeedOptions(selectedModel);
      if (selectedModel) {
        if (selectedModel.variants.manual) {
          adoptTermsFromRevision(selectedModel.variants.manual);
          manualBase = {source: 'mapping', revision: null};
          if (seedSelect()) seedSelect().value = 'mapping';
          setSeedStatus(`Showing manual revision ${selectedModel.variants.manual.revision} as the starting values.`);
          renderRefreshTerms();
        } else {
          manualBase = {source: 'mapping', revision: null};
          if (seedSelect()) seedSelect().value = 'mapping';
          termRows = [];
          renderRefreshTerms();
          await loadSeed('mapping', {automatic: true});
        }
        renderDerived();
        await Promise.all([refineController.refreshReferences(), refineController.refreshEngines()]);
        await refineController.adoptLiveJob();
      } else {
        termRows = [];
        renderRefreshTerms();
        setSeedStatus('Save the mapping to load starting values.');
        refineController?.reset();
      }
      mappingMessage = notice;
      renderMappingStatus();
      renderStateBadge();
    } catch (error) {
      if (error.status === 409 && error.existing) {
        setMappingMessage(`A mapping already holds this assignment as ${error.existing}.`);
      } else {
        setMappingMessage(`The mapping was not saved: ${error.message}`);
      }
    } finally {
      updateBeadButtons();
    }
  }

  async function saveManualVariant() {
    if (!selectedFile) {
      setText(saveStatus(), 'Save the mapping first: the manual variant is stored against the saved mapping.');
      return;
    }
    if (!termRows.length) {
      setText(saveStatus(), 'Load starting values before saving a manual variant.');
      return;
    }
    const error = validateAllTerms();
    if (error) {
      setTermsStatus(error);
      setText(saveStatus(), `The manual variant was not saved: ${error}`);
      return;
    }
    setTermsStatus('');
    const body = {
      mapping_file: selectedFile,
      source: manualBase.source || 'mapping',
      edits: termRows.map(term => ({id: term.id, parameters: term.parameters.map(value => Number(value))})),
    };
    if (body.source === 'initial' && manualBase.revision != null) body.revision = manualBase.revision;
    const button = document.getElementById('manual-save-variant');
    if (button) button.disabled = true;
    setText(saveStatus(), 'Saving a manual revision…');
    try {
      const answer = await api('/api/parameterization/manual', {
        method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body), timeoutMs: 120000,
      });
      if (answer.model) {
        selectedModel = answer.model;
        selectedModel.variants = findVariants(selectedModel.record || {}, 'manual');
      }
      try {
        const list = await api('/api/parameterization/models');
        models = list.models || models;
        renderMappingOptions(selectedFile);
      } catch { /* the model itself was saved; the list refresh is an extra */ }
      if (selectedModel) {
        const target = answer.revision ?? selectedModel.variants?.manual?.revision;
        const savedRevision = (selectedModel.variants?.revisions || [])
          .find(item => item.revision === target) || selectedModel.variants?.manual;
        if (savedRevision && Array.isArray(savedRevision.terms)) {
          adoptTermsFromRevision(savedRevision);
          renderRefreshTerms();
        }
        renderDerived();
      }
      const revision = answer.revision ?? selectedModel?.variants?.manual?.revision ?? '';
      setText(saveStatus(), `Saved manual revision ${revision}; it is now current.`);
    } catch (error) {
      if (error.status === 409 && error.existing) {
        setText(saveStatus(), `A parameterization is already stored under the name "${error.existing}" for a different model. Rename the mapping or choose another model.`);
      } else {
        setText(saveStatus(), `The manual variant was not saved: ${error.message}`);
      }
    } finally {
      if (button) button.disabled = false;
    }
  }

  function addManualBead() {
    if (!editor) { setMappingMessage('Select a molecule to begin.'); return; }
    try {
      addBead(editor);
      mappingDirty = true;
      mappingMessage = '';
      renderBeadRows();
      renderMappingStatus();
      renderStateBadge();
      validateEditor();
      updateOverlay();
      schedulePlot();
    } catch (error) {
      setMappingMessage(error.message);
    }
  }

  function deleteSelectedBead() {
    if (!editor) return;
    const name = editor.selectedBead;
    if (!name) { setMappingMessage('Select a bead row first.'); return; }
    try {
      removeBead(editor, name);
      mappingDirty = true;
      mappingMessage = '';
      renderBeadRows();
      renderMappingStatus();
      renderStateBadge();
      validateEditor();
      updateOverlay();
      schedulePlot();
    } catch (error) {
      setMappingMessage(error.message);
    }
  }

  function initRefine() {
    refineController = setupRefine({
      startingKind: 'manual',
      elements: {
        reference: document.getElementById('manual-ref-aa'),
        engine: document.getElementById('manual-ref-engine'),
        fitButton: document.getElementById('manual-refine'),
        fitStatus: document.getElementById('manual-refine-status'),
        job: document.getElementById('manual-job'),
        fitSummary: document.getElementById('manual-fit-summary'),
        fitCount: document.getElementById('manual-fit-count'),
        fitKinds: document.getElementById('manual-fit-kinds'),
        selectAll: document.getElementById('manual-select-all'),
        variantStarting: document.getElementById('manual-variant-starting'),
        variantRefined: document.getElementById('manual-variant-refined'),
        filters: document.getElementById('manual-filters'),
        termMeta: document.getElementById('manual-term-meta'),
        compareHost: document.getElementById('manual-compare-tables'),
        termTables: document.getElementById('manual-term-tables'),
        currentStarting: document.getElementById('manual-current-starting'),
        currentRefined: document.getElementById('manual-current-refined'),
        adoptStatus: document.getElementById('manual-adopt-status'),
        record: document.getElementById('manual-record'),
      },
      getModel: () => selectedModel,
      refreshModels: async () => { await refreshSavedModels(); renderMappingOptions(selectedFile); },
      reloadModel: reloadSelectedModel,
      onSelectionChange: syncFitChoices,
    });
  }

  function wire() {
    if (wired) return;
    wired = true;
    refineController.wire();
    moleculeSelect()?.addEventListener('change', async () => {
      syncMappingTokens();
      await refreshSavedModels();
      renderMappingOptions();
      await loadMappingSelection(mappingSelect()?.value);
    });
    mappingSelect()?.addEventListener('change', () => loadMappingSelection(mappingSelect()?.value));
    document.getElementById('manual-name')?.addEventListener('input', event => {
      if (!editor) return;
      editor.candidate.name = event.target.value;
      editor.dirty = true;
      mappingDirty = true;
      mappingMessage = '';
      renderMappingStatus();
      renderStateBadge();
    });
    document.getElementById('manual-save-new')?.addEventListener('click', () => saveMapping(false));
    document.getElementById('manual-save-inplace')?.addEventListener('click', () => saveMapping(true));
    document.getElementById('manual-add-bead')?.addEventListener('click', addManualBead);
    document.getElementById('manual-delete-bead')?.addEventListener('click', deleteSelectedBead);
    document.getElementById('manual-load-seed')?.addEventListener('click', () => {
      const source = seedSelect()?.value || 'mapping';
      if (source === 'initial' && !selectedModel?.variants?.initial) {
        setSeedStatus('No initial revision exists yet to copy.');
        return;
      }
      if (!selectedFile) { setSeedStatus('Save the mapping first: starting values are tied to the saved mapping.'); return; }
      loadSeed(source);
    });
    document.getElementById('manual-recalculate')?.addEventListener('click', () => {
      if (seedSelect()) seedSelect().value = 'mapping';
      if (!selectedFile) { setSeedStatus('Save the mapping first: starting values are tied to the saved mapping.'); return; }
      loadSeed('mapping');
    });
    document.getElementById('manual-save-variant')?.addEventListener('click', saveManualVariant);
    document.getElementById('manual-term-tables')?.addEventListener('input', onTermInput);
  }

  async function mount() {
    const root = document.getElementById('manual-param');
    if (!root) return;
    if (!wired) { initRefine(); wire(); }
    ensureManualPlot();
    try {
      await fillMoleculeOptions(moleculeSelect(), {preferred: 'OM'});
    } catch { /* the select keeps its empty state; the panel says why */ }
    try {
      const answer = await api('/api/parameterization/models');
      models = answer.models || [];
    } catch (error) {
      models = [];
      setMappingMessage(`The saved mappings could not be read: ${error.message}`);
    }
    const moleculeIds = [...(moleculeSelect()?.options || [])].map(option => option.value);
    const preferred = (moleculeIds.includes('OM') ? 'OM' : null)
      || models.find(model => moleculeIds.includes(model.molecule_id))?.molecule_id
      || moleculeIds[0] || '';
    if (preferred && moleculeSelect().value !== preferred) moleculeSelect().value = preferred;
    renderMappingOptions();
    let chosen = mappingSelect()?.value;
    if (chosen === NEW_MAPPING && models.some(model => model.molecule_id === moleculeSelect().value)) {
      chosen = models.find(model => model.molecule_id === moleculeSelect().value).file;
      if (mappingSelect()) mappingSelect().value = chosen;
    }
    await loadMappingSelection(chosen);
  }

  return {mount};
}
