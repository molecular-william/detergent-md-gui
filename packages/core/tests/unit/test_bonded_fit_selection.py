"""A fit that starts from a stored base revision and fits only the selected terms."""
from __future__ import annotations

import json
from pathlib import Path

import MDAnalysis as mda
import numpy as np
import pytest
from dashboard.models import mappings
from dashboard.models.bonded import fitting, parameterization

from tests.harness.support import PROJECT_ROOT, ddm_moleculetype, saved_mapping

MOLECULES = PROJECT_ROOT / 'molecules'
REFERENCE = {'run_id': 'a' * 12, 'directory': '/nonexistent/reference', 'reference_sha256': 'ab' * 32,
             'record': {'reference_sha256': 'ab' * 32, 'frames': 20001,
                        'aa_reference': {'run_id': 'a' * 12, 'reference_sha256': 'ab' * 32,
                                         'molecule_identity': 'cd' * 32, 'temperature_k': 300.0,
                                         'production_ns': 10.0}}}


def write_frames(directory, beads, frames=3):
    names = [bead['name'] for bead in beads]
    universe = mda.Universe.empty(len(names), trajectory=True)
    universe.add_TopologyAttr('name', names)
    universe.add_TopologyAttr('resname', ['LIG'])
    universe.add_TopologyAttr('resid', [1])
    positions = np.asarray([[index * 0.45, 0.0, 0.0] for index in range(len(names))], dtype=np.float32)
    universe.atoms.positions = positions
    universe.atoms.write(str(Path(directory) / 'mapped.gro'))
    rng = np.random.default_rng(7)
    trajectory = np.asarray([positions + rng.normal(0.0, 0.02, positions.shape).astype(np.float32)
                             for _ in range(frames)])
    universe.trajectory = mda.coordinates.memory.MemoryReader(trajectory, order='fac')
    with mda.Writer(str(Path(directory) / 'mapped.xtc'), n_atoms=len(names)) as writer:
        for _ in universe.trajectory:
            writer.write(universe.atoms)
    (Path(directory) / 'mapping_validation.json').write_text(json.dumps({'frames': frames}))


class Recorder:
    def __init__(self):
        self.calls = []
        self.staged = []

    def __call__(self, command, cwd, *, env=None, timeout=None, job_id=None, log=None):
        cwd = Path(cwd)
        joined = ' '.join(str(part) for part in command)
        self.calls.append({'command': joined, 'cwd': str(cwd), 'env': dict(env or {})})
        if 'scripts.sugar_mapping' in joined:
            model = json.loads((cwd / 'model.json').read_text())
            write_frames(cwd, model['beads'])
        elif 'fit_topology.sh' in joined:
            self.staged.append((cwd / env['INITIAL_ITP']).read_text())
            (cwd / env['FINAL_ITP']).write_text(ddm_moleculetype())
            (cwd / f"{env['FINAL_ITP'].removesuffix('.itp')}_ff_inter.itp").write_text(ddm_moleculetype())
            (cwd / 'bonded_fit.json').write_text(json.dumps({'temperature_k': 300.0, 'torsions': [],
                                                             'manual_overrides': []}))
        return None

    @property
    def fitters(self):
        return [call for call in self.calls if 'fit_topology.sh' in call['command']]


def candidate():
    return mappings.save_draft(saved_mapping())


def store_base(candidate_mapping):
    return parameterization.save_initial(candidate_mapping, {
        'engine': 'initial',
        'topology': ddm_moleculetype(),
        'options': {'constraints_threshold': 10000.0, 'temperature_k': 300.0,
                    'torsion_model': 'legacy', 'torsion_scale': 1.0},
        'ensemble': {'frames': None, 'source': ['the saved mapping']},
        'aa_reference': None,
        'engine_terms': [],
        'engine_default_source': 'published',
        'checks': {},
    })


SELECTION = [
    {'kind': 'bonds', 'beads': ['TAIL3', 'S1A']},
    {'kind': 'angles', 'beads': ['S1C', 'S1A', 'S1B']},
    {'kind': 'dihedrals', 'beads': ['S2B', 'S2C', 'S2A', 'S1B']},
]


def test_a_base_revision_fit_stages_the_base_topology_and_marks_only_the_selection():
    saved = candidate()
    base = store_base(saved)
    recorder = Recorder()

    record = fitting.start(saved, engine='fast-forward', reference=REFERENCE, molecule_root=MOLECULES,
                           background=False, runner=recorder, base_revision=1, selection=SELECTION)

    assert record['status'] == 'completed'
    assert record['base_revision'] == 1
    assert record['base_revision_sha256'] == parameterization.revision_sha256(base)
    assert record['selection'] == [
        {'kind': 'bonds', 'beads': ['S1A', 'TAIL3']},
        {'kind': 'angles', 'beads': ['S1B', 'S1A', 'S1C']},
        {'kind': 'dihedrals', 'beads': ['S1B', 'S2A', 'S2C', 'S2B']},
    ]
    env = recorder.fitters[0]['env']
    assert env['FIT_BASE_REVISION'] == '1' and env['FIT_SELECTION_ONLY'] == '1'
    staged = recorder.staged[0]
    assert '1 11 1 0.429374836245 5000 ; fit_1' in staged
    assert '2 1 3 1 49.887304076 25 ; fit_2' in staged
    assert '2 5 7 6 1 5 10 1 ; fit_3' in staged
    assert '2 5 1 0.429374836245 5000' in staged and ';' not in \
        next(line for line in staged.splitlines() if line.startswith('2 5 1 '))
    assert all(';' not in line for line in staged.splitlines()
               if line.startswith(('1 2 1 ', '1 3 1 ', '2 3 1 ', '9 10 1 ', '10 11 1 ')))
    revision = parameterization.current(saved)
    assert revision['base_revision'] == 1
    assert revision['selection'] == record['selection']


def test_fast_forward_may_fit_a_selected_constraint():
    saved = candidate()
    store_base(saved)
    recorder = Recorder()
    choice = [{'kind': 'constraints', 'beads': ['S1A', 'S1B']}]

    record = fitting.start(saved, engine='fast-forward', reference=REFERENCE, molecule_root=MOLECULES,
                           background=False, runner=recorder, base_revision=1, selection=choice)

    assert record['status'] == 'completed'
    assert record['selection'] == choice
    staged = recorder.staged[0]
    line = next(line for line in staged.splitlines()
                if line.split(';', 1)[0].strip() == '1 2 1 0.361013007037')
    assert line.endswith('; fit_1')


def test_a_fit_without_a_base_revision_keeps_the_fresh_seed_and_no_selection_flags():
    saved = candidate()
    recorder = Recorder()

    record = fitting.start(saved, engine='fast-forward', reference=REFERENCE, molecule_root=MOLECULES,
                           background=False, runner=recorder)

    assert record['base_revision'] is None and record['base_revision_sha256'] is None
    assert record['selection'] is None
    env = recorder.fitters[0]['env']
    assert 'FIT_BASE_REVISION' not in env and 'FIT_SELECTION_ONLY' not in env
    assert len(recorder.staged) == 1
    assert recorder.staged[0] != ddm_moleculetype(), 'the fresh mapping draft is staged, not a stored revision'
    assert 'fit_' not in recorder.staged[0], 'no Fit selection comments are written on the fresh path'
    revision = parameterization.current(saved)
    assert 'base_revision' not in revision and 'selection' not in revision


def test_base_revision_and_selection_travel_together_and_refine_refuses_bad_terms():
    saved = candidate()
    store_base(saved)
    selection = [{'kind': 'bonds', 'beads': ['S1A', 'TAIL3']}]

    def attempt(**kwargs):
        return fitting.start(saved, engine='fast-forward', reference=REFERENCE, molecule_root=MOLECULES,
                             background=False, runner=Recorder(), **kwargs)

    with pytest.raises(ValueError, match='given together'):
        attempt(base_revision=1)
    with pytest.raises(ValueError, match='given together'):
        attempt(selection=selection)
    with pytest.raises(ValueError, match='at least one'):
        attempt(base_revision=1, selection=[])
    with pytest.raises(ValueError, match='Fast-Forward fit'):
        fitting.start(saved, engine='bartender', reference=REFERENCE, molecule_root=MOLECULES,
                      background=False, runner=Recorder(), base_revision=1,
                      selection=[{'kind': 'constraints', 'beads': ['S1A', 'S1B']}])
    with pytest.raises(ValueError, match='Virtual sites'):
        attempt(base_revision=1, selection=[{'kind': 'virtual_sitesn', 'beads': ['S1VS']}])
    with pytest.raises(ValueError, match='does not exist'):
        attempt(base_revision=1, selection=[{'kind': 'bonds', 'beads': ['S1A', 'B99']}])
    with pytest.raises(ValueError, match='Duplicate'):
        attempt(base_revision=1, selection=[*selection, {'kind': 'bonds', 'beads': ['TAIL3', 'S1A']}])
    with pytest.raises(ValueError, match='not available'):
        attempt(base_revision=9, selection=selection)
    with pytest.raises(ValueError, match='positive integer'):
        attempt(base_revision=True, selection=selection)
    assert fitting.jobs(saved) == []


def test_a_base_revision_that_changed_after_queueing_is_refused():
    saved = candidate()
    base = store_base(saved)

    assert fitting._verified_base_revision(saved, {
        'base_revision': 1, 'base_revision_sha256': parameterization.revision_sha256(base)})['topology'] \
        == base['topology']
    with pytest.raises(ValueError, match='changed after the fit was queued'):
        fitting._verified_base_revision(saved, {'base_revision': 1, 'base_revision_sha256': '0' * 64})
    with pytest.raises(ValueError, match='no longer available'):
        fitting._verified_base_revision(saved, {'base_revision': 9, 'base_revision_sha256': '0' * 64})


def test_a_base_revision_bartender_fit_removes_a_stale_fitted_file_and_refits(monkeypatch):
    from dashboard.analysis.runs import bartender_fit

    saved = candidate()
    store_base(saved)
    work = fitting.work_dir(saved, REFERENCE['run_id'])
    work.mkdir(parents=True, exist_ok=True)
    fitted = work / bartender_fit.FITTED
    fitted.write_text('[ bonds ]\n1 9 1 0.999 999\n')
    seen = {}

    def fresh_run(work_directory, payload=None, runner=None):
        seen['stale_exists'] = (Path(work_directory) / bartender_fit.FITTED).exists()
        seen['payload'] = dict(payload or {})
        (Path(work_directory) / bartender_fit.FITTED).write_text('[ bonds ]\n1 9 1 0.600 700\n')

    monkeypatch.setattr(bartender_fit, 'run', fresh_run)
    record = fitting.start(saved, engine='bartender', reference=REFERENCE, molecule_root=MOLECULES,
                           background=False, runner=Recorder(), base_revision=1,
                           selection=[{'kind': 'bonds', 'beads': ['S1A', 'TAIL3']}])

    assert record['status'] == 'completed'
    assert seen['stale_exists'] is False, 'the stale fitted topology is removed before the tool runs'
    assert seen['payload']['selection'] == [{'kind': 'bonds', 'beads': ['S1A', 'TAIL3']}]
    assert Path(seen['payload']['topology']).name == 'DDM_initial.itp'
    revision = parameterization.current(saved)
    assert '1 11 1 0.600 700' in revision['topology']
    assert '0.999' not in revision['topology']
    assert revision['base_revision'] == 1
