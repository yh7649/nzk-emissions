"""Which calibration-year emissions are written, and which GCAM-KAIST ones are kept or zeroed."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.config.constants import CALIBRATION_YEARS, CAPSS_POLLUTANTS, KG_PER_TG
from nzk_emissions.gcam_nonco2 import calibration_year_emissions as cye
from nzk_emissions.gcam_nonco2 import capss_editions as ce
from nzk_emissions.gcam_nonco2 import carbon_cap, gcam_emission_objects, settings


def test_an_emission_object_species_is_written_only_when_its_contributions_are_resolved() -> None:
    assert cye._resolved(pd.Series(["capss_edition_calibrated", "not_estimated_by_capss"]))
    assert cye._resolved(pd.Series(["kepco_annual_ef", "not_emitted"]))
    assert cye._resolved(pd.Series(["not_emitted"]))  # physically impossible: written as zero
    assert not cye._resolved(
        pd.Series(["not_estimated_by_capss"])
    )  # nothing to write: GCAM's stays
    assert not cye._resolved(pd.Series(["not_emitted", "not_estimated_by_capss"]))
    assert not cye._resolved(pd.Series(["capss_edition_calibrated", "partial_coverage"]))
    assert not cye._resolved(pd.Series(["capss_edition_calibrated", "gcam_gap_fill"]))


def test_gcam_input_emissions_are_zeroed_only_when_their_mass_is_counted_elsewhere(
    make_technology: Callable[..., dict[str, object]],
) -> None:
    emission_objects = pd.DataFrame(
        [
            {
                **make_technology("feedstocks", "oil", "oil", "slv_industrial", role="booked"),
                "process": "process",
                "object_sector_type": "supplysector",
                "object_sector": "feedstocks",
                "object_subsector": "oil",
                "object_technology": "oil",
            },
            {
                **make_technology("paper", "bio", "bio", "ind_pulp_paper", role="booked"),
                "process": "process",
                "object_sector_type": "supplysector",
                "object_sector": "paper",
                "object_subsector": "bio",
                "object_technology": "bio",
            },
            {
                **make_technology("hydro", "hydro", "hydro", "none_on_site", role="none"),
                "process": "none",
                "object_sector_type": "supplysector",
                "object_sector": "hydro",
                "object_subsector": "hydro",
                "object_technology": "hydro",
            },
        ]
    )
    existing = pd.DataFrame(
        [
            {
                "object_sector_type": "supplysector",
                "object_sector": s,
                "object_subsector": u,
                "object_technology": t,
                "species": "NMVOC",
                "year": 2021,
                "pollutant": "VOCs",
                "gcam_tg": 0.01,
            }
            for s, u, t in (("feedstocks", "oil", "oil"), ("paper", "bio", "bio"))
        ]
    )
    statuses = pd.DataFrame(
        [
            {
                "year": 2021,
                "group_id": "slv_industrial",
                "pollutant": "VOCs",
                "status": "capss_edition_calibrated",
            },
            {
                "year": 2021,
                "group_id": "ind_pulp_paper",
                "pollutant": "VOCs",
                "status": "not_estimated_by_capss",
            },
        ]
    )
    empty = pd.DataFrame(
        columns=[*gcam_emission_objects.EMISSION_OBJECT_KEY, "species", "year", "statuses", "kg"]
    )
    edition = ce.Edition(2021, Path("x"), False, CAPSS_POLLUTANTS, (), "")
    decided = cye.zero_or_keep(existing, empty, empty, emission_objects, statuses, {2021: edition})
    decided = decided.set_index("object_sector")
    assert decided.loc["feedstocks", "decision"] == "zero"
    assert decided.loc["paper", "decision"] == "keep"
    assert "not_estimated_by_capss" in decided.loc["paper", "reason"]


def test_an_earlier_calibration_years_factor_is_not_copied_forward_into_an_undecided_year() -> (
    None
):
    emission_object = {
        "object_sector_type": "supplysector",
        "object_sector": "chemical feedstocks",
        "object_subsector": "refined liquids",
        "object_technology": "refined liquids",
        "species": "NH3",
        "pollutant": "NH3",
        "statuses": "capss_edition_calibrated",
        "groups": "ind_chem_process",
        "gcam_tg": np.nan,
    }
    written = pd.DataFrame(
        [
            {**emission_object, "year": 2005, "kg": 2.0e7, "value": 0.02},
            {**emission_object, "year": 2010, "kg": 2.2e6, "value": 0.0022},
        ]
    )
    # 2015 is kept on GCAM's own value; 2021 is decided nowhere, so it would take 2010's factor.
    decided = pd.DataFrame([{**emission_object, "year": 2015, "decision": "keep"}])
    zeroed_forward = cye.copied_forward(written, decided, (2005, 2010, 2015, 2021))
    assert zeroed_forward["year"].tolist() == [2021]
    assert zeroed_forward["value"].tolist() == [0.0]
    assert "N7" in zeroed_forward["statuses"].iloc[0]
    assert (
        zeroed_forward["statuses"].iloc[0] == cye.COPIED_FORWARD_NOT_WRITTEN
    )  # no unresolved or activity
    # Nothing to carry when every later year is written or decided.
    decided = pd.concat(
        [decided, pd.DataFrame([{**emission_object, "year": 2021, "decision": "zero"}])]
    )
    assert cye.copied_forward(written, decided, (2005, 2010, 2015, 2021)).empty


def test_species_written_only_as_zeros_over_no_gcam_input_emissions_are_left_out() -> None:
    input_emissions = pd.DataFrame(
        {
            "species": ["SO2_AGR", "SO2_AGR", "NH3", "NH3", "NMVOC_AGR"],
            "value": [0.0, 0.0, 0.0, 0.5, 0.0],
            "gcam_tg": [np.nan, 0.0, 0.2, 0.3, np.nan],
        }
    )
    # A zero over a positive GCAM value is a decision (N9), so a species with one stays.
    zeroed = pd.DataFrame({"species": ["CO_AGR"], "value": [0.0], "gcam_tg": [0.1]})
    coefficients = pd.DataFrame({"species": ["NMVOC_AGR", "BC_AGR"], "value": [0.0, 1e-6]})
    read_in_overrides = pd.DataFrame(columns=["species", "value"])
    left_out = cye.no_op_species(
        pd.concat([input_emissions, zeroed]), coefficients, read_in_overrides, compared=True
    )
    assert left_out == ["NMVOC_AGR", "SO2_AGR"]
    # Without GCAM-KAIST's own values to compare, nothing is left out.
    assert (
        cye.no_op_species(input_emissions, coefficients, read_in_overrides, compared=False) == []
    )


def _technology_mass(group: str, pollutant: str, kg: float, status: str) -> dict[str, object]:
    return {
        "year": 2005,
        "group_id": group,
        "process": "exhaust",
        "sector": "trn_pass_road",
        "subsector": "Bus",
        "technology": "Liquids",
        "activity": 1.0,
        "pollutant": pollutant,
        "kg": kg,
        "status": status,
    }


def test_a_new_species_writes_its_resolved_contributions_over_a_gap(
    make_technology: Callable[..., dict[str, object]],
) -> None:
    technology_mass = pd.DataFrame(
        [
            _technology_mass("trn_bus", "PM10", 5.0, "capss_edition_calibrated"),
            _technology_mass("trn_road_dust", "PM10", np.nan, "partial_coverage"),
            _technology_mass("trn_bus", "NOx", 3.0, "capss_edition_calibrated"),
            _technology_mass("trn_road_dust", "NOx", np.nan, "partial_coverage"),
        ]
    )
    emission_objects = pd.DataFrame(
        [
            {
                **make_technology("trn_pass_road", "Bus", "Liquids", group),
                "process": "exhaust",
                "activity_flow": "input",
                "activity_flow_names": "refined liquids enduse",
                "object_sector_type": "supplysector",
                "object_sector": "trn_pass_road",
                "object_subsector": "Bus",
                "object_technology": "Liquids",
            }
            for group in ("trn_bus", "trn_road_dust")
        ]
    )
    inputs = {("trn_pass_road", "Bus", "Liquids"): pd.Series({"refined liquids enduse": 1.0})}
    written, unresolved, _ = cye.input_emission_rows(
        technology_mass, emission_objects, inputs, frozenset({"PM10"})
    )
    # GCAM-KAIST has its own NOx value to keep (N4, gap-keeps-gcam-value); it has no PM10, so the
    # exhaust is written.
    assert written["species"].tolist() == ["PM10"]
    assert written["kg"].tolist() == [5.0] and written["written_partial"].tolist() == [True]
    assert sorted(unresolved["species"]) == ["NOx", "PM10"]
    # Without the new-species rule nothing is written.
    written, _, _ = cye.input_emission_rows(technology_mass, emission_objects, inputs)
    assert written.empty


def test_oc_from_a_pm25_fraction_is_written_only_where_it_covers_the_emission_object(
    make_technology: Callable[..., dict[str, object]],
) -> None:
    """N23 (biomass-bc-oc-shares-of-pm25): the written OC replaces all of GCAM-KAIST's OC."""
    assert gcam_emission_objects.species_name("OC", "combustion") == "OC"
    wood = [
        _technology_mass("wood", "PM2.5", 10.0, "capss_edition_calibrated"),
        _technology_mass("wood", "BC", 0.33, "capss_pm25_emep_bc"),
        _technology_mass("wood", "OC", 3.511, "capss_pm25_speciate_oc"),
    ]
    oil = [_technology_mass("oil", "PM2.5", 4.0, "capss_edition_calibrated")]
    inputs = {("trn_pass_road", "Bus", "Liquids"): pd.Series({"refined liquids enduse": 1.0})}

    def objects(groups: tuple[str, ...]) -> pd.DataFrame:
        return pd.DataFrame(
            [
                {
                    **make_technology("trn_pass_road", "Bus", "Liquids", group),
                    "process": "exhaust",
                    "activity_flow": "input",
                    "activity_flow_names": "refined liquids enduse",
                    "object_sector_type": "supplysector",
                    "object_sector": "trn_pass_road",
                    "object_subsector": "Bus",
                    "object_technology": "Liquids",
                }
                for group in groups
            ]
        )

    written, unresolved, _ = cye.input_emission_rows(
        pd.DataFrame(wood), objects(("wood",)), inputs
    )
    kg = dict(zip(written["species"], written["kg"]))
    assert kg == {"BC": 0.33, "OC": 3.511, "PM2.5": 10.0}
    assert unresolved.empty
    # Another group on the same emission object has no OC fraction: writing OC from wood alone
    # would drop that group's OC, so the build stops.
    with pytest.raises(gcam_emission_objects.NonCO2FilesError, match="N23"):
        cye.input_emission_rows(pd.DataFrame(wood + oil), objects(("wood", "oil")), inputs)


def test_read_ins_follow_the_calibration_years_rule() -> None:
    new = frozenset({"PM10"})
    # N5 (no-estimate-does-not-block): a process CAPSS does not estimate adds nothing and does not
    # block.
    assert (
        cye.contribution_sum(
            [5.0, np.nan], {"capss_edition_calibrated", "proxy_source_blank"}, "CO", new
        )
        == 5
    )
    assert cye.contribution_sum([np.nan], {"not_estimated_by_capss"}, "CO", new) is None
    assert cye.contribution_sum([0.0], {"not_emitted"}, "CO", new) == 0.0
    # A gap blocks a species GCAM-KAIST carries, but not a new one (N8).
    assert (
        cye.contribution_sum(
            [5.0, np.nan], {"capss_edition_calibrated", "research_gap"}, "CO", new
        )
        is None
    )
    assert (
        cye.contribution_sum(
            [5.0, np.nan], {"capss_edition_calibrated", "research_gap"}, "PM10", new
        )
        == 5
    )


def _written(year: int, kg: float, species: str = "NH3") -> dict[str, object]:
    return {
        "object_sector_type": "supplysector",
        "object_sector": "chemical feedstocks",
        "object_subsector": "coal",
        "object_technology": "coal",
        "species": species,
        "pollutant": species,
        "year": year,
        "kg": kg,
        "value": kg / KG_PER_TG,
        "statuses": "capss_edition_calibrated",
        "groups": "ind_chem_process",
        "gcam_tg": np.nan,
        "written_partial": False,
    }


def test_the_copied_forward_zero_never_covers_a_later_gap() -> None:
    written = pd.DataFrame([_written(2005, 2.0e7)])
    emission_object = {
        k: written.iloc[0][k]
        for k in [*gcam_emission_objects.EMISSION_OBJECT_KEY, "species", "pollutant", "groups"]
    }
    unresolved = pd.DataFrame(
        [
            # 2010: the edition leaves the source out, a gap: GCAM keeps 2005's factor, listed.
            {**emission_object, "year": 2010, "kg": np.nan, "statuses": "partial_coverage"},
            # 2015: CAPSS has no estimate: GCAM-KAIST's own value, none, is written (N7, later-undecided-year-zeroed).
            {**emission_object, "year": 2015, "kg": np.nan, "statuses": "not_estimated_by_capss"},
        ]
    ).assign(written_partial=False)
    decided = pd.DataFrame(
        columns=[*gcam_emission_objects.EMISSION_OBJECT_KEY, "species", "year", "decision"]
    )
    active = {
        (*tuple(written.iloc[0][gcam_emission_objects.EMISSION_OBJECT_KEY]), y)
        for y in (2005, 2010, 2015)
    }
    zeroed_forward = cye.copied_forward(written, decided, CALIBRATION_YEARS, unresolved, active)
    assert zeroed_forward["year"].tolist() == [2015, 2021]
    assert zeroed_forward["statuses"].tolist() == [
        cye.COPIED_FORWARD_NO_ESTIMATE,
        cye.COPIED_FORWARD_NO_ACTIVITY,
    ]
    assert zeroed_forward["value"].tolist() == [0.0, 0.0]
    carries = cye.earlier_factor_copied_forward(written, unresolved)
    assert carries.tolist() == [True, False]


def test_gcam_oc_is_read_for_deciding_and_capping() -> None:
    gcam_emissions = pd.DataFrame(
        [
            {
                "scenario": "ref",
                "sector_type": "supplysector",
                "sector": "electricity",
                "subsector": "biomass",
                "technology": "biomass (conv)",
                "gcam_pollutant": species,
                "year": 2021,
                "gcam_emissions": value,
            }
            for species, value in (("OC", 0.01), ("OC_AWB", 0.0), ("BC", 0.004))
        ]
    )
    oc = cye.gcam_oc(gcam_emissions, "ref", (2021,))
    assert oc["species"].tolist() == ["OC"] and oc["pollutant"].tolist() == ["OC"]
    assert "decision" not in oc  # zero_or_keep decides it, by PM2.5's status
    assert {"OC", "OC_AWB"} <= settings.CORE_SPECIES
    assert "PM2.5" in settings.GCAM_NAMES - cye.gcam_species(gcam_emissions)


def _booked_object(
    make_technology: Callable[..., dict[str, object]],
    sector: str,
    subsector: str,
    technology: str,
    group: str,
) -> dict[str, object]:
    return {
        **make_technology(sector, subsector, technology, group, role="booked"),
        "object_sector_type": "supplysector",
        "object_sector": sector,
        "object_subsector": subsector,
        "object_technology": technology,
    }


def test_oc_booked_elsewhere_is_zeroed_by_the_pm25_that_counts_it(
    make_technology: Callable[..., dict[str, object]],
) -> None:
    """N9 for OC: CAPSS has no OC, so the PM2.5 OC is part of decides (N17).

    Black liquor on ``waste biomass for paper`` is booked to ind_pulp_paper, whose PM2.5 is written
    on the paper technology: N17's cap there cannot reach the OC GCAM keeps on the booked
    technology, so it is zeroed with the BC beside it. A power pass-through is booked to the group
    whose emission object it carries: its PM2.5 is written on the same technology, so the OC is
    kept and capped there. Where the receiving group's PM2.5 is not reported, the OC stays.
    """
    emission_objects = pd.DataFrame(
        [
            _booked_object(
                make_technology, "waste biomass for paper", "biomass", "biomass", "ind_pulp_paper"
            ),
            _booked_object(
                make_technology, "electricity", "biomass", "biomass (conv)", "pwr_biomass"
            ),
        ]
    )
    rows = [("waste biomass for paper", "biomass", "biomass", year) for year in (2010, 2021)] + [
        ("electricity", "biomass", "biomass (conv)", 2021)
    ]
    gcam_emissions = pd.DataFrame(
        [
            {
                "scenario": "ref",
                "sector_type": "supplysector",
                "sector": s,
                "subsector": u,
                "technology": t,
                "gcam_pollutant": "OC",
                "year": year,
                "gcam_emissions": 0.004,
            }
            for s, u, t, year in rows
        ]
    )
    statuses = pd.DataFrame(
        [
            {
                "year": 2010,
                "group_id": "ind_pulp_paper",
                "pollutant": "PM2.5",
                "status": "not_reported",
            },
            {
                "year": 2021,
                "group_id": "ind_pulp_paper",
                "pollutant": "PM2.5",
                "status": "capss_edition_calibrated",
            },
            {
                "year": 2021,
                "group_id": "pwr_biomass",
                "pollutant": "PM2.5",
                "status": "kepco_tsp_capss_size",
            },
        ]
    )
    written = pd.DataFrame(
        [
            {
                "object_sector_type": "supplysector",
                "object_sector": "electricity",
                "object_subsector": "biomass",
                "object_technology": "biomass (conv)",
                "species": "PM2.5",
                "year": 2021,
                "kg": 47.0,
                "written_partial": False,
            }
        ]
    )
    empty = pd.DataFrame(
        columns=[*gcam_emission_objects.EMISSION_OBJECT_KEY, "species", "year", "statuses", "kg"]
    )
    editions = {
        year: ce.Edition(year, Path("x"), False, CAPSS_POLLUTANTS, (), "") for year in (2010, 2021)
    }
    decided = cye.zero_or_keep(
        cye.gcam_oc(gcam_emissions, "ref", (2010, 2021)),
        written,
        empty,
        emission_objects,
        statuses,
        editions,
    ).set_index(["object_sector", "year"])
    paper = decided.loc[("waste biomass for paper", 2021)]
    assert paper["decision"] == "zero" and "booked to ind_pulp_paper" in paper["reason"]
    earlier = decided.loc[("waste biomass for paper", 2010)]
    assert earlier["decision"] == "keep" and "not_reported for PM2.5" in earlier["reason"]
    power = decided.loc[("electricity", 2021)]
    assert power["decision"] == "keep" and "PM2.5 is written here" in power["reason"]
    # The kept power OC is then capped beside its written PM2.5 (N17).
    capped, _, _ = carbon_cap.cap_carbon(written.assign(groups=""), decided.reset_index())
    assert capped["kg"].sum() == pytest.approx(47.0)


def test_bc_booked_elsewhere_follows_the_booking_like_oc(
    make_technology: Callable[..., dict[str, object]],
) -> None:
    """N9 for BC: a booked technology's BC is zeroed when the receiving group is calibrated.

    The district-heat biomass boiler is booked to wst_incineration (G14), which has CAPSS BC in
    2015 and 2021, so its BC is zeroed in both. The gas boiler is booked to pwr_gas: here that
    group has no BC of its own in 2021 but a resolved PM2.5, which counts the BC, so it is zeroed
    too. In 2010 the receiving group reports neither, and GCAM-KAIST's BC stays.
    """
    emission_objects = pd.DataFrame(
        [
            _booked_object(
                make_technology, "district heat", "biomass", "biomass", "wst_incineration"
            ),
            _booked_object(make_technology, "district heat", "gas", "gas", "pwr_gas"),
        ]
    )
    rows = [("biomass", year) for year in (2010, 2015, 2021)] + [("gas", 2021)]
    existing = pd.DataFrame(
        [
            {
                "object_sector_type": "supplysector",
                "object_sector": "district heat",
                "object_subsector": fuel,
                "object_technology": fuel,
                "species": "BC",
                "year": year,
                "pollutant": "BC",
                "gcam_tg": 0.002,
            }
            for fuel, year in rows
        ]
    )

    def status(year: int, group: str, pollutant: str, value: str) -> dict[str, object]:
        return {"year": year, "group_id": group, "pollutant": pollutant, "status": value}

    statuses = pd.DataFrame(
        [
            status(2010, "wst_incineration", "BC", "not_reported"),
            status(2010, "wst_incineration", "PM2.5", "not_reported"),
            status(2015, "wst_incineration", "BC", "capss_edition_calibrated"),
            status(2021, "wst_incineration", "BC", "capss_edition_calibrated"),
            status(2021, "pwr_gas", "BC", "not_estimated_by_capss"),
            status(2021, "pwr_gas", "PM2.5", "capss_edition_calibrated"),
        ]
    )
    empty = pd.DataFrame(
        columns=[*gcam_emission_objects.EMISSION_OBJECT_KEY, "species", "year", "statuses", "kg"]
    )
    editions = {
        year: ce.Edition(year, Path("x"), False, CAPSS_POLLUTANTS, (), "")
        for year in (2010, 2015, 2021)
    }
    decided = cye.zero_or_keep(
        existing, empty, empty, emission_objects, statuses, editions
    ).set_index(["object_subsector", "year"])
    assert decided.loc[("biomass", 2015), "decision"] == "zero"
    assert decided.loc[("biomass", 2021), "decision"] == "zero"
    assert decided.loc[("biomass", 2010), "decision"] == "keep"
    gas = decided.loc[("gas", 2021)]
    assert gas["decision"] == "zero" and "BC counted as part of PM2.5" in gas["reason"]
