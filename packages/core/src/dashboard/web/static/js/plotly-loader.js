// Plotly's loader: the shape of the fetch, the shared promise and the refusal sentences live in `lazy-bundle.js`,
// and this module keeps the name the panels already import.
import { ensureBundle } from './lazy-bundle.js';

export const ensurePlotly = () => ensureBundle('plotly', 'Plotly');
