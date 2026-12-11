"""Where GCAM keeps each emission and what it calls each species (gcam_emission_objects.py)."""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import pytest

from nzk_emissions.factors.tables import load_ef_tables
from nzk_emissions.gcam_nonco2 import gcam_emission_objects, masses


def test_species_names_follow_gcam_kaist() -> None:
    assert gcam_emission_objects.species_name("SOx", "combustion") == "SO2_2"
    assert gcam_emission_objects.species_name("VOCs", "exhaust") == "NMVOC"
    assert gcam_emission_objects.species_name("NH3", "fertilizer") == "NH3_AGR"
    assert gcam_emission_objects.species_name("NH3", "manure") == "NH3_AGR"
    assert gcam_emission_objects.species_name("BC", "residue_burning") == "BC_AWB"
    assert gcam_emission_objects.species_name("TSP", "combustion") is None
    # GCAM's agricultural SO2 has no region number, but crop burning keeps it.
    assert gcam_emission_objects.species_name("SOx", "fertilizer") == "SO2_AGR"
    assert gcam_emission_objects.species_name("SOx", "residue_burning") == "SO2_2_AWB"
    assert gcam_emission_objects.parse_species("SO2_AGR") == ("SOx", "_AGR")
    assert gcam_emission_objects.parse_species("SO2_2_AWB") == ("SOx", "_AWB")
    assert gcam_emission_objects.parse_species("NMVOC_AGR") == ("VOCs", "_AGR")
    assert gcam_emission_objects.parse_species("OC") is None
    assert gcam_emission_objects.parse_species("CH4") is None


def test_power_emissions_sit_on_the_electricity_technology_they_feed(
    make_activity: Callable[..., pd.DataFrame], make_technology: Callable[..., dict[str, object]]
) -> None:
    activity = make_activity(
        [
            ("electricity", "coal", "coal (conv pul)", "input", "elec_coal (conv pul)"),
            (
                "elec_coal (conv pul)",
                "coal (conv pul)",
                "coal (conv pul) (dry)",
                "input",
                "regional coal",
            ),
        ]
    )
    paths = pd.DataFrame(
        [
            make_technology(
                "elec_coal (conv pul)", "coal (conv pul)", "coal (conv pul) (dry)", "pwr_coal"
            ),
            make_technology("electricity", "coal", "coal (conv pul)", "pwr_coal", role="booked"),
            make_technology("cement", "cement", "cement", "ind_cement_process"),
        ]
    )
    emission_objects = gcam_emission_objects.emission_object_map(paths, activity).set_index(
        "technology"
    )
    assert emission_objects.loc["coal (conv pul) (dry)", "object_sector"] == "electricity"
    assert emission_objects.loc["coal (conv pul) (dry)", "object_technology"] == "coal (conv pul)"
    assert emission_objects.loc["coal (conv pul)", "object_technology"] == "coal (conv pul)"
    assert emission_objects.loc["cement", "object_sector"] == "cement"


def test_a_power_path_with_no_electricity_technology_fails(
    make_activity: Callable[..., pd.DataFrame], make_technology: Callable[..., dict[str, object]]
) -> None:
    paths = pd.DataFrame(
        [make_technology("elec_gas (CC)", "gas (CC)", "gas (CC) (dry)", "pwr_gas")]
    )
    with pytest.raises(
        gcam_emission_objects.NonCO2FilesError, match="no single electricity technology"
    ):
        gcam_emission_objects.emission_object_map(paths, make_activity([]))


def test_a_group_on_a_pseudo_technology_needs_a_listed_emission_object(
    make_activity: Callable[..., pd.DataFrame], make_technology: Callable[..., dict[str, object]]
) -> None:
    activity = make_activity(
        [("urban processes", "fire_exting", "fire_exting", "input", "misc emissions sources")]
    )
    population = {
        **make_technology("population", "population", "population", "oth_population_scaled"),
        "sector_type": "demographics",
    }
    paths = pd.DataFrame([population])
    with pytest.raises(gcam_emission_objects.NonCO2FilesError, match="pseudo-technologies"):
        gcam_emission_objects.emission_object_map(paths, activity)
    overrides = pd.DataFrame(
        [
            {
                "group_id": "oth_population_scaled",
                "object_sector_type": "supplysector",
                "object_sector": "urban processes",
                "object_subsector": "fire_exting",
                "object_technology": "fire_exting",
                "reason": "",
            }
        ]
    )
    emission_objects = gcam_emission_objects.emission_object_map(paths, activity, overrides)
    assert emission_objects.loc[0, "object_sector"] == "urban processes"
    assert emission_objects.loc[0, "object_technology"] == "fire_exting"


def test_the_packaged_emission_object_and_splice_tables_load() -> None:
    emission_objects = gcam_emission_objects.load_emission_object_overrides()
    assert set(emission_objects["group_id"]) == {"oth_population_scaled"}
    splices = masses.load_splices()
    rv = splices.set_index("splice_id").loc["rv_inside_cars"]
    assert (rv["first_year"], rv["last_year"]) == (1999, 2006)
    groups = set(load_ef_tables().groups["group_id"])
    assert (
        set(splices["group_id"])
        | set(splices["into_group_id"])
        | set(emission_objects["group_id"])
        <= groups
    )
