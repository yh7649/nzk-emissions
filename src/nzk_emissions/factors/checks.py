"""Checks of the factor build: aggregation, level shares, 2015 out of sample, CAPSS 2021 consistency, PM order.

- ``aggregation_check``: how much one factor per group moves 2050 emissions against
  member-specific factors, under G4 (aggregation-error-thresholds).
- ``largest_shares``: each group's largest share of any pollutant, and whether it is minor,
  under G3 (keep-and-flag-minor-groups).
- ``out_of_sample_2015``: the 2021 factors on 2015 activity against CAPSS 2015, under S3
  (capss-2021-match-not-a-test).
- ``capss_2021_consistency``: how much of CAPSS's national total each step keeps (consistency
  with CAPSS 2021).
- ``pm_order_violations``: groups whose modeled base year breaks BC <= PM2.5 <= PM10 <= TSP.

None of these change a factor. They tell a reader how far to trust one.

Reads: the factor table (``factor_table.py``), the projection (``projection.py``), the CAPSS
mapping (``mapping.py``), GCAM-KAIST's own emissions by member technology (``mapping.py``, from
``make gcam-emissions``) and, for the out-of-sample test, CAPSS 2015
(``data/raw/capss/capss_2015_sigungu_source_fuel.xlsx``, fetched by ``make inputs``,
``run/input_files.py``).
Writes: nothing (tables in memory). ``cli.py`` writes them to ``results/diagnostics/ef_groups/``.
Decisions: S3 (capss-2021-match-not-a-test), G3 (keep-and-flag-minor-groups), G4
(aggregation-error-thresholds), G10 (one-factor-for-specialty-crop-burning)
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CAPSS_POLLUTANTS,
    DEFAULT_CALIBRATION_SCENARIO,
    OUT_OF_SAMPLE_YEAR,
)
from nzk_emissions.factors.mapping import assign_capss, load_capss, map_capss
from nzk_emissions.factors.tables import (
    CAPSS_STATUSES,
    TECHNOLOGY_KEY,
    UNCALIBRATED_ROW_STATUSES,
    ef_from_mass,
    mass_from_ef,
)

# G4 (aggregation-error-thresholds): an aggregation is flagged when its 2050 error exceeds
# either share: 5% of the group's own 2050 mass, or 1% of the national 2050 total of that
# pollutant. Measured in mass, not health impact.
AGGREGATION_ERROR_GROUP_SHARE = 0.05
AGGREGATION_ERROR_NATIONAL_SHARE = 0.01

# G3 (keep-and-flag-minor-groups): groups below this share (0.5%) of every pollutant in every
# year are flagged minor, and kept.
MINOR_SHARE = 0.005


def aggregation_check(
    group_factors: pd.DataFrame,
    members: pd.DataFrame,
    member_gcam_emissions: pd.DataFrame,
    projection: pd.DataFrame,
    year: int = 2050,
    scenario: str = DEFAULT_CALIBRATION_SCENARIO,
) -> pd.DataFrame:
    """How much one implied factor per group moves 2050 emissions against member-specific factors.

    Member emission factors are GCAM-KAIST's own calibration-year coefficients relative to the
    group's pooled coefficient. Members without one keep the group's implied factor. This bounds
    the difference pooling makes, using GCAM's own spread (part of which is calibration noise). G10
    (one-factor-for-specialty-crop-burning) is a group this check flags and that is kept.
    """
    # Each member's own 2021 rate (GCAM-KAIST's emissions over its activity), relative to the
    # pooled rate of all members of its group: 1.2 means 20% dirtier than the group average.
    base = members.loc[(members["scenario"] == scenario) & (members["year"] == BASE_YEAR)]
    key = TECHNOLOGY_KEY
    base = (
        base.groupby(key, as_index=False)["value"].sum().rename(columns={"value": "base_activity"})
    )
    member_emissions = member_gcam_emissions.merge(base, on=key, how="inner")
    member_emissions = member_emissions.loc[
        (member_emissions["base_activity"] > 0) & (member_emissions["emissions_kg"] > 0)
    ]
    pooled = member_emissions.groupby(["group_id", "pollutant"], as_index=False).agg(
        gcam_emissions=("emissions_kg", "sum"), activity=("base_activity", "sum")
    )
    pooled["pooled"] = pooled["gcam_emissions"] / pooled["activity"]
    member_emissions = member_emissions.merge(
        pooled[["group_id", "pollutant", "pooled"]], on=["group_id", "pollutant"]
    )
    member_emissions["relative"] = (
        member_emissions["emissions_kg"]
        / member_emissions["base_activity"]
        / member_emissions["pooled"]
    )

    # The 2050 mass two ways: everyone at the group's implied factor (as the model does), and each
    # member at that factor times its relative rate. The difference is the aggregation error.
    future = (
        members.loc[members["year"] == year]
        .groupby([*key, "scenario"], as_index=False)["value"]
        .sum()
    )
    national = (
        projection.loc[projection["year"] == year]
        .groupby(["scenario", "pollutant"])["emissions_kg"]
        .sum()
    )
    # A row with uncalibrated factors already follows its technologies, so only rows with one
    # average factor are checked.
    valued = group_factors.loc[
        group_factors["group_ief"].notna()
        & ~group_factors["group_status"].isin(UNCALIBRATED_ROW_STATUSES),
        ["group_id", "pollutant", "group_ief", "activity_unit"],
    ]
    records = []
    for row in valued.itertuples(index=False):
        group_members = future.loc[future["group_id"] == row.group_id]
        if group_members[["sector", "subsector", "technology"]].drop_duplicates().shape[0] < 2:
            continue
        rel = member_emissions.loc[
            (member_emissions["group_id"] == row.group_id)
            & (member_emissions["pollutant"] == row.pollutant)
        ]
        rel = rel.set_index(["sector", "subsector", "technology"])["relative"]
        for scenario, frame in group_members.groupby("scenario"):
            grouped = sum(
                mass_from_ef(row.group_ief, a, row.activity_unit) for a in frame["value"]
            )
            member = sum(
                mass_from_ef(row.group_ief, a, row.activity_unit) * float(rel.get((s, ss, t), 1.0))
                for s, ss, t, a in zip(
                    frame["sector"], frame["subsector"], frame["technology"], frame["value"]
                )
            )
            if grouped <= 0:
                continue
            total = float(national.get((scenario, row.pollutant), np.nan))
            difference = member - grouped
            records.append(
                {
                    "group_id": row.group_id,
                    "pollutant": row.pollutant,
                    "scenario": scenario,
                    "year": year,
                    "grouped_kg": grouped,
                    "member_specific_kg": member,
                    "difference_share_of_group": difference / grouped,
                    "difference_share_of_national": difference / total if total > 0 else np.nan,
                    "members_with_gcam_coefficient": int(len(rel)),
                }
            )
    check = pd.DataFrame.from_records(records)
    if not check.empty:
        check["flag"] = (
            check["difference_share_of_group"].abs() > AGGREGATION_ERROR_GROUP_SHARE
        ) | (check["difference_share_of_national"].abs() > AGGREGATION_ERROR_NATIONAL_SHARE)
    return check


def largest_shares(capss_by_group: pd.DataFrame, projection: pd.DataFrame) -> pd.DataFrame:
    """Each group's largest share of any pollutant across 2021 CAPSS and future model years."""
    shares = []
    base = capss_by_group.melt(
        id_vars="group_id",
        value_vars=list(CAPSS_POLLUTANTS),
        var_name="pollutant",
        value_name="kg",
    )
    base["share"] = base["kg"] / base.groupby("pollutant")["kg"].transform("sum")
    shares.append(base[["group_id", "share"]])
    if not projection.empty:
        proj = projection.copy()
        proj["share"] = proj["emissions_kg"] / proj.groupby(["scenario", "year", "pollutant"])[
            "emissions_kg"
        ].transform("sum")
        shares.append(proj[["group_id", "share"]])
    table = pd.concat(shares).groupby("group_id", as_index=False)["share"].max()
    table = table.rename(columns={"share": "max_share_any_pollutant_year"})
    table["minor"] = table["max_share_any_pollutant_year"] < MINOR_SHARE
    return table


def out_of_sample_2015(
    group_factors: pd.DataFrame,
    totals: pd.DataFrame,
    projection: pd.DataFrame,
    capss_rules: pd.DataFrame,
    capss_path: Path,
    year: int = OUT_OF_SAMPLE_YEAR,
    scenario: str = DEFAULT_CALIBRATION_SCENARIO,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Apply base-year factors to an earlier year's activity and compare with CAPSS.

    S3 (capss-2021-match-not-a-test): 2021 matches CAPSS by construction, so the test is
    whether the 2021 factors on 2015 activity give CAPSS 2015. ``ef_change_since_2015`` is also
    the input of the historical-trend multipliers (``multipliers.py``). Returns the group-level
    comparison and any earlier-year CAPSS categories the rules do not reach (the CAPSS taxonomy
    changes between editions).
    """
    capss = load_capss(capss_path)
    mapped, unmatched = map_capss(capss, capss_rules)
    assigned_capss, _ = assign_capss(mapped.loc[mapped["rule_id"] != ""])
    observed = (
        assigned_capss.groupby("group_id", as_index=False)[list(CAPSS_POLLUTANTS)]
        .sum()
        .melt(id_vars="group_id", var_name="pollutant", value_name="capss_kg")
    )
    then = totals.loc[(totals["scenario"] == scenario) & (totals["year"] == year)]
    then = then[["group_id", "value"]].rename(columns={"value": "activity"})
    predicted = projection.loc[(projection["scenario"] == scenario) & (projection["year"] == year)]
    predicted = predicted[["group_id", "pollutant", "emissions_constant_ef_kg"]].rename(
        columns={"emissions_constant_ef_kg": "predicted_kg"}
    )
    frame = (
        group_factors[["group_id", "pollutant", "group_ief", "activity_unit", "group_status"]]
        .merge(then, on="group_id", how="left")
        .merge(observed, on=["group_id", "pollutant"], how="left")
        .merge(predicted, on=["group_id", "pollutant"], how="left")
    )
    frame["activity"] = frame["activity"].fillna(0.0)
    frame["capss_kg"] = frame["capss_kg"].fillna(0.0)
    frame["predicted_kg"] = frame["predicted_kg"].fillna(0.0)
    frame = frame.loc[frame["group_status"].isin(CAPSS_STATUSES)].copy()
    frame["predicted_over_observed"] = np.where(
        frame["capss_kg"] > 0, frame["predicted_kg"] / frame["capss_kg"], np.nan
    )
    frame["ef_2015"] = [
        ef_from_mass(kg, a, unit) if kg > 0 and a > 0 else np.nan
        for kg, a, unit in zip(frame["capss_kg"], frame["activity"], frame["activity_unit"])
    ]
    frame["ef_change_since_2015"] = frame["group_ief"] / frame["ef_2015"] - 1.0
    frame.insert(2, "year", year)
    columns = [
        "group_id",
        "pollutant",
        "year",
        "group_ief",
        "activity_unit",
        "activity",
        "capss_kg",
        "predicted_kg",
        "predicted_over_observed",
        "ef_2015",
        "ef_change_since_2015",
    ]
    return frame[columns].reset_index(drop=True), unmatched


def capss_2021_consistency(
    capss_map: pd.DataFrame,
    assigned_capss: pd.DataFrame,
    leftover: pd.DataFrame,
    group_factors: pd.DataFrame,
) -> pd.DataFrame:
    """How much of CAPSS's national total each step keeps, per pollutant (consistency with CAPSS 2021).

    From CAPSS's national total, through the mass the rules map and the prorata mass that could not
    be split, to the mass the implied emission factors reproduce in 2021: a large drop at any step
    is CAPSS mass the model does not carry.
    """
    rows = []
    calibrated = group_factors.loc[group_factors["group_status"].isin(CAPSS_STATUSES)]
    for pollutant in CAPSS_POLLUTANTS:
        total = float(capss_map[pollutant].sum())
        mapped = float(capss_map.loc[capss_map["rule_id"] != "", pollutant].sum())
        lost = (
            float(leftover.loc[leftover["pollutant"] == pollutant, "kg"].sum())
            if not leftover.empty
            else 0.0
        )
        rows_here = calibrated.loc[calibrated["pollutant"] == pollutant]
        reproduced = float(rows_here["capss_base_year_kg"].sum())
        modeled = float(rows_here["modeled_base_year_kg"].sum())
        rows.append(
            {
                "pollutant": pollutant,
                "capss_national_kg": total,
                "mapped_kg": mapped,
                "prorata_unassigned_kg": lost,
                "reproduced_by_calibrated_factors_kg": reproduced,
                "reproduced_share": reproduced / total if total else np.nan,
                # Power rows with uncalibrated factors model their own base year, not CAPSS's.
                "modeled_base_year_kg": modeled,
                "modeled_share": modeled / total if total else np.nan,
            }
        )
    return pd.DataFrame(rows)


# Each species is part of the next: BC is in PM2.5, PM2.5 in PM10, PM10 in TSP.
PM_ORDER = ("BC", "PM2.5", "PM10", "TSP")


def pm_order_violations(group_factors: pd.DataFrame, rtol: float = 1e-6) -> list[str]:
    """Groups whose modeled base-year mass breaks BC <= PM2.5 <= PM10 <= TSP.

    Calibrated rows inherit CAPSS's own order; rows with uncalibrated factors model their own
    mass, so a species replaced by a KEPCO factor can end up below one that was not (K6,
    power-bc-from-kepco-pm25).
    """
    mass = group_factors.pivot_table(
        index="group_id",
        columns="pollutant",
        values="modeled_base_year_kg",
        aggfunc=lambda s: s.sum(min_count=1),
    )
    found = []
    for group_id, row in mass.iterrows():
        for part, whole in zip(PM_ORDER, PM_ORDER[1:]):
            a, b = row.get(part, np.nan), row.get(whole, np.nan)
            if pd.notna(a) and pd.notna(b) and a > b * (1 + rtol):
                found.append(f"{group_id}: {part} {a:,.0f} kg > {whole} {b:,.0f} kg")
    return found
