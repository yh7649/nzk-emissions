"""Writes the CAPSS tables GCAM-KAIST's gcamdata reads, in the shape its chunk checks.

GCAM-KAIST's data system (gcamdata) computes South Korea's CAPSS non-CO2 entries itself, from
these tables and its own activity. nzk-emissions ships the rule outcomes and the CAPSS masses,
and R does the arithmetic (docs/gcamdata_tables.md). The tables hold the calibration years only
(N28) and come from the capss_only build only (N29). There are four:

- ``KOR_nonco2_capss_rows.csv``: every emission object, species and calibration year the files
  set, with its outcome (write, zero or cap) and GCAM-KAIST's own value as this build read it
  from gcamdata.
- ``KOR_nonco2_capss_group_mass.csv``: each emission factor group's CAPSS mass, which R divides
  among the group's members by their activity.
- ``KOR_nonco2_capss_members.csv``: every technology the rules name, with its group, role, flow
  and emission object.
- ``KOR_nonco2_capss_activity_basis.csv``: the activity this build divided by, per member and
  calibration year, with the recipe that reads it again from gcamdata, for gcamdata's drift
  check (K299).

Each starts with a gcamdata header. Its Source line opens with a token that names the package
version, the shape number and the decisions the table carries (``SOURCE_TOKEN``), and the rows
file's Description ends with a sentence that names the species dropped and added
(``SPECIES_SENTENCE``). gcamdata reads neither. They are provenance for people, and the writer
checks both before it writes. The shape (``SHAPE`` and ``GCAMDATA_TABLES``) is defined here once.
A change to what R reads or accepts (a table's columns, column types, key, the codes R accepts or
units) makes a new shape. Narrowing the writer's lists to what R already accepts does not. The
writer checks every table against it before writing. Tables for a GCAM-KAIST pull request are
written only from a clean checkout at the package version's release tag (``check_release``).
Drafts written without that say so in their Source line.

Reads: the tables one run of ``cli.build_nonco2_files`` computed (``BuildTables``), including
the activity folder's manifest and activity recipes that ``gcamdata_build`` wrote (gcam-kaist9
commit, the gcamdata tables read and their SHA-256, and whether the build loaded CAPSS) and the
CAPSS editions (for their SHA-256, including the 2022 edition 2021 takes its refinery process
rows from, C29).
Writes: ``KOR_nonco2_capss_rows.csv``, ``_group_mass.csv``, ``_members.csv`` and
``_activity_basis.csv``, in ``results/gcam_nonco2/`` unless ``cli`` names another folder. They are
copied together into GCAM-KAIST's ``input/gcamdata/inst/extdata/emissions/`` by hand.
Decisions: N24 (drift-check-against-gcamdata), N25 (one-gcam-kaist-pull-request-per-shape-change),
N26 (export-only-at-a-release-tag), N27 (gcamdata-tables-interface-doc), N28
(gcamdata-tables-calibration-years-only), N29 (gcamdata-tables-capss-only), C29
(refinery-categories-capss-2022-removes), named in the Source line's free text only
"""

from __future__ import annotations

from collections.abc import Mapping
import csv
from dataclasses import dataclass, field
import io
import math
from pathlib import Path
import re
from urllib.parse import unquote, urlparse

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CALIBRATION_YEARS,
    CAPSS_SPLICE_EDITION,
    KG_PER_TG,
)
from nzk_emissions.factors.mapping import GroupedActivity
from nzk_emissions.factors.tables import EFTables, mass_from_ef
from nzk_emissions.gcam_nonco2 import capss_editions as ce
from nzk_emissions.gcam_nonco2.carbon_cap import CAPPED, CARBON, PM25, species_family
from nzk_emissions.gcam_nonco2.gcam_emission_objects import (
    EMISSION_OBJECT_KEY,
    NOT_WRITTEN,
    NonCO2FilesError,
    species_name,
)
from nzk_emissions.gcam_nonco2.gcamdata_build import (
    CAPSS_KEYS,
    RECIPE_COLUMNS,
    filter_text,
    git_output,
)
from nzk_emissions.gcam_nonco2.masses import YearInputEmissions, active_splices
from nzk_emissions.gcam_nonco2.settings import (
    CORE_SPECIES,
    CORE_XML,
    EXTENSION_XML,
    PARTIAL,
    PM25_FRACTION_METHODS,
    Variant,
)
from nzk_emissions.gcam_nonco2.xml_writer import TABLES
from nzk_emissions.run import provenance
from nzk_emissions.spatial.sources import sha256

# What GCAM-KAIST's chunk reads. A change to what R reads or accepts is a new shape, and goes to
# GCAM-KAIST in one pull request with the R change (N25).
SHAPE = 1
# The Source line starts with this. gcamdata does not read it. It is provenance for people, and
# header_lines checks every Source line against it before anything is written.
SOURCE_TOKEN = (
    "^nzk-emissions v([0-9]+[.][0-9]+[.][0-9]+); shape ([0-9]+); "
    "decisions ([A-Z][0-9]+(, [A-Z][0-9]+)*)[.] "
)
# The rows file's Description ends with this sentence. gcamdata does not read it. It tells people
# which species the files leave out and which they add, and header_lines checks it before
# anything is written.
SPECIES_SENTENCE = (
    "Species dropped as no-op: ([A-Za-z0-9_.]+(, [A-Za-z0-9_.]+)*)[.] "
    "New species under N8: ([A-Za-z0-9_.]+(, [A-Za-z0-9_.]+)*)[.]$"
)
# The status of a group calibrated to its CAPSS edition.
CALIBRATED_TOKEN = "capss_edition_calibrated"
# The status of a cap row whose BC and OC already fit within the written PM2.5 (cap table status
# "within"). R writes GCAM-KAIST's own value there, or 0 where it has none. A cap row the build
# scaled down has carbon_cap's CAPPED instead.
WITHIN_PM25 = (
    "within: BC+OC already fit within the written PM2.5, so GCAM-KAIST's own value is written, "
    "or 0 where it has none (N17)"
)
# The group of a technology with role none.
NONE_GROUPS = frozenset({"market_transfer", "none_on_site", "excluded_fgas"})
# The energy technologies among the output-driven ones that K111 reads: electricity's and
# these industries'. With every input-driven technology they are the k111 rows. K111 itself
# leaves out the keys GCAM's L111 table lacks.
K111_OUTPUT_SECTORS = ("electricity", "iron and steel", "construction", "food processing", "paper")
# Where every message of gcamdata's drift check points (N24, drift-check-against-gcamdata).
REFRESH = (
    "To refresh, rerun nzk-emissions' make gcamdata-tables on a gcamdata build made with "
    "gcam.KOREA_NONCO2_CAPSS set to none and copy every table of that one run into GCAM-KAIST "
    "together (nzk-emissions README.md, Refreshing the gcamdata CSVs)."
)
READ_BY = (
    f"Read by GCAM-KAIST's CAPSS allocator chunk, which is written for shape {SHAPE} "
    "(nzk-emissions docs/gcamdata_tables.md)."
)

ROWS = "KOR_nonco2_capss_rows.csv"
GROUP_MASS = "KOR_nonco2_capss_group_mass.csv"
MEMBERS = "KOR_nonco2_capss_members.csv"
ACTIVITY_BASIS = "KOR_nonco2_capss_activity_basis.csv"
# The one level-1 table a recipe may read: population, which GCAM-KAIST's check (K299) lists
# among the tables it reads. Every other recipe reads a level-2 table.
LEVEL_1_SOURCES = frozenset({"L101.Pop_thous_R_Yh"})

ACTIVITY_UNITS = frozenset(
    {
        "EJ",
        "Mt",
        "Mt N",
        "billion pass-km",
        "billion ton-km",
        "Pcal",
        "thous",
        "thous km2",
        "index",
    }
)


@dataclass(frozen=True)
class TableShape:
    """One shipped table as GCAM-KAIST's chunk reads it."""

    columns: tuple[tuple[str, str], ...]  # (name, gcamdata type: c, i, n or l), in file order
    key: tuple[str, ...]
    codes: Mapping[str, frozenset[str]]  # columns R branches on, and their allowed values
    may_be_blank: frozenset[str]
    units: str
    decisions: tuple[str, ...]
    # Columns blank exactly off role activity (members only).
    activity_only: frozenset[str] = field(default_factory=frozenset)

    @property
    def names(self) -> list[str]:
        """The column names, in file order."""
        return [name for name, _ in self.columns]

    @property
    def column_types(self) -> str:
        """The Column types line: one readr letter per column."""
        return "".join(kind for _, kind in self.columns)


GCAMDATA_TABLES: dict[str, TableShape] = {
    ROWS: TableShape(
        columns=(
            ("supplysector", "c"),
            ("subsector", "c"),
            ("stub.technology", "c"),
            ("Non.CO2", "c"),
            ("year", "i"),
            ("header", "c"),
            ("input.name", "c"),
            ("xml", "c"),
            ("outcome", "c"),
            ("groups", "c"),
            ("k111", "l"),
            ("partial", "l"),
            ("basis_gcam_value", "n"),
            ("status", "c"),
        ),
        key=("supplysector", "subsector", "stub.technology", "Non.CO2", "year"),
        codes={
            # The five headers GCAM-KAIST's XML chunk accepts. It stops on any other.
            "header": frozenset(
                {
                    "InputEmissions",
                    "StbTechOutputEmissions",
                    "OutputEmissions",
                    "OutputEmissionsAg",
                    "InputEmissionsUnmgd",
                }
            ),
            "xml": frozenset({CORE_XML, EXTENSION_XML}),
            "outcome": frozenset({"write", "zero", "cap"}),
        },
        may_be_blank=frozenset({"input.name", "groups", "basis_gcam_value"}),
        units="Tg in basis_gcam_value, no values in the other columns",
        decisions=(
            "N3",
            "N4",
            "N5",
            "N7",
            "N8",
            "N9",
            "N10",
            "N12",
            "N15",
            "N17",
            "N23",
            "N24",
            "N28",
            "N29",
            "C10",
            "C12",
            "C13",
        ),
    ),
    GROUP_MASS: TableShape(
        columns=(
            ("group_id", "c"),
            ("pollutant", "c"),
            ("Non.CO2", "c"),
            ("year", "i"),
            ("value", "n"),
            ("pool_id", "c"),
            ("proxy_source_group_id", "c"),
        ),
        key=("group_id", "pollutant", "year"),
        codes={
            "pollutant": frozenset(
                {"CO", "NOx", "SOx", "VOCs", "NH3", "PM10", "PM2.5", "BC", "OC"}
            )
        },
        may_be_blank=frozenset({"value", "pool_id", "proxy_source_group_id"}),
        units="Tg",
        decisions=("C10", "C12", "C13", "C23", "N12", "N13", "N23", "N28", "N29"),
    ),
    MEMBERS: TableShape(
        columns=(
            ("sector_type", "c"),
            ("sector", "c"),
            ("subsector", "c"),
            ("technology", "c"),
            ("process", "c"),
            ("group_id", "c"),
            ("role", "c"),
            ("activity_flow", "c"),
            ("activity_flow_name", "c"),
            ("activity_unit", "c"),
            ("object_supplysector", "c"),
            ("object_subsector", "c"),
            ("object_technology", "c"),
            ("rule_id", "c"),
        ),
        key=("sector", "subsector", "technology", "process"),
        codes={
            "sector_type": frozenset(
                {
                    "supplysector",
                    "AgSupplySector",
                    "pass-through-sector",
                    "resource",
                    "renewresource",
                    "demographics",
                }
            ),
            "role": frozenset({"activity", "booked", "none"}),
            "activity_flow": frozenset({"input", "output"}),
            "activity_unit": ACTIVITY_UNITS,
        },
        may_be_blank=frozenset({"activity_flow", "activity_flow_name", "activity_unit"}),
        units="none (no values, activity units are in activity_unit)",
        decisions=(
            "G1",
            "G5",
            "G9",
            "G11",
            "G12",
            "G13",
            "G14",
            "G15",
            "S4",
            "C21",
            "C23",
            "N9",
            "N12",
            "N14",
            "N28",
            "N29",
        ),
        activity_only=frozenset({"activity_flow", "activity_flow_name", "activity_unit"}),
    ),
    ACTIVITY_BASIS: TableShape(
        columns=(
            ("supplysector", "c"),
            ("subsector", "c"),
            ("technology", "c"),
            ("activity_flow_name", "c"),
            ("year", "i"),
            ("value", "n"),
            ("unit", "c"),
            ("term", "i"),
            ("factor", "i"),
            ("op", "c"),
            ("source_table", "c"),
            ("source_column", "c"),
            ("source_filter", "c"),
        ),
        key=(
            "supplysector",
            "subsector",
            "technology",
            "activity_flow_name",
            "year",
            "term",
            "factor",
        ),
        codes={"unit": ACTIVITY_UNITS, "op": frozenset({"*", "/", "none"})},
        may_be_blank=frozenset({"source_table", "source_column", "source_filter"}),
        units="as in the unit column",
        decisions=("G1", "N24", "N28", "N29"),
    ),
}


@dataclass(frozen=True)
class BuildTables:
    """What the export reads from one run of ``cli.build_nonco2_files``."""

    variant: Variant
    scenario: str
    activity: pd.DataFrame  # the activity folder's rows
    manifest: dict  # the activity folder's manifest
    recipes: pd.DataFrame  # each activity row's recipe (``gcamdata_build.recipes_table``)
    per_year: list[YearInputEmissions]
    ef_tables: EFTables
    splices: pd.DataFrame
    grouped: GroupedActivity
    emission_objects: pd.DataFrame
    # The calibration-year entries the XML files write: written, zeroed (N9, N7) and capped.
    input_emissions: pd.DataFrame
    cap_table: pd.DataFrame
    gcam_values: pd.DataFrame  # GCAM-KAIST's own values (G), BC and OC included
    new_species: frozenset[str]
    left_out: list[str]
    source: dict[str, object]  # the nzk-emissions code (``versions.code_source``)


# ------------------------------------------------------------------------------- the tables


def _gcam_present(build: BuildTables) -> dict[tuple, float]:
    """G at each emission object, species and year, where it is above 0 (Tg)."""
    g = build.gcam_values
    g = g.loc[g["gcam_tg"].fillna(0) > 0]
    key = [*EMISSION_OBJECT_KEY, "species", "year"]
    return dict(zip(map(tuple, g[key].to_numpy()), g["gcam_tg"].astype(float)))


def _cap_candidates(calibration: pd.DataFrame, cap_table: pd.DataFrame) -> pd.DataFrame:
    """One cap row per BC or OC of a fully written PM2.5's family that the files do not write.

    N17 (bc-and-oc-within-pm25). R scales GCAM-KAIST's value there to fit the PM2.5. A species
    GCAM-KAIST's core file does not carry (OC_AGR) gets no row. The row takes the driver of the
    PM2.5 beside it. Its status follows the cap table's: WITHIN_PM25 where this build's BC and
    OC already fit, CAPPED where the build scaled them down, and an exempt family's own status,
    after CAPPED where its kept BC and OC were scaled.
    """
    key = [*EMISSION_OBJECT_KEY, "species", "year"]
    written = set(map(tuple, calibration[key].to_numpy()))
    pm = calibration.loc[[species_family(s)[0] == PM25 for s in calibration["species"]]]
    driver = {
        (*k[:4], k[5], species_family(k[4])[1]): (table, name)
        for k, table, name in zip(map(tuple, pm[key].to_numpy()), pm["table"], pm["input_name"])
    }
    rows = []
    for row in cap_table.itertuples(index=False):
        emission_object = tuple(getattr(row, k) for k in EMISSION_OBJECT_KEY)
        family = species_family(row.pm25_species)[1]
        table, input_name = driver[(*emission_object, row.year, family)]
        if row.status == "within":
            status = WITHIN_PM25
        elif row.status == "capped":
            status = CAPPED
        else:
            status = f"{CAPPED}; {row.status}" if row.scale < 1 else row.status
        for base in CARBON:
            species = base + family
            if species not in CORE_SPECIES or (*emission_object, species, row.year) in written:
                continue
            rows.append(
                {
                    **dict(zip(EMISSION_OBJECT_KEY, emission_object)),
                    "species": species,
                    "year": int(row.year),
                    "table": table,
                    "input_name": input_name,
                    "outcome": "cap",
                    "groups": "",
                    "statuses": status,
                    "extension": False,
                }
            )
    return pd.DataFrame(
        rows, columns=[*key, "table", "input_name", "outcome", "groups", "statuses", "extension"]
    )


def rows_table(build: BuildTables) -> pd.DataFrame:
    """``KOR_nonco2_capss_rows.csv``: every entry the files set, with its outcome."""
    key = [*EMISSION_OBJECT_KEY, "species", "year"]
    entries = build.input_emissions
    status = entries["statuses"].astype(str)
    capped = entries.loc[status.str.startswith("capped")]
    calibration = entries.loc[~status.str.startswith("capped")].copy()
    calibration["outcome"] = np.where(
        calibration["statuses"].astype(str).str.startswith("zeroed"), "zero", "write"
    )
    candidates = _cap_candidates(calibration, build.cap_table)
    # Every entry the build scaled down must sit on a cap row labeled CAPPED.
    scaled = candidates.loc[candidates["statuses"].astype(str).str.startswith(CAPPED)]
    missed = set(map(tuple, capped[key].to_numpy())) - set(map(tuple, scaled[key].to_numpy()))
    if missed:
        raise NonCO2FilesError(
            f"capped entries with no cap row scaled below 1: {sorted(missed)[:5]}"
        )
    columns = [*key, "table", "input_name", "outcome", "groups", "statuses", "extension"]
    rows = pd.concat([calibration[columns], candidates[columns]], ignore_index=True)
    rows["groups"] = rows["groups"].fillna("").astype(str)
    output_driven = rows["table"].map(lambda t: TABLES[t][4] == "output")
    k111 = ~rows["extension"].astype(bool)
    k111 &= rows["table"].map(
        lambda t: TABLES[t][0] == "supplysector" and TABLES[t][3] == "input-emissions"
    )
    k111 &= (rows["table"] == "InputEmissions") | rows["object_sector"].isin(K111_OUTPUT_SECTORS)
    present = _gcam_present(build)
    basis = [present.get(k, np.nan) for k in map(tuple, rows[key].to_numpy())]
    table = pd.DataFrame(
        {
            "supplysector": rows["object_sector"],
            "subsector": rows["object_subsector"],
            "stub.technology": rows["object_technology"],
            "Non.CO2": rows["species"],
            "year": rows["year"].astype(int),
            "header": rows["table"],
            "input.name": rows["input_name"].fillna("").where(~output_driven, ""),
            "xml": np.where(rows["extension"].astype(bool), EXTENSION_XML, CORE_XML),
            "outcome": rows["outcome"],
            "groups": rows["groups"],
            "k111": k111.astype(bool),
            "partial": rows["statuses"].astype(str).str.startswith(PARTIAL),
            "basis_gcam_value": basis,
            "status": rows["statuses"].astype(str),
        }
    )
    return table.sort_values(list(GCAMDATA_TABLES[ROWS].key), kind="stable").reset_index(drop=True)


def group_mass_table(build: BuildTables) -> pd.DataFrame:
    """``KOR_nonco2_capss_group_mass.csv``: each group's CAPSS mass where its factor has a value.

    A calibrated group carries its own CAPSS mass, and groups a ``pool`` splice joins in an old
    edition share a pool_id (N13), so R sums their masses over their summed activity as the build
    does. A group a ``not_estimated`` splice names (C23) has no row that year. A
    proxy group carries no mass, only its source (C10). BC and OC that N23
    (biomass-bc-oc-shares-of-pm25) sets are those shares of the group's PM2.5, as masses.
    """
    process = dict(zip(build.ef_tables.groups["group_id"], build.ef_tables.groups["process"]))
    splices = build.splices
    rows = []
    for year_tables in build.per_year:
        year = year_tables.year
        active = active_splices(splices, year, "pool")
        pool = {
            g: s.splice_id
            for s in active.itertuples(index=False)
            for g in (s.group_id, s.into_group_id)
        }
        for row in year_tables.group_status.itertuples(index=False):
            if row.pollutant in NOT_WRITTEN:
                continue
            proxy = ""
            if row.status == CALIBRATED_TOKEN:
                value = float(row.capss_kg) / KG_PER_TG
            elif row.status == "proxy_group":
                value, proxy = np.nan, row.proxy_source_group_id
            elif row.status in PM25_FRACTION_METHODS:
                if row.merged_with:
                    raise NonCO2FilesError(f"{row.group_id} {year}: N23 shares on a spliced group")
                value = mass_from_ef(row.factor, row.gcam_activity, row.activity_unit) / KG_PER_TG
            else:
                continue
            rows.append(
                {
                    "group_id": row.group_id,
                    "pollutant": row.pollutant,
                    "Non.CO2": species_name(row.pollutant, process[row.group_id]),
                    "year": int(year),
                    "value": value,
                    "pool_id": pool.get(row.group_id, "") if not proxy else "",
                    "proxy_source_group_id": proxy,
                }
            )
    table = pd.DataFrame(rows, columns=GCAMDATA_TABLES[GROUP_MASS].names)
    return table.sort_values(["group_id", "pollutant", "year"]).reset_index(drop=True)


def _flow_names(activity: pd.DataFrame) -> dict[tuple, set[str]]:
    """Each technology's and flow's names in the activity, keeping only those that are ever
    above 0 where any is."""
    key = ["sector", "subsector", "technology", "flow"]
    out: dict[tuple, set[str]] = {}
    for k, part in activity.groupby(key):
        nonzero = set(part.loc[part["value"].astype(float) != 0, "flow_name"])
        out[tuple(k)] = nonzero or set(part["flow_name"])
    return out


def _flow_name(row: object, names: dict[tuple, set[str]]) -> tuple[str, str | None]:
    """A member's one activity flow name, or a problem. A member no calibration year gives any
    row of its flow (hydrogen today) takes the one name its rule lists."""
    listed = set(str(row.activity_flow_names).split("|"))
    key = (row.sector, row.subsector, row.technology, row.activity_flow)
    found = names.get(key, set()) & listed
    if not found and key not in names and len(listed) == 1 and "*" not in next(iter(listed)):
        found = set(listed)
    if len(found) != 1:
        return "", f"{row.sector} / {row.subsector} / {row.technology}: {sorted(found)}"
    return found.pop(), None


def members_table(build: BuildTables) -> pd.DataFrame:
    """``KOR_nonco2_capss_members.csv``: every technology the rules name, every role included."""
    eo = build.emission_objects
    names = _flow_names(build.activity.loc[build.activity["year"].isin(CALIBRATION_YEARS)])
    units = dict(zip(build.ef_tables.groups["group_id"], build.ef_tables.groups["activity_unit"]))
    flow_names, problems = [], []
    for row in eo.itertuples(index=False):
        if row.role != "activity":
            flow_names.append("")
            continue
        name, problem = _flow_name(row, names)
        flow_names.append(name)
        if problem:
            problems.append(problem)
    if problems:
        raise NonCO2FilesError(
            f"members whose activity is not one flow, which shape {SHAPE} needs:\n"
            + "\n".join(problems)
        )
    activity = eo["role"] == "activity"
    table = pd.DataFrame(
        {
            "sector_type": eo["sector_type"],
            "sector": eo["sector"],
            "subsector": eo["subsector"],
            "technology": eo["technology"],
            "process": eo["process"],
            "group_id": eo["group_id"],
            "role": eo["role"],
            "activity_flow": eo["activity_flow"].where(activity, ""),
            "activity_flow_name": flow_names,
            "activity_unit": eo["group_id"].map(units).where(activity, ""),
            "object_supplysector": eo["object_sector"],
            "object_subsector": eo["object_subsector"],
            "object_technology": eo["object_technology"],
            "rule_id": eo["rule_id"],
        }
    )
    return table.sort_values(["sector", "subsector", "technology", "process"]).reset_index(
        drop=True
    )


_PAIR = re.compile(r"(?:[^;\\]|\\.)+")
_COLUMN = re.compile(r"(?:[^=\\]|\\.)*")


def _unescape(text: str) -> str:
    return re.sub(r"\\(.)", r"\1", text)


def parse_filter(text: str) -> list[tuple[str, str]] | None:
    """A source_filter's ``column=value`` pairs, read as gcamdata's R reads them (escapes left to
    right), or None where it is not a list of such pairs."""
    pairs = _PAIR.findall(text)
    if not pairs or ";".join(pairs) != text:
        return None
    out = []
    for pair in pairs:
        column = _COLUMN.match(pair).group(0)
        if not column or pair[len(column) : len(column) + 1] != "=":
            return None
        out.append((_unescape(column), _unescape(pair[len(column) + 1 :])))
    return out


def _in_year(part: pd.DataFrame, year: int) -> list[dict[str, object]]:
    """The term 0 row of an activity with no row in ``year``: where the same flow's first lookup in
    another year would hold it, or no table where it has none."""
    for row in part.itertuples(index=False):
        where = parse_filter(row.source_filter) if row.source_table else None
        if where and any(column == "year" for column, _ in where):
            where = [(c, str(year) if c == "year" else v) for c, v in where]
            return [
                {
                    "term": 0,
                    "factor": 1,
                    "op": "none",
                    "source_table": row.source_table,
                    "source_column": row.source_column,
                    "source_filter": filter_text(tuple(where)),
                }
            ]
    return [
        {
            "term": 0,
            "factor": 1,
            "op": "none",
            "source_table": "",
            "source_column": "",
            "source_filter": "",
        }
    ]


def activity_basis_table(build: BuildTables, members: pd.DataFrame) -> pd.DataFrame:
    """``KOR_nonco2_capss_activity_basis.csv``: the activity a(m,y) each group's mass was divided
    by, per activity member, flow and calibration year, with the recipe that reads it again from
    gcamdata. An activity with no row in a year is 0 by structure (term 0)."""
    active = members.loc[members["role"] == "activity"]
    m = build.grouped.members
    m = m.loc[(m["scenario"] == build.scenario) & m["year"].isin(CALIBRATION_YEARS)]
    value = m.set_index(["group_id", "process", "sector", "subsector", "technology", "year"])[
        "value"
    ]
    flow_key = ["sector", "subsector", "technology", "flow", "flow_name"]
    recipes = build.recipes
    by_year = {
        (*k[:-1], int(k[-1])): part.sort_values(["term", "factor"])
        for k, part in recipes.groupby([*flow_key, "year"], sort=False)
    }
    by_flow = {
        k: part.loc[part["year"].astype(int).isin(CALIBRATION_YEARS)].sort_values(
            ["year", "term", "factor"]
        )
        for k, part in recipes.groupby(flow_key, sort=False)
    }
    activity = build.activity.loc[build.activity["scenario"] == build.scenario]
    flow_value = dict(
        zip(
            zip(*(activity[c] for c in flow_key), activity["year"].astype(int)),
            activity["value"].astype(float),
        )
    )
    rows, seen, problems = [], {}, []
    for member in active.itertuples(index=False):
        flow = (
            member.sector,
            member.subsector,
            member.technology,
            member.activity_flow,
            member.activity_flow_name,
        )
        for year in CALIBRATION_YEARS:
            key = (*flow[:3], member.activity_flow_name, year)
            v = float(
                value.get(
                    (
                        member.group_id,
                        member.process,
                        member.sector,
                        member.subsector,
                        member.technology,
                        year,
                    ),
                    0.0,
                )
            )
            if key in seen:
                if seen[key] != v:
                    problems.append(f"{key}: divided by {seen[key]} and {v}")
                continue
            seen[key] = v
            part = by_year.get((*flow, year))
            if part is not None:
                parts = part[RECIPE_COLUMNS[6:]].to_dict("records")
                read = flow_value.get((*flow, year))
                if read is None or not math.isclose(read, v, rel_tol=1e-12, abs_tol=0.0):
                    problems.append(f"{key}: divided by {v}, the flow is {read}")
            elif (*flow, year) in flow_value:
                problems.append(f"{key}: the activity has no recipe")
                continue
            else:
                parts = _in_year(by_flow.get(flow, recipes.iloc[0:0]), year)
            if parts[0]["op"] == "none" and v != 0:
                problems.append(f"{key}: {v} on an activity that is 0 by structure")
            rows += [
                {**dict(zip(GCAMDATA_TABLES[ACTIVITY_BASIS].names[:5], key)), "value": v,
                 "unit": member.activity_unit, **p}
                for p in parts
            ]  # fmt: skip
    if problems:
        raise NonCO2FilesError("the activity basis does not hold:\n" + "\n".join(problems[:20]))
    table = pd.DataFrame(rows, columns=GCAMDATA_TABLES[ACTIVITY_BASIS].names)
    return table.sort_values(list(GCAMDATA_TABLES[ACTIVITY_BASIS].key)).reset_index(drop=True)


# ------------------------------------------------------------------------------- the checks


def check_table(name: str, table: pd.DataFrame) -> list[str]:
    """What in one table breaks its shape (empty when it fits)."""
    shape = GCAMDATA_TABLES[name]
    problems = []
    if list(table.columns) != shape.names:
        return [f"{name}: columns are {list(table.columns)}, shape {SHAPE} has {shape.names}"]
    for column, kind in shape.columns:
        values = table[column]
        blank = values.isna() | values.astype(str).eq("")
        if blank.any() and column not in shape.may_be_blank:
            problems.append(f"{name}: {int(blank.sum())} blank cells in {column}")
        filled = values[~blank]
        if kind == "i" and not filled.map(lambda v: float(v) == int(float(v))).all():
            problems.append(f"{name}: {column} holds values that are not whole numbers")
        if kind == "n" and not filled.map(lambda v: math.isfinite(float(v))).all():
            problems.append(f"{name}: {column} holds values that are not finite")
        if kind == "l" and not filled.map(lambda v: isinstance(v, (bool, np.bool_))).all():
            problems.append(f"{name}: {column} holds values that are not TRUE or FALSE")
        if kind == "c":
            text = filled.astype(str)
            if text.str.contains("#", regex=False).any():
                problems.append(
                    f"{name}: {column} contains '#', which gcamdata reads as a comment"
                )
            if text.str.contains("\n", regex=False).any() or text.eq("NA").any():
                problems.append(f"{name}: {column} holds a line break or the text NA")
        if column in shape.codes:
            extra = set(filled.astype(str)) - shape.codes[column]
            if extra:
                problems.append(
                    f"{name}: {column} holds values shape {SHAPE} does not allow: {sorted(extra)}"
                )
    key = list(shape.key)
    if table.duplicated(key).any():
        problems.append(f"{name}: {int(table.duplicated(key).sum())} rows repeat a key ({key})")
    if name == ROWS:
        output_driven = table["header"].map(lambda t: TABLES.get(t, ("",) * 5)[4] == "output")
        if (table["input.name"].astype(str).eq("") != output_driven).any():
            problems.append(f"{name}: input.name must be blank exactly on output-driven headers")
    if name == GROUP_MASS:
        # What K111 stops on in this file beyond the key: a species twice for one group in a
        # year, a value on a proxy row or none on another, a negative value, a pooled proxy.
        species_key = ["group_id", "Non.CO2", "year"]
        repeats = int(table.duplicated(species_key).sum())
        if repeats:
            problems.append(f"{name}: {repeats} rows repeat {species_key}")
        proxy = table["proxy_source_group_id"].fillna("").astype(str).ne("")
        value = pd.to_numeric(table["value"], errors="coerce")  # a blank cell is NaN
        if (value.isna() != proxy).any():
            problems.append(f"{name}: value must be blank exactly on proxy rows")
        if (value < 0).any():
            problems.append(f"{name}: value holds negative numbers")
        if (proxy & table["pool_id"].fillna("").astype(str).ne("")).any():
            problems.append(f"{name}: a proxy row has a pool_id")
    if shape.activity_only:
        activity = table["role"] == "activity"
        for column in shape.activity_only:
            blank = table[column].astype(str).eq("")
            if (blank & activity).any() or (~blank & ~activity).any():
                problems.append(f"{name}: {column} must be set exactly on role activity")
        bad = set(table.loc[table["role"] == "none", "group_id"]) - NONE_GROUPS
        if bad:
            problems.append(f"{name}: role none in groups {sorted(bad)}")
    if name == ACTIVITY_BASIS:
        problems += [f"{name}: {p}" for p in check_recipes(table)]
    return problems


def _source_level(table: str) -> bool:
    """Whether a recipe may read ``table``: a level-2 table, or one of ``LEVEL_1_SOURCES``."""
    return bool(re.fullmatch(r"L2[0-9]+[.].+", table)) or table in LEVEL_1_SOURCES


def check_recipes(table: pd.DataFrame) -> list[str]:
    """What in the activity basis breaks the recipe rules GCAM-KAIST's check (K299) reads it by.

    Each key's activity is a sum of terms, each the product of its factors 1, 2 and so on. Factor
    1 multiplies, the others multiply or divide. A key that is 0 by structure is one row with
    term 0, op none and value 0, naming the rows that would hold it, or no table at all. Filters
    are column=value pairs that parse as R reads them, name a column once and not the column
    read. Tables are level 2 (``_source_level``).
    """
    problems = []
    activity_key = list(GCAMDATA_TABLES[ACTIVITY_BASIS].key[:5])
    term = table["term"].astype(int)
    factor = table["factor"].astype(int)
    op = table["op"].astype(str)
    source = table["source_table"].fillna("").astype(str)
    column = table["source_column"].fillna("").astype(str)
    text = table["source_filter"].fillna("").astype(str)
    value = table["value"].astype(float)
    broken = (
        (term < 0)
        | (factor < 1)
        | ((term == 0) != (op == "none"))
        | ((term > 0) & (factor == 1) & (op != "*"))
        | ((term == 0) & ((factor != 1) | (value != 0)))
        | ((source == "") & ((term > 0) | (column != "") | (text != "")))
        | ((source != "") & ((column == "") | (text == "")))
    )
    if broken.any():
        problems.append(f"{int(broken.sum())} rows break the recipe rules")
    level = sorted({t for t in source if t and not _source_level(t)})
    if level:
        problems.append(f"recipes read tables that are not level 2: {level}")
    bad_filters = []
    for read, written in zip(column, text):
        if not written:
            continue
        pairs = parse_filter(written)
        names = [c for c, _ in pairs] if pairs else []
        if (
            pairs is None
            or filter_text(tuple(pairs)) != written
            or len(set(names)) != len(names)
            or read in names
        ):
            bad_filters.append(written)
    if bad_filters:
        problems.append(f"source_filter not as R reads it: {bad_filters[:3]}")
    numbered = table.assign(term=term, factor=factor).loc[term > 0]
    gaps = numbered.groupby([*activity_key, "term"])["factor"].agg(
        lambda f: sorted(f) != list(range(1, len(f) + 1))
    )
    if gaps.any():
        problems.append(f"{int(gaps.sum())} terms whose factors are not numbered 1, 2 and so on")
    per_key = table.assign(zero_term=term == 0).groupby(activity_key)
    mixed = per_key.agg(
        values=("value", "nunique"), units=("unit", "nunique"), zero=("zero_term", "mean")
    )
    mixed = mixed.loc[
        (mixed["values"] > 1)
        | (mixed["units"] > 1)
        | mixed["zero"].between(0, 1, inclusive="neither")
    ]
    if not mixed.empty:
        problems.append(
            f"{len(mixed)} activities with two values or units, or term 0 beside other terms"
        )
    return problems


def check_across(tables: dict[str, pd.DataFrame]) -> list[str]:
    """What R's cross-file checks (X2 to X6) would stop on, among the shared tables."""
    if not set(GCAMDATA_TABLES) <= set(tables):
        return []
    rows, mass, members = tables[ROWS], tables[GROUP_MASS], tables[MEMBERS]
    activity = members.loc[members["role"] == "activity"]
    groups = set(activity["group_id"])
    problems = []
    used = {g for text in rows["groups"] if text for g in text.split("|")}
    if used - groups:
        problems.append(f"X2: rows name groups with no activity member: {sorted(used - groups)}")
    if set(mass["group_id"]) - groups:
        problems.append(
            f"X3: mass groups with no activity member: {sorted(set(mass['group_id']) - groups)}"
        )
    valued_rows = mass.loc[mass["value"].notna()]
    valued = set(zip(valued_rows["group_id"], valued_rows["pollutant"], valued_rows["year"]))
    proxies = mass.loc[mass["proxy_source_group_id"] != ""]
    chained = [
        (r.group_id, r.pollutant, r.year)
        for r in proxies.itertuples(index=False)
        if (r.proxy_source_group_id, r.pollutant, r.year) not in valued
    ]
    if chained:
        problems.append(f"X4: proxy rows whose source has no valued mass row: {chained[:5]}")
    unit = dict(zip(activity["group_id"], activity["activity_unit"]))
    member = ["sector", "subsector", "technology", "activity_flow_name"]
    for (pool, year, pollutant), part in mass.loc[mass["pool_id"] != ""].groupby(
        ["pool_id", "year", "pollutant"]
    ):
        if len(part) < 2 or len({unit.get(g) for g in part["group_id"]}) != 1:
            problems.append(
                f"X5: pool {pool} {year} {pollutant} is not two or more groups in one unit"
            )
        # A pool divides by its groups' summed activity, so a member two of them count weighs
        # twice. K111 stops on it too.
        pooled = activity.loc[activity["group_id"].isin(part["group_id"])]
        shared = pooled.loc[pooled.groupby(member)["group_id"].transform("nunique") > 1]
        if not shared.empty:
            first = shared.iloc[0]
            problems.append(
                f"X5: pool {pool} {year} {pollutant} counts one activity member in two groups, "
                f"for example {' / '.join(str(first[c]) for c in member)}"
            )
    on_object = set(
        zip(
            activity["group_id"],
            activity["object_supplysector"],
            activity["object_subsector"],
            activity["object_technology"],
        )
    )
    missing = {
        (g, *k)
        for k, text in zip(
            zip(rows["supplysector"], rows["subsector"], rows["stub.technology"]), rows["groups"]
        )
        if text
        for g in text.split("|")
        if (g, *k) not in on_object
    }
    if missing:
        problems.append(
            f"X6: groups with no activity member on the row's object: {sorted(missing)[:5]}"
        )
    return problems


def check_release(record: dict[str, object] | None = None) -> None:
    """Refuse unless the code is a clean checkout at tag ``v<version>`` (N26,
    export-only-at-a-release-tag), so the tables' token names a real release."""
    record = provenance.producer() if record is None else record
    version, commit = record.get("version"), record.get("commit")
    url = str(record.get("source") or "")
    tagged = None
    if url.startswith("file:"):
        checkout = Path(unquote(urlparse(url).path))
        tagged = git_output(
            checkout, "rev-parse", "--verify", "--quiet", f"refs/tags/v{version}^{{commit}}"
        )
    if record.get("uncommitted_changes") is not False or not commit or tagged != commit:
        raise NonCO2FilesError(
            f"the gcamdata tables are written only from a clean checkout at tag v{version} (N26): "
            f"this code is commit {commit or 'unknown'}"
            + (", with uncommitted changes" if record.get("uncommitted_changes") else "")
            + (f", and v{version} is {tagged}" if tagged else f", and no tag v{version} is found")
            + ". Check out the release tag, or commit and tag a new release, then rerun "
            "(docs/how-to/refresh_gcamdata_tables.md)"
        )


# ------------------------------------------------------------------------------- the headers


def _species_sentence(build: BuildTables) -> str:
    """The rows file's last sentence. A species the files leave out is not new in them."""
    both = set(build.left_out) & set(build.new_species)
    if both:
        raise NonCO2FilesError(f"species both dropped as no-op and new under N8: {sorted(both)}")
    left_out = ", ".join(sorted(build.left_out)) or "none"
    new = ", ".join(sorted(build.new_species)) or "none"
    return f"Species dropped as no-op: {left_out}. New species under N8: {new}."


def _activity_tables(build: BuildTables) -> str:
    tables = (build.manifest.get("gcamdata") or {}).get("activity_tables") or []
    return ", ".join(tables) or "none recorded"


def descriptions(build: BuildTables) -> dict[str, str]:
    """Each table's Description line."""
    calibration_only = (
        "The tables hold the calibration years only, and the capss_only build only (N28, N29)."
    )
    return {
        ROWS: (
            "One row per emission object, Non.CO2 and calibration year that the CAPSS files set. "
            "An entry not listed keeps GCAM-KAIST's own value (N4). outcome says what R does: "
            "write (sum the listed groups' CAPSS emissions over their members on this object), "
            "zero (a deliberate 0, N7 or N9) or cap (scale GCAM-KAIST's BC or OC to fit the "
            "written PM2.5, N17). groups lists the contributing emission factor groups joined by "
            "|. It is blank on zero and cap rows. header, input.name and xml say where the value "
            "goes (N10, N15). k111 marks the rows K111 puts in place of L111. partial marks the N8 "
            "rows written from the resolved part. basis_gcam_value is GCAM-KAIST's own value at "
            "the row's key and year as nzk-emissions read it from gcamdata, in Tg, blank where it "
            "is absent or not above 0. gcamdata stops when a k111 row with a basis_gcam_value "
            "has a key L111 no longer has, and warns when GCAM-KAIST's own value on a k111 or "
            "cap row differs from basis_gcam_value (a blank counts as 0) by more than 1e-6 "
            "relative (N24). On the other rows basis_gcam_value is a record for people, and "
            "gcamdata does not check it. A technology with no calibration-year activity has no "
            "row, so the factors nzk-emissions gives technologies that start later (G13, C10) do "
            f"not reach GCAM-KAIST through these tables. {calibration_only} status is copied to the output and "
            "never read. "
            f"{REFRESH} {READ_BY} {_species_sentence(build)}"
        ),
        GROUP_MASS: (
            "One row per emission factor group, CAPSS pollutant and calibration year whose CAPSS "
            "emissions R divides among the group's members in proportion to their activity. "
            "value is the group's CAPSS emissions. It is blank on proxy rows, which take the "
            "factor of proxy_source_group_id in the same pollutant and year (C10). Groups with "
            "the same pool_id in a year share one factor, their summed emissions over their "
            "summed activity (N13). BC and OC of the biomass groups N23 names are its shares "
            "of the group's CAPSS PM2.5 (CAPSS has no OC). Non.CO2 is the GCAM species the "
            "emissions go to. Left out, because none adds to a sum: gaps, pairs a process cannot "
            f"emit (C12, C13), groups CAPSS has no estimate for, and TSP (N12). {calibration_only} "
            + READ_BY
        ),
        MEMBERS: (
            "One row per GCAM-KAIST technology and process that nzk-emissions' rules name, every "
            "role included: its emission factor group, its role, the flow whose activity counts "
            "and the emission object its emissions go to (G1, S4). role is activity (its "
            "activity divides the group's emissions), booked (counted in another group, N9, G14) "
            "or none (no direct emissions here: market_transfer, none_on_site or excluded_fgas, "
            "G15). activity_flow and activity_flow_name name the input or output whose "
            "calibration-year activity R reads, in activity_unit, and "
            "KOR_nonco2_capss_activity_basis.csv gives the values nzk-emissions divided by. "
            "rule_id is the nzk-emissions membership rule. gcamdata stops when a Korean technology "
            "has calibration-year activity and no row here, in the tables nzk-emissions read the "
            f"activity from: {_activity_tables(build)}. L242 and L252 are left out, because no "
            f"configuration loads them. {calibration_only} {REFRESH} {READ_BY}"
        ),
        ACTIVITY_BASIS: (
            "The activity nzk-emissions divided each group's CAPSS emissions by, as it read it "
            "from gcamdata, per activity member's technology, flow (activity_flow_name) and "
            "calibration year, with the recipe that reads it again. value repeats on every row of "
            "a key. The recipe is a sum of terms, each the product of its factors 1, 2 and so on. "
            "A factor is the sum of source_column over the rows of source_table that match "
            "source_filter, column=value pairs joined by semicolons (a backslash before a "
            "backslash, semicolon or equals sign in a name). op is * or /, and factor 1 is *. A "
            "key with term 0 and op none is 0 by structure: its filter names the rows that would "
            "hold it, and an empty source_table means no table could. Every table is one the "
            "model reads at level 2, or population's L101.Pop_thous_R_Yh. supplysector holds the "
            "AgSupplySector name on agricultural rows. gcamdata stops when the structure changed "
            "and warns when the activity it computes differs from value by more than 1e-6 "
            f"relative (N24). {calibration_only} {REFRESH} {READ_BY}"
        ),
    }


def without_capss_layer(gcamdata: dict) -> bool:
    """Whether the gcamdata build is of a gcam-kaist9 commit that has no CAPSS non-CO2 layer at all.
    Its activity and values are GCAM-KAIST's own, as in a build made with
    gcam.KOREA_NONCO2_CAPSS = "none". The build itself must show it (no K111 table, so no CAPSS
    chunk ran), and the clean checkout's commit must agree (its gcamdata never names
    gcam.KOREA_NONCO2_CAPSS). Either alone could be fooled by a checkout switched after the build."""
    return (
        gcamdata.get("capss_key_rows") is None
        and gcamdata.get("k111_tables") == 0
        and gcamdata.get("capss_layer") is False
        and gcamdata.get("uncommitted_changes") is False
    )


def source_line(name: str, build: BuildTables, *, release: bool) -> str:
    """The Source line: the token, then what wrote the table and from what."""
    shape = GCAMDATA_TABLES[name]
    code = build.source
    version = code.get("version")
    clean = {None: "unknown", True: "with uncommitted changes", False: "clean"}[
        code.get("uncommitted_changes")
    ]
    token = f"nzk-emissions v{version}; shape {SHAPE}; decisions {', '.join(shape.decisions)}. "
    if release:
        written = (
            f"Written by nzk-emissions {version} (commit {code.get('commit')}, {clean}) with "
            "`make gcamdata-tables`."
        )
    else:
        written = (
            f"DRAFT, not for a GCAM-KAIST pull request: written by nzk-emissions {version} "
            f"(commit {code.get('commit') or 'unknown'}, {clean}) from the build function, not "
            f"at a release tag (N26)."
        )
    years = ", ".join(str(t.year) for t in build.per_year)
    editions = ", ".join(
        f"{t.edition.path.name} (SHA-256 {sha256(t.edition.path)})" for t in build.per_year
    )
    capss = (
        f" CAPSS from NAIR (National Air Emission Inventory and Research Center), editions "
        f"{years}: {editions}."
    )
    # C29 (refinery-categories-capss-2022-removes): said in the free text, not in the token.
    base = next((t for t in build.per_year if t.year == BASE_YEAR), None)
    if base is not None:
        later = ce.edition_path(CAPSS_SPLICE_EDITION, base.edition.path.parent)
        capss += (
            f" {BASE_YEAR} takes its refinery process rows from {later.name} "
            f"(SHA-256 {sha256(later)}) (C29)."
        )
    gcamdata = build.manifest.get("gcamdata") or {}
    dirty = {None: ", cleanliness unknown", True: " with uncommitted changes", False: ""}[
        gcamdata.get("uncommitted_changes")
    ]
    files = ", ".join(
        f"{f} (SHA-256 {h})" for f, h in (gcamdata.get("files_sha256") or {}).items()
    )
    if without_capss_layer(gcamdata):
        made = (
            "a commit with no CAPSS non-CO2 layer (its gcamdata has no gcam.KOREA_NONCO2_CAPSS "
            f"setting and the build no {CAPSS_KEYS})"
        )
    else:
        made = (
            "made with gcam.KOREA_NONCO2_CAPSS none, set in memory for this build "
            f"({CAPSS_KEYS} has no data rows)"
        )
    calibration = (
        f" Calibration-year activity and GCAM-KAIST's own values from the gcamdata build of "
        f"gcam-kaist9 {gcamdata.get('commit') or 'at an unknown commit'}{dirty}, {made}, "
        f"reading: {files}."
    )
    return token + written + capss + calibration


def header_lines(name: str, build: BuildTables, *, release: bool) -> list[str]:
    """gcamdata's header: File, Title, Units, Description, Source, Column types and the rule,
    one physical line each, since gcamdata reads File, Title and Units from their own line."""
    titles = {
        ROWS: "South Korea CAPSS non-CO2 rule outcomes: the emission objects, species and "
        "calibration years the CAPSS files set",
        GROUP_MASS: "South Korea CAPSS non-CO2 emissions by emission factor group, pollutant and "
        "calibration year",
        MEMBERS: "GCAM-KAIST technologies of South Korea in each CAPSS emission factor group",
        ACTIVITY_BASIS: "Calibration-year activity of South Korea's CAPSS group members as "
        "nzk-emissions read it from gcamdata, with the recipe that reads it again",
    }
    shape = GCAMDATA_TABLES[name]
    fields = [
        ("File", name),
        ("Title", titles[name]),
        ("Units", shape.units),
        ("Description", descriptions(build)[name]),
        ("Source", source_line(name, build, release=release)),
    ]
    lines = [f"# {label}: {text}" for label, text in fields]
    if any("\n" in line or "#" in line[1:] for line in lines):
        raise NonCO2FilesError(f"{name}: a header line holds a line break or '#'")
    # gcamdata reads neither the token nor the species sentence, so only this check keeps them
    # in the form docs/gcamdata_tables.md gives.
    text = dict(fields)
    if not re.match(SOURCE_TOKEN, text["Source"]):
        raise NonCO2FilesError(f"{name}: the Source line does not start with SOURCE_TOKEN")
    if name == ROWS and not re.search(SPECIES_SENTENCE, text["Description"]):
        raise NonCO2FilesError(f"{name}: the Description does not end with SPECIES_SENTENCE")
    return [*lines, f"# Column types: {shape.column_types}", "# ----------"]


def csv_text(name: str, header: list[str], table: pd.DataFrame) -> str:
    """The header, then the table: numbers at full precision (%.17g), logicals as TRUE and
    FALSE."""
    kinds = dict(GCAMDATA_TABLES[name].columns)
    out = io.StringIO()
    out.write("\n".join(header) + "\n")
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(list(table.columns))
    for row in table.itertuples(index=False):
        cells = []
        for column, value in zip(table.columns, row):
            if value is None or (isinstance(value, float) and math.isnan(value)) or value == "":
                cells.append("")
            elif kinds[column] == "l":
                cells.append("TRUE" if value else "FALSE")
            elif kinds[column] == "i":
                cells.append(str(int(value)))
            elif kinds[column] == "n":
                cells.append(f"{float(value):.17g}")
            else:
                cells.append(str(value))
        writer.writerow(cells)
    return out.getvalue()


def gcamdata_tables(build: BuildTables) -> dict[str, pd.DataFrame]:
    """The four tables of one capss_only build."""
    members = members_table(build)
    mass = group_mass_table(build)
    # A proxy group with no member active in the calibration years (hydrogen, hybrids) divides
    # nothing there, and no future row uses its factor (N28).
    active = set(members.loc[members["role"] == "activity", "group_id"])
    mass = mass.loc[mass["group_id"].isin(active) | mass["proxy_source_group_id"].eq("")]
    return {
        ROWS: rows_table(build),
        GROUP_MASS: mass.reset_index(drop=True),
        MEMBERS: members,
        ACTIVITY_BASIS: activity_basis_table(build, members),
    }


def check_build(build: BuildTables) -> None:
    """Refuse a build the tables cannot come from: one whose calibration years did not come from
    gcamdata, one with years from a solved run (N28), the kepco build (N29), or one whose gcamdata
    build loaded CAPSS (its K111 list of CAPSS keys has rows, or is missing from a commit that has
    the CAPSS layer). A commit with no CAPSS layer at all gives GCAM-KAIST's own values too."""
    gcamdata = build.manifest.get("gcamdata")
    if not gcamdata:
        raise NonCO2FilesError(
            "the gcamdata tables need a build whose calibration years come from gcamdata "
            "(--gcamdata-out and --gcam-kaist): gcamdata checks them against its own values"
        )
    if build.manifest.get("later_years"):
        raise NonCO2FilesError(
            "the gcamdata tables carry the calibration years only (N28): read the gcamdata "
            "build without --activity or --scenarios"
        )
    if build.variant.uncalibrated_factors:
        raise NonCO2FilesError(
            "the gcamdata tables come from the capss_only build only (N29): rerun with "
            "--power-factors capss_only"
        )
    rows = gcamdata.get("capss_key_rows")
    if rows != 0 and not without_capss_layer(gcamdata):
        found = (
            f"has no {CAPSS_KEYS}" if rows is None else f"lists {rows} CAPSS keys in {CAPSS_KEYS}"
        )
        raise NonCO2FilesError(
            f"the gcamdata build at {gcamdata.get('outputs')} {found}, so it was not made with "
            'gcam.KOREA_NONCO2_CAPSS = "none". The tables divide CAPSS by GCAM-KAIST\'s own '
            "activity and values, so they need a build made without CAPSS, or of a commit with "
            "no CAPSS layer (README.md, Refreshing the gcamdata CSVs)"
        )


def write_gcamdata_tables(
    build: BuildTables, output_dir: Path, *, release: bool
) -> dict[str, int]:
    """Check and write the tables, and return each file's name and row count.

    ``release`` writes tables for a GCAM-KAIST pull request and refuses unless the code is at
    its release tag (``check_release``). Otherwise the Source line says the tables are a draft.
    Both need a capss_only build of the calibration years from a gcamdata build made without
    CAPSS (``check_build``).
    """
    check_build(build)
    if release:
        check_release()
    tables = gcamdata_tables(build)
    problems = [p for name, table in tables.items() for p in check_table(name, table)]
    problems += check_across(tables)
    if problems:
        raise NonCO2FilesError(f"the gcamdata tables break shape {SHAPE}:\n" + "\n".join(problems))
    # Every header is made and checked before the first file is written.
    headers = {name: header_lines(name, build, release=release) for name in tables}
    output_dir.mkdir(parents=True, exist_ok=True)
    for name, table in tables.items():
        (output_dir / name).write_text(csv_text(name, headers[name], table), encoding="utf-8")
    return {name: int(len(table)) for name, table in tables.items()}
