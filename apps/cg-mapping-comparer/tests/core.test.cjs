// Minimal runnable checks for the pure part of the standalone viewer: node --test apps/cg-mapping-comparer/tests
const test = require('node:test');
const assert = require('node:assert/strict');
const C = require('../core.js');

const REF_ITP = `
[moleculetype]
REF 1
[atoms]
1 C1 1 REF T1 0 72
2 C1 1 REF T2 0 72
3 Q5 1 REF H1 0 0
4 SP1 1 REF H2 0 0
5 Q1 1 REF H3 0 0
[bonds]
3 4 1 0.30 5000 ; H1_H2
[constraints]
4 5 1 0.28
[angles]
3 4 5 1 120 50
`;
const REF_MAP = `
[molecule]
LIG1 REF
[atoms]
1 C T1
2 C1 T1
3 C2 T2
4 C3 T2
5 O H1
6 P H1
7 O1 H1
8 O2 H1
9 O3 H2
10 C12 H2
11 C13 H2
12 N H3
13 C14 H3
14 C15 H3
`;
const MOBILE_ITP = `
[moleculetype]
MOB 1
[atoms]
1 C1 1 MOB M1 0 72
2 C1 1 MOB M2 0 72
3 C1 1 MOB M3 0 72
4 Q5 1 MOB M4 0 0
5 SP1 1 MOB M5 0 0
6 Q1 1 MOB M6 0 0
[bonds]
4 5 1 0.26 4500 ; M4_M5
[constraints]
5 6 1 0.29
[angles]
4 5 6 1 118 40
`;
const MOBILE_MAP = `
[molecule]
LIG1 MOB
[atoms]
1 C M1
2 C1 M1
3 C2 M2
4 C3 M2
5 C4 M3
6 C5 M3
7 O M4
8 P M4
9 O1 M4
10 O2 M4
11 O3 M5
12 C16 M5
13 C17 M5
14 C12 M3
15 C13 M3
16 N M6
17 C18 M6
18 C19 M6
`;

function model(id, molecule, itpText, mapText, positions) {
  const type = C.parseItp(itpText).moleculeTypes[0];
  type.id = id;
  type.molecule = molecule;
  type.atoms.forEach((atom, index) => { atom.position = positions[index]; });
  type.mapping = {...C.parseMappingMap(mapText), name: `${id}.map`};
  return type;
}

function refModel() {
  return model('ref', 'REF', REF_ITP, REF_MAP,
    [[0, 0, 0], [1, 0, 0], [0, 1, 0], [1, 1, 0], [0.5, 0.5, 1]]);
}
function mobileModel() {
  return model('mob', 'MOB', MOBILE_ITP, MOBILE_MAP,
    [[0, 0, 1], [1, 0, 1], [2, 0, 1], [1, 0, 0], [0, 1, 0], [0, 0, 1]]);
}

test('an inactive #ifdef branch is not read as a second interaction', () => {
  const text = `
[moleculetype]
X 1
[atoms]
1 C1 1 X A 0 72
2 C1 1 X B 0 72
[bonds]
1 2 1 0.30 5000
#ifdef FLEXIBLE
1 2 1 0.30 10000
#endif
[constraints]
#ifndef FLEXIBLE
1 2 1 0.30
#endif
`;
  const type = C.parseItp(text).moleculeTypes[0];
  assert.deepEqual(type.counts.bonds, 1);
  assert.deepEqual(type.counts.constraints, 1);
  assert.deepEqual(type.terms.bonds[0].k, 5000);
  assert.deepEqual(type.terms.constraints[0].length, 0.30);
});

test('head beads pair through shared O/N/P names, never through a head-to-tail carbon-name clash', () => {
  const pairing = C.pairModels(refModel(), mobileModel());
  const head = pairing.pairs.filter(pair => pair.category === 'head');
  assert.deepEqual(head.map(pair => [pair.reference, pair.mobile]),
    [['H1', 'M4'], ['H2', 'M5'], ['H3', 'M6']]);
  assert.deepEqual(head[0].atoms, ['O', 'O1', 'O2', 'P']);
  assert.deepEqual(head[1].atoms, ['O3']);
  assert.deepEqual(head[2].atoms, ['N']);
  // The C12/C13 names in the mobile tail also occur in the reference head H2. They must not make that tail a head.
  assert.equal(pairing.pairs.some(pair => pair.mobile === 'M3' && pair.category === 'head'), false);
  assert.equal(C.fitPairs(refModel(), mobileModel(), pairing).enough, true);
});

test('bonded rows are matched through the bead pairs, not the raw bead names', () => {
  const reference = refModel();
  const mobile = mobileModel();
  const pairing = C.pairModels(reference, mobile);
  const pairings = new Map([['mob', pairing]]);
  const rows = C.compareTerms([reference, mobile], reference, pairings);
  assert.deepEqual(rows.bonds.map(row => row.key), ['H1|H2']);
  assert.deepEqual(rows.bonds[0].cells.get('mob').map(term => term.k), [4500]);
  assert.deepEqual(rows.angles.map(row => row.key), ['H1|H2|H3']);
  assert.deepEqual(rows.constraints.map(row => row.key), ['H2|H3']);
  assert.equal(rows.bonds[0].cells.get('ref').length, 1);
});

test('a rigid fit recovers a known rotation and shift', () => {
  const angle = 0.63, c = Math.cos(angle), s = Math.sin(angle);
  const source = [[0, 0, 0], [1, 0, 0], [0, 1, 0], [0, 0, 1]];
  const target = source.map(point => [
    c * point[0] - s * point[1] + 2,
    s * point[0] + c * point[1] - 1,
    point[2] + 3,
  ]);
  const move = C.fitRotation(source, target);
  source.forEach((point, index) => {
    const fitted = move(point);
    fitted.forEach((value, axis) => assert.ok(Math.abs(value - target[index][axis]) < 1e-9,
      `point ${index} axis ${axis}: ${fitted} vs ${target[index]}`));
  });
});
