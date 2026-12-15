"""Compute one calibration year's CAPSS mass per emission factor group, then per GCAM technology.

Each calibration year's CAPSS edition goes through the factor step's CAPSS rules to national kg per
group (``capss_editions``). ``group_status`` gives every group and pollutant a status and, where it
is calibrated, a factor, which is the group's CAPSS mass over its activity that year. An edition
that leaves out a pollutant, or the CAPSS level-1 categories a group's 2021 mass comes from
(coverage below 99%), makes that group-pollutant a gap. ``year_input_emissions`` then shares a
group's mass over its member technologies by their activity, so each technology gets the group's
implied factor times its own activity. A proxy group takes its source group's implied factor of the
same year, an override makes a species ``not_emitted``, and in 2021 the power technologies with a
KEPCO factor carry it times their own generation. Groups an old edition does not separate are
spliced (``gcam_kaist_nonco2_edition_splices.csv``). A ``pool`` splice gives the pair one factor
from their pooled mass. A ``not_estimated`` splice leaves the old class's mass with the group that
holds it, and the separated group is not estimated (NE) that year.
Where CAPSS gives a biomass group's PM2.5 but not its BC, the group takes BC and OC as named
fractions of that PM2.5 (``gcam_kaist_nonco2_pm25_fractions.csv``).

Reads: ``gcam_kaist_nonco2_edition_splices.csv`` and ``gcam_kaist_nonco2_pm25_fractions.csv``
(packaged, ``reference/``). ``cli`` passes in each year's CAPSS edition (``data/raw/capss/``, from
``make capss-editions``, read once through ``capss_editions``, with 2021 taking its refinery
process rows from the 2022 edition, C29), the factor tables and the activity grouped into factor
groups (``factors/``).
Writes: nothing. It returns each year's group status and technology masses to ``cli``, which
writes them as ``gcam_kaist_nonco2_group_status.csv`` and ``gcam_kaist_nonco2_technology_mass.csv``
and passes the masses on to ``calibration_year_emissions``.
Decisions: N1 (each-year-from-its-own-edition), N6 (edition-zero-is-a-gap), N13
(cars-and-rvs-pooled-before-2007), C23 (fishing-and-leisure-boats-on-domestic-fuel), K1
(power-kepco-factors), C10 (proxy-factors-for-new-technologies), C13 (not-emitted-overrides), N23
(biomass-bc-oc-shares-of-pm25), N30 (boats-not-estimated-before-2014, open, applied until decided)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

from nzk_emissions.config.constants import (
    BASE_YEAR,
    CAPSS_POLLUTANTS,
)
from nzk_emissions.config.paths import REFERENCE_DIR
from nzk_emissions.factors.mapping import GroupedActivity
from nzk_emissions.factors.tables import (
    EMISSION_METHODS,
    TECHNOLOGY_KEY,
    UNIT_SCALES,
    EFTables,
    ef_from_mass,
    mass_from_ef,
)
from nzk_emissions.gcam_nonco2 import capss_editions as ce
from nzk_emissions.gcam_nonco2.gcam_emission_objects import OC, NonCO2FilesError
from nzk_emissions.gcam_nonco2.settings import PM25_FRACTION_METHODS, UNCALIBRATED_FACTOR_YEARS

SPLICES_FILENAME = "gcam_kaist_nonco2_edition_splices.csv"
PM25_FRACTIONS_FILENAME = "gcam_kaist_nonco2_pm25_fractions.csv"
PM25 = "PM2.5"
# How a splice treats a group an old edition does not separate. ``pool``: the pair share one factor,
# their pooled mass over their pooled activity (N13). ``not_estimated``: the class's mass stays with
# ``into_group_id`` over its own activity, and ``group_id`` is not estimated that year (C23). A pool
# of two groups that take the same activity would count it twice, so it is not used for those.
SPLICE_METHODS = frozenset({"pool", "not_estimated"})
# The statuses whose technology mass is the group's factor times the technology's activity.
FACTOR_STATUSES = frozenset({"capss_edition_calibrated", "proxy_group", *PM25_FRACTION_METHODS})


@dataclass(frozen=True)
class YearInputEmissions:
    """Everything one calibration year contributes to the files."""

    year: int
    edition: ce.Edition
    group_status: pd.DataFrame  # group x pollutant: CAPSS kg, coverage, activity, factor, status
    technology_mass: pd.DataFrame  # technology x process x pollutant: kg (NaN for gaps) and status
    unmatched_capss: pd.DataFrame


def load_splices(reference_dir: Path = REFERENCE_DIR) -> pd.DataFrame:
    """Groups an old CAPSS edition does not separate, spliced with the group that holds them."""
    splices = pd.read_csv(reference_dir / SPLICES_FILENAME, dtype=str, keep_default_na=False)
    splices["first_year"] = splices["first_year"].astype(int)
    splices["last_year"] = splices["last_year"].astype(int)
    unknown = sorted(set(splices["method"]) - SPLICE_METHODS)
    if unknown:
        raise NonCO2FilesError(
            f"{SPLICES_FILENAME}: method must be one of {sorted(SPLICE_METHODS)}, not {unknown}"
        )
    return splices


def active_splices(splices: pd.DataFrame, year: int, method: str) -> pd.DataFrame:
    """The splices of one method that apply to ``year``'s edition."""
    return splices.loc[
        (splices["first_year"] <= year)
        & (splices["last_year"] >= year)
        & (splices["method"] == method)
    ]


def load_pm25_fractions(
    reference_dir: Path = REFERENCE_DIR, groups: pd.DataFrame | None = None
) -> pd.DataFrame:
    """BC and OC as named fractions of a group's PM2.5, with their sources (N23).

    K3 (kepco-zeros-are-unmeasured) holds for these as for any factor not calibrated to CAPSS:
    each row needs a named source and basis, and a fraction above zero. With ``groups``, each
    group must be one calibrated to CAPSS.
    """
    table = pd.read_csv(reference_dir / PM25_FRACTIONS_FILENAME, dtype=str, keep_default_na=False)
    table["fraction_of_pm25"] = pd.to_numeric(table["fraction_of_pm25"])
    errors = []
    for row in table.itertuples(index=False):
        where = f"{PM25_FRACTIONS_FILENAME}: {row.group_id}/{row.pollutant}"
        if row.pollutant not in ("BC", OC):
            errors.append(f"{where}: pollutant must be BC or {OC}")
        if row.factor_method not in PM25_FRACTION_METHODS:
            errors.append(f"{where}: factor_method must be one of {sorted(PM25_FRACTION_METHODS)}")
        if not 0 < row.fraction_of_pm25 < 1:
            errors.append(f"{where}: fraction_of_pm25 must be between 0 and 1")
        if not row.source or not row.source_table or not row.basis:
            errors.append(f"{where}: source, source_table and basis are required")
    if table.duplicated(["group_id", "pollutant"]).any():
        errors.append(f"{PM25_FRACTIONS_FILENAME}: a group and pollutant appear twice")
    if (table.groupby("group_id")["fraction_of_pm25"].sum() >= 1).any():
        errors.append(f"{PM25_FRACTIONS_FILENAME}: a group's BC and OC fractions add to 1 or more")
    if groups is not None:
        calibrated = set(
            groups.loc[groups["factor_method"] == "capss_2021_calibrated", "group_id"]
        )
        errors += [
            f"{PM25_FRACTIONS_FILENAME}: {g} is not a group calibrated to CAPSS"
            for g in sorted(set(table["group_id"]) - calibrated)
        ]
    if errors:
        raise NonCO2FilesError("\n".join(errors))
    return table


def apply_pm25_fractions(table: pd.DataFrame, fractions: pd.DataFrame | None) -> pd.DataFrame:
    """BC and OC as a named fraction of the group's PM2.5, where CAPSS gives PM2.5 but no BC.

    N23 (biomass-bc-oc-shares-of-pm25). CAPSS has no BC for solid biomass, but in 2021 it has the
    PM2.5. A listed group whose PM2.5 is calibrated that year takes BC as the listed fraction of
    it, unless CAPSS gives the BC itself or the group cannot emit it, and gains an OC row (CAPSS
    has no OC) with the listed fraction. Each factor is the fraction times the PM2.5 factor, so a
    technology's BC and OC are that fraction of its own PM2.5. Where the PM2.5 is not calibrated
    (2005 to 2015, before CAPSS has solid-fuel rows), nothing changes and GCAM-KAIST's CEDS
    values stay (N16, biomass-power-bc-from-ceds). Returns the table with the BC rows changed
    and the OC rows added.
    """
    if fractions is None or fractions.empty or table.empty:
        return table
    table = table.copy()
    position = {
        (g, p): i for i, (g, p) in zip(table.index, zip(table["group_id"], table["pollutant"]))
    }
    added = []
    for row in fractions.itertuples(index=False):
        pm = position.get((row.group_id, PM25))
        if pm is None or table.at[pm, "status"] != "capss_edition_calibrated":
            continue
        value = row.fraction_of_pm25 * float(table.at[pm, "factor"])
        if row.pollutant == OC:
            oc = table.loc[pm].copy()
            oc["pollutant"] = OC
            oc[["capss_kg", "pooled_capss_kg", "coverage"]] = np.nan
            oc["factor"] = value
            oc["status"] = oc["factor_method"] = row.factor_method
            added.append(oc)
            continue
        bc = position[(row.group_id, row.pollutant)]
        if table.at[bc, "status"] in {"capss_edition_calibrated", "not_emitted"}:
            continue
        table.at[bc, "factor"] = value
        table.at[bc, "status"] = row.factor_method
        table.at[bc, "factor_method"] = row.factor_method
    if added:
        table = pd.concat([table, pd.DataFrame(added)], ignore_index=True)
    return table


def splice_groups(
    capss: pd.DataFrame,
    activity_totals: pd.Series,
    groups: pd.DataFrame,
    splices: pd.DataFrame,
    year: int,
) -> tuple[pd.DataFrame, pd.Series, dict[str, str]]:
    """Pool CAPSS mass and activity of groups a ``pool`` splice joins in this year's edition.

    Both members of the splice get the pooled mass and activity, so they share one factor: N13
    (cars-and-rvs-pooled-before-2007) for RVs inside cars. A ``not_estimated`` splice pools
    nothing (``group_status``).
    """
    active = active_splices(splices, year, "pool")
    if active.empty:
        return capss, activity_totals, {}
    capss = capss.copy()
    activity_totals = activity_totals.copy()
    units = dict(zip(groups["group_id"], groups["activity_unit"]))
    partner: dict[str, str] = {}
    for row in active.itertuples(index=False):
        pair = [row.group_id, row.into_group_id]
        if units.get(pair[0]) != units.get(pair[1]):
            raise NonCO2FilesError(f"splice {row.splice_id}: {pair} have different activity units")
        pooled_mass = capss.reindex(pair).sum(min_count=1)
        pooled_activity = float(activity_totals.reindex(pair).fillna(0.0).sum())
        for group_id in pair:
            capss.loc[group_id] = pooled_mass
            activity_totals.loc[group_id] = pooled_activity
        partner[row.group_id] = row.into_group_id
        partner[row.into_group_id] = row.group_id
    return capss, activity_totals, partner


def group_status(
    groups: pd.DataFrame,
    overrides: pd.DataFrame,
    capss: pd.DataFrame,
    cover: pd.DataFrame,
    activity_totals: pd.Series,
    edition: ce.Edition,
    splices: pd.DataFrame | None = None,
    base_edition_kg: pd.DataFrame | None = None,
    pm25_fractions: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Status and factor of every emitting group and pollutant in one calibration year.

    ``capss`` is the edition's kg per group, ``activity_totals`` the group's GCAM activity that
    year (in the group's ``activity_unit``). ``base_edition_kg`` is the base-year edition's mass
    per group (CAPSS 2021). A group an older edition puts at zero although CAPSS 2021
    estimates it is ``not_inventoried``, a gap (N6, edition-zero-is-a-gap): the edition left the
    process out (a fuel it did not yet separate), not "no estimate". ``pm25_fractions`` gives
    BC and OC as fractions of a group's PM2.5 (``apply_pm25_fractions``, N23). A proxy group
    takes only its source's CAPSS factors, not these.
    """
    own = capss  # each group's own mass, before any splice pools it with its partner
    partner: dict[str, str] = {}
    # C23 (fishing-and-leisure-boats-on-domestic-fuel) and N30 (boats-not-estimated-before-2014,
    # open): a group an old edition has no class for and does not estimate. The edition's one
    # class keeps its mass over its own activity.
    not_estimated: set[str] = set()
    if splices is not None:
        capss, activity_totals, partner = splice_groups(
            capss, activity_totals, groups, splices, edition.year
        )
        not_estimated = set(active_splices(splices, edition.year, "not_estimated")["group_id"])
        separated = [g for g in not_estimated if g in capss.index and capss.loc[g].gt(0).any()]
        if separated:
            raise NonCO2FilesError(
                f"{edition.path.name} has mass for {sorted(separated)}, which a not_estimated "
                "splice says that edition has no class for"
            )
    cover = cover.set_index(["group_id", "pollutant"])
    override = set(zip(overrides["group_id"], overrides["pollutant"]))
    rows: list[dict[str, object]] = []
    factor: dict[tuple[str, str], float] = {}
    emitting = groups.loc[groups["factor_method"].isin(EMISSION_METHODS)]
    for group in emitting.itertuples(index=False):
        activity = float(activity_totals.get(group.group_id, 0.0))
        for pollutant in CAPSS_POLLUTANTS:
            kg = (
                float(capss.at[group.group_id, pollutant])
                if group.group_id in capss.index
                else 0.0
            )
            share = (
                cover.at[(group.group_id, pollutant), "coverage"]
                if (group.group_id, pollutant) in cover.index
                else np.nan
            )
            # A spliced group is only as complete as the less covered of the pair.
            if group.group_id in partner:
                other = (partner[group.group_id], pollutant)
                if other in cover.index and pd.notna(cover.at[other, "coverage"]):
                    share = np.nanmin([share, cover.at[other, "coverage"]])
            value = np.nan  # the factor, which stays NaN (never 0) unless calibrated below
            # The first status that applies wins. Only ``capss_edition_calibrated`` gets a factor. The
            # gap statuses keep GCAM-KAIST's own value (N4, gap-keeps-gcam-value) and
            # ``not_estimated_by_capss`` adds nothing (N5, no-estimate-does-not-block).
            if group.factor_method == "capss_2021_calibrated":
                if pollutant not in edition.pollutants:
                    status = "not_reported"
                elif pd.notna(share) and share < ce.COMPLETE_COVERAGE:
                    status = "partial_coverage"
                elif not kg > 0:
                    # N30 (boats-not-estimated-before-2014, open), an exception to N6: the
                    # edition has no class for the group and does not estimate it, so its zero
                    # adds nothing and blocks nothing (NE).
                    status = (
                        "not_inventoried"
                        if _base_edition_positive(base_edition_kg, group.group_id, pollutant)
                        and edition.year != BASE_YEAR
                        and group.group_id not in not_estimated
                        else "not_estimated_by_capss"
                    )
                elif activity <= 0:
                    status = "no_activity"
                else:
                    status = "capss_edition_calibrated"
                    # The year's own factor: this edition's kg over this year's activity, in the
                    # group's factor unit (e.g. kg/GJ for an activity in EJ).
                    value = ef_from_mass(kg, activity, group.activity_unit)
                    factor[(group.group_id, pollutant)] = value
            elif group.factor_method == "gcam_gap_fill":
                status = "gcam_gap_fill"
            elif group.factor_method == "research_gap":
                status = "research_gap"
            else:
                # C10 (proxy-factors-for-new-technologies): filled in below from the source group.
                status = "proxy_group"
            rows.append(
                {
                    "year": edition.year,
                    "group_id": group.group_id,
                    "pollutant": pollutant,
                    "factor_method": group.factor_method,
                    "proxy_source_group_id": group.proxy_source_group_id,
                    "activity_unit": group.activity_unit,
                    "ef_unit": UNIT_SCALES[group.activity_unit][2],
                    # The group's own CAPSS mass. A spliced group's implied factor uses the
                    # pooled one.
                    "capss_kg": (
                        float(own.at[group.group_id, pollutant])
                        if group.group_id in own.index and pollutant in edition.pollutants
                        else (0.0 if pollutant in edition.pollutants else np.nan)
                    ),
                    "pooled_capss_kg": kg if group.group_id in partner else np.nan,
                    "coverage": share,
                    "gcam_activity": activity,
                    "factor": value,
                    "status": status,
                    "merged_with": partner.get(group.group_id, ""),
                }
            )
    table = pd.DataFrame.from_records(rows)
    # Proxy groups take the same year's factor of their source group.
    source_status = table.set_index(["group_id", "pollutant"])["status"]
    for index, row in table.loc[table["status"] == "proxy_group"].iterrows():
        source = factor.get((row["proxy_source_group_id"], row["pollutant"]))
        if source is not None:
            table.at[index, "factor"] = source
            continue
        # Only a source CAPSS has no estimate for adds nothing. Any other gap blocks.
        reason = source_status.get((row["proxy_source_group_id"], row["pollutant"]), "")
        table.at[index, "status"] = (
            "proxy_source_blank"
            if reason == "not_estimated_by_capss"
            else "proxy_source_unresolved"
        )
    # C13 (not-emitted-overrides): a species the group cannot emit (hydrogen has no sulfur, for
    # example) is a resolved zero, but an override never replaces calibrated CAPSS mass.
    for index, row in table.iterrows():
        if (row["group_id"], row["pollutant"]) in override and row[
            "status"
        ] != "capss_edition_calibrated":
            table.at[index, "status"] = "not_emitted"
            table.at[index, "factor"] = 0.0
    return apply_pm25_fractions(table, pm25_fractions)


def _base_edition_positive(
    base_edition_kg: pd.DataFrame | None, group_id: str, pollutant: str
) -> bool:
    """Whether CAPSS 2021 has a positive mass for this group and pollutant."""
    if base_edition_kg is None or group_id not in base_edition_kg.index:
        return False
    value = base_edition_kg.at[group_id, pollutant]
    return bool(pd.notna(value) and value > 0)


def year_input_emissions(
    year: int,
    frame: pd.DataFrame,
    edition: ce.Edition,
    base_edition: ce.GroupMass,
    tables: EFTables,
    grouped: GroupedActivity,
    scenario: str,
    splices: pd.DataFrame | None = None,
    pm25_fractions: pd.DataFrame | None = None,
) -> YearInputEmissions:
    """Every technology's mass (kg) and status for one calibration year, from that year's edition.

    N1 (each-year-from-its-own-edition): ``frame`` and ``edition`` must be the edition of
    ``year``, as ``capss_editions.read_edition`` reads it, and in 2021 with the refinery process
    rows of 2022 (``capss_editions.splice_base_edition``, C29). ``base_edition`` is the 2021
    edition's group mass, against which this edition's coverage is measured. ``pm25_fractions``
    (N23) adds OC rows for the groups it lists.
    """
    if edition.year != year:
        raise NonCO2FilesError(f"{edition.path.name} is the {edition.year} edition, not {year}")
    mass = ce.group_mass(frame, edition, tables.capss_rules)
    cover = ce.coverage(base_edition, edition)
    members = grouped.members.loc[
        (grouped.members["scenario"] == scenario) & (grouped.members["year"] == year)
    ]
    # Each group's activity that year: the sum over its member technologies.
    totals = members.groupby("group_id")["value"].sum()
    status = group_status(
        tables.groups,
        tables.overrides,
        mass.totals(),
        cover,
        totals,
        edition,
        splices,
        base_edition_kg=base_edition.totals(),
        pm25_fractions=pm25_fractions,
    )

    # K1 (power-kepco-factors): in 2021 the power technologies with a KEPCO factor carry it
    # times their own generation instead of the group's implied factor. ``grouped.assigned``
    # is empty in the ``capss_only`` variant, so nothing is replaced there.
    uncalibrated = pd.DataFrame()
    if year in UNCALIBRATED_FACTOR_YEARS and not grouped.assigned.empty:
        uncalibrated_mass = grouped.uncalibrated_mass.loc[
            (grouped.uncalibrated_mass["scenario"] == scenario)
            & (grouped.uncalibrated_mass["year"] == year)
        ]
        sources = grouped.assigned.set_index([*TECHNOLOGY_KEY, "pollutant"])["factor_method"]
        uncalibrated = uncalibrated_mass.set_index([*TECHNOLOGY_KEY, "pollutant"])
        uncalibrated = uncalibrated.assign(source=sources.reindex(uncalibrated.index).to_numpy())

    # Share each group's mass over its member technologies: the group's implied factor times each
    # technology's own activity. A gap leaves kg as NaN, never zero.
    lookup = status.set_index(["group_id", "pollutant"])
    rows = []
    for member in members.itertuples(index=False):
        if member.value <= 0:
            continue
        # OC has a row only for a group with an OC fraction of its PM2.5 (N23).
        for pollutant in (*CAPSS_POLLUTANTS, OC):
            if (member.group_id, pollutant) not in lookup.index:
                continue
            state = lookup.loc[(member.group_id, pollutant)]
            kg = np.nan
            technology_status = state["status"]
            key = (member.group_id, member.sector, member.subsector, member.technology, pollutant)
            if (
                state["status"] == "capss_edition_calibrated"
                and not uncalibrated.empty
                and key in uncalibrated.index
            ):
                kg = float(uncalibrated.at[key, "uncalibrated_kg"])
                technology_status = uncalibrated.at[key, "source"]
            elif state["status"] in FACTOR_STATUSES:
                kg = mass_from_ef(float(state["factor"]), member.value, state["activity_unit"])
            elif state["status"] == "not_emitted":
                kg = 0.0
            rows.append(
                {
                    "year": year,
                    "group_id": member.group_id,
                    "process": member.process,
                    "sector": member.sector,
                    "subsector": member.subsector,
                    "technology": member.technology,
                    "activity": member.value,
                    "pollutant": pollutant,
                    "kg": kg,
                    "status": technology_status,
                }
            )
    return YearInputEmissions(
        year, edition, status, pd.DataFrame.from_records(rows), mass.unmatched
    )
