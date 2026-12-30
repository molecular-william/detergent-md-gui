"""Versioned single-solute CHARMM AA protocol, independent of CG tooling."""
import hashlib
import json
import subprocess
from pathlib import Path

from ... import files
from ...models.molecules import aa as aa_molecules
from .. import devices, forcefields, protocol, run_inputs, tools
from ..environment import environment, probe_tool, recorded_environment
from ..mdp import write_mdp
from ..stages import Stage, stage_tables
from . import aa_box, aa_vsites
from .aa_settings import (  # noqa: F401  (re-exported: existing callers import them from aa)
    _AA_COUPLING_DEFAULTS,
    _DURATION_SETTING,
    _STAGE_SETTING,
    AA_BAROSTATS,
    AA_PRESSURE_TYPES,
    AA_THERMOSTATS,
    CHOICE_SPECS,
    DEFAULTS,
    DRAFT_DURATIONS,
    LONG_DURATIONS,
    MDP_PROFILES,
    PME_SETTINGS,
    PROFILES,
    SETTING_SPECS,
    VERSION,
    _shared_cutoffs,
    mdp_values,
    normalize_settings,
    stage_defaults,
    validate_profile,
)


def gpu_flags(settings):
    """The device choice and the nonbonded offload, from the setting.

    One index, not a list: `-gpu_id 0,1` would spread ranks across devices and is a follow-up, so today the
    run names one device and the panel says when several ranks share it. `0` is the default rather than
    `auto`, and deliberately: `auto` would let GROMACS pick a different device than every existing run used,
    and the point of the setting is to make the device visible and choosable, not to move the work silently.

    A host that reports no device produces no flag at all: there is no index to name and nothing to offload, so
    every generated command keeps GROMACS' own CPU default instead of asking for a GPU that is not there.
    """
    if not devices.present():
        return ''
    choice = settings.get('mdrun_gpu')
    index = 0 if choice in (None, '') else int(choice)
    if index < 0:
        raise ValueError('mdrun_gpu must be a device index of 0 or more')
    return f'-gpu_id {index} -nb gpu -pin on'


_flavour_cache = {}


def gromacs_flavour(binary=None, *, report=None):
    """Which mdrun this build is: 'mpi', 'thread-mpi' or 'unknown'.

    GROMACS prints its own configuration, so this asks the binary rather than assuming from the host: an MPI
    build takes ranks as separate processes under mpirun, a thread-MPI build takes them inside one process with
    -ntmpi -- and passing -ntmpi to an MPI build aborts mdrun before the first step. The probe asks the same
    declared binary the stage subprocesses will run (workspace/config/tools.json through `tools.tool_path`), not whichever
    `gmx` happens to be on the dashboard process's own PATH. The probe is cached by the resolved binary path and
    mtime, so a run's stages do not each spawn it.
    """
    key = None
    if report is None:
        resolved = binary or tools.tool_path('gmx')
        if not resolved:
            return 'unknown'
        try:
            info = Path(resolved).stat()
            key = (str(Path(resolved).resolve()), info.st_mtime_ns, info.st_size)
        except OSError:
            key = (str(resolved), None)
        cached = _flavour_cache.get(key)
        if cached is not None:
            return cached
        try:
            result = subprocess.run([resolved, '--version'], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            return 'unknown'
        text = result.stdout + result.stderr
    else:
        text = str(report)
    # A thread-MPI build reports its library as `thread_mpi`; an MPI build reports `MPI`. Read the value on the
    # `MPI library` line rather than any mention of thread-MPI elsewhere in the report.
    library = next((line.split(':', 1)[1].strip() for line in text.splitlines()
                    if line.strip().startswith('MPI library:')), '')
    if library == 'thread_mpi': flavour = 'thread-mpi'
    elif library: flavour = 'mpi'
    elif 'thread MPI' in text: flavour = 'thread-mpi'
    else: flavour = 'unknown'
    if key is not None:
        _flavour_cache[key] = flavour
    return flavour


def mdrun_launch(settings, flavour=None, *, pme=True):
    """The mdrun launcher and its thread flags, from the stage settings.

    Two levers, and on this host only one of them is the second one people expect. `-ntomp` sets OpenMP
    threads per rank and is valid for every build. `-ntmpi` sets thread-MPI ranks and is invalid here:
    /usr/local/gromacs/2026.3/bin/gmx is a symlink to gmx_mpi, so mdrun aborts with "Setting the number of
    thread-MPI ranks is only supported with thread-MPI". A thread-MPI build therefore gets `-ntmpi <ranks>`
    always, including the default single rank; an MPI build instead takes its ranks as separate processes under
    mpirun and never gets `-ntmpi`. Ranks and threads multiply, so the two together are the CPU budget and are
    checked against the machine rather than left to mdrun to discover.

    Sizes are honest about scale: a small solute box saturates well before a machine of this size, so more
    ranks is not automatically faster. The settings exist so the number can be measured rather than assumed.

    `pme=False` is the policy for a stage whose MDPs do not use PME electrostatics: the PME and FFT schemes are
    read and validated, a scheme that names a device is refused because there is no PME to place, and neither flag
    is ever emitted. GROMACS refuses PME on the GPU for a system that does not use PME at all (run 6ed68979edf0 died
    that way), so the setting is not merely useless on a CG run.
    """
    import os
    cores = os.cpu_count() or 1
    ranks = int(settings.get('mdrun_ranks') or 1)
    threads = int(settings.get('mdrun_ntomp') or 8)
    if ranks < 1 or threads < 1:
        raise ValueError('mdrun ranks and threads must be positive')
    if ranks * threads > cores:
        raise ValueError(f'mdrun would use {ranks * threads} CPU slots for {cores} cores; '
                         'lower mdrun_ranks or mdrun_ntomp')
    build = flavour or gromacs_flavour()
    if build == 'thread-mpi':
        # Ranks live inside one process here, so -ntmpi is the flag and mpirun does not exist to use. It is
        # always written, including the default single rank, so the command states the rank count explicitly.
        prefix, rank_flags = '', f'-ntmpi {ranks} '
    elif ranks > 1:
        # An MPI build (and an unprobed one, which is what this adapter always assumed) takes the ranks as
        # separate processes. 'unknown' keeps that behaviour and shows up in the manifest.
        prefix, rank_flags = f'mpirun -np {ranks} ', ''
    else:
        prefix, rank_flags = '', ''
    # 'auto' emits nothing, so a run that does not touch these settings produces exactly the command it
    # produced before they existed, and a GPU execution profile keeps its own flags.
    pmefft = str(settings.get('mdrun_pmefft') or 'auto')
    if pmefft not in CHOICE_SPECS['mdrun_pmefft'][1]:
        raise ValueError(f'mdrun_pmefft must be one of {", ".join(CHOICE_SPECS["mdrun_pmefft"][1])}')
    if pmefft == 'gpu' and not devices.present():
        raise ValueError('mdrun_pmefft gpu needs a GPU on this host')
    if not pme and pmefft != 'auto':
        raise ValueError('this stage does not use PME electrostatics, so it has no PME to place on a GPU: '
                         'mdrun_pmefft must stay auto')
    scheme = ''
    for key, flag in (('mdrun_nb', '-nb'), ('mdrun_pme', '-pme')):
        choice = str(settings.get(key) or 'auto')
        if choice not in CHOICE_SPECS[key][1]:
            raise ValueError(f'{key} must be one of {", ".join(CHOICE_SPECS[key][1])}')
        # A scheme that asks for a device is refused on a host that reports none, before a command is written:
        # the route no longer offers the option, but an old job retried here would still carry it in its settings.
        if choice == 'gpu' and not devices.present():
            raise ValueError(f'{key} gpu needs a GPU on this host')
        if key == 'mdrun_pme' and not pme:
            if choice == 'gpu':
                raise ValueError('this stage does not use PME electrostatics, so it has no PME to place on a '
                                 'GPU: GROMACS refuses PME-on-GPU for a system that does not use PME')
            continue
        if key == 'mdrun_pme' and choice == 'gpu' and str(settings.get('mdrun_nb') or 'auto') != 'gpu':
            raise ValueError('mdrun_pme gpu needs mdrun_nb gpu: GROMACS runs PME on the GPU only when the '
                             'nonbonded scheme is on the GPU too')
        if key == 'mdrun_pme' and choice == 'cpu' and pmefft == 'gpu':
            raise ValueError('mdrun_pmefft gpu needs the PME scheme on the GPU')
        if choice != 'auto':
            scheme += f' {flag} {choice}'
    # The FFT scheme is named once, after the PME scheme it belongs to: a named one is the run's choice, and `auto`
    # keeps the scheme the GPU-PME bracket has always asked for.
    if pme and pmefft != 'auto':
        scheme += f' -pmefft {pmefft}'
    elif pme and str(settings.get('mdrun_pme') or 'auto') == 'gpu':
        scheme += ' -pmefft gpu'
    return prefix, f'{rank_flags}-ntomp {threads}{scheme}'


def _without_flag(tokens, flag):
    """`tokens` with `flag` and the value after it removed: a scheme replaces a flag, never appends a second."""
    kept, skip = [], False
    for token in tokens:
        if skip:
            skip = False
            continue
        if token == flag:
            skip = True
            continue
        kept.append(token)
    return kept


def mdrun_command_flags(settings, stage, flavour=None, *, pme=True, pinoffset=None):
    """The launcher and the whole flag set for one mdrun command.

    `pinoffset` is the run's allocated starting logical core in GROMACS' core-major numbering (`coordination`
    assigns it so concurrent runs do not pin to the same cores). Zero is GROMACS' own default, so it is omitted
    and a lone run's command is unchanged; a positive offset adds `-pinoffset` beside `-pin on`.

    One place decides the budget and the schemes, so a generated command and a stage script cannot disagree.
    A minimisation keeps PME on the CPU and every other stage may put it on the GPU, which is the bracket the AA
    stages have always used. `pme=False` is the policy for a stage whose MDPs do not use PME electrostatics:
    the bracket adds no PME or FFT flag and `mdrun_launch` emits neither, because the system has no PME to compute
    (GROMACS refuses PME-on-GPU for it) and a flag in the recorded command that cannot act is a wrong record.

    A stage setting *replaces* the bracket flag it names rather than being appended after it: emitting both would
    leave GROMACS to use whichever came last, which would not be what the setting says. With every scheme on 'auto'
    the result is byte-for-byte the command these stages produced before the settings existed.

    **A minimisation (`stage='em'`) ignores the scheme and checkpoint choices.** The New run form's Other run
    options describe the equilibration and production legs; a minimisation runs with all five schemes on `auto` (the
    profile's own bracket) and emits no `-cpt`, so a scheme chosen for dynamics cannot reach the first leg. The
    thread, rank and device budget still applies -- that is how the leg executes, not what physics it runs.
    `stage='equilibration'` is the same em bracket with the run's choices applied: the CG-style scripts run their
    equilibration and production legs through it while leaving PME on the CPU.
    """
    minimisation = stage == 'em'
    if minimisation:
        # Force the five choices to auto in one copy rather than testing for them in five places; `mdrun_gpu` is
        # untouched, so the device bracket below still names the run's device.
        settings = {**settings, 'mdrun_nb': 'auto', 'mdrun_pme': 'auto', 'mdrun_pmefft': 'auto',
                    'mdrun_update': 'auto', 'mdrun_tunepme': 'auto'}
    launcher, thread_flags = mdrun_launch(settings, flavour, pme=pme)
    # The device is read here, from the setting, and nowhere else: the constants above are the default the
    # scripts' own fallbacks state, not a second opinion about which device this run uses. A host with no GPU
    # gets no device and no offload flag -- not even the PME pair the dynamics bracket has always added -- and a
    # non-PME stage never gets that pair at all.
    device_flags = gpu_flags(settings)
    gpu_pme = pme and stage not in ('em', 'equilibration') and bool(device_flags)
    bracket = (f'{device_flags} -pme gpu -pmefft gpu' if gpu_pme else device_flags)
    tokens = bracket.split()
    for key, flag in (('mdrun_nb', '-nb'), ('mdrun_pme', '-pme')):
        if str(settings.get(key) or 'auto') != 'auto':
            tokens = _without_flag(tokens, flag)
    pmefft = str(settings.get('mdrun_pmefft') or 'auto')
    if pme and (pmefft != 'auto' or str(settings.get('mdrun_pme') or 'auto') != 'auto'):
        # A named PME scheme owns both of its flags: the FFT flag belongs to a GPU PME and goes with it, and a named
        # FFT scheme is emitted by `mdrun_launch`. Leaving the bracket's copy would emit two values for one option.
        tokens = _without_flag(tokens, '-pmefft')
    # The checkpoint cadence is a run setting with no default: a run that names none emits nothing, so GROMACS'
    # own 15 minutes stands and the command is the one every earlier run produced, byte for byte.
    flags = f'{thread_flags} {" ".join(tokens)}'.strip()
    if pinoffset:
        offset = int(pinoffset)
        if offset < 0:
            raise ValueError('cpu pin offset must not be negative')
        flags += f' -pinoffset {offset}'
    update = str(settings.get('mdrun_update') or 'auto')
    if update not in CHOICE_SPECS['mdrun_update'][1]:
        raise ValueError(f'mdrun_update must be one of {", ".join(CHOICE_SPECS["mdrun_update"][1])}')
    if update == 'gpu' and not devices.present():
        raise ValueError('mdrun_update gpu needs a GPU on this host')
    if update != 'auto':
        flags += f' -update {update}'
    tunepme = str(settings.get('mdrun_tunepme') or 'auto')
    if tunepme not in CHOICE_SPECS['mdrun_tunepme'][1]:
        raise ValueError(f'mdrun_tunepme must be one of {", ".join(CHOICE_SPECS["mdrun_tunepme"][1])}')
    if tunepme == 'on':
        flags += ' -tunepme'
    elif tunepme == 'off':
        flags += ' -notunepme'
    cpt = settings.get('mdrun_cpt')
    if cpt is not None and not minimisation:
        minutes = float(cpt)
        if minutes != int(minutes) or not 1 <= minutes <= 100000:
            raise ValueError('mdrun_cpt must be a whole number of minutes between 1 and 100000')
        flags += f' -cpt {int(minutes)}'
    # The progress line's cadence. Emitted only when the run names it, exactly like the checkpoint cadence, and on
    # minimisation too: GROMACS prints no wall-clock line there, so the flag is inert rather than wrong.
    stepout = settings.get('mdrun_stepout')
    if stepout is not None:
        steps = float(stepout)
        if steps != int(steps) or not 1 <= steps <= 1000000:
            raise ValueError('mdrun_stepout must be a whole number of steps between 1 and 1000000')
        flags += f' -stepout {int(steps)}'
    return launcher, flags


STAGE_DEFS = (
    Stage('AA solvation', '01_solvation/run.sh',
          ('../common/molecule/molecule.gro', 'system.top'),
          ('system.gro', 'system.top')),
    Stage('AA neutralization', '02_ions/run.sh',
          ('../01_solvation/system.gro', '../01_solvation/system.top'),
          ('system.gro', 'system.top')),
    Stage('AA minimization', '03_minimization/run.sh',
          ('../02_ions/system.gro', '../02_ions/system.top', 'run.mdp'),
          ('run.gro', 'run.tpr', 'run.edr', 'run.log')),
    Stage('AA NVT equilibration', '04_nvt/run.sh',
          ('../03_minimization/run.gro', '../03_minimization/system.top', 'run.mdp'),
          ('run.gro', 'run.tpr', 'run.edr', 'run.log', 'run.cpt', 'run.xtc'),
          checkpoint='run.cpt'),
    Stage('AA NPT equilibration', '05_npt/run.sh',
          ('../04_nvt/run.gro', '../04_nvt/system.top', 'run.mdp', '../04_nvt/run.cpt'),
          ('run.gro', 'run.tpr', 'run.edr', 'run.log', 'run.cpt', 'run.xtc'),
          checkpoint='run.cpt'),
    Stage('AA NPT production', '06_production/run.sh',
          ('../05_npt/run.gro', '../05_npt/system.top', 'run.mdp', '../05_npt/run.cpt'),
          ('run.gro', 'run.tpr', 'run.edr', 'run.log', 'run.cpt', 'run.xtc'),
          checkpoint='run.cpt'),
    Stage('AA reference publication', '07_reference/run.sh',
          ('../06_production/run.xtc', '../06_production/run.tpr', '../06_production/run.gro'),
          ('lig.gro', 'lig.xtc', 'lig.tpr', 'reference.json')),
)

STAGES, REQUIRED_INPUTS, REQUIRED_OUTPUTS = stage_tables(STAGE_DEFS)


def tool_metadata():
    return tools.record_versions('gmx', env=environment(),
                                 missing=lambda name: ValueError('GROMACS executable is unavailable'))


def readiness(molecule_root,molecule_id,family=None):
    checks=[];blockers=[]
    try:
        selected=aa_molecules.selection(molecule_root,molecule_id,run_type='aa_only',family=family)
        selected_metadata=selected['metadata']
        caveats=[str(caveat) for caveat in (selected_metadata.get('caveats') or [])] if isinstance(selected_metadata,dict) else []
        detail='Input consistency checked; GROMACS verifies parameter resolution before MD.'
        # A caveat is stated where the run is configured rather than buried in a comment: it does not block the
        # run, and a reader deciding whether to trust the result needs to see it beside the readiness verdict.
        if caveats:detail+=' Caveat: '+' '.join(caveats)
        checks.append({'label':'AA molecule','path':selected['path'],'ready':True,'detail':detail})
    except (ValueError,OSError) as exc:blockers.append(str(exc))
    executable=tools.tool_path('gmx')
    ok,detail=probe_tool(executable) if executable else (False,'Executable not found')
    checks.append({'label':'GROMACS','path':executable or 'gmx','ready':ok,'detail':detail})
    if not ok:blockers.append('GROMACS: '+detail)
    available=[forcefields.entry(name) for name in forcefields.names()]
    missing=[ff.name for ff in available if not (ff.tree()/'forcefield.itp').is_file()]
    checks.append({'label':'Force fields','path':str(available[0].tree().parent),'ready':not missing,
                   'detail':('Available: '+', '.join(ff.name for ff in available)) if not missing
                             else 'Missing a force-field tree: '+', '.join(missing)})
    if missing:blockers.append('Force-field tree missing: '+', '.join(missing))

    declared_checks,declared_blockers=tools.declared_tool_checks()
    checks.extend(declared_checks);blockers.extend(declared_blockers)
    return {'ready':not blockers,'checks':checks,'blockers':blockers,'scientifically_validated':False}




def _validate_vsite_grompp(stage, coordinates, settings):
    """Run grompp on the generated topology before the run is published; its refusal is the prepare refusal."""
    gmx = tools.tool_path('gmx')
    if gmx is None:
        raise ValueError('virtual sites: gmx is not available to validate the generated topology')
    mdp = stage / 'vsite-check.mdp'
    tpr = stage / 'vsite-check.tpr'
    boxed = stage / 'vsite-check.gro'
    write_mdp('aa-em-v1', mdp, mdp_values(settings, 'aa-em-v1'))
    try:
        editconf = subprocess.run([gmx, 'editconf', '-f', str(Path(coordinates).resolve()), '-o', boxed.name,
                                   *aa_box.editconf_arguments(settings['box_nm'], settings.get('box_shape', aa_box.DEFAULT_SHAPE)).split()],
                                  cwd=stage, capture_output=True, text=True)
        if editconf.returncode != 0:
            raise ValueError('virtual sites: editconf refused the generated coordinates: '
                             + ' / '.join(editconf.stderr.splitlines()[-4:]))
        result = subprocess.run([gmx, 'grompp', '-f', mdp.name, '-c', boxed.name,
                                 '-p', 'system.top', '-o', tpr.name],
                                cwd=stage, capture_output=True, text=True)
    finally:
        mdp.unlink(missing_ok=True)
        tpr.unlink(missing_ok=True)
        boxed.unlink(missing_ok=True)
        (stage / 'mdout.mdp').unlink(missing_ok=True)
    if result.returncode != 0:
        tail = [line for line in (result.stdout + result.stderr).splitlines()
                if 'Authorization required' not in line and 'hwloc/' not in line]
        raise ValueError('virtual sites: grompp refused the generated topology: ' + ' / '.join(tail[-30:]))


def _grompp_warning_budget(settings, stage):
    """The warning budget for one generated AA dynamics stage.

    GROMACS prints one warning for Berendsen temperature coupling and another for Berendsen pressure coupling. Both
    are supported choices in this protocol, so a run that selects them grants exactly those warnings on the stage
    where they are selected -- one, or two when a stage such as NPT selects both. Any other warning remains fatal,
    which is why the budget is zero unless the run itself asked for Berendsen.
    """
    couplings = (settings.get(f'aa_{stage}_tcoupl'), settings.get(f'aa_{stage}_pcoupl'))
    return sum(coupling == 'Berendsen' for coupling in couplings)


def prepare_run(run_dir,molecule_root,molecule_snapshot,settings=None):
    run_dir=Path(run_dir); settings=normalize_settings(settings)
    # The device is checked against the ones this host reports, before anything is written: a run that named a
    # device that is not there would otherwise be refused by mdrun three stages in. A host that reports none is
    # not a refusal -- see `devices.require`.
    devices.require(settings['mdrun_gpu'])
    aa_molecules.verify_selection(molecule_root,molecule_snapshot)
    stages=run_dir/'stages'; stages.mkdir()
    common=stages/'common'; common.mkdir(); molecule=common/'molecule'; molecule.mkdir()
    # The store is the molecule's own version directory: the run names its files and reads them where they live
    # instead of carrying a second copy.
    molecule_root=Path(molecule_root).resolve(); source=aa_molecules.selected_folder(molecule_root,molecule_snapshot)
    # Preserve original filenames/includes; normalize only the run-local entry points.
    inputs=molecule_snapshot.get('inputs', {'topology':'molecule.itp', 'coordinates':'molecule.gro', 'coordinate_format':'gro'})
    preparation={'source_inputs':inputs, 'coordinate_conversion':None}
    raw = inputs.get('source') == 'cgenff'
    ff=forcefields.entry(settings['force_field']); tree=ff.tree()
    if any(p.is_symlink() for p in tree.rglob('*')):raise ValueError('Force-field symlinks are unsupported')
    if raw:
        # A raw CGenFF folder has no stored ITP: prepare converts it once into run-local generated data, using the
        # run's selected force-field tree. The source files in molecules/ stay untouched and are referenced below.
        converted = aa_molecules.materialize_cgenff(source, inputs, force_field=settings['force_field'])
        (molecule/'molecule.itp').write_text(converted.itp)
        (molecule/'molecule.gro').write_text(aa_molecules.pdb_gro(converted.pdb))
        stored_topology=(molecule/'molecule.itp').resolve()
        preparation['topology_include']='generated by cgenff_charmm2gmx'
        preparation['coordinate_conversion']={
            'method':'cgenff_charmm2gmx + aa_molecules.pdb_gro', 'version':1,
            'source':inputs['molecule'], 'output':'molecule.gro',
            'units':'angstrom to nm; original atom order'}
        preparation['cgenff']={
            'stream':inputs['stream'], 'molecule':inputs['molecule'],
            'residue':converted.residue, 'force_field':converted.force_field,
            'stream_version':converted.stream_version, 'converter':converted.converter,
            'itp_sha256':hashlib.sha256(converted.itp.encode()).hexdigest(),
            'prm_sha256':hashlib.sha256(converted.prm.encode()).hexdigest(),
            'pdb_sha256':hashlib.sha256(converted.pdb.encode()).hexdigest()}
    else:
        # `molecule.itp` is a generated shim: one include, spelled absolute because the stored topology is referenced
        # in place. Its own relative includes resolve against the store, which is where those files are.
        stored_topology=(source/inputs['topology']).resolve()
        (molecule/'molecule.itp').write_text('#include "'+str(stored_topology)+'"\n')
        preparation['topology_include']=str(stored_topology)
    if not raw:
        if inputs['coordinate_format']=='pdb':
            (molecule/'molecule.gro').write_text(aa_molecules.pdb_gro((source/inputs['coordinates']).read_text()))
            preparation['coordinate_conversion']={'method':'aa_molecules.pdb_gro', 'version':1,
                                                  'source':inputs['coordinates'], 'output':'molecule.gro',
                                                  'units':'angstrom to nm; original atom order'}
        else:
            (molecule/'molecule.gro').write_bytes((source/inputs['coordinates']).read_bytes())
    preparation['prepared_gro_sha256']=files.sha256(molecule/'molecule.gro')
    # A box that cannot hold the solute is refused here, before any stage is written, rather than discovered as a
    # solute interacting with its own periodic image three stages later.
    aa_box.check_fit(molecule_snapshot['metadata']['name'], aa_box.read_coordinates(molecule/'molecule.gro'),
                     settings['box_nm'])
    # The box also has to be big enough for the run's own cut-offs, which is a different requirement from holding
    # the solute: the two failures look nothing alike and only one of them is obvious. The queue route checks this
    # too; this is the second look, at the box that was actually built.
    aa_box.check_cutoffs(settings['box_nm'], max(_shared_cutoffs(settings).values()))
    vsite_result = None
    if settings.get('vsite', 'none') != 'none':
        try:
            vsite_result = aa_vsites.build(source_topology=stored_topology,
                                           coordinates=molecule/'molecule.gro',
                                           force_field=tree, water=Path(ff.water_file).stem,
                                           residue=molecule_snapshot['metadata']['molecule_type'],
                                           choice=settings['vsite'])
            record = aa_vsites.write_artifacts(
                vsite_result, molecule, source=str(stored_topology), settings=settings)
        except aa_vsites.VsiteBuildError as exc:
            raise ValueError(f'virtual sites ({settings["vsite"]}): {exc}') from exc
        preparation['vsite'] = record
        preparation['topology_include'] = 'generated by pdb2gmx -vsite'
        preparation['vsite']['method'] = 'pdb2gmx + MkVsites'
        preparation['prepared_gro_sha256'] = files.sha256(molecule/'molecule.gro')
        aa_box.check_fit(molecule_snapshot['metadata']['name'], aa_box.read_coordinates(molecule/'molecule.gro'),
                         settings['box_nm'])
    # What already existed when prepare ran is named, by path and digest, rather than copied: the force-field tree and
    # each molecule file. The molecule's repo root is the folder the store folder sits in, so a run prepared from
    # `molecules/<id>/` records `molecules/<id>/<file>` against the repository.
    force_field_entry=run_inputs.published_tree('force_field', tree, label=ff.label)
    force_field_path=run_inputs.resolve(force_field_entry)
    # The files this selection reads, by name: its inputs and the includes its topology pulls in.
    if raw:
        recorded = [inputs['stream'], inputs['molecule'],
                    *(['metadata.json'] if (source/'metadata.json').is_file() else [])]
    else:
        recorded = [
            *sorted(aa_molecules.topology_tree(source, inputs['topology'])[1]),
            inputs['coordinates'],
            *(['metadata.json'] if (source/'metadata.json').is_file() else [])]
    references=[force_field_entry, *[
        run_inputs.published('molecule', source/relative,
                             label=f'{molecule_snapshot["path"].removeprefix("molecules/")}/{relative}',
                             repo_root=molecule_root.parent)
        for relative in recorded]]
    caveats=[str(caveat) for caveat in (molecule_snapshot['metadata'].get('caveats') or [])]
    context={'protocol_version':VERSION,'settings':settings,'molecule_snapshot':molecule_snapshot,
             'input_preparation':preparation,'force_field':ff.name,'force_field_directory':tree.name,
             'caveats':caveats,
             # Where the referenced sources are, so the publication can hash them without a copy in the run. Absolute
             # because the module that reads them runs with a stage directory as its working directory, so the record
             # must not depend on the working directory it is read from.
             'force_field_path':str(force_field_path),
             'molecule_directory':str(source),
             'force_field_sha256':files.hashes(tree),'scientifically_validated':False}
    files.atomic_json(common/'context.json',context)
    n = vsite_result.atom_count if vsite_result is not None else molecule_snapshot['atom_count']
    charge = round(vsite_result.charge if vsite_result is not None else molecule_snapshot['metadata']['net_charge'])
    from ...analysis.runs.references import index_group
    (common/'solute.ndx').write_text(index_group('Solute',1,n+1))
    # The force field is referenced, never copied, and every later stage copies this topology forward into its own
    # directory -- so its includes are absolute. They keep resolving from any stage directory and from the mirrored
    # copy in `inputs/`. The molecule shim is run-local and stays relative; it is generated data like the rest.
    vsite_includes = ''.join(
        f'#include "../common/molecule/{name}"\n' for name in ('atomtypes.itp', 'constrainttypes.itp')
        if vsite_result is not None and (
            (name == 'atomtypes.itp' and vsite_result.atomtypes_rows)
            or (name == 'constrainttypes.itp' and vsite_result.constrainttypes_rows)))
    top=(f'#include "{force_field_path / "forcefield.itp"}"\n{vsite_includes}'
         f'#include "../common/molecule/molecule.itp"\n'
         f'#include "{force_field_path / ff.water_file}"\n#include "{force_field_path / "ions.itp"}"\n\n'
         f'[ system ]\nSingle solute in water\n[ molecules ]\n{molecule_snapshot["metadata"]["molecule_type"]} 1\n')
    salt_molar = settings.get('salt_molar') or 0.0
    scripts=[f'''gmx editconf -f ../common/molecule/molecule.gro {aa_box.editconf_arguments(settings['box_nm'], settings.get('box_shape', aa_box.DEFAULT_SHAPE))} -o boxed.gro
gmx grompp -f run.mdp -c boxed.gro -p system.top -o input-check.tpr
gmx solvate -cp boxed.gro -cs spc216.gro -p system.top -o system.gro
''','''cp ../01_solvation/system.top system.top
cp ../01_solvation/system.gro system.gro
gmx grompp -f run.mdp -c system.gro -p system.top -o ions.tpr
''']
    if charge or salt_molar:
        concentration = f' -conc {salt_molar:g}' if salt_molar else ''
        scripts[1]+=f'''"$PYTHON" -m dashboard.analysis.runs.references solvent-index system.gro {n}
printf '{ff.water_molecule}\\n' | gmx genion -s ions.tpr -o neutral.gro -p system.top -n solvent.ndx -pname {ff.cation} -nname {ff.anion} -neutral{concentration} -seed {settings['aa_seed']}
mv neutral.gro system.gro
'''
    scripts[1]+='"$PYTHON" -m dashboard.analysis.runs.references counts system.top ../common/context.json\n'
    # Asked once for the whole run rather than once per stage: the build flavour is a property of the binary,
    # and on this host `gmx --version` costs 1.3 s, so four per-stage probes were 5.3 s of prepare_run's 5.4 s.
    flavour = gromacs_flavour()
    for i,kind in enumerate(('em','nvt','npt','production'),2):
        prev=Path(STAGES[i-1][1]).parent.as_posix(); coord='system.gro' if i==2 else 'run.gro'
        checkpoint=f' -t ../{prev}/run.cpt' if i>=4 else ''
        launcher, mdrun_flags = mdrun_command_flags(settings, kind, flavour)
        # `mdrun_command_flags` decides the rank flag from the probed build: thread-MPI builds state `-ntmpi
        # <ranks>` always (default 1), while this host's MPI-only gmx_mpi gets none and uses `-ntomp` alone or
        # `mpirun -np` for multiple ranks. Passing -ntmpi to gmx_mpi aborts mdrun before the first step.
        # A continue re-enters one stage with MDRUN_CONTINUE naming that stage's final checkpoint (`run.cpt`); the
        # leg then skips `grompp` and appends to the trajectory it already wrote. Without that variable the script
        # takes the same branch it always did, so an ordinary run's commands do not move.
        #
        # The executor supplies the flags at stage start, because only then does the coordinator know which CPU
        # block (`-pinoffset`) the run owns. The prepare-time text stays as the fallback for a script run outside
        # the executor; an ordinary lone run's fallback is the same command it always was.
        bracket = 'MDRUN_FLAGS_AUTO' if kind == 'em' else 'MDRUN_FLAGS_PME'
        launcher_env = f'${{MDRUN_LAUNCHER:-{launcher}}}'
        flags_env = f'${{{bracket}:-{mdrun_flags}}}'
        budget = _grompp_warning_budget(settings, kind)
        maxwarn = f' -maxwarn {budget}' if budget else ''
        grompp = f'gmx grompp -f run.mdp -c ../{prev}/{coord}{checkpoint} -p system.top -o run.tpr{maxwarn}'
        mdrun = f'{launcher_env}gmx mdrun -deffnm run {flags_env} -v'
        continuation = ('if [ -n "${MDRUN_CONTINUE:-}" ] && [ "$MDRUN_CONTINUE" -ef "$(pwd -P)/run.cpt" ]; then\n'
                        f'  {launcher_env}gmx mdrun -deffnm run -cpi "$MDRUN_CONTINUE" -append {flags_env} -v\n'
                        'else\n'
                        f'  {grompp}\n  {mdrun}\n'
                        'fi\n')
        scripts.append(f'cp ../{prev}/system.top system.top\n'
                       + (f'{grompp}\n{mdrun}\n' if kind == 'em' else continuation))
    scripts.append('''printf 'Solute\\nSolute\\n' | gmx trjconv -f ../06_production/run.xtc -s ../06_production/run.tpr -n ../common/solute.ndx -pbc mol -center -o lig.xtc
printf 'Solute\\n' | gmx trjconv -f ../06_production/run.xtc -s ../06_production/run.tpr -n ../common/solute.ndx -dump 0 -o lig.gro
printf 'Solute\\n' | gmx convert-tpr -s ../06_production/run.tpr -n ../common/solute.ndx -o lig.tpr
printf 'Temperature\\nPressure\\nDensity\\nPotential\\nTotal-Energy\\n0\\n' | gmx energy -f ../06_production/run.edr -o diagnostics.xvg
"$PYTHON" -m dashboard.analysis.runs.references publish ..
''')
    mdp_profiles={}
    for i,((_,relative),script) in enumerate(zip(STAGES,scripts)):
        target=stages/relative;target.parent.mkdir();target.write_text('#!/bin/bash\nset -euxo pipefail\n'+script)
        if i<len(MDP_PROFILES):
            profile=MDP_PROFILES[i]
            write_mdp(profile,target.parent/'run.mdp',mdp_values(settings,profile))
            mdp_profiles[f'{target.parent.relative_to(stages).as_posix()}/run.mdp']=profile
    (stages/'01_solvation/system.top').write_text(top)
    if vsite_result is not None:
        _validate_vsite_grompp(stages/'01_solvation', molecule/'molecule.gro', settings)
        record = json.loads((molecule/'vsite.json').read_text())
        record['validation'] = {'grompp': 'ok'}
        files.atomic_json(molecule/'vsite.json', record)
        preparation['vsite']['validation'] = {'grompp': 'ok'}
        files.atomic_json(common/'context.json', context)
    # `finish_prepared_run` mirrors the generated data into `inputs/` and writes the manifest naming the referenced
    # sources. What is copied is only what prepare synthesized: the tree and the molecule files stay where they live.
    # The helper modules are executed from the repository as package modules through `"$PYTHON" -m`, so the run records
    # their paths and digests instead of carrying a copy that could drift from the tree that supports it.
    modules={'aa_references': 'dashboard/analysis/runs/references.py',
             'aa_molecules': 'dashboard/models/molecules/aa.py',
             'files': 'dashboard/files.py'}
    if raw:
        modules['cgenff_conversion'] = 'dashboard/models/molecules/cgenff.py'
    protocol.finish_prepared_run(
        run_dir, stages, metadata=dict(context, run_type='aa_only', workflow_version=VERSION,
                                       mdp_profiles=mdp_profiles),
        tools=tool_metadata(), plan=[name for name,_ in STAGES],
        environment=recorded_environment(), references=references,
        modules=modules)


def _protocol_stage_contract(metadata):
    """AA stages carry no run-specific placeholders, so metadata is unused."""
    return STAGES, REQUIRED_INPUTS, REQUIRED_OUTPUTS


def _protocol_stages(metadata):
    """AA stages name no molecule-specific script, so metadata is unused."""
    return tuple(STAGE_DEFS)


def _protocol_readiness(metadata):
    molecule_id = metadata.get('molecule_id')
    if not molecule_id:
        return protocol.blocked('molecule_id is required to check an AA-only run')
    return readiness(metadata.get('molecule_root'), molecule_id, metadata.get('molecule_family'))


def _protocol_prepare(run_dir, metadata):
    prepare_run(run_dir, metadata['molecule_root'], metadata['molecule_snapshot'],
                metadata.get('settings'))


PROTOCOL = protocol.Protocol(
    name='aa_only',
    stage_contract=_protocol_stage_contract,
    stages=_protocol_stages,
    settings_specs=lambda: devices.published_settings(SETTING_SPECS),
    stage_defaults=stage_defaults,
    normalize_settings=lambda settings=None, profile='standard': normalize_settings(settings, profile),
    readiness=_protocol_readiness,
    prepare=_protocol_prepare,
    choice_specs=lambda: devices.published_choices(CHOICE_SPECS),
)
