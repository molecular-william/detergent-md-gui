"""Disjoint CPU-core blocks for concurrent mdrun runs.

GROMACS with `-pin on` chooses its own starting core and always starts from logical core 0. Two runs on
different GPUs therefore pin their threads to the same cores unless one of them is given `-pinoffset`. This
module gives each active run a disjoint block of the host's GROMACS logical cores and returns the offset to
pass to mdrun.

GROMACS numbers its logical cores core-major (the hardware threads of one physical core are adjacent in its
numbering, while the OS may order them differently). Its automatic stride places one thread per physical core,
so a run of `threads` threads advances by `threads_per_core` logical cores per thread. A run therefore reserves
`threads * threads_per_core` logical cores, and the next run starts after that span. A run with more threads
than physical cores takes the whole host: it cannot have a disjoint physical-core block anyway.
"""
import os
from pathlib import Path

from . import devices

DEFAULT_THREADS = 8
DEFAULT_RANKS = 1


def _cpu_list_count(text):
    count = 0
    for part in str(text or '').replace('\n', '').split(','):
        part = part.strip()
        if not part:
            continue
        if '-' in part:
            low, high = part.split('-', 1)
            try:
                count += int(high) - int(low) + 1
            except ValueError:
                continue
        else:
            try:
                int(part)
            except ValueError:
                continue
            count += 1
    return count


def _threads_per_core_from_cpuinfo():
    """Fallback when sysfs is not mounted: count processors against unique (package, core) pairs."""
    try:
        text = Path('/proc/cpuinfo').read_text()
    except OSError:
        return 1
    processors = 0
    cores = set()
    package = core = None
    for line in text.splitlines() + ['']:
        if not line.strip():
            if package is not None and core is not None:
                cores.add((package, core))
            package = core = None
            continue
        if line.startswith('processor'):
            processors += 1
        elif line.startswith('physical id'):
            package = line.split(':', 1)[1].strip()
        elif line.startswith('core id'):
            core = line.split(':', 1)[1].strip()
    return max(1, processors // max(1, len(cores))) if cores else 1


def threads_per_core(root=Path('/sys/devices/system/cpu')):
    counts = []
    try:
        paths = sorted(root.glob('cpu[0-9]*/topology/thread_siblings_list'))
    except OSError:
        paths = []
    for path in paths:
        try:
            count = _cpu_list_count(path.read_text())
        except OSError:
            continue
        if count:
            counts.append(count)
    return max(counts) if counts else _threads_per_core_from_cpuinfo()


def logical_cores():
    return os.cpu_count() or 1


def mdrun_threads(settings):
    """The threads one mdrun command uses: `mdrun_ranks * mdrun_ntomp`."""
    try:
        ranks = max(1, int((settings or {}).get('mdrun_ranks') or DEFAULT_RANKS))
    except (TypeError, ValueError):
        ranks = DEFAULT_RANKS
    try:
        threads = max(1, int((settings or {}).get('mdrun_ntomp') or DEFAULT_THREADS))
    except (TypeError, ValueError):
        threads = DEFAULT_THREADS
    return ranks * threads


def threads_of(settings):
    """The mdrun CPU budget a run's settings state, matching the adapter's own defaults.

    A run naming several GPUs runs one mdrun per device in its pool, so its reservation is the per-mdrun budget
    times the number of distinct devices.
    """
    return mdrun_threads(settings) * len(devices.gpu_indices(settings))


def span(threads, logical, per_core):
    """How many GROMACS logical cores a run of `threads` threads needs."""
    physical = max(1, logical // max(1, per_core))
    if threads > physical:
        return logical
    return threads * max(1, per_core)


def first_fit(allocations, wanted, total):
    """The lowest free logical-core offset for a block of `wanted`, or None when no contiguous block fits."""
    cursor = 0
    for start, end in sorted((item['offset'], item['offset'] + item['span']) for item in allocations):
        if start - cursor >= wanted:
            return cursor
        cursor = max(cursor, end)
    if total - cursor >= wanted:
        return cursor
    return None
