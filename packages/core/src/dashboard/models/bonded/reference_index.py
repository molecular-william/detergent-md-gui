"""Index CG bonded terms from the read-only publication under `references/`.

Split out of `generation.py`; `generation` re-exports every name here so existing callers and tests keep importing
them from there.
"""
from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path

from ... import files
from ..mappings.identity import canonical_sha256
from . import FUNCTIONS

#: One-entry memo for reference_bond_index, keyed on the source stamp. See files.memo.
_BOND_INDEX_CACHE = {}


def _reference_term_key(kind, types):
    values = tuple(str(value) for value in types)
    if kind == 'bonds':
        values = tuple(sorted(values))
    else:
        values = min(values, tuple(reversed(values)))
    return '|'.join(values)


def _source_rank(path):
    """Rank known reference families without reading or mutating their files."""
    normalized = path.lower()
    if 'mad database' in normalized and '/ddm/' in normalized:
        return 4
    if 'martini-ddm' in normalized:
        return 4
    if 'mad database' in normalized:
        return 3
    if 'martini' in normalized:
        return 2
    return 1


# Which Martini generation a reference file belongs to, where the file itself does not say.
#
# `references/martini-ddm.itp` is Martini 2 (its bead types are `P1`/`P2`/`P4`/`C1` with bead masses 44-60), and the
# MAD Database's detergents are the same generation (its DDM entry says it was built by attaching an SDS tail to
# maltose, and its note about bonds over 25000 being treated as constraints is Martini 2's convention). A reference
# whose version is not stated is `None`, which means "usable": an unknown is not evidence of a mismatch, and
# excluding it would silently drop parameters. A sidecar (`<file>.source.json`) may state `martini_version`.
# `references/M3-Lipid-Parameters/` is the published Martini 3 lipid set (DOI 10.1021/acscentsci.5c00755): stating
# its generation is what keeps it out of a Martini 2 mapping's lookup, rather than relying on its version reading as
# unknown -- which is treated as usable, deliberately, for files that genuinely do not say. The same applies to the
# published set: `references/M3-Lipid-Parameters/` is where `dashboard.martini3` reads it, and it is Martini 3
# even though the installed sugar reference carries its `.source.json` sidecar beside it.
_KNOWN_VERSIONS = {'martini-ddm': 2, 'references/mad database/': 2, 'm3-lipid-parameters': 3, 'martini3/': 3}


def _reference_version(relative: str, path=None) -> int | None:
    """The generation a reference file belongs to: from its sidecar, else from a known family, else unknown.

    `path` is the file itself when the caller has it, so a sidecar is found beside the file rather than beside a
    relative string that only resolves from one working directory.
    """
    file_path = Path(path) if path is not None else Path(relative)
    for sidecar in (file_path.with_name(file_path.name + '.source.json'),
                    file_path.with_suffix('.source.json')):
        if sidecar.is_file():
            try:
                stated = json.loads(sidecar.read_text()).get('martini_version')
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(stated, int):
                return stated
    normalized = relative.lower()
    for family, version in _KNOWN_VERSIONS.items():
        if family in normalized:
            return version
    return None


def _parse_reference(path: Path, root: Path, diagnostics: list[str], source_hash: str):
    section = ''
    atom_types = {}
    rows = []
    try:
        lines = path.read_text(errors='replace').splitlines()
    except OSError as exc:
        diagnostics.append(f'{path}: {exc}')
        return rows
    for line_number, raw in enumerate(lines, 1):
        line = raw.split(';', 1)[0].strip()
        if line.startswith('[') and line.endswith(']'):
            section = line[1:-1].strip().lower()
            continue
        if not line or line.startswith(('#', ';')):
            continue
        fields = line.split()
        if section == 'atoms':
            if len(fields) < 2:
                diagnostics.append(f'{path}:{line_number}: malformed atom row')
                continue
            try:
                atom_types[int(fields[0])] = fields[1]
            except ValueError:
                diagnostics.append(f'{path}:{line_number}: malformed atom index')
        elif section in ('bonds', 'angles', 'dihedrals'):
            width = {'bonds': 2, 'angles': 3, 'dihedrals': 4}[section]
            if len(fields) < width + 1:
                diagnostics.append(f'{path}:{line_number}: malformed {section} row')
                continue
            try:
                indices = [int(value) for value in fields[:width]]
                function = int(fields[width])
            except (TypeError, ValueError):
                diagnostics.append(f'{path}:{line_number}: malformed {section} indices/function')
                continue
            expected = FUNCTIONS.get(section, {}).get(function)
            if expected is None:
                diagnostics.append(f'{path}:{line_number}: unsupported {section} function {function}')
                continue
            if len(fields) < width + 1 + expected:
                diagnostics.append(f'{path}:{line_number}: malformed {section} parameters')
                continue
            try:
                parameters = [float(value) for value in fields[width + 1:width + 1 + expected]]
            except (TypeError, ValueError):
                diagnostics.append(f'{path}:{line_number}: malformed {section} parameters')
                continue
            if not all(math.isfinite(value) for value in parameters):
                diagnostics.append(f'{path}:{line_number}: nonfinite {section} parameters')
                continue
            types = [atom_types.get(index) for index in indices]
            if any(not value for value in types):
                diagnostics.append(f'{path}:{line_number}: {section} references unknown atom type')
                continue
            relative = path.relative_to(root).as_posix()
            rows.append({
                'kind': section,
                'key': _reference_term_key(section, types),
                'function': function,
                'parameters': parameters,
                'source_rank': _source_rank(relative),
                'path': relative,
                'line': line_number,
                'sha256': source_hash,
            })
    return rows


#: The contexts of the named defaults that mean something to a molecule this project builds: a bond in the middle of
#: a chain, one at its end, the over-mapping variant, and the general angle default. The file's other contexts
#: (`plasm`, `ether`, `glyc`, `bmp`, `fa`, ...) describe lipids nobody here builds, so they are parsed and never chosen.
NAMED_CONTEXTS = ('mid_5long', 'mid', 'end', 'def')

#: Generalised beats incidental: a named default is one published row for every molecule with that bead signature,
#: where a per-molecule `[ bonds ]` line is whatever that molecule happened to use. It ranks above those lines and
#: below a reference fitted to the molecule itself.
NAMED_DEFAULT_RANK = 9


def _parse_named_defaults(path: Path, root: Path, diagnostics: list[str], source_hash: str) -> dict:
    """The `#define` rows as `{kind: {key: [record]}}`, with the context kept and the macro named.

    This file is a library of named generalised parameters rather than a `[ bondtypes ]` table: `<b|a|d>_<bead
    types>_<context>`. The context is the content -- `b_C1_C1_mid` 0.490 against `b_C1_C1_end` 0.500 -- and a
    three-bead tail has two bonds and both of them end it.
    """
    kinds = {'b': 'bonds', 'a': 'angles', 'd': 'dihedrals'}
    widths = {'bonds': 2, 'angles': 3, 'dihedrals': 4}
    rows = {kind: defaultdict(list) for kind in widths}
    section = ''
    try:
        lines = path.read_text(errors='replace').splitlines()
    except OSError as exc:
        diagnostics.append(f'{path}: {exc}')
        return rows
    relative = path.relative_to(root).as_posix()
    for number, raw in enumerate(lines, 1):
        line = raw.split(';', 1)[0].strip()
        if line.startswith('['):
            section = line.strip('[] ').strip().lower()
            continue
        if not line.startswith('#define') or section not in ('bondtypes', 'angletypes', 'dihedraltypes'):
            continue
        fields = line.split()[1:]
        if len(fields) < 2 or len(fields[0]) < 3:
            continue
        kind = kinds.get(fields[0][0])
        if kind is None or fields[0][1] != '_':
            continue
        body = fields[0][2:]
        context = next((name for name in NAMED_CONTEXTS if body.endswith('_' + name)), None)
        if context is None:
            continue
        types = body[:-(len(context) + 1)].split('_')
        if len(types) != widths[kind]:
            continue
        try:
            function = int(fields[1])
            expected = FUNCTIONS[kind][function]
            parameters = [float(value) for value in fields[2:2 + expected]]
        except (IndexError, KeyError, ValueError):
            continue
        if len(parameters) != expected:
            continue
        key = _reference_term_key(kind, types)
        rows[kind][key].append({
            'macro': fields[0], 'context': context, 'function': function, 'parameters': parameters,
            'count': 1, 'source_rank': NAMED_DEFAULT_RANK,
            'references': [{'path': relative, 'sha256': source_hash, 'line': number}],
            'martini_versions': [],
        })
    return rows


def _reference_paths(root):
    """Every reference ITP the bonded index reads; AA directories are excluded.

    Deliberately the published files under `references/`, the one runtime source: `dashboard.martini3` reads
    these same bytes in place, so indexing them reads one copy.
    """
    reference_root = root / 'references'
    if not reference_root.is_dir() or reference_root.is_symlink():
        return []
    return sorted(path for path in reference_root.rglob('*.itp')
                  if path.is_file() and not path.is_symlink()
                  and '/aa/' not in path.relative_to(root).as_posix().lower())


def reference_bond_index(project_root: Path) -> dict:
    """Index CG bonded terms from reference ITPs without mutating them.

    Cached on the source stamp: otherwise every generate re-walks the reference tree and
    re-hashes each ITP. Treat the returned index as read-only: it is shared.
    """
    root = Path(project_root)
    return files.memo(_BOND_INDEX_CACHE, files.stamp(_reference_paths(root)), lambda: _build_bond_index(root))


def _build_bond_index(root: Path) -> dict:
    """Walk, hash and parse the reference ITPs. Called through the memo above."""
    diagnostics = []
    sources = []
    grouped = {kind: defaultdict(list) for kind in ('bonds', 'angles', 'dihedrals')}
    paths = _reference_paths(root)
    file_hashes = {}
    for path in paths:
        relative = path.relative_to(root).as_posix()
        source_hash = files.sha256(path)
        file_hashes[path] = source_hash
        version = _reference_version(relative, path)
        sources.append({'path': relative, 'sha256': source_hash, 'rank': _source_rank(relative),
                        'martini_version': version})
        for record in _parse_reference(path, root, diagnostics, source_hash):
            # The record carries its own file's generation, so selection never has to resolve a relative path again.
            record['martini_version'] = version
            grouped[record['kind']][record['key']].append(record)

    def pack(records_by_key):
        packed = {}
        for key, records in sorted(records_by_key.items()):
            signatures = Counter((item['function'], tuple(item['parameters'])) for item in records)
            ordered = sorted(
                signatures,
                key=lambda signature: (
                    -max(item['source_rank'] for item in records
                         if (item['function'], tuple(item['parameters'])) == signature),
                    -signatures[signature],
                    min((item['path'], item['line']) for item in records
                        if (item['function'], tuple(item['parameters'])) == signature),
                ),
            )
            packed[key] = []
            for function, parameters in ordered:
                matching = [item for item in records
                            if (item['function'], tuple(item['parameters'])) == (function, parameters)]
                first = min(matching, key=lambda item: (-item['source_rank'], item['path'], item['line']))
                packed[key].append({
                    'function': function,
                    'parameters': list(parameters),
                    'count': signatures[(function, parameters)],
                    'references': [
                        {key: item[key] for key in ('path', 'sha256', 'line')}
                        for item in sorted(matching, key=lambda item: (item['path'], item['line']))
                    ],
                    'source_rank': first['source_rank'],
                    'martini_versions': sorted({item.get('martini_version') for item in matching}, key=str),
                })
        return packed

    bonds = pack(grouped['bonds'])
    angles = pack(grouped['angles'])
    dihedrals = pack(grouped['dihedrals'])
    named_defaults = {kind: defaultdict(list) for kind in ('bonds', 'angles', 'dihedrals')}
    for named_path in paths:
        parsed = _parse_named_defaults(named_path, root, diagnostics, file_hashes[named_path])
        for kind, keyed in parsed.items():
            for key, records in keyed.items():
                named_defaults[kind][key].extend(records)
    payload = {
        'version': 2, 'sources': sources, 'bonds': bonds,
        'angles': angles, 'dihedrals': dihedrals, 'diagnostics': diagnostics,
        'named_defaults': {kind: dict(keyed) for kind, keyed in named_defaults.items()},
    }
    payload['index_sha256'] = canonical_sha256(payload)
    return payload
