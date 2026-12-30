"""Read CGenFF server outputs and convert them to GROMACS topology for AA runs.

The CGenFF family accepts two shapes of input:

* a pre-converted GROMACS ITP + GRO/PDB pair, handled by `aa_molecules.discover` itself; or
* the CGenFF server's own ``.str`` stream plus the CGenFF-output ``.mol2``.

This module owns the second shape. It parses only what is needed to select and validate the source
pair, then runs the vendored ``cgenff_charmm2gmx.py`` in a temporary directory with copies whose
residue is renamed to the requested four-character name. The molecule folder is never written.
"""
from __future__ import annotations

import hashlib
import math
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path


class CGenFFError(ValueError):
    """A raw CGenFF input cannot be read or converted."""


CONVERTER_SOURCE = 'https://github.com/Lemkul-Lab/cgenff_charmm2gmx'
CONVERTER_COMMIT = 'f71070b0ce1c256754c486e3b0b6490a5ed481f8'
CONVERTER_EXPECTED_SHA256 = '96b760436327548c7581b33956fb3e14869eefbb8c3b7c1159530abcd74d603a'
_VENDOR = Path(__file__).resolve().parents[2] / 'vendor' / 'cgenff_charmm2gmx.py'
_VERSION = re.compile(r'^\* For use with CGenFF topology and parameter files version\s+(\S+)', re.M)
_RESIDUE = re.compile(r'[A-Za-z0-9][A-Za-z0-9_-]{0,3}')


@dataclass(frozen=True)
class Stream:
    residue: str
    version: str
    atom_names: tuple[str, ...]
    atom_types: tuple[str, ...]
    atom_charges: tuple[float, ...]
    text: str
    penalties: tuple[str, ...] = ()


@dataclass(frozen=True)
class Molecule:
    title: str
    atom_names: tuple[str, ...]
    text: str


@dataclass(frozen=True)
class Pair:
    stream: str
    molecule: str
    stream_data: Stream
    molecule_data: Molecule

    def inputs(self):
        return {'source': 'cgenff', 'stream': self.stream, 'molecule': self.molecule,
                'coordinate_format': 'mol2'}


@dataclass(frozen=True)
class Converted:
    itp: str
    prm: str
    pdb: str
    residue: str
    force_field: str
    stream_version: str
    converter: dict


def converter_info():
    """The vendored converter's identity, read from the file that is actually executed."""
    if not _VENDOR.is_file() or _VENDOR.is_symlink():
        raise CGenFFError('the vendored cgenff_charmm2gmx.py is unavailable')
    digest = hashlib.sha256(_VENDOR.read_bytes()).hexdigest()
    if digest != CONVERTER_EXPECTED_SHA256:
        raise CGenFFError('the vendored cgenff_charmm2gmx.py changed from the recorded version')
    return {'name': 'cgenff_charmm2gmx', 'source': CONVERTER_SOURCE, 'commit': CONVERTER_COMMIT,
            'path': 'dashboard/vendor/cgenff_charmm2gmx.py', 'sha256': digest}


def _path(folder, relative):
    relative = str(relative)
    candidate = Path(relative)
    if not relative or candidate.is_absolute() or '..' in candidate.parts:
        raise CGenFFError(f'CGenFF source path is not a relative file name: {relative!r}')
    return Path(folder) / candidate


def _read(path, label):
    path = Path(path)
    if path.is_symlink() or not path.is_file():
        raise CGenFFError(f'{label}: missing regular file (symlinks are not allowed)')
    if path.stat().st_size > 8 * 1024 * 1024:
        raise CGenFFError(f'{label}: exceeds 8 MiB input limit')
    return path.read_bytes()


def parse_stream(text: str, source: str = 'stream') -> Stream:
    resi_lines = [line for line in text.splitlines() if line.startswith('RESI')]
    if len(resi_lines) != 1:
        raise CGenFFError(f'{source}: a CGenFF stream must describe exactly one RESI entry')
    residue = resi_lines[0].split()[1]
    version = _VERSION.search(text)
    if not version:
        raise CGenFFError(f'{source}: the stream does not state its CGenFF parameter-file version')
    names, types, charges = [], [], []
    for line in text.splitlines():
        if not line.startswith('ATOM'):
            continue
        fields = line.split('!', 1)[0].split()
        if len(fields) < 4:
            raise CGenFFError(f'{source}: malformed ATOM line: {line!r}')
        name, atom_type, charge = fields[1], fields[2], fields[3]
        try:
            value = float(charge)
        except ValueError as exc:
            raise CGenFFError(f'{source}: CGenFF atom {name} has a nonnumeric charge {charge!r}') from exc
        if not math.isfinite(value):
            raise CGenFFError(f'{source}: CGenFF atom {name} has a nonfinite charge')
        names.append(name)
        types.append(atom_type)
        charges.append(value)
    if not names:
        raise CGenFFError(f'{source}: the stream contains no ATOM rows')
    penalties = tuple(dict.fromkeys(re.findall(r'(?:param|charge) penalty=\s*[0-9.]+', resi_lines[0])))
    return Stream(residue=residue, version=version.group(1), atom_names=tuple(names),
                  atom_types=tuple(types), atom_charges=tuple(charges), text=text,
                  penalties=penalties)


def parse_mol2(text: str, source: str = 'mol2') -> Molecule:
    lines = text.splitlines()
    title = None
    names = []
    in_atoms = False
    for index, line in enumerate(lines):
        if line.strip().upper() == '@<TRIPOS>MOLECULE':
            if index + 1 >= len(lines):
                raise CGenFFError(f'{source}: @<TRIPOS>MOLECULE has no title line')
            title = lines[index + 1].strip()
        elif line.strip().upper() == '@<TRIPOS>ATOM':
            in_atoms = True
        elif line.startswith('@') and in_atoms:
            in_atoms = False
        elif in_atoms and line.strip():
            fields = line.split()
            if len(fields) < 5:
                raise CGenFFError(f'{source}: malformed mol2 atom line: {line!r}')
            try:
                xyz = [float(fields[2]), float(fields[3]), float(fields[4])]
            except ValueError as exc:
                raise CGenFFError(f'{source}: mol2 atom {fields[1]!r} has nonnumeric coordinates') from exc
            if not all(math.isfinite(value) for value in xyz):
                raise CGenFFError(f'{source}: mol2 atom {fields[1]!r} has nonfinite coordinates')
            names.append(fields[1])
    if title is None:
        raise CGenFFError(f'{source}: the mol2 has no @<TRIPOS>MOLECULE title')
    if not names:
        raise CGenFFError(f'{source}: the mol2 contains no @<TRIPOS>ATOM rows')
    return Molecule(title=title, atom_names=tuple(names), text=text)


def read_sources(folder, inputs) -> Pair:
    """Read and validate the raw pair an input record names."""
    if not isinstance(inputs, dict) or inputs.get('source') != 'cgenff':
        raise CGenFFError('not a raw CGenFF input record')
    stream_rel, molecule_rel = inputs.get('stream'), inputs.get('molecule')
    if not isinstance(stream_rel, str) or not isinstance(molecule_rel, str):
        raise CGenFFError('raw CGenFF input record is missing its stream or molecule')
    folder = Path(folder)
    stream_path, molecule_path = _path(folder, stream_rel), _path(folder, molecule_rel)
    stream_text = _read(stream_path, 'CGenFF stream').decode('utf-8')
    molecule_text = _read(molecule_path, 'CGenFF mol2').decode('utf-8')
    stream = parse_stream(stream_text, stream_rel)
    molecule = parse_mol2(molecule_text, molecule_rel)
    if stream.atom_names != molecule.atom_names:
        raise CGenFFError('the CGenFF stream and mol2 do not name the same atoms in the same order')
    return Pair(stream=stream_rel, molecule=molecule_rel, stream_data=stream, molecule_data=molecule)


def find_pair(folder, paths):
    """The one raw CGenFF pair in a folder, or None when the folder has no stream.

    The stream's atom names must equal the mol2 atom names in order: the CGenFF-output mol2 has
    been renamed to the stream's atoms, while a Gasteiger input mol2 is refused by this check.
    """
    folder = Path(folder)
    streams = [path for path in paths if path.suffix.lower() == '.str']
    if not streams:
        return None
    if len(streams) > 1:
        names = ', '.join(path.relative_to(folder).as_posix() for path in streams)
        raise CGenFFError(f'multiple CGenFF stream files found: {names}; keep one source pair per folder')
    stream_path = streams[0]
    stream_text = _read(stream_path, stream_path.name).decode('utf-8')
    stream = parse_stream(stream_text, stream_path.relative_to(folder).as_posix())
    candidates = []
    for path in paths:
        if path.suffix.lower() != '.mol2':
            continue
        text = _read(path, path.name).decode('utf-8')
        molecule = parse_mol2(text, path.relative_to(folder).as_posix())
        if molecule.atom_names == stream.atom_names:
            candidates.append((path, molecule))
    if not candidates:
        raise CGenFFError(f'CGenFF stream {stream_path.relative_to(folder).as_posix()} has no .mol2 '
                          'whose atom names match its ATOM order')
    if len(candidates) > 1:
        names = ', '.join(path.relative_to(folder).as_posix() for path, _molecule in candidates)
        raise CGenFFError(f'multiple CGenFF mol2 files match the stream atom order: {names}')
    molecule_path, molecule = candidates[0]
    return Pair(stream=stream_path.relative_to(folder).as_posix(),
                molecule=molecule_path.relative_to(folder).as_posix(),
                stream_data=stream, molecule_data=molecule)


def forcefield_for(version: str, requested: str | None = None):
    """The CGenFF-family force-field entry that matches the stream's parameter-file version."""
    from ...execution import forcefields
    key = f'cgenff-{version}'
    if requested:
        # metadata names the directory (`*.ff`), while run settings name the registry entry.
        entry = forcefields.entry(requested[:-3] if requested.endswith('.ff') else requested)
        if 'CGenFF' not in entry.families or key not in entry.parameterizations:
            raise CGenFFError(f'CGenFF parameter files version {version} cannot be converted with {entry.name}; '
                              f'choose the CGenFF entry whose parameterisation is {key}')
        _tree(entry)
        return entry
    entries = [forcefields.entry(name) for name in forcefields.names()]
    matches = [entry for entry in entries
               if 'CGenFF' in entry.families and key in entry.parameterizations]
    if len(matches) != 1:
        raise CGenFFError(f'no unique CGenFF force-field tree matches parameter files version {version}')
    _tree(matches[0])
    return matches[0]


def _tree(entry):
    tree = entry.tree()
    if not (tree / 'forcefield.itp').is_file() or not (tree / 'forcefield.doc').is_file():
        raise CGenFFError(f'force-field tree for {entry.name} is unavailable: {tree}')
    return tree


def _rename_stream(text: str, residue: str) -> str:
    lines = text.splitlines(keepends=True)
    changed = 0
    for index, line in enumerate(lines):
        if line.startswith('RESI'):
            lines[index] = re.sub(r'^(RESI\s+)\S+', lambda match: match.group(1) + residue, line, count=1)
            changed += 1
    if changed != 1:
        raise CGenFFError('the CGenFF stream must have exactly one RESI line to rename')
    return ''.join(lines)


def _rename_mol2(text: str, residue: str) -> str:
    lines = text.splitlines(keepends=True)
    for index, line in enumerate(lines):
        if line.strip().upper() == '@<TRIPOS>MOLECULE':
            if index + 1 >= len(lines):
                raise CGenFFError('the CGenFF mol2 has no molecule title line')
            ending = '\r\n' if lines[index + 1].endswith('\r\n') else ('\n' if lines[index + 1].endswith('\n') else '')
            lines[index + 1] = residue + ending
            return ''.join(lines)
    raise CGenFFError('the CGenFF mol2 has no @<TRIPOS>MOLECULE section')


def _tail(text: str, lines: int = 12) -> str:
    return ' / '.join(part.strip() for part in text.splitlines()[-lines:] if part.strip())


def convert(folder, inputs, *, residue: str, force_field: str | None = None) -> Converted:
    """Convert one raw pair with the vendored script and return self-contained GROMACS files."""
    if not isinstance(residue, str) or not _RESIDUE.fullmatch(residue):
        raise CGenFFError('a CGenFF residue must be 1-4 characters of letters, digits, "_" or "-"')
    pair = read_sources(folder, inputs)
    entry = forcefield_for(pair.stream_data.version, force_field)
    tree = _tree(entry)
    converter = converter_info()
    with tempfile.TemporaryDirectory(prefix='cgenff-') as temporary:
        work = Path(temporary)
        stream_copy = work / 'molecule.str'
        mol2_copy = work / 'molecule.mol2'
        stream_copy.write_text(_rename_stream(pair.stream_data.text, residue), encoding='utf-8')
        mol2_copy.write_text(_rename_mol2(pair.molecule_data.text, residue), encoding='utf-8')
        command = [sys.executable, str(_VENDOR), residue, str(mol2_copy), str(stream_copy), str(tree)]
        try:
            result = subprocess.run(command, cwd=work, capture_output=True, text=True, timeout=180)
        except (OSError, subprocess.SubprocessError) as exc:
            raise CGenFFError(f'cgenff_charmm2gmx.py could not run: {exc}') from exc
        output = (result.stdout or '') + (result.stderr or '')
        if result.returncode != 0:
            raise CGenFFError('cgenff_charmm2gmx.py refused the CGenFF input: ' + (_tail(output) or f'exit {result.returncode}'))
        if 'CGenFF versions are not equivalent' in output:
            raise CGenFFError(f'CGenFF stream version {pair.stream_data.version} does not match '
                              f'{entry.name}; choose the matching CGenFF force-field tree')
        stem = residue.lower()
        itp_path, prm_path, pdb_path = work / f'{stem}.itp', work / f'{stem}.prm', work / f'{stem}_ini.pdb'
        for path in (itp_path, prm_path, pdb_path):
            if not path.is_file():
                raise CGenFFError(f'cgenff_charmm2gmx.py did not write {path.name}')
        itp = itp_path.read_text(encoding='utf-8')
        prm = prm_path.read_text(encoding='utf-8')
        pdb = pdb_path.read_text(encoding='utf-8')
    # Inline the analogy parameters before the moleculetype; the run topology includes this one file.
    return Converted(itp=prm + ('\n' if prm and not prm.endswith('\n') else '') + itp,
                     prm=prm, pdb=pdb, residue=residue, force_field=entry.name,
                     stream_version=pair.stream_data.version, converter=converter)


def default_residue(metadata: dict) -> str:
    """The residue/moleculetype to convert to: metadata's, or the CGenFF family's canonical LIG1."""
    value = metadata.get('molecule_type') if isinstance(metadata, dict) else None
    if value in (None, ''):
        return 'LIG1'
    if not isinstance(value, str) or not _RESIDUE.fullmatch(value):
        raise CGenFFError('CGenFF molecule_type must be 1-4 characters of letters, digits, "_" or "-"')
    return value
