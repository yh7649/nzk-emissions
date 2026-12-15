"""Build the surrogate weights, which say how much of each map layer lies in each district's cells.

A surrogate is a map layer that stands in for where emissions happen inside a district:
population for homes, road traffic for cars, industrial land for factories, ship tracks for
ships. Every layer is first accumulated on the 0.002-degree working grid, then summed into
(district, 0.01-degree cell) pairs. Weights are stored raw. ``allocation.py`` normalizes them
within each district and walks the surrogate gap-filling order (primary,
secondary, ..., uniform) when a district has none of a layer. One vintage of each layer serves
every year. This is the slow step (about 5 GB of memory). It runs only when the weights are
missing or older than the spatial reference tables.

Reads: the map layers under ``data/raw/spatial/`` (``sources.py``) and the spatial tables
(``rules.py``).
Writes: files in ``data/interim/spatial/``. ``gcam_kaist_surrogate_weights.parquet``,
``gcam_kaist_spatial_districts.csv``, ``gcam_kaist_district_raster.npy`` and
``gcam_kaist_dust_transport_fraction.npy`` are read by ``allocation.load_spatial_inputs``.
``gcam_kaist_land_raster.npy``, ``gcam_kaist_surrogate_coverage.csv`` and
``gcam_kaist_surrogates.metadata.json`` are diagnostics (the metadata counts the AIS pixels the
spike rule drops). ``shipdensity/`` is a cache of the clipped AIS rasters.
Decisions: P4 (one-map-vintage), P5 (spatial-surrogates), P6 (road-traffic-weights), P8
(ships-near-coast-and-at-sea), P20 (rural-burning-off-population), P21
(fugitive-dust-transport-fraction)
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import datetime, timezone
import json
from pathlib import Path
from typing import TYPE_CHECKING
import zipfile

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import rasterio
from rasterio import features
from rasterio.windows import from_bounds
from scipy import ndimage, sparse
from scipy.sparse import csgraph
import shapely

from nzk_emissions.config.constants import FINE_FACTOR
from nzk_emissions.config.paths import (
    REFERENCE_DIR,
    SPATIAL_INTERIM_DIR,
    SPATIAL_RAW_DIR,
)
from nzk_emissions.spatial.districts import OPEN_SEA_ID, Districts, build_districts
from nzk_emissions.spatial.grid import (
    EMISSIONS_GRID,
    WORKING_GRID,
    Grid,
)
from nzk_emissions.spatial.rules import load_spatial_tables
from nzk_emissions.spatial.sources import load_sources, source_path

if TYPE_CHECKING:
    from affine import Affine

WEIGHTS_FILENAME = "gcam_kaist_surrogate_weights.parquet"
COVERAGE_FILENAME = "gcam_kaist_surrogate_coverage.csv"
DISTRICTS_FILENAME = "gcam_kaist_spatial_districts.csv"
DISTRICT_RASTER_FILENAME = "gcam_kaist_district_raster.npy"
LAND_RASTER_FILENAME = "gcam_kaist_land_raster.npy"
DUST_FRACTION_FILENAME = "gcam_kaist_dust_transport_fraction.npy"
METADATA_FILENAME = "gcam_kaist_surrogates.metadata.json"
# ESA WorldCover is a 10 m raster. Its overview level 2 (8x coarser, about 0.00067 degrees)
# still gives nine samples per working pixel and is far faster to read.
WORLDCOVER_OVERVIEW = 2
# The shapefiles inside the Geofabrik OpenStreetMap extract that each layer selector reads.
OSM_LAYERS = {
    "landuse": ["gis_osm_landuse_a_free_1"],
    "transport": ["gis_osm_transport_a_free_1", "gis_osm_transport_free_1"],
    "traffic": ["gis_osm_traffic_free_1", "gis_osm_traffic_a_free_1"],
    "railways": ["gis_osm_railways_free_1"],
    "roads": ["gis_osm_roads_free_1"],
}
# P21 (fugitive-dust-transport-fraction): the share of fugitive dust that escapes the land cover
# it is raised over, per ESA WorldCover v200 class. The values are Cowherd and Pace's (2002)
# transportable fractions as tabulated by Countess (2003, EPA Emission Inventory Conference,
# https://gaftp.epa.gov/Air/nei/ei_conference/EI12/fugdust/countess.pdf): barren and water 0.97,
# crops 0.85, grasses 0.70, urban 0.40, scrub and sparse vegetation 0.30, forest 0.05. EPA's
# 2022v1 modeling platform applies a land-cover transportable fraction to all fugitive dust (US
# EPA 2024, Dust emissions in the 2022v1 emissions modeling platform). The mapping of WorldCover
# classes to those land covers is Claude's, on the project owner's delegation, to review.
DUST_TRANSPORT_FRACTION = {
    10: 0.05,  # tree cover: forest
    95: 0.05,  # mangroves: forest
    20: 0.30,  # shrubland: scrub
    100: 0.30,  # moss and lichen: sparse vegetation
    30: 0.70,  # grassland: grasses
    90: 0.70,  # herbaceous wetland: grasses
    40: 0.85,  # cropland: agricultural crops
    50: 0.40,  # built-up: urban
    60: 0.97,  # bare or sparse vegetation: barren
    70: 0.97,  # snow and ice: barren
    80: 0.97,  # permanent water bodies: water
}
# OpenStreetMap lines (roads and other line layers) are cut into pieces no longer than one
# working-grid pixel (0.002 degrees), so each piece's length lands in the pixel of its midpoint.
SEGMENT_DEGREES = 0.002
# The AIS rasters are clipped to the Korean EEZ extent (Marine Regions v12 bounds,
# rounded outward), wider than the emissions grid.
SHIP_CLIP_BOUNDS = (122.5, 28.0, 134.0, 40.0)
# P8 (ships-near-coast-and-at-sea): an AIS pixel more than this many times each of its 8
# neighbours is taken for a signal that is not ship traffic, and is dropped (``drop_ais_spikes``).
# The fishing layer holds about 1,560 pixels of 381,000-394,000 counts beside empty water: 1,305
# alone and 254 in 80 groups of 2 to 51 pixels. Their cause is not known. EPA removed buoys and
# other signals that do not move under their own power before gridding its 2017 ship emissions.
AIS_SPIKE_RATIO = 100.0
# P8 (ships-near-coast-and-at-sea): in these AIS layers a group of touching spikes is dropped as
# one (``drop_ais_spikes`` with ``groups``), so the fishing spikes that touch each other go too.
# The other layers use the single-pixel rule. On the commercial layer the group rule would also
# drop lane segments (32% of its weight inside Korea, against 6.8%). Whether commercial needs a
# rule of its own is open for the project owner.
AIS_SPIKE_GROUP_CLASSES = ("ship_fishing",)
# A neighbour counts as at least one AIS position, the smallest nonzero count, so a lone pixel
# of a few positions in empty water is kept as a ship, not dropped as a spike.
AIS_SPIKE_FLOOR = 1.0
# P8 (ships-near-coast-and-at-sea): AIS density on a district's land moves to the district's
# nearest water pixel only if that pixel is this close (km). This is how the code reads "coastal
# land": the land part of an AIS pixel that straddles the coast lies within one AIS pixel
# (0.005 degrees, about 0.5 km) of the water, and the same again allows for position error and
# boundary lines. Density farther inland (most of 김포시's, for example) is dropped, not carried
# tens of km to the sea.
SNAP_REACH_KM = 1.0
# P6 (road-traffic-weights): MOLIT's daily traffic counts both directions, but OpenStreetMap draws
# a divided road as two one-way ways, one per carriageway. The Geofabrik roads layer marks those
# F or T in its oneway field (B for two-way), and each one carries half its class's traffic.
ONE_WAY = {"F", "T"}


def _bin_raster(
    path: str | Path,
    layers: dict[str, Callable[[np.ndarray], np.ndarray]],
    grid: Grid = WORKING_GRID,
    overview_level: int | None = None,
    block_rows: int = 1024,
) -> dict[str, np.ndarray]:
    """Sum per-pixel weights of a lon/lat raster onto ``grid`` by pixel center.

    ``layers`` maps a name to a function that turns raster values into weights (for example
    "is this land-cover class cropland?"), so one pass over a large raster serves several layers.
    The raster is read in blocks of rows to keep memory down, and nodata counts as zero.
    """
    totals = {name: np.zeros(grid.size, dtype=np.float64) for name in layers}
    options = {} if overview_level is None else {"overview_level": overview_level}
    with rasterio.open(path, **options) as source:
        window = from_bounds(grid.west, grid.south, grid.east, grid.north, source.transform)
        window = (
            window.round_offsets()
            .round_lengths()
            .intersection(rasterio.windows.Window(0, 0, source.width, source.height))
        )
        nodata = source.nodata
        col_off, row_off = int(window.col_off), int(window.row_off)
        cols = np.arange(col_off, col_off + int(window.width))
        lon = source.transform.c + (cols + 0.5) * source.transform.a
        grid_cols = grid.cols(lon)
        col_ok = (grid_cols >= 0) & (grid_cols < grid.nx)
        for start in range(0, int(window.height), block_rows):
            height = min(block_rows, int(window.height) - start)
            block = rasterio.windows.Window(col_off, row_off + start, int(window.width), height)
            values = source.read(1, window=block)
            if nodata is not None:
                values = np.where(values == nodata, 0, values)
            rows = np.arange(row_off + start, row_off + start + height)
            lat = source.transform.f + (rows + 0.5) * source.transform.e
            grid_rows = grid.rows(lat)
            row_ok = (grid_rows >= 0) & (grid_rows < grid.ny)
            if not row_ok.any():
                continue
            index = grid_rows[row_ok, None] * grid.nx + grid_cols[None, col_ok]
            values = values[row_ok][:, col_ok]
            for name, weight in layers.items():
                w = weight(values).astype(np.float64)
                keep = w != 0
                totals[name] += np.bincount(index[keep], weights=w[keep], minlength=grid.size)
    return {name: total.reshape(grid.shape) for name, total in totals.items()}


def _osm(raw_dir: Path, layer: str, **kwargs: object) -> pd.DataFrame:
    """One shapefile of the OpenStreetMap extract, read straight from the zip."""
    sources = load_sources()
    archive = source_path(sources, "osm_korea", raw_dir)
    return pyogrio.read_dataframe(f"/vsizip/{archive}/{layer}.shp", **kwargs)


def _segments(geometries: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Midpoint longitude, latitude, length in km, and source index of every segment."""
    # Split multi-lines into lines, then cut each line so no segment is longer than a pixel.
    parts, owner = shapely.get_parts(geometries, return_index=True)
    parts = shapely.segmentize(parts, SEGMENT_DEGREES)
    coords, part = shapely.get_coordinates(parts, return_index=True)
    # Consecutive coordinates of the same line form a segment, but pairs across two lines do not.
    same = part[1:] == part[:-1]
    start, end = coords[:-1][same], coords[1:][same]
    mid = (start + end) / 2
    # Degrees to km: about 111.32 km per degree of longitude x cos(lat), 110.57 per degree of
    # latitude. Short segments make this flat-earth length accurate enough.
    dx = (end[:, 0] - start[:, 0]) * 111.32 * np.cos(np.radians(mid[:, 1]))
    dy = (end[:, 1] - start[:, 1]) * 110.57
    return mid[:, 0], mid[:, 1], np.hypot(dx, dy), owner[part[:-1][same]]


def way_traffic(roads: pd.DataFrame, road_weights: pd.DataFrame) -> np.ndarray:
    """Daily traffic (vehicles per day) on each OpenStreetMap way, from its class and direction.

    P6 (road-traffic-weights): a way takes its class's traffic from the road class table, and
    a one-way way (``ONE_WAY``) half of it. A class the table leaves out carries none. The ramps
    (``motorway_link`` and the other ``*_link`` classes) are left out until a source gives their
    traffic, because the class value would give a ramp its mainline's traffic.
    """
    aadt = roads["fclass"].map(road_weights.set_index("fclass")["aadt_veh_per_day"].astype(float))
    aadt = aadt.fillna(0.0).to_numpy()
    return np.where(roads["oneway"].isin(ONE_WAY).to_numpy(), aadt / 2, aadt)


def _road_layers(raw_dir: Path, road_weights: pd.DataFrame) -> dict[str, np.ndarray]:
    """Road traffic surfaces: road length x traffic, for all vehicles and per vehicle type.

    P6 (road-traffic-weights): each OpenStreetMap road class (``fclass``) carries an average
    daily traffic (vehicles per day) and the shares of light-duty vehicles, heavy-duty vehicles
    and buses (``gcam_kaist_road_class_weights.csv``). A road piece's weight is its length (km)
    x its way's traffic (``way_traffic``) x the vehicle type's share, so an expressway outweighs
    a farm road.
    """
    roads = _osm(raw_dir, OSM_LAYERS["roads"][0], columns=["fclass", "oneway"])
    roads = roads.loc[roads["fclass"].isin(road_weights["fclass"])].reset_index(drop=True)
    weights = road_weights.set_index("fclass")
    aadt = way_traffic(roads, road_weights)
    shares = {
        selector: roads["fclass"].map(weights[f"{selector}_share"].astype(float)).to_numpy()
        for selector in ("ldv", "hdv", "bus")
    }
    shares["all"] = np.ones(len(roads))
    lon, lat, length, owner = _segments(roads.geometry.to_numpy())
    return {
        selector: WORKING_GRID.accumulate(lon, lat, length * aadt[owner] * share[owner])
        for selector, share in shares.items()
    }


def _selector(text: str) -> tuple[str, set[str]]:
    """Split a surrogate's selector, ``layer:class1|class2``, into the layer and its classes."""
    layer, _, classes = text.partition(":")
    return layer, set(classes.split("|"))


def _osm_polygons(raw_dir: Path, selector: str) -> np.ndarray:
    """Surface of OpenStreetMap areas (for example industrial land): 1 per pixel they touch.

    Points of the same classes (a feature mapped as a point, not an area) count 1 in their pixel.
    """
    layer, classes = _selector(selector)
    total = np.zeros(WORKING_GRID.shape)
    for name in OSM_LAYERS[layer]:
        frame = _osm(raw_dir, name, columns=["fclass"])
        frame = frame.loc[frame["fclass"].isin(classes)]
        polygons = frame.loc[frame.geom_type.isin(["Polygon", "MultiPolygon"])]
        points = frame.loc[frame.geom_type == "Point"]
        if not polygons.empty:
            total += features.rasterize(
                ((geom, 1) for geom in polygons.geometry),
                out_shape=WORKING_GRID.shape,
                transform=WORKING_GRID.transform,
                all_touched=True,
                dtype="uint8",
            )
        if not points.empty:
            total += WORKING_GRID.accumulate(
                points.geometry.x.to_numpy(), points.geometry.y.to_numpy(), np.ones(len(points))
            )
    return total


def _osm_points(raw_dir: Path, selector: str) -> np.ndarray:
    """Count of OpenStreetMap features (for example fuel stations) per pixel, one each."""
    layer, classes = _selector(selector)
    total = np.zeros(WORKING_GRID.shape)
    for name in OSM_LAYERS[layer]:
        frame = _osm(raw_dir, name, columns=["fclass"])
        frame = frame.loc[frame["fclass"].isin(classes)]
        if frame.empty:
            continue
        points = frame.geometry.representative_point()
        total += WORKING_GRID.accumulate(
            points.x.to_numpy(), points.y.to_numpy(), np.ones(len(points))
        )
    return total


def _osm_lines(raw_dir: Path, selector: str) -> np.ndarray:
    """Length (km) of OpenStreetMap lines (for example railways) per pixel."""
    layer, classes = _selector(selector)
    frame = _osm(raw_dir, OSM_LAYERS[layer][0], columns=["fclass"])
    frame = frame.loc[frame["fclass"].isin(classes)]
    lon, lat, length, _ = _segments(frame.geometry.to_numpy())
    return WORKING_GRID.accumulate(lon, lat, length)


def _ship_window(archive: Path, cache_dir: Path) -> Path:
    """Clip the global AIS raster in ``archive`` to the Korean EEZ extent, once.

    The clip is wider than the emissions grid so the build can report how much ship
    activity in the EEZ falls outside the grid (P8, ships-near-coast-and-at-sea).
    """
    cache = cache_dir / f"{archive.stem}_eez.tif"
    if cache.exists():
        return cache
    cache_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as handle:
        member = next(n for n in handle.namelist() if n.lower().endswith(".tif"))
    with rasterio.open(f"/vsizip/{archive}/{member}") as source:
        window = from_bounds(*SHIP_CLIP_BOUNDS, source.transform).round_offsets().round_lengths()
        data = source.read(1, window=window)
        profile = source.profile.copy()
        profile.update(
            driver="GTiff",
            width=data.shape[1],
            height=data.shape[0],
            transform=source.window_transform(window),
            compress="deflate",
            tiled=False,
        )
        profile.pop("blockxsize", None)
        profile.pop("blockysize", None)
    partial = cache.with_suffix(".part.tif")
    with rasterio.open(partial, "w", **profile) as target:
        target.write(data, 1)
    partial.rename(cache)
    return cache


def drop_ais_spikes(density: np.ndarray, *, groups: bool) -> tuple[np.ndarray, np.ndarray]:
    """The AIS density without its spikes, and where the spikes were.

    P8 (ships-near-coast-and-at-sea): a pixel is a spike when it is more than
    ``AIS_SPIKE_RATIO`` times the largest of its 8 neighbours (taken as at least
    ``AIS_SPIKE_FLOOR``).

    With ``groups``, spikes are judged as groups of touching pixels. Two touching pixels (8
    directions) are in one group unless one is more than ``AIS_SPIKE_RATIO`` times the other.
    So every pixel just outside a group is more than ``AIS_SPIKE_RATIO`` times lower or higher
    than the group pixel it touches. A group is a spike when all of them are lower: no pixel in
    it has a neighbour more than ``AIS_SPIKE_RATIO`` times higher. A lone pixel gets the
    single-pixel result. A lane whose values fall off gradually joins the empty water around it
    and is kept.

    The rule runs on the AIS raster itself, before any regridding. Pixels beyond the edge of
    the clipped raster count as empty.
    """
    # One ring of empty pixels stands for what lies beyond the raster edge.
    padded = np.pad(density, 1)
    ny, nx = padded.shape
    floored = np.maximum(padded, AIS_SPIKE_FLOOR)
    around = np.ones((3, 3), dtype=bool)
    around[1, 1] = False
    neighbours = ndimage.maximum_filter(padded, footprint=around, mode="constant", cval=0.0)
    if not groups:
        spikes = (padded > AIS_SPIKE_RATIO * np.maximum(neighbours, AIS_SPIKE_FLOOR))[1:-1, 1:-1]
        return np.where(spikes, 0.0, density), spikes
    # Two pixels at or below ratio x floor are never a step apart, so touching ones are joined
    # by labelling. Only the pixels above it need a graph of their own links.
    tall = padded > AIS_SPIKE_RATIO * AIS_SPIKE_FLOOR
    low, n_low = ndimage.label(~tall, structure=np.ones((3, 3), dtype=bool))
    node = low - 1
    node[tall] = n_low + np.arange(np.count_nonzero(tall))
    starts, ends = [], []
    for dy, dx in ((0, 1), (1, 0), (1, 1), (1, -1)):
        here = (slice(0, ny - dy), slice(max(0, -dx), nx - max(0, dx)))
        there = (slice(dy, ny), slice(max(0, dx), nx - max(0, -dx)))
        linked = (
            (tall[here] | tall[there])
            & (padded[here] <= AIS_SPIKE_RATIO * floored[there])
            & (padded[there] <= AIS_SPIKE_RATIO * floored[here])
        )
        starts.append(node[here][linked])
        ends.append(node[there][linked])
    start, end = np.concatenate(starts), np.concatenate(ends)
    n_nodes = n_low + np.count_nonzero(tall)
    links = sparse.coo_matrix(
        (np.ones(start.size, dtype=np.int8), (start, end)), shape=(n_nodes, n_nodes)
    )
    _, group_of_node = csgraph.connected_components(links, directed=False)
    group = group_of_node[node]
    kept = np.zeros(group_of_node.max() + 1, dtype=bool)
    kept[group[neighbours > AIS_SPIKE_RATIO * floored]] = True  # groups below a step
    kept[group[0, 0]] = True  # the empty ring beyond the edge
    spikes = ~kept[group[1:-1, 1:-1]]
    return np.where(spikes, 0.0, density), spikes


def read_ais(clipped: Path, *, groups: bool) -> tuple[np.ndarray, Affine, dict[str, float]]:
    """A clipped AIS raster with nodata and negatives as zero and its spikes dropped.

    ``groups`` picks the spike rule (``drop_ais_spikes``). Also returns the raster's transform and what the spike rule removed: the number of pixels
    and their share of the raster's total density.
    """
    with rasterio.open(clipped) as source:
        density = source.read(1).astype(float)
        nodata = source.nodata
        transform = source.transform
    if nodata is not None:
        density[density == nodata] = 0.0
    density[~np.isfinite(density)] = 0.0
    density = np.clip(density, 0, None)
    clean, spikes = drop_ais_spikes(density, groups=groups)
    total = density.sum()
    removed = {
        "pixels": int(spikes.sum()),
        "weight_share": float(density[spikes].sum() / total) if total > 0 else 0.0,
    }
    return clean, transform, removed


def _overlap(source_edges: np.ndarray, target_edges: np.ndarray) -> sparse.csr_matrix:
    """Share of each source interval that lies in each target interval (target x source).

    Both edge arrays increase. A source interval partly outside the targets keeps only the part
    inside.
    """
    width = np.diff(source_edges)
    first = np.searchsorted(target_edges, source_edges[:-1], side="right") - 1
    # A source interval reaches at most this many target intervals past the one holding its start.
    reach = int(np.ceil(width.max() / np.diff(target_edges).min())) + 1
    rows, cols, shares = [], [], []
    for step in range(reach + 1):
        target = first + step
        ok = np.flatnonzero((target >= 0) & (target < len(target_edges) - 1))
        lo = np.maximum(source_edges[ok], target_edges[target[ok]])
        hi = np.minimum(source_edges[ok + 1], target_edges[target[ok] + 1])
        share = (hi - lo) / width[ok]
        keep = share > 0
        rows.append(target[ok][keep])
        cols.append(ok[keep])
        shares.append(share[keep])
    return sparse.csr_matrix(
        (np.concatenate(shares), (np.concatenate(rows), np.concatenate(cols))),
        shape=(len(target_edges) - 1, len(source_edges) - 1),
    )


def regrid_by_area(values: np.ndarray, transform: Affine, grid: Grid = WORKING_GRID) -> np.ndarray:
    """Spread a north-up lon/lat raster onto ``grid``, each pixel by the share of it each cell holds.

    P8 (ships-near-coast-and-at-sea): an AIS pixel (0.005 degrees) covers parts of several
    working-grid pixels (0.002 degrees), and each gets its share of the value by area, so a pixel
    that straddles the coast puts part of its value on the water side. Areas are measured in
    degrees, which is exact for longitude and, within one pixel, close enough for latitude.
    """
    ny, nx = values.shape
    lon_edges = transform.c + np.arange(nx + 1) * transform.a
    # Latitude falls row by row. Its negative rises, as _overlap needs.
    lat_edges = -(transform.f + np.arange(ny + 1) * transform.e)
    by_lon = _overlap(lon_edges, grid.west + np.arange(grid.nx + 1) * grid.dx)
    by_lat = _overlap(lat_edges, -(grid.north - np.arange(grid.ny + 1) * grid.dx))
    rows_done = np.asarray(by_lat @ values)
    return np.asarray(by_lon @ rows_done.T).T


def snap_to_water(
    surface: np.ndarray,
    raster: np.ndarray,
    land: np.ndarray,
    grid: Grid = WORKING_GRID,
    reach_km: float = SNAP_REACH_KM,
) -> np.ndarray:
    """Keep ship density only in Korea and off the land of every district that has water.

    P8 (ships-near-coast-and-at-sea): AIS positions at quays, and the land part of AIS pixels
    that straddle the coast, fall on land pixels. Each such pixel's density moves to the
    nearest water pixel of the same district, never to another district's water, if that
    pixel lies within ``reach_km``. Density on land farther from the district's water is
    dropped. A district with no water pixels (an inland one) keeps its density on the land
    pixels where it falls. Density outside every district (foreign land and water) is dropped.
    """
    out = np.where(raster > 0, surface, 0.0)
    on_land = land & (out > 0)
    water = (raster > 0) & ~land
    # Pixel size in km (north-south, east-west), so "nearest" is measured in km.
    lat_mid = np.radians((grid.north + grid.south) / 2)
    sampling = (grid.dx * 110.57, grid.dx * 111.32 * np.cos(lat_mid))
    # Every district's bounding box (its rows and columns), found in one pass over the raster
    # instead of one pass per district. The list starts at district 1, hence the - 1.
    boxes = ndimage.find_objects(raster)
    for district_id in np.unique(raster[on_land]):
        box = boxes[district_id - 1]
        own = raster[box] == district_id
        own_water = own & water[box]
        if not own_water.any():
            continue
        distance, (near_row, near_col) = ndimage.distance_transform_edt(
            ~own_water, sampling=sampling, return_indices=True
        )
        local = out[box]  # a view, so changes land in ``out``
        from_land = on_land[box] & own
        from_row, from_col = np.nonzero(from_land & (distance <= reach_km))
        moved = local[from_row, from_col].copy()
        local[from_land] = 0.0
        np.add.at(local, (near_row[from_row, from_col], near_col[from_row, from_col]), moved)
    return out


def water_surface(districts: Districts) -> np.ndarray:
    """1 on every water pixel of a district (its water within 12 nmi, or the open sea), else 0.

    P8 (ships-near-coast-and-at-sea): the ``water`` surrogate, where ships go in a district
    whose water has no AIS, before they would fall back to its land.
    """
    return ((districts.raster > 0) & ~districts.land).astype(float)


def ship_share_inside_grid(density: np.ndarray, transform: Affine, eez: gpd.GeoDataFrame) -> float:
    """Share of a vessel class's EEZ ship density, without its spikes, inside the emissions grid."""
    in_eez = features.rasterize(
        ((geom, 1) for geom in eez.geometry),
        out_shape=density.shape,
        transform=transform,
        fill=0,
        dtype="uint8",
    ).astype(bool)
    lon = transform.c + (np.arange(density.shape[1]) + 0.5) * transform.a
    lat = transform.f + (np.arange(density.shape[0]) + 0.5) * transform.e
    in_grid = ((lat >= EMISSIONS_GRID.south) & (lat <= EMISSIONS_GRID.north))[:, None] & (
        (lon >= EMISSIONS_GRID.west) & (lon <= EMISSIONS_GRID.east)
    )[None, :]
    total = density[in_eez].sum()
    return float(density[in_eez & in_grid].sum() / total) if total > 0 else float("nan")


def _ship_layer(
    file_id: str,
    raw_dir: Path,
    cache_dir: Path,
    districts: Districts,
    eez: gpd.GeoDataFrame,
    grid: Grid = WORKING_GRID,
) -> tuple[np.ndarray, float, dict[str, float]]:
    """The surface of one vessel class's AIS layer in Korea.

    P8 (ships-near-coast-and-at-sea): each ship group, and each vessel class the category
    placement table names, follows its own AIS layer. The raster loses its spikes, is spread
    over the working grid by area and has its density on coastal land moved to the district's
    water and the rest of its land density dropped (``snap_to_water``). Also returns the share
    of the layer's EEZ activity that lies inside the grid (the rest is outside the grid box and
    is not allocated) and what the spike rule removed.
    """
    clipped = _ship_window(source_path(load_sources(), file_id, raw_dir), cache_dir)
    values, transform, spikes = read_ais(clipped, groups=file_id in AIS_SPIKE_GROUP_CLASSES)
    inside = ship_share_inside_grid(values, transform, eez)
    density = snap_to_water(
        regrid_by_area(values, transform, grid), districts.raster, districts.land, grid
    )
    return density, inside, spikes


def dust_transport_fraction(
    fraction_sum: np.ndarray, samples: np.ndarray, grid: Grid = EMISSIONS_GRID
) -> np.ndarray:
    """Each cell of ``grid``'s transportable fraction of fugitive dust.

    P21 (fugitive-dust-transport-fraction): the mean of ``DUST_TRANSPORT_FRACTION`` over the
    WorldCover samples in the cell, so each land cover counts by its area. ``fraction_sum`` and
    ``samples`` are sums of the samples' fractions and of the samples on the grid
    ``FINE_FACTOR`` times finer. A cell with no WorldCover class keeps all its dust (1.0).
    """
    ny, nx = grid.shape

    def by_cell(values: np.ndarray) -> np.ndarray:
        return values.reshape(ny, FINE_FACTOR, nx, FINE_FACTOR).sum(axis=(1, 3))

    total, count = by_cell(fraction_sum), by_cell(samples)
    return np.divide(total, count, out=np.ones_like(total), where=count > 0)


def coastal_gaps(districts: Districts, ring_km: float = 1.0) -> dict[str, float]:
    """Water pixels next to Korean land that no district or the sea took.

    These should all lie along the DMZ and the North Korean coast, north of 37.6 N.
    """
    lat_mid = np.radians((WORKING_GRID.north + WORKING_GRID.south) / 2)
    sampling = (WORKING_GRID.dx * 110.57, WORKING_GRID.dx * 111.32 * np.cos(lat_mid))
    distance = ndimage.distance_transform_edt(~districts.land, sampling=sampling)
    ring = ~districts.land & (distance <= ring_km)
    gaps = ring & (districts.raster == 0)
    rows = np.nonzero(gaps)[0]
    north = WORKING_GRID.lat_centers()[rows] >= 37.6
    return {
        "ring_pixels": int(ring.sum()),
        "assigned_share": float(1 - gaps.sum() / ring.sum()),
        "unassigned_pixels": int(gaps.sum()),
        "unassigned_share_north_of_37_6": float(north.mean()) if len(rows) else 1.0,
    }


def district_cell_weights(
    surface: np.ndarray, districts: Districts, surrogate_id: str
) -> pd.DataFrame:
    """Sum a working-grid surface into (district, emissions-grid cell) weights.

    A 0.01-degree cell on a district border is split: each district gets the weight of its own
    pixels in that cell.
    """
    flat = surface.ravel()
    ids = districts.raster.ravel()
    keep = np.flatnonzero((flat > 0) & (ids > 0))
    # Working-grid pixel -> the emissions-grid cell that holds it (FINE_FACTOR pixels per cell
    # side).
    rows, cols = np.divmod(keep, WORKING_GRID.nx)
    cells = (rows // FINE_FACTOR) * EMISSIONS_GRID.nx + cols // FINE_FACTOR
    frame = pd.DataFrame(
        {
            "district_id": ids[keep].astype(np.int16),
            "cell": cells.astype(np.int32),
            "w": flat[keep],
        }
    )
    out = frame.groupby(["district_id", "cell"], as_index=False)["w"].sum()
    out.insert(0, "surrogate_id", surrogate_id)
    return out.rename(columns={"w": "weight"})


def build_surrogates(  # noqa: PLR0912, PLR0915
    *,
    raw_dir: Path = SPATIAL_RAW_DIR,
    reference_dir: Path = REFERENCE_DIR,
    output_dir: Path = SPATIAL_INTERIM_DIR,
) -> dict[str, object]:
    """Build every surrogate in ``gcam_kaist_spatial_surrogates.csv`` and write the weights.

    P4 (one-map-vintage): one set of weights serves every year. P5 (spatial-surrogates): each
    row of the surrogate table names its layer (``kind``), its source files and a selector.
    P21 (fugitive-dust-transport-fraction): the WorldCover pass also gives each grid cell its
    transportable fraction of fugitive dust (``dust_transport_fraction``).
    """
    tables = load_spatial_tables(reference_dir)
    sources = load_sources(reference_dir)
    districts = build_districts(raw_dir)
    eez = gpd.read_file(source_path(sources, "eez_kor", raw_dir)).to_crs(4326)
    ship_inside: dict[str, float] = {}
    ship_spikes: dict[str, dict[str, float]] = {}

    surfaces: dict[str, np.ndarray] = {}
    # Land-cover surrogates (cropland, built-up, ...) share the same six WorldCover tiles, so
    # each tile is read once for all of them. The selector lists the WorldCover classes. The
    # same pass sums every sample's dust transportable fraction and counts the samples (P21).
    landcover = tables.surrogates.loc[tables.surrogates["kind"] == "landcover"]
    lookup = np.zeros(256)
    for worldcover_class, fraction in DUST_TRANSPORT_FRACTION.items():
        lookup[worldcover_class] = fraction
    dust = {"fraction_sum": np.zeros(WORKING_GRID.shape), "samples": np.zeros(WORKING_GRID.shape)}
    if not landcover.empty:
        classes = {
            row.surrogate_id: {int(c) for c in row.selector.split("|")}
            for row in landcover.itertuples(index=False)
        }
        tiles = sorted({f for ids in landcover["source_file_ids"] for f in ids.split("|")})
        for surrogate_id in classes:
            surfaces[surrogate_id] = np.zeros(WORKING_GRID.shape)
        layers: dict[str, Callable[[np.ndarray], np.ndarray]] = {
            sid: (lambda v, c=cls: np.isin(v, list(c))) for sid, cls in classes.items()
        }
        layers["fraction_sum"] = lambda v: lookup[v]
        layers["samples"] = lambda v: lookup[v] > 0
        for tile in tiles:
            binned = _bin_raster(
                source_path(sources, tile, raw_dir), layers, overview_level=WORLDCOVER_OVERVIEW
            )
            for name, surface in binned.items():
                (dust if name in dust else surfaces)[name] += surface
        del binned  # the last tile's layers, already added in
    dust_fraction = dust_transport_fraction(dust["fraction_sum"], dust["samples"])
    # Each surface is summed into (district, cell) weights as soon as it is complete, and the
    # full-resolution arrays (about 110 MB each) are let go once used, so they are not all held
    # in memory at once.
    weight_tables = {
        sid: district_cell_weights(surface, districts, sid) for sid, surface in surfaces.items()
    }
    del surfaces, dust

    # Every other surrogate kind is built on its own, but the road layers are built together.
    roads = tables.surrogates.loc[tables.surrogates["kind"] == "osm_roads"]
    road_surfaces = _road_layers(raw_dir, tables.road_weights) if not roads.empty else {}
    for row in tables.surrogates.itertuples(index=False):
        if row.kind == "raster_sum":
            path = source_path(sources, row.source_file_ids, raw_dir)
            surface = _bin_raster(path, {"v": lambda v: np.clip(v, 0, None)})["v"]
        elif row.kind == "osm_roads":
            surface = road_surfaces[row.selector]
        elif row.kind == "osm_polygons":
            surface = _osm_polygons(raw_dir, row.selector)
        elif row.kind == "osm_points":
            surface = _osm_points(raw_dir, row.selector)
        elif row.kind == "osm_lines":
            surface = _osm_lines(raw_dir, row.selector)
        elif row.kind == "ship_density":
            file_id = row.source_file_ids
            surface, ship_inside[file_id], ship_spikes[file_id] = _ship_layer(
                file_id, raw_dir, output_dir / "shipdensity", districts, eez
            )
        elif row.kind == "water":
            surface = water_surface(districts)
        elif row.kind == "uniform":
            # The end of every gap-filling order: every land pixel and every open-sea pixel weighs the same.
            surface = (districts.land | (districts.raster == OPEN_SEA_ID)).astype(float)
        else:
            continue  # landcover, done in the WorldCover pass above
        weight_tables[row.surrogate_id] = district_cell_weights(
            surface, districts, row.surrogate_id
        )

    weights = pd.concat(weight_tables.values(), ignore_index=True)
    # Per surrogate and district: total weight and number of cells. A district missing here has
    # none of that layer and falls back along the gap-filling order in allocation.py.
    coverage = (
        weights.groupby(["surrogate_id", "district_id"], as_index=False)
        .agg(weight=("weight", "sum"), cells=("cell", "size"))
        .merge(districts.table[["district_id", "province", "district"]], on="district_id")
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    weights.to_parquet(output_dir / WEIGHTS_FILENAME, index=False)
    coverage.to_csv(output_dir / COVERAGE_FILENAME, index=False)
    districts.table.to_csv(output_dir / DISTRICTS_FILENAME, index=False)
    np.save(output_dir / DISTRICT_RASTER_FILENAME, districts.raster)
    np.save(output_dir / LAND_RASTER_FILENAME, districts.land)
    np.save(output_dir / DUST_FRACTION_FILENAME, dust_fraction)
    # Diagnostics for the metadata: how many districts lack each layer, how much ship activity
    # lies outside the grid or beyond 12 nmi, and whether any coastal water went unassigned.
    missing = {
        sid: int(
            (
                ~districts.table["district_id"].isin(
                    coverage.loc[coverage["surrogate_id"] == sid, "district_id"]
                )
            ).sum()
        )
        for sid in weight_tables
    }
    metadata: dict[str, object] = {
        "dataset": "GCAM-KAIST spatial surrogate weights",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "emissions_grid": {
            "west": EMISSIONS_GRID.west,
            "south": EMISSIONS_GRID.south,
            "dx_degrees": EMISSIONS_GRID.dx,
            "nx": EMISSIONS_GRID.nx,
            "ny": EMISSIONS_GRID.ny,
        },
        "working_grid_dx_degrees": WORKING_GRID.dx,
        "districts": int(len(districts.table)),
        "surrogates": sorted(weight_tables),
        "districts_without_weight": missing,
        "ship_density_share_of_eez_inside_grid": {k: round(v, 4) for k, v in ship_inside.items()},
        "ais_spikes_removed": {
            k: {"pixels": v["pixels"], "weight_share": round(v["weight_share"], 4)}
            for k, v in ship_spikes.items()
        },
        "ship_weight_share_beyond_12nmi": {
            sid: round(
                float(
                    weights.loc[
                        (weights["surrogate_id"] == sid) & (weights["district_id"] == OPEN_SEA_ID),
                        "weight",
                    ].sum()
                    / max(weights.loc[weights["surrogate_id"] == sid, "weight"].sum(), 1e-300)
                ),
                4,
            )
            for sid in tables.surrogates.loc[
                tables.surrogates["kind"] == "ship_density", "surrogate_id"
            ]
        },
        "coastal_gaps": coastal_gaps(districts),
        "weight_rows": int(len(weights)),
    }
    (output_dir / METADATA_FILENAME).write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return metadata


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw-dir", type=Path, default=SPATIAL_RAW_DIR)
    parser.add_argument("--output-dir", type=Path, default=SPATIAL_INTERIM_DIR)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    result = build_surrogates(raw_dir=args.raw_dir, output_dir=args.output_dir)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
