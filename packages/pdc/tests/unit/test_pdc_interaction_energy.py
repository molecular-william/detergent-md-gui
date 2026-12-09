from detergent_pdc.analysis.runs import interaction_energy


def test_the_three_receptor_pairs_sum_their_lj_and_coulomb_columns():
    labels = [
        'LJ-SR:Protein-Detergent', 'Coul-SR:Protein-Detergent',
        'LJ-SR:Protein-Protein', 'Coul-SR:Protein-Protein',
        'LJ-SR:Protein-Water', 'Coul-SR:Protein-Water',
    ]
    data = {
        'labels': labels,
        'times_ps': [0.0, 1000.0],
        'columns': [[-10.0, -20.0], [1.0, 2.0], [-5.0, -6.0], [-0.5, -1.0], [-30.0, -40.0], [0.0, 0.0]],
    }

    pairs = interaction_energy._pair_records(data)

    assert [pair['label'] for pair in pairs] == ['Receptor – detergent', 'Receptor only', 'Receptor – water']
    assert [pair['frames'] for pair in pairs] == [2, 2, 2]
    assert [pair['lj_sr_mean_kj_mol'] for pair in pairs] == [-15.0, -5.5, -35.0]
    assert [pair['coul_sr_mean_kj_mol'] for pair in pairs] == [1.5, -0.75, 0.0]
    assert [pair['total_mean_kj_mol'] for pair in pairs] == [-13.5, -6.25, -35.0]
    assert pairs[0]['series'] == {'time_ns': [0.0, 1.0], 'lj_sr_kj_mol': [-10.0, -20.0],
                                   'coul_sr_kj_mol': [1.0, 2.0], 'total_kj_mol': [-9.0, -18.0]}


def test_chunk_energy_reads_combine_in_frame_order():
    first = {'labels': ['LJ-SR:Protein-Water'], 'times_ps': [0.0, 25.0], 'columns': [[-1.0, -2.0]]}
    second = {'labels': ['LJ-SR:Protein-Water'], 'times_ps': [50.0, 75.0], 'columns': [[-3.0, -4.0]]}

    combined = interaction_energy._combine_energy([first, second])

    assert combined['times_ps'] == [0.0, 25.0, 50.0, 75.0]
    assert combined['columns'] == [[-1.0, -2.0, -3.0, -4.0]]


def test_the_reported_terms_are_the_six_receptor_cross_terms():
    assert interaction_energy.TERMS == (
        'LJ-SR:Protein-Detergent', 'Coul-SR:Protein-Detergent',
        'LJ-SR:Protein-Protein', 'Coul-SR:Protein-Protein',
        'LJ-SR:Protein-Water', 'Coul-SR:Protein-Water')


def _stage(root, name, files):
    stage = root / 'stages' / name
    stage.mkdir(parents=True)
    for filename in files:
        (stage / filename).write_text('staged\n')
    return stage


def test_a_prepared_run_reads_its_stage_system_geometry(tmp_path):
    stage = _stage(tmp_path, '06_assessment', ('system.top', 'system.gro', 'mdout.mdp'))

    topology, geometry, mdp = interaction_energy._stage_files(tmp_path, '06_assessment')

    assert (topology, geometry, mdp) == (stage / 'system.top', stage / 'system.gro', stage / 'mdout.mdp')


def test_a_replica_reads_the_start_geometry_its_stage_keeps(tmp_path):
    """A replica stage writes `start.gro`, not `system.gro`; the rerun must not refuse the run for that."""
    stage = _stage(tmp_path, '06_replica', ('system.top', 'start.gro', 'mdout.mdp'))

    topology, geometry, mdp = interaction_energy._stage_files(tmp_path, '06_replica')

    assert (topology, geometry, mdp) == (stage / 'system.top', stage / 'start.gro', stage / 'mdout.mdp')


def test_a_stage_missing_its_geometry_says_so_by_answering_none(tmp_path):
    _stage(tmp_path, '06_replica', ('system.top', 'mdout.mdp'))

    assert interaction_energy._stage_files(tmp_path, '06_replica') == (
        tmp_path / 'stages' / '06_replica' / 'system.top', None,
        tmp_path / 'stages' / '06_replica' / 'mdout.mdp')
