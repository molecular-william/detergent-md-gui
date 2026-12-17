"""`mdrun_gpu`: the device is a setting, and one builder is what writes it into every command.

The device was a literal in three places -- a module constant, the pdc stage scripts' fallbacks and the AA
reference / CG launcher scripts -- which meant a run could record one device and execute another. It is one
integer setting now, `0` by default, and `aa.mdrun_command_flags` is the only thing that turns it into `-gpu_id`.

Two claims carry the acceptance:

* **The default is byte-identical.** A run that never touches the setting produces exactly the command every run
  before it produced, so nothing moves silently.
* **A named device is the one that reaches the flag**, in both brackets, under either launcher flavour, for every
  run type that publishes the setting.
"""
import json
from pathlib import Path

import pytest
from dashboard.execution import devices
from dashboard.execution.adapters import aa, cg
from detergent_pdc.execution.adapters import pdc
from detergent_validation.execution.adapters import osmotic

from tests.harness.support import PROJECT_ROOT

MOLECULES = PROJECT_ROOT / 'molecules'
#: The command every AA stage produced before the setting existed, and what an untouched form still produces.
DEFAULT_BRACKET = '-gpu_id 0 -nb gpu -pin on'
DEFAULT_DYNAMICS = DEFAULT_BRACKET + ' -pme gpu -pmefft gpu'


@pytest.fixture(autouse=True)
def clean_cache(monkeypatch):
    """These tests describe a host with a GPU unless the test says otherwise; the probe is never the machine's."""
    devices.clear_cache()
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [{'index': 0, 'name': 'GPU'}])
    yield
    devices.clear_cache()


def two_devices(monkeypatch):
    """A host with two GPUs, recorded -- no test here needs one."""
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [
        {'index': 0, 'name': 'NVIDIA GeForce RTX 4090', 'memory_mib': 24564, 'uuid': 'GPU-aaaa'},
        {'index': 1, 'name': 'NVIDIA A100-SXM4-40GB', 'memory_mib': 40960, 'uuid': 'GPU-bbbb'}])


@pytest.mark.parametrize('flavour,rank_flags', [('mpi', ''), ('thread-mpi', '-ntmpi 1 ')])
def test_untouched_settings_produce_the_command_they_always_did(flavour, rank_flags):
    assert aa.mdrun_command_flags({}, 'em', flavour) == ('', f'{rank_flags}-ntomp 8 {DEFAULT_BRACKET}')
    assert aa.mdrun_command_flags({}, 'production', flavour) == ('', f'{rank_flags}-ntomp 8 {DEFAULT_DYNAMICS}')
    # An explicit 0 is the same request as no key at all.
    assert aa.mdrun_command_flags({'mdrun_gpu': 0}, 'production', flavour) == \
        ('', f'{rank_flags}-ntomp 8 {DEFAULT_DYNAMICS}')


@pytest.mark.parametrize('flavour', ['mpi', 'thread-mpi'])
def test_the_chosen_device_reaches_the_command_in_both_brackets(flavour):
    minimization = aa.mdrun_command_flags({'mdrun_gpu': 2}, 'em', flavour)[1]
    dynamics = aa.mdrun_command_flags({'mdrun_gpu': 2}, 'production', flavour)[1]
    assert ' -gpu_id 2 -nb gpu -pin on' in f' {minimization}'
    assert ' -gpu_id 2 -nb gpu -pin on -pme gpu -pmefft gpu' in f' {dynamics}'
    assert '-gpu_id 0' not in minimization and '-gpu_id 0' not in dynamics


def test_a_minimisation_ignores_the_runs_scheme_and_checkpoint_choices():
    """The Other run options describe the equilibration and production legs. A minimisation runs the profile's
    bracket with every scheme at auto and writes no checkpoint flag, so no choice made for dynamics reaches it."""
    chosen = {'mdrun_nb': 'cpu', 'mdrun_pme': 'cpu', 'mdrun_pmefft': 'cpu', 'mdrun_update': 'cpu',
              'mdrun_tunepme': 'off', 'mdrun_cpt': 5}
    minimisation = aa.mdrun_command_flags(chosen, 'em', 'mpi')[1]
    equilibration = aa.mdrun_command_flags(chosen, 'equilibration', 'mpi')[1]

    assert '-nb cpu' not in minimisation and '-pme' not in minimisation
    assert '-update' not in minimisation and 'tunepme' not in minimisation and '-cpt' not in minimisation
    # Auto means the profile's bracket -- the device's own offload stays -- not "no device".
    assert '-nb gpu' in minimisation and '-gpu_id 0' in minimisation

    # The equilibration/production bracket takes every one of them, and keeps PME on the CPU for the CG scripts.
    for flag in ('-nb cpu', '-pme cpu', '-pmefft cpu', '-update cpu', '-notunepme', '-cpt 5'):
        assert flag in equilibration, flag
    assert '-pme gpu' not in equilibration


def test_the_device_travels_with_the_ranks_that_share_it():
    """Several ranks still name one device -- the panel says so, and the flag says so."""
    launcher, flags = aa.mdrun_command_flags({'mdrun_gpu': 1, 'mdrun_ranks': 3, 'mdrun_ntomp': 4}, 'production', 'mpi')
    assert launcher == 'mpirun -np 3 '
    assert ' -gpu_id 1 ' in f' {flags}' and '-ntomp 4' in flags


def test_the_device_is_a_whole_index_defaulting_to_zero():
    assert aa.normalize_settings({})['mdrun_gpu'] == 0
    assert isinstance(aa.normalize_settings({})['mdrun_gpu'], int)
    assert aa.normalize_settings({'mdrun_gpu': '1'})['mdrun_gpu'] == 1
    with pytest.raises(ValueError, match='mdrun_gpu must be an integer'):
        aa.normalize_settings({'mdrun_gpu': 1.5})
    with pytest.raises(ValueError, match='mdrun_gpu must be between'):
        aa.normalize_settings({'mdrun_gpu': -1})


def test_every_run_type_that_runs_mdrun_publishes_the_device():
    for adapter in (aa.PROTOCOL, cg.PROTOCOL, pdc.PROTOCOL, osmotic.PROTOCOL):
        assert adapter.settings_specs()['mdrun_gpu'] == ('mdrun GPU device', 0, 64), adapter.name


def test_an_aa_cg_run_keeps_the_device_it_was_given():
    """The AA half's key is filtered out of an AA-to-CG build -- except the ones that are the run's own execution."""
    assert cg.run_settings({'mdrun_gpu': 1, 'aa_nvt_ps': 20, 'cg_seed': 7}) == {'mdrun_gpu': 1, 'cg_seed': 7}
    assert cg.normalize_settings({'mdrun_gpu': 1})['mdrun_gpu'] == 1


def test_the_cpu_budget_a_form_posts_is_the_runs_and_reaches_both_halves():
    """The budget belongs to the run, not to the reference it consumes.

    The dialect filter used to drop `mdrun_ntomp` and `mdrun_ranks` with the rest of the AA half's keys, so an AA-to-CG
    form asking for 16 threads ran the atomistic half at 8 while the panel showed 16 -- a control whose value no stage
    consumed. Kept here, they survive the filter and the one builder turns them into the command the stage runs; the
    reference's own recorded budget stays provenance, not an instruction.
    """
    kept = cg.run_settings({'mdrun_ntomp': 16, 'mdrun_ranks': 2, 'mdrun_gpu': 1, 'aa_nvt_ps': 20, 'cg_seed': 7})
    assert kept == {'mdrun_ntomp': 16, 'mdrun_ranks': 2, 'mdrun_gpu': 1, 'cg_seed': 7}
    launcher, flags = aa.mdrun_command_flags(kept, 'md', 'pme')
    assert '-ntomp 16' in flags and '-gpu_id 1' in flags
    assert 'np 2' in launcher


def test_pdc_and_osmotic_accept_the_setting_and_default_it():
    assert pdc.normalize_settings({})['mdrun_gpu'] == 0
    assert pdc.normalize_settings({'mdrun_gpu': 2})['mdrun_gpu'] == 2
    with pytest.raises(ValueError, match='mdrun_gpu must be an integer'):
        pdc.normalize_settings({'mdrun_gpu': 0.5})
    assert osmotic.normalize_settings({'molalities': [1.0]})['mdrun_gpu'] == 0
    assert osmotic.normalize_settings({'molalities': [1.0], 'mdrun_gpu': 1})['mdrun_gpu'] == 1
    with pytest.raises(ValueError, match='mdrun_gpu must be a whole device index'):
        osmotic.normalize_settings({'molalities': [1.0], 'mdrun_gpu': 1.5})


def test_prepare_refuses_a_device_the_host_does_not_have(tmp_path, monkeypatch):
    two_devices(monkeypatch)
    monkeypatch.setattr(aa, 'tool_metadata', lambda: {'gmx': {'path': 'gmx', 'version_output': 'test'}})
    monkeypatch.setattr(aa, 'gromacs_flavour', lambda *arguments, **keywords: 'mpi')
    from dashboard.models.molecules import aa as aa_molecules
    selected = aa_molecules.selection(MOLECULES, 'DDM', run_type='aa_only')
    with pytest.raises(ValueError) as refusal:
        aa.prepare_run(tmp_path, MOLECULES, selected, {'box_nm': 4.0, 'mdrun_gpu': 5})
    message = str(refusal.value)
    assert 'GPU 5 is not present on this host' in message
    assert '0 (NVIDIA GeForce RTX 4090)' in message and '1 (NVIDIA A100-SXM4-40GB)' in message
    # Refused before anything was written, so there is no half-built run to mistake for a prepared one.
    assert not (tmp_path / 'stages').exists()


def test_prepare_does_not_refuse_when_the_host_reports_no_devices(tmp_path, monkeypatch):
    """A headless or CPU-only host is not an error: today's command already assumed a GPU, and mdrun speaks."""
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [])
    monkeypatch.setattr(aa, 'tool_metadata', lambda: {'gmx': {'path': 'gmx', 'version_output': 'test'}})
    monkeypatch.setattr(aa, 'gromacs_flavour', lambda *arguments, **keywords: 'mpi')
    from dashboard.models.molecules import aa as aa_molecules
    selected = aa_molecules.selection(MOLECULES, 'DDM', run_type='aa_only')
    aa.prepare_run(tmp_path, MOLECULES, selected, {'box_nm': 4.0, 'mdrun_gpu': 3})
    manifest = json.loads((tmp_path / 'manifest.json').read_text())
    assert manifest['settings']['mdrun_gpu'] == 3
    assert manifest['environment']['devices'] == []
    # The setting is recorded, but a host that reports no device contributes no flag to any stage.
    for stage in ('03_minimization', '04_nvt', '05_npt', '06_production'):
        script = (tmp_path / 'stages' / stage / 'run.sh').read_text()
        assert '-gpu_id' not in script and '-nb gpu' not in script, stage
        assert '-pme gpu' not in script and '-pmefft gpu' not in script, stage


def test_a_chosen_device_is_in_the_aa_stage_commands(tmp_path, monkeypatch):
    two_devices(monkeypatch)
    monkeypatch.setattr(aa, 'tool_metadata', lambda: {'gmx': {'path': 'gmx', 'version_output': 'test'}})
    monkeypatch.setattr(aa, 'gromacs_flavour', lambda *arguments, **keywords: 'mpi')
    from dashboard.models.molecules import aa as aa_molecules
    selected = aa_molecules.selection(MOLECULES, 'DDM', run_type='aa_only')
    aa.prepare_run(tmp_path, MOLECULES, selected, {'box_nm': 4.0, 'mdrun_gpu': 1})
    minimization = (tmp_path / 'stages/03_minimization/run.sh').read_text()
    dynamics = (tmp_path / 'stages/05_npt/run.sh').read_text()
    assert '-gpu_id 1 -nb gpu -pin on' in minimization and '-pme gpu' not in minimization
    assert '-gpu_id 1 -nb gpu -pin on -pme gpu -pmefft gpu' in dynamics


def test_a_pdc_runs_own_settings_build_the_flags_its_scripts_read():
    """The pdc stages are shell scripts, and what they read is `MDRUN_FLAGS`.

    The chain this closes: the pdc adapter's own settings keep `mdrun_gpu`, `workflow.py` hands those settings to the
    one builder, and the script reads what the builder wrote. Written here as one assertion because the failure it
    guards is a script stating a device of its own -- which is what the pdc literals used to do.
    """
    settings = pdc.normalize_settings({'mdrun_gpu': 1})
    flags = aa.mdrun_command_flags(settings, 'em', 'mpi')[1]
    assert f' {flags} '.find(' -gpu_id 1 ') >= 0
    assert '-gpu_id 0' not in flags
    from detergent_pdc import __file__ as pdc_file
    script = Path(pdc_file).resolve().parent / 'execution/scripts/pdc_assessment.sh'
    assert '${MDRUN_FLAGS:-' in script.read_text()


def test_a_host_without_a_gpu_emits_no_device_or_offload_flag(monkeypatch):
    """Every bracket -- minimisation, dynamics and the CG launchers' `md` -- leaves the GPU flags out entirely."""
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [])
    for stage in ('em', 'production', 'md'):
        flags = aa.mdrun_command_flags({'mdrun_gpu': 2}, stage, 'mpi')[1]
        assert '-gpu_id' not in flags and '-nb' not in flags, (stage, flags)
        assert '-pme' not in flags and '-pmefft' not in flags, (stage, flags)


def test_a_host_without_a_gpu_publishes_no_device_setting(monkeypatch):
    """The queue route keeps only advertised keys, so dropping the key is what keeps `mdrun_gpu` off the run."""
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [])
    for adapter in (aa.PROTOCOL, cg.PROTOCOL, pdc.PROTOCOL, osmotic.PROTOCOL):
        assert 'mdrun_gpu' not in adapter.settings_specs(), adapter.name
        for key in ('mdrun_nb', 'mdrun_pme'):
            published = adapter.choice_specs().get(key)
            if published is not None:
                assert 'gpu' not in published[1], (adapter.name, key)


def test_an_explicit_gpu_scheme_is_refused_without_a_gpu(monkeypatch):
    """A retried GPU run still carries its scheme in settings; a GPU-less host must refuse rather than write it."""
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [])
    with pytest.raises(ValueError, match='needs a GPU on this host'):
        aa.mdrun_launch({'mdrun_nb': 'gpu'}, 'mpi')
