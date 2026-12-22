"""Structural edits to a stored topology: a pair's form and newly added terms.

A CG run consumes a revision's topology, so changing a pair from a spring to a rigid constraint (or back), or
adding a bond or dihedral, has to be written into that text. This module is the one writer for those structural
edits. It reads the topology as `grompp` does for the active form (no `FLEXIBLE` define), removes every row of a
converted pair in both preprocessor branches, and writes the result as one explicit top-level row. A read-back
check refuses a rewrite that did not produce exactly the requested active terms.

The public reader `active_pair_form` is also used to validate the keep-form pins; `pair_rows` exposes the raw rows a
fit produced so the fitting layer can keep a pinned form without guessing at a topology's structure.
"""
from __future__ import annotations

from dashboard import itp

from . import _parameter_text, validate_term

FORM_KIND = {'spring': 'bonds', 'rigid': 'constraints'}
KIND_FORM = {kind: form for form, kind in FORM_KIND.items()}
PAIR_SECTIONS = ('bonds', 'constraints')
_TERM_SECTIONS = (*PAIR_SECTIONS, 'dihedrals')
_SECTION_ORDER = {
    'atoms': 0, 'bonds': 1, 'constraints': 2, 'angles': 3, 'dihedrals': 4,
    'exclusions': 5, 'virtual_sitesn': 6, 'virtual_sites3': 7,
    'virtual_sites2': 8, 'virtual_sites1': 9, 'virtual_sites': 10,
}


def _all_rows(topology, lines):
    """Every bond, constraint and dihedral row in the file, ignoring preprocessor branches.

    Both branches are included on purpose: a Fast-Forward pair has a spring in one and a constraint in the other,
    and removing or guarding a pair must see both. `line` is 1-based and matches `itp.sections`.
    """
    rows = []
    for section, entries in itp.sections(topology):
        if section not in _TERM_SECTIONS:
            continue
        width = 2 if section in PAIR_SECTIONS else 4
        for number, body in entries:
            if not body or body.startswith('#'):
                continue
            fields = body.split()
            if len(fields) < width + 1:
                continue
            try:
                indices = tuple(int(field) for field in fields[:width])
                parameters = [float(field) for field in fields[width + 1:]]
            except ValueError:
                continue
            if not parameters:
                continue
            raw = lines[number - 1] if 0 < number <= len(lines) else ''
            comment = raw.split(';', 1)[1].strip() if ';' in raw else ''
            rows.append({'section': section, 'line': number, 'indices': indices,
                         'function': fields[width], 'parameters': parameters, 'comment': comment})
    return rows


def _active_line_numbers(topology):
    return {number for number, _body in itp.active_lines(topology, defines=())}


def _numbers(values):
    return [int(value) if float(value).is_integer() else float(value) for value in values]


def _atom_index_map(topology):
    """The topology's atom name -> one-based index map, from the active `[ atoms ]` section."""
    names = {}
    by_index = {}
    for section, entries in itp.sections(topology, defines=()):
        if section != 'atoms':
            continue
        for _number, body in entries:
            fields = body.split()
            if len(fields) < 5:
                continue
            try:
                index = int(fields[0])
            except ValueError:
                continue
            names.setdefault(fields[4], index)
            by_index[index] = fields[4]
    if not names:
        raise ValueError('The topology carries no [ atoms ] section')
    return names, by_index


def _virtual_site_indices(topology):
    sites = set()
    for section, entries in itp.sections(topology, defines=()):
        if not section.startswith('virtual_sites'):
            continue
        for _number, body in entries:
            fields = body.split()
            if not fields:
                continue
            try:
                sites.add(int(fields[0]))
            except ValueError:
                continue
    return sites


def _single_moleculetype(topology):
    """Refuse structural edits that cannot be attributed to one moleculetype."""
    moleculetypes = sum(1 for section, _entries in itp.sections(topology, defines=()) if section == 'moleculetype')
    if moleculetypes > 1:
        raise ValueError('This topology carries more than one moleculetype; a structural edit would be ambiguous')


def _index_map_for_beads(topology, beads):
    if not isinstance(beads, (list, tuple)):
        raise ValueError('A bead list is required')
    names, by_index = _atom_index_map(topology)
    if len(set(beads)) != len(beads) or any(not isinstance(name, str) for name in beads):
        raise ValueError('A term needs distinct named beads')
    indices = []
    for name in beads:
        if name not in names:
            raise ValueError(f'No bead named {name!r} in this topology')
        indices.append(names[name])
    return tuple(indices), by_index


def _active_pair_row(topology, pair_indices, rows=None):
    active = _active_line_numbers(topology)
    rows = rows if rows is not None else _all_rows(topology, topology.splitlines())
    found = [row for row in rows
             if row['section'] in PAIR_SECTIONS
             and frozenset(row['indices']) == frozenset(pair_indices)
             and row['line'] in active]
    if not found:
        raise ValueError('No active bond or constraint exists for that pair')
    if len(found) != 1:
        raise ValueError('That pair has more than one active bond or constraint row; correct the topology first')
    return found[0]


def pair_rows(topology, beads):
    """Every bond/constraint row for a bead pair, in both branches, with numeric parameters."""
    pair_indices, by_index = _index_map_for_beads(topology, beads)
    if len(pair_indices) != 2:
        raise ValueError('A pair needs exactly two beads')
    rows = _all_rows(topology, topology.splitlines())
    found = [row for row in rows
             if row['section'] in PAIR_SECTIONS and frozenset(row['indices']) == frozenset(pair_indices)]
    return found, by_index


def active_pair_form(topology, beads):
    """The form the next CG run will use for a pair: `spring` or `rigid`."""
    pair_indices, _by_index = _index_map_for_beads(topology, beads)
    if len(pair_indices) != 2:
        raise ValueError('A pair needs exactly two beads')
    row = _active_pair_row(topology, pair_indices)
    return KIND_FORM[row['section']]


def dihedral_rows(topology, beads):
    """Every dihedral row for an ordered quadruple, in both branches, in either direction."""
    indices, _by_index = _index_map_for_beads(topology, beads)
    if len(indices) != 4:
        raise ValueError('A dihedral needs exactly four beads')
    forward = tuple(indices)
    backward = tuple(reversed(indices))
    return [row for row in _all_rows(topology, topology.splitlines())
            if row['section'] == 'dihedrals' and tuple(row['indices']) in (forward, backward)]


def _top_level_sections(lines):
    """Top-level (not inside an #if block) section headers as `(name, line_index)`."""
    found = []
    depth = 0
    for index, raw in enumerate(lines):
        body = raw.split(';', 1)[0].strip()
        if body.startswith('#'):
            fields = body[1:].split()
            directive = fields[0].lower() if fields else ''
            if directive in ('ifdef', 'ifndef', 'if'):
                depth += 1
            elif directive == 'endif':
                depth = max(0, depth - 1)
            continue
        if depth or not body.startswith('[') or ']' not in body:
            continue
        inside = body[1:body.index(']')].split()
        if inside:
            found.append((inside[0].lower(), index))
    return found


def _insert_row(topology, section, row):
    """Insert one top-level row into `section`, creating the section in conventional order if absent."""
    lines = topology.splitlines()
    sections = _top_level_sections(lines)
    header = next((index for name, index in sections if name == section), None)
    if header is not None:
        # Append after the section's last non-blank line, even after a trailing #endif. Existing rows keep their
        # order (and therefore their ids), and the new row is still outside every preprocessor branch.
        following = next((index for _name, index in sections if index > header), len(lines))
        last = header
        for index in range(header + 1, following):
            if lines[index].strip():
                last = index
        lines.insert(last + 1, f' {row}')
    else:
        order = _SECTION_ORDER.get(section)
        if order is None:
            raise ValueError(f'Unsupported topology section: {section}')
        later = [(name, index) for name, index in sections
                 if _SECTION_ORDER.get(name) is not None and _SECTION_ORDER[name] > order]
        marker = min(later, key=lambda item: item[1])[1] if later else None
        block = [f'[ {section} ]', f' {row}']
        if marker is None:
            if lines and lines[-1].strip():
                lines.append('')
            lines.extend(block)
        else:
            if marker and lines[marker - 1].strip():
                block.insert(0, '')
            lines[marker:marker] = block
    return '\n'.join(lines) + ('\n' if topology.endswith('\n') else '')


def _row_text(kind, indices, parameters, comment):
    fields = ' '.join(str(index) for index in indices) + ' 1 ' + ' '.join(_parameter_text(value) for value in parameters)
    return f'{fields} ; {comment}' if comment else fields


def _validated_conversion(topology, conversion, by_index, active_lines, rows):
    if not isinstance(conversion, dict):
        raise ValueError('Each conversion must be an object')
    extra = set(conversion) - {'beads', 'from', 'to', 'parameters'}
    if extra:
        raise ValueError(f'Unknown conversion field: {sorted(extra)[0]}')
    beads = conversion.get('beads')
    pair_indices, _ = _index_map_for_beads(topology, beads)
    if len(pair_indices) != 2:
        raise ValueError('A conversion needs a two-bead pair')
    if any(index in _virtual_site_indices(topology) for index in pair_indices):
        raise ValueError('A virtual site cannot be converted to another form')
    from_form, to_form = conversion.get('from'), conversion.get('to')
    if from_form not in FORM_KIND or to_form not in FORM_KIND:
        raise ValueError('A conversion form must be "spring" or "rigid"')
    if from_form == to_form:
        raise ValueError('A conversion must change the form')
    source = _active_pair_row(topology, pair_indices, rows=rows)
    if KIND_FORM[source['section']] != from_form:
        raise ValueError(f'That pair is currently {KIND_FORM[source["section"]]}, not {from_form}')
    target_kind = FORM_KIND[to_form]
    parameters = validate_term(target_kind, 1, conversion.get('parameters'))
    target_indices = tuple(source['indices'])
    target_beads = [by_index[index] for index in target_indices]
    comment = source['comment'] or '_'.join(target_beads)
    return {
        'beads': target_beads, 'indices': target_indices, 'from': from_form, 'to': to_form,
        'before': _numbers(source['parameters']), 'after': _numbers(parameters), 'parameters': _numbers(parameters),
        'section': target_kind, 'comment': comment,
    }


def _validated_addition(topology, addition, by_index):
    if not isinstance(addition, dict):
        raise ValueError('Each addition must be an object')
    kind = addition.get('kind')
    beads = addition.get('beads')
    if kind == 'bond':
        extra = set(addition) - {'kind', 'beads', 'form', 'parameters', 'keep_form'}
        if extra:
            raise ValueError(f'Unknown bond addition field: {sorted(extra)[0]}')
        indices, _ = _index_map_for_beads(topology, beads)
        if len(indices) != 2:
            raise ValueError('A new bond needs exactly two beads')
        if any(index in _virtual_site_indices(topology) for index in indices):
            raise ValueError('A virtual site cannot be a new bond bead')
        form = addition.get('form')
        if form not in FORM_KIND:
            raise ValueError('A new bond form must be "spring" or "rigid"')
        existing = [row for row in _all_rows(topology, topology.splitlines())
                    if row['section'] in PAIR_SECTIONS
                    and frozenset(row['indices']) == frozenset(indices)]
        if existing:
            raise ValueError('That pair already has a bond or constraint; switch its form instead')
        target_kind = FORM_KIND[form]
        parameters = validate_term(target_kind, 1, addition.get('parameters'))
        keep = addition.get('keep_form', False)
        if not isinstance(keep, bool):
            raise ValueError('keep_form must be true or false')
        target_beads = [by_index[index] for index in indices]
        return {'kind': 'bond', 'beads': target_beads, 'indices': indices, 'form': form,
                'parameters': _numbers(parameters), 'keep_form': keep, 'section': target_kind,
                'comment': '_'.join(target_beads)}
    if kind == 'dihedral':
        extra = set(addition) - {'kind', 'beads', 'function', 'parameters'}
        if extra:
            raise ValueError(f'Unknown dihedral addition field: {sorted(extra)[0]}')
        indices, _ = _index_map_for_beads(topology, beads)
        if len(indices) != 4:
            raise ValueError('A new dihedral needs exactly four beads')
        if any(index in _virtual_site_indices(topology) for index in indices):
            raise ValueError('A virtual site cannot be a new dihedral bead')
        function = addition.get('function', 1)
        if function != 1:
            raise ValueError('Only a proper periodic dihedral (function 1) can be added in this first slice')
        if dihedral_rows(topology, beads):
            raise ValueError('That dihedral already exists; edit or fit that row instead')
        parameters = validate_term('dihedrals', 1, addition.get('parameters'))
        target_beads = [by_index[index] for index in indices]
        return {'kind': 'dihedral', 'beads': target_beads, 'indices': indices, 'function': 1,
                'parameters': _numbers(parameters), 'section': 'dihedrals',
                'comment': '_'.join(target_beads)}
    raise ValueError('An addition must be a bond or a dihedral')


def _check_readback(topology, events):
    lines = topology.splitlines()
    rows = _all_rows(topology, lines)
    active = _active_line_numbers(topology)
    for event in events:
        pair = frozenset(event['indices']) if event.get('kind') == 'bond' or 'from' in event else tuple(event['indices'])
        if event.get('kind') == 'dihedral' or event.get('section') == 'dihedrals':
            matched = [row for row in rows if row['section'] == 'dihedrals'
                       and tuple(row['indices']) == tuple(event['indices'])]
            if len(matched) != 1 or matched[0]['line'] not in active:
                raise RuntimeError('A new dihedral did not read back as one active row')
            if any(abs(stored - wanted) > 1e-12 for stored, wanted in zip(matched[0]['parameters'], event['parameters'])):
                raise RuntimeError('The new dihedral did not read back with the requested parameters')
            continue
        target = event.get('section') or FORM_KIND.get(event.get('to'))
        if target not in PAIR_SECTIONS:
            target = FORM_KIND.get(event.get('to'))
        matched = [row for row in rows if row['section'] in PAIR_SECTIONS
                   and frozenset(row['indices']) == pair]
        if len(matched) != 1 or matched[0]['section'] != target or matched[0]['line'] not in active:
            raise RuntimeError('A converted pair did not read back as one active row in its target section')
        if any(abs(stored - wanted) > 1e-12 for stored, wanted in zip(matched[0]['parameters'], event['parameters'])):
            raise RuntimeError('A converted pair did not read back with the requested parameters')


def apply_changes(topology, *, conversions=(), additions=()):
    """Apply form conversions and new terms to one topology, with no write outside the returned text.

    Returns `(new_topology, conversion_events, addition_events)`. Every conversion and addition is validated before
    any line is removed or inserted; a refused request leaves the caller's string untouched.
    """
    if not isinstance(topology, str) or not topology:
        raise ValueError('A topology string is required')
    conversions = [] if conversions is None else list(conversions)
    additions = [] if additions is None else list(additions)
    if not conversions and not additions:
        return topology, [], []
    _single_moleculetype(topology)
    _names, by_index = _atom_index_map(topology)
    lines = topology.splitlines()
    rows = _all_rows(topology, lines)
    active = _active_line_numbers(topology)

    conversion_specs = []
    seen_pairs = set()
    for conversion in conversions:
        spec = _validated_conversion(topology, conversion, by_index, active, rows)
        pair_key = frozenset(spec['indices'])
        if pair_key in seen_pairs:
            raise ValueError('The same pair appears in more than one conversion')
        seen_pairs.add(pair_key)
        conversion_specs.append(spec)

    addition_specs = []
    seen_additions = set()
    for addition in additions:
        spec = _validated_addition(topology, addition, by_index)
        if spec['kind'] == 'bond':
            key = ('bond', frozenset(spec['indices']))
        else:
            ids = tuple(spec['indices'])
            key = ('dihedral', min(ids, tuple(reversed(ids))))
        if key in seen_additions:
            raise ValueError('The same term appears in more than one addition')
        seen_additions.add(key)
        addition_specs.append(spec)

    remove = set()
    for spec in conversion_specs:
        pair = frozenset(spec['indices'])
        remove.update(row['line'] for row in rows
                      if row['section'] in PAIR_SECTIONS and frozenset(row['indices']) == pair)
    kept = [line for number, line in enumerate(lines, start=1) if number not in remove]
    rewritten = '\n'.join(kept) + ('\n' if topology.endswith('\n') else '')

    events = []
    for spec in conversion_specs:
        row = _row_text(FORM_KIND[spec['to']], spec['indices'], spec['after'], spec['comment'])
        rewritten = _insert_row(rewritten, FORM_KIND[spec['to']], row)
        events.append(spec)
    for spec in addition_specs:
        row = _row_text(spec['section'], spec['indices'], spec['parameters'], spec['comment'])
        rewritten = _insert_row(rewritten, spec['section'], row)
        events.append(spec)
    _check_readback(rewritten, events)
    return rewritten, conversion_specs, addition_specs


def force_pair_form(topology, beads, form, parameters, *, comment=None):
    """Put one existing pair into one form, replacing every row for it in both branches.

    Used by the fitting layer to apply a keep-form pin to the topology an engine produced. The caller supplies the
    parameters it extracted from the engine's output. The read-back check is the same as `apply_changes`.
    """
    if form not in FORM_KIND:
        raise ValueError('A pinned form must be "spring" or "rigid"')
    indices, by_index = _index_map_for_beads(topology, beads)
    if len(indices) != 2:
        raise ValueError('A pair needs exactly two beads')
    parameters = validate_term(FORM_KIND[form], 1, parameters)
    target_beads = [by_index[index] for index in indices]
    lines = topology.splitlines()
    rows = _all_rows(topology, lines)
    pair = frozenset(indices)
    existing = [row for row in rows if row['section'] in PAIR_SECTIONS and frozenset(row['indices']) == pair]
    if not existing:
        raise ValueError('No bond or constraint row exists for the pinned pair')
    label = comment if comment is not None else next((row['comment'] for row in existing if row['comment']), '')
    label = label or '_'.join(target_beads)
    remove = {row['line'] for row in existing}
    kept = [line for number, line in enumerate(lines, start=1) if number not in remove]
    rewritten = '\n'.join(kept) + ('\n' if topology.endswith('\n') else '')
    rewritten = _insert_row(rewritten, FORM_KIND[form],
                            _row_text(FORM_KIND[form], indices, _numbers(parameters), label))
    _check_readback(rewritten, [{'kind': 'bond', 'to': form, 'indices': indices,
                                 'parameters': _numbers(parameters)}])
    return rewritten
