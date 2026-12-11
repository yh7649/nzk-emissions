"""Writes the calibration-year emissions as GCAM add-on XML files, each with a header comment.

The tables mirror the data system's (gcam-core ``ModelInterface_headers.txt``):
``InputEmissions`` and ``StbTechOutputEmissions`` on stub technologies, ``OutputEmissions`` on
power and livestock technologies, ``OutputEmissionsAg`` on crops, ``InputEmissionsUnmgd``
(driven by ``land-input``) on unmanaged-land fires and ``OutputEmissionsUnmgd`` on
deforestation, and the matching coefficient tables for new technologies. Sectors, subsectors and
technologies carry ``nocreate="1"``, so a name GCAM-KAIST does not have is ignored. The files add
coefficients only and delete nothing.

Reads: the rows to write (calibration-year emissions, read-in coefficients and read-in overrides),
passed in by ``cli``.
Writes: the text of ``korea_nonco2_capss.xml`` and ``korea_nonco2_capss_pm.xml``, which ``cli``
saves in ``results/gcam_nonco2/``. GCAM-KAIST loads them (outside this repository) and
``run_check/`` checks a run that did.
Decisions: N21 (keep-gdp-controls)
"""

from __future__ import annotations

from pathlib import Path
import re
from xml.sax.saxutils import escape, quoteattr

import pandas as pd

from nzk_emissions.config.constants import GCAM_REGION
from nzk_emissions.gcam_nonco2.gcamdata_build import activity_reader
from nzk_emissions.gcam_nonco2.masses import YearInputEmissions
from nzk_emissions.gcam_nonco2.settings import (
    CORE_XML,
    DEFAULT_VARIANT,
    VARIANTS,
    Variant,
    variant_file,
)
from nzk_emissions.gcam_nonco2.versions import VERSIONS_FILENAME, version_note

# Each GCAM table name (as in the data system's headers) and the XML it becomes. A calibration
# year's mass goes in ``input-emissions`` (Tg), and a later year's read-in coefficient goes in
# ``emiss-coef`` (Tg per unit of driver).
TABLES = {
    # table: (sector element, subsector element, technology element, value element, driver)
    "InputEmissions": ("supplysector", "subsector", "stub-technology", "input-emissions", "input"),
    "StbTechOutputEmissions": (
        "supplysector",
        "subsector",
        "stub-technology",
        "input-emissions",
        "output",
    ),
    "OutputEmissions": ("supplysector", "subsector", "technology", "input-emissions", "output"),
    "OutputEmissionsAg": (
        "AgSupplySector",
        "AgSupplySubsector",
        "AgProductionTechnology",
        "input-emissions",
        "output",
    ),
    "InputEmissionsUnmgd": (
        "AgSupplySector",
        "AgSupplySubsector",
        "UnmanagedLandTechnology",
        "input-emissions",
        "input",
    ),
    "InputEmissCoeff": ("supplysector", "subsector", "stub-technology", "emiss-coef", "input"),
    "OutputEmissCoeff": ("supplysector", "subsector", "stub-technology", "emiss-coef", "output"),
    "OutputEmissCoeffAg": (
        "AgSupplySector",
        "AgSupplySubsector",
        "AgProductionTechnology",
        "emiss-coef",
        "output",
    ),
    "InputEmFactUnmgd": (
        "AgSupplySector",
        "AgSupplySubsector",
        "UnmanagedLandTechnology",
        "emiss-coef",
        "input",
    ),
    "OutputEmissionsUnmgd": (
        "AgSupplySector",
        "AgSupplySubsector",
        "UnmanagedLandTechnology",
        "input-emissions",
        "output",
    ),
    "OutputEmFactUnmgd": (
        "AgSupplySector",
        "AgSupplySubsector",
        "UnmanagedLandTechnology",
        "emiss-coef",
        "output",
    ),
}
# Reading order of the files' sectors. GCAM matches by name, so this is for readers only.
# (sector element or None for any, name pattern). A supplysector no group names goes after
# urban processes, an AgSupplySector with the crops.
SECTOR_GROUPS = (
    ("supplysector", re.compile(r"electricity")),
    (
        "supplysector",
        re.compile(r"refining|gas processing|H2 .*|LH2|process heat dac|desalinated water"),
    ),
    (
        "supplysector",
        re.compile(
            r"iron and steel|.*cement|chemical .*|ammonia|construction.*|mining energy use"
            r"|agricultural energy use|other industrial .*|.*food processing|.*paper"
            r"|industrial processes|N fertilizer|alumin.*"
        ),
    ),
    ("supplysector", re.compile(r"comm .*|resid .*")),
    ("supplysector", re.compile(r"trn_.*")),
    ("supplysector", re.compile(r"urban processes")),
    ("supplysector", re.compile(r"Beef|Dairy|Pork|Poultry|SheepGoat")),
    ("AgSupplySector", re.compile(r"(?!UnmanagedLand$).*")),
    ("AgSupplySector", re.compile(r"UnmanagedLand")),
)
UNGROUPED_SUPPLYSECTOR_RANK = 5.5  # after urban processes, before livestock
# Within a subsector, the calibration-year element before the future one of the same technology.
TECH_ELEMENT_ORDER = (
    "technology",
    "stub-technology",
    "AgProductionTechnology",
    "UnmanagedLandTechnology",
)


def write_xml(rows: pd.DataFrame, path: Path, header: str) -> int:
    """Write calibration-year emission rows as a GCAM add-on file and count its Non-CO2 entries."""
    body, count = xml_body(rows)
    write_xml_text(path, header, body)
    return count


def write_xml_text(path: Path, header: str, body: str) -> None:
    """Write a GCAM add-on file from its header comment and body."""
    path.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n' + f"<!--\n{escape(header)}\n-->\n" + body,
        encoding="utf-8",
    )


def natural_key(name: str) -> tuple:
    """Sort key that reads like a person would: case-blind, and _d2 before _d10."""
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part)
        for part in re.split(r"(\d+)", name.lower())
        if part
    )


def sector_rank(sector_element: str, sector: str) -> float:
    """Where a sector goes in the files: the first group in SECTOR_GROUPS it matches."""
    for rank, (element, pattern) in enumerate(SECTOR_GROUPS):
        if element == sector_element and pattern.fullmatch(sector):
            return float(rank)
    return UNGROUPED_SUPPLYSECTOR_RANK if sector_element == "supplysector" else len(SECTOR_GROUPS)


def xml_body(rows: pd.DataFrame) -> tuple[str, int]:
    """The body of a GCAM add-on file (from ``<scenario>``) and its Non-CO2 entry count.

    Each sector appears once, in reading order (SECTOR_GROUPS: energy supply, industry,
    buildings, transport, urban processes, agriculture, land), with its subsectors and
    technologies in natural order and each technology's periods from the calibration years to 2100.
    GCAM matches every element by name, so the order is for readers only.

    N21 (keep-gdp-controls): the body only adds ``Non-CO2`` entries and deletes nothing, so
    GCAM's GDP controls stay attached and keep acting after 2021. ``nocreate="1"`` makes GCAM
    skip a sector, subsector or technology it does not have instead of creating it.
    """
    lines = ["<scenario>", "<world>"]
    lines.append(f"<region name={quoteattr(GCAM_REGION)}>")
    count = 0
    frame = rows.copy()
    frame["sector_element"] = [TABLES[t][0] for t in frame["table"]]
    frame["tech_element"] = [TABLES[t][2] for t in frame["table"]]
    sectors = sorted(
        frame.groupby(["sector_element", "object_sector"]).groups,
        key=lambda k: (sector_rank(*k), natural_key(k[1])),
    )
    for sector_element, sector in sectors:
        by_sector = frame.loc[
            (frame["sector_element"] == sector_element) & (frame["object_sector"] == sector)
        ]
        subsector_element = TABLES[by_sector["table"].iloc[0]][1]
        lines.append(f'  <{sector_element} name={quoteattr(sector)} nocreate="1">')
        for subsector in sorted(by_sector["object_subsector"].unique(), key=natural_key):
            by_subsector = by_sector.loc[by_sector["object_subsector"] == subsector]
            lines.append(f'    <{subsector_element} name={quoteattr(subsector)} nocreate="1">')
            techs = sorted(
                by_subsector.groupby(["object_technology", "tech_element"]).groups,
                key=lambda k: (natural_key(k[0]), TECH_ELEMENT_ORDER.index(k[1])),
            )
            for tech, tech_element in techs:
                by_tech = by_subsector.loc[
                    (by_subsector["object_technology"] == tech)
                    & (by_subsector["tech_element"] == tech_element)
                ].sort_values(["year", "species"])
                lines.append(f'      <{tech_element} name={quoteattr(tech)} nocreate="1">')
                for year, by_year in by_tech.groupby("year", sort=False):
                    lines.append(f'        <period year="{int(year)}">')
                    for row in by_year.itertuples(index=False):
                        value_element, driver = TABLES[row.table][3], TABLES[row.table][4]
                        lines.append(f"          <Non-CO2 name={quoteattr(row.species)}>")
                        # Seven significant figures, more than GCAM reports back (about six).
                        lines.append(
                            f"            <{value_element}>{row.value:.7g}</{value_element}>"
                        )
                        if driver == "input":
                            lines.append(
                                "            <input-driver><input-name>"
                                f"{escape(row.input_name)}</input-name></input-driver>"
                            )
                        else:
                            lines.append("            <output-driver/>")
                        lines.append("          </Non-CO2>")
                        count += 1
                    lines.append("        </period>")
                lines.append(f"      </{tech_element}>")
            lines.append(f"    </{subsector_element}>")
        lines.append(f"  </{sector_element}>")
    lines += ["</region>", "</world>", "</scenario>", ""]
    return "\n".join(lines), count


def xml_header(  # noqa: PLR0913
    per_year: list[YearInputEmissions],
    activity_dir: Path,
    manifest: dict,
    scenario: str,
    name: str,
    role: str,
    version: dict[str, object],
    built_at: str,
    source: dict[str, object],
    *,
    variant: Variant = VARIANTS[DEFAULT_VARIANT],
) -> str:
    """The header comment of one XML file: what it is, its version and variant, how it was built
    and where to load it.

    The header is not part of the file's body, so it does not change the body's SHA-256 that
    ``versions`` matches against the released versions.
    """
    editions = ", ".join(f"{t.year}: {t.edition.path.name}" for t in per_year)
    released = version_note(version)
    changes = {
        None: "unknown",
        True: "with uncommitted changes",
        False: "no uncommitted changes",
    }[source.get("uncommitted_changes")]
    lines = [
        "South Korea non-CO2 input emissions and coefficients for GCAM-KAIST from CAPSS, through",
        "the nzk-emissions emission factor groups (nzk_emissions.gcam_nonco2).",
        f"File: {name}, {released}.",
        f"Variant: {variant.name}"
        + (" (the default)" if variant.name == DEFAULT_VARIANT else "")
        + f". {variant.meaning}",
        f"Version history: nzk-emissions src/nzk_emissions/reference/{VERSIONS_FILENAME}.",
        f"Built: {built_at} by nzk-emissions {source.get('version')} "
        f"(commit {source.get('commit') or 'unknown'}, {changes}).",
        f"CAPSS editions: {editions}.",
        f"Calibration-year activity: {activity_dir.name} ({scenario}), "
        f"{activity_reader(manifest)}.",
        "Load after every global non-CO2 file that sets Korean emissions or coefficients",
        "(all_energy_emissions.xml, all_unmgd_emissions.xml, all_aglu_emissions*.xml,",
        "all_protected_unmgd_emissions.xml, emission_factor_controls.xml,",
        "ssp*_emissions_factors*.xml): the file loaded later wins. Tested in core GCAM 9 loaded",
        "after the energy, F-gas and ag MAC files and before ind_urb_processing_sectors_MAC.xml.",
        "A calibration-year input-emissions value recalibrates the coefficient, and later periods",
        "copy it.",
        "Values in Tg. Method and caveats: nzk-emissions docs/gcam_nonco2.md.",
    ]
    if role == "extension":
        lines.append(
            f"Optional companion of {variant_file(CORE_XML, variant.name)}: PM10 and PM2.5 as new "
            "species, loaded with it."
            " GCAM-KAIST has no queries for them yet."
        )
    return "\n".join(lines)
