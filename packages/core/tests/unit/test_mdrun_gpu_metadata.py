"""A run records which device it ran on, by the name the host reported for it.

Two places, and they answer different questions:

* `environment.devices` on the prepared run -- **every** device this host had at prepare, so a report written
  later can still say what the machine was. Written by the one shared manifest writer, plus the pdc adapter's own
  merge, so no run type can quietly omit it.
* `resource_usage.gpu` on each stage -- the index the run chose, the name and UUID the host reported for it, and
  how many compute processes were already on it when that stage started. That is what makes "which GPU produced
  this trajectory" answerable from the run's own record rather than from a flag string.
"""
import json
import subprocess

import pytest
from dashboard import files
from dashboard.execution import cpu, devices, protocol, workflow
from dashboard.execution.adapters import aa
from dashboard.models.molecules import aa as aa_molecules
from dashboard.web import views

from tests.harness.support import PROJECT_ROOT

MOLECULES = PROJECT_ROOT / 'molecules'
DEVICES = [{'index': 0, 'name': 'NVIDIA GeForce RTX 4090', 'memory_mib': 24564, 'uuid': 'GPU-aaaa'},
           {'index': 1, 'name': 'NVIDIA A100-SXM4-40GB', 'memory_mib': 40960, 'uuid': 'GPU-bbbb'}]


@pytest.fixture(autouse=True)
def clean_cache():
    devices.clear_cache()
    yield
    devices.clear_cache()


def stubbed_host(monkeypatch, busy=None):
    """Two devices, and `{index: count}` compute processes measured on them."""
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [dict(device) for device in DEVICES])
    monkeypatch.setattr(devices, 'in_use', lambda *arguments, **keywords: dict(busy or {}))


def prepared_run(tmp_path, monkeypatch, settings=None):
    """A real AA-only run, prepared with the tool probes stubbed -- the record a stage then extends."""
    monkeypatch.setattr(aa, 'tool_metadata', lambda: {'gmx': {'path': 'gmx', 'version_output': 'test'}})
    monkeypatch.setattr(aa, 'gromacs_flavour', lambda *arguments, **keywords: 'mpi')
    selected = aa_molecules.selection(MOLECULES, 'DDM', run_type='aa_only')
    aa.prepare_run(tmp_path, MOLECULES, selected, {'box_nm': 4.0, **(settings or {})})
    return tmp_path


def test_the_shared_writer_records_every_device_beside_the_environment(tmp_path, monkeypatch):
    stubbed_host(monkeypatch)
    run = tmp_path / 'run'
    (run / 'inputs').mkdir(parents=True)
    document = protocol.write_prepared_manifest(run, {'run_type': 'aa_only'}, tools={}, plan=[],
                                               environment={'PATH': '/bin'})
    assert document['environment'] == {'PATH': '/bin', 'devices': DEVICES}


def test_a_run_that_records_no_environment_still_records_none(tmp_path, monkeypatch):
    """The pdc adapter writes its own environment; the shared writer does not invent one for a run type."""
    stubbed_host(monkeypatch)
    run = tmp_path / 'run'
    (run / 'inputs').mkdir(parents=True)
    assert 'environment' not in protocol.write_prepared_manifest(run, {}, tools={}, plan=[])


def test_the_prepared_run_records_the_hosts_devices(tmp_path, monkeypatch):
    stubbed_host(monkeypatch)
    prepared_run(tmp_path, monkeypatch, {'mdrun_gpu': 1})
    manifest = json.loads((tmp_path / 'manifest.json').read_text())
    assert manifest['environment']['devices'] == DEVICES
    assert manifest['settings']['mdrun_gpu'] == 1


def test_each_stage_records_the_device_and_what_was_on_it(tmp_path, monkeypatch):
    """One stage run for real (its command stubbed), so the record is the one the executor writes."""
    stubbed_host(monkeypatch, busy={1: 2})
    prepared_run(tmp_path, monkeypatch, {'mdrun_gpu': 1})
    (tmp_path / 'logs').mkdir()

    def execute(command, **kwargs):
        directory = kwargs['cwd']
        (directory / 'system.gro').write_text('completed solvation output')
        (directory / 'system.top').write_text('[ system ]\n')
        return subprocess.CompletedProcess(command, 0)

    workflow.run(tmp_path, tmp_path / 'logs/console.log', execute=execute,
                 stop_after=aa.STAGES[0][0])
    stage = json.loads((tmp_path / 'manifest.json').read_text())['stages'][0]
    assert stage['resource_usage']['gpu'] == {'index': 1, 'name': 'NVIDIA A100-SXM4-40GB',
                                             'uuid': 'GPU-bbbb', 'bus_id': None, 'nvml_index': None,
                                             'compute_processes': 2}
    # The flags the stage actually ran with name the same device, and both brackets come from the one builder.
    assert '-gpu_id 1 ' in stage['environment']['MDRUN_FLAGS'] + ' '
    assert '-gpu_id 1 ' in stage['environment']['MDRUN_FLAGS_PME'] + ' '
    assert '-pme gpu' in stage['environment']['MDRUN_FLAGS_PME']
    assert '-pme gpu' not in stage['environment']['MDRUN_FLAGS']
    # The minimisation bracket is the auto one: the device still reaches it, the run's checkpoint cadence does not.
    assert '-gpu_id 1 ' in stage['environment']['MDRUN_FLAGS_AUTO'] + ' '
    assert '-pme' not in stage['environment']['MDRUN_FLAGS_AUTO']
    assert '-cpt' not in stage['environment']['MDRUN_FLAGS_AUTO']
    # mdrun's log interval is the run's recorded number and reaches every bracket, minimisation included: it says
    # how often a dynamics leg prints its progress line, so it is not a scheme and no leg suppresses it.
    assert json.loads((tmp_path / 'manifest.json').read_text())['settings']['mdrun_stepout'] == 100
    for bracket in ('MDRUN_FLAGS', 'MDRUN_FLAGS_PME', 'MDRUN_FLAGS_AUTO'):
        assert stage['environment'][bracket].endswith(' -stepout 100'), bracket


def test_a_host_that_reports_nothing_records_the_index_and_no_name(tmp_path, monkeypatch):
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [])
    monkeypatch.setattr(devices, 'in_use', lambda *arguments, **keywords: {})
    prepared_run(tmp_path, monkeypatch)
    manifest = json.loads((tmp_path / 'manifest.json').read_text())
    assert manifest['environment']['devices'] == []
    assert manifest['settings']['mdrun_gpu'] == 0


def test_a_stage_on_a_host_without_a_gpu_records_no_gpu(tmp_path, monkeypatch):
    """A device nobody reported is not recorded as index 0 with an empty name: the record says null."""
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [])
    monkeypatch.setattr(devices, 'in_use', lambda *arguments, **keywords: {})
    prepared_run(tmp_path, monkeypatch)
    (tmp_path / 'logs').mkdir()

    def execute(command, **kwargs):
        directory = kwargs['cwd']
        (directory / 'system.gro').write_text('completed solvation output')
        (directory / 'system.top').write_text('[ system ]\n')
        return subprocess.CompletedProcess(command, 0)

    workflow.run(tmp_path, tmp_path / 'logs/console.log', execute=execute,
                 stop_after=aa.STAGES[0][0])
    stage = json.loads((tmp_path / 'manifest.json').read_text())['stages'][0]
    assert stage['resource_usage']['gpu'] is None
    # And neither bracket names a device or an offload scheme the host cannot offer.
    assert '-gpu_id' not in stage['environment']['MDRUN_FLAGS']
    assert '-pme gpu' not in stage['environment']['MDRUN_FLAGS_PME']


def test_the_run_view_names_the_device_from_the_manifest():
    """The run's summary reads the name from its own record, not from the form that asked for it."""
    manifest = {'settings': {'mdrun_gpu': 1}, 'environment': {'devices': DEVICES},
                'stages': [{'resource_usage': {'gpu': {'index': 1, 'name': 'NVIDIA A100-SXM4-40GB',
                                                       'uuid': 'GPU-bbbb', 'compute_processes': 0}}}]}
    assert views.gpu_name(manifest) == 'NVIDIA A100-SXM4-40GB'
    # A run prepared before the device was recorded has no name to show, and invents none.
    assert views.gpu_name({'settings': {}, 'stages': []}) is None
    # The stage's own record answers when the environment does not carry the list.
    assert views.gpu_name({'settings': {'mdrun_gpu': 0}, 'stages': manifest['stages'] + [
        {'resource_usage': {'gpu': {'index': 0, 'name': 'NVIDIA GeForce RTX 4090', 'uuid': 'GPU-aaaa'}}}]}) \
        == 'NVIDIA GeForce RTX 4090'
    assert views.gpu_name({'settings': {'mdrun_gpu': 'not an index'}, 'stages': []}) is None


def _simulate_stage(tmp_path, gpus):
    """A minimal run with one 01_simulate stage for the workflow executor."""
    stage = tmp_path / 'stages' / '01_simulate'
    stage.mkdir(parents=True)
    (stage / 'run.sh').write_text('echo simulate\n')
    (tmp_path / 'inputs').mkdir()
    (tmp_path / 'logs').mkdir()
    files.atomic_json(tmp_path / 'inputs' / 'inputs.json', {'inputs': []})
    metadata = {'id': '123456abcdef', 'run_type': 'osmotic', 'layout_version': 4,
                'settings': {'mdrun_ntomp': 4, 'mdrun_ranks': 1, 'mdrun_gpu': 0, 'mdrun_gpus': gpus},
                'inputs': [], 'stages': []}
    files.atomic_json(tmp_path / 'manifest.json', metadata)
    pairs = (('Osmotic series', '01_simulate/run.sh'),)
    return stage, pairs


def test_a_multi_gpu_run_writes_one_hardware_block_per_device(tmp_path, monkeypatch):
    stubbed_host(monkeypatch)
    monkeypatch.setattr(cpu, 'logical_cores', lambda: 32)
    monkeypatch.setattr(cpu, 'threads_per_core', lambda: 2)
    stage, pairs = _simulate_stage(tmp_path, '0,1')
    monkeypatch.setattr(workflow, 'stage_definitions', lambda metadata: (pairs, {}, {}))

    def execute(command, **kwargs):
        return subprocess.CompletedProcess(command, 0)

    workflow.run(tmp_path, tmp_path / 'logs/console.log', execute=execute, pinoffset=8)

    hardware = json.loads((stage / 'mdrun-hardware.json').read_text())
    # One mdrun uses 4 threads -> an 8-logical-core span on this 2-threads-per-core host, and two GPUs fit.
    assert hardware['concurrency'] == 2
    assert hardware['order'] == ['0', '1']
    assert hardware['gpus']['0']['pinoffset'] == 8
    assert hardware['gpus']['1']['pinoffset'] == 16
    assert '-gpu_id 0' in hardware['gpus']['0']['flags']
    assert '-pinoffset 8' in hardware['gpus']['0']['flags']
    assert '-gpu_id 1' in hardware['gpus']['1']['flags']
    assert '-pinoffset 16' in hardware['gpus']['1']['flags']
    assert '-ntomp 4' in hardware['gpus']['0']['flags']

    entry = json.loads((tmp_path / 'manifest.json').read_text())['stages'][0]
    assert entry['environment']['MDRUN_HARDWARE'] == str((stage / 'mdrun-hardware.json').resolve())
    assert '-gpu_id 0' in entry['environment']['MDRUN_FLAGS']
    assert '-pinoffset 8' in entry['environment']['MDRUN_FLAGS']
    assert [usage['index'] for usage in entry['resource_usage']['gpus']] == [0, 1]
    assert entry['resource_usage']['gpu']['index'] == 0


def test_single_gpu_simulation_writes_no_hardware_file(tmp_path, monkeypatch):
    stubbed_host(monkeypatch)
    stage, pairs = _simulate_stage(tmp_path, '0')
    monkeypatch.setattr(workflow, 'stage_definitions', lambda metadata: (pairs, {}, {}))

    def execute(command, **kwargs):
        return subprocess.CompletedProcess(command, 0)

    workflow.run(tmp_path, tmp_path / 'logs/console.log', execute=execute)

    assert not (stage / 'mdrun-hardware.json').exists()
    entry = json.loads((tmp_path / 'manifest.json').read_text())['stages'][0]
    assert 'MDRUN_HARDWARE' not in entry['environment']
    assert 'gpus' not in entry['resource_usage']


def test_a_stage_records_and_emits_the_allocated_cpu_offset(tmp_path, monkeypatch):
    """A run given a CPU block carries its offset into every bracket and into the stage's resource record."""
    stubbed_host(monkeypatch)
    prepared_run(tmp_path, monkeypatch, {'mdrun_gpu': 1})
    (tmp_path / 'logs').mkdir()

    def execute(command, **kwargs):
        directory = kwargs['cwd']
        (directory / 'system.gro').write_text('completed solvation output')
        (directory / 'system.top').write_text('[ system ]\n')
        return subprocess.CompletedProcess(command, 0)

    workflow.run(tmp_path, tmp_path / 'logs/console.log', execute=execute,
                 stop_after=aa.STAGES[0][0], pinoffset=16)
    stage = json.loads((tmp_path / 'manifest.json').read_text())['stages'][0]
    assert stage['resource_usage']['cpu_pinoffset'] == 16
    for bracket in ('MDRUN_FLAGS', 'MDRUN_FLAGS_PME', 'MDRUN_FLAGS_AUTO'):
        assert '-pinoffset 16' in stage['environment'][bracket], bracket
