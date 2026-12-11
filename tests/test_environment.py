"""What the tests and the build run on.

The suite tests this checkout's code, even from a git worktree that shares the main
checkout's venv (whose editable install points at the main checkout). Every make target is
phony.
"""

from __future__ import annotations

from pathlib import Path
import re

import nzk_emissions

ROOT = Path(__file__).resolve().parents[1]
MAKEFILE = (ROOT / "Makefile").read_text(encoding="utf-8")


def test_the_suite_tests_this_checkouts_code() -> None:
    # pyproject.toml's pytest pythonpath (and the Makefile's PYTHONPATH) put src/ first.
    assert Path(nzk_emissions.__file__).resolve().parent == ROOT / "src" / "nzk_emissions"


def test_every_make_target_is_phony() -> None:
    text = MAKEFILE.replace("\\\n", " ")
    targets = set(re.findall(r"^([a-z][a-z0-9-]*):", text, re.M))
    phony = {
        name
        for line in text.splitlines()
        if line.startswith(".PHONY:")
        for name in line.split(":", 1)[1].split()
    }
    assert targets <= phony, sorted(targets - phony)
