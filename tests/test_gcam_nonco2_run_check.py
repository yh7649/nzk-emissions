"""The check of a GCAM run against the non-CO2 files (gcam_nonco2/run_check/)."""

from __future__ import annotations

import json
from pathlib import Path
import sys
import types

import pandas as pd
import pytest

from nzk_emissions.config.constants import CALIBRATION_YEARS
from nzk_emissions.gcam_nonco2 import gcam_emission_objects, settings
from nzk_emissions.gcam_nonco2 import versions as nonco2_versions
from nzk_emissions.gcam_nonco2.run_check import cli as check_cli
from nzk_emissions.gcam_nonco2.run_check import compare as run_compare
from nzk_emissions.gcam_nonco2.run_check import configuration as run_configuration
from nzk_emissions.gcam_nonco2.run_check import read as run_read

COAL = ("electricity", "coal", "coal (conv pul)")
GAS_CC = ("electricity", "gas", "gas (CC)")
SHIP = ("trn_shipping_intl", "International Ship", "Liquids")
PORK = ("Pork", "Mixed", "FeedCrops")


def _input_emissions(rows):
    return pd.DataFrame(
        [
            {
                "sector": s,
                "subsector": u,
                "technology": t,
                "species": sp,
                "year": y,
                "value": v,
                "extension": ext,
            }
            for s, u, t, sp, y, v, ext in rows
        ]
    )


def _kept(rows):
    return pd.DataFrame(
        [
            {
                "sector": s,
                "subsector": u,
                "technology": t,
                "species": sp,
                "year": y,
                "gcam_tg": v,
            }
            for s, u, t, sp, y, v in rows
        ],
        columns=["sector", "subsector", "technology", "species", "year", "gcam_tg"],
    )


def _run(rows, scenario="ref", unit="Tg"):
    return pd.DataFrame(
        [
            {
                "scenario": scenario,
                "sector_type": "supplysector",
                "sector": s,
                "subsector": u,
                "technology": t,
                "species": sp,
                "unit": unit,
                "year": y,
                "value": v,
            }
            for s, u, t, sp, y, v in rows
        ]
    )


# --------------------------------------------------------------------------- calibration years


def test_each_written_entry_gets_a_status() -> None:
    input_emissions = _input_emissions(
        [
            (*COAL, "SO2_2", 2021, 0.0268, False),
            (*GAS_CC, "NOx", 2021, 0.0126, False),
            ("trn_freight", "Domestic Ship", "Liquids", "NOx", 2021, 0.0062, False),
            ("Corn", "Corn_Korea", "Corn_Korea_IRR_hi", "BC_AGR", 2021, 5e-11, False),
            ("refining", "oil refining", "oil refining", "NH3", 2021, 0.0, False),
        ]
    )
    run = _run(
        [
            (*COAL, "SO2_2", 2021, 0.0268000001),
            (*GAS_CC, "NOx", 2021, 0.0200),
        ]
    )
    status = run_compare.compare_input_emissions(input_emissions, run).set_index("species")[
        "status"
    ]
    assert status["SO2_2"] == "matches"
    assert status["NOx"].tolist() == ["differs", "missing"]
    assert status["BC_AGR"] == "below_report_floor"
    assert status["NH3"] == "zero_written"


def test_a_written_zero_the_run_still_reports_is_a_problem() -> None:
    """The N7 (later-undecided-year-zeroed) zeros: a zero GCAM never took leaves the earlier factor in the run."""
    feedstocks = ("chemical feedstocks", "refined liquids", "refined liquids")
    input_emissions = _input_emissions(
        [
            (*feedstocks, "NH3", 2010, 0.002, False),
            (*feedstocks, "NH3", 2015, 0.0, False),
            (*feedstocks, "NH3", 2021, 0.0, False),
        ]
    )
    run = _run(
        [
            (*feedstocks, "NH3", 2010, 0.002),
            (*feedstocks, "NH3", 2015, 0.0029),  # the zero did not take
            (*feedstocks, "NH3", 2021, 0.0),  # reported as zero: fine
        ]
    )
    comparison = run_compare.compare_input_emissions(input_emissions, run)
    assert comparison.set_index("year")["status"].to_dict() == {
        2010: "matches",
        2015: "zero_not_taken",
        2021: "zero_written",
    }
    extra = run_compare.not_in_file(input_emissions, input_emissions.iloc[:0], run)
    assert extra.empty  # a zero entry covers the key, and the comparison is where it shows
    summary = check_cli.summarize(comparison, extra, None)
    assert summary["zero_not_taken"] == 1
    assert summary["zero_not_taken_emission_objects"] == [
        "chemical feedstocks / refined liquids / refined liquids"
    ]
    assert summary["problems"] == 1


def test_kept_gcam_input_emissions_are_compared_with_the_run() -> None:
    kept = _kept(
        [
            (*PORK, "NMVOC_AGR", 2021, 0.0168),
            (*PORK, "NOx_AGR", 2021, 0.003),
            (*PORK, "BC", 2021, 0.001),
            (*PORK, "CO", 2021, 5e-11),
        ]
    )
    run = _run(
        [
            (*PORK, "NMVOC_AGR", 2021, 0.0168000001),
            (*PORK, "NOx_AGR", 2021, 0.009),  # tripled
        ]
    )
    compared = run_compare.compare_kept(kept, run).set_index("species")["status"]
    assert compared.to_dict() == {
        "NMVOC_AGR": "matches",
        "NOx_AGR": "differs",
        "BC": "missing",
        "CO": "below_report_floor",
    }
    input_emissions = _input_emissions([(*COAL, "SO2_2", 2021, 0.0268, False)])
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(
            input_emissions, _run([(*COAL, "SO2_2", 2021, 0.0268)])
        ),
        run_compare.not_in_file(input_emissions, kept, run),
        None,
        kept=run_compare.compare_kept(kept, run),
    )
    assert (summary["kept_differs"], summary["kept_missing"]) == (1, 1)
    assert summary["problems"] == 2


def test_a_gcam_value_the_file_should_have_replaced_is_reported() -> None:
    input_emissions = _input_emissions(
        [("chemical feedstocks", "refined liquids", "refined liquids", "NH3", 2010, 0.002, False)]
    )
    kept = pd.DataFrame(
        columns=["sector", "subsector", "technology", "species", "year", "gcam_tg"]
    )
    run = _run(
        [
            ("chemical feedstocks", "refined liquids", "refined liquids", "NH3", 2010, 0.002),
            ("chemical feedstocks", "refined liquids", "refined liquids", "NH3", 2021, 0.003),
            # a species of no CAPSS pollutant is not the file's business
            ("chemical feedstocks", "refined liquids", "refined liquids", "CH4", 2021, 0.1),
        ]
    )
    extra = run_compare.not_in_file(input_emissions, kept, run)
    assert extra[["species", "year"]].values.tolist() == [["NH3", 2021]]


def test_values_no_written_or_kept_entry_covers_are_found_on_every_emission_object() -> None:
    input_emissions = _input_emissions([(*COAL, "SO2_2", 2021, 0.0268, False)])
    kept = _kept([(*PORK, "NMVOC_AGR", 2021, 0.0168)])
    run = _run(
        [
            (*COAL, "SO2_2", 2021, 0.0268),
            (
                *COAL,
                "BC",
                2021,
                0.0001,
            ),  # a species the file does not write, on a written technology
            (*PORK, "NMVOC_AGR", 2021, 0.0168),
            (*PORK, "NMVOC_AGR", 2015, 0.0150),  # a kept technology, a year neither list covers
            ("mystery", "mystery", "mystery", "NOx_AWB", 2021, 0.002),  # a technology nobody names
            ("mystery", "mystery", "mystery", "OC", 2021, 0.002),  # OC: CAPSS has none
        ]
    )
    extra = run_compare.not_in_file(input_emissions, kept, run)
    assert sorted(zip(extra["species"], extra["emission_object_in"])) == [
        ("BC", "written"),
        ("NMVOC_AGR", "kept"),
    ]
    others = run_compare.unexpected(input_emissions, kept, run)
    assert others[["technology", "species", "year"]].values.tolist() == [
        ["mystery", "NOx_AWB", 2021]
    ]
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(input_emissions, run),
        extra,
        None,
        other_emission_objects=others,
    )
    assert summary["unexpected"] == 1
    assert summary["problems"] == 3


def test_totals_count_every_species_the_build_touches_and_gate_the_result() -> None:
    input_emissions = _input_emissions(
        [
            (*COAL, "NH3", 2021, 0.002, False),
            ("Corn", "Corn_Korea", "Corn_Korea_IRR_hi", "NH3_AGR", 2021, 0.2, False),
            ("Corn", "Corn_Korea", "Corn_Korea_IRR_hi", "BC_AGR", 2021, 5e-11, False),
        ]
    )
    kept = _kept(
        [
            (*PORK, "NMVOC_AGR", 2021, 0.054),  # kept only: never written
            ("Rice", "Rice_Korea", "Rice_Korea_IRR_hi", "NH3_AWB", 2021, 0.0003),
        ]
    )
    run = _run(
        [
            (*COAL, "NH3", 2021, 0.002),
            ("Corn", "Corn_Korea", "Corn_Korea_IRR_hi", "NH3_AGR", 2021, 0.2),
            (*PORK, "NMVOC_AGR", 2021, 0.054),
            ("Rice", "Rice_Korea", "Rice_Korea_IRR_hi", "NH3_AWB", 2021, 0.0003),
            (*PORK, "CH4", 2021, 9.0),  # not a CAPSS pollutant
        ]
    )
    national = run_compare.totals(input_emissions, kept, run).set_index("species")
    assert national.at["NMVOC_AGR", "gcam_tg"] == pytest.approx(0.054)
    assert national.at["NMVOC_AGR", "gcam_over_expected"] == pytest.approx(1.0)
    assert "CH4" not in national.index
    # the sliver under the reporting floor is allowed for, not a problem
    assert national.at["BC_AGR", "gcam_tg"] == 0.0
    assert not national["off"].any()

    checks = pd.DataFrame(
        {
            "year": [2021],
            "pollutant": ["NH3"],
            "species": ["NH3"],
            "reported": [True],
            "capss_total_kg": [0.2023e9],
            "gcam_after_kg": [0.2023e9],
        }
    )
    by_pollutant = run_compare.pollutant_totals(
        run_compare.totals(input_emissions, kept, run), checks
    ).set_index("pollutant")
    # NH3, NH3_AGR and NH3_AWB together against CAPSS's NH3, not NH3 alone
    assert by_pollutant.at["NH3", "gcam_tg"] == pytest.approx(0.2023)
    assert by_pollutant.at["NH3", "gcam_over_capss"] == pytest.approx(1.0)

    doubled = run.copy()
    doubled.loc[doubled["species"] == "NMVOC_AGR", "value"] *= 1.1
    off = run_compare.totals(input_emissions, kept, doubled)
    assert off.loc[off["off"], "species"].tolist() == ["NMVOC_AGR"]
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(input_emissions, doubled),
        run_compare.not_in_file(input_emissions, kept, doubled),
        None,
        national=off,
    )
    assert summary["totals_off"] == ["NMVOC_AGR 2021: run 0.0594 Tg, expected 0.054"]
    assert summary["problems"] == 1


def test_oc_which_has_no_capss_pollutant_is_checked_where_the_build_writes_or_keeps_it() -> None:
    # N17 (bc-and-oc-within-pm25) writes OC where it caps it, and the build keeps GCAM's OC everywhere else.
    input_emissions = _input_emissions([(*COAL, "OC", 2021, 0.001, False)])
    kept = _kept([(*GAS_CC, "OC", 2021, 0.002)])
    run = _run(
        [(*COAL, "OC", 2021, 0.001), (*GAS_CC, "OC", 2021, 0.002), (*SHIP, "OC", 2021, 0.5)]
    )
    national = run_compare.totals(input_emissions, kept, run).set_index("species")
    assert national.at["OC", "pollutant"] == "OC"
    # the ship's OC is on a technology neither list names: it counts in the run total and is
    # unexpected
    assert national.at["OC", "gcam_tg"] == pytest.approx(0.503)
    assert bool(national.at["OC", "off"])
    assert run_compare.unexpected(input_emissions, kept, run)["species"].tolist() == ["OC"]
    without_ship = run.loc[run["sector"] != SHIP[0]]
    assert not run_compare.totals(input_emissions, kept, without_ship)["off"].any()


# --------------------------------------------------------------------------- reading the run


def _write(frame: pd.DataFrame, path: Path) -> Path:
    frame.to_csv(path, index=False)
    return path


def _full_run(scenario="ref", unit="Tg", years=CALIBRATION_YEARS):
    return _run([(*COAL, "SO2_2", y, 0.0268) for y in years], scenario=scenario, unit=unit)


def test_an_emissions_table_needs_aphiams_columns(tmp_path: Path) -> None:
    table = tmp_path / "ref.emissions.csv"
    pd.DataFrame({"sector": ["electricity"], "value": [1.0]}).to_csv(table, index=False)
    with pytest.raises(run_read.CheckError):
        run_read.read_run(table)


def test_a_run_with_nothing_to_compare_fails_loudly(tmp_path: Path) -> None:
    empty = _write(_full_run().iloc[0:0], tmp_path / "empty.csv")
    with pytest.raises(run_read.CheckError, match="nothing to compare"):
        run_read.read_run(empty)
    relabeled = _write(_full_run(unit="Tg/yr"), tmp_path / "unit.csv")
    with pytest.raises(run_read.CheckError, match="nothing to compare"):
        run_read.read_run(relabeled)
    short = _write(_full_run(years=(2005, 2010, 2015)), tmp_path / "short.csv")
    with pytest.raises(run_read.CheckError, match=r"\[2021\]"):
        run_read.read_run(short)
    with pytest.raises(run_read.CheckError, match="does not exist"):
        run_read.read_run(tmp_path / "nowhere")


def test_scenario_filters_an_emissions_table(tmp_path: Path) -> None:
    both = pd.concat([_full_run("ref"), _full_run("nz")], ignore_index=True)
    table = _write(both, tmp_path / "runs.csv")
    assert set(run_read.read_run(table, scenario="nz")["scenario"]) == {"nz"}
    assert set(run_read.read_run(table)["scenario"]) == {"ref", "nz"}
    with pytest.raises(run_read.CheckError, match="no scenario 'NZK_typo'"):
        run_read.read_run(table, scenario="NZK_typo")
    with pytest.raises(run_read.CheckError, match="--date"):
        run_read.read_run(table, date="2026-11-11T00:00:00")


def test_the_run_keeps_the_periods_after_2021(tmp_path: Path) -> None:
    rows = _full_run(years=(*CALIBRATION_YEARS, 2050, 2100))
    co2 = _run([(*COAL, "CO2", 2050, 10.0)], unit="MTC")
    table = _write(pd.concat([rows, co2], ignore_index=True), tmp_path / "ref.csv")
    run = run_read.read_run(table)
    assert sorted(set(run["year"])) == [*CALIBRATION_YEARS, 2050, 2100]
    assert "MTC" in set(run["unit"])


def _fake_reader(monkeypatch: pytest.MonkeyPatch, **functions) -> None:
    activity = types.ModuleType("aphiam.gcam.activity")
    for name, function in functions.items():
        setattr(activity, name, function)
    package = types.ModuleType("aphiam")
    gcam = types.ModuleType("aphiam.gcam")
    gcam.activity = activity
    package.gcam = gcam
    monkeypatch.setitem(sys.modules, "aphiam", package)
    monkeypatch.setitem(sys.modules, "aphiam.gcam", gcam)
    monkeypatch.setitem(sys.modules, "aphiam.gcam.activity", activity)


def test_two_runs_of_one_scenario_in_a_database_are_never_added(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "database_basexdb"
    database.mkdir()
    runs = [("Reference", "2026-11-10T09:00:00"), ("Reference", "2026-11-11T09:00:00")]

    def query(path, *, label, scenario_name, scenario_date, region, years):
        return _full_run(scenario=label).assign(value=0.0268)

    _fake_reader(monkeypatch, list_basex_scenarios=lambda path: runs, query_emissions_basex=query)
    with pytest.raises(run_read.CheckError, match="more than one run"):
        run_read.read_run(database)
    with pytest.raises(run_read.CheckError, match="more than one run"):
        run_read.read_run(database, scenario="Reference")
    one = run_read.read_run(database, scenario="Reference", date="2026-11-11T09:00:00")
    assert len(one) == len(CALIBRATION_YEARS)


def test_an_aphiam_reader_without_the_emissions_functions_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    database = tmp_path / "database_basexdb"
    database.mkdir()
    _fake_reader(monkeypatch, list_basex_scenarios=lambda path: [("ref", "")])
    with pytest.raises(run_read.CheckError, match="lacks \\['query_emissions_basex'\\]"):
        run_read.read_run(database)
    scenario = tmp_path / "ref.xml"
    scenario.write_text("<scenario/>")
    with pytest.raises(run_read.CheckError, match="read_emissions_xml"):
        run_read.read_run(scenario)


# --------------------------------------------------------------------------- after 2021


def test_read_in_override_and_read_in_coefficients_must_show_where_their_technology_runs() -> None:
    read_in_overrides = pd.DataFrame(
        [
            {"sector": s, "subsector": u, "technology": t, "species": sp, "year": y, "value": v}
            for (s, u, t), sp in ((SHIP, "SO2_2"), (GAS_CC, "BC"), (GAS_CC, "NOx"))
            for y, v in ((2025, 0.018), (2030, 0.018))
        ]
    )
    coefficients = pd.DataFrame(
        [
            {
                "sector": "electricity",
                "subsector": "biomass",
                "technology": "biomass (IGCC)",
                "species": "NH3",
                "coefficient": 0.024,
                "value": 0.024,
            },
            {
                "sector": "electricity",
                "subsector": "coal",
                "technology": "coal (IGCC CCS)",
                "species": "NOx",
                "coefficient": 0.1,
                "value": 0.1,
            },
        ]
    )
    run = pd.concat(
        [
            _run([(*SHIP, "SO2_2", 2025, 0.0075), (*SHIP, "SO2_2", 2030, 0.0069)]),
            _run([(*GAS_CC, "NOx", 2025, 0.004)]),  # gas (CC) runs, but its BC is gone
            _run([("electricity", "biomass", "biomass (IGCC)", "CO2", 2030, 0.1)], unit="MTC"),
        ],
        ignore_index=True,
    )
    future = run_compare.future_presence(read_in_overrides, coefficients, run)
    status = future.set_index(["kind", "technology", "species"])["status"].to_dict()
    assert status == {
        ("read_in_override", "Liquids", "SO2_2"): "reported",
        ("read_in_override", "gas (CC)", "BC"): "not_reported",
        ("read_in_override", "gas (CC)", "NOx"): "reported",
        ("read_in", "biomass (IGCC)", "NH3"): "not_reported",
        ("read_in", "coal (IGCC CCS)", "NOx"): "technology_not_running",
    }
    input_emissions = _input_emissions([(*COAL, "SO2_2", 2021, 0.0268, False)])
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(
            input_emissions, _run([(*COAL, "SO2_2", 2021, 0.0268)])
        ),
        run_compare.not_in_file(input_emissions, input_emissions.iloc[:0], run),
        None,
        future=future,
        future_periods=[2025, 2030],
    )
    assert summary["after_2021"]["read_in_override_not_reported"] == 1
    assert summary["after_2021"]["read_in_not_reported"] == 1
    assert "not compared with the written coefficients" in summary["after_2021"]["note"]
    assert summary["problems"] == 2


def test_a_later_period_equal_to_the_run_without_files_is_a_problem() -> None:
    """The way N22 (read-in-overrides-for-future-coefficients) was found: GCAM's own read-in replaced the 2021 coefficient."""
    input_emissions = _input_emissions(
        [
            (*SHIP, "SO2_2", 2021, 0.0076, False),
            (*GAS_CC, "NOx", 2021, 0.0126, False),
            (*COAL, "SO2_2", 2021, 0.0268, False),  # the same as GCAM's own: nothing to see
        ]
    )
    with_files = _run(
        [
            (*SHIP, "SO2_2", 2021, 0.0076),
            (*SHIP, "SO2_2", 2025, 0.0649),
            (*GAS_CC, "NOx", 2021, 0.0126),
            (*GAS_CC, "NOx", 2025, 0.0060),
            (*COAL, "SO2_2", 2021, 0.0268),
            (*COAL, "SO2_2", 2025, 0.0200),
        ]
    )
    run_without_files = _run(
        [
            (*SHIP, "SO2_2", 2021, 0.0700),
            (*SHIP, "SO2_2", 2025, 0.0649),
            (*GAS_CC, "NOx", 2021, 0.0214),
            (*GAS_CC, "NOx", 2025, 0.0100),
            (*COAL, "SO2_2", 2021, 0.0268),
            (*COAL, "SO2_2", 2025, 0.0200),
        ]
    )
    compared = run_compare.future_vs_run_without_files(
        input_emissions, with_files, run_without_files
    )
    assert compared.set_index("technology")["same_as_run_without_files"].to_dict() == {
        "Liquids": True,
        "gas (CC)": False,
    }
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(input_emissions, with_files),
        run_compare.not_in_file(input_emissions, input_emissions.iloc[:0], with_files),
        None,
        run_without_files=compared,
    )
    assert summary["after_2021"]["same_as_run_without_files"] == 1
    assert summary["problems"] == 1


# --------------------------------------------------------------------------- configuration


def test_the_nonco2_files_must_load_after_the_global_files(tmp_path: Path) -> None:
    config = tmp_path / "configuration.xml"
    config.write_text(
        "<Configuration><ScenarioComponents>"
        "<Value name='a'>../input/gcamdata/xml/all_energy_emissions.xml</Value>"
        "<Value name='b'>../input/Korea/korea_nonco2_capss.xml</Value>"
        "<Value name='c'>../input/gcamdata/xml/ssp2_emissions_factors.xml</Value>"
        "</ScenarioComponents></Configuration>"
    )
    order = run_configuration.load_order(config)
    core = order.loc[order["nonco2_file"] == "korea_nonco2_capss.xml"].set_index("global_file")
    assert bool(core.at["all_energy_emissions.xml", "nonco2_file_loads_after"])
    assert not bool(core.at["ssp2_emissions_factors.xml", "nonco2_file_loads_after"])
    assert bool(core.at["ssp2_emissions_factors.xml", "ssp_ef_pathway_files"])
    input_emissions = _input_emissions([(*COAL, "SO2_2", 2021, 0.0268, False)])
    run = _run([(*COAL, "SO2_2", 2021, 0.0268)])
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(input_emissions, run),
        run_compare.not_in_file(input_emissions, input_emissions.iloc[:0], run),
        order,
    )
    assert summary["core_loads_before"] == ["ssp2_emissions_factors.xml"]
    assert summary["problems"] == 1


def test_windows_paths_in_a_configuration_are_read(tmp_path: Path) -> None:
    config = tmp_path / "exe" / "configuration.xml"
    config.parent.mkdir()
    config.write_text(
        "<Configuration><ScenarioComponents>"
        "<Value name='a'>..\\input\\gcamdata\\xml\\all_energy_emissions.xml</Value>"
        "<Value name='b'>..\\input\\Korea\\korea_nonco2_capss.xml</Value>"
        "</ScenarioComponents></Configuration>"
    )
    configuration = run_configuration.read_configuration(config)
    assert configuration.files["name"].tolist() == [
        "all_energy_emissions.xml",
        "korea_nonco2_capss.xml",
    ]
    assert Path(configuration.files.at[1, "resolved"]) == (
        tmp_path / "input" / "Korea" / "korea_nonco2_capss.xml"
    )
    order = run_configuration.load_order(configuration)
    core = order.loc[order["nonco2_file"] == settings.CORE_XML]
    assert core["nonco2_file_loads_after"].tolist() == [True]


def _batch_config(tmp_path: Path, batch_file: str) -> Path:
    exe = tmp_path / "exe"
    exe.mkdir(exist_ok=True)
    config = exe / "configuration.xml"
    config.write_text(
        "<Configuration>"
        f"<Files><Value name='BatchFileName'>{batch_file}</Value></Files>"
        "<ScenarioComponents>"
        "<Value name='a'>../input/gcamdata/xml/all_energy_emissions.xml</Value>"
        "<Value name='b'>../input/Korea/korea_nonco2_capss.xml</Value>"
        "</ScenarioComponents>"
        "<Bools><Value name='BatchMode'>1</Value></Bools>"
        "</Configuration>"
    )
    return config


def test_a_batch_file_loads_after_the_configuration(tmp_path: Path) -> None:
    config = _batch_config(tmp_path, "../input/extra/batch_SSP_REF.xml")
    batch = tmp_path / "input" / "extra" / "batch_SSP_REF.xml"
    batch.parent.mkdir(parents=True)
    batch.write_text(
        "<BatchRunner><ComponentSet name='emissions'><FileSet name='SSP2'>"
        "<Value name='ef'>../input/gcamdata/xml/ssp2_emissions_factors.xml</Value>"
        "</FileSet></ComponentSet></BatchRunner>"
    )
    configuration = run_configuration.read_configuration(config)
    assert configuration.batch_mode
    assert configuration.files["source"].tolist()[-1] == "batch emissions/SSP2"
    order = run_configuration.load_order(configuration)
    input_emissions = _input_emissions([(*COAL, "SO2_2", 2021, 0.0268, False)])
    run = _run([(*COAL, "SO2_2", 2021, 0.0268)])
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(input_emissions, run),
        run_compare.not_in_file(input_emissions, input_emissions.iloc[:0], run),
        order,
        configuration=configuration,
    )
    assert summary["core_loads_before"] == ["ssp2_emissions_factors.xml"]
    assert summary["batch_mode"] is True
    assert summary["problems"] == 1


def test_a_batch_file_that_cannot_be_read_is_a_problem(tmp_path: Path) -> None:
    configuration = run_configuration.read_configuration(
        _batch_config(tmp_path, "../input/extra/none.xml")
    )
    assert "--gcam-dir" in configuration.batch_error
    input_emissions = _input_emissions([(*COAL, "SO2_2", 2021, 0.0268, False)])
    run = _run([(*COAL, "SO2_2", 2021, 0.0268)])
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(input_emissions, run),
        run_compare.not_in_file(input_emissions, input_emissions.iloc[:0], run),
        run_configuration.load_order(configuration),
        configuration=configuration,
    )
    assert summary["problems"] == 1


def test_a_configuration_without_global_files_is_a_problem(tmp_path: Path) -> None:
    config = tmp_path / "configuration.xml"
    config.write_text(
        "<Configuration><ScenarioComponents>"
        "<Value name='b'>../input/Korea/korea_nonco2_capss.xml</Value>"
        "</ScenarioComponents></Configuration>"
    )
    input_emissions = _input_emissions([(*COAL, "SO2_2", 2021, 0.0268, False)])
    run = _run([(*COAL, "SO2_2", 2021, 0.0268)])
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(input_emissions, run),
        run_compare.not_in_file(input_emissions, input_emissions.iloc[:0], run),
        run_configuration.load_order(config),
    )
    assert summary["configuration_problems"]
    assert summary["problems"] == 1


def test_a_pm_file_the_run_loaded_but_did_not_take_is_a_problem(tmp_path: Path) -> None:
    config = tmp_path / "configuration.xml"
    config.write_text(
        "<Configuration><ScenarioComponents>"
        "<Value name='a'>../input/gcamdata/xml/all_energy_emissions.xml</Value>"
        "<Value name='b'>../input/Korea/korea_nonco2_capss.xml</Value>"
        "<Value name='c'>../input/Korea/korea_nonco2_capss_pm.xml</Value>"
        "</ScenarioComponents></Configuration>"
    )
    configuration = run_configuration.read_configuration(config)
    input_emissions = _input_emissions(
        [(*COAL, "SO2_2", 2021, 0.0268, False), (*COAL, "PM2.5", 2021, 0.001, True)]
    )
    run = _run([(*COAL, "SO2_2", 2021, 0.0268)])
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(input_emissions, run),
        run_compare.not_in_file(input_emissions, input_emissions.iloc[:0], run),
        run_configuration.load_order(configuration),
        configuration=configuration,
    )
    assert not summary["pm_file_loaded"]
    assert summary["configuration_problems"] == [
        "the configuration loads korea_nonco2_capss_pm.xml but the run reports none of its entries"
    ]
    assert summary["problems"] == 1


def _nonco2_file(path: Path, body: str) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n<!--\nversion header\n-->\n' + body,
        encoding="utf-8",
    )
    return nonco2_versions.body_sha256(body)


def test_the_version_the_run_loaded_is_named_and_compared(tmp_path: Path) -> None:
    old_core = _nonco2_file(tmp_path / "old" / settings.CORE_XML, "<scenario>old</scenario>\n")
    new_core = nonco2_versions.body_sha256("<scenario>new</scenario>\n")
    pm = _nonco2_file(
        tmp_path / "input" / "Korea" / settings.EXTENSION_XML, "<scenario>pm</scenario>\n"
    )
    versions = pd.DataFrame(
        {
            "version": ["0.3.0", "0.4.0"],
            "variant": ["capss_only", "capss_only"],
            "core_sha256": [old_core, new_core],
            "extension_sha256": [pm, pm + "x"],
        }
    )
    # the run loaded 0.3.0's core file and the PM file, but the tables compared are 0.4.0
    _nonco2_file(tmp_path / "input" / "Korea" / settings.CORE_XML, "<scenario>old</scenario>\n")
    config = tmp_path / "exe" / "configuration.xml"
    config.parent.mkdir()
    config.write_text(
        "<Configuration><ScenarioComponents>"
        "<Value name='a'>../input/gcamdata/xml/all_energy_emissions.xml</Value>"
        "<Value name='b'>..\\input\\Korea\\korea_nonco2_capss.xml</Value>"
        "<Value name='c'>../input/Korea/korea_nonco2_capss_pm.xml</Value>"
        "<Value name='d'>../input/Korea/missing/korea_nonco2_capss_pm.xml</Value>"
        "</ScenarioComponents></Configuration>"
    )
    metadata = {"version": {"version": "0.4.0", "core_sha256": new_core, "extension_sha256": pm}}
    configuration = run_configuration.read_configuration(config)
    loaded = run_configuration.loaded_versions(
        configuration, metadata, versions=versions
    ).set_index("file")
    assert loaded.at[settings.CORE_XML, "loaded_version"] == "0.3.0"
    assert loaded.at[settings.CORE_XML, "compared_version"] == "0.4.0"
    assert loaded.at[settings.CORE_XML, "status"] == "different"
    # the last PM entry is the one GCAM keeps, and it is not there
    assert loaded.at[settings.EXTENSION_XML, "status"] == "not_found"
    input_emissions = _input_emissions([(*COAL, "SO2_2", 2021, 0.0268, False)])
    run = _run([(*COAL, "SO2_2", 2021, 0.0268)])
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(input_emissions, run),
        run_compare.not_in_file(input_emissions, input_emissions.iloc[:0], run),
        run_configuration.load_order(configuration),
        configuration=configuration,
        versions=run_configuration.loaded_versions(configuration, metadata, versions=versions),
    )
    assert summary["loaded_versions"][settings.CORE_XML] == {
        "loaded": "0.3.0",
        "compared": "0.4.0",
        "status": "different",
    }
    assert summary["problems"] == 2


def _variant_config(tmp_path: Path, *names: str) -> Path:
    config = tmp_path / "exe" / "configuration.xml"
    config.parent.mkdir(parents=True, exist_ok=True)
    values = "".join(f"<Value name='t{i}'>../input/Korea/{n}</Value>" for i, n in enumerate(names))
    config.write_text(
        "<Configuration><ScenarioComponents>"
        "<Value name='a'>../input/gcamdata/xml/all_energy_emissions.xml</Value>"
        f"{values}</ScenarioComponents></Configuration>"
    )
    return config


def test_a_run_of_the_kepco_files_is_checked_as_that_variant(tmp_path: Path) -> None:
    core, pm = run_configuration.nonco2_files("kepco")
    assert (core, pm) == (
        "korea_nonco2_capss_kepco.xml",
        "korea_nonco2_capss_pm_kepco.xml",
    )
    korea = tmp_path / "input" / "Korea"
    digest = _nonco2_file(korea / core, "<scenario>capss</scenario>\n")
    capss_only_pm = _nonco2_file(korea / pm, "<scenario>pm</scenario>\n")
    configuration = run_configuration.read_configuration(_variant_config(tmp_path, core, pm))
    assert run_configuration.config_variant(configuration) == "kepco"
    assert run_configuration.resolve_variant(None, configuration) == "kepco"
    with pytest.raises(run_read.CheckError, match="--power-factors kepco"):
        run_configuration.resolve_variant("capss_only", configuration)
    order = run_configuration.load_order(configuration)
    assert set(order["nonco2_file"]) == {core, pm}
    assert order.loc[order["nonco2_file"] == core, "nonco2_file_loads_after"].tolist() == [True]
    # Versions match within the variant: the PM body is recorded only as capss_only's.
    versions = pd.DataFrame(
        {
            "version": ["0.6.0", "0.6.0"],
            "variant": ["capss_only", "kepco"],
            "core_sha256": ["k", digest],
            "extension_sha256": [capss_only_pm, "c"],
        }
    )
    metadata = {
        "version": {"version": "0.6.0", "core_sha256": digest, "extension_sha256": "c"},
        "variant": {"name": "kepco"},
    }
    loaded = run_configuration.loaded_versions(
        configuration, metadata, versions=versions
    ).set_index("file")
    assert loaded.at[core, "loaded_version"] == "0.6.0"
    assert loaded.at[core, "variant"] == "kepco"
    assert loaded.at[core, "status"] == "same"
    assert loaded.at[pm, "loaded_version"] == "0.6.0 (capss_only)"
    assert loaded.at[pm, "status"] == "different"
    input_emissions = _input_emissions([(*COAL, "SO2_2", 2021, 0.0268, False)])
    run = _run([(*COAL, "SO2_2", 2021, 0.0268)])
    summary = check_cli.summarize(
        run_compare.compare_input_emissions(input_emissions, run),
        run_compare.not_in_file(input_emissions, input_emissions.iloc[:0], run),
        order,
        configuration=configuration,
    )
    assert summary["variant"] == "kepco"
    assert summary["core_loads_before"] == []
    # Without a configuration the default variant is checked, or the one asked for.
    assert run_configuration.resolve_variant(None, None) == settings.DEFAULT_VARIANT
    assert run_configuration.resolve_variant("kepco", None) == "kepco"


def test_a_configuration_loading_both_variants_is_refused(tmp_path: Path) -> None:
    configuration = run_configuration.read_configuration(
        _variant_config(
            tmp_path,
            settings.CORE_XML,
            settings.variant_file(settings.EXTENSION_XML, "kepco"),
        )
    )
    with pytest.raises(run_read.CheckError, match="variants"):
        run_configuration.config_variant(configuration)


def test_a_nonco2_file_body_is_hashed_as_the_build_hashes_it(tmp_path: Path) -> None:
    body = "<scenario>\n  <world/>\n</scenario>\n"
    digest = _nonco2_file(tmp_path / settings.CORE_XML, body)
    assert (
        nonco2_versions.body_sha256(run_configuration.file_body(tmp_path / settings.CORE_XML))
        == digest
    )
    windows = tmp_path / "crlf.xml"
    windows.write_bytes((tmp_path / settings.CORE_XML).read_bytes().replace(b"\n", b"\r\n"))
    assert nonco2_versions.body_sha256(run_configuration.file_body(windows)) == digest
    bare = tmp_path / "bare.xml"
    bare.write_text(body)
    with pytest.raises(run_read.CheckError, match="header comment"):
        run_configuration.file_body(bare)


# --------------------------------------------------------------------------- command line


def _nonco2_dir(tmp_path: Path) -> Path:
    folder = tmp_path / "gcam_nonco2"
    folder.mkdir()
    emission_object = {
        "object_sector_type": "supplysector",
        "object_sector": COAL[0],
        "object_subsector": COAL[1],
        "object_technology": COAL[2],
    }
    pd.DataFrame(
        [
            {
                **emission_object,
                "year": y,
                "species": "SO2_2",
                "pollutant": "SOx",
                "value": 0.0268,
                "gcam_tg": 0.05,
                "extension": False,
            }
            for y in CALIBRATION_YEARS
        ]
        + [
            {
                **emission_object,
                "year": 2021,
                "species": "NH3",
                "pollutant": "NH3",
                "value": 0.0,
                "gcam_tg": float("nan"),
                "extension": False,
            }
        ]
    ).to_csv(folder / "gcam_kaist_nonco2_input_emissions.csv", index=False)
    pd.DataFrame(
        columns=[
            *gcam_emission_objects.EMISSION_OBJECT_KEY,
            "species",
            "year",
            "pollutant",
            "gcam_tg",
            "decision",
            "reason",
        ]
    ).to_csv(folder / "gcam_kaist_nonco2_kept.csv", index=False)
    pd.DataFrame(
        {
            "year": list(CALIBRATION_YEARS),
            "pollutant": "SOx",
            "species": "SO2_2",
            "reported": True,
            "capss_total_kg": 0.0268e9,
            "gcam_after_kg": 0.0268e9,
        }
    ).to_csv(folder / "gcam_kaist_nonco2_checks.csv", index=False)
    (folder / "gcam_kaist_nonco2.metadata.json").write_text(
        json.dumps({"version": {"version": "9.9.9"}})
    )
    return folder


def test_main_exits_by_what_it_found(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    nonco2_dir = _nonco2_dir(tmp_path)
    clean = _write(_full_run(), tmp_path / "clean.csv")
    common = ["--nonco2-dir", str(nonco2_dir), "--output-dir", str(tmp_path / "out")]
    assert check_cli.main([str(clean), *common]) == 0
    written = tmp_path / "out" / "ref"
    for name in (
        "entry_comparison.csv",
        "kept_comparison.csv",
        "not_in_file.csv",
        "unexpected.csv",
        "totals.csv",
        "pollutant_totals.csv",
        "future.csv",
        "summary.json",
    ):
        assert (written / name).exists(), name
    summary = json.loads((written / "summary.json").read_text())
    assert summary["problems"] == 0
    assert summary["nonco2_files_version"] == "9.9.9"

    not_taken = _write(
        pd.concat([_full_run(), _run([(*COAL, "NH3", 2021, 0.001)])], ignore_index=True),
        tmp_path / "not_taken.csv",
    )
    assert check_cli.main([str(not_taken), *common]) == 1

    empty = _write(_full_run().iloc[0:0], tmp_path / "empty.csv")
    capsys.readouterr()
    assert check_cli.main([str(empty), *common]) == 2
    assert "nothing to compare" in capsys.readouterr().err
    assert check_cli.main([str(clean), "--scenario", "NZK_typo", *common]) == 2


def test_main_reads_the_tables_of_the_variant_it_checks(
    tmp_path: Path, capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    nonco2_dir = _nonco2_dir(tmp_path)
    clean = _write(_full_run(), tmp_path / "clean.csv")
    common = ["--nonco2-dir", str(nonco2_dir), "--output-dir", str(tmp_path / "out")]
    capsys.readouterr()
    assert check_cli.main([str(clean), "--power-factors", "kepco", *common]) == 2
    assert "make gcam-nonco2 POWER_FACTORS=kepco" in capsys.readouterr().err
    for path in list(nonco2_dir.iterdir()):
        path.rename(nonco2_dir / settings.variant_file(path.name, "kepco"))
    (nonco2_dir / settings.variant_file("gcam_kaist_nonco2.metadata.json", "kepco")).write_text(
        json.dumps({"version": {"version": "9.9.9"}, "variant": {"name": "kepco"}})
    )
    assert check_cli.main([str(clean), "--power-factors", "kepco", *common]) == 0
    summary = json.loads((tmp_path / "out" / "ref" / "summary.json").read_text())
    assert summary["variant"] == "kepco"
    # Without --output-dir, the variant's suffix keeps its check apart from the default's.
    monkeypatch.setattr(check_cli, "DEFAULT_OUTPUT_DIR", tmp_path / "default")
    assert check_cli.main([str(clean), "--power-factors", "kepco", *common[:2]]) == 0
    assert (tmp_path / "default" / "clean_kepco" / "ref" / "summary.json").exists()
    assert (
        check_cli.default_output_dir(clean, "ref", settings.DEFAULT_VARIANT)
        == tmp_path / "default" / "ref"
    )
    # A configuration that loads the kepco files picks the variant by itself.
    config = _variant_config(tmp_path, settings.variant_file(settings.CORE_XML, "kepco"))
    assert (
        check_cli.main([str(clean), "--config", str(config), *common]) == 1
    )  # the file is not there
    summary = json.loads((tmp_path / "out" / "ref" / "summary.json").read_text())
    assert summary["variant"] == "kepco"
    core = settings.variant_file(settings.CORE_XML, "kepco")
    assert summary["loaded_versions"][core]["status"] == "not_found"  # no file at its path
    # ...and refuses tables of the other variant.
    assert (
        check_cli.main(
            [str(clean), "--config", str(config), "--power-factors", "capss_only", *common]
        )
        == 2
    )


@pytest.mark.parametrize("variant", ["kepco", "capss_only"])
def test_read_future_reads_the_read_in_coefficients_the_build_writes(
    tmp_path: Path, variant: str
) -> None:
    # The check looked for the packaged override table's name and so read no coefficients.
    suffix = settings.variant_of(variant).suffix
    row = {
        "object_sector": "electricity",
        "object_subsector": "coal",
        "object_technology": "coal (conv pul)",
        "species": "NOx",
        "year": 2030,
        "value": 0.1,
        "extension": "",
    }
    pd.DataFrame([row]).to_csv(
        tmp_path / f"gcam_kaist_nonco2_read_in_override_coefficients{suffix}.csv", index=False
    )
    overrides, read_in = run_read.read_future(tmp_path, variant)
    assert overrides[["sector", "species", "year"]].values.tolist() == [
        ["electricity", "NOx", 2030]
    ]
    assert read_in.empty
