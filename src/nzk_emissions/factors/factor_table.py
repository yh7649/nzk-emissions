"""Build the 2021 emission factor table: one factor per group and pollutant, by its method.

Each emission group names the method that supplies its factor (``factor_method`` in
``gcam_kaist_ef_groups.csv``), and each method has one small function here:

- ``capss_2021_calibrated`` (``calibrated_to_capss``): the group's implied emission factor
  (IEF), its CAPSS 2021 emissions divided by its GCAM base-year activity. It reproduces the
  Korean inventory in the base year by construction and carries Korea's control equipment, fuel
  sulfur, fleet and herd composition, which raw handbook factors do not.
- ``proxy_group`` (``apply_proxy_factors``): a group with no CAPSS mass of its own takes a
  named group's implied emission factor as its proxy emission factor.
- ``gcam_gap_fill`` (``gcam_gap_fill``): a source CAPSS does not cover takes GCAM-KAIST's own
  emissions over the same activity.
- ``research_gap``: no factor yet, so the row stays blank.

``apply_not_emitted_overrides`` then marks proxy or blank species a process cannot emit as
``not_emitted``, and ``calibrate`` adds power's uncalibrated factors (``uncalibrated.py``). A
missing factor is left blank with its status, never written as zero.

Factors are calibrated per scenario on that scenario's own base-year activity (``calibrate``),
so any GCAM build can be dropped in.

Reads: the grouping tables (``tables.py``), group activity and CAPSS 2021 mass by group
(``mapping.py``), GCAM-KAIST's own 2021 emissions by group (from ``make gcam-emissions``, when
present), and the expected factor table (``expected.py``) as the gap-fill source for
``gcam_gap_fill``.
Writes: nothing (tables in memory). The factor table (one row per group and pollutant) goes to
``projection.py`` and ``cli.py``.
Decisions: S2 (base-year-2021), G2 (constant-2021-mix-in-mixed-groups), G6 (index-driven-groups), G7
(population-scaled-small-sources), G10 (one-factor-for-specialty-crop-burning), C1
(calibrate-groups-to-capss-2021), C2 (calibrate-each-scenario-on-its-own-2021), C10
(proxy-factors-for-new-technologies), C11 (gcam-coefficients-for-land-fires-and-extraction), C12
(hydrogen-and-biofuels-drop-impossible-species), C13 (not-emitted-overrides), C14
(leave-real-gaps-blank), C17 (construction-machinery-factor), C18 (accept-boundary-mismatches), C19
(rail-diesel-boundary), C22 (ships-and-flights-on-international-fuel), C24 (ammonia-slip), C25
(deforestation-fires), C27 (gap-fill-factor-per-scenario)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CAPSS_POLLUTANTS,
    DEFAULT_CALIBRATION_SCENARIO,
)
from nzk_emissions.factors.mapping import GroupedActivity
from nzk_emissions.factors.tables import (
    EMISSION_METHODS,
    UNIT_SCALES,
    EFGroupError,
    EFTables,
    ef_from_mass,
)
from nzk_emissions.factors.uncalibrated import apply_uncalibrated_factors

# C13 (not-emitted-overrides): an override may only replace a proxy or blank value, never
# calibrated CAPSS mass.
OVERRIDABLE_STATUSES = {
    "proxy_group",
    "proxy_source_blank",
    "not_estimated_by_capss",
    "not_estimated_by_gcam",
}


# ------------------------------------------------------------------------ one function per method


def calibrated_to_capss(capss_kg: float, activity: float, unit: str) -> tuple[float | None, str]:
    """Method ``capss_2021_calibrated``: CAPSS 2021 mass over the group's 2021 activity.

    C1 (calibrate-groups-to-capss-2021): the factor is the implied emission factor, so 2021
    reproduces CAPSS by construction. Groups whose factor looks physically odd because CAPSS and
    GCAM draw edges differently are calibrated the same way, on purpose: C17
    (construction-machinery-factor), C18 (accept-boundary-mismatches), C19
    (rail-diesel-boundary), C22 (ships-and-flights-on-international-fuel), C24 (ammonia-slip).
    """
    # C14 (leave-real-gaps-blank): no CAPSS mass, or no activity to divide it by, gives a blank
    # factor with the reason, never zero.
    if capss_kg > 0 and activity > 0:
        return ef_from_mass(capss_kg, activity, unit), "capss_2021_calibrated"
    if capss_kg > 0:
        return None, "no_base_year_activity"
    return None, "not_estimated_by_capss"


def gcam_gap_fill(
    gcam_emissions_kg: float, activity: float, unit: str, expected_row: pd.Series | None
) -> tuple[float | None, str, str]:
    """Method ``gcam_gap_fill``: GCAM-KAIST's own 2021 emissions over the group's 2021 activity.

    Returns the factor, its status and its origin. ``expected_row`` is the expected factor
    table's row for the group and pollutant, given only when the build has no GCAM emissions at
    all: the factor is then taken from that row (origin ``expected_table``).

    C11 (gcam-coefficients-for-land-fires-and-extraction): grass fire, deforestation fire and
    fossil-fuel extraction have no CAPSS category, so GCAM-KAIST's own rate is used. C25
    (deforestation-fires): on forest land, this rate projects almost nothing.
    """
    if gcam_emissions_kg > 0 and activity > 0:
        return ef_from_mass(gcam_emissions_kg, activity, unit), "gcam_gap_fill", "rebuilt"
    blank = "not_estimated_by_gcam" if activity > 0 else "no_base_year_activity"
    if expected_row is None:
        return None, blank, "rebuilt"
    if expected_row["group_status"] == "gcam_gap_fill" and pd.notna(expected_row["group_ief"]):
        return float(expected_row["group_ief"]), "gcam_gap_fill", "expected_table"
    # Overrides are applied afterwards, so an expected not_emitted starts blank.
    return None, blank, "expected_table"


def apply_proxy_factors(
    group_factors: pd.DataFrame, calibrated: dict[tuple[str, str], float | None]
) -> None:
    """Method ``proxy_group``: copy the named group's implied emission factor (in place).

    C10 (proxy-factors-for-new-technologies): a technology new after 2021 has no CAPSS mass, so
    it takes a related group's implied factor (hybrids from their liquid-fuel vehicle, hydrogen
    boilers from gas boilers, ...). A proxy whose source has no factor for the pollutant becomes
    ``proxy_source_blank``.
    """
    for index, row in group_factors.loc[group_factors["group_status"] == "proxy_group"].iterrows():
        source_value = calibrated.get((row["proxy_source_group_id"], row["pollutant"]))
        if source_value is None:
            group_factors.at[index, "group_status"] = "proxy_source_blank"
        else:
            group_factors.at[index, "group_ief"] = source_value


def apply_not_emitted_overrides(group_factors: pd.DataFrame, overrides: pd.DataFrame) -> None:
    """Mark the override table's species as ``not_emitted`` (in place).

    C13 (not-emitted-overrides) and C12 (hydrogen-and-biofuels-drop-impossible-species): a
    species the process physically cannot emit (SOx from hydrogen, say) is ``not_emitted``
    rather than unknown or a proxy. Only a proxy or blank factor may change
    (``OVERRIDABLE_STATUSES``), never calibrated CAPSS mass.
    """
    position = {
        (g, p): i
        for i, (g, p) in enumerate(zip(group_factors["group_id"], group_factors["pollutant"]))
    }
    for row in overrides.itertuples(index=False):
        index = group_factors.index[position[(row.group_id, row.pollutant)]]
        if group_factors.at[index, "group_status"] not in OVERRIDABLE_STATUSES:
            raise EFGroupError(
                f"override {row.group_id}/{row.pollutant} would replace a "
                f"{group_factors.at[index, 'group_status']} factor; only proxy or blank ones may "
                "change"
            )
        group_factors.at[index, "group_ief"] = np.nan
        group_factors.at[index, "group_status"] = "not_emitted"


# ------------------------------------------------------------------------------- the factor table


def build_group_factors(
    groups: pd.DataFrame,
    totals: pd.DataFrame,
    capss_by_group: pd.DataFrame,
    gcam_emissions_by_group: pd.DataFrame,
    overrides: pd.DataFrame | None = None,
    *,
    scenario: str = DEFAULT_CALIBRATION_SCENARIO,
    gap_fill_expected: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """One row per emission group and pollutant, never writing a missing factor as zero.

    Factors are calibrated on ``scenario``'s base-year activity. GCAM-KAIST's own rates come
    from ``gcam_emissions_by_group`` (GCAM's own emissions, read through BaseX). Without them,
    a ``gcam_gap_fill`` row takes its value from ``gap_fill_expected`` (the expected factor table)
    and says so in ``factor_origin``.

    One factor per group (G2, constant-2021-mix-in-mixed-groups: the 2021 mix inside an
    ``embedded_mix`` group stays constant, and G10, one-factor-for-specialty-crop-burning), per
    the group's activity unit (G6, index-driven-groups, and G7, population-scaled-small-sources:
    per thousand people). C14 (leave-real-gaps-blank): a missing factor is NaN with its status, never
    zero.
    """
    # S2 (base-year-2021): every factor divides 2021 mass by 2021 activity.
    base = totals.loc[(totals["scenario"] == scenario) & (totals["year"] == BASE_YEAR)]
    base_activity = dict(zip(base["group_id"], base["value"]))
    capss = capss_by_group.set_index("group_id") if not capss_by_group.empty else pd.DataFrame()
    gcam_emissions = gcam_emissions_by_group.set_index(["group_id", "pollutant"])["emissions_kg"]
    emitting = groups.loc[groups["factor_method"].isin(EMISSION_METHODS)]
    # The expected table is the gap-fill source only when there are no GCAM emissions at all.
    expected = (
        gap_fill_expected.assign(
            group_ief=pd.to_numeric(gap_fill_expected["group_ief"].replace("", np.nan))
        ).set_index(["group_id", "pollutant"])
        if gap_fill_expected is not None and not gap_fill_expected.empty and gcam_emissions.empty
        else None
    )

    records: list[dict[str, object]] = []
    calibrated: dict[tuple[str, str], float | None] = {}
    for group in emitting.itertuples(index=False):
        unit = group.activity_unit
        activity = float(base_activity.get(group.group_id, 0.0))
        for pollutant in CAPSS_POLLUTANTS:
            key = (group.group_id, pollutant)
            capss_kg = (
                float(capss.at[group.group_id, pollutant])
                if group.group_id in capss.index
                else 0.0
            )
            gcam_emissions_kg = float(gcam_emissions.get(key, np.nan))
            value: float | None = None
            source = ""
            origin = "rebuilt"
            if group.factor_method == "capss_2021_calibrated":
                value, status = calibrated_to_capss(capss_kg, activity, unit)
                calibrated[key] = value
            elif group.factor_method == "gcam_gap_fill":
                expected_row = (
                    expected.loc[key] if expected is not None and key in expected.index else None
                )
                value, status, origin = gcam_gap_fill(
                    gcam_emissions_kg, activity, unit, expected_row
                )
            elif group.factor_method == "research_gap":
                status = "research_gap"
            else:
                # proxy_group: filled from the source group below, once every group is calibrated.
                status, source = "proxy_group", group.proxy_source_group_id
            records.append(
                {
                    "group_id": group.group_id,
                    "pollutant": pollutant,
                    "group_ief": value,
                    "group_ief_unit": UNIT_SCALES[unit][2],
                    "activity_unit": unit,
                    "group_status": status,
                    "factor_method": group.factor_method,
                    "proxy_source_group_id": source,
                    "base_year": BASE_YEAR,
                    "calibration_scenario": scenario,
                    "factor_origin": origin,
                    "capss_base_year_kg": capss_kg,
                    "gcam_base_year_activity": activity,
                    "gcam_base_year_kg": gcam_emissions_kg,
                    "modeled_base_year_kg": np.nan,
                }
            )
    group_factors = pd.DataFrame.from_records(records)
    # Proxies and overrides come after every implied emission factor exists, in this order, so an
    # override can blank a species a proxy took from its source group.
    apply_proxy_factors(group_factors, calibrated)
    if overrides is not None and not overrides.empty:
        apply_not_emitted_overrides(group_factors, overrides)
    # A diagnostic only: how far CAPSS's 2021 mass is from GCAM-KAIST's own for the group.
    group_factors["capss_to_gcam_ratio"] = np.where(
        group_factors["gcam_base_year_kg"] > 0,
        group_factors["capss_base_year_kg"] / group_factors["gcam_base_year_kg"],
        np.nan,
    )
    return group_factors


def calibrate(
    grouped: GroupedActivity,
    scenario: str,
    tables: EFTables,
    capss_by_group: pd.DataFrame,
    *,
    gcam_emissions_by_group: pd.DataFrame | None = None,
    expected: pd.DataFrame | None = None,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """The factor table for one scenario, calibrated on its own base-year activity.

    Returns the group factors and the uncalibrated factor check. Without
    ``gcam_emissions_by_group``, the ``gcam_gap_fill`` rows take GCAM-KAIST's rate from
    ``expected`` (the expected factor table).

    C2 (calibrate-each-scenario-on-its-own-2021): called once per scenario, so a scenario from
    another GCAM build gets factors that fit its own 2021. K1 (power-kepco-factors): KEPCO's
    factors, when there are any, are applied last, on top of the calibrated table.
    """
    has_base = (grouped.totals["scenario"] == scenario) & (grouped.totals["year"] == BASE_YEAR)
    if not has_base.any():
        raise EFGroupError(
            f"scenario {scenario!r} has no {BASE_YEAR} activity to calibrate on; GCAM writes "
            f"{BASE_YEAR} as a calibration year, so check the scenario file"
        )
    gcam_emissions = (
        gcam_emissions_by_group
        if gcam_emissions_by_group is not None
        else pd.DataFrame(columns=["group_id", "pollutant", "emissions_kg"])
    )
    group_factors = build_group_factors(
        tables.groups,
        grouped.totals,
        capss_by_group,
        gcam_emissions,
        tables.overrides,
        scenario=scenario,
        gap_fill_expected=expected,
    )
    return apply_uncalibrated_factors(
        group_factors, grouped.members, grouped.assigned, grouped.uncalibrated_mass, scenario
    )
