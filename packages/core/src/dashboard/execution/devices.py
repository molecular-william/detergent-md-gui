"""The GPUs this host offers mdrun, and the record a run keeps of the one it used.

Nothing here decides *which* device a run uses -- `mdrun_gpu` does, and the one builder that writes
the flag reads it (`adapters/aa.py:mdrun_command_flags`). This module answers three questions
about the host: which devices exist, how many compute processes are on each right now, and what the
record for one index says. The panel, the refusal at prepare and a run's own metadata then answer
from the same reading rather than from a second probe of their own.

Every answer has an honest empty form -- no `nvidia-smi`, no devices, nothing running -- and none of
them raises. A host without a GPU is a host whose runs must not be refused for it, and `present()` is
the one answer that keeps a device out of the panel, the adapter tables and the generated command
(see `adapters/aa.py:gpu_flags`). What *is* refused is naming a device this host reported and does not
have, and that refusal belongs at prepare (`require`), where a run that would have failed three stages
in is not yet built.
"""
import ctypes
import json
import shutil
import subprocess
import time

from .. import paths
from .environment import environment

#: The tool, resolved on the search path. Absent on a CPU-only host, which is an answer and not an error.
BINARY = 'nvidia-smi'
DEVICE_QUERY = ('--query-gpu=index,name,memory.total,uuid,pci.bus_id', '--format=csv,noheader,nounits')
#: `gpu_uuid,pid,process_name`: the UUID is what ties a process to the device `detect` reported, and the
#: process name is free text, so it is read last and never split further.
PROCESS_QUERY = ('--query-compute-apps=gpu_uuid,pid,process_name', '--format=csv,noheader')
#: New run asks once per page load and a run's prepare asks once; the device list does not change under
#: either of them. `in_use` is deliberately *not* cached: it is a statement about this instant.
CACHE_SECONDS = 30
_CACHE = {}


def _executable():
    """The probe, or None when this host does not have one."""
    return shutil.which(BINARY)


def _run(arguments, timeout):
    """The text one query answers with, or None when it cannot be asked at all.

    The caller's environment is not inherited as-is: `environment()` is the one the stage probes use, and
    it drops the interpreter variables a wrapper sets for its own reasons (`PYTHONPATH`, `PYTHONHOME`).
    A query that fails, times out or exits non-zero is None rather than an exception -- the caller's next
    question is still worth answering.
    """
    executable = _executable()
    if not executable:
        return None
    try:
        answer = subprocess.run([executable, *arguments], capture_output=True, text=True,
                                timeout=timeout, env=environment())
    except (OSError, subprocess.SubprocessError):
        return None
    return answer.stdout if answer.returncode == 0 else None


def _lines(text):
    return [line.strip() for line in (text or '').splitlines() if line.strip()]


def _device(line):
    """One device record from one line, or None when the line is not that.

    The last three fields are memory, UUID and PCI bus id, and the name is free text that may itself carry a comma,
    so the split is from the right: index and name on the front; memory, UUID and bus on the back. A line whose
    index is not a number, or that carries no UUID, is skipped rather than raising -- one unreadable row is one
    device nobody can address, not a probe that failed.
    """
    try:
        head, memory, uuid, bus_id = line.rsplit(',', 3)
        index_text, name = head.split(',', 1)
        index = int(index_text.strip())
    except ValueError:
        return None
    uuid = uuid.strip()
    if not uuid:
        return None
    memory = memory.strip()
    if memory.lower() in ('n/a', '[n/a]'):
        # A MIG device reports no total. It is real and selectable; its memory is simply not a number.
        memory_mib = None
    else:
        try:
            memory_mib = int(float(memory))
        except ValueError:
            return None
    return {'index': index, 'name': name.strip(), 'memory_mib': memory_mib, 'uuid': uuid,
            'bus_id': bus_id.strip(), 'nvml_index': index}


def _bus_key(bus_id):
    """One spelling for a PCI address: `cuda` answers `0000:AF:00.0`, `nvidia-smi` `00000000:AF:00.0`."""
    text = str(bus_id or '').strip().lower()
    if ':' not in text:
        return text
    domain, rest = text.split(':', 1)
    try:
        domain = f'{int(domain, 16):04x}'
    except ValueError:
        pass
    return f'{domain}:{rest}'


def _cuda_bus_order(timeout=5):
    """The PCI addresses in CUDA ordinal order, or `[]` when this host cannot answer.

    `nvidia-smi` enumerates in NVML/PCI order, while `-gpu_id` on this build is a CUDA ordinal. CUDA's default
    `FASTEST_FIRST` order is not the PCI order on a mixed host, so the panel cannot offer an nvidia-smi index and
    call it a CUDA id. The driver API is the authority: `cuDeviceGet` walks the devices in the order CUDA numbers
    them, and `cuDeviceGetPCIBusId` gives the address that joins each ordinal to the `nvidia-smi` row.

    A host with no driver, no device files, or a driver API that refuses `cuInit` answers `[]`; `detect` then keeps
    the probe's own order rather than inventing one. That is an honest fallback, not a correction: the panel says
    the list is the device report's order when CUDA could not be asked.
    """
    try:
        library = ctypes.CDLL('libcuda.so.1')
    except OSError:
        return []
    try:
        library.cuInit.argtypes = [ctypes.c_uint]
        library.cuInit.restype = ctypes.c_int
        if library.cuInit(0) != 0:
            return []
        count = ctypes.c_int()
        library.cuDeviceGetCount.argtypes = [ctypes.POINTER(ctypes.c_int)]
        library.cuDeviceGetCount.restype = ctypes.c_int
        if library.cuDeviceGetCount(ctypes.byref(count)) != 0:
            return []
        library.cuDeviceGet.argtypes = [ctypes.POINTER(ctypes.c_int), ctypes.c_int]
        library.cuDeviceGet.restype = ctypes.c_int
        library.cuDeviceGetPCIBusId.argtypes = [ctypes.c_char_p, ctypes.c_int, ctypes.c_int]
        library.cuDeviceGetPCIBusId.restype = ctypes.c_int
        order = []
        for ordinal in range(max(0, count.value)):
            device = ctypes.c_int()
            if library.cuDeviceGet(ctypes.byref(device), ordinal) != 0:
                continue
            buffer = ctypes.create_string_buffer(64)
            if library.cuDeviceGetPCIBusId(buffer, len(buffer), device) != 0:
                continue
            order.append(buffer.value.decode('utf-8', 'replace'))
        return order
    except (AttributeError, OSError, ValueError):
        return []


def clear_cache():
    """Forget the remembered device list: a test's seam, and what an operator asks for after changing a host."""
    _CACHE.clear()


def detect(timeout=10):
    """`[{'index', 'name', 'memory_mib', 'uuid', 'bus_id', 'nvml_index'}]` for this host's devices.

    `index` is the CUDA ordinal, which is what `-gpu_id` names; `nvml_index` is the row `nvidia-smi` prints, kept
    so the run can still be found in that tool. `[]` is an answer, not an error: a host without a GPU (or without
    `nvidia-smi`) is a host whose runs must not be told which device to use. The panel offers no device then, and
    a run that names none keeps the command's default.
    """
    now = time.monotonic()
    remembered = _CACHE.get('devices')
    if remembered and remembered[0] > now:
        return [dict(device) for device in remembered[1]]
    found = [record for record in (_device(line) for line in _lines(_run(DEVICE_QUERY, timeout)))
             if record is not None]
    # Re-number the rows in CUDA order. The `nvidia-smi` index stays recorded as `nvml_index`, so a run's device
    # can still be found in that tool, and the PCI address is the join between the two enumerations.
    order = _cuda_bus_order(timeout)
    if order:
        rank = {_bus_key(bus): position for position, bus in enumerate(order)}
        found.sort(key=lambda device: (rank.get(_bus_key(device.get('bus_id')), len(rank)),
                                       device.get('nvml_index', device['index'])))
        for position, device in enumerate(found):
            device['index'] = position
    _CACHE['devices'] = (now + CACHE_SECONDS, found)
    return [dict(device) for device in found]


def present():
    """Whether this host offers mdrun a GPU: `detect()` reported at least one device, unless the config says none.

    This is the one question the panel, the adapter tables and the flag builder ask about the *host*, and it is
    answered from the same 30 s cached probe `detect` already makes -- `clear_cache` still forgets it. `False` is
    the ordinary answer on a CPU-only host: no control is offered, no adapter advertises a device setting, and no
    generated command names one. `detect` cannot tell a host with no `nvidia-smi` from one whose probe cannot talk
    to its driver; `gpu_policy()` is where an operator states which it is.
    """
    return gpu_policy() != 'none' and bool(detect())


def gpu_policy():
    """`config/dashboard.json`'s `gpus` key: `"auto"` (probe the host) or `"none"` (state that it has no device).

    The probe answers `[]` both for a host with no `nvidia-smi` and for one whose driver call fails, so a host whose
    devices exist but cannot be listed would otherwise lose every GPU control and every GPU flag. `"none"` says so
    deliberately. A missing file or an unreadable value is `"auto"`: the probe is the default, never a silent "none".
    The answer is cached with the same 30 s window as the device list, and `clear_cache` forgets both.
    """
    now = time.monotonic()
    remembered = _CACHE.get('gpus')
    if remembered and remembered[0] > now:
        return remembered[1]
    choice = 'auto'
    try:
        data = json.loads((paths.PROJECT_ROOT / 'config/dashboard.json').read_text())
        if isinstance(data, dict) and data.get('gpus') in ('auto', 'none'):
            choice = data['gpus']
    except (OSError, ValueError):
        pass
    _CACHE['gpus'] = (now + CACHE_SECONDS, choice)
    return choice


def gpu_indices(settings):
    """The ordered, de-duplicated CUDA ordinals a run names: `mdrun_gpus`, else `[mdrun_gpu or 0]`.

    `mdrun_gpus` is the multi-GPU pool (a comma-separated string, or an iterable the caller already parsed);
    `mdrun_gpu` stays the first device for every single-device reader. An absent or empty pool keeps the old
    single-device answer, including its forgiving non-numeric fallback to 0. A pool that names a malformed or
    negative ordinal is refused rather than silently dropped, because a run that asked for a device must not
    start on another one.
    """
    settings = settings if isinstance(settings, dict) else {}
    requested = settings.get('mdrun_gpus')
    if isinstance(requested, str):
        parts = [part.strip() for part in requested.split(',') if part.strip()]
    elif isinstance(requested, (list, tuple, set)):
        parts = list(requested)
    elif requested in (None, ''):
        parts = []
    else:
        parts = [requested]
    if not parts:
        try:
            index = int(settings.get('mdrun_gpu') or 0)
        except (TypeError, ValueError):
            index = 0
        return [index]
    indices = []
    for part in parts:
        if isinstance(part, bool) or (isinstance(part, float) and not part.is_integer()):
            raise ValueError(f'mdrun_gpus must name device indices, not {part!r}')
        try:
            index = int(part)
        except (TypeError, ValueError) as exc:
            raise ValueError(f'mdrun_gpus must name device indices, not {part!r}') from exc
        if index < 0:
            raise ValueError('mdrun_gpus device indices must be 0 or more')
        if index not in indices:
            indices.append(index)
    return indices


def published_settings(specs):
    """One adapter's numeric settings, without the device setting on a host that reports no GPU."""
    if present():
        return specs
    return {key: spec for key, spec in specs.items() if key != 'mdrun_gpu'}


def published_choices(choices):
    """One adapter's choice settings, with no `gpu` option on a host that reports no GPU.

    The two offload schemes stay published so a form's explicit `cpu` still reaches the run; only the option that
    would ask mdrun for a device this host does not have is removed.
    """
    if present():
        return choices
    return {key: (label, tuple(option for option in options if option != 'gpu'))
            if key in ('mdrun_nb', 'mdrun_pme', 'mdrun_pmefft', 'mdrun_update') else (label, options)
            for key, (label, options) in choices.items()}


def in_use(timeout=10):
    """`{device index: compute process count}` for the devices that have one.

    Mapped through the UUIDs `detect()` returned, so a process on a device this host no longer reports is
    skipped rather than counted against an index that means something else. `{}` when nothing is running or
    nothing can be asked -- the readiness note says "none reported" rather than "idle", because a device with
    no processes at this instant is not a device that will be free when mdrun starts.
    """
    known = {device['uuid']: device['index'] for device in detect(timeout)}
    counts = {}
    for line in _lines(_run(PROCESS_QUERY, timeout)):
        parts = line.rsplit(',', 2)
        if len(parts) != 3:
            continue
        uuid = parts[0].strip()
        index = known.get(uuid)
        if index is None:
            continue
        counts[index] = counts.get(index, 0) + 1
    return counts


def describe(index, timeout=10):
    """The record for one device index, or None when this host does not report it."""
    try:
        wanted = int(index)
    except (TypeError, ValueError):
        return None
    return next((device for device in detect(timeout) if device['index'] == wanted), None)


def usage(index, timeout=10):
    """What a run's stage records about the device it used.

    The one shape both the manifest and a reader compare: the index the run chose, the name and UUID the host
    reported for it, and the compute processes measured now. A host that reported no devices leaves the name
    and UUID empty rather than inventing them -- the index is still what the command was written with.
    """
    record = describe(index, timeout) or {}
    return {'index': int(index), 'name': record.get('name'), 'uuid': record.get('uuid'),
            'bus_id': record.get('bus_id'), 'nvml_index': record.get('nvml_index'),
            'compute_processes': in_use(timeout).get(int(index), 0)}


def environment_record(environment=None):
    """`environment` with this host's devices recorded beside it -- the form a prepared manifest keeps.

    Every device present is recorded, not only the chosen one, so a report written later can still say what
    the host had when the run was prepared.
    """
    return {**(environment or {}), 'devices': detect()}


def require(index):
    """The device a run asked for, or a `ValueError` naming the ones this host has.

    A host that reports no devices is **not** a refusal: headless and CPU-only hosts exist, the command
    already assumed a GPU before this setting did, and mdrun is the thing that says so if it cannot run.
    What is refused is naming a device the host reported and does not have -- before the run is prepared
    rather than three stages in.
    """
    try:
        wanted = int(index)
    except (TypeError, ValueError) as exc:
        raise ValueError(f'mdrun_gpu must be a device index, not {index!r}') from exc
    found = detect()
    if not found:
        return None
    match = next((device for device in found if device['index'] == wanted), None)
    if match is None:
        available = ', '.join(f"{device['index']} ({device['name']})" for device in found)
        raise ValueError(f'GPU {wanted} is not present on this host; available: {available}')
    return match
