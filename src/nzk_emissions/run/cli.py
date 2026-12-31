"""Build the emissions bundle from APHIAM's GCAM activity in one call.

This is the entry point APHIAM calls for South Korea (``nzk-emissions build``, or
``build()`` from Python). APHIAM reads the GCAM scenarios and writes an activity folder
(schema ``aphiam/gcam-activity/1``, ``nzk_emissions.run.activity``). Run on its own, the build
takes a folder of GCAM scenarios instead (``--scenarios``) and reads them with APHIAM's own
reader (the ``standalone`` extra), so a scenario gives the same activity, factors and emissions
bundle either way. The build runs every step that is missing or out of date:

1. Fetch the raw inputs (CAPSS and the map layers) that are not on disk yet.
2. Import the activity folder into the workspace. Given scenarios, first write the folder from
   them.
3. Build the spatial surrogate weights if they are missing or older than the spatial rules.
4. Calibrate each scenario's factors on its own 2021, project, spatially allocate, and write one
   job per scenario-year with the manifest APHIAM reads.

Outputs go under the workspace root (``NZK_EMISSIONS_HOME``). The function returns the
path of the bundle manifest.

Reads: an APHIAM activity folder (``--activity``, made by APHIAM) or a folder of GCAM scenarios
(``--scenarios``, default ``scenarios/``). With ``--mass-source gcam``, the main runs' mode, it
also reads GCAM's own emissions tables in that folder (``<label>.emissions.csv``). Also the
packaged spatial rule tables (to see whether the surrogate weights are out of date) and the
emission factor multiplier table (``--ef-multipliers``, optional).
Writes: through the steps it calls: ``data/raw/`` (``input_files.py``, ``spatial/sources.py``),
``data/interim/scenario_activity/`` (standalone runs), the imported activity table
(``activity.py``), the surrogate weights (``spatial/surrogates.py``), and the emissions bundle
``model_inputs/emissions_bundle/<label>/<year>/`` with its ``manifest.json``
(``spatial/bundle.py``), which APHIAM reads.
Decisions: none here. The options pass on choices made elsewhere. ``--power-factors`` picks
K10 (kepco-as-plugin) in ``factors/power_factors.py``, ``--mass-source gcam`` gives the main runs'
masses (S5 (gcam-emissions-for-main-runs)), and ``--ef-multipliers`` runs a sensitivity case of
F1 (constant-factors-from-2021).
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Sequence

from nzk_emissions.config.constants import ACTIVITY_YEARS, GCAM_REGION
from nzk_emissions.config.paths import (
    REFERENCE_DIR,
    SCENARIO_ACTIVITY_CACHE_DIR,
    SCENARIO_ACTIVITY_DIR,
    SCENARIOS_DIR,
    SPATIAL_INTERIM_DIR,
)
from nzk_emissions.factors.power_factors import (
    PowerFactorError,
    add_power_factors_option,
    load_power_factors,
)
from nzk_emissions.run.activity import (
    ActivityError,
    import_activity,
    read_emission_tables,
)
from nzk_emissions.run.input_files import (
    RELEASE_ENV,
    RELEASE_URL,
    InputFileError,
    fetch,
    load_input_files,
)
from nzk_emissions.run.provenance import recording

# The packaged tables the surrogate weights are built from: a newer one means the weights are stale.
SPATIAL_RULE_TABLES = ("gcam_kaist_spatial_*.csv", "gcam_kaist_road_class_weights.csv")
# How to get APHIAM's GCAM reader, which a standalone run (``--scenarios``) needs.
STANDALONE_INSTALL = (
    'install the standalone extra: pip install "nzk-emissions[standalone] @ '
    'git+https://github.com/yh7649/nzk-emissions.git@<tag>", or in a checkout '
    "make install-standalone"
)


def weights_are_current(surrogates_dir: Path = SPATIAL_INTERIM_DIR) -> bool:
    """True when the surrogate weights exist and are newer than every spatial rule table."""
    from nzk_emissions.spatial.surrogates import WEIGHTS_FILENAME

    weights = surrogates_dir / WEIGHTS_FILENAME
    # A file's modification time stands in for its version: the weights are rebuilt when any
    # rule table was edited after them.
    if not weights.exists():
        return False
    rules = [path for pattern in SPATIAL_RULE_TABLES for path in REFERENCE_DIR.glob(pattern)]
    return all(rule.stat().st_mtime <= weights.stat().st_mtime for rule in rules)


def activity_from_scenarios(
    scenarios_dir: Path = SCENARIOS_DIR,
    output_dir: Path = SCENARIO_ACTIVITY_DIR,
    cache_dir: Path = SCENARIO_ACTIVITY_CACHE_DIR,
    *,
    years: Sequence[int] = ACTIVITY_YEARS,
    emissions: bool = False,
) -> Path:
    """Read GCAM scenarios with APHIAM's reader into an activity folder, and return the folder.

    One GCAM XML file (``.xml``, ``.zip``) or one BaseX database folder per scenario, labeled
    by its name, as in APHIAM's scenarios/ folder. BaseX folders need ``APHIAM_BASEX``.
    ``years`` defaults to the build's. The CAPSS-based non-CO2 input files also need 2005 and 2010.
    """
    # APHIAM's reader, not one of this package's own, so a scenario gives the same activity
    # whether APHIAM or this command reads it.
    try:
        from aphiam.gcam.scenarios import ScenarioError, build_activity
        from aphiam.gcam.xml_files import GcamXmlError
    except ImportError as error:
        raise ActivityError(
            f"--scenarios reads GCAM with APHIAM's reader, which is missing; {STANDALONE_INSTALL}"
        ) from error
    if not scenarios_dir.is_dir():
        raise ActivityError(f"{scenarios_dir} is not a folder of GCAM scenarios")
    # GCAM's own emissions are read only for ``--mass-source gcam``. An older reader lacks the
    # argument, so it is passed only when wanted.
    extra = {"emissions": True} if emissions else {}
    try:
        build_activity(
            output_dir,
            scenarios_dir=scenarios_dir,
            region=GCAM_REGION,
            years=list(years),
            cache_dir=cache_dir,
            **extra,
        )
    except TypeError as error:
        if emissions and "emissions" in str(error):
            raise ActivityError(
                "the installed APHIAM reader cannot read GCAM's emissions; reinstall the "
                "standalone extra at a commit that can (docs/bundle.md)"
            ) from error
        raise
    except (ScenarioError, GcamXmlError) as error:
        raise ActivityError(str(error)) from error
    return output_dir


@recording()
def build(
    activity_dir: Path | None = None,
    *,
    scenarios_dir: Path | None = None,
    output_dir: Path | None = None,
    ef_multipliers_path: Path | None = None,
    years: Sequence[int] | None = None,
    fetch_inputs: bool = True,
    mass_source: str = "package",
    power_factors: str | None = None,
) -> Path:
    """Turn every scenario into the emissions bundle, and return the manifest path.

    Give exactly one of ``activity_dir`` (an APHIAM activity folder) and ``scenarios_dir``
    (GCAM scenarios, read with APHIAM's reader into the workspace first). ``mass_source``
    ``gcam`` allocates GCAM's own emission masses instead of computing them. The activity folder
    must then hold GCAM's emissions tables (``spatial/gcam_mass.py``). ``power_factors``
    (``capss_only`` or ``kepco``) chooses power's factors. Without it the choice is
    ``POWER_FACTORS`` in ``config/constants.py`` (``factors/power_factors.py``).
    """
    # Imported here, not at the top, because the spatial step loads heavy map libraries.
    from nzk_emissions.spatial import bundle, surrogates
    from nzk_emissions.spatial import sources as spatial_sources

    if (activity_dir is None) == (scenarios_dir is None):
        raise ActivityError("give exactly one of an activity folder and a scenarios folder")
    # gcam: allocate GCAM-KAIST's own masses, the main runs' mode
    # (S5 (gcam-emissions-for-main-runs)). package, the default: mass = GCAM activity x this
    # package's Korean factors, S5's check.
    if mass_source not in {"package", "gcam"}:
        raise ActivityError(f"mass_source is package or gcam, not {mass_source!r}")
    # K10 (kepco-as-plugin): the factors calibrated to CAPSS 2021, or KEPCO's if asked for.
    # Chosen first, so asking for KEPCO's without the plug-in stops the build before anything
    # is fetched.
    power = load_power_factors(power_factors)
    if scenarios_dir is not None:
        activity_dir = activity_from_scenarios(scenarios_dir, emissions=mass_source == "gcam")
    gcam_emissions = read_emission_tables(activity_dir) if mass_source == "gcam" else None
    # Step 1: download the raw inputs that are missing (CAPSS, the OpenStreetMap extract, the
    # map layers), each checked against its recorded SHA-256.
    if fetch_inputs:
        location = os.environ.get(RELEASE_ENV) or RELEASE_URL
        for note in fetch(load_input_files(), location=location):
            print(note)
        for note in spatial_sources.fetch(spatial_sources.load_sources()):
            print(note)
    # Step 2: import the activity, the data every factor and mass is computed from.
    metadata = import_activity(activity_dir)
    for scenario in metadata["scenarios"]:
        print(f"{scenario['label']}: {scenario['rows']} activity rows")
    # Step 3: the surrogate weights (how a district's emissions spread over the grid) depend
    # only on the maps and rules, not on the scenario, so they are built once and reused.
    if not weights_are_current():
        print("building the spatial surrogate weights (about 5 GB of memory)")
        surrogates.build_surrogates()
    # Step 4: factors calibrated on each scenario's own 2021 activity (C2,
    # calibrate-each-scenario-on-its-own-2021), national masses per group and year, allocated to
    # the grid. Without --years, every model year of the activity from 2021 on, to whatever
    # year the activity ends.
    manifest = bundle.build_bundle(
        ef_multipliers_path=ef_multipliers_path,
        years=tuple(years) if years else None,
        output_dir=output_dir or bundle.DEFAULT_OUTPUT_DIR,
        activity_source=metadata,
        gcam_emissions=gcam_emissions,
        power_factors=power,
    )
    path = (output_dir or bundle.DEFAULT_OUTPUT_DIR) / "manifest.json"
    print(f"{len(manifest['jobs'])} jobs (scenario-years); manifest at {path}")
    return path


def main(argv: list[str] | None = None) -> None:
    """The console command ``nzk-emissions build`` (and ``make all``)."""
    parser = argparse.ArgumentParser(prog="nzk-emissions", description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("build", help="build the emissions bundle for every scenario")
    # The activity comes from exactly one place: APHIAM's folder, or scenarios read here.
    source = run.add_mutually_exclusive_group(required=True)
    source.add_argument("--activity", type=Path, help="APHIAM activity folder (manifest.json)")
    source.add_argument(
        "--scenarios",
        type=Path,
        nargs="?",
        const=SCENARIOS_DIR,
        help=f"folder of GCAM scenarios, read with APHIAM's reader (default {SCENARIOS_DIR})",
    )
    run.add_argument("--output-dir", type=Path, default=None)
    run.add_argument(
        "--ef-multipliers",
        type=Path,
        default=None,
        help="emission factor multipliers for the factors",
    )
    run.add_argument(
        "--years",
        type=int,
        nargs="+",
        default=None,
        help="model years to write (default: every year of the activity from 2021 on)",
    )
    run.add_argument("--no-fetch", action="store_true", help="do not download missing inputs")
    run.add_argument(
        "--mass-source",
        choices=("package", "gcam"),
        default="package",
        help="package: compute masses from activity and the Korean factors (default); gcam: "
        "allocate GCAM's own masses from the activity folder's emissions tables, with the ships "
        "held at 2021",
    )
    add_power_factors_option(run)
    args = parser.parse_args(argv)
    try:
        build(
            args.activity,
            scenarios_dir=args.scenarios,
            output_dir=args.output_dir,
            ef_multipliers_path=args.ef_multipliers,
            years=args.years,
            fetch_inputs=not args.no_fetch,
            mass_source=args.mass_source,
            power_factors=args.power_factors,
        )
    except (ActivityError, InputFileError, PowerFactorError) as error:
        raise SystemExit(f"error: {error}") from error


if __name__ == "__main__":
    main()
