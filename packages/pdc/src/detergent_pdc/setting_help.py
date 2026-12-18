"""The protein-detergent New run form's help text, keyed by the control names it posts.

The MDP and mdrun sentences are the engine's own (`dashboard.execution.settings_help`), reused rather than retyped:
they are quoted from the GROMACS manual and the installed `gmx mdrun -h`, so they are environment facts and there is
one copy of each. A pdc leg posts its own prefixed name for the same option, so an alias is a lookup in that table.
The sentences the dashboard owns -- the seed, the box margin, the initial z, the contact and removal rules, salt --
say so in their text, exactly as the engine's `PROJECT_HELP` does.
"""
from dashboard.execution.settings_help import HELP as CORE_HELP
from dashboard.execution.settings_help import MDP_HELP
from dashboard.execution.settings_help import SOURCES as CORE_SOURCES

#: Where each family of sentences comes from, so the panel attributes the text it shows. The project family is the
#: dashboard's own text, and each project sentence below says so rather than leaving the reader to guess.
SOURCES = dict(CORE_SOURCES)

# pdc-specific MDP sentences: option meanings the engine's table does not carry, in its voice and quoting the same
# manual page. Named here rather than inlined so the aliased legs cannot drift apart.
_NSTEPS = ('the minimisation step cap (the manual states nsteps: maximum number of steps to integrate or minimise): '
           'a minimisation has no duration to convert, so GROMACS takes at most this many steps; 0 asks for no '
           'minimisation, and the stage is skipped (dashboard text, not GROMACS)')
_EMTOL = ('the force tolerance steepest descents converges against (the manual states emtol: the minimisation is '
          'converged when the maximum force is smaller than this value), in kJ mol^-1 nm^-1')
_EMSTEP = ('the initial step size for steepest descents (the manual states emstep: the initial step size for '
           'steepest-descent minimisation), in nm')
_REF_T = ('the reference temperature the thermostat couples to (the manual states ref-t: reference temperature for '
          'coupling), in K')
_REF_P = ('the reference pressure the barostat couples to (the manual states ref-p: reference pressure for coupling), '
          'in bar')
_DT_NVT = ('the time step; the manual states dt (0.001) [ps]. The form names it in femtoseconds and the run writes '
           "fs/1000; blank keeps the reviewed profile's own 5 fs equilibration step")
_DT_NPT = ('the time step; the manual states dt (0.001) [ps]. The form names it in femtoseconds and the run writes '
           "fs/1000; blank keeps the reviewed profile's own 5 fs equilibration step")
_DT_ASSESSMENT = ('the time step; the manual states dt (0.001) [ps]. The form names it in femtoseconds and the run '
                  "writes fs/1000; blank keeps the reviewed profile's own 20 fs production step")
_DT_EXTENSION = ('the time step; the manual states dt (0.001) [ps]. The form names it in femtoseconds and the run '
                 "writes fs/1000; blank keeps the reviewed profile's own 20 fs production step")

# The project's own rules: the protocol's decisions, not GROMACS options, so each sentence carries the attribution.
_POSRES = ('holds the protein backbone with the POSRES block martinize2 wrote (dashboard text, not GROMACS): the '
           'define is per mdp, so each leg states its own. The minimisation and NPT legs hold it by default and NVT '
           "does not -- the reference bilayer protocol's window -- while the assessment and extension legs are "
           'always released, because they are the sampling that is judged and back-mapped')
_NVT_PS = ('the NVT equilibration duration (dashboard text, not GROMACS): the run converts it to nsteps at this '
           "leg's timestep and holds the box fixed; 0 asks for no NVT leg, and the stage is skipped")
_NPT_PS = ('the NPT equilibration duration (dashboard text, not GROMACS): the run converts it to nsteps at this '
           "leg's timestep and holds the pressure at the target; 0 asks for no NPT leg, and the stage is skipped")
_ASSESSMENT_NS = ('the CG assessment duration (dashboard text, not GROMACS): the production leg whose end state the '
                  'micelle assessment judges. With out-of-micelle removal off, this and the extension are one plain '
                  'CG MD leg')
_EXTENSION_NS = ('the CG extension duration (dashboard text, not GROMACS): the leg that continues the assessment '
                 'after the out-of-micelle detergents are removed. A run with removal off has no extension stage')
_SALT = ('the salt concentration the system is solvated at (dashboard text, not GROMACS): the build adds NA and CL '
         'ions to this molarity and neutralises the net charge; 0 is no added salt')
_PROTEIN_WATER = ('a factor on the Lennard-Jones well depth (epsilon) of every protein-water bead pair (dashboard text, '
                  'not GROMACS): the build writes the scaled pair rows over the installed Martini 3 set, and a factor '
                  'of 1 leaves the force field untouched. Only protein-water pairs scale; protein-protein, '
                  'protein-detergent and water-water terms keep the values the set states')
_ELASTIC_FORCE = ('the stiffness of each spring-like bond in the protein elastic network (martinize2 -ef; dashboard '
                  'text, not GROMACS), in kJ/mol/nm^2: every linked pair of backbone beads gets this spring, so a '
                  'larger number holds the fold more rigidly. 1000 is the project default, and the network is always on')
_ELASTIC_CUTOFF = ('the largest distance at which two backbone beads are linked (martinize2 -eu; dashboard text, not '
                   'GROMACS), in nm: pairs farther apart than this get no spring. 1.0 nm is the project default')
_ELASTIC_SEPARATION = ('the minimum separation along the protein chain between two residues that may be linked '
                       '(martinize2 -ermd; dashboard text, not GROMACS), in residues: pairs closer than this along the '
                       'chain are skipped, so the network reinforces the fold rather than the local backbone. 3 is '
                       'the Martini 3 force field default and the project default')
_SEED = ('the seed the run draws from (dashboard text, not GROMACS): the placement is deterministic in it, and the '
         'NVT leg writes it as gen-seed, so the same number repeats a run')
_BOX_MARGIN = ('the clearance between a box face and the system (dashboard text, not GROMACS), in nm: x and y are '
               "the protein's own footprint plus this margin on each side, and a membrane-stating protein's box is "
               'centred on its membrane with at least this margin to the furthest atom or the belt. 2 nm is the '
               'default, and it is what a blank x or y box is derived from')
_RADIUS = ('the radius of the sphere the detergent head sites are placed on (dashboard text, not GROMACS), in nm: it '
           'sizes the empty pre-assembled micelle, and the build measures its cell from the placed sites, so a larger '
           'radius gives a larger box. The count is independent, and the placement refuses an arrangement that cannot '
           'fit. 3 nm is the default and the run records the value it used. With a protein the shell is measured from '
           'the protein and this number is only a floor, so the field is shown only for an empty micelle.')
_WATER = ('the water between the CHARMM-GUI torus complex and each cell face (dashboard text, not GROMACS), in nm. '
          'The torus method computes one cubic edge from the measured micelle radius, the protein radius, the '
          "protein's reach and this thickness, so it replaces the derived box rather than widening it. 1.5 nm is the "
          'default, and the field is shown only for that initialisation style. The other two styles keep their own '
          'derived boxes and never read it.')
_PLACEMENT_MARGIN = ('the detergent cloud is placed inside a box this much smaller than the unit cell, in total, '
                     'in each dimension -- half of it comes off each wall in x, y and z. The cell itself is unchanged: '
                     'only the region the detergents are drawn in shrinks. 0 is the cell\'s own box; 2 nm is the '
                     'default, so 1 nm stays free at every wall')
_INITIAL_XY = ('the starting cell\'s {axis} dimension in nm (dashboard text, not GROMACS): blank is the box the '
               "preview draws -- the protein's footprint plus the box margin, widened to the belt's radial reach when "
               'a belt is placed -- and a stated number is the cell\'s dimension, drawn and run exactly whenever it '
               'can hold the protein and the belt. A stated number too small to hold them is refused at the queue '
               'with both numbers, so clear the box fields to derive them or state larger values')
_INITIAL_Z = ("the starting cell's z dimension in nm (dashboard text, not GROMACS): blank is the box the preview "
              "draws. A membrane-stating protein's z is centred on its membrane and clears the furthest atom, the "
              'slab and the belt by the box margin; without a stated membrane the insertion box is the reviewed 6 nm '
              "and the written cell is measured from the placed system. A stated number is the cell's height "
              'whenever it can hold the system, and the queue refuses one that cannot')
_CONTACT = ("the distance within which two detergents' tail beads count as touching (dashboard text, not GROMACS): "
            "the contact graph's largest connected cluster is the micelle, and a detergent in a smaller cluster is "
            'outside it')
_BELT_GAP = ("the gap added between the measured transmembrane-cylinder surface and the detergents' bodies (dashboard "
             "text, not GROMACS), in nm: 0 keeps today's geometry, and a run placed as a sphere about the protein or "
             'settled by self-assembly ignores it')
_MIN_BODY_GAP = ('the minimum distance between any bead of one detergent body and any bead of another (dashboard text, '
                 'not GROMACS), in nm: the belt refuses a site whose molecule would come closer than this to an already '
                 'placed one, so two detergents cannot interpenetrate. 0 disables the gate; the sphere and '
                 'self-assembly paths do not read it')
_BELT_VERTICAL_SPREAD_NM = ('the belt\u2019s vertical spread in nm (dashboard text, not GROMACS), the band\u2019s '
                            'total height: 4 nm is the default, so the band spans 2 nm either side of the cylinder\u2019s '
                            'mid-plane. A slot the protein blocks is retried just above or below the band before it is '
                            'left empty, and a head that ends much farther out than the belt\u2019s own radius is retried '
                            'up to 1.5 nm higher or lower. Belt-only; the sphere and self-assembly do not read it')
_BELT_VERTICAL_HALF = ('the retired spelling of the belt\u2019s vertical spread as a half-height in nm (dashboard text, '
                       'not GROMACS): read only for a run or preset written before the total-height setting existed '
                       'that states it without that setting; a stated total supersedes it')
_BELT_VERTICAL_SPREAD = ('the oldest spelling of the belt\u2019s vertical spread, as a multiple of the detergent\u2019s '
                         'own length (dashboard text, not GROMACS): read only for a run or preset written before '
                         '2026-11-24 that states it without either nm setting, and superseded whenever one of those is '
                         'stated')
_BELT_OFFSET = ('a uniform translation of the belt along the membrane normal, in nm (dashboard text, not GROMACS): 0 '
                'is the reviewed placement, and a positive value moves the whole belt higher without moving the '
                'protein or the cell. Belt-only; the sphere and self-assembly do not read it')
_BELT_OUTLIER_DISTANCE = ('how far beyond the belt\u2019s own median sideways distance a placed head has to be before '
                          'it is treated as an outlier (dashboard text, not GROMACS), in nm: such a head is retried up '
                          'to 1.5 nm higher or lower, and stays where it is if no nearby spot passes the gates. 0.75 nm '
                          'is the default; 0 turns the retry off. Belt-only; the sphere and self-assembly do not read it')
_BELT_AXIAL_WINDOW = ('the axial half-window used to measure a belt site\u2019s local protein surface (dashboard text, '
                      'not GROMACS), in nm: only in-slab atoms within this distance of the site\u2019s height set its '
                      'radius, so a helix at another height does not push the site outward; smaller is tighter, and a '
                      'site above or below a protrusion can sit closer to the bundle. The sphere and self-assembly '
                      'paths do not read it')
_BOX_SHAPE = ('the periodic cell the build writes (dashboard text, not GROMACS). Rectangular keeps the historical '
              'box with three independent edge lengths. The other four are the validation panel\u2019s cells, every '
              'vector of length d: cube (1.000 d\u00b3), rhombic dodecahedron xy-square and xy-hexagon (0.707 d\u00b3 '
              'each) and truncated octahedron (0.770 d\u00b3), so they enclose the same system with less solvent. A '
              'shaped cell derives d from the protein or belt and the margin; the three initial lengths belong to the '
              'rectangular cell and are hidden for a shape')
_THRESHOLD = ('the fraction of detergents removed from outside the micelle above which the extension records the '
              'removal as above threshold (dashboard text, not GROMACS): it records how much the removal took, not '
              'the criterion -- that is the largest tail-bead contact cluster')
_VSITE = ("the back-map's pdb2gmx -vsite choice (dashboard text, not GROMACS): the wrapper adds the flag to every "
          'pdb2gmx call CG2AT2 makes. None passes nothing, Hydrogens adds -vsite hydrogens, and Aromatics adds '
          '-vsite aromatics (the GROMACS-deprecated choice, and only the constructs present in the derived .vsd '
          'file are converted)')

#: One sentence per control in the New run form's Stage settings fieldset, keyed by the name it posts. The engine's
#: own key is reused where the form posts the same name; a pdc leg's prefixed name looks its option up in the engine's
#: table, so an option explained there is not explained twice.
HELP = {
    # The three equilibration legs and the production pair, each posting its own prefixed name for an MDP option.
    'pdc_minimisation_steps': _NSTEPS,
    'pdc_minimisation_emtol': _EMTOL,
    'pdc_minimisation_emstep': _EMSTEP,
    'pdc_posres_min': _POSRES,
    'pdc_nvt_ps': _NVT_PS,
    'pdc_nvt_dt_fs': _DT_NVT,
    'pdc_nvt_nstlist': MDP_HELP['nstlist'],
    'pdc_nvt_ref_t': _REF_T,
    'pdc_nvt_tau_t': MDP_HELP['tau_t'],
    'pdc_posres_nvt': _POSRES,
    'pdc_npt_ps': _NPT_PS,
    'pdc_npt_dt_fs': _DT_NPT,
    'pdc_npt_nstlist': MDP_HELP['nstlist'],
    'pdc_npt_ref_t': _REF_T,
    'pdc_npt_tau_t': MDP_HELP['tau_t'],
    'pdc_npt_pcoupl': MDP_HELP['pcoupl'],
    'pdc_npt_pcoupltype': MDP_HELP['pcoupltype'],
    'pdc_npt_ref_p': _REF_P,
    'pdc_npt_tau_p': MDP_HELP['tau_p'],
    'pdc_npt_compressibility': MDP_HELP['compressibility'],
    'pdc_posres_npt': _POSRES,
    'pdc_assessment_ns': _ASSESSMENT_NS,
    'pdc_assessment_dt_fs': _DT_ASSESSMENT,
    'pdc_extension_ns': _EXTENSION_NS,
    'pdc_extension_dt_fs': _DT_EXTENSION,
    'pdc_production_nstlist': MDP_HELP['nstlist'],
    'pdc_production_ref_t': _REF_T,
    'pdc_production_tau_t': MDP_HELP['tau_t'],
    'pdc_production_tau_p': MDP_HELP['tau_p'],
    'pdc_production_ref_p': _REF_P,
    'pdc_production_compressibility': MDP_HELP['compressibility'],
    # Output cadence and cut-offs: the same options the engine's table explains, posted under the same names.
    'nstlog': CORE_HELP['nstlog'],
    'nstenergy': CORE_HELP['nstenergy'],
    'nstxtcout': CORE_HELP['nstxtcout'],
    'xtc_precision': CORE_HELP['xtc_precision'],
    'nstcomm': CORE_HELP['nstcomm'],
    'verlet_buffer_tolerance': CORE_HELP['verlet_buffer_tolerance'],
    'rlist': CORE_HELP['rlist'],
    'rcoulomb': CORE_HELP['rcoulomb'],
    'rvdw': CORE_HELP['rvdw'],
    # The dashboard's own rules, and the choices the back-map and the scheduler carry.
    'salt_molar': _SALT,
    'protein_water_scale': _PROTEIN_WATER,
    'protein_elastic_force_constant': _ELASTIC_FORCE,
    'protein_elastic_cutoff_nm': _ELASTIC_CUTOFF,
    'protein_elastic_residue_separation': _ELASTIC_SEPARATION,
    'pdc_seed': _SEED,
    'box_margin_nm': _BOX_MARGIN,
    'radius_nm': _RADIUS,
    'water_thickness_nm': _WATER,
    'placement_margin_nm': _PLACEMENT_MARGIN,
    'box_shape': _BOX_SHAPE,
    'initial_x_nm': _INITIAL_XY.format(axis='x'),
    'initial_y_nm': _INITIAL_XY.format(axis='y'),
    'initial_z_nm': _INITIAL_Z,
    'contact_nm': _CONTACT,
    'belt_gap_nm': _BELT_GAP,
    'min_body_gap_nm': _MIN_BODY_GAP,
    'belt_axial_window_nm': _BELT_AXIAL_WINDOW,
    'belt_vertical_spread_nm': _BELT_VERTICAL_SPREAD_NM,
    'belt_vertical_half_nm': _BELT_VERTICAL_HALF,
    'belt_vertical_spread': _BELT_VERTICAL_SPREAD,
    'belt_offset_nm': _BELT_OFFSET,
    'belt_outlier_distance_nm': _BELT_OUTLIER_DISTANCE,
    'selection_threshold_fraction': _THRESHOLD,
    'protein_vsite': _VSITE,
    'mdrun_gpu': CORE_HELP['mdrun_gpu'],
    'mdrun_ntomp': CORE_HELP['mdrun_ntomp'],
    'mdrun_ranks': CORE_HELP['mdrun_ranks'],
    'mdrun_cpt': CORE_HELP['mdrun_cpt'],
    'mdrun_stepout': CORE_HELP['mdrun_stepout'],
    'mdrun_nb': CORE_HELP['mdrun_nb'],
    'mdrun_update': CORE_HELP['mdrun_update'],
}

__all__ = ['HELP', 'SOURCES']
