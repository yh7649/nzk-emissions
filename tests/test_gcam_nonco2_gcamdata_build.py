"""Activity and GCAM-KAIST's own emissions read from a gcamdata build (gcamdata_build.py)."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pandas as pd
import pytest

from nzk_emissions.gcam_nonco2 import gcamdata_build as gb
from nzk_emissions.gcam_nonco2.gcam_emission_objects import NonCO2FilesError
from nzk_emissions.run.activity import ACTIVITY_COLUMNS, read_activity_folder

KOR = "South Korea"
YEARS = (2015, 2021)
STUB = "region,supplysector,subsector,stub.technology,year"
CAL_INPUT = f"{STUB},minicam.energy.input,calibrated.value"
PROD = f"{STUB},calOutputValue"
STUB_COEF = f"{STUB},minicam.energy.input,coefficient"
GLOBAL_COEF = "sector.name,subsector.name,technology,year,minicam.energy.input,coefficient"
TRN = "region,supplysector,tranSubsector,stub.technology,year"
AG = "region,AgSupplySector,AgSupplySubsector,AgProductionTechnology,year"
LAND_G = (
    "region,AgSupplySector,AgSupplySubsector,UnmanagedLandTechnology,year,Non.CO2,input.emissions"
)
# Every table the read needs, with its columns. A test fills in the rows it is about.
COLUMNS = {
    "L2233.StubTechProd_elec_cool": PROD,
    "L2233.StubTechProd_elecPassthru": PROD,
    "L2233.GlobalTechEff_elecPassthru": (
        "sector.name,subsector.name,technology,year,minicam.energy.input,efficiency"
    ),
    "L2233.StubTechFixOut_hydro": f"{STUB},fixedOutput",
    **dict.fromkeys(gb.CALIBRATED_INPUTS, CAL_INPUT),
    "L254.StubTranTechCalInput": f"{TRN},minicam.energy.input,calibrated.value,sce",
    "L254.StubTranTechCoef": f"{TRN},minicam.energy.input,coefficient,sce",
    "L254.StubTranTechLoadFactor": f"{TRN},loadFactor,sce",
    "L254.StubTechCalInput_passthru": f"{TRN},minicam.energy.input,calibrated.value,sce",
    "L254.StubTechProd_nonmotor": f"{TRN},calOutputValue,sce",
    **dict.fromkeys(gb.OUTPUTS, PROD),
    **{regional: STUB_COEF for _, regional, _ in gb.OUTPUTS.values() if regional},
    **{global_: GLOBAL_COEF for _, _, global_ in gb.OUTPUTS.values() if global_},
    "L222.GlobalTechCoef_en": GLOBAL_COEF,
    "L2012.AgProduction_ag_irr_mgmt": f"{AG},calOutputValue",
    "L2012.AgProduction_For": f"{AG},calOutputValue",
    "L2012.AgProduction_Past": f"{AG},calOutputValue",
    "L2062.AgCoef_Fert_ag_irr_mgmt": (
        "region,AgSupplySector,AgSupplySubsector,AgProductionTechnology,"
        "minicam.energy.input,coefficient,year"
    ),
    "L212.ItemName": "region,AgSupplySector,AgSupplySubsector,UnmanagedLandTechnology,year,itemName",
    "L212.ItemName_prot": (
        "region,AgSupplySector,AgSupplySubsector,UnmanagedLandTechnology,year,itemName"
    ),
    "L2231.LN3_UnmgdAllocation_noprot": "region,UnmanagedLandLeaf,year,allocation",
    "L2231.LN1_UnmgdAllocation_prot": "region,UnmanagedLandLeaf,year,allocation",
    "L101.Pop_thous_R_Yh": "GCAM_region_ID,year,value",
    "L231.RegionalTechCalValue_urb_ind": (
        "region,sector.name,subsector.name,technology,year,minicam.energy.input,calibrated.value"
    ),
    "L231.FinalDemand_urb": "region,energy.final.demand,base.service,year",
    "L231.IndCoef": "region,supplysector,subsector,technology,year,minicam.energy.input,coefficient",
    "L210.RsrcCalProd": "region,resource,subresource,year,cal.production",
    "L111.nonghg_tg_R_en_S_F_Yh": (
        "GCAM_region_ID,Non.CO2,supplysector,subsector,stub.technology,year,value"
    ),
    gb.G_RESOURCE_FACTORS: "region,resource,subresource,technology,year,Non.CO2,emiss.coef",
    **dict.fromkeys(gb.G_ENERGY_LIKE, f"{STUB},Non.CO2,input.emissions"),
    **dict.fromkeys(
        gb.G_AGRICULTURE,
        "region,AgSupplySector,AgProductionTechnology,AgSupplySubsector,year,Non.CO2,"
        "input.emissions",
    ),
    **dict.fromkeys(gb.G_LAND, LAND_G),
    "L2112.AWB_BCOC_EmissCoeff": f"{AG},Non.CO2,emiss.coef",
}
# The rows every build needs: the per-year values the process shares divide.
BASE_ROWS = {
    "L231.FinalDemand_urb": [
        (KOR, "urban processes", 0.004, 2015),
        (KOR, "urban processes", 0.004, 2021),
    ],
    "L232.StubTechProd_industry": [
        (KOR, "other industry", "other industry", "other industry", 2015, 1.0),
        (KOR, "other industry", "other industry", "other industry", 2021, 2.0),
    ],
    "L231.IndCoef": [
        (
            KOR,
            "other industry",
            "other industry",
            "other industry",
            y,
            "industrial processes",
            0.008,
        )
        for y in YEARS
    ],
}
XML = {
    # A cooling node's efficiency (L2233.StubTechEff_elec_cool is not in outputs/).
    "electricity_water.xml": """<scenario><world>
<region name="South Korea"><supplysector name="elec_coal (conv pul)"><subsector name="coal">
<stub-technology name="coal (conv pul) (once through)"><period year="2021">
<minicam-energy-input name="regional coal"><efficiency>0.4</efficiency></minicam-energy-input>
</period></stub-technology></subsector></supplysector></region>
<region name="USA"><supplysector name="elec_coal (conv pul)"><subsector name="coal">
<stub-technology name="coal (conv pul) (once through)"><period year="2021">
<minicam-energy-input name="regional coal"><efficiency>0.9</efficiency></minicam-energy-input>
</period></stub-technology></subsector></supplysector></region>
</world></scenario>""",
    # Refining's output and its regional coefficient on crude oil.
    "en_transformation.xml": """<scenario><world><region name="South Korea">
<supplysector name="refining"><subsector name="oil refining">
<stub-technology name="oil refining"><period year="2021">
<CalDataOutput><calOutputValue>2.0</calOutputValue></CalDataOutput>
<minicam-energy-input name="regional oil"><coefficient>1.1</coefficient></minicam-energy-input>
</period></stub-technology></subsector></supplysector>
</region></world></scenario>""",
    "an_input.xml": """<scenario><world><region name="South Korea">
<supplysector name="Beef"><subsector name="Mixed"><stub-technology name="Mixed">
<period year="2021"><CalDataOutput><calOutputValue>0.3</calOutputValue></CalDataOutput>
</period></stub-technology></subsector></supplysector>
</region></world></scenario>""",
}


def _write(tmp_path: Path, rows: dict[str, list[tuple]]) -> tuple[Path, Path]:
    """A gcamdata build in miniature: ``outputs/`` (with gcamdata's # header) and a checkout
    holding its ``input/gcamdata/xml/``."""
    out = tmp_path / "outputs"
    out.mkdir(parents=True)
    for name, columns in COLUMNS.items():
        table = pd.DataFrame(
            [*BASE_ROWS.get(name, []), *rows.get(name, [])], columns=columns.split(",")
        )
        text = "# File: " + name + ".csv\n" + table.to_csv(index=False)
        (out / f"{name}.csv").write_text(text, encoding="utf-8")
    checkout = tmp_path / "gcam-kaist9"
    xml = checkout / gb.XML_SUBDIR
    xml.mkdir(parents=True)
    for name, text in XML.items():
        (xml / name).write_text(text, encoding="utf-8")
    return out, checkout


def _build(tmp_path: Path, rows: dict[str, list[tuple]]) -> gb.GcamdataBuild:
    out, checkout = _write(tmp_path, rows)
    return gb.GcamdataBuild(out, checkout / gb.XML_SUBDIR, years=YEARS)


def _value(activity: pd.DataFrame, technology: str, flow: str, flow_name: str, year: int) -> float:
    hit = activity.loc[
        (activity["technology"] == technology)
        & (activity["flow"] == flow)
        & (activity["flow_name"] == flow_name)
        & (activity["year"] == year),
        "value",
    ]
    assert len(hit) == 1, (technology, flow, flow_name, year, len(hit))
    return float(hit.iloc[0])


def test_power_fuel_is_the_cooling_nodes_output_over_its_efficiency(tmp_path: Path) -> None:
    node = ("elec_coal (conv pul)", "coal", "coal (conv pul) (once through)")
    build = _build(
        tmp_path,
        {
            "L2233.StubTechProd_elec_cool": [
                (KOR, *node, 2021, 0.5),
                # PV has no cooling node: the pass-through gives it, so this row is skipped.
                (KOR, "electricity", "solar", "PV", 2021, 0.08),
                ("USA", *node, 2021, 9.0),
            ],
            "L2233.StubTechProd_elecPassthru": [
                (KOR, "electricity", "coal", "coal (conv pul)", 2021, 0.5),
                (KOR, "electricity", "solar", "PV", 2021, 0.08),
            ],
            "L2233.GlobalTechEff_elecPassthru": [
                ("electricity", "coal", "coal (conv pul)", 2021, "elec_coal (conv pul)", 1.0),
            ],
        },
    )
    activity = gb.calibration_activity(build)
    assert _value(activity, node[2], "input", "regional coal", 2021) == pytest.approx(1.25)
    assert _value(activity, node[2], "output", node[0], 2021) == 0.5
    assert _value(activity, "coal (conv pul)", "input", "elec_coal (conv pul)", 2021) == 0.5
    # PV appears once, from the pass-through, with no input it does not name.
    pv = activity.loc[activity["technology"] == "PV"]
    assert pv[["sector", "flow", "flow_name", "value"]].values.tolist() == [
        ["electricity", "output", "electricity", 0.08]
    ]


def test_transport_output_is_input_times_load_factor_over_coefficient(tmp_path: Path) -> None:
    car = (KOR, "trn_pass_road_LDV_4W", "Car", "Liquids", 2021)
    rows = {
        "L254.StubTranTechCalInput": [
            (*car, "refined liquids enduse", 0.6, "CORE"),
            (*car, "refined liquids enduse", 99.0, "SSP1"),
        ],
        "L254.StubTranTechCoef": [(*car, "refined liquids enduse", 2.0, "CORE")],
        "L254.StubTranTechLoadFactor": [(*car, 1.5, "CORE")],
    }
    activity = gb.calibration_activity(_build(tmp_path / "ok", rows))
    assert _value(activity, "Liquids", "input", "refined liquids enduse", 2021) == 0.6
    assert _value(activity, "Liquids", "output", "trn_pass_road_LDV_4W", 2021) == pytest.approx(
        0.45
    )
    # A positive input on a zero coefficient has no output: the read stops.
    rows["L254.StubTranTechCoef"] = [(*car, "refined liquids enduse", 0.0, "CORE")]
    with pytest.raises(NonCO2FilesError, match="no coefficient or load factor"):
        gb.calibration_activity(_build(tmp_path / "zero", rows))


def test_inputs_take_the_regional_coefficient_before_the_global_one(tmp_path: Path) -> None:
    cement = (KOR, "cement", "cement", "cement", 2021)
    build = _build(
        tmp_path,
        {
            "L2321.StubTechProd_cement": [(*cement, 10.0)],
            "L2321.GlobalTechCoef_cement": [
                ("cement", "cement", "cement", 2021, "process heat cement", 3.0),
                ("cement", "cement", "cement", 2021, "limestone", 1.5),
            ],
            "L2321.StubTechCoef_cement": [(*cement, "process heat cement", 2.0)],
            "L222.GlobalTechCoef_en": [
                ("refining", "oil refining", "oil refining", 2021, "regional oil", 1.055),
                ("refining", "oil refining", "oil refining", 2021, "elect_td_ind", 0.02),
            ],
        },
    )
    activity = gb.calibration_activity(build)
    assert _value(activity, "cement", "input", "process heat cement", 2021) == 20.0
    limestone = activity.loc[activity["flow_name"] == "limestone"]
    assert limestone[["unit", "value"]].values.tolist() == [["Mt", 15.0]]
    # Refining's output and regional coefficient come from en_transformation.xml.
    assert _value(activity, "oil refining", "input", "regional oil", 2021) == pytest.approx(2.2)
    assert _value(activity, "oil refining", "input", "elect_td_ind", 2021) == pytest.approx(0.04)
    assert _value(activity, "Mixed", "output", "Beef", 2021) == 0.3


def test_process_technologies_share_their_sectors_demand(tmp_path: Path) -> None:
    techs = [
        (KOR, sector, tech, tech, y, "misc emissions sources", 0.001)
        for y in YEARS
        for sector, tech in (
            ("urban processes", "landfills"),
            ("urban processes", "wastewater"),
            ("industrial processes", "solvents"),
        )
    ]
    activity = gb.calibration_activity(
        _build(tmp_path, {"L231.RegionalTechCalValue_urb_ind": techs})
    )
    # Urban: base service 0.004 shared by two technologies. Industrial: other industry's output
    # (2.0 in 2021) x its coefficient 0.008, all on the one technology.
    assert _value(activity, "landfills", "input", "misc emissions sources", 2021) == 0.002
    assert _value(activity, "solvents", "output", "industrial processes", 2021) == 0.016
    assert _value(activity, "solvents", "input", "misc emissions sources", 2015) == 0.008


def test_unmanaged_land_takes_the_hardwood_leaf(tmp_path: Path) -> None:
    fire = (KOR, "UnmanagedLand", "ForestFire_Korea", "ForestFire_Korea", 2021)
    build = _build(
        tmp_path,
        {
            "L212.ItemName": [
                (*fire, "UnmanagedSoftwood_Forest_Korea"),
                (*fire, "UnmanagedHardwood_Forest_Korea"),
            ],
            "L2231.LN3_UnmgdAllocation_noprot": [
                (KOR, "UnmanagedSoftwood_Forest_Korea", 2021, 0.5),
                (KOR, "UnmanagedHardwood_Forest_Korea", 2021, 11.0),
            ],
        },
    )
    activity = gb.calibration_activity(build)
    assert _value(activity, "ForestFire_Korea", "input", "land-input", 2021) == 11.0


def test_gcam_values_rename_carry_forward_and_keep_only_positive_values(tmp_path: Path) -> None:
    crop = ("Corn", "CornC4_Korea", "CornC4_Korea_RFD_hi")
    fire = ("UnmanagedLand", "ForestFire_Korea", "ForestFire_Korea")
    build = _build(
        tmp_path,
        {
            "L111.nonghg_tg_R_en_S_F_Yh": [
                (28, "SO2", "electricity", "coal", "coal (conv pul)", 2021, 0.01),
                (28, "NOx", "iron and steel", "coal", "BLASTFUR", 2021, 0.003),
                (28, "CO", "electricity", "gas", "gas (CC)", 2021, 0.0),
                (1, "NOx", "electricity", "coal", "coal (conv pul)", 2021, 5.0),
            ],
            "L2012.AgProduction_ag_irr_mgmt": [(KOR, *crop, 2015, 2.0), (KOR, *crop, 2021, 3.0)],
            # Crop residue burning stops in 2015: GCAM carries it by crop production.
            "L2112.AWBEmissions": [
                (KOR, crop[0], crop[2], crop[1], 2015, "NOx_AWB", 0.4),
                (KOR, crop[0], crop[2], crop[1], 2015, "BC_AWB", 0.1),
            ],
            "L2112.AWB_BCOC_EmissCoeff": [(KOR, *crop, 2021, "BC_AWB", 0.05)],
            "L212.ItemName": [(KOR, *fire, y, "UnmanagedHardwood_Forest_Korea") for y in YEARS],
            "L2231.LN3_UnmgdAllocation_noprot": [
                (KOR, "UnmanagedHardwood_Forest_Korea", 2015, 10.0),
                (KOR, "UnmanagedHardwood_Forest_Korea", 2021, 5.0),
            ],
            # Two forest land items under one fire technology: GCAM reads the last row only.
            "L212.FORESTEmissions_FF_noprot": [
                (KOR, *fire, 2015, "OC", 0.5),
                (KOR, *fire, 2015, "OC", 0.2),
            ],
        },
    )
    activity = gb.calibration_activity(build)
    values = gb.gcam_values(build, activity).set_index(
        ["sector", "subsector", "technology", "gcam_pollutant", "year"]
    )["gcam_emissions"]
    assert values[("electricity", "coal", "coal (conv pul)", "SO2_2", 2021)] == 0.01
    assert values[("iron and steel", "BLASTFUR", "BLASTFUR", "NOx", 2021)] == 0.003
    # 0.4 on 2.0 of production in 2015, carried to 3.0 in 2021.
    assert values[(*crop, "NOx_AWB", 2021)] == pytest.approx(0.6)
    # BC_AWB after the table's last year: the coefficient x production, not carried.
    assert values[(*crop, "BC_AWB", 2021)] == pytest.approx(0.15)
    assert values[(*crop, "BC_AWB", 2015)] == 0.1
    # Forest fire OC takes the last of the two rows, not their sum, and is carried by land area:
    # 0.2 on 10 in 2015, 5 in 2021.
    assert values[(*fire, "OC", 2015)] == pytest.approx(0.2)
    assert values[(*fire, "OC", 2021)] == pytest.approx(0.1)
    # A zero value is not present, and another region is not read.
    assert ("electricity", "gas", "gas (CC)", "CO", 2021) not in values.index
    assert len(values) == 8


def test_resource_values_take_the_factor_gcamdata_writes_not_l111s_mass(tmp_path: Path) -> None:
    # Korea's coal production in the 2021 build: L111 holds 0.258 Tg of CO on 0.01705 EJ, but
    # L112 replaces that factor (15.1 Tg/EJ) with the top producers' median, 0.1065 Tg/EJ, and
    # GCAM emits 0.1065 x 0.01705.
    build = _build(
        tmp_path,
        {
            "L210.RsrcCalProd": [
                (KOR, "coal", "coal", 2021, 0.01705),
                (KOR, "crude oil", "crude oil", 2021, 0.0501),
                (KOR, "crude oil", "unconventional oil", 2021, 0.0),
            ],
            "L111.nonghg_tg_R_en_S_F_Yh": [
                (28, "CO", "out_resources", "coal", "coal", 2021, 0.258),
                (28, "NMVOC", "out_resources", "crude oil", "crude oil", 2021, 0.0301),
            ],
            gb.G_RESOURCE_FACTORS: [
                (KOR, "coal", "coal", "coal", 2021, "CO", 0.1065),
                (KOR, "crude oil", "crude oil", "crude oil", 2021, "NMVOC", 0.0539),
                (KOR, "crude oil", "crude oil", "crude oil", 2021, "SO2_2", 0.0),
                ("USA", "coal", "coal", "coal", 2021, "CO", 9.0),
            ],
        },
    )
    activity = gb.calibration_activity(build)
    values = gb.gcam_values(build, activity).set_index(
        ["sector_type", "sector", "subsector", "technology", "gcam_pollutant", "year"]
    )["gcam_emissions"]
    assert values[("resource", "coal", "coal", "coal", "CO", 2021)] == pytest.approx(
        0.1065 * 0.01705
    )
    assert values[("resource", "crude oil", "crude oil", "crude oil", "NMVOC", 2021)] == (
        pytest.approx(0.0539 * 0.0501)
    )
    # A zero factor is not present, and L111's resource masses are not read.
    assert len(values) == 2


def test_a_flow_two_tables_give_stops_the_read(tmp_path: Path) -> None:
    row = (KOR, "comm heating", "gas", "gas furnace", 2021, "delivered gas", 0.1)
    build = _build(
        tmp_path,
        {"L244.StubTechCalInput_bld": [row], "L232.StubTechCalInput_indenergy": [row]},
    )
    with pytest.raises(NonCO2FilesError, match="activity given twice"):
        gb.calibration_activity(build)


def test_a_missing_table_or_xml_folder_stops_the_read(tmp_path: Path) -> None:
    out, checkout = _write(tmp_path, {})
    (out / "L210.RsrcCalProd.csv").unlink()
    with pytest.raises(NonCO2FilesError, match="no L210.RsrcCalProd"):
        gb.calibration_activity(gb.GcamdataBuild(out, checkout / gb.XML_SUBDIR, years=YEARS))
    with pytest.raises(NonCO2FilesError, match="write_xml"):
        gb.GcamdataBuild(out, tmp_path / "no_xml")


def test_written_folder_has_calibration_years_from_gcamdata_and_later_years_from_a_run(
    tmp_path: Path,
) -> None:
    out, checkout = _write(
        tmp_path,
        {
            "L2321.StubTechProd_cement": [(KOR, "cement", "cement", "cement", 2021, 10.0)],
            "L111.nonghg_tg_R_en_S_F_Yh": [(28, "NOx", "cement", "cement", "cement", 2021, 0.1)],
        },
    )
    # A solved run: its 2021 row is replaced by gcamdata's, its 2030 row is kept.
    solved = tmp_path / "solved"
    solved.mkdir()
    entries = []
    for label in ("ref", "nz"):
        pd.DataFrame(
            [
                [label, "supplysector", "cement", "cement", "cement", "output", "cement", "Mt"]
                + [year, value]
                for year, value in ((2021, 7.0), (2030, 8.0))
            ],
            columns=ACTIVITY_COLUMNS,
        ).to_csv(solved / f"{label}.csv", index=False)
        entries.append({"label": label, "table": f"{label}.csv"})
    (solved / "manifest.json").write_text(
        json.dumps(
            {
                "schema": "aphiam/gcam-activity/1",
                "gcam_region": KOR,
                "producer": {"commit": "abc123"},
                "scenarios": entries,
            }
        ),
        encoding="utf-8",
    )
    folder, gcam_emissions = gb.write_gcamdata_inputs(
        out, checkout, tmp_path / "written", later_years=solved, years=YEARS
    )
    activity, manifest = read_activity_folder(folder)
    cement = activity.loc[
        (activity["flow"] == "output") & (activity["sector"] == "cement")
    ].set_index(["scenario", "year"])["value"]
    assert cement.to_dict() == {("ref", 2021): 10.0, ("ref", 2030): 8.0} | {
        ("nz", 2021): 10.0,
        ("nz", 2030): 8.0,
    }
    assert manifest["gcamdata"]["commit"] is None  # not a git checkout here
    assert "L2321.StubTechProd_cement.csv" in manifest["gcamdata"]["files_sha256"]
    assert "electricity_water.xml" in manifest["gcamdata"]["files_sha256"]
    # The tables the activity came from, by gcamdata name (an XML file stands for its tables),
    # and not the G tables read after them.
    tables = manifest["gcamdata"]["activity_tables"]
    assert {
        "L2321.StubTechProd_cement",
        "L2233.StubTechEff_elec_cool",
        "L202.StubTechProd_an",
    } <= set(tables)
    assert "L111.nonghg_tg_R_en_S_F_Yh" not in tables
    assert [s["label"] for s in manifest["later_years"]["scenarios"]] == ["ref", "nz"]
    assert gb.activity_reader(manifest) == (
        "gcamdata outputs of gcam-kaist9 unknown, later years by APHIAM reader abc123"
    )
    detail = pd.read_csv(gcam_emissions)
    assert detail[["scenario", "sector", "gcam_pollutant", "pollutant", "emissions_kg"]].to_dict(
        "records"
    ) == [
        {
            "scenario": s,
            "sector": "cement",
            "gcam_pollutant": "NOx",
            "pollutant": "NOx",
            "emissions_kg": 1e8,
        }
        for s in ("ref", "nz")
    ]


def test_activity_reader_names_aphiam_for_a_solved_run_folder() -> None:
    assert gb.activity_reader({"producer": {"commit": "abc"}}) == "APHIAM reader abc"
    assert gb.activity_reader({}) == "APHIAM reader unknown"


def _recipe(activity: pd.DataFrame, technology: str, flow: str, flow_name: str, year: int):
    hit = activity.loc[
        (activity["technology"] == technology)
        & (activity["flow"] == flow)
        & (activity["flow_name"] == flow_name)
        & (activity["year"] == year),
        "recipe",
    ]
    assert len(hit) == 1
    return hit.iloc[0]


def test_each_activity_records_the_recipe_gcamdata_reads_it_again_by(tmp_path: Path) -> None:
    node = ("elec_coal (conv pul)", "coal", "coal (conv pul) (once through)")
    car = (KOR, "trn_pass_road_LDV_4W", "Car", "Liquids", 2021)
    crop = ("Corn", "CornC4_Korea", "CornC4_Korea_RFD_hi")
    build = _build(
        tmp_path,
        {
            "L2233.StubTechProd_elec_cool": [(KOR, *node, 2021, 0.5)],
            # No fuel and no coefficient: 0 for as long as the fuel is 0.
            "L254.StubTranTechCalInput": [(*car, "refined liquids enduse", 0.0, "CORE")],
            "L254.StubTranTechLoadFactor": [(*car, 1.5, "CORE")],
            # No fertilizer coefficient: gcamdata dropped a zero.
            "L2012.AgProduction_ag_irr_mgmt": [(KOR, *crop, 2021, 3.0)],
        },
    )
    activity = gb.calibration_activity(build)
    ((output, efficiency),) = _recipe(activity, node[2], "input", "regional coal", 2021)
    assert (output.table, output.op, efficiency.table, efficiency.op) == (
        "L2233.StubTechProd_elec_cool",
        "*",
        "L2233.StubTechEff_elec_cool",
        "/",
    )
    assert gb.filter_text(efficiency.where) == (
        "region=South Korea;supplysector=elec_coal (conv pul);subsector=coal;"
        "stub.technology=coal (conv pul) (once through);year=2021;"
        "minicam.energy.input=regional coal"
    )
    ((fuel,),) = _recipe(activity, "Liquids", "output", "trn_pass_road_LDV_4W", 2021)
    assert (fuel.table, fuel.column, fuel.op) == (
        "L254.StubTranTechCalInput",
        "calibrated.value",
        "none",
    )
    assert ("sce", "CORE") in fuel.where
    ((coefficient,),) = _recipe(activity, crop[2], "input", "N fertilizer", 2021)
    assert (coefficient.table, coefficient.op) == ("L2062.AgCoef_Fert_ag_irr_mgmt", "none")
    # Refining's output and regional coefficient are named by the tables the XML stands for.
    ((made, coefficient),) = _recipe(activity, "oil refining", "input", "regional oil", 2021)
    assert (made.table, coefficient.table) == (
        "L222.StubTechProd_refining",
        "L222.StubTechCoef_refining",
    )
    rows = gb.recipes_table(activity)
    assert list(rows.columns) == gb.RECIPE_COLUMNS
    assert set(rows.loc[rows["op"] == "none", "term"]) == {0}


@pytest.mark.parametrize(("text", "rows"), [(None, None), ("", 0), ("a,b\nx,y\n", 1)])
def test_the_inputs_record_whether_the_gcamdata_build_loaded_capss(
    tmp_path: Path, text: str | None, rows: int | None
) -> None:
    out, checkout = _write(
        tmp_path,
        {"L111.nonghg_tg_R_en_S_F_Yh": [(28, "NOx", "cement", "cement", "cement", 2021, 0.1)]},
    )
    if text is not None:
        header = "# File: K111.nonghg_capss_keys.csv\n# Comments: unchanged\n"
        (out / gb.CAPSS_KEYS).write_text(header + (text or "a,b\n"), encoding="utf-8")
    folder, _ = gb.write_gcamdata_inputs(out, checkout, tmp_path / "written", years=YEARS)
    _, manifest = read_activity_folder(folder)
    assert manifest["gcamdata"]["capss_key_rows"] == rows
    # The list of CAPSS keys is itself a K111 table, so only a build without it counts none.
    assert manifest["gcamdata"]["k111_tables"] == (0 if text is None else 1)
    assert "capss_layer" in manifest["gcamdata"]
    assert (folder / manifest["gcamdata"]["recipes"]).is_file()


@pytest.mark.parametrize(
    ("constants", "expected"), [("x <- 1\n", False), ("gcam.KOREA_NONCO2_CAPSS <- 'none'\n", True)]
)
def test_the_inputs_record_whether_the_commit_has_the_capss_layer(
    tmp_path: Path, constants: str, expected: bool
) -> None:
    repo = tmp_path / "gcam-kaist9"
    (repo / "input" / "gcamdata" / "R").mkdir(parents=True)
    (repo / "input" / "gcamdata" / "R" / "constants_kr.R").write_text(constants, encoding="utf-8")
    git = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], check=True)
    assert gb.has_capss_layer(repo) is expected
    assert gb.has_capss_layer(tmp_path / "not-a-checkout") is None
    # A folder inside the repository is not its root, so the commit would not be its own.
    assert gb.has_capss_layer(repo / "input") is None
    out = tmp_path / "outputs"
    out.mkdir()
    assert gb.k111_tables(out) == 0
    (out / "K111.nonghg_tg_R_en_S_F_Yh.csv").write_text("a\n", encoding="utf-8")
    assert gb.k111_tables(out) == 1
