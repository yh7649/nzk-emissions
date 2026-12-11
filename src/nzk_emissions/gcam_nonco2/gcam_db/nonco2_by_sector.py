"""Extracts GCAM-KAIST's own Korean non-CO2 emissions, per technology, from its BaseX databases.

GCAM-KAIST's own emissions are used by the non-CO2 input file build (``gcam_nonco2/cli.py``),
which decides for each of them whether to overwrite, zero or keep it, and as a comparison in the
factor build (``factors/cli.py``). This module runs ``queries/nonco2_emissions_by_sector.xq``
once per scenario database
(``make gcam-emissions SCENARIO_DBS="nz ref" DB_PATH=<folder>``), then adds a CAPSS pollutant
name and a mass in kg to each row and sums them by sector.

Reads: GCAM-KAIST's scenario databases by name (``--scenario-dbs``, where the calibration
scenario must be the one labeled ``ref``), from the folder ``--db-path`` that holds them or else
registered in BaseX, and ``queries/nonco2_emissions_by_sector.xq``.
Writes: ``data/interim/gcam_emissions_by_sector/``. ``gcam_kaist_nonco2_emissions_detail.csv``
is per technology and read by ``gcam_nonco2/cli.py`` and ``factors/cli.py``. With ``--years``
the years are appended to its name, for example ``_2015-2021``, and neither reads it.
``gcam_kaist_nonco2_emissions_by_sector.csv``, ``gcam_kaist_non_mass_comparable_species.csv``
and ``gcam_kaist_nonco2_by_sector.metadata.json`` are for people.
Decisions: none
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from io import StringIO
import json
from pathlib import Path

import pandas as pd

from nzk_emissions.config.constants import GCAM_REGION
from nzk_emissions.config.paths import INTERIM_DIR
from nzk_emissions.gcam_nonco2.gcam_db.basex import BaseXQueryError, run_query

# GCAM-KAIST species -> CAPSS pollutant. The _AGR (agriculture) and _AWB (crop residue
# burning) forms are the same pollutant. GCAM numbers SO2 by world region group, and Korea's is SO2_2.
POLLUTANT_ALIASES = {
    "SO2_2": "SOx",
    "SO2_2_AWB": "SOx",
    "NOx": "NOx",
    "NOx_AGR": "NOx",
    "NOx_AWB": "NOx",
    "NH3": "NH3",
    "NH3_AGR": "NH3",
    "NH3_AWB": "NH3",
    "NMVOC": "VOCs",
    "NMVOC_AGR": "VOCs",
    "NMVOC_AWB": "VOCs",
    "BC": "BC",
    "BC_AWB": "BC",
    "OC": "OC",
    "OC_AWB": "OC",
    "CO": "CO",
    "CO_AWB": "CO",
}


def _emissions_to_kg(value: float, unit: str) -> float | None:
    """A mass in GCAM's unit as kg, or None for a unit that is not a species mass (MTC)."""
    multiplier = {
        "Tg": 1_000_000_000.0,
        "Mt": 1_000_000_000.0,
        "Gg": 1_000_000.0,
        "kt": 1_000_000.0,
        "kg": 1.0,
    }.get(unit)
    return value * multiplier if multiplier is not None else None


QUERY_PATH = Path(__file__).resolve().parent / "queries" / "nonco2_emissions_by_sector.xq"
# GCAM-KAIST's two scenario databases (net zero and reference), as BaseX names them.
DEFAULT_SCENARIOS = ("nz", "ref")
DETAIL_COLUMNS = [
    "scenario",
    "region",
    "sector_type",
    "sector",
    "subsector_type",
    "subsector",
    "technology_type",
    "technology",
    "gcam_pollutant",
    "year",
    "gcam_emissions",
    "gcam_emissions_unit",
]


def _run_basex_query(
    scenario_db: str,
    *,
    region: str,
    years: tuple[int, ...] = (),
    query_path: Path = QUERY_PATH,
    db_path: Path | None = None,
) -> pd.DataFrame:
    """One scenario database's emissions in ``region``, per technology, species and year."""
    output = run_query(
        query_path,
        bindings={
            "scenario-label": scenario_db,
            "region-name": region,
            "years": ",".join(str(year) for year in years),
        },
        db_path=db_path,
    )
    return pd.read_csv(StringIO(output), dtype={"year": int}, keep_default_na=False)


def build_nonco2_by_sector_tables(
    *,
    scenario_dbs: tuple[str, ...] = DEFAULT_SCENARIOS,
    region: str = GCAM_REGION,
    years: tuple[int, ...] = (),
    output_dir: Path = INTERIM_DIR / "gcam_emissions_by_sector",
    db_path: Path | None = None,
) -> dict[str, object]:
    """Query every scenario database and write the detail and by-sector tables.

    The databases are read from ``db_path`` (the folder that holds them), or else from BaseX's
    own database folder. Emissions stay in GCAM's units (mostly Tg) in ``gcam_emissions``.
    ``emissions_kg`` is the same mass in kg, blank for a unit that is not a species mass.
    """
    frames = [
        _run_basex_query(db, region=region, years=years, db_path=db_path) for db in scenario_dbs
    ]
    detail = pd.concat(frames, ignore_index=True)[DETAIL_COLUMNS]

    detail["pollutant"] = detail["gcam_pollutant"].map(lambda p: POLLUTANT_ALIASES.get(p, p))
    detail["emissions_kg"] = [
        _emissions_to_kg(value, unit)
        for value, unit in zip(detail["gcam_emissions"], detail["gcam_emissions_unit"])
    ]
    detail["mass_comparable"] = detail["emissions_kg"].notna()
    detail = detail.sort_values(
        [
            "scenario",
            "year",
            "sector_type",
            "sector",
            "subsector",
            "technology",
            "gcam_pollutant",
        ],
        kind="stable",
    ).reset_index(drop=True)

    by_sector = (
        detail.loc[detail["mass_comparable"]]
        .groupby(
            ["scenario", "sector_type", "sector", "pollutant", "gcam_pollutant", "year"],
            as_index=False,
        )
        .agg(emissions_kg=("emissions_kg", "sum"), source_row_count=("emissions_kg", "size"))
        .sort_values(["scenario", "sector", "pollutant", "year"])
        .reset_index(drop=True)
    )
    by_sector["emissions_kt"] = by_sector["emissions_kg"] / 1_000_000.0

    # CO2_FUG (fugitive CO2 tracked under a Non-CO2 element) is reported in MTC, a carbon-mass
    # quantity that is not comparable to the species-mass units the kg/kt sums above use.
    non_mass = (
        detail.loc[~detail["mass_comparable"]]
        .groupby(
            [
                "scenario",
                "sector_type",
                "sector",
                "gcam_pollutant",
                "gcam_emissions_unit",
                "year",
            ],
            as_index=False,
            dropna=False,
        )
        .agg(gcam_emissions=("gcam_emissions", "sum"))
        .sort_values(["scenario", "sector", "gcam_pollutant", "year"])
        .reset_index(drop=True)
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    suffix = "_" + "-".join(str(year) for year in sorted(years)) if years else ""
    paths = {
        "detail": output_dir / f"gcam_kaist_nonco2_emissions_detail{suffix}.csv",
        "by_sector": output_dir / f"gcam_kaist_nonco2_emissions_by_sector{suffix}.csv",
        "non_mass_comparable": output_dir / f"gcam_kaist_non_mass_comparable_species{suffix}.csv",
        "metadata": output_dir / f"gcam_kaist_nonco2_by_sector{suffix}.metadata.json",
    }
    detail.to_csv(paths["detail"], index=False)
    by_sector.to_csv(paths["by_sector"], index=False)
    non_mass.to_csv(paths["non_mass_comparable"], index=False)

    metadata: dict[str, object] = {
        "dataset": "GCAM-KAIST's own non-CO2 emissions by sector (all sectors)",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "scenario_databases": list(scenario_dbs),
        "region": region,
        "years": sorted(years) if years else "all",
        "detail_rows": int(len(detail)),
        "by_sector_rows": int(len(by_sector)),
        "non_mass_comparable_rows": int(len(non_mass)),
        "distinct_sectors": sorted(detail["sector"].unique()),
        "distinct_pollutants": sorted(detail["pollutant"].unique()),
        "limitations": [
            "GCAM-KAIST's own emissions, not this package's activity-times-factor emissions.",
            "sector_type='resource' rows are fugitive emissions from resource extraction "
            "(e.g. coal-mining CH4), not supplysector output.",
            "CO2_FUG rows use MTC (carbon mass) and are excluded from the by-sector kg/kt sums; "
            "see the non_mass_comparable table.",
        ],
        "outputs": {key: path.name for key, path in paths.items() if key != "metadata"},
    }
    paths["metadata"].write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return metadata


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scenario-dbs", nargs="+", default=list(DEFAULT_SCENARIOS))
    parser.add_argument("--region", default=GCAM_REGION)
    parser.add_argument("--years", nargs="+", type=int, default=[])
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="the folder holding the scenario databases (default: those registered in BaseX)",
    )
    parser.add_argument(
        "--output-dir", type=Path, default=INTERIM_DIR / "gcam_emissions_by_sector"
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    try:
        result = build_nonco2_by_sector_tables(
            scenario_dbs=tuple(args.scenario_dbs),
            region=args.region,
            years=tuple(args.years),
            output_dir=args.output_dir,
            db_path=args.db_path,
        )
    except BaseXQueryError as error:
        raise SystemExit(f"error: {error}") from None
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
