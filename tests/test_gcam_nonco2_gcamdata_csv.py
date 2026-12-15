"""The shape, content and guard of the tables GCAM-KAIST's gcamdata reads (gcamdata_csv.py)."""

from __future__ import annotations

import csv
import dataclasses
from pathlib import Path
import re
import subprocess
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.config.constants import CALIBRATION_YEARS
from nzk_emissions.gcam_nonco2 import cli as nonco2_cli
from nzk_emissions.gcam_nonco2 import gcamdata_build as gb
from nzk_emissions.gcam_nonco2 import gcamdata_csv as gc
from nzk_emissions.gcam_nonco2 import settings
from nzk_emissions.gcam_nonco2.carbon_cap import CAPPED
from nzk_emissions.gcam_nonco2.gcam_emission_objects import EMISSION_OBJECT_KEY, NonCO2FilesError
from nzk_emissions.gcam_nonco2.masses import YearInputEmissions
from nzk_emissions.run import provenance

COAL = ("supplysector", "electricity", "coal", "coal (conv pul)")
GAS = ("supplysector", "other industrial energy use", "gas", "gas")
HYBRID = ("supplysector", "trn_pass_road_LDV_4W", "Car", "Hybrid Liquids")
CAR = ("supplysector", "trn_pass_road_LDV_4W", "Car", "Liquids")
TRUCK = ("supplysector", "trn_pass_road_LDV_4W", "Large Car and Truck", "Liquids")
COOLING = (
    "pass-through-sector",
    "elec_coal (conv pul)",
    "coal (conv pul)",
    "coal (conv pul) (seawater)",
)
SOURCE = {"version": "9.9.9", "commit": "a" * 40, "uncommitted_changes": False}


def _member(tech, process, group, role="activity", flow="input", names="", obj=None):
    sector_type, sector, subsector, technology = tech
    return {
        "sector_type": sector_type,
        "sector": sector,
        "subsector": subsector,
        "technology": technology,
        "process": process,
        "rule_id": group,
        "group_id": group,
        "role": role,
        "activity_flow": flow if role == "activity" else "",
        "activity_flow_names": names if role == "activity" else "",
        **dict(zip(EMISSION_OBJECT_KEY, obj or tech)),
    }


MEMBERS = pd.DataFrame(
    [
        _member(COOLING, "combustion", "pwr_coal", names="regional coal|seawater", obj=COAL),
        _member(GAS, "combustion", "ind_comb_gas", names="wholesale gas"),
        _member(HYBRID, "exhaust", "trn_ldv_hybrid", flow="output", names="trn_pass_road_LDV_4W"),
        _member(HYBRID, "evaporation", "ene_fuel_retail", names="refined liquids enduse"),
        _member(CAR, "exhaust", "trn_car_liquids", flow="output", names="trn_pass_road_LDV_4W"),
        _member(TRUCK, "exhaust", "trn_lct_liquids", flow="output", names="trn_pass_road_LDV_4W"),
        _member(("supplysector", "N fertilizer", "N fertilizer", "N fertilizer"), "process",
                "ind_chem_process", role="booked"),
        _member(("supplysector", "elect_td_bld", "elect_td_bld", "elect_td_bld"), "none",
                "none_on_site", role="none"),
    ]
)  # fmt: skip
GROUPS = pd.DataFrame(
    [
        ("pwr_coal", "combustion", "EJ"),
        ("ind_comb_gas", "combustion", "EJ"),
        ("trn_ldv_hybrid", "exhaust", "billion pass-km"),
        ("ene_fuel_retail", "evaporation", "EJ"),
        ("trn_car_liquids", "exhaust", "billion pass-km"),
        ("trn_lct_liquids", "exhaust", "billion pass-km"),
        ("ind_chem_process", "process", "Mt"),
    ],
    columns=["group_id", "process", "activity_unit"],
)


def _activity() -> pd.DataFrame:
    rows = []
    for year in (*CALIBRATION_YEARS, 2030):
        rows += [
            ("ref", *COOLING, "input", "regional coal", "EJ", year, 0.3),
            ("ref", *COOLING, "input", "seawater", "km^3", year, 0.0),
            ("ref", *CAR, "output", "trn_pass_road_LDV_4W", "billion pass-km", year, 0.1),
            ("ref", *TRUCK, "output", "trn_pass_road_LDV_4W", "billion pass-km", year, 0.05),
        ]
        if year >= 2015:
            rows.append(("ref", *GAS, "input", "wholesale gas", "EJ", year, 0.1))
    rows += [
        ("nz", *HYBRID, "output", "trn_pass_road_LDV_4W", "billion pass-km", 2030, 5.0),
        ("nz", *HYBRID, "input", "refined liquids enduse", "EJ", 2030, 0.002),
        ("ref", "supplysector", "N fertilizer", "N fertilizer", "N fertilizer", "output",
         "N fertilizer", "Mt", 2021, 1.0),
        ("ref", "supplysector", "elect_td_bld", "elect_td_bld", "elect_td_bld", "output",
         "elect_td_bld", "EJ", 2021, 1.0),
    ]  # fmt: skip
    columns = ["scenario", "sector_type", "sector", "subsector", "technology", "flow"]
    return pd.DataFrame(rows, columns=[*columns, "flow_name", "unit", "year", "value"])


def _grouped() -> SimpleNamespace:
    rows = []
    for year in CALIBRATION_YEARS:
        rows += [
            ("pwr_coal", "combustion", *COOLING[1:], "ref", year, "EJ", 0.3),
            ("trn_car_liquids", "exhaust", *CAR[1:], "ref", year, "billion pass-km", 0.1),
            ("trn_lct_liquids", "exhaust", *TRUCK[1:], "ref", year, "billion pass-km", 0.05),
        ]
        if year >= 2015:
            rows.append(("ind_comb_gas", "combustion", *GAS[1:], "ref", year, "EJ", 0.1))
    columns = ["group_id", "process", "sector", "subsector", "technology", "scenario", "year"]
    return SimpleNamespace(members=pd.DataFrame(rows, columns=[*columns, "unit", "value"]))


def _recipes() -> pd.DataFrame:
    """The recipes gcamdata_build records for the activity: power is output over efficiency,
    transport output is fuel x load factor / coefficient, gas is a direct lookup."""

    def stub(table, column, tech, year, op="*", **more):
        where = (
            ("region", "South Korea"),
            ("supplysector", tech[1]),
            ("subsector", tech[2]),
            ("stub.technology", tech[3]),
            ("year", str(year)),
            *more.items(),
        )
        return gb.Lookup(table, column, where, op)  # fmt: skip

    rows = []
    for year in CALIBRATION_YEARS:
        flows = [
            (COOLING, "input", "regional coal", (
                (stub("L2233.StubTechProd_elec_cool", "calOutputValue", COOLING, year),
                 stub("L2233.StubTechEff_elec_cool", "efficiency", COOLING, year, "/",
                      **{"minicam.energy.input": "regional coal"})),
            )),
            *[
                (tech, "output", "trn_pass_road_LDV_4W", (
                    (gb.Lookup("L254.StubTranTechCalInput", "calibrated.value",
                               (("tranSubsector", tech[2]), ("year", str(year)))),
                     gb.Lookup("L254.StubTranTechLoadFactor", "loadFactor",
                               (("tranSubsector", tech[2]), ("year", str(year)))),
                     gb.Lookup("L254.StubTranTechCoef", "coefficient",
                               (("tranSubsector", tech[2]), ("year", str(year))), "/")),
                ))
                for tech in (CAR, TRUCK)
            ],
        ]  # fmt: skip
        if year >= 2015:
            gas = stub("L232.StubTechCalInput_indenergy", "calibrated.value", GAS, year)
            flows.append((GAS, "input", "wholesale gas", ((gas,),)))
        for tech, flow, name, recipe in flows:
            key = dict(zip(gb.RECIPE_COLUMNS, (*tech[1:], flow, name, year)))
            rows += [{**key, **part} for part in gb.recipe_rows(recipe)]
    return pd.DataFrame(rows, columns=gb.RECIPE_COLUMNS)


def _status(group, pollutant, status, kg=np.nan, proxy="", merged=""):
    return {
        "group_id": group,
        "pollutant": pollutant,
        "status": status,
        "capss_kg": kg,
        "factor": np.nan,
        "gcam_activity": 1.0,
        "activity_unit": "EJ",
        "merged_with": merged,
        "proxy_source_group_id": proxy,
    }


def _per_year(folder: Path) -> list[YearInputEmissions]:
    out = []
    # The 2022 edition 2021 takes its refinery process rows from (C29), named in the Source line.
    (folder / "capss_2022_sigungu_source_fuel.xlsx").write_text("2022", encoding="utf-8")
    for year in CALIBRATION_YEARS:
        edition = folder / f"capss_{year}.xlsx"
        edition.write_text(str(year), encoding="utf-8")
        rows = [
            _status("pwr_coal", "NOx", "capss_edition_calibrated", 2e7),
            _status("pwr_coal", "PM2.5", "capss_edition_calibrated", 1e6),
            _status("pwr_coal", "TSP", "capss_edition_calibrated", 3e6),
            _status("pwr_coal", "SOx", "partial_coverage"),
            _status("trn_ldv_hybrid", "NOx", "proxy_group", proxy="trn_car_liquids"),
        ]
        merged = year == 2005
        rows += [
            _status("trn_car_liquids", "NOx", "capss_edition_calibrated", 4e6,
                    merged="trn_lct_liquids" if merged else ""),
            _status("trn_lct_liquids", "NOx", "capss_edition_calibrated", 0.0 if merged else 1e6,
                    merged="trn_car_liquids" if merged else ""),
        ]  # fmt: skip
        if year >= 2015:
            rows.append(_status("ind_comb_gas", "NOx", "capss_edition_calibrated", 5e6))
        status = pd.DataFrame(rows).assign(year=year)
        out.append(
            YearInputEmissions(year, SimpleNamespace(path=edition), status, pd.DataFrame(), None)
        )
    return out


def _entry(obj, species, year, table, value, statuses, groups, input_name="", gcam=np.nan):
    return {
        **dict(zip(EMISSION_OBJECT_KEY, obj)),
        "species": species,
        "year": year,
        "table": table,
        "input_name": input_name,
        "value": value,
        "gcam_tg": gcam,
        "statuses": statuses,
        "groups": groups,
        "extension": species not in settings.CORE_SPECIES,
    }


ENTRIES = pd.DataFrame(
    [
        _entry(COAL, "NOx", 2021, "OutputEmissions", 0.02, "capss_edition_calibrated", "pwr_coal"),
        _entry(COAL, "PM2.5", 2021, "OutputEmissions", 1e-3, "capss_edition_calibrated", "pwr_coal"),
        _entry(COAL, "BC", 2021, "OutputEmissions", 4e-4, CAPPED, ""),
        _entry(GAS, "NOx", 2015, "InputEmissions", 0.005, "capss_edition_calibrated",
               "ind_comb_gas", "wholesale gas"),
        _entry(GAS, "NOx", 2021, "InputEmissions", 0.0,
               "zeroed: not written or kept this year (N7)", "", "wholesale gas"),
        _entry(GAS, "PM10", 2021, "InputEmissions", 1e-4,
               settings.PARTIAL + "capss_edition_calibrated|not_inventoried", "ind_comb_gas",
               "wholesale gas"),
    ]
)  # fmt: skip
G = pd.DataFrame(
    [
        _entry(COAL, "BC", 2021, "", 0, "", "", gcam=1e-3),
        _entry(COAL, "NOx", 2021, "", 0, "", "", gcam=0.0),
        _entry(GAS, "NOx", 2015, "", 0, "", "", gcam=4e-3),
    ]
)
# The build scaled GCAM-KAIST's BC and OC on coal power in 2021 down to 0.4 (N17).
CAP_TABLE = pd.DataFrame(
    [
        {
            **dict(zip(EMISSION_OBJECT_KEY, COAL)),
            "year": 2021,
            "pm25_species": "PM2.5",
            "scale": 0.4,
            "status": "capped",
        }
    ]
)
MANIFEST = {
    "producer": {"commit": "b" * 40},
    "gcamdata": {
        "commit": "c" * 40,
        "uncommitted_changes": False,
        "activity_tables": ["L2233.StubTechProd_elec_cool", "L2233.StubTechEff_elec_cool"],
        "files_sha256": {"L2233.StubTechProd_elec_cool.csv": "d" * 64, "electricity_water.xml": "e" * 64},
    },
}  # fmt: skip
MANIFEST["gcamdata"]["capss_key_rows"] = 0


def _build(folder: Path, **changes) -> gc.BuildTables:
    splices = pd.DataFrame(
        [("rv_inside_cars", "trn_lct_liquids", "trn_car_liquids", 2005, 2005, "pool")],
        columns=["splice_id", "group_id", "into_group_id", "first_year", "last_year", "method"],
    )
    fields = {
        "variant": settings.VARIANTS["capss_only"],
        "scenario": "ref",
        "activity": _activity(),
        "manifest": MANIFEST,
        "recipes": _recipes(),
        "per_year": _per_year(folder),
        "ef_tables": SimpleNamespace(groups=GROUPS),
        "splices": splices,
        "grouped": _grouped(),
        "emission_objects": MEMBERS,
        "input_emissions": ENTRIES,
        "cap_table": CAP_TABLE,
        "gcam_values": G,
        "new_species": frozenset({"PM10", "PM2.5"}),
        "left_out": ["CO_AGR"],
        "source": SOURCE,
    }
    return gc.BuildTables(**{**fields, **changes})


def _read(path: Path) -> tuple[list[str], list[str], list[list[str]]]:
    """The header lines, the column row and the cells, as text."""
    lines = path.read_text(encoding="utf-8").splitlines()
    header = [line for line in lines if line.startswith("#")]
    body = list(csv.reader(line for line in lines if not line.startswith("#")))
    return header, body[0], body[1:]


@pytest.fixture
def written(tmp_path: Path) -> Path:
    """The four tables, as drafts."""
    out = tmp_path / "tables"
    assert gc.write_gcamdata_tables(_build(tmp_path), out, release=False) == {
        gc.ROWS: 7,
        gc.GROUP_MASS: 22,
        gc.MEMBERS: 8,
        gc.ACTIVITY_BASIS: 44,
    }
    return out


@pytest.mark.parametrize("name", list(gc.GCAMDATA_TABLES))
def test_every_written_table_fits_its_shape(written: Path, name: str) -> None:
    shape = gc.GCAMDATA_TABLES[name]
    header, columns, cells = _read(written / name)
    # 1. The labels, one line each, in order, and File equal to the file's name.
    labels = ["# File", "# Title", "# Units", "# Description", "# Source", "# Column types"]
    assert [line.split(":")[0] for line in header] == [*labels, "# ----------"]
    assert header[0] == f"# File: {name}"
    # 2. Columns and their types.
    assert columns == shape.names
    assert header[5] == f"# Column types: {shape.column_types}"
    # 6. Units.
    assert header[2] == f"# Units: {shape.units}"
    # 7. The token: version, shape and the shape's decisions.
    source = header[4].removeprefix("# Source: ")
    token = re.match(gc.SOURCE_TOKEN, source)
    assert token is not None
    assert token.group(1) == SOURCE["version"]
    assert int(token.group(2)) == gc.SHAPE
    assert tuple(token.group(3).split(", ")) == shape.decisions
    table = pd.DataFrame(cells, columns=columns, dtype=str)
    for column, kind in shape.columns:
        values = table[column]
        filled = values[values != ""]
        # 3. Cell form, and blanks only where the shape allows them.
        if column not in shape.may_be_blank:
            assert len(filled) == len(values), column
        if kind == "i":
            assert filled.str.fullmatch(r"-?[0-9]+").all(), column
        if kind == "n":
            assert np.isfinite(filled.astype(float)).all(), column
            # Full precision: each number is written as %.17g.
            assert (filled == filled.astype(float).map(lambda v: f"{v:.17g}")).all(), column
        if kind == "l":
            assert filled.isin(["TRUE", "FALSE"]).all(), column
        # 5. Codes.
        if column in shape.codes:
            assert set(filled) <= shape.codes[column], column
        # 8. Forbidden cells.
        assert not values.str.contains("#|\n").any() and not values.eq("NA").any(), column
    # 4. The key.
    key = table[list(shape.key)]
    assert not key.duplicated().any() and not key.eq("").any().any()
    # 9. The rows file's species sentence.
    if name == gc.ROWS:
        found = re.search(gc.SPECIES_SENTENCE, header[3].removeprefix("# Description: "))
        assert found is not None
        assert found.group(1) == "CO_AGR"
        assert found.group(3).split(", ") == ["PM10", "PM2.5"]


def test_the_tables_carry_one_provenance_and_the_drafts_say_so(written: Path) -> None:
    sources = {}
    for name in gc.GCAMDATA_TABLES:
        source = _read(written / name)[0][4]
        sources[name] = re.sub(gc.SOURCE_TOKEN, "", source.removeprefix("# Source: "))
    assert len(set(sources.values())) == 1
    text = sources[gc.ROWS]
    assert text.startswith("DRAFT, not for a GCAM-KAIST pull request")
    assert "capss_2021.xlsx (SHA-256" in text
    # C29 is in the free text, and the token's decisions list is unchanged.
    assert "2021 takes its refinery process rows from capss_2022_sigungu_source_fuel.xlsx" in text
    assert "(C29)." in text
    assert f"gcamdata build of gcam-kaist9 {'c' * 40}, made with gcam.KOREA_NONCO2_CAPSS" in text
    assert f"electricity_water.xml (SHA-256 {'e' * 64})" in text
    assert "made with gcam.KOREA_NONCO2_CAPSS none, set in memory for this build (K111" in text
    # Calibration years only: no solved run and no future year anywhere (N28).
    assert "solved" not in text.lower()
    members = _read(written / gc.MEMBERS)[0][3]
    assert "L2233.StubTechProd_elec_cool, L2233.StubTechEff_elec_cool. L242 and L252" in members


def _rows(written: Path) -> pd.DataFrame:
    return pd.read_csv(written / gc.ROWS, comment="#", keep_default_na=False)


def test_the_rows_carry_each_outcome_with_what_r_needs(written: Path) -> None:
    rows = _rows(written).set_index(["stub.technology", "Non.CO2", "year"])
    # Written: GCAM-KAIST's value is 0 there, so basis_gcam_value is blank.
    nox = rows.loc[("coal (conv pul)", "NOx", 2021)]
    assert (nox["outcome"], nox["groups"], nox["k111"], nox["basis_gcam_value"]) == (
        "write",
        "pwr_coal",
        True,
        "",
    )
    # Cap rows: the capped BC with the value Python read, and OC beside the PM2.5 with none.
    # Both are CAPPED, since the build scaled their family down.
    bc = rows.loc[("coal (conv pul)", "BC", 2021)]
    assert (bc["outcome"], bc["status"], float(bc["basis_gcam_value"])) == ("cap", CAPPED, 1e-3)
    oc = rows.loc[("coal (conv pul)", "OC", 2021)]
    assert (oc["outcome"], oc["header"], oc["basis_gcam_value"], oc["groups"], oc["status"]) == (
        "cap",
        "OutputEmissions",
        "",
        "",
        CAPPED,
    )
    # The PM file's species is not a K111 row, and an N8 row is partial.
    assert not rows.loc[("coal (conv pul)", "PM2.5", 2021), "k111"]
    assert rows.loc[("gas", "PM10", 2021), "partial"]
    assert rows.loc[("gas", "PM10", 2021), "xml"] == settings.EXTENSION_XML
    zero = rows.loc[("gas", "NOx", 2021)]
    assert (zero["outcome"], zero["input.name"], zero["groups"]) == ("zero", "wholesale gas", "")
    assert float(rows.loc[("gas", "NOx", 2015), "basis_gcam_value"]) == 4e-3
    # Calibration years only (N28).
    assert set(rows.index.get_level_values("year")) <= set(CALIBRATION_YEARS)


def test_a_cap_row_is_capped_only_where_the_build_scaled_it(tmp_path: Path) -> None:
    # N17 (bc-and-oc-within-pm25): BC and OC that already fit within the PM2.5 (scale 1) have
    # nothing capped, and R writes GCAM-KAIST's own value there.
    fit = CAP_TABLE.assign(scale=1.0, status="within")
    unscaled = ENTRIES.loc[ENTRIES["statuses"] != CAPPED]
    rows = gc.rows_table(_build(tmp_path, input_emissions=unscaled, cap_table=fit))
    cap = rows.loc[rows["outcome"] == "cap"]
    assert sorted(cap["Non.CO2"]) == ["BC", "OC"]
    assert set(cap["status"]) == {gc.WITHIN_PM25}
    # An entry the build scaled down must sit on a cap row it scaled.
    with pytest.raises(NonCO2FilesError, match="no cap row scaled below 1"):
        gc.rows_table(_build(tmp_path, cap_table=fit))


def test_the_rows_file_allows_only_the_headers_gcamdata_accepts(tmp_path: Path) -> None:
    # GCAM-KAIST's XML chunk accepts these five and stops on any other.
    assert gc.GCAMDATA_TABLES[gc.ROWS].codes["header"] == {
        "InputEmissions",
        "InputEmissionsUnmgd",
        "StbTechOutputEmissions",
        "OutputEmissions",
        "OutputEmissionsAg",
    }
    rows = gc.rows_table(_build(tmp_path))
    assert gc.check_table(gc.ROWS, rows) == []
    for coefficient in ("InputEmissCoeff", "OutputEmissCoeff", "OutputEmissCoeffAg"):
        broken = rows.copy()
        broken.loc[broken["header"] == "OutputEmissions", "header"] = coefficient
        problems = gc.check_table(gc.ROWS, broken)
        assert any(f"does not allow: ['{coefficient}']" in p for p in problems), coefficient


def test_the_members_name_every_role(written: Path) -> None:
    members = pd.read_csv(written / gc.MEMBERS, comment="#", keep_default_na=False)
    by = members.set_index(["subsector", "technology", "process"])
    # The flow with activity, not the zero seawater input the rule also names.
    cooling = by.loc[("coal (conv pul)", "coal (conv pul) (seawater)", "combustion")]
    assert (cooling["activity_flow_name"], cooling["object_supplysector"]) == (
        "regional coal",
        "electricity",
    )
    # A member with no row in any calibration year takes the one flow its rule names.
    assert by.loc[("Car", "Hybrid Liquids", "evaporation"), "activity_flow_name"] == (
        "refined liquids enduse"
    )
    for role in ("booked", "none"):
        other = members.loc[members["role"] == role].iloc[0]
        assert other[["activity_flow", "activity_unit"]].tolist() == ["", ""]


def test_the_activity_basis_is_what_was_divided_by_with_its_recipe(written: Path) -> None:
    basis = pd.read_csv(
        written / gc.ACTIVITY_BASIS,
        comment="#",
        keep_default_na=False,
        float_precision="round_trip",
    )
    key = ["subsector", "technology", "activity_flow_name", "year", "term", "factor"]
    by = basis.set_index(key).sort_index()
    # Power: one term, the cooling node's output over its efficiency.
    power = by.loc[("coal (conv pul)", "coal (conv pul) (seawater)", "regional coal", 2005, 1)]
    assert power["value"].tolist() == [0.3, 0.3]
    assert power["op"].tolist() == ["*", "/"]
    assert power.loc[2, "source_filter"] == (
        "region=South Korea;supplysector=elec_coal (conv pul);subsector=coal (conv pul);"
        "stub.technology=coal (conv pul) (seawater);year=2005;minicam.energy.input=regional coal"
    )
    # Transport output: fuel x load factor / coefficient.
    car = by.loc[("Car", "Liquids", "trn_pass_road_LDV_4W", 2021, 1)]
    assert car["op"].tolist() == ["*", "*", "/"]
    # No row in 2010: 0 by structure, at the rows the 2015 recipe reads, moved to 2010.
    gas = by.loc[("gas", "gas", "wholesale gas", 2010, 0, 1)]
    assert (gas["value"], gas["op"], gas["source_table"]) == (
        0.0,
        "none",
        "L232.StubTechCalInput_indenergy",
    )
    assert "year=2010" in gas["source_filter"]
    # No row in any calibration year: 0 by structure, in no table.
    hybrid = basis.loc[basis["technology"] == "Hybrid Liquids"]
    assert set(hybrid["term"]) == {0} and set(hybrid["source_table"]) == {""}
    assert len(hybrid) == 2 * len(CALIBRATION_YEARS)
    # Booked and none members have no activity rows.
    assert "N fertilizer" not in set(basis["technology"])
    assert (
        gc.check_recipes(gc.activity_basis_table(_build(written.parent), _members(written))) == []
    )


def _members(written: Path) -> pd.DataFrame:
    return pd.read_csv(written / gc.MEMBERS, comment="#", keep_default_na=False)


def test_a_filter_is_written_and_read_as_gcamdata_reads_it() -> None:
    where = (("stub.technology", r"a;b=c\d"), ("year", "2021"))
    text = gb.filter_text(where)
    assert text == r"stub.technology=a\;b\=c\\d;year=2021"
    assert gc.parse_filter(text) == list(where)
    # An escaped backslash does not escape the separator after it (R reads left to right).
    assert gc.parse_filter(r"a=b\\;c=d") == [("a", "b\\"), ("c", "d")]
    for broken in ("a", "a=b;", "a=b\\", "=b", "a=b;;c=d"):
        assert gc.parse_filter(broken) is None, broken


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"op": "/"}, "recipe rules"),  # factor 1 must multiply
        ({"term": 0}, "recipe rules"),  # term 0 needs op none
        ({"factor": 2}, "numbered 1, 2"),
        ({"source_table": "L122.in_EJ_R_refining_F_Yh"}, "not level 2"),
        ({"source_filter": "year=2005;year=2010"}, "as R reads it"),
        ({"source_filter": "calOutputValue=1"}, "as R reads it"),
        ({"source_filter": "a=b;"}, "as R reads it"),
        ({"source_column": ""}, "recipe rules"),
        ({"value": 0.5}, "two values"),
        ({"unit": "Mt"}, "two values or units"),
    ],
)
def test_the_recipe_rules_are_enforced(
    tmp_path: Path, change: dict[str, object], message: str
) -> None:
    build = _build(tmp_path)
    basis = gc.activity_basis_table(build, gc.members_table(build))
    assert gc.check_recipes(basis) == []
    # The first row: factor 1 of the cooling node's 2005 recipe, which has a factor 2.
    first = basis.index[
        (basis["technology"] == "coal (conv pul) (seawater)")
        & (basis["year"] == 2005)
        & (basis["factor"] == 1)
    ][0]
    for column, value in change.items():
        basis.loc[first, column] = value
    problems = gc.check_table(gc.ACTIVITY_BASIS, basis)
    assert any(message in p for p in problems), problems


def test_a_zero_by_structure_row_names_no_factor(tmp_path: Path) -> None:
    build = _build(tmp_path)
    basis = gc.activity_basis_table(build, gc.members_table(build))
    zero = basis.index[basis["term"] == 0][0]
    assert gc.check_recipes(basis) == []
    broken = basis.copy()
    broken.loc[zero, "value"] = 1.0
    assert any("recipe rules" in p for p in gc.check_recipes(broken))
    mixed = pd.concat([basis, basis.loc[[zero]].assign(term=1, op="*", factor=1)])
    assert any("term 0 beside" in p for p in gc.check_recipes(mixed))
    with_table = basis.copy()
    with_table.loc[zero, "source_table"] = ""
    with_table.loc[zero, "source_filter"] = "year=2005"
    assert any("recipe rules" in p for p in gc.check_recipes(with_table))


def test_an_activity_the_recipe_does_not_match_stops_the_export(tmp_path: Path) -> None:
    activity = _activity()
    activity.loc[activity["flow_name"] == "regional coal", "value"] = 0.4
    build = _build(tmp_path, activity=activity)
    with pytest.raises(NonCO2FilesError, match="divided by 0.3, the flow is 0.4"):
        gc.activity_basis_table(build, gc.members_table(build))
    recipes = _recipes()
    build = _build(tmp_path, recipes=recipes.loc[recipes["flow_name"] != "regional coal"])
    with pytest.raises(NonCO2FilesError, match="has no recipe"):
        gc.activity_basis_table(build, gc.members_table(build))


def test_the_mass_table_carries_pools_proxies_and_no_tsp(written: Path) -> None:
    mass = pd.read_csv(written / gc.GROUP_MASS, comment="#", keep_default_na=False)
    assert "TSP" not in set(mass["pollutant"])
    assert "SOx" not in set(mass["pollutant"])  # a gap adds nothing to a sum
    by = mass.set_index(["group_id", "pollutant", "year"])
    assert float(by.loc[("pwr_coal", "NOx", 2021), "value"]) == 0.02
    assert by.loc[("trn_lct_liquids", "NOx", 2005), "pool_id"] == "rv_inside_cars"
    assert by.loc[("trn_lct_liquids", "NOx", 2010), "pool_id"] == ""
    proxy = by.loc[("trn_ldv_hybrid", "NOx", 2021)]
    assert (proxy["value"], proxy["proxy_source_group_id"]) == ("", "trn_car_liquids")


def test_a_not_estimated_splice_pools_nothing_in_the_mass_table(tmp_path: Path) -> None:
    # C23: the group the old edition counts elsewhere has no mass row that year, and the group that
    # holds the class keeps its own mass with no pool_id, so R does not weigh shared fuel twice.
    build = _build(tmp_path)
    splices = build.splices.assign(method="not_estimated")
    per_year = []
    for year_tables in build.per_year:
        status = year_tables.group_status.copy()
        if year_tables.year == 2005:
            lct = status["group_id"] == "trn_lct_liquids"
            status.loc[lct, ["status", "capss_kg"]] = ["not_estimated_by_capss", 0.0]
            status["merged_with"] = ""
        per_year.append(dataclasses.replace(year_tables, group_status=status))
    mass = gc.group_mass_table(_build(tmp_path, splices=splices, per_year=per_year))
    in_2005 = mass.loc[mass["year"] == 2005]
    assert "trn_lct_liquids" not in set(in_2005["group_id"])
    assert set(in_2005.loc[in_2005["group_id"] == "trn_car_liquids", "pool_id"]) == {""}
    assert set(mass["pool_id"]) == {""}


def test_the_tables_refuse_future_years_kepco_and_a_build_with_capss(tmp_path: Path) -> None:
    out = tmp_path / "out"
    later = {**MANIFEST, "later_years": {"scenarios": [{"label": "ref"}]}}
    with pytest.raises(NonCO2FilesError, match="calibration years only"):
        gc.write_gcamdata_tables(_build(tmp_path, manifest=later), out, release=False)
    kepco = _build(tmp_path, variant=settings.VARIANTS["kepco"])
    with pytest.raises(NonCO2FilesError, match="capss_only build only"):
        gc.write_gcamdata_tables(kepco, out, release=False)
    for rows, found in ((3, "lists 3 CAPSS keys"), (None, "has no K111.nonghg_capss_keys.csv")):
        loaded = {**MANIFEST, "gcamdata": {**MANIFEST["gcamdata"], "capss_key_rows": rows}}
        with pytest.raises(NonCO2FilesError, match=found):
            gc.write_gcamdata_tables(_build(tmp_path, manifest=loaded), out, release=False)
    assert not out.exists()


def test_a_build_of_a_commit_with_no_capss_layer_is_accepted_and_named(tmp_path: Path) -> None:
    # GCAM-KAIST's master before the CAPSS pull request merges: no K111 list of CAPSS keys, and
    # no gcam.KOREA_NONCO2_CAPSS setting to turn off. Its activity and values are GCAM-KAIST's own.
    master = {
        **MANIFEST,
        "gcamdata": {
            **MANIFEST["gcamdata"],
            "capss_key_rows": None,
            "capss_layer": False,
            "k111_tables": 0,
            "uncommitted_changes": False,
        },
    }
    out = tmp_path / "out"
    gc.write_gcamdata_tables(_build(tmp_path, manifest=master), out, release=False)
    source = _read(out / gc.ROWS)[0][4]
    assert "a commit with no CAPSS non-CO2 layer" in source
    assert "made with gcam.KOREA_NONCO2_CAPSS none" not in source
    # Still refused: a commit with the layer or an unknown one, a build that ran a K111 chunk
    # (made on a CAPSS branch, then the checkout switched to master), or a dirty checkout.
    for change in (
        {"capss_layer": True},
        {"capss_layer": None},
        {"k111_tables": 2},
        {"k111_tables": None},
        {"uncommitted_changes": True},
    ):
        gcamdata = {**master["gcamdata"], **change}
        with pytest.raises(NonCO2FilesError, match="has no K111.nonghg_capss_keys.csv"):
            gc.write_gcamdata_tables(
                _build(tmp_path, manifest={**master, "gcamdata": gcamdata}),
                tmp_path / "refused",
                release=False,
            )


def test_a_table_that_breaks_the_shape_is_refused(tmp_path: Path) -> None:
    build = _build(tmp_path)
    members = gc.members_table(build)
    members.loc[0, "activity_unit"] = "GJ"
    members.loc[1, "rule_id"] = "rule #2"
    problems = gc.check_table(gc.MEMBERS, members)
    assert any("does not allow: ['GJ']" in p for p in problems)
    assert any("comment" in p for p in problems)
    rows = gc.rows_table(build)
    rows.loc[rows["header"] == "InputEmissions", "input.name"] = ""
    assert any("input.name" in p for p in gc.check_table(gc.ROWS, rows))
    assert gc.check_table(gc.ROWS, rows.drop(columns="partial"))[0].startswith(
        f"{gc.ROWS}: columns are"
    )
    tables = gc.gcamdata_tables(build)
    tables[gc.GROUP_MASS] = tables[gc.GROUP_MASS].loc[
        tables[gc.GROUP_MASS]["group_id"] != "trn_car_liquids"
    ]
    assert any(p.startswith("X4") for p in gc.check_across(tables))


def test_a_pool_whose_groups_share_an_activity_member_is_refused(tmp_path: Path) -> None:
    tables = gc.gcamdata_tables(_build(tmp_path))
    assert gc.check_across(tables) == []
    # RVs pooled with cars in 2005: give the RV group the cars' own technology as well.
    members = tables[gc.MEMBERS]
    members.loc[members["group_id"] == "trn_lct_liquids", "subsector"] = "Car"
    problems = gc.check_across(tables)
    assert any("counts one activity member in two groups" in p for p in problems)


def test_the_group_mass_check_stops_where_k111_would(tmp_path: Path) -> None:
    mass = gc.gcamdata_tables(_build(tmp_path))[gc.GROUP_MASS]
    assert gc.check_table(gc.GROUP_MASS, mass) == []
    proxy = mass.index[mass["proxy_source_group_id"] != ""][0]
    valued = mass.index[mass["proxy_source_group_id"] == ""][0]
    # One species twice for a group in a year, under two pollutants (the key alone allows it).
    twice = pd.concat([mass, mass.loc[[valued]].assign(pollutant="SOx")], ignore_index=True)
    assert any(
        "repeat ['group_id', 'Non.CO2', 'year']" in p for p in gc.check_table(gc.GROUP_MASS, twice)
    )
    # A value on a proxy row, none on another row, a negative value and a pooled proxy.
    for row, column, value, message in (
        (proxy, "value", 1.0, "blank exactly on proxy rows"),
        (valued, "value", np.nan, "blank exactly on proxy rows"),
        (valued, "value", -1.0, "negative"),
        (valued, "value", np.inf, "not finite"),
        (proxy, "pool_id", "rv_inside_cars", "a proxy row has a pool_id"),
    ):
        broken = mass.copy()
        broken.loc[row, column] = value
        assert any(message in p for p in gc.check_table(gc.GROUP_MASS, broken)), message


def test_a_species_is_never_both_dropped_and_new(tmp_path: Path) -> None:
    # CO_AGR is new where GCAM-KAIST has none, but written only as zeros it is dropped. The
    # species sentence names it once, and the writer refuses a build that lists it twice.
    build = _build(tmp_path, new_species=frozenset({"CO_AGR", "PM10", "PM2.5"}))
    out = tmp_path / "out"
    with pytest.raises(
        NonCO2FilesError, match=r"both dropped as no-op and new under N8: \['CO_AGR'\]"
    ):
        gc.write_gcamdata_tables(build, out, release=False)
    assert not out.exists()


def test_the_writer_checks_the_token_and_the_species_sentence(tmp_path: Path) -> None:
    # gcamdata reads neither, so the writer is the only check on their form.
    unversioned = _build(tmp_path, source={**SOURCE, "version": "unknown"})
    with pytest.raises(NonCO2FilesError, match="does not start with SOURCE_TOKEN"):
        gc.header_lines(gc.MEMBERS, unversioned, release=False)
    spaced = _build(tmp_path, left_out=["CO AGR"])
    with pytest.raises(NonCO2FilesError, match="does not end with SPECIES_SENTENCE"):
        gc.header_lines(gc.ROWS, spaced, release=False)


def test_the_tables_need_a_gcamdata_build(tmp_path: Path) -> None:
    build = _build(tmp_path, manifest={"producer": {}})
    with pytest.raises(NonCO2FilesError, match="calibration years come from gcamdata"):
        gc.write_gcamdata_tables(build, tmp_path / "out", release=False)


def _git(folder: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(folder), *args], capture_output=True, text=True, check=True
    ).stdout.strip()


def test_release_tables_are_written_only_at_the_release_tag(tmp_path: Path) -> None:
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    _git(checkout, "init", "-q")
    (checkout / "f.txt").write_text("x", encoding="utf-8")
    _git(checkout, "add", "f.txt")
    _git(checkout, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
    head = _git(checkout, "rev-parse", "HEAD")
    record = {"version": "9.9.9", "commit": head, "uncommitted_changes": False,
              "source": checkout.as_uri()}  # fmt: skip
    with pytest.raises(NonCO2FilesError, match="no tag v9.9.9"):
        gc.check_release(record)
    _git(checkout, "tag", "v9.9.9")
    gc.check_release(record)
    with pytest.raises(NonCO2FilesError, match="uncommitted changes"):
        gc.check_release({**record, "uncommitted_changes": True})


def test_release_tables_say_how_they_were_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(gc, "check_release", lambda record=None: None)
    build = _build(tmp_path)
    gc.write_gcamdata_tables(build, tmp_path / "out", release=True)
    source = _read(tmp_path / "out" / gc.ROWS)[0][4]
    assert (
        f"Written by nzk-emissions 9.9.9 (commit {'a' * 40}, clean) with `make gcamdata-tables`"
        in source
    )
    assert "DRAFT" not in source


def test_the_command_refuses_release_tables_off_the_tag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        provenance,
        "producer",
        lambda: {"version": "9.9.9", "commit": "a" * 40, "uncommitted_changes": True},
    )
    argv = ["--gcamdata-out", "out", "--gcam-kaist", "gk", "--gcamdata-tables"]
    with pytest.raises(SystemExit, match="clean checkout at tag v9.9.9"):
        nonco2_cli.main([*argv, "--power-factors", "capss_only"])
    with pytest.raises(SystemExit):
        nonco2_cli.main(["--activity", "a", "--gcamdata-tables", "--power-factors", "capss_only"])
    assert "--gcamdata-tables needs --gcamdata-out" in capsys.readouterr().err
