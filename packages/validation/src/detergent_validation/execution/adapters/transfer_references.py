"""The published Martini 3 reference parameterizations offered to water-octanol transfer runs.

Three reference classes are published upstream: sugars (`martini_v3.0.0_sugars_v2.itp`), the lipidome
(`references/M3-Lipid-Parameters/ITPs`) and small molecules
(`references/M3-Small-Molecules/models/martini_v3.0.0_small_molecules_v1.itp`). The transfer panel offers every
moleculetype in each set as one read-only parameterization: there are no revisions to choose.

The catalogue reads the vendored upstream under the project root, the same place `mappings/references.py` reads.
A prepared run copies the chosen entry's topology into its own `inputs/solute.itp` and hashes it, so execution
never reads the checkout. Lipid moleculetype files use named `b_*`/`a_*` tokens defined by `#define` in
`martini_v3.0.0_ffbonded_v2.itp`; those are expanded to the numeric columns here, which keeps a run's `system.top`
on the published Martini force field and its own solute.

Charged entries stay listed (the panel shows them disabled) because the transfer protocol refuses any molecule
with a nonzero bead charge, even when the net charge is zero. The catalogue stores metadata only; a starting frame
is built for the selected entry by `transfer_conformer` when a run is described or prepared.
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from dashboard import files, itp
from dashboard.models import cg_imports

#: The imported CG models are the workspace's own stored ITP + GRO imports, not a published reference set.
IMPORTED_CLASS = 'imported'
CLASSES = (
    {'id': 'own', 'label': 'Own Parameterizations', 'reference': False},
    {'id': 'sugars', 'label': 'M3 Sugars', 'reference': True},
    {'id': 'lipids', 'label': 'M3 Lipids', 'reference': True},
    {'id': 'small-molecules', 'label': 'M3 Small Molecules', 'reference': True},
    {'id': IMPORTED_CLASS, 'label': 'Imported CG models', 'reference': False},
)
REFERENCE_CLASSES = tuple(item['id'] for item in CLASSES if item['reference'])
#: The classes with one read-only form and no revisions: published references and stored imported models.
READ_ONLY_CLASSES = (*REFERENCE_CLASSES, IMPORTED_CLASS)
CLASS_LABELS = {item['id']: item['label'] for item in CLASSES}

SUGARS_SOURCE = 'references/martini_v3.0.0_sugars_v2.itp'
LIPID_DIRECTORY = 'references/M3-Lipid-Parameters/ITPs'
LIPID_FFBONDED = f'{LIPID_DIRECTORY}/martini_v3.0.0_ffbonded_v2.itp'
SMALL_MOLECULES_SOURCE = 'references/M3-Small-Molecules/models/martini_v3.0.0_small_molecules_v1.itp'
#: The lipidome files that define the force field, solvent and ions, not a lipid model of their own.
_LIPID_SKIP = frozenset((
    'martini_v3.0.0.itp', 'martini_v3.0.0_ffbonded_v2.itp',
    'martini_v3.0.0_ions_v1.itp', 'martini_v3.0.0_solvents_v1.itp',
))
_NAMED_PARAMETER = re.compile(r'[bad]_[A-Za-z0-9_]+')
_CACHE = {}


def _source_paths(root, class_id):
    root = Path(root)
    if class_id == 'sugars':
        return [root / SUGARS_SOURCE]
    if class_id == 'lipids':
        directory = root / LIPID_DIRECTORY
        found = sorted(path for path in directory.glob('*.itp')
                       if path.is_file() and not path.is_symlink() and path.name not in _LIPID_SKIP) \
            if directory.is_dir() and not directory.is_symlink() else []
        return [root / LIPID_FFBONDED, *found]
    if class_id == 'small-molecules':
        return [root / SMALL_MOLECULES_SOURCE]
    raise ValueError(f'unknown molecule class {class_id!r}; expected one of own, {", ".join(REFERENCE_CLASSES)}')


def _is_moleculetype(line):
    clean = line.split(';', 1)[0].strip()
    if not clean.startswith('[') or not clean.endswith(']'):
        return False
    return ' '.join(clean[1:-1].lower().split()) == 'moleculetype'


def _molecule_blocks(text):
    """The raw text of each moleculetype, from its `[ moleculetype ]` header to the next one."""
    lines = text.splitlines()
    starts = [index for index, line in enumerate(lines) if _is_moleculetype(line)]
    for first, last in zip(starts, starts[1:] + [len(lines)]):
        yield '\n'.join(lines[first:last]).strip() + '\n'


def _macros(text):
    """The `#define NAME value...` table a named-parameter topology expands through."""
    found = {}
    for raw in text.splitlines():
        code = raw.split(';', 1)[0].strip()
        if not code.startswith('#define'):
            continue
        fields = code.split()
        if len(fields) >= 3:
            found[fields[1]] = ' '.join(fields[2:])
    return found


def _expand_token(token, macros, depth=0):
    if depth > 10 or token not in macros:
        return token
    return ' '.join(_expand_token(part, macros, depth + 1) for part in macros[token].split())


def _expand_block(block, macros):
    """Expand named term tokens (`b_NC3_PO4_def` etc.) while keeping comments and preprocessor branches."""
    if not macros:
        return block
    lines = []
    for raw in block.splitlines():
        code, separator, comment = raw.partition(';')
        if code.lstrip().startswith('#'):
            lines.append(raw)
            continue
        fields = code.split()
        if fields:
            expanded = [_expand_token(token, macros) for token in fields]
            lines.append(' '.join(expanded) + ((' ;' + comment) if separator else ''))
        else:
            lines.append(raw)
    return '\n'.join(lines) + '\n'


def _section_rows(text):
    """The active rows of each section after preprocessing with no defines (FLEXIBLE is off)."""
    sections = {}
    for name, rows in itp.sections(text, defines=()):
        sections.setdefault(name, []).extend(row.split() for _number, row in rows)
    return sections


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _entry(block, source, source_sha256):
    """One moleculetype as the catalogue and the transfer adapter consume it."""
    sections = _section_rows(block)
    moleculetype_rows = sections.get('moleculetype') or []
    atoms = sections.get('atoms') or []
    if not moleculetype_rows or not atoms:
        return None
    entry_name = moleculetype_rows[0][0]
    charges, charge_error = [], None
    for row in atoms:
        charge = _number(row[6]) if len(row) > 6 else None
        if charge is None:
            charge_error = 'an [ atoms ] row does not carry a readable charge column'
            break
        charges.append(charge)
    reason = charge_error
    if reason is None and any(abs(value) > 0 for value in charges):
        reason = (f'{entry_name} carries a nonzero bead charge; the transfer protocol decouples an uncharged '
                  'model only')
    unresolved = sorted({token for name in ('bonds', 'constraints', 'angles', 'dihedrals')
                         for row in sections.get(name, ()) for token in row
                         if _NAMED_PARAMETER.fullmatch(token)})
    if reason is None and unresolved:
        reason = 'unresolved named parameter(s): ' + ', '.join(unresolved)
    return {
        'id': entry_name, 'moleculetype': entry_name, 'name': entry_name,
        'beads': len(atoms), 'charge': sum(charges), 'eligible': reason is None, 'reason': reason,
        'topology': block, 'atom_names': [row[4] if len(row) > 4 else str(index + 1)
                                          for index, row in enumerate(atoms)],
        'source': source, 'source_sha256': source_sha256,
    }


def _class_data(root, class_id):
    """Parse one published class; unavailable when its published file is not installed here."""
    root = Path(root)
    paths = _source_paths(root, class_id)
    present = [path for path in paths if path.is_file() and not path.is_symlink()]
    label = CLASS_LABELS[class_id]
    if not present:
        expected = paths[0].relative_to(root).as_posix() if paths else 'references/'
        return {'id': class_id, 'label': label, 'reference': True, 'available': False,
                'reason': f'{label} is not installed: {expected} is missing from this checkout',
                'sources': [], 'entries': []}
    if class_id == 'lipids' and not (root / LIPID_FFBONDED).is_file():
        return {'id': class_id, 'label': label, 'reference': True, 'available': False,
                'reason': f'{label} named parameters need {LIPID_FFBONDED}, which is missing',
                'sources': [], 'entries': []}
    macro_source = _macros((root / LIPID_FFBONDED).read_text(errors='replace')) if class_id == 'lipids' else {}
    entries, seen = [], set()
    for path in present:
        if class_id == 'lipids' and path == root / LIPID_FFBONDED:
            continue
        text = path.read_text(errors='replace')
        relative = path.relative_to(root).as_posix()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        macros = {**macro_source, **_macros(text)}
        for raw in _molecule_blocks(text):
            block = _expand_block(raw, macros)
            entry = _entry(block, relative, digest)
            if entry is None or entry['id'] in seen:
                continue
            seen.add(entry['id'])
            entries.append(entry)
    sources = sorted({entry['source'] for entry in entries})
    return {'id': class_id, 'label': label, 'reference': True, 'available': bool(entries),
            'reason': None if entries else f'{label} holds no readable moleculetype',
            'sources': sources, 'entries': entries}


def _imported_entry(record, *, include_topology=False):
    """One stored imported CG model as the transfer class and adapter read it.

    Its own files are the authority: the record's preprocessing status and the catalogue's own reader decide
    eligibility, including the transfer protocol's neutral-solute rule (no nonzero bead charge, even if the net
    charge is zero). The coordinates are the record's stored `solute.gro`; no conformer is built.
    """
    identifier = record['id']
    name = record.get('name') or identifier
    check = (record.get('checks') or {}).get('preprocess') or {}
    model = entry = None
    reason = None
    if check.get('status') != 'passed':
        detail = str(check.get('detail') or '').strip()
        reason = (f'imported CG model {name} has not passed GROMACS preprocessing '
                  f'({check.get("status") or "unknown"})' + (f': {detail}' if detail else ''))
    else:
        try:
            model = cg_imports.model(identifier)
        except (KeyError, ValueError, OSError, UnicodeError) as exc:
            reason = str(exc)
        else:
            entry = _entry(model['topology'], f'imported_cg/{identifier}', '')
            if entry is None:
                reason = f'imported CG model {name} has no readable moleculetype'
            else:
                reason = entry['reason']
    model_fields = record.get('model') or {}
    files = record.get('files') or {}
    data = {
        'id': identifier, 'moleculetype': (model or {}).get('molecule_type') or (entry or {}).get('id') or '',
        'name': name, 'molecule': record.get('molecule_id'),
        'residue': (model or {}).get('residue') or model_fields.get('residue') or '',
        'beads': (entry or {}).get('beads') or model_fields.get('beads') or 0,
        'charge': (entry or {}).get('charge') if entry else (model_fields.get('net_charge') or 0.0),
        'eligible': reason is None, 'reason': reason, 'preprocess': check.get('status'),
        'source': f'imported_cg/{identifier}',
        'source_sha256': ((files.get('topology') or {}).get('sha256') or ''),
    }
    if include_topology:
        data.update({
            'topology': (model or {}).get('topology') or '',
            'coordinates_text': (model or {}).get('coordinate_bytes', b'').decode() if model else '',
            'atom_names': (entry or {}).get('atom_names') or [],
            'files': files, 'molecule_id': record.get('molecule_id'), 'record': record,
            'coordinates_sha256': ((files.get('coordinates') or {}).get('sha256') or ''),
        })
    return data


def _imported_class():
    entries = []
    for record in cg_imports.records():
        item = _imported_entry(record)
        entries.append({key: item[key] for key in
                        ('id', 'moleculetype', 'name', 'molecule', 'residue', 'beads', 'charge', 'eligible',
                         'reason')})
    label = CLASS_LABELS[IMPORTED_CLASS]
    return {'id': IMPORTED_CLASS, 'label': label, 'reference': False,
            'available': bool(entries),
            'reason': None if entries else 'No imported CG model is stored in this workspace',
            'sources': [], 'entries': entries}


def _full(root):
    root = Path(root)
    paths = []
    for class_id in REFERENCE_CLASSES:
        paths.extend(_source_paths(root, class_id))
    key = (str(root), tuple(str(path) for path in paths), files.stamp(paths))
    return files.memo(_CACHE, key, lambda: {class_id: _class_data(root, class_id)
                                             for class_id in REFERENCE_CLASSES})


def catalogue(root):
    """The public, serialisable class table for `GET /api/transfer/catalogue` (no topology text)."""
    classes = []
    full = _full(root)
    for definition in CLASSES:
        if definition['id'] == IMPORTED_CLASS:
            data = _imported_class()
            classes.append({
                'id': data['id'], 'label': data['label'], 'reference': False,
                'available': data['available'], 'reason': data['reason'], 'sources': [],
                'entries': data['entries'],
            })
            continue
        if not definition['reference']:
            classes.append(dict(definition))
            continue
        data = full[definition['id']]
        classes.append({
            'id': data['id'], 'label': data['label'], 'reference': True,
            'available': data['available'], 'reason': data['reason'], 'sources': data['sources'],
            'entries': [{'id': entry['id'], 'moleculetype': entry['moleculetype'], 'beads': entry['beads'],
                         'charge': entry['charge'], 'eligible': entry['eligible'], 'reason': entry['reason']}
                        for entry in data['entries']],
        })
    return classes


def entry(class_id, entry_id, root):
    """One reference or imported entry, topology included, or a refusal naming the class or entry."""
    if class_id == IMPORTED_CLASS:
        wanted = str(entry_id or '').strip()
        if not wanted:
            raise ValueError(f'{CLASS_LABELS[IMPORTED_CLASS]} needs an imported record id to simulate')
        try:
            record = cg_imports.get(wanted)
        except KeyError as exc:
            raise ValueError(f'{CLASS_LABELS[IMPORTED_CLASS]} has no imported model named {wanted}') from exc
        return _imported_entry(record, include_topology=True)
    if class_id not in REFERENCE_CLASSES:
        raise ValueError(f'unknown molecule class {class_id!r}; expected one of '
                         + ', '.join((*REFERENCE_CLASSES, IMPORTED_CLASS)))
    data = _full(root)[class_id]
    if not data['available']:
        raise ValueError(data['reason'])
    wanted = str(entry_id or '').strip()
    if not wanted:
        raise ValueError(f'{data["label"]} needs a published parameterization to simulate')
    found = next((item for item in data['entries'] if item['id'] == wanted), None)
    if found is None:
        raise ValueError(f'{data["label"]} has no published parameterization named {wanted}')
    return found
