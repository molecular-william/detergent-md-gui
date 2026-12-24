"""Imported coarse-grained parameterizations: named ITP + GRO models attached to a catalogue molecule.

A model is stored under `<workspace>/imported_cg/<id>/` with its own files, a generated pdc placement template and a
record of where it came from and what the import checked. It is deliberately not a `molecules/` version: the
molecule's all-atom folder and every all-atom workflow keep reading what they read before, while the CG run types
read this store by the model's id. The record holds the submitted names and hashes so the canonical names on disk
(`solute.itp`, `solute.gro`, `water.gro`) do not lose where the files came from.

The file checks are the catalogue's own CG reader (`aa_molecules.cg_model`). The one other check is a GROMACS
preprocessing pass (`gmx grompp`) on a one-molecule system with the published Martini 3 force field; it is recorded
as passed, failed or unavailable and is never a claim about stability or scientific validity.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from pathlib import Path

from .. import files, itp, martini3, paths
from ..analysis.runs import structures
from ..execution import tools
from ..execution.environment import environment
from .molecules import aa as aa_molecules

#: The store directory under the workspace.
STORE = 'imported_cg'
#: A record id: like a composition id, so the display name can change without moving files.
ID = re.compile(r'[a-f0-9]{16}')
MAX_NAME = 160
MAX_SOURCE = 500
#: The import contract's per-file cap, shared with `/api/molecules/import`.
MAX_BYTES = 8 * 1024 * 1024
#: The published force field an ITP may include; any other include is refused because an import carries one file.
FORCE_FIELD_INCLUDE = 'martini_v3.0.0.itp'
#: The published Martini files a submitted topology may include; a run's own system topology adds them.
PUBLISHED_INCLUDES = frozenset(martini3.REQUIRED)
#: Sections that belong to a force field or a whole system, never to the single molecule this store keeps.
WRAPPER_SECTIONS = frozenset({'system', 'molecules'})
FORCE_FIELD_SECTIONS = frozenset({'defaults', 'atomtypes', 'bondtypes', 'constrainttypes', 'angletypes',
                                  'dihedraltypes', 'cmaptypes'})
WATER_BOX = 'resources/templates/small_mols_fast_forward/4_CG_sim/inputs/water.gro'
CHECK_MDP = 'resources/templates/small_mols_fast_forward/4_CG_sim/inputs/minimization.mdp'
#: The canonical names the folder uses; `discover` reads the one ITP/GRO pair, and osmotic reads the three solute files.
TOPOLOGY = 'solute.itp'
COORDINATES = 'solute.gro'
WATER = 'water.gro'
METADATA = 'metadata.json'
TEMPLATE = 'micelle_template.json'
RECORD = 'record.json'

#: The same plain-name rule the molecule import route uses.
_FILE_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_. -]{0,99}')


class DuplicateName(ValueError):
    """A name another imported CG model of the same molecule already carries."""


def storage_root() -> Path:
    return paths.current().workspace / STORE


def _validate_id(identifier):
    if not isinstance(identifier, str) or not ID.fullmatch(identifier):
        raise ValueError('Invalid imported CG model id')
    return identifier


def _folder(identifier) -> Path:
    return storage_root() / _validate_id(identifier)


def _record_path(identifier) -> Path:
    return _folder(identifier) / RECORD


def _text(value, field, limit):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'{field} must be a nonempty string')
    value = value.strip()
    if len(value) > limit:
        raise ValueError(f'{field} must be at most {limit} characters')
    return value


def _submitted_name(name, field, suffixes):
    if isinstance(suffixes, str):
        suffixes = (suffixes,)
    if (not isinstance(name, str) or not _FILE_NAME.fullmatch(name) or '..' in name
            or Path(name).name != name):
        raise ValueError(f'{field}.name must be a plain file name, not a path')
    if Path(name).suffix.lower() not in suffixes:
        raise ValueError(f'{field}.name must end in ' + ' or '.join(suffixes))
    return name


def _submitted_text(text, name, field):
    if not isinstance(text, str):
        raise ValueError(f'{field}.text must be the file\'s text')
    data = text.encode('utf-8')
    if len(data) > MAX_BYTES:
        raise ValueError(f'{field}: {name} is {len(data)} bytes, over the 8 MiB input limit')
    return data


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _normalize_topology(text):
    """Reduce a submitted .itp or .top to the one molecule type the store reads.

    A `.top` is often a full system topology: it includes the published Martini 3 force-field, solvent and ion files
    and wraps the molecule in `[ system ]` and `[ molecules ]`. Those published includes and those two wrapper
    sections are removed here, because every run's own system topology adds them. Any other include is refused --
    one file is submitted, so it could not be carried and following it would silently depend on files the import
    never saw. They are left out of the store; force-field sections (`[ defaults ]`, `[ atomtypes ]`, bonded type
    tables) are refused rather than guessed at, because the published set is the force field a run reads.
    """
    kept, removed_includes = [], []
    for raw in text.splitlines(keepends=True):
        body = raw.split(';', 1)[0].strip()
        match = re.fullmatch(r'#include\s+"([^"\\]+)"\s*', body)
        if match:
            name = Path(match.group(1)).name
            if name in PUBLISHED_INCLUDES:
                removed_includes.append(name)
                continue
            raise ValueError(f'the topology includes {match.group(1)!r}; an imported model must be one self-contained '
                             'topology (only the published Martini 3 force-field, solvent and ion files may be '
                             'included)')
        kept.append(raw)
    result, removed_sections, force_field = [], [], []
    section = None
    for raw in kept:
        body = raw.split(';', 1)[0].strip()
        header = re.fullmatch(r'\[\s*([^\]]+?)\s*\]', body)
        if header:
            section = header.group(1).strip().lower()
            if section in WRAPPER_SECTIONS:
                removed_sections.append(section)
                continue
            if section in FORCE_FIELD_SECTIONS:
                force_field.append(section)
                continue
            result.append(raw)
            continue
        if section in WRAPPER_SECTIONS or section in FORCE_FIELD_SECTIONS:
            continue
        result.append(raw)
    if force_field:
        names = ', '.join(f'[{name}]' for name in dict.fromkeys(force_field))
        raise ValueError(f'the topology defines force-field sections ({names}); an imported model is one molecule '
                         'type using the published Martini 3 set, not a force field')
    return ''.join(result), removed_includes, list(dict.fromkeys(removed_sections))


def _boxed_gro(text):
    """The submitted coordinates with a padded box for the preprocessing check; atom rows are untouched."""
    lines = text.splitlines()
    if len(lines) < 2:
        raise ValueError('the coordinates are not a .gro file')
    try:
        count = int(lines[1].strip())
    except ValueError as exc:
        raise ValueError('the coordinates are not a .gro file') from exc
    atoms = structures.read_gro_text(text)
    if len(atoms) != count:
        raise ValueError('the coordinates do not state the atoms they hold')
    positions = [atom['position'] for atom in atoms]
    box = [max(max(axis) - min(axis) + 4.0, 4.0) for axis in zip(*positions)]
    body = lines[:2 + count]
    return '\n'.join(body + [' '.join(f'{value:.5f}' for value in box)]) + '\n'


def _gmx_version(gmx):
    try:
        result = subprocess.run([gmx, '--version'], capture_output=True, text=True, timeout=30,
                                env=environment())
    except (OSError, subprocess.SubprocessError):
        return ''
    text = (result.stdout or '') + (result.stderr or '')
    for line in text.splitlines():
        if 'GROMACS version' in line:
            return line.split(':', 1)[-1].strip() if ':' in line else line.strip()
    return next((line.strip() for line in text.splitlines() if line.strip()), '')


def _tail(text, lines=40, limit=4000):
    kept = [line for line in (text or '').splitlines()
            if 'Authorization required' not in line and 'hwloc/' not in line]
    joined = '\n'.join(kept[-lines:])
    return joined[-limit:]


def preprocess_check(topology_text, coordinates_text, molecule_type, *, project_root=None):
    """Run `gmx grompp` on a one-molecule system with the published Martini 3 force field.

    The result is the record the Database shows: `passed`, `failed` (with the last GROMACS lines) or `unavailable`
    when no GROMACS executable is declared. A failure here never means the files do not parse; the caller has already
    checked that. The `-maxwarn` budget adds one warning per `[ nonbond_params ]` override row in the molecule.
    """
    root = Path(project_root) if project_root is not None else paths.current().project_root
    checked_at = files.now_iso()
    report = {'checked_at': checked_at,
              'force_field': {'name': FORCE_FIELD_INCLUDE, 'version': martini3.VERSION}}
    gmx = tools.tool_path('gmx')
    if not gmx:
        return {**report, 'status': 'unavailable',
                'detail': 'gmx is not declared or runnable, so no preprocessing check was run'}
    report['gromacs'] = {'path': gmx, 'version': _gmx_version(gmx)}
    try:
        boxed = _boxed_gro(coordinates_text)
    except ValueError as exc:
        return {**report, 'status': 'failed', 'detail': str(exc)}
    try:
        mdp = root / CHECK_MDP
        if not mdp.is_file():
            raise FileNotFoundError(f'the reviewed CG minimisation MDP is missing: {mdp}')
        with tempfile.TemporaryDirectory(prefix='cg-import-check-') as temporary:
            folder = Path(temporary)
            (folder / TOPOLOGY).write_text(topology_text)
            (folder / COORDINATES).write_text(boxed)
            include = martini3.include(FORCE_FIELD_INCLUDE, folder, project_root=root)
            (folder / 'system.top').write_text(
                f'#include "{include}"\n#include "{TOPOLOGY}"\n\n[ system ]\nImported CG model check\n\n'
                f'[ molecules ]\n{molecule_type} 1\n')
            budget = 1 + itp.override_rows(topology_text)
            result = subprocess.run(
                [gmx, 'grompp', '-f', str(mdp), '-c', COORDINATES, '-p', 'system.top', '-o', 'check.tpr',
                 '-maxwarn', str(budget)],
                cwd=folder, capture_output=True, text=True, timeout=120, env=environment())
            status = 'passed' if result.returncode == 0 else 'failed'
            return {**report, 'status': status, 'detail': _tail((result.stdout or '') + (result.stderr or ''))}
    except (OSError, subprocess.SubprocessError) as exc:
        return {**report, 'status': 'failed', 'detail': str(exc)}


def _records():
    root = storage_root()
    if root.is_symlink() or not root.is_dir():
        return []
    found = []
    for path in sorted(root.iterdir()):
        if path.is_symlink() or not path.is_dir() or not ID.fullmatch(path.name):
            continue
        try:
            record = json.loads((path / RECORD).read_text())
        except (OSError, ValueError):
            continue
        if isinstance(record, dict) and record.get('id') == path.name:
            found.append(record)
    return found


def records(molecule_id=None, family=None):
    """Every import, optionally for one molecule and parametrization family, in a stable order."""
    items = _records()
    if molecule_id is not None:
        items = [item for item in items if item.get('molecule_id') == molecule_id]
    if family is not None:
        items = [item for item in items if item.get('family') == family]
    return sorted(items, key=lambda item: (str(item.get('molecule_id') or '').casefold(),
                                           str(item.get('family') or '').casefold(),
                                           str(item.get('name') or '').casefold(), item['id']))


def get(identifier):
    _validate_id(identifier)
    try:
        record = json.loads(_record_path(identifier).read_text())
    except FileNotFoundError as exc:
        raise KeyError(f'No imported CG model {identifier}') from exc
    if not isinstance(record, dict) or record.get('id') != identifier:
        raise ValueError(f'Imported CG model {identifier} has an unreadable record')
    return record


def folder(identifier):
    """The record's directory, refused when it is a link."""
    target = _folder(identifier)
    if target.is_symlink():
        raise ValueError(f'Imported CG model {identifier} is a symlink, not a store folder')
    return target


def verify(record):
    """The record's files still hold the bytes it recorded; raises ValueError naming the changed file."""
    identifier = record.get('id')
    target = folder(identifier) if isinstance(identifier, str) else None
    if target is None:
        raise ValueError('An imported CG model record has no id')
    for key, name in (('topology', TOPOLOGY), ('coordinates', COORDINATES)):
        expected = ((record.get('files') or {}).get(key) or {}).get('sha256')
        path = target / name
        if not path.is_file() or path.is_symlink():
            raise ValueError(f'Imported CG model {identifier} is missing {name}')
        if expected and _sha256(path.read_bytes()) != expected:
            raise ValueError(f'Imported CG model {identifier}: {name} changed since it was imported')
    return record


def model(identifier):
    """The model's topology, beads, coordinates and charge, read through the catalogue's own CG reader."""
    record = verify(get(identifier))
    return aa_molecules.cg_model(folder(record['id']))


def size_class(bead_type):
    """The Martini size class a bead type's first letter states: S small, T tiny, everything else regular."""
    first = str(bead_type or '')[:1].upper()
    return 'S' if first == 'S' else 'T' if first == 'T' else 'R'


def solute_beads(record):
    """The model's beads with the fields the osmotic box and transfer class read.

    Size comes from the Martini type's first letter. A mass-zero row is a virtual site and leaves no volume to
    displace, the same exclusion the mapping path applies to its virtual-site beads.
    """
    data = aa_molecules.cg_model(folder(record['id']))
    rows = list(itp.rows(data['topology'], 'atoms'))
    beads = []
    for bead, (_number, fields) in zip(data['beads'], rows):
        mass = None
        if len(fields) > 7:
            try:
                mass = float(fields[7])
            except ValueError:
                mass = None
        beads.append({**bead, 'size': size_class(bead.get('type')),
                      'virtual_site': mass is not None and mass == 0.0})
    return beads


def create(*, molecule_id, name, source=None, topology_name, topology_text, coordinates_name,
           coordinates_text, molecule_root=None, project_root=None, family=None):
    """Validate and store one import. Raises ValueError (or DuplicateName) without writing on refusal.

    The structural checks run in a hidden temporary directory; the record folder is only renamed into the store
    after every check and the preprocessing result exist. The record is immutable once stored: a later import is
    another model.
    """
    project_root = Path(project_root) if project_root is not None else paths.current().project_root
    molecule_root = Path(molecule_root) if molecule_root is not None else project_root / 'molecules'
    molecule_id = aa_molecules.validate_id(molecule_id)
    name = _text(name, 'name', MAX_NAME)
    source = '' if source is None else source
    if not isinstance(source, str):
        raise ValueError('source must be a string')
    source = source.strip()
    if len(source) > MAX_SOURCE:
        raise ValueError(f'source must be at most {MAX_SOURCE} characters')
    try:
        _folder, family = aa_molecules.resolve(molecule_root, molecule_id, family)
    except ValueError as exc:
        raise ValueError(f'{molecule_id} is not a molecule in the catalogue: {exc}') from exc
    topology_name = _submitted_name(topology_name, 'topology', ('.itp', '.top'))
    coordinates_name = _submitted_name(coordinates_name, 'coordinates', '.gro')
    topology_bytes = _submitted_text(topology_text, topology_name, 'topology')
    coordinates_bytes = _submitted_text(coordinates_text, coordinates_name, 'coordinates')
    for other in records(molecule_id, family):
        if str(other.get('name') or '').casefold() == name.casefold():
            raise DuplicateName(f'{molecule_id} already has an imported CG model named {other.get("name")}')
    stored_topology, removed_includes, removed_sections = _normalize_topology(topology_text)
    try:
        water = (project_root / WATER_BOX).read_bytes()
    except OSError as exc:
        raise ValueError(f'the published Martini 3 water box is unavailable: {exc}') from exc
    root = storage_root()
    if root.is_symlink():
        raise ValueError('The imported CG store must not be a symlink')
    root.mkdir(parents=True, exist_ok=True)
    identifier = uuid.uuid4().hex[:16]
    while (root / identifier).exists():
        identifier = uuid.uuid4().hex[:16]
    temporary = Path(tempfile.mkdtemp(prefix='.import-', dir=root))
    try:
        staging = temporary / 'model'
        staging.mkdir()
        (staging / TOPOLOGY).write_text(stored_topology)
        (staging / COORDINATES).write_text(coordinates_text)
        (staging / WATER).write_bytes(water)
        (staging / METADATA).write_text(json.dumps(
            {'kind': 'cg', 'name': name, 'molecule_id': molecule_id, 'family': family}, indent=2, allow_nan=False) + '\n')
        try:
            model_data = aa_molecules.cg_model(staging)
        except (OSError, IndexError, TypeError, UnicodeError) as exc:
            raise ValueError(str(exc)) from exc
        (staging / TEMPLATE).write_text(json.dumps({
            'name': name, 'residue': model_data['residue'],
            'coordinates': COORDINATES, 'topology': TOPOLOGY,
            'beads': [{'name': bead['name'], 'type': bead['type'], 'position': bead['position']}
                      for bead in model_data['beads']],
            'headgroup': [0, 0, 0], 'tail_direction': [0, 0, -1],
        }, indent=2, allow_nan=False, sort_keys=True) + '\n')
        preprocess = preprocess_check(stored_topology, coordinates_text, model_data['molecule_type'],
                                      project_root=project_root)
        stored = {key: name for key, name in (('topology', TOPOLOGY), ('coordinates', COORDINATES),
                                              ('water', WATER), ('metadata', METADATA), ('template', TEMPLATE))}
        record = {
            'id': identifier, 'name': name, 'molecule_id': molecule_id, 'family': family, 'source': source,
            'imported_at': files.now_iso(),
            'sources': {
                'topology': {'name': topology_name, 'sha256': _sha256(topology_bytes)},
                'coordinates': {'name': coordinates_name, 'sha256': _sha256(coordinates_bytes)},
            },
            'files': {key: {'name': value, 'sha256': _sha256((staging / value).read_bytes())}
                      for key, value in stored.items()},
            'force_field_include_removed': bool(removed_includes),
            'removed_includes': removed_includes,
            'removed_sections': removed_sections,
            'model': {'molecule_type': model_data['molecule_type'], 'residue': model_data['residue'],
                      'beads': len(model_data['beads']), 'net_charge': model_data['charge']},
            'checks': {'file': {'status': 'passed'}, 'preprocess': preprocess},
        }
        (staging / RECORD).write_text(json.dumps(record, indent=2, allow_nan=False, sort_keys=True) + '\n')
        # Last look for a same-named model, after the slow check, before the atomic move.
        for other in records(molecule_id, family):
            if str(other.get('name') or '').casefold() == name.casefold():
                raise DuplicateName(f'{molecule_id} already has an imported CG model named {other.get("name")}')
        target = root / identifier
        if target.exists() or target.is_symlink():
            raise ValueError(f'Imported CG model id {identifier} is already in use')
        os.rename(staging, target)
        return record
    finally:
        shutil.rmtree(temporary, ignore_errors=True)


def delete(identifier):
    """Remove one imported model's folder and answer its record; a bad id or missing record raises."""
    record = get(identifier)
    target = folder(identifier)
    if target.exists():
        shutil.rmtree(target)
    return record
