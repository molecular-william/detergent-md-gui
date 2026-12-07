// The protein-detergent feature's Run view extension: the file conventions and stage chain of a pdc run.
//
// The panel is shared shell; this module is the part a pdc run needs and no other run does. It is registered with
// `/static/js/run-view.js` at load (`Feature.extension_modules` in `feature.py`), and the shell imports it only when
// this distribution is installed.
//
// Three things live here:
//
//   * the structure rules -- which of a pdc run's files are coarse-grained, which directories hold its stages, and
//     the order its structure files are listed in. The engine has no stage names of its own for this run type; the
//     stage table is this feature's (`layout.py`), and so is the directory spelling its scripts write.
//   * the stage-chain table under a monitor: `/api/jobs/<id>/trajectory` says which legs are one system and where
//     the system is rebuilt, and the table prints that answer. The panel fetches the answer; this module renders it.
//   * a seed's replica family: the runs started from it, their structure records, and the seed's convergence record
//     with its Compute button. It is the seed's card only; `GET /api/pdc/seeds/<id>/family` is its one read.
import { registerRunViewExtension } from '/static/js/run-view.js';
import { api, post, notice, liveShown, whenLive, artifactUrl, fixed, number, plural, shortTime }
  from '/static/js/shared.js';

//: The run type this extension serves.
const RUN_TYPE = 'pdc';

//: The numbered stage layout (`01_prepare/` … `10_backmap/`) and the stage names pdc wrote before the numbering.
//: Both spellings are listed because runs written before the numbering are still live.
const STAGE_DIRECTORIES = [
  '01_prepare/', '02_system/', '03_minimisation/', '04_nvt/', '05_npt/', '06_assessment/', '06_replica/',
  '07_micelle_assessment/', '08_extension/', '09_final_assessment/', '10_backmap/',
  '0_prepare/', '1_system/', '2_minimisation/', '3_nvt/', '4_npt/',
  '2_assessment/', '3_assessment/', '4_extension/', '5_assessment/', '6_backmap/',
];

//: The system a pdc run publishes is the extension's; the legs before it are the boxes it passed through, which is
//: why they rank after it. The micelle assessment's kept system and the back-map's atomistic product are not a
//: system the run simulated, so they rank last.
const RANKS = [
  [/(?:08_extension|4_extension)\/prod\/run\.gro/, 0],
  [/(?:09_final_assessment|5_assessment)\/prod\/run\.gro/, 1],
  [/(?:06_assessment|2_assessment|06_replica)\/prod\/run\.gro/, 2],
  [/(?:05_npt|4_npt)\/system\.gro/, 3],
  [/(?:04_nvt|03_minimisation)\/system\.gro/, 4],
  [/(?:02_system|1_system)\/system\.gro/, 4],
];

function structureRank(path) {
  const text = String(path || '');
  for (const [pattern, rank] of RANKS) if (pattern.test(text)) return rank;
  // A path outside this layout has no opinion; anything this run placed after its boxes ranks last, as it did when
  // the whole table lived in the engine.
  return STAGE_DIRECTORIES.some(directory => text.startsWith(directory)) ? 5 : undefined;
}

//: The run's stage chain, drawn into the sub-panel the shell owns. `isCurrent()` is false once the monitor has
//: moved to another run, so an answer that arrived late writes nothing into the run the reader now holds.
async function runSelected({job, answer, nodes, isCurrent}) {
  if (!isCurrent()) return;
  if (nodes.extension) mountWholeTrajectory(nodes.extension, job, isCurrent);
  if (nodes.extension) mountFamily(nodes.extension, job, isCurrent);
  const rows = (answer && answer.segments) || [];
  const why = (answer && answer.why) || '';
  nodes.table.hidden = false;
  nodes.wrap.hidden = false;
  if (!rows.length) {
    nodes.note.textContent = why;
    return;
  }
  const boundaries = new Map(((answer.boundaries) || []).map(entry => [entry.at, entry]));
  nodes.body.replaceChildren(...rows.map(entry => {
    const line = document.createElement('tr');
    // `== null` rather than a falsy test: a merge group of 0 is a group, and a stage that has none is idle for one
    // of two reasons, which the value names instead of folding them into `true`.
    if (entry.group == null) line.dataset.idle = entry.duplicate_of ? 'duplicate' : 'no-trajectory';
    if (boundaries.has(entry.name)) line.dataset.boundary = 'true';
    const note = boundaries.has(entry.name)
      ? `system rebuilt here: ${entry.atoms} atoms, from ${boundaries.get(entry.name).atoms_from}`
      : (entry.duplicate_of ? `the same trajectory as ${entry.duplicate_of}` : (entry.note || ''));
    const texts = [entry.name,
                   entry.atoms == null ? '—' : String(entry.atoms),
                   entry.trajectory ? entry.trajectory.split('/').pop() : 'none',
                   note];
    texts.forEach((text, index) => {
      const cell = document.createElement(index === 0 ? 'th' : 'td');
      if (index === 0) cell.setAttribute('scope', 'row');
      cell.textContent = text;
      line.append(cell);
    });
    return line;
  }));
  // A `group` is a system, not a trajectory: group 1 on the measured run holds four distinct `.xtc` files, so
  // calling it a trajectory contradicts the table under this sentence.
  const systems = new Set(rows.filter(entry => entry.group != null).map(entry => entry.group)).size;
  nodes.note.textContent = `${rows.length} stage${rows.length === 1 ? '' : 's'} in `
    + `${systems} system${systems === 1 ? '' : 's'}: stages in the same group share one system; `
    + 'a change of group is where the system is rebuilt.';
}


// --------------------------------------------------------------------------------- whole-system trajectory

//: The measured cost of XTC precision, relative to 3 decimals: 91 MB -> 69 MB at 2 decimals on a live slice, and
//: 1 decimal is about a fifth smaller again. The estimate is the honest order of magnitude, never a promise.
const DECIMAL_COST = {1: 0.62, 2: 0.76, 3: 1.0};
//: How often the panel asks while a rebuild runs; a 1.6 GiB conversion takes about a minute.
const WHOLE_POLL_MS = 2000;

function wholeBytes(bytes) {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value < 0) return null;
  const gb = value / (1024 ** 3);
  return gb >= 1 ? `${gb.toFixed(1)} GB` : `${Math.max(1, Math.round(gb * 1000))} MB`;
}

function wholeLine(info) {
  if (!info || !info.bytes) return 'not built';
  const parts = [wholeBytes(info.bytes)];
  if (info.frames) parts.push(`${Number(info.frames).toLocaleString()} × ${info.cadence_ps ?? '?'} ps`);
  return parts.join(' · ');
}

function wholeEstimate(raw, dtPs, decimals) {
  if (!raw || !raw.bytes) return '';
  const ratio = raw.frames && raw.cadence_ps && dtPs ? Math.min(1, raw.cadence_ps / dtPs) : 1;
  const bytes = Math.max(1, raw.bytes * ratio * (DECIMAL_COST[decimals] || 1));
  return `≈ ${wholeBytes(bytes)} · ${(raw.bytes / bytes).toFixed(1)}× smaller`;
}

//: The panel under the Trajectory block: rebuild the derived whole.xtc from the raw one, with the size choices.
//: It is the pdc feature's card because `whole.xtc` is this run type's convention; the engine only gives it the slot.
function mountWholeTrajectory(node, job, isCurrent) {
  if (node.wholeResumeStop) { node.wholeResumeStop(); node.wholeResumeStop = null; }
  node.replaceChildren();
  if (!job || !job.id) return;
  const details = document.createElement('details');
  details.className = 'card whole-trajectory';
  details.open = true;
  details.innerHTML = `
    <summary><span>Whole trajectory</span><span class="summary-meta">…</span></summary>
    <div class="inside">
      <label>Frame step <input class="whole-dt" type="number" min="1" step="1"> ps</label>
      <label>Decimals <select class="whole-decimals"><option>1</option><option>2</option><option>3</option></select></label>
      <span class="estimate"></span>
      <span class="actions">
        <button type="button" class="linkish whole-match">match staged</button>
        <button type="button" class="primary whole-recompute">Recompute</button>
      </span>
    </div>
    <p class="whole-error hint" role="status" hidden></p>`;
  node.append(details);

  const summary = details.querySelector('.summary-meta');
  const dt = details.querySelector('.whole-dt');
  const decimals = details.querySelector('.whole-decimals');
  const estimate = details.querySelector('.estimate');
  const button = details.querySelector('.whole-recompute');
  const match = details.querySelector('.whole-match');
  const error = details.querySelector('.whole-error');
  const path = `/api/pdc/${encodeURIComponent(job.id)}/whole-trajectory`;
  let timer = null;
  let rawInfo = null;
  let announced = null;
  const dtValue = () => rawInfo;

  const paint = answer => {
    if (!isCurrent()) return;
    const raw = answer.raw || null;
    const whole = answer.whole || null;
    const state = (answer.state || {});
    summary.textContent = wholeLine(whole);
    const defaultDt = answer.defaults?.dt_ps ?? 100;
    if (!dt.value) dt.value = String(state.dt_ps ?? defaultDt);
    if (!decimals.dataset.ready) {
      decimals.value = String(state.decimals ?? (answer.defaults?.decimals ?? 2));
      decimals.dataset.ready = '1';
    }
    const running = state.status === 'running';
    button.disabled = running;
    button.textContent = running ? 'Recomputing…' : 'Recompute';
    estimate.textContent = running ? 'converting run.xtc…' : wholeEstimate(raw, Number(dt.value), Number(decimals.value));
    error.hidden = !state.error || running;
    error.textContent = state.status === 'failed' ? state.error : '';
    if (running) arm();
    else if (state.status === 'completed' && announced !== state.finished_at) {
      announced = state.finished_at;
      const sizes = state.before_bytes && state.after_bytes
        ? `${wholeBytes(state.before_bytes)} → ${wholeBytes(state.after_bytes)}` : '';
      notice(`whole.xtc rebuilt${sizes ? ': ' + sizes : ''}. Re-run the analyses and the frame series that read it.`);
    }
  };

  const load = async () => {
    try {
      const answer = await api(path);
      paint(answer);
      return answer;
    } catch (failure) {
      if (isCurrent()) { error.hidden = false; error.textContent = failure.message; }
      return null;
    }
  };

  function arm() {
    if (timer) return;
    // The Run view's own panel is part of "on screen": a card behind another tab asks nothing, and `resume` below
    // arms the next poll when the panel comes back. The 2 s cadence and the stop-on-terminal-state rule are unchanged.
    if (!liveShown()) return;
    timer = setTimeout(async () => {
      timer = null;
      if (!isCurrent() || !liveShown()) return;
      const answer = await load();
      if (answer && (answer.state || {}).status === 'running') arm();
    }, WHOLE_POLL_MS);
  }
  const resume = () => { if (isCurrent() && !timer) arm(); };
  // One listener re-arms on either return: the page becoming live (`whenLive`) or the Run view panel being shown
  // again (`dashboard:tab`, the seam the analysis card and the trajectory block already use).
  const stopLive = whenLive(resume);
  const onTab = () => resume();
  document.addEventListener('dashboard:tab', onTab);
  node.wholeResumeStop = () => { stopLive(); document.removeEventListener('dashboard:tab', onTab); };
  dt.addEventListener('input', () => {
    estimate.textContent = wholeEstimate(dtValue(), Number(dt.value), Number(decimals.value));
  });
  decimals.addEventListener('change', () => {
    estimate.textContent = wholeEstimate(dtValue(), Number(dt.value), Number(decimals.value));
  });
  match.addEventListener('click', () => {
    const raw = dtValue();
    if (raw?.cadence_ps) dt.value = String(Math.round(raw.cadence_ps));
    decimals.value = '3';
    estimate.textContent = wholeEstimate(raw, Number(dt.value), Number(decimals.value));
  });
  button.addEventListener('click', async () => {
    button.disabled = true;
    error.hidden = true;
    try {
      const answer = await post(path, {dt_ps: Number(dt.value), decimals: Number(decimals.value)});
      paint(answer);
      if ((answer.state || {}).status === 'running') arm();
    } catch (failure) {
      button.disabled = false;
      error.hidden = false;
      error.textContent = failure.message;
    }
  });
  load().then(answer => { rawInfo = answer?.raw || null; });
}

// --------------------------------------------------------------------------------- replica family

//: While the convergence analysis is queued or running the card asks again on this cadence, so the published record
//: and its figure appear without the reader re-selecting the run. A hidden panel stops the poll; selecting the run
//: again starts it, which is the same "on screen" rule the whole-trajectory card uses.
const FAMILY_POLL_MS = 4000;
const FAMILY_PENDING = new Set(['queued', 'running']);

function familyPending(convergence) {
  return FAMILY_PENDING.has(String((convergence || {}).status || ''));
}

function familySummary(replicas) {
  if (!replicas.length) return 'no replicas';
  const planned = replicas.reduce((total, replica) => total + (number(replica.replica_ns) || 0), 0);
  return `${plural(replicas.length, 'replica')} · ${fixed(planned, 0)} ns planned`;
}

function structureText(structure) {
  if (structure.published) return `published${structure.attempt ? ` · ${structure.attempt}` : ''}`;
  const status = String(structure.status || '');
  if (status === 'completed') return 'record missing';
  return status || 'not queued';
}

//: One row per replica. The label is the link into that replica's own Run view, and the four numbers beside it are
//: the run's own record: what it was seeded from, how long it runs, and whether the structure record is published.
function familyTable(replicas) {
  const table = document.createElement('table');
  table.className = 'pdc-family-table';
  table.innerHTML = `<caption class="sr-only">The seed's replicas, each an independent production run</caption>
    <thead><tr><th scope="col">Replica</th><th scope="col">Status</th><th scope="col">Length</th>
      <th scope="col">Velocity seed</th><th scope="col">Structure</th></tr></thead>`;
  const body = document.createElement('tbody');
  replicas.forEach(replica => {
    const line = document.createElement('tr');
    const name = document.createElement('th');
    name.scope = 'row';
    const link = document.createElement('a');
    link.href = `?run=${encodeURIComponent(replica.id)}`;
    link.textContent = replica.label || replica.id;
    link.title = 'Open this replica in the Run view';
    name.append(link);
    const status = document.createElement('td');
    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.dataset.status = String(replica.status || '');
    badge.textContent = String(replica.status || '—');
    status.append(badge);
    const length = document.createElement('td');
    length.textContent = number(replica.replica_ns) === null ? '—' : `${fixed(replica.replica_ns, 0)} ns`;
    const velocity = document.createElement('td');
    velocity.textContent = replica.replica_seed == null ? '—' : String(replica.replica_seed);
    const structure = document.createElement('td');
    structure.textContent = structureText(replica.structure || {});
    line.append(name, status, length, velocity, structure);
    body.append(line);
  });
  table.append(body);
  return table;
}

//: `mean ± SEM` for one ensemble digest; an absent SEM stays absent rather than becoming a tight ± 0.
function ensembleText(digest) {
  const mean = number((digest || {}).mean);
  if (mean === null) return '—';
  const sem = number((digest || {}).sem);
  return sem === null ? fixed(mean, 2) : `${fixed(mean, 2)} ± ${fixed(sem, 2)}`;
}

function ensembleCount(digest) {
  return number((digest || {}).count) === null ? '—' : String((digest || {}).count);
}

//: The record's last-window summary: every observable and every RDF peak pair, mean ± SEM across replicas. The
//: per-bin series is deliberately not drawn -- this panel reports the record's summary, not a second chart.
function ensembleTable(convergence) {
  const observables = convergence.observables || [];
  const peaks = convergence.rdf_peaks || [];
  if (!observables.length && !peaks.length) return null;
  const table = document.createElement('table');
  table.className = 'pdc-family-table';
  table.innerHTML = `<caption>Ensemble · last window, mean ± SEM across replicas</caption>
    <thead><tr><th scope="col">Observable</th><th scope="col">Mean ± SEM</th>
      <th scope="col">Replicas</th></tr></thead>`;
  const body = document.createElement('tbody');
  const add = (label, digest) => {
    const line = document.createElement('tr');
    const name = document.createElement('th');
    name.scope = 'row';
    name.textContent = label;
    const value = document.createElement('td');
    value.textContent = ensembleText(digest);
    const count = document.createElement('td');
    count.textContent = ensembleCount(digest);
    line.append(name, value, count);
    body.append(line);
  };
  observables.forEach(item => {
    const window = item.last_window || null;
    const digest = (window && window.ensemble) || item.whole_leg || null;
    const unit = item.unit ? ` (${item.unit})` : '';
    add(`${item.label || item.key}${unit}`, digest);
  });
  peaks.forEach(item => {
    const label = item.label || [item.first, item.second].filter(Boolean).join('→') || item.key;
    add(`${label} · peak r (nm)`, item.peak_nm);
    add(`${label} · peak g`, item.peak_g);
  });
  table.append(body);
  return table;
}

//: One published convergence record: the summary table, the figure the producer wrote, and the record's own first
//: caveat -- which is the one that says it reports numbers and establishes no convergence.
function convergenceSection(convergence, job) {
  const section = document.createElement('div');
  section.className = 'pdc-family-convergence';
  if (!convergence.published) {
    const reason = document.createElement('p');
    reason.className = 'hint pdc-family-reason';
    reason.textContent = convergence.reason || 'No convergence record has been published.';
    section.append(reason);
    return section;
  }
  const heading = document.createElement('h4');
  heading.className = 'pds-heading';
  const fraction = number(convergence.window_fraction);
  heading.textContent = 'Ensemble · last window'
    + (fraction === null ? '' : ` (final ${Math.round(fraction * 100)}% of the common span)`);
  section.append(heading);
  const table = ensembleTable(convergence);
  if (table) section.append(table);
  for (const figure of convergence.figures || []) {
    const frame = document.createElement('figure');
    frame.className = 'pdc-family-figure';
    const image = document.createElement('img');
    image.loading = 'lazy';
    image.src = artifactUrl(job.id, figure.path);
    image.alt = `Replica convergence figure: ${figure.name}`;
    const caption = document.createElement('figcaption');
    caption.textContent = `${figure.name} · from attempt ${convergence.attempt}`;
    frame.append(image, caption);
    section.append(frame);
  }
  const caveat = document.createElement('p');
  caveat.className = 'hint pdc-family-caveat';
  caveat.textContent = (convergence.caveats || [])[0]
    || 'This record reports the numbers and does not declare convergence.';
  section.append(caveat);
  const meta = document.createElement('p');
  meta.className = 'pds-meta';
  meta.textContent = `Attempt ${convergence.attempt} · published ${shortTime(convergence.published_at)} UTC`
    + (convergence.scientifically_validated ? '' : ' · scientifically_validated: false');
  section.append(meta);
  return section;
}

function familyActions(job, convergence, reload, error) {
  const row = document.createElement('div');
  row.className = 'pdc-family-actions';
  const status = String(convergence.status || '');
  const pending = familyPending(convergence);
  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'secondary pdc-family-compute';
  button.disabled = pending || !convergence.ready;
  button.textContent = pending
    ? (status === 'running' ? 'Computing convergence…' : 'Convergence queued…')
    : (convergence.published ? 'Recompute convergence' : 'Compute convergence');
  button.addEventListener('click', async () => {
    button.disabled = true;
    error.hidden = true;
    try {
      // A published record is recomputed only when the reader asks: `refresh=1` steps past the settled attempt.
      const suffix = convergence.published ? '?refresh=1' : '';
      await post(`/api/jobs/${encodeURIComponent(job.id)}/pdc-convergence${suffix}`, {});
      notice('Convergence analysis queued.');
      await reload();
    } catch (failure) {
      button.disabled = false;
      error.hidden = false;
      error.textContent = failure.message;
    }
  });
  const state = document.createElement('span');
  state.className = 'hint pdc-family-state';
  if (pending) state.textContent = `The convergence analysis is ${status}.`;
  else if (convergence.published) state.textContent = `Published · attempt ${convergence.attempt}`;
  else if (convergence.ready) {
    state.textContent = 'Ready: every replica is completed and has published a structure record.';
  }
  row.append(button, state);
  return row;
}

//: The Run view's replica-family card. It is the seed's card only: a replica and a single run have no family to
//: read, so nothing is added for them. The card is re-rendered on each selection rather than duplicated, and every
//: answer is checked against `isCurrent()` before it writes.
function mountFamily(node, job, isCurrent) {
  if (node.pdcFamilyTimer) { clearTimeout(node.pdcFamilyTimer); node.pdcFamilyTimer = null; }
  const previous = node.querySelector('.pdc-family');
  if (previous) previous.remove();
  if (!job || !job.id || String(job.protocol_role || '') !== 'seed') return;

  const card = document.createElement('details');
  card.className = 'card pdc-family';
  card.open = true;
  card.innerHTML = `<summary><span>Replica family</span><span class="summary-meta">…</span></summary>
    <div class="inside">
      <p class="hint pdc-family-role">The seed is the starting state; the replicas are the measurements. Each replica
        starts from the seed's coordinates and topology with its own fresh velocities, so their spread is what the
        protocol measures. This panel reports the numbers the records state and does not declare convergence.</p>
      <div class="pdc-family-body"><p class="hint">Reading the family…</p></div>
    </div>`;
  node.append(card);
  const meta = card.querySelector('.summary-meta');
  const body = card.querySelector('.pdc-family-body');
  const path = `/api/pdc/seeds/${encodeURIComponent(job.id)}/family`;

  async function load() {
    try {
      const answer = await api(path);
      if (isCurrent()) paint(answer);
      return answer;
    } catch (failure) {
      if (isCurrent()) {
        body.replaceChildren(Object.assign(document.createElement('p'),
                                           {className: 'hint pdc-family-error', textContent: failure.message}));
      }
      return null;
    }
  }

  async function refresh() {
    const answer = await load();
    if (answer && familyPending(answer.convergence) && isCurrent()) arm();
    return answer;
  }

  function paint(answer) {
    const replicas = answer.replicas || [];
    meta.textContent = familySummary(replicas);
    const fragment = document.createDocumentFragment();
    fragment.append(familyTable(replicas));
    const convergence = answer.convergence || {};
    fragment.append(convergenceSection(convergence, job));
    const error = document.createElement('p');
    error.className = 'hint pdc-family-error';
    error.setAttribute('role', 'status');
    error.hidden = true;
    fragment.append(error);
    fragment.append(familyActions(job, convergence, refresh, error));
    body.replaceChildren(fragment);
  }

  function arm() {
    if (node.pdcFamilyTimer || !isCurrent() || !liveShown()) return;
    node.pdcFamilyTimer = setTimeout(async () => {
      node.pdcFamilyTimer = null;
      if (!isCurrent() || !liveShown()) return;
      const answer = await load();
      if (answer && familyPending(answer.convergence) && isCurrent()) arm();
    }, FAMILY_POLL_MS);
  }

  load().then(answer => { if (answer && familyPending(answer.convergence)) arm(); });
}

registerRunViewExtension({
  name: RUN_TYPE,
  serves: job => String((job && job.run_type) || '') === RUN_TYPE,
  structure: {
    // A pdc run's structures are beads and its own CONECT records, whichever stage file they came from.
    isCoarseGrained: (path, runType) => String(runType || '') === RUN_TYPE ? true : undefined,
    inStage: path => STAGE_DIRECTORIES.some(directory => String(path || '').startsWith(directory)) ? true : undefined,
    rank: structureRank,
  },
  runSelected,
});
