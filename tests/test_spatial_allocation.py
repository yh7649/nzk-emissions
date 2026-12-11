from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("geopandas")
pytest.importorskip("rasterio")

import geopandas as gpd  # noqa: E402
from scipy.io import netcdf_file  # noqa: E402
from shapely.geometry import LineString, box  # noqa: E402

from nzk_emissions.config.constants import (
    CAPSS_POLLUTANTS,  # noqa: E402
    INMAP_POLLUTANTS,  # noqa: E402
)
from nzk_emissions.factors.mapping import assign_capss, map_capss  # noqa: E402
from nzk_emissions.factors.projection import base_year_check  # noqa: E402
from nzk_emissions.factors.tables import load_ef_tables  # noqa: E402
from nzk_emissions.spatial.allocation import (  # noqa: E402
    AllocationError,
    SpatialInputs,
    allocate,
    capss_district_mass,
    district_shares,
    gridding_matrix,
    ground_level_fractions,
    group_mass_table,
    point_allocation,
    stack_maps,
)
from nzk_emissions.spatial.bundle import write_coards  # noqa: E402
from nzk_emissions.spatial.districts import OPEN_SEA_ID, assign_water  # noqa: E402
from nzk_emissions.spatial.facilities import (  # noqa: E402
    differences,
    named_sites,
    power_type_from_name,
)
from nzk_emissions.spatial.grid import EMISSIONS_GRID, WORKING_GRID, Grid  # noqa: E402
from nzk_emissions.spatial.rules import (  # noqa: E402
    FACILITY_COLUMNS,
    RULE_COLUMNS,
    STACK_PARAMETERS,
    SpatialRuleError,
    SpatialTables,
    load_spatial_tables,
    surrogate_gap_fill_order,
    validate_spatial_tables,
)
from nzk_emissions.spatial.sources import load_sources  # noqa: E402
from nzk_emissions.spatial.surrogates import _segments  # noqa: E402

SURROGATES = pd.DataFrame(
    {
        "surrogate_id": ["industrial", "builtup", "uniform"],
        "kind": ["osm_polygons", "landcover", "uniform"],
        "source_file_ids": ["", "", ""],
        "selector": ["", "", ""],
        "gap_fill_surrogate_id": ["builtup", "uniform", ""],
        "description": ["", "", ""],
    }
)
STACKS = pd.DataFrame(
    {
        "facility_type": ["power_coal", "power_gas", "cement"],
        "stack_height_m": ["150", "60", "100"],
        "stack_diameter_m": ["6", "6", "4"],
        "exit_gas_temperature_k": ["363", "373", "423"],
        "exit_gas_velocity_m_s": ["19", "18", "15"],
        "source": ["test", "test", "test"],
    }
)


def _rules(*rows: dict[str, str]) -> pd.DataFrame:
    return pd.DataFrame([{c: row.get(c, "") for c in RULE_COLUMNS} for row in rows])


def _tables(rules: pd.DataFrame, facilities: pd.DataFrame | None = None) -> SpatialTables:
    return SpatialTables(
        rules=rules,
        surrogates=SURROGATES,
        road_weights=pd.DataFrame(),
        stack_defaults=STACKS,
        facilities=facilities
        if facilities is not None
        else pd.DataFrame(columns=list(FACILITY_COLUMNS)),
    )


def _districts(*names: str) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "district_id": list(range(1, len(names) + 1)),
            "province": ["도"] * len(names),
            "district": list(names),
        }
    )


def test_packaged_spatial_tables_validate() -> None:
    tables = load_spatial_tables()
    groups = load_ef_tables().groups
    validate_spatial_tables(tables, groups, set(load_sources()["file_id"]))
    for surrogate_id in tables.surrogates["surrogate_id"]:
        assert surrogate_gap_fill_order(tables.surrogates, surrogate_id)[-1] == "uniform"


def test_surrogate_gap_fill_order_rejects_loops() -> None:
    looped = SURROGATES.assign(gap_fill_surrogate_id=["builtup", "industrial", ""])
    with pytest.raises(SpatialRuleError):
        surrogate_gap_fill_order(looped, "industrial")


def test_coards_file_is_ascending_latitude_with_mass_in_the_right_cell(tmp_path: Path) -> None:
    arrays = {p: np.zeros(EMISSIONS_GRID.size) for p in INMAP_POLLUTANTS}
    seoul = EMISSIONS_GRID.flat_index(np.array([126.978]), np.array([37.566]))[0]
    arrays["NOx"][seoul] = 5.0
    path = tmp_path / "grid.nc"
    write_coards(arrays, path, "test")
    with netcdf_file(path, "r", mmap=False) as dataset:
        lat = dataset.variables["lat"][:].copy()
        lon = dataset.variables["lon"][:].copy()
        nox = dataset.variables["NOx"][:].copy()
    assert np.all(np.diff(lat) > 0)
    row, col = np.unravel_index(np.argmax(nox), nox.shape)
    assert abs(lat[row] - 37.566) < 0.01 and abs(lon[col] - 126.978) < 0.01
    assert nox.sum() == pytest.approx(5.0)


def test_capss_district_mass_adds_back_to_group_totals() -> None:
    rules = load_ef_tables().capss_rules
    zero = {p: 0.0 for p in CAPSS_POLLUTANTS}
    rows = []
    for district, coal, gas, other in (("가군", 10.0, 2.0, 3.0), ("나군", 30.0, 6.0, 1.0)):
        for fuel, value in (("유연탄", coal), ("LNG", gas), ("기타", other)):
            rows.append(
                {
                    "province": "도",
                    "district": district,
                    "capss_level1": "에너지산업 연소",
                    "capss_level2": "공공발전시설",
                    "capss_level3": "발전용 보일러",
                    "capss_fuel": fuel,
                    "capss_fuel_detail": fuel,
                    **zero,
                    "NOx": value,
                }
            )
    capss = pd.DataFrame(rows)
    by_district = capss_district_mass(capss, rules)
    national, _ = map_capss(capss, rules)
    assigned, _ = assign_capss(national.loc[national["rule_id"] != ""])
    expected = assigned.groupby("group_id")["NOx"].sum()
    got = by_district.loc[by_district["pollutant"] == "NOx"].groupby("group_id")["kg"].sum()
    pd.testing.assert_series_equal(got.sort_index(), expected.sort_index(), check_names=False)
    assert got.sum() == pytest.approx(52.0)


def test_missing_pollutant_borrows_the_group_pattern() -> None:
    tables = _tables(
        _rules(
            {
                "group_id": "g1",
                "allocation_geometry": "grid",
                "district_basis": "capss",
                "surrogate_id": "uniform",
            }
        )
    )
    inputs = SpatialInputs(_districts("가군", "나군"), np.zeros((1, 1)), pd.DataFrame())
    mass = pd.DataFrame(
        {
            "province": ["도", "도"],
            "district": ["가군", "나군"],
            "group_id": ["g1", "g1"],
            "pollutant": ["NOx", "NOx"],
            "kg": [3.0, 1.0],
        }
    )
    shares, origin = district_shares(mass, tables, inputs)
    np.testing.assert_allclose(shares["g1"], np.tile([0.75, 0.25], (len(INMAP_POLLUTANTS), 1)))
    borrowed = origin.loc[origin["pollutant"] != "NOx", "share_origin"]
    assert set(borrowed) == {"mean_of_group_pollutants"}


def test_gridding_matrix_follows_the_gap_fill_order_per_district() -> None:
    weights = pd.DataFrame(
        {
            "surrogate_id": ["industrial", "industrial", "uniform"],
            "district_id": [1, 1, 2],
            "cell": [10, 11, 20],
            "weight": [1.0, 3.0, 7.0],
        }
    )
    inputs = SpatialInputs(_districts("가군", "나군"), np.zeros((1, 1)), weights)
    matrix, picks = gridding_matrix("industrial", _tables(_rules()), inputs)
    dense = matrix.toarray()
    np.testing.assert_allclose(dense.sum(axis=1), [1.0, 1.0])
    assert dense[0, 10] == pytest.approx(0.25) and dense[0, 11] == pytest.approx(0.75)
    assert dense[1, 20] == pytest.approx(1.0)
    assert picks.set_index("district_id")["used_surrogate_id"].to_dict() == {
        1: "industrial",
        2: "uniform",
    }


def _facility(fid: str, ftype: str, district: str, lon: float, capacity: str) -> dict[str, str]:
    row = {c: "" for c in FACILITY_COLUMNS}
    row.update(
        facility_id=fid,
        facility_type=ftype,
        name=fid,
        province="도",
        district=district,
        latitude="36.0",
        longitude=str(lon),
        capacity_mw=capacity,
    )
    return row


def test_point_allocation_splits_by_capacity_and_fills_gaps() -> None:
    facilities = pd.DataFrame(
        [
            _facility("a", "power_coal", "가군", 127.00, "100"),
            _facility("b", "power_coal", "가군", 127.01, "300"),
            _facility("c", "power_gas", "나군", 127.10, ""),
        ]
    )
    rules = _rules(
        {
            "group_id": "pwr_coal",
            "allocation_geometry": "point",
            "district_basis": "capss",
            "surrogate_id": "industrial",
            "facility_type": "power_coal",
            "unlisted_allocation": "surrogate_located",
        },
        {
            "group_id": "ind_cement_kiln",
            "allocation_geometry": "point",
            "district_basis": "capss",
            "surrogate_id": "industrial",
            "facility_type": "cement",
            "unlisted_allocation": "grid",
        },
    )
    weights = pd.DataFrame(
        {
            "surrogate_id": ["uniform"] * 3,
            "district_id": [1, 2, 3],
            "cell": [1, 2, 3],
            "weight": [1.0, 1.0, 1.0],
        }
    )
    inputs = SpatialInputs(
        _districts("가군", "나군", "다군"), np.zeros(WORKING_GRID.shape, dtype=np.int16), weights
    )
    tables = _tables(rules, facilities)
    matrix, _ = gridding_matrix("industrial", tables, inputs)
    point_shares, _ = point_allocation(tables, inputs, {"industrial": matrix})
    coal = point_shares.loc[point_shares["group_id"] == "pwr_coal"].set_index("point_id")
    assert coal.loc["a", "share"] == pytest.approx(0.25)
    assert coal.loc["b", "share"] == pytest.approx(0.75)
    assert coal.loc["c", "method"] == "same_family_facility"
    assert coal.loc["surrogate_located_power_coal_3", "method"] == "surrogate_located"
    assert coal.loc["surrogate_located_power_coal_3", "stack_height_m"] == pytest.approx(150.0)
    assert point_shares.loc[point_shares["group_id"] == "ind_cement_kiln"].empty


def test_evaporative_refinery_voc_stays_at_ground_level_beside_the_stacks() -> None:
    # P10 (elevated-sources): refinery tank and terminal VOC evaporates at ground level, so it
    # stays out of the refinery's hot stacks.
    zero = {p: 0.0 for p in CAPSS_POLLUTANTS}
    category = {"province": "도", "district": "가군", "capss_fuel": "-", "capss_fuel_detail": "-"}
    capss = pd.DataFrame(
        [
            {
                **category,
                "capss_level1": "생산공정",
                "capss_level2": "석유제품산업",
                "capss_level3": "석유제품 저장 및 취급",
                **zero,
                "VOCs": 30.0,
            },
            {
                **category,
                "capss_level1": "생산공정",
                "capss_level2": "석유제품산업",
                "capss_level3": "석유제품가공",
                **zero,
                "VOCs": 10.0,
                "NOx": 5.0,
            },
        ]
    )
    district_mass = capss_district_mass(capss, load_ef_tables().capss_rules)
    rules = _rules(
        {
            "group_id": "ene_refining",
            "allocation_geometry": "point",
            "district_basis": "capss",
            "surrogate_id": "industrial",
            "facility_type": "refinery",
            "unlisted_allocation": "grid",
        }
    )
    stack_defaults = pd.concat(
        [STACKS, STACKS.iloc[[0]].assign(facility_type="refinery", stack_height_m="80")]
    )
    tables = SpatialTables(
        rules=rules,
        surrogates=SURROGATES,
        road_weights=pd.DataFrame(),
        stack_defaults=stack_defaults,
        facilities=pd.DataFrame([_facility("r", "refinery", "가군", 127.0, "")]),
    )
    weights = pd.DataFrame(
        {"surrogate_id": ["industrial"], "district_id": [1], "cell": [5], "weight": [1.0]}
    )
    inputs = SpatialInputs(
        _districts("가군"), np.zeros(WORKING_GRID.shape, dtype=np.int16), weights
    )
    fractions = ground_level_fractions(district_mass, inputs)
    voc, nox = INMAP_POLLUTANTS.index("VOCs"), INMAP_POLLUTANTS.index("NOx")
    assert fractions["ene_refining"][voc, 0] == pytest.approx(0.75)
    assert fractions["ene_refining"][nox, 0] == 0.0

    shares, _ = district_shares(district_mass, tables, inputs)
    matrix, _ = gridding_matrix("industrial", tables, inputs)
    point_shares, _ = point_allocation(tables, inputs, {"industrial": matrix})
    stacks = stack_maps(point_shares, inputs.district_ids, rules, fractions)
    mass = pd.DataFrame({"VOCs": [100.0], "NOx": [10.0]}, index=["ene_refining"])
    grid, point_mass, _ = allocate(mass, rules, shares, stacks, {"industrial": matrix})
    assert point_mass[voc].sum() == pytest.approx(25.0)
    assert grid["VOCs"][5] == pytest.approx(75.0)
    assert point_mass[nox].sum() == pytest.approx(10.0) and grid["NOx"].sum() == 0.0


def test_a_stack_groups_reach_in_different_ways_is_labeled_mixed() -> None:
    stack = {"longitude": 127.0, "latitude": 37.0, **{c: 1.0 for c in STACK_PARAMETERS}}
    point_shares = pd.DataFrame(
        [
            {"group_id": "pwr_gas", "point_id": "p", "method": "facility", "share": 1.0},
            {
                "group_id": "pwr_oil",
                "point_id": "p",
                "method": "same_family_facility",
                "share": 1.0,
            },
            {"group_id": "pwr_oil", "point_id": "q", "method": "facility", "share": 0.5},
            {
                "group_id": "pwr_gas",
                "point_id": "q",
                "method": "facility_by_capacity",
                "share": 0.5,
            },
        ]
    ).assign(district_id=1, facility_type="power_gas", **stack)
    active = pd.DataFrame({"group_id": ["pwr_gas", "pwr_oil"], "allocation_geometry": "point"})
    stacks = stack_maps(point_shares, np.array([1]), active)
    assert stacks.meta["method"].to_dict() == {"p": "mixed", "q": "facility"}


def test_coastal_water_goes_to_the_nearest_district_then_the_sea() -> None:
    grid = Grid(west=126.0, north=37.0, dx=0.1, nx=10, ny=4)
    land = np.zeros(grid.shape, dtype=np.int16)
    land[:, 0] = 7
    eez = gpd.GeoDataFrame(geometry=[box(126.0, 36.6, 127.0, 37.0)], crs=4326)
    foreign = gpd.GeoDataFrame(geometry=[box(126.85, 36.6, 127.0, 37.0)], crs=4326)
    ids = assign_water(land, eez, foreign, grid)
    assert (ids[:, 1:3] == 7).all()  # within 22 km of district 7
    assert (ids[:, 4:8] == OPEN_SEA_ID).all()  # EEZ beyond 12 nmi
    assert (ids[:, 9] == 0).all()  # foreign land stays outside Korea


def test_segments_measure_line_length_in_km() -> None:
    _, _, length, owner = _segments(np.array([LineString([(127.0, 37.0), (127.1, 37.0)])]))
    assert length.sum() == pytest.approx(0.1 * 111.32 * np.cos(np.radians(37.0)), rel=1e-3)
    assert set(owner) == {0}


def test_osm_plant_names_map_to_fuels() -> None:
    assert power_type_from_name("영흥화력발전소") == "power_coal"
    assert power_type_from_name("신서천발전본부") == "power_coal"
    assert power_type_from_name("남제주화력발전소") == "power_oil"
    assert power_type_from_name("울릉도발전소") == "power_oil"
    assert power_type_from_name("노원열병합발전소") == "power_gas"


def test_named_sites_are_in_the_packaged_facility_table() -> None:
    packaged = load_spatial_tables().facilities.set_index("facility_id")
    sites = named_sites()
    assert set(sites["facility_id"]) <= set(packaged.index)
    for row in sites.itertuples(index=False):
        assert float(packaged.at[row.facility_id, "latitude"]) == pytest.approx(row.latitude)
        assert float(packaged.at[row.facility_id, "longitude"]) == pytest.approx(row.longitude)


def test_facility_differences_report_changed_fields() -> None:
    packaged = load_spatial_tables().facilities
    changed = packaged.copy()
    changed.loc[0, "latitude"] = "0.0"
    notes = differences(changed, packaged)
    assert len(notes) == 1 and "latitude" in notes[0]
    assert differences(packaged, packaged) == []


def test_base_year_check_flags_scenarios_from_another_calibration() -> None:
    group_factors = pd.DataFrame(
        {
            "group_id": ["pwr_coal", "pwr_coal", "ene_h2_smr"],
            "pollutant": ["NOx", "SOx", "NOx"],
            "gcam_base_year_activity": ["1.77", "1.77", "0"],
        }
    )
    totals = pd.DataFrame(
        {
            "group_id": ["pwr_coal", "pwr_coal", "pwr_coal", "pwr_coal"],
            "scenario": ["ref", "ref", "other", "ref"],
            "year": [2021, 2021, 2021, 2050],
            "unit": ["EJ"] * 4,
            "value": [1.0, 0.77, 1.5, 0.2],
        }
    )
    check = base_year_check(group_factors, totals).set_index(["scenario", "group_id"])
    assert check.loc[("ref", "pwr_coal"), "matches"]
    assert check.loc[("ref", "ene_h2_smr"), "matches"]
    assert not check.loc[("other", "pwr_coal"), "matches"]
    assert check.loc[("other", "pwr_coal"), "relative_difference"] == pytest.approx(0.27 / 1.77)


def test_a_missing_group_mass_is_refused_not_allocated_as_zero() -> None:
    # Summed as usual, a NaN mass would become 0 kg and be recorded as allocated.
    national = pd.DataFrame(
        {
            "group_id": ["pwr_coal", "pwr_coal", "pwr_gas"],
            "pollutant": ["NOx", "SOx", "NOx"],
            "emissions_kg": [1.0e7, 2.0e6, 3.0e6],
        }
    )
    mass = group_mass_table(national, "ref 2030")
    assert mass.at["pwr_coal", "NOx"] == pytest.approx(1.0e7)
    # Blank only where the projection has no row: pwr_gas has no SOx factor.
    assert np.isnan(mass.at["pwr_gas", "SOx"])
    broken = national.assign(emissions_kg=[float("nan"), 2.0e6, 3.0e6])
    with pytest.raises(AllocationError, match="ref 2030: no mass for pwr_coal/NOx"):
        group_mass_table(broken, "ref 2030")
