"""Define the two lon/lat grids, the 0.01-degree emissions grid InMAP reads and a finer one.

The emissions grid covers 124-132 E, 32-39 N in 0.01-degree cells (about 1 km). The working
grid splits each cell into 5 x 5 pixels (0.002 degrees, about 200 m) so that map layers and
district boundaries are resolved more finely before being summed back to emissions-grid cells.
Arrays are north-up (row 0 is the northern edge) so they line up with rasterio. The COARDS
writer (``bundle.write_coards``) flips them to the ascending latitude InMAP expects.

Reads: the grid constants in ``config/constants.py`` (EMISSIONS_GRID_*, FINE_FACTOR).
Writes: nothing (the grids are used by every other module in this folder).
Decisions: P1 (grid-format-and-boundaries)
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from nzk_emissions.config.constants import (
    EMISSIONS_GRID_DX,
    EMISSIONS_GRID_NORTH,
    EMISSIONS_GRID_NX,
    EMISSIONS_GRID_NY,
    EMISSIONS_GRID_WEST,
    FINE_FACTOR,
)

if TYPE_CHECKING:
    from affine import Affine


@dataclass(frozen=True)
class Grid:
    """A regular lon/lat grid, given by its north-west corner, cell size and cell counts."""

    west: float
    north: float
    dx: float
    nx: int
    ny: int

    @property
    def south(self) -> float:
        return self.north - self.ny * self.dx

    @property
    def east(self) -> float:
        return self.west + self.nx * self.dx

    @property
    def shape(self) -> tuple[int, int]:
        return (self.ny, self.nx)

    @property
    def transform(self) -> Affine:
        from rasterio.transform import from_origin

        return from_origin(self.west, self.north, self.dx, self.dx)

    def refine(self, factor: int) -> Grid:
        return Grid(self.west, self.north, self.dx / factor, self.nx * factor, self.ny * factor)

    def lon_centers(self) -> np.ndarray:
        return self.west + (np.arange(self.nx) + 0.5) * self.dx

    def lat_centers(self) -> np.ndarray:
        """Cell-center latitudes, north to south."""
        return self.north - (np.arange(self.ny) + 0.5) * self.dx

    def cols(self, lon: np.ndarray) -> np.ndarray:
        return np.floor((np.asarray(lon, dtype=float) - self.west) / self.dx).astype(np.int64)

    def rows(self, lat: np.ndarray) -> np.ndarray:
        return np.floor((self.north - np.asarray(lat, dtype=float)) / self.dx).astype(np.int64)

    # A cell's flat index is row * nx + col, counting rows from the north.
    def flat_index(self, lon: np.ndarray, lat: np.ndarray) -> np.ndarray:
        """Flat cell index for each point, or -1 outside the grid."""
        col, row = self.cols(lon), self.rows(lat)
        inside = (col >= 0) & (col < self.nx) & (row >= 0) & (row < self.ny)
        return np.where(inside, row * self.nx + col, -1)

    def accumulate(self, lon: np.ndarray, lat: np.ndarray, weight: np.ndarray) -> np.ndarray:
        """Sum point weights into a north-up array. Points outside the grid are dropped."""
        index = self.flat_index(lon, lat)
        keep = index >= 0
        summed = np.bincount(index[keep], weights=np.asarray(weight)[keep], minlength=self.size)
        return summed.reshape(self.shape)

    @property
    def size(self) -> int:
        return self.nx * self.ny


# P1 (grid-format-and-boundaries): the emissions grid is fixed at 0.01 degrees over 124-132 E,
# 32-39 N (800 x 700 cells), and config/constants.py says why these numbers.
EMISSIONS_GRID = Grid(
    west=EMISSIONS_GRID_WEST,
    north=EMISSIONS_GRID_NORTH,
    dx=EMISSIONS_GRID_DX,
    nx=EMISSIONS_GRID_NX,
    ny=EMISSIONS_GRID_NY,
)
# The working grid: every emissions-grid cell split into FINE_FACTOR x FINE_FACTOR (5 x 5) pixels.
WORKING_GRID = EMISSIONS_GRID.refine(FINE_FACTOR)
