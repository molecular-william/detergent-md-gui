"""The reviewed New run prefill values shared by the new-run browser tests."""
from __future__ import annotations

AA_VALUES = {'aa_nvt_ps': 100, 'aa_npt_ps': 1000, 'aa_production_ps': 10000, 'temperature_k': 300,
               'pressure_bar': 1, 'output_interval_ps': 10, 'box_nm': 2.5, 'salt_molar': 0.0, 'aa_seed': 12345,
               'mdrun_ntomp': 8, 'mdrun_ranks': 1, 'mdrun_gpu': 0, 'mdrun_cpt': 10,
               'mdrun_stepout': 100, 'mdrun_nb': 'auto', 'mdrun_pme': 'auto', 'constraints': 'all-bonds',
               'force_field': 'charmm36-jul2022', 'vsite': 'none',
               'aa_nvt_dt_fs': 2, 'aa_npt_dt_fs': 2, 'aa_production_dt_fs': 2,
               'aa_nvt_nstlist': 20, 'aa_npt_nstlist': 20, 'aa_production_nstlist': 20,
               'aa_nvt_verlet_buffer_tolerance': -1, 'aa_npt_verlet_buffer_tolerance': -1,
               'aa_production_verlet_buffer_tolerance': -1,
               'aa_minimization_steps': 20000, 'aa_minimization_emtol': 1000, 'aa_minimization_emstep': 0.01,
               'aa_nvt_tcoupl': 'V-rescale', 'aa_nvt_tau_t': 1,
               'aa_npt_tcoupl': 'V-rescale', 'aa_npt_tau_t': 1, 'aa_npt_pcoupl': 'C-rescale',
               'aa_npt_pcoupltype': 'isotropic', 'aa_npt_tau_p': 5, 'aa_npt_compressibility': 4.5e-5,
               'aa_production_tcoupl': 'V-rescale', 'aa_production_tau_t': 1,
               'aa_production_pcoupl': 'Parrinello-Rahman', 'aa_production_pcoupltype': 'isotropic',
               'aa_production_tau_p': 5, 'aa_production_compressibility': 4.5e-5,
               # The shared section's reviewed prefills.
               'rlist': 1.2, 'rcoulomb': 1.2, 'rvdw': 1.2, 'rvdw_switch': 1.0, 'vdwtype': 'cutoff',
               'vdw_modifier': 'force-switch', 'coulombtype': 'pme'}

CG_VALUES = {'cg_equil_ps': 5000, 'cg_production_ps': 10000, 'temperature_k': 300,
               'output_interval_ps': 10, 'cg_seed': 12345, 'mdrun_ntomp': 8, 'mdrun_ranks': 1,
               'mdrun_gpu': 0, 'mdrun_cpt': 10, 'mdrun_stepout': 100, 'mdrun_nb': 'auto',
               'cg_minimization_steps': 20000, 'cg_minimization_nstlist': 20,
               'cg_minimization_verlet_buffer_tolerance': 0.005,
               'cg_equil_dt_fs': 5, 'cg_equil_nstlist': 40, 'cg_equil_verlet_buffer_tolerance': 0.005,
               'cg_equil_tau_t': 1, 'cg_equil_tau_p': 4, 'cg_equil_compressibility': 4.5e-5,
               'cg_equil_pcoupl': 'c-rescale', 'cg_equil_pcoupltype': 'isotropic', 'cg_equil_ref_p': 1,
               'cg_production_dt_fs': 20, 'nstlist': 40, 'verlet_buffer_tolerance': 0.005,
               'tau_t': 1, 'tau_p': 12, 'compressibility': 4.5e-5,
               # The shared section's reviewed prefills.
               'rcoulomb': 1.1, 'rvdw': 1.1, 'vdwtype': 'cutoff', 'vdw_modifier': 'potential-shift-verlet',
               'coulombtype': 'reaction-field', 'epsilon_r': 15, 'epsilon_rf': 0,
               'lincs_order': 4, 'lincs_warnangle': 30}


def values(run_type='aa_only', **overrides):
    """The reviewed defaults for one run type, with the test's own overrides."""
    if run_type == 'aa_cg':
        base = {**AA_VALUES, **CG_VALUES}
    else:
        base = CG_VALUES if run_type == 'cg' else AA_VALUES
    return {**base, **overrides}
