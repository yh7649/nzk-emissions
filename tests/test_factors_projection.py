"""Project group masses forward, and hold the groups whose future_trajectory says so."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.config.constants import CAPSS_POLLUTANTS, OPEN_SEA_PROVINCE
from nzk_emissions.factors.factor_table import build_group_factors
from nzk_emissions.factors.projection import project, trajectory_inputs
from nzk_emissions.factors.tables import EFGroupError, load_ef_tables

TOTALS_COLUMNS = ["group_id", "scenario", "year", "unit", "value"]


def _factors(
    make_groups: Callable[..., pd.DataFrame], group_id: str, nox_kg: float
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """One calibrated group with 2 EJ in 2021, 1 EJ in 2050 and none in 2015 or 2030."""
    groups = make_groups((group_id, "capss_2021_calibrated", "", "EJ"))
    totals = pd.DataFrame(
        [
            (group_id, "ref", 2015, "EJ", 4.0),
            (group_id, "ref", 2021, "EJ", 2.0),
            (group_id, "ref", 2050, "EJ", 1.0),
            ("other", "ref", 2030, "EJ", 1.0),
        ],
        columns=TOTALS_COLUMNS,
    )
    capss = pd.DataFrame([{"group_id": group_id, **dict.fromkeys(CAPSS_POLLUTANTS, 0.0)}])
    capss["NOx"] = nox_kg
    gcam = pd.DataFrame(columns=["group_id", "pollutant", "emissions_kg"])
    return build_group_factors(groups, totals, capss, gcam), totals


def _nox(projection: pd.DataFrame) -> pd.DataFrame:
    return projection.loc[projection["pollutant"] == "NOx"].set_index("year")


def test_a_held_group_keeps_its_2021_mass_while_its_activity_falls(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    # C23 (fishing-and-leisure-boats-on-domestic-fuel): held_2021_mass keeps the 2021 factor
    # times 2021 activity in every year from 2021, even a year with no activity row at all.
    factors, totals = _factors(make_groups, "boats", 4e6)
    held = _nox(project(factors, totals, trajectories={"boats": "held_2021_mass"}))
    assert held.at[2021, "emissions_kg"] == pytest.approx(4e6)
    assert held.at[2050, "emissions_kg"] == pytest.approx(4e6)
    assert held.at[2030, "emissions_kg"] == pytest.approx(4e6)  # no 2030 activity row
    assert held.at[2050, "activity"] == 1.0 and held.at[2030, "activity"] == 0.0
    assert held.at[2050, "held_kg"] == pytest.approx(4e6)
    # Before 2021 the factor is applied to the year's activity, so the 2015 back-test still
    # tests the factor.
    assert held.at[2015, "emissions_kg"] == pytest.approx(8e6)
    assert held.at[2015, "held_kg"] == 0.0

    constant = _nox(project(factors, totals))
    assert constant.at[2050, "emissions_kg"] == pytest.approx(2e6)
    assert (constant["held_kg"] == 0.0).all()
    assert 2030 not in constant.index


def test_the_open_sea_part_is_held_and_the_port_part_scales(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    # C22 (ships-and-flights-on-international-fuel): a quarter of 2021 NOx is on the open sea.
    factors, totals = _factors(make_groups, "ships", 4e6)
    share = pd.DataFrame([("ships", "NOx", 0.25)], columns=["group_id", "pollutant", "share"])
    nox = _nox(
        project(
            factors,
            totals,
            trajectories={"ships": "open_sea_held_2021"},
            open_sea_share=share,
        )
    )
    assert nox.at[2021, "emissions_kg"] == pytest.approx(4e6)
    assert nox.at[2021, "held_kg"] == pytest.approx(1e6)
    # 2050: 1e6 held at sea, and the ports' 3e6 halves with the activity.
    assert nox.at[2050, "held_kg"] == pytest.approx(1e6)
    assert nox.at[2050, "emissions_kg"] == pytest.approx(1e6 + 1.5e6)
    assert nox.at[2030, "emissions_kg"] == pytest.approx(1e6)  # no activity: only the sea

    with pytest.raises(EFGroupError, match="open-sea shares"):
        project(factors, totals, trajectories={"ships": "open_sea_held_2021"})


def test_a_held_group_without_2021_activity_is_refused(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    factors, totals = _factors(make_groups, "boats", 4e6)
    later = totals.loc[totals["year"] != 2021]
    with pytest.raises(EFGroupError, match="no 2021 activity"):
        project(factors, later, trajectories={"boats": "held_2021_mass"})


def test_open_sea_shares_come_from_capss_2021_on_the_open_sea() -> None:
    tables = load_ef_tables()
    zero = dict.fromkeys(CAPSS_POLLUTANTS, 0.0)
    ship = {
        "capss_level1": "비도로이동오염원",
        "capss_level2": "선박",
        "capss_level3": "화물",
        "capss_fuel": "경유",
        "capss_fuel_detail": "",
    }
    capss = pd.DataFrame(
        [
            {"province": OPEN_SEA_PROVINCE, "district": OPEN_SEA_PROVINCE, **ship, **zero,
             "NOx": 1.0},
            {"province": "부산광역시", "district": "중구", **ship, **zero, "NOx": 3.0},
        ]
    )  # fmt: skip
    trajectories, share = trajectory_inputs(tables.groups, capss, tables.capss_rules)
    assert trajectories["trn_shipping"] == "open_sea_held_2021"
    assert trajectories["trn_shipping_fishing_leisure"] == "held_2021_mass"
    lookup = share.set_index(["group_id", "pollutant"])["share"]
    assert lookup[("trn_shipping", "NOx")] == pytest.approx(0.25)
    assert lookup[("trn_shipping", "SOx")] == 0.0
    assert not np.isnan(lookup).any()
