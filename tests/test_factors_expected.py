"""The expected factor table is valid, and any changed factor fails the check."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.config.constants import CAPSS_POLLUTANTS
from nzk_emissions.config.paths import DEFAULT_CAPSS_PATH
from nzk_emissions.factors.cli import build_ef_groups
from nzk_emissions.factors.expected import (
    EXPECTED_COLUMNS,
    compare_expected,
    expected_frame,
    groups_missing_from_expected,
    load_expected,
    validate_expected,
)
from nzk_emissions.factors.tables import (
    BLANK_STATUSES,
    VALUE_STATUSES,
    EFGroupError,
    load_ef_tables,
)


def test_packaged_tables_and_expected_factors_are_consistent() -> None:
    tables = load_ef_tables()
    validate_expected(load_expected(), tables.groups)

    expected = load_expected()
    assert list(expected.columns) == list(EXPECTED_COLUMNS)
    # A missing factor stays blank with its status; it never becomes zero.
    blank = expected.loc[expected["group_status"].isin(BLANK_STATUSES)]
    assert (blank["group_ief"] == "").all()
    valued = expected.loc[expected["group_status"].isin(VALUE_STATUSES), "group_ief"].astype(float)
    assert (valued > 0).all()


def _expected_rows(group_id: str = "boiler", value: str = "0.1") -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "group_id": group_id,
                "pollutant": p,
                "group_ief": value,
                "group_status": "capss_2021_calibrated",
            }
            for p in CAPSS_POLLUTANTS
        ]
    )


def test_expected_factors_must_be_positive_or_blank_never_zero(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    groups = make_groups(("boiler", "capss_2021_calibrated", "", "EJ"))
    rows = _expected_rows()
    validate_expected(rows, groups)

    zeroed = rows.copy()
    zeroed.loc[1, "group_ief"] = "0"
    with pytest.raises(EFGroupError, match="must be positive"):
        validate_expected(zeroed, groups)

    gap = rows.copy()
    gap.loc[2, "group_status"] = "not_estimated_by_capss"
    with pytest.raises(EFGroupError, match="must stay blank"):
        validate_expected(gap, groups)
    gap.loc[2, "group_ief"] = ""
    validate_expected(gap, groups)


def _built(values: dict[str, float]) -> pd.DataFrame:
    """A factor build's group table with only the columns the expected table keeps."""
    rows = []
    for pollutant in CAPSS_POLLUTANTS:
        row = dict.fromkeys(EXPECTED_COLUMNS, "")
        row.update(
            group_id="boiler",
            pollutant=pollutant,
            group_ief=values.get(pollutant, np.nan),
            group_status="capss_2021_calibrated"
            if pollutant in values
            else "not_estimated_by_capss",
            capss_base_year_kg=1.0,
            gcam_base_year_activity=2.0,
            modeled_base_year_kg=np.nan,
        )
        rows.append(row)
    return pd.DataFrame(rows)


def test_a_changed_factor_fails_the_expected_factor_check() -> None:
    expected = expected_frame(_built({"NOx": 0.123456, "SOx": 0.5}))
    assert compare_expected(expected, _built({"NOx": 0.123456, "SOx": 0.5})) == []
    # Within the rounding the table keeps, a rebuild still matches.
    assert compare_expected(expected, _built({"NOx": 0.1234561, "SOx": 0.5})) == []
    moved = compare_expected(expected, _built({"NOx": 0.13, "SOx": 0.5}))
    assert moved == ["('boiler', 'NOx'): group_ief 0.123456 -> 0.13"]
    # A factor that disappears changes its status, and one that appears does too.
    gone = compare_expected(expected, _built({"NOx": 0.123456}))
    assert gone == ["('boiler', 'SOx'): status capss_2021_calibrated -> not_estimated_by_capss"]
    # A group the table does not list fails until the table is updated.
    other = _built({"NOx": 0.123456, "SOx": 0.5}).assign(group_id="kiln")
    both = pd.concat([_built({"NOx": 0.123456, "SOx": 0.5}), other], ignore_index=True)
    assert len(compare_expected(expected, both)) == len(CAPSS_POLLUTANTS)


def test_expected_factors_may_lack_a_whole_new_group_but_not_part_of_one(
    make_groups: Callable[..., pd.DataFrame],
) -> None:
    groups = make_groups(
        ("boiler", "capss_2021_calibrated", "", "EJ"),
        ("kiln", "capss_2021_calibrated", "", "EJ"),
    )
    rows = _expected_rows()
    validate_expected(rows, groups)
    assert groups_missing_from_expected(rows, groups) == ["kiln"]
    with pytest.raises(EFGroupError, match="disagree with the groups"):
        validate_expected(rows.iloc[1:], groups)
    with pytest.raises(EFGroupError, match="disagree with the groups"):
        validate_expected(rows, groups.iloc[1:])


def test_a_rebuild_on_the_workspace_data_gives_the_expected_factors(tmp_path: Path) -> None:
    """``make ef-groups-check`` as a test: CAPSS 2021 and the imported activity rebuild the
    expected factor table. A failure lists every factor that moved; if the change is intended,
    update ``gcam_kaist_ef_expected.csv`` in the same commit and say why."""
    from nzk_emissions.run.activity import ACTIVITY_FILENAME, DEFAULT_OUTPUT_DIR

    activity = DEFAULT_OUTPUT_DIR / ACTIVITY_FILENAME
    if not (DEFAULT_CAPSS_PATH.exists() and activity.exists()):
        pytest.skip("needs CAPSS 2021 and an imported activity table in NZK_EMISSIONS_HOME")
    # The expected table pins the base model: power on factors calibrated to CAPSS 2021 (K10).
    build_ef_groups(
        activity_path=activity,
        capss_2015_path=None,
        output_dir=tmp_path,
        power_factors="capss_only",
    )
    built = pd.read_csv(tmp_path / "gcam_kaist_ef_group_detail.csv")
    assert compare_expected(load_expected(), built) == []
