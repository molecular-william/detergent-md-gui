// The Run view panel: two monitors side by side, each holding a run of its own, in either workspace.
//
// Scoped, never duplicated. The workspace the panel was mounted in decides which run types it offers -- the scope
// arrives in the page (`#run-view-scope`, written from `web/sections.py`'s per-workspace `run_types`) -- and this
// host asks `/api/jobs` for each of those types *by name* rather than paging every run on disk. Every run type is
// drawn here: the monitor draws its structure and lists the chain's own segments under it, because
// `/api/jobs/<id>/trajectory` answers from the run's stage files.
//
// Two runs at once is the point: a coarse-grained run and the atomistic reference it consumed read side by side, so
// a reader can see what a mapping was measured against. `run-view-monitor.js` holds one monitor's work -- its
// structure, its segments, its figures -- and every element id in it is suffixed by side, so two of them in one page
// cannot reach into each other.
//
// What the host owns: the run list (completed runs only), the two combos, and the remembered pair. Nothing here draws
// anything.
//
// A monitor's readout reports what the *renderer* resolved -- atom count and bond count read back off the loaded
// structure -- never what the panel intended to send. A guard asserted only on the request is a guard that cannot
// fail, and both failure modes it exists for (a selection matching nothing, an inference quietly adding bonds)
// render as a plausible picture with a clean console.

import { $, api, panelIds, post, notice, storage } from './shared.js';
import { createMonitor } from './run-view-monitor.js';

// The seam a feature's module imports to register its run type's file conventions and stage chain. Re-exported here
// so the panel a feature extends is the module it names (`/static/js/run-view.js`). The Analysis card's own seam
// (one analysis section per feature group, the notice for a run the group is not defined for, and the card's one
// map) is re-exported from the same place for the same reason.
export { registerRunViewExtension } from './run-view-extension.js';
export {
  analysisMapFor, registerRunViewAnalysisMap, registerRunViewAnalysisNotice, registerRunViewAnalysisSection,
} from './run-view-analysis-extension.js';

//: The route pages the artifact index and caps `limit` at 100, so every request here states its own limit.
const PAGE_LIMIT = 100;
//: Where the pair and the collapse states are remembered, so a comparison a reader returns to reopens as they left
//: it. One key for the panel rather than one per workspace: a run does not move between workspaces.
const STATE_KEY = 'run-view.state';
//: The sides, in the order they are drawn. Two, and only two: a third column was considered and turned down.
const SIDES = ['A', 'B'];

export function createRunView({openClone, openRename, onDeleted, refreshJobs} = {}) {
  const section = () => $('#' + panelIds()['run-view']);
  const grid = $('#run-view-monitors');
  const note = $('#run-view-note');
  const swapButton = $('#run-view-swap');
  const actionsHost = $('#run-view-actions');

  let scope = {slug: '', types: []};
  let runs = [];              // completed runs in this workspace, newest first; mutated in place, never replaced
  let monitors = [];
  let loaded = false;
  //: Only the second monitor has a minimize control. Its remembered state is per side, so a saved layout survives a
  //: reload and a future first-monitor control would need no new key.
  let minimized = {A: false, B: false};

  function remember() {
    const state = storage.get(STATE_KEY, {});
    state.pair = monitors.map(monitor => (monitor.run() || {}).id || '');
    state.minimized = {...minimized};
    state.collapsed = {};
    // Keyed by the element's own id rather than by its position: a block inserted above the sub-panels -- the
    // trajectory block's argument form is one -- would otherwise move every remembered state onto its neighbour,
    // and a reader's layout would open the wrong panel. An id nothing remembers is a panel at its default, closed.
    monitors.forEach(monitor => [...monitor.root.querySelectorAll('details[id]')].forEach(details => {
      state.collapsed[details.id] = !details.open;
    }));
    storage.set(STATE_KEY, state);
  }

  function recalled() {
    const remembered = storage.get(STATE_KEY, null);
    if (remembered) return remembered;
    // The pre-`storage` key carried no prefix; read it once so an open reader keeps its layout.
    try {
      return JSON.parse(localStorage.getItem(STATE_KEY) || '{}') || {};
    } catch (error) {
      return {};
    }
  }

  function readScope() {
    const block = $('#run-view-scope');
    try {
      const parsed = JSON.parse(block ? block.textContent : '{}');
      scope = {slug: parsed.slug || '', types: Array.isArray(parsed.types) ? parsed.types : []};
    } catch (error) {
      scope = {slug: '', types: []};
    }
  }

  async function loadRuns() {
    // Completed runs only, in one request whose `run_type` is appended once per type in scope -- the route reads
    // repeated values as an *or*, so this page still holds its workspace's runs and no other's, with `total`
    // describing them rather than a hidden superset of every run on disk.
    runs.length = 0;
    if (!scope.types.length) {
      note.textContent = 'No run type is registered for this workspace, so there is nothing here to choose.';
      return;
    }
    const query = new URLSearchParams({view: 'summary', limit: String(PAGE_LIMIT), status: 'completed'});
    for (const type of scope.types) query.append('run_type', type);
    let answer = {jobs: []};
    let failure = '';
    try {
      answer = await api(`/api/jobs?${query}`);
    } catch (error) {
      failure = error.message;
    }
    runs.push(...(answer.jobs || [])
      .sort((first, second) => String(second.created || '').localeCompare(String(first.created || ''))
                              || String(second.id || '').localeCompare(String(first.id || ''))));
    note.textContent = failure
      ? `${runs.length} completed run${runs.length === 1 ? '' : 's'} available; some could not be read: ${failure}`
      : `${runs.length} completed run${runs.length === 1 ? '' : 's'} available.`;
    for (const monitor of monitors) monitor.chooser.set(monitor.run());
  }

  function build() {
    // Built once: two monitors, each with its own combo, canvas, segments table and three collapsed panels. The
    // remembered collapse state is applied before the first run is chosen, so a reader's own layout does not flash.
    grid.replaceChildren();
    const state = recalled();
    monitors = SIDES.map(side => {
      const root = document.createElement('div');
      root.className = 'monitor-host';
      grid.append(root);
      const monitor = createMonitor({
        root, side, runs,
        onPick: job => { open(monitor, job).catch(() => {}); },
      });
      [...monitor.root.querySelectorAll('details[id]')].forEach(details => {
        details.open = (state.collapsed || {})[details.id] === false;
        details.addEventListener('toggle', remember);
      });
      return monitor;
    });
    minimized = {A: Boolean((state.minimized || {}).A), B: Boolean((state.minimized || {}).B)};
    applyMinimized();
    const button = minimizeButton();
    if (button) button.addEventListener('click', () => toggleMinimized());
    // The toolbar control stays in view; the second monitor's own header can be below a tall first monitor.
    const toolbar = $('#run-view-second-toggle');
    if (toolbar) toolbar.addEventListener('click', () => toggleMinimized());
    // Bound once with the DOM it acts on: a mount used to add this listener again on every visit.
    if (swapButton) swapButton.addEventListener('click', () => { swap().catch(() => {}); });
  }


  // The selected run's own actions. The ledger keeps Open, Rename, Continue, Cancel (queued or running when the
  // server allows) and Delete per row; this block is where the run's secondary actions live: Clone, Cancel, Retry,
  // Resume, Restart and Delete. It acts
  // on the run in the first monitor,
  // the one a deep link names, and re-reads the job detail whenever that run changes (a polled row cannot tell it
  // what a completed run's can_* fields are).
  let actionsSeq = 0;
  let actionsId = '';
  function workspaceSlug() {
    return document.body.dataset.workspace || location.pathname.split('/').filter(Boolean)[0] || 'detergent-validation';
  }
  async function refreshActions() {
    if (!actionsHost) return;
    const job = monitors[0]?.run();
    const id = (job && job.id) || new URLSearchParams(location.search).get('run') || '';
    if (!id) { actionsHost.hidden = true; actionsHost.replaceChildren(); actionsId = ''; return; }
    const seq = ++actionsSeq;
    let detail = null;
    try { detail = await api('/api/jobs/' + encodeURIComponent(id)); }
    catch (error) { detail = null; }
    if (seq !== actionsSeq) return;
    if (!detail) { actionsHost.hidden = true; actionsHost.replaceChildren(); return; }
    actionsId = id;
    renderActions(detail);
  }
  function renderActions(detail) {
    const line = document.createElement('div'); line.className = 'run-actions-line';
    const identity = document.createElement('div'); identity.className = 'run-actions-id';
    const label = document.createElement('span'); label.className = 'run-actions-label'; label.textContent = 'Run actions';
    const name = document.createElement('strong'); name.className = 'run-actions-name'; name.textContent = detail.label || detail.id;
    const status = document.createElement('span'); status.className = 'badge'; status.dataset.status = detail.status;
    status.textContent = detail.status === 'cancelling' ? 'Cancelling…' : detail.status;
    identity.append(label, name, status);
    if (detail.pending_delete && typeof detail.pending_delete === 'object') {
      const pending = document.createElement('span'); pending.className = 'run-actions-label';
      pending.textContent = detail.pending_delete.error
        ? `delete failed: ${detail.pending_delete.error}` : 'delete queued';
      identity.append(pending);
    }
    const bar = document.createElement('div'); bar.className = 'toolbar';
    const run = async (button, work) => {
      button.disabled = true;
      try { await work(); } catch (error) { notice(error.message); }
      finally { button.disabled = false; refreshActions().catch(() => {}); }
    };
    const button = (text, work) => {
      const node = document.createElement('button'); node.type = 'button'; node.className = 'secondary'; node.textContent = text;
      node.onclick = () => work(node); bar.append(node); return node;
    };
    button('Clone', node => run(node, async () => {
      const source = await api('/api/jobs/' + encodeURIComponent(detail.id));
      openClone?.(source);
    }));
    // Re-read before opening: a queued rename is state on the row, and the block's copy may predate it.
    button('Rename…', async () => {
      let fresh = detail;
      try { fresh = await api('/api/jobs/' + encodeURIComponent(detail.id)); } catch (error) { /* keep the shown copy */ }
      openRename?.(fresh);
    });
    if (detail.can_cancel) button('Cancel', node => run(node, async () => {
      await post('/control/' + encodeURIComponent(detail.id) + '/cancel', {});
      if (refreshJobs) await refreshJobs();
    }));
    if (detail.can_retry) button('Retry', node => run(node, async () => {
      await post('/retry/' + encodeURIComponent(detail.id), {});
      if (refreshJobs) await refreshJobs();
    }));
    if (detail.can_continue) button('Resume', node => run(node, async () => {
      await post('/api/jobs/' + encodeURIComponent(detail.id) + '/resume', {});
      notice('Run continuing from its checkpoint; the trajectory appends to the same run.');
      if (refreshJobs) await refreshJobs();
    }));
    if (detail.can_delete) button('Delete', node => {
      if (!window.confirm('Delete this run, its console log, and all generated artifacts? This cannot be undone.')) return;
      run(node, async () => {
        const answer = await api('/api/jobs/' + encodeURIComponent(detail.id), {method: 'DELETE'});
        if (answer && answer.queued) {
          notice('Delete queued; the run is removed when its detached worker exits.');
          if (refreshJobs) await refreshJobs();
          return;
        }
        onDeleted?.(detail.id);
        if (refreshJobs) await refreshJobs();
        location.href = '/' + workspaceSlug() + '/runs';
      });
    });
    line.append(identity, bar);
    if (Array.isArray(detail.resume_stages) && detail.resume_stages.length) {
      const resume = document.createElement('div'); resume.className = 'resume-control';
      const resumeLabel = document.createElement('label'); resumeLabel.textContent = 'Restart from stage';
      const select = document.createElement('select'); select.className = 'resume-stage';
      for (const stage of detail.resume_stages) select.append(new Option(stage, stage));
      resumeLabel.append(select);
      const restart = document.createElement('button'); restart.type = 'button'; restart.className = 'secondary'; restart.textContent = 'Restart';
      restart.onclick = () => run(restart, async () => {
        await post('/api/jobs/' + encodeURIComponent(detail.id) + '/resume', {stage: select.value});
        notice('Run resumed; current stage files will be executed.');
        if (refreshJobs) await refreshJobs();
      });
      resume.append(resumeLabel, restart);
      line.append(resume);
    }
    actionsHost.replaceChildren(line); actionsHost.hidden = false;
  }

  function minimizeButton(side = 'B') {
    return monitors[1]?.root.querySelector(`#run-view-minimize-${side}`) || null;
  }

  function applyMinimized() {
    const monitor = monitors[1];
    if (!monitor) return;
    const collapsed = Boolean(minimized.B);
    const element = monitor.root.querySelector('.monitor');
    if (element) element.dataset.minimized = String(collapsed);
    grid.classList.toggle('one-column', collapsed);
    const button = minimizeButton();
    if (button) {
      button.textContent = collapsed ? 'Expand' : 'Minimize';
      button.setAttribute('aria-expanded', String(!collapsed));
    }
    const toolbar = $('#run-view-second-toggle');
    if (toolbar) {
      toolbar.textContent = collapsed ? 'Show second monitor' : 'Hide second monitor';
      toolbar.setAttribute('aria-expanded', String(!collapsed));
    }
  }

  function toggleMinimized() {
    minimized.B = !minimized.B;
    applyMinimized();
    remember();
    if (!minimized.B) {
      // NGL measured a zero-width host while collapsed; measure again once the grid has switched back.
      monitors[1].resize();
      requestAnimationFrame(() => monitors[1].resize());
    }
  }

  // A rename success renames the run under the actions block too; the handler has already moved the URL, so a reload
  // opens the new identity rather than a retired one.
  document.addEventListener('dashboard:run-renamed', event => {
    const current = monitors[0]?.run()?.id;
    if (current && current === event.detail.oldId) location.reload();
  });

  // ----------------------------------------------------------------------------------------------- the pair

  async function open(monitor, job) {
    // Every run type is drawn here. What once made this panel unable to draw one was that the run's CG trajectory
    // matched no role in `analysis/runs/layout.py`; a feature registers its layout, so a run's production trajectory
    // resolves, and the segments (which legs merge, and where the system is rebuilt) come from
    // `/api/jobs/<id>/trajectory`.
    await monitor.loadRun(job);
    if (monitor === monitors[0]) refreshActions().catch(() => {});
    remember();
  }

  function referenceOf(job) {
    // The atomistic run a coarse-grained run was measured against, named by the run itself: `reference_run_id` is
    // the only source, and a run that names none is paired with nothing rather than with a guess.
    const wanted = job && (job.reference_run_id || job.reference);
    return runs.find(candidate => candidate.id === String(wanted || '')) || null;
  }

  async function swap() {
    const [first, second] = monitors;
    const left = first.run(), right = second.run();
    if (right) await open(first, right);
    if (left) await open(second, left);
  }

  async function pickInitial() {
    const wanted = new URLSearchParams(location.search).get('run') || '';
    const state = recalled();
    const remembered = (state.pair || []).filter(id => runs.some(job => job.id === id));
    const known = runs.find(job => job.id === wanted);
    const first = known || runs.find(job => job.id === remembered[0])
      || runs.find(job => String(job.run_type) === 'cg') || runs[0];
    if (!first && !wanted) {
      note.textContent = 'No completed run in this workspace yet.';
      refreshActions().catch(() => {});
      return;
    }
    try {
      if (known || !wanted) {
        await open(monitors[0], first);
      } else {
        // A link can name a run this workspace's list does not hold -- a running, failed or blocked run. It is drawn
        // when it has a structure; when it has none, the empty stage says so and the actions block still opens the
        // run's own record, which is where Resume, Cancel and Delete live.
        try {
          await monitors[0].loadRun({id: wanted});
        } catch (error) {
          note.textContent = `${wanted} has no structure to draw yet.`;
        }
        monitors[0].identify(`${wanted} · this run is not in this workspace's scope.`);
      }
      const second = runs.find(job => job.id === remembered[1] && job.id !== first.id)
        || referenceOf(first) || runs.find(job => job.id !== first.id);
      if (second) await open(monitors[1], second);
    } catch (error) {
      note.textContent = `Could not draw this run: ${error.message}`;
    } finally {
      if (!actionsHost || actionsHost.hidden) refreshActions().catch(() => {});
    }
  }

  return {
    mount: async () => {
      if (!loaded) {
        loaded = true;
        readScope();
        build();
        await loadRuns();
        await pickInitial();
        return section();
      }
      // The run list is live and is always re-read; opening the runs above it is not. Re-opening rebuilt both NGL
      // scenes and re-read every analysis the monitors already held.
      await loadRuns();
      const stale = monitors.some(monitor => {
        const id = (monitor.run() || {}).id;
        return !id || !runs.some(job => job.id === id);
      });
      if (stale) await pickInitial();
      return section();
    },
  };
}
