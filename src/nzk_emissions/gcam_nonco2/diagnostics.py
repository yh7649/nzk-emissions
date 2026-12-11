"""Builds the check tables: totals against CAPSS, coefficient series and activity spread.

Reads: the tables the other modules return (``masses``, ``calibration_year_emissions``,
``carbon_cap``), passed in by ``cli``.
Writes: nothing. ``cli`` writes them as ``gcam_kaist_nonco2_checks.csv`` (read by people and by
``run_check/`` for the CAPSS totals), ``gcam_kaist_nonco2_coefficient_series.csv`` (for people)
and the activity spread in the metadata.
Decisions: none
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import CAPSS_POLLUTANTS, KG_PER_TG
from nzk_emissions.factors.tables import TECHNOLOGY_KEY
from nzk_emissions.gcam_nonco2.gcam_emission_objects import (
    ELECTRICITY,
    EMISSION_OBJECT_KEY,
    NOT_WRITTEN,
    SPECIES,
)
from nzk_emissions.gcam_nonco2.masses import YearInputEmissions
from nzk_emissions.gcam_nonco2.settings import RESOLVED


def calibration_year_spread(members: pd.DataFrame, years: tuple[int, ...]) -> dict[str, float]:
    """Largest relative difference between scenarios in each calibration year's activity.

    The files are calibrated on one scenario's activity. This says how much the others differ in
    the calibration years (0 when they agree, as ref and nz should).
    """
    spread = {}
    for year in years:
        table = members.loc[members["year"] == year].pivot_table(
            index=[*TECHNOLOGY_KEY, "process"],
            columns="scenario",
            values="value",
            aggfunc="sum",
        )
        if table.shape[1] < 2:
            spread[str(year)] = 0.0
            continue
        scale = table.abs().max(axis=1).replace(0, np.nan)
        spread[str(year)] = float(
            ((table.max(axis=1) - table.min(axis=1)) / scale).max(skipna=True) or 0.0
        )
    return spread


def coefficient_series(
    input_emissions: pd.DataFrame, existing: pd.DataFrame, activity: pd.DataFrame, scenario: str
) -> pd.DataFrame:
    """The coefficient GCAM will calibrate in each year, ours and GCAM-KAIST's own.

    The coefficient is the calibration-year mass over the emission object's driver (the named
    input, or its output). The investigation found GCAM-KAIST's own coefficients swinging 2-11x
    between calibration years. This table shows how far ours move, and where.
    """
    flows = activity.loc[activity["scenario"] == scenario]
    inputs = (
        flows.loc[flows["flow"] == "input"]
        .groupby(["sector", "subsector", "technology", "flow_name", "year"])["value"]
        .sum()
    )
    outputs = flows.loc[flows["flow"] == "output"]
    primary = outputs.loc[
        (outputs["flow_name"] == outputs["sector"]) | (outputs["sector"] == ELECTRICITY)
    ]
    fallback = outputs.groupby(["sector", "subsector", "technology", "year"])["value"].max()
    primary = primary.groupby(["sector", "subsector", "technology", "year"])["value"].sum()
    rows = []
    merged = input_emissions.merge(
        existing[[*EMISSION_OBJECT_KEY, "species", "year", "gcam_tg"]],
        on=[*EMISSION_OBJECT_KEY, "species", "year"],
        how="outer",
        suffixes=("", "_existing"),
    )
    for row in merged.itertuples(index=False):
        tech = (row.object_sector, row.object_subsector, row.object_technology)
        name = row.input_name if isinstance(row.input_name, str) else ""
        if name:
            driver = inputs.get((*tech, name, row.year), np.nan)
        else:
            driver = primary.get((*tech, row.year), fallback.get((*tech, row.year), np.nan))
        rows.append(
            {
                **{k: getattr(row, k) for k in EMISSION_OBJECT_KEY},
                "species": row.species,
                "year": row.year,
                "driver": driver,
                "ours": row.value / driver if driver and driver > 0 else np.nan,
                "gcam_kaist": row.gcam_tg_existing / driver
                if driver and driver > 0 and pd.notna(row.gcam_tg_existing)
                else np.nan,
            }
        )
    table = pd.DataFrame.from_records(rows)
    wide = table.pivot_table(
        index=[*EMISSION_OBJECT_KEY, "species"], columns="year", values=["ours", "gcam_kaist"]
    )
    out = wide.copy()
    out.columns = [f"{kind}_{year}" for kind, year in wide.columns]
    for kind in ("ours", "gcam_kaist"):
        part = wide[kind].where(wide[kind] > 0)
        out[f"{kind}_swing"] = part.max(axis=1) / part.min(axis=1)
    return out.reset_index()


def checks_table(  # noqa: PLR0913
    per_year: list[YearInputEmissions],
    statuses: pd.DataFrame,
    written: pd.DataFrame,
    decided: pd.DataFrame,
    existing: pd.DataFrame,
    technology_mass: pd.DataFrame,
    capped: pd.DataFrame | None = None,
    cap_table: pd.DataFrame | None = None,
    over: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Per year and pollutant: CAPSS, what the written entries place, and GCAM before and after.

    "After" is what GCAM-KAIST carries with the files: the written entries, GCAM's own values kept,
    and the kept BC and OC that N17 (bc-and-oc-within-pm25) scales down and writes
    (``gcam_capped_kg``, with what the cap removed in ``gcam_cap_removed_kg``). OC, which CAPSS
    does not have, gets a row of its own, and a ``BC+OC`` row per year checks the cap: on every
    emission object with a written PM2.5, the BC and OC GCAM carries are no larger than it
    (``emission_objects_over_pm25`` zero, bar ``emission_objects_exempt``). Masses in kg.
    """
    capped = capped if capped is not None else pd.DataFrame(columns=["year", "pollutant", "kg"])
    cap_table = cap_table if cap_table is not None else pd.DataFrame()
    over = over if over is not None else pd.DataFrame(columns=["year", "exempt"])
    rows = []
    for input_emissions in per_year:
        year = input_emissions.year
        status = statuses.loc[statuses["year"] == year]
        mass = technology_mass.loc[technology_mass["year"] == year]
        for pollutant in [*CAPSS_POLLUTANTS, "OC"]:
            if pollutant in NOT_WRITTEN:
                continue
            here = status.loc[status["pollutant"] == pollutant]
            assigned = mass.loc[(mass["pollutant"] == pollutant)]
            calibrated_groups = here.loc[here["status"] == "capss_edition_calibrated", "group_id"]
            written_p = written.loc[
                (written["year"] == year) & (written["pollutant"] == pollutant)
            ]
            existing_p = existing.loc[
                (existing["year"] == year) & (existing["pollutant"] == pollutant)
            ]
            decided_p = decided.loc[
                (decided["year"] == year) & (decided["pollutant"] == pollutant)
            ]
            capped_p = capped.loc[(capped["year"] == year) & (capped["pollutant"] == pollutant)]
            kept = decided_p.loc[decided_p["decision"] == "keep", "gcam_tg"].sum() * KG_PER_TG
            zeroed = decided_p.loc[decided_p["decision"] == "zero", "gcam_tg"].sum() * KG_PER_TG
            before_capping = (
                decided_p.loc[decided_p["decision"] == "capped", "gcam_tg"].sum() * KG_PER_TG
            )
            capped_kg = capped_p["kg"].sum()
            # OC is not among the existing CAPSS species: GCAM's own OC is in ``decided``, or on
            # the written OC entries that overwrite it (N23, biomass-bc-oc-shares-of-pm25).
            before = (
                (decided_p["gcam_tg"].sum() + written_p["gcam_tg"].sum()) * KG_PER_TG
                if pollutant == "OC"
                else existing_p["gcam_tg"].sum() * KG_PER_TG
            )
            rows.append(
                {
                    "year": year,
                    "pollutant": pollutant,
                    "species": SPECIES.get(pollutant, pollutant),
                    "reported": pollutant in input_emissions.edition.pollutants,
                    "capss_total_kg": here["capss_kg"].sum(min_count=1),
                    "capss_edition_calibrated_groups_kg": here.loc[
                        here["status"] == "capss_edition_calibrated", "capss_kg"
                    ].sum(),
                    "capss_gap_groups_kg": here.loc[
                        ~here["status"].isin(RESOLVED) & (here["capss_kg"] > 0), "capss_kg"
                    ].sum(),
                    "capss_unmatched_kg": input_emissions.unmatched_capss[pollutant].sum()
                    if pollutant in input_emissions.edition.pollutants
                    else np.nan,
                    "assigned_calibrated_kg": assigned.loc[
                        assigned["group_id"].isin(calibrated_groups)
                        & assigned["status"].isin(RESOLVED),
                        "kg",
                    ].sum(),
                    "assigned_kepco_kg": assigned.loc[
                        assigned["status"].str.startswith("kepco"), "kg"
                    ].sum(),
                    "assigned_proxy_kg": assigned.loc[
                        assigned["status"] == "proxy_group", "kg"
                    ].sum(),
                    "written_kg": written_p["kg"].sum(),
                    "written_partial_kg": written_p.loc[written_p["written_partial"], "kg"].sum()
                    if "written_partial" in written_p
                    else 0.0,
                    "gcam_before_kg": before,
                    "gcam_kept_kg": kept,
                    "gcam_zeroed_kg": zeroed,
                    "gcam_capped_kg": capped_kg,
                    "gcam_cap_removed_kg": before_capping - capped_kg,
                    "gcam_after_kg": written_p["kg"].sum() + kept + capped_kg,
                }
            )
        table = cap_table.loc[cap_table["year"] == year] if not cap_table.empty else pd.DataFrame()
        breaches = over.loc[over["year"] == year]
        rows.append(
            {
                "year": year,
                "pollutant": "BC+OC",
                "species": "BC+OC",
                "reported": False,
                "capss_total_kg": np.nan,
                # On the emission objects with a written PM2.5: the BC and OC GCAM carries after
                # the cap.
                "bc_oc_on_pm25_emission_objects_kg": float(
                    table["bc_after_kg"].sum() + table["oc_after_kg"].sum()
                )
                if not table.empty
                else 0.0,
                "gcam_cap_removed_kg": float(table["removed_kg"].sum())
                if not table.empty
                else 0.0,
                "pm25_written_kg": float(table["pm25_kg"].sum()) if not table.empty else 0.0,
                "emission_objects_with_pm25": int(len(table)),
                "emission_objects_capped": int((table["scale"] < 1).sum())
                if not table.empty
                else 0,
                "emission_objects_over_pm25": int((~breaches["exempt"].astype(bool)).sum()),
                "emission_objects_exempt": int(breaches["exempt"].astype(bool).sum()),
            }
        )
    out = pd.DataFrame.from_records(rows)
    out["after_over_capss"] = out["gcam_after_kg"] / out["capss_total_kg"]
    out["before_over_capss"] = out["gcam_before_kg"] / out["capss_total_kg"]
    return out
