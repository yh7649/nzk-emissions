"""Compares the run with the written entries: each entry, national totals, and periods after 2021.

In the calibration years (2005, 2010, 2015, 2021) it compares:

- Every written entry with what GCAM reports, a written zero included. A zero the run still reports
  a value for did not take.
- Every GCAM value the build kept.
- Positive values of any species of a CAPSS pollutant that neither a written entry nor a kept
  value covers, on a technology the files name (``not_in_file``) or on any other technology
  (``unexpected``).
- National totals by species and year, and by pollutant against CAPSS and the build's "after"
  total.

After 2021 the run is not compared with the written coefficients, because its emissions table
has no drivers. The check only asks that each read-in override of N22
(read-in-overrides-for-future-coefficients) and each read-in coefficient shows up in a period its
technology runs. Given the same scenario run without the files, it also asks that no written 2021
technology and species has the same emissions after 2021 as that run.

Reads: the run and the build's tables, from ``read`` (passed in by ``cli``).
Writes: nothing. It returns one comparison table per check to ``cli``, which writes them.
Decisions: none
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import (
    CALIBRATION_YEARS,
    FUTURE_MODEL_YEARS,
    KG_PER_TG,
)
from nzk_emissions.gcam_nonco2.gcam_emission_objects import parse_species
from nzk_emissions.gcam_nonco2.run_check.read import (
    INPUT_EMISSIONS_UNIT,
    KEY,
    OBJECT_KEY,
    calibration_year_rows,
    keyed,
)
from nzk_emissions.gcam_nonco2.settings import CORE_SPECIES

# GCAM writes its output to about six significant figures.
RELATIVE_TOLERANCE = 1e-4
# GCAM reports nothing for a technology's emissions below this (found in the test run in core
# GCAM 9, see docs/gcam_nonco2.md, "For GCAM-KAIST").
REPORT_FLOOR_TG = 1e-10
# A written 2021 entry that moves the run's 2021 value by more than this must move later periods.
CHANGED_TOLERANCE = 1e-3


def _reported(run: pd.DataFrame) -> pd.DataFrame:
    """What the run reports per technology, species and calibration year, in Tg."""
    base = calibration_year_rows(run)
    if base.empty:
        return pd.DataFrame({c: pd.Series(dtype=int if c == "year" else str) for c in KEY}).assign(
            gcam_tg=pd.Series(dtype=float)
        )
    reported = base.groupby(KEY, as_index=False)["value"].sum()
    return keyed(reported, KEY).assign(gcam_tg=reported["value"].astype(float).to_numpy())


def _extension(species: pd.Series) -> pd.Series:
    """True for species of the PM extension file (N15, pm-species-in-separate-file)."""
    return ~species.isin(CORE_SPECIES)


def compare_input_emissions(
    input_emissions: pd.DataFrame, run: pd.DataFrame, *, tolerance: float = RELATIVE_TOLERANCE
) -> pd.DataFrame:
    """Each written entry against the run's value for its technology, species and year.

    ``status``: ``matches`` (within ``tolerance``), ``differs``, ``missing`` (a positive entry the
    run does not report: its technology was likely skipped), ``below_report_floor`` (an entry GCAM
    does not report because it is under 1e-10 Tg), ``zero_written`` (a zero the run reports nothing
    for, as it should) or ``zero_not_taken`` (a zero the run still reports a value for: a later
    file set it, or GCAM never read the zero).
    """
    expected = keyed(input_emissions, KEY).assign(
        value=input_emissions["value"].astype(float).to_numpy(),
        extension=input_emissions["extension"].astype(bool).to_numpy(),
    )
    out = expected.merge(_reported(run), on=KEY, how="left")
    written = out["value"].astype(float)
    gcam = out["gcam_tg"].astype(float)
    rel = (gcam - written).abs() / written.where(written > 0)
    out["relative_difference"] = rel
    out["status"] = np.select(
        [
            (written <= 0) & (gcam > REPORT_FLOOR_TG),
            written <= 0,
            gcam.isna() & (written < REPORT_FLOOR_TG),
            gcam.isna(),
            rel <= tolerance,
        ],
        ["zero_not_taken", "zero_written", "below_report_floor", "missing", "matches"],
        default="differs",
    )
    return out.rename(columns={"value": "written_tg"})


def compare_kept(
    kept: pd.DataFrame, run: pd.DataFrame, *, tolerance: float = RELATIVE_TOLERANCE
) -> pd.DataFrame:
    """Each GCAM value the build kept against what the run reports.

    The build read these from GCAM-KAIST's own databases. The national totals hold only if the
    run still has them. ``status``: ``matches``, ``differs``, ``missing`` or
    ``below_report_floor``, as for the written entries.
    """
    columns = [*KEY, "kept_tg", "gcam_tg", "relative_difference", "status", "extension"]
    if kept.empty:
        return pd.DataFrame(columns=columns)
    expected = keyed(kept, KEY).assign(kept_tg=kept["gcam_tg"].astype(float).to_numpy())
    if "reason" in kept.columns:
        expected["reason"] = kept["reason"].astype(str).to_numpy()
        columns.append("reason")
    out = expected.merge(_reported(run), on=KEY, how="left")
    value = out["kept_tg"]
    gcam = out["gcam_tg"].astype(float)
    rel = (gcam - value).abs() / value.where(value > 0)
    out["relative_difference"] = rel
    out["status"] = np.select(
        [
            (value <= 0) & ~(gcam > REPORT_FLOOR_TG),
            gcam.isna() & (value < REPORT_FLOOR_TG),
            gcam.isna(),
            rel <= tolerance,
        ],
        ["matches", "below_report_floor", "missing", "matches"],
        default="differs",
    )
    out["extension"] = _extension(out["species"])
    return out[columns]


def _decided_species(
    species: pd.Series, input_emissions: pd.DataFrame, kept: pd.DataFrame
) -> pd.Series:
    """True for a species the build decides: a CAPSS pollutant's, or one it writes or keeps.

    OC has no CAPSS pollutant, but N17 (bc-and-oc-within-pm25) writes it where it caps it and
    the build keeps GCAM's OC everywhere else, so the run's OC is checked like any other species
    the files touch.
    """
    handled = set()
    for frame in (input_emissions, kept):
        if not frame.empty and "species" in frame:
            handled |= set(frame["species"].astype(str))
    capss = species.map(lambda s: parse_species(s) is not None).astype(bool)
    return capss | species.isin(handled)


def _uncovered(
    input_emissions: pd.DataFrame, kept: pd.DataFrame, run: pd.DataFrame
) -> pd.DataFrame:
    """Positive run values of a CAPSS pollutant's species that no entry or kept value covers.

    The build decides every GCAM-KAIST value of these species: it writes over it, zeroes it or
    keeps it. A value outside both lists is a GCAM value it never saw (a technology renamed since
    the databases it read), or a factor GCAM carried over from an earlier calibration year (N7,
    later-undecided-year-zeroed).
    """
    reported = _reported(run)
    family = _decided_species(reported["species"], input_emissions, kept)
    reported = reported.loc[family & (reported["gcam_tg"] > 0)]
    frames = [keyed(f, KEY) for f in (input_emissions, kept) if not f.empty]
    covered = (
        pd.concat(frames, ignore_index=True).drop_duplicates()
        if frames
        else keyed(pd.DataFrame(columns=KEY), KEY)
    )
    out = reported.merge(covered, on=KEY, how="left", indicator=True)
    out = out.loc[out["_merge"] == "left_only"].drop(columns="_merge")
    written_objects = (
        set(map(tuple, keyed(input_emissions, OBJECT_KEY).to_numpy()))
        if not input_emissions.empty
        else set()
    )
    kept_objects = set(map(tuple, keyed(kept, OBJECT_KEY).to_numpy())) if not kept.empty else set()
    emission_objects = [tuple(h) for h in out[OBJECT_KEY].to_numpy()]
    out["emission_object_in"] = [
        "written" if h in written_objects else "kept" if h in kept_objects else "neither"
        for h in emission_objects
    ]
    return out[[*KEY, "gcam_tg", "emission_object_in"]].reset_index(drop=True)


def not_in_file(
    input_emissions: pd.DataFrame, kept: pd.DataFrame, run: pd.DataFrame
) -> pd.DataFrame:
    """Positive run values on a technology the files name that no entry or kept value covers.

    The entries replace GCAM's values technology by technology, so a positive value here is a GCAM
    value the file should have replaced or zeroed, most often because the run names the technology
    differently, or a factor carried over from an earlier calibration year.
    """
    found = _uncovered(input_emissions, kept, run)
    return found.loc[found["emission_object_in"] != "neither"].reset_index(drop=True)


def unexpected(
    input_emissions: pd.DataFrame, kept: pd.DataFrame, run: pd.DataFrame
) -> pd.DataFrame:
    """Positive run values of a CAPSS pollutant's species on a technology neither list names."""
    found = _uncovered(input_emissions, kept, run)
    return found.loc[found["emission_object_in"] == "neither"].reset_index(drop=True)


def totals(
    input_emissions: pd.DataFrame,
    kept: pd.DataFrame,
    run: pd.DataFrame,
    *,
    tolerance: float = RELATIVE_TOLERANCE,
) -> pd.DataFrame:
    """Korea's total per species and year: the run against the written entries plus kept values.

    Every species of a CAPSS pollutant counts, ``_AGR`` and ``_AWB`` included, whether the
    files write it, the build keeps it or only the run has it. ``off`` is true when the run's
    total is further from the expected one than ``tolerance``, allowing for entries under GCAM's
    reporting floor. The CAPSS ratio is by pollutant (:func:`pollutant_totals`).
    """
    reported = _reported(run)
    reported = reported.loc[_decided_species(reported["species"], input_emissions, kept)]
    index = ["species", "year"]
    written = keyed(input_emissions, index).assign(
        value=input_emissions["value"].astype(float).to_numpy()
    )
    kept_rows = (
        keyed(kept, index).assign(value=kept["gcam_tg"].astype(float).to_numpy())
        if not kept.empty
        else written.iloc[0:0]
    )

    def by(frame: pd.DataFrame, column: str) -> pd.Series:
        if frame.empty:
            empty = pd.MultiIndex.from_tuples([], names=index)
            return pd.Series(dtype=float, index=empty)
        return frame.groupby(index)[column].sum()

    below = pd.concat(
        [f.loc[f["value"] < REPORT_FLOOR_TG] for f in (written, kept_rows) if not f.empty]
        or [written.iloc[0:0]],
        ignore_index=True,
    )
    out = pd.DataFrame(
        {
            "gcam_tg": by(reported, "gcam_tg"),
            "written_tg": by(written, "value"),
            "kept_tg": by(kept_rows, "value"),
            "unreported_allowance_tg": by(below, "value"),
        }
    ).fillna(0.0)
    out["expected_tg"] = out["written_tg"] + out["kept_tg"]
    out["gcam_over_expected"] = out["gcam_tg"] / out["expected_tg"].where(out["expected_tg"] > 0)
    out["off"] = (out["gcam_tg"] - out["expected_tg"]).abs() > (
        tolerance * out["expected_tg"] + out["unreported_allowance_tg"]
    )
    out = out.reset_index()
    # A species with no CAPSS pollutant (OC, OC_AWB: written by the cap of N17,
    # bc-and-oc-within-pm25) counts on its own.
    out["pollutant"] = out["species"].map(lambda s: (parse_species(s) or (s,))[0])
    out["extension"] = _extension(out["species"])
    return out[
        [
            "pollutant",
            "species",
            "year",
            "gcam_tg",
            "written_tg",
            "kept_tg",
            "expected_tg",
            "unreported_allowance_tg",
            "gcam_over_expected",
            "off",
            "extension",
        ]
    ]


def pollutant_totals(national: pd.DataFrame, checks: pd.DataFrame) -> pd.DataFrame:
    """Korea's total per CAPSS pollutant and year: the run against CAPSS and the build's total.

    Each pollutant adds up its species (NH3, NH3_AGR and NH3_AWB), so the CAPSS ratio compares
    like with like. ``build_after_tg`` is the build's own total with the files loaded (the
    "after" column of ``gcam_kaist_nonco2_checks.csv``).
    """
    sums = national.groupby(["pollutant", "year"])[["gcam_tg", "expected_tg"]].sum()
    out = sums.copy()
    out["gcam_over_expected"] = out["gcam_tg"] / out["expected_tg"].where(out["expected_tg"] > 0)
    if checks is not None and not checks.empty:
        indexed = checks.set_index(["pollutant", "year"])
        reported = indexed.get("reported", pd.Series(True, index=indexed.index)).astype(bool)
        capss = indexed["capss_total_kg"].where(reported) / KG_PER_TG
        out["capss_tg"] = capss.reindex(out.index)
        after = indexed.get("gcam_after_kg")
        out["build_after_tg"] = (
            (after / KG_PER_TG).reindex(out.index) if after is not None else np.nan
        )
    else:
        out["capss_tg"] = np.nan
        out["build_after_tg"] = np.nan
    out["gcam_over_capss"] = out["gcam_tg"] / out["capss_tg"].where(out["capss_tg"] > 0)
    out["gcam_over_build_after"] = out["gcam_tg"] / out["build_after_tg"].where(
        out["build_after_tg"] > 0
    )
    return out.reset_index()


def _future(run: pd.DataFrame) -> pd.DataFrame:
    """The run's positive values after 2021, every unit."""
    return run.loc[run["year"].isin(FUTURE_MODEL_YEARS) & (run["value"].astype(float) > 0)]


def future_presence(
    read_in_overrides: pd.DataFrame, coefficients: pd.DataFrame, run: pd.DataFrame
) -> pd.DataFrame:
    """Each read-in override (N22, read-in-overrides-for-future-coefficients) and read-in coefficient: is its
    species reported when its technology runs?

    A technology runs in a period when the run reports any positive emission for it there (CO2
    included). ``status``: ``reported`` (in at least one such period),
    ``technology_not_running`` (the technology reports nothing after 2021, so nothing can be
    said) or ``not_reported`` (the technology runs but the species never shows: GCAM did not take
    the coefficient). This does not compare the value with the coefficient: the emissions table has
    no drivers.
    """
    columns = [
        "kind",
        *OBJECT_KEY,
        "species",
        "extension",
        "periods_technology_runs",
        "periods_reported",
        "status",
    ]
    future = _future(run)
    entries = []
    if not read_in_overrides.empty:
        overridden = keyed(read_in_overrides, KEY).assign(
            value=read_in_overrides["value"].astype(float).to_numpy()
        )
        entries.append(overridden.assign(kind="read_in_override"))
    if not coefficients.empty:
        value = coefficients.get("coefficient", coefficients["value"]).astype(float)
        read_in = keyed(coefficients, [*OBJECT_KEY, "species"]).assign(value=value.to_numpy())
        read_in = read_in.merge(pd.DataFrame({"year": list(FUTURE_MODEL_YEARS)}), how="cross")
        entries.append(read_in.assign(kind="read_in"))
    if not entries:
        return pd.DataFrame(columns=columns)
    pairs = pd.concat(entries, ignore_index=True)
    pairs = pairs.loc[pairs["value"] > 0]
    object_years = (
        keyed(future, [*OBJECT_KEY, "year"]).drop_duplicates()
        if not future.empty
        else keyed(pd.DataFrame(columns=[*OBJECT_KEY, "year"]), [*OBJECT_KEY, "year"])
    )
    tg = future.loc[future["unit"].astype(str) == INPUT_EMISSIONS_UNIT]
    reported = (
        keyed(tg, KEY).drop_duplicates().assign(seen=True)
        if not tg.empty
        else keyed(pd.DataFrame(columns=KEY), KEY).assign(seen=pd.Series(dtype=bool))
    )
    runs = pairs.merge(object_years, on=[*OBJECT_KEY, "year"], how="inner")
    runs = runs.merge(reported, on=KEY, how="left")
    runs["seen"] = runs["seen"].eq(True)
    group = ["kind", *OBJECT_KEY, "species"]
    counted = runs.groupby(group).agg(
        periods_technology_runs=("year", "nunique"), periods_reported=("seen", "sum")
    )
    out = pairs[group].drop_duplicates().set_index(group).join(counted).fillna(0).reset_index()
    out["periods_technology_runs"] = out["periods_technology_runs"].astype(int)
    out["periods_reported"] = out["periods_reported"].astype(int)
    out["status"] = np.select(
        [out["periods_reported"] > 0, out["periods_technology_runs"] == 0],
        ["reported", "technology_not_running"],
        default="not_reported",
    )
    out["extension"] = _extension(out["species"])
    return out[columns]


def future_vs_run_without_files(
    input_emissions: pd.DataFrame,
    run: pd.DataFrame,
    run_without_files: pd.DataFrame,
    *,
    tolerance: float = RELATIVE_TOLERANCE,
) -> pd.DataFrame:
    """Later periods of every written 2021 technology and species, with and without the files.

    Where the files change a technology's 2021 value, GCAM copies the new coefficient forward, so
    the later periods must change too. A later period equal to the run without the
    files (``same_as_run_without_files``) means a GCAM file read in its own coefficient there and
    replaced the calibration, as international shipping SO2 did before its read-in override
    (N22, read-in-overrides-for-future-coefficients).
    """
    columns = [
        *KEY,
        "with_files_tg",
        "without_files_tg",
        "with_files_2021_tg",
        "without_files_2021_tg",
        "same_as_run_without_files",
        "extension",
    ]
    last = CALIBRATION_YEARS[-1]
    written = input_emissions.loc[input_emissions["year"].astype(int) == last]
    if written.empty:
        return pd.DataFrame(columns=columns)
    pairs = keyed(written, [*OBJECT_KEY, "species"]).drop_duplicates()

    def values(frame: pd.DataFrame, years) -> pd.DataFrame:
        rows = frame.loc[
            frame["year"].isin(years) & (frame["unit"].astype(str) == INPUT_EMISSIONS_UNIT)
        ]
        if rows.empty:
            return keyed(pd.DataFrame(columns=KEY), KEY).assign(value=pd.Series(dtype=float))
        summed = rows.groupby(KEY, as_index=False)["value"].sum()
        return keyed(summed, KEY).assign(value=summed["value"].astype(float).to_numpy())

    base = pairs.merge(
        values(run, [last]).drop(columns="year").rename(columns={"value": "with_files_2021_tg"}),
        on=[*OBJECT_KEY, "species"],
        how="left",
    ).merge(
        values(run_without_files, [last])
        .drop(columns="year")
        .rename(columns={"value": "without_files_2021_tg"}),
        on=[*OBJECT_KEY, "species"],
        how="left",
    )
    base[["with_files_2021_tg", "without_files_2021_tg"]] = base[
        ["with_files_2021_tg", "without_files_2021_tg"]
    ].fillna(0.0)
    # Only technologies and species whose 2021 value the files actually changed can be tested.
    larger = base[["with_files_2021_tg", "without_files_2021_tg"]].max(axis=1)
    changed = (base["with_files_2021_tg"] - base["without_files_2021_tg"]).abs() > (
        CHANGED_TOLERANCE * larger
    )
    base = base.loc[changed]
    later = (
        values(run, FUTURE_MODEL_YEARS)
        .rename(columns={"value": "with_files_tg"})
        .merge(
            values(run_without_files, FUTURE_MODEL_YEARS).rename(
                columns={"value": "without_files_tg"}
            ),
            on=KEY,
            how="inner",
        )
    )
    out = later.merge(base, on=[*OBJECT_KEY, "species"], how="inner")
    out = out.loc[(out["with_files_tg"] > 0) & (out["without_files_tg"] > 0)]
    out["same_as_run_without_files"] = (out["with_files_tg"] - out["without_files_tg"]).abs() <= (
        tolerance * out["without_files_tg"]
    )
    out["extension"] = _extension(out["species"])
    return out[columns].sort_values(KEY).reset_index(drop=True)
