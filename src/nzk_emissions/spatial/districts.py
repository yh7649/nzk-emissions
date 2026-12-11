"""Map every working-grid pixel to its district (시군구), including the coastal water.

CAPSS reports emissions per district (the 250 cities, counties and districts), and books ship
emissions either to a coastal district or to a pseudo-district called 바다 (sea). Land pixels take
their district from the 2021 boundaries (the 2021-10-01 행정동 file, dissolved to districts, so the
names match CAPSS 2021 one to one). Water inside the Korean EEZ takes the nearest district's id
when it lies within 12 nautical miles of that district's land, and the 바다 id beyond that.

Reads: the 2021 행정동 boundaries (``admdongkor_2021``), the Korean EEZ (``eez_kor``) and
Natural Earth countries (``naturalearth_admin0``), all under ``data/raw/spatial/``
(fetched by ``sources.py``).
Writes: nothing (a ``Districts`` object in memory, which ``surrogates.py`` saves for
``allocation.py``).
Decisions: P1 (grid-format-and-boundaries), P8 (ships-near-coast-and-at-sea)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from rasterio import features
from scipy import ndimage

from nzk_emissions.config.constants import OPEN_SEA_PROVINCE
from nzk_emissions.config.paths import SPATIAL_RAW_DIR
from nzk_emissions.spatial.grid import WORKING_GRID, Grid
from nzk_emissions.spatial.sources import load_sources, source_path

# The pseudo-district for open sea, beyond the water assigned to a coastal district. Its
# province name, OPEN_SEA_PROVINCE, is in config/constants.py.
OPEN_SEA_ID = 999
OPEN_SEA_DISTRICT = OPEN_SEA_PROVINCE
# P8 (ships-near-coast-and-at-sea): water this close to a district belongs to it (its ports,
# ferries and fishing): nearshore water, 12 nautical miles from land, in km.
NEARSHORE_WATER_KM = 22.224


class DistrictError(ValueError):
    """Raised when boundaries and CAPSS district names do not line up."""


@dataclass
class Districts:
    """The districts on the working grid: a table of names and pixel counts, and two rasters."""

    table: (
        pd.DataFrame
    )  # district_id, province, district, district_code, land_pixels, water_pixels
    raster: np.ndarray  # int16 district id per working-grid pixel, 0 outside Korea
    land: np.ndarray  # bool, inside a 2021 district polygon


def district_key(province: object, district: object) -> str:
    """The join key between CAPSS and the boundaries: province|district, with spaces removed."""
    return f"{str(province).strip()}|{str(district).replace(' ', '').strip()}"


def load_boundaries(path: Path) -> gpd.GeoDataFrame:
    """Dissolve the 행정동 file to districts and number them by statistical code."""
    dong = gpd.read_file(path)
    required = {"sgg", "sidonm", "sggnm", "geometry"}
    if not required.issubset(dong.columns):
        raise DistrictError(f"{path.name} lacks {sorted(required - set(dong.columns))}")
    dissolved = dong.dissolve(by=["sgg", "sidonm", "sggnm"], as_index=False)[
        ["sgg", "sidonm", "sggnm", "geometry"]
    ]
    # Number the districts 1, 2, ... in statistical-code order, and 0 means "no district".
    dissolved = dissolved.sort_values("sgg").reset_index(drop=True)
    dissolved["district_id"] = np.arange(1, len(dissolved) + 1, dtype=np.int16)
    if dissolved["district_id"].max() >= OPEN_SEA_ID:
        raise DistrictError("district ids would collide with the sea id")
    # The file's own fields (sgg, sidonm, sggnm) get this package's names on read.
    return dissolved.rename(
        columns={"sgg": "district_code", "sidonm": "province", "sggnm": "district"}
    )


def match_capss_names(boundaries: gpd.GeoDataFrame, capss_districts: pd.DataFrame) -> pd.Series:
    """Map every CAPSS (province, district) to a district id, and raise on any gap."""
    lookup = {
        district_key(s, g): int(i)
        for s, g, i in zip(
            boundaries["province"], boundaries["district"], boundaries["district_id"]
        )
    }
    lookup[district_key(OPEN_SEA_PROVINCE, OPEN_SEA_DISTRICT)] = OPEN_SEA_ID
    keys = [
        district_key(s, g)
        for s, g in zip(capss_districts["province"], capss_districts["district"])
    ]
    missing = sorted({k for k in keys if k not in lookup})
    if missing:
        raise DistrictError(f"CAPSS districts with no 2021 boundary: {missing}")
    return pd.Series([lookup[k] for k in keys], index=capss_districts.index, dtype="int16")


def rasterize_districts(boundaries: gpd.GeoDataFrame, grid: Grid = WORKING_GRID) -> np.ndarray:
    """District id of every land pixel (the polygon holding the pixel's center), 0 elsewhere."""
    shapes = ((geom, int(i)) for geom, i in zip(boundaries.geometry, boundaries["district_id"]))
    return features.rasterize(
        shapes, out_shape=grid.shape, transform=grid.transform, fill=0, dtype="int16"
    )


def _mask(geometries: gpd.GeoSeries, grid: Grid) -> np.ndarray:
    """True on every pixel the geometries touch at all."""
    return features.rasterize(
        ((geom, 1) for geom in geometries),
        out_shape=grid.shape,
        transform=grid.transform,
        fill=0,
        all_touched=True,
        dtype="uint8",
    ).astype(bool)


def assign_water(
    land_ids: np.ndarray,
    eez: gpd.GeoDataFrame,
    foreign_land: gpd.GeoDataFrame,
    grid: Grid = WORKING_GRID,
) -> np.ndarray:
    """Give Korean water the nearest district within 12 nmi, else the sea id.

    The EEZ polygon leaves out internal waters behind the straight baselines
    (Asan, Garorim and Cheonsu bays, for example), which hold major ports. Any
    water within 12 nmi that is not foreign land therefore counts as Korean too.
    """
    # Pixel size in km (north-south, east-west) at the grid's middle latitude, so distances
    # below are in km: a degree of latitude is about 110.57 km, of longitude 111.32 km x cos(lat).
    lat_mid = np.radians((grid.north + grid.south) / 2)
    sampling = (grid.dx * 110.57, grid.dx * 111.32 * np.cos(lat_mid))
    # For every non-land pixel: its distance to the nearest district land, and that district.
    distance, (rows, cols) = ndimage.distance_transform_edt(
        land_ids == 0, sampling=sampling, return_indices=True
    )
    nearest = land_ids[rows, cols]
    near = distance <= NEARSHORE_WATER_KM
    # Water is any non-district pixel that is not North Korean, Chinese or Japanese land.
    water = (land_ids == 0) & ~_mask(foreign_land.geometry, grid)
    eez_mask = _mask(eez.geometry, grid)
    ids = land_ids.copy()
    # Near water goes to the nearest district. Farther water inside the EEZ is the open sea (바다).
    # Water beyond both stays 0 and receives no emissions.
    ids[water & near] = nearest[water & near]
    ids[water & ~near & eez_mask] = OPEN_SEA_ID
    return ids


def load_foreign_land(path: Path) -> gpd.GeoDataFrame:
    """Land of the neighboring countries, whose coastal water must not count as Korean."""
    countries = gpd.read_file(f"zip://{path}").to_crs(4326)
    return countries.loc[countries["ADM0_A3"].isin(["PRK", "CHN", "JPN"])]


def build_districts(raw_dir: Path = SPATIAL_RAW_DIR, grid: Grid = WORKING_GRID) -> Districts:
    """The 250 districts plus the open-sea district on the working grid, with pixel counts."""
    sources = load_sources()
    boundaries = load_boundaries(source_path(sources, "admdongkor_2021", raw_dir))
    eez = gpd.read_file(source_path(sources, "eez_kor", raw_dir)).to_crs(4326)
    foreign = load_foreign_land(source_path(sources, "naturalearth_admin0", raw_dir))
    land_ids = rasterize_districts(boundaries, grid)
    raster = assign_water(land_ids, eez, foreign, grid)
    land = land_ids > 0
    counts_land = np.bincount(land_ids[land].ravel(), minlength=OPEN_SEA_ID + 1)
    counts_all = np.bincount(raster[raster > 0].ravel(), minlength=OPEN_SEA_ID + 1)
    table = pd.DataFrame(
        {
            "district_id": boundaries["district_id"].astype(int),
            "province": boundaries["province"],
            "district": boundaries["district"],
            "district_code": boundaries["district_code"],
        }
    )
    table = pd.concat(
        [
            table,
            pd.DataFrame(
                [
                    {
                        "district_id": OPEN_SEA_ID,
                        "province": OPEN_SEA_PROVINCE,
                        "district": OPEN_SEA_DISTRICT,
                        "district_code": "",
                    }
                ]
            ),
        ],
        ignore_index=True,
    )
    # Every district must own at least one land pixel, or its CAPSS emissions would have nowhere
    # to go.
    table["land_pixels"] = counts_land[table["district_id"]]
    table["water_pixels"] = counts_all[table["district_id"]] - table["land_pixels"]
    empty = table.loc[
        (table["district_id"] != OPEN_SEA_ID) & (table["land_pixels"] == 0), "district"
    ]
    if not empty.empty:
        raise DistrictError(f"districts with no working-grid pixel: {list(empty)}")
    return Districts(table=table, raster=raster, land=land)
