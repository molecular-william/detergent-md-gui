"""Detergent validation: the single-molecule workspace, its panel APIs and the osmotic series."""
from pathlib import Path

from dashboard import features
from dashboard.execution import protocol

from . import evidence as evidence_tables
from . import kinds as kind_rows
from .execution.adapters import osmotic as osmotic_adapter
from .execution.adapters import transfer as transfer_adapter
from .execution.adapters import transfer_references
from .web.routes import analyses as analyses_routes
from .web.routes import bonded, osmotic, osmotic_catalogue, targets, transfer
from .web.routes import optimisation as optimisation_routes
from .web.routes import parameterization as parameterization_routes

PACKAGE = Path(__file__).resolve().parent


def _prepare_transfer(job, root):
    """The arguments the transfer adapter's `prepare` takes: the model it consumes, and its own settings."""
    return {'run_type': 'transfer', 'profile': job.get('profile') or 'standard',
            'settings': job.get('settings') or {}, 'parameterization': job.get('parameterization'),
            'molecule_id': job.get('molecule_id') or job.get('detergent'),
            'project_root': str(root)}


def _readiness_transfer(data, root):
    """A transfer run is asked about its own model and frame, not about a molecule folder."""
    return transfer_adapter.readiness({'parameterization': data.get('parameterization'),
                                       'molecule_class': data.get('molecule_class'),
                                       'revision': data.get('revision'),
                                       'settings': data.get('settings') or {}, 'project_root': str(root)})


def _admission_transfer(data):
    """The payload contract of a transfer run, refused before a job record exists."""
    block = data.get('parameterization')
    if isinstance(block, dict):
        if block.get('kind') == 'imported' or block.get('molecule_class') == transfer_references.IMPORTED_CLASS:
            name = block.get('imported_id') or block.get('record') or block.get('name')
        elif block.get('molecule_class') in transfer_references.REFERENCE_CLASSES:
            name = block.get('reference')
        else:
            name = block.get('record') or block.get('name')
    else:
        name = block
    if not str(name or '').strip():
        raise ValueError('A transfer run requires parameterization: the saved model, published reference or '
                         'imported CG model it consumes')
    if data.get('reference_run_id') not in (None, ''):
        raise ValueError('A transfer run takes its solute from a saved parameterization or published reference, '
                         'not from a shared AA reference')


def _prepare(job, root):
    """The arguments the osmotic adapter's `prepare` takes. Its settings are the series, not a molecule."""
    return {'settings': job.get('settings') or {}, 'mapping_snapshot': job.get('mapping_snapshot'),
            'molecule_id': job.get('molecule_id'), 'molecule_family': job.get('molecule_family'),
            'molecule_root': root / 'molecules',
            'imported_id': (job.get('settings') or {}).get('imported_id'),
            'parameterization': job.get('parameterization'), 'project_root': str(root)}


def _readiness(data, root):
    """An osmotic series is asked about itself: is the solute a sugar, are its files here, do the concentrations fit."""
    return protocol.adapter_for('osmotic').readiness({
        'molecule_id': data.get('molecule_id'), 'molecule_family': data.get('molecule_family'),
        'molecule_root': data.get('molecule_root') or root / 'molecules',
        'project_root': str(root), 'solute_root': data.get('solute_root'),
        'imported_id': data.get('imported_id') or (data.get('settings') or {}).get('imported_id'),
        'parameterization': data.get('parameterization'),
        'mapping_candidate': data.get('mapping_candidate'),
        'solute_model_kind': data.get('solute_model_kind') or (data.get('settings') or {}).get('solute_model_kind'),
        'mapping_snapshot': data.get('mapping_snapshot'), 'settings': data.get('settings') or {}})


def _admission(data):
    """The payload contract of an osmotic condition, refused before a job record exists."""
    settings = data.get('settings') or data
    refused = osmotic_adapter.refuse_legacy_shape(settings)
    if refused:
        raise ValueError(refused)
    kind = str(settings.get('solute_model_kind') or data.get('solute_model_kind') or '').strip()
    if kind == 'parameterized_mapping':
        # A parameterized mapping is generated into the run's own inputs, so there is no pre-existing solute
        # directory. The saved mapping is the input, and it must be the one the route resolved.
        if not (settings.get('mapping_candidate') or data.get('mapping_candidate')):
            raise ValueError('A parameterized CG mapping requires mapping_candidate: the saved mapping to '
                             'generate the solute from')
    elif kind == 'm3_reference':
        # The published topology and mapped AA frame are generated into the run's own inputs, exactly as a
        # parameterized mapping is; the molecule id and the published-for gate identify the model.
        if settings.get('solute_root') not in (None, ''):
            raise ValueError('An M3 reference run generates its solute into the run; solute_root must not be given')
    elif settings.get('solute_root') in (None, ''):
        raise ValueError('Osmotic runs require solute_root: the molecule, its topology and the water tile')
    # Not a shared-reference consumer: its solute comes from a mapping, which records the run it was made from.
    if data.get('reference_run_id') not in (None, ''):
        raise ValueError('An osmotic condition takes its solute from a mapping, not from a shared AA reference; '
                         'the mapping candidate records the run it was made from')


def _mapping_payload(c, jid, body):
    """The comparison's request, derived from the run itself.

    The analysis needs the mapping the run was built from, the molecule, and the topology it simulated. All three
    are already in the run's own record -- the mapping snapshot it consumed and `cg_names.final_itp` -- so the
    request carries no filesystem path a client could invent, and a run with no snapshot is refused rather than
    compared through someone else's.
    """
    job = c.lookup(jid)
    manifest = c.manifest_data(job)
    # The comparison needs the mapped trajectory and the terms a fit wrote, which only a revision-kind CG run has.
    # A reference or composition run simulated a model whose coordinates came from elsewhere, so comparing it through
    # a mapping would be comparing through someone else's assignment. A migrated `aa_cg` run states its kind in
    # `cg_model_kind`; a run written after the migration states it in `parameterization`.
    kind = ((manifest.get('parameterization') or {}).get('kind')
            or manifest.get('cg_model_kind') or 'revision')
    if job.get('run_type') != 'cg' or kind != 'revision':
        raise ValueError('The mapping comparison is defined for a CG run that consumed a parameterization revision')
    mapping = job.get('mapping_snapshot') or {}
    if not (isinstance(mapping, dict) and mapping.get('beads')):
        mapping = manifest.get('mapping_candidate') or {}
    if not (isinstance(mapping, dict) and mapping.get('beads')):
        raise ValueError('This run records no mapping snapshot to compare through')
    names = manifest.get('cg_names') or {}
    return {**(body or {}), 'mapping_snapshot': mapping,
            'molecule': job.get('molecule_id') or job.get('detergent'),
            'entry_name': (body or {}).get('entry_name'),
            'cg_topology': names.get('final_itp') or manifest.get('FINAL_ITP')}


FEATURE = features.Feature(
    name='validation',
    blueprints=(bonded.blueprint, osmotic.blueprint, osmotic_catalogue.blueprint, transfer.blueprint,
                targets.blueprint,
                analyses_routes.blueprint, parameterization_routes.blueprint, optimisation_routes.blueprint),
    protocols={'osmotic': lambda: osmotic_adapter.PROTOCOL,
               'transfer': lambda: transfer_adapter.PROTOCOL},
    # What the Runs filter panel calls this feature's run types.
    run_type_labels={'osmotic': 'Osmotic series', 'transfer': 'Thermodynamic Integration'},
    kinds=kind_rows.KINDS,
    kind_payload={'carbohydrate-validation': analyses_routes.payload,
                  'mapping-consistency': _mapping_payload},
    molecule_profiles=evidence_tables.MOLECULE_PROFILES,
    section=('validation', {
        'slug': 'detergent-validation',
        'label': 'Detergent validation',
        'blurb': "Build and check a detergent's coarse-grained model",
        'tabs': ('runs', 'run-view', 'new-run', 'parameterization', 'optimisation', 'database',
                 'osmotic-pressure', 'water-octanol'),
        'run_types': ('aa_only', 'cg', 'osmotic', 'transfer'),
        'panel_labels': {'new-run': 'New run'},
    }),
    panels=(('parameterization', ('Auto Param.', '\u2697')),
            ('optimisation', ('Optimisation', '\u21bb')), ('database', ('Database', '\u25a4')),
            ('osmotic-pressure', ('Osmotic series', '\u25b3')),
            ('water-octanol', ('Thermo. Int.', '\u2248'))),
    tab_ids=(('parameterization', 'parameterization'),
             ('optimisation', 'optimisation'), ('database', 'database'),
             ('osmotic-pressure', 'osmotic-pressure'), ('water-octanol', 'water-octanol')),
    code_prefixes=(('dashboard/execution/scripts/', 'detergent_validation', 'execution/scripts/'),
                   ('dashboard/execution/adapters/', 'detergent_validation', 'execution/adapters/')),
    prepare={'osmotic': _prepare, 'transfer': _prepare_transfer},
    readiness={'osmotic': _readiness, 'transfer': _readiness_transfer},
    admission={'osmotic': _admission, 'transfer': _admission_transfer},
    priority=10,
    # This feature's own browser surface: the Osmotic Series panel's markup, and the Run view analysis sections'
    # module and sheet (the Mapping Validation tab is retired; its per-run sections live in Run view).
    templates=PACKAGE / 'templates',
    static=PACKAGE / 'static',
    styles=('osmotic.css', 'transfer.css', 'run-view-mapping.css', 'parameterization.css',
            'optimisation.css', 'database.css'),
    extension_modules=('js/run-view-mapping.js', 'js/run-view-mapping-map.js'),
    panel_modules={'parameterization': ('js/parameterization.js', 'createAutoParameterization'),
                   'optimisation': ('js/optimisation.js', 'createOptimisation'),
                   'database': ('js/database.js', 'createDatabase'),
                   'osmotic-pressure': ('js/osmotic.js', 'createOsmoticSeries'),
                   'water-octanol': ('js/transfer.js', 'createWaterOctanol')},
)
