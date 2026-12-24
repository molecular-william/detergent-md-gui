"""The engine's own preview for the single-molecule New run form.

The preview answers what the form would build, without queueing a run or touching a feature's own preview:

* AA: the selected molecule's atoms, recentred the way `editconf -c` centres them, in the cell the form's box shape
  and edge build. The topology's own bonds are written as CONECT and each atom carries its real element.
* CG (a saved mapping revision): the selected revision's stored mapped starting frame, verified against the sha256
  the revision recorded, in the revision's own stored cell. Each bead is written with the size class as its residue
  and its Martini family as the b-factor code, the two columns `ngl-beads.js` decodes.

Validation of the request's trust-boundary values stays here as `ValueError`; the route turns that into a 400. A
state the preview cannot draw (a missing or changed stored frame, or a CG run kind with no stored coordinates) is an
answer with `available: false` and a sentence, not an exception.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path

from ..analysis.runs import structures
from ..execution import forcefields, nonbonded, protocol
from ..execution.adapters import aa, aa_box, box_geometry, cg
from . import mappings
from .bonded import parameterization as parameterizations
from .mappings import context as mapping_context
from .molecules import aa as aa_molecules

AA_RUN_TYPE = 'aa_only'
CG_RUN_TYPE = 'cg'


def _envelope(run_type, *, available, message='', scene=None, box=None, solute=None, warnings=None, notes=None):
    """The response envelope every preview answers with, available or not."""
    return {'run_type': run_type,
            'mode': 'aa' if run_type == AA_RUN_TYPE else 'cg',
            'available': bool(available),
            'message': message,
            'scene': scene,
            'box': box,
            'solute': solute,
            'warnings': list(warnings or []),
            'notes': list(notes or [])}


def _unavailable(run_type, message, *, solute):
    return _envelope(run_type, available=False, message=message, solute=solute)


def _optional_number(raw, setting, spec):
    """A query value for a numeric setting, or `None` when the form left it blank; refuses invalid values."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, bool):
        raise ValueError(f'{setting} must be numeric')
    try:
        value = float(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'{setting} must be numeric') from exc
    _label, low, high = spec
    if not math.isfinite(value) or value < low or (high is not None and value > high):
        if high is None:
            raise ValueError(f'{setting} must be at least {low}')
        raise ValueError(f'{setting} must be between {low} and {high}')
    return value


def _centroid(coordinates):
    count = len(coordinates)
    return [sum(point[axis] for point in coordinates) / count for axis in range(3)]


def _centred(coordinates):
    centre = _centroid(coordinates)
    return [[float(point[axis]) - centre[axis] for axis in range(3)] for point in coordinates]


def _span(coordinates):
    return [round(value, 6) for value in aa_box.extent_nm(coordinates)]


def _atom_pdb(context, coordinates):
    """One ATOM record per atom (hydrogens included), real elements, and the topology's bonds as CONECT."""
    atoms = context.get('atoms') or []
    lines, elements = [], []
    for serial, (atom, position) in enumerate(zip(atoms, coordinates), 1):
        element = str(atom.get('element') or structures.atom_element(atom.get('name')) or 'C').strip()
        name = str(atom.get('name') or element)[:4]
        residue = str(atom.get('residue') or 'MOL')[:3]
        x, y, z = (round(float(value) * 10.0, 3) for value in position)
        lines.append(f'ATOM  {serial:5d} {name:<4s} {residue:>3s} A{1:4d}    '
                     f'{x:8.3f}{y:8.3f}{z:8.3f}{1.0:6.2f}{0.0:6.2f}          {element[:2]:>2s}')
        if element not in elements:
            elements.append(element)
    for bond in context.get('bonds') or []:
        first, second = int(bond['a']), int(bond['b'])
        if first != second and 1 <= first <= len(atoms) and 1 <= second <= len(atoms):
            lines.append(f'CONECT{first:5d}{second:5d}')
    lines.append('END')
    return '\n'.join(lines) + '\n', elements


def aa_preview(root, molecule_id, *, family=None, box_shape=None, box_nm=None, force_field=None,
               rlist=None, rcoulomb=None, rvdw=None):
    """The AA scene and box: all atoms recentred on the origin, in the cell the form would build."""
    aa_molecules.validate_id(molecule_id)
    root = Path(root)
    profile = protocol.profile_for_run_type(AA_RUN_TYPE)
    defaults = aa.stage_defaults(profile)['values']
    shape = aa_box.DEFAULT_SHAPE if box_shape in (None, '') else str(box_shape)
    if shape not in aa_box.SHAPES:
        raise ValueError(f'unknown box shape {shape!r}; known: {", ".join(aa_box.SHAPES)}')
    edge = _optional_number(box_nm, 'box_nm', aa.SETTING_SPECS['box_nm'])
    edge = float(defaults['box_nm']) if edge is None else edge
    entry = forcefields.entry(defaults['force_field'] if force_field in (None, '') else str(force_field))
    settings = {'force_field': entry.name}
    for setting, raw in (('rlist', rlist), ('rcoulomb', rcoulomb), ('rvdw', rvdw)):
        value = _optional_number(raw, setting, nonbonded.NUMERIC[setting])
        if value is not None:
            settings[setting] = value
    effective = aa._shared_cutoffs(settings)

    try:
        context = mapping_context.build_context(root / 'molecules', molecule_id, family)
    except OSError as exc:
        raise ValueError(str(exc)) from exc
    atoms = context.get('atoms') or []
    if not atoms:
        raise ValueError(f'{molecule_id} has no atoms to preview')
    coordinates = [[float(value) for value in atom['xyz']] for atom in atoms]
    centred = _centred(coordinates)
    pdb, elements = _atom_pdb(context, centred)

    box = box_geometry.cell(shape, [edge, edge, edge])
    origin, _centre = box_geometry.origin_and_centre(box['vectors'])
    box_record = {'shape': box['shape'],
                  'vectors_nm': box['vectors'],
                  'lengths_nm': box['lengths'],
                  'minimum_image_nm': box['minimum_image_nm'],
                  'origin_nm': [round(float(value), 6) for value in origin],
                  'edge_nm': round(float(edge), 6)}

    # The preview is not the admission gate: the queue route still runs aa_box.check_fit when it prepares the
    # system. A cut-off that cannot fit the cell, however, is visible in this box's own numbers and is what the
    # draft's warning holds Queue for; the solute's half-edge rule stays an admission check.
    warnings = []
    for setting in ('rlist', 'rcoulomb', 'rvdw'):
        cutoff = effective.get(setting)
        if cutoff is None:
            continue
        try:
            aa_box.check_cutoffs(edge, cutoff)
        except ValueError as exc:
            sentence = str(exc)
            if sentence not in warnings:
                warnings.append(sentence)

    scene = {'kind': 'atoms', 'pdb': pdb, 'atom_count': len(atoms), 'bead_count': None,
             'span_nm': _span(coordinates), 'elements': elements}
    solute = {'molecule_id': molecule_id, 'family': context.get('family') or family, 'label': molecule_id, 'revision': None,
              'starting_coordinates': None}
    return _envelope(AA_RUN_TYPE, available=True, scene=scene, box=box_record,
                     solute=solute, warnings=warnings, notes=[])


def _revision_number(raw):
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return None
    if isinstance(raw, bool) or (isinstance(raw, float) and not raw.is_integer()):
        raise ValueError('parameterization.revision must be a positive integer')
    try:
        value = int(raw)
    except (TypeError, ValueError) as exc:
        raise ValueError('parameterization.revision must be a positive integer') from exc
    if value < 1:
        raise ValueError('parameterization.revision must be a positive integer')
    return value


def _candidate(root, molecule_id, name, family=None):
    try:
        context = mapping_context.build_context(Path(root) / 'molecules', molecule_id, family)
        return mappings.get(str(name), context=context)
    except FileNotFoundError as exc:
        raise ValueError('Selected mapping is unavailable') from exc
    except (OSError, ValueError) as exc:
        raise ValueError(str(exc)) from exc


def _bead_pdb(atoms, topology, coordinates):
    """One HETATM per mapped bead: residue size class, b-factor family code, stand-in element, CONECT bonds."""
    lines = [
        'REMARK 950 MAPPED BEADS PREVIEW: RESIDUE IS THE MARTINI 3 SIZE CLASS (R, S OR T), READ FROM THE '
        "REVISION'S BEAD TYPES",
        "REMARK 950 THE B-FACTOR COLUMN IS THE MARTINI 3 POLARITY FAMILY CODE (0 UNSTATED, 1 C, 2 N, 3 P, 4 Q)",
        'REMARK 950 ELEMENTS ARE THE C STAND-IN; BONDS AND CONSTRAINTS ARE THE REVISION TOPOLOGY\'S OWN CONECT '
        'RECORDS',
    ]
    elements = []
    for serial, (atom, bead_type, position) in enumerate(zip(atoms, topology['types'], coordinates), 1):
        size = structures.size_class(bead_type)
        family = structures.bead_family(bead_type)
        code = structures.BEAD_FAMILIES.index(family)
        name = str(atom['name'] or f'B{serial:02d}')[:4]
        x, y, z = (round(float(value) * 10.0, 3) for value in position)
        lines.append(f'HETATM{serial:5d} {name:<4s} {size:>3s} A{1:4d}    '
                     f'{x:8.3f}{y:8.3f}{z:8.3f}{1.0:6.2f}{float(code):6.2f}          '
                     f'{structures.BEAD_ELEMENT:>2s}')
        if structures.BEAD_ELEMENT not in elements:
            elements.append(structures.BEAD_ELEMENT)
    for first, second in (*topology['bonds'], *topology['constraints']):
        lines.append(f'CONECT{int(first):5d}{int(second):5d}')
    lines.append('END')
    return '\n'.join(lines) + '\n', elements


def cg_preview(root, molecule_id, parameterization=None, *, mapping_candidate=None, family=None):
    """The CG scene for the selected parameterization: only a saved revision's stored frame can be previewed."""
    aa_molecules.validate_id(molecule_id)
    root = Path(root)
    parameterization = dict(parameterization or {})
    kind = parameterization.get('kind') or 'revision'
    if kind not in ('revision', 'reference', 'composition', 'imported'):
        raise ValueError('CG parameterization.kind must be revision, reference, composition or imported')
    try:
        _folder, resolved_family = aa_molecules.resolve(root / 'molecules', molecule_id, family)
    except ValueError:
        resolved_family = family
    solute = {'molecule_id': molecule_id, 'family': resolved_family, 'label': molecule_id, 'revision': None,
              'starting_coordinates': None}
    if kind != 'revision':
        article = 'an' if kind == 'imported' else 'a'
        return _unavailable(CG_RUN_TYPE,
                            f'The stored-coordinate preview is only for a saved parameterization revision; '
                            f'{article} {kind} run has no stored mapped coordinates to show.', solute=solute)
    starting = parameterization.get('starting_coordinates')
    if starting in (None, ''):
        starting = 'stored'
    if starting not in cg.STARTING_COORDINATES:
        raise ValueError('starting_coordinates must be stored or remap')
    if mapping_candidate is None:
        name = parameterization.get('mapping_candidate') or parameterization.get('mapping')
        if not name:
            return _unavailable(CG_RUN_TYPE,
                                'Select a saved parameterization revision to preview its stored coordinates.',
                                solute=solute)
        mapping_candidate = _candidate(root, molecule_id, name, family)
    if not isinstance(mapping_candidate, dict):
        raise ValueError('mapping_candidate must be a saved mapping object')
    label_name = parameterizations.display_name(mapping_candidate)
    revision_number = _revision_number(parameterization.get('revision'))
    try:
        chosen = cg.chosen_revision(mapping_candidate, revision_number)
    except KeyError as exc:
        raise ValueError(str(exc.args[0]) if exc.args else
                         f'Unknown parameterization revision: {revision_number}') from exc
    if chosen is None:
        return _unavailable(CG_RUN_TYPE,
                            'This mapping carries no saved parameterization revision; the stored-coordinate '
                            'preview needs one.', solute=solute)
    solute = {'molecule_id': molecule_id, 'family': resolved_family,
              'label': f"{label_name} · revision {chosen['revision']}",
              'revision': chosen['revision'], 'starting_coordinates': starting}

    stored = cg.stored_coordinates(mapping_candidate, chosen)
    if stored is None:
        message = ('This revision records no stored starting frame, so there is no stored-coordinate preview; '
                   'the run re-maps the AA reference.' if starting == 'remap' else
                   'This revision records no stored starting frame; a stored-coordinate run would be refused and '
                   'must re-map the AA reference.')
        return _unavailable(CG_RUN_TYPE, message, solute=solute)
    entry = next((item for item in stored.get('files') or []
                  if isinstance(item, dict) and item.get('name') == 'mapped.gro'), None)
    if entry is None:
        return _unavailable(CG_RUN_TYPE,
                            "The revision's stored coordinates do not include mapped.gro, so there is no stored "
                            'frame to preview.', solute=solute)
    directory = Path(stored['directory'])
    path = directory / 'mapped.gro'
    if not path.is_file() or path.is_symlink():
        return _unavailable(CG_RUN_TYPE,
                            "The revision's stored mapped.gro is missing from its coordinates directory.",
                            solute=solute)
    try:
        data = path.read_bytes()
    except OSError as exc:
        return _unavailable(CG_RUN_TYPE, f"The revision's stored mapped.gro could not be read: {exc}",
                            solute=solute)
    recorded = entry.get('sha256')
    if not isinstance(recorded, str) or hashlib.sha256(data).hexdigest() != recorded:
        return _unavailable(CG_RUN_TYPE,
                            "The revision's stored mapped.gro does not match the sha256 recorded with the "
                            'revision; the frame changed or was not hashed when the revision was stored.',
                            solute=solute)
    try:
        text = data.decode('utf-8')
        atoms = structures.read_gro_text(text, source='mapped.gro', check_numbering=True, finite_box=True)
        vectors = box_geometry.gro_box_vectors(text.splitlines()[-1])
    except (UnicodeDecodeError, ValueError) as exc:
        return _unavailable(CG_RUN_TYPE, f"The revision's stored mapped.gro could not be read: {exc}",
                            solute=solute)
    topology_text = chosen.get('topology')
    if not isinstance(topology_text, str):
        return _unavailable(CG_RUN_TYPE,
                            "The revision's topology cannot be read, so its beads cannot be drawn.",
                            solute=solute)
    try:
        topology = structures.read_moleculetype_text(topology_text, source='revision topology')
    except ValueError as exc:
        return _unavailable(CG_RUN_TYPE, f"The revision's topology could not be read: {exc}", solute=solute)
    if len(atoms) != len(topology['atoms']):
        return _unavailable(CG_RUN_TYPE,
                            f"The revision's stored mapped.gro holds {len(atoms)} atoms but its topology declares "
                            f"{len(topology['atoms'])} beads.", solute=solute)
    if [str(atom['name']) for atom in atoms] != list(topology['atoms']):
        return _unavailable(CG_RUN_TYPE,
                            "The revision's stored mapped.gro bead names do not match its topology.",
                            solute=solute)

    coordinates = [[float(value) for value in atom['position']] for atom in atoms]
    centred = _centred(coordinates)
    pdb, elements = _bead_pdb(atoms, topology, centred)
    shape = box_geometry.classify(vectors)
    minimum = box_geometry.minimum_image_distance(vectors)
    origin, _centre = box_geometry.origin_and_centre(vectors)
    box_record = {'shape': shape,
                  'vectors_nm': [[round(float(value), 6) for value in vector] for vector in vectors],
                  'lengths_nm': [round(math.sqrt(sum(float(value) * float(value) for value in vector)), 6)
                                 for vector in vectors],
                  'minimum_image_nm': round(float(minimum), 6),
                  'origin_nm': [round(float(value), 6) for value in origin],
                  'edge_nm': round(float(minimum), 6)}
    scene = {'kind': 'beads', 'pdb': pdb, 'atom_count': None, 'bead_count': len(atoms),
             'span_nm': _span(coordinates), 'elements': elements}
    notes = (['This run re-maps the AA reference; the preview shows the stored starting frame recorded with the '
              'revision.'] if starting == 'remap' else [])
    return _envelope(CG_RUN_TYPE, available=True, scene=scene, box=box_record, solute=solute,
                     warnings=[], notes=notes)
