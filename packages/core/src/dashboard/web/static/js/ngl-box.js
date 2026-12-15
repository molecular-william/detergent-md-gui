// The unit cell as twelve lines, shared by the New run previews.
//
// NGL's own `unitcell` representation needs a file-level cell record; a preview's cell is derived from the inputs, so
// it is drawn as a shape around the frame on screen. Box lengths and vectors arrive in nanometres and NGL works in
// Angstrom, so every number is multiplied by ten here and nowhere else. The origin is a corner of the cell, not its
// centre: callers that want a cell centred on the origin pass `-0.5 * (v1 + v2 + v3)`.

export const BOX_COLOUR = [0.34, 0.37, 0.42];
export const BOX_RADIUS = 0.25;

export function boxCornerOffset(vectorsNm) {
  // The cell's centre relative to a corner: half the sum of its three vectors. A rectangular cell is the diagonal
  // case and keeps the same formula.
  if (!Array.isArray(vectorsNm) || vectorsNm.length !== 3) return null;
  const vectors = vectorsNm.map(row => row.map(Number));
  if (vectors.some(row => row.length !== 3 || row.some(value => !Number.isFinite(value)))) return null;
  return [0, 1, 2].map(axis => -(vectors[0][axis] + vectors[1][axis] + vectors[2][axis]) / 2);
}

export function addBoxShape(stage, {lengthsNm, originNm, vectorsNm, colour = BOX_COLOUR, radius = BOX_RADIUS}) {
  const lengths = (lengthsNm || []).slice(0, 3).map(Number);
  const origin = (originNm || [0, 0, 0]).slice(0, 3).map(Number);
  const vectors = (Array.isArray(vectorsNm) && vectorsNm.length === 3
    && vectorsNm.every(row => Array.isArray(row) && row.length === 3))
    ? vectorsNm.map(row => row.map(Number)) : null;
  if (!vectors && (lengths.length !== 3 || lengths.some(value => !Number.isFinite(value) || value <= 0))) return null;
  if (!vectors && origin.some(value => !Number.isFinite(value))) return null;
  const vectorsAngstrom = vectors
    ? vectors.map(row => row.map(value => value * 10))
    : [[lengths[0] * 10, 0, 0], [0, lengths[1] * 10, 0], [0, 0, lengths[2] * 10]];
  const base = origin.map(value => value * 10);
  const corners = [];
  for (const z of [0, 1]) for (const y of [0, 1]) for (const x of [0, 1]) {
    corners.push([0, 1, 2].map(axis => base[axis] + x * vectorsAngstrom[0][axis]
      + y * vectorsAngstrom[1][axis] + z * vectorsAngstrom[2][axis]));
  }
  const shape = new NGL.Shape('unit cell');
  for (let first = 0; first < 8; first += 1) for (let bit = 0; bit < 3; bit += 1) {
    const second = first | (1 << bit);
    if (second !== first) shape.addCylinder(corners[first], corners[second], colour, radius);
  }
  const box = stage.addComponentFromObject(shape);
  box.addRepresentation('buffer');
  return box;
}
