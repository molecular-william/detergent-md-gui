// A third-party bundle is large and only the panels that draw with it need it, so the shell no longer loads it with
// the page: the template writes each bundle's URL into a `<meta name="<key>-src">`, which keeps the route the single
// definition of where it lives, and a panel that needs to draw asks for it here.
//
// One request per page: panels mount on their own schedules (and some re-render), so concurrent callers share one
// promise rather than inject one script each. That promise lives in this module instance, which is why the element
// in the document is the record two copies of it share.
const loading = new Map();

//: The name each bundle's own refusal sentence states. A key with no label falls back to the key itself.
const LABELS = {ngl: 'NGL', plotly: 'Plotly'};

export function ensureBundle(key, globalName) {
  if (window[globalName]) return Promise.resolve(window[globalName]);
  if (loading.has(key)) return loading.get(key);
  const src = document.querySelector(`meta[name="${key}-src"]`)?.content;
  if (!src) {
    return Promise.reject(new Error(
      `The page states no ${LABELS[key] || key} bundle URL (no meta[name="${key}-src"]).`));
  }
  // The memo is per copy of this module, and a page can hold two -- a panel importing it, and anything else
  // importing it by its own URL. The element is the record they share: one already in the document is waited on,
  // and only when there is none is a script appended.
  let script = document.querySelector(`script[data-${key}]`);
  const created = !script;
  if (!script) {
    script = document.createElement('script');
    script.dataset[key] = 'true';
    script.src = src;
  }
  const promise = new Promise((resolve, reject) => {
    script.addEventListener('load', () => {
      if (window[globalName]) resolve(window[globalName]);
      else reject(new Error(`the bundle at ${src} loaded without defining window.${globalName}`));
    });
    script.addEventListener('error', () => reject(new Error(`the bundle at ${src} could not be fetched`)));
  }).catch(error => {
    // Nothing is left behind for a later attempt to reuse, and the element is taken out of the document: its load
    // and error events have already fired and will not fire again, so leaving it would make every retry a wait on
    // a script that will never speak. A failure is not a load, so the next panel asks again.
    loading.delete(key);
    script.remove();
    throw error;
  });
  loading.set(key, promise);
  if (created) document.head.append(script);
  return promise;
}
