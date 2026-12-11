"""Picks each entry's driver, the input or output that GCAM divides its calibration-year mass by.

GCAM keeps a technology's non-CO2 emissions as a mass read for each calibration year. It divides
that by the technology's driver (an input such as delivered coal, or its output) to get the
coefficient. ``choose_driver`` picks the table and driver for each emission object as gcamdata
does. ``driver_values`` reads each entry's driver from the activity, and the checks refuse an input
driver the technology lacks or a positive mass on a zero driver (GCAM would drop it).

Reads: the activity (from the APHIAM activity folder ``cli`` reads) and the technologies'
contributions per emission object (from ``calibration_year_emissions``).
Writes: nothing. It returns each emission object's driver table and input name to
``calibration_year_emissions``, ``read_ins`` and ``cli``, which write them into the XML files.
Decisions: N10 (driver-follows-largest-group)
"""

from __future__ import annotations

import pandas as pd

from nzk_emissions.gcam_nonco2.gcam_emission_objects import (
    ELECTRICITY,
    EMISSION_OBJECT_KEY,
    NonCO2FilesError,
)

LIVESTOCK_SECTORS = frozenset({"Beef", "Dairy", "Pork", "Poultry", "SheepGoat"})
# Unmanaged land (forest and grassland fires) has no output to speak of: gcamdata drives its
# emissions by the land the technology occupies (InputEmissionsUnmgd).
UNMANAGED_LAND = "UnmanagedLand"
LAND_INPUT = "land-input"
DEFORESTATION = "Deforest"  # subsector prefix. Its emissions are output driven
PROCESS_SECTORS = frozenset({"industrial processes", "urban processes"})
# GCAM's tables come in pairs: a mass for a calibration year (left) or a coefficient read in for
# a technology that first runs later (right), with the same driver.
COEFFICIENT_TABLE = {
    "InputEmissions": "InputEmissCoeff",
    "StbTechOutputEmissions": "OutputEmissCoeff",
    "OutputEmissions": "OutputEmissCoeff",
    "OutputEmissionsAg": "OutputEmissCoeffAg",
    "InputEmissionsUnmgd": "InputEmFactUnmgd",
    "OutputEmissionsUnmgd": "OutputEmFactUnmgd",
}


def emission_object_inputs(activity: pd.DataFrame) -> dict[tuple[str, str, str], pd.Series]:
    """Each technology's inputs and their largest value in any scenario and year."""
    inputs = activity.loc[activity["flow"] == "input"]
    largest = inputs.groupby(["sector", "subsector", "technology", "flow_name"])["value"].max()
    return {key: values.droplevel([0, 1, 2]) for key, values in largest.groupby(level=[0, 1, 2])}


def choose_driver(
    sector_type: str,
    sector: str,
    contributions: pd.DataFrame,
    inputs: pd.Series | None,
    subsector: str = "",
) -> tuple[str, str]:
    """(table, input name or "") for one emission object, following the data system's conventions.

    Crops, power, livestock and the industrial and urban process sectors are output driven as in
    gcamdata. On unmanaged land, fires are driven by their land input and deforestation by its
    output (``zemissions_xml_all_unmgd_emissions.R``). Elsewhere the driver follows the activity
    data of the group that puts the most mass on the emission object: an output group (steel per
    tonne, as GCAM 9 does) drives by output, and an input group drives by the input it names, which
    must be one the technology has.
    """
    # Fixed conventions first, as gcamdata writes them for these sectors.
    if sector_type == "AgSupplySector":
        if sector == UNMANAGED_LAND:
            if subsector.startswith(DEFORESTATION):
                return "OutputEmissionsUnmgd", ""
            return "InputEmissionsUnmgd", LAND_INPUT
        return "OutputEmissionsAg", ""
    if sector == ELECTRICITY or sector in LIVESTOCK_SECTORS:
        return "OutputEmissions", ""
    if sector in PROCESS_SECTORS:
        return "StbTechOutputEmissions", ""
    # N10 (driver-follows-largest-group): elsewhere, rank the groups' activity data by the mass
    # they put on this emission object and take the largest one GCAM can use here.
    ranked = (
        contributions.groupby(["activity_flow", "activity_flow_names"])["weight"]
        .sum()
        .sort_values(ascending=False)
    )
    for (flow, names), _ in ranked.items():
        if flow == "output":
            return "StbTechOutputEmissions", ""
        if inputs is None:
            continue
        # Of the inputs the group names, the one the technology uses most.
        candidates = inputs.loc[inputs.index.isin(str(names).split("|"))]
        if not candidates.empty:
            return "InputEmissions", str(candidates.idxmax())
    # No group's input matches: the technology's largest input, else its output.
    if inputs is not None and not inputs.empty:
        return "InputEmissions", str(inputs.idxmax())
    return "StbTechOutputEmissions", ""


def driver_value(
    activity: pd.DataFrame,
    emission_object: tuple[str, ...],
    input_name: str,
    scenario: str,
    year: int,
) -> float:
    """An emission object's driver in one scenario and year, in the activity's unit (e.g. EJ)."""
    rows = activity.loc[
        (activity["sector"] == emission_object[1])
        & (activity["subsector"] == emission_object[2])
        & (activity["technology"] == emission_object[3])
        & (activity["scenario"] == scenario)
        & (activity["year"] == year)
    ]
    if input_name:
        rows = rows.loc[(rows["flow"] == "input") & (rows["flow_name"] == input_name)]
    else:
        rows = rows.loc[rows["flow"] == "output"]
        if emission_object[1] != ELECTRICITY:
            rows = (
                rows.loc[rows["flow_name"] == emission_object[1]]
                if (rows["flow_name"] == emission_object[1]).any()
                else rows
            )
    return float(rows["value"].sum())


def flow_value(activity: pd.DataFrame, member: object, flow: str, unit: str) -> float:
    """A technology's input or output in one unit, in its scenario and year."""
    rows = activity.loc[
        (activity["sector"] == member.sector)
        & (activity["subsector"] == member.subsector)
        & (activity["technology"] == member.technology)
        & (activity["scenario"] == member.scenario)
        & (activity["year"] == member.year)
        & (activity["flow"] == flow)
        & (activity["unit"] == unit)
    ]
    return float(rows["value"].sum())


def driver_for(
    emission_object: tuple[str, ...],
    drivers: dict[tuple[str, ...], tuple[str, str]],
    inputs: dict[tuple[str, str, str], pd.Series],
) -> tuple[str, str]:
    """The driver chosen for an emission object we write, or the default for one we only zero."""
    if emission_object in drivers:
        return drivers[emission_object]
    empty = pd.DataFrame(columns=["activity_flow", "activity_flow_names", "weight"])
    return choose_driver(
        emission_object[0],
        emission_object[1],
        empty,
        inputs.get(tuple(emission_object[1:])),
        subsector=emission_object[2],
    )


def check_input_names(rows: pd.DataFrame, inputs: dict[tuple[str, str, str], pd.Series]) -> None:
    """GCAM aborts on an input driver naming an input the technology does not have."""
    bad = []
    for row in rows.loc[rows["input_name"] != ""].itertuples(index=False):
        names = inputs.get((row.object_sector, row.object_subsector, row.object_technology))
        if names is None or row.input_name not in names.index:
            bad.append(
                f"{row.object_sector} / {row.object_subsector} / {row.object_technology}: {row.input_name}"
            )
    if bad:
        raise NonCO2FilesError(
            "input drivers naming inputs the technology lacks:\n  " + "\n  ".join(sorted(set(bad)))
        )


def driver_values(rows: pd.DataFrame, activity: pd.DataFrame, scenario: str) -> pd.Series:
    """Each row's driver in its year, as ``driver_value`` reads it, for many rows at once."""
    flows = activity.loc[activity["scenario"] == scenario]
    keys = ["sector", "subsector", "technology", "year"]
    by_input = flows.loc[flows["flow"] == "input"].groupby([*keys, "flow_name"])["value"].sum()
    outputs = flows.loc[flows["flow"] == "output"]
    total = outputs.groupby(keys)["value"].sum()
    # Outside electricity, a technology that reports an output named after its sector is
    # driven by that output alone.
    own = outputs.loc[outputs["flow_name"] == outputs["sector"]].groupby(keys)["value"].sum()
    values = []
    for row in rows.itertuples(index=False):
        emission_object = (
            row.object_sector,
            row.object_subsector,
            row.object_technology,
            int(row.year),
        )
        if row.input_name:
            values.append(float(by_input.get((*emission_object, row.input_name), 0.0)))
        elif row.object_sector != ELECTRICITY and emission_object in own.index:
            values.append(float(own[emission_object]))
        else:
            values.append(float(total.get(emission_object, 0.0)))
    return pd.Series(values, index=rows.index, dtype=float)


def check_drivers(input_emissions: pd.DataFrame, activity: pd.DataFrame, scenario: str) -> None:
    """GCAM calibrates mass over driver: a positive mass on a zero driver would vanish."""
    positive = input_emissions.loc[input_emissions["value"] > 0]
    drivers = driver_values(positive, activity, scenario)
    lost = positive.loc[~(drivers > 0)]
    if not lost.empty:
        listing = lost[[*EMISSION_OBJECT_KEY, "year", "species", "table", "input_name", "value"]]
        raise NonCO2FilesError(
            "positive calibration-year emissions whose driver is zero in their year; GCAM would "
            "drop them:\n" + listing.to_string(index=False)
        )
