"""The build's variants and file names (settings.py)."""

from __future__ import annotations

from pathlib import Path

import pytest

from nzk_emissions.factors.power_factors import PowerFactorError
from nzk_emissions.gcam_nonco2 import gcam_emission_objects, settings
from nzk_emissions.gcam_nonco2.cli import build_nonco2_files


def test_every_file_of_a_variant_carries_its_suffix() -> None:
    # capss_only, the default, has GCAM-KAIST's plain names. kepco's end in _kepco.
    assert settings.DEFAULT_VARIANT == "capss_only"
    assert settings.variant_file(settings.CORE_XML) == settings.CORE_XML
    assert settings.variant_file(settings.CORE_XML, "capss_only") == settings.CORE_XML
    assert settings.variant_file(settings.CORE_XML, "kepco") == "korea_nonco2_capss_kepco.xml"
    assert (
        settings.variant_file(settings.EXTENSION_XML, "kepco") == "korea_nonco2_capss_pm_kepco.xml"
    )
    assert (
        settings.variant_file("gcam_kaist_nonco2.metadata.json", "kepco")
        == "gcam_kaist_nonco2_kepco.metadata.json"
    )
    assert settings.VARIANTS["kepco"].uncalibrated_factors
    assert not settings.VARIANTS["capss_only"].uncalibrated_factors
    with pytest.raises(gcam_emission_objects.NonCO2FilesError, match="unknown variant"):
        settings.variant_file(settings.CORE_XML, "capss")


@pytest.mark.usefixtures("no_kepco_plugin")
def test_the_kepco_variant_needs_the_plugin(tmp_path: Path) -> None:
    with pytest.raises(PowerFactorError, match="install nzk-emissions-kepco"):
        build_nonco2_files(tmp_path, variant="kepco")
