"""Power's factors are calibrated to CAPSS 2021 by default, or KEPCO's from the plug-in."""

from __future__ import annotations

from collections.abc import Callable
import hashlib
import importlib.metadata
from pathlib import Path

import pytest

from nzk_emissions.config.constants import POWER_FACTORS
from nzk_emissions.factors import power_factors as power_factors_module
from nzk_emissions.factors.power_factors import (
    PowerFactorError,
    load_power_factors,
    plugin_installed,
)
from nzk_emissions.factors.tables import EFGroupError, load_ef_tables

# Every test starts without a plug-in, even where the real one is installed.
pytestmark = pytest.mark.usefixtures("no_kepco_plugin")


def test_the_default_is_capss_only_and_every_run_says_which(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert POWER_FACTORS == "capss_only"
    power = load_power_factors()
    assert power.choice == "capss_only" and power.uncalibrated.empty
    err = capsys.readouterr().err
    assert "power factors: capss_only, from POWER_FACTORS in config/constants.py" in err
    assert "--power-factors kepco" in err
    assert power.provenance() == {
        "choice": "capss_only",
        "plugin": None,
        "plugin_version": None,
        "table": None,
        "table_sha256": None,
    }
    assert load_ef_tables(power_factors=power).uncalibrated.empty


def test_asking_for_kepco_without_the_plugin_is_an_error() -> None:
    with pytest.raises(PowerFactorError, match="install nzk-emissions-kepco"):
        load_power_factors("kepco")
    with pytest.raises(PowerFactorError, match="one of"):
        load_power_factors("measured")


def test_installing_the_plugin_does_not_change_the_default(
    kepco_plugin: Callable[..., Path], capsys: pytest.CaptureFixture[str]
) -> None:
    table = kepco_plugin(version="1.2.3")
    assert load_power_factors().choice == "capss_only"
    power = load_power_factors("kepco")
    assert power.choice == "kepco"
    assert "power factors: kepco, from --power-factors" in capsys.readouterr().err
    assert list(power.uncalibrated["uncalibrated_id"]) == ["mock_coal_nox"]
    assert power.provenance() == {
        "choice": "kepco",
        "plugin": "nzk-emissions-kepco",
        "plugin_version": "1.2.3",
        "table": "nzk_emissions_kepco/data/uncalibrated_power_factors.csv",
        "table_sha256": hashlib.sha256(table.read_bytes()).hexdigest(),
    }
    tables = load_ef_tables(power_factors=power)
    assert list(tables.uncalibrated["uncalibrated_id"]) == ["mock_coal_nox"]
    # capss_only leaves the plug-in's factors out even when it is installed.
    assert load_ef_tables(power_factors=load_power_factors("capss_only")).uncalibrated.empty


def test_the_setting_in_constants_picks_the_default(
    kepco_plugin: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    kepco_plugin()
    monkeypatch.setattr(power_factors_module, "POWER_FACTORS", "kepco")
    assert load_power_factors().choice == "kepco"


def test_the_plugins_table_is_checked_like_any_factor_table(
    kepco_plugin: Callable[..., Path], mock_kepco_row: dict[str, str]
) -> None:
    kepco_plugin([{**mock_kepco_row, "factor": "0"}])
    with pytest.raises(EFGroupError, match="factor must be positive"):
        load_ef_tables(power_factors=load_power_factors("kepco"))


def test_a_plugin_table_without_the_columns_is_refused(
    kepco_plugin: Callable[..., Path], mock_kepco_row: dict[str, str]
) -> None:
    kepco_plugin([{k: v for k, v in mock_kepco_row.items() if k != "basis"}])
    with pytest.raises(EFGroupError, match="lacks columns: basis"):
        load_power_factors("kepco")


def test_a_plugin_on_the_path_but_not_installed_is_refused(
    kepco_plugin: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    kepco_plugin()
    assert plugin_installed()

    def not_installed(name: str) -> str:
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", not_installed)
    with pytest.raises(PowerFactorError, match="install nzk-emissions-kepco with pip"):
        load_power_factors("kepco")
