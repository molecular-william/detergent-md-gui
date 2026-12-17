// Standalone CG mapping comparer. Reads local folders in the browser; no server, no upload.
(function () {
  'use strict';

  const C = window.CGCompare;
  const DEMO = window.CG_COMPARE_DEMO || {};
  const PALETTE = ['#2455b0', '#b24b8f', '#168477', '#d27a1f', '#6c4bb2', '#5d7187', '#c03b3b', '#4d8c45'];
  const LAYER_LEGEND = [
    ['line', 'bond'], ['line dotted', 'constraint'], ['line', 'angle arc'], ['line dashed', 'dihedral arc'],
  ];

  const state = {
    models: [],
    visibleIds: new Set(),
    referenceId: null,
    mappingFiles: [],
    messages: [],
    aligned: false,
    demoId: null,
    layers: {bonds: true, constraints: true, angles: false, dihedrals: false, labels: true},
    nextModelId: 1,
    nextMapId: 1,
    nextMessageId: 1,
    colorIndex: 0,
    pairings: null,
  };
  let toastTimer = null;
  let renderToken = 0;

  const byId = id => document.getElementById(id);

  function h(tag, attrs, ...children) {
    const element = document.createElement(tag);
    if (attrs) {
      for (const [key, value] of Object.entries(attrs)) {
        if (value === undefined || value === null || value === false) continue;
        if (key === 'text') { element.textContent = value; continue; }
        if (key === 'class') { element.className = value; continue; }
        if (key === 'style') { element.style.cssText = value; continue; }
        if (key === 'on') { for (const [type, handler] of Object.entries(value)) element.addEventListener(type, handler); continue; }
        if (key === 'dataset') { Object.assign(element.dataset, value); continue; }
        if (key === 'checked' || key === 'disabled' || key === 'selected' || key === 'hidden') { element[key] = true; continue; }
        if (key === 'value') { element.value = value; continue; }
        element.setAttribute(key, value);
      }
    }
    for (const child of children.flat()) {
      if (child === undefined || child === null || child === false) continue;
      element.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return element;
  }

  function escapeHtml(value) {
    return String(value).replace(/[&<>"']/g, character => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[character]));
  }
  function fixed(value, digits) { return Number.isFinite(value) ? value.toFixed(digits) : '—'; }
  function trimmed(value, digits) {
    if (!Number.isFinite(value)) return '—';
    return value.toFixed(digits).replace(/\.?0+$/, '');
  }
  function listNames(names) {
    if (names.length <= 1) return names.join('');
    if (names.length === 2) return `${names[0]} and ${names[1]}`;
    return `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`;
  }
  function notify(message) {
    const toast = byId('toast');
    toast.textContent = message;
    toast.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toast.classList.remove('show'), 5200);
  }
  function visibleModels() { return state.models.filter(model => state.visibleIds.has(model.id)); }
  function referenceModel() {
    return state.models.find(model => model.id === state.referenceId) || visibleModels()[0] || state.models[0] || null;
  }
  function addMessage(kind, title, detail) {
    state.messages.push({id: state.nextMessageId++, kind, title, detail});
  }
  function nextColor() { return PALETTE[state.colorIndex++ % PALETTE.length]; }

  // --- Mapping files and model bookkeeping -----------------------------------------------------------------------
  function mappingCandidates(model) {
    return state.mappingFiles.filter(mapping => C.mappingMatchesModel(mapping, model));
  }
  function addMappingObject(parsed, name) {
    const mapping = {...parsed, id: `map-${state.nextMapId++}`, name};
    state.mappingFiles.push(mapping);
    return mapping;
  }
  function assignMappings() {
    for (const model of state.models) {
      const candidates = mappingCandidates(model);
      let chosen = model.mappingId ? candidates.find(mapping => mapping.id === model.mappingId) || null : null;
      if (!chosen) {
        const byMolecule = candidates.filter(mapping => mapping.moleculeName === model.molecule);
        const pool = byMolecule.length ? byMolecule : candidates;
        if (pool.length === 1) chosen = pool[0];
      }
      model.mappingId = chosen ? chosen.id : null;
      model.mapping = chosen;
    }
  }
  function resetState() {
    state.models = [];
    state.visibleIds.clear();
    state.referenceId = null;
    state.mappingFiles = [];
    state.messages = [];
    state.aligned = false;
    state.demoId = null;
    state.pairings = null;
    state.nextModelId = 1;
    state.nextMapId = 1;
    state.colorIndex = 0;
  }
  function clearAll() {
    resetState();
    refresh();
    notify('Cleared all models. Nothing was changed on disk.');
  }
  function setReference(id) {
    state.visibleIds.add(id);
    state.referenceId = id;
    refresh();
  }
  function addBuiltModel(model, {folderName, topologyName, coordinateName}) {
    model.id = `model-${state.nextModelId++}`;
    model.color = nextColor();
    model.folderName = folderName;
    model.topologyName = topologyName;
    model.coordinateName = coordinateName;
    state.models.push(model);
    state.visibleIds.add(model.id);
    if (!state.referenceId) state.referenceId = model.id;
    return model;
  }

  // --- Folders, mapping files and demo data ----------------------------------------------------------------------
  function baseName(file) { return file.webkitRelativePath ? file.webkitRelativePath.split('/').slice(1).join('/') || file.name : file.name; }

  async function addFolders(fileList) {
    const groups = new Map();
    for (const file of fileList) {
      const root = file.webkitRelativePath ? file.webkitRelativePath.split('/')[0] : '(selected files)';
      if (!groups.has(root)) groups.set(root, []);
      groups.get(root).push(file);
    }
    let loadedAny = false;
    for (const [root, files] of groups) {
      const itps = files.filter(file => /\.itp$/i.test(file.name));
      const coords = files.filter(file => /\.(gro|pdb)$/i.test(file.name));
      const problem = [];
      if (!itps.length) problem.push('No .itp topology was found.');
      if (itps.length > 1) problem.push(`Found ${itps.length} .itp files: ${itps.map(baseName).join(', ')}. Remove the extra .itp files, then add this folder again.`);
      if (!coords.length) problem.push('No .gro or .pdb coordinate file was found.');
      if (coords.length > 1) problem.push(`Found ${coords.length} coordinate files: ${coords.map(baseName).join(', ')}. Keep exactly one .gro or .pdb.`);
      if (problem.length) {
        addMessage('error', `Folder not loaded: ${root}`, problem.join(' '));
        continue;
      }
      const topologyFile = itps[0];
      const coordinateFile = coords[0];
      const mapFiles = files.filter(file => /\.map$/i.test(file.name));
      let built;
      try {
        built = C.buildModel({
          folderName: root,
          topologyName: baseName(topologyFile),
          topologyText: await topologyFile.text(),
          coordinateName: baseName(coordinateFile),
          coordinateText: await coordinateFile.text(),
        });
      } catch (error) {
        addMessage('error', `Folder not loaded: ${root}`, error.message);
        continue;
      }
      // A valid folder replaces the built-in demo; otherwise models accumulate until Clear all.
      if (state.demoId) resetState();
      for (const mapFile of mapFiles) {
        try {
          addMappingObject(C.parseMappingMap(await mapFile.text()), mapFile.name);
        } catch (error) {
          addMessage('error', `Mapping file not read: ${mapFile.name}`, error.message);
        }
      }
      addBuiltModel(built, {
        folderName: root,
        topologyName: baseName(topologyFile),
        coordinateName: baseName(coordinateFile),
      });
      assignMappings();
      loadedAny = true;
      notify(`Added ${built.molecule} from ${root}.`);
      refresh();
    }
    if (!loadedAny) refresh();
  }

  async function addMappingFiles(fileList) {
    let added = 0;
    const newMaps = [];
    for (const file of fileList) {
      try {
        const parsed = C.parseMappingMap(await file.text());
        newMaps.push({parsed, name: file.name});
        added += 1;
      } catch (error) {
        addMessage('error', `Mapping file not read: ${file.name}`, error.message);
      }
    }
    for (const {parsed, name} of newMaps) {
      const mapping = addMappingObject(parsed, name);
      if (state.models.length && !state.models.some(model => C.mappingMatchesModel(mapping, model))) {
        addMessage('note', `Mapping file not matched: ${name}`, 'No loaded topology has the same physical bead names. It is kept for a model you add later, and can be chosen from a model\'s mapping menu.');
      }
    }
    assignMappings();
    if (added) notify(`${added} mapping file${added === 1 ? '' : 's'} added.`);
    refresh();
  }

  function loadDemo(key) {
    const demo = DEMO[key];
    if (!demo) return;
    resetState();
    let added = 0;
    for (const item of demo.models) {
      try {
        addMappingObject(C.parseMappingMap(item.mapText), item.mappingName || 'mapping.map');
        const model = C.buildModel({
          folderName: item.folderName,
          topologyName: item.topologyName,
          topologyText: item.itpText,
          coordinateName: item.coordinateName,
          coordinateText: item.groText,
        });
        addBuiltModel(model, {folderName: item.folderName, topologyName: item.topologyName, coordinateName: item.coordinateName});
        added += 1;
      } catch (error) {
        addMessage('error', `Demo model not loaded: ${item.folderName}`, error.message);
      }
    }
    if (added) {
      state.demoId = key;
      state.referenceId = state.models[0].id;
      assignMappings();
    }
    refresh();
  }

  // --- Pairing, fitting and status -----------------------------------------------------------------------------
  function computePairings() {
    const visible = visibleModels();
    const reference = referenceModel();
    const byModel = new Map();
    const blockers = [];
    if (!reference) return {reference: null, byModel, canFit: false, blockers};
    for (const model of visible) {
      if (model.id === reference.id) continue;
      const pairing = C.pairModels(reference, model);
      const fit = C.fitPairs(reference, model, pairing);
      byModel.set(model.id, {pairing, fit, model});
      if (!fit.enough) blockers.push({model, pairing, fit});
    }
    return {reference, byModel, canFit: visible.length >= 2 && blockers.length === 0, blockers};
  }

  function blockerText(blocker, reference) {
    const {model, pairing, fit} = blocker;
    const headPairs = pairing.pairs.filter(pair => pair.category === 'head');
    const parts = [];
    if (!pairing.mapped) parts.push(`${reference.molecule} and ${model.molecule} do not both have a mapping file, so beads were matched by name only.`);
    if (headPairs.length < 3) {
      parts.push(`${model.molecule} has ${headPairs.length} head bead pair${headPairs.length === 1 ? '' : 's'} with ${reference.molecule}; at least three are needed.`);
    } else if (!fit.enough) {
      parts.push(`The ${headPairs.length} paired head beads of ${model.molecule} are collinear or coincident, so the rotation is not unique.`);
    }
    if (!pairing.mapped) parts.push('Add a mapping file to pair beads through shared head-group atoms.');
    return parts.join(' ');
  }

  function currentPositions() {
    const poses = new Map();
    if (!state.pairings || !state.pairings.reference) return poses;
    const reference = state.pairings.reference;
    for (const model of visibleModels()) {
      const base = new Map(model.atoms.map(atom => [atom.name, atom.position.slice()]));
      if (!state.aligned || model.id === reference.id) { poses.set(model.id, base); continue; }
      const info = state.pairings.byModel.get(model.id);
      if (!info || !info.fit.enough) { poses.set(model.id, base); continue; }
      const target = info.fit.pairs.map(pair => reference.atoms.find(atom => atom.name === pair.reference).position);
      const source = info.fit.pairs.map(pair => base.get(pair.mobile));
      const move = C.fitRotation(source, target);
      poses.set(model.id, new Map([...base].map(([name, point]) => [name, move(point)])));
    }
    return poses;
  }

  // --- Panels --------------------------------------------------------------------------------------------------
  function renderMessages() {
    const host = byId('import-messages');
    host.replaceChildren(...state.messages.map(message => h('div', {class: `message${message.kind === 'error' ? ' is-error' : ''}`},
      h('button', {type: 'button', class: 'dismiss', 'aria-label': 'Dismiss message', text: '×',
        on: {click: () => { state.messages = state.messages.filter(item => item.id !== message.id); renderMessages(); }}}),
      h('strong', {text: message.title}),
      h('p', {text: message.detail}),
    )));
  }

  function renderModelList() {
    const host = byId('model-list');
    byId('model-count').textContent = `${state.models.length} loaded`;
    byId('clear-models').hidden = state.models.length === 0;
    if (!state.models.length) {
      host.replaceChildren(h('p', {class: 'models-empty', text: 'No models yet. Add a folder with exactly one .itp and one coordinate file, or load a demo from the 3D panel.'}));
      return;
    }
    host.replaceChildren(...state.models.map(model => {
      const visible = state.visibleIds.has(model.id);
      const card = h('div', {class: `model-card${model.id === state.referenceId ? ' is-reference' : ''}${visible ? '' : ' is-hidden'}`,
        style: `--model-colour:${model.color}`, dataset: {id: model.id}});
      const toggle = h('input', {type: 'checkbox', 'aria-label': `Show ${model.molecule} in the 3D scene`});
      toggle.checked = visible;
      toggle.addEventListener('change', () => {
        if (!toggle.checked && model.id === state.referenceId) {
          toggle.checked = true;
          notify(`${model.molecule} is the reference, so it stays visible. Choose another reference first.`);
          return;
        }
        if (toggle.checked) state.visibleIds.add(model.id); else state.visibleIds.delete(model.id);
        refresh();
      });
      const copy = h('div', {class: 'model-copy'},
        h('div', {class: 'model-title'}, h('strong', {text: model.molecule})),
        h('span', {class: 'model-meta', text: `${model.counts.beads} beads · ${model.counts.bonds} bonds · ${model.counts.constraints} constraints`}),
        h('span', {class: 'model-source', title: `${model.folderName} / ${model.topologyName} + ${model.coordinateName}`,
          text: model.folderName}),
      );
      const candidates = mappingCandidates(model);
      const mappingRow = h('div', {class: 'model-mapping'});
      if (candidates.length) {
        const select = h('select', {class: 'mapping-select', 'aria-label': `Mapping file for ${model.molecule}`});
        select.append(h('option', {value: '', text: 'No mapping file'}));
        const duplicateNames = new Set(candidates.map(mapping => mapping.name)
          .filter((name, index, names) => names.indexOf(name) !== index));
        for (const mapping of candidates) {
          const label = duplicateNames.has(mapping.name) && mapping.moleculeName
            ? `${mapping.name} · ${mapping.moleculeName}` : mapping.name;
          select.append(h('option', {value: mapping.id, text: label}));
        }
        select.value = model.mappingId || '';
        select.addEventListener('change', () => {
          const found = state.mappingFiles.find(mapping => mapping.id === select.value) || null;
          model.mappingId = found ? found.id : null;
          model.mapping = found;
          refresh();
        });
        mappingRow.append(select);
      } else {
        mappingRow.append(h('span', {class: 'no-mapping', text: 'no mapping file'}));
      }
      copy.append(mappingRow);
      if (model.warnings && model.warnings.length) {
        copy.append(h('div', {class: 'model-warning', title: model.warnings.join(' '), text: model.warnings[0]}));
      }
      const refButton = h('button', {type: 'button', class: 'ref-btn', text: 'Ref',
        'aria-pressed': String(model.id === state.referenceId),
        'aria-label': `Use ${model.molecule} as the alignment reference`});
      refButton.addEventListener('click', () => setReference(model.id));
      card.append(toggle, copy, refButton);
      return card;
    }));
  }

  function renderReferenceSelect() {
    const select = byId('reference-select');
    select.replaceChildren(...state.models.map(model => h('option', {value: model.id, text: model.molecule})));
    select.value = state.referenceId || '';
    select.disabled = state.models.length === 0;
  }

  function renderMappingSummary() {
    const host = byId('mapping-summary');
    const visible = visibleModels();
    if (!visible.length) { host.replaceChildren(); return; }
    host.replaceChildren(...visible.map(model => {
      const mapping = model.mapping;
      return h('span', {class: `map-chip${mapping ? '' : ' is-missing'}`,
        title: mapping ? `${model.molecule}: ${mapping.name}` : `${model.molecule}: no mapping file; bead names alone must pair the beads.`},
        h('i', {class: mapping ? 'ok' : ''}), `${model.molecule} · ${mapping ? mapping.name : 'no mapping'}`);
    }));
  }

  function renderPairingDetails() {
    const host = byId('pairing-list');
    if (!state.pairings || !state.pairings.byModel.size) {
      host.replaceChildren(h('p', {class: 'pair-empty', text: 'Show at least two models to see which beads pair.'}));
      return;
    }
    const reference = state.pairings.reference;
    host.replaceChildren(...[...state.pairings.byModel.values()].map(info => {
      const {model, pairing, fit} = info;
      const headPairs = pairing.pairs.filter(pair => pair.category === 'head');
      const tailPairs = pairing.pairs.filter(pair => pair.category === 'tail');
      const sharedAtoms = [...new Set(headPairs.flatMap(pair => pair.atoms))].sort((a, b) => a.localeCompare(b, undefined, {numeric: true}));
      const group = h('div', {class: 'pair-group'}, h('strong', {text: `${reference.molecule} ↔ ${model.molecule}`}));
      group.append(h('span', {class: 'pair-atoms',
        text: pairing.mapped ? `${headPairs.length} head bead pairs by shared atom names` : 'No mapping file on both sides — matched by bead name only'}));
      if (headPairs.length) {
        group.append(h('div', {class: 'pair-chip-list'}, ...headPairs.map(pair => h('span', {class: 'pair-chip',
          title: pair.atoms.length ? `shared head atoms: ${pair.atoms.join(', ')}` : 'matched by bead name',
          text: `${pair.reference}↔${pair.mobile}`}))));
      }
      if (sharedAtoms.length) group.append(h('span', {class: 'pair-atoms', text: `Shared head atoms: ${sharedAtoms.join(', ')}`}));
      if (pairing.headFallback) group.append(h('span', {class: 'pair-warn', text: 'Fewer than three head pairs shared polar atom names, so carbon names were used as a fallback.'}));
      if (tailPairs.length) group.append(h('span', {class: 'pair-atoms', text: `Tail pairs: ${tailPairs.map(pair => `${pair.reference}↔${pair.mobile}`).join(', ')}`}));
      else if (!pairing.mapped && headPairs.length) group.append(h('span', {class: 'pair-atoms', text: 'No tail beads share a name.'}));
      if (!fit.enough) group.append(h('span', {class: 'pair-warn',
        text: `${headPairs.length} head bead pair${headPairs.length === 1 ? '' : 's'} is not enough for a unique rigid fit; at least three non-collinear pairs are needed.`}));
      return group;
    }));
  }

  function renderGlance() {
    const visible = visibleModels();
    const wrap = byId('glance-wrap');
    const head = byId('glance-head');
    const rows = byId('glance-rows');
    const note = byId('glance-note');
    if (!visible.length) {
      wrap.hidden = true;
      head.replaceChildren();
      rows.replaceChildren();
      note.textContent = 'Counts appear when at least one model is shown.';
      return;
    }
    wrap.hidden = false;
    note.textContent = 'Counts come from the loaded topologies. A different interaction set is allowed; it is a difference, not an error.';
    head.replaceChildren(h('tr', {}, h('th', {scope: 'col', text: 'Term'}),
      ...visible.map(model => h('th', {scope: 'col', class: 'model-col'}, h('i', {style: `background:${model.color}`}), model.molecule))));
    const entries = [
      ['Beads', model => model.counts.beads], ['Physical beads', model => model.counts.physicalBeads],
      ['Virtual sites', model => model.counts.virtualSites], ['Bonds', model => model.counts.bonds],
      ['Constraints', model => model.counts.constraints], ['Angles', model => model.counts.angles],
      ['Dihedrals', model => model.counts.dihedrals],
    ];
    rows.replaceChildren(...entries.map(([label, value]) => h('tr', {}, h('td', {text: label}),
      ...visible.map(model => h('td', {text: String(value(model))})))));
  }

  // --- Comparison tables ---------------------------------------------------------------------------------------
  function termCell(kind, terms) {
    if (!terms || !terms.length) return h('span', {class: 'cell-empty', text: '—'});
    const stack = h('div', {class: 'cell-stack'});
    for (const term of terms) {
      let main = '—'; let sub = null;
      if (kind === 'constraints') {
        main = `${fixed(term.length, 3)} nm`;
      } else if (kind === 'bonds') {
        main = `${fixed(term.length, 3)} nm`;
        if (Number.isFinite(term.k)) sub = `k ${trimmed(term.k, 3)}`;
      } else if (kind === 'angles') {
        main = `${fixed(term.angle, 2)}°`;
        if (Number.isFinite(term.k)) sub = `k ${trimmed(term.k, 3)}`;
      } else if (kind === 'dihedrals') {
        main = `${fixed(term.phase, 2)}°`;
        const bits = [];
        if (Number.isFinite(term.k)) bits.push(`k ${trimmed(term.k, 3)}`);
        if (Number.isFinite(term.multiplicity)) bits.push(`×${term.multiplicity}`);
        if (bits.length) sub = bits.join(' · ');
      }
      stack.append(h('div', {class: 'cell-line'}, h('span', {class: 'cell-main', text: main}),
        sub ? h('span', {class: 'cell-sub', text: sub}) : null));
    }
    return stack;
  }

  function spreadCell(kind, visible, row) {
    if (kind === 'dihedrals') return null;
    const lists = visible.map(model => row.cells.get(model.id) || []);
    const oneEach = lists.length === visible.length && lists.every(list => list.length === 1);
    if (!oneEach) return h('span', {class: 'cell-empty', text: '—'});
    const terms = lists.map(list => list[0]);
    const stack = h('div', {class: 'spread-stack'});
    if (kind === 'constraints' && !terms.every(term => Number.isFinite(term.length))) return h('span', {class: 'cell-empty', text: '—'});
    if (kind === 'bonds' && !terms.every(term => Number.isFinite(term.length))) return h('span', {class: 'cell-empty', text: '—'});
    if (kind === 'angles' && !terms.every(term => Number.isFinite(term.angle))) return h('span', {class: 'cell-empty', text: '—'});
    if (kind === 'constraints') {
      const spread = Math.max(...terms.map(term => term.length)) - Math.min(...terms.map(term => term.length));
      stack.append(h('span', {class: 'cell-main', text: `Δ ${fixed(spread, 3)} nm`}));
    } else if (kind === 'bonds') {
      const lengths = terms.map(term => term.length);
      const ks = terms.map(term => term.k);
      stack.append(h('span', {class: 'cell-main', text: `ΔL ${fixed(Math.max(...lengths) - Math.min(...lengths), 3)} nm`}));
      if (ks.every(Number.isFinite)) stack.append(h('span', {class: 'cell-sub', text: `Δk ${trimmed(Math.max(...ks) - Math.min(...ks), 3)}`}));
    } else if (kind === 'angles') {
      const angles = terms.map(term => term.angle);
      const ks = terms.map(term => term.k);
      stack.append(h('span', {class: 'cell-main', text: `Δθ ${fixed(Math.max(...angles) - Math.min(...angles), 2)}°`}));
      if (ks.every(Number.isFinite)) stack.append(h('span', {class: 'cell-sub', text: `Δk ${trimmed(Math.max(...ks) - Math.min(...ks), 3)}`}));
    }
    return stack;
  }

  function buildTermTable(kind, rows, visible, reference) {
    const notes = {
      constraints: 'Length in nm. A dash means that model has no matching constraint.',
      bonds: 'Length in nm and force constant k as written in the topology. Spread is shown only when every model has one value.',
      angles: 'Angle in degrees and force constant k. Spread is shown only when every model has one value.',
      dihedrals: 'Phase in degrees, force constant k and multiplicity. Several lines in one cell are separate harmonics for the same bead sequence.',
    };
    const titles = {constraints: 'Constraints', bonds: 'Bonds', angles: 'Angles', dihedrals: 'Dihedrals'};
    const withSpread = kind !== 'dihedrals';
    const table = h('table', {'aria-label': `${titles[kind]} compared across shown models`});
    table.append(h('thead', {}, h('tr', {}, h('th', {scope: 'col', text: 'Bead sequence'}),
      ...visible.map(model => h('th', {scope: 'col', class: 'model-col'}, h('i', {style: `background:${model.color}`}), model.molecule)),
      withSpread ? h('th', {scope: 'col', class: 'model-col', text: 'Spread'}) : null)));
    const body = h('tbody');
    for (const row of rows) {
      const tr = h('tr', {}, h('td', {class: 'beads mono', text: row.beads.join('–')}));
      for (const model of visible) tr.append(h('td', {class: 'model-col'}, termCell(kind, row.cells.get(model.id))));
      if (withSpread) tr.append(h('td', {class: 'spread'}, spreadCell(kind, visible, row)));
      body.append(tr);
    }
    table.append(body);
    return h('div', {class: 'term-block'}, h('h4', {}, titles[kind], h('span', {text: `${rows.length} shared row${rows.length === 1 ? '' : 's'}`})),
      h('p', {class: 'term-note', text: notes[kind]}), h('div', {class: 'table-wrap'}, table));
  }

  function renderTables() {
    const visible = visibleModels();
    const reference = referenceModel();
    const card = byId('tables-card');
    const host = byId('tables-host');
    if (visible.length < 2 || !reference) {
      card.hidden = true;
      host.replaceChildren();
      return;
    }
    card.hidden = false;
    const pairings = new Map([...state.pairings.byModel].map(([id, info]) => [id, info.pairing]));
    const rows = C.compareTerms(visible, reference, pairings);
    const total = Object.values(rows).reduce((sum, list) => sum + list.length, 0);
    if (!total) {
      host.replaceChildren(h('p', {class: 'tables-empty', text: 'No bonded terms are shared by at least two shown models. Attach mapping files to pair renamed beads, or show models that use the same bead names.'}));
      return;
    }
    host.replaceChildren(...['constraints', 'bonds', 'angles', 'dihedrals']
      .filter(kind => rows[kind].length)
      .map(kind => buildTermTable(kind, rows[kind], visible, reference)));
  }

  // --- Status and scene chrome ---------------------------------------------------------------------------------
  function updateStatus() {
    const status = byId('align-status');
    const button = byId('align-button');
    const reset = byId('reset-button');
    const reference = state.pairings?.reference;
    const visible = visibleModels();
    status.className = 'status';
    status.replaceChildren();
    if (!reference || visible.length < 2) {
      button.disabled = true;
      reset.disabled = !state.aligned;
      button.textContent = reference ? `Align to ${reference.molecule}` : 'Align';
      status.append(h('strong', {text: 'Nothing to align yet'}), 'Show at least two models to compare.');
      return;
    }
    button.textContent = `Align to ${reference.molecule}`;
    if (state.pairings.canFit) {
      const counts = [...state.pairings.byModel.values()].map(info => info.fit.pairs.length);
      const same = new Set(counts).size === 1;
      if (state.aligned) {
        status.classList.add('is-aligned');
        status.append(h('strong', {text: `Aligned to ${reference.molecule}`}),
          `Fitted on ${same ? counts[0] : counts.join(', ')} head bead pairs${same ? '' : ' per model'}. Tails and virtual sites follow their own model.`);
      } else {
        status.append(h('strong', {text: 'Not aligned yet'}),
          `Each model is where its own mapping put it. Press “Align to ${reference.molecule}”.`);
      }
      const unmapped = [...state.pairings.byModel.values()].filter(info => !info.pairing.mapped).map(info => info.model.molecule);
      if (unmapped.length && reference) status.append(h('span', {class: 'pair-warn',
        text: `${reference.molecule} and ${unmapped.join(', ')} do not both have a mapping file; their beads were paired by name only.`}));
      button.disabled = state.aligned;
      reset.disabled = !state.aligned;
    } else {
      status.classList.add('is-warn');
      status.append(h('strong', {text: 'Cannot align yet'}),
        state.pairings.blockers.map(blocker => blockerText(blocker, reference)).join(' '));
      button.disabled = true;
      reset.disabled = !state.aligned;
    }
  }

  function renderScene() {
    const visible = visibleModels();
    const reference = referenceModel();
    const names = visible.map(model => model.molecule);
    byId('scene-heading').textContent = names.length ? listNames(names) : 'No models yet';
    byId('scene-sub').textContent = !names.length ? 'Add a model folder to begin.'
      : state.aligned ? 'Head groups fitted on shared head-group atoms; each tail keeps its own length and pose.'
      : 'Unmoved: each model sits in its own mapped frame.';
    byId('scene-empty').hidden = names.length > 0;
    byId('plot-hint').hidden = names.length === 0;
    byId('pose-label').textContent = state.aligned ? 'head groups aligned' : 'unmoved';
    const legend = byId('scene-legend');
    if (!names.length) legend.replaceChildren();
    else {
      legend.replaceChildren(
        ...visible.map(model => h('span', {}, h('i', {class: 'dot', style: `background:${model.color}`}), model.molecule)),
        ...LAYER_LEGEND.map(([lineClass, label]) => h('span', {}, h('i', {class: lineClass}), label)),
      );
    }
    const summary = byId('align-summary');
    if (!names.length) summary.replaceChildren();
    else if (state.aligned) summary.replaceChildren(h('strong', {text: 'Aligned on paired head beads.'}),
      ' The rotation and shift were chosen from those beads only; nothing was stretched.');
    else summary.replaceChildren(h('strong', {text: 'Not aligned.'}), ' Heads and tails are in their own mapped frames.');
    drawScene({resetCamera: true});
  }

  function renderTablesAndGlance() { renderGlance(); renderTables(); }

  // --- Plotly scene --------------------------------------------------------------------------------------------
  function angleArc(vertex, first, second) {
    const arms = [first, second].map(point => point.map((value, axis) => value - vertex[axis]));
    const lengths = arms.map(arm => Math.hypot(...arm));
    if (!lengths.every(length => length > 0)) return [];
    const unit = arm => arm.map(value => value / Math.hypot(...arm));
    const [from, to] = arms.map(unit);
    const cosine = Math.max(-1, Math.min(1, from.reduce((sum, value, axis) => sum + value * to[axis], 0)));
    const sweep = Math.acos(cosine);
    if (sweep < 1e-3 || Math.PI - sweep < 1e-3) return [];
    const radius = 0.35 * Math.min(...lengths);
    const sine = Math.sin(sweep);
    const points = [];
    for (let step = 0; step <= 16; step += 1) {
      const along = step / 16;
      const weight = [Math.sin((1 - along) * sweep) / sine, Math.sin(along * sweep) / sine];
      points.push(vertex.map((value, axis) => value + radius * (weight[0] * from[axis] + weight[1] * to[axis])));
    }
    return points;
  }

  function dihedralArc(first, second, third, fourth) {
    const axisPoint = second.map((value, index) => (value + third[index]) / 2);
    const along = third.map((value, index) => value - second[index]);
    const axisLength = Math.hypot(...along);
    if (!axisLength) return [];
    const axis = along.map(value => value / axisLength);
    const project = point => {
      const offset = point.map((value, index) => value - axisPoint[index]);
      const within = offset.reduce((sum, value, index) => sum + value * axis[index], 0);
      return offset.map((value, index) => value - within * axis[index]);
    };
    const arms = [project(first), project(fourth)];
    const lengths = arms.map(arm => Math.hypot(...arm));
    if (!lengths.every(length => length > 1e-9)) return [];
    const [from, to] = arms.map((arm, index) => arm.map(value => value / lengths[index]));
    const cross = [from[1] * to[2] - from[2] * to[1], from[2] * to[0] - from[0] * to[2],
                   from[0] * to[1] - from[1] * to[0]];
    const sine = cross.reduce((sum, value, index) => sum + value * axis[index], 0);
    const cosine = Math.max(-1, Math.min(1, from.reduce((sum, value, index) => sum + value * to[index], 0)));
    const sweep = Math.atan2(sine, cosine);
    if (Math.abs(sweep) < 1e-3) return [];
    const radius = 0.35 * Math.min(...lengths);
    const points = [];
    for (let step = 0; step <= 16; step += 1) {
      const turn = (step / 16) * sweep;
      const cosTurn = Math.cos(turn), sinTurn = Math.sin(turn);
      const around = [axis[1] * from[2] - axis[2] * from[1], axis[2] * from[0] - axis[0] * from[2],
                      axis[0] * from[1] - axis[1] * from[0]];
      const alongAxis = axis.reduce((sum, value, index) => sum + value * from[index], 0);
      const direction = from.map((value, index) =>
        value * cosTurn + around[index] * sinTurn + axis[index] * alongAxis * (1 - cosTurn));
      points.push(axisPoint.map((value, index) => value + radius * direction[index]));
    }
    return points;
  }

  function termTrace(points, color, dash, label) {
    const x = points.map(point => point[0]), y = points.map(point => point[1]), z = points.map(point => point[2]);
    return {
      type: 'scatter3d', mode: 'lines', x, y, z, line: {color, width: 4, dash}, opacity: 0.92,
      hoverinfo: 'text', text: points.map(() => label), hovertemplate: '%{text}<extra></extra>', showlegend: false,
    };
  }

  function buildTraces() {
    const poses = currentPositions();
    const visible = visibleModels();
    const reference = referenceModel();
    const traces = [];
    const value = (number, digits, unit = '') => `${fixed(number, digits)}${unit}`;
    for (const model of visible) {
      const points = poses.get(model.id);
      if (!points) continue;
      // Quiet grey connectivity and dotted virtual-site stars.
      const ex = [], ey = [], ez = [];
      for (const [first, second] of model.edges) {
        const a = points.get(first), b = points.get(second);
        if (!a || !b) continue;
        ex.push(a[0], b[0], null); ey.push(a[1], b[1], null); ez.push(a[2], b[2], null);
      }
      if (ex.length) traces.push({type: 'scatter3d', mode: 'lines', x: ex, y: ey, z: ez, hoverinfo: 'skip',
        line: {color: '#bcc7d6', width: 3}, opacity: 0.58, showlegend: false});
      for (const [site, parents] of model.virtual) {
        const origin = points.get(site);
        if (!origin) continue;
        for (const parent of parents) {
          const target = points.get(parent);
          if (!target) continue;
          traces.push({type: 'scatter3d', mode: 'lines', x: [origin[0], target[0]], y: [origin[1], target[1]], z: [origin[2], target[2]],
            hoverinfo: 'skip', line: {color: model.color, width: 2, dash: 'dot'}, opacity: 0.45, showlegend: false});
        }
      }
    }
    for (const model of visible) {
      const points = poses.get(model.id);
      if (!points) continue;
      const term = (kind, title, callback) => {
        if (!state.layers[kind]) return;
        for (const item of model.terms[kind]) {
          const placed = item.beads.map(name => points.get(name));
          if (placed.some(point => !point)) continue;
          const label = `${model.molecule} ${title} ${item.beads.join('–')}${callback(item)}`;
          if (kind === 'bonds') traces.push(termTrace(placed, model.color, 'solid', label));
          else if (kind === 'constraints') traces.push(termTrace(placed, model.color, 'dot', label));
          else if (kind === 'angles') {
            const arc = angleArc(placed[1], placed[0], placed[2]);
            if (arc.length) traces.push(termTrace(arc, model.color, 'solid', label));
          } else if (kind === 'dihedrals') {
            const arc = dihedralArc(placed[0], placed[1], placed[2], placed[3]);
            if (arc.length) traces.push(termTrace(arc, model.color, 'dash', label));
          }
        }
      };
      term('bonds', 'bond', item => ` · ${value(item.length, 3, ' nm')}${Number.isFinite(item.k) ? ` · k ${trimmed(item.k, 3)}` : ''}`);
      term('constraints', 'constraint', item => ` · ${value(item.length, 3, ' nm')}`);
      term('angles', 'angle', item => ` · ${value(item.angle, 2, '°')}${Number.isFinite(item.k) ? ` · k ${trimmed(item.k, 1)}` : ''}`);
      term('dihedrals', 'dihedral', item => ` · phase ${value(item.phase, 2, '°')}${Number.isFinite(item.k) ? ` · k ${trimmed(item.k, 2)}` : ''}${Number.isFinite(item.multiplicity) ? ` · ×${item.multiplicity}` : ''}`);
    }
    for (const model of visible) {
      const points = poses.get(model.id);
      if (!points) continue;
      const physical = model.atoms.filter(atom => !atom.virtual);
      const virtual = model.atoms.filter(atom => atom.virtual);
      const showLabels = state.layers.labels && model.id === reference.id;
      const hover = atom => `<b>${escapeHtml(model.molecule)} · ${escapeHtml(atom.name)}</b><br>${escapeHtml(atom.type)} (${atom.size})<br>${atom.virtual ? 'virtual site' : 'physical bead'}<extra></extra>`;
      if (physical.length) {
        traces.push({type: 'scatter3d', mode: showLabels ? 'markers+text' : 'markers',
          x: physical.map(atom => points.get(atom.name)[0]), y: physical.map(atom => points.get(atom.name)[1]),
          z: physical.map(atom => points.get(atom.name)[2]), text: physical.map(atom => atom.name),
          textposition: 'top center', textfont: {size: 10, color: '#1c2940'},
          hovertemplate: physical.map(hover), showlegend: false,
          marker: {size: physical.map(atom => atom.radius * 118), color: model.color, opacity: 0.86,
                   line: {width: 1.2, color: '#ffffff'}}});
      }
      if (virtual.length) {
        traces.push({type: 'scatter3d', mode: showLabels ? 'markers+text' : 'markers',
          x: virtual.map(atom => points.get(atom.name)[0]), y: virtual.map(atom => points.get(atom.name)[1]),
          z: virtual.map(atom => points.get(atom.name)[2]), text: virtual.map(atom => atom.name),
          textposition: 'bottom right', textfont: {size: 9, color: model.color},
          hovertemplate: virtual.map(hover), showlegend: false,
          marker: {size: 12, symbol: 'diamond-open', color: model.color, line: {width: 2, color: model.color}, opacity: 1}});
      }
    }
    return traces;
  }

  function drawScene({resetCamera = false} = {}) {
    const host = byId('scene');
    renderToken += 1;
    const token = renderToken;
    if (!visibleModels().length) {
      if (window.Plotly) {
        try { window.Plotly.purge(host); } catch (error) { /* a never-drawn host has nothing to purge */ }
      }
      host.replaceChildren();
      host.dataset.ready = 'false';
      return;
    }
    if (!window.Plotly) {
      host.replaceChildren(h('p', {class: 'plot-missing', text: 'The local Plotly bundle could not be loaded, so the 3D scene is missing. The tables and alignment controls still work.'}));
      return;
    }
    const traces = buildTraces();
    const layout = {
      margin: {l: 0, r: 0, t: 0, b: 0}, showlegend: false, uirevision: 'comparer-scene',
      paper_bgcolor: '#ffffff', plot_bgcolor: '#ffffff',
      font: {family: 'system-ui, -apple-system, "Segoe UI", sans-serif', size: 10.5, color: '#627086'},
      scene: {
        bgcolor: '#ffffff', aspectmode: 'data',
        camera: {eye: {x: 1.0, y: 0.85, z: 0.65}, projection: {type: 'orthographic'}},
        xaxis: {title: 'x (nm)', showgrid: true, gridcolor: '#e7edf5', zeroline: false, showline: false,
                ticks: 'outside', ticklen: 3, tickcolor: '#c3cedd', tickfont: {size: 9}, showticklabels: true, showspikes: false},
        yaxis: {title: 'y (nm)', showgrid: true, gridcolor: '#e7edf5', zeroline: false, showline: false,
                ticks: 'outside', ticklen: 3, tickcolor: '#c3cedd', tickfont: {size: 9}, showticklabels: true, showspikes: false},
        zaxis: {title: 'z (nm)', showgrid: true, gridcolor: '#e7edf5', zeroline: false, showline: false,
                ticks: 'outside', ticklen: 3, tickcolor: '#c3cedd', tickfont: {size: 9}, showticklabels: true, showspikes: false},
      },
    };
    window.Plotly.react(host, traces, layout, {responsive: true, displaylogo: false, displayModeBar: false})
      .then(() => {
        if (token !== renderToken) return undefined;
        host.dataset.ready = 'true';
        if (!resetCamera) return undefined;
        return window.Plotly.relayout(host, {scene: {camera: {eye: {x: 1.0, y: 0.85, z: 0.65}, projection: {type: 'orthographic'}}}});
      })
      .catch(error => {
        if (token !== renderToken) return;
        host.replaceChildren(h('p', {class: 'plot-missing', text: `The 3D scene could not be drawn: ${error.message}`}));
      });
  }

  // --- Wiring --------------------------------------------------------------------------------------------------
  function refresh() {
    if (!state.referenceId || !state.models.some(model => model.id === state.referenceId)) {
      state.referenceId = visibleModels()[0]?.id || state.models[0]?.id || null;
    }
    if (state.referenceId) state.visibleIds.add(state.referenceId);
    state.pairings = computePairings();
    if (!state.pairings.canFit) state.aligned = false;
    renderModelList();
    renderMessages();
    renderReferenceSelect();
    renderMappingSummary();
    renderPairingDetails();
    updateStatus();
    renderTablesAndGlance();
    renderScene();
  }

  function trigger(input) { input.value = ''; input.click(); }

  for (const id of ['add-folder', 'add-folder-rail', 'empty-add-folder']) {
    byId(id).addEventListener('click', () => {
      if (state.demoId) {
        // A demo has no directory to replace; adding a folder starts the real set.
        trigger(byId('folder-input'));
      } else trigger(byId('folder-input'));
    });
  }
  for (const id of ['add-mapping', 'add-mapping-rail', 'add-mapping-inline']) {
    byId(id).addEventListener('click', () => trigger(byId('mapping-input')));
  }
  byId('folder-input').addEventListener('change', async event => {
    const files = [...event.target.files];
    event.target.value = '';
    if (files.length) await addFolders(files);
  });
  byId('mapping-input').addEventListener('change', async event => {
    const files = [...event.target.files];
    event.target.value = '';
    if (files.length) await addMappingFiles(files);
  });
  byId('clear-models').addEventListener('click', clearAll);
  byId('empty-demo-maltosides').addEventListener('click', () => loadDemo('maltosides'));
  byId('empty-demo-foscholines').addEventListener('click', () => loadDemo('foscholines'));
  byId('reference-select').addEventListener('change', event => setReference(event.target.value));
  byId('align-button').addEventListener('click', () => {
    if (!state.pairings?.canFit) return;
    state.aligned = true;
    refresh();
    const reference = state.pairings.reference;
    const counts = [...state.pairings.byModel.values()].map(info => info.fit.pairs.length);
    const same = new Set(counts).size === 1;
    notify(`Aligned other shown models to ${reference.molecule} on ${same ? counts[0] : counts.join(', ')} head bead pairs.`);
  });
  byId('reset-button').addEventListener('click', () => { state.aligned = false; refresh(); });
  for (const [id, key] of [['layer-bonds', 'bonds'], ['layer-constraints', 'constraints'], ['layer-angles', 'angles'],
                            ['layer-dihedrals', 'dihedrals'], ['layer-labels', 'labels']]) {
    byId(id).addEventListener('change', event => { state.layers[key] = event.target.checked; drawScene({resetCamera: false}); });
  }
  window.addEventListener('resize', () => { if (window.Plotly) window.Plotly.Plots.resize(byId('scene')); });

  refresh();
})();
