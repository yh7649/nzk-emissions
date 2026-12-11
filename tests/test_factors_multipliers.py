"""Emission factor multipliers and the historical-trend preset."""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import pytest

from nzk_emissions.factors.multipliers import (
    EF_MULTIPLIER_COLUMNS,
    TREND_FLOOR,
    ef_multiplier_values,
    historical_trend_multipliers,
    inherit_proxy_multipliers,
    validate_ef_multipliers,
)
from nzk_emissions.factors.tables import (
    EFGroupError,
)


def _ef_multipliers(*rows: tuple[str, str, str, str, int, float]) -> pd.DataFrame:
    return pd.DataFrame([(*row, "") for row in rows], columns=list(EF_MULTIPLIER_COLUMNS)).astype(
        {"year": int, "multiplier": float}
    )


def test_ef_multipliers_interpolate_from_base_year_and_stack() -> None:
    ef_multipliers = _ef_multipliers(
        ("global", "*", "*", "*", 2050, 0.5),
        ("trucks", "nz", "truck", "NOx", 2030, 0.8),
    )
    cells = pd.DataFrame(
        [
            ("car", "NOx", "ref", 2015),
            ("car", "NOx", "ref", 2021),
            ("car", "NOx", "ref", 2035),
            ("truck", "NOx", "nz", 2030),
            ("truck", "NOx", "nz", 2050),
            ("truck", "NOx", "ref", 2050),
        ],
        columns=["group_id", "pollutant", "scenario", "year"],
    )
    got = list(ef_multiplier_values(ef_multipliers, cells))
    assert got == pytest.approx(
        [1.0, 1.0, 1.0 - 0.5 * 14 / 29, (1 - 0.5 * 9 / 29) * 0.8, 0.4, 0.5]
    )


def test_ef_multiplier_validation_rejects_bad_paths(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    groups = make_groups(("car", "capss_2021_calibrated", "", "EJ"))
    good = _ef_multipliers(("a", "*", "car", "NOx", 2050, 0.5)).astype(str)
    validate_ef_multipliers(good, groups)
    for bad, message in (
        (_ef_multipliers(("a", "*", "car", "NOx", 2021, 0.5)), "after"),
        (_ef_multipliers(("a", "*", "car", "NOx", 2050, -1.0)), "negative"),
        (_ef_multipliers(("a", "*", "bus", "NOx", 2050, 0.5)), "unknown emission group"),
        # float() reads these strings, so a multiplier table could carry them.
        (_ef_multipliers(("a", "*", "car", "NOx", 2050, float("nan"))), "finite"),
        (_ef_multipliers(("a", "*", "car", "NOx", 2050, float("inf"))), "finite"),
    ):
        with pytest.raises(EFGroupError, match=message):
            validate_ef_multipliers(bad.astype(str), groups)


def test_trend_preset_continues_combustion_declines_with_a_floor(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    groups = make_groups(("car", "", "", ""), ("cows", "", "", ""))
    groups["process"] = ["exhaust", "manure"]
    out_of_sample_table = pd.DataFrame(
        [
            ("car", "NOx", -0.5),
            ("car", "SOx", 0.2),
            ("cows", "NH3", -0.5),
        ],
        columns=["group_id", "pollutant", "ef_change_since_2015"],
    )
    preset = historical_trend_multipliers(out_of_sample_table, groups)
    assert set(preset["multiplier_id"]) == {"trend_car_NOx"}
    by_year = dict(zip(preset["year"], preset["multiplier"]))
    assert by_year[2030] == pytest.approx(0.5 ** (9 / 6), abs=1e-4)
    assert by_year[2050] == TREND_FLOOR


def test_proxy_groups_inherit_their_source_multipliers(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    # C10 (proxy-factors-for-new-technologies): hybrids take the car factor, so they follow
    # the car multiplier and do not stay at 1.0.
    groups = make_groups(
        ("car", "capss_2021_calibrated", "", "EJ"),
        ("hybrid", "proxy_group", "car", "EJ"),
        ("bus", "capss_2021_calibrated", "", "EJ"),
    )
    ef_multipliers = inherit_proxy_multipliers(
        _ef_multipliers(
            ("cars", "*", "car", "NOx", 2050, 0.5),
            ("hybrids", "*", "hybrid", "NOx", 2050, 0.8),
        ),
        groups,
    )
    cells = pd.DataFrame(
        [
            ("car", "NOx", "ref", 2050),
            ("hybrid", "NOx", "ref", 2050),
            ("hybrid", "SOx", "ref", 2050),
            ("bus", "NOx", "ref", 2050),
        ],
        columns=["group_id", "pollutant", "scenario", "year"],
    )
    got = list(ef_multiplier_values(ef_multipliers, cells))
    assert got == pytest.approx([0.5, 0.5 * 0.8, 1.0, 1.0])
