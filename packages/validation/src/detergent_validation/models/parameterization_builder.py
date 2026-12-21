"""Build a model's automatic initial parameterization without fitting or simulating.

The additive Parameterization panel (builder v0.1) turns one saved mapping into one read-only initial revision:

* the *recipe* reads the mapping's head family, rings and pure-carbon tails;
* the *automatic mapping* reuses the engine's sugar-first candidate and re-chunks only the pure-carbon `TAIL`
  beads by the v0.1 tail rule (`chunk_tail`), keeping ring and link beads as the candidate made them;
* the *initial payload* renames the beads to their export names (`B01..`, virtual sites included), resolves the
  molecule's own context and residue name (never the packaged DDM fallback), and asks
  `dashboard.models.bonded.generation.generate` for published Martini 3 defaults with mapped geometry as the
  fallback for terms no reference describes.

Nothing here fits, reads an AA trajectory or queues a simulation; `parameterization.save_initial` stores the result.
"""
from __future__ import annotations

import json
import math
from copy import deepcopy
from pathlib import Path

from dashboard import paths
from dashboard.models import mappings
from dashboard.models.bonded import canonical_term, generation, parameterization, parse_interactions
from dashboard.models.mappings import context as mapping_context
from dashboard.models.mappings import fragments as mapping_fragments
from dashboard.models.mappings import references as mapping_references
from dashboard.models.mappings import store as mapping_store
from dashboard.models.mappings import suggestions as mapping_suggestions
from dashboard.models.molecules import aa as aa_molecules
from dashboard.models.sugars import candidate as sugar_candidate
from dashboard.models.sugars import coords as sugar_coords

#: The builder whose revision source is `parameterization.INITIAL_SOURCE`.
BUILDER_VERSION = '0.1'

#: Initial parameterization precision: every length (a bond's equilibrium length and a ring constraint's length)
#: has at most 3 decimal places (nm) and an angle at most 1 (degrees). Only the geometry parameter is rounded;
#: force constants and dihedral values keep the stored reference's precision.
_LENGTH_DECIMALS = 3
_ANGLE_DECIMALS = 1

#: How the v0.1 tail rule partitions a pure-carbon tail, named for the recipe display.
_TAIL_RULES = {
    0: '4n -> 4s',
    1: '4n+1 -> 5 then 4s',
    2: '4n+2 -> 5+5',
    3: '4n+3 -> 3 then 4s',
}


def chunk_tail(length):
    """The v0.1 tail grouping for a pure-carbon chain, from the head side.

    Returns a tuple of group sizes (heavy atoms per bead) in head-to-tail order. Regular beads hold four
    carbons (`C1`, size R), a three-carbon group is a small bead (`SC1`, size S) and a five-carbon group is the
    overmapped `C1` size R. C6 (4n+2 with n=1) is refused: it has no partition without adjacent small beads and
    the published Martini 3 lipid set has no `SC1-SC1` bond.
    """
    if isinstance(length, bool) or not isinstance(length, int):
        raise ValueError('A tail length must be a whole number of carbon atoms')
    if length < 3:
        raise ValueError(f'A carbon tail of {length} atoms is too short to map: the smallest bead is 3 carbons')
    remainder = length % 4
    if remainder == 0:
        groups = [4] * (length // 4)
    elif remainder == 1:
        groups = [5] + [4] * ((length - 5) // 4)
    elif remainder == 2:
        if length == 6:
            raise ValueError('A C6 tail is unsupported: it would need adjacent SC1-SC1 beads and the published '
                             'Martini 3 lipid set has no SC1-SC1 bond')
        groups = [5, 5] + [4] * ((length - 10) // 4)
    else:
        groups = [3] + [4] * ((length - 3) // 4)
    if sum(groups) != length or any(size not in (3, 4, 5) for size in groups):
        raise ValueError(f'No v0.1 tail grouping for a {length}-atom carbon chain')
    # Only 4n+3 starts with a small bead, so no two small beads can sit beside each other.
    if any(first == 3 and second == 3 for first, second in zip(groups, groups[1:])):
        raise ValueError(f'No v0.1 tail grouping without adjacent small beads for a {length}-atom chain')
    return tuple(groups)


def tail_rule(length):
    """The human-readable v0.1 rule for a tail of this length, or a refusal's own phrase."""
    if isinstance(length, bool) or not isinstance(length, int) or length < 3:
        return 'unsupported'
    if length % 4 == 2 and length == 6:
        return 'unsupported (C6 needs SC1-SC1)'
    return _TAIL_RULES[length % 4]


def _heavy_graph(structure, priority=None):
    """Heavy-atom adjacency; `priority` keeps only these atoms when given (the whole graph otherwise)."""
    atoms = {atom['id']: atom for atom in structure.get('atoms', [])
             if atom.get('heavy') and (priority is None or atom['id'] in priority)}
    adjacency = {atom_id: set() for atom_id in atoms}
    for edge in structure.get('bonds', []):
        if isinstance(edge, dict):
            first, second = edge.get('a'), edge.get('b')
        elif isinstance(edge, (list, tuple)) and len(edge) >= 2:
            first, second = edge[0], edge[1]
        else:
            continue
        if first in adjacency and second in adjacency and first != second:
            adjacency[first].add(second)
            adjacency[second].add(first)
    return atoms, adjacency


def _components(adjacency, nodes):
    """Connected components of a node subset, lowest atom id first."""
    remaining = set(nodes)
    parts = []
    while remaining:
        seed = min(remaining)
        remaining.remove(seed)
        part = {seed}
        stack = [seed]
        while stack:
            node = stack.pop()
            for other in sorted(adjacency.get(node, set()) & remaining):
                remaining.remove(other)
                part.add(other)
                stack.append(other)
        parts.append(part)
    return sorted(parts, key=min)


def _head_order(component, adjacency, full_adjacency=None):
    """Atoms of one tail component from the head side (the atom bonded outside the component) to the end."""
    outside = full_adjacency if full_adjacency is not None else adjacency
    heads = sorted(atom for atom in component
                   if any(neighbor not in component for neighbor in outside.get(atom, set())))
    start = heads[0] if heads else min(component)
    order, seen, queue = [], set(), [start]
    while queue:
        node = queue.pop(0)
        if node in seen:
            continue
        seen.add(node)
        order.append(node)
        queue.extend(sorted(neighbor for neighbor in adjacency.get(node, set()) & component
                            if neighbor not in seen))
    return order + sorted(component - seen)


def _rechunk_tail_beads(candidate, structure):
    """Re-chunk only pure-carbon `TAIL` beads, leaving ring and link beads as the candidate made them."""
    mapping = deepcopy(candidate)
    beads = mapping.get('beads') or []
    atoms = {atom['id']: atom for atom in structure.get('atoms', [])}
    tail_beads = [bead for bead in beads if isinstance(bead, dict)
                  and isinstance(bead.get('name'), str) and bead['name'].startswith('TAIL')]
    if not tail_beads:
        mapping['connections'] = sugar_coords.connections_for(beads, structure)
        return mapping
    # A TAIL bead the candidate made from a non-carbon atom is not one this rule re-chunks; keeping it would leave
    # the tail split between two rules, so refuse rather than silently mixing the two.
    tail_atoms = set()
    for bead in tail_beads:
        owned = [atom for atom in bead.get('atoms', []) if atom in atoms]
        if any(atoms[atom].get('element') != 'C' for atom in owned):
            raise ValueError(f'{bead.get("name")} is not a pure-carbon tail bead; the v0.1 tail rule does not '
                             'cover it')
        tail_atoms.update(owned)
    _, full_adjacency = _heavy_graph(structure)
    _, adjacency = _heavy_graph(structure, tail_atoms)
    components = _components(adjacency, tail_atoms)
    component_beads = []
    new_beads_for = {}
    number = 0
    for component in components:
        groups_needed = chunk_tail(len(component))
        # Whether an atom is on the head side is decided by its bond to an atom outside the tail component, so the
        # head search reads the whole heavy-atom graph while the walk itself stays inside the tail.
        order = _head_order(component, adjacency, full_adjacency)
        groups, at = [], 0
        for size in groups_needed:
            groups.append(sorted(order[at:at + size]))
            at += size
        # Keep the candidate's tail-bead order (lowest atom id first), so an unchanged tail keeps its names/order.
        groups.sort(key=min)
        fresh = []
        for group in groups:
            number += 1
            small = len(group) == 3
            fresh.append({'name': f'TAIL{number}', 'size': 'S' if small else 'R',
                          'type': 'SC1' if small else 'C1', 'atoms': list(group)})
        new_beads_for[id(component)] = fresh
        component_beads.append((component, fresh))
    old_tail_names = {bead['name'] for bead in tail_beads}
    rewritten = []
    emitted = set()
    for bead in beads:
        if not isinstance(bead, dict) or bead.get('name') not in old_tail_names:
            rewritten.append(bead)
            continue
        owned = set(bead.get('atoms') or [])
        match = next((index for index, (component, _fresh) in enumerate(component_beads)
                      if owned & component), None)
        if match is None:
            # A tail bead with no heavy atom left on the graph was not part of the re-chunk; keep it rather than
            # dropping coverage.
            rewritten.append(bead)
            continue
        if match not in emitted:
            rewritten.extend(new_beads_for[id(component_beads[match][0])])
            emitted.add(match)
    for index, (_component, fresh) in enumerate(component_beads):
        if index not in emitted:
            rewritten.extend(fresh)
    mapping['beads'] = rewritten
    mapping['connections'] = sugar_coords.connections_for(rewritten, structure)
    return mapping


#: The atom split of a phosphocholine head: phosphate P with its three non-choline oxygens, the O-CH2-CH2
#: linker, and the choline N with its three methyls. The head is recognised from the heavy-atom graph, not a
#: molecule name, so any fos-choline detergent with this connectivity gets the same template.
_FOS_CHOLINE_HEAD_BEADS = ('phosphate', 'linker', 'choline')


def _fos_choline_head(structure):
    """The recognised fos-choline head atom groups, or None.

    A fos-choline head is a phosphate (a P carrying four oxygens) joined through O-C-C to a quaternary
    nitrogen whose remaining three carbon neighbours are its methyls. Returns
    `{'phosphate': atoms, 'linker': atoms, 'choline': atoms}` with the phosphate bead's oxygen split from the
    choline-side bridging oxygen, matching the Martini 3 partial head (`Q5`, `SP1`, `Q1`).
    """
    atoms, adjacency = _heavy_graph(structure)

    def element(atom):
        return (atoms[atom].get('element') or '').upper()

    def is_choline_nitrogen(atom):
        return (element(atom) == 'N' and len(adjacency[atom]) == 4
                and all(element(other) == 'C' for other in adjacency[atom]))

    for phosphorus in sorted(atoms):
        if element(phosphorus) != 'P':
            continue
        oxygens = {other for other in adjacency[phosphorus] if element(other) == 'O'}
        if len(oxygens) != 4:
            continue
        for bridge in sorted(oxygens):
            for first_carbon in sorted(adjacency[bridge] - {phosphorus}):
                if element(first_carbon) != 'C':
                    continue
                for second_carbon in sorted(adjacency[first_carbon] - {bridge}):
                    if element(second_carbon) != 'C':
                        continue
                    for nitrogen in sorted(adjacency[second_carbon]):
                        if not is_choline_nitrogen(nitrogen):
                            continue
                        phosphate = {phosphorus} | (oxygens - {bridge})
                        linker = {bridge, first_carbon, second_carbon}
                        choline = {nitrogen} | ({other for other in adjacency[nitrogen]
                                                 if element(other) == 'C'} - {second_carbon})
                        if len(phosphate) == 4 and len(linker) == 3 and len(choline) == 4:
                            return {'phosphate': phosphate, 'linker': linker, 'choline': choline}
    return None


def _fos_choline_beads(context, structure, head, index):
    """The head template and v0.1 tail beads for one recognised fos-choline molecule."""
    atoms, adjacency = _heavy_graph(structure)
    head_atoms = set().union(*(head[name] for name in _FOS_CHOLINE_HEAD_BEADS))
    tail_atoms = set(atoms) - head_atoms
    if not tail_atoms or any((atoms[atom].get('element') or '').upper() != 'C' for atom in tail_atoms):
        raise ValueError('A recognised fos-choline head must carry a pure-carbon tail')
    _, tail_adjacency = _heavy_graph(structure, tail_atoms)
    groups = [set(head[name]) for name in _FOS_CHOLINE_HEAD_BEADS]
    for component in _components(tail_adjacency, tail_atoms):
        order = _head_order(component, tail_adjacency, adjacency)
        at = 0
        for size in chunk_tail(len(component)):
            groups.append(set(order[at:at + size]))
            at += size
    groups.sort(key=min)
    beads = []
    for number, group in enumerate(groups, 1):
        suggestion = mapping_fragments.classify(context, group, adjacency, index)
        beads.append({'name': f'B{number:02d}', 'size': suggestion['size'], 'type': suggestion['type'],
                      'atoms': sorted(group), 'suggestion': suggestion})
    return beads


def automatic_mapping(context, root=None, index=None):
    """The v0.1 automatic candidate for one sugar-head or fos-choline-head molecule.

    The engine's sugar-first candidate supplies the ring layer and its link/ring beads; only pure-carbon `TAIL`
    beads are re-chunked by the v0.1 rule. A molecule with no recognised sugar ring but a recognised
    phosphocholine head gets the fos-choline head template (phosphate `Q5`, O-CH2-CH2 linker `SP1`, choline
    `Q1`) and its pure-carbon tail grouped by the same rule. Connections are recomputed from the molecule's AA
    bond graph. Any other molecule is refused with that reason.
    """
    molecule_id = context.get('molecule_id')
    structure = mapping_context.as_structure(context)
    sugar = sugar_candidate(structure, molecule_id)
    fos_choline = _fos_choline_head(structure) if sugar is None else None
    if sugar is None and fos_choline is None:
        raise ValueError(f'The automatic initial builder supports sugar-head and fos-choline-head molecules only: '
                         f'{molecule_id} has no recognised sugar ring or fos-choline head')
    if index is None:
        root = Path(root) if root is not None else paths.current().project_root
        index = mapping_references.load_index(root)
    preview = mapping_suggestions.generate_baseline(context, index)
    if not preview.get('available'):
        reasons = '; '.join(preview.get('reasons') or []) or 'no automatic candidate could be built'
        raise ValueError(f'The automatic initial builder cannot map {molecule_id}: {reasons}')
    if sugar is not None:
        candidate = _rechunk_tail_beads(preview['candidate'], structure)
    else:
        candidate = preview['candidate']
        candidate['beads'] = _fos_choline_beads(context, structure, fos_choline, index)
        candidate['connections'] = sugar_coords.connections_for(candidate['beads'], structure)
    candidate['name'] = f'{molecule_id} automatic mapping (builder v{BUILDER_VERSION})'
    provenance = dict(candidate.get('provenance') or {})
    provenance.update({'builder': 'initial', 'builder_version': BUILDER_VERSION,
                       'tail_rule': 'v0.1 pure-carbon tails grouped from the head side'})
    if fos_choline is not None:
        provenance['head_template'] = 'fos-choline'
    candidate['provenance'] = provenance
    return candidate


def save_automatic_mapping(context, root=None, index=None):
    """Save (or reuse the identical saved) automatic mapping and return the stored mapping."""
    root = Path(root) if root is not None else paths.current().project_root
    candidate = automatic_mapping(context, root=root, index=index)
    try:
        return mappings.save_draft(candidate, context=context)
    except mappings.DuplicateMapping as exc:
        existing = exc.existing
        try:
            return mappings.get(existing, context=context)
        except (FileNotFoundError, OSError, ValueError):
            mapping, _context = load_saved_mapping(root, existing)
            return mapping


def _molecule_context(mapping, root):
    """The mapping's own molecule context, refusing a missing/versionless or changed snapshot.

    Never falls back to the packaged DDM graph: a mapping with no named version is refused rather than silently
    resolved against another molecule or another version.
    """
    if not isinstance(mapping, dict):
        raise ValueError('A mapping is required')
    molecule_id = mapping.get('molecule_id')
    snapshot = mapping.get('molecule_snapshot')
    if not isinstance(molecule_id, str) or not molecule_id:
        raise ValueError('This mapping names no molecule; it cannot be resolved without the packaged DDM fallback')
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get('version'), str):
        raise ValueError('This mapping has no molecule version snapshot; reload the mapping workspace')
    context = mapping_context.build_context(Path(root) / 'molecules', molecule_id, snapshot['version'])
    if not mapping_context.snapshot_matches(snapshot, context):
        raise ValueError('Molecule sources changed since this mapping was saved; reload the mapping workspace')
    return context


def load_saved_mapping(root, file):
    """Load one saved mapping through its own molecule context, returning `(mapping, context)`.

    The stored file is read only to find the molecule version it names, then `mappings.get` validates it against
    that molecule's context -- never against the packaged DDM structure.
    """
    if not isinstance(file, str) or not file:
        raise ValueError('A mapping file is required')
    path = mapping_store.candidate_paths().get(file)
    if path is None or not path.is_file():
        raise FileNotFoundError(file)
    try:
        raw = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError(f'Unreadable mapping {file}: {exc}') from exc
    if not isinstance(raw, dict):
        raise ValueError(f'Mapping {file} is not an object')
    context = _molecule_context(raw, root)
    mapping = mappings.get(file, context=context)
    return mapping, context


def _cg_residue_name(root, mapping, context=None):
    """The molecule's CG residue name, by the molecule record's metadata convention."""
    molecule_id = mapping.get('molecule_id')
    version = (mapping.get('molecule_snapshot') or {}).get('version') if isinstance(mapping, dict) else None
    try:
        record = aa_molecules.inspect(Path(root) / 'molecules', molecule_id, version=version,
                                      generate_metadata=False)
        residue = aa_molecules.cg_residue_name(record)
    except (OSError, ValueError, KeyError, TypeError):
        residue = molecule_id
    if not isinstance(residue, str) or not residue or len(residue) > 5:
        raise ValueError(f'Molecule {molecule_id!r} needs metadata.cg_molecule_type or a molecule_type no longer '
                         'than five characters for topology output')
    return residue


def export_mapping(mapping):
    """A copy of the mapping whose beads carry export names (`B01..` in bead order) everywhere they are named.

    Bead order includes virtual sites, as the mapping export and run topology convention do. Every reference to
    a bead -- ring beads, ring virtual site, connections, virtual-site parents and bonded overrides -- is renamed
    with it, so the generated topology and its term rows speak the same names.
    """
    exported = deepcopy(mapping)
    beads = exported.get('beads') or []
    names = {}
    for index, bead in enumerate(beads, 1):
        if not isinstance(bead, dict):
            continue
        old = bead.get('name')
        replacement = f'B{index:02d}'
        if isinstance(old, str):
            names[old] = replacement
        bead['name'] = replacement
        if 'export_name' in bead:
            bead['export_name'] = replacement
    for bead in beads:
        site = bead.get('virtual_site') if isinstance(bead, dict) else None
        if isinstance(site, dict) and isinstance(site.get('parents'), list):
            site['parents'] = [names.get(name, name) for name in site['parents']]
    for ring in exported.get('rings') or []:
        if not isinstance(ring, dict):
            continue
        if isinstance(ring.get('beads'), list):
            ring['beads'] = [names.get(name, name) for name in ring['beads']]
        if isinstance(ring.get('virtual_site'), str):
            ring['virtual_site'] = names.get(ring['virtual_site'], ring['virtual_site'])
    exported['connections'] = [[names.get(first, first), names.get(second, second)]
                               for first, second in exported.get('connections') or []]
    for term in exported.get('bonded_overrides') or []:
        if isinstance(term, dict) and isinstance(term.get('beads'), list):
            term['beads'] = [names.get(name, name) for name in term['beads']]
    return exported


#: The published Martini 3 reference paths the initial builder accepts as a term's source. A term whose selected
#: reference includes one of these keeps the published value; a local fit (`references/bartender/...`) or a
#: Martini 2/MAD-only entry is not a published M3 default and is replaced by mapped geometry.
_PUBLISHED_REFERENCES = ('references/martini_v3.0.0_sugars_v2.itp',)
_PUBLISHED_PREFIXES = ('references/M3-Lipid-Parameters/',)
_FALLBACK_BOND_FORCE = 5000.0
_FALLBACK_ANGLE_FORCE = 25.0


def _published_reference(reference):
    path = reference.get('path') if isinstance(reference, dict) else None
    if not isinstance(path, str):
        return False
    normalized = path.replace('\\', '/')
    return normalized in _PUBLISHED_REFERENCES or normalized.startswith(_PUBLISHED_PREFIXES)


def _has_published_reference(term):
    provenance = (term.get('provenance') or {}) if isinstance(term, dict) else {}
    references = provenance.get('references') if isinstance(provenance, dict) else None
    return any(_published_reference(reference) for reference in references or [])


def _rounded_term(term):
    """Round one generated term's geometry: a bond's length to 3 decimals, an angle to 1."""
    kind = term.get('kind') if isinstance(term, dict) else None
    if kind not in ('bonds', 'angles'):
        return term
    parameters = list(term.get('parameters') or [])
    if not parameters:
        return term
    places = _LENGTH_DECIMALS if kind == 'bonds' else _ANGLE_DECIMALS
    parameters[0] = generation._format_places(parameters[0], places)
    return {**term, 'parameters': parameters}


def _initial_terms(exported, structure, interactions):
    """Keep published Martini 3 terms and replace every other bond/angle with mapped geometry.

    `generation.generate` picks from its whole reference index, which includes the old bartender fit and MAD
    entries; the initial builder is published-defaults-or-geometry, so a term that selected no published M3
    reference (or any reference at all) becomes the mapped distance/angle with the standard force constants and
    a fallback provenance with no references. A non-published dihedral is dropped: geometry start covers bonds
    and angles, not a torsion. Every kept bond length and angle is rounded here, so the stored initial terms and
    the topology it writes carry the same limited-precision values.
    """
    centers = generation._centers(exported, structure)
    kept = []
    for term in interactions:
        kind = term.get('kind') if isinstance(term, dict) else None
        provenance = term.get('provenance') or {} if isinstance(term, dict) else {}
        if kind not in ('bonds', 'angles', 'dihedrals'):
            kept.append(term)
            continue
        if provenance.get('fallback') or _has_published_reference(term):
            kept.append(term)
            continue
        if kind == 'dihedrals':
            continue
        beads = list(term.get('beads') or [])
        if any(name not in centers for name in beads):
            raise ValueError(f'Cannot place geometry fallback for {kind} {beads}: bead coordinates are unavailable')
        if kind == 'bonds':
            parameters = [generation._format(generation._distance(centers[beads[0]], centers[beads[1]])),
                          generation._format(_FALLBACK_BOND_FORCE)]
        else:
            parameters = [generation._format(generation._angle(centers[beads[0]], centers[beads[1]],
                                                               centers[beads[2]])),
                          generation._format(_FALLBACK_ANGLE_FORCE)]
        fallback = generation._term_provenance(
            provenance.get('matched_key'), None, [], fallback=True, context=provenance.get('context'))
        kept.append({'kind': kind, 'beads': beads, 'function': '1', 'parameters': parameters,
                     'provenance': fallback})
    return [_rounded_term(term) for term in kept]


#: The clearance the initial builder leaves around its starting frame, the same `gmx editconf -d` box padding a CG
#: run uses when it boxes the solute.
_FRAME_MARGIN_NM = 1.5


def _initial_build(mapping, root, *, context=None, structure=None, residue_name=None):
    """The shared work of an initial revision: its residue name, export-named mapping, terms and topology."""
    root = Path(root)
    if context is None:
        context = _molecule_context(mapping, root)
    if structure is None:
        structure = mapping_context.as_structure(context)
    name = _cg_residue_name(root, mapping, context) if not residue_name else residue_name
    exported = export_mapping(mapping)
    generated = generation.generate(exported, structure, root, residue_name=name)
    terms = _initial_terms(exported, structure, generated['interactions'])
    topology = generation.topology_from_terms(
        exported, structure, terms, title='Automatic initial parameterization (builder v0.1)',
        residue_name=name, constraint_decimals=_LENGTH_DECIMALS)
    return {'name': name, 'exported': exported, 'structure': structure, 'terms': terms, 'topology': topology}


def _starting_frame(exported, structure, residue_name):
    """The bead frame the initial revision stores: mapped bead centres in a cubic box that holds them.

    The coordinates are the mapping's own bead centres (equal-weight heavy-atom COG, virtual sites from their
    parents), centred in a box with a margin on every side. Nothing is fitted or simulated; a transfer run re-centres
    the solute into its own box and a CG run boxes it again with `gmx editconf`.
    """
    centers = generation._centers(exported, structure)
    missing = [bead.get('name') for bead in exported.get('beads') or [] if bead.get('name') not in centers]
    if missing:
        raise ValueError('The mapping has no coordinates for beads: ' + ', '.join(str(name) for name in missing))
    positions = [centers[bead['name']] for bead in exported['beads']]
    if not positions:
        raise ValueError('The mapping has no beads to place in a starting frame')
    centroid = [sum(position[axis] for position in positions) / len(positions) for axis in range(3)]
    radius = max(math.dist(position, centroid) for position in positions)
    edge = 2.0 * (radius + _FRAME_MARGIN_NM)
    centered = [[position[axis] - centroid[axis] + edge / 2.0 for axis in range(3)] for position in positions]
    return sugar_coords.gro_text(exported, centered, residue_name=residue_name, box_nm=edge)


def initial_revision(mapping, root, *, context=None, structure=None, residue_name=None):
    """The automatic initial revision and its starting frame, built once and ready for `save_initial`.

    Loads the mapping's own molecule context (version snapshot checked; never the packaged DDM fallback), builds
    the export-named copy, generates the topology and terms with the published defaults and mapped-geometry
    fallback, and returns the payload plus the `mapped.gro` frame the revision records. It fits nothing and runs
    nothing.
    """
    built = _initial_build(mapping, root, context=context, structure=structure, residue_name=residue_name)
    label = mapping.get('name') or mapping.get('file') or 'mapping'
    payload = {
        'engine': parameterization.INITIAL_SOURCE,
        'topology': built['topology'],
        'engine_terms': built['terms'],
        'engine_default_source': 'published',
        'ensemble': {
            'frames': None,
            'source': [f'the saved mapping {label} and its molecule coordinates',
                       'the published Martini 3 reference set',
                       'mapped bead geometry where no published term exists'],
        },
        'aa_reference': None,
        'options': parameterization.normalise_options(mapping),
        'checks': {},
        'builder_version': BUILDER_VERSION,
        'notes': [
            f'Automatic initial parameterization (builder v{BUILDER_VERSION}) from the saved mapping {label}: '
            'published Martini 3 defaults where the bead types match and mapped geometry elsewhere; nothing was '
            'fitted and no AA trajectory was read.',
            f'The topology names its beads by export name in the molecule\'s CG residue {built["name"]}.',
        ],
    }
    frame = _starting_frame(built['exported'], built['structure'], built['name'])
    return payload, {'mapped.gro': frame}


def initial_payload(mapping, root, *, context=None, structure=None, residue_name=None):
    """The automatic initial revision payload for one saved mapping, without its starting frame."""
    payload, _coordinates = initial_revision(mapping, root, context=context, structure=structure,
                                             residue_name=residue_name)
    return payload


def _tail_bead_names(mapping, structure=None, head=None):
    """The names of a mapping's pure-carbon tail beads.

    Sugar mappings name their tails `TAIL*`. A generic or older fos-choline mapping keeps the candidate's
    `B*`/`BEAD*` names, so its tail is read from chemistry: beads with no atom in the recognised head and
    only carbon atoms.
    """
    beads = [bead for bead in mapping.get('beads') or []
             if isinstance(bead, dict) and isinstance(bead.get('name'), str) and not bead.get('virtual_site')]
    named = {bead['name'] for bead in beads if bead['name'].startswith('TAIL')}
    if named:
        return named
    if structure is None:
        # No chemistry to read: the v0.1 tail rule uses only C1/SC1 beads, so a saved mapping that kept the
        # candidate's generic names still has its tail. This is the fallback for a model route without a molecule.
        return {bead['name'] for bead in beads if bead.get('type') in ('C1', 'SC1')}
    if head is None:
        return set()
    head_atoms = set().union(*(head[name] for name in _FOS_CHOLINE_HEAD_BEADS))
    atoms = {atom['id']: atom for atom in structure.get('atoms', []) if atom.get('heavy')}
    names = set()
    for bead in beads:
        owned = [atom for atom in bead.get('atoms') or [] if atom in atoms]
        if owned and not (set(owned) & head_atoms) and all(
                (atoms[atom].get('element') or '').upper() == 'C' for atom in owned):
            names.add(bead['name'])
    return names


def _bead_adjacency(mapping, structure=None, tail_names=None):
    """Tail-bead adjacency and external links, from the mapping's connections (or the AA graph when absent)."""
    beads = [bead for bead in mapping.get('beads') or []
             if isinstance(bead, dict) and isinstance(bead.get('name'), str) and not bead.get('virtual_site')]
    names = [bead['name'] for bead in beads]
    tail = set(tail_names) if tail_names is not None else {name for name in names if name.startswith('TAIL')}
    tail &= set(names)
    adjacency = {name: set() for name in tail}
    external = {}
    connections = mapping.get('connections') or []
    if connections:
        for pair in connections:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                continue
            first, second = pair
            if first in tail and second in tail:
                adjacency[first].add(second)
                adjacency[second].add(first)
            elif first in tail and second in names:
                external.setdefault(first, set()).add(second)
            elif second in tail and first in names:
                external.setdefault(second, set()).add(first)
        return adjacency, external, beads
    if structure is not None:
        atoms = {atom['id']: atom for atom in structure.get('atoms', []) if atom.get('heavy')}
        _, heavy = _heavy_graph(structure)
        owner = {atom: bead['name'] for bead in beads for atom in bead.get('atoms', [])
                 if atom in atoms}
        for atom, neighbors in heavy.items():
            for other in neighbors:
                first, second = owner.get(atom), owner.get(other)
                if first is None or second is None or first == second:
                    continue
                if first in tail and second in tail:
                    adjacency[first].add(second)
                    adjacency[second].add(first)
                elif first in tail and second in names:
                    external.setdefault(first, set()).add(second)
                elif second in tail and first in names:
                    external.setdefault(second, set()).add(first)
    return adjacency, external, beads


def _tail_chains(mapping, structure=None, tail_names=None):
    """Tail components in mapping order, each ordered from its head-side bead to its terminal bead."""
    adjacency, external, beads = _bead_adjacency(mapping, structure, tail_names)
    if not adjacency:
        return []
    order = {bead['name']: index for index, bead in enumerate(beads)}
    remaining = set(adjacency)
    chains = []
    while remaining:
        seed = min(remaining, key=lambda name: (order.get(name, 0), name))
        remaining.remove(seed)
        component = {seed}
        stack = [seed]
        while stack:
            node = stack.pop()
            for other in sorted(adjacency.get(node, set()) & remaining):
                remaining.remove(other)
                component.add(other)
                stack.append(other)
        heads = sorted((name for name in component if external.get(name)), key=lambda name: order.get(name, 0))
        start = heads[0] if heads else min(component, key=lambda name: order.get(name, 0))
        visited, queue, chain = set(), [start], []
        while queue:
            node = queue.pop(0)
            if node in visited:
                continue
            visited.add(node)
            chain.append(node)
            queue.extend(sorted(adjacency.get(node, set()) & component - visited,
                                key=lambda name: order.get(name, 0)))
        chain.extend(sorted(component - visited, key=lambda name: order.get(name, 0)))
        chains.append(chain)
    return chains


def recipe_summary(mapping, structure=None):
    """The recipe read off a saved mapping: family, rings, tails and chains.

    `tail_groups` are the pure-carbon tail beads' atom counts from the head side to the terminal bead (one flat
    list across chains, chains named by `chains`); `tail_length` is their total carbon count and `tail_rule` is
    the v0.1 rule that length takes. The family is read from the chemistry: sugar rings give maltoside or
    glucoside, a recognised phosphocholine head gives fos-choline (the FC12/FC16 name is a fallback when no
    structure is supplied).
    """
    mapping = mapping or {}
    rings = len(mapping.get('rings') or [])
    molecule_id = mapping.get('molecule_id') or (mapping.get('molecule_snapshot') or {}).get('molecule_id')
    head = _fos_choline_head(structure) if structure is not None else None
    if rings == 2:
        family = 'Maltoside'
    elif rings == 1:
        family = 'Glucoside'
    elif rings == 0 and (head is not None or molecule_id in ('FC12', 'FC16')):
        family = 'Fos-choline'
    else:
        family = 'Unresolved'
    beads_by_name = {bead.get('name'): bead for bead in mapping.get('beads') or [] if isinstance(bead, dict)}
    chains = _tail_chains(mapping, structure, _tail_bead_names(mapping, structure, head))
    tail_groups = []
    for chain in chains:
        tail_groups.extend(len(beads_by_name[name].get('atoms') or []) for name in chain)
    tail_length = sum(tail_groups)
    if not chains:
        rule = None
    else:
        lengths = [sum(len(beads_by_name[name].get('atoms') or []) for name in chain) for chain in chains]
        rules = []
        for length in lengths:
            label = tail_rule(length)
            if label not in rules:
                rules.append(label)
        rule = ' / '.join(rules)
    return {'family': family, 'rings': rings, 'tail_length': tail_length,
            'tail_groups': tail_groups, 'tail_rule': rule, 'chains': len(chains)}


def _term_references(revision):
    """The published reference locations each engine term recorded, keyed by canonical term."""
    found = {}
    for term in (revision or {}).get('engine_terms') or []:
        if not isinstance(term, dict):
            continue
        provenance = term.get('provenance') or {}
        references = provenance.get('references') if isinstance(provenance, dict) else None
        if not isinstance(references, list):
            continue
        located = [{'path': str(item['path']), 'line': item.get('line')}
                   for item in references if isinstance(item, dict) and item.get('path')]
        if located:
            found[canonical_term(term.get('kind'), term.get('beads') or [])] = located
    return found


def term_rows(revision, mapping):
    """One row per term of a stored topology, with the store's own source label merged in by id."""
    rows = parse_interactions((revision or {}).get('topology') or '')
    constraints = {frozenset(row['beads']): row for row in rows
                   if row['kind'] == 'constraints' and len(row['beads']) == 2}
    sources = {row.get('id'): row.get('source')
               for row in parameterization.term_sources(revision or {}, mapping or {})}
    references = _term_references(revision)
    result = []
    for row in rows:
        item = {
            'id': row['id'],
            'kind': row['kind'],
            'beads': list(row['beads']),
            'function': row['function'],
            'parameters': list(row['parameters']),
            'source': sources.get(row['id']),
        }
        if row['kind'] == 'bonds':
            # Fast-Forward writes a bond above the constraints threshold in both topology branches; the CG runs
            # use the constraint branch, so the panel must edit that row rather than the inactive spring.
            constraint = constraints.get(frozenset(row['beads']))
            if constraint is not None:
                item['constraint'] = {'id': constraint['id'], 'kind': 'constraints',
                                      'parameters': list(constraint['parameters'])}
        located = references.get(canonical_term(row['kind'], row['beads']))
        if located:
            item['references'] = located
        result.append(item)
    return result
