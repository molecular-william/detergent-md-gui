// One monitor of the Run view: a run selected from a combo, its structure on a canvas, and its own "what this run
// holds" / "CG chain segments" panels below the canvas, collapsed.
//
// Two of these sit side by side (`run-view.js` builds them), which is why everything here is scoped to `side`: every
// element id in this file is written `#<name>-<side>`, resolved once through `id()`, and never a bare `#run-view-…`
// that two monitors would fight over. The alternative -- one panel that swaps runs -- is the thing this replaced.
//
// The per-run work below is the panel's own: the structure index, the bond rule's application, the bead sizing, the
// readout, and the CG chain's segments (which legs are one system, and where the system is rebuilt, from
// `/api/jobs/<id>/trajectory`). The bond rule is one module (`run-view-structure.js`), the bead table is another
// (`ngl-beads.js`), the trajectory block and its recompute form are a third (`run-view-trajectory.js`), and the
// chooser filters as you type over the run's own label, molecule, type, id and date. Nothing here decides anything
// twice.

import { $, api, artifactText as artifactFile } from './shared.js';
import { BEAD_FAMILY_COLOURS, BEAD_FAMILY_ORDER, BEAD_FAMILY_PARAMETERS, BEAD_RADIUS_PARAMETERS, applyBeadRadii,
         renderBeadLegend, sizeClassOf } from './ngl-beads.js';
import { conectCount, dropBonds, inStage, isCoarseGrained, loadParameters, structureExtension,
         structureRank } from './run-view-structure.js';
import { createTrajectory, trajectoryMarkup } from './run-view-trajectory.js';
import { analysisMarkup, createAnalysis } from './run-view-analysis.js';
import { runViewExtensionFor } from './run-view-extension.js';
import { ensureNgl } from './ngl-loader.js';

//: The route pages the artifact index and caps `limit` at 100, so every request here states its own limit.
const PAGE_LIMIT = 100;
//: D18 -- the scale this panel draws its beads at, on top of `ngl-beads.js`'s table, for reading only.
const BEAD_SCALE = 0.3;
//: The residue names the structure writer gives a run's protein and detergent beads (`analysis/runs/structures.py`'s
//: `PROTEIN_RESIDUE` / `DETERGENT_RESIDUE`). A file carrying both is drawn as two layers: the protein solid, so it is
//: the dark subject, and the detergent behind it at partial alpha, so a micelle reads as context around the protein
//: rather than as a second equal subject. A file with only one of the two is drawn in one layer, unchanged.
const PROTEIN_RESIDUE = 'PRO';
const DETERGENT_RESIDUE = 'DET';
const DETERGENT_OPACITY = 0.35;
//: The protein bead martinize2 names for a residue's backbone: the fold's outline. It is drawn in its own yellow
//: rather than its type's family colour, because a protein coloured by four polarity families is a pile of beads
//: while a yellow backbone draws the chain a reader is following.
const BACKBONE_ATOM = 'BB';
const BACKBONE_COLOUR = '#e6b800';
//: How much smaller a backbone bead is drawn than a regular bead of the same size class: a fold's outline reads
//: better as a thin chain through the side chains than as beads as large as the groups around them. It multiplies
//: the radius `applyBeadRadii` gave every bead, so the model's own class is still the base and this is only the view.
const BACKBONE_BEAD_SCALE = 0.7;
//: The backbone beads' alpha. NGL's opacity is a representation's uniform, not an atom's field, so the backbone is
//: its own sphere layer; the protein's bonds are drawn by a third layer that covers both, which is what keeps the
//: backbone-to-side-chain bonds.
const BACKBONE_OPACITY = 0.9;
//: The alternate picture the published protein-detergent figures use: the detergent's head beads keep their beads,
//: its aliphatic tail is a thick bond and the protein is its backbone, with the side chains gone. The tail rule is
//: the run record's own (`pdc_placement.tail_bead`): the C family, and never a virtual site -- a carbohydrate ring
//: site is typed TC4 (also the C family) but sits on the sugar head. A virtual site's atom name ends `VS` in every
//: detergent model this repository writes (`S1VS`..`S4VS`) and the run's PDB writer keeps the moleculetype's names.
const SCHEMATIC_TAIL_FAMILY = 'C';
const VIRTUAL_SITE_NAME = /VS\d*$/i;
//: NGL's `licorice` is the stick-only form of `ball+stick`: it takes the same explicit atom radius and draws only
//: the cylinder at `radius x radiusScale`. The head bead is drawn at `BEAD_SCALE`'s 0.3x, so these fractions make
//: the tail tube about six tenths of the bead and the protein tube a little thicker than the tail.
const SCHEMATIC_TAIL_TUBE = 0.6;
const SCHEMATIC_PROTEIN_TUBE = 0.9;
//: The head-group beads are larger than the default picture's, so a sugar head reads as a head rather than as
//: the end of a tail. It multiplies the bead's own size-class radius; the model's size is unchanged.
const SCHEMATIC_HEAD_SCALE = 2.4;
//: The schematic picture fades the whole detergent -- head beads and tail tube -- to half opacity, so the
//: protein stays the subject while the micelle remains visible around it.
const SCHEMATIC_DETERGENT_OPACITY = 0.5;
//: A darker copy of the family palette for the schematic detergent: half opacity washes the standard colours
//: out, so the same five families are drawn from deeper shades. The legend is handed this table while the
//: schematic view is on, so its swatches stay the colours the picture actually used.
const SCHEMATIC_FAMILY_COLOURS = {unstated: '#9e9e9e', C: '#4527a0', N: '#b23a00', P: '#1b6b2b', Q: '#174e80'};
const SCHEMATIC_FAMILY_PALETTE = BEAD_FAMILY_ORDER.map(family => SCHEMATIC_FAMILY_COLOURS[family]);
const SCHEMATIC_FAMILY_PARAMETERS = {...BEAD_FAMILY_PARAMETERS, colorScale: SCHEMATIC_FAMILY_PALETTE};
//: The one custom colour scheme this panel registers: a protein bead's own family colour, or the backbone yellow for
//: the `BB` beads. One scheme and one representation keeps every protein bond -- a representation's selection is
//: also the set its bonds are drawn within, so two selections (`BB` and not-`BB`) left the backbone-to-side-chain
//: bonds undrawn. Registered once, after NGL loads; the id is a user scheme of the registry.
let proteinColourScheme = null;
//: This monitor reads files a reader opened, so a refused one is an error for the caller and not an absent entry.
const artifactText = (jobId, path) => artifactFile(jobId, path, {strict: true});

export function createMonitor({root, side, runs, onPick}) {
  const id = name => `#${name}-${side}`;
  root.innerHTML = monitorMarkup(side);
  // Resolved once, by the monitor's own ids. Every lookup in this file goes through one of these handles, so two
  // monitors in one page cannot reach into each other.
  const holds = $(id('run-view-holds'));
  const identity = $(id('run-view-identity'));
  const holdsCount = $(id('run-view-holds-count'));
  const what = $(id('run-view-what'));
  const segmentsWrap = $(id('run-view-segments-wrap'));
  const segmentsTable = $(id('run-view-segments-table'));
  const segmentsBody = $(id('run-view-segments'));
  const segmentsNote = $(id('run-view-segments-note'));
  const segmentsCount = $(id('run-view-segments-count'));
  const viewer = $(id('run-view-viewer'));
  const readoutHost = $(id('run-view-readout'));
  const legend = $(id('run-view-legend'));
  const stageControls = $(id('run-view-stage-controls'));
  const schematicBox = $(id('run-view-schematic'));

  let selected = null;               // the run this monitor holds
  let structures = [];
  let sizeClasses = null;
  //: A reader's choice to draw the schematic picture -- head beads and a backbone, with tails and side chains as
  //: thick bonds -- and the component it applies to: the toggle redraws the component already on the stage rather
  //: than reloading it.
  let schematic = false;
  let shownComponent = null;
  let shownCoarse = false;

  // NGL measures itself when its host changes size. The second monitor's host goes to zero while collapsed and
  // returns on Expand; the observer makes the renderer follow that, without a page reload.
  new ResizeObserver(() => { viewer.runViewStage?.handleResize(); }).observe(viewer);

  schematicBox.addEventListener('change', () => {
    schematic = schematicBox.checked;
    if (shownComponent && shownCoarse) {
      shownComponent.removeAllRepresentations();
      decorate(shownComponent, shownCoarse);
    }
    // A series hides the structure while it is on the stage, so it has to redraw too rather than leave the
    // reader's new choice on a hidden component.
    trajectory.redecorate();
  });

  // The counts in the two summaries are read off the panels themselves rather than tracked separately, so a
  // collapsed panel still says how much is behind it and no second bookkeeping can disagree with the first.
  function refreshCounts() {
    holdsCount.textContent = holds.querySelectorAll('tr').length ? `(${holds.querySelectorAll('tr').length})` : '';
    const segments = segmentsBody.querySelectorAll('tr').length;
    segmentsCount.textContent = segments ? `(${segments})` : '';
  }
  for (const host of [holds, segmentsBody]) {
    new MutationObserver(refreshCounts).observe(host, {childList: true, subtree: true, characterData: true});
  }

  // ------------------------------------------------------------------------------------------------ the combo

  const combo = chooser(root, side, runs, job => onPick(job));

  // The trajectory block above the segment table: its markup, its ids and its work are all in one module, so a second
  // monitor cannot reach into this one and this file states no id twice. It draws into the canvas above, which is why
  // it is handed the stage rather than given one of its own, and why it is told which component is the structure's.
  const trajectory = createTrajectory({
    root, side,
    stageOf: () => stageFor(),
    artifactText,
    decorate,
  });

  // The Analysis card under the Trajectory block: the run's figures, the controls that queue the analyses, and the
  // assessment's distance diagnostics. It reads the job record the monitor already holds and asks its own two routes,
  // so neither the artifact index nor the segment table can stall it.
  const analysis = createAnalysis({root, side});

// The monitor's own markup, built here rather than in the page template: two of everything is the layout, and the
// ids are the only thing that differs between the two. The `<details>` are collapsed, which is what "minimizable and
// minimized by default" asked for, and each summary carries the count of what is behind it.
function monitorMarkup(side) {
  return `
  <div class="monitor" data-side="${side}">
    <div class="card monitor-head">
      ${side === 'B' ? `<div class="monitor-head-bar"><span class="who">Second run</span>
        <button type="button" class="secondary" id="run-view-minimize-${side}" aria-expanded="true">Minimize</button></div>` : ''}
      <div class="chooser" data-open="false">
        <label class="grow"><span class="hint cap">Choose a run (completed only)</span>
          <input type="text" class="filter" id="run-view-choose-${side}" autocomplete="off" spellcheck="false"
                 placeholder="type a molecule, run type, id or date…"></label>
        <div class="list" role="listbox" id="run-view-list-${side}"></div>
      </div>
    </div>
    <div class="card run-view-stage">
      <div id="run-view-viewer-${side}" class="run-view-viewer" role="img"
           aria-label="Structure from the run this monitor holds"></div>
      <div id="run-view-stage-controls-${side}" class="run-view-stage-controls" hidden>
        <label class="hint" title="Head beads and the protein backbone stay; detergent tails and protein side chains are drawn as thick bonds.">
          <input type="checkbox" id="run-view-schematic-${side}"> Schematic view</label>
      </div>
      <div id="run-view-legend-${side}" class="bead-legend" data-bead-legend hidden
           aria-label="Bead colour by Martini 3 polarity family"></div>
      <div id="run-view-readout-${side}" class="run-view-readout"></div>
    </div>
    ${trajectoryMarkup(side)}
    ${analysisMarkup(side)}
    <div class="run-view-extension-cards" id="run-view-extension-cards-${side}"></div>
    <details class="card run-view-sub" id="run-view-holds-details-${side}">
      <summary>what this run holds <span class="count" id="run-view-holds-count-${side}"></span></summary>
      <div class="body">
        <p class="hint" id="run-view-identity-${side}"></p>
        <p id="run-view-what-${side}"></p>
        <div class="table-scroll"><table class="run-view-structures">
          <caption class="sr-only">Structure files in the run this monitor holds</caption>
          <thead><tr><th scope="col">File</th><th scope="col">Bonds</th></tr></thead>
          <tbody id="run-view-holds-${side}"><tr><td colspan="2">No run selected.</td></tr></tbody>
        </table></div>
      </div>
    </details>
    <details class="card run-view-sub" id="run-view-segments-details-${side}">
      <summary>CG chain segments <span class="count" id="run-view-segments-count-${side}"></span></summary>
      <div class="body">
        <div class="table-scroll" id="run-view-segments-wrap-${side}" hidden>
          <table class="run-view-segments" id="run-view-segments-table-${side}">
            <caption class="sr-only">The CG MD segments this run holds, in stage order</caption>
            <thead><tr><th scope="col">Stage</th><th scope="col">Atoms</th>
              <th scope="col">Trajectory</th><th scope="col">Note</th></tr></thead>
            <tbody id="run-view-segments-${side}"></tbody>
          </table>
          <p class="hint" id="run-view-segments-note-${side}"></p>
        </div>
      </div>
    </details>
  </div>`;
}

// The combo: an input with its own filtered listbox, so a reader types and the list narrows. Words in any order,
// matched against what a reader would type, and only completed runs are ever offered -- the host filters that, and
// this says how many were held back rather than hiding them silently.
function chooser(root, side, runs, onPick) {
  const box = root.querySelector('.chooser');
  const input = root.querySelector('.filter');
  const list = root.querySelector('.list');
  let selected = null, active = 0;
  //: What the reader has typed *since* they last reached for the box. The input also carries the chosen run's own
  //: label, so filtering by its value would filter every run out the moment a reader clicked the box without
  //: typing -- which is exactly what happened, and what an empty list under a focused box looks like.
  let query = '';

  const matches = (job, text) => {
    const needle = String(text || '').trim().toLowerCase();
    if (!needle) return true;
    const haystack = `${job.label || ''} ${job.molecule_id || ''} ${job.run_type || ''} ${job.id || ''} `
      + `${String(job.created || '').slice(0, 10)}`.toLowerCase();
    return needle.split(/\s+/).every(word => haystack.includes(word));
  };

  function render() {
    const shown = (runs || []).filter(job => matches(job, query));
    active = Math.min(active, Math.max(shown.length - 1, 0));
    box.dataset.open = 'true';
    if (!shown.length) {
      list.innerHTML = '<div class="none">No completed run matches that.</div>';
      return;
    }
    const groups = [];
    for (const job of shown) {
      const type = job.run_type || 'other';
      if (!groups.length || groups[groups.length - 1].type !== type) groups.push({type, jobs: []});
      groups[groups.length - 1].jobs.push(job);
    }
    list.replaceChildren(...groups.flatMap(group => {
      const head = document.createElement('div');
      head.className = 'group';
      head.textContent = group.type;
      return [head, ...group.jobs.map(job => {
        const button = document.createElement('button');
        button.type = 'button';
        button.setAttribute('role', 'option');
        button.dataset.id = job.id;
        button.innerHTML = `<span>${job.label || job.molecule_id || job.id}</span> `
          + `<span class="meta">· ${job.run_type} · ${job.id} · ${String(job.created || '').slice(0, 10)}</span>`;
        button.dataset.selected = String(selected && selected.id === job.id);
        return button;
      })];
    }));
  }

  function pick(job) {
    if (!job) return;
    selected = job;
    input.value = `${job.label || job.molecule_id || job.id} · ${job.run_type} · ${job.id}`;
    query = '';
    box.dataset.open = 'false';
    // Once. This used to call onPick here *and* above the field updates, so every pick opened the run twice: two
    // artifact walks and two NGL loads for one choice.
    if (onPick) onPick(job);
  }

  input.addEventListener('focus', () => { query = ''; active = 0; render(); });
  input.addEventListener('input', () => { query = input.value; active = 0; render(); });
  input.addEventListener('keydown', event => {
    const shown = (runs || []).filter(job => matches(job, query));
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      active = Math.max(0, Math.min(shown.length - 1, active + (event.key === 'ArrowDown' ? 1 : -1)));
      list.querySelectorAll('button').forEach((button, index) => button.dataset.active = String(index === active));
      return;
    }
    if (event.key === 'Enter') { event.preventDefault(); pick(shown[active]); return; }
    if (event.key === 'Escape') box.dataset.open = 'false';
  });
  list.addEventListener('click', event => {
    const button = event.target.closest('button[data-id]');
    if (button) pick((runs || []).find(job => job.id === button.dataset.id));
  });
  document.addEventListener('click', event => {
    if (!box.contains(event.target)) box.dataset.open = 'false';
  });

  return {
    set: job => { selected = job; input.value = job
      ? `${job.label || job.molecule_id || job.id} · ${job.run_type} · ${job.id}` : ''; },
    get: () => selected,
    focus: () => input.focus(),
  };
}


  async function loadRun(job) {
    // Before anything of the run is read: a fetch still in flight for the run this monitor is leaving must land in
    // nothing, and the series on the stage belongs to that run rather than to this one.
    trajectory.reset();
    analysis.setRun(job);
    viewer.hidden = false;
    // Who this monitor is holding, in one line: the id, what the run is called, the molecule it is about and the
    // day it ran. It was the list that used to say this, and the list is two combos now.
    identity.textContent = `${job.id} · ${job.label || 'untitled'} · `
      + `${job.molecule_name || job.detergent || '—'}`
      + (job.created ? ` · ${String(job.created).slice(0, 10)}` : '');
    what.textContent = 'Reading what this run holds…';
    holds.replaceChildren(row('Reading the run directory…', ''));
    // The segments are asked for here -- before the artifact index, the structure gate and the canvas -- and fired
    // rather than awaited: `/trajectory` answers from the run's stage files alone, so neither an index that failed
    // nor a structure list that matched nothing can stop the panel asking, and the endpoint's own `why` is printed
    // for a run with nothing to list.
    loadSegments(job);

    let entries = [];
    try {
      const [gro, pdb] = await Promise.all([
        artifactIndex(job.id, '.gro'), artifactIndex(job.id, '.pdb')]);
      entries = dedupe([...gro, ...pdb]);
    } catch (error) {
      holds.replaceChildren(row(`The run directory could not be read: ${error.message}`, ''));
      return;
    }

    structures = entries
      .filter(entry => inStage(entry.path) && structureExtension(entry.path)
                       && !entry.path.includes('/inputs/'))
      .map(entry => ({path: entry.path, rank: structureRank(entry.path)}))
      .sort((first, second) => first.rank - second.rank || second.path.localeCompare(first.path));

    renderHolds(job);
    sizeClasses = await loadSizeClasses(job);
    if (!structures.length) {
      what.textContent = 'This run holds no structure file this viewer can open (.gro or .pdb under stages/).';
      readout([]);
      return;
    }
    await draw(job, structures[0].path);
  }

  async function artifactIndex(jobId, term) {
    // A page is not the index. The route pages the artifact index and caps `limit` at 100, and the index is walked
    // in *directory* order rather than by age, so a run that has written many files can hold a structure past the
    // first page. The reader therefore walks every page until the last short one and returns the whole index.
    const entries = [];
    for (let page = 1; ; page += 1) {
      const query = new URLSearchParams({limit: String(PAGE_LIMIT), page: String(page), search: term});
      const body = await api(`/api/jobs/${encodeURIComponent(jobId)}/artifacts?${query}`);
      const held = body.artifacts || [];
      entries.push(...held);
      const total = Number(body.total);
      if (held.length < PAGE_LIMIT || !Number.isFinite(total) || entries.length >= total) break;
    }
    return dedupe(entries);
  }

  function dedupe(entries) {
    // The searches overlap in principle, and an entry counted twice is a row with two buttons for one file.
    const seen = new Set();
    return entries.filter(entry => !seen.has(entry.path) && seen.add(entry.path));
  }

  function row(path, bonds) {
    const line = document.createElement('tr');
    const file = document.createElement('td');
    const code = document.createElement('code');
    code.textContent = path;
    file.append(code);
    const bondCell = document.createElement('td');
    bondCell.textContent = bonds;
    line.append(file, bondCell);
    return line;
  }

  function renderHolds(job) {
    holds.replaceChildren(...structures.map(entry => {
      // A coarse-grained `.gro` is served with the run's own `[ bonds ]` + `[ constraints ]` written as CONECT (the
      // structure route); an all-atom `.gro` carries none, which is what the row says.
      const bonds = structureExtension(entry.path) !== 'gro'
        ? 'read when the file is opened'
        : (isCoarseGrained(entry.path, job.run_type)
            ? "the run's own [ bonds ] + [ constraints ], written as CONECT by the structure route"
            : 'none — a .gro carries no bond records');
      const line = row(entry.path, bonds);
      line.setAttribute('aria-selected', String(entry.path === (structures[0] || {}).path));
      line.style.cursor = 'pointer';
      line.addEventListener('click', () => { draw(job, entry.path).catch(error => { what.textContent = error.message; }); });
      return line;
    }));
  }

  // The run's stage chain: which legs are one system, and where the system is rebuilt, read from
  // `/api/jobs/<id>/trajectory` (which answers from the run's own stage files). A run whose stage chain a feature
  // owns draws its own table through that feature's `runSelected` hook; the engine keeps only the sentence a run
  // with nothing to play gets, so an install without the feature still says why the sub-panel is empty.
  let segmentsToken = 0;

  async function loadSegments(job) {
    // Every const this function dereferences, guarded together: guarding one of the four is a guard that lets the
    // others throw the moment a page renders without them.
    if (!segmentsWrap || !segmentsTable || !segmentsBody || !segmentsNote) return;
    const token = (segmentsToken += 1);
    segmentsWrap.hidden = true;
    segmentsBody.replaceChildren();
    segmentsNote.textContent = '';
    let answer;
    try {
      answer = await api(`/api/jobs/${encodeURIComponent(job.id)}/trajectory`);
    } catch (error) {
      // The token test comes first here too: a failure that belongs to the run the monitor has already left is that
      // run's failure, and writing it into the next run's panel names an error the reader is not looking at.
      if (token !== segmentsToken) return;
      segmentsTable.hidden = true;
      segmentsWrap.hidden = false;
      segmentsNote.textContent = `The segments could not be read: ${error.message}`;
      return;
    }
    if (token !== segmentsToken) return;   // the monitor moved to another run while this answered
    const why = (answer && answer.why) || '';
    // The trajectory block reads the same answer as the table below it: which segments are playable, which is the
    // run's latest system, and what a build from it defaults to. Its own fetch of the run's analyses starts here.
    trajectory.setRun(job, answer);
    const extension = runViewExtensionFor(job);
    if (extension && typeof extension.runSelected === 'function') {
      await extension.runSelected({
        job, answer,
        nodes: {wrap: segmentsWrap, table: segmentsTable, body: segmentsBody, note: segmentsNote,
                extension: $(id('run-view-extension-cards'))},
        isCurrent: () => token === segmentsToken,
      });
      return;
    }
    // A single-molecule run has one trajectory rather than a chain of stages, so it has no table of them; the
    // endpoint's own sentence about having nothing to play is the one thing kept for it.
    segmentsTable.hidden = true;
    segmentsWrap.hidden = !why;
    segmentsNote.textContent = why;
  }

  // ------------------------------------------------------------------------------------- structures and the readout

  async function loadSizeClasses(job) {
    // D8 -- the run's own `model.json` states each bead's size class when it is readable, and a caption says which
    // was used, because a bead's radius is a claim. It is read whether or not the artifact index returned it: the
    // index is paged, and a 404 here is simply "this run states no size class".
    try {
      const document_ = JSON.parse(await artifactText(job.id, 'stages/2_mapping/model.json'));
      const classes = {};
      for (const bead of document_.beads || []) {
        const size = String(bead.size || '').trim().toUpperCase();
        if (size) for (const name of [bead.export_name, bead.name]) {
          if (name) classes[String(name).trim().toUpperCase()] = size;
        }
      }
      return Object.keys(classes).length ? classes : null;
    } catch (error) {
      return null;
    }
  }

  //: The route that writes a run's own bonds onto one of its structures. A `.gro` carries no bond records -- and
  //: this vendored build's GRO parser guesses them from distances whatever `inferBonds` says, which the caller then
  //: clears -- so a coarse-grained model drawn off the artifact route is beads with no connectivity at all, while
  //: the run's own moleculetype, under `stages/3_initial_CG/`, states exactly which beads are bonded. This route is
  //: where those `[ bonds ]` and `[ constraints ]` become CONECT records, and its answer is read as the PDB it is.
  //: `null` means the route refused; the caller then falls back to the artifact route and the file is drawn the way
  //: it always was.
  async function structureText(job, path) {
    const response = await fetch(`/api/jobs/${encodeURIComponent(job.id)}/structure`
      + `?path=${encodeURIComponent(path)}`);
    return response.ok ? response.text() : null;
  }

  function stageFor() {
    // `draw` awaits `ensureNgl()` before calling this; the guard covers the trajectory block's own calls, which
    // reach here without one and must report a missing renderer rather than throw on an undefined global.
    if (!viewer || !window.NGL) return null;
    // Created on first use: NGL sizes itself to its host element, and the host is sized for it in run-view.css.
    if (!viewer.runViewStage) viewer.runViewStage = new NGL.Stage(viewer, {backgroundColor: 'white'});
    return viewer.runViewStage;
  }

  // The custom scheme's atom colour: a hex number from the shared family table for a side chain, the backbone yellow
  // for a `BB` bead. It reads the family from the b-factor code the file carries, the same column
  // `BEAD_FAMILY_PARAMETERS` reads, so the picture and the legend are still one table.
  function proteinColour() {
    if (proteinColourScheme === null) {
      proteinColourScheme = window.NGL.ColormakerRegistry.addScheme(function () {
        this.atomColor = atom => {
          if (String(atom.atomname || '').trim().toUpperCase() === BACKBONE_ATOM) {
            return parseInt(BACKBONE_COLOUR.slice(1), 16);
          }
          const family = BEAD_FAMILY_ORDER[Math.round(Number(atom.bfactor) || 0)] || 'unstated';
          return parseInt(BEAD_FAMILY_COLOURS[family].slice(1), 16);
        };
      });
    }
    return proteinColourScheme;
  }

  // The backbone beads' drawn radius, on top of the model's own class: the one knob that makes the chain read as a
  // line rather than as a second set of side-chain-sized beads.
  function shrinkBackboneBeads(structure) {
    if (!structure || !structure.atomStore.radius) return;
    structure.eachAtom(atom => {
      if (String(atom.resname || '').trim().toUpperCase() === PROTEIN_RESIDUE
          && String(atom.atomname || '').trim().toUpperCase() === BACKBONE_ATOM) {
        structure.atomStore.radius[atom.index] *= BACKBONE_BEAD_SCALE;
      }
    });
  }

  // What one loaded structure carries. A file with both residues the writer gives a run's two molecules, and no
  // third residue, is the two-layer picture: the protein as subject and the detergent as context. Anything else --
  // one molecule alone, or a file the route refused so the artifact's own residue names are drawn -- keeps one layer,
  // because a selection split it does not cover would drop beads from the picture.
  function hasBackbone(structure) {
    if (!structure) return false;
    let found = false;
    structure.eachAtom(atom => {
      if (String(atom.resname || '').trim().toUpperCase() === PROTEIN_RESIDUE
          && String(atom.atomname || '').trim().toUpperCase() === BACKBONE_ATOM) found = true;
    });
    return found;
  }

  function beadLayers(structure) {
    const layers = {split: false, backbone: hasBackbone(structure), detergent: false};
    if (!structure) return layers;
    const names = new Set();
    structure.eachAtom(atom => names.add(String(atom.resname || '').trim().toUpperCase()));
    layers.detergent = names.has(DETERGENT_RESIDUE);
    layers.split = layers.detergent && names.has(PROTEIN_RESIDUE)
      && [...names].every(residue => residue === PROTEIN_RESIDUE || residue === DETERGENT_RESIDUE);
    return layers;
  }

  //: A bead's Martini family, read from the same b-factor code `BEAD_FAMILY_PARAMETERS` colours by.
  function familyOf(atom) {
    return BEAD_FAMILY_ORDER[Math.round(Number(atom.bfactor) || 0)] || 'unstated';
  }

  //: The detergent's aliphatic tail: the C family, excluding a virtual site (a TC4 ring site is C too but sits on
  //: the sugar head). This is the record's own tail rule without a round trip to the manifest, which the structure
  //: text the panel already holds does not carry. ponytail: the role is inferred from the rendered file (family +
  //: `VS` name); put the role in its own structure column if a detergent ever names a C-family head bead or a
  //: virtual site that does not end `VS`.
  function isTailBead(atom) {
    return String(atom.resname || '').trim().toUpperCase() === DETERGENT_RESIDUE
      && familyOf(atom) === SCHEMATIC_TAIL_FAMILY
      && !VIRTUAL_SITE_NAME.test(String(atom.atomname || '').trim());
  }

  function detergentTailNames(structure) {
    const names = new Set();
    if (structure) structure.eachAtom(atom => {
      if (isTailBead(atom)) names.add(String(atom.atomname || '').trim());
    });
    return [...names];
  }

  function hasDetergentBonds(structure) {
    const store = structure && structure.bondStore;
    if (!store) return false;
    for (let index = 0; index < store.count; index += 1) {
      const first = structure.getAtomProxy(store.atomIndex1[index]);
      const second = structure.getAtomProxy(store.atomIndex2[index]);
      if (String(first.resname || '').trim().toUpperCase() === DETERGENT_RESIDUE
          || String(second.resname || '').trim().toUpperCase() === DETERGENT_RESIDUE) return true;
    }
    return false;
  }

  //: The head group is every detergent bead that is not a tail: the beads stay, the virtual sites stay, and the
  //: selection is short because the moleculetype names a handful of tail beads rather than hundreds of atoms.
  function headSelection(tails) {
    return tails.length ? `${DETERGENT_RESIDUE} and not .${tails.join(' and not .')}` : DETERGENT_RESIDUE;
  }

  // How a file of this run is drawn. One function because two things are drawn through it -- the structure file and a
  // trajectory series -- and a bead drawn at two different radii in one monitor would say the model changed size.
  function decorate(component, coarse) {
    if (!component) return;
    if (coarse) {
      // A bead's radius is a size class the model states, not the stand-in element's: `ngl-beads.js` is the one
      // table and the one call, so this view draws the same beads as Complexes and the bead editor. The display
      // scale is this panel's own and stated at the call -- `BEAD_SCALE`, 0.3 -- and it multiplies the table's
      // radius on the way onto the structure, which is the value the readout below reports back.
      applyBeadRadii(component.structure, {scale: BEAD_SCALE, sizeOf: atom => {
        const named = sizeClasses && sizeClasses[String(atom.atomname || '').trim().toUpperCase()];
        return named || sizeClassOf(atom);
      }});
      // The backbone is the fold's outline, so it is drawn thinner than the side chains around it. `applyBeadRadii`
      // resets every radius from the model on each draw, so this multiplies that base rather than compounding.
      shrinkBackboneBeads(component.structure);
      // The colour is the bead's own type family, from the code the structure writer puts in the b-factor column
      // of the file this panel serves (`ngl-beads.js` is the one table); a file that carries none draws every
      // bead as family-not-stated rather than as the first family.
      const parameters = {...BEAD_RADIUS_PARAMETERS, ...BEAD_FAMILY_PARAMETERS};
      const layers = beadLayers(component.structure);
      const tails = layers.detergent ? detergentTailNames(component.structure) : [];
      // The detergent is drawn schematically only when it has both a tail to hide and a bond to draw: a file whose
      // route refused the topology keeps its ball-and-stick detergent rather than losing the tail beads into a
      // tube that would have no bonds to draw.
      const schematicTails = layers.detergent && tails.length > 0 && hasDetergentBonds(component.structure);
      // The toggle exists for a picture that has something to draw schematically: a backbone, or a detergent
      // with a bonded tail. A molecule-only run hides it.
      const canSchematic = layers.backbone || schematicTails;
      if (stageControls) stageControls.hidden = !canSchematic;
      if (schematic && canSchematic) {
        // The published figures' picture: the protein is its backbone tube, with no side-chain beads; the
        // detergent keeps its head beads and draws the tail as a thick bond. The tube is a `licorice`
        // representation -- the stick-only form of `ball+stick` -- so it takes the bead's explicit radius and
        // the one scale below. The head beads are a second sphere layer at the detergent's half opacity, so the
        // picture has no side chains, no tail beads, and a tail that reads as one thick line.
        if (layers.backbone) {
          component.addRepresentation('licorice', {sele: `${PROTEIN_RESIDUE} and .${BACKBONE_ATOM}`,
            radiusType: 'explicit', radiusScale: SCHEMATIC_PROTEIN_TUBE,
            colorScheme: proteinColour(), opacity: BACKBONE_OPACITY});
        }
        if (schematicTails) {
          component.addRepresentation('licorice', {sele: DETERGENT_RESIDUE, radiusType: 'explicit',
            radiusScale: SCHEMATIC_TAIL_TUBE, opacity: SCHEMATIC_DETERGENT_OPACITY,
            ...SCHEMATIC_FAMILY_PARAMETERS});
          component.addRepresentation('spacefill', {sele: headSelection(tails), radiusType: 'explicit',
            radiusScale: SCHEMATIC_HEAD_SCALE, opacity: SCHEMATIC_DETERGENT_OPACITY,
            ...SCHEMATIC_FAMILY_PARAMETERS});
        } else if (layers.detergent) {
          component.addRepresentation('ball+stick', {...parameters, sele: DETERGENT_RESIDUE,
                                                     opacity: SCHEMATIC_DETERGENT_OPACITY});
        }
        if (legend) {
          renderBeadLegend(legend, layers.backbone
            ? [{family: 'backbone', label: 'protein backbone (BB)', colour: BACKBONE_COLOUR}]
            : [], SCHEMATIC_FAMILY_COLOURS);
        }
      } else if (layers.split) {
        // The protein is the subject and the detergent is context: the same family palette, the protein solid and
        // the micelle at `DETERGENT_OPACITY`. The backbone's own yellow sits on top of the family key as a sixth
        // legend entry, so the fold is the dark line a reader follows and every other bead keeps its family.
        if (layers.backbone) {
          // NGL has one opacity per representation, so the backbone beads are their own sphere layer at
          // `BACKBONE_OPACITY`; the side chains are a second sphere layer, and one cylinder-only layer over the
          // whole protein draws the bonds -- including every backbone-to-side-chain bond, which a selection that
          // leaves those atoms out would silently drop.
          const backbone = `${PROTEIN_RESIDUE} and .${BACKBONE_ATOM}`;
          component.addRepresentation('spacefill', {sele: backbone, radiusType: 'explicit', radiusScale: 1,
                                                    colorScheme: proteinColour(), opacity: BACKBONE_OPACITY});
          component.addRepresentation('spacefill', {sele: `${PROTEIN_RESIDUE} and not .${BACKBONE_ATOM}`,
                                                    radiusType: 'explicit', radiusScale: 1,
                                                    colorScheme: proteinColour()});
          component.addRepresentation('ball+stick', {...BEAD_RADIUS_PARAMETERS, sele: PROTEIN_RESIDUE,
                                                     cylinderOnly: true, colorScheme: proteinColour()});
        } else {
          component.addRepresentation('ball+stick', {...parameters, sele: PROTEIN_RESIDUE});
        }
        component.addRepresentation('ball+stick', {...parameters, sele: DETERGENT_RESIDUE,
                                                   opacity: DETERGENT_OPACITY});
        if (legend) {
          renderBeadLegend(legend, layers.backbone
            ? [{family: 'backbone', label: 'protein backbone (BB)', colour: BACKBONE_COLOUR}]
            : []);
        }
      } else {
        component.addRepresentation('ball+stick', parameters);
      }
    } else {
      component.addRepresentation('ball+stick', {radiusScale: 0.55, aspectRatio: 2});
    }
    shownComponent = component;
    shownCoarse = coarse;
  }

  async function draw(job, path) {
    // The stage is about to be emptied, and the series component on it belongs to this module's own trajectory block:
    // it is told first, so its player is stopped and its state dropped rather than left pointing at a disposed
    // component. That happens before the first await: NGL is fetched on demand now, so a Play pressed while this
    // structure is still loading would otherwise be invalidated by a detach that the file fetch only delays.
    trajectory.detach();
    // The component the toggle would redraw is being replaced: a click during the load must find nothing rather than
    // a disposed representation set.
    shownComponent = null;
    shownCoarse = false;
    what.textContent = `Loading ${path}…`;
    const coarse = isCoarseGrained(path, job.run_type);
    // The legend is the key to a bead picture, so it appears with one: the family colours are what a coarse-grained
    // file's b-factor column carries, and an all-atom file is drawn in its elements' colours instead.
    if (legend) {
      renderBeadLegend(legend);
      legend.hidden = !coarse;
    }
    // A coarse-grained `.gro` carries no bond records, and this build's GRO parser guesses from distances whatever
    // `inferBonds` says -- measured: the eight mapped beads of a `.gro` came back with four guessed bonds, which the
    // guard below then clears. Either way the picture is beads with no connectivity, while the run's own moleculetype
    // states the bonds: the run structure route is where they become CONECT records, and the answer is read as the
    // PDB it is, so the CONECT branch below draws exactly those bonds with the distance guess off. Every other file
    // keeps the artifact route and the rule in `run-view-structure.js`; a refused route falls back to that path.
    let text = null, served = false;
    if (coarse && structureExtension(path) === 'gro') {
      text = await structureText(job, path);
      served = text !== null;
    }
    let parameters;
    if (served) {
      parameters = {ext: 'pdb', inferBonds: 'none'};
    } else {
      text = await artifactText(job.id, path);
      parameters = loadParameters(text, {path, runType: job.run_type});
    }
    // NGL is fetched on demand: a Run view that is never opened, or opened on a run with no drawable file, must not
    // pay 1.28 MB for a stage it cannot use. The stage itself stays created on first draw (`stageFor`).
    await ensureNgl();
    const renderer = stageFor();
    if (!renderer) {
      what.textContent = 'This page could not start a 3D view. The file\'s own numbers, which do not need a '
        + 'renderer, still hold.';
      readout([['atoms in the file', String(countRecords(text))],
               ['bonds from the file', String(conectCount(text))]]);
      return;
    }
    // The stage is about to be emptied; `draw` already detached the trajectory synchronously, before its first await.
    renderer.removeAllComponents();
    const component = await renderer.loadFile(new Blob([text], {type: 'text/plain'}), {...parameters});
    // A file that states no bonds of its own must be drawn without any, and `inferBonds: 'none'` is not enough on
    // its own for every format: this build's `PdbParser` passes the flag through to `calculateBonds`, but its
    // `GroParser` calls `calculateBonds(structure)` with no argument at all -- measured: the eight mapped beads of
    // a `.gro` came back with four guessed bonds whatever the flag said. So the store is emptied here too, and
    // **only** where the file carries no `CONECT` of its own, so a file that does state its bonds keeps every one.
    if (parameters.inferBonds === 'none' && conectCount(text) === 0) dropBonds(component.structure);
    decorate(component, coarse);
    component.autoView();
    // The picture a trajectory series hides while it is on the stage, and never disposes: it is the structure the
    // table below names, and the reader's place in that table is what the canvas is showing.
    trajectory.structure(component);

    holds.querySelectorAll('tr').forEach((line, index) => {
      line.setAttribute('aria-selected', String(structures[index] && structures[index].path === path));
    });
    const structure = component.structure;
    what.textContent = `${job.id} · ${path} · ${coarse ? 'coarse-grained' : 'all-atom'}.`;
    readout([
      ['atoms drawn', String(structure.atomCount)],
      [served ? "bonds the run's own topology states" : 'bonds the file states', String(conectCount(text))],
      ['bonds the viewer resolved', String(structure.bondCount), 'ok'],
      ['bead radii', coarse
        ? (sizeClasses
            ? `the run's own stages/2_mapping/model.json size classes, drawn at ${BEAD_SCALE}x`
            : `each bead's own size class from the file's element column, drawn at ${BEAD_SCALE}x`)
          + (hasBackbone(structure)
             ? `; backbone ${BACKBONE_BEAD_SCALE}x smaller, ${BACKBONE_OPACITY} alpha` : '')
        : 'not applicable (all-atom)'],
    ]);
  }

  function countRecords(text) {
    return (String(text).match(/^(ATOM|HETATM)/gm) || []).length;
  }

  function readout(cells) {
    readoutHost.replaceChildren(...cells.map(([label, value, kind]) => {
      const cell = document.createElement('span');
      const cap = document.createElement('span');
      cap.className = 'hint';
      cap.textContent = label;
      const strong = document.createElement('b');
      strong.className = kind || '';
      strong.textContent = value;
      cell.append(cap, strong);
      return cell;
    }));
  }

  // The stage measures itself once, so the canvas has to be told when its host changes size; a panel that is not the
  // open one is measured on its return rather than left at the width it was drawn at.
  window.addEventListener('resize', () => { viewer.runViewStage?.handleResize(); });
  document.addEventListener('dashboard:tab', () => { viewer.runViewStage?.handleResize(); });

  return {
    root, side, legend, chooser: combo,
    run: () => selected,
    loadRun: job => { selected = job; combo.set(job); return loadRun(job); },
    // A monitor that was collapsed while NGL was created needs its renderer measured again after it returns.
    resize: () => {
      viewer.runViewStage?.handleResize();
      viewer.runViewStage?.viewer?.requestRender?.();
    },
    // For a run the workspace's own list does not hold -- a link from the Runs table to a run of another
    // workspace -- the monitor still draws it, and this is what says so where the identity line is.
    identify: text => { identity.textContent = text; },
  };
}
