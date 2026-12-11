"""BC and OC kept within the written PM2.5 (carbon_cap.py)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.config.constants import KG_PER_TG
from nzk_emissions.gcam_nonco2 import carbon_cap, gcam_emission_objects, settings


def _carbon_row(emission_object: str, species: str, kg: float, **extra) -> dict[str, object]:
    return {
        "object_sector_type": "supplysector",
        "object_sector": emission_object,
        "object_subsector": emission_object,
        "object_technology": emission_object,
        "species": species,
        "year": 2021,
        "pollutant": gcam_emission_objects.parse_species(species)[0]
        if gcam_emission_objects.parse_species(species)
        else "OC",
        "kg": kg,
        "groups": extra.pop("groups", "g"),
        "written_partial": extra.pop("written_partial", False),
        **extra,
    }


def _kept_row(emission_object: str, species: str, kg: float) -> dict[str, object]:
    row = _carbon_row(emission_object, species, np.nan)
    return {
        **{
            k: row[k]
            for k in [*gcam_emission_objects.EMISSION_OBJECT_KEY, "species", "year", "pollutant"]
        },
        "gcam_tg": kg / KG_PER_TG,
        "decision": "keep",
        "reason": "gap: not_estimated",
    }


def test_kept_bc_and_oc_are_scaled_down_to_the_written_pm25() -> None:
    written = pd.DataFrame(
        [
            _carbon_row("biomass", "PM2.5", 1000.0),
            _carbon_row("biomass", "BC", 200.0),
            _carbon_row("biomass", "PM2.5_AWB", 100.0),
            _carbon_row("roomy", "PM2.5", 1000.0),
            # A partial PM2.5 (N8) is not a complete one: it bounds nothing.
            _carbon_row("partial", "PM2.5", 10.0, written_partial=True),
        ]
    )
    decided = pd.DataFrame(
        [
            _kept_row("biomass", "OC", 1600.0),
            _kept_row("biomass", "BC_AWB", 50.0),
            _kept_row("biomass", "OC_AWB", 150.0),
            _kept_row("roomy", "BC", 100.0),
            _kept_row("roomy", "OC", 200.0),
            _kept_row("partial", "BC", 500.0),
            _kept_row("no_pm", "BC", 4000.0),
        ]
    )
    capped_rows, after, table = carbon_cap.cap_carbon(written, decided)
    capped = capped_rows.set_index(["object_sector", "species"])["kg"]
    # 200 kg BC written leaves 800 kg for the 1,600 kg of kept OC: scaled by one half.
    assert capped["biomass", "OC"] == pytest.approx(800.0)
    # Each family against its own PM2.5: BC_AWB and OC_AWB share 100 kg in proportion.
    assert capped["biomass", "BC_AWB"] == pytest.approx(25.0)
    assert capped["biomass", "OC_AWB"] == pytest.approx(75.0)
    assert len(capped) == 3
    decisions = after.set_index(["object_sector", "species"])["decision"]
    assert decisions["biomass", "OC"] == "capped"
    assert (
        decisions["roomy", "BC"]
        == decisions["partial", "BC"]
        == decisions["no_pm", "BC"]
        == ("keep")
    )
    table = table.set_index(["object_sector", "pm25_species"])
    assert table.loc[("biomass", "PM2.5"), "scale"] == pytest.approx(0.5)
    assert table.loc[("biomass", "PM2.5"), "removed_kg"] == pytest.approx(800.0)
    assert table.loc[("roomy", "PM2.5"), "status"] == "within"
    assert ("partial", "PM2.5") not in table.index
    # Afterwards nothing is above its PM2.5.
    assert set(capped_rows["statuses"]) == {carbon_cap.CAPPED}
    input_emissions = pd.concat([written, capped_rows], ignore_index=True)
    kept = after.loc[after["decision"] == "keep"]
    assert carbon_cap.carbon_over_pm25(input_emissions, kept).empty
    # Before the cap, the check sees both families of the biomass emission object above their
    # PM2.5.
    over = carbon_cap.carbon_over_pm25(written, decided)
    assert sorted(over["species_suffix"]) == ["", "_AWB"] and not over["exempt"].any()


def test_written_bc_above_its_pm25_fails_unless_a_factor_step_fix_is_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # No group waits for a factor-step fix today (K6 (power-bc-from-kepco-pm25) landed), so register one for the test.
    monkeypatch.setattr(carbon_cap, "PENDING_BC_OVER_PM25", {"pwr_oil": "K6"})
    written = pd.DataFrame(
        [_carbon_row("oil", "PM2.5", 100.0), _carbon_row("oil", "BC", 300.0, groups="mystery")]
    )
    decided = pd.DataFrame([_kept_row("oil", "OC", 50.0)])
    with pytest.raises(
        gcam_emission_objects.NonCO2FilesError, match="written BC above the written PM2.5"
    ):
        carbon_cap.cap_carbon(written, decided)
    pending = written.assign(groups=["", "ind_nh3_slip|pwr_oil"])
    capped, _, table = carbon_cap.cap_carbon(pending, decided)
    assert capped["kg"].tolist() == [0.0]  # the kept OC beside it is capped to zero
    assert table["status"].iloc[0].startswith("exempt") and "K6" in table["status"].iloc[0]
    over = carbon_cap.carbon_over_pm25(pending, decided.iloc[0:0])
    assert over["exempt"].tolist() == [True]


def test_a_read_in_bc_above_its_read_in_pm25_is_reported() -> None:
    def coefficient(
        emission_object: str,
        species: str,
        value: float,
        statuses: str = "capss_edition_calibrated",
    ):
        return {
            "object_sector_type": "supplysector",
            "object_sector": emission_object,
            "object_subsector": emission_object,
            "object_technology": emission_object,
            "species": species,
            "coefficient": value,
            "statuses": statuses,
        }

    coefficients = pd.DataFrame(
        [
            coefficient("fine", "BC", 1.0),
            coefficient("fine", "PM2.5", 2.0),
            coefficient("over", "BC", 3.0),
            coefficient("over", "PM2.5", 2.0),
            coefficient("over", "BC_AWB", 1.0),  # no PM2.5_AWB beside it: nothing to bound
            coefficient("partial", "BC", 3.0),
            coefficient(
                "partial", "PM2.5", 1.0, settings.PARTIAL + "capss_edition_calibrated|research_gap"
            ),
        ]
    )
    over = carbon_cap.read_in_bc_over_pm25(coefficients)
    assert over["object_sector"].tolist() == ["over"] and over["species_suffix"].tolist() == [""]
    assert carbon_cap.read_in_bc_over_pm25(coefficients.iloc[0:0]).empty
