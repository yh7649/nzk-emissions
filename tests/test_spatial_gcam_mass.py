"""Allocating GCAM's own emission masses (``build --mass-source gcam``)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.run.activity import ActivityError, read_emission_tables
from nzk_emissions.spatial import gcam_mass


def _emission(sector: str, technology: str, species: str, value: float, unit: str = "Tg"):
    return {
        "scenario": "ref",
        "sector_type": "supplysector",
        "sector": sector,
        "subsector": technology,
        "technology": technology,
        "species": species,
        "unit": unit,
        "year": 2030,
        "value": value,
    }


def _emission_object(
    sector: str, technology: str, group: str, process: str, role: str = "activity"
):
    return {
        "sector_type": "supplysector",
        "sector": sector,
        "subsector": technology,
        "technology": technology,
        "process": process,
        "rule_id": "r",
        "group_id": group,
        "role": role,
        "activity_flow": "input",
        "activity_flow_names": "x",
        "object_sector_type": "supplysector",
        "object_sector": sector,
        "object_subsector": technology,
        "object_technology": technology,
    }


def _own(sector: str, technology: str, group: str, process: str, pollutant: str, kg: float):
    return {
        "group_id": group,
        "process": process,
        "sector": sector,
        "subsector": technology,
        "technology": technology,
        "scenario": "ref",
        "year": 2030,
        "pollutant": pollutant,
        "kg": kg,
    }


def test_gcam_species_become_capss_pollutants_in_kg() -> None:
    emissions = pd.DataFrame(
        [
            _emission("car", "Liquids", "NOx", 0.002),
            _emission("car", "Liquids", "SO2_2", 0.001),
            _emission("Rice", "Rice", "NH3_AGR", 0.003),
            _emission("Rice", "Rice", "BC_AWB", 1.0, unit="Gg"),
            _emission("car", "Liquids", "OC", 9.0),
            _emission("car", "Liquids", "CH4", 9.0),
        ]
    )
    table = gcam_mass.gcam_kg(emissions).set_index(
        ["object_technology", "pollutant", "species_suffix"]
    )
    assert table.loc[("Liquids", "NOx", ""), "kg"] == pytest.approx(2e6)
    assert table.loc[("Liquids", "SOx", ""), "kg"] == pytest.approx(1e6)
    assert table.loc[("Rice", "NH3", "_AGR"), "kg"] == pytest.approx(3e6)
    assert table.loc[("Rice", "BC", "_AWB"), "kg"] == pytest.approx(1e6)
    assert len(table) == 4  # OC and CH4 have no CAPSS pollutant here


def test_a_technology_s_mass_is_split_by_this_package_s_own_shares() -> None:
    emission_objects = pd.DataFrame(
        [
            _emission_object("car", "Liquids", "exhaust_group", "exhaust"),
            _emission_object("car", "Liquids", "retail_group", "fuel_retail"),
            _emission_object("truck", "Liquids", "truck_group", "exhaust"),
            _emission_object("feedstocks", "oil", "solvents", "process", role="booked"),
        ]
    )
    own = pd.DataFrame(
        [
            _own("car", "Liquids", "exhaust_group", "exhaust", "VOCs", 30.0),
            _own("car", "Liquids", "retail_group", "fuel_retail", "VOCs", 10.0),
            _own("truck", "Liquids", "truck_group", "exhaust", "VOCs", 0.0),
        ]
    )
    emissions = pd.DataFrame(
        [
            _emission("car", "Liquids", "NMVOC", 1e-6),  # 1000 kg
            _emission("truck", "Liquids", "NMVOC", 2e-6),  # the package puts nothing here
            _emission("feedstocks", "oil", "NMVOC", 3e-6),  # a booked technology
            _emission("ghost", "ghost", "NMVOC", 4e-6),  # a technology nothing maps
        ]
    )
    masses, split = gcam_mass.group_masses(emissions, emission_objects, own)
    kg = masses.set_index("group_id")["emissions_kg"]
    assert kg["exhaust_group"] == pytest.approx(750.0)
    assert kg["retail_group"] == pytest.approx(250.0)
    assert kg["truck_group"] == pytest.approx(2000.0)
    assert kg["solvents"] == pytest.approx(3000.0)
    assert kg[gcam_mass.UNMAPPED_GROUP] == pytest.approx(4000.0)
    assert masses["emissions_kg"].sum() == pytest.approx(10000.0)  # nothing dropped
    how = split.set_index("object_technology")["split"]
    assert how["Liquids"].tolist() == ["share", "first_rule"]
    assert how["oil"] == "booked" and how["ghost"] == "unmapped"


def test_pollutants_gcam_does_not_carry_keep_the_package_s_masses() -> None:
    emissions = pd.DataFrame([_emission("car", "Liquids", "NOx", 0.002)])
    sources = gcam_mass.sources_by_pollutant(emissions, ["ref"])
    assert sources["ref"]["NOx"] == "gcam"
    assert sources["ref"]["PM2.5"] == "package"
    projection = pd.DataFrame(
        [
            {
                "group_id": g,
                "pollutant": p,
                "scenario": "ref",
                "year": 2030,
                "activity": 1.0,
                "emissions_constant_ef_kg": kg,
                "ef_multiplier": 1.0,
                "emissions_kg": kg,
                "held_kg": 0.0,
            }
            for g, p, kg in (("a", "NOx", 5.0), ("b", "NOx", 7.0), ("a", "PM2.5", 3.0))
        ]
    )
    masses = pd.DataFrame(
        [
            {
                "group_id": "a",
                "pollutant": "NOx",
                "scenario": "ref",
                "year": 2030,
                "emissions_kg": 2e6,
            }
        ]
    )
    combined = gcam_mass.combine(projection, masses, sources, ["a", "b"]).set_index(
        ["group_id", "pollutant"]
    )
    assert combined.loc[("a", "NOx"), "emissions_kg"] == 2e6
    assert combined.loc[("b", "NOx"), "emissions_kg"] == 0.0  # GCAM reports none for b
    assert combined.loc[("a", "PM2.5"), "emissions_kg"] == 3.0  # GCAM has no PM2.5
    assert np.isnan(combined.loc[("a", "NOx"), "activity"])
    assert combined.loc[("a", "NOx"), "held_kg"] == 0.0  # neither group is a held one


def test_an_activity_folder_without_gcam_emissions_is_refused(tmp_path: Path) -> None:
    folder = tmp_path / "activity"
    folder.mkdir()
    columns = "scenario,sector_type,sector,subsector,technology,flow,flow_name,unit,year,value"
    (folder / "ref.csv").write_text(columns + "\nref,s,a,b,c,input,x,EJ,2021,1\n", "utf-8")
    manifest = {
        "schema": "aphiam/gcam-activity/1",
        "gcam_region": "South Korea",
        "scenarios": [{"label": "ref", "table": "ref.csv"}],
    }
    (folder / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    with pytest.raises(ActivityError, match="no GCAM emissions"):
        read_emission_tables(folder)
    header = "scenario,sector_type,sector,subsector,technology,species,unit,year,value"
    (folder / "ref.emissions.csv").write_text(header + "\nref,s,a,b,c,NOx,Tg,2021,0.1\n", "utf-8")
    manifest["scenarios"][0]["emissions_table"] = "ref.emissions.csv"
    (folder / "manifest.json").write_text(json.dumps(manifest), "utf-8")
    table = read_emission_tables(folder)
    assert table.loc[0, "species"] == "NOx" and table.loc[0, "value"] == 0.1


def test_a_year_gcam_reports_nothing_for_is_refused_not_zero() -> None:
    sources = {"ref": {"NOx": "gcam"}}
    projection = pd.DataFrame(
        [
            {
                "group_id": "a",
                "pollutant": "NOx",
                "scenario": "ref",
                "year": year,
                "activity": 1.0,
                "emissions_constant_ef_kg": 5.0,
                "ef_multiplier": 1.0,
                "emissions_kg": 5.0,
            }
            for year in (2030, 2050)
        ]
    )
    masses = pd.DataFrame(
        [{"group_id": "a", "pollutant": "NOx", "scenario": "ref", "year": 2030, "emissions_kg": 1}]
    )
    with pytest.raises(ValueError, match=r"not in \[2050\]"):
        gcam_mass.combine(projection, masses, sources, ["a"])


def test_scenarios_that_end_in_different_years_each_keep_their_own_years() -> None:
    ends = {"short": (2021, 2050), "long": (2021, 2050, 2100)}
    sources = {scenario: {"NOx": "gcam"} for scenario in ends}
    projection = pd.DataFrame(
        [
            {
                "group_id": "a",
                "pollutant": "NOx",
                "scenario": scenario,
                "year": year,
                "activity": 1.0,
                "emissions_constant_ef_kg": 5.0,
                "ef_multiplier": 1.0,
                "emissions_kg": 5.0,
            }
            for scenario, years in ends.items()
            for year in years
        ]
    )
    masses = pd.DataFrame(
        [
            {"group_id": "a", "pollutant": "NOx", "scenario": s, "year": y, "emissions_kg": 1.0}
            for s, years in ends.items()
            for y in years
        ]
    )
    combined = gcam_mass.combine(projection, masses, sources, ["a"])
    written = combined.groupby("scenario")["year"].apply(lambda y: tuple(sorted(y))).to_dict()
    assert written == ends


def test_gcam_emissions_without_any_capss_species_keep_the_package_masses() -> None:
    emissions = pd.DataFrame([_emission("car", "Liquids", "CH4", 0.5)])
    emission_objects = pd.DataFrame(
        [_emission_object("car", "Liquids", "exhaust_group", "exhaust")]
    )
    own = pd.DataFrame([_own("car", "Liquids", "exhaust_group", "exhaust", "NOx", 3.0)])
    masses, split = gcam_mass.group_masses(emissions, emission_objects, own)
    assert masses.empty and split.empty
    sources = gcam_mass.sources_by_pollutant(emissions, ["ref"])
    assert set(sources["ref"].values()) == {"package"}
    projection = own.rename(columns={"kg": "emissions_kg"})
    table = gcam_mass.coverage(emissions, own, emission_objects, split, projection)
    table = table.set_index("pollutant")
    assert table.loc["NOx", "package_kg"] == 3.0
    assert table.loc["NOx", "package_not_in_gcam_kg"] == 3.0
    assert table.loc["NOx", "bundle_kg"] == 3.0


# --------------------------------------------------------------- the ship holds (C22, C23)

SHIP_YEARS = (2015, 2021, 2030, 2050)
TRAJECTORIES = {
    "boats": "held_2021_mass",
    "ships": "open_sea_held_2021",
    "trucks": "constant_2021",
}
SEA_SHARE = pd.DataFrame([("ships", "NOx", 0.25)], columns=["group_id", "pollutant", "share"])


def _ship_projection() -> pd.DataFrame:
    """The package's own rows. Its PM2.5 is already held, and its NOx is what GCAM replaces."""
    rows = [
        (group, pollutant, "ref", year, 1.0, 9.0, 1.0, 9.0, 9.0 if group == "boats" else 0.0)
        for group in TRAJECTORIES
        for pollutant in ("NOx", "PM2.5")
        for year in SHIP_YEARS
    ]
    columns = ["group_id", "pollutant", "scenario", "year", "activity"]
    columns += ["emissions_constant_ef_kg", "ef_multiplier", "emissions_kg", "held_kg"]
    return pd.DataFrame(rows, columns=columns)


def _ship_masses(nox: dict[str, dict[int, float]]) -> pd.DataFrame:
    return pd.DataFrame(
        [
            (g, "NOx", "ref", year, kg)
            for g, by_year in nox.items()
            for year, kg in by_year.items()
        ],
        columns=["group_id", "pollutant", "scenario", "year", "emissions_kg"],
    )


def _combine_ships(nox: dict[str, dict[int, float]]) -> pd.DataFrame:
    sources = {"ref": {"NOx": "gcam", "PM2.5": "package"}}
    combined = gcam_mass.combine(
        _ship_projection(),
        _ship_masses(nox),
        sources,
        list(TRAJECTORIES),
        TRAJECTORIES,
        SEA_SHARE,
    )
    return combined.set_index(["group_id", "pollutant", "year"]).sort_index()


# GCAM's NOx after the split over groups. Domestic Ship has no fuel left in 2050, so GCAM reports
# none for either ship group that year.
GCAM_NOX = {
    "boats": {2015: 50.0, 2021: 40.0, 2030: 10.0},
    "ships": {2015: 90.0, 2021: 80.0, 2030: 60.0},
    "trucks": {2015: 7.0, 2021: 6.0, 2030: 5.0, 2050: 4.0},
}


def test_gcam_s_ship_masses_are_held_at_their_own_2021_like_the_package_s() -> None:
    combined = _combine_ships(GCAM_NOX)
    kg, held = combined["emissions_kg"], combined["held_kg"]
    # C23: the boats stay at GCAM's 2021 mass while GCAM's falls, also with no mass in 2050.
    assert [kg["boats", "NOx", y] for y in SHIP_YEARS] == [50.0, 40.0, 40.0, 40.0]
    assert [held["boats", "NOx", y] for y in SHIP_YEARS] == [0.0, 40.0, 40.0, 40.0]
    # C22: a quarter of 2021 stays at sea, and the other three quarters follow GCAM.
    assert [held["ships", "NOx", y] for y in SHIP_YEARS] == [0.0, 20.0, 20.0, 20.0]
    assert [kg["ships", "NOx", y] for y in SHIP_YEARS] == [90.0, 80.0, 20.0 + 45.0, 20.0]
    # Every other group takes GCAM's mass as it is.
    assert [kg["trucks", "NOx", y] for y in SHIP_YEARS] == [7.0, 6.0, 5.0, 4.0]
    assert (held["trucks"] == 0.0).all()
    # A pollutant GCAM does not report keeps the package's own masses and holds.
    pm = combined.xs("PM2.5", level="pollutant")
    assert (pm["emissions_kg"] == 9.0).all() and (pm.loc["boats", "held_kg"] == 9.0).all()


def test_a_held_group_without_gcam_mass_in_2021_is_refused_or_stays_zero() -> None:
    # GCAM reports none for the boats in any year: a real zero, like any other group's.
    without = {group: by_year for group, by_year in GCAM_NOX.items() if group != "boats"}
    assert (_combine_ships(without).loc[("boats", "NOx"), "emissions_kg"] == 0.0).all()
    # None in 2021 but some in 2030: holding zero would drop GCAM's 2030 mass.
    with pytest.raises(ValueError, match="no 2021 mass to hold.*boats"):
        _combine_ships(without | {"boats": {2030: 10.0}})


def test_the_coverage_table_shows_what_the_holds_change() -> None:
    emissions = pd.DataFrame(
        [
            {**_emission("trn_freight", "Domestic Ship", "NOx", value, unit="kg"), "year": year}
            for year, value in ((2021, 40.0), (2030, 10.0), (2060, 1.0))
        ]
    )
    objects = pd.DataFrame([_emission_object("trn_freight", "Domestic Ship", "boats", "exhaust")])
    own = pd.DataFrame(
        [
            {**_own("trn_freight", "Domestic Ship", "boats", "exhaust", "NOx", 3.0), "year": year}
            for year in (2021, 2030)
        ]
    )
    projection = own.rename(columns={"kg": "emissions_kg"}).assign(held_kg=0.0)
    masses, split = gcam_mass.group_masses(emissions, objects, own)
    combined = gcam_mass.combine(
        projection, masses, {"ref": {"NOx": "gcam"}}, ["boats"], TRAJECTORIES, SEA_SHARE
    )
    table = gcam_mass.coverage(emissions, own, objects, split, combined).set_index("year")
    assert table["gcam_kg"].tolist() == pytest.approx([40.0, 10.0, 1.0])
    assert table.loc[[2021, 2030], "bundle_kg"].tolist() == pytest.approx([40.0, 40.0])
    assert np.isnan(table.loc[2060, "bundle_kg"])  # not a year of the projection
