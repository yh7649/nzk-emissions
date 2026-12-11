"""Map where GCAM keeps each emission, and what GCAM calls each pollutant.

Shared by the non-CO2 file build (``gcam_nonco2/cli.py``), which writes CAPSS masses onto GCAM
technologies, and by the build's GCAM-mass mode (``spatial/gcam_mass.py``), which reads GCAM's own
masses back off them. A technology in the factor step's mapping carries its own emission object,
except an ``elec_*`` fuel node, whose emissions GCAM keeps on the ``electricity`` pass-through
technology it feeds, and a group whose activity data is a pseudo-technology (population), whose
emission object is on the technology ``gcam_kaist_emission_objects.csv`` names. Species carry
GCAM-KAIST's names: SO2 by region (``SO2_2`` for Korea), ``_AGR`` for fertilizer, manure and field
dust, ``_AWB`` for crop residue burning.

Reads: ``gcam_kaist_emission_objects.csv`` (packaged, ``reference/``).
Writes: nothing. It returns the emission object of every mapped technology, and the species names,
to ``cli`` and the other modules of the build, and to ``spatial/gcam_mass.py`` and
``spatial/bundle.py``.
Decisions: N12 (cement-kiln-on-process-heat), N14 (population-sources-on-fire-exting), N23
(biomass-bc-oc-shares-of-pm25)
"""

from __future__ import annotations

from pathlib import Path
import re

import pandas as pd

from nzk_emissions.config.paths import REFERENCE_DIR

# CAPSS pollutant -> GCAM-KAIST species. GCAM numbers SO2 by world region group (Korea's is
# SO2_2) and calls VOCs NMVOC.
SPECIES = {
    "CO": "CO",
    "NOx": "NOx",
    "SOx": "SO2_2",
    "VOCs": "NMVOC",
    "NH3": "NH3",
    "BC": "BC",
    "PM10": "PM10",
    "PM2.5": "PM2.5",
}
# OC has no CAPSS pollutant. The build writes it only as a named fraction of a biomass group's
# PM2.5 (N23, biomass-bc-oc-shares-of-pm25), so it stays out of SPECIES, which ``parse_species``
# also uses to read GCAM-KAIST's own values back.
OC = "OC"
# N12 (cement-kiln-on-process-heat): GCAM has no TSP species, so TSP (calcination dust
# included) is never written.
NOT_WRITTEN = ("TSP",)
# GCAM-KAIST keeps agricultural emissions as separate species families: _AWB for crop residue
# burning, _AGR for fertilizer, manure and field dust. The key is the factor group's process.
SPECIES_SUFFIX = {
    "residue_burning": "_AWB",
    "fertilizer": "_AGR",
    "manure": "_AGR",
    "field_dust": "_AGR",
}
SUFFIXES = ("_AWB", "_AGR")
# GCAM names SO2 by world region (SO2_1 ... SO2_4), and any of them is CAPSS's SOx.
SO2_NAME = re.compile(r"SO2(_\d+)?")
# Agricultural SO2 has no region number in GCAM (SO2_AGR), unlike crop burning (SO2_2_AWB).
AGR_SO2 = "SO2_AGR"
ELECTRICITY = "electricity"
EMISSION_OBJECTS_FILENAME = "gcam_kaist_emission_objects.csv"
# Sector types that are bookkeeping, not technologies GCAM can attach emissions to.
PSEUDO_SECTOR_TYPES = frozenset({"demographics"})
EMISSION_OBJECT_KEY = [
    "object_sector_type",
    "object_sector",
    "object_subsector",
    "object_technology",
]


class NonCO2FilesError(ValueError):
    """Raised when emission objects or the non-CO2 files cannot be built consistently."""


def species_name(pollutant: str, process: str) -> str | None:
    """GCAM-KAIST's species for a CAPSS pollutant on a process, or None if GCAM-KAIST carries none."""
    if pollutant in NOT_WRITTEN:
        return None
    species_suffix = SPECIES_SUFFIX.get(process, "")
    if pollutant == "SOx" and species_suffix == "_AGR":
        return AGR_SO2
    return (OC if pollutant == OC else SPECIES[pollutant]) + species_suffix


def parse_species(name: str) -> tuple[str, str] | None:
    """A GCAM species name as (CAPSS pollutant, family suffix), or None if CAPSS has no match."""
    suffix = next((s for s in SUFFIXES if name.endswith(s)), "")
    base = name[: -len(suffix)] if suffix else name
    if SO2_NAME.fullmatch(base):
        return ("SOx", suffix)
    reverse = {gcam: capss for capss, gcam in SPECIES.items()}
    return (reverse[base], suffix) if base in reverse else None


def load_emission_object_overrides(reference_dir: Path = REFERENCE_DIR) -> pd.DataFrame:
    """Groups whose activity is not a GCAM technology, and the technology with their emissions."""
    return pd.read_csv(reference_dir / EMISSION_OBJECTS_FILENAME, dtype=str, keep_default_na=False)


def emission_object_map(
    technology_map: pd.DataFrame, activity: pd.DataFrame, overrides: pd.DataFrame | None = None
) -> pd.DataFrame:
    """Every mapped technology with the GCAM technology that holds its calibration-year emissions.

    A technology carries its own emission object, except an ``elec_*`` fuel node, whose emission
    object is on the ``electricity`` pass-through technology that takes that node's output: GCAM
    keeps power emissions there, driven by electricity output. A group listed in
    ``gcam_kaist_emission_objects.csv`` goes to the technology named there. One whose technology is
    a pseudo-technology (population) must be listed (N14, population-sources-on-fire-exting: the
    population-scaled group goes on urban processes / fire_exting).
    """
    fixed = (
        {
            row.group_id: (
                row.object_sector_type,
                row.object_sector,
                row.object_subsector,
                row.object_technology,
            )
            for row in overrides.itertuples(index=False)
        }
        if overrides is not None
        else {}
    )
    known = set(
        map(tuple, activity[["sector", "subsector", "technology"]].drop_duplicates().to_numpy())
    )
    for group_id, emission_object in fixed.items():
        if tuple(emission_object[1:]) not in known:
            raise NonCO2FilesError(
                f"{EMISSION_OBJECTS_FILENAME}: emission object of {group_id} "
                f"{emission_object[1:]} is not in the activity"
            )
    # Which electricity pass-through technology takes each elec_* node's output, by input name.
    feeds = activity.loc[
        (activity["sector"] == ELECTRICITY) & (activity["flow"] == "input"),
        ["sector_type", "sector", "subsector", "technology", "flow_name"],
    ].drop_duplicates()
    by_input = {name: rows for name, rows in feeds.groupby("flow_name")}
    records, without_object = [], []
    pseudo = []
    for row in technology_map.itertuples(index=False):
        emission_object = (row.sector_type, row.sector, row.subsector, row.technology)
        if row.group_id in fixed and row.role == "activity":
            emission_object = fixed[row.group_id]
        elif row.sector_type in PSEUDO_SECTOR_TYPES and row.role != "none":
            pseudo.append(f"{row.group_id}: {row.sector} / {row.technology}")
            continue
        elif row.sector.startswith("elec_"):
            consumers = by_input.get(row.sector)
            if consumers is None or len(consumers) != 1:
                without_object.append(f"{row.sector} / {row.subsector} / {row.technology}")
                continue
            consumer = consumers.iloc[0]
            emission_object = (
                consumer["sector_type"],
                consumer["sector"],
                consumer["subsector"],
                consumer["technology"],
            )
        records.append({**row._asdict(), **dict(zip(EMISSION_OBJECT_KEY, emission_object))})
    if pseudo:
        raise NonCO2FilesError(
            "groups on pseudo-technologies need an emission object in "
            f"{EMISSION_OBJECTS_FILENAME}:\n  " + "\n  ".join(sorted(set(pseudo)))
        )
    if without_object:
        raise NonCO2FilesError(
            "power technologies with no single electricity technology taking their output:\n  "
            + "\n  ".join(sorted(set(without_object)))
        )
    return pd.DataFrame.from_records(records)
