// Pure reading, pairing and fitting for the standalone CG mapping comparer.
//
// This file has no DOM or Plotly code and can be loaded by a plain <script> or required from Node for its tests.
// The browser app and the tests therefore read ITPs, coordinates and mapping files through exactly the same code.
(function (root, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  root.CGCompare = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, function () {
  'use strict';

  const RADII_NM = {R: 0.264, S: 0.230, T: 0.191};
  const CATEGORY_LABEL = {head: 'head group', tail: 'tail'};

  function beadSize(type) {
    const text = String(type || '').toUpperCase();
    if (text.length > 1 && 'RST'.includes(text[0])) return text[0];
    return 'R';
  }

  function beadCategory(type) {
    // Martini 3 writes the polarity family after an optional size letter (SP1r, SN6) or first (C1, Q5, P1).
    // C is apolar, the tail side of a detergent; P, N and Q are the head side. A type with no recognised family is
    // treated as head so an unusual chemistry is not silently dropped from the head fit.
    const text = String(type || '').toUpperCase();
    if (!text) return 'head';
    let family = text[0];
    if (text.length > 1 && 'RST'.includes(text[0])) family = text[1];
    return family === 'C' ? 'tail' : 'head';
  }

  /** Strip a trailing '; comment' from one line. */
  function body(line) {
    const cut = line.indexOf(';');
    return (cut < 0 ? line : line.slice(0, cut)).trim();
  }

  /** Resolve the small preprocessor subset a molecule topology uses for alternative branches (FLEXIBLE). */
  function preprocess(text) {
    const macros = new Set();
    const stack = [];
    let active = true;
    const out = [];
    for (const raw of String(text).split(/\r?\n/)) {
      const line = raw.trim();
      if (!line.startsWith('#')) {
        if (active) out.push(raw);
        continue;
      }
      const match = line.match(/^#\s*(ifdef|ifndef|else|endif|define|undef)\b\s*([^\s;]*)/);
      if (!match) continue; // includes and unsupported conditionals are not part of this topology's own rows
      const [, directive, name] = match;
      if (directive === 'define') {
        if (active && name) macros.add(name);
      } else if (directive === 'undef') {
        if (active && name) macros.delete(name);
      } else if (directive === 'ifdef' || directive === 'ifndef') {
        const parent = active;
        const truth = macros.has(name);
        const taken = directive === 'ifdef' ? truth : !truth;
        active = parent && taken;
        stack.push({parent, taken, active});
      } else if (directive === 'else') {
        if (!stack.length) continue;
        const frame = stack[stack.length - 1];
        active = frame.parent && !frame.taken;
        frame.taken = true;
        frame.active = active;
      } else if (directive === 'endif') {
        if (!stack.length) continue;
        const frame = stack.pop();
        active = frame.parent;
      }
    }
    return out.join('\n');
  }

  function sections(text) {
    const result = [];
    let current = null;
    for (const raw of preprocess(text).split(/\r?\n/)) {
      const line = body(raw);
      if (!line) continue;
      if (line.startsWith('[')) {
        const close = line.indexOf(']');
        if (close > 1) {
          current = {name: line.slice(1, close).trim().toLowerCase(), rows: []};
          result.push(current);
        }
        continue;
      }
      if (current) current.rows.push(line.split(/\s+/));
    }
    return result;
  }

  function number(value) {
    const result = parseNumber(value);
    return Number.isFinite(result) ? result : null;
  }
  function parseNumber(value) {
    if (value === undefined || value === null || value === '') return NaN;
    return Number(value);
  }

  function parseAtoms(section) {
    const atoms = [];
    const byIndex = new Map();
    for (const row of section.rows) {
      if (row.length < 6) throw new Error('An [ atoms ] row has fewer than six columns.');
      const index = Number(row[0]);
      if (!Number.isInteger(index) || index < 1) throw new Error(`[ atoms ] row has an invalid atom number: ${row[0]}`);
      if (byIndex.has(index)) throw new Error(`[ atoms ] repeats atom number ${index}.`);
      const atom = {
        index,
        type: row[1],
        residueNumber: Number(row[2]) || 0,
        residueName: row[3],
        name: row[4],
        charge: number(row[5]),
        mass: number(row[6]),
      };
      atoms.push(atom);
      byIndex.set(index, atom);
    }
    if (!atoms.length) throw new Error('The topology has no [ atoms ] rows.');
    return {atoms, byIndex};
  }

  function validateIndices(byIndex, indices, section) {
    return indices.every(index => byIndex.has(index));
  }

  function parseTerms(sectionsForMolecule, byIndex) {
    const terms = {bonds: [], constraints: [], angles: [], dihedrals: []};
    const warnings = [];
    const add = (kind, term) => terms[kind].push(term);
    let skipped = 0;
    for (const section of sectionsForMolecule) {
      if (section.name === 'bonds') {
        for (const row of section.rows) {
          if (row.length < 2) continue;
          const indices = [Number(row[0]), Number(row[1])];
          if (!validateIndices(byIndex, indices, section.name)) { skipped += 1; continue; }
          const [a, b] = indices.map(index => byIndex.get(index).name);
          add('bonds', {kind: 'bonds', id: `${a}-${b}`, beads: [a, b], funct: Number(row[2]) || null,
                        length: number(row[3]), k: number(row[4])});
        }
      } else if (section.name === 'constraints') {
        for (const row of section.rows) {
          if (row.length < 2) continue;
          const indices = [Number(row[0]), Number(row[1])];
          if (!validateIndices(byIndex, indices, section.name)) { skipped += 1; continue; }
          const [a, b] = indices.map(index => byIndex.get(index).name);
          add('constraints', {kind: 'constraints', id: `${a}-${b}`, beads: [a, b], funct: Number(row[2]) || null,
                              length: number(row[3])});
        }
      } else if (section.name === 'angles') {
        for (const row of section.rows) {
          if (row.length < 3) continue;
          const indices = row.slice(0, 3).map(Number);
          if (!validateIndices(byIndex, indices, section.name)) { skipped += 1; continue; }
          const beads = indices.map(index => byIndex.get(index).name);
          add('angles', {kind: 'angles', id: beads.join('-'), beads, funct: Number(row[3]) || null,
                         angle: number(row[4]), k: number(row[5])});
        }
      } else if (section.name === 'dihedrals') {
        for (const row of section.rows) {
          if (row.length < 4) continue;
          const indices = row.slice(0, 4).map(Number);
          if (!validateIndices(byIndex, indices, section.name)) { skipped += 1; continue; }
          const beads = indices.map(index => byIndex.get(index).name);
          add('dihedrals', {kind: 'dihedrals', id: beads.join('-'), beads, funct: Number(row[4]) || null,
                            phase: number(row[5]), k: number(row[6]), multiplicity: number(row[7])});
        }
      }
    }
    if (skipped) warnings.push(`${skipped} bonded row${skipped === 1 ? '' : 's'} named an atom the topology does not define.`);
    return {terms, warnings};
  }

  function parseVirtualSites(sectionsForMolecule, byIndex) {
    const virtual = new Map();
    for (const section of sectionsForMolecule) {
      const name = section.name;
      const arity = {virtual_sites2: 2, virtual_sites3: 3, virtual_sites4: 4}[name];
      for (const row of section.rows) {
        if (row.length < 2) continue;
        const siteIndex = Number(row[0]);
        if (!Number.isInteger(siteIndex) || !byIndex.has(siteIndex)) continue;
        const site = byIndex.get(siteIndex).name;
        if (name === 'virtual_sitesn') {
          const parents = row.slice(2).map(Number).filter(index => byIndex.has(index))
            .map(index => byIndex.get(index).name);
          virtual.set(site, parents);
        } else if (arity) {
          const parents = row.slice(2, 2 + arity).map(Number).filter(index => byIndex.has(index))
            .map(index => byIndex.get(index).name);
          virtual.set(site, parents);
        }
      }
    }
    return virtual;
  }

  /** Parse every moleculetype in a topology; the caller picks the one whose atom count matches its coordinates. */
  function parseItp(text) {
    const all = sections(text);
    const groups = [];
    let current = null;
    for (const section of all) {
      if (section.name === 'moleculetype') {
        const name = section.rows.length ? section.rows[0][0] : 'MOL';
        current = {name, sections: []};
        groups.push(current);
      } else if (current) {
        current.sections.push(section);
      }
    }
    // A fragment with [ atoms ] but no [ moleculetype ] is still useful to a caller.
    if (!groups.length && all.some(section => section.name === 'atoms')) {
      groups.push({name: 'MOL', sections: all});
    }
    const moleculeTypes = groups.map(group => {
      const atomSection = group.sections.find(section => section.name === 'atoms');
      if (!atomSection) return null;
      const {atoms, byIndex} = parseAtoms(atomSection);
      const {terms, warnings} = parseTerms(group.sections, byIndex);
      const virtual = parseVirtualSites(group.sections, byIndex);
      for (const atom of atoms) {
        atom.virtual = virtual.has(atom.name);
        atom.category = beadCategory(atom.type);
        atom.size = beadSize(atom.type);
        atom.radius = RADII_NM[atom.size] || RADII_NM.R;
      }
      const edges = [];
      const seen = new Set();
      for (const term of [...terms.bonds, ...terms.constraints]) {
        const key = [term.beads[0], term.beads[1]].sort().join('|');
        if (seen.has(key)) continue;
        seen.add(key);
        edges.push([term.beads[0], term.beads[1]]);
      }
      return {
        name: group.name,
        atoms,
        byIndex,
        virtual,
        terms,
        edges,
        warnings,
        counts: {
          beads: atoms.length,
          physicalBeads: atoms.filter(atom => !atom.virtual).length,
          virtualSites: atoms.filter(atom => atom.virtual).length,
          bonds: terms.bonds.length,
          constraints: terms.constraints.length,
          angles: terms.angles.length,
          dihedrals: terms.dihedrals.length,
        },
      };
    }).filter(Boolean);
    if (!moleculeTypes.length) throw new Error('The file has no [ moleculetype ] with [ atoms ].');
    return {moleculeTypes};
  }

  function parseGro(text) {
    const lines = String(text).split(/\r?\n/);
    if (lines.length < 3) throw new Error('The .gro file is too short.');
    const count = Number(lines[1].trim());
    if (!Number.isInteger(count) || count < 1) throw new Error('The .gro file has no atom count on its second line.');
    if (lines.length < 2 + count) throw new Error('The .gro file ends before its declared atom count.');
    const atoms = [];
    for (let i = 0; i < count; i += 1) {
      const line = lines[2 + i];
      const name = line.slice(10, 15).trim();
      const x = parseFloat(line.slice(20, 28));
      const y = parseFloat(line.slice(28, 36));
      const z = parseFloat(line.slice(36, 44));
      if (![x, y, z].every(Number.isFinite)) throw new Error(`The .gro atom on line ${3 + i} has no readable coordinates.`);
      atoms.push({name, position: [x, y, z]});
    }
    return atoms;
  }

  function parsePdb(text) {
    const atoms = [];
    for (const line of String(text).split(/\r?\n/)) {
      if (line.startsWith('ENDMDL') && atoms.length) break;
      if (!/^(ATOM  |HETATM)/.test(line)) continue;
      const name = line.slice(12, 16).trim();
      const x = parseFloat(line.slice(30, 38));
      const y = parseFloat(line.slice(38, 46));
      const z = parseFloat(line.slice(46, 54));
      if (![x, y, z].every(Number.isFinite)) throw new Error(`The .pdb atom on line "${line.slice(0, 30)}" has no readable coordinates.`);
      atoms.push({name, position: [x / 10, y / 10, z / 10]});
    }
    if (!atoms.length) throw new Error('The .pdb file has no ATOM or HETATM records.');
    return atoms;
  }

  function parseCoordinates(fileName, text) {
    const extension = String(fileName).toLowerCase().split('.').pop();
    if (extension === 'gro') return parseGro(text);
    if (extension === 'pdb') return parsePdb(text);
    throw new Error(`Unsupported coordinate file .${extension}; use .gro or .pdb.`);
  }

  /** Parse a GROMACS-style mapping file: [ atoms ] gives atom number, atom name and CG bead name. */
  function parseMappingMap(text) {
    let section = null;
    let moleculeName = null;
    const beadAtoms = new Map();
    for (const raw of String(text).split(/\r?\n/)) {
      const line = raw.replace(/;.*$/, '').trim();
      if (!line) continue;
      if (line.startsWith('[')) {
        const close = line.indexOf(']');
        section = close > 1 ? line.slice(1, close).trim().toLowerCase() : null;
        continue;
      }
      const fields = line.split(/\s+/);
      if (section === 'molecule') {
        if (!moleculeName && fields.length) moleculeName = fields[fields.length - 1];
      } else if (section === 'atoms') {
        let atomName, beadName;
        if (/^\d+$/.test(fields[0]) && fields.length >= 3) {
          atomName = fields[1];
          beadName = fields[2];
        } else if (fields.length >= 3 && /^\d+$/.test(fields[1])) {
          beadName = fields[0];
          atomName = fields[2];
        } else {
          continue;
        }
        if (!beadAtoms.has(beadName)) beadAtoms.set(beadName, []);
        if (!beadAtoms.get(beadName).includes(atomName)) beadAtoms.get(beadName).push(atomName);
      }
    }
    if (!beadAtoms.size) throw new Error('The mapping file has no [ atoms ] rows with an atom and a bead.');
    return {
      moleculeName,
      beadAtoms,
      beadSet: new Set(beadAtoms.keys()),
    };
  }

  function mappingMatchesModel(mapping, model) {
    const physical = model.atoms.filter(atom => !atom.virtual).map(atom => atom.name);
    if (physical.length !== mapping.beadSet.size) return false;
    return physical.every(name => mapping.beadSet.has(name));
  }

  function atomElement(atomName) {
    const letters = String(atomName || '').replace(/[^A-Za-z]/g, '').toUpperCase();
    if (letters.startsWith('CL')) return 'CL';
    if (letters.startsWith('BR')) return 'BR';
    return letters.slice(0, 1);
  }

  /**
   * Pair beads of one model with equivalent beads of the reference.
   *
   * With mapping files on both sides, a bead pair is supported by AA atom names that occur in exactly one bead on
   * each side. Head beads are paired through shared non-carbon atoms first: a sugar's O1..O10 or a phosphocholine's
   * O/P/N names stay the same across detergents while carbon numbers shift with the tail length, so carbon names can
   * repeat in different places and are not reliable evidence. Tail beads use all shared atom names. If fewer than
   * three head pairs come from heteroatoms, the head is retried with every shared atom name (and the result says so).
   * Without mapping files the fallback is the bead name itself, which only works when both mappings use the same names.
   */
  function pairModels(reference, mobile) {
    const bothMapped = Boolean(reference.mapping && mobile.mapping);
    const pairs = [];
    const ambiguous = [];
    let headFallback = false;

    function pairCategory(category, refBeads, mobileBeads, heteroOnly) {
      const found = [];
      const unsure = [];
      if (!refBeads.length || !mobileBeads.length) return {found, unsure};
      if (!bothMapped) {
        const mobileByName = new Map(mobileBeads.map(atom => [atom.name, atom]));
        for (const bead of refBeads) {
          const other = mobileByName.get(bead.name);
          if (other) found.push({reference: bead.name, mobile: other.name, category, atoms: []});
        }
        return {found, unsure};
      }
      const owners = (beads, mapping) => {
        const byName = new Map();
        for (const bead of beads) {
          for (const atomName of mapping.beadAtoms.get(bead.name) || []) {
            if (heteroOnly && atomElement(atomName) === 'C') continue;
            if (!byName.has(atomName)) byName.set(atomName, []);
            byName.get(atomName).push(bead.name);
          }
        }
        return byName;
      };
      const refOwners = owners(refBeads, reference.mapping);
      const mobileOwners = owners(mobileBeads, mobile.mapping);
      const votes = new Map();
      for (const [atomName, refOwner] of refOwners) {
        if (refOwner.length !== 1) continue;
        const mobileOwner = mobileOwners.get(atomName);
        if (!mobileOwner || mobileOwner.length !== 1) continue;
        const key = `${refOwner[0]}\u0000${mobileOwner[0]}`;
        if (!votes.has(key)) votes.set(key, {reference: refOwner[0], mobile: mobileOwner[0], atoms: []});
        votes.get(key).atoms.push(atomName);
      }
      const candidatesFor = side => {
        const map = new Map();
        for (const vote of votes.values()) {
          const key = `${side}:${vote[side]}`;
          if (!map.has(key)) map.set(key, []);
          map.get(key).push(vote);
        }
        return map;
      };
      const refCandidates = candidatesFor('reference');
      const mobileCandidates = candidatesFor('mobile');
      const accepted = new Map();
      for (const [key, candidates] of refCandidates) {
        const highest = Math.max(...candidates.map(item => item.atoms.length));
        const top = candidates.filter(item => item.atoms.length === highest);
        if (top.length !== 1) {
          unsure.push({side: 'reference', bead: key.slice(key.indexOf(':') + 1), atoms: top.flatMap(item => item.atoms)});
          continue;
        }
        const vote = top[0];
        const otherKey = `mobile:${vote.mobile}`;
        const other = mobileCandidates.get(otherKey) || [];
        const otherHighest = Math.max(0, ...other.map(item => item.atoms.length));
        const otherTop = other.filter(item => item.atoms.length === otherHighest);
        if (otherTop.length === 1 && otherTop[0] === vote) {
          accepted.set(`${vote.reference}\u0000${vote.mobile}`, vote);
        }
      }
      for (const vote of accepted.values()) {
        found.push({reference: vote.reference, mobile: vote.mobile, category,
                    atoms: [...new Set(vote.atoms)].sort((a, b) => a.localeCompare(b, undefined, {numeric: true}))});
      }
      return {found, unsure};
    }

    for (const category of ['head', 'tail']) {
      const refBeads = reference.atoms.filter(atom => !atom.virtual && atom.category === category);
      const mobileBeads = mobile.atoms.filter(atom => !atom.virtual && atom.category === category);
      let result = pairCategory(category, refBeads, mobileBeads, category === 'head' && !headFallback);
      if (category === 'head' && bothMapped && result.found.length < 3) {
        // A head with too few shared heteroatoms is retried with every shared atom name. The caller can see that
        // this fit had weaker evidence than the usual O/N/P names.
        const broad = pairCategory(category, refBeads, mobileBeads, false);
        if (broad.found.length > result.found.length) {
          result = broad;
          headFallback = true;
        }
      }
      pairs.push(...result.found);
      ambiguous.push(...result.unsure);
    }
    const order = new Map(reference.atoms.map((atom, index) => [atom.name, index]));
    pairs.sort((a, b) => (order.get(a.reference) ?? 1e9) - (order.get(b.reference) ?? 1e9));
    return {pairs, ambiguous, mapped: bothMapped, headFallback};
  }

  /** The head pairs an alignment fit may use, plus enough spread for a unique rotation. */
  function fitPairs(reference, mobile, pairing) {
    const head = pairing.pairs.filter(pair => pair.category === 'head');
    return {pairs: head, enough: head.length >= 3 && hasSpread(head, reference, mobile)};
  }

  function hasSpread(pairs, reference, mobile) {
    if (pairs.length < 3) return false;
    const ref = new Map(reference.atoms.map(atom => [atom.name, atom.position]));
    const mob = new Map(mobile.atoms.map(atom => [atom.name, atom.position]));
    const target = pairs.map(pair => ref.get(pair.reference)).filter(Boolean);
    const source = pairs.map(pair => mob.get(pair.mobile)).filter(Boolean);
    if (target.length < 3 || source.length < 3) return false;
    const spread = points => {
      for (let i = 0; i < points.length - 2; i += 1) for (let j = i + 1; j < points.length - 1; j += 1)
        for (let k = j + 1; k < points.length; k += 1) {
          const a = points[i], b = points[j], c = points[k];
          const u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]];
          const v = [c[0] - a[0], c[1] - a[1], c[2] - a[2]];
          const cross = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]];
          if (Math.hypot(...cross) > 1e-4) return true;
        }
      return false;
    };
    return spread(target) && spread(source);
  }

  // --- Rigid fit: Horn's quaternion form of the Kabsch fit, with no reflection ---------------------------------
  function jacobiEigen4(matrix) {
    const a = matrix.map(row => row.slice());
    const v = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]];
    for (let sweep = 0; sweep < 80; sweep += 1) {
      let off = 0;
      for (let p = 0; p < 4; p += 1) for (let q = p + 1; q < 4; q += 1) off += a[p][q] * a[p][q];
      if (off < 1e-16) break;
      for (let p = 0; p < 4; p += 1) for (let q = p + 1; q < 4; q += 1) {
        if (Math.abs(a[p][q]) < 1e-20) continue;
        const theta = (a[q][q] - a[p][p]) / (2 * a[p][q]);
        const t = Math.sign(theta || 1) / (Math.abs(theta) + Math.sqrt(theta * theta + 1));
        const c = 1 / Math.sqrt(1 + t * t), s = t * c;
        for (let k = 0; k < 4; k += 1) {
          const akp = a[k][p], akq = a[k][q];
          a[k][p] = c * akp - s * akq; a[k][q] = s * akp + c * akq;
        }
        for (let k = 0; k < 4; k += 1) {
          const apk = a[p][k], aqk = a[q][k];
          a[p][k] = c * apk - s * aqk; a[q][k] = s * apk + c * aqk;
        }
        for (let k = 0; k < 4; k += 1) {
          const vkp = v[k][p], vkq = v[k][q];
          v[k][p] = c * vkp - s * vkq; v[k][q] = s * vkp + c * vkq;
        }
      }
    }
    let best = 0;
    for (let i = 1; i < 4; i += 1) if (a[i][i] > a[best][best]) best = i;
    return v.map(row => row[best]);
  }

  /** Return a function that rotates and shifts source points onto target points (a proper rigid motion). */
  function fitRotation(source, target) {
    if (source.length !== target.length || source.length < 3) throw new Error('A rigid fit needs at least three paired points.');
    const n = source.length;
    const cs = [0, 0, 0], ct = [0, 0, 0];
    for (const point of source) for (let k = 0; k < 3; k += 1) cs[k] += point[k] / n;
    for (const point of target) for (let k = 0; k < 3; k += 1) ct[k] += point[k] / n;
    const S = [[0, 0, 0], [0, 0, 0], [0, 0, 0]];
    for (let i = 0; i < n; i += 1) for (let p = 0; p < 3; p += 1) for (let q = 0; q < 3; q += 1) {
      S[p][q] += (source[i][p] - cs[p]) * (target[i][q] - ct[q]);
    }
    const N = [
      [S[0][0] + S[1][1] + S[2][2], S[1][2] - S[2][1], S[2][0] - S[0][2], S[0][1] - S[1][0]],
      [S[1][2] - S[2][1], S[0][0] - S[1][1] - S[2][2], S[0][1] + S[1][0], S[2][0] + S[0][2]],
      [S[2][0] - S[0][2], S[0][1] + S[1][0], -S[0][0] + S[1][1] - S[2][2], S[1][2] + S[2][1]],
      [S[0][1] - S[1][0], S[2][0] + S[0][2], S[1][2] + S[2][1], -S[0][0] - S[1][1] + S[2][2]],
    ];
    const [w, x, y, z] = jacobiEigen4(N);
    const R = [
      [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
      [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
      [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ];
    return point => {
      const v = [point[0] - cs[0], point[1] - cs[1], point[2] - cs[2]];
      return [0, 1, 2].map(axis => R[axis][0] * v[0] + R[axis][1] * v[1] + R[axis][2] * v[2] + ct[axis]);
    };
  }

  function transformModel(model, move) {
    return {
      ...model,
      atoms: model.atoms.map(atom => ({...atom, position: move(atom.position)})),
    };
  }

  /**
   * Match bonded rows across models through the bead pairs, so a row can be compared even when bead names differ.
   * A row is shown when at least two models have it. Returns one array of keys per kind, in reference order first.
   */
  function compareTerms(models, reference, pairingsByModel) {
    const kinds = ['constraints', 'bonds', 'angles', 'dihedrals'];
    const visibleIds = new Set(models.map(model => model.id));
    const translate = new Map([[reference.id, new Map(reference.atoms.map(atom => [atom.name, atom.name]))]]);
    for (const model of models) {
      if (model.id === reference.id) continue;
      const pairing = pairingsByModel.get(model.id);
      const names = new Map();
      for (const pair of (pairing?.pairs || [])) names.set(pair.mobile, pair.reference);
      translate.set(model.id, names);
    }
    const result = {};
    for (const kind of kinds) {
      const keyOrder = [];
      const seen = new Set();
      const perModel = new Map();
      const addTerm = (modelId, term, key) => {
        if (!perModel.has(key)) perModel.set(key, new Map());
        const cells = perModel.get(key);
        if (!cells.has(modelId)) cells.set(modelId, []);
        cells.get(modelId).push(term);
      };
      // Reference rows first, in the reference topology's own order.
      for (const term of reference.terms[kind]) {
        const key = term.beads.join('|');
        if (!seen.has(key)) { seen.add(key); keyOrder.push(key); }
        addTerm(reference.id, term, key);
      }
      for (const model of models) {
        if (model.id === reference.id) continue;
        const names = translate.get(model.id);
        for (const term of model.terms[kind]) {
          const mapped = term.beads.map(name => names.get(name));
          if (mapped.some(name => !name)) continue; // a bead this model did not pair cannot be compared
          const key = mapped.join('|');
          if (!seen.has(key)) { seen.add(key); keyOrder.push(key); }
          addTerm(model.id, term, key);
        }
      }
      const rows = [];
      for (const key of keyOrder) {
        const cells = perModel.get(key) || new Map();
        for (const id of cells.keys()) if (!visibleIds.has(id)) cells.delete(id);
        if (cells.size < 2) continue;
        rows.push({key, beads: key.split('|'), cells});
      }
      result[kind] = rows;
    }
    return result;
  }


  /** Build one model from the three files a folder supplies: topology, coordinates and optional mapping map. */
  function buildModel({id, folderName, topologyName, topologyText, coordinateName, coordinateText, mappingName, mappingText}) {
    const parsed = parseItp(topologyText);
    const coordinates = parseCoordinates(coordinateName, coordinateText);
    const candidates = parsed.moleculeTypes.filter(type => type.atoms.length === coordinates.length);
    if (!candidates.length) {
      const declared = parsed.moleculeTypes.map(type => `${type.name} (${type.atoms.length})`).join(', ');
      throw new Error(`The topology declares ${declared} atom(s), but ${coordinateName} has ${coordinates.length}.`);
    }
    const moleculeType = candidates[0];
    const atoms = moleculeType.atoms.map((atom, index) => ({...atom, position: coordinates[index].position.slice()}));
    const warnings = [...moleculeType.warnings];
    const differentNames = atoms.filter((atom, index) => atom.name !== coordinates[index].name).length;
    if (differentNames) warnings.push(`${differentNames} coordinate name${differentNames === 1 ? '' : 's'} differ from the topology order; atoms were matched by order.`);
    const model = {
      ...moleculeType,
      id,
      molecule: moleculeType.name,
      folderName: folderName || moleculeType.name,
      topologyName,
      coordinateName,
      atoms,
      mapping: null,
      warnings,
    };
    if (mappingText) {
      try {
        const parsedMap = parseMappingMap(mappingText);
        if (mappingMatchesModel(parsedMap, model)) {
          model.mapping = {...parsedMap, name: mappingName || 'mapping.map'};
        } else {
          warnings.push(`Mapping file ${mappingName || 'supplied'} does not cover this topology's physical beads and was not attached.`);
        }
      } catch (error) {
        warnings.push(`Mapping file ${mappingName || 'supplied'} could not be read: ${error.message}`);
      }
    }
    return model;
  }

  return {
    RADII_NM,
    CATEGORY_LABEL,
    beadCategory,
    beadSize,
    atomElement,
    preprocess,
    buildModel,
    parseItp,
    parseGro,
    parsePdb,
    parseCoordinates,
    parseMappingMap,
    mappingMatchesModel,
    pairModels,
    fitPairs,
    fitRotation,
    transformModel,
    compareTerms,
  };
});
