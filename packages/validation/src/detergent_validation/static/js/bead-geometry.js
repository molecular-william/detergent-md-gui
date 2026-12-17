// One mapping's beads over its molecule's atom coordinates, for the panels that draw a 3D parameterization.
// `beadGeometry` returns bead centres in nanometres plus the connectivity edges; `exportNames` translates a
// revision's export names (`B01`) back to the mapping's own bead names.

export const pad = value => String(value).padStart(2, '0');

export function exportNames(mapping) {
  const names = new Map();
  (mapping?.beads || []).forEach((bead, index) => {
    names.set(`B${pad(index + 1)}`, bead.name);
  });
  return names;
}

export function beadGeometry(mapping, context) {
  const atoms = new Map(((context?.atoms) || []).map(atom => [Number(atom.id), atom]));
  const legacyAngstrom = !context?.molecule_id && !context?.snapshot;
  const factor = legacyAngstrom ? 0.1 : 1;
  const centres = new Map();
  for (const bead of mapping?.beads || []) {
    if (bead.virtual_site && !(bead.atoms || []).length) continue;
    const points = (bead.atoms || []).map(id => atoms.get(Number(id))?.xyz).filter(Boolean);
    if (points.length) centres.set(bead.name, points[0].map((_, axis) => points.reduce((sum, point) => sum + point[axis], 0) / points.length));
  }
  for (const bead of mapping?.beads || []) {
    if (!bead.virtual_site || centres.has(bead.name)) continue;
    const site = bead.virtual_site;
    const points = (site.parents || []).map(name => centres.get(name)).filter(Boolean);
    if (!points.length) continue;
    if ((site.kind === '3out' || site.function === 4) && points.length === 3) {
      const [first, second, third] = points;
      const [a, b, c] = (site.coefficients || []).map(Number);
      const u = second.map((value, index) => value - first[index]);
      const v = third.map((value, index) => value - first[index]);
      const cross = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
      centres.set(bead.name, first.map((value, index) =>
        value + (a || 0) * u[index] + (b || 0) * v[index] + (c || 0) * cross[index]));
    } else {
      centres.set(bead.name, points[0].map((_, axis) => points.reduce((sum, point) => sum + point[axis], 0) / points.length));
    }
  }
  const physical = new Set((mapping?.beads || []).filter(bead => !bead.virtual_site).map(bead => bead.name));
  let edges = (mapping?.connections || []).map(pair => [...pair]);
  if (!edges.length) {
    const owners = new Map();
    for (const bead of mapping?.beads || []) for (const atomId of bead.atoms || []) owners.set(Number(atomId), bead.name);
    edges = ((context?.bonds) || []).map(edge => (Array.isArray(edge) ? edge : [edge.a, edge.b]))
      .map(([first, second]) => [owners.get(Number(first)), owners.get(Number(second))])
      .filter(([first, second]) => first && second && first !== second && physical.has(first) && physical.has(second));
  }
  return {
    beads: [...centres].map(([name, position]) => {
      const definition = (mapping?.beads || []).find(bead => bead.name === name) || {};
      return {name, position: position.map(value => Number(value) * factor), size: definition.size || 'R',
              type: definition.type || 'Unspecified', virtual_site: definition.virtual_site};
    }),
    edges,
  };
}
