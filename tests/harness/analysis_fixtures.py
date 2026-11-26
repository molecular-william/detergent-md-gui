"""The ff-interactions staging fixture shared by the self-contained and staging unit tests."""
from __future__ import annotations

import json

from dashboard import features
from dashboard.analysis import worker

#: The stable name of the outside source, and the run-relative name the worker records for its one copy.
SHARED = 'shared/parameterizations/records/ddm.revisions/1/B01_B02_bonds_distr.dat'
EXTERNAL = 'sources/' + SHARED


def write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


def distribution(rows=('0.0 0.2', '0.5 0.8')):
    return '\n'.join(rows) + '\n'


def run(tmp_path):
    """An AA-CG run that consumed a revision recording one bond histogram, which lives outside the run."""
    workspace = tmp_path/'workspace'
    run = workspace/'runs'/'bbbbbbbbbbbb'
    store = workspace/'parameterizations'/'records'/'ddm.revisions'/'1'/'B01_B02_bonds_distr.dat'
    write(store, distribution())
    write(run/'stages'/'5_assessment'/'B01_B02_bonds_distr.dat', distribution(('0.0 0.3', '0.5 0.7')))
    write(run/'stages'/'5_assessment'/'report_interactions.out',
          'bonds\nB01_B02 : 0.12 (0.88)\nOverall Score : 0.12 ± 0.01\n')
    write(run/'stages'/'2_mapping'/'model.json',
          json.dumps({'beads': [{'export_name': 'B01'}, {'export_name': 'B02'}]}))
    write(run/'stages'/'3_initial_CG'/'parameterization_used.json', json.dumps({
        'fitted': False, 'revision': 1, 'engine': 'fast-forward',
        'reference_distributions': [{'name': str(store), 'sha256': 'x'}]}))
    write(run/'manifest.json', json.dumps({'run_type': 'aa_cg', 'status': 'completed', 'stages': []}))
    return run, store


def execute(run, kind='ff-interactions', attempt='0001-20261001', payload=None):
    """One worker attempt, through the same entry point the coordinator starts."""
    features.ensure()
    request = run/'analyses'/kind/attempt/'request.json'
    request.parent.mkdir(parents=True, exist_ok=True)
    request.write_text(json.dumps({'run': str(run), 'kind': kind, 'payload': payload or {}}))
    worker.execute(request)
    return request.parent
