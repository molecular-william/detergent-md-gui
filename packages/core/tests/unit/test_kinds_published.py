"""The kind table as the layers read it: `default_for(run_type)` and the queue route's payload contract.

The coordinator queues `default_for(run_type)` when a run's stages finish, so a name that leaves `default_for` is
an analysis an AA-CG run stops publishing without anyone noticing.

One of these tests is about not being a second copy of a truth that lives elsewhere. The `payload` a kind declares
is what its queue route (`web/routes/analyses.py::queue_analysis`) actually validates, and the route is read here --
its source is parsed -- rather than restated, so the two cannot drift.
"""
import ast
import inspect
import textwrap

import pytest
from dashboard import features
from dashboard.analysis import kinds


def _payload_keys_read(node, name='payload'):
    """Every body key `node` reads from a `payload` object: `payload.get(k)`, `payload[k]`, `k in payload`.

    Deliberately narrow. A dict *literal* that writes into a new payload (`{**payload, 'molecule_id': ...}`)
    is a key the route produces, not one it demands, so it is not collected -- only reads are.
    """
    keys = set()
    for child in ast.walk(node):
        if (isinstance(child, ast.Call) and isinstance(child.func, ast.Attribute) and child.func.attr == 'get'
                and isinstance(child.func.value, ast.Name) and child.func.value.id == name
                and child.args and isinstance(child.args[0], ast.Constant) and isinstance(child.args[0].value, str)):
            keys.add(child.args[0].value)
        elif (isinstance(child, ast.Subscript) and isinstance(child.value, ast.Name)
              and child.value.id == name and isinstance(child.slice, ast.Constant)
              and isinstance(child.slice.value, str)):
            keys.add(child.slice.value)
        elif (isinstance(child, ast.Compare) and isinstance(child.left, ast.Constant)
              and isinstance(child.left.value, str) and any(isinstance(op, ast.In) for op in child.ops)
              and any(isinstance(other, ast.Name) and other.id == name for other in child.comparators)):
            keys.add(child.left.value)
    return keys


@pytest.fixture(autouse=True)
def _installed_features():
    """The validation rows are registered by the feature, so the table is complete before a test reads it."""
    features.ensure()


def _validator_payload_keys():
    """Which kinds a feature supplies a body contract for, and the body keys its validator reads."""
    found = {}
    for name in kinds.TABLE:
        validator = features.kind_payload_for(name)
        if validator is None:
            continue
        function = ast.parse(textwrap.dedent(inspect.getsource(validator))).body[0]
        assert isinstance(function, ast.FunctionDef), f'{name}: the validator is no longer a plain function'
        found[name] = _payload_keys_read(function, 'body')
    return found


def test_the_kinds_with_a_payload_are_the_features_own():
    """The validation report, the mapping comparison and the pdc kinds with a body: `pdc-structure`'s thresholds and
    `pdc-comparison`'s pinned runs. Everything else takes any object.

    The mapping comparison reads nothing out of the body -- it derives its payload from the run -- so its entry is
    the empty set, which is why the assertion is over the names rather than over keys. The two pdc kinds hand the
    body to their producer's own `validate_payload` (the ranges and the pin contract live there), so their sets are
    empty here too.
    """
    assert set(_validator_payload_keys()) == {'carbohydrate-validation', 'mapping-consistency', 'pdc-structure',
                                              'pdc-comparison'}


def test_default_for_cg_is_its_fit_checks_and_the_energy_test():
    """D5: the fit checks read stages 2 and 3 only, and the energy test reads the production `.edr` -- no trajectory.

    All three are available as soon as their own source exists, so they run with every AA-CG run as analyses rather
    than inside a stage.
    """
    assert set(kinds.default_for('cg')) == {'bonded-cross-check', 'dihedral-fit', 'energy-conservation',
                                            'ff-interactions'}
    assert kinds.default_for('cg') == [name for name, row in kinds.TABLE.items()
                                       if 'cg' in row.default_for_run_types]
    for name in ('bonded-cross-check', 'dihedral-fit', 'energy-conservation', 'ff-interactions'):
        assert kinds.TABLE[name].default_for_run_types == ('cg',), name
    for name in ('bonded-cross-check', 'dihedral-fit'):
        assert all(source.startswith(('2_mapping/', '3_initial_CG/'))
                   for source in kinds.TABLE[name].sources), f'{name}: a source outside stages 2 and 3'
    energy = kinds.TABLE['energy-conservation']
    assert all(source.endswith('.edr') for source in energy.sources), 'the energy test reads only .edr files'


def test_the_kind_that_needs_a_cg_trajectory_defaults_to_no_run_type():
    """The counter-example the field's own sentence names: validation reads `4_CG_sim/prod/lig_CG.*`."""
    validation = kinds.TABLE['carbohydrate-validation']
    assert any(source.startswith('4_CG_sim/') for source in validation.sources)
    assert validation.default_for_run_types == ()
    assert 'carbohydrate-validation' not in kinds.default_for('cg')


def test_a_run_type_nobody_defaulted_a_kind_for_gets_an_empty_list():
    """A run type that owes no analysis gets an empty list rather than an error."""
    for run_type in ('aa_only', 'composition', 'osmotic', 'not-a-run-type'):
        assert kinds.default_for(run_type) == [], run_type


def test_default_for_pdc_is_its_structure_its_dynamics_its_energy_and_the_overview():
    """A completed pdc run queues its own records without being asked: structure, protein dynamics, energy, overview."""
    assert set(kinds.default_for('pdc')) == {'pdc-structure', 'pdc-dynamics', 'pdc-interaction-energy',
                                             'trajectory-overview'}
    for name in ('pdc-structure', 'pdc-dynamics', 'pdc-interaction-energy', 'trajectory-overview'):
        assert kinds.TABLE[name].default_for_run_types == ('pdc',), name


def test_the_mapped_trajectory_kinds_skip_a_non_revision_cg_run(tmp_path):
    """A reference- or composition-kind CG run owes the same kinds but has no `2_mapping/` frames.

    Their producers record `skipped` with the reason instead of failing on a missing file, and a revision-kind run
    is not skipped.
    """
    import json

    from dashboard.analysis.runs import layout

    def staged(name, body):
        directory = tmp_path / name
        directory.mkdir()
        (directory / 'manifest.json').write_text(json.dumps(body))
        return directory

    layout.require_revision_parameterization(staged('old', {'stages': []}), 'The bonded cross-check')
    with pytest.raises(layout.NoTrajectory, match='reference parameterization'):
        layout.require_revision_parameterization(
            staged('reference', {'parameterization': {'kind': 'reference'}}), 'The bonded cross-check')
    with pytest.raises(layout.NoTrajectory, match='composition parameterization'):
        layout.require_revision_parameterization(
            staged('composition', {'cg_model_kind': 'composition'}), 'The dihedral fit')
    layout.require_revision_parameterization(
        staged('revision', {'parameterization': {'kind': 'revision'}}), 'The bonded cross-check')
