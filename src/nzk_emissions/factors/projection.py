"""Project emissions to the future model years, and list the factor every GCAM technology uses.

``project`` multiplies each group's implied factor by its activity in every scenario and year (and
by the emission factor multipliers). A group whose ``future_trajectory`` holds its mass keeps all
of it (C23) or its open-sea part (C22) at the 2021 factor times 2021 activity (times the
multipliers, so F1's trend sensitivity scales it too). A row with uncalibrated factors sums its
member technologies instead. ``technology_factors`` lists the factor every GCAM technology uses,
per pollutant and year. ``national_projection`` does both for every scenario of an activity table,
each calibrated on its own 2021 activity. The result is this package's own national mass per group
(``spatial/bundle.py``), which the bundle allocates in package mode. In gcam mode, the main runs'
mode, it is the check, fills the pollutants GCAM does not report, and its factors weight how GCAM's
masses are split over the groups. ``spatial/gcam_mass.py`` then holds the same shares of GCAM's
masses at 2021 (``held_shares``, ``trajectory_inputs``). ``base_year_check`` compares each
scenario's 2021 activity with the expected factor table's.

Reads: the factor table (``factor_table.py``) and group and member activity (``mapping.py``).
``national_projection`` also reads the imported activity table (``run/activity.py``), CAPSS 2021
with the 2022 refinery process rows (C29) (``data/raw/capss/``) and the packaged grouping,
multiplier and expected factor tables (``reference/``).
Writes: nothing (tables in memory). ``national_projection``'s results go to
``spatial/bundle.py``, which allocates them to the grid and writes them into the emissions bundle
(the per-technology factors and the checks become its diagnostics). ``cli.py`` writes the same
tables for one calibration scenario.
Decisions: S5 (gcam-emissions-for-main-runs), since these masses are its check, F1
(constant-factors-from-2021), C2 (calibrate-each-scenario-on-its-own-2021), C22
(ships-and-flights-on-international-fuel), C23 (fishing-and-leisure-boats-on-domestic-fuel), C27
(gap-fill-factor-per-scenario)
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import BASE_YEAR, CAPSS_POLLUTANTS, OPEN_SEA_PROVINCE
from nzk_emissions.config.paths import REFERENCE_DIR
from nzk_emissions.factors.expected import load_expected
from nzk_emissions.factors.factor_table import calibrate
from nzk_emissions.factors.mapping import capss_group_mass, group_scenarios, load_capss
from nzk_emissions.factors.multipliers import (
    EF_MULTIPLIERS_FILENAME,
    ef_multiplier_values,
    load_ef_multipliers,
)
from nzk_emissions.factors.power_factors import PowerFactors, load_power_factors
from nzk_emissions.factors.tables import (
    TECHNOLOGY_KEY,
    UNCALIBRATED_ROW_STATUSES,
    EFGroupError,
    load_ef_tables,
    mass_from_ef,
)
from nzk_emissions.run.activity import load_activity_table


def project(
    group_factors: pd.DataFrame,
    totals: pd.DataFrame,
    ef_multipliers: pd.DataFrame | None = None,
    *,
    members: pd.DataFrame | None = None,
    uncalibrated_mass: pd.DataFrame | None = None,
    trajectories: dict[str, str] | None = None,
    open_sea_share: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Emissions implied by each factor and each scenario-year group activity.

    Mass in kg = Korean factor x GCAM-KAIST activity. The main runs take GCAM-KAIST's own emissions
    instead, and these masses are the check and fill any pollutant GCAM-KAIST does not report (S5
    (gcam-emissions-for-main-runs)). ``emissions_constant_ef_kg`` keeps the 2021 factor (F1
    (constant-factors-from-2021)), and ``emissions_kg`` applies the multipliers, which are 1 unless
    a multiplier table is given. A row with uncalibrated factors sums its member technologies
    instead: each covered technology's uncalibrated factor times its own flow, with no CAPSS
    scaling, and the group's implied emission factor for every other technology, so it needs
    ``members`` and ``uncalibrated_mass``. Rows with a blank factor are left out: they add no mass,
    and the factor table keeps their status.

    ``trajectories`` gives each group's ``future_trajectory`` (``tables.TRAJECTORIES``, default
    ``constant_2021``). From 2021 on, a held part of the mass is the 2021 factor times the
    scenario's own 2021 activity instead of the year's: all of it for ``held_2021_mass`` (C23,
    fishing-and-leisure-boats-on-domestic-fuel), and the pollutant's ``open_sea_share`` of it for
    ``open_sea_held_2021`` (C22, ships-and-flights-on-international-fuel). ``held_kg`` is that
    held part of ``emissions_kg``, multipliers included. ``activity`` stays the year's own.
    Years before 2021 are not held, so the 2015 back-test still tests the factor.
    """
    is_uncalibrated = group_factors["group_status"].isin(UNCALIBRATED_ROW_STATUSES)
    valued = group_factors.loc[
        group_factors["group_ief"].notna() & ~is_uncalibrated,
        ["group_id", "pollutant", "group_ief", "activity_unit"],
    ]
    merged = valued.merge(
        _with_held_years(totals, trajectories or {}), on="group_id", how="inner"
    ).reset_index(drop=True)
    held_share = held_shares(merged, trajectories or {}, open_sea_share)
    base_activity = _base_year_activity(merged, totals, held_share)
    merged["emissions_constant_ef_kg"] = [
        mass_from_ef(ef, share * base + (1.0 - share) * activity, unit)
        for ef, share, base, activity, unit in zip(
            merged["group_ief"],
            held_share,
            base_activity,
            merged["value"],
            merged["activity_unit"],
        )
    ]
    merged["held_constant_ef_kg"] = [
        mass_from_ef(ef, share * base, unit) if share > 0 else 0.0
        for ef, share, base, unit in zip(
            merged["group_ief"], held_share, base_activity, merged["activity_unit"]
        )
    ]
    shaped = group_factors.loc[is_uncalibrated]
    if not shaped.empty:
        if members is None or uncalibrated_mass is None:
            raise EFGroupError(
                "rows with uncalibrated factors need member activity and uncalibrated factor mass"
            )
        merged = pd.concat(
            [merged, _project_uncalibrated(shaped, totals, members, uncalibrated_mass)],
            ignore_index=True,
        )
    merged["ef_multiplier"] = (
        ef_multiplier_values(ef_multipliers, merged)
        if ef_multipliers is not None and not ef_multipliers.empty
        else 1.0
    )
    merged["emissions_kg"] = merged["emissions_constant_ef_kg"] * merged["ef_multiplier"]
    # Rows with uncalibrated factors hold nothing.
    merged["held_kg"] = merged["held_constant_ef_kg"].fillna(0.0) * merged["ef_multiplier"]
    return merged[list(PROJECTION_COLUMNS)].rename(columns={"value": "activity"})


# The trajectories that hold some of a group's mass at 2021 (``tables.TRAJECTORIES``).
HELD_TRAJECTORIES = {"held_2021_mass", "open_sea_held_2021"}

# The projection's columns (``value`` is written as ``activity``).
PROJECTION_COLUMNS = (
    "group_id",
    "pollutant",
    "scenario",
    "year",
    "value",
    "emissions_constant_ef_kg",
    "ef_multiplier",
    "emissions_kg",
    "held_kg",
)


def _with_held_years(totals: pd.DataFrame, trajectories: dict[str, str]) -> pd.DataFrame:
    """``totals`` with a zero-activity row for every scenario-year a held group has none.

    A held group still emits its held mass in a year its activity is gone (nz 2050 has no
    Domestic Ship fuel, say), so it needs a row there. Its activity that year is a real 0.
    """
    held = [g for g, t in trajectories.items() if t in HELD_TRAJECTORIES]
    present = totals.loc[totals["group_id"].isin(held)]
    if present.empty:
        return totals
    scenario_years = totals[["scenario", "year"]].drop_duplicates()
    units = present.groupby("group_id")["unit"].first()
    wanted = pd.DataFrame({"group_id": units.index, "unit": units.to_numpy()}).merge(
        scenario_years, how="cross"
    )
    missing = wanted.merge(
        present[["group_id", "scenario", "year"]], how="left", indicator=True
    ).query("_merge == 'left_only'")
    if missing.empty:
        return totals
    return pd.concat(
        [totals, missing.drop(columns="_merge").assign(value=0.0)[list(totals.columns)]],
        ignore_index=True,
    )


def held_shares(
    merged: pd.DataFrame, trajectories: dict[str, str], open_sea_share: pd.DataFrame | None
) -> np.ndarray:
    """Per projection row, the share of the group's mass held at 2021 (0 before 2021).

    ``spatial/gcam_mass.py`` holds the same shares of GCAM's own masses.
    """
    trajectory = merged["group_id"].map(trajectories).fillna("constant_2021")
    share = np.where(trajectory == "held_2021_mass", 1.0, 0.0)
    sea = trajectory == "open_sea_held_2021"
    if sea.any():
        if open_sea_share is None:
            raise EFGroupError(
                "groups with future_trajectory open_sea_held_2021 need their open-sea shares"
            )
        lookup = open_sea_share.set_index(["group_id", "pollutant"])["share"]
        keys = pd.MultiIndex.from_arrays([merged["group_id"], merged["pollutant"]])
        share = np.where(sea, lookup.reindex(keys).fillna(0.0).to_numpy(), share)
    return np.where(merged["year"].to_numpy() >= BASE_YEAR, share, 0.0)


def _base_year_activity(
    merged: pd.DataFrame, totals: pd.DataFrame, held_share: np.ndarray
) -> np.ndarray:
    """Per projection row, the group's 2021 activity in the same scenario (NaN where not needed).

    A held row whose scenario has no 2021 activity is refused: its held mass would be missing,
    and it must not become zero.
    """
    base = totals.loc[totals["year"] == BASE_YEAR].groupby(["group_id", "scenario"])["value"].sum()
    keys = pd.MultiIndex.from_arrays([merged["group_id"], merged["scenario"]])
    values = base.reindex(keys).to_numpy(dtype=float)
    missing = (held_share > 0) & np.isnan(values)
    if missing.any():
        pairs = sorted(set(zip(merged["group_id"][missing], merged["scenario"][missing])))
        raise EFGroupError(f"held groups have no {BASE_YEAR} activity to hold: {pairs[:10]}")
    return np.where(held_share > 0, values, 0.0)


def _project_uncalibrated(
    shaped: pd.DataFrame,
    totals: pd.DataFrame,
    members: pd.DataFrame,
    uncalibrated_mass: pd.DataFrame,
) -> pd.DataFrame:
    """Mass of the rows with uncalibrated factors, technology by technology.

    K1 (power-kepco-factors): KEPCO-covered technologies take KEPCO's factor times their own
    flow, and the group's other technologies take the implied emission factor times their own
    activity. The two are summed per group and year.
    """
    rows = shaped[["group_id", "pollutant", "group_ief", "activity_unit"]]
    keys = ["group_id", "pollutant", "scenario", "year"]
    technology_activity = members.groupby([*TECHNOLOGY_KEY, "scenario", "year"], as_index=False)[
        "value"
    ].sum()

    uncalibrated = uncalibrated_mass.merge(
        rows[["group_id", "pollutant"]], on=["group_id", "pollutant"]
    )
    uncalibrated = uncalibrated.rename(columns={"uncalibrated_kg": "kg"})

    shaped_technologies = uncalibrated[[*TECHNOLOGY_KEY, "pollutant"]].drop_duplicates()
    rest = technology_activity.merge(rows, on="group_id", how="inner")
    rest = rest.merge(
        shaped_technologies, on=[*TECHNOLOGY_KEY, "pollutant"], how="left", indicator=True
    )
    rest = rest.loc[rest["_merge"] == "left_only"].copy()
    rest["kg"] = [
        mass_from_ef(ef, activity, unit) if pd.notna(ef) else np.nan
        for ef, activity, unit in zip(rest["group_ief"], rest["value"], rest["activity_unit"])
    ]
    # Every technology-year with activity is priced by its uncalibrated factor or by the calibrated
    # one. A missing price is a bad uncalibrated factor or a missing flow: summing would drop it as
    # zero, so it is refused instead.
    covered = technology_activity.loc[technology_activity["value"] > 0].merge(
        shaped_technologies, on=TECHNOLOGY_KEY
    )
    covered = covered.merge(
        uncalibrated[[*TECHNOLOGY_KEY, "pollutant", "scenario", "year"]].drop_duplicates(),
        on=[*TECHNOLOGY_KEY, "pollutant", "scenario", "year"],
        how="left",
        indicator=True,
    )
    unpriced = pd.concat(
        [
            uncalibrated.loc[
                uncalibrated["kg"].isna(), [*TECHNOLOGY_KEY, "pollutant", "scenario", "year"]
            ],
            rest.loc[rest["kg"].isna(), [*TECHNOLOGY_KEY, "pollutant", "scenario", "year"]],
            covered.loc[
                covered["_merge"] == "left_only",
                [*TECHNOLOGY_KEY, "pollutant", "scenario", "year"],
            ],
        ],
        ignore_index=True,
    )
    if not unpriced.empty:
        raise EFGroupError(
            "technologies in rows with uncalibrated factors have activity but no mass (an uncalibrated factor "
            "or a technology's flow is missing; it must not become zero):\n"
            + unpriced.drop_duplicates().head(20).to_string(index=False)
        )
    constant = pd.concat([uncalibrated[[*keys, "kg"]], rest[[*keys, "kg"]]], ignore_index=True)
    constant = constant.groupby(keys, as_index=False)["kg"].sum(min_count=1)
    constant = constant.rename(columns={"kg": "emissions_constant_ef_kg"})
    group_totals = totals.merge(rows[["group_id", "pollutant"]], on="group_id", how="inner")
    out = group_totals.merge(constant, on=keys, how="left")
    blank = out["emissions_constant_ef_kg"].isna()
    missing = out.loc[blank & (out["value"] != 0), keys]
    if not missing.empty:
        raise EFGroupError(
            "rows with uncalibrated factors have no mass where their group has activity:\n"
            + missing.drop_duplicates().head(20).to_string(index=False)
        )
    # No activity that year: no emissions, which is a true zero, not a missing factor.
    out.loc[blank, "emissions_constant_ef_kg"] = 0.0
    return out


TECHNOLOGY_FACTOR_COLUMNS = (
    "sector",
    "subsector",
    "technology",
    "fuel",
    "process",
    "group_id",
    "pollutant",
    "year",
    "factor",
    "unit",
    "driver",
    "factor_method",
    "group_status",
)


def _flow(flow: str, names: str) -> str:
    return f"{flow}: {'any' if names == '*' else names.replace('|', ', ')}"


def technology_factors(
    group_factors: pd.DataFrame,
    technology_map: pd.DataFrame,
    assigned: pd.DataFrame,
    years: list[int],
    ef_multipliers: pd.DataFrame | None = None,
    *,
    scenario: str,
) -> pd.DataFrame:
    """The factor every GCAM technology uses, per pollutant and year.

    One row per technology, process, pollutant and year. A power technology covered by an
    uncalibrated factor carries it per MWh generated (``factor_method`` ``kepco_annual_ef``,
    ``kepco_tsp_capss_size`` or ``kepco_pm25_capss_bc``), from KEPCO's plants rather than from
    the CAPSS group mass over GCAM-KAIST's activity. Every other technology carries its group's
    implied emission factor on the group's activity flow, with the group's ``factor_method``
    (``capss_2021_calibrated``, ``proxy_group`` or ``gcam_gap_fill``). A factor that does not
    exist stays blank and ``group_status`` gives the reason. It is never zero. Multipliers
    multiply the factor in the years they cover.
    """
    technologies = technology_map.loc[
        technology_map["role"] == "activity",
        [*TECHNOLOGY_KEY, "process", "activity_flow", "activity_flow_names"],
    ].drop_duplicates()
    rows = group_factors[
        [
            "group_id",
            "pollutant",
            "group_ief",
            "group_ief_unit",
            "group_status",
            "factor_method",
        ]
    ]
    table = technologies.merge(rows, on="group_id", how="inner")
    uncalibrated = assigned[
        [
            *TECHNOLOGY_KEY,
            "pollutant",
            "factor",
            "unit",
            "activity_flow",
            "activity_flow_names",
            "factor_method",
        ]
    ].rename(
        columns={
            "factor": "uncalibrated_value",
            "unit": "uncalibrated_unit",
            "activity_flow": "uncalibrated_flow",
            "activity_flow_names": "uncalibrated_flow_names",
            "factor_method": "uncalibrated_method",
        }
    )
    table = table.merge(uncalibrated, on=[*TECHNOLOGY_KEY, "pollutant"], how="left")
    covered = (
        table["group_status"].isin(UNCALIBRATED_ROW_STATUSES) & table["uncalibrated_value"].notna()
    )
    table["factor"] = np.where(
        covered, pd.to_numeric(table["uncalibrated_value"], errors="coerce"), table["group_ief"]
    )
    table["unit"] = np.where(covered, table["uncalibrated_unit"], table["group_ief_unit"])
    table["driver"] = [
        _flow(pf, pn) if c else _flow(f, n)
        for c, pf, pn, f, n in zip(
            covered,
            table["uncalibrated_flow"],
            table["uncalibrated_flow_names"],
            table["activity_flow"],
            table["activity_flow_names"],
        )
    ]
    table["fuel"] = np.where(
        table["activity_flow"] == "input", table["activity_flow_names"].str.replace("|", ", "), ""
    )
    # The method that gives the factor: the uncalibrated factor's for a technology it covers,
    # else the group's (gcam_kaist_ef_groups.csv). group_status keeps the row's own status.
    table["factor_method"] = np.where(
        covered, table["uncalibrated_method"], table["factor_method"]
    )
    table = table.merge(pd.DataFrame({"year": sorted(years)}), how="cross")
    table["scenario"] = scenario
    if ef_multipliers is not None and not ef_multipliers.empty:
        table["factor"] = table["factor"] * ef_multiplier_values(ef_multipliers, table)
    ordered = table[list(TECHNOLOGY_FACTOR_COLUMNS)]
    return ordered.sort_values(
        ["sector", "subsector", "technology", "process", "pollutant", "year"]
    ).reset_index(drop=True)


def trajectory_inputs(
    groups: pd.DataFrame, capss: pd.DataFrame, capss_rules: pd.DataFrame
) -> tuple[dict[str, str], pd.DataFrame]:
    """Each group's ``future_trajectory``, and the open-sea shares ``project`` holds at 2021.

    C22 (ships-and-flights-on-international-fuel): for each ``open_sea_held_2021`` group, the share
    of its CAPSS 2021 mass that CAPSS books on the open sea (province ``OPEN_SEA_PROVINCE``), per
    pollutant. A pollutant with no CAPSS mass in the group has share 0.
    """
    trajectories = dict(zip(groups["group_id"], groups["future_trajectory"]))
    held = sorted(g for g, t in trajectories.items() if t == "open_sea_held_2021")
    columns = ["group_id", "pollutant", "share"]
    if not held:
        return trajectories, pd.DataFrame(columns=columns)
    whole, _ = capss_group_mass(capss, capss_rules)
    at_sea, _ = capss_group_mass(capss.loc[capss["province"] == OPEN_SEA_PROVINCE], capss_rules)
    whole = whole.set_index("group_id").reindex(held).fillna(0.0)
    at_sea = at_sea.set_index("group_id").reindex(held).fillna(0.0)
    share = (at_sea / whole.where(whole > 0))[list(CAPSS_POLLUTANTS)].astype(float).fillna(0.0)
    out = (
        share.rename_axis("group_id")
        .reset_index()
        .melt(id_vars="group_id", var_name="pollutant", value_name="share")
    )
    return trajectories, out[columns]


# A scenario's base-year activity must match the expected factor table's to within this
# relative tolerance (0.1%). Otherwise it likely comes from another GCAM-KAIST build.
BASE_YEAR_RTOL = 1e-3


def base_year_check(group_factors: pd.DataFrame, totals: pd.DataFrame) -> pd.DataFrame:
    """Compare each scenario's base-year group activity with the expected factor table's.

    Every scenario is calibrated on its own 2021, so a mismatch no longer biases it. It
    means the scenario comes from another GCAM build, and that its factors differ from
    the expected ones.
    """
    calibrated = (
        group_factors.assign(
            gcam_base_year_activity=pd.to_numeric(
                group_factors["gcam_base_year_activity"], errors="coerce"
            )
        )
        .dropna(subset=["gcam_base_year_activity"])
        .groupby("group_id")["gcam_base_year_activity"]
        .first()
    )
    base = totals.loc[totals["year"] == BASE_YEAR].groupby(["scenario", "group_id"])["value"].sum()
    rows = []
    for scenario in sorted(totals["scenario"].unique()):
        scenario_activity = base.get(scenario, pd.Series(dtype=float))
        for group_id, expected in calibrated.items():
            actual = float(scenario_activity.get(group_id, 0.0))
            difference = abs(actual - expected) / abs(expected) if expected else abs(actual)
            rows.append(
                {
                    "scenario": scenario,
                    "group_id": group_id,
                    "calibration_activity": expected,
                    "scenario_activity": actual,
                    "relative_difference": difference,
                    "matches": difference <= BASE_YEAR_RTOL,
                }
            )
    return pd.DataFrame(rows)


def national_projection(
    reference_dir: Path = REFERENCE_DIR,
    activity_path: Path | None = None,
    ef_multipliers_path: Path | None = None,
    capss: pd.DataFrame | None = None,
    *,
    power_factors: PowerFactors | str | None = None,
) -> tuple[
    pd.DataFrame,
    dict[str, pd.DataFrame],
    dict[str, pd.DataFrame],
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
    pd.DataFrame,
]:
    """Group emissions per scenario-year, each scenario calibrated on its own 2021.

    Returns the projection, each scenario's factor table and per-technology factor
    table, the uncalibrated factor check, each scenario's base-year activity against the expected
    factor table's, the GCAM technologies with activity that no factor rule names, and the CAPSS
    2021 mass no group takes (``capss_group_mass``).

    ``power_factors`` (``power_factors.py``) chooses power's factors: ``capss_only`` (the
    implied emission factors calibrated to CAPSS 2021) or ``kepco`` (KEPCO's, from the plug-in). Without it the choice is
    ``POWER_FACTORS`` in ``config/constants.py`` (K10, kepco-as-plugin).
    """
    tables = load_ef_tables(reference_dir, load_power_factors(power_factors))
    ef_multipliers = load_ef_multipliers(
        ef_multipliers_path or reference_dir / EF_MULTIPLIERS_FILENAME, tables.groups
    )
    activity = load_activity_table(activity_path) if activity_path else load_activity_table()
    grouped = group_scenarios(activity, tables)
    capss = capss if capss is not None else load_capss()
    capss_by_group, unassigned_capss = capss_group_mass(capss, tables.capss_rules)
    trajectories, open_sea_share = trajectory_inputs(tables.groups, capss, tables.capss_rules)
    expected = load_expected(reference_dir)
    projections, group_factors_by_scenario, technologies, checks = [], {}, {}, []
    # C2 (calibrate-each-scenario-on-its-own-2021): each scenario gets its own factor table,
    # calibrated on its own 2021 activity, and is projected with it. C27
    # (gap-fill-factor-per-scenario): no GCAM emissions are passed, so the gcam_gap_fill groups
    # take ref's rate from the expected factor table in every scenario.
    for scenario in sorted(activity["scenario"].unique()):
        group_factors, check = calibrate(
            grouped, scenario, tables, capss_by_group, expected=expected
        )
        totals = grouped.totals.loc[grouped.totals["scenario"] == scenario]
        projections.append(
            project(
                group_factors,
                totals,
                ef_multipliers,
                members=grouped.members,
                uncalibrated_mass=grouped.uncalibrated_mass,
                trajectories=trajectories,
                open_sea_share=open_sea_share,
            )
        )
        group_factors_by_scenario[scenario] = group_factors
        technologies[scenario] = technology_factors(
            group_factors,
            grouped.technology_map,
            grouped.assigned,
            sorted(totals["year"].unique()),
            ef_multipliers,
            scenario=scenario,
        )
        checks.append(check)
    base_check = (
        base_year_check(expected, grouped.totals) if expected is not None else pd.DataFrame()
    )
    return (
        pd.concat(projections, ignore_index=True),
        group_factors_by_scenario,
        technologies,
        pd.concat(checks),
        base_check,
        grouped.unmatched_technologies,
        unassigned_capss,
    )
