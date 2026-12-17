// The header resource meter: how many GPUs and CPU cores active runs are using right now.
//
// The answer comes from `/api/resources`, the coordinator's own view of active runs -- not an OS load probe -- so it
// matches what admission will allow. The meter starts at boot and refreshes every ten seconds while the page is
// visible; a failed read keeps the last values (or the waiting text) rather than inventing a zero.
import { api, setText } from './shared.js';

const INTERVAL_MS = 10000;

export function initResourceMeter() {
  const meter = document.querySelector('#resource-meter');
  if (!meter) return {refresh: () => Promise.resolve()};
  const gpuText = meter.querySelector('#resource-gpus');
  const cpuText = meter.querySelector('#resource-cpu');
  let inFlight = false;

  function paint(answer) {
    const gpus = answer.gpus || {};
    const cpu = answer.cpu || {};
    const usedGpus = Number(gpus.used) || 0;
    const totalGpus = Number(gpus.total) || 0;
    const usedCores = Number(cpu.used) || 0;
    const totalCores = Number(cpu.total) || 0;
    const logicalUsed = Number(cpu.logical_used) || 0;
    const logicalTotal = Number(cpu.logical_total) || 0;
    const runs = Number(answer.runs) || 0;
    setText(gpuText, `GPU ${usedGpus}/${totalGpus}`);
    setText(cpuText, `CPU ${usedCores}/${totalCores} cores`);
    const parts = [`${runs} active ${runs === 1 ? 'run' : 'runs'}`];
    if (totalGpus) parts.push(`${usedGpus} of ${totalGpus} GPUs in use`);
    parts.push(`${usedCores} of ${totalCores} CPU cores reserved`);
    if (logicalTotal) parts.push(`${logicalUsed} of ${logicalTotal} logical CPUs`);
    meter.title = parts.join(' · ');
    meter.dataset.state = usedGpus || usedCores ? 'busy' : 'idle';
  }

  async function refresh() {
    if (inFlight || document.hidden) return;
    inFlight = true;
    try {
      paint(await api('/api/resources'));
    } catch (error) {
      meter.dataset.state = 'unknown';
    } finally {
      inFlight = false;
    }
  }

  refresh();
  setInterval(refresh, INTERVAL_MS);
  document.addEventListener('visibilitychange', refresh);
  return {refresh};
}
