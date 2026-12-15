"""Test the whole build (cli.py), with its inputs, its variants and, on the data, its results."""

from __future__ import annotations

import json
from pathlib import Path
import xml.etree.ElementTree as ET

import numpy as np
import pandas as pd
import pytest

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CALIBRATION_YEARS,
    CAPSS_SPLICE_EDITION,
    FUTURE_MODEL_YEARS,
    KG_PER_TG,
    MWH_PER_EJ,
)
from nzk_emissions.config.paths import CAPSS_RAW_DIR
from nzk_emissions.factors.factor_table import calibrate
from nzk_emissions.factors.mapping import group_scenarios
from nzk_emissions.factors.power_factors import load_power_factors, plugin_installed
from nzk_emissions.factors.projection import project
from nzk_emissions.factors.tables import load_ef_tables
from nzk_emissions.gcam_nonco2 import capss_editions as ce
from nzk_emissions.gcam_nonco2 import cli as nonco2_cli
from nzk_emissions.gcam_nonco2 import gcam_emission_objects, settings
from nzk_emissions.gcam_nonco2 import versions as nonco2_versions
from nzk_emissions.run import provenance

ACTIVITY = nonco2_cli.NONCO2_ACTIVITY_DIR
GCAM_EMISSIONS = nonco2_cli.DEFAULT_GCAM_EMISSIONS_DETAIL
# The calibration years' editions, and the 2022 edition for C29's refinery process rows in 2021.
NEEDED = [
    ce.edition_path(year, CAPSS_RAW_DIR) for year in (*CALIBRATION_YEARS, CAPSS_SPLICE_EDITION)
]


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Both variants built on GCAM-KAIST into one folder, side by side."""
    if not (ACTIVITY / "manifest.json").exists() or not all(p.exists() for p in NEEDED):
        pytest.skip(
            "needs the 2005, 2010, 2015, 2021 and 2022 CAPSS editions and an activity folder with "
            "the calibration years"
        )
    if not plugin_installed():
        pytest.skip("needs the nzk-emissions-kepco plug-in for the kepco variant")
    folder = tmp_path_factory.mktemp("gcam_nonco2")
    for variant in settings.VARIANTS:
        nonco2_cli.build_nonco2_files(
            ACTIVITY, gcam_emissions_path=GCAM_EMISSIONS, output_dir=folder, variant=variant
        )
    return folder


def test_the_nonco2_files_on_gcam_kaist_reproduce_capss_and_the_factor_build(built: Path) -> None:
    # The kepco variant: its files end in _kepco, and 2021 power takes KEPCO's factors.
    def kepco(name: str) -> Path:
        return built / settings.variant_file(name, "kepco")

    checks = pd.read_csv(kepco("gcam_kaist_nonco2_checks.csv"))
    # NOx, SOx and NH3 entries carry CAPSS in every year (2021 power takes KEPCO's factors).
    for pollutant in ("NOx", "SOx", "NH3"):
        rows = checks.loc[(checks["pollutant"] == pollutant) & (checks["year"] < 2021)]
        assert np.allclose(rows["written_kg"], rows["capss_total_kg"], rtol=2e-3)
    # 2021 masses equal the factor step's projection group by group.
    technology_mass = pd.read_csv(kepco("gcam_kaist_nonco2_technology_mass.csv"))
    input_emissions_2021 = (
        technology_mass.loc[technology_mass["year"] == 2021]
        .groupby(["group_id", "pollutant"])["kg"]
        .sum(min_count=1)
    )
    tables = load_ef_tables(power_factors=load_power_factors("kepco"))
    from nzk_emissions.run.activity import read_activity_folder

    activity, _ = read_activity_folder(ACTIVITY)
    grouped = group_scenarios(activity, tables)
    frame, edition = ce.read_edition(ce.edition_path(2021, CAPSS_RAW_DIR))
    # The factor build's CAPSS 2021 takes C29's refinery process rows from the 2022 edition.
    frame = ce.splice_base_edition(frame, edition)
    capss = ce.group_mass(frame, edition, tables.capss_rules).totals().reset_index()
    group_factors, _ = calibrate(grouped, "ref", tables, capss)
    projection = project(
        group_factors,
        grouped.totals,
        members=grouped.members,
        uncalibrated_mass=grouped.uncalibrated_mass,
    )
    factor_step = projection.loc[
        (projection["scenario"] == "ref") & (projection["year"] == 2021)
    ].set_index(["group_id", "pollutant"])["emissions_constant_ef_kg"]
    both = pd.concat(
        [input_emissions_2021.rename("written"), factor_step.rename("factor_step")], axis=1
    ).dropna()
    both = both.loc[both["factor_step"] > 0]
    assert np.allclose(both["written"], both["factor_step"], rtol=1e-9)
    # Power coefficients are KEPCO's factors.
    input_emissions = pd.read_csv(
        kepco("gcam_kaist_nonco2_input_emissions.csv"), keep_default_na=False
    )
    coal = input_emissions.loc[
        (input_emissions["object_technology"] == "coal (conv pul)")
        & (input_emissions["species"] == "NOx")
        & (input_emissions["year"] == 2021)
    ]
    output = activity.loc[
        (activity["scenario"] == "ref")
        & (activity["sector"] == "electricity")
        & (activity["technology"] == "coal (conv pul)")
        & (activity["flow"] == "output")
        & (activity["year"] == 2021),
        "value",
    ].sum()
    kg_per_mwh = float(coal["value"].iloc[0]) * KG_PER_TG / (output * MWH_PER_EJ)
    uncalibrated = tables.uncalibrated.set_index("uncalibrated_id").loc[
        "kepco_coal_conv_nox", "factor"
    ]
    # GCAM's database rounds the pass-through output and its cooling technologies apart.
    assert kg_per_mwh == pytest.approx(float(uncalibrated), rel=1e-5)
    # Both files parse and name only inputs the technologies have (checked in the build).
    for name in (settings.CORE_XML, settings.EXTENSION_XML):
        ET.parse(kepco(name))
    # N17 (bc-and-oc-within-pm25): on every technology with a written PM2.5, the BC and OC GCAM carries fit within it.
    carbon = checks.loc[checks["pollutant"] == "BC+OC"]
    assert set(carbon["year"]) == set(CALIBRATION_YEARS)
    assert (carbon["emission_objects_over_pm25"] == 0).all()
    assert (carbon.loc[carbon["year"] == 2021, "emission_objects_with_pm25"] > 0).all()
    # N9 (zero-gcam-values-booked-elsewhere) for OC: GCAM's black-liquor OC on the booked paper technology is zeroed where
    # ind_pulp_paper's PM2.5, which counts it, is calibrated (2015, 2021), and kept before.
    input_emissions = pd.read_csv(kepco("gcam_kaist_nonco2_input_emissions.csv"))
    paper_oc = input_emissions.loc[
        (input_emissions["object_sector"] == "waste biomass for paper")
        & (input_emissions["species"] == "OC")
    ]
    assert set(paper_oc["year"]) == {2015, 2021} and (paper_oc["value"] == 0).all()
    # N8 (new-species-write-resolved-part): 2005 PM10 carries the vehicle exhaust whose road dust the edition leaves out.
    pm10 = checks.set_index(["pollutant", "year"]).loc[("PM10", 2005)]
    assert pm10["written_kg"] == pytest.approx(pm10["capss_total_kg"], rel=2e-3)
    # The build carries the latest recorded version, or is labeled as newer than it. Content
    # matching an older row is a regression (docs/gcam_nonco2.md §4).
    metadata = json.loads((kepco("gcam_kaist_nonco2.metadata.json")).read_text())
    latest = nonco2_versions.load_versions().iloc[-1]["version"]
    version = metadata["version"]
    assert version["version"] in {latest, latest + nonco2_versions.UNRELEASED}, (
        f"the files are version {version['version']}, an older recorded content than {latest}"
    )
    header = (kepco(settings.CORE_XML)).read_text(encoding="utf-8").split("-->")[0]
    assert nonco2_versions.version_note(version) in header
    assert version["variant"] == metadata["variant"]["name"] == "kepco"
    assert "Variant: kepco. " in header
    # A species left out as no-op (CO_AGR, say) is listed once, as left out, never as new.
    left_out = set(metadata["species_left_out"]["species"])
    assert not left_out & set(metadata["new_species"]["species"])


def _entries(path: Path) -> dict[tuple, float]:
    """Every Non-CO2 entry of a non-CO2 file, keyed by sector, subsector, technology (element and
    name), period and species."""
    region = ET.parse(path).getroot().find("world/region")
    entries = {}
    for sector in region:
        for subsector in sector:
            for technology in subsector:
                for period in technology:
                    for entry in period:
                        key = (
                            sector.get("name"),
                            subsector.get("name"),
                            technology.tag,
                            technology.get("name"),
                            int(period.get("year")),
                            entry.get("name"),
                        )
                        entries[key] = float(entry[0].text)
    return entries


def test_the_capss_only_variant_moves_power_alone_and_puts_it_on_capss(built: Path) -> None:
    capss_only = "capss_only"
    for name in (settings.CORE_XML, settings.EXTENSION_XML):
        kepco = _entries(built / settings.variant_file(name, "kepco"))
        capss = _entries(built / settings.variant_file(name, capss_only))
        assert kepco.keys() == capss.keys()
        moved = [key for key in kepco if kepco[key] != capss[key]]
        # Only power entries move, and only where KEPCO's 2021 factors reach: 2021 itself and the
        # coefficients carried from it (read-in overrides, read-ins). The earlier calibration years
        # are CAPSS in both.
        assert moved, f"{name}: no power entry differs between the variants"
        assert [k for k in moved if k[0] != gcam_emission_objects.ELECTRICITY] == []
        assert {k[4] for k in moved} <= {BASE_YEAR, *FUTURE_MODEL_YEARS}
    # capss_only: 2021 power is CAPSS, group by group, with no KEPCO status anywhere.
    technology_mass = pd.read_csv(
        built / settings.variant_file("gcam_kaist_nonco2_technology_mass.csv", capss_only)
    )
    status = pd.read_csv(
        built / settings.variant_file("gcam_kaist_nonco2_group_status.csv", capss_only)
    )
    assert not technology_mass["status"].str.startswith("kepco").any()
    power = set(technology_mass.loc[technology_mass["sector"].str.startswith("elec_"), "group_id"])
    placed = (
        technology_mass.loc[
            (technology_mass["year"] == 2021) & technology_mass["group_id"].isin(power)
        ]
        .groupby(["group_id", "pollutant"])["kg"]
        .sum(min_count=1)
    )
    capss = status.loc[
        (status["year"] == 2021)
        & status["group_id"].isin(power)
        & (status["status"] == "capss_edition_calibrated")
    ].set_index(["group_id", "pollutant"])["capss_kg"]
    both = pd.concat([placed.rename("placed"), capss.rename("capss")], axis=1, join="inner")
    assert len(both) == len(capss) > 0
    assert np.allclose(both["placed"], both["capss"], rtol=1e-12)
    checks = pd.read_csv(built / settings.variant_file("gcam_kaist_nonco2_checks.csv", capss_only))
    assert checks["assigned_kepco_kg"].fillna(0.0).eq(0.0).all()
    # The kepco variant's 2021 coal NOx is KEPCO's, not CAPSS's.
    kepco_mass = pd.read_csv(
        built / settings.variant_file("gcam_kaist_nonco2_technology_mass.csv", "kepco")
    )
    coal = kepco_mass.loc[
        (kepco_mass["year"] == 2021)
        & (kepco_mass["group_id"] == "pwr_coal")
        & (kepco_mass["pollutant"] == "NOx"),
        "kg",
    ].sum()
    assert coal != pytest.approx(capss.loc[("pwr_coal", "NOx")], rel=1e-6)
    # Its files say which variant they are, and carry the version of the table.
    metadata = json.loads(
        (built / settings.variant_file("gcam_kaist_nonco2.metadata.json", capss_only)).read_text()
    )
    latest = nonco2_versions.load_versions().iloc[-1]["version"]
    assert metadata["version"]["version"] in {latest, latest + nonco2_versions.UNRELEASED}
    assert metadata["version"]["variant"] == metadata["variant"]["name"] == capss_only
    header = (
        (built / settings.variant_file(settings.EXTENSION_XML, capss_only))
        .read_text(encoding="utf-8")
        .split("-->")[0]
    )
    meaning = settings.VARIANTS[capss_only].meaning
    assert f"Variant: {capss_only} (the default). {meaning}" in header
    assert f"companion of {settings.variant_file(settings.CORE_XML, capss_only)}" in header


def test_an_unknown_variant_is_refused_before_anything_is_read(tmp_path: Path) -> None:
    with pytest.raises(gcam_emission_objects.NonCO2FilesError, match="unknown variant"):
        nonco2_cli.build_nonco2_files(
            tmp_path, gcam_emissions_path=tmp_path / "none.csv", variant="capss"
        )


def test_the_build_takes_the_producer_record_when_it_starts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The files' build line (code_source) is the record taken then, not when they are written.
    taken: list[str] = []
    monkeypatch.setattr(provenance, "_record", lambda: taken.append("start") or {})
    with pytest.raises(gcam_emission_objects.NonCO2FilesError, match="unknown variant"):
        nonco2_cli.build_nonco2_files(
            tmp_path, gcam_emissions_path=tmp_path / "none.csv", variant="capss"
        )
    assert taken == ["start"]


def test_the_build_needs_gcam_kaists_own_emissions(tmp_path: Path) -> None:
    for gcam_emissions in (None, tmp_path / "missing.csv"):
        with pytest.raises(gcam_emission_objects.NonCO2FilesError, match="make gcam-emissions"):
            nonco2_cli.build_nonco2_files(
                tmp_path, gcam_emissions_path=gcam_emissions, output_dir=tmp_path / "out"
            )
    other = tmp_path / "other.csv"
    pd.DataFrame(
        [{"scenario": "nz", "year": 2021, "gcam_pollutant": "NOx", "gcam_emissions": 1.0}]
    ).to_csv(other, index=False)
    with pytest.raises(
        gcam_emission_objects.NonCO2FilesError,
        match="no calibration-year emissions for scenario 'ref'",
    ):
        nonco2_cli.build_nonco2_files(
            tmp_path, gcam_emissions_path=other, output_dir=tmp_path / "out"
        )
    assert not (tmp_path / "out").exists()


def test_the_xml_split_works_with_no_coefficient_rows() -> None:
    # A build with no year after 2021 (a gcamdata build alone) has no coefficient rows. Their
    # empty, untyped extension column used to turn the concatenated column into objects, and
    # ~True on an object is -2, so splitting the core file from the PM file failed.
    key = dict.fromkeys(gcam_emission_objects.EMISSION_OBJECT_KEY, "x")
    written = pd.DataFrame(
        [
            {**key, "year": 2021, "species": "NOx", "table": "InputEmissions"}
            | {"input_name": "coal", "value": 1.0, "extension": False, "statuses": "s"},
            {**key, "year": 2021, "species": "PM2.5", "table": "InputEmissions"}
            | {"input_name": "coal", "value": 2.0, "extension": True, "statuses": "s"},
        ]
    )
    empty = pd.DataFrame(columns=nonco2_cli.XML_COLUMNS)
    overrides = pd.DataFrame(columns=[*nonco2_cli.XML_COLUMNS, "read_in_override_id"])
    assert pd.concat([written, empty])["extension"].dtype == object
    rows = nonco2_cli.xml_entries(written, empty, overrides)
    assert rows["extension"].dtype == bool
    assert rows.loc[~rows["extension"], "species"].tolist() == ["NOx"]
    assert rows.loc[rows["extension"], "species"].tolist() == ["PM2.5"]


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        ([], "give --activity, --scenarios or --gcamdata-out"),
        (["--gcamdata-out", "out"], "go together"),
        (["--gcam-kaist", "gk", "--activity", "a"], "go together"),
        (
            ["--gcamdata-out", "out", "--gcam-kaist", "gk", "--gcam-emissions", "g.csv"],
            "leave out --gcam-emissions",
        ),
        (
            [
                "--gcamdata-out",
                "out",
                "--gcam-kaist",
                "gk",
                "--gcamdata-tables",
                "--activity",
                "a",
            ],
            "leave out --activity and --scenarios",
        ),
    ],
)
def test_the_command_checks_how_its_inputs_combine(
    argv: list[str], message: str, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit):
        nonco2_cli.main([*argv, "--power-factors", "capss_only"])
    assert message in capsys.readouterr().err
