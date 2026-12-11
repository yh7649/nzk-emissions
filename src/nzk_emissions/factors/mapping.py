"""The grouping rules: GCAM-KAIST technologies to emission factor groups, CAPSS rows to groups.

GCAM side: ``expand_gcam_rules`` gives every active GCAM technology the first matching rule per
process (the technology map), and ``group_activity`` sums each group's activity flow (the activity
data its factor applies to). CAPSS side: ``load_capss`` reads the 2021 district x category x fuel
table, with the refinery process rows from the 2022 edition (``splice_capss``). ``map_capss``
gives each national category x fuel row its first matching rule, and ``assign_capss`` splits
fuel-less direct-method rows over their category's fuels (the numerator). ``group_scenarios``
runs the GCAM side for every scenario at once, with each member technology's uncalibrated factor
mass (``uncalibrated.py``).

The grouping's modeling choices live in the rule tables. This module only applies them, first
match wins, so most decisions below are rows of
``gcam_kaist_ef_group_gcam_rules.csv`` and ``gcam_kaist_ef_group_capss_rules.csv`` (C4 is
also the prorata split in ``assign_capss``).

Reads: the GCAM activity table (in memory, imported by ``run/activity.py``), the grouping
tables (``tables.py``), CAPSS 2021 and, for C29's refinery process rows, CAPSS 2022
(``data/raw/capss/capss_2021_sigungu_source_fuel.xlsx`` and ``capss_2022_...``, fetched by
``make inputs``, ``run/input_files.py``) and, for the comparison, GCAM-KAIST's own
emissions (a table made by ``gcam_nonco2/gcam_db/nonco2_by_sector.py``, ``make gcam-emissions``).
Writes: nothing (tables in memory). ``GroupedActivity`` and the CAPSS mass by group go to
``factor_table.py`` and ``projection.py``. ``spatial/`` and ``gcam_nonco2/`` also use
``map_capss`` and ``assign_capss``.
Decisions: S4 (gcam-power-sectors-until-macro), G1 (five-treatments-for-technologies), G5
(split-industrial-processes), G8 (manure-stays-with-livestock), G9 (crop-burning-five-classes), G11
(synthetic-fuels-apart-from-biofuels), G12 (one-group-for-cng-buses-and-trucks), G13
(electric-vehicles-keep-road-dust), C3 (district-heat-and-private-plants-as-power), C4
(split-direct-method-rows-by-fuel), C5 (vans-as-buses), C6 (oil-terminals-as-refining), C7
(farm-boilers-as-industry), C8 (household-vs-industrial-solvents), C9
(industrial-coal-cogeneration-vs-private-plants), C21 (cement-kiln-split), C23
(fishing-and-leisure-boats-on-domestic-fuel), C29 (refinery-categories-capss-2022-removes), K7
(yeongdong-biomass-plant-under-kerosene)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CAPSS_2021_SPLICES,
    CAPSS_POLLUTANTS,
    CAPSS_SPLICE_EDITION,
    DEFAULT_CALIBRATION_SCENARIO,
)
from nzk_emissions.config.paths import DEFAULT_CAPSS_PATH
from nzk_emissions.factors.tables import (
    EFGroupError,
    EFTables,
    compile_pattern,
)
from nzk_emissions.factors.uncalibrated import (
    assign_uncalibrated_factors,
    uncalibrated_member_mass,
)

# CAPSS's pollutant columns as each edition spells them, upper case without separators: a
# check that the layout has not changed.
CAPSS_HEADER_TOKENS = ("CO", "NOX", "SOX", "TSP", "PM10", "PM25", "VOC", "NH3", "BC")

# CAPSS's seven descriptor columns: province (시도), district (시군구), category levels 1-3,
# fuel, fuel detail.
CAPSS_DESCRIPTORS = (
    "province",
    "district",
    "capss_level1",
    "capss_level2",
    "capss_level3",
    "capss_fuel",
    "capss_fuel_detail",
)

# GCAM-KAIST's pollutants that CAPSS also reports, by CAPSS's name. GCAM-KAIST's own emissions,
# as ``gcam_nonco2/gcam_db/nonco2_by_sector.py`` reads them, have no TSP, PM10 or PM2.5, so
# those species have no GCAM rate to compare with or to gap-fill from.
GCAM_POLLUTANTS = {
    "CO": "CO",
    "NOx": "NOx",
    "SOx": "SOx",
    "VOCs": "VOCs",
    "NH3": "NH3",
    "BC": "BC",
}


# -------------------------------------------------------------------------------------- GCAM side


def _activity_unit(unit: str) -> str:
    # GCAM writes unit="NA" on the index drivers of industrial and urban processes.
    return "index" if str(unit).strip().lower() in {"", "na", "nan", "<na>"} else str(unit)


def active_technologies(activity: pd.DataFrame) -> pd.DataFrame:
    """Every sector/subsector/technology with a non-zero flow in any scenario or year."""
    nonzero = activity.loc[activity["value"].astype(float) != 0]
    return (
        nonzero[["sector_type", "sector", "subsector", "technology"]]
        .drop_duplicates()
        .sort_values(["sector", "subsector", "technology"])
        .reset_index(drop=True)
    )


def expand_gcam_rules(
    technologies: pd.DataFrame, rules: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Assign each GCAM technology the first matching rule per process.

    Returns the technology map and the technologies no rule matched. A technology classified as
    having no emissions may not also carry an emitting process.

    One GCAM technology can feed several groups, one per process: a petrol car feeds its exhaust
    group, a road-dust group and the fuel-retail group (G13, electric-vehicles-keep-road-dust: an
    electric car feeds road dust only). Rules are tried in table order, so a specific rule placed
    above a general one wins. S4 (gcam-power-sectors-until-macro): the rules send every elec_*
    technology to a pwr_* group, so power is projected from GCAM-KAIST's own sectors. A path no
    rule matches is returned, never dropped silently (written as
    ``gcam_kaist_ef_unmatched_technologies.csv`` and in the bundle's diagnostics).
    """
    compiled = [
        (
            row,
            compile_pattern(row.sector, row.rule_id),
            compile_pattern(row.subsector, row.rule_id),
            compile_pattern(row.technology, row.rule_id),
        )
        for row in rules.itertuples(index=False)
    ]
    records: list[dict[str, str]] = []
    unmatched: list[dict[str, str]] = []
    conflicts: list[str] = []
    for path in technologies.itertuples(index=False):
        chosen: dict[str, object] = {}
        for row, sector, subsector, technology in compiled:
            if row.process in chosen:
                continue
            if (
                sector.fullmatch(path.sector)
                and subsector.fullmatch(path.subsector)
                and technology.fullmatch(path.technology)
            ):
                chosen[row.process] = row
        if not chosen:
            unmatched.append(path._asdict())
            continue
        if "none" in chosen and len(chosen) > 1:
            conflicts.append(f"{path.sector} / {path.subsector} / {path.technology}")
        for process, row in chosen.items():
            records.append(
                {
                    **path._asdict(),
                    "process": process,
                    "rule_id": row.rule_id,
                    "group_id": row.group_id,
                    "role": row.role,
                    "activity_flow": row.activity_flow,
                    "activity_flow_names": row.activity_flow_names,
                }
            )
    if conflicts:
        raise EFGroupError(
            "technologies matched both a no-emissions rule and an emitting rule:\n  "
            + "\n  ".join(conflicts)
        )
    return pd.DataFrame.from_records(records), pd.DataFrame.from_records(
        unmatched, columns=list(technologies.columns)
    )


def group_activity(activity: pd.DataFrame, technology_map: pd.DataFrame) -> pd.DataFrame:
    """Sum each group's activity data by scenario and year.

    G1 (five-treatments-for-technologies): every member technology adds the flow its rule names
    (a fuel input in EJ, or an output such as Mt of cement or billion pass-km) to its group, so
    collapsed and mixed technologies share one activity and one factor.
    """
    # Only 'activity' members add a flow. 'booked' members are emissions counted inside
    # another member's factor (IE, included elsewhere) and 'none' members emit nothing on site.
    members = technology_map.loc[technology_map["role"] == "activity"]
    frames = []
    for row in members.itertuples(index=False):
        names = set(row.activity_flow_names.split("|"))
        selected = activity.loc[
            (activity["sector"] == row.sector)
            & (activity["subsector"] == row.subsector)
            & (activity["technology"] == row.technology)
            & (activity["flow"] == row.activity_flow)
            & activity["flow_name"].isin(names)
        ]
        if selected.empty:
            continue
        frames.append(
            selected.assign(
                group_id=row.group_id,
                process=row.process,
                unit=selected["unit"].map(_activity_unit),
            )
        )
    if not frames:
        return pd.DataFrame(
            columns=[
                "group_id",
                "sector",
                "subsector",
                "technology",
                "scenario",
                "year",
                "unit",
                "value",
            ]
        )
    detail = pd.concat(frames, ignore_index=True)
    detail["value"] = detail["value"].astype(float)
    return detail.groupby(
        ["group_id", "process", "sector", "subsector", "technology", "scenario", "year", "unit"],
        as_index=False,
    )["value"].sum()


def check_activity_units(member_activity: pd.DataFrame, groups: pd.DataFrame) -> None:
    """Fail if a member's flow is not in its group's activity unit (EJ added to Mt, say)."""
    expected = dict(zip(groups["group_id"], groups["activity_unit"]))
    bad = member_activity.loc[
        member_activity["unit"] != member_activity["group_id"].map(expected),
        ["group_id", "sector", "subsector", "technology", "unit"],
    ].drop_duplicates()
    if not bad.empty:
        raise EFGroupError(
            "activity units disagree with the group table:\n" + bad.to_string(index=False)
        )


@dataclass(frozen=True)
class GroupedActivity:
    """GCAM activity sorted into groups, with each member technology's uncalibrated factor mass."""

    technology_map: pd.DataFrame
    unmatched_technologies: pd.DataFrame
    members: pd.DataFrame
    totals: pd.DataFrame
    assigned: pd.DataFrame
    uncalibrated_mass: pd.DataFrame


def group_scenarios(activity: pd.DataFrame, tables: EFTables) -> GroupedActivity:
    """The GCAM side for every scenario at once: map, member and group activity, KEPCO mass."""
    technologies = active_technologies(activity)
    technology_map, unmatched = expand_gcam_rules(technologies, tables.gcam_rules)
    members = group_activity(activity, technology_map)
    check_activity_units(members, tables.groups)
    totals = members.groupby(["group_id", "scenario", "year", "unit"], as_index=False)[
        "value"
    ].sum()
    assigned = assign_uncalibrated_factors(technology_map, tables.uncalibrated)
    return GroupedActivity(
        technology_map,
        unmatched,
        members,
        totals,
        assigned,
        uncalibrated_member_mass(activity, assigned),
    )


# ------------------------------------------------------------------------------------- CAPSS side


def _verify_capss_header(labels: list[str], path: Path) -> None:
    """Fail if CAPSS's pollutant columns are not the nine expected, in order."""
    for label, token in zip(labels, CAPSS_HEADER_TOKENS):
        # Editions spell the same column PM-2.5, PM2.5 or PM-2_5.
        if token not in re.sub(r"[\s\-_.]", "", str(label)).upper():
            raise EFGroupError(
                f"{path.name}: expected pollutant column {token!r}, found {label!r}; "
                "the CAPSS layout changed."
            )


# An edition's file name: capss_<year>_sigungu_source_fuel[_recalculated].<xlsx|csv>.
CAPSS_FILE_PATTERN = re.compile(r"capss_(\d{4})_sigungu_source_fuel(_recalculated)?\.(xlsx|csv)$")


def splice_capss(
    frame: pd.DataFrame,
    later: pd.DataFrame,
    splices: tuple[tuple[str, str], ...] = CAPSS_2021_SPLICES,
) -> pd.DataFrame:
    """Replace listed categories of one edition with a later edition's rows.

    C29 (refinery-categories-capss-2022-removes): for each (level 1, level 2) category in
    ``splices``, ``frame``'s rows of that category are dropped and ``later``'s rows of the same
    category are appended, so the category's district pattern and national total come from
    ``later`` for every pollutant. A pollutant ``frame`` does not report (NaN throughout, as
    ``read_edition`` gives) stays unreported on the appended rows. Every other row is unchanged.
    """
    reported = [p for p in CAPSS_POLLUTANTS if frame[p].notna().any()]
    levels = ["capss_level1", "capss_level2"]
    keep = pd.Series(True, index=frame.index)
    added: list[pd.DataFrame] = []
    for category in splices:
        in_later = (later[levels] == list(category)).all(axis=1)
        if not in_later.any():
            raise EFGroupError(
                f"the later CAPSS edition has no {' / '.join(category)} rows to splice from. "
                "The layout changed (C29)."
            )
        keep &= ~(frame[levels] == list(category)).all(axis=1)
        rows = later.loc[in_later, [*CAPSS_DESCRIPTORS, *CAPSS_POLLUTANTS]].copy()
        for pollutant in CAPSS_POLLUTANTS:
            rows[pollutant] = rows[pollutant].astype(float) if pollutant in reported else np.nan
        added.append(rows)
    out = pd.concat([frame.loc[keep], *added], ignore_index=True)
    return out[list(frame.columns)]


def load_capss(path: Path = DEFAULT_CAPSS_PATH) -> pd.DataFrame:
    """Read a CAPSS district (시군구) x category x fuel table into kg per row.

    The 2021 edition (``BASE_YEAR``, recognized by its file name) takes C29's refinery process
    rows from the 2022 edition in the same folder (``splice_capss``).
    """
    table = _read_capss(path)
    match = CAPSS_FILE_PATTERN.search(path.name)
    if match and int(match.group(1)) == BASE_YEAR and not match.group(2):
        later = path.with_name(f"capss_{CAPSS_SPLICE_EDITION}_sigungu_source_fuel.xlsx")
        if not later.exists() and later.with_suffix(".csv").exists():
            later = later.with_suffix(".csv")
        if not later.exists():
            raise FileNotFoundError(
                f"{later} is missing: CAPSS {BASE_YEAR} takes its refinery process rows from the "
                f"{CAPSS_SPLICE_EDITION} edition (C29). Run `make inputs`."
            )
        table = splice_capss(table, _read_capss(later))
    return table


def _read_capss(path: Path) -> pd.DataFrame:
    """One CAPSS table as published, in kg per row (``load_capss`` without the C29 splice)."""
    if not path.exists():
        raise FileNotFoundError(
            f"{path} is missing; download it as described in docs/data_provenance.md."
        )
    # CAPSS's layout: 7 descriptor columns (CAPSS_DESCRIPTORS), then the 9 pollutants
    # (CAPSS_POLLUTANTS) in kg a year, so columns 7:16 are the pollutants and :16 the table.
    if path.suffix.lower() == ".csv":
        frame = pd.read_csv(path, encoding="utf-8-sig", dtype=str, keep_default_na=False)
        _verify_capss_header(list(frame.columns[7:16]), path)
        frame = frame.iloc[:, :16]
    else:
        # The workbook has a title block above the table: find the header row (first cell
        # 시도, province), whose next row holds the pollutant names. Data start below that.
        raw = pd.read_excel(path, header=None, dtype=str)
        header_rows = raw.index[raw.iloc[:, 0].astype(str).str.strip() == "시도"]
        if header_rows.empty:
            raise EFGroupError(f"{path.name}: no header row starting with 시도")
        start = int(header_rows[0])
        _verify_capss_header(list(raw.iloc[start + 1, 7:16]), path)
        frame = raw.iloc[start + 2 :, :16]
    frame.columns = [*CAPSS_DESCRIPTORS, *CAPSS_POLLUTANTS]
    frame = frame.reset_index(drop=True)
    for column in CAPSS_DESCRIPTORS:
        frame[column] = frame[column].fillna("").astype(str).str.strip()
    # A row without fuel (process emissions, or CAPSS direct-method rows, C4,
    # split-direct-method-rows-by-fuel) gets "-", which the CAPSS rules can match.
    frame["capss_fuel"] = frame["capss_fuel"].replace("", "-")
    for pollutant in CAPSS_POLLUTANTS:
        frame[pollutant] = pd.to_numeric(
            frame[pollutant].astype(str).str.replace(",", "", regex=False), errors="coerce"
        ).fillna(0.0)
    # A blank pollutant cell is read as 0 kg here: it is an inventory row's mass, summed into a
    # group total, not a factor. A group with no CAPSS mass at all gets no factor
    # (not_estimated_by_capss), never a zero factor. Lines without a category (blank lines or
    # totals) are dropped.
    return frame.loc[frame["capss_level1"] != ""].reset_index(drop=True)


def map_capss(capss: pd.DataFrame, rules: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """National CAPSS mass per category x fuel with its first matching rule.

    Returns every row with its rule (blank if none matched) and the unmatched rows. The
    mapping choices (the C, G and K decisions in the module header) are rows of the CAPSS rule
    table. The factor is national, so districts are summed away here (``spatial/`` uses them
    for spatial allocation).
    """
    national = capss.groupby(
        ["capss_level1", "capss_level2", "capss_level3", "capss_fuel"], as_index=False
    )[list(CAPSS_POLLUTANTS)].sum()
    compiled = [
        (
            row,
            *(
                compile_pattern(getattr(row, f), row.rule_id)
                for f in ("capss_level1", "capss_level2", "capss_level3", "capss_fuel")
            ),
        )
        for row in rules.itertuples(index=False)
    ]
    rule_ids, groups, assignments = [], [], []
    for category in national.itertuples(index=False):
        match = next(
            (
                row
                for row, capss_level1, capss_level2, capss_level3, capss_fuel in compiled
                if capss_level1.fullmatch(category.capss_level1)
                and capss_level2.fullmatch(category.capss_level2)
                and capss_level3.fullmatch(category.capss_level3)
                and capss_fuel.fullmatch(category.capss_fuel)
            ),
            None,
        )
        rule_ids.append(match.rule_id if match else "")
        groups.append(match.group_id if match else "")
        assignments.append(match.assignment if match else "")
    national["rule_id"] = rule_ids
    national["group_id"] = groups
    national["assignment"] = assignments
    unmatched = national.loc[national["rule_id"] == ""].reset_index(drop=True)
    return national, unmatched


def assign_capss(mapped: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Group-level CAPSS mass, spreading direct-method rows (no fuel) over their category's fuels.

    A prorata row is split over its candidate groups in proportion to the same pollutant's
    direct mass in the same capss_level1/capss_level2/capss_level3, falling back to
    capss_level1/capss_level2 and then capss_level1.
    Mass that cannot be distributed is returned rather than dropped.
    """
    keep = [
        "capss_level1",
        "capss_level2",
        "capss_level3",
        "capss_fuel",
        "rule_id",
        "group_id",
        *CAPSS_POLLUTANTS,
    ]
    # C4 (split-direct-method-rows-by-fuel): CAPSS direct-method rows have no fuel, so their
    # mass is split over the candidate groups in proportion to what those groups already get
    # directly in the same category, pollutant by pollutant.
    direct = mapped.loc[mapped["assignment"] == "direct", keep]
    split_rows: list[dict[str, object]] = []
    leftovers: list[dict[str, object]] = []
    for row in mapped.loc[mapped["assignment"] == "prorata"].to_dict("records"):
        candidates = str(row["group_id"]).split("|")
        shares: dict[str, dict[str, float]] = {}
        for pollutant in CAPSS_POLLUTANTS:
            mass = float(row[pollutant])
            if mass == 0:
                continue
            weights = pd.Series(0.0, index=candidates)
            # Use the narrowest category that has direct mass for these groups, and widen if none.
            for keys in (
                ("capss_level1", "capss_level2", "capss_level3"),
                ("capss_level1", "capss_level2"),
                ("capss_level1",),
            ):
                scope = direct
                for key in keys:
                    scope = scope.loc[scope[key] == row[key]]
                weights = (
                    scope.loc[scope["group_id"].isin(candidates)]
                    .groupby("group_id")[pollutant]
                    .sum()
                    .reindex(candidates, fill_value=0.0)
                )
                if weights.sum() > 0:
                    break
            # No direct mass anywhere to split by: keep the mass as a leftover (reported in
            # gcam_kaist_ef_capss_prorata_unassigned.csv) rather than drop it.
            if weights.sum() <= 0:
                leftovers.append(
                    {
                        **{
                            k: row[k]
                            for k in ("capss_level1", "capss_level2", "capss_level3", "capss_fuel")
                        },
                        "pollutant": pollutant,
                        "kg": mass,
                    }
                )
                continue
            for group, weight in (weights / weights.sum()).items():
                shares.setdefault(str(group), {})[pollutant] = mass * float(weight)
        for group, masses in shares.items():
            split_rows.append(
                {
                    **{
                        k: row[k]
                        for k in (
                            "capss_level1",
                            "capss_level2",
                            "capss_level3",
                            "capss_fuel",
                            "rule_id",
                        )
                    },
                    "group_id": group,
                    **{p: masses.get(p, 0.0) for p in CAPSS_POLLUTANTS},
                }
            )
    rows = pd.concat([direct, pd.DataFrame(split_rows, columns=keep)], ignore_index=True)
    leftover = pd.DataFrame.from_records(
        leftovers,
        columns=["capss_level1", "capss_level2", "capss_level3", "capss_fuel", "pollutant", "kg"],
    )
    return rows, leftover


def capss_group_mass(
    capss: pd.DataFrame, capss_rules: pd.DataFrame
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """CAPSS national 2021 mass per group in kg (the numerator of each implied emission factor).

    Also returns the CAPSS mass no group takes, one row per category, fuel and pollutant with
    its ``reason``: ``no_rule`` (no CAPSS rule matches the row) or ``no_fuel_share`` (a fuel-less
    direct-method row with no direct mass to split it by, ``assign_capss``).
    """
    category = ["capss_level1", "capss_level2", "capss_level3", "capss_fuel"]
    capss_map, unmatched = map_capss(capss, capss_rules)
    assigned_capss, leftover = assign_capss(capss_map.loc[capss_map["rule_id"] != ""])
    no_rule = unmatched.melt(
        id_vars=category, value_vars=list(CAPSS_POLLUTANTS), var_name="pollutant", value_name="kg"
    )
    unassigned = pd.concat(
        [
            no_rule.loc[no_rule["kg"] != 0].assign(reason="no_rule"),
            leftover.assign(reason="no_fuel_share"),
        ],
        ignore_index=True,
    )
    mass = assigned_capss.groupby("group_id", as_index=False)[list(CAPSS_POLLUTANTS)].sum()
    return mass, unassigned


# --------------------------------------------------------------------- GCAM-KAIST's own emissions


def read_gcam_emissions(path: Path) -> pd.DataFrame:
    """Read the extract of GCAM-KAIST's own emissions (``make gcam-emissions``).

    An extract made before its columns were renamed has ``native_pollutant`` where the readers
    expect ``gcam_pollutant``. It stops here with a message to make the extract again.
    """
    gcam_emissions = pd.read_csv(path)
    if "gcam_pollutant" not in gcam_emissions.columns:
        raise ValueError(
            f"{path} has no gcam_pollutant column: it was made by an older version "
            "(native_pollutant, native_emissions). Run `make gcam-emissions` again"
        )
    return gcam_emissions


def gcam_emissions_by_member(
    gcam_emissions: pd.DataFrame,
    technology_map: pd.DataFrame,
    year: int,
    scenario: str = DEFAULT_CALIBRATION_SCENARIO,
) -> pd.DataFrame:
    """Attribute GCAM-KAIST's own base-year emissions to group and member technology.

    Agricultural waste burning emissions go to the residue-burning process. Everything
    else goes to the technology's first emitting process in rule order.
    """
    # Only GCAM species whose mass compares with CAPSS's (mass_comparable, set by
    # gcam_db/nonco2_by_sector.py) in the calibration scenario's base year.
    detail = gcam_emissions.loc[
        (gcam_emissions["scenario"] == scenario)
        & (gcam_emissions["year"] == year)
        & gcam_emissions["mass_comparable"].astype(str).str.lower().eq("true")
        & gcam_emissions["pollutant"].isin(GCAM_POLLUTANTS)
    ].copy()
    emitting = technology_map.loc[technology_map["role"] != "none"]
    by_process = {
        (r.sector, r.subsector, r.technology, r.process): r.group_id
        for r in emitting.itertuples(index=False)
    }
    first: dict[tuple[str, str, str], str] = {}
    for r in emitting.itertuples(index=False):
        first.setdefault((r.sector, r.subsector, r.technology), r.group_id)
    groups = []
    for sector, subsector, technology, gcam_pollutant in zip(
        detail["sector"], detail["subsector"], detail["technology"], detail["gcam_pollutant"]
    ):
        key = (sector, subsector, technology)
        # GCAM's *_AWB species are agricultural waste burning: they go to the crop's
        # residue-burning group, not to its fertilizer or other emitting process.
        burning = by_process.get((*key, "residue_burning"))
        if str(gcam_pollutant).endswith("_AWB") and burning:
            groups.append(burning)
        else:
            groups.append(first.get(key, ""))
    detail["group_id"] = groups
    detail["pollutant"] = detail["pollutant"].map(GCAM_POLLUTANTS)
    return (
        detail.loc[detail["group_id"] != ""]
        .groupby(["group_id", "sector", "subsector", "technology", "pollutant"], as_index=False)[
            "emissions_kg"
        ]
        .sum()
    )
