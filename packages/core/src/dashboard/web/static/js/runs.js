import { $, $$, storage, setText, notice, api, post, cachedApi, invalidateResource, guarded, DROP, panelIds,
         liveVisible, whenLive, CATALOGUE_MAX_AGE } from './shared.js';
import { renderStageSettings, renderProgressSegments } from './stage-settings.js';
import { renderRunDiagnostics } from './runs-equilibration.js';
import { renderLincsDiagnostics } from './runs-lincs.js';

// Owns run cards, filtering, stage settings and polling. Form changes are callbacks.
// How much of a run is trajectory: the number that tells a reader what deleting it would free. GiB, as the
// workspace's own limits are stated; a run holding none says so instead of showing a misleading zero.
function trajectorySize(bytes) {
  const value = Number(bytes);
  if (!Number.isFinite(value) || value < 0) return null;
  if (value === 0) return 'no trajectories';
  const gb = value / (1024 ** 3);
  if (gb < 0.01) return '<0.01 GB of trajectories';
  const digits = gb >= 100 ? 0 : gb >= 1 ? 1 : 2;
  return `${gb.toFixed(digits)} GB of trajectories`;
}

// GROMACS' own throughput, read from the run's stage logs by the view: one decimal is the precision a reader compares.
// Absent (no log stated it) is not zero, so it omits the segment instead of printing a number the run never made.
function throughput(value) {
  if (typeof value !== 'number' || !Number.isFinite(value) || value < 0) return null;
  return `${value.toFixed(1)} ns/day`;
}

//: How often the run list is re-read, and how long a hidden tab waits before looking again. `window.__runsPollMs` is
//: the browser tier's seam, the same pattern the Run view's pollers use; production is ten seconds, the cadence a
//: running leg's live ns/day is refreshed at.
const pollMilliseconds = () => Number(window.__runsPollMs) || 10000;
const HIDDEN_WAKE_MS = 30000;

export function createRuns({ onClone, onDeleted }) {
  // The narrowing the table is drawn under: one set per checkbox group. An empty set contributes no clause, which is
  // how "nothing ticked" means "everything in this group"; two values in one set are an OR; the sets are AND-ed by
  // the route. The group names are also the query parameter names, so the state reaches the request with no second
  // spelling. A tick applies at once -- there is no Apply button, because a list that disagrees with its boxes is
  // worse than no filter at all.
  const FILTER_GROUPS = ['run_type', 'status', 'method'];
  const GROUP_LABELS = {run_type: 'Run type', status: 'Status', method: 'Method'};
  const SAVED_FILTERS = 'runsFilters';
  const filters = {run_type: new Set(), status: new Set(), method: new Set()};
  const runTypeLabels = new Map(), methodLabels = new Map();

  const activeFilters = () => FILTER_GROUPS.reduce((count, group) => count + filters[group].size, 0);
  function saveFilters() {
    storage.set(SAVED_FILTERS, Object.fromEntries(FILTER_GROUPS.map(group => [group, [...filters[group]]])));
  }
  function restoreFilters() {
    const saved = storage.get(SAVED_FILTERS, null);
    if (!saved || typeof saved !== 'object') return;
    for (const group of FILTER_GROUPS) {
      for (const value of Array.isArray(saved[group]) ? saved[group] : [])
        if (typeof value === 'string') filters[group].add(value);
    }
  }
  // The words a narrowing is described in. A value with no label reads as its stored spelling rather than vanishing
  // from the summary, so the sentence and the request cannot say different things.
  const filterLabel = (group, value) => (group === 'run_type' ? runTypeLabels.get(value) : group === 'method'
    ? methodLabels.get(value) : null) || value;

  function refreshFilterSummary() {
    const count = activeFilters(), badge = $('#runs-filter-count');
    badge.hidden = !count; setText(badge, count ? `${count} active` : '');
    const parts = [];
    for (const group of FILTER_GROUPS) {
      if (!filters[group].size) continue;
      const names = [...filters[group]].map(value => filterLabel(group, value));
      parts.push(`${GROUP_LABELS[group]}: ${filters[group].size > 3 ? `${filters[group].size} selected`
                                                                     : names.join(', ')}`);
    }
    setText($('#runs-filter-summary'),
            parts.length ? parts.join(' \u00b7 ') : 'Nothing narrowed \u2014 every run is listed');
  }

  function onFilterChange(group, input) {
    if (input.checked) filters[group].add(input.value); else filters[group].delete(input.value);
    saveFilters(); refreshFilterSummary();
    runPage = 1; jobsEtag = '';
    refreshJobs().catch(error => notice(error.message));
  }

  function buildOptions(host, group, values) {
    host.replaceChildren(...values.map(value => {
      const label = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox'; input.name = group; input.value = value.name;
      input.checked = filters[group].has(value.name);
      input.onchange = () => onFilterChange(group, input);
      const text = document.createElement('span'); text.textContent = value.label;
      label.append(input, text);
      // The spelling the request sends, beside the name it is read as: a reader who quotes a run type to a colleague
      // can copy a value the route accepts. The two differ only where the vocabulary has a label.
      if (value.label !== value.name) {
        const slug = document.createElement('span'); slug.className = 'filter-slug'; slug.textContent = value.name;
        label.append(slug);
      }
      return label;
    }));
  }

  function syncStatusInputs() {
    const inputs = $$('#runs-filters input[name=status]');
    const available = new Set(inputs.map(input => input.value));
    for (const value of [...filters.status]) if (!available.has(value)) filters.status.delete(value);
    for (const input of inputs) input.checked = filters.status.has(input.value);
  }

  function clearFilters() {
    for (const group of FILTER_GROUPS) filters[group].clear();
    for (const input of $$('#runs-filters input[type=checkbox]')) input.checked = false;
    saveFilters(); refreshFilterSummary();
    runPage = 1; jobsEtag = '';
    refreshJobs().catch(error => notice(error.message));
  }

  // The vocabulary is the server's answer, not a list kept here: a run type a feature registers appears in the boxes
  // without this file being edited. A method list is the values runs actually record; a feature's own method would
  // appear the same way. Nothing narrowed by a value this answer does not offer may survive -- an invisible filter is
  // a table that hides runs with no box to clear it.
  async function loadVocabulary() {
    let answer = null;
    try { answer = await cachedApi('/api/run-filters', {maxAge: CATALOGUE_MAX_AGE}); }
    catch (error) { notice(`Run filters unavailable: ${error.message}`); }
    const available = {run_type: [], method: []};
    if (answer && Array.isArray(answer.types)) {
      for (const type of answer.types) {
        if (!type || !type.name) continue;
        runTypeLabels.set(type.name, type.label || type.name); available.run_type.push(type);
      }
      for (const method of answer.methods || []) {
        if (!method || !method.name) continue;
        methodLabels.set(method.name, method.label || method.name); available.method.push(method);
      }
    }
    for (const group of ['run_type', 'method'])
      for (const value of [...filters[group]])
        if (!available[group].some(option => option.name === value)) filters[group].delete(value);
    buildOptions($('#run-type-filters'), 'run_type', available.run_type);
    buildOptions($('#run-method-filters'), 'method', available.method);
    syncStatusInputs();
    saveFilters(); refreshFilterSummary();
    if (activeFilters()) $('#runs-filters').open = true;
  }

  // The status boxes are the record's own fixed vocabulary, so the shell renders them; this wires them and lets a
  // saved narrowing survive a reload.
  restoreFilters();
  for (const input of $$('#runs-filters input[name=status]')) input.onchange = () => onFilterChange('status', input);
  $('#runs-clear-filters').onclick = clearFilters;
  refreshFilterSummary();

  const cards = new Map();
  function duration(seconds) {
    if (seconds === null || seconds === undefined) return 'Not recorded';
    const n = Math.floor(seconds); return `${Math.floor(n / 3600)}h ${Math.floor(n % 3600 / 60)}m ${n % 60}s`;
  }
  function stageDurationSeconds(start,end) { if (!start || !end) return null; const a=Date.parse(start), b=Date.parse(end); return Number.isFinite(a)&&Number.isFinite(b)&&b>=a ? (b-a)/1000 : null; }
  // A bar a previous render drew as segments goes back to the one fill when this answer is not segmented (or not
  // drawable at all), so a row that stops qualifying does not keep a stale stage bar.
  function resetProgressBar(bar) {
    if (!bar) return;
    bar.classList.remove('segmented');
    delete bar.dataset.segments;
    if (!$('.job-progress-fill', bar)) {
      bar.replaceChildren();
      const fill = document.createElement('span');
      fill.className = 'job-progress-fill';
      bar.append(fill);
    }
  }
  // Two different empty tables: a repository with no runs says how to start one, and a narrowed table that matches
  // nothing says so and offers the way back. Reading "no runs yet" after ticking a box would be a false statement
  // about the workspace.
  function showEmpty(jobs) {
    $('#empty-jobs').hidden = !!jobs.length;
    if (jobs.length) return;
    const cell = $('#empty-jobs td');
    if (!activeFilters()) { cell.textContent = 'No runs yet. Check readiness in New run to get started.'; return; }
    const clear = document.createElement('button');
    clear.type = 'button'; clear.className = 'linkish'; clear.textContent = 'Clear all filters';
    clear.onclick = clearFilters;
    cell.replaceChildren(document.createTextNode('No runs match these filters. '), clear,
                         document.createTextNode('. Runs are never deleted by filtering.'));
  }
  // Which run the rename dialog is open on, and whether its one submit is already in flight: the dialog is one for
  // the whole table, so the identity comes from the card that opened it and a second Enter cannot send a second move.
  let renameTarget = null, renaming = false;
  // A queued rename lives on the run's row, not in this module: a reload or a poll must draw the same marker.
  function queuedRename(job) {
    const pending = job && job.pending_rename;
    if (!pending || typeof pending !== 'object' || !pending.name || pending.name === job.id) return null;
    return pending;
  }
  function updateJobs(jobs) {
    showEmpty(jobs);
    const ids = new Set(jobs.map(job => job.id));
    for (const [id, card] of cards) if (!ids.has(id)) {
      card.remove(); cards.delete(id);
    }
    let previousCard = $('#empty-jobs');
    for (const job of jobs) {
      let card = cards.get(job.id);
      if (!card) {
        card = $('#job-template').content.firstElementChild.cloneNode(true);
        card.dataset.id = job.id; cards.set(job.id, card); $('#jobs').append(card);
        // The one remaining disclosure: the values the run recorded, grouped by stage. It renders lazily on open and
        // refreshes on a polled update, so a queued run shows what it will consume without a second read per row.
        const stageSettings = $('.job-stage-settings', card);
        if (stageSettings) stageSettings.addEventListener('toggle', () => {
          if (stageSettings.open) refreshStageSettings(card, card.job).catch(error => notice(error.message));
        });
        // Its own disclosure, read only on open: the table of completed runs costs no analysis request until a reader
        // asks for the traces, and the polled refresh below keeps an open block current while an attempt runs.
        const diagnostics = $('.job-diagnostics', card);
        if (diagnostics) diagnostics.addEventListener('toggle', () => {
          if (diagnostics.open) {
          renderRunDiagnostics(card, card.job).catch(error => notice(error.message));
          renderLincsDiagnostics(card, card.job).catch(error => notice(error.message));
        }
        });
        for (const action of ['cancel','retry']) $('.job-'+action,card).onclick = async () => {
          try { await post(action === 'cancel' ? `/control/${job.id}/cancel` : `/retry/${job.id}`, {}); await refreshJobs(); }
          catch(error) { notice(error.message); }
        };
        $('.job-clone',card).onclick = async () => {
          try {
            const source = await api(`/api/jobs/${job.id}`);
            await onClone(source);
          } catch(error) { notice(error.message); }
        };
        // A rename moves the run's identity, not its files: the dialog opens on the current name and the server is
        // the one authority on the rule. The input's pattern only catches the obvious typo before a round trip.
        $('.job-rename', card).onclick = () => {
          const current = card.job || job;
          renameTarget = current.id;
          const input = $('#rename-run-name');
          setText($('#rename-run-current'), current.id);
          const pending = queuedRename(current);
          input.value = pending ? pending.name : current.id;
          const pendingLine = $('#rename-run-pending');
          pendingLine.hidden = !pending;
          setText(pendingLine, pending ? (pending.error
            ? `Queued rename to ${pending.name} could not apply: ${pending.error}`
            : `Queued rename to ${pending.name}: it applies when no run or analysis is working.`) : '');
          $('#rename-run-cancel-pending').hidden = !pending;
          input.setCustomValidity('');
          setText($('#rename-run-status'), '');
          renaming = false;
          $('#rename-run-confirm').disabled = false;
          $('#rename-run-confirm').textContent = 'Rename';
          $('#rename-run-dialog').showModal();
          input.select();
        };
        // The door from the table to the Run view panel (`D10`): a link, not a search. It names the run in the
        // query string, and the panel reads `?run=` at mount -- the same deep-link contract Complexes already
        // implements -- so a reader arrives on the run already drawn. The workspace segment comes from this
        // page's own URL because Runs lives in both workspaces and the link must stay in the one being read.
        const viewRun = $('.job-view-run', card);
        const workspace = document.body.dataset.workspace || location.pathname.split('/').filter(Boolean)[0] || 'detergent-validation';
        if (viewRun) viewRun.href = `/${workspace}/run-view?run=${job.id}`;
        // Two doors into the same route, and the body is what tells them apart: `{}` continues the stage that
        // stopped from its own checkpoint and appends to its trajectory, while a stage name restarts from that
        // stage's inputs. The template owns which is which; a page whose shell predates the Resume button simply
        // does not offer it.
        const continueButton = $('.job-continue',card);
        if (continueButton) continueButton.onclick = async () => {
          try { await post(`/api/jobs/${job.id}/resume`,{}); notice('Run continuing from its checkpoint; the trajectory appends to the same run.'); await refreshJobs(); }
          catch(error) { notice(error.message); }
        };
        $('.job-resume',card).onclick = async () => {
          try { await post(`/api/jobs/${job.id}/resume`,{stage:$('.resume-stage',card).value}); notice('Run resumed; current stage files will be executed.'); await refreshJobs(); }
          catch(error) { notice(error.message); }
        };
        $('.job-delete', card).onclick = async event => {
          if (!window.confirm('Delete this run, its console log, and all generated artifacts? This cannot be undone.')) return;
          const button = event.currentTarget; button.disabled = true;
          try {
            await api(`/api/jobs/${job.id}`, {method: 'DELETE'});
            invalidateResource('/api/references'); invalidateResource('/api/storage');
            onDeleted(job.id);
            cards.delete(job.id);
            card.remove(); notice('Run deleted.'); await refreshJobs();
          } catch (error) { notice(error.message); button.disabled = false; }
        };
      }
      card.job=job;
      if (previousCard.nextElementSibling !== card) previousCard.after(card); previousCard = card;
      setText($('.job-title', card), (job.label || `${job.detergent}${job.method ? ` · ${job.method}` : ''}`) + (job.profile === 'draft-smoke' ? ' · Draft smoke test' : ''));
      // The run's identity line: its id, the mdrun device it recorded, how much of it is trajectory and how fast it
      // ran. All four are the manifest's, the run directory's or the run's own logs' facts -- from the view
      // (`views.gpu_name`, `views.performance_ns_per_day`, `layout.trajectory_bytes`), never from the form.
      const size = trajectorySize(job.trajectory_bytes);
      const pending = queuedRename(job);
      const queued = pending ? (pending.error ? `rename to ${pending.name} failed: ${pending.error}` : `rename to ${pending.name} queued`) : null;
      setText($('.job-meta', card), [job.id, queued, job.gpu_name ? `GPU ${job.gpu_name}` : null, size, throughput(job.ns_per_day)].filter(Boolean).join(' · '));
      setText($('.job-molecule', card), job.molecule_name || job.detergent || '—');
      // The same label the filter box offers, from the same server answer: a card's method and the box that narrows
      // to it cannot spell it two ways. A method recorded after that answer arrived reads as its stored spelling
      // until the page's next load -- the same fallback the title line always had.
      setText($('.job-method', card), job.method ? methodLabels.get(job.method) || job.method : '—');
      setText($('.job-created', card), job.created ? new Date(job.created).toLocaleString() : '—');
      setText($('.job-status', card), job.status === 'cancelling' ? 'Cancelling…' : job.status);
      $('.job-status', card).dataset.status = job.status;
      setText($('.job-stage', card), job.stage || 'Queued');
      // A run that declared itself a stub says so on the card, next to the status it
      // would otherwise share with a run that really executed the stage.
      const note = $('.execution-note', card);
      note.hidden = !job.execution_note; setText(note, job.execution_note || '');
      setText($('.job-elapsed', card), duration(job.elapsed_seconds));
      const eta = job.status !== 'running' ? '—' : job.gromacs_eta ? `GROMACS: ${job.gromacs_eta}` : job.gromacs_remaining_seconds !== undefined ? `GROMACS: ${duration(job.gromacs_remaining_seconds)} remaining` : 'Waiting for GROMACS estimate';
      setText($('.job-eta', card), eta);
      $('.job-error', card).hidden = !job.error;
      // The whole message, not its first line: a stage's failure now carries the tail of its own log, and the first
      // line names the stage while the tool's error block follows. `runs.css` keeps the line breaks.
      setText($('.job-error', card), job.error || '');
      $('.job-cancel', card).hidden = !job.can_cancel;
      $('.job-retry', card).hidden = !job.can_retry;
      $('.job-delete', card).hidden = !job.can_delete;
      // And again on every render, because a run becomes continuable (or stops being so) while the page is open.
      // Absent `can_continue` is false: the view that gains the field may land after this page's script does.
      const continueButton = $('.job-continue', card);
      if (continueButton) continueButton.hidden = !job.can_continue;
      $('.job-resume',card).hidden = !job.resume_stages?.length; $('.resume-control',card).hidden = !job.resume_stages?.length;
      const resumeSelect = $('.resume-stage',card), previousStage = resumeSelect.value;
      resumeSelect.replaceChildren(...(job.resume_stages || []).map(name=>new Option(name,name)));
      if ((job.resume_stages || []).includes(previousStage)) resumeSelect.value = previousStage; else if (job.resume_stages?.length) resumeSelect.value = job.resume_stages.at(-1);
      // A polled update reaches an open Stage settings row too: the keyed fetch below is a no-op unless the run moved.
      if ($('.job-stage-settings', card)?.open) refreshStageSettings(card, job).catch(error => notice(error.message));
      // The same for Diagnostics: it is keyed on the run and the attempt, so an unchanged row re-renders nothing.
      if ($('.job-diagnostics', card)?.open) {
        renderRunDiagnostics(card, job).catch(error => notice(error.message));
        renderLincsDiagnostics(card, job).catch(error => notice(error.message));
      }
      // How far the running stage has got. GROMACS' ETA answers "when will this leg end"; a three-leg script stage
      // (min, eq, md) has two thirds of its life before the ETA says anything, and a tool stage never says anything --
      // so the bar counts what the stage's own log states: legs done, and the step within the current one.
      const progress = job.progress || null;
      const progressBar = $('.job-progress', card), progressText = $('.job-progress-text', card);
      if (progress && progress.legs) {
        progressBar.hidden = false;
        // AA runs draw four stage segments from the list payload; every other type keeps the single stage bar.
        const segmented = renderProgressSegments(progressBar, job);
        if (!segmented) resetProgressBar(progressBar);
        const percent = progress.percent;
        const where = `${progress.stage} · ${progress.leg}${progress.steps ? ` ${progress.step ?? 0}/${progress.steps}` : ''}`;
        // The stage bar is still the stage's own fraction; the plan suffix is what makes the queued run's settings
        // visible while it runs. A skipped stage is not counted as active.
        const active = (job.workflow_stages || []).filter(name => !job.workflow_skips?.[name]).length;
        const plan = job.workflow_skips && active ? ` · ${active} active stages` : '';
        if (segmented) {
          // The segments own the bar, its aria value and the current stage's fill; the text line still names the leg.
          progressBar.removeAttribute('data-indeterminate');
          setText(progressText, `${where} · leg ${progress.leg_index} of ${progress.legs}${plan}`);
        } else if (percent == null) {
          progressBar.removeAttribute('aria-valuenow');
          progressBar.dataset.indeterminate = 'true';
          $('.job-progress-fill', progressBar).style.width = '100%';
          progressBar.setAttribute('aria-valuetext', `${where} · running`);
          setText(progressText, `${where} · leg ${progress.leg_index} of ${progress.legs}${plan}`);
        } else {
          progressBar.removeAttribute('data-indeterminate');
          progressBar.setAttribute('aria-valuenow', String(percent));
          progressBar.setAttribute('aria-valuetext', `${where} · ${percent}%`);
          $('.job-progress-fill', progressBar).style.width = `${percent}%`;
          setText(progressText, `${where} · leg ${progress.leg_index} of ${progress.legs} · ${percent}%${plan}`);
        }
      } else {
        resetProgressBar(progressBar);
        progressBar.hidden = true; setText(progressText, '');
      }
      const stageKey = JSON.stringify([job.stages || [],job.status,job.stage,job.workflow_stages,job.workflow_skips]);
      if (card.dataset.stages !== stageKey) {
        const stageMap = new Map((job.stages || []).map(stage => [stage.name, stage]));
        const timeline = $('.workflow-timeline', card); timeline.replaceChildren();
        const names = job.workflow_stages?.length ? job.workflow_stages : (job.stages || []).map(stage => stage.name);
        for (const name of names) {
          const step = document.createElement('li'); step.className = 'timeline-step';
          const record = stageMap.get(name);
          const planned = !record ? job.workflow_skips?.[name] : null;
          const state = record?.status || (planned ? 'skipped'
            : (job.stage === name && ['running','failed','cancelled','cancelling'].includes(job.status) ? job.status : 'pending'));
          step.dataset.status = state; step.tabIndex = 0;
          if (['running', 'cancelling'].includes(state)) step.setAttribute('aria-current', 'step');
          const elapsed = record ? stageDurationSeconds(record.started_at, record.ended_at) : null;
          // A skipped stage's reason is the stage's own words (`skip.json`), carried on the record's error field. Without
          // it the step reads as an unexplained dash -- and "the assessment had nothing to score" is exactly the thing
          // a reader needs to hear when a run completes without a score.
          const why = state === 'skipped' ? ` · ${record?.error || planned || ''}` : '';
          const description = `${name}: ${state}${elapsed !== null ? ' · ' + duration(elapsed) : ''}${why}`;
          step.title = description; step.setAttribute('aria-label', description);
          const dot = document.createElement('span'); dot.className = 'timeline-dot'; dot.setAttribute('aria-hidden', 'true');
          dot.textContent = {completed:'✓', reused:'↗', skipped:'–', failed:'×', cancelled:'■', running:'●', cancelling:'●'}[state] || '';
          const label = document.createElement('span'); label.className = 'timeline-label';
          // Two stages carry two spellings each: stage 2 was named after the tool it used to call, and stage 3 is
          // `CG parameterization` now that it locks the rings, fits, refines and records rather than calling one
          // tool. Runs already on disk record the old words, and a run's manifest is history rather than a page to
          // be rewritten -- so both spellings map to the one abbreviation, and the recorded name still reaches the
          // tooltip and the aria-label, which is why history does not read differently from later runs.
          label.textContent = {'AA reference':'AA ref.', 'trajectory mapping':'Map', 'trajectory mapping (ff_map)':'Map',
                               'CG topology (ff_inter)':'Fit', 'CG parameterization':'Fit', 'CG simulation':'CG run',
                               'CG assessment (ff_assess)':'Assess', 'SASA analysis':'SASA'}[name] || name;
          step.append(dot, label); timeline.append(step);
        }
        card.dataset.stages = stageKey;
      }
    }
  }
  // The row's own full record, read only when its Stage settings disclosure is open. The list payload carries the
  // progress and the segments; the settings are not duplicated there, so this is the one read a row makes for itself.
  async function refreshStageSettings(card, job) {
    const host = $('.stage-settings-host', card);
    if (!host || !job) return;
    const key = JSON.stringify([job.detail_revision, job.revision]);
    if (card.settingsKey === key || card.settingsPending === key) return;
    card.settingsPending = key;
    try {
      const detail = await api('/api/jobs/' + job.id);
      if (card.settingsPending !== key) return;
      renderStageSettings(host, detail);
      card.settingsKey = key;
    } catch (error) {
      if (card.settingsPending === key) {
        host.replaceChildren();
        const line = document.createElement('p'); line.className = 'hint'; line.textContent = error.message;
        host.append(line);
      }
    } finally { if (card.settingsPending === key) card.settingsPending = null; }
  }
  let runPage = 1, jobsEtag = '', pollDelay = pollMilliseconds();
  async function refreshJobs(conditional=false) {
    const query = new URLSearchParams({view:'summary',page:runPage,limit:20,search:$('#run-search').value});
    // One repeated parameter per ticked box. The poll and the user's own read go through this one builder, so a
    // narrowing cannot be dropped by the next tick -- a filtered table that quietly refills with everything is the
    // bug this shape prevents.
    for (const group of FILTER_GROUPS) for (const value of filters[group]) query.append(group, value);
    // One loader for the table: a poll that lands after a newer one is dropped with its
    // answer. A 304 is not an answer, and stays a no-op here.
    const payload = await guarded('runs:jobs', async () => {
      const response = await fetch('/api/jobs?'+query,{headers:conditional && jobsEtag ? {'If-None-Match':jobsEtag} : {},signal:AbortSignal.timeout(10000)});
      if (response.status === 304) return null;
      if (!response.ok) throw new Error(`Run updates failed (${response.status})`);
      return {result: await response.json(), etag: response.headers.get('etag') || ''};
    });
    if (payload === DROP || payload === null) return;
    jobsEtag = payload.etag; updateJobs(payload.result.jobs);
    setText($('#runs-page'),`Page ${payload.result.page} · ${payload.result.total} runs`);
    $('#runs-prev').disabled = payload.result.page <= 1; $('#runs-next').disabled = payload.result.page*payload.result.limit >= payload.result.total;
  }
  $('#runs-prev').onclick = () => { runPage--; jobsEtag=''; refreshJobs().catch(e=>notice(e.message)); };
  $('#runs-next').onclick = () => { runPage++; jobsEtag=''; refreshJobs().catch(e=>notice(e.message)); };
  let searchTimer;
  $('#run-search').oninput = () => { runPage=1; jobsEtag=''; clearTimeout(searchTimer); searchTimer=setTimeout(()=>refreshJobs().catch(e=>notice(e.message)),150); };
  let pollTimer, polling=false;
  async function poll() {
    if(polling) return;
    clearTimeout(pollTimer);
    // A hidden document asks nothing and, unlike a hidden panel, re-arms nothing: `whenLive(poll)` runs the same
    // poll on return, so the table refreshes at once without a timer waking every 30 s to find it still hidden.
    if (document.hidden) return;
    if ($('#'+panelIds().runs).hidden || !liveVisible()) { pollTimer=setTimeout(poll,HIDDEN_WAKE_MS); return; }
    polling=true;
    try { await refreshJobs(true); pollDelay=pollMilliseconds(); setText($('#connection'),`Updated ${new Date().toLocaleTimeString()}`); }
    catch(error) { pollDelay=Math.min(pollDelay*2,60000); setText($('#connection'),`Updates unavailable: ${error.message}. Retrying in ${pollDelay/1000}s.`); }
    finally { polling=false; pollTimer=setTimeout(poll,pollDelay); }
  }
  // One shared listener re-runs this same `poll` on return, so the progress line and its stamp refresh together.
  whenLive(poll);
  async function refreshStorage(force=false) {
    try {
      if(force)invalidateResource('/api/storage');
      const result=await cachedApi(force?'/api/storage?refresh=1':'/api/storage',{maxAge:10000}), gib=n=>(n/1073741824).toFixed(2)+' GiB';
      const text=`Storage: ${gib(result.run_bytes)} / ${gib(result.limits.max_total_bytes)} quota; ${gib(result.disk_free_bytes)} free. ${result.retention_candidates.length} runs older than ${result.limits.retention_days} days for manual review. No automatic deletion.`;
      setText($('#storage-report'),text);
      // Only the engine's New run form carries the mirror; a feature form replaces that markup, so its absence is
      // not an error and must not turn the storage line into one.
      const mirror = $('#new-storage'); if (mirror) setText(mirror, text);
    } catch(error) { setText($('#storage-report'),error.message); }
  }
  $('#refresh-storage').onclick=()=>{refreshStorage(true);refreshUnregistered();};

  // --- copied-in run directories ----------------------------------------------------------------------------------
  // A run is a directory and a job row, and the table reads the row. A directory copied in by hand has no row, so it
  // is invisible until `POST /api/runs/adopt` rebuilds one from its manifest. The banner says that once; its dialog
  // registers the ticked directories. The list is read on mount, on a storage refresh and after an adoption -- not
  // on the poll, because a directory appears only when someone copies one in.
  let unregistered = [];
  const adoptionOrder = run => ({aa_only: 0, osmotic: 1, pdc: 2, cg: 3}[run.run_type] ?? 9);
  const sortUnregistered = () => unregistered.sort((a, b) =>
    adoptionOrder(a) - adoptionOrder(b) || String(a.id).localeCompare(String(b.id)));

  function renderAdoption() {
    const banner = $('#adopt-runs-banner');
    banner.hidden = !unregistered.length;
    if (!unregistered.length) return;
    setText($('#adopt-runs-summary'), `${unregistered.length} run director${unregistered.length === 1 ? 'y is' : 'ies are'}`
      + ' in runs/ but not listed — a run is a directory and a row.');
    $('#adopt-runs').textContent = unregistered.length === 1 ? 'Register copied run…' : 'Register copied runs…';
  }

  async function refreshUnregistered() {
    try {
      const answer = await api('/api/runs/unregistered');
      unregistered = Array.isArray(answer.runs) ? answer.runs : [];
      sortUnregistered();
    } catch (error) {
      unregistered = [];
    }
    renderAdoption();
  }

  function adoptList() {
    const list = $('#adopt-runs-list');
    list.replaceChildren();
    const head = text => { const node = document.createElement('div'); node.className = 'adopt-head'; node.textContent = text; return node; };
    list.append(document.createElement('div'), head('Run'), head('Type'), head('Molecule'), head('Status'));
    for (const run of unregistered) {
      const tick = document.createElement('label');
      const input = document.createElement('input');
      input.type = 'checkbox'; input.name = 'adopt-run'; input.value = run.id; input.checked = true;
      tick.append(input);
      const identity = document.createElement('div');
      const id = document.createElement('b'); id.className = 'adopt-id'; id.textContent = run.id;
      const note = document.createElement('span');
      note.className = 'adopt-sub'; note.dataset.status = run.id;
      note.textContent = run.label || run.status || '';
      identity.append(id, document.createElement('br'), note);
      const type = document.createElement('div'); type.textContent = run.run_type || '—';
      const molecule = document.createElement('div'); molecule.textContent = run.molecule_id || '—';
      const status = document.createElement('div'); status.textContent = run.status || '—';
      list.append(tick, identity, type, molecule, status);
    }
  }

  $('#adopt-runs').onclick = () => {
    setText($('#adopt-runs-status'), '');
    $('#adopt-runs-confirm').disabled = false;
    adoptList();
    $('#adopt-runs-dialog').showModal();
  };
  $('#adopt-runs-cancel').onclick = () => $('#adopt-runs-dialog').close();
  $('#rename-run-cancel').onclick = () => $('#rename-run-dialog').close();
  $('#rename-run-cancel-pending').onclick = async () => {
    if (!renameTarget) return;
    try {
      await api(`/api/jobs/${encodeURIComponent(renameTarget)}/rename`, {method: 'DELETE'});
      $('#rename-run-dialog').close();
      notice('Queued rename cancelled.');
      jobsEtag = '';
      await refreshJobs();
    } catch (error) { setText($('#rename-run-status'), error.message); }
  };
  $('#rename-run-form').onsubmit = async event => {
    event.preventDefault();
    if (renaming || !renameTarget) return;
    const input = $('#rename-run-name'), name = input.value.trim();
    const status = $('#rename-run-status'), confirm = $('#rename-run-confirm');
    if (!name) { setText(status, 'Enter a new name.'); return; }
    renaming = true; confirm.disabled = true; confirm.textContent = 'Renaming…';
    const oldId = renameTarget;
    try {
      const result = await post(`/api/jobs/${encodeURIComponent(oldId)}/rename`, {name});
      if (result.queued) {
        // A busy workspace keeps the run where it is; the queue is on its row and applies when work stops. The
        // page polls, so the card's identity changes here without another action.
        $('#rename-run-dialog').close();
        const waiting = (result.pending_rename && result.pending_rename.name) || name;
        notice(`Rename to ${waiting} queued; it applies when no run or analysis is working.`);
        jobsEtag = '';
        await refreshJobs();
        return;
      }
      // The Run view may be open on the old identity; a reload must not go back to a retired name.
      if (location.search && new URLSearchParams(location.search).get('run') === oldId) {
        const url = new URL(location.href);
        url.searchParams.set('run', result.id);
        history.replaceState(null, '', url);
      }
      $('#rename-run-dialog').close();
      const failures = Array.isArray(result.verification) ? result.verification : [];
      notice(failures.length
        ? `Renamed to ${result.id}. Warning: ${failures.join('; ')}`
        : `Renamed to ${result.id}. The old name is retired; old links no longer work.`);
      jobsEtag = '';
      await refreshJobs();
    } catch (error) {
      setText(status, error.message);
    } finally {
      renaming = false; confirm.disabled = false; confirm.textContent = 'Rename';
    }
  };
  $('#adopt-runs-form').onsubmit = async event => {
    event.preventDefault();
    const chosen = $$('#adopt-runs-list input[name="adopt-run"]:checked').map(input => input.value);
    const status = $('#adopt-runs-status'), confirm = $('#adopt-runs-confirm');
    if (!chosen.length) { setText(status, 'Tick at least one run.'); return; }
    confirm.disabled = true;
    let registered = 0; const failed = [];
    for (const id of chosen) {
      const row = document.querySelector(`[data-status="${id}"]`);
      if (row) { row.classList.remove('failed'); row.textContent = 'verifying…'; }
      try {
        await post('/api/runs/adopt', {run: id});
        registered += 1;
        unregistered = unregistered.filter(run => run.id !== id);
        if (row) { row.textContent = 'registered'; row.classList.remove('failed'); }
        const tick = document.querySelector(`#adopt-runs-list input[value="${id}"]`);
        if (tick) { tick.checked = false; tick.disabled = true; }
      } catch (error) {
        failed.push(`${id}: ${error.message}`);
        if (row) { row.textContent = error.message; row.classList.add('failed'); }
      }
    }
    confirm.disabled = false;
    jobsEtag = '';
    await refreshJobs().catch(error => notice(error.message));
    await refreshUnregistered();
    if (failed.length) {
      setText(status, `Registered ${registered} of ${chosen.length}. ${failed[0]}`);
    } else {
      $('#adopt-runs-dialog').close();
      notice(`Registered ${registered} run${registered === 1 ? '' : 's'}. They are in the table now.`);
    }
  };

  return { refreshJobs, refreshStorage, refreshUnregistered,
    // The panel's own first read, returned so the mount's busy state lasts until the table is filled: a mount that
    // resolves before `/api/jobs` answers would clear the loading line in the same tick it appeared. The filter
    // vocabulary is read first because the boxes are drawn from it, so the first table is already the one the saved
    // boxes ask for.
    async mount() { await loadVocabulary(); return Promise.all([poll(), refreshStorage(), refreshUnregistered()]); }, start() {} };
}
