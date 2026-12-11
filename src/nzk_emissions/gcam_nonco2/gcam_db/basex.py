"""Run XQuery files against GCAM scenario databases with the BaseX command line.

Only nzk_emissions.gcam_nonco2.gcam_db.nonco2_by_sector uses it here. The pipeline's GCAM
reader, with its own copy of this runner, is in APHIAM.

The command defaults to `basex` on PATH. Set NZK_EMISSIONS_BASEX to use another one, for
example the jar that ships with GCAM:

    NZK_EMISSIONS_BASEX="java -cp /path/to/gcam/libs/jars/BaseX.jar org.basex.BaseX"

A database is opened by name from BaseX's database directory (DBPATH). DBPATH is a global
BaseX option that cannot be changed from the command line, so a database dropped somewhere
else is reached by passing it as a Java system property through JAVA_TOOL_OPTIONS, which
every JVM reads whatever launcher started it. That variable splits at whitespace, so a folder
whose path has a space is passed as a temporary link without one.

Reads: an XQuery file and the BaseX databases it names (registered in BaseX, or under
``db_path``), and the ``NZK_EMISSIONS_BASEX`` environment variable (``make ... BASEX=`` sets it).
Writes: nothing. It returns the query's standard output to ``nonco2_by_sector``.
Decisions: none
"""

from __future__ import annotations

import os
from pathlib import Path
import shlex
import subprocess
import tempfile

BASEX_ENV = "NZK_EMISSIONS_BASEX"


class BaseXQueryError(RuntimeError):
    """Raised when the BaseX command is missing or a query fails."""


def basex_command() -> list[str]:
    """The BaseX command line: ``basex`` on PATH, or what ``NZK_EMISSIONS_BASEX`` says."""
    return shlex.split(os.environ.get(BASEX_ENV, "basex"))


def run_query(
    query_path: Path,
    *,
    bindings: dict[str, str],
    db_path: Path | None = None,
) -> str:
    """Run one XQuery file and return its standard output."""
    command = basex_command()
    # Each binding sets one of the query's external variables (``-b name=value``).
    for name, value in bindings.items():
        command += ["-b", f"{name}={value}"]
    command.append(str(query_path))
    env = None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            if db_path is not None:
                db_path = db_path.resolve()
                # JAVA_TOOL_OPTIONS splits at whitespace, so a folder whose path has a space
                # is reached through a link at a path without one.
                if any(char.isspace() for char in str(db_path)):
                    link = Path(tmp) / "databases"
                    link.symlink_to(db_path, target_is_directory=True)
                    db_path = link
                env = dict(os.environ)
                option = f"-Dorg.basex.DBPATH={db_path}"
                env["JAVA_TOOL_OPTIONS"] = " ".join(
                    filter(None, [env.get("JAVA_TOOL_OPTIONS"), option])
                )
            result = subprocess.run(command, capture_output=True, text=True, check=False, env=env)
    except FileNotFoundError as error:
        raise BaseXQueryError(
            f"`{command[0]}` is not on PATH. Install BaseX, or set {BASEX_ENV} to the command "
            "that runs it (for example the jar that ships with GCAM)."
        ) from error
    if result.returncode != 0:
        target = bindings.get("db-name") or bindings.get("scenario-label", "")
        where = f"in {db_path}" if db_path is not None else "registered in BaseX (basex -c LIST)"
        raise BaseXQueryError(
            f"BaseX query against {target!r} failed; is a database of that name {where}?\n"
            f"{result.stderr}"
        )
    return result.stdout
