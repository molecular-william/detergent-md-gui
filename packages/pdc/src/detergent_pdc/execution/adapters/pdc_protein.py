"""The atomistic-to-CG protein step: martinize2 with the elastic network the protocol asks for.

Flags verified against the installed tool's own help rather than assumed:

    -ef RB_FORCE_CONSTANT   elastic bond force constant Fc in kJ/mol/nm^2 (default 700)
    -el RB_LOWER_BOUND      lower cutoff: F = Fc if rij < lo (default 0)
    -eu RB_UPPER_BOUND      upper cutoff: F = 0 if rij > up (default 0.9)
    -ermd RES_MIN_DIST      minimum residue separation for an elastic bond (force-field default; Martini 3 uses 3)

So "an elastic network between all Ca atoms within 10 A at 1000 kJ/mol" is `-elastic -ef 1000 -eu 1.0`: the cutoff
is the upper bound, not the lower one, and the unit is the nanometre the tool documents. The bead selection is left
to the force field, which is one backbone bead per residue -- a C-alpha -- and `-eu` is what decides the distance.
The residue separation is passed explicitly so the run's recorded value is the one the command used; Martini 3's
own force-field default is 3, and the tool falls back to 2 without one.

The protein's **position restraints** are the tool's `-p {none,all,backbone}`, default `none`; `-p backbone` writes
a `[ position_restraints ]` block for every backbone bead, guarded by `#ifdef POSRES` and reading the
`POSRES_FC` value the tool defines beside it. Verified against the installed tool (`martinize2 -h`, vermouth
0.15.0) and measured on a real structure: this version writes that block **inside the molecule's own `molecule_N.itp`**,
not a separate `posre.itp` -- so the restraints travel with the `cg/` tree every leg already declares as an input,
and the run's transient window is chosen by the mdp's `define = -DPOSRES`, never by which itp was produced.
"""
from pathlib import Path

FORCE_CONSTANT = 1000          # kJ/mol/nm^2, the force constant the request names
UPPER_BOUND_NM = 1.0           # 10 A, in the units the tool documents
#: Martini 3's own `res_min_dist`; the tool's fallback without a force-field value would be 2.
RESIDUE_SEPARATION = 3
#: The tool's position-restraint selection: `backbone` writes one restraint per backbone bead, under the
#: `#ifdef POSRES` the run's mdp defines. It is asked for on every build -- the block is inert without the define --
#: so the same command can serve a restrained and an unrestrained run, and the setting chooses the window rather than
#: the topology's shape.
POSITION_RESTRAINTS = 'backbone'
DEFAULT_FORCE_FIELD = 'martini3001'
#: The command name the tool answers to when no caller has resolved one. A stage script relies on this -- its PATH is
#: the one `execution/tools.search_path()` built, so whatever tool it finds there is the declared one -- while a caller
#: that has already resolved the executable (`execution/tools.tool_path`) hands that path in instead.
DEFAULT_EXECUTABLE = 'martinize2'
#: The name the tool is told to write its topology under, in the output directory it runs in. It is where
#: `[ molecules ]` -- the list the system topology has to reproduce -- comes from, so the builder of the command and
#: the reader of that list cannot name two different files.
TOPOLOGY_NAME = 'protein.top'


def martinize_command(protein_pdb, out_dir, *, executable=DEFAULT_EXECUTABLE, force_field=DEFAULT_FORCE_FIELD,
                      force_constant=FORCE_CONSTANT, upper_bound_nm=UPPER_BOUND_NM,
                      residue_separation=RESIDUE_SEPARATION,
                      structure_name='protein_cg.pdb', topology_name=TOPOLOGY_NAME):
    """The command that produces the CG protein and its topology from the atomistic structure.

    The executable is a parameter rather than a lookup: the stage resolves it through `execution/tools.py`, where a
    declared path is verified before use, and keeping it here would make this function untestable without GROMACS.
    The elastic network is always on and its three tunables are the run's settings; passing them here keeps the
    command's flags and the run's recorded values one statement.
    """
    pdb = Path(protein_pdb)
    if not pdb.is_file():
        raise ValueError(f'protein structure not found: {pdb}')
    if force_constant <= 0 or upper_bound_nm <= 0:
        raise ValueError('the elastic network needs a positive force constant and cutoff')
    if isinstance(residue_separation, bool) or not isinstance(residue_separation, int) or residue_separation < 0:
        raise ValueError('the elastic network residue separation must be a non-negative whole number')
    out = Path(out_dir)
    return [executable, '-f', str(pdb), '-x', str(out / structure_name), '-o', str(out / topology_name),
            '-ff', force_field, '-elastic', '-ef', str(force_constant), '-eu', str(upper_bound_nm),
            '-ermd', str(residue_separation),
            # Generated on every build, so the run's optional POSRES window is a property of the mdp alone.
            '-p', POSITION_RESTRAINTS]
