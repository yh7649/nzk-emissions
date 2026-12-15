from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("geopandas")
pytest.importorskip("rasterio")

import rasterio  # noqa: E402
from rasterio.transform import from_origin  # noqa: E402
from scipy import ndimage  # noqa: E402

from nzk_emissions.spatial import surrogates  # noqa: E402
from nzk_emissions.spatial.allocation import SpatialInputs, gridding_matrix  # noqa: E402
from nzk_emissions.spatial.districts import Districts  # noqa: E402
from nzk_emissions.spatial.grid import Grid  # noqa: E402
from nzk_emissions.spatial.rules import load_spatial_tables, surrogate_gap_fill_order  # noqa: E402
from nzk_emissions.spatial.surrogates import (  # noqa: E402
    AIS_SPIKE_FLOOR,
    AIS_SPIKE_RATIO,
    DUST_TRANSPORT_FRACTION,
    drop_ais_spikes,
    dust_transport_fraction,
    regrid_by_area,
    snap_to_water,
    water_surface,
    way_traffic,
)


def test_one_way_ways_take_half_the_class_traffic_and_ramps_none() -> None:
    road_weights = load_spatial_tables().road_weights
    assert not road_weights["fclass"].str.endswith("_link").any()
    roads = pd.DataFrame(
        {
            "fclass": ["motorway", "motorway", "motorway", "motorway_link", "residential"],
            "oneway": ["F", "T", "B", "F", "B"],
        }
    )
    motorway = float(road_weights.set_index("fclass").loc["motorway", "aadt_veh_per_day"])
    residential = float(road_weights.set_index("fclass").loc["residential", "aadt_veh_per_day"])
    np.testing.assert_allclose(
        way_traffic(roads, road_weights),
        [motorway / 2, motorway / 2, motorway, 0.0, residential],
    )


# A shipping lane across a 9-pixel-wide raster whose values rise and fall by less than 100x
# from pixel to pixel, so it runs gradually into the empty water at its ends.
LANE = [5.0, 400.0, 30_000.0, 2_000_000.0, 2_500_000.0, 40_000.0, 600.0, 8.0, 0.0]


def test_a_lone_ais_spike_is_dropped_but_a_lone_ship_and_a_gradual_lane_are_kept() -> None:
    density = np.zeros((9, 9))
    density[1, 1] = 385_000.0  # a stationary transmitter beside empty water
    density[1, 6] = 3.0  # a few positions in empty water
    density[5] = LANE
    clean, spikes = drop_ais_spikes(density, groups=True)
    assert spikes.sum() == 1 and spikes[1, 1]
    assert clean[1, 1] == 0.0
    np.testing.assert_array_equal(np.where(spikes, 0.0, density), clean)


@pytest.mark.parametrize("groups", [True, False])
def test_a_lone_ais_spike_is_judged_by_its_largest_neighbour(groups: bool) -> None:
    # Each spike stands alone, so both rules give the single-pixel result: a spike more than
    # 100 times its largest neighbour (at least one count) is dropped.
    density = np.zeros((7, 16))
    density[3, 1] = 385_000.0  # neighbours empty: dropped
    density[3, 4], density[2, 4] = 9_000.0, 70.0  # 129 times its neighbour: dropped
    density[3, 8], density[2, 8] = 9_000.0, 90.0  # exactly 100 times its neighbour: kept
    # 128 times its neighbour: dropped. The neighbour is kept, as it lies below a step.
    density[3, 11], density[2, 11] = 385_000.0, 3_000.0
    density[0, 15] = 385_000.0  # on the edge, where the pixels beyond count as empty: dropped
    _, spikes = drop_ais_spikes(density, groups=groups)
    around = np.ones((3, 3), dtype=bool)
    around[1, 1] = False
    neighbours = ndimage.maximum_filter(density, footprint=around, mode="constant", cval=0.0)
    single_pixel = density > AIS_SPIKE_RATIO * np.maximum(neighbours, AIS_SPIKE_FLOOR)
    np.testing.assert_array_equal(spikes, single_pixel)
    assert spikes[3, 1] and spikes[3, 4] and spikes[3, 11] and spikes[0, 15]
    assert spikes.sum() == 4


def test_touching_ais_spikes_are_dropped_as_one_group() -> None:
    density = np.zeros((8, 8))
    density[1, 1:3] = [390_000.0, 391_000.0]  # two spikes side by side
    density[4:6, 4:7] = 384_000.0  # a block of six
    density[5, 7] = 2.0  # a few positions beside the block, far less than 1/100 of it
    _, spikes = drop_ais_spikes(density, groups=True)
    assert spikes[1, 1:3].all()
    assert spikes[4:6, 4:7].all()
    assert spikes.sum() == 8


def test_the_single_pixel_rule_keeps_touching_spikes() -> None:
    # The rule for the layers outside AIS_SPIKE_GROUP_CLASSES: each spike is judged on its own,
    # so two spikes side by side keep each other.
    density = np.zeros((8, 8))
    density[1, 1:3] = [390_000.0, 391_000.0]
    density[5, 5] = 385_000.0
    clean, spikes = drop_ais_spikes(density, groups=False)
    assert spikes.sum() == 1 and spikes[5, 5]
    np.testing.assert_array_equal(clean[1, 1:3], density[1, 1:3])


@pytest.mark.parametrize("flip", [False, True])
def test_a_gradual_lane_along_a_diagonal_is_kept(flip: bool) -> None:
    # Touching pixels on either diagonal are linked, so a lane running corner to corner joins
    # the empty water at its ends like a lane along a row.
    lane = np.diag(LANE)
    density = np.fliplr(lane) if flip else lane
    _, spikes = drop_ais_spikes(density, groups=True)
    assert not spikes.any()


def test_touching_spikes_beside_a_quiet_lane_pixel_are_dropped() -> None:
    # The lane pixel beside them (400 counts) is under 1/100 of the spikes, so it is not in
    # their group. Grouping every pixel above 100 counts together would put the spikes and the
    # lane in one group and keep the spikes.
    density = np.zeros((9, 9))
    density[5] = LANE
    density[3:5, 0] = 388_000.0
    _, spikes = drop_ais_spikes(density, groups=True)
    assert spikes[3:5, 0].all()
    assert spikes.sum() == 2


def test_touching_spikes_beside_a_busy_lane_pixel_are_kept() -> None:
    # A known limit: a lane pixel above 1/100 of the spikes joins their group, the group then
    # runs down the lane into empty water, and the spikes are kept.
    density = np.zeros((9, 9))
    density[5] = LANE
    density[4, 0:2] = 388_000.0  # touching the lane's 30,000 at a corner
    _, spikes = drop_ais_spikes(density, groups=True)
    assert not spikes.any()


def test_an_ais_pixel_is_spread_over_the_working_pixels_it_covers() -> None:
    grid = Grid(west=0.0, north=1.0, dx=0.002, nx=5, ny=5)
    values = np.zeros((2, 2))
    values[0, 0] = 1.0  # covers 0-0.005 E and 0.995-1.0 N
    spread = regrid_by_area(values, from_origin(0.0, 1.0, 0.005, 0.005), grid)
    shares = np.array([0.4, 0.4, 0.2])
    np.testing.assert_allclose(spread[:3, :3], np.outer(shares, shares))
    assert spread.sum() == pytest.approx(1.0)
    # Four AIS pixels cover the 5 x 5 working pixels exactly, so no value is lost.
    values[:] = 1.0
    assert regrid_by_area(
        values, from_origin(0.0, 1.0, 0.005, 0.005), grid
    ).sum() == pytest.approx(4.0)


def test_an_ais_raster_off_the_grid_lines_keeps_its_value_inside_the_grid() -> None:
    # The real AIS rasters start 0.00031 degrees west and 0.00265 degrees north of the grid lines.
    grid = Grid(west=0.0, north=1.0, dx=0.002, nx=10, ny=10)
    west, north = -0.00031, 1.00265
    values = np.arange(1.0, 26.0).reshape(5, 5)
    spread = regrid_by_area(values, from_origin(west, north, 0.005, 0.005), grid)
    # Each working pixel takes value / 25 per 0.002 x 0.002 degrees it shares with an AIS pixel,
    # so the grid holds the AIS value of the area they share.
    ais_area = 0.005 * 0.005
    expected = 0.0
    for row in range(5):
        for col in range(5):
            lon = (max(west + col * 0.005, 0.0), min(west + (col + 1) * 0.005, 0.02))
            lat = (max(north - (row + 1) * 0.005, 0.98), min(north - row * 0.005, 1.0))
            shared = max(lon[1] - lon[0], 0.0) * max(lat[1] - lat[0], 0.0)
            expected += values[row, col] * shared / ais_area
    assert spread.sum() == pytest.approx(expected)
    # The working pixel at 0.990-0.992 N, 0.006-0.008 E lies wholly inside the AIS pixel at
    # 0.98765-0.99265 N, 0.00469-0.00969 E (row 2, column 1), so it takes 0.4 x 0.4 of its value.
    assert spread[4, 3] == pytest.approx(values[2, 1] * 0.4 * 0.4)


def test_snapping_moves_coastal_land_to_the_district_water_and_drops_land_farther_inland() -> None:
    # District 1 has land (columns 0-3) and water (columns 4-5). District 3's water (column 6)
    # touches district 1's coast in row 0. District 2 is inland, all land. 0 is outside Korea.
    raster = np.array(
        [
            [1, 1, 1, 1, 1, 1, 3, 0],
            [1, 1, 1, 1, 1, 1, 3, 0],
            [2, 2, 2, 1, 1, 1, 3, 0],
        ],
        dtype=np.int16,
    )
    land = np.zeros(raster.shape, dtype=bool)
    land[:, :4] = True
    density = np.zeros(raster.shape, dtype=float)
    density[0, 3] = 5.0  # a quay of district 1
    density[1, 0] = 2.0  # district 1 land four pixels from its water
    density[2, 1] = 7.0  # district 2's river, which counts as land
    density[1, 7] = 9.0  # outside Korea
    grid = Grid(west=0.0, north=1.0, dx=0.002, nx=8, ny=3)  # pixels about 0.22 km wide
    snapped = snap_to_water(density, raster, land, grid, reach_km=0.5)
    assert snapped[(raster == 1) & land].sum() == 0.0
    assert snapped[0, 4] == pytest.approx(5.0)  # the quay's nearest water pixel of district 1
    assert snapped[(raster == 1) & ~land].sum() == pytest.approx(5.0)  # the far pixel dropped
    assert snapped[:, 6].sum() == 0.0  # never another district's water
    assert snapped[2, 1] == pytest.approx(7.0)  # no water in district 2, so it stays
    assert snapped[:, 7].sum() == 0.0
    # With a longer reach the far pixel moves too.
    far = snap_to_water(density, raster, land, grid, reach_km=2.0)
    assert far[(raster == 1) & ~land].sum() == pytest.approx(7.0)


def test_ship_density_on_an_island_moves_to_its_own_districts_water() -> None:
    # District 4 (no districts 1 to 3) has a mainland in columns 0-1 and an island in column 6,
    # with its water between them: each land pixel's density goes to the water next to it.
    raster = np.full((2, 8), 4, dtype=np.int16)
    raster[:, 7] = 0
    land = np.zeros(raster.shape, dtype=bool)
    land[:, :2] = True
    land[:, 6] = True
    density = np.zeros(raster.shape, dtype=float)
    density[0, 1] = 5.0  # a mainland quay
    density[1, 6] = 3.0  # an island quay
    density[0, 7] = 9.0  # outside Korea
    grid = Grid(west=0.0, north=1.0, dx=0.002, nx=8, ny=2)  # pixels about 0.22 km wide
    snapped = snap_to_water(density, raster, land, grid, reach_km=0.5)
    assert snapped[land].sum() == 0.0
    assert snapped[0, 2] == pytest.approx(5.0)
    assert snapped[1, 5] == pytest.approx(3.0)
    assert snapped.sum() == pytest.approx(8.0)


def _coast(grid: Grid) -> Districts:
    """One district, land in columns 0-6 and water in columns 7-9, and a foreign last row."""
    raster = np.ones(grid.shape, dtype=np.int16)
    raster[-1, :] = 0
    land = np.zeros(grid.shape, dtype=bool)
    land[:, :7] = True
    return Districts(table=pd.DataFrame(), raster=raster, land=land)


def test_the_ship_surface_never_puts_ships_on_land_in_a_district_with_water(
    tmp_path, monkeypatch
) -> None:
    grid = Grid(west=0.0, north=1.0, dx=0.002, nx=10, ny=10)
    districts = _coast(grid)
    # A 4 x 4 AIS raster of 0.005-degree pixels over the same 0.02 x 0.02 degrees. Every pixel
    # holds ships, including the ones over land far from the water.
    tif = tmp_path / "ais.tif"
    with rasterio.open(
        tif,
        "w",
        driver="GTiff",
        height=4,
        width=4,
        count=1,
        dtype="int32",
        crs="EPSG:4326",
        transform=from_origin(0.0, 1.0, 0.005, 0.005),
        nodata=2147483647,
    ) as out:
        out.write(np.full((1, 4, 4), 10, dtype=np.int32))
    monkeypatch.setattr(surrogates, "load_sources", lambda: None)
    monkeypatch.setattr(surrogates, "source_path", lambda sources, file_id, raw_dir: tif)
    monkeypatch.setattr(surrogates, "_ship_window", lambda archive, cache_dir: archive)
    monkeypatch.setattr(surrogates, "ship_share_inside_grid", lambda density, transform, eez: 1.0)
    surface, inside, spikes = surrogates._ship_layer(
        "ship_fishing", tmp_path, tmp_path, districts, None, grid
    )
    # The layer keeps its raw AIS counts (allocation.py normalizes them per district).
    assert surface.sum() > 1.0
    assert surface[districts.land].sum() == 0.0
    assert surface[districts.raster == 0].sum() == 0.0
    assert inside == 1.0
    assert spikes["pixels"] == 0


def test_a_district_whose_water_has_no_ais_spreads_its_ships_over_that_water() -> None:
    grid = Grid(west=0.0, north=1.0, dx=0.002, nx=10, ny=10)
    districts = _coast(grid)
    water = water_surface(districts)
    assert water[districts.land].sum() == 0.0
    assert water[districts.raster == 0].sum() == 0.0
    assert water.sum() == ((districts.raster > 0) & ~districts.land).sum()

    # P8: each ship surrogate is one vessel class's AIS layer, and each falls back to water
    # before land.
    tables = load_spatial_tables()
    ships = tables.surrogates.loc[tables.surrogates["kind"] == "ship_density"]
    assert dict(zip(ships["surrogate_id"], ships["source_file_ids"])) == {
        "ships_commercial": "ship_commercial",
        "ships_passenger": "ship_passenger",
        "ships_fishing": "ship_fishing",
    }
    for surrogate_id in ships["surrogate_id"]:
        order = surrogate_gap_fill_order(tables.surrogates, surrogate_id)
        assert order[1] == "water" and order.index("water") < order.index("uniform")
    raster = np.array([[1, 1], [2, 2]], dtype=np.int16)
    weights = pd.DataFrame(
        {
            "surrogate_id": ["ships_fishing", "water", "water", "uniform", "uniform"],
            "district_id": [2, 1, 1, 1, 1],
            "cell": [30, 10, 11, 20, 21],
            "weight": [1.0, 1.0, 3.0, 1.0, 1.0],
        }
    )
    table = pd.DataFrame(
        {"district_id": [1, 2], "province": ["도", "도"], "district": ["가", "나"]}
    )
    matrix, picks = gridding_matrix("ships_fishing", tables, SpatialInputs(table, raster, weights))
    assert picks.set_index("district_id")["used_surrogate_id"].to_dict() == {
        1: "water",
        2: "ships_fishing",
    }
    assert matrix.toarray()[0, [20, 21]].sum() == 0.0


def test_a_cells_dust_transport_fraction_is_the_area_mean_of_its_land_cover() -> None:
    # P21 (fugitive-dust-transport-fraction): a 2 x 2 cell grid, each cell 5 x 5 working pixels.
    grid = Grid(west=0.0, north=1.0, dx=0.01, nx=2, ny=2)
    land_cover = np.zeros((10, 10), dtype=int)
    land_cover[:5, :5] = 10  # tree cover
    land_cover[:5, 5:] = 40  # cropland
    land_cover[5:, 5:8] = 10  # three fifths tree cover, two fifths built-up
    land_cover[5:, 8:] = 50
    fraction = np.vectorize(lambda c: DUST_TRANSPORT_FRACTION.get(c, 0.0))(land_cover)
    cells = dust_transport_fraction(fraction, (fraction > 0).astype(float), grid)
    assert cells[0].tolist() == pytest.approx([0.05, 0.85])
    # The bottom-left cell has no WorldCover class and keeps all its dust.
    assert cells[1].tolist() == pytest.approx([1.0, 0.6 * 0.05 + 0.4 * 0.40])
