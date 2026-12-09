// The Water–Octanol Transfer door.
//
// It collects the settings `execution/adapters/transfer.py` reads and posts them to `POST /api/transfer/runs` -- one
// run owning two solvent boxes and N lambda windows each, built and sampled by the run type's own driver. Nothing
// scientific is computed here: the model list, its facts, the defaults, the bounds and the finished runs' numbers
// are the server's answers, rendered. The one arithmetic this panel does is the cost line.
//
// Controls are reached through `form.elements` and class hooks, never through panel-only ids: the DOM-id guard
// renders this page's ids in both directions and an id nothing addresses fails it.
import { $, setText, notice, cachedApi, api, post } from '/static/js/shared.js';

//: The measured throughput of a transfer box on this host (`06_windows`'s own logs: 2 477 ns/day for the octanol
//: box). The catalogue's defaults are the run's, not this number's, so the estimate says what it is measured on.
const FALLBACK_NS_PER_DAY = 2400.0;

export function createWaterOctanol() {
  let catalogue = null;
  let wired = false;
  let busy = false;

  const panel = () => $('.transfer-layout');
  const controls = () => (panel() ? panel().elements : {});
  const models = () => (catalogue || {}).models || [];
  const selected = () => models().find(model => model.record === controls().transfer_parameterization?.value) || null;

  function parseLambdas() {
    const text = String(controls().transfer_lambdas_text?.value || '');
    return text.split(/[\s,]+/).filter(Boolean).map(Number);
  }

  function validLambdas(values) {
    if (values.length < 2 || values[0] !== 0 || values[values.length - 1] !== 1) return false;
    return values.every((value, index) => Number.isFinite(value) && (index === 0 || value > values[index - 1]));
  }

  function durations() {
    const production = Number(controls().transfer_production_ns?.value) || 0;
    const equilibration = Number(controls().transfer_equilibration_ns?.value) || 0;
    return {production, equilibration};
  }

  function render() {
    const model = selected();
    const lambdas = parseLambdas();
    const good = validLambdas(lambdas);
    const {production, equilibration} = durations();
    const windows = good ? lambdas.length : 0;
    const total = (production + equilibration) * windows * 2;
    setText($('.transfer-window-count', panel()), String(good ? lambdas.length : '?'));
    setText($('.transfer-pill-windows', panel()), `${good ? lambdas.length : '?'} λ windows`);
    setText($('.transfer-cost-ns', panel()), `${total.toFixed(1)} ns`);
    setText($('.transfer-cost-line', panel()),
      `${good ? lambdas.length : '?'} windows × 2 solvents × ${(production + equilibration).toFixed(1)} ns per window. No trajectory is written: each window keeps its tpr, dhdl and edr.`);
    setText($('.transfer-cost-windows', panel()), String(windows * 2));
    setText($('.transfer-cost-clock', panel()), `≈ ${(total / FALLBACK_NS_PER_DAY * 24).toFixed(1)} h`);
    if (model) {
      setText($('.transfer-fact-molecule', panel()), model.molecule);
      setText($('.transfer-fact-beads', panel()), String(model.beads));
      setText($('.transfer-fact-charge', panel()), String(model.charge));
      setText($('.transfer-fact-frame', panel()), 'mapped.gro');
      setText($('.transfer-summary-model', panel()), `${model.molecule} · rev ${controls().transfer_revision?.value || model.revision}`);
      setText($('.transfer-summary-facts', panel()), `${model.beads} · ${model.charge}`);
      setText($('.transfer-summary-windows', panel()), `${good ? lambdas.length : '?'} per solvent`);
      setText($('.transfer-summary-sampling', panel()), `${(production + equilibration).toFixed(1)} ns × ${windows * 2}`);
    }
    const temperature = Number(controls().transfer_temperature_k?.value) || 0;
    setText($('.transfer-summary-temp', panel()), `${temperature} K`);
    const refusal = $('.transfer-refusal', panel());
    // A model the catalogue refused is not in the list at all; the one refusal the form can state is an unreadable
    // lambda list, so it is stated where the reader is looking.
    const reason = !good && lambdas.length ? 'The λ list must start at 0, end at 1 and strictly increase.' : '';
    refusal.hidden = !reason;
    if (reason) { setText($('strong', refusal), 'The window list cannot be read.'); setText($('span', refusal), reason); }
    const ready = Boolean(model) && good && temperature >= 200 && temperature <= 400;
    const button = $('.transfer-start', panel());
    button.disabled = !ready || busy;
    setText($('.transfer-review-status', panel()), busy ? 'Queuing…' : ready ? 'Ready' : 'Not ready');
  }

  function renderRevisions() {
    const model = selected();
    const select = controls().transfer_revision;
    if (!select) return;
    const revisions = (model && model.revisions) || [];
    select.replaceChildren(...revisions.map(item => new Option(
      `revision ${item.revision}${item.revision === model.revision ? ' · current' : ''}`, String(item.revision))));
    if (model) select.value = String(model.revision);
  }

  async function renderRuns() {
    const body = $('.transfer-run-rows', panel());
    const note = $('.transfer-runs-note', panel());
    try {
      const payload = (await api('/api/jobs?run_type=transfer&view=summary&limit=20')) || {};
      const runs = payload.jobs || [];
      body.replaceChildren();
      for (const run of runs.slice(0, 20)) {
        const row = document.createElement('tr');
        const cells = [run.id.slice(0, 12), run.label || '—', run.status || '—'];
        for (const text of cells) {
          const cell = document.createElement('td');
          cell.textContent = text;
          row.append(cell);
        }
        const result = document.createElement('td');
        if (run.status === 'completed') {
          try {
            const analyses = await api(`/api/jobs/${encodeURIComponent(run.id)}/analyses`);
            const found = (analyses || []).filter(task => task.kind === 'transfer-free-energy' && task.result)
              .pop();
            if (found && found.result) {
              const value = Number(found.result.transfer_kj_mol);
              const uncertainty = Number(found.result.uncertainty_kj_mol);
              const logp = Number(found.result.logp);
              result.textContent = `${value.toFixed(1)} ± ${uncertainty.toFixed(1)} kJ/mol · logP ${logp.toFixed(2)}`;
            }
          } catch (error) {
            result.textContent = '—';
          }
        }
        row.append(result);
        body.append(row);
      }
      setText(note, runs.length ? 'Read from GET /api/jobs?run_type=transfer. The full report is in Run view.'
                                : 'No transfer run yet.');
    } catch (error) {
      setText(note, `The run list could not be read: ${error.message}`);
    }
  }

  async function launch(event) {
    event.preventDefault();
    if (busy) return;
    const model = selected();
    if (!model) return;
    const {production, equilibration} = durations();
    const lambdas = parseLambdas();
    if (!validLambdas(lambdas)) { notice('The λ list must start at 0, end at 1 and strictly increase.'); return; }
    const body = {
      parameterization: model.record,
      revision: Number(controls().transfer_revision?.value || model.revision),
      transfer_lambdas: lambdas,
      transfer_temperature_k: Number(controls().transfer_temperature_k?.value || 300),
      transfer_production_ps: production * 1000,
      transfer_equilibration_ps: equilibration * 1000,
      transfer_box_nm: Number(controls().transfer_box_nm?.value || 6),
      mdrun_ntomp: Number(controls().transfer_mdrun_ntomp?.value || 8),
      mdrun_gpu: Number(controls().transfer_mdrun_gpu?.value || 0),
      mdrun_cpt: Number(controls().transfer_mdrun_cpt?.value || 10),
      profile: 'standard',
    };
    busy = true;
    render();
    try {
      const answer = await post('/api/transfer/runs', body);
      notice(`Transfer run queued: ${answer.molecule}, ${answer.windows} windows, run ${answer.run_id}`);
      busy = false;
      await renderRuns();
    } catch (error) {
      busy = false;
      notice(`The transfer run was not queued: ${error.message}`);
    }
    render();
  }

  function wire() {
    if (wired || !panel()) return;
    wired = true;
    const form = $('.transfer-layout');
    form.addEventListener('input', render);
    form.addEventListener('change', render);
    form.addEventListener('submit', launch);
    controls().transfer_parameterization?.addEventListener('change', () => { renderRevisions(); render(); });
    controls().transfer_revision?.addEventListener('change', render);
  }

  async function mount() {
    if (!panel()) return;
    wire();
    try {
      catalogue = await cachedApi('/api/transfer/catalogue');
    } catch (error) {
      notice(`The transfer catalogue could not be read: ${error.message}`);
      return;
    }
    const select = controls().transfer_parameterization;
    const options = (catalogue.models || []).map(model => new Option(
      `${model.record} · ${model.molecule} · ${model.beads} beads`, model.record));
    select.replaceChildren(...(options.length ? options : [new Option('No parameterized detergent is available', '')]));
    // The first usable model opens selected: the panel is usable without a decision nobody has made yet.
    if (options.length) select.value = options[0].value;
    const defaults = catalogue.defaults || {};
    if (defaults.transfer_temperature_k) controls().transfer_temperature_k.value = defaults.transfer_temperature_k;
    if (defaults.transfer_production_ps) {
      controls().transfer_production_ns.value = Number(defaults.transfer_production_ps) / 1000;
    }
    if (defaults.transfer_equilibration_ps) {
      controls().transfer_equilibration_ns.value = Number(defaults.transfer_equilibration_ps) / 1000;
    }
    if (defaults.transfer_box_nm) controls().transfer_box_nm.value = defaults.transfer_box_nm;
    if (defaults.mdrun_ntomp) controls().transfer_mdrun_ntomp.value = defaults.mdrun_ntomp;
    if (defaults.mdrun_gpu !== undefined) controls().transfer_mdrun_gpu.value = defaults.mdrun_gpu;
    if (defaults.mdrun_cpt) controls().transfer_mdrun_cpt.value = defaults.mdrun_cpt;
    controls().transfer_lambdas_text.value = (catalogue.lambdas || []).map(value => value.toFixed(3)).join(', ');
    renderRevisions();
    render();
    await renderRuns();
  }

  return { mount };
}
