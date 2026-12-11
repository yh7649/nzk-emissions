"""Pick power's factors, calibrated to CAPSS 2021 or KEPCO's from the optional plug-in.

KEPCO's emission factors for power, by fuel and technology, are the subject of K1
(power-kepco-factors) and are not part of this package. They ship in an optional plug-in, the
package ``nzk-emissions-kepco``, under K10 (kepco-as-plugin). One setting chooses for every
output:

- ``capss_only`` (the default): no KEPCO factors, so every power technology takes its group's
  implied emission factor calibrated to CAPSS 2021, like every other sector.
- ``kepco``: KEPCO's factors from the plug-in. Asking for them without the plug-in is an error.

The default is ``POWER_FACTORS`` in ``config/constants.py``. A run can override it with
``--power-factors``. Installing the plug-in does not change the choice, and every run prints
which one it used.

The plug-in's interface, which nzk-emissions-kepco follows:

- Distribution name ``nzk-emissions-kepco``, import name ``nzk_emissions_kepco``.
- One table, ``importlib.resources.files("nzk_emissions_kepco") / "data" /
  "uncalibrated_power_factors.csv"``, with exactly the columns ``UNCALIBRATED_COLUMNS``
  (``tables.py``). This package checks it with ``validate_ef_tables`` as it loads it.
- Its version, ``importlib.metadata.version("nzk-emissions-kepco")``, goes into the emissions
  bundle's manifest with the table's SHA-256.

Reads: the plug-in's ``data/uncalibrated_power_factors.csv`` (made by nzk-emissions-kepco's own
refresh, outside this repository), only when the choice is ``kepco``.
Writes: nothing. The chosen factors go to ``tables.load_ef_tables``, and ``provenance()`` goes
into the bundle's manifest (``spatial/``) and the factor and non-CO2 metadata.
Decisions: K1 (power-kepco-factors), K10 (kepco-as-plugin)
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
import hashlib
import importlib.metadata
import importlib.resources
import importlib.util
import io
import sys

import pandas as pd

from nzk_emissions.config.constants import POWER_FACTORS
from nzk_emissions.factors.tables import UNCALIBRATED_COLUMNS, EFGroupError, read_reference_table

# The plug-in's names and the path of its one table inside it (the interface above).
PLUGIN_DISTRIBUTION = "nzk-emissions-kepco"
PLUGIN_PACKAGE = "nzk_emissions_kepco"
PLUGIN_TABLE = ("data", "uncalibrated_power_factors.csv")
CHOICES = ("capss_only", "kepco")
# What a run prints after its choice: how to get the other one.
ALTERNATIVE = {
    "capss_only": "For KEPCO's, use --power-factors kepco with the nzk-emissions-kepco plug-in",
    "kepco": "For power calibrated to CAPSS 2021, use --power-factors capss_only",
}


class PowerFactorError(EFGroupError):
    """Raised when KEPCO's factors are asked for but cannot be had."""


@dataclass(frozen=True)
class PowerFactors:
    """The power factors a build uses, and where they came from."""

    choice: str  # capss_only or kepco
    uncalibrated: pd.DataFrame  # the uncalibrated factor rows, none for capss_only
    plugin_version: str | None = None
    table_sha256: str | None = None

    def provenance(self) -> dict[str, object]:
        """What the bundle's manifest records about the power factors."""
        kepco = self.choice == "kepco"
        return {
            "choice": self.choice,
            "plugin": PLUGIN_DISTRIBUTION if kepco else None,
            "plugin_version": self.plugin_version,
            "table": f"{PLUGIN_PACKAGE}/{'/'.join(PLUGIN_TABLE)}" if kepco else None,
            "table_sha256": self.table_sha256,
        }


def plugin_installed() -> bool:
    """Whether the nzk-emissions-kepco plug-in can be imported."""
    return importlib.util.find_spec(PLUGIN_PACKAGE) is not None


def capss_power_factors() -> PowerFactors:
    """No KEPCO factors: every power technology takes its group's implied factor (CAPSS 2021)."""
    # An empty table read the way the plug-in's is, so the two choices differ only in rows.
    header = io.StringIO(",".join(UNCALIBRATED_COLUMNS) + "\n")
    return PowerFactors("capss_only", pd.read_csv(header, dtype=str, keep_default_na=False))


def load_power_factors(
    choice: str | PowerFactors | None = None, *, source: str = "--power-factors"
) -> PowerFactors:
    """The power factors for ``choice`` (``capss_only``, ``kepco``, or None for the default).

    A ``PowerFactors`` already loaded is returned as it is, so a caller can pass on its choice.
    The choice and ``source``, where a given choice came from, are printed to stderr, so no run
    passes silently as the other kind.
    """
    if isinstance(choice, PowerFactors):
        return choice
    # K10 (kepco-as-plugin): the setting in config/constants.py unless the run names one.
    # Installing the plug-in does not change it.
    if choice is None:
        choice, source = POWER_FACTORS, "POWER_FACTORS in config/constants.py"
    if choice not in CHOICES:
        raise PowerFactorError(f"power factors are one of {list(CHOICES)}, not {choice!r}")
    print(f"power factors: {choice}, from {source}. {ALTERNATIVE[choice]}.", file=sys.stderr)
    if choice == "capss_only":
        return capss_power_factors()
    if not plugin_installed():
        raise PowerFactorError(
            "KEPCO's power factors need the nzk-emissions-kepco plug-in: install "
            "nzk-emissions-kepco, or use --power-factors capss_only"
        )
    try:
        version = importlib.metadata.version(PLUGIN_DISTRIBUTION)
    except importlib.metadata.PackageNotFoundError:
        # Importable but not installed (only on PYTHONPATH): no version to record.
        raise PowerFactorError(
            f"{PLUGIN_PACKAGE} can be imported but is not installed; install "
            f"{PLUGIN_DISTRIBUTION} with pip so the manifest can record its version"
        ) from None
    resource = importlib.resources.files(PLUGIN_PACKAGE).joinpath(*PLUGIN_TABLE)
    with importlib.resources.as_file(resource) as path:
        if not path.is_file():
            raise PowerFactorError(f"the {PLUGIN_DISTRIBUTION} plug-in has no {path.name}")
        uncalibrated = read_reference_table(path, UNCALIBRATED_COLUMNS)
        # The table's checksum and the plug-in's version go into the bundle's manifest, so a
        # run records exactly which KEPCO factors it used.
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return PowerFactors(
        "kepco",
        uncalibrated,
        plugin_version=version,
        table_sha256=digest,
    )


def add_power_factors_option(parser: argparse.ArgumentParser, *, check: bool = False) -> None:
    """Add ``--power-factors {capss_only,kepco}`` to a command (``check``: the factor build's)."""
    default = "capss_only with --check, else " if check else ""
    parser.add_argument(
        "--power-factors",
        choices=CHOICES,
        default=None,
        help="capss_only: factors calibrated to CAPSS 2021, like every other sector; kepco: "
        "KEPCO's factors by fuel and technology, from the nzk-emissions-kepco plug-in "
        f"(default: {default}POWER_FACTORS in config/constants.py, now {POWER_FACTORS})",
    )
