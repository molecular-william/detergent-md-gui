"""Graph-based structural validation, reuse gate and ring-site preview."""
from collections import Counter

from .. import sugars as carbohydrates
from ..molecules.packaged import molecule
from . import verdict
from .context import as_structure
from .schema import SIZES, check_schema


def validate(data, structure=None, *, context=None, allow_partial=False):
    check_schema(data, allow_empty=allow_partial)
    structure = structure or (as_structure(context) if context is not None else molecule())
    heavy = {a['id'] for a in structure['atoms'] if a['heavy']}
    known = {a['id'] for a in structure['atoms']}
    counts = Counter(a for b in data['beads'] for a in b['atoms'])
    issues = []
    def issue(code, message, bead=None):
        issues.append({'code': code, 'message': message, 'bead': bead})
    for code, ids, title in [
        ('missing', sorted(heavy - counts.keys()), 'Missing heavy atoms'),
        ('duplicate', sorted(a for a, n in counts.items() if n > 1), 'Repeated atom assignments'),
        ('unknown', sorted(counts.keys() - known), 'Unknown atom indices'),
        ('hydrogen', sorted((counts.keys() & known) - heavy), 'Hydrogens must be excluded'),
    ]:
        if ids:
            issue(code, f'{title}: {", ".join(map(str, ids))}')
    # A frame document (the M3 sterol model) places sites by a formula from three parents and represents
    # groups of atoms with them; the four-to-one size convention and the sugar ring rule do not apply.
    frame = any(b.get('virtual_site', {}).get('function') == 4 for b in data['beads'])
    for i,b in enumerate(data['beads']):
        if b.get('virtual_site') and b['virtual_site'].get('function') == 1 \
                and not any(r['virtual_site']==b['name'] for r in data.get('rings',[])):
            issue('virtual_ring',f'{b["name"]}: ring interaction site requires a matching three-bead ring definition',i)
    names = Counter(b['name'] for b in data['beads'])
    for name, count in names.items():
        if count > 1:
            issue('name', f'Duplicate bead name: {name}')
    import networkx as nx
    bond_graph = nx.Graph()
    bond_graph.add_nodes_from(known)
    bond_graph.add_edges_from((a, b) for a, b in structure['bonds'] if a in known and b in known)
    for i, bead in enumerate(data['beads']):
        if bead.get('virtual_site'): continue
        ids = set(bead['atoms']) & heavy
        sugar_bead = any(bead['name'] in r['beads'] for r in data.get('rings', []))
        allowed = {3,4} if sugar_bead and bead['size'] == 'S' else {SIZES[bead['size']]}
        if not frame and len(ids) not in allowed:
            issue('size', f'{bead["name"]}: {len(ids)} heavy atoms; {bead["size"]} defaults to {SIZES[bead["size"]]}. Any shape/branching exception needs justification.', i)
        if not ids:
            issue('empty', f'{bead["name"]}: empty heavy-atom group', i)
        else:
            seen = nx.node_connected_component(bond_graph.subgraph(ids), next(iter(ids)))
            if seen != ids:
                issue('disconnected', f'{bead["name"]}: atoms do not form a connected group in the SwissParam bond graph', i)
    if 'connections' in data:
        edges = {frozenset(pair) for pair in data['connections']}
        physical = {b['name'] for b in data['beads'] if not b.get('virtual_site')}
        connection_graph = nx.Graph()
        connection_graph.add_nodes_from(physical)
        for edge in edges:
            members = list(edge)
            connection_graph.add_edges_from((members[0], other) for other in members[1:])
        seen = nx.node_connected_component(connection_graph, next(iter(physical))) if physical else set()
        if seen != physical or len(edges)!=len(data['connections']):
            issue('connections','Manual CG connectivity must connect all massive beads without duplicate edges')
        for ring in data.get('rings',[]):
            if any(frozenset((a,b)) not in edges for a in ring['beads'] for b in ring['beads'] if a!=b):
                issue('connections','Manual connectivity must retain every paper ring constraint')
    if data.get('rings'):
        recognized = carbohydrates.candidate(structure, 'validation')
        groups = {frozenset(b['atoms']) for b in (recognized or {}).get('beads',[]) if not b.get('virtual_site')}
        for i, b in enumerate(data['beads']):
            if any(b['name'] in r['beads'] for r in data['rings']) and frozenset(b['atoms']) not in groups:
                issue('sugar_fragment', f'{b["name"]}: assignments no longer match a recognized canonical sugar fragment', i)
    edges = {frozenset(p) for p in data.get('connections',[])} or {frozenset((data['beads'][a-1]['name'],data['beads'][b-1]['name'])) for a,b in carbohydrates.physical_edges(data,structure)}
    for term in data.get('bonded_overrides',[]):
        if any(frozenset(p) not in edges for p in zip(term['beads'],term['beads'][1:])):
            issue('connections','Bonded override must follow the saved CG connectivity')
    represented = sum(SIZES[b['size']] for b in data['beads'])
    mismatch = represented - len(heavy)
    if not frame and abs(mismatch) > len(heavy) / 10:
        issue('mismatch', f'Nominal representation is {represented} atoms for {len(heavy)} heavy atoms (difference {mismatch:+}); exceeds ±1 per 10 atoms.')
    centers = []
    atom_lookup = {a['id']:a for a in structure['atoms']}
    # Both sides of the comparison are nanometres: the distances come from the structure, whose units the
    # one rule in sugars/units.py decides, and RADII_NM is already nanometres. Scaling the radii by ten
    # rather than scaling the distances made every pair of beads "overlap" for any molecule chosen in the
    # dashboard -- sucrose measured 15 of 15 pairs and a crowding of 0.947.
    factor = carbohydrates.angstrom_factor(structure)
    for bead in data['beads']:
        pts = [atom_lookup[a]['xyz'] for a in bead['atoms'] if a in atom_lookup]
        if pts:
            centers.append(([sum(p[d] for p in pts)/len(pts) for d in range(3)], bead['size']))
    radii = {size: radius for size, radius in carbohydrates.RADII_NM.items()}
    overlap = 0.0; pairs = 0
    for i, (a, sa) in enumerate(centers):
        for b, sb in centers[i+1:]:
            dist = sum((a[d]-b[d])**2 for d in range(3))**0.5 * factor
            threshold = radii[sa] + radii[sb]
            if dist < threshold:
                overlap += (threshold-dist)/threshold; pairs += 1
    crowding = overlap / max(1, len(centers)*(len(centers)-1)/2)
    # Which findings block which operation is the verdict module's decision; this checker
    # reports what it found and asks for the four permissions.
    return {'issues': issues, 'covered': len(counts.keys() & heavy), 'heavy_atoms': len(heavy),
            'bead_count': len(data['beads']), 'virtual_sites': sum(bool(b.get('virtual_site')) for b in data['beads']), 'represented_atoms': represented, 'mismatch': mismatch,
            'overlap_pairs': pairs, 'overlap_crowding': round(crowding, 4),
            'checks_passed': not issues, 'scientifically_validated': False,
            **verdict.derive(issues)}


def require_usable(data, context, *, operation):
    if data.get('schema_version') == 3:
        if data.get('molecule_id') != context.get('molecule_id') or data.get('molecule_snapshot') != context.get('snapshot'):
            raise ValueError('Mapping belongs to a different molecule source snapshot')
    result = validate(data, context=context, allow_partial=bool(data.get('schema_version') == 3))
    gate = {'approve': 'can_approve', 'export': 'can_export', 'reuse': 'can_reuse'}.get(operation)
    if gate is None:
        raise ValueError('Unknown mapping operation')
    if not result[gate]:
        raise ValueError('Mapping is incomplete or structurally invalid: ' + '; '.join(item['message'] for item in result['issues']))
    return result
