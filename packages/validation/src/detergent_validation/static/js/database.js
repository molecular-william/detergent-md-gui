// Database: every saved mapping, its parameterization and every revision, grouped by molecule. This is the one
// place the delete buttons for a mapping, a parameterization and a single revision live; the other panels edit
// models and leave deletion to this page. The page reads GET /api/parameterization/database and calls the existing
// mapping and parameterization delete routes plus DELETE /api/bonded-parameterizations/<name>/revisions/<n>.
import { api, cell, invalidateResource, plural, setText, shortTime } from '/static/js/shared.js';

export function createDatabase() {
  const el = id => document.getElementById(id);
  const state = {data: null, working: false, loading: false, wired: false};
  let statusHost = null;

  const say = message => setText(statusHost || (statusHost = el('database-status')), message);
  const allParameterizations = () => {
    if (!state.data) return [];
    return [...(state.data.molecules || []).flatMap(group => group.parameterizations || []),
            ...(state.data.unattached || [])];
  };
  const parameterization = name => allParameterizations().find(item => item.name === name) || null;
  const mappingEntry = file => (state.data?.molecules || [])
    .flatMap(group => group.mappings || [])
    .find(item => item.file === file) || null;
  const mappingLabel = mapping => mapping ? `${mapping.name || mapping.file} (${mapping.file})` : 'this model';

  function countText(totals) {
    return `${plural(totals.molecules || 0, 'molecule', 'molecules')} · `
      + `${plural(totals.mappings || 0, 'mapping', 'mappings')} · `
      + `${plural(totals.parameterizations || 0, 'parameterization', 'parameterizations')} · `
      + `${plural(totals.revisions || 0, 'revision', 'revisions')}`;
  }

  function mappingRows(group) {
    const nextParameterization = mapping => mapping.parameterization_name
      ? parameterization(mapping.parameterization_name) : null;
    const rows = (group.mappings || []).map(mapping => {
      const held = nextParameterization(mapping);
      const busy = !!held?.busy;
      const disabled = state.working || busy || !mapping.saved;
      const title = state.working
        ? 'A delete is already in progress.'
        : busy
          ? 'A fit of this parameterization is running: cancel it before deleting the mapping.'
          : !mapping.saved
            ? 'This mapping is built into the project and cannot be deleted here.'
            : `Delete the saved mapping ${mapping.name || mapping.file} (${mapping.file}).`;
      const parameterizationCell = mapping.parameterization_name
        ? `<span class="mono">${cell(mapping.parameterization_name)}</span>`
          + (held ? ` <span class="hint">${held.revisions.length} revision${held.revisions.length === 1 ? '' : 's'}</span>` : '')
        : '<span class="hint">none yet</span>';
      const stateCell = mapping.error
        ? `<span class="badge warn">unreadable</span> <span class="hint">${cell(mapping.error)}</span>`
        : mapping.saved ? '<span class="badge">saved</span>' : '<span class="badge">built in</span>';
      return `<tr data-mapping-file="${cell(mapping.file)}">
        <td>${cell(mapping.name || mapping.file)}</td>
        <td class="mono">${cell(mapping.file)}</td>
        <td>${parameterizationCell}</td>
        <td>${stateCell}</td>
        <td class="actions"><button type="button" class="secondary danger" data-delete="mapping"
          data-file="${cell(mapping.file)}"${disabled ? ' disabled' : ''} title="${cell(title)}">Delete mapping</button></td>
      </tr>`;
    }).join('');
    return `<div class="table-scroll"><table>
      <caption class="sr-only">Saved mappings for ${cell(group.name)}</caption>
      <thead><tr><th>Name</th><th>File</th><th>Parameterization</th><th>State</th><th><span class="sr-only">Actions</span></th></tr></thead>
      <tbody>${rows || '<tr><td colspan="5" class="hint">No saved mappings for this molecule yet.</td></tr>'}</tbody>
    </table></div>`;
  }

  function revisionRows(record) {
    const current = record.current;
    const rows = [...(record.revisions || [])]
      .sort((a, b) => Number(b.revision || 0) - Number(a.revision || 0))
      .map(revision => {
        const isCurrent = revision.current || revision.revision === current;
        const disabled = state.working || record.busy;
        const title = state.working
          ? 'A delete is already in progress.'
          : record.busy
            ? 'A fit is running for this parameterization: cancel it before deleting a revision.'
            : `Delete revision ${revision.revision} of ${record.name}.`;
        return `<tr data-revision="${cell(revision.revision)}">
          <td class="num">${cell(revision.revision)}</td>
          <td>${cell(revision.engine_label || revision.engine || 'unknown source')}</td>
          <td class="num">${cell(shortTime(revision.created_at) || '—')}</td>
          <td>${isCurrent ? '<span class="badge current">current</span>' : '<span class="badge">earlier</span>'}</td>
          <td class="actions"><button type="button" class="secondary danger" data-delete="revision"
            data-name="${cell(record.name)}" data-revision="${cell(revision.revision)}"
            ${disabled ? 'disabled' : ''} title="${cell(title)}">Delete revision</button></td>
        </tr>`;
      }).join('');
    return `<div class="table-scroll"><table>
      <caption class="sr-only">Revisions of ${cell(record.name)}</caption>
      <thead><tr><th>Revision</th><th>Source</th><th>Created</th><th>State</th><th><span class="sr-only">Actions</span></th></tr></thead>
      <tbody>${rows || '<tr><td colspan="5" class="hint">This parameterization has no revisions.</td></tr>'}</tbody>
    </table></div>`;
  }

  function parameterizationCard(record) {
    const current = record.current == null
      ? '<span class="badge">no revisions</span>'
      : `<span class="badge current">revision ${cell(record.current)} · current</span>`;
    const held = record.mapping_files || [];
    const usedBy = held.length
      ? `used by ${held.length} mapping${held.length === 1 ? '' : 's'}`
      : 'no saved mapping uses this name';
    const disabled = state.working || record.busy;
    const title = state.working
      ? 'A delete is already in progress.'
      : record.busy
        ? 'A fit is running for this parameterization: cancel it before deleting the parameterization.'
        : `Delete the parameterization ${record.name}: all its revisions, fit jobs and staged frames. The saved mapping stays.`;
    return `<div class="database-parameterization" data-parameterization="${cell(record.name)}">
      <div class="database-parameterization-head">
        <strong class="mono">${cell(record.name)}</strong>
        ${current}
        <span class="hint">${cell(usedBy)}</span>
        <span class="grow"></span>
        <button type="button" class="secondary danger" data-delete="parameterization"
          data-name="${cell(record.name)}"${disabled ? ' disabled' : ''} title="${cell(title)}">Delete parameterization</button>
      </div>
      ${revisionRows(record)}
    </div>`;
  }

  function moleculeCard(group) {
    const params = group.parameterizations || [];
    const badge = group.missing
      ? '<span class="badge warn">molecule folder missing</span>'
      : group.kind ? `<span class="badge">${cell(group.kind)} molecule</span>` : '';
    const validity = group.valid === false && !group.missing
      ? ' <span class="badge warn">not valid</span>' : '';
    return `<section class="card database-molecule" data-molecule="${cell(group.molecule_id || '')}">
      <div class="database-molecule-head">
        <h3>${cell(group.name || group.molecule_id || 'Unspecified molecule')}</h3>
        ${badge}${validity}
        <span class="hint database-molecule-meta">${(group.mappings || []).length} mapping${(group.mappings || []).length === 1 ? '' : 's'} · ${params.length} parameterization${params.length === 1 ? '' : 's'}</span>
      </div>
      <h4>Mappings</h4>
      ${mappingRows(group)}
      <h4>Parameterizations</h4>
      ${params.length
        ? params.map(parameterizationCard).join('')
        : '<p class="hint">No parameterization has been built or fitted for this molecule yet.</p>'}
    </section>`;
  }

  function render() {
    const host = el('database-content');
    const counts = el('database-counts');
    const refresh = el('database-refresh');
    if (refresh) refresh.disabled = state.working || state.loading;
    const data = state.data;
    if (!data) {
      if (counts) counts.textContent = state.loading ? 'Reading…' : 'Not loaded';
      if (host) host.innerHTML = '';
      return;
    }
    if (counts) counts.textContent = countText(data.totals || {});
    if (!host) return;
    const molecules = data.molecules || [];
    const unattached = data.unattached || [];
    const cards = molecules.map(moleculeCard).join('');
    const orphan = unattached.length
      ? `<section class="card database-unattached" aria-label="Unattached parameterizations">
          <div class="database-molecule-head"><h3>Unattached parameterizations</h3>
            <span class="hint database-molecule-meta">no saved mapping uses these names</span></div>
          <p class="hint">Records whose mapping was removed or whose mapping file is missing. They can still be deleted
          here rather than disappearing.</p>
          ${unattached.map(parameterizationCard).join('')}
        </section>`
      : '';
    host.innerHTML = (cards + orphan) || '<p class="hint">The database has no mappings or parameterizations yet.</p>';
  }

  async function load({announce = true} = {}) {
    if (state.loading) return;
    state.loading = true;
    if (announce) say('Reading the database…');
    render();
    try {
      state.data = await api('/api/parameterization/database');
      if (announce) say('');
    } catch (error) {
      state.data = null;
      if (announce) say(`The database could not be read: ${error.message}`);
    } finally {
      state.loading = false;
      render();
    }
  }

  function setWorking(working) {
    state.working = working;
    render();
  }

  async function deleteMapping(file) {
    const mapping = mappingEntry(file);
    if (!mapping) return;
    const held = mapping.parameterization_name ? parameterization(mapping.parameterization_name) : null;
    if (held?.busy) {
      say('A fit of this parameterization is running: cancel it before deleting the mapping.');
      return;
    }
    const agreed = window.confirm(
      `Delete the saved mapping ${mappingLabel(mapping)}?\n\n`
      + 'The mapping and any parameterization stored under its name go with it. If another mapping holds the same '
      + 'parameterization, it stays. Runs that already recorded these terms keep their own copy.');
    if (!agreed) return;
    setWorking(true);
    say(`Deleting the mapping ${mapping.file}…`);
    try {
      const answer = await api('/api/mappings/drafts/' + encodeURIComponent(mapping.file), {method: 'DELETE'});
      invalidateResource('/api/mappings');
      const report = answer?.parameterization || {};
      const removed = (report.revisions || []).length;
      const kept = Array.isArray(report.retained_by) ? report.retained_by : [];
      const fate = kept.length
        ? ` Its parameterization is kept, held by ${kept.join(', ')}.`
        : removed ? ` Its parameterization and ${removed === 1 ? 'its single revision' : `its ${removed} revisions`} went with it.` : '';
      await load({announce: false});
      say(`Mapping deleted.${fate}`);
    } catch (error) {
      say(`The mapping was not deleted: ${error.message}`);
    } finally {
      setWorking(false);
    }
  }

  async function deleteParameterization(name) {
    const record = parameterization(name);
    if (!record) return;
    if (record.busy) {
      say('A fit of this parameterization is running: cancel it before deleting the parameterization.');
      return;
    }
    const count = (record.revisions || []).length;
    const label = record.mapping_files?.[0]
      ? mappingLabel(mappingEntry(record.mapping_files[0])) : name;
    const holds = count === 1 ? 'Its single revision goes with it' : `Its ${count} revisions go with them`;
    const agreed = window.confirm(
      `Delete the parameterization ${name} of ${label}?\n\n${holds}, along with the fit jobs and staged frames built `
      + 'for them, and the reference histograms they recorded. The saved mapping is not touched.\n\n'
      + 'Runs that already recorded these terms keep their own copy.');
    if (!agreed) return;
    const body = {confirm: true};
    if (record.current != null) body.revision = record.current;
    setWorking(true);
    say(`Deleting the parameterization ${name}…`);
    try {
      const answer = await api('/api/bonded-parameterizations/' + encodeURIComponent(name), {
        method: 'DELETE', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body),
      });
      const removed = answer?.revisions || [];
      const jobs = answer?.jobs || [];
      const fate = removed.length
        ? `${removed.length === 1 ? 'its single revision' : `its ${removed.length} revisions`} went`
        : 'it held no revisions';
      const built = jobs.length
        ? ` and ${jobs.length === 1 ? 'the fit that built it' : `the ${jobs.length} fits that built them`}` : '';
      await load({announce: false});
      say(`Parameterization deleted: ${fate}${built}. The saved mapping stays.`);
    } catch (error) {
      say(`The parameterization was not deleted: ${error.message}`);
    } finally {
      setWorking(false);
    }
  }

  async function deleteRevision(name, revision) {
    const record = parameterization(name);
    if (!record) return;
    if (record.busy) {
      say('A fit of this parameterization is running: cancel it before deleting a revision.');
      return;
    }
    const target = record.revisions.find(item => item.revision === revision);
    if (!target) return;
    const last = record.revisions.length === 1;
    const wasCurrent = record.current === revision;
    const remaining = record.revisions.filter(item => item.revision !== revision)
      .sort((a, b) => Number(b.revision) - Number(a.revision));
    const nextCurrent = remaining[0]?.revision;
    let warning;
    if (last) {
      warning = `Delete revision ${revision} of ${name}?\n\nIt is the only revision, so the whole parameterization is `
        + 'removed with it, along with its fit jobs, staged frames and recorded reference histograms. The saved '
        + 'mapping stays.\n\nRuns that already recorded these terms keep their own copy.';
    } else if (wasCurrent) {
      warning = `Delete revision ${revision} of ${name}?\n\nIt is current (the revision future runs use), so revision `
        + `${nextCurrent} becomes current. Revision ${revision}, the fit that built it, its stored starting `
        + 'coordinates and its recorded reference histograms go. The other revisions stay.\n\nRuns that already '
        + 'recorded these terms keep their own copy.';
    } else {
      warning = `Delete revision ${revision} of ${name}?\n\nRevision ${revision}, the fit that built it, its stored `
        + `starting coordinates and its recorded reference histograms go. Revision ${record.current} stays current. `
        + 'The other revisions stay.\n\nRuns that already recorded these terms keep their own copy.';
    }
    if (!window.confirm(warning)) return;
    setWorking(true);
    say(`Deleting revision ${revision} of ${name}…`);
    try {
      const answer = await api('/api/bonded-parameterizations/' + encodeURIComponent(name)
        + '/revisions/' + encodeURIComponent(String(revision)), {
        method: 'DELETE', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({confirm: true, expected_current: record.current}),
      });
      await load({announce: false});
      if (answer?.parameterization_removed) {
        say(`Revision ${revision} deleted; it was the last revision, so the parameterization ${name} was removed too. `
          + 'The saved mapping is untouched.');
      } else if (wasCurrent) {
        say(`Revision ${revision} deleted. Revision ${answer?.current} is now current.`);
      } else {
        say(`Revision ${revision} deleted. Revision ${answer?.current} stays current.`);
      }
    } catch (error) {
      say(`Revision ${revision} was not deleted: ${error.message}`);
    } finally {
      setWorking(false);
    }
  }

  function wire() {
    if (state.wired) return;
    state.wired = true;
    el('database-refresh')?.addEventListener('click', () => {
      if (!state.working && !state.loading) load();
    });
    el('database-content')?.addEventListener('click', event => {
      const button = event.target.closest?.('button[data-delete]');
      if (!button || state.working) return;
      const kind = button.dataset.delete;
      if (kind === 'mapping') deleteMapping(button.dataset.file);
      else if (kind === 'parameterization') deleteParameterization(button.dataset.name);
      else if (kind === 'revision') deleteRevision(button.dataset.name, Number(button.dataset.revision));
    });
  }

  async function mount() {
    if (!el('database')) return;
    statusHost = el('database-status');
    wire();
    await load();
  }

  return {mount, reload: () => load()};
}
