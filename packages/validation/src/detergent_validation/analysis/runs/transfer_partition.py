"""Pair compatible single-solvent runs into a transfer free energy and a partition coefficient.

This is a pure reader/calculator: no Flask, no coordinator, no run-tree writes. Each input is a run record
`{id, label, created, ended_at, run_type, status, molecule_id, detergent, manifest, result}` where `result` is the
completed `transfer-free-energy` analysis report (schema 2) and `manifest` carries `transfer_plan` (or `plan` holds
the plan directly). A bare report or plan is accepted too, which is what the unit tests use.

A run is a candidate only when it is a completed `transfer` run whose result is schema 2 with one solvent. Two
candidates pair when they describe the same molecule, the same solute model/revision/topology, the same temperature
and the same lambda/soft-core/cut-off/MDP-profile protocol. Box edge, simulation lengths, GPU choices and run dates
are carried on each side of a row but are **not** gates: a reader can see when two paired runs differ.

Orientation is ordered (`solvent_from -> solvent_to`) and never auto-swapped:

    dG(from -> to) = F_solv(to) - F_solv(from) = W_decouple(from) - W_decouple(to)
    logP(from -> to) = -dG / (2.303 R T)

For the conventional pair `water -> octanol`, a positive log P means preference for octanol. Reversing the pair
negates both dG and log P. The uncertainty is `hypot(u_from, u_to)` from the two independent BAR estimates.
"""
from __future__ import annotations

import math

GAS_CONSTANT_KJ_MOL_K = 8.314462618e-3
SIGN_CONVENTION = 'dG(solvent_from -> solvent_to) = F_solv(to) - F_solv(from); logP = -dG / (2.303 R T)'
#: The reviewed soft-core sigma default; compared only when both reports carry one.
DEFAULT_SC_SIGMA = 0.3


def _is_run(source):
    """Whether `source` is a run record (carrying a result/manifest) rather than a bare report or plan."""
    if not isinstance(source, dict):
        return False
    if isinstance(source.get('result'), dict) or isinstance(source.get('manifest'), dict) \
            or isinstance(source.get('plan'), dict):
        return True
    return 'id' in source and ('label' in source or 'created' in source or 'status' in source
                               or 'manifest' in source or 'result' in source)


def _plan_of(source):
    if not isinstance(source, dict):
        return {}
    plan = source.get('plan')
    if isinstance(plan, dict) and plan:
        return plan
    manifest = source.get('manifest')
    if isinstance(manifest, dict) and isinstance(manifest.get('transfer_plan'), dict):
        return manifest['transfer_plan']
    return {}


def _view(source):
    """The report fields of a run record, or the bare report/plan itself.

    A run's protocol comes from its completed report, never from the manifest plan: a result that omits a field
    (for example `mdp_profiles`) is not silently repaired from the run's preparation and must not pair with one
    that carries it. Box and duration facts, which only the plan records, are read separately by `_plan_of`.
    """
    if not isinstance(source, dict):
        return {}
    if _is_run(source):
        result = source.get('result')
        if isinstance(result, dict):
            return result
        plan = _plan_of(source)
        return plan
    return source


def _molecule_id(source):
    if not isinstance(source, dict):
        return None
    if _is_run(source):
        result = source.get('result') if isinstance(source.get('result'), dict) else {}
        plan = _plan_of(source)
        candidates = [result.get('molecule_id'), plan.get('molecule_id'),
                      source.get('molecule_id'), source.get('detergent')]
    else:
        candidates = [source.get('molecule_id')]
    for value in candidates:
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _temperature(source):
    try:
        return float(_view(source).get('temperature_k'))
    except (TypeError, ValueError):
        return None


def _solute_block(source):
    view = _view(source)
    block = view.get('solute')
    if isinstance(block, dict) and block:
        return block
    molecule = view.get('molecule')
    if isinstance(molecule, dict) and molecule:
        return molecule
    if _is_run(source):
        molecule = _plan_of(source).get('molecule')
        if isinstance(molecule, dict):
            return molecule
    return {}


def solute_key(plan_or_result):
    """The pairing identity of the solute model: kind, model id, revision, class, residue and topology digest.

    Reads either a schema-2 report's `solute` block or a plan's `molecule` block, whose `reference` is respectively
    an entry id or the full reference block. Coordinate digests are provenance and never part of the key.
    """
    block = _solute_block(plan_or_result)
    if not block:
        return ()
    reference = block.get('reference')
    if isinstance(reference, dict):
        reference_entry = reference.get('entry')
        reference_class = reference.get('molecule_class')
    else:
        reference_entry = reference if isinstance(reference, str) and reference else None
        reference_class = None
    imported_id = block.get('imported_id')
    configured_class = block.get('molecule_class')
    if reference_entry:
        kind, model = 'reference', reference_entry
        molecule_class = reference_class or configured_class or 'reference'
    elif imported_id:
        kind, model = 'imported', imported_id
        molecule_class = 'imported'
    else:
        kind, model = 'own', block.get('record')
        molecule_class = configured_class or 'own'
    revision = None if kind != 'own' else block.get('revision')
    residue = block.get('residue') or block.get('moleculetype')
    return (kind, model, revision, molecule_class, residue, block.get('topology_sha256'))


def _number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _coupling(source):
    view = _view(source)
    found = {}
    block = view.get('coupling')
    if isinstance(block, dict):
        source_items = block.items()
    else:
        source_items = view.items()
    for key, value in source_items:
        if not isinstance(key, str) or value is None:
            continue
        folded = key.replace('-', '_')
        if folded in ('couple_intramol', 'couple_lambda0', 'couple_lambda1'):
            if isinstance(value, str):
                value = value.strip().lower()
            found[folded] = value
    return found


def protocol_key(plan_or_result):
    """The pairing identity of the protocol: lambda list, soft core, reaction-field cut-offs and eq/prod profiles."""
    view = _view(plan_or_result)
    lambdas = view.get('lambdas') or ()
    try:
        lambdas = tuple(round(float(value), 9) for value in lambdas)
    except (TypeError, ValueError):
        lambdas = ()
    softcore = view.get('softcore') if isinstance(view.get('softcore'), dict) else {}
    cutoffs = view.get('cutoffs') if isinstance(view.get('cutoffs'), dict) else {}
    profiles = view.get('mdp_profiles') if isinstance(view.get('mdp_profiles'), dict) else {}
    return (lambdas,
            _number(softcore.get('sc_alpha')),
            _number(softcore.get('sc_power')),
            _number(softcore.get('sc_r_power')),
            _number(softcore.get('sc_sigma')),
            _number(cutoffs.get('rlist')),
            _number(cutoffs.get('rcoulomb')),
            _number(cutoffs.get('rvdw')),
            profiles.get('equilibration'),
            profiles.get('production'))


def _required_present(key):
    lambdas, sc_alpha, sc_power, sc_r_power, _sc_sigma, rlist, rcoulomb, rvdw, eq, prod = key
    return bool(lambdas) and None not in (sc_alpha, sc_power, sc_r_power, rlist, rcoulomb, rvdw, eq, prod)


def compatible(left, right):
    """Whether two completed single-solvent runs may be combined into one transfer free energy."""
    left_molecule, right_molecule = _molecule_id(left), _molecule_id(right)
    if not left_molecule or left_molecule != right_molecule:
        return False
    left_key, right_key = solute_key(left), solute_key(right)
    if not left_key or left_key != right_key:
        return False
    kind, model, revision, molecule_class, residue, topology = left_key
    if not model or not molecule_class or not residue or not topology:
        return False
    if kind == 'own' and revision is None:
        return False
    left_temperature, right_temperature = _temperature(left), _temperature(right)
    if left_temperature is None or right_temperature is None or left_temperature <= 0:
        return False
    if abs(left_temperature - right_temperature) > 1e-6:
        return False
    left_protocol, right_protocol = protocol_key(left), protocol_key(right)
    if not _required_present(left_protocol) or not _required_present(right_protocol):
        return False
    if left_protocol[:4] != right_protocol[:4]:
        return False
    # sc_sigma is a gate when both reports carry it; a result without one is the reviewed default, not a mismatch.
    if left_protocol[4] is not None and right_protocol[4] is not None \
            and left_protocol[4] != right_protocol[4]:
        return False
    if left_protocol[5:] != right_protocol[5:]:
        return False
    left_coupling, right_coupling = _coupling(left), _coupling(right)
    for key in set(left_coupling) & set(right_coupling):
        if left_coupling[key] != right_coupling[key]:
            return False
    return True


def _solute_view(view):
    key = solute_key(view)
    if not key:
        return {}
    kind, model, revision, molecule_class, residue, topology = key
    block = _solute_block(view)
    reference = block.get('reference')
    if isinstance(reference, dict):
        reference = reference.get('entry')
    return {'kind': kind, 'record': block.get('record') or model,
            'revision': revision, 'molecule_class': molecule_class,
            'residue': residue, 'topology_sha256': topology,
            'reference': reference, 'imported_id': block.get('imported_id')}


def _protocol_view(view):
    softcore = view.get('softcore') if isinstance(view.get('softcore'), dict) else {}
    profiles = view.get('mdp_profiles') if isinstance(view.get('mdp_profiles'), dict) else {}
    sigma = softcore.get('sc_sigma')
    if sigma is None and softcore:
        sigma = DEFAULT_SC_SIGMA
    return {'lambdas': list(view.get('lambdas') or ()),
            'sc_alpha': softcore.get('sc_alpha'),
            'sc_power': softcore.get('sc_power'),
            'sc_r_power': softcore.get('sc_r_power'),
            'sc_sigma': sigma,
            'mdp_profiles': dict(profiles)}


def _side(run):
    view = _view(run)
    plan = _plan_of(run)

    def value(key):
        if plan.get(key) is not None:
            return plan.get(key)
        return view.get(key)

    return {'id': run.get('id'), 'label': run.get('label') or run.get('id'),
            'solvent': view.get('solvent'),
            'solvation_kj_mol': view.get('solvation_kj_mol'),
            'uncertainty_kj_mol': view.get('uncertainty_kj_mol'),
            'box_nm': value('box_nm'),
            'production_ps': value('production_ps'),
            'equilibration_ps': value('equilibration_ps')}


def _solvation(value):
    number = _number(value)
    if number is None:
        raise ValueError('the run result carries no solvation free energy')
    return number


def pair_row(from_run, to_run):
    """One ordered row: `from_run` (solvent_from) paired with `to_run` (solvent_to)."""
    from_view, to_view = _view(from_run), _view(to_run)
    temperature = _temperature(from_run)
    if temperature is None or temperature <= 0:
        raise ValueError('temperature must be positive')
    from_solvation = _solvation(from_view.get('solvation_kj_mol'))
    to_solvation = _solvation(to_view.get('solvation_kj_mol'))
    from_uncertainty = _solvation(from_view.get('uncertainty_kj_mol'))
    to_uncertainty = _solvation(to_view.get('uncertainty_kj_mol'))
    dG = to_solvation - from_solvation
    uncertainty = math.hypot(from_uncertainty, to_uncertainty)
    logp = -dG / (2.303 * GAS_CONSTANT_KJ_MOL_K * temperature)
    return {'molecule': _molecule_id(from_run) or _molecule_id(to_run),
            'solute': _solute_view(from_view),
            'protocol': _protocol_view(from_view),
            'temperature_k': temperature,
            'solvents': {'from': from_view.get('solvent'), 'to': to_view.get('solvent')},
            'runs': {'from': _side(from_run), 'to': _side(to_run)},
            'dG_kj_mol': dG,
            'uncertainty_kj_mol': uncertainty,
            'logp': logp,
            'latest': False,
            'sign_convention': SIGN_CONVENTION}


def _candidate(run):
    """A run is a candidate only when it is a completed transfer run with a schema-2 single-solvent result."""
    if not isinstance(run, dict):
        return False
    run_type = run.get('run_type')
    if run_type is not None and run_type != 'transfer':
        return False
    status = run.get('status')
    if status is not None and status != 'completed':
        return False
    result = run.get('result')
    if not isinstance(result, dict):
        return False
    try:
        schema = int(result.get('schema_version') or 0)
    except (TypeError, ValueError):
        return False
    if schema < 2:
        return False
    solvent = result.get('solvent')
    if not isinstance(solvent, str) or not solvent.strip():
        return False
    if _temperature(run) is None or _temperature(run) <= 0:
        return False
    return _number(result.get('solvation_kj_mol')) is not None \
        and _number(result.get('uncertainty_kj_mol')) is not None


def _solvent_of(run):
    return str((run.get('result') or {}).get('solvent') or '')


def _stamp(run):
    ended = run.get('ended_at')
    created = run.get('created')
    return str(ended or created or '')


def _row_order(row, by_id):
    from_run = row['runs']['from']['id']
    to_run = row['runs']['to']['id']
    stamps = sorted((str(by_id.get(from_run, '')), str(by_id.get(to_run, ''))), reverse=True)
    return (stamps[0], stamps[1], str(from_run or ''), str(to_run or ''))


def partition_table(runs, *, solvent_from, solvent_to, molecule=None, latest_only=False):
    """All compatible Cartesian pairings of completed runs in the requested ordered orientation.

    Returns `{rows, total, molecule_options, sign_convention}`. Rows are ordered newest-first within each compatible
    group; the newest pair of each group carries `latest: true`; `latest_only` keeps only those. `molecule_options`
    lists every molecule with a completed single-solvent run, independent of the molecule filter and solvent pair.
    """
    candidates = [run for run in (runs or []) if _candidate(run)]
    molecule_options = sorted({name for name in (_molecule_id(run) for run in candidates) if name})
    by_id = {run.get('id'): _stamp(run) for run in candidates}
    pool = [run for run in candidates if _solvent_of(run) in (solvent_from, solvent_to)
            and (molecule is None or _molecule_id(run) == molecule)]
    # Compatible runs form groups; the grouping only decides which pair is the newest of its group, while every
    # compatible Cartesian pair still becomes a row (repeat runs and different boxes are not silently collapsed).
    parent = list(range(len(pool)))

    def find(index):
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    for left in range(len(pool)):
        for right in range(left + 1, len(pool)):
            if compatible(pool[left], pool[right]):
                parent[find(left)] = find(right)
    groups = {}
    for index, run in enumerate(pool):
        groups.setdefault(find(index), []).append(run)

    grouped_rows = []
    for group in groups.values():
        from_runs = [run for run in group if _solvent_of(run) == solvent_from]
        to_runs = [run for run in group if _solvent_of(run) == solvent_to]
        rows = []
        for from_run in from_runs:
            for to_run in to_runs:
                if not compatible(from_run, to_run):
                    continue
                row = pair_row(from_run, to_run)
                rows.append((row, _row_order(row, by_id)))
        if not rows:
            continue
        rows.sort(key=lambda item: item[1], reverse=True)
        rows[0][0]['latest'] = True
        ordered = [row for row, _order in rows]
        grouped_rows.append((rows[0][1], ordered))
    grouped_rows.sort(key=lambda item: item[0], reverse=True)
    result_rows = [row for _order, rows in grouped_rows for row in rows]
    if latest_only:
        result_rows = [row for row in result_rows if row['latest']]
    return {'rows': result_rows,
            'total': len(result_rows),
            'molecule_options': molecule_options,
            'sign_convention': SIGN_CONVENTION}
