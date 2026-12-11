"""The XML files and their header (xml_writer.py)."""

from __future__ import annotations

from pathlib import Path
import xml.etree.ElementTree as ET

import pandas as pd
import pytest

from nzk_emissions.gcam_nonco2 import settings, xml_writer
from nzk_emissions.gcam_nonco2 import versions as nonco2_versions


def test_xml_nests_tables_with_nocreate_and_the_right_driver(tmp_path: Path) -> None:
    rows = pd.DataFrame(
        [
            {
                "object_sector_type": "supplysector",
                "object_sector": "trn_freight_road",
                "object_subsector": "Medium truck",
                "object_technology": "Liquids",
                "year": 2021,
                "species": "NOx",
                "table": "InputEmissions",
                "input_name": "refined liquids enduse",
                "value": 0.0123,
            },
            {
                "object_sector_type": "supplysector",
                "object_sector": "electricity",
                "object_subsector": "coal",
                "object_technology": "coal (conv pul)",
                "year": 2021,
                "species": "SO2_2",
                "table": "OutputEmissions",
                "input_name": "",
                "value": 0.02,
            },
            {
                "object_sector_type": "AgSupplySector",
                "object_sector": "Rice",
                "object_subsector": "Rice_Korea",
                "object_technology": "Rice_Korea_IRR_hi",
                "year": 2030,
                "species": "NH3_AGR",
                "table": "OutputEmissCoeffAg",
                "input_name": "",
                "value": 1e-6,
            },
        ]
    )
    path = tmp_path / "nonco2.xml"
    assert xml_writer.write_xml(rows, path, "test & header") == 3
    region = ET.parse(path).getroot().find("world/region")
    assert region.get("name") == "South Korea"
    truck = region.find("supplysector[@name='trn_freight_road']/subsector/stub-technology")
    assert truck.get("nocreate") == "1"
    nox = truck.find("period[@year='2021']/Non-CO2[@name='NOx']")
    assert float(nox.findtext("input-emissions")) == pytest.approx(0.0123)
    assert nox.findtext("input-driver/input-name") == "refined liquids enduse"
    coal = region.find("supplysector[@name='electricity']/subsector/technology")
    assert coal.find("period/Non-CO2/output-driver") is not None
    rice = region.find("AgSupplySector/AgSupplySubsector/AgProductionTechnology")
    assert float(rice.findtext("period[@year='2030']/Non-CO2/emiss-coef")) == pytest.approx(1e-6)


def test_the_header_names_the_variant_and_what_it_means() -> None:
    version = {"version": "0.6.0+unreleased", "review_state": "unreleased", "released": False}
    source = {"version": "0.0.0", "commit": "abc", "uncommitted_changes": False}
    name = settings.variant_file(settings.EXTENSION_XML, "kepco")
    header = xml_writer.xml_header(
        [],
        Path("activity"),
        {},
        "ref",
        name,
        "extension",
        version,
        "now",
        source,
        variant=settings.VARIANTS["kepco"],
    )
    assert f"File: {name}, version 0.6.0+unreleased" in header
    assert f"Variant: kepco. {settings.VARIANTS['kepco'].meaning}" in header
    assert "companion of korea_nonco2_capss_kepco.xml" in header
    default = xml_writer.xml_header(
        [], Path("activity"), {}, "ref", settings.CORE_XML, "core", version, "now", source
    )
    assert "Variant: capss_only (the default). No KEPCO emission factors." in default


def test_each_sector_appears_once_in_reading_order() -> None:
    def row(sector_type, sector, subsector, tech, year, table, value=0.01):
        return {
            "object_sector_type": sector_type,
            "object_sector": sector,
            "object_subsector": subsector,
            "object_technology": tech,
            "year": year,
            "species": "NOx",
            "table": table,
            "input_name": "",
            "value": value,
        }

    rows = pd.DataFrame(
        [
            row(
                "AgSupplySector",
                "Corn",
                "Corn_Korea",
                "Corn_Korea_IRR_hi",
                2021,
                "OutputEmissionsAg",
            ),
            row("supplysector", "SheepGoat", "SheepGoat", "Mixed", 2021, "OutputEmissions"),
            row("supplysector", "electricity", "gas", "gas (CC)", 2021, "OutputEmissions"),
            row("supplysector", "electricity", "gas", "gas (CC)", 2025, "OutputEmissCoeff"),
            row("supplysector", "resid heating modern_d10", "gas", "gas", 2021, "InputEmissions"),
            row("supplysector", "resid heating modern_d2", "gas", "gas", 2021, "InputEmissions"),
            row(
                "AgSupplySector",
                "UnmanagedLand",
                "Forest_Korea",
                "ForestFire_Korea",
                2021,
                "InputEmissionsUnmgd",
            ),
        ]
    )
    body, count = xml_writer.xml_body(rows)
    assert count == len(rows)
    region = ET.fromstring(body).find("world/region")
    assert [s.get("name") for s in region] == [
        "electricity",
        "resid heating modern_d2",
        "resid heating modern_d10",
        "SheepGoat",
        "Corn",
        "UnmanagedLand",
    ]
    # Power's calibration-year technology comes before its future coefficients, in one sector
    # block.
    gas = region.find("supplysector[@name='electricity']/subsector")
    assert [t.tag for t in gas] == ["technology", "stub-technology"]


def test_the_header_does_not_enter_the_content_hash(tmp_path: Path) -> None:
    rows = pd.DataFrame(
        [
            {
                "object_sector_type": "supplysector",
                "object_sector": "electricity",
                "object_subsector": "coal",
                "object_technology": "coal (conv pul)",
                "year": 2021,
                "species": "NOx",
                "table": "OutputEmissions",
                "input_name": "",
                "value": 0.02,
            }
        ]
    )
    body, count = xml_writer.xml_body(rows)
    assert count == 1
    first, second = tmp_path / "a.xml", tmp_path / "b.xml"
    xml_writer.write_xml(rows, first, "version 0.1.0")
    xml_writer.write_xml(rows, second, "version 0.2.0, built later")
    for path in (first, second):
        text = path.read_text(encoding="utf-8")
        assert text.endswith(body)
        ET.parse(path)
    assert nonco2_versions.body_sha256(body) == nonco2_versions.body_sha256(
        first.read_text(encoding="utf-8").split("-->\n")[1]
    )
