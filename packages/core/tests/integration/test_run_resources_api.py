"""`GET /api/resources`: the header meter's count of active GPUs and reserved CPU cores.

The answer is the coordinator's own allocation state, not an OS load probe, so these tests seed the coordinator
and a recorded topology instead of asking the machine.
"""
from dashboard.execution import cpu, devices


def _topology(monkeypatch, *, gpus=2, logical=32, per_core=2):
    monkeypatch.setattr(cpu, 'logical_cores', lambda: logical)
    monkeypatch.setattr(cpu, 'threads_per_core', lambda: per_core)
    monkeypatch.setattr(devices, 'present', lambda: bool(gpus))
    monkeypatch.setattr(devices, 'detect', lambda *arguments, **keywords: [
        {'index': index, 'name': f'GPU {index}'} for index in range(gpus)])


def test_the_meter_counts_active_gpus_and_reserved_physical_cores(dashboard, monkeypatch):
    _topology(monkeypatch, gpus=2, logical=32, per_core=2)
    owner = dashboard.coordinator
    job = {'id': 'aaaaaaaaaaaa', 'label': 'a run', 'status': 'running', 'stage': 'input',
           'settings': {'mdrun_gpu': 1, 'mdrun_ntomp': 8, 'mdrun_ranks': 1}, 'created': owner.now()}
    owner.database().insert(job)
    owner.WORKERS['aaaaaaaaaaaa'] = owner.Worker()
    owner.CPU_ALLOCATIONS['aaaaaaaaaaaa'] = {'offset': 0, 'span': 16, 'threads': 8}

    with dashboard.client as client:
        answer = client.get('/api/resources').get_json()

    assert answer == {'gpus': {'used': 1, 'total': 2},
                      'cpu': {'used': 8, 'total': 16, 'logical_used': 16, 'logical_total': 32},
                      'runs': 1}


def test_a_host_without_a_gpu_and_no_active_run_answers_zero(dashboard, monkeypatch):
    _topology(monkeypatch, gpus=0, logical=32, per_core=2)
    with dashboard.client as client:
        answer = client.get('/api/resources').get_json()
    assert answer == {'gpus': {'used': 0, 'total': 0},
                      'cpu': {'used': 0, 'total': 16, 'logical_used': 0, 'logical_total': 32},
                      'runs': 0}
