"""Coefficients for the years after 2021 (read_ins.py)."""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import pytest

from nzk_emissions.gcam_nonco2 import read_ins


def test_read_in_overrides_write_their_2021_coefficient_into_every_future_period(
    make_activity: Callable[..., pd.DataFrame],
) -> None:
    activity = make_activity(
        [("trn_shipping_intl", "International Ship", "Liquids", "input", "oil")]
    )
    activity["value"] = 0.5
    entry = {
        "object_sector_type": "supplysector",
        "object_sector": "trn_shipping_intl",
        "object_subsector": "International Ship",
        "object_technology": "Liquids",
        "species": "SO2_2",
        "table": "InputEmissions",
        "input_name": "oil",
        "value": 0.01,
        "extension": False,
    }
    input_emissions = pd.DataFrame(
        [{**entry, "year": 2021}, {**entry, "year": 2015, "value": 0.03}]
    )
    read_in_overrides = pd.DataFrame(
        [
            {
                "read_in_override_id": "ships",
                "object_sector": "trn_shipping_intl",
                "object_subsector": "International Ship",
                "object_technology": "Liquids",
                "species": "SO2_2|NOx",
            },
            {
                "read_in_override_id": "typo",
                "object_sector": "electricity",
                "object_subsector": "gas",
                "object_technology": "gas (CC)",  # unescaped: matches nothing, and is reported
                "species": "NOx",
            },
        ]
    )
    rows, unmatched = read_ins.read_in_override_coefficients(
        input_emissions, read_in_overrides, activity, "ref", [2025, 2030]
    )
    # The ships read-in override matches, but it lists NOx, which has no 2021 entry. That is
    # reported too, so a renamed or dropped species cannot hand its future back to GCAM's read-in.
    assert unmatched == ["ships: NOx", "typo"]
    assert rows["year"].tolist() == [2025, 2030]
    assert rows["value"].tolist() == pytest.approx([0.02, 0.02])  # 0.01 Tg / 0.5 EJ in 2021
    assert set(rows["table"]) == {"InputEmissCoeff"} and set(rows["input_name"]) == {"oil"}
    _, unmatched = read_ins.read_in_override_coefficients(
        input_emissions,
        read_in_overrides.iloc[[0]].assign(species="SO2_\\d"),
        activity,
        "ref",
        [2025],
    )
    assert unmatched == []
    packaged = read_ins.load_read_in_overrides()
    assert list(packaged.columns) == [
        "read_in_override_id", "object_sector", "object_subsector", "object_technology",
        "species", "gcam_input", "reason",
    ]  # fmt: skip
    assert "gas \\(CC\\)" in set(packaged["object_technology"])
    # N17 writes capped OC on traditional biomass, so the read-in override covers it (decB-1).
    tradbio = packaged.set_index("read_in_override_id").loc["tradbio_ssp2", "species"]
    assert set(read_ins._alternatives(tradbio)) >= {"BC", "OC"}


def test_alternatives_split_only_at_the_top_level() -> None:
    assert read_ins._alternatives("BC|CO|NMVOC") == ["BC", "CO", "NMVOC"]
    assert read_ins._alternatives("SO2_2|(NOx|NOx_AWB)|a\\|b") == [
        "SO2_2",
        "(NOx|NOx_AWB)",
        "a\\|b",
    ]
    assert read_ins._alternatives("NOx") == ["NOx"]


def test_a_capped_species_a_read_in_override_does_not_list_is_reported() -> None:
    read_in_overrides = pd.DataFrame(
        [
            {
                "read_in_override_id": "tradbio",
                "object_sector": "resid heating TradBio_d\\d+",
                "object_subsector": "traditional biomass",
                "object_technology": "traditional biomass",
                "species": "BC|CO",
            }
        ]
    )
    capped = pd.DataFrame(
        [
            {
                "object_sector": "resid heating TradBio_d1",
                "object_subsector": "traditional biomass",
                "object_technology": "traditional biomass",
                "species": species,
                "year": year,
                "kg": 1.0,
            }
            for species, year in (("OC", 2021), ("BC", 2021), ("OC", 2015))
        ]
    )
    assert read_ins.capped_outside_read_in_overrides(capped, read_in_overrides) == [
        "tradbio: resid heating TradBio_d1 / traditional biomass / traditional biomass OC"
    ]
    assert (
        read_ins.capped_outside_read_in_overrides(
            capped, read_in_overrides.assign(species="BC|CO|OC")
        )
        == []
    )
