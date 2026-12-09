// The pdc feature's Runs-table decoration: replicas started from one seed are one summary row.
//
// The engine's Runs table is shared shell and stays that way. It dispatches `dashboard:runs` after every render with
// the jobs it drew; this module listens, folds each seed's replicas into one extra row, and keeps the engine's own
// per-replica rows beneath it (collapsed by default). Nothing here reads a run file or writes a record: the summary
// names the same jobs the table already drew, and a replica's Clone/Rename/Delete/Restart controls stay on the engine
// row that owns them.
//
// One row per seed family: the title names the seed, the strip links r1, r2, ... in index order, and **Show replicas**
// reveals the engine's own rows. A family with fewer than two members is left alone -- there is nothing to fold, and
// its one run keeps every action.

const WORKSPACE = location.pathname.split('/').filter(Boolean)[0] || 'protein-detergent';
const OPEN = new Set();
let latestJobs = [];

function replicaTag(job, index) {
  const ordinal = Number(job.replica_index);
  return `r${Number.isFinite(ordinal) && ordinal > 0 ? ordinal : index + 1}`;
}

function duration(seconds) {
  if (!Number.isFinite(seconds) || seconds < 0) return '—';
  const whole = Math.floor(seconds);
  return `${Math.floor(whole / 3600)}h ${Math.floor(whole % 3600 / 60)}m ${whole % 60}s`;
}

//: The seed families this render holds, each with its members in replica order. A single replica is not a family.
function families(jobs) {
  const groups = new Map();
  for (const job of jobs) {
    const seed = job.seed_run_id || job.settings?.seed_run_id;
    if (!seed) continue;
    if (!groups.has(seed)) groups.set(seed, []);
    groups.get(seed).push(job);
  }
  return [...groups.entries()]
    .filter(([, members]) => members.length > 1)
    .map(([seed, members]) => ({
      seed,
      members: [...members].sort((left, right) => {
        const first = Number(left.replica_index), second = Number(right.replica_index);
        if (Number.isFinite(first) && Number.isFinite(second) && first !== second) return first - second;
        return String(left.label || left.id).localeCompare(String(right.label || right.id));
      }),
    }));
}

function groupCardFor(table, seed) {
  return [...table.children].find(card => card.classList?.contains('job-family') && card.dataset.family === seed)
    || null;
}

function jobCardFor(table, id) {
  return [...table.children].find(card => card.classList?.contains('job') && !card.classList.contains('job-family')
    && card.dataset.id === id) || null;
}

function groupStatus(members) {
  const statuses = [...new Set(members.map(job => String(job.status || '—')))];
  return statuses.length === 1 ? {value: statuses[0], text: `${members.length} ${statuses[0]}`}
    : {value: 'mixed', text: `${members.length} runs · mixed`};
}

function paint(card, seed, members) {
  const seedJob = latestJobs.find(job => job.id === seed);
  const title = seedJob?.label || seed;
  const first = members[0];
  const planned = members.reduce((total, job) => total + (Number(job.replica_ns) || 0), 0);
  const status = groupStatus(members);
  const elapsed = members.reduce((total, job) => total + (Number(job.elapsed_seconds) || 0), 0);

  card.replaceChildren();
  const row = document.createElement('tr');
  row.className = 'run-row job-family-row';

  const summary = document.createElement('td');
  summary.className = 'run-summary';
  summary.dataset.label = 'Run';
  const identity = document.createElement('div');
  identity.className = 'run-identity';
  const heading = document.createElement('h3');
  heading.className = 'job-title';
  heading.textContent = `${title} · replicas`;
  const meta = document.createElement('span');
  meta.className = 'job-meta hint';
  meta.textContent = `${members.length} replicas${planned ? ` · ${planned} ns planned` : ''}`;
  identity.append(heading, meta);
  const strip = document.createElement('ol');
  strip.className = 'job-family-members';
  strip.setAttribute('aria-label', 'Replicas in this family');
  members.forEach((job, index) => {
    const item = document.createElement('li');
    const link = document.createElement('a');
    link.href = `/${WORKSPACE}/run-view?run=${encodeURIComponent(job.id)}`;
    link.textContent = replicaTag(job, index);
    link.title = job.label || job.id;
    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.dataset.status = String(job.status || '');
    badge.textContent = String(job.status || '—');
    item.append(link, badge);
    strip.append(item);
  });
  summary.append(identity, strip);

  const statusCell = document.createElement('td');
  statusCell.className = 'run-status';
  statusCell.dataset.label = 'Status';
  const badge = document.createElement('span');
  badge.className = 'badge job-status';
  badge.dataset.status = status.value;
  badge.textContent = status.text;
  statusCell.append(badge);

  const molecule = document.createElement('td');
  molecule.className = 'job-molecule';
  molecule.dataset.label = 'Molecule';
  molecule.textContent = first?.molecule_name || first?.detergent || '—';

  const method = document.createElement('td');
  method.className = 'job-method';
  method.dataset.label = 'Method';
  method.textContent = first?.method || '—';

  const created = document.createElement('td');
  created.className = 'job-created';
  created.dataset.label = 'Created';
  created.textContent = first?.created ? new Date(first.created).toLocaleString() : '—';

  const length = document.createElement('td');
  length.className = 'job-elapsed';
  length.dataset.label = 'Duration';
  length.textContent = elapsed ? duration(elapsed) : '—';

  const actions = document.createElement('td');
  actions.className = 'run-actions';
  actions.dataset.label = 'Actions';
  const toolbar = document.createElement('div');
  toolbar.className = 'toolbar';
  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'secondary job-family-toggle';
  const open = OPEN.has(seed);
  toggle.setAttribute('aria-expanded', String(open));
  toggle.textContent = open ? 'Hide replicas' : 'Show replicas';
  toggle.addEventListener('click', () => {
    if (OPEN.has(seed)) OPEN.delete(seed); else OPEN.add(seed);
    sync();
  });
  toolbar.append(toggle);
  actions.append(toolbar);

  row.append(summary, statusCell, molecule, method, created, length, actions);
  card.append(row);
}

function sync() {
  const table = document.querySelector('#jobs');
  if (!table) return;
  const familiesNow = families(latestJobs);
  const seeds = new Set(familiesNow.map(family => family.seed));
  for (const card of [...table.children]) {
    if (card.classList?.contains('job-family') && !seeds.has(card.dataset.family)) card.remove();
  }
  // A family that is gone, or has shrunk to one member, gives its engine rows back.
  for (const card of [...table.children]) {
    if (card.classList?.contains('job') && !card.classList.contains('job-family') && card.dataset.id) {
      card.hidden = false;
    }
  }
  for (const {seed, members} of familiesNow) {
    const cards = members.map(job => jobCardFor(table, job.id)).filter(Boolean);
    if (cards.length < 2) {
      groupCardFor(table, seed)?.remove();
      continue;
    }
    let card = groupCardFor(table, seed);
    if (!card) {
      card = document.createElement('tbody');
      card.className = 'job job-family';
      card.dataset.family = seed;
    }
    paint(card, seed, members);
    cards[0].before(card);
    let anchor = card;
    for (const member of cards) {
      anchor.after(member);
      anchor = member;
    }
    const open = OPEN.has(seed);
    for (const member of cards) member.hidden = !open;
  }
}

document.addEventListener('dashboard:runs', event => {
  latestJobs = Array.isArray(event.detail?.jobs) ? event.detail.jobs : [];
  sync();
});
