"""Test each factor method of the 2021 factor table, and that a missing factor stays blank."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.config.constants import CAPSS_POLLUTANTS
from nzk_emissions.factors.factor_table import (
    build_group_factors,
    calibrated_to_capss,
    gcam_gap_fill,
)
from nzk_emissions.factors.tables import (
    OVERRIDE_COLUMNS,
    EFGroupError,
)


def test_group_factors_keep_missing_factors_blank_and_copy_proxies(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    groups = make_groups(
        ("boiler", "capss_2021_calibrated", "", "EJ"),
        ("new_boiler", "proxy_group", "boiler", "EJ"),
        ("straw", "research_gap", "", "Mt"),
    )
    totals = pd.DataFrame(
        [("boiler", "ref", 2021, "EJ", 2.0), ("straw", "ref", 2021, "Mt", 1.0)],
        columns=["group_id", "scenario", "year", "unit", "value"],
    )
    capss = pd.DataFrame(
        [{"group_id": "boiler", **{p: 0.0 for p in CAPSS_POLLUTANTS}, "NOx": 4e6}]
    )
    gcam_emissions = pd.DataFrame(columns=["group_id", "pollutant", "emissions_kg"])

    group_factors = build_group_factors(groups, totals, capss, gcam_emissions).set_index(
        ["group_id", "pollutant"]
    )
    assert group_factors.at[("boiler", "NOx"), "group_ief"] == pytest.approx(0.002)  # kg/GJ
    assert group_factors.at[("boiler", "NOx"), "group_status"] == "capss_2021_calibrated"
    assert np.isnan(group_factors.at[("boiler", "SOx"), "group_ief"])
    assert group_factors.at[("boiler", "SOx"), "group_status"] == "not_estimated_by_capss"
    assert group_factors.at[("new_boiler", "NOx"), "group_ief"] == pytest.approx(0.002)
    assert group_factors.at[("new_boiler", "SOx"), "group_status"] == "proxy_source_blank"
    assert group_factors.at[("straw", "CO"), "group_status"] == "research_gap"


def test_overrides_replace_proxy_values_but_never_calibrated_mass(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    groups = make_groups(
        ("gas", "capss_2021_calibrated", "", "EJ"),
        ("hydrogen", "proxy_group", "gas", "EJ"),
    )
    totals = pd.DataFrame(
        [("gas", "ref", 2021, "EJ", 1.0)],
        columns=["group_id", "scenario", "year", "unit", "value"],
    )
    capss = pd.DataFrame([{"group_id": "gas", **{p: 1e6 for p in CAPSS_POLLUTANTS}}])
    gcam_emissions = pd.DataFrame(columns=["group_id", "pollutant", "emissions_kg"])
    overrides = pd.DataFrame(
        [("hydrogen", "SOx", "not_emitted", "no sulfur")],
        columns=list(OVERRIDE_COLUMNS),
    )
    group_factors = build_group_factors(
        groups, totals, capss, gcam_emissions, overrides
    ).set_index(["group_id", "pollutant"])
    assert group_factors.at[("hydrogen", "SOx"), "group_status"] == "not_emitted"
    assert np.isnan(group_factors.at[("hydrogen", "SOx"), "group_ief"])
    assert group_factors.at[("hydrogen", "NOx"), "group_status"] == "proxy_group"

    calibrated = overrides.assign(group_id="gas")
    with pytest.raises(EFGroupError, match="only proxy or blank"):
        build_group_factors(groups, totals, capss, gcam_emissions, calibrated)


def test_calibrated_to_capss_divides_capss_by_activity_and_names_each_gap() -> None:
    assert calibrated_to_capss(4e6, 2.0, "EJ") == (pytest.approx(0.002), "capss_2021_calibrated")
    assert calibrated_to_capss(4e6, 0.0, "EJ") == (None, "no_base_year_activity")
    assert calibrated_to_capss(0.0, 2.0, "EJ") == (None, "not_estimated_by_capss")


def test_gcam_gap_fill_uses_gcam_emissions_else_the_expected_table() -> None:
    assert gcam_gap_fill(4e6, 2.0, "EJ", None) == (
        pytest.approx(0.002),
        "gcam_gap_fill",
        "rebuilt",
    )
    assert gcam_gap_fill(np.nan, 2.0, "EJ", None) == (None, "not_estimated_by_gcam", "rebuilt")
    assert gcam_gap_fill(np.nan, 0.0, "EJ", None) == (None, "no_base_year_activity", "rebuilt")
    kept = pd.Series({"group_status": "gcam_gap_fill", "group_ief": 0.5})
    assert gcam_gap_fill(np.nan, 2.0, "EJ", kept) == (0.5, "gcam_gap_fill", "expected_table")
    # An expected row without a value (a gap, or not_emitted) leaves the factor blank, not zero.
    blank = pd.Series({"group_status": "not_emitted", "group_ief": np.nan})
    assert gcam_gap_fill(np.nan, 2.0, "EJ", blank) == (
        None,
        "not_estimated_by_gcam",
        "expected_table",
    )
