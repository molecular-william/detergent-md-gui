"""Deterministic bonded drafts from mappings and read-only CG references.

The module's public surface is three functions: `reference_bond_index` parses the CG reference set,
`topology_from_terms` writes a topology, and `generate` runs a whole draft. The rest is private.

Two private functions are exceptions, deliberately. `_reference_version` and `_select_reference` carry the
*decision rules* this module is actually about -- which generation a reference file belongs to, and which
reference describes a term -- and the tests pin those rules directly rather than through `generate`, because
driving `generate` to reach one rule would be slower and would not say which rule moved when it failed. So they
are private by name and depended upon by name: renaming or inlining either one must move
`packages/core/tests/unit/test_bonded_reference_versions.py`, `test_fitted_reference.py` and `test_named_defaults.py`
with it. That is a cost accepted here, not an oversight.
"""

from __future__ import annotations

import itertools
import math
from collections import defaultdict
from copy import deepcopy
from pathlib import Path

from ..sugars import angstrom_factor
from ..sugars import coords as sugar_coords
from . import FLEXIBLE_WIDTHS, FUNCTIONS, canonical_term
from .reference_index import (  # noqa: F401  (re-exported: existing callers and tests import them from generation)
    _BOND_INDEX_CACHE,
    _KNOWN_VERSIONS,
    NAMED_CONTEXTS,
    NAMED_DEFAULT_RANK,
    _build_bond_index,
    _parse_named_defaults,
    _parse_reference,
    _reference_paths,
    _reference_term_key,
    _reference_version,
    _source_rank,
    reference_bond_index,
)

_MASSES = {'R': 72, 'S': 54, 'T': 36}
_FALLBACK_BOND_FORCE = 5000.0
_FALLBACK_ANGLE_FORCE = 25.0


def _format(value):
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('Bonded parameters must be finite numbers')
    return format(number, '.12g')


def _format_places(value, places):
    """A number with at most `places` decimal places, without trailing zeros."""
    number = float(value)
    if not math.isfinite(number):
        raise ValueError('Bonded parameters must be finite numbers')
    text = f'{number:.{int(places)}f}'.rstrip('0').rstrip('.')
    return '0' if text in ('', '-0') else text


def _structure_parts(structure):
    atoms = {int(atom['id']): atom for atom in structure.get('atoms', [])}
    raw_edges = structure.get('bonds', [])
    edges = []
    for edge in raw_edges:
        if isinstance(edge, dict):
            pair = (edge.get('a'), edge.get('b'))
        else:
            pair = tuple(edge[:2]) if isinstance(edge, (list, tuple)) and len(edge) >= 2 else ()
        if len(pair) == 2 and pair[0] in atoms and pair[1] in atoms and pair[0] != pair[1]:
            edges.append(tuple(sorted((int(pair[0]), int(pair[1])))))
    return atoms, sorted(set(edges))


def _coordinates_nm(structure):
    atoms, _ = _structure_parts(structure)
    factor = angstrom_factor(structure)
    return {atom_id: tuple(float(value) * factor for value in atom.get('xyz', (0, 0, 0)))
            for atom_id, atom in atoms.items()}


def _centers(mapping, structure):
    coordinates = _coordinates_nm(structure)
    beads = {bead['name']: bead for bead in mapping.get('beads', [])}
    centers = {}
    for name, bead in beads.items():
        if bead.get('virtual_site'):
            continue
        points = [coordinates[atom_id] for atom_id in bead.get('atoms', []) if atom_id in coordinates]
        if points:
            centers[name] = tuple(sum(point[index] for point in points) / len(points) for index in range(3))
    for name, bead in beads.items():
        if not bead.get('virtual_site'):
            continue
        if all(parent in centers for parent in bead['virtual_site'].get('parents', [])):
            centers[name] = sugar_coords.site_position(bead, centers)
    return centers


def _distance(first, second):
    return math.sqrt(sum((first[index] - second[index]) ** 2 for index in range(3)))


def _angle(first, middle, last):
    left = [first[index] - middle[index] for index in range(3)]
    right = [last[index] - middle[index] for index in range(3)]
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return 180.0
    cosine = sum(left[index] * right[index] for index in range(3)) / (left_norm * right_norm)
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def _physical_edges(mapping, structure):
    names = {bead['name'] for bead in mapping.get('beads', []) if not bead.get('virtual_site')}
    if mapping.get('connections'):
        return sorted({tuple(sorted(pair)) for pair in mapping['connections']})
    owner = {atom_id: bead['name'] for bead in mapping.get('beads', [])
             if not bead.get('virtual_site') for atom_id in bead.get('atoms', [])}
    _, edges = _structure_parts(structure)
    return sorted({tuple(sorted((owner[first], owner[second]))) for first, second in edges
                   if first in owner and second in owner and owner[first] != owner[second]
                   and owner[first] in names and owner[second] in names})


def _validate_term(term, physical):
    if not isinstance(term, dict):
        raise ValueError('Each bonded term must be an object')
    kind = term.get('kind')
    if kind not in FUNCTIONS:
        raise ValueError(f'Unsupported bonded section: {kind}')
    beads = term.get('beads')
    # A constraint's length comes from the mapping's ring targets (or a revision's hand edit), never from a generated
    # term list; it is in `FUNCTIONS` so the parameter table can edit it, not so a generator can emit one.
    arity = FLEXIBLE_WIDTHS.get(kind)
    if arity is None:
        raise ValueError(f'{kind} terms are not generated from a mapping draft')
    if not isinstance(beads, list) or len(beads) != arity or any(name not in physical for name in beads):
        raise ValueError(f'{kind} terms must name {arity} physical beads')
    if len(set(beads)) != len(beads):
        # GROMACS refuses these outright -- "Duplicate atom index (6) in dihedrals" -- and it is right to: a
        # dihedral whose first and last atom are the same is not a dihedral, and the bond/angle equivalents are
        # equally meaningless. A repeated bead is a repeated atom once the term is rendered.
        raise ValueError(f'{kind} terms must name {arity} distinct beads; {beads} repeats one')
    function = int(term.get('function', 1))
    parameters = term.get('parameters')
    if function not in FUNCTIONS[kind] or not isinstance(parameters, list) or len(parameters) != FUNCTIONS[kind][function]:
        raise ValueError(f'Unsupported {kind} function or parameter count')
    values = []
    for value in parameters:
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError('Bonded parameters must be finite numbers') from None
        if not math.isfinite(number):
            raise ValueError('Bonded parameters must be finite numbers')
        values.append(number)
    return kind, list(beads), function, values


def _constrained_rings(mapping):
    """Each ring's bead names as a set: its pairwise constraints fix every angle inside it."""
    rings = []
    for ring in mapping.get('rings') or []:
        if isinstance(ring, dict):
            beads = set(ring.get('beads') or [])
            if len(beads) >= 3:
                rings.append(beads)
    return rings


def _inside_one_ring(names, rings):
    """True when all named beads belong to one ring, so their angle follows from its constraints."""
    return any(set(names) <= ring for ring in rings)


def topology_from_terms(mapping: dict, structure: dict, terms: list[dict], *, title='Bonded draft',
                        residue_name='MOL', constraint_decimals=None) -> str:
    """Build a complete, mapping-bound topology from editable ordinary terms.

    `residue_name` is the moleculetype and residue the topology writes; it defaults to `MOL`, the name every
    earlier call produced, and a run's initial builder passes the molecule's own CG residue name so the topology
    matches the coordinates it starts from. `constraint_decimals`, when given, limits each ring constraint's
    length to that many decimal places; the initial builder passes 3, and `None` keeps the full formatted value.
    """
    beads = mapping.get('beads', [])
    physical = {bead['name'] for bead in beads if not bead.get('virtual_site')}
    checked = []
    seen = set()
    for term in terms:
        kind, names, function, parameters = _validate_term(term, physical)
        key = canonical_term(kind, names)
        if key in seen:
            raise ValueError('Duplicate bonded term')
        seen.add(key)
        checked.append((kind, names, function, parameters))
    centers = _centers(mapping, structure)
    edges = _physical_edges(mapping, structure)
    existing_angles = {tuple(names) for kind, names, _, _ in checked if kind == 'angles'}
    rings = _constrained_rings(mapping)
    adjacency = {name: set() for name in physical}
    for first, second in edges:
        adjacency[first].add(second)
        adjacency[second].add(first)
    for middle, neighbors in adjacency.items():
        for first, last in itertools.combinations(sorted(neighbors), 2):
            names = [first, middle, last]
            if _inside_one_ring(names, rings):
                continue
            if tuple(names) in existing_angles or tuple(reversed(names)) in existing_angles:
                continue
            if first not in centers or middle not in centers or last not in centers:
                continue
            checked.append(('angles', names, 1, [_angle(centers[first], centers[middle], centers[last]), _FALLBACK_ANGLE_FORCE]))
    by_name = {bead['name']: index for index, bead in enumerate(beads, 1)}
    lines = [f'; {title}', '[ moleculetype ]', f'{residue_name} 1', '', '[ atoms ]']
    for index, bead in enumerate(beads, 1):
        size = bead.get('size', 'R')
        mass = 0 if bead.get('virtual_site') else _MASSES.get(size, 72)
        lines.append(f'{index} {bead.get("type") or "C1"} 1 {residue_name} {bead["name"]} {index} '
                     f'{bead.get("charge", 0)} {mass}')
    ring_pairs = set()
    if mapping.get('rings'):
        lines += ['', '[ constraints ]']
        for ring in mapping['rings']:
            ring_names = ring['beads']
            scale = float(ring.get('scale', 1.15))
            for first, second in itertools.combinations(ring_names, 2):
                if first not in centers or second not in centers:
                    continue
                pair = tuple(sorted((first, second)))
                ring_pairs.add(pair)
                length = _distance(centers[first], centers[second]) * scale
                text = _format(length) if constraint_decimals is None else _format_places(length, constraint_decimals)
                lines.append(f'{by_name[first]} {by_name[second]} 1 {text}')
    bonds = [(names, function, parameters) for kind, names, function, parameters in checked if kind == 'bonds']
    if bonds:
        lines += ['', '[ bonds ]']
        for names, function, parameters in bonds:
            if tuple(sorted(names)) in ring_pairs:
                continue
            indices = ' '.join(str(by_name[name]) for name in names)
            lines.append(f'{indices} {function} ' + ' '.join(_format(value) for value in parameters))
    angles = [(names, function, parameters) for kind, names, function, parameters in checked if kind == 'angles']
    if angles:
        lines += ['', '[ angles ]']
        for names, function, parameters in angles:
            indices = ' '.join(str(by_name[name]) for name in names)
            lines.append(f'{indices} {function} ' + ' '.join(_format(value) for value in parameters))
    dihedrals = [(names, function, parameters) for kind, names, function, parameters in checked if kind == 'dihedrals']
    if dihedrals:
        lines += ['', '[ dihedrals ]']
        for names, function, parameters in dihedrals:
            indices = ' '.join(str(by_name[name]) for name in names)
            lines.append(f'{indices} {function} ' + ' '.join(_format(value) for value in parameters))
    virtual_sites = [(index, bead) for index, bead in enumerate(beads, 1) if bead.get('virtual_site')]
    ring_sites = [(index, bead) for index, bead in virtual_sites
                  if bead['virtual_site'].get('function') != 4]
    frame_sites = [(index, bead) for index, bead in virtual_sites
                   if bead['virtual_site'].get('function') == 4]
    if ring_sites:
        lines += ['', '[ virtual_sitesn ]']
        for index, bead in ring_sites:
            parents = ' '.join(str(by_name[name]) for name in bead['virtual_site']['parents'])
            lines.append(f'{index} 1 {parents}')
    if frame_sites:
        lines += ['', '[ virtual_sites3 ]']
        for index, bead in frame_sites:
            site = bead['virtual_site']
            parents = ' '.join(str(by_name[name]) for name in site['parents'])
            coefficients = ' '.join(_format(value) for value in site['coefficients'])
            lines.append(f'{index} {parents} 4 {coefficients}')
    if virtual_sites:
        lines += ['', '[ exclusions ]']
        for index, bead in virtual_sites:
            parents = ' '.join(str(by_name[name]) for name in bead['virtual_site']['parents'])
            lines.append(f'{index} {parents}')
    return '\n'.join(lines) + '\n'


def _record_versions(record) -> set:
    """Which Martini generations a record's own sources belong to (None where a file does not say)."""
    if 'martini_versions' in record:
        return set(record['martini_versions'])
    stamped = record.get('martini_version')
    if stamped is not None or 'martini_version' in record:
        return {stamped}
    return {_reference_version(reference.get('path') or '') for reference in record.get('references') or []}


def _reference_rank(record, molecule):
    """The fields that order two published references for one bead-type signature."""
    paths = [reference['path'].lower() for reference in record.get('references', [])]
    molecule_name = str(molecule or '').lower().replace('_', '-')
    molecule_match = bool(molecule_name and any(molecule_name in path for path in paths))
    path = min(paths) if paths else ''
    return (int(molecule_match), int(record.get('source_rank', 0)),
            int(record.get('count', 0)), path)


def _reference_preference(record, molecule):
    """Sort key for `_reference_rank`: lower is better, matching `_select_reference`'s ordering."""
    rank = _reference_rank(record, molecule)
    return (-rank[0], -rank[1], -rank[2], rank[3])


def _select_reference(index, kind, types, molecule='', martini_version=None, context=None):
    """The best reference for one term, and whatever else could have described it.

    Three sources, in order. A reference fitted to *this molecule* wins outright: `molecule` names it, and it is the
    only source fitted to the ensemble the project measures against. Then a *named default* in the right context --
    one published row for every molecule with that bead signature beats whatever incidental value a lipid's own
    `[ bonds ]` line happens to carry. Then the best parsed reference, which is where the sugar terms still come from.

    `molecule` used to be the mapping's *whole* name (`DDM draft from the automatic recogniser (Martini 3)`) tested as
    a substring of the path, which is never true, so `references/bartender/DDM.itp` could sit in the tree and never be
    chosen. A name's words are not used as tokens either: `martini`, `draft` and `automatic` would match half the
    reference tree.
    """
    key = _reference_term_key(kind, types)
    candidates = list(index.get(kind, {}).get(key, []))
    named = [record for record in (index.get('named_defaults') or {}).get(kind, {}).get(key, [])
             if context and record['context'] == context]
    if not candidates:
        if named:
            return key, named[0], []
        return key, None, []
    if martini_version is not None:
        # A term may be described by several files, and it is kept only if some source is of the requested
        # generation (or says nothing at all). Guessing a version from bead-type letters cannot work -- Martini 2 and
        # 3 both use `C1` -- and importing a Martini 2 parameter into a Martini 3 model is exactly the mixing this
        # route exists to avoid. When nothing matches, the term falls back to geometry and says so, which is a
        # weaker parameter than a mixed one and a stronger claim than a silent one.
        candidates = [record for record in candidates
                      if martini_version in _record_versions(record) or None in _record_versions(record)]
        if not candidates:
            return key, None, []
    ordered = sorted(candidates, key=lambda record: _reference_preference(record, molecule))
    selected = ordered[0]
    fitted = [record for record in ordered if _reference_rank(record, molecule)[0]]
    fitted_values = {(record['function'], tuple(record['parameters'])) for record in fitted}
    if named and (not fitted or len(fitted_values) > 1):
        # A fit is keyed by bead type, so it cannot say *which* of two bonds with the same signature it fitted -- for
        # a three-bead tail it holds both of them and either would be applied to both. Where the fit is ambiguous like
        # that, the published context-aware default is what knows the difference between a chain end and its middle;
        # where the fit is unambiguous (one value for the pair), it wins as the molecule's own measurement.
        chosen = named[0]
        competing = [record for record in ordered
                     if (record['function'], tuple(record['parameters'])) !=
                     (chosen['function'], tuple(chosen['parameters']))]
        return key, chosen, competing
    selected_rank = _reference_rank(selected, molecule)[:3]
    competing = [record for record in ordered
                 if _reference_rank(record, molecule)[:3] == selected_rank
                 and (record['function'], tuple(record['parameters'])) !=
                 (selected['function'], tuple(selected['parameters']))]
    return key, selected, competing


def _term_provenance(key, selected, competing, *, fallback=False, context=None):
    if selected is None:
        result = {
            'fallback': True,
            'references': [],
            'matched_key': key,
            'confidence': 0.0,
            'ambiguity': [],
        }
        if context is not None:
            result['context'] = context
        return result
    total = selected['count'] + sum(record['count'] for record in competing)
    ambiguity = [
        {'function': record['function'], 'parameters': list(record['parameters']),
         'count': record['count'], 'source_rank': record['source_rank']}
        for record in competing
    ]
    result = {
        'fallback': fallback,
        'references': deepcopy(selected['references']),
        'matched_key': key,
        'confidence': selected['count'] / total if total else 0.0,
        'ambiguity': ambiguity,
    }
    if selected.get('macro'):
        # The published name, so a reader sees which one was applied rather than only its numbers.
        result['macro'] = selected['macro']
    if context is not None:
        result['context'] = context
    return result


def _term_context(physical, names):
    return {
        'types': [physical[name].get('type') or '' for name in names],
        'sizes': [physical[name].get('size') or '' for name in names],
        'arity': len(names),
    }


def generate(mapping: dict, structure: dict, project_root: Path, *, residue_name='MOL') -> dict:
    """Generate a nonpersistent bonded draft for one mapping."""
    if not isinstance(mapping, dict) or not isinstance(structure, dict):
        raise ValueError('A mapping and molecule structure are required')
    physical = {bead['name']: bead for bead in mapping.get('beads', []) if not bead.get('virtual_site')}
    # A mapping that states its Martini generation gets only that generation's references: mixed generations are
    # what this filter exists to prevent, and a mapping that says nothing keeps the old behaviour.
    martini_version = mapping.get('martini_version')
    martini_version = int(martini_version) if isinstance(martini_version, (int, str)) and str(martini_version).isdigit() else None
    centers = _centers(mapping, structure)
    index = reference_bond_index(project_root)
    diagnostics = list(index['diagnostics'])
    terms = []
    molecule = mapping.get('molecule_id') or mapping.get('name', '')
    edges = _physical_edges(mapping, structure)
    # How many beads each one is bonded to, because the named defaults distinguish a chain end from a chain middle and
    # only the graph knows which a bond is. A bond with a terminal bead on either side is an end bond.
    degree = defaultdict(int)
    for first, second in edges:
        degree[first] += 1
        degree[second] += 1
    term_keys = set()
    for first, second in edges:
        first_type = physical.get(first, {}).get('type') or ''
        second_type = physical.get(second, {}).get('type') or ''
        key, selected, competing = _select_reference(
            index, 'bonds', [first_type, second_type], molecule, martini_version,
            context='end' if min(degree[first], degree[second]) <= 1 else 'mid')
        if selected:
            parameters = [_format(value) for value in selected['parameters']]
            function = str(selected['function'])
            provenance = _term_provenance(
                key, selected, competing,
                context=_term_context(physical, [first, second]),
            )
            if competing:
                diagnostics.append(f'Ambiguous reference bond {key}; selected deterministic consensus for {first}-{second}.')
        else:
            if first not in centers or second not in centers:
                raise ValueError(f'Cannot place bond {first}-{second}: bead coordinates are unavailable')
            parameters = [_format(_distance(centers[first], centers[second])), _format(_FALLBACK_BOND_FORCE)]
            function = '1'
            provenance = _term_provenance(
                key, None, [], fallback=True,
                context=_term_context(physical, [first, second]),
            )
            diagnostics.append(f'No exact reference bond for {first_type}|{second_type}; used geometry fallback for {first}-{second}.')
        terms.append({'kind': 'bonds', 'beads': [first, second], 'function': function,
                      'parameters': parameters, 'provenance': provenance})
        term_keys.add(canonical_term('bonds', [first, second]))
    rings = _constrained_rings(mapping)
    adjacency = {name: set() for name in physical}
    for first, second in edges:
        adjacency[first].add(second)
        adjacency[second].add(first)
    for middle, neighbors in adjacency.items():
        for first, last in itertools.combinations(sorted(neighbors), 2):
            if first not in centers or middle not in centers or last not in centers:
                continue
            names = [first, middle, last]
            if _inside_one_ring(names, rings):
                continue
            key, selected, competing = _select_reference(
                index, 'angles', [physical[name].get('type') or '' for name in names], molecule,
                martini_version, context='def')
            if selected:
                function = str(selected['function'])
                parameters = [_format(value) for value in selected['parameters']]
                provenance = _term_provenance(
                    key, selected, competing,
                    context=_term_context(physical, names),
                )
                if competing:
                    diagnostics.append(f'Ambiguous reference angle {key}; selected deterministic consensus for {first}-{middle}-{last}.')
            else:
                function = '1'
                parameters = [_format(_angle(centers[first], centers[middle], centers[last])), _format(_FALLBACK_ANGLE_FORCE)]
                provenance = _term_provenance(
                    key, None, [], fallback=True,
                    context=_term_context(physical, names),
                )
                diagnostics.append(f'No exact reference angle for {key}; used geometry fallback for {first}-{middle}-{last}.')
            term_key = canonical_term('angles', names)
            if term_key in term_keys:
                continue
            terms.append({'kind': 'angles', 'beads': names, 'function': function,
                          'parameters': parameters, 'provenance': provenance})
            term_keys.add(term_key)

    ring_of = {name: index for index, ring in enumerate(rings) for name in ring}
    for second, third in sorted((first, second) for first, second in edges):
        second_ring, third_ring = ring_of.get(second), ring_of.get(third)
        if second_ring is not None and second_ring == third_ring:
            # Both beads belong to one constrained ring: its geometry is fixed, and a type match here is a ring
            # torsion, not a linkage torsion.
            continue
        inter_ring = second_ring is not None and third_ring is not None and second_ring != third_ring
        left = sorted(adjacency.get(second, set()) - {third})
        right = sorted(adjacency.get(third, set()) - {second})
        chosen = None
        for first in left:
            for fourth in right:
                if fourth == first:
                    # A ring closure: on a three-membered ring the bead on the other side of the edge is the same
                    # bead, and `[first, second, third, first]` is not a dihedral. The proper term for this edge is
                    # emitted when the walk starts from a bead that is not the closure.
                    diagnostics.append(
                        f'Skipped a degenerate dihedral over {first}-{second}-{third}: its ends are the same bead.')
                    continue
                names = [first, second, third, fourth]
                key, selected, competing = _select_reference(
                    index, 'dihedrals', [physical[name].get('type') or '' for name in names], molecule,
                    martini_version)
                if not selected:
                    continue
                term_key = canonical_term('dihedrals', names)
                if term_key in term_keys:
                    continue
                if inter_ring:
                    # Published LAC and SUCR each carry one torsion per inter-ring linkage, so emit the best
                    # published match for this edge rather than every bead-type path across it.
                    preference = _reference_preference(selected, molecule)
                    if chosen is None or preference < chosen[0]:
                        chosen = (preference, key, selected, competing, names)
                    continue
                if competing:
                    diagnostics.append(f'Ambiguous reference dihedral {key}; selected deterministic consensus for {first}-{second}-{third}-{fourth}.')
                terms.append({
                    'kind': 'dihedrals', 'beads': names, 'function': str(selected['function']),
                    'parameters': [_format(value) for value in selected['parameters']],
                    'provenance': _term_provenance(
                        key, selected, competing,
                        context=_term_context(physical, names),
                    ),
                })
                term_keys.add(term_key)
        if chosen is not None:
            _preference, key, selected, competing, names = chosen
            if competing:
                diagnostics.append(f'Ambiguous reference dihedral {key}; selected deterministic consensus for {names[0]}-{names[1]}-{names[2]}-{names[3]}.')
            terms.append({
                'kind': 'dihedrals', 'beads': names, 'function': str(selected['function']),
                'parameters': [_format(value) for value in selected['parameters']],
                'provenance': _term_provenance(
                    key, selected, competing,
                    context=_term_context(physical, names),
                ),
            })
            term_keys.add(canonical_term('dihedrals', names))
    topology = topology_from_terms(mapping, structure, terms, title='Automatic bonded draft',
                                   residue_name=residue_name)
    provenance = {
        'algorithm': {'name': 'reference-bond-angle-dihedral-consensus', 'version': '2'},
        'reference_index_sha256': index['index_sha256'],
        'references': sorted({reference['path'] for term in terms for reference in term['provenance']['references']}),
    }
    return {'topology': topology, 'interactions': terms, 'provenance': provenance, 'diagnostics': diagnostics}
