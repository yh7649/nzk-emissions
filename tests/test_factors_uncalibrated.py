from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.config.constants import (
    CAPSS_POLLUTANTS,
    MWH_PER_EJ,
)
from nzk_emissions.config.paths import DEFAULT_CAPSS_PATH
from nzk_emissions.factors.checks import pm_order_violations
from nzk_emissions.factors.expected import compare_expected, expected_frame
from nzk_emissions.factors.factor_table import calibrate
from nzk_emissions.factors.mapping import capss_group_mass, group_scenarios, load_capss
from nzk_emissions.factors.power_factors import capss_power_factors, plugin_installed
from nzk_emissions.factors.projection import project, technology_factors
from nzk_emissions.factors.tables import (
    CAPSS_RULE_COLUMNS,
    GCAM_RULE_COLUMNS,
    GROUP_COLUMNS,
    OVERRIDE_COLUMNS,
    UNCALIBRATED_COLUMNS,
    EFGroupError,
    EFTables,
    load_ef_tables,
    validate_ef_tables,
)
from nzk_emissions.run.activity import ACTIVITY_FILENAME
from nzk_emissions.run.activity import DEFAULT_OUTPUT_DIR as ACTIVITY_DIR

CAPSS_NOX = 0.3 * MWH_PER_EJ  # 1.5 x the uncalibrated factor mass of scenario "a" in 2021
CAPSS_SOX = 1.0e6
CAPSS_CO = 2.0e6  # no uncalibrated factor: a plain calibrated row


def _frame(columns: tuple[str, ...], rows: list[dict[str, str]]) -> pd.DataFrame:
    return pd.DataFrame([{c: row.get(c, "") for c in columns} for row in rows])


def _tables() -> EFTables:
    groups = _frame(
        GROUP_COLUMNS,
        [
            {
                "group_id": "pwr_gas",
                "process": "combustion",
                "activity_unit": "EJ",
                "aggregation": "collapse",
                "factor_method": "capss_2021_calibrated",
                "future_trajectory": "constant_2021",
            }
        ],
    )
    gcam_rules = _frame(
        GCAM_RULE_COLUMNS,
        [
            {
                "rule_id": "R1",
                "sector": "elec_gas.*",
                "subsector": ".*",
                "technology": ".*",
                "process": "combustion",
                "group_id": "pwr_gas",
                "role": "activity",
                "activity_flow": "input",
                "activity_flow_names": "wholesale gas",
            }
        ],
    )
    uncalibrated = _frame(
        UNCALIBRATED_COLUMNS,
        [
            {
                "uncalibrated_id": uncalibrated_id,
                "group_id": "pwr_gas",
                "sector": sector,
                "subsector": ".*",
                "technology": ".*",
                "pollutant": pollutant,
                "factor": value,
                "unit": "kg/MWh",
                "activity_flow": "output",
                "activity_flow_names": "*",
                "factor_method": "kepco_annual_ef",
                "source_year": "2021",
                "basis": "test",
            }
            for uncalibrated_id, sector, pollutant, value in (
                ("cc_nox", r"elec_gas \(CC\)", "NOx", "0.1"),
                ("steam_nox", r"elec_gas \(steam/CT\)", "NOx", "0.2"),
                ("h_nox", r"elec_gas \(H\)", "NOx", "0.05"),
                ("cc_sox", r"elec_gas \(CC\)", "SOx", "0.01"),
            )
        ],
    )
    return EFTables(
        groups=groups,
        gcam_rules=gcam_rules,
        capss_rules=pd.DataFrame(columns=list(CAPSS_RULE_COLUMNS)),
        overrides=pd.DataFrame(columns=list(OVERRIDE_COLUMNS)),
        uncalibrated=uncalibrated,
    )


def _activity(scenario: str, plants: dict[tuple[str, int], tuple[float, float]]) -> pd.DataFrame:
    """Fuel input and electricity output (EJ) per technology and year."""
    rows = []
    for (technology, year), (fuel, power) in plants.items():
        sector = f"elec_gas ({technology})"
        base = {"scenario": scenario, "sector_type": "supplysector", "sector": sector}
        base |= {"subsector": technology, "technology": technology, "unit": "EJ", "year": year}
        rows.append({**base, "flow": "input", "flow_name": "wholesale gas", "value": fuel})
        rows.append({**base, "flow": "output", "flow_name": sector, "value": power})
    return pd.DataFrame(rows)


ACTIVITY = pd.concat(
    [
        _activity(
            "a",
            {
                ("CC", 2021): (2.0, 1.0),
                ("steam/CT", 2021): (2.0, 0.5),
                ("CC", 2050): (4.0, 2.0),
                ("CC CCS", 2050): (1.0, 0.4),
                ("H", 2050): (1.0, 0.5),
            },
        ),
        _activity("b", {("CC", 2021): (4.0, 2.0), ("steam/CT", 2021): (2.0, 0.5)}),
    ],
    ignore_index=True,
)
CAPSS = pd.DataFrame(
    [
        {
            "group_id": "pwr_gas",
            **{p: 0.0 for p in CAPSS_POLLUTANTS},
            "NOx": CAPSS_NOX,
            "SOx": CAPSS_SOX,
            "CO": CAPSS_CO,
        }
    ]
)


def _row(group_factors: pd.DataFrame, pollutant: str) -> pd.Series:
    return group_factors.set_index(["group_id", "pollutant"]).loc[("pwr_gas", pollutant)]


def test_uncalibrated_factors_apply_as_reported_and_report_the_base_year_against_capss() -> None:
    grouped = group_scenarios(ACTIVITY, _tables())
    group_factors, check = calibrate(grouped, "a", _tables(), CAPSS)

    nox = _row(group_factors, "NOx")
    assert nox["group_status"] == "kepco_annual_ef"
    # The implied emission factor stays for technologies without an uncalibrated factor.
    assert nox["group_ief"] == pytest.approx(CAPSS_NOX / 4.0e9)
    # No CAPSS scale: the base year is the uncalibrated factors' own mass, reported against CAPSS.
    kepco_kg = (0.1 * 1.0 + 0.2 * 0.5) * MWH_PER_EJ
    assert nox["modeled_base_year_kg"] == pytest.approx(kepco_kg)
    nox_check = check.set_index("pollutant").loc["NOx"]
    assert nox_check["modeled_over_capss"] == pytest.approx(kepco_kg / CAPSS_NOX)
    # Steam has 2021 activity but no SOx uncalibrated factor: CC's applies with no CAPSS scaling,
    # steam keeps the implied emission factor on its fuel input.
    sox = _row(group_factors, "SOx")
    assert sox["group_status"] == "kepco_annual_ef"
    assert (
        check.set_index("pollutant").at["SOx", "technologies_without_uncalibrated_factor"]
        == "steam/CT"
    )
    assert _row(group_factors, "CO")["group_status"] == "capss_2021_calibrated"

    projection = project(
        group_factors,
        grouped.totals.loc[grouped.totals["scenario"] == "a"],
        members=grouped.members,
        uncalibrated_mass=grouped.uncalibrated_mass,
    ).set_index(["pollutant", "year"])
    assert projection.at[("NOx", 2021), "emissions_constant_ef_kg"] == pytest.approx(kepco_kg)
    assert projection.at[("SOx", 2021), "emissions_constant_ef_kg"] == pytest.approx(
        0.01 * 1.0 * MWH_PER_EJ + CAPSS_SOX / 4.0e9 * 2.0e9
    )
    assert projection.at[("CO", 2021), "emissions_constant_ef_kg"] == pytest.approx(CAPSS_CO)
    cc = 0.1 * 2.0 * MWH_PER_EJ  # KEPCO's factor, follows electricity output
    ccs = (
        nox["group_ief"] * 1.0e9
    )  # no uncalibrated factor: the group's implied factor on fuel input
    h = (
        0.05 * 0.5 * MWH_PER_EJ
    )  # new technology: its uncalibrated factor (K2, new-power-technologies-take-kepco-factors)
    assert projection.at[("NOx", 2050), "emissions_constant_ef_kg"] == pytest.approx(cc + ccs + h)


def test_each_scenario_is_calibrated_on_its_own_base_year() -> None:
    tables = _tables()
    grouped = group_scenarios(ACTIVITY, tables)
    first, _ = calibrate(grouped, "a", tables, CAPSS)
    expected = expected_frame(first)

    same, _ = calibrate(grouped, "a", tables, CAPSS, expected=expected)
    other, _ = calibrate(grouped, "b", tables, CAPSS, expected=expected)
    for group_factors, scenario in ((same, "a"), (other, "b")):
        totals = grouped.totals.loc[grouped.totals["scenario"] == scenario]
        base = project(
            group_factors,
            totals,
            members=grouped.members,
            uncalibrated_mass=grouped.uncalibrated_mass,
        ).set_index(["pollutant", "year"])
        assert base.at[("CO", 2021), "emissions_constant_ef_kg"] == pytest.approx(CAPSS_CO)

    # Against the expected factors from scenario a, b's own calibration moves every valued row.
    assert compare_expected(expected, same) == []
    moved = compare_expected(expected, other)
    assert {difference.split("'")[3] for difference in moved} == {"CO", "NOx", "SOx"}


def test_technology_factors_name_where_each_factor_comes_from() -> None:
    tables = _tables()
    grouped = group_scenarios(ACTIVITY, tables)
    group_factors, _ = calibrate(grouped, "a", tables, CAPSS)
    ef_multipliers = pd.DataFrame(
        [
            {
                "multiplier_id": "half",
                "scenario": "*",
                "group_id": "pwr_gas",
                "pollutant": "NOx",
                "year": 2050,
                "multiplier": 0.5,
            }
        ]
    )
    table = technology_factors(
        group_factors,
        grouped.technology_map,
        grouped.assigned,
        [2021, 2050],
        ef_multipliers,
        scenario="a",
    ).set_index(["technology", "pollutant", "year"])

    cc = table.loc[("CC", "NOx", 2021)]
    assert cc["factor_method"] == "kepco_annual_ef"
    assert (cc["factor"], cc["unit"], cc["driver"]) == (0.1, "kg/MWh", "output: any")
    assert table.at[("CC", "NOx", 2050), "factor"] == pytest.approx(0.05)
    ccs = table.loc[("CC CCS", "NOx", 2021)]
    assert ccs["factor_method"] == "capss_2021_calibrated"
    assert ccs["unit"] == "kg/GJ" and ccs["driver"] == "input: wholesale gas"
    assert ccs["fuel"] == "wholesale gas"
    # A pollutant CAPSS does not estimate stays blank and says why, never zero. The method
    # stays the group's: the reason is the status.
    blank = table.loc[("CC", "NH3", 2021)]
    assert pd.isna(blank["factor"]) and blank["group_status"] == "not_estimated_by_capss"
    assert blank["factor_method"] == "capss_2021_calibrated"


def test_without_uncalibrated_factors_power_takes_its_calibrated_factor_everywhere() -> None:
    # --power-factors capss_only (the default) and the capss_only variant of the
    # non-CO2 input files: no uncalibrated factor, so 2021 power equals CAPSS.
    capss = capss_power_factors()
    assert capss.uncalibrated.empty
    assert list(capss.uncalibrated.columns) == list(UNCALIBRATED_COLUMNS)
    tables = replace(_tables(), uncalibrated=capss.uncalibrated)
    grouped = group_scenarios(ACTIVITY, tables)
    assert grouped.assigned.empty and grouped.uncalibrated_mass.empty
    group_factors, check = calibrate(grouped, "a", tables, CAPSS)
    assert check.empty
    for pollutant in ("NOx", "SOx", "CO"):
        assert _row(group_factors, pollutant)["group_status"] == "capss_2021_calibrated"
    projection = project(
        group_factors,
        grouped.totals.loc[grouped.totals["scenario"] == "a"],
        members=grouped.members,
        uncalibrated_mass=grouped.uncalibrated_mass,
    ).set_index(["pollutant", "year"])
    for pollutant, capss_kg in (("NOx", CAPSS_NOX), ("SOx", CAPSS_SOX), ("CO", CAPSS_CO)):
        assert projection.at[(pollutant, 2021), "emissions_constant_ef_kg"] == pytest.approx(
            capss_kg
        )
    # 2050: the implied factor on every technology's fuel (6 EJ against 4 in 2021), the new
    # H plant included: no KEPCO factor for it either (K2).
    assert projection.at[("NOx", 2050), "emissions_constant_ef_kg"] == pytest.approx(
        CAPSS_NOX * 1.5
    )
    table = technology_factors(
        group_factors, grouped.technology_map, grouped.assigned, [2021], scenario="a"
    ).set_index(["technology", "pollutant", "year"])
    assert table.at[("CC", "NOx", 2021), "factor_method"] == "capss_2021_calibrated"


@pytest.mark.skipif(
    not (ACTIVITY_DIR / ACTIVITY_FILENAME).exists()
    or not DEFAULT_CAPSS_PATH.exists()
    or not plugin_installed(),
    reason="needs the workspace's activity table, CAPSS 2021 and the nzk-emissions-kepco plug-in",
)
def test_the_factor_step_route_without_uncalibrated_factors_puts_2021_power_on_capss() -> None:
    from nzk_emissions.factors.projection import national_projection

    capss = load_capss()
    target, _ = capss_group_mass(capss, load_ef_tables().capss_rules)
    target = target.set_index("group_id")
    with_kepco, *_ = national_projection(capss=capss, power_factors="kepco")
    capss_only, *_ = national_projection(capss=capss, power_factors="capss_only")
    power = sorted(g for g in set(capss_only["group_id"]) if g.startswith("pwr_"))
    assert power
    for projection, equal in ((capss_only, True), (with_kepco, False)):
        base = projection.loc[
            (projection["year"] == 2021) & projection["group_id"].isin(power)
        ].set_index(["scenario", "group_id", "pollutant"])["emissions_constant_ef_kg"]
        expected = [target.at[g, p] for _, g, p in base.index]
        assert np.allclose(base.to_numpy(), expected, rtol=1e-9) == equal
    # Nothing but power moves.
    keys = ["scenario", "year", "group_id", "pollutant"]
    both = with_kepco.merge(capss_only, on=keys, suffixes=("_kepco", "_capss"))
    assert len(both) == len(with_kepco) == len(capss_only)
    moved = both.loc[
        ~np.isclose(
            both["emissions_kg_kepco"], both["emissions_kg_capss"], rtol=1e-12, equal_nan=True
        )
    ]
    assert set(moved["group_id"]) <= set(power) and not moved.empty


def test_a_moved_uncalibrated_factor_fails_the_expected_factor_check() -> None:
    # group_ief of an uncalibrated row is only the implied factor of the other technologies,
    # so a changed KEPCO value shows in modeled_base_year_kg alone, but the check must still see it.
    tables = _tables()
    grouped = group_scenarios(ACTIVITY, tables)
    first, _ = calibrate(grouped, "a", tables, CAPSS)
    expected = expected_frame(first)

    tables.uncalibrated.loc[tables.uncalibrated["uncalibrated_id"] == "cc_nox", "factor"] = "0.2"
    moved = group_scenarios(ACTIVITY, tables)
    group_factors, _ = calibrate(moved, "a", tables, CAPSS, expected=expected)
    nox = _row(group_factors, "NOx")
    assert nox["group_ief"] == pytest.approx(_row(first, "NOx")["group_ief"])
    differences = compare_expected(expected, group_factors)
    assert len(differences) == 1
    assert differences[0].startswith("('pwr_gas', 'NOx'): modeled_base_year_kg")


def test_a_row_the_expected_table_does_not_list_fails_the_check() -> None:
    tables = _tables()
    grouped = group_scenarios(ACTIVITY, tables)
    first, _ = calibrate(grouped, "a", tables, CAPSS)
    partial = expected_frame(first).loc[lambda frame: frame["pollutant"] != "CO"]
    group_factors, _ = calibrate(grouped, "a", tables, CAPSS, expected=partial)
    assert compare_expected(partial, group_factors) == [
        "('pwr_gas', 'CO'): present on one side only"
    ]


def test_an_uncalibrated_factor_of_zero_is_rejected() -> None:
    tables = _tables()
    tables.uncalibrated.loc[0, "factor"] = "0"
    with pytest.raises(EFGroupError, match="factor must be positive"):
        validate_ef_tables(tables)


@pytest.mark.parametrize("value", ["nan", "inf", "-inf"])
def test_an_uncalibrated_factor_that_is_no_number_is_rejected(value: str) -> None:
    # calib-2: float('nan') <= 0 is False, so the positivity check alone let nan through.
    tables = _tables()
    tables.uncalibrated.loc[0, "factor"] = value
    with pytest.raises(EFGroupError, match="factor must be positive and finite"):
        validate_ef_tables(tables)


def test_a_missing_uncalibrated_mass_is_refused_not_zeroed() -> None:
    tables = _tables()
    grouped = group_scenarios(ACTIVITY, tables)
    group_factors, _ = calibrate(grouped, "a", tables, CAPSS)
    totals = grouped.totals.loc[grouped.totals["scenario"] == "a"]
    bad = grouped.uncalibrated_mass.copy()
    bad.loc[(bad["uncalibrated_id"] == "steam_nox") & (bad["year"] == 2021), "uncalibrated_kg"] = (
        float("nan")
    )
    with pytest.raises(EFGroupError, match="must not become zero"):
        project(group_factors, totals, members=grouped.members, uncalibrated_mass=bad)
    # A covered technology with activity in a year its uncalibrated factor mass lacks is refused too.
    uncalibrated_mass = grouped.uncalibrated_mass
    gone = uncalibrated_mass.loc[
        ~((uncalibrated_mass["uncalibrated_id"] == "cc_nox") & (uncalibrated_mass["year"] == 2050))
    ]
    with pytest.raises(EFGroupError, match="must not become zero"):
        project(group_factors, totals, members=grouped.members, uncalibrated_mass=gone)


def _pm_tables() -> EFTables:
    """pwr_gas with a PM2.5 factor from KEPCO dust and BC derived from it (K6, power-bc-from-kepco-pm25)."""
    tables = _tables()
    extra = _frame(
        UNCALIBRATED_COLUMNS,
        [
            {
                "uncalibrated_id": uncalibrated_id,
                "group_id": "pwr_gas",
                "sector": r"elec_gas \(CC\)",
                "subsector": ".*",
                "technology": ".*",
                "pollutant": pollutant,
                "factor": value,
                "unit": "kg/MWh",
                "activity_flow": "output",
                "activity_flow_names": "*",
                "factor_method": source,
                "source_key": "gas/combined_cycle",
                "source_year": "2021",
                "basis": "test",
            }
            for uncalibrated_id, pollutant, value, source in (
                ("cc_pm25", "PM2.5", "0.01", "kepco_tsp_capss_size"),
                ("cc_bc", "BC", "0.002", "kepco_pm25_capss_bc"),
            )
        ],
    )
    return EFTables(
        groups=tables.groups,
        gcam_rules=tables.gcam_rules,
        capss_rules=tables.capss_rules,
        overrides=tables.overrides,
        uncalibrated=pd.concat([tables.uncalibrated, extra], ignore_index=True),
    )


def test_bc_follows_the_kepco_pm25_it_is_part_of() -> None:
    # K6: BC on a technology with a KEPCO PM2.5 factor is that PM2.5 times CAPSS's BC/PM2.5.
    # The technologies without one keep the calibrated BC, so the group's BC/PM2.5 is CAPSS's.
    tables = _pm_tables()
    validate_ef_tables(tables)
    capss = CAPSS.assign(**{"PM2.5": 1.0e5, "BC": 2.0e4})
    grouped = group_scenarios(ACTIVITY, tables)
    group_factors, check = calibrate(grouped, "a", tables, capss)
    bc, pm25 = _row(group_factors, "BC"), _row(group_factors, "PM2.5")
    # Its own status: a different method from the PM10/TSP and PM2.5/TSP ratios (K4,
    # power-pm-from-kepco-tsp).
    assert (bc["group_status"], pm25["group_status"]) == (
        "kepco_pm25_capss_bc",
        "kepco_tsp_capss_size",
    )
    assert bc["modeled_base_year_kg"] == pytest.approx(0.2 * pm25["modeled_base_year_kg"])
    assert pm_order_violations(group_factors) == []
    assert check.set_index("pollutant").at["BC", "uncalibrated_ids"] == "cc_bc"
    table = technology_factors(
        group_factors, grouped.technology_map, grouped.assigned, [2021], scenario="a"
    ).set_index(["technology", "pollutant", "year"])
    assert table.at[("CC", "BC", 2021), "factor_method"] == "kepco_pm25_capss_bc"
    assert table.at[("steam/CT", "BC", 2021), "factor_method"] == "capss_2021_calibrated"


def test_bc_beside_a_kepco_pm25_without_its_own_factor_is_flagged() -> None:
    # Before K6, BC stayed on the implied emission factor and could exceed the KEPCO PM2.5.
    tables = _pm_tables()
    tables.uncalibrated.drop(
        tables.uncalibrated.index[tables.uncalibrated["uncalibrated_id"] == "cc_bc"], inplace=True
    )
    tables.uncalibrated.loc[tables.uncalibrated["uncalibrated_id"] == "cc_pm25", "factor"] = (
        "0.00001"
    )
    capss = CAPSS.assign(**{"PM2.5": 1.0e5, "BC": 9.0e4})
    grouped = group_scenarios(ACTIVITY, tables)
    group_factors, _ = calibrate(grouped, "a", tables, capss)
    assert _row(group_factors, "BC")["group_status"] == "capss_2021_calibrated"
    assert any(v.startswith("pwr_gas: BC") for v in pm_order_violations(group_factors))


def test_a_derived_source_gives_only_its_own_species() -> None:
    tables = _pm_tables()
    tables.uncalibrated.loc[tables.uncalibrated["uncalibrated_id"] == "cc_bc", "pollutant"] = (
        "PM10"
    )
    with pytest.raises(EFGroupError, match="gives only"):
        validate_ef_tables(tables)


def test_a_scenario_without_the_base_year_cannot_be_calibrated() -> None:
    late = ACTIVITY.loc[ACTIVITY["year"] != 2021].assign(scenario="late")
    grouped = group_scenarios(late, _tables())
    with pytest.raises(EFGroupError, match="no 2021 activity"):
        calibrate(grouped, "late", _tables(), CAPSS)
