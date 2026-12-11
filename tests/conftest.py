"""Shared test setup: strict mode, where no test may skip, and small table builders.

The suite stays runnable without the untracked workspace data (the CAPSS editions, the
activity behind the CAPSS-based non-CO2 input files) or APHIAM's reader. The tests that need them
skip, and ``make test`` lists every skip with its reason. Some of those tests are the only
end-to-end guards on what ships (the non-CO2 input files, the pinned reader), so a skip must not
pass a release.

With ``NZK_EMISSIONS_STRICT_TESTS=1`` (``make test STRICT=1``) every skip fails instead, with its
reason. Run it this way in a workspace that holds those data (``NZK_EMISSIONS_HOME=<workspace>``)
before tagging a release or sending non-CO2 input files. An expected failure (``xfail``) is still
an expected failure.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
import importlib
import os
from pathlib import Path
import sys

import pandas as pd
import pytest

from nzk_emissions.factors.tables import GROUP_COLUMNS, UNCALIBRATED_COLUMNS

STRICT_ENV = "NZK_EMISSIONS_STRICT_TESTS"


def strict() -> bool:
    return os.environ.get(STRICT_ENV, "").strip().lower() not in {"", "0", "false", "no"}


def _fail(report: pytest.CollectReport | pytest.TestReport) -> None:
    reason = report.longrepr[2] if isinstance(report.longrepr, tuple) else str(report.longrepr)
    report.outcome = "failed"
    report.longrepr = f"{reason}\n(a skip fails when {STRICT_ENV}=1)"


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item: pytest.Item, call: pytest.CallInfo[None]):
    outcome = yield
    report = outcome.get_result()
    if strict() and report.skipped and not hasattr(report, "wasxfail"):
        _fail(report)


@pytest.hookimpl(hookwrapper=True)
def pytest_make_collect_report(collector: pytest.Collector):
    outcome = yield
    report = outcome.get_result()
    if strict() and report.skipped:
        _fail(report)


def pytest_report_header(config: pytest.Config) -> list[str]:
    home = os.environ.get("NZK_EMISSIONS_HOME") or "(unset: the current directory)"
    lines = [f"workspace: NZK_EMISSIONS_HOME={home}"]
    if strict():
        lines.append(f"strict: {STRICT_ENV}=1, so every skip fails")
    return lines


# ---------------------------------------------------------------- the factor tests' builders


@pytest.fixture
def make_groups() -> Callable[..., pd.DataFrame]:
    """A group table from (group_id, factor_method, proxy_source_group_id, activity_unit) rows.

    Every other column of ``gcam_kaist_ef_groups.csv`` is blank.
    """

    def build(*rows: tuple[str, str, str, str]) -> pd.DataFrame:
        frame = pd.DataFrame(
            [
                {
                    "group_id": group_id,
                    "factor_method": method,
                    "proxy_source_group_id": proxy,
                    "activity_unit": unit,
                }
                for group_id, method, proxy, unit in rows
            ]
        )
        for column in GROUP_COLUMNS:
            if column not in frame.columns:
                frame[column] = ""
        return frame

    return build


# ---------------------------------------------------------------- the non-CO2 file tests' builders

ACTIVITY_COLUMNS = [
    "scenario",
    "sector_type",
    "sector",
    "subsector",
    "technology",
    "flow",
    "flow_name",
    "unit",
    "year",
    "value",
]


def _activity(rows: list[tuple[str, ...]]) -> pd.DataFrame:
    return pd.DataFrame(
        columns=ACTIVITY_COLUMNS,
        data=[
            {
                "scenario": "ref",
                "sector_type": "supplysector",
                "sector": sector,
                "subsector": subsector,
                "technology": technology,
                "flow": flow,
                "flow_name": name,
                "unit": "EJ",
                "year": 2021,
                "value": 1.0,
            }
            for sector, subsector, technology, flow, name in rows
        ],
    )


def _technology(sector: str, subsector: str, technology: str, group: str, role: str = "activity"):
    return {
        "sector_type": "supplysector",
        "sector": sector,
        "subsector": subsector,
        "technology": technology,
        "process": "combustion",
        "rule_id": "r",
        "group_id": group,
        "role": role,
        "activity_flow": "input",
        "activity_flow_names": "regional coal",
    }


@pytest.fixture
def make_activity() -> Callable[..., pd.DataFrame]:
    """An APHIAM activity table from (sector, subsector, technology, flow, flow_name) rows."""
    return _activity


@pytest.fixture
def make_technology() -> Callable[..., dict[str, object]]:
    """One row of a technology map: a GCAM technology and the group it belongs to."""
    return _technology


# ---------------------------------------------------------------- a stand-in for the KEPCO plug-in

# One synthetic row in the plug-in's table: a coal NOx factor per MWh generated. The value is
# made up; KEPCO's real factors are in nzk-emissions-kepco.
MOCK_KEPCO_ROW = {
    "uncalibrated_id": "mock_coal_nox",
    "group_id": "pwr_coal",
    "sector": r"elec_coal \(conv pul\)",
    "subsector": ".*",
    "technology": ".*",
    "pollutant": "NOx",
    "factor": "0.1",
    "unit": "kg/MWh",
    "activity_flow": "output",
    "activity_flow_names": "*",
    "factor_method": "kepco_annual_ef",
    "source_key": "coal/conventional_steam_turbine",
    "source_year": "2021",
    "basis": "test",
    "note": "",
}


@pytest.fixture
def mock_kepco_row() -> dict[str, str]:
    """A copy of the stand-in plug-in's one row, to change in a test."""
    return dict(MOCK_KEPCO_ROW)


@pytest.fixture
def no_kepco_plugin(monkeypatch: pytest.MonkeyPatch) -> None:
    """Run the test as if nzk-emissions-kepco were not installed, even where it is.

    A ``None`` entry in ``sys.modules`` makes both ``import`` and ``find_spec`` treat the
    package as absent.
    """
    monkeypatch.setitem(sys.modules, "nzk_emissions_kepco", None)


@pytest.fixture
def kepco_plugin(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[..., Path]]:
    """Install a stand-in nzk-emissions-kepco plug-in holding ``rows`` (default: one row).

    It has the plug-in's interface: the package ``nzk_emissions_kepco`` with
    ``data/uncalibrated_power_factors.csv``, and distribution metadata with a version. It comes
    before an installed plug-in on the path, and replaces it for the test.
    """

    def install(rows: list[dict[str, str]] | None = None, version: str = "0.0.0") -> Path:
        monkeypatch.delitem(sys.modules, "nzk_emissions_kepco", raising=False)
        root = tmp_path / "plugin"
        data = root / "nzk_emissions_kepco" / "data"
        data.mkdir(parents=True)
        (root / "nzk_emissions_kepco" / "__init__.py").write_text("")
        table = pd.DataFrame(rows if rows is not None else [MOCK_KEPCO_ROW])
        table = table.reindex(columns=[c for c in UNCALIBRATED_COLUMNS if c in table.columns])
        table.to_csv(data / "uncalibrated_power_factors.csv", index=False)
        info = root / f"nzk_emissions_kepco-{version}.dist-info"
        info.mkdir()
        (info / "METADATA").write_text(
            f"Metadata-Version: 2.1\nName: nzk-emissions-kepco\nVersion: {version}\n"
        )
        monkeypatch.syspath_prepend(str(root))
        return data / "uncalibrated_power_factors.csv"

    yield install
    # Forget the stand-in, so later tests run without a plug-in again.
    sys.modules.pop("nzk_emissions_kepco", None)
    importlib.invalidate_caches()
