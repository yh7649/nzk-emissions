"""Reads what the run check compares, the GCAM run and the tables the non-CO2 build wrote.

``read_run`` reads South Korea's non-CO2 emissions by technology from a GCAM run with APHIAM's
reader (the ``standalone`` extra), as the build does. The run can be a BaseX database folder, a
scenario XML file, or an emissions table APHIAM has written (``<label>.emissions.csv``).
``read_input_emissions`` and ``read_future`` read one variant's tables from the build's folder.

Reads: the GCAM run (a BaseX database folder, scenario XML or emissions CSV), through APHIAM's
reader, and ``results/gcam_nonco2/`` from ``make gcam-nonco2``
(``gcam_kaist_nonco2_input_emissions``, ``_kept`` and ``_checks`` tables, the metadata, the read-in
overrides and read-in coefficients).
Writes: nothing. It returns the tables to ``cli``, which hands them to ``compare``.
Decisions: none
"""

from __future__ import annotations

from collections import Counter
import json
from pathlib import Path

import pandas as pd

from nzk_emissions.config.constants import (
    CALIBRATION_YEARS,
    FUTURE_MODEL_YEARS,
    GCAM_REGION,
)
from nzk_emissions.gcam_nonco2.gcam_emission_objects import EMISSION_OBJECT_KEY
from nzk_emissions.gcam_nonco2.read_ins import READ_IN_OVERRIDE_COEFFICIENTS_FILENAME
from nzk_emissions.gcam_nonco2.settings import (
    DEFAULT_VARIANT,
    variant_file,
)
from nzk_emissions.run.activity import EMISSION_COLUMNS
from nzk_emissions.run.cli import STANDALONE_INSTALL

# OBJECT_KEY: the columns that name a GCAM technology in the run; KEY adds species and year (one
# entry).
OBJECT_KEY = ["sector", "subsector", "technology"]
KEY = [*OBJECT_KEY, "species", "year"]
# The periods read from the run: the calibration years the files write, and the later periods the
# read-in overrides and read-in coefficients cover.
RUN_YEARS = (*CALIBRATION_YEARS, *FUTURE_MODEL_YEARS)
INPUT_EMISSIONS_UNIT = (
    "Tg"  # the unit of the calibration-year emissions, and of GCAM's reported non-CO2 masses
)
# APHIAM's reader functions each kind of run needs (older APHIAM versions lack them).
READER_FUNCTIONS = {
    "database": ("list_basex_scenarios", "query_emissions_basex"),
    "xml": ("read_emissions_xml",),
}


class CheckError(ValueError):
    """Raised when the run or the written entries cannot be read for the check."""


def _reader(kind: str):
    """APHIAM's GCAM reader, with the functions this kind of run needs."""
    try:
        from aphiam.gcam import activity as reader
    except ImportError as error:
        raise CheckError(
            f"reading a GCAM run needs APHIAM's reader; {STANDALONE_INSTALL}"
        ) from error
    lacking = [name for name in READER_FUNCTIONS[kind] if not hasattr(reader, name)]
    if lacking:
        raise CheckError(
            f"the installed APHIAM reader ({reader.__name__}) lacks {lacking}: it predates "
            "APHIAM's emissions reader. Install an APHIAM version that has it, or pass an "
            f"emissions table APHIAM wrote (<label>.emissions.csv); {STANDALONE_INSTALL}"
        )
    return reader


def calibration_year_rows(table: pd.DataFrame) -> pd.DataFrame:
    """The rows the input-emissions entries speak to: Tg, in the calibration years."""
    return table.loc[
        table["year"].isin(CALIBRATION_YEARS) & (table["unit"].astype(str) == INPUT_EMISSIONS_UNIT)
    ]


def _require_calibration_years(table: pd.DataFrame, path: Path) -> None:
    """Fail loudly when the run has nothing to compare, or lacks a calibration year."""
    base = calibration_year_rows(table)
    if base.empty:
        units = sorted(set(table["unit"].astype(str)))
        years = sorted(set(table["year"].astype(int)))
        raise CheckError(
            f"{path} has no non-CO2 emissions in {INPUT_EMISSIONS_UNIT} for South Korea in "
            f"{list(CALIBRATION_YEARS)} (units {units}, years {years}): nothing to compare"
        )
    for name, rows in base.groupby("scenario"):
        absent = sorted(set(CALIBRATION_YEARS) - set(rows["year"].astype(int)))
        if absent:
            raise CheckError(
                f"{path}: scenario {name!r} has no {INPUT_EMISSIONS_UNIT} values for {absent}"
            )


def read_run(path: Path, *, scenario: str | None = None, date: str | None = None) -> pd.DataFrame:
    """South Korea's non-CO2 emissions by technology from a GCAM run, 2005-2100, every unit.

    The calibration-year emissions are in Tg; the other units (CO2 in MTC, F-gases in Gg) only say
    which technologies run after 2021. Raises :class:`CheckError` when the run is empty, lacks a
    calibration year, has no scenario ``scenario`` (a CSV is filtered by it too) or holds two runs
    of one scenario name.
    """
    years = list(RUN_YEARS)
    if not path.exists():
        raise CheckError(f"{path} does not exist")
    if path.is_file() and path.suffix == ".csv":
        if date is not None:
            raise CheckError("--date picks a run in a BaseX database; an emissions table has none")
        table = pd.read_csv(path, keep_default_na=False, na_values=[""])
        absent = [c for c in EMISSION_COLUMNS if c not in table.columns]
        if absent:
            raise CheckError(f"{path} lacks columns {absent}")
        table["scenario"] = table["scenario"].astype(str)
        if scenario is not None:
            found = sorted(set(table["scenario"]))
            table = table.loc[table["scenario"] == scenario]
            if table.empty:
                raise CheckError(f"{path} has no scenario {scenario!r}; it has {found}")
    elif path.is_dir():
        reader = _reader("database")
        runs = [tuple(r) for r in reader.list_basex_scenarios(path)]
        if not runs:
            raise CheckError(f"{path} holds no GCAM scenario")
        chosen = [
            (name, run_date)
            for name, run_date in runs
            if (scenario is None or name == scenario) and (date is None or run_date == date)
        ]
        if not chosen:
            wanted = f"scenario {scenario!r}" if scenario is not None else "a scenario"
            raise CheckError(
                f"{path} has no {wanted}{f' dated {date!r}' if date else ''}; it has {runs}"
            )
        repeated = {
            name: [d for n, d in chosen if n == name]
            for name, count in Counter(name for name, _ in chosen).items()
            if count > 1
        }
        if repeated:
            raise CheckError(
                f"{path} holds more than one run of a scenario name: {repeated}. The check "
                "never adds runs together; pick one with --scenario and --date"
            )
        table = pd.concat(
            [
                reader.query_emissions_basex(
                    path,
                    label=name,
                    scenario_name=name,
                    scenario_date=run_date,
                    region=GCAM_REGION,
                    years=years,
                )
                for name, run_date in chosen
            ],
            ignore_index=True,
        )
    elif path.is_file():
        if date is not None:
            raise CheckError("--date picks a run in a BaseX database; a scenario XML has one")
        reader = _reader("xml")
        table = reader.read_emissions_xml(
            path, label=scenario or path.stem, region=GCAM_REGION, years=years
        )
    else:
        raise CheckError(f"{path} is neither a BaseX database folder nor a file")
    table = table.loc[table["year"].isin(years)].copy()
    _require_calibration_years(table, path)
    return table


def read_input_emissions(
    nonco2_dir: Path, variant: str = DEFAULT_VARIANT
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, dict]:
    """A variant's written entries, kept GCAM values, build checks and metadata."""
    input_emissions_name, kept_name, checks_name, metadata_name = (
        variant_file(name, variant)
        for name in (
            "gcam_kaist_nonco2_input_emissions.csv",
            "gcam_kaist_nonco2_kept.csv",
            "gcam_kaist_nonco2_checks.csv",
            "gcam_kaist_nonco2.metadata.json",
        )
    )
    missing = [
        n for n in (input_emissions_name, kept_name, checks_name) if not (nonco2_dir / n).exists()
    ]
    if missing:
        target = "make gcam-nonco2" + (
            "" if variant == DEFAULT_VARIANT else f" POWER_FACTORS={variant}"
        )
        raise CheckError(f"{nonco2_dir} lacks {missing}: run {target} first")
    input_emissions = pd.read_csv(
        nonco2_dir / input_emissions_name, keep_default_na=False, na_values=[""]
    )
    kept = pd.read_csv(nonco2_dir / kept_name, keep_default_na=False, na_values=[""])
    checks = pd.read_csv(nonco2_dir / checks_name)
    metadata_path = nonco2_dir / metadata_name
    metadata = json.loads(metadata_path.read_text()) if metadata_path.exists() else {}
    built = (metadata.get("variant") or {}).get("name")
    if built is not None and built != variant:
        raise CheckError(f"{metadata_path} is a {built} build, not {variant}")
    return _run_names(input_emissions), _run_names(kept), checks, metadata


def read_future(
    nonco2_dir: Path, variant: str = DEFAULT_VARIANT
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The read-in overrides and read-in coefficients the files write after 2021 (empty if absent).

    Read-in overrides: N22 (read-in-overrides-for-future-coefficients), the 2021 coefficient written over
    GCAM-KAIST's own read-in future coefficients. Read-in: technologies that first run after 2021.
    """
    frames = []
    for name in (READ_IN_OVERRIDE_COEFFICIENTS_FILENAME, "gcam_kaist_nonco2_coefficients.csv"):
        path = nonco2_dir / variant_file(name, variant)
        frame = (
            pd.read_csv(path, keep_default_na=False, na_values=[""])
            if path.exists()
            else pd.DataFrame(columns=[*EMISSION_OBJECT_KEY, "species", "value", "extension"])
        )
        frames.append(_run_names(frame))
    return frames[0], frames[1]


def _run_names(frame: pd.DataFrame) -> pd.DataFrame:
    """The build's ``object_*`` columns under the run's names (``sector`` and so on)."""
    return frame.rename(
        columns={
            "object_sector": "sector",
            "object_subsector": "subsector",
            "object_technology": "technology",
        }
    )


def keyed(frame: pd.DataFrame, columns: list[str]) -> pd.DataFrame:
    """``frame[columns]`` with names as text and years as integers, so merges line up."""
    out = frame[columns].copy()
    for column in columns:
        out[column] = out[column].astype(int) if column == "year" else out[column].astype(str)
    return out
