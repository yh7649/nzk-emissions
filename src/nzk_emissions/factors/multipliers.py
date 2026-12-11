"""Emission factor multipliers: how a 2021 factor changes in later years.

Every factor stays constant at its 2021 value unless a multiplier table scales it
(``gcam_kaist_ef_multipliers.csv``, header only today, or ``--ef-multipliers``). Each multiplier
is a series of points for one scenario/group/pollutant selector, linear between its points.
``historical_trend_multipliers`` writes a suggested table that continues each combustion
group's 2015 to 2021 decline. That table is the historical-trend sensitivity run of F1
(constant-factors-from-2021). A proxy group inherits its source group's multipliers (C10).

Reads: a multiplier table (default ``reference/gcam_kaist_ef_multipliers.csv``, edited by
hand, or the file given with ``--ef-multipliers``), and the 2015 out-of-sample table
(``checks.out_of_sample_2015``) for the suggested trend.
Writes: nothing (tables in memory). The multipliers go to ``projection.py``, and ``cli.py`` writes
the suggested table as ``gcam_kaist_ef_multipliers_historical_trend.csv``, which
``make trend-sensitivity`` passes back in.
Decisions: F1 (constant-factors-from-2021), C10 (proxy-factors-for-new-technologies)
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CAPSS_POLLUTANTS,
    OUT_OF_SAMPLE_YEAR,
)
from nzk_emissions.factors.tables import (
    EMISSION_METHODS,
    EFGroupError,
    read_reference_table,
)

EF_MULTIPLIERS_FILENAME = "gcam_kaist_ef_multipliers.csv"

EF_MULTIPLIER_COLUMNS = (
    "multiplier_id",
    "scenario",
    "group_id",
    "pollutant",
    "year",
    "multiplier",
    "note",
)

# F1 (constant-factors-from-2021): the historical-trend sensitivity extrapolates the 2015->2021 factor
# decline of combustion and exhaust groups, but never below this share of the 2021 factor.
TREND_FLOOR = 0.25

TREND_PROCESSES = {"combustion", "exhaust"}


def load_ef_multipliers(path: Path, groups: pd.DataFrame) -> pd.DataFrame:
    """Read and validate a multiplier table (header-only means factors stay at 2021).

    A proxy group inherits its source group's multipliers (``inherit_proxy_multipliers``).
    """
    ef_multipliers = read_reference_table(path, EF_MULTIPLIER_COLUMNS)
    validate_ef_multipliers(ef_multipliers, groups)
    ef_multipliers = ef_multipliers.copy()
    ef_multipliers["year"] = ef_multipliers["year"].astype(int)
    ef_multipliers["multiplier"] = ef_multipliers["multiplier"].astype(float)
    return inherit_proxy_multipliers(ef_multipliers, groups)


def inherit_proxy_multipliers(ef_multipliers: pd.DataFrame, groups: pd.DataFrame) -> pd.DataFrame:
    """Add a copy of each group multiplier for every proxy group that takes that group's factor.

    C10 (proxy-factors-for-new-technologies): a proxy group copies its source group's implied
    factor, so the source's multipliers apply to it too. A multiplier naming the proxy group itself
    still applies on top, as matching multipliers multiply.
    """
    proxies = groups.loc[groups["factor_method"] == "proxy_group"]
    copies = []
    for proxy, source in zip(proxies["group_id"], proxies["proxy_source_group_id"]):
        rows = ef_multipliers.loc[ef_multipliers["group_id"] == source]
        if not rows.empty:
            copies.append(
                rows.assign(
                    multiplier_id=rows["multiplier_id"] + f"@{proxy}",
                    group_id=proxy,
                    note=f"inherited from {source} (C10)",
                )
            )
    return pd.concat([ef_multipliers, *copies], ignore_index=True)


def validate_ef_multipliers(ef_multipliers: pd.DataFrame, groups: pd.DataFrame) -> None:
    """Each multiplier is a series of points for one scenario/group/pollutant selector."""
    errors: list[str] = []
    emitting = set(groups.loc[groups["factor_method"].isin(EMISSION_METHODS), "group_id"])
    for multiplier_id, rows in ef_multipliers.groupby("multiplier_id"):
        selectors = rows[["scenario", "group_id", "pollutant"]].drop_duplicates()
        if len(selectors) != 1:
            errors.append(
                f"multiplier {multiplier_id}: every row must share scenario, group and pollutant"
            )
        row = rows.iloc[0]
        if not row["scenario"]:
            errors.append(f"multiplier {multiplier_id}: scenario is '*' or a scenario name")
        if row["group_id"] != "*" and row["group_id"] not in emitting:
            errors.append(
                f"multiplier {multiplier_id}: unknown emission group {row['group_id']!r}"
            )
        if row["pollutant"] != "*" and row["pollutant"] not in CAPSS_POLLUTANTS:
            errors.append(f"multiplier {multiplier_id}: unknown pollutant {row['pollutant']!r}")
        try:
            years = rows["year"].astype(int)
            multipliers = rows["multiplier"].astype(float)
        except ValueError:
            errors.append(
                f"multiplier {multiplier_id}: year must be an integer and multiplier a number"
            )
            continue
        if (years <= BASE_YEAR).any() or years.duplicated().any():
            errors.append(
                f"multiplier {multiplier_id}: years must be distinct and after {BASE_YEAR}"
            )
        # float() reads 'nan' and 'inf', and either would turn a factor into a missing or
        # unbounded mass that the spatial allocation cannot handle.
        if not np.isfinite(multipliers.to_numpy()).all():
            errors.append(f"multiplier {multiplier_id}: multipliers must be finite numbers")
        elif (multipliers < 0).any():
            errors.append(f"multiplier {multiplier_id}: multipliers cannot be negative")
    if errors:
        raise EFGroupError("multiplier table is inconsistent:\n  " + "\n  ".join(errors))


def ef_multiplier_values(ef_multipliers: pd.DataFrame, cells: pd.DataFrame) -> pd.Series:
    """Multiplier on the 2021 factor for each group/pollutant/scenario/year cell.

    Each multiplier is linear between its points, anchored at 1.0 in the base year and
    flat after its last point. Every multiplier whose selectors match a cell applies, and
    their multipliers multiply, so a global multiplier and a group multiplier stack.
    """
    # Start every cell at 1 (the factor constant at 2021) and multiply in each matching multiplier.
    result = pd.Series(1.0, index=cells.index)
    for _, rows in ef_multipliers.groupby("multiplier_id"):
        rows = rows.sort_values("year")
        first = rows.iloc[0]
        mask = pd.Series(True, index=cells.index)
        for column in ("scenario", "group_id", "pollutant"):
            if first[column] != "*":
                mask &= cells[column] == first[column]
        if not mask.any():
            continue
        # The multiplier starts at 1.0 in 2021. np.interp is linear between points and flat after
        # the last one.
        xs = np.concatenate([[BASE_YEAR], rows["year"].to_numpy(dtype=float)])
        ys = np.concatenate([[1.0], rows["multiplier"].to_numpy(dtype=float)])
        result.loc[mask] *= np.interp(cells.loc[mask, "year"].astype(float), xs, ys)
    return result


def historical_trend_multipliers(
    out_of_sample_table: pd.DataFrame, groups: pd.DataFrame
) -> pd.DataFrame:
    """A suggested multiplier table that continues each combustion group's 2015->2021 decline.

    The decline mixes real control progress with CAPSS's 2016 method revision, so this
    is a starting point to edit, not a projection. Rises are not extrapolated.
    """
    if out_of_sample_table.empty:
        return pd.DataFrame(columns=list(EF_MULTIPLIER_COLUMNS))
    eligible = set(groups.loc[groups["process"].isin(TREND_PROCESSES), "group_id"])
    span = BASE_YEAR - OUT_OF_SAMPLE_YEAR
    rows = []
    falling = out_of_sample_table.loc[
        out_of_sample_table["group_id"].isin(eligible)
        & (out_of_sample_table["ef_change_since_2015"] <= -0.05)
    ]
    # Only declines of 5% or more over 2015-2021 are continued, at the same annual rate.
    for row in falling.itertuples(index=False):
        annual = (1.0 + row.ef_change_since_2015) ** (1.0 / span)
        for year in (2030, 2040, 2050):
            rows.append(
                {
                    "multiplier_id": f"trend_{row.group_id}_{row.pollutant}",
                    "scenario": "*",
                    "group_id": row.group_id,
                    "pollutant": row.pollutant,
                    "year": year,
                    "multiplier": round(max(annual ** (year - BASE_YEAR), TREND_FLOOR), 4),
                    "note": f"continues the {row.ef_change_since_2015:+.0%} change of "
                    f"{OUT_OF_SAMPLE_YEAR}-{BASE_YEAR}; floor {TREND_FLOOR}",
                }
            )
    return pd.DataFrame(rows, columns=list(EF_MULTIPLIER_COLUMNS))
