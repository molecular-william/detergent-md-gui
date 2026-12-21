"""The Optimisation panel's read-only join: revision terms, published readings and the descriptive hints."""
import math

from detergent_validation.models import optimisation

TOPOLOGY = (
    '[ moleculetype ]\nMOL 1\n\n[ atoms ]\n'
    '1 C1 1 MOL B01 1 0 72\n2 C1 1 MOL B02 2 0 72\n3 C1 1 MOL B03 3 0 72\n'
    '4 C1 1 MOL B04 4 0 72\n5 C1 1 MOL B05 5 0 72\n\n'
    '[ constraints ]\n1 2 1 0.30\n\n'
    '[ bonds ]\n2 5 1 0.41 3200\n\n'
    '[ angles ]\n1 2 5 1 105 25\n2 5 4 1 112 25\n\n'
    '[ dihedrals ]\n1 2 5 4 1 5 10 1\n'
)


def histogram(centres, width):
    x = [value for value in range(-179, 181, 2)]
    density = []
    for angle in x:
        total = 0.0
        for centre in centres:
            delta = (angle - centre + 180.0) % 360.0 - 180.0
            total += math.exp(-0.5 * (delta / width) ** 2)
        density.append(total)
    return {'x': x, 'density': density}


def mapping_consistency():
    return {'terms': [
        {'section': 'bonds', 'atoms': [1, 4], 'compared': True,
         'aa': {'mean': 0.410, 'std': 0.010, 'stderr': 0.001},
         'cg': {'mean': 0.418, 'std': 0.0116, 'stderr': 0.001},
         'overlap': 0.62, 'wasserstein': 0.018},
        {'section': 'angles', 'atoms': [0, 1, 4], 'compared': True,
         'aa': {'mean': 105.0, 'std': 5.0, 'stderr': 0.2},
         'cg': {'mean': 109.5, 'std': 5.25, 'stderr': 0.2},
         'overlap': 0.71, 'wasserstein': 2.1},
        {'section': 'angles', 'atoms': [1, 4, 3], 'compared': True,
         'aa': {'mean': 112.4, 'std': 4.0, 'stderr': 1.0},
         'cg': {'mean': 112.4, 'std': 4.0, 'stderr': 1.0},
         'overlap': 0.88, 'wasserstein': 0.8},
        {'section': 'dihedrals', 'atoms': [0, 1, 4, 3], 'compared': True,
         # Deliberately wrong arithmetic centre: a dihedral must use circular statistics, not these.
         'aa': {'mean': 150.0, 'std': 20.0, 'stderr': 1.0},
         'cg': {'mean': -150.0, 'std': 20.0, 'stderr': 1.0},
         'overlap': 0.58, 'wasserstein': 12.4},
    ]}


def ff_interactions():
    return {'terms': [
        {'section': 'bonds', 'beads': ['B05', 'B02'],
         'reference': histogram([0.41], 0.01), 'simulated': histogram([0.418], 0.012),
         'hellinger': 0.41, 'ff_score': 0.5},
        {'section': 'angles', 'beads': ['B01', 'B02', 'B05'],
         'reference': histogram([105.0], 5.0), 'simulated': histogram([109.5], 5.2),
         'hellinger': 0.34, 'ff_score': 0.4},
        {'section': 'angles', 'beads': ['B02', 'B05', 'B04'],
         'reference': histogram([112.4], 4.0), 'simulated': histogram([112.4], 4.0),
         'hellinger': 0.18, 'ff_score': 0.2},
        {'section': 'dihedrals', 'beads': ['B01', 'B02', 'B05', 'B04'],
         'reference': histogram([-60.0, 60.0], 14.0),
         'simulated': histogram([-55.0, 65.0], 18.0),
         'hellinger': 0.47, 'ff_score': 0.55},
    ]}


def dihedral_fit():
    return {'rows': [{
        'beads': ['B01', 'B02', 'B05', 'B04'],
        'fit': {'terms': 1, 'dihedrals': [
            {'multiplicity': 1, 'force_constant_kj_mol': 11.2, 'phase_deg': -193.0}]},
        'ours': {'phase_deg': 5.0, 'force_constant': 10.0, 'multiplicity': 1},
        'multiplicities_agree': True,
    }]}


def test_revision_terms_lists_constraints_and_flexible_terms_in_topology_order():
    terms = optimisation.revision_terms({'topology': TOPOLOGY})
    assert [(term['kind'], term['beads']) for term in terms] == [
        ('constraints', ['B01', 'B02']),
        ('bonds', ['B02', 'B05']),
        ('angles', ['B01', 'B02', 'B05']),
        ('angles', ['B02', 'B05', 'B04']),
        ('dihedrals', ['B01', 'B02', 'B05', 'B04']),
    ]
    assert terms[0]['parameters'] == ['0.30']
    assert terms[1]['atoms'] == [1, 4]
    assert terms[4]['parameters'] == ['5', '10', '1']


def test_missing_analyses_are_stated_not_turned_into_hints():
    rows = optimisation.comparison_terms({'topology': TOPOLOGY})
    assert len(rows) == 5
    assert all(row['hints'] == [] for row in rows)
    assert all(row['centre_aa'] is None and row['overlap'] is None for row in rows)
    constraint, bond = rows[0], rows[1]
    assert constraint['kind'] == 'constraints' and constraint['unit'] == 'nm'
    assert constraint['mapping_consistency_note'] is None and constraint['ff_interactions_note'] is None
    assert 'no mapping-consistency' in bond['mapping_consistency_note']
    assert 'no ff-interactions' in bond['ff_interactions_note']


def test_the_join_uses_atom_names_and_atom_indices_and_ignores_display_labels():
    rows = optimisation.comparison_terms(
        {'topology': TOPOLOGY},
        mapping_consistency(), ff_interactions(), dihedral_fit())
    _constraint, bond, angle, quiet_angle, dihedral = rows

    assert bond['centre_aa'] == 0.410
    assert bond['centre_cg'] == 0.418
    assert bond['centre_difference'] == 0.008000000000000007 or abs(bond['centre_difference'] - 0.008) < 1e-12
    assert bond['width_ratio'] == 1.16
    assert bond['overlap'] == 0.62 and bond['wasserstein'] == 0.018
    assert bond['hellinger'] == 0.41 and bond['ff_score'] == 0.5
    assert [hint['text'] for hint in bond['hints']] == ['centre shifted', 'wider']

    assert [hint['text'] for hint in angle['hints']] == ['centre shifted']
    assert quiet_angle['hints'] == []

    # The dihedral's centre is circular, not the mapping row's arithmetic 150 / -150.
    assert abs(dihedral['centre_aa']) < 10
    assert abs(dihedral['centre_cg']) < 10
    assert dihedral['peak_count_aa'] == dihedral['peak_count_cg'] == 2
    assert dihedral['peak_shift_deg'] >= 5.0
    assert [hint['text'] for hint in dihedral['hints']] == ['wider', 'peaks shifted']
    assert dihedral['dihedral_fit']['fit']['dihedrals'][0]['multiplicity'] == 1
    assert dihedral['mapping_consistency_note'] is None
    assert dihedral['ff_interactions_note'] is None


def test_a_compared_term_can_carry_a_missing_side_reason():
    ff = {'terms': [{
        'section': 'dihedrals', 'beads': ['B01', 'B02', 'B05', 'B04'],
        'reference': histogram([-60.0, 60.0], 14.0), 'reference_missing': None,
        'simulated_missing': 'the CG assessment published no simulated histogram for this term',
        'hellinger': None,
    }]}
    rows = optimisation.comparison_terms({'topology': TOPOLOGY}, None, ff, None)
    dihedral = rows[4]
    assert dihedral['reference'] is not None and dihedral['simulated'] is None
    assert 'no simulated histogram' in dihedral['ff_interactions_note']
    assert dihedral['centre_cg'] is None and dihedral['hints'] == []


def test_a_run_is_a_verification_run_only_when_it_consumed_a_this_model_revision():
    manifest = {'run_type': 'cg', 'parameterization': {'kind': 'revision', 'mapping': 'model', 'revision': 4}}
    job = {'id': 'abc123abc123', 'run_type': 'cg', 'parameterization': manifest['parameterization']}
    assert optimisation.run_revision(job, manifest) == ('model', 4)
    assert optimisation.run_revision({**job, 'run_type': 'cg'}, {
        'run_type': 'cg', 'parameterization': {'kind': 'revision', 'mapping': 'model', 'revision': '4'}}) == ('model', 4)
    # A CG run that fitted its own terms is not a verification run.
    assert optimisation.run_revision({'id': 'abc123abc123', 'run_type': 'cg'}, {'run_type': 'cg'}) is None
    # A consumed reference or composition is not a revision.
    assert optimisation.run_revision(job, {'run_type': 'cg', 'parameterization': {'kind': 'reference', 'mapping': 'model'}}) is None
    assert optimisation.run_revision(job, {'run_type': 'cg', 'parameterization': {'kind': 'composition', 'mapping': 'model'}}) is None
    # A pre-split record states the same thing in its own fields.
    assert optimisation.run_revision({'run_type': 'cg', 'cg_model_kind': 'revision',
                                      'parameterization': {'mapping': 'model', 'revision': 4}}, {}) == ('model', 4)
    assert optimisation.run_revision({'run_type': 'aa_only'}, manifest) is None


def test_summary_ignores_a_term_without_a_number_and_hints_are_not_verdicts():
    row = optimisation.comparison_terms({'topology': TOPOLOGY}, mapping_consistency(), ff_interactions())
    summary = optimisation.summary(row)
    assert summary['mean_overlap'] == round((0.62 + 0.71 + 0.88 + 0.58) / 4, 4)
    assert summary['mean_hellinger'] == round((0.41 + 0.34 + 0.18 + 0.47) / 4, 4)
    words = ' '.join(hint['text'].lower() for term in row for hint in term['hints'])
    assert not any(word in words for word in ('pass', 'fail', 'good', 'bad', 'valid'))


SHADOWED_TOPOLOGY = (
    '[ moleculetype ]\nMOL 1\n\n[ atoms ]\n'
    '1 C1 1 MOL B01 1 0 72\n2 C1 1 MOL B02 2 0 72\n3 C1 1 MOL B03 3 0 72\n'
    '4 C1 1 MOL B04 4 0 72\n5 C1 1 MOL B05 5 0 72\n\n'
    '[ bonds ]\n#ifdef FLEXIBLE\n2 5 1 0.274 10000 ; fit_1\n#endif\n\n'
    '[ constraints ]\n1 2 1 0.30\n#ifndef FLEXIBLE\n2 5 1 0.274\n#endif\n\n'
    '[ angles ]\n1 2 5 1 105 25\n\n'
    '[ dihedrals ]\n1 2 5 4 1 5 10 1\n'
)


def test_a_fitted_bond_promoted_to_a_constraint_lists_both_rows():
    """The CG runs use the constraint branch; both active rows are listed and the constraint owns its length."""
    rows = optimisation.revision_terms({'topology': SHADOWED_TOPOLOGY})
    bond = rows[0]
    assert bond['id'] == 'bonds:1'
    assert bond['parameters'] == ['0.274', '10000']
    assert bond['constraint'] == {
        'id': 'constraints:2', 'kind': 'constraints', 'parameters': ['0.274']}
    assert {'constraints:1', 'constraints:2'} <= {row['id'] for row in rows if row['kind'] == 'constraints'}

    compared = optimisation.comparison_terms({'topology': SHADOWED_TOPOLOGY})
    assert compared[0]['id'] == 'bonds:1'
    assert compared[0]['constraint'] == bond['constraint']
    # The promoted constraint is also a row of its own, so the panel edits its id, not the dormant spring.
    assert any(row['kind'] == 'constraints' and row['id'] == 'constraints:2'
               and row['parameters'] == ['0.274'] for row in compared)


def test_circular_peaks_span_the_wrap_and_plateaus_pick_their_last_sample():
    """A wrapped peak is one peak with a half-height width, and a flat top keeps the last equal sample."""
    x = list(range(-180, 180, 2))
    density = [math.exp(-0.5 * (((angle - 179.0 + 180.0) % 360.0 - 180.0) / 8.0) ** 2)
               for angle in x]
    wrapped = {'x': x, 'density': density}
    peaks = optimisation._peaks(wrapped)

    assert len(peaks) == 1
    assert abs(optimisation._angle_difference(peaks[0][0], 179.0)) < 4.0
    assert optimisation._peak_widths(wrapped), 'the width is measured across the wrap'

    plateau = {'x': [0, 1, 2, 3, 4, 5, 6], 'density': [0.0, 0.0, 0.0, 1.0, 1.0, 0.0, 0.0]}
    assert optimisation._peaks(plateau) == [(4.0, 0.75)]
