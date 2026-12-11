"""The driver of every calibration-year entry (drivers.py)."""

from __future__ import annotations

from pathlib import Path
import xml.etree.ElementTree as ET

import pandas as pd
import pytest

from nzk_emissions.gcam_nonco2 import drivers, gcam_emission_objects, xml_writer


def _contributions(*rows: tuple[str, str, float]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["activity_flow", "activity_flow_names", "weight"])


def test_drivers_follow_the_data_system_and_the_largest_group() -> None:
    inputs = pd.Series({"refined liquids enduse": 2.0, "elect_td_trn": 0.1})
    assert drivers.choose_driver("AgSupplySector", "Rice", _contributions(), None) == (
        "OutputEmissionsAg",
        "",
    )
    assert drivers.choose_driver("supplysector", "electricity", _contributions(), None)[0] == (
        "OutputEmissions"
    )
    assert (
        drivers.choose_driver("supplysector", "Beef", _contributions(), None)[0]
        == "OutputEmissions"
    )
    assert drivers.choose_driver("supplysector", "urban processes", _contributions(), None)[0] == (
        "StbTechOutputEmissions"
    )
    exhaust = _contributions(
        ("input", "refined liquids enduse", 10.0), ("output", "trn_pass_road_LDV_4W", 1.0)
    )
    assert drivers.choose_driver("supplysector", "trn_pass_road_LDV_4W", exhaust, inputs) == (
        "InputEmissions",
        "refined liquids enduse",
    )
    steel = _contributions(("output", "iron and steel", 5.0), ("input", "delivered coal", 1.0))
    assert drivers.choose_driver("supplysector", "iron and steel", steel, inputs) == (
        "StbTechOutputEmissions",
        "",
    )
    # An input the technology lacks is never named, so its largest input drives instead.
    missing = _contributions(("input", "wholesale gas", 1.0))
    assert drivers.choose_driver("supplysector", "x", missing, inputs) == (
        "InputEmissions",
        "refined liquids enduse",
    )


def test_unmanaged_land_is_driven_by_its_land_input(tmp_path: Path) -> None:
    # gcamdata writes fire emissions as InputEmissionsUnmgd: these technologies have land, not
    # output, in the calibration years, so an output driver would calibrate a zero coefficient.
    land = pd.Series({"land-input": 21.0})
    assert drivers.choose_driver("AgSupplySector", "UnmanagedLand", _contributions(), land) == (
        "InputEmissionsUnmgd",
        "land-input",
    )
    assert drivers.COEFFICIENT_TABLE["InputEmissionsUnmgd"] == "InputEmFactUnmgd"
    # Deforestation is output driven in gcamdata (OutputEmissionsUnmgd), fires are not.
    deforest = drivers.choose_driver(
        "AgSupplySector", "UnmanagedLand", _contributions(), land, subsector="Deforest_Korea"
    )
    assert deforest == ("OutputEmissionsUnmgd", "")
    assert drivers.COEFFICIENT_TABLE["OutputEmissionsUnmgd"] == "OutputEmFactUnmgd"
    rows = pd.DataFrame(
        [
            {
                "object_sector_type": "AgSupplySector",
                "object_sector": "UnmanagedLand",
                "object_subsector": "ForestFire_Korea",
                "object_technology": "ForestFire_Korea",
                "year": 2021,
                "species": "CO",
                "table": "InputEmissionsUnmgd",
                "input_name": "land-input",
                "value": 8.5e-4,
            }
        ]
    )
    path = tmp_path / "fire.xml"
    xml_writer.write_xml(rows, path, "fire")
    region = ET.parse(path).getroot().find("world/region")
    fire = region.find(
        "AgSupplySector[@name='UnmanagedLand']/AgSupplySubsector/UnmanagedLandTechnology"
    )
    assert fire is not None and fire.get("nocreate") == "1"
    assert fire.findtext("period/Non-CO2/input-driver/input-name") == "land-input"


def _fire_activity(output: float) -> pd.DataFrame:
    base = {
        "scenario": "ref",
        "sector_type": "AgSupplySector",
        "sector": "UnmanagedLand",
        "subsector": "F",
        "technology": "F",
        "year": 2021,
    }
    return pd.DataFrame(
        [
            {**base, "flow": "input", "flow_name": "land-input", "unit": "thous km2", "value": 21},
            {**base, "flow": "output", "flow_name": "UnmanagedLand", "unit": "x", "value": output},
        ]
    )


def test_a_positive_input_emissions_value_on_a_zero_driver_is_refused() -> None:
    input_emissions = pd.DataFrame(
        [
            {
                "object_sector_type": "AgSupplySector",
                "object_sector": "UnmanagedLand",
                "object_subsector": "F",
                "object_technology": "F",
                "year": 2021,
                "species": "CO",
                "table": "OutputEmissionsAg",
                "input_name": "",
                "value": 1e-3,
            }
        ]
    )
    with pytest.raises(gcam_emission_objects.NonCO2FilesError, match="driver is zero"):
        drivers.check_drivers(input_emissions, _fire_activity(0.0), "ref")
    drivers.check_drivers(input_emissions, _fire_activity(2.0), "ref")
    land = input_emissions.assign(table="InputEmissionsUnmgd", input_name="land-input")
    drivers.check_drivers(land, _fire_activity(0.0), "ref")
    drivers.check_drivers(
        input_emissions.assign(value=0.0), _fire_activity(0.0), "ref"
    )  # zeros need none
