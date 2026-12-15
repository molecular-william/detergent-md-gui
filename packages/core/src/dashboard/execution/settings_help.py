"""The one server-side map from a New run setting to the text that explains it.

The MDP option text is quoted from the GROMACS manual page for `.mdp` options, and the execution-flag text from the
installed `gmx mdrun -h` (GROMACS 2026.3 here): both are environment facts, not the dashboard's opinion, so they live
here rather than in `dashboard.html`, and `/api/defaults` returns this map so the form renders one copy of it.

`PROJECT_HELP` is the exception and says so in its own text: GROMACS has no manual entry for a seed the dashboard
draws from, or for the box shape the protocol chose, so those sentences are the project's.

The manual the MDP text comes from: https://manual.gromacs.org/2026-rc/user-guide/mdp-options.html (2026-rc edition,
the one this build documents). `MDRUN_SOURCE` names the binary whose `-h` the execution text quotes.
"""
MDP_MANUAL_URL = 'https://manual.gromacs.org/2026-rc/user-guide/mdp-options.html'
MDRUN_SOURCE = 'gmx mdrun -h (GROMACS 2026.3)'
PROJECT_SOURCE = 'Dashboard text, not GROMACS'

#: MDP option meanings, quoted from the manual page above and keyed by the setting name the form posts. The manual
#: spells the option with dashes (`verlet-buffer-tolerance`); the form posts the underscores it stores.
MDP_HELP = {
    'nstlog': 'number of steps that elapse between writing energies to the log file, the first and last energies '
              'are always written',
    'nstenergy': 'number of steps that elapse between writing energies to the energy file (edr), the first and '
                 'last energies are always written, should be a multiple of nstcalcenergy',
    'nstxtcout': 'number of steps that elapse between writing position coordinates using lossy compression (xtc '
                 'file); the manual spells this option nstxout-compressed',
    'xtc_precision': 'precision with which to write to the compressed trajectory file; the manual spells this '
                     'option compressed-x-precision',
    'nstcomm': 'interval for center of mass motion removal',
    'dt': 'the time step; the manual states dt (0.001) [ps]. The form names it in femtoseconds and the run writes '
          'fs/1000: 2 fs is this protocol, and a longer step needs hydrogen masses large enough for it -- the '
          'Hydrogen mass repartitioning field applies that to every dynamics leg',
    'mass_repartition_factor': 'scales the masses of the lightest atoms (the hydrogens) to this factor of their mass '
                               'and subtracts the difference from the atom each is bound to; the manual notes that '
                               'with constraints=h-bonds a factor of 3 will usually enable a 4 fs time step. Blank '
                               'writes no line, which is the manual default of 1 (no repartitioning); GROMACS '
                               'refuses a factor its topology cannot take',
    'nstlist': 'interval between steps that update the neighbor list; with dynamics and a Verlet buffer tolerance '
               'this is a minimum value and mdrun might increase it',
    'verlet_buffer_tolerance': 'the maximum allowed error for pair interactions per atom pair caused by the Verlet '
                               'buffer, in kJ mol^-1 ps^-1, which indirectly sets rlist; -1 uses the rlist the file '
                               'pins and disables the automatic buffer',
    'rlist': 'cut-off distance for the short-range neighbor list; with dynamics this is by default set by the '
             'verlet-buffer-tolerance and the value of rlist is ignored, and it can not be smaller than rvdw or '
             'rcoulomb',
    'rcoulomb': 'the distance for the Coulomb cut-off',
    'rvdw': 'distance for the LJ or Buckingham cut-off',
    'rvdw_switch': 'where to start switching the LJ force and possibly the potential, in nm; only relevant when a '
                   'force or potential switch is used, and it must be below rvdw',
    'vdwtype': 'the van der Waals interaction type: Cut-off, or PME for LJ-PME. With PME the only supported '
               'modifiers are potential-shift and none',
    'vdw_modifier': 'how the van der Waals potential is modified at the cut-off: force-switch or potential-switch '
                    'between rvdw-switch and rvdw, potential-shift-verlet (the potential is shifted to zero, which '
                    'does not affect forces), or none',
    'nsttcouple': 'interval between steps that couple the temperature; GROMACS\' default -1 sets it to 100, or '
                  'fewer steps where accurate integration requires it (5 steps per tau for first-order, 20 for '
                  'second-order coupling)',
    'nstpcouple': 'interval between steps that couple the pressure; GROMACS\' default -1 sets it to 100, or fewer '
                  'steps where accurate integration requires it (5 steps per tau for first-order, 20 for '
                  'second-order coupling)',
    'lincs_order': 'highest order in the expansion of the constraint coupling matrix; 4 usually suffices, 6 is '
                   'needed for large timesteps with virtual sites',
    'lincs_warnangle': 'maximum angle, in degrees, that a bond can rotate in one step before LINCS warns',
    'lincs_iter': 'number of iterations to correct for rotational lengthening in LINCS; one is sufficient for normal '
                  'runs, and more is for accurate NVE or double-precision minimisation',
    'epsilon_r': 'relative permittivity for reaction-field electrostatics; it must be non-negative',
    'epsilon_rf': 'reaction-field permittivity at infinity; 0 means the reaction field at infinity, and a non-zero '
                  'value must be at least epsilon-r',
    'coulombtype': 'the Coulomb interaction type: reaction-field (the Martini 3 choice), Ewald, PME, or a plain '
                   'cut-off. '
                   'With Verlet lists a difference between rcoulomb and rvdw is supported only for PME '
                   'electrostatics with a cut-off van der Waals treatment and rcoulomb > rvdw',
    'coulomb_modifier': 'how the Coulomb potential is modified at the cut-off: Potential-shift-Verlet (the GROMACS '
                        'default with Verlet lists), Potential-shift (shift the potential to zero at the cut-off), or '
                        'None (an unmodified Coulomb potential)',
    'tcoupl': 'temperature coupling: V-rescale (velocity rescaling with a stochastic term, the reviewed thermostat '
              'and a proper canonical ensemble), Nose-Hoover, Berendsen, or no',
    'tau_t': 'time constant for temperature coupling (one for each group in tc-grps); -1 means no temperature '
             'coupling',
    'pcoupl': 'pressure coupling: C-rescale (stochastic volume relaxation, used for equilibration and production), '
              'Parrinello-Rahman, Berendsen, or no (a fixed box); NVT fixes the box, so it has no barostat',
    'pcoupltype': 'the kind of pressure coupling: isotropic (one value each for compressibility and ref-p), '
                  'semiisotropic (two, x/y and z) or anisotropic (six, xx yy zz xy xz yz). The form states one '
                  'compressibility and one pressure, so a larger kind repeats them for every direction',
    'tau_p': 'the time constant for pressure coupling (one value for all directions)',
    'compressibility': 'the compressibility, in bar^-1; for water at 1 atm and 300 K it is 4.5e-5 bar^-1',
    'constraints': 'select which bonds to convert to constraints: none, h-bonds, all-bonds, h-angles, all-angles; '
                   "a topology's own [ constraints ] block is enforced whatever this says",
}

#: The three AA dynamics stages each carry their own copy of the same MDP options, and the form asks for help by the
#: setting name its input carries: one sentence per option, keyed by each stage's setting name. NVT has no barostat,
#: because it fixes the box, so it carries the thermostat's keys only.
for _stage in ('nvt', 'npt', 'production'):
    _aliases = {'dt_fs': 'dt', 'nstlist': 'nstlist', 'verlet_buffer_tolerance': 'verlet_buffer_tolerance',
                'tcoupl': 'tcoupl', 'tau_t': 'tau_t'}
    if _stage != 'nvt':
        _aliases.update({'pcoupl': 'pcoupl', 'pcoupltype': 'pcoupltype', 'tau_p': 'tau_p',
                         'compressibility': 'compressibility'})
    MDP_HELP.update({f'aa_{_stage}_{name}': MDP_HELP[source] for name, source in _aliases.items()})
# The AA production leg's output cadence, keyed by the setting name its input posts.
MDP_HELP.update({f'aa_production_{name}': MDP_HELP[source] for name, source in (
    ('nstlog', 'nstlog'), ('nstenergy', 'nstenergy'), ('nstxtcout', 'nstxtcout'),
    ('xtc_precision', 'xtc_precision'), ('nstcomm', 'nstcomm'))})

#: The CG stages each carry their own copy of the same MDP options, keyed by the setting name their input posts.
#: Production's own overrides already use the generic names above; the other two legs prefix theirs, so the form
#: asks for help by those exact names. Their timesteps and the minimisation's cap are stated here rather than through
#: the AA `dt`/`nsteps` sentence, because the CG legs have no hydrogen repartitioning and a minimisation has no
#: duration to convert.
_CG_STAGE_HELP = {
    'cg_minimization_nstlist': 'nstlist',
    'cg_minimization_verlet_buffer_tolerance': 'verlet_buffer_tolerance',
    'cg_equil_nstlist': 'nstlist',
    'cg_equil_verlet_buffer_tolerance': 'verlet_buffer_tolerance',
    'cg_equil_tau_t': 'tau_t',
    'cg_equil_tau_p': 'tau_p',
    'cg_equil_compressibility': 'compressibility',
}
MDP_HELP.update({name: MDP_HELP[source] for name, source in _CG_STAGE_HELP.items()})
MDP_HELP.update({
    'cg_minimization_steps': 'the minimisation step cap: a minimisation has no duration to convert, so GROMACS takes '
                             'at most this many steps',
    'cg_equil_dt_fs': 'the time step; the manual states dt (0.001) [ps]. The form names it in femtoseconds and the run '
                      'writes fs/1000: 5 fs is the reviewed equilibration step (production is 20 fs)',
    'cg_production_dt_fs': 'the time step; the manual states dt (0.001) [ps]. The form names it in femtoseconds and the '
                           'run writes fs/1000: 20 fs is the reviewed production step (equilibration is 5 fs)',
    # Stage settings whose form name is the stage's own: the MDP option is nsteps (converted with dt), or the
    # option the editor posts directly under a stage prefix.
    'aa_minimization_steps': 'the maximum number of steepest-descent steps (MDP nsteps); the minimisation stops '
                             'earlier when it reaches the force tolerance',
    'aa_minimization_emtol': 'the force tolerance at which the minimisation has converged',
    'aa_minimization_emstep': 'the initial steepest-descent step size',
    'aa_nvt_ps': "the NVT leg's duration in ps; the run converts it to nsteps using the timestep",
    'aa_npt_ps': "the NPT equilibration leg's duration in ps; the run converts it to nsteps using the timestep",
    'aa_production_ps': "the NPT production leg's duration in ps; the run converts it to nsteps using the timestep",
    'cg_equil_ps': "the CG equilibration leg's duration in ps; the run converts it to nsteps using the timestep",
    'cg_production_ps': "the CG production leg's duration in ps; the run converts it to nsteps using the timestep",
    'cg_equil_pcoupl': MDP_HELP['pcoupl'],
    'cg_equil_pcoupltype': MDP_HELP['pcoupltype'],
    'cg_equil_ref_p': 'the target pressure for the CG equilibration barostat',
    'temperature_k': 'the temperature for every MD stage and the initial velocity draw (MDP ref-t and gen-temp)',
    'pressure_bar': 'the target pressure for the NPT barostat',
    'output_interval_ps': 'the desired time between trajectory frames in ps; production derives nstxout-compressed '
                          '(CG: nstxtcout) from it unless a step interval is set',
})

#: Execution-flag meanings, quoted from `gmx mdrun -h` on the installed build.
MDRUN_HELP = {
    'mdrun_ntomp': 'Number of OpenMP threads per MPI rank to start (0 is guess)',
    'mdrun_ranks': 'The MPI ranks are separate processes under mpirun, so this is the rank count; '
                   '`-ntmpi` is a thread-MPI option and this build was compiled without thread-MPI',
    'mdrun_gpu': 'List of unique GPU device IDs available to use; the index is the CUDA ordinal',
    'mdrun_nb': 'Calculate non-bonded interactions on: auto, cpu, gpu. The energy-minimisation stage always uses '
                'auto and emits no flag for it.',
    'mdrun_pme': 'Perform PME calculations on: auto, cpu, gpu. The energy-minimisation stage always uses auto and '
                 'emits no flag for it.',
    'mdrun_pmefft': 'Perform PME FFT calculations on: auto, cpu, gpu. The energy-minimisation stage always uses '
                    'auto and emits no flag for it.',
    'mdrun_update': 'Perform update and constraints on: auto, cpu, gpu. The energy-minimisation stage always uses '
                    'auto and emits no flag for it.',
    'mdrun_tunepme': 'Optimize PME load between PP/PME ranks or GPU/CPU; GROMACS defaults to on, so auto emits '
                     'no flag. The energy-minimisation stage always uses auto.',
    'mdrun_cpt': 'Checkpoint interval (minutes). The energy-minimisation stage writes no checkpoint flag.',
    'mdrun_stepout': 'Frequency of writing the remaining wall clock time for the run, in steps. It is the line the run '
                     'log carries as "step N, remaining wall clock time: … s" and the dashboard reads its ETA from. '
                     'GROMACS\' own default is 100; the flag is accepted by this build though hidden from '
                     '`gmx mdrun -h`. The MDP `nstlog` above is a different cadence: that is how often the log '
                     'record itself is written.',
}

#: Settings GROMACS has no entry for: the seed the dashboard writes into the CG MDPs, and the unit cell the
#: single-solute protocol builds.
PROJECT_HELP = {
    'cg_seed': 'The seed written into the CG MDPs as gen-seed and ld-seed (dashboard text, not GROMACS): the same '
               'number for the velocity draw and the stochastic term, so a run can be repeated.',
    'aa_seed': 'The seed written into the AA MDPs as gen-seed and ld-seed (dashboard text, not GROMACS): the same '
               'number for the velocity draw and the stochastic term, so a run can be repeated.',
    'box_nm': 'The unit-cell edge length d in nm (dashboard text, not an MDP option; GROMACS editconf -box builds it): '
              'every box vector has length d, and the cut-offs must stay below d/2. The reviewed CHARMM36 cut-offs '
              'are 1.2 nm, so a 2.4 nm cube (half-edge 1.2 nm) is refused by GROMACS; the protocol default is 2.5 nm.',
    'salt_molar': 'The salt concentration the AA system is solvated at in mol/L (dashboard text, not an MDP option): '
                  'the ion stage runs gmx genion -conc after solvating, which adds NaCl pairs until the water reaches '
                  'this molarity while -neutral keeps the system neutral. 0 adds no salt pairs; a charged solute still '
                  'receives its counterions.',
    'sasa_probe_nm': 'The probe radius in nm for the SASA analysis (dashboard text for gmx sasa -probe, not an MDP '
                     'option); the reviewed default is 0.191 nm.',
    'force_field': 'The force-field block the AA topology is checked against (dashboard choice, not an MDP option).',
    'vsite': 'Builds the atomistic topology with gmx pdb2gmx -vsite (dashboard text, not GROMACS): an RTP residue '
             'and force-field overlay are assembled from the molecule ITP and the parameters MkVsites derives, and '
             'the generated topology is checked with grompp before the run starts. None consumes the stored ITP '
             'unchanged. Aromatics is the GROMACS-deprecated choice and only the constructs present in the derived '
             '.vsd file are converted.',
    'box_shape': 'The unit cell the single-solute protocol builds (dashboard text, not GROMACS). Every shape is sized '
                 'by the same minimum image distance d, so all four have |a|=|b|=|c|=d: the cube is d^3, both rhombic '
                 'dodecahedra (xy-square and xy-hexagon) are 0.707 d^3, and the truncated octahedron is 0.770 d^3 -- '
                 'the same image distance with less solvent. GROMACS editconf makes them with -box d, or with '
                 '-bt triclinic -box d d d -angles 60 60 60 for the xy-hexagon cell.',
}

#: The original GROMACS option or tool flag each New run setting stands for, keyed by the name the form posts.
#: The shared New run panel shows this first in the setting's info box so the reader can look it up in the manual;
#: a setting that is not an MDP option says so.
OPTION_LABELS = {
    # AA stages and their shared mass factor.
    'aa_minimization_steps': 'MDP option: nsteps',
    'aa_minimization_emtol': 'MDP option: emtol',
    'aa_minimization_emstep': 'MDP option: emstep',
    'mass_repartition_factor': 'MDP option: mass-repartition-factor',
    'aa_nvt_ps': 'MDP option: nsteps (duration converted with the timestep)',
    'aa_nvt_dt_fs': 'MDP option: dt (entered in fs, written in ps)',
    'aa_nvt_nstlist': 'MDP option: nstlist',
    'aa_nvt_verlet_buffer_tolerance': 'MDP option: verlet-buffer-tolerance',
    'aa_nvt_tcoupl': 'MDP option: tcoupl',
    'aa_nvt_tau_t': 'MDP option: tau-t',
    'aa_npt_ps': 'MDP option: nsteps (duration converted with the timestep)',
    'aa_npt_dt_fs': 'MDP option: dt (entered in fs, written in ps)',
    'aa_npt_nstlist': 'MDP option: nstlist',
    'aa_npt_verlet_buffer_tolerance': 'MDP option: verlet-buffer-tolerance',
    'aa_npt_tcoupl': 'MDP option: tcoupl',
    'aa_npt_tau_t': 'MDP option: tau-t',
    'aa_npt_pcoupl': 'MDP option: pcoupl',
    'aa_npt_pcoupltype': 'MDP option: pcoupltype',
    'aa_npt_tau_p': 'MDP option: tau-p',
    'aa_npt_compressibility': 'MDP option: compressibility',
    'aa_production_ps': 'MDP option: nsteps (duration converted with the timestep)',
    'aa_production_dt_fs': 'MDP option: dt (entered in fs, written in ps)',
    'aa_production_nstlist': 'MDP option: nstlist',
    'aa_production_verlet_buffer_tolerance': 'MDP option: verlet-buffer-tolerance',
    'aa_production_tcoupl': 'MDP option: tcoupl',
    'aa_production_tau_t': 'MDP option: tau-t',
    'aa_production_pcoupl': 'MDP option: pcoupl',
    'aa_production_pcoupltype': 'MDP option: pcoupltype',
    'aa_production_tau_p': 'MDP option: tau-p',
    'aa_production_compressibility': 'MDP option: compressibility',
    # CG stages and the production leg's stage-prefixed names.
    'cg_minimization_steps': 'MDP option: nsteps',
    'cg_minimization_nstlist': 'MDP option: nstlist',
    'cg_minimization_verlet_buffer_tolerance': 'MDP option: verlet-buffer-tolerance',
    'cg_equil_ps': 'MDP option: nsteps (duration converted with the timestep)',
    'cg_equil_dt_fs': 'MDP option: dt (entered in fs, written in ps)',
    'cg_equil_nstlist': 'MDP option: nstlist',
    'cg_equil_verlet_buffer_tolerance': 'MDP option: verlet-buffer-tolerance',
    'cg_equil_tau_t': 'MDP option: tau-t',
    'cg_equil_pcoupl': 'MDP option: pcoupl',
    'cg_equil_pcoupltype': 'MDP option: pcoupltype',
    'cg_equil_tau_p': 'MDP option: tau-p',
    'cg_equil_compressibility': 'MDP option: compressibility',
    'cg_equil_ref_p': 'MDP option: ref-p',
    'cg_production_ps': 'MDP option: nsteps (duration converted with the timestep)',
    'cg_production_dt_fs': 'MDP option: dt (entered in fs, written in ps)',
    'nstlist': 'MDP option: nstlist',
    'verlet_buffer_tolerance': 'MDP option: verlet-buffer-tolerance',
    'tau_t': 'MDP option: tau-t',
    'tau_p': 'MDP option: tau-p',
    'compressibility': 'MDP option: compressibility',
    # Nonbonded and constraints.
    'rlist': 'MDP option: rlist',
    'rcoulomb': 'MDP option: rcoulomb',
    'rvdw': 'MDP option: rvdw',
    'rvdw_switch': 'MDP option: rvdw-switch',
    'vdwtype': 'MDP option: vdwtype (the CG profiles spell it vdw-type)',
    'vdw_modifier': 'MDP option: vdw-modifier',
    'coulombtype': 'MDP option: coulombtype',
    'coulomb_modifier': 'MDP option: coulomb-modifier',
    'epsilon_r': 'MDP option: epsilon-r',
    'epsilon_rf': 'MDP option: epsilon-rf',
    'nsttcouple': 'MDP option: nsttcouple',
    'nstpcouple': 'MDP option: nstpcouple',
    'lincs_order': 'MDP option: lincs-order',
    'lincs_warnangle': 'MDP option: lincs-warnangle',
    'lincs_iter': 'MDP option: lincs-iter',
    # Sampling and output cadence.
    'output_interval_ps': 'MDP options: nstxout-compressed / nstxtcout (derived from this duration)',
    'aa_production_nstlog': 'MDP option: nstlog',
    'aa_production_nstenergy': 'MDP option: nstenergy',
    'aa_production_nstxtcout': 'MDP option: nstxout-compressed',
    'aa_production_xtc_precision': 'MDP option: compressed-x-precision',
    'aa_production_nstcomm': 'MDP option: nstcomm',
    'nstlog': 'MDP option: nstlog',
    'nstenergy': 'MDP option: nstenergy',
    'nstxtcout': 'MDP option: nstxout-compressed',
    'xtc_precision': 'MDP option: compressed-x-precision',
    'nstcomm': 'MDP option: nstcomm',
    # Ensemble, box, seeds, topology and constraints.
    'temperature_k': 'MDP options: ref-t and gen-temp',
    'pressure_bar': 'MDP option: ref-p',
    'box_nm': 'GROMACS editconf option: -box (not an MDP option)',
    'salt_molar': 'GROMACS genion option: -conc (not an MDP option)',
    'box_shape': 'GROMACS editconf option: -box / -bt (not an MDP option)',
    'aa_seed': 'MDP options: gen-seed and ld-seed',
    'cg_seed': 'MDP options: gen-seed and ld-seed',
    'vsite': 'GROMACS pdb2gmx option: -vsite (not an MDP option)',
    'constraints': 'MDP option: constraints',
    # Execution flags and the analysis probe.
    'mdrun_ntomp': 'mdrun flag: -ntomp',
    'mdrun_ranks': 'MPI rank count (passed to mpirun; not a GROMACS mdrun flag in this build)',
    'mdrun_gpu': 'mdrun flag: -gpu_id',
    'mdrun_nb': 'mdrun flag: -nb',
    'mdrun_pme': 'mdrun flag: -pme',
    'mdrun_pmefft': 'mdrun flag: -pmefft',
    'mdrun_update': 'mdrun flag: -update',
    'mdrun_tunepme': 'mdrun flag: -tunepme',
    'mdrun_cpt': 'mdrun flag: -cpt (minutes)',
    'mdrun_stepout': 'mdrun flag: -stepout',
    'sasa_probe_nm': 'GROMACS sasa option: -probe (not an MDP option)',
    'force_field': 'AA force-field block (not an MDP option)',
}

#: What a blank control means when the answer has no reviewed numeric default to show. The panel puts this in the
#: info box under the default line, so a placeholder never has to carry the rule.
BLANK_DEFAULTS = {
    'mass_repartition_factor': 'off (no mass-repartition-factor line is written)',
    'rlist': 'GROMACS sizes the neighbour list from the Verlet buffer tolerance',
    'rvdw_switch': 'no switch start; needed only by a switched van der Waals modifier',
    'coulomb_modifier': 'GROMACS default Potential-shift-Verlet',
    'epsilon_r': 'GROMACS default 1 (0 means infinity)',
    'epsilon_rf': 'GROMACS default 0 (the reaction field at infinity)',
    'nsttcouple': 'GROMACS default -1 (chosen from the thermostat coupling time)',
    'nstpcouple': 'GROMACS default -1 (chosen from the barostat coupling time)',
    'lincs_order': 'GROMACS default 4',
    'lincs_warnangle': 'GROMACS default 30 deg',
    'lincs_iter': 'GROMACS default 1',
    'aa_production_nstlog': 'min(trajectory stride, 500) steps, derived from Trajectory interval (ps)',
    'aa_production_nstenergy': 'min(trajectory stride, 500) steps, derived from Trajectory interval (ps)',
    'aa_production_nstxtcout': 'the trajectory stride derived from Trajectory interval (ps)',
    'aa_production_xtc_precision': 'GROMACS default 1000',
    'aa_production_nstcomm': 'GROMACS default 100 steps',
    'nstxtcout': 'the trajectory stride derived from Trajectory interval (ps)',
    'sasa_probe_nm': '0.191 nm (the reviewed Fast_Forward tutorial probe radius)',
    'salt_molar': '0 M (no added salt pairs; counterions only for a charged solute)',
}

#: What the form renders: one map keyed by setting name, whichever source a sentence came from.
HELP = {**MDP_HELP, **MDRUN_HELP, **PROJECT_HELP}

#: Where each family of sentences comes from, so the panel can attribute the text it shows.
SOURCES = {'mdp': MDP_MANUAL_URL, 'mdrun': MDRUN_SOURCE, 'project': PROJECT_SOURCE}

__all__ = ['HELP', 'MDP_HELP', 'MDRUN_HELP', 'PROJECT_HELP', 'OPTION_LABELS', 'BLANK_DEFAULTS',
           'SOURCES', 'MDP_MANUAL_URL', 'MDRUN_SOURCE']
