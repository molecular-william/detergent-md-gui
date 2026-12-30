"""Molecules HTTP endpoints."""
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path

from flask import Blueprint, abort, current_app, jsonify, request

from ... import files
from ...analysis.runs import references as aa_references
from ...execution import forcefields, protocol, settings_help
from ...execution.adapters import aa, cg
from ...execution.protocol import adapter_for, profile_for_run_type
from ...models import mappings
from ...models.mappings import context as mapping_context
from ...models.molecules import aa as aa_molecules
from ...models.molecules import detergent_registry, vsites
from .common import coordinator

blueprint = Blueprint('molecules', __name__)

#: The import contract: at most 8 MiB per submitted file, a plain file name, and a folder id the catalogue accepts.
IMPORT_LIMIT = 8 * 1024 * 1024
IMPORT_NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_. -]{0,99}')
#: A CG folder's files are its contract's names -- `molecule.itp` + `molecule.gro` -- so the submitted names are
#: provenance rather than the spellings on disk. An AA folder keeps the names it was given, because discovery pairs
#: an `.itp` with its coordinates by name and there is no reason to rewrite a user's file.
CG_TOPOLOGY = 'molecule.itp'
CG_COORDINATES = 'molecule.gro'


def _import_file(payload, *, field, suffixes):
    """One submitted file: its validated name, its text and its bytes.

    The name is a name, not a path: a separator, a `..` anywhere or a leading dot is refused before the file is
    written, and the extension is checked against the kind so a `.pdb` is never read as a CG structure. The size is
    the decoded text's, because that is the bytes on disk; the request body may be larger only by JSON quoting.
    """
    if not isinstance(payload, dict):
        raise ValueError(f'{field} must be an object with name and text')
    name, text = payload.get('name'), payload.get('text')
    if (not isinstance(name, str) or not IMPORT_NAME.fullmatch(name) or '..' in name
            or Path(name).name != name):
        raise ValueError(f'{field}.name must be a plain file name, not a path')
    if Path(name).suffix.lower() not in suffixes:
        raise ValueError(f'{field}.name must end in ' + ' or '.join(suffixes))
    if not isinstance(text, str):
        raise ValueError(f'{field}.text must be the file\'s text')
    data = text.encode('utf-8')
    if len(data) > IMPORT_LIMIT:
        raise ValueError(f'{field}: {name} is {len(data)} bytes, over the 8 MiB input limit')
    return name, text, data


def _import_metadata(payload, *, kind, molecule_id, sources):
    """The `metadata.json` an import writes, or `None` when an AA import leaves generation to the catalogue.

    The sources are the names the files arrived as, so a later reader can say what was submitted -- no per-file
    digest: the family folder is the identity. An AA import with no metadata writes none, so the catalogue's own
    `ensure_metadata` produces the record it produces for any unlabelled folder; the route stamps the names and
    time onto it afterwards.
    """
    stamp = files.now_iso()
    metadata = payload.get('metadata')
    if metadata is None:
        if kind == 'aa':
            return None
        return {'kind': kind, 'name': molecule_id, 'sources': sources, 'imported_at': stamp}
    if not isinstance(metadata, dict):
        raise ValueError('metadata must be a JSON object when given')
    if metadata.get('kind', kind) != kind:
        raise ValueError(f"metadata.kind says {metadata.get('kind')!r}, but this import is {kind!r}")
    record = {**metadata, 'kind': kind, 'sources': sources, 'imported_at': stamp}
    if kind == 'cg':
        record.setdefault('name', molecule_id)
    text = json.dumps(record, indent=2, allow_nan=False)
    if len(text.encode('utf-8')) > IMPORT_LIMIT:
        raise ValueError('metadata.json exceeds the 8 MiB input limit')
    return record


def _stamp_generated_metadata(folder, *, sources):
    """Record the submitted names and arrival time on metadata the catalogue generated."""
    path = Path(folder) / 'metadata.json'
    record = json.loads(path.read_text())
    record.update(sources=sources, imported_at=files.now_iso())
    files.atomic_json(path, record)


@blueprint.post('/api/molecules/import')
def import_molecule_api():
    """Write one validated molecule version from submitted topology/coordinate text.

    The body is `{id, kind: 'aa'|'cg', topology: {name, text}, coordinates: {name, text}, metadata?}`. Validation
    happens in a hidden directory under `molecules/` through the catalogue's own `inspect`, so an import is accepted
    exactly when the catalogue would list it; only then is the version folder renamed into `molecules/<id>/<version>`.
    A refusal names the issue and leaves the tree as it was. An import never replaces a version: an id that already
    has one is given the next, so earlier submissions stay readable and a queued run keeps the files it named.
    """
    # The application's 1 MiB body cap is for form posts; two submitted molecules are up to 8 MiB each, plus JSON
    # quoting. The per-file limit is enforced on the decoded text above, so this only has to admit the envelope.
    request.max_content_length = 5 * IMPORT_LIMIT
    payload = request.get_json(silent=True)
    if not isinstance(payload, dict):
        abort(400, 'Expected a JSON object describing the molecule to import')
    try:
        molecule_id = aa_molecules.validate_id(payload.get('id'))
        family = aa_molecules.validate_family(payload.get('family'))
        kind = payload.get('kind')
        if kind not in ('aa', 'cg'):
            raise ValueError("kind must be 'aa' or 'cg'")
        topology_name, topology_text, _topology_bytes = _import_file(
            payload.get('topology'), field='topology', suffixes=('.itp',))
        coordinates_name, coordinates_text, _coordinates_bytes = _import_file(
            payload.get('coordinates'), field='coordinates', suffixes=('.gro', '.pdb') if kind == 'aa' else ('.gro',))
        sources = {'topology': {'name': topology_name}, 'coordinates': {'name': coordinates_name}}
    except ValueError as exc:
        abort(400, str(exc))
    root = coordinator().ROOT / 'molecules'
    root.mkdir(parents=True, exist_ok=True)
    family_root = root / family
    if family_root.is_symlink():
        abort(409, f'molecules/{family} is a symlink: an import never writes through one')
    target = family_root / molecule_id
    if target.exists() or target.is_symlink():
        abort(409, f'molecules/{family}/{molecule_id} already exists: a molecule folder is never replaced; '
                   'import under another id or family')
    try:
        metadata = _import_metadata(payload, kind=kind, molecule_id=molecule_id, sources=sources)
    except ValueError as exc:
        abort(400, str(exc))
    # The temporary tree is a sibling of the target so the rename is one filesystem operation. Its name is hidden and
    # refuses the catalogue's id shape, so a crash before the rename leaves nothing the catalogue would list.
    temporary = Path(tempfile.mkdtemp(prefix='.import-', dir=root))
    try:
        folder = temporary / family / molecule_id
        folder.mkdir(parents=True)
        if kind == 'cg':
            topology_name, coordinates_name = CG_TOPOLOGY, CG_COORDINATES
        (folder / topology_name).write_text(topology_text)
        (folder / coordinates_name).write_text(coordinates_text)
        if metadata is not None:
            (folder / 'metadata.json').write_text(json.dumps(metadata, indent=2, allow_nan=False))
        record = aa_molecules.inspect(temporary, molecule_id, family=family,
                                      generate_metadata=(kind == 'aa' and metadata is None))
        required = record['capabilities']['cg']['executable'] if kind == 'cg' else record['executable']
        if not record['valid'] or not required:
            issue = '; '.join(record['issues']) or '; '.join(record['capabilities'][
                'cg' if kind == 'cg' else 'aa_cg']['blockers'])
            raise ValueError(issue or 'the imported files did not validate')
        if metadata is None:
            # The catalogue generated this metadata; the route adds what only the import knows.
            _stamp_generated_metadata(folder, sources=sources)
            record = aa_molecules.inspect(temporary, molecule_id, family=family, generate_metadata=False)
        try:
            # An import always writes molecules/<family>/<id>/ and never replaces an existing folder.
            family_root.mkdir(exist_ok=True)
            if target.exists() or target.is_symlink():
                raise FileExistsError(f'molecules/{family}/{molecule_id} appeared while importing')
            os.rename(folder, target)
        except OSError as exc:
            abort(409, f'molecules/{molecule_id} was not imported: {exc}')
    except ValueError as exc:
        abort(400, f'molecules/{molecule_id} was not imported: {exc}')
    finally:
        shutil.rmtree(temporary, ignore_errors=True)
    # A new version is a catalogue change: the next read must see it, not wait out the 10 s cache. The TTL remains
    # the backstop for changes made outside this route (a copied molecule folder, a version folder removed by hand).
    current_app.extensions.pop('molecules_catalogue', None)
    return jsonify(molecule=record), 201


def _catalogue():
    """The molecule catalogue, cached per process for 10 s and keyed by the workspace root."""
    c = coordinator()
    root = c.ROOT/'molecules'
    key = str(root)
    cached = current_app.extensions.get('molecules_catalogue')
    if not cached or cached[0] != key or time.monotonic()-cached[1] > 10:
        cached = (key, time.monotonic(), aa_molecules.catalogue(root))
        current_app.extensions['molecules_catalogue'] = cached
    return cached[2]


@blueprint.get('/api/references')
def references_api():
    """The completed AA-only runs that may be fitted against, and why a candidate is not one of them.

    A run is offered only when `verify` proves its own artifacts; `warnings` carries provenance this machine could
    not re-check (a reference published from another checkout records its sources by locator, and an old record's
    absolute path may not exist here). A run that fails verification is named in `unavailable` with the reason
    instead of being dropped silently: an empty list with no explanation is what made a copied run look absent.
    """
    c = coordinator()
    references = []
    unavailable = []
    molecule_id = request.args.get('molecule_id')
    family = request.args.get('molecule_family') or None
    for job in c.database().all():
        if job.get('status') != 'completed' or job.get('run_type') != 'aa_only' or not job.get('reference_eligible'):
            continue
        if molecule_id and job.get('molecule_id') != molecule_id:
            continue
        if family and job.get('molecule_family') not in (None, family):
            continue
        try:
            selected = (aa_molecules.selection(c.ROOT / 'molecules', molecule_id, run_type='aa_only', family=family)
                        if molecule_id else None)
            data = aa_references.verify(c.run_path(job), molecule_snapshot=selected)
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
            unavailable.append({'id': job['id'], 'label': job.get('label') or job['id'], 'reason': str(error)})
            continue
        references.append({'id': job['id'], 'label': job.get('label') or job['id'], 'created': job.get('created'),
                           'run_type': 'aa_only', 'settings': data.get('settings') or {},
                           'protocol_version': data.get('protocol_version'), 'frames': data.get('frames'),
                           'scientifically_validated': False, 'reference_eligible': True,
                           'warnings': list(data.get('warnings') or [])})
    return jsonify(references=references, unavailable=unavailable)


@blueprint.get('/api/molecules')
def molecules_api():
    """The catalogue, cached per process for 10 s the way `/api/storage` is.

    A panel mount would otherwise rescan the whole `molecules/` tree; a directory is short-lived stale data, and
    keying on the root means a workspace pointed elsewhere is never served the old tree's answer.
    """
    return jsonify(molecules=_catalogue(), families=list(aa_molecules.FAMILIES))


@blueprint.post('/api/molecules/<family>/<molecule_id>/virtual-sites')
def molecule_virtual_sites(family, molecule_id):
    """Derive the missing virtual-site parameters for one molecule's own topology.

    Read-only: the report is parameters for a force field plus the ``.vsd`` construction lines, never a rewritten
    topology and never a queued run. The molecule's own ``[ atomtypes ]`` and inline bond/angle rows are the primary
    source; its metadata force field is the fallback for an RTP or a topology that omits a parameter, and an unknown
    entry is not fatal because the derivation can still answer from the inline rows.
    """
    c = coordinator()
    try:
        snapshot = aa_molecules.inspect(c.ROOT / 'molecules', molecule_id, family=family, generate_metadata=False)
    except (OSError, ValueError) as exc:
        abort(400, str(exc))
    folder = aa_molecules.selected_folder(c.ROOT / 'molecules', snapshot)
    if not snapshot.get('valid'):
        abort(400, '; '.join(snapshot.get('issues') or ['the molecule is not a valid AA source']))
    name = str((snapshot.get('metadata') or {}).get('force_field') or '').removesuffix('.ff')
    try:
        force_field = forcefields.entry(name).tree() if name else None
    except ValueError:
        force_field = None
    try:
        inputs = snapshot['inputs']
        if inputs.get('source') == 'cgenff':
            converted = aa_molecules.materialize_cgenff(folder, inputs)
            with tempfile.TemporaryDirectory(prefix='vsites-') as temporary:
                path = Path(temporary) / 'molecule.itp'
                path.write_text(converted.itp)
                report = vsites.derive_from_itp(path, force_field=force_field)
        else:
            report = vsites.derive_from_itp(folder / inputs['topology'], force_field=force_field)
    except (OSError, ValueError) as exc:
        abort(400, f'the virtual-site derivation could not read this topology: {exc}')
    return jsonify(report)


@blueprint.get('/api/detergents')
def detergents_api():
    """The molecules the detergent registry names, for the protein-detergent panel's list.

    `molecules/` ships DDM beside Maltose, Sucrose and Trehalose, and the pdc pipeline builds its belt out of a
    detergent's own beads: a sugar offered here would be a run that cannot be built. The filter is the registry's
    own file (`detergents.json`), read at request time, so the list cannot drift from the file it comes from --
    and so adding an entry to that file is enough for the panel to offer it.
    """
    c = coordinator()
    return jsonify(detergents=detergent_registry.select(_catalogue(), c.ROOT),
                   families=list(aa_molecules.FAMILIES))


def _profile_argument():
    """The profile the request names, validated; `None` when it names none.

    A typo is reported, not silently standard. `None` is a real answer for a caller that wants the run type to
    choose: the readiness list is asked about the profile that run type actually runs under, and the adapter owns
    that string (`cg.AA_CG_PROFILE`), so a route-level `standard` here would put a blocker in front of a run type
    that has never run under it.
    """
    profile = request.args.get('profile')
    if not profile:
        return None
    try:
        aa.validate_profile(profile)
    except ValueError as exc:
        abort(400, str(exc))
    return profile


def _parameterization_argument():
    """The CG run's parameterization, from one JSON query parameter or from its individual fields.

    The panel names a saved mapping, a revision number, a starting-coordinate choice, a sugar entry or a
    composition. The queue route takes the same object in the request body; this spelling exists because readiness
    is a GET.
    """
    raw = request.args.get('parameterization')
    if raw:
        try:
            value = json.loads(raw)
        except ValueError:
            abort(400, 'parameterization must be a JSON object')
        if not isinstance(value, dict):
            abort(400, 'parameterization must be a JSON object')
        return value
    kind = request.args.get('parameterization_kind') or request.args.get('kind') or 'revision'
    value = {'kind': kind}
    if kind == 'revision':
        value['mapping_candidate'] = request.args.get('mapping_candidate')
        revision = request.args.get('revision')
        value['revision'] = int(revision) if revision not in (None, '') else None
        value['starting_coordinates'] = request.args.get('starting_coordinates') or 'stored'
    elif kind == 'reference':
        value['sugar_entry'] = request.args.get('sugar_entry') or 'SUCR'
    elif kind == 'composition':
        value['composition_id'] = request.args.get('composition_id')
    elif kind == 'imported':
        value['imported_id'] = request.args.get('imported_id')
    return value


def _requested_profile(default='standard'):
    """The profile a defaults request asks for, with this route's own fallback when it names none."""
    return _profile_argument() or default


@blueprint.get('/api/defaults')
def defaults_api():
    run_type=request.args.get('run_type')
    # The fallback is the run type's own profile, not this route's opinion (`protocol.profile_for_run_type`): the
    # panel fills every field from this answer and posts it back as explicit settings, so a default that differed from
    # the profile the run is stamped with would queue a different simulation than the one the form showed.
    if run_type=='aa_only':return jsonify(_with_force_fields(aa.stage_defaults(_requested_profile(profile_for_run_type(run_type))), run_type))
    if run_type not in (None,'cg'):abort(400,'Unknown run type')
    kind = request.args.get('parameterization_kind') or request.args.get('kind')
    if run_type == 'cg' and kind in ('reference', 'composition', 'imported'):
        from ...execution.adapters import cg_run
        try:
            return jsonify(_with_force_fields(cg_run.defaults_for(kind), run_type))
        except ValueError as exc:
            abort(400, str(exc))
    profile = _requested_profile(profile_for_run_type(run_type or 'cg'))
    result=cg.stage_defaults(profile)
    if run_type=='cg':
        # The CG run's revision kind reuses an AA reference, so the AA half's durations are shown as the reference's
        # own and `aa_equil_ps` (whose halves are the AA equilibration stages) is dropped.
        result['values'].update(aa.stage_defaults(profile)['values']);result['values'].pop('aa_equil_ps',None)
        result['sources']['AA']=aa.VERSION
    return jsonify(_with_force_fields(result, run_type))


def _with_force_fields(result, run_type='cg'):
    """The force fields a run may choose, beside the defaults they imply.

    The list comes from the registry rather than from a copy held in the template, so adding an entry there is
    enough for the panel to offer it, and the temperature shown is the one that entry's parameterisation assumes.

    The help map travels with every defaults answer for the same reason: it is one server-side map keyed by setting
    name (`execution.settings_help`), quoted from the GROMACS manual and `gmx mdrun -h`, so the template states no
    help text of its own and the panel renders the same sentences the run type accepts.

    The bounds and choice lists are the adapter's own published settings, sent with the defaults so a hand-written
    form does not carry a second, drifting copy of a server rule.
    """
    result['force_fields'] = list(_FORCE_FIELDS)
    result['help'] = settings_help.HELP
    result['help_sources'] = settings_help.SOURCES
    result['setting_options'] = settings_help.OPTION_LABELS
    result['setting_blanks'] = settings_help.BLANK_DEFAULTS
    adapter = adapter_for(run_type or 'cg')
    result['setting_bounds'] = {key: {'min': low, 'max': high}
                                for key, (_, low, high) in adapter.settings_specs().items()}
    result['setting_choices'] = {key: list(options)
                                 for key, (_, options) in adapter.choice_specs().items()}
    return result


_FORCE_FIELDS = tuple({'name': entry.name, 'label': entry.label, 'temperature_k': entry.temperature_k,
                       'water': entry.water_file[:-len('.itp')], 'families': list(entry.families)}
                      for entry in (forcefields.entry(name) for name in forcefields.names()))


@blueprint.get('/api/readiness')
def readiness_api():
    """Can this run start, asked of the run type rather than of each adapter in turn.

    This route used to reach past the protocol: `pdc.readiness(...)`, `composition.readiness(...)`,
    `aa.readiness(...)`, `cg.parameterization_readiness(...)`, and for `aa_cg` it collected two answers and merged them by
    hand. That put a run type's prerequisites in a page, and gave the same question two places to drift apart. Every
    branch now builds the metadata a run carries and asks the protocol once.

    Two things stay here because they are the page's business and not the run type's: the *molecule* it inspects, so
    a reader sees which structure was judged, and the *mapping candidate* it loads from a name, because that is a
    lookup in the mapping store rather than a rule about runs.
    """
    c = coordinator()
    run_type = request.args.get('run_type') or 'cg'
    if run_type not in ('aa_only', 'cg') and run_type not in protocol.RUN_TYPES:
        abort(400, 'Unknown run type')

    molecule = None
    # What a `cg` run will consume, read before the molecule is inspected: a composition's molecule is the saved CG
    # model, not an `molecules/` folder, so asking the atomistic catalogue about it would refuse a well-formed
    # selection as a missing molecule.
    parameterization = _parameterization_argument() if run_type == 'cg' else {}
    composition_model = run_type == 'cg' and (parameterization or {}).get('kind') == 'composition'
    # An imported CG model is attached to a catalogue molecule, but it carries its own topology and coordinates:
    # the molecule's all-atom inputs are not what the run consumes, so the AA input check is not asked of it.
    imported_model = run_type == 'cg' and (parameterization or {}).get('kind') == 'imported'
    molecule_family = request.args.get('molecule_family') or None
    if run_type in ('aa_only', 'cg') and 'molecule_id' in request.args and not (composition_model or imported_model):
        try: molecule = aa_molecules.inspect(c.ROOT / 'molecules', request.args['molecule_id'],
                                             family=molecule_family)
        except (OSError, ValueError) as exc: abort(400, str(exc))
        if not molecule['executable']:
            return jsonify(ready=False, checks=[], blockers=molecule['blockers'], molecule=molecule)

    def load_candidate(mapping_name):
        try:
            context = (mapping_context.build_context(c.ROOT / 'molecules', request.args.get('molecule_id'),
                                                     molecule_family)
                       if request.args.get('molecule_id') else None)
            return mappings.get(mapping_name, context=context)
        except FileNotFoundError: abort(400, 'Selected mapping is unavailable')
        except (OSError, ValueError) as exc: abort(400, str(exc))

    candidate = None
    name = request.args.get('mapping_candidate')
    if name:
        candidate = load_candidate(name)

    # A composition names its own molecule; a caller that sends none is asking about the model it selected.
    selected_molecule = (request.args.get('molecule_id')
                         or (parameterization.get('composition_id') if composition_model else None)
                         or request.args.get('detergent') or 'DDM')
    metadata = {
        # The molecule the coarse-grained half checks, with the same DDM fallback the route has always had: a caller
        # that asks about a profile rather than a specific molecule is asking about the reference example, and the
        # protocol requires *some* molecule because a run cannot be checked without one.
        'molecule_id': selected_molecule,
        'molecule_family': molecule_family,
        'method': request.args.get('method', 'fast_forward'),
        # No route-level default: the run type's own adapter names the profile it runs under, and a `standard`
        # here is what put the standard-parameterization blocker in front of every AA-to-CG run.
        'profile': _profile_argument(),
        'mapping_candidate': candidate,
        'molecule_root': c.ROOT / 'molecules',
        'runs_root': c.RUNS,
        'reference_run_id': request.args.get('reference_run_id'),
        'composition_id': request.args.get('composition_id'),
        'protein': request.args.get('protein') or None,
        'template': request.args.get('template') or None,
        'project_root': c.ROOT,
    }
    if run_type == 'cg':
        # The one user-facing CG run type carries the parameterization it will consume. The panel may send it as one
        # JSON query parameter or as its individual fields; both name the same payload the queue route accepts.
        metadata['parameterization'] = parameterization
        if parameterization.get('kind') == 'revision':
            name = parameterization.get('mapping_candidate') or parameterization.get('mapping')
            if name and not candidate:
                candidate = load_candidate(name)
                metadata['mapping_candidate'] = candidate
        if parameterization.get('kind') == 'reference':
            metadata['sugar_entry'] = parameterization.get('sugar_entry') or request.args.get('sugar_entry') or 'SUCR'
            metadata['settings'] = {'sugar_entry': metadata['sugar_entry']}
        if parameterization.get('kind') == 'composition':
            metadata['composition_id'] = parameterization.get('composition_id')
        if parameterization.get('kind') == 'imported':
            metadata['imported_id'] = parameterization.get('imported_id')
    # A copy, so decorating the answer for this page cannot reach back into whatever the adapter returned -- an
    # adapter that hands out a module-level dict would otherwise accumulate a molecule from every request.
    answer = dict(adapter_for(run_type).readiness(metadata))
    if molecule: answer['molecule'] = molecule
    return jsonify(answer)
