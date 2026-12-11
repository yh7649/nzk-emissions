"""Import the GCAM activity that APHIAM extracts for each scenario into this workspace.

APHIAM reads the GCAM scenarios and writes one activity table per scenario, plus a
``manifest.json`` with schema ``aphiam/gcam-activity/1`` that gives the GCAM region, the years,
the commit that wrote it, and the SHA-256 of each scenario's source files. ``import_activity``
checks that folder and joins its tables into this workspace's activity table, which the
factor build and the bundle read with ``load_activity_table``.

Each row is one technology's input or output flow in one year: scenario, sector_type,
sector, subsector, technology, flow (``input``/``output``), flow_name, unit, year, value.
The flow is the activity data that drives a technology's emissions. The emission factors and
the spatial allocation are kept in their own tables elsewhere. The region's population is one
pseudo-technology (sector ``population``, unit thousands).

Reads: an APHIAM activity folder (``manifest.json`` and one ``<label>`` table per scenario,
made by APHIAM, or by ``cli.py: activity_from_scenarios`` in a standalone run). For
``read_emission_tables``, also the folder's optional GCAM emissions tables.
Writes: ``data/interim/gcam_activity_by_technology/gcam_kaist_activity_by_technology.csv`` and
its ``.metadata.json`` (read by ``factors/`` and ``spatial/bundle.py``).
Decisions: none
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import pandas as pd

from nzk_emissions.config.constants import GCAM_REGION
from nzk_emissions.config.paths import INTERIM_DIR, WORKSPACE_ROOT

# The activity folder layout this package reads. It is APHIAM's schema, changed only with APHIAM.
ACTIVITY_SCHEMA = "aphiam/gcam-activity/1"
ACTIVITY_COLUMNS = [
    "scenario",
    "sector_type",
    "sector",
    "subsector",
    "technology",
    "flow",
    "flow_name",
    "unit",
    "year",
    "value",
]
# Where the imported, combined activity table goes in the workspace.
DEFAULT_OUTPUT_DIR = INTERIM_DIR / "gcam_activity_by_technology"
ACTIVITY_FILENAME = "gcam_kaist_activity_by_technology.csv"
METADATA_FILENAME = "gcam_kaist_activity_by_technology.metadata.json"


class ActivityError(ValueError):
    """Raised when an activity folder is not one this package can read."""


def _portable(path: Path) -> str:
    """The path relative to the workspace when it is inside it, so metadata is not machine-specific."""
    try:
        return str(path.resolve().relative_to(WORKSPACE_ROOT))
    except ValueError:
        return str(path.resolve())


def _read(path: Path) -> pd.DataFrame:
    """One activity table, with its columns checked and typed."""
    # Only an empty cell is missing: a technology named "NA" must stay a name, not a gap.
    activity = pd.read_csv(path, keep_default_na=False, na_values=[""])
    missing = [column for column in ACTIVITY_COLUMNS if column not in activity.columns]
    if missing:
        raise ActivityError(f"{path} lacks columns: {', '.join(missing)}")
    # Names are text even when blank, so later joins on them match exactly.
    for column in ("sector", "subsector", "technology", "flow_name", "unit"):
        activity[column] = activity[column].fillna("").astype(str)
    activity["year"] = activity["year"].astype(int)
    return activity


def read_activity_folder(activity_dir: Path) -> tuple[pd.DataFrame, dict[str, object]]:
    """Check an APHIAM activity folder and return its combined table and manifest."""
    manifest_path = activity_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ActivityError(
            f"{activity_dir} has no manifest.json. Point at an activity folder written by "
            "APHIAM (`make activity` there writes results/runs/aphiam/<region>/activity/)."
        )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("schema") != ACTIVITY_SCHEMA:
        raise ActivityError(
            f"{manifest_path} has schema {manifest.get('schema')!r}, not {ACTIVITY_SCHEMA!r}"
        )
    # This package holds Korean factors and maps only, so another region's activity is refused.
    if manifest.get("gcam_region") != GCAM_REGION:
        raise ActivityError(
            f"{manifest_path} holds GCAM region {manifest.get('gcam_region')!r}; this package "
            f"builds emissions for {GCAM_REGION!r} only"
        )
    scenarios = manifest.get("scenarios") or []
    if not scenarios:
        raise ActivityError(f"{manifest_path} lists no scenarios")
    # A scenario's label (the file name APHIAM gave it, e.g. ``ref``) names its outputs, so it
    # must be unique.
    labels = [str(s["label"]) for s in scenarios]
    if len(set(labels)) != len(labels):
        raise ActivityError(f"{manifest_path} repeats a scenario label: {labels}")
    frames = []
    for scenario in scenarios:
        table = _read(activity_dir / scenario["table"])
        # Each table must hold its own scenario only, so no scenario is counted twice.
        if set(table["scenario"].astype(str)) != {str(scenario["label"])}:
            raise ActivityError(
                f"{scenario['table']} holds scenarios {sorted(set(table['scenario']))}, "
                f"not only {scenario['label']!r}"
            )
        frames.append(table)
    return pd.concat(frames, ignore_index=True)[ACTIVITY_COLUMNS], manifest


# The columns of GCAM's own emissions tables (optional in an activity folder). The value column is
# in GCAM's unit, given per row in ``unit``.
EMISSION_COLUMNS = [
    "scenario",
    "sector_type",
    "sector",
    "subsector",
    "technology",
    "species",
    "unit",
    "year",
    "value",
]


def read_emission_tables(activity_dir: Path) -> pd.DataFrame:
    """GCAM's own non-CO2 emissions per technology, from an activity folder that has them.

    APHIAM writes them (``<label>.emissions.csv``, manifest key ``emissions_table``) only for a
    run that takes its masses from GCAM (``aphiam run activity --emissions-mass gcam``). They are an
    optional part of ``aphiam/gcam-activity/1``.
    """
    _, manifest = read_activity_folder(activity_dir)
    missing = [str(s["label"]) for s in manifest["scenarios"] if not s.get("emissions_table")]
    if missing:
        raise ActivityError(
            f"{activity_dir} has no GCAM emissions for {missing}: build the activity folder "
            "with them (APHIAM: `aphiam run activity --emissions-mass gcam`)"
        )
    frames = []
    for scenario in manifest["scenarios"]:
        table = pd.read_csv(
            activity_dir / scenario["emissions_table"], keep_default_na=False, na_values=[""]
        )
        absent = [c for c in EMISSION_COLUMNS if c not in table.columns]
        if absent:
            raise ActivityError(f"{scenario['emissions_table']} lacks columns {absent}")
        if set(table["scenario"].astype(str)) - {str(scenario["label"])}:
            raise ActivityError(f"{scenario['emissions_table']} holds other scenarios")
        frames.append(table[EMISSION_COLUMNS])
    emissions = pd.concat(frames, ignore_index=True)
    # Every column but year and value is a name.
    for column in EMISSION_COLUMNS[:-2]:
        emissions[column] = emissions[column].fillna("").astype(str)
    emissions["year"] = emissions["year"].astype(int)
    emissions["value"] = emissions["value"].astype(float)
    return emissions


def import_activity(
    activity_dir: Path, output_dir: Path = DEFAULT_OUTPUT_DIR
) -> dict[str, object]:
    """Check an APHIAM activity folder and write this workspace's combined table."""
    activity, manifest = read_activity_folder(activity_dir)
    scenarios = manifest["scenarios"]
    output_dir.mkdir(parents=True, exist_ok=True)
    activity.to_csv(output_dir / ACTIVITY_FILENAME, index=False)
    # The record of where the activity came from: the bundle manifest copies it, so a bundle can
    # be traced back to the GCAM files (by SHA-256) and the APHIAM commit that read them.
    metadata: dict[str, object] = {
        "dataset": "GCAM-KAIST technology input/output flows",
        "imported_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": _portable(activity_dir),
        "schema": ACTIVITY_SCHEMA,
        "producer": manifest.get("producer"),
        "gcam_region": manifest["gcam_region"],
        "years": manifest.get("years"),
        "scenarios": [
            {
                key: scenario.get(key)
                for key in ("label", "kind", "source", "source_sha256", "rows", "years_missing")
            }
            for scenario in scenarios
        ],
        "rows": int(len(activity)),
        "output": ACTIVITY_FILENAME,
    }
    (output_dir / METADATA_FILENAME).write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return metadata


def load_activity_table(path: Path = DEFAULT_OUTPUT_DIR / ACTIVITY_FILENAME) -> pd.DataFrame:
    """Read the imported activity table, failing with the command that makes it."""
    if not path.exists():
        raise FileNotFoundError(
            f"{path} is missing; import an APHIAM activity folder with "
            "`make activity ACTIVITY=<folder>` (docs/bundle.md)."
        )
    try:
        return _read(path)
    except ActivityError as error:
        raise ValueError(str(error)) from error


def main(argv: list[str] | None = None) -> None:
    """``make activity``: import an activity folder without building the bundle."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--activity", type=Path, required=True, help="APHIAM activity folder")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    args = parser.parse_args(argv)
    try:
        metadata = import_activity(args.activity, args.output_dir)
    except ActivityError as error:
        raise SystemExit(f"error: {error}") from error
    for scenario in metadata["scenarios"]:
        print(f"{scenario['label']}: {scenario['rows']} rows from {scenario['source']}")
    print(f"wrote {args.output_dir / ACTIVITY_FILENAME}")


if __name__ == "__main__":
    main()
