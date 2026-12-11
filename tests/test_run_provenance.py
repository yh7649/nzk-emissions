"""The ``producer`` record names the code that runs, even when another copy is installed.

APHIAM checks a bundle's ``producer.commit`` against the commit its region config pins, so the
record must follow the running code. It names a checkout's HEAD when the package runs from a git
checkout (also when the venv holds an install of another one), the commit pip recorded when it runs
from an installed copy (also when that copy's venv sits inside another repository), and the code's
own ``__version__`` whatever the installed metadata says. A build keeps the record it started with.

Each case is built in ``tmp_path`` (git repositories and a dist-info folder), so nothing depends on
this machine's venv.
"""

from __future__ import annotations

from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import unicodedata
from urllib.parse import unquote, urlparse
import warnings

import pytest

import nzk_emissions
from nzk_emissions.gcam_nonco2 import versions as nonco2_versions
from nzk_emissions.run import provenance

pytestmark = pytest.mark.skipif(
    shutil.which("git") is None,
    reason="git is not installed, so producer()'s checkout cases were not tested",
)

ROOT = Path(__file__).resolve().parents[1]
VERSION = nzk_emissions.__version__
PINNED = "c" * 40
GIT_INSTALL = {
    "url": "https://github.com/example/nzk-emissions.git",
    "vcs_info": {"vcs": "git", "commit_id": PINNED, "requested_revision": "v" + VERSION},
}
# A folder name and another spelling a case-insensitive disk (macOS, Windows) takes for it:
# another case, and a Hangul name in NFD (as macOS once stored it) typed in NFC.
SPELLINGS = {
    "case": ("NZK", "nzk"),
    "unicode_form": (unicodedata.normalize("NFD", "연구"), unicodedata.normalize("NFC", "연구")),
}


@pytest.fixture(autouse=True)
def _plain_git(monkeypatch: pytest.MonkeyPatch) -> None:
    # A git hook or wrapper may point git at another repository, but these repositories are ours.
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_CEILING_DIRECTORIES"):
        monkeypatch.delenv(name, raising=False)


def git(where: Path, *args: str) -> str:
    identity = ["-c", "user.name=test", "-c", "user.email=test@example.invalid"]
    command = ["git", "-C", str(where), *identity, "-c", "commit.gpgsign=false", *args]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout.strip()


def repository(folder: Path, files: dict[str, str]) -> str:
    """A git repository at ``folder`` with ``files`` committed. Returns its HEAD."""
    folder.mkdir(parents=True, exist_ok=True)
    git(folder, "init", "-q")
    for name, text in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    git(folder, "add", "--", *files)
    git(folder, "commit", "-q", "--no-verify", "-m", "start")
    return git(folder, "rev-parse", "HEAD")


def checkout(folder: Path) -> tuple[Path, str]:
    """A checkout of this package (``src/nzk_emissions`` tracked). Returns its package and HEAD."""
    head = repository(folder, {"src/nzk_emissions/__init__.py": f'__version__ = "{VERSION}"\n'})
    return folder / "src" / "nzk_emissions", head


def installed(site: Path, version: str, direct_url: dict | None) -> metadata.Distribution:
    """An nzk-emissions dist-info in ``site``, as pip writes it."""
    info = site / f"nzk_emissions-{version}.dist-info"
    info.mkdir(parents=True)
    (info / "METADATA").write_text(
        f"Metadata-Version: 2.1\nName: nzk-emissions\nVersion: {version}\n", encoding="utf-8"
    )
    if direct_url is not None:
        (info / "direct_url.json").write_text(json.dumps(direct_url), encoding="utf-8")
    return metadata.PathDistribution(info)


def installed_copy(site: Path, version: str, direct_url: dict | None) -> metadata.Distribution:
    """A non-editable install: the package's files and its dist-info in ``site``."""
    (site / "nzk_emissions").mkdir(parents=True)
    (site / "nzk_emissions" / "__init__.py").write_text("", encoding="utf-8")
    return installed(site, version, direct_url)


def run_from(
    monkeypatch: pytest.MonkeyPatch, package: Path, distribution: metadata.Distribution | None
) -> None:
    monkeypatch.setattr(provenance, "PACKAGE_DIR", package)
    monkeypatch.setattr(provenance, "_installed", lambda: distribution)


def respelled(folder: Path, stored: str, typed: str) -> Path:
    """``folder / typed``, the folder ``folder / stored`` reached through another spelling."""
    (folder / stored).mkdir(parents=True, exist_ok=True)
    if typed in os.listdir(folder) or not (folder / typed).is_dir():
        pytest.skip(f"this filesystem keeps {typed!r} and {stored!r} apart")
    # Python keeps the spelling it was given, as PACKAGE_DIR does for a sys.path entry.
    return (folder / typed).resolve()


def test_a_checkout_reports_its_head_while_another_checkout_is_installed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The shared venv's editable install points at the main checkout, at another commit and
    # an older version. The code runs from a worktree's src/ on PYTHONPATH.
    main_head = repository(tmp_path / "main", {"src/nzk_emissions/__init__.py": ""})
    package, head = checkout(tmp_path / "worktree")
    editable = {"url": (tmp_path / "main").as_uri(), "dir_info": {"editable": True}}
    run_from(monkeypatch, package, installed(tmp_path / "site", "0.2.0", editable))

    with pytest.warns(UserWarning, match="metadata says 0.2.0"):
        record = provenance.producer()

    assert record["commit"] == head != main_head
    assert record["version"] == VERSION
    assert record["uncommitted_changes"] is False
    assert record["source"] == (tmp_path / "worktree").resolve().as_uri()

    (package / "__init__.py").write_text("# edited\n", encoding="utf-8")
    with pytest.warns(UserWarning):
        assert provenance.producer()["uncommitted_changes"] is True


def test_an_installed_copy_in_another_repository_reports_its_pip_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # APHIAM/.venv: a git install at the pinned commit, inside APHIAM's own checkout.
    aphiam = tmp_path / "APHIAM"
    aphiam_head = repository(aphiam, {".gitignore": ".venv/\n", "README.md": "APHIAM\n"})
    site = aphiam / ".venv" / "lib" / "python3.12" / "site-packages"
    run_from(monkeypatch, site / "nzk_emissions", installed_copy(site, VERSION, GIT_INSTALL))

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        record = provenance.producer()
        source = nonco2_versions.code_source()

    # Exactly the record of a clean git install, as APHIAM checks it against its pin.
    assert record == {
        "package": "nzk-emissions",
        "version": VERSION,
        "commit": PINNED,
        "uncommitted_changes": False,
        "source": GIT_INSTALL["url"],
    }
    assert aphiam_head != PINNED
    assert source == {"version": VERSION, "commit": PINNED, "uncommitted_changes": False}


def test_an_install_that_is_not_the_running_code_gives_no_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The code runs from a copy outside any checkout (an unpacked sdist on PYTHONPATH).
    running = tmp_path / "unpacked" / "nzk_emissions"
    running.mkdir(parents=True)
    (running / "__init__.py").write_text("", encoding="utf-8")
    repository(tmp_path / "main", {"src/nzk_emissions/__init__.py": ""})
    editable = {"url": (tmp_path / "main").as_uri(), "dir_info": {"editable": True}}
    for distribution in (
        installed(tmp_path / "editable", VERSION, editable),
        installed_copy(tmp_path / "site", VERSION, GIT_INSTALL),
    ):
        run_from(monkeypatch, running, distribution)
        record = provenance.producer()
        assert record["commit"] is None
        assert record["source"] is None
        assert record["version"] == VERSION


def test_a_stale_metadata_version_is_recorded_and_warned(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = tmp_path / "site"
    run_from(monkeypatch, site / "nzk_emissions", installed_copy(site, "0.2.0", GIT_INSTALL))

    with pytest.warns(UserWarning, match=rf"says 0\.2\.0.*code that runs is {re.escape(VERSION)}"):
        record = provenance.producer()

    assert record["version"] == VERSION
    assert record["installed_version"] == "0.2.0"
    assert list(record) == [
        "package",
        "version",
        "commit",
        "uncommitted_changes",
        "source",
        "installed_version",
    ]


def test_without_an_installed_distribution_the_checkout_still_names_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package, head = checkout(tmp_path / "checkout")
    run_from(monkeypatch, package, None)

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        record = provenance.producer()

    assert record == {
        "package": "nzk-emissions",
        "version": VERSION,
        "commit": head,
        "uncommitted_changes": False,
        "source": (tmp_path / "checkout").resolve().as_uri(),
    }


def test_nothing_known_leaves_the_commit_empty(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    running = tmp_path / "copy" / "nzk_emissions"
    running.mkdir(parents=True)
    (running / "__init__.py").write_text("", encoding="utf-8")
    run_from(monkeypatch, running, None)

    assert provenance.producer() == {
        "package": "nzk-emissions",
        "version": VERSION,
        "commit": None,
        "uncommitted_changes": None,
        "source": None,
    }


def test_this_suite_names_this_checkouts_head() -> None:
    # The suite runs this checkout's src/ (pyproject.toml's pytest pythonpath), whatever the
    # venv has installed.
    head = provenance._git(ROOT, "rev-parse", "HEAD")
    tracked = provenance._git(ROOT, "ls-files", "--error-unmatch", "src/nzk_emissions/__init__.py")
    if head is None or tracked is None:
        pytest.skip("these tests are not in a git checkout of nzk-emissions")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # the venv may hold an install of another version
        record = provenance.producer()
    assert record["commit"] == head
    assert record["version"] == VERSION
    # git spells the checkout as the disk does, which this file's path need not.
    assert Path(unquote(urlparse(str(record["source"])).path)).samefile(ROOT)


@pytest.mark.parametrize("spelling", SPELLINGS, ids=list(SPELLINGS))
def test_a_checkout_reached_through_another_spelling_still_names_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spelling: str
) -> None:
    # PYTHONPATH=$PWD/src after `cd .../nzk/...`: $PWD keeps the typed spelling, git gives the
    # one on disk. git, not a string comparison, decides that they are one checkout.
    stored, typed = SPELLINGS[spelling]
    package, head = checkout(tmp_path / stored / "checkout")
    run_from(monkeypatch, respelled(tmp_path, stored, typed) / "checkout/src/nzk_emissions", None)

    record = provenance.producer()

    assert record["commit"] == head
    assert record["uncommitted_changes"] is False
    assert Path(unquote(urlparse(str(record["source"])).path)).samefile(package.parents[1])


@pytest.mark.parametrize("spelling", SPELLINGS, ids=list(SPELLINGS))
def test_an_installed_copy_reached_through_another_spelling_reports_its_pip_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, spelling: str
) -> None:
    stored, typed = SPELLINGS[spelling]
    distribution = installed_copy(tmp_path / stored / "site", VERSION, GIT_INSTALL)
    run_from(monkeypatch, respelled(tmp_path, stored, typed) / "site/nzk_emissions", distribution)

    assert provenance.producer()["commit"] == PINNED


def test_an_untracked_file_in_the_package_is_an_uncommitted_change(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "checkout"
    repository(
        folder,
        {
            ".gitignore": "__pycache__/\n",
            "src/nzk_emissions/__init__.py": f'__version__ = "{VERSION}"\n',
        },
    )
    package = folder / "src" / "nzk_emissions"
    run_from(monkeypatch, package, None)

    # Outside the package, and ignored files inside it, are not code the run can load.
    (folder / "notes.txt").write_text("scratch\n", encoding="utf-8")
    (package / "__pycache__").mkdir()
    (package / "__pycache__" / "extra.cpython-311.pyc").write_bytes(b"")
    assert provenance.producer()["uncommitted_changes"] is False

    # A module or table HEAD lacks is.
    for name in ("extra.py", "reference/extra_table.csv"):
        path = package / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("x\n", encoding="utf-8")
        assert provenance.producer()["uncommitted_changes"] is True
        path.unlink()
    assert provenance.producer()["uncommitted_changes"] is False


def test_a_build_keeps_the_record_it_started_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    package, first = checkout(tmp_path / "checkout")
    run_from(monkeypatch, package, None)

    with provenance.recording() as record:
        # Another process commits in the same checkout while the build runs.
        (package / "__init__.py").write_text("# moved on\n", encoding="utf-8")
        git(tmp_path / "checkout", "commit", "-q", "--no-verify", "-am", "moved")
        record["commit"] = "changed by a caller"  # the build's record is not shared
        assert provenance.producer()["commit"] == first
        assert nonco2_versions.code_source()["commit"] == first
        with provenance.recording() as inner:  # a build inside a build keeps the outer record
            assert inner["commit"] == first

    moved = git(tmp_path / "checkout", "rev-parse", "HEAD")
    assert provenance.producer()["commit"] == moved != first
