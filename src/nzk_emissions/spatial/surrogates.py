"""Build the surrogate weights, which say how much of each map layer lies in each district's cells.

A surrogate is a map layer that stands in for where emissions happen inside a district:
population for homes, road traffic for cars, industrial land for factories, ship tracks for
ships. Every layer is first accumulated on the 0.002-degree working grid, then summed into
(district, 0.01-degree cell) pairs. Weights are stored raw. ``allocation.py`` normalizes them
within each district and walks the surrogate gap-filling order (primary,
secondary, ..., uniform) when a district has none of a layer. One vintage of each layer serves
every year. This is the slow step (about 7 GB of memory). It runs only when the weights are
missing or older than the spatial reference tables.

Reads: the map layers under ``data/raw/spatial/`` (``sources.py``), the spatial tables
(``rules.py``), and CAPSS 2021 (``data/raw/capss/``, fetched by ``run/input_files.py``) for the
ship class mix.
Writes: files in ``data/interim/spatial/``. ``gcam_kaist_surrogate_weights.parquet``,
``gcam_kaist_spatial_districts.csv`` and ``gcam_kaist_district_raster.npy`` are read by
``allocation.load_spatial_inputs``. ``gcam_kaist_land_raster.npy``,
``gcam_kaist_surrogate_coverage.csv``, ``gcam_kaist_ship_class_mix.csv`` and
``gcam_kaist_surrogates.metadata.json`` are diagnostics. ``shipdensity/`` is a cache of the
clipped AIS rasters.
Decisions: P4 (one-map-vintage), P5 (spatial-surrogates), P6 (road-traffic-weights), P8
(ships-near-coast-and-at-sea)
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
from datetime import datetime, timezone
import json
from pathlib import Path
import zipfile

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import rasterio
from rasterio import features
from rasterio.windows import from_bounds
from scipy import ndimage
import shapely

from nzk_emissions.config.constants import FINE_FACTOR
from nzk_emissions.config.paths import (
    DEFAULT_CAPSS_PATH,
    REFERENCE_DIR,
    SPATIAL_INTERIM_DIR,
    SPATIAL_RAW_DIR,
)
from nzk_emissions.factors.mapping import load_capss
from nzk_emissions.spatial.districts import OPEN_SEA_ID, Districts, build_districts
from nzk_emissions.spatial.grid import (
    EMISSIONS_GRID,
    WORKING_GRID,
    Grid,
)
from nzk_emissions.spatial.rules import load_spatial_tables
from nzk_emissions.spatial.sources import load_sources, source_path

WEIGHTS_FILENAME = "gcam_kaist_surrogate_weights.parquet"
COVERAGE_FILENAME = "gcam_kaist_surrogate_coverage.csv"
DISTRICTS_FILENAME = "gcam_kaist_spatial_districts.csv"
DISTRICT_RASTER_FILENAME = "gcam_kaist_district_raster.npy"
LAND_RASTER_FILENAME = "gcam_kaist_land_raster.npy"
SHIP_MIX_FILENAME = "gcam_kaist_ship_class_mix.csv"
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
# P8 (ships-near-coast-and-at-sea): the AIS ship-density layer for each CAPSS 선박 (ships)
# vessel class: fishing (어선), passenger (여객) and cargo (화물).
SHIP_CLASSES = {"ship_fishing": "어선", "ship_passenger": "여객", "ship_commercial": "화물"}
# OpenStreetMap lines (roads and other line layers) are cut into pieces no longer than one
# working-grid pixel (0.002 degrees), so each piece's length lands in the pixel of its midpoint.
SEGMENT_DEGREES = 0.002
# The AIS rasters are clipped to the Korean EEZ extent (Marine Regions v12 bounds,
# rounded outward), wider than the emissions grid.
SHIP_CLIP_BOUNDS = (122.5, 28.0, 134.0, 40.0)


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


def _road_layers(raw_dir: Path, road_weights: pd.DataFrame) -> dict[str, np.ndarray]:
    """Road traffic surfaces: road length x traffic, for all vehicles and per vehicle type.

    P6 (road-traffic-weights): each OpenStreetMap road class (``fclass``) carries an average
    daily traffic (vehicles per day) and the shares of light-duty vehicles, heavy-duty vehicles
    and buses (``gcam_kaist_road_class_weights.csv``). A road piece's weight is its length (km)
    x its class's traffic x the vehicle type's share, so an expressway outweighs a farm road.
    """
    roads = _osm(raw_dir, OSM_LAYERS["roads"][0], columns=["fclass"])
    roads = roads.loc[roads["fclass"].isin(road_weights["fclass"])].reset_index(drop=True)
    weights = road_weights.set_index("fclass")
    aadt = roads["fclass"].map(weights["aadt_veh_per_day"].astype(float)).to_numpy()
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


def ship_share_inside_grid(clipped: Path, eez: gpd.GeoDataFrame) -> float:
    """Share of a vessel class's EEZ ship density that lies inside the emissions grid."""
    with rasterio.open(clipped) as source:
        density = np.clip(source.read(1).astype(float), 0, None)
        transform = source.transform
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


def ship_class_mix(capss: pd.DataFrame) -> pd.Series:
    """National CAPSS 2021 NOx share of each vessel class.

    The three AIS layers are combined in these proportions, so the ship surrogate follows the
    vessel classes that emit most. NOx is used as the weight for every
    pollutant.
    """
    ships = capss.loc[capss["capss_level2"] == "선박"]
    nox = ships.groupby("capss_level3")["NOx"].sum()
    mix = pd.Series({layer: float(nox.get(cls, 0.0)) for layer, cls in SHIP_CLASSES.items()})
    if mix.sum() <= 0:
        raise ValueError("CAPSS has no ship NOx to weight the AIS layers")
    return mix / mix.sum()


def _ships(
    raw_dir: Path,
    cache_dir: Path,
    mix: pd.Series,
    korean_water: np.ndarray,
    eez: gpd.GeoDataFrame,
) -> tuple[np.ndarray, dict[str, float]]:
    """The ship surface: each vessel class's AIS density on Korean water, mixed by CAPSS NOx.

    Each class's density is normalized to sum to one before mixing, so the mix, not the AIS
    counts, sets how much each class weighs. Also returns the share of each class's EEZ
    activity that lies inside the grid (the rest is outside the grid box and is not allocated).
    """
    sources = load_sources()
    total = np.zeros(WORKING_GRID.shape)
    inside: dict[str, float] = {}
    for file_id, share in mix.items():
        clipped = _ship_window(source_path(sources, file_id, raw_dir), cache_dir)
        inside[file_id] = ship_share_inside_grid(clipped, eez)
        density = _bin_raster(clipped, {"d": lambda v: np.clip(v, 0, None)})["d"]
        # Only water assigned to a district or to the open sea (districts.py) counts.
        density = np.where(korean_water, density, 0.0)
        if density.sum() > 0:
            total += share * density / density.sum()
    inside["nox_weighted_mix"] = float(sum(mix[f] * inside[f] for f in mix.index))
    return total, inside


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


def build_surrogates(  # noqa: PLR0912
    *,
    raw_dir: Path = SPATIAL_RAW_DIR,
    reference_dir: Path = REFERENCE_DIR,
    capss_path: Path = DEFAULT_CAPSS_PATH,
    output_dir: Path = SPATIAL_INTERIM_DIR,
) -> dict[str, object]:
    """Build every surrogate in ``gcam_kaist_spatial_surrogates.csv`` and write the weights.

    P4 (one-map-vintage): one set of weights serves every year. P5 (spatial-surrogates): each
    row of the surrogate table names its layer (``kind``), its source files and a selector.
    """
    tables = load_spatial_tables(reference_dir)
    sources = load_sources(reference_dir)
    districts = build_districts(raw_dir)
    korean_water = (districts.raster > 0) & ~districts.land
    mix = ship_class_mix(load_capss(capss_path))
    eez = gpd.read_file(source_path(sources, "eez_kor", raw_dir)).to_crs(4326)
    ship_inside: dict[str, float] = {}

    surfaces: dict[str, np.ndarray] = {}
    # Land-cover surrogates (cropland, built-up, ...) share the same six WorldCover tiles, so
    # each tile is read once for all of them. The selector lists the WorldCover classes.
    landcover = tables.surrogates.loc[tables.surrogates["kind"] == "landcover"]
    if not landcover.empty:
        classes = {
            row.surrogate_id: {int(c) for c in row.selector.split("|")}
            for row in landcover.itertuples(index=False)
        }
        tiles = sorted({f for ids in landcover["source_file_ids"] for f in ids.split("|")})
        for surrogate_id in classes:
            surfaces[surrogate_id] = np.zeros(WORKING_GRID.shape)
        for tile in tiles:
            binned = _bin_raster(
                source_path(sources, tile, raw_dir),
                {sid: (lambda v, c=cls: np.isin(v, list(c))) for sid, cls in classes.items()},
                overview_level=WORLDCOVER_OVERVIEW,
            )
            for surrogate_id, surface in binned.items():
                surfaces[surrogate_id] += surface

    # Every other surrogate kind is built on its own, but the road layers are built together.
    roads = tables.surrogates.loc[tables.surrogates["kind"] == "osm_roads"]
    road_surfaces = _road_layers(raw_dir, tables.road_weights) if not roads.empty else {}
    for row in tables.surrogates.itertuples(index=False):
        if row.kind == "landcover":
            continue
        if row.kind == "raster_sum":
            path = source_path(sources, row.source_file_ids, raw_dir)
            surfaces[row.surrogate_id] = _bin_raster(path, {"v": lambda v: np.clip(v, 0, None)})[
                "v"
            ]
        elif row.kind == "osm_roads":
            surfaces[row.surrogate_id] = road_surfaces[row.selector]
        elif row.kind == "osm_polygons":
            surfaces[row.surrogate_id] = _osm_polygons(raw_dir, row.selector)
        elif row.kind == "osm_points":
            surfaces[row.surrogate_id] = _osm_points(raw_dir, row.selector)
        elif row.kind == "osm_lines":
            surfaces[row.surrogate_id] = _osm_lines(raw_dir, row.selector)
        elif row.kind == "ship_density":
            surfaces[row.surrogate_id], ship_inside = _ships(
                raw_dir, output_dir / "shipdensity", mix, korean_water, eez
            )
        elif row.kind == "uniform":
            # The end of every gap-filling order: every land pixel and every open-sea pixel weighs the same.
            surfaces[row.surrogate_id] = (
                districts.land | (districts.raster == OPEN_SEA_ID)
            ).astype(float)

    weights = pd.concat(
        [district_cell_weights(surfaces[sid], districts, sid) for sid in surfaces],
        ignore_index=True,
    )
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
    mix.rename("nox_share").rename_axis("file_id").reset_index().to_csv(
        output_dir / SHIP_MIX_FILENAME, index=False
    )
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
        for sid in surfaces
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
        "surrogates": sorted(surfaces),
        "districts_without_weight": missing,
        "ship_class_mix": {k: round(float(v), 4) for k, v in mix.items()},
        "ship_density_share_of_eez_inside_grid": {k: round(v, 4) for k, v in ship_inside.items()},
        "ship_weight_share_beyond_12nmi": round(
            float(
                weights.loc[
                    (weights["surrogate_id"] == "ships") & (weights["district_id"] == OPEN_SEA_ID),
                    "weight",
                ].sum()
                / max(weights.loc[weights["surrogate_id"] == "ships", "weight"].sum(), 1e-300)
            ),
            4,
        ),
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
    parser.add_argument("--capss", type=Path, default=DEFAULT_CAPSS_PATH)
    parser.add_argument("--output-dir", type=Path, default=SPATIAL_INTERIM_DIR)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    result = build_surrogates(
        raw_dir=args.raw_dir, capss_path=args.capss, output_dir=args.output_dir
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
