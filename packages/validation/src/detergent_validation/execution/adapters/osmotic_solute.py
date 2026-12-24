"""Solute model resolution for the osmotic series: prepared files, imports, mappings, published M3 references.

Split out of `osmotic.py`; `osmotic` re-exports every name here so existing callers and the stage script keep
importing them from there.
"""
from __future__ import annotations

import hashlib
import re
import shutil
from pathlib import Path

from dashboard import paths
from dashboard.models import cg_imports

#: The files one molecule's solver needs, in each condition's own `solute/`. Named rather than discovered, so a
#: missing one is a blocker with its name in it instead of a failure halfway through a build. The Martini solvent
#: definitions the runner's topology includes are *not* here: they come from the published set (`dashboard.martini3`),
#: which every run reads where it lies.
SOLUTE_FILES = ('solute.gro', 'solute.itp', 'water.gro')

SOLUTE_MODEL_KINDS = ('prepared', 'imported', 'parameterized_mapping', 'm3_reference')


def solute_bead_radii(mapping_snapshot):
    """The radii a mapping's beads imply, from the type letters the sugar recogniser already uses.

    Imported rather than restated: `RADII_NM` is this repository's own table, and a second copy would be a second
    answer to the same question.
    """
    from dashboard.models.sugars import recognition
    beads = []
    for bead in (mapping_snapshot or {}).get('beads') or []:
        if not isinstance(bead, dict) or bead.get('virtual_site') or not bead.get('atoms'):
            continue                      # a massless TC4 site has no volume to leave room for
        letter = str(bead.get('type') or bead.get('size') or '')[:1].upper()
        if letter in recognition.RADII_NM:
            beads.append(recognition.RADII_NM[letter])
    return beads


#: The published water tile; the same file the sugar CG run uses, named once in `dashboard.models.cg_imports`.
#: One bead per water molecule, so the water molecule count and the water bead count are the same number.
WATER_TILE = cg_imports.WATER_BOX
PARAMETERIZED_HEADER = '; Parameterized CG mapping:'
M3_HEADER = re.compile(r'^; Published Martini 3 sugar topology: (\S+) from (\S+?)\.?$')
PROVENANCE_HEADER = re.compile(r'^; provenance: (.*)$')
FF_HEADER = '; This file was generated using the following command:'


def _atoms_section(topology_text):
    """The `[ atoms ]` rows of a topology as field lists, comments and blanks removed."""
    rows = []
    inside = False
    for raw in str(topology_text or '').splitlines():
        line = raw.split(';', 1)[0].strip()
        if not line:
            continue
        if line.startswith('['):
            inside = line.strip('[] ').lower() == 'atoms'
            continue
        if inside:
            rows.append(line.split())
    return rows


def solute_atom_count(topology_text):
    """How many atoms one solute molecule has, virtual sites included."""
    return len(_atoms_section(topology_text))


def solute_bead_radii_from_topology(topology_text):
    """The volume radii of the physical beads a topology declares.

    Truth comes from the atoms the run will actually simulate, not from a mapping that may only have sized an
    earlier box. A virtual site has zero mass and occupies no volume, so it is skipped exactly as the mapping
    helper skips a virtual-site bead.
    """
    from dashboard.models.sugars import recognition
    radii = []
    for fields in _atoms_section(topology_text):
        if len(fields) < 2:
            continue
        letter = str(fields[1] or '')[:1].upper()
        mass = 0.0
        if len(fields) >= 8:
            try:
                mass = float(fields[7])
            except ValueError:
                mass = 0.0
        if mass <= 0.0 or letter not in recognition.RADII_NM:
            continue
        radii.append(recognition.RADII_NM[letter])
    return radii


def _provenance_fields(line):
    """`path=... sha256=... commit=...` from the provenance header, as a dict."""
    fields = {}
    for token in line.split():
        if '=' in token:
            key, value = token.split('=', 1)
            fields[key] = value
    return fields


def read_solute_model(solute_root, molecule_id=None, *, reference_root=None):
    """What the prepared `solute.itp` actually is, from its own recorded provenance header.

    Only a recorded header counts: a bead layout that looks like the published sugar entry is not evidence that the
    topology was transcribed from it. M3 reference provenance is verified against the molecule's own published
    entry and the vendored reference digest; when it does not match, the file is reported as prepared with the
    mismatch named, never as the reference.
    """
    from dashboard.models.sugars import reference
    root = Path(solute_root)
    itp = root / 'solute.itp'
    if not itp.is_file():
        return {'kind': 'prepared', 'label': 'Prepared solute files', 'solute_root': str(root),
                'source': None, 'warning': f'{itp} is missing'}
    lines = itp.read_text(errors='replace').splitlines()
    head = lines[:20]
    text = '\n'.join(head)
    if PARAMETERIZED_HEADER in text:
        line = next(item for item in head if item.startswith(PARAMETERIZED_HEADER))
        name = line[len(PARAMETERIZED_HEADER):].strip()
        return {'kind': 'parameterized_mapping', 'label': name, 'solute_root': str(root), 'source': str(itp)}
    match = M3_HEADER.match(head[0].strip()) if head else None
    if match:
        entry, source_name = match.group(1), match.group(2)
        fields = {}
        for item in head:
            found = PROVENANCE_HEADER.match(item.strip())
            if found:
                fields = _provenance_fields(found.group(1))
                break
        expected = reference.PUBLISHED_FOR.get(str(molecule_id or ''))
        actual_sha = fields.get('sha256')
        try:
            vendored_sha = reference.sha256(reference_root)
        except OSError:
            vendored_sha = None
        verified = (expected is not None and entry == expected
                    and source_name == reference.REFERENCE_NAME
                    and bool(actual_sha) and actual_sha == vendored_sha)
        label = f'M3 reference — {entry}'
        warning = None
        if not verified:
            if expected is None:
                warning = f'{molecule_id} has no published Martini 3 sugar entry; the header names {entry}'
            elif entry != expected:
                warning = f'the header names {entry}, but {molecule_id} is published for {expected}'
            elif actual_sha != vendored_sha:
                warning = 'the provenance digest does not match the vendored sugar reference'
            else:
                warning = 'the provenance does not match the vendored sugar reference'
        return {'kind': 'm3_reference' if verified else 'prepared', 'label': label,
                'entry': entry, 'source': fields.get('path') or source_name, 'sha256': actual_sha,
                'verified': verified, 'solute_root': str(root), 'warning': warning}
    if head and head[0].startswith(FF_HEADER):
        return {'kind': 'prepared', 'label': 'Prepared solute files — Fast-Forward fit', 'solute_root': str(root),
                'source': 'Fast-Forward (ff_inter)'}
    return {'kind': 'prepared', 'label': 'Prepared solute files', 'solute_root': str(root),
            'source': 'prepared files'}


def reference_model(molecule_id, *, molecule_root=None, project_root=None, family=None):
    """The molecule's published Martini 3 reference, with the mapped-AA frame its solute.gro carries.

    This is the same gate the read-only reference route and the sugar CG run use: only a molecule the entry is
    published *for* may take its topology, and the candidate's bead layout must conform to that entry. The topology
    is the published entry's own terms, so its ring constraints are the 15%-scaled published values rather than
    the automatic mapping's geometry-derived lengths.
    """
    from dashboard.models.mappings.context import as_structure, build_context
    from dashboard.models.sugars import coords, reference

    molecule_id = str(molecule_id or '')
    if reference.PUBLISHED_FOR.get(molecule_id) is None:
        raise ValueError(
            f'{molecule_id} has no published Martini 3 sugar entry; a matching bead layout is not the same as being '
            'the molecule the entry describes')
    root = Path(project_root) if project_root is not None else Path(paths.current().project_root)
    molecules = Path(molecule_root) if molecule_root is not None else root / 'molecules'
    from dashboard.models.molecules import aa as aa_molecules
    try:
        folder, resolved_family = aa_molecules.resolve(molecules, molecule_id, family)
    except ValueError as exc:
        raise ValueError(f'molecule directory {molecules / (family or "") / molecule_id} is missing: the published '
                         f'reference still needs the molecule\'s mapped AA geometry for a starting frame ({exc})') from exc
    try:
        context = build_context(molecules, molecule_id, resolved_family)
        structure = as_structure(context)
    except (OSError, ValueError, KeyError) as exc:
        raise ValueError(f'{molecule_id} cannot supply the mapped AA geometry for the published reference: {exc}') from exc
    model = reference.published_model(molecule_id, structure)
    provenance = model.get('reference') or {}
    # `published_model` returns the transcription and its provenance separately. The run-layout file must carry
    # the provenance header, because that is what `read_solute_model` verifies later; regenerate the same
    # transcription with it rather than handing a later reader a headerless file.
    topology = reference.run_topology(model['reference_entry'], provenance=provenance)
    radii = solute_bead_radii_from_topology(topology)
    if not radii:
        raise ValueError(f'the published {model["reference_entry"]} topology declares no physical bead radii')
    positions = [atom['xyz'] for atom in structure['atoms']]
    atom_ids = [atom['id'] for atom in structure['atoms']]
    candidate = {'beads': model['beads'], 'rings': model['rings'], 'connections': model['connections']}
    bead_positions = coords.coordinates(candidate, positions, atom_ids, scaled=True)
    return {
        'molecule_id': molecule_id, 'entry': model['reference_entry'],
        'label': f'M3 reference — {model["reference_entry"]}', 'name': model['name'],
        'topology': topology, 'beads': model['beads'], 'rings': model['rings'],
        'connections': model['connections'], 'bead_positions': bead_positions,
        'structure': structure, 'context': context,
        'source': provenance.get('path'), 'sha256': provenance.get('sha256'),
        'provenance': provenance, 'bead_radii': radii,
        'atom_count': solute_atom_count(topology),
        'layout_note': model.get('layout_note'),
    }


def solute_from_reference(destination, info):
    """Write the three solute files for a run from `reference_model`'s published topology and mapped AA frame.

    The generated directory is per run, never a shared store. The itp is the published transcription; the gro is the
    same mapped-AA frame the sugar CG reference uses. The osmotic initial builder places the copies with polyply from
    the topology, as it does for every solute model. `read_solute_model` verifies the header's provenance when the
    run reads it back.
    """
    from dashboard.models.sugars import coords

    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    data = {'beads': info['beads'], 'rings': info['rings'], 'connections': info['connections']}
    (destination / 'solute.itp').write_text(info['topology'])
    (destination / 'solute.gro').write_text(
        coords.gro_text(data, info['bead_positions'], residue_name=info['entry']))
    tile = Path(paths.PROJECT_ROOT) / WATER_TILE
    if not tile.is_file():
        raise ValueError(f'the published water tile is missing: {tile}')
    shutil.copy2(tile, destination / 'water.gro')
    return {
        'kind': 'm3_reference', 'molecule_id': info['molecule_id'],
        'name': info['name'], 'label': info['label'], 'entry': info['entry'],
        'source': info['source'], 'sha256': info['sha256'], 'verified': True,
        'solute_root': str(destination),
        'files': {file_name: hashlib.sha256((destination / file_name).read_bytes()).hexdigest()
                  for file_name in SOLUTE_FILES if (destination / file_name).is_file()},
        'layout_note': info.get('layout_note'),
    }


def molecule_references(info, *, molecule_root, project_root=None):
    """The molecule's AA topology and coordinates, recorded where the run's start frame came from."""
    from dashboard.execution import run_inputs

    context = info['context']
    root = Path(molecule_root)
    folder = root / Path(context['path']).relative_to('molecules')
    inputs = context.get('inputs') or {}
    entries = []
    for role, key in (('molecule_topology', 'topology'), ('molecule_coordinates', 'coordinates')):
        source = folder / inputs[key]
        try:
            relative = source.relative_to(Path(project_root or paths.current().project_root)).as_posix()
        except ValueError:
            entries.append(run_inputs.absolute(role, source, label=source.name))
        else:
            entries.append(run_inputs.published(role, relative, label=source.name,
                                                repo_root=project_root))
    return entries


def parameterized_mapping(mapping_snapshot):
    """Public spelling of the rule: a parameterized CG mapping's current revision and stored coordinates."""
    return _parameterized_mapping(mapping_snapshot)


def _solute_model_kind(metadata):
    """Which solute model a payload names: prepared files, an imported model, or a parameterized mapping.

    A saved mapping named without a kind is a parameterized-mapping payload when it has a parameterization, and
    otherwise its prepared files are used (the mapping only ever sized the box). That keeps an old prepared
    payload readable without ever treating a raw mapping as the simulated model.
    """
    settings = metadata.get('settings') or {}
    kind = str(settings.get('solute_model_kind') or metadata.get('solute_model_kind') or '').strip()
    if kind:
        if kind not in SOLUTE_MODEL_KINDS:
            raise ValueError('solute_model_kind must be one of ' + ', '.join(SOLUTE_MODEL_KINDS))
        return kind
    if _imported_id(metadata):
        return 'imported'
    if metadata.get('mapping_snapshot') or metadata.get('mapping_candidate'):
        try:
            _parameterized_mapping(metadata.get('mapping_snapshot') or {})
        except ValueError:
            return 'prepared'
        return 'parameterized_mapping'
    return 'prepared'


def _parameterized_mapping(mapping_snapshot):
    """The current revision and stored coordinates a parameterized CG mapping would simulate, or a refusal.

    A saved mapping alone holds bead membership, types and maybe atoms; it does not hold bonded terms, constraints,
    virtual sites or starting coordinates. Those are the parameterization revision. Requiring the revision is the
    user's "only accept parameterized CG mappings" rule, enforced here so route, readiness and prepare agree.
    """
    from dashboard.models.bonded import parameterization as parameterizations
    mapping = mapping_snapshot
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError('a parameterized CG mapping is required: no saved mapping was selected')
    name = str(mapping.get('name') or mapping.get('file') or 'mapping')
    try:
        revision = parameterizations.current(mapping)
    except (KeyError, ValueError, OSError) as exc:
        raise ValueError(f'Saved CG mapping {name} cannot be read: {exc}') from exc
    if not revision:
        raise ValueError(f'Saved CG mapping {name} has no parameterization revision, so it is only a bead '
                         'assignment: bonds, angles, dihedrals, virtual sites and starting coordinates are missing. '
                         'Only a parameterized CG mapping can be simulated')
    try:
        stored = parameterizations.coordinates(mapping, revision.get('revision'))
    except (KeyError, ValueError, OSError) as exc:
        raise ValueError(f'Saved CG mapping {name} revision {revision.get("revision")} has unreadable coordinates: '
                         f'{exc}') from exc
    if not stored:
        raise ValueError(f'Saved CG mapping {name} revision {revision.get("revision")} stores no starting '
                         'coordinates, so the solute cannot be generated')
    topology = revision.get('topology')
    if not isinstance(topology, str) or '[ moleculetype ]' not in topology or '[ atoms ]' not in topology:
        raise ValueError(f'Saved CG mapping {name} revision {revision.get("revision")} has no complete topology')
    return revision, stored


def _stored_gro(stored):
    """The revision's mapped starting coordinates, checked against the digest the record stored."""
    entries = {str(item.get('name')): item for item in (stored.get('files') or []) if isinstance(item, dict)}
    chosen = next((entries[name] for name in ('mapped.gro', 'solute.gro', 'initial.gro') if name in entries), None)
    if chosen is None:
        raise ValueError('the parameterization revision stores no mapped.gro starting coordinates')
    directory = Path(stored['directory'])
    path = directory / str(chosen['name'])
    if not path.is_file():
        raise ValueError(f'the parameterization revision is missing its stored coordinates: {path}')
    data = path.read_bytes()
    digest = hashlib.sha256(data).hexdigest()
    expected = chosen.get('sha256')
    if expected and digest != expected:
        raise ValueError(f'the stored coordinates do not match the revision record: {path}')
    return str(chosen['name']), data, digest


def _moleculetype_from_topology(topology):
    lines = str(topology or '').splitlines()
    for index, line in enumerate(lines):
        if line.strip().lower().startswith('[ moleculetype'):
            for following in lines[index + 1:]:
                stripped = following.split(';', 1)[0].strip()
                if stripped:
                    return stripped.split()[0]
            break
    return None


def parameterized_model_info(mapping_snapshot):
    """Everything a catalogue or a build needs to know about a parameterized mapping before writing a run.

    Runs the same GROMACS preprocessing check imported CG models pass. The returned `coordinate_bytes` is the
    stored `mapped.gro`; a caller that writes a run copies those exact bytes, while a catalogue read only records
    the check and the digests.
    """
    revision, stored = _parameterized_mapping(mapping_snapshot)
    name = str(mapping_snapshot.get('name') or mapping_snapshot.get('file') or 'mapping')
    topology = revision['topology']
    coordinate_name, coordinate_bytes, coordinate_sha = _stored_gro(stored)
    molecule_type = _moleculetype_from_topology(topology)
    if not molecule_type:
        raise ValueError(f'Saved CG mapping {name} revision {revision.get("revision")} declares no moleculetype')
    check = cg_imports.preprocess_check(topology, coordinate_bytes.decode('utf-8', errors='replace'),
                                        molecule_type, project_root=paths.current().project_root)
    radii = solute_bead_radii_from_topology(topology)
    return {'name': name, 'address': parameterizations_address(mapping_snapshot),
            'revision': revision, 'stored': stored, 'topology': topology,
            'coordinate_name': coordinate_name, 'coordinate_bytes': coordinate_bytes,
            'coordinate_sha': coordinate_sha, 'molecule_type': molecule_type,
            'preprocess': check, 'bead_radii': radii,
            'atom_count': solute_atom_count(topology)}


def solute_from_mapping(destination, mapping_snapshot, molecule_id=None):
    """Write `solute.itp`, `solute.gro` and `water.gro` from a parameterized CG mapping into its own directory.

    This is the per-run generation: the run's inputs hold the exact bytes that were checked, and no shared
    `osmotic/<sugar>/` folder is read or written. The GROMACS preprocessing check is the same one imported CG
    models get, so a model that parses and resolves its parameters is distinguished from one that does not.
    """
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    info = parameterized_model_info(mapping_snapshot)
    revision = info['revision']
    name = info['name']
    check = info['preprocess']
    if check.get('status') != 'passed':
        detail = str(check.get('detail') or '').strip()
        raise ValueError(f'Saved CG mapping {name} revision {revision.get("revision")} failed the GROMACS '
                         f'preprocessing check ({check.get("status")})' + (f': {detail}' if detail else ''))
    header = '\n'.join([
        f'{PARAMETERIZED_HEADER} {name} (revision {revision.get("revision")}, {info["address"]})',
        f'; Parameterization content hash: {revision.get("mapping_content_hash") or ""}',
        f'; Coordinates: {info["coordinate_name"]} sha256={info["coordinate_sha"]}',
        '; The topology is the complete parameterization revision; the coordinates are its stored starting frame.',
        '',
    ])
    (destination / 'solute.itp').write_text(header + info['topology'])
    (destination / 'solute.gro').write_bytes(info['coordinate_bytes'])
    tile = Path(paths.PROJECT_ROOT) / WATER_TILE
    if not tile.is_file():
        raise ValueError(f'the published water tile is missing: {tile}')
    shutil.copy2(tile, destination / 'water.gro')
    return {'kind': 'parameterized_mapping', 'name': name,
            'address': info['address'],
            'revision': revision.get('revision'),
            'mapping_hash': revision.get('mapping_hash'),
            'mapping_content_hash': revision.get('mapping_content_hash'),
            'coordinates': {'name': info['coordinate_name'], 'sha256': info['coordinate_sha']},
            'preprocess': check,
            'solute_root': str(destination),
            'files': {file_name: hashlib.sha256((destination / file_name).read_bytes()).hexdigest()
                      for file_name in SOLUTE_FILES if (destination / file_name).is_file()}}


def parameterizations_address(mapping_snapshot):
    """The parameterization record's slug for a saved mapping, for labels and provenance."""
    from dashboard.models.bonded import parameterization as parameterizations
    return parameterizations.address(mapping_snapshot)


def _solute_root(metadata):
    """Where the solute's files are.

    A setting, because settings are what the coordinator stores and what the resume path verifies -- but a top-level
    key is honoured too, so a direct caller can pass either spelling. A run that could not find its own inputs
    afterwards would be a run type that cannot be resumed.
    """
    settings = metadata.get('settings') or {}
    return str(metadata.get('solute_root') or settings.get('solute_root') or '').strip()


def _imported_id(metadata):
    """The imported CG model an osmotic payload consumes, if any."""
    settings = metadata.get('settings') or {}
    block = metadata.get('parameterization')
    if isinstance(block, dict) and (block.get('kind') == 'imported' or block.get('imported_id')):
        return str(block.get('imported_id') or '').strip()
    return str(metadata.get('imported_id') or settings.get('imported_id') or '').strip()


def imported_record(identifier, molecule_id=None):
    """The stored imported CG model, verified and passing preprocessing, or a refusal naming why not.

    The store's own reader is the single source of what an imported model holds: the files must still match the
    digests the import recorded, the model must pass the recorded GROMACS preprocessing check, and it must be
    attached to the molecule this series is for. A model that failed or could not run that check is stored so its
    reason is visible in the Database, but it is never accepted as a run input.
    """
    from dashboard.models import cg_imports

    try:
        record = cg_imports.get(identifier)
    except KeyError as exc:
        raise ValueError(f'No imported CG model {identifier}') from exc
    if molecule_id is not None and record.get('molecule_id') != molecule_id:
        raise ValueError(f'Imported CG model {identifier} is attached to {record.get("molecule_id")}, not '
                         f'{molecule_id}')
    check = (record.get('checks') or {}).get('preprocess') or {}
    if check.get('status') != 'passed':
        detail = str(check.get('detail') or '').strip()
        raise ValueError(f'Imported CG model {identifier} has not passed GROMACS preprocessing '
                         f'({check.get("status") or "unknown"})' + (f': {detail}' if detail else ''))
    cg_imports.verify(record)
    return record


def imported_solute(record):
    """The imported model's physical bead radii and count, from `cg_imports.solute_beads`.

    Size classes come from the Martini type's first letter (the same `RADII_NM` table the mapping path uses), and
    mass-zero virtual sites are excluded exactly as the mapping path excludes its virtual-site beads. `solute_beads`
    returns one row per topology atom, so the count is the number of physical beads that leave room in the box.
    """
    from dashboard.models import cg_imports
    from dashboard.models.sugars import recognition

    beads = [bead for bead in cg_imports.solute_beads(record) if not bead.get('virtual_site')]
    radii = [recognition.RADII_NM[bead['size']] for bead in beads
             if bead.get('size') in recognition.RADII_NM]
    return radii, len(beads)


def _imported_root(record):
    from dashboard.models import cg_imports

    return cg_imports.folder(record['id'])
