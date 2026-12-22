"""The fit job: a mapping and a linked AA reference become a revision, and nothing is simulated.

What these tests pin is the shape of the job and the four claims the design makes about it (D2, D3,
D5, D6): it runs with a status and can be cancelled; it builds the mapped trajectory once per
(mapping, reference) pair and reuses it; each engine records the ensemble it saw; and the two checks
run as part of producing a revision without being able to fail it.

No test runs a real tool. The engines are stood in for at the seam the job itself uses -- the command
runner -- and each stub writes the artefact the job's own guard looks for: `ff_inter`'s
`<residue>.itp` for Fast-Forward, `gmx_out.itp` for BARTENDER. The mapped trajectory a stub writes is
a real one, so the two checks are exercised for real rather than stubbed a second time.

Nothing here reads the developer's workspace: the records, the work directories and the trajectory all
land under the isolated workspace the `dashboard` fixture selects.
"""
import copy
import json
import sys
import threading
import time
from pathlib import Path

import MDAnalysis as mda
import numpy as np
import pytest
from dashboard import martini3
from dashboard.execution.adapters import cg
from dashboard.models import mappings
from dashboard.models.bonded import fit_jobs, fitting, parameterization, topology_edit

from tests.harness.support import PROJECT_ROOT, parameterization_revision, saved_mapping

MOLECULES = PROJECT_ROOT / 'molecules'
REFERENCE = {'run_id': 'a' * 12, 'directory': '/nonexistent/reference', 'reference_sha256': 'ab' * 32,
             'record': {'reference_sha256': 'ab' * 32, 'frames': 20001,
                        'aa_reference': {'run_id': 'a' * 12, 'reference_sha256': 'ab' * 32,
                                         'molecule_identity': 'cd' * 32, 'temperature_k': 300.0,
                                         'production_ns': 10.0}}}


def write_frames(directory, beads, frames=5):
    """A real mapped trajectory: the names the mapping gives its beads, and a box per frame."""
    names = [bead['name'] for bead in beads]
    universe = mda.Universe.empty(len(names), trajectory=True)
    universe.add_TopologyAttr('name', names)
    universe.add_TopologyAttr('resname', ['LIG'])
    universe.add_TopologyAttr('resid', [1])
    positions = np.zeros((len(names), 3), dtype=np.float32)
    for index in range(len(names)):
        positions[index] = (index * 0.45, 0.0, 0.0)
    (directory / 'mapped.gro').parent.mkdir(parents=True, exist_ok=True)
    universe.atoms.positions = positions
    universe.atoms.write(str(directory / 'mapped.gro'))
    rng = np.random.default_rng(7)
    trajectory = np.asarray([positions + rng.normal(0.0, 0.02, positions.shape).astype(np.float32)
                             for _ in range(frames)], dtype=np.float32)
    universe.trajectory = mda.coordinates.memory.MemoryReader(trajectory, order='fac')
    with mda.Writer(str(directory / 'mapped.xtc'), n_atoms=len(names)) as writer:
        for _ in universe.trajectory:
            writer.write(universe.atoms)
    (directory / 'mapping_validation.json').write_text(json.dumps({'frames': frames, 'mode': 'stub'}))
    return frames


class Recorder:
    """The stand-in for a tool: it records the command and writes the artefact the job's guard wants."""

    def __init__(self, *, topology=None, fail_fit=False, frames=5):
        self.calls = []
        self.topology = topology or ('[ moleculetype ]\nDDM 1\n\n[ atoms ]\n1 C1 1 DDM B01 1 0 72\n'
                                     '2 C1 1 DDM B02 2 0 72\n\n[ bonds ]\n1 2 1 0.31 5000\n')
        self.fail_fit = fail_fit
        self.frames = frames

    def __call__(self, command, cwd, *, env=None, timeout=None, job_id=None, log=None):
        cwd = Path(cwd)
        self.calls.append({'command': [str(part) for part in command], 'cwd': str(cwd), 'env': dict(env or {})})
        if log:
            Path(log).parent.mkdir(parents=True, exist_ok=True)
            with Path(log).open('a') as fp:
                fp.write(' '.join(str(part) for part in command) + '\n')
        if 'scripts.sugar_mapping' in ' '.join(str(part) for part in command):
            model = json.loads((cwd / 'model.json').read_text())
            write_frames(cwd, model['beads'], self.frames)
        elif 'fit_topology.sh' in ' '.join(str(part) for part in command):
            if self.fail_fit:
                return None
            # What `refine_bonded.py` leaves behind: the model, and the fit's own interaction
            # topology under the name the run's readers and the analysis layer's sources look for.
            (cwd / env['FINAL_ITP']).write_text(self.topology)
            (cwd / f"{env['FINAL_ITP'].removesuffix('.itp')}_ff_inter.itp").write_text(self.topology)
            (cwd / 'bonded_fit.json').write_text(json.dumps({'temperature_k': 300.0, 'torsions': [],
                                                             'manual_overrides': []}))
        return None

    @property
    def mappers(self):
        return [call for call in self.calls if 'scripts.sugar_mapping' in ' '.join(call['command'])]

    @property
    def fitters(self):
        return [call for call in self.calls if 'fit_topology.sh' in ' '.join(call['command'])]


@pytest.fixture
def candidate():
    return saved_mapping()


def run_job(candidate, recorder, **kwargs):
    return fitting.start(candidate, engine='fast-forward', reference=REFERENCE, molecule_root=MOLECULES,
                         background=False, runner=recorder, **kwargs)


def test_a_fit_stores_a_revision_with_the_provenance_a_run_side_reading_needs(candidate):
    """D2/D3: the job's outputs are the terms, the diagnostics, the fit's provenance and the checks."""
    recorder = Recorder()
    record = run_job(candidate, recorder)

    assert record['status'] == 'completed'
    assert record['completed_steps'] == list(fitting.STEPS)
    assert record['revision'] == 1
    revision = parameterization.current(candidate)
    assert revision['engine'] == 'fast-forward'
    assert revision['options']['constraints_threshold'] == 10000.0
    assert revision['options']['temperature_k'] == 300.0
    assert revision['ensemble']['frames'] == 5, 'the frame count of the ensemble the engine saw'
    assert revision['ensemble']['source'].startswith('the mapped AA frames')
    assert revision['aa_reference']['run_id'] == REFERENCE['run_id']
    assert revision['temperature_source'] == 'the fit temperature this job was asked for'
    assert revision['refinement']['temperature_k'] == 300.0
    assert revision['engine_default_source'] == 'ff_inter'
    assert 'source' in revision['topology'] or '[ moleculetype ]' in revision['topology']
    assert revision['scientifically_validated'] is False
    assert record['revision_sha256'] == parameterization.revision_sha256(revision)


def test_a_pinned_form_survives_a_fit_and_the_pin_is_carried(candidate):
    """The engine writes a spring; the pinned rigid form is what gets stored, and the pin remains."""
    base_topology = (
        '[ moleculetype ]\nDDM 1\n\n[ atoms ]\n'
        '1 C1 1 DDM B01 1 0 72\n2 C1 1 DDM B02 2 0 72\n\n'
        '[ constraints ]\n1 2 1 0.31\n'
    )
    fitted_topology = (
        '[ moleculetype ]\nDDM 1\n\n[ atoms ]\n'
        '1 C1 1 DDM B01 1 0 72\n2 C1 1 DDM B02 2 0 72\n\n'
        '[ bonds ]\n1 2 1 0.32 6000\n'
    )
    base = parameterization.save(candidate, parameterization_revision(
        topology=base_topology, terms={'bonds': 0, 'angles': 0, 'dihedrals': 0},
        form_pins=[{'beads': ['B01', 'B02'], 'form': 'rigid'}]))
    recorder = Recorder(topology=fitted_topology)
    record = run_job(candidate, recorder, base_revision=1,
                     selection=[{'kind': 'constraints', 'beads': ['B01', 'B02']}])

    assert record['status'] == 'completed', record
    stored = parameterization.get(candidate, 2)
    assert stored['form_pins'] == [{'beads': ['B01', 'B02'], 'form': 'rigid'}]
    assert topology_edit.active_pair_form(stored['topology'], ['B01', 'B02']) == 'rigid'
    assert '1 2 1 0.32 6000' not in stored['topology'], 'the fitted spring was normalized to a constraint'
    assert '1 2 1 0.32' in stored['topology']
    assert parameterization.get(candidate, 1)['topology'] == base['topology']


def test_a_pinned_spring_is_refused_when_the_engine_wrote_only_a_constraint():
    topology = (
        '[ moleculetype ]\nDDM 1\n\n[ atoms ]\n'
        '1 C1 1 DDM B01 1 0 72\n2 C1 1 DDM B02 2 0 72\n\n'
        '[ constraints ]\n1 2 1 0.31\n'
    )
    with pytest.raises(ValueError, match='could not keep B01 – B02 as a spring'):
        fitting._apply_form_pins(topology, [{'beads': ['B01', 'B02'], 'form': 'spring'}],
                                 [{'kind': 'bonds', 'beads': ['B01', 'B02']}])


def test_a_fit_stores_the_mapped_starting_coordinates_with_the_revision(candidate):
    """A CG run can start from the frame the fit measured, without reading the AA trajectory again.

    The files are copied beside the revision and hashed into it, like the reference histograms: a work directory is
    scratch, and a re-fit overwrites it.
    """
    import hashlib

    recorder = Recorder()
    run_job(candidate, recorder)
    revision = parameterization.current(candidate)

    recorded = revision['coordinates']
    assert {entry['name'] for entry in recorded['files']} >= {'mapped.gro', 'mapped.xtc'}
    stored = parameterization.coordinates(candidate)
    assert stored['revision'] == revision['revision']
    for entry in stored['files']:
        path = stored['directory'] / entry['name']
        assert path.is_file(), entry['name']
        assert hashlib.sha256(path.read_bytes()).hexdigest() == entry['sha256'], entry['name']
        assert path.stat().st_size == entry['bytes'], entry['name']


def test_the_fit_forwards_its_constraint_threshold_to_the_engine(candidate):
    """The panel's number is the engine's number: the script reads it from the environment.

    It used to be recorded on the revision, displayed on the result card and used by the cross-check while
    `fit_topology.sh` hard-coded 10000 -- a revision that said 12500 and a topology fitted at 10000.
    """
    recorder = Recorder()
    record = run_job(candidate, recorder, options={'constraints_threshold': 12500})

    assert record['status'] == 'completed'
    # `ff_inter`'s parser declares `-constraints` an int: `12500.0` there dies with
    # `invalid int value: '12500.0'` before a single frame is fitted.
    assert recorder.fitters[0]['env']['RUN_SETTING_CONSTRAINTS_THRESHOLD'] == '12500'
    revision = parameterization.current(candidate)
    assert revision['options']['constraints_threshold'] == 12500
    assert isinstance(revision['options']['constraints_threshold'], int)


def test_a_fractional_constraint_threshold_becomes_a_whole_number():
    """The panel's input takes a decimal (`step="any"`); `ff_inter`'s `-constraints` takes none."""
    options = parameterization.normalise_options(saved_mapping(), {'constraints_threshold': 12500.6})

    assert options['constraints_threshold'] == 12501


def test_the_job_prepares_the_same_stage_three_directory_a_run_prepares(candidate):
    """One definition of the invocation: the job runs the repository stage script with this fit's temperature, in a
    directory holding what stage 3 reads -- and, like a run, it carries no copy of the code."""
    recorder = Recorder()
    record = run_job(candidate, recorder)
    stage = Path(record['work']) / '3_initial_CG'

    assert not (stage / 'fit_topology.sh').exists()
    for name in ('bonded.py', 'refine_bonded.py', 'prepare_ring_constraints.py'):
        assert not (stage / name).exists(), f'{name} belongs to the repository, not to the fit'
    for name in ('DDM_initial.itp', 'topol.top', 'initial.mdp'):
        assert (stage / name).is_file(), name
    fit = recorder.fitters[0]
    assert fit['command'] == ['bash', '-e', '-o', 'pipefail',
                              str(cg.SCRIPTS / 'fit_topology.sh')]
    assert fit['env']['RUN_SETTING_TEMPERATURE_K'] == '300.0', 'the run numbers travel as environment'
    assert fit['env']['PYTHON'] and fit['env']['PYTHONPATH']
    # The Martini force field is installed once in the workspace and read where it lives: the topology names it by a
    # path relative to this scratch tree, so neither the tree nor a prepared run carries a copy of it.
    assert not (stage / 'martini_v3.0.0.itp').exists()
    include = martini3.include(cg.MARTINI_FF, stage)
    assert f'#include "{include}"' in (stage / 'topol.top').read_text()
    assert not Path(include).is_absolute() and (stage / include).is_file()
    assert not (stage.parent / '2_mapping' / 'sugar_mapping.py').exists()
    assert (stage.parent / '2_mapping' / 'mapped.xtc').is_file()
    assert recorder.mappers[0]['command'][1:3] == ['-m', 'dashboard.execution.scripts.sugar_mapping']


def test_the_mapped_frames_are_built_once_for_a_pair_and_reused_afterwards(candidate):
    """`work/<mapping>-<reference>/`: the second fit of the same pair reuses the frames, which is what
    makes "building the mapped trajectory if the AA reference has none" minutes paid once."""
    first = Recorder()
    run_job(candidate, first)
    second = Recorder()
    record = run_job(candidate, second)

    assert len(first.mappers) == 1 and first.fitters
    assert second.mappers == [], 'the frames already exist and the mapper refuses to overwrite them'
    assert second.fitters, 'and the fit still runs'
    assert record['revision'] == 2
    assert [item['revision'] for item in parameterization.document(candidate)['revisions']] == [1, 2]


def test_a_bartender_fit_reads_the_terms_the_tool_wrote_in_its_own_work_root(candidate, monkeypatch):
    """A second engine reuses the frames Fast-Forward already mapped, and the fit's file is read where BARTENDER
    writes it: `gmx_out.itp` in the work root, never in `3_initial_CG/`. Reading the stage directory was why a
    successful Glucose fit still failed with 'did not write gmx_out.itp'."""
    from dashboard.analysis.runs import bartender_fit

    first = Recorder()
    run_job(candidate, first)
    work = fitting.work_dir(candidate, REFERENCE['run_id'])
    asked = []

    def writes_the_terms(directory, payload=None, runner=None):
        asked.append(Path(directory))
        (Path(directory) / 'gmx_out.itp').write_text('[ bonds ]\n1 2 1 0.30 5000\n')

    monkeypatch.setattr(bartender_fit, 'run', writes_the_terms)
    second = Recorder()
    record = fitting.start(candidate, engine='bartender', reference=REFERENCE, molecule_root=MOLECULES,
                           background=False, runner=second)

    assert second.mappers == []
    assert asked == [work], 'the tool runs in the work root, where its inputs are'
    assert record['status'] == 'completed'
    assert parameterization.current(candidate)['engine'] == 'bartender'
    assert parameterization.current(candidate)['ensemble']['trajectory'] == '1_AA-reference/prod/lig.xtc'
    stage = work / '3_initial_CG'
    assert not (stage / 'gmx_out.itp').exists(), 'the tool never wrote one there'
    assert (stage / 'DDM_ff_inter.itp').is_file(), 'the model is written where the checks read it'
    assert (stage / 'DDM.itp').read_text() == (stage / 'DDM_ff_inter.itp').read_text()


def test_the_engine_that_read_no_frames_is_gone_from_the_job_as_well_as_the_panel(candidate):
    """The button and the model's engine list go together: a job may not be started for the removed engine.

    It read the mapping alone, so it was the one engine a test could run without an ensemble -- and the one revision
    nobody had fitted. A caller still naming it gets the same refusal an unknown engine gets, rather than a job.
    """
    with pytest.raises(ValueError, match='Unknown fitting engine'):
        fitting.start(candidate, engine='reference-informed', molecule_root=MOLECULES,
                      background=False, runner=Recorder())
    assert fitting.jobs(candidate) == [], 'a refused engine leaves no job behind'


def test_the_two_checks_are_published_with_the_revision_and_question_the_terms(candidate):
    """D6: `dihedral-fit` and `bonded-cross-check` need no CG trajectory, so they run as part of
    producing a fit. Both sides of the cross-check read the same mapped frames the fit read."""
    recorder = Recorder()
    run_job(candidate, recorder)
    checks = parameterization.current(candidate)['checks']

    assert set(checks) == {'dihedral-fit', 'bonded-cross-check'}
    assert 'error' not in checks['bonded-cross-check']
    assert checks['bonded-cross-check']['threshold'] == 10000.0
    assert checks['bonded-cross-check']['estimate_from'] == '2_mapping/mapped.xtc'
    assert checks['dihedral-fit']['measured_from'] == '2_mapping/mapped.xtc'


def test_the_checks_read_the_fits_interaction_topology_and_not_the_coordinate_seed(candidate):
    """Both checks read `3_initial_CG/*_ff_inter.itp` when it is there, and the seed beside it when it
    is not -- which is why every engine that fits writes its model under that name: the analysis layer
    copies sources by pattern (`kinds.TABLE[name].sources`), so a model written under any other name is
    never handed to the check that would question it.
    """
    from dashboard.analysis.runs import bonded_estimate, dihedral_fit

    recorder = Recorder()
    record = run_job(candidate, recorder)
    work = Path(record['work'])
    stage = work / '3_initial_CG'

    assert dihedral_fit.publish(work, {})['ours_from'] == '3_initial_CG/DDM_ff_inter.itp'
    assert bonded_estimate.cross_check(work, {})['ours_from'] == '3_initial_CG/DDM_ff_inter.itp'

    (stage / 'DDM_ff_inter.itp').unlink()
    # The seeded topology, whatever this mapping's ring pass left it called: the stub mapper writes no
    # `ring_targets.json`, so `prepare_ring_constraints.py` has nothing to rename it with.
    assert dihedral_fit.publish(work, {})['ours_from'].endswith('DDM_initial.itp'), \
        'and a run with nothing fitted is reported as reading the seed rather than as failing'


def test_a_check_that_cannot_run_is_recorded_and_does_not_fail_the_fit(candidate):
    """A check must not be able to fail the thing it questions: an analysis with no frames is recorded
    with its own reason, and the revision is still stored."""
    recorder = Recorder()
    record = run_job(candidate, recorder)
    assert record['status'] == 'completed'

    work = Path(record['work']) / '2_mapping' / 'mapped.xtc'
    work.unlink()
    report = fitting._checks('fast-forward', {'work': str(Path(record['work']))},
                             {'temperature_k': 300.0, 'constraints_threshold': 10000.0})

    assert report['dihedral-fit']['error'] == 'the mapped trajectory is absent, so neither check has frames to read'
    assert report['bonded-cross-check']['error'] == report['dihedral-fit']['error']


def test_an_engine_that_writes_nothing_fails_the_job_with_its_own_words(candidate):
    recorder = Recorder(fail_fit=True)
    with pytest.raises(RuntimeError, match='did not write DDM.itp'):
        run_job(candidate, recorder)
    assert parameterization.current(candidate) is None, 'a failed fit stores no revision'


def test_a_queued_job_can_be_cancelled_and_the_run_store_is_never_touched(candidate, dashboard):
    """D2: it runs with a status and can be cancelled, and it is listed in the panel and not in Runs."""
    recorder = Recorder()

    def cancel_before_the_fit(command, cwd, **kwargs):
        if 'fit_topology.sh' in ' '.join(str(part) for part in command):
            fitting.cancel(kwargs['job_id'])
        return recorder(command, cwd, **kwargs)

    # A synchronous caller learns that the job did not finish, and the record says the same thing.
    with pytest.raises(fitting.Cancelled):
        fitting.start(candidate, engine='fast-forward', reference=REFERENCE, molecule_root=MOLECULES,
                      background=False, runner=cancel_before_the_fit)

    listed = fitting.jobs(candidate)
    assert len(listed) == 1 and listed[0]['status'] == 'cancelled'
    assert listed[0]['cancelled_at'] and listed[0]['ended_at']
    assert parameterization.current(candidate) is None
    assert dashboard.coordinator.database().all() == [], 'a fit makes no MD and is not a run'


def test_a_cancelled_job_is_not_overwritten_by_the_step_it_was_in(candidate):
    """The status is read back before every step and every poll, so a cancellation that lands while a
    tool runs is seen rather than overwritten by a write of the record that predates it."""
    entered = threading.Event()
    release = threading.Event()

    def blocking(command, cwd, **kwargs):
        entered.set()
        release.wait(timeout=20)
        return None

    queued = fitting.start(candidate, engine='fast-forward', reference=REFERENCE, molecule_root=MOLECULES,
                           background=True, runner=blocking, timeout=60)
    assert entered.wait(timeout=20), 'the job reached the mapper step'
    fitting.cancel(queued['id'])
    release.set()

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline and fitting.job(queued['id'])['status'] == 'running':
        time.sleep(0.05)
    record = fitting.job(queued['id'])

    assert record['status'] == 'cancelled', 'a step that completes after a cancel does not reopen the job'
    assert record['cancelled_at'] and record['revision'] is None
    assert parameterization.current(candidate) is None


def test_a_queued_job_runs_in_a_thread_and_is_listed_while_it_does(candidate, monkeypatch):
    """The default is a thread the panel polls: `start` returns the record and does not block."""
    ran = threading.Event()

    def fake_execute(job_id, **kwargs):
        ran.set()
        return fitting.job(job_id)

    monkeypatch.setattr(fitting, 'execute', fake_execute)
    record = fitting.start(candidate, engine='fast-forward', reference=REFERENCE, molecule_root=MOLECULES,
                           timeout=60)

    assert record['id'] and record['status'] in fitting.STATUSES
    assert ran.wait(timeout=20)
    assert fitting.jobs(candidate)[0]['id'] == record['id']
    assert Path(record['log']).is_file()


def test_a_finished_job_is_not_cancellable(candidate):
    recorder = Recorder()
    record = run_job(candidate, recorder)
    assert fitting.cancel(record['id'])['status'] == 'completed'
    assert fitting.job(record['id'])['status'] == 'completed'


def test_the_jobs_are_listed_for_the_mapping_that_owns_them(candidate):
    recorder = Recorder()
    first = run_job(candidate, recorder)
    second = run_job(candidate, recorder)

    listed = [record['id'] for record in fitting.jobs(candidate)]
    assert set(listed) == {first['id'], second['id']}
    assert fitting.jobs(candidate, limit=1)[0]['id'] in (first['id'], second['id'])
    renamed = saved_mapping(name='DDM · another')
    assert [record['id'] for record in fitting.jobs(renamed)] == listed, 'a rename is the same model'
    changed = copy.deepcopy(candidate)
    changed['beads'][0]['name'] = 'B99'
    assert fitting.jobs(changed) == [], 'a different model has its own jobs'
    assert fitting.job(first['id'])['engine'] == 'fast-forward'
    with pytest.raises(KeyError):
        fitting.job('0' * 16)


def test_the_jobs_are_listed_by_the_hashes_a_hash_addressed_caller_holds(candidate):
    """A route holds hashes, not a mapping, so `jobs` owns the filter -- and the limit follows it.

    `content_hash` answers compatibility (a rename keeps its jobs) and `mapping_hash` answers provenance
    (the candidate a job was queued for, which is all a caller can know before the job saves a record).
    `second` is the newer job and belongs to another model: a limit applied before the filter would
    answer nothing here, hiding this model's own job behind another model's newer one.
    """
    recorder = Recorder()
    first = run_job(candidate, recorder)
    other = saved_mapping(name='DDM · another')
    other['beads'][0]['label'] = 'v'
    second = run_job(other, recorder)
    content = mappings.content_identity(candidate)

    assert [record['id'] for record in fitting.jobs(content_hash=content)] == [first['id']]
    assert [record['id'] for record in fitting.jobs(
        mapping_hash=mappings.candidate_identity(candidate))] == [first['id']]
    assert [record['id'] for record in fitting.jobs(content_hash=content, limit=1)] == [first['id']]
    assert [record['id'] for record in fitting.jobs()] == [second['id'], first['id']]


def test_a_job_names_its_engine_and_refuses_one_it_does_not_have(candidate):
    with pytest.raises(ValueError, match='Unknown fitting engine'):
        fitting.start(candidate, engine='gromacs', reference=REFERENCE, molecule_root=MOLECULES,
                      background=False, runner=Recorder())
    with pytest.raises(ValueError, match='link an AA reference'):
        fitting.start(candidate, engine='fast-forward', molecule_root=MOLECULES, background=False,
                      runner=Recorder())


def test_the_options_a_job_records_are_the_mappings_and_never_a_free_hand():
    """D4a: the mapping owns the torsion model, and a revision that a run will read cannot carry a
    scale the mapping's own validator would refuse."""
    candidate = saved_mapping()
    candidate['bonded_options'] = {'torsion_model': 'circular-harmonic', 'torsion_scale': 1.2}
    options = parameterization.normalise_options(candidate, {})
    assert options['torsion_model'] == 'circular-harmonic' and options['torsion_scale'] == 1.2

    with pytest.raises(ValueError, match='Torsion stiffness scale'):
        parameterization.normalise_options(candidate, {'torsion_scale': 9})
    with pytest.raises(ValueError, match='Unknown parameterization option'):
        parameterization.normalise_options(candidate, {'threads': 4})


def test_a_reference_that_cannot_be_resolved_is_refused_before_a_job_is_queued(candidate):
    """D4: a model whose reference is gone says so rather than silently fitting against nothing."""
    with pytest.raises(ValueError, match='Invalid AA source run ID'):
        fitting.resolve_reference('../not-a-run-id')
    with pytest.raises((ValueError, FileNotFoundError, OSError)):
        fitting.resolve_reference('not-a-run-id')
    with pytest.raises((ValueError, FileNotFoundError, OSError)):
        fitting.resolve_reference('f' * 12, runs_root=Path('/nonexistent/runs'))


def test_a_job_is_found_by_its_own_id_whatever_its_mapping_hash_says(candidate):
    """The poll's key. `content_hash` is a mapping's history; `job_id` is the job the panel queued."""
    recorder = Recorder()
    first = run_job(candidate, recorder)
    second = run_job(candidate, recorder)

    assert [record['id'] for record in fitting.jobs(job_id=first['id'])] == [first['id']]
    assert [record['id'] for record in fitting.jobs(job_id=second['id'])] == [second['id']]
    assert fitting.jobs(job_id='0' * 16) == []


def test_a_keyed_poll_reads_one_record_not_the_whole_job_directory(candidate, monkeypatch):
    """The panel's 3 s poll names its job, so it must not glob and parse every other job's file."""
    recorder = Recorder()
    first = run_job(candidate, recorder)
    run_job(candidate, recorder)
    seen = []
    original = json.loads

    def counting(text, *args, **kwargs):
        seen.append(text)
        return original(text, *args, **kwargs)

    monkeypatch.setattr(fit_jobs.json, 'loads', counting)
    assert [record['id'] for record in fitting.jobs(job_id=first['id'])] == [first['id']]
    assert len(seen) == 1, 'the keyed answer reads the one record it names'


def _await_terminal(job_id, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        record = fitting.job(job_id)
        if record.get('status') in ('completed', 'failed', 'cancelled'):
            return record
        time.sleep(0.05)
    raise AssertionError(f'fit job {job_id} did not finish within {timeout:g} s')


def test_a_failing_tool_writes_its_stderr_to_the_job_log_and_the_record_names_the_cause(candidate, dashboard,
                                                                                        monkeypatch):
    """Measured on Glucose job 55f1c70debc74bea: `capture_output=True` dropped BARTENDER's
    `panic: dcd file  error: EOF`, so the panel showed an empty log and only "returned non-zero exit status 2".
    The engine now runs through the job's own runner."""
    from dashboard.analysis.runs import bartender_fit

    work = fitting.work_dir(candidate, REFERENCE['run_id'])
    write_frames(work / '2_mapping', candidate['beads'], frames=2)

    def failing(work, payload=None, runner=None):
        assert runner is not None, 'the job hands BARTENDER its own runner, or its output is lost'
        runner(['bash', '-c', 'echo "panic: dcd file  error: EOF" >&2; exit 2'], work)

    monkeypatch.setattr(bartender_fit, 'run', failing)
    record = fitting.start(candidate, engine='bartender', reference=REFERENCE, molecule_root=MOLECULES)
    ended = _await_terminal(record['id'])

    assert ended['status'] == 'failed'
    assert 'exited 2' in ended['error'], 'the record says what failed, not only an exit status'
    assert 'panic: dcd file  error: EOF' in ended['error']
    assert 'panic: dcd file  error: EOF' in ended['log_tail']
    assert 'panic: dcd file  error: EOF' in Path(ended['log']).read_text()
    assert parameterization.current(candidate) is None


def _bartender_work(tmp_path, frames=4):
    """The work root a fit runs in, with an atomistic reference, the mapping's model, and the CG topology.

    The trajectory is the ligand's own shape: one heavy atom sits among hydrogens, so the heavy-atom block the pass
    keeps is a proper subset, and one bead is a virtual site the ensemble has to read through its parents.
    """
    work = tmp_path / 'work'
    reference = work / '1_AA-reference' / 'prod'
    for directory in (reference, work / '2_mapping', work / '3_initial_CG'):
        directory.mkdir(parents=True)
    universe = mda.Universe.empty(6, trajectory=True)
    universe.add_TopologyAttr('name', ['C1', 'C2', 'C3', 'C4', 'H1', 'C5'])
    universe.add_TopologyAttr('resname', ['LIG'])
    universe.add_TopologyAttr('resid', [1])
    start = np.array([[0.00, 0.00, 0.00], [0.15, 0.00, 0.00], [0.30, 0.10, 0.00],
                      [0.45, 0.10, 0.05], [0.20, 0.30, 0.10], [0.60, 0.20, 0.00]], dtype=np.float32)
    universe.atoms.positions = start
    universe.atoms.write(str(reference / 'lig.gro'))
    rng = np.random.default_rng(3)
    positions = np.asarray([start + rng.normal(0.0, 0.02, start.shape).astype(np.float32)
                            for _ in range(frames)], dtype=np.float32)
    universe.trajectory = mda.coordinates.memory.MemoryReader(positions, order='fac')
    with mda.Writer(str(reference / 'lig.xtc'), n_atoms=6) as writer:
        for _ in universe.trajectory:
            writer.write(universe.atoms)
    beads = [{'name': 'R1', 'atoms': [1, 2]}, {'name': 'R2', 'atoms': [3]}, {'name': 'R3', 'atoms': [4]},
             {'name': 'VS', 'virtual_site': {'function': 1, 'parents': ['R1', 'R2']}, 'type': 'TC4'},
             {'name': 'TAIL', 'atoms': [5]}]
    (work / '2_mapping' / 'model.json').write_text(json.dumps({'molecule_id': 'LIG', 'beads': beads}))
    (work / '2_mapping' / 'mapping.ndx').write_text('[ R1 ]\n1\n')
    (work / '3_initial_CG' / 'LIG1_ff_inter.itp').write_text(
        '[ moleculetype ]\nLIG1 1\n\n[ atoms ]\n1 C1 1 LIG R1 1 0 54\n2 C2 1 LIG R2 2 0 54\n'
        '3 C3 1 LIG R3 3 0 54\n4 TC4 1 LIG VS 4 0 0\n5 C5 1 LIG TAIL 5 0 72\n\n'
        '[ constraints ]\n1 2 1 0.310\n2 3 1 0.299\n3 5 1 0.359\n')
    return work, beads


def _frozen_ensemble(structure, trajectory, beads):
    """The per-pair loop the one-pass ensemble replaced, kept here as the oracle it has to reproduce.

    It reopens the trajectory and reads every frame for itself, bead by bead and pair by pair.
    """
    universe = mda.Universe(str(structure), str(trajectory))
    heavy = [atom.index for atom in universe.atoms if not atom.name.startswith('H')]
    heavy_to_all = {position: index for position, index in enumerate(heavy, 1)}
    groups = {bead['name']: [heavy_to_all[int(index)] for index in bead.get('atoms') or []]
              for bead in beads if not bead.get('virtual_site')}
    for bead in beads:
        if bead.get('virtual_site'):
            groups[bead['name']] = [index for parent in bead['virtual_site'].get('parents', [])
                                    for index in groups.get(parent, [])]
    names = [bead['name'] for bead in beads if not bead.get('virtual_site')]
    series = [(first, second) for index, first in enumerate(names) for second in names[index + 1:]]
    collected = {pair: [] for pair in series}
    for _ in universe.trajectory:
        centres = {name: universe.atoms[indices].positions.mean(axis=0) / 10.0 for name, indices in groups.items()}
        for pair in series:
            collected[pair].append(float(np.linalg.norm(centres[pair[0]] - centres[pair[1]])))
    return {'-'.join(pair): {'mean_nm': float(np.mean(values)), 'sd_nm': float(np.std(values)), 'frames': len(values)}
            for pair, values in collected.items()}


def test_the_ring_pair_ensemble_is_the_frames_the_fit_already_read(tmp_path, monkeypatch):
    """`run` read the atomistic trajectory twice: once to write BARTENDER's multi-PDB, once for the ring-pair
    ensemble. It keeps the blocks the first read holds now, and this is that ensemble against the per-pair loop it
    replaced -- bit for bit, because a mean ring length reaches `difference_pct` in the record.

    The tool is not run: its invocation is pinned elsewhere, and what this reads is the measurement around it.
    """
    from dashboard.analysis.runs import bartender_fit

    work, beads = _bartender_work(tmp_path)
    monkeypatch.setattr('dashboard.execution.tools.tool_path', lambda _name: str(tmp_path / 'bartender'))

    def nothing(command, cwd, *, timeout=None, env=None):
        return None

    record = bartender_fit.run(work, {}, runner=nothing)
    structure, trajectory = work / '1_AA-reference' / 'prod' / 'lig.gro', work / '1_AA-reference' / 'prod' / 'lig.xtc'

    assert record['ensemble'] == _frozen_ensemble(structure, trajectory, beads)
    assert set(record['ensemble']) == {'R1-R2', 'R1-R3', 'R1-TAIL', 'R2-R3', 'R2-TAIL', 'R3-TAIL'}
    assert record['ensemble']['R1-TAIL']['frames'] == 4


def test_the_job_log_keeps_only_its_tail(tmp_path):
    """A tool that prints a lot cannot grow a job log without bound; the panel reads a tail anyway."""
    log = tmp_path / 'job.log'
    fitting.run_command([sys.executable, '-c', "print('x' * 70000); print('the tail')"],
                        tmp_path, log=log, timeout=60)
    text = log.read_text()

    assert len(text) <= fitting.LOG_LIMIT
    assert 'the tail' in text, 'the end of the output is what a reader diagnoses from'


class MeasuringRecorder(Recorder):
    """Stand-in for the reference measurement: the same mapper and fit script, plus the histograms it writes.

    The interaction files are named from the comments actually present in the staged topology, so a topology that
    was not annotated measures no bonded interaction and the job's own guard refuses it.
    """

    def __call__(self, command, cwd, *, env=None, timeout=None, job_id=None, log=None):
        result = super().__call__(command, cwd, env=env, timeout=timeout, job_id=job_id, log=log)
        joined = ' '.join(str(part) for part in command)
        if 'fit_topology.sh' in joined and not self.fail_fit:
            text = (Path(cwd) / env['INITIAL_ITP']).read_text()
            section = None
            for line in text.splitlines():
                body = line.split(';', 1)[0].strip()
                if body.startswith('['):
                    section = body.strip('[] ').lower()
                elif section in ('bonds', 'angles', 'dihedrals') and ';' in line:
                    label = line.split(';', 1)[1].strip()
                    (Path(cwd) / f'{label}_{section}_distr.dat').write_text('interaction')
            (Path(cwd) / '1_B01_1_B02_distances_distr.dat').write_text('pair')
        return result


def initial_payload(candidate):
    """The automatic builder's revision shape: terms, no AA reference, no frames."""
    return {
        'engine': 'initial', 'engine_default_source': 'published',
        'topology': ('[ moleculetype ]\nDDM 1\n\n[ atoms ]\n1 C1 1 DDM B01 1 0 72\n'
                     '2 C1 1 DDM B02 2 0 72\n\n[ bonds ]\n1 2 1 0.31 5000\n'),
        'options': parameterization.normalise_options(candidate),
        'ensemble': {'frames': None, 'source': ['the saved mapping and its molecule coordinates']},
        'aa_reference': None, 'checks': {}, 'builder_version': '0.1', 'engine_terms': [],
    }


def test_a_reference_measurement_keeps_the_terms_and_attaches_the_aa_reference(candidate):
    """The auto terms stay byte-for-byte; a new revision gains frames, reference and histograms."""
    parameterization.save_initial(candidate, initial_payload(candidate))
    before = parameterization.current(candidate)
    recorder = MeasuringRecorder()

    record = fitting.start_reference(candidate, base_revision=1, reference=REFERENCE,
                                     molecule_root=MOLECULES, background=False, runner=recorder)

    assert record['status'] == 'completed'
    assert record['operation'] == 'reference-measurement'
    assert record['completed_steps'] == list(fitting.MEASURE_STEPS)
    revision = parameterization.current(candidate)
    assert revision['revision'] == 2
    assert revision['engine'] == 'initial'
    assert revision['topology'] == before['topology']
    assert revision['engine_terms'] == before['engine_terms']
    assert revision['base_revision'] == 1
    assert revision['aa_reference']['run_id'] == REFERENCE['run_id']
    assert revision['ensemble']['frames'] == 5
    assert revision['reference_measurement']['histograms'] == 2
    assert 'AA reference' in parameterization.describe(revision)
    assert {entry['name'] for entry in revision['distributions']['files']} == {
        '1_B01_1_B02_distances_distr.dat', 'B01_B02_bonds_distr.dat'}
    assert {entry['name'] for entry in revision['coordinates']['files']} == {'mapped.gro', 'mapped.xtc'}
    assert not revision['checks']
    seed = next((Path(record['work']) / '3_initial_CG').glob('*_initial.itp')).read_text()
    assert '; B01_B02' in seed, 'the measurement stages the annotated topology the assessment will read'


def test_a_reference_measurement_refuses_a_missing_interaction_baseline(candidate):
    """A topology with bonded rows and only pairwise histograms would fail later at assessment; refuse it here."""
    parameterization.save_initial(candidate, initial_payload(candidate))

    class PairOnly(Recorder):
        def __call__(self, command, cwd, *, env=None, timeout=None, job_id=None, log=None):
            result = super().__call__(command, cwd, env=env, timeout=timeout, job_id=job_id, log=log)
            if 'fit_topology.sh' in ' '.join(str(part) for part in command) and not self.fail_fit:
                (Path(cwd) / '1_B01_1_B02_distances_distr.dat').write_text('pair')
            return result

    with pytest.raises(RuntimeError, match='no bond, angle or dihedral histograms'):
        fitting.start_reference(candidate, base_revision=1, reference=REFERENCE,
                                molecule_root=MOLECULES, background=False, runner=PairOnly())
    assert parameterization.current(candidate)['revision'] == 1


def test_a_reference_measurement_refuses_fitted_terms(candidate):
    """A fit's terms belong to the reference they were fitted against; measuring another would misstate them."""
    run_job(candidate, Recorder())
    jobs_before = len(fitting.jobs())
    with pytest.raises(ValueError, match='fitted revision'):
        fitting.start_reference(candidate, base_revision=1, reference=REFERENCE,
                                molecule_root=MOLECULES, background=False, runner=Recorder())
    assert len(fitting.jobs()) == jobs_before
