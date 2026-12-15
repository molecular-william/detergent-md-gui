"""Mapping document schema, size constants and blueprint builders.

Pure functions; no filesystem access. Structural validation is separated from
graph-based validation in mapping_graph.py. The automatic path is
`algorithms.generate`, which takes a context. Candidate identity lives in
``identity.py``, which this module no longer restates.
"""
import math

from .. import bonded

SIZES = {'R': 4, 'S': 3, 'T': 2}
LABELS = {'d', 'a', 'e', 'v'}
# A ring's constraint length is its measured bead-pair distance times this scale. 1.15 is the paper's convention
# and stays what the recogniser writes; a mapping may state its own, because the ring experiment compares that
# convention against the distance the molecule actually measures. Outside this range it is not a ring at all.
RING_SCALES = (0.5, 2.0)


def check_schema(data, *, allow_empty=False, representation_mode=None):
    # The type check is first because `data.get` on a non-dict is an AttributeError: with the isinstance half
    # folded into the condition below, a caller that passed a list or `None` got a server error out of a
    # validator whose whole contract is the ValueError a route turns into a 400 -- the `not isinstance(data, dict)`
    # that was meant to catch it never ran. Found by unit/test_properties_mapping_schema.py, which is why that
    # test asserts the exception *type* rather than that something was raised.
    if not isinstance(data, dict):
        raise ValueError('A mapping document must be an object')
    representation_mode = representation_mode or data.get('representation_mode')
    if not isinstance(data.get('name'), str) or not 1 <= len(data['name'].strip()) <= 160:
        raise ValueError('Give this candidate a name (1–160 characters)')
    beads = data.get('beads')
    minimum = 0 if allow_empty else 1
    if not isinstance(beads, list) or not minimum <= len(beads) <= 100:
        raise ValueError(f'A candidate must contain {minimum}–100 bead groups')
    for bead in beads:
        if not isinstance(bead, dict) or not isinstance(bead.get('name'), str) or not 1 <= len(bead['name']) <= 40:
            raise ValueError('Every bead needs a name (1–40 characters)')
        if bead.get('size') not in SIZES:
            raise ValueError('Bead size must be R, S or T')
        if bead.get('label') not in (None, '') and bead.get('label') not in LABELS:
            raise ValueError('Bead label must be d, a, e or v')
        if not isinstance(bead.get('atoms'), list) or len(bead['atoms']) > 200 or any(type(x) is not int or x < 1 for x in bead['atoms']):
            raise ValueError('Atom assignments must be lists of positive integer indices')
        if 'virtual_site' in bead:
            site = bead['virtual_site']
            if not isinstance(site, dict):
                raise ValueError('A virtual site must be an object')
            function = site.get('function')
            if function not in (1, 4):
                raise ValueError('A virtual site is function 1 (equal-weight ring site) or 4 (frame site)')
            parents = site.get('parents')
            if not isinstance(parents, list) or len(parents) != 3 or any(not isinstance(p, str) for p in parents) or len(set(parents)) != 3:
                raise ValueError('A virtual site needs three distinct parent bead names')
            physical = {b.get('name') for b in beads if not b.get('virtual_site')}
            if not set(parents) <= physical:
                raise ValueError('Virtual site parent is missing or is itself virtual')
            if function == 1:
                # The carbohydrate ring interaction site represents no atoms: the ring's beads do.
                if bead['atoms']:
                    raise ValueError('A ring interaction site carries no exclusive AA atoms of its own')
                if bead.get('type') != 'TC4' or bead['size'] != 'T':
                    raise ValueError('Carbohydrate ring interaction sites must be tiny TC4')
            else:
                coefficients = site.get('coefficients')
                if (not isinstance(coefficients, list) or len(coefficients) != 3
                        or any(isinstance(value, bool) or not isinstance(value, (int, float))
                               or not math.isfinite(value) for value in coefficients)):
                    raise ValueError('A frame virtual site needs three finite coefficients')
                if not isinstance(bead.get('type'), str) or not bead['type'].strip():
                    raise ValueError('A frame virtual site needs a bead type')
                if not bead['atoms']:
                    raise ValueError('A frame virtual site must name the heavy atoms it represents')
    connections = data.get('connections', [])
    physical = {b['name'] for b in beads if not b.get('virtual_site')}
    if not isinstance(connections,list) or len(connections)>300: raise ValueError('Invalid CG connections')
    for pair in connections:
        if not isinstance(pair,list) or len(pair)!=2 or any(not isinstance(n,str) or n not in physical for n in pair) or pair[0]==pair[1]:
            raise ValueError('CG connections must name two distinct massive beads')
    rings = data.get('rings', [])
    if not isinstance(rings, list) or len(rings) > 30: raise ValueError('Invalid sugar ring definitions')
    used = set(); byname = {b['name']:b for b in beads}
    for ring in rings:
        if not isinstance(ring, dict): raise ValueError('Invalid sugar ring')
        parents = ring.get('beads')
        if not isinstance(parents, list) or len(parents) != 3 or any(not isinstance(p,str) for p in parents) or len(set(parents)) != 3:
            raise ValueError('A sugar ring needs three distinct bead names')
        if not set(parents) <= byname.keys() or used & set(parents): raise ValueError('Missing or overlapping sugar ring beads')
        if any(byname[p].get('virtual_site') for p in parents): raise ValueError('Ring vertices must be massive beads')
        used.update(parents)
        site_name = ring.get('virtual_site')
        site = byname.get(site_name, {})
        if representation_mode == 'physical_only_ring_constrained':
            if site_name is not None: raise ValueError('Physical-only ring definitions cannot reference virtual sites')
        elif site.get('virtual_site',{}).get('parents') != parents:
            raise ValueError('Ring virtual site parents disagree with its ring')
        scale = ring.get('scale')
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) \
                or not RING_SCALES[0] <= scale <= RING_SCALES[1]:
            raise ValueError(f'A ring scale must be a number between {RING_SCALES[0]} and {RING_SCALES[1]}')
    bonded.validate(data)


def fragment_groups(structure):
    """Heavy atoms grouped into connected fragments of at most four, lowest id first.

    The single grouping. A molecule with no verified template is grouped the same way
    wherever the question is asked: the automatic candidate and the mapping suggestions
    both fall back to this.
    """
    heavy = [a['id'] for a in structure['atoms'] if a['heavy']]
    adjacency = {atom_id: set() for atom_id in heavy}
    for a, b in structure['bonds']:
        if a in adjacency and b in adjacency:
            adjacency[a].add(b); adjacency[b].add(a)
    unassigned = set(heavy); groups = []
    while unassigned:
        seed = min(unassigned); group = {seed}; unassigned.remove(seed)
        frontier = set(adjacency[seed]) & unassigned
        while frontier and len(group) < 4:
            atom = min(frontier); frontier.discard(atom)
            if atom not in unassigned: continue
            group.add(atom); unassigned.remove(atom)
            frontier |= (adjacency[atom] & unassigned)
        unassigned -= group; groups.append(sorted(group))
    return groups
