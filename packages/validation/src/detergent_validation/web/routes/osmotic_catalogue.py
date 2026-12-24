"""The osmotic catalogue endpoint: which carbohydrates can be built into a series, and what each is missing.

Readiness is decided here from the workspace tree -- molecule folders, published M3 sugar references, saved
mappings, imported models and solute files -- and the panel renders the answer rather than recomputing it.
"""
from pathlib import Path

from dashboard.execution import devices, protocol, tools
from dashboard.models import cg_imports, mappings
from dashboard.models.mappings import context as mapping_context
from dashboard.models.sugars import reference
from dashboard.web.routes.common import coordinator
from detergent_validation.execution.adapters import osmotic, osmotic_box, osmotic_mdp
from flask import Blueprint, jsonify

blueprint = Blueprint('osmotic_catalogue', __name__)

# --- the set-up door: GET /api/osmotic/catalogue ---------------------------------------------------------------
#
# The panel renders this answer; it recomputes none of it. A carbohydrate can be run from its published Martini 3
# reference (a molecule folder with a conforming published entry), a complete prepared solute, a saved
# parameterization revision, or an imported CG model. Every fact is read from the tree rather than guessed in
# JavaScript; what is missing is named.

#: Where a molecule's solute files sit: under the selected workspace, beside `runs/`. Resolved here and never
#: typed into a field -- a free-text filesystem path in a browser form is the wrong control for it.
SOLUTE_DIRECTORY = 'osmotic'

#: The mapping facts that are standing decisions rather than measurements, so the panel can say them where the
#: blocker is shown. `AGENTS.md`: the recogniser maps one hexopyranose ring and preserves the rest of the graph
#: as a draft, so a generated Sucrose mapping is a diagnostic input, not an official Martini parameter set.
PROVISIONAL_MAPPINGS = {
    'Sucrose': 'the mapping is provisional: the recogniser maps one hexopyranose ring and preserves the rest as '
               'a draft (AGENTS.md), so a generated Sucrose mapping is a diagnostic input, not an official '
               'Martini parameter set',
}


def _molecule_folders(root):
    """The (family, molecule id) directories the repository carries, in family order."""
    from dashboard.models.molecules import aa as aa_molecules
    directory = Path(root) / 'molecules'
    if not directory.is_dir() or directory.is_symlink():
        return []
    found = []
    for family in aa_molecules.FAMILIES:
        family_dir = directory / family
        if family_dir.is_symlink() or not family_dir.is_dir():
            continue
        for entry in sorted(family_dir.iterdir()):
            if entry.is_dir() and not entry.is_symlink() and not entry.name.startswith('.'):
                found.append((family, entry.name))
    return found


def _saved_mappings(root, molecule_id, family=None):
    """A molecule's saved CG mappings, with the parameterization check each one needs to be a solute model.

    A mapping is only a *model* when it has a current parameterization revision with stored starting coordinates
    and a complete topology that passes GROMACS preprocessing. A raw mapping is still returned so the panel can
    say it was seen and is not offered; it is never selectable as the simulated solute.
    """
    try:
        context = mapping_context.build_context(Path(root) / 'molecules', molecule_id, family)
    except (OSError, ValueError):
        return []
    found = []
    for item in mappings.list_candidates(context=context):
        if item.get('error'):
            continue
        entry = {'file': item['file'], 'name': item.get('name') or item['file'], 'raw_only': True}
        try:
            info = osmotic.parameterized_model_info(item)
            revision = info['revision']
            check = info['preprocess']
            blockers = []
            if check.get('status') != 'passed':
                blockers.append(f'parameterization revision {revision.get("revision")} failed GROMACS '
                                f'preprocessing ({check.get("status")})'
                                + (f': {check.get("detail")}' if check.get('detail') else ''))
            if not info['bead_radii']:
                blockers.append('the parameterization topology declares no physical bead radii to size the box from')
            entry.update({
                'raw_only': False, 'parameterized': True,
                'revision': revision.get('revision'),
                'label': f"{entry['name']} · revision {revision.get('revision')}",
                'address': info['address'],
                'preprocess': check.get('status'),
                'ready': not blockers,
                'state': 'ready' if not blockers else 'refused',
                'blockers': blockers,
            })
        except (KeyError, ValueError, OSError) as exc:
            entry.update({'parameterized': False, 'ready': False, 'state': 'refused',
                          'reason': str(exc), 'blockers': [str(exc)],
                          'label': f"{entry['name']} · no usable parameterization"})
        found.append(entry)
    return found


def solute_root_for(coordinator_object, molecule_id):
    """The directory `prepare` copies a molecule's files out of, resolved for the selected workspace."""
    return Path(coordinator_object.RUNS).parent / SOLUTE_DIRECTORY / str(molecule_id).lower()


def _imported_model(record):
    """One imported CG model as the osmotic panel offers it: its folder, files and state.

    The same three states the mapping path uses: `ready` when the model passed preprocessing, its files verify and
    it supplies physical beads; `blocked` when a solute file or the placement tool is missing; `refused` when the
    model itself cannot be used (a failed or unavailable preprocessing check, changed files, or no physical beads).
    """
    identifier = record['id']
    name = record.get('name') or identifier
    model = record.get('model') or {}
    root = cg_imports.folder(identifier)
    check = (record.get('checks') or {}).get('preprocess') or {}
    blockers = []
    model_error = None
    if check.get('status') != 'passed':
        detail = str(check.get('detail') or '').strip()
        model_error = (f'Imported CG model {name} has not passed GROMACS preprocessing '
                       f'({check.get("status") or "unknown"})' + (f': {detail}' if detail else ''))
    else:
        try:
            cg_imports.verify(record)
            radii, count = osmotic.imported_solute(record)
            if not radii:
                model_error = f'Imported CG model {name} has no physical beads to size the box from'
        except (OSError, ValueError) as exc:
            model_error = str(exc)
    if model_error:
        blockers.append(model_error)
    missing = [name for name in osmotic.SOLUTE_FILES if not (root / name).is_file()]
    present = [name for name in osmotic.SOLUTE_FILES if name not in missing]
    if missing:
        blockers.append(f'Solute files not prepared: {root} is missing ' + ', '.join(missing))
    polyply = tools.tool_path('polyply')
    if not polyply:
        blockers.append('Polyply is not available: declare the polyply executable in workspace/config/tools.json')
    if model_error:
        state = 'refused'
    elif missing or not polyply:
        state = 'blocked'
    else:
        state = 'ready'
    return {'id': identifier, 'kind': 'imported', 'name': name, 'molecule_id': record.get('molecule_id'),
            'model': model, 'residue': model.get('residue'), 'beads': model.get('beads'),
            'charge': model.get('net_charge'), 'preprocess': check.get('status'),
            'solute_root': str(root),
            'solute_files': list(osmotic.SOLUTE_FILES),
            'solute_files_present': len(present), 'solute_files_missing': missing,
            'ready': state == 'ready', 'state': state, 'blockers': blockers}


def _reference_model(coordinator_object, molecule_id, folder_exists, family=None):
    """The published Martini 3 reference as a selectable generated solute model, or its refusal.

    It is offered only for a molecule the entry is published *for* (`reference.PUBLISHED_FOR`); the layout
    identification is stereochemistry-blind, so a matching Maltose layout is not lactose's model. The model needs no
    prepared solute directory or saved mapping: `prepare` transcribes the published topology and builds the start
    from the molecule's mapped AA geometry.
    """
    entry = reference.PUBLISHED_FOR.get(molecule_id)
    if entry is None:
        return None
    source = reference.reference_path().relative_to(reference.ROOT).as_posix()
    model = {'kind': 'm3_reference', 'id': 'reference', 'name': f'Martini 3 sugar reference · {entry}',
             'label': f'M3 reference — {entry}', 'entry': entry, 'solute_model_kind': 'm3_reference',
             'source': source, 'verified': False, 'ready': False, 'state': 'blocked', 'blockers': []}
    if not folder_exists:
        folder_label = f'molecules/{family}/{molecule_id}' if family else f'molecules/{molecule_id}'
        model['blockers'].append(
            f'molecule folder {folder_label} is missing: the published reference still needs the mapped AA '
            'geometry for a starting frame')
        return model
    try:
        info = osmotic.reference_model(molecule_id, molecule_root=coordinator_object.ROOT / 'molecules',
                                       project_root=coordinator_object.ROOT, family=family)
    except reference.ReferenceRefused as exc:
        model.update(state='refused', blockers=[str(exc)])
        return model
    except OSError as exc:
        model.update(state='blocked', blockers=[str(exc)])
        return model
    except (KeyError, ValueError) as exc:
        model.update(state='refused', blockers=[str(exc)])
        return model
    model.update(name=info['name'], source=info.get('source') or source, sha256=info.get('sha256'),
                 verified=True, layout_note=info.get('layout_note'))
    if not tools.tool_path('polyply'):
        model.update(state='blocked', blockers=[
            'Polyply is not available: declare the polyply executable in workspace/config/tools.json'])
    else:
        model.update(ready=True, state='ready')
    return model


def _sugar_record(coordinator_object, molecule_id, folder_exists, family=None):
    """One carbohydrate as the panel needs it: what is there, what is missing, and which solute models can run.

    The selectable models are complete parameterized models only: the published M3 sugar reference generated for the
    run, the prepared files (a reference or a complete fitted topology), each saved mapping that has a current
    parameterization revision and stored coordinates, and each imported CG model. A raw saved mapping is reported
    as seen but not offered.
    """
    root = coordinator_object.ROOT
    saved = _saved_mappings(root, molecule_id, family) if folder_exists else []
    solute_root = solute_root_for(coordinator_object, molecule_id)
    missing = [name for name in osmotic.SOLUTE_FILES if not (solute_root / name).is_file()]
    present = [name for name in osmotic.SOLUTE_FILES if name not in missing]
    polyply = tools.tool_path('polyply')
    provisional = PROVISIONAL_MAPPINGS.get(molecule_id)
    imported_models = [_imported_model(record) for record in cg_imports.records(molecule_id=molecule_id, family=family)]

    models = []
    # The prepared files are one model, and their own header says which one: M3 reference, a Fast-Forward fit, or
    # an unrecognised complete topology. Missing files or a contradiction is a blocked option, not a silent ready.
    prepared_model = None
    if not missing:
        model = osmotic.read_solute_model(solute_root, molecule_id)
        topology = (solute_root / 'solute.itp').read_text(errors='replace')
        radii = osmotic.solute_bead_radii_from_topology(topology)
        blocked = []
        if model.get('warning'):
            blocked.append(str(model['warning']))
        if not radii:
            blocked.append('solute.itp declares no physical bead radii, so the box cannot be sized')
        if not polyply:
            blocked.append('Polyply is not available: declare the polyply executable in workspace/config/tools.json')
        state = 'ready' if not blocked else 'refused'
        prepared_model = {
            'kind': model.get('kind') if model.get('kind') in ('m3_reference', 'prepared') else 'prepared',
            'id': 'prepared', 'name': model.get('label'),
            'label': model.get('label'), 'solute_model_kind': 'prepared',
            'solute_root': str(solute_root),
            'entry': model.get('entry'), 'source': model.get('source'),
            'sha256': model.get('sha256'), 'verified': model.get('verified'),
            'ready': state == 'ready', 'state': state, 'blockers': blocked,
            'solute_files_present': len(present), 'solute_files_missing': missing,
            'warning': model.get('warning'),
        }
    else:
        blocked = [f'Solute files not prepared: {solute_root} is missing ' + ', '.join(missing)]
        if not polyply:
            blocked.append('Polyply is not available: declare the polyply executable in workspace/config/tools.json')
        prepared_model = {
            'kind': 'prepared', 'id': 'prepared', 'name': 'Prepared solute files',
            'label': 'Prepared solute files', 'solute_model_kind': 'prepared',
            'solute_root': str(solute_root), 'ready': False, 'state': 'blocked', 'blockers': blocked,
            'solute_files_present': len(present), 'solute_files_missing': missing,
        }
    models.append(prepared_model)

    reference_option = _reference_model(coordinator_object, molecule_id, folder_exists, family)
    if reference_option is not None and not (prepared_model.get('kind') == 'm3_reference'
                                             and prepared_model.get('ready')):
        models.append(reference_option)

    raw_mappings = []
    for item in saved:
        if not item.get('parameterized'):
            raw_mappings.append({'file': item['file'], 'name': item['name'],
                                 'reason': item.get('reason') or 'no parameterization revision'})
            continue
        blocked = list(item.get('blockers') or [])
        if not polyply:
            blocked.append('Polyply is not available: declare the polyply executable in workspace/config/tools.json')
        ready = bool(item.get('ready')) and not blocked
        models.append({
            'kind': 'parameterized_mapping', 'id': 'mapping:' + item['file'], 'name': item['name'],
            'file': item['file'], 'label': item['label'], 'solute_model_kind': 'parameterized_mapping',
            'mapping_candidate': item['file'], 'revision': item.get('revision'),
            'address': item.get('address'), 'preprocess': item.get('preprocess'),
            'ready': ready, 'state': 'ready' if ready else ('refused' if item.get('blockers') else 'blocked'),
            'blockers': blocked,
        })

    for item in imported_models:
        models.append({
            'kind': 'imported', 'id': 'imported:' + item['id'], 'imported_id': item['id'],
            'name': item['name'], 'label': 'Imported — ' + item['name'],
            'solute_model_kind': 'imported', 'solute_root': item['solute_root'],
            'residue': item.get('residue'), 'beads': item.get('beads'), 'preprocess': item.get('preprocess'),
            'ready': item['ready'], 'state': item['state'], 'blockers': list(item.get('blockers') or []),
        })

    ready = any(item['ready'] for item in models)
    if ready:
        state = 'ready'
    elif any(item['state'] == 'blocked' for item in models):
        state = 'blocked'
    else:
        state = 'refused'
    blockers = []
    if not ready:
        blockers.extend(blocker for item in models for blocker in item.get('blockers') or [])
        if not folder_exists:
            blockers.append(f'No molecule folder: {molecule_id} has no folder under molecules/, so neither a '
                            'mapping nor the published-reference starting geometry can be read')
        elif raw_mappings and not any(item['kind'] == 'parameterized_mapping' for item in models):
            names = ', '.join(item['name'] for item in raw_mappings)
            blockers.append(f'No parameterized CG mapping: {names} records bead membership only, so it has no '
                            'bonded terms, virtual sites or starting coordinates to simulate')
        if provisional and saved:
            blockers.append(provisional[0].upper() + provisional[1:])
    mapping_ready = any(item['kind'] != 'imported' and item['ready'] for item in models)
    return {'molecule_id': molecule_id, 'molecule_family': family, 'label': molecule_id,
            'molecule_folder': bool(folder_exists),
            'mappings': saved, 'mapping_ready': mapping_ready,
            'raw_mappings': raw_mappings,
            'solute_models': models,
            'prepared_model': prepared_model,
            'imported_models': imported_models,
            'solute_root': str(solute_root),
            'solute_files': list(osmotic.SOLUTE_FILES),
            'solute_files_present': len(present), 'solute_files_missing': missing,
            'ready': ready, 'state': state,
            'blockers': blockers,
            'provisional': bool(provisional)}


def _adapter_defaults(adapter):
    """The osmotic run type's own defaults."""
    return dict(adapter.stage_defaults('standard')['values'])


def static_setup():
    """The physical setup the pipeline reads, each value from the module that decides it, so nothing is restated."""
    found = devices.detect() if devices.present() else []
    return {'box_nm': list(osmotic_box.BOX_NM),
            'box_volume_nm3': osmotic_box.box_volume_nm3(),
            'dividing_area_nm2': osmotic_box.dividing_area_nm2(),
            'confinement_nm': osmotic_box.CONFINEMENT_NM,
            'confinement_kj_mol_nm2': osmotic_box.CONFINEMENT_KJ_MOL_NM2,
            'molality_range': list(osmotic_box.MOLALITY_RANGE),
            'restraint_target': osmotic.DEFAULTS['restraint_target'],
            'restraint_targets': [
                {'value': 'com', 'label': 'COM — one flat-bottom wall pair per molecule (native pull)'},
                {'value': 'bead', 'label': 'Per bead — one flat-bottom z layer per physical solute bead '
                                          '(native position restraints)'}],
            'restraint_kj_mol_nm2': osmotic.REFERENCE_RESTRAINT,
            'salt': False,
            'seed': 20261006,
            'placement': 'polyply',
            'polyply': tools.tool_path('polyply'),
            'gpus': [{'index': device['index'], 'name': device.get('name')} for device in found],
            'default_gpus': [device['index'] for device in found],
            'mdrun_ntomp': osmotic.DEFAULTS['mdrun_ntomp'],
            'mdrun_ranks': osmotic.DEFAULTS['mdrun_ranks'],
            'mdrun_gpu': osmotic.DEFAULTS['mdrun_gpu'],
            'temperature_source': 'user-specified; the paper requires the experimental dataset\'s temperature'}


@blueprint.get('/api/osmotic/catalogue')
def catalogue_api():
    """The sugars this repository can build a series for, and what each one is missing.

    The list is the run type's own sugar gate: every registry name, plus every molecule folder whose structure
    the recogniser accounts for entirely by sugar rings (Lactose is one), ordered so the ones the repository
    carries a folder for come first -- which is the order that puts what can be built above what cannot. Nothing
    about readiness is decided in the browser: a name with no folder, no mapping or no solute file is returned
    with its blocker, so the panel can refuse with the reason rather than omitting the molecule.
    """
    c = coordinator()
    adapter = protocol.adapter_for('osmotic')
    folders = _molecule_folders(c.ROOT)
    names = osmotic.carbohydrate_names(c.ROOT)
    known = set(names)
    molecule_root = c.ROOT / 'molecules'
    present = {(family, name) for family, name in folders}
    ordered = [(family, name) for family, name in folders
               if name in known
               or osmotic.refuse_non_sugar(name, molecule_root=molecule_root, root=c.ROOT,
                                           family=family) is None]
    # Registry names with no folder in any family keep their entry without a family, so a prepared solute model
    # for one is still offered with its own reason.
    folder_names = {name for _family, name in folders}
    ordered += [(None, name) for name in names if name not in folder_names]
    defaults = _adapter_defaults(adapter)
    return jsonify({
        'sugars': [_sugar_record(c, name, (family, name) in present, family=family)
                   for family, name in ordered],
        'families': list(dict.fromkeys(family for family, _name in ordered if family)),
        'solute_files': list(osmotic.SOLUTE_FILES),
        'molality_range': list(osmotic_box.MOLALITY_RANGE),
        'ns_per_day': 2400.0,
        'defaults': {'duration_ns': int(float(defaults.get('osmotic_production_ps',
                                                          osmotic_mdp.DEFAULT_PRODUCTION_PS)) / 1000),
                     'production_ps': float(defaults.get('osmotic_production_ps',
                                                        osmotic_mdp.DEFAULT_PRODUCTION_PS)),
                     'equilibration_ps': float(defaults.get('osmotic_equilibration_ps',
                                                            osmotic_mdp.DEFAULT_EQUILIBRATION_PS)),
                     'output_interval_ps': float(defaults.get('osmotic_output_interval_ps',
                                                              osmotic_mdp.DEFAULT_OUTPUT_INTERVAL_PS)),
                     'temperature_k': float(defaults.get('temperature_k', osmotic.DEFAULTS['temperature_k'])),
                     'restraint_target': defaults.get('restraint_target', osmotic.DEFAULTS['restraint_target']),
                     'mdrun_ntomp': int(defaults.get('mdrun_ntomp', osmotic.DEFAULTS['mdrun_ntomp'])),
                     'mdrun_ranks': int(defaults.get('mdrun_ranks', osmotic.DEFAULTS['mdrun_ranks'])),
                     'mdrun_cpt': int(defaults.get('mdrun_cpt', osmotic.DEFAULTS['mdrun_cpt'])),
                     'attempts_max': int(defaults.get('osmotic_attempts_max',
                                                       osmotic.DEFAULTS['osmotic_attempts_max']))},
        'setup': static_setup(),
        # The route's own answer, repeated where the panel can show it: a completed series is execution and
        # measurement, and agreement with the paper's points is evidence about the model and the mapping at once.
        'scientifically_validated': False,
    })
