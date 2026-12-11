"""The packaged grouping tables validate, and a bad one is refused."""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import pytest

from nzk_emissions.config.paths import REFERENCE_DIR
from nzk_emissions.factors.expected import load_expected
from nzk_emissions.factors.multipliers import (
    EF_MULTIPLIER_COLUMNS,
    EF_MULTIPLIERS_FILENAME,
    load_ef_multipliers,
)
from nzk_emissions.factors.tables import (
    CAPSS_RULE_COLUMNS,
    GCAM_RULE_COLUMNS,
    OVERRIDE_COLUMNS,
    UNCALIBRATED_COLUMNS,
    UNIT_SCALES,
    EFGroupError,
    EFTables,
    ef_from_mass,
    load_ef_tables,
    mass_from_ef,
    validate_ef_tables,
)


@pytest.mark.parametrize("unit", sorted(UNIT_SCALES))
def test_factor_and_mass_round_trip(unit: str) -> None:
    factor = ef_from_mass(1234.0, 0.5, unit)
    assert mass_from_ef(factor, 0.5, unit) == pytest.approx(1234.0)


def test_packaged_overrides_and_ef_multipliers_validate() -> None:
    tables = load_ef_tables()
    assert list(tables.overrides.columns) == list(OVERRIDE_COLUMNS)
    ef_multipliers = load_ef_multipliers(REFERENCE_DIR / EF_MULTIPLIERS_FILENAME, tables.groups)
    assert set(ef_multipliers.columns) == set(EF_MULTIPLIER_COLUMNS)
    expected = load_expected().set_index(["group_id", "pollutant"])
    assert expected.at[("ind_comb_h2", "SOx"), "group_status"] == "not_emitted"
    assert expected.at[("ind_comb_h2", "NOx"), "group_status"] == "proxy_group"


def _tables_with(groups: pd.DataFrame) -> EFTables:
    return EFTables(
        groups=groups,
        gcam_rules=pd.DataFrame(columns=list(GCAM_RULE_COLUMNS)),
        capss_rules=pd.DataFrame(columns=list(CAPSS_RULE_COLUMNS)),
        overrides=pd.DataFrame(columns=list(OVERRIDE_COLUMNS)),
        uncalibrated=pd.DataFrame(columns=list(UNCALIBRATED_COLUMNS)),
    )


def test_a_proxy_must_share_its_source_groups_activity_unit(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    # calib-6: the proxy copies the factor unchanged, so kg/GJ read as kg/t would be silent.
    groups = make_groups(
        ("eaf", "capss_2021_calibrated", "", "Mt"),
        ("dri", "proxy_group", "eaf", "Mt"),
        ("boiler", "capss_2021_calibrated", "", "EJ"),
        ("new_kiln", "proxy_group", "boiler", "Mt"),
    )
    groups[["aggregation", "future_trajectory"]] = ["keep", "constant_2021"]
    with pytest.raises(EFGroupError, match="new_kiln: activity_unit 'Mt' differs") as error:
        validate_ef_tables(_tables_with(groups))
    assert "dri:" not in str(error.value)
