"""Which area a test module belongs to, in one table, so a subset can be run without the suite.

`-m pdc` runs the protein-detergent tests, `-m 'mapping and not browser'` the mapping ones without a browser, and
`-m 'not slow and not browser'` stays the fast tier. A module's path is matched from its tier's directory in this
order, first match wins; `packages/core/tests/unit/test_test_areas.py` fails when a module matches none or more than
one, so a new file is categorised on the pass that adds it instead of drifting into whichever pattern happens to catch
it.

Order matters where a name is ambiguous: `test_cg_mapping_script.py` is a mapping test, not a CG-adapter one, so the
narrower patterns come first.
"""
import fnmatch
from pathlib import Path

#: The three tiers, as directories. A module's path is matched from the tier down, so `unit/test_x.py` means the same
#: thing in every `packages/<module>/tests` tree.
TIERS = ('unit', 'integration', 'browser')

AREAS = {
    'pdc': (
        'unit/test_pdc_*', 'integration/test_pdc_*', 'browser/test_pdc_*',
        # Back-mapping's fragment generator is pdc's own conversion science, named for the tool it feeds.
        'unit/test_cg2at_fragment.py',
        # The micelle frame reader is pdc's placement science; a change there is a change to a protein build.
        'unit/test_micelle_*', 'unit/test_conformations_*',
        # pdc-structure's readers are the shared analysis readers it now imports.
        'unit/test_structure_readers.py',
    ),
    'mapping': (
        'unit/test_mapping_*', 'unit/test_draft_*', 'unit/test_ring_scale.py',
        'unit/test_ngl_beads.py', 'unit/test_cg_mapping_script.py', 'unit/test_cg_molecule_names.py',
        'unit/test_export_bundle_imports.py',
        'integration/test_mapping_*', 'integration/test_reference_models_api.py',
    ),
    'bonded': (
        'unit/test_bonded*', 'unit/test_bartender_fit.py', 'unit/test_dihedral_fit.py',
        'unit/test_prepare_ring_constraints.py', 'unit/test_parameterization_*', 'unit/test_fitted_reference.py',
        'unit/test_topology_edit.py', 'unit/test_starting_guess.py',
        'unit/test_cg_parameterization_consumption.py', 'unit/test_cg_reference_distributions.py',
        'unit/test_cg_assessment_validation.py',
        'unit/test_cg_models.py',
        'integration/test_bonded_api.py', 'integration/test_parameterization_*',
        'integration/test_starting_guess_api.py',
        'integration/test_optimisation_*',
        'unit/test_optimisation_*',
        'browser/test_parameterization_*', 'browser/test_database_*',
        'browser/test_optimisation_*',
    ),
    'carbohydrate': (
        'unit/test_sugar_*', 'unit/test_carbohydrate*', 'unit/test_sucrose_*', 'unit/test_fragment_grouping.py',
        'integration/test_sucrose_reference_mapping.py', 'integration/test_sucrose_cg_api.py',
    ),
    'aa': (
        'unit/test_aa_*', 'unit/test_forcefields.py', 'unit/test_prepared_manifest.py',
        'integration/test_aa_*', 'browser/test_aa_*',
    ),
    'analysis': (
        'unit/test_analysis_*', 'unit/test_assessment_rescore.py',
        'unit/test_consistency_*', 'unit/test_current_figures.py', 'unit/test_distance_diagnostics_plot.py',
        'unit/test_overlap_*', 'unit/test_cross_check_reader.py', 'unit/test_kinds_published.py',
        'unit/test_transferability_reader.py',
        'unit/test_model_topology.py', 'unit/test_reference_caching.py', 'unit/test_trajectory_header.py',
        'unit/test_energy_conservation.py',
        # The equilibration diagnostics a completed run's row draws from each leg's own .edr.
        'unit/test_equilibration_traces.py', 'integration/test_equilibration_traces_api.py',
        # The on-demand frame series Run view's player reads: an analysis kind and its producer.
        'unit/test_frame_series.py', 'integration/test_frame_series_analysis.py',
        # The surfaces producer: reviewed GROMACS knobs, bounded parallel variants and per-variant progress.
        'unit/test_surfaces.py',
        'integration/test_analysis_*', 'integration/test_assessment_rescore.py', 'integration/test_default_analyses.py',
        'integration/test_distance_diagnostics_api.py',
        'integration/test_transferability_api.py',
        'browser/test_assessment_rescore_browser.py',
        'browser/test_figure_viewer.py',
    ),
    'osmotic': (
        'unit/test_osmotic_*', 'integration/test_osmotic_*', 'browser/test_osmotic_*',
    ),
    'transfer': (
        # Named files, not a wildcard: the old duplicate `test_transfer_free_energy.py` was an analysis test and a
        # broader `test_transfer_*` would put one module in two areas.
        'unit/test_transfer_mdp.py', 'unit/test_transfer_box.py', 'unit/test_transfer_prepare.py',
        'unit/test_transfer_analysis.py', 'unit/test_transfer_progress.py', 'integration/test_transfer_api.py',
        'unit/test_transfer_references.py', 'browser/test_transfer_panel_browser.py',
        'unit/test_transfer_imported.py', 'integration/test_transfer_imported_api.py',
        'unit/test_transfer_simulation.py',
        # The server-side log P table: pairing rules and its API.
        'unit/test_transfer_partition.py', 'integration/test_transfer_logp_api.py',
    ),
    'molecules': (
        'unit/test_detergent_*', 'unit/test_composition_*', 'unit/test_properties_*', 'unit/test_identity.py',
        'unit/test_reference_identity.py', 'unit/test_molecules_vsites.py',
        # The molecule/topology text readers the mapping, AA and analysis paths share.
        'unit/test_gro_readers.py', 'unit/test_topology_readers.py',
        'integration/test_detergent_list.py', 'integration/test_compositions_api.py',
        'integration/test_molecule_discovery.py',
        # Imported CG parameterizations: the named ITP + GRO store and its single-molecule CG run kind.
        'unit/test_cg_imports.py', 'integration/test_cg_import_run.py',
    ),
    'web': (
        'unit/test_dashboard_factory.py', 'unit/test_sections.py', 'unit/test_paths.py', 'unit/test_json_repository.py',
        'unit/test_features.py',
        'unit/test_deferred_imports.py', 'unit/test_temporary_validation_cleanup.py',
        'integration/test_dashboard.py', 'integration/test_app_factory.py', 'integration/test_dom_ids.py',
        'integration/test_rendered_hosts.py', 'integration/test_feature_assets.py',
        'integration/test_request_bodies.py',
        'integration/test_api_error_contract.py', 'integration/test_workspace_panels.py',
        'integration/test_collection_shapes.py',
        # Named stage-setting presets: the workspace store and the routes the New run form reads.
        'unit/test_setting_presets.py', 'integration/test_setting_presets_api.py',
        'browser/test_dashboard_browser.py', 'browser/test_theme_browser.py',
        'browser/test_lazy_loading.py', 'browser/test_plotly_lazy_browser.py',
        'browser/test_panel_loading_browser.py',
        'browser/test_workspace_navigation_browser.py',
    ),
    'runs': (
        'unit/test_import_run.py',
        'integration/test_adopt_run_api.py',
        'unit/test_run_*', 'unit/test_stage_*', 'unit/test_progress_reading.py', 'unit/test_attempt.py',
        'unit/test_store.py', 'unit/test_run_names.py', 'integration/test_named_runs.py',
        'unit/test_candidate_verdict.py', 'unit/test_workflow_plan_pairs.py', 'unit/test_coordinator_surface.py',
        'unit/test_prepare_time_skips.py', 'unit/test_continue_in_place.py',
        'integration/test_in_place_resume.py', 'integration/test_job*.py',
        'integration/test_continue_in_place.py',
        'integration/test_readiness_*.py', 'integration/test_run_*.py',
        'unit/test_cg_adapter_molecule_scoped.py', 'unit/test_cg_run_type_staging.py', 'unit/test_cg_inputs.py',
        'unit/test_insane_solvate.py',
        'integration/test_cg_prepare_contract.py',
        'browser/test_runs_table_browser.py', 'browser/test_run_resume_controls_browser.py',
        'browser/test_runs_adopt_browser.py', 'browser/test_runs_lincs_browser.py',
        'browser/test_runs_rename_browser.py',
        # The LINCS warning reader and its endpoint: a run diagnostic in the Runs panel's Diagnostics block.
        'unit/test_lincs_*', 'integration/test_run_lincs_api.py',
        # The shared New run preview: box geometry, the preview's scene builder and its route.
        'unit/test_box_geometry.py', 'unit/test_new_run_*', 'integration/test_new_run_*',
        'browser/test_run_view_*', 'browser/test_new_run_*',
    ),
    'infra': (
        'unit/test_agents_contract.py', 'unit/test_tool_probe.py', 'unit/test_tools.py', 'unit/test_devices.py',
        'unit/test_cpu_allocation.py', 'unit/test_gpu_launchers.py', 'unit/test_mdrun_gpu*.py',
        'unit/test_protocol.py', 'unit/test_profiles.py',
        'unit/test_domain_errors.py', 'unit/test_named_defaults.py', 'unit/test_migrate_digests.py',
        'unit/test_migrate_run_layout.py', 'unit/test_migrate_run_types.py', 'unit/test_migrate_named_analyses.py',
        'unit/test_migrate_named_records.py', 'unit/test_migrate_mapping_identities.py',
        'unit/test_migrate_martini3_source.py',
        'unit/test_migrate_molecule_versions.py', 'unit/test_migrate_molecule_families.py',
        'unit/test_migrate_reference_pins.py',
        'unit/test_migrate_reference_identities.py',
        'unit/test_rename_runs.py', 'unit/test_mdp_writer.py', 'unit/test_nonbonded_settings.py',
        'unit/test_martini3.py',
        'unit/test_module_layout.py', 'unit/test_module_visibility.py', 'unit/test_test_areas.py',
        'unit/test_test_modules.py',
        'integration/test_operations.py', 'integration/test_reset_workspace.py',
        'integration/test_performance_api.py',
    ),
}


def tree_relative(path):
    """A module's path from its tier down (`unit/test_x.py`), or `None` when it is in no tier.

    The tier's directory is the anchor rather than the repository: every test tree is `<something>/<tier>/<module>`,
    so the same table matches `packages/core/tests/unit/test_x.py` and `packages/pdc/tests/unit/test_x.py` without the
    path arithmetic that a move would silently break.
    """
    parts = Path(path).resolve().parts
    for index in range(len(parts) - 1, 0, -1):
        if parts[index] in TIERS:
            return '/'.join(parts[index:])
    return None


def area_of(path):
    """The area a module's path names, or `None`; the first match in `AREAS` order wins."""
    relative = tree_relative(path)
    if relative is None:
        return None
    for name, patterns in AREAS.items():
        if any(fnmatch.fnmatch(relative, pattern) for pattern in patterns):
            return name
    return None
