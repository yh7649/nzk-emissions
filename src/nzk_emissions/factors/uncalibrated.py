"""Apply power's factors not calibrated to CAPSS, KEPCO's per-MWh factors with no CAPSS scaling.

"Uncalibrated" means only "not scaled to CAPSS". These are KEPCO's factors, preferred over the
implied emission factors wherever they exist.

An implied emission factor is an average over the group's technologies, so it cannot follow a
scenario that shifts activity between them. Wherever they exist, power uses factors not
calibrated to CAPSS instead, from the nzk-emissions-kepco plug-in's table under K10
(kepco-as-plugin). These are KEPCO's factors per fuel and technology, from the generation
subsidiaries' CEMS data, applied to each technology's electricity output with no CAPSS scaling.
CAPSS power totals include plants KEPCO does not run, so scaling to them would not give a power
plant's factor. Technologies and pollutants without an uncalibrated factor keep the group's
implied emission factor.

Rows with uncalibrated factors carry one of three statuses. ``kepco_annual_ef`` covers NOx, SOx
and TSP. ``kepco_tsp_capss_size`` covers PM10 and PM2.5, which are KEPCO's TSP times CAPSS's
PM10/TSP and PM2.5/TSP ratios under K4 (power-pm-from-kepco-tsp). ``kepco_pm25_capss_bc`` covers
BC, which is that PM2.5 times CAPSS's own BC/PM2.5 for the group under K6
(power-bc-from-kepco-pm25). The base year of these rows no longer equals CAPSS, and
``modeled_base_year_kg`` and the uncalibrated factor check say by how much.

``assign_uncalibrated_factors`` picks the factor each technology takes,
``uncalibrated_member_mass`` prices each technology's own flow with it, and
``apply_uncalibrated_factors`` marks the rows it covers in the factor table. With
``capss_only`` (the default) there are no uncalibrated factors, and all three leave the tables
as they are.

Reads: the uncalibrated factors (``power_factors.py``, through ``tables.EFTables``), the
technology map and member activity (``mapping.py``), the GCAM activity table (imported by
``run/activity.py``) and the factor table being built (``factor_table.py``).
Writes: nothing (tables in memory). The marked factor table and the uncalibrated factor check
go back to ``factor_table.calibrate``, and the member mass goes to ``projection.py``.
Decisions: K1 (power-kepco-factors), K2 (new-power-technologies-take-kepco-factors)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import BASE_YEAR
from nzk_emissions.factors.tables import (
    TECHNOLOGY_KEY,
    UNCALIBRATED_COLUMNS,
    UNCALIBRATED_UNITS,
    EFGroupError,
    compile_pattern,
    mass_from_ef,
)


def assign_uncalibrated_factors(
    technology_map: pd.DataFrame, uncalibrated: pd.DataFrame
) -> pd.DataFrame:
    """The uncalibrated factor row each member technology takes, per pollutant.

    The plug-in's rows are regexes on sector/subsector/technology within one group. When two
    match the same technology and pollutant, the first in the table wins.
    """
    members = technology_map.loc[
        technology_map["role"] == "activity", TECHNOLOGY_KEY
    ].drop_duplicates()
    records = []
    for row in uncalibrated.itertuples(index=False):
        sector = compile_pattern(row.sector, row.uncalibrated_id)
        subsector = compile_pattern(row.subsector, row.uncalibrated_id)
        technology = compile_pattern(row.technology, row.uncalibrated_id)
        for path in members.loc[members["group_id"] == row.group_id].itertuples(index=False):
            if (
                sector.fullmatch(path.sector)
                and subsector.fullmatch(path.subsector)
                and technology.fullmatch(path.technology)
            ):
                pattern_free = {k: v for k, v in row._asdict().items() if k not in TECHNOLOGY_KEY}
                records.append({**path._asdict(), **pattern_free})
    columns = [*TECHNOLOGY_KEY, *[c for c in UNCALIBRATED_COLUMNS if c not in TECHNOLOGY_KEY]]
    assigned = pd.DataFrame.from_records(records, columns=columns)
    return assigned.drop_duplicates([*TECHNOLOGY_KEY, "pollutant"]).reset_index(drop=True)


def uncalibrated_member_mass(activity: pd.DataFrame, assigned: pd.DataFrame) -> pd.DataFrame:
    """Each assigned technology's mass at its uncalibrated factor, unscaled, by scenario and year.

    The factor applies to the path's own flow (for power, the electricity it generates),
    not to the group's activity, so efficiency differences between technologies show.
    """
    frames = []
    for row in assigned.itertuples(index=False):
        unit, per_unit = UNCALIBRATED_UNITS[row.unit]
        selected = activity.loc[
            (activity["sector"] == row.sector)
            & (activity["subsector"] == row.subsector)
            & (activity["technology"] == row.technology)
            & (activity["flow"] == row.activity_flow)
            & (activity["unit"] == unit)
        ]
        # "*" means any flow name of that direction (e.g. every electricity output).
        if row.activity_flow_names != "*":
            selected = selected.loc[selected["flow_name"].isin(row.activity_flow_names.split("|"))]
        if selected.empty:
            continue
        flows = selected.groupby(["scenario", "year"], as_index=False)["value"].sum()
        # K1 (power-kepco-factors): kg = EJ of electricity x MWh per EJ x KEPCO's kg/MWh,
        # with no scaling to CAPSS. K2 (new-power-technologies-take-kepco-factors): a technology with
        # no 2021 output (coal gasification today) still gets its factor in the years it runs.
        flows["uncalibrated_kg"] = flows["value"].astype(float) * per_unit * float(row.factor)
        for column in (*TECHNOLOGY_KEY, "pollutant", "uncalibrated_id"):
            flows[column] = getattr(row, column)
        frames.append(flows.drop(columns="value"))
    columns = [
        *TECHNOLOGY_KEY,
        "pollutant",
        "uncalibrated_id",
        "scenario",
        "year",
        "uncalibrated_kg",
    ]
    if not frames:
        return pd.DataFrame(columns=columns)
    return pd.concat(frames, ignore_index=True)[columns]


# The check table's columns, written even when no factor is uncalibrated (power on CAPSS).
CHECK_COLUMNS = (
    "scenario",
    "group_id",
    "pollutant",
    "outcome",
    "capss_base_year_kg",
    "uncalibrated_base_year_kg",
    "other_base_year_kg",
    "modeled_base_year_kg",
    "modeled_over_capss",
    "base_year_technologies",
    "technologies_without_uncalibrated_factor",
    "uncalibrated_ids",
)


def apply_uncalibrated_factors(
    group_factors: pd.DataFrame,
    members: pd.DataFrame,
    assigned: pd.DataFrame,
    uncalibrated_mass: pd.DataFrame,
    scenario: str,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Apply uncalibrated factors with no CAPSS scaling, and report their base year against CAPSS.

    A calibrated row whose group has uncalibrated factors for that pollutant takes the status
    its method names (``UNCALIBRATED_ROW_STATUSES``). Each covered technology then emits its
    uncalibrated factor times its own flow, unscaled. Every other technology in the group keeps
    the implied emission factor (``group_ief``). The row's base year therefore no longer equals
    CAPSS: the check table compares the two (K1, power-kepco-factors: 2021 power totals are
    reported against CAPSS, never calibrated back to it), and ``modeled_base_year_kg`` records
    the modeled base-year mass of every valued row.
    """
    group_factors = group_factors.copy()
    # The modeled 2021 mass of every valued row: factor x 2021 activity, which equals CAPSS for a
    # calibrated row. Rows with uncalibrated factors are overwritten below.
    valued = group_factors["group_ief"].notna() & (group_factors["gcam_base_year_activity"] > 0)
    group_factors["modeled_base_year_kg"] = [
        mass_from_ef(ef, activity, unit) if ok else np.nan
        for ef, activity, unit, ok in zip(
            group_factors["group_ief"],
            group_factors["gcam_base_year_activity"],
            group_factors["activity_unit"],
            valued,
        )
    ]
    base = members.loc[
        (members["scenario"] == scenario) & (members["year"] == BASE_YEAR) & (members["value"] > 0)
    ]
    base_technologies = base.groupby([*TECHNOLOGY_KEY], as_index=False)["value"].sum()
    base_mass = uncalibrated_mass.loc[
        (uncalibrated_mass["scenario"] == scenario) & (uncalibrated_mass["year"] == BASE_YEAR)
    ]
    checks = []
    for (group_id, pollutant), rows in assigned.groupby(["group_id", "pollutant"]):
        position = group_factors.index[
            (group_factors["group_id"] == group_id) & (group_factors["pollutant"] == pollutant)
        ]
        if position.empty:
            continue
        index = position[0]
        statuses = set(rows["factor_method"])
        if len(statuses) != 1:
            raise EFGroupError(
                f"{group_id}/{pollutant}: uncalibrated factors mix {sorted(statuses)}"
            )
        expected = base_technologies.loc[base_technologies["group_id"] == group_id]
        covered = expected.merge(
            rows[TECHNOLOGY_KEY], on=TECHNOLOGY_KEY, how="left", indicator=True
        )
        others = covered.loc[covered["_merge"] == "left_only"]
        uncalibrated_kg = float(
            base_mass.loc[
                (base_mass["group_id"] == group_id) & (base_mass["pollutant"] == pollutant),
                "uncalibrated_kg",
            ].sum()
        )
        status = group_factors.at[index, "group_status"]
        ef, unit = group_factors.at[index, "group_ief"], group_factors.at[index, "activity_unit"]
        # The group's 2021 mass = KEPCO-priced technologies + the rest at the implied factor.
        other_kg = float(sum(mass_from_ef(ef, value, unit) for value in others["value"]))
        capss_kg = float(group_factors.at[index, "capss_base_year_kg"])
        # Only a row CAPSS calibrated takes KEPCO's factors. A row that is already blank (no
        # CAPSS mass, say) stays as it is and the check says why.
        if status == "capss_2021_calibrated":
            outcome = statuses.pop()
            group_factors.at[index, "group_status"] = outcome
            group_factors.at[index, "modeled_base_year_kg"] = uncalibrated_kg + other_kg
        else:
            outcome = f"kept: status is {status}"
        checks.append(
            {
                "scenario": scenario,
                "group_id": group_id,
                "pollutant": pollutant,
                "outcome": outcome,
                "capss_base_year_kg": capss_kg,
                "uncalibrated_base_year_kg": uncalibrated_kg,
                "other_base_year_kg": other_kg,
                "modeled_base_year_kg": uncalibrated_kg + other_kg,
                "modeled_over_capss": (uncalibrated_kg + other_kg) / capss_kg
                if capss_kg
                else np.nan,
                "base_year_technologies": int(len(expected)),
                "technologies_without_uncalibrated_factor": "|".join(others["technology"]),
                "uncalibrated_ids": "|".join(sorted(set(rows["uncalibrated_id"]))),
            }
        )
    return group_factors, pd.DataFrame(checks, columns=list(CHECK_COLUMNS))
