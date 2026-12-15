"""One calibration year's CAPSS mass per group and per technology (masses.py)."""

from __future__ import annotations

from pathlib import Path
import re

import pandas as pd
import pytest

from nzk_emissions.config.constants import CAPSS_POLLUTANTS
from nzk_emissions.config.paths import REFERENCE_DIR
from nzk_emissions.factors import tables
from nzk_emissions.gcam_nonco2 import calibration_year_emissions as cye
from nzk_emissions.gcam_nonco2 import capss_editions as ce
from nzk_emissions.gcam_nonco2 import masses
from nzk_emissions.gcam_nonco2.gcam_emission_objects import NonCO2FilesError


def test_spliced_groups_share_one_factor_from_pooled_mass() -> None:
    groups = pd.DataFrame({"group_id": ["cars", "rv"], "activity_unit": ["EJ", "EJ"]})
    capss = pd.DataFrame({"NOx": [90.0, 0.0]}, index=["cars", "rv"])
    activity = pd.Series({"cars": 3.0, "rv": 1.0})
    splices = pd.DataFrame(
        [
            {
                "splice_id": "m",
                "first_year": 1999,
                "last_year": 2006,
                "group_id": "rv",
                "into_group_id": "cars",
                "method": "pool",
            }
        ]
    )
    pooled, pooled_activity, partner = masses.splice_groups(capss, activity, groups, splices, 2005)
    assert pooled.loc["rv", "NOx"] == 90.0 and pooled.loc["cars", "NOx"] == 90.0
    assert pooled_activity["rv"] == 4.0
    assert partner == {"rv": "cars", "cars": "rv"}
    same, _, none = masses.splice_groups(capss, activity, groups, splices, 2010)
    assert none == {} and same.loc["rv", "NOx"] == 0.0


def test_a_group_an_old_edition_has_no_class_for_is_not_estimated_and_pools_nothing(
    tmp_path: Path,
) -> None:
    # C23: before 2014 CAPSS has one ship class. Its mass stays with the ships over their own
    # fuel, and the boats, which take the same Domestic Ship fuel, are NE, not a gap (N6).
    pollutants = list(CAPSS_POLLUTANTS)
    zero = dict.fromkeys(pollutants, 0.0)
    groups = pd.DataFrame(
        [
            {
                "group_id": g,
                "factor_method": "capss_2021_calibrated",
                "proxy_source_group_id": "",
                "activity_unit": "EJ",
            }
            for g in ("ships", "boats")
        ]
    )
    capss = pd.DataFrame([{**zero, "NOx": 80.0}, zero], index=["ships", "boats"])
    base_edition_kg = pd.DataFrame(
        [{**zero, "NOx": 20.0}, {**zero, "NOx": 60.0}], index=["ships", "boats"]
    )
    cover = pd.DataFrame(
        [
            {"group_id": g, "pollutant": p, "coverage": 1.0}
            for g in ("ships", "boats")
            for p in pollutants
        ]
    )
    activity = pd.Series({"ships": 4.0, "boats": 1.0})
    splices = pd.DataFrame(
        [
            {
                "splice_id": "ships_one_class",
                "first_year": 1999,
                "last_year": 2013,
                "group_id": "boats",
                "into_group_id": "ships",
                "method": "not_estimated",
            }
        ]
    )
    _, _, partner = masses.splice_groups(capss, activity, groups, splices, 2010)
    assert partner == {}
    edition = ce.Edition(2010, Path("capss_2010.xlsx"), False, tuple(pollutants), (), "")
    overrides = pd.DataFrame(columns=["group_id", "pollutant"])
    table = masses.group_status(
        groups, overrides, capss, cover, activity, edition, splices, base_edition_kg
    ).set_index(["group_id", "pollutant"])
    assert table.at[("boats", "NOx"), "status"] == "not_estimated_by_capss"
    assert table.at[("ships", "NOx"), "status"] == "capss_edition_calibrated"
    assert table.at[("ships", "NOx"), "factor"] == pytest.approx(
        masses.ef_from_mass(80.0, 4.0, "EJ")
    )
    assert table.at[("ships", "NOx"), "merged_with"] == ""
    # An edition with mass for the boats separates them, so the splice no longer fits.
    with pytest.raises(NonCO2FilesError, match="not_estimated"):
        masses.group_status(
            groups,
            overrides,
            capss.assign(NOx=[80.0, 5.0]),
            cover,
            activity,
            edition,
            splices,
            base_edition_kg,
        )
    splices.assign(method="merge").to_csv(tmp_path / masses.SPLICES_FILENAME, index=False)
    with pytest.raises(NonCO2FilesError, match="method must be one of"):
        masses.load_splices(tmp_path)


def test_old_editions_that_leave_a_process_out_block_and_proxies_follow_their_source() -> None:
    pollutants = list(CAPSS_POLLUTANTS)
    zero = dict.fromkeys(pollutants, 0.0)

    def group(group_id: str, method: str, proxy: str = "") -> dict[str, str]:
        return {
            "group_id": group_id,
            "factor_method": method,
            "proxy_source_group_id": proxy,
            "activity_unit": "EJ",
        }

    groups = pd.DataFrame(
        [
            group("wood", "capss_2021_calibrated"),
            group("gas", "capss_2021_calibrated"),
            group("h2_from_wood", "proxy_group", "wood"),
            group("h2_from_gas", "proxy_group", "gas"),
        ]
    )
    capss = pd.DataFrame([zero, {**zero, "NOx": 5.0}], index=["wood", "gas"])
    # CAPSS 2021 estimates wood NOx, but the 2010 edition has none (a fuel it did not separate).
    base_edition_kg = pd.DataFrame(
        [{**zero, "NOx": 2.0}, {**zero, "NOx": 6.0}], index=["wood", "gas"]
    )
    cover = pd.DataFrame(
        [
            {"group_id": g, "pollutant": p, "coverage": 1.0}
            for g in ("wood", "gas")
            for p in pollutants
        ]
    )
    activity = pd.Series(dict.fromkeys(groups["group_id"], 1.0))
    edition = ce.Edition(2010, Path("capss_2010.xlsx"), False, tuple(pollutants), (), "")
    overrides = pd.DataFrame(columns=["group_id", "pollutant"])
    status = masses.group_status(
        groups, overrides, capss, cover, activity, edition, base_edition_kg=base_edition_kg
    ).set_index(["group_id", "pollutant"])["status"]
    assert status["wood", "NOx"] == "not_inventoried"
    assert status["wood", "CO"] == "not_estimated_by_capss"  # estimated in neither edition
    assert status["gas", "NOx"] == "capss_edition_calibrated"
    assert status["h2_from_wood", "NOx"] == "proxy_source_unresolved"
    assert status["h2_from_wood", "CO"] == "proxy_source_blank"
    assert status["h2_from_gas", "NOx"] == "proxy_group"
    assert not cye._resolved(pd.Series(["capss_edition_calibrated", "not_inventoried"]))
    assert not cye._resolved(pd.Series(["capss_edition_calibrated", "proxy_source_unresolved"]))
    assert cye._resolved(pd.Series(["capss_edition_calibrated", "proxy_source_blank"]))
    # In 2021, the base edition's own year, a zero is CAPSS's own "no estimate".
    same_year = ce.Edition(2021, Path("capss_2021.xlsx"), False, tuple(pollutants), (), "")
    status = masses.group_status(
        groups, overrides, capss, cover, activity, same_year, base_edition_kg=base_edition_kg
    ).set_index(["group_id", "pollutant"])["status"]
    assert status["wood", "NOx"] == "not_estimated_by_capss"


def test_biomass_bc_and_oc_are_named_fractions_of_capss_pm25_only_where_pm25_is_calibrated() -> (
    None
):
    """N23 (biomass-bc-oc-shares-of-pm25): BC and OC as fractions of the group's CAPSS PM2.5."""
    pollutants = list(CAPSS_POLLUTANTS)
    zero = dict.fromkeys(pollutants, 0.0)
    groups = pd.DataFrame(
        [
            {
                "group_id": g,
                "factor_method": "capss_2021_calibrated",
                "proxy_source_group_id": "",
                "activity_unit": "EJ",
            }
            for g in ("wood", "coal")
        ]
    )
    # Wood: CAPSS gives PM2.5 but no BC. Coal: CAPSS gives both, so its own BC stays.
    capss = pd.DataFrame(
        [{**zero, "PM2.5": 100.0}, {**zero, "PM2.5": 50.0, "BC": 5.0}], index=["wood", "coal"]
    )
    cover = pd.DataFrame(
        [
            {"group_id": g, "pollutant": p, "coverage": 1.0}
            for g in ("wood", "coal")
            for p in pollutants
        ]
    )
    activity = pd.Series({"wood": 2.0, "coal": 1.0})
    fractions = pd.DataFrame(
        [
            {"group_id": g, "pollutant": p, "fraction_of_pm25": f, "factor_method": m}
            for g in ("wood", "coal")
            for p, f, m in (
                ("BC", 0.033, "capss_pm25_emep_bc"),
                ("OC", 0.3511, "capss_pm25_speciate_oc"),
            )
        ]
    )
    overrides = pd.DataFrame(columns=["group_id", "pollutant"])
    edition = ce.Edition(2021, Path("capss_2021.xlsx"), False, tuple(pollutants), (), "")
    table = masses.group_status(
        groups, overrides, capss, cover, activity, edition, pm25_fractions=fractions
    ).set_index(["group_id", "pollutant"])
    pm25 = table.at[("wood", "PM2.5"), "factor"]
    assert table.at[("wood", "BC"), "status"] == "capss_pm25_emep_bc"
    assert table.at[("wood", "BC"), "factor"] == pytest.approx(0.033 * pm25)
    assert table.at[("wood", "OC"), "status"] == "capss_pm25_speciate_oc"
    assert table.at[("wood", "OC"), "factor"] == pytest.approx(0.3511 * pm25)
    assert pd.isna(table.at[("wood", "OC"), "capss_kg"])  # CAPSS has no OC
    assert table.at[("coal", "BC"), "status"] == "capss_edition_calibrated"
    assert table.at[("coal", "OC"), "status"] == "capss_pm25_speciate_oc"
    assert cye._resolved(pd.Series(["capss_pm25_emep_bc"]))

    # 2015: the edition has no solid-fuel PM2.5 although CAPSS 2021 has, so the PM2.5 is a gap
    # and BC keeps its own status (GCAM-KAIST's CEDS value stays, N16). No OC row is added.
    old = ce.Edition(2015, Path("capss_2015.xlsx"), False, tuple(pollutants), (), "")
    table = masses.group_status(
        groups,
        overrides,
        capss.assign(**{"PM2.5": [0.0, 50.0]}),
        cover,
        activity,
        old,
        base_edition_kg=capss,
        pm25_fractions=fractions.loc[fractions["group_id"] == "wood"],
    ).set_index(["group_id", "pollutant"])
    assert table.at[("wood", "PM2.5"), "status"] == "not_inventoried"
    assert table.at[("wood", "BC"), "status"] == "not_estimated_by_capss"
    assert ("wood", "OC") not in table.index


def test_a_year_given_another_years_edition_is_refused() -> None:
    # N1 (each-year-from-its-own-edition): cli reads each year's edition and passes it in, and
    # year_input_emissions checks the year first, so it needs none of its other inputs here.
    edition = ce.Edition(2015, Path("capss_2015.xlsx"), False, tuple(CAPSS_POLLUTANTS), (), "")
    with pytest.raises(NonCO2FilesError, match="capss_2015.xlsx is the 2015 edition, not 2010"):
        masses.year_input_emissions(2010, pd.DataFrame(), edition, None, None, None, "ref")


def test_no_packaged_pool_splice_joins_groups_that_take_the_same_activity() -> None:
    # A pool divides by its groups' summed activity, so a technology both groups take would
    # count twice. Two rules can name one technology when, field by field, the patterns are the
    # same or one matches the other's text.
    rules = tables.read_reference_table(
        REFERENCE_DIR / tables.GCAM_RULES_FILENAME, tables.GCAM_RULE_COLUMNS
    )
    rules = rules.loc[rules["role"] == "activity"]
    fields = ["sector", "subsector", "technology", "activity_flow_names"]

    def shared(group: str, other: str) -> list[tuple[str, str]]:
        return [
            (a.rule_id, b.rule_id)
            for a in rules.loc[rules["group_id"] == group].itertuples(index=False)
            for b in rules.loc[rules["group_id"] == other].itertuples(index=False)
            if all(
                getattr(a, f) == getattr(b, f)
                or re.fullmatch(getattr(a, f), getattr(b, f))
                or re.fullmatch(getattr(b, f), getattr(a, f))
                for f in fields
            )
        ]

    splices = masses.load_splices()
    for splice in splices.loc[splices["method"] == "pool"].itertuples(index=False):
        assert shared(splice.group_id, splice.into_group_id) == [], splice.splice_id
    # The test can fail: the ship splice's groups both take Domestic Ship fuel, so it is not a pool.
    ships = splices.set_index("splice_id").loc["ships_one_class"]
    assert ships["method"] == "not_estimated"
    assert shared(ships["group_id"], ships["into_group_id"])


def test_packaged_pm25_fractions_have_a_named_source_and_a_positive_fraction(
    tmp_path: Path,
) -> None:
    fractions = masses.load_pm25_fractions()
    assert set(fractions["group_id"]) == {"pwr_biomass", "ind_comb_biomass", "bld_comm_biomass"}
    assert set(fractions["pollutant"]) == {"BC", "OC"}
    bad = fractions.copy()
    bad.loc[0, "fraction_of_pm25"] = 0.0
    bad.loc[1, "source"] = ""
    bad.to_csv(tmp_path / masses.PM25_FRACTIONS_FILENAME, index=False)
    with pytest.raises(NonCO2FilesError, match="between 0 and 1") as error:
        masses.load_pm25_fractions(tmp_path)
    assert "source, source_table and basis are required" in str(error.value)
