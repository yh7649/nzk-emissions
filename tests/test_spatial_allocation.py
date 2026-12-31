from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("geopandas")
pytest.importorskip("rasterio")

import geopandas as gpd  # noqa: E402
from scipy import sparse  # noqa: E402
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
    group_mass_table,
    open_sea_patterns,
    placed_groups,
    placement_fractions,
    point_allocation,
    stack_maps,
)
from nzk_emissions.spatial.bundle import stack_points, write_coards  # noqa: E402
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
    check_placements,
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
        "facility_type": ["power_coal", "power_gas", "cement", "steel_integrated", "refinery"],
        "stack_height_m": ["150", "60", "100", "150", "80"],
        "stack_diameter_m": ["6", "6", "4", "8", "3"],
        "exit_gas_temperature_k": ["363", "373", "423", "412", "473"],
        "exit_gas_velocity_m_s": ["19", "18", "15", "12", "10"],
        "source": ["test"] * 5,
    }
)
CATEGORY_RULES = load_spatial_tables().category_rules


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
        category_rules=CATEGORY_RULES,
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


def test_a_facility_chain_and_a_category_placement_must_be_applicable() -> None:
    # C24 (ammonia-slip) and P10 (elevated-sources): every type of a chain needs stack defaults,
    # and a stack placement needs a target that exists.
    tables = load_spatial_tables()
    groups = load_ef_tables().groups
    sources = set(load_sources()["file_id"])
    rules = tables.rules.copy()
    rules.loc[rules["group_id"] == "ind_nh3_slip", "facility_type"] = "power_coal|kiln"
    with pytest.raises(SpatialRuleError, match="no stack defaults for \\['kiln'\\]"):
        validate_spatial_tables(SpatialTables(**{**vars(tables), "rules": rules}), groups, sources)
    placements = tables.category_rules.copy()
    placements.loc[placements["placement"] == "stack", "target"] = ""
    with pytest.raises(SpatialRuleError, match="need a target"):
        validate_spatial_tables(
            SpatialTables(**{**vars(tables), "category_rules": placements}), groups, sources
        )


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
    by_district = capss_district_mass(capss, rules, CATEGORY_RULES)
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


def test_point_allocation_keeps_the_facility_table_order_within_a_district() -> None:
    # A district's facilities come out in the facility table's order, even with another
    # district's and another type's facilities listed between them.
    facilities = pd.DataFrame(
        [
            _facility("g2", "power_gas", "가군", 127.02, "200"),
            _facility("c", "power_coal", "나군", 127.10, "100"),
            _facility("k", "cement", "가군", 127.03, ""),
            _facility("g1", "power_gas", "가군", 127.01, "100"),
        ]
    )
    rules = _rules(
        {
            "group_id": "pwr_oil",
            "allocation_geometry": "point",
            "district_basis": "capss",
            "surrogate_id": "industrial",
            "facility_type": "power_oil",
            "unlisted_allocation": "grid",
        }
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
    # No oil plant anywhere: 가군's gas plants split by capacity, 나군's coal plant takes all,
    # and 다군, with no power plant, stays on the grid.
    assert point_shares["point_id"].tolist() == ["g2", "g1", "c"]
    assert point_shares["method"].tolist() == [
        "same_family_facility_by_capacity",
        "same_family_facility_by_capacity",
        "same_family_facility",
    ]
    np.testing.assert_allclose(point_shares["share"], [2 / 3, 1 / 3, 1.0])


def _capss_row(district: str, level2: str, level3: str, **kg: float) -> dict[str, object]:
    """One CAPSS 2021 row of the 생산공정 level, kg per pollutant (0 where not given)."""
    return {
        "province": "도",
        "district": district,
        "capss_level1": "생산공정",
        "capss_level2": level2,
        "capss_level3": level3,
        "capss_fuel": "-",
        "capss_fuel_detail": "-",
        **{p: 0.0 for p in CAPSS_POLLUTANTS},
        **{p.replace("PM25", "PM2.5"): v for p, v in kg.items()},
    }


def _one_district_allocation(
    capss: pd.DataFrame, rules: pd.DataFrame, facilities: pd.DataFrame, mass: pd.DataFrame
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], np.ndarray]:
    """Allocate ``mass`` in one district with industrial land in cell 5, from toy CAPSS rows."""
    district_mass = capss_district_mass(capss, load_ef_tables().capss_rules, CATEGORY_RULES)
    check_placements(placed_groups(district_mass), rules)
    tables = _tables(rules, facilities)
    weights = pd.DataFrame(
        {"surrogate_id": ["industrial"], "district_id": [1], "cell": [5], "weight": [1.0]}
    )
    inputs = SpatialInputs(
        _districts("가군"), np.zeros(WORKING_GRID.shape, dtype=np.int16), weights
    )
    fractions = placement_fractions(district_mass, inputs)
    shares, _ = district_shares(district_mass, tables, inputs)
    matrix, _ = gridding_matrix("industrial", tables, inputs)
    point_shares, _ = point_allocation(tables, inputs, {"industrial": matrix}, fractions)
    stacks = stack_maps(point_shares, inputs.district_ids, rules, fractions)
    grid, point_mass, _, _ = allocate(mass, rules, shares, stacks, {"industrial": matrix})
    return fractions, grid, point_mass


def test_evaporative_refinery_voc_stays_at_ground_level_beside_the_stacks() -> None:
    # P10 (elevated-sources): refinery tank and terminal VOC evaporates at ground level, so the
    # category placement table keeps it out of the refinery's hot stacks.
    capss = pd.DataFrame(
        [
            _capss_row("가군", "석유제품산업", "석유제품 저장 및 취급", VOCs=30.0),
            _capss_row("가군", "석유제품산업", "석유제품가공", VOCs=10.0, NOx=5.0),
        ]
    )
    rules = _rules(
        {"group_id": "ene_refining", "allocation_geometry": "point", "district_basis": "capss",
         "surrogate_id": "industrial", "facility_type": "refinery", "unlisted_allocation": "grid"}
    )  # fmt: skip
    facilities = pd.DataFrame([_facility("r", "refinery", "가군", 127.0, "")])
    mass = pd.DataFrame({"VOCs": [100.0], "NOx": [10.0]}, index=["ene_refining"])
    fractions, grid, point_mass = _one_district_allocation(capss, rules, facilities, mass)
    voc, nox = INMAP_POLLUTANTS.index("VOCs"), INMAP_POLLUTANTS.index("NOx")
    assert set(fractions["ene_refining"]) == {"ground"}
    assert fractions["ene_refining"]["ground"][voc, 0] == pytest.approx(0.75)
    assert fractions["ene_refining"]["ground"][nox, 0] == 0.0
    assert point_mass[voc].sum() == pytest.approx(25.0)
    assert grid["VOCs"][5] == pytest.approx(75.0)
    assert point_mass[nox].sum() == pytest.approx(10.0) and grid["NOx"].sum() == 0.0


def test_coke_oven_nox_stays_on_the_stack_and_its_fugitives_go_to_the_ground() -> None:
    # P10 (elevated-sources): coke-oven leaks and quenching, blast-furnace charging and casting
    # are fugitive and go to industrial land. Coke-oven NOx comes from heating the ovens and
    # stays on the steelworks' stack, like the sinter plant's.
    capss = pd.DataFrame(
        [
            _capss_row("가군", "제철제강업", "코우크스 오븐(누출 및 소화)", VOCs=40.0, NOx=20.0),
            _capss_row("가군", "제철제강업", "출선공정", NOx=10.0, SOx=30.0),
            _capss_row("가군", "제철제강업", "소결로(연소공정 제외)", NOx=70.0, VOCs=10.0),
        ]
    )
    rules = _rules(
        {"group_id": "ind_steel_bf_bof", "allocation_geometry": "point",
         "district_basis": "capss", "surrogate_id": "industrial",
         "facility_type": "steel_integrated", "unlisted_allocation": "grid"}
    )  # fmt: skip
    facilities = pd.DataFrame([_facility("mill", "steel_integrated", "가군", 127.0, "")])
    mass = pd.DataFrame(
        {"NOx": [100.0], "VOCs": [50.0], "SOx": [30.0]}, index=["ind_steel_bf_bof"]
    )
    _, grid, point_mass = _one_district_allocation(capss, rules, facilities, mass)
    nox, voc, sox = (INMAP_POLLUTANTS.index(p) for p in ("NOx", "VOCs", "SOx"))
    # NOx: coke ovens (20) and sinter (70) on the stack, casting (10) on the ground.
    assert point_mass[nox].sum() == pytest.approx(90.0) and grid["NOx"][5] == pytest.approx(10.0)
    # VOC: the coke ovens' 40 of 50 on the ground, the sinter plant's 10 on the stack.
    assert grid["VOCs"][5] == pytest.approx(40.0) and point_mass[voc].sum() == pytest.approx(10.0)
    assert grid["SOx"][5] == pytest.approx(30.0) and point_mass[sox].sum() == 0.0


def test_lime_kiln_mass_goes_to_the_districts_cement_kiln() -> None:
    # P10 (elevated-sources): lime and other mineral kilns (CAPSS 제조업 연소 / 공정로) sit in the
    # industrial fuel groups, which are ground-level, but go on the district's cement stack.
    row = _capss_row("가군", "공정로", "석회 생산", NOx=8.0)
    other = _capss_row("가군", "공정로", "기타", NOx=2.0)
    capss = pd.DataFrame([row, other]).assign(
        capss_level1="제조업 연소", capss_fuel="유연탄", capss_fuel_detail="유연탄"
    )
    rules = _rules(
        {"group_id": "ind_comb_coal", "allocation_geometry": "grid", "district_basis": "capss",
         "surrogate_id": "industrial"}
    )  # fmt: skip
    facilities = pd.DataFrame([_facility("kiln", "cement", "가군", 127.0, "")])
    mass = pd.DataFrame({"NOx": [100.0]}, index=["ind_comb_coal"])
    fractions, grid, point_mass = _one_district_allocation(capss, rules, facilities, mass)
    nox = INMAP_POLLUTANTS.index("NOx")
    assert set(fractions["ind_comb_coal"]) == {"stack:cement"}
    assert point_mass[nox].sum() == pytest.approx(80.0)
    assert grid["NOx"][5] == pytest.approx(20.0)
    # Without a cement kiln in the district the lime mass stays on industrial land.
    _, grid, point_mass = _one_district_allocation(
        capss, rules, pd.DataFrame(columns=list(FACILITY_COLUMNS)), mass
    )
    assert point_mass.sum() == 0.0 and grid["NOx"][5] == pytest.approx(100.0)
    # A stack placement on a stack group, or a ground placement on a grid group, is refused.
    with pytest.raises(SpatialRuleError, match="applies to point groups only"):
        check_placements({"ind_comb_coal": {"ground"}}, rules)
    with pytest.raises(SpatialRuleError, match="applies to grid groups only"):
        check_placements(
            {"ind_comb_coal": {"stack:cement"}}, rules.assign(allocation_geometry="point")
        )


def test_ammonia_slip_goes_on_power_then_cement_stacks_and_stays_on_the_ground_elsewhere() -> None:
    # C24 (ammonia-slip): the packaged rule puts slip on a district's coal stacks, else on its
    # other power stacks, else on its cement kilns, and leaves a district with none on the grid.
    slip = load_spatial_tables().rules.loc[lambda r: r["group_id"] == "ind_nh3_slip"]
    facilities = pd.DataFrame(
        [
            _facility("coal", "power_coal", "가군", 127.00, "100"),
            _facility("gas", "power_gas", "가군", 127.01, "100"),
            _facility("gas_only", "power_gas", "나군", 127.10, "100"),
            _facility("kiln_by_gas", "cement", "나군", 127.11, ""),
            _facility("kiln", "cement", "다군", 127.20, ""),
        ]
    )
    weights = pd.DataFrame(
        {
            "surrogate_id": ["uniform"] * 4,
            "district_id": [1, 2, 3, 4],
            "cell": [1, 2, 3, 4],
            "weight": [1.0, 1.0, 1.0, 1.0],
        }
    )
    inputs = SpatialInputs(
        _districts("가군", "나군", "다군", "라군"),
        np.zeros(WORKING_GRID.shape, dtype=np.int16),
        weights,
    )
    tables = _tables(slip.reset_index(drop=True), facilities)
    matrix, _ = gridding_matrix("industrial", tables, inputs)
    point_shares, _ = point_allocation(tables, inputs, {"industrial": matrix})
    shares = point_shares.set_index("point_id")
    assert set(shares.index) == {"coal", "gas_only", "kiln"}
    assert shares.loc["coal", "share"] == pytest.approx(1.0)
    assert shares.loc["gas_only", "method"] == "same_family_facility"
    assert shares.loc["kiln", "method"] == "facility"
    assert 4 not in set(shares["district_id"])  # 라군 has no stack: its slip stays on the grid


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


def test_held_open_sea_mass_stays_at_sea_and_the_rest_follows_the_ports() -> None:
    # C22 (ships-and-flights-on-international-fuel): 2021 has 1 kg NOx at sea and 3 kg in the
    # port district. In a later year 1 kg is held and 1 kg is left for the ports.
    inputs = SpatialInputs(
        pd.DataFrame(
            {
                "district_id": [1, OPEN_SEA_ID],
                "province": ["도", "바다"],
                "district": ["가군", "바다"],
            }
        ),
        np.zeros(WORKING_GRID.shape, dtype=np.int16),
        pd.DataFrame(),
    )
    rules = _rules(
        {"group_id": "ships", "allocation_geometry": "grid", "district_basis": "capss",
         "surrogate_id": "ships"}
    )  # fmt: skip
    shares = {"ships": np.tile([0.75, 0.25], (len(INMAP_POLLUTANTS), 1))}
    patterns = open_sea_patterns(shares, ["ships"], inputs)
    nox = INMAP_POLLUTANTS.index("NOx")
    assert patterns["ships"].at_sea[nox].tolist() == [0.0, 1.0]
    assert patterns["ships"].rest[nox].tolist() == [1.0, 0.0]
    matrix = sparse.csr_matrix(([1.0, 1.0], ([0, 1], [3, 9])), shape=(2, EMISSIONS_GRID.size))
    stacks = stack_maps(pd.DataFrame(columns=["point_id", "group_id", "district_id", "share", "method"]),
                        inputs.district_ids, rules)  # fmt: skip
    mass = pd.DataFrame({"NOx": [2.0]}, index=["ships"])
    held = pd.DataFrame({"NOx": [1.0]}, index=["ships"])
    grid, _, by_district, _ = allocate(
        mass, rules, shares, stacks, {"ships": matrix}, held, patterns
    )
    assert by_district["ships"][nox].tolist() == [1.0, 1.0]
    assert grid["NOx"][9] == pytest.approx(1.0)  # the open sea's cell
    assert grid["NOx"].sum() == pytest.approx(2.0)  # mass conserved
    # In 2021 the held kg is the CAPSS open-sea kg, so the pattern is the plain shares.
    _, _, base, _ = allocate(
        pd.DataFrame({"NOx": [4.0]}, index=["ships"]), rules, shares, stacks, {"ships": matrix},
        pd.DataFrame({"NOx": [1.0]}, index=["ships"]), patterns,
    )  # fmt: skip
    assert base["ships"][nox] == pytest.approx(4.0 * shares["ships"][nox])
    # Without a held value the group keeps its shares (no CAPSS mass at sea to hold, say).
    _, _, plain, _ = allocate(mass, rules, shares, stacks, {"ships": matrix}, None, patterns)
    assert plain["ships"][nox] == pytest.approx(2.0 * shares["ships"][nox])
    # Held mass with no open-sea share to put it on is refused rather than lost.
    inland = {"ships": np.tile([1.0, 0.0], (len(INMAP_POLLUTANTS), 1))}
    with pytest.raises(AllocationError, match="no open-sea share"):
        allocate(mass, rules, inland, stacks, {"ships": matrix}, held,
                 open_sea_patterns(inland, ["ships"], inputs))  # fmt: skip


def test_stack_height_scale_changes_heights_and_not_masses() -> None:
    # P19 (stack-height-sensitivity): the sensitivity run scales every stack's height.
    stack = {"longitude": 127.0, "latitude": 37.0, **{c: 2.0 for c in STACK_PARAMETERS}}
    point_shares = pd.DataFrame(
        [
            {"group_id": "pwr_coal", "point_id": "p", "method": "facility", "share": 1.0},
            {"group_id": "pwr_coal", "point_id": "q", "method": "surrogate_located", "share": 1.0},
        ]
    ).assign(district_id=1, facility_type="power_coal", **stack)
    point_shares.loc[0, "stack_height_m"] = 150.0
    active = pd.DataFrame({"group_id": ["pwr_coal"], "allocation_geometry": "point"})
    stacks = stack_maps(point_shares, np.array([1]), active)
    point_mass = np.arange(1.0, 1.0 + 2 * len(INMAP_POLLUTANTS)).reshape(-1, 2)
    plain = stack_points(stacks, point_mass).set_index("point_id")
    taller = stack_points(stacks, point_mass, 1.3).set_index("point_id")
    assert taller["height"].tolist() == pytest.approx([195.0, 2.6])
    assert plain["height"].tolist() == pytest.approx([150.0, 2.0])
    pd.testing.assert_frame_equal(taller.drop(columns="height"), plain.drop(columns="height"))


def _grid_group_allocation(
    capss: pd.DataFrame,
    rules: pd.DataFrame,
    cells: dict[str, int],
    mass: pd.DataFrame,
    dust_fraction: np.ndarray | None = None,
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], np.ndarray]:
    """Allocate ``mass`` of grid groups in one district, each surrogate of ``cells`` in its cell.

    Uses the packaged surrogate table, so gap-filling orders are the real ones.
    """
    district_mass = capss_district_mass(capss, load_ef_tables().capss_rules, CATEGORY_RULES)
    check_placements(placed_groups(district_mass), rules)
    tables = SpatialTables(
        **{**vars(_tables(rules)), "surrogates": load_spatial_tables().surrogates}
    )
    weights = pd.DataFrame(
        {
            "surrogate_id": list(cells),
            "district_id": 1,
            "cell": list(cells.values()),
            "weight": 1.0,
        }
    )
    inputs = SpatialInputs(
        _districts("가군"), np.zeros(WORKING_GRID.shape, dtype=np.int16), weights, dust_fraction
    )
    fractions = placement_fractions(district_mass, inputs)
    shares, _ = district_shares(district_mass, tables, inputs)
    targets = {k.removeprefix("surrogate:") for f in fractions.values() for k in f if ":" in k}
    matrices = {
        sid: gridding_matrix(sid, tables, inputs)[0]
        for sid in set(rules["surrogate_id"]) | targets
    }
    point_shares, _ = point_allocation(tables, inputs, matrices, fractions)
    stacks = stack_maps(point_shares, inputs.district_ids, rules, fractions)
    grid, _, _, removed = allocate(
        mass, rules, shares, stacks, matrices, dust_fraction=inputs.dust_fraction
    )
    return fractions, grid, removed


def _source_row(
    level1: str, level2: str, level3: str, fuel: str, **kg: float
) -> dict[str, object]:
    return {**_capss_row("가군", level2, level3, **kg), "capss_level1": level1, "capss_fuel": fuel}


def test_each_vessel_class_follows_its_own_ais_layer() -> None:
    # P8 (ships-near-coast-and-at-sea): cargo ships follow the commercial AIS layer, passenger
    # ships the passenger layer, and fishing boats the fishing layer. Each takes its CAPSS share
    # of its group's district mass. Leisure boats stay with their group, on the fishing layer.
    ships = "비도로이동오염원"
    capss = pd.DataFrame(
        [
            _source_row(ships, "선박", "화물", "중유 등", NOx=30.0),
            _source_row(ships, "선박", "여객", "경유", NOx=10.0),
            _source_row(ships, "선박", "어선", "경유", NOx=6.0),
            _source_row(ships, "선박", "레저", "휘발유", NOx=2.0),
        ]
    )
    rules = _rules(
        {"group_id": "trn_shipping", "allocation_geometry": "grid", "district_basis": "capss",
         "surrogate_id": "ships_commercial"},
        {"group_id": "trn_shipping_fishing_leisure", "allocation_geometry": "grid",
         "district_basis": "capss", "surrogate_id": "ships_fishing"},
    )  # fmt: skip
    cells = {"ships_commercial": 1, "ships_passenger": 2, "ships_fishing": 3}
    mass = pd.DataFrame(
        {"NOx": [100.0, 40.0]}, index=["trn_shipping", "trn_shipping_fishing_leisure"]
    )
    fractions, grid, _ = _grid_group_allocation(capss, rules, cells, mass)
    nox = INMAP_POLLUTANTS.index("NOx")
    assert set(fractions["trn_shipping"]) == {"surrogate:ships_passenger"}
    assert fractions["trn_shipping"]["surrogate:ships_passenger"][nox, 0] == pytest.approx(0.25)
    assert "trn_shipping_fishing_leisure" not in fractions
    assert grid["NOx"][[1, 2, 3]].tolist() == pytest.approx([75.0, 25.0, 40.0])
    packaged = load_spatial_tables().rules.set_index("group_id")["surrogate_id"]
    assert packaged["trn_shipping"] == "ships_commercial"
    assert packaged["trn_shipping_fishing_leisure"] == "ships_fishing"


def test_charcoal_kilns_and_open_burning_leave_population() -> None:
    # P20 (rural-burning-off-population): within oth_population_scaled, charcoal kilns go on
    # forest land and open burning of household waste on cropland. Meat grilling stays on
    # population.
    burning = "생물성 연소"
    capss = pd.DataFrame(
        [
            _source_row(burning, "숯가마", "숯가마", "-", PM25=6.0),
            _source_row(burning, "노천 소각", "생활폐기물 소각", "-", PM25=3.0),
            _source_row(burning, "고기 및 생선구이", "돼지고기", "-", PM25=1.0),
        ]
    )
    rules = _rules(
        {"group_id": "oth_population_scaled", "allocation_geometry": "grid",
         "district_basis": "capss", "surrogate_id": "population"}
    )  # fmt: skip
    mass = pd.DataFrame({"PM2.5": [100.0]}, index=["oth_population_scaled"])
    cells = {"population": 1, "forest_or_industrial": 2, "cropland": 3}
    fractions, grid, _ = _grid_group_allocation(capss, rules, cells, mass)
    assert set(fractions["oth_population_scaled"]) == {
        "surrogate:forest_or_industrial",
        "surrogate:cropland",
    }
    assert grid["PM2.5"][[1, 2, 3]].tolist() == pytest.approx([10.0, 60.0, 30.0])
    # A district with no forest puts its kilns on industrial land.
    cells = {"population": 1, "industrial": 4, "cropland": 3}
    _, grid, _ = _grid_group_allocation(capss, rules, cells, mass)
    assert grid["PM2.5"][4] == pytest.approx(60.0)


def test_fugitive_dust_on_a_forest_cell_keeps_five_percent() -> None:
    # P21 (fugitive-dust-transport-fraction): fugitive dust reaches InMAP times its cell's
    # transportable fraction (0.05 on tree cover), and the rest is counted as not transported,
    # so grid + not transported = the group's mass.
    capss = pd.DataFrame([_source_row("비산먼지", "건설공사", "비주거시설", "-", PM25=8.0)])
    rules = _rules(
        {"group_id": "oth_construction_dust", "allocation_geometry": "grid",
         "district_basis": "capss", "surrogate_id": "builtup"}
    )  # fmt: skip
    mass = pd.DataFrame({"PM2.5": [100.0]}, index=["oth_construction_dust"])
    transport = np.ones(EMISSIONS_GRID.size)
    transport[5] = 0.05
    fractions, grid, removed = _grid_group_allocation(
        capss, rules, {"builtup": 5}, mass, transport
    )
    pm = INMAP_POLLUTANTS.index("PM2.5")
    assert set(fractions["oth_construction_dust"]) == {"dust"}
    assert grid["PM2.5"][5] == pytest.approx(5.0)
    assert removed[pm] == pytest.approx(95.0)
    assert grid["PM2.5"].sum() + removed.sum() == pytest.approx(100.0)
    # Without the cells' fractions, dust rows are refused rather than gridded whole.
    with pytest.raises(AllocationError, match="transportable fractions"):
        _grid_group_allocation(capss, rules, {"builtup": 5}, mass)
