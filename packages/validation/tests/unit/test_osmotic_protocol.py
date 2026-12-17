"""The osmotic run type: that it is reachable, that it refuses what it must, and that it prepares a run.

The last one is the substance. `prepare` is what the executor runs before a single GROMACS command, so a test that
only checked the dataclass would pass while the run was unbuildable.
"""

import json
from pathlib import Path

import pytest
from dashboard.execution import protocol, run_scripts
from detergent_validation.execution.adapters import osmotic

from tests.harness.support import PROJECT_ROOT

REPOSITORY = PROJECT_ROOT

MAPPING = {'beads': [{'name': 'S1A', 'type': 'SP1r', 'atoms': [1, 2, 3]},
                     {'name': 'S1B', 'type': 'SP4r', 'atoms': [4, 5, 6]},
                     {'name': 'S1C', 'type': 'SP1r', 'atoms': [7, 8, 9]},
                     {'name': 'VS1', 'type': 'TC4', 'atoms': []}]}


def solute_root(tmp_path, *, complete=True):
    root = tmp_path / 'solute'
    root.mkdir(exist_ok=True)
    names = osmotic.SOLUTE_FILES if complete else ('solute.gro',)
    for name in names:
        (root / name).write_text('placeholder\n')
    return root


def test_the_run_type_is_reachable_by_name():
    """Without this an osmotic job cannot be created at all: `adapter_for` is how the executor finds a run type.

    **One stage, and it is the series.** The stage is a driver over the run's conditions; the checkpoints belong to
    the *conditions*, one directory each, which is why the count of stages says nothing about the count of
    concentrations.
    """
    entry = protocol.adapter_for('osmotic')

    assert entry is osmotic.PROTOCOL
    assert entry.name == 'osmotic'
    assert [name for name, _ in osmotic.STAGES] == ['Osmotic series']


def test_the_defaults_are_the_papers_durations_and_a_temperature_that_says_where_it_came_from():
    values = osmotic.stage_defaults()['values']

    assert values['osmotic_production_ps'] == pytest.approx(500000.0)      # 500 ns
    assert values['osmotic_equilibration_ps'] == pytest.approx(10000.0)    # 10 ns
    assert values['temperature_k'] == pytest.approx(308.15)                # Ebrahimi & Sadeghi 2016
    assert 'osmotic' in osmotic.stage_defaults()['sources']
    # The project's checkpoint cadence travels with every run type, a series included.
    assert values['mdrun_cpt'] == 10


def _two_gpu_host(monkeypatch):
    from dashboard.execution import devices

    devices.clear_cache()
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [
        {'index': 0, 'name': 'GPU zero'}, {'index': 1, 'name': 'GPU one'}])
    return devices


def test_a_multi_gpu_pool_is_ordered_deduplicated_and_keeps_its_first_device(monkeypatch):
    """A series may name several GPUs; the scalar field remains the first one every reader already knows."""
    devices = _two_gpu_host(monkeypatch)
    try:
        settings = osmotic.normalize_settings({'molalities': [1.0], 'mdrun_gpus': [1, 0, 1]})
        assert settings['mdrun_gpu'] == 1
        assert settings['mdrun_gpus'] == '1,0'
        assert osmotic.normalize_settings({'molalities': [1.0], 'mdrun_gpu': 1})['mdrun_gpus'] == '1'
    finally:
        devices.clear_cache()


def test_a_multi_gpu_pool_is_refused_on_a_host_that_reports_no_devices(monkeypatch):
    from dashboard.execution import devices

    devices.clear_cache()
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [])
    try:
        with pytest.raises(ValueError, match='no GPU devices'):
            osmotic.normalize_settings({'molalities': [1.0], 'mdrun_gpus': [0, 1]})
    finally:
        devices.clear_cache()


def test_settings_are_range_checked_and_a_ragged_duration_is_refused():
    assert osmotic.normalize_settings({'molalities': [2.5]})['molalities'] == [2.5]
    assert isinstance(osmotic.normalize_settings({'molalities': [1.0]})['mdrun_ntomp'], int)

    with pytest.raises(ValueError, match='between 0.0 and 2.5'):
        osmotic.normalize_settings({'molalities': [3.0]})
    with pytest.raises(ValueError, match='whole number of output intervals'):
        osmotic.normalize_settings({'molalities': [1.0], 'osmotic_production_ps': 5005.0})
    with pytest.raises(ValueError, match='Unknown osmotic setting'):
        osmotic.normalize_settings({'molalities': [1.0], 'nope': 1})
    with pytest.raises(ValueError, match='must be numeric'):
        osmotic.normalize_settings({'molalities': ['a lot']})


def test_the_retry_ceiling_is_advertised_where_the_routes_read_it():
    """`runs.py:queue` and the series route both keep a setting only when the run type advertises it, so the key
    the panel posts has to be in the route's own union or it is silently dropped."""
    advertised = set(osmotic.SETTING_SPECS) | set(osmotic.CHOICE_SPECS)

    assert 'osmotic_attempts_max' in advertised
    # A default is what makes the retry a capability rather than a claim. The stop-or-carry choice is retired: the
    # series always carries on, so there is no policy setting to advertise.
    values = osmotic.stage_defaults()['values']
    assert values['osmotic_attempts_max'] == 3
    assert osmotic.DEFAULTS['osmotic_attempts_max'] == 3
    assert 'series_on_failure' not in advertised
    assert 'series_on_failure' not in osmotic.DEFAULTS


def test_the_retry_ceiling_is_bounded_and_a_fractional_attempt_is_refused():
    """Three is the house ceiling (`pdc.DEFAULTS`), and an attempt count is a count: 2.5 attempts is not one."""
    assert osmotic.normalize_settings({'molalities': [1.0], 'osmotic_attempts_max': 5})['osmotic_attempts_max'] == 5
    assert isinstance(osmotic.normalize_settings({'molalities': [1.0]})['osmotic_attempts_max'], int)

    with pytest.raises(ValueError, match='between 1 and 10'):
        osmotic.normalize_settings({'molalities': [1.0], 'osmotic_attempts_max': 0})
    with pytest.raises(ValueError, match='whole number'):
        osmotic.normalize_settings({'molalities': [1.0], 'osmotic_attempts_max': 2.5})


def test_a_legacy_stop_setting_is_ignored_so_an_old_run_resumes_and_carries_on(tmp_path):
    """The stop choice is retired, but a saved run still carries it in its settings; it is dropped, not refused."""
    settings = osmotic.normalize_settings({'molalities': [1.0], 'series_on_failure': 'stop'})

    assert 'series_on_failure' not in settings

    osmotic.prepare(tmp_path, {'molecule_id': 'Maltose', 'solute_root': str(solute_root(tmp_path)),
                               'mapping_snapshot': MAPPING,
                               'settings': {'molalities': [1.0], 'series_on_failure': 'stop'}})
    series = json.loads((tmp_path / 'stages' / '01_simulate' / 'conditions.json').read_text())
    assert 'series_on_failure' not in series
    assert series['attempts_max'] == osmotic.DEFAULTS['osmotic_attempts_max']


def test_the_retry_ceiling_reaches_the_runner_as_data_and_never_as_a_stamped_script(tmp_path):
    """The runner is a repository script now, so a per-run ceiling has to arrive as data.

    It travels twice, deliberately: the manifest's `settings` is what the executor exports as
    `RUN_SETTING_OSMOTIC_ATTEMPTS_MAX`, and the generated `conditions.json` states it for a run entered again from its
    own directory. A default in `DEFAULTS` alone would be advertised and then never reach the process that retries.
    """
    osmotic.prepare(tmp_path, {'molecule_id': 'Maltose', 'solute_root': str(solute_root(tmp_path)),
                               'mapping_snapshot': MAPPING,
                               'settings': {'molalities': [1.0], 'osmotic_attempts_max': 5}})

    stage = tmp_path / 'stages' / '01_simulate'
    manifest = json.loads((tmp_path / 'manifest.json').read_text())
    assert manifest['settings']['osmotic_attempts_max'] == 5
    assert json.loads((stage / 'conditions.json').read_text())['attempts_max'] == 5
    script = run_scripts.code_path(osmotic.OSMOTIC_SCRIPT, root=REPOSITORY).read_text()
    assert 'RUN_SETTING_OSMOTIC_ATTEMPTS_MAX' in script
    assert 'OSMOTIC_ATTEMPTS_MAX="5"' not in script, 'a per-run value is never stamped into the repository script'
    assert not (stage / 'run.sh').exists(), 'the driver is the repository file, not a copy in the run'


def test_the_solute_files_under_the_workspace_are_recorded_relative_to_it(tmp_path):
    """`store` when a file sits under the workspace root, and `published` for the Martini 3 set under `references/`.

    The record is how the resume path verifies what the run reads; a store file gets a path the workspace root
    resolves, and the condition record names the absolute file the driver reads. The Martini file is a repository
    input, recorded by its published path.
    """
    from dashboard import paths

    workspace = tmp_path / 'workspace'
    solute = workspace / 'osmotic' / 'maltose'
    solute.mkdir(parents=True)
    for name in osmotic.SOLUTE_FILES:
        (solute / name).write_text('placeholder\n')
    run = tmp_path / 'run'
    with paths.use(paths.Paths(project_root=REPOSITORY, workspace=workspace)):
        osmotic.prepare(run, {'molecule_id': 'Maltose', 'solute_root': str(solute),
                              'mapping_snapshot': MAPPING, 'settings': {'molalities': [1.0]}})

    entries = {entry['label']: entry
               for entry in json.loads((run / 'inputs' / 'inputs.json').read_text())['inputs']}
    assert entries['solute.gro']['root'] == 'workspace'
    assert entries['solute.gro']['path'] == 'osmotic/maltose/solute.gro'
    assert entries['martini_v3.0.0.itp']['root'] == 'repo'
    assert entries['martini_v3.0.0.itp']['path'].startswith('references/')
    assert entries['martini_v3.0.0.itp']['kind'] == 'published'
    assert entries['martini_v3.0.0_solvents_v1.itp']['role'] == 'martini_solvents'
    condition = json.loads((run / 'stages' / '01_simulate' / 'conditions' / '00_1molal'
                            / 'osmotic_condition.json').read_text())
    assert Path(condition['paths']['solute.gro']).resolve() == (solute / 'solute.gro').resolve()


def test_readiness_names_the_blocker_rather_than_saying_no(tmp_path):
    """A blocker with the file name in it is what a caller can act on."""
    bare = osmotic.readiness({'molecule_id': 'Maltose'})
    assert bare['ready'] is False
    assert any('solute_root is required' in blocker for blocker in bare['blockers'])
    assert any(check['label'] == 'GROMACS' for check in bare['checks'])
    assert any(check['label'] == 'Polyply' for check in bare['checks'])

    partial = osmotic.readiness({'molecule_id': 'Maltose', 'solute_root': str(solute_root(tmp_path, complete=False))})
    assert any('solute.itp' in blocker for blocker in partial['blockers'])

    named = osmotic.readiness({'solute_root': str(solute_root(tmp_path))})
    assert any('molecule_id is required' in blocker for blocker in named['blockers'])


def test_the_types_radii_come_from_the_repositorys_own_table():
    """A bead with no atoms is a massless virtual site and leaves no room; the others are spheres at our own radii."""
    from dashboard.models.sugars import recognition

    radii = osmotic.solute_bead_radii(MAPPING)

    assert len(radii) == 3
    assert radii[0] == pytest.approx(recognition.RADII_NM['S'])
    assert osmotic.solute_bead_radii({}) == []


def test_prepare_builds_a_run_the_executor_could_start(tmp_path):
    """The substance: the inputs exist, every condition has its own directory, and the manifest is written."""
    record = osmotic.prepare(tmp_path, {'molecule_id': 'Maltose', 'solute_root': str(solute_root(tmp_path)),
                                        'mapping_snapshot': MAPPING,
                                        'settings': {'molalities': [1.0]}, 'profile': 'standard'})

    assert [condition['molality_achieved'] for condition in record['conditions']] == \
           [pytest.approx(1.0, rel=0.01)]
    stage = tmp_path / 'stages' / '01_simulate'
    condition = stage / 'conditions' / '00_1molal'
    for name in osmotic.CONDITION_FILES:
        assert (tmp_path / 'inputs' / 'conditions' / '00_1molal' / name).is_file(), name
        assert (condition / name).is_file(), name
    assert (stage / 'conditions.json').is_file()
    # No code and no referenced molecule inside the run: the driver is a repository script recorded in the manifest,
    # and the solute files and force field are named by the run's input record.
    assert not list(tmp_path.rglob('*.sh')) and not list(tmp_path.rglob('*.py'))
    assert not (condition / 'solute').exists()
    assert not (condition / 'martini_v3.0.0.itp').exists()
    written = json.loads((condition / 'osmotic_condition.json').read_text())
    assert all(Path(written['paths'][name]).is_file() for name in osmotic.SOLUTE_FILES)
    assert Path(written['paths']['force_field']).is_file()
    # **Every input the stage declares must resolve from the stage directory.** The executor checks exactly this,
    # and a declaration that does not resolve stops the run before GROMACS is reached. The patterns are globs over
    # the conditions the build wrote, because how many of them there are is the caller's answer, not this module's.
    for declared in osmotic.STAGE_DEFS[0].inputs:
        assert list(stage.glob(declared)), declared
    # `[ atomtypes ]` must come before the moleculetype that uses it, or GROMACS reports "Atomtype REF not found" with
    # the type visible in the same file. Asserting the file *contains* REF passes either way -- which is what the
    # first version of this assertion did, while the run was failing on grompp.
    reference = (condition / 'reference.itp').read_text()
    assert reference.index('[ atomtypes ]') < reference.index('[ moleculetype ]')
    # The manifest every prepared run type carries, wherever the shared writer puts it: what matters is that this
    # run type has one and that it names itself, because the resume path verifies runs against it.
    manifests = list(tmp_path.rglob('manifest.json'))
    assert manifests, 'a prepared run carries a manifest'
    document = json.loads(manifests[0].read_text())
    assert 'osmotic' in manifests[0].read_text() and 'input_snapshot_sha256' not in document
    # The shared prepared-run record: layout 4, the referenced inputs by name and path, and the repository script the
    # one stage runs, named with its version -- not a copy of it and not a digest.
    assert document['layout_version'] == 4
    assert document['stage_scripts']['Osmotic series'] == {'name': 'osmotic_simulation', 'version': 2}
    assert document['tools']['polyply']['version_output'].startswith('polyply version 1.')
    kinds = {entry['label']: entry for entry in document['inputs']}
    assert set(osmotic.SOLUTE_FILES) <= set(kinds)
    assert kinds['martini_v3.0.0.itp']['kind'] == 'published'
    assert 'input_snapshot_sha256' not in document, 'a named record carries no change-detection digest'
    # And the series itself, which is what the runner reads: the ordered conditions and the retry ceiling.
    series = json.loads((stage / 'conditions.json').read_text())
    assert [item['molality'] for item in series['conditions']] == [1.0]
    assert series['attempts_max'] == osmotic.DEFAULTS['osmotic_attempts_max']


def test_a_zero_molality_condition_says_it_is_a_control(tmp_path):
    """A run that measures the floor should not look like a run whose solute count went missing."""
    osmotic.prepare(tmp_path, {'molecule_id': 'Maltose', 'solute_root': str(solute_root(tmp_path)),
                               'mapping_snapshot': MAPPING, 'settings': {'molalities': [0.0, 1.0]}})

    control = (tmp_path / 'inputs' / 'conditions' / '00_0molal' / 'control.json').read_text()
    assert 'pure solvent' in control and 'zero by construction' in control


def test_the_stage_contract_is_the_shared_shape():
    """`stage_tables` returns the stages as named entries and the inputs and outputs keyed by stage name, and the
    executor walks the three together."""
    stages, inputs, outputs = osmotic.PROTOCOL.stage_contract({'molecule_id': 'Maltose'})

    assert stages == osmotic.STAGES
    assert len(stages) == 1
    name = stages[0][0]                    # stage_tables yields (name, script) pairs
    assert inputs[name] == osmotic.STAGE_DEFS[0].inputs
    assert outputs[name] == osmotic.STAGE_DEFS[0].outputs
    assert 'conditions/*/prod/md_whole.xtc' in outputs[name]


def test_the_paper_scale_production_writes_the_frames_it_was_asked_for():
    """The trap this test exists for: `nstxtcout` is a *step* count, so an interval of 10 ps at dt 0.02 is 500 steps.
    The first version of the mdp divided the 500 ns *duration* by the interval and passed 50,000, which is 1 ns per
    frame -- a hundred times sparser than asked, and the same cost."""
    from detergent_validation.execution.adapters import osmotic_mdp

    mdps = osmotic_mdp.osmotic_mdps(temperature=308.15, solute_molecules=2, production_ps=500000.0,
                                    equilibration_ps=10000.0, output_interval_ps=10.0)

    def settings(text):
        out = {}
        for line in text.splitlines():
            if '=' in line:
                key, _, value = line.partition('=')
                out[key.strip()] = value.strip()
        return out

    md = settings(mdps['production'])
    assert float(md['dt']) == 0.02
    assert int(md['nsteps']) == 25_000_000                 # 500 ns at 20 fs
    assert int(md['nstxtcout']) == 500                     # 500 steps x 0.02 ps = 10 ps
    assert int(md['nsteps']) / int(md['nstxtcout']) == 50_000
    # The engine's own measurement of the confinement is PLUMED's now -- `plumed_walls` writes the wall's bias at
    # its own stride -- so the mdp declares no pull output interval, and asserting that it does not is what would
    # catch a stale `pull-*` line coming back with it.
    assert 'pull-nstfout' not in md
    assert 'pull' not in md
    # The confinement is PLUMED's, switched on at the mdrun call rather than from the mdp: `gmx grompp -h` mentions
    # PLUMED nowhere, and an mdp entry named `plumed` is two warnings against `-maxwarn 1`.
    assert not [key for key in md if key.startswith('plumed')]

    eq = settings(mdps['equilibration'])
    assert float(eq['dt']) == 0.005
    assert int(eq['nstxtcout']) == 2000                    # 2000 steps x 0.005 ps = 10 ps
    assert int(eq['nsteps']) / int(eq['nstxtcout']) == 1000


def test_an_output_interval_that_is_not_a_whole_number_of_steps_is_refused():
    """Silently flooring it would write frames at an interval nobody chose, and two conditions in a series would then
    have different windows -- which is what makes their averages incomparable."""
    import pytest
    from detergent_validation.execution.adapters import osmotic_mdp

    with pytest.raises(ValueError, match='whole number of'):
        osmotic_mdp.osmotic_mdps(temperature=308.15, solute_molecules=2, production_ps=1000.0,
                                 equilibration_ps=1000.0, output_interval_ps=0.017)
