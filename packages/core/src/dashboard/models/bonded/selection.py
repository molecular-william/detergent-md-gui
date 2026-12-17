"""Per-term Fit selection: normalisation, Fast-Forward comment marking and BARTENDER filtering.

A refine may fit the ticked bonds, angles and dihedrals of a starting revision; Fast-Forward may also fit ticked
constraints (BARTENDER keeps constraints fixed). Virtual sites are not fitted terms. The selection is anchored in the
base revision's parsed
topology, with the same order-insensitive canonical key the term table uses, so a caller cannot name a term the
topology does not carry.

The two engines take their selection differently. Fast-Forward fits commented rows and retains the rest, so
`commented_topology` strips every comment from the flexible/constraint rows and puts one comment per selected term
on its rows. BARTENDER fits everything in the topology it is handed, so `filtered_topology` keeps only the selected
flexible rows (atoms, virtual sites and exclusions stay) and `merge_selected_rows` folds the fitted rows back over
the base term by term.
"""
from __future__ import annotations

from . import SECTION_WIDTHS, canonical_term, parse_interactions

#: The kinds a Fit selection may name. Constraints are selectable only for Fast-Forward.
SELECTABLE = ('bonds', 'angles', 'dihedrals')
_TERM_SECTIONS = frozenset((*SELECTABLE, 'constraints'))


def _atom_names(topology):
    """One-based atom index to atom name, read the way `parse_interactions` reads `[ atoms ]`."""
    names = {}
    section = None
    for raw in topology.splitlines():
        body = raw.split(';', 1)[0].strip()
        if not body:
            continue
        if body.startswith('[') and ']' in body:
            inside = body[1:body.index(']')]
            tokens = inside.split()
            section = tokens[0].lower() if tokens else ''
            continue
        if body.startswith('#'):
            continue
        if section == 'atoms':
            fields = body.split()
            if len(fields) >= 5:
                try:
                    names[int(fields[0])] = fields[4]
                except ValueError:
                    continue
    return names


def atom_names(topology):
    """The topology's atom index -> name map, for a merge that works in the model's own numbering."""
    return _atom_names(topology)


def _row_key(section, body, names):
    """A flexible/constraint row's canonical key, or None when it is malformed or names an unknown atom."""
    width = SECTION_WIDTHS.get(section)
    if width is None:
        return None
    fields = body.split()
    if len(fields) < width + 1:
        return None
    try:
        indices = [int(value) for value in fields[:width]]
    except ValueError:
        return None
    beads = [names.get(index) for index in indices]
    if any(name is None for name in beads):
        return None
    return canonical_term(section, beads)


def normalise_selection(topology, selection, *, allow_constraints=False):
    """Validate a selection against a base topology and return its canonical terms.

    The selection is a non-empty list of `{kind, beads}` naming bonds, angles and dihedrals that exist in the
    topology; with `allow_constraints` (Fast-Forward) a ring constraint may be named too. Virtual sites, unknown
    terms, duplicate keys, wrong bead counts and an empty list are refused with a sentence. The answer is in
    topology row order with each term's own bead order, so the same selection always stores and compares the same way.
    """
    selectable = (*SELECTABLE, 'constraints') if allow_constraints else SELECTABLE
    kinds = 'bonds, angles, dihedrals and constraints' if allow_constraints else 'bonds, angles and dihedrals'
    if not isinstance(topology, str):
        topology = ''
    if selection is None:
        raise ValueError('A Fit selection needs at least one bond, angle or dihedral term')
    if not isinstance(selection, list) or not selection:
        raise ValueError('A Fit selection needs at least one bond, angle or dihedral term')
    rows = parse_interactions(topology)
    available = {}
    for row in rows:
        kind = row.get('kind')
        if kind not in selectable:
            continue
        beads = list(row.get('beads') or [])
        available.setdefault(canonical_term(kind, beads), {'kind': kind, 'beads': beads})
    chosen = {}
    for item in selection:
        if not isinstance(item, dict) or set(item) != {'kind', 'beads'}:
            raise ValueError('Each Fit selection term needs kind and beads')
        kind, beads = item.get('kind'), item.get('beads')
        if kind == 'constraints' and not allow_constraints:
            raise ValueError('Constraints can only be selected for a Fast-Forward fit')
        if isinstance(kind, str) and kind.startswith('virtual_sites'):
            raise ValueError('Virtual sites are not fitted terms and cannot be selected')
        if kind not in selectable:
            raise ValueError(f'Only {kinds} can be selected for fitting; got {kind!r}')
        width = SECTION_WIDTHS[kind]
        if (not isinstance(beads, (list, tuple)) or len(beads) != width
                or any(not isinstance(name, str) for name in beads) or len(set(beads)) != width):
            raise ValueError(f'A {kind} Fit selection term names {width} distinct beads')
        key = canonical_term(kind, list(beads))
        if key not in available:
            raise ValueError(f'The {kind} term {list(beads)!r} does not exist in the base revision topology')
        if key in chosen:
            raise ValueError(f'Duplicate Fit selection term: {kind} {list(beads)!r}')
        chosen[key] = available[key]
    ordered, emitted = [], set()
    for row in rows:
        kind = row.get('kind')
        if kind not in selectable:
            continue
        beads = list(row.get('beads') or [])
        key = canonical_term(kind, beads)
        if key in chosen and key not in emitted:
            emitted.add(key)
            ordered.append({'kind': kind, 'beads': beads})
    return ordered


def _section_name(body):
    inside = body[1:body.index(']')]
    tokens = inside.split()
    return tokens[0].lower() if tokens else ''


def commented_topology(topology, selection, *, allow_constraints=False):
    """The base topology prepared for Fast-Forward's comment-driven selection.

    Comments are stripped from every flexible/constraint row so an old comment cannot make a row fit by accident,
    and the selected terms' rows each carry one comment unique per selected term (`fit_1`, `fit_2`, ...). Rows the
    selection does not name keep their values untouched and carry no comment, which makes Fast-Forward retain them.
    A selected constraint carries its comment too when `allow_constraints` says Fast-Forward will fit it.
    """
    selectable = (*SELECTABLE, 'constraints') if allow_constraints else SELECTABLE
    selection = normalise_selection(topology, selection, allow_constraints=allow_constraints)
    names = _atom_names(topology)
    comments = {canonical_term(item['kind'], item['beads']): f'fit_{index}'
                for index, item in enumerate(selection, 1)}
    out, section = [], None
    for raw in topology.splitlines():
        body = raw.split(';', 1)[0].strip()
        if body.startswith('[') and ']' in body:
            section = _section_name(body)
            out.append(raw)
            continue
        if not body or body.startswith('#'):
            out.append(raw)
            continue
        if section in _TERM_SECTIONS:
            prefix = raw.split(';', 1)[0].rstrip()
            if section in selectable:
                key = _row_key(section, body, names)
                if key in comments:
                    out.append(f'{prefix} ; {comments[key]}')
                    continue
            out.append(prefix)
            continue
        out.append(raw)
    return '\n'.join(out) + ('\n' if topology.endswith('\n') else '')


def filtered_topology(topology, selection):
    """The base topology reduced to the selected flexible terms for BARTENDER.

    Only selected bond/angle/dihedral rows survive; constraints and unselected terms are dropped, while `[ atoms ]`,
    virtual sites, exclusions and other non-term sections are preserved. Section headers of term sections with no
    selected row are dropped too, so the writer is handed nothing BARTENDER should not fit.
    """
    selection = normalise_selection(topology, selection)
    names = _atom_names(topology)
    selected = {canonical_term(item['kind'], item['beads']) for item in selection}
    lines = topology.splitlines()
    out, index = [], 0
    while index < len(lines):
        raw = lines[index]
        body = raw.split(';', 1)[0].strip()
        if not (body.startswith('[') and ']' in body):
            out.append(raw)
            index += 1
            continue
        section = _section_name(body)
        block = [raw]
        index += 1
        while index < len(lines):
            following = lines[index]
            candidate = following.split(';', 1)[0].strip()
            if candidate.startswith('[') and ']' in candidate:
                break
            block.append(following)
            index += 1
        if section in _TERM_SECTIONS:
            if section not in SELECTABLE:
                continue
            kept = []
            for line in block[1:]:
                line_body = line.split(';', 1)[0].strip()
                if not line_body or line_body.startswith('#'):
                    continue
                if _row_key(section, line_body, names) in selected:
                    kept.append(line)
            if kept:
                out.extend([block[0], *kept])
        else:
            out.extend(block)
    return ('\n'.join(out) + '\n') if out else ''


def merge_selected_rows(initial_text, fitted_rows, selection):
    """Fold BARTENDER's fitted rows (already in the model's numbering) over the selected base terms.

    Every selected key that BARTENDER wrote replaces its base row(s) at the first base occurrence, keeping the
    fitted row's own orientation and parameters. Every unselected row, every base constraint and all atoms, virtual
    sites and exclusions stay exactly as they were in the base topology. A selected key BARTENDER did not write
    keeps its base row rather than losing the term.
    """
    selection = normalise_selection(initial_text, selection)
    selected = {canonical_term(item['kind'], item['beads']) for item in selection}
    names = _atom_names(initial_text)
    fitted_by_key = {}
    for section in SELECTABLE:
        for row in (fitted_rows or {}).get(section, []) or []:
            body = str(row).split(';', 1)[0].strip()
            key = _row_key(section, body, names)
            if key in selected:
                fitted_by_key.setdefault(key, []).append(body)
    out, emitted, section = [], set(), None
    for raw in initial_text.splitlines():
        body = raw.split(';', 1)[0].strip()
        if body.startswith('[') and ']' in body:
            section = _section_name(body)
            out.append(raw)
            continue
        if body and not body.startswith('#') and section in SELECTABLE:
            key = _row_key(section, body, names)
            if key in selected:
                replacement = fitted_by_key.get(key)
                if replacement:
                    if key not in emitted:
                        out.extend(replacement)
                        emitted.add(key)
                    continue
        out.append(raw)
    return '\n'.join(out).rstrip('\n') + '\n'
