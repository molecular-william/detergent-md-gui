"""Disjoint CPU blocks for concurrent mdrun processes: the GROMACS offset arithmetic.

GROMACS numbers logical cores core-major and its automatic stride advances one thread per physical core, so a
run of N threads reserves N * threads_per_core logical cores. The tests state that arithmetic on a recorded
topology rather than probing the machine, then check the flag builder and the coordinator's allocation.
"""
import pytest
from dashboard.execution import cpu, devices
from dashboard.execution.adapters import aa

pytestmark = pytest.mark.usefixtures('gpu_host')


def test_a_sibling_list_is_counted_by_cpu(tmp_path):
    topology = tmp_path / 'cpu0/topology'
    topology.mkdir(parents=True)
    (topology / 'thread_siblings_list').write_text('0,36\n')
    assert cpu.threads_per_core(tmp_path) == 2
    (topology / 'thread_siblings_list').write_text('0-3\n')
    assert cpu.threads_per_core(tmp_path) == 4


def test_a_run_with_more_threads_than_physical_cores_takes_the_host():
    assert cpu.span(8, logical=72, per_core=2) == 16
    assert cpu.span(40, logical=72, per_core=2) == 72
    assert cpu.span(8, logical=8, per_core=1) == 8


def test_the_cpu_budget_matches_the_adapter_defaults():
    assert cpu.threads_of({}) == 8
    assert cpu.threads_of({'mdrun_ranks': 2, 'mdrun_ntomp': 4}) == 8
    assert cpu.threads_of({'mdrun_ranks': 3}) == 24


def test_a_multi_gpu_run_reserves_one_mdrun_budget_per_device():
    assert cpu.mdrun_threads({'mdrun_ranks': 2, 'mdrun_ntomp': 4, 'mdrun_gpus': '0,1'}) == 8
    assert cpu.threads_of({'mdrun_ranks': 2, 'mdrun_ntomp': 4, 'mdrun_gpus': '0,1'}) == 16
    assert cpu.threads_of({'mdrun_gpus': '1, 1, 2'}) == 16
    assert cpu.threads_of({'mdrun_gpus': '0'}) == 8


def test_gpu_indices_parses_the_pool_in_the_users_order():
    assert devices.gpu_indices({}) == [0]
    assert devices.gpu_indices({'mdrun_gpu': '1'}) == [1]
    assert devices.gpu_indices({'mdrun_gpus': '2,0,2'}) == [2, 0]
    assert devices.gpu_indices({'mdrun_gpus': [1, 0, 1]}) == [1, 0]
    assert devices.gpu_indices({'mdrun_gpus': '', 'mdrun_gpu': 3}) == [3]
    with pytest.raises(ValueError):
        devices.gpu_indices({'mdrun_gpus': '-1,0'})
    with pytest.raises(ValueError):
        devices.gpu_indices({'mdrun_gpus': 'zero'})
    with pytest.raises(ValueError):
        devices.gpu_indices({'mdrun_gpus': [1.5]})


def test_first_fit_reuses_a_freed_gap_and_refuses_when_no_block_fits():
    held = [{'offset': 0, 'span': 16}, {'offset': 32, 'span': 16}]
    assert cpu.first_fit([], wanted=16, total=72) == 0
    assert cpu.first_fit(held, wanted=16, total=72) == 16
    assert cpu.first_fit([{'offset': 0, 'span': 16}], wanted=16, total=32) == 16
    assert cpu.first_fit([{'offset': 0, 'span': 16}], wanted=16, total=24) is None


def test_a_busy_run_names_the_core_gap_only_when_the_builder_gets_one():
    """`pinoffset` is the builder's flag; zero is GROMACS' own default, so it is never emitted."""
    assert aa.mdrun_command_flags({}, 'production', 'mpi') == ('', '-ntomp 8 -gpu_id 0 -nb gpu -pin on -pme gpu -pmefft gpu')
    _, flags = aa.mdrun_command_flags({'mdrun_gpu': 1}, 'production', 'mpi', pinoffset=16)
    assert flags == '-ntomp 8 -gpu_id 1 -nb gpu -pin on -pme gpu -pmefft gpu -pinoffset 16'
    assert '-pinoffset' not in aa.mdrun_command_flags({'mdrun_gpu': 1}, 'em', 'mpi', pinoffset=0)[1]
