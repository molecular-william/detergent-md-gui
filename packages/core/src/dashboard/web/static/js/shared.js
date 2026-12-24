// Stateless DOM, HTTP and browser-persistence helpers shared by the dashboard modules.
const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const storage = {
  get(key, fallback = null) { try { return JSON.parse(localStorage.getItem('ddm.' + key)) ?? fallback; } catch { return fallback; } },
  set(key, value) { try { localStorage.setItem('ddm.' + key, JSON.stringify(value)); } catch {} }
};
const setText = (node, value) => { const text = String(value ?? ''); if (node.textContent !== text) node.textContent = text; };
const plural = (count, one, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;
function paragraph(className, text) {
  const node = document.createElement('p');
  node.className = className;
  node.textContent = text;
  return node;
}

// Numbers that come from an analysis record: `Number(null)` is 0 and `Number('')` is 0, so a record with no value
// must stay absent rather than become a zero.
const number = value => {
  if (value === null || value === undefined || value === '') return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
};
// `fixed` and `thousands` state an em dash for an absent value rather than a number nobody measured.
const fixed = (value, digits = 2) => {
  const parsed = number(value);
  return parsed === null ? '—' : parsed.toFixed(digits);
};
const thousands = value => {
  const parsed = number(value);
  return parsed === null ? '—' : String(Math.round(parsed)).replace(/\B(?=(\d{3})+(?!\d))/g, ',');
};
// Text that goes into markup: the four characters that would open a tag or end an attribute are escaped.
const cell = value => String(value ?? '').replace(/[&<>"]/g, character => (
  { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[character]));
// One CSV field: quoted only when it carries a delimiter, quote or newline, with quotes doubled.
const csvCell = value => {
  const text = String(value ?? '');
  return /[",\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
};
// An ISO timestamp as the panel states it: date and minute, with the `T` said as a space.
const shortTime = value => String(value ?? '').replace('T', ' ').slice(0, 16);
// The two production legs named as extension legs; a record whose stage directory is any other leg is a fallback.
const extensionLeg = body => /^(?:08_extension|4_extension)$/.test(String(body?.leg?.stage_directory || ''));
function notice(message) { setText($('#notice'), message); $('#notice').hidden = !message; }
async function api(path, options = {}) {
  const {timeoutMs = 10000, ...init} = options;
  const timeout=AbortSignal.timeout(timeoutMs);
  const response = await fetch(path, {...init, signal:init.signal?AbortSignal.any([timeout,init.signal]):timeout});
  if (response.status === 304) return null;
  const type = response.headers.get('content-type') || '';
  const data = type.includes('json') ? await response.json() : {error: `Request failed (${response.status})`};
  if (!response.ok) { const error=new Error(data.error || `Request failed (${response.status})`); error.status=response.status; if (data.existing !== undefined) error.existing=data.existing; throw error; }
  return data;
}
const post = (path, data) => api(path, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});

// A run's artifact route, one URL builder and one reader. `strict` is the caller's decision: a file a reader opened
// must say why it is missing, while a file a panel asks beside an index that already answered is simply absent.
const artifactUrl = (jobId, path) => `/api/jobs/${encodeURIComponent(jobId)}/artifacts/`
  + String(path).split('/').map(encodeURIComponent).join('/') + '?inline=1';
async function artifactText(jobId, path, {strict = false} = {}) {
  const response = await fetch(artifactUrl(jobId, path));
  if (!response.ok) {
    if (strict) throw new Error(`${path} could not be read (${response.status})`);
    return null;
  }
  return response.text();
}

// Catalogue lists (molecules, mappings, CG models, references) change only through an action that calls
// `invalidateResource`, so a revisit may reuse them for minutes rather than seconds. Run state, a queue answer and a
// generated figure are live and never cached under this window.
const CATALOGUE_MAX_AGE = 5 * 60 * 1000;

// Share in-flight loads, keep successful GETs briefly, and never retain failures.
const resources = new Map();
function loadOnce(key, loader, {maxAge=Infinity}={}) {
  const cached=resources.get(key);
  if(cached && (!cached.settled || Date.now()-cached.updated < maxAge))return cached.promise;
  const entry={settled:false,updated:0};
  entry.promise=Promise.resolve().then(loader).then(value=>{
    entry.settled=true;entry.updated=Date.now();return value;
  }, error=>{if(resources.get(key)===entry)resources.delete(key);throw error;});
  resources.set(key,entry);
  return entry.promise;
}
function cachedApi(path, options={}) { return loadOnce(path,()=>api(path),options); }

// The molecule select the two Bond Interactions panes share: every all-atom molecule the catalogue offers, in the
// shell's cache window, plus the caller's own options last -- a composition is a CG model, a different kind of thing.
// The previous choice survives a refill; otherwise `preferred` is chosen, and otherwise the first option.
async function fillMoleculeOptions(select, {extra = [], preferred, familySelect = null} = {}) {
  let list = [], catalogueFamilies = [];
  try {
    const answer = await cachedApi('/api/molecules', {maxAge: CATALOGUE_MAX_AGE});
    list = (answer.molecules || []).filter(record => record.kind !== 'cg');
    catalogueFamilies = answer.families || [];
  } catch { list = []; }
  if (familySelect) {
    const families = catalogueFamilies.length ? catalogueFamilies.slice()
      : [...new Set(list.map(record => record.family).filter(Boolean))];
    const previousFamily = familySelect.value;
    familySelect.replaceChildren(...families.map(family => new Option(family, family)));
    let chosenFamily = previousFamily;
    if (!families.includes(chosenFamily)) {
      const wanted = preferred && list.find(record => record.id === preferred)?.family;
      chosenFamily = families.includes(wanted) ? wanted : (families[0] || '');
    }
    familySelect.value = chosenFamily;
  }
  const family = familySelect ? familySelect.value : '';
  const visible = list.filter(record => !family || record.family === family);
  const previous = select.value;
  select.replaceChildren(...visible.map(record => new Option(record.name || record.id, record.id)), ...extra);
  const has = value => [...select.options].some(option => option.value === value);
  if (has(previous)) select.value = previous;
  else if (preferred && has(preferred)) select.value = preferred;
  else if (select.options.length) select.selectedIndex = 0;
}
// Latest-wins loader: one generation per key. A superseded answer comes back as DROP rather
// than as a never-settling promise, because callers await these loaders -- the poll loops and
// the tests do -- and a promise that never settles hangs them. A superseded failure is
// dropped with it, instead of raising an error about an answer the caller has replaced.
// Callers keep their own checks for conditions that are not generations (a paused console).
const DROP = Symbol('superseded');
const generations = new Map();
function guarded(key, loader) {
  const token = (generations.get(key) || 0) + 1;
  generations.set(key, token);
  const current = () => generations.get(key) === token;
  return Promise.resolve().then(loader).then(
    value => (current() ? value : DROP),
    error => { if (current()) throw error; return DROP; }
  );
}
function invalidateResource(prefix) {
  for(const key of resources.keys())if(key.startsWith(prefix))resources.delete(key);
  document.dispatchEvent(new CustomEvent('dashboard:resources-changed',{detail:{prefix}}));
}

// Live polling shares one question and one listener. A page is live when it is on screen and online; every
// poller gates its timer on this and re-arms through `whenLive` when the reader comes back. A resumed poll runs
// the panel's own read, so the progress line and its "Updated" stamp come from the same answer.
const liveVisible = () => !document.hidden && navigator.onLine;
// The Run view's own two blocks poll and resume together: one interval knob (`window.__runViewPollMs` is the browser
// tier's seam) and one "is the run view on screen" answer, so the analysis card and the trajectory block cannot disagree.
const pollMilliseconds = defaultMs => Number(window.__runViewPollMs) || defaultMs;
function liveShown() {
  const section = document.getElementById(panelIds()['run-view']);
  return liveVisible() && !!section && !section.hidden;
}
const resumers = new Set();
function whenLive(fn) { resumers.add(fn); return () => resumers.delete(fn); }
for (const event of ['visibilitychange', 'online']) window.addEventListener(event, () => {
  if (liveVisible()) for (const fn of [...resumers]) fn();
});
// Same-path requests inside one tick share one in-flight promise and leave nothing behind once it settles:
// `maxAge: 0` expires the settled entry, so live state is never served from a cache.
const liveApi = path => loadOnce(path, () => api(path), {maxAge: 0});

// The DOM id each panel's section carries, written by the template from the registry (`web/sections.py`). A module
// reads its own id from here instead of repeating the literal, so renaming a panel in the registry reaches every
// module that addresses it: the vocabulary has one owner, and the modules follow it rather than restating it.
// Read per call rather than cached: it is a `getElementById` and a nine-key parse, and a latched lookup has a way to
// be wrong that a fresh one does not.
// Plotly draws its own canvas, so it cannot follow the page's colours from CSS. Every layout a module builds carries
// this: a transparent paper and plot background, so the panel's own surface shows through, and the theme's ink, so a
// dark page does not get Plotly's default near-black labels. A switch after a plot is drawn is handled by `theme.js`,
// which relayouts the plots already on screen.
function plotTheme() {
  const style = getComputedStyle(document.documentElement);
  const ink = style.getPropertyValue('--ink').trim() || '#1c2940';
  return {paper_bgcolor: 'rgba(0,0,0,0)', plot_bgcolor: 'rgba(0,0,0,0)', font: {color: ink}};
}

const panelIds = () => {
  const block = document.getElementById('panel-ids');
  try { return block ? (JSON.parse(block.textContent) || {}) : {}; } catch { return {}; }
};

export { loadOnce, cachedApi, fillMoleculeOptions, invalidateResource, guarded, DROP, CATALOGUE_MAX_AGE, liveVisible, whenLive, liveApi, pollMilliseconds, liveShown,
         $,  $$, storage, setText, paragraph, notice, api, post, plural, number, fixed, cell, csvCell, thousands, shortTime, extensionLeg,
         artifactUrl, artifactText, panelIds, plotTheme };
