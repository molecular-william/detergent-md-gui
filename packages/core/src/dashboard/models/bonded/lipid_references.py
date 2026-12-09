"""Read-only view of the published Martini 3 lipid topologies.

The tracked set at `references/M3-Lipid-Parameters/ITPs` is the oracle: every moleculetype in it is a published
lipid model, and this module transcribes one as the read-only model the Bond interactions pane shows. Nothing here
is fitted, and nothing here invents geometry: the published ITP lists beads and bonded terms but no bead coordinates,
so `structure_note` says so and the model carries no positions.

The [ atoms ] section is rewritten to the run convention `B01..` (one residue, indexed bead names) so the existing
topology parser in the browser maps term indices to the same bead names a fitted revision uses. The published bead
type stays in column 2; every other column is the file's. The published lipid ITPs write their bonded terms as named
macros (`b_...`, `a_...`, `d_...`) defined in the set's ffbonded file; each such row is expanded to the numeric
function and parameters the macro names, so the pane shows a normal GROMACS row. A macro that cannot be resolved is
left as published and named in the limitations rather than guessed at.

Preprocessor conditionals are read with no defines, so an `#ifdef FLEXIBLE` branch is the guarded one and an
`#ifndef FLEXIBLE` branch is live -- the published default topology.
"""
import hashlib
from functools import lru_cache
from pathlib import Path

from . import FUNCTIONS

try:
    from ... import paths as _paths
    ROOT = _paths.PROJECT_ROOT
except ImportError:
    ROOT = Path(__file__).resolve().parents[6]

PAPER_DOI = '10.1021/acscentsci.5c00755'

#: The set's shared force-field files are not lipid models. The catalogue is moleculetype entries only.
_EXCLUDED = {
    'martini_v3.0.0.itp',
    'martini_v3.0.0_ffbonded_v2.itp',
    'martini_v3.0.0_solvents_v1.itp',
    'martini_v3.0.0_ions_v1.itp',
}

#: The published shared bonded table whose `#define` rows name the lipid term macros.
FFBONDED_NAME = 'martini_v3.0.0_ffbonded_v2.itp'

#: The sections a published lipid entry writes; fixed order, so a model's text is deterministic.
_SECTIONS = ('bonds', 'constraints', 'angles', 'dihedrals', 'virtual_sitesn', 'virtual_sites3', 'exclusions')

#: Where a named macro sits in its section's row, and the prefix that marks it as one.
_MACRO_INDEX = {'bonds': 2, 'angles': 3, 'dihedrals': 4}
_MACRO_KIND = {'b': 'bonds', 'a': 'angles', 'd': 'dihedrals'}

STRUCTURE_NOTE = ('The published Martini 3 lipid ITP lists beads and bonded terms but no bead coordinates. '
                  'This model is a read-only transcription; no positions have been added or guessed.')


def references_dir(root=None):
    """The tracked published lipid ITP directory."""
    return Path(root or ROOT) / 'references' / 'M3-Lipid-Parameters' / 'ITPs'


def _source_files(root=None):
    directory = references_dir(root)
    if not directory.is_dir():
        return []
    return sorted(path for path in directory.glob('*.itp') if path.name not in _EXCLUDED)


def _relative(path, root):
    try:
        return Path(path).relative_to(Path(root or ROOT)).as_posix()
    except ValueError:
        return Path(path).name


def _live(stack):
    return all(frame[0] for frame in stack)


@lru_cache(maxsize=32)
def _file_entries(path_text):
    """Every moleculetype in one published file, as records with their live-branch section rows."""
    table = {}
    current = None
    section = None
    stack = []
    for line_number, raw in enumerate(Path(path_text).read_text().splitlines(), 1):
        line = raw.split(';', 1)[0].strip()
        if not line:
            continue
        if line.startswith('#'):
            directive, _, argument = line.partition(' ')
            argument = argument.strip()
            if directive in ('#ifdef', '#ifndef'):
                defined = False        # no defines: the published default (non-FLEXIBLE) topology
                condition = defined if directive == '#ifdef' else not defined
                stack.append([condition, condition])
            elif directive == '#else':
                if stack:
                    stack[-1][0] = not stack[-1][1]
            elif directive == '#endif':
                if stack:
                    stack.pop()
            continue
        if not _live(stack):
            continue
        if line.startswith('['):
            section = line.strip('[] ').strip().lower().replace(' ', '_')
            continue
        if section == 'moleculetype':
            fields = line.split()
            current = {'name': fields[0], 'nrexcl': int(fields[1]) if len(fields) > 1 else 1,
                       'line': line_number, 'sections': {}}
            table[fields[0]] = current
            continue
        if current is None:
            continue
        current['sections'].setdefault(section, []).append(line.split())
    return table


def _entries(root=None):
    """Every published lipid entry keyed by moleculetype name, with the file it came from."""
    found = {}
    for path in _source_files(root):
        for name, record in _file_entries(str(path)).items():
            found[name] = (path, record)
    return found


def catalogue(root=None):
    """Every published lipid entry, grouped by its ITP file stem, as the Bond interactions catalogue sees it."""
    rows = []
    for path in _source_files(root):
        for name in _file_entries(str(path)):
            rows.append({'id': name, 'name': name, 'file': f'reference:{name}', 'entry': name,
                         'kind': 'lipid', 'category': path.stem})
    rows.sort(key=lambda row: (row['category'], row['id']))
    return rows


def _connection(row):
    try:
        return [f'B{int(row[0]):02d}', f'B{int(row[1]):02d}']
    except (IndexError, ValueError):
        return None


@lru_cache(maxsize=8)
def _ffbonded_definitions(path_text):
    """The published `#define` rows as `{macro: (function, parameters)}`, checked against `FUNCTIONS`.

    The table is the set's shared library of named generalised parameters, not a molecule's own terms: the macro is
    the published name for the numeric row. A definition with an unknown function or a wrong parameter count is
    dropped, so a caller leaves that row as published instead of writing half a definition.
    """
    definitions = {}
    for raw in Path(path_text).read_text(errors='replace').splitlines():
        line = raw.split(';', 1)[0].strip()
        if not line.startswith('#define '):
            continue
        fields = line.split()
        if len(fields) < 4:
            continue
        macro = fields[1]
        kind = _MACRO_KIND.get(macro[0])
        if kind is None:
            continue
        try:
            function = int(fields[2])
            expected = FUNCTIONS[kind][function]
            parameters = [float(value) for value in fields[3:3 + expected]]
        except (KeyError, ValueError):
            continue
        if len(parameters) != expected:
            continue
        definitions[macro] = (function, parameters)
    return definitions


def _macro_definitions(root=None):
    path = references_dir(root) / FFBONDED_NAME
    if not path.is_file():
        return {}
    return _ffbonded_definitions(str(path))


def _provenance(reference):
    """The reference's own line, with the shared table named when it resolved a macro."""
    fields = [f'path={reference["path"]}', f'sha256={reference["sha256"]}',
              f'line={reference["line"]}', f'paper_doi={reference["paper_doi"]}']
    shared = reference.get('ffbonded')
    if shared:
        fields += [f'ffbonded_path={shared["path"]}', f'ffbonded_sha256={shared["sha256"]}']
    return '; provenance: ' + ' '.join(fields)


def _term_line(section, fields, definitions, unresolved):
    """One published term row, with a named macro expanded to its numeric function and parameters.

    A name that is not in the published table, or a named row carrying fields after the macro, is left exactly as
    published and recorded in `unresolved`; no number is invented for it.
    """
    position = _MACRO_INDEX.get(section)
    if position is None or len(fields) <= position:
        return ' '.join(fields)
    name = fields[position]
    if name[0] not in _MACRO_KIND:
        return ' '.join(fields)
    resolved = definitions.get(name)
    if resolved is None or len(fields) != position + 1:
        unresolved.add(name)
        return ' '.join(fields)
    function, parameters = resolved
    return ' '.join([*fields[:position], str(function), *(str(float(value)) for value in parameters)])


def run_topology(record, source_name, reference, definitions=None, unresolved=None):
    """The published entry's own beads and terms in the run's atom-name convention.

    This is a transcription: the atom type, residue, charge and optional mass columns are the file's, only the atom
    name column becomes `B01..`. A bonded row's named macro is replaced by the numeric function and parameters the
    published ffbonded table defines for it; a macro it cannot resolve stays as published.
    """
    definitions = definitions or {}
    unresolved = unresolved if unresolved is not None else set()
    name = record['name']
    header = [
        f'; Published Martini 3 lipid topology: {name} from {source_name}.',
        '; A read-only transcription of the published ITP; no bead coordinates are carried.',
        '; Atom names are B01.. (run convention); bead types are the published ones.',
        "; Named b_/a_/d_ macros are expanded from the set's published ffbonded table; they are not refitted.",
        _provenance(reference),
    ]
    lines = [*header, '', '[ moleculetype ]', f'{name} {record["nrexcl"]}', '', '[ atoms ]']
    atoms = record['sections'].get('atoms') or []
    for fields in atoms:
        if len(fields) < 5:
            continue
        rewritten = list(fields)
        rewritten[4] = f'B{int(fields[0]):02d}'
        lines.append(' '.join(rewritten))
    for section in _SECTIONS:
        rows = record['sections'].get(section) or []
        if not rows:
            continue
        lines += ['', f'[ {section} ]', *(_term_line(section, fields, definitions, unresolved)
                                          for fields in rows)]
    return '\n'.join(lines) + '\n'


def _model(molecule_id, root):
    found = _entries(root).get(molecule_id)
    if found is None:
        return None
    path, record = found
    digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
    reference = {'path': _relative(path, root), 'sha256': digest, 'line': record['line'],
                 'paper_doi': PAPER_DOI}
    shared_path = references_dir(root) / FFBONDED_NAME
    if shared_path.is_file():
        reference['ffbonded'] = {'path': _relative(shared_path, root),
                                 'sha256': hashlib.sha256(shared_path.read_bytes()).hexdigest()}
    definitions = _macro_definitions(root)
    unresolved = set()
    beads = [{'name': f'B{int(fields[0]):02d}', 'type': fields[1]}
             for fields in record['sections'].get('atoms') or [] if len(fields) >= 5]
    connections = []
    for section in ('bonds', 'constraints'):
        for fields in record['sections'].get(section) or []:
            pair = _connection(fields)
            if pair is not None:
                connections.append(pair)
    topology = run_topology(record, Path(path).name, reference, definitions, unresolved)
    limitations = [
        'The published ITP carries no bead coordinates, so this model cannot place its beads or measure geometry.',
        "Named b_/a_/d_ term types were resolved from the set's published "
        f'{FFBONDED_NAME} table; the numbers are the published values, not refitted here.',
        'Conditional blocks are read with no preprocessor defines, the default non-FLEXIBLE topology.',
    ]
    if unresolved:
        limitations.append('A named term macro could not be resolved in the published ffbonded table and is left '
                           'as published: ' + ', '.join(sorted(unresolved)) + '.')
    return {'file': f'reference:{molecule_id}', 'name': f'Martini 3 lipid reference · {record["name"]}',
            'molecule_id': molecule_id, 'read_only': True, 'reference_entry': record['name'],
            'kind': 'lipid', 'beads': beads, 'connections': connections,
            'topology': topology, 'reference': reference, 'limitations': limitations,
            'structure_note': STRUCTURE_NOTE, 'status': 'published-reference'}


def model(molecule_id, root=None):
    """The read-only published model for a lipid entry, or `None` when the id is not one.

    The id must be the published moleculetype name, because that is the set's own identity for the model; an
    unknown id is not a lipid and the caller keeps its existing behaviour.
    """
    if not isinstance(molecule_id, str) or not molecule_id:
        return None
    return _model(molecule_id, root)
