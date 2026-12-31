"""Write the emissions bundle: InMAP's grid and stack files per scenario-year, and a manifest.

Each scenario's factors are calibrated on its own 2021 activity and projected
(``factors.projection.national_projection``). With ``--mass-source gcam``, the main runs' mode,
GCAM's own masses replace those of every pollutant GCAM reports, with the same ship groups held at
2021 (``gcam_mass.py``). Each scenario-year's national group masses are then allocated
(``allocation.allocate``). A job is a COARDS NetCDF-3 grid of ground-level sources and an elevated
point shapefile, plus a national emissions summary (``emissions_summary.csv``) that keeps every
unestimated factor visible.
``manifest.json`` lists the jobs. Each job's ``emission_inputs.json`` lists its two input files the
way APHIAM's InMAP runner reads them, and ``factors/`` holds the factor table each scenario was
built with.

Reads: the imported activity table (``data/interim/gcam_activity_by_technology/``, made by
``run/activity.py``), CAPSS 2021 with the 2022 refinery process rows (C29) (``data/raw/capss/``,
fetched by ``run/input_files.py``), the packaged factor and spatial tables (``reference/``), the surrogate weights
(``data/interim/spatial/``, made by ``surrogates.py``), the KEPCO plug-in's power factors when
the choice is ``kepco`` (``factors/power_factors.py``), and for ``--mass-source gcam`` GCAM's own
emissions (passed in by ``run/cli.py``).
Writes: ``model_inputs/emissions_bundle/`` (read by APHIAM's InMAP runner). It holds
``manifest.json``, then per scenario and year ``grid/emissions.nc``, ``points/emissions.shp``,
``emissions_summary.csv`` and ``emission_inputs.json``, plus ``factors/`` (the factor tables
each scenario used) and ``diagnostics/`` (checks for people, not read by any step, with
``run_options.json`` recording the stack height scale).
Decisions: S5 (gcam-emissions-for-main-runs), whose GCAM masses replace the package's for every
pollutant GCAM reports, P1 (grid-format-and-boundaries), P3 (constant-district-shares), P10
(elevated-sources), P14 (missing-factors-add-nothing), P19 (stack-height-sensitivity), P21
(fugitive-dust-transport-fraction), whose untransported dust the mass check counts, F2
(past-source-years-scale-with-population), which writes every year of the activity, C22
(ships-and-flights-on-international-fuel) and C23 (fishing-and-leisure-boats-on-domestic-fuel),
which hold ship mass at 2021 in both modes, C2 (calibrate-each-scenario-on-its-own-2021), reported
in the manifest's ``base_year_activity``, C24 (ammonia-slip), whose slip goes on the power and
cement stacks, and K10 (kepco-as-plugin), recorded in the manifest's ``power_factors``
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
from scipy import sparse
from scipy.io import netcdf_file

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CAPSS_POLLUTANTS,
    INMAP_FIELDS,
    INMAP_POLLUTANTS,
    OPEN_SEA_PROVINCE,
    POLLUTANT_COLUMN,
)
from nzk_emissions.config.paths import (
    BUNDLE_DIR,
    DEFAULT_CAPSS_PATH,
    REFERENCE_DIR,
    SPATIAL_INTERIM_DIR,
)
from nzk_emissions.factors.expected import EXPECTED_COLUMNS, EXPECTED_FILENAME
from nzk_emissions.factors.mapping import group_scenarios, load_capss
from nzk_emissions.factors.multipliers import EF_MULTIPLIERS_FILENAME
from nzk_emissions.factors.power_factors import (
    PowerFactors,
    add_power_factors_option,
    load_power_factors,
)
from nzk_emissions.factors.projection import national_projection, trajectory_inputs
from nzk_emissions.factors.tables import load_ef_tables
from nzk_emissions.gcam_nonco2.gcam_emission_objects import (
    emission_object_map,
    load_emission_object_overrides,
)
from nzk_emissions.run.activity import DEFAULT_OUTPUT_DIR as ACTIVITY_DIR
from nzk_emissions.run.activity import METADATA_FILENAME, load_activity_table
from nzk_emissions.run.provenance import producer, recording
from nzk_emissions.spatial import gcam_mass
from nzk_emissions.spatial.allocation import (
    AllocationError,
    Stacks,
    allocate,
    capss_district_mass,
    district_shares,
    gridding_matrix,
    group_mass_table,
    load_spatial_inputs,
    open_sea_patterns,
    placed_groups,
    placement_fractions,
    point_allocation,
    stack_maps,
)
from nzk_emissions.spatial.grid import EMISSIONS_GRID
from nzk_emissions.spatial.rules import (
    STACK_PARAMETERS,
    check_placements,
    load_spatial_tables,
    validate_spatial_tables,
)
from nzk_emissions.spatial.sources import load_sources

# Pollutant quantity columns in snake_case with their unit, for the diagnostics.
POLLUTANT_KG_COLUMNS = {p: f"{POLLUTANT_COLUMN[p]}_kg" for p in INMAP_POLLUTANTS}
# Stack parameter columns -> the field names of the point shapefile (at most 10 characters).
SHAPEFILE_STACK_FIELDS = {
    "stack_height_m": "height",
    "stack_diameter_m": "diam",
    "exit_gas_temperature_k": "temp",
    "exit_gas_velocity_m_s": "velocity",
}
DEFAULT_OUTPUT_DIR = BUNDLE_DIR
# The emissions-bundle layout APHIAM defines for every region's emissions package
# (APHIAM docs/regions.md). Change it only together with APHIAM.
BUNDLE_SCHEMA = "aphiam/emissions-bundle/2"
# The emissions modeling sector both InMAP input files carry: the source group they hold, not a
# release height (the file's allocation_geometry says point or grid).
EMISSIONS_SECTOR = "gcam_kaist"
# The columns of each scenario's factor table (factors/<label>_groups.csv): the expected factor
# table's, plus where
# each factor came from.
FACTOR_COLUMNS = (*EXPECTED_COLUMNS, "calibration_scenario", "factor_origin")


def write_coards(arrays: dict[str, np.ndarray], path: Path, note: str) -> None:
    """Write north-up cell totals (kg) as an InMAP-readable COARDS NetCDF-3 grid.

    P1 (grid-format-and-boundaries): one variable per InMAP pollutant, kg per 0.01-degree cell
    per year, all released at ground level. Latitudes ascend, as COARDS requires.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    lat = EMISSIONS_GRID.lat_centers()[::-1]
    lon = EMISSIONS_GRID.lon_centers()
    with netcdf_file(path, mode="w", version=1) as dataset:
        dataset.history = note
        dataset.createDimension("lat", len(lat))
        dataset.createDimension("lon", len(lon))
        lat_var = dataset.createVariable("lat", "d", ("lat",))
        lon_var = dataset.createVariable("lon", "d", ("lon",))
        lat_var.units = "degrees_north"
        lon_var.units = "degrees_east"
        lat_var[:] = lat
        lon_var[:] = lon
        for pollutant, field in INMAP_FIELDS.items():
            variable = dataset.createVariable(field, "d", ("lat", "lon"))
            variable.units = "kg"
            variable.long_name = f"annual {pollutant} emissions per cell, ground level"
            variable[:] = arrays[pollutant].reshape(EMISSIONS_GRID.shape)[::-1]


def write_points(points: pd.DataFrame, path: Path) -> None:
    """Write the stacks as a point shapefile (lon/lat, WGS 84), kg/year per pollutant field."""
    path.parent.mkdir(parents=True, exist_ok=True)
    frame = gpd.GeoDataFrame(
        points,
        geometry=gpd.points_from_xy(points["longitude"], points["latitude"]),
        crs="EPSG:4326",
    )
    frame.to_file(path, driver="ESRI Shapefile", encoding="utf-8")


def stack_points(
    stacks: Stacks, point_mass: np.ndarray, stack_height_scale: float = 1.0
) -> pd.DataFrame:
    """One scenario-year's point file rows: each stack with mass, its masses and parameters.

    P19 (stack-height-sensitivity): every stack's height, listed, default or surrogate-located,
    is multiplied by ``stack_height_scale``. The masses do not change. Stacks with no mass this
    year are left out.
    """
    points = stacks.meta[
        ["facility_type", "longitude", "latitude", *STACK_PARAMETERS, "method"]
    ].reset_index()
    points["stack_height_m"] = points["stack_height_m"] * stack_height_scale
    for p, field in enumerate(INMAP_FIELDS.values()):
        points[field] = point_mass[p]
    points = points.loc[points[list(INMAP_FIELDS.values())].sum(axis=1) > 0]
    points = points.rename(columns=SHAPEFILE_STACK_FIELDS).rename(
        columns={"facility_type": "fac_type"}
    )
    # A coarse label for maps and checks: power plants versus industrial stacks.
    points["fac_group"] = np.where(points["fac_type"].str.startswith("power"), "power", "industry")
    return points[
        [
            "point_id",
            "fac_type",
            "fac_group",
            "method",
            *INMAP_FIELDS.values(),
            *SHAPEFILE_STACK_FIELDS.values(),
            "longitude",
            "latitude",
        ]
    ]


@recording()
def build_bundle(  # noqa: PLR0912, PLR0915
    *,
    reference_dir: Path = REFERENCE_DIR,
    surrogates_dir: Path = SPATIAL_INTERIM_DIR,
    capss_path: Path = DEFAULT_CAPSS_PATH,
    activity_path: Path | None = None,
    ef_multipliers_path: Path | None = None,
    years: tuple[int, ...] | None = None,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
    activity_source: dict[str, object] | None = None,
    gcam_emissions: pd.DataFrame | None = None,
    power_factors: PowerFactors | str | None = None,
    stack_height_scale: float = 1.0,
) -> dict[str, object]:
    """Write every scenario-year's job and the manifest.

    ``years`` are the model years to write. Without them each scenario writes every year of its
    activity from 2021 on, to whatever year the activity ends.
    With ``gcam_emissions`` (GCAM's own emissions per technology), the masses of every
    pollutant GCAM carries come from GCAM, with the ship groups held at 2021
    (``spatial/gcam_mass.py``).
    ``stack_height_scale`` multiplies every stack's height in the point files and nothing else
    (P19, stack-height-sensitivity). The main build keeps 1.0.
    """
    if not stack_height_scale > 0:
        raise ValueError(f"stack_height_scale must be positive, not {stack_height_scale}")
    # 1. Load and check the tables, and the surrogate step's outputs.
    # K10 (kepco-as-plugin): power factors calibrated to CAPSS 2021, or KEPCO's if asked for.
    power = load_power_factors(power_factors)
    ef_tables = load_ef_tables(reference_dir, power)
    tables = load_spatial_tables(reference_dir)
    validate_spatial_tables(tables, ef_tables.groups, set(load_sources(reference_dir)["file_id"]))
    inputs = load_spatial_inputs(surrogates_dir)

    # 2. Where things go, built once for all scenario-years (P3, constant-district-shares): the
    # district shares from CAPSS 2021, one gridding matrix per surrogate, and the stacks.
    capss = load_capss(capss_path)
    # P10 (elevated-sources): the category placement table moves some CAPSS categories of a
    # group elsewhere (fugitive steel and fuel-storage rows to the ground, lime kilns to the
    # cement stacks, passenger ships, charcoal kilns and open burning to their own surrogates),
    # and marks fugitive dust (P21).
    district_mass = capss_district_mass(capss, ef_tables.capss_rules, tables.category_rules)
    check_placements(placed_groups(district_mass), tables.rules)
    shares, share_origin = district_shares(district_mass, tables, inputs)
    placements = placement_fractions(district_mass, inputs)
    active = tables.rules.loc[tables.rules["allocation_geometry"] != "none"]
    gridding_matrices: dict[str, sparse.csr_matrix] = {}
    picks: list[pd.DataFrame] = []
    targets = {
        k.removeprefix("surrogate:")
        for fractions in placements.values()
        for k in fractions
        if k.startswith("surrogate:")
    }
    for surrogate_id in sorted(set(active["surrogate_id"]) | targets):
        gridding_matrices[surrogate_id], used = gridding_matrix(surrogate_id, tables, inputs)
        picks.append(used)
    point_shares, facilities = point_allocation(tables, inputs, gridding_matrices, placements)
    # C22 (ships-and-flights-on-international-fuel): the groups whose CAPSS 2021 open-sea (바다)
    # mass is held at 2021 keep it on the open sea, and the rest follows their other districts.
    held_groups = sorted(
        set(
            ef_tables.groups.loc[
                ef_tables.groups["future_trajectory"] == "open_sea_held_2021", "group_id"
            ]
        )
        & set(active["group_id"])
    )
    held_patterns = open_sea_patterns(shares, held_groups, inputs)
    held_mass = district_mass.loc[district_mass["group_id"].isin(held_groups)]
    capss_kg = held_mass.groupby(["group_id", "pollutant"])["kg"].sum()
    sea_kg = (
        held_mass.loc[held_mass["province"] == OPEN_SEA_PROVINCE]
        .groupby(["group_id", "pollutant"])["kg"]
        .sum()
    )
    # 3. How much: national mass per group, pollutant, scenario and year (factors/projection.py).
    # C2 (calibrate-each-scenario-on-its-own-2021): each scenario's factors come from its own
    # 2021 activity. base_check_by_group says where that activity differs from the expected
    # factor table's.
    (
        projection,
        group_factors_by_scenario,
        technologies,
        uncalibrated_check,
        base_check_by_group,
        unmatched,
        unassigned_capss,
    ) = national_projection(
        reference_dir, activity_path, ef_multipliers_path, capss=capss, power_factors=power
    )
    if not unassigned_capss.empty:
        # CAPSS mass that no rule maps, or that a fuel-less direct-method row cannot split: it
        # calibrates no factor, so it is left out of every group.
        unassigned_kt = unassigned_capss.groupby("pollutant")["kg"].sum() / 1e6
        print(
            f"warning: CAPSS {BASE_YEAR} mass in no factor group ("
            + ", ".join(f"{name} {kt:.3g} kt" for name, kt in unassigned_kt.items())
            + "); see diagnostics/unassigned_capss.csv"
        )
    if not unmatched.empty:
        # The factor rules are written for GCAM-KAIST's Korea structure. A scenario from
        # another GCAM build can carry technologies they do not name.
        print(
            f"warning: {len(unmatched)} GCAM technologies with activity match no factor "
            "group, so they carry no emissions; see diagnostics/unmatched_gcam_technologies.csv "
            "(docs/factors.md §1)"
        )
    # By default every pollutant's mass is the package's own (activity x Korean factor).
    mass_sources = {
        str(s): dict.fromkeys(CAPSS_POLLUTANTS, "package") for s in projection["scenario"].unique()
    }
    gcam_tables: dict[str, pd.DataFrame] = {}
    if gcam_emissions is not None:
        # --mass-source gcam, the main runs' mode (S5 (gcam-emissions-for-main-runs)): replace the
        # masses of every pollutant GCAM reports with GCAM's own, split over the groups, and hold
        # the ship groups at 2021 as the projection does (gcam_mass.py).
        activity = load_activity_table(activity_path) if activity_path else load_activity_table()
        grouped = group_scenarios(activity, ef_tables)
        emission_objects = emission_object_map(
            grouped.technology_map, activity, load_emission_object_overrides(reference_dir)
        )
        own = pd.concat(
            [
                gcam_mass.technology_masses(
                    group_factors, grouped.members, grouped.uncalibrated_mass, scenario
                )
                for scenario, group_factors in group_factors_by_scenario.items()
            ],
            ignore_index=True,
        )
        scenarios = sorted(str(s) for s in projection["scenario"].unique())
        absent = sorted(set(scenarios) - set(gcam_emissions["scenario"].astype(str)))
        if absent:
            raise AllocationError(f"GCAM's emissions lack scenarios {absent}")
        masses, split = gcam_mass.group_masses(gcam_emissions, emission_objects, own)
        mass_sources = gcam_mass.sources_by_pollutant(gcam_emissions, scenarios)
        projection = gcam_mass.combine(
            projection,
            masses,
            mass_sources,
            list(tables.rules["group_id"]),
            *trajectory_inputs(ef_tables.groups, capss, ef_tables.capss_rules),
        )
        gcam_tables = {
            "gcam_mass_by_group": masses,
            "gcam_mass_split": split,
            "gcam_mass_coverage": gcam_mass.coverage(
                gcam_emissions, own, emission_objects, split, projection
            ),
        }
    base_year_activity = {
        str(scenario): {
            "matches_calibration": bool(rows["matches"].all()),
            "groups_differing": sorted(rows.loc[~rows["matches"], "group_id"]),
            "max_relative_difference": float(rows["relative_difference"].max()),
        }
        for scenario, rows in base_check_by_group.groupby("scenario")
    }

    # 4. Allocate and write each scenario-year.
    stacks = stack_maps(point_shares, inputs.district_ids, active, placements)
    district_ids = inputs.district_ids
    geometry_of = dict(zip(active["group_id"], active["allocation_geometry"]))
    surrogate_of = dict(zip(active["group_id"], active["surrogate_id"]))

    output_dir.mkdir(parents=True, exist_ok=True)
    diagnostics = output_dir / "diagnostics"
    diagnostics.mkdir(exist_ok=True)
    factor_dir = output_dir / "factors"
    factor_dir.mkdir(exist_ok=True)
    factor_tables = {}
    for scenario, group_factors in group_factors_by_scenario.items():
        # The per-technology table is the emission factor table a run used (docs/bundle.md
        # §2). The group table beside it has the expected factor table's columns.
        path = factor_dir / f"{scenario}.csv"
        technologies[scenario].to_csv(path, index=False)
        factor_tables[scenario] = str(path.relative_to(output_dir))
        group_factors[list(FACTOR_COLUMNS)].to_csv(
            factor_dir / f"{scenario}_groups.csv", index=False
        )
    uncalibrated_check.to_csv(factor_dir / "uncalibrated_factor_check.csv", index=False)
    # F2 (past-source-years-scale-with-population): the model years run to the activity's last.
    # Each scenario writes the years asked for, or else every year of its activity from 2021 on.
    # Every scenario has 2021, its calibration year, so the first year is shared.
    years_of = {
        scenario: sorted(years)
        if years is not None
        else sorted(int(y) for y in rows["year"].unique() if y >= BASE_YEAR)
        for scenario, rows in projection.groupby("scenario")
    }
    first_year = min(min(listed) for listed in years_of.values())
    jobs: list[dict[str, object]] = []
    conservation_rows: list[dict[str, object]] = []
    group_district_rows: list[pd.DataFrame] = []
    for scenario in sorted(projection["scenario"].unique()):
        group_factors = group_factors_by_scenario[scenario]
        # group_status says why a factor is blank (not_estimated_by_capss, research_gap, ...).
        # The summary carries it so every gap stays visible (P14).
        status = group_factors.set_index(["group_id", "pollutant"])["group_status"]
        valued = set(
            group_factors.loc[
                group_factors["group_ief"].notna(), ["group_id", "pollutant"]
            ].itertuples(index=False, name=None)
        )
        for year in years_of[scenario]:
            national = projection.loc[
                (projection["scenario"] == scenario) & (projection["year"] == year)
            ]
            if national.empty:
                raise AllocationError(f"no projection for {scenario} {year}")
            mass = group_mass_table(national, f"{scenario} {year}")
            held = _held_open_sea(
                national,
                held_groups,
                sea_kg,
                capss_kg,
                mass_sources[str(scenario)],
                f"{scenario} {year}",
            )
            grid, point_mass, by_district, dust_removed = allocate(
                mass,
                active,
                shares,
                stacks,
                gridding_matrices,
                held,
                held_patterns,
                inputs.dust_fraction,
            )
            summary_rows: list[dict[str, object]] = []
            for group_id in active["group_id"]:
                districts_kg = by_district[group_id]
                # The first year's district masses are kept for the diagnostics.
                if year == first_year:
                    frame = pd.DataFrame(districts_kg.T, columns=INMAP_POLLUTANTS)
                    frame.insert(0, "district_id", district_ids)
                    frame.insert(0, "group_id", group_id)
                    frame.insert(0, "year", year)
                    frame.insert(0, "scenario", scenario)
                    group_district_rows.append(frame.loc[frame[INMAP_POLLUTANTS].sum(axis=1) > 0])
                # One summary row per group and all nine CAPSS pollutants, including the four
                # InMAP does not take (CO, TSP, PM10, BC), which are reported but not allocated.
                for pollutant in CAPSS_POLLUTANTS:
                    value = (
                        mass.at[group_id, pollutant]
                        if group_id in mass.index and pollutant in mass.columns
                        else np.nan
                    )
                    # P14 (missing-factors-add-nothing): blank stays blank, never 0. Only where a
                    # factor exists and the group has no activity this year is the mass a real 0.
                    if pd.isna(value) and (group_id, pollutant) in valued:
                        value = 0.0
                    summary_rows.append(
                        {
                            "scenario": scenario,
                            "year": year,
                            "group_id": group_id,
                            "pollutant": pollutant,
                            "allocation_geometry": geometry_of[group_id],
                            "group_status": status.get((group_id, pollutant), ""),
                            "emissions_kg": value,
                            "mass_source": mass_sources[str(scenario)][pollutant],
                            "inmap_field": INMAP_FIELDS.get(pollutant, ""),
                            "spatially_allocated": pollutant in INMAP_FIELDS and pd.notna(value),
                        }
                    )

            job_dir = output_dir / scenario / str(year)
            write_coards(
                grid,
                job_dir / "grid" / "emissions.nc",
                f"nzk-emissions emissions bundle {scenario} {year}",
            )
            points = stack_points(stacks, point_mass, stack_height_scale)
            write_points(points, job_dir / "points" / "emissions.shp")
            emissions_summary = pd.DataFrame(summary_rows)
            emissions_summary.to_csv(job_dir / "emissions_summary.csv", index=False)

            # Mass conservation: grid + stacks must equal the national total of the allocated rows,
            # less the fugitive dust that does not reach InMAP (P21), pollutant by pollutant, or
            # the build stops.
            allocated = emissions_summary.loc[emissions_summary["spatially_allocated"]]
            for pollutant, field in INMAP_FIELDS.items():
                expected = float(
                    allocated.loc[allocated["pollutant"] == pollutant, "emissions_kg"].sum()
                )
                in_grid = float(grid[pollutant].sum())
                in_points = float(points[field].sum())
                removed = float(dust_removed[INMAP_POLLUTANTS.index(pollutant)])
                if not np.isclose(in_grid + in_points, expected - removed, rtol=1e-9, atol=1e-3):
                    raise AllocationError(
                        f"{scenario} {year} {pollutant}: allocated {in_grid + in_points} != "
                        f"{expected} - {removed} dust not transported"
                    )
                conservation_rows.append(
                    {
                        "scenario": scenario,
                        "year": year,
                        "pollutant": pollutant,
                        "national_kg": expected,
                        "grid_kg": in_grid,
                        "point_kg": in_points,
                        "power_point_kg": float(
                            points.loc[points["fac_group"] == "power", field].sum()
                        ),
                        "dust_not_transported_kg": removed,
                        "unestimated_groups": int(
                            emissions_summary.loc[
                                (emissions_summary["pollutant"] == pollutant)
                                & emissions_summary["emissions_kg"].isna()
                            ].shape[0]
                        ),
                    }
                )
            inputs_path = job_dir / "emission_inputs.json"
            job = {
                "scenario": scenario,
                "year": year,
                "emission_inputs": str(inputs_path.relative_to(output_dir)),
                "grid": str((job_dir / "grid" / "emissions.nc").relative_to(output_dir)),
                "points": str((job_dir / "points" / "emissions.shp").relative_to(output_dir)),
                "emissions_summary": str(
                    (job_dir / "emissions_summary.csv").relative_to(output_dir)
                ),
                "factors": factor_tables[scenario],
                "grid_units": "kg (annual total per cell); InMAP aep InputUnits = kg",
                "point_units": "kg/year; InMAP EmissionUnits = kg/year",
                "point_features": int(len(points)),
            }
            # Both files carry one emissions modeling sector, the source group they hold
            # (InMAP uses it as the SCC). allocation_geometry says which is which.
            job_inputs = {
                "scenario": scenario,
                "year": year,
                "path_resolution": "relative_to_this_file",
                "inputs": [
                    {
                        "id": "nzk_emissions_points",
                        "sector": EMISSIONS_SECTOR,
                        "allocation_geometry": "point",
                        "format": "shapefile",
                        "path": "points/emissions.shp",
                        "units": "kg/year",
                    },
                    {
                        "id": "nzk_emissions_grid",
                        "sector": EMISSIONS_SECTOR,
                        "allocation_geometry": "grid",
                        "format": "coards",
                        "path": "grid/emissions.nc",
                        "units": "kg",
                        "coards_year": year,
                    },
                ],
                # The manifest's job keys, relative to the bundle folder, not to this file.
                **{
                    k: v
                    for k, v in job.items()
                    if k not in {"scenario", "year", "emission_inputs"}
                },
            }
            inputs_path.write_text(
                json.dumps(job_inputs, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            jobs.append(job)

    # 5. Diagnostics (for people only, read by no step) and the manifest.
    used = pd.concat(picks, ignore_index=True).merge(
        inputs.districts[["district_id", "province", "district"]], on="district_id"
    )
    used.to_csv(diagnostics / "surrogate_used_by_district.csv", index=False)
    share_origin.to_csv(diagnostics / "district_share_origin.csv", index=False)
    carries = pd.DataFrame(
        [
            {"group_id": g, "district_id": int(d)}
            for g, matrix in shares.items()
            for d in district_ids[matrix.max(axis=0) > 0]
        ]
    )
    point_shares.merge(carries, on=["group_id", "district_id"]).merge(
        inputs.districts[["district_id", "province", "district"]], on="district_id"
    ).to_csv(diagnostics / "point_allocation.csv", index=False)
    pd.DataFrame(conservation_rows).to_csv(
        diagnostics / "mass_conservation_check.csv", index=False
    )
    for name, frame in gcam_tables.items():
        frame.to_csv(diagnostics / f"{name}.csv", index=False)
    base_check_by_group.to_csv(diagnostics / "base_year_activity_check.csv", index=False)
    unmatched.to_csv(diagnostics / "unmatched_gcam_technologies.csv", index=False)
    unassigned_capss.to_csv(diagnostics / "unassigned_capss.csv", index=False)
    # The first year's national totals beside CAPSS 2021: a check, never a calibration target.
    first = pd.concat(
        [
            pd.read_csv(output_dir / s / str(first_year) / "emissions_summary.csv")
            for s in projection["scenario"].unique()
        ]
    )
    base_check = first.groupby(["scenario", "pollutant"])["emissions_kg"].sum().unstack("scenario")
    base_check.columns = [f"{scenario}_kg" for scenario in base_check.columns]
    base_check.insert(0, "capss_2021_national_kg", capss[list(CAPSS_POLLUTANTS)].sum())
    base_check.rename_axis("pollutant").reset_index().to_csv(
        diagnostics / f"emissions_summary_{first_year}_vs_capss_2021.csv", index=False
    )
    base = pd.concat(group_district_rows, ignore_index=True).merge(
        inputs.districts[["district_id", "province", "district"]], on="district_id"
    )
    base.rename(columns=POLLUTANT_KG_COLUMNS).to_csv(
        diagnostics / f"group_district_mass_{first_year}.csv", index=False
    )
    as_specified = _gap_fill_summary(
        base, used, point_shares, geometry_of, surrogate_of, stacks.placements, district_ids
    )
    as_specified.to_csv(diagnostics / "allocation_as_specified.csv", index=False)
    # Options that change the files but are not part of APHIAM's manifest (P19).
    (diagnostics / "run_options.json").write_text(
        json.dumps({"stack_height_scale": stack_height_scale}, indent=2) + "\n", encoding="utf-8"
    )

    manifest: dict[str, object] = {
        "schema": BUNDLE_SCHEMA,
        "producer": producer(),
        "activity": activity_source or _activity_source(),
        "dataset": "GCAM-KAIST group emissions on a Korean grid for Global InMAP",
        "created_at_utc": datetime.now(timezone.utc).isoformat(),
        "emissions_grid": {
            "west": EMISSIONS_GRID.west,
            "south": EMISSIONS_GRID.south,
            "dx_degrees": EMISSIONS_GRID.dx,
            "nx": EMISSIONS_GRID.nx,
            "ny": EMISSIONS_GRID.ny,
        },
        "pollutant_fields": INMAP_FIELDS,
        "calibration": f"each scenario on its own {BASE_YEAR} activity and CAPSS {BASE_YEAR}",
        # Optional in aphiam/emissions-bundle/2: which power factors the run used, calibrated
        # to CAPSS 2021 or KEPCO's from the plug-in (K10).
        "power_factors": power.provenance(),
        "factor_tables": factor_tables,
        "expected_factor_table": EXPECTED_FILENAME,
        "ef_multipliers": (ef_multipliers_path or reference_dir / EF_MULTIPLIERS_FILENAME).name,
        "district_shares": (
            "CAPSS 2021 district (시군구) shares, constant in every year. Each group's origin "
            "is in diagnostics/district_share_origin.csv"
        ),
        "base_year_activity": base_year_activity,
        # aphiam/emissions-bundle/2, optional: where the masses came from.
        "mass_source": "gcam" if gcam_emissions is not None else "package",
        "mass_source_by_pollutant": mass_sources,
        "jobs": jobs,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def _held_open_sea(
    national: pd.DataFrame,
    groups: list[str],
    sea_kg: pd.Series,
    capss_kg: pd.Series,
    sources: dict[str, str],
    where: str,
) -> pd.DataFrame | None:
    """kg per held group and pollutant that stays on the open sea this year (C22), else None.

    In 2021 the held kg must equal CAPSS 2021's open-sea kg (``sea_kg``, times the year's
    multiplier): the projection and the district shares then split the group the same way. GCAM's
    2021 mass is CAPSS's (``capss_kg``) only when GCAM-KAIST loads the CAPSS files. So for a
    pollutant from GCAM the open-sea kg is first scaled by GCAM's mass over CAPSS's, which checks
    the open sea's share of the group and not its size.
    """
    rows = national.loc[national["group_id"].isin(groups) & (national["held_kg"] > 0)]
    if rows.empty:
        return None
    if (rows["year"] == BASE_YEAR).all():
        for row in rows.itertuples(index=False):
            key = (row.group_id, row.pollutant)
            at_sea = float(sea_kg.get(key, 0.0)) * row.ef_multiplier
            if sources[row.pollutant] == "gcam":
                at_sea *= row.emissions_kg / float(capss_kg.get(key, np.nan))
            if not np.isclose(row.held_kg, at_sea, rtol=1e-9, atol=1e-6):
                raise AllocationError(
                    f"{where}: {row.group_id} {row.pollutant} holds {row.held_kg} kg at sea, but "
                    f"CAPSS {BASE_YEAR} puts {at_sea} kg on the open sea"
                )
    return rows.groupby(["group_id", "pollutant"])["held_kg"].sum().unstack("pollutant")


def _activity_source() -> dict[str, object] | None:
    """The imported activity's provenance (schema, producer, scenarios), if recorded."""
    path = ACTIVITY_DIR / METADATA_FILENAME
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _gap_fill_summary(
    base: pd.DataFrame,
    used: pd.DataFrame,
    point_shares: pd.DataFrame,
    geometry_of: dict[str, str],
    surrogate_of: dict[str, str],
    placements: dict[str, dict[str, np.ndarray]],
    district_ids: np.ndarray,
) -> pd.DataFrame:
    """Share of each group's first-year mass allocated as its rule specifies, versus gap fills.

    "As specified" is the rule's primary surrogate (grid groups) or a facility of the rule's
    own type (point groups). The rest is broken down by the gap-filling step that took it. Mass
    the category placement table moves (P10) is listed by its placement: ``ground_level`` for a
    point group's ground rows, and ``stack:<chain>`` or ``surrogate:<id>`` for a grid group's
    rows (a stack placement only where the district has a facility of the chain). Fugitive dust
    (P21) stays on the group's own surrogate, so it counts with the rest of the group's mass.
    """
    if "placement" not in point_shares.columns:
        point_shares = point_shares.assign(placement="")
    rows = []
    for group_id, frame in base.groupby("group_id"):
        frame = frame.groupby("district_id")[INMAP_POLLUTANTS].sum()
        weight = frame.sum(axis=1)
        moved: dict[str, pd.Series] = {}
        for key, fraction in placements.get(group_id, {}).items():
            if key == "dust":
                continue
            share = pd.DataFrame(fraction.T, index=district_ids).reindex(frame.index)
            mass = (frame * share.to_numpy()).sum(axis=1)
            if key.startswith("stack:"):
                # Districts with no facility of the chain keep this mass on the surrogate.
                reached = point_shares.loc[
                    (point_shares["group_id"] == group_id) & (point_shares["placement"] == key),
                    "district_id",
                ]
                mass = mass.where(mass.index.isin(set(reached)), 0.0)
            moved["ground_level" if key == "ground" else key] = mass
        if geometry_of[group_id] == "point":
            methods = (
                point_shares.loc[
                    (point_shares["group_id"] == group_id) & (point_shares["placement"] == "")
                ]
                .groupby("district_id")["method"]
                .first()
            )
            label = methods.reindex(weight.index).fillna(f"grid:{surrogate_of[group_id]}")
            intended = label.str.startswith("facility")
        else:
            picks = used.loc[used["surrogate_id"] == surrogate_of[group_id]].set_index(
                "district_id"
            )["used_surrogate_id"]
            label = picks.reindex(weight.index).fillna("")
            intended = label == surrogate_of[group_id]
        total = float(weight.sum())
        rest = weight - sum(moved.values(), pd.Series(0.0, index=weight.index))
        causes = rest[~intended].groupby(label[~intended]).sum()
        for key, mass in moved.items():
            if mass.sum() > 0:
                causes[key] = float(mass.sum())
        rows.append(
            {
                "group_id": group_id,
                "allocation_geometry": geometry_of[group_id],
                "specified": surrogate_of[group_id]
                if geometry_of[group_id] == "grid"
                else "facility",
                "share_as_specified": float(rest[intended].sum() / total) if total else np.nan,
                "remainder_by_cause": "; ".join(f"{k}={v / total:.3f}" for k, v in causes.items())
                if total
                else "",
            }
        )
    return pd.DataFrame(rows)


def build_parser() -> argparse.ArgumentParser:
    """Options of ``python -m nzk_emissions.spatial.bundle`` (``make bundle``)."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--surrogates-dir", type=Path, default=SPATIAL_INTERIM_DIR)
    parser.add_argument("--capss", type=Path, default=DEFAULT_CAPSS_PATH)
    parser.add_argument("--activity", type=Path, default=None)
    parser.add_argument("--ef-multipliers", type=Path, default=None)
    parser.add_argument(
        "--years",
        type=int,
        nargs="+",
        default=None,
        help="model years to write (default: every year of the activity from 2021 on)",
    )
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    add_power_factors_option(parser)
    parser.add_argument(
        "--stack-height-scale",
        type=float,
        default=1.0,
        help="multiply every stack's height by this (P19, stack-height-sensitivity). Default 1.0",
    )
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    manifest = build_bundle(
        surrogates_dir=args.surrogates_dir,
        capss_path=args.capss,
        activity_path=args.activity,
        ef_multipliers_path=args.ef_multipliers,
        years=tuple(args.years) if args.years else None,
        output_dir=args.output_dir,
        power_factors=args.power_factors,
        stack_height_scale=args.stack_height_scale,
    )
    print(
        json.dumps(
            {k: v for k, v in manifest.items() if k != "jobs"}, ensure_ascii=False, indent=2
        )
    )
    print(f"{len(manifest['jobs'])} jobs written to {args.output_dir}")
    for scenario, check in manifest["base_year_activity"].items():
        if not check["matches_calibration"]:
            print(
                f"note: {scenario}'s {BASE_YEAR} activity differs from the expected factor "
                f"table's in {len(check['groups_differing'])} groups (up to "
                f"{check['max_relative_difference']:.1%}), so it probably comes from another "
                f"GCAM build. Its factors were calibrated on its own {BASE_YEAR}, so they differ "
                f"from the expected ones (factors/{scenario}_groups.csv)."
            )


if __name__ == "__main__":
    main()
