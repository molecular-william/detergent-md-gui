"""The AA stage commands must be runnable by the GROMACS build this host actually has.

`/usr/local/gromacs/2026.3/bin/gmx` on this machine is a symlink to `gmx_mpi`: an MPI build with no
thread-MPI. `-ntmpi` is a thread-MPI option, so passing it made mdrun abort before the first minimization
step, which is why no run had ever completed here. `-ntomp` is valid for both builds.
"""
import os
import subprocess

import pytest
from dashboard.execution.adapters import aa


@pytest.fixture(scope='module')
def gromacs_text():
    """The installed build's own report, asked once for the whole module.

    `gmx --version` costs about 1.3 s on this host and four tests below wanted the same answer, so the probe
    was paid four times. It stays a real probe — this is the binary's output, not a fixture's claim about it
    — it is simply not repeated. A host without the binary skips rather than failing for a reason unrelated
    to the code under test.
    """
    resolved = '/usr/local/gromacs/2026.3/bin/gmx'
    try:
        report = subprocess.run([resolved, '--version'], capture_output=True, text=True, timeout=60)
    except OSError as error:
        pytest.skip(f'{resolved} is not runnable here: {error}')
    return {'path': resolved, 'text': report.stdout + report.stderr}


@pytest.fixture(scope='module')
def flavour(gromacs_text):
    """What the adapter makes of the build the probe above found, without a second probe.

    The classifier is the adapter's own; only the subprocess is removed. A test that called the public probe again
    would pay another ~0.7 s for a report this module already holds.
    """
    return aa.gromacs_flavour(report=gromacs_text['text'])


def test_no_mdrun_command_in_the_project_passes_a_thread_mpi_only_flag():
    """The generated commands are not the only ones that can run here.

    The legacy launchers under `execution/scripts/` are kept and have their own tests, so a thread-MPI flag
    there is exactly as fatal as one in a generated command -- and it fails on the one machine that matters, at
    the first mdrun, which is how the runs directory stayed empty.
    """
    from pathlib import Path

    scripts = sorted((Path(aa.__file__).parents[1] / 'scripts').glob('*.sh'))
    sources = [Path(aa.__file__), *scripts]
    commands = [(path.name, line) for path in sources
                for line in path.read_text().splitlines() if 'gmx mdrun' in line]
    assert commands, 'mdrun commands were found to check'
    assert [name for name, line in commands if '-ntmpi' in line] == [], 'thread-MPI flag in an mdrun command'


def test_no_generated_mdrun_command_passes_a_thread_mpi_only_flag():
    """-ntmpi is only valid for a thread-MPI build; this host has none. Checked against the mdrun command
    lines rather than the whole file, because the file's own comment names the flag it must not pass. What
    the flags actually render to is pinned by the mdrun_launch tests below."""
    commands = [line for line in open(aa.__file__).read().splitlines() if 'gmx mdrun' in line]
    assert commands, 'the adapter builds mdrun commands'
    assert not any('-ntmpi' in line for line in commands), commands


def test_the_resolved_gromacs_is_indeed_an_mpi_build(gromacs_text):
    """The reason the flag is absent, checked against the binary rather than asserted in prose."""
    assert 'MPI library' in gromacs_text['text'], gromacs_text['text'][:200]
    assert 'thread MPI' not in gromacs_text['text'], 'if this becomes a thread-MPI build, -ntmpi is valid again'


def test_the_mdrun_cpu_budget_comes_from_the_stage_settings(flavour):
    """This host has no thread-MPI, so the second CPU lever is MPI ranks under mpirun, not -ntmpi."""
    assert aa.mdrun_launch({'mdrun_ntomp': 16, 'mdrun_ranks': 2}, flavour) == ('mpirun -np 2 ', '-ntomp 16')


def test_a_single_rank_keeps_the_command_it_always_had(flavour):
    assert aa.mdrun_launch({}, flavour) == ('', '-ntomp 8')


def test_the_cpu_budget_is_checked_against_the_machine():
    cores = os.cpu_count() or 1
    try:
        aa.mdrun_launch({'mdrun_ntomp': cores, 'mdrun_ranks': 2})
    except ValueError as error:
        assert 'CPU slots' in str(error)
    else:
        raise AssertionError('using more CPU slots than the machine has must be refused')


def test_both_settings_are_offered_to_the_run_panel_with_bounds():
    """The panel renders SETTING_SPECS, so a setting that is not in here cannot be chosen."""
    assert aa.SETTING_SPECS['mdrun_ntomp'] == ('mdrun OpenMP threads per rank', 1, 72)
    assert aa.SETTING_SPECS['mdrun_ranks'] == ('mdrun MPI ranks', 1, 72)


def test_a_thread_mpi_build_takes_its_ranks_inside_one_process():
    """The other build's answer to the same question, so the launcher is not a one-way assumption.

    A thread-MPI build has no mpirun to call; its ranks are threads inside one process, which is what -ntmpi
    sets. This host is not that build, which is why the flag must not appear here -- but the adapter should be
    right about both, not right by accident about one.
    """
    assert aa.mdrun_launch({'mdrun_ranks': 2, 'mdrun_ntomp': 4}, flavour='thread-mpi') == ('', '-ntmpi 2 -ntomp 4')
    assert aa.mdrun_launch({'mdrun_ranks': 2, 'mdrun_ntomp': 4}, flavour='mpi') == ('mpirun -np 2 ', '-ntomp 4')
    # A thread-MPI build always states its rank count, defaulting to 1; an MPI build never gets -ntmpi.
    assert aa.mdrun_launch({'mdrun_ranks': 1}, flavour='thread-mpi') == ('', '-ntmpi 1 -ntomp 8')
    assert aa.mdrun_launch({}, flavour='thread-mpi') == ('', '-ntmpi 1 -ntomp 8')
    assert aa.mdrun_launch({}, flavour='mpi') == ('', '-ntomp 8')


def test_the_flavour_probe_asks_the_binary(flavour):
    assert flavour in ('mpi', 'thread-mpi', 'unknown'), flavour
    assert flavour != 'thread-mpi', 'this host is documented as an MPI build; if that changed, -ntmpi is valid'


def test_a_thread_mpi_report_is_classified_as_thread_mpi():
    """A thread-MPI build prints `MPI library: thread_mpi`, which contains the MPI-build phrase but is not one."""
    report = 'GROMACS version: 2026.3\nMPI library:         thread_mpi\n'
    assert aa.gromacs_flavour(report=report) == 'thread-mpi'
    assert aa.mdrun_launch({}, 'thread-mpi') == ('', '-ntmpi 1 -ntomp 8')


def test_an_mpi_report_mentioning_thread_mpi_is_still_mpi():
    """Only the value on the `MPI library` line decides; a mention of thread-MPI elsewhere must not flip it."""
    report = ('GROMACS version: 2026.3\nMPI library:         MPI\n'
              'Thread MPI support:  OFF\n')
    assert aa.gromacs_flavour(report=report) == 'mpi'
    assert aa.mdrun_launch({}, 'mpi') == ('', '-ntomp 8')
