"""Running BaseX queries (gcam_nonco2/gcam_db/basex.py)."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

from nzk_emissions.gcam_nonco2.gcam_db.basex import BASEX_ENV, run_query


def test_a_database_folder_with_a_space_reaches_basex_through_a_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # JAVA_TOOL_OPTIONS splits at whitespace, and the stand-in BaseX lists the folder it was given.
    folder = tmp_path / "BaseX Databases"
    (folder / "ref").mkdir(parents=True)
    script = tmp_path / "fake_basex.py"
    script.write_text(
        "import os, sys\n"
        "path = os.environ['JAVA_TOOL_OPTIONS'].split('-Dorg.basex.DBPATH=')[1]\n"
        "print(' ' not in path, sorted(os.listdir(path)))\n"
    )
    monkeypatch.setenv(BASEX_ENV, f"{sys.executable} {script}")
    monkeypatch.delenv("JAVA_TOOL_OPTIONS", raising=False)
    output = run_query(tmp_path / "query.xq", bindings={}, db_path=folder)
    assert output.strip() == "True ['ref']"
