"""Record the version and commit of the nzk-emissions code that wrote an output.

Every bundle manifest carries this as ``producer`` so APHIAM can record, and check, the
provider release a run used. It describes the code that runs, which need not be the package
the environment has installed (a worktree's ``src/`` on ``PYTHONPATH``, an editable install
of another checkout):

- ``version`` is the version of the code that runs (``nzk_emissions.__version__``). It does
  not come from the installed package metadata, because an editable install keeps the metadata
  of the day it was installed and after a version bump would label new code with the old
  release. When the two differ, ``installed_version`` records the metadata's and a warning
  says so.
- When the running package is a file tracked by a git checkout (a development checkout, a
  worktree, an editable install), ``commit`` is that checkout's HEAD, ``source`` its ``file:``
  URL, and ``uncommitted_changes`` whether the code differs from HEAD. It does when a tracked
  file changed anywhere in the checkout, or an untracked file (not ignored) sits inside the
  package, such as a new module or table. Only a tracked file counts. An installed copy in a venv
  that sits inside another repository (``APHIAM/.venv``) is not that repository's code. Git decides
  which checkout holds the package, so a path spelled differently from the folder on disk
  (another case on a case-insensitive disk, a Hangul name in another Unicode form) still
  finds it.
- Otherwise the code runs from an installed copy. A git install records its commit in pip's
  ``direct_url.json`` (``uncommitted_changes`` false, ``source`` the URL it was installed
  from), used only when that install is the code that runs. Nothing known leaves ``commit``
  empty.

A build takes the record once, when it starts (``recording``), and every output it writes
carries that record: the code that runs is the code loaded then, even if the checkout's HEAD
moves during the build (another process commits or switches branch in the same checkout).

Reads: git (the checkout that holds the running package), the installed package metadata
(pip's ``direct_url.json``).
Writes: nothing itself. The record goes into the bundle manifest (``spatial/bundle.py``) and the
non-CO2 metadata (``gcam_nonco2/``).
Decisions: none
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from importlib import metadata
import json
from pathlib import Path
import subprocess
from urllib.parse import unquote, urlparse
import warnings

from nzk_emissions import __version__

DISTRIBUTION = "nzk-emissions"
# The package that runs: the nzk_emissions folder this module (in its run/) was imported from.
PACKAGE_DIR = Path(__file__).resolve().parents[1]
# The record of the build under way, taken when it started (``recording``).
_TAKEN: ContextVar[dict[str, object] | None] = ContextVar("nzk_emissions_producer", default=None)


def _git(checkout: Path, *args: str) -> str | None:
    """Run a git command in ``checkout``. Returns None if git is missing or this is not a checkout."""
    try:
        result = subprocess.run(
            ["git", "-C", str(checkout), *args], capture_output=True, text=True, check=True
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    return result.stdout.strip()


def _installed() -> metadata.Distribution | None:
    """The installed nzk-emissions distribution, which need not be the code that runs."""
    try:
        return metadata.distribution(DISTRIBUTION)
    except metadata.PackageNotFoundError:
        return None


def _tracking_checkout(package_dir: Path) -> Path | None:
    """The git checkout that tracks the running package's ``__init__.py``, if any.

    git matches the path itself. Python keeps a path's spelling (``/nzk/`` for the folder
    ``/NZK/`` on a case-insensitive disk), so comparing it with git's spelling of the checkout
    would miss.
    """
    if _git(package_dir, "ls-files", "--error-unmatch", "--", "__init__.py") is None:
        return None
    top = _git(package_dir, "rev-parse", "--show-toplevel")
    return Path(top) if top else None


def _uncommitted(checkout: Path, package_dir: Path) -> bool | None:
    """Whether the running code differs from the checkout's HEAD, if git can tell.

    A tracked file changed anywhere in the checkout, or an untracked file inside the package
    that git does not ignore (a module or table HEAD lacks, which the run may read).
    """
    tracked = _git(checkout, "status", "--porcelain", "--untracked-files=no")
    untracked = _git(package_dir, "ls-files", "--others", "--exclude-standard", "--", ".")
    if tracked is None or untracked is None:
        return None
    return bool(tracked or untracked)


def _same(path: Path, other: Path) -> bool:
    """Whether two paths name one file or folder, however each is spelled."""
    try:
        return path.samefile(other)
    except OSError:
        return False


def _runs_installed(distribution: metadata.Distribution, info: dict, package_dir: Path) -> bool:
    """Whether the code that runs is this installed distribution's copy."""
    running = package_dir / "__init__.py"
    if info.get("dir_info", {}).get("editable"):
        url = str(info.get("url", ""))
        if not url.startswith("file:"):
            return False
        project = Path(unquote(urlparse(url).path))
        return any(_same(folder, project) for folder in running.parents)
    installed = Path(str(distribution.locate_file(f"{package_dir.name}/__init__.py")))
    return _same(installed, running)


def _record() -> dict[str, object]:
    """The record as it stands now (``producer``)."""
    record: dict[str, object] = {
        "package": DISTRIBUTION,
        "version": __version__,
        "commit": None,
        "uncommitted_changes": None,
        "source": None,
    }
    distribution = _installed()
    if distribution is not None and distribution.version != __version__:
        record["installed_version"] = distribution.version
        warnings.warn(
            f"The installed {DISTRIBUTION} metadata says {distribution.version}, but the "
            f"code that runs is {__version__}; outputs record {__version__} (and "
            "installed_version). Reinstall the package (pip install -e .) to clear this, "
            "unless another checkout's src/ is on PYTHONPATH on purpose.",
            stacklevel=2,
        )
    # Case 1: the code runs from a git checkout, so HEAD (plus whether it has edits) names it.
    checkout = _tracking_checkout(PACKAGE_DIR)
    if checkout is not None:
        record["commit"] = _git(checkout, "rev-parse", "HEAD")
        record["uncommitted_changes"] = _uncommitted(checkout, PACKAGE_DIR)
        record["source"] = checkout.as_uri()
        return record
    # Case 2: the code runs from an installed copy, and pip recorded the commit of a git install.
    if distribution is None:
        return record
    direct = distribution.read_text("direct_url.json")
    if not direct:
        return record
    info = json.loads(direct)
    if not _runs_installed(distribution, info, PACKAGE_DIR):
        return record
    record["source"] = info.get("url")
    commit = info.get("vcs_info", {}).get("commit_id")
    if commit:
        record["commit"] = commit
        record["uncommitted_changes"] = False
    return record


def producer() -> dict[str, object]:
    """Package, version, commit, whether the checkout had uncommitted changes, and source.

    Adds ``installed_version`` only when the installed metadata names another version than
    the running code. During a build (``recording``) it is the record taken when the build
    started.
    """
    taken = _TAKEN.get()
    return dict(taken) if taken is not None else _record()


@contextmanager
def recording() -> Iterator[dict[str, object]]:
    """Take the ``producer`` record once, when a build starts, for every output it writes.

    Wraps a build (``with recording():``, or ``@recording()`` on its function). A build
    started inside another keeps the outer one's record.
    """
    if _TAKEN.get() is not None:
        yield producer()
        return
    token = _TAKEN.set(_record())
    try:
        yield producer()
    finally:
        _TAKEN.reset(token)
