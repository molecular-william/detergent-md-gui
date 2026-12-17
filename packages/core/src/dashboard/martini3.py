"""The published Martini 3 force field: one copy under `references/` that every run reads.

`references/` is the vendored upstream -- the published lipidome, the sugar reference and their licences. This module
is the one place that answers where a Martini file is, so no run copies one and no two readers can disagree about
which bytes a run simulated with.

Three properties are deliberate:

* **Read in place from `references/`.** The published set lives once in the repository, beside the code. There is no
  per-workspace install to keep in sync. A topology names the shared file by a path relative to where the topology
  will be read (`include`), so a run folder must stay at the same relative position to the checkout; moving either
  one on its own breaks that spelling.
* **Append-only by policy.** Existing published files under `references/` are never rewritten in place: a new
  upstream release is new files (or a new directory) under `references/`, so an old run's path still names the bytes
  it simulated with. `VERSION` and `SOURCE` name the set this code serves; every run records them.
* **A name is checked against the set.** A file the published set does not hold is refused, so a typo cannot become
  a stage input.

The relative include is the reason this module exists at all: GROMACS resolves `#include` from the working directory,
so a topology names the shared file by a path computed from where the topology will be read (`include`).
"""
from __future__ import annotations

import os
from pathlib import Path

from . import paths

#: Where the vendored upstream lives, relative to the project root. This is also the runtime source every run reads.
UPSTREAM_ITPS = 'references/M3-Lipid-Parameters/ITPs'
#: The files that are not in the lipidome's `ITPs/` directory but are still part of the official set.
UPSTREAM_EXTRA = {
    'martini_v3.0.0_sugars_v2.itp': 'references/martini_v3.0.0_sugars_v2.itp',
    'martini_v3.0.0_sugars_v2.source.json': 'references/martini_v3.0.0_sugars_v2.source.json',
    'LICENSE.txt': 'references/M3-Lipid-Parameters/LICENSE.txt',
    'README.md': f'{UPSTREAM_ITPS}/README.md',
}

#: The files a CG system needs: the bead types, the water molecule type and the ion molecule types. Named here, and by
#: every adapter, so the topology writer and the input record cannot drift apart.
REQUIRED = ('martini_v3.0.0.itp', 'martini_v3.0.0_solvents_v1.itp', 'martini_v3.0.0_ions_v1.itp')
#: The published sugar reference and the sidecar that says where it came from.
SUGARS = ('martini_v3.0.0_sugars_v2.itp', 'martini_v3.0.0_sugars_v2.source.json')

#: Where the set came from. Recorded in every run that simulated with it.
SOURCE = {
    'repository': 'https://github.com/Martini-Force-Field-Initiative/M3-Lipid-Parameters.git',
    'commit': '2121527',
    'doi': '10.1021/acscentsci.5c00755',
    'citation': 'Pedersen et al., The Martini 3 Lipidome, ACS Central Science (2025)',
    'license': 'Apache-2.0',
}

#: The published set version this code serves. A new upstream release is a new version string and (by the freeze
#: policy) new files under `references/`, never a rewrite of the files an older run names.
VERSION = f'v3.0.0-{SOURCE["commit"]}'


def _root(project_root=None) -> Path:
    """The checkout holding `references/`: the published set is shipped with the code, not with a workspace."""
    return Path(project_root) if project_root is not None else paths.PROJECT_ROOT


def names(project_root=None) -> tuple[str, ...]:
    """Every file of the official set, from the upstream tree: the lipidome's ITPs and the sugar reference."""
    itps = _root(project_root) / UPSTREAM_ITPS
    if not itps.is_dir():
        raise ValueError(f'the Martini 3 upstream is missing: {itps}')
    found = tuple(sorted(path.name for path in itps.glob('*.itp') if path.is_file() and not path.is_symlink()))
    if not found:
        raise ValueError(f'the Martini 3 upstream holds no topology: {itps}')
    return found + tuple(sorted(UPSTREAM_EXTRA))


def _checked(name: str, project_root=None) -> str:
    name = str(name)
    if name not in names(project_root):
        raise ValueError(f'{name!r} is not a file of the published Martini 3 set')
    return name


def _spelling(name: str, project_root=None) -> str:
    """The file's repository-relative spelling, after checking the set holds it."""
    checked = _checked(name, project_root)
    return UPSTREAM_EXTRA[checked] if checked in UPSTREAM_EXTRA else f'{UPSTREAM_ITPS}/{checked}'


def relative(name: str, *, project_root=None) -> str:
    """The published file's repository-relative spelling, for an input record."""
    return _spelling(name, project_root)


def path(name: str, *, project_root=None) -> Path:
    """One published file, read where the repository holds it; never copied into a run."""
    source = _root(project_root) / _spelling(name, project_root)
    if source.is_symlink() or not source.is_file():
        raise ValueError(f'the Martini 3 upstream file is missing: {source}')
    return source


def include(name: str, start, *, project_root=None) -> str:
    """How a topology written in `start` names one published file: relative, from the topology's own directory."""
    target = path(name, project_root=project_root)
    return Path(os.path.relpath(target, Path(start))).as_posix()


def system_topology(directory, itp, residue, title, *, force_field, solvents, ions=None,
                    project_root=None) -> str:
    """The system_EMPTY.top a CG run writes: the published Martini ITPs, the model, and one molecule."""
    include_ions = f'#include "{include(ions, directory, project_root=project_root)}"\n' if ions else ''
    return (f'#include "{include(force_field, directory, project_root=project_root)}"\n'
            f'#include "{include(solvents, directory, project_root=project_root)}"\n'
            f'{include_ions}'
            f'#include "{itp}"\n'
            f'[ system ]\n{title}\n'
            f'[ molecules ]\n{residue} 1\n')
