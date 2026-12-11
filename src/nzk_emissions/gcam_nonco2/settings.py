"""Define the build's two variants, the statuses a contribution can have, and its file names.

GCAM-KAIST calibrates in 2005, 2010, 2015 and 2021 and runs in five-year periods to 2100
(``CALIBRATION_YEARS`` and ``FUTURE_MODEL_YEARS`` in ``config/constants.py``). The build has two
variants (``VARIANTS``), one per power-factor choice (``POWER_FACTORS`` in
``config/constants.py``, or ``--power-factors``). ``capss_only``, the default, puts 2021 power on
its implied emission factor calibrated to CAPSS 2021, as every source in every calibration year
is calibrated to that year's CAPSS edition. That is N11 (power-2021-capss-by-default).
``kepco`` writes 2021 power from the KEPCO emission factors and needs the nzk-emissions-kepco
plug-in, under K10 (kepco-as-plugin). Its files carry ``_kepco`` before the extension, so both
variants can sit side by side, as GCAM-KAIST names its two tables.

Reads: nothing (constants only).
Writes: nothing. Every other module of the build imports these names.
Decisions: N11 (power-2021-capss-by-default), N15 (pm-species-in-separate-file), K10
(kepco-as-plugin), N4 (gap-keeps-gcam-value), N5 (no-estimate-does-not-block), N23
(biomass-bc-oc-shares-of-pm25)
"""

from __future__ import annotations

from dataclasses import dataclass

from nzk_emissions.config.constants import POWER_FACTORS
from nzk_emissions.config.paths import RESULTS_DIR
from nzk_emissions.factors.tables import UNCALIBRATED_ROW_STATUSES
from nzk_emissions.gcam_nonco2.gcam_emission_objects import (
    SPECIES,
    SPECIES_SUFFIX,
    NonCO2FilesError,
    species_name,
)

# N11 (power-2021-capss-by-default): KEPCO's factors exist for 2021 only, so 2005-2015 power
# stays on its implied factor calibrated to that year's CAPSS edition in both variants.
UNCALIBRATED_FACTOR_YEARS = (2021,)


# The two variants of the files.
@dataclass(frozen=True)
class Variant:
    """One build of the files: whether it uses the uncalibrated factors, and how its files are named."""

    name: str
    suffix: str  # before the first dot of every file the build writes
    uncalibrated_factors: bool
    meaning: str  # one sentence, written into each file's header


# N11 (power-2021-capss-by-default) and its alternative. The ``meaning`` text goes into each XML
# file's header comment, so a reader of the file knows which variant it is.
VARIANTS = {
    "capss_only": Variant(
        "capss_only",
        "",
        False,
        "No KEPCO emission factors. Power uses its implied emission factor calibrated to CAPSS in "
        "2021 as in every other year, so 2021 power equals CAPSS (decision N11).",
    ),
    "kepco": Variant(
        "kepco",
        "_kepco",
        True,
        "2021 power uses KEPCO's emission factors where the generation subsidiaries' CEMS data give "
        "them (K1), and implied emission factors calibrated to CAPSS 2021 elsewhere. "
        "2005-2015 are CAPSS throughout.",
    ),
}
# The variant a build makes unless told otherwise: the power-factor setting.
DEFAULT_VARIANT = POWER_FACTORS


def variant_of(variant: str) -> Variant:
    """The named variant, or a NonCO2FilesError naming the ones there are."""
    if variant not in VARIANTS:
        raise NonCO2FilesError(f"unknown variant {variant!r}: one of {sorted(VARIANTS)}")
    return VARIANTS[variant]


def variant_file(name: str, variant: str = DEFAULT_VARIANT) -> str:
    """A file's name in a variant's build: the variant's suffix before the first dot.

    ``korea_nonco2_capss.xml`` is ``korea_nonco2_capss_kepco.xml`` in the ``kepco`` build, and
    ``gcam_kaist_nonco2.metadata.json`` is ``gcam_kaist_nonco2_kepco.metadata.json``. The
    ``capss_only`` variant's names have no suffix.
    """
    stem, dot, rest = name.partition(".")
    return f"{stem}{variant_of(variant).suffix}{dot}{rest}"


# N23 (biomass-bc-oc-shares-of-pm25): BC and OC as a named fraction of a biomass group's CAPSS
# PM2.5 (``gcam_kaist_nonco2_pm25_fractions.csv`` gives each fraction and its source). The names
# follow ``kepco_pm25_capss_bc``: where the PM2.5 comes from, where the fraction comes from, and
# the species.
PM25_FRACTION_METHODS = frozenset({"capss_pm25_emep_bc", "capss_pm25_speciate_oc"})

# What a contribution to an input-emissions entry can be. Each technology's mass for one species
# and year has a status (set in ``masses``). An entry adds up the contributions of every technology
# on its emission object. POSITIVE: the contribution carries a mass, from the group's implied
# factor calibrated to CAPSS, a proxy group's proxy factor, (2021 power) KEPCO's factor, or a
# named fraction of the group's CAPSS PM2.5 (N23).
POSITIVE = frozenset(
    {
        "capss_edition_calibrated",
        "proxy_group",
        *UNCALIBRATED_ROW_STATUSES,
        *PM25_FRACTION_METHODS,
    }
)
# RESOLVED: known, including "this process cannot emit this species" (a written zero).
RESOLVED = POSITIVE | {"not_emitted"}
# N5 (no-estimate-does-not-block): CAPSS has no estimate for the process, even in 2021 (or a
# proxy's source has none). Such a contribution adds nothing, and does not stop the others
# being written.
NON_BLOCKING = frozenset({"not_estimated_by_capss", "proxy_source_blank"})
# Every other status is a gap, and N4 (gap-keeps-gcam-value) applies: the entry keeps GCAM-KAIST's
# own value. Among them: ``not_reported`` (the edition has no column for the pollutant),
# ``partial_coverage`` (the edition leaves out level-1 categories the group's mass comes from),
# ``not_inventoried`` (N6, edition-zero-is-a-gap: an older edition puts the group at zero
# although CAPSS 2021 estimates it, e.g. biomass and SRF fuels before 2016) and
# ``proxy_source_unresolved`` (a proxy whose source is itself a gap that year).
# N8 (new-species-write-resolved-part): the prefix of a status string for a PM10 or PM2.5 entry
# written from its resolved contributions while a gap stays listed. The text goes into the
# output tables, so it stays as it is.
PARTIAL = "partial (N8): "


# Species, and the files they go to.
# Every species name the build can write: each CAPSS pollutant in its plain, _AGR and _AWB forms.
GCAM_NAMES = frozenset(
    name
    for pollutant in SPECIES
    for process in ("", *SPECIES_SUFFIX)
    if (name := species_name(pollutant, process)) is not None
)
# N15 (pm-species-in-separate-file): the species the core file may write are those GCAM-KAIST
# already carries for Korea, plus BC_AGR, which GCAM-KAIST's Korean output does not have
# (livestock and field-dust BC, 0.03 kt) but goes in the core file so that it alone carries all
# of CAPSS's BC (since file version 0.2.0). Anything else (PM10, PM2.5 and their forms) goes to
# the extension file, EXTENSION_XML, which GCAM-KAIST may load or not.
CORE_SPECIES = frozenset(
    {
        "CO",
        "NOx",
        "SO2_2",
        "NMVOC",
        "NH3",
        "BC",
        "OC",
        "OC_AWB",
        "NOx_AGR",
        "NH3_AGR",
        "NMVOC_AGR",
        "BC_AGR",
        "CO_AGR",
        "SO2_AGR",
        "CO_AWB",
        "NOx_AWB",
        "SO2_2_AWB",
        "NMVOC_AWB",
        "NH3_AWB",
        "BC_AWB",
    }
)
CORE_XML = "korea_nonco2_capss.xml"
EXTENSION_XML = "korea_nonco2_capss_pm.xml"
DEFAULT_OUTPUT_DIR = RESULTS_DIR / "gcam_nonco2"
