"""APHIAM's emissions bundle schema (``aphiam/emissions-bundle/2``), built end to end on synthetic inputs.

``nzk-emissions build`` runs here on two districts and the sea, a 3 x 3 grid, a few plants
and a synthetic CAPSS and GCAM activity, with the packaged factor and spatial tables.
Only the grid and the facility table are made small. The tests read the bundle back the way
APHIAM does (docs/schemas/emissions-bundle.md in APHIAM): the manifest, each job's
``emission_inputs.json`` and the two files it names, and check that every allocated kilogram
lands on the grid or a stack, that a missing factor stays missing in the emissions summary, that
``--mass-source gcam`` allocates GCAM's own masses for the pollutants GCAM carries, and that the
ship groups hold their 2021 mass in both modes.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from functools import partial
import json
import os
from pathlib import Path
import shutil
import sys

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("geopandas")
pytest.importorskip("scipy")

import geopandas as gpd  # noqa: E402
from scipy.io import netcdf_file  # noqa: E402

from nzk_emissions.config.constants import (
    CAPSS_POLLUTANTS,  # noqa: E402
    GCAM_REGION,  # noqa: E402
    INMAP_FIELDS,  # noqa: E402
)
from nzk_emissions.config.paths import REFERENCE_DIR  # noqa: E402
from nzk_emissions.factors.tables import mass_from_ef  # noqa: E402
from nzk_emissions.run import cli as run  # noqa: E402
from nzk_emissions.run import provenance  # noqa: E402
from nzk_emissions.run.activity import (  # noqa: E402
    ACTIVITY_COLUMNS,
    ACTIVITY_FILENAME,
    ACTIVITY_SCHEMA,
    EMISSION_COLUMNS,
    import_activity,
)
from nzk_emissions.spatial import allocation, bundle, gcam_mass  # noqa: E402
from nzk_emissions.spatial.districts import OPEN_SEA_ID  # noqa: E402
from nzk_emissions.spatial.grid import Grid  # noqa: E402
from nzk_emissions.spatial.rules import FACILITIES_FILENAME, FACILITY_COLUMNS  # noqa: E402
from nzk_emissions.spatial.surrogates import (  # noqa: E402
    DISTRICT_RASTER_FILENAME,
    DISTRICTS_FILENAME,
    DUST_FRACTION_FILENAME,
    WEIGHTS_FILENAME,
)

SCHEMA = "aphiam/emissions-bundle/2"
YEARS = (2021, 2030)
# Inside the real emissions grid, so the packaged validation of facility coordinates holds.
GRID = Grid(west=127.0, north=36.03, dx=0.01, nx=3, ny=3)
# Emissions-grid cells (row * 3 + col, north-up): 가군 is the west column, 나군 the two east columns,
# the sea the southern row.
DISTRICT_CELLS = {1: (0, 3), 2: (1, 2, 4, 5), OPEN_SEA_ID: (6, 7, 8)}
POPULATION_CELLS = {1: 0, 2: 4}
STACK_FIELDS = ("height", "diam", "temp", "velocity")
POINT_FIELDS = ("VOC", "NOx", "NH3", "SOx", "PM2_5")
COAL = ("elec_coal (conv pul)", "coal (conv pul)", "coal (conv pul) (recirculating)")
# GCAM's own masses for --mass-source gcam, in Tg: NOx on the electricity technology that
# carries the coal plants' emissions, NH3 on the urban-processes technology that carries the
# population-driven sources'.
GCAM_TG = {
    ("electricity", "coal", "coal (conv pul)", "NOx"): {2021: 0.002, 2030: 0.001},
    ("urban processes", "fire_exting", "fire_exting", "NH3"): {2021: 0.0004, 2030: 0.0003},
}


def _capss_row(
    district: str, capss_level1: str, capss_level2: str, capss_level3: str, fuel: str, **kg: float
) -> dict:
    return {
        "province": "도",
        "district": district,
        "capss_level1": capss_level1,
        "capss_level2": capss_level2,
        "capss_level3": capss_level3,
        "capss_fuel": fuel,
        "capss_fuel_detail": fuel,
        **{p: kg.get(p.replace(".", ""), 0.0) for p in CAPSS_POLLUTANTS},
    }


def _capss() -> pd.DataFrame:
    """Coal power and human NH3, a quarter in 가군 and three quarters in 나군."""
    rows = []
    for district, scale in (("가군", 1.0), ("나군", 3.0)):
        rows.append(
            _capss_row(
                district,
                "에너지산업 연소",
                "공공발전시설",
                "발전용 보일러",
                "유연탄",
                CO=50 * scale,
                NOx=1000 * scale,
                SOx=800 * scale,
                TSP=100 * scale,
                PM10=90 * scale,
                PM25=70 * scale,
                VOCs=10 * scale,
                NH3=5 * scale,
                BC=1 * scale,
            )
        )
        rows.append(_capss_row(district, "기타 면오염원", "동물", "사람", "-", NH3=200 * scale))
    return pd.DataFrame(rows)


# Per year: coal input (EJ), coal power output (EJ), population (thousands).
FLOWS = {2021: (1.2, 0.46, 51830.0), 2030: (0.8, 0.32, 51500.0)}


def _activity(flows: dict[int, tuple[float, float, float]] = FLOWS) -> pd.DataFrame:
    rows = []
    for year, (coal, power, people) in flows.items():
        rows += [
            ("pass-through-sector", *COAL, "input", "regional coal", "EJ", year, coal),
            ("pass-through-sector", *COAL, "output", COAL[0], "EJ", year, power),
            ("supplysector", "electricity", "coal", "coal (conv pul)", "input", COAL[0], "EJ")
            + (year, power),
            ("supplysector", "electricity", "coal", "coal (conv pul)", "output", "electricity")
            + ("EJ", year, power),
            ("demographics", "population", "population", "population", "output", "population")
            + ("thous", year, people),
            ("supplysector", "urban processes", "fire_exting", "fire_exting", "output")
            + ("urban processes", "NA", year, 0.0008),
        ]
    frame = pd.DataFrame(rows, columns=ACTIVITY_COLUMNS[1:])
    frame.insert(0, "scenario", "ref")
    return frame


def _emissions() -> pd.DataFrame:
    rows = [
        ("ref", "supplysector", sector, subsector, technology, species, "Tg", year, value)
        for (sector, subsector, technology, species), by_year in GCAM_TG.items()
        for year, value in by_year.items()
    ]
    return pd.DataFrame(rows, columns=EMISSION_COLUMNS)


def _activity_folder(folder: Path, flows: dict[int, tuple[float, float, float]] = FLOWS) -> Path:
    folder.mkdir(parents=True)
    _activity(flows).to_csv(folder / "ref.csv", index=False)
    _emissions().to_csv(folder / "ref.emissions.csv", index=False)
    manifest = {
        "schema": ACTIVITY_SCHEMA,
        "producer": {"package": "aphiam", "commit": "0" * 40},
        "gcam_region": GCAM_REGION,
        "years": list(YEARS),
        "scenarios": [
            {
                "label": "ref",
                "kind": "xml",
                "source": "ref.xml",
                "table": "ref.csv",
                "emissions_table": "ref.emissions.csv",
                "rows": 12,
            }
        ],
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return folder


def _plant(facility_id: str, facility_type: str, longitude: float, latitude: float) -> dict:
    plant = {c: "" for c in FACILITY_COLUMNS}
    plant.update(
        facility_id=facility_id,
        facility_type=facility_type,
        name=facility_id,
        province="도",
        district="가군",
        latitude=str(latitude),
        longitude=str(longitude),
        capacity_mw="500",
        location_source="test",
    )
    return plant


COAL_PLANT = _plant("plant_a", "power_coal", 127.005, 36.025)
# One plant of every other point family, all in 가군. Without one, a point group whose
# rule sends unlisted districts to the grid has no spatial allocation at all (tested below).
OTHER_PLANTS = [
    _plant("refinery_a", "refinery", 127.003, 36.015),
    _plant("cement_a", "cement", 127.007, 36.015),
    _plant("steel_a", "steel_integrated", 127.005, 36.012),
]


def _reference(folder: Path, plants: list[dict]) -> Path:
    """The packaged tables, with ``plants`` as the whole facility table."""
    shutil.copytree(REFERENCE_DIR, folder)
    pd.DataFrame(plants, columns=list(FACILITY_COLUMNS)).to_csv(
        folder / FACILITIES_FILENAME, index=False
    )
    return folder


def _spatial(folder: Path) -> Path:
    folder.mkdir(parents=True)
    pd.DataFrame(
        {
            "district_id": [1, 2, OPEN_SEA_ID],
            "province": ["도", "도", "바다"],
            "district": ["가군", "나군", "바다"],
            "district_code": ["00001", "00002", ""],
            "land_pixels": [50, 100, 0],
            "water_pixels": [0, 0, 75],
        }
    ).to_csv(folder / DISTRICTS_FILENAME, index=False)
    work = GRID.refine(5)
    raster = np.full(work.shape, OPEN_SEA_ID, dtype=np.int16)
    raster[:10, :5] = 1
    raster[:10, 5:] = 2
    np.save(folder / DISTRICT_RASTER_FILENAME, raster)
    # P21 (fugitive-dust-transport-fraction): half of every cell's fugitive dust reaches InMAP.
    np.save(folder / DUST_FRACTION_FILENAME, np.full(GRID.shape, 0.5))
    weights = [
        ("uniform", district, cell, 1.0)
        for district, cells in DISTRICT_CELLS.items()
        for cell in cells
    ]
    weights += [("population", d, cell, 5.0) for d, cell in POPULATION_CELLS.items()]
    weights += [
        ("industrial", 1, 3, 2.0)
    ]  # 나군 has no industry: its gap-filling order takes over
    frame = pd.DataFrame(weights, columns=["surrogate_id", "district_id", "cell", "weight"])
    frame["district_id"] = frame["district_id"].astype(np.int16)
    frame["cell"] = frame["cell"].astype(np.int32)
    frame.to_parquet(folder / WEIGHTS_FILENAME, index=False)
    return folder


@contextmanager
def _small_world(
    root: Path, plants: list[dict], flows: dict[int, tuple[float, float, float]] = FLOWS
) -> Iterator[Path]:
    """``run.build`` on the synthetic inputs in ``root``. Yields the activity folder.

    The build's own steps all run. Only the workspace paths it would read (the imported
    activity, the spatial weights, CAPSS) and the grids are pointed at the synthetic ones.
    """
    activity = _activity_folder(root / "activity", flows)
    capss = root / "capss.csv"
    _capss().to_csv(capss, index=False)
    imported = root / "workspace_activity"
    build = partial(
        bundle.build_bundle,
        reference_dir=_reference(root / "reference", plants),
        surrogates_dir=_spatial(root / "spatial"),
        capss_path=capss,
        activity_path=imported / ACTIVITY_FILENAME,
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(bundle, "EMISSIONS_GRID", GRID)
        patch.setattr(allocation, "EMISSIONS_GRID", GRID)
        patch.setattr(allocation, "WORKING_GRID", GRID.refine(5))
        patch.setattr(bundle, "build_bundle", build)
        patch.setattr(run, "import_activity", partial(import_activity, output_dir=imported))
        patch.setattr(run, "weights_are_current", lambda: True)
        yield activity


@pytest.fixture(scope="module")
def bundles(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """One bundle with the package's masses (through the CLI), one with GCAM's."""
    root = tmp_path_factory.mktemp("bundle")
    out = {"package": root / "package", "gcam": root / "gcam"}
    with (
        pytest.MonkeyPatch.context() as mp,
        _small_world(root, [COAL_PLANT, *OTHER_PLANTS]) as activity,
    ):
        # Built without a plug-in even where the real one is installed (conftest's
        # no_kepco_plugin, which a module-scoped fixture cannot request).
        mp.setitem(sys.modules, "nzk_emissions_kepco", None)
        years = [str(y) for y in YEARS]
        run.main(
            ["build", "--activity", str(activity), "--no-fetch", "--years", *years]
            + ["--output-dir", str(out["package"])]
        )
        run.build(
            activity,
            output_dir=out["gcam"],
            years=YEARS,
            fetch_inputs=False,
            mass_source="gcam",
        )
    return out


def _manifest(bundle: Path) -> dict:
    return json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))


def _job_inputs(bundle: Path, job: dict) -> tuple[Path, dict]:
    path = bundle / job["emission_inputs"]
    return path.parent, json.loads(path.read_text(encoding="utf-8"))


def _grid(path: Path) -> dict[str, np.ndarray]:
    """Each pollutant field, north-up like the emissions grid, from the COARDS file."""
    with netcdf_file(path, "r", mmap=False) as dataset:
        assert dataset.variables["lat"][:].copy().tolist() == sorted(GRID.lat_centers())
        return {f: dataset.variables[f][:].copy()[::-1].ravel() for f in POINT_FIELDS}


def _emissions_summary(bundle: Path, year: int) -> pd.DataFrame:
    return pd.read_csv(bundle / "ref" / str(year) / "emissions_summary.csv")


@pytest.mark.parametrize("source", ["package", "gcam"])
def test_the_manifest_and_job_inputs_follow_the_bundle_schema(
    bundles: dict[str, Path], source: str
) -> None:
    bundle = bundles[source]
    manifest = _manifest(bundle)
    assert manifest["schema"] == SCHEMA
    assert {"package", "version", "commit"} <= set(manifest["producer"])
    assert manifest["producer"]["package"] == "nzk-emissions"
    assert manifest["mass_source"] == source
    assert [(j["scenario"], j["year"]) for j in manifest["jobs"]] == [("ref", y) for y in YEARS]
    assert manifest["expected_factor_table"] == "gcam_kaist_ef_expected.csv"
    assert (bundle / manifest["factor_tables"]["ref"]).is_file()
    for job in manifest["jobs"]:
        folder, inputs = _job_inputs(bundle, job)
        assert "schema" not in inputs  # only manifest.json declares the schema
        assert (inputs["scenario"], inputs["year"]) == (job["scenario"], job["year"])
        assert inputs["path_resolution"] == "relative_to_this_file"
        by_format = {item["format"]: item for item in inputs["inputs"]}
        assert len(inputs["inputs"]) == 2 and set(by_format) == {"shapefile", "coards"}
        points, grid = by_format["shapefile"], by_format["coards"]
        assert (points["allocation_geometry"], grid["allocation_geometry"]) == ("point", "grid")
        assert points["units"] == "kg/year" and grid["units"] == "kg"
        assert grid["coards_year"] == job["year"]
        for item in inputs["inputs"]:
            assert item["id"] and item["sector"] == "gcam_kaist"
            assert (folder / item["path"]).is_file()
        for suffix in (".shp", ".shx", ".dbf", ".prj"):
            assert (folder / points["path"]).with_suffix(suffix).is_file()
        assert (folder / grid["path"]).read_bytes()[:4] == b"CDF\x01"
        stacks = gpd.read_file(folder / points["path"])
        assert stacks.crs.to_epsg() == 4326
        assert set(STACK_FIELDS) | set(POINT_FIELDS) <= set(stacks.columns)
        assert (stacks[list(STACK_FIELDS[1:])] > 0).all().all()
        assert np.isfinite(stacks[list(POINT_FIELDS)].to_numpy()).all()
        fields = _grid(folder / grid["path"])
        assert all(np.isfinite(v).all() and (v >= 0).all() for v in fields.values())


@pytest.mark.parametrize("source", ["package", "gcam"])
def test_every_placed_kilogram_is_on_the_grid_or_a_stack(
    bundles: dict[str, Path], source: str
) -> None:
    bundle = bundles[source]
    for job in _manifest(bundle)["jobs"]:
        folder, inputs = _job_inputs(bundle, job)
        by_format = {item["format"]: item for item in inputs["inputs"]}
        stacks = gpd.read_file(folder / by_format["shapefile"]["path"])
        grid = _grid(folder / by_format["coards"]["path"])
        emissions_summary = _emissions_summary(bundle, job["year"])
        allocated = emissions_summary.loc[emissions_summary["spatially_allocated"]]
        for pollutant, field in INMAP_FIELDS.items():
            expected = allocated.loc[allocated["pollutant"] == pollutant, "emissions_kg"].sum()
            assert expected > 0
            assert grid[field].sum() + stacks[field].sum() == pytest.approx(expected, rel=1e-9)
        # CAPSS books nothing at sea here, so the sea's cells stay empty.
        sea = list(DISTRICT_CELLS[OPEN_SEA_ID])
        assert all(values[sea].sum() == 0 for values in grid.values())


def test_a_missing_factor_stays_missing_in_the_emissions_summary(bundles: dict[str, Path]) -> None:
    emissions_summary = _emissions_summary(bundles["package"], 2021).set_index(
        ["group_id", "pollutant"]
    )
    # CAPSS gives the population-driven sources NH3 only: their other factors are missing.
    missing = emissions_summary.loc[("oth_population_scaled", "NOx")]
    assert pd.isna(missing["emissions_kg"]) and not missing["spatially_allocated"]
    assert missing["group_status"] == "not_estimated_by_capss"
    assert emissions_summary.loc[("oth_population_scaled", "NH3"), "emissions_kg"] > 0
    reconciliation = pd.read_csv(
        bundles["package"] / "diagnostics" / "mass_conservation_check.csv"
    )
    assert (reconciliation["unestimated_groups"] > 0).all()
    assert set(emissions_summary["mass_source"]) == {"package"}


def test_stacks_and_ground_sources_land_in_their_districts(bundles: dict[str, Path]) -> None:
    bundle = bundles["package"]
    job = _manifest(bundle)["jobs"][0]
    folder, inputs = _job_inputs(bundle, job)
    by_format = {item["format"]: item for item in inputs["inputs"]}
    stacks = gpd.read_file(folder / by_format["shapefile"]["path"]).set_index("point_id")
    # CAPSS puts a quarter of the coal mass in 가군, on its plant, and the rest in 나군,
    # which has no plant and gets a surrogate-located stack with the coal defaults.
    assert set(stacks.index) == {"plant_a", "surrogate_located_power_coal_2"}
    # Coal reaches plant_a as its own plant, the other power groups as the same family's.
    assert stacks.at["plant_a", "method"] == "mixed"
    assert stacks.at["surrogate_located_power_coal_2", "height"] == pytest.approx(
        float(
            pd.read_csv(REFERENCE_DIR / "gcam_kaist_stack_defaults.csv")
            .set_index("facility_type")
            .at["power_coal", "stack_height_m"]
        )
    )
    total = stacks["NOx"].sum()
    assert stacks.at["plant_a", "NOx"] == pytest.approx(0.25 * total)
    emissions_summary = _emissions_summary(bundle, job["year"]).set_index(
        ["group_id", "pollutant"]
    )
    assert total == pytest.approx(emissions_summary.at[("pwr_coal", "NOx"), "emissions_kg"])
    # Human NH3 follows population inside each district.
    grid = _grid(folder / by_format["coards"]["path"])["NH3"]
    people = emissions_summary.at[("oth_population_scaled", "NH3"), "emissions_kg"]
    assert grid[POPULATION_CELLS[1]] == pytest.approx(0.25 * people)
    assert grid[POPULATION_CELLS[2]] == pytest.approx(0.75 * people)


def test_gcam_mass_replaces_only_the_pollutants_gcam_carries(bundles: dict[str, Path]) -> None:
    manifest = _manifest(bundles["gcam"])
    sources = manifest["mass_source_by_pollutant"]["ref"]
    assert {p for p, s in sources.items() if s == "gcam"} == {"NOx", "NH3"}
    assert _manifest(bundles["package"])["mass_source_by_pollutant"]["ref"] == dict.fromkeys(
        CAPSS_POLLUTANTS, "package"
    )
    for year in YEARS:
        gcam = _emissions_summary(bundles["gcam"], year).set_index(["group_id", "pollutant"])
        package = _emissions_summary(bundles["package"], year).set_index(["group_id", "pollutant"])
        for (sector, _, _, species), by_year in GCAM_TG.items():
            group = "pwr_coal" if sector == "electricity" else "oth_population_scaled"
            assert gcam.at[(group, species), "emissions_kg"] == pytest.approx(by_year[year] * 1e9)
            assert gcam.at[(group, species), "mass_source"] == "gcam"
        # GCAM reports no NH3 on the coal plants, so they get none, rather than the
        # package's own NH3.
        assert gcam.at[("pwr_coal", "NH3"), "emissions_kg"] == 0
        assert package.at[("pwr_coal", "NH3"), "emissions_kg"] > 0
        kept = gcam.xs("SOx", level="pollutant")["emissions_kg"]
        pd.testing.assert_series_equal(
            kept, package.xs("SOx", level="pollutant")["emissions_kg"], check_names=False
        )
    split = pd.read_csv(bundles["gcam"] / "diagnostics" / "gcam_mass_split.csv")
    assert set(split["split"]) == {"share"}
    assert (bundles["gcam"] / "diagnostics" / "gcam_mass_coverage.csv").is_file()


# Marine fuel (EJ), and GCAM's NOx on it (kg), which in 2021 is twice CAPSS's. Domestic Ship has
# neither in 2050.
SHIP_FUEL = {
    "Domestic Ship": {2021: 2.0, 2030: 1.0},
    "International Ship": {2021: 6.0, 2030: 6.0, 2050: 3.0},
}
SHIP_NOX = {
    "Domestic Ship": {2021: 600.0, 2030: 300.0},
    "International Ship": {2021: 600.0, 2030: 450.0, 2050: 300.0},
}
SHIP_SECTOR = {"Domestic Ship": "trn_freight", "International Ship": "trn_shipping_intl"}


def _append(path: Path, rows: list[tuple] | list[dict], columns: list[str]) -> None:
    pd.DataFrame(rows, columns=columns).to_csv(path, mode="a", header=False, index=False)


def _add_ships(root: Path, activity: Path) -> None:
    """Ships in CAPSS, the activity and GCAM's emissions of a ``_small_world``.

    CAPSS has cargo ships (a quarter of their NOx and SOx at sea, the rest off 가군) and fishing
    boats (a quarter at sea, the rest off 나군).
    """
    ships = ("비도로이동오염원", "선박")
    capss = [
        _capss_row("바다", *ships, "화물", "경유", NOx=100.0, SOx=10.0) | {"province": "바다"},
        _capss_row("가군", *ships, "화물", "경유", NOx=300.0, SOx=30.0),
        _capss_row("바다", *ships, "어선", "경유", NOx=50.0) | {"province": "바다"},
        _capss_row("나군", *ships, "어선", "경유", NOx=150.0),
    ]
    _append(root / "capss.csv", capss, list(capss[0]))
    _append(
        activity / "ref.csv",
        [
            ("ref", "supplysector", SHIP_SECTOR[ship], ship, "Liquids", "input")
            + ("refined liquids enduse", "EJ", year, value)
            for ship, by_year in SHIP_FUEL.items()
            for year, value in by_year.items()
        ],
        ACTIVITY_COLUMNS,
    )
    _append(
        activity / "ref.emissions.csv",
        [
            ("ref", "supplysector", SHIP_SECTOR[ship], ship, "Liquids", "NOx", "kg", year, value)
            for ship, by_year in SHIP_NOX.items()
            for year, value in by_year.items()
        ]
        # The population's NH3, so GCAM reports NH3 in 2050 too.
        + [("ref", "supplysector", "urban processes", "fire_exting", "fire_exting")
           + ("NH3", "Tg", 2050, 0.0003)],
        EMISSION_COLUMNS,
    )  # fmt: skip


def test_ships_are_held_at_2021_and_kept_at_sea_in_both_modes(tmp_path: Path) -> None:
    # C22 (ships-and-flights-on-international-fuel) and C23
    # (fishing-and-leisure-boats-on-domestic-fuel): the boats, and the ships' open-sea part, stay
    # at each mode's own 2021 mass, and only the port part follows the fuel or GCAM's mass.
    years = (2021, 2030, 2050)
    flows = {**FLOWS, 2050: (0.4, 0.16, 48000.0)}
    with _small_world(tmp_path, [COAL_PLANT, *OTHER_PLANTS], flows) as activity:
        _add_ships(tmp_path, activity)
        for source in ("package", "gcam"):
            run.build(
                activity, output_dir=tmp_path / source, fetch_inputs=False, mass_source=source
            )
    # GCAM's Domestic Ship NOx is split 1 to 2 between ships and boats, as the factors split it.
    # So of GCAM's 2021 mass 200 kg of ships are held at sea, and 400 kg of boats, 100 at sea.
    boats = {"package": 200.0, "gcam": 400.0}
    ships_at_sea = {"package": 100.0, "gcam": 200.0}
    ships_in_port = {
        "package": {2021: 300.0, 2030: 300.0 * 7 / 8, 2050: 300.0 * 3 / 8},
        "gcam": {2021: 0.75 * 800.0, 2030: 0.75 * 550.0, 2050: 0.75 * 300.0},
    }
    for source in ("package", "gcam"):
        for year in years:
            summary = _emissions_summary(tmp_path / source, year)
            kg = summary.set_index(["group_id", "pollutant"])["emissions_kg"]
            assert kg["trn_shipping_fishing_leisure", "NOx"] == pytest.approx(boats[source])
            port = ships_in_port[source][year]
            assert kg["trn_shipping", "NOx"] == pytest.approx(ships_at_sea[source] + port)
            # 가군's cells hold the port ships' NOx alone (its coal plant is a stack), and the
            # sea's cells the held part of the ships and a quarter of the boats.
            grid = _grid(tmp_path / source / "ref" / str(year) / "grid" / "emissions.nc")["NOx"]
            assert grid[list(DISTRICT_CELLS[1])].sum() == pytest.approx(port)
            at_sea = ships_at_sea[source] + 0.25 * boats[source]
            assert grid[list(DISTRICT_CELLS[OPEN_SEA_ID])].sum() == pytest.approx(at_sea)
            # GCAM reports no SOx, so both modes hold the package's own open-sea SOx.
            port_sox = 30.0 * ships_in_port["package"][year] / 300.0
            assert kg["trn_shipping", "SOx"] == pytest.approx(10.0 + port_sox)
    # The coverage table keeps GCAM's own total beside the bundle's. The holds are the difference.
    table = pd.read_csv(tmp_path / "gcam" / "diagnostics" / "gcam_mass_coverage.csv")
    nox = table.loc[table["pollutant"] == "NOx"].set_index("year")
    held_change = nox["bundle_kg"] - nox["gcam_kg"]
    assert held_change.loc[list(years)].tolist() == pytest.approx([0.0, 262.5, 525.0], abs=1e-6)


def test_the_2021_check_at_sea_takes_capss_kg_for_the_package_and_its_share_for_gcam() -> None:
    # CAPSS has 100 of the ships' 400 kg on the open sea. GCAM's 2021 need not be CAPSS's 400 kg,
    # but a quarter of whatever it is has to be the held part.
    key = pd.MultiIndex.from_tuples([("ships", "NOx")])
    at_sea, whole = pd.Series([100.0], index=key), pd.Series([400.0], index=key)

    def held(source: str, emissions_kg: float, held_kg: float) -> pd.DataFrame | None:
        row = ("ships", "NOx", 2021, 1.0, emissions_kg, held_kg)
        columns = ["group_id", "pollutant", "year", "ef_multiplier", "emissions_kg", "held_kg"]
        national = pd.DataFrame([row], columns=columns)
        return bundle._held_open_sea(national, ["ships"], at_sea, whole, {"NOx": source}, "ref")

    assert held("package", 400.0, 100.0).at["ships", "NOx"] == 100.0
    assert held("gcam", 800.0, 200.0).at["ships", "NOx"] == 200.0
    for source, emissions_kg, held_kg in (("package", 800.0, 200.0), ("gcam", 800.0, 100.0)):
        with pytest.raises(bundle.AllocationError, match="on the open sea"):
            held(source, emissions_kg, held_kg)


def test_a_point_group_without_any_facility_stays_on_the_grid(tmp_path: Path) -> None:
    # A point group with no facility of its family anywhere, whose rule sends unlisted
    # districts to the grid, has no spatial allocation at all. Its mass stays on the ground grid.
    with _small_world(tmp_path, [COAL_PLANT]) as activity:
        run.build(activity, output_dir=tmp_path / "out", years=(2021,), fetch_inputs=False)
    assert (tmp_path / "out" / "manifest.json").is_file()


def test_without_years_the_build_writes_every_activity_year_from_2021(tmp_path: Path) -> None:
    # The years come from the activity, to whatever year it ends. 2015 is before the base year,
    # so it gets no job.
    flows = {2015: FLOWS[2021], **FLOWS, 2100: (0.4, 0.16, 40000.0)}
    with _small_world(tmp_path, [COAL_PLANT, *OTHER_PLANTS], flows) as activity:
        run.main(
            ["build", "--activity", str(activity), "--no-fetch"]
            + ["--output-dir", str(tmp_path / "out")]
        )
    jobs = _manifest(tmp_path / "out")["jobs"]
    assert sorted(job["year"] for job in jobs) == [2021, 2030, 2100]
    assert (tmp_path / "out" / "ref" / "2100" / "grid" / "emissions.nc").is_file()


def test_by_default_power_takes_its_factor_calibrated_to_capss_2021(
    bundles: dict[str, Path],
) -> None:
    # K10: power is calibrated to CAPSS unless a run asks for KEPCO's. The manifest says which.
    for built in bundles.values():
        assert _manifest(built)["power_factors"] == {
            "choice": "capss_only",
            "plugin": None,
            "plugin_version": None,
            "table": None,
            "table_sha256": None,
        }
    groups = pd.read_csv(bundles["package"] / "factors" / "ref_groups.csv")
    assert not groups["group_status"].str.startswith("kepco").any()
    check = pd.read_csv(bundles["package"] / "factors" / "uncalibrated_factor_check.csv")
    assert check.empty and "modeled_over_capss" in check.columns


def test_asked_for_kepco_power_takes_kepcos_factor(
    tmp_path: Path, kepco_plugin: Callable[..., Path]
) -> None:
    kepco_plugin(version="9.9.9")
    with _small_world(tmp_path, [COAL_PLANT, *OTHER_PLANTS]) as activity:
        run.main(
            ["build", "--activity", str(activity), "--no-fetch", "--years", "2021"]
            + ["--output-dir", str(tmp_path / "out"), "--power-factors", "kepco"]
        )
    power = _manifest(tmp_path / "out")["power_factors"]
    assert (power["choice"], power["plugin_version"]) == ("kepco", "9.9.9")
    groups = pd.read_csv(tmp_path / "out" / "factors" / "ref_groups.csv")
    status = groups.set_index(["group_id", "pollutant"])["group_status"]
    assert status[("pwr_coal", "NOx")] == "kepco_annual_ef"
    assert status[("pwr_coal", "SOx")] == "capss_2021_calibrated"


@pytest.mark.usefixtures("no_kepco_plugin")
def test_asking_for_kepco_without_the_plugin_stops_the_build(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="error: .*install nzk-emissions-kepco"):
        run.main(["build", "--activity", str(tmp_path), "--no-fetch", "--power-factors", "kepco"])


def test_the_manifest_records_the_code_the_build_started_with(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Each build takes the producer record once, when it starts: a HEAD that moves while it
    # runs (another process commits or switches branch in the same checkout) is not recorded.
    head = {"commit": ""}
    project = bundle.national_projection

    def project_while_head_moves(*args: object, **kwargs: object) -> object:
        head["commit"] = "moved during the build"
        return project(*args, **kwargs)

    monkeypatch.setattr(
        provenance, "_record", lambda: {"package": "nzk-emissions", "commit": head["commit"]}
    )
    monkeypatch.setattr(bundle, "national_projection", project_while_head_moves)
    with _small_world(tmp_path, [COAL_PLANT, *OTHER_PLANTS]) as activity:
        head["commit"] = "at the start"
        run.build(activity, output_dir=tmp_path / "build", years=(2021,), fetch_inputs=False)
        head["commit"] = "at the start again"
        bundle.build_bundle(years=(2021,), output_dir=tmp_path / "bundle")
    assert _manifest(tmp_path / "build")["producer"]["commit"] == "at the start"
    assert _manifest(tmp_path / "bundle")["producer"]["commit"] == "at the start again"


def test_aphiam_reads_the_bundle(bundles: dict[str, Path]) -> None:
    """APHIAM's own checks of the files it hands InMAP, when its reader is installed."""
    inputs_module = pytest.importorskip(
        "aphiam.inmap.emission_inputs", reason="APHIAM is not installed (make install-standalone)"
    )
    for built in bundles.values():
        for job in _manifest(built)["jobs"]:
            folder, inputs = _job_inputs(built, job)
            by_format = {item["format"]: item for item in inputs["inputs"]}
            stacks = inputs_module.validate_emissions_shapefile(
                folder / by_format["shapefile"]["path"]
            )
            assert stacks["elevated"]
            inputs_module.validate_coards_netcdf(folder / by_format["coards"]["path"])
        try:
            from aphiam.schemas import CHECKS, check_package
        except ImportError:  # APHIAM before its check-package command
            continue
        if SCHEMA not in CHECKS:
            pytest.skip(f"the installed APHIAM reads {sorted(CHECKS)}, not {SCHEMA} yet")
        report = check_package(built, expected_schema=SCHEMA)
        assert report["ok"], report["problems"]


# --------------------------------------------------------------------------- gcam_mass


def _members(*rows: tuple[str, str, float]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            {
                "group_id": group,
                "process": "combustion",
                "sector": "elec",
                "subsector": "coal",
                "technology": technology,
                "scenario": "ref",
                "year": 2030,
                "unit": "EJ",
                "value": value,
            }
            for group, technology, value in rows
        ]
    )


def test_technology_masses_use_reported_mass_where_there_is_one() -> None:
    group_factors = pd.DataFrame(
        {
            "group_id": ["pwr", "pwr", "ind"],
            "pollutant": ["NOx", "SOx", "NOx"],
            "group_ief": [2.0, np.nan, 1.0],
            "activity_unit": ["EJ", "EJ", "EJ"],
            "group_status": ["kepco_annual_ef", "not_estimated_by_capss", "capss_2021_calibrated"],
        }
    )
    members = _members(
        ("pwr", "with_kepco", 1.0), ("pwr", "without_kepco", 2.0), ("ind", "x", 0.5)
    )
    uncalibrated_mass = pd.DataFrame(
        {
            "group_id": ["pwr", "pwr", "ind"],
            "sector": ["elec"] * 3,
            "subsector": ["coal"] * 3,
            "technology": ["with_kepco", "with_kepco", "x"],
            "pollutant": ["NOx", "NOx", "NOx"],
            "uncalibrated_id": ["p1", "p1", "p2"],
            "scenario": ["ref", "nz", "ref"],
            "year": [2030, 2030, 2030],
            "uncalibrated_kg": [123.0, 999.0, 7.0],
        }
    )
    masses = gcam_mass.technology_masses(group_factors, members, uncalibrated_mass, "ref")
    kg = masses.set_index(["technology", "pollutant"])["kg"]
    assert kg[("with_kepco", "NOx")] == pytest.approx(123.0)  # this scenario's KEPCO mass
    # No KEPCO factor for this technology: the group's implied factor times its own activity.
    assert kg[("without_kepco", "NOx")] == pytest.approx(mass_from_ef(2.0, 2.0, "EJ"))
    # A calibrated row ignores uncalibrated mass, and a missing factor gives no row, not zero.
    assert kg[("x", "NOx")] == pytest.approx(mass_from_ef(1.0, 0.5, "EJ"))
    assert "SOx" not in set(masses["pollutant"])


def test_technology_masses_without_any_reported_mass_use_the_group_factor() -> None:
    group_factors = pd.DataFrame(
        {
            "group_id": ["pwr"],
            "pollutant": ["NOx"],
            "group_ief": [2.0],
            "activity_unit": ["EJ"],
            "group_status": ["kepco_annual_ef"],
        }
    )
    empty = pd.DataFrame(columns=["group_id", "sector", "subsector", "technology", "pollutant"])
    masses = gcam_mass.technology_masses(group_factors, _members(("pwr", "a", 3.0)), empty, "ref")
    assert masses["kg"].tolist() == pytest.approx([mass_from_ef(2.0, 3.0, "EJ")])


# --------------------------------------------------------------------------- the build command


def test_weights_are_current_only_when_newer_than_every_spatial_rule(tmp_path: Path) -> None:
    assert not run.weights_are_current(tmp_path)
    weights = tmp_path / WEIGHTS_FILENAME
    weights.write_bytes(b"")
    assert run.weights_are_current(tmp_path)
    os.utime(weights, (0, 0))
    assert not run.weights_are_current(tmp_path)


def test_the_cli_reports_an_unreadable_activity_folder(tmp_path: Path) -> None:
    with pytest.raises(SystemExit, match="error: .*no manifest.json"):
        run.main(["build", "--activity", str(tmp_path), "--no-fetch"])
